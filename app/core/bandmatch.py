"""
고역 개인화: 대역 노이즈 크기 비교 (3.5k 이어 게인 · 6k · 8k · 10k · 초고역).

'어느 쪽이 자연스러운가' 대신 '어느 쪽이 더 큰가'를 묻는다.
- 기준: 1kHz 1/3옥타브 노이즈 (외이도 공진 영향이 거의 없는 대역, ISO 226 의 기준 주파수)
  초고역(12.5k)만 기준 8kHz — 1k 와 12.5k 는 음높이 차이가 커서 크기 비교가 어렵고 높은 쪽을 작게 판단하기 쉬움.
  8k 는 앞 단계에서 내 귀에 맞춘 대역이라 '내 8k 대비 초고역'을 보게 됨
- 테스트: 단계 주파수의 1/3옥타브 노이즈
- 둘의 레벨은 '평균적인 귀라면 똑같이 크게 들리도록' 미리 맞춰서 재생
    · 지금 EQ 를 거친 소리가 5128 고막에서 어떻게 나오는지(보정 결과, 없으면 타겟)를 DF 로 나눠
      '음장 기준 레벨'로 바꾸고 (DF ≈ 머리·귀 전달 특성)
    · ISO 226:2003 등청감 곡선으로 기준과 같은 phon 이 되는 레벨을 구함
- 사용자가 들었을 때 테스트가 더 크면 그 대역이 내 귀에서 평균보다 강한 것 → 줄임, 작으면 올림
- 한계: ISO 226 은 정면 자유음장 기준이고 DF 는 확산음장이라 ±2dB 정도 오차가 있을 수 있음

비교 방식 (BandStaircase): 테스트 레벨 x 를 3 → 2 → 1 dB 간격으로 움직이며 같은 크기가 되는 점을 찾음.
- '높은 소리가 더 큼' → 같은 점은 x 아래 → x 를 내림 / '낮은 소리가 더 큼' → 올림
- 지금까지의 답으로 같은 점이 있을 구간 [L, H] 를 좁히고, 구간 안에 1dB 이상 움직일 곳이 없으면 끝 (결과 = 구간 가운데)
- '비슷해요' = 지금 값으로 끝, '여기서 확정'도 지원

PairedBandStaircase (개인화가 쓰는 것): 위(+3)·아래(-3)에서 출발하는 BandStaircase 두 개를 무작위로 번갈아 물음.
- 결과 = 두 결과의 평균 → 시작점에 끌려가는 쏠림과 실수 한 번의 영향이 반으로
- 어느 쪽 차례인지 모르게 섞어서, 앞 답을 기억해 맞추는 것도 막음

순서 (pair_signal test_first): 두 소리를 이어 들으면 순서만으로 한쪽을 더 크게 듣는 경향(시간 순서 오차)이 있어서
비교마다 기준·테스트 순서를 무작위로 바꿈 → 바퀴 평균에서 상쇄. 사용자는 앞·뒤가 아니라 '낮은 소리 / 높은 소리'로 답해서
(기준이 늘 더 낮음) 순서가 바뀌어도 헷갈리지 않음 (반복 재생이라 '앞'이 어느 쪽인지도 애매했음)

소리 모양: 한쪽 = 짧은 노이즈 3번 (통통통) — 한 덩어리로 길게 낼 때보다 크기 판단이 쉽고 귀가 적응해 작게 느끼는 것도 줄어듦.
두 소리 사이는 조금, 쌍과 쌍 사이는 길게 쉬어서 '한 쌍'이 분명히 묶여 들리게.
"""
from __future__ import annotations

import random

import numpy as np

from .filters import Biquad
from .fr import GRID

