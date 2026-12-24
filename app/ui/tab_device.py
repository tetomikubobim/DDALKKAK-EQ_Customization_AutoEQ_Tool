"""
1단계: EQ 화면 (Squiglink 이퀄라이저 배치를 따름)

왼쪽: 기기 · 업로드 · 파라메트릭 EQ 표 · AutoEQ 설정 · EQ 미리 듣기
오른쪽: 그래프 · 뉴트럴/선호도 타겟 버튼 · 선호도 조정(틸트·저음·고음·이어 게인)
"""
from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QEvent
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QComboBox, QPushButton, QLabel,
                               QFileDialog, QSpinBox, QDoubleSpinBox, QMessageBox, QApplication, QCheckBox,
                               QScrollArea, QButtonGroup, QSplitter)

from ..core import paths
from ..core.export import equalizer_apo_text
from ..core.filters import preamp_for
from ..core.fr import GRID, align_to, load_on_grid, read_fr_file
from ..core.profile import safe_filename
from ..core.targets import RIGS, KINDS, KIND_LABELS, TILT_RANGE, measurement_target_text, is_measurement_target
from ..core.fitting import AUTOEQ_SAFE_HI
from .common import FRPlot, Y_SPANS, heading, hint, y_span, Card, button_row, muted_label, hline, status_label, confirm_refit
from . import theme
from .theme import role

import numpy as np


def _hz_text(f: float) -> str:
    return f"{f / 1000:.2f}k Hz".replace(".00k", "k") if f >= 1000 else f"{f:.0f} Hz"

MEAS_COLORS = ("#1f6fd1", "#e0533d", "#2a9d55", "#8e44ad")


def channel_label(name: str, i: int) -> str:
    """파일 이름에서 L/R 짐작 (못 하면 1번·2번)."""
    import re
    stem = Path(name).stem
    if re.search(r"(^|[^A-Za-z])(L|Left|left|LEFT)([^A-Za-z]|$)", stem):
        return f"L ({Path(name).name})"
    if re.search(r"(^|[^A-Za-z])(R|Right|right|RIGHT)([^A-Za-z]|$)", stem):
        return f"R ({Path(name).name})"
    return f"{i + 1}번 ({Path(name).name})"


def ask_meas_pick_dialog(parent, names: list[str], chans, target, mismatch: float | None) -> int | None:
    """
    좌우 측정을 그래프로 보여주고 '평균 / L 만 / R 만' 고르기. 반환: -1 = 평균, i = i 번째, None = 닫음(평균).
    """
    from PySide6.QtWidgets import QDialog
    import numpy as np
    from ..core.fr import average_channels
    dlg = QDialog(parent)
    dlg.setWindowTitle("보정에 쓸 측정 고르기")
    dlg.resize(820, 560)
    lay = QVBoxLayout(dlg)
    lay.addWidget(heading("좌우 측정이 어떻게 다른지 보고, 보정에 쓸 측정을 골라 주세요"))
    avg = average_channels(chans)
    ref = target if target is not None else avg
    plot = FRPlot(y_range=(-20, 20))
    for i, (nm, c) in enumerate(zip(names, chans)):
        plot.set_curve(f"ch{i}", align_to(np.asarray(c), ref), MEAS_COLORS[i % len(MEAS_COLORS)], 1.6,
                       name=channel_label(nm, i))
    plot.set_curve("avg", align_to(avg, ref), theme.INK, 1.4, dash=True, name="평균")
    if target is not None:
        plot.set_curve("target", target, theme.GRAY_CURVE, 1.2, dash=True, name="타겟")
    lay.addWidget(plot, 1)
    if mismatch is not None and mismatch > 1.5:
        txt = (f"⚠ 좌우 모양 차이가 커요 (100Hz~8kHz RMS {mismatch:.1f} dB). 한쪽이 잘못 측정됐을 수 있어요. "
               "저음이 빠졌거나(씰 불량) 고음이 혼자 튀는 쪽을 의심하고, 믿을 만한(보다 매끄러운) 쪽 하나를 고르세요.")
    else:
        txt = (f"좌우 모양 차이 RMS {mismatch:.1f} dB — 비슷해서 평균을 추천해요." if mismatch is not None else "")
    lay.addWidget(hint(txt + " 실제 좌우 차이(청력·착용)는 개인화 탭의 '좌우 밸런스'로 따로 맞춰요."))
    row = QHBoxLayout()
    choice = {"v": None}
    opts = [("평균 (추천)" if (mismatch or 0) <= 1.5 else "평균", -1)] + \
        [(f"{channel_label(nm, i)} 만", i) for i, nm in enumerate(names)]
    for text, v in opts:
        b = QPushButton(text)
        b.setMinimumHeight(36)
        b.clicked.connect(lambda _=False, v=v: (choice.__setitem__("v", v), dlg.accept()))
        row.addWidget(b)
    lay.addLayout(row)
    dlg.exec()
    return choice["v"]

def default_target(state, kind: str | None, rig: str | None = None):
    """측정을 불러왔을 때 처음 고를 타겟: 이어폰 = Harman 2025 MoA 평균, 헤드폰 · 모름 = DF. 5128 이 아닌 장비는 앱 기본."""
    rig = rig or state.rig
    specs = state.targets.get((rig, kind or state.kind), [])
    df = next((s for s in specs if s.is_df and not s.is_moa), None)
    if rig == "5128" and kind != "IEM":
        want = df
    elif rig == "5128":
        want = next((s for s in specs if s.is_moa), None)
    else:
        want = next((s for s in specs if not s.is_df), None)
    return want or df or (specs[0] if specs else None)


def ask_target_dialog(parent, state, kind: str | None, spec):
    """측정을 불러온 다음: 기기 종류와 타겟 고르기 (그래프로 미리 봄). 반환 (종류 | None = 모름, 타겟) 또는 None (닫음 = 추천대로)."""
    from PySide6.QtWidgets import QDialog
    from ..core.targets import personal_target
    dlg = QDialog(parent)
    dlg.setWindowTitle("타겟 고르기")
    dlg.resize(820, 560)
    lay = QVBoxLayout(dlg)
    lay.addWidget(heading("어떤 소리에 맞출까요?"))
    why = hint("")
    lay.addWidget(why)
    kind_cb, target_cb, rig_cb = QComboBox(), QComboBox(), QComboBox()
    rig_cb.addItems(RIGS)
    rig_cb.setToolTip("측정을 잰 장비. 장비가 적힌 측정은 자동으로 맞춰져요. 타겟은 장비마다 달라요.")
    for text, k in (("이어폰", "IEM"), ("헤드폰", "HP"), ("모름", None)):
        kind_cb.addItem(text, k)
    target_cb.setMinimumWidth(320)
    lay.addLayout(button_row(muted_label("기기 종류"), kind_cb, theme.SP3, muted_label("타겟"), target_cb,
                             theme.SP3, muted_label("측정 장비"), rig_cb))
    plot = FRPlot(y_range=(-20, 20))
    lay.addWidget(plot, 1)
    ok = QPushButton("적용")
    role(ok, "primary")
    ok.setDefault(True)
    ok.clicked.connect(dlg.accept)
    lay.addLayout(button_row(None, ok))
    shown: list = []

    def draw(*_):
        i = target_cb.currentIndex()
        if not 0 <= i < len(shown):
            return
        s = shown[i]
        t = personal_target(s.curve(), s.default_pref(), s.default_tilt)
        plot.set_curve("target", t, theme.ACCENT, 1.8, dash=True, name=s.name)
        if state.measurement is not None:
            plot.set_curve("meas", align_to(np.asarray(state.measurement), t), theme.INK, 1.4, name="불러온 측정")

    def fill(select=None):
        k, rig = kind_cb.currentData(), rig_cb.currentText()
        why.setText(("이어폰은 Harman 2025 MoA 평균, 헤드폰은 5128 DF 가 기본이에요. " if rig == "5128" else
                     f"{rig} 장비로 잰 측정은 Harman 타겟이 기본이에요 (이어폰 IE 2019, 헤드폰 OE 2018). ")
                    + "잘 모르겠으면 그대로 '적용'을 누르세요. 나중에 '자세히'에서 바꿀 수 있어요.")
        shown[:] = state.targets.get((rig, k or state.kind), [])
        base = default_target(state, k, rig)
        sel = select if any(s is select for s in shown) else base
        target_cb.blockSignals(True)
        target_cb.clear()
        for s in shown:
            target_cb.addItem(s.name + ("  (기본)" if s is base else ""))
        target_cb.setCurrentIndex(next((i for i, s in enumerate(shown) if s is sel), -1))
        target_cb.blockSignals(False)
        draw()

    kind_cb.setCurrentIndex({"IEM": 0, "HP": 1}.get(kind, 2))
    rig_cb.setCurrentText(state.rig)
    fill(spec)
    kind_cb.currentIndexChanged.connect(lambda _i: fill())
    rig_cb.currentIndexChanged.connect(lambda _i: fill())
    target_cb.currentIndexChanged.connect(draw)
    if not dlg.exec():
        return None
    i = target_cb.currentIndex()
    return (kind_cb.currentData(), shown[i]) if 0 <= i < len(shown) else None


