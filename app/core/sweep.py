"""
공진 위치 찾기: 사인 스윕 4k → 13k 를 3번.

- 스윕 음량은 '평균적인 귀라면 1kHz 기준과 같은 크기로 들리게' 주파수마다 미리 맞춤
  (개인화 크기 비교와 같은 계산: 지금 EQ 를 거친 5128 응답 - DF → ISO 226).
  그래서 평균 귀에는 고르게 들리고, 튀는 곳 = 내 귀의 공진.
- 대역: 4k~13k. 위치를 옮길 단계(6k·8k·10k)가 이 안에 있고, 그 아래(2~4k)는 기준 오차가 커서 거짓 표시가 늘어남.
  10k 단계가 12~13k 공진까지 따라갈 수 있게 13k 까지. 그 위 초고역은 셸프로 러프하게.
- 같은 방향(올라가기)으로 3번 → 누른 위치에서 반응 지연(0.3초 ≈ 0.03옥타브)을 빼고,
  3번 중 2번 이상 같은 곳(±0.15옥타브)을 누른 것만 진짜로 봄 (우발적인 한 번은 버림). 위치 = 중앙값.
  (예전: 올라갔다 내려오기를 한 번 → 반응 지연은 짝지어 상쇄했지만 방향이 바뀌어 헷갈렸음)
- 찾은 피크는 가까운 기존 단계(6k·8k·10k)의 중심을 옮기는 데만 씀 → 단계 수는 그대로.
- 노치(꺼지는 곳)는 표시만. IEM 8~10k 골은 삽입 깊이에 따라 움직여서 올려 채우면 위험.
"""
from __future__ import annotations

import numpy as np

SR = 48000
SWEEP_LO, SWEEP_HI = 4000.0, 13000.0
SWEEP_RATE = 0.11             # 옥타브/초 → 한 번 약 15.5초
SWEEP_S = round(float(np.log2(SWEEP_HI / SWEEP_LO)) / SWEEP_RATE, 1)
PASSES = 3                    # 몇 번 틀지
VOTE_MIN = 2                  # 몇 번 이상 같은 곳을 눌러야 인정할지
GAP_S, TAIL_S, FADE_S = 1.5, 0.5, 0.05
REACTION_S = 0.3              # 반응 지연 보정 (들은 뒤 누르기까지)
MERGE_OCT = 0.15              # 이만큼 안의 표시는 같은 곳
MAX_MOVE_OCT = 0.4            # 단계 중심을 옮길 수 있는 최대 거리 (6k → 4.5~7.9k)
MIN_SPACING_OCT = 0.2         # 옮긴 뒤 단계끼리 최소 간격 (기본 8k~10k 가 0.32옥타브)

_OCT = float(np.log2(SWEEP_HI / SWEEP_LO))
_RATE = _OCT / SWEEP_S        # 옥타브/초


def total_s() -> float:
    return PASSES * SWEEP_S + (PASSES - 1) * GAP_S + TAIL_S


