"""
노래방: 원곡 보컬과 마이크의 음정을 0.05초마다 재서 점수를 냄. 모두 이 PC 안에서 하고, 마이크 소리는 저장하지도 보내지도 않음.

- 원곡 보컬 = DdkStem 이 나눠서 엔진에 돌려주는 공유 메모리(engine/apo/StemShm.h)의 보컬 갈래를 읽기만 함 (VocalTap).
- 마이크 = sounddevice (Mic). 스피커로 되돌려 틀지는 않음.
- 두 쪽 다 '들린 때'(time.monotonic)를 붙여 모으므로 스템 지연 · 곡 위치와 상관없이 맞춰 볼 수 있음. 남은 차이(마이크가 늦는 것)는 score() 가 찾음.
- 스피커에서 새어 들어온 반주는 크기로 거름: 원곡 보컬이 쉴 때의 마이크 크기보다 확실히 커야 부른 것으로 침.
Qt 를 쓰지 않음.
"""
from __future__ import annotations

import bisect
import ctypes
import math
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from . import audio_devices, stems

STEP_S, WIN_S = 0.05, 0.064              # 음정을 재는 간격 · 한 번에 보는 길이
F_LOW, F_HIGH = 70.0, 1100.0
MIN_S = 8.0                              # 원곡 보컬이 이만큼은 나와야 점수를 냄
KEEP_S = 1800.0                          # 이보다 오래된 것은 버림
TUNED = 0.6                              # 소리의 이만큼이 찾은 음들의 배음이면 pitch 가 못 찾았어도 여럿이 부르는 것
SILENT = 0.10                            # 원곡 보컬의 이만큼도 안 불렀으면 '안 부름'
LAG_MAX = 20                             # 마이크가 이만큼(칸)까지 늦어도 맞춰 봄 (1초)
CHANCE, FULL = 0.50, 0.95                # 아무렇게나 불러도 맞는 정도 · 이만큼 맞으면 만점
LUCK = 0.15                              # 원곡에 같이 나는 음이 하나 늘 때마다 아무렇게나 불러도 더 맞는 정도
# 보컬을 얼마나 남길지 (dB)
OFF_DB = -100.0
GUIDES = ((OFF_DB, "보컬 없애기"), (-24.0, "아주 작게 남기기"), (-12.0, "작게 남기기"), (-6.0, "반쯤 남기기"))
TIERS = ((90, "100"), (75, "90"), (60, "70"), (40, "50"), (20, "30"), (0, "0"))      # (이 점수부터, 그림 이름)
NONE = "none"


# ---------------- 음정 ----------------
def pitch(x: np.ndarray, rate: int) -> tuple[float, float]:
    """소리 한 토막 → (음 높이 MIDI, 크기 dB). 음정이 없으면 (숨소리 · 조용함) 높이는 nan. YIN 방식."""
    x = np.asarray(x, np.float64)
    x = x - x.mean()
    db = 10 * np.log10(float(np.mean(x * x)) + 1e-12)
    top, low = int(rate / F_LOW), max(2, int(rate / F_HIGH))
    w = len(x) - top - 2
    if db < -65 or w < top:
        return float("nan"), db
    n = 1 << int(np.ceil(np.log2(len(x) + w)))
    r = np.fft.irfft(np.conj(np.fft.rfft(x[:w], n)) * np.fft.rfft(x, n), n)[:top + 2]
    e = np.concatenate([[0.0], np.cumsum(x * x)])
    d = np.maximum(e[w] + (e[w:w + top + 2] - e[:top + 2]) - 2 * r, 0.0)
    c = np.ones(top + 2)
    c[1:] = d[1:] * np.arange(1, top + 2) / np.maximum(np.cumsum(d[1:]), 1e-12)
    under = np.nonzero(c[low:top] < 0.15)[0]
    if len(under):
        k = low + int(under[0])
        while k + 1 < top and c[k + 1] < c[k]:
            k += 1
    else:
        k = low + int(np.argmin(c[low:top]))
        if c[k] > 0.28:
            return float("nan"), db
    a, b, z = c[k - 1], c[k], c[k + 1]
    bend = a - 2 * b + z
    lag = k + (float(np.clip(0.5 * (a - z) / bend, -0.5, 0.5)) if bend > 1e-12 else 0.0)
    return 69 + 12 * float(np.log2(rate / lag / 440)), db


def _apart(a, b):
    """두 음이 떨어진 정도 (반음, 옥타브는 달라도 됨) 0~6."""
    return np.abs((a - b + 6) % 12 - 6)


