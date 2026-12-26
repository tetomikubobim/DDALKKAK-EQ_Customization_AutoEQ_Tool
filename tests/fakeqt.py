"""
PySide6 / pyqtgraph 가 없는 환경에서 UI 코드 흐름을 돌려 보기 위한 최소 가짜 모듈.
실제 화면은 안 그린다. 이름·호출 흐름 오류(오타, 잘못된 속성, 로직 버그)를 잡는 용도.
"""
import sys
import types


class Signal:
    def __init__(self):
        self._slots = []

    def connect(self, fn):
        self._slots.append(fn)

    def emit(self, *args):
        for fn in list(self._slots):
            try:
                fn(*args)
            except TypeError:
                fn()


class _Any:
    """아무 속성/호출이나 받아 주는 객체."""
    def __init__(self, *a, **k):
        pass

    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return _Any()

    def __call__(self, *a, **k):
        return _Any()

    def __or__(self, o):
        return self

    def __invert__(self):
        return self

    def __rand__(self, o):
        return 0

    def __iter__(self):
        return iter([])


class _Meta(type):
    def __getattr__(cls, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return _Any()


class QObject(metaclass=_Meta):
    def __init__(self, *a, **k):
        for k_, v in k.items():
            if k_ in ("activated", "timeout", "clicked") and callable(v):
                getattr(self, k_).connect(v)

    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        if n[0].islower() and (n.endswith("Changed") or n in ("itemChanged", "currentRowChanged") or n in ("clicked", "toggled", "activated", "timeout",
                                                               "sliderReleased", "textChanged")):
            s = Signal()
            object.__setattr__(self, n, s)
            return s
        return _Any()

    def blockSignals(self, b):
        object.__setattr__(self, "_blocked", b)

    def _emit(self, name, *args):
        if not self.__dict__.get("_blocked", False):
            getattr(self, name).emit(*args)


class QWidget(QObject):
    def setLayout(self, *a): pass


class QLayoutBase(QObject):
    pass


class QLabel(QWidget):
    def __init__(self, text="", *a, **k):
        super().__init__()
        self._t = text

    def setText(self, t): self._t = t
    def text(self): return self._t


class QPushButton(QWidget):
    def __init__(self, text="", *a, **k):
        super().__init__(**k)
        self._t, self._checked, self._enabled = text, False, True

    def setText(self, t): self._t = t
    def text(self): return self._t
    def setChecked(self, b): self._checked = b
    def isChecked(self): return self._checked
    def setEnabled(self, b): self._enabled = b
    def isEnabled(self): return self._enabled
    def click(self): self._emit("clicked", False)


class QCheckBox(QPushButton):
    def setChecked(self, b):
        changed = b != self._checked
        self._checked = b
        if changed:
            self._emit("toggled", b)


class QSlider(QWidget):
    def __init__(self, *a, **k):
        super().__init__()
        self._v, self._lo, self._hi = 0, 0, 99

    def setRange(self, lo, hi):
        self._lo, self._hi = lo, hi
        self.setValue(self._v)

    def value(self): return self._v
    def isSliderDown(self): return False

    def setValue(self, v):
        v = max(self._lo, min(self._hi, int(v)))
        if v != self._v:
            self._v = v
            self._emit("valueChanged", v)


class QSpinBox(QSlider):
    pass


class QDoubleSpinBox(QWidget):
    def __init__(self, *a, **k):
        super().__init__()
        self._v, self._lo, self._hi, self._en, self._dec = 0.0, 0.0, 99.0, True, 2

    def setDecimals(self, d): self._dec = d
    def setRange(self, lo, hi):
        self._lo, self._hi = lo, hi
        self._v = max(lo, min(hi, self._v))
    def value(self): return self._v
    def setEnabled(self, b): self._en = b
    def isEnabled(self): return self._en

    def setValue(self, v):
        v = round(max(self._lo, min(self._hi, float(v))), self._dec)
        if v != self._v:
            self._v = v
            self._emit("valueChanged", v)


class QTableWidgetItem:
    def __init__(self, text=""):
        self._t, self._row, self._col, self._flags = text, -1, -1, 0xFF
    def text(self): return self._t
    def setText(self, t): self._t = t
    def row(self): return self._row
    def column(self): return self._col
    def flags(self): return self._flags
    def setFlags(self, f): self._flags = f
    def setToolTip(self, t): self._tip = t
    def toolTip(self): return getattr(self, "_tip", "")
    def setTextAlignment(self, *a): pass
    def setForeground(self, *a): pass


class QComboBox(QWidget):
    def __init__(self, *a, **k):
        super().__init__()
        self._items, self._data, self._i = [], [], -1

    def addItem(self, t, data=None):
        self._items.append(t)
        self._data.append(data)
        if self._i < 0:
            self.setCurrentIndex(0)

    def addItems(self, ts):
        for t in ts:
            self.addItem(t)

    def clear(self):
        self._items, self._data = [], []
        self._i = -1

    def count(self): return len(self._items)
    def itemText(self, i): return self._items[i]
    def itemData(self, i): return self._data[i]
    def findData(self, d): return self._data.index(d) if d in self._data else -1
    def currentIndex(self): return self._i
    def currentText(self): return self._items[self._i] if 0 <= self._i < len(self._items) else ""
    def currentData(self): return self._data[self._i] if 0 <= self._i < len(self._items) else None

    def setCurrentIndex(self, i):
        if i != self._i:
            self._i = i
            self._emit("currentIndexChanged", i)
            self._emit("currentTextChanged", self.currentText())

    def setCurrentText(self, t):
        if t in self._items:
            self.setCurrentIndex(self._items.index(t))


class QLineEdit(QLabel):
    def setText(self, t):
        self._t = t
        self._emit("textChanged", t)


class QListWidget(QWidget):
    def __init__(self, *a, **k):
        super().__init__()
        self._items, self._row = [], -1

    def addItem(self, it): self._items.append(it)
    def clear(self): self._items = []
    def currentRow(self): return self._row
    def setCurrentRow(self, r):
        if r != self._row:
            self._row = r
            self._emit("currentRowChanged", r)
    def count(self): return len(self._items)
    def item(self, r): return self._items[r] if 0 <= r < len(self._items) else None


class QTableWidget(QWidget):
    def __init__(self, rows=0, cols=0, *a, **k):
        super().__init__()
        self._rows, self._items, self._sel = rows, {}, []

    def setRowCount(self, n):
        self._rows = n
        self._items = {k: v for k, v in self._items.items() if k[0] < n}
    def rowCount(self): return self._rows

    def setItem(self, r, c, it):
        it._row, it._col = r, c
        self._items[(r, c)] = it

    def item(self, r, c): return self._items.get((r, c))
    def selectedItems(self): return list(self._sel)

    def user_edit(self, r, c, text):
        it = self._items[(r, c)]
        it._t = text
        self._emit("itemChanged", it)


class QPlainTextEdit(QLabel):
    def setPlainText(self, t): self._t = t
    def toPlainText(self): return self._t


class QTimer(QObject):
    def start(self, *a):
        self._emit("timeout")


class QMessageBox(metaclass=_Meta):
    class StandardButton:
        Yes, No = 1, 2
    log = []

    @staticmethod
    def warning(*a): QMessageBox.log.append(("warning", a[1:])); return 0
    @staticmethod
    def information(*a): QMessageBox.log.append(("info", a[1:])); return 0
    @staticmethod
    def question(*a): QMessageBox.log.append(("question", a[1:])); return QMessageBox.StandardButton.Yes


class QFileDialog(metaclass=_Meta):
    next_open: list = []
    next_save: str = ""

    @staticmethod
    def getOpenFileNames(*a): return (list(QFileDialog.next_open), "")
    @staticmethod
    def getOpenFileName(*a): return ((QFileDialog.next_open or [""])[0], "")
    @staticmethod
    def getSaveFileName(*a): return (QFileDialog.next_save, "")


class QInputDialog(metaclass=_Meta):
    next_text: str | None = None      # None = 취소

    @staticmethod
    def getText(*a, **k):
        t = QInputDialog.next_text
        return ("" if t is None else t, t is not None)


class QApplication(QObject):
    @staticmethod
    def setOverrideCursor(*a): pass
    @staticmethod
    def restoreOverrideCursor(*a): pass


class _Clip:
    text_ = ""
    def setText(self, t): _Clip.text_ = t


class QGuiApplication:
    @staticmethod
    def clipboard(): return _Clip()


class PlotWidget(QWidget):
    def __init__(self, *a, **k):
        super().__init__()
        self.items = []

    def plot(self, x, y, **k):
        assert len(x) == len(y), "x/y 길이 다름"
        it = _Any()
        self.items.append(it)
        return it

    def addLegend(self, **k): return _Any()
    def setYRange(self, lo, hi, **k): self._yr = (lo, hi)
    def addItem(self, it, **k): self.items.append(it)
    def removeItem(self, it): self.items.remove(it)


def install():
    qtcore = types.ModuleType("PySide6.QtCore")
    qtgui = types.ModuleType("PySide6.QtGui")
    qtw = types.ModuleType("PySide6.QtWidgets")
    qtcore.Qt = _Any()
    qtcore.QTimer = QTimer
    qtcore.QEvent = _Any()
    qtcore.QUrl = _Any()
    qtcore.QObject = QObject
    qtcore.QPointF = _Any
    qtcore.QSize = _Any
    qtcore.QRect = _Any
    qtcore.QAbstractNativeEventFilter = object
    qtcore.QCoreApplication = _Any()
    for n in ("QKeySequence", "QBrush", "QColor", "QCursor", "QDesktopServices", "QFont", "QLinearGradient", "QPainter", "QPen", "QPixmap", "QAction"):
        setattr(qtgui, n, _Any)
    qtgui.QShortcut = QObject
    qtgui.QGuiApplication = QGuiApplication
    generic = ["QMainWindow", "QVBoxLayout", "QHBoxLayout", "QGridLayout", "QTabWidget", "QGroupBox",
               "QButtonGroup", "QFrame", "QSplitter", "QHeaderView", "QAbstractItemView",
               "QListWidgetItem", "QSizePolicy", "QScrollArea", "QDialog", "QMenu", "QSystemTrayIcon", "QToolTip"]
    qtw.QDoubleSpinBox = QDoubleSpinBox
    for n in generic:
        setattr(qtw, n, type(n, (QWidget,), {}))
    qtw.QTableWidgetItem = QTableWidgetItem
    qtw.QRadioButton = type("QRadioButton", (QCheckBox,), {})
    qtw.QListWidgetItem = type("QListWidgetItem", (QWidget,), {
        "__init__": lambda s, text="", *a: (QWidget.__init__(s), setattr(s, "_text", text))[0],
        "text": lambda s: s._text, "setText": lambda s, t: setattr(s, "_text", t),
        "setForeground": lambda s, *a: None})
    for cls in (QWidget, QLabel, QPushButton, QCheckBox, QSlider, QSpinBox, QComboBox, QLineEdit, QListWidget,
                QTableWidget, QPlainTextEdit, QMessageBox, QFileDialog, QApplication, QInputDialog):
        setattr(qtw, cls.__name__, cls)
    qtw.QMainWindow = type("QMainWindow", (QWidget,), {"setCentralWidget": lambda s, w: None,
                                                        "setWindowTitle": lambda s, t: None,
                                                        "resize": lambda s, *a: None,
                                                        "closeEvent": lambda s, e: None})
    pyside = types.ModuleType("PySide6")
    pyside.QtCore, pyside.QtGui, pyside.QtWidgets = qtcore, qtgui, qtw
    pg = types.ModuleType("pyqtgraph")
    pg.PlotWidget = PlotWidget
    pg.AxisItem = type("AxisItem", (QWidget,), {})
    pg.setConfigOptions = lambda **k: None
    pg.mkPen = lambda *a, **k: None
    pg.mkBrush = lambda *a, **k: None
    pg.FillBetweenItem = _Any
    pg.PlotDataItem = _Any
    pg.TextItem = _Any
    pg.ViewBox = type("ViewBox", (QWidget,), {})
    sys.modules.update({"PySide6": pyside, "PySide6.QtCore": qtcore, "PySide6.QtGui": qtgui,
                        "PySide6.QtWidgets": qtw, "pyqtgraph": pg})
