"""
공진 위치 찾기: 톤 제너레이터 (4k ~ 13k 사인, 사용자가 슬라이더로 직접 움직이며 찾음).

- 톤 음량은 '평균적인 귀라면 1kHz 기준과 같은 크기로 들리게' 주파수마다 미리 맞춤
  (개인화 크기 비교와 같은 계산: 지금 EQ 를 거친 5128 응답 - DF → ISO 226).
  그래서 평균 귀에는 어디서나 같은 크기, 갑자기 커지는 곳 = 내 귀의 공진, 갑자기 작아지는 곳 = 골.
- 슬라이더를 움직이면 주파수가 끊김 없이(위상 이어서) 부드럽게 따라감 (GLIDE_S). 정확히 맞출 땐 ◀ ▶ 로 FINE_OCT 씩.
- 시간에 따라 저절로 올라가는 스윕과 달리 반응 지연·회차 투표가 필요 없음: 사용자가 멈춰서 직접 확인하고 표시.
  같은 곳 근처(MERGE_OCT)에 여러 번 표시하면 하나로 묶음 (위치 = 기하 평균).
- 대역: 4k~13k. 위치를 옮길 단계(6k·8k·10k)가 이 안에 있고, 그 아래(2~4k)는 기준 오차가 커서 거짓 표시가 늘어남.
  10k 단계가 12~13k 공진까지 따라갈 수 있게 13k 까지. 그 위 초고역은 셸프로 러프하게.
- 찾은 피크는 가까운 기존 단계(6k·8k·10k)의 중심을 옮기는 데만 씀 → 단계 수는 그대로.
- 노치(꺼지는 곳)는 표시만. IEM 8~10k 골은 삽입 깊이에 따라 움직여서 올려 채우면 위험.
"""
from __future__ import annotations

import numpy as np

SR = 48000
SWEEP_LO, SWEEP_HI = 4000.0, 13000.0
FINE_OCT = 1 / 48             # ◀ ▶ 한 번 (약 1.5%)
GLIDE_S = 0.05                # 슬라이더를 따라가는 시간 상수 (끊김·지퍼 소리 없이)
FADE_S = 0.05                 # 켤 때 키우는 시간
SLIDER_N = 1000               # 슬라이더 칸 수 (로그 간격)
MERGE_OCT = 0.15              # 이만큼 안의 표시는 같은 곳
MAX_MOVE_OCT = 0.4            # 단계 중심을 옮길 수 있는 최대 거리 (6k → 4.5~7.9k)
MIN_SPACING_OCT = 0.2         # 옮긴 뒤 단계끼리 최소 간격 (기본 8k~10k 가 0.32옥타브)

_OCT = float(np.log2(SWEEP_HI / SWEEP_LO))


def clamp_freq(f: float) -> float:
    return float(min(max(f, SWEEP_LO), SWEEP_HI))


def slider_to_freq(v: int) -> float:
    """슬라이더 칸(0~SLIDER_N) → 주파수 (로그 간격)."""
    return clamp_freq(SWEEP_LO * 2 ** (_OCT * v / SLIDER_N))


def freq_to_slider(f: float) -> int:
    return int(round(np.log2(clamp_freq(f) / SWEEP_LO) / _OCT * SLIDER_N))


def step_freq(f: float, n: int) -> float:
    """◀ ▶: FINE_OCT 씩 n 번."""
    return clamp_freq(f * 2 ** (FINE_OCT * n))


class Tone:
    """
    끊김 없이 주파수를 바꿀 수 있는 사인 (스테레오 float32 블록을 내줌). set_freq 는 다른 스레드에서 불러도 됨.
    level_db_fn(f: ndarray) -> 그 주파수 사인의 디지털 RMS(dB).
    """

    def __init__(self, level_db_fn, f: float = 6000.0, sr: int = SR):
        self.sr = sr
        self._grid = np.log(np.geomspace(SWEEP_LO, SWEEP_HI, 120))
        self._lv = np.asarray(level_db_fn(np.exp(self._grid)), float)
        self._f = clamp_freq(f)
        self._target = float(np.log(self._f))
        self._lf = self._target
        self._phase = 0.0
        self._g = 0.0                                   # 켤 때 0 → 1
        self._a = 1.0 - np.exp(-1.0 / (GLIDE_S * sr))
        self._ga = 1.0 / max(1, int(FADE_S * sr))

    @property
    def freq(self) -> float:
        """사용자가 고른 주파수 (따라가는 중이어도 목표 값)."""
        return self._f

    def set_freq(self, f: float):
        self._f = clamp_freq(f)
        self._target = float(np.log(self._f))

    def render(self, n: int) -> np.ndarray:
        tgt = self._target
        k = np.arange(1, n + 1)
        lf = tgt + (self._lf - tgt) * (1 - self._a) ** k       # 로그 주파수가 목표로 지수적으로 다가감
        self._lf = float(lf[-1])
        ph = self._phase + np.cumsum(2 * np.pi * np.exp(lf) / self.sr)
        self._phase = float(ph[-1] % (2 * np.pi))
        g = np.minimum(self._g + k * self._ga, 1.0)
        self._g = float(g[-1])
        amp = np.sqrt(2) * 10 ** (np.interp(lf, self._grid, self._lv) / 20) * g
        y = (np.sin(ph) * amp).astype(np.float32)
        return np.stack([y, y], axis=1)


def merge(freqs: list[float]) -> list[float]:
    """표시한 주파수들 → 공진 위치 목록 (낮은 순). MERGE_OCT 안끼리 하나로 (기하 평균)."""
    groups: list[list[float]] = []
    for f in sorted(float(f) for f in freqs):
        if groups and np.log2(f / groups[-1][-1]) <= MERGE_OCT:
            groups[-1].append(f)
        else:
            groups.append([f])
    return [float(np.exp(np.mean(np.log(g)))) for g in groups]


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
