"""
블록 설정 안의 편집기: PEQ(필터 표) · 기본 조정(프리앰프·지연·채널 섞기·밸런스) · 그래픽 EQ · 리버브(노브) · 적용 채널.

각 편집기: load(블록, 채널 목록) 로 채우고, 값을 바꾸면 블록 params 를 그 자리에서 고친 뒤 on_change(메시지) 를 부름.
'+ 필터' · '+ 항목' 처럼 블록 안에 넣는 것은 여기서 (목록의 '+ 추가'는 큰 블록만).
"""
from __future__ import annotations

import math

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QButtonGroup, QPushButton, QCheckBox, QComboBox,
                               QDoubleSpinBox, QToolButton, QMenu, QLabel, QLineEdit, QDial, QScrollArea, QFrame)

from ..core import chains, tube, vital
from .common import hint, muted_label, quick_tip
from . import night, theme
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
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.on_step = lambda n: self.setValue(self.value() + n)
        self.snap = 0                                  # 끌 때 0 에서 이만큼 안이면 0 에 멈춤
        self.mark: int | None = None                   # 호에 점으로 표시할 값
        self.glow = ""                                 # 색을 주면 '밤의 스튜디오' 모양 (night.py)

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

    # ---------- 그리기: 바깥 호(지금 값만큼 채움) + 둥근 몸통 + 바늘 ----------
    START, SWEEP = 240.0, 300.0                        # QDial 이 마우스를 읽는 각도와 같게 (왼쪽 아래 → 오른쪽 아래)

    def _angle(self, v: int) -> float:
        return self.START - self.SWEEP * (v - self.minimum()) / max(1, self.maximum() - self.minimum())

    def paintEvent(self, _e):  # noqa: N802
        if self.glow:
            night.paint_dial(self)
            return
        import math
        from PySide6.QtCore import QPointF, QRectF
        from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen
        s, on = float(min(self.width(), self.height())), self.isEnabled()
        c = QPointF(self.width() / 2, self.height() / 2)
        w = max(3.5, s * 0.06)
        big = s / 2 - w / 2 - 1
        r = big - w / 2 - max(3.0, s * 0.055)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(c.x() - big, c.y() - big, big * 2, big * 2)

        def arc(a: float, b: float, brush):
            p.setPen(QPen(brush, w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(box, round(a * 16), round((b - a) * 16))
        arc(self.START, self.START - self.SWEEP, QBrush(QColor(theme.GROOVE if on else theme.FILL)))
        zero = 0 if self.minimum() < 0 < self.maximum() else self.minimum()      # + · - 가 있는 노브는 0 에서부터 채움
        now = self._angle(self.value())
        if self.value() != zero:
            g = QLinearGradient(box.topLeft(), box.bottomLeft())
            g.setColorAt(0, QColor(theme.ACCENT_TOP if on else theme.GROOVE_OFF))
            g.setColorAt(1, QColor(theme.ACCENT if on else theme.GROOVE_OFF))
            arc(self._angle(zero), now, QBrush(g))

        def at(deg: float, dist: float) -> QPointF:
            t = math.radians(deg)
            return QPointF(c.x() + dist * math.cos(t), c.y() - dist * math.sin(t))
        if self.mark is not None:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.TEXT if on else theme.TEXT_OFF))
            p.drawEllipse(at(self._angle(self.mark), big), w * 0.55, w * 0.55)
        if on:                                         # 그림자
            p.setPen(Qt.PenStyle.NoPen)
            for k, a in ((2.6, 10), (1.6, 14), (0.8, 18)):
                p.setBrush(QColor(0, 0, 0, a))
                p.drawEllipse(QPointF(c.x(), c.y() + k), r + k * 0.5, r + k * 0.5)
        g = QLinearGradient(QPointF(c.x(), c.y() - r), QPointF(c.x(), c.y() + r))
        g.setColorAt(0, QColor(theme.KNOB_TOP if on else theme.FILL))
        g.setColorAt(1, QColor(theme.KNOB_BOTTOM if on else theme.FILL))
        hot = on and (self.underMouse() or self.hasFocus())
        p.setPen(QPen(QColor(theme.ACCENT if hot else theme.BORDER if on else theme.LINE), 1))
        p.setBrush(QBrush(g))
        p.drawEllipse(c, r, r)
        p.setPen(QPen(QColor(theme.ACCENT if on else theme.TEXT_OFF), max(2.4, s * 0.042), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(at(now, r * 0.48), at(now, r * 0.78))
        p.end()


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
        self.hint_lb = hint("작은 방의 짧은 울림을 더해요. 가운데 소리(보컬)의 음색 · 크기는 그대로예요. "
                            "크로스피드와 같이 쓰도록 맞춰 만든 울림이에요.")
        col.addWidget(self.hint_lb)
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
    """딸깍 인핸서: 노브 여덟 개, 항목마다 켜고 끄는 스위치 다섯 개 (끈 항목의 노브는 흐리게).
    'Split Bass'(btn_split)를 켜면 Soft 노브가 하나 더 나오고, Bass 노브는 Tight 만 맡음."""
    # 차례 · 이름은 원본 기기와 같게
    OWNER = {"soft": "bass_on", "bass": "bass_on", "bass_comp": "bass_on", "mid_hi": "mid_hi_on", "lc_gain": "lc_on", "lc_freq": "lc_on",
             "expander": "expander_on", "drive": "harmonics_on"}
    HEAD = {"drive", "bass", "mid_hi", "lc_freq", "expander"}      # 이름 자리에 스위치가 있는 노브
    LOG = {"mid_hi", "lc_freq"}                       # 주파수: 노브 0~TOP 을 로그로 (0.1 kHz 가 어디서든 한 칸 넘게)
    TOP = 4000
    KNOBS = (
        ("drive", "Drive", "필터로 들어가는 소리 크기예요. 원본 기기처럼 약 -20 ~ +6 dB 를 움직여요.\n"
                          "올리면: Bass · Mid-Hi Tune · LC-EQ 가 한꺼번에 진하게 걸리고, Bass Comp 도 저음을 더 세게 눌러요.\n"
                          "내리면: 다 같이 옅어져서 원음에 가까워져요. 가운데가 0 dB 예요.\n"
                          "Split Bass 를 켜면 Soft 쪽에만 걸려요."),
        ("soft", "Soft Bass", "Split Bass 를 켰을 때 앞에서 먼저 걸리는 깊은 저음이에요.\n"
                              "올리면: 저음이 깊고 풍성해져요. 50 을 넘기면 조금씩만 더 커져요.\n"
                              "Process 와 상관없이 걸리고, 세기는 Drive 를 따라가요. Bass Comp 는 여기엔 안 걸려요."),
        ("bass", "Bass", "저음의 느낌을 정해요. 세기는 Process 를 따라가요.\n"
                        "왼쪽(Soft)으로 돌리면: 저음이 깊고 풍성해져요.\n"
                        "오른쪽(Tight)으로 돌리면: 저음이 짧고 단단해져요. 조금만 돌리면 오히려 줄어요.\n"
                        "흰 점(Soft 12): 원래 저음과 비슷해요. 가운데 0 은 원본 기기처럼 킥이 얇아져요.\n"
                        "Split Bass 를 켜면: 이 노브는 Tight 만 맡아요. 올리면 저음이 단단해져요."),
        ("bass_comp", "Bass Comp", "Bass 로 키운 저음이 너무 커질 때 눌러 줘요.\n"
                                  "올리면: 큰 저음을 더 세게 눌러서 고르게 들려요. 작은 저음과 고음은 그대로예요.\n"
                                  "보통 10~30 으로 써요. 50 을 넘기면 Bass 로 키운 저음이 거의 사라져요."),
        ("mid_hi", "Mid-Hi Tune", "고음을 어디서부터 살릴지 정해요. 세기는 Process 를 따라가요.\n"
                                  "낮추면: 목소리 높이부터 고음까지 넓게 살아나서 밝고 또렷해져요.\n"
                                  "높이면: 중역이 넓게 내려가고 맨 위 고음만 살아나요.\n"
                                  "보통 2~8 kHz 로 써요. 10 kHz 를 넘기면 고음이 오히려 줄어요."),
        ("process", "Process", "Bass 와 Mid-Hi Tune 을 얼마나 세게 걸지 정해요.\n"
                              "올리면: 중역이 내려가고 고음이 살아나서 소리가 또렷해져요.\n"
                              "원본 기기처럼 20 까지는 거의 안 걸리고, 80 이면 다 걸려요.\n"
                              "많이 올리면 80 Hz 근처가 비어서 소리가 얇아질 수 있어요."),
        ("lc_freq", "LC-EQ", "고음을 키우는 EQ 예요. 이 노브는 몇 Hz 위로 키울지만 정하고, 얼마나 키울지는 Intensity 로 정해요.\n"
                            "낮추면(2~4 kHz): 목소리와 악기가 앞으로 나와서 또렷해져요. 많이 키우면 쏘는 소리가 나요.\n"
                            "높이면(8 kHz 위): 심벌처럼 아주 높은 소리만 커져서 시원하게 들려요.\n"
                            "원본 기기는 2.4~3.4 kHz 만 움직여요."),
        ("lc_gain", "Intensity", "LC-EQ 로 고음을 얼마나 키울지 정해요. 최대 약 7 dB 예요.\n"
                                "원본 기기처럼 60 까지는 조금씩, 그 위로는 빨리 커져요.\n"
                                "0 이면 LC-EQ 가 안 걸려요. Process 와는 상관없이 따로 걸려요."),
        ("expander", "Stereo Expander", "좌우로 벌어진 소리를 키워서 무대를 넓혀요.\n"
                                        "올리면: 양옆 악기가 더 바깥에서 들려요. 가운데 있는 보컬은 그대로예요."),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.on_change = lambda msg="": None
        self.on_switch = lambda key, on: None
        self.block: chains.Block | None = None
        self.knobs: dict[str, Knob] = {}
        self.switches: dict[str, QCheckBox] = {}
        self.split = False
        self.btn_split = QPushButton("Split Bass")        # 카드 머리줄에 놓임 (dsp_page)
        self.btn_split.setCheckable(True)
        self.btn_split.setToolTip("저음을 둘로 나눠서 깊은 저음(Soft)과 단단한 저음(Tight)을 같이 키워요.\n"
                                  "둘 다 올리면 저음이 아주 커질 수 있어요.")
        self.btn_split.toggled.connect(self._set_split)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.setSpacing(theme.SP2)
        for key, title, tip in self.KNOBS:
            _n, lo, hi, _d = vital.PARAMS[key]
            log = key in self.LOG
            chk = None
            if key in self.HEAD:
                sw = self.OWNER[key]
                chk = self.switches[sw] = night.LedCheck(title, theme.NIGHT_GLOW[key])
                chk.toggled.connect(lambda on, sw=sw: self.on_switch(sw, on))
            k = self.knobs[key] = Knob(title, 0 if log else lo, self.TOP if log else hi, size=68,
                                       title_w=chk,
                                       fmt=(lambda v, key=key: _hz(self.value(key, v))) if log else
                                       self._bass_text if key == "bass" else self._drive_text if key == "drive" else str if key == "soft" else None)
            k.dial.glow = theme.NIGHT_GLOW[key]
            quick_tip(k).setToolTip(tip)
            if log:                                      # 스크롤 한 칸 = 0.1 kHz
                k.dial.setSingleStep(self.TOP // 40)     # 눈금이 다른 노브만큼만 촘촘하게
                k.dial.on_step = lambda n, k=k, key=key: k.dial.setValue(self.pos(key, self.value(key, k.dial.value()) + 100 * n))
            elif key == "bass":
                k.dial.snap = 3                          # 끌 때 가운데에 잘 멈추게
                k.dial.mark = vital.BASS_FLAT
            elif key == "drive":
                k.dial.snap = 3
            elif key == "soft":
                k.hide()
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

    @staticmethod
    def _drive_text(v: int) -> str:
        return f"{vital.drive_db(v):+.1f} dB" if v else "0 dB"

    def _show_split(self, on: bool):
        """Soft 노브를 보이고, Bass 노브를 Soft↔Tight 또는 Tight 만으로."""
        self.split = on
        self.btn_split.blockSignals(True)
        self.btn_split.setChecked(on)
        self.btn_split.blockSignals(False)
        self.knobs["soft"].setVisible(on)
        d = self.knobs["bass"].dial
        d.blockSignals(True)
        d.setRange(*vital.PARAMS["tight" if on else "bass"][1:3])
        d.blockSignals(False)
        d.snap, d.mark = (0, None) if on else (3, vital.BASS_FLAT)

    def _set_split(self, on: bool):
        if self.block is not None:
            self.block.params["split"] = int(on)
            self.load(self.block, self.on)
            self.on_change(f"Split Bass {'켬' if on else '끔'}")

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

    def load(self, block: chains.Block, on: bool = True):
        """on = False: 다 꺼진 것으로 보임."""
        self.block, self.on = block, on
        p = vital.clean(block.params)
        self._show_split(bool(p["split"]))
        for key, k in self.knobs.items():
            k.set(self.pos(key, p["tight" if key == "bass" and self.split else key]))
        for sw, chk in self.switches.items():
            chk.blockSignals(True)
            chk.setChecked(on and bool(block.params.get(sw, 1)))
            chk.blockSignals(False)
        self.btn_split.setEnabled(self.switches["bass_on"].isChecked())
        for key, k in self.knobs.items():
            use = [self.OWNER[key]] if key in self.OWNER else ["bass_on", "mid_hi_on", "harmonics_on"]      # Process
            k.dial.setEnabled(any(self.switches[s].isChecked() for s in use))

    def _set(self, key: str, pos: int):
        v = self.value(key, pos)
        if key == "bass" and self.split:
            key = "tight"
        if self.block is not None and self.block.params.get(key) != v:
            self.block.params[key] = v
            self._timer.start()


PHON_MIN, PHON_MAX = 50, 90                  # 기준 음압 범위 (dB SPL)


class DeepBassEditor(QWidget):
    """딥 베이스: 세기 노브 + 어디까지 키울지 (10 · 20 · 40 Hz)."""
    HZ = ((10, "맨 밑의 울림만 커져요"), (20, "서브베이스까지 커져요"), (40, "킥 · 베이스까지 커져요"))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.on_change = lambda msg="": None
        self.block: chains.Block | None = None
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(theme.SP3)
        self.amount = Knob("세기", 0, 100, size=62)
        quick_tip(self.amount.dial).setToolTip("맨 밑의 저음을 얼마나 키울지 정해요. 100% 는 약 12 dB 예요")
        row.addWidget(self.amount, 1)
        col = QVBoxLayout()
        col.setSpacing(6)
        group, self.hz = QButtonGroup(self), {}
        for v, tip in self.HZ:
            b = self.hz[v] = QToolButton()
            b.setObjectName("chBox")
            b.setText(f"{v} Hz")
            quick_tip(b).setToolTip(tip)
            b.setCheckable(True)
            b.setFixedSize(54, 26)
            b.clicked.connect(lambda _on, v=v: self._set("hz", v))
            group.addButton(b)
            col.addWidget(b)
        col.addStretch(1)
        row.addLayout(col, 1)
        self.amount.dial.valueChanged.connect(lambda v: self._set("amount", int(v)))

    def load(self, block: chains.Block):
        self.block, p = block, block.params
        self.amount.set(int(p.get("amount", 50)))
        self.hz.get(int(p.get("hz", 20)), self.hz[20]).setChecked(True)

    def _set(self, key: str, v):
        if self.block is not None and self.block.params.get(key) != v:
            self.block.params[key] = v
            self.on_change("")


class KnobsEditor(QWidget):
    """노브만 있는 DSP. KNOBS: (값 이름, 최소, 최대, 이름, 단위, 스크롤 한 칸, 설명)."""
    KIND = ""
    KNOBS: tuple = ()
    SIZE = 62

    def __init__(self, parent=None):
        super().__init__(parent)
        self.on_change = lambda msg="": None
        self.block: chains.Block | None = None
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(theme.SP3)
        self.knobs: dict[str, Knob] = {}
        for key, lo, hi, name, unit, step, tip in self.KNOBS:
            k = self.knobs[key] = Knob(name, lo, hi, unit, size=self.SIZE, step=step)
            quick_tip(k.dial).setToolTip(tip)
            k.dial.valueChanged.connect(lambda v, key=key: self._set(key, int(v)))
            self.row.addWidget(k, 1)

    def load(self, block: chains.Block):
        self.block, base = block, chains.default_params(self.KIND)
        for key, k in self.knobs.items():
            k.set(int(block.params.get(key, base[key])))

    def _set(self, key: str, v: int):
        if self.block is not None and self.block.params.get(key) != v:
            self.block.params[key] = v
            self.on_change("")


class VirtualBassEditor(KnobsEditor):
    """가상 저음: 못 내는 저음 대신 배음."""
    KIND = "virtualbass"
    KNOBS = (("fc", 40, 200, "주파수", " Hz", 5, "이보다 낮은 저음을 살려요. 들으면서 저음이 가장 잘 느껴지는 곳에 맞추세요"),
             ("harm", 0, 100, "배음", "%", 1, "저음 느낌을 얼마나 더할지. 너무 올리면 웅웅거려요"),
             ("orig", 0, 100, "원래 저음", "%", 1, "원래 저음을 얼마나 남길지. 줄이면 작은 스피커가 덜 힘들어해요"))


class DistortionLamp(QWidget):
    """지금 소리에서 생기는 왜곡: 약 몇 % + 막대 불빛."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pct, self.live = 0.0, False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.value_lb = QLabel("")
        self.value_lb.setStyleSheet("font-weight: 700; font-size: 15px;")
        self.bar = night.LedBar()
        rows = [QHBoxLayout() for _ in range(2)]
        for row, a, b in ((rows[0], muted_label("왜곡"), self.value_lb), (rows[1], muted_label("자연스러움"), muted_label("찌그러짐"))):
            row.setContentsMargins(4, 0, 4, 0)
            row.addWidget(a)
            row.addStretch(1)
            row.addWidget(b)
        lay.addStretch(1)
        lay.addLayout(rows[0])
        lay.addWidget(self.bar)
        lay.addLayout(rows[1])
        lay.addStretch(1)
        self.setFixedWidth(self.bar.width())
        quick_tip(self).setToolTip("지금 소리 크기에서 새로 생기는 배음이 약 몇 % 인지예요. 소리가 없으면 보통 음악 크기로 어림해요.\n"
                                   "초록: 자연스러운 정도\n주황: 거칠게 느껴질 수 있어요\n빨강: 찌그러져 들려요")

    def steps(self) -> int:
        """켤 칸 수: 초록 끝 = LAMPS[0] %, 주황 끝 = LAMPS[1] %, 빨강 끝 = 그 두 배."""
        lo, hi = tube.LAMPS
        a, b, c = self.bar.COLORS
        p = self.pct
        n = p / lo * a if p < lo else a + (p - lo) / (hi - lo) * b if p < hi else a + b + (p - hi) / hi * c
        return min(a + b + c, math.floor(n) + 1 if p else 0)

    def show_pct(self, pct: float, live: bool):
        self.pct, self.live = pct, live
        text = "0%" if not pct else "0.1% 미만" if pct < 0.1 else f"약 {pct:.1f}%" if pct < 10 else f"약 {pct:.0f}%"
        if self.value_lb.text() != text:
            self.value_lb.setText(text)
        self.bar.set_steps(self.steps())


class TubeEditor(KnobsEditor):
    """딸깍 진공관: [따뜻함] [진공관] [왜곡] [또렷함]. 진공관은 소리와 왜곡이 클수록 밝음."""
    KIND = "tube"
    SIZE = 86
    KNOBS = (("warm", 0, 100, "따뜻함", "%", 1, "배음을 더해요 (주로 2차). 큰 소리는 부드럽게 눌려요.\n30 안팎이 자연스럽고, 많이 올리면 거칠어지고 맨 위 고음이 살짝 어두워져요"),
             ("clear", 0, 100, "또렷함", "%", 1, "음색(FR)만 바꿔요. 6 kHz 둘레를 넓게 올려서 윤곽이 또렷해져요.\n이것만 켜면 배음은 안 생겨요. 많이 올리면 쏘는 소리가 나요"))
    IDLE = 0.14                        # 켜져 있지만 소리가 없을 때의 밝기
    HOLD_S = 0.4                       # 순간순간 바뀌면 못 읽어서 천천히 따라감

    def __init__(self, parent=None):
        super().__init__(parent)
        for key, k in self.knobs.items():
            k.dial.glow = theme.NIGHT_GLOW[key]
            self.row.setAlignment(k, Qt.AlignmentFlag.AlignVCenter)      # 창이 높아도 숫자와 이름이 안 벌어지게
        self.window_w, self.lamp = night.TubeWindow(), DistortionLamp()
        self.row.insertWidget(1, self.window_w, 3)
        self.row.insertWidget(2, self.lamp)
        self._loud = 0.0                              # 불빛용: 소리 크기 0 ~ 1 (빨리 따라감)
        self.db: float | None = None                  # 지금 소리의 평균 크기 (모르면 None)
        self._shown = 0.0

    def load(self, block: chains.Block):
        super().load(block)
        self.show_lamp()

    def _set(self, key: str, v: int):
        super()._set(key, v)
        self.show_lamp()

    def set_peak(self, peak: float | None, now: float):
        """미터가 준 출력 피크 (선형)."""
        if peak is None or peak < 1e-3:
            self._loud = 0.0
            self._glow()
            if self.db is not None and now - self._shown > 1.5:
                self.db = None
                self.show_lamp()
            return
        db = 20 * math.log10(peak) - tube.CREST_DB
        self.db = db if self.db is None else self.db + (db - self.db) * (0.25 if db > self.db else 0.03)
        loud = min(1.0, max(0.0, (db + 52) / 40))
        self._loud += (loud - self._loud) * (0.5 if loud > self._loud else 0.15)
        self._glow()
        if now - self._shown > self.HOLD_S:
            self._shown = now
            self.show_lamp()

    def _on(self) -> bool:
        return self.block is not None and self.block.enabled and self.isEnabled()

    def _glow(self):
        if not self._on():
            self.window_w.set_glow(0.0)
        elif not self._loud:
            self.window_w.set_glow(self.IDLE)
        else:
            self.window_w.set_glow(self.IDLE + 0.36 * self._loud + 0.5 * min(1.0, self.lamp.pct / tube.LAMPS[1]))

    def show_lamp(self):
        p = self.block.params if self.block is not None else {}
        self.lamp.show_pct(tube.distortion(p, tube.USUAL_DB if self.db is None else self.db) if self._on() else 0.0, self.db is not None)
        self._glow()


class DeEsserEditor(QWidget):
    """디에서: 세기 · 주파수."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.on_change = lambda msg="": None
        self.block: chains.Block | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.amount = Knob("세기", 0, 100, size=64)
        quick_tip(self.amount.dial).setToolTip("올릴수록 작은 'ㅅ' 소리까지, 더 많이 줄여요. 너무 올리면 발음이 뭉개지고 심벌이 어두워져요")
        self.freq = Knob("주파수", 40, 100, fmt=lambda v: _hz(v * 100), size=64)
        quick_tip(self.freq.dial).setToolTip("쏘는 소리가 있는 곳. 남자 목소리는 5~6 kHz, 여자 목소리는 7~8 kHz 쯤이에요")
        row.addWidget(self.amount)
        row.addWidget(self.freq)
        lay.addLayout(row)
        self.amount.dial.valueChanged.connect(lambda v: self._set("amount", int(v)))
        self.freq.dial.valueChanged.connect(lambda v: self._set("freq", int(v) * 100))

    def load(self, block: chains.Block):
        self.block, p = block, block.params
        self.amount.set(int(p.get("amount", 50)))
        self.freq.set(round(int(p.get("freq", 7000)) / 100))

    def _set(self, key: str, v):
        if self.block is not None and self.block.params.get(key) != v:
            self.block.params[key] = v
            self.on_change("")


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
        self.knob = Knob("세기", 0, 100, size=72)
        lay.addWidget(self.knob, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        self.on_calibrate = lambda block: None      # 창이 넣어 줌: 소음계로 맞추기
        self.ref = _spin(-60, 30, 1, 1, " dB", 90)
        self.ref.setToolTip("이 볼륨에서는 보정이 없고, 이보다 낮출수록 저음과 초고음을 더 살려요")
        self.btn_now = QPushButton("지금 볼륨으로")
        self.btn_now.setToolTip("평소 '크게 듣는' 볼륨으로 맞춘 뒤 누르세요")
        self.phon = _spin(PHON_MIN, PHON_MAX, 0, 1, " dB", 90)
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
        from PySide6.QtGui import QPainter, QColor, QFont, QLinearGradient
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
            p.drawRoundedRect(x, top, bw, h, 5, 5)
            if self.active and i < len(self.levels):
                v = self.levels[i]
                d = 20 * math.log10(v) if v > 1e-6 else -120.0
                y = self._y(d, top, h)
                col = QColor(theme.RED if d > 0 else theme.GREEN)          # 0 dB 를 넘을 때(피크)만 빨강
                g = QLinearGradient(0, top, 0, bot)
                g.setColorAt(0, col.lighter(135))
                g.setColorAt(1, col)
                p.setBrush(g)
                p.drawRoundedRect(x, y, bw, bot - y, min(5, (bot - y) / 2), min(5, (bot - y) / 2))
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
