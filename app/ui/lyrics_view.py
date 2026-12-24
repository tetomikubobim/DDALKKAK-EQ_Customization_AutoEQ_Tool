"""
가사 화면 (기본): 큰 글씨로 죽 이어진 가사가 지금 줄을 따라 부드럽게 올라감. 줄을 누르면 그 자리로.
색은 앨범 표지에서: cover_palette(). 월페이퍼가 깔려 있으면 표지 색 대신 어두운 유리판만.
"""
from __future__ import annotations

import bisect
import math
import time
from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPixmap, QTextLayout, QTextOption
from PySide6.QtWidgets import QWidget

from ..core.lyrics_sources import Line
from . import theme

GAP_S = 5.0                     # 이보다 긴 간주에만 점 세 개
SCROLL_S = 0.45
MANUAL_S = 4.0                  # 휠로 넘겨 본 뒤 지금 줄로 돌아오기까지
SIZES = (("작게", 0.78), ("보통", 1.0), ("크게", 1.28))
FAMILIES = ["Segoe UI", "Yu Gothic UI", "Noto Sans KR", "Malgun Gothic", "Microsoft YaHei UI"]     # 가나 · 한자는 일본어 글꼴 먼저
WRAP = int(Qt.TextFlag.TextWordWrap)
MAIN_K, SUB_K = 0.82, 0.64        # 번역 · 발음 줄이 붙은 가사: 원문은 조금 작게, 아랫줄은 읽기 좋게 (원문의 78 %)
EDGE_K = 0.075                     # 노래방: 부른 글자의 흰 테두리 두께 (글자 크기의 몇 배)
SING_K, REST_K = 0.78, 0.56       # 노래방에서 발음 줄이 있으면: 원문과 발음을 같은 크기로, 번역은 작게


@dataclass(frozen=True)
class Palette:
    base: QColor                # 어두운 바탕
    a: QColor                   # 밝은 강조 둘
    b: QColor
    sat: float = 0.5             # 표지의 선명함 · 밝기 (키네틱 테마를 고를 때)
    light: float = 0.4


DEFAULT_PALETTE = Palette(QColor(34, 30, 44), QColor(229, 86, 106), QColor(120, 130, 235))


