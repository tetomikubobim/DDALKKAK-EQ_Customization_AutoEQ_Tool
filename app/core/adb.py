"""
폰 권한 설정 (USB): 폰 앱이 '재생 중인 소리 목록'을 읽게 DUMP 권한을 줌 (adb shell pm grant).
- adb 는 PATH · Android SDK · 앱 폴더에서 찾고, 없으면 Google 공식 platform-tools 를 사용자 폴더에 받아서 씀 (동의 후)
- 폰: 개발자 옵션 → USB 디버깅 켜고, PC 연결 때 뜨는 'USB 디버깅 허용'에서 허용해야 함
"""
from __future__ import annotations

import os
import shutil
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import paths

PACKAGE = "com.ddalkkak.eq"
PERMISSION = "android.permission.DUMP"
PLATFORM_TOOLS_URL = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0       # CREATE_NO_WINDOW (콘솔 창 안 뜨게)


def _tools_dir() -> Path:
    return paths.user_dir() / "platform-tools"


def find_adb() -> Path | None:
    """adb.exe 위치 (없으면 None)."""
    exe = "adb.exe" if os.name == "nt" else "adb"
    cands = [_tools_dir() / exe]
    w = shutil.which("adb")
    if w:
        cands.append(Path(w))
    for env in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if os.environ.get(env):
            cands.append(Path(os.environ[env]) / "platform-tools" / exe)
    if os.environ.get("LOCALAPPDATA"):
        cands.append(Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk" / "platform-tools" / exe)
    for c in cands:
        if c.is_file():
            return c
    return None


def download_adb(progress=None) -> Path:
    """Google 공식 platform-tools(약 7MB)를 사용자 폴더에 받아 풂 → adb 경로."""
    from .update import _open
    d = _tools_dir().parent
    zpath = d / "platform-tools.zip.part"
    with _open(PLATFORM_TOOLS_URL, timeout=60.0) as r, open(zpath, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if progress:
                progress(got, total)
    try:
        with zipfile.ZipFile(zpath) as z:
            root = d.resolve()
            for info in z.infolist():
                t = (d / info.filename).resolve()
                if not str(t).startswith(str(root) + os.sep):
                    raise IOError(f"zip 안에 이상한 경로가 있어요: {info.filename}")
            z.extractall(d)
    finally:
        zpath.unlink(missing_ok=True)
    adb = find_adb()
    if adb is None:
        raise IOError("platform-tools 를 풀었는데 adb 가 없어요")
    return adb


def _run(adb: Path, *args: str, timeout: float = 15.0) -> tuple[int, str]:
    p = subprocess.run([str(adb), *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=timeout, creationflags=_NO_WINDOW)
    return p.returncode, (p.stdout + p.stderr).strip()


@dataclass
class Device:
    serial: str
    state: str          # device | unauthorized | offline
    model: str = ""


def devices(adb: Path) -> list[Device]:
    _run(adb, "start-server", timeout=20)
    _, out = _run(adb, "devices", "-l")
    res = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2 or parts[0] == "*":
            continue
        model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
        res.append(Device(parts[0], parts[1], model.replace("_", " ")))
    return res


def grant(adb: Path, serial: str) -> tuple[bool, str]:
    """(성공, 안내 문구)."""
    code, out = _run(adb, "-s", serial, "shell", "pm", "path", PACKAGE)
    if code != 0 or "package:" not in out:
        return False, "폰에 딸깍 EQ 앱이 없어요. 앱을 먼저 설치해 주세요."
    code, out = _run(adb, "-s", serial, "shell", "pm", "grant", PACKAGE, PERMISSION)
    if code != 0:
        return False, f"권한을 주지 못했어요: {out or code}"
    code, out = _run(adb, "-s", serial, "shell", "dumpsys", "package", PACKAGE)
    ok = f"{PERMISSION}: granted=true" in out
    return ok, ("권한을 줬어요. 폰 앱에서 EQ 를 켜면 유튜브 같은 앱에도 걸려요. USB 디버깅은 이제 꺼도 돼요."
                if ok else "명령은 보냈는데 권한이 확인되지 않아요. 폰을 다시 연결해서 한 번 더 해 주세요.")
