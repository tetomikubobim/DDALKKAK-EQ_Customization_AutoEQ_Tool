"""
측정치 → 타겟 자동 보정 (AutoEQ, PEQ 피팅). 그래픽 EQ 가 아니라 파라메트릭 필터를 찾는다.

설정 기본값
  주파수 범위 20 ~ 8000 Hz · 게인 범위 -12 ~ +12 dB · Q 범위 0.5 ~ 3.0 · 필터 10개
  (6~8k 측정 피크가 남으면 치찰이 튀어서 8k 까지 보정. 그 위는 삽입 깊이에 따라 달라서 개인화에서 잡음)
범위 밖은 '신경 안 씀'이 아니라 '건드리지 않음(0dB 유지)': 셸프 꼬리가 초고역을 깎지 않게
대역별 Q 제한: 5k 아래 설정값 → 5~8k 점점 줄어 → 8k 위 2 이하 · 셸프 1 이하

추가 안전 규칙
- 스무딩: 1.5kHz 아래 1/6 옥타브 → 2.5~6kHz 1/4 (좁은 골을 덜 따라가게) → 10kHz 위 1/3 · 8k 위 가중치 낮춤
- 중고역 부스트 상한 (깎기는 제한 없음): 1kHz 아래 게인 범위 → 2kHz 위 +6dB (넓게 모자란 부분),
  그 안에서 넓은 추세보다 더 올리는 좁은 골 메우기는 +3dB 까지 (측정 위치 탓인 골을 메우면 쏘기 쉬움) · 8kHz 위 피크 Q 2 이하
- 좁은 골 제한은 60Hz 위 전 대역: 저역의 좁고 깊은 딥(패드·하우징 공진, 패드가 닿는 모양)도 +3 까지만 메움
- 필터 구성: 로우 셸프 1 + 하이 셸프 1 + 나머지 피크 (틸트 같은 큰 기울기는 셸프가 맡음)
- 서로 상쇄하는 큰 필터 쌍을 막는 약한 게인 규제
- 게인 범위 상한은 '합계' 한도: 기기 보정 + 취향 + 개인화를 합친 부스트가 넘지 않게 기기 보정 몫을 줄임
- 극저역(40Hz 아래)은 롤오프를 채우는 부스트를 +6dB 까지만 (80Hz 에서 풀림)
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
import numpy as np
from scipy.optimize import least_squares

from .filters import Biquad, chain_response_db
from .fr import GRID, align_to

HIGH_Q_MAX = 2.0          # 8k 위 피크 Q 상한
# 중고역 이상 부스트 상한 (기기 보정). 깎기는 제한 없음 — 측정 피크를 누르는 건 안전
#   1kHz 아래 게인 범위(+12) → 1~2kHz 점점 줄어 → 2kHz 위 +6 (넓게 모자란 부분, 예: 리시버 롤오프)
#   그 안에서 '넓은 추세보다 더 올리는 좁은 골 메우기'는 +3 까지 — 좁은 골은 측정 위치·삽입 깊이 탓이 많아
#   내 귀에선 다른 곳에 있거나 없음 → 메우면 쏘기 쉬움. 그런 건 개인화에서 귀로
HIGH_BOOST_MAX = 6.0      # 2kHz 위 부스트 상한 (넓은 부족분)
NARROW_BOOST_MAX = 3.0    # 넓은 추세(2옥타브 중앙값) 위로 더 올리는 양 상한 (좁은 골)
HIGH_BOOST_RAMP = (1000.0, 2000.0)
# 좁은 골 제한(NARROW_BOOST_MAX)이 걸리는 대역: 60Hz 위 전부 (40→60Hz 에서 점점).
# 저역의 좁고 깊은 딥은 대개 패드·하우징 공진이나 측정 더미와 패드가 닿는 모양 탓 — 사람·착용마다 위치가 바뀌거나 사라지고,
# 상쇄로 생긴 딥은 부스트해도 잘 안 올라와 헤드룸만 먹음. 넓게 모자란 저음은 그대로 채움 (합계·극저역 상한 안에서)
NARROW_FROM_HZ = (40.0, 60.0)
BROAD_FRAC = 0.5          # 넓은 추세 = 2옥타브 중앙값 (1옥타브면 Q3~4 딥의 넓은 기슭이 섞여 추세가 올라가 제한이 느슨해짐)
SHELF_Q_CAP = (0.4, 1.0)  # 셸프는 Q 가 크면 튀는 혹이 생겨서 따로 제한
# 게인 규제 (서로 상쇄하는 큰 필터 쌍 방지, 제곱 = L2).
# 부작용: 필터 하나(+3.2)를 똑같은 두 개(+1.6, +1.6)로 나누면 응답은 같고(0.005dB 차이) 규제는 절반이라
# 최적화가 '같은 필터 두 개'로 가기 쉬움. L1 로 바꾸면 이건 없어지지만 큰 게인 규제가 약해져 상쇄 쌍이 다시 생김
# → L2 는 그대로 두고, 쌍둥이가 생기면 바로 하나로 합침(합친 뒤엔 나눌 짝이 없어서 다시 안 생김) + 빈 자리는 다른 곳에
GAIN_REG = 0.3
# 극저역: 측정치 롤오프(작은 드라이버·오픈형은 물리적으로 못 냄)를 채우는 부스트는 여기까지만.
# 더 올리면 소리는 안 커지고 진동판 왜곡과 프리앰프 손해만 커짐. 40Hz 아래 +6dB → 80Hz 에서 보통 상한으로
SUB_BOOST_MAX = 6.0
SUB_BOOST_FULL_HZ, SUB_BOOST_FREE_HZ = 40.0, 80.0
CAP_PENALTY = 6.0         # 합계·극저역 상한을 넘은 만큼에 거는 벌점 (잔차 단위)
MERGE_OCT = 1 / 12        # 같은 종류·비슷한 Q 필터가 이만큼 붙어 있으면 하나로 합침
RETRY_BLOCK_OCT = 1 / 3   # 피크를 넣었는데도 오차가 안 줄어든 곳(Q·부스트 상한에 막힘) 근처는 다시 고르지 않음
MIN_FILTERS, MAX_FILTERS = 3, 30
# 이 위는 측정 더미의 삽입 깊이에 따라 공진이 크게 달라지는 구간 — 개인화(6k·8k·10k·초고역)가 귀로 맞춤.
# AutoEQ 범위를 이보다 높이면 두 단계가 같은 구간을 건드려서 화면에 경고
AUTOEQ_SAFE_HI = 8000.0


@dataclass
class AutoEQSettings:
    f_lo: float = 20.0
    f_hi: float = 8000.0
    g_lo: float = -12.0
    g_hi: float = 12.0
    q_lo: float = 0.5
    q_hi: float = 3.0
    n_filters: int = 10

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "AutoEQSettings":
        s = AutoEQSettings()
        for k, v in (d or {}).items():
            if hasattr(s, k):
                setattr(s, k, type(getattr(s, k))(v))
        return s.sanitized()

    def sanitized(self) -> "AutoEQSettings":
        f_lo = float(np.clip(self.f_lo, 20, 19000))
        f_hi = float(np.clip(self.f_hi, f_lo * 2, 20000))
        g_lo = float(np.clip(self.g_lo, -30, -0.5))
        g_hi = float(np.clip(self.g_hi, 0.5, 30))
        q_lo = float(np.clip(self.q_lo, 0.1, 10))
        q_hi = float(np.clip(self.q_hi, q_lo + 0.05, 20))
        n = int(np.clip(self.n_filters, MIN_FILTERS, MAX_FILTERS))
        return AutoEQSettings(f_lo, f_hi, g_lo, g_hi, q_lo, q_hi, n)


def q_max(fc: float, s: AutoEQSettings) -> float:
    """피크 Q 상한: 5k 아래 q_hi, 5k→8k 로그 보간, 8k 위 min(2, q_hi)."""
    hi = min(HIGH_Q_MAX, s.q_hi)
    if fc <= 5000:
        return s.q_hi
    if fc >= 8000:
        return hi
    t = (np.log10(fc) - np.log10(5000)) / (np.log10(8000) - np.log10(5000))
    return float(s.q_hi + (hi - s.q_hi) * t)


@dataclass
class FitResult:
    filters: list[Biquad]
    error_before: float     # 가중 RMS (dB)
    error_after: float
    measurement_aligned: np.ndarray
    target: np.ndarray
    settings: AutoEQSettings
    extra_db: np.ndarray | None = None      # 맞출 때 같이 본 다른 단계(취향 차이·개인화) 응답 — 합계 상한용
    base_db: np.ndarray | None = None       # 타겟에 미리 넣은 선호 셸프 응답 — 채우기 한도 추가 허용분
    pref_db: np.ndarray | None = None       # 기기 보정 밖에 얹는 취향 차이 응답 — 극저역 채우기 한도에서 뺌

    @property
    def corrected(self) -> np.ndarray:
        return self.measurement_aligned + chain_response_db(self.filters, GRID)

    def recompute_error(self):
        e = _desired_correction(self.measurement_aligned, self.target, self.settings, self.extra_db, self.base_db,
                                self.pref_db)
        w = weights(self.settings) * inside(self.settings)
        self.error_after = weighted_rms(e - chain_response_db(self.filters, GRID), w)


OUTSIDE_WEIGHT = 0.5      # 범위 밖 '0dB 유지' 가중치


def weights(s: AutoEQSettings, grid: np.ndarray = GRID) -> np.ndarray:
    w = np.ones_like(grid)
    lg = np.log10(grid)
    w[grid < 30] = 0.5
    ramp = np.clip((lg - np.log10(8000)) / (np.log10(12000) - np.log10(8000)), 0, 1)
    w *= 1 - 0.7 * ramp            # 8k→12k 에서 1 → 0.3
    out = (grid < s.f_lo) | (grid > s.f_hi)
    w[out] = OUTSIDE_WEIGHT        # 범위 밖도 '0dB 를 지키도록' 약하게 봄
    w[grid > 18000] = 0.0
    return w


def inside(s: AutoEQSettings, grid: np.ndarray = GRID) -> np.ndarray:
    return (grid >= s.f_lo) & (grid <= s.f_hi)


def high_boost_cap(s: AutoEQSettings, grid: np.ndarray = GRID) -> np.ndarray:
    """주파수별 부스트 상한: 1kHz 아래 g_hi → 2kHz 위 HIGH_BOOST_MAX (로그 주파수로 이어짐)."""
    lo, hi = HIGH_BOOST_RAMP
    t = np.clip((np.log10(grid) - np.log10(lo)) / (np.log10(hi) - np.log10(lo)), 0, 1)
    return s.g_hi + (min(HIGH_BOOST_MAX, s.g_hi) - s.g_hi) * t


def _smooth_correction(e: np.ndarray) -> np.ndarray:
    """
    보정량 스무딩: 1.5kHz 아래 1/6 옥타브 → 2.5~6kHz 1/4 (좁은 골을 덜 따라가게) → 10kHz 위 1/3.
    사이는 로그 주파수로 섞음.
    """
    from .fr import smooth
    s6, s4, s3 = smooth(e, 6), smooth(e, 4), smooth(e, 3)
    lg = np.log10(GRID)
    ramp = lambda a, b: np.clip((lg - np.log10(a)) / (np.log10(b) - np.log10(a)), 0, 1)
    t1, t2 = ramp(1500, 2500), ramp(6000, 10000)
    return s6 * (1 - t1) + s4 * t1 * (1 - t2) + s3 * t2


def boost_cap(s: AutoEQSettings, extra_db: np.ndarray | None = None, grid: np.ndarray = GRID,
              base_db: np.ndarray | None = None, pref_db: np.ndarray | None = None) -> np.ndarray:
    """
    기기 보정이 각 주파수에서 올릴 수 있는 최대 (dB).
    - 합계 한도: 게인 범위 상한(g_hi) − 다른 단계(취향 차이·개인화, extra_db)가 이미 올린 만큼
    - 채우기 한도: 극저역(SUB_BOOST_MAX, 40Hz 아래 → 80Hz 에서 풀림)·중고역(2kHz 위 +6) 은 '측정치 부족분을 채우는 양'에 거는 것
      → 타겟에 미리 넣은 선호 셸프(base_db, 예: MoA 평균 저음 +5.6)만큼은 그 위에 따로 허용 (극저역은 빼고: 40Hz 아래 0 → 80Hz 전부)
    - 취향 차이(pref_db: 기기 보정 밖에 얹는 저음 셸프)가 올린 만큼은 극저역 채우기 한도에서 뺌 (40Hz 아래 전부 → 80Hz 에서 0).
      예전엔 취향에서 저음을 더 올리면 그 셸프가 롤오프 구간(드라이버가 못 내는 곳)까지 그대로 더 올려서 무리하게 메웠음
      → 이제 극저역 합계(기기 보정 + 취향 차이)는 취향 전과 같고, 그 위(80Hz~)만 취향만큼 올라감
    """
    at = lambda c: np.interp(np.log10(grid), np.log10(GRID), c)
    total = np.full_like(grid, s.g_hi, dtype=float)
    if extra_db is not None:
        total = total - at(extra_db)
    lg = np.log10(grid)
    t = np.clip((lg - np.log10(SUB_BOOST_FULL_HZ)) / (np.log10(SUB_BOOST_FREE_HZ) - np.log10(SUB_BOOST_FULL_HZ)), 0, 1)
    sub = SUB_BOOST_MAX + (s.g_hi - SUB_BOOST_MAX) * t
    fill = np.minimum(high_boost_cap(s, grid), sub)
    if base_db is not None:
        # 미리 넣은 셸프(MoA 평균 저음 +5.6 등)도 극저역(40Hz 아래)에선 한도를 늘리지 않음 → 80Hz 에서 다 허용.
        # 예전: KSC75 같은 롤오프 기기가 MoA 타겟이면 20Hz 를 +6 + 5.6 = +11 넘게 올렸음
        fill = fill + at(base_db) * t
    if pref_db is not None:
        fill = fill - np.maximum(at(pref_db), 0.0) * (1 - t)
    return np.minimum(total, fill)


def _desired_correction(measure: np.ndarray, target: np.ndarray, s: AutoEQSettings,
                        extra_db: np.ndarray | None = None, base_db: np.ndarray | None = None,
                        pref_db: np.ndarray | None = None) -> np.ndarray:
    from scipy.ndimage import median_filter
    from .fr import POINTS_PER_OCT, smooth
    e = _smooth_correction(target - measure)
    # 좁은 골 메우기 제한: 넓은 추세보다 NARROW_BOOST_MAX 넘게 올리지 않음 (60Hz 위 전부, 40~60Hz 에서 점점)
    # 넓은 추세 = 2옥타브 '중앙값' (평균이면 좁은 골 자체가 추세를 끌어올려 제한이 느슨해짐) → 한 번 더 부드럽게
    broad = smooth(median_filter(e, size=int(POINTS_PER_OCT / BROAD_FRAC) | 1, mode="nearest"), 3)
    lo, hi = NARROW_FROM_HZ
    t = np.clip((np.log10(GRID) - np.log10(lo)) / (np.log10(hi) - np.log10(lo)), 0, 1)
    narrow_cap = broad + NARROW_BOOST_MAX + (1 - t) * 100.0          # 40Hz 아래는 극저역 상한(+6)이 따로 맡음
    e = np.minimum(e, np.maximum(narrow_cap, np.minimum(e, 0.0)))     # 깎는 쪽은 건드리지 않음
    e = np.clip(e, s.g_lo, s.g_hi)
    e = np.minimum(e, boost_cap(s, extra_db, base_db=base_db, pref_db=pref_db))   # 합계·극저역·중고역 상한
    if extra_db is not None:
        e = np.maximum(e, s.g_lo - extra_db)                  # 깎는 쪽도 합계로
    # 범위 밖은 보정하지 않음 → 목표 0dB. 경계에서 갑자기 꺾이지 않게 1/3 옥타브에 걸쳐 0 으로
    lg = np.log10(GRID)
    fade_hi = np.clip(1 - (lg - np.log10(s.f_hi)) / np.log10(2 ** (1 / 3)), 0, 1)
    fade_lo = np.clip(1 - (np.log10(s.f_lo) - lg) / np.log10(2 ** (1 / 3)), 0, 1)
    return e * np.minimum(fade_hi, fade_lo)


def _unpack(p: np.ndarray, kinds: list[str]) -> list[Biquad]:
    return [Biquad(k, float(10 ** p[3 * i]), float(p[3 * i + 1]), float(10 ** p[3 * i + 2]), "기기 보정")
            for i, k in enumerate(kinds)]


def _shelf_q(s: AutoEQSettings) -> tuple[float, float]:
    lo = max(s.q_lo, SHELF_Q_CAP[0])
    hi = max(lo + 0.05, min(s.q_hi, SHELF_Q_CAP[1]))
    return lo, hi


def _bounds(kinds: list[str], s: AutoEQSettings) -> tuple[list, list]:
    lo, hi = [], []
    sq = _shelf_q(s)
    f_lo, f_hi = np.log10(s.f_lo), np.log10(s.f_hi)
    for k in kinds:
        if k == "LSC":
            lo += [max(np.log10(25), f_lo), s.g_lo, np.log10(sq[0])]
            hi += [min(np.log10(400), f_hi), s.g_hi, np.log10(sq[1])]
        elif k == "HSC":
            lo += [max(np.log10(1000), f_lo), s.g_lo, np.log10(sq[0])]
            hi += [min(np.log10(10000), f_hi), s.g_hi, np.log10(sq[1])]
        else:
            lo += [f_lo, s.g_lo, np.log10(s.q_lo)]
            hi += [f_hi, s.g_hi, np.log10(s.q_hi)]
    return lo, hi


def _optimize(p0: np.ndarray, kinds: list[str], e: np.ndarray, w: np.ndarray, s: AutoEQSettings,
              cap: np.ndarray | None = None) -> np.ndarray:
    sw = np.sqrt(w)
    lo, hi = _bounds(kinds, s)
    lo_a, hi_a = np.asarray(lo), np.asarray(hi)
    p0 = np.clip(p0, lo_a + 1e-9, hi_a - 1e-9)

    def resid(p):
        flts = _unpack(p, kinds)
        resp = chain_response_db(flts, GRID)
        r = sw * (resp - e)
        if cap is not None:                     # 셸프 꼬리 등으로 상한을 넘는 곳 (합계·극저역)
            r = np.concatenate([r, CAP_PENALTY * np.maximum(0.0, resp - cap)])
        pen = np.zeros(3 * len(flts))      # 잔차 길이 고정: 필터마다 3개
        for i, f in enumerate(flts):
            if f.kind == "PK":
                pen[3 * i] = 10.0 * max(0.0, f.q - q_max(f.fc, s))
            if f.fc > 10000 or (f.kind == "HSC" and f.fc > 6000):
                pen[3 * i + 1] = 10.0 * max(0.0, f.gain - min(HIGH_BOOST_MAX, s.g_hi))
            pen[3 * i + 2] = GAIN_REG * f.gain
        return np.concatenate([r, pen])

    res = least_squares(resid, p0, bounds=(lo_a, hi_a), method="trf", max_nfev=400, x_scale="jac")
    return res.x


def _merge_twins(p: np.ndarray, kinds: list[str]) -> tuple[np.ndarray, list[str]]:
    """같은 종류·주파수 MERGE_OCT 안·Q 비율 25% 안인 필터 쌍을 하나로 (게인은 더함)."""
    rows = [list(p[3 * i:3 * i + 3]) for i in range(len(kinds))]
    keep = [True] * len(kinds)
    for i in range(len(kinds)):
        for j in range(i + 1, len(kinds)):
            if not (keep[i] and keep[j]) or kinds[i] != kinds[j]:
                continue
            a, b = rows[i], rows[j]
            if abs(a[0] - b[0]) * np.log2(10) < MERGE_OCT and abs(a[2] - b[2]) * np.log(10) < 0.25:
                a[1] += b[1]
                keep[j] = False
    out_p = np.array([v for r, k in zip(rows, keep) if k for v in r])
    return out_p, [k for k, ok in zip(kinds, keep) if ok]


def weighted_rms(x: np.ndarray, w: np.ndarray) -> float:
    m = w > 0
    if not m.any():
        return 0.0
    return float(np.sqrt(np.sum(w[m] * x[m] ** 2) / np.sum(w[m])))


def fit_peq(measurement: np.ndarray, target: np.ndarray, settings: AutoEQSettings | None = None,
            min_gain: float = 0.3, extra_db: np.ndarray | None = None,
            base_db: np.ndarray | None = None, pref_db: np.ndarray | None = None) -> FitResult:
    """
    measurement, target: GRID 위의 dB 곡선.
    extra_db: 기기 보정 위에 얹히는 다른 단계(취향 차이·개인화)의 응답 — 게인 상한을 합계로 지키는 데 씀.
    base_db: 타겟에 미리 들어 있는 선호 셸프 응답(예: MoA 평균 저음·고음) — 극저역·중고역 '채우기 한도'를 그만큼 더 허용.
    pref_db: 기기 보정 밖에 얹는 취향 차이 응답 — 올린 만큼 극저역 채우기 한도에서 뺌 (롤오프를 더 메우지 않게).
    """
    s = (settings or AutoEQSettings()).sanitized()
    m = align_to(measurement, target)
    e = _desired_correction(m, target, s, extra_db, base_db, pref_db)
    w = weights(s)
    cap = boost_cap(s, extra_db, base_db=base_db, pref_db=pref_db)

    # 1) 셸프 2개로 큰 기울기부터
    kinds = ["LSC", "HSC"]
    low = (GRID < 100) & (w > 0)
    high = (GRID > 4000) & (GRID < 10000) & (w > 0)
    g0 = float(np.mean(e[low])) if low.any() else 0.0
    g1 = float(np.mean(e[high])) * 0.5 if high.any() else 0.0
    sq = _shelf_q(s)
    q0 = float(np.clip(0.7, *sq))
    p = np.array([np.log10(105), g0, np.log10(q0), np.log10(4000), g1, np.log10(q0)])
    p = _optimize(p, kinds, e, w, s, cap)

    # 2) 남은 오차가 가장 큰 곳에 피크를 하나씩 추가하며 전체 재최적화
    search = (GRID >= s.f_lo) & (GRID <= min(s.f_hi, 12000))
    lg = np.log2(GRID)
    blocked = np.zeros_like(search)
    for _ in range(2 * s.n_filters):                 # 합쳐져서 빈 자리가 생기면 더 돌 수 있게 (상한은 넉넉히)
        if len(kinds) >= s.n_filters:
            break
        r = e - chain_response_db(_unpack(p, kinds), GRID)
        score = np.where(search & ~blocked, np.abs(r) * w, 0)
        i = int(np.argmax(score))
        if score[i] < 0.4:          # 남은 오차가 작으면 그만
            break
        fc = GRID[i]
        g = float(np.clip(r[i], s.g_lo, min(s.g_hi, max(cap[i], 0.5))))
        q = float(np.clip(1.0, s.q_lo, q_max(fc, s)))
        kinds.append("PK")
        p = np.concatenate([p, [np.log10(fc), g, np.log10(q)]])
        p = _optimize(p, kinds, e, w, s, cap)
        # 넣었는데도 그 자리 오차가 거의 그대로면 제한(Q·부스트 상한)에 막힌 곳 → 다시 고르지 않음
        # (안 막으면 같은 자리에 피크를 계속 넣고, 남는 필터가 엉뚱한 데로 가거나 기존 필터와 겹침)
        r_after = e - chain_response_db(_unpack(p, kinds), GRID)
        if abs(r_after[i]) * w[i] > 0.7 * score[i]:
            blocked |= np.abs(lg - lg[i]) < RETRY_BLOCK_OCT
        # 쌍둥이(같은 종류·MERGE_OCT 안·비슷한 Q)가 생겼으면 하나로 합치고 다시 최적화 → 빈 자리는 다음 바퀴에 다른 곳으로
        merged_p, merged_k = _merge_twins(p, kinds)
        if len(merged_k) < len(kinds):
            p, kinds = _optimize(merged_p, merged_k, e, w, s, cap), merged_k

    filters = [f for f in _unpack(p, kinds) if abs(f.gain) >= min_gain]
    filters.sort(key=lambda f: f.fc)
    for f in filters:
        f.fc = float(round(f.fc, 0 if f.fc >= 100 else 1))
        f.gain = round(f.gain, 1)
        f.q = round(f.q, 2)

    wi = w * inside(s)                       # 보고하는 오차는 범위 안만
    before = weighted_rms(e, wi)
    after = weighted_rms(e - chain_response_db(filters, GRID), wi)
    return FitResult(filters, before, after, m, target, s, extra_db, base_db, pref_db)
