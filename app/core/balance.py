"""
좌우 밸런스 (귀로 맞춤).

모노 노이즈가 정가운데서 들리게 대역마다 맞춘 값 v (dB, + = 오른쪽을 더 크게).
- 대역: 1k(채널 전체 레벨) · 저역 250 · 500 · 700 · 2k · 3k · 4k · 6k · 8k.
  저역 (12-18 추가): 씰이 잘 맞아도 남는 베이스 쏠림. 500 과 1k 사이가 비지 않게 700.
  3k = 외이도 공진 구간(2.5~4k) — 좌우 삽입 깊이·귀 모양 차이가 가장 크게 드러나는 곳이라 2k~4k 한 옥타브를 비워 두지 않음.
  '자세히 + 10k' 는 10k 도 (IEM 8~12k 좌우 차이용. 착용마다 흔들림이 커서 선택).
  '빠르게' 는 1k · 500 · 4k · 8k 만 (안 맞춘 대역은 이웃 값 사이로 이어짐)
- 맞춘 가장 낮은 대역 아래는 그 값 그대로 (예전 프로필처럼 저역을 안 맞췄으면 1k 값 그대로)
- 10k 위는 서서히 1k 값으로 돌아감 (착용마다 달라지는 구간, 초고역은 러프하게 따로)
- 맞춘 점들을 로그 주파수로 이은 '좌우 차이 곡선' → 채널마다 프리앰프 + 저음 셸프 하나 + 피크 몇 개로 피팅
- 항상 '큰 쪽을 깎는' 방식이라 부스트·클리핑이 생기지 않음
- EqualizerAPO 에는 Channel: L / Channel: R 블록으로 내보냄
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .filters import Biquad, chain_sos, chain_response_db

# 순서 = 맞추는 순서 (1k 채널 전체를 먼저, 그다음 낮은 쪽부터)
BAL_BANDS = (("1k", 1000.0), ("250", 250.0), ("500", 500.0), ("700", 700.0), ("2k", 2000.0), ("3k", 3000.0),
             ("4k", 4000.0), ("6k", 6000.0), ("8k", 8000.0), ("10k", 10000.0))
BAL_MODES = {"detail": ("1k", "250", "500", "700", "2k", "3k", "4k", "6k", "8k"), "fast": ("1k", "500", "4k", "8k"),
             "detail10": ("1k", "250", "500", "700", "2k", "3k", "4k", "6k", "8k", "10k")}
BAL_LIMIT = 4.0            # 슬라이더 범위 ±
BAL_WARN = 3.0             # 넘으면 '청력 차이일 수 있어요' 안내
HOLD_TO, RETURN_AT = 10000.0, 16000.0
# 피팅에 쓰는 피크 위치 — 맞추는 대역마다 하나씩 + 10k→16k 돌아가는 꼬리용 13k.
# 저역: 250 아래를 그 값으로 유지하는 저음 셸프 하나(_FIT_SHELF) + 500 · 700 피크
_FIT_FC = (500.0, 700.0, 1500.0, 2000.0, 3000.0, 4000.0, 6000.0, 8000.0, 10000.0, 13000.0)
_FIT_Q = 1.4
_FIT_SHELF = (300.0, 0.7)                  # LSC 주파수 · Q
_F = np.geomspace(30, 18000, 320)
_FIT_MASK = (_F >= 40) & (_F <= 14000)


def _fit_parts(gains) -> list[Biquad]:
    """[셸프, 피크…] 게인 → 필터 (피팅 기저와 같은 순서)."""
    return [Biquad("LSC", _FIT_SHELF[0], gains[0], _FIT_SHELF[1])] + [Biquad("PK", fc, g, _FIT_Q) for fc, g in zip(_FIT_FC, gains[1:])]


@dataclass
class ChannelEQ:
    preamp: float = 0.0                      # dB (0 이하)
    filters: list[Biquad] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return abs(self.preamp) < 0.05 and not self.filters

    def response_db(self, f: np.ndarray) -> np.ndarray:
        return self.preamp + chain_response_db(self.filters, f)

    def sos(self) -> np.ndarray:
        s = chain_sos(self.filters)
        if abs(self.preamp) >= 0.05:
            g = 10 ** (self.preamp / 20)
            s = np.vstack([s, [[g, 0, 0, 1, 0, 0]]])
        return s


def diff_curve(bal: dict, f: np.ndarray) -> np.ndarray:
    """맞춘 점들을 로그 주파수로 이은 좌우 차이 (R - L, dB)."""
    v1 = float(bal.get("1k", 0.0))
    pts = sorted([(1000.0, v1)] + [(fc, float(bal[k])) for k, fc in BAL_BANDS[1:] if k in bal])
    xs = np.log([p[0] for p in pts])
    ys = np.array([p[1] for p in pts])
    lf = np.log(np.asarray(f, float))
    y = np.interp(lf, xs, ys)                               # 범위 밖은 끝 값 그대로
    w = np.clip((lf - np.log(HOLD_TO)) / (np.log(RETURN_AT) - np.log(HOLD_TO)), 0, 1)
    return y * (1 - w) + v1 * w


def band_value(bal: dict, key: str) -> float:
    """그 대역의 좌우 차이 (안 맞춘 대역은 이웃 사이 값)."""
    return float(diff_curve(bal, [dict(BAL_BANDS)[key]])[0])


def _fit_channel(cut: np.ndarray, side: str) -> ChannelEQ:
    """깎을 곡선(dB, ≤0) → 프리앰프(1k 값) + 피크 몇 개. 최소제곱 2번 (피크 응답이 게인에 거의 비례)."""
    pre = float(np.interp(np.log(1000.0), np.log(_F), cut))
    t = (cut - pre)[_FIT_MASK]
    if float(np.max(np.abs(t))) < 0.05:
        return ChannelEQ(round(pre, 2) if abs(pre) >= 0.05 else 0.0, [])
    n = len(_FIT_FC) + 1
    basis = np.stack([chain_response_db(_fit_parts(np.eye(n)[j]), _F)[_FIT_MASK] for j in range(n)], axis=1)
    lam = 0.02 * np.eye(n)
    g = np.zeros(n)
    for _ in range(3):
        cur = chain_response_db(_fit_parts(g), _F)[_FIT_MASK]
        g = g + np.linalg.solve(basis.T @ basis + lam, basis.T @ (t - cur))
    flt = [Biquad(b.kind, b.fc, round(float(b.gain), 2), b.q, f"좌우·{side}") for b in _fit_parts(g) if abs(b.gain) >= 0.1]
    return ChannelEQ(round(pre, 2) if abs(pre) >= 0.05 else 0.0, flt)


def balance_channels(bal: dict) -> tuple[ChannelEQ, ChannelEQ] | None:
    """(L, R). 밸런스가 0 이면 None."""
    d = diff_curve(bal, _F)
    if float(np.max(np.abs(d))) < 0.05:
        return None
    L = _fit_channel(-np.maximum(d, 0.0), "L")
    R = _fit_channel(-np.maximum(-d, 0.0), "R")
    # 피팅 오버슈트로 0dB 위로 살짝 나간 만큼 양쪽을 똑같이 낮춤 → 좌우 차이는 그대로, 부스트 없음
    over = max(0.0, float(L.response_db(_F).max()), float(R.response_db(_F).max()))
    if over >= 0.05:
        L.preamp = float(np.floor((L.preamp - over) * 100) / 100)      # 내림 → 반올림으로 0 위로 안 감
        R.preamp = float(np.floor((R.preamp - over) * 100) / 100)
    if L.empty and R.empty:
        return None
    return L, R
