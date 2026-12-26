"""
자동 노멀라이즈 (자동 정규화): 엔진이 잰 들어온 소리의 크기(0.1초 칸, engine/apo/Level.h)를 곡마다 모아서 곡 하나에 값 하나로 맞춤. Qt 없음.

- 들어 본 곡: 저장해 둔 크기로 처음부터. 작은 곡은 피크가 -1 dBFS 를 안 넘는 만큼만, 많아야 6 dB 키움.
- 처음 듣는 곡: 재기만 하고 정확한 크기는 다시 틀 때부터. 그동안은 목표보다 GUARD_DB 넘게 큰 소리만 엔진이 나가기 직전에 줄임.
- 곡의 구별은 앱 + 제목 + 가수. 재생 앱마다 크기가 달라서 (스포티파이 · 유튜브는 스스로 맞추기도 함) 앱을 넣음.
"""
from __future__ import annotations

import json
import math
import re
import time
import unicodedata
from pathlib import Path

from . import engine_ctl, paths

TARGETS = ((-11.0, "크게"), (-14.0, "보통"), (-18.0, "작게"))        # LUFS
BOOST_MAX, CUT_MAX, PEAK_MAX = 6.0, 15.0, -1.0
SLOT_S = 0.1
TRUST_S = 20.0                      # 이만큼 들어야 저장
FULL = 0.8                          # 곡의 이만큼 들어야 피크를 다 본 것 → 키워도 됨
GUARD_DB = 6.0                      # 0.1초 크기가 목표보다 이만큼 넘게 크면 엔진이 바로 줄임 (곡 전체 크기보다 순간은 원래 더 큼)
SETTLE_S = 0.15
EDGE = 5
GONE_S = 10.0
ROUND_S = (60.0, 1200.0)            # 한 바퀴(곡 길이, 이 사이로)를 다 재면 저장하고 새로 모음: 한 곡 반복 · 긴 방송에서 끝없이 안 쌓이게
KEEP = 5000                         # 기억하는 곡 수 (오래된 것부터 지움)


def integrated(slots: list[tuple[float, float]]) -> tuple[float, float]:
    """(LUFS, 셈에 든 시간 초). BS.1770: 0.4초씩, -70 LUFS 와 평균 -10 LU 아래는 뺌."""
    ms = [s[0] for s in slots]
    blocks = [sum(ms[i:i + 4]) / 4 for i in range(len(ms) - 3)]
    floor = 10 ** ((-70 + 0.691) / 10)
    loud = [b for b in blocks if b > floor]
    if not loud:
        return -70.0, 0.0
    rel = sum(loud) / len(loud) / 10
    loud = [b for b in loud if b > rel] or loud
    return -0.691 + 10 * math.log10(sum(loud) / len(loud)), len(loud) * SLOT_S


def key_of(s) -> str:
    return "\x1f".join(re.sub(r"\s+", " ", unicodedata.normalize("NFKC", x).lower()).strip() for x in (s.app, s.title, s.artist))


class Store:
    """들어 본 곡의 크기: 설정 폴더의 song_levels.json {열쇠: [LUFS, 피크 dB, 들은 초, 끝까지 들었는지, 가장 큰 0.1초 LUFS]}."""

    def __init__(self, path: Path | None = None):
        self.path = path or Path(paths.user_dir()) / "song_levels.json"
        self.songs: dict[str, list] = {}
        try:
            for k, v in json.loads(self.path.read_text("utf-8")).items():
                lufs, peak, sec, full, top = [*v, v[0] + 12.0][:5]                      # (처음 판에는 top 이 없음)
                if all(math.isfinite(float(x)) for x in (lufs, peak, sec, top)):
                    self.songs[str(k)] = [float(lufs), float(peak), float(sec), bool(full), float(top)]
        except (OSError, ValueError, TypeError, AttributeError, IndexError):
            pass

    def put(self, key: str, lufs: float, peak: float, sec: float, full: bool, top: float):
        old = self.songs.pop(key, None)
        peak, top = round(peak, 2), round(top, 2)
        if old is not None and sec < old[2] * FULL:           # 조금만 다시 들음: 예전 것이 더 정확
            self.songs[key] = [old[0], max(old[1], peak), old[2], old[3], max(old[4], top)]
        else:
            self.songs[key] = [round(lufs, 2), peak, round(sec, 1), full or (old is not None and old[3]), top]
        while len(self.songs) > KEEP:
            self.songs.pop(next(iter(self.songs)))
        try:
            engine_ctl.atomic_write(self.path, json.dumps(self.songs, ensure_ascii=False))
        except OSError:
            pass


