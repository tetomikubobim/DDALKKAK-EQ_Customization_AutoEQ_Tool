"""지금 '들리는' 곡 위치. 스템을 나누면 소리가 0.6~2초 (노래방은 6초) 늦게 나오므로 재생 앱이 알려 주는 위치와 다름.
가만히 재생 중이면 (위치 - 늦음) 이면 되지만, 되감기 · 멈춤 · 다시 재생 뒤 그만큼의 시간은 옛 소리가 나옴
→ 언제(엔진이 받은 소리의 몇 번째 프레임에서) 바뀌었는지 적어 두고, 지금 나가는 프레임이 거기에 닿으면 넘어감.
사람이 옮긴 것이면 cut 으로 알려서 노래방이 그 옛 소리를 끄고, 곡이 저절로 끝나 넘어간 것이면 tail 로 앞 곡의 자리를 이어서 알려 줌.
엔진은 소리가 멈추면 늦춘 소리도 그대로 멈춰 두므로 시계 대신 프레임으로 셈. Qt 를 쓰지 않음.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

STILL_S = 1.5                             # 재생 중이라는데 이만큼 새 소리가 없으면 다른 장치로 듣는 것
SLIP_S = 1.5                              # 위치가 이만큼 안으로 어긋난 것은 옮긴 게 아니라 끊겼다 이어진 것 (인터넷 · 늦게 알려 옴)
END_S, FADE_S = 2.5, 13.0                 # 곡의 끝에서 이 안이면 저절로 끝난 것 (다음 곡과 겹쳐 틀기는 길면 12초)
NEVER = float("-inf")


@dataclass
class _Part:
    frame: float                          # 이 프레임부터
    pos: float                            # 곡의 이 위치
    playing: bool
    was: float | None = None              # 그때까지 이어지던 위치 (None = pos 와 같음)


class Heard:
    def __init__(self):
        self.waiting = False              # 옮긴 자리의 소리가 아직 안 나옴
        self.left = 0.0                   # 나올 때까지 남은 초
        self.begin: tuple[float, float] | None = None      # 기다리는 자리: (프레임, 곡 위치)
        self.tail: float | None = None    # 앞 곡이 저절로 끝나서 그 끝소리가 아직 나오는 중: 앞 곡의 위치
        self.cut: tuple[int, float] | None = None          # 사람이 옮김: (gen, 이 프레임 앞은 옛 소리). 쓴 쪽이 비움
        self.clear()

    def clear(self):
        self._parts: list[_Part] = []
        self._last = None                 # (곡, 재생 중, 위치, 때, 상태를 읽은 때, 곡 길이)
        self._gen, self._write, self._moved, self._still = None, 0, 0.0, 0
        self._delay = None                # 늦추던 길이 (프레임). None = 아직 모름
        self._old: tuple[float, float] | None = None       # 저절로 끝난 앞 곡: (끝난 프레임, 그때 위치)
        self._rest()

    def _rest(self):
        self.waiting, self.left, self.begin, self.tail = False, 0.0, None, None

    def position(self, s, pos: float, line, now: float | None = None) -> float | None:
        """s = now_playing.State, pos = 재생 앱의 위치, line = (gen, 받은 프레임, 늦춤 프레임, 샘플레이트) 또는 None.
        늦추지 않는 중이면 None. 옮긴 자리의 소리가 나오기 전에는 그 자리에서 기다림."""
        now = time.monotonic() if now is None else now
        if s is None or line is None or line[2] <= 0:
            self.clear()
            if s is not None and line is not None:
                self._gen, self._delay = line[0], 0        # 엔진은 있는데 안 늦추는 중 → 켜면 그때 들어온 소리부터 나옴
            return None
        gen, write, delay, rate = line
        if write != self._write or gen != self._gen:
            self._write, self._moved = write, now
        elif now - self._moved > 0.15:
            self._still = write
        if s.playing and now - self._moved > STILL_S:
            self.clear()
            self._write, self._gen = write, gen
            return None
        self._parts_for(s, pos, gen, write, delay, rate, now)
        self._last = s.id, s.playing, pos, now, s.at, s.duration
        head, ps = write - delay, self._parts
        while len(ps) > 1 and ps[1].frame <= head:
            ps.pop(0)
        self._rest()
        if head < ps[0].frame:
            self.waiting, self.left, self.begin = True, (ps[0].frame - head) / rate, (ps[0].frame, ps[0].pos)
            if self._old is not None and self._old[0] == ps[0].frame:
                self.tail = max(0.0, self._old[1] - self.left * s.rate)
            return ps[0].pos
        self._old = None
        if len(ps) == 1:
            return max(ps[0].pos, pos - delay / rate) if ps[0].playing and ps[0].frame >= 0 else pos - delay / rate if s.playing else pos
        if not ps[0].playing:
            return ps[0].pos
        return max(0.0, (ps[1].pos if ps[1].was is None else ps[1].was) - (ps[1].frame - head) / rate * s.rate)

    def _parts_for(self, s, pos, gen, write, delay, rate, now):
        last, speed = self._last, s.rate or 1.0
        old, self._delay = self._delay, delay
        if old is not None and gen == self._gen and s.playing and abs(delay - old) > 0.3 * rate and (not old or max(old, delay) > 2.2 * rate):
            self._parts = [_Part(write, pos, True)]          # 켬 · 긴 지연으로 바꿈: 엔진이 그만큼 쉬었다가 지금 들어온 소리부터 내보냄 (StemLink::Step)
            self._old = None
            return
        if gen != self._gen:                                  # 엔진이 새로 시작함: 처음부터 다시 채움
            fresh = self._gen is not None and s.playing
            self._gen, self._still = gen, 0
            self._parts = [_Part(0, max(0.0, pos - write / rate * speed), True)] if fresh else [_Part(NEVER, 0.0 if s.playing else pos, s.playing)]
            return
        if not self._parts or last is None:
            self._parts = [_Part(NEVER, 0.0 if s.playing else pos, s.playing)]
            return
        sid, playing, was, at, seen, length = last
        want = was + (now - at) * speed if playing else was
        ended = playing and not s.playing and -0.05 <= want - pos < 1.5      # 멈춤: 위치가 조금 뒤로 (알려 온 것이 늦어서)
        began = not playing and s.playing and -0.05 <= pos - was < 1.5
        if s.id == sid and (ended or began or playing == s.playing and abs(want - pos) <= 0.4):
            if playing == s.playing:
                return
            t = now - (want - pos if ended else pos - was) / speed
            self._parts.append(_Part(self._frame(t, write, rate, now), pos if ended else was, s.playing))
            return
        t = min(now, max(seen, getattr(s, "moved", 0.0) or now))      # 옮긴 때 (모르면 지금)
        if s.playing:
            t = max(t, now - pos / speed)
        new = _Part(self._frame(t, write, rate, now), max(0.0, pos - (now - t) * speed) if s.playing else pos, s.playing)
        if s.id == sid and playing and s.playing and abs(want - pos) < SLIP_S:
            new.was = want - (now - t) * speed                # 나오던 소리는 그대로 이어지다가 거기서 어긋남
            self._parts.append(new)
            return
        ended = want >= length - (END_S if s.id == sid else FADE_S) if length > 0 else s.id != sid
        self._old = (new.frame, want - (now - t) * speed if playing else want) if ended and s.id != sid else None
        if not ended:
            self.cut = gen, new.frame
        self._parts = [new]

    def _frame(self, t, write, rate, now) -> float:
        """그때 엔진이 받은 프레임."""
        return max(self._still, self._parts[-1].frame, write - max(0.0, self._moved - t) * rate)
