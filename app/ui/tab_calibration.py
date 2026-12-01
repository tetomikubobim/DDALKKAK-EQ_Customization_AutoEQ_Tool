"""
2단계: 개인화 — 내 귀가 더미(5128)와 다른 부분만 (취향은 3단계 탭)

- 착용 주의 + 씰 확인: 60Hz 노이즈 좌우 쏠림(한쪽 누설) + 60Hz vs 500Hz 거친 크기 비교(양쪽 누설). 경고만, EQ 에는 안 넣음
- 공진 위치 찾기 (선택): 4k → 13k 사인 스윕 3번(core/sweep.py, 한 번 약 15.5초, 3번 중 2번 이상 같은 곳만) → 6k·8k·10k 단계 중심을 내 공진 위치로 옮김 (단계 수는 그대로)
  · 옮겨 간 뒤 원래 측정 피크 자리에 AutoEQ 컷이 남으면(내 귀엔 피크가 없는데 깎음 → 딥) 'AutoEQ 컷 되돌리기' 단계가 생김:
    같은 크기 비교로, 올리기만·최대 컷 크기까지 (calibration.fill_candidate). 해당 없으면 목록에서 건너뜀
- 이어 게인 3.5k · 6k·8k·10k 피크 · 초고역(러프): 대역 노이즈 크기 비교 (bandmatch.py) — 타겟대로 내 귀에 들리게 맞춤
  · 2바퀴: 한 바퀴 돈 뒤 다시 착용하고 한 번 더, 두 번째는 시작 위치 무작위. 결과 = 평균,
    2dB 넘게 다르면 '불확실': 방향이 다르면 0, 같은 방향이면 작은 쪽. 초고역은 러프하게(2dB 간격, 1dB 단위) 2바퀴
- 좌우 밸런스 (core/balance.py): 모노 노이즈가 가운데서 들리게, 한 대역씩 (자세히 1k·2k·3k·4k·6k·8k / 자세히 + 10k / 빠르게 1k·4k·8k)
개인화 단계 범위는 고정. 이웃 단계 차이 6dB 제한.
"""
from __future__ import annotations

import random

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtGui import QKeySequence, QShortcut, QBrush, QColor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QPushButton, QLabel, QListWidget,
                               QListWidgetItem, QMessageBox, QGroupBox, QButtonGroup, QCheckBox, QComboBox, QSlider)
from PySide6.QtCore import Qt

from ..audio.loudness import LISTEN_LEVELS
from ..audio.sources import load_signal
from ..core.balance import BAL_BANDS, BAL_MODES, BAL_LIMIT, BAL_WARN, band_value
from ..core.calibration import CAL_STEPS, Staircase, AIR_PREAMP_NOTE_DB
from ..core.bandmatch import (BandStaircase, predicted_offset_db, pair_signal, pulse_signal, REF_BELOW_LISTEN_DB,
                              REF_DBFS)
from ..core import sweep
from .common import heading, hint
from . import theme
from .theme import role

PICK_LABEL = {"A": "A", "B": "B", "same": "차이 없음"}
UNCERTAIN_DB = 2.0             # 두 번 결과가 이만큼 넘게 다르면 '불확실' → 방향 다르면 0 / 같으면 작은 쪽
PASS2_STARTS = (-3.0, -2.0, 2.0, 3.0)
SEAL_FC, SEAL_REF, SEAL_DBFS = 60.0, 500.0, -42.0   # 저음은 같은 크기로 들리려면 디지털 레벨이 커서 기준을 낮게

SWEEP_SKIP_NOTE = "건너뛰어도 돼요 — 안 하면 6k·8k·10k 고정 위치로 그대로 맞춰요."
SWEEP_INTRO = (f"{sweep.SWEEP_LO / 1000:g}k → {sweep.SWEEP_HI / 1000:g}k 사인파를 {sweep.PASSES}번 틀어요 "
               f"(약 {sweep.total_s():.0f}초). 평균 귀라면 고르게 들리게 맞춰 둔 소리예요. 갑자기 커지거나 쏘는 순간 '튀어요'. "
               f"{sweep.PASSES}번 중 {sweep.VOTE_MIN}번 이상 같은 곳을 누른 것만 써서, "
               "찾은 곳으로 6k·8k·10k 피크 단계가 옮겨가요 (단계 수는 그대로).")

FIT_NOTE = {
    "IEM": "착용 주의 (이어폰) — 팁을 외이도에 꽉 맞게 끝까지 넣고, 좌우 같은 깊이로 끼워 주세요. "
           "헐거우면 저음이 빠지고 6~10kHz 공진 위치가 바뀌어요. 테스트 중에는 만지지 말고, '2바퀴 시작' 전에만 다시 끼워요.",
    "HP": "착용 주의 (헤드폰) — 패드가 귀 전체를 덮고 머리에 고르게 닿게(안경 다리·머리카락이 끼지 않게), "
          "드라이버가 귀 구멍 정면에 오게 써 주세요. 위치가 조금만 바뀌어도 3~10kHz 가 달라져요. "
          "테스트 중에는 만지지 말고, '2바퀴 시작' 전에만 다시 써요.",
}


