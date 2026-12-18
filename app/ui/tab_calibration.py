"""
2단계: 개인화 — 내 귀가 더미(5128)와 다른 부분만 (취향은 3단계 탭)

- 착용 주의 + 씰 확인: 60Hz 노이즈 좌우 쏠림(한쪽 누설) + 60Hz vs 500Hz 거친 크기 비교(양쪽 누설). 경고만, EQ 에는 안 넣음
- 공진 위치 찾기 (선택): 톤 제너레이터(core/sweep.py, 4k~13k 사인) — 슬라이더로 직접 움직이며 튀는 곳·꺼지는 곳을 표시
  → 6k·8k·10k 단계 중심을 내 공진 위치로 옮김 (단계 수는 그대로)
  · 옮겨 간 뒤 원래 측정 피크 자리에 AutoEQ 컷이 남으면(내 귀엔 피크가 없는데 깎음 → 딥) 'AutoEQ 컷 되돌리기' 단계가 생김:
    같은 크기 비교로, 올리기만·최대 컷 크기까지 (calibration.fill_candidate). 해당 없으면 목록에서 건너뜀
- 이어 게인 3.5k · 6k·8k·10k 피크 · 초고역(러프): 대역 노이즈 크기 비교 (bandmatch.py) — 타겟대로 내 귀에 들리게 맞춤
  · 기본 1바퀴 (1~5 설정 — 다음 실행 때도 기억). 한 바퀴 안에서 위·아래 두 계단 결과가 2dB 넘게 다르면(흔들림) 그 단계만
    다시 착용하고 한 번 더 (갈리면 3바퀴까지). 바퀴를 늘리면 모든 단계를 다시 하고, 두 번째부터는 앞 바퀴 결과 근처(위·아래 2dB)에서 출발. 결과 = 평균.
    3바퀴면 혼자 튀는 한 번(중앙값에서 가장 먼 것)을 빼고 나머지 둘이 2dB 안이면 그 둘의 평균.
    그래도 2dB 넘게 다르면 '불확실': 방향이 다르면 0, 같은 방향이면 작은 쪽. 초고역은 러프하게(2dB 간격, 1dB 단위)
  · 바퀴를 다 돌면 검수: 단계마다 값이 적용된 비교 소리(앞·뒤가 같은 크기면 잘 맞음)를 하나씩 들려주고
    −/+ 0.5dB 로 다듬기(맞춘 값 ±3dB 안, 바뀐 소리로 다시 들려줌) / '비슷해요 — 유지' / '폐기'(이번에 맞추기 전 값으로) / '이 단계 다시 하기'(그 단계만 1바퀴부터 → 새 값으로 다시 검수)
    / '이전 검수 다시 하기'(직전 단계의 유지·폐기 결정을 취소하고 그 단계 검수로)
  · 끝나면 결과 비교표: 바퀴별 값 · 바퀴 편차 · 검수 결과 · 이전 값 → 최종 적용 값 · 그 대역 실제 소리 변화(dB).
    기록은 프로필에 저장 (state.ear_log) — 불러오면 표를 다시 보여줌
- 좌우 밸런스 (core/balance.py): 모노 노이즈가 가운데서 들리게, 한 대역씩 (자세히 1k·250·500·700·2k~8k / 자세히 + 10k / 빠르게 1k·500·4k·8k)
개인화 단계 범위는 고정. 이웃 단계 차이 6dB 제한.
"""
from __future__ import annotations

import random

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtGui import QKeySequence, QShortcut, QBrush, QColor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QPushButton, QLabel, QListWidget,
                               QListWidgetItem, QMessageBox, QGroupBox, QButtonGroup, QCheckBox, QComboBox, QSlider,
                               QTableWidget, QTableWidgetItem, QSpinBox)
from PySide6.QtCore import Qt

from ..audio.loudness import LISTEN_LEVELS
from ..audio.sources import load_signal
from ..core.balance import BAL_BANDS, BAL_MODES, BAL_LIMIT, BAL_WARN, band_value
from ..core.calibration import CAL_STEPS, Staircase, AIR_PREAMP_NOTE_DB
from ..core.bandmatch import (PairedBandStaircase, predicted_offset_db, pair_signal, pulse_signal, REF_BELOW_LISTEN_DB,
                              REF_DBFS)
from ..core import sweep
from ..core.filters import chain_response_db
from ..core import ui_prefs
from .common import hint, page_header, callout, Card, button_row, muted_label
from . import theme
from .theme import role

PICK_LABEL = {"A": "A", "B": "B", "same": "차이 없음"}
UNCERTAIN_DB = 2.0             # 결과들이 이만큼 넘게 다르면 '불확실' → 방향 다르면 0 / 같으면 작은 쪽
PASS2_STARTS = (-3.0, -2.0, 2.0, 3.0)   # 2바퀴부터 앞 결과가 없을 때만 쓰는 무작위 시작 위치
# 2바퀴부터는 앞 바퀴 결과(평균)를 가운데로 두 계단이 위·아래 2dB 에서 출발 — 정답 근처라 금방 끝남.
# 시뮬레이션(판단 잡음 1.3dB, 착용마다 ±1dB, 3바퀴): 단계당 비교 6.1 → 4.6번, 최종 오차 0.74 → 0.75dB (같음).
# 1바퀴 값을 그대로 들려주고 '비슷해요'로 넘기는 방식은 베끼기 쉬워서 안 씀 (두 계단이 양쪽에서 다시 찾음)
PASS2_START_LIM = 7.0
PASS_MIN, PASS_MAX = 1, 5      # 바퀴 수 설정 범위
DEFAULT_PASSES = 1             # 한 바퀴 + 흔들린 단계만 한 번 더 (바퀴를 늘리면 귀가 지쳐서 뒤 바퀴 값이 오히려 덜 믿을 만함)
PASSES_PREF = "cal_passes_v2"  # settings.json 에 기억 (v2: 기본이 3 → 1 바퀴로 바뀌어서 예전 값은 안 씀)
EXTRA_PASSES = 2               # 흔들리거나 갈린 단계만 더 하는 건 설정 바퀴 + 이만큼까지 (1바퀴면 3바퀴: 혼자 튄 한 번을 뺄 수 있음)
REVIEW_STEP_DB = 0.5           # 검수에서 게인 조절 단위
REVIEW_RANGE_DB = 3.0          # 검수에서 맞춘 값 ±이만큼까지만 (손으로 맞추다 한쪽으로 쏠리지 않게)
SUMMARY_MIN_DB = 0.3           # 결과 요약에 넣는 최소 변화
REVIEW_LABEL = {"keep": "✔ 유지", "drop": "✖ 폐기", "redo": "⟳ 다시 함", "auto": "✔ 자동 유지"}
# 초고역(8k 기준 vs 12.5k): 5kHz 위는 음높이 구분이 잘 안 돼서 '낮은/높은 소리'로 묻기 어려움 → 순서 고정(기준이 앞)하고
# '앞/뒤'로 물음 (러프하게 맞추는 단계라 순서 쏠림 영향은 작음). 소리도 작게 들려서 두 소리 다 이만큼 크게 (예측도 같이)
FIXED_ORDER_KEYS = {"air"}
LEVEL_UP_DB = {"air": 6.0}
NEAR_NOTE_DB = 1.0             # 결과표: 이웃 단계가 이만큼 넘게 번졌으면 '(○○ 영향)' 표시
ROUND_LEAD_S = 0.4             # 크기 비교가 바뀔 때 새 쌍 앞에 두는 쉼 (초) — 쌍 끝의 쉼(0.85초) 안에서 시작
STEP_SHORT = {"air": "초고역", "fill": "컷 되돌리기"}   # 안내 글에 쓰는 짧은 이름 (나머지는 키 그대로: 6k·8k …)
AUTO_KEEP_DB = 0.5             # 검수 생략: 이번에 바뀐 값이 이보다 작으면 들어도 구분이 어려워서 자동 유지
SEAL_FC, SEAL_REF, SEAL_DBFS = 60.0, 500.0, -42.0   # 저음은 같은 크기로 들리려면 디지털 레벨이 커서 기준을 낮게

SWEEP_SKIP_NOTE = "건너뛰어도 돼요 — 안 하면 6k·8k·10k 고정 위치로 그대로 맞춰요."
SWEEP_INTRO = (f"'톤 켜기' 뒤 슬라이더를 {sweep.SWEEP_LO / 1000:g}k ~ {sweep.SWEEP_HI / 1000:g}k 로 천천히 움직여요. "
               "평균 귀라면 어디서나 같은 크기로 들리게 맞춘 소리예요. 갑자기 커지거나 쏘는 곳에서 멈추고 ◀ ▶ 로 "
               "가장 센 자리를 맞춘 뒤 '여기 튀어요'(Space), 확 작아지는 곳은 '여기 꺼져요'(N). 다 표시하면 '적용' → "
               "찾은 곳으로 6k·8k·10k 피크 단계가 옮겨가요 (단계 수는 그대로).")

FIT_NOTE = {
    "IEM": "착용 주의 (이어폰) — 팁을 외이도에 꽉 맞게 끝까지 넣고, 좌우 같은 깊이로 끼워 주세요. "
           "헐거우면 저음이 빠지고 6~10kHz 공진 위치가 바뀌어요. 테스트 중에는 만지지 말고, '다음 바퀴 시작' 전에만 다시 끼워요.",
    "HP": "착용 주의 (헤드폰) — 패드가 귀 전체를 덮고 머리에 고르게 닿게(안경 다리·머리카락이 끼지 않게), "
          "드라이버가 귀 구멍 정면에 오게 써 주세요. 위치가 조금만 바뀌어도 3~10kHz 가 달라져요. "
          "테스트 중에는 만지지 말고, '다음 바퀴 시작' 전에만 다시 써요.",
}


