"""
폰 설정 (USB)
- grant: 폰 앱이 '재생 중인 소리 목록'을 읽게 DUMP 권한을 줌 (adb shell pm grant)
- setup: 거기에 더해 '모든 앱 컨볼루션'(직접 캡처)을 켜고, 재부팅 뒤 폰 앱이 스스로 다시 켤 수 있게 앱의 디버깅 열쇠를 등록
- adb 는 PATH · Android SDK · 앱 폴더에서 찾고, 없으면 Google 공식 platform-tools 를 사용자 폴더에 받아서 씀 (동의 후)
- 폰: 개발자 옵션 → USB 디버깅 켜고, PC 연결 때 뜨는 'USB 디버깅 허용'에서 허용해야 함
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import paths

PACKAGE = "com.ddalkkak.eq"
PERMISSION = "android.permission.DUMP"
SETUP_RECEIVER = f"{PACKAGE}/.engine.DirectSetupReceiver"
SETUP_MIN_VERSION = 10400       # 폰 앱 v1.4.0 부터
SETUP_MIN_SDK = 33              # 안드로이드 13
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
    return ok, ("권한을 줬어요. 폰 앱에서 EQ 를 켜면 유튜브 같은 앱에도 걸려요."
                if ok else "명령은 보냈는데 권한이 확인되지 않아요. 폰을 다시 연결해서 한 번 더 해 주세요.")


def _status(adb: Path, serial: str, do: str = "") -> dict[str, str]:
    """폰 앱에 할 일을 알리고(key · start · end) 진행 상태를 받음: setup · granted · on. 답이 없으면 빈 dict."""
    args = ["-s", serial, "shell", "am", "broadcast", "-f", "32", "-n", SETUP_RECEIVER]      # 32 = 한 번도 안 연 앱도 받게
    try:
        _, out = _run(adb, *args, *(["--es", "do", do] if do else []))
    except subprocess.TimeoutExpired:
        return {}
    m = re.search(r'data="([^"]*)"', out)
    return dict(kv.split("=", 1) for kv in m.group(1).split(";") if "=" in kv) if m else {}


def _wait(adb: Path, serial: str, done, secs: float) -> dict[str, str]:
    """done(상태)가 참이 될 때까지 1초마다 물어봄. 시간이 지나면 마지막 상태."""
    st: dict[str, str] = {}
    end = time.monotonic() + secs
    while time.monotonic() < end:
        st = _status(adb, serial) or st
        if done(st):
            break
        time.sleep(1)
    return st


def _wait_device(adb: Path, serial: str) -> bool:
    try:
        return _run(adb, "-s", serial, "wait-for-device", timeout=30)[0] == 0
    except subprocess.TimeoutExpired:
        return False


def setup(adb: Path, serial: str, say=lambda text: None) -> tuple[bool, str]:
    """
    '모든 앱 컨볼루션' 켜기 → (성공, 안내 문구). say: 진행 안내 (다른 스레드에서 불러도 되는 함수).
    1) 권한 2) 앱 열쇠 등록 (폰 허용 창) 3) 폰 앱이 무선 디버깅으로 스스로 켜 봄 (폰 허용 창) = 재부팅 뒤에 할 일과 같음
    """
    def sh(*a: str, **kw) -> tuple[int, str]:
        return _run(adb, "-s", serial, "shell", *a, **kw)

    ok, msg = grant(adb, serial)
    if not ok:
        return False, msg
    sdk = sh("getprop", "ro.build.version.sdk")[1].strip()
    if not sdk.isdigit() or int(sdk) < SETUP_MIN_SDK:
        return False, "이 폰은 안드로이드 13 보다 낮아서 '모든 앱 컨볼루션'은 안 돼요. 재생 앱 찾기 권한은 줬어요."
    m = re.search(r"versionCode=(\d+)", sh("dumpsys", "package", PACKAGE)[1])
    if not m or int(m.group(1)) < SETUP_MIN_VERSION:
        return False, "폰의 딸깍 EQ 앱이 옛 버전이에요. 앱을 업데이트한 뒤 다시 눌러 주세요."
    code, out = sh("pm", "grant", PACKAGE, "android.permission.WRITE_SECURE_SETTINGS")
    if code != 0:
        return False, ("폰이 권한을 막았어요. 개발자 옵션에 'USB 디버깅(보안 설정)'이나 '권한 모니터링 사용 안 함'이 있으면 켜고 다시 해 주세요. "
                       f"({out or code})")
    sh("appops", "set", PACKAGE, "PROJECT_MEDIA", "allow")       # 스스로 못 켰을 때 쓰는 일반 재생 캡처의 동의 창을 줄임

    st = _status(adb, serial)
    if st.get("granted") == "1":
        if st.get("on") == "1":
            return True, "이미 켜져 있어요."
        sh("am", "force-stop", PACKAGE)                          # 이번 재부팅까지만 켜진 상태 → 처음부터 제대로
    sh("am", "start", "-n", f"{PACKAGE}/.ui.MainActivity")
    try:
        say("폰 화면에 'USB 디버깅을 허용할까요?'가 뜨면 '항상 허용'을 체크하고 허용해 주세요…")
        code, out = _run(adb, "-s", serial, "tcpip", "5555")     # 앱이 폰 안에서 접속할 문을 잠깐 엶
        time.sleep(2)
        if code != 0 or not _wait_device(adb, serial):
            return False, f"폰과 연결이 끊겼어요. 케이블을 다시 꽂고 한 번 더 해 주세요. ({out})"
        _status(adb, serial, "key")
        st = _wait(adb, serial, lambda s: s.get("setup", "").startswith(("key_ok", "fail")), 95)
    finally:
        try:
            _run(adb, "-s", serial, "usb")                       # 문을 닫음
        except subprocess.TimeoutExpired:
            pass
        time.sleep(2)
        back = _wait_device(adb, serial)
    if st.get("setup") != "key_ok":
        _status(adb, serial, "end")
        return False, "폰에서 허용을 확인하지 못했어요. 화면을 켜 두고 다시 눌러 주세요."
    if not back:
        return False, "폰과 연결이 끊겼어요. 케이블을 다시 꽂고 한 번 더 해 주세요."

    say("이번에는 '이 네트워크에서 무선 디버깅을 허용할까요?'가 떠요. '항상 허용'을 체크하고 허용해 주세요…")
    _status(adb, serial, "start")
    st = _wait(adb, serial, lambda s: s.get("granted") == "1" or s.get("setup", "").startswith("fail"), 110)
    if st.get("granted") != "1":
        _status(adb, serial, "end")
        return False, "폰이 무선 디버깅으로 접속하지 못했어요. 폰을 와이파이에 연결하고 다시 눌러 주세요 (모바일 데이터만으로는 안 돼요)."
    return True, "다 됐어요. 케이블을 빼도 돼요. 이제 스포티파이에도 컨볼루션이 걸리고, 재부팅해도 이 와이파이에서 저절로 다시 켜져요."
