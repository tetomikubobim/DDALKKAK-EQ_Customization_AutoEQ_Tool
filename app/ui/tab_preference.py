"""
3단계: 취향 — 저음 → 고음 A/B. 후보 값은 Harman 2025 프리셋(MoA 평균 · C1~C4)에서, 결과는 고른 값 그대로.

- 저음 후보: 프리셋들의 저음 값(DF 대비 +2.0 / +4.2 / +5.6 / +8.8 — C3 8.6·C4 9.0 은 0.4dB 차이라 하나로)
- 고음 후보: 프리셋들의 고음 값(-4.8 / -3.4 / -1.8 / 0)
- 각 단계: 처음에 '평균 vs 위', '평균 vs 아래'를 둘 다 (순서 무작위) → 방향을 정하고 그쪽으로 한 칸씩
  (구분이 안 되면 평균 그대로 — 예전엔 첫 비교가 '평균 vs 위'뿐이라 '차이 없음'이면 위쪽 중간값으로 치우침)
  체감 음량은 등청감 곡선으로 맞춤, 내 음악 추천
- 끝나면 고른 (저음, 고음)을 그대로 적용 (MoA 평균 타겟 + 조정값, 기기 보정 그대로). 프리셋과 0.5dB 안이면 그 프리셋으로,
  아니면 가까운 프리셋은 참고로만 표시
"""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QListWidget,
                               QListWidgetItem, QMessageBox, QButtonGroup, QComboBox)

from ..audio.sources import load_signal
from ..core.calibration import BracketLadder
from ..core.targets import Pref, preset_levels, level_at
from .common import heading, hint
from . import theme
from .theme import role
from .music import MusicPicker

FALLBACK_SIGNAL = "mix"
# 비교 소리 고르기: 음원을 넣은 뒤에도 내장 신호로 돌아갈 수 있게
# 내장 = 합성 믹스(보컬·베이스·드럼·화음, 대중음악 평균 스펙트럼). 드럼만 들으면 저음을 과하게 고르기 쉬워서 뺌
SOURCES = (("music", "내 음악 (위에서 고른 곡)"), ("mix", "내장: 합성 믹스 (보컬·베이스·드럼·화음)"))

STEP_INFO = {
    "bass": ("저음 양", "킥·베이스의 양이 더 좋은 쪽을 골라 주세요. 체감 음량은 맞춰 뒀어요."),
    "treble": ("고음 밝기", "보컬·심벌의 밝기가 더 좋은 쪽을 골라 주세요. 체감 음량은 맞춰 뒀어요."),
}


