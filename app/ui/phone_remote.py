"""폰 리모컨의 화면 쪽: 서버 켜기 · 끄기, 폰에 보여 줄 모드 · 장치 넣어 두기, 폰이 고른 모드로 바꾸기 (app/core/remote.py)."""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer

from ..core import chains, remote, ui_prefs


class PhoneRemote(QObject):
    """win: 메인 창 (setup · devices · info · lyrics · use_mode() · _listening())."""

    def __init__(self, win):
        super().__init__(win)
        self.w = win
        self.remote = remote.Remote(win.lyrics.watcher)
        self.error = ""
        self._fed = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self.tick)

    @property
    def running(self) -> bool:
        return self.timer.isActive()

    def restore(self):
        """켤 때: 지난번에 켜 두었으면 다시."""
        if remote.enabled():
            self._open()

    def set_on(self, on: bool) -> bool:
        """켜졌는지 (못 켜면 error 에 이유)."""
        if on:
            self._open()
        else:
            self.shutdown()
        ui_prefs.put(remote.PREF, self.running)
        return self.running

    def _open(self):
        self.error = ""
        try:
            self.feed()
            remote.start(self.remote)
        except OSError as e:
            self.error = str(e)
            return
        self.timer.start()

    def shutdown(self):
        if self.running:
            self.timer.stop()
            remote.stop()
            self.w.lyrics.keep_watching("remote", False)

    def feed(self):
        """지금 듣는 장치의 모드와 장치 이름 (단축키 Ctrl+Alt+1~9 가 바꾸는 것과 같은 모드)."""
        w = self.w
        self.remote.set_devices((d.id, d.name, bool(d.default), bool(d.attached)) for d in w.devices)
        c = chains.mode_chain(w.setup, w._listening()) if w.info.installed else None
        self.remote.set_modes((c.name if c.device else "모든 장치") if c else "", c.mode if c else "", [(m.id, m.name) for m in c.modes] if c else [])

    def tick(self):
        self.w.lyrics.keep_watching("remote", self.remote.active)      # 폰이 보는 동안만 재생 정보를 봄 (바뀔 때만 일함)
        if not self.remote.active:
            return
        w = self.w
        now = time.monotonic()
        if not w.can_switch():                              # 모드를 고치는 중 · 재는 중: 끝나면 (너무 늦으면 버림)
            return
        want = self.remote.take_mode()
        if want is not None:
            c = next((c for c in w.setup.chains if any(m.id == want for m in c.modes)), None)
            if c is not None:
                w.use_mode(c, want)
        if want is not None or now - self._fed >= 1.0:
            self._fed = now
            self.feed()
