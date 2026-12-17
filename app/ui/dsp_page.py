"""
'DSP' 탭: Vital DSP · 크로스피드 · 리버브 · 라우드니스 보정 (위에서 고른 장치마다 따로).

블록은 여전히 그 장치 체인(chain.blocks)의 맨 끝에 있고 — 블록 목록에는 안 보이고 여기서만 켜고 조절함
(chains.settle_dsp 가 자리를 지킴). 그래프는 DSP 만 엔진으로 잰 것.
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QCheckBox, QComboBox, QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..core import chains, engine_ctl, paths, vital
from . import theme
from .block_editors import LoudnessEditor, ReverbEditor, VitalEditor
from .common import Card, FRPlot, StatusLine, button_row, hint, muted_label
from .theme import role

TITLES = {"vital": "Vital DSP", "crossfeed": "HRTF 크로스피드", "reverb": "리버브", "loudness": "라우드니스 보정"}
VIEW_FILE = "dsp.txt"
VITAL_HELP = ("저음 · 중역 · 고음을 한꺼번에 다듬어 소리를 또렷하고 풍성하게 만들어요. 만료된 특허(US 7,352,872)의 구조를 따라 "
              "직접 만든 것이라 같은 원리의 하드웨어와 똑같은 소리는 아니에요.\n\n"
              "켜도 전체 소리 크기는 그대로 들리게 맞춰요. Auto EQ 로 맞춘 타겟에서 일부러 벗어나는 기능이에요.")


class DspPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self._gen = 0
        self._running = self._again = False
        self._last_volume: float | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.SP3)

        self.chain_cb = QComboBox()                       # '보정' 탭의 장치 고르기와 같은 목록 · 같은 선택
        self.chain_cb.setModel(win.chain_cb.model())
        self.chain_cb.setMinimumWidth(320)
        self.chain_cb.setToolTip("이 장치에만 걸려요 ('모든 장치' = 엔진을 연결한 모든 장치)")
        self.chain_cb.activated.connect(self._pick_chain)
        note = muted_label("블록 뒤 맨 끝에, Vital DSP 다음 아래 왼쪽 카드부터 차례로 걸려요")
        lay.addLayout(button_row(muted_label("장치"), self.chain_cb, theme.SP3, note, None))

        gc = Card("DSP", help_text="이 탭에서 켠 것만 엔진에 돌려서 잰 응답이에요 (EQ · VST 는 빼고).\n\n"
                                   "실선 = 같은 쪽 (왼→왼), 점선 = 반대쪽으로 넘어가는 소리 (왼→오). "
                                   "라우드니스 보정은 지금 Windows 볼륨 기준이에요. "
                                   "Vital DSP 의 저음 컴프레서와 배음은 소리 크기에 따라 달라져서 여기엔 안 보여요.")
        self.plot = FRPlot(y_range=(-30, 15))
        self.plot.setMinimumHeight(170)
        gc.body.addWidget(self.plot)
        self.graph_lb = StatusLine(theme.TEXT3)
        gc.header.insertWidget(2, self.graph_lb, 100)               # 머리줄에 — 글이 생겼다 없어져도 그래프 크기가 안 변하게
        lay.addWidget(gc, 1)                              # 카드는 내용만큼, 남는 높이는 그래프가

        grid = QGridLayout()
        grid.setSpacing(theme.SP3)
        lay.addLayout(grid)
        self.checks: dict[str, QCheckBox] = {}
        self.warns: dict[str, QLabel] = {}
        self.cards: dict[str, Card] = {}
        self.vital = VitalEditor()
        self.reverb = ReverbEditor()
        self.loudness = LoudnessEditor()
        self.loudness.hint_lb.hide()                      # 긴 설명은 카드의 ⓘ 로
        for i, kind in enumerate(chains.DSP_KINDS):
            card = self.cards[kind] = Card(TITLES[kind], help_text={"vital": VITAL_HELP, "loudness": self.loudness.hint_lb.text()}.get(kind, ""))
            chk = self.checks[kind] = QCheckBox("켜기")
            chk.toggled.connect(lambda on, k=kind: self.toggle(k, on))
            if kind == "vital":
                self.btn_reset = QPushButton("전체 초기화")
                role(self.btn_reset, "ghost")
                self.btn_reset.setObjectName("cardBtn")
                self.btn_reset.setToolTip("Vital DSP 노브를 모두 처음 값으로 (되돌리기 가능)")
                self.btn_reset.clicked.connect(lambda: self.reset_vital())
                card.add_header_widget(self.btn_reset)
                self.btn_ab = QPushButton("원음과 비교")
                self.btn_ab.setCheckable(True)
                role(self.btn_ab, "ghost")
                self.btn_ab.setObjectName("cardBtn")
                self.btn_ab.setToolTip("켜 두는 동안 Vital DSP 만 빼고 들려줘요. "
                                       "소리 크기를 맞춰 두어서 커진 걸 좋아진 걸로 착각하지 않아요.")
                self.btn_ab.toggled.connect(self._compare)
                card.add_header_widget(self.btn_ab)
            if kind == "vital":
                card.header.addSpacing(6)                 # 글자 사이 간격이 셋 다 같게 (버튼 안쪽 여백만큼)
            card.add_header_widget(chk)
            if kind == "vital":                           # 노브를 돌리는 중에 바뀌는 글이라 머리줄에 (카드 높이가 안 변하게)
                warn = self.warns[kind] = StatusLine(theme.ORANGE)
                card.header.insertWidget(2, warn, 100)
            else:
                warn = self.warns[kind] = QLabel("")
                warn.setWordWrap(True)
                warn.setStyleSheet(f"color: {theme.ORANGE};")
                warn.setVisible(False)
                card.body.addWidget(warn)
            if kind == "vital":
                grid.addWidget(card, 0, 0, 1, len(chains.DSP_KINDS) - 1)
            else:
                grid.addWidget(card, 1, i - 1)
                grid.setColumnStretch(i - 1, 4 if kind == "loudness" else 3)
        self.cards["crossfeed"].body.addWidget(hint(
            "헤드폰 · 이어폰 소리를 앞에 놓인 스피커 두 개로 듣는 것처럼 바꿔요. 가운데 소리(보컬)는 그대로예요."))
        self.cards["crossfeed"].body.addWidget(hint(
            "'모든 장치'에 켜면 개인화 창의 미리 듣기 · 내보내기에도 들어가요."))
        self.cards["crossfeed"].body.addStretch(1)
        for kind, ed in (("vital", self.vital), ("reverb", self.reverb), ("loudness", self.loudness)):
            ed.on_change = self._edited
            self.cards[kind].body.addWidget(ed)
            self.cards[kind].body.addStretch(1)
        self.loudness.on_calibrate = win.calibrate_loudness

        self._timer = QTimer(self)                        # 값을 바꾸는 동안은 모았다가 한 번
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(lambda: self.update_graph())
        self._vol_timer = QTimer(self)                    # 볼륨을 바꾸면 라우드니스 곡선도
        self._vol_timer.setInterval(1000)
        self._vol_timer.timeout.connect(lambda: self._check_volume())

    # ---------- 화면 맞추기 ----------
    def block(self, kind: str) -> chains.Block | None:
        c = self.win._chain()
        return chains.dsp_block(c, kind) if c is not None else None

    def refresh(self):
        """고른 장치의 DSP 를 화면에 (장치를 바꿈 · 되돌리기 · 켜고 끄기 뒤)."""
        self.chain_cb.setCurrentIndex(self.win.chain_cb.currentIndex())
        c = self.win._chain()
        for kind, chk in self.checks.items():
            b = self.block(kind)
            chk.blockSignals(True)
            chk.setChecked(b is not None and b.enabled)
            chk.blockSignals(False)
            chk.setEnabled(c is not None)
            t = self._double_text(c, kind, b) or (self._vital_text(b) if kind == "vital" else "")
            self.warns[kind].setText(t)
            self.warns[kind].setVisible(bool(t))
        rv, cf, ld = self.block("reverb"), self.block("crossfeed"), self.block("loudness")
        vt = self.block("vital")
        self.vital.setEnabled(vt is not None)
        self.vital.load(vt or chains.Block.new("vital"))
        self.btn_ab.setEnabled(vt is not None and vt.enabled)
        self.btn_reset.setEnabled(vt is not None)
        self.btn_ab.blockSignals(True)
        self.btn_ab.setChecked(self.win.setup.vital_ab)
        self.btn_ab.blockSignals(False)
        self.reverb.setEnabled(rv is not None)
        self.reverb.load(rv or chains.Block.new("reverb"), rv is None or not rv.enabled or (cf is not None and cf.enabled))
        self.loudness.setEnabled(ld is not None)
        self.loudness.load(ld or chains.Block.new("loudness", **self.win.new_loudness()), self.win._volume_device())
        self._timer.start()

    def _double_text(self, c, kind: str, b) -> str:
        """같은 DSP 가 다른 곳에도 켜져 있어서 두 번 걸리면 알림 글."""
        if c is None or b is None or not b.enabled:
            return ""
        main = self.win.setup.main_chain()
        if c is not main and main.enabled and any(x.kind == kind for x in chains.leaves(main.blocks, True)):
            return "⚠ '모든 장치'에도 켜져 있어서 두 번 걸려요."
        if any(x.kind == kind and x is not b for x in chains.leaves(c.blocks, True)):
            return "⚠ '보정' 탭 블록 목록에도 켜져 있어서 두 번 걸려요."
        return ""

    def _vital_text(self, b) -> str:
        """켰는데 안 걸리거나 서로 반대로 작용할 때 알림 글."""
        if b is None or not b.enabled:
            return ""
        if self.win.engine_outdated():
            return "⚠ 설치된 엔진이 예전 것이라 일부가 안 걸려요. 위의 '엔진 업데이트'를 눌러 주세요."
        p, out = b.params, []
        mid = p.get("mid_hi_on", 1)
        if p.get("harmonics") and not (p.get("process") and mid) and not p.get("expander"):
            out.append("배음은 강도(Mid-Hi Tune 켬)나 Stereo Expander 를 올려야 붙어요.")
        if p.get("process") and not mid and not p.get("bass"):
            out.append("Mid-Hi Tune 을 끄고 저음도 0 이라 강도가 하는 일이 없어요.")
        if p.get("expander") and (cf := self.block("crossfeed")) is not None and cf.enabled:
            out.append("크로스피드는 좌우를 섞고 Stereo Expander 는 넓혀서 서로 반대로 작용해요.")
        if p.get("process") and p.get("bass") and (ld := self.block("loudness")) is not None and ld.enabled:
            out.append("라우드니스 보정도 저음을 살려서 같이 켜면 저음이 과할 수 있어요.")
        return " ".join(out)

    def reset_vital(self):
        b = self.block("vital")
        if b is None or vital.clean(b.params) == vital.clean({}):
            return
        b.params.update(vital.DEFAULTS)
        self.vital.load(b)
        self._edited("Vital DSP 를 처음 값으로 되돌렸어요")

    def _compare(self, on: bool):
        """원음과 비교 켜고 끄기 (되돌리기에는 안 남김)."""
        self.win.setup.vital_ab = bool(on)
        self.win.apply(quiet=True)

    def end_compare(self):
        if self.win.setup.vital_ab:
            self.btn_ab.setChecked(False) if self.btn_ab.isChecked() else self._compare(False)

    def _pick_chain(self, i: int):
        self.win.chain_cb.setCurrentIndex(i)              # '+ 장치 추가…' 도 거기서 처리
        self.chain_cb.setCurrentIndex(self.win.chain_cb.currentIndex())

    # ---------- 바꾸기 ----------
    def toggle(self, kind: str, on: bool):
        c = self.win._chain()
        if c is None:
            return
        b = chains.dsp_block(c, kind)
        if b is None:
            if not on:
                return
            b = chains.Block.new(kind, **(self.win.new_loudness() if kind == "loudness" else {}))
            c.blocks.append(b)
            chains.settle_dsp(c)
        b.enabled = bool(on)
        self.end_compare()
        self.refresh()
        self.win._refresh_chain_view()
        self.win._changed(f"{TITLES[kind]} {'켬' if on else '끔'}")

    def _edited(self, msg: str = ""):
        self.end_compare()
        b = self.block("vital")
        t = self._double_text(self.win._chain(), "vital", b) or self._vital_text(b)
        self.warns["vital"].setText(t)
        self.warns["vital"].setVisible(bool(t))
        self.win._changed(msg)
        self._timer.start()

    # ---------- 그래프 ----------
    def _view_setup(self) -> chains.Setup | None:
        """그래프로 잴 것: 이 장치에 걸리는 DSP 만 ('모든 장치' + 그 장치)."""
        c, s = self.win._chain(), self.win.setup
        if c is None or not s.enabled:
            return None
        out = []
        main = s.main_chain()
        for ch in ([main] if c is main else [main, c]):
            if ch.enabled:
                out += [chains.Block(b.kind, dict(b.params)) for b in (chains.dsp_block(ch, k) for k in chains.DSP_KINDS)
                        if b is not None and b.enabled]
        for i, b in enumerate(out):
            b.id = f"{b.kind}{i}"                         # 폴더 이름이 그대로라 리버브 WAV 를 다시 안 만듦
        return chains.Setup(chains=[chains.Chain(blocks=out)]) if out else None

    def update_graph(self):
        if not self.isVisible():
            return
        self._gen += 1
        s = self._view_setup()
        if s is None:
            self._draw(None, "켠 DSP 가 없어요." if self.win.setup.enabled else "전역 EQ 가 꺼져 있어요 — 원음이에요.")
            return
        if engine_ctl.check_exe() is None:
            self._draw(None, "엔진 검사 도구가 없어서 그래프를 못 그려요.")
            return
        if self._running:
            self._again = True
            return
        self._running, gen = True, self._gen
        c = self.win._chain()
        folder, guid = Path(paths.user_dir()) / "dsp_view", c.device if c is not None else ""

        def job():
            from ..core import apo_response as ar
            from ..core.fr import GRID
            folder.mkdir(parents=True, exist_ok=True)
            text, _notes = chains.build_text(s, folder)
            (folder / VIEW_FILE).write_text(text, "utf-8")
            return ar.engine_response(folder / VIEW_FILE, GRID, guid, 2)

        def done(res, err):
            self._running = False
            if self._again:
                self._again = False
                self.update_graph()
            elif gen == self._gen:
                db, msg = res if res else (None, str(err))
                self._draw(db, f"엔진으로 재지 못했어요: {msg}" if db is None else "")
        self.win._run_bg(job, done)

    def _draw(self, db: dict | None, note: str):
        self.graph_lb.setText(note)
        self.plot.set_curve("same", db["L"] if db else None, theme.ACCENT, 2, name="같은 쪽 (왼→왼)")
        cross = db.get("LR") if db else None
        if cross is not None and float(cross.max()) <= self.win.CROSS_FLOOR:
            cross = None
        self.plot.set_curve("cross", cross, theme.BLUE, 1.6, dash=True, name="반대쪽으로 (왼→오)")

    def _check_volume(self):
        b = self.block("loudness")
        if b is None or not b.enabled:
            return
        v = LoudnessEditor.read_volume(self.win._volume_device())
        if v is not None and (self._last_volume is None or abs(v - self._last_volume) >= 0.3):
            self._last_volume = v
            self._timer.start()

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()
        self._vol_timer.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.end_compare()
        self._vol_timer.stop()
