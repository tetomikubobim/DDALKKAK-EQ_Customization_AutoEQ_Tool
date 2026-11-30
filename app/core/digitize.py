"""
FR 그래프 캡처(png/jpg) → 측정치. numpy 만 씀 (이미지는 (H, W, 3) uint8 배열로 받음).

흐름
1. 격자선 찾기: 배경과 다르고 채도가 낮은(회색) 픽셀이 세로/가로로 길게 이어진 줄
2. 주파수 축: 세로 격자선 간격이 로그 축 패턴(1·2·3…9 × 10^k)과 맞는 배치를 찾음 → 숫자를 안 읽어도 됨
   (자릿수가 한 칸 밀린 배치도 패턴은 같아서, 20Hz~20kHz 범위에 가장 가까운 쪽을 고름)
3. dB 축: 가로 격자선 간격(같은 간격) × 사용자가 고른 '격자 한 칸 dB'. 절대 레벨은 필요 없음 (타겟에 맞춰 정렬)
4. 선 색 후보: 그래프 안의 채도 있는 색(+ 검정)을 묶어서 보여 줌 → 사용자가 고름
5. 선 따라가기: 열마다 그 색 픽셀 덩어리의 중심, 직전 위치에서 가까운 덩어리를 이어 감
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

# 로그 주파수 격자선이 놓일 수 있는 자리 (10Hz ~ 30kHz, 1·1.5·2·…·9 × 10^k — squig 는 150·1.5k·15k 에도 선이 있음)
GRID_FREQS = np.array(sorted({m * 10.0 ** k for k in range(1, 5) for m in (1, 1.5, 2, 3, 4, 5, 6, 7, 8, 9)
                              if m * 10.0 ** k <= 30000}))
_LF = np.log10(GRID_FREQS)
DB_STEPS = (1.0, 2.0, 2.5, 5.0, 10.0)        # 가로 격자 한 칸 dB 선택지
DB_STEP_DEFAULT = 5.0
IMAGE_EXTS = (".png", ".jpg", ".jpeg")
CAUTION = ("x축(Hz)·y축(dB) 숫자와 격자선이 보이게 캡처하세요. "
           "보정(compensation)·타겟 대비 보기를 끈, 원래 FR 그래프여야 해요. "
           "좌우(L/R)는 한 채널만 또는 평균만 보이게 캡처하세요 (L/R 색이 비슷하면 구분이 어려워요).")


def is_image(path) -> bool:
    return str(path).lower().endswith(IMAGE_EXTS)


class DigitizeError(Exception):
    pass


@dataclass
class Axes:
    a: float                     # log10(f) = a + b * x
    b: float
    matched: int                 # 로그 패턴에 맞은 세로 격자선 수
    x_lines: list[float]
    y_lines: list[float]
    y_spacing: float             # 가로 격자 한 칸 (px)
    box: tuple[int, int, int, int]   # 선을 찾을 영역 (x0, y0, x1, y1)
    raw_x: list[float] = field(default_factory=list)   # 찾은 줄 전부 (간격에 안 맞는 테두리·축선 포함) — 선 색 찾을 때 가림
    raw_y: list[float] = field(default_factory=list)

    def freq(self, x):
        return 10 ** (self.a + self.b * np.asarray(x, float))

    def x_of(self, f):
        return (np.log10(np.asarray(f, float)) - self.a) / self.b

    @property
    def f_range(self) -> tuple[float, float]:
        return float(self.freq(self.box[0])), float(self.freq(self.box[2]))


@dataclass
class Candidate:
    rgb: tuple[int, int, int]
    pixels: int
    name: str = ""
    cover: float = 0.0           # 그래프 폭 중 이 색이 있는 열 비율


@dataclass
class Curve:
    f: np.ndarray
    db: np.ndarray
    xs: np.ndarray               # 이미지 좌표 (미리보기용)
    ys: np.ndarray
    coverage: float              # 선을 찾은 열 비율 (나머지는 보간)
    warnings: list[str] = field(default_factory=list)


# ---------------- 기본 ----------------
def _f32(img) -> np.ndarray:
    a = np.asarray(img)
    if a.ndim == 2:
        a = np.stack([a] * 3, axis=-1)
    return a[..., :3].astype(np.float32)


def background(img) -> np.ndarray:
    """가장 많은 색 (16 단계로 묶어서)."""
    a = _f32(img)
    q = (a // 16).astype(np.int32)
    key = (q[..., 0] * 256 + q[..., 1] * 16 + q[..., 2]).ravel()
    k = np.bincount(key).argmax()
    sel = key == k
    return a.reshape(-1, 3)[sel].mean(axis=0)


def _sat(a: np.ndarray) -> np.ndarray:
    return a.max(axis=-1) - a.min(axis=-1)


def _gridlike(a: np.ndarray, bg: np.ndarray) -> np.ndarray:
    """배경과 다른 픽셀 (색은 안 봄 — 어두운 배경의 회색 선, 갈색 배경의 황갈색 선 등). 선 모양은 줄 단위로 따짐."""
    d = np.abs(a - bg).max(axis=-1)
    # 흐린 보조 격자선(배경과 5~7 차이)도 잡되, JPG 처럼 배경이 지글거리면 그만큼 높임
    noise = float(np.percentile(d, 50))
    return d > max(4.0, 3 * noise + 2)


def _groups(profile: np.ndarray, thr: float, max_w: int = 10**9) -> list[float]:
    """profile > thr 인 연속 구간마다 가중 중심. max_w 보다 넓은 구간(띠·글자 영역)은 선이 아님."""
    on = profile > thr
    out, i, n = [], 0, len(profile)
    while i < n:
        if on[i]:
            j = i
            while j < n and on[j]:
                j += 1
            if j - i <= max_w:
                w = profile[i:j]
                out.append(float(np.sum(np.arange(i, j) * w) / np.sum(w)))
            i = j
        else:
            i += 1
    return out


def find_lines(img, bg=None) -> tuple[list[float], list[float]]:
    """(세로 격자선 x 들, 가로 격자선 y 들)."""
    a = _f32(img)
    bg = background(a) if bg is None else bg
    g = _gridlike(a, bg).astype(np.float32)
    H, W = g.shape
    # 1차: 이미지 전체 기준 → 대략의 그래프 영역 → 그 영역 기준으로 다시
    mw_x, mw_y = max(6, W // 150), max(6, H // 100)            # 격자선은 가늘다
    col, row = g.mean(axis=0), g.mean(axis=1)
    xs = _groups(col, 0.4, mw_x)
    ys = _groups(row, 0.4, mw_y)
    if len(xs) >= 2 and len(ys) >= 2:
        x0, x1 = int(min(xs)), int(np.ceil(max(xs))) + 1
        y0, y1 = int(min(ys)), int(np.ceil(max(ys))) + 1
        sub = g[y0:y1, x0:x1]
        col = np.zeros(W, np.float32)
        row = np.zeros(H, np.float32)
        col[x0:x1] = sub.mean(axis=0)
        row[y0:y1] = sub.mean(axis=1)
        xs = _groups(col, 0.5, mw_x)
        ys = _groups(row, 0.5, mw_y)
    return xs, ys


# ---------------- 축 ----------------
def fit_x_axis(xs: list[float], width: int) -> tuple[float, float, int]:
    """세로 격자선 → (a, b, 맞은 수). log10(f) = a + b x."""
    x = np.asarray(sorted(xs), float)
    n = len(x)
    if n < 3:
        raise DigitizeError("세로 격자선을 찾지 못했어요")
    span = x[-1] - x[0]
    fi, fj = np.triu_indices(len(_LF), 1)
    best = None
    for i in range(n):
        for j in range(i + 1, n):
            dx = x[j] - x[i]
            if dx < 0.08 * span:
                continue
            b = (_LF[fj] - _LF[fi]) / dx                     # (m,)
            ok = (b * span > 1.0) & (b * span < 4.5)          # 그래프 폭이 1~4.5 자릿수
            if not ok.any():
                continue
            bb, aa = b[ok], (_LF[fi] - b * x[i])[ok]
            pred = aa[:, None] + bb[:, None] * x[None, :]     # (m', n)
            d = np.abs(pred[:, :, None] - _LF[None, None, :]).min(axis=2)
            tol = 1.5 * bb[:, None]                           # 1.5px 안
            hits = (d < tol).sum(axis=1)
            lo, hi = aa + bb * x[0], aa + bb * x[-1]
            # 같은 맞은 수면 20Hz~20kHz 에 가까운 배치 (자릿수 밀림 구분). FR 그래프는 거의 다 위쪽이 20kHz 근처에서
            # 끝나서 위쪽 끝을 더 무겁게 봄 (예: 200Hz~20kHz 그래프를 20Hz~2kHz 로 읽지 않게)
            rng = 0.5 * np.abs(lo - np.log10(20)) + np.abs(hi - np.log10(20000))
            score = hits - 0.01 * rng
            k = int(np.argmax(score))
            if best is None or score[k] > best[0]:
                best = (score[k], aa[k], bb[k], int(hits[k]))
    if best is None:
        raise DigitizeError("주파수 축을 맞추지 못했어요")
    _, a, b, hits = best
    # 맞은 선들로 최소제곱 다듬기
    pred = a + b * x
    k = np.abs(pred[:, None] - _LF[None, :]).argmin(axis=1)
    m = np.abs(pred - _LF[k]) < 1.5 * b
    if m.sum() >= 2:
        b, a = np.polyfit(x[m], _LF[k[m]], 1)
    return float(a), float(b), int(m.sum())


def fit_y_spacing(ys: list[float]) -> tuple[float, list[float]]:
    """
    가로 격자선 → (간격 px, 간격에 맞는 선들). 워터마크·글자 줄이 선처럼 잡힌 건 간격에 안 맞아서 빠짐.
    같은 점수면 넓은 간격 (반 간격도 모든 선에 맞으므로).
    """
    y = np.asarray(sorted(ys), float)
    if len(y) < 3:
        raise DigitizeError("가로 격자선을 찾지 못했어요")
    best = None
    for d in np.unique(np.round(np.diff(y), 1)):
        if d < 8:
            continue
        for r in y:
            k = (y - r) / d
            inl = np.abs(k - np.round(k)) * d < max(2.0, 0.04 * d)   # 격자선은 1~2px 안으로 맞음 (테두리선 등은 빠짐)
            score = (int(inl.sum()), float(d))
            if best is None or score > best[0]:
                best = (score, d, r, inl)
    if best is None or best[0][0] < 3:
        raise DigitizeError("가로 격자선 간격이 일정하지 않아요")
    _, d, r, inl = best
    k = np.round((y[inl] - r) / d)
    d = float(np.polyfit(k, y[inl], 1)[0])                 # 맞는 선들로 다듬기
    return d, [float(v) for v in y[inl]]


def _box(xs, ys, sp, H, W, a: float, b: float) -> tuple[int, int, int, int]:
    """
    선을 찾을 영역. 가로: 격자선 범위 + 20Hz~20kHz (squig 처럼 20Hz·20kHz 자리엔 선이 없는 그래프가 많음).
    세로: 끝 격자선에서 한 칸씩 넓힘 (선이 밖으로 조금 나갈 수 있음).
    """
    xf = lambda f: (np.log10(f) - a) / b
    ext = 0.2 / b                                            # 끝 격자선 밖으로 최대 0.2 자릿수 (30Hz→20Hz, 15k→20k)
    # 끝은 안쪽으로 (끝 격자선 바로 바깥 열은 선 끝 모양·격자선과 섞여서 튈 수 있음)
    x0 = max(0, int(np.ceil(min(min(xs), max(xf(20), min(xs) - ext)))))
    x1 = min(W - 1, int(np.floor(max(max(xs), min(xf(20000), max(xs) + ext)))))
    return x0, max(0, int(min(ys) - sp)), x1, min(H - 1, int(max(ys) + sp))


def guess_db_step(axes: "Axes") -> float:
    """
    가로 격자 한 칸 dB 기본값: FR 그래프는 보통 위아래로 35~60dB 를 보여 줌 (squig·hangout 실제 캡처 기준)
    → 격자 전체가 45dB 에 가장 가까운 값. 추정이라 창에서 확인하게 함.
    """
    n = max(1, len(axes.y_lines) - 1)
    return min(DB_STEPS, key=lambda s: abs(np.log(n * s / 45)))


def detect_axes(img) -> Axes:
    a_img = _f32(img)
    H, W, _ = a_img.shape
    xs, raw_y = find_lines(a_img)
    sp, ys = fit_y_spacing(raw_y)
    a, b, matched = fit_x_axis(xs, W)
    if matched < 4:
        raise DigitizeError("세로 격자선이 로그 주파수 축과 잘 안 맞아요")
    return Axes(a, b, matched, list(xs), list(ys), sp, _box(xs, ys, sp, H, W, a, b), list(xs), list(raw_y))


def snap(v: float, lines: list[float], max_px: float = 12.0) -> float:
    """클릭한 곳에서 가장 가까운 격자선 (멀면 클릭한 곳 그대로)."""
    if not lines:
        return float(v)
    k = int(np.argmin([abs(v - x) for x in lines]))
    return float(lines[k]) if abs(lines[k] - v) <= max_px else float(v)


def axes_from_anchors(img, anchors: list[tuple[float, float]]) -> Axes:
    """
    자동 인식이 안 될 때: 사용자가 세로 격자선 두 개를 클릭하고 주파수를 고름 → [(x, Hz), (x, Hz)].
    x 는 가장 가까운 격자선에 붙임 (조금 빗나가게 클릭해도 오차 없음). dB 축은 가로 격자선으로 자동.
    """
    a_img = _f32(img)
    H, W, _ = a_img.shape
    xs, raw_y = find_lines(a_img)
    sp, ys = fit_y_spacing(raw_y)
    (xa, fa), (xb, fb) = [(snap(x, xs), f) for x, f in anchors[:2]]
    if abs(xb - xa) < 5 or fa <= 0 or fb <= 0 or fa == fb:
        raise DigitizeError("서로 다른 두 주파수의 격자선을 골라 주세요")
    b = (np.log10(fb) - np.log10(fa)) / (xb - xa)
    if b <= 0:
        raise DigitizeError("왼쪽이 낮은 주파수여야 해요")
    a = np.log10(fa) - b * xa
    xl = xs if len(xs) >= 2 else [min(xa, xb), max(xa, xb)]
    return Axes(float(a), float(b), 2, list(xs), list(ys), sp, _box(xl, ys, sp, H, W, a, b), list(xs), list(raw_y))


# ---------------- 선 색 ----------------
def _hue(a: np.ndarray) -> np.ndarray:
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    mx, mn = a.max(-1), a.min(-1)
    d = np.maximum(mx - mn, 1e-6)
    h = np.where(mx == r, ((g - b) / d) % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4))
    return h * 60.0


def _near_lines(shape, axes: Axes, r: int = 2) -> np.ndarray:
    H, W = shape
    m = np.zeros((H, W), bool)
    for x in axes.raw_x or axes.x_lines:
        m[:, max(0, int(x) - r):int(x) + r + 1] = True
    for y in axes.raw_y or axes.y_lines:
        m[max(0, int(y) - r):int(y) + r + 1, :] = True
    return m


def candidates(img, axes: Axes) -> list[Candidate]:
    """
    그래프 안에서 선으로 보이는 색들. 가로로 넓게 퍼진 순 (선은 그래프 폭 전체에 걸침 —
    워터마크·로고·범례 글자는 픽셀이 많아도 일부 폭에만 있음). 격자선 위 픽셀과 배경 비슷한 색은 뺌.
    """
    a = _f32(img)
    x0, y0, x1, y1 = axes.box
    sub = a[y0:y1 + 1, x0:x1 + 1]
    bg = background(a)
    sat = _sat(sub)
    diff = np.abs(sub - bg).max(-1)
    width = x1 - x0 + 1
    near = _near_lines(a.shape[:2], axes)[y0:y1 + 1, x0:x1 + 1]
    out = []
    col = (sat > 50) & (diff > 40) & ~near                 # JPG 는 채도가 떨어져서 너무 높게 잡지 않음
    if col.any():
        rr, cc = np.nonzero(col)
        h = _hue(sub)[col]
        px = sub[col]
        bins = (h // 15).astype(int) % 24
        cnt = np.bincount(bins, minlength=24)
        used = np.zeros(24, bool)
        while True:
            # 한 색이 이웃 칸에 나뉘어 들어가므로 (k-1, k, k+1) 합으로 판단
            c3 = np.where(used, 0, cnt) + np.where(np.roll(used, 1), 0, np.roll(cnt, 1))                 + np.where(np.roll(used, -1), 0, np.roll(cnt, -1))
            c3[used] = 0
            k = int(np.argmax(c3))
            # 다른 선에 많이 가려진 선(좌우 측정 등)도 잡히게 낮게
            if c3[k] < 0.12 * width:
                break
            grp = [j % 24 for j in (k - 1, k, k + 1) if not used[j % 24] and cnt[j % 24] > 0]
            for j in grp:
                used[j] = True
            sel = np.isin(bins, grp)
            cover = len(np.unique(cc[sel])) / width
            if cover < 0.1:
                continue
            # 진한(채도 높은) 픽셀 위주로 대표색
            s = _sat(px[sel])
            core = px[sel][s >= np.percentile(s, 50)]
            rgb = core.mean(axis=0)
            if np.abs(rgb - bg).max() < 50:
                continue
            out.append(Candidate(tuple(int(v) for v in rgb), int(sel.sum()), cover=cover))
    # 검정(어두운) 선: 밝은 배경일 때만 (어두운 배경이면 배경 자체가 잡힘)
    if bg.mean() > 150:
        dark = (sub.max(-1) < 90) & ~near
        cover = np.count_nonzero(dark.any(axis=0)) / width
        if cover > 0.5:
            out.append(Candidate(tuple(int(v) for v in sub[dark].mean(axis=0)), int(dark.sum()), "검정", cover))
    out.sort(key=lambda c: (-round(c.cover, 1), -c.pixels))
    return out


# ---------------- 선 따라가기 ----------------
def _runs(col_w: np.ndarray, min_w: float = 0.15) -> list[tuple[float, float, int, int]]:
    """한 열의 (중심, 무게, 위 끝, 아래 끝) 덩어리들."""
    on = col_w > min_w
    out, i, n = [], 0, len(col_w)
    while i < n:
        if on[i]:
            j = i
            while j < n and on[j]:
                j += 1
            w = col_w[i:j]
            out.append((float(np.sum(np.arange(i, j) * w) / w.sum()), float(w.sum()), i, j - 1))
            i = j
        else:
            i += 1
    return out


def _gap(run, prev: float) -> float:
    """직전 위치에서 덩어리까지 거리: 덩어리가 직전 위치를 덮으면 0 (급경사 구간은 덩어리가 세로로 길어서
    중심만 보면 멀어 보임 → 아래 깔린 다른 선으로 잘못 넘어가지 않게)."""
    lo, hi = run[2], run[3]
    return 0.0 if lo - 2 <= prev <= hi + 2 else float(min(abs(lo - prev), abs(hi - prev)))


def _weight(sub: np.ndarray, rgb, tol: float) -> np.ndarray:
    dist = np.sqrt(((sub - np.asarray(rgb, np.float32)) ** 2).sum(-1))
    return np.clip(1 - dist / tol, 0, 1)


def trace(img, axes: Axes, rgb, db_step: float = DB_STEP_DEFAULT, others=(), tol: float = 90.0) -> Curve:
    """
    rgb 색 선을 따라감. others = 다른 선 색들: 고른 선이 그 선 밑에 가려진 열은 덮은 선의 위치를 씀
    (좌우 측정처럼 거의 겹치는 선은 한쪽이 다른 쪽에 가려지는 일이 많음).
    """
    a = _f32(img)
    x0, y0, x1, y1 = axes.box
    sub = a[y0:y1 + 1, x0:x1 + 1]
    w = _weight(sub, rgb, tol)
    wo = np.zeros_like(w)
    for o in others:
        wo = np.maximum(wo, _weight(sub, o, tol))
    Hs, Ws = w.shape
    runs = [_runs(w[:, c]) for c in range(Ws)]
    runs_o = [_runs(wo[:, c]) for c in range(Ws)] if others else [[] for _ in range(Ws)]
    max_jump = max(8.0, 0.12 * Hs)
    # 시작: 덩어리가 하나뿐인 열 중 가운데에 가까운 곳 (범례 글자 등을 피함)
    single = [c for c in range(Ws) if len(runs[c]) == 1]
    if not single:
        single = [c for c in range(Ws) if runs[c]]
    if not single:
        raise DigitizeError("고른 색의 선을 찾지 못했어요")
    start = min(single, key=lambda c: abs(c - Ws / 2))
    ys = np.full(Ws, np.nan)
    hidden = np.zeros(Ws, bool)
    ys[start] = max(runs[start], key=lambda r: r[1])[0]
    for rng in (range(start + 1, Ws), range(start - 1, -1, -1)):
        prev = ys[start]
        miss = 0
        for c in rng:
            lim = max_jump * min(2.0, 1 + miss * 0.25)       # 끊긴 뒤엔 조금만 더 넓게 (범례로 튀지 않게)
            own = min(runs[c], key=lambda r: _gap(r, prev)) if runs[c] else None
            if own is not None and _gap(own, prev) <= lim:
                ys[c] = prev = own[0]
                miss = 0
                continue
            occ = min(runs_o[c], key=lambda r: _gap(r, prev)) if runs_o[c] else None
            # 가려진 선은 덮은 선 바로 밑 → 덮은 선 덩어리가 직전 위치에 거의 닿을 때만 (선이 그래프 밖으로
            # 나가 끝난 뒤 근처 다른 선으로 이어 붙지 않게)
            if occ is not None and _gap(occ, prev) <= 4:
                ys[c] = prev = occ[0]
                hidden[c] = True
                miss = 0
                continue
            miss += 1
    got = ~np.isnan(ys)
    idx = np.nonzero(got)[0]
    c0, c1 = idx[0], idx[-1]
    cols = np.arange(c0, c1 + 1)
    cov = float((got & ~hidden)[c0:c1 + 1].mean())
    n_hidden = float(hidden[c0:c1 + 1].mean())
    n_miss = float((~got)[c0:c1 + 1].mean())
    yy = np.interp(cols, idx, ys[idx])
    xs_img = cols + x0
    ys_img = yy + y0
    f = axes.freq(xs_img)
    ref = min(axes.y_lines)
    db = -(ys_img - ref) / axes.y_spacing * db_step
    warns = []
    # 선이 그래프 위·아래로 벗어나서 끊겼는지 (예: 초고역 롤오프가 y축 아래 끝 밑으로 내려감)
    top, bot = min(axes.y_lines), max(axes.y_lines)
    edge = lambda y: "아래" if y > bot - 0.6 * axes.y_spacing else ("위" if y < top + 0.6 * axes.y_spacing else None)
    if f[-1] < 19000 and edge(ys_img[-1]):
        warns.append(f"선이 그래프 {edge(ys_img[-1])}로 벗어나서 {f[-1] / 1000:.1f}kHz 위는 못 읽었어요 (끝 값으로 채워져요). "
                     "y축 범위를 넓혀서 다시 캡처하면 돼요.")
    elif f[-1] < 15000:
        warns.append(f"선을 {f[-1] / 1000:.1f}kHz 까지만 찾았어요 — 그 위는 끝 값으로 채워져요.")
    if f[0] > 30 and edge(ys_img[0]):
        warns.append(f"선이 그래프 {edge(ys_img[0])}로 벗어나서 {f[0]:.0f}Hz 아래는 못 읽었어요. y축 범위를 넓혀서 다시 캡처하면 돼요.")
    elif f[0] > 30:
        warns.append(f"선을 {f[0]:.0f}Hz 부터만 찾았어요 — 그 아래는 끝 값으로 채워져요.")
    if n_hidden > 0.02:
        warns.append(f"선의 {100 * n_hidden:.0f}% 는 다른 선에 가려져서 덮은 선의 위치를 썼어요.")
    if n_miss > 0.05:
        warns.append(f"선의 {100 * n_miss:.0f}% 는 못 찾아서 이어 붙였어요.")
    return Curve(f, db, xs_img, ys_img, cov, warns)


def curve_text(curve: Curve, source: str = "") -> str:
    head = "* DDALKKAK EQ digitized from graph image" + (f": {source}" if source else "")
    return head + "\n" + "\n".join(f"{f:.3f}\t{d:.3f}" for f, d in zip(curve.f, curve.db)) + "\n"


def occluders(cands: list[Candidate], chosen: Candidate) -> list[tuple[int, int, int]]:
    """고른 선을 가릴 수 있는 다른 선 색 — 그래프 폭 대부분에 걸친 것만 (워터마크·장식 색은 빼야 엉뚱한 데로 안 튐)."""
    return [c.rgb for c in cands if c is not chosen and c.cover >= 0.5]
