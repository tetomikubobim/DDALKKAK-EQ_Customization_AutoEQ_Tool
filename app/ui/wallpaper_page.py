"""
'월페이퍼' 탭: 앱 창 배경으로 깔 영상 · 월페이퍼 고르기. 실제로 까는 건 backdrop.py, 목록은 core/wallpapers.py.
설정은 앱 설정(ui_prefs)의 "wallpaper" 하나에: on · id · tint(배경 가리기 %) · card(카드 불투명 %) · blur · sound · files · engine ·
view(월페이퍼 탭을 접음 = 배경만) · quality · scope("all" 모든 탭 | "tab" 월페이퍼 탭에만).
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QImageReader, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QGridLayout, QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QSlider, QVBoxLayout, QWidget)

from ..core import ui_prefs, we_window, wallpapers as wp
from . import theme
from .backdrop import QUALITY
from .common import Card, button_row, hint, muted_label, plain_tip, status_label, toast
from .theme import role

DEFAULTS = {"on": False, "view": False, "quality": 2, "scope": "all", "id": "", "tint": 35, "card": 78, "blur": 0, "sound": False, "files": [], "engine": ""}
THUMB = QSize(208, 117)
QUALITY_NAMES = ("절약", "보통", "높음", "최고")         # backdrop.QUALITY 와 같은 차례
BLUR_NAMES = ("없음", "약하게", "보통", "세게")


def prefs() -> dict:
    d = ui_prefs.get("wallpaper", {})
    return {**DEFAULTS, **(d if isinstance(d, dict) else {})}


def load_preview(path: str, size: QSize | None = None) -> QImage | None:
    """미리보기 그림 첫 장 (움짤도). size 를 주면 꽉 차게 잘라서."""
    if not path:
        return None
    r = QImageReader(path)
    r.setDecideFormatFromContent(True)                  # 확장자와 내용이 다른 것이 있음
    img = r.read()
    if img.isNull():
        return None
    if size is None:
        return img
    s = img.scaled(size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    return s.copy((s.width() - size.width()) // 2, (s.height() - size.height()) // 2, size.width(), size.height())


def tile(img: QImage | None, w: wp.Wallpaper) -> QPixmap:
    """목록 그림: 둥근 미리보기 + 종류 · 음악 반응 표시."""
    pm = QPixmap(THUMB)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, THUMB.width(), THUMB.height()), 10, 10)
    p.setClipPath(path)
    p.fillRect(pm.rect(), QColor(40, 42, 52))
    if img is not None:
        p.drawImage(0, 0, img)
    else:
        p.setPen(QColor(150, 154, 170))
        p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, "미리보기 없음")
    f = QFont(p.font())
    f.setPixelSize(11)
    f.setBold(True)
    p.setFont(f)
    text = wp.KIND_LABELS[w.kind] + ("  ♪ 음악 반응" if w.audio else "")
    tw = p.fontMetrics().horizontalAdvance(text) + 14
    box = QRectF(6, THUMB.height() - 25, tw, 19)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(0, 0, 0, 165))
    p.drawRoundedRect(box, 6, 6)
    p.setPen(QColor(255, 255, 255))
    p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
    p.end()
    return pm


class WallpaperPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.items: list[wp.Wallpaper] = []
        self.shown: list[wp.Wallpaper] = []
        self.engine = None
        self._tiles: dict[str, QPixmap] = {}
        self._gen = 0
        self._box: dict | None = None                     # 목록 · 미리보기를 읽는 스레드와 주고받는 상자
        self._loaded = False
        d = prefs()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.SP3)

        top = Card("창 배경", help_text="고른 월페이퍼를 이 창 뒤에 깔아요. Windows 바탕화면은 안 바뀌어요.\n\n"
                                      "영상은 앱이 직접 틀어요. 씬 · 웹은 월페이퍼 엔진이 그려 주는 거라 엔진이 켜져 있어야 해요. "
                                      "'♪ 음악 반응'은 컴퓨터에서 나는 소리를 따라 움직여요.\n\n"
                                      "창을 숨기거나 최소화하면 배경도 쉬어요.")
        self.chk_on = QCheckBox("켜기")
        self.chk_on.setChecked(bool(d["on"]))
        self.top_card = top
        self.status_lb = status_label(theme.ORANGE, bold=False)
        self.btn_start = QPushButton("월페이퍼 엔진 켜기")
        role(self.btn_start, "soft")
        self.btn_start.setVisible(False)
        self.quality = QComboBox()
        for i, n in enumerate(QUALITY_NAMES):
            self.quality.addItem(n, i)
        self.quality.setCurrentIndex(max(0, min(len(QUALITY_NAMES) - 1, int(d["quality"]))))
        self.quality.setToolTip("배경을 그리는 크기예요.\n절약 = 창의 절반 · 보통 = 3/4 · 높음 = 창 크기 그대로 · 최고 = 1.5배로 그려서 줄임\n"
                                "낮을수록 그래픽카드가 덜 일해요. 씬 · 웹의 초당 장수는 월페이퍼 엔진 설정을 따라요.")
        self.scope = QComboBox()
        self.scope.addItem("모든 탭", "all")
        self.scope.addItem("월페이퍼 탭만", "tab")
        self.scope.setCurrentIndex(max(0, self.scope.findData(d["scope"])))
        self.scope.setToolTip("배경을 어느 탭에 깔지. '월페이퍼 탭만'이면 다른 탭에서는 원래 화면이고 배경도 쉬어요.")
        top.add_header_widget(muted_label("보이는 곳"))
        top.add_header_widget(self.scope)
        top.header.addSpacing(theme.SP3)
        top.add_header_widget(self.chk_on)
        grid = QGridLayout()
        grid.setHorizontalSpacing(theme.SP3)
        self.tint = self._slider(0, 95, d["tint"])
        self.tint.setToolTip("높일수록 배경이 앱 색에 가려져서 글이 잘 보여요")
        self.card = self._slider(30, 100, d["card"])
        self.card.setToolTip("낮출수록 카드 뒤로 배경이 비쳐요")
        self.tint_lb, self.card_lb = muted_label(""), muted_label("")
        for c, (t, s, lb) in enumerate((("배경 가리기", self.tint, self.tint_lb), ("카드 진하기", self.card, self.card_lb))):
            lb.setMinimumWidth(38)
            grid.addWidget(muted_label(t), 0, c * 4)
            grid.addWidget(s, 0, c * 4 + 1)
            grid.addWidget(lb, 0, c * 4 + 2)
            grid.setColumnMinimumWidth(c * 4 + 3, theme.SP3)
            grid.setColumnStretch(c * 4 + 1, 1)
        self.blur = QComboBox()
        for i, n in enumerate(BLUR_NAMES):
            self.blur.addItem(n, i)
        self.blur.setCurrentIndex(max(0, min(len(BLUR_NAMES) - 1, int(d["blur"]))))
        self.chk_sound = QCheckBox("영상 소리")
        self.chk_sound.setToolTip("영상 파일에 든 소리. 켜면 듣던 음악과 섞여요. 씬 · 웹의 소리는 늘 꺼요.")
        self.chk_sound.setChecked(bool(d["sound"]))
        grid.addWidget(muted_label("흐리게"), 0, 8)
        grid.addWidget(self.blur, 0, 9)
        grid.setColumnMinimumWidth(10, theme.SP3)
        grid.addWidget(self.chk_sound, 0, 11)
        top.body.addLayout(grid)
        top.body.addLayout(button_row(self.status_lb, self.btn_start))
        lay.addWidget(top)

        lib = Card("고르기")
        lib.add_header_widget(muted_label("화질"))
        lib.add_header_widget(self.quality)
        self.search_ed = QLineEdit()
        self.search_ed.setPlaceholderText("이름으로 찾기")
        self.search_ed.setClearButtonEnabled(True)
        self.kind_cb = QComboBox()
        for n, k in (("모든 종류", None), ("영상", "video"), ("씬", "scene"), ("웹", "web")):
            self.kind_cb.addItem(n, k)
        self.chk_audio = QCheckBox("음악에 반응하는 것만")
        self.btn_add = QPushButton("+ 영상 파일 추가…")
        role(self.btn_add, "primary")
        self.btn_remove = QPushButton("목록에서 빼기")
        self.btn_remove.setToolTip("직접 추가한 영상을 목록에서만 빼요 (파일은 안 지워요)")
        role(self.btn_remove, "ghost")
        self.btn_engine = QPushButton("월페이퍼 엔진 폴더…")
        self.btn_reload = QPushButton("새로고침")
        role(self.btn_reload, "ghost")
        row = button_row(self.search_ed, self.kind_cb, self.chk_audio, None, self.btn_remove, self.btn_reload,
                         self.btn_engine, self.btn_add)
        self.search_ed.setMinimumWidth(220)
        lib.body.addLayout(row)
        self.count_lb = hint("")
        lib.body.addWidget(self.count_lb)
        self.view = QListWidget()
        self.view.setObjectName("wallGrid")
        self.view.setViewMode(QListView.ViewMode.IconMode)
        self.view.setResizeMode(QListView.ResizeMode.Adjust)
        self.view.setMovement(QListView.Movement.Static)
        self.view.setIconSize(THUMB)
        self.view.setGridSize(QSize(THUMB.width() + 18, THUMB.height() + 38))
        self.view.setUniformItemSizes(True)
        self.view.setWordWrap(False)
        self.view.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.view.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        lib.body.addWidget(self.view, 1)
        lay.addWidget(lib, 1)
        self.lib_card = lib

        self.spacer = QWidget()                           # 접었을 때 카드 대신 (배경이 비치는 빈 곳)
        self.spacer.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.spacer.hide()
        lay.addWidget(self.spacer, 1)

        self._poll = QTimer(self)
        self._poll.setInterval(80)
        self._poll.timeout.connect(lambda: self._on_poll())
        self._find = QTimer(self)
        self._find.setSingleShot(True)
        self._find.setInterval(150)
        self._find.timeout.connect(lambda: self.refill())
        self._save = QTimer(self)
        self._save.setSingleShot(True)
        self._save.setInterval(300)
        self._save.timeout.connect(lambda: self._save_sliders())
        self.chk_on.toggled.connect(lambda on: self.set_on(on))
        self.quality.currentIndexChanged.connect(lambda i: (self._put(quality=i), win.backdrop.set_quality(QUALITY[i])))
        self.btn_start.clicked.connect(lambda: self.start_engine())
        self.tint.valueChanged.connect(lambda _v: self._look())
        self.card.valueChanged.connect(lambda _v: self._look())
        self.blur.currentIndexChanged.connect(lambda i: (self._put(blur=i), win.backdrop.set_blur(i)))
        self.scope.currentIndexChanged.connect(lambda _i: (self._put(scope=self.scope.currentData()), self.tab_changed()))
        self.chk_sound.toggled.connect(lambda on: (self._put(sound=on), win.backdrop.set_sound(on)))
        self.search_ed.textChanged.connect(lambda _t: self._find.start())
        self.kind_cb.currentIndexChanged.connect(lambda _i: self.refill())
        self.chk_audio.toggled.connect(lambda _on: self.refill())
        self.btn_add.clicked.connect(lambda: self.add_files())
        self.btn_remove.clicked.connect(lambda: self.remove_file())
        self.btn_engine.clicked.connect(lambda: self.pick_engine())
        self.btn_reload.clicked.connect(lambda: self.reload())
        self.view.itemClicked.connect(lambda it: self.choose(self.shown[self.view.row(it)]))
        self.view.currentRowChanged.connect(lambda _r: self._buttons())
        win.backdrop.status.connect(lambda t: self.set_status(t))
        win.backdrop.engine_changed.connect(lambda: self.tab_changed())
        self._labels()
        self._buttons()
        self._show_current()

    @staticmethod
    def _slider(lo, hi, v) -> QSlider:
        s = QSlider(Qt.Orientation.Horizontal)
        s.setRange(lo, hi)
        s.setValue(int(v))
        s.setMinimumWidth(120)
        return s

    @staticmethod
    def _put(**kv):
        ui_prefs.put("wallpaper", {**prefs(), **kv})

    # ---------- 시작할 때 ----------
    def restore(self):
        """저장해 둔 배경을 다시 켬 (목록은 탭을 열 때 읽음)."""
        d = prefs()
        self.engine = self.engine_dir()
        self.win.backdrop.engine_dir = self.engine
        self.win.backdrop.blur, self.win.backdrop.sound = int(d["blur"]), bool(d["sound"])
        self.win.backdrop.quality = QUALITY[self.quality.currentIndex()]
        self.win.backdrop.clean_leftover()
        self._apply()

    def set_folded(self, on: bool):
        """접기(배경만) · 펴기. 기억해 둠."""
        self._put(view=bool(on))
        self.tab_changed()

    def tab_changed(self):
        """탭을 옮김 · '보이는 곳'을 바꿈: 이 탭에 배경을 깔지."""
        win = self.win
        win.backdrop.set_here((self.scope.currentData() == "all" or win.tabs.currentIndex() == win._wall_tab)
                              and not win.lyrics.art_here())       # 가사 탭의 키네틱 타이포그래피와는 번갈아
        view = self.viewing()
        self.top_card.setVisible(not view)
        self.lib_card.setVisible(not view)
        self.spacer.setVisible(view)
        win.set_viewing(view)
        win.fold_handle.set_folded(view)
        win.fold_handle.setVisible(win.backdrop.shown and win.tabs.currentIndex() == win._wall_tab)
        self._glass()

    def viewing(self) -> bool:
        """지금 배경만 보여야 하는지 (월페이퍼 탭이고, 배경이 깔려 있고, 접어 둠)."""
        b, win = self.win.backdrop, self.win
        return bool(prefs()["view"]) and b.shown and win.tabs.currentIndex() == win._wall_tab

    def _glass(self):
        b = self.win.backdrop
        self.win.lyrics.set_glass(b.shown)
        self.win.set_glass(b.shown, 0 if self.viewing() else self.tint.value(), self.card.value())

    @staticmethod
    def engine_dir():
        return wp.normalize_engine_dir(prefs()["engine"]) or wp.find_engine()

    # ---------- 켜기 · 고르기 ----------
    def current(self) -> wp.Wallpaper | None:
        return wp.load_one(prefs()["id"])

    def _apply(self):
        """설정대로 배경을 켜거나 끔."""
        d = prefs()
        w = self.current() if d["on"] else None
        if w is not None and not w.exists:
            w = None
        pm = None
        if w is not None:
            img = load_preview(w.preview)
            pm = QPixmap.fromImage(img) if img is not None else None
        self.win.backdrop.set_wallpaper(w, pm)
        self.tab_changed()
        self._show_current()

    def _show_current(self):
        d, w = prefs(), self.current()
        if w is None and d["id"]:
            self.set_status("고른 월페이퍼가 없어졌어요 — 아래에서 다시 골라 주세요")

    def set_on(self, on: bool):
        self._put(on=bool(on))
        self._apply()
        if on and not prefs()["id"]:
            self.set_status("아래에서 하나 고르면 바로 깔려요")

    def choose(self, w: wp.Wallpaper):
        if not w.exists:
            self.set_status("파일을 찾을 수 없어요: " + w.file)
            return
        self._put(id=w.id, on=True)
        self.chk_on.blockSignals(True)
        self.chk_on.setChecked(True)
        self.chk_on.blockSignals(False)
        self.set_status("")
        self._apply()

    def set_status(self, text: str):
        if text and text != self.status_lb.text() and self.viewing():      # 접어 둔 동안은 카드가 안 보이므로 잠깐 띄움
            toast(self.win, text, 5000)
        self.status_lb.setText(text)
        self.btn_start.setVisible("꺼져" in text)

    def start_engine(self):
        if self.engine is not None and we_window.start_engine(self.engine):
            self.status_lb.setText("월페이퍼 엔진을 켜는 중…")
            self.btn_start.setVisible(False)

    # ---------- 보이는 정도 ----------
    def _labels(self):
        self.tint_lb.setText(f"{self.tint.value()}%")
        self.card_lb.setText(f"{self.card.value()}%")

    def _look(self):
        self._labels()
        self._glass()
        self._save.start()

    def _save_sliders(self):
        self._put(tint=self.tint.value(), card=self.card.value())

    # ---------- 목록 ----------
    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        if not self._loaded:
            self.reload()

    def reload(self):
        self._loaded = True
        self._gen += 1
        self.engine = self.engine_dir()
        self.win.backdrop.engine_dir = self.engine
        self.count_lb.setText("월페이퍼를 읽는 중…")
        box = self._box = {"gen": self._gen, "items": None, "tiles": []}
        files, engine, have = list(prefs()["files"]), self.engine, set(self._tiles)

        def work():                                       # 화면 객체는 안 건드림 (QImage 만)
            items = [wp.from_file(f) for f in files]
            try:
                items += wp.scan_engine(engine) if engine is not None else []
            finally:
                box["items"] = items
            for w in items:
                if box.get("stop"):
                    return
                if w.id not in have:
                    box["tiles"].append((w, load_preview(w.preview, THUMB)))
        box["th"] = threading.Thread(target=work, daemon=True)
        box["th"].start()
        self._poll.start()

    def _on_poll(self):
        box = self._box
        if box is None:
            self._poll.stop()
            return
        if box["items"] is None:
            return
        ended = not box["th"].is_alive()
        if not box.get("filled"):
            box["filled"] = True
            self.items = box["items"]
            self.refill()
        rows = {w.id: i for i, w in enumerate(self.shown)}
        while box["tiles"]:
            w, img = box["tiles"].pop(0)
            pm = self._tiles[w.id] = tile(img, w)
            if w.id in rows:
                self.view.item(rows[w.id]).setIcon(QIcon(pm))
        if ended:
            self._box = None
            self._poll.stop()

    def refill(self):
        self.shown = wp.search(self.items, self.search_ed.text(), self.kind_cb.currentData(), self.chk_audio.isChecked())
        cur = prefs()["id"]
        self.view.blockSignals(True)
        self.view.clear()
        for i, w in enumerate(self.shown):
            it = QListWidgetItem(QIcon(self._tiles.get(w.id) or tile(None, w)), w.title)
            it.setToolTip(plain_tip(w.title) + ("" if w.exists else "\n파일을 찾을 수 없어요"))
            it.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            self.view.addItem(it)
            if w.id == cur:
                self.view.setCurrentRow(i)
        self.view.blockSignals(False)
        n = len(self.items)
        t = f"{n}개" if len(self.shown) == n else f"{n}개 중 {len(self.shown)}개"
        if self.engine is None:
            t = (t + " · " if n else "") + "월페이퍼 엔진을 찾지 못했어요 — 설치돼 있으면 '월페이퍼 엔진 폴더…'로 알려 주세요. 영상 파일은 없어도 돼요."
        else:
            t += " · 누르면 바로 깔려요"
        self.count_lb.setText(t)
        self._buttons()

    def _selected(self) -> wp.Wallpaper | None:
        r = self.view.currentRow()
        return self.shown[r] if 0 <= r < len(self.shown) else None

    def _buttons(self):
        w = self._selected()
        self.btn_remove.setVisible(w is not None and w.mine)

    def add_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "배경으로 쓸 영상", "",
                                                "영상 (" + " ".join("*" + e for e in wp.VIDEO_EXT) + ");;모든 파일 (*)")
        self.add_paths(files)

    def add_paths(self, files: list[str]):
        have = list(prefs()["files"])
        new = [f for f in files if f not in have]
        if not files:
            return
        self._put(files=have + new)
        self.reload()
        self.choose(wp.from_file(files[0]))

    def remove_file(self):
        w = self._selected()
        if w is None or not w.mine:
            return
        self._put(files=[f for f in prefs()["files"] if f != w.file])
        if prefs()["id"] == w.id:
            self._put(id="", on=False)
            self.chk_on.setChecked(False)
            self._apply()
        self.reload()

    def pick_engine(self):
        d = QFileDialog.getExistingDirectory(self, "월페이퍼 엔진 폴더 (wallpaper_engine)", str(self.engine or ""))
        if d:
            self.set_engine(d)

    def set_engine(self, path: str) -> bool:
        p = wp.normalize_engine_dir(path)
        if p is None:
            QMessageBox.information(self, "월페이퍼 엔진", "이 폴더에는 월페이퍼 엔진이 없어요.\n"
                                                        "보통 Steam\\steamapps\\common\\wallpaper_engine 이에요.")
            return False
        self._put(engine=str(p))
        self.reload()
        if prefs()["on"]:
            self._apply()
        return True
