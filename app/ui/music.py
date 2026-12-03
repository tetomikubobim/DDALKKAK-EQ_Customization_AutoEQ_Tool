"""
탭들이 같이 쓰는 '내 음악' (취향 A/B · EQ 미리 듣기) + 음원 라이브러리.

- 한 번 불러온 음원은 라이브러리(%APPDATA%\\DDALKKAK_EQ\\music_library.json)에 경로가 등록돼서
  다음부터는 목록에서 바로 고를 수 있음
- 마지막으로 쓴 곡은 다음 실행 때 자동으로 골라 둠 (실제 디코딩은 처음 재생할 때)
"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QFileDialog, QMessageBox, QApplication, QWidget, QHBoxLayout, QComboBox, QPushButton,
                               QSlider, QLabel)

from ..core import paths

LIBRARY_MAX = 50
EMPTY_LABEL = "음원 없음 · WAV / FLAC / MP3"


def _library_file() -> Path:
    return paths.user_dir() / "music_library.json"


class MusicStore:
    def __init__(self, library_file: Path | None = None):
        self.x = None
        self.key = None
        self.path: str | None = None       # 지금 고른 곡 (아직 안 불러왔을 수도 있음)
        self.label = EMPTY_LABEL
        self.listeners = []                 # fn() — 곡이나 라이브러리가 바뀌면 호출
        self._file = library_file or _library_file()
        self.library: list[str] = []
        self._load_library()

    # ---------- 라이브러리 ----------
    def _load_library(self):
        try:
            d = json.loads(self._file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - 없거나 깨졌으면 빈 라이브러리
            return
        self.library = [str(p) for p in d.get("items", []) if isinstance(p, str)][:LIBRARY_MAX]
        last = d.get("last")
        if isinstance(last, str) and last in self.library and Path(last).exists():
            self.path = last                # 처음 쓸 때 불러옴 (get 참고)
            self.label = f"{Path(last).name}  (라이브러리 — 재생할 때 불러와요)"

    def _save_library(self):
        try:
            self._file.write_text(json.dumps({"items": self.library, "last": self.path}, ensure_ascii=False,
                                             indent=2), encoding="utf-8")
        except Exception:  # noqa: BLE001 - 저장 실패해도 재생에는 지장 없음
            pass

    def _register(self, path: str):
        self.library = [path] + [p for p in self.library if p != path]
        del self.library[LIBRARY_MAX:]
        self._save_library()

    def remove(self, path: str):
        """라이브러리에서 빼기 (파일은 그대로). 지금 곡이면 비움."""
        self.library = [p for p in self.library if p != path]
        if self.path == path:
            self.x = self.key = self.path = None
            self.label = EMPTY_LABEL
        self._save_library()
        self._changed()

    def _changed(self):
        for fn in self.listeners:
            fn()

    # ---------- 곡 ----------
    def get(self):
        if self.x is None and self.path is not None:
            self.load_path(self.path, parent=None)
        return (self.key, self.x) if self.x is not None else None

    def load_path(self, path: str, parent=None) -> bool:
        """경로로 불러와서 지금 곡으로. 성공하면 라이브러리 맨 위로."""
        from ..audio.sources import load_audio_file
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            x, info = load_audio_file(path)
        except Exception as e:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            missing = not Path(path).exists()
            msg = f"{Path(path).name}\n{'파일이 없어요 (옮겼거나 지웠어요).' if missing else e}"
            if path in self.library:
                r = QMessageBox.question(parent, "열기 실패", msg + "\n\n라이브러리에서 뺄까요?")
                if r == QMessageBox.StandardButton.Yes:
                    self.remove(path)
                    return False
            else:
                QMessageBox.warning(parent, "열기 실패", msg)
            if self.path == path and self.x is None:
                self.path = None
                self.label = EMPTY_LABEL
                self._changed()
            return False
        QApplication.restoreOverrideCursor()
        self.x, self.key, self.path = x, f"music:{path}", str(path)
        warn = info.warning()
        self.label = f"{Path(path).name} ({info.fmt}, {info.duration / 60:.1f}분)" + (f"  ⚠ {warn}" if warn else "")
        self._register(str(path))
        self._changed()
        return True

    def open_dialog(self, parent) -> bool:
        from ..audio.sources import SUPPORTED_EXT
        pat = " ".join(f"*{e}" for e in SUPPORTED_EXT)
        start = str(Path(self.library[0]).parent) if self.library else ""
        path, _ = QFileDialog.getOpenFileName(parent, "음원 파일", start, f"음원 ({pat})")
        if not path:
            return False
        return self.load_path(path, parent)


class MusicPicker(QWidget):
    """[라이브러리 ▼] [음원 추가] [목록에서 빼기] — 탭마다 하나씩, 같은 MusicStore 를 봄."""

    PLACEHOLDER = "라이브러리에서 고르기…"

    def __init__(self, store: MusicStore, parent=None):
        super().__init__(parent)
        self.store = store
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.combo = QComboBox()
        self.combo.setMinimumWidth(260)
        self.combo.setToolTip("한 번 불러온 음원은 여기에 등록돼요.")
        self.btn_add = QPushButton("음원 추가")
        self.btn_remove = QPushButton("목록에서 빼기")
        self.btn_remove.setToolTip("라이브러리 목록에서만 빼요. 파일은 지우지 않아요.")
        lay.addWidget(self.combo, 1)
        lay.addWidget(self.btn_add)
        lay.addWidget(self.btn_remove)
        self.btn_add.clicked.connect(lambda: self.store.open_dialog(self))
        self.btn_remove.clicked.connect(self._remove)
        self.combo.currentIndexChanged.connect(self._on_pick)
        store.listeners.append(self.sync)
        self.sync()

    def sync(self):
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem(self.PLACEHOLDER, None)
        for p in self.store.library:
            self.combo.addItem(Path(p).name, p)
        idx = self.store.library.index(self.store.path) + 1 if self.store.path in self.store.library else 0
        self.combo.setCurrentIndex(idx)
        self.combo.blockSignals(False)
        self.btn_remove.setEnabled(idx > 0)

    def _on_pick(self, i: int):
        path = self.combo.itemData(i) if i >= 0 else None
        if path and path != self.store.path or (path and self.store.x is None):
            if not self.store.load_path(path, self):
                self.sync()
        elif not path:
            self.sync()                      # 안내 줄은 고를 수 없음

    def _remove(self):
        path = self.combo.currentData()
        if path:
            self.store.remove(path)


def _mmss(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


class SeekBar(QWidget):
    """
    곡 재생바: ──●──────  1:23 / 3:45  [⟲ 구간 반복]
    active() 가 True 일 때만(이 탭이 곡을 틀고 있을 때) 움직이고 옮길 수 있음. A/B 는 같은 입력을 보니 위치도 같이 감.
    구간 반복은 버튼 하나: 누르면 지금 위치가 시작 → 다시 누르면 끝(반복 시작) → 한 번 더 누르면 해제.
    구간 밖으로 옮기면 해제.
    """

    STEPS = 1000
    WIDTH = 320                          # 화면 끝까지 늘어나지 않게

    def __init__(self, playback, active, parent=None):
        super().__init__(parent)
        self.pb = playback
        self.active = active                 # () -> bool
        self._guard = False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, self.STEPS)
        self.slider.setFixedWidth(self.WIDTH)
        self.slider.setToolTip("드래그하거나 눌러서 곡 위치를 옮겨요. A/B 둘 다 같은 위치로 가요.")
        self.time_lb = QLabel("0:00 / 0:00")
        self.time_lb.setMinimumWidth(90)
        self.btn_loop = QPushButton("⟲ 구간 시작")
        self.btn_loop.setToolTip("같은 구간(후렴 등)만 반복해서 비교할 때.\n"
                                 "① 시작할 곳에서 누르기 → ② 끝낼 곳에서 다시 누르면 그 구간만 반복 → ③ 한 번 더 누르면 해제.\n"
                                 "재생바로 구간 밖을 누르면 반복이 풀려요. A/B 를 바꿔도 같은 구간이에요.")
        self._loop_a: float | None = None     # 시작만 찍은 상태
        lay.addWidget(self.slider)
        lay.addWidget(self.time_lb)
        lay.addWidget(self.btn_loop)
        lay.addStretch(1)
        self.slider.valueChanged.connect(self._on_slider)
        self.btn_loop.clicked.connect(self.loop_click)
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    def _on(self) -> bool:
        try:
            return bool(self.active()) and self.pb.engine.duration_sec > 0
        except Exception:  # noqa: BLE001 - 상태 확인 실패는 '꺼짐'으로
            return False

    def refresh(self):
        on = self._on()
        self.slider.setEnabled(on)
        self.btn_loop.setEnabled(on)
        if not on:
            self._set(0)
            self.time_lb.setText("—:— / —:—")
            self._loop_a = None
            self._loop_text()
            return
        if self.slider.isSliderDown():       # 드래그 중엔 손가락 위치 그대로
            return
        dur = self.pb.engine.duration_sec
        pos = self.pb.engine.position_sec
        self._set(int(round(pos / dur * self.STEPS)) if dur else 0)
        self.time_lb.setText(f"{_mmss(pos)} / {_mmss(dur)}")
        self._loop_text()

    def _set(self, v: int):
        self._guard = True
        self.slider.setValue(v)
        self._guard = False

    def _on_slider(self, v: int):
        if self._guard or not self._on():
            return
        dur = self.pb.engine.duration_sec
        t = v / self.STEPS * dur
        lp = self.pb.engine.loop_sec
        if lp is not None and not lp[0] <= t < lp[1]:
            self.pb.engine.set_loop(None)        # 구간 밖으로 옮기면 반복 해제
        self.pb.seek(t)
        self.time_lb.setText(f"{_mmss(t)} / {_mmss(dur)}")
        self._loop_text()

    def loop_click(self):
        """⟲ 버튼: 시작 찍기 → 끝 찍기(반복 시작) → 해제."""
        if not self._on():
            return
        eng = self.pb.engine
        if eng.loop_sec is not None:
            eng.set_loop(None)
            self._loop_a = None
        elif self._loop_a is None:
            self._loop_a = eng.position_sec
        else:
            eng.set_loop(self._loop_a, eng.position_sec)
            self._loop_a = None
        self._loop_text()

    def _loop_text(self):
        lp = self.pb.engine.loop_sec if self._on() else None
        if lp is not None:
            self.btn_loop.setText(f"⟲ {_mmss(lp[0])}–{_mmss(lp[1])} 반복 중 (해제)")
        elif self._loop_a is not None:
            self.btn_loop.setText(f"⟲ {_mmss(self._loop_a)}~ 끝 찍기")
        else:
            self.btn_loop.setText("⟲ 구간 시작")
