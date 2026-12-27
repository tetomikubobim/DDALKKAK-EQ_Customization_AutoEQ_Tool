"""UI 공용 부품."""
from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QCursor, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QComboBox, QLabel, QFrame, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
                               QVBoxLayout, QHBoxLayout, QWidget, QMessageBox, QApplication, QSizePolicy, QToolTip)

import html
import weakref

from ..core import ui_prefs
from ..core.fr import GRID
from . import theme

pg.setConfigOptions(antialias=True, background=theme.PLOT_BG, foreground=theme.TEXT2)
_PLOTS: "weakref.WeakSet" = weakref.WeakSet()       # 테마가 바뀌면 다시 칠할 그래프
_COLORED: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()   # 색 글자 → (색 이름, 굵게)


def _retheme():
    pg.setConfigOptions(background=theme.PLOT_BG, foreground=theme.TEXT2)
    for p in list(_PLOTS):
        p.apply_theme()
    for lb, (name, bold) in list(_COLORED.items()):
        lb.setStyleSheet(f"color: {getattr(theme, name)};" + (" font-weight: 600;" if bold else ""))


theme.on_change(_retheme)


def refresh_plot_backgrounds():
    for p in list(_PLOTS):
        p.apply_background()


def theme_color_name(color: str) -> str | None:
    """지금 팔레트에서 이 색의 이름 (테마가 바뀌면 같은 이름의 새 색으로)."""
    for k, v in (theme.DARK if theme.DARK_MODE else theme.LIGHT).items():
        if v.lower() == str(color).lower():
            return k
    return None

FREQ_TICKS = [20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 15000, 20000]
X_PAD_DEC = 0.005             # 20Hz·20kHz 눈금선이 그래프 테두리에 묻히지 않게 아주 조금 넓힘


def _tick_label(f: int) -> str:
    return f"{f // 1000}k" if f >= 1000 else str(f)


class PointEditViewBox(pg.ViewBox):
    """
    점 편집을 받는 ViewBox. editor 가 None 이면 보통 ViewBox 와 같음.
    editor 가 갖출 것: points_xy() -> [(log10 Hz, dB)], on_add(hz), on_drag(i, hz, db, finish),
    on_menu(i 또는 None, hz, 화면 좌표). 있으면 더: on_add_at(hz, db) (두 번 누른 높이까지), on_wheel(i, 칸 수)
    """
    HIT_PX = 9

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.editor = None
        self._drag: int | None = None

    def _hit(self, scene_pos) -> int | None:
        best, bd = None, float(self.HIT_PX)
        for i, (x, y) in enumerate(self.editor.points_xy()):
            p = self.mapViewToScene(QPointF(x, y))
            d = ((p.x() - scene_pos.x()) ** 2 + (p.y() - scene_pos.y()) ** 2) ** 0.5
            if d <= bd:
                best, bd = i, d
        return best

    def _hz_db(self, scene_pos) -> tuple[float, float]:
        p = self.mapSceneToView(scene_pos)
        return float(10 ** p.x()), float(p.y())

    def mouseDragEvent(self, ev, axis=None):
        if self.editor is not None and axis is None and ev.button() == Qt.MouseButton.LeftButton:
            if ev.isStart():
                self._drag = self._hit(ev.buttonDownScenePos())
            if self._drag is not None:            # 점을 잡았으면 그래프 이동 대신 점을 끔
                ev.accept()
                hz, db = self._hz_db(ev.scenePos())
                i, fin = self._drag, ev.isFinish()
                if fin:
                    self._drag = None
                self.editor.on_drag(i, hz, db, fin)
                return
        super().mouseDragEvent(ev, axis)

    def mouseClickEvent(self, ev):
        if self.editor is not None:
            if ev.button() == Qt.MouseButton.RightButton:
                ev.accept()
                hz, _ = self._hz_db(ev.scenePos())
                self.editor.on_menu(self._hit(ev.scenePos()), hz, ev.screenPos().toPoint())
                return
            if ev.button() == Qt.MouseButton.LeftButton and ev.double():
                ev.accept()
                if self._hit(ev.scenePos()) is None:
                    if hasattr(self.editor, "on_add_at"):
                        self.editor.on_add_at(*self._hz_db(ev.scenePos()))
                    else:
                        self.editor.on_add(self._hz_db(ev.scenePos())[0])
                return
        super().mouseClickEvent(ev)

    def wheelEvent(self, ev, axis=None):
        if self.editor is not None and axis is None and hasattr(self.editor, "on_wheel"):
            i = self._hit(ev.scenePos())
            if i is not None:                         # 점 위에서 굴리면 그래프 확대 대신 그 점
                ev.accept()
                self.editor.on_wheel(i, ev.delta() / 120)
                return
        super().wheelEvent(ev, axis)

    def hoverEvent(self, ev):
        if self.editor is None or self._drag is not None:
            return
        if not ev.isExit() and self._hit(ev.scenePos()) is not None:
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.unsetCursor()


