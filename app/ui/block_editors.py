"""
블록 설정 안의 편집기: PEQ(필터 표) · 기본 조정(프리앰프·지연·채널 섞기·밸런스) · 그래픽 EQ · 리버브(노브) · 적용 채널.

각 편집기: load(블록, 채널 목록) 로 채우고, 값을 바꾸면 블록 params 를 그 자리에서 고친 뒤 on_change(메시지) 를 부름.
'+ 필터' · '+ 항목' 처럼 블록 안에 넣는 것은 여기서 (목록의 '+ 추가'는 큰 블록만).
"""
from __future__ import annotations

import math

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QPushButton, QCheckBox, QComboBox,
                               QDoubleSpinBox, QToolButton, QMenu, QLabel, QLineEdit, QDial, QScrollArea, QFrame)

from ..core import chains, vital
from .common import hint, muted_label, button_row
from . import theme
from .theme import role

CH_NAMES = {2: ["L", "R"], 4: ["L", "R", "RL", "RR"], 6: ["L", "R", "C", "SUB", "RL", "RR"],
            8: ["L", "R", "C", "SUB", "RL", "RR", "SL", "SR"]}


def device_channels(n: int) -> list[str]:
    return CH_NAMES.get(int(n or 2), CH_NAMES[8] if (n or 2) > 8 else CH_NAMES[2])


def ch_label(ch: str) -> str:
    """'' → 전체, 'L' → L만, 'L R' → L R."""
    ch = " ".join(str(ch or "").split())
    if not ch or ch.lower() == "all":
        return "전체"
    return f"{ch}만" if " " not in ch else ch


def _spin(lo, hi, dec, step, suffix="", w=0) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setSingleStep(step)
    if suffix:
        s.setSuffix(suffix)
    s.setKeyboardTracking(False)
    if w:
        s.setMinimumWidth(w)
    return s


def _x_button() -> QToolButton:
    b = QToolButton()
    b.setText("✕")
    b.setToolTip("빼기")
    b.setAutoRaise(True)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


class ChannelChip(QWidget):
    """적용 채널: 채널마다 상자 (켜짐 = 강조색). 누르면 꺼지고 다시 누르면 켜짐. '+' 로 RL · RR · C … 더하기.

    값: '' = 장치의 모든 채널 (2채널 장치면 L R 상자가 다 켜진 것과 같음), 아니면 켠 채널들 ('L', 'L R RL' …).
    마지막 하나는 못 끔 (아무 채널도 없으면 블록이 소리에 안 걸림).
    """
    BASE = ("L", "R")

    def __init__(self, on_change, parent=None):
        super().__init__(parent)
        self.on_change = on_change
        self._value = ""
        self._chans: list[str] = list(self.BASE)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.title = QLabel("적용 채널")
        role(self.title, "muted")
        lay.addWidget(self.title)
        self.box_lay = QHBoxLayout()
        self.box_lay.setSpacing(4)
        lay.addLayout(self.box_lay)
        self.btn_add = QToolButton()
        self.btn_add.setObjectName("chAdd")
        self.btn_add.setText("+")
        self.btn_add.setToolTip("채널 더하기 (RL · RR · C · SUB …)")
        self.btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu_ = QMenu(self)
        self.btn_add.setMenu(self.menu_)
        self.menu_.aboutToShow.connect(self._fill_menu)
        lay.addWidget(self.btn_add)
        self.boxes: dict[str, QToolButton] = {}

    # 값 ↔ 상자
    def _order(self, names) -> list[str]:
        order = {n: i for i, n in enumerate(self._chans)}
        return sorted(dict.fromkeys(names), key=lambda x: (order.get(x, 99), x))

    def active(self) -> list[str]:
        return list(self._chans) if not self._value else self._value.split()

    def shown(self) -> list[str]:
        """보이는 상자: L R + 켠 채널 (모든 채널이면 장치 채널 다)."""
        return self._order([*[c for c in self.BASE if c in self._chans or not self._value], *self.active()])

    def set_value(self, ch: str, chans: list[str]):
        v = " ".join(str(ch or "").split())
        self._value = "" if v.lower() == "all" else v
        self._chans = list(chans) or list(self.BASE)
        self._rebuild()

    def value(self) -> str:
        return self._value

    def _rebuild(self):
        for b in self.boxes.values():
            b.setParent(None)
            b.deleteLater()
        self.boxes = {}
        act = set(self.active())
        for c in self.shown():
            b = QToolButton()
            b.setObjectName("chBox")
            b.setText(c)
            b.setCheckable(True)
            b.setChecked(c in act)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(f"{c} 채널에 걸기 — 누르면 {'빼요' if c in act else '넣어요'}")
            b.clicked.connect(lambda _on=False, c=c: self.toggle(c))
            self.box_lay.addWidget(b)
            self.boxes[c] = b
        self.btn_add.setVisible(bool(self._extra()))

    def _extra(self) -> list[str]:
        """'+' 메뉴: 아직 상자가 없는 채널 (장치 채널 먼저, 그다음 7.1 이름)."""
        shown = set(self.shown())
        return [c for c in dict.fromkeys([*self._chans, *CH_NAMES[8]]) if c not in shown]

    def _fill_menu(self):
        self.menu_.clear()
        for c in self._extra():
            a = self.menu_.addAction(c if c in self._chans else f"{c}  (지금 장치엔 없음)", lambda c=c: self.add(c))
            a.setToolTip("" if c in self._chans else "장치가 이 채널을 안 쓰면 소리에 안 걸려요")

    def toggle(self, c: str):
        act = self.active()
        if c in act:
            if len(act) == 1:                         # 마지막 하나는 못 끔
                self.boxes[c].setChecked(True)
                return
            act.remove(c)
        else:
            act.append(c)
        self._set(act)

    def add(self, c: str):
        self._set([*self.active(), c])

    def _set(self, act: list[str]):
        act = self._order(act)
        v = "" if set(act) == set(self._chans) else " ".join(act)    # 장치 채널을 다 켜면 = 모든 채널
        self._value = v
        self._rebuild()
        self.on_change(v)


