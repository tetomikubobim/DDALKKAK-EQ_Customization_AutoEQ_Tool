"""
Vital DSP (엔진 명령 'VitalDSP:') — 설정 줄 만들기 · 크기 응답 · 음량 맞춤.

처리는 엔진(engine/core/Vital.cpp). 여기 있는 식 · 상수는 거기 선형 부분과 같음 (자동 프리앰프와 음량 맞춤에 씀) — 바꿀 때 같이.
Bass Comp · 배음은 소리 크기에 따라 달라져서 응답에는 안 들어감 (음량 맞춤 · 자동 프리앰프만 컴프레서를 어림해 넣음).
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

# 노브 이름 · 차례는 원본 기기를 따름 (block_editors.VitalEditor.KNOBS)
# 이름 → (설정 줄 이름, 최소, 최대, 처음 값)
PARAMS = {
    "process": ("Process", 0, 100, 50),
    "bass": ("Bass", -100, 100, -30),          # - = Soft, + = Tight. 원본처럼 0 은 57 Hz 가 파인 소리, 원래 저음에 가까운 자리가 Soft 30
    "bass_on": ("BassOn", 0, 1, 1),              # 0 = 저음은 원음 그대로
    "bass_comp": ("BassComp", 0, 100, 0),
    "mid_hi": ("MidHi", 1000, 22000, 2000),
    "mid_hi_on": ("MidHiOn", 0, 1, 1),           # 0 = 중고역 올림 · 중역 깎기를 끔 → Process 는 Bass 세기로만
    "lc_freq": ("LCFreq", 2000, 20000, 8000),
    "lc_gain": ("LCGain", 0, 100, 0),
    "expander": ("Expander", 0, 100, 0),
    "drive": ("Harmonics", 0, 100, 0),         # 줄에는 배음 세기(harmonics)와 컴프레서를 미는 양(push_db)으로 나눠 씀
}
# 항목마다 켜고 끔: 스위치 → (이름, 끄면 0 이 되는 값). Process 는 Bass · Mid-Hi 의 세기라 스위치가 없음
SWITCHES = {
    "harmonics_on": ("Drive", ("drive",)),    # 예전 이름은 '배음' (저장된 모드가 이 이름을 씀)
    "bass_on": ("Bass", ("bass", "bass_comp")),
    "mid_hi_on": ("Mid-Hi Tune", ()),
    "lc_on": ("LC-EQ", ("lc_gain",)),
    "expander_on": ("Stereo Expander", ("expander",)),
}
BASS_FLAT = -30             # Bass 노브에 점으로 표시: 저음이 원래대로인 자리
REV = 2                     # 노브 눈금의 판. 2 = 실물 녹음에 맞춘 식 (없으면 그 전 — Bass 0 이 원래 저음이던 때)
DEFAULTS = {**{k: v[3] for k, v in PARAMS.items()}, **{k: 1 for k in SWITCHES}, "rev": REV}

# Drive 노브 → 배음 세기: 약한 쪽을 촘촘하게 (원본 기기의 배음은 아주 작아서 그대로 두면 노브 1 이 이미 더 셈).
# 실물(Mk3-T)의 1 kHz · -7.8 dBFS 배음: 보통 -70.7 dB, Drive 를 높이면 -63.1 dB → 세기 0.5 % · 1.2 % = 노브 15 · 20
TAPER = 2.75
DRIVE_REAL = 20             # 노브에 점으로 표시: 원본의 Drive 를 높였을 때
PUSH_DB = 12.0              # Drive 100 에서 Bass Comp 를 미는 양


def harmonics(drive: float) -> float:
    return 100 * (drive / 100) ** TAPER


def push_db(drive: float) -> float:
    return PUSH_DB * drive / 100


def _drive(p: dict) -> dict:
    """예전 '배음' 값(harmonics) → 같은 소리의 Drive."""
    if "harmonics" not in p:
        return p
    out = {k: v for k, v in p.items() if k != "harmonics"}
    if "drive" not in out:
        try:
            out["drive"] = float(round(100 * (min(100.0, max(0.0, float(p["harmonics"]))) / 100) ** (1 / TAPER)))
        except (TypeError, ValueError):
            pass
    return out


# 예전 눈금의 Bass → 저음이 가장 비슷한 지금 눈금 (Process 50 에서 맞춤)
OLD_BASS = ((-100, -100), (-50, -80), (0, BASS_FLAT), (12, -22), (13, 42), (40, 44), (60, 75), (80, 100), (100, 100))


def upgrade(p: dict) -> dict:
    """저장된 예전 값 → 지금 눈금 (파일을 읽을 때 한 번)."""
    out = _drive(p)
    if "rev" in out:
        return out
    out = {**out, "rev": REV}
    if "bass" in out:
        try:
            out["bass"] = float(round(np.interp(float(out["bass"]), *zip(*OLD_BASS))))
        except (TypeError, ValueError):
            del out["bass"]
    return out


def clean(p: dict) -> dict:
    """빠지거나 이상한 값은 처음 값으로, 범위 안으로."""
    p, out = _drive(p), {}
    for k, (_n, lo, hi, d) in PARAMS.items():
        try:
            v = float(p.get(k, d))
        except (TypeError, ValueError):
            v = float(d)
        out[k] = min(hi, max(lo, v)) if np.isfinite(v) else float(d)
    return out


def live(p: dict) -> dict:
    """실제로 걸리는 값: 끈 항목은 0."""
    out = clean(p)
    for k, (_name, zero) in SWITCHES.items():
        if not p.get(k, 1):
            out.update({z: 0.0 for z in zero})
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


# ---------- 상수 (Vital.cpp 와 같음) ----------
K_SIDE = 0.72                                          # Process 최대에서 빼는 '거른 신호'의 크기
K_TOP, K_LEAD = 14450.0, 1.25                          # 거른 신호의 저역통과: 주파수는 그대로, 폭(Q)만 Mid-Hi Tune 으로
K_TUNE = (1000, 1500, 2500, 3000, 5000, 8000, 14000, 22000)
K_TUNE_Q = (0.245, 0.252, 0.262, 0.28, 0.37, 0.65, 0.745, 0.752)
K_BASS, K_BASS_Q, K_DIP, K_SHELF, K_PEAK = 57.0, 0.99, 1.16, 131.0, 10.4
K_SOFT, K_TIGHT, K_BASS_TAPER = 0.45, 0.33, 1.3
K_LC, K_LC_Q = 0.92, 0.79
K_WIDE = 0.65                                          # Stereo Expander 최대 = 좌우 차이 2.3배


@lru_cache(maxsize=64)
def _top(q: float, fs: float) -> tuple:
    """(1 + 1.25s) / (s² + s/Q + 1) 의 디지털 필터 (b0, b1, b2, a1, a2): 극은 그대로 옮기고 분자를 20 kHz 까지 맞춤.
    14 kHz 라 쌍선형 변환은 중역까지 어긋남."""
    w = 2 * np.pi * K_TOP / fs
    r = np.sqrt(complex(0.25 / q ** 2 - 1))
    p1, p2 = np.exp(w * (-0.5 / q + r)), np.exp(w * (-0.5 / q - r))
    a1, a2 = float((-(p1 + p2)).real), float((p1 * p2).real)
    s = 1 + a1 + a2                                    # 0 Hz 에서 1
    f = 200 * 100 ** (np.arange(32) / 31)
    z, x = np.exp(-2j * np.pi * f / fs), 1j * f / K_TOP
    t, a = (1 + K_LEAD * x) / (x * x + x / q + 1), 1 + a1 * z + a2 * z * z
    e = 1 / (np.abs(a) * (np.abs(1 - K_SIDE * t) + 0.02))      # 원음에서 빼고 남는 것이 작은 곳을 더 정확히
    u, v, y = (1 - z * z) * e, (z - z * z) * e, (t * a - s * z * z) * e

    def dot(m, n):
        return float(np.sum((m * np.conj(n)).real))
    uu, vv, uv, uy, vy = dot(u, u), dot(v, v), dot(u, v), dot(u, y), dot(v, y)
    d = uu * vv - uv * uv
    b0, b1 = (uy * vv - vy * uv) / d, (vy * uu - uy * uv) / d
    return b0, b1, s - b0 - b1, a1, a2


def _squeeze(boost: float, comp: float, level: float) -> float:
    """저음이 level dB 로 들어올 때 컴프레서가 더한 저음에 거는 배수 (식은 Vital.cpp 와 같음)."""
    over = level + 20 * np.log10(boost + 1e-9) - (-12 - 28 * comp)
    if over <= -5:
        return 1.0
    return 10 ** (-comp * ((over + 5) ** 2 / 20 if over < 5 else over) / 20)


def response(p: dict, f, fs: int = 48000, level: float | None = None) -> np.ndarray:
    """같은 쪽 응답 (복소, 음량 맞춤 · 좌우 넓히기 빼고). level: 이 크기(dB)의 저음에서 컴프레서가 누르는 만큼 넣음."""
    p = live(p)
    z = np.exp(-2j * np.pi * np.asarray(f, float) / fs)
    side, tone = K_SIDE * p["process"] / 100, p["mid_hi_on"] > 0
    rest = 1 - side if tone else 1.0                   # 중역에 남는 크기
    if not tone:
        side /= 1 - side                               # 중역 그대로 두고 저음 모양만 같게
    h = np.full(np.shape(z), 1.0 if tone else 0.0, complex)                 # 거른 신호
    if p["bass_on"] and side:
        b = p["bass"] / 100
        g = (K_TIGHT if b > 0 else -K_SOFT) * abs(b) ** K_BASS_TAPER
        z0 = np.exp(-2j * np.pi * K_BASS / fs)
        add = side * abs(g) * (1 + K_PEAK) * abs(_one(False, K_SHELF, z0, fs))         # 노브가 더한 저음의 크기
        extra = add - side * K_DIP if b < 0 else add + side * K_DIP - 2 * rest         # 그 가운데 원래 저음보다 커진 만큼
        part = min(1.0, max(0.0, extra / add)) if add else 0.0
        if level is not None and part:
            g *= 1 - part + part * _squeeze(add * part / rest, p["bass_comp"] / 100, level + push_db(p["drive"]))
        band = _two(False, K_BASS, K_BASS_Q, z, fs)
        h = h + K_DIP * band + g * _one(False, K_SHELF, z, fs) * (1 + K_PEAK * band)
    if tone:
        b0, b1, b2, a1, a2 = _top(float(10 ** np.interp(np.log10(p["mid_hi"]), np.log10(K_TUNE), np.log10(K_TUNE_Q))), fs)
        h = h * (b0 + b1 * z + b2 * z * z) / (1 + a1 * z + a2 * z * z)
    return 1 - side * h + K_LC * p["lc_gain"] / 100 * _two(True, p["lc_freq"], K_LC_Q, z, fs)


def response_db(p: dict, f, fs: int = 48000, level: float | None = None) -> np.ndarray:
    return 20 * np.log10(np.abs(response(p, f, fs, level)) + 1e-12)


def bass_up_db(p: dict) -> float:
    """저음이 중역에 견줘 커진 만큼."""
    r = response_db(p, [45.0, 60.0, 80.0, 500.0])
    return float(np.max(r[:3]) - r[3])


def trim_db(p: dict) -> float:
    """켠 소리가 끈 소리와 같은 크기로 들리게 더할 dB (음악 평균 스펙트럼 · K-가중)."""
    from .mobile import _LM_F, _k_weight_db, _music_db
    w = 10 ** ((_k_weight_db(_LM_F) + _music_db(_LM_F)) / 10)
    return round(float(-10 * np.log10(np.sum(w * np.abs(response(p, _LM_F, level=BASS_DB)) ** 2) / np.sum(w))), 2)


def headroom_db(p: dict) -> float:
    """Stereo Expander 로 한쪽에만 있는 소리가 커지는 만큼 (자동 프리앰프용)."""
    return float(20 * np.log10(1 + K_WIDE * live(p)["expander"] / 100))


def line(p: dict) -> str:
    c = live(p)
    vals = {**c, "drive": harmonics(c["drive"])}
    words = [f"{PARAMS[k][0]} {vals[k]:.4g}" if k == "drive" else f"{PARAMS[k][0]} {vals[k]:g}"
             for k in PARAMS if k not in ("mid_hi_on", "bass_on") or not c[k]]
    if c["drive"] and c["bass_comp"]:
        words.append(f"CompDrive {push_db(c['drive']):g}")
    return "VitalDSP: " + " ".join(words) + f" Gain {trim_db(c):.2f}"