# 그래프 세로 범위 (dB 폭). 넓을수록 squig 처럼 덜 과장돼 보이고, 좁을수록 작은 굴곡이 잘 보임
Y_SPANS = (40, 50, 60)          # 예전 설정(35·70)이 남아 있으면 기본값으로
Y_SPAN_DEFAULT = 50
Y_CENTER = 3.0                 # 측정·타겟이 주로 -10 ~ +16 dB 에 있어서 가운데를 살짝 위로


def y_span() -> int:
    v = ui_prefs.get("graph_y_span", Y_SPAN_DEFAULT)
    return v if v in Y_SPANS else Y_SPAN_DEFAULT


def span_range(span: float) -> tuple[float, float]:
    return Y_CENTER - span / 2, Y_CENTER + span / 2


class _FreqAxis(pg.AxisItem):
    """
    가로(주파수)축. pyqtgraph 는 격자를 켜면 축 영역 밖으로 반 글자라도 나가는 눈금 글자를 버려서
    양 끝의 20 · 20k 가 안 보임 → 글자 판정 영역만 좌우로 넓힘 (그래프 쪽은 왼쪽 dB 축·오른쪽 여백이 받아 줌).
    """
    LABEL_OVERFLOW_PX = 16

    def boundingRect(self):
        r = super().boundingRect()
        return r.adjusted(-self.LABEL_OVERFLOW_PX, 0, self.LABEL_OVERFLOW_PX, 0)


def confirm_refit(parent, state) -> bool:
    """손으로 고친 기기 보정 필터가 있으면 AutoEQ 전에 물어봄. 새로 계산해도 되면 True."""
    if not getattr(state, "hand_edited", False):
        return True
    ok = QMessageBox.question(parent, "손으로 고친 필터가 있어요",
                              "필터를 새로 계산하면 손으로 고친 기기 보정 필터가 사라져요.\n\n"
                              "새로 계산할까요? ('아니요' = 고친 필터 유지)") == QMessageBox.StandardButton.Yes
    state.hand_edited, state.edits_kept = not ok, not ok
    return ok


class EditGuard:
    """취향 · 개인화 필터를 손으로 고친 프로필에서 취향 · 개인화 값을 다시 바꾸면 한 번 물어봄 (마우스를 뗀 뒤)."""

    def __init__(self, win, state):
        self.win, self.state = win, state
        self.timer = QTimer(win)
        self.timer.setSingleShot(True)
        self.timer.setInterval(300)
        self.timer.timeout.connect(self.check)
        state.subscribe(self._on)

    def _on(self, what):
        if what in ("ear", "pref_live", "tilt", "target") and self.state.rest_manual is not None:
            self.timer.start()

    def check(self):
        st = self.state
        if not st.rest_changed():
            return
        if st.edits_kept:
            st.keep_rest_edits()
            return
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            self.timer.start()
            return
        if QMessageBox.question(self.win, "손으로 고친 필터가 있어요",
                                "취향 · 개인화 값이 바뀌었는데, 이 필터들을 전에 손으로 고쳐 뒀어요.\n\n"
                                "새 값으로 계산할까요? ('아니요' = 손으로 고친 필터를 계속 씀 — 새 값은 소리에 안 들어가요)") \
                == QMessageBox.StandardButton.Yes:
            st.drop_rest_edits()
        else:
            st.keep_rest_edits()


