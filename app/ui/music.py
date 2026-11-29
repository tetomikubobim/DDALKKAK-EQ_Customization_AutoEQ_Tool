"""
탭들이 같이 쓰는 '내 음악' (취향 A/B · EQ 미리 듣기) + 음원 라이브러리.

- 한 번 불러온 음원은 라이브러리(%APPDATA%\\DDALKKAK_EQ\\music_library.json)에 경로가 등록돼서
  다음부터는 목록에서 바로 고를 수 있음
- 마지막으로 쓴 곡은 다음 실행 때 자동으로 골라 둠 (실제 디코딩은 처음 재생할 때)
"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox, QApplication, QWidget, QHBoxLayout, QComboBox, QPushButton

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