def ask_ear_off_dialog(parent, name: str, from_meas: bool, current_off: bool | None) -> tuple[bool, bool] | None:
    """
    내 타겟을 고를 때: 이 타겟에 개인화를 쓸지. 반환 (개인화 뺌, 다음에도 물어봄) 또는 None (닫음 = 그대로).
    from_meas: '타겟 불러오기'로 다른 기기의 측정에서 만든 타겟 (이때는 빼기를 추천).
    """
    from PySide6.QtWidgets import QDialog
    dlg = QDialog(parent)
    dlg.setWindowTitle("이 타겟에 개인화를 쓸까요?")
    lay = QVBoxLayout(dlg)
    lay.addWidget(heading(f"'{name}' — 개인화를 쓸까요?"))
    first = ("이 타겟은 다른 기기의 측정에서 만들었어요. " if from_meas else
             "이 타겟이 다른 이어폰·헤드폰의 측정이라면 개인화는 빼는 게 좋아요. ")
    lay.addWidget(hint(
        first + "개인화는 '측정 더미(평균 귀)와 내 귀의 차이'를 메우는 보정이에요. 다른 기기를 따라 할 때는 "
        "그 기기도 내 귀에 끼면 같은 차이를 겪어서, 개인화를 얹으면 내 귀 보정이 두 번 들어가 오히려 달라져요.\n"
        "DF 를 바탕으로 만든 선호 타겟(리뷰어 타겟 등)이라면 그대로 써도 돼요. "
        "좌우 밸런스는 어느 쪽이든 그대로 들어가요. 개인화 값은 지우지 않아서 나중에 다시 켤 수 있어요."))
    again = QCheckBox("이 타겟은 다음에 고를 때 다시 묻지 않기")
    lay.addWidget(again)
    row = QHBoxLayout()
    choice = {"v": None}
    rec_off = from_meas if current_off is None else current_off
    opts = [("개인화 빼기" + (" (추천)" if rec_off else ""), True),
            ("개인화 그대로 쓰기" + ("" if rec_off else " (추천)"), False)]
    if not rec_off:
        opts.reverse()
    for text, v in opts:
        b = QPushButton(text)
        b.setMinimumHeight(36)
        b.clicked.connect(lambda _=False, v=v: (choice.__setitem__("v", v), dlg.accept()))
        row.addWidget(b)
    lay.addLayout(row)
    dlg.exec()
    return None if choice["v"] is None else (choice["v"], not again.isChecked())


FILTER_TYPES = ("PK", "LSC", "HSC")
NO_MEAS_TEXT = "측정치 없음 · Squiglink txt (L/R 같이 선택하면 평균)"


SPIN_MIN_W = 72          # '20000' + 화살표가 들어가는 최소 폭


def _dspin(lo, hi, step, dec, value=0.0, width=None) -> QDoubleSpinBox:
    sb = QDoubleSpinBox()
    sb.setRange(lo, hi)
    sb.setSingleStep(step)
    sb.setDecimals(dec)
    sb.setValue(value)
    sb.setKeyboardTracking(False)     # 입력 중이 아니라 Enter/포커스 이동 때 반영
    if width:
        sb.setFixedWidth(width)
    else:
        # 기본 최소 폭(범위 글자 + 화살표 + 테마 여백 ≈ 115px)이 커서 왼쪽 칸이 좁으면 옆이 잘렸음 → 줄어들 수 있게
        sb.setMinimumWidth(SPIN_MIN_W)
    return sb


class PeqRow(QWidget):
    """파라메트릭 EQ 한 줄: [사용] [타입] [주파수] [게인] [Q]. 줄을 누르면(어느 칸이든) 선택 → '− 빼기'가 그 줄을 뺌."""

    def __init__(self, index: int, on_change, on_select=None, parent=None):
        super().__init__(parent)
        self.index = index
        self.on_change = on_change
        self.on_select = on_select
        self.setObjectName("peqRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 2)
        self.chk = QCheckBox()
        self.chk.setChecked(True)
        self.type_cb = QComboBox()
        self.type_cb.addItems(FILTER_TYPES)
        role(self.type_cb, "compact")
        self.type_cb.setFixedWidth(84)          # 화살표 자리(26px) 빼고 'LSC'가 잘리지 않게
        self.fc = _dspin(20, 20000, 10, 0, 1000)
        self.gain = _dspin(-30, 30, 0.1, 1, 0)
        self.q = _dspin(0.1, 20, 0.05, 2, 1.0)
        for w in (self.chk, self.type_cb, self.fc, self.gain, self.q):
            lay.addWidget(w)
            w.installEventFilter(self)
        for sb in (self.fc, self.gain, self.q):
            try:
                sb.lineEdit().installEventFilter(self)      # 숫자 칸 안쪽(글자 부분)을 눌러도 선택
            except Exception:  # noqa: BLE001 — 테스트용 가짜 Qt
                pass
        self.chk.toggled.connect(lambda b: self.on_change(self.index, enabled=b))
        self.type_cb.currentTextChanged.connect(lambda t: self.on_change(self.index, kind=t))
        self.fc.valueChanged.connect(lambda v: self.on_change(self.index, fc=v))
        self.gain.valueChanged.connect(lambda v: self.on_change(self.index, gain=v))
        self.q.valueChanged.connect(lambda v: self.on_change(self.index, q=v))

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Type.FocusIn, QEvent.Type.MouseButtonPress):
            self.select()
        return False

    def mousePressEvent(self, ev):
        self.select()
        super().mousePressEvent(ev)

    def select(self):
        if self.on_select:
            self.on_select(self.index)

    def set_selected(self, on: bool):
        if self.property("selected") == on:
            return
        self.setProperty("selected", on)
        try:
            self.style().unpolish(self)
            self.style().polish(self)
        except Exception:  # noqa: BLE001
            pass

    def set_filter(self, f):
        for w in (self.chk, self.type_cb, self.fc, self.gain, self.q):
            w.blockSignals(True)
        self.chk.setChecked(f.enabled)
        self.type_cb.setCurrentText(f.kind)
        self.fc.setValue(f.fc)
        self.gain.setValue(f.gain)
        self.q.setValue(f.q)
        for w in (self.chk, self.type_cb, self.fc, self.gain, self.q):
            w.blockSignals(False)
        self.setToolTip(f.label)


