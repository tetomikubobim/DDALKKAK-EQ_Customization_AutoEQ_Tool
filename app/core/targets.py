"""
타겟 관리.

폴더 구조: targets/<장비>/<종류>/*.txt   (장비: 5128·GRAS·711, 종류: IEM·HP)

타겟 = 기준 곡선 + 틸트(Squig 방식, dB/oct) + 선호도 필터 3개
- Harman 2025 MoA 계열(평균, C1~C4): DF + 연구 값으로 재현. 틸트 잠금
- DF 타겟: 기본 틸트 -1 dB/oct (Squig WARM DF 와 같음), 조절 가능
- 그 밖의 완성형 타겟(Harman 등, 사용자 타겟): 기본 틸트 0 (파일 모양 그대로), 조절 가능

선호도 필터 (Sean Olive, AES Headphone Technology 2025, Method of Adjustment)
- 저음 LSC 164Hz Q0.4 / 고음 HSC 4304Hz Q0.41 / 중음 PK 3000Hz Q2
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import numpy as np

from .filters import Biquad
from .fr import GRID, load_on_grid
from . import paths

RIGS = ("5128", "GRAS", "711")
KINDS = ("IEM", "HP")
KIND_LABELS = {"IEM": "이어폰", "HP": "헤드폰"}

# 선호도 필터 정의 (논문 그대로)
BASS_FC, BASS_Q = 164.0, 0.4
TREBLE_FC, TREBLE_Q = 4304.0, 0.41
MID_FC, MID_Q = 3000.0, 2.0
# 고음 HSC 4304 는 논문 그대로 20kHz 까지 같이 올리고 내림 (공개된 Harman 2025 MoA 파일과 18kHz 까지 0.2dB 안으로 같음).
# v1.0.0 은 12kHz 에 반대 방향 셸프를 붙여 초고역을 되돌렸는데, 그러면 12~18kHz 가 원본보다 최대 1.7dB(C4 는 4dB 이상) 밝아져서 뺌.
# 개인화 '초고역' 단계 필터 (HSC 12kHz)
AIR_FC, AIR_Q = 12000.0, 0.71
# 취향 탭의 '저음↔고음 기울기' 도구: 두 셸프 중심(약 840Hz)에서 각 셸프까지 약 2.36 옥타브
TILT_SPAN_OCT = float(np.log2(TREBLE_FC / BASS_FC) / 2)

# Harman 2025 MoA Average = DF + 이 값 (DF 대비 dB)
MOA_AVG = (5.6, -1.8, 0.0)
MOA_NAME = "Harman 2025 MoA Average"

# 연구의 청취자 그룹 (DF 대비 저음, 고음, 3k) — 선호도 타겟으로 MoA 옆에 표시
# 이름은 '평균 대비'로 (값은 DF 대비라 예전 이름 '고음 그대로'(= DF 그대로)가 평균보다 밝다는 걸 못 보여 줬음)
# 이름, 값, 설명(툴팁)
MOA_FAMILY: list[tuple[str, tuple[float, float, float], str]] = [
    (MOA_NAME, MOA_AVG, "청취자 36명 평균 · DF 대비 저음 +5.6 / 고음 -1.8"),
    ("C1 저음 조금 적게·고음 조금 어둡게", (4.2, -3.4, 0.0),
     "청취자 36% · 평균 대비 저음 -1.4 / 고음 -1.6 (DF 대비 저음 +4.2 / 고음 -3.4)"),
    ("C2 저음 적게·고음 밝게", (2.0, 0.0, 0.0),
     "청취자 31% · 평균 대비 저음 -3.6 / 고음 +1.8 (DF 대비 저음 +2.0 / 고음 0)"),
    ("C3 저음 많이·고음 밝게", (8.6, 0.0, 0.0),
     "청취자 16.5% · 평균 대비 저음 +3.0 / 고음 +1.8 (DF 대비 저음 +8.6 / 고음 0)"),
    ("C4 저음 많이·고음 어둡게", (9.0, -4.8, 0.0),
     "청취자 16.5% · 평균 대비 저음 +3.4 / 고음 -3.0 (DF 대비 저음 +9.0 / 고음 -4.8)"),
]
# 예전 이름 → 지금 이름 (저장된 프로필의 타겟 이름·취향 결과를 그대로 불러오려고)
OLD_TARGET_NAMES = {
    "C1 저음 조금·고음 줄임": MOA_FAMILY[1][0],
    "C2 저음 최소·고음 그대로": MOA_FAMILY[2][0],
    "C3 저음 많이·고음 그대로": MOA_FAMILY[3][0],
    "C4 저음 많이·고음 많이 줄임": MOA_FAMILY[4][0],
}

# 타겟 틸트 (Squig 방식)
DEFAULT_TILT = -1.0         # DF 타겟 기본 = Squig WARM (완성형 타겟은 0). MoA 계열은 0 고정. 저음·고음 셸프와 같이 쓰면 기울기가 두 번 들어감
TILT_RANGE = (-3.0, 1.0)

# 타겟 높이 맞춤: 5128 DF 파일의 300Hz~3kHz 평균(5.6dB)에 다른 타겟을 맞춤
TARGET_LEVEL_DB = 5.6
_LEVEL_BAND = (GRID >= 300) & (GRID <= 3000)
TILT_PIVOT_HZ = 1000.0

# 선호도 조절 범위 (DF 대비)
BOUNDS_MOA = {"bass": (2.0, 9.0), "treble": (-5.0, 2.0), "mid": (-2.0, 2.0)}     # 연구에서 관찰된 범위
BOUNDS_DF = {"bass": (0.0, 9.0), "treble": (-5.0, 2.0), "mid": (-2.0, 2.0)}      # 순수 DF 에서 시작 가능
BOUNDS_FIXED = {"bass": (-3.5, 3.5), "treble": (-3.5, 3.5), "mid": (-2.0, 2.0)}


GROUP_TARGET_NAME = {"평균": MOA_NAME, "C1": MOA_FAMILY[1][0], "C2": MOA_FAMILY[2][0],
                     "C3": MOA_FAMILY[3][0], "C4": MOA_FAMILY[4][0]}


def group_pref(group: str) -> "Pref":
    name = GROUP_TARGET_NAME[group]
    return Pref(*next(v for n, v, _ in MOA_FAMILY if n == name))


@dataclass
class Pref:
    bass: float = 0.0
    treble: float = 0.0
    mid: float = 0.0

    def clamped(self, bounds: dict) -> "Pref":
        c = lambda v, k: float(np.clip(v, *bounds[k]))
        return Pref(c(self.bass, "bass"), c(self.treble, "treble"), c(self.mid, "mid"))

    def filters(self) -> list[Biquad]:
        return [
            Biquad("LSC", BASS_FC, round(self.bass, 2), BASS_Q, "취향·저음"),
            Biquad("HSC", TREBLE_FC, round(self.treble, 2), TREBLE_Q, "취향·고음"),
            Biquad("PK", MID_FC, round(self.mid, 2), MID_Q, "취향·중음(3k)"),
        ]

    def to_dict(self) -> dict:
        return {"bass": self.bass, "treble": self.treble, "mid": self.mid}

    @staticmethod
    def from_dict(d: dict) -> "Pref":
        return Pref(float(d.get("bass", 0)), float(d.get("treble", 0)), float(d.get("mid", 0)))


def tilt_curve(tilt_db_oct: float, grid: np.ndarray = GRID) -> np.ndarray:
    return tilt_db_oct * np.log2(grid / TILT_PIVOT_HZ)


@dataclass
class TargetSpec:
    rig: str
    kind: str
    name: str
    path: Path
    is_df: bool
    is_moa: bool = False      # DF + 연구 값으로 만든 가상 타겟 (MoA 평균, C1~C4)
    preset: tuple[float, float, float] = (0.0, 0.0, 0.0)   # is_moa 일 때 DF 대비 저음/고음/3k
    tooltip: str = ""

    @property
    def tilt_locked(self) -> bool:
        return self.is_moa

    @property
    def default_tilt(self) -> float:
        # 틸트 -1 (Squig WARM DF) 은 'DF + 틸트' 용. Harman 같은 완성형 타겟에 붙이면 저음·고음이 두 번 들어감
        return DEFAULT_TILT if (self.is_df and not self.is_moa) else 0.0

    @property
    def mode_label(self) -> str:
        if self.is_moa:
            b, t, _ = self.preset
            return f"5128 DF + 저음 {b:+.1f} / 고음 {t:+.1f} (틸트 없음)"
        if self.is_df:
            return "DF + 틸트 + 선호도 필터"
        return "고정 타겟 + 틸트"

    def curve(self) -> np.ndarray:
        """
        GRID 위 타겟 곡선. DF 가 아닌 타겟은 높이를 DF 와 맞춤 (300Hz~3kHz 평균 = TARGET_LEVEL_DB).
        파일마다 기준이 달라서 (상대값 0 근처 / REW 절대 음압 87dB 등) 그대로 쓰면 그래프 범위 밖에 그려짐.
        모양은 그대로라 EQ 계산(측정치를 타겟 높이에 맞춤)에는 영향 없음.
        """
        c = load_on_grid(self.path)
        if not self.is_df:
            c = c - float(np.mean(c[_LEVEL_BAND])) + TARGET_LEVEL_DB
        return c

    def bounds(self) -> dict:
        if self.is_moa:
            return BOUNDS_MOA
        return BOUNDS_DF if self.is_df else BOUNDS_FIXED

    def default_pref(self) -> Pref:
        return Pref(*self.preset) if self.is_moa else Pref()


def _clean_name(stem: str, kind: str) -> str:
    name = stem
    if name.lower().endswith(" target"):
        name = name[: -len(" target")]
    for pre in (f"{kind} ", "IEM ", "HP "):         # 'IEM 5128 DF' → '5128 DF'
        if name.startswith(pre):
            name = name[len(pre):]
    return name


def _scan_dir(rig: str, kind: str, d: Path) -> list[TargetSpec]:
    out = []
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*.txt")):
        if p.stem.lower().startswith("readme"):
            continue
        name = _clean_name(p.stem, kind)
        low = f" {name.lower()} "
        is_df = " df " in low and "warm" not in low
        out.append(TargetSpec(rig, kind, name, p, is_df))
    return out


def scan_targets() -> dict[tuple[str, str], list[TargetSpec]]:
    """번들 타겟 + 사용자 타겟 폴더(%APPDATA%/DDALKKAK_EQ/targets/<장비>/<종류>)."""
    result: dict[tuple[str, str], list[TargetSpec]] = {}
    user = paths.user_targets_dir()
    for rig in RIGS:
        for kind in KINDS:
            specs = _scan_dir(rig, kind, paths.assets_dir() / "targets" / rig / kind)
            for s in _scan_dir(rig, kind, user / rig / kind):
                specs = [x for x in specs if x.name != s.name]   # 사용자 파일 우선
                specs.append(s)
            # 'WARM DF' 같은 파일은 DF + 틸트 로 대신하므로 목록에서 뺌
            specs = [s for s in specs if "warm" not in s.name.lower()]
            # MoA 파일은 DF 기반 가상 타겟으로 대체 (취향 슬라이더가 의미를 갖도록)
            family = {n for n, _, _ in MOA_FAMILY}
            specs = [s for s in specs if s.name not in family]
            specs.sort(key=lambda s: (not s.is_df, s.name.lower()))
            if rig == "5128":
                df = next((x for x in specs if x.is_df), None)
                if df is not None:
                    specs = [TargetSpec(rig, kind, n, df.path, True, is_moa=True, preset=v, tooltip=tip)
                             for n, v, tip in MOA_FAMILY] + specs
            result[(rig, kind)] = specs
    return result


def personal_target(base_curve: np.ndarray, pref: Pref, tilt: float = 0.0,
                    points: list | None = None) -> np.ndarray:
    """기준 곡선 + 틸트 + 사용자 점 편집 + 선호도 필터."""
    from .filters import chain_response_db
    return base_curve + tilt_curve(tilt) + edit_offset(points) + chain_response_db(pref.filters(), GRID)


# ---------- 그래프에서 점으로 타겟 편집 (고무줄 방식) ----------
POINT_TAIL_MIN_OCT = 1.0         # 맨 바깥 점 너머 꼬리(0 으로 돌아오는 구간)의 최소 폭
POINT_TAIL_MAX_OCT = 1.5         # 최대 폭 — 초고역 점 하나가 고역 전체를 끌고 가지 않게
POINT_TAIL_MAX_SLOPE = 5.0       # 꼬리 기울기 목표 (dB/oct) — 많이 올리면 꼬리가 넓어지되 최대 폭까지만
POINT_MIN_GAP_OCT = 1 / 12       # 점끼리 이만큼은 떨어져 있게
POINT_F_RANGE = (20.0, 20000.0)
POINT_DB_RANGE = (-12.0, 15.0)    # 내리는 쪽은 -12dB 까지 (단순 제한)


def tail_width_oct(g: float) -> float:
    """
    높이 g 에서 0 으로 내려오는 꼬리 폭 (옥타브). 반코사인의 최대 기울기 = g·π/(2·폭).
    기울기가 POINT_TAIL_MAX_SLOPE 이하가 되게 넓히되 POINT_TAIL_MAX_OCT 까지만
    (약 4.8dB 넘게 올리면 폭은 1.5옥타브로 고정되고 기울기가 커짐 — 반코사인이라 꺾이지는 않음).
    """
    return float(np.clip(abs(g) * np.pi / (2 * POINT_TAIL_MAX_SLOPE), POINT_TAIL_MIN_OCT, POINT_TAIL_MAX_OCT))


def edit_offset(points: list | None, grid: np.ndarray = GRID) -> np.ndarray:
    """
    점 [(주파수 Hz, 타겟 대비 dB), ...] → 타겟에 더할 곡선 (로그 주파수 기준).
    - 점 사이: PCHIP 기울기로 잇는 3차 곡선 (사이 구간이 같이 움직임, 점을 넘어 출렁이지 않음)
    - 맨 바깥 점 너머: 반코사인 꼬리로 0 까지. 양 끝 기울기 0 이라 꺾이는 곳 없이 이어짐
      꼬리 폭은 높이에 비례 (tail_width_oct) — 크게 올려도 갑자기 끊기지 않음
    점이 없으면 0.
    """
    out = np.zeros_like(grid, dtype=float)
    if not points:
        return out
    from scipy.interpolate import PchipInterpolator, CubicHermiteSpline
    pts = sorted((float(f), float(g)) for f, g in points)
    xs = np.log2([f for f, _ in pts])
    gs = np.array([g for _, g in pts])
    x = np.log2(grid)
    if len(xs) > 1:
        d = PchipInterpolator(xs, gs).derivative()(xs)
        d[0] = d[-1] = 0.0                       # 꼬리와 매끄럽게 만나게
        m = (x >= xs[0]) & (x <= xs[-1])
        out[m] = CubicHermiteSpline(xs, gs, d)(x[m])
    for x0, g, side in ((xs[0], gs[0], -1), (xs[-1], gs[-1], 1)):
        w = tail_width_oct(g)
        t = (x - x0) * side / w                  # 0 = 점, 1 = 꼬리 끝
        m = (t >= 0) & (t < 1)
        out[m] = g * 0.5 * (1 + np.cos(np.pi * t[m]))
    return out


def clamp_point(points: list, i: int, f: float, g: float) -> tuple[float, float]:
    """i 번째 점을 (f, g) 로 옮길 때: 범위 안, 이웃 점과 POINT_MIN_GAP_OCT 이상 떨어지게 (순서 유지)."""
    f = float(np.clip(f, *POINT_F_RANGE))
    g = float(np.clip(g, *POINT_DB_RANGE))
    gap = 2 ** POINT_MIN_GAP_OCT
    if i > 0:
        f = max(f, points[i - 1][0] * gap)
    if i + 1 < len(points):
        f = min(f, points[i + 1][0] / gap)
    return round(f, 1), round(g, 2)


# ---------- 취향 탭: 프리셋 값 후보 ----------
PRESET_MERGE_DB = 1.0    # 이보다 가까운 프리셋 값은 하나로 (C3 8.6 / C4 9.0 처럼 들어서 구분이 안 됨)


def preset_levels(values: list[float]) -> list[float]:
    """프리셋 값들 → 정렬된 후보 값 (PRESET_MERGE_DB 안쪽은 평균으로 합침)."""
    out: list[list[float]] = []
    for v in sorted(values):
        if out and v - out[-1][-1] < PRESET_MERGE_DB:
            out[-1].append(v)
        else:
            out.append([v])
    return [round(sum(g) / len(g), 2) for g in out]


def level_at(levels: list[float], idx: float) -> float:
    """인덱스(‘차이 없음’이면 x.5)의 값."""
    lo = int(idx)
    hi = min(lo + 1, len(levels) - 1)
    t = idx - lo
    return levels[lo] * (1 - t) + levels[hi] * t


MEAS_TARGET_HEAD = "* DDALKKAK EQ target from measurement"


def is_measurement_target(path) -> bool:
    """'타겟 불러오기'로 다른 기기의 측정에서 만든 타겟 파일인지 (첫 줄 주석으로 판단)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.readline().startswith(MEAS_TARGET_HEAD)
    except OSError:
        return False


def measurement_target_text(curves: list, source: str = "") -> str:
    """다른 기기의 측정(L/R)을 타겟 txt 로: 채널 평균, 1kHz = 0dB. 첫 줄은 출처 주석."""
    from .fr import average_channels, normalize_at
    y = normalize_at(average_channels([np.asarray(c, float) for c in curves]))
    head = MEAS_TARGET_HEAD + (f": {source}" if source else "")
    return head + "\n" + "\n".join(f"{f:.4f}\t{v:.3f}" for f, v in zip(GRID, y)) + "\n"
