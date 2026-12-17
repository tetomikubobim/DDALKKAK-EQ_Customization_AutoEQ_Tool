"""월페이퍼 탭의 접기 막대: 창 맨 아래 가운데의 얇은 막대 + 꺾쇠(⌄ 접기 · ⌃ 펴기). 한 번 누를 때마다 접고 폄. 접어도 펴도 같은 자리."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from . import theme

SIZE = QSize(200, 24)           # 마우스를 받는 자리 (막대는 이 안에)
BAR_W, BAR_H = 116.0, 5.0


class FoldHandle(QWidget):
    clicked = Signal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.folded = False
        self._hover = self._down = False
        self.setFixedSize(SIZE)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.set_folded(False)

    def set_folded(self, on: bool):
        self.folded = bool(on)
        self.setToolTip("펴기 (Esc)" if on else "접기 — 배경만 보기 (Esc)")
        self.setAccessibleName("펴기" if on else "접기")
        self.update()

    def place(self):
        """부모(창 안쪽) 맨 아래 가운데로."""
        p = self.parentWidget()
        self.move((p.width() - self.width()) // 2, p.height() - self.height())
        self.raise_()

    def enterEvent(self, e):  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e):  # noqa: N802
        self._down = e.button() == Qt.MouseButton.LeftButton

    def mouseReleaseEvent(self, e):  # noqa: N802
        if self._down and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        self._down = False

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.folded:                                      # 어떤 배경 위에서도 보이게 흰색에 어두운 테두리
            ink, edge = QColor(255, 255, 255, 255 if self._hover else 200), QColor(0, 0, 0, 100)
        else:
            ink, edge = QColor(theme.ACCENT if self._hover else theme.TEXT3), QColor(theme.BG)
        c, y = self.width() / 2, self.height() - 4.0 - BAR_H
        p.setPen(QPen(edge, 1))
        p.setBrush(ink)
        p.drawRoundedRect(QRectF(c - BAR_W / 2, y, BAR_W, BAR_H), BAR_H / 2, BAR_H / 2)
        m, d = y - 7.0, -2.2 if self.folded else 2.2         # ⌃ 펴기 / ⌄ 접기
        v = QPolygonF([QPointF(c - 6, m - d), QPointF(c, m + d), QPointF(c + 6, m - d)])
        p.setBrush(Qt.BrushStyle.NoBrush)
        for col, w in ((edge, 4.0), (ink, 2.0)):
            p.setPen(QPen(col, w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline(v)
