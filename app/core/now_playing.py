"""
지금 재생 중인 곡 (Windows 미디어 정보 = 작업 표시줄 볼륨 창에 뜨는 것): 곡명 · 가수 · 위치 · 표지. 스포티파이 · 브라우저 유튜브 등.
고르는 방법 · 엉뚱한 위치 거르기는 Project Miku 의 것을 옮김.

Watcher 는 스레드 하나에서 0.25 초마다 봄. 화면 쪽은 state (늘 최신) 만 읽고, 시작/멈춤은 start()/stop().
"""
from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass, replace

INTERVAL_S = 0.25
COVER_RETRY = (0.0, 1.0, 3.0, 7.0)       # 곡이 바뀐 직후엔 표지가 늦게 오거나 앞 곡 것일 때가 있어서 몇 번 더 봄
MAX_COVER = 8 * 1024 * 1024
LOOP_END_S = 0.35                        # 반복을 모르는 앱(브라우저 등): 끝나기 이만큼 전에 처음으로 (끝나 버리면 다음 곡으로 넘어감)
LOOP_MIN_S = 5.0
TODO_MAX = 20                            # 밀린 단추는 이만큼까지


@dataclass(frozen=True)
class State:
    app: str = ""
    title: str = ""
    artist: str = ""
    album: str = ""
    playing: bool = False
    pos: float = 0.0                    # at 시각의 위치 (초)
    at: float = 0.0                     # time.monotonic()
    duration: float = 0.0               # 0 = 모름
    rate: float = 1.0
    can_seek: bool = False
    can_prev: bool = False
    can_next: bool = False
    can_toggle: bool = False             # 재생 ↔ 일시정지
    can_repeat: bool = False
    repeat: bool = False                 # 한 곡 반복이 켜져 있음
    repeat_all: bool = False             # 전체 반복이 켜져 있음
    can_repeat_all: bool = False         # 앱이 반복을 앎 (모르면 한 곡 반복만, 우리가 처음으로 돌려서)
    shuffle: bool = False
    can_shuffle: bool = False
    moved: float = 0.0                   # 앱이 위치를 마지막으로 알린 때 (monotonic, 0 = 모름) — 옮긴 때를 알려고

    @property
    def id(self) -> str:
        return f"{self.app}|{self.title}|{self.artist}"

    def position(self, now: float | None = None) -> float:
        p = self.pos
        if self.playing:
            p += max(0.0, (time.monotonic() if now is None else now) - self.at) * self.rate
        return min(p, self.duration) if self.duration > 0 else p


def supported() -> bool:
    try:
        import winrt.windows.media.control  # noqa: F401
        return True
    except Exception:  # noqa: BLE001 - 패키지가 없거나 Windows 가 아님
        return False


def repeat_modes():
    """앱의 반복 방식 (NONE · TRACK · LIST). 패키지가 없으면 None → 위치 옮기기로 반복."""
    try:
        from winrt.windows.media import MediaPlaybackAutoRepeatMode
        return MediaPlaybackAutoRepeatMode
    except ImportError:
        return None


class Clock:
    """
    길이를 모르는(0 초) 곳은 '위치 0 + 방금'만 알려서 곡 중간에 처음으로 돌아간 것처럼 보일 때가 있음 → 우리 시계로 이어 감.
    길이를 아는 곳(스포티파이 · 대부분의 유튜브)은 그대로 믿음. last_line: 마지막 가사 시각 (그 뒤의 되돌아감은 진짜 반복).
    """

    def __init__(self):
        self.prev: State | None = None
        self.delta = 0.0
        self.last_line = 0.0

    def fix(self, s: State) -> State:
        p = self.prev
        if p is None or p.id != s.id or s.duration > 0 or not (p.playing and s.playing):
            self.delta = 0.0
            if p is None or p.id != s.id:
                self.last_line = 0.0
        else:
            est = p.position(s.at)
            if self.delta and abs(s.pos + self.delta - est) > 1.5:
                self.delta = 0.0
            if not self.delta and s.pos < 3 and est > 15 and not (self.last_line > 0 and est >= self.last_line - 3):
                self.delta = est - s.pos
            if self.delta and self.last_line > 0 and s.pos + self.delta > self.last_line + 20:
                self.delta = 0.0
            s = replace(s, pos=s.pos + self.delta)
        self.prev = s
        return s


