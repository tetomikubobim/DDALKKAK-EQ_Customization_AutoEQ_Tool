"""
개인화 플랫 보정 (신호 듣고 A/B 선택).

각 단계마다 필터 1개의 게인을 '어느 쪽이 더 자연스러운가' A/B 선택으로 찾는다.
현재값 vs 이웃(간격 3 → 2 → 1 dB) 비교, 매번 A/B 순서는 무작위.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import random

import numpy as np

from .filters import Biquad
from .targets import AIR_FC, AIR_Q


@dataclass(frozen=True)
class CalStep:
    key: str
    title: str
    signal: str          # assets/signals/<signal>.wav (A/B 단계용. 대역 노이즈 단계는 "" — 합성 노이즈만 씀)
    kind: str
    fc: float
    q: float
    lo: float            # 기본 범위
    hi: float
    hint: str
    dest: str = "ear"    # "bass" | "treble" (타겟 선호도 조정) | "ear" (고역 피크)
    match: object = False   # A/B 음량: "equal" = 등청감 맞춤, False = 같은 게인
    free: bool = False      # True = 고정 범위 그대로 (연구 범위로 좁히지 않음)
    music: bool = False     # True = '내 음악으로' 체크 시 사용자 음악으로 비교
    band: float = 0.0       # > 0 이면 대역 노이즈 크기 비교 방식 (테스트 밴드 중심 주파수, bandmatch.py)
    ref: float = 1000.0     # 크기 비교의 기준 밴드
    steps: tuple = (3.0, 2.0, 1.0)   # A/B 계단 간격
    research: bool = False  # True = 범위를 기본 범위 ∩ 연구 범위(DF 대비)로
    moa_bass_ref: bool = False  # True = 크기 비교 기준을 '타겟 기본 저음'일 때로 (저음 셸프 꼬리 상쇄)
    rough: bool = False     # True = 러프하게: 큰 간격(steps) 계단, 결과 1dB 단위 (2바퀴는 다른 단계처럼 함)
    movable: bool = False   # True = 공진 위치 찾기(스윕)로 중심 주파수를 옮길 수 있음
    optional: bool = False  # True = 조건이 맞을 때만 하는 단계 (지금은 'AutoEQ 컷 되돌리기'만 — EarOffsets.fill 참고)


# 개인화 단계 (물리: 내 귀 vs 더미 귀)
# - 3.5k(이어 게인)·6k·8k·10k·초고역: 삽입 깊이·얹은 위치에 따라 사람마다 다른 외이도 공진 구간.
#   합성 신호로 '자연스러움'을 고르는 건 구분이 안 돼서 대역 노이즈 크기 비교로 찾음 (bandmatch.py)
# - 초고역: HSC 12kHz. 고정 범위 -4~+4, 크기 비교 기준 8kHz
# 개인화는 고정 범위 + 이웃 차이 제한 (내 귀 보정이라 연구 범위로 좁히지 않음)
# 취향(저음·고음)은 취향 탭: 프리셋 값 중에서 A/B → 가장 가까운 프리셋(MoA 평균·C1~C4)으로

def _hz(f: float) -> str:
    return f"{f / 1000:g}kHz" if f >= 1000 else f"{f:g}Hz"


def band_hint(band: float, ref: float = 1000.0, fixed_order: bool = False) -> str:
    """크기 비교 단계 안내. 보통은 기준이 늘 더 낮은 소리 — 순서는 비교마다 바뀌지만 높낮이로 답함.
    fixed_order(초고역): 둘 다 너무 높아 높낮이 구분이 어려워서 기준이 늘 앞, '앞/뒤'로 답함."""
    if fixed_order:
        lead = (f"좁은 대역 노이즈 두 개가 번갈아 나와요 — 앞 소리는 늘 기준({_hz(ref)}), 뒤 소리는 {_hz(band)}. "
                "둘 다 아주 높은 소리라 높낮이 대신 앞·뒤로 골라요. ")
    else:
        lead = (f"좁은 대역 노이즈 두 개가 번갈아 나와요 — 낮은 소리는 기준({_hz(ref)}), 높은 소리는 {_hz(band)} "
                "(어느 쪽이 먼저 나오는지는 상관없어요). ")
    s = (lead +
         "음높이·음색은 신경 쓰지 말고 어느 쪽이 더 크게 들리는지만 고르세요. "
         "평균적인 귀라면 타겟대로 들릴 때 똑같이 크게 들리도록 맞춰 둔 소리예요")
    if ref != 1000:
        s += f". {_hz(ref)} 는 앞 단계에서 내 귀에 맞춘 대역이에요"
    return s

# 이웃 단계 차이 제한: 붙어 있는 피크 단계가 서로 반대로 크게 엇갈리면(예: 6k +3 / 8k -4) 가운데만 좁게 파이고
# 양옆이 솟음 — 크기 비교 오차(±2dB)가 우연히 엇갈린 경우가 많아서 차이를 이만큼으로 묶음 (같은 방향이면 영향 없음)
NEIGHBOR_CHAIN = ("3.5k", "6k", "8k", "10k")
NEIGHBOR_MAX_DIFF_DB = 6.0
AIR_BOOST_MAX_DB = 4.0       # 초고역 단계 올리는 쪽 상한
AIR_PREAMP_NOTE_DB = 2.0     # 이보다 많이 올리면 '프리앰프가 낮아져요' 안내

CAL_STEPS: list[CalStep] = [
    # 개인화 = 내 귀가 더미(5128)와 다른 부분만. 전부 대역 노이즈 크기 비교
    # 이어 게인 3.5kHz: 외이도·귓바퀴 공진 대역 (2.5~5kHz) — 사람마다, 헤드폰은 얹은 위치·이어폰은 삽입 깊이마다 다름.
    # 측정 골을 과보정한 경우(예: 온이어 헤드폰)를 귀로 되돌리는 게 주 용도라 깎는 쪽을 넓게. 기준 1kHz.
    # 스윕으로 위치 옮기기는 안 함 (귀가 가장 예민한 대역이라 '튄다' 거짓 표시가 늘어남)
    CalStep("3.5k", "이어 게인 3.5kHz", "", "PK", 3500, 1.4, -6, 3, band_hint(3500), band=3500),
    # 고역 피크: 크기 비교 기준 자체에 ±2dB 오차가 있어서 범위를 좁게
    CalStep("6k", "고역 피크 6kHz", "", "PK", 6000, 2.5, -6, 3, band_hint(6000), band=6000, movable=True),
    CalStep("8k", "고역 피크 8kHz", "", "PK", 8000, 2.5, -6, 3, band_hint(8000), band=8000, movable=True),
    CalStep("10k", "고역 피크 10kHz", "", "PK", 10000, 2.0, -6, 3, band_hint(10000), band=10000, movable=True),
    # 초고역: 셸프라 15~20k 전체에 걸림. 지금 낀 리시버 + 지금 EQ 로 듣고 고르므로, AutoEQ(8k 까지)가 못 채운
    # 리시버 롤오프도 같이 채움 → 올리는 쪽 +4 까지 (그 이상은 프리앰프 손해·드라이버 왜곡·청력 편차가 큼).
    # 정밀하게 맞출 근거가 약한 구간이라 러프하게 (2dB 간격, 1dB 단위). 착용마다 흔들림이 커서 2바퀴(다시 끼우고 평균)는 함
    # AutoEQ 컷 되돌리기: 스윕으로 피크 단계가 옮겨가서(예: 측정 8.2k → 내 귀 7k) 원래 측정 피크 자리의
    # AutoEQ 컷이 내 귀에선 필요 이상으로 깎는 경우. 그 컷과 같은 fc·Q 로 올리기만, 최대 = 컷 크기 (= AutoEQ 를 끈 상태까지)
    # → 새 피크는 못 만듦. 해당 없으면 건너뜀. 실제 fc·Q·상한은 EarOffsets.fill (state.refresh_fill 이 기기 보정에서 찾음)
    CalStep("fill", "AutoEQ 컷 되돌리기", "", "PK", 8000, 2.5, 0, 0, band_hint(8000), band=8000, optional=True),
    CalStep("air", "초고역 (12kHz~)", "", "HSC", AIR_FC, AIR_Q, -4, AIR_BOOST_MAX_DB, band_hint(12500, 8000, fixed_order=True), free=True,
            band=12500, ref=8000, steps=(2.0,), rough=True),
]

EAR_STEPS = [st for st in CAL_STEPS if st.dest == "ear"]


def limit_to_neighbors(key: str, value: float, gains: dict) -> float:
    """이 단계 값을 이웃 단계(NEIGHBOR_CHAIN 에서 바로 옆) 값 ± NEIGHBOR_MAX_DIFF_DB 안으로. 이웃이 없으면 0 기준."""
    if key not in NEIGHBOR_CHAIN:
        return value
    i = NEIGHBOR_CHAIN.index(key)
    for j in (i - 1, i + 1):
        if 0 <= j < len(NEIGHBOR_CHAIN):
            n = gains.get(NEIGHBOR_CHAIN[j], 0.0)
            value = min(max(value, n - NEIGHBOR_MAX_DIFF_DB), n + NEIGHBOR_MAX_DIFF_DB)
    return value



class Staircase:
    """
    '현재값 vs 이웃' A/B 를 반복해서 최적점을 찾는다. 간격 3 → 2 → 1 dB.

    - 첫 판: 현재값(보통 0) vs +3. 0 이 이기면 0 vs -3 으로 방향을 확인
    - 이웃이 이기면 그쪽으로 이동하고 같은 간격으로 한 칸 더
    - 현재값이 이기면 반대쪽을 확인
    - '차이 없음' = 두 값의 중간으로 이동하고 간격을 한 단계 줄임
    - 매 비교의 중간점으로 최적점 구간 [L, H] 를 좁히고, 이미 진 쪽(구간 밖) 값은 다시 안 씀
    - 범위(lo~hi) 안에서 구간 안에 이웃이 하나도 없으면 끝. '여기서 확정'으로 언제든 끝낼 수 있음
    """

    STEPS = (3.0, 2.0, 1.0)

    def __init__(self, lo: float, hi: float, start: float = 0.0, steps: tuple = STEPS,
                 max_rounds: int = 14, rng: random.Random | None = None):
        self.lo, self.hi = float(lo), float(hi)
        self.x = min(max(float(start), self.lo), self.hi)
        self.steps = tuple(float(v) for v in steps)
        self.s_max = self.steps[0]          # 지금 쓸 수 있는 가장 큰 간격
        self.L, self.H = self.lo, self.hi   # 최적점이 있을 구간
        self.d = 1                          # 다음에 확인할 방향 (+1 = 위)
        self.max_rounds = max_rounds
        self.rounds = 0
        self.history: list[tuple[float, float, str]] = []
        self._snapshots: list[tuple] = []
        self._rng = rng or random.Random()
        self.done = False
        self.neighbor = self.x
        self.pair = (self.x, self.x)
        self._make_pair()

    # ---------- 내부 ----------
    def _ok(self, n: float) -> bool:
        e = 1e-9
        return self.lo - e <= n <= self.hi + e and self.L - e <= n <= self.H + e

    def _find(self, d: int) -> float | None:
        for s in self.steps:
            if s > self.s_max + 1e-9:
                continue
            n = self.x + d * s
            if self._ok(n):
                return s
        return None

    def _make_pair(self):
        if self.rounds >= self.max_rounds:
            self.done = True
        if not self.done:
            s = self._find(self.d)
            if s is None:
                self.d = -self.d
                s = self._find(self.d)
            if s is None:
                self.done = True
        if self.done:
            self.neighbor = self.x
            self.pair = (self.x, self.x)
            return
        self.step = s
        self.neighbor = round(self.x + self.d * s, 3)
        a, b = self.x, self.neighbor
        self.pair = (a, b) if self._rng.random() < 0.5 else (b, a)

    def _state(self):
        return (self.x, self.s_max, self.L, self.H, self.d, self.rounds, self.pair, self.neighbor,
                getattr(self, "step", self.steps[0]), self.done)

    # ---------- 공개 ----------
    step: float = 3.0     # 지금 비교의 간격 (A/B 차이)

    @property
    def value_a(self) -> float:
        return self.pair[0]

    @property
    def value_b(self) -> float:
        return self.pair[1]

    @property
    def current(self) -> float:
        return self.x

    def choose(self, which: str):
        """which: 'A' | 'B' | 'same'"""
        if self.done:
            return
        self._snapshots.append(self._state())
        self.history.append((self.pair[0], self.pair[1], which))
        self.rounds += 1
        x, n, s = self.x, self.neighbor, self.step
        mid = (x + n) / 2
        if which == "same":
            # 둘 다 비슷 = 최적점이 중간 근처
            self.x = round(mid, 3)
            self.L = max(self.L, mid - s / 2)
            self.H = min(self.H, mid + s / 2)
            smaller = [v for v in self.steps if v < s - 1e-9]
            if not smaller:
                self.done = True
            else:
                self.s_max = smaller[0]
        else:
            picked = self.pair[0] if which == "A" else self.pair[1]
            if abs(picked - n) < 1e-9:          # 이웃이 이김 → 이동, 같은 방향 계속
                if self.d > 0:
                    self.L = max(self.L, mid)
                else:
                    self.H = min(self.H, mid)
                self.x = n
            else:                               # 현재값이 이김 → 반대쪽 확인
                if self.d > 0:
                    self.H = min(self.H, mid)
                else:
                    self.L = max(self.L, mid)
                self.d = -self.d
        self._make_pair()

    def finish(self):
        """'여기서 확정': 지금 값으로 끝."""
        if not self.done:
            self._snapshots.append(self._state())
            self.history.append((self.x, self.x, "confirm"))
            self.done = True

    def can_undo(self) -> bool:
        return bool(self._snapshots)

    def undo(self) -> bool:
        """직전 선택 취소. 같은 A/B 쌍으로 되돌아감."""
        if not self._snapshots:
            return False
        (self.x, self.s_max, self.L, self.H, self.d, self.rounds, self.pair, self.neighbor,
         self.step, self.done) = self._snapshots.pop()
        self.history.pop()
        return True

    @property
    def result(self) -> float:
        return round(self.x, 1)


class BracketLadder:
    """
    취향(프리셋 값 사다리) 비교: 처음에 '시작값 vs 위', '시작값 vs 아래'를 둘 다 듣고(순서 무작위) 방향을 정한 뒤,
    그쪽으로만 Staircase 를 이어 감. 값은 사다리 칸 번호(0 ~ n-1, 중간값은 .5).
    (예전: 첫 비교가 늘 '평균 vs 위'뿐 → '차이 없음'이면 아래는 들어 보지도 않고 평균과 위의 중간으로 끝나서 위로 치우침)

    첫 두 비교 결과 → 다음
      위 좋음 + 아래 아님   → 위로 계속          아래 좋음 + 위 아님 → 아래로 계속
      위 차이없음 + 아래 평균 → 평균과 위의 중간   아래 차이없음 + 위 평균 → 평균과 아래의 중간
      그 밖 (둘 다 평균 / 둘 다 차이없음 / 둘 다 이웃이 좋음 = 모순) → 시작값 그대로
    Staircase 와 같은 이름(pair, value_a/b, rounds, choose, finish, undo, can_undo, done, result)이라 화면은 그대로 씀.
    """

    def __init__(self, n_levels: int, start: int, rng: random.Random | None = None):
        self.n = int(n_levels)
        self.start = int(min(max(start, 0), self.n - 1))
        self._rng = rng or random.Random()
        sides = [d for d in (1, -1) if 0 <= self.start + d < self.n]
        self._rng.shuffle(sides)
        self._sides = sides                  # 아직 비교할 방향들 (앞에서부터)
        self.outcome: dict[int, str] = {}    # 방향 → 'nb'(이웃이 좋음) / 'avg'(시작값이 좋음) / 'same'
        self.inner: Staircase | None = None
        self._final: float | None = None
        self.done = False
        self.rounds = 0
        self._pair = (float(self.start), float(self.start))
        self._snapshots: list[tuple] = []
        self.history: list[tuple] = []
        if not sides:
            self._final, self.done = float(self.start), True
        else:
            self._make_pair()

    # ----- 쌍 -----
    def _make_pair(self):
        a, b = float(self.start), float(self.start + self._sides[0])
        self._pair = (a, b) if self._rng.random() < 0.5 else (b, a)

    @property
    def pair(self) -> tuple:
        return self.inner.pair if self.inner is not None else self._pair

    @pair.setter
    def pair(self, v):
        if self.inner is not None:
            self.inner.pair = v
        else:
            self._pair = tuple(v)

    @property
    def value_a(self) -> float:
        return self.pair[0]

    @property
    def value_b(self) -> float:
        return self.pair[1]

    @property
    def x(self) -> float:
        if self.inner is not None:
            return self.inner.x
        return float(self.start) if self._final is None else self._final

    current = x

    # ----- 선택 -----
    def _state(self):
        return (list(self._sides), dict(self.outcome), self._final, self.done, self.rounds, self._pair)

    def choose(self, which: str):
        """which: 'A' | 'B' | 'same'"""
        if self.done:
            return
        if self.inner is not None:
            self.inner.choose(which)
            self.rounds += 1
            self.done = self.inner.done
            return
        self._snapshots.append(self._state())
        self.history.append((self._pair[0], self._pair[1], which))
        self.rounds += 1
        side = self._sides.pop(0)
        if which == "same":
            self.outcome[side] = "same"
        else:
            picked = self._pair[0] if which == "A" else self._pair[1]
            self.outcome[side] = "nb" if abs(picked - self.start) > 1e-9 else "avg"
        if self._sides:
            self._make_pair()
            return
        self._decide()

    def _decide(self):
        up, down = self.outcome.get(1, "none"), self.outcome.get(-1, "none")  # 끝이라 비교 못 한 쪽은 근거 없음
        s = self.start
        if up == "nb" and down != "nb":
            self._go(+1)
        elif down == "nb" and up != "nb":
            self._go(-1)
        elif up == "same" and down == "avg":
            self._final, self.done = s + 0.5, True
        elif down == "same" and up == "avg":
            self._final, self.done = s - 0.5, True
        else:
            self._final, self.done = float(s), True

    def _go(self, d: int):
        """이웃이 이긴 쪽으로: 이웃에서 시작해 같은 방향으로 계속 (시작값 쪽은 이미 졌으니 다시 안 씀)."""
        sc = Staircase(0, self.n - 1, start=self.start + d, steps=(1.0,), rng=self._rng)
        if d > 0:
            sc.L = self.start + 0.5
        else:
            sc.H = self.start - 0.5
        sc.d = d
        sc._make_pair()
        self.inner = sc
        self.done = sc.done

    def finish(self):
        """'여기서 확정': 지금 값으로 끝."""
        if self.done:
            return
        if self.inner is not None:
            self.inner.finish()
        else:
            self._snapshots.append(self._state())
            self.history.append((self.start, self.start, "confirm"))
            self._final = float(self.start)
        self.done = True

    def can_undo(self) -> bool:
        return (self.inner is not None and self.inner.can_undo()) or bool(self._snapshots)

    def undo(self) -> bool:
        if self.inner is not None:
            if self.inner.can_undo():
                self.inner.undo()
                self.rounds -= 1
                self.done = self.inner.done
                return True
            self.inner = None                  # 방향을 정한 직후 → 첫 단계 마지막 비교로
        if not self._snapshots:
            return False
        self._sides, self.outcome, self._final, self.done, self.rounds, self._pair = self._snapshots.pop()
        self.history.pop()
        return True

    @property
    def result(self) -> float:
        return round(self.x, 1)


# 고역 피크 단계는 필터가 서로 겹쳐서, 같은 방향으로 고르면 합계가 크게 쌓인다.
# - 올리는 쪽: 고음 셸프(타겟 기준 조정분)까지 합쳐서 +3dB 상한 (치찰 방지).
#   고음 셸프만으로 이미 넘으면 피크가 더 보태지 못하게 함
# - 깎는 쪽: 피크 합계 -6dB 하한 (단계 하한과 같게 — 한 단계를 끝까지 깎아도 줄어들지 않게)
EAR_SUM_LIMIT_DB = 6.0          # 깎는 쪽
EAR_BOOST_LIMIT_DB = 3.0        # 올리는 쪽 (고음 셸프 포함)
HIGH_BAND = (2500.0, 14000.0)
HIGH_KEYS = ("6k", "8k", "10k")


FILL_MIN_CUT_DB = 2.0      # 이만큼 넘게 깎는 AutoEQ 필터만 되돌리기 후보
FILL_MAX_DB = 6.0          # 되돌리기 상한의 상한
FILL_MIN_OCT = 0.15        # 옮긴 피크와 AutoEQ 컷이 이보다 가까우면 같은 곳 (되돌릴 것 없음)
FILL_BAND = (4000.0, 13000.0)   # 스윕 대역 안의 컷만


def fill_candidate(moved: list[float], positions: list[float], device_fit: list[Biquad],
                   max_oct: float = 0.4) -> tuple[float, float, float] | None:
    """
    스윕으로 옮긴 피크 위치들 + 지금 피크 단계 위치(옮긴 것·안 옮긴 것 전부) + 기기 보정 → 되돌리기 후보 (fc, Q, 상한 dB) 또는 None.
    후보 = 옮긴 피크에서 max_oct 안에 있는, 크게 깎는 AutoEQ PK (측정 피크 자리로 봄).
    피크 단계 중 하나라도 그 컷 바로 근처(FILL_MIN_OCT 안)면 제외 — 옮긴 피크면 내 귀에도 거기 피크가 있다는 뜻이고,
    안 옮긴 단계면 그 단계가 이미 거기를 맞춤. 여러 개면 가장 많이 깎는 것 하나.
    """
    if not moved:
        return None
    best = None
    for f in device_fit:
        if not (f.enabled and f.kind == "PK" and f.gain <= -FILL_MIN_CUT_DB and FILL_BAND[0] <= f.fc <= FILL_BAND[1]):
            continue
        if min(abs(float(np.log2(m / f.fc))) for m in moved) > max_oct:
            continue
        if min(abs(float(np.log2(p / f.fc))) for p in list(positions) + list(moved)) < FILL_MIN_OCT:
            continue
        if best is None or f.gain < best.gain:
            best = f
    if best is None:
        return None
    return float(best.fc), float(best.q), round(min(-best.gain, FILL_MAX_DB), 1)


def fill_step(st: CalStep, fill: tuple[float, float, float]) -> CalStep:
    fc, q, cap = fill
    return replace(st, fc=fc, q=q, band=fc, hi=cap, title=f"AutoEQ 컷 되돌리기 {fc / 1000:.1f}kHz",
                   hint=band_hint(fc) + f". 스윕으로 피크가 옮겨가서, 여기 있던 AutoEQ 컷({-cap:+.1f}dB)이 "
                                        "내 귀에선 너무 깎는지 봐요. 올리기만 하고 최대 컷 크기까지예요")


def moved_step(st: CalStep, fc: float) -> CalStep:
    """공진 위치 찾기로 중심을 옮긴 단계 (테스트 밴드도 같이)."""
    return replace(st, fc=float(fc), band=float(fc), title=f"고역 피크 {fc / 1000:.1f}kHz", hint=band_hint(fc))


@dataclass
class EarOffsets:
    gains: dict[str, float] = field(default_factory=dict)   # step.key -> dB (사용자가 고른 값)
    fc: dict[str, float] = field(default_factory=dict)      # step.key -> 옮긴 중심 주파수 (스윕 결과)
    # 'AutoEQ 컷 되돌리기' 단계의 (fc, Q, 상한). 저장 안 함 — state.refresh_fill 이 ear.fc + 기기 보정에서 매번 다시 찾음
    fill: tuple[float, float, float] | None = None

    def active(self, st: CalStep) -> bool:
        """이 단계를 지금 할 수 있는지 (조건부 단계는 조건이 맞을 때만)."""
        return not st.optional or self.fill is not None

    def step(self, st: CalStep) -> CalStep:
        if st.optional:
            return fill_step(st, self.fill) if self.fill is not None else st
        f = self.fc.get(st.key)
        return moved_step(st, f) if f and st.movable and abs(f - st.fc) >= 1 else st

    def copy(self, gains: dict | None = None) -> "EarOffsets":
        return EarOffsets(dict(self.gains if gains is None else gains), dict(self.fc), self.fill)

    def _raw(self, keys=None, skip=()) -> list[tuple[CalStep, float]]:
        return [(self.step(st), self.gains.get(st.key, 0.0)) for st in EAR_STEPS
                if (keys is None or st.key in keys) and st.key not in skip and self.active(st)
                and abs(self.gains.get(st.key, 0.0)) >= 0.05]

    def high_scale(self, treble_rel: float = 0.0) -> float:
        """
        고역 피크 합계가 한도를 넘으면 줄이는 비율 (1 = 그대로).
        treble_rel: 고음 셸프의 타겟 기준 조정값 (올린 만큼 피크가 올릴 여유가 줄어듦)
        """
        from .fr import GRID
        from .filters import chain_response_db
        items = self._raw(HIGH_KEYS)
        if not items:
            return 1.0
        m = (GRID > HIGH_BAND[0]) & (GRID < HIGH_BAND[1])
        r = chain_response_db([Biquad(st.kind, st.fc, g, st.q) for st, g in items], GRID)[m]
        base = np.zeros_like(r)
        if abs(treble_rel) >= 0.05:
            from .targets import TREBLE_FC, TREBLE_Q
            base = chain_response_db([Biquad("HSC", TREBLE_FC, treble_rel, TREBLE_Q)], GRID)[m]
        up_lim = max(EAR_BOOST_LIMIT_DB, float(base.max()))
        for k in np.linspace(1.0, 0.0, 101):
            if float((base + k * r).max()) <= up_lim + 1e-6 and float((k * r).min()) >= -EAR_SUM_LIMIT_DB - 1e-6:
                return float(k)
        return 0.0

    def applied(self, key: str, treble_rel: float = 0.0) -> float:
        g = self.gains.get(key, 0.0)
        return g * self.high_scale(treble_rel) if key in HIGH_KEYS else g

    def filters(self, skip=(), treble_rel: float = 0.0) -> list[Biquad]:
        """skip: 빼고 싶은 단계 키. treble_rel: high_scale 참고."""
        k = self.high_scale(treble_rel)
        out = []
        for st, g in self._raw(skip=skip):
            if st.key in HIGH_KEYS and k < 1.0:
                out.append(Biquad(st.kind, st.fc, round(g * k, 1), st.q, f"개인화·{st.title} (합계 제한 ×{k:.2f})"))
            else:
                out.append(Biquad(st.kind, st.fc, round(g, 1), st.q, f"개인화·{st.title}"))
        return out

    def to_dict(self) -> dict:
        return dict(self.gains)

    @staticmethod
    def from_dict(d: dict, fc: dict | None = None) -> "EarOffsets":
        return EarOffsets({k: float(v) for k, v in d.items()}, {k: float(v) for k, v in (fc or {}).items()})


def step_filter(step: CalStep, gain: float) -> Biquad:
    return Biquad(step.kind, step.fc, gain, step.q, f"테스트·{step.title}")