def _hz_short(f: float) -> str:
    return f"{f / 1000:g}kHz" if f >= 1000 else f"{f:g}Hz"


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
        self._extra_keys: set[str] | None = None    # 설정한 바퀴 뒤 '갈린 단계만' 한 바퀴 더 할 때 그 단계들
        self._test_first = False                    # 지금 비교: 테스트 소리가 앞이면 True (순서는 매번 무작위)
        self.pass_no = 1
        self.between = False                  # 한 바퀴 끝, 다음 바퀴 시작 대기
        self._baseline: dict[str, float] | None = None   # 이번 개인화를 시작하기 전 단계 값 (결과 비교용)
        self.review: list[str] | None = None  # 검수할 단계 키 (검수 중일 때만)
        self.review_pos = 0
        self.review_result: dict[str, str] = {}   # 키 → keep / drop / redo
        self._review_redo: str | None = None      # 검수에서 '다시 하기' 중인 단계
        self._only_key: str | None = None         # 한 단계만 1바퀴부터 다시 하는 중이면 그 키
        self._review_hist: list[tuple] = []       # 검수 결정 기록 ('이전 검수 다시 하기'로 되돌림)
        self._last_before: dict[str, float] = {}  # 끝난 개인화의 '이전 값' (결과 비교표용, 프로필 기록에서도 옴)
        self._touched: set[str] = set()           # 이번 개인화에서 크기 비교를 끝낸 단계 (검수 대상)
        self._shaky: set[str] = set()             # 마지막 바퀴에서 대답이 흔들린 단계 (한 번 더 할 후보)
        self._review_center: dict[str, float] = {}   # 검수 조절 기준 (맞춘 값)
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
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.SP3)
        lay.addWidget(page_header(
            "개인화 — 내 귀에 맞추기",
            "낮은 소리와 높은 소리 중 어느 쪽이 더 큰지만 고르면 돼요 (나오는 순서는 상관없어요).  Ctrl+Z = 되돌리기",
            help_text=(
                "내 귀가 측정 더미와 다른 고역(이어 게인 3.5k·6k·8k·10k·초고역)과 좌우 밸런스만 맞춰요. "
                "저음·고음 양 같은 취향은 '3. 취향' 탭에서 해요.\n"
                "마음에 들면 언제든 '여기서 확정'. 단계마다 고정 범위(이어 게인 -6~+3, 피크 -6~+3, 초고역 -4~+4)와 "
                "흔들린 단계 한 번 더(기본 1바퀴, 검수에서 0.5dB 씩 다듬기)·고역 합계 제한·이웃 단계 차이 6dB 제한으로 지켜요.\n"
                "정확도를 위해: 기준(낮은 소리)·테스트(높은 소리) 순서를 매번 섞고(먼저 들은 쪽이 달리 들리는 경향 상쇄), 위·아래 두 방향에서 "
                "번갈아 좁혀 가요. 가끔 똑같은 소리 두 개를 내서 집중·착용 상태도 확인해요. "
                "한 바퀴 안에서 대답이 흔들렸거나 바퀴마다 2dB 넘게 갈린 단계는 그 단계만 한 바퀴 더 해요 (3바퀴까지).\n"
                "톤 켜진 동안 ←/→ = 미세 조정 · Space = 여기 튀어요 / N = 여기 꺼져요")))
        self.fit_lb = callout("")                 # 착용 주의 — 꼭 읽어야 해서 화면에 그대로
        self.fit_lb.setVisible(False)
        lay.addWidget(self.fit_lb)

        # ---------- 위: 착용 확인 · 스윕 · 좌우 밸런스 (같은 높이 카드) ----------
        top = QHBoxLayout()
        top.setSpacing(theme.SP3)
        seal = Card("① 착용 확인 (씰)", help_text="60Hz 저음 노이즈로 한쪽이 새는지, 저음이 빠지는지 봐요. "
                                                "EQ 는 안 바꾸고 경고만 해요 (저역은 크기 비교 오차가 커서).")
        self.btn_seal = QPushButton("씰 확인 시작")
        seal.body.addLayout(button_row(self.btn_seal))
        self.seal_q = hint("한쪽이 새거나 저음이 빠지는지 먼저 봐요.")
        seal.body.addWidget(self.seal_q)
        self.seal_btns = [QPushButton("") for _ in range(3)]
        for i, b in enumerate(self.seal_btns):
            b.clicked.connect(lambda _=False, i=i: self._seal_answer(i))
            seal.body.addWidget(b)                # 답이 길어서 세로로
        self.seal_lb = QLabel("")
        self.seal_lb.setWordWrap(True)
        seal.body.addWidget(self.seal_lb)
        seal.body.addStretch(1)
        top.addWidget(seal, 2)

        sw = Card("② 피크 위치 찾기 (선택)", subtitle=SWEEP_SKIP_NOTE)
        self.btn_sweep = QPushButton("톤 켜기")
        self.tone_lb = QLabel("")
        self.tone_lb.setMinimumWidth(72)
        self.btn_tone_down = QPushButton("◀")
        self.btn_tone_up = QPushButton("▶")
        for b, w in ((self.btn_tone_down, "낮게"), (self.btn_tone_up, "높게")):
            b.setToolTip(f"주파수를 조금 {w} (←/→ 키)")
            b.setFixedWidth(40)
        self.tone_slider = QSlider(Qt.Orientation.Horizontal)
        self.tone_slider.setRange(0, sweep.SLIDER_N)
        self.tone_slider.setValue(sweep.freq_to_slider(6000.0))
        self.tone_slider.setMinimumWidth(160)
        self.tone_slider.setToolTip("천천히 움직이며 갑자기 커지거나 작아지는 곳을 찾아요")
        tr = QHBoxLayout()
        tr.setSpacing(theme.SP1 + 2)
        for w_ in (self.btn_sweep, self.btn_tone_down):
            tr.addWidget(w_)
        tr.addWidget(self.tone_slider, 1)
        tr.addWidget(self.btn_tone_up)
        tr.addWidget(self.tone_lb)
        sw.body.addLayout(tr)
        self.btn_peak = QPushButton("여기 튀어요 (Space)")
        self.btn_notch = QPushButton("여기 꺼져요 (N)")
        self.btn_mark_undo = QPushButton("↶ 표시 지우기")
        self.btn_mark_undo.setToolTip("마지막으로 표시한 곳을 지워요.")
        self.btn_sweep_apply = QPushButton("적용")
        self.btn_sweep_apply.setToolTip("표시한 튀는 곳으로 6k·8k·10k 단계를 옮겨요 (옮긴 단계는 값을 지우고 다시 맞춰요).")
        self.btn_sweep_reset = QPushButton("초기화")
        self.btn_sweep_reset.setToolTip("찾은 피크 위치를 지우고 6k·8k·10k 고정 위치로 돌아가요.")
        for b in (self.btn_peak, self.btn_notch):
            role(b, "soft")
        role(self.btn_sweep_apply, "primary")
        for b in (self.btn_mark_undo, self.btn_sweep_reset):
            role(b, "ghost")
        sw.body.addLayout(button_row(self.btn_peak, self.btn_notch, self.btn_mark_undo, None, self.btn_sweep_apply,
                                     self.btn_sweep_reset, spacing=theme.SP1 + 2))
        self.marks_lb = muted_label("")
        self.marks_lb.setWordWrap(True)
        sw.body.addWidget(self.marks_lb)
        self.sweep_lb = hint(SWEEP_INTRO)
        sw.body.addWidget(self.sweep_lb)
        sw.body.addStretch(1)
        top.addWidget(sw, 3)

        bal = Card("좌우 밸런스", help_text="모노 노이즈가 정가운데서 들리게 맞춰요. 왼쪽으로 쏠리면 오른쪽(+)으로, "
                                          "오른쪽으로 쏠리면 왼쪽(-)으로. 큰 쪽을 깎기만 해서 클리핑은 없어요.")
        self.bal_mode_cb = QComboBox()
        self.bal_mode_cb.addItem("자세히 (250~8k, 9곳)", "detail")
        self.bal_mode_cb.addItem("빠르게 (4곳)", "fast")
        self.bal_mode_cb.addItem("자세히 + 10k", "detail10")
        self.bal_mode_cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.bal_mode_cb.setMinimumContentsLength(14)
        self.bal_mode_cb.setToolTip("자세히 = 1k · 250 · 500 · 700Hz · 2k · 3k · 4k · 6k · 8k / 빠르게 = 1k · 500Hz · 4k · 8k / "
                                    "+10k = 착용마다 흔들리는 대역이라 원할 때만")
        bal.add_header_widget(self.bal_mode_cb)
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
        bal.body.addLayout(br)
        self.btn_bal_prev = QPushButton("◀ 이전")
        self.btn_bal_play = QPushButton("▶ 듣기")
        self.btn_bal_next = QPushButton("다음 ▶")
        self.btn_bal_reset = QPushButton("초기화")
        for b in (self.btn_bal_prev, self.btn_bal_next, self.btn_bal_reset):
            role(b, "ghost")
        bal.body.addLayout(button_row(self.btn_bal_prev, self.btn_bal_play, self.btn_bal_next, None,
                                      self.btn_bal_reset, spacing=theme.SP1 + 2))
        self.bal_sum_lb = hint("")
        bal.body.addWidget(self.bal_sum_lb)
        self.bal_lb = hint("")
        bal.body.addWidget(self.bal_lb)
        bal.body.addStretch(1)
        self.bal_idx = 0
        top.addWidget(bal, 3)
        lay.addLayout(top)

        # ---------- 아래: 단계 목록 카드 · 비교 카드 ----------
        body = QHBoxLayout()
        body.setSpacing(theme.SP3)
        steps = Card("③ 단계")
        steps.setFixedWidth(290)
        self.chk_music = QCheckBox("저음은 내 음악으로")
        self.chk_music.setVisible(any(st.music for st in CAL_STEPS))   # 지금 개인화엔 음악 단계가 없음
        steps.body.addWidget(self.chk_music)
        og = QGridLayout()
        og.setHorizontalSpacing(theme.SP2)
        og.setVerticalSpacing(theme.SP2)
        og.addWidget(muted_label("청취 레벨"), 0, 0)
        self.level_cb = QComboBox()
        for k in LISTEN_LEVELS:
            self.level_cb.addItem(k)
        self.level_cb.setCurrentText("보통")
        self.level_cb.setToolTip("평소 듣는 볼륨. 등청감 곡선은 볼륨에 따라 체감이 달라져서 이 값으로 음량을 맞춰요.")
        og.addWidget(self.level_cb, 0, 1)
        og.addWidget(muted_label("반복"), 1, 0)
        self.pass_sb = QSpinBox()
        self.pass_sb.setRange(PASS_MIN, PASS_MAX)
        self.pass_sb.setSuffix("바퀴")
        try:
            saved = int(ui_prefs.get(PASSES_PREF, DEFAULT_PASSES))
        except (TypeError, ValueError):
            saved = DEFAULT_PASSES
        self.pass_sb.setValue(min(max(saved, PASS_MIN), PASS_MAX))
        self.pass_sb.valueChanged.connect(lambda v: ui_prefs.put(PASSES_PREF, int(v)))
        self.pass_sb.setToolTip("기본 1바퀴. 한 바퀴 안에서 대답이 흔들린 단계(위·아래에서 찾은 값이 2dB 넘게 다름)만 "
                                "다시 착용하고 한 번 더 해요. 마지막 검수에서 0.5dB 씩 직접 다듬을 수 있어요.\n"
                                "바퀴를 늘리면 모든 단계를 여러 번 해서 평균을 써요 (3바퀴면 혼자 튀는 한 번은 빼요).")
        og.addWidget(self.pass_sb, 1, 1)
        og.setColumnStretch(1, 1)
        steps.body.addLayout(og)
        self.list = QListWidget()
        self.list.setObjectName("steps")
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        steps.body.addWidget(self.list, 1)
        self.btn_reset_all = QPushButton("개인화 초기화")
        role(self.btn_reset_all, "danger")
        self.btn_reset_all.setToolTip("개인화 단계 값만 지워요 (취향·기기 보정·공진 위치·좌우 밸런스는 그대로)")
        steps.body.addLayout(button_row(None, self.btn_reset_all))
        body.addWidget(steps)

        right = QVBoxLayout()
        right.setSpacing(theme.SP3)
        cmp_card = Card()
        cmp_card.setMinimumHeight(230)
        cl = cmp_card.body
        cl.setSpacing(theme.SP2)
        self.title_lb = QLabel("개인화를 시작할까요?")
        role(self.title_lb, "title")
        cl.addWidget(self.title_lb)
        self.hint_lb = hint("", autohide=True)
        cl.addWidget(self.hint_lb)
        self.range_lb = hint("", autohide=True)
        cl.addWidget(self.range_lb)
        self.round_lb = QLabel("")
        self.round_lb.setStyleSheet("font-size: 14px;")
        cl.addWidget(self.round_lb)
        self.flash_lb = QLabel("")
        self.flash_lb.setMinimumHeight(24)
        cl.addWidget(self.flash_lb)
        # 시작 화면: 아무 단계도 안 하고 있을 때 가운데 큰 버튼 (목록 첫 줄을 눌러야 시작하는 걸 몰라서)
        self.begin_row = QWidget()
        brl = QHBoxLayout(self.begin_row)
        brl.setContentsMargins(0, theme.SP2, 0, theme.SP2)
        brl.setSpacing(theme.SP2)
        self.btn_begin = QPushButton("▶ 개인화 시작")
        self.btn_begin.setObjectName("bigBtn")
        role(self.btn_begin, "primary")
        self.btn_begin.setMinimumWidth(240)
        self.btn_begin.setToolTip("첫 단계부터 차례로 해요. 바퀴 사이엔 다시 착용하라고 알려 드려요.")
        self.btn_begin_over = QPushButton("처음부터 다시")
        role(self.btn_begin_over, "ghost")
        self.btn_begin_over.setToolTip("개인화 단계 값을 지우고 1단계 1바퀴부터 다시 해요 "
                                       "(취향·기기 보정·공진 위치·좌우 밸런스는 그대로).")
        brl.addStretch(1)
        brl.addWidget(self.btn_begin)
        brl.addWidget(self.btn_begin_over)
        brl.addStretch(1)
        cl.addWidget(self.begin_row)
        self.btn_begin.clicked.connect(self._begin)
        self.btn_begin_over.clicked.connect(self._begin_over)
        cl.addStretch(1)

        # 버튼은 한 줄: 지금 할 수 있는 것만 보임 (비교 중 / 바퀴 사이 / 검수 / 끝난 단계)
        act = QHBoxLayout()
        act.setSpacing(theme.SP1 + 2)
        self.btn_a = QPushButton("A 듣기")
        self.btn_b = QPushButton("B 듣기")
        for b in (self.btn_a, self.btn_b):
            b.setCheckable(True)
        grp = QButtonGroup(self)
        grp.setExclusive(True)
        grp.addButton(self.btn_a)
        grp.addButton(self.btn_b)
        self.btn_pick_a = QPushButton("A가 더 좋아요")
        self.btn_pick_b = QPushButton("B가 더 좋아요")
        self.btn_same = QPushButton("차이 없음")
        self.btn_confirm = QPushButton("✔ 여기서 확정")
        self.btn_confirm.setToolTip("지금까지 따라온 값으로 이 단계를 끝내요.")
        self.btn_undo = QPushButton("↶ 되돌리기")
        self.btn_undo.setToolTip("직전 선택(앞/뒤/비슷해요)을 취소하고 같은 비교로 돌아가요. 단축키 Ctrl+Z")
        self.btn_skip = QPushButton("건너뛰기")
        self.btn_skip.setToolTip("이 단계는 비교하지 않고 지금 값 그대로 두고 다음 단계로 가요. "
                                 "건너뛴 단계는 다음 바퀴·검수·결과 비교표에서 빠져요.")
        self.btn_next_pass = QPushButton("▶ 다음 바퀴 시작 (다시 착용했어요)")
        role(self.btn_next_pass, "primary")
        self.btn_end_now = QPushButton("여기까지로 끝내기")
        self.btn_rev_ok = QPushButton("✔ 비슷해요 — 유지")
        role(self.btn_rev_ok, "primary")
        self.btn_rev_ok.setToolTip("낮은 소리(기준)·높은 소리가 비슷한 크기로 들리면 잘 맞은 거예요. 이 값을 그대로 써요.")
        self.btn_rev_drop = QPushButton("✖ 폐기")
        self.btn_rev_drop.setToolTip("이번에 맞춘 값을 버리고 시작 전 값으로 되돌려요 (처음이면 0).")
        self.btn_rev_redo = QPushButton("⟳ 이 단계 다시 하기")
        self.btn_rev_redo.setToolTip("지금 검수 중인 단계를 1바퀴부터 다시 맞춰요 (설정한 바퀴 수만큼, 바퀴 사이엔 다시 착용).\n"
                                     "이 단계의 예전 바퀴 결과는 지우고 새 결과로 평균을 내요. "
                                     "끝나면 새 값이 들어간 소리로 이 단계를 다시 검수해요.")
        self.btn_rev_back = QPushButton("↶ 이전 검수 다시 하기")
        self.btn_rev_back.setToolTip("바로 앞 단계에서 고른 '유지'·'폐기'를 취소하고 그 단계 검수로 돌아가요.\n"
                                     "폐기했던 값도 원래대로 돌아와요. 측정은 다시 하지 않아요 "
                                     "(측정부터 다시 하려면 '⟳ 이 단계 다시 하기').")
        self.btn_rev_down = QPushButton(f"− {REVIEW_STEP_DB:g}dB")
        self.btn_rev_up = QPushButton(f"+ {REVIEW_STEP_DB:g}dB")
        for b, w in ((self.btn_rev_down, "낮추고"), (self.btn_rev_up, "올리고")):
            b.setToolTip(f"이 단계 게인을 {REVIEW_STEP_DB:g}dB {w} 바뀐 소리로 다시 들려줘요 "
                         f"(맞춘 값 ±{REVIEW_RANGE_DB:g}dB 안). 다 맞추면 '유지'.")
        self.btn_rev_down.clicked.connect(lambda: self._review_adjust(-REVIEW_STEP_DB))
        self.btn_rev_up.clicked.connect(lambda: self._review_adjust(REVIEW_STEP_DB))
        self.btn_rev_replay = QPushButton("▶ 다시 듣기")
        self.btn_rev_replay.setToolTip("지금 단계의 값이 들어간 비교 소리를 처음부터 다시 틀어요.")
        self.btn_restart = QPushButton("⟳ 이 단계 다시 하기")
        self.btn_restart.setToolTip("비교 중이면 이 단계를 처음부터, 끝난 단계면 1바퀴부터 다시 해요.")
        self.btn_adj_down = QPushButton(f"−{REVIEW_STEP_DB:g} dB")
        self.btn_adj_up = QPushButton(f"+{REVIEW_STEP_DB:g} dB")
        for b in (self.btn_adj_down, self.btn_adj_up):
            b.setToolTip(f"끝난 단계 값을 {REVIEW_STEP_DB:g}dB 씩 직접 다듬어요 (단계 범위 안). 바뀐 소리로 바로 다시 들려줘요.")
        self.adj_btns = (self.btn_adj_down, self.btn_adj_up)
        self.review_btns = (self.btn_rev_down, self.btn_rev_up, self.btn_rev_ok, self.btn_rev_drop, self.btn_rev_redo,
                            self.btn_rev_back, self.btn_rev_replay)
        self.round_btns = (self.btn_a, self.btn_b, self.btn_pick_a, self.btn_pick_b, self.btn_same, self.btn_confirm,
                           self.btn_skip, self.btn_undo)
        self.pass_btns = (self.btn_next_pass, self.btn_end_now)
        for b in (self.btn_confirm, self.btn_rev_ok):
            role(b, "primary")
        for b in (self.btn_skip, self.btn_undo, self.btn_end_now, self.btn_rev_back, self.btn_rev_replay, self.btn_restart):
            role(b, "ghost")
        for b in self.adj_btns:
            role(b, "soft")
        role(self.btn_rev_drop, "danger")
        for b in self.round_btns + self.pass_btns + self.review_btns + (self.btn_restart,) + self.adj_btns:
            b.setMinimumHeight(38)
            act.addWidget(b)
        act.addStretch(1)
        act_w = QWidget()
        act_w.setObjectName("actRow")             # 테마: 버튼 좌우 여백을 줄여 한 줄에 다 들어가게
        act.setContentsMargins(0, 0, 0, 0)
        act_w.setLayout(act)
        cl.addWidget(act_w)
        right.addWidget(cmp_card)

        # ---------- 결과 비교 (끝나면 보임) ----------
        self.result_box = QGroupBox("결과 비교 — 이번 개인화로 바뀐 것")         # 테마에서 카드 모양
        rl = QVBoxLayout(self.result_box)
        self.result_table = QTableWidget(0, 0)
        self.result_table.setMinimumHeight(170)
        self.result_table.verticalHeader().setVisible(False)
        self.result_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        rl.addWidget(self.result_table)
        self.result_lb = QLabel("")
        self.result_lb.setWordWrap(True)
        self.result_lb.setStyleSheet("font-weight: 600;")
        rl.addWidget(self.result_lb)
        self.result_box.setVisible(False)
        right.addWidget(self.result_box)
        right.addStretch(1)
        body.addLayout(right, 1)
        lay.addLayout(body, 1)

        self._flash_timer = QTimer(self)
        self._flash_timer.setSingleShot(True)
        self._flash_timer.setInterval(1800)
        self._flash_timer.timeout.connect(lambda: self.flash_lb.setText(""))
        self._tone = None                                   # 공진 찾기 톤 (켜져 있을 때만)
        self._marks: list[tuple[str, float]] = []           # (peak|notch, 주파수)

        self.list.currentRowChanged.connect(self._on_list_row)
        self.level_cb.currentTextChanged.connect(self._on_level)
        self.chk_music.toggled.connect(lambda _: self._round())
        self.btn_seal.clicked.connect(self._seal_start)
        self.btn_sweep.clicked.connect(self._sweep_start)
        self.btn_peak.clicked.connect(lambda: self._sweep_mark("peak"))
        self.btn_notch.clicked.connect(lambda: self._sweep_mark("notch"))
        self.btn_mark_undo.clicked.connect(self._mark_undo)
        self.btn_sweep_apply.clicked.connect(self._sweep_apply)
        self.btn_sweep_reset.clicked.connect(self._sweep_reset)
        self.tone_slider.valueChanged.connect(self._tone_slider_moved)
        self.btn_tone_down.clicked.connect(lambda: self._tone_step(-1))
        self.btn_tone_up.clicked.connect(lambda: self._tone_step(+1))
        self.btn_bal_reset.clicked.connect(self._bal_reset)
        self.btn_bal_prev.clicked.connect(lambda: self._bal_move(-1))
        self.btn_bal_next.clicked.connect(lambda: self._bal_move(+1))
        self.btn_bal_play.clicked.connect(lambda: self._bal_play())
        self.bal_slider.valueChanged.connect(self._bal_changed)
        self.bal_mode_cb.currentIndexChanged.connect(self._bal_mode_changed)
        self.btn_undo.clicked.connect(self._undo)
        self.btn_restart.clicked.connect(self._restart_selected)
        self.btn_adj_down.clicked.connect(lambda: self._adjust_done(-REVIEW_STEP_DB))
        self.btn_adj_up.clicked.connect(lambda: self._adjust_done(REVIEW_STEP_DB))
        self.btn_reset_all.clicked.connect(lambda: self._reset_all())
        self.btn_next_pass.clicked.connect(self._start_next_pass)
        self.btn_end_now.clicked.connect(self._end_now)
        self.btn_rev_ok.clicked.connect(lambda: self._review_answer("keep"))
        self.btn_rev_drop.clicked.connect(lambda: self._review_answer("drop"))
        self.btn_rev_redo.clicked.connect(lambda: self._review_answer("redo"))
        self.btn_rev_replay.clicked.connect(lambda: self._review_show())
        self.btn_rev_back.clicked.connect(self._review_back)
        self.btn_skip.clicked.connect(self._skip)

        self.btn_a.clicked.connect(lambda: self._listen(0))
        self.btn_b.clicked.connect(lambda: self._listen(1))
        self.btn_pick_a.clicked.connect(lambda: self._pick_btn("A"))
        self.btn_pick_b.clicked.connect(lambda: self._pick_btn("B"))
        self.btn_same.clicked.connect(lambda: self._pick("same"))
        self.btn_confirm.clicked.connect(self._confirm)
        QShortcut(QKeySequence("1"), self, activated=lambda: self._listen(0))
        QShortcut(QKeySequence("2"), self, activated=lambda: self._listen(1))
        QShortcut(QKeySequence("Ctrl+Z"), self, activated=self._undo)
        self.sc_peak = QShortcut(QKeySequence("Space"), self, activated=lambda: self._sweep_mark("peak"))
        self.sc_notch = QShortcut(QKeySequence("N"), self, activated=lambda: self._sweep_mark("notch"))
        self.sc_tone_down = QShortcut(QKeySequence("Left"), self, activated=lambda: self._tone_step(-1))
        self.sc_tone_up = QShortcut(QKeySequence("Right"), self, activated=lambda: self._tone_step(+1))

        state.subscribe(self._on_state)
        self.pb.listeners.append(self._on_owner)
        self._on_level(self.level_cb.currentText())
        self._fill_list()
        self._set_round_ui(False)
        self._set_seal_buttons(None)
        self._set_sweep_ui(False)
        self._show_pass_buttons(False)
        self._show_review_buttons(False)
        self._sync_balance()
        self._update_fit_note()
        self._idle_intro()
        self.pass_sb.valueChanged.connect(lambda _v: self._at_rest() and self._idle_intro())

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
    def passes(self) -> int:
        return int(self.pass_sb.value())

    @property
    def repeat(self) -> bool:
        return self.passes > 1

    def _ref_spl(self) -> float:
        return self.pb.listen_spl - REF_BELOW_LISTEN_DB

    def _update_fit_note(self):
        note = FIT_NOTE.get(self.state.kind, FIT_NOTE["IEM"])
        if self.state.ear_off:
            note = ("⚠ 지금 타겟은 '개인화 빼기'로 되어 있어서 여기서 맞춘 고역 개인화는 저장 EQ 에 안 들어가요 "
                    "(좌우 밸런스는 들어가요). 다시 쓰려면 '1. EQ (기기 보정)' 탭에서 체크를 푸세요.\n" + note)
        self.fit_lb.setText(note)
        self.fit_lb.setVisible(bool(note))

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
            elif val is not None and self.repeat and 0 < len(self.trials.get(st.key, {})) < self.passes:
                tags.append(f"{len(self.trials[st.key])}바퀴")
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
        self._sync_buttons()

    def _on_state(self, what):
        if what in ("all", "target"):
            # 타겟·프로필이 바뀌면 진행 중이던 비교는 옛 기준이라 버림 (값은 ear.gains 에 남아 있음)
            busy = self.sc is not None or self.between or self.review is not None or (self.pb.owner is self)
            self.stairs.clear()
            self.trials.clear()
            self.pass_no, self.between = 1, False
            self._baseline = None
            self._end_review_state()
            self.done_keys = set()
            self.finished = {k for k in self.finished if k in self.state.ear.gains}
            self.idx = -1
            self._interrupt()
            self._set_round_ui(False)
            self._show_pass_buttons(False)
            self._select_row(-1)              # 같은 줄을 다시 눌러도 시작되게
            if self._sweep_on:
                self._tone_off()
            if busy:
                if self.pb.owner is self:
                    self.pb.stop()
                self.title_lb.setText("타겟이 바뀌어서 진행 중이던 비교를 멈췄어요. '개인화 시작'이나 왼쪽 단계를 눌러 다시 해 주세요.")
                for lb in (self.hint_lb, self.range_lb, self.round_lb):
                    lb.setText("")
            self._update_fit_note()
            if what == "all":
                self._last_before = {}
                self.review_result = {}
                self._load_log()
            if not busy and self._at_rest():
                self._idle_intro()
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
            if self.review and st.key in self.review:
                if self._review_redo == st.key:
                    self._review_redo = None
                i = self.review.index(st.key)
                self.review.remove(st.key)
                if i < self.review_pos:
                    self.review_pos -= 1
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
                self._tone_off(stop=False)
                self.sweep_lb.setText("톤이 멈췄어요. 표시한 곳은 그대로예요 — 이어서 하려면 '톤 켜기'.")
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
        if self.review is not None and self._review_redo is None and st.key in self.review:
            self.review_pos = self.review.index(st.key)       # 검수 중: 그 단계 검수로
            self._review_show()
            return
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
        if self._baseline is None:                    # 이번 개인화의 '이전 값' (결과 비교표용)
            self._baseline = dict(self.state.ear.gains)
            self.review_result.clear()
            self._touched = set()
            self._shaky = set()
        self.result_box.setVisible(False)
        if fresh or st.key not in self.stairs:
            lo, hi, by_bounds = self.state.step_range(st)
            cur = self.state.current_step_value(st)
            self.ranges[st.key] = (lo, hi, by_bounds)
            if st.band:
                start = self._pass_start(st.key)
                self.stairs[st.key] = PairedBandStaircase(start=start, rng=self._rng)
            else:
                self.stairs[st.key] = Staircase(lo, hi, start=min(max(cur, lo), hi), steps=st.steps)
        self._set_mode(bool(st.band), front_back=st.key in FIXED_ORDER_KEYS)
        lo, hi, by_bounds = self.ranges[st.key]
        unit = "타겟 기준 " if st.dest in ("bass", "treble") else ""
        lap = f"   ·  {self.pass_no}/{max(self.passes, self.pass_no)}바퀴" if self.repeat else ""
        if self._only_key == st.key:
            lap += "   ·  " + ("검수 — 다시 하기" if self._review_redo else "다시 하기")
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
            self.hint_lb.setText("지금 값이 적용된 상태의 비교 소리예요. 낮은 소리·높은 소리가 비슷한 크기면 잘 맞은 거예요. "
                                 "다시 테스트하려면 '⟳ 이 단계 다시 하기'.")
            up = LEVEL_UP_DB.get(st.key, 0.0)
            off = predicted_offset_db(self.state.field_curve(st, reference=True), st.band, self._ref_spl() + up, st.ref)
            self.pb.set_source(f"band:{st.key}:{off:.2f}", pair_signal(st.band, off, st.ref, ref_dbfs=REF_DBFS + up),
                               restart=True, lead_s=ROUND_LEAD_S)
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

    def _round_band(self, st, sc):
        """기준 노이즈와 테스트 노이즈를 번갈아. 테스트 레벨 = 평균 귀 예측값 + x."""
        p0, e0 = self.state.band_base(st)
        sos = self.state.sos(pref=p0, ear=e0)
        # 레벨은 '기준 상태'에서 같은 크기가 되게 맞추고, 재생은 실제 EQ 로
        up = LEVEL_UP_DB.get(st.key, 0.0)
        base = predicted_offset_db(self.state.field_curve(st, reference=True), st.band, self._ref_spl() + up, st.ref)
        off = base + sc.x
        # 앞·뒤 순서 무작위 (시간 순서 오차 상쇄). 초고역은 순서 고정(기준이 앞)
        fixed = st.key in FIXED_ORDER_KEYS
        self._test_first = False if fixed else self._rng.random() < 0.5
        key = f"band:{st.key}:{off:.2f}:{'t' if self._test_first else 'r'}"
        x = pair_signal(st.band, off, st.ref, ref_dbfs=REF_DBFS + up, test_first=self._test_first)
        # 비교가 바뀌면 이전 소리는 줄이며 끝내고, 0.4초 쉰 뒤 새 쌍을 처음부터 (같은 소리여도 처음부터)
        self.pb.set_source(key, x, restart=True, lead_s=ROUND_LEAD_S)
        self.slots = None
        self.pb.play_chain(self, sos, match=False)
        self._round_live = True
        # 순서는 안 보여줌 (높낮이로 답하니 몰라도 됨). 확인용 비교도 같은 모양 (티 안 나게)
        if fixed:
            who = f"앞 = 기준 {_hz_short(st.ref)} · 뒤 = {_hz_short(st.band)}"
        else:
            who = f"낮은 소리 = 기준 {_hz_short(st.ref)} · 높은 소리 = {_hz_short(st.band)}"
        self.round_lb.setText(f"비교 {sc.rounds + 1}번째     {who}")
        self._set_round_ui(True)
        self.btn_undo.setEnabled(sc.can_undo() or self._prev_with_history() is not None)

    def _set_mode(self, band: bool, front_back: bool = False):
        """대역 노이즈 크기 비교 ↔ A/B 선택: 버튼 문구와 듣기 버튼.
        front_back: 순서 고정 단계(초고역) — 기준이 늘 앞이라 '앞/뒤'로 물음 (높낮이 버튼과 뜻이 같음: 앞 = 기준)."""
        self._band_mode = band
        if band and front_back:
            self.btn_pick_a.setText("앞 소리(기준)가 더 커요")
            self.btn_pick_b.setText("뒤 소리가 더 커요")
            self.btn_same.setText("비슷해요")
        elif band:
            self.btn_pick_a.setText("낮은 소리가 더 커요")
            self.btn_pick_b.setText("높은 소리가 더 커요")
            self.btn_same.setText("비슷해요")
        else:
            self.btn_pick_a.setText("A가 더 좋아요")
            self.btn_pick_b.setText("B가 더 좋아요")
            self.btn_same.setText("차이 없음")
        self._sync_buttons()

    # ---------- 결과 (여러 바퀴 평균) ----------
    def combine_detail(self, key: str) -> dict:
        """
        크기 비교 결과들 → {'x': 쓸 값, 'unc': 불확실, 'dropped': 뺀 바퀴 번호 | None, 'rule': 설명}.
        - 다 2dB 안: 평균
        - 3바퀴 이상: 중앙값에서 가장 먼 한 번을 빼고 나머지가 2dB 안이면 그것들의 평균 (혼자 튄 착용 한 번 무시)
        - 그래도 2dB 넘게 다르면 불확실: 방향이 다르면 0 (건드리지 않음), 같은 방향이면 가장 작은 값
          (모두 '최소한 이만큼은 필요'하다고 한 값)
        """
        tr = self.trials.get(key, {})
        xs = list(tr.values())
        if not xs:
            return {"x": 0.0, "unc": False, "dropped": None, "rule": ""}
        spread = max(xs) - min(xs)
        if spread <= UNCERTAIN_DB + 1e-9:
            return {"x": float(np.mean(xs)), "unc": False, "dropped": None,
                    "rule": "평균" if len(xs) > 1 else "1바퀴 값"}
        if len(xs) >= 3:
            med = float(np.median(xs))
            drop = max(tr, key=lambda p: (abs(tr[p] - med), p))
            rest = [v for p, v in tr.items() if p != drop]
            if max(rest) - min(rest) <= UNCERTAIN_DB + 1e-9:
                return {"x": float(np.mean(rest)), "unc": False, "dropped": drop,
                        "rule": f"{drop}바퀴가 혼자 튀어서 빼고 평균"}
        if min(xs) < 0 < max(xs):
            return {"x": 0.0, "unc": True, "dropped": None, "rule": "방향이 달라 0"}
        return {"x": float(min(xs, key=abs)), "unc": True, "dropped": None, "rule": "많이 달라 작은 쪽"}

    def combined_x(self, key: str) -> tuple[float, bool]:
        """크기 비교 결과들 → (쓸 값, 불확실). 규칙은 combine_detail."""
        d = self.combine_detail(key)
        return d["x"], d["unc"]

    def _pass_start(self, key: str) -> float:
        """두 계단의 가운데: 1바퀴 = 예측값(0), 2바퀴부터 = 앞 바퀴 결과 평균 (0.5dB 단위). 앞 결과가 없으면 무작위."""
        if self.pass_no < 2:
            return 0.0
        prev = [x for p, x in self.trials.get(key, {}).items() if p < self.pass_no]
        if not prev:
            return self._rng.choice(PASS2_STARTS)
        m = round(float(np.mean(prev)) * 2) / 2
        return float(min(max(m, -PASS2_START_LIM), PASS2_START_LIM))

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

    def _pick_btn(self, which: str):
        """버튼: A/B 단계면 그대로. 크기 비교면 'A' = 낮은 소리가 큼 / 'B' = 높은 소리가 큼
        → 테스트가 기준보다 높은지에 맞게 '테스트가 큼(A) / 기준이 큼(B)'으로 바꿈 (순서와 무관)."""
        if not self._band_mode:
            self._pick(which)
            return
        st = self._st(self.idx) if 0 <= self.idx < len(CAL_STEPS) else None
        test_high = st is None or not st.band or st.band >= st.ref
        high = which == "B"
        self._pick("A" if high == test_high else "B")             # _pick: A = 테스트가 큼, B = 기준이 큼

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
        self._touched.add(st.key)
        if st.band:
            self.trials.setdefault(st.key, {})[self.pass_no] = sc.result
            # 한 바퀴 안에서 대답이 흔들렸으면 기억 → 바퀴 끝에 이 단계만 한 번 더
            (self._shaky.add if getattr(sc, "shaky", False) else self._shaky.discard)(st.key)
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
        """한 바퀴가 끝남: 바퀴가 남았으면 다시 착용 안내, 아니면 완료."""
        self.pb.stop()
        self.idx = len(CAL_STEPS)
        self.range_lb.setText("")
        self.round_lb.setText("")
        self._set_round_ui(False)
        self._select_row(-1)                  # 끝난 단계를 눌러 다시 들어 볼 수 있게
        did = [k for k in self._touched if self.pass_no in self.trials.get(k, {})]
        need_more = self.pass_no < self.passes and bool(did)
        split = self._split_keys(did) if not need_more and self.pass_no < min(PASS_MAX, self.passes + EXTRA_PASSES) else []
        what = "팁을 뺐다가 다시 끼워" if self.state.kind == "IEM" else "헤드폰을 벗었다가 다시 써"
        if need_more:
            self.between = True
            self._extra_keys = None
            nxt = self.pass_no + 1
            self.title_lb.setText(f"{self.pass_no}바퀴 끝 ({self.pass_no}/{self.passes}) — 이제 다시 착용해 주세요")
            self.hint_lb.setText(f"{what} 주세요. 같은 단계를 한 번 더 해서 결과를 평균내요 (한 번 끼운 상태에만 맞춰지지 않게). "
                                 "이번엔 앞 결과 근처에서 출발해서 더 빨리 끝나요. 초고역도 한 번 더 해요.")
            self.btn_next_pass.setText(f"▶ {nxt}바퀴 시작 (다시 착용했어요)")
            self.btn_end_now.setText(f"{self.pass_no}바퀴로 끝내기 (검수로)")
            self._show_pass_buttons(True)
        elif split:
            # 설정한 바퀴는 다 했는데 결과가 갈린 단계 → 그 단계만 한 바퀴 더 (착용 차이가 큰 6k·8k 등)
            self.between = True
            self._extra_keys = set(split)
            names = "·".join(STEP_SHORT.get(s_.key, s_.key) for s_ in CAL_STEPS if s_.key in split)
            nxt = self.pass_no + 1
            self.title_lb.setText(f"{self.pass_no}바퀴 끝 — 결과가 갈린 단계가 있어요 ({names})")
            self.hint_lb.setText(f"대답이 흔들렸거나 바퀴마다 2dB 넘게 달라서 이 단계만 한 바퀴 더 해요. {what} 주세요. "
                                 "끝내면 지금 결과로 정해요 (방향이 다르면 0, 같으면 작은 쪽).")
            self.btn_next_pass.setText(f"▶ {nxt}바퀴 — {names}만 (다시 착용했어요)")
            self.btn_end_now.setText("여기까지로 끝내기 (검수로)")
            self._show_pass_buttons(True)
        else:
            self._passes_done()
        self._fill_list()

    def _split_keys(self, keys) -> list[str]:
        """한 번 더 할 단계: 바퀴 결과가 갈렸거나(불확실), 한 바퀴만 했는데 그 안에서 대답이 흔들림."""
        return [k for k in keys if (len(self.trials.get(k, {})) >= 2 and self.combine_detail(k)["unc"])
                or (len(self.trials.get(k, {})) == 1 and k in self._shaky)]

    def _passes_done(self):
        """바퀴를 다 돎 (또는 '여기까지로 끝내기'): 검수로. 검수에서 다시 한 거면 그 단계 검수로 돌아감."""
        self.between = False
        self._extra_keys = None
        if self._review_redo is not None:
            key = self._review_redo
            self._review_redo, self._only_key = None, None
            self.review_result[key] = "redo"
            self._review_show()
            self._flash("⟳ 새 값이 들어갔어요 — 다시 들어보고 골라 주세요", theme.BLUE)
        else:
            self._only_key = None
            self._begin_review()

    def _complete(self):
        self.between = False
        self._show_pass_buttons(False)
        self.title_lb.setText("개인화 완료")
        unc = [st.title for st in self._steps() if st.key in self.state.ear_uncertain]
        txt = "검수까지 끝났어요. 아래 표에서 바퀴별 결과·검수 결과와 실제로 바뀐 dB 를 확인하세요. EQ 화면·내보내기 탭에서도 볼 수 있어요."
        dropped = [k for k, v in self.review_result.items() if v == "drop"]
        if dropped:
            txt += f" 폐기한 단계 {len(dropped)}개는 이전 값으로 돌렸어요."
        if unc:
            txt += (f" 불확실: {', '.join(unc)} — 바퀴마다 결과가 2dB 넘게 달라서, 방향이 다르면 안 건드리고 같으면 작은 쪽만 적용했어요. "
                    "착용을 다시 확인하고 '⟳ 이 단계 다시 하기'로 한 번 더 해 보세요.")
        self.hint_lb.setText(txt)
        self._last_before = dict(self._baseline or {})
        self._save_log()
        self._show_results()
        self._baseline = None                       # 다음에 시작하면 그때 값이 새 '이전 값'
        self._touched = set()
        self._shaky = set()
        self._only_key = None
        self.pass_no = 1
        self.done_keys = {st.key for st in CAL_STEPS}   # 끝난 뒤 새 단계를 누르면 그 단계만 (1바퀴부터)

    # ---------- 기록 (프로필에 저장) ----------
    def _save_log(self):
        keys = [k for k in self.trials if self.trials[k]]
        if not keys:
            return
        self.state.ear_log = {
            "passes": max(p for k in keys for p in self.trials[k]),
            "trials": {k: {str(p): round(float(x), 2) for p, x in self.trials[k].items()} for k in keys},
            "review": dict(self.review_result),
            "before": {k: round(float(v), 2) for k, v in self._last_before.items()},
        }
        self.state.notify("ear")

    def _load_log(self):
        """프로필의 개인화 기록 → 결과 비교표 다시 보이기."""
        log = self.state.ear_log or {}
        try:
            self.trials = {str(k): {int(p): float(x) for p, x in v.items()} for k, v in (log.get("trials") or {}).items()}
            self.review_result = {str(k): str(v) for k, v in (log.get("review") or {}).items()}
            self._last_before = {str(k): float(v) for k, v in (log.get("before") or {}).items()}
        except (AttributeError, TypeError, ValueError):
            self.trials, self.review_result, self._last_before = {}, {}, {}
        self.finished |= {k for k in self.trials if k in self.state.ear.gains}
        if self.trials:
            self._show_results()
        else:
            self.result_box.setVisible(False)

    # ---------- 결과 비교표 ----------
    def result_rows(self) -> list[dict]:
        """
        단계마다: 바퀴별 필터 값, 이전 값 → 최종 적용 값(합계 제한 후), 그 대역 실제 소리 변화.
        '실제 변화'(heard) = 개인화 필터 전체를 합친 곡선의 차이(이전 → 지금)를 단계 중심 주파수에서 읽은 값.
        이걸 '이 단계 효과'(self_heard)와 '이웃 단계가 번진 몫'으로 나눔 — 예: 'AutoEQ 컷 되돌리기 7.5k'는 바로 옆 8k 를
        깎은 게 번져서 합친 소리는 내려갈 수 있음. need = 범위로 자르기 전 필요한 값 (범위 끝에 막혔는지 표시용).
        """
        st_ = self.state
        tr = st_.treble_rel()
        base = self._baseline if self._baseline is not None else self._last_before
        ear_before = st_.ear.copy(gains=base)
        f_before = ear_before.filters(treble_rel=tr)
        f_after = st_.ear.filters(treble_rel=tr)

        def change(fq, skip=(), keys=None):
            """이전 → 지금 개인화 곡선 차이 at fq (skip: 뺄 단계, keys: 이 단계들만)."""
            fa = [f for f in st_.ear.filters(skip=skip, treble_rel=tr) if keys is None or _key_of(f) in keys]
            fb = [f for f in ear_before.filters(skip=skip, treble_rel=tr) if keys is None or _key_of(f) in keys]
            if not fa and not fb:
                return 0.0
            return float((chain_response_db(fa, fq) - chain_response_db(fb, fq))[0])

        title_key = {s_.title: s_.key for s_ in self._steps()}

        def _key_of(f):
            lab = (f.label or "").split("·", 1)[-1].split(" (합계", 1)[0]
            return title_key.get(lab)

        rows = []
        for i, st in enumerate(self._steps()):
            if not self._active(i):
                continue
            k = st.key
            tri = self.trials.get(k, {})
            if not tri and k not in st_.ear.gains and k not in base:
                continue
            rng = self.ranges.get(k, st_.step_range(st))[:2]
            per = {}
            for p, x in sorted(tri.items()):
                g = st_.band_gain(st, x, rng)
                per[p] = float(np.clip(round(g), *rng)) if st.rough else g
            det = self.combine_detail(k)
            spread = (max(per.values()) - min(per.values())) if len(per) >= 2 else None
            combined = need = None
            if tri:
                combined = st_.band_gain(st, det["x"], rng)
                if st.rough:
                    combined = float(np.clip(round(combined), *rng))
                need = st_.band_gain(st, det["x"], (-99.0, 99.0))
            before = ear_before.applied(k, tr) if k in base else 0.0
            after = st_.ear.applied(k, tr)
            f = np.array([float(st.fc)])
            heard = float((chain_response_db(f_after, f) - chain_response_db(f_before, f))[0]) if (f_before or f_after) else 0.0
            others = change(f, skip=(k,))              # 이 단계를 뺀 나머지가 이 주파수에서 바꾼 양
            self_heard = heard - others
            near = None
            if abs(others) >= NEAR_NOTE_DB:            # 많이 번졌으면 가장 크게 번진 이웃 단계 이름
                cands = [(abs(change(f, keys={s_.key})), s_) for s_ in self._steps() if s_.key != k]
                cands = [c for c in cands if c[0] >= 0.3]
                if cands:
                    near = max(cands, key=lambda c: c[0])[1]
            limited = need is not None and combined is not None and abs(need - combined) >= 0.5 and not st.rough
            rows.append({"key": k, "title": st.title, "fc": float(st.fc), "passes": per,
                         "review": self.review_result.get(k), "spread": spread,
                         "dropped": det["dropped"], "rule": det["rule"], "unc": det["unc"], "combined": combined,
                         "need": need if limited else None,
                         "before": round(before, 1), "after": round(after, 1),
                         "delta": round(after - before, 1), "heard": round(heard, 1),
                         "self_heard": round(self_heard, 1),
                         "near": (near.title if near is not None else None)})
        return rows

    @staticmethod
    def _delta_text(d: float) -> str:
        if abs(d) < 0.05:
            return "그대로"
        return f"▼ {abs(d):.1f} dB 낮춤" if d < 0 else f"▲ {d:.1f} dB 올림"

    def _show_results(self):
        rows = self.result_rows()
        n_pass = max([self.passes] + [p for r in rows for p in r["passes"]])
        heads = (["단계"] + [f"{p}바퀴" for p in range(1, n_pass + 1)]
                 + ["바퀴 편차", "합친 값", "검수", "이전", "지금 적용", "이 단계 효과", "합친 소리 (이웃 단계 포함)"])
        t = self.result_table
        t.setColumnCount(len(heads))
        t.setHorizontalHeaderLabels(heads)
        t.setRowCount(len(rows))
        for r, row in enumerate(rows):
            cells = [row["title"]]
            for p in range(1, n_pass + 1):
                v = row["passes"].get(p)
                cells.append("—" if v is None else f"{v:+.1f}" + (" (제외)" if row["dropped"] == p else ""))
            comb = "건너뜀 (값 유지)" if row["combined"] is None else f"{row['combined']:+.1f} · {row['rule']}"
            if row.get("need") is not None:
                comb += f" · 필요 {row['need']:+.1f} → 범위 끝에 막힘"
            mix = self._delta_text(row["heard"])
            if row.get("near"):
                mix += f" ({row['near']} 영향)"
            spread = "—" if row["spread"] is None else f"±{row['spread'] / 2:.1f}"
            cells += [spread, comb, REVIEW_LABEL.get(row["review"], "—"), f"{row['before']:+.1f}", f"{row['after']:+.1f}",
                      self._delta_text(row["self_heard"]), mix]
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setFlags(Qt.ItemFlag.ItemIsEnabled)
                if c >= len(cells) - 2 and "낮춤" in text:
                    it.setForeground(QBrush(QColor(theme.BLUE)))
                elif c >= len(cells) - 2 and "올림" in text:
                    it.setForeground(QBrush(QColor(theme.ORANGE)))
                elif c == n_pass + 2 and row.get("need") is not None:
                    it.setForeground(QBrush(QColor(theme.ORANGE)))
                    it.setToolTip("들은 결과로는 이보다 더 필요했는데 이 단계 범위 끝에서 잘렸어요. 더 깎으면 착용 차이에 "
                                  "휘둘린 과보정일 위험이 커서 범위를 묶어 뒀어요. 많이 모자라면 착용(깊이·팁)을 바꿔 다시 해 보세요.")
                elif c == len(cells) - 1 and row.get("near"):
                    it.setToolTip(f"이 단계 필터만의 효과는 '이 단계 효과' 칸이에요. 바로 옆 {row['near']} 단계 필터가 "
                                  "이 주파수까지 번져서, 둘을 합친 실제 소리는 이만큼 바뀌었어요.")
                elif row["unc"] and c == n_pass + 2:
                    it.setForeground(QBrush(QColor(theme.ORANGE)))
                elif c == n_pass + 1 and row["spread"] is not None and row["spread"] > UNCERTAIN_DB:
                    it.setForeground(QBrush(QColor(theme.ORANGE)))       # 바퀴마다 많이 달랐음
                    it.setToolTip("바퀴마다 결과가 2dB 넘게 달랐어요. 착용을 확인하고 '⟳ 이 단계 다시 하기'를 추천해요.")
                t.setItem(r, c, it)
        try:
            t.resizeColumnsToContents()
        except Exception:  # noqa: BLE001
            pass
        # 요약엔 0.3dB 넘게 바뀐 곳만 (이웃 필터가 살짝 번진 건 표에서만)
        down = [f"{r['title']} {r['heard']:+.1f}" for r in rows if r["heard"] <= -SUMMARY_MIN_DB]
        up = [f"{r['title']} {r['heard']:+.1f}" for r in rows if r["heard"] >= SUMMARY_MIN_DB]
        parts = []
        if down:
            parts.append("▼ 낮아진 곳: " + " · ".join(down) + " dB")
        if up:
            parts.append("▲ 올라간 곳: " + " · ".join(up) + " dB")
        if not parts:
            parts.append("이전과 거의 같아요 (0.3dB 넘게 바뀐 대역 없음)")
        note = ""
        if any(r["combined"] is not None and r["review"] != "drop" and abs(r["after"] - r["combined"]) >= 0.05
               for r in rows):
            note = "  ·  '지금 적용'은 바퀴 결과를 합친 뒤 고역 합계 제한·이웃 단계 차이 제한까지 거친 값이에요."
        if self.state.ear_off:
            note += "  ·  지금 타겟은 '개인화 빼기'라 저장 EQ 에는 안 들어가요."
        self.result_lb.setText("   ".join(parts) + " (그 대역 실제 소리 기준)" + note)
        self.result_box.setVisible(bool(rows))

    def _start_next_pass(self):
        if not self.between:
            return
        self.between = False
        self._show_pass_buttons(False)
        self.pass_no += 1
        self.stairs.clear()
        # 앞 바퀴에서 크기 비교를 한 단계만 (건너뛴 단계는 제외). 초고역(러프)도 다시 끼운 상태로 한 번 더
        # = 이번 개인화에서 크기 비교를 끝낸 단계만 (한 단계만 다시 하는 중이면 그 단계만)
        self.done_keys = {st.key for st in CAL_STEPS
                          if st.key not in self._touched or (self._only_key and st.key != self._only_key)
                          or (self._extra_keys is not None and st.key not in self._extra_keys)}
        nxt = next((i for i, st in enumerate(CAL_STEPS) if st.key not in self.done_keys and self._active(i)), None)
        if nxt is None:
            self._complete()
            return
        self.idx = -1
        self._start(nxt, fresh=True)

    def _end_now(self):
        if self.between:
            self._passes_done()
            self._fill_list()

    # ---------- 검수 (바퀴를 다 돈 뒤 단계마다 확인) ----------
    def _show_review_buttons(self, on: bool):  # noqa: ARG002 - 보이기는 상태(review)로 정함
        self._sync_buttons()

    def _end_review_state(self):
        self.review, self._review_redo, self._only_key = None, None, None
        self.review_pos = 0
        self._review_hist = []
        self._show_review_buttons(False)

    @property
    def reviewing(self) -> bool:
        return self.review is not None

    def _begin_review(self):
        """이번에 맞춘 단계(크기 비교를 한 단계)만 하나씩: 값이 적용된 비교 소리 → 유지 / 폐기 / 다시 하기."""
        self.between = False
        self._show_pass_buttons(False)
        # 이번에 맞춘 단계만 (끝난 뒤 한 단계만 다시 했으면 그 단계만)
        keys = [CAL_STEPS[i].key for i in range(len(CAL_STEPS))
                if self._active(i) and CAL_STEPS[i].key in self._touched
                and self.trials.get(CAL_STEPS[i].key)]
        self.review_result = {}
        base = self._baseline or {}
        auto = [k for k in keys if abs(self.state.ear.gains.get(k, 0.0) - base.get(k, 0.0)) < AUTO_KEEP_DB]
        for k in auto:
            self.review_result[k] = "auto"
        keys = [k for k in keys if k not in auto]
        if not keys:
            self._complete()
            return
        self.review, self.review_pos, self._review_redo = keys, 0, None
        self._review_hist = []
        self._review_center = {k: self.state.ear.gains.get(k, 0.0) for k in keys}   # 검수에서 조절하는 기준 (맞춘 값)
        self._review_show()
        if auto:
            self._flash(f"바뀐 값이 {AUTO_KEEP_DB:g}dB 안 되는 {len(auto)}단계는 들어도 구분이 어려워 자동으로 유지했어요",
                        theme.BLUE)

    def _review_show(self):
        if not self.review:
            return
        key = self.review[self.review_pos]
        row = next(i for i, s_ in enumerate(CAL_STEPS) if s_.key == key)
        st = self._st(row)
        self._show_done(row)                          # 값이 적용된 상태의 비교 소리
        self._select_row(row)
        n = len(self.review)
        self.title_lb.setText(f"검수 {self.review_pos + 1}/{n}. {st.title} — 적용 {self._value_text(st)}")
        self.hint_lb.setText("지금 맞춘 값이 들어간 소리예요. 낮은 소리(기준)·높은 소리가 비슷한 크기로 들리면 '비슷해요 — 유지'. "
                             f"높은 소리가 조금 크거나 작으면 −/+ 로 {REVIEW_STEP_DB:g}dB 씩 다듬고 '유지'. "
                             "많이 다르면 '다시 하기', 이상하거나 믿기 어려우면 '폐기'(이번에 맞추기 전 값으로).")
        prev = self.review_result.get(key)
        self.range_lb.setText(f"이 단계 검수: {REVIEW_LABEL[prev]}" if prev else "")
        self._show_review_buttons(True)

    def _review_answer(self, kind: str):
        if not self.review or self._review_redo is not None:
            return
        key = self.review[self.review_pos]
        row = next(i for i, s_ in enumerate(CAL_STEPS) if s_.key == key)
        st = self._st(row)
        if kind == "redo":
            self._review_redo = key
            self._redo_step(row)
            return
        self._review_hist.append((self.review_pos, key, key in self.state.ear.gains, self.state.ear.gains.get(key),
                                  key in self.state.ear_uncertain, key in self.finished, self.review_result.get(key)))
        if kind == "drop":
            base = (self._baseline or {}).get(key)
            self.state.ear_uncertain.discard(key)
            if base is None:
                self.state.ear.gains.pop(key, None)
                self.finished.discard(key)
                self.state.notify("ear")
            else:
                self.state.apply_step(st, base)
            self._flash(f"✖ {st.title}: 폐기 — 이전 값({0.0 if base is None else base:+.1f} dB)으로", theme.ORANGE)
        else:
            self._flash(f"✔ {st.title}: 유지")
        self.review_result[key] = kind if not (kind == "keep" and self.review_result.get(key) == "redo") else "redo"
        self._review_next()

    def _review_adjust(self, d: float):
        """검수: 이 단계 게인을 0.5dB 씩 (맞춘 값 ±3dB 안) → 바뀐 소리로 다시 들려줌."""
        if not self._review_idle():
            return
        key = self.review[self.review_pos]
        row = next(i for i, s_ in enumerate(CAL_STEPS) if s_.key == key)
        st = self._st(row)
        c = self._review_center.setdefault(key, self.state.ear.gains.get(key, 0.0))
        cur = self.state.ear.gains.get(key, 0.0)
        new = round(min(max(cur + d, c - REVIEW_RANGE_DB), c + REVIEW_RANGE_DB) * 2) / 2
        if abs(new - cur) < 1e-9:
            self._flash(f"맞춘 값 ±{REVIEW_RANGE_DB:g}dB 까지만 바꿀 수 있어요", theme.ORANGE)
            return
        got = self.state.apply_step(st, new)
        self.state.ear_uncertain.discard(key)         # 직접 들으며 맞춘 값
        self._review_show()
        lim = "" if abs(got - new) < 0.05 else f" (이웃 단계·합계 제한으로 {got:+.1f})"
        self._flash(f"{st.title}: {new:+.1f} dB — 맞춘 값 대비 {new - c:+.1f}{lim}")

    def _review_back(self):
        """'이전 검수 다시 하기': 직전 유지·폐기 결정을 취소하고 그 단계 검수로."""
        if not self._review_idle() or not self._review_hist:
            return
        pos, key, had, gain, unc, fin, prev = self._review_hist.pop()
        if had:
            self.state.ear.gains[key] = gain
        else:
            self.state.ear.gains.pop(key, None)
        (self.state.ear_uncertain.add if unc else self.state.ear_uncertain.discard)(key)
        (self.finished.add if fin else self.finished.discard)(key)
        if prev is None:
            self.review_result.pop(key, None)
        else:
            self.review_result[key] = prev
        self.review_pos = pos
        self.state.notify("ear")
        self._review_show()
        self._flash("↶ 앞 단계 검수로 돌아왔어요 — 다시 골라 주세요", theme.ORANGE)

    def _review_next(self):
        self.review_pos += 1
        if self.review_pos >= len(self.review):
            self._finish_review()
        else:
            self._review_show()

    def _finish_review(self):
        self._end_review_state()
        if self.pb.owner is self:
            self.pb.stop()
        self.idx = len(CAL_STEPS)
        self.range_lb.setText("")
        self._select_row(-1)
        self._complete()
        self._fill_list()

    # 예전 이름 (테스트·외부 호출 호환)
    _start_pass2 = _start_next_pass
    _end_after_pass1 = _end_now

    def _show_pass_buttons(self, on: bool):  # noqa: ARG002 - 보이기는 상태(between)로 정함
        self._sync_buttons()

    def _prev_with_history(self) -> int | None:
        for i in range(min(self.idx, len(CAL_STEPS)) - 1, -1, -1):
            sc = self.stairs.get(CAL_STEPS[i].key)
            if sc is not None and sc.can_undo():
                return i
        return None

    def _review_idle(self) -> bool:
        """검수 화면에서 고르는 중 (다시 하기 비교 중이 아님) — 단계 이동 버튼은 검수 버튼으로 대신."""
        return self.review is not None and self._review_redo is None

    def _undo(self):
        if self._review_idle():
            return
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
        if self._review_idle():
            return
        target = min(self.idx, len(CAL_STEPS)) - 1
        while target >= 0 and not self._active(target):
            target -= 1
        if target >= 0:
            self._start(target, fresh=True)

    def _restart_selected(self):
        row = self.idx if self.sc is not None else self.list.currentRow()
        if self._review_idle():                       # 검수 중 '이 단계 다시 하기' = 검수의 '다시 하기'
            if 0 <= row < len(CAL_STEPS) and CAL_STEPS[row].key in self.review:
                self.review_pos = self.review.index(CAL_STEPS[row].key)
                self._review_answer("redo")
            return
        if not (0 <= row < len(CAL_STEPS) and self._active(row)):
            return
        if self.sc is not None or self.between or self._baseline is not None:
            self._start(row, fresh=True)              # 바퀴 도는 중: 지금 바퀴에서 이 단계만 처음부터
        else:
            self._redo_step(row)                      # 끝난 단계: 1바퀴부터

    def _adjustable(self, row: int) -> bool:
        """끝난 개인화 단계 (값이 있음) → 단계 목록에서 0.5dB 씩 직접 다듬기."""
        if not 0 <= row < len(CAL_STEPS) or self.sc is not None or self.between or self.review is not None:
            return False
        st = CAL_STEPS[row]
        return st.dest == "ear" and st.key in self.state.ear.gains and self._active(row)

    def _adjust_done(self, d: float):
        """단계 목록에서 고른 끝난 단계의 게인을 0.5dB 씩 (단계 범위 안) → 바뀐 값으로 다시 들려줌."""
        row = self.list.currentRow()
        if not self._adjustable(row):
            return
        st = self._st(row)
        cur = self.state.ear.gains.get(st.key, 0.0)
        new = round(min(max(cur + d, st.lo), st.hi) * 2) / 2
        if abs(new - cur) < 1e-9:
            self._flash(f"{st.title}: 범위({st.lo:+g} ~ {st.hi:+g} dB) 끝이에요", theme.ORANGE)
            return
        got = self.state.apply_step(st, new)
        self.state.ear_uncertain.discard(st.key)      # 직접 들으며 맞춘 값
        self._show_done(row)
        self._select_row(row)
        lim = "" if abs(got - new) < 0.05 else f" (이웃 단계·합계 제한으로 {got:+.1f})"
        self._flash(f"{st.title}: {cur:+.1f} → {new:+.1f} dB{lim}")

    def _redo_step(self, row: int):
        """한 단계만 1바퀴부터 다시 (바퀴 사이엔 다시 착용). 끝나면 검수."""
        key = CAL_STEPS[row].key
        if self._review_redo is None:
            self._baseline = None                     # 새 개인화로 (이 단계의 '이전 값' = 지금 값)
        self._only_key = key
        self.trials.pop(key, None)
        self.stairs.clear()
        self.pass_no, self.between = 1, False
        self.done_keys = {st.key for st in CAL_STEPS if st.key != key}
        self.idx = -1
        self._start(row, fresh=True)

    def _skip(self):
        if self._review_idle():
            return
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
        self._baseline = None
        self._end_review_state()
        self.review_result.clear()
        self._last_before = {}
        self.state.ear_log = {}
        self.result_box.setVisible(False)
        self._show_pass_buttons(False)
        self.idx = -1
        self._select_row(-1)
        self.state.notify("ear")
        self.pb.stop()
        for lb in (self.hint_lb, self.range_lb, self.round_lb):
            lb.setText("")
        self._idle_intro()
        self._flash("초기화했어요 (공진 위치·좌우 밸런스는 그대로)", theme.BLUE)

    def _set_round_ui(self, on: bool):
        for b in (self.btn_a, self.btn_b, self.btn_pick_a, self.btn_pick_b, self.btn_same, self.btn_confirm):
            b.setEnabled(on)
        self._sync_buttons()

    def _button_mode(self) -> str:
        if self.review is not None and self._review_redo is None and not self.between:
            return "review"
        if self.between:
            return "between"
        if self.sc is not None:
            return "round"
        return "idle"

    def _sync_buttons(self):
        """한 줄 버튼 중 지금 할 수 있는 것만 보이게."""
        if not hasattr(self, "review_btns"):
            return
        mode = self._button_mode()
        for b in self.round_btns:
            b.setVisible(mode == "round")
        if mode == "round":
            self.btn_a.setVisible(not self._band_mode)
            self.btn_b.setVisible(not self._band_mode)
        for b in self.pass_btns:
            b.setVisible(mode == "between")
            b.setEnabled(mode == "between")
        for b in self.review_btns:
            b.setVisible(mode == "review")
            b.setEnabled(mode == "review")
        self.btn_rev_back.setEnabled(mode == "review" and bool(self._review_hist))
        row = self.list.currentRow()
        self.btn_restart.setVisible(mode == "round" or (mode == "idle" and 0 <= row < len(CAL_STEPS)))
        adj = mode == "idle" and self._adjustable(row)
        for b in self.adj_btns:
            b.setVisible(adj)
        self._sync_begin(mode)

    # ---------- 시작 화면 ----------
    def _at_rest(self) -> bool:
        """아무 단계도 안 하고 있음 (시작 화면을 보여도 되는 때)."""
        return self._button_mode() == "idle" and self.idx < 0 and not self._started()

    def _first_todo(self) -> int | None:
        """'개인화 시작/이어서 하기'가 시작할 단계 (다 끝났으면 None).
        프로필에서 불러온 결과만 있으면(이번에 시작 안 함) None → '처음부터 다시'만."""
        if self.trials and not self._started():
            return None
        return next((j for j, s in enumerate(CAL_STEPS) if s.key not in self.done_keys and self._active(j)), None)

    def _started(self) -> bool:
        return bool(self.done_keys) or bool(self.stairs) or self.pass_no > 1

    def _sync_begin(self, mode: str | None = None):
        if not hasattr(self, "btn_begin"):
            return
        mode = mode or self._button_mode()
        nxt = self._first_todo()
        started = self._started()
        idle = mode == "idle" and (self.idx < 0 or nxt is None)
        self.begin_row.setVisible(idle)
        self.btn_begin.setVisible(idle and nxt is not None)
        self.btn_begin.setEnabled(idle and nxt is not None)
        if nxt is not None:
            self.btn_begin.setText(f"▶ 이어서 하기 ({nxt + 1}단계부터)" if started and self.done_keys
                                   else "▶ 개인화 시작")
        has_any = started or bool(self.trials) or bool(self.state.ear.gains)
        self.btn_begin_over.setVisible(idle and has_any)
        self.btn_begin_over.setEnabled(idle and has_any)

    def _idle_intro(self):
        """아무 단계도 안 할 때 가운데 안내 (시작 버튼 위)."""
        n = sum(1 for i in range(len(CAL_STEPS)) if self._active(i))
        if self.trials:                           # 프로필에 저장된 결과가 있음
            self.title_lb.setText("개인화 결과")
            self.hint_lb.setText("아래 표에서 바뀐 값을 확인하세요. 다시 하려면 '처음부터 다시', "
                                 "한 단계만 하려면 왼쪽에서 그 단계를 누르세요.")
        else:
            self.title_lb.setText("개인화를 시작할까요?")
            self.hint_lb.setText(f"{n}단계 × {self.pass_sb.value()}바퀴 · 바퀴마다 다시 착용해요. "
                                 "왼쪽 단계를 누르면 그 단계만 할 수도 있어요.")
        self._sync_begin()

    def _begin(self):
        nxt = self._first_todo()
        if nxt is None:
            return
        sc = self.stairs.get(CAL_STEPS[nxt].key)
        self._start(nxt, fresh=sc is None or sc.done)

    def _begin_over(self):
        self._reset_all()
        if not self.state.ear.gains and not self.trials:     # 확인 창에서 '아니요'면 그대로
            self._begin()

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

    # ================= 공진 위치 찾기 (톤 제너레이터) =================
    def _set_sweep_ui(self, on: bool):
        for w_ in (self.btn_peak, self.btn_notch, self.sc_peak, self.sc_notch, self.sc_tone_down, self.sc_tone_up):
            w_.setEnabled(on)
        self.btn_sweep.setText("■ 톤 끄기" if on else "톤 켜기")
        self.btn_mark_undo.setEnabled(bool(self._marks))
        self.btn_sweep_apply.setEnabled(bool(self._marks))
        self._tone_label()

    def _tone_freq(self) -> float:
        return sweep.slider_to_freq(self.tone_slider.value())

    def _tone_label(self):
        self.tone_lb.setText(f"{self._tone_freq() / 1000:.2f} kHz")

    def _sweep_start(self):
        """'톤 켜기' / '■ 톤 끄기'."""
        if self._sweep_on:
            self._tone_off()
            self.sweep_lb.setText("톤을 껐어요. 표시한 곳은 그대로예요 — '적용'을 누르면 단계가 옮겨가요.")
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
        self._tone = sweep.Tone(level, self._tone_freq())
        self.pb.set_tone(f"tone:{self._sweep_n}", self._tone)
        self.pb.play_chain(self, self.state.sos(ear=ear0), match=False)
        self._sweep_on = True
        self._set_sweep_ui(True)
        self.sweep_lb.setText("슬라이더를 천천히 움직여요. 갑자기 커지거나 쏘는 곳에서 멈추고 ◀ ▶(←/→) 로 가장 센 자리를 맞춘 뒤 "
                              "'여기 튀어요'(Space). 확 작아지는 곳은 '여기 꺼져요'(N). 다 표시하면 '적용'.")

    def _tone_off(self, stop: bool = True):
        self._sweep_on = False
        self._tone = None
        if stop and self.pb.owner is self:
            self.pb.stop()
        self._set_sweep_ui(False)

    def _tone_slider_moved(self, _v: int):
        if self._tone is not None:
            self._tone.set_freq(self._tone_freq())
        self._tone_label()

    def _tone_step(self, n: int):
        if not self._sweep_on:
            return
        self.tone_slider.setValue(sweep.freq_to_slider(sweep.step_freq(self._tone_freq(), n)))

    def _marks_text(self):
        if not self._marks:
            self.marks_lb.setText("")
            return
        pk = [f for k, f in self._marks if k == "peak"]
        nt = [f for k, f in self._marks if k == "notch"]
        parts = []
        if pk:
            parts.append("튐: " + ", ".join(f"{f / 1000:.2f}k" for f in pk))
        if nt:
            parts.append("골: " + ", ".join(f"{f / 1000:.2f}k" for f in nt))
        self.marks_lb.setText("표시한 곳 — " + " · ".join(parts) + "  ('적용'을 누르면 단계가 옮겨가요)")

    def _sweep_mark(self, kind: str):
        if not self._sweep_on:
            return
        f = self._tone_freq()
        self._marks.append((kind, f))
        self._flash(f"{'튐' if kind == 'peak' else '골'} {f / 1000:.2f}kHz 표시", theme.BLUE)
        self._marks_text()
        self._set_sweep_ui(True)

    def _mark_undo(self):
        if self._marks:
            self._marks.pop()
        self._marks_text()
        self._set_sweep_ui(self._sweep_on)

    def _sweep_apply(self):
        if self._sweep_on:
            self._tone_off()
        self.apply_sweep(self._marks)
        self._marks = []
        self._marks_text()
        self._set_sweep_ui(False)

    def _sweep_reset(self):
        if self._sweep_on:
            self._tone_off()
        self._marks = []
        self._marks_text()
        self.apply_sweep([])
        self.sweep_lb.setText("6k·8k·10k 단계를 원래 위치로 돌렸어요.")

    def apply_sweep(self, marks: list[tuple[str, float]]):
        """표시들(종류, 주파수) → 6k·8k·10k 단계 위치 옮기기 + 골 기록. 옮긴 단계는 값을 지움."""
        peaks = sweep.merge([f for k, f in marks if k == "peak"])
        notches = sweep.merge([f for k, f in marks if k == "notch"])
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
        self.bal_band_lb.setText(f"{self.bal_idx + 1}/{len(keys)} · " + (f"{fc / 1000:g}kHz" if fc >= 1000 else f"{fc:g}Hz") + what)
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
            parts.append(f"{k if 'k' in k else k + 'Hz'} {t}" + ("" if k in self.state.balance else "·"))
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
                                "1k(채널 전체) 다음은 낮은 소리(250~700Hz)부터 높은 소리 순서예요. 큰 쪽을 깎기만 해서 클리핑은 없어요.")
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