SR = 48000
REF_FC = 1000.0
REF_BELOW_LISTEN_DB = 15.0      # 기준 노이즈 레벨 = 청취 레벨 - 15 dB SPL (1/3옥타브 하나라 전체보다 작게)
REF_DBFS = -30.0                # 기준 노이즈 디지털 RMS
TONE_S = 0.45                   # 좌우 확인(pulse_signal)용 한 토막
PULSE_S, PULSE_GAP_S, PULSES = 0.15, 0.06, 3      # 크기 비교: 한쪽 = 0.15초 × 3번 (사이 0.06초)
GAP_S, TAIL_S = 0.35, 0.85      # 두 소리 사이 / 쌍과 쌍 사이
RAMP_S = 0.02

# ---------- ISO 226:2003 (로그 주파수로 보간) ----------
from ..audio.loudness import ISO_F, ISO_AF, ISO_LU, ISO_TF  # noqa: E402


def _iso(f: float) -> tuple[float, float, float]:
    lf = np.log10(np.clip(f, ISO_F[0], ISO_F[-1]))
    lx = np.log10(ISO_F)
    return (float(np.interp(lf, lx, ISO_AF)), float(np.interp(lf, lx, ISO_LU)), float(np.interp(lf, lx, ISO_TF)))


def phon_at(f: float, spl: float) -> float:
    af, lu, tf = _iso(f)
    a = (0.4 * 10 ** ((spl + lu) / 10 - 9)) ** af
    b = (0.4 * 10 ** ((tf + lu) / 10 - 9)) ** af
    return float(40 * np.log10(max(a - b + 0.005135, 1e-12)) + 94)


def spl_for_phon(f: float, phon: float) -> float:
    af, lu, tf = _iso(f)
    A = 4.47e-3 * (10 ** (0.025 * phon) - 1.15) + (0.4 * 10 ** ((tf + lu) / 10 - 9)) ** af
    return float(10 / af * np.log10(A) - lu + 94)


# ---------- 곡선 → 밴드 레벨 ----------
def band_mean_db(curve: np.ndarray, fc: float) -> float:
    """곡선(dB, GRID)의 1/3옥타브 파워 평균."""
    m = (GRID >= fc / 2 ** (1 / 6)) & (GRID <= fc * 2 ** (1 / 6))
    return float(10 * np.log10(np.mean(10 ** (curve[m] / 10))))


def predicted_offset_db(field_curve: np.ndarray, test_fc: float, ref_spl: float, ref_fc: float = REF_FC) -> float:
    """
    테스트 노이즈를 기준 노이즈보다 몇 dB 크게(디지털) 틀어야 평균적인 귀에 똑같이 크게 들리는지.
    field_curve: EQ 를 거친 소리의 음장 기준 레벨 곡선 (보정 결과 - DF), 상대값.
    """
    e_ref, e_test = band_mean_db(field_curve, ref_fc), band_mean_db(field_curve, test_fc)
    p = phon_at(ref_fc, ref_spl)
    lt = spl_for_phon(test_fc, p)
    return (lt - ref_spl) - (e_test - e_ref)


def filter_gain_for(step_kind: str, fc: float, q: float, test_fc: float, x_db: float,
                    lim: tuple[float, float] = (-12.0, 12.0)) -> float:
    """밴드에서 x_db 만큼 바뀌게 하는 필터 게인 (셸프는 밴드에서 일부만 걸려서 더 커짐)."""
    from .filters import chain_response_db

    def band(g):
        return band_mean_db(chain_response_db([Biquad(step_kind, fc, g, q)], GRID), test_fc)

    lo, hi = lim
    if x_db >= band(hi):
        return hi
    if x_db <= band(lo):
        return lo
    for _ in range(40):
        mid = (lo + hi) / 2
        if band(mid) < x_db:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


# ---------- 신호 ----------
_noise_cache: dict[float, np.ndarray] = {}


