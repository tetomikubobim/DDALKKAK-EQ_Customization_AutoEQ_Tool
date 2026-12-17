"""
처리 체인 설정(chains.json)의 백업: %APPDATA%\\DDALKKAK_EQ\\backup

- chains.last.json            마지막으로 저장한 설정 — chains.json 이 깨졌을 때 여기서 되살림
- chains-날짜-시각.json       바꾸기 전 설정. 10분에 하나까지, 최근 10개 + 그 앞은 하루에 하나씩 14일
- chains.broken-….json        못 읽은 chains.json (최근 3개)

백업을 못 해도 저장은 그대로 되어야 하므로 쓰는 쪽은 오류를 삼킴. chains.json 자체는 건드리지 않음.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from . import paths

LAST = "chains.last.json"
EVERY_S = 600
KEEP_RECENT, KEEP_DAYS, KEEP_BROKEN = 10, 14, 3
_NAME = re.compile(r"^chains-(\d{8}-\d{6})\.json$")


@dataclass
class Snapshot:
    path: Path
    when: float          # 이 설정을 마지막으로 쓰던 때
    blocks: int
    devices: list        # 블록이 있는 장치 이름


def folder() -> Path:
    return paths.user_dir() / "backup"


def _write(p: Path, data: bytes):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)


def _files() -> list[tuple[float, Path]]:
    """날짜가 붙은 백업, 새것부터."""
    out = []
    try:
        for p in folder().iterdir():
            m = _NAME.match(p.name)
            if m:
                out.append((time.mktime(time.strptime(m.group(1), "%Y%m%d-%H%M%S")), p))
    except (OSError, ValueError, OverflowError):
        pass
    return sorted(out, reverse=True)


def _count(setup) -> tuple[int, list[str]]:
    """(쓸모 있는 블록 수, 장치 이름). 비어 있는 Auto EQ 는 안 셈."""
    from . import chains, stems
    n, names = 0, []
    for c in setup.chains:
        k = sum(1 for b in chains.leaves(c.blocks) if not (b.kind == "profile" and b.params.get("ae") == {}))
        k += 0 if stems.is_default(c.stems) else 1
        if k:
            n += k
            names.append("모든 장치" if not c.device else c.name or c.device)
    return n, names


def before_save(current: Path, new_text: str, force: bool = False):
    """chains.json 을 덮어쓰기 전에: 지금 것을 백업. force = 시간과 상관없이 (되돌리기 직전)."""
    try:
        old = current.read_text("utf-8")
        if old == new_text:
            return
        files = _files()
        if files:
            if not force and 0 <= time.time() - files[0][1].stat().st_mtime < EVERY_S:
                return
            if files[0][1].read_text("utf-8") == old:
                return
        from . import chains
        if not _count(chains.parse(old, current.parent))[0]:
            return                                        # 아무것도 없는 설정
        when = current.stat().st_mtime
        p = folder() / f"chains-{time.strftime('%Y%m%d-%H%M%S', time.localtime(when))}.json"
        _write(p, old.encode("utf-8"))
        prune()
    except Exception:  # noqa: BLE001 — 처음 저장 · 깨진 파일 · 디스크 문제: 백업 없이 저장은 계속
        pass


def after_save(text: str):
    try:
        _write(folder() / LAST, text.encode("utf-8"))
    except OSError:
        pass


def prune():
    files = _files()
    days = set()
    for i, (t, p) in enumerate(files):
        if i < KEEP_RECENT:
            continue
        day = time.strftime("%Y%m%d", time.localtime(t))
        if day in days or time.time() - t > KEEP_DAYS * 86400:
            p.unlink(missing_ok=True)
        days.add(day)


def keep_broken(current: Path):
    """못 읽은 chains.json 을 따로 남김 (나중에 손으로 고칠 수 있게)."""
    try:
        data = current.read_bytes()
        old = sorted(folder().glob("chains.broken-*.json")) if folder().is_dir() else []
        if not data.strip(b"\0 \r\n\t") or (old and old[-1].read_bytes() == data):
            return
        _write(folder() / f"chains.broken-{time.strftime('%Y%m%d-%H%M%S')}.json", data)
        for p in old[:max(0, len(old) + 1 - KEEP_BROKEN)]:
            p.unlink(missing_ok=True)
    except OSError:
        pass


def candidates() -> list[tuple[float, Path]]:
    """되살릴 때 볼 차례: 마지막 저장본 → 날짜 백업 새것부터."""
    out = []
    try:
        p = folder() / LAST
        out.append((p.stat().st_mtime, p))
    except OSError:
        pass
    return out + _files()


def snapshots(config_folder: Path) -> list[Snapshot]:
    """설정 창에 보여 줄 목록 (읽히는 것만, 새것부터)."""
    from . import chains
    out = []
    for when, p in _files():
        try:
            n, names = _count(chains.parse(p.read_text("utf-8"), config_folder))
        except Exception:  # noqa: BLE001
            continue
        out.append(Snapshot(p, when, n, names))
    return out
