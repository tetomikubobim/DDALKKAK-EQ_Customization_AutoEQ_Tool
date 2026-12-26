"""
노래방 점수판: 가사 위에 뜨는 무대. 점수가 0부터 올라가다가 (두구두구) 그림 · 별 · 한마디가 터져 나옴.
잘 부르면 빛살과 꽃가루, 못 부르면 비. 한 번 누르면 끝까지 보이고, 또 누르면 닫힘 (곡이 끝나 멈춰 있으면 다음 곡으로).
"""
from __future__ import annotations

import math
import random
import time

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QPushButton, QWidget

from ..core import karaoke
from ..core.paths import assets_dir
from . import theme
from .lyrics_view import WRAP, font
from .theme import role

SHOW_S = 15.0                    # 곡이 끝나고 뜬 점수판이 저절로 닫히기까지 (멈춰 두지 않았을 때)
COUNT_S = 1.8                    # 점수가 올라가는 동안
LINES = {"100": "…뭐야, 진짜 잘하잖아. 이번만 인정해 줄게.", "90": "제법인데? 조금만 더 하면 나만큼 하겠어.",
         "70": "나쁘지 않네~ 근데 그게 최선은 아니지?", "50": "음~ 반은 맞았고, 나머지 반은… 뭐였어, 방금 그거?",
         "30": "어라~? 혹시 다른 노래 부른 거야?", "0": "…마이크가 불쌍해. 처음부터 다시!",
         karaoke.NONE: "어? 안 불렀는데? 부끄러워서 그래~?"}
STARS = {"100": 5, "90": 4, "70": 3, "50": 2, "30": 1}
CONFETTI = {"100": 170, "90": 110, "70": 60, "50": 24}      # 꽃가루 수
RAIN = {"30": 40, "0": 80}


def _u(t: float, start: float, long: float) -> float:
    return max(0.0, min(1.0, (t - start) / long))


def _pop(u: float) -> float:
    """0 → 1, 살짝 넘쳤다가 돌아옴."""
    return 1 + 2.7 * (u - 1) ** 3 + 1.7 * (u - 1) ** 2


def _star(x: float, y: float, r: float, turn: float = 0.0) -> QPainterPath:
    path = QPainterPath()
    for i in range(10):
        a, q = turn - math.pi / 2 + i * math.pi / 5, r if i % 2 == 0 else r * 0.45
        (path.lineTo if i else path.moveTo)(x + q * math.cos(a), y + q * math.sin(a))
    path.closeSubpath()
    return path


