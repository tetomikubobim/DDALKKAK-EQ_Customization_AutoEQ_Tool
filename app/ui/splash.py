"""
시작 화면: 둥근 카드 + 원형 그림(로즈 링) + 이름·버전 + 로딩 문구 + 얇은 진행 막대.

main.py 가 무거운 모듈(numpy·scipy·화면)을 불러오기 전에 띄우고, 단계마다 step() 으로 문구·막대를 바꿈.
불러오는 동안은 이벤트 루프가 멈춰 있어서 애니메이션 대신 단계별로 다시 그림 (step 이 바로 repaint).
메인 창이 뜨면 finish() — 살짝 흐려지며 닫힘.
PySide6 만 씀 (numpy 등 무거운 import 금지 — 그래야 바로 뜸).
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QRectF, QPropertyAnimation, QEasingCurve, QTimer
from PySide6.QtGui import QPainter, QColor, QPixmap, QFont, QPainterPath, QPen, QLinearGradient, QGuiApplication
from PySide6.QtWidgets import QWidget, QApplication

from . import theme

W, H = 340, 388            # 카드 크기
SHADOW = 18                # 그림자 여백
AVATAR = 200               # 원형 그림 지름
RING = 4                   # 로즈 링 두께
BAR_W, BAR_H = 220, 5


class Splash(QWidget):
    def __init__(self, image_path: str, title: str, subtitle: str):
        super().__init__(None, Qt.WindowType.SplashScreen | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(W + SHADOW * 2, H + SHADOW * 2)
        self.title, self.subtitle = title, subtitle
        self.message = "불러오는 중…"
        self.progress = 0.0
        pm = QPixmap(image_path)
        self.avatar = pm if not pm.isNull() else None
        self._fade = None
        scr = QGuiApplication.primaryScreen()
        if scr is not None:
            g = scr.availableGeometry()
            self.move(g.center().x() - self.width() // 2, g.center().y() - self.height() // 2)

    # ---------- 진행 ----------
    def step(self, progress: float, message: str):
        self.progress = min(max(progress, 0.0), 1.0)
        self.message = message
        self.repaint()
        QApplication.processEvents()

    def finish(self, window=None, fade_ms: int = 260):
        """메인 창이 뜬 뒤 흐려지며 닫힘."""
        if window is not None:
            window.raise_()
            window.activateWindow()
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(fade_ms)
        self._fade.setStartValue(1.0)
        self._fade.setEndValue(0.0)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade.finished.connect(self.close)
        self._fade.start()
        QTimer.singleShot(fade_ms + 400, self.close)          # 애니메이션이 안 돌아도 닫히게

    # ---------- 그리기 ----------
    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        card = QRectF(SHADOW, SHADOW, W, H)

        # 그림자: 옅은 둥근 사각형을 겹겹이
        for i in range(SHADOW, 0, -2):
            a = int(14 * (1 - i / SHADOW) ** 2) + 1
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(60, 20, 30, a))
            p.drawRoundedRect(card.adjusted(-i, -i + 4, i, i + 4), 22 + i, 22 + i)

        # 카드: 위쪽은 옅은 로즈 → 흰색
        grad = QLinearGradient(card.topLeft(), card.bottomLeft())
        grad.setColorAt(0.0, QColor(theme.ACCENT_SOFT))
        grad.setColorAt(0.55, QColor("#FFFFFF"))
        p.setBrush(grad)
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.drawRoundedRect(card, 22, 22)

        # 원형 그림 + 로즈 링 (흰 틈 한 겹)
        cx = card.center().x()
        top = card.top() + 34
        circ = QRectF(cx - AVATAR / 2, top, AVATAR, AVATAR)
        p.setPen(Qt.PenStyle.NoPen)
        ring = QLinearGradient(circ.topLeft(), circ.bottomRight())
        ring.setColorAt(0.0, QColor("#F6A5B6"))
        ring.setColorAt(1.0, QColor(theme.ACCENT))
        p.setBrush(ring)
        p.drawEllipse(circ.adjusted(-RING - 3, -RING - 3, RING + 3, RING + 3))
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(circ.adjusted(-3, -3, 3, 3))
        if self.avatar is not None:
            clip = QPainterPath()
            clip.addEllipse(circ)
            p.save()
            p.setClipPath(clip)
            p.drawPixmap(circ.toRect(), self.avatar)
            p.restore()

        # 이름 · 버전
        y = circ.bottom() + RING + 26
        f = QFont(self.font())
        f.setPixelSize(24)
        f.setWeight(QFont.Weight.Bold)
        p.setFont(f)
        p.setPen(QColor(theme.TEXT))
        p.drawText(QRectF(card.left(), y, W, 32), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, self.title)
        f.setPixelSize(12)
        f.setWeight(QFont.Weight.Medium)
        p.setFont(f)
        p.setPen(QColor(theme.TEXT3))
        p.drawText(QRectF(card.left(), y + 32, W, 18), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                   self.subtitle)

        # 진행 막대 (둥근 끝) + 로딩 문구
        by = card.bottom() - 50
        track = QRectF(cx - BAR_W / 2, by, BAR_W, BAR_H)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.FILL))
        p.drawRoundedRect(track, BAR_H / 2, BAR_H / 2)
        if self.progress > 0:
            fill = QRectF(track.left(), track.top(), max(BAR_H, BAR_W * self.progress), BAR_H)
            g2 = QLinearGradient(fill.topLeft(), fill.topRight())
            g2.setColorAt(0.0, QColor("#F28AA0"))
            g2.setColorAt(1.0, QColor(theme.ACCENT))
            p.setBrush(g2)
            p.drawRoundedRect(fill, BAR_H / 2, BAR_H / 2)
        f.setPixelSize(13)
        f.setWeight(QFont.Weight.Medium)
        p.setFont(f)
        p.setPen(QColor(theme.TEXT2))
        p.drawText(QRectF(card.left(), by + 12, W, 22), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
                   self.message)
        p.end()
