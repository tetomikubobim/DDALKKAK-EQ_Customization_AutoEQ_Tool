"""
앱별 자동 전환: 모드에 정해 둔 프로그램(exe 이름)이 켜지면 그 모드로, 꺼지면 원래 모드로. Qt 없음.

- 여러 개가 켜져 있으면 나중에 켠 것. 그것을 끄면 아직 켜져 있는 앞의 것, 다 끄면 원래 모드.
- 그사이 사용자가 직접 바꾸면 그쪽이 이김: 그 프로그램을 껐다 다시 켤 때까지 안 끼어듦.
"""
from __future__ import annotations

import ctypes as C
import sys
from dataclasses import dataclass, field

from . import chains

if sys.platform == "win32":
    import ctypes.wintypes as W
    _k = C.WinDLL("kernel32", use_last_error=True)
    _u = C.WinDLL("user32", use_last_error=True)

    class _PE(C.Structure):
        _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("pid", W.DWORD), ("heap", C.c_size_t), ("mod", W.DWORD),
                    ("threads", W.DWORD), ("ppid", W.DWORD), ("pri", C.c_long), ("flags", W.DWORD), ("exe", W.WCHAR * 260)]

    _k.CreateToolhelp32Snapshot.argtypes, _k.CreateToolhelp32Snapshot.restype = [W.DWORD, W.DWORD], W.HANDLE
    _k.Process32FirstW.argtypes = _k.Process32NextW.argtypes = [W.HANDLE, C.POINTER(_PE)]
    _k.CloseHandle.argtypes = [W.HANDLE]
    _PROC = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    _u.EnumWindows.argtypes = [_PROC, W.LPARAM]
    _u.IsWindowVisible.argtypes = _u.GetWindowTextLengthW.argtypes = [W.HWND]
    _u.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
    _u.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]


def processes() -> dict[int, str] | None:
    """켜져 있는 프로그램 {pid: exe 이름}. 못 읽으면 None (꺼진 것으로 여기지 않게)."""
    if sys.platform != "win32":
        return None
    snap = _k.CreateToolhelp32Snapshot(2, 0)
    if not snap or snap == C.c_void_p(-1).value:
        return None
    out, e = {}, _PE()
    e.dwSize = C.sizeof(e)
    ok = _k.Process32FirstW(snap, C.byref(e))
    while ok:
        out[e.pid] = e.exe
        ok = _k.Process32NextW(snap, C.byref(e))
    _k.CloseHandle(snap)
    return out or None


def running() -> set[str] | None:
    ps = processes()
    return {x.lower() for x in ps.values()} if ps is not None else None


def windowed() -> list[tuple[str, str]]:
    """창이 떠 있는 프로그램 [(exe 이름, 창 제목)] — 고르기 목록용."""
    ps = processes()
    if not ps:
        return []
    found: dict[str, tuple[str, str]] = {}

    def each(h, _l):
        n = _u.GetWindowTextLengthW(h) if _u.IsWindowVisible(h) else 0
        if n:
            pid, buf = W.DWORD(), C.create_unicode_buffer(n + 1)
            _u.GetWindowThreadProcessId(h, C.byref(pid))
            _u.GetWindowTextW(h, buf, n + 1)
            exe = ps.get(pid.value, "")
            if exe and exe.lower() not in SKIP:
                found.setdefault(exe.lower(), (exe, buf.value))
        return True
    _u.EnumWindows(_PROC(each), 0)
    return sorted(found.values(), key=lambda x: x[0].lower())


SKIP = {"explorer.exe", "textinputhost.exe", "applicationframehost.exe", "shellexperiencehost.exe", "searchhost.exe",
        "startmenuexperiencehost.exe", "systemsettings.exe", "ddalkkak_eq.exe"}


def label(exe: str) -> str:
    return exe[:-4] if exe.lower().endswith(".exe") else exe


def set_apps(chain: "chains.Chain", mode: "chains.Mode", apps: list[str]):
    """이 모드의 프로그램. 같은 장치에서 한 프로그램은 모드 하나에만 — 다른 모드에 있던 것은 옮겨 옴."""
    mode.apps = list({a.strip().lower(): a.strip() for a in apps if a.strip()}.values())
    mine = {a.lower() for a in mode.apps}
    for m in chain.modes:
        if m is not mode:
            m.apps = [a for a in m.apps if a.lower() not in mine]


@dataclass
class _State:
    order: list = field(default_factory=list)          # 저절로 켠 모드 (켜진 차례)
    seen: set = field(default_factory=set)             # 지난번에 프로그램이 켜져 있던 모드
    back: str = ""                                     # 다 끄면 돌아갈 모드
    last: str = ""                                     # 우리가 마지막으로 켠 모드


class AutoMode:
    def __init__(self, saved: dict | None = None):
        """saved = {장치: 원래 모드} — 프로그램이 켜진 채로 앱을 껐다 켰을 때 원래 모드를 잊지 않게."""
        self._saved = {str(k): v for k, v in saved.items() if isinstance(v, str)} if isinstance(saved, dict) else {}
        self._st: dict[str, _State] = {}

    def saved(self) -> dict:
        return {**self._saved, **{d: s.back for d, s in self._st.items() if s.order}}

    @staticmethod
    def used(setup: "chains.Setup") -> bool:
        return any(m.apps for c in setup.chains for m in c.modes)

    def step(self, setup: "chains.Setup", names: set[str]) -> list[tuple["chains.Chain", str]]:
        """켜져 있는 프로그램(소문자)을 보고 바꿀 것 [(체인, 모드 id)]. 부른 쪽이 바로 바꿔야 함."""
        out = []
        for c in setup.chains:
            if not c.modes:
                continue
            st = self._st.get(c.device)
            if st is None:
                st = self._st[c.device] = _State()
                back = self._saved.pop(c.device, None)
                if back is not None and any(m.id == c.mode and m.apps for m in c.modes):
                    st.order, st.seen, st.back, st.last = [c.mode], {c.mode}, back, c.mode
            run = [m.id for m in c.modes if any(a.lower() in names for a in m.apps)]
            if st.order and c.mode != st.last:         # 그사이 직접 바꿈
                st.order = []
            new = [i for i in run if i not in st.seen]
            st.seen = set(run)
            if not st.order and not new:
                continue
            if not st.order:
                st.back = c.mode
            st.order = [i for i in st.order if i in run] + new
            want = st.order[-1] if st.order else st.back
            kept = not st.order and c.away is not None and c.away.id == want      # 저장 안 한 상태로 (모드가 꺼져 있었어도)
            if not kept and not any(m.id == want for m in c.modes):
                want = c.mode                          # 원래 모드가 지워짐: 그대로 둠
            st.last = want
            if want != c.mode:
                out.append((c, want))
        return out
