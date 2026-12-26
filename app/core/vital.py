"""
딸깍 인핸서 (엔진 명령 'VitalDSP:') — 설정 줄 만들기 · 크기 응답 · 음량 맞춤.

처리는 엔진(engine/core/Vital.cpp). 여기 있는 식은 거기 선형 부분과 같음 (자동 프리앰프와 음량 맞춤에 씀) — 바꿀 때 같이. 표는 vital_tables.py 하나로.
Bass Comp · 배음은 소리 크기에 따라 달라져서 응답에는 안 들어감 (음량 맞춤 · 자동 프리앰프만 컴프레서를 어림해 넣음).
"""
from __future__ import annotations

import numpy as np

from . import vital_tables as T

# 노브 이름 · 차례는 원본 기기를 따름 (block_editors.VitalEditor.KNOBS)
# 이름 → (설정 줄 이름, 최소, 최대, 처음 값)
PARAMS = {
    "process": ("Process", 0, 100, 40),
    "bass": ("Bass", -100, 100, -12),          # - = Soft, + = Tight. 원본처럼 0 은 50~60 Hz 가 파인 소리, 원래 저음에 가까운 자리가 Soft 12
    "bass_on": ("BassOn", 0, 1, 1),              # 0 = 저음은 원음 그대로
    "bass_comp": ("BassComp", 0, 100, 0),
    "mid_hi": ("MidHi", 1000, 22000, 2000),
    "mid_hi_on": ("MidHiOn", 0, 1, 1),           # 0 = 중고역 올림 · 중역 깎기를 끔 → Process 는 Bass 세기로만
    "lc_freq": ("LCFreq", 2000, 20000, 8000),
    "lc_gain": ("LCGain", 0, 100, 0),
    "expander": ("Expander", 0, 100, 0),
    "drive": ("Drive", -100, 100, 0),          # 필터로 들어가는 크기: 줄에는 dB 로 (drive_db)
    "split": ("Split", 0, 1, 0),                # 1 = 저음을 두 단으로: Soft 단(앞) + Tight 단(뒤). 그동안 bass 대신 soft · tight 를 씀
    "soft": ("Soft", 0, 100, 50),
    "tight": ("Tight", 0, 100, 0),
}
# 항목마다 켜고 끔: 스위치 → (이름, 끄면 0 이 되는 값). Process 는 Bass · Mid-Hi 의 세기라 스위치가 없음
SWITCHES = {
    "harmonics_on": ("Drive", ("drive",)),    # 예전 이름은 '배음' (저장된 모드가 이 이름을 씀). 켜면 원본의 아주 작은 배음도 같이
    "bass_on": ("Bass", ("bass", "bass_comp", "split")),
    "mid_hi_on": ("Mid-Hi Tune", ()),
    "lc_on": ("LC-EQ", ("lc_gain",)),
    "expander_on": ("Stereo Expander", ("expander",)),
}
BASS_FLAT = -12             # Bass 노브에 점으로 표시: 저음이 원래와 가장 비슷한 자리
REV = 4                     # 노브 눈금의 판. 4 = Drive 도 원본 방식, 3 = 원본(Mk3-T)의 응답 · 노브 곡선 (Drive 는 배음 양), 2 = 공개된 녹음에 맞춘 식, 없으면 그 전 (Bass 0 이 원래 저음이던 때)
DEFAULTS = {**{k: v[3] for k, v in PARAMS.items()}, **{k: 1 for k in SWITCHES}, "rev": REV}

# 예전 눈금 → 소리가 가장 비슷한 다음 판의 눈금
OLD_BASS = ((-100, -100), (-50, -80), (0, -30), (12, -22), (13, 42), (40, 44), (60, 75), (80, 100), (100, 100))      # 1판 → 2판
REV2 = {                                                                                                              # 2판 → 3판
    "bass": ((-100, -100), (-90, -78), (-80, -57), (-70, -47), (-60, -38), (-50, -29), (-40, -20), (-30, BASS_FLAT), (-20, -2), (-10, 6),
             (0, 11), (10, 15), (20, 21), (30, 28), (40, 38), (50, 58), (60, 100), (100, 100)),
    "bass_comp": ((0, 0), (5, 4), (10, 10), (20, 15), (30, 18), (40, 21), (50, 27), (70, 75), (100, 100)),             # 음악에서 저음이 줄어드는 만큼이 같게
    "mid_hi": ((1000, 1400), (2000, 1600), (2500, 1700), (3000, 1800), (4000, 2100), (5000, 2700), (6000, 5000), (7000, 6500), (8000, 7400),
               (10000, 7600), (14000, 8000), (22000, 8000)),
}