def band_noise(fc: float, dur: float = TONE_S) -> np.ndarray:
    """1/3옥타브 고정 노이즈 한 토막 (RMS 1, 양끝 램프). 같은 주파수·길이면 항상 같은 소리."""
    key = (float(fc), float(dur))
    if key in _noise_cache:
        return _noise_cache[key]
    n = int(SR * dur)
    r = np.random.default_rng(int(fc))
    f = np.fft.rfftfreq(n, 1 / SR)
    lo, hi = fc / 2 ** (1 / 6), fc * 2 ** (1 / 6)
    edge = 2 ** (1 / 24)
    mag = np.clip(np.minimum((f - lo / edge) / (lo - lo / edge), (hi * edge - f) / (hi * edge - hi)), 0, 1)
    mag = 0.5 - 0.5 * np.cos(np.pi * mag)
    x = np.fft.irfft(mag * np.exp(1j * r.uniform(0, 2 * np.pi, len(f))), n)
    k = int(SR * RAMP_S)
    ramp = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, k))
    x[:k] *= ramp
    x[-k:] *= ramp[::-1]
    x /= np.sqrt(np.mean(x ** 2)) + 1e-12          # 램프까지 포함해서 RMS 1 → 밴드끼리 정확히 같은 레벨
    _noise_cache[key] = x
    return x


def pulses(fc: float) -> np.ndarray:
    """크기 비교 한쪽: 짧은 노이즈 PULSES 번 (RMS 1 토막, 사이 쉼)."""
    b = band_noise(fc, PULSE_S)
    gap = np.zeros(int(SR * PULSE_GAP_S))
    parts = []
    for i in range(PULSES):
        parts.append(b)
        if i < PULSES - 1:
            parts.append(gap)
    return np.concatenate(parts)


def side_len() -> int:
    """pair_signal 에서 한쪽(통통통) 길이 (샘플)."""
    return len(pulses(REF_FC))


def second_start() -> int:
    """pair_signal 에서 두 번째 소리가 시작하는 샘플."""
    return side_len() + int(SR * GAP_S)


def pair_signal(test_fc: float, test_db: float, ref_fc: float = REF_FC, ref_dbfs: float = REF_DBFS,
                test_first: bool = False) -> np.ndarray:
    """[기준 통통통][쉼][테스트 통통통][긴 쉼] 한 주기 (스테레오). 루프되면 계속 번갈아 들림.
    test_first 면 [테스트][쉼][기준][긴 쉼]."""
    g_ref = 10 ** (ref_dbfs / 20)
    g_test = 10 ** ((ref_dbfs + test_db) / 20)
    a, b = pulses(ref_fc) * g_ref, pulses(test_fc) * g_test
    if test_first:
        a, b = b, a
    parts = [a, np.zeros(int(SR * GAP_S)), b, np.zeros(int(SR * TAIL_S))]
    x = np.concatenate(parts).astype(np.float32)
    return np.stack([x, x], axis=1)


def pulse_signal(fc: float, level_dbfs: float, gap_s: float = 0.25) -> np.ndarray:
    """같은 대역 노이즈를 [소리][쉼] 으로 반복 (모노 → 양쪽 똑같이). 좌우 정위(밸런스·씰 쏠림) 확인용."""
    g = 10 ** (level_dbfs / 20)
    x = np.concatenate([band_noise(fc) * g, np.zeros(int(SR * gap_s))]).astype(np.float32)
    return np.stack([x, x], axis=1)


