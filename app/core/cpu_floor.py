"""재생 중 CPU 깨워 두기 (선택, 기본 꺼짐).

오디오 서비스는 10 ms 마다 엔진을 깨우고, 나머지 시간은 잠듦. Windows 는 막 깨어난 코어의 클럭을 낮춰 두기 때문에
무거운 체인(VST · 긴 컨볼루션)은 가끔 한 블록이 평소의 두 배쯤 걸림 → 느린 CPU 에서는 주기를 넘겨 소리가 튐.
전원 구성표의 '최소 프로세서 상태'(AC)를 잠깐 올리면 코어가 덜 내려가서 이게 줄어듦 (대신 전기를 몇 W 더 씀).

여기서는 엔진이 남긴 부하 기록(가장 느린 블록 ÷ 주기)을 보고:
  - 80 % 이상이면 바로 100 %, 50 % 넘으면 한 칸 위 (40 → 60 → 80 → 100)
  - 40 % 밑으로 30 초 있으면 한 칸 아래. 내렸다가 곧 다시 올리게 되면 다음엔 두 배 더 기다림 (최대 8 분)
  - 사용자가 원래 정해 둔 값 밑으로는 안 내림, 가벼운 체인이면 아예 안 건드림
  - 소리가 멈추거나 배터리로 바뀌거나 앱이 꺼지면 원래 값으로. 앱이 비정상 종료돼도 다음 실행 때 되돌림 (표시 파일)
관리자 권한 없이 됨 (지금 쓰는 전원 구성표의 AC 값만 바꿈, 배터리(DC) 값은 안 건드림).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

LADDER = (40, 60, 80, 100)
UP_PCT, JUMP_PCT, DOWN_PCT = 50.0, 80.0, 40.0
DOWN_AFTER = 30.0            # 초: 이만큼 한가하면 한 칸 내림
BACKOFF_MAX = 480.0          # 초
REBOUND = 60.0               # 초: 내린 뒤 이 안에 다시 올리면 '너무 일찍 내렸음' → 다음엔 더 기다림

SUB_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
PROCTHROTTLEMIN = "893dee8e-2bef-41e0-89c6-b55d0929964c"


@dataclass
class Governor:
    """판단만 (시간·부하를 받아 원하는 최소 상태 % 를 돌려줌). 실제로 쓰는 건 CpuFloor."""
    user: int = 0                 # 사용자가 원래 정해 둔 값
    level: int = 0                # 지금 원하는 값 (user 면 안 건드린 상태)
    quiet_since: float | None = None
    down_wait: float = DOWN_AFTER
    last_down: float | None = None
    history: list = field(default_factory=list)

    def steps(self) -> list[int]:
        return [self.user] + [v for v in LADDER if v > self.user]

    def tick(self, now: float, worst_pct: float | None) -> int:
        """worst_pct: 최근 가장 느린 블록 ÷ 주기 (%). None = 소리가 안 남 (→ 원래 값)."""
        st = self.steps()
        if self.level not in st:
            self.level = self.user
        if worst_pct is None:
            self._set(self.user, now)
            self.quiet_since = None
            return self.level
        i = st.index(self.level)
        if worst_pct >= JUMP_PCT:
            self._set(st[-1], now)
        elif worst_pct > UP_PCT and i + 1 < len(st):
            self._set(st[i + 1], now)
        elif worst_pct < DOWN_PCT and i > 0:
            if self.quiet_since is None:
                self.quiet_since = now
            elif now - self.quiet_since >= self.down_wait:
                self._set(st[i - 1], now)
                self.last_down = now
                return self.level
        else:
            self.quiet_since = None
        return self.level

    def _set(self, v: int, now: float):
        if v == self.level:
            return
        if v > self.level and self.last_down is not None and now - self.last_down < REBOUND:
            self.down_wait = min(BACKOFF_MAX, self.down_wait * 2)    # 너무 일찍 내렸음
        self.level = v
        self.quiet_since = None
        self.history.append((now, v))


# ---------- Windows 전원 구성표 ----------
class PowerPlan:
    """지금 쓰는 전원 구성표의 '최소 프로세서 상태'(AC) 읽기·쓰기 (powrprof)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.c = ctypes
        self.p = ctypes.WinDLL("powrprof")
        self.k = ctypes.WinDLL("kernel32")

        class GUID(ctypes.Structure):
            _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]
        self.GUID = GUID

    def _guid(self, s: str):
        import uuid
        u = uuid.UUID(s)
        g = self.GUID()
        self.c.memmove(self.c.byref(g), u.bytes_le, 16)
        return g

    def active(self) -> str:
        ptr = self.c.POINTER(self.GUID)()
        if self.p.PowerGetActiveScheme(None, self.c.byref(ptr)) != 0:
            raise OSError("PowerGetActiveScheme")
        import uuid
        s = str(uuid.UUID(bytes_le=bytes(self.c.string_at(ptr, 16))))
        self.k.LocalFree(ptr)
        return s

    def read(self, scheme: str) -> int:
        v = self.c.c_ulong()
        if self.p.PowerReadACValueIndex(None, self.c.byref(self._guid(scheme)), self.c.byref(self._guid(SUB_PROCESSOR)),
                                        self.c.byref(self._guid(PROCTHROTTLEMIN)), self.c.byref(v)) != 0:
            raise OSError("PowerReadACValueIndex")
        return int(v.value)

    def write(self, scheme: str, value: int):
        g = self._guid(scheme)
        if self.p.PowerWriteACValueIndex(None, self.c.byref(g), self.c.byref(self._guid(SUB_PROCESSOR)),
                                         self.c.byref(self._guid(PROCTHROTTLEMIN)), int(value)) != 0:
            raise OSError("PowerWriteACValueIndex")
        if self.active() == scheme:
            self.p.PowerSetActiveScheme(None, self.c.byref(g))     # 지금 구성표면 바로 반영

    def on_battery(self) -> bool:
        from ctypes import wintypes

        class SPS(self.c.Structure):
            _fields_ = [("ac", wintypes.BYTE), ("flag", wintypes.BYTE), ("pct", wintypes.BYTE),
                        ("saver", wintypes.BYTE), ("life", wintypes.DWORD), ("full", wintypes.DWORD)]
        s = SPS()
        return bool(self.k.GetSystemPowerStatus(self.c.byref(s))) and s.ac == 0


