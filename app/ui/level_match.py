"""
자동 노멀라이즈를 돌리는 곳: 엔진이 잰 칸을 읽어 곡마다 모으고(core/song_level.py), 정한 크기를 엔진에 써 줌.
'DSP' 탭에서 켜 둔 장치가 있을 때만 0.25초마다 봄 (창이 트레이로 숨어도). 지금 곡은 가사 탭의 Watcher.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer

from ..core import chains, engine_ctl, song_level


class LevelMatch(QObject):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.reader, self.writer = engine_ctl.MeterReader(), engine_ctl.LevelWriter()
        self.match: song_level.Matcher | None = None          # 처음 켤 때 만듦
        self._seq: tuple[str, int] | None = None              # (재는 장치, 읽은 칸 수)
        self.heard = 0.0                                      # 마지막으로 새 칸을 받은 때
        self.gains: dict[str, float] = {}                     # 장치 → 지금 엔진에 걸린 크기
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(lambda: self.tick())

    def targets(self) -> dict[str, float]:
        """{연결한 장치: 목표 LUFS}."""
        s = self.win.setup
        if not (s.enabled and self.win.info.installed):
            return {}
        got = {d.id: chains.level_block(s, s.chain_for(d.id)) for d in self.win.devices if d.attached}
        return {i: float(b.params.get("target", -14)) for i, b in got.items() if b is not None}

    def update(self):
        """켜고 끔 · 장치가 바뀐 뒤 (StemsPage 와 같은 0.5초 타이머가 부름)."""
        on = bool(self.targets())
        self.win.lyrics.keep_watching("level", on)
        if on and not self._timer.isActive():
            self.match = self.match or song_level.Matcher(song_level.Store())
            self._timer.start()
        elif not on and self._timer.isActive():
            self._timer.stop()
            self._seq = None
            self.gains = {}
            self.match.finish()

    def _slots(self, device: str) -> list[tuple[float, float]]:
        """지난번 뒤로 새로 잰 칸들."""
        got = self.reader.level(device)
        if got is None:
            return []
        seq, gain, ms, peak = got
        self.gains[device] = gain
        old, self._seq = self._seq, (device, seq)
        if old is None or old[0] != device or not old[1] <= seq:       # 다른 장치 · 엔진이 다시 시작함
            return []
        n = min(seq - old[1], engine_ctl.LEVEL_SLOTS)
        return [(ms[i % len(ms)], peak[i % len(ms)]) for i in range(seq - n, seq)]

    def tick(self, now: float | None = None):
        now = time.monotonic() if now is None else now
        want = self.targets()
        if not want:
            return
        dev = self.win._listening()
        slots = self._slots(dev if dev in want else next(iter(want)))
        if slots:
            self.heard = now
        self.match.feed(self.win.lyrics.watcher.state, slots, now)
        for d, target in want.items():
            self.writer.write(d, *self.match.want(target))

    def status(self, target: float) -> str:
        """DSP 탭에 보일 글."""
        m = self.match
        if m is None or not self._timer.isActive() or not m.key:
            return "음악을 틀면 곡마다 크기를 맞춰요"
        if time.monotonic() - self.heard > 3:
            return "소리가 나면 재기 시작해요"
        g = m.gain(target) if m.known is not None else min(self.gains.values(), default=0.0)      # 처음 듣는 곡은 엔진이 줄인 만큼
        if g <= -0.5:
            return f"큰 곡이라 {-g:.1f} dB 줄였어요"
        if g >= 0.5:
            return f"작은 곡이라 {g:.1f} dB 키웠어요"
        if m.known is None:
            return "이 곡의 크기를 재고 있어요"
        if m.known[0] < target - 0.5 and g < 0.05:
            return "작은 곡이지만 키우면 깨져서 그대로 뒀어요" if m.known[3] else "작은 곡이에요 · 끝까지 들으면 다음부터 키워요"
        return "알맞은 크기예요"

    def delay_s(self) -> float:
        """음량 맞춤 때문에 소리가 늦게 나오는 만큼 (초). 스템을 나누는 중이면 그 안에 들어 있어서 안 더함."""
        return engine_ctl.LEVEL_DELAY_S if self._timer.isActive() and self.win._listening() in self.targets() else 0.0

    def shutdown(self):
        self._timer.stop()
        if self.match is not None:
            self.match.finish()
        self.reader.close()
        self.writer.close()