class CalibrationTab(QWidget):
    def __init__(self, state, playback, parent=None):
        super().__init__(parent)
        self.state = state
        self.pb = playback
        self.stairs: dict = {}
        self.ranges: dict[str, tuple[float, float, bool]] = {}
        self.done_keys: set[str] = set()      # 지금 바퀴에서 끝난 단계
        self.finished: set[str] = set()       # 한 번이라도 끝낸 단계 (목록 표시용)
        self.trials: dict[str, dict[int, float]] = {}   # 키 → {바퀴: 같은 크기 점(dB)}
        self.pass_no = 1
        self.between = False                  # 1바퀴 끝, 2바퀴 시작 대기
        self.idx = -1
        self.slots: tuple[int, int] | None = None
        self._warned = False
        self._fit_noted = False
        self._list_guard = False
        self._round_live = False              # 지금 들리는 게 진행 중인 비교 소리인가
        self._band_mode = False
        self._seal_stage = None
        self._seal_res: dict = {}
        self._sweep_on = False
        self._marks: list[tuple[str, str, float]] = []
        self._sweep_n = 0
        self._bal_key = None
        self._rng = random.Random()
        self._fill_seen = 0                   # state.fill_version — 바뀌면 되돌리기 단계의 진행 중 비교를 버림
        self.get_music = None               # MainWindow 연결: () -> (key, array) | None

        lay = QVBoxLayout(self)
        lay.addWidget(heading("개인화 — 내 귀에 맞추기"))
        lay.addWidget(hint(
            "내 귀가 측정 더미와 다른 고역(이어 게인 3.5k·6k·8k·10k·초고역)과 좌우 밸런스만 맞춰요. 저음·고음 양 같은 취향은 '3. 취향' 탭에서 해요. "
            "앞(기준)·뒤 노이즈 중 어느 쪽이 더 큰지만 고르면 돼요. 마음에 들면 언제든 '여기서 확정'. "
            "단계마다 고정 범위(이어 게인 -6~+3, 피크 -4~+3, 초고역 -4~+4)와 2바퀴 평균·고역 합계 제한·이웃 단계 차이 6dB 제한으로 지켜요. "
            "단축키: 1 = A, 2 = B, Ctrl+Z = 되돌리기, 스윕 중 Space = 튀어요 / N = 꺼져요"))
        self.fit_lb = QLabel("")
        self.fit_lb.setWordWrap(True)
        self.fit_lb.setStyleSheet(f"color: {theme.ORANGE}; font-weight: 600; padding: 8px 10px; background: #FFF4E5; border-radius: 8px;")
        lay.addWidget(self.fit_lb)

        # ---------- 위: 씰 확인 · 공진 위치 · 좌우 · 듣기 설정 ----------
        top = QHBoxLayout()
        seal = QGroupBox("1) 착용 확인 (씰)")
        sl = QVBoxLayout(seal)
        self.btn_seal = QPushButton("씰 확인 시작")
        sl.addWidget(self.btn_seal)
        self.seal_q = hint("60Hz 저음 노이즈로 한쪽이 새는지, 저음이 빠지는지 봐요. EQ 는 안 바꾸고 경고만 해요.")
        sl.addWidget(self.seal_q)
        sa = QHBoxLayout()
        self.seal_btns = [QPushButton("") for _ in range(3)]
        for i, b in enumerate(self.seal_btns):
            b.clicked.connect(lambda _=False, i=i: self._seal_answer(i))
            sa.addWidget(b)
        sl.addLayout(sa)
        self.seal_lb = QLabel("")
        self.seal_lb.setWordWrap(True)
        sl.addWidget(self.seal_lb)
        top.addWidget(seal, 3)

        sw = QGroupBox("2) 스윕으로 피크 위치 조정하기 (선택)")
        swl = QVBoxLayout(sw)
        sb = QHBoxLayout()
        self.btn_sweep = QPushButton("스윕 시작")
        self.btn_peak = QPushButton("튀어요! (Space)")
        self.btn_notch = QPushButton("꺼져요 (N)")
        self.btn_sweep_reset = QPushButton("위치 초기화")
        for b in (self.btn_sweep, self.btn_peak, self.btn_notch, self.btn_sweep_reset):
            sb.addWidget(b)
        swl.addLayout(sb)
        swl.addWidget(hint(SWEEP_SKIP_NOTE))
        self.sweep_lb = hint(SWEEP_INTRO)
        swl.addWidget(self.sweep_lb)
        top.addWidget(sw, 3)

        bal = QGroupBox("좌우 밸런스")
        bl = QVBoxLayout(bal)
        mr = QHBoxLayout()
        mr.addWidget(QLabel("방식"))
        self.bal_mode_cb = QComboBox()
        self.bal_mode_cb.addItem("자세히 — 1k·2k·3k·4k·6k·8k", "detail")
        self.bal_mode_cb.addItem("빠르게 — 1k·4k·8k", "fast")
        self.bal_mode_cb.addItem("자세히 + 10k — 착용마다 흔들리는 대역이라 선택", "detail10")
        mr.addWidget(self.bal_mode_cb, 1)
        bl.addLayout(mr)
        br = QHBoxLayout()
        self.bal_band_lb = QLabel("")
        self.bal_band_lb.setMinimumWidth(120)
        self.bal_band_lb.setStyleSheet("font-weight: 600;")
        br.addWidget(self.bal_band_lb)
        self.bal_slider = QSlider(Qt.Orientation.Horizontal)
        self.bal_slider.setRange(int(-BAL_LIMIT * 2), int(BAL_LIMIT * 2))      # 0.5 dB 단위
        self.bal_slider.setMinimumWidth(100)
        self.bal_slider.setToolTip("왼쪽으로 쏠리면 오른쪽(+)으로, 오른쪽으로 쏠리면 왼쪽(-)으로")
        br.addWidget(self.bal_slider, 1)
        self.bal_val = QLabel("가운데")
        self.bal_val.setMinimumWidth(90)
        br.addWidget(self.bal_val)
        bl.addLayout(br)
        bb = QHBoxLayout()
        self.btn_bal_prev = QPushButton("◀ 이전")
        self.btn_bal_play = QPushButton("▶ 듣기")
        self.btn_bal_next = QPushButton("다음 ▶")
        self.btn_bal_reset = QPushButton("초기화")
        for b in (self.btn_bal_prev, self.btn_bal_play, self.btn_bal_next, self.btn_bal_reset):
            bb.addWidget(b)
        bl.addLayout(bb)
        self.bal_sum_lb = hint("")
        bl.addWidget(self.bal_sum_lb)
        self.bal_lb = hint("")
        bl.addWidget(self.bal_lb)
        self.bal_idx = 0
        top.addWidget(bal, 3)

        opt = QGroupBox("듣기 설정")
        ol = QVBoxLayout(opt)
        self.chk_music = QCheckBox("저음은 내 음악으로")
        self.chk_music.setVisible(any(st.music for st in CAL_STEPS))   # 지금 개인화엔 음악 단계가 없음
        ol.addWidget(self.chk_music)
        lh = QHBoxLayout()
        lh.addWidget(QLabel("청취 레벨"))
        self.level_cb = QComboBox()
        for k in LISTEN_LEVELS:
            self.level_cb.addItem(k)
        self.level_cb.setCurrentText("보통")
        self.level_cb.setToolTip("평소 듣는 볼륨. 등청감 곡선은 볼륨에 따라 체감이 달라져서 이 값으로 음량을 맞춰요.")
        lh.addWidget(self.level_cb)
        ol.addLayout(lh)
        self.chk_repeat = QCheckBox("2바퀴 (다시 착용하고 한 번 더)")
        self.chk_repeat.setChecked(True)
        self.chk_repeat.setToolTip("크기 비교는 한 번만 하면 흔들려요. 두 번 해서 평균을 쓰고, 많이 다르면 방향이 다를 땐 안 건드리고 같을 땐 작은 쪽만 적용해요.")
        ol.addWidget(self.chk_repeat)
        top.addWidget(opt, 2)
        lay.addLayout(top)

        # ---------- 아래: 단계 목록 · 비교 ----------
        body = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel("3) 단계"))
        self.list = QListWidget()
        self.list.setMinimumWidth(320)
        left.addWidget(self.list, 1)
        self.btn_reset_all = QPushButton("개인화 초기화")
        self.btn_reset_all.setToolTip("개인화 단계 값만 지워요 (취향·기기 보정·공진 위치·좌우 밸런스는 그대로)")
        left.addWidget(self.btn_reset_all)
        body.addLayout(left)

        right = QVBoxLayout()
        self.title_lb = QLabel("왼쪽에서 단계를 고르면 시작해요")
        role(self.title_lb, "title")
        right.addWidget(self.title_lb)
        self.hint_lb = hint("")
        right.addWidget(self.hint_lb)
        self.range_lb = hint("")
        right.addWidget(self.range_lb)
        self.round_lb = QLabel("")
        self.round_lb.setStyleSheet("font-size: 14px;")
        right.addWidget(self.round_lb)
        self.flash_lb = QLabel("")
        self.flash_lb.setMinimumHeight(24)
        right.addWidget(self.flash_lb)

        listen = QHBoxLayout()
        self.btn_a = QPushButton("A 듣기")
        self.btn_b = QPushButton("B 듣기")
        for b in (self.btn_a, self.btn_b):
            b.setCheckable(True)
            b.setMinimumHeight(48)
        grp = QButtonGroup(self)
        grp.setExclusive(True)
        grp.addButton(self.btn_a)
        grp.addButton(self.btn_b)
        listen.addWidget(self.btn_a)
        listen.addWidget(self.btn_b)
        right.addLayout(listen)

        choose = QHBoxLayout()
        self.btn_pick_a = QPushButton("A가 더 좋아요")
        self.btn_pick_b = QPushButton("B가 더 좋아요")
        self.btn_same = QPushButton("차이 없음")
        self.btn_confirm = QPushButton("✔ 여기서 확정")
        self.btn_confirm.setToolTip("지금까지 따라온 값으로 이 단계를 끝내요.")
        for b in (self.btn_pick_a, self.btn_pick_b, self.btn_same, self.btn_confirm):
            b.setMinimumHeight(40)
            choose.addWidget(b)
        right.addLayout(choose)

        pas = QHBoxLayout()
        self.btn_pass2 = QPushButton("▶ 2바퀴 시작 (다시 착용했어요)")
        role(self.btn_pass2, "primary")
        self.btn_end1 = QPushButton("1바퀴로 끝내기")
        pas.addWidget(self.btn_pass2)
        pas.addWidget(self.btn_end1)
        pas.addStretch(1)
        right.addLayout(pas)

        ctl = QHBoxLayout()
        self.btn_undo = QPushButton("↶ 되돌리기")
        self.btn_prev = QPushButton("◀ 이전 단계")
        self.btn_restart = QPushButton("⟳ 이 단계 다시 하기")
        self.btn_skip = QPushButton("건너뛰기 (지금 값 유지)")
        for b in (self.btn_undo, self.btn_prev, self.btn_restart, self.btn_skip):
            ctl.addWidget(b)
        ctl.addStretch(1)
        right.addLayout(ctl)
        right.addStretch(1)
        body.addLayout(right, 1)
        lay.addLayout(body, 1)

        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.setInterval(1800)
        self._flash_timer.timeout.connect(lambda: self.flash_lb.setText(""))
        self._sweep_timer = QTimer(self)
        self._sweep_timer.setSingleShot(True)
        self._sweep_timer.timeout.connect(self._sweep_done)
        self._sweep_tick_timer = QTimer(self)               # 몇 회차인지 안내
        self._sweep_tick_timer.timeout.connect(self._sweep_tick)
        self._sweep_pass_shown = 0

        self.list.currentRowChanged.connect(self._on_list_row)
        self.level_cb.currentTextChanged.connect(self._on_level)
        self.chk_music.toggled.connect(lambda _: self._round())
        self.btn_seal.clicked.connect(self._seal_start)
        self.btn_sweep.clicked.connect(self._sweep_start)
        self.btn_peak.clicked.connect(lambda: self._sweep_mark("peak"))
        self.btn_notch.clicked.connect(lambda: self._sweep_mark("notch"))
        self.btn_sweep_reset.clicked.connect(self._sweep_reset)
        self.btn_bal_reset.clicked.connect(self._bal_reset)
        self.btn_bal_prev.clicked.connect(lambda: self._bal_move(-1))
        self.btn_bal_next.clicked.connect(lambda: self._bal_move(+1))
        self.btn_bal_play.clicked.connect(lambda: self._bal_play())
        self.bal_slider.valueChanged.connect(self._bal_changed)
        self.bal_mode_cb.currentIndexChanged.connect(self._bal_mode_changed)
        self.btn_undo.clicked.connect(self._undo)
        self.btn_prev.clicked.connect(self._prev_step)
        self.btn_restart.clicked.connect(self._restart_selected)
        self.btn_skip.clicked.connect(self._skip)
        self.btn_reset_all.clicked.connect(lambda: self._reset_all())
        self.btn_pass2.clicked.connect(self._start_pass2)
        self.btn_end1.clicked.connect(self._end_after_pass1)
        self.btn_a.clicked.connect(lambda: self._listen(0))
        self.btn_b.clicked.connect(lambda: self._listen(1))
        self.btn_pick_a.clicked.connect(lambda: self._pick("A"))
        self.btn_pick_b.clicked.connect(lambda: self._pick("B"))
        self.btn_same.clicked.connect(lambda: self._pick("same"))
        self.btn_confirm.clicked.connect(self._confirm)
        QShortcut(QKeySequence("1"), self, activated=lambda: self._listen(0))
        QShortcut(QKeySequence("2"), self, activated=lambda: self._listen(1))
        QShortcut(QKeySequence("Ctrl+Z"), self, activated=self._undo)
        self.sc_peak = QShortcut(QKeySequence("Space"), self, activated=lambda: self._sweep_mark("peak"))
        self.sc_notch = QShortcut(QKeySequence("N"), self, activated=lambda: self._sweep_mark("notch"))

        state.subscribe(self._on_state)
        self.pb.listeners.append(self._on_owner)
        self._on_level(self.level_cb.currentText())
        self._fill_list()
        self._set_round_ui(False)
        self._set_seal_buttons(None)
        self._set_sweep_ui(False)
        self._show_pass_buttons(False)
        self._sync_balance()
        self._update_fit_note()

    # ================= 공통 =================
    def _st(self, i: int):
        """i 번째 단계 (공진 위치 찾기로 옮겼으면 옮긴 위치)."""
        return self.state.ear.step(CAL_STEPS[i])

    def _steps(self):
        return [self._st(i) for i in range(len(CAL_STEPS))]

    def _active(self, i: int) -> bool:
        """i 번째 단계를 지금 할 수 있는지 (조건부 단계 — AutoEQ 컷 되돌리기 — 는 해당될 때만)."""
        return self.state.ear.active(CAL_STEPS[i])

    @property
    def repeat(self) -> bool:
        return self.chk_repeat.isChecked()

    def _ref_spl(self) -> float:
        return self.pb.listen_spl - REF_BELOW_LISTEN_DB

    def _update_fit_note(self):
        note = FIT_NOTE.get(self.state.kind, FIT_NOTE["IEM"])
        if self.state.ear_off:
            note = ("⚠ 지금 타겟은 '개인화 빼기'로 되어 있어서 여기서 맞춘 고역 개인화는 저장 EQ 에 안 들어가요 "
                    "(좌우 밸런스는 들어가요). 다시 쓰려면 '1. EQ (기기 보정)' 탭에서 체크를 푸세요.\n" + note)
        self.fit_lb.setText(note)

    def _fit_notice(self):
        """처음 단계를 시작할 때 한 번: 착용 주의."""
        if self._fit_noted:
            return
        self._fit_noted = True
        QMessageBox.information(self, "착용 확인", FIT_NOTE.get(self.state.kind, FIT_NOTE["IEM"])
                                + "\n\n아직 안 했다면 위의 '씰 확인'을 먼저 한 번 해 보세요.")

    def _interrupt(self):
        """다른 소리(씰·스윕·밸런스·완료 단계)를 틀면 비교 소리가 아님."""
        self._round_live = False
        self.slots = None
        self.btn_a.setChecked(False)
        self.btn_b.setChecked(False)

    # ================= 목록 =================
    def _value_text(self, st) -> str | None:
        if st.key not in self.finished and not (st.dest == "ear" and st.key in self.state.ear.gains):
            return None
        v = self.state.current_step_value(st)
        txt = f"{v:+.1f} dB"
        if st.dest == "ear":
            ap = self.state.ear.applied(st.key, self.state.treble_rel())
            if abs(ap - v) >= 0.05:
                txt += f" (적용 {ap:+.1f})"
        return txt

    def _fill_list(self):
        cur = self.list.currentRow()
        self._list_guard = True
        self.list.clear()
        steps = self._steps()
        for i, st in enumerate(steps):
            sc = self.stairs.get(st.key)
            if i == self.idx and self.sc is not None:
                mark = "▶ "
            elif sc is not None and not sc.done:
                mark = "… "
            else:
                mark = "   "
            if not self._active(i):
                it = QListWidgetItem(f"   {i + 1}. {st.title:<14}  —  해당 없음 (스윕으로 피크가 옮겨 갔을 때만)")
                it.setForeground(QBrush(QColor(theme.TEXT3)))
                self.list.addItem(it)
                continue
            val = self._value_text(st)
            unit = "타겟 기준 " if st.dest in ("bass", "treble") else ""
            tags = []
            if st.key in self.state.ear_uncertain:
                tags.append("? 두 번 결과가 달라 보수적으로 적용")
            elif val is not None and self.repeat and len(self.trials.get(st.key, {})) == 1:
                tags.append("1바퀴")
            if st.rough:
                tags.append("러프")
            it = QListWidgetItem(f"{mark}{i + 1}. {st.title:<14}  " + ("—" if val is None else unit + val)
                                 + ("  " + " · ".join(tags) if tags else ""))
            if st.key in self.state.ear_uncertain:
                it.setForeground(QBrush(QColor(theme.ORANGE)))
            elif val is not None:
                it.setForeground(QBrush(QColor(theme.GREEN)))
            self.list.addItem(it)
        if cur >= 0:
            self.list.setCurrentRow(cur)
        self._list_guard = False

    def _select_row(self, row: int):
        self._list_guard = True
        self.list.setCurrentRow(row)
        self._list_guard = False

    def _on_state(self, what):
        if what in ("all", "target"):
            # 타겟·프로필이 바뀌면 진행 중이던 비교는 옛 기준이라 버림 (값은 ear.gains 에 남아 있음)
            busy = self.sc is not None or self.between or (self.pb.owner is self)
            self.stairs.clear()
            self.trials.clear()
            self.pass_no, self.between = 1, False
            self.done_keys = set()
            self.finished = {k for k in self.finished if k in self.state.ear.gains}
            self.idx = -1
            self._interrupt()
            self._set_round_ui(False)
            self._show_pass_buttons(False)
            self._select_row(-1)              # 같은 줄을 다시 눌러도 시작되게
            if self._sweep_on:
                self._sweep_timer.stop()
                self._sweep_on = False
                self._set_sweep_ui(False)
            if busy:
                if self.pb.owner is self:
                    self.pb.stop()
                self.title_lb.setText("타겟이 바뀌어서 진행 중이던 비교를 멈췄어요. 왼쪽에서 단계를 다시 골라 주세요.")
                for lb in (self.hint_lb, self.range_lb, self.round_lb):
                    lb.setText("")
            self._update_fit_note()
            if what == "all":
                self.seal_lb.setText("")
                self._set_seal_buttons(None)
                self._show_sweep_result()
                self._sync_balance()
        if self.state.fill_version != self._fill_seen:
            self._fill_seen = self.state.fill_version
            self._drop_fill_progress()
        if what == "ear":
            self._update_fit_note()
        if what in ("all", "ear", "target", "pref_live", "tilt", "fit"):
            self._fill_list()

    def _drop_fill_progress(self):
        """되돌리기 후보(자리·상한)가 바뀜 → 그 단계의 진행 중 비교·바퀴 기록은 옛 기준이라 버림."""
        for st in CAL_STEPS:
            if not st.optional:
                continue
            was_running = self.sc is not None and CAL_STEPS[self.idx].key == st.key
            self.stairs.pop(st.key, None)
            self.trials.pop(st.key, None)
            self.done_keys.discard(st.key)
            if st.key not in self.state.ear.gains:
                self.finished.discard(st.key)
            if was_running:
                self._interrupt()
                self._set_round_ui(False)
                if self.pb.owner is self:
                    self.pb.stop()
                self.title_lb.setText("AutoEQ 보정이 바뀌어서 'AutoEQ 컷 되돌리기' 비교를 멈췄어요. 목록에서 다시 골라 주세요.")

    def _on_owner(self, owner):
        if owner is not self:
            self._interrupt()
            if self.sc is None:
                self._set_round_ui(False)
            if self._sweep_on:
                self._sweep_timer.stop()
                self._sweep_on = False
                self._set_sweep_ui(False)
                self.sweep_lb.setText("스윕이 멈췄어요. 다시 하려면 '스윕 시작'.")
            self._bal_key = None

    def _on_level(self, text: str):
        self.pb.listen_spl = LISTEN_LEVELS.get(text, 75.0)
        if self.sc is not None and self._round_live and (CAL_STEPS[self.idx].match == "equal" or CAL_STEPS[self.idx].band):
            self._round()

    def _on_list_row(self, row: int):
        if self._list_guard or row < 0 or row >= len(CAL_STEPS) or row == self.idx:
            return
        if not self._active(row):
            self._flash("이 단계는 스윕으로 피크가 옮겨 가서 원래 자리에 AutoEQ 컷이 남았을 때만 해요", theme.BLUE)
            self._select_row(-1)
            return
        st = self._st(row)
        sc = self.stairs.get(st.key)
        if sc is not None and not sc.done:
            self._start(row, fresh=False)
            self._flash(f"'{st.title}' 하던 데서 이어서 해요", theme.BLUE)
        elif self._value_text(st) is not None:
            self._show_done(row)
        else:
            self._start(row, fresh=True)

    # ================= 진행 =================
    @property
    def sc(self):
        if 0 <= self.idx < len(CAL_STEPS):
            sc = self.stairs.get(CAL_STEPS[self.idx].key)
            if sc is not None and not sc.done:
                return sc
        return None

    def _warn_no_fit(self) -> bool:
        if self.state.device_fit or self._warned:
            return True
        self._warned = True
        r = QMessageBox.question(self, "기기 보정 없음",
                                 "EQ 화면의 AutoEQ를 안 한 상태예요. 기기 보정 없이 진행하면 결과가 기기 특성에 끌려가요.\n"
                                 "그래도 진행할까요?")
        return r == QMessageBox.StandardButton.Yes

    def _source(self, st):
        if st.music and self.chk_music.isChecked() and self.get_music:
            m = self.get_music()
            if m is not None and m[1] is not None:
                return m
        return st.signal, load_signal(st.signal)

    def _start(self, row: int, fresh: bool = True):
        if not self._warn_no_fit():
            return
        self._fit_notice()
        self.idx = row
        st = self._st(row)
        if fresh or st.key not in self.stairs:
            lo, hi, by_bounds = self.state.step_range(st)
            cur = self.state.current_step_value(st)
            self.ranges[st.key] = (lo, hi, by_bounds)
            if st.band:
                # 1바퀴는 예측값(0)에서, 2바퀴는 무작위 위치에서 시작 (앞 결과·시작점에 끌려가지 않게)
                start = self._rng.choice(PASS2_STARTS) if self.pass_no == 2 else 0.0
                self.stairs[st.key] = BandStaircase(steps=st.steps, start=start)
            else:
                self.stairs[st.key] = Staircase(lo, hi, start=min(max(cur, lo), hi), steps=st.steps)
        self._set_mode(bool(st.band))
        lo, hi, by_bounds = self.ranges[st.key]
        unit = "타겟 기준 " if st.dest in ("bass", "treble") else ""
        lap = f"   ·  {self.pass_no}/2바퀴" if self.repeat else ""
        self.title_lb.setText(f"{row + 1}/{len(CAL_STEPS)}. {st.title}{lap}")
        self.hint_lb.setText(f"고르는 기준: {st.hint}")
        if st.rough:
            note = "  (고정 범위, 2dB 간격으로 러프하게)"
        elif st.optional:
            note = "  (올리기만 — 최대 AutoEQ 가 깎은 만큼, 그 이상은 못 올려서 새 피크는 안 생김)"
        elif st.dest == "ear":
            note = "  (고정 범위)"
        else:
            note = "  (Harman 2025 연구 범위 안으로)" if by_bounds else "  (기본 범위)"
        self.range_lb.setText(f"조절 범위: {unit}{lo:+.1f} ~ {hi:+.1f} dB" + note)
        self._select_row(row)
        self._fill_list()
        self._round()

    def _show_done(self, row: int):
        st = self._st(row)
        self.idx = row
        self.title_lb.setText(f"{row + 1}/{len(CAL_STEPS)}. {st.title} — 완료 ({self._value_text(st)})")
        self.range_lb.setText("")
        self.round_lb.setText("")
        self._interrupt()
        self._set_round_ui(False)
        self._set_mode(False)
        if st.band:
            # 비교 때와 같은 앞(기준)·뒤(테스트) 노이즈를, 이 단계 값까지 들어간 지금 EQ 로.
            # 맞춘 값이 맞으면 두 소리가 같은 크기로 들려요.
            self.hint_lb.setText("지금 값이 적용된 상태의 비교 소리예요. 앞·뒤가 비슷한 크기면 잘 맞은 거예요. "
                                 "다시 테스트하려면 '⟳ 이 단계 다시 하기'.")
            off = predicted_offset_db(self.state.field_curve(st, reference=True), st.band, self._ref_spl(), st.ref)
            self.pb.set_source(f"band:{st.key}:{off:.2f}", pair_signal(st.band, off, st.ref), restart=True)
        else:
            self.hint_lb.setText("지금 값이 적용된 소리예요. 다시 테스트하려면 '⟳ 이 단계 다시 하기'.")
            key, x = self._source(st)
            self.pb.set_source(key, x)
        self.pb.play_chain(self, self.state.sos(), match=False)
        self._fill_list()

    def _round(self):
        sc = self.sc
        if sc is None:
            return
        st = self._st(self.idx)
        if st.band:
            self._round_band(st, sc)
            return
        if st.dest == "ear":
            # 합계 제한까지 적용된 실제 결과로 비교 (들은 소리 = 적용될 소리)
            _, ea = self.state.step_candidate(st, sc.value_a)
            _, eb = self.state.step_candidate(st, sc.value_b)
            sos_a = self.state.sos(ear=ea)
            sos_b = self.state.sos(ear=eb)
        else:
            pa, _ = self.state.step_candidate(st, sc.value_a)
            pb_, _ = self.state.step_candidate(st, sc.value_b)
            sos_a = self.state.sos(pref=pa)
            sos_b = self.state.sos(pref=pb_)
        key, x = self._source(st)
        self.pb.set_source(key, x)
        self.slots = self.pb.play_ab(self, sos_a, sos_b, start="A", match=st.match)
        self._round_live = self.slots is not None
        self.round_lb.setText(f"비교 {sc.rounds + 1}번째    (A/B 차이 {sc.step:g} dB)")
        self.btn_a.setChecked(True)
        self._set_round_ui(self.slots is not None)
        self.btn_undo.setEnabled(sc.can_undo() or self._prev_with_history() is not None)
        self.btn_prev.setEnabled(self.idx > 0)

    def _round_band(self, st, sc):
        """기준 노이즈와 테스트 노이즈를 번갈아. 테스트 레벨 = 평균 귀 예측값 + x."""
        p0, e0 = self.state.band_base(st)
        sos = self.state.sos(pref=p0, ear=e0)
        # 레벨은 '기준 상태'에서 같은 크기가 되게 맞추고, 재생은 실제 EQ 로
        off = predicted_offset_db(self.state.field_curve(st, reference=True), st.band, self._ref_spl(), st.ref) + sc.x
        key = f"band:{st.key}:{off:.2f}"
        self.pb.set_source(key, pair_signal(st.band, off, st.ref), restart=True)
        self.slots = None
        self.pb.play_chain(self, sos, match=False)
        self._round_live = True
        self.round_lb.setText(f"비교 {sc.rounds + 1}번째    (간격 {sc.step:g} dB)")
        self._set_round_ui(True)
        self.btn_undo.setEnabled(sc.can_undo() or self._prev_with_history() is not None)
        self.btn_prev.setEnabled(self.idx > 0)

    def _set_mode(self, band: bool):
        """대역 노이즈 크기 비교 ↔ A/B 선택: 버튼 문구와 듣기 버튼."""
        self._band_mode = band
        if band:
            self.btn_pick_a.setText("뒤 소리가 더 커요")
            self.btn_pick_b.setText("앞 소리(기준)가 더 커요")
            self.btn_same.setText("비슷해요")
        else:
            self.btn_pick_a.setText("A가 더 좋아요")
            self.btn_pick_b.setText("B가 더 좋아요")
            self.btn_same.setText("차이 없음")
        self.btn_a.setVisible(not band)
        self.btn_b.setVisible(not band)

    # ---------- 결과 (2바퀴 평균) ----------
    def combined_x(self, key: str) -> tuple[float, bool]:
        """
        크기 비교 결과들 → (쓸 값, 불확실).
        두 번이 2dB 넘게 다르면 불확실: 방향이 다르면 0 (건드리지 않음), 같은 방향이면 둘 중 작은 쪽
        (두 번 다 '최소한 이만큼은 필요'하다고 한 값). 아니면 평균.
        """
        xs = list(self.trials.get(key, {}).values())
        if not xs:
            return 0.0, False
        if len(xs) >= 2 and max(xs) - min(xs) > UNCERTAIN_DB + 1e-9:
            if min(xs) < 0 < max(xs):
                return 0.0, True
            return float(min(xs, key=abs)), True
        return float(np.mean(xs)), False

    def _gain_from_trials(self, st) -> float:
        x, unc = self.combined_x(st.key)
        (self.state.ear_uncertain.add if unc else self.state.ear_uncertain.discard)(st.key)
        lo, hi, _ = self.ranges.get(st.key, self.state.step_range(st))
        g = self.state.band_gain(st, x, (lo, hi))
        if st.rough:
            g = float(np.clip(round(g), lo, hi))      # 러프: 1dB 단위
        return g

    def _flash(self, text: str, color: str = theme.GREEN):
        self.flash_lb.setText(text)
        self.flash_lb.setStyleSheet(f"color: {color}; font-weight: 600;")
        self._flash_timer.start()

    def _listen(self, which: int):
        if self._band_mode or not self.slots or self.pb.owner is not self:
            return
        self.pb.select(self.slots[which])
        (self.btn_a if which == 0 else self.btn_b).setChecked(True)

    def _replay_if_needed(self) -> bool:
        """비교 소리가 아닌 걸 듣고 있었으면 다시 틀고 True (그 선택은 안 셈)."""
        if self.sc is not None and not self._round_live:
            self._round()
            self._flash("비교 소리를 다시 틀었어요 — 듣고 골라 주세요", theme.BLUE)
            return True
        return False

    def _pick(self, which: str):
        sc = self.sc
        if sc is None or self._replay_if_needed():
            return
        st = self._st(self.idx)
        if st.band:
            sc.choose({"A": "high", "B": "low"}.get(which, which))
        else:
            sc.choose(which)
        if sc.done:
            self._finish_step(st, sc)
        else:
            if st.band:
                self._flash("✔ 다음 비교")
            else:
                self._flash(f"✔ {PICK_LABEL[which]} → 다음 비교 (A부터 다시 재생)")
            self._round()

    def _confirm(self):
        sc = self.sc
        if sc is None or self._replay_if_needed():
            return
        sc.finish()
        self._finish_step(self._st(self.idx), sc)

    def _finish_step(self, st, sc):
        if st.band:
            self.trials.setdefault(st.key, {})[self.pass_no] = sc.result
            value = self._gain_from_trials(st)
        else:
            value = sc.result
        self._apply_done(st, value)

    def _apply_done(self, st, value: float):
        value = self.state.apply_step(st, value)          # 이웃 단계 차이 제한까지 적용된 값
        self.done_keys.add(st.key)
        self.finished.add(st.key)
        nxt = self._next_index()
        if nxt is None:
            self._pass_end()
        else:
            sc = self.stairs.get(CAL_STEPS[nxt].key)
            self._start(nxt, fresh=not (sc is not None and not sc.done))
        unit = "타겟 기준 " if st.dest in ("bass", "treble") else ""
        extra = "  (두 번 결과가 달라 방향이 다르면 0, 같으면 작은 쪽)" if st.key in self.state.ear_uncertain else ""
        if st.key == "air" and value > AIR_PREAMP_NOTE_DB:
            extra += (f"  · 초고역을 많이 올려서 프리앰프가 그만큼 낮아져요 (전체 소리가 작아짐 — 볼륨으로 올려 주세요)")
        self._flash(f"✔ {st.title}: {unit}{value:+.1f} dB{extra}", theme.ORANGE if extra else theme.GREEN)

    def _next_index(self) -> int | None:
        for i in range(self.idx + 1, len(CAL_STEPS)):
            if not self._active(i):
                continue
            key = CAL_STEPS[i].key
            sc = self.stairs.get(key)
            if key not in self.done_keys or (sc is not None and not sc.done):
                return i
        return next((j for j, s in enumerate(CAL_STEPS) if s.key not in self.done_keys and self._active(j)), None)

    def _pass_end(self):
        """한 바퀴가 끝남: 2바퀴가 필요하면 다시 착용 안내, 아니면 완료."""
        self.pb.stop()
        self.idx = len(CAL_STEPS)
        self.range_lb.setText("")
        self.round_lb.setText("")
        self._set_round_ui(False)
        self._select_row(-1)                  # 끝난 단계를 눌러 다시 들어 볼 수 있게
        need2 = (self.repeat and self.pass_no == 1
                 and any(1 in self.trials.get(st.key, {}) for st in CAL_STEPS))
        if need2:
            self.between = True
            self.title_lb.setText("1바퀴 끝 — 이제 다시 착용해 주세요")
            what = "팁을 뺐다가 다시 끼워" if self.state.kind == "IEM" else "헤드폰을 벗었다가 다시 써"
            self.hint_lb.setText(f"{what} 주세요. 같은 단계를 한 번 더 해서 두 결과를 평균내요 (한 번 끼운 상태에만 맞춰지지 않게). "
                                 "두 번째는 시작 위치가 무작위라 앞 결과에 끌려가지 않아요. 초고역도 한 번 더 해요 (2dB 간격 그대로).")
            self._show_pass_buttons(True)
        else:
            self._complete()
        self._fill_list()

    def _complete(self):
        self.between = False
        self._show_pass_buttons(False)
        self.title_lb.setText("개인화 완료")
        unc = [st.title for st in self._steps() if st.key in self.state.ear_uncertain]
        txt = "EQ 화면이나 내보내기 탭에서 결과를 확인하세요."
        if unc:
            txt += (f" 불확실: {', '.join(unc)} — 두 번 결과가 2dB 넘게 달라서, 방향이 다르면 안 건드리고 같으면 작은 쪽만 적용했어요. "
                    "착용을 다시 확인하고 '⟳ 이 단계 다시 하기'로 한 번 더 해 보세요.")
        self.hint_lb.setText(txt)

    def _start_pass2(self):
        if not self.between:
            return
        self.between = False
        self._show_pass_buttons(False)
        self.pass_no = 2
        self.stairs.clear()
        # 1바퀴에 크기 비교를 한 단계만 (건너뛴 단계는 제외). 초고역(러프)도 다시 끼운 상태로 한 번 더
        self.done_keys = {st.key for st in CAL_STEPS if 1 not in self.trials.get(st.key, {})}
        nxt = next((i for i, st in enumerate(CAL_STEPS) if st.key not in self.done_keys and self._active(i)), None)
        if nxt is None:
            self._complete()
            return
        self.idx = -1
        self._start(nxt, fresh=True)

    def _end_after_pass1(self):
        if self.between:
            self._complete()
            self._fill_list()

    def _show_pass_buttons(self, on: bool):
        self.btn_pass2.setVisible(on)
        self.btn_end1.setVisible(on)
        self.btn_pass2.setEnabled(on)
        self.btn_end1.setEnabled(on)

    def _prev_with_history(self) -> int | None:
        for i in range(min(self.idx, len(CAL_STEPS)) - 1, -1, -1):
            sc = self.stairs.get(CAL_STEPS[i].key)
            if sc is not None and sc.can_undo():
                return i
        return None

    def _undo(self):
        sc = self.sc
        if sc is not None and sc.can_undo():
            sc.undo()
            self._flash("↶ 직전 선택을 취소했어요", theme.ORANGE)
            self._round()
            return
        prev = self._prev_with_history()
        if prev is None:
            return
        st = CAL_STEPS[prev]
        self.stairs[st.key].undo()
        self.done_keys.discard(st.key)
        self._start(prev, fresh=False)
        self._flash(f"↶ '{self._st(prev).title}' 마지막 비교로 돌아왔어요", theme.ORANGE)

    def _prev_step(self):
        target = min(self.idx, len(CAL_STEPS)) - 1
        while target >= 0 and not self._active(target):
            target -= 1
        if target >= 0:
            self._start(target, fresh=True)

    def _restart_selected(self):
        row = self.list.currentRow()
        if 0 <= row < len(CAL_STEPS) and self._active(row):
            self._start(row, fresh=True)

    def _skip(self):
        row = self.idx if self.sc is not None else self.list.currentRow()
        if not 0 <= row < len(CAL_STEPS) or not self._active(row):
            return
        self.idx = row
        st = self._st(row)
        sc = self.stairs.get(st.key)
        if sc is not None:
            sc.done = True                       # 건너뛴 단계는 '진행 중'으로 남지 않게
        self._apply_done(st, self.state.current_step_value(st))

    def _reset_all(self, ask: bool = True):
        """개인화 단계 값만 초기화 (예전엔 취향·틸트까지 같이 돌려서 취향 탭 결과가 사라졌음)."""
        if ask and (self.state.ear.gains or self.trials):
            r = QMessageBox.question(self, "개인화 초기화",
                                     "개인화 단계 값을 모두 지울까요?\n(취향·기기 보정·공진 위치·좌우 밸런스는 그대로예요)")
            if r != QMessageBox.StandardButton.Yes:
                return
        self.state.ear.gains.clear()
        self.state.ear_uncertain.clear()
        self.stairs.clear()
        self.trials.clear()
        self.done_keys.clear()
        self.finished.clear()
        self.pass_no, self.between = 1, False
        self._show_pass_buttons(False)
        self.idx = -1
        self._select_row(-1)
        self.state.notify("ear")
        self.pb.stop()
        self.title_lb.setText("초기화했어요. 왼쪽에서 단계를 고르면 시작해요. (공진 위치·좌우 밸런스는 그대로)")
        for lb in (self.hint_lb, self.range_lb, self.round_lb):
            lb.setText("")

    def _set_round_ui(self, on: bool):
        for b in (self.btn_a, self.btn_b, self.btn_pick_a, self.btn_pick_b, self.btn_same, self.btn_confirm):
            b.setEnabled(on)

    # ================= 씰 확인 =================
    def _seal_offset(self) -> float:
        """60Hz 노이즈를 500Hz 기준보다 몇 dB 크게 틀어야 평균 귀(씰 정상)에 같은 크기인지."""
        return predicted_offset_db(self.state.field_for(), SEAL_FC, self._ref_spl(), SEAL_REF)

    def _set_seal_buttons(self, labels):
        for i, b in enumerate(self.seal_btns):
            t = labels[i] if labels and i < len(labels) else ""
            b.setText(t)
            b.setVisible(bool(t))
            b.setEnabled(bool(t))

    def _seal_start(self):
        self._interrupt()
        self._seal_stage, self._seal_res = "side", {}
        x = pulse_signal(SEAL_FC, SEAL_DBFS + self._seal_offset())
        self.pb.set_source("seal:side", x, restart=True)
        self.pb.play_chain(self, self.state.sos(), match=False)
        self.seal_q.setText("① 저음(60Hz) 노이즈가 어디서 들려요?")
        self.seal_lb.setText("")
        self._set_seal_buttons(["왼쪽으로 쏠려요", "가운데", "오른쪽으로 쏠려요"])

    def _seal_pair(self, extra_db: float):
        off = self._seal_offset() + extra_db
        x = pair_signal(SEAL_FC, off, SEAL_REF, ref_dbfs=SEAL_DBFS)
        self.pb.set_source(f"seal:pair:{off:.2f}", x, restart=True)
        self.pb.play_chain(self, self.state.sos(), match=False)

    def _seal_answer(self, i: int):
        stage = self._seal_stage
        if stage == "side":
            self._seal_res["side"] = ("L", "C", "R")[i]
            self._seal_stage = "amount"
            self._seal_pair(0.0)
            self.seal_q.setText("② 앞(500Hz)과 뒤(60Hz 저음) 중 어느 쪽이 커요? 평균 귀라면 같은 크기예요.")
            self._set_seal_buttons(["저음이 비슷하거나 더 커요", "저음이 작아요", "저음이 거의 안 들려요"])
        elif stage == "amount":
            if i == 1:
                self._seal_stage = "amount2"
                self._seal_pair(6.0)
                self.seal_q.setText("③ 저음을 6dB 올렸어요. 이제는요?")
                self._set_seal_buttons(["비슷하거나 더 커요", "그래도 작아요"])
                return
            self._seal_res["leak"] = i == 2
            self._seal_report()
        elif stage == "amount2":
            self._seal_res["leak"] = i == 1
            self._seal_res["weak"] = i == 0
            self._seal_report()

    def _seal_report(self):
        self._seal_stage = None
        self._set_seal_buttons(None)
        if self.pb.owner is self:
            self.pb.stop()
        r = self._seal_res
        item = "팁" if self.state.kind == "IEM" else "패드"
        msgs = []
        if r.get("side") in ("L", "R"):
            leak_side = "오른쪽" if r["side"] == "L" else "왼쪽"          # 새는 쪽 저음이 약해서 반대로 쏠림
            obj = "팁을 다시 끼워" if item == "팁" else "패드를 다시 맞춰"
            msgs.append(f"{leak_side}이 새는 것 같아요 — {leak_side} {obj} 주세요.")
        if r.get("leak"):
            if item == "팁":
                fix = ("팁을 더 깊게 다시 끼우거나 한 치수 큰 팁(폼 팁도 좋아요)으로 바꿔 보세요.")
            else:
                fix = ("패드가 귀를 다 덮게 다시 써 보세요. 안경 다리·머리카락이 패드 밑에 끼면 저음이 크게 빠지고, "
                       "패드가 납작하게 닳았으면 새 패드가 제일 효과적이에요.")
            msgs.append(f"저음이 6dB 넘게 빠져요 — 씰이 새는 것 같아요. {fix}")
            msgs.append("고쳐도 부족하면 EQ 로 메우기보다 '3. 취향' 탭에서 저음을 올리세요 "
                        "(새는 상태에 맞춰 EQ 를 만들면 제대로 썼을 때 저음이 과해져요).")
        elif r.get("weak"):
            msgs.append("저음이 살짝 약하지만 괜찮은 범위예요 (크기 비교 오차 안).")
        if msgs:
            self.seal_lb.setText("⚠ " + " ".join(msgs) + " 고친 뒤 '씰 확인 시작'을 다시 눌러 보세요.")
            self.seal_lb.setStyleSheet(f"color: {theme.RED}; font-weight: 600;")
        else:
            self.seal_lb.setText("✔ 씰 정상이에요.")
            self.seal_lb.setStyleSheet(f"color: {theme.GREEN}; font-weight: 600;")
        self.seal_q.setText("EQ 는 안 바꿔요 (저역은 크기 비교 오차가 커서 경고만).")

    # 예전 이름 (테스트·외부 호출 호환)
    _seal = _seal_start

    # ================= 공진 위치 찾기 (스윕) =================
    def _set_sweep_ui(self, on: bool):
        self.btn_peak.setEnabled(on)
        self.btn_notch.setEnabled(on)
        self.btn_sweep.setText("■ 스윕 멈춤" if on else "스윕 시작")
        self.sc_peak.setEnabled(on)
        self.sc_notch.setEnabled(on)

    def _sweep_start(self):
        if self._sweep_on:                          # 멈춤
            self._sweep_timer.stop()
            self._sweep_on = False
            self._set_sweep_ui(False)
            if self.pb.owner is self:
                self.pb.stop()
            self.sweep_lb.setText("스윕을 멈췄어요. 표시한 건 버렸어요.")
            return
        if not self._warn_no_fit():
            return
        self._fit_notice()
        self._interrupt()
        ear0 = self.state.ear_without_peaks()
        fld = self.state.field_for(ear=ear0)
        ref = self._ref_spl()

        def level(fs):
            return [REF_DBFS + predicted_offset_db(fld, float(f), ref, 1000.0) for f in fs]

        self._sweep_n += 1
        self.pb.set_source(f"sweep:{self._sweep_n}", sweep.sweep_signal(level), restart=True)
        self.pb.play_chain(self, self.state.sos(ear=ear0), match=False)
        self._marks = []
        self._sweep_on = True
        self._set_sweep_ui(True)
        self._sweep_pass_shown = 0
        self._sweep_tick()
        self._sweep_tick_timer.start(500)
        self._sweep_timer.start(int(sweep.total_s() * 1000))

    def _sweep_tick(self):
        """지금 몇 회차인지 안내 (회차가 바뀔 때만 글자를 바꿈)."""
        if not self._sweep_on:
            self._sweep_tick_timer.stop()
            return
        p = sweep.pass_at(self.pb.engine.position_sec if self.pb.owner is self else 0.0)
        if p != self._sweep_pass_shown:
            self._sweep_pass_shown = p
            self.sweep_lb.setText(
                f"{p}/{sweep.PASSES}회차 — {sweep.SWEEP_LO / 1000:g}k 에서 {sweep.SWEEP_HI / 1000:g}k 로 올라가요. "
                "소리가 갑자기 커지거나 쏘면 '튀어요'(Space), 갑자기 작아지면 '꺼져요'(N). "
                f"{sweep.PASSES}번 모두 같은 곳에서 눌러 주세요 ({sweep.VOTE_MIN}번 이상 같은 곳만 써요).")

    def _sweep_mark(self, kind: str):
        if not self._sweep_on or self.pb.owner is not self:
            return
        r = sweep.freq_at(self.pb.engine.position_sec)
        if r is None:
            return
        self._marks.append((kind, r[0], r[1]))
        self._flash(f"{'튐' if kind == 'peak' else '골'} {r[1] / 1000:.1f}kHz ({r[0]}/{sweep.PASSES}회차)", theme.BLUE)

    def _sweep_done(self):
        if not self._sweep_on:
            return
        self._sweep_on = False
        self._sweep_tick_timer.stop()
        self._set_sweep_ui(False)
        if self.pb.owner is self:
            self.pb.stop()
        self.apply_sweep(self._marks)

    def _sweep_reset(self):
        self.apply_sweep([])
        self.sweep_lb.setText("6k·8k·10k 단계를 원래 위치로 돌렸어요.")

    def apply_sweep(self, marks: list[tuple[str, int, float]]):
        """표시들(종류, 회차, 주파수) → 6k·8k·10k 단계 위치 옮기기 + 골 기록. 옮긴 단계는 값을 지움."""
        peaks = sweep.estimate([(d, f) for k, d, f in marks if k == "peak"])
        notches = sweep.estimate([(d, f) for k, d, f in marks if k == "notch"])
        movable = [st for st in CAL_STEPS if st.movable]
        new = sweep.assign(peaks, [(st.key, st.fc) for st in movable])
        ear = self.state.ear
        changed = [st for st in movable if abs(ear.fc.get(st.key, st.fc) - new.get(st.key, st.fc)) >= 1]
        ear.fc = new
        for st in changed:
            ear.gains.pop(st.key, None)
            self.state.ear_uncertain.discard(st.key)
            self.trials.pop(st.key, None)
            self.stairs.pop(st.key, None)
            self.done_keys.discard(st.key)
            self.finished.discard(st.key)
        self.state.ear_notches = notches
        self.state.refresh_fill()                         # 옮긴 위치로 'AutoEQ 컷 되돌리기' 후보 다시 찾기
        self._show_sweep_result(peaks, changed)
        self.state.notify("ear")

    def _show_sweep_result(self, peaks=None, changed=()):
        ear = self.state.ear
        moved = [f"{st.key} → {ear.fc[st.key] / 1000:.1f}kHz" for st in CAL_STEPS if st.movable and st.key in ear.fc]
        parts = []
        if peaks is not None:
            parts.append("찾은 공진: " + (", ".join(f"{f / 1000:.1f}k" for f in peaks) if peaks else "없음"))
        parts.append("단계 위치: " + (", ".join(moved) if moved else "기본 (6k·8k·10k)"))
        pos = [ear.fc.get(st.key, st.fc) for st in CAL_STEPS if st.movable]
        unused = [f for f in (peaks or []) if min(abs(np.log2(f / p)) for p in pos) > 0.07]
        if unused:
            parts.append(f"안 쓴 곳: {', '.join(f'{f / 1000:.1f}k' for f in unused)} "
                         "(6k·8k·10k 와 너무 멀거나 다른 단계와 붙어서)")
        elif peaks and not moved:
            parts.append("(찾은 곳이 기본 위치와 같아요)")
        if changed:
            parts.append("옮긴 단계는 값을 지웠어요 — 다시 맞춰 주세요")
        if ear.fill is not None:
            parts.append(f"원래 측정 피크 자리({ear.fill[0] / 1000:.1f}k)에 AutoEQ 컷({-ear.fill[2]:+.1f}dB)이 남아서 "
                         "'AutoEQ 컷 되돌리기' 단계가 생겼어요 — 내 귀에서 너무 깎였으면 그만큼만 되돌려요")
        if self.state.ear_notches:
            parts.append("골(보정 안 함, 착용 깊이에 따라 움직임): "
                         + ", ".join(f"{f / 1000:.1f}k" for f in self.state.ear_notches))
        self.sweep_lb.setText(" · ".join(parts))

    # ================= 좌우 밸런스 =================
    def _bal_keys(self) -> tuple:
        return BAL_MODES[self.bal_mode_cb.currentData() or "detail"]

    def _sync_balance(self):
        """프로필이 바뀌면: 10k 값이 있으면 '자세히 + 10k', 2k·3k·6k 값이 있으면 '자세히', 처음 대역부터."""
        mode = None
        if "10k" in self.state.balance:
            mode = "detail10"
        elif any(k in self.state.balance for k in BAL_MODES["detail"] if k not in BAL_MODES["fast"]):
            mode = "detail"
        self.bal_mode_cb.blockSignals(True)
        if mode is not None:
            self.bal_mode_cb.setCurrentIndex(self.bal_mode_cb.findData(mode))
        self.bal_mode_cb.blockSignals(False)
        self.bal_idx = 0
        self._bal_show()

    def _bal_show(self):
        keys = self._bal_keys()
        self.bal_idx = min(max(self.bal_idx, 0), len(keys) - 1)
        key = keys[self.bal_idx]
        fc = dict(BAL_BANDS)[key]
        what = " (채널 전체)" if key == "1k" else ""
        self.bal_band_lb.setText(f"{self.bal_idx + 1}/{len(keys)} · {fc / 1000:g}kHz{what}")
        v = band_value(self.state.balance, key)
        self.bal_slider.blockSignals(True)
        self.bal_slider.setValue(int(round(v * 2)))
        self.bal_slider.blockSignals(False)
        self.bal_val.setText(self._bal_text(v) + ("" if key in self.state.balance else " (이어짐)"))
        self.btn_bal_prev.setEnabled(self.bal_idx > 0)
        self.btn_bal_next.setText("다음 ▶" if self.bal_idx < len(keys) - 1 else "✔ 끝")
        parts = []
        for k in keys:
            t = self._bal_text(band_value(self.state.balance, k), short=True)
            parts.append(f"{k} {t}" + ("" if k in self.state.balance else "·"))
        self.bal_sum_lb.setText("  ".join(parts) + "   (· = 아직 안 맞춤, 이웃 값 사이로 이어짐)")
        self._bal_warn()

    @staticmethod
    def _bal_text(v: float, short: bool = False) -> str:
        if abs(v) < 0.01:
            return "0" if short else "가운데"
        if short:
            return f"R{v:+.1f}" if v > 0 else f"L{-v:+.1f}"
        return f"오른쪽 +{v:.1f}" if v > 0 else f"왼쪽 +{-v:.1f}"

    def _bal_warn(self):
        big = [k for k in self._bal_keys() if abs(band_value(self.state.balance, k)) > BAL_WARN]
        if big:
            self.bal_lb.setText(f"⚠ {', '.join(big)} 좌우 차이가 {BAL_WARN:g}dB 넘어요. 착용을 다시 확인하고, "
                                "그래도 크면 청력 차이일 수 있어요 (청력 검사 추천).")
            self.bal_lb.setStyleSheet(f"color: {theme.RED};")
        else:
            self.bal_lb.setText("모노 노이즈가 정가운데서 들리게 맞추고 '다음'. 왼쪽으로 쏠리면 오른쪽(+)으로. "
                                "좌우 차이는 보통 중고역부터라 1k 다음은 2k~8k 위주예요. 큰 쪽을 깎기만 해서 클리핑은 없어요.")
            self.bal_lb.setStyleSheet(f"color: {theme.TEXT2};")

    def _bal_key_now(self) -> str:
        return self._bal_keys()[self.bal_idx]

    def _bal_refresh_sound(self):
        if self._bal_key is not None and self.pb.owner is self:
            self.pb.play_chain(self, self.state.sos(), match=False)      # 듣는 중이면 바로 반영

    def _bal_changed(self, v_int: int):
        self.state.balance[self._bal_key_now()] = v_int / 2
        self._bal_show()
        self._bal_refresh_sound()
        self.state.notify("balance")

    def _bal_move(self, step: int):
        keys = self._bal_keys()
        key = keys[self.bal_idx]
        if step > 0 and key not in self.state.balance:
            # '다음' = 이 대역은 지금 값(가운데로 들림)으로 확정
            self.state.balance[key] = self.bal_slider.value() / 2
            self.state.notify("balance")
        if step > 0 and self.bal_idx == len(keys) - 1:
            self._bal_show()
            if self.pb.owner is self and self._bal_key is not None:
                self.pb.stop()
            self._bal_key = None
            self.bal_lb.setText("✔ 좌우 밸런스 끝. 내보내기의 EqualizerAPO txt 에 Channel: L / R 로 들어가요.")
            self.bal_lb.setStyleSheet(f"color: {theme.GREEN};")
            return
        playing = self._bal_key is not None and self.pb.owner is self
        self.bal_idx += step
        self._bal_show()
        if playing:
            self._bal_play()

    def _bal_mode_changed(self, _i=None):
        # 이 방식에서 안 쓰는 대역 값은 지움 (빠르게: 2k·3k·6k·10k, 자세히: 10k) → 이웃 값 사이로 이어짐
        keys = self._bal_keys()
        drop = [k for k in self.state.balance if k not in keys]
        for k in drop:
            self.state.balance.pop(k)
        if drop:
            self.state.notify("balance")
        self.bal_idx = 0
        self._bal_show()
        self._bal_refresh_sound()

    def _bal_play(self, key: str | None = None):
        if key is not None and key in self._bal_keys():
            self.bal_idx = self._bal_keys().index(key)
            self._bal_show()
        key = self._bal_key_now()
        self._interrupt()
        fc = dict(BAL_BANDS)[key]
        lvl = REF_DBFS + predicted_offset_db(self.state.field_for(), fc, self._ref_spl(), 1000.0)
        self.pb.set_source(f"bal:{key}:{lvl:.2f}", pulse_signal(fc, lvl), restart=True)
        self.pb.play_chain(self, self.state.sos(), match=False)
        self._bal_key = key

    def _bal_reset(self):
        self.state.balance.clear()
        self.bal_idx = 0
        self._bal_show()
        self._bal_refresh_sound()
        self.state.notify("balance")