def _from_rev2(p: dict) -> dict:
    """세기 셋은 크기가 정확히 같은 자리로 (예전엔 Process 만큼 중역을 줄이고 뒤에서 음량을 맞췄음 → 지금은 중역이 그대로라 그만큼 나눔)."""
    out = {k: float(round(np.interp(p[k], *zip(*t)), -2 if k == "mid_hi" else 0)) for k, t in REV2.items() if k in p}
    rest = 1 - 0.72 * p.get("process", 50) / 100
    if "process" in p:
        out["process"] = _knob(T.PROCESS, (1 - rest) / rest / 1.927)            # 뒤의 수 = 지금 판의 끝에서 더하는 양
    if "lc_gain" in p:
        out["lc_gain"] = _knob(T.LC_KNOB, 0.92 * p["lc_gain"] / 100 / (rest if p.get("mid_hi_on", 1) else 1) / 1.2216)
    if "expander" in p:
        out["expander"] = _knob(T.WIDE, 0.65 * p["expander"] / 100)
    return out


def upgrade(p: dict) -> dict:
    """저장된 예전 값 → 지금 눈금 (파일을 읽을 때 한 번)."""
    rev = p.get("rev") or 1
    if rev >= REV:
        return p
    # 예전 Drive('배음')는 배음 양이라 옮길 자리가 없음 → 가운데(0 dB)로
    out = {**{k: v for k, v in p.items() if k not in ("harmonics", "drive")}, "drive": 0, "rev": REV}
    if rev == 3:
        return out
    old = {}
    for k in ("process", "bass", "bass_comp", "mid_hi", "lc_gain", "expander"):
        try:
            v = float(out[k])
        except (KeyError, TypeError, ValueError):
            v = np.nan
        if np.isfinite(v):
            old[k] = v
        else:
            out = {x: y for x, y in out.items() if x != k}          # 못 읽는 값은 처음 값으로
    if rev == 1 and "bass" in old:
        old["bass"] = float(round(np.interp(old["bass"], *zip(*OLD_BASS))))
    return {**out, **_from_rev2({**old, "mid_hi_on": out.get("mid_hi_on", 1)})}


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


def live(p: dict) -> dict:
    """실제로 걸리는 값: 끈 항목은 0, 저음을 나눴으면 bass 자리에 tight."""
    out = clean(p)
    for k, (_name, zero) in SWITCHES.items():
        if not p.get(k, 1):
            out.update({z: 0.0 for z in zero})
    if out["split"]:
        out["bass"] = out["tight"]
    return out


BASS_DB = -25.0        # 보통 음악(-20 LUFS 로 나갈 때)의 50 Hz 근처 크기 — 컴프레서가 더한 저음을 얼마나 누르는지 어림할 때


# ---------- 식 (Vital.cpp 와 같음, 표는 vital_tables.py) ----------
#   out = (1 + 중역 덜기)·(1 + Drive·LC) + Drive·세기(Process)·(P − T·V),   앞에 3 Hz 고역통과 하나
#   P · T = Mid-Hi Tune 만큼 달라지는 고음 쪽 필터, V = Bass 노브만큼 달라지는 저음 필터 (Bass Comp 는 V 안에 물린 저항)
# 엔진은 이 응답에 맞춰 디지털 필터를 만듦 → 샘플레이트와 상관없이 같은 곡선
K_RATE = 192000.0                            # 원본(플러그인판)이 안에서 계산하는 샘플레이트. LC-EQ 만 절반
K_TOP_POLE = 3.3047                          # P 의 실수극 (10 kHz)
K_FLAT_LOW, K_FLAT = 0.48073, 1070.0         # Bass 를 껐을 때의 V: 아래가 평평함
K_SOFT_DRY = 0.9775                          # 저음을 나눴을 때 앞 단을 그냥 지나가는 원음 (원본대로 0.2 dB 작음)
# Bass Comp: V 의 저음을 좌우 더해 152 Hz 아래로 들음 → 문턱을 넘은 만큼 × 노브 값(COMP)이 다이오드로 차고 천천히 샘 (1/초). 저항 = v / (1 − v)
K_HEAR, K_EAR, K_THRESHOLD, K_RISE = 37.673, 151.8, 0.9719, 36.15
K_LEAK, K_LEAK_MORE = 12.149, 1.887
K_HALF_STEP, K_MOST = 1 / 128, 63 / 64       # 원본은 64칸(0 ~ 63)으로 끊어 내림 → 평균 반 칸 낮춘 매끄러운 값
_POLES = np.array(T.POLES) @ np.array([1, 1j])