@lru_cache(maxsize=4)
def _combs(rate: int) -> tuple[int, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """음(0.25 반음씩)마다 배음 열 개의 자리: (FFT 길이, 음, 자리, 배음과 배음 사이, 무게)."""
    n = 1 << math.ceil(math.log2(rate / 6))
    notes = np.arange(37.0, 86.0, 0.25)
    f = 440 * 2 ** ((notes[:, None] - 69) / 12) * np.arange(1, 11) * n / rate
    w = 0.84 ** np.arange(10) * (f < n // 2 - 2)
    f = np.minimum(f, n // 2 - 2)
    return n, notes, f.astype(int), (f - f[:, :1] / 2).astype(int), w


def voices(x: np.ndarray, rate: int) -> tuple[float, float, float, float]:
    """원곡 보컬 한 토막 → (높이, 크기, 같이 나는 다른 음 둘 — 없으면 nan). 화음 · 코러스가 겹치면 pitch 는 어느 목소리도 아닌 음을
    내는 일이 많아서 (잘 불러도 음정이 0~70점), 배음을 더한 크기가 가장 큰 음부터 찾고 지우기를 세 번."""
    m, db = pitch(x, rate)
    if db < -65:
        return m, db, m, m
    n, notes, at, mid, w = _combs(rate)
    x = np.asarray(x, np.float64)
    a = np.sqrt(np.abs(np.fft.rfft((x - x.mean()) * np.hanning(len(x)), n)))
    a = np.maximum(a - np.percentile(a[:int(5000 * n / rate)], 40), 0.0)
    got, first, wide, low = [], 0.0, int(22 * n / rate) + 1, int(4000 * n / rate)
    whole = a[:low].sum()
    for _ in range(3):
        s = ((np.maximum(a[at], a[at + 1]) - 0.5 * a[mid]) * w).sum(1)      # 배음 사이에도 소리가 있으면 한 옥타브 낮게 본 것
        k = int(np.argmax(s))
        first = first or float(s[k])
        if s[k] <= 0 or s[k] < 0.55 * first:
            break
        got.append(float(notes[k]))
        for b in at[k][w[k] > 0]:
            a[max(0, b - wide):b + wide + 2] *= 0.15
    if m != m and (not got or a[:low].sum() > (1 - TUNED) * whole):         # 숨 · 자음 · 잡음
        return m, db, m, m
    if got and not _apart(m, got[0]) <= 0.7:
        m = got[0]
    more = [q for i, q in enumerate(got) if all(_apart(q, o) > 0.7 for o in (m, *got[:i]))]
    return m, db, *(more + [float("nan")] * 2)[:2]


def level(x: np.ndarray, _rate: int) -> tuple[float, float]:
    """크기만 (반주): (nan, dB)."""
    return float("nan"), 10 * float(np.log10(np.mean(np.square(x, dtype=np.float64)) + 1e-12))


class PitchStream:
    """이어지는 소리 → frames 에 (들린 때, 높이, 크기 — voices 면 같이 나는 음 둘도) 를 STEP_S 마다."""

    def __init__(self, measure=None):
        self.frames: deque = deque(maxlen=int(KEEP_S / STEP_S))
        self._measure = measure or pitch
        self.clear()

    def clear(self):
        self._rate, self._buf = 0, np.zeros(0, np.float32)

    def push(self, x: np.ndarray, end: float, rate: int):
        """x 의 끝이 들린(들릴) 때 = end."""
        if rate != self._rate:
            self._rate, self._buf = rate, np.zeros(0, np.float32)
        b = np.concatenate([self._buf, np.asarray(x, np.float32)])
        win, hop, at = int(WIN_S * rate), int(STEP_S * rate), 0
        while len(b) - at >= win:
            self.frames.append((end - (len(b) - at - win / 2) / rate, *self._measure(b[at:at + win], rate)))
            at += hop
        self._buf = b[at:]


# ---------------- 원곡 보컬 ----------------
RING, HEADER = 1 << 19, 4096
VOCAL = 6                                # stem[12][RING] 가운데 보컬 왼쪽 · 오른쪽
SHM_SIZE = HEADER + 14 * RING * 4


class _StemShm(ctypes.Structure):
    """engine/apo/StemShm.h 의 앞부분."""
    _fields_ = [("magic", ctypes.c_uint32), ("version", ctypes.c_uint32), ("rate", ctypes.c_uint32), ("wanted", ctypes.c_uint32),
                ("delay", ctypes.c_uint32), ("active", ctypes.c_uint32), ("owner", ctypes.c_uint64), ("owner_tick", ctypes.c_uint64),
                ("gen", ctypes.c_uint64), ("write", ctypes.c_uint64), ("missed", ctypes.c_uint64), ("helper_tick", ctypes.c_uint64),
                ("stem_gen", ctypes.c_uint64), ("stem_pos", ctypes.c_uint64), ("ready", ctypes.c_uint32), ("spare", ctypes.c_uint32),
                ("hush_gen", ctypes.c_uint64), ("hush_to", ctypes.c_uint64)]


def key_delay(rate: int) -> float:
    """음정을 바꾸는 동안 더 늦어지는 만큼 (초). engine/core/KeyShift.h 의 LatencyFor 와 같아야 함."""
    n = 1 << math.ceil(math.log2(math.ceil(rate * 0.06)))
    return (n + n // 4 + 64) / rate


class VocalTap:
    """듣는 장치의 나뉜 보컬을 새로 나온 만큼 읽음 (hush 말고는 읽기만). 한 스레드에서만 씀."""

    def __init__(self):
        self._k = self._handle = self._view = None
        self._dev, self._seen = "", (0, 0)            # (gen, 여기까지 읽음)
        self.key = 0                                  # 지금 옮긴 음정 (반음)
        self.back: np.ndarray | None = None           # 마지막에 읽은 보컬과 같은 자리의 반주 (모노)
        if sys.platform == "win32":
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenFileMappingW.restype = k.MapViewOfFile.restype = ctypes.c_void_p
            k.OpenFileMappingW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
            k.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_size_t]
            k.UnmapViewOfFile.argtypes = k.CloseHandle.argtypes = [ctypes.c_void_p]
            self._k = k

    def close(self):
        if self._view:
            self._k.UnmapViewOfFile(self._view)
        if self._handle:
            self._k.CloseHandle(self._handle)
        self._view = self._handle = None
        self._seen = (0, 0)

    def _map(self, gid: str, access: int, size: int) -> tuple:
        """(핸들, 주소). 없으면 (None, None)."""
        for ns in ("Global\\", "Local\\"):
            h = self._k.OpenFileMappingW(access, 0, f"{ns}DDALKKAK_EQ_stem_{gid}")
            v = self._k.MapViewOfFile(h, access, 0, 0, size) if h else None
            if v and (lambda s: s.magic == 0x534B4444 and s.version == 2)(_StemShm.from_address(v)):
                return h, v
            if v:
                self._k.UnmapViewOfFile(v)
            if h:
                self._k.CloseHandle(h)
        return None, None

    def _open(self, gid: str) -> bool:
        self._handle, self._view = self._map(gid, 0x0004, SHM_SIZE)      # FILE_MAP_READ
        return self._view is not None

    def hush(self, device: str, gen: int, frame: float) -> bool:
        """엔진이 늦춰 둔 소리 가운데 frame 앞의 것은 들려주지 않게 함 (곡을 옮긴 뒤의 옛 소리). gen · frame = heard.Heard.cut."""
        if self._k is None or not device:
            return False
        h, v = self._map(stems.gid_of(device), 0x0006, HEADER)           # 읽고 쓰기, 앞부분만
        if not v:
            return False
        s = _StemShm.from_address(v)
        if ok := s.gen == gen:
            s.hush_to = max(0, round(frame))
            s.hush_gen = gen
        self._k.UnmapViewOfFile(v)
        self._k.CloseHandle(h)
        return ok

    def _attach(self, device: str) -> _StemShm | None:
        if self._k is None or not device:
            return None
        gid = stems.gid_of(device)
        if gid != self._dev:
            self.close()
            self._dev = gid
        if self._view is None and not self._open(gid):
            return None
        s = _StemShm.from_address(self._view)
        if s.magic != 0x534B4444:                       # 엔진이 닫음
            self.close()
            return None
        return s

    def line(self, device: str) -> tuple[int, int, int, int] | None:
        """엔진이 소리를 늦추는 모습: (gen, 받은 프레임, 늦춤 프레임 — 안 늦추면 0, 샘플레이트). heard.Heard 용."""
        s = self._attach(device)
        if s is None or not 8000 <= s.rate <= 192000:
            return None
        return s.gen, s.write, s.delay + round(self.late(s.rate) * s.rate) if s.active else 0, s.rate

    @property
    def seen(self) -> tuple[int, int]:
        """(gen, 여기까지 읽은 프레임)."""
        return self._seen

    def late(self, rate: int) -> float:
        """스템 뒤에서 더 늦어지는 만큼 (초): 음정을 바꾸는 중."""
        return key_delay(rate) if self.key else 0.0

    def read(self, device: str) -> tuple[np.ndarray, float, int] | None:
        """(새 보컬 모노, 그 끝이 들릴 때, 샘플레이트). 새것이 없으면 None."""
        s = self._attach(device)
        if s is None:
            return None
        gen, rate, pos, now = s.gen, s.rate, s.stem_pos, time.monotonic()
        wait = (pos + (s.delay if s.active else 0) - s.write) / rate if rate else 0.0
        if s.stem_gen != gen or not 8000 <= rate <= 192000:
            return None
        old, self._seen = self._seen, (gen, pos)
        if old[0] != gen or not 0 < pos - old[1] <= RING // 2:      # 새 스트림 · 처음 · 너무 밀림: 다음부터
            return None
        i = np.arange(old[1], pos) & (RING - 1)

        def mono(c):
            return np.nan_to_num(sum(np.ctypeslib.as_array((ctypes.c_float * RING).from_address(self._view + HEADER + k * RING * 4))[i] * 0.5 for k in (c, c + 1)))
        out = mono(2 + VOCAL)
        self.back = mono(0) - out                      # 들어온 소리 − 보컬
        return out, now + wait + self.late(rate), rate


def let_out(sec: float):
    """기본 장치에 무음을 잠깐 틂 (기다리지 않음): 곡이 멈추면 엔진도 같이 멈춰서, 늦춰 둔 마지막 몇 초가 안 나옴."""
    def run():
        try:
            import io
            import wave
            import winsound
            b = io.BytesIO()
            with wave.open(b, "wb") as f:
                f.setnchannels(2)
                f.setsampwidth(2)
                f.setframerate(48000)
                f.writeframes(bytes(int(48000 * min(10.0, sec)) * 4))
            winsound.PlaySound(b.getvalue(), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        except (ImportError, RuntimeError, OSError):
            pass
    threading.Thread(target=run, daemon=True).start()


# ---------------- 마이크 ----------------
def mics() -> list[str]:
    """고를 수 있는 마이크 이름 (WASAPI). 그새 꽂은 것도 (우리가 마이크를 열어 둔 동안은 빼고)."""
    try:
        audio_devices.refresh()
        import sounddevice as sd
        apis = sd.query_hostapis()
        return list(dict.fromkeys(d["name"] for d in sd.query_devices() if d["max_input_channels"] > 0 and "WASAPI" in apis[d["hostapi"]]["name"]))
    except Exception:  # noqa: BLE001 - 소리 장치를 못 읽음
        return []


def why_no_mic(e: Exception) -> str:
    """마이크를 못 연 까닭. Windows 가 준 번호(PortAudioError 의 세 번째)로 알기 쉽게."""
    host = e.args[2] if len(e.args) > 2 else None
    code = host[1] & 0xFFFFFFFF if isinstance(host, tuple) and len(host) > 1 and isinstance(host[1], int) else 0
    if code == 0x80070005:                               # E_ACCESSDENIED
        return "Windows 설정의 '개인 정보 및 보안 → 마이크'에서 앱의 마이크 사용을 켜 주세요"
    if code == 0x8889000A:                               # AUDCLNT_E_DEVICE_IN_USE
        return "다른 앱이 이 마이크를 혼자 쓰고 있어요"
    return str(e) or type(e).__name__


class Mic:
    """마이크 하나를 받아 둠. 콜백은 쌓기만 하고, take() 로 가져감."""

    def __init__(self, name: str):
        import sounddevice as sd
        apis = sd.query_hostapis()
        i, d = next(((i, d) for i, d in enumerate(sd.query_devices())
                     if d["name"] == name and d["max_input_channels"] > 0 and "WASAPI" in apis[d["hostapi"]]["name"]), (None, None))
        if d is None:
            raise OSError("마이크를 찾지 못했어요")
        self.rate, self._q = int(d["default_samplerate"]), deque(maxlen=400)
        q = self._q

        def cb(data, _frames, t, _status):
            late = t.currentTime - t.inputBufferAdcTime
            q.append((data.copy(), time.monotonic() - (late if 0 < late < 1 else 0.0) + len(data) / self.rate * (0 < late < 1)))
        audio_devices.hold(self)
        try:
            self._st = sd.InputStream(samplerate=self.rate, channels=d["max_input_channels"], dtype="float32", device=i, callback=cb)
            self._st.start()
        except BaseException:
            audio_devices.release(self)
            raise

    def take(self) -> tuple[np.ndarray, float, int] | None:
        """(새 소리 모노 — 가장 큰 채널, 그 끝의 때, 샘플레이트)."""
        got = []
        while self._q:
            got.append(self._q.popleft())
        if not got:
            return None
        x = np.concatenate([g[0] for g in got])
        return x[:, int(np.argmax(np.mean(x * x, axis=0)))], got[-1][1], self.rate

    def close(self):
        try:
            self._st.stop()
            self._st.close()
        finally:
            audio_devices.release(self)


# ---------------- 점수 ----------------
@dataclass
class Score:
    total: int                           # 0~100
    pitch: int                           # 음정 (-1 = 랩이라 안 봄)
    timing: int                          # 박자 (소절에 들어가는 때 · 소리 크기의 오르내림)
    sung: int                            # 따라 부른 만큼
    lag: float = 0.0                     # 마이크가 늦는 만큼 (초, 알아서 찾음)

    @property
    def tier(self) -> str:
        """보여 줄 그림 이름."""
        return NONE if self.sung < SILENT * 100 else next(n for at, n in TIERS if self.total >= at)


def _grid(frames, t0: float, n: int) -> np.ndarray:
    """자리마다의 (높이, 크기, …같이 나는 음). 없는 자리는 nan."""
    a = np.asarray(frames, float) if len(frames) else np.zeros((0, 3))
    out = np.full((a.shape[1] - 1, n), np.nan)
    i = np.round((a[:, 0] - t0) / STEP_S).astype(int)
    ok = (i >= 0) & (i < n)
    out[:, i[ok]] = a[ok, 1:].T
    return out


def _shift(x: np.ndarray, k: int) -> np.ndarray:
    """x[i + k]. 밖은 nan."""
    out = np.full(len(x), np.nan)
    if k >= 0:
        out[:len(x) - k] = x[k:]
    else:
        out[-k:] = x[:k]
    return out


def _credit(ref: np.ndarray, mine: np.ndarray) -> np.ndarray:
    """맞은 정도 0~1 (옥타브는 달라도 됨, 반음 안팎이면 거의 1, 3 반음이면 0). 어느 쪽이든 없으면 0."""
    return np.nan_to_num(np.clip((3.0 - _apart(mine, ref)) / 2.4, 0.0, 1.0))


def _sung_notes(m: np.ndarray) -> np.ndarray:
    """음을 끌며 부르는 자리 (어느 목소리든 0.15초 넘게 음 높이가 거의 그대로). 말 · 랩에는 거의 없음. m: 목소리마다 한 줄."""
    same = np.zeros(m.shape[1], bool)
    same[1:] = (np.abs(m[:, None, 1:] - m[None, :, :-1]) < 0.35).any((0, 1))
    out, i = np.zeros(len(same), bool), 0
    while i < len(same):
        j = i
        while j < len(same) and same[j]:
            j += 1
        if j - i >= 3:
            out[max(0, i - 1):j] = True
        i = max(j, i + 1)
    return out


def _melody(m: np.ndarray, voice: np.ndarray) -> np.ndarray:
    """자리마다 노래에 가까운 정도 0(랩 · 말) ~ 1(노래): 앞뒤 3초에서 음을 끄는 비율."""
    k = np.ones(int(6 / STEP_S) + 1)
    share = np.convolve(_sung_notes(m) & voice, k, "same") / np.maximum(1.0, np.convolve(voice, k, "same"))
    return np.clip((share - 0.06) / 0.14, 0.0, 1.0)


def _rhythm(rdb: np.ndarray, mdb: np.ndarray, voice: np.ndarray, floor: float, gate: float, lags) -> tuple[float, dict[int, float]]:
    """소리 크기의 오르내림이 얼마나 같이 가는지 (소절마다 가장 잘 맞는 lag 에서의 상관, 평균), lag 마다의 합."""
    a, b = np.maximum(np.nan_to_num(rdb, nan=-120.0), floor - 6), np.maximum(np.nan_to_num(mdb, nan=-120.0), gate)
    i, total, size = np.nonzero(np.convolve(voice, np.ones(5), "same") > 0)[0], 0.0, 0
    each = dict.fromkeys(lags, 0.0)
    parts = np.split(i, np.nonzero(np.diff(i) > 4)[0] + 1) if len(i) else []
    for part in (q for x in parts for q in np.array_split(x, max(1, round(len(x) / 60)))):      # 길면 3초씩
        if len(part) < 8:
            continue
        x, best = a[part] - a[part].mean(), 0.0
        for k in lags:
            if part[0] + k < 0 or part[-1] + k >= len(b):
                continue
            y = b[part + k] - b[part + k].mean()
            e = float(np.sqrt((x * x).sum() * (y * y).sum()))
            c = float((x * y).sum()) / e if e > 1e-6 else 0.0
            each[k] += c * len(part)
            best = max(best, c)
        total, size = total + best * len(part), size + len(part)
    return total / max(1, size), {k: v / max(1, size) for k, v in each.items()}


def _starts(on: np.ndarray, gap: int = 6) -> np.ndarray:
    """소절에 들어가는 자리: gap 칸 넘게 쉬었다가 나오는 곳."""
    i = np.nonzero(on)[0]
    return i[np.diff(i, prepend=-gap - 1) > gap] if len(i) else i


def _gate(mdb: np.ndarray, voice: np.ndarray) -> float:
    """마이크 소리가 이보다 커야 부른 것 (새어 들어온 반주를 거름). 원곡 보컬이 쉴 때의 크기로 정함."""
    ok = np.isfinite(mdb)
    far = mdb[ok & (np.convolve(voice, np.ones(41), "same") == 0)]          # 앞뒤로 1초 넘게 쉬는 곳: 끝 음을 끌어도 안 걸림, 낮은 쪽을 봐서 혼자 부른 애드리브도 안 걸림
    near = mdb[ok & (np.convolve(voice, np.ones(17), "same") == 0)]
    loud = float(np.percentile(mdb[ok & voice], 95)) if (ok & voice).any() else -45.0
    if len(far) >= 40:
        return max(-60.0, min(float(np.percentile(far, 20)) + 8, loud - 6))
    if len(near) >= 20:                                      # 쉴 틈이 적은 곡: 끌던 내 목소리가 섞이므로 더 낮은 쪽
        return max(-60.0, min(float(np.percentile(near, 10)) + 8, loud - 6))
    return max(-60.0, loud - 25)                             # 거의 안 쉬는 랩: 내 목소리 크기로


def _outside(on, t0: float, n: int) -> np.ndarray:
    """가사가 없는 자리 (애드리브 · 코러스). on = [(때, 가사 줄 안인지)…], None = 모름(다 셈)."""
    out = np.zeros(n, bool)
    if on:
        at, flag = np.array([x[0] for x in on]), np.array([x[1] is False for x in on])
        t = t0 + np.arange(n) * STEP_S
        i = np.searchsorted(at, t, "right") - 1
        out = (i >= 0) & flag[np.maximum(i, 0)] & (t - at[np.maximum(i, 0)] < 1.5)
    return out


def _spill(mdb: np.ndarray, bdb: np.ndarray) -> np.ndarray:
    """마이크에 새어 들어온 반주의 크기 어림 (자리마다): 반주보다 늘 이만큼 작다고 봄. 반주를 모르면 -120."""
    best = None
    for k in range(-2, LAG_MAX + 1):
        b = _shift(bdb, -k)
        d = (mdb - b)[np.isfinite(mdb) & (np.nan_to_num(b, nan=-120.0) > -60)]
        if len(d) >= 40:
            low, mid = np.percentile(d, (10, 40))
            if best is None or mid - low < best[0]:
                best = (mid - low, b + low)
    return np.full(len(mdb), -120.0) if best is None else np.nan_to_num(best[1], nan=-120.0)


def score(ref, mine, on=None, back=None, ends=False) -> Score | None:
    """원곡 보컬과 마이크의 (때, 높이, 크기) 들 → 점수. 가사가 있는 자리만 봄 (on: _outside). 원곡 보컬이 너무 적으면 None.
    back = 반주의 크기 (스피커로 들으면 마이크에 새어 들어오므로 그만큼은 안 부른 것으로 봄).
    노래하는 자리는 음정과 박자, 랩처럼 음을 안 끄는 자리는 박자만. 실제 노래방처럼 후하게.
    원곡에 여러 목소리가 겹친 자리는 그 가운데 하나와 맞으면 맞은 것 (voices).
    ends = 처음 부른 소절부터 마지막으로 부른 소절까지만 ('바로 결과': 늦게 부르기 시작했거나 그만 부르고 나서 누른 몫은 안 깎음)."""
    if len(ref) < MIN_S / STEP_S:
        return None
    t0 = ref[0][0]
    n = int((ref[-1][0] - t0) / STEP_S) + 1
    r, rdb, *others = _grid(ref, t0, n)
    top = float(np.percentile(rdb[np.isfinite(rdb)], 95))
    if top < -45:                                            # 보컬이 없는 곡 (나누고 남은 찌꺼기뿐)
        return None
    floor = max(-60.0, top - 26)
    voice = np.nan_to_num(rdb, nan=-120.0) >= floor
    m, mdb = _grid(mine, t0, n)
    gate = _gate(mdb, voice)
    sounding = voice                                         # 애드리브까지
    voice = voice & ~_outside(on, t0, n)
    if voice.sum() * STEP_S < MIN_S:
        return None
    r, *others = (np.where(voice, q, np.nan) for q in (r, *others))
    sing = _melody(np.array([r, *others]), voice)
    mine_on = np.nan_to_num(mdb, nan=-120.0) >= gate
    if back:
        mine_on &= mdb >= _spill(mdb, _grid(back, t0, n)[1]) + 7
    mdb = np.where(mine_on, mdb, np.minimum(np.nan_to_num(mdb, nan=-120.0), gate))
    m = np.where(mine_on, m, np.nan)
    shifts = {k: _shift(m, k) for k in range(-7, LAG_MAX + 6)}
    hit = {k: np.max([_credit(q, x) for q in (r, *others)], axis=0) for k, x in shifts.items()}
    _b, beat = _rhythm(rdb, mdb, voice, floor, gate, range(-2, LAG_MAX + 1))
    much = float((sing * np.isfinite(r)).sum())
    lag = max(beat, key=lambda k: (float((hit[k] * sing).sum()) / voice.sum() + beat[k] * (1 - 0.7 * much / voice.sum()), -abs(k - 2)))
    loud = _shift(mine_on.astype(float), lag) > 0
    sang = voice & (np.convolve(loud, np.ones(9), "same") > 0)
    cover = float(sang.sum() / voice.sum())
    if cover < SILENT:
        return Score(0, 0, 0, round(cover * 100))
    right, tried, go = np.zeros(n), np.zeros(n, bool), _starts(voice)
    for a, b in zip(go, [*go[1:], n]):                       # 소절마다 조금 빠르거나 늦은 것은 봐줌 (0.2초까지)
        best = max(range(-4, 5), key=lambda k: (float(hit[lag + k][a:b].sum()), -abs(k)))
        right[a:b] = np.max([hit[lag + best + k][a:b] for k in (0, -1, 1)], axis=0)
        tried[a:b] = np.any([np.isfinite(shifts[lag + best + k][a:b]) for k in (0, -1, 1)], axis=0)
    if ends:
        tune, did = sing * np.isfinite(r), []
        for a, b in zip(go, [*go[1:], n]):
            size, notes = float(voice[a:b].sum()), float(tune[a:b].sum())
            on_key = float((tune * right)[a:b].sum()) / notes >= 0.55 if notes > 0.3 * size else True      # 랩은 소리를 냈는지만
            did.append(on_key and float(sang[a:b].sum()) >= 0.5 * size)
        if any(did) and not (did[0] and did[-1]):
            i, j = did.index(True), len(did) - 1 - did[::-1].index(True)
            a = t0 + (go[i] - 6) * STEP_S
            b = t0 + (go[j] + np.nonzero(voice[go[j]:go[j + 1] if j + 1 < len(go) else n])[0][-1] + 2) * STEP_S
            part = score([f for f in ref if a <= f[0] < b], [f for f in mine if a <= f[0] < b + 1.1], on, back and [f for f in back if a <= f[0] < b])
            if part is not None or cover < 0.5:              # 부른 것이 너무 짧으면 None
                return part
    w = sing * (sang & np.isfinite(r))
    heard = float((w * tried).sum())
    luck = CHANCE + LUCK * float((w * tried * np.isfinite(others).sum(0)).sum()) / max(1e-9, heard) if others else CHANCE
    p = float(np.clip(((w * right).sum() / heard - luck) / (FULL - luck), 0, 1)) * min(1.0, heard / max(1e-9, w.sum()) / 0.5) if heard > 0 else 0.0
    same, _e = _rhythm(rdb, mdb, voice, floor, gate, range(lag - 5, lag + 6))
    share = float(sing[sang].mean())                         # 노래하는 자리의 몫
    quiet = mdb[np.convolve(sounding, np.ones(17), "same") == 0]
    flat = len(quiet) >= 20 and np.percentile(mdb[voice], 80) - np.median(quiet) < 5 or np.percentile(mdb, 95) - np.percentile(mdb, 20) < 6
    if flat and same < 0.35 and p < 0.1:
        return Score(0, 0, 0, 0)                             # 원곡이 부르든 쉬든 크기가 같고 하나도 안 맞음 = 새어 들어온 반주 · 잡음뿐
    my = _starts(loud)
    late = [min((abs(int(k) - int(j)) for j in my), default=99) * STEP_S for k in go]
    enter = float(np.mean([max(np.clip((0.7 - x) / 0.45, 0, 1), 0.6 if loud[k] else 0.0) for k, x in zip(go, late)])) if len(go) else 1.0
    t = 0.4 * enter + 0.6 * float(np.clip((same - 0.15) / 0.35, 0, 1))
    q = (share * (0.7 * p + 0.3 * t) + (1 - share) * t)
    total = (1 - (1 - q) ** 1.3) * min(1.0, cover / 0.7)     # 드문드문 부른 만큼은 깎음
    return Score(round(100 * total), round(100 * p) if share >= 0.1 else -1, round(100 * t), round(100 * cover), lag * STEP_S)


def _pace(lines) -> list[tuple[float, float, float]]:
    """줄마다 (음절 수 어림, 다음 줄까지 틈, 이 곡의 음절 하나 길이 — 쉬는 틈까지 든 어림)."""
    size = [sum(1.0 if ord(c) > 0x2E7F else 0.4 for c in x.text if c.isalnum()) for x in lines]
    gaps = [b.t - a.t for a, b in zip(lines, lines[1:])] + [1e9]
    pace = sorted(g / s for g, s in zip(gaps, size) if s >= 3 and 0 < g < 15)
    each = pace[len(pace) // 2] if pace else 0.35
    return [(s, g, each) for s, g in zip(size, gaps)]


def line_spans(lines) -> list[tuple[float, float]]:
    """가사 줄마다 부르는 동안 (초). 줄 뒤에 남는 긴 틈과 통째로 괄호인 줄(코러스)은 뺌."""
    out = []
    for x, (s, g, each) in zip(lines, _pace(lines)):
        text = x.text.strip()
        if s and not (text[0] in "(（[" and text[-1] in ")）]"):
            out.append((x.t - 0.3, x.t + min(g, max(2.5, 1.0 + 1.4 * each * s))))
    return out


def fill_plan(lines) -> dict[float, tuple[float, float, float]]:
    """줄이 시작하는 때 → (음절 수, 다음 줄의 때, 음절 하나 길이의 첫 어림). 글자 색을 채울 때 씀 (Fill)."""
    return {x.t: (s, x.t + g, each) for x, (s, g, each) in zip(lines, _pace(lines)) if x.text.strip()}


class Voice:
    """원곡 보컬이 언제 소리 나는지. 귀에 들리기 0.5초쯤 전에 미리 알 수 있음."""

    HOP_S, NEAR_S = 0.02, 0.09                         # NEAR_S: 자음 · 숨처럼 아주 짧은 틈은 이어진 것으로 봄

    def __init__(self):
        self._t: list[float] = []
        self._db: list[float] = []
        self._floor = -58.0

    def push(self, x: np.ndarray, end: float, rate: int):
        hop = max(1, int(rate * self.HOP_S))
        n = len(x) // hop
        if not n:
            return
        if self._t and end < self._t[-1] - 0.5:          # 다른 스트림
            self._t, self._db = [], []
        part = np.asarray(x[len(x) - n * hop:], np.float64).reshape(n, hop)
        last = self._t[-1] if self._t else -1e9
        self._t += [max(last, end - (n - k - 0.5) * hop / rate) for k in range(n)]
        self._db += (10 * np.log10(np.mean(part * part, axis=1) + 1e-12)).tolist()
        if len(self._t) > 4000:
            del self._t[:1000], self._db[:1000]
        self._floor = max(-58.0, float(np.percentile(self._db, 95)) - 26)

    def on(self, a: float, b: float | None = None) -> bool | None:
        """a (~ b) 에 보컬이 들리는지. 모르면 None."""
        i, j = bisect.bisect_left(self._t, a - self.NEAR_S), bisect.bisect_right(self._t, (a if b is None else b) + self.NEAR_S)
        return any(d > self._floor for d in self._db[i:j]) if i < j else None


class Fill:
    """지금 줄의 글자를 얼마나 채울지 0~1. 원곡 보컬이 소리 나는 동안만 참.
    음절 하나가 얼마나 긴지는 앞 줄들에서 실제로 소리 난 시간으로 배움 (배우기 전에는 줄 사이 틈으로 어림)."""

    def __init__(self, voice: Voice):
        self.voice, self._line, self._at, self.u = voice, None, 0.0, 0.0
        self._sung, self._size, self._full = 0.0, 0.0, False      # 이 줄에서 소리 난 시간 · 음절 수 · 처음부터 봤는지
        self._learned: deque = deque(maxlen=8)

    def forget(self):
        """새 곡."""
        self._line = None
        self._learned.clear()

    def at(self, t: float, plan: tuple[float, float, float], c: float, now: float) -> float:
        """t = 줄이 시작하는 때, plan = fill_plan 의 것, c = 지금 가사 시각, now = time.monotonic()."""
        size, after, each = plan
        size, dt = max(1.0, size), c - self._at
        if self._learned:
            each = float(np.median(self._learned))
        else:
            each = min(0.45, each * 0.85)
        if t != self._line or dt < -0.05 or dt > 1.0:      # 새 줄 · 되감기 · 건너뜀
            if t != self._line and self._full and 0 <= dt <= 1.0 and self._size >= 3 and self._sung > 0.3:
                self._learned.append(min(1.2, max(0.08, self._sung / self._size)))
            late = c - t
            self._line, self._at, self._size, self._sung, self._full = t, c, size, 0.0, late < 0.3
            self.u = 0.0 if late < 0.3 else min(1.0, late / (each * size))
            return self.u
        if dt <= 0:
            return self.u
        self._at = c
        on = self.voice.on(now)
        if on is not False:                              # 모르면 고르게
            self._sung += dt if on else 0.0
            step = dt / (each * size)
            if after - c < 0.8:                          # 다음 줄이 코앞: 그때까지는 다 차게
                step = max(step, dt * (1 - self.u) / max(0.05, after - c))
            self.u += step if self.u < 0.9 else min(step, (1 - self.u) * dt * 3)
        elif self.u > 0.7 and self.voice.on(now, now + 0.4) is False:      # 다 불렀음
            self.u += dt * 4
        self.u = 1.0 if self.u > 0.985 else self.u
        return self.u


# ---------------- 부르는 동안 ----------------
class Session:
    """노래방을 켠 동안 원곡 보컬과 마이크를 스레드 하나에서 들음. 마이크를 열고 닫는 것은 start · stop 을 부른 스레드에서."""

    QUIET_S = 3.0                                      # 마이크에서 이만큼 아무것도 안 오면 빠진 것
    MUTE_S = 8.0                                       # 연 뒤로 이만큼 0 만 오면 음소거된 것

    def __init__(self, tap=VocalTap, open_mic=Mic):
        self.ref, self.mine, self.back = PitchStream(voices), PitchStream(), PitchStream(level)
        self.device = ""                               # 듣는 장치 (화면이 넣음)
        self.key = 0                                   # 옮긴 음정 (반음)
        self._keys: deque = deque([(0.0, 0)], maxlen=200)      # (들리기 시작한 때, 음정)
        self.since = 0.0                               # 이번 곡이 들리기 시작한 때
        self.on: deque = deque(maxlen=int(KEEP_S * 10))      # (때, 가사 줄 안인지 — None 은 모름), 화면이 0.1초마다 넣음
        self.live: Score | None = None                 # 지금까지의 점수 (1초마다)
        self.error = ""
        self.level = -120.0                            # 마이크 크기 (dB)
        self.mic_name = ""
        self.lost = False                              # 마이크가 빠졌음 (reopen 으로 다시 엶)
        self.muted = False                             # 마이크에서 0 만 옴
        self._new_tap, self._open_mic = tap, open_mic
        self._mic, self._stop = None, None
        self._from: list = [None]                      # 듣는 스레드가 읽을 마이크

    @property
    def running(self) -> bool:
        return self._stop is not None

    def start(self, mic_name: str) -> bool:
        self.stop()
        self.error, self.live, self.since = "", None, time.monotonic()
        self.ref, self.mine, self.back = PitchStream(voices), PitchStream(), PitchStream(level)       # 앞의 스레드가 끝나는 중일 수 있으므로 새것으로
        try:
            self._mic = self._open_mic(mic_name)
        except Exception as e:  # noqa: BLE001 - 빠짐 · 권한 없음 · 다른 앱이 독점
            self.error = why_no_mic(e)
            return False
        self.mic_name, self._stop, self._from = mic_name, threading.Event(), [self._mic]
        threading.Thread(target=self._run, args=(self._stop, self._from, self._new_tap(), self.ref, self.mine, self.back), daemon=True).start()
        return True

    def stop(self):
        if self._stop is not None:
            self._stop.set()
        self._stop, self.level, self.mic_name = None, -120.0, ""
        self.lost = self.muted = False
        self._shut()

    def reopen(self) -> bool:
        """빠진 마이크를 다시 엶. 모아 둔 소리와 점수는 그대로 이어짐. 아직 없으면 False (또 부르면 됨)."""
        if self._stop is None:
            return False
        self._shut()
        try:
            audio_devices.refresh(force=True)
            self._mic = self._from[0] = self._open_mic(self.mic_name)
        except Exception:  # noqa: BLE001 - 아직 안 꽂음
            return False
        return True

    def _shut(self):
        mic, self._mic, self._from[0] = self._mic, None, None
        if mic is not None:
            try:
                mic.close()
            except Exception:  # noqa: BLE001 - 이미 빠진 장치
                pass

    def _run(self, stop: threading.Event, box: list, tap, ref: PitchStream, mine: PitchStream, back: PitchStream):
        heard = scored = begun = time.monotonic()
        voiced = False                                   # 0 이 아닌 소리가 온 적이 있음
        try:
            while not stop.wait(STEP_S):
                now, mic = time.monotonic(), box[0]
                got = mic.take() if mic is not None else None
                if got is not None:
                    heard, voiced = now, voiced or bool(np.any(got[0]))
                    mine.push(*got)
                if stop.is_set():
                    break
                self.level = mine.frames[-1][2] if mine.frames else -120.0
                self.lost = now - heard > self.QUIET_S
                self.error = "마이크에서 소리가 안 와요. 다시 꽂으면 이어서 들어요" if self.lost else ""
                self.muted = not voiced and not self.lost and now - begun > self.MUTE_S
                tap.key = self.key
                got = tap.read(self.device)
                if got is not None:
                    ref.push(*got)
                    if getattr(tap, "back", None) is not None:
                        back.push(tap.back, *got[1:])
                if now - scored >= 1.0:
                    self.live, scored = self.result(self.since, now), now
        except Exception as e:  # noqa: BLE001 - 점수만 안 나오고 노래는 그대로
            if not stop.is_set():
                self.error = str(e) or type(e).__name__
        finally:
            tap.close()

    def set_key(self, key: int):
        if key != self.key:
            self.key = key
            self._keys.append((time.monotonic() + 0.15, key))      # 엔진이 설정을 읽고 바꿀 때까지

    def heard(self, frames) -> list[tuple[float, ...]]:
        """원곡 보컬을 그때 들린 음정으로 (키를 옮겨 부르면 그 음이 맞는 음)."""
        out, keys, i = [], list(self._keys), 0
        for t, m, d, *more in frames:
            while i + 1 < len(keys) and keys[i + 1][0] <= t:
                i += 1
            out.append((t, m + keys[i][1], d, *(q + keys[i][1] for q in more)))
        return out

    def result(self, a: float, b: float, ends: bool = False) -> Score | None:
        """a ~ b 사이에 들린 것의 점수. ends = 그 안에서 부른 데만 (score)."""
        return score(self.heard(f for f in list(self.ref.frames) if a <= f[0] < b), [f for f in list(self.mine.frames) if a <= f[0] < b + 1.1],
                     list(self.on), [f for f in list(self.back.frames) if a <= f[0] < b], ends)


class Rounds:
    """곡의 처음 · 끝 가르기. 소리는 재생 정보보다 delay 만큼 늦게 들리므로 자르는 때도 그만큼 뒤."""

    AGAIN_S = 5.0                                      # 이보다 앞으로 돌아가면 처음부터 다시 부르는 것
    GONE_S = 3.0                                       # 재생 정보가 이만큼 비어 있으면 끝난 것 (앱 · 브라우저가 잠깐 비울 때가 있음)

    def __init__(self):
        self.id, self.title = "", ""
        self._pos = self._last = self.played = 0.0
        self.duration, self.start, self._done = 0.0, 0.0, False
        self._gone: float | None = None                    # 재생 정보가 비기 시작한 때
        self._cuts: list[tuple[float, float, float, str, bool]] = []      # (볼 때, 처음, 끝, 제목, 끝까지 불렀는지)

    def finish(self, now: float, delay: float):
        """끝나기 직전에 우리가 멈춤 = 끝까지 부름."""
        if not self._done:
            self._cut(now, delay)
            self._done = True

    def stop(self, now: float) -> tuple[float, float]:
        """부르다 말고 결과를 봄: (처음, 끝). 이 곡은 여기서 끝난 셈."""
        a, self.start, self.played, self._done = self.start, now, 0.0, True
        return a, now

    def resume(self):
        """멈춰 둔 곡을 이어서 · 다시 부름: 거기서부터 다시 셈."""
        self._done = False

    def whole(self) -> bool:
        d = self.duration
        return self.played >= 0.6 * d and self._pos >= 0.85 * d if d > 0 else self.played >= 60

    def _cut(self, now: float, delay: float):
        at = now + delay
        if self.id and not self._done and self.played > 0:      # 결과를 본 뒤로 안 부른 곡은 뺌
            self._cuts.append((at + 1.2, self.start, at, self.title, self.whole()))      # 1.2 = 마이크가 늦는 몫
        self.start, self.played = at, 0.0

    def push(self, s, delay: float, now: float):
        """s = now_playing.State (또는 None). 0.1초마다."""
        dt, self._last = min(1.0, now - self._last), now
        if s is None:
            self._gone = now if self._gone is None else self._gone
            if self.id and now - self._gone >= self.GONE_S:
                self._cut(self._gone, delay)
                self.id = ""
            return
        self._gone = None
        pos = s.position(now)
        if s.id != self.id:
            self._cut(now, delay)
            self.id, self.title, self.duration, self._done = s.id, s.title, s.duration, False
        elif pos < self.AGAIN_S and pos < self._pos - self.AGAIN_S:
            self._cut(now, delay)
            self._done = False
        elif not s.playing and s.duration > 0 and pos >= s.duration - 1.5 and not self._done:      # 끝에서 멈춤
            self._cut(now, delay)
            self._done = True
        elif s.playing:
            self.played += dt
        self.duration, self._pos = s.duration or self.duration, pos

    def jumped(self, sec: float):
        """간주를 건너뜀: 그만큼은 들은 셈 (끝까지 불렀는지 볼 때)."""
        self.played += max(0.0, sec)

    def due(self, now: float) -> tuple[float, float, str, bool] | None:
        """점수를 낼 때가 된 곡 (처음, 끝, 제목, 끝까지 불렀는지)."""
        return self._cuts.pop(0)[1:] if self._cuts and now >= self._cuts[0][0] else None
