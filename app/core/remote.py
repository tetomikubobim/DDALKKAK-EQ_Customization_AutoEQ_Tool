"""
폰 리모컨 (⚙ 설정 → 폰 앱 → '폰 리모컨 허용', 처음엔 꺼짐): 폰 앱에서 이 PC 의 재생 · 볼륨 · 모드를 바꿈. Qt 없음.

- 서버는 '폰으로 보정값 보내기'와 같은 것 (phone_link.PhoneLink) 하나를 같이 씀: 켜 두면 늘 떠 있고, 보정값은 그 창이 열려 있을 때만 줌
- 재생 정보는 가사 탭의 것(now_playing.Watcher)을 같이 봄 → 한 곡 반복이 PC 화면과 늘 같음. 폰이 리모컨 화면을 보고 있는 동안만 켜 둠 (화면 쪽 일)
- 볼륨은 Windows 볼륨 (키보드 볼륨 키와 같음): 지금 소리가 나는 장치 → 기본 장치
- 모드는 화면 스레드가 바꿈: 목록은 화면 쪽이 넣어 두고(set_modes), 폰이 고른 것은 화면 쪽이 가져감(take_mode)
형식은 docs/mobile/protocol.md 2.4
"""
from __future__ import annotations

import hashlib
import math
import threading
import time

from . import ui_prefs, volume
from .phone_link import PhoneLink

PREF = "phone_remote"
IDLE_S = 15.0                       # 폰이 이만큼 안 물어보면 화면을 닫은 것
SOUND = 0.001                       # -60 dB: 이보다 크면 소리가 나는 장치
MODE_WAIT_S = 3.0                   # 화면이 바빠서 이만큼 못 바꾸면 버림 (한참 뒤에 갑자기 바뀌지 않게)
ACTIONS = ("toggle", "prev", "next")
REPEATS = ("off", "all", "one")


class RemoteError(ValueError):
    pass


def enabled() -> bool:
    return bool(ui_prefs.get(PREF, False))