def _ch_combo(chans: list[str], cur: str) -> QComboBox:
    cb = QComboBox()
    cb.addItem("전체", "")
    for c in chans:
        cb.addItem(c, c)
    cur = " ".join(str(cur or "").split())
    if cur and cb.findData(cur) < 0:
        cb.addItem(cur, cur)
    cb.setCurrentIndex(max(0, cb.findData(cur)))
    return cb


class _RowsEditor(QWidget):
    """줄이 늘었다 줄었다 하는 편집기 공통 (스크롤 안 격자)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.on_change = lambda msg="": None
        self.block: chains.Block | None = None
        self.chans: list[str] = ["L", "R"]
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.SP2)
        self.grid_w = QWidget()
        self.grid = QGridLayout(self.grid_w)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(6)
        self.grid.setVerticalSpacing(4)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll.setWidget(self.grid_w)
        lay.addWidget(self.scroll, 1)
        self.bottom = QHBoxLayout()
        lay.addLayout(self.bottom)

    def unscroll(self):
        """그룹 설정 안처럼 바깥이 스크롤하면: 안쪽 스크롤 없이 줄 수만큼 키가 큼."""
        if self.scroll is None:
            return
        self.scroll.takeWidget()
        self.grid_w.setObjectName("rowsGrid")
        self.grid_w.setStyleSheet("#rowsGrid { background: transparent; }")
        self.layout().replaceWidget(self.scroll, self.grid_w)
        self.scroll.deleteLater()
        self.scroll = None

    def _clear(self):
        while self.grid.count():
            it = self.grid.takeAt(0)
            w = it.widget()
            if w is None:
                continue
            if w is getattr(self, "empty_lb", None):     # 안내 글은 계속 다시 씀 — 지우면 다음에 비울 때 오류
                w.hide()
                continue
            w.setParent(None)
            w.deleteLater()

    def load(self, block: chains.Block, chans: list[str]):
        self.block = block
        self.chans = list(chans)
        self.rebuild()

    def rebuild(self):
        raise NotImplementedError


class PeqEditor(_RowsEditor):
    HEAD = ("", "종류", "주파수", "게인", "Q · 기울기(/oct)", "채널", "")

    def __init__(self, parent=None, types=None, source: bool = False, channels: bool = True):
        """types: 고를 수 있는 종류 (없으면 전부) · source: 채널 칸 대신 '구분'(필터를 만든 단계) 칸 — Auto EQ · 개인화용.
        channels=False: 채널 칸 없음 (스템)."""
        super().__init__(parent)
        self.types, self.source, self.channels = types, source, channels
        self.row_w: dict[int, dict] = {}                # 줄 → {"on"·"fc"·"gain"·"q": 칸}
        self.btn_add = QPushButton("+ 필터")
        role(self.btn_add, "soft")
        self.btn_add.setToolTip("필터를 하나 더해요 (피크 1 kHz 0 dB 로 시작)")
        self.bottom.addWidget(self.btn_add)
        self.bottom.addStretch(1)
        self.btn_add.clicked.connect(self.add_filter)
        self.empty_lb = hint("'+ 필터'로 필터를 넣어요. 종류: 피크 · 로우/하이 셸프 · 로우컷/하이컷(기울기) · 밴드패스 · 노치 · 올패스.")

    @property
    def filters(self) -> list:
        return self.block.params.setdefault("filters", []) if self.block is not None else []

    def add_filter(self, **kw):
        if self.block is None:
            return
        self.filters.append(chains.new_filter(**kw))
        self.rebuild()
        self.on_change("필터를 더했어요")

    def remove_filter(self, i: int):
        if 0 <= i < len(self.filters):
            self.filters.pop(i)
            self.rebuild()
            self.on_change("필터를 뺐어요")

    def set_values(self, i: int, **kw):
        """그래프에서 점을 끌 때: 값과 칸만 맞춤 (알림은 부르는 쪽이)."""
        if not 0 <= i < len(self.filters):
            return
        self.filters[i].update(kw)
        for k, v in kw.items():
            w = self.row_w.get(i, {}).get(k)
            if w is not None:
                w.blockSignals(True)
                w.setChecked(v) if k == "on" else w.setValue(v)
                w.blockSignals(False)

    def rebuild(self):
        self._clear()
        self.row_w = {}
        fs = self.filters
        if not fs:
            self.grid.addWidget(self.empty_lb, 0, 0, 1, len(self.HEAD))
            self.empty_lb.show()
            return
        for c, t in enumerate(self.HEAD):
            if t and (self.channels or t != "채널"):
                self.grid.addWidget(muted_label("구분" if self.source and t == "채널" else t), 0, c)
        for i, f in enumerate(fs):
            self._row(i + 1, i, f)
        for c, k in ((1, 1), (2, 3), (3, 2), (4, 2), (5, 1)):
            self.grid.setColumnStretch(c, k)
        self.grid.setRowStretch(len(fs) + 1, 1)

    def _row(self, r: int, i: int, f: dict):
        on = QCheckBox()
        on.setChecked(bool(f.get("on", True)))
        on.setToolTip("켜기 / 끄기")
        ty = QComboBox()
        for t, n in chains.PEQ_TYPES:
            if self.types is None or t in self.types:
                ty.addItem(n, t)
        ty.setCurrentIndex(max(0, ty.findData(f.get("type", "PK"))))
        fc = _spin(10, 24000, 1, 10, " Hz")
        fc.setValue(float(f.get("fc", 1000)))
        gain = _spin(-30, 30, 1, 0.5, " dB")
        gain.setValue(float(f.get("gain", 0)))
        q = _spin(0.05, 40, 3, 0.1)
        q.setValue(float(f.get("q", 1)))
        slope = QComboBox()
        for v, n in chains.SLOPES:
            slope.addItem(n, v)
        slope.setCurrentIndex(max(0, slope.findData(str(f.get("slope", "24")))))
        slope.setToolTip("기울기 (dB/oct). LR = 링크위츠-라일리 (크로스오버용, 겹쳐도 평탄)")
        ch = _ch_combo(self.chans, f.get("ch", ""))
        src = None
        if self.source:
            full = str(f.get("label") or "직접 추가")
            src = muted_label(full if len(full) <= 12 else full[:11] + "…")
            src.setToolTip(full)
        for w_ in (ty, fc, gain, q, slope, ch):
            role(w_, "compact")
        for w_ in (ty, slope, ch):
            w_.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        for w_, mw in ((fc, 86), (gain, 70), (q, 64)):
            w_.setMinimumWidth(mw)
            w_.setMaximumWidth(140)
        x = _x_button()
        self.row_w[i] = {"on": on, "fc": fc, "gain": gain, "q": q}
        for c, w in enumerate((on, ty, fc, gain, q, src or ch, x)):
            self.grid.addWidget(w, r, c)
        self.grid.addWidget(slope, r, 4)
        if src is not None or not self.channels:
            self.grid.removeWidget(ch)
            ch.setParent(self.grid_w)
            ch.hide()

        def shape():
            t = f.get("type", "PK")
            gain.setEnabled(t in chains.GAIN_TYPES)
            cut = t in ("HP", "LP")
            slope.setVisible(cut)
            q.setVisible(not cut)
            q.setEnabled(t in chains.Q_TYPES)
            if t == "AP1":
                q.setToolTip("1차 올패스는 Q 가 없어요")
            else:
                q.setToolTip("Q (클수록 좁음)" if t != "LSC" and t != "HSC" else "Q (셸프 기울기, 0.71 = 보통)")
        shape()

        def put(key, v, label=""):
            if f.get(key) == v:
                return
            f[key] = v
            if key == "type":
                shape()
            self.on_change(label)
        on.toggled.connect(lambda v: put("on", bool(v)))
        ty.activated.connect(lambda _i: put("type", ty.currentData()))
        fc.valueChanged.connect(lambda v: put("fc", float(v)))
        gain.valueChanged.connect(lambda v: put("gain", float(v)))
        q.valueChanged.connect(lambda v: put("q", float(v)))
        slope.activated.connect(lambda _i: put("slope", slope.currentData()))
        ch.activated.connect(lambda _i: put("ch", ch.currentData() or ""))
        x.clicked.connect(lambda: QTimer.singleShot(0, lambda: self.remove_filter(i)))


class BasicEditor(_RowsEditor):
    """기본 조정: 프리앰프 · 지연 · 채널 섞기 · 좌우 밸런스 — '+ 항목'으로 블록 안에 더함."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.btn_add = QPushButton("+ 항목 ▾")
        role(self.btn_add, "soft")
        m = QMenu(self.btn_add)
        tips = {"preamp": "음량 (dB)", "delay": "소리를 늦춤 (ms) — 채널마다 다르게 하면 위치 맞춤",
                "copy": "채널끼리 섞기 (예: L=0.5*L+0.5*R)", "balance": "좌우 크기 (+ 면 오른쪽으로)"}
        for t, n in chains.BASIC_TYPES:
            a = m.addAction(n, lambda t=t: self.add_item(t))
            a.setToolTip(tips.get(t, ""))
        m.setToolTipsVisible(True)
        self.btn_add.setMenu(m)
        self.bottom.addWidget(self.btn_add)
        self.bottom.addStretch(1)
        self.empty_lb = hint("'+ 항목'으로 프리앰프 · 지연 · 채널 섞기 · 좌우 밸런스를 넣어요.")

    @property
    def items(self) -> list:
        return self.block.params.setdefault("items", []) if self.block is not None else []

    def add_item(self, t: str):
        if self.block is None:
            return
        self.items.append(chains.new_item(t))
        self.rebuild()
        self.on_change(f"{chains.BASIC_NAMES.get(t, t)}을(를) 더했어요")

    def remove_item(self, i: int):
        if 0 <= i < len(self.items):
            self.items.pop(i)
            self.rebuild()
            self.on_change("항목을 뺐어요")

    def rebuild(self):
        self._clear()
        if not self.items:
            self.grid.addWidget(self.empty_lb, 0, 0, 1, 4)
            self.empty_lb.show()
            return
        for i, it in enumerate(self.items):
            self._row(i, it)
        self.grid.setColumnStretch(2, 1)
        self.grid.setRowStretch(len(self.items), 1)

    def _row(self, r: int, it: dict):
        on = QCheckBox()
        on.setChecked(bool(it.get("on", True)))
        name = QLabel(chains.BASIC_NAMES.get(it.get("type"), it.get("type", "")))
        name.setMinimumWidth(76)
        box = QWidget()
        bl = QHBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(6)
        t = it.get("type")

        def put(key, v):
            if it.get(key) != v:
                it[key] = v
                self.on_change("")
        if t == "preamp":
            s = _spin(-60, 30, 1, 0.5, " dB", 96)
            s.setValue(float(it.get("db", 0)))
            s.valueChanged.connect(lambda v: put("db", float(v)))
            bl.addWidget(s)
            bl.addStretch(1)
        elif t == "delay":
            s = _spin(-1000, 1000, 3, 0.1, " ms", 110)
            s.setValue(float(it.get("ms", 0)))
            s.setToolTip("ms (48 kHz 에서 1 샘플 ≈ 0.0208 ms). 음수면 다른 채널보다 앞당긴 셈이 되게 나머지를 늦춰요(엔진).")
            cb = _ch_combo(self.chans, it.get("ch", ""))
            cb.setToolTip("늦출 채널")
            s.valueChanged.connect(lambda v: put("ms", float(v)))
            cb.activated.connect(lambda _i: put("ch", cb.currentData() or ""))
            bl.addWidget(s)
            bl.addWidget(muted_label("채널"))
            bl.addWidget(cb)
            bl.addStretch(1)
        elif t == "copy":
            e = QLineEdit(str(it.get("expr", "")))
            e.setPlaceholderText("예: L=0.5*L+0.5*R R=L")
            e.setToolTip("EqualizerAPO Copy 문법: 대상=원본(+원본…), 원본 앞에 배율(0.5*) 이나 dB(-6dB*) 를 붙여요.")
            e.editingFinished.connect(lambda: put("expr", " ".join(e.text().split())))
            bl.addWidget(e, 1)
        elif t == "balance":
            s = _spin(-24, 24, 1, 0.5, " dB", 96)
            s.setValue(float(it.get("db", 0)))
            s.setToolTip("+ 면 오른쪽으로 (왼쪽을 그만큼 내림), - 면 왼쪽으로")
            s.valueChanged.connect(lambda v: put("db", float(v)))
            bl.addWidget(s)
            bl.addWidget(muted_label("+ = 오른쪽으로"))
            bl.addStretch(1)
        x = _x_button()
        on.toggled.connect(lambda v: put("on", bool(v)))
        x.clicked.connect(lambda: QTimer.singleShot(0, lambda: self.remove_item(r)))
        self.grid.addWidget(on, r, 0)
        self.grid.addWidget(name, r, 1)
        self.grid.addWidget(box, r, 2)
        self.grid.addWidget(x, r, 3)