# ---------- 계단 ----------
class BandStaircase:
    """테스트 노이즈 레벨 x(dB, 예측값 기준)를 움직이며 '같은 크기'가 되는 점을 찾음."""

    STEPS = (3.0, 2.0, 1.0)

    def __init__(self, lo: float = -9.0, hi: float = 9.0, start: float = 0.0, max_rounds: int = 14,
                 steps: tuple = STEPS, recheck_same: bool = True):
        self.STEPS = tuple(float(v) for v in steps)
        self.lo, self.hi = float(lo), float(hi)
        self.x = min(max(float(start), self.lo), self.hi)
        self.start = self.x
        # 무작위 위치(2바퀴)에서 시작했는데 첫 답이 '비슷해요'면 그 값을 바로 정답으로 받지 않고 반대쪽에서 한 번 더 물음.
        # (예전: +2 에서 시작해 '비슷해요'만 눌러도 +2 가 결과 → 1바퀴 0 과 평균해 +1 → 초고역 필터 +2dB)
        self._same_at: float | None = None
        self.recheck_same = recheck_same        # False = 첫 '비슷해요'도 그대로 (짝 계단이 반대쪽을 맡을 때)
        self.L, self.H = None, None          # 같은 점이 x 보다 위(L) / 아래(H) 라고 확인된 값
        self.max_rounds = max_rounds
        self.rounds = 0
        self.step = self.STEPS[0]
        self.done = False
        self._final: float | None = None
        self.history: list[tuple[float, str]] = []
        self._snapshots: list[tuple] = []

    # UI 호환 (A/B 계단과 같은 이름)
    @property
    def current(self) -> float:
        return self.x

    def _state(self):
        return (self.x, self.L, self.H, self.rounds, self.step, self.done, self._final, self._same_at)

    def _next(self, d: int) -> float | None:
        for s in self.STEPS:
            n = self.x + d * s
            if not (self.lo - 1e-9 <= n <= self.hi + 1e-9):
                continue
            if self.L is not None and n <= self.L + 1e-9:
                continue
            if self.H is not None and n >= self.H - 1e-9:
                continue
            return s
        return None

    def choose(self, which: str):
        """which: 'high' (테스트가 더 큼) | 'low' (기준이 더 큼) | 'same'"""
        if self.done:
            return
        self._snapshots.append(self._state())
        self.history.append((self.x, which))
        self.rounds += 1
        if which == "same":
            mirror = round(-self.start, 3)
            if (self.recheck_same and self.rounds == 1 and abs(self.start) > 1e-9 and self._same_at is None
                    and self.lo - 1e-9 <= mirror <= self.hi + 1e-9):
                self._same_at = self.x                 # 반대쪽에서 한 번 더
                self.x = mirror
                return
            if self._same_at is not None and self.rounds == 2:
                self._final = (self._same_at + self.x) / 2   # 양쪽 다 '비슷해요' → 구분이 안 됨 → 가운데
            else:
                self._final = self.x
            self.done = True
            return
        d = -1 if which == "high" else 1
        if d < 0:
            self.H = self.x if self.H is None else min(self.H, self.x)
        else:
            self.L = self.x if self.L is None else max(self.L, self.x)
        s = self._next(d)
        if s is None or self.rounds >= self.max_rounds:
            self.done = True
            if self.L is not None and self.H is not None:
                self._final = (self.L + self.H) / 2
            else:
                self._final = self.x               # 범위 끝까지 갔음
            return
        self.step = s
        self.x = round(self.x + d * s, 3)

    def finish(self):
        if not self.done:
            self._snapshots.append(self._state())
            self.history.append((self.x, "confirm"))
            self._final = self.x
            self.done = True

    def can_undo(self) -> bool:
        return bool(self._snapshots)

    def undo(self) -> bool:
        if not self._snapshots:
            return False
        self.x, self.L, self.H, self.rounds, self.step, self.done, self._final, self._same_at = self._snapshots.pop()
        self.history.pop()
        return True

    @property
    def result(self) -> float:
        v = self.x if self._final is None else self._final
        return round(v * 2) / 2


