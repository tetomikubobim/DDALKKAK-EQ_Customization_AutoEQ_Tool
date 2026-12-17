"""
월페이퍼 엔진에게 월페이퍼를 '따로 뜬 창'에 그리게 하고, 그 창을 안 보이게 숨겨 둠 (Windows 전용, Qt 없음).

공식 명령(help.wallpaperengine.io → Command Line Controls): wallpaper64.exe -control openWallpaper -file … -playInWindow 이름.
바탕화면의 월페이퍼 · 엔진 설정은 건드리지 않음. 닫을 때도 closeWallpaper 명령 대신 이 창 하나에만 WM_CLOSE.
숨기는 방법: 투명도 0 + 클릭 통과 + 작업 표시줄에 안 나옴. 투명도가 0 이어도 DWM 축소판(app/ui/backdrop.py)에는 제대로 나옴.
"""
from __future__ import annotations

import ctypes as C
import json
import subprocess
import sys
import time
from pathlib import Path

NAME = "DDALKKAK_EQ_BG"
CLASS = "WPEOverlappedWallpaper"
OPEN_TIMEOUT_S = 20.0
GWL_EXSTYLE = -20
EX_HIDDEN = 0x80000 | 0x80 | 0x20 | 0x08000000       # LAYERED · TOOLWINDOW · TRANSPARENT(클릭 통과) · NOACTIVATE
SWP_NOACTIVATE, SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_ASYNC = 0x10, 0x1, 0x2, 0x4, 0x4000
HWND_BOTTOM, HWND_TOP = 1, 0
_closing = 0                                          # 마지막으로 닫으라고 한 창

if sys.platform == "win32":
    import ctypes.wintypes as W
    _u = C.WinDLL("user32", use_last_error=True)      # 공용 windll 의 argtypes 를 안 건드리게 따로
    _k = C.WinDLL("kernel32", use_last_error=True)
    _u.FindWindowW.argtypes, _u.FindWindowW.restype = [W.LPCWSTR, W.LPCWSTR], W.HWND
    _u.SetWindowPos.argtypes = [W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT]
    _u.GetWindowLongW.argtypes, _u.SetWindowLongW.argtypes = [W.HWND, C.c_int], [W.HWND, C.c_int, C.c_long]
    _u.SetLayeredWindowAttributes.argtypes = [W.HWND, W.COLORREF, C.c_ubyte, W.DWORD]
    _u.ShowWindow.argtypes, _u.IsWindow.argtypes = [W.HWND, C.c_int], [W.HWND]
    _u.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
    _u.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    _k.CreateToolhelp32Snapshot.restype = W.HANDLE
    _k.OpenProcess.restype = W.HANDLE
    _k.CloseHandle.argtypes = [W.HANDLE]

    class _PE(C.Structure):
        _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("pid", W.DWORD), ("heap", C.c_size_t), ("mod", W.DWORD),
                    ("threads", W.DWORD), ("ppid", W.DWORD), ("pri", C.c_long), ("flags", W.DWORD), ("exe", W.WCHAR * 260)]


def running_exe(engine: Path | None) -> Path | None:
    """지금 켜져 있는 월페이퍼 엔진의 실행 파일 (명령은 켜져 있는 쪽 — 32/64 비트 — 으로 보내야 함)."""
    if sys.platform != "win32" or engine is None:
        return None
    snap = _k.CreateToolhelp32Snapshot(2, 0)
    e = _PE()
    e.dwSize = C.sizeof(e)
    names = set()
    ok = _k.Process32FirstW(W.HANDLE(snap), C.byref(e))
    while ok:
        names.add(e.exe.lower())
        ok = _k.Process32NextW(W.HANDLE(snap), C.byref(e))
    _k.CloseHandle(snap)
    return next((engine / n for n in ("wallpaper64.exe", "wallpaper32.exe") if n in names and (engine / n).is_file()), None)


def start_engine(engine: Path) -> bool:
    import os
    exe = next((engine / n for n in ("wallpaper64.exe", "wallpaper32.exe") if (engine / n).is_file()), None)
    if exe is None:
        return False
    os.startfile(str(exe))                                        # noqa: S606
    return True


def open_command(exe: Path, project: str, x: int, y: int, w: int, h: int) -> list[str]:
    return [str(exe), "-control", "openWallpaper", "-file", str(project), "-playInWindow", NAME,
            "-width", str(w), "-height", str(h), "-x", str(x), "-y", str(y), "-borderless"]


