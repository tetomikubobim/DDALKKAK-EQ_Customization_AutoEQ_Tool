"""
3단계: 취향 — 저음 → 고음, 단계마다 후보 몇 개를 자유롭게 바꿔 들으며 하나 고르기.
후보 값은 Harman 2025 프리셋(MoA 평균 · C1~C4)에서, 결과는 고른 값 그대로.

- 저음 후보: 프리셋들의 저음 값(DF 대비 +2.0 / +4.2 / +5.6 / +8.8 — C3 8.6·C4 9.0 은 0.4dB 차이라 하나로)
- 고음 후보: 프리셋들의 고음 값(-4.8 / -3.4 / -1.8 / 0)
- 단계마다 결정 1번 (예전: A/B 사다리 + 고를 때마다 순서 바꿔 한 번 더 → 단계당 4~6번, 전체 8~12번이라 너무 많았음).
  후보가 4개뿐이라 사다리의 이점이 작음. 버튼은 적게 → 많이 순서, 값은 고른 뒤에만 보여줌(숫자·'평균' 이름에 끌리지 않게),
  처음 틀어 주는 후보는 무작위. 체감 음량은 등청감 곡선으로 함께 맞춤, 내 음악 추천
- 진행 목록의 '저음 양' / '고음 밝기'를 누르면 그 단계만 다시 (다른 쪽은 지금 값 그대로)
- 기준 타겟: 지금 타겟이 Harman 프리셋(MoA 평균·C1~C4)이면 예전처럼 프리셋 값(DF 대비) 그대로.
  그 밖의 타겟(5128 DF + 틸트, 업로드한 타겟 등)이면 타겟은 그대로 두고 하만 연구의 '그룹 간 차이'(평균 대비)만 씀
  → 후보 = 타겟 기본값 + (그룹 값 − 평균), 결과는 그 타겟의 저음·고음 조정값으로 (틸트·점 편집·기기 보정 그대로)
- 끝나면 고른 (저음, 고음)을 그대로 적용 (MoA 평균 타겟 + 조정값, 기기 보정 그대로). 프리셋과 0.5dB 안이면 그 프리셋으로,
  아니면 가까운 프리셋은 참고로만 표시
"""
from __future__ import annotations

import random
import numpy as np

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QListWidget,
                               QListWidgetItem, QMessageBox, QButtonGroup, QComboBox)

from ..audio.sources import load_signal
from ..core.targets import Pref, preset_levels, level_at, MOA_AVG, MOA_FAMILY
from .common import hint, page_header, callout, Card, button_row, muted_label, confirm_refit
from . import theme
from .theme import role
from .music import MusicPicker, SeekBar

FALLBACK_SIGNAL = "mix"
# 비교 소리 고르기: 음원을 넣은 뒤에도 내장 신호로 돌아갈 수 있게
# 내장 = 합성 믹스(보컬·베이스·드럼·화음, 대중음악 평균 스펙트럼). 드럼만 들으면 저음을 과하게 고르기 쉬워서 뺌
SOURCES = (("music", "내 음악 (위에서 고른 곡)"), ("mix", "내장: 합성 믹스 (보컬·베이스·드럼·화음)"))

STEP_INFO = {
    "bass": ("저음 양", "버튼을 바꿔 가며 들어 보고 킥·베이스의 양이 가장 좋은 걸 골라 주세요. 체감 음량은 맞춰 뒀어요."),
    "treble": ("고음 밝기", "버튼을 바꿔 가며 들어 보고 보컬·심벌의 밝기가 가장 좋은 걸 골라 주세요. 체감 음량은 맞춰 뒀어요."),
}
AXIS = {"bass": ("저음 적게", "저음 많이"), "treble": ("어둡게", "밝게")}
MAX_CANDS = 5


