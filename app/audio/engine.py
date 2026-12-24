"""
실시간 재생 엔진.

- 슬롯 3개: 각 슬롯이 필터 체인(sos) + 게인을 가지고 항상 같은 입력을 처리한다.
- 들리는 슬롯을 바꿀 때 30ms 크로스페이드 → A/B 전환·노브 변경 시 '틱' 소리 없음.
- 새 체인을 넣을 땐 직전 입력 블록으로 필터 상태를 예열해서 과도음을 줄인다.
- 가상 음장(가상 스피커·방 울림)은 슬롯 앞에서 좌우를 섞는 단계 (켜고 끌 때 짧게 크로스페이드).
- process() 는 sounddevice 없이도 호출 가능 (테스트용).
"""
from __future__ import annotations

import threading
import numpy as np
from scipy.signal import sosfilt

from ..core import audio_devices

SR = 48000
N_SLOTS = 3


class _Slot:
    def __init__(self):
        self.sos = np.zeros((0, 6))
        self.zi = np.zeros((0, 2, 2))
        self.gain = 1.0
        self.loaded = False
        self.ch = [np.zeros((0, 6)), np.zeros((0, 6))]      # 채널별 추가 체인 (좌우 밸런스)
        self.zich = [np.zeros((0, 2)), np.zeros((0, 2))]


