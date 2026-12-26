"""
'밤의 스튜디오' 꾸밈: 딸깍 인핸서 · 딸깍 진공관 카드의 어두운 판 · 빛나는 노브 · 스위치 · 진공관 두 개 · 왜곡 막대.
앱이 밝든 어둡든 늘 같은 모습. 색은 theme.py 의 NIGHT_*, 글자 색은 theme.py 의 QFrame#nightCard 규칙.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QBrush, QColor, QConicalGradient, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient)
from PySide6.QtWidgets import QCheckBox, QSizePolicy, QWidget

from . import theme


def _c(color: str, a: float = 1.0) -> QColor:
    c = QColor(color)
    c.setAlphaF(max(0.0, min(1.0, a)))
    return c


def _lin(x0, y0, x1, y1, *stops) -> QBrush:
    g = QLinearGradient(x0, y0, x1, y1)
    for t, c in stops:
        g.setColorAt(t, QColor(c))
    return QBrush(g)


def _rad(x, y, r, *stops) -> QBrush:
    g = QRadialGradient(x, y, r)
    for t, c in stops:
        g.setColorAt(t, QColor(c))
    return QBrush(g)


def _rect(p, r: QRectF, q: float, brush=None, pen=None, w: float = 1):
    p.setBrush(brush if brush is not None else Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(pen), w) if pen is not None else Qt.PenStyle.NoPen)
    p.drawRoundedRect(r, q, q)


def _dot(p, x, y, r, brush=None, pen=None, w: float = 1):
    p.setBrush(brush if brush is not None else Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QColor(pen), w) if pen is not None else Qt.PenStyle.NoPen)
    p.drawEllipse(QPointF(x, y), r, r)


def _pixmap(size: QSize, dpr: float) -> QPixmap:
    m = QPixmap(round(size.width() * dpr), round(size.height() * dpr))
    m.setDevicePixelRatio(dpr)
    m.fill(Qt.GlobalColor.transparent)
    return m


def _painter(target) -> QPainter:
    p = QPainter(target)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    return p


# ---------- 판 ----------
def panel(size: QSize, dpr: float, tint: str) -> QPixmap:
    """카드 바탕: 어두운 판에 위에서 번지는 빛과 가는 줄무늬."""
    m = _pixmap(size, dpr)
    p = _painter(m)
    r, q = QRectF(0.5, 0.5, size.width() - 1, size.height() - 1), theme.RADIUS_CARD
    _rect(p, r, q, _lin(0, 0, 0, r.bottom(), (0, theme.NIGHT_PANEL[0]), (1, theme.NIGHT_PANEL[1])), theme.NIGHT_EDGE)
    path = QPainterPath()
    path.addRoundedRect(r, q, q)
    p.save()
    p.setClipPath(path)
    p.fillRect(r, _rad(r.center().x(), -40, r.width() * 0.55, (0, _c(tint, 0.22)), (1, _c(tint, 0))))
    p.setPen(QPen(_c("white", 0.018), 1))
    for y in range(0, size.height(), 3):
        p.drawLine(0, y, size.width(), y)
    p.restore()
    _rect(p, r.adjusted(1, 1, -1, -1), q - 1, None, _c("white", 0.09))
    p.end()
    return m


# ---------- 노브 ----------
def paint_dial(d):
    """block_editors.Dial 을 빛나는 테두리로. 각도는 Dial 과 같음 (마우스가 읽는 자리와 같게)."""
    s, on = float(min(d.width(), d.height())), d.isEnabled()
    x, y = d.width() / 2, d.height() / 2
    big = s / 2 - 5
    r = big - max(6.5, s * 0.085)
    k = d.glow if on else theme.NIGHT_OFF
    p = _painter(d)
    box = QRectF(x - big, y - big, big * 2, big * 2)

    def arc(a, b, c, w):
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(c, w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(box, round(a * 16), round((b - a) * 16))

    def at(deg, dist):
        t = math.radians(deg)
        return QPointF(x + dist * math.cos(t), y - dist * math.sin(t))
    arc(d.START, d.START - d.SWEEP, _c(theme.NIGHT_GROOVE), 3)
    zero = 0 if d.minimum() < 0 < d.maximum() else d.minimum()
    now = d._angle(d.value())
    if d.value() != zero:
        if on:
            arc(d._angle(zero), now, _c(k, 0.28), 8)
        arc(d._angle(zero), now, _c(k), 3)
    if d.mark is not None:
        m = at(d._angle(d.mark), big)
        _dot(p, m.x(), m.y(), 2.4, _c(theme.NIGHT_TEXT if on else theme.NIGHT_OFF))
    for i in range(5, 0, -1):                             # 그림자
        _dot(p, x, y + 1.5 + i * 0.5, r + i * 0.4, _c("black", 0.09))
    hot = on and (d.underMouse() or d.hasFocus())
    a, b, c = theme.NIGHT_KNOB
    _dot(p, x, y, r, _lin(x, y - r, x, y + r, (0, a), (0.5, b), (1, c)), k if hot else theme.NIGHT_EDGE)
    g = QConicalGradient(x, y, 90)
    for i in range(9):
        g.setColorAt(i / 8, QColor(theme.NIGHT_CAP[i % 2]))
    _dot(p, x, y, r * 0.74, QBrush(g), theme.NIGHT_EDGE)
    lines = ((_c(k, 0.4), 6), (_c("white"), 2.4)) if on else ((_c(k), 2.4),)
    for color, w in lines:
        p.setPen(QPen(color, w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(at(now, r * 0.5), at(now, r * 0.84))
    p.end()


# ---------- 스위치 ----------
class LedCheck(QCheckBox):
    """이름 앞의 작은 불빛을 눌러 켜고 끔."""

    def __init__(self, text: str, glow: str):
        super().__init__(text)
        self.glow = glow
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def sizeHint(self) -> QSize:  # noqa: N802
        f = self.fontMetrics()
        return QSize(f.horizontalAdvance(self.text()) + 25, max(20, f.height() + 4))

    minimumSizeHint = sizeHint

    def hitButton(self, pos) -> bool:  # noqa: N802
        return self.rect().contains(pos)

    def paintEvent(self, _e):  # noqa: N802
        p = _painter(self)
        on, hot, y = self.isChecked() and self.isEnabled(), self.underMouse() or self.hasFocus(), self.height() / 2
        if on:
            _dot(p, 10, y, 9, _rad(10, y, 9, (0, _c(self.glow, 0.7)), (1, _c(self.glow, 0))))
            _dot(p, 10, y, 4.2, _c(self.glow))
        else:
            _dot(p, 10, y, 4, _c(theme.NIGHT_GROOVE), theme.NIGHT_TEXT if hot else theme.NIGHT_TEXT3, 1.2)
        p.setPen(QColor(theme.NIGHT_TEXT if hot else theme.NIGHT_TEXT2 if on else theme.NIGHT_TEXT3))
        p.drawText(self.rect().adjusted(22, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())
        p.end()


class Switch(QCheckBox):
    """밀어서 켜는 모양의 전원. 글자는 화면 읽기 프로그램에만."""

    def __init__(self, text: str, glow: str):
        super().__init__(text)
        self.glow = glow
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(46, 24)

    minimumSizeHint = sizeHint

    def hitButton(self, pos) -> bool:  # noqa: N802
        return self.rect().contains(pos)

    def paintEvent(self, _e):  # noqa: N802
        p = _painter(self)
        on, hot, y = self.isChecked(), self.underMouse() or self.hasFocus(), self.height() / 2
        _rect(p, QRectF(3, y - 10, 40, 20), 10, _c(self.glow, 0.38) if on else _c(theme.NIGHT_GROOVE),
              theme.NIGHT_TEXT if hot else self.glow if on else theme.NIGHT_TEXT3)
        _dot(p, 33 if on else 13, y, 7, _c("white" if on else theme.NIGHT_TEXT3))
        p.end()


# ---------- 진공관 ----------
def _bottle(hw: float, h: float) -> QPainterPath:
    """항아리 모양 유리 (어깨에서 좁아졌다가 둥글게 끝남). 가운데 x = 0, 위 y = 0."""
    side = (((0.62, 0.74), (1.0, 0.68), (1.0, 0.5)), ((1.0, 0.33), (0.76, 0.3), (0.74, 0.2)), ((0.72, 0.06), (0.44, 0.0), (0.0, 0.0)))
    path = QPainterPath(QPointF(0.56 * hw, 0.82 * h))
    for c in side:
        path.cubicTo(*(QPointF(x * hw, y * h) for x, y in c))
    pts = [(0.56, 0.82)] + [q for c in side for q in c]                   # 왼쪽은 거꾸로 되짚음
    back = [(-x, y) for x, y in reversed(pts)][1:]
    for i in range(0, len(back), 3):
        path.cubicTo(*(QPointF(x * hw, y * h) for x, y in back[i:i + 3]))
    path.closeSubpath()
    return path


def _tube(p: QPainter, h: float, g: float):
    """세운 항아리 진공관 하나를 (0, 0) 부터 아래로 h 만큼 그림. g = 밝기 0 ~ 1."""
    t = theme.NIGHT_TUBE
    lit, hw = t["lit"], h * 0.225
    ay, ah = h * 0.335, h * 0.31                                          # 양극판
    if g:
        for i in range(3):
            q = h * (0.32 + 0.16 * i)
            _dot(p, 0, ay + ah / 2, q, _rad(0, ay + ah / 2, q, (0, _c(lit, 0.32 * g / (i + 1))), (1, _c(lit, 0))))
    pin = _lin(-hw * 0.5, 0, hw * 0.5, 0, (0, t["pin"][0]), (0.5, t["pin"][1]), (1, t["pin"][0]))
    for x in (-0.44, -0.2, 0.2, 0.44):                                    # 핀, 가운데 열쇠
        _rect(p, QRectF(hw * x - hw * 0.045, h * 0.94, hw * 0.09, h * 0.05), 1, pin)
    _rect(p, QRectF(-hw * 0.09, h * 0.94, hw * 0.18, h * 0.06), 2, _c(t["base"][1]))
    env = _bottle(hw, h)
    p.fillPath(env, _lin(-hw, 0, hw, 0, (0, _c(t["glass"][0], 0.62)), (0.5, _c(t["glass"][1], 0.55)), (1, _c(t["glass"][0], 0.62))))
    p.save()
    p.setClipPath(env)
    _dot(p, 0, ay + ah / 2, h * 0.3, _rad(0, ay + ah / 2, h * 0.3, (0, _c(lit, 0.8 * g)), (1, _c(lit, 0))))
    p.setPen(QPen(_c(t["wire"], 0.7), 1.2))
    for x in (-0.52, -0.18, 0.18, 0.52):                                  # 기둥과 다리
        p.drawLine(QPointF(hw * x, ay - h * 0.05), QPointF(hw * x, ay + ah + h * 0.03))
        p.drawLine(QPointF(hw * x, ay + ah + h * 0.03), QPointF(hw * x * 0.62, h * 0.82))
    _rect(p, QRectF(-hw * 0.4, h * 0.735, hw * 0.8, h * 0.1), hw * 0.1,   # 유리 받침
          _lin(-hw * 0.4, 0, hw * 0.4, 0, (0, _c("white", 0.16)), (0.5, _c("white", 0.05)), (1, _c("white", 0.14))))
    for y in (ay - h * 0.03, ay + ah + h * 0.008):                        # 운모판
        _rect(p, QRectF(-hw * 0.84, y, hw * 1.68, h * 0.02), 1, _c(t["mica"], 0.72))
    for sx in (-1, 1):                                                    # 양극판 둘: 구멍으로 불빛이 보임
        r = QRectF(hw * (0.05 if sx > 0 else -0.75), ay, hw * 0.7, ah)
        a, b, c = t["plate"]
        _rect(p, r, 1.5, _lin(r.x(), 0, r.right(), 0, (0, a), (0.45, b), (1, c)))
        _rect(p, r, 1.5, _lin(0, 0, sx * hw * 0.75, 0, (0, _c(lit, 0.42 * g)), (1, _c(lit, 0.05 * g))))
        p.setPen(QPen(_c("black", 0.35), 1))
        p.drawLine(QPointF(r.center().x(), r.y() + 1), QPointF(r.center().x(), r.bottom() - 1))
        for k in range(5):
            for x in (0.27, 0.73):
                cx, cy, q = r.x() + r.width() * x, r.y() + r.height() * (k + 0.5) / 5, hw * 0.075
                _dot(p, cx, cy, q, _c("black", 0.72))
                if g:
                    _dot(p, cx, cy, q * 2.4, _rad(cx, cy, q * 2.4, (0, _c(lit, 0.6 * g)), (1, _c(lit, 0))))
                    _dot(p, cx, cy, q * 0.85, _c(t["hot"], 0.85 * g))
    for x in (-0.4, 0.4):                                                 # 양극판 위로 나온 히터 끝
        for color, a, w in ((lit, 0.5 * g + 0.08, 5), (t["hot"] if g > 0.12 else t["cold"], 0.35 + 0.65 * g, 1.8)):
            p.setPen(QPen(_c(color, a), w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(hw * x, ay - h * 0.045), QPointF(hw * x, ay - h * 0.06))
    y = h * 0.8                                                           # 아래쪽 은빛 게터
    p.fillRect(QRectF(-hw, h * 0.69, hw * 2, h * 0.14), _lin(0, h * 0.69, 0, h * 0.82, (0, _c(t["getter"][1], 0)), (1, _c(t["getter"][1], 0.62))))
    _dot(p, -hw * 0.34, y, hw * 0.42, _rad(-hw * 0.34, y, hw * 0.42, (0, _c(t["getter"][0], 0.55)), (1, _c(t["getter"][0], 0))))
    _dot(p, 0, y, hw * 0.9, _rad(0, y, hw * 0.9, (0, _c(t["warm"], 0.34 * g)), (1, _c(lit, 0))))
    p.setBrush(Qt.BrushStyle.NoBrush)                                     # 유리에 비친 빛: 윤곽을 따라
    for k, a, w in ((0.86, 0.5, 0.085), (-0.9, 0.2, 0.05)):
        shine = QPainterPath(QPointF(-hw * k * 0.86, h * 0.62))
        shine.cubicTo(-hw * k, h * 0.54, -hw * k, h * 0.44, -hw * k * 0.86, h * 0.375)
        p.setPen(QPen(_c("white", a), hw * w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPath(shine)
        shine = QPainterPath(QPointF(-hw * k * 0.7, h * 0.22))
        shine.cubicTo(-hw * k * 0.7, h * 0.13, -hw * k * 0.58, h * 0.07, -hw * k * 0.36, h * 0.04)
        p.drawPath(shine)
    p.restore()
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(_c("white", 0.36), 1.1))
    p.drawPath(env)
    r = QRectF(-hw * 0.64, h * 0.81, hw * 1.28, h * 0.135)                # 받침
    a, b, c = t["base"]
    _rect(p, r, 3, _lin(r.x(), 0, r.right(), 0, (0, a), (0.35, b), (1, c)))
    p.fillRect(QRectF(r.x(), r.y() + r.height() * 0.2, r.width(), 1.4), _c(t["ring"], 0.75))


class TubeWindow(QWidget):
    """유리창 안에 나란히 선 진공관 두 개. set_glow(0 ~ 1) 로 밝기 — 천천히 달아오르고 식음."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(200, 176)
        self.setMaximumWidth(330)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.target = self.glow = 0.0
        self._cache: tuple | None = None                  # (크기, 배율, 꺼진 그림, 켜진 그림)
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._step)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(320, 184)

    def set_glow(self, g: float):
        self.target = max(0.0, min(1.0, g))
        if not self.isVisible():
            self.glow = self.target
        elif abs(self.target - self.glow) > 0.01 and not self._timer.isActive():
            self._timer.start()

    def _step(self):
        d = self.target - self.glow
        if abs(d) <= 0.01 or not self.isVisible():
            self.glow = self.target
            self._timer.stop()
        else:
            self.glow += d * (0.35 if d > 0 else 0.12)
        self.update()

    def _picture(self, g: float, dpr: float) -> QPixmap:
        m = _pixmap(self.size(), dpr)
        p = _painter(m)
        r = QRectF(0.7, 0.7, self.width() - 1.4, self.height() - 1.4)
        _rect(p, r, 12, _lin(0, 0, 0, r.bottom(), (0, theme.NIGHT_WELL[0]), (1, theme.NIGHT_WELL[1])))
        path = QPainterPath()
        path.addRoundedRect(r, 12, 12)
        p.save()
        p.setClipPath(path)
        lit = theme.NIGHT_TUBE["lit"]
        p.fillRect(r, _rad(r.center().x(), r.center().y(), r.width() * 0.6, (0, _c(lit, 0.36 * g)), (1, _c(lit, 0))))
        h = r.height() - 16
        p.translate(r.center().x(), 9)
        for x in (-0.32, 0.32):
            p.save()
            p.translate(x * h, 0)
            _tube(p, h, g)
            p.restore()
        p.restore()
        _rect(p, r.adjusted(6, 5, -6, -r.height() * 0.62), 9, _lin(0, 0, 0, r.height() * 0.4, (0, _c("white", 0.10)), (1, _c("white", 0))))
        _rect(p, r, 12, None, theme.NIGHT_GROOVE, 1.4)
        p.end()
        return m

    def paintEvent(self, _e):  # noqa: N802
        dpr = self.devicePixelRatioF()
        if self._cache is None or self._cache[:2] != (self.size(), dpr):
            self._cache = (self.size(), dpr, self._picture(0.0, dpr), self._picture(1.0, dpr))
        p = QPainter(self)
        p.drawPixmap(0, 0, self._cache[2])
        p.setOpacity(self.glow)                           # 꺼진 그림 위에 켜진 그림을 밝기만큼
        p.drawPixmap(0, 0, self._cache[3])
        p.end()


class LedBar(QWidget):
    """왜곡 막대: 초록 8칸 · 주황 4칸 · 빨강 4칸. steps = 켜진 칸."""
    COLORS = (8, 4, 4)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.steps = 0
        self.setFixedSize(180, 42)

    def set_steps(self, n: int):
        if n != self.steps:
            self.steps = n
            self.update()

    def paintEvent(self, _e):  # noqa: N802
        p = _painter(self)
        colors = [c for c, n in zip((theme.NIGHT_GREEN, theme.NIGHT_ORANGE, theme.NIGHT_RED), self.COLORS) for _ in range(n)]
        for i, c in enumerate(colors):
            r, on = QRectF(4 + i * 11, 4, 8, 34), i < self.steps
            if on:
                _rect(p, r.adjusted(-3, -3, 3, 3), 4, _c(c, 0.18))
            _rect(p, r, 2, _c(c, 1 if on else 0.16))
        p.end()
