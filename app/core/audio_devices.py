"""
소리 장치 목록 새로 읽기. PortAudio(sounddevice)는 켤 때 한 번 읽은 목록을 계속 써서, 나중에 꽂은 마이크가 안 보임.
refresh() 가 그새 꽂거나 뺀 장치가 있을 때만 PortAudio 를 껐다 켬 (0.05초쯤). 그러면 열려 있던 소리가 끊기고 장치 번호가 바뀌므로:
 - 소리를 여는 곳은 hold() · release() 로 알림 (여는 동안에는 다시 읽지 않음)
 - 장치 번호를 간직하지 말고 이름으로 간직할 것
"""
from __future__ import annotations

import os
import sys
import threading

_lock = threading.RLock()
_users: set[int] = set()
_seen: tuple | None = None               # PortAudio 가 목록을 읽었을 때의 stamp()


def stamp() -> tuple:
    """꽂혀 있는 장치들 (레지스트리를 읽기만 함)."""
    if os.name != "nt":
        return ()
    import winreg
    out, read = [], winreg.KEY_READ | winreg.KEY_WOW64_64KEY
    for flow in ("Capture", "Render"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\{flow}", 0, read) as root:
                for i in range(winreg.QueryInfoKey(root)[0]):
                    name = winreg.EnumKey(root, i)
                    with winreg.OpenKey(root, name, 0, read) as k:
                        if winreg.QueryValueEx(k, "DeviceState")[0] == 1:
                            out.append(name)
        except OSError:                  # 읽는 사이에 바뀜: 다음에 다시
            continue
    return tuple(out)


def hold(who):
    """who 가 소리를 여는 중 · 열어 둠."""
    with _lock:
        _users.add(id(who))


def release(who):
    with _lock:
        _users.discard(id(who))


def changed() -> bool:
    """마지막으로 읽은 뒤에 꽂거나 뺀 장치가 있음."""
    return stamp() != _seen


def refresh(force: bool = False) -> bool:
    """목록이 낡았으면 (force = 그대로여도) 다시 읽음. 누가 소리를 쓰는 중이라 못 읽으면 False."""
    global _seen
    with _lock:
        now = stamp()
        if now == _seen and not force:
            return True
        if "sounddevice" not in sys.modules:         # 처음 불러오면 그때 읽음
            import sounddevice  # noqa: F401
        elif _users:
            return False
        else:
            import sounddevice as sd
            sd._terminate()
            sd._initialize()
        _seen = now
        return True
