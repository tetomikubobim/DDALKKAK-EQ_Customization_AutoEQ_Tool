"""화면 설정 (그래프 세로 범위 등): %APPDATA%/DDALKKAK_EQ/settings.json. 프로필과 상관없이 앱 전체에 적용."""
from __future__ import annotations

import json

from . import paths

_cache: dict | None = None


def _path():
    return paths.user_dir() / "settings.json"


def load() -> dict:
    global _cache
    if _cache is None:
        try:
            d = json.loads(_path().read_text(encoding="utf-8"))
            _cache = d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            _cache = {}
    return _cache


def get(key: str, default=None):
    return load().get(key, default)


def put(key: str, value) -> None:
    d = load()
    d[key] = value
    try:
        _path().write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
