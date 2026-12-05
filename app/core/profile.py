"""기기별 프로필 저장/불러오기 (JSON)."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from pathlib import Path

from .filters import Biquad
from .targets import Pref
from .calibration import EarOffsets
from . import paths

# 5: MoA 계열은 기기 보정이 'MoA 평균'으로 선보정 (예전 ≤4: DF 로 맞추고 MoA 셸프를 취향 필터로 따로 얹음)
PROFILE_VERSION = 5


@dataclass
class Profile:
    name: str = "새 프로필"
    rig: str = "5128"
    kind: str = "IEM"
    tilt: float = 0.0
    autoeq: dict = field(default_factory=dict)
    target_name: str = ""
    measurement_files: list[str] = field(default_factory=list)
    measurement_source: str = ""        # 화면 표시용 출처 (예: Squiglink 기기 · 사이트)
    measurement_db: list[float] = field(default_factory=list)   # GRID 위 값 (원본 파일 없어도 복원)
    device_fit: list[Biquad] = field(default_factory=list)
    pref: Pref = field(default_factory=Pref)
    ear: EarOffsets = field(default_factory=EarOffsets)
    moa_trials: list[dict] = field(default_factory=list)
    group_result: str | None = None
    measurement_channels_db: list[list[float]] = field(default_factory=list)   # 파일별 (L/R)
    meas_pick: int = -1                     # -1 = 평균
    balance: dict = field(default_factory=dict)
    ear_uncertain: list[str] = field(default_factory=list)
    ear_notches: list[float] = field(default_factory=list)
    # 개인화 기록 (결과 비교표용): {"passes": n, "trials": {키: {바퀴: x}}, "review": {키: keep/drop/redo}, "before": {키: dB}}
    ear_log: dict = field(default_factory=dict)
    target_points: list[tuple[float, float]] = field(default_factory=list)          # 적용된 점 편집 (Hz, dB)
    target_points_pending: list[tuple[float, float]] = field(default_factory=list)  # 편집 중 (AutoEQ 전)
    spatial: dict = field(default_factory=dict)            # HRTF 크로스피드 {"on", "room", "amount": 리버브 양 %, "width"·"shadow": 머리 크기 -2~2}
    version: int = PROFILE_VERSION          # 읽어 온 파일의 형식 버전 (예전 프로필 호환 처리에 씀)

    def to_dict(self) -> dict:
        return {
            "version": PROFILE_VERSION,
            "target_points": [[round(f, 1), round(g, 2)] for f, g in self.target_points],
            "target_points_pending": [[round(f, 1), round(g, 2)] for f, g in self.target_points_pending],
            "name": self.name,
            "rig": self.rig,
            "kind": self.kind,
            "tilt": self.tilt,
            "autoeq": self.autoeq,
            "target_name": self.target_name,
            "measurement_files": self.measurement_files,
            "measurement_source": self.measurement_source,
            "measurement_db": [round(v, 3) for v in self.measurement_db],
            "device_fit": [f.to_dict() for f in self.device_fit],
            "pref": self.pref.to_dict(),
            "ear": self.ear.to_dict(),
            "ear_fc": dict(self.ear.fc),
            "ear_uncertain": list(self.ear_uncertain),
            "ear_notches": [round(f) for f in self.ear_notches],
            "ear_log": self.ear_log,
            "measurement_channels_db": [[round(v, 3) for v in c] for c in self.measurement_channels_db],
            "meas_pick": self.meas_pick,
            "balance": dict(self.balance),
            "moa_trials": self.moa_trials,
            "group_result": self.group_result,
            "spatial": dict(self.spatial),
        }

    @staticmethod
    def from_dict(d: dict) -> "Profile":
        return Profile(
            name=d.get("name", "프로필"),
            rig=d.get("rig", "5128"),
            kind=d.get("kind", "IEM"),
            tilt=float(d.get("tilt", 0.0)),
            autoeq=dict(d.get("autoeq", {})),
            target_name=d.get("target_name", ""),
            measurement_files=list(d.get("measurement_files", [])),
            measurement_source=str(d.get("measurement_source", "") or ""),
            measurement_db=[float(v) for v in d.get("measurement_db", [])],
            device_fit=[Biquad.from_dict(x) for x in d.get("device_fit", [])],
            pref=Pref.from_dict(d.get("pref", {})),
            ear=EarOffsets.from_dict(d.get("ear", {}), d.get("ear_fc", {})),
            ear_uncertain=[str(k) for k in d.get("ear_uncertain", [])],
            ear_notches=[float(f) for f in d.get("ear_notches", [])],
            ear_log=dict(d.get("ear_log") or {}),
            measurement_channels_db=[[float(v) for v in c] for c in d.get("measurement_channels_db", [])],
            meas_pick=int(d.get("meas_pick", -1)),
            balance={k: float(v) for k, v in d.get("balance", {}).items()},
            moa_trials=list(d.get("moa_trials", [])),
            group_result=d.get("group_result"),
            version=int(d.get("version", 1) or 1),
            target_points=_points(d.get("target_points", [])),
            # 예전(v3) 프로필엔 없음. 편집 중 값이 없으면 적용된 값과 같게
            target_points_pending=_points(d.get("target_points_pending", d.get("target_points", []))),
            spatial={"on": bool((d.get("spatial") or {}).get("on", False)),
                     "room": bool((d.get("spatial") or {}).get("room", False)),
                     "amount": int(min(100, max(0, float((d.get("spatial") or {}).get("amount", 50))))),
                     "width": int(min(2, max(-2, int((d.get("spatial") or {}).get("width", 0))))),
                     "shadow": int(min(2, max(-2, int((d.get("spatial") or {}).get("shadow", 0)))))},
        )


def _points(raw) -> list[tuple[float, float]]:
    out = []
    for p in raw or []:
        try:
            f, g = float(p[0]), float(p[1])
        except (TypeError, ValueError, IndexError):
            continue
        if 20 <= f <= 20000:
            out.append((f, g))
    return sorted(out)


def safe_filename(name: str) -> str:
    s = re.sub(r'[\\/:*?"<>|]+', "_", name).strip().strip(".")
    return s or "profile"


def save_profile(p: Profile, folder: Path | None = None) -> Path:
    path = profile_path(p.name, folder)
    path.write_text(json.dumps(p.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def save_profile_to(p: Profile, path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(p.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def profile_path(name: str, folder: Path | None = None) -> Path:
    return (folder or paths.profiles_dir()) / f"{safe_filename(name)}.json"


def delete_profile(path: Path):
    Path(path).unlink(missing_ok=True)


def load_profile(path: Path) -> Profile:
    return Profile.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def list_profiles(folder: Path | None = None) -> list[Path]:
    folder = folder or paths.profiles_dir()
    return sorted(folder.glob("*.json"))