def _curve(t: tuple, v: float) -> float:
    """노브 0~100 → 곡선 값."""
    return float(np.interp(v / 100 * (len(t) - 1), np.arange(len(t)), t))


def _knob(t: tuple, y: float) -> float:
    """곡선 값 → 노브 (정수로)."""
    return float(round(100 * np.interp(y, t, np.arange(len(t))) / (len(t) - 1))) if y > 0 else 0.0


def _row(at: tuple, rows: tuple, v: float) -> np.ndarray:
    """커지는 자리 at 에서 v 가 있는 곳의 줄 (두 줄 사이는 곧게, 밖은 끝 줄)."""
    i = min(max(int(np.searchsorted(at, v, "right")) - 1, 0), len(at) - 2)
    w = min(1.0, max(0.0, (v - at[i]) / (at[i + 1] - at[i])))
    return np.array(rows[i]) * (1 - w) + np.array(rows[i + 1]) * w


def drive_db(v: float) -> float:
    """Drive 노브 → 필터로 들어가는 크기 dB."""
    return float(20 * np.log10(_curve(T.DRIVE, (v + 100) / 2)))


def _comp(v: float) -> float:
    """Bass Comp 노브 → 문턱을 넘은 만큼에 곱하는 값 (열 배씩 커지는 곡선이라 눈금 사이는 로그로)."""
    at = v / 100 * (len(T.COMP) - 1)
    return T.COMP[1] * at if at < 1 else float(np.exp(np.interp(at, np.arange(1, len(T.COMP)), np.log(T.COMP[1:]))))


def _s(f, rate: float = K_RATE):
    """원본 안에서의 s (Hz, 쌍선형)."""
    return 1j * rate / np.pi * np.tan(np.pi * np.minimum(np.asarray(f, float), 0.4688 * rate) / rate)


def _summed(r: np.ndarray, dc: float, s):
    """극 아홉 개의 부분분수 (켤레 쌍은 두 줄: 실수 몫, 허수 몫) + 상수."""
    c = np.where(_POLES.imag > 0, r + 1j * np.roll(r, -1), np.where(_POLES.imag < 0, np.roll(r, 1) - 1j * r, r))
    return dc + (c / (np.asarray(s)[..., None] - _POLES)).sum(-1)


def _flat(s):
    return T.OPEN_DC + (K_FLAT_LOW - T.OPEN_DC) * K_FLAT / (s + K_FLAT)


def _bass(p: dict, s, ohm: float | None = None):
    """저음 V. ohm: 컴프레서의 저항 (None = 컴프레서 없음)."""
    if not p["bass_on"]:
        return _flat(s)
    at = 0.5 + p["bass"] / 200
    if ohm is None:
        return _summed(_row(T.OPEN_AT, T.OPEN, at), T.OPEN_DC, s)
    r = _row(T.BASS_AT, T.BASS, at)
    low, ring = s * s + r[0] * s + r[1], s * s + T.RING[0] * s + T.RING[1]

    def part(k, extra=0):
        c = r[k:k + 5 + 2 * extra]
        v = c[0] + (c[1] * s + c[2]) / low + c[3] / (s + T.HIGH[0]) + c[4] / (s + T.HIGH[1])
        return v + (c[5] * s + c[6]) / ring if extra else v
    return part(19, 1) + part(12, 1) * part(7) / (part(2) + ohm)          # 닫힌 저음 + 저항 뒤 · 저항 앞 / (저항이 보는 임피던스 + 저항)


def _tops(p: dict, s) -> tuple:
    """(T, P) — Mid-Hi Tune. 노브(Hz)의 자리는 로그로, 표는 22 kHz 부터."""
    at = 1 - np.interp(np.log(p["mid_hi"]), np.log(T.TUNE), np.arange(len(T.TUNE))) / (len(T.TUNE) - 1)
    t1, t0, b1, b0, n3, n2, n1, n0 = _row(tuple(range(len(T.MID))), T.MID, at * (len(T.MID) - 1))
    x = s / 1e4
    return t0 / (x * x + t1 * x + t0), (((n3 * x + n2) * x + n1) * x + n0) / ((x * x + b1 * x + b0) * (x + K_TOP_POLE))


