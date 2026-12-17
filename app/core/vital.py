"""
Vital DSP (엔진 명령 'VitalDSP:') — 설정 줄 만들기 · 크기 응답 · 음량 맞춤.

처리는 엔진(engine/core/Vital.cpp). 여기 있는 식은 거기 선형 부분과 같음 (자동 프리앰프와 음량 맞춤에 씀) — 바꿀 때 같이.
저음 컴프레서 · 배음은 소리 크기에 따라 달라져서 응답에는 안 들어감 (음량 맞춤 · 자동 프리앰프만 컴프레서를 어림해 넣음).
"""
from __future__ import annotations

import numpy as np

# 이름 → (설정 줄 이름, 최소, 최대, 처음 값)
PARAMS = {
    "process": ("Process", 0, 100, 50),
    "bass": ("Bass", -100, 100, 0),            # - = Soft, + = Tight
    "bass_comp": ("BassComp", 0, 100, 0),
    "mid_hi": ("MidHi", 1000, 22000, 2000),
    "mid_hi_on": ("MidHiOn", 0, 1, 1),           # 0 = 중고역 올림 · 중역 깎기를 끔 → 강도는 저음 세기로만
    "lc_freq": ("LCFreq", 2000, 20000, 8000),
    "lc_gain": ("LCGain", 0, 100, 0),
    "expander": ("Expander", 0, 100, 0),
    "harmonics": ("Harmonics", 0, 100, 0),
}
DEFAULTS = {k: v[3] for k, v in PARAMS.items()}


def clean(p: dict) -> dict:
    """빠지거나 이상한 값은 처음 값으로, 범위 안으로."""
    out = {}
    for k, (_n, lo, hi, d) in PARAMS.items():
        try:
            v = float(p.get(k, d))
        except (TypeError, ValueError):
            v = float(d)
        out[k] = min(hi, max(lo, v)) if np.isfinite(v) else float(d)
    return out


def _two(high: bool, f0, q, z, fs):
    """2차 하이패스 / 밴드패스 (RBJ, 최대 0 dB)."""
    w = 2 * np.pi * min(f0, 0.45 * fs) / fs
    c, a = np.cos(w), np.sin(w) / (2 * q)
    b = ((1 + c) / 2, -(1 + c), (1 + c) / 2) if high else (a, 0.0, -a)
    return (b[0] + b[1] * z + b[2] * z * z) / ((1 + a) - 2 * c * z + (1 - a) * z * z)


def _one(high: bool, f0, z, fs):
    t = np.tan(np.pi * min(f0, 0.45 * fs) / fs)
    return ((1 - z) if high else t * (1 + z)) / ((1 + t) + (t - 1) * z)


BASS_DB = -25.0        # 보통 음악(-20 LUFS 로 나갈 때)의 50 Hz 근처 크기 — 컴프레서가 더한 저음을 얼마나 누르는지 어림할 때


def _squeeze(boost: float, comp: float, level: float) -> float:
    """저음이 level dB 로 들어올 때 컴프레서가 더한 저음에 거는 배수 (식은 Vital.cpp 와 같음)."""
    over = level + 20 * np.log10(boost + 1e-9) - (-12 - 28 * comp)
    if over <= -5:
        return 1.0
    return 10 ** (-comp * ((over + 5) ** 2 / 20 if over < 5 else over) / 20)


def response(p: dict, f, fs: int = 48000, level: float | None = None) -> np.ndarray:
    """같은 쪽 응답 (복소, 음량 맞춤 · 좌우 넓히기 빼고). level: 이 크기(dB)의 저음에서 컴프레서가 누르는 만큼 넣음."""
    p = clean(p)
    P, bass = p["process"] / 100, p["bass"] / 100
    T = P if p["mid_hi_on"] else 0.0
    top = max(p["mid_hi"] / 8000, 1.0)
    fm = 1100 * (min(p["mid_hi"], 8000) / 1000) ** 0.8 * top ** 1.739
    if fm > 16000:                                   # 디지털 필터가 눌리는 만큼 (16 kHz 에서 맞춤)
        fm = fs / np.pi * np.arctan(np.tan(np.pi * 16000 / fs) * fm / 16000)

    def base(z):
        return (1 - 0.294 * T * _two(True, 36.7, 0.804, z, fs) - 0.271 * T * _one(True, 2300, z, fs)
                + 1.123 * T * _two(True, fm, 0.291 * top ** 1.417, z, fs))
    z = np.exp(-2j * np.pi * np.asarray(f, float) / fs)
    h = base(z) + 1.5 * p["lc_gain"] / 100 * _two(True, p["lc_freq"], 1.0, z, fs)
    if P and bass:
        tight = bass > 0
        f0, q, lp, top = (51.6, 0.85, 486, 14.6) if tight else (52.9, 0.69, 87.7, 21.4)
        mag = abs(base(np.exp(-2j * np.pi * f0 / fs)))
        g = P * abs(bass)
        gain = mag * (10 ** (g * top / 20) - 1)
        if level is not None:
            gain *= _squeeze(gain, p["bass_comp"] / 100, level)
        band, low = _two(False, f0, q, z, fs), _one(False, lp, z, fs)
        if tight:
            mid = 5.07 * min(1.0, g / 0.2)
            h = h + band * (mid - 2 * mag) - band * low * (mid + gain)
        else:
            h = h + gain * band * (low + 0.356)
    return h


def response_db(p: dict, f, fs: int = 48000, level: float | None = None) -> np.ndarray:
    return 20 * np.log10(np.abs(response(p, f, fs, level)) + 1e-12)


def trim_db(p: dict) -> float:
    """켠 소리가 끈 소리와 같은 크기로 들리게 더할 dB (음악 평균 스펙트럼 · K-가중)."""
    from .mobile import _LM_F, _k_weight_db, _music_db
    w = 10 ** ((_k_weight_db(_LM_F) + _music_db(_LM_F)) / 10)
    return round(float(-10 * np.log10(np.sum(w * np.abs(response(p, _LM_F, level=BASS_DB)) ** 2) / np.sum(w))), 2)


def headroom_db(p: dict) -> float:
    """Stereo Expander 로 한쪽에만 있는 소리가 커지는 만큼 (자동 프리앰프용)."""
    return float(20 * np.log10(1 + 0.5 * clean(p)["expander"] / 100))


def line(p: dict) -> str:
    c = clean(p)
    return "VitalDSP: " + " ".join(f"{PARAMS[k][0]} {c[k]:g}" for k in PARAMS if k != "mid_hi_on" or not c[k]) + f" Gain {trim_db(c):.2f}"
