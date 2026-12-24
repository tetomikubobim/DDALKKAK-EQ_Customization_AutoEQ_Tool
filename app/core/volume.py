"""출력 장치의 Windows 볼륨: dB 읽기 (라우드니스 보정의 기준 볼륨 · 그래프) · 막대 값 읽고 바꾸기 (폰 리모컨). 못 읽으면 None.
(엔진은 장치 볼륨을 스스로 지켜봄 — engine/apo/Volume.h)"""
from __future__ import annotations

import ctypes
import os
import uuid


class _GUID(ctypes.Structure):
    _fields_ = [("b", ctypes.c_ubyte * 16)]

    def __init__(self, s: str):
        super().__init__((ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(s).bytes_le))


def _call(ptr, index: int, *args) -> int:
    """COM 인터페이스의 index 번째 함수."""
    vt = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    types = [a[0] for a in args]
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(vt[index])(ptr, *[a[1] for a in args])


def _ask(device: str, iid: str, fn) -> float | None:
    """출력 장치의 COM 인터페이스를 열어 fn(포인터) 를 부름. device: "{guid}" (비면 기본 출력 장치)."""
    if os.name != "nt":
        return None
    P = ctypes.c_void_p
    ole = ctypes.OleDLL("ole32")
    held = []
    inited = False
    try:
        try:
            ole.CoInitializeEx(None, 2)
            inited = True
        except OSError:                                  # 다른 방식으로 이미 켜진 스레드 — 그대로 써도 됨
            pass
        en, dev, vol = P(), P(), P()
        ole.CoCreateInstance(ctypes.byref(_GUID("BCDE0395-E52F-467C-8E3D-C4579291692E")), None, 23,
                             ctypes.byref(_GUID("A95664D2-9614-4F35-A746-DE8DB63617E6")), ctypes.byref(en))
        held.append(en)
        if device:
            hr = _call(en, 5, (ctypes.c_wchar_p, "{0.0.0.00000000}." + device), (P, ctypes.addressof(dev)))
        else:
            hr = _call(en, 4, (ctypes.c_int, 0), (ctypes.c_int, 0), (P, ctypes.addressof(dev)))
        if hr < 0 or not dev:
            return None
        held.append(dev)
        gid = _GUID(iid)
        if _call(dev, 3, (P, ctypes.addressof(gid)), (ctypes.c_ulong, 23), (P, None), (P, ctypes.addressof(vol))) < 0 or not vol:
            return None
        held.append(vol)
        return fn(vol)
    except OSError:
        return None
    finally:
        for p in reversed(held):
            _call(p, 2)
        if inited:
            ole.CoUninitialize()


def _float(index: int):
    def read(ptr) -> float | None:
        v = ctypes.c_float()
        return None if _call(ptr, index, (ctypes.c_void_p, ctypes.addressof(v))) < 0 else float(v.value)
    return read


ENDPOINT_VOLUME = "5CDF2C82-841E-4546-9722-0CF74078229A"


def device_volume_db(device: str = "") -> float | None:
    """device: "{guid}" (비면 기본 출력 장치)."""
    return _ask(device, ENDPOINT_VOLUME, _float(8))


def volume_state(device: str = "") -> tuple[float, bool] | None:
    """(Windows 볼륨 막대 0~1, 음소거)."""
    def read(ptr):
        v, m = ctypes.c_float(), ctypes.c_int()
        if _call(ptr, 9, (ctypes.c_void_p, ctypes.addressof(v))) < 0 or _call(ptr, 15, (ctypes.c_void_p, ctypes.addressof(m))) < 0:
            return None
        return float(v.value), bool(m.value)
    return _ask(device, ENDPOINT_VOLUME, read)


def set_volume(device: str, level: float) -> bool:
    """막대를 level (0~1) 로. 됐는지."""
    level = min(1.0, max(0.0, float(level)))
    return bool(_ask(device, ENDPOINT_VOLUME, lambda p: _call(p, 7, (ctypes.c_float, level), (ctypes.c_void_p, None)) >= 0))


def set_mute(device: str, on: bool) -> bool:
    return bool(_ask(device, ENDPOINT_VOLUME, lambda p: _call(p, 14, (ctypes.c_int, int(on)), (ctypes.c_void_p, None)) >= 0))


def device_peak(device: str = "") -> float | None:
    """지금 이 장치로 나가는 소리의 크기 (0~1, Windows 볼륨 막대와 같은 값). 독점 모드 · ASIO 는 안 보일 수 있음."""
    return _ask(device, "C02216F6-8C67-4B5B-9D00-D008E73E0064", _float(3))