class Watcher:
    def __init__(self):
        self.state: State | None = None  # None = 재생 정보 없음
        self.cover: tuple[str, bytes] | None = None      # (곡 id, 그림 파일)
        self.error = ""
        self.clock = Clock()
        self._stop: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._seek: float | None = None
        self._todo: list[str] = []           # 부탁할 것 (누른 차례로): prev · toggle · next · repeat · play · pause · repeat=… · shuffle=…
        self._lock = threading.Lock()        # _todo: 화면 · 폰 리모컨 · 재생 정보 스레드가 같이 씀
        self.loop = ""                       # 앱이 반복을 모를 때 우리가 처음으로 돌리는 곡 id (그 곡에만)
        self.hold = ""                       # 끝나기 직전에 멈출 곡 id (노래방: 점수를 보고 다음 곡으로)
        self.held = ""                       # 그렇게 멈춘 곡 (본 쪽이 비움)
        self._looped = 0.0
        self._was = None                     # 한 곡 반복을 켜기 전 앱의 반복 방식

    @property
    def running(self) -> bool:
        return self._stop is not None

    def start(self):
        if self._stop is None:
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._run, args=(self._stop,), daemon=True)
            self._thread.start()

    def stop(self, wait: float = 0.0):
        if self._stop is not None:
            self._stop.set()
            self._stop = None
            if wait and self._thread is not None:
                self._thread.join(wait)
            self._thread = None
        self.state = None
        self.loop = self.hold = self.held = ""
        with self._lock:
            self._todo = []
        self.clock = Clock()

    def seek(self, sec: float):
        """재생 앱에 위치 옮기기를 부탁함 (앱이 허용할 때만 됨)."""
        self._seek = max(0.0, float(sec))

    def press(self, what: str):
        """재생 앱의 단추를 누름: prev · toggle · next · repeat · play · pause, 정한 값으로: repeat=off|all|one · shuffle=on|off (앱이 허용할 때만 됨)."""
        def kind(x: str) -> str:
            return "play" if x == "pause" else x.split("=")[0]
        with self._lock:
            # 정한 상태로 만드는 것은 마지막 것만, 누를 때마다 바뀌는 것(다음 곡 등)은 누른 만큼
            old = [x for x in self._todo if kind(x) != kind(what)] if "=" in what or what in ("play", "pause") else self._todo
            self._todo = (old + [what])[-TODO_MAX:]

    def _run(self, stop: threading.Event):
        try:
            asyncio.run(self._loop(stop))
        except Exception as e:  # noqa: BLE001 - 재생 정보가 안 되는 Windows 여도 앱은 그대로
            if self._stop is stop:
                self.error, self.state = str(e) or type(e).__name__, None

    async def _loop(self, stop: threading.Event):
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
        mgr = await Manager.request_async()
        song, tries, since = "", 0, 0.0
        while not stop.is_set():
            try:
                found = await self._pick(mgr)
                s = self._read(*found) if found else None
                if stop.is_set():
                    return
                s = self.clock.fix(s) if s else None
                if s and self.loop == s.id:
                    s = replace(s, repeat=True)
                self.state = s
                self.error = ""
                if found:
                    if s.id != song:
                        song, tries, since = s.id, 0, time.monotonic()
                    if tries < len(COVER_RETRY) and time.monotonic() - since >= COVER_RETRY[tries]:
                        tries += 1
                        data = await self._cover(found[1])
                        if data and not stop.is_set() and (self.cover is None or self.cover != (song, data)):
                            self.cover = (song, data)
                    if self._seek is not None:
                        to, self._seek = self._seek, None
                        await found[0].try_change_playback_position_async(int(to * 1e7))
                    if self._todo:
                        with self._lock:
                            what = self._todo.pop(0) if self._todo else ""
                        if not what:
                            pass                             # 그 사이 멈춤
                        elif what == "repeat":
                            await self._repeat(found[0], s)
                        elif "=" in what:
                            await self._choose(found[0], s, *what.split("="))
                        else:
                            await {"prev": found[0].try_skip_previous_async, "next": found[0].try_skip_next_async,
                                   "toggle": found[0].try_toggle_play_pause_async, "play": found[0].try_play_async,
                                   "pause": found[0].try_pause_async}[what]()
                    elif (wait := self.loop_wait(s)) is not None:
                        await asyncio.sleep(wait)
                        if not (stop.is_set() or self._todo or self._seek is not None):      # 그 사이 단추를 눌렀으면 그것 먼저
                            self._looped = time.monotonic()
                            if self.hold == s.id:
                                self.hold = ""
                                if await found[0].try_pause_async():
                                    self.held = s.id
                            elif self.loop == s.id:
                                await found[0].try_change_playback_position_async(0)
                else:
                    with self._lock:
                        self._todo = []
            except OSError as e:                             # 앱이 막 꺼진 때 등: 다음 번에 다시
                self.error, self.state = str(e), None
            for _ in range(5):                               # 단추를 누르면 바로
                await asyncio.sleep(INTERVAL_S / 5)
                if self._todo or self._seek is not None:
                    break

    async def _repeat(self, session, s: State):
        """한 곡 반복 켜기 ↔ 끄기: 앱이 반복을 알면 앱의 것 (끄면 전에 쓰던 방식으로), 모르면 이 곡만 우리가 처음으로 돌림."""
        info, modes = session.get_playback_info(), repeat_modes()
        if self.loop == s.id:
            self.loop = ""
        elif info.controls.is_repeat_enabled and modes is not None:
            if s.repeat:
                await session.try_change_auto_repeat_mode_async(self._was or modes.NONE)
                self._was = None
            else:
                self._was = info.auto_repeat_mode
                await session.try_change_auto_repeat_mode_async(modes.TRACK)
        elif s.can_repeat:
            self.loop = s.id

    async def _choose(self, session, s: State, what: str, to: str):
        """반복 · 셔플을 정한 값으로 (폰 리모컨). 앱이 모르면 한 곡 반복만 우리가."""
        if what == "shuffle":
            if s.can_shuffle:
                await session.try_change_shuffle_active_async(to == "on")
            return
        modes = repeat_modes()
        if s.can_repeat_all and modes is not None:
            self.loop, self._was = "", None
            await session.try_change_auto_repeat_mode_async({"off": modes.NONE, "all": modes.LIST, "one": modes.TRACK}[to])
        else:
            self.loop = s.id if to == "one" and s.can_repeat else ""

    def loop_wait(self, s: State, now: float | None = None) -> float | None:
        """우리가 반복하는 (또는 끝에서 멈출) 곡이 곧 끝나면: 그때까지 남은 초. 아직이면 None."""
        now = time.monotonic() if now is None else now
        if s.id not in (self.loop, self.hold) or not s.playing or s.duration < LOOP_MIN_S or now - self._looped < 2.0:      # 막 돌린 뒤엔 옛 위치가 올 수 있음
            return None
        left = (s.duration - s.position(now)) / s.rate - LOOP_END_S
        return max(0.0, left) if left < INTERVAL_S * 2 else None

    @staticmethod
    async def _pick(mgr):
        """(세션, 곡 정보): 재생 중인 것 먼저, 그중 Windows 가 '지금 것'이라는 앱 먼저. 제목 없는 것은 뺌."""
        cur = mgr.get_current_session()
        cur_app = cur.source_app_user_model_id if cur else ""
        best = None
        for s in mgr.get_sessions():
            try:
                props = await s.try_get_media_properties_async()
                playing = int(s.get_playback_info().playback_status) == 4
            except OSError:
                continue
            if props is None or not (props.title or "").strip():
                continue
            rank = (playing, s.source_app_user_model_id == cur_app)
            if best is None or rank > best[0]:
                best = (rank, s, props)
        return best[1:] if best else None

    @staticmethod
    def _read(session, props) -> State:
        from datetime import datetime, timezone
        info, tl = session.get_playback_info(), session.get_timeline_properties()
        playing, c = int(info.playback_status) == 4, info.controls
        rate = float(info.playback_rate or 1.0)
        pos = tl.position.total_seconds()
        dur = max(0.0, (tl.end_time - tl.start_time).total_seconds())
        upd = tl.last_updated_time
        moved = 0.0
        if playing and upd.year >= 2000:
            age = (datetime.now(timezone.utc) - upd).total_seconds()
            if 0 < age < 21600:
                pos += age * (rate if rate > 0 else 1.0)
                moved = time.monotonic() - age
        modes = repeat_modes()
        own = bool(c.is_repeat_enabled) and modes is not None
        return State(session.source_app_user_model_id, props.title.strip(), (props.artist or "").strip(), (props.album_title or "").strip(),
                     playing, min(pos, dur) if dur > 0 else pos, time.monotonic(), dur, rate if rate > 0 else 1.0,
                     bool(c.is_playback_position_enabled), bool(c.is_previous_enabled), bool(c.is_next_enabled),
                     bool(c.is_play_pause_toggle_enabled or (c.is_pause_enabled if playing else c.is_play_enabled)),
                     own or bool(c.is_playback_position_enabled and dur >= LOOP_MIN_S), own and info.auto_repeat_mode == modes.TRACK,
                     own and info.auto_repeat_mode == modes.LIST, own, bool(info.is_shuffle_active), bool(c.is_shuffle_enabled), moved)

    @staticmethod
    async def _cover(props) -> bytes | None:
        from winrt.windows.storage.streams import Buffer, InputStreamOptions
        try:
            if props.thumbnail is None:
                return None
            st = await props.thumbnail.open_read_async()
            if not 0 < st.size <= MAX_COVER:
                return None
            buf = await st.read_async(Buffer(st.size), st.size, InputStreamOptions.NONE)
            return bytes(buf) or None
        except OSError:
            return None