class AdjustBox(QWidget):
    """선호도 조정 한 칸: [이름 값] [-] [+]"""

    def __init__(self, title: str, lo, hi, step, dec, on_change, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(QLabel(title))
        self.sb = _dspin(lo, hi, step, dec, 0.0)
        self.sb.setMinimumWidth(96)          # '-1.0' + 화살표가 잘리지 않게
        self.minus = QPushButton("−")
        self.plus = QPushButton("+")
        for b in (self.minus, self.plus):
            b.setFixedWidth(30)
            role(b, "small")
        lay.addWidget(self.sb)
        lay.addWidget(self.minus)
        lay.addWidget(self.plus)
        self.sb.valueChanged.connect(on_change)
        self.minus.clicked.connect(lambda: self.sb.setValue(self.sb.value() - step))
        self.plus.clicked.connect(lambda: self.sb.setValue(self.sb.value() + step))

    def set(self, value: float, lo=None, hi=None, enabled=True):
        self.sb.blockSignals(True)
        if lo is not None:
            self.sb.setRange(lo, hi)
        self.sb.setValue(value)
        self.sb.blockSignals(False)
        for w in (self.sb, self.minus, self.plus):
            w.setEnabled(enabled)


class DeviceTab(QWidget):
    def __init__(self, state, playback=None, parent=None, personal: bool = True):
        """personal: 개인화 창의 기기 보정 단계. False = 메인 창 Auto EQ (개인화가 없어서 '개인화 빼기'를 안 물음)."""
        super().__init__(parent)
        self.state = state
        self.pb = playback
        self.personal = personal
        self._updating = False
        self.rows: list[PeqRow] = []
        self._refit_timer = QTimer(self)
        self._refit_timer.setSingleShot(True)
        self._refit_timer.setInterval(400)
        self._refit_timer.timeout.connect(self._auto_refit)
        self.ask_meas_pick = ask_meas_pick_dialog      # 테스트에서 바꿔 끼울 수 있게
        self.ask_ear_off = ask_ear_off_dialog
        self.ask_target = ask_target_dialog
        self._dragging = False                          # 그래프 점을 끄는 중
        from .squig_dialog import pick_squig_measurement
        self._rig_before: str | None = None             # 측정에 맞춰 장비를 자동으로 바꾸기 전의 장비
        self.open_squig = pick_squig_measurement        # 테스트에서 바꿔 끼울 수 있게

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        # ================= 왼쪽: 측정치 · AutoEQ · 파라메트릭 EQ 카드 =================
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, theme.SP2, 0)
        ll.setSpacing(theme.SP3)

        # ---- 카드: 측정치 ----
        c_meas = Card("측정치", help_text="Squiglink · oratory1990 측정에서 기기를 검색해 측정(L/R)을 바로 불러오거나, PC 의 측정 파일(txt/csv)·"
                                       "그래프 캡처(png/jpg)를 넣어요. 타겟 파일도 여기서 올려요.")
        dev = QGridLayout()
        dev.setHorizontalSpacing(theme.SP2)
        dev.addWidget(muted_label("기기 종류"), 0, 0)
        self.kind_cb = QComboBox()
        for k in KINDS:
            self.kind_cb.addItem(KIND_LABELS[k], k)
        dev.addWidget(self.kind_cb, 0, 1)
        dev.addWidget(muted_label("측정 장비"), 0, 2)
        self.rig_cb = QComboBox()
        self.rig_cb.addItems(RIGS)
        dev.addWidget(self.rig_cb, 0, 3)
        dev.setColumnStretch(1, 1)
        dev.setColumnStretch(3, 1)
        c_meas.body.addLayout(dev)
        self.btn_fr = QPushButton("측정 불러오기")
        role(self.btn_fr, "primary")
        self.btn_fr.setToolTip("Squiglink · oratory1990 측정에서 기기를 검색해 측정(L/R)을 바로 불러오거나, PC 의 측정 파일(txt/csv)이나 "
                               "그래프 캡처(png/jpg)를 골라요. "
                               "지금 장비·종류와 같은 측정인지는 직접 확인해 주세요 (다르면 주황색).")
        self.btn_target_up = QPushButton("타겟 불러오기")
        self.btn_target_up.setToolTip("PC 의 타겟 txt 를 넣거나, Squiglink 에서 다른 기기의 측정을 찾아 타겟으로 삼아요.")
        c_meas.body.addLayout(button_row(self.btn_fr, self.btn_target_up))
        self.files_lb = hint(NO_MEAS_TEXT)
        self.btn_meas_clear = QPushButton("측정 지우기")
        role(self.btn_meas_clear, "ghost")
        self.btn_meas_clear.setToolTip("불러온 측정과 그걸로 만든 보정 필터를 지워요 (타겟은 그대로).")
        fr = QHBoxLayout()
        fr.addWidget(self.files_lb, 1)
        fr.addWidget(self.btn_meas_clear)
        c_meas.body.addLayout(fr)
        mp = QHBoxLayout()
        mp.addWidget(muted_label("보정에 쓸 측정"))
        self.meas_cb = QComboBox()
        self.meas_cb.setToolTip("좌우 측정이 크게 틀어졌으면 믿을 만한(보다 매끄러운) 쪽 하나만 쓰세요. 좌우 차이는 개인화 탭의 '좌우 밸런스'로 맞춰요.")
        mp.addWidget(self.meas_cb, 1)
        c_meas.body.addLayout(mp)
        self.meas_lb = hint("", autohide=True)
        c_meas.body.addWidget(self.meas_lb)
        ll.addWidget(c_meas)

        # ---- 카드: AutoEQ ----
        c_fit = Card("AutoEQ", help_text="Q가 너무 크면 필터가 좁고 날카로워져서 귀에서는 오히려 이상하게 들리기 쉬워요. "
                                        "Q 범위 상한은 5kHz 아래에 적용되고, 5~8kHz는 점점 줄어서 8kHz 위는 2 이하, "
                                        "셸프는 1 이하로 잡아요.")
        ag = QGridLayout()
        ag.setHorizontalSpacing(theme.SP2)
        ag.setVerticalSpacing(theme.SP2)
        s = state.autoeq
        self.f_lo = _dspin(20, 19000, 10, 0, s.f_lo)
        self.f_hi = _dspin(100, 20000, 100, 0, s.f_hi)
        self.g_lo = _dspin(-30, -0.5, 0.5, 1, s.g_lo)
        self.g_hi = _dspin(0.5, 30, 0.5, 1, s.g_hi)
        self.q_lo = _dspin(0.1, 10, 0.1, 2, s.q_lo)
        self.q_hi = _dspin(0.2, 20, 0.1, 2, s.q_hi)
        self.n_sb = QSpinBox()
        self.n_sb.setMinimumWidth(SPIN_MIN_W)
        self.n_sb.setRange(3, 30)
        self.n_sb.setValue(s.n_filters)
        for r, (name, a, b) in enumerate((("주파수 범위 (Hz)", self.f_lo, self.f_hi),
                                          ("게인 범위 (dB)", self.g_lo, self.g_hi),
                                          ("Q 범위", self.q_lo, self.q_hi))):
            lb = muted_label(name)
            if r == 1:
                tip = ("기기 보정 + 취향 + 개인화를 '합친' EQ 가 이 범위를 넘지 않게 기기 보정 몫을 줄여요. "
                       "40Hz 아래(극저역)는 따로 +6dB 까지만 올려요 — 작은 드라이버·오픈형은 그 대역을 물리적으로 못 내서 "
                       "더 올려도 왜곡과 음량 손해만 커져요.")
                for w_ in (lb, a, b):
                    w_.setToolTip(tip)
            ag.addWidget(lb, r, 0)
            ag.addWidget(a, r, 1)
            ag.addWidget(b, r, 2)
        ag.addWidget(muted_label("필터 수"), 3, 0)
        ag.addWidget(self.n_sb, 3, 1)
        ag.setColumnStretch(1, 1)
        ag.setColumnStretch(2, 1)
        c_fit.body.addLayout(ag)
        self.btn_fit = QPushButton("AutoEQ 실행")
        role(self.btn_fit, "primary")
        self.btn_defaults = QPushButton("기본값")
        role(self.btn_defaults, "ghost")
        c_fit.body.addLayout(button_row(self.btn_fit, self.btn_defaults))
        self.fit_lb = hint("", autohide=True)
        c_fit.body.addWidget(self.fit_lb)
        self.range_warn_lb = status_label(theme.ORANGE)     # AutoEQ 범위가 8kHz 위로 → 개인화 고역과 겹침
        c_fit.body.addWidget(self.range_warn_lb)
        self.points_dirty_lb = status_label(theme.RED)      # 점 편집이 아직 AutoEQ 에 반영 안 됐을 때
        c_fit.body.addWidget(self.points_dirty_lb)
        ll.addWidget(c_fit)

        # ---- 카드: 파라메트릭 EQ ----
        c_peq = Card("파라메트릭 EQ", help_text="AutoEQ 가 만든 기기 보정 필터예요. 값을 직접 고칠 수 있고, "
                                              "'EQ 저장'은 기기 보정만 EqualizerAPO txt 로 저장해요 (전체는 내보내기 탭).")
        self.preamp_lb = QLabel("Pre-amp: 0.0 dB")
        self.preamp_lb.setStyleSheet(f"font-weight: 600; color: {theme.TEXT2};")
        c_peq.add_header_widget(self.preamp_lb)
        self.total_warn_lb = status_label(theme.ORANGE)     # 합계 부스트가 게인 상한을 넘었을 때
        c_peq.body.addWidget(self.total_warn_lb)
        hdr = QHBoxLayout()
        for t, wdt in (("사용", 30), ("타입", 84), ("주파수", 0), ("게인", 0), ("Q", 0)):
            lb = muted_label(t)
            if wdt:
                lb.setFixedWidth(wdt)
            hdr.addWidget(lb, 0 if wdt else 1)
        c_peq.body.addLayout(hdr)
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(4)
        c_peq.body.addLayout(self.rows_box)
        self.btn_add = QPushButton("+ 추가")
        self.btn_remove = QPushButton("− 빼기")
        self.btn_remove.setToolTip("고른 필터를 빼요. 필터 줄(어느 칸이든)을 눌러 먼저 고르세요.")
        self._sel: int | None = None             # 고른 필터 줄 (없으면 '빼기' 꺼짐)
        self.btn_sort = QPushButton("정렬")
        self.btn_toggle = QPushButton("비활성화")
        self.btn_save_eq = QPushButton("EQ 저장")
        for b in (self.btn_add, self.btn_remove, self.btn_sort, self.btn_toggle):
            role(b, "ghost")
        c_peq.body.addLayout(button_row(self.btn_add, self.btn_remove, self.btn_sort, self.btn_toggle, None,
                                        self.btn_save_eq, spacing=theme.SP1))
        ll.addWidget(c_peq)
        ll.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(left)
        # 가로로는 스크롤 대신 칸이 내용보다 좁아지지 않게 (예전: 옆이 잘린 채로 보였음)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._left, self._scroll = left, scroll
        self._fit_left_width()
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setObjectName("deviceSplit")      # theme.py 에서 잡기 쉬운 손잡이 스타일
        split.setChildrenCollapsible(False)
        split.setHandleWidth(10)
        split.addWidget(scroll)
        root.addWidget(split)

        # ================= 오른쪽: 그래프 카드 · 타겟 카드 =================
        right_w = QWidget()
        right = QVBoxLayout(right_w)
        right.setContentsMargins(theme.SP1, 0, 0, 0)
        right.setSpacing(theme.SP3)
        c_plot = Card(margins=(theme.SP2, theme.SP2, theme.SP3, theme.SP2))
        self.plot = FRPlot()
        # 시작 화면과 같은 그림을 흑백 원형으로 (배경 투명). 선이 많은 그림이라 연하게
        self.plot.set_watermark(paths.assets_dir() / "ui" / "watermark.png", opacity=0.5, scale=0.3)
        self.plot.set_point_editor(self)
        c_plot.body.addWidget(self.plot, 1)
        prow = QHBoxLayout()
        prow.setContentsMargins(theme.SP2, 0, 0, 0)
        self.points_lb = hint("")
        prow.addWidget(self.points_lb, 1)
        self.btn_reset_points = QPushButton("점 편집 리셋")
        role(self.btn_reset_points, "ghost")
        self.btn_reset_points.setToolTip("그래프에 찍은 점을 모두 지워요. 이미 AutoEQ 에 적용했던 점이면 AutoEQ 를 다시 눌러야 원래 타겟으로 돌아가요.")
        prow.addWidget(self.btn_reset_points)
        self.chk_range = QCheckBox("취향 범위")
        self.chk_range.setChecked(True)
        self.chk_range.setToolTip("Harman 2025 연구(이어폰, 36명)에서 청취자들이 고른 범위: 5128 DF 대비 저음 +2~+9 / "
                                  "고음 -5~+2 dB 를 회색 띠로 그려요. 내 타겟이 연구 범위 어디쯤인지 보는 참고용이고, "
                                  "막거나 판정하지는 않아요. 헤드폰은 연구 근거가 없어 참고만 하세요.")
        self.chk_range.toggled.connect(lambda _on: self.refresh("range"))
        prow.addWidget(self.chk_range)
        prow.addSpacing(theme.SP2)
        self.span_cb = QComboBox()
        for sp, note in zip(Y_SPANS, ("자세히", "기본값", "넓게")):
            self.span_cb.addItem(f"세로 {sp} dB ({note})", sp)
        self.span_cb.setCurrentIndex(Y_SPANS.index(y_span()))
        self.span_cb.setToolTip("모든 그래프의 세로(dB) 범위. 넓을수록 Squiglink 처럼 덜 과장돼 보이고, "
                                "좁을수록 작은 굴곡이 잘 보여요. 마우스 휠로 잠깐 확대할 수도 있어요.")
        prow.addWidget(self.span_cb)
        c_plot.body.addLayout(prow)
        right.addWidget(c_plot, 1)

        # ---- 카드: 타겟 (뉴트럴 · 선호도 · 내 타겟 · 선호도 조정) ----
        c_tgt = Card("타겟", help_text="뉴트럴 = 5128 DF(평균 귀 기준). 선호도 = Harman 2025 연구의 평균(MoA)과 "
                                     "청취자 그룹 C1~C4. 내 타겟 = '타겟 불러오기'로 넣은 것.")
        self.mode_lb = c_tgt.subtitle_lb                 # 지금 타겟 한 줄 요약 (제목 아래)
        # 타겟 버튼: 뉴트럴 한 줄 + 선호도는 3칸씩 여러 줄 (한 줄에 다 넣으면 창이 화면보다 넓어짐)
        # 업로드한 타겟은 '내 타겟' 드롭다운 하나에 (몇 개든 한 줄)
        tg = QGridLayout()
        tg.setHorizontalSpacing(theme.SP3)
        tg.setVerticalSpacing(theme.SP2)
        tg.addWidget(muted_label("뉴트럴"), 0, 0)
        nrow = QHBoxLayout()
        self.neutral_box = QHBoxLayout()
        self.neutral_box.setSpacing(6)
        nrow.addLayout(self.neutral_box)
        nrow.addStretch(1)
        tg.addLayout(nrow, 0, 1)
        tg.addWidget(muted_label("선호도"), 1, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.pref_box = QGridLayout()
        self.pref_box.setHorizontalSpacing(6)
        self.pref_box.setVerticalSpacing(6)
        tg.addLayout(self.pref_box, 1, 1)
        tg.addWidget(muted_label("내 타겟"), 2, 0)
        mrow = QHBoxLayout()
        self.user_cb = QComboBox()
        self.user_cb.setToolTip("'타겟 불러오기'로 넣은 타겟 (지금 장비·종류용). 고르면 그 타겟으로 바뀌어요.")
        mrow.addWidget(self.user_cb, 1)
        self.btn_user_del = QPushButton("삭제")
        role(self.btn_user_del, "danger")
        self.btn_user_del.setToolTip("고른 내 타겟 파일을 지워요.")
        mrow.addWidget(self.btn_user_del)
        self.btn_target_folder = QPushButton("폴더 열기")
        self.btn_target_folder.setToolTip("내 타겟 파일이 있는 폴더를 열어요.")
        mrow.addWidget(self.btn_target_folder)
        tg.addLayout(mrow, 2, 1)
        # 내 타겟일 때만: 다른 기기를 따라 하는 타겟이면 개인화를 뺌 (고를 때 물어본 결과, 여기서 바꿀 수 있음)
        self.chk_ear_off = QCheckBox("이 타겟엔 개인화 빼기 (다른 기기를 따라 할 때)")
        self.chk_ear_off.setToolTip("개인화는 평균 귀와 내 귀의 차이를 메우는 보정이라, 다른 이어폰·헤드폰의 측정을 "
                                    "타겟으로 쓸 때는 빼는 게 맞아요. 좌우 밸런스는 그대로 들어가요.")
        tg.addWidget(self.chk_ear_off, 3, 1)
        tg.setColumnStretch(1, 1)
        c_tgt.body.addLayout(tg)
        self.target_group = QButtonGroup(self)
        self.target_group.setExclusive(True)
        self.target_btns: list[QPushButton] = []
        self._btn_specs: list = []                       # target_btns 와 같은 순서의 타겟
        self._user_specs: list = []                      # user_cb 항목 (0번 '고르기…' 제외)

        c_tgt.body.addWidget(hline())
        adj = QGridLayout()
        adj.setHorizontalSpacing(theme.SP4)
        adj.setVerticalSpacing(theme.SP2)
        adj.addWidget(muted_label("조정 (dB)"), 0, 0)
        self.adj_tilt = AdjustBox("틸트", *TILT_RANGE, 0.1, 1, self._on_tilt)
        self.adj_bass = AdjustBox("저음", -10, 10, 0.5, 1, lambda v: self._on_pref(bass=v))
        self.adj_treble = AdjustBox("고음", -10, 10, 0.5, 1, lambda v: self._on_pref(treble=v))
        self.adj_ear = AdjustBox("이어 게인", -10, 10, 0.5, 1, lambda v: self._on_pref(mid=v))
        for k, w in enumerate((self.adj_tilt, self.adj_bass, self.adj_treble, self.adj_ear)):
            adj.addWidget(w, k // 2, 1 + k % 2)
        self.btn_reset_adj = QPushButton("조정값 제거")
        role(self.btn_reset_adj, "ghost")
        adj.addWidget(self.btn_reset_adj, 1, 3)
        adj.setColumnStretch(4, 1)
        c_tgt.body.addLayout(adj)
        right.addWidget(c_tgt)
        right_w.setMinimumWidth(420)
        split.addWidget(right_w)
        split.setStretchFactor(0, 0)            # 창을 늘리면 그래프 쪽이 커지게
        split.setStretchFactor(1, 1)
        split.setSizes([440, 1000])

        # ---------- 연결 ----------
        self.kind_cb.currentIndexChanged.connect(self._on_kind)
        self.rig_cb.currentTextChanged.connect(self._on_rig)
        self.btn_fr.clicked.connect(self._load)
        self.btn_meas_clear.clicked.connect(self._clear_meas)
        self.meas_cb.currentIndexChanged.connect(self._on_meas_pick)
        self.btn_target_up.clicked.connect(self._upload_target)
        self.btn_add.clicked.connect(lambda: self.state.add_device_filter())
        self.btn_remove.clicked.connect(self._remove_selected)
        self.btn_sort.clicked.connect(self.state.sort_device_filters)
        self.btn_toggle.clicked.connect(self.state.toggle_device_filters)
        self.btn_save_eq.clicked.connect(self._save_eq)
        self.btn_fit.clicked.connect(self._on_fit_btn)
        self.btn_reset_points.clicked.connect(self._reset_points)
        # 점 편집 되돌리기. 숫자 칸에 커서가 있으면 그 칸의 되돌리기가 먼저 (Qt 기본 동작)
        # 다른 탭(개인화)의 Ctrl+Z 와는 보이는 탭만 동작해서 안 겹침
        QShortcut(QKeySequence("Ctrl+Z"), self, activated=self._undo_points)
        QShortcut(QKeySequence("Ctrl+Y"), self, activated=self._redo_points)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, activated=self._redo_points)
        self.btn_defaults.clicked.connect(self._autoeq_defaults)
        for w in (self.f_lo, self.f_hi, self.g_lo, self.g_hi, self.q_lo, self.q_hi):
            w.valueChanged.connect(self._autoeq_changed)
        self.n_sb.valueChanged.connect(self._autoeq_changed)
        self.btn_reset_adj.clicked.connect(self._reset_adj)
        self.btn_target_folder.clicked.connect(self._open_folder)
        self.span_cb.currentIndexChanged.connect(lambda i: FRPlot.set_y_span(self.span_cb.itemData(i)) if i >= 0 else None)
        self.user_cb.activated.connect(self._on_user_cb)
        self.btn_user_del.clicked.connect(self._delete_user_target)
        self.chk_ear_off.toggled.connect(self._on_ear_off)
        state.subscribe(self.refresh)
        self.refresh("all")

    # ================= 기기 / 타겟 =================

    def _fit_left_width(self):
        """왼쪽(측정치·AutoEQ·PEQ) 칸 최소 폭 = 내용 최소 폭 + 세로 스크롤바 → 스플리터로 좁혀도 안 잘림."""
        try:
            sb = int(self._scroll.verticalScrollBar().sizeHint().width())
            need = int(self._left.minimumSizeHint().width())
        except (TypeError, ValueError):          # 테스트용 가짜 Qt
            return
        self._scroll.setMinimumWidth(max(340, need + sb + 2))
    def _ok_to_drop_points(self) -> bool:
        """타겟이 바뀌면 점 편집이 지워짐 → 점이 있으면 한 번 물어봄."""
        st = self.state
        n = len(st.target_points) or len(st.applied_points)
        if not n:
            self._ask_edits()
            return True
        r = QMessageBox.question(self, "점 편집 지우기",
                                 f"타겟을 바꾸면 그래프에서 편집한 점 {n}개가 지워져요. 계속할까요?")
        if r != QMessageBox.StandardButton.Yes:
            self.refresh("target")              # 콤보·버튼을 원래 선택으로 되돌림
            return False
        self._ask_edits()
        return True

    def _ask_edits(self):
        """타겟을 바꾸기 전: 손으로 고친 필터를 유지할지 (유지 = 타겟만 바뀌고 필터는 그대로)."""
        if self.state.hand_edited and not self.state.edits_kept:
            confirm_refit(self, self.state)

    def _on_kind(self, idx):
        if self._updating or idx < 0:
            return
        if not self._ok_to_drop_points():
            return
        self.state.select_rig(self.state.rig, self.kind_cb.itemData(idx))
        self.state.notify("target")
        self._auto_refit()

    def _on_rig(self, rig):
        if self._updating:
            return
        if not self._ok_to_drop_points():
            return
        self.state.select_rig(rig)
        self.state.notify("target")
        self._auto_refit()

    def _on_target_btn(self, idx: int):
        if 0 <= idx < len(self._btn_specs):
            self._choose_target(self._btn_specs[idx])

    def _choose_target(self, spec):
        if spec is self.state.target:
            return
        if not self._ok_to_drop_points():
            return
        self.state.select_target(spec)
        self._auto_refit()
        self._check_ear_off()

    def _check_ear_off(self):
        """내 타겟을 골랐으면 개인화를 쓸지 물어봄 ('다시 묻지 않기'를 골랐으면 저장된 결정 그대로)."""
        st = self.state
        if not self.personal or not st.is_user_target():
            return
        d = st.ear_off_decision()
        if d is not None and not d.get("ask", True):
            return
        r = self.ask_ear_off(self, st.target.name, is_measurement_target(st.target.path),
                             None if d is None else bool(d.get("off")))
        if r is not None:
            st.set_ear_off(*r)

    def _on_ear_off(self, on: bool):
        st = self.state
        if self._updating or not st.is_user_target() or bool(on) == st.ear_off:
            return
        d = st.ear_off_decision()
        st.set_ear_off(bool(on), True if d is None else bool(d.get("ask", True)))

    def _on_user_cb(self, i: int):
        if 1 <= i <= len(self._user_specs):
            self._choose_target(self._user_specs[i - 1])
        else:
            self.refresh("target")                       # '고르기…' 를 고르면 지금 타겟 표시로 되돌림

    def _delete_user_target(self):
        i = self.user_cb.currentIndex()
        if not 1 <= i <= len(self._user_specs):
            QMessageBox.information(self, "내 타겟 삭제", "지울 타겟을 드롭다운에서 먼저 골라 주세요.")
            return
        spec = self._user_specs[i - 1]
        r = QMessageBox.question(self, "내 타겟 삭제", f"'{spec.name}' 타겟 파일을 지울까요? 되돌릴 수 없어요.\n{spec.path}")
        if r != QMessageBox.StandardButton.Yes:
            return
        was_current = spec is self.state.target
        if was_current and not self._ok_to_drop_points():
            return
        try:
            Path(spec.path).unlink()
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "삭제 실패", str(e))
            return
        self.state.rescan_targets()                      # 지운 게 지금 타겟이면 기본 타겟으로
        self.state.notify("target")
        if was_current:
            self._auto_refit()

    @staticmethod
    def _is_user_target(spec) -> bool:
        try:
            Path(spec.path).resolve().relative_to(paths.user_targets_dir().resolve())
            return not spec.is_moa
        except ValueError:
            return False

    # ================= 그래프 점 편집 (PointEditViewBox 가 부름) =================
    def _point_heights(self) -> list[float]:
        """각 점의 화면 높이 = 점 편집 뺀 타겟 + 오프셋."""
        base = self.state.target_without_points()
        if base is None:
            return []
        lg = np.log10(GRID)
        return [float(np.interp(np.log10(f), lg, base)) + g for f, g in self.state.target_points]

    def points_xy(self) -> list[tuple[float, float]]:
        return [(float(np.log10(f)), y) for (f, _), y in zip(self.state.target_points, self._point_heights())]

    def on_add(self, hz: float):
        if self.state.add_target_point(hz) is not None:
            self.state.notify("points")

    def on_drag(self, i: int, hz: float, db: float, finish: bool = False):
        st = self.state
        base = st.target_without_points()
        if base is None or not (0 <= i < len(st.target_points)):
            return
        if not self._dragging:                  # 끌기 시작 = 되돌리기 한 칸
            st.push_points_undo()
            self._dragging = True
        off = db - float(np.interp(np.log10(hz), np.log10(GRID), base))   # 화면 높이 → 타겟 대비 오프셋
        blocked = st.move_target_point(i, hz, off)
        f, g = st.target_points[i]
        if finish:
            self._dragging = False
            st.drop_noop_undo()
            self.plot.set_tip(None)
            st.notify("points")
        else:
            tip = f"{_hz_text(f)}  {g:+.1f} dB" + ("  · 한계" if blocked else "")
            self.plot.set_tip(tip, f, self._point_heights()[i])
            self._draw_points()                 # 끄는 동안엔 그래프만 (다른 탭은 놓을 때 한 번)

    def _undo_points(self):
        if self.isVisible() and not self._dragging and self.state.undo_points():
            self.state.notify("points")

    def _redo_points(self):
        if self.isVisible() and not self._dragging and self.state.redo_points():
            self.state.notify("points")

    def on_menu(self, i: int | None, hz: float, screen_pos):
        from PySide6.QtWidgets import QMenu
        st = self.state
        m = QMenu(self)
        if i is None:
            a_add = m.addAction(f"여기에 점 추가 ({_hz_text(hz)})")
            a_add.setEnabled(st.base_curve is not None)
            a_del = None
        else:
            f, g = st.target_points[i]
            a_add = None
            a_del = m.addAction(f"이 점 삭제 ({_hz_text(f)} {g:+.1f} dB)")
        m.addSeparator()
        a_undo = m.addAction("되돌리기 (Ctrl+Z)")
        a_undo.setEnabled(st.can_undo_points)
        a_redo = m.addAction("다시 하기 (Ctrl+Y)")
        a_redo.setEnabled(st.can_redo_points)
        m.addSeparator()
        a_clear = m.addAction("점 모두 지우기")
        a_clear.setEnabled(bool(st.target_points))
        act = m.exec(screen_pos)
        if act is None:
            return
        if act == a_add:
            self.on_add(hz)
        elif act == a_del:
            st.remove_target_point(i)
            st.notify("points")
        elif act == a_undo:
            self._undo_points()
        elif act == a_redo:
            self._redo_points()
        elif act == a_clear:
            self._reset_points()

    def _reset_points(self):
        self.state.clear_target_points()
        self.state.notify("points")

    def _draw_points(self):
        """점 · 편집 전 타겟 · 타겟 선 · 취향 범위 띠 — 점이 움직일 때 바뀌는 것만."""
        st = self.state
        pts = st.target_points
        self.plot.set_markers("points", [f for f, _ in pts], self._point_heights(), theme.RED)
        self.plot.set_curve("target_orig", st.target_without_points() if pts else None, "#E9A49B", 1.2,
                            dash=True, name="편집 전 타겟")
        band = st.pref_range_band() if self.chk_range.isChecked() else None
        self.plot.set_band("range", band, name="취향 범위 (Harman 2025)")
        self.plot.set_curve("target", st.personal_target_curve(), "#e0533d", 2, dash=True, name=st.target_label())
        if pts:
            self.points_lb.setText(f"점 {len(pts)}개 편집 중 · 점을 끌어서 조정, 우클릭으로 삭제")
        else:
            self.points_lb.setText("더블클릭으로 점을 찍고 끌어서 타겟을 바꿔요 (우클릭 = 메뉴)")
        self.points_dirty_lb.setText("⚠ 타겟을 점으로 바꿨어요 — AutoEQ 를 눌러야 EQ 에 적용돼요" if st.points_dirty else "")
        self.btn_reset_points.setEnabled(bool(pts))

    PREF_COLS = 3          # 선호도 타겟 버튼 한 줄에 몇 개

    def _rebuild_target_buttons(self):
        for b in self.target_btns:
            self.target_group.removeButton(b)
            b.setParent(None)
            b.deleteLater()
        self.target_btns = []
        self._btn_specs = [s for s in self.state.target_list if not self._is_user_target(s)]
        self._user_specs = [s for s in self.state.target_list if self._is_user_target(s)]
        self.user_cb.blockSignals(True)
        self.user_cb.clear()
        self.user_cb.addItem(f"업로드한 타겟 {len(self._user_specs)}개 — 고르기…" if self._user_specs
                             else "넣은 타겟 없음 ('타겟 불러오기'로 추가)")
        for s in self._user_specs:
            self.user_cb.addItem(s.name)
        self.user_cb.blockSignals(False)
        self.user_cb.setEnabled(bool(self._user_specs))
        n_moa = 0
        for i, spec in enumerate(self._btn_specs):
            b = QPushButton(spec.name.replace("저음 조금 적게·고음 조금 어둡게", "저음·고음 조금 적게"))     # 좁은 칸에서 안 잘리게
            if spec.tooltip:
                b.setToolTip(spec.tooltip)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, i=i: self._on_target_btn(i))
            self.target_group.addButton(b)
            if spec.is_moa:
                self.pref_box.addWidget(b, n_moa // self.PREF_COLS, n_moa % self.PREF_COLS)
                n_moa += 1
            else:
                b.setMinimumWidth(150)
                self.neutral_box.addWidget(b)
            self.target_btns.append(b)
        self._target_names = [s.name for s in self.state.target_list]

    def _open_folder(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        d = paths.user_targets_dir() / self.state.rig / self.state.kind
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    def _upload_target(self):
        """타겟 불러오기 창: PC 의 타겟 txt, 또는 Squiglink 에서 고른 다른 기기의 측정(L/R 평균)을 타겟으로."""
        got = self.open_squig(self, self.state.rig, self.state.kind, mode="target")
        if not got:
            return
        files, phone = got[:2]
        dest = paths.user_targets_dir() / self.state.rig / self.state.kind
        dest.mkdir(parents=True, exist_ok=True)
        if phone is None:
            for f in files:
                try:
                    read_fr_file(f)                     # 형식 확인
                    shutil.copy(f, dest / (Path(f).stem + ".txt"))   # 타겟 목록은 .txt 만 읽음 (csv 도 내용은 같이 읽힘)
                except Exception as e:  # noqa: BLE001
                    QMessageBox.warning(self, "타겟 불러오기 실패", f"{Path(f).name}\n{e}")
            self.state.rescan_targets()
            self.state.notify("target")
            return
        name = phone.title + (f" {phone.variant}" if phone.variant else "")
        path = dest / (safe_filename(name) + ".txt")
        if path.exists() and QMessageBox.question(
                self, "덮어쓰기", f"'{path.stem}' 타겟이 이미 있어요. 덮어쓸까요?") != QMessageBox.StandardButton.Yes:
            return
        try:
            curves = [load_on_grid(f) for f in files]
            path.write_text(measurement_target_text(curves, self._squig_source(phone)), encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "타겟 불러오기 실패", f"{name}\n{e}")
            return
        self.state.rescan_targets()
        self.state.notify("target")
        spec = next((s for s in self.state.target_list if Path(s.path) == path), None)
        if spec is None:
            QMessageBox.warning(self, "타겟 불러오기", f"'{path.stem}' 를 타겟 목록에 넣지 못했어요.\n{path}")
            return
        if spec is not self.state.target and self._ok_to_drop_points():
            self.state.select_target(spec)              # 불러온 기기를 바로 타겟으로
            self._auto_refit()
            self._check_ear_off()

    # ================= 측정치 / AutoEQ =================
    @staticmethod
    def _squig_source(phone) -> str:
        site = phone.db.label if phone.db.ext else f"Squiglink {phone.db.label}"
        return (f"{phone.title}" + (f" ({phone.variant})" if phone.variant else "")
                + f" · {site} [{phone.db.kind_label} · 장비 {phone.db.rig_label}]")

    def _load(self):
        """측정 불러오기 창: Squiglink · oratory1990 검색 또는 PC 의 측정 파일."""
        got = self.open_squig(self, self._own_rig(), self.state.kind if self.personal else None, mode="meas")
        if not got:
            return
        files, phone, *picked = got
        kind = (phone.db.known_kind if phone else None) or (picked[0] if picked else None)   # 사이트가 모르면 창에서 거른 종류
        self._load_files([str(f) for f in files], source=self._squig_source(phone) if phone else None,
                         kind=kind, rig=phone.db.rig if phone else None)

    def _own_rig(self) -> str:
        """사용자가 쓰던 장비. 지금 장비가 앞서 불러온 측정 때문에 자동으로 바뀐 거면 바뀌기 전 것."""
        st = self.state
        if (st.measurement_source or "").endswith(f"장비 {st.rig}]"):
            return self._rig_before or "5128"
        return st.rig

    def _follow_rig(self, rig: str | None, own: str):
        """불러온 측정의 장비에 맞춤 (타겟도 그 장비 기본으로). 장비를 모르는 측정이면 쓰던 장비로."""
        st = self.state
        want = rig or own
        self._rig_before = own
        if want == st.rig or (self.personal and not self._ok_to_drop_points()):
            return
        st.select_rig(want)
        st.notify("target")

    def _clear_meas(self):
        if self.state.measurement is None:
            return
        if QMessageBox.question(self, "측정 지우기", "불러온 측정과 그걸로 만든 보정 필터를 지울까요?") \
                != QMessageBox.StandardButton.Yes:
            return
        self.drop_measurement()

    def drop_measurement(self):
        """측정과 그걸로 만든 보정을 지움. 측정 때문에 자동으로 바뀐 장비도 되돌림 (타겟 · 범위 설정은 그대로)."""
        self._refit_timer.stop()
        st, own = self.state, self._own_rig()
        st.clear_measurement()
        if own != st.rig:
            st.select_rig(own)
            st.notify("target")

    def _set_loaded_target(self, kind: str | None, had: bool):
        """Auto EQ: 측정을 불러온 다음 종류 · 타겟 정하기. 같은 종류로 측정만 바꾼 거면 쓰던 타겟을 먼저 골라 둠."""
        st = self.state
        keep = had and st.target is not None and kind in (None, st.kind)
        spec = st.target if keep else default_target(st, kind)
        if keep and kind is None:
            kind = st.kind
        got = self.ask_target(self, st, kind, spec)
        if got is not None:
            kind, spec = got
        if spec is None:
            return
        if (spec.rig, spec.kind) != (st.rig, st.kind):
            st.select_rig(spec.rig, spec.kind, prefer=spec.name)
            st.notify("target")
        elif spec is not st.target:
            st.select_target(spec)

    def _load_files(self, files: list[str], source: str | None = None, kind: str | None = None,
                    rig: str | None = None):
        """kind: 측정의 기기 종류 (IEM / HP, 모르면 None) — 메인 창 Auto EQ 에서 타겟을 고를 때 씀. rig: 잰 장비 (모르면 None)."""
        had, own = self.state.measurement is not None, self._own_rig()
        if not confirm_refit(self, self.state):
            return
        try:
            self.state.load_measurements(files, source=source)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "불러오기 실패", str(e))
            return
        st = self.state
        self._follow_rig(rig, own)
        if len(st.measurement_channels) > 1:
            # 좌우 측정이 틀어진 경우가 많아서, 처음 불러올 때 그래프로 보고 고르게 함
            names = [Path(f).name for f in st.measurement_files]
            pick = self.ask_meas_pick(self, names, st.measurement_channels, st.device_target(),
                                      st.channel_mismatch_db())
            if pick is not None and pick != st.meas_pick:
                st.set_meas_pick(pick)
        if not self.personal:                        # 개인화 창은 같은 화면의 타겟 칸에서 고름
            self._set_loaded_target(kind, had)
        self._auto_refit()

    def _on_meas_pick(self, i):
        if self._updating or i < 0:
            return
        pick = self.meas_cb.itemData(i)
        if pick is None or pick == self.state.meas_pick:
            return
        if not confirm_refit(self, self.state):
            self._sync_meas_pick()
            return
        self.state.set_meas_pick(pick)
        self._auto_refit()

    def _sync_meas_pick(self):
        st = self.state
        names = [Path(f).name for f in st.measurement_files] if st.measurement_files else []
        n = len(st.measurement_channels)
        if len(names) != n:
            names = [f"측정 {i + 1}" for i in range(n)]
        self.meas_cb.blockSignals(True)
        self.meas_cb.clear()
        self.meas_cb.addItem("평균 (L/R)" if n > 1 else "측정 1개", -1)
        if n > 1:
            for i, nm in enumerate(names):
                self.meas_cb.addItem(f"{channel_label(nm, i)} 만", i)
        idx = 0 if st.meas_pick < 0 else st.meas_pick + 1
        self.meas_cb.setCurrentIndex(min(idx, self.meas_cb.count() - 1))
        self.meas_cb.blockSignals(False)
        self.meas_cb.setEnabled(n > 1)
        mm = st.channel_mismatch_db()
        if mm is None:
            self.meas_lb.setText("")
        elif mm > 1.5:
            self.meas_lb.setText(f"⚠ 좌우 측정 모양 차이가 커요 (RMS {mm:.1f} dB). 한쪽이 잘못 측정됐을 수 있어요 — "
                                 "그래프의 회색 선을 보고 믿을 만한(보다 매끄러운) 쪽 하나를 고르세요.")
            self.meas_lb.setStyleSheet(f"color: {theme.RED};")
        else:
            self.meas_lb.setText(f"좌우 측정 차이 RMS {mm:.1f} dB — 평균을 써도 괜찮아요.")
            self.meas_lb.setStyleSheet(f"color: {theme.TEXT2};")

    def _autoeq_changed(self, *_):
        a = self.state.autoeq
        a.f_lo, a.f_hi = self.f_lo.value(), self.f_hi.value()
        a.g_lo, a.g_hi = self.g_lo.value(), self.g_hi.value()
        a.q_lo, a.q_hi = self.q_lo.value(), self.q_hi.value()
        a.n_filters = int(self.n_sb.value())
        self._update_range_warn()

    def _autoeq_defaults(self):
        from ..core.fitting import AutoEQSettings
        self.state.autoeq = AutoEQSettings()
        self._show_autoeq()

    def _show_autoeq(self):
        a = self.state.autoeq
        pairs = ((self.f_lo, a.f_lo), (self.f_hi, a.f_hi), (self.g_lo, a.g_lo), (self.g_hi, a.g_hi),
                 (self.q_lo, a.q_lo), (self.q_hi, a.q_hi), (self.n_sb, a.n_filters))
        for w, v in pairs:
            w.blockSignals(True)
            w.setValue(v)
            w.blockSignals(False)

    def _on_fit_btn(self, *_):
        """AutoEQ 버튼 = 재계산: 편집 중인 점을 타겟에 반영하고 맞춤 (자동 재계산은 점을 반영 안 함)."""
        st = self.state
        self._autoeq_changed()
        if st.measurement is not None and st.base_curve is not None:
            if self._range_overlaps_ear() and self._ear_high_keys():
                r = QMessageBox.question(
                    self, "개인화 고역과 겹쳐요",
                    f"AutoEQ 범위가 {AUTOEQ_SAFE_HI / 1000:g}kHz 위({st.autoeq.f_hi / 1000:g}kHz)까지예요.\n"
                    f"개인화에서 맞춘 {', '.join(self._ear_high_keys())} 결과는 예전 기기 보정을 깔고 고른 값이라, "
                    "이대로 다시 맞추면 같은 구간이 두 번 보정될 수 있어요.\n\n"
                    "계속하면 AutoEQ 를 돌리고, 끝난 뒤 개인화 탭에서 고역을 다시 해 주세요. 계속할까요?")
                if r != QMessageBox.StandardButton.Yes:
                    return
            st.apply_target_points()
        self._fit()

    def _update_total_warn(self, flt=None):
        over = self.state.total_over_cap()
        if over:
            g = self.state.autoeq.g_hi
            self.total_warn_lb.setText(
                f"⚠ 기기 보정 + 취향 + 개인화를 합친 부스트가 {g + over:.1f}dB로 게인 상한(+{g:g}dB)을 넘어요. "
                "AutoEQ 를 다시 누르면 합계가 상한 안으로 들어오게 기기 보정을 줄여요.")
        else:
            self.total_warn_lb.setText("")

    def _range_overlaps_ear(self) -> bool:
        return self.state.autoeq.f_hi > AUTOEQ_SAFE_HI + 1e-6

    def _ear_high_keys(self) -> list[str]:
        """개인화에서 이미 값을 정한 고역 단계 (6k·8k·10k·초고역)."""
        g = self.state.ear.gains
        names = {"6k": "6k", "8k": "8k", "10k": "10k", "air": "초고역"}
        return [n for k, n in names.items() if abs(g.get(k, 0.0)) >= 0.05]

    def _update_range_warn(self):
        if not self._range_overlaps_ear():
            self.range_warn_lb.setText("")
            return
        lim = f"{AUTOEQ_SAFE_HI / 1000:g}kHz"
        if self._ear_high_keys():
            self.range_warn_lb.setText(
                f"⚠ AutoEQ 범위가 {lim} 위까지라 개인화 고역({', '.join(self._ear_high_keys())})과 같은 구간을 건드려요. "
                "AutoEQ 를 다시 돌렸다면 개인화 탭에서 고역을 다시 해 주세요.")
        else:
            self.range_warn_lb.setText(
                f"⚠ {lim} 위 측정은 측정 더미의 삽입 깊이에 따라 크게 달라서 내 귀와 안 맞을 수 있어요. "
                "개인화(6k·8k·10k·초고역)는 이 AutoEQ 결과를 깔고 해 주세요. "
                "(2kHz 위 부스트는 +6dB, 넓은 추세보다 더 메우는 좁은 골은 +3dB 까지만)")

    def _auto_refit(self):
        if self.state.measurement is not None and self.state.base_curve is not None:
            self._fit(silent=True)

    def _fit(self, silent: bool = False):
        if self.state.measurement is None:
            if not silent:
                QMessageBox.information(self, "측정치 필요", "먼저 '측정 불러오기'로 측정치를 불러와 주세요.")
            return
        if self.state.base_curve is None:
            if not silent:
                QMessageBox.information(self, "타겟 필요", "이 장비·종류에 타겟이 없어요. '타겟 불러오기'로 넣어 주세요.")
            return
        if silent and self.state.hand_edited and self.state.edits_kept:
            return
        if silent and self.state.hand_edited and QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            self._refit_timer.start()                    # 슬라이더를 끄는 중엔 안 물어봄
            return
        if not confirm_refit(self, self.state):
            return
        self._autoeq_changed()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.state.run_fit()
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "AutoEQ 실패", str(e))
        finally:
            QApplication.restoreOverrideCursor()

    # ================= PEQ 표 =================
    def _on_row_change(self, index: int, **kw):
        if self._updating or index >= len(self.state.device_fit):
            return
        self.state.edit_device_filter(index, **kw)

    def _select_peq(self, i: int | None):
        self._sel = i
        self._show_peq_sel()

    def _show_peq_sel(self):
        for r in self.rows:
            r.set_selected(r.index == self._sel)
        self.btn_remove.setEnabled(self._sel is not None)

    def _remove_selected(self):
        if self._sel is None:
            return
        i, self._sel = self._sel, None           # 뺀 뒤엔 선택 없음 (연달아 눌러 엉뚱한 줄이 빠지지 않게)
        self.state.remove_device_filter(i)

    def _sync_rows(self):
        flt = self.state.device_fit
        while len(self.rows) < len(flt):
            r = PeqRow(len(self.rows), self._on_row_change, self._select_peq)
            self.rows_box.addWidget(r)
            self.rows.append(r)
            self._fit_left_width()
        while len(self.rows) > len(flt):
            r = self.rows.pop()
            r.setParent(None)
            r.deleteLater()
        for r, f in zip(self.rows, flt):
            r.set_filter(f)
        if self._sel is not None and self._sel >= len(flt):
            self._sel = None
        self._show_peq_sel()
        self.btn_toggle.setText("활성화" if flt and not any(f.enabled for f in flt) else "비활성화")

    def _save_eq(self):
        name = safe_filename(self.state.profile_name) + " ParametricEQ.txt"
        path, _ = QFileDialog.getSaveFileName(self, "EQ 저장 (EqualizerAPO)", name, "텍스트 (*.txt)")
        if not path:
            return
        try:
            Path(path).write_text(equalizer_apo_text(self.state.all_filters(), self.state.profile_name,
                                                     note=self.state.ear_note()),
                                  encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "저장 실패", str(e))

    # ================= 선호도 조정 =================
    def _on_tilt(self, v):
        if self._updating:
            return
        if self.state.set_tilt(v):
            self.state.notify("tilt")

    def _on_pref(self, **kw):
        if self._updating:
            return
        self.state.set_pref_rel(**kw)
        self.state.notify("pref_live")

    def _reset_adj(self):
        tilt_before = self.state.tilt
        self.state.reset_adjustments()
        self.state.notify("tilt" if self.state.tilt != tilt_before else "pref_live")

    # ================= 화면 갱신 =================
    def refresh(self, what="all"):
        st = self.state
        if what == "tilt":
            self._refit_timer.start()            # 틸트가 바뀌면 기기 보정 다시
        elif what in ("pref_live", "target", "all") and st.fit_needs_pref_refit():
            self._refit_timer.start()            # 취향 저음이 바뀌면 극저역 한도가 바뀌어서 다시
        self._updating = True
        try:
            ki = KINDS.index(st.kind)
            if self.kind_cb.currentIndex() != ki:
                self.kind_cb.setCurrentIndex(ki)
            if self.rig_cb.currentText() != st.rig:
                self.rig_cb.setCurrentText(st.rig)
            if getattr(self, "_target_names", None) != [s.name for s in st.target_list]:
                self._rebuild_target_buttons()
            # 다시 스캔하면 이름은 같아도 객체가 새로 생김 → 매번 지금 목록에서 다시 나눔 (순서는 같음)
            self._btn_specs = [s for s in st.target_list if not self._is_user_target(s)]
            self._user_specs = [s for s in st.target_list if self._is_user_target(s)]
            # 내 타겟을 고르면 버튼은 모두 꺼짐 (배타 그룹이라 잠깐 풀어야 다 끌 수 있음)
            self.target_group.setExclusive(False)
            for b, spec in zip(self.target_btns, self._btn_specs):
                b.setChecked(spec is st.target)
            self.target_group.setExclusive(True)
            ui = next((k + 1 for k, s in enumerate(self._user_specs) if s is st.target), 0)
            if self.user_cb.currentIndex() != ui:
                self.user_cb.blockSignals(True)
                self.user_cb.setCurrentIndex(ui)
                self.user_cb.blockSignals(False)
            self.btn_user_del.setEnabled(bool(self._user_specs))
            mine = st.is_user_target()
            self.chk_ear_off.setVisible(mine and self.personal)
            self.chk_ear_off.setChecked(mine and st.ear_off)
            if what == "all":
                self._show_autoeq()

            rel = st.pref_rel()
            locked = st.target is None or st.target.tilt_locked
            on = st.target is not None
            self.adj_tilt.set(st.tilt, enabled=not locked)
            self.adj_bass.set(rel.bass, -12, 12, enabled=on)
            self.adj_treble.set(rel.treble, -12, 12, enabled=on)
            self.adj_ear.set(rel.mid, -6, 6, enabled=on)
            if st.target:
                txt = f"{st.target.name}: {st.target.mode_label}"
                if (not st.target.is_moa and abs(st.tilt) >= 0.05
                        and (abs(rel.bass) >= 0.05 or abs(rel.treble) >= 0.05)):
                    txt += "  ⚠ 틸트와 저음·고음을 같이 쓰면 기울기가 두 번 들어가요 (둘 중 하나만 추천)"
                g35 = st.ear.gains.get("3.5k", 0.0)
                if abs(rel.mid) >= 0.5 and abs(g35) >= 0.5 and rel.mid * g35 < 0:
                    # 이어 게인(취향, 3kHz)과 개인화 이어 게인(3.5kHz)은 같은 대역 — 반대 방향이면 서로 상쇄
                    txt += (f"  ⚠ 이어 게인({rel.mid:+.1f})과 개인화 이어 게인 3.5kHz({g35:+.1f})가 반대 방향이라 "
                            "서로 상쇄돼요 (한쪽만 쓰는 걸 추천)")
                self.mode_lb.setText(txt)
            else:
                self.mode_lb.setText("이 장비·종류에 타겟이 없어요. '타겟 불러오기'로 넣어 주세요.")
            self._sync_rows()
            self._sync_meas_pick()
            self._update_range_warn()
        finally:
            self._updating = False

        self.btn_meas_clear.setEnabled(st.measurement is not None)
        if st.measurement_files and getattr(st, "measurement_source", None):
            self.files_lb.setText("측정치: " + st.measurement_source)
        elif st.measurement_files:
            self.files_lb.setText("측정치: " + ", ".join(Path(f).name for f in st.measurement_files))
        elif st.measurement is not None:
            self.files_lb.setText("측정치: (프로필에 저장된 값)")
        else:
            self.files_lb.setText(NO_MEAS_TEXT)
        flt = st.all_filters()
        self.preamp_lb.setText(f"Pre-amp: {preamp_for(flt):.1f} dB")
        self._update_total_warn(flt)

        # 범례: 실제로 쓰는 측정이 어느 쪽인지 같이 표시 (안 고른 쪽은 아래 회색 선)
        names = [Path(f).name for f in st.measurement_files]
        if len(st.measurement_channels) > 1:
            if st.meas_pick < 0:
                used = "L/R 평균"
            elif st.meas_pick < len(names):
                used = channel_label(names[st.meas_pick], st.meas_pick)
            else:
                used = f"측정 {st.meas_pick + 1}"
            meas_name = f"측정치 · {used}"
        else:
            meas_name = "측정치"
        if st.fit is not None:
            self.plot.set_curve("meas", st.fit.measurement_aligned, theme.INK, 1.4, name=meas_name)
            self.plot.set_curve("result", st.corrected_curve(), "#1f6fd1", 2.2, name="보정 결과 (개인화 포함)" if st.ear_applied() else "보정 결과")
            self.fit_lb.setText(f"오차 {st.fit.error_before:.2f} → {st.fit.error_after:.2f} dB  ·  "
                                f"필터 {len(st.device_fit)}개")
        else:
            m, tgt = st.measurement, st.device_target()
            if m is not None and tgt is not None:
                m = align_to(m, tgt)
            self.plot.set_curve("meas", m, theme.INK, 1.4, name=meas_name)
            self.plot.set_curve("result", None, "#1f6fd1", name="보정 결과 (개인화 포함)" if st.ear_applied() else "보정 결과")
            self.fit_lb.setText("")
        # 좌우 측정이 여러 개면 고르지 않은 쪽을 옅은 회색으로 (보정 결과와 같은 높이에 맞춰)
        ref = st.fit.measurement_aligned if st.fit is not None else None
        tgt = st.device_target()
        for i in range(2):
            y = None
            if len(st.measurement_channels) > 1 and i < len(st.measurement_channels) and i != st.meas_pick \
                    and tgt is not None:
                y = align_to(st.measurement_channels[i], tgt if ref is None else ref)
            name = None
            if y is not None:      # 한쪽만 고르면 '안 쓴 쪽', 평균이면 평균에 들어간 각 채널
                name = ("안 쓴 쪽 · " if st.meas_pick >= 0 else "") + \
                    (channel_label(names[i], i) if i < len(names) else f"측정 {i + 1}")
            self.plot.set_curve(f"meas_ch{i}", y, theme.TEXT_OFF, 1.0, name=name)
        self._draw_points()
