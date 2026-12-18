"""
가사 자동 싱크 (곡마다 한 번, 직접 +/− 로 맞춘 곡은 안 건드림 — 화면 쪽에서 판단).

1) 다른 가사와 비교 (consensus): 같은 곡의 다른 업로드들이 같은 줄을 몇 초에 두는지 봄.
   곡 길이가 다르거나 줄마다 밀린 정도가 들쭉날쭉한 것(다른 버전 · 편집)은 빼고, 시각까지 같은 것(베낀 것)은 하나로 셈.
   서로 다른 업로드 2개 이상이 같은 값을 가리키고 그게 과반일 때만 믿음 (LRCLIB 는 베낀 것이 많아서 서로 다른 것은 보통 2~4개).
2) 보컬로 맞추기 (vocal_offset, 스템EQ 를 켰을 때만): DdkStem 이 알려 주는 보컬 크기(50 ms 마다)에서
   노래가 시작되는 곳을 찾아 가사 줄 시작과 맞춤. 소리는 PC 밖으로 안 나감.
Qt 를 쓰지 않음.
"""
from __future__ import annotations

import statistics
from collections import Counter, defaultdict

from .lyrics import Line, norm

# ---- 다른 가사와 비교 ----
MIN_PAIRS = 5                    # 같은 줄이 이만큼은 맞아야 비교
EVEN_S = 0.3                     # 줄마다 밀린 정도가 이 안이어야 '고르게 밀림'
EVEN_SHARE = 0.8                 # 맞은 줄의 이만큼이 고르게 밀려야 함
MAX_SHIFT = 5.0                  # 이보다 크면 다른 버전
LEN_S = 3.0                      # 곡 길이가 이만큼 넘게 다르면 다른 버전
AGREE_S = 0.25                   # 가리키는 값이 ±이 안이면 같은 값
MIN_VOTES = 2                    # 서로 다른 업로드가 이만큼은 같은 값을 가리켜야 함 (그리고 과반)
MIN_FIX = 0.3                    # 이보다 작은 차이는 안 고침
MAX_UPLOADS = 10                 # 본문까지 받아 볼 업로드 수

# ---- 보컬로 맞추기 ----
STEP = 0.05
SEARCH_S = 2.5                   # 찾아보는 범위 ±
MIN_LINES = 5                    # 들은 구간에 가사 줄이 이만큼은 있어야
MIN_RANGE_DB = 12.0              # 보컬이 크고 작은 차이가 이만큼은 돼야 (보컬이 거의 없는 곡은 못 봄)
MIN_STRENGTH = 0.15              # 줄 시작마다 보컬이 커지는 정도 (0~1) 평균
MIN_LEAD = 1.25                  # 가장 좋은 값이 다른 후보보다 이만큼 배는 좋아야 (줄 간격만큼 밀린 것과 헷갈리지 않게)
GIVE_UP_S = 90.0                 # 이만큼 들어도 모르면 이 곡은 그만


# ---------------- 1) 다른 가사와 비교 ----------------
def shift(chosen: list[Line], other: list[Line]) -> float | None:
    """고른 가사가 다른 업로드보다 몇 초 늦은지 (같은 글의 k 번째끼리 짝). 고르게 밀린 게 아니면 None."""
    at = defaultdict(list)
    for x in other:
        k = norm(x.text)
        if k:
            at[k].append(x.t)
    seen, diffs = Counter(), []
    for x in chosen:
        k = norm(x.text)
        if not k:
            continue
        i, seen[k] = seen[k], seen[k] + 1
        if i < len(at[k]):
            diffs.append(x.t - at[k][i])
    if len(diffs) < MIN_PAIRS:
        return None
    m = statistics.median(diffs)
    even = [d for d in diffs if abs(d - m) <= EVEN_S]
    if len(even) < MIN_PAIRS or len(even) < EVEN_SHARE * len(diffs):
        return None
    m = statistics.median(even)
    return m if abs(m) <= MAX_SHIFT else None


def signature(lines: list[Line]) -> tuple:
    return tuple(round(x.t, 2) for x in lines if x.text)


