"""시험용 간단한 방: 직사각형 방의 영상 음원(2차까지, 초기 반사) + 저역 방 모드 합 + 스피커 저역 롤오프."""
from __future__ import annotations

import itertools

import numpy as np
from scipy.signal import butter, sosfilt

C = 343.0


def _place(buf: np.ndarray, t: float, amp: float, fs: int):
    """분수 지연 임펄스 (창 sinc 16탭)."""
    i0 = int(np.floor(t * fs))
    frac = t * fs - i0
    k = np.arange(-8, 8)
    w = np.sinc(k - frac) * np.hanning(18)[1:-1]
    idx = i0 + k
    ok = (idx >= 0) & (idx < len(buf))
    buf[idx[ok]] += amp * w[ok]


def room_ir(src, mic, fs: int = 48000, dims=(5.2, 4.1, 2.7), t60: float = 0.5, length_s: float = 1.0,
            speaker_fc: float = 38.0, refl: float = 0.7, modal_gain: float = 1.0, seed: int = 0) -> np.ndarray:
    n = int(length_s * fs)
    ir = np.zeros(n)
    src, mic = np.asarray(src, float), np.asarray(mic, float)
    L = np.asarray(dims, float)
    # 영상 음원 (직접음 + 반사 2차까지)
    for q in itertools.product((-1, 0, 1), repeat=3):
        for par in itertools.product((0, 1), repeat=3):
            img = np.array([2 * q[a] * L[a] + (1 - 2 * par[a]) * src[a] for a in range(3)])
            order = sum(abs(2 * q[a] - par[a]) for a in range(3))     # 축마다 벽에 부딪친 횟수
            if order > 2:
                continue
            d = float(np.linalg.norm(img - mic))
            _place(ir, d / C, (refl ** order) / max(d, 0.3), fs)
    # 늦은 잔향 (확산, 30 ms 부터)
    rng = np.random.default_rng(seed)
    t = np.arange(n) / fs
    d0 = float(np.linalg.norm(src - mic)) / C
    late = rng.standard_normal(n) * np.exp(-6.91 * t / t60) * (t > d0 + 0.03) * 0.02
    ir += late
    # 저역 방 모드 (주파수 영역 합) — 위치마다 달라지는 저역
    nfft = 1 << int(np.ceil(np.log2(2 * n)))
    f = np.fft.rfftfreq(nfft, 1 / fs)
    w = 2 * np.pi * f
    delta = 6.91 / t60
    Hm = np.zeros(len(f), dtype=complex)
    for nx in range(0, 8):
        for ny in range(0, 8):
            for nz in range(0, 4):
                if nx == ny == nz == 0:
                    continue
                fn = C / 2 * np.sqrt((nx / L[0]) ** 2 + (ny / L[1]) ** 2 + (nz / L[2]) ** 2)
                if fn > 300:
                    continue
                psi = lambda p: (np.cos(nx * np.pi * p[0] / L[0]) * np.cos(ny * np.pi * p[1] / L[1])  # noqa: E731
                                 * np.cos(nz * np.pi * p[2] / L[2]))
                wn = 2 * np.pi * fn
                Hm += psi(src) * psi(mic) * w / (wn ** 2 - w ** 2 + 2j * delta * w)
    Hm *= np.exp(-1j * w * d0)                                  # 직접음보다 먼저 오지 않게
    lp = 1 / (1 + (f / 220.0) ** 8)
    D = np.fft.rfft(ir, nfft)
    band = (f > 40) & (f < 150)
    scale = modal_gain * 1.5 * np.mean(np.abs(D[band])) / (np.mean(np.abs(Hm[band])) + 1e-12)
    ir = np.fft.irfft(D + Hm * lp * scale, nfft)[:n]
    # 스피커: 저역 롤오프 (2차) + 고역 약간 내려감
    sos = butter(2, speaker_fc, "highpass", fs=fs, output="sos")
    ir = sosfilt(sos, ir)
    sos2 = butter(1, 16000, "lowpass", fs=fs, output="sos")
    return sosfilt(sos2, ir)


ROOM = (5.2, 4.1, 2.7)
SPEAKERS = [(1.5, 0.7, 1.1), (3.5, 0.75, 1.1)]
LISTEN = (2.55, 3.0, 1.15)
OFFSETS = [(0, 0, 0), (0.3, 0, 0), (-0.3, 0, 0), (0, 0.25, 0), (0, -0.25, 0.05)]


def measurement(fs: int = 48000, positions=OFFSETS, latency: int = 960):
    """RoomMeasurement 처럼: [위치][스피커] IR (앞에 장치 지연 latency 샘플)."""
    from app.core.roommeas import RoomMeasurement
    m = RoomMeasurement(fs, ["L", "R"])
    for i, off in enumerate(positions):
        mic = tuple(np.add(LISTEN, off))
        row = []
        for k, sp in enumerate(SPEAKERS):
            ir = room_ir(sp, mic, fs, ROOM, seed=10 * i + k)
            row.append(np.concatenate([np.zeros(latency), ir]))
        m.irs.append(row)
    return m
