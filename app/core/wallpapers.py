"""
창 배경으로 쓸 월페이퍼 목록: 직접 넣은 영상 파일 + Steam '월페이퍼 엔진'에서 구독한 것 (읽기만 함).

월페이퍼 하나 = 폴더 하나 + project.json (title · type · file · preview · general.supportsaudioprocessing …).
- video: 파일을 앱이 직접 틂 (월페이퍼 엔진이 꺼져 있어도 됨)
- scene · web · preset: 월페이퍼 엔진만 그릴 수 있음 → app/core/we_window.py 로 엔진에게 그리게 함
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

WE_APP_ID = "431960"
VIDEO_EXT = (".mp4", ".webm", ".mkv", ".mov", ".avi", ".wmv", ".m4v")
KIND_LABELS = {"video": "영상", "scene": "씬", "web": "웹", "preset": "프리셋"}


@dataclass(frozen=True)
class Wallpaper:
    id: str                     # 저장 · 비교용 (영상 파일 경로 또는 project.json 경로)
    title: str
    kind: str                   # video | scene | web | preset
    file: str                   # video: 영상 파일. 나머지: project.json
    preview: str = ""
    audio: bool = False         # 음악에 반응
    mine: bool = False          # 직접 넣은 파일

    @property
    def needs_engine(self) -> bool:
        return self.kind != "video"

    @property
    def exists(self) -> bool:
        return Path(self.file).is_file()


# ---------------- 월페이퍼 엔진 찾기 ----------------
def steam_dir() -> Path | None:
    if sys.platform != "win32":
        return None
    import winreg
    for root, key, name in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
        try:
            with winreg.OpenKey(root, key) as k:
                p = Path(winreg.QueryValueEx(k, name)[0])
                if p.is_dir():
                    return p
        except OSError:
            pass
    return None


def libraries(steam: Path) -> list[Path]:
    """Steam 라이브러리 폴더들 (steamapps 가 든 폴더)."""
    out = [Path(steam)]
    try:
        text = (Path(steam) / "steamapps" / "libraryfolders.vdf").read_text("utf-8", "replace")
    except OSError:
        text = ""
    for p in re.findall(r'"path"\s+"(.+?)"', text):
        q = Path(p.replace("\\\\", "\\"))
        if all(str(q).lower() != str(x).lower() for x in out):
            out.append(q)
    return out


def is_engine_dir(p: Path) -> bool:
    return any((p / f"wallpaper{b}.exe").is_file() for b in (64, 32))


def find_engine() -> Path | None:
    s = steam_dir()
    for lib in libraries(s) if s else []:
        d = lib / "steamapps" / "common" / "wallpaper_engine"
        if is_engine_dir(d):
            return d
    return None


def normalize_engine_dir(text: str) -> Path | None:
    """사용자가 준 경로(폴더 · exe · 따옴표 · Steam 폴더) → wallpaper_engine 폴더. 아니면 None."""
    t = str(text or "").strip().strip('"').strip()
    if not t:
        return None
    p = Path(t)
    for d in (p, p.parent, p / "wallpaper_engine", p / "steamapps" / "common" / "wallpaper_engine",
              p / "common" / "wallpaper_engine"):
        if is_engine_dir(d):
            return d
    return None


def workshop_dirs(engine: Path) -> list[Path]:
    """구독한 월페이퍼가 있는 폴더들 (엔진이 설치된 라이브러리 먼저, 다른 라이브러리도)."""
    libs = []
    if len(engine.parents) >= 3 and engine.parent.name.lower() == "common":
        libs.append(engine.parents[2])
    s = steam_dir()
    if s:
        libs += libraries(s)
    out, seen = [], set()
    for lib in libs:
        d = lib / "steamapps" / "workshop" / "content" / WE_APP_ID
        if str(d).lower() not in seen and d.is_dir():
            seen.add(str(d).lower())
            out.append(d)
    return out


# ---------------- 목록 ----------------
def read_project(folder: Path) -> Wallpaper | None:
    """폴더 하나 → 월페이퍼 (project.json 이 없거나 못 읽으면 None)."""
    pj = folder / "project.json"
    try:
        d = json.loads(pj.read_text("utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict):
        return None
    file = str(d.get("file") or "")
    kind = str(d.get("type") or "").lower()
    if kind not in KIND_LABELS:
        kind = "preset" if d.get("dependency") and not file else "scene" if file.lower().endswith(".json") else ""
    if kind == "video" and not (folder / file).is_file():
        return None
    if not kind:                                   # 실행 프로그램(application) 등은 안 다룸
        return None
    gen = d.get("general") if isinstance(d.get("general"), dict) else {}
    pv = folder / str(d.get("preview") or "preview.jpg")
    return Wallpaper(str(pj), str(d.get("title") or folder.name).strip(), kind,
                     str(folder / file) if kind == "video" else str(pj),
                     str(pv) if pv.is_file() else "", bool(gen.get("supportsaudioprocessing")))


def scan_engine(engine: Path) -> list[Wallpaper]:
    """구독한 것 + 내가 만든 것 + 기본으로 든 것. 이름순."""
    groups = [workshop_dirs(engine), [engine / "projects" / "myprojects"], [engine / "projects" / "defaultprojects"]]
    out = []
    for dirs in groups:
        items = []
        for d in dirs:
            try:
                subs = [x for x in d.iterdir() if x.is_dir()]
            except OSError:
                continue
            items += [w for w in map(read_project, subs) if w is not None]
        out += sorted(items, key=lambda w: w.title.lower())
    return out


def saved_props(engine: Path | None, project: str) -> dict:
    """월페이퍼 엔진에서 사용자가 이 월페이퍼에 바꿔 둔 옵션 (config.json 을 읽기만 함). 우리 창에는 저절로 안 따라와서 직접 보냄."""
    try:
        cfg = json.loads((Path(engine) / "config.json").read_text("utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return {}
    folder = str(Path(project).parent).replace("\\", "/").lower()
    for user in cfg.values() if isinstance(cfg, dict) else ():
        wp = user.get("wproperties") if isinstance(user, dict) else None
        for path, monitors in (wp.items() if isinstance(wp, dict) else ()):
            if str(path).replace("\\", "/").lower().rsplit("/", 1)[0] != folder or not isinstance(monitors, dict):
                continue
            for props in monitors.values():
                if isinstance(props, dict) and props:
                    return {k: v for k, v in props.items() if isinstance(v, (bool, int, float, str))}
    return {}


def from_file(path: str) -> Wallpaper:
    return Wallpaper(str(path), Path(path).stem, "video", str(path), mine=True)


def load_one(wid: str) -> Wallpaper | None:
    """저장해 둔 id → 월페이퍼 (목록을 다 읽지 않고). 없어졌으면 None."""
    p = Path(wid or "")
    if not wid or not p.is_file():
        return None
    return read_project(p.parent) if p.name.lower() == "project.json" else from_file(wid)


def search(items: list[Wallpaper], query: str = "", kind: str | None = None, audio: bool = False) -> list[Wallpaper]:
    toks = query.lower().split()
    return [w for w in items if (kind is None or w.kind == kind) and (w.audio or not audio)
            and all(t in w.title.lower() for t in toks)]