def _lc(f0: float, f):
    """LC-EQ. 표는 원본 노브의 범위(2.4 ~ 3.4 kHz)만 — 밖은 끝 모양을 그대로 옮김."""
    s = _s(f, K_RATE / 2) * (min(max(f0, T.LC_HZ[0]), T.LC_HZ[-1]) / f0)
    g, z, a, b, q, p = _row(T.LC_HZ, T.LC, f0)
    return g * s * s * (s + z) / ((s + p) * (s * s + a * s + b)) / (1 + s / q)


def _soft_stage(p: dict, s, drive: float):
    """저음을 나눴을 때 앞에 걸리는 Soft 단."""
    t1, t0, b1, b0, n2, n1, n0 = T.SOFT_TOP
    x, v = s / 1e4, _summed(_row(T.SOFT_AT, T.SOFT, p["soft"] / 100), T.SOFT_DC, s)
    return K_SOFT_DRY * (1 - drive) + drive * ((n2 * x * x + n1 * x + n0) / (x * x + b1 * x + b0) - t0 / (x * x + t1 * x + t0) * v)


def _press(p: dict, level: float, drive: float) -> float:
    """50 Hz 근처가 이 크기(dB)인 소리가 이어질 때 컴프레서의 저항 (차는 만큼 = 새는 만큼이 되는 자리)."""
    s, k = _s(50.0), _comp(p["bass_comp"])
    amp = 2 * K_HEAR * 10 ** (level / 20) * abs((K_EAR / (s + K_EAR)) ** 2) * (abs(_soft_stage(p, s, drive)) if p["split"] else drive)
    wave, lo, hi = amp * np.sin(np.pi * (np.arange(32) + 0.5) / 64), 0.0, K_MOST + K_HALF_STEP
    for _ in range(24):
        v = (lo + hi) / 2
        c = max(0.0, v - K_HALF_STEP)
        push = k * np.maximum(0, wave * abs(_bass(p, s, c / (1 - c))) - K_THRESHOLD)
        lo, hi = (v, hi) if K_RISE * np.mean(np.maximum(0, push - v)) > (K_LEAK + K_LEAK_MORE * k) * v else (lo, v)
    c = max(0.0, lo - K_HALF_STEP)
    return c / (1 - c)


def response(p: dict, f, level: float | None = None) -> np.ndarray:
    """같은 쪽 응답 (복소, 음량 맞춤 · 좌우 넓히기 빼고). level: 이 크기(dB)의 저음에서 컴프레서가 누르는 만큼 넣음."""
    p = live(p)
    drive = 10 ** (drive_db(p["drive"]) / 20)
    rear = 1.0 if p["split"] else drive                    # 나눴으면 Drive 는 앞 단에만
    tone, s = p["mid_hi_on"], _s(f)
    amount, lc = rear * _curve(T.PROCESS, p["process"]) if tone or p["bass_on"] else 0.0, rear * _curve(T.LC_KNOB, p["lc_gain"])
    out = np.ones(s.shape, complex)
    if not (amount or lc or p["split"]):
        return out
    if lc:
        out = out + lc * _lc(p["lc_freq"], f)
    if tone:
        x = _s(np.minimum(f, 24000.0)) / 1e4
        out = out * (1 + _curve(T.DIP, p["process"]) * (1 + 0.19298 * x - 0.10565 * x * x))
    if amount:
        ohm = _press(p, level, drive) if level is not None and p["bass_comp"] and p["bass_on"] else None
        bass, (t, high) = _bass(p, s, ohm), _tops(p, s)
        out = out + amount * (high - t * bass if tone else _flat(s) - bass)
    return out * (_soft_stage(p, s, drive) if p["split"] else 1) * (s * s / (s * s + 3 / 0.58 * s + 9))


def response_db(p: dict, f, level: float | None = None) -> np.ndarray:
    return 20 * np.log10(np.abs(response(p, f, level)) + 1e-12)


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
    return float(20 * np.log10(1 + _curve(T.WIDE, live(p)["expander"])))


def line(p: dict) -> str:
    c = live(p)
    skip = {k for k in ("mid_hi_on", "bass_on") if c[k]} | {"tight"} | (set() if c["split"] else {"split", "soft"})
    words = [f"{PARAMS[k][0]} " + (f"{drive_db(c[k]):.4g}" if k == "drive" else f"{c[k]:g}") for k in PARAMS if k not in skip]
    words.append(f"Harmonics {int(bool(p.get('harmonics_on', 1)))}")
    return "VitalDSP: " + " ".join(words) + f" Gain {trim_db(c):.2f}"