class PreferenceTab(QWidget):
    def __init__(self, state, playback, music=None, parent=None):
        super().__init__(parent)
        self.state = state
        self.pb = playback
        self.music = music
        self.stage: str | None = None      # None | "bass" | "treble" | "done"
        self.levels: dict[str, list[float]] = {}
        self.chosen: dict[str, float] = {}
        self.cur: int | None = None         # 지금 듣는 후보 번호
        self._queue: list[str] = []         # 이번에 할 남은 단계 (처음부터 = 저음 → 고음, 한 단계만 = [])
        self._rng = random.Random()
        self.result = None                  # (이름, spec, Pref)
        self.refs: list[str] = []           # 결과와 가까운 프리셋 (참고용)
        self._in_round = False
        self._avg: Pref | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.SP3)
        lay.addWidget(page_header(
            "취향 — 저음·고음 고르기",
            "후보를 바꿔 가며 듣고 가장 좋은 걸 하나 고르면 돼요. 내 음악으로 하는 걸 추천해요 (연구도 실제 음악으로 했어요).",
            help_text="저음 양 → 고음 밝기 순서로, 단계마다 후보 버튼을 자유롭게 바꿔 들으며 하나를 골라요. 후보 값은 Harman 2025 "
                      "연구의 청취자 그룹(C1~C4)·평균 값이고, 끝나면 고른 값이 그대로 타겟이 돼요 (가까운 프리셋은 참고로 보여줘요). "
                      "체감 음량은 맞춰 뒀어요. 한쪽만 다시 하려면 진행 목록에서 '저음 양' / '고음 밝기'를 누르세요."))
        self.kind_lb = callout("")              # 헤드폰 안내 — 비면 숨김 (_update_kind_note)
        self.kind_lb.setVisible(False)
        lay.addWidget(self.kind_lb)

        # ---------- 카드: 비교 소리 ----------
        src = Card("비교 소리")
        mh = QHBoxLayout()
        if music is not None:
            self.picker = MusicPicker(music)
            self.btn_music = self.picker.btn_add
            mh.addWidget(self.picker, 1)
        else:
            self.btn_music = QPushButton("음원 업로드")
            mh.addWidget(self.btn_music)
        self.music_lb = hint(music.label if music else "")
        mh.addWidget(self.music_lb, 1)
        src.body.addLayout(mh)
        sh = QHBoxLayout()
        sh.setSpacing(theme.SP2)
        sh.addWidget(muted_label("들을 소리"))
        self.src_cb = QComboBox()
        for key, label in SOURCES:
            self.src_cb.addItem(label, key)
        self.src_cb.setToolTip("음원을 넣은 뒤에도 내장 신호로 바꿔 비교할 수 있어요. 비교 중에 바꾸면 바로 바뀌어요.")
        sh.addWidget(self.src_cb)
        # 곡 재생바: 내 음악으로 비교할 때 원하는 구간(후렴·베이스 라인 등)으로 옮겨 들을 수 있게
        self.seek = SeekBar(self.pb, self._seek_active)
        self.seek.setToolTip("내 음악으로 비교할 때 곡 위치를 옮겨요. A/B 를 바꿔도 같은 위치에서 이어져요.")
        sh.addSpacing(theme.SP3)
        sh.addWidget(self.seek)
        self.src_lb = hint("")
        sh.addWidget(self.src_lb, 1)
        src.body.addLayout(sh)
        lay.addWidget(src)
        has_music = music is not None and (music.x is not None or music.path is not None)
        self.src_cb.setCurrentIndex(0 if has_music else 1)
        self.seek.setVisible(self.src_cb.currentData() == "music")

        # ---------- 아래: 진행 카드 · 비교 카드 ----------
        body = QHBoxLayout()
        body.setSpacing(theme.SP3)
        steps = Card("진행")
        steps.setFixedWidth(290)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        steps.body.addWidget(self.list, 1)
        steps.body.addWidget(hint("단계를 누르면 그 단계만 다시 골라요."))
        self.btn_reset = QPushButton("취향 초기화")
        role(self.btn_reset, "danger")
        self.btn_reset.setToolTip("저음·고음을 MoA 평균(프리셋이 아닌 타겟은 그 타겟 기본값)으로 되돌려요. "
                                  "기기 보정·개인화는 그대로")
        steps.body.addLayout(button_row(None, self.btn_reset))
        body.addWidget(steps)

        cmp_card = Card()
        cmp_card.setMaximumWidth(760)
        right = cmp_card.body
        right.setSpacing(theme.SP2)
        self.title_lb = QLabel("‘취향 맞추기 시작’을 눌러 주세요")
        role(self.title_lb, "title")
        right.addWidget(self.title_lb)
        self.hint_lb = hint("", autohide=True)
        right.addWidget(self.hint_lb)
        self.round_lb = QLabel("")
        right.addWidget(self.round_lb)
        right.addSpacing(theme.SP1)

        # 후보 버튼: 적게 → 많이 순서. 누르면 그 후보로 바로 바뀜 (곡 위치 그대로)
        lh = QHBoxLayout()
        lh.setSpacing(theme.SP2)
        self.cand_grp = QButtonGroup(self)
        self.cand_grp.setExclusive(True)
        self.cand_btns: list[QPushButton] = []
        for i in range(MAX_CANDS):
            b = QPushButton(str(i + 1))
            b.setCheckable(True)
            b.setMinimumHeight(44)
            self.cand_grp.addButton(b)
            lh.addWidget(b)
            b.clicked.connect(lambda _=False, i=i: self._listen(i))
            self.cand_btns.append(b)
        right.addLayout(lh)
        ax = QHBoxLayout()
        self.axis_lo, self.axis_hi = muted_label(""), muted_label("")
        ax.addWidget(self.axis_lo)
        ax.addStretch(1)
        ax.addWidget(self.axis_hi)
        right.addLayout(ax)
        self.btn_start = QPushButton("취향 맞추기 시작")
        role(self.btn_start, "primary")
        self.btn_choose = QPushButton("✔ 이걸로 할게요")
        role(self.btn_choose, "primary")
        self.btn_choose.setToolTip("지금 듣는 후보로 이 단계를 정해요")
        self.btn_undo = QPushButton("↶ 이전 단계")
        role(self.btn_undo, "ghost")
        self.btn_undo.setToolTip("저음을 다시 골라요 (고음 단계에서)")
        right.addLayout(button_row(self.btn_start, self.btn_choose, self.btn_undo))
        self.flash_lb = QLabel("")
        right.addWidget(self.flash_lb)
        self.result_lb = QLabel("")
        self.result_lb.setWordWrap(True)
        self.result_lb.setStyleSheet(f"font-weight: 600; color: {theme.GREEN};")
        right.addWidget(self.result_lb)
        right.addStretch(1)
        body.addWidget(cmp_card, 1)
        body.addStretch(0)
        lay.addLayout(body, 1)

        if music is None:
            self.btn_music.clicked.connect(self._open_music)
        self.btn_start.clicked.connect(self.start)
        self.btn_choose.clicked.connect(self.choose)
        self.btn_undo.clicked.connect(self.undo)
        self.list.itemClicked.connect(lambda it: self._on_list_row(self.list.row(it)))
        for i in range(MAX_CANDS):                     # 숫자 키 = 그 후보 듣기
            QShortcut(QKeySequence(str(i + 1)), self, activated=lambda i=i: self._listen(i))
        self.btn_reset.clicked.connect(lambda: self.reset())
        if music is not None:
            music.listeners.append(self._on_music)
        self.src_cb.currentIndexChanged.connect(self._on_src)
        self.pb.listeners.append(self._on_owner)
        state.subscribe(self._on_state)
        self._done_now: set[str] = set()
        self._full = True
        self._fill_list()
        self._set_round_ui()
        self._update_kind_note()

    def _update_kind_note(self):
        """헤드폰: 연구가 이어폰 대상이라 참고용이라는 안내."""
        if self.state.kind == "HP":
            self.kind_lb.setText("헤드폰 안내 — 후보 간 차이는 이어폰 연구(Harman 2025) 값이라 헤드폰엔 참고용이에요. "
                                 "지금 타겟은 그대로 두고 저음·고음 조정값만 바꿔요.")
        else:
            self.kind_lb.setText("")
        self.kind_lb.setVisible(bool(self.kind_lb.text()))

    def _on_state(self, what):
        self._update_kind_note()
        # 새 프로필 / 프로필 불러오기: 지난 결과·진행 중이던 비교는 지움
        if what != "all":
            return
        if self.pb.owner is self:
            self.pb.stop()
        self.stage, self.cur, self.result = None, None, None
        self.chosen, self._queue = {}, []
        g = self.state.group_result
        self.title_lb.setText("‘취향 맞추기 시작’을 눌러 주세요")
        self.hint_lb.setText(f"이 프로필의 지난 결과: {g}" if g else "")
        self.round_lb.setText("")
        self.result_lb.setText("")
        self._set_round_ui()
        self._fill_list()

    # ---------- 음원 ----------
    def _open_music(self):
        if self.music is not None:
            self.music.open_dialog(self)

    def _on_music(self):
        self.music_lb.setText(self.music.label)
        if self._in_round:
            return
        if self.music.x is not None and self.src_cb.currentData() != "music":
            self.src_cb.setCurrentIndex(0)              # 새 곡을 고르면 그 곡으로 (→ _on_src 가 다시 틀어 줌)
            return
        if self.stage in ("bass", "treble") and self.pb.owner is self:
            self._play()

    def _on_src(self, _i=None):
        self.seek.setVisible(self.src_cb.currentData() == "music")
        if self.stage in ("bass", "treble") and self.pb.owner is self:
            self._play()

    def _seek_active(self) -> bool:
        key = self.pb.source_key
        return self.pb.owner is self and isinstance(key, str) and key.startswith("music:")

    def _source(self):
        want = self.src_cb.currentData()
        if want == "music":
            m = self.music.get() if self.music is not None else None
            if m is not None:
                self.src_lb.setText("")
                return m
            self.src_lb.setText("고른 곡이 없어서 내장 합성 믹스로 비교해요. 실제 곡을 추천해요.")
            want = FALLBACK_SIGNAL
        else:
            self.src_lb.setText("")
        return f"sig:{want}", load_signal(want)

    # ---------- 화면 ----------
    def _fill_list(self):
        self.list.clear()
        for key in ("bass", "treble"):
            name = STEP_INFO[key][0]
            v = self.chosen.get(key)
            if v is None and self.stage is None and self.state.target is not None:
                v = getattr(self.state.pref, key)          # 아직 안 했으면 지금 값
            mark = "▶ " if self.stage == key else "   "
            it = QListWidgetItem(f"{mark}{name}: " + ("—" if v is None else self._val_text(key, v)))
            it.setToolTip(f"눌러서 {name}만 다시 골라요 (다른 쪽은 지금 값 그대로)")
            self.list.addItem(it)
        if self.result is not None:
            n, _s, p = self.result
            self.list.addItem(QListWidgetItem(f"✔ 결과: {n}"))
            refs = self.refs or [n]
            if refs != [n]:
                self.list.addItem(QListWidgetItem(f"    참고: 가까운 그룹 {' · '.join(refs)}"))

    def _relative_mode(self) -> bool:
        """지금 타겟이 Harman 프리셋이 아니면 '타겟 그대로 + 그룹 차이'."""
        t = self.state.target
        return t is not None and not t.is_moa

    def _val_text(self, key: str, v: float) -> str:
        if self._relative_mode():
            return f"타겟 대비 {v - getattr(self.state.pref_base, key):+.1f} dB"
        return f"DF 대비 {v:+.1f} dB"

    def _set_round_ui(self):
        active = self.stage in ("bass", "treble")
        n = len(self.levels.get(self.stage, [])) if active else 0
        for i, b in enumerate(self.cand_btns):
            b.setVisible(i < n or not active and i < 4)
            b.setEnabled(active and i < n)
            if not active:
                b.setChecked(False)
        lo, hi = AXIS.get(self.stage, ("", "")) if active else ("", "")
        self.axis_lo.setText(f"← {lo}" if lo else "")
        self.axis_hi.setText(f"{hi} →" if hi else "")
        self.btn_choose.setEnabled(active and self.cur is not None)
        self.btn_choose.setVisible(active)
        self.btn_undo.setVisible(active)
        self.btn_start.setText("처음부터 다시" if active else "취향 맞추기 시작")
        want = "ghost" if active else "primary"
        if self.btn_start.property("role") != want:
            role(self.btn_start, want)
            try:                                   # 역할이 바뀌면 스타일 다시 입힘
                self.btn_start.style().unpolish(self.btn_start)
                self.btn_start.style().polish(self.btn_start)
            except Exception:  # noqa: BLE001 — 테스트용 가짜 Qt
                pass
        self.btn_undo.setEnabled(active and self.stage == "treble" and "bass" in self._done_now)

    def _flash(self, text: str, color: str = theme.GREEN):
        self.flash_lb.setText(text)
        self.flash_lb.setStyleSheet(f"color: {color};")
        QTimer.singleShot(2500, lambda: self.flash_lb.setText(""))

    # ---------- 진행 ----------
    def _prepare(self) -> bool:
        """시작 전 준비: 후보 값 사다리. Harman 프리셋 타겟이면 프리셋 기준(DF, 틸트 0)으로 기기 보정, 그 밖은 타겟 그대로."""
        st = self.state
        if st.target is None:
            QMessageBox.information(self, "취향", "먼저 기기 보정 탭에서 타겟을 골라 주세요.")
            return False
        if self._relative_mode():
            # 타겟은 그대로: 후보 = 타겟 기본값 + (그룹 값 − 평균)
            base = st.pref_base
            grp_b = preset_levels([p[0] for _, p, _ in MOA_FAMILY])
            grp_t = preset_levels([p[1] for _, p, _ in MOA_FAMILY])
            self.levels = {"bass": [round(base.bass + v - MOA_AVG[0], 2) for v in grp_b],
                           "treble": [round(base.treble + v - MOA_AVG[1], 2) for v in grp_t]}
            self._avg = Pref(base.bass, base.treble, st.pref.mid)
            if st.fit is None:
                QMessageBox.information(self, "기기 보정 없음",
                                        "측정치가 없어서 기기 보정 없이 비교해요. 1번 탭에서 FR 을 올리면 더 정확해요.")
            self.result = None
            self.result_lb.setText("")
            self._done_now = set()
            return True
        cands = self.state.pref_candidates()
        if not cands:
            QMessageBox.information(self, "취향", "Harman 2025 프리셋(MoA·C1~C4)은 5128 측정 장비에서만 쓸 수 있어요.")
            return False
        avg = cands[0]
        if not st.pref_ready():
            # 프리셋들은 DF + 틸트 0 기준이라 그 기준으로 기기 보정을 맞춰 둠
            refit = confirm_refit(self, st)
            st.apply_candidate(avg[1], avg[2])
            if st.measurement is not None and refit:
                try:
                    st.run_fit()
                except Exception:  # noqa: BLE001
                    pass
            self._flash("프리셋과 같은 기준(DF, 틸트 0)으로 기기 보정을 다시 맞췄어요", theme.BLUE)
        if st.fit is None:
            QMessageBox.information(self, "기기 보정 없음",
                                    "측정치가 없어서 기기 보정 없이 비교해요. 1번 탭에서 FR 을 올리면 더 정확해요.")
        self.levels = {"bass": preset_levels([p.bass for _, _, p in cands]),
                       "treble": preset_levels([p.treble for _, _, p in cands])}
        self._avg = avg[2]
        self.result = None
        self.result_lb.setText("")
        self._done_now: set[str] = set()
        return True

    def start(self):
        """처음부터: 저음 → 고음."""
        if not self._prepare():
            return
        self.chosen = {}
        self._queue = ["treble"]
        self._full = True
        self._start_step("bass")

    def start_only(self, key: str):
        """한 단계만 다시: 다른 쪽은 지금 취향 값 그대로."""
        if not self._prepare():
            return
        other = "treble" if key == "bass" else "bass"
        self.chosen = {other: round(getattr(self.state.pref, other), 2)}
        self._queue = []
        self._full = False
        self._start_step(key)

    def _on_list_row(self, row: int):
        if row in (0, 1):
            self.start_only(("bass", "treble")[row])

    def _start_step(self, key: str):
        self.stage = key
        self.cur = self._rng.randrange(len(self.levels[key]))   # 처음 틀어 주는 후보는 무작위 (첫 소리에 끌리지 않게)
        self._play()

    def _pref_for(self, key: str, idx: float) -> Pref:
        avg = self._avg or Pref()
        bass = self.chosen.get("bass", avg.bass)
        treble = self.chosen.get("treble", avg.treble)
        if key == "bass":
            bass = level_at(self.levels["bass"], idx)
        else:
            treble = level_at(self.levels["treble"], idx)
        return Pref(bass, treble, 0.0)

    def _play(self):
        """이 단계 후보들을 (체감 음량을 함께 맞춰) 넣고 지금 후보를 틀기."""
        self._in_round = True                   # 곡을 처음 불러오는 중 _on_music 이 다시 부르지 않게
        try:
            key, x = self._source()
        finally:
            self._in_round = False
        self.pb.set_source(key, x)
        lv = self.levels[self.stage]
        self.pb.prepare_multi(self, [self.state.sos(pref=self._pref_for(self.stage, i)) for i in range(len(lv))],
                              match="equal")
        name, desc = STEP_INFO[self.stage]
        if self._full:
            self.title_lb.setText(f"{1 if self.stage == 'bass' else 2}/2. {name}")
        else:
            self.title_lb.setText(f"{name} (이 단계만 다시)")
        self.hint_lb.setText(desc)
        self.round_lb.setText(f"후보 {len(lv)}개 — 바꿔 가며 들어 보고 '이걸로 할게요'")
        self._listen(self.cur)
        self._fill_list()

    def _listen(self, i: int):
        if self.stage not in ("bass", "treble") or not 0 <= i < len(self.levels[self.stage]):
            return
        if self.pb.owner is not self:
            self.cur = i
            self._play()                           # 다른 탭이 재생을 가져갔으면 다시 넣기
            return
        self.cur = i
        self.pb.play_multi(self, i)
        self.cand_btns[i].setChecked(True)
        self._set_round_ui()

    def choose(self):
        """지금 듣는 후보로 이 단계를 정함."""
        if self.stage not in ("bass", "treble") or self.cur is None:
            return
        key = self.stage
        self.chosen[key] = round(self.levels[key][self.cur], 2)
        self._done_now.add(key)
        self._flash(f"✔ {STEP_INFO[key][0]}: DF 대비 {self.chosen[key]:+.1f} dB")
        if self._queue:
            self._start_step(self._queue.pop(0))
        else:
            self._done()

    def undo(self):
        """고음 단계에서 저음으로 돌아가기 (이번에 고른 저음은 지움)."""
        if self.stage != "treble" or "bass" not in self._done_now:
            return
        self._done_now.discard("bass")
        self.chosen.pop("bass", None)
        self._queue = ["treble"]
        self._start_step("bass")

    def _done(self):
        self.stage = "done"
        self.cur = None
        if self._relative_mode():
            self._done_relative()
            return
        n, spec, p, refs = self.state.pref_result(self.chosen["bass"], self.chosen["treble"])
        self.result = (n, spec, p)
        self.refs = refs
        self.state.apply_candidate(spec, p, label=n)
        self.title_lb.setText("완료")
        if refs == [n]:
            self.hint_lb.setText("고른 저음·고음이 이 프리셋과 거의 같아서(0.5dB 안) 프리셋 그대로 적용했어요. "
                                 "다시 하려면 ‘취향 맞추기 시작’, 한쪽만 다시 하려면 진행 목록에서 그 단계를 누르세요.")
            ref_txt = ""
        else:
            self.hint_lb.setText("고른 저음·고음을 그대로 타겟에 적용했어요 (MoA 평균 타겟 기준 조정값으로 들어가요). "
                                 "가까운 프리셋은 참고용이에요. 다시 하려면 ‘취향 맞추기 시작’, 한쪽만 다시 하려면 진행 목록에서 그 단계를 누르세요.")
            ref_txt = f"  ·  가까운 프리셋(참고): {' · '.join(refs)}"
        self.round_lb.setText("")
        self.result_lb.setText(f"결과: {n}  ·  저음 {p.bass:+.1f}  고음 {p.treble:+.1f} (DF 대비){ref_txt}")
        self.pb.play_chain(self, self.state.sos(), match=False)
        self._set_round_ui()
        self._fill_list()

    def _done_relative(self):
        """타겟 그대로, 고른 값을 그 타겟의 저음·고음 조정값으로. 가까운 그룹(평균 대비 차이)은 참고로."""
        st = self.state
        base = st.pref_base
        db, dt = self.chosen["bass"] - base.bass, self.chosen["treble"] - base.treble
        st.pref = Pref(self.chosen["bass"], self.chosen["treble"], st.pref.mid)
        near = sorted((float(np.hypot(p[0] - MOA_AVG[0] - db, p[1] - MOA_AVG[1] - dt)), n) for n, p, _ in MOA_FAMILY)
        refs = [n for d, n in near if d <= near[0][0] + 0.5]
        name = f"취향: 저음 {db:+.1f} · 고음 {dt:+.1f} (하만 그룹 차이 · {st.target.name} 기준)"
        st.group_result = name
        self.result = (name, st.target, st.pref)
        self.refs = refs
        st.notify("pref_live")
        self.title_lb.setText("완료")
        self.hint_lb.setText("타겟은 그대로 두고 고른 저음·고음을 조정값으로 넣었어요. "
                             "다시 하려면 ‘취향 맞추기 시작’, 한쪽만 다시 하려면 진행 목록에서 그 단계를 누르세요.")
        self.round_lb.setText("")
        self.result_lb.setText(f"결과: 저음 {db:+.1f} · 고음 {dt:+.1f} dB (타겟 대비)  ·  가까운 그룹(참고): {' · '.join(refs)}")
        self.pb.play_chain(self, st.sos(), match=False)
        self._set_round_ui()
        self._fill_list()

    def reset(self, ask: bool = True):
        """취향만 초기화: 진행 중 비교·결과를 지우고 MoA 평균(또는 타겟 기본값)으로."""
        if ask:
            r = QMessageBox.question(self, "취향 초기화",
                                     "저음·고음을 기본값(MoA 평균)으로 되돌릴까요?\n(기기 보정·개인화는 그대로예요)")
            if r != QMessageBox.StandardButton.Yes:
                return
        if self.pb.owner is self:
            self.pb.stop()
        self.stage, self.cur, self.result = None, None, None
        self.chosen, self.refs, self._queue = {}, [], []
        self.state.reset_pref()
        p = self.state.pref
        self.title_lb.setText("초기화했어요. ‘취향 맞추기 시작’을 누르면 다시 해요")
        self.hint_lb.setText(f"지금 취향: 저음 {p.bass:+.1f} · 고음 {p.treble:+.1f} (DF 대비)")
        self.round_lb.setText("")
        self.result_lb.setText("")
        self._set_round_ui()
        self._fill_list()

    def _on_owner(self, owner):
        if owner is not self:
            for b in self.cand_btns:
                b.setChecked(False)