def freq_at(t: float) -> tuple[int, float] | None:
    """재생 시각(초) → (회차 1~PASSES, 주파수). 쉬는 구간이면 None."""
    if t < 0:
        return None
    period = SWEEP_S + GAP_S
    k = int(t // period)
    if k >= PASSES:
        return None
    t1 = t - k * period
    if t1 >= SWEEP_S:
        return None
    return k + 1, SWEEP_LO * 2 ** (_RATE * t1)


def pass_at(t: float) -> int:
    """재생 시각 → 지금 몇 회차인지 (쉬는 구간이면 다음 회차, 끝나면 PASSES)."""
    return min(int(max(t, 0) // (SWEEP_S + GAP_S)) + 1, PASSES)


def sweep_signal(level_db_fn, sr: int = SR) -> np.ndarray:
    """
    level_db_fn(f: ndarray) -> 그 주파수 사인의 디지털 RMS(dB).
    반환: [올라가기][쉼] × PASSES (마지막은 짧은 꼬리) 스테레오 float32.
    """
    n = int(sr * SWEEP_S)
    t = np.arange(n) / sr
    k = _RATE * np.log(2)                                   # f = f0·e^(kt)
    f_up = SWEEP_LO * np.exp(k * t)
    up = np.sin(2 * np.pi * SWEEP_LO * (np.exp(k * t) - 1) / k)
    fs = np.geomspace(SWEEP_LO, SWEEP_HI, 80)
    lv = np.asarray(level_db_fn(fs), float)
    amp = np.sqrt(2) * 10 ** (np.interp(np.log(f_up), np.log(fs), lv) / 20)
    m = int(sr * FADE_S)
    ramp = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, m))
    s = up * amp
    s[:m] *= ramp
    s[-m:] *= ramp[::-1]
    gap = np.zeros(int(sr * GAP_S))
    parts = []
    for i in range(PASSES):
        parts.append(s)
        parts.append(gap if i < PASSES - 1 else np.zeros(int(sr * TAIL_S)))
    x = np.concatenate(parts).astype(np.float32)
    return np.stack([x, x], axis=1)


def estimate(marks: list[tuple[int, float]]) -> list[float]:
    """
    누른 위치들(회차, 주파수) → 공진 위치 목록 (낮은 순).
    반응 지연을 빼고(올라가는 중이라 늦게 누를수록 높게 찍힘), MERGE_OCT 안끼리 묶어서
    서로 다른 회차 VOTE_MIN 번 이상인 묶음만. 위치 = 회차별 값의 중앙값.
    """
    lag = 2 ** (_RATE * REACTION_S)
    pts = sorted((f / lag, p) for p, f in marks)
    groups: list[list[tuple[float, int]]] = []
    for f, p in pts:
        if groups and np.log2(f / groups[-1][-1][0]) <= MERGE_OCT:
            groups[-1].append((f, p))
        else:
            groups.append([(f, p)])
    out = []
    for g in groups:
        per_pass: dict[int, list[float]] = {}
        for f, p in g:
            per_pass.setdefault(p, []).append(f)
        if len(per_pass) < VOTE_MIN:
            continue
        vals = [float(np.exp(np.mean(np.log(v)))) for v in per_pass.values()]   # 한 회차에 여러 번 눌렀으면 평균
        out.append(float(np.exp(np.median(np.log(vals)))))
    return out


def assign(found: list[float], steps: list[tuple[str, float]]) -> dict[str, float]:
    """
    찾은 위치를 가까운 단계에 하나씩 배정 → {단계 키: 새 중심}. 배정 못 받은 단계는 원래 위치.
    steps: [(키, 기본 중심)] 낮은 순.
    """
    pairs = sorted((abs(np.log2(f / fc)), i, key) for i, f in enumerate(found) for key, fc in steps
                   if abs(np.log2(f / fc)) <= MAX_MOVE_OCT)
    out: dict[str, tuple[float, float]] = {}
    used = set()
    for dist, i, key in pairs:
        if key in out or i in used:
            continue
        out[key] = (round(found[i] / 50) * 50, dist)
        used.add(i)
    # 순서가 뒤바뀌거나 너무 붙으면 거리가 먼 쪽을 원래 위치로
    while True:
        cur = [(out.get(k, (fc, 0.0))[0], k) for k, fc in steps]
        bad = None
        for (fa, ka), (fb, kb) in zip(cur, cur[1:]):
            if np.log2(fb / fa) < MIN_SPACING_OCT:
                moved = [k for k in (ka, kb) if k in out]
                if not moved:
                    break
                bad = max(moved, key=lambda k: out[k][1])
                break
        if bad is None:
            dflt = dict(steps)
            return {k: v[0] for k, v in out.items() if abs(v[0] - dflt[k]) >= 50}   # 제자리면 안 옮김
        del out[bad]