class GeqEditor(_RowsEditor):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.btn_add = QPushButton("+ 점")
        role(self.btn_add, "soft")
        self.btn_add.clicked.connect(self.add_point)
        self.bottom.addWidget(self.btn_add)
        self.bottom.addWidget(hint("점 사이는 이어서 그려요 (EqualizerAPO GraphicEQ)."), 1)

    @property
    def points(self) -> list:
        return self.block.params.setdefault("points", []) if self.block is not None else []

    def add_point(self):
        if self.block is None:
            return
        last = max((float(p[0]) for p in self.points), default=500.0)
        self.points.append([min(20000.0, round(last * 2)), 0.0])
        self.rebuild()
        self.on_change("점을 더했어요")

    def remove_point(self, i: int):
        if 0 <= i < len(self.points):
            self.points.pop(i)
            self.rebuild()
            self.on_change("점을 뺐어요")

    def rebuild(self):
        self._clear()
        self.grid.addWidget(muted_label("주파수"), 0, 0)
        self.grid.addWidget(muted_label("게인"), 0, 1)
        for i, pt in enumerate(self.points):
            hz = _spin(10, 24000, 0, 10, " Hz", 96)
            hz.setValue(float(pt[0]))
            db = _spin(-30, 30, 1, 0.5, " dB", 90)
            db.setValue(float(pt[1]))
            x = _x_button()

            def put(k, v, pt=pt):
                if pt[k] != v:
                    pt[k] = v
                    self.on_change("")
            hz.valueChanged.connect(lambda v, put=put: put(0, float(v)))
            db.valueChanged.connect(lambda v, put=put: put(1, float(v)))
            x.clicked.connect(lambda _c=False, i=i: QTimer.singleShot(0, lambda: self.remove_point(i)))
            self.grid.addWidget(hz, i + 1, 0)
            self.grid.addWidget(db, i + 1, 1)
            self.grid.addWidget(x, i + 1, 2)
        self.grid.setColumnStretch(3, 1)
        self.grid.setRowStretch(len(self.points) + 1, 1)