class Remote:
    def __init__(self, watcher, vol=volume):
        self._watch, self._vol = watcher, vol
        self._lock = threading.Lock()
        self._seen = 0.0                    # 폰이 마지막으로 물어본 때 (monotonic)
        self._since = 0.0                   # 폰이 화면을 연 때
        self._modes: dict = {"where": "", "on": "", "list": []}
        self._devices: tuple = ()           # (id, 이름, 기본 장치인지, 연결했는지)
        self._target, self._target_at, self._heard_at = "", 0.0, 0.0
        self._mode: tuple[str, float] | None = None
        self._cover: tuple = (None, "")     # (그림, 이름표)

    # ----- 화면 쪽 -----
    @property
    def active(self) -> bool:
        """폰이 리모컨 화면을 보고 있는 중."""
        return self._seen > 0 and time.monotonic() - self._seen < IDLE_S

    def set_modes(self, where: str, on: str, modes: list[tuple[str, str]]):
        self._modes = {"where": where, "on": on, "list": [{"id": i, "name": n} for i, n in modes]}

    def set_devices(self, devices):
        self._devices = tuple(devices)

    def take_mode(self) -> str | None:
        """폰이 고른 모드 id (한 번만)."""
        with self._lock:
            got, self._mode = self._mode, None
        return got[0] if got and time.monotonic() - got[1] < MODE_WAIT_S else None

    def close(self):
        self._seen = 0.0

    # ----- 폰 쪽 (HTTP 스레드) -----
    def _touch(self):
        if not self.active:
            self._since = time.monotonic()
        self._seen = time.monotonic()
        return self._watch

    def _device(self) -> str:
        """볼륨을 바꿀 장치 id ("" = 기본 장치): 기본 장치에서 소리가 나면 그것, 아니면 소리가 나는 연결한 장치.
        조용하면 1분 동안은 방금 쓰던 장치."""
        now = time.monotonic()
        if now - self._target_at < 1.0:
            return self._target
        others = [i for i, _n, default, attached in self._devices if attached and not default]
        found = "" if (self._vol.device_peak("") or 0.0) > SOUND else next(
            (i for i in others if (self._vol.device_peak(i) or 0.0) > SOUND), None)
        if found is not None:
            self._target, self._heard_at = found, now
        elif self._target not in others or now - self._heard_at > 60:
            self._target = ""
        self._target_at = now
        return self._target

    def _volume(self) -> dict | None:
        dev = self._device()
        v = self._vol.volume_state(dev)
        if v is None:
            return None
        name = next((n for i, n, default, _a in self._devices if (i == dev if dev else default)), "")
        return {"level": round(v[0] * 100), "mute": v[1], "device": name}

    def _tag(self, w, song: str) -> str:
        c = w.cover
        if c is None or c[0] != song:
            return ""
        if self._cover[0] is not c[1]:
            self._cover = (c[1], hashlib.sha1(c[1]).hexdigest()[:12])
        return self._cover[1]

    def state(self) -> dict:
        w = self._touch()
        s = w.state
        now = None
        if s is not None:
            now = {"title": s.title, "artist": s.artist, "playing": s.playing, "pos": round(s.position(), 2), "duration": round(s.duration, 2),
                   "rate": s.rate, "can_seek": bool(s.can_seek and s.duration > 0), "can_prev": s.can_prev, "can_next": s.can_next,
                   "can_toggle": s.can_toggle, "shuffle": s.shuffle, "can_shuffle": s.can_shuffle,
                   "repeat": "one" if s.repeat else "all" if s.repeat_all else "off",
                   "repeats": list(REPEATS) if s.can_repeat_all else ["off", "one"] if s.can_repeat else [], "cover": self._tag(w, s.id)}
        return {"version": 1, "now": now, "wait": s is None and time.monotonic() - self._since < 2.0,
                "volume": self._volume(), "modes": self._modes}

    def cover(self) -> tuple[bytes, str] | None:
        """(그림, 종류). 없으면 None."""
        w = self._touch()
        s, c = w.state, w.cover
        if s is None or c is None or c[0] != s.id:
            return None
        return c[1], "image/png" if c[1][:4] == b"\x89PNG" else "image/jpeg"

    def do(self, d: dict):
        """폰이 누른 것. 모르는 것 · 이상한 값이면 RemoteError."""
        if not isinstance(d, dict):
            raise RemoteError("형식이 달라요")
        w, what, v = self._touch(), d.get("do"), d.get("value")
        if what in ACTIONS:
            w.press(what)
        elif what == "shuffle":
            if not isinstance(v, bool):
                raise RemoteError("값이 이상해요")
            w.press("shuffle=" + ("on" if v else "off"))
        elif what == "repeat":
            if v not in REPEATS:
                raise RemoteError("값이 이상해요")
            w.press("repeat=" + v)
        elif what in ("seek", "volume"):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise RemoteError("값이 이상해요")
            if what == "seek":
                w.seek(min(max(0.0, float(v)), 86400.0))
                return
            dev, level = self._device(), min(100.0, max(0.0, float(v))) / 100
            if not self._vol.set_volume(dev, level):
                raise RemoteError("이 장치는 볼륨을 바꿀 수 없어요")
            if level > 0:                                   # 음소거 중에 볼륨을 움직이면 소리가 나게 (Windows 볼륨 키처럼)
                self._vol.set_mute(dev, False)
        elif what == "mute":
            if not isinstance(v, bool):
                raise RemoteError("값이 이상해요")
            self._vol.set_mute(self._device(), v)
        elif what == "mode":
            if v not in [m["id"] for m in self._modes["list"]]:
                raise RemoteError("없는 모드예요")
            with self._lock:
                self._mode = (v, time.monotonic())
        else:
            raise RemoteError("모르는 명령이에요")


_link: PhoneLink | None = None


def link() -> PhoneLink | None:
    """늘 떠 있는 서버 (리모컨이 꺼져 있으면 None)."""
    return _link


def start(remote: Remote, **kw) -> PhoneLink:
    global _link
    if _link is None:
        x = PhoneLink(None, remote=remote)
        x.start(**kw)
        _link = x
    return _link


def stop():
    global _link
    x, _link = _link, None
    if x is not None:
        x.stop()
        x.remote.close()
