"""
가사 화면 (기본): 큰 글씨로 죽 이어진 가사가 지금 줄을 따라 부드럽게 올라감. 줄을 누르면 그 자리로.
색은 앨범 표지에서: cover_palette(). 월페이퍼가 깔려 있으면 표지 색 대신 어두운 유리판만.
"""
from __future__ import annotations

import bisect
import math
import time
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPixmap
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


def sub_lines(x: Line, pron: bool, trans: bool) -> list[str]:
    """원문 아래에 보일 줄. 같이 든 줄이 둘 이상이면 첫 줄이 발음, 하나뿐이면 번역으로 봄 (알송의 보통 차례).
    AI 로 번역했으면 가사에 든 번역 대신 그것 (하나뿐인 줄은 발음이었던 것)."""
    if not x.subs:
        return [x.tr] if trans and x.tr else []
    if x.tr:
        return (x.subs[:1] if pron else []) + ([x.tr] if trans else [])
    p, t = (x.subs[:1], x.subs[1:]) if len(x.subs) >= 2 else ([], x.subs)
    return (p if pron else []) + (t if trans else [])


@dataclass
class Row:
    t: float
    end: float                  # 다음 줄 시각
    text: str                   # '' = 간주 (점 세 개)
    subs: list[str]
    y: float = 0.0
    h: float = 0.0
    th: float = 0.0             # 원문 높이


def make_rows(lines: list[Line], pron: bool, trans: bool, duration: float = 0.0) -> list[Row]:
    rows: list[Row] = []
    if lines and lines[0].t > GAP_S:
        rows.append(Row(0.0, lines[0].t, "", []))
    for i, x in enumerate(lines):
        last = i + 1 == len(lines)
        end = max(duration, x.t + 5.0) if last else lines[i + 1].t
        if x.text:
            rows.append(Row(x.t, end, x.text, sub_lines(x, pron, trans)))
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

    def _settle(self):
        """크기를 다시 재고 지금 줄 자리로 바로."""
        self._layout()
        self.index = self.index_at(self.clock())
        self._from = self._to = self._target()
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

    def _margin(self) -> float:
        return max(16.0 if self.mini else 26.0, self.width() * (0.04 if self.mini else 0.06))

    def _text_width(self) -> float:
        return max(120.0, self.width() - 2 * self._margin())

    def _layout(self):
        px, w = self._px(), self._text_width()
        fm, fs = map(QFontMetricsF, self._fonts())
        box = QRectF(0, 0, w, 1e5)
        y = 0.0
        for r in self.rows:
            r.th = fm.boundingRect(box, WRAP, r.text).height() if r.text else px * 0.9
            r.h = r.th + sum(fs.boundingRect(box, WRAP, s).height() + px * 0.1 for s in r.subs)
            r.y = y
            y += r.h + px * 0.72

    def _target(self) -> float:
        """지금 줄이 화면의 40 % 높이 (작은 창은 가운데)에 오는 스크롤 위치."""
        if not self.rows:
            return 0.0
        r = self.rows[max(0, self.index)]
        return r.y + r.h / 2 - self.height() * (0.5 if self.mini else 0.40)

    def scroll_pos(self) -> float:
        u = min(1.0, (time.monotonic() - self._t0) / SCROLL_S)
        return self._from + (self._to - self._from) * (1 - (1 - u) ** 3)

    def _go(self, to: float):
        self._from, self._to, self._t0 = self.scroll_pos(), to, time.monotonic()

    # ---------- 시간 ----------
    def tick(self):
        now = time.monotonic()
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
        px, x, w, top, h = self._px(), self._margin(), self._text_width(), self.scroll_pos(), self.height()
        big, small = self._fonts()
        fs = QFontMetricsF(small)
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
            p.setFont(big)
            self._text(p, QRectF(x, y, w, r.th + 2), r.text, a, px)
            y += r.th
            p.setFont(small)
            for s in r.subs:
                y += px * 0.1
                sh = fs.boundingRect(QRectF(0, 0, w, 1e5), WRAP, s).height()
                self._text(p, QRectF(x, y, w, sh + 2), s, a * 0.85, px * SUB_K)
                y += sh

    def _text(self, p, r: QRectF, text: str, a: float, px: float, flags: int = WRAP):
        if not self.mini:
            p.setPen(QColor(255, 255, 255, round(255 * a)))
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
        q.setPen(QColor(255, 255, 255))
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
