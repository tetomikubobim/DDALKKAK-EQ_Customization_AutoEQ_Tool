"""
'스템EQ' 탭의 곡별 기억: 기억해 둔 곡이 나오는 동안만 그 곡의 스템 값을 쓰고, 끝나면 원래 값으로.

- 지금 곡은 가사 탭의 Watcher(core/now_playing.py)가 알려 줌. 듣는 장치에 스템 분리가 켜져 있을 때만 봄.
- 바꾸는 때: 새 곡의 시작 + 스템 지연 (소리가 그만큼 늦게 나오니까).
- 기억한 곡이 나오는 동안 고친 것은 그 곡에 바로 저장 (모드와 같은 방식). 스템 분리 자체는 켜고 끄지 않음.
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget

from ..core import chains, lyrics as ly, stems
from . import theme
from .common import ElideLabel, button_row, hint, plain_tip, toast
from .theme import role

SETTLE_S = 0.15                 # 곡이 바뀐 직후엔 제목 · 가수가 따로 옴
LATE_POS_S = 1.0                # 그때 앞 곡의 위치가 남아 있을 수 있어서 이만큼은 기다려 봄
START_S = 15.0                  # 위치가 이 안이면 곡이 막 시작한 것 → 소리가 바뀌는 때에 맞춤
LEAD_S = 0.15                   # 설정을 보내고 엔진이 읽기까지
GONE_S = 3.0                    # 재생 정보가 이만큼 없으면 곡이 끝난 것


class SongRow(QWidget):
    def __init__(self, page):
        super().__init__()
        self.page, self.win = page, page.win
        self.store = stems.SongStore()
        self.cur = ""                                         # 지금 소리에 맞춘 곡 (Track.key)
        self.name = ("", "")
        self._seen = ("", 0.0)
        self._start: tuple[str, str, dict] | None = None      # (장치, 곡, 그 곡이 시작할 때의 값)
        self.song_lb = ElideLabel()
        self.btn_keep = QPushButton("이 곡에 기억")
        self.btn_keep.setCheckable(True)
        self.btn_keep.clicked.connect(lambda _on: self.toggle())
        self.btn_list = role(QPushButton(""), "ghost")
        self.btn_list.setToolTip("기억해 둔 곡을 보고 지워요")
        self.btn_list.clicked.connect(lambda: self.show_list())
        lay = button_row(self.song_lb, self.btn_keep, self.btn_list, stretch=False)
        lay.setStretch(0, 1)
        self.setLayout(lay)
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(lambda: self.poll())
        self.show_song()

    # ---------- 지금 곡 ----------
    def target(self) -> chains.Chain | None:
        """듣는 장치에 실제로 걸리는 스템 설정의 체인 (안 나누면 None)."""
        s = self.win.setup
        return next((c for c in (s.chain_for(self.win._listening()), s.main_chain())
                     if c is not None and c.enabled and c.stems and c.stems.get("on")), None) if self.win.info.installed else None

    def tick(self):
        """0.5초마다 (StemsPage.tick)."""
        watch = self.target() is not None and (bool(self.store.songs) or self.page.isVisible())
        self.win.lyrics.keep_watching("stems", watch)
        if watch != self._timer.isActive():
            (self._timer.start if watch else self._timer.stop)()
        if not watch and self.cur:
            self.cur, self._seen = "", ("", 0.0)
        self.sync()

    def poll(self, now: float | None = None):
        now = time.monotonic() if now is None else now
        s = self.win.lyrics.watcher.state
        key = ly.Track(s.title, s.artist).key if s is not None else ""
        if key != self._seen[0]:
            self._seen = (key, now)
        age = now - self._seen[1]
        if key == self.cur or age < (SETTLE_S if key else GONE_S):
            return
        if key and self.cur and s.playing:
            pos = s.position(now)
            if pos >= START_S and age < LATE_POS_S:
                return
            if pos < START_S and pos + LEAD_S < self.page.delay_s():      # 앞 곡의 소리가 아직 나오는 중
                return
        self.keep()
        self.cur, self.name = key, (s.title, s.artist) if s is not None else ("", "")
        self.sync()
        self.show_song()

    def keep(self):
        """지금 곡의 설정이 걸려 있으면 고친 값을 그 곡에."""
        c = self.target()
        if c is not None and self.cur and c.song == self.cur and self.store.put(self.cur, *self.name, c.stems):
            self.show_song()

    def sync(self):
        """기억한 곡이면 그 값으로, 아니면 원래 값으로."""
        t = self.target()
        old = [c for c in self.win.setup.chains if c.song and (c is not t or c.song != self.cur)]
        new = t is not None and self.cur in self.store.songs and t.song != self.cur
        if not old and not new:
            self.keep()
        elif self.win.points.dragging or self.page.points.dragging or self.win.setup.raw_ab:
            return                                            # 끄는 중 · 비교하는 중: 다음 번에
        else:
            def swap():
                for c in old:
                    stems.leave_song(c)
                if new:
                    stems.enter_song(t, self.cur, self.store.songs[self.cur])
                    if self._start is not None and self._start[:2] == (t.device, self.cur):      # 되돌리기로 다시 들어옴
                        t.song_base = stems.values(self._start[2])
            self._swap(swap)
        if t is not None and (self._start is None or self._start[:2] != (t.device, self.cur)):
            self._start = (t.device, self.cur, stems.values(t.song_base if t.song else t.stems))

    def _swap(self, fn):
        """사용자가 고친 게 아니므로 되돌리기 한 칸으로 안 침."""
        w = self.win
        w._remember()
        fn()
        if w._history:
            w._history[-1] = (w.snap_text(), w._history[-1][1])
        self.page.refresh()
        w._graph_timer.start()
        w.apply(quiet=True)

    # ---------- 단추 ----------
    def toggle(self):
        c = self.win._chain()
        if c is None or c is not self.target() or not self.cur:
            self.show_song()
            return
        if self.cur in self.store.songs:
            self.forget(self.cur)
            return
        self.store.put(self.cur, *self.name, c.stems)
        base = self._start[2] if self._start is not None and self._start[:2] == (c.device, self.cur) else c.stems
        c.song, c.song_base = self.cur, stems.values(base)    # 이 곡에서 바꾼 것은 이 곡에만
        self.win._changed("이 곡에 기억했어요 — 다른 곡에서는 원래 값으로 돌아가요")
        self.show_song()

    def forget(self, key: str):
        self.store.remove(key)
        self.sync_forgotten(key)
        toast(self.win, "이 곡의 기억을 지웠어요")
        self.show_song()

    def sync_forgotten(self, key: str):
        on = [c for c in self.win.setup.chains if c.song == key]
        if on:
            self._swap(lambda: [stems.leave_song(c) for c in on])

    def show_song(self):
        have, c = self.cur in self.store.songs, self.win._chain()
        mine = c is not None and c is self.target()
        name = " — ".join(x for x in self.name if x)
        text = ("♪ " + name + ("   ·   이 곡의 값이에요. 고치면 이 곡에만 저장돼요" if have else "")) if self.cur else "♪ 음악을 틀면 곡마다 값을 따로 기억해 둘 수 있어요"
        self.song_lb.set_full(text)
        self.song_lb.setToolTip(plain_tip(name) if name else "")
        self.btn_keep.setChecked(have)
        self.btn_keep.setText("기억한 곡 ✓" if have else "이 곡에 기억")
        self.btn_keep.setToolTip("누르면 기억을 지우고 원래 값으로 돌아가요" if have else
                                 "지금 값을 이 곡에만 써요. 다음에 이 곡이 나오면 저절로 바뀌고, 끝나면 원래 값으로 돌아가요")
        self.btn_keep.setEnabled(bool(self.cur) and mine)
        n = len(self.store.songs)
        self.btn_list.setText(f"목록 {n}")
        self.btn_list.setVisible(n > 0)

    def show_list(self):
        dlg = SongList(self)
        dlg.exec()
        dlg.deleteLater()

    def shutdown(self):
        self._timer.stop()
        self.keep()


class SongList(QDialog):
    def __init__(self, row: SongRow):
        super().__init__(row.win)
        self.row = row
        self.setWindowTitle("기억한 곡")
        self.resize(460, 420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.SP5, theme.SP4, theme.SP5, theme.SP4)
        lay.setSpacing(theme.SP3)
        lay.addWidget(hint("이 곡들이 나오면 스템 값이 저절로 바뀌어요. 곡 제목과 가수가 같아야 같은 곡으로 봐요."))
        self.list = QListWidget()
        self.list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        for key, d in sorted(row.store.songs.items(), key=lambda x: (x[1]["artist"].lower(), x[1]["title"].lower())):
            it = QListWidgetItem(" — ".join(x for x in (d["title"], d["artist"]) if x))
            it.setData(Qt.ItemDataRole.UserRole, key)
            self.list.addItem(it)
        lay.addWidget(self.list, 1)
        self.btn_del = QPushButton("고른 곡 지우기")
        self.btn_del.clicked.connect(self.remove)
        self.btn_del.setEnabled(False)
        self.list.itemSelectionChanged.connect(lambda: self.btn_del.setEnabled(bool(self.list.selectedItems())))
        close = role(QPushButton("닫기"), "primary")
        close.clicked.connect(self.accept)
        lay.addLayout(button_row(self.btn_del, None, close))

    def remove(self):
        for it in self.list.selectedItems():
            self.row.forget(it.data(Qt.ItemDataRole.UserRole))
            self.list.takeItem(self.list.row(it))
