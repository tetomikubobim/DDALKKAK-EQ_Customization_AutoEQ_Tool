"""
순환 참조 청소(GC)를 화면 스레드에서만.

PySide 는 시그널을 'Qt 객체가 아닌 것'의 메서드에 이으면 (pyqtgraph 곡선 · EditGuard 등) 그 객체가 사라질 때
전역 연결 표를 GIL 없이 훑어 연결을 끊음. 파이썬 GC 는 우연히 걸린 스레드에서 돌기 때문에, 백그라운드 스레드
(그래프 재기 · 저장 · 다운로드)에서 그 객체를 치우면 화면 스레드와 부딪혀 pyside6.abi3.dll 안에서 앱이 죽음.
→ 자동 GC 는 끄고, 같은 기준으로 화면 스레드의 타이머가 대신 함.

끝날 때도 비슷함: PySide 는 파이썬이 끝나는 순간 '파이썬 소유' Qt 객체를 무작위 순서로 지우는데, 창 안의 단추 · 콤보 중에
(부모 없는 배치에 먼저 넣은 것) 아직 파이썬 소유로 남아 있는 것이 있어서 창과 따로 지워지다 죽음 (purecall, 종료 코드 3 · 127 · 139).
→ 끝나기 전에 shutdown() 이 맨 위 창부터 차례로 지움.
"""
from __future__ import annotations

import gc

import shiboken6
from PySide6.QtCore import QTimer

INTERVAL_MS = 500
_timer: QTimer | None = None


def collect_due() -> int | None:
    """쌓인 만큼만 청소. 돌린 세대 (할 게 없으면 None)."""
    counts, limits = gc.get_count(), gc.get_threshold()
    for g in (2, 1, 0):
        if counts[g] > limits[g]:
            gc.collect(g)
            return g
    return None


def shutdown(app):
    """app.exec() 이 끝난 뒤: 맨 위 창을 안의 것까지 통째로 지움. 뒤로는 창을 쓰면 안 됨."""
    if _timer is not None and shiboken6.isValid(_timer):
        _timer.stop()
    for w in app.topLevelWidgets():
        # 파이썬 소유가 아닌 것은 Qt 가 속에서 쓰는 것 (그래프 배치의 도우미 등) — 지우면 안 됨
        if shiboken6.isValid(w) and w.parent() is None and shiboken6.ownedByPython(w):
            shiboken6.delete(w)


def install(app) -> QTimer:
    """QApplication 을 만든 뒤 화면 스레드에서 한 번."""
    global _timer
    if _timer is None:
        gc.disable()
        _timer = QTimer(app)
        _timer.setInterval(INTERVAL_MS)
        _timer.timeout.connect(lambda: collect_due())
        _timer.start()
    return _timer
