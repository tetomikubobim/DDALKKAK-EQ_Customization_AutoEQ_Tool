"""
API 키 보관: Windows 계정 암호화(DPAPI)로 %APPDATA%/DDALKKAK_EQ/keys.json 에. 다른 PC · 다른 계정에서는 못 풂.
설정(settings.json) · 내보내기 · 로그에는 절대 안 넣음. Windows 가 아니면 파일에 안 남기고 켜 있는 동안만 기억.
"""
from __future__ import annotations

import base64
import json
import os

from . import paths

_memory: dict[str, str] = {}
_ENTROPY = b"DDALKKAK_EQ api key"


def _path():
    return paths.user_dir() / "keys.json"


def _crypt(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("n", wintypes.DWORD), ("p", ctypes.POINTER(ctypes.c_char))]

    def blob(b: bytes):
        buf = ctypes.create_string_buffer(b, len(b))
        return Blob(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf
    crypt32, kernel32 = ctypes.WinDLL("crypt32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    src, _keep = blob(data)
    ent, _keep2 = blob(_ENTROPY)
    out = Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, ctypes.byref(ent), None, None, 1, ctypes.byref(out)):      # 1 = 창을 안 띄움
        raise OSError(ctypes.get_last_error(), "DPAPI")
    try:
        return ctypes.string_at(out.p, out.n)
    finally:
        kernel32.LocalFree(out.p)


def _read() -> dict:
    try:
        d = json.loads(_path().read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def get(name: str) -> str:
    """저장한 키 ('' = 없음 · 못 풂)."""
    if name in _memory:
        return _memory[name]
    v = _read().get(name)
    if not isinstance(v, str) or os.name != "nt":
        return ""
    try:
        _memory[name] = _crypt(base64.b64decode(v), False).decode("utf-8")
    except (OSError, ValueError):
        return ""
    return _memory[name]


def put(name: str, value: str) -> bool:
    """'' = 지움. 파일에 남겼으면 True (못 남겨도 켜 있는 동안은 씀)."""
    value = value.strip()
    _memory.pop(name, None)
    d = _read()
    d.pop(name, None)
    if value:
        _memory[name] = value
        if os.name != "nt":
            return False
    try:
        if value:
            d[name] = base64.b64encode(_crypt(value.encode("utf-8"), True)).decode("ascii")
        p = _path()
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d), "utf-8")
        os.replace(tmp, p)
        return True
    except OSError:
        return False