class ResultCard(QWidget):
    def __init__(self, over: QWidget, again, go_on):
        """over = 덮을 칸, again() = 다시 부르기, go_on() = 닫힌 뒤 (멈춰 둔 곡이면 다음 곡으로)."""
        super().__init__(over)
        self._again, self._go_on = again, go_on
        self.score = karaoke.Score(0, 0, 0, 0)
        self.title = ""
        self._pic, self._shown, self._bits = QPixmap(), QPixmap(), []
        self._t0 = 0.0
        self.btn_again, self.btn_close = QPushButton("다시 부르기", self), role(QPushButton("닫기", self), "primary")
        self.btn_again.clicked.connect(lambda: (self.hide(), self._again()))
        self.btn_close.clicked.connect(lambda: self.leave())
        self._timer = QTimer(self)                           # 저절로 닫힘
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(lambda: self.leave())
        self._frame = QTimer(self)
        self._frame.setTimerType(Qt.TimerType.PreciseTimer)
        self._frame.timeout.connect(lambda: self._step())
        over.installEventFilter(self)
        self.hide()

    # ---------- 내용 ----------
    @property
    def tier(self) -> str:
        return self.score.tier

    def total_text(self) -> str:
        """지금 보이는 점수."""
        return "안 불렀어요" if self.tier == karaoke.NONE else str(round(self.score.total * (1 - (1 - _u(self.age(), 0.2, COUNT_S - 0.2)) ** 3)))

    def age(self) -> float:
        return time.monotonic() - self._t0

    def show_score(self, s: karaoke.Score, title: str, again: bool, auto: bool, wait: bool = False, more: bool = True):
        """auto = 저절로 닫힘, wait = 곡을 멈춰 두고 기다리는 중 (누르면 다음 곡. more = False 면 다음 곡 단추가 없는 앱이라 이어서 틂)."""
        self.score, self.title = s, title
        self._t0 = time.monotonic() - (COUNT_S if s.tier == karaoke.NONE else 0.0)
        self._pic = QPixmap(str(assets_dir() / "ui" / "karaoke" / f"{s.tier}.png"))
        g = random.Random(s.total)
        many, rain = CONFETTI.get(s.tier, 0), RAIN.get(s.tier, 0)
        self._bits = [(g.random(), g.random(), g.uniform(0.6, 1.4), g.random() * math.tau, g.randrange(len(theme.KARA_CONFETTI))) for _ in range(many or rain)]
        self.btn_again.setVisible(again)
        self.btn_close.setText("닫기" if not wait else "다음 곡  ▶" if more else "이어서 틀기  ▶")
        self.show()
        self.raise_()
        self._place()
        self._frame.start(16)
        if auto and not wait:
            self._timer.start(int(SHOW_S * 1000))
        else:
            self._timer.stop()

    def leave(self):
        self.hide()
        self._go_on()

    def _step(self):
        if self._frame.interval() == 16 and self.age() > COUNT_S + 5:      # 다 터진 뒤에는 천천히
            self._frame.setInterval(40)
        self.update()

    def hideEvent(self, e):  # noqa: N802
        self._frame.stop()
        self._timer.stop()
        super().hideEvent(e)

    # ---------- 자리 ----------
    def panel(self) -> QRectF:
        w, h = self.width(), self.height()
        side = self.side()
        pw, ph = min(w - 16.0, side * 1.25 + 400.0), min(h - 12.0, side + 56.0)
        return QRectF((w - pw) / 2, (h - ph) / 2, pw, ph)

    def side(self) -> float:
        return max(110.0, min(400.0, self.height() - 76.0, self.width() * 0.36))

    def _place(self):
        self.setGeometry(self.parentWidget().rect())
        dpr, n = self.devicePixelRatioF(), self.side()
        if not self._pic.isNull():
            self._shown = self._pic.scaled(round(n * dpr), round(n * dpr), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self._shown.setDevicePixelRatio(dpr)
        else:
            self._shown = QPixmap()
        r = self.panel()
        x = r.right() - theme.SP4
        for b in (self.btn_close, self.btn_again):
            size = b.sizeHint()
            x -= size.width()
            b.setGeometry(round(x), round(r.bottom() - theme.SP3 - size.height()), size.width(), size.height())
            x -= theme.SP2

    def eventFilter(self, o, e):  # noqa: N802
        if e.type() == QEvent.Type.Resize and self.isVisible():
            self._place()
        return super().eventFilter(o, e)

    def mousePressEvent(self, e):  # noqa: N802
        if self.age() < COUNT_S + 0.6:                       # 올라가는 중: 끝까지 보여 주기만
            self._t0 = time.monotonic() - COUNT_S - 0.7
            self.update()
        elif e.button() == Qt.MouseButton.LeftButton:
            self.leave()

    # ---------- 그리기 ----------
    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.TextAntialiasing)
        t, r, w, h = self.age(), self.panel(), float(self.width()), float(self.height())
        a, b = (QColor(c) for c in theme.KARA_TIERS[self.tier])
        up = _pop(_u(t, 0.0, 0.35)) if self.tier != karaoke.NONE else 1.0
        whole = QPainterPath()
        whole.addRoundedRect(QRectF(self.rect()), theme.RADIUS_CARD, theme.RADIUS_CARD)
        p.setClipPath(whole)
        dim = QColor(theme.KARA_BG)
        dim.setAlphaF(0.72 * _u(t, 0, 0.25) if self.tier != karaoke.NONE else 0.72)
        p.fillRect(self.rect(), dim)
        p.save()
        p.translate(w / 2, h / 2)
        p.scale(0.86 + 0.14 * up, 0.86 + 0.14 * up)
        p.translate(-w / 2, -h / 2)
        self._paint_panel(p, r, a, b, t)
        self._paint_pic(p, r, a, t)
        self._paint_text(p, r, a, b, t)
        p.restore()
        self._paint_bits(p, w, h, t - COUNT_S)

    def _paint_panel(self, p, r: QRectF, a, b, t):
        """어두운 무대 · 그림 뒤에서 도는 빛살 · 빛나는 테두리."""
        path = QPainterPath()
        path.addRoundedRect(r, 18, 18)
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, QColor(theme.KARA_PANEL[0]))
        g.setColorAt(1, QColor(theme.KARA_PANEL[1]))
        p.fillPath(path, g)
        c, on = self._center(r), _u(t, COUNT_S, 0.4)
        p.save()
        p.setClipPath(path, Qt.ClipOperation.IntersectClip)
        glow = QRadialGradient(c, r.height() * 1.1)
        for at, alpha in ((0.0, 0.25 + 0.35 * on), (1.0, 0.0)):
            q = QColor(a)
            q.setAlphaF(alpha)
            glow.setColorAt(at, q)
        p.fillRect(r, glow)
        if on > 0 and self.tier in STARS:
            far, n = r.width() * 0.95, 14                    # 하나씩 · 부드럽게 다듬지 않고 (한꺼번에 그리면 10배 느림)
            fade = QRadialGradient(c, far)
            for at, alpha in ((0.0, 0.24 * on), (1.0, 0.0)):
                q = QColor(b)
                q.setAlphaF(alpha)
                fade.setColorAt(at, q)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fade)
            for i in range(n):
                ang = t * 0.18 + i / n * math.tau
                p.drawConvexPolygon([c, c + QPointF(far * math.cos(ang), far * math.sin(ang)), c + QPointF(far * math.cos(ang + 0.21), far * math.sin(ang + 0.21))])
        p.restore()
        for wide, alpha in ((9, 0.10), (5, 0.20), (2, 0.95)):
            line = QLinearGradient(r.topLeft(), r.bottomRight())
            s = 0.5 + 0.5 * math.sin(t * 1.6)
            for at, col in ((0.0, a), (0.35 + 0.3 * s, b), (1.0, a)):
                q = QColor(col)
                q.setAlphaF(alpha)
                line.setColorAt(at, q)
            p.setPen(QPen(line, wide))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)

    def _center(self, r: QRectF) -> QPointF:
        return QPointF(r.x() + 28 + self.side() / 2, r.center().y())

    def _paint_pic(self, p, r: QRectF, a, t):
        """그림: 점수가 다 올라갈 때까지는 물음표, 그다음 튀어나옴."""
        c, n, u = self._center(r), self.side() - 16, _u(t, COUNT_S, 0.45)
        p.save()
        p.translate(c)
        if u <= 0:
            p.rotate(2.0 * math.sin(t * 34) * _u(t, 0.2, 1.4))      # 두구두구
            box = QRectF(-n / 2, -n / 2, n, n)
            q = QColor(theme.KARA_TEXT)
            q.setAlphaF(0.10)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(q)
            p.drawRoundedRect(box, 16, 16)
            p.setPen(a)
            p.setFont(font(n * 0.5, QFont.Weight.Black))
            p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), "?")
        else:
            k = max(0.02, _pop(u))
            p.rotate(-3.0 + 1.2 * math.sin(t * 1.3) - 14 * (1 - u))
            p.scale(k, k)
            edge = 7.0
            box = QRectF(-n / 2, -n / 2, n, n)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 70))
            p.drawRoundedRect(box.translated(3, 7), 18, 18)
            p.setBrush(QColor(theme.KARA_TEXT))              # 흰 테두리 스티커
            p.drawRoundedRect(box, 18, 18)
            inner = box.adjusted(edge, edge, -edge, -edge)
            path = QPainterPath()
            path.addRoundedRect(inner, 13, 13)
            if not self._shown.isNull():
                p.setClipPath(path, Qt.ClipOperation.IntersectClip)
                p.drawPixmap(inner, self._shown, QRectF(self._shown.rect()))
        p.restore()

    def _paint_text(self, p, r: QRectF, a, b, t):
        none, on = self.tier == karaoke.NONE, _u(t, COUNT_S, 0.35)
        x = r.x() + 28 + self.side() + 26
        w = r.right() - 24 - x
        low = self.btn_close.geometry().top() - 6.0          # 단추 위까지
        k = max(0.62, min(1.25, (low - r.y() - 16) / 262))      # 낮은 창에서는 줄임
        white, soft = QColor(theme.KARA_TEXT), QColor(theme.KARA_TEXT)
        soft.setAlphaF(0.66)
        y = r.y() + 16 * k + max(0.0, (low - r.y() - 16 - 262 * k) / 2)
        f = font(14 * k + 1, QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(soft)
        p.drawText(QRectF(x, y, w, 22 * k), int(Qt.AlignmentFlag.AlignVCenter), QFontMetricsF(f).elidedText(self.title, Qt.TextElideMode.ElideRight, w))
        y += 24 * k
        # 점수: 색이 흐르는 큰 숫자
        big = font((44 if none else 92) * k, QFont.Weight.Black)
        text, fm = self.total_text(), QFontMetricsF(big)
        jump = 1 + 0.16 * math.sin(math.pi * on) if on < 1 else 1.0
        path = QPainterPath()
        path.addText(0, 0, big, text)
        box = path.boundingRect()
        tall = 92 * k
        p.save()
        p.translate(x + box.width() * 0.5, y + tall * 0.5)
        p.scale(jump, jump)
        p.translate(-box.center().x(), -box.center().y())
        for wide, alpha in ((16 * k, 0.12), (9 * k, 0.22)):
            q = QColor(a)
            q.setAlphaF(alpha)
            p.strokePath(path, QPen(q, wide, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        g = QLinearGradient(box.topLeft(), box.bottomRight())
        g.setColorAt(0, QColor(theme.KARA_TEXT))
        g.setColorAt(0.45, b)
        g.setColorAt(1, a)
        p.fillPath(path, g)
        p.restore()
        if not none:
            p.setFont(font(26 * k))
            p.setPen(white)
            p.drawText(QPointF(x + max(box.width(), fm.horizontalAdvance(str(self.score.total))) + 14 * k, y + tall * 0.5 + box.height() / 2), "점")
            size = min(15 * k, (w - 210 * k) / 11)               # 별
            for i in range(5) if size > 6 else ():
                u = _u(t, COUNT_S + 0.15 + i * 0.13, 0.3)
                lit = i < STARS.get(self.tier, 0)
                q = QColor(b if lit else theme.KARA_TEXT)
                q.setAlphaF(1.0 if lit and u > 0 else 0.15)
                p.fillPath(_star(x + w - size * (1.1 + 2.2 * (4 - i)), y + tall * 0.5, size * (_pop(u) if lit and u > 0 else 1.0), (1 - u) * 1.5 if lit else 0), q)
        y += tall + 8 * k
        if not none:                                         # 음정 · 박자 · 따라 부른 만큼
            f = font(13 * k + 1, QFont.Weight.DemiBold)
            p.setFont(f)
            name_w = QFontMetricsF(f).horizontalAdvance("따라 부른 만큼") + 12
            for i, (name, v) in enumerate((("음정", self.score.pitch), ("박자", self.score.timing), ("따라 부른 만큼", self.score.sung))):
                row = QRectF(x, y + i * 24 * k, w, 24 * k)
                u = 1 - (1 - _u(t, 0.3 + i * 0.25, 1.0)) ** 3
                p.setPen(soft)
                p.drawText(row, int(Qt.AlignmentFlag.AlignVCenter), name)
                p.setPen(white)
                p.drawText(row, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight), "랩" if v < 0 else str(round(v * u)))
                bar = QRectF(x + name_w, row.center().y() - 4 * k, max(20.0, w - name_w - 40), 8 * k)
                p.setPen(Qt.PenStyle.NoPen)
                q = QColor(theme.KARA_TEXT)
                q.setAlphaF(0.14)
                p.setBrush(q)
                p.drawRoundedRect(bar, 4 * k, 4 * k)
                g = QLinearGradient(bar.topLeft(), bar.topRight())
                g.setColorAt(0, a)
                g.setColorAt(1, b)
                p.setBrush(g)
                if v > 0:
                    p.drawRoundedRect(QRectF(bar.x(), bar.y(), max(bar.height(), bar.width() * v / 100 * u), bar.height()), 4 * k, 4 * k)
            y += 3 * 24 * k + 8 * k
        if on > 0:                                           # 한마디 (말풍선)
            f = font(15 * k + 1, QFont.Weight.Bold)
            p.setFont(f)
            flags = WRAP | int(Qt.AlignmentFlag.AlignVCenter)
            need = QFontMetricsF(f).boundingRect(QRectF(0, 0, w - 28, 500), flags, LINES[self.tier])
            bub = QRectF(x, y, need.width() + 28, min(need.height() + 14, max(24.0, low - y)))
            p.setOpacity(on)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(white)
            tail = QPainterPath()
            tail.addRoundedRect(bub, 11, 11)
            tip = QPainterPath(QPointF(bub.x() + 3, bub.center().y() - 7))
            tip.lineTo(bub.x() - 11, bub.center().y() + 2)
            tip.lineTo(bub.x() + 3, bub.center().y() + 7)
            p.drawPath(tail.united(tip))
            p.setPen(QColor(theme.KARA_PANEL[0]))
            p.drawText(bub.adjusted(14, 0, -12, 0), flags, LINES[self.tier])
            p.setOpacity(1.0)

    def _paint_bits(self, p, w, h, t):
        """꽃가루 (위에서 흩날림) · 비."""
        if t <= 0 or not self._bits:
            return
        rain = self.tier in RAIN
        if rain:
            q = QColor(theme.KARA_TIERS[self.tier][1])
            q.setAlphaF(0.35 * _u(t, 0, 0.6))
            p.setPen(QPen(q, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for x, y, v, _a, _c in self._bits:
                yy = (y + t * v * 0.9) % 1.15 * h - 20
                p.drawLine(QPointF(x * w, yy), QPointF(x * w - 3, yy + 16 * v))
            return
        p.setPen(Qt.PenStyle.NoPen)
        for i, (x, y, v, ang, c) in enumerate(self._bits):
            yy = -0.08 - y * 0.9 + t * v * 0.30              # 한 번 쏟아지고 끝
            if self.tier == "100":
                yy = (yy + 1) % 1.25 - 0.1 if yy > 0 else yy      # 100 은 계속
            if not -0.1 < yy < 1.05:
                continue
            p.save()
            p.translate((x + 0.02 * math.sin(t * 2 * v + ang)) * w, yy * h)
            p.rotate(math.degrees(ang + t * 3 * v))
            p.scale(1.0, 0.25 + 0.75 * abs(math.cos(t * 5 * v + ang)))      # 팔랑거림
            p.setBrush(QColor(theme.KARA_CONFETTI[c]))
            if i % 4 == 0:
                p.drawPath(_star(0, 0, 7 * v))
            elif i % 4 == 1:
                p.drawEllipse(QPointF(0, 0), 4 * v, 4 * v)
            else:
                p.drawRect(QRectF(-4 * v, -6 * v, 8 * v, 12 * v))
            p.restore()


class ScoreList(QWidget):
    """이번에 노래방을 켠 뒤로 끝까지 부른 곡들의 점수. 곡을 누르면 그 점수판, 바깥을 누르면 닫힘."""

    ROW = 58.0

    def __init__(self, over: QWidget, pick):
        """pick(번호) = 곡을 누름."""
        super().__init__(over)
        self._pick, self.songs, self._scroll, self._hover = pick, [], 0.0, -1
        self._faces: dict[tuple, QPixmap] = {}
        self.btn_close = role(QPushButton("닫기", self), "primary")
        self.btn_close.clicked.connect(lambda: self.hide())
        self.setMouseTracking(True)
        over.installEventFilter(self)
        self.hide()

    def open(self, songs: list[tuple[str, karaoke.Score]]):
        """songs = 부른 차례대로 (제목, 점수). 화면에는 최근 것부터."""
        self.songs, self._scroll, self._hover = songs, 0.0, -1
        self.show()
        self.raise_()
        self._place()

    # ---------- 자리 ----------
    def panel(self) -> QRectF:
        w, h = self.width(), self.height()
        pw, ph = min(w - 16.0, 620.0), min(h - 12.0, 62 + 58 + self.ROW * max(1, len(self.songs)))
        return QRectF((w - pw) / 2, (h - ph) / 2, pw, ph)

    def body(self) -> QRectF:
        return self.panel().adjusted(14, 62, -14, -58)

    def row(self, k: int) -> QRectF:
        """위에서 k 번째 줄."""
        b = self.body()
        return QRectF(b.x(), b.y() + k * self.ROW - self._scroll, b.width(), self.ROW - 6)

    def _at(self, pos) -> int:
        """누른 곡 번호 (songs 의), 없으면 -1."""
        if self.body().contains(pos):
            for k in range(len(self.songs)):
                if self.row(k).contains(pos):
                    return len(self.songs) - 1 - k
        return -1

    def _place(self):
        self.setGeometry(self.parentWidget().rect())
        size, r = self.btn_close.sizeHint(), self.panel()
        self.btn_close.setGeometry(round(r.right() - 16 - size.width()), round(r.bottom() - 11 - size.height()), size.width(), size.height())
        self._wheel(0.0)

    def _wheel(self, d: float):
        self._scroll = max(0.0, min(self._scroll + d, len(self.songs) * self.ROW - self.body().height()))
        self.update()

    def eventFilter(self, o, e):  # noqa: N802
        if e.type() == QEvent.Type.Resize and self.isVisible():
            self._place()
        return super().eventFilter(o, e)

    def wheelEvent(self, e):  # noqa: N802
        self._wheel(-e.angleDelta().y() * 0.5)
        e.accept()

    def mouseMoveEvent(self, e):  # noqa: N802
        i = self._at(e.position())
        if i != self._hover:
            self._hover = i
            self.setCursor(Qt.CursorShape.PointingHandCursor if i >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()

    def mousePressEvent(self, e):  # noqa: N802
        i = self._at(e.position())
        if i >= 0:
            self.hide()
            self._pick(i)
        elif not self.panel().contains(e.position()):
            self.hide()

    # ---------- 그리기 ----------
    def _face(self, tier: str, n: float) -> QPixmap:
        dpr = self.devicePixelRatioF()
        key = (tier, round(n * dpr))
        if key not in self._faces:
            pm = QPixmap(str(assets_dir() / "ui" / "karaoke" / f"{tier}.png")).scaled(
                key[1], key[1], Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            pm.setDevicePixelRatio(dpr)
            self._faces[key] = pm
        return self._faces[key]

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.TextAntialiasing)
        whole, path, r = QPainterPath(), QPainterPath(), self.panel()
        whole.addRoundedRect(QRectF(self.rect()), theme.RADIUS_CARD, theme.RADIUS_CARD)
        dim, white, soft = QColor(theme.KARA_BG), QColor(theme.KARA_TEXT), QColor(theme.KARA_TEXT)
        dim.setAlphaF(0.72)
        soft.setAlphaF(0.62)
        p.fillPath(whole, dim)
        path.addRoundedRect(r, 18, 18)
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, QColor(theme.KARA_PANEL[0]))
        g.setColorAt(1, QColor(theme.KARA_PANEL[1]))
        p.fillPath(path, g)
        a, b = (QColor(c) for c in theme.KARA_TIERS["90"])
        line = QLinearGradient(r.topLeft(), r.bottomRight())
        line.setColorAt(0, a)
        line.setColorAt(1, b)
        p.strokePath(path, QPen(line, 2))
        mid, right = int(Qt.AlignmentFlag.AlignVCenter), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
        head = QRectF(r.x() + 22, r.y() + 12, r.width() - 44, 40)
        p.setPen(white)
        p.setFont(font(20, QFont.Weight.Black))
        p.drawText(head, mid, "이번에 부른 노래")
        best = max((s.total for _t, s in self.songs), default=0)
        p.setPen(soft)
        p.setFont(font(14, QFont.Weight.DemiBold))
        p.drawText(head, right, f"{len(self.songs)}곡  ·  평균 {round(sum(s.total for _t, s in self.songs) / max(1, len(self.songs)))}점")
        body = self.body()
        p.setClipRect(body)
        for k in range(len(self.songs)):
            i, q = len(self.songs) - 1 - k, self.row(k)
            if not q.intersects(body):
                continue
            title, s = self.songs[i]
            none, back = s.tier == karaoke.NONE, QColor(theme.KARA_TEXT)
            back.setAlphaF(0.14 if i == self._hover else 0.07)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(back)
            p.drawRoundedRect(q, 12, 12)
            n, face = q.height() - 8, QPainterPath()
            at = QRectF(q.x() + 46, q.y() + 4, n, n)
            p.setPen(soft)
            p.setFont(font(15, QFont.Weight.Bold))
            p.drawText(QRectF(q.x(), q.y(), 46, q.height()), int(Qt.AlignmentFlag.AlignCenter), str(i + 1))
            face.addEllipse(at)
            p.save()
            p.setClipPath(face, Qt.ClipOperation.IntersectClip)
            pm = self._face(s.tier, n)
            p.drawPixmap(at, pm, QRectF(pm.rect()))
            p.restore()
            f = font(26, QFont.Weight.Black)
            p.setFont(f)
            p.setPen(QColor(theme.KARA_TIERS[s.tier][1]))
            p.drawText(q.adjusted(0, 0, -16, 0), right, "–" if none else str(s.total))
            left = q.right() - 74
            if s.total == best and not none:
                p.setFont(font(12, QFont.Weight.Bold))
                p.setPen(QColor(theme.KARA_TIERS["100"][0]))
                p.drawText(QRectF(left - 44, q.y(), 44, q.height()), right, "★ 최고")
                left -= 50
            f = font(16, QFont.Weight.DemiBold)
            p.setFont(f)
            p.setPen(white)
            w = left - at.right() - 20
            p.drawText(QRectF(at.right() + 12, q.y(), w, q.height()), mid, QFontMetricsF(f).elidedText(title, Qt.TextElideMode.ElideRight, w))
