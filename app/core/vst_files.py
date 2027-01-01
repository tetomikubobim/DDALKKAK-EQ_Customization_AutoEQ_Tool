"""플러그인이 저장해 둔 설정 안의 파일 · 폴더 경로 → 재생할 때 읽을 수 있는지.

엔진은 Windows 오디오 서비스(LOCAL SERVICE) 안에서 돌아서 문서 · 바탕화면 같은 내 폴더를 못 읽음. 편집 창은 내 계정으로
열리니 잘 되는 것처럼 보이고, 실제 재생에서만 소리가 없거나 (MIMO Room Processor) 효과가 빠짐.
파일 이름뿐 아니라 폴더만 저장하는 플러그인도 있어서 둘 다 찾음.
"""
from __future__ import annotations

import base64
import binascii
import ctypes
import html
import os
import re
import subprocess

SERVICE = "*S-1-5-19"                                     # LOCAL SERVICE
MAX_CHUNK = 32 << 20                                      # 이보다 긴 설정은 소리 자료라 안 봄
MAX_ENTRIES = 300                                         # 폴더 안을 살피는 파일 수
# 경로에 못 쓰는 글자 · 제어 문자에서 끝남
_PATH = re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/][^\x00-\x1f\x7f\"<>|?*:\ufffd]{2,400}")
# 오디오 서비스 계정이 들어 있는 묶음 (SDDL 줄임말 · SID)
_WHO = {"LS", "WD", "AU", "BU", "SU", "S-1-5-19", "S-1-1-0", "S-1-5-11", "S-1-5-32-545", "S-1-5-6", "S-1-2-0"}
_READ = {"FA", "FR", "GA", "GR", "CC"}                    # 내용을 읽는 권한이 든 것 (CC = 1번 비트)


def _texts(raw: bytes):
    yield raw.decode("utf-8", "replace")
    yield raw.decode("utf-16-le", "replace")
    yield raw[1:].decode("utf-16-le", "replace")
    if os.name == "nt":
        yield raw.decode("mbcs", "replace")               # 옛 플러그인 (한글 윈도 글자표)


def _existing(s: str) -> str:
    """실제로 있는 경로 (뒤에 딴 글자가 붙어 있으면 떼고). 없으면 ''."""
    s = os.path.normpath(s.replace("/", "\\"))
    for p in (s, s.rstrip(" .;,)]}'")):
        if os.path.exists(p):
            return p
    parent, base = os.path.split(s)
    try:
        names = [n for n in os.listdir(parent) if base.lower().startswith(n.lower())]
    except OSError:
        return ""
    return os.path.join(parent, max(names, key=len)) if names else ""


def _common_folder(p: str) -> bool:
    """드라이브 맨 위 · 내 계정 폴더 · 문서 · 바탕화면 자체: '마지막에 연 곳'일 뿐이고, 통째로 열어 주면 안 됨."""
    s = os.path.normcase(p).rstrip("\\")
    home = os.path.normcase(os.path.expanduser("~")).rstrip("\\")
    if len(s) <= 2 or (home + "\\").startswith(s + "\\"):
        return True
    roots = [home, os.path.join(home, "appdata")]
    roots += [os.path.normcase(v).rstrip("\\") for k, v in os.environ.items() if k.upper().startswith("ONEDRIVE") and v]
    return s in roots or os.path.dirname(s) in roots


def paths_in(chunk: str) -> list[str]:
    """저장된 설정(base64) 안에 적힌, 이 PC 에 실제로 있는 파일 · 폴더."""
    if not chunk or len(chunk) > MAX_CHUNK:
        return []
    try:
        raw = base64.b64decode(chunk)
    except (binascii.Error, ValueError):
        return []
    found: dict[str, str] = {}
    tried = set()
    for t in _texts(raw):
        for _ in range(3):                                # XML 안의 XML: &amp;quot; → &quot; → "
            u = html.unescape(t) if "&" in t else t
            if u == t:
                break
            t = u
        for m in _PATH.finditer(t):
            s = re.sub(r"\\{2,}", r"\\", m.group())       # JSON 은 \\ 로 적음
            if s in tried or len(tried) > 2000:
                continue
            tried.add(s)
            p = _existing(s)
            if p and not (os.path.isdir(p) and _common_folder(p)):
                found.setdefault(os.path.normcase(p), p)
    return list(found.values())


