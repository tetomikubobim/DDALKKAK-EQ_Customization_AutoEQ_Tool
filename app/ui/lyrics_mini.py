"""
가사 작은 창: 가사만 보이는 테두리 없는 창. 늘 맨 위에 있고, 배경이 비쳐서 뒤 화면이 보임.
내용(줄 · 색 · 시각)은 '가사' 탭(lyrics_page.py)이 넣어 주고, 앱 창을 최소화하거나 트레이로 보내도 계속 나옴.
끌어서 옮기고 가장자리로 크기를 바꿈. 마우스를 올리면 아래에 단추 · 재생바가 나옴.
배경 진하기는 '배경' 단추를 누르면 위로 뜨는 세로 슬라이더 (창 밖으로도 나올 수 있게 따로 뜨는 창).
설정은 "lyrics" 안의 mini = {"rect": [x, y, w, h], "bg": 배경 진하기 %, "art": 키네틱}.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QPainter
from PySide6.QtWidgets import QCheckBox, QFrame, QLabel, QMenu, QPushButton, QSlider, QVBoxLayout, QWidget

from . import theme
from .common import button_row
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


def pop_place(anchor: QRect, size, screen: QRect, gap: int = 4) -> QPoint:
    """단추(anchor, 화면 좌표) 바로 위 가운데. 위에 자리가 없으면 아래로, 좌우는 화면 안으로."""
    w, h = size.width(), size.height()
    x = anchor.center().x() - w // 2
    y = anchor.top() - gap - h
    if y < screen.top():
        y = anchor.bottom() + gap
    x = max(screen.left(), min(x, screen.right() - w + 1))
    return QPoint(x, y)


class BgPopup(QFrame):
    """'배경' 단추를 누르면 뜨는 세로 슬라이더. 바깥을 누르면 닫힘."""

    def __init__(self, value: int):
        super().__init__(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setObjectName("card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.closed_at = 0.0
        self.slider = QSlider(Qt.Orientation.Vertical)
        self.slider.setRange(0, 100)
        self.slider.setValue(max(0, min(100, int(value))))
        self.slider.setFixedHeight(120)
        self.slider.setToolTip("배경 진하기 (0 = 글자만)")
        self.slider.setAccessibleName("배경 진하기")
        self.label = QLabel()
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.SP2, theme.SP2, theme.SP2, theme.SP2)
        lay.setSpacing(4)
        lay.addWidget(self.label)
        lay.addWidget(self.slider, 0, Qt.AlignmentFlag.AlignHCenter)
        self.slider.valueChanged.connect(lambda v: self.label.setText(f"{v}%"))
        self.label.setText(f"{self.slider.value()}%")
        self.label.setMinimumWidth(self.label.fontMetrics().horizontalAdvance("100%") + 4)

    def open_at(self, btn: QWidget):
        self.adjustSize()
        anchor = QRect(btn.mapToGlobal(QPoint(0, 0)), btn.size())
        sc = QGuiApplication.screenAt(anchor.center()) or QGuiApplication.primaryScreen()
        self.move(pop_place(anchor, self.size(), sc.availableGeometry()))
        self.show()
        self.slider.setFocus()

    def hideEvent(self, e):  # noqa: N802
        super().hideEvent(e)
        self.closed_at = time.monotonic()


class MiniLyrics(QWidget):
    changed = Signal()                                    # 열림 · 닫힘 · 키네틱 켜기/끄기
    open_app = Signal()

    def __init__(self, clock, keys: dict, saved: dict, save, seek_bar: QWidget | None = None):
        """keys: 이전 · 재생 · 다음 단추, seek_bar: 재생바 (둘 다 page 가 만들어서 이어 줌). save(dict): 설정 저장."""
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
        self.seek_bar = seek_bar if seek_bar is not None else QWidget()
        self.seek_bar.setMinimumWidth(120)
        self.bg_pop = BgPopup(self.opts["bg"])
        self.bg = self.bg_pop.slider
        self.btn_bg = QPushButton("배경")
        role(self.btn_bg, "ghost")
        self.btn_bg.setToolTip("배경 진하기")
        self.plain = False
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
        lay = button_row(*keys.values(), theme.SP2, self.seek_bar, theme.SP2, self.btn_bg, self.chk_art, self.btn_close, stretch=False)
        lay.setContentsMargins(theme.SP2, 3, theme.SP2, 3)
        lay.setStretch(lay.indexOf(self.seek_bar), 1)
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
        self.btn_bg.clicked.connect(lambda: self._toggle_bg())
        self.destroyed.connect(self.bg_pop.deleteLater)   # 팝업은 따로 뜨는 창이라 부모가 없음
        self.chk_art.toggled.connect(lambda _on: (self._look(), self.save(), self.changed.emit()))
        self.btn_close.clicked.connect(lambda: self.close())
        self.setGeometry(place(self.opts["rect"], [s.availableGeometry() for s in QGuiApplication.screens()]))
        self._look()

    @property
    def art(self) -> bool:
        return self.chk_art.isChecked() and not self.plain

    def set_plain(self, on: bool):
        """노래방: 키네틱을 안 씀 (고른 것은 남겨 둠)."""
        if on != self.plain:
            self.plain = on
            self.chk_art.setVisible(not on)
            self._look()
            self.changed.emit()

    def _look(self):
        self.view.panel = self.bg.value() / 100
        self.view.setVisible(not self.art)
        self.stage.setVisible(self.art)
        self.btn_bg.setEnabled(not self.art)
        if self.art:
            self.bg_pop.hide()
        self.view.update()

    def _toggle_bg(self):
        if time.monotonic() - self.bg_pop.closed_at < 0.3:  # 열린 채로 단추를 누름: 그 누름이 팝업을 닫았음
            return
        self.bg_pop.open_at(self.btn_bg)

    def save(self):
        self._later.stop()
        g = self.geometry()
        self.opts = {"rect": [g.x(), g.y(), g.width(), g.height()], "bg": self.bg.value(), "art": self.chk_art.isChecked()}
        self._save(self.opts)

    # ---------- 창 ----------
    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        self.changed.emit()

    def hideEvent(self, e):  # noqa: N802
        super().hideEvent(e)
        self._hover.stop()
        self.bg_pop.hide()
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
        busy = self.bg_pop.isVisible() or getattr(self.seek_bar, "_drag", None) is not None   # 팝업이 떠 있거나 재생바를 끄는 중
        if not self.geometry().contains(QCursor.pos()) and not busy:
            self._hover.stop()
            self.bar.hide()

    def contextMenuEvent(self, e):  # noqa: N802
        m = QMenu(self)
        m.addAction("앱 열기").triggered.connect(lambda: self.open_app.emit())
        m.addAction("작은 창 닫기").triggered.connect(lambda: self.close())
        m.exec(e.globalPos())
        m.deleteLater()
