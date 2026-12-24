"""
첫 실행 안내: 엔진 설치 → 장치 연결 → 헤드폰 · 이어폰 찾기 → 들어 보기. (범위는 사용자 결정 — 나머지 기능은 끝에 이름만)
- 켤 때 저절로 뜨는 건 한 번 (processor_window.maybe_guide), 설정 창에서 다시 열 수 있음.
- 설치와 연결은 2단계에서 한꺼번에 (관리자 승인이 한 번만 뜨게).
- 측정 고르기 창이 뜨는 동안 이 창은 숨김. 그래서 exec() 가 아니라 show() 로 띄움.
"""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QDialog, QLabel, QPushButton, QStackedWidget, QVBoxLayout, QWidget

from ..core import engine_ctl
from ..core.profile import list_profiles
from . import theme
from .common import button_row, heading, hint, muted_label, status_label
from .theme import role

MORE = "개인화 보정(내 귀에 맞추기) · AI EQ · DSP · 스템EQ · 가사 · 월페이퍼"
SOUND = 0.001                # 이보다 크면 소리가 들어오는 것 (-60 dB)


class FirstGuide(QDialog):
    """ctrl: 메인 창."""

    def __init__(self, ctrl):
        super().__init__(ctrl)
        self.ctrl = ctrl
        self.setWindowTitle("딸깍EQ 시작하기")
        self.resize(560, 400)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.SP4, theme.SP4, theme.SP4, theme.SP3)
        self.step_lb = muted_label("")
        self.title_lb = heading("")
        lay.addWidget(self.step_lb)
        lay.addWidget(self.title_lb)
        self.pages = QStackedWidget()
        lay.addWidget(self.pages, 1)
        self.btn_quit = role(QPushButton("안내 닫기"), "ghost")
        self.btn_back = QPushButton("이전")
        self.btn_next = QPushButton("다음")
        for b in (self.btn_quit, self.btn_back, self.btn_next):
            b.setAutoDefault(False)
        lay.addLayout(button_row(self.btn_quit, None, self.btn_back, self.btn_next))
        self.btn_quit.clicked.connect(self.close)
        self.btn_back.clicked.connect(lambda: self.go(self.pages.currentIndex() - 1))
        self.btn_next.clicked.connect(self._next)

        # 1. 엔진
        p = self._page("컴퓨터에서 나는 소리 전체에 EQ 를 걸려면 '딸깍EQ 엔진'이 필요해요. Windows 오디오 안에서 도는 작은 프로그램이에요.")
        p.addWidget(QLabel("•  다음 단계에서 장치를 고르면 설치와 연결을 한 번에 해요.\n"
                           "•  관리자 승인 창이 한 번 뜨고, 소리가 몇 초 끊겨요.\n"
                           "•  설정에서 언제든 제거할 수 있고, 제거하면 장치는 원래대로 돌아가요."))
        self.engine_lb = status_label(theme.TEXT, bold=True)
        p.addWidget(self.engine_lb)
        p.addStretch(1)
        # 2. 장치
        p = self._page("지금 소리를 듣는 장치를 고르세요. Windows 의 기본 장치를 골라 뒀어요.")
        self.dev_cb = QComboBox()
        self.dev_cb.currentIndexChanged.connect(lambda _i: self._show_device())
        p.addWidget(self.dev_cb)
        self.btn_connect = role(QPushButton("설치하고 연결"), "primary")
        self.btn_connect.setAutoDefault(False)
        self.btn_connect.clicked.connect(self.connect_device)
        p.addLayout(button_row(self.btn_connect))
        self.dev_lb = hint("")
        p.addWidget(self.dev_lb)
        p.addStretch(1)
        # 3. 헤드폰 · 이어폰
        p = self._page("쓰는 헤드폰이나 이어폰을 이름으로 찾으면, 측정 자료로 소리를 자동으로 맞춰요 (Auto EQ).")
        self.prof_box = QWidget()                          # 1.x 부터 쓰던 사람: 만들어 둔 프로필을 바로
        pb = QVBoxLayout(self.prof_box)
        pb.setContentsMargins(0, 0, 0, theme.SP2)
        pb.addWidget(muted_label("전에 만든 프로필이 있어요 — 그대로 쓰거나, 아래에서 새로 찾아도 돼요."))
        self.prof_cb = QComboBox()
        self.btn_prof = role(QPushButton("내 프로필 쓰기"), "primary")
        self.btn_prof.setAutoDefault(False)
        self.btn_prof.clicked.connect(self.use_profile)
        pb.addLayout(button_row(self.prof_cb, self.btn_prof))
        for f in sorted(list_profiles(), key=lambda f: -f.stat().st_mtime):
            self.prof_cb.addItem(f.stem)
        self.prof_box.setVisible(self.prof_cb.count() > 0)
        p.addWidget(self.prof_box)
        self.btn_find = role(QPushButton("🔍 헤드폰 · 이어폰 찾기…"), "soft" if self.prof_cb.count() else "primary")
        self.btn_find.setAutoDefault(False)
        self.btn_find.clicked.connect(self.find)
        p.addLayout(button_row(self.btn_find))
        p.addWidget(hint("타겟을 고르는 창이 나오면 골라 둔 그대로 '적용'을 누르면 돼요.\n스피커를 쓰거나 목록에 없으면 건너뛰세요."))
        self.eq_lb = status_label(theme.TEXT, bold=True)
        p.addWidget(self.eq_lb)
        p.addStretch(1)
        # 4. 들어 보기
        p = self._page("음악을 틀고 EQ 와 원음을 번갈아 들어 보세요.")
        self.btn_eq = role(QPushButton(""), "primary")
        self.btn_eq.setAutoDefault(False)
        self.btn_eq.clicked.connect(self._switch)
        p.addLayout(button_row(self.btn_eq))
        self.sound_lb = status_label(theme.TEXT, bold=True)
        p.addWidget(self.sound_lb)
        self.listen_lb = hint("")
        p.addWidget(self.listen_lb)
        p.addStretch(1)
        p.addWidget(muted_label("더 해 보기"))
        p.addWidget(hint(MORE))

        self._timer = QTimer(self)                         # 소리가 엔진에 들어오는지 (4단계에서만)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._listen)
        self._fill_devices()
        self.go(0)

    TITLES = ("엔진 설치", "장치 연결", "내 헤드폰 · 이어폰 찾기", "들어 보기")

    def _page(self, text: str) -> QVBoxLayout:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, theme.SP2, 0, theme.SP2)
        lay.setSpacing(theme.SP3)
        lb = QLabel(text)
        lb.setWordWrap(True)
        lay.addWidget(lb)
        self.pages.addWidget(w)
        return lay

    # ---------- 넘기기 ----------
    def go(self, i: int):
        self.pages.setCurrentIndex(max(0, min(i, self.pages.count() - 1)))
        self.refresh()

    def _next(self):
        i = self.pages.currentIndex()
        if i + 1 >= self.pages.count():
            self.close()
        else:
            self.go(i + 1)

    def refresh(self):
        i, n = self.pages.currentIndex(), self.pages.count()
        info = self.ctrl.info
        attached = any(d.attached for d in self.ctrl.devices)
        eq = self.has_eq()
        self.step_lb.setText(f"{i + 1} / {n}")
        self.title_lb.setText(self.TITLES[i])
        self.btn_back.setVisible(i > 0)
        self.btn_quit.setVisible(i + 1 < n)
        todo = (i == 1 and not attached) or (i == 2 and not eq)      # 할 일이 남은 단계면 '건너뛰기'
        self.btn_next.setText("끝내기" if i + 1 == n else "건너뛰기" if todo else "다음")
        role(self.btn_next, "ghost" if todo else "soft" if i + 1 == n else "primary")
        self.btn_next.style().unpolish(self.btn_next)
        self.btn_next.style().polish(self.btn_next)
        self.engine_lb.setText("✓ 엔진이 이미 설치되어 있어요." if info.installed else "")
        self.eq_lb.setText("✓ 보정이 걸려 있어요." if eq else "")
        self._show_device()
        on = self.ctrl.setup.enabled
        self.btn_eq.setText("EQ 꺼짐 (원음) — 누르면 켜기" if not on else "원음 — 누르면 EQ" if self.ctrl.setup.raw_ab else "EQ 켜짐 — 누르면 원음")
        self.btn_eq.setEnabled(info.installed and attached)
        if not attached:
            self.listen_lb.setText("아직 엔진을 연결한 장치가 없어서 소리가 안 바뀌어요. '이전'으로 돌아가 연결하거나, "
                                   "나중에 메인 화면 오른쪽의 '장치 연결…'을 누르세요.")
        elif not eq:
            self.listen_lb.setText("아직 걸린 보정이 없으면 켜도 꺼도 같은 소리예요. 나중에 오른쪽 칸의 '헤드폰 · 이어폰 찾기'나 '+ 추가'로 넣으세요.")
        else:
            self.listen_lb.setText("두 소리의 크기는 맞춰 뒀어요. EQ 를 걸면 소리가 깨지지 않게 전체를 조금 내리니, 작게 느껴지면 볼륨을 올려 들으세요.")
        if i == 3 and attached:
            self._timer.start()
            self._listen()
        else:
            self._timer.stop()
            self.sound_lb.setText("")

    def has_eq(self) -> bool:
        c = self.ctrl._chain()
        return c is not None and bool(self.ctrl._live_profiles(c))

    # ---------- 장치 ----------
    def _fill_devices(self):
        """ASIO 는 빼고 (재생 프로그램에서도 바꿔야 해서 메인 화면에서). 연결한 것 · 기본 장치를 먼저."""
        keep = self.dev_cb.currentData()
        self.dev_cb.blockSignals(True)
        self.dev_cb.clear()
        for d in sorted((d for d in self.ctrl.devices if d.kind != "asio"), key=lambda d: not d.default):
            self.dev_cb.addItem(d.label + ("  — 지금 쓰는 장치" if d.default else ""), d.id)
        self.dev_cb.setCurrentIndex(max(0, self.dev_cb.findData(keep)))
        self.dev_cb.blockSignals(False)

    def _device(self):
        return self.ctrl._device(self.dev_cb.currentData() or "")

    def _show_device(self):
        d = self._device()
        self.btn_connect.setEnabled(d is not None and not d.attached and engine_ctl.available())
        self.btn_connect.setText("연결됨" if d is not None and d.attached else
                                 "연결" if self.ctrl.info.installed else "설치하고 연결")
        if d is None:
            t = "소리 장치를 못 찾았어요. 장치를 꽂고 안내를 다시 열어 주세요."
        elif d.attached:
            t = "✓ 이 장치에 연결했어요. 다른 장치도 쓰면 골라서 하나 더 연결해도 돼요."
        else:
            t = "관리자 승인 창이 뜨면 '예'를 눌러 주세요."
            if d.others:
                names = ", ".join({"equalizerapo": "EqualizerAPO", "other": "드라이버 효과"}.get(o, o) for o in d.others)
                t += f"\n지금 걸린 {names} 은(는) 연결하는 동안 꺼지고, 연결을 해제하면 돌아와요."
        self.dev_lb.setText(t)

    def connect_device(self):
        d = self._device()
        if d is None:
            return
        self.btn_connect.setEnabled(False)
        self.btn_connect.setText("연결하는 중…")
        self.btn_connect.repaint()
        self.ctrl.connect_device(d, ask=False)
        self._fill_devices()
        self.refresh()

    # ---------- Auto EQ ----------
    def find(self):
        self.hide()
        try:
            self.ctrl.load_measurement()
        finally:
            self.show()
            self.raise_()
            self.activateWindow()
            self.refresh()

    def use_profile(self):
        name = self.prof_cb.currentText()
        c = self.ctrl._chain()
        if not name or c is None:
            return
        old = next((b for b in self.ctrl._live_profiles(c) if b.params.get("profile")), None)
        if old is None:
            self.ctrl.add_personal(name)
        elif old.params["profile"] != name:                # 다시 고르면 겹쳐 걸지 않고 바꿈
            old.params["profile"] = name
            self.ctrl.block_list_changed(old, f"개인화 '{name}' 으로 바꿨어요")
        self.refresh()

    # ---------- 들어 보기 ----------
    def _switch(self):
        """EQ ↔ 원음 (같은 크기로). EQ 가 꺼져 있으면 켜기부터."""
        (self.ctrl.btn_ab if self.ctrl.setup.enabled else self.ctrl.chk_on).toggle()
        self.refresh()

    def _listen(self):
        heard = self.ctrl.input_level() > SOUND
        self.sound_lb.setText("● 소리가 엔진을 거쳐 나오고 있어요." if heard else "○ 음악을 틀면 여기에 표시돼요.")

    def closeEvent(self, e):
        self._timer.stop()
        self.ctrl.end_compare()
        super().closeEvent(e)