class AudioEngine:
    def __init__(self, sr: int = SR, block: int = 512, fade_ms: float = 30.0):
        self.sr = sr
        self.block = block
        self.fade_len = max(1, int(sr * fade_ms / 1000))
        self._lock = threading.Lock()
        self._src: np.ndarray | None = None
        self._tone = None             # 톤 제너레이터 (render(n) → (n,2)) — 있으면 _src 대신
        self._pos = 0
        self._loop: tuple[int, int] | None = None   # 구간 반복 (시작, 끝) 샘플
        # 소리를 바꿀 때 이전 소리는 짧게 줄이며 끝냄 (중간에 뚝 끊겨 새 소리와 붙어 들리지 않게)
        self._old: np.ndarray | None = None
        self._old_pos = 0
        self._old_left = 0
        self.switch_fade = max(1, int(sr * 0.025))
        self._slots = [_Slot() for _ in range(N_SLOTS)]
        self._cur = np.zeros(N_SLOTS)      # 현재 믹스 게인
        self._tgt = np.zeros(N_SLOTS)      # 목표 믹스 게인
        self._active = 0
        self._tgt[0] = 1.0
        self._cur[0] = 1.0
        self._last_in = np.zeros((block, 2), np.float32)
        self.master = 10 ** (-6 / 20)
        self.clip_count = 0           # 0dBFS 를 넘은 블록 수 (UI 가 읽어 감)
        self.peak_db = -120.0         # 직전 블록 최대 레벨
        self.playing = False
        self._stream = None
        self.device = None
        self.on_error = None
        self._spatial = None          # 처리기 (process((F,2)) → (F,2)) 또는 None
        self._sp_cur = 0.0            # 젖은 소리 비율 (0 = 끔)
        self._sp_tgt = 0.0

    def set_spatial(self, proc, on: bool = True):
        """가상 음장 처리기 교체·켜기/끄기. proc 이 None 이면 끔."""
        with self._lock:
            if proc is not None and proc is not self._spatial:
                self._spatial = proc
            self._sp_tgt = 1.0 if (on and self._spatial is not None) else 0.0

    @property
    def spatial_on(self) -> bool:
        return self._sp_tgt > 0

    # ---------- 소스 ----------
    def set_source(self, x: np.ndarray | None, restart: bool = True, start: int = 0):
        """start: 처음 재생 위치 (샘플). 반복 재생 소리의 끝쪽 쉼에서 시작하면 '잠깐 쉬고 처음부터'."""
        with self._lock:
            self._begin_switch_fade()
            self._src = x
            self._tone = None
            self._loop = None                           # 다른 소리면 구간 반복은 풀림
            if restart or x is None or self._pos >= len(x):
                self._pos = min(max(int(start), 0), len(x) - 1) if x is not None and len(x) else 0

    def set_tone(self, tone):
        """톤 제너레이터를 소리로 (공진 찾기). 주파수는 tone.set_freq 로 바로 바뀜. 이전 소리는 짧게 줄이며 끝냄."""
        with self._lock:
            self._begin_switch_fade()
            self._src = None
            self._tone = tone
            self._loop = None
            self._pos = 0

    def rewind(self, start: int = 0):
        with self._lock:
            self._begin_switch_fade()
            src = self._src
            self._pos = min(max(int(start), 0), len(src) - 1) if src is not None and len(src) else 0

    def _begin_switch_fade(self):
        """(잠금 안에서) 지금 소리를 이어서 switch_fade 동안 줄이며 섞음."""
        src = self._src
        if self.playing and src is not None and len(src):
            self._old, self._old_pos, self._old_left = src, self._pos, self.switch_fade
        else:
            self._old, self._old_left = None, 0

    @property
    def position_sec(self) -> float:
        return self._pos / self.sr

    @property
    def duration_sec(self) -> float:
        src = self._src
        return 0.0 if src is None else len(src) / self.sr

    def seek(self, sec: float):
        """재생 위치 옮기기 (A/B 슬롯은 같은 입력을 보므로 둘 다 같이 옮겨짐)."""
        with self._lock:
            if self._src is None or len(self._src) == 0:
                return
            self._pos = int(min(max(sec, 0.0) * self.sr, len(self._src) - 1))

    @property
    def loop_sec(self) -> tuple[float, float] | None:
        lp = self._loop
        return None if lp is None else (lp[0] / self.sr, lp[1] / self.sr)

    def set_loop(self, a_sec: float | None, b_sec: float | None = None):
        """구간 반복 [a, b) — None 이면 해제. 너무 짧으면(0.5초 미만) 해제."""
        with self._lock:
            if a_sec is None or b_sec is None or self._src is None:
                self._loop = None
                return
            a, b = sorted((int(max(a_sec, 0) * self.sr), int(max(b_sec, 0) * self.sr)))
            b = min(b, len(self._src))
            if b - a < self.sr // 2:
                self._loop = None
                return
            self._loop = (a, b)
            if not a <= self._pos < b:
                self._pos = a

    # ---------- 슬롯 ----------
    @property
    def active(self) -> int:
        return self._active

    def free_slots(self) -> list[int]:
        """지금 들리는 슬롯을 뺀 나머지를, 소리가 작은(페이드아웃이 많이 끝난) 순으로."""
        with self._lock:
            rest = [i for i in range(N_SLOTS) if i != self._active]
            return sorted(rest, key=lambda i: self._cur[i])

    def load(self, slot: int, sos: np.ndarray, gain: float = 1.0, ch=None):
        """ch: (L 체인, R 체인) — 공통 체인 뒤에 채널마다 따로 거는 필터 (없으면 None)."""
        sos = np.asarray(sos, float).reshape(-1, 6)
        zi = np.zeros((len(sos), 2, 2))
        warm = self._last_in
        if len(sos):
            # 직전 입력으로 예열
            warm, zi = sosfilt(sos, self._last_in, axis=0, zi=zi)
        chs = [np.zeros((0, 6)), np.zeros((0, 6))] if ch is None else [np.asarray(c, float).reshape(-1, 6) for c in ch]
        zich = []
        for c, cs in enumerate(chs):
            z = np.zeros((len(cs), 2))
            if len(cs):
                _, z = sosfilt(cs, warm[:, c], zi=z)
            zich.append(z)
        with self._lock:
            s = self._slots[slot]
            s.sos, s.zi, s.gain, s.loaded = sos, zi, float(gain), True
            s.ch, s.zich = chs, zich

    def select(self, slot: int):
        with self._lock:
            self._tgt[:] = 0.0
            self._tgt[slot] = 1.0
            self._active = slot

    def set_chain(self, sos: np.ndarray, gain: float = 1.0, ch=None) -> int:
        """한 체인만 들을 때: 빈 슬롯에 넣고 그쪽으로 크로스페이드."""
        slot = self.free_slots()[0]
        self.load(slot, sos, gain, ch)
        self.select(slot)
        return slot

    def set_ab(self, sos_a, gain_a, sos_b, gain_b, start: str = "A", ch=None) -> tuple[int, int]:
        """A/B 비교용 두 슬롯을 채우고 (A 또는 B 슬롯 번호) 반환. ch 는 양쪽 공통."""
        free = self.free_slots()
        sa, sb = free[0], free[1]
        self.load(sa, sos_a, gain_a, ch)
        self.load(sb, sos_b, gain_b, ch)
        self.select(sa if start == "A" else sb)
        return sa, sb

    def set_master_db(self, value_db: float):
        self.master = 10 ** (value_db / 20)

    # ---------- 처리 ----------
    def process(self, frames: int) -> np.ndarray:
        out = np.zeros((frames, 2), np.float32)
        with self._lock:
            src = self._src
            tone = self._tone
            if tone is None and (src is None or len(src) == 0):
                return out
            # 소스에서 frames 만큼 (반복 재생 · 구간 반복이면 그 구간만)
            if tone is not None:
                x = tone.render(frames).astype(np.float64)
            elif self._loop is not None:
                a, b = self._loop
                if not a <= self._pos < b:
                    self._pos = a
                idx = a + (self._pos - a + np.arange(frames)) % (b - a)
                self._pos = int(a + (self._pos - a + frames) % (b - a))
                x = src[idx].astype(np.float64)
            else:
                idx = (self._pos + np.arange(frames)) % len(src)
                self._pos = int((self._pos + frames) % len(src))
                x = src[idx].astype(np.float64)
            if self._old is not None and self._old_left > 0:
                old, k = self._old, min(frames, self._old_left)
                oi = (self._old_pos + np.arange(k)) % len(old)
                ramp = (self._old_left - np.arange(k)) / self.switch_fade
                x[:k] += old[oi].astype(np.float64) * ramp[:, None]
                self._old_pos = int((self._old_pos + k) % len(old))
                self._old_left -= k
                if self._old_left <= 0:
                    self._old = None
            if self._spatial is not None and (self._sp_cur > 0 or self._sp_tgt > 0):
                wet = self._spatial.process(x)
                d = self._sp_tgt - self._sp_cur
                m = self._sp_cur + np.sign(d) * np.minimum(np.arange(1, frames + 1) / self.fade_len, abs(d))
                self._sp_cur = float(m[-1])
                x = x * (1 - m[:, None]) + wet * m[:, None]
            self._last_in = x[-self.block:].astype(np.float32) if frames >= self.block else x.astype(np.float32)

            t = np.arange(1, frames + 1)
            rate = 1.0 / self.fade_len
            acc = np.zeros((frames, 2))
            for i, s in enumerate(self._slots):
                delta = self._tgt[i] - self._cur[i]
                g = self._cur[i] + np.sign(delta) * np.minimum(t * rate, abs(delta))
                self._cur[i] = g[-1]
                if not s.loaded:
                    continue
                if len(s.sos):
                    y, s.zi = sosfilt(s.sos, x, axis=0, zi=s.zi)
                else:
                    y = x
                if len(s.ch[0]) or len(s.ch[1]):
                    y = np.array(y, copy=True)
                    for c in (0, 1):
                        if len(s.ch[c]):
                            y[:, c], s.zich[c] = sosfilt(s.ch[c], y[:, c], zi=s.zich[c])
                if g.max() > 0:
                    acc += y * (g[:, None] * s.gain)
            acc *= self.master
        peak = float(np.max(np.abs(acc))) if frames else 0.0
        self.peak_db = 20 * np.log10(peak + 1e-12)
        if peak > 1.0:
            self.clip_count += 1
        np.clip(acc, -1.0, 1.0, out=acc)
        out[:] = acc
        return out

    # ---------- sounddevice ----------
    @staticmethod
    def output_devices() -> list[tuple[int, str]]:
        try:
            import sounddevice as sd
        except ImportError:
            return []
        res = []
        apis = sd.query_hostapis()
        for i, d in enumerate(sd.query_devices()):
            if d["max_output_channels"] >= 2:
                res.append((i, f"{d['name']} ({apis[d['hostapi']]['name']})"))
        return res

    def _callback(self, outdata, frames, time_info, status):  # noqa: ARG002
        try:
            outdata[:] = self.process(frames)
        except Exception as e:  # noqa: BLE001 - 콜백에서 예외가 나면 스트림이 죽음
            outdata[:] = 0
            if self.on_error:
                self.on_error(str(e))

    def start(self):
        if self.playing:
            return
        import sounddevice as sd
        device = self.device
        if isinstance(device, str):      # 이름 → 지금 번호 (꽂고 빼면 번호가 바뀜)
            device = next((i for i, name in self.output_devices() if name == device), None)
        audio_devices.hold(self)
        try:
            self._stream = sd.OutputStream(samplerate=self.sr, channels=2, dtype="float32",
                                           blocksize=self.block, device=device,
                                           callback=self._callback, latency="low")
            self._stream.start()
        except BaseException:
            audio_devices.release(self)
            raise
        self.playing = True

    def stop(self):
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None
                audio_devices.release(self)
        self.playing = False

    def set_device(self, device: str | None):
        """device = output_devices() 의 이름, None = 시스템 기본 장치."""
        was = self.playing
        self.stop()
        self.device = device
        if was:
            self.start()
