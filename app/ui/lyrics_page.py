"""
'가사' 탭: 지금 재생 중인 곡(core/now_playing.py)의 싱크 가사(core/lyrics.py)를 보여 줌.
기본 화면 = lyrics_view.py, 키네틱 타이포그래피 = lyrics_stage.py (켜면 이 탭에서는 월페이퍼가 쉼 — wallpaper_page.tab_changed).
작은 창 = lyrics_mini.py. 탭이나 작은 창이 보일 때만 곡을 보고 가사를 찾음.
자동 싱크 = core/lyrics_sync.py (늘 다른 가사와 비교 · 보기 메뉴에서 켜면 스템EQ 의 보컬로, 기본 끔). 곡마다 한 번, 직접 맞춘 곡은 안 건드림.
설정은 앱 설정(ui_prefs)의 "lyrics" 하나에: pron · trans · size · art · mini · vsync (보컬 싱크).
"""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QActionGroup, QColor, QFontMetrics, QImage, QKeySequence, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QPushButton,
                               QStackedWidget, QVBoxLayout, QWidget)

from ..core import llm, lyrics as ly, lyrics_llm, lyrics_sync, now_playing, ui_prefs
from ..core.heard import Heard
from ..core.karaoke import VocalTap
from . import theme
from .common import ElideLabel, button_row, hint, plain_tip, toast
from .karaoke_bar import KaraokeBar
from .lyrics_mini import MiniLyrics
from .lyrics_motion import NAMES
from .lyrics_stage import LyricsStage
from .lyrics_view import SIZES, LyricsView, cover_palette
from .theme import role

DEFAULTS = {"pron": False, "trans": True, "size": 1, "art": False, "mini": {}, "vocal_sync": False, "vsync": None,
            "kara_vocal": -100.0, "kara_pron": True, "kara_mic": "", "pron_en": False}
VOCAL_EVERY_S = 3.0             # 보컬로 맞추기: 모은 것을 이만큼마다 다시 봄
SETTLE_S = 0.15                 # 곡이 바뀐 직후엔 제목 · 가수가 따로 오므로 잠깐 기다렸다 찾음
OFFSET_STEP = 0.5
SOURCES = {"alsong": "알송", "lrclib": "LRCLIB"}
REASONS = {"none": "가사를 못 찾았어요. '가사 고르기'에서 직접 찾아볼 수 있어요.", "error": "가사 서버에 연결하지 못했어요.",
           "not-music": "음악이 아닌 것 같아요."}


def prefs() -> dict:
    d = ui_prefs.get("lyrics", {})
    return {**DEFAULTS, **(d if isinstance(d, dict) else {})}


def put(**kv):
    ui_prefs.put("lyrics", {**prefs(), **kv})


def fmt_time(sec: float) -> str:
    return f"{int(sec) // 60}:{int(sec) % 60:02d}" if sec > 0 else ""


