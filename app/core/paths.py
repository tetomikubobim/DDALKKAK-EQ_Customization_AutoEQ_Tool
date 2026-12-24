"""번들 자원 경로와 사용자 데이터 경로."""
from __future__ import annotations

import os
import sys
import shutil
from pathlib import Path

APP_NAME = "DDALKKAK EQ"          # 영문 이름
APP_NAME_KO = "딸깍EQ"             # 한글 이름
APP_VERSION = "2.2.0"                 # 릴리스 태그(v1.0.0)와 같게 — 업데이트 확인이 이 값과 비교함
APP_TITLE = f"{APP_NAME} - {APP_NAME_KO}"
DATA_DIR_NAME = "DDALKKAK_EQ"     # %APPDATA% 폴더 · exe 이름 (공백 없이)
OLD_DATA_DIR_NAME = "PersonalEQ"  # 예전 이름 — 처음 실행 때 프로필 등을 새 폴더로 복사


def bundle_dir() -> Path:
    """PyInstaller로 묶였으면 _MEIPASS, 아니면 프로젝트 루트."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base)
    return Path(__file__).resolve().parents[2]


def assets_dir() -> Path:
    return bundle_dir() / "assets"


def _data_root() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))


def user_dir() -> Path:
    root = _data_root()
    d = root / DATA_DIR_NAME
    if not d.exists():
        old = root / OLD_DATA_DIR_NAME
        if old.is_dir():                 # 이름 바꾸기 전 데이터(프로필·음원 목록·사용자 타겟)를 그대로 가져옴
            try:
                shutil.copytree(old, d, ignore=shutil.ignore_patterns("crash.log", "fault.log"))
            except OSError:
                pass
    d.mkdir(parents=True, exist_ok=True)
    return d


def fault_log() -> Path:
    """파이썬 밖에서 죽은 자리를 적을 파일. 지난번에 적힌 것이 있으면 fault.prev.log 로 남겨 둠 (문제 보고서에 넣게)."""
    p = user_dir() / "fault.log"
    try:
        if p.stat().st_size:
            os.replace(p, p.with_name("fault.prev.log"))
    except OSError:                      # 처음이거나, 먼저 켜진 프로그램이 쓰는 중
        pass
    return p


def user_targets_dir() -> Path:
    d = user_dir() / "targets"
    for rig in ("5128", "GRAS", "711"):
        for kind in ("IEM", "HP"):
            (d / rig / kind).mkdir(parents=True, exist_ok=True)
    return d


def profiles_dir() -> Path:
    d = user_dir() / "profiles"
    d.mkdir(parents=True, exist_ok=True)
    return d