def property_command(exe: Path, props: dict) -> str:
    """-properties 는 RAW~( … )~END 로 감싼 JSON (공식 문서의 형식) — 따옴표를 또 감싸면 안 돼서 문자열 그대로."""
    return f'"{exe}" -control applyProperties -properties RAW~({json.dumps(props)})~END -location "{NAME}"'


def _run(cmd):
    subprocess.run(cmd, timeout=OPEN_TIMEOUT_S, creationflags=0x08000000, check=False,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def find() -> int:
    return int(_u.FindWindowW(CLASS, NAME) or 0) if sys.platform == "win32" else 0


def alive(hwnd: int) -> bool:
    return bool(hwnd) and find() == hwnd


def conceal(hwnd: int):
    ex = _u.GetWindowLongW(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF
    if ex & EX_HIDDEN != EX_HIDDEN:
        _u.SetWindowLongW(hwnd, GWL_EXSTYLE, C.c_long((ex | EX_HIDDEN) & 0xFFFFFFFF).value)
    _u.SetLayeredWindowAttributes(hwnd, 0, 0, 2)
    _u.ShowWindow(hwnd, 0)                                        # 숨겼다 다시 보여야 작업 표시줄 단추가 사라짐
    _u.ShowWindow(hwnd, 8)


def set_hit(hwnd: int, on: bool):
    """마우스를 이 창이 받을지. 여전히 안 보임 (투명도 1/255 — 0 이면 클릭이 안 걸림)."""
    ex = _u.GetWindowLongW(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF
    _u.SetLayeredWindowAttributes(hwnd, 0, 1 if on else 0, 2)
    _u.SetWindowLongW(hwnd, GWL_EXSTYLE, C.c_long((ex & ~0x20 if on else ex | 0x20) & 0xFFFFFFFF).value)


def cursor() -> tuple[int, int]:
    p = W.POINT()
    _u.GetCursorPos(C.byref(p))
    return p.x, p.y


def move(hwnd: int, x: int, y: int):
    _u.SetWindowPos(hwnd, None, x, y, 0, 0, SWP_NOACTIVATE | SWP_NOSIZE | SWP_NOZORDER | SWP_ASYNC)


def open_window(exe: Path, project: str, rect: tuple[int, int, int, int], props: dict | None = None) -> int:
    """월페이퍼를 숨긴 창에 엶 → 창 번호 (이미 있으면 그 창의 그림만 바뀜). 실패하면 0. 오래 걸림 → 스레드에서."""
    x, y, w, h = rect
    end = time.monotonic() + 3
    while _closing and _u.IsWindow(_closing) and time.monotonic() < end:      # 방금 닫으라고 한 창이 사라진 뒤에
        time.sleep(0.02)
    had = find()
    import threading
    th = threading.Thread(target=_run, args=(open_command(exe, project, x, y, w, h),), daemon=True)
    th.start()
    end = time.monotonic() + OPEN_TIMEOUT_S
    hwnd = had
    while not hwnd and time.monotonic() < end:
        hwnd = find()
        if not hwnd:
            time.sleep(0.002)                                     # 뜨자마자 숨기려고 촘촘히
    if not hwnd:
        return 0
    if not had:
        conceal(hwnd)
    th.join(max(0.0, end - time.monotonic()))
    apply_props(exe, {**(props or {}), "volume": 0})
    return hwnd


def apply_props(exe: Path, props: dict):
    """우리 창의 월페이퍼에만 옵션을 보냄 (volume 0 = 소리 끔. 바탕화면 월페이퍼는 그대로)."""
    try:
        _run(property_command(exe, props))
    except (OSError, subprocess.SubprocessError):
        pass


def place(hwnd: int, x: int, y: int, w: int, h: int, after: int = HWND_BOTTOM):
    if after == HWND_TOP:              # 다른 프로그램의 창은 그냥 '맨 위로'가 안 먹음 → 항상 위로 했다가 바로 풂
        for z in (-1, -2):
            _u.SetWindowPos(hwnd, z, x, y, w, h, SWP_NOACTIVATE)
        return
    _u.SetWindowPos(hwnd, after, x, y, w, h, SWP_NOACTIVATE | SWP_ASYNC)


def close(hwnd: int = 0):
    """우리 창만 닫음 (번호가 없으면 이름으로 찾아서 — 지난번에 못 닫고 끝난 것)."""
    global _closing
    hwnd = hwnd if hwnd and alive(hwnd) else find()
    if hwnd:
        _closing = hwnd
        _u.PostMessageW(hwnd, 0x10, 0, 0)