def consensus(chosen: list[Line], uploads: list[tuple[list[Line], float]], duration: float = 0.0) -> tuple[float | None, int, int]:
    """(고칠 값, 같은 값을 가리킨 업로드 수, 비교된 업로드 수). 값 0.0 = 지금 것이 맞음, None = 모름.
    uploads = [(가사 줄, 그 업로드의 곡 길이 초 · 모르면 0)]."""
    mine, seen, shifts = signature(chosen), set(), []
    for lines, length in uploads:
        if duration > 0 and length > 0 and abs(length - duration) > LEN_S:
            continue
        sig = signature(lines)
        if not sig or sig in seen:                     # 베낀 것은 하나로
            continue
        seen.add(sig)
        s = 0.0 if sig == mine else shift(chosen, lines)
        if s is not None:
            shifts.append(s)
    if len(shifts) < MIN_VOTES:
        return None, 0, len(shifts)
    best = max(shifts, key=lambda c: (sum(1 for v in shifts if abs(v - c) <= AGREE_S), -abs(c)))
    group = [v for v in shifts if abs(v - best) <= AGREE_S]
    if len(group) < MIN_VOTES or 2 * len(group) <= len(shifts):
        return None, len(group), len(shifts)
    m = round(statistics.median(group), 1)
    return (m if abs(m) >= MIN_FIX else 0.0), len(group), len(shifts)


# ---------------- 2) 보컬로 맞추기 ----------------
def vocal_offset(lines: list[Line], heard: list[tuple[float, float]]) -> tuple[float | None, int]:
    """heard = [(들린 곡 위치 초, 보컬 dB)] → (싱크 보정 값, 판단에 쓴 줄 수). 모르면 값이 None.
    보정 값 = 줄 시각 − 그 줄을 부르기 시작한 곳 (화면의 싱크 값과 같은 뜻)."""
    import numpy as np
    if len(heard) < 40:
        return None, 0
    h = np.array(sorted(heard), dtype=np.float64)
    t0 = h[0, 0]
    grid = np.arange(t0, h[-1, 0], STEP)
    if len(grid) < 40:
        return None, 0
    e = np.interp(grid, h[:, 0], h[:, 1])
    bad = np.zeros(len(grid), bool)                     # 빠진 곳 (넘김 · 멈춤)은 안 씀
    for i in np.nonzero(np.diff(h[:, 0]) > 0.3)[0]:
        bad |= (grid > h[i, 0]) & (grid < h[i + 1, 0])
    if bad.all():
        return None, 0
    lo, hi = np.percentile(e[~bad], 10), np.percentile(e[~bad], 95)
    if hi - lo < MIN_RANGE_DB:
        return None, 0
    a = np.clip((e - lo) / (hi - lo), 0, 1)
    a[bad] = np.nan
    c = np.concatenate([[0.0], np.nancumsum(a)])
    cnt = np.concatenate([[0], np.cumsum(~np.isnan(a))])

    def mean(i0, i1):
        i0, i1 = max(0, i0), min(len(a), i1)
        k = cnt[i1] - cnt[i0] if i1 > i0 else 0
        return (c[i1] - c[i0]) / k if k > 0 else np.nan
    n = int(0.25 / STEP)
    onset = np.array([mean(i, i + n) - mean(i - n, i) for i in range(len(a))])    # 바로 뒤 0.25초가 바로 앞보다 큰 만큼
    onset = np.where(np.isnan(onset), 0.0, np.maximum(onset, 0.0))
    starts = [x.t for x in lines if x.text]
    offs = np.arange(-SEARCH_S, SEARCH_S + STEP / 2, STEP)
    win = 1                                             # ±50 ms (LRC 시각은 보통 0.01초지만 손으로 찍어 조금씩 다름)
    score, used = np.zeros(len(offs)), np.zeros(len(offs), int)
    for j, off in enumerate(offs):
        vals = []
        for t in starts:
            i = int(round((t - off - t0) / STEP))
            if 10 <= i < len(onset) - 10 and not bad[i]:
                vals.append(onset[i - win: i + win + 1].max())
        used[j] = len(vals)
        score[j] = float(np.mean(vals)) if len(vals) >= MIN_LINES else 0.0
    j = int(np.argmax(score))
    if score[j] < MIN_STRENGTH or used[j] < MIN_LINES:
        return None, int(used[j])
    other = score[np.abs(offs - offs[j]) > 0.6]
    if other.size and other.max() * MIN_LEAD > score[j]:
        return None, int(used[j])
    near = slice(max(0, j - 2), j + 3)                  # 꼭대기 가운데
    w = np.maximum(score[near] - 0.5 * score[j], 0)
    return float(round(float((offs[near] * w).sum() / w.sum()), 1)), int(used[j])