def cover_palette(img: QImage | None) -> Palette:
    """앨범 표지 → 바탕색 · 강조색 둘. 무채색 표지면 회색 계열."""
    if img is None or img.isNull():
        return DEFAULT_PALETTE
    s = img.scaled(24, 24, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    bins: dict[int, list[float]] = {}
    tone = [0.0, 0.0]
    for y in range(s.height()):
        for x in range(s.width()):
            h, sat, v, _a = s.pixelColor(x, y).getHsvF()
            tone[0] += sat * v / s.width() / s.height()
            tone[1] += v / s.width() / s.height()
            w = sat * v                                  # 선명한 색일수록 크게
            if h < 0 or w < 0.08:
                continue
            b = bins.setdefault(int(h * 12) % 12, [0.0, 0.0, 0.0])
            b[0] += w
            b[1] += h * w
            b[2] += sat * w
    top = sorted(bins.values(), key=lambda b: -b[0])
    if not top or top[0][0] < 6:                         # 거의 흑백
        return Palette(QColor(30, 31, 36), QColor(236, 236, 242), QColor(150, 156, 172), 0.0, tone[1])
    hue, sat = top[0][1] / top[0][0], min(1.0, top[0][2] / top[0][0])
    hue2 = top[1][1] / top[1][0] if len(top) > 1 and top[1][0] > top[0][0] * 0.12 else (hue + 0.12) % 1.0
    return Palette(QColor.fromHsvF(hue, min(0.62, 0.25 + sat * 0.45), 0.27), QColor.fromHsvF(hue, min(0.68, 0.3 + sat * 0.4), 1.0),
                   QColor.fromHsvF(hue2, min(0.6, 0.28 + sat * 0.35), 1.0), max(0.12, tone[0]), tone[1])


def font(px: float, weight=QFont.Weight.Bold) -> QFont:
    f = QFont()
    f.setFamilies(FAMILIES)
    f.setPixelSize(max(6, round(px)))
    f.setWeight(weight)
    return f


def _letters_of(s: str) -> str:
    """띄어쓰기 · 부호 · 대소문자를 뺀 글자만."""
    return "".join(c for c in s.casefold() if c.isalnum())


def sub_lines(x: Line, pron: bool, trans: bool) -> list[str]:
    """원문 아래에 보일 줄. 같이 든 줄이 둘 이상이면 첫 줄이 발음, 하나뿐이면 번역으로 봄 (알송의 보통 차례).
    AI 로 번역했으면 가사에 든 번역 대신 그것 (하나뿐인 줄은 발음이었던 것). AI 가 적은 발음(노래방)도 가사에 든 것 대신.
    발음이 원문과 똑같으면 (영어 줄 등) 한 번만."""
    p, t = (x.subs[:1], x.subs[1:]) if len(x.subs) >= 2 or (x.tr and not x.pr) else ([], x.subs)
    p, t = [x.pr] if x.pr else p, [x.tr] if x.tr else t
    if p and _letters_of(p[0]) == _letters_of(x.text):
        p = []
    return (p if pron else []) + (t if trans else [])


@dataclass
class Row:
    t: float
    end: float                  # 다음 줄 시각
    text: str                   # '' = 간주 (점 세 개)
    subs: list[str]
    pron: bool = False          # subs 의 첫 줄이 발음
    y: float = 0.0
    h: float = 0.0
    parts: list = field(default_factory=list)      # 위에서부터 (글, 글꼴, 글자 크기, 진하기, 높이, 0 원문 · 1 발음 · 2 번역) — LyricsView._layout


def sung_color(pal: Palette) -> QColor:
    """노래방에서 부른 글자의 색: 표지의 강조색을 밝게 (무채색 표지면 앱의 강조색)."""
    h, s, _v, _a = pal.a.getHsvF()
    return QColor.fromHsvF(h, max(0.38, min(0.6, s)), 1.0) if h >= 0 and s >= 0.15 else QColor(theme.ACCENT_TOP)


def make_rows(lines: list[Line], pron: bool, trans: bool, duration: float = 0.0) -> list[Row]:
    rows: list[Row] = []
    if lines and lines[0].t > GAP_S:
        rows.append(Row(0.0, lines[0].t, "", []))
    for i, x in enumerate(lines):
        last = i + 1 == len(lines)
        end = max(duration, x.t + 5.0) if last else lines[i + 1].t
        if x.text:
            rows.append(Row(x.t, end, x.text, sub_lines(x, pron, trans), pron and bool(sub_lines(x, True, False))))
        elif end - x.t >= GAP_S and not last:
            rows.append(Row(x.t, end, "", []))
    return rows


def paint_panel(p: QPainter, r: QRectF, pal: Palette, glass: bool, panel: float | None = None):
    """가사 뒤 판: 표지 색 (월페이퍼 위에서는 반투명 검정). panel = 작은 창의 배경 진하기 0~1."""
    path = QPainterPath()
    path.addRoundedRect(r, theme.RADIUS_CARD, theme.RADIUS_CARD)
    if glass:
        p.fillPath(path, QColor(8, 8, 12, 120))
        return
    if panel is not None:
        c = pal.base.darker(140)
        c.setAlphaF(panel)
        p.fillPath(path, c)
        return
    g = QLinearGradient(r.topLeft(), r.bottomRight())
    g.setColorAt(0, pal.base.lighter(150))
    g.setColorAt(1, pal.base.darker(125))
    p.fillPath(path, g)


class LyricsView(QWidget):
    seek = Signal(float)

    def __init__(self, clock):
        """clock() → 지금 가사 시각 (초, 싱크 보정까지 더한 것)."""
        super().__init__()
        self.clock = clock
        self.pal = DEFAULT_PALETTE
        self.glass = False
        self.mini = False                                 # 작은 창: 가운데 정렬 · 창 높이에 맞춘 글씨 · 어두운 테두리 (밝은 화면 위에서도 읽히게)
        self.panel: float | None = None                   # 작은 창의 배경 진하기 0~1
        self.message = ""                                 # 가사가 없을 때 가운데 글
        self.can_seek = False
        self.flow = False                                 # 노래방: 가사가 멈추지 않고 흘러, 부르는 줄이 가운데 띠를 지나감 · 간주에 남은 초
        self._pos = 0.0                                   # 마지막으로 그린 스크롤 위치
        self._pix: dict[tuple, QPixmap] = {}             # 흐르는 동안: 줄마다 그려 둔 글자 (줄, 부른 글자의 색 — 없으면 0)
        self._spots: dict[int, list] = {}                 # 줄마다 글자의 자리
        self.letters = lambda _t: None                    # 노래방: 줄의 시작 시각 → 지금까지 부른 글자 수 (원문, 발음), 모르면 None
        self._sung = None
        self.scale = 1.0
        self.rows: list[Row] = []
        self._starts: list[float] = []
        self.index = -1
        self._from = self._to = self._t0 = 0.0
        self._hold = 0.0                                  # 이때까지는 손으로 넘긴 자리에
        self._hover = -1
        self.setMouseTracking(True)
        self.setMinimumHeight(160)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(lambda: self.tick())

    # ---------- 내용 ----------
    def set_lines(self, lines: list[Line], pron: bool, trans: bool, duration: float = 0.0, message: str = ""):
        self.message = message
        self.rows = make_rows(lines, pron, trans, duration)
        self._starts = [r.t for r in self.rows]
        self._hover, self._hold = -1, 0.0
        self._settle()

    def set_scale(self, k: float):
        self.scale = k
        self._settle()

    def set_lead(self, on: bool, _fill=None, letters=None):
        self.letters = letters if on and letters is not None else lambda _t: None
        if on != self.flow:
            self.flow = on
            self._hold = 0.0
            self._settle()

    def _settle(self):
        """크기를 다시 재고 지금 줄 자리로 바로."""
        self._layout()
        self.index = self.index_at(self.clock())
        self._from = self._to = self._pos = self._target()
        self._t0 = 0.0
        self.update()

    def index_at(self, t: float) -> int:
        return bisect.bisect_right(self._starts, t) - 1

    def _px(self) -> float:
        if self.mini:
            return max(16.0, min(54.0, self.width() / 17, self.height() / 5.6)) * self.scale
        return max(19.0, min(44.0, self.width() / 30)) * self.scale

    def _fonts(self) -> tuple[QFont, QFont]:
        px = self._px()
        return font(px * (MAIN_K if any(r.subs for r in self.rows) else 1.0)), font(px * SUB_K, QFont.Weight.DemiBold if self.mini else QFont.Weight.Medium)

    def _stacked(self, r: Row) -> list[tuple]:
        """줄을 이루는 글, 위에서부터 (글, 글꼴, 글자 크기, 진하기, 0 원문 · 1 발음 · 2 번역)."""
        px, light = self._px(), QFont.Weight.DemiBold if self.mini else QFont.Weight.Medium
        big, small = self._fonts()
        subs = [(s, small, px * SUB_K, 0.85, 1 if r.pron and k == 0 else 2) for k, s in enumerate(r.subs)]
        if self.flow and any(x.pron and x.subs for x in self.rows):      # 노래방: 원문 · 발음을 똑같이
            big = font(px * SING_K)
            if r.pron and r.subs:
                rest = font(px * REST_K, light)
                return [(r.text, big, px, 1.0, 0), (r.subs[0], big, px, 1.0, 1), *((s, rest, px * REST_K, 0.75, 2) for s in r.subs[1:])]
        return [(r.text, big, px, 1.0, 0), *subs]

    def _margin(self) -> float:
        return max(16.0 if self.mini else 26.0, self.width() * (0.04 if self.mini else 0.06))

    def _text_width(self) -> float:
        return max(120.0, self.width() - 2 * self._margin())

    def _layout(self):
        px, box = self._px(), QRectF(0, 0, self._text_width(), 1e5)
        y = 0.0
        self._pix.clear()
        self._spots.clear()
        for r in self.rows:
            r.parts = [(s, f, size, a, QFontMetricsF(f).boundingRect(box, WRAP, s).height(), k) for s, f, size, a, k in self._stacked(r)] if r.text else []
            r.h = sum(x[4] for x in r.parts) + px * 0.1 * (len(r.parts) - 1) if r.parts else px * 0.9
            r.y = y
            y += r.h + px * 0.72

    def _target(self) -> float:
        """지금 줄이 화면의 40 % 높이 (작은 창은 가운데)에 오는 스크롤 위치."""
        if not self.rows:
            return 0.0
        if self.flow:
            return self._flow_y(self.clock()) - self.height() * self._band_at()
        r = self.rows[max(0, self.index)]
        return r.y + r.h / 2 - self.height() * (0.5 if self.mini else 0.40)

    def _band_at(self) -> float:
        """띠의 자리 (화면 높이의 몇 배)."""
        return 0.5 if self.mini else 0.56

    def _flow_y(self, t: float) -> float:
        """시각 t 에 띠 가운데에 올 자리. 줄이 시작할 때 그 줄의 위쪽 경계, 다음 줄이 시작할 때 아래쪽 경계 → 부르는 동안 띠를 지나감."""
        gap, i = self._px() * 0.72, self.index_at(t)
        if i < 0:                                            # 첫 줄 앞: 아래에서 다가옴
            return self.rows[0].y - gap / 2 - gap * 2 * min(1.0, (self.rows[0].t - t) / 5.0)
        r = self.rows[i]
        if i + 1 < len(self.rows):
            u = (t - r.t) / max(0.1, self.rows[i + 1].t - r.t)
        else:                                                # 마지막 줄은 띠 가운데에 멈춤
            u = min(0.5, (t - r.t) / 6.0)
        return r.y - gap / 2 + (r.h + gap) * max(0.0, min(1.0, u))

    def scroll_pos(self) -> float:
        u = min(1.0, (time.monotonic() - self._t0) / SCROLL_S)
        to = self._target() if self.flow and not self._hold else self._to
        return self._from + (to - self._from) * (1 - (1 - u) ** 3)

    def _go(self, to: float):
        self._from, self._to, self._t0 = self.scroll_pos(), to, time.monotonic()

    # ---------- 시간 ----------
    def _flow_tick(self, now: float):
        """흐르는 동안: 자리가 움직였을 때만 다시 그림. 크게 건너뛰면 (되감기 · 간주 점프) 부드럽게."""
        old, self.index = self.index, self.index_at(self.clock())
        if self._hold and now >= self._hold:
            self._hold, self._from, self._t0 = 0.0, self._pos, now
        elif not self._hold and now - self._t0 >= SCROLL_S and abs(self._target() - self._pos) > self.height() * 0.3:
            self._from, self._t0 = self._pos, now
        if self._timer.interval() != 16:
            self._timer.setInterval(16)
        dots = 0 <= self.index < len(self.rows) and not self.rows[self.index].text
        sung, self._sung = self._sung, [self.letters(r.t) for r in self.rows[max(0, self.index):self.index + 2]]
        if dots or old != self.index or sung != self._sung or abs(self.scroll_pos() - self._pos) > 0.05:
            self.update()

    def tick(self):
        now = time.monotonic()
        if self.flow and self.rows:
            self._flow_tick(now)
            return
        i = self.index_at(self.clock())
        if i != self.index:
            self.index = i
            if now >= self._hold:
                self._go(self._target())
            self.update()
        if self._hold and now >= self._hold:
            self._hold = 0.0
            self._go(self._target())
        moving = now - self._t0 < SCROLL_S + 0.05
        dots = 0 <= self.index < len(self.rows) and not self.rows[self.index].text
        if self._timer.interval() != (16 if moving else 33):
            self._timer.setInterval(16 if moving else 33)
        if moving or dots:
            self.update()

    def showEvent(self, e):  # noqa: N802
        self._settle()
        self._timer.start()
        super().showEvent(e)

    def hideEvent(self, e):  # noqa: N802
        self._timer.stop()
        super().hideEvent(e)

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self._settle()

    # ---------- 마우스 ----------
    def _row_at(self, y: float) -> int:
        y += self.scroll_pos()
        return next((i for i, r in enumerate(self.rows) if r.text and r.y - 4 <= y <= r.y + r.h + 4), -1)

    def wheelEvent(self, e):  # noqa: N802
        if not self.rows:
            return
        last = self.rows[-1]
        if self.flow and not self._hold:
            self._to = self._pos
        to = self._to - e.angleDelta().y() * 0.9
        self._go(max(-self.height() * 0.4, min(last.y + last.h - self.height() * 0.5, to)))
        self._hold = time.monotonic() + MANUAL_S
        self._timer.setInterval(16)
        self.update()

    def mouseMoveEvent(self, e):  # noqa: N802
        i = self._row_at(e.position().y()) if self.can_seek else -1
        if i != self._hover:
            self._hover = i
            self.setCursor(Qt.CursorShape.PointingHandCursor if i >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, _e):  # noqa: N802
        self._hover = -1
        self.update()

    def mouseReleaseEvent(self, e):  # noqa: N802
        i = self._row_at(e.position().y()) if self.can_seek and e.button() == Qt.MouseButton.LeftButton else -1
        if i >= 0:
            self._hold = 0.0
            self.seek.emit(self.rows[i].t)

    # ---------- 그리기 ----------
    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        full = QRectF(self.rect())
        paint_panel(p, full, self.pal, self.glass, self.panel)
        if not self.rows:
            p.setFont(font(max(16.0, self._px() * 0.6), QFont.Weight.DemiBold))
            self._text(p, full.adjusted(30, 20, -30, -20), self.message, 190 / 255, self._px() * 0.6, int(Qt.AlignmentFlag.AlignCenter) | WRAP)
            return
        if self.flow:
            self._paint_flow(p)
            return
        px, x, w, top, h = self._px(), self._margin(), self._text_width(), self.scroll_pos(), self.height()
        for i, r in enumerate(self.rows):
            y = r.y - top
            if y + r.h < 0 or y > h:
                continue
            d = i - self.index
            a = 1.0 if d == 0 else 0.62 if self._hold or i == self._hover else (0.50 if self.mini else 0.30) if d < 0 else (0.66 if self.mini else 0.46)
            mid = y + r.h / 2                                # 위아래 끝으로 갈수록 옅게
            a *= max(0.0, min(1.0, mid / (h * 0.16), (h - mid) / (h * 0.16)))
            if a <= 0.01:
                continue
            if not r.text:
                self._dots(p, x + (w / 2 - px * 0.82 if self.mini else 0), y, px, r, a, d == 0)
                continue
            for s, f, size, k, tall, _what in r.parts:
                p.setFont(f)
                self._text(p, QRectF(x, y, w, tall + 2), s, a * k, size)
                y += tall + px * 0.1

    # ---------- 흐르는 가사 (노래방) ----------
    def _row_pix(self, i: int, sung: bool = False) -> QPixmap:
        """줄 하나 (원문 · 발음 · 번역, 가운데 정렬)를 그려 둠. sung = 부른 글자의 색으로."""
        color = sung_color(self.pal) if sung else None
        key = i, color.rgb() if color else 0
        pm = self._pix.get(key)
        if pm is None:
            r, px, w, dpr = self.rows[i], self._px(), self._text_width(), self.devicePixelRatioF()
            pm = QPixmap(round((w + 8) * dpr), round((r.h + 12) * dpr))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.GlobalColor.transparent)
            q = QPainter(pm)
            q.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
            y = 4.0
            for s, f, size, k, tall, _what in r.parts:
                q.setFont(f)
                at, how = QRectF(4, y, w, tall + 2), WRAP | int(Qt.AlignmentFlag.AlignHCenter)
                if sung:                                     # 부른 글자: 또렷한 흰 테두리 안에 색 (밑에 깔린 흰 글자가 가장자리로 얇게 비치지 않게)
                    d = min(3.6, max(1.6, px * EDGE_K))
                    q.setPen(QColor(255, 255, 255))
                    for n in range(16):
                        q.drawText(at.translated(d * math.cos(n * math.pi / 8), d * math.sin(n * math.pi / 8)), how, s)
                    q.setPen(color)
                    q.drawText(at, how, s)
                else:
                    self._text(q, at, s, k, size, how)
                y += tall + px * 0.1
            q.end()
            for k in [k for k in self._pix if abs(k[0] - i) > 12]:
                del self._pix[k]
            self._pix[key] = pm
        return pm

    def _spots_of(self, i: int) -> list[list[tuple]]:
        """[원문, 발음] 의 화면 줄마다 (위, 아래, 첫 글자, 글자마다 x) — _row_pix 안의 자리."""
        got = self._spots.get(i)
        if got is None:
            r, w = self.rows[i], self._text_width()
            y, tops = 4.0, {}
            for text, f, _size, _a, tall, what in r.parts:
                tops[what] = text, f, y, tall
                y += tall + self._px() * 0.1
            got = []
            for text, f, top, tall in (tops[k] for k in (0, 1) if k in tops):
                lay, opt = QTextLayout(text, f), QTextOption(Qt.AlignmentFlag.AlignHCenter)
                opt.setWrapMode(QTextOption.WrapMode.WordWrap)
                lay.setTextOption(opt)
                lay.beginLayout()
                out, h = [], 0.0
                while (ln := lay.createLine()).isValid():
                    ln.setLineWidth(w)
                    a, n = ln.textStart(), ln.textLength()
                    out.append((h, h + ln.height(), a, [ln.cursorToX(k)[0] + 4 for k in range(a, a + n + 1)]))
                    h += ln.height()
                lay.endLayout()
                k = tall / h if h else 1.0
                got.append([(top + a * k, top + b * k, c, xs) for a, b, c, xs in out])
            self._spots[i] = got
        return got

    def _sung_path(self, i: int, sung: tuple[float, float]) -> QPainterPath:
        """부른 글자까지의 자리."""
        path = QPainterPath()
        for part, upto in zip(self._spots_of(i), sung):
            for k, (a, b, c, xs) in enumerate(part):
                n = min(upto - c, len(xs) - 1)
                if n > 0:
                    j = int(n)
                    x = xs[j] + (xs[min(j + 1, len(xs) - 1)] - xs[j]) * (n - j)
                    path.addRect(QRectF(0, a if k else a - 4, x, b - a + (0 if k else 4) + (4 if k == len(part) - 1 else 0)))
        return path

    def _band(self, y: float) -> tuple[float, float]:
        """띠가 자리 y 의 위 · 아래로 얼마나 뻗는지. 두 줄 높이라 부르는 줄은 처음부터 끝까지 띠 안에 있고, 줄 높이가 달라지면 부드럽게 따라감."""
        gap, n = self._px() * 0.72, len(self.rows)
        i = max(0, bisect.bisect_right([r.y - gap / 2 for r in self.rows], y) - 1)
        a, b, c = (self.rows[max(0, min(n - 1, k))].h + gap for k in (i - 1, i, i + 1))
        u = max(0.0, min(1.0, (y - self.rows[i].y + gap / 2) / b))
        up, down = a + (b - a) * u, b + (c - b) * u
        k = min(1.0, self.height() * 0.8 / (up + down))
        return up * k, down * k

    def _paint_flow(self, p):
        """띠는 제자리, 가사는 싱크에 맞춰 멈추지 않고 올라감."""
        px, x, w, h = self._px(), self._margin(), self._text_width(), self.height()
        top = self._pos = self.scroll_pos()
        mid = h * self._band_at()
        if not self._hold:
            (up, down), c = self._band(top + mid), QColor(self.pal.a)
            c.setAlphaF(0.30)
            p.fillRect(QRectF(0, mid - up, self.width(), up + down), c)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        for i, r in enumerate(self.rows):
            y = r.y - top
            if y + r.h < 0 or y > h:
                continue
            off = (y + r.h / 2 - mid) / (r.h + px * 0.72)      # 띠에서 몇 줄 떨어졌는지 (위 = 음수)
            far = min(1.0, max(0.0, abs(off) - 0.5) / 0.5)
            a = 1 - far * (0.55 if off < 0 else 0.16)
            if self._hold:
                a = 1.0 if i in (self.index, self._hover) else 0.62
            c = y + r.h / 2                                  # 위아래 끝으로 갈수록 옅게
            a *= max(0.0, min(1.0, c / (h * 0.16), (h - c) / (h * 0.16)))
            if a <= 0.01:
                continue
            if not r.text:
                self._dots(p, x + w / 2 - px * (1.3 if i == self.index else 0.82), y, px, r, a, i == self.index)
                continue
            p.save()                                         # 살짝 키워야 한 픽셀보다 작은 움직임도 그려짐 (아니면 뚝뚝 끊김)
            p.translate(x - 4, y - 4)
            p.scale(1.0, 1.0004)
            p.setOpacity(a)
            p.drawPixmap(QPointF(0, 0), self._row_pix(i))
            sung = self.letters(r.t) if i <= self.index + 1 else None
            if sung is not None and max(sung) > 0:
                p.setClipPath(self._sung_path(i, sung), Qt.ClipOperation.IntersectClip)
                p.drawPixmap(QPointF(0, 0), self._row_pix(i, True))
            p.restore()

    def _text(self, p, r: QRectF, text: str, a: float, px: float, flags: int = WRAP, color: QColor | None = None):
        ink = QColor(color or QColor(255, 255, 255))
        if not self.mini:
            ink.setAlphaF(a)
            p.setPen(ink)
            p.drawText(r, flags, text)
            return
        d, dpr = max(1.0, px * 0.05), self.devicePixelRatioF()       # 테두리까지 그린 다음 통째로 옅게 (겹친 테두리가 뭉치지 않게)
        pm = QPixmap(round((r.width() + 4 * d) * dpr), round((r.height() + 4 * d) * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        q = QPainter(pm)
        q.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        q.setFont(p.font())
        at, flags = QRectF(2 * d, 2 * d, r.width(), r.height()), flags | int(Qt.AlignmentFlag.AlignHCenter)
        q.setPen(QColor(0, 0, 0, 120))
        for k in range(8):
            q.drawText(at.translated(d * math.cos(k * math.pi / 4), d * math.sin(k * math.pi / 4) + d * 0.3), flags, text)
        q.setPen(ink)
        q.drawText(at, flags, text)
        q.end()
        p.setOpacity(a)
        p.drawPixmap(QPointF(r.x() - 2 * d, r.y() - 2 * d), pm)
        p.setOpacity(1.0)

    def _dots(self, p, x, y, px, r: Row, a: float, on: bool):
        """간주: 지난 만큼 차오르는 점 세 개."""
        k = (self.clock() - r.t) / max(0.1, r.end - r.t) if on else 0.0
        p.setPen(Qt.PenStyle.NoPen)
        for n in range(3):
            f = max(0.0, min(1.0, k * 3 - n))
            rad = px * (0.15 + 0.05 * f)
            p.setBrush(QColor(255, 255, 255, round(255 * a * (0.35 + 0.65 * f))))
            p.drawEllipse(QRectF(x + n * px * 0.62 + px * 0.2 - rad, y + px * 0.45 - rad, rad * 2, rad * 2))
        if self.flow and on:                                 # 다음 줄까지 남은 초
            size = px * 0.72
            p.setFont(font(size))
            box = QRectF(x + px * 2.0, y + px * 0.45 - size * 0.8, px * 3, size * 1.6)
            if self.mini:                                    # _text 가 가운데로 맞춤
                box.setWidth(px * 1.6)
            self._text(p, box, str(max(1, math.ceil(r.end - self.clock()))), a, size, int(Qt.AlignmentFlag.AlignVCenter))