def clock_text(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


class SongClock:
    """재생 위치를 매끄럽게: 보고가 조금씩 어긋나면 천천히 따라가고, 크게 다르면(되감기 · 새 곡) 바로 옮김."""

    def __init__(self):
        self.id = ""
        self.pos = 0.0
        self.at = 0.0

    def position(self, s, now: float | None = None) -> float:
        if s is None:
            self.id = ""
            return 0.0
        now = time.monotonic() if now is None else now
        want = s.position(now)
        dt = max(0.0, now - self.at)
        est = self.pos + (dt * s.rate if s.playing else 0.0)
        if s.id != self.id or not s.playing or abs(want - est) > 0.4:
            est = want
        else:
            est += max(-0.2 * dt, min(0.2 * dt, want - est))      # 뒤로 가지 않게
        self.id, self.pos, self.at = s.id, est, now
        return est


class Beat:
    """레벨 미터 피크 → 튀는 정도 0~1: 평소 크기보다 갑자기 커진 만큼."""

    def __init__(self):
        self.fast = self.slow = 0.0

    def push(self, peak: float | None) -> float:
        if peak is None:
            self.fast = self.slow = 0.0
            return 0.0
        self.fast = max(peak, self.fast * 0.80)
        self.slow += (peak - self.slow) * 0.06
        return max(0.0, min(1.0, (self.fast - self.slow) / (self.slow + 0.05) * 1.1))


class TransportButton(QPushButton):
    """이전 곡 · 재생/정지 · 다음 곡 · 한 곡 반복 · 싱크 −/+ (그림은 직접 그림 — 글꼴에 따라 치우치지 않게)."""

    def __init__(self, kind: str, tip: str):
        super().__init__("")
        self.kind, self.playing, self.on = kind, False, False
        role(self, "ghost")
        self.setFixedSize(34, 34)
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setEnabled(False)

    def set_playing(self, on: bool):
        if on != self.playing:
            self.playing = on
            self.update()

    def set_on(self, on: bool):
        """한 곡 반복이 켜졌는지."""
        if on != self.on:
            self.on = on
            self.setToolTip("한 곡 반복 켜짐" if on else "한 곡 반복")
            self.setAccessibleName(self.toolTip())
            self.update()

    def paintEvent(self, e):  # noqa: N802
        super().paintEvent(e)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.TEXT if self.isEnabled() else theme.TEXT3))
        p.setOpacity(1.0 if self.isEnabled() else 0.45)
        p.translate(self.width() / 2, self.height() / 2)
        if self.kind == "repeat":
            c = QColor(theme.ACCENT if self.on else theme.TEXT if self.isEnabled() else theme.TEXT3)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(c, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            path = QPainterPath(QPointF(-8, 1))                # 위: 왼쪽 → 오른쪽 화살표, 아래: 그 반대
            path.lineTo(-8, -1)
            path.quadTo(-8, -5, -4, -5)
            path.lineTo(4, -5)
            path.moveTo(8, -1)
            path.lineTo(8, 1)
            path.quadTo(8, 5, 4, 5)
            path.lineTo(-4, 5)
            p.drawPath(path)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawPolygon([QPointF(3.5, -8.2), QPointF(8, -5), QPointF(3.5, -1.8)])
            p.drawPolygon([QPointF(-3.5, 8.2), QPointF(-8, 5), QPointF(-3.5, 1.8)])
            p.drawPolygon([QPointF(-0.5, -2.8), QPointF(1, -2.8), QPointF(1, 2.8), QPointF(-0.5, 2.8), QPointF(-0.5, -1.2), QPointF(-1.7, -0.7),
                           QPointF(-1.7, -2.0)])               # 숫자 1
            return
        if self.kind in ("minus", "plus"):
            p.drawRoundedRect(QRectF(-5, -0.8, 10, 1.6), 0.8, 0.8)
            if self.kind == "plus":
                p.drawRoundedRect(QRectF(-0.8, -5, 1.6, 10), 0.8, 0.8)
            return
        if self.kind == "toggle":
            if self.playing:
                p.drawRoundedRect(QRectF(-6, -7, 4.2, 14), 1.2, 1.2)
                p.drawRoundedRect(QRectF(1.8, -7, 4.2, 14), 1.2, 1.2)
            else:
                p.drawPolygon([QPointF(-5, -7.5), QPointF(8, 0), QPointF(-5, 7.5)])
            return
        if self.kind == "prev":
            p.scale(-1, 1)
        p.drawPolygon([QPointF(-6, -6), QPointF(4, 0), QPointF(-6, 6)])
        p.drawRoundedRect(QRectF(4, -6, 2.4, 12), 1, 1)


class SeekBar(QWidget):
    """재생바: 지금 시각 · 줄 · 곡 길이. 앱이 허용하면 누르거나 끌어서 옮김 (놓을 때 한 번)."""

    seek = Signal(float)
    HOLD_S = 1.5                                  # 옮긴 뒤 앱이 새 위치를 알려 줄 때까지 그 자리에 둠

    def __init__(self):
        super().__init__()
        self.pos, self.duration, self.can_seek = 0.0, 0.0, False
        self._drag: float | None = None
        self._held: tuple[float, float] | None = None       # (옮긴 자리, 언제까지)
        self._shown = None
        f = self.font()
        f.setPixelSize(11)
        self.setFont(f)
        self.setFixedHeight(22)
        self.setMouseTracking(True)
        self.setAccessibleName("재생 위치")

    def set_state(self, pos: float, duration: float, can_seek: bool):
        if duration != self.duration or not can_seek:        # 곡이 바뀜 · 막힘
            self._drag = self._held = None
        if self._held is not None:
            to, until = self._held
            if abs(pos - to) < 1.0 or time.monotonic() > until:
                self._held = None
            else:
                pos = to
        self.duration, self.can_seek = duration, can_seek and duration > 0
        self.pos = max(0.0, min(pos, duration))
        self.setCursor(Qt.CursorShape.PointingHandCursor if self.can_seek else Qt.CursorShape.ArrowCursor)
        shown = (int(self.pos), round(self.pos / duration * self.width() * 2) if duration > 0 else 0, duration, self.can_seek)
        if shown != self._shown:
            self._shown = shown
            self.update()

    def _track(self) -> QRectF:
        w = QFontMetrics(self.font()).horizontalAdvance(clock_text(max(self.duration, 600.0))) + theme.SP2
        return QRectF(w, self.height() / 2 - 2, max(1.0, self.width() - 2 * w), 4)

    def _time_at(self, x: float) -> float:
        r = self._track()
        return max(0.0, min(1.0, (x - r.x()) / r.width())) * self.duration

    def mousePressEvent(self, e):  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self.can_seek:
            self._drag = self._time_at(e.position().x())
            self.update()

    def mouseMoveEvent(self, e):  # noqa: N802
        if self._drag is not None:
            self._drag = self._time_at(e.position().x())
            self.update()

    def mouseReleaseEvent(self, e):  # noqa: N802
        if self._drag is not None and e.button() == Qt.MouseButton.LeftButton:
            to, self._drag = self._drag, None
            self.pos, self._held = to, (to, time.monotonic() + self.HOLD_S)
            self.seek.emit(to)
            self.update()

    def enterEvent(self, _e):  # noqa: N802
        self.update()

    def leaveEvent(self, _e):  # noqa: N802
        self.update()

    def paintEvent(self, _e):  # noqa: N802
        if self.duration <= 0:                               # 길이를 안 알려 주는 앱: 자리만 남김
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t, r, hot = self.pos if self._drag is None else self._drag, self._track(), self.can_seek and (self.underMouse() or self._drag is not None)
        p.setPen(QColor(theme.ACCENT if self._drag is not None else theme.TEXT2))
        p.drawText(QRectF(0, 0, r.x() - theme.SP2, self.height()), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), clock_text(t))
        p.setPen(QColor(theme.TEXT2))
        p.drawText(QRectF(r.right() + theme.SP2, 0, r.x(), self.height()), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   clock_text(self.duration))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.FILL))
        p.drawRoundedRect(r, 2, 2)
        x = r.width() * t / self.duration
        p.setBrush(QColor(theme.ACCENT if self.can_seek else theme.TEXT3))
        p.drawRoundedRect(QRectF(r.x(), r.y(), x, r.height()), 2, 2)
        if hot:
            p.drawEllipse(QPointF(r.x() + x, r.center().y()), 6, 6)


class LyricsPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        d = prefs()
        self.watcher = now_playing.Watcher()
        self._keep: set[str] = set()                          # 탭이 안 보여도 지금 곡을 알아야 하는 것들
        self.finder = ly.Finder()
        self.song = SongClock()
        self.heard, self.line = Heard(), VocalTap()       # 들리는 위치: 엔진이 소리를 늦추는 모습을 봄
        self._line_at, self._line_dev = 0.0, ""
        self.late_line = None                             # 마지막으로 본 VocalTap.line()
        self._beat = Beat()
        self.track: ly.Track | None = None
        self.result: ly.Result | None = None              # None = 찾는 중
        self.offset = 0.0
        self._pending = ("", 0.0)
        self._next: ly.Track | None = None                # 앞 곡의 끝소리가 나오는 동안 (ending) 미리 찾는 다음 곡과 그 가사
        self._early: ly.Result | None = None
        self._look_asked = False
        self._cover_of: tuple | None = None
        self.picker: LyricsPicker | None = None
        self.mini: MiniLyrics | None = None
        self._shown = False                               # 탭이 보이는지 (최소화하면 False)
        self._img: QImage | None = None
        self._sync = self._sync_state("")                 # 이 곡에서 자동 싱크가 한 일

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.SP3)
        self.view = LyricsView(self.clock)
        self.view.seek.connect(lambda t: self.seek(t))
        self.stage = LyricsStage(self.clock)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.view)
        self.stack.addWidget(self.stage)
        lay.addWidget(self.stack, 1)

        # ---- 하단바 ----
        self.cover = QLabel()
        self.cover.setFixedSize(QSize(38, 38))
        self.title_lb = ElideLabel()
        f = self.title_lb.font()
        f.setBold(True)
        self.title_lb.setFont(f)
        self.sub_lb = ElideLabel()
        role(self.sub_lb, "muted")
        names = QWidget()
        nl = QVBoxLayout(names)
        nl.setContentsMargins(0, 0, 0, 0)
        nl.setSpacing(0)
        nl.addWidget(self.title_lb)
        nl.addWidget(self.sub_lb)
        self.keys = {k: TransportButton(k, t) for k, t in (("prev", "이전 곡"), ("toggle", "재생 / 일시정지"), ("next", "다음 곡"), ("repeat", "한 곡 반복"))}
        for k, b in self.keys.items():
            b.clicked.connect(lambda _c=False, k=k: self.press(k))
        self.btn_early = TransportButton("plus", f"{OFFSET_STEP}초 일찍 - 페이지업")
        self.btn_late = TransportButton("minus", f"{OFFSET_STEP}초 늦게 - 페이지다운")
        for b in (self.btn_late, self.btn_early):
            b.setFixedSize(32, 32)                       # 테두리 1px 씩 더해서 옆 단추와 같은 높이
        self.offset_lb = QLabel("")
        self.offset_lb.setObjectName("stepValue")
        self.offset_lb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.offset_lb.setMinimumWidth(50)              # 값이 바뀌어도 단추가 안 움직이게
        name = QLabel("싱크")
        name.setObjectName("stepName")
        self.sync_box = QFrame()                         # [ −  싱크 0초  + ] 한 덩어리
        self.sync_box.setObjectName("stepper")
        sl = QHBoxLayout(self.sync_box)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        self.sync_box.setFixedHeight(34)
        for x in (self.btn_late, name, self.offset_lb, self.btn_early):
            sl.addWidget(x, 0, Qt.AlignmentFlag.AlignVCenter)
        self.offset_lb.setToolTip("이 곡의 싱크 보정 (곡마다 기억해요)")
        self.btn_pick = QPushButton("가사 고르기…")
        self.btn_pick.setToolTip("다른 가사로 바꾸거나 직접 검색해요")
        self.btn_tr = QPushButton("번역")
        self.btn_mini = QPushButton("작은 창")
        self.btn_mini.setCheckable(True)
        self.btn_mini.setToolTip("가사만 작은 창으로 띄워요. 배경이 비치고 늘 맨 위에 있어요")
        self.btn_show = QPushButton("보기 ▾")
        menu = self.show_menu = QMenu(self.btn_show)
        self.act_pron = menu.addAction("발음 줄")
        self.act_trans = menu.addAction("번역 줄")
        for a, k in ((self.act_pron, "pron"), (self.act_trans, "trans")):
            a.setCheckable(True)
            a.setChecked(bool(d[k]))
        self.act_pron_en = menu.addAction("노래방: 영어 노래에도 발음 붙이기")
        self.act_pron_en.setCheckable(True)
        self.act_pron_en.setChecked(bool(d["pron_en"]))
        self.act_pron_en.toggled.connect(lambda on: (put(pron_en=on), self.pron_changed()))
        menu.addSection("글자 크기")
        group = QActionGroup(menu)
        self.size_acts = []
        size = max(0, min(len(SIZES) - 1, int(d["size"])))
        for i, (n, _k) in enumerate(SIZES):
            a = menu.addAction(n)
            a.setCheckable(True)
            a.setChecked(i == size)
            group.addAction(a)
            self.size_acts.append(a)
        self.btn_vocal = QPushButton("보컬 싱크")
        self.btn_vocal.setToolTip("보컬이 시작되는 곳을 듣고 가사 줄과 맞춰요 (곡마다 한 번). 노래방이나 스템EQ 가 켜져 있을 때 들어요.\n"
                                  "끄면 이렇게 맞춘 것을 안 쓰고 원래 가사의 싱크로 돌아가요. 직접 +/− 로 맞춘 곡은 건드리지 않아요.\n"
                                  "(이것과 별개로, 같은 곡의 다른 가사들과 비교해서 맞추는 것은 늘 해요)")
        self.btn_vocal.setCheckable(True)
        self.btn_vocal.clicked.connect(lambda on: (put(vsync=bool(on)), self.vsync_changed()))
        menu.setToolTipsVisible(True)
        menu.addSeparator()
        sub = self.theme_menu = menu.addMenu("키네틱 테마 (이 곡)")
        group2 = QActionGroup(sub)
        self.theme_acts = {}
        for k, n in {"": "자동 (표지 색 · 빠르기)", **NAMES}.items():
            a = self.theme_acts[k] = sub.addAction(n)
            a.setCheckable(True)
            group2.addAction(a)
            a.triggered.connect(lambda _c=False, k=k: self.set_theme(k))
        sub.addSeparator()
        self.act_look = sub.addAction("AI 가 가사를 읽고 고르기")
        self.act_look.triggered.connect(lambda: self.ask_look())
        sub.aboutToShow.connect(lambda: self._show_theme())
        self.chk_art = QPushButton("키네틱")
        self.chk_art.setCheckable(True)
        self.chk_art.setToolTip("키네틱 타이포그래피: 지금 줄을 화면 가득 움직이는 글자와 그림으로 보여줘요. 색과 움직임은 곡마다 달라요 ('보기'에서 고를 수 있어요).\n"
                                "가사가 없는 곡은 스펙트럼이 나와요. 켜면 이 탭에서는 월페이퍼가 쉬어요.")
        self.chk_art.setChecked(bool(d["art"]))
        bar = self.bar = QFrame()
        bar.setObjectName("card")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.kara = KaraokeBar(self, d, put)
        bl = button_row(self.cover, *self.keys.values(), self.kara.btn, names, theme.SP3, self.sync_box, self.btn_vocal, self.btn_pick, self.btn_tr, theme.SP2,
                        self.btn_show, self.btn_mini, self.chk_art, stretch=False)
        bl.setStretch(bl.indexOf(names), 1)             # 단추는 곡명 앞: 제목 길이가 바뀌어도 자리가 안 움직임
        self.seek_bar = SeekBar()
        self.seek_bar.seek.connect(lambda t: self.watcher.seek(t))
        col = QVBoxLayout(bar)
        col.setContentsMargins(theme.SP3, 3, theme.SP4, 7)
        col.setSpacing(1)
        col.addWidget(self.seek_bar)
        col.addLayout(bl)
        lay.addWidget(self.kara)
        lay.addWidget(bar)

        self.view.scale = SIZES[size][1]
        self.stack.setCurrentIndex(1 if self.art_on() else 0)
        self.btn_late.clicked.connect(lambda: self.nudge(-OFFSET_STEP))
        self.btn_early.clicked.connect(lambda: self.nudge(OFFSET_STEP))
        QShortcut(QKeySequence(Qt.Key.Key_PageUp), self, activated=lambda: self.nudge(OFFSET_STEP))         # 이 탭이 보일 때만
        QShortcut(QKeySequence(Qt.Key.Key_PageDown), self, activated=lambda: self.nudge(-OFFSET_STEP))
        self.btn_pick.clicked.connect(lambda: self.open_picker())
        self.btn_tr.clicked.connect(lambda: self.translate())
        self.btn_mini.clicked.connect(lambda: self.toggle_mini())
        self.btn_show.clicked.connect(lambda: self.show_menu.popup(
            self.btn_show.mapToGlobal(QPoint(0, -self.show_menu.sizeHint().height() - 4))))
        self.act_pron.toggled.connect(lambda on: (put(pron=on), self._ask_pron() if on else None, self._show_lines()))
        self.act_trans.toggled.connect(lambda on: (put(trans=on), self._show_lines()))
        for i, a in enumerate(self.size_acts):
            a.triggered.connect(lambda _c=False, i=i: (put(size=i), [v.set_scale(SIZES[i][1]) for v in self.views()]))
        self.chk_art.toggled.connect(lambda on: self.set_art(on))
        self._poll = QTimer(self)
        self._poll.setInterval(100)
        self._poll.timeout.connect(lambda: self.poll())
        self._show_song()
        self._show_lines()
        self.vsync_changed()

    # ---------- 탭이나 작은 창이 보일 때만 ----------
    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        self._shown = True
        self._run_state()

    def hideEvent(self, e):  # noqa: N802
        super().hideEvent(e)
        self._shown = False
        self._run_state()

    def mini_on(self) -> bool:
        return self.mini is not None and self.mini.isVisible()

    def live(self) -> bool:
        return self._shown or self.mini_on() or self.kara.on

    def wants_levels(self) -> bool:
        """앱 창이 안 보여도 레벨이 필요한지 (작은 창의 키네틱)."""
        return self.mini_on() and self.mini.art

    def views(self) -> list[LyricsView]:
        return [self.view] + ([self.mini.view] if self.mini is not None else [])

    def stages(self) -> list[LyricsStage]:
        return [self.stage] + ([self.mini.stage] if self.mini is not None else [])

    def _run_state(self):
        if self.live():
            self.watcher.start()
            self._poll.start()
        else:
            self._poll.stop()
            if self._keep:
                self.watcher.start()
            elif not self.watcher.loop:                   # 우리가 반복하는 곡이 있으면 탭을 닫아도 계속 봄
                self.watcher.stop()

    def keep_watching(self, who: str, on: bool):
        """탭이 안 보여도 지금 곡을 계속 볼지: 곡별 스템EQ(ui/stem_songs.py) · 자동 노멀라이즈(ui/level_match.py)."""
        if on != (who in self._keep):
            (self._keep.add if on else self._keep.discard)(who)
            self._run_state()

    # ---------- 자동 싱크 ----------
    def vocal_on(self) -> bool:
        """보컬을 듣고 싱크를 맞출지. 한 번도 안 골랐으면 노래방에서만 (글자까지 맞추므로 정확함)."""
        d = prefs()
        return bool(d["vsync"]) if d["vsync"] is not None else bool(d["vocal_sync"]) or self.kara.on

    def _offset_of(self, r: ly.Result) -> float:
        """이 가사에 쓸 싱크. '보컬 싱크'를 껐으면 보컬로 맞춘 값 대신 그 전의 값."""
        if r.offset and prefs()["vsync"] is False and self.finder.store.offset_by(self.track) == "vocal":
            return self.finder.store.base_offset(self.track)
        return r.offset

    def vsync_changed(self):
        """'보컬 싱크'를 켜고 끔 · 노래방을 켜고 끔."""
        self.btn_vocal.setChecked(self.vocal_on())
        if self.track is not None and self.result is not None and self.result.ok:
            r = self.finder.store.get(self.track)
            if r is not None and self.finder.store.offset_by(self.track) == "vocal":
                self.offset = self._offset_of(r)
        self._show_offset()

    @staticmethod
    def _sync_state(key: str) -> dict:
        now = time.monotonic()
        return {"key": key, "asked": False, "a": "", "heard": [], "since": None, "last": now, "seen": now, "v": "", "v_done": False}

    def _sync_apply(self, track: ly.Track, off: float, how: str):
        if self.track is not None and track.key == self.track.key:
            self.offset = off
        self.finder.store.set_offset(track, off, by=how)
        self._show_offset()

    def _sync_poll(self):
        got = self.finder.poll_sync()
        while got is not None:                               # 다른 가사와 비교 결과 (곡이 바뀐 뒤에 올 수도 있음)
            track, off, votes, n = got
            store = self.finder.store
            store.set_sync_checked(track)
            if off is not None and off != 0 and store.offset_by(track) in ("", "auto"):
                self._sync_apply(track, off, "auto")
            if self.track is not None and track.key == self._sync["key"]:
                self._sync["a"] = f"다른 가사 {votes}개가 같은 값이에요" if off is not None else f"다른 가사와 비교했지만 모르겠어요 ({n}개)"
                self._show_offset()
            got = self.finder.poll_sync()
        t, r = self.track, self.result
        if t is None or r is None or not r.ok:
            return
        if self._sync["key"] != t.key:
            self._sync = self._sync_state(t.key)
        st, by = self._sync, self.finder.store.offset_by(t)
        if by in ("user", "vocal"):
            return
        if not st["asked"] and not self.finder.store.sync_checked(t):
            st["asked"] = True
            self.finder.check_sync(t, r)
        if st["v_done"]:
            return
        got = self.kara.letters.lag(t.key, self.offset) if self.kara.on and self.vocal_on() else None      # 노래방: 글자까지 맞췄으므로 아래의 크기 비교보다 정확함
        if got is not None and got[1] >= 4:
            st["v_done"], st["v"] = True, f"부르는 글자로 맞췄어요 (가사 {got[1]}줄)"
            if abs(got[0]) >= 0.2:
                self._sync_apply(t, max(-ly.MAX_OFFSET, min(ly.MAX_OFFSET, round(self.offset - got[0], 1))), "vocal")
            self._show_offset()
            return
        s, delay, now = self.watcher.state, self.win.stems.delay_s(), time.monotonic()
        if not self.vocal_on() or self.kara.on and self.kara.letters.running or delay <= 0 or s is None or not s.playing or s.id != t.id:
            return
        for at, db in list(self.win.stems.helper.vocal):    # 이미 들린 것만: 그때의 곡 위치 (스템을 나누면 그만큼 늦게 들림)
            if st["seen"] < at <= now:
                st["heard"].append((s.position(at) - delay, db))
                st["seen"] = at
                st["since"] = st["since"] or now
        if now - st["last"] < VOCAL_EVERY_S:
            return
        st["last"] = now
        off, n = lyrics_sync.vocal_offset(r.lines, st["heard"])
        if off is not None:
            st["v_done"], st["v"] = True, f"보컬로 맞췄어요 (가사 {n}줄)"
            self._sync_apply(t, off, "vocal")
        elif st["since"] is not None and now - st["since"] > lyrics_sync.GIVE_UP_S:
            st["v_done"], st["v"] = True, "보컬로는 모르겠어요 (이 곡은 그만 들어요)"
            self._show_offset()

    # ---------- 작은 창 ----------
    def toggle_mini(self):
        if self.mini_on():
            self.mini.close()
            return
        if self.mini is None:
            keys = {k: TransportButton(k, b.toolTip()) for k, b in self.keys.items() if k != "repeat"}      # 반복은 탭에서만 (작은 창은 좁음)
            for k, b in keys.items():
                b.clicked.connect(lambda _c=False, k=k: self.press(k))
            bar = SeekBar()
            bar.seek.connect(self.seek_bar.seek.emit)         # 큰 재생바와 같은 곳으로 옮김
            m = self.mini = MiniLyrics(self.clock, keys, prefs()["mini"], lambda d: put(mini=d), bar)
            m.view.scale = self.view.scale
            m.changed.connect(lambda: self._mini_changed())
            m.open_app.connect(lambda: self._open_app())
            m.stage.set_theme(self.stage.want, self.stage.hot)
            self._show_song(self._img)
            self._show_lines()
            self._show_keys(self.watcher.state)
            self.lead_changed()
        self.mini.show()

    def kara_changed(self):
        """노래방을 켜고 끔: 키네틱은 노래방에서 안 씀 (사용자 결정) — 고른 것은 남겨 두고 단추와 메뉴만 치움."""
        self.chk_art.setVisible(not self.kara.on)
        self.theme_menu.menuAction().setVisible(not self.kara.on)
        self._show_art()
        self.vsync_changed()

    def lead_changed(self):
        """노래방: 가사가 싱크에 맞춰 흐름."""
        if self.mini is not None:
            self.mini.set_plain(self.kara.on)
        for v in self.stages():
            v.set_lead(self.kara.on, self.kara.fill)
        for v in self.views():
            v.set_lead(self.kara.on, letters=self.kara.sung)

    def _mini_changed(self):
        self.btn_mini.setChecked(self.mini_on())
        self._run_state()
        self.win.run_meter()
        self._auto_look()

    def _open_app(self):
        self.win.tabs.setCurrentIndex(self.win._lyrics_tab)
        self.win.tray.show_window()

    def shutdown(self):
        self.kara.shutdown()
        self.line.close()
        if self.mini is not None:
            self.mini.close()
            self.mini.deleteLater()
            self.mini = None
        self._poll.stop()
        self.finder.cancel()
        self.watcher.stop(2.0)

    def art_on(self) -> bool:
        return self.chk_art.isChecked() and not self.kara.on

    def art_here(self) -> bool:
        """지금 이 탭에서 키네틱 타이포그래피를 보여 주는 중인지 (그동안 월페이퍼는 쉼)."""
        return self.art_on() and self.win.tabs.currentIndex() == self.win._lyrics_tab

    def set_art(self, on: bool):
        put(art=on)
        self._show_art()

    def _show_art(self):
        self.stack.setCurrentIndex(1 if self.art_on() else 0)
        self._auto_look()
        self.win.wall_page.tab_changed()

    def set_glass(self, on: bool):
        """월페이퍼가 비치는 중인지."""
        if on != self.view.glass:
            self.view.glass = on
            self.view.update()

    def set_levels(self, peaks, bands=None):
        """엔진의 레벨 미터 · 대역별 크기 (None = 소리 없음 · 엔진 없음)."""
        on = [s for s in self.stages() if s.isVisible()]
        beat = self._beat.push(max(peaks) if peaks else None) if on else 0.0
        for s in on:
            s.beat = beat
            s.spec.push(bands)

    # ---------- 시간 ----------
    def clock(self) -> float:
        return self.heard_pos() + self.offset

    def heard_pos(self) -> float:
        """지금 들리는 곡 위치 (스템을 나누면 소리가 늦음 — 되감은 뒤에는 그 자리의 소리가 나올 때까지 거기서 기다림)."""
        s, now, st = self.watcher.state, time.monotonic(), self.win.stems
        pos = self.song.position(s, now)
        if now - self._line_at > 0.5:
            self._line_at, self._line_dev = now, self.win._listening() if self.win.setup.enabled and st.helper.state == "ready" else ""
        self.line.key = self.win.setup.key_now()
        self.late_line = self.line.line(self._line_dev) if self._line_dev else None
        got = self.heard.position(s, pos, self.late_line, now)
        return self.heard.tail if self.ending(s) else pos - st.delay_s() if got is None else got

    def ending(self, s) -> bool:
        """노래방: 재생 앱은 다음 곡으로 넘어갔지만 소리는 아직 화면에 있는 앞 곡의 끝인지."""
        return self.kara.on and self.heard.tail is not None and s is not None and self.track is not None and self.track.id != s.id

    def seek(self, t: float):
        self.watcher.seek(t - self.offset)

    def press(self, what: str):
        self.watcher.press(what)

    def _show_keys(self, s):
        for keys in [self.keys] + ([self.mini.keys] if self.mini is not None else []):
            for k, b in keys.items():
                ok = s is not None and getattr(s, "can_" + k)
                if b.isEnabled() != ok:
                    b.setEnabled(ok)
            keys["toggle"].set_playing(s is not None and s.playing)
        self.keys["repeat"].set_on(s is not None and s.repeat)

    def nudge(self, d: float):
        if self.track is None or self.result is None or not self.result.ok:
            return
        self.offset = max(-ly.MAX_OFFSET, min(ly.MAX_OFFSET, round(self.offset + d, 1)))
        self.finder.store.set_offset(self.track, self.offset)     # 직접 맞춘 곡: 자동 싱크는 손 뗌
        self._show_offset()

    # ---------- 곡 · 가사 ----------
    def poll(self):
        s = self.watcher.state
        if s is None:
            if self.track is not None and self.watcher.running and not self.watcher.error:
                self._set_track(None)
            elif self.track is None:
                self._show_lines_if_message()
            self._pending = ("", 0.0)
        elif self.track is None or s.id != self.track.id:
            if self._pending[0] != s.id:
                self._pending = (s.id, time.monotonic())
            elif time.monotonic() - self._pending[1] >= SETTLE_S:
                t = ly.Track(s.title, s.artist, s.album, s.app, s.duration)
                if not self.ending(s):
                    self._set_track(t)
                elif self._next is None or self._next.id != t.id:      # 앞 곡이 끝까지 들리는 동안 다음 곡의 가사를 미리 찾아 둠
                    self._next, self._early = t, None
                    self._find(t)
        for v in self.stages():
            v.playing = s is not None and s.playing
        ending = self.ending(s)
        self.view.can_seek = s is not None and s.can_seek and not ending
        self._show_keys(s)
        state = (self.heard_pos() if s else 0.0, self.track.duration if ending else s.duration if s else 0.0, self.view.can_seek)
        self.seek_bar.set_state(*state)
        if self.mini_on():
            self.mini.seek_bar.set_state(*state)
        got = self.finder.poll()
        if got is not None and self.track is not None and got[0].id == self.track.id:
            self.set_result(got[1])
        elif got is not None and self._next is not None and got[0].id == self._next.id:
            self._early = got[1]
        tr = self.finder.poll_translation()
        if tr is not None:
            self._translated(*tr)
        self._show_tr()
        look = self.finder.poll_look()
        if look is not None and self.track is not None and look[0].key == self.track.key:
            if look[1] is None:
                if self._look_asked:                          # 직접 시킨 것만 알림
                    toast(self.win, "테마를 고르지 못했어요: " + look[2])
            else:
                self._use_look(look[1])
            self._look_asked = False
        self._sync_poll()
        self.kara.poll(s)
        c = self.watcher.cover
        if c is not None and self.track is not None and c[0] == self.track.id and c is not self._cover_of:
            self._cover_of = c
            self._show_song(QImage.fromData(c[1]))

    def _set_track(self, track: ly.Track | None):
        sought = track is not None and self._next is not None and self._next.id == track.id      # 이미 찾고 있음
        early, self._next, self._early = self._early if sought else None, None, None
        self.track, self.result, self.offset, self._cover_of = track, None, 0.0, None
        if not sought:
            self.finder.cancel()
        self._look_asked = False
        self._use_look({})
        if track is not None and not sought:
            self._find(track)
        self._show_song()
        self._show_lines()
        if early is not None:
            self.set_result(early)

    def _find(self, track: ly.Track, force: bool = False):
        d = llm.prefs()
        self.finder.use_fix = bool(d["fix_query"])
        self.finder.start(track, force=force, translate=bool(d["auto_tr"]))

    # ---------- AI 번역 ----------
    def ai_changed(self):
        """AI 설정을 바꾼 뒤."""
        r = self.result
        if self.live() and r is not None and r.ok and llm.prefs()["auto_tr"] and lyrics_llm.available() and lyrics_llm.needs_translation(r.lines):
            self.finder.translate(self.track, r)
        self._auto_look()
        self._show_tr()
        self.pron_changed()

    def translate(self):
        r = self.result
        if r is None or not r.ok or self.track is None or self.finder.translating(self.track):
            return
        if not lyrics_llm.available():
            self.win.open_ai_settings()
            if not lyrics_llm.available() or self.result is not r or self.finder.translating(self.track):
                return
        self.act_trans.setChecked(True)
        self.finder.translate(self.track, r)
        self._show_tr()

    def _translated(self, track: ly.Track, r: ly.Result | None, err: str):
        cur = self.result
        if self.track is None or track.key != self.track.key or cur is None or not cur.ok:
            return
        if r is None:
            toast(self.win, err)
        elif [x.text for x in r.lines] == [x.text for x in cur.lines]:
            self.result = r
            self._show_lines()

    def _show_tr(self):
        r = self.result
        ok = r is not None and r.ok
        busy = self.finder.translating(self.track)
        why = lyrics_llm.can_translate(r.lines) if ok else "가사가 나오면 번역할 수 있어요"
        done = ok and any(x.tr for x in r.lines)
        text = "번역 중…" if busy else "다시 번역" if done else "번역"
        if self.btn_tr.text() != text:
            self.btn_tr.setText(text)
        self.btn_tr.setEnabled(not busy and not why)
        self.btn_tr.setToolTip(why or ("AI 로 한국어 번역 줄을 붙여요" + ("" if lyrics_llm.available() else " (먼저 AI 를 연결해요)")
                                       + ("\n이 가사에는 이미 번역이나 발음 줄이 있어요" if not done and lyrics_llm.has_subs(r.lines) else "")
                                       + "\n한 번 번역하면 저장돼요"))

    # ---------- 발음 줄 ----------
    def pron_on(self) -> bool:
        return self.act_pron.isChecked() or self.kara.on and self.kara.chk_pron.isChecked()

    def pron_changed(self):
        """노래방 · 발음 설정 · AI 연결이 바뀐 뒤, 새 가사가 나온 뒤: 노래방이면 없는 발음을 AI 가 적게 (곡마다 한 번)."""
        r = self.result
        if self.kara.on and self.kara.chk_pron.isChecked() and r is not None and r.ok and self.track is not None \
                and lyrics_llm.available() and lyrics_llm.needs_pron(r.lines, self.act_pron_en.isChecked()):
            self.finder.pronounce(self.track, r, auto=True)
        self._show_lines()

    def _ask_pron(self):
        """'발음 줄'을 직접 켬: 이 가사에 없으면 만듦 (영어도)."""
        r = self.result
        if r is None or not r.ok or self.track is None or not lyrics_llm.needs_pron(r.lines, True):
            return
        if lyrics_llm.available():
            toast(self.win, "AI 가 발음을 적는 중이에요…")
            self.finder.pronounce(self.track, r)
        else:
            toast(self.win, "이 가사에는 발음 줄이 없어요. 설정에서 AI 를 연결하면 붙일 수 있어요", 4500)

    # ---------- 키네틱 테마 ----------
    def _use_look(self, look: dict):
        for s in self.stages():
            s.set_theme(look.get("theme", ""), look.get("words", ()))

    def _show_theme(self):
        ok, any_, busy = self.result is not None and self.result.ok, self.track is not None and self.result is not None, self.track is not None and self.track.key in self.finder._look_busy
        self.theme_acts[self.stage.want if self.stage.want in NAMES else ""].setChecked(True)
        for a in self.theme_acts.values():
            a.setEnabled(any_)                               # 가사가 없어도 스펙트럼 모양에 씀
        self.theme_acts[""].setText("자동 (표지 색 · 빠르기)" + ("" if self.stage.want in NAMES else f" — {NAMES[self.stage.look.name]}"))
        self.act_look.setEnabled(ok and not busy)
        self.act_look.setText("AI 가 고르는 중…" if busy else "AI 가 가사를 읽고 고르기")

    def set_theme(self, name: str):
        """이 곡의 테마를 직접 고름 ('' = 자동). AI 가 고른 강조할 낱말은 그대로 씀."""
        if self.track is None or self.result is None:
            return
        look = {"theme": name, "words": list(self.stage.hot), "ai": False} if name else {}
        if self.result.ok:                                   # 가사가 없는 곡은 지금만
            self.finder.store.set_look(self.track, look)
        self._use_look(look)
        self.chk_art.setChecked(True)

    def ask_look(self):
        r = self.result
        if r is None or not r.ok or self.track is None:
            return
        if not lyrics_llm.available():
            self.win.open_ai_settings()
            if not lyrics_llm.available() or self.result is not r:
                return
        self._look_asked = True
        self.finder.ask_look(self.track, r)
        self.chk_art.setChecked(True)

    def _auto_look(self):
        """설정에서 켰으면, 키네틱 화면을 볼 때 곡마다 한 번 AI 에 물음."""
        r = self.result
        if r is not None and r.ok and self.track is not None and (self.art_on() and self._shown or self.wants_levels()) \
                and llm.prefs()["auto_look"] and lyrics_llm.available() and not self.finder.store.look(self.track):
            self.finder.ask_look(self.track, r, auto=True)

    def set_result(self, r: ly.Result):
        self.result = r
        self.offset = self._offset_of(r)
        if r.ok:
            self.watcher.clock.last_line = r.lines[-1].t
            self._use_look(self.finder.store.look(self.track))
        self.pron_changed()
        self._auto_look()

    def research(self):
        """저장된 것 · 직접 고른 것을 버리고 알아서 다시 찾음."""
        if self.track is not None:
            self.finder.forget(self.track)
            self.result, self.offset = None, 0.0
            self._find(self.track, force=True)
            self._show_lines()

    def _message(self) -> str:
        if self.track is None:
            if not now_playing.supported():
                return "이 Windows 에서는 재생 중인 곡을 읽을 수 없어요."
            return "음악을 틀면 여기에 가사가 나와요\n(스포티파이 · 유튜브 등. 곡 제목과 가수로 알송 · LRCLIB 에서 찾아요)"
        if self.result is None:
            return "가사를 찾는 중…"
        return "" if self.result.ok else REASONS.get(self.result.reason, REASONS["none"])

    def _show_lines_if_message(self):
        if self.view.message != self._message():
            self._show_lines()

    def _show_lines(self):
        ok = self.result is not None and self.result.ok
        lines = self.result.lines if ok else []
        dur = self.track.duration if self.track else 0.0
        for s in self.stages():
            s.waiting = self.track is not None and self.result is None
        for v in self.views() + self.stages():
            v.set_lines(lines, self.pron_on(), self.act_trans.isChecked(), dur, self._message())
        t = self.track
        sub = [t.artist] if t and t.artist else []
        if ok:
            sub.append(SOURCES.get(self.result.provider, self.result.provider) + (" (직접 고름)" if self.result.chosen else ""))
            if any(x.tr for x in lines):
                sub.append("AI 번역")
        self.sub_lb.set_full(" · ".join(sub))
        self.sub_lb.setToolTip(plain_tip(f"가사: {self.result.artist} - {self.result.title}") if ok else "")
        self._show_offset()
        self.btn_pick.setEnabled(t is not None)
        self._show_tr()

    def _show_offset(self):
        ok = self.result is not None and self.result.ok
        self.offset_lb.setText(f"{self.offset:+.1f}초" if self.offset else "0초")
        tip = "이 곡의 싱크 보정 (곡마다 기억해요)"
        t, by = self.track, self.finder.store.offset_by(self.track) if ok else ""
        if ok and by == "user":
            tip += "\n직접 맞춘 곡이라 자동 싱크는 쉬어요"
        elif ok:
            st = self._sync if self._sync["key"] == t.key else self._sync_state("")
            if by == "vocal" and prefs()["vsync"] is False:
                tip += "\n'보컬 싱크'를 꺼서 보컬로 맞춘 값은 안 써요"
            elif by == "vocal":
                tip += "\n자동 싱크: " + (st["v"] or "보컬로 맞춘 값이에요")
            elif self.vocal_on():
                tip += "\n보컬 싱크: " + (st["v"] or ("보컬을 듣는 중…" if self.win.stems.splitting() else "스템EQ 를 켜면 보컬을 듣고 맞춰요"))
            if by != "vocal":
                tip += "\n다른 가사와 비교: " + (st["a"] or ("비교 중…" if st["asked"] else "이미 비교한 곡이에요" if self.finder.store.sync_checked(t)
                                                          else "가사를 찾으면 비교해요"))
        self.offset_lb.setToolTip(tip)
        self.btn_early.setEnabled(ok)
        self.btn_late.setEnabled(ok)

    def _show_song(self, img: QImage | None = None):
        t, self._img = self.track, img
        self.title_lb.set_full(t.title if t else "재생 중인 곡이 없어요")
        self.title_lb.setToolTip(plain_tip(t.title) if t else "")
        dpr = self.devicePixelRatioF()
        n = round(38 * dpr)
        pm = QPixmap(n, n)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, n, n), 7 * dpr, 7 * dpr)
        p.setClipPath(path)
        if img is not None and not img.isNull():
            s = img.scaled(n, n, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            p.drawImage((n - s.width()) // 2, (n - s.height()) // 2, s)
        else:
            p.fillRect(pm.rect(), QColor(theme.FILL))
        p.end()
        pm.setDevicePixelRatio(dpr)
        self.cover.setPixmap(pm)
        pal = cover_palette(img)
        for v in self.views():
            v.pal = pal
            v.update()
        for s in self.stages():
            s.set_song(t.title if t else "", t.artist if t else "", pal)

    # ---------- 직접 고르기 ----------
    def open_picker(self):
        if self.track is None:
            return
        self.picker = LyricsPicker(self, self.track)
        self.picker.exec()
        self.picker.deleteLater()
        self.picker = None


class LyricsPicker(QDialog):
    """다른 가사 고르기: 후보 목록 + 첫 줄들 미리 보기."""

    def __init__(self, page: LyricsPage, track: ly.Track):
        super().__init__(page.window())
        self.page, self.track, self.finder = page, track, page.finder
        self.setWindowTitle("가사 고르기")
        self.resize(820, 520)
        lay = QVBoxLayout(self)
        lay.setSpacing(theme.SP2)
        self.song_lb = hint(f"{track.artist + ' - ' if track.artist else ''}{track.title}"
                            + (f"  ({fmt_time(track.duration)})" if track.duration else ""))
        self.song_lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)      # 끌어서 복사 (검색 칸에 붙여 넣게)
        self.song_lb.setCursor(Qt.CursorShape.IBeamCursor)
        lay.addWidget(self.song_lb)
        self.ed = QLineEdit()
        self.ed.setPlaceholderText("직접 검색: 가수 - 제목")
        self.ed.setClearButtonEnabled(True)
        self.btn_search = QPushButton("검색")
        row = button_row(self.ed, self.btn_search, stretch=False)
        row.setStretch(0, 1)
        lay.addLayout(row)
        self.list = QListWidget()
        self.preview = QLabel("")
        self.preview.setWordWrap(True)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.preview.setTextFormat(Qt.TextFormat.PlainText)
        mid = button_row(self.list, self.preview, stretch=False, spacing=theme.SP3)
        mid.setStretch(0, 3)
        mid.setStretch(1, 2)
        lay.addLayout(mid, 1)
        self.status_lb = hint("")
        lay.addWidget(self.status_lb)
        self.btn_auto = QPushButton("자동으로 다시 찾기")
        self.btn_auto.setToolTip("저장해 둔 가사를 지우고 앱이 다시 골라요")
        role(self.btn_auto, "ghost")
        self.btn_use = QPushButton("이 가사로")
        role(self.btn_use, "primary")
        self.btn_close = QPushButton("닫기")
        lay.addLayout(button_row(self.btn_auto, None, self.btn_close, self.btn_use))

        self.items: list[tuple] = []
        self.picked: ly.Result | None = None
        self._box: dict | None = None                     # 검색 중
        self._pbox: dict | None = None                    # 미리 보기 받는 중
        self._poll = QTimer(self)
        self._poll.setInterval(60)
        self._poll.timeout.connect(lambda: self.poll())
        self._poll.start()
        self.btn_search.clicked.connect(lambda: self.search())
        self.ed.returnPressed.connect(lambda: self.search())
        self.list.currentRowChanged.connect(lambda i: self.show_preview(i))
        self.list.itemDoubleClicked.connect(lambda _i: self.use())
        self.btn_use.clicked.connect(lambda: self.use())
        self.btn_auto.clicked.connect(lambda: (self.page.research(), self.accept()))
        self.btn_close.clicked.connect(lambda: self.reject())
        for b in (self.btn_auto, self.btn_close, self.btn_search, self.btn_use):
            b.setAutoDefault(False)
        self.search()

    @staticmethod
    def _run(fn, *a) -> dict:
        """fn(*a) 를 스레드에서 (Qt 객체를 붙들지 않음 — main_gc.py). 결과는 상자에."""
        box: dict = {}

        def work():
            try:
                box["value"] = fn(*a)
            except Exception as e:  # noqa: BLE001
                box["error"] = str(e) or type(e).__name__
            box["done"] = True
        threading.Thread(target=work, daemon=True).start()
        return box

    def search(self):
        self.status_lb.setText("찾는 중…")
        self.btn_search.setEnabled(False)
        self._box = self._run(self.finder.candidates, self.track, self.ed.text())

    def poll(self):
        if self._box is not None and self._box.get("done"):
            box, self._box = self._box, None
            self.btn_search.setEnabled(True)
            items, errors = box.get("value") or ([], [box.get("error", "")])
            self._fill(items, errors)
        if self._pbox is not None and self._pbox.get("done"):
            box, self._pbox = self._pbox, None
            r = box.get("value")
            self.picked = r if r is not None and r.ok else None
            if self.picked is None:
                self.preview.setText("가사를 받지 못했어요." if "error" in box else "싱크가 없는 가사예요.")
            else:
                last = r.lines[-1].t
                warn = "\n⚠ 곡보다 긴 가사예요. 다른 버전일 수 있어요." if self.track.duration and last > self.track.duration + 5 else ""
                body = "\n".join(x.text + ("".join(f"\n   {s}" for s in x.subs)) for x in [x for x in r.lines if x.text][:7])
                self.preview.setText(f"{len(r.lines)}줄 · 마지막 줄 {fmt_time(last)}{warn}\n\n{body}\n…")
            self.btn_use.setEnabled(self.picked is not None)

    def _fill(self, items, errors):
        self.items = items
        self.list.clear()
        for it, likely in items:
            extra = " · ".join(x for x in (it.album, fmt_time(it.playtime)) if x)
            w = QListWidgetItem(f"{it.title} — {it.artist}\n{SOURCES.get(it.provider, it.provider)}{' · ' + extra if extra else ''}")
            if not likely:
                w.setForeground(QColor(theme.TEXT3))
            self.list.addItem(w)
        self.btn_use.setEnabled(False)
        self.preview.setText("")
        text = f"{len(items)}개" if items else "결과가 없어요."
        self.status_lb.setText(text + ("  ·  응답이 없는 곳: " + ", ".join(e.split(":")[0] for e in errors) if errors else ""))
        if items:
            self.list.setCurrentRow(0)

    def show_preview(self, i: int):
        self.picked = None
        self.btn_use.setEnabled(False)
        if 0 <= i < len(self.items):
            self.preview.setText("불러오는 중…")
            self._pbox = self._run(self.finder.fetch, self.items[i][0])

    def use(self):
        if self.picked is None:
            return
        self.finder.choose(self.track, self.picked)
        if self.page.track is not None and self.page.track.id == self.track.id:      # 고르는 사이 곡이 바뀌면 저장만
            self.page.set_result(self.picked)
        self.accept()

    def done(self, code):  # noqa: A003
        self._poll.stop()
        super().done(code)