class CpuFloor:
    """Governor + PowerPlan + 표시 파일. tick() 을 2초마다."""

    def __init__(self, marker: Path, plan=None):
        self.marker = Path(marker)
        self.plan = plan
        self.gov: Governor | None = None
        self.scheme = ""
        self.applied: int | None = None      # 마지막으로 쓴 값 (None = 안 건드림)
        self.error = ""

    def _plan(self):
        if self.plan is None:
            self.plan = PowerPlan() if os.name == "nt" else None
        return self.plan

    def recover(self):
        """지난번에 올린 채로 꺼졌으면 되돌림 (앱 시작 때)."""
        try:
            d = json.loads(self.marker.read_text("utf-8"))
        except (OSError, ValueError):
            return
        try:
            if self._plan():
                self._plan().write(d["scheme"], int(d["value"]))
            self.marker.unlink(missing_ok=True)
        except (OSError, KeyError, ValueError) as e:
            self.error = str(e)

    def restore(self):
        """원래 값으로 (끌 때 · 소리가 멈출 때 · 앱 종료)."""
        if self.applied is not None and self.gov is not None:
            try:
                self._plan().write(self.scheme, self.gov.user)
            except OSError as e:
                self.error = str(e)
        self.applied = None
        self.gov = None
        self.marker.unlink(missing_ok=True)

    def tick(self, now: float, worst_pct: float | None) -> int | None:
        """지금 쓴 최소 상태 % (안 건드리면 None)."""
        plan = self._plan()
        if plan is None:
            return None
        try:
            if worst_pct is not None and plan.on_battery():
                worst_pct = None                        # 배터리일 땐 안 올림
            if self.gov is None:
                if worst_pct is None:
                    return None
                self.scheme = plan.active()
                self.gov = Governor(user=plan.read(self.scheme))
                self.gov.level = self.gov.user
            elif plan.active() != self.scheme:          # 사용자가 전원 구성표를 바꿈 → 이전 것 되돌리고 새로 시작
                self.restore()
                return None
            want = self.gov.tick(now, worst_pct)
            if want == self.gov.user:
                if self.applied is not None:
                    self.restore()
                return None
            if want != self.applied:
                if self.applied is None:                # 처음 올리기 전에 원래 값을 적어 둠 (비정상 종료 대비)
                    self.marker.parent.mkdir(parents=True, exist_ok=True)
                    self.marker.write_text(json.dumps({"scheme": self.scheme, "value": self.gov.user}), "utf-8")
                plan.write(self.scheme, want)
                self.applied = want
            self.error = ""
            return self.applied
        except OSError as e:
            self.error = str(e)
            return self.applied
