"""
가사 작은 창: 가사만 보이는 테두리 없는 창. 늘 맨 위에 있고, 배경이 비쳐서 뒤 화면이 보임.
내용(줄 · 색 · 시각)은 '가사' 탭(lyrics_page.py)이 넣어 주고, 앱 창을 최소화하거나 트레이로 보내도 계속 나옴.
끌어서 옮기고 가장자리로 크기를 바꿈. 마우스를 올리면 아래에 단추가 나옴.
설정은 "lyrics" 안의 mini = {"rect": [x, y, w, h], "bg": 배경 진하기 %, "art": 키네틱}.
"""
from __future__ import annotations

from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QPainter
from PySide6.QtWidgets import QCheckBox, QFrame, QMenu, QPushButton, QSlider, QWidget

from . import theme
from .common import button_row, muted_label
from .lyrics_stage import LyricsStage
from .lyrics_view import LyricsView
from .theme import role

MIN_W, MIN_H, EDGE = 380, 110, 9
DEFAULTS = {"rect": None, "bg": 40, "art": False}


def place(rect, screens: list[QRect]) -> QRect:
    """저장해 둔 자리. 없거나 모니터가 빠져서 안 보이는 자리면 첫 화면의 아래 가운데."""
    try:
        r = QRect(*(int(v) for v in rect))
    except (TypeError, ValueError):
        r = QRect()
    w, h = max(MIN_W, r.width()), max(MIN_H, r.height())
    if r.isValid():
        for s in screens:
            hit = s.intersected(QRect(r.x(), r.y(), w, h))
            if hit.width() >= 80 and hit.height() >= 40:
                return QRect(r.x(), r.y(), w, h)
    else:
        w, h = 560, 190
    s = screens[0] if screens else QRect(0, 0, 1280, 720)
    return QRect(s.x() + (s.width() - w) // 2, s.bottom() - h - 24, w, h)


class MiniLyrics(QWidget):
    changed = Signal()                                    # 열림 · 닫힘 · 키네틱 켜기/끄기
    open_app = Signal()

    def __init__(self, clock, keys: dict, saved: dict, save):
        """keys: 이전 · 재생 · 다음 단추 (page 가 만들어서 이어 줌). save(dict): 설정 저장."""
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setWindowTitle("딸깍EQ 가사")
        self.setMinimumSize(MIN_W, MIN_H)
        self.setMouseTracking(True)
        self.opts = {**DEFAULTS, **(saved if isinstance(saved, dict) else {})}
        self._save = save
        self.view, self.stage = LyricsView(clock), LyricsStage(clock)
        for v in (self.view, self.stage):
            v.setParent(self)
            v.setMinimumHeight(0)
            v.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)      # 창 어디를 잡아도 옮겨지게
        self.view.mini = True

        self.keys = keys
        self.bg = QSlider(Qt.Orientation.Horizontal)
        self.bg.setRange(0, 100)
        self.bg.setValue(max(0, min(100, int(self.opts["bg"]))))
        self.bg.setMinimumWidth(60)
        self.bg.setToolTip("배경 진하기 (0 = 글자만)")
        self.bg.setAccessibleName("배경 진하기")
        self.bg_lb = muted_label("배경")
        self.chk_art = QCheckBox("키네틱")
        self.chk_art.setToolTip("키네틱 타이포그래피로 보기 (배경은 테마 그림)")
        self.chk_art.setChecked(bool(self.opts["art"]))
        self.btn_close = QPushButton("✕")
        role(self.btn_close, "ghost")
        self.btn_close.setFixedWidth(34)
        self.btn_close.setStyleSheet("padding-left: 0; padding-right: 0;")
        self.btn_close.setToolTip("작은 창 닫기")
        self.bar = QFrame(self)
        self.bar.setObjectName("card")
        self.bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = button_row(*keys.values(), theme.SP2, self.bg_lb, self.bg, theme.SP2, self.chk_art, self.btn_close, stretch=False)
        lay.setContentsMargins(theme.SP2, 3, theme.SP2, 3)
        lay.setStretch(lay.indexOf(self.bg), 1)
        self.bar.setLayout(lay)
        self.bar.setCursor(Qt.CursorShape.ArrowCursor)
        self.bar.hide()
        self.setMinimumWidth(max(MIN_W, self.bar.sizeHint().width() + 2 * EDGE))

        self._later = QTimer(self)                        # 옮기는 동안은 안 쓰고 멈추면 저장
        self._later.setSingleShot(True)
        self._later.setInterval(600)
        self._later.timeout.connect(lambda: self.save())
        self._hover = QTimer(self)                        # Windows 가 창을 옮기는 동안에는 나감 알림이 안 옴
        self._hover.setInterval(250)
        self._hover.timeout.connect(lambda: self._check_hover())
        self.bg.valueChanged.connect(lambda _v: (self._look(), self._later.start()))
        self.chk_art.toggled.connect(lambda _on: (self._look(), self.save(), self.changed.emit()))
        self.btn_close.clicked.connect(lambda: self.close())
        self.setGeometry(place(self.opts["rect"], [s.availableGeometry() for s in QGuiApplication.screens()]))
        self._look()

    @property
    def art(self) -> bool:
        return self.chk_art.isChecked()

    def _look(self):
        self.view.panel = self.bg.value() / 100
        self.view.setVisible(not self.art)
        self.stage.setVisible(self.art)
        self.bg.setEnabled(not self.art)
        self.bg_lb.setEnabled(not self.art)
        self.view.update()

    def save(self):
        self._later.stop()
        g = self.geometry()
        self.opts = {"rect": [g.x(), g.y(), g.width(), g.height()], "bg": self.bg.value(), "art": self.art}
        self._save(self.opts)

    # ---------- 창 ----------
    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        self.changed.emit()

    def hideEvent(self, e):  # noqa: N802
        super().hideEvent(e)
        self._hover.stop()
        self.bar.hide()
        self.save()
        self.changed.emit()

    def moveEvent(self, e):  # noqa: N802
        super().moveEvent(e)
        if self.isVisible():
            self._later.start()

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self.view.setGeometry(self.rect())
        self.stage.setGeometry(self.rect())
        h = self.bar.sizeHint().height()
        self.bar.setGeometry(EDGE, self.height() - h - EDGE, self.width() - 2 * EDGE, h)
        if self.isVisible():
            self._later.start()

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)                                # 완전히 투명한 곳은 Windows 가 클릭을 뒤 창으로 보내서, 거의 안 보이게 채움
        p.fillRect(self.rect(), Qt.GlobalColor.transparent)
        c = Qt.GlobalColor.black
        p.setOpacity(2 / 255)
        p.fillRect(self.rect(), c)

    # ---------- 마우스 ----------
    def edges_at(self, pos) -> Qt.Edge:
        out = Qt.Edge(0)
        if pos.x() < EDGE:
            out |= Qt.Edge.LeftEdge
        elif pos.x() >= self.width() - EDGE:
            out |= Qt.Edge.RightEdge
        if pos.y() < EDGE:
            out |= Qt.Edge.TopEdge
        elif pos.y() >= self.height() - EDGE:
            out |= Qt.Edge.BottomEdge
        return out

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() != Qt.MouseButton.LeftButton or self.windowHandle() is None:
            return
        edges = self.edges_at(e.position())
        if edges:
            self.windowHandle().startSystemResize(edges)
        else:
            self.windowHandle().startSystemMove()

    def mouseMoveEvent(self, e):  # noqa: N802
        x, y = self.edges_at(e.position()), Qt.Edge
        c = Qt.CursorShape
        self.setCursor(c.SizeFDiagCursor if x in (y.LeftEdge | y.TopEdge, y.RightEdge | y.BottomEdge) else
                       c.SizeBDiagCursor if x in (y.RightEdge | y.TopEdge, y.LeftEdge | y.BottomEdge) else
                       c.SizeHorCursor if x in (y.LeftEdge, y.RightEdge) else c.SizeVerCursor if x else c.SizeAllCursor)

    def enterEvent(self, e):  # noqa: N802
        super().enterEvent(e)
        self.bar.show()
        self.bar.raise_()
        self._hover.start()

    def _check_hover(self):
        if not self.geometry().contains(QCursor.pos()) and not self.bg.isSliderDown():
            self._hover.stop()
            self.bar.hide()

    def contextMenuEvent(self, e):  # noqa: N802
        m = QMenu(self)
        m.addAction("앱 열기").triggered.connect(lambda: self.open_app.emit())
        m.addAction("작은 창 닫기").triggered.connect(lambda: self.close())
        m.exec(e.globalPos())
        m.deleteLater()