class _Legend(QWidget):
    """그래프 위쪽 줄의 범례 — 곡선을 가리지 않게 그래프 밖에, 좁으면 다음 줄로. 이름을 누르면 그 곡선을 숨기고, 다시 누르면 보임."""
    LINE, SAMPLE, GAP = 18, 20, 16

    def __init__(self, plot):
        super().__init__(plot)
        self.plot = plot
        self.items: dict[str, tuple[str, QPen | None, tuple]] = {}      # 열쇠 → (이름, 견본 (None = 곡선의 펜), 그래프 항목들)
        self.rects: dict[str, QRect] = {}
        f = self.font()
        f.setPixelSize(12)
        self.setFont(f)

    def put(self, key: str, name: str, items: tuple, pen: QPen | None = None):
        self.items[key] = (name, pen, items)
        self.place()

    def drop(self, key: str):
        if self.items.pop(key, None) is not None:
            self.place()

    def place(self):
        """줄을 나누고, 그 높이만큼 그래프를 내림."""
        x0 = x = int(self.plot.getAxis("left").width()) + 2
        right, row, fm = self.plot.width() - 8, 0, self.fontMetrics()
        self.rects = {}
        for key, (name, _pen, _items) in self.items.items():
            w = self.SAMPLE + 6 + fm.horizontalAdvance(name)
            if x > x0 and x + w > right:
                x, row = x0, row + 1
            self.rects[key] = QRect(x, row * self.LINE, w, self.LINE)
            x += w + self.GAP
        h = (row + 1) * self.LINE + 4 if self.rects else 0
        self.setGeometry(0, 0, self.plot.width(), h)
        lay = self.plot.plotItem.layout
        if lay.getContentsMargins()[1] != h:
            lay.setContentsMargins(0, h, RIGHT_PAD, 0)
        self.update()

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for key, r in self.rects.items():
            name, pen, items = self.items[key]
            p.setOpacity(1.0 if items[0].isVisible() else 0.35)
            p.setPen(pen if pen is not None else items[0].opts["pen"])
            p.drawLine(r.x(), r.center().y() + 1, r.x() + self.SAMPLE, r.center().y() + 1)
            p.setPen(QColor(theme.TEXT2))
            p.drawText(r.adjusted(self.SAMPLE + 6, 0, 2, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name)

    def mousePressEvent(self, e):  # noqa: N802
        for key, r in self.rects.items():
            if r.contains(e.position().toPoint()):
                items = self.items[key][2]
                on = not items[0].isVisible()
                for it in items:
                    it.setVisible(on)
                return self.update()


RIGHT_PAD = 14                 # 그래프 오른쪽 끝 '20k' 글자 자리


class FRPlot(pg.PlotWidget):
    """로그 주파수 축 그래프. y_range 를 안 주면 앱 전체 '세로 범위' 설정을 따름 (바꾸면 같이 바뀜)."""

    _followers: "weakref.WeakSet[FRPlot]" = weakref.WeakSet()

    @classmethod
    def set_y_span(cls, span: int, save: bool = True):
        if save:
            ui_prefs.put("graph_y_span", int(span))
        for p in list(cls._followers):
            p.setYRange(*span_range(span), padding=0)

    def __init__(self, parent=None, y_range=None, y_label="dB"):
        super().__init__(parent, viewBox=PointEditViewBox(), axisItems={"bottom": _FreqAxis("bottom")})
        self.setStyleSheet("QGraphicsView { background: transparent; }")    # 바탕은 apply_background 가 칠함
        self.setLogMode(x=True, y=False)
        self.showGrid(x=True, y=True, alpha=0.3)
        self.apply_theme()
        _PLOTS.add(self)
        self.setXRange(np.log10(20) - X_PAD_DEC, np.log10(20000) + X_PAD_DEC, padding=0)
        if y_range is None:
            y_range = span_range(y_span())
            FRPlot._followers.add(self)
        self.setYRange(*y_range, padding=0)
        self.getAxis("bottom").setTicks([[(np.log10(f), _tick_label(f)) for f in FREQ_TICKS]])
        self.plotItem.layout.setContentsMargins(0, 0, RIGHT_PAD, 0)
        self.setLabel("left", y_label)
        self.setMouseEnabled(x=False, y=True)
        self.setMinimumHeight(260)
        self.legend = _Legend(self)
        self._curves: dict[str, pg.PlotDataItem] = {}
        self._fills: dict[str, str] = {}                 # 채운 곡선 → 색
        self._names: dict[str, str] = {}
        self._bands: dict = {}
        self._wm: QPixmap | None = None
        self._wm_opacity = 0.12

    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        self.apply_background()                # 나중에 만든 그래프도 창 배경 설정대로

    def apply_background(self):
        """창 배경(월페이퍼)을 깐 창에서는 카드가 비치게 투명."""
        self.setBackground(QColor(0, 0, 0, 0) if self.window().property("glass") else theme.PLOT_BG)

    def apply_theme(self):
        self.apply_background()
        for ax in ("left", "bottom"):
            self.getAxis(ax).setPen(pg.mkPen(theme.PLOT_AXIS))   # 격자도 이 색을 씀
            self.getAxis(ax).setTextPen(pg.mkPen(theme.TEXT2))
        tip = self.__dict__.get("_tip")
        if tip is not None:
            tip.fill = pg.mkBrush(theme.PLOT_BG)
            tip.setColor(theme.TEXT)
        lg = self.__dict__.get("legend")
        if lg is not None:
            lg.update()

    def set_watermark(self, path, opacity: float = 0.12, scale: float = 0.3, margin: int = 10):
        """그래프 영역 왼쪽 아래에 반투명 그림을 작게 깔아 둠 (곡선보다 뒤). 파일이 없으면 조용히 생략.
        scale = 그래프 영역 높이 대비 그림 높이."""
        pm = QPixmap(str(path))
        self._wm = None if pm.isNull() else pm
        self._wm_opacity = opacity
        self._wm_scale = scale
        self._wm_margin = margin
        self.resetCachedContent()
        self.viewport().update()

    def drawBackground(self, painter: QPainter, rect):
        super().drawBackground(painter, rect)
        if self.__dict__.get("_wm") is None:
            return
        area = self.mapFromScene(self.plotItem.vb.sceneBoundingRect()).boundingRect()
        if area.width() < 40 or area.height() < 40:
            return
        side = int(min(area.width(), area.height()) * self._wm_scale)
        if side < 24:
            return
        pm = self._wm.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        x = area.x() + self._wm_margin                        # 왼쪽 아래 구석
        y = area.y() + area.height() - pm.height() - self._wm_margin
        painter.save()
        painter.resetTransform()                               # 화면(viewport) 좌표로 그림
        painter.setOpacity(self._wm_opacity)
        painter.drawPixmap(x, y, pm)
        painter.restore()

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        if self.__dict__.get("legend") is not None:
            self.legend.place()
        if self.__dict__.get("_wm") is not None:      # 부모 __init__ 중에도 불려서 아직 없을 수 있음
            self.resetCachedContent()

    def set_curve(self, key: str, y: np.ndarray | None, color: str, width: float = 2,
                  dash: bool = False, name: str | None = None, x: np.ndarray = GRID, fill: bool = False):
        """fill = 0 dB 선과의 사이를 은은하게 채움 (0 에서 멀수록 진하게)."""
        if y is None:
            if key in self._curves:
                self.removeItem(self._curves.pop(key))
                self._fills.pop(key, None)
                self.legend.drop(key)
            return
        pen = pg.mkPen(color, width=width, style=Qt.PenStyle.DashLine if dash else Qt.PenStyle.SolidLine)
        label = name or key
        if key in self._curves and self._names.get(key) != label:      # 범례 이름이 바뀌면 다시 만듦
            self.removeItem(self._curves.pop(key))
            self._fills.pop(key, None)
            self.legend.drop(key)
        self._names[key] = label
        if key in self._curves:
            self._curves[key].setData(x, y)
            self._curves[key].setPen(pen)
            self.legend.update()
        else:
            self._curves[key] = self.plot(x, y, pen=pen)
            self.legend.put(key, label, (self._curves[key],))
        if fill and self._fills.get(key) != color:
            self._fills[key] = color
            g = QLinearGradient(QPointF(0, 15), QPointF(0, -15))           # 그래프 좌표 (dB)
            for at, a in ((0.0, 85), (0.5, 10), (1.0, 85)):
                c = QColor(color)
                c.setAlpha(a)
                g.setColorAt(at, c)
            self._curves[key].setFillLevel(0)
            self._curves[key].setFillBrush(QBrush(g))
            self._curves[key].setZValue(-5)                                # 다른 선 뒤에

    def set_point_editor(self, editor):
        """점 편집 켜기(editor) / 끄기(None). 켜면 pyqtgraph 기본 우클릭 메뉴는 끔."""
        vb = self.plotItem.vb
        vb.editor = editor
        vb.setMenuEnabled(editor is None)

    def set_markers(self, key: str, x, y, color: str, size: float = 11):
        """범례 없는 점 표시. x 가 비었으면 지움."""
        it = self._curves.get(key)
        if x is None or len(x) == 0:
            if it is not None:
                self.removeItem(self._curves.pop(key))
            return
        x, y = np.asarray(x, float), np.asarray(y, float)
        if it is None:
            it = pg.PlotDataItem(x, y, pen=None, symbol="o", symbolSize=size,
                                 symbolBrush=pg.mkBrush(color), symbolPen=pg.mkPen(theme.PLOT_BG, width=1.5))
            it.setZValue(20)
            it.dot_color = color
            self.addItem(it)
            self._curves[key] = it
        else:
            it.setData(x, y)
            if it.dot_color != color:
                it.setSymbolBrush(pg.mkBrush(color))
                it.dot_color = color

    def set_tip(self, text: str | None, hz: float = 1000.0, db: float = 0.0):
        """그래프 위 작은 글씨 (점 끌 때 값 표시). text=None 이면 숨김."""
        tip = self.__dict__.get("_tip")
        if tip is None:
            tip = pg.TextItem(color=theme.TEXT, anchor=(0.5, 1.6), fill=pg.mkBrush(theme.PLOT_BG))
            tip.setZValue(30)
            self.addItem(tip, ignoreBounds=True)
            self._tip = tip
        if text is None:
            tip.hide()
            return
        tip.setText(text)
        tip.setPos(float(np.log10(hz)), db)          # 로그 축이라 x 는 log10
        tip.show()

    def set_band(self, key: str, band, name: str = "", color=(150, 150, 150, 60)):
        """회색 띠 (취향 범위). band = (위, 아래) 또는 None."""
        if band is None:
            if key in self._bands:
                for it in self._bands.pop(key):
                    self.removeItem(it)
                self.legend.drop(key)
            return
        up, lo = band
        if key in self._bands:
            _, up_i, lo_i = self._bands[key]
            up_i.setData(GRID, up)
            lo_i.setData(GRID, lo)
            return
        pen = pg.mkPen((140, 140, 140, 120), width=1)
        up_i = self.plot(GRID, up, pen=pen)
        lo_i = self.plot(GRID, lo, pen=pen)
        fill = pg.FillBetweenItem(up_i, lo_i, brush=pg.mkBrush(*color))
        self.addItem(fill)
        fill.setZValue(-10)
        self._bands[key] = (fill, up_i, lo_i)
        self.legend.put(key, name or key, self._bands[key], pg.mkPen(color[:3], width=8))      # 띠는 펜이 없어서 굵은 선을 견본으로


last_toast = ""


def toast(widget, text: str, ms: int = 2200):
    """창 위쪽 가운데에 작게 잠깐 뜨는 알림 (예: '저장했어요'). 확인 버튼 없이 저절로 사라짐."""
    from PySide6.QtCore import QTimer
    win = widget.window() if hasattr(widget, "window") else widget
    lb = getattr(win, "_toast_lb", None)
    if lb is None:
        lb = plain(QLabel(win))
        lb.setObjectName("toast")
        lb.setStyleSheet("QLabel#toast { background: rgba(28, 28, 30, 225); color: white; border-radius: 9px; "
                         "padding: 6px 14px; font-size: 12px; }")
        lb.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        t = QTimer(lb)
        t.setSingleShot(True)
        t.timeout.connect(lb.hide)
        lb._timer = t
        win._toast_lb = lb
    global last_toast
    last_toast = text                        # 테스트용
    lb.setText(text)
    try:
        lb.adjustSize()
        lb.move(max(0, (win.width() - lb.width()) // 2), 14)
    except (TypeError, ValueError):
        pass
    lb.raise_()
    lb.show()
    lb._timer.start(ms)


def plain(lb: QLabel) -> QLabel:
    """글자 그대로 (곡 제목 · 기기 이름처럼 바깥에서 온 글에 <img …> 가 있어도 HTML 로 읽지 않게)."""
    lb.setTextFormat(Qt.TextFormat.PlainText)
    return lb


def plain_tip(text: str) -> str:
    """바깥에서 온 글을 도움말(툴팁)에 글자 그대로."""
    return "<qt>" + html.escape(text).replace("\n", "<br>") + "</qt>" if "<" in text else text


def heading(text: str) -> QLabel:
    lb = QLabel(text)
    return theme.role(lb, "heading")


class AutoHideLabel(QLabel):
    """글자가 없으면 숨는 줄 (빈 안내 줄이 카드 안에 빈칸을 만들지 않게)."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        plain(self)
        self.setVisible(bool(text))

    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(text))


def hint(text: str, autohide: bool = False) -> QLabel:
    lb = AutoHideLabel(text) if autohide else plain(QLabel(text))
    lb.setWordWrap(True)
    return theme.role(lb, "hint")


def status_label(color: str, bold: bool = True) -> QLabel:
    """경고·상태 한 줄 (비면 숨음)."""
    lb = AutoHideLabel("")
    lb.setWordWrap(True)
    lb.setStyleSheet(f"color: {color};" + (" font-weight: 600;" if bold else ""))
    name = theme_color_name(color)
    if name:
        _COLORED[lb] = (name, bold)
    return lb


class StatusLine(QLabel):
    """늘 한 줄인 상태 글 — 글이 바뀌어도 칸 높이가 안 변함. 길거나 여러 줄이면 … 로 줄이고 전체는 마우스를 올리면."""

    def __init__(self, color: str, bold: bool = False):
        super().__init__("")
        plain(self)
        self._full = ""
        self.setStyleSheet(f"color: {color};" + (" font-weight: 600;" if bold else ""))
        name = theme_color_name(color)
        if name:
            _COLORED[self] = (name, bold)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def text(self) -> str:
        return self._full

    def setText(self, text: str):  # noqa: N802
        self._full = str(text or "")
        self._fit()

    def _fit(self):
        one = "   ·   ".join(x for x in self._full.splitlines() if x.strip())
        shown = self.fontMetrics().elidedText(one, Qt.TextElideMode.ElideRight, max(0, self.width() - 2))
        self.setToolTip(plain_tip(self._full) if shown != self._full else "")
        super().setText(shown)

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self._fit()

    def sizeHint(self):  # noqa: N802
        return QSize(0, self.fontMetrics().height() + 2)

    minimumSizeHint = sizeHint


class ElideCombo(QComboBox):
    """칸보다 긴 이름은 글자 중간에서 잘리지 않고 '…' 로."""

    def paintEvent(self, _e):  # noqa: N802
        from PySide6.QtWidgets import QStyle, QStyleOptionComboBox, QStylePainter
        p, o = QStylePainter(self), QStyleOptionComboBox()
        self.initStyleOption(o)
        r = self.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, o, QStyle.SubControl.SC_ComboBoxEditField, self)
        o.currentText = self.fontMetrics().elidedText(o.currentText, Qt.TextElideMode.ElideRight, r.width() - 4)
        p.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, o)
        p.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, o)


class ElideLabel(QLabel):
    """칸보다 길면 … 로 줄이는 이름 (오른쪽 연필 · 표시가 밀려나지 않게)."""

    def __init__(self):
        super().__init__()
        plain(self)
        self._full = ""

    def set_full(self, text: str):
        self._full = text
        self._fit()
        self.updateGeometry()

    def _fit(self):
        self.setText(self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, max(0, self.width())))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 2, super().sizeHint().height())

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())


def muted_label(text: str) -> QLabel:
    """입력칸 앞 이름표 (옅은 회색, 작게)."""
    return theme.role(plain(QLabel(text)), "muted")


def section(text: str) -> QLabel:
    """카드 안 소제목 (페이지 제목보다 작게)."""
    return theme.role(QLabel(text), "section")


class _QuickTip(QObject):
    """도움말을 Qt 기본(0.7초)보다 빨리 띄움. 누르거나 벗어나면 안 뜸."""

    def __init__(self, w: QWidget, ms: int):
        super().__init__(w)
        self.w = w
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(ms)
        self.timer.timeout.connect(self.show)
        w.installEventFilter(self)

    def show(self):
        if self.w.toolTip() and self.w.isVisible():
            QToolTip.showText(QCursor.pos(), self.w.toolTip(), self.w)

    def eventFilter(self, _w, e):  # noqa: N802
        t = e.type()
        if t == QEvent.Type.Enter:
            self.timer.start()
        elif t in (QEvent.Type.Leave, QEvent.Type.MouseButtonPress, QEvent.Type.Wheel):
            self.timer.stop()
        elif t == QEvent.Type.ToolTip:                    # 이미 띄웠음 (다시 띄우면 깜빡임)
            return True
        return False


def quick_tip(w: QWidget, ms: int = 300) -> QWidget:
    _QuickTip(w, ms)
    return w


def help_icon(text: str) -> QLabel:
    """ⓘ — 마우스를 올리면 자세한 설명. 화면엔 한 줄 요약만 두고 긴 설명은 여기로."""
    lb = QLabel("ⓘ")
    lb.setToolTip(text)
    lb.setCursor(Qt.CursorShape.WhatsThisCursor)
    quick_tip(lb, 60)
    return theme.role(lb, "help")


def callout(text: str = "", kind: str = "callout") -> QLabel:
    """눈에 띄어야 하는 안내 상자 (kind: callout = 주의 / info = 정보). 착용 주의처럼 꼭 읽어야 하는 것만."""
    lb = QLabel(text)
    lb.setWordWrap(True)
    return theme.role(lb, kind)


def button_row(*items, stretch: bool = True, spacing: int = theme.SP2) -> QHBoxLayout:
    """버튼 줄: 왼쪽부터 내용 크기만큼, 끝은 비움. items 에 None 이 있으면 그 자리에서 띄움(오른쪽 정렬용)."""
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(spacing)
    for it in items:
        if it is None:
            row.addStretch(1)
        elif isinstance(it, int):
            row.addSpacing(it)
        elif hasattr(it, "addWidget") and not hasattr(it, "setText"):
            row.addLayout(it)
        else:
            row.addWidget(it)
    if stretch and None not in items:
        row.addStretch(1)
    return row


class Card(QFrame):
    """
    흰 카드: [제목  ⓘ ······ 오른쪽 위젯들] / 한 줄 설명 / 본문(self.body).
    QGroupBox 대신 씀 (제목 옆에 ⓘ·버튼을 둘 수 있게).
    """

    def __init__(self, title: str = "", subtitle: str = "", help_text: str = "", parent=None,
                 margins=(theme.SP4, theme.SP3 + 2, theme.SP4, theme.SP4)):
        super().__init__(parent)
        self.setObjectName("card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(*margins)
        outer.setSpacing(theme.SP2)
        self.header = QHBoxLayout()
        self.header.setContentsMargins(0, 0, 0, 0)
        self.header.setSpacing(theme.SP2)
        self.title_lb = section(title)
        self.header.addWidget(self.title_lb)
        if help_text:
            self.header.addWidget(help_icon(help_text))
        self.header.addStretch(1)
        if title or help_text:
            outer.addLayout(self.header)
        else:
            self.title_lb.setVisible(False)
        self.subtitle_lb = hint(subtitle, autohide=True)
        outer.addWidget(self.subtitle_lb)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(theme.SP2)
        outer.addLayout(self.body, 1)

    def add_header_widget(self, w):
        self.header.addWidget(w)
        return w


def page_header(title: str, summary: str = "", help_text: str = "") -> QWidget:
    """탭 맨 위: 큰 제목 + ⓘ + 한 줄 요약."""
    w = QWidget()
    lay = QVBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, theme.SP1)
    lay.setSpacing(2)
    row = QHBoxLayout()
    row.setSpacing(theme.SP2)
    row.addWidget(heading(title))
    if help_text:
        row.addWidget(help_icon(help_text))
    row.addStretch(1)
    lay.addLayout(row)
    if summary:
        lay.addWidget(hint(summary))
    return w


def hline() -> QFrame:
    f = QFrame()
    f.setFrameShape(QFrame.Shape.HLine)
    f.setStyleSheet(f"color: {theme.LINE};")
    return f


class FilterTable(QTableWidget):
    """필터 목록. editable_rows 로 지정한 행의 주파수/게인/Q 는 더블클릭으로 수정 가능."""
    COLS = ["단계", "종류", "주파수 (Hz)", "게인 (dB)", "Q"]
    EDIT_COLS = (2, 3, 4)

    def __init__(self, parent=None, editable: bool = False):
        super().__init__(0, len(self.COLS), parent)
        self.setHorizontalHeaderLabels(self.COLS)
        self.verticalHeader().setVisible(False)
        self.editable = editable
        if editable:
            self.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                 | QAbstractItemView.EditTrigger.EditKeyPressed)
        else:
            self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.setMinimumHeight(160)

    def set_filters(self, filters, editable_rows: int = 0):
        self.blockSignals(True)
        self.setRowCount(len(filters))
        for r, f in enumerate(filters):
            vals = [f.label, f.kind, f"{f.fc:.0f}" if f.fc >= 100 else f"{f.fc:.1f}", f"{f.gain:+.1f}", f"{f.q:.2f}"]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if c > 0:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not (self.editable and r < editable_rows and c in self.EDIT_COLS):
                    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.setItem(r, c, it)
        self.blockSignals(False)

    @staticmethod
    def parse(text: str) -> float | None:
        try:
            return float(text.replace("+", "").replace("Hz", "").replace("dB", "").strip())
        except ValueError:
            return None