class PairedBandStaircase:
    """
    위·아래에서 출발하는 BandStaircase 두 개를 무작위로 번갈아 (UI 는 BandStaircase 처럼 씀).
    결과 = 두 결과의 평균 (0.5dB 단위). 한쪽이 끝나면 남은 쪽만 물음.
    """

    SPREAD = 2.0          # 두 계단의 시작점 = start ± SPREAD
    STEPS_DEFAULT = (2.0,)  # 계단 하나는 2dB 간격으로 성기게 → 둘의 평균이 0.5dB 단위
    # (시뮬레이션: 3→2→1dB 두 계단과 정확도는 거의 같고 비교 수는 1.5배쯤, 하나만 쓸 때보다 오차 약 20% 줄어듦)

    def __init__(self, lo: float = -9.0, hi: float = 9.0, start: float = 0.0, steps: tuple = STEPS_DEFAULT,
                 spread: float = SPREAD, max_rounds: int = 10, rng: random.Random | None = None):
        self.lo, self.hi = float(lo), float(hi)
        self.start = min(max(float(start), self.lo), self.hi)
        self._rng = rng or random.Random()
        self.tracks = [BandStaircase(lo, hi, start=min(max(self.start + d * spread, lo), hi), max_rounds=max_rounds,
                                     steps=steps, recheck_same=False) for d in (1, -1)]
        self.order: list[int] = []            # 답한 계단 번호 (되돌리기용, -1 = 확정)
        self._finished: list[list[int]] = []  # 확정할 때 끝낸 계단들
        self._forced_done = False
        self.cur = self._rng.randrange(2)
        self.STEPS = self.tracks[0].STEPS

    # ---- BandStaircase 와 같은 이름 ----
    @property
    def active(self) -> BandStaircase:
        return self.tracks[self.cur]

    @property
    def x(self) -> float:
        return self.active.x

    current = x

    @property
    def step(self) -> float:
        return self.active.step

    @property
    def rounds(self) -> int:
        return sum(1 for i in self.order if i >= 0)

    @property
    def done(self) -> bool:
        return self._forced_done or all(t.done for t in self.tracks)

    @done.setter
    def done(self, v: bool):                  # '건너뛰기'가 진행 중 표시를 끄려고 씀
        self._forced_done = bool(v)

    @property
    def history(self) -> list:
        return [h for t in self.tracks for h in t.history]

    def _pick_next(self):
        left = [i for i, t in enumerate(self.tracks) if not t.done]
        if left:
            self.cur = self._rng.choice(left)

    def choose(self, which: str):
        if self.done:
            return
        self.order.append(self.cur)
        self.active.choose(which)
        self._pick_next()

    def finish(self):
        """'여기서 확정': 두 계단 모두 지금 값으로."""
        open_ = [i for i, t in enumerate(self.tracks) if not t.done]
        for i in open_:
            self.tracks[i].finish()
        self._finished.append(open_)
        self.order.append(-1)                 # -1 = 확정 (되돌리면 확정만 풀림)

    def can_undo(self) -> bool:
        return bool(self.order)

    def undo(self) -> bool:
        if not self.order:
            return False
        i = self.order.pop()
        if i < 0:
            open_ = self._finished.pop()
            for j in open_:
                self.tracks[j].undo()
            if open_:
                self.cur = open_[0]
        else:
            self.tracks[i].undo()
            self.cur = i
        self._forced_done = False
        return True

    @property
    def result(self) -> float:
        v = (self.tracks[0].result + self.tracks[1].result) / 2
        return round(v * 2) / 2

    SHAKY_DB = 2.0        # 위·아래에서 출발한 두 계단 결과가 이만큼 넘게 다르면 '흔들림' (한 바퀴 안에서 대답이 오락가락)

    @property
    def shaky(self) -> bool:
        """한 바퀴 안에서 대답이 흔들렸는지: 두 계단이 각자 끝났는데 결과가 SHAKY_DB 넘게 다름.
        '여기서 확정'으로 끝냈으면 사용자가 확신한 거라 아님."""
        if self._forced_done or any(i < 0 for i in self.order) or not all(t.done for t in self.tracks):
            return False
        return abs(self.tracks[0].result - self.tracks[1].result) > self.SHAKY_DB + 1e-9