class PreferenceTab(QWidget):
    def __init__(self, state, playback, music=None, parent=None):
        super().__init__(parent)
        self.state = state
        self.pb = playback
        self.music = music
        self.stage: str | None = None      # None | "bass" | "treble" | "done"
        self.levels: dict[str, list[float]] = {}
        self.chosen: dict[str, float] = {}
        self.sc: BracketLadder | None = None
        self.slots = None
        self.result = None                  # (이름, spec, Pref)
        self.refs: list[str] = []           # 결과와 가까운 프리셋 (참고용)
        self._in_round = False
        self._pending: float | None = None  # 첫 선택(확인 대기): 순서를 바꿔 한 번 더 물어서 같을 때만 이동

        lay = QVBoxLayout(self)
        lay.addWidget(heading("취향 — 저음·고음 고르기 (후보는 Harman 2025 프리셋 값)"))
        lay.addWidget(hint(
            "저음 양 → 고음 밝기 순서로 두 소리 중 더 좋은 쪽을 골라요. 후보 값은 Harman 2025 연구의 "
            "청취자 그룹(C1~C4)·평균 값이고, 끝나면 고른 값이 그대로 타겟이 돼요 (가까운 프리셋은 참고로 보여줘요). "
            "체감 음량은 맞춰 뒀어요. 내 음악으로 하는 걸 추천해요 (연구도 실제 음악으로 했어요)."))
        self.kind_lb = hint("")
        self.kind_lb.setStyleSheet(f"color: {theme.ORANGE};")
        lay.addWidget(self.kind_lb)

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
        lay.addLayout(mh)
        sh = QHBoxLayout()
        sh.addWidget(QLabel("비교 소리"))
        self.src_cb = QComboBox()
        for key, label in SOURCES:
            self.src_cb.addItem(label, key)
        self.src_cb.setToolTip("음원을 넣은 뒤에도 내장 신호로 바꿔 비교할 수 있어요. 비교 중에 바꾸면 바로 바뀌어요.")
        sh.addWidget(self.src_cb)
        self.src_lb = hint("")
        sh.addWidget(self.src_lb, 1)
        lay.addLayout(sh)
        has_music = music is not None and (music.x is not None or music.path is not None)
        self.src_cb.setCurrentIndex(0 if has_music else 1)

        body = QHBoxLayout()
        self.list = QListWidget()
        self.list.setMinimumWidth(320)
        body.addWidget(self.list)
        right = QVBoxLayout()
        self.title_lb = QLabel("‘취향 맞추기 시작’을 눌러 주세요")
        role(self.title_lb, "title")
        right.addWidget(self.title_lb)
        self.hint_lb = hint("")
        right.addWidget(self.hint_lb)
        self.round_lb = QLabel("")
        right.addWidget(self.round_lb)

        lh = QHBoxLayout()
        self.btn_a = QPushButton("A 듣기")
        self.btn_b = QPushButton("B 듣기")
        grp = QButtonGroup(self)
        grp.setExclusive(True)
        for b in (self.btn_a, self.btn_b):
            b.setCheckable(True)
            grp.addButton(b)
            lh.addWidget(b)
        right.addLayout(lh)
        ph = QHBoxLayout()
        self.btn_pick_a = QPushButton("A가 더 좋아요")
        self.btn_pick_b = QPushButton("B가 더 좋아요")
        self.btn_same = QPushButton("차이 없음")
        for b in (self.btn_pick_a, self.btn_pick_b, self.btn_same):
            ph.addWidget(b)
        right.addLayout(ph)
        ch = QHBoxLayout()
        self.btn_start = QPushButton("취향 맞추기 시작")
        role(self.btn_start, "primary")
        self.btn_undo = QPushButton("↶ 되돌리기")
        self.btn_confirm = QPushButton("✔ 여기서 확정")
        self.btn_confirm.setToolTip("지금 값으로 이 단계를 끝내요 (아직 안 골랐으면 평균 값)")
        self.btn_reset = QPushButton("취향 초기화")
        self.btn_reset.setToolTip("저음·고음을 MoA 평균(프리셋이 아닌 타겟은 그 타겟 기본값)으로 되돌려요. "
                                  "기기 보정·개인화는 그대로")
        for b in (self.btn_start, self.btn_undo, self.btn_confirm, self.btn_reset):
            ch.addWidget(b)
        right.addLayout(ch)
        self.flash_lb = QLabel("")
        right.addWidget(self.flash_lb)
        self.result_lb = QLabel("")
        self.result_lb.setStyleSheet(f"font-weight: 600; color: {theme.GREEN};")
        right.addWidget(self.result_lb)
        right.addStretch(1)
        body.addLayout(right, 1)
        lay.addLayout(body, 1)

        if music is None:
            self.btn_music.clicked.connect(self._open_music)
        self.btn_start.clicked.connect(self.start)
        self.btn_a.clicked.connect(lambda: self._listen(0))
        self.btn_b.clicked.connect(lambda: self._listen(1))
        self.btn_pick_a.clicked.connect(lambda: self.pick("A"))
        self.btn_pick_b.clicked.connect(lambda: self.pick("B"))
        self.btn_same.clicked.connect(lambda: self.pick("same"))
        self.btn_undo.clicked.connect(self.undo)
        self.btn_confirm.clicked.connect(self.confirm)
        self.btn_reset.clicked.connect(lambda: self.reset())
        if music is not None:
            music.listeners.append(self._on_music)
        self.src_cb.currentIndexChanged.connect(self._on_src)
        self.pb.listeners.append(self._on_owner)
        state.subscribe(self._on_state)
        self._fill_list()
        self._set_round_ui()
        self._update_kind_note()

    def _update_kind_note(self):
        """헤드폰: 연구가 이어폰 대상이라 참고용이라는 안내 (기본 타겟은 Warm DF, 시작하면 MoA 평균 기준으로 바뀜)."""
        if self.state.kind == "HP":
            self.kind_lb.setText("헤드폰 안내 — 이 후보들은 이어폰 연구(Harman 2025) 값이라 헤드폰엔 참고용이에요. "
                                 "시작하면 기본 타겟(5128 DF + 틸트 -1) 대신 연구 평균(MoA) 기준으로 바뀌고 AutoEQ 를 다시 해요. "
                                 "돌아가려면 기기 보정 탭에서 '5128 DF' 를 고르세요.")
        else:
            self.kind_lb.setText("")

    def _on_state(self, what):
        self._update_kind_note()
        # 새 프로필 / 프로필 불러오기: 지난 결과·진행 중이던 비교는 지움
        if what != "all":
            return
        if self.pb.owner is self:
            self.pb.stop()
        self.stage, self.sc, self.slots, self.result = None, None, None, None
        self.chosen = {}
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
            self._round()

    def _on_src(self, _i=None):
        if self.stage in ("bass", "treble") and self.pb.owner is self:
            self._round()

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
            mark = "▶ " if self.stage == key else "   "
            self.list.addItem(QListWidgetItem(f"{mark}{name}: " + ("—" if v is None else f"DF 대비 {v:+.1f} dB")))
        if self.result is not None:
            n, _s, p = self.result
            self.list.addItem(QListWidgetItem(f"✔ 결과: {n}  (저음 {p.bass:+.1f} · 고음 {p.treble:+.1f})"))
            refs = self.refs or [n]
            if refs != [n]:
                self.list.addItem(QListWidgetItem(f"    참고: 가까운 프리셋 {' · '.join(refs)}"))

    def _set_round_ui(self):
        active = self.stage in ("bass", "treble")
        for b in (self.btn_a, self.btn_b, self.btn_pick_a, self.btn_pick_b, self.btn_same, self.btn_confirm):
            b.setEnabled(active)
        self.btn_undo.setEnabled(active and self.sc is not None and (self._pending is not None or self.sc.can_undo()))

    def _flash(self, text: str, color: str = theme.GREEN):
        self.flash_lb.setText(text)
        self.flash_lb.setStyleSheet(f"color: {color};")
        QTimer.singleShot(2500, lambda: self.flash_lb.setText(""))

    # ---------- 진행 ----------
    def start(self):
        cands = self.state.pref_candidates()
        if not cands:
            QMessageBox.information(self, "취향", "Harman 2025 프리셋(MoA·C1~C4)은 5128 측정 장비에서만 쓸 수 있어요.")
            return
        st = self.state
        avg = cands[0]
        if not st.pref_ready():
            # 프리셋들은 DF + 틸트 0 기준이라 그 기준으로 기기 보정을 맞춰 둠
            st.apply_candidate(avg[1], avg[2])
            if st.measurement is not None:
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
        self.chosen = {}
        self.result = None
        self.result_lb.setText("")
        self._avg = avg[2]
        self._start_step("bass")

    def _start_step(self, key: str):
        self.stage = key
        lv = self.levels[key]
        start_val = getattr(self._avg, key)
        start = min(range(len(lv)), key=lambda i: abs(lv[i] - start_val))
        # 처음엔 평균 vs 위, 평균 vs 아래를 둘 다 (순서 무작위) → 방향을 정한 뒤 그쪽으로만
        self.sc = BracketLadder(len(lv), start)
        self._pending = None
        if self.sc.done:
            self._finish_step()
            return
        self._round()

    def _pref_for(self, key: str, idx: float) -> Pref:
        bass = self.chosen.get("bass", self._avg.bass)
        treble = self.chosen.get("treble", self._avg.treble)
        if key == "bass":
            bass = level_at(self.levels["bass"], idx)
        else:
            treble = level_at(self.levels["treble"], idx)
        return Pref(bass, treble, 0.0)

    def _round(self):
        self._in_round = True                   # 곡을 처음 불러오는 중 _on_music 이 다시 부르지 않게
        try:
            key, x = self._source()
        finally:
            self._in_round = False
        self.pb.set_source(key, x)
        sc = self.sc
        pa, pb_ = self._pref_for(self.stage, sc.value_a), self._pref_for(self.stage, sc.value_b)
        va, vb = getattr(pa, self.stage), getattr(pb_, self.stage)
        name, desc = STEP_INFO[self.stage]
        self.title_lb.setText(f"{'1' if self.stage == 'bass' else '2'}/2. {name}")
        self.hint_lb.setText(desc)
        if self._pending is None:
            self.round_lb.setText(f"비교 {sc.rounds + 1}번째    (A/B 차이 {abs(va - vb):.1f} dB)")
        else:
            self.round_lb.setText(f"비교 {sc.rounds + 1}번째 — 확인: A/B 순서를 바꿨어요. 한 번 더 골라 주세요")
        self.slots = self.pb.play_ab(self, self.state.sos(pref=pa), self.state.sos(pref=pb_),
                                     start="A", match="equal")
        self.btn_a.setChecked(True)
        self._set_round_ui()
        self._fill_list()

    def _listen(self, which: int):
        if self.stage in ("bass", "treble") and self.pb.owner is not self:
            self._round()                          # 다른 탭이 재생을 가져갔으면 다시 틀기
        if not self.slots:
            return
        self.pb.select(self.slots[which])
        (self.btn_a if which == 0 else self.btn_b).setChecked(True)

    def pick(self, which: str):
        """
        한 번 고른 걸로는 안 움직임: 같은 두 소리를 A/B 순서만 바꿔 한 번 더 들려주고
        두 번 다 같은 쪽이면 그쪽으로, 엇갈리면 '차이 없음'(두 값의 중간).
        """
        if self.stage not in ("bass", "treble"):
            return
        sc = self.sc
        if which == "same":
            self._pending = None
            sc.choose("same")
        else:
            picked = sc.value_a if which == "A" else sc.value_b
            if self._pending is None:
                self._pending = picked
                sc.pair = (sc.pair[1], sc.pair[0])
                self._flash("확인을 위해 순서를 바꿔서 한 번 더 들려 드려요 (A부터)", theme.BLUE)
                self._round()
                return
            first, self._pending = self._pending, None
            if abs(picked - first) < 1e-9:
                sc.choose(which)
            else:
                sc.choose("same")
                self._flash("두 번 고른 쪽이 달라서 '차이 없음'(두 값의 중간)으로 했어요", theme.ORANGE)
        if sc.done:
            self._finish_step()
        else:
            if which != "same":
                self._flash("✔ 두 번 다 같은 쪽 → 다음 비교 (A부터 다시 재생)")
            self._round()

    def _finish_step(self):
        key = self.stage
        self.chosen[key] = round(level_at(self.levels[key], self.sc.result), 2)
        if key == "bass":
            self._start_step("treble")
        else:
            self._done()

    def _done(self):
        self.stage = "done"
        self.sc = None
        self.slots = None
        n, spec, p, refs = self.state.pref_result(self.chosen["bass"], self.chosen["treble"])
        self.result = (n, spec, p)
        self.refs = refs
        self.state.apply_candidate(spec, p, label=n)
        self.title_lb.setText("완료")
        if refs == [n]:
            self.hint_lb.setText("고른 저음·고음이 이 프리셋과 거의 같아서(0.5dB 안) 프리셋 그대로 적용했어요. "
                                 "다시 하려면 ‘취향 맞추기 시작’.")
            ref_txt = ""
        else:
            self.hint_lb.setText("고른 저음·고음을 그대로 타겟에 적용했어요 (MoA 평균 타겟 기준 조정값으로 들어가요). "
                                 "가까운 프리셋은 참고용이에요. 다시 하려면 ‘취향 맞추기 시작’.")
            ref_txt = f"  ·  가까운 프리셋(참고): {' · '.join(refs)}"
        self.round_lb.setText("")
        self.result_lb.setText(f"결과: {n}  ·  저음 {p.bass:+.1f}  고음 {p.treble:+.1f} (DF 대비){ref_txt}")
        self.pb.play_chain(self, self.state.sos(), match=False)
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
        self.stage, self.sc, self.slots, self.result, self._pending = None, None, None, None, None
        self.chosen, self.refs = {}, []
        self.state.reset_pref()
        p = self.state.pref
        self.title_lb.setText("초기화했어요. ‘취향 맞추기 시작’을 누르면 다시 해요")
        self.hint_lb.setText(f"지금 취향: 저음 {p.bass:+.1f} · 고음 {p.treble:+.1f} (DF 대비)")
        self.round_lb.setText("")
        self.result_lb.setText("")
        self._set_round_ui()
        self._fill_list()

    def confirm(self):
        """지금 값(아직 안 움직였으면 평균 값)으로 이 단계를 끝냄."""
        if self.stage in ("bass", "treble"):
            self._pending = None
            self.sc.finish()
            self._finish_step()

    def undo(self):
        if self.stage not in ("bass", "treble") or not self.sc:
            return
        if self._pending is not None:                 # 확인 대기 중이면 첫 선택만 취소
            self._pending = None
            self.sc.pair = (self.sc.pair[1], self.sc.pair[0])
            self._round()
        elif self.sc.undo():
            self._round()

    def _on_owner(self, owner):
        if owner is not self:
            self.btn_a.setChecked(False)
            self.btn_b.setChecked(False)