def _sddl(path: str) -> str | None:
    """파일 권한을 글로 (D:(A;;FA;;;SY)…). 못 물어보면 None."""
    if os.name != "nt":
        return None
    adv = ctypes.WinDLL("advapi32")
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes = [ctypes.c_void_p]
    sd, out = ctypes.c_void_p(), ctypes.c_void_p()
    if adv.GetNamedSecurityInfoW(ctypes.c_wchar_p(path), 1, 4, None, None, None, None, ctypes.byref(sd)):
        return None
    try:
        if not adv.ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, 1, 4, ctypes.byref(out), None):
            return None
        try:
            return ctypes.wstring_at(out)
        finally:
            free(out)
    finally:
        free(sd)


def _can_read(sddl: str) -> bool:
    """권한 글에서 오디오 서비스가 내용을 읽을 수 있는지 (먼저 나온 것이 이김)."""
    if "NO_ACCESS_CONTROL" in sddl:
        return True
    for ace in re.findall(r"\(([^()]*)\)", sddl):
        f = ace.split(";")
        if len(f) < 6 or f[0] not in ("A", "D") or f[5] not in _WHO or "IO" in re.findall("..", f[1]):
            continue
        r = f[2]
        bits = int(r, 16) if r.lower().startswith("0x") else 0
        if bits & 0x1 or bits & 0x90000000 or (not bits and _READ & set(re.findall("..", r))):
            return f[0] == "A"
    return False


def is_remote(path: str) -> bool:
    """네트워크 드라이브 (권한을 줘도 서비스는 내 계정의 연결을 못 씀)."""
    return os.name == "nt" and ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(path[:3])) == 4


def readable(path: str) -> bool:
    """오디오 서비스가 읽을 수 있는지 (폴더는 안의 것까지). 알아낼 수 없으면 True — 멀쩡한 것에 경고하지 않게."""
    if is_remote(path):
        return False
    todo = [path]
    if os.path.isdir(path):
        for d, subs, files in os.walk(path):
            todo += [os.path.join(d, n) for n in subs + files]
            if len(todo) > MAX_ENTRIES:
                break
    for p in todo[:MAX_ENTRIES]:
        s = _sddl(p)
        if s is not None and not _can_read(s):
            return False
    return True


def unreadable(chunk: str, plugin: str = "") -> list[str]:
    """재생할 때 못 읽는 파일 · 폴더, 플러그인 파일 자체도 (디스크를 보니 화면 스레드에서 부르지 말 것)."""
    return [p for p in ([plugin] if plugin else []) + paths_in(chunk) if not readable(p)]


class Vanishing:
    """들어오는 소리는 있는데 나가는 소리가 없는 시간 (초). 곡 사이처럼 입력이 조용할 땐 세지 않고 기다림."""
    LOUD, GONE = 0.01, 1e-4                               # 디더가 켜져 있어도 나가는 소리는 -80 dB 아래

    def __init__(self):
        self.reset()

    def reset(self):
        self.seconds, self._at = 0.0, None

    def feed(self, now: float, inp, out) -> float:
        gap = min(now - self._at, 0.6) if self._at is not None else 0.0
        self._at = now
        if max(out, default=0.0) >= self.GONE:
            self.seconds = 0.0
        elif max(inp, default=0.0) > self.LOUD:
            self.seconds += gap
        return self.seconds


def allow(files: list[str]) -> list[str]:
    """오디오 서비스에 읽기만 허용 (내 파일이라 관리자 권한은 필요 없음). 그래도 못 읽는 것을 돌려줌."""
    for p in files:
        if is_remote(p):
            continue
        folder = os.path.isdir(p)
        cmd = ["icacls", p, "/grant", SERVICE + (":(OI)(CI)RX" if folder else ":RX"), "/C", "/Q"] + (["/T"] if folder else [])
        try:
            subprocess.run(cmd, capture_output=True, timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            pass
    return [p for p in files if not readable(p)]