class Dial(QDial):
    """스크롤 한 칸 · 방향키 한 번 = 늘 같은 폭 (Qt 기본은 한 칸에 3). 크게 옮길 때는 끌기."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._wheel = 0
        self.on_step = lambda n: self.setValue(self.value() + n)
        self.snap = 0                                  # 끌 때 0 에서 이만큼 안이면 0 에 멈춤

    def wheelEvent(self, e):  # noqa: N802
        d = e.angleDelta().y() or e.angleDelta().x()
        if d * self._wheel < 0:
            self._wheel = 0
        self._wheel += d
        n = int(self._wheel / 120)                     # 터치패드 · 고해상도 휠은 모아서 한 칸
        self._wheel -= n * 120
        if n:
            self.on_step(n)
        e.accept()

    def keyPressEvent(self, e):  # noqa: N802
        n = {Qt.Key.Key_Up: 1, Qt.Key.Key_Right: 1, Qt.Key.Key_Down: -1, Qt.Key.Key_Left: -1}.get(e.key())
        self.on_step(n) if n else super().keyPressEvent(e)

    def mousePressEvent(self, e):  # noqa: N802
        super().mousePressEvent(e)
        self._snap()

    def mouseMoveEvent(self, e):  # noqa: N802
        super().mouseMoveEvent(e)
        self._snap()

    def _snap(self):
        if self.value() and abs(self.value()) < self.snap:
            self.setValue(0)


class Knob(QWidget):
    """노브 + 값 글자 (리버브 양 등). step = 스크롤 한 칸에 움직이는 양."""

    def __init__(self, title: str, lo: int, hi: int, suffix: str = "%", parent=None, size: int = 84, fmt=None, step: int = 1,
                 title_w: QWidget | None = None):
        super().__init__(parent)
        self.text = fmt or (lambda v: f"{v}{suffix}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.dial = Dial()
        self.dial.on_step = lambda n: self.dial.setValue(self.dial.value() + n * step)
        self.dial.setRange(lo, hi)
        self.dial.setNotchesVisible(True)
        self.dial.setFixedSize(size, size)
        self.value_lb = QLabel("")
        self.value_lb.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.value_lb.setStyleSheet("font-weight: 700;")
        t = title_w or muted_label(title)
        if title_w is None:
            t.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.dial, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.value_lb)
        lay.addWidget(t, 0, Qt.AlignmentFlag.AlignHCenter if title_w is not None else Qt.AlignmentFlag(0))
        self.dial.valueChanged.connect(lambda v: self.value_lb.setText(self.text(v)))

    def set(self, v: int):
        self.dial.blockSignals(True)
        self.dial.setValue(int(v))
        self.dial.blockSignals(False)
        self.value_lb.setText(self.text(int(v)))


class ReverbEditor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.on_change = lambda msg="": None
        self.block: chains.Block | None = None
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.knob = Knob("리버브 양", 1, 100)
        lay.addWidget(self.knob, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.addWidget(hint("작은 방의 짧은 울림을 더해요. 가운데 소리(보컬)의 음색 · 크기는 그대로예요. "
                           "크로스피드와 같이 쓰도록 맞춰 만든 울림이에요."))
        self.warn_lb = QLabel("")
        self.warn_lb.setWordWrap(True)
        self.warn_lb.setStyleSheet(f"color: {theme.ORANGE};")
        col.addWidget(self.warn_lb)
        col.addStretch(1)
        lay.addLayout(col, 1)
        self._timer = QTimer(self)                      # 돌리는 동안엔 모았다가 (WAV 다시 만드는 데 시간이 걸림)
        self._timer.setSingleShot(True)
        self._timer.setInterval(300)
        self._timer.timeout.connect(lambda: self.on_change(""))
        self.knob.dial.valueChanged.connect(self._on_value)

    def load(self, block: chains.Block, has_crossfeed: bool):
        self.block = block
        self.knob.set(int(block.params.get("amount", 50)))
        self.warn_lb.setText("" if has_crossfeed else "크로스피드가 꺼져 있어요 — 크로스피드와 같이 쓰도록 만든 울림이라 "
                                                     "혼자 쓰면 음색이 조금 달라질 수 있어요.")

    def _on_value(self, v: int):
        if self.block is not None and int(self.block.params.get("amount", 50)) != int(v):
            self.block.params["amount"] = int(v)
            self._timer.start()


def _hz(v: float) -> str:
    return f"{v / 1000:.1f} kHz"


class VitalEditor(QWidget):
    """Vital DSP: 노브 여덟 개."""
    LOG = {"mid_hi", "lc_freq"}                       # 주파수: 노브 0~TOP 을 로그로 (0.1 kHz 가 어디서든 한 칸 넘게)
    TOP = 4000
    KNOBS = (
        ("process", "강도", "전체 세기. 올릴수록 저음과 고음이 살아나고 답답한 중역이 내려가요.\n저음 · Mid-Hi Tune 은 이 값을 올린 만큼 걸려요."),
        ("bass", "저음", "왼쪽(Soft) = 깊고 둥근 저음, 오른쪽(Tight) = 단단하고 타격감 있는 저음 (50 Hz 에서 위상이 반 바퀴 돌아요).\n"
                        "가운데 = 저음을 안 건드림."),
        ("bass_comp", "저음 컴프레서", "'저음' 노브가 더한 저음만 눌러서 큰 저음이 튀지 않게 해요. 원래 저음과 고음은 그대로예요."),
        ("mid_hi", "Mid-Hi Tune", "이 주파수부터 위는 올리고, 그 아래 중역은 살짝 내려요. 보통 2~8 kHz.\n"
                                  "끄면 올리기 · 내리기 · 이쪽 배음이 모두 빠지고, 강도는 저음 세기로만 쓰여요."),
        ("lc_freq", "LC-EQ 주파수", "'LC-EQ 세기'로 살릴 고음이 시작되는 곳. 낮추면 목소리의 또렷함, 높이면 공기감."),
        ("lc_gain", "LC-EQ 세기", "고음을 더 선명하게. 강도가 0 이어도 따로 걸려요."),
        ("expander", "Stereo Expander", "좌우가 다른 소리를 반대쪽에 뒤집어 섞어서 무대를 넓혀요. 가운데 소리는 그대로예요."),
        ("harmonics", "배음", "진공관 배음. 중고역은 강도를, 저음까지 포함한 전체는 Stereo Expander 를 올린 만큼 붙어요. 0 = 없음."),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.on_change = lambda msg="": None
        self.block: chains.Block | None = None
        self.knobs: dict[str, Knob] = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.setSpacing(theme.SP2)
        for key, title, tip in self.KNOBS:
            _n, lo, hi, _d = vital.PARAMS[key]
            log = key in self.LOG
            if key == "mid_hi":
                self.chk_mid = QCheckBox(title)
                self.chk_mid.toggled.connect(self._set_mid)
            k = self.knobs[key] = Knob(title, 0 if log else lo, self.TOP if log else hi, size=62,
                                       title_w=self.chk_mid if key == "mid_hi" else None,
                                       fmt=(lambda v, key=key: _hz(self.value(key, v))) if log else
                                       self._bass_text if key == "bass" else None)
            k.setToolTip(tip)
            if log:                                      # 스크롤 한 칸 = 0.1 kHz
                k.dial.setSingleStep(self.TOP // 40)     # 눈금이 다른 노브만큼만 촘촘하게
                k.dial.on_step = lambda n, k=k, key=key: k.dial.setValue(self.pos(key, self.value(key, k.dial.value()) + 100 * n))
            elif key == "bass":
                k.dial.snap = 3                          # 끌 때 가운데에 잘 멈추게
            k.dial.valueChanged.connect(lambda v, key=key: self._set(key, v))
            row.addWidget(k, 1)
        lay.addLayout(row)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(200)
        self._timer.timeout.connect(lambda: self.on_change(""))

    @staticmethod
    def _bass_text(v: int) -> str:
        return "0" if not v else f"{'Soft' if v < 0 else 'Tight'} {abs(v)}"

    @classmethod
    def value(cls, key: str, pos: int) -> float:
        """노브 자리 → 값."""
        if key not in cls.LOG:
            return float(pos)
        _n, lo, hi, _d = vital.PARAMS[key]
        return float(min(hi, max(lo, round(lo * (hi / lo) ** (pos / cls.TOP) / 100) * 100)))

    @classmethod
    def pos(cls, key: str, value: float) -> int:
        if key not in cls.LOG:
            return int(round(value))
        _n, lo, hi, _d = vital.PARAMS[key]
        return int(round(cls.TOP * math.log(min(hi, max(lo, value)) / lo) / math.log(hi / lo)))

    def load(self, block: chains.Block):
        self.block = block
        for key, v in vital.clean(block.params).items():
            if key in self.knobs:
                self.knobs[key].set(self.pos(key, v))
            else:                                        # mid_hi_on
                self.chk_mid.blockSignals(True)
                self.chk_mid.setChecked(bool(v))
                self.chk_mid.blockSignals(False)
                self.knobs["mid_hi"].dial.setEnabled(bool(v))

    def _set_mid(self, on: bool):
        self.knobs["mid_hi"].dial.setEnabled(on)
        if self.block is not None:
            self.block.params["mid_hi_on"] = int(on)
            self.on_change("Mid-Hi Tune 을 " + ("켰어요" if on else "껐어요"))

    def _set(self, key: str, pos: int):
        v = self.value(key, pos)
        if self.block is not None and self.block.params.get(key) != v:
            self.block.params[key] = v
            self._timer.start()


PHON_MIN, PHON_MAX = 50, 90                  # 기준 음압 범위 (dB SPL)


class LoudnessEditor(QWidget):
    """라우드니스 보정: 기준 볼륨(= 보정 없음) · 기준 음압 · 세기. 지금 볼륨은 보이는 동안만 읽음."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.on_change = lambda msg="": None
        self.block: chains.Block | None = None
        self.device = ""
        self._loading = False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.knob = Knob("세기", 0, 100)
        lay.addWidget(self.knob, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        self.on_calibrate = lambda block: None      # 창이 넣어 줌: 소음계로 맞추기
        self.ref = _spin(-60, 30, 1, 1, " dB", 96)
        self.ref.setToolTip("이 볼륨에서는 보정이 없고, 이보다 낮출수록 저음과 초고음을 더 살려요")
        self.btn_now = QPushButton("지금 볼륨으로")
        self.btn_now.setToolTip("평소 '크게 듣는' 볼륨으로 맞춘 뒤 누르세요")
        self.phon = _spin(PHON_MIN, PHON_MAX, 0, 1, " dB", 96)
        self.phon.setToolTip("기준 볼륨일 때 듣는 자리의 음압 (dB SPL). 모르면 75 그대로 두세요.")
        self.btn_cal = QPushButton("소음계로 맞추기…")
        self.btn_cal.setToolTip("핑크 노이즈를 틀고 소음계로 재서 기준 볼륨 · 기준 음압을 정해요")
        grid = QGridLayout()
        grid.setHorizontalSpacing(theme.SP2)
        grid.setVerticalSpacing(theme.SP2)
        for r, (t, sp, btn) in enumerate((("기준 볼륨", self.ref, self.btn_now), ("기준 음압", self.phon, self.btn_cal))):
            for k, x in enumerate((muted_label(t), sp, btn)):
                grid.addWidget(x, r, k)
        grid.setColumnStretch(3, 1)
        col.addLayout(grid)
        self.now_lb = QLabel("")
        self.now_lb.setWordWrap(True)
        col.addWidget(self.now_lb)
        self.hint_lb = hint("귀는 작은 소리에서 저음을 훨씬 못 들어요 (등청감 곡선, ISO 226). Windows 볼륨을 기준보다 낮추면 그만큼 "
                           "저음을 남겨요. 찌그러지지 않게 저음을 올리는 대신 나머지를 내리니, 전체 소리가 생각보다 작아지면 볼륨을 "
                           "조금 올리면 돼요. DAC · 앰프의 노브로 줄인 건 알 수 없어요.")
        col.addWidget(self.hint_lb)
        col.addStretch(1)
        lay.addLayout(col, 1)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(200)
        self._timer.timeout.connect(lambda: self.on_change(""))
        self._poll = QTimer(self)
        self._poll.setInterval(1000)
        self._poll.timeout.connect(self.refresh_now)
        self.knob.dial.valueChanged.connect(lambda v: self._set("amount", int(v)))
        self.ref.valueChanged.connect(lambda v: self._set("ref_db", round(float(v), 2)))
        self.phon.valueChanged.connect(lambda v: self._set("phon", float(v)))
        self.btn_now.clicked.connect(self.use_now)
        self.btn_cal.clicked.connect(lambda: self.on_calibrate(self.block) if self.block is not None else None)

    @staticmethod
    def read_volume(device: str) -> float | None:
        from ..core.volume import device_volume_db
        return device_volume_db(device)

    def load(self, block: chains.Block, device: str = ""):
        self.block, self.device = block, device
        p = block.params
        self._loading = True
        try:
            self.knob.set(int(p.get("amount", 100)))
            self.ref.setValue(float(p.get("ref_db", 0)))
            self.phon.setValue(float(p.get("phon", 75)))
        finally:
            self._loading = False
        self.refresh_now()

    def _set(self, key: str, v):
        if self._loading or self.block is None or self.block.params.get(key) == v:
            return
        self.block.params[key] = v
        self.refresh_now()
        self._timer.start()

    def use_now(self):
        v = self.read_volume(self.device)
        if v is not None:
            self.ref.setValue(v)

    def refresh_now(self):
        v = self.read_volume(self.device)
        self.btn_now.setEnabled(v is not None)
        self.btn_cal.setEnabled(v is not None)
        if v is None:
            self.now_lb.setText("지금 볼륨을 읽지 못했어요 — 이럴 땐 보정하지 않아요 (ASIO 는 Windows 볼륨을 안 거쳐요).")
            return
        d = v - self.ref.value()
        self.now_lb.setText(f"지금 볼륨 {v:.1f} dB — " + (
            "기준 볼륨이라 보정 없음" if abs(d) < 0.5 else
            f"기준보다 {-d:.0f} dB 작아서 저음을 살리는 중" if d < 0 else f"기준보다 {d:.0f} dB 커서 저음을 조금 덜어 내는 중"))

    def showEvent(self, e):
        super().showEvent(e)
        self._poll.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._poll.stop()


def section_row(*widgets) -> QHBoxLayout:
    return button_row(*widgets)


class LevelMeter(QWidget):
    """왼쪽 띠의 L/R 레벨 막대 (dBFS). 누르면 출력 ↔ 입력. 0 dBFS 를 넘은 적 있으면 위쪽이 빨갛게 (누르면 지움)."""
    LO, HI = -48.0, 3.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.show_input = False
        self.levels: list[float] = []        # 선형 피크
        self.names: list[str] = ["L", "R"]
        self.hold: list[float] = []          # dB 피크 홀드
        self._hold_t: list[float] = []
        self.clipped = False
        self.active = False
        self.setMinimumSize(56, 90)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._tip()

    def _tip(self):
        self.setToolTip(("입력" if self.show_input else "출력") + " 레벨 (dBFS, L · R). 누르면 "
                        + ("출력" if self.show_input else "입력") + " 으로 바꿔요. 맨 위가 빨가면 0 dB 를 넘었던 것 (클리핑) — "
                        "프리앰프를 내리거나 '자동'을 켜세요.")

    def mousePressEvent(self, e):
        if self.clipped:
            self.clipped = False
        else:
            self.show_input = not self.show_input
            self._tip()
        self.update()

    def set_levels(self, inp: list | None, out: list | None, names: list[str] | None = None, now: float = 0.0):
        lv = (inp if self.show_input else out) or []
        self.active = bool(lv)
        self.levels = list(lv[:2]) if len(lv) >= 2 else list(lv)
        if names:
            self.names = names[:len(self.levels)] or self.names
        import math
        db = [20 * math.log10(v) if v > 1e-6 else -120.0 for v in self.levels]
        if len(self.hold) != len(db):
            self.hold, self._hold_t = list(db), [now] * len(db)
        for i, d in enumerate(db):
            if d >= self.hold[i] or now - self._hold_t[i] > 1.5:
                self.hold[i], self._hold_t[i] = d, now
        if not self.show_input and any(d > 0.0 for d in db):
            self.clipped = True
        self.update()

    def _y(self, db: float, top: int, h: int) -> int:
        f = (min(self.HI, max(self.LO, db)) - self.LO) / (self.HI - self.LO)
        return int(top + h * (1 - f))

    def paintEvent(self, _e):
        import math
        from PySide6.QtGui import QPainter, QColor, QFont
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        top, bot = 6, H - 16
        h = bot - top
        n = 2
        bw = 10
        gap = 6
        x0 = (W - (n * bw + gap)) // 2 + 6
        f = QFont(self.font())
        f.setPixelSize(9)
        p.setFont(f)
        # 눈금
        p.setPen(QColor(theme.TEXT3))
        for d in (0, -12, -24, -36):
            y = self._y(d, top, h)
            p.drawText(0, y - 6, x0 - 4, 12, int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), str(d))
        for i in range(n):
            x = x0 + i * (bw + gap)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.FILL))
            p.drawRoundedRect(x, top, bw, h, 3, 3)
            if self.active and i < len(self.levels):
                v = self.levels[i]
                d = 20 * math.log10(v) if v > 1e-6 else -120.0
                y = self._y(d, top, h)
                col = theme.RED if d > 0 else theme.GREEN          # 0 dB 를 넘을 때(피크)만 빨강
                p.setBrush(QColor(col))
                p.drawRoundedRect(x, y, bw, bot - y, 3, 3)
                if i < len(self.hold) and self.hold[i] > self.LO:
                    yh = self._y(self.hold[i], top, h)
                    p.setBrush(QColor(theme.TEXT2))
                    p.drawRect(x, yh, bw, 2)
            if self.clipped:
                p.setBrush(QColor(theme.RED))
                p.drawRoundedRect(x, top, bw, 4, 2, 2)
            p.setPen(QColor(theme.TEXT3))
            nm = self.names[i] if i < len(self.names) else ""
            p.drawText(x - 4, bot + 2, bw + 8, 12, int(Qt.AlignmentFlag.AlignHCenter), nm)
        p.end()