class Matcher:
    def __init__(self, store: Store):
        self.store = store
        self.key = ""
        self.slots: list[tuple[float, float]] = []
        self.known: list | None = None
        self.playing = False
        self.song = int(time.time() * 10) & 0x3FFFFFFF        # 곡이 바뀔 때마다 +1 (앱을 다시 켜도 앞의 것과 다르게)
        self.song_ms = 0                                      # 그때 새 곡이 이미 나온 시간
        self._pos = 0.0
        self._duration = 0.0
        self._seen = ("", 0.0)

    def feed(self, s, slots: list[tuple[float, float]], now: float | None = None):
        """s = 지금 곡 (now_playing.State, 없으면 None), slots = 새로 잰 칸 [(평균 제곱, 피크)]."""
        now = time.monotonic() if now is None else now
        key = key_of(s) if s is not None else ""
        if key != self._seen[0]:
            self._seen = (key, now)
        self.playing = s is not None and s.playing
        if s is not None and (s.playing or self.key != key):
            self.slots += slots
        age = now - self._seen[1]
        pos = s.position(now) if self.playing else 0.0
        if key != self.key and age >= (SETTLE_S if key else GONE_S):
            n = min(len(self.slots), math.ceil(pos / SLOT_S)) if pos < 3 else 0      # 바뀐 것을 알기 전에 잰 새 곡의 몫
            mine = self.slots[len(self.slots) - n:][3:]
            self.slots = self.slots[:max(0, len(self.slots) - n - EDGE)]      # 경계 근처는 어느 곡인지 확실하지 않아서 버림 (피크가 섞이면 안 됨)
            self.finish()
            self.key, self.slots = key, mine
            self._start(pos)
        elif key and key == self.key:
            self._duration = s.duration
            again = self.playing and pos < 3 and self._pos > pos + 10          # 같은 곡을 처음부터 다시 틂
            if again or len(self.slots) * SLOT_S >= min(max(s.duration or ROUND_S[1], ROUND_S[0]), ROUND_S[1]):
                if again:
                    self.slots = self.slots[:max(0, len(self.slots) - math.ceil(pos / SLOT_S))]
                self.finish()
                new = self.store.songs.get(key)
                if new is not None and (self.known is None or new[3] != self.known[3]):      # 재는 게 끝남 → 이제 제 크기로
                    self._start(pos)
        if self.playing:
            self._pos = pos

    def _start(self, pos: float):
        self.known = self.store.songs.get(self.key)
        self.song += 1
        self.song_ms = int(min(pos, 3.0) * 1000)
        self._pos = pos

    def finish(self):
        """지금 곡에서 잰 것을 저장."""
        lufs, sec = integrated(self.slots)
        if self.key and sec >= TRUST_S:
            peak, top = max(p for _m, p in self.slots), max(m for m, _p in self.slots)
            heard = len(self.slots) * SLOT_S
            self.store.put(self.key, lufs, 20 * math.log10(max(peak, 1e-6)), heard, self._duration > 0 and heard >= self._duration * FULL,
                           -0.691 + 10 * math.log10(top))
        self.slots = []

    def gain(self, target: float) -> float:
        """이 곡에 걸 크기 (dB). 처음 듣는 곡 · 곡을 모를 때는 0."""
        if self.known is None:
            return 0.0
        g = target - self.known[0]
        if g > 0:
            g = max(0.0, min(g, BOOST_MAX, PEAK_MAX - self.known[1])) if self.known[3] else 0.0
        return round(max(-CUT_MAX, g), 2)

    def guard(self, target: float) -> float:
        """나갈 때 이보다 큰 0.1초(LUFS)는 엔진이 줄임. 들어 본 곡은 그 곡의 가장 큰 곳까지는 안 건드림 (다음 곡이 갑자기 클 때만). 곡을 모르면 0 = 안 함."""
        if not self.key:
            return 0.0
        g = target + GUARD_DB
        return min(-0.1, max(g, self.known[4] + self.gain(target) + 2) if self.known is not None else g)

    def want(self, target: float) -> tuple:
        """엔진에 보낼 것: (크기 dB, 거기까지 ms, 막을 크기 LUFS, 곡 번호, 곡이 나온 ms, 재생 중) — engine_ctl.LevelWriter.write."""
        return self.gain(target), 300 if self.key else 3000, self.guard(target), self.song, self.song_ms, self.playing
