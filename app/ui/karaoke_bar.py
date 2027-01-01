"""
가사 탭의 노래방: 재생 단추 옆 '노래방'을 켜면 나오는 줄 (보컬 남기기 · 발음 줄 · 키 · 마이크 · 음정 선 · 점수 · 간주 점프)과, 곡이 끝나면 멈추고 점수판(karaoke_result.py)을 띄우기.
보컬을 빼는 것은 스템EQ 와 같은 분리(Setup.mr → chains._front_lines), 음정과 점수는 core/karaoke.py.
켜져 있는 동안은 탭이 안 보여도 지금 곡을 계속 봄. 앱을 껐다 켜면 늘 꺼져 있음.
"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from ..core import audio_devices, karaoke, letters, lyrics_llm, stems
from . import theme
from .common import button_row, toast
from .karaoke_result import ResultCard, ScoreList
from .lyrics_view import sub_lines
from .theme import role

KEY_MAX = 6                         # 음정은 위아래로 이만큼 (반음)
MIC_AGAIN_S = 15.0                  # 빠진 마이크: 장치가 바뀌면 바로, 아니면 이만큼마다 다시 열어 봄
NEXT_S = 10.0                       # 다음 곡을 누르고 이 안에 나온 곡만 틀어 줌
JUMP_S, JUMP_LEAD_S = 3.0, 3.0      # 간주 점프: 그 가사의 LEAD 앞으로. 소리가 늦게 나오는 만큼을 빼고도 JUMP_S 는 빨라질 때만


class PitchLine(QWidget):
    """지난 몇 초와 곧 부를 음정: 회색 = 원곡, 색 = 나. 보여 줄 것이 없으면 안내 글."""

    BACK_S, AHEAD_S = 5.0, 3.0

    def __init__(self, session: karaoke.Session):
        super().__init__()
        self.session, self.message, self._mid = session, "", 62.0
        self.setMinimumSize(140, 44)
        self.setToolTip("회색 = 원곡 보컬의 음정, 색 선 = 내 음정 (옥타브는 달라도 돼요). 세로줄이 지금이고, 오른쪽은 곧 부를 음이에요")
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(lambda: self.update())

    def say(self, text: str):
        if text != self.message:
            self.message = text
            self.update()

    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        self._timer.start()

    def hideEvent(self, e):  # noqa: N802
        super().hideEvent(e)
        self._timer.stop()

    def _joined(self, fs) -> list[tuple[float, float]]:
        """(때, 높이) 들. 소리는 나는데 음 높이가 없는 곳(랩 · 센 발음)은 바로 앞 높이로 이음."""
        out, last = [], None
        loud = sorted(f[2] for f in fs)
        floor = max(-45.0, loud[int(len(loud) * 0.95)] - 20) if loud else 0.0
        for t, m, d, *_more in fs:
            if m == m and d > -50:
                last = (t, m)
            elif d <= floor:
                continue
            elif last is None or t - last[0] > 1.0:
                last = (t, self._mid)
            out.append((t, last[1]))
        return out

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 2.5, -0.5, -2.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.FILL))
        p.drawRoundedRect(r, theme.RADIUS, theme.RADIUS)
        if self.message:
            p.setPen(QColor(theme.TEXT2))
            box = r.adjusted(10, 0, -10, 0)
            p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), p.fontMetrics().elidedText(self.message, Qt.TextElideMode.ElideRight, int(box.width())))
            return
        clip = QPainterPath()
        clip.addRoundedRect(r, theme.RADIUS, theme.RADIUS)
        p.setClipPath(clip)
        now, s = time.monotonic(), self.session
        n = int((self.BACK_S + letters.DELAY_MS / 1000 + 1) / karaoke.STEP_S)      # 원곡은 들리기 몇 초 전에 이미 나와 있음
        ref = self._joined([f for f in s.heard(list(s.ref.frames)[-n:]) if now - self.BACK_S < f[0] < now + self.AHEAD_S + 0.2])
        if ref:
            v = sorted(f[1] for f in ref)
            self._mid += (v[len(v) // 2] - self._mid) * 0.08
        w = r.width() / (self.BACK_S + self.AHEAD_S)
        x0 = r.x() + self.BACK_S * w

        def at(t, m):
            return QPointF(x0 + (t - now) * w, r.center().y() - (m - self._mid) / 11 * r.height() / 2)
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.drawLine(QPointF(x0, r.y()), QPointF(x0, r.bottom()))
        lag = s.live.lag if s.live is not None else 0.1
        mine = self._joined([(t - lag, m, d) for t, m, d in list(s.mine.frames)[-n:] if t - lag > now - self.BACK_S])
        near = {round(f[0] / karaoke.STEP_S) + k: f[1] for k in (-1, 1, 0) for f in ref}      # 그때의 원곡 음에 가까운 옥타브로
        mine = [(t, m - 12 * round((m - near.get(round(t / karaoke.STEP_S), self._mid)) / 12)) for t, m in mine]
        for fs, color, width in ((ref, theme.TEXT_OFF, 6.0), (mine, theme.ACCENT, 3.0)):
            p.setPen(QPen(QColor(color), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for a, b in zip(fs, fs[1:]):
                if b[0] - a[0] < 0.12 and abs(b[1] - a[1]) < 6:
                    p.drawLine(at(a[0], a[1]), at(b[0], b[1]))


class MicCombo(QComboBox):
    """펼치기 직전에 before() 를 부름 (그새 꽂은 마이크를 넣으려고)."""

    def __init__(self, before):
        super().__init__()
        self._before = before

    def showPopup(self):  # noqa: N802
        self._before()
        super().showPopup()


class KaraokeBar(QFrame):
    def __init__(self, page, prefs: dict, put):
        """prefs · put = 가사 탭 설정 읽기 · 쓰기 (kara_vocal · kara_pron · kara_mic)."""
        super().__init__()
        self.page, self.win, self._prefs, self._put = page, page.win, prefs, put
        self.on = False
        self.session, self.rounds = karaoke.Session(), karaoke.Rounds()
        self._looked = 0.0
        self._mic_try: tuple = ((), 0.0)                     # 빠진 마이크를 다시 열어 본 때의 (장치들, 때)
        self.setObjectName("card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.btn = QPushButton("노래방")                      # 재생 단추 옆에 (lyrics_page 가 놓음)
        self.btn.setCheckable(True)
        self.btn.setToolTip("지금 나오는 노래에서 보컬을 빼고 반주만 들려줘요 (스템EQ 의 분리를 써요. 소리가 몇 초 늦게 나와요).\n"
                            "마이크를 고르면 음정을 보고 점수도 매겨요.")
        self.btn.clicked.connect(lambda _c=False: self.set_on(not self.on))
        self.vocal_cb = QComboBox()
        for db, name in karaoke.GUIDES:
            self.vocal_cb.addItem(name, db)
        self.vocal_cb.setCurrentIndex(max(0, self.vocal_cb.findData(prefs["kara_vocal"])))
        self.vocal_cb.setToolTip("원래 가수의 목소리를 길잡이로 조금 남길 수 있어요")
        self.vocal_cb.activated.connect(lambda _i: self._vocal())
        self.chk_pron = QCheckBox("발음 줄")
        self.chk_pron.setChecked(bool(prefs["kara_pron"]))
        self.chk_pron.setToolTip("외국어 노래에 한글 발음을 붙여요. 가사에 없으면 연결해 둔 AI 가 곡마다 한 번 적고 저장해요.\n"
                                 "영어 노래는 '보기' 메뉴에서 켜야 붙여요.")
        self.chk_pron.toggled.connect(lambda on: (put(kara_pron=on), page.pron_changed()))
        self.btn_ai = role(QPushButton("AI 연결…"), "soft")
        self.btn_ai.setToolTip("이 가사에는 발음 줄이 없어요. AI 를 연결하면 붙일 수 있어요")
        self.btn_ai.clicked.connect(lambda: (self.win.open_ai_settings(), page.pron_changed()))
        self.mic_cb = MicCombo(lambda: self._mics_changed())
        self.mic_cb.setMaximumWidth(160)
        self.mic_cb.setToolTip("점수를 낼 마이크. 소리는 이 PC 안에서 음정만 재고, 저장하거나 보내지 않아요.\n"
                               "입 가까이 대는 마이크(지향성)가 좋아요. 블루투스 헤드셋 마이크를 쓰면 음악 음질이 떨어질 수 있어요.")
        self.mic_cb.activated.connect(lambda _i: self._mic_picked())
        self.line = PitchLine(self.session)
        from .lyrics_page import TransportButton             # 서로 부르는 파일이라 여기서
        self.btn_down, self.btn_up = TransportButton("minus", "반음 낮게"), TransportButton("plus", "반음 높게")
        self.key_lb = QLabel("0")
        self.key_lb.setObjectName("stepValue")
        self.key_lb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.key_lb.setMinimumWidth(26)
        name = QLabel("키")
        name.setObjectName("stepName")
        self.key_box = QFrame()                              # [ −  키 0  + ]
        self.key_box.setObjectName("stepper")
        self.key_box.setFixedHeight(34)
        self.key_box.setToolTip("반주의 음정을 반음씩 바꿔요 (빠르기는 그대로). 점수도 바뀐 음정으로 매겨요. 다음 곡에서는 0 으로 돌아가요")
        kl = QHBoxLayout(self.key_box)
        kl.setContentsMargins(0, 0, 0, 0)
        kl.setSpacing(0)
        for b, d in ((self.btn_down, -1), (self.btn_up, 1)):
            b.setFixedSize(32, 32)
            b.setEnabled(True)
            b.clicked.connect(lambda _c=False, d=d: self.step_key(d))
        for x in (self.btn_down, name, self.key_lb, self.btn_up):
            kl.addWidget(x, 0, Qt.AlignmentFlag.AlignVCenter)
        self._key_off = 0.0                                  # 이때 0 으로 (새 곡의 소리가 나올 때)
        self.btn_jump = QPushButton("간주 점프")
        self.btn_jump.setToolTip("다음 가사가 나오기 3초 전으로 건너뛰어요. 점수는 안 깎여요")
        self.btn_jump.clicked.connect(lambda: self.jump())
        self._jumped = 0.0
        self._spans: tuple = (None, [], {})                  # (가사, 부르는 동안들, 글자 색 채울 어림)
        self.tap, self.voice = karaoke.VocalTap(), karaoke.Voice()      # 글자 색 채우기용 (마이크를 안 골라도)
        self._fill = karaoke.Fill(self.voice)
        self.letters = letters.Letters()                     # 글자마다 색 채우기 (기본 화면 · 작은 창)
        self._words: tuple = ()                              # 맞추는 중인 (곡, 줄들)
        self._dl = None                                      # 글자 맞추기 모델을 받는 중
        self._wait, self._stopped, self._wait_at = "", False, 0.0      # 점수를 보라고 멈춰 둠: next = 끝난 곡에서 · play = 막 나온 다음 곡에서
        self._after: tuple = ("", 0.0)                       # (다음으로 넘긴 곡, 때): 다음 곡이 멈춘 채로 나오면 틀어 줌
        self.btn_now = QPushButton("바로 결과")
        self.btn_now.setToolTip("노래를 여기서 멈추고 지금까지 부른 점수를 봐요. 부르기 전 · 그만 부른 뒤는 점수에 안 넣어요")
        self.btn_now.clicked.connect(lambda: self.finish_now())
        self.btn_score = QPushButton("점수 보기")
        self.btn_score.setToolTip("노래방을 켠 뒤로 부른 곡들의 점수")
        self.btn_score.clicked.connect(lambda: self.show_list())
        self.songs: list[tuple[str, karaoke.Score]] = []     # 노래방을 켠 뒤로 부른 (제목, 점수)
        row = button_row(self.vocal_cb, self.chk_pron, self.btn_ai, theme.SP2, self.key_box, self.mic_cb, self.line, self.btn_jump, self.btn_now, self.btn_score, stretch=False)
        row.setStretch(row.indexOf(self.line), 1)
        row.setContentsMargins(theme.SP3, theme.SP1, theme.SP4, theme.SP1)
        self.setLayout(row)
        self.result = ResultCard(page.stack, lambda: self._sing_again(), lambda: self._go_on())
        self.scores = ScoreList(page.stack, lambda i: self._show_song(i))
        self._show()
        self.hide()

    # ---------- 켜고 끄기 ----------
    def set_on(self, on: bool):
        page, st = self.page, self.win.stems
        if on:
            why = st._blocked() or ("" if self.win.setup.enabled else "왼쪽의 전원이 꺼져 있어요. 켜면 노래방을 쓸 수 있어요.")
            six = stems.six(self.win.setup)
            if not why and not stems.model_ready(six) and st.download is not None:
                why = "분리 모델을 받는 중이에요. 다 받은 뒤 다시 눌러 주세요."
            if why:
                self.btn.setChecked(False)
                toast(self.win, why, 4500)
                return
            self.on = True
            page.heard.cut = None
            self.rounds, self.songs = karaoke.Rounds(), []
            self._fill_mics()
            if stems.model_ready(six):
                self._begin()
            else:                                            # 처음 한 번: 모델부터
                st.start_download(six, then=self._begin)
        else:
            self.on = False
            self.session.stop()
            self.win.setup.key = self.win.setup.ahead = 0    # 아래 _send 가 함께 적용
            self.letters.stop()
            self._words = ()
            if self._dl is not None:
                self._dl.cancelled = True
            self._key_shown()
            self.btn_jump.setEnabled(False)
            self._wait = self.page.watcher.hold = ""
            self.tap.close()
            self.result.hide()
            self.scores.hide()
            self._send(0.0)
        self.btn.setChecked(self.on)
        self.setVisible(self.on)
        page._run_state()
        page.pron_changed()
        page.lead_changed()
        page.kara_changed()
        self._show()

    def _begin(self):
        """모델이 있음: 보컬을 빼고 마이크를 엶."""
        if not self.on:                                      # 받는 동안 껐음
            return
        if self.win.stems.helper.state in ("slow", "unsupported", "error"):
            self.win.stems.helper.retry()
        self._letters_begin()
        self._send(float(self.vocal_cb.currentData()))
        self._open_mic()

    # ---------- 글자 맞추기 ----------
    def _letters_begin(self):
        """모델이 있으면 소리를 더 늦추고 맞추기 시작, 없으면 받기부터. 예전 엔진이면 안 씀 (긴 지연도 'align' 도 모름)."""
        if self.win.engine_outdated() or self.win.stems.helper.state in ("slow", "unsupported", "error"):
            return
        if stems.model_ready(letters.MODEL):
            self.win.setup.ahead = letters.DELAY_MS
            self.letters.start()
            return
        if self._dl is not None:                             # 받는 중 (껐다 켜서 그만두던 것이면 done 이 다시 받음)
            return
        dl = self._dl = stems.Download(letters.MODEL)

        def done(ok, err):
            self._dl = None
            if err is not None:
                if self.on:
                    toast(self.win, f"글자 맞추기 모델을 못 받았어요: {err}", 4500)
            elif self.on:
                self._letters_begin()
                if ok and self.win.setup.mr:
                    self.win.apply(quiet=True)
        self.win._run_bg(dl.run, done)

    def _letters_poll(self, s):
        """지금 곡의 가사와 들리는 자리를 알려 줌."""
        if self._dl is not None and self.win.stems.helper.state in ("slow", "unsupported"):      # 보컬을 못 나누면 받아도 못 씀
            self._dl.cancelled = True
        if not self.letters.running:
            return
        if self.letters.state == "error" and self.win.setup.ahead:      # 맞추기가 안 되면 오래 늦출 까닭이 없음
            self.win.setup.ahead = 0
            if self.win.setup.mr:
                self.win.apply(quiet=True)
        p, lines = self.page, self._lines(s)
        self.letters.device = self.session.device
        want = (p.track.key if lines else "", p.track.duration if lines else 0.0, [(x.t, x.text, (sub_lines(x, True, False) or [""])[0]) for x in lines])
        if want != self._words:
            self._words = want
            self.letters.set_song(*want)
        pos = p.heard_pos()
        self.letters.mark(p.late_line, pos, p.offset, s is not None and s.playing, None if p.ending(s) else p.heard.begin)

    def sung(self, t: float) -> tuple[float, float] | None:
        """t 에 시작하는 줄에서 지금까지 부른 글자 수 (원문, 발음). 모르면 None."""
        return self.letters.upto(t, self.page.heard_pos()) if self.on and self.letters.running else None

    def _send(self, db: float):
        if self.win.setup.mr != db:
            self.win.setup.mr = db
            self.win.apply(quiet=True)
            self.win.stems.tick()

    # ---------- 음정 ----------
    def step_key(self, d: int):
        if self.win.info.installed and self.win.engine_outdated():
            toast(self.win, "설치된 엔진이 예전 것이라 키를 못 바꿔요. 위의 '엔진 업데이트'를 눌러 주세요", 4500)
            return
        self._key_off = 0.0
        self.set_key(max(-KEY_MAX, min(KEY_MAX, self.win.setup.key + d)))

    def set_key(self, n: int):
        if self.win.setup.key != n:
            self.win.setup.key = n
            if self.win.setup.mr:
                self.win.apply(quiet=True)
        self._key_shown()

    def _key_shown(self):
        n = self.win.setup.key
        self.session.set_key(n)
        self.tap.key = n
        self.key_lb.setText(f"{n:+d}" if n else "0")
        self.btn_down.setEnabled(n > -KEY_MAX)
        self.btn_up.setEnabled(n < KEY_MAX)

    def _vocal(self):
        self._put(kara_vocal=self.vocal_cb.currentData())
        if self.win.setup.mr:
            self._send(float(self.vocal_cb.currentData()))

    # ---------- 마이크 ----------
    def _fill_mics(self):
        want = self._prefs["kara_mic"]
        self.mic_cb.clear()
        self.mic_cb.addItem("마이크 없이", "")
        for name in karaoke.mics():
            self.mic_cb.addItem(name, name)
        self.mic_cb.setCurrentIndex(max(0, self.mic_cb.findData(want)))

    def _mics_changed(self):
        """그새 꽂거나 뺀 것이 있으면 목록을 다시 (쓰던 마이크는 닫았다가 다시 엶 — 점수는 거기서부터)."""
        if not audio_devices.changed():
            return
        self.session.stop()
        self._fill_mics()
        if self.win.setup.mr:
            self._open_mic()

    def _mic_picked(self):
        self._prefs["kara_mic"] = self.mic_cb.currentData()
        self._put(kara_mic=self.mic_cb.currentData())
        if self.win.setup.mr:
            self._open_mic()

    def _open_mic(self):
        name = self.mic_cb.currentData() or ""
        if name:
            self.session.device = self.win._listening()
            self.session.start(name)
        else:
            self.session.stop()
            self.session.error, self.session.live = "", None
        self._show()

    # ---------- 0.1초마다 (LyricsPage.poll) ----------
    def poll(self, s, now: float | None = None):
        """s = 지금 곡 (now_playing.State 또는 None)."""
        if not self.on:
            return
        now = time.monotonic() if now is None else now
        if now - self._looked >= 1.0:
            self._looked = now
            if why := self._broken():
                self.set_on(False)
                toast(self.win, why, 4500)
                return
            self.session.device = self.win._listening()
            self._mic_again(now)
        got = self.tap.read(self.session.device)
        if got is not None:
            self.voice.push(*got)
        cut, self.page.heard.cut = self.page.heard.cut, None
        if cut is not None:                                  # 곡을 옮김: 늦춰 둔 옛 소리는 안 들려줌 (화면은 새 자리에서 기다리는 중)
            self.tap.hush(self.session.device, *cut)
        self._hold(s, now)
        self._letters_poll(s)
        if self._key_off and now >= self._key_off:
            self._key_off = 0.0
            self.set_key(0)
        self.session.since = max(self.session.since, self.rounds.start)
        if s is not None and (s.playing or now < self.rounds.start):      # 끝에서 멈춘 뒤에도 늦춰 둔 소리가 나오는 동안은 셈
            self.session.on.append((now, self._singing(s, now)))
        done = self.rounds.due(now)
        if done is not None and done[3]:
            r = self.session.result(done[0], done[1]) if self.session.running else None
            if r is not None:
                if r.tier != karaoke.NONE:
                    self.songs.append((done[2], r))
                self.scores.hide()
                self.result.show_score(r, done[2], self.rounds.title == done[2], True, bool(self._wait), self._more())
            else:                                            # 보여 줄 것이 없는데 멈춰 있지 않게
                self._go_on()
        self.btn_jump.setEnabled(self._ahead(s, now) is not None)
        self._show()

    def _broken(self) -> str:
        """켜 둔 채로는 더 못 하게 된 까닭 (엔진을 뺌 · 모델 받기를 취소함)."""
        st = self.win.stems
        if why := st._blocked():
            return why
        if st.download is None and not st._dl_error and not stems.model_ready(stems.six(self.win.setup)):
            return "분리 모델을 다 안 받아서 노래방을 껐어요. 다시 켜면 받아요."
        return ""

    def _mic_again(self, now: float):
        """빠진 마이크를 다시 열어 봄."""
        if not self.session.lost:
            return
        devs = audio_devices.stamp()
        if devs != self._mic_try[0] or now - self._mic_try[1] >= MIC_AGAIN_S:
            self._mic_try = devs, now
            self.session.reopen()

    # ---------- 곡이 끝나면 멈춤 ----------
    def _hold(self, s, now: float):
        """점수가 나올 곡이면 끝나기 직전에 멈춤. 못 맞춰서 다음 곡이 나와 버렸으면 그 곡을 멈춤."""
        w, r, delay = self.page.watcher, self.rounds, self.win.stems.delay_s()
        live = self.session.live
        see = self.session.running and live is not None and live.tier != karaoke.NONE and self.page.stack.isVisible() and not self.win.isMinimized()
        old, whole = r.id, r.whole()
        r.push(s, delay, now)
        if r.id != old:
            self._fill.forget()
            if old and self.win.setup.key:
                self._key_off = now + delay
        if self._after[0] and now - self._after[1] > NEXT_S:      # 다음 곡이 없었음: 나중에 고른 곡까지 틀지 않게
            self._after = ("", 0.0)
        if self._after[0] and s is not None and s.id != self._after[0]:
            if not s.playing and now - self._after[1] > 1.0 and s.can_toggle:
                w.press("play")
            if s.playing or now - self._after[1] > 1.0:
                self._after = ("", 0.0)
        w.hold = s.id if see and whole and s is not None and s.id == old and s.can_toggle and not self._wait else ""
        if w.held:
            if s is not None and w.held == s.id:
                self._wait, self._stopped, self._wait_at = "next", False, now
                r.finish(now, delay)
                karaoke.let_out(delay + 0.5)                 # 마지막 소리까지 들려줌
            w.held = ""
        elif see and whole and not self._wait and s is not None and old and s.id != old and s.playing and s.can_toggle:
            w.press("pause")
            self._wait, self._stopped, self._wait_at = "play", False, now
            karaoke.let_out(max(0.0, delay - s.position(now)))      # 앞 곡의 끝까지만 들려줌
        elif self._wait and s is not None:
            if not s.playing:
                self._stopped = True
            elif self._stopped or now - self._wait_at > 3.0:      # 재생 앱에서 직접 이어 틀었음 · 못 멈춤
                self._wait = ""
                r.resume()
                self.result.hide()

    def _more(self) -> bool:
        """점수판을 닫으면 다음 곡이 나오는지. 유튜브 영상 하나처럼 '다음'이 없으면 False: 마저 틀어서 앱이 알아서 넘어가게."""
        s = self.page.watcher.state
        return self._wait != "next" or s is None or s.can_next

    def _go_on(self):
        """점수판을 닫음: 멈춰 두었으면 다음 곡으로."""
        wait, self._wait = self._wait, ""
        w = self.page.watcher
        if wait:
            self.rounds.resume()                             # 다음 곡이 없어서 이 곡을 이어 부르면 거기서부터 다시 셈
        if wait == "next" and w.state is not None and w.state.can_next:
            w.press("next")
            self._after = w.state.id, time.monotonic()
        elif wait == "next" and w.state is not None and not w.state.playing:
            w.press("play")
        elif wait == "play":
            w.seek(0.0)
            w.press("play")

    def finish_now(self):
        """부르다 말고 바로 결과: 노래를 멈추고 지금까지의 점수."""
        now, w = time.monotonic(), self.page.watcher
        s = w.state
        r = self.session.result(self.session.since, now, ends=True) if self._can_finish() else None
        if r is None or r.tier == karaoke.NONE:
            toast(self.win, "아직 부른 것이 적어서 점수를 낼 수 없어요", 3000)
            return
        self.rounds.stop(now)
        self.session.since, self.session.live = now, None
        w.hold = ""
        if s is not None and s.can_toggle:
            if s.playing:
                w.press("pause")
            self._wait, self._stopped, self._wait_at = "next", False, now
        self.songs.append((self.rounds.title, r))
        self.scores.hide()
        self.result.show_score(r, self.rounds.title, True, True, bool(self._wait), self._more())
        self._show()

    def _can_finish(self) -> bool:
        live = self.session.live
        return self.session.running and live is not None and live.tier != karaoke.NONE and not self._wait and self.result.isHidden()

    def _sing_again(self):
        wait, self._wait = self._wait, ""
        self.rounds.resume()
        self.page.watcher.seek(0.0)
        if wait:
            self.page.watcher.press("play")

    # ---------- 가사 자리 ----------
    def _lines(self, s) -> list:
        """지금 들리는 곡의 가사 줄 (없거나 찾는 중이면 빈 것)."""
        p = self.page
        r = p.result
        return r.lines if r is not None and r.ok and p.track is not None and s is not None and (p.track.id == s.id or p.ending(s)) else []

    def _read(self, lines):
        if self._spans[0] is not lines:
            self._spans = lines, karaoke.line_spans(lines), karaoke.fill_plan(lines)

    def _singing(self, s, now: float) -> bool | None:
        """지금 가사를 부르는 동안인지 (애드리브 · 간주는 점수에서 뺌). 가사가 없으면 None."""
        p = self.page
        if now < self.rounds.start if p.late_line is None else p.heard.waiting and not p.ending(s):      # 화면의 자리와 다른 소리가 나오는 중
            return False
        lines = self._lines(s)
        if not lines:
            return None
        self._read(lines)
        c = self.page.clock()
        return any(a <= c < b for a, b in self._spans[1])

    def fill(self, t: float) -> float | None:
        """t 에 시작하는 줄(지금 줄)을 얼마나 불렀는지 0~1. 모르면 None."""
        lines = self._lines(self.page.watcher.state) if self.on else []
        if not lines:
            return None
        if (got := self.letters.share(t, self.page.heard_pos()) if self.letters.running else None) is not None:
            return got                                       # 글자까지 맞춘 줄
        self._read(lines)
        plan = self._spans[2].get(t)
        return None if plan is None else self._fill.at(t, plan, self.page.clock(), time.monotonic())

    def _ahead(self, s, now: float) -> float | None:
        """간주 점프로 갈 자리 (가사 시각). 지금 부르는 중이거나, 뛰어도 별로 안 빨라지면 (옮긴 소리는 늦춘 만큼 기다려야 나옴) None."""
        p = self.page
        if s is None or not s.can_seek or not s.playing or now - self._jumped < 2.0 or p.heard.waiting or self._singing(s, now):
            return None
        c = p.clock()
        t = next((x.t for x in self._lines(s) if x.text.strip() and x.t > c), None)
        return t - JUMP_LEAD_S if t is not None and t - c >= JUMP_S + JUMP_LEAD_S + max(2.0, self.win.stems.delay_s()) else None

    def jump(self):
        now, s = time.monotonic(), self.page.watcher.state
        to = self._ahead(s, now)
        if to is not None:
            self.rounds.jumped(to - self.page.offset - s.position(now))
            self._jumped = now
            self.page.seek(to)
            self.btn_jump.setEnabled(False)

    def show_list(self):
        """이번에 노래방을 켠 뒤로 부른 곡들의 점수."""
        self.scores.open(self.songs)

    def _show_song(self, i: int):
        title, r = self.songs[i]
        self.result.show_score(r, title, False, False, bool(self._wait), self._more())

    def message(self) -> str:
        """음정 선 대신 보일 글 ('' = 음정 선)."""
        st, h, s = self.win.stems, self.win.stems.helper, self.session
        if st.download is not None:
            return f"처음 한 번 분리 모델을 받는 중 · {st.download.got / 1e6:.0f} / {st.download.size / 1e6:.0f} MB"
        if st._dl_error and not stems.model_ready(stems.six(self.win.setup)):
            return f"모델을 못 받았어요: {st._dl_error}"
        if not self.win.setup.enabled:
            return "왼쪽의 전원이 꺼져 있어서 원래 노래가 나와요"
        if h.state in ("slow", "unsupported"):
            return "이 PC 의 그래픽 카드로는 보컬을 뺄 수 없어요"
        if h.state == "error":
            return f"분리 프로그램이 멈췄어요: {h.error}"
        if h.state != "ready":
            return "보컬을 뺄 준비를 하는 중…"
        if s.error:
            return f"마이크를 못 써요: {s.error}"
        if self._dl is not None:
            return f"처음 한 번 글자 맞추기 모델을 받는 중 · {self._dl.got / 1e6:.0f} / {self._dl.size / 1e6:.0f} MB"
        heard, now = self.page.heard, self.page.watcher.state
        if heard.waiting and heard.left > 0.3 and now is not None and now.playing and not self.page.ending(now):
            return f"{math.ceil(heard.left)}초 뒤에 노래가 나와요"
        if now is not None and now.playing and not h.playing() and (d := next((d for d in self.win.devices if d.default), None)) is not None and not d.attached:
            return f"지금 듣는 장치({d.label})가 연결되어 있지 않아요. '보정' 탭에서 연결해 주세요"
        if not s.running:
            return "마이크를 고르면 음정을 보고 점수를 매겨요"
        if s.muted:
            return "마이크에서 소리가 전혀 없어요. 음소거를 확인해 주세요"
        return "" if h.playing() or s.ref.frames else "노래를 틀어 주세요"

    def _show(self):
        self.btn_score.setEnabled(bool(self.songs))
        self.btn_now.setEnabled(self._can_finish())
        self.line.say(self.message() if self.on else "")
        res, p = getattr(self.page, "result", None), self.page
        self.btn_ai.setVisible(self.on and self.chk_pron.isChecked() and not lyrics_llm.available() and res is not None and res.ok
                               and lyrics_llm.needs_pron(res.lines, p.act_pron_en.isChecked()))

    def shutdown(self):
        self.session.stop()
        self.letters.stop()
        if self._dl is not None:
            self._dl.cancelled = True
        self.tap.close()
        self._wait = ""
        self.on = False
