"""
앱 창 뒤에 깔리는 움직이는 배경.

앱 창(ProcessorWindow)을 반투명으로 하고, 바로 뒤에 같은 크기의 배경 창(Backdrop)을 붙여 둠 → 합치는 건 Windows(DWM)가 해서
배경이 움직여도 앱 화면은 다시 안 그림. 배경 창에는 '원본 창'의 DWM 축소판을 꽉 차게 그림:
  영상     원본 = 이 앱이 만든 영상 창 (투명도 0)
  씬 · 웹  원본 = 월페이퍼 엔진이 그리는 창 (app/core/we_window.py 가 투명도 0 으로 숨김)
원본은 앱 창과 같은 자리 맨 아래에 둠 (마우스 위치에 반응하는 월페이퍼가 맞게 움직이게).
흐리게 = 원본을 작게 그리고, 그 축소판 여러 장을 조금씩 어긋나게 겹침 (전부 DWM 이 하므로 CPU 는 안 씀).
"""
from __future__ import annotations

import ctypes as C
import math
import sys
import threading
import time

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from ..core import we_window as we
from ..core.wallpapers import Wallpaper, saved_props

TOP_OVERLAP = 12              # 제목 줄 밑으로 넣는 높이 (배경 창의 위쪽 둥근 모서리가 안 보이게)
CLOSE_AFTER_MS = 20000        # 앱 창을 숨긴 지 이만큼 지나면 원본을 닫음 (메모리 · 그래픽카드)
BLUR = ((1.0, 0, 1), (0.5, 5, 8), (0.25, 13, 14), (0.125, 30, 22))     # (원본 배율, 번지는 반지름 px, 겹치는 장수)
QUALITY = (0.5, 0.75, 1.0, 1.5)      # 화질: 원본을 그리는 크기 (창 크기의 몇 배)
MIN_SRC = 48


def supported() -> bool:
    return sys.platform == "win32" and QGuiApplication.platformName() == "windows"


# ---------------- Windows ----------------
if sys.platform == "win32":
    import ctypes.wintypes as W
    _u, _d, _g = C.WinDLL("user32"), C.WinDLL("dwmapi"), C.WinDLL("gdi32")

    class _Thumb(C.Structure):
        _fields_ = [("flags", W.DWORD), ("dst", W.RECT), ("src", W.RECT), ("opacity", C.c_ubyte), ("visible", W.BOOL),
                    ("client", W.BOOL)]

    class _Blur(C.Structure):
        _fields_ = [("flags", W.DWORD), ("enable", W.BOOL), ("region", W.HRGN), ("max", W.BOOL)]
    _d.DwmRegisterThumbnail.argtypes = [W.HWND, W.HWND, C.POINTER(C.c_void_p)]
    _d.DwmUnregisterThumbnail.argtypes = [C.c_void_p]
    _d.DwmUpdateThumbnailProperties.argtypes = [C.c_void_p, C.POINTER(_Thumb)]
    _d.DwmQueryThumbnailSourceSize.argtypes = [C.c_void_p, C.POINTER(W.SIZE)]
    _d.DwmEnableBlurBehindWindow.argtypes = [W.HWND, C.POINTER(_Blur)]
    _d.DwmSetWindowAttribute.argtypes = [W.HWND, W.DWORD, C.c_void_p, W.DWORD]
    _g.CreateRectRgn.restype = W.HRGN
    _g.DeleteObject.argtypes = [W.HGDIOBJ]
    _u.GetWindow.argtypes, _u.GetWindow.restype = [W.HWND, W.UINT], W.HWND
    _u.GetForegroundWindow.restype = W.HWND
    _u.GetClientRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
    _u.ClientToScreen.argtypes = [W.HWND, C.POINTER(W.POINT)]
    _u.SetWindowPos.argtypes = [W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT]


def client_rect(hwnd: int) -> tuple[int, int, int, int]:
    """창 안쪽 (화면 픽셀): x, y, 너비, 높이."""
    r, p = W.RECT(), W.POINT(0, 0)
    _u.GetClientRect(hwnd, C.byref(r))
    _u.ClientToScreen(hwnd, C.byref(p))
    return p.x, p.y, r.right, r.bottom


def is_foreground(hwnd: int) -> bool:
    """정말 맨 앞 창인지. (Qt 의 isActiveWindow 는 다른 프로그램이 앞에 있어도 True 일 때가 있음 → 안 보이는 창이 남의 클릭을 가로챔)"""
    return int(_u.GetForegroundWindow() or 0) == hwnd


def set_see_through(hwnd: int, on: bool):
    """제목 줄이 있는 창도 안쪽의 투명한 곳으로 뒤가 보이게. 빈 영역을 주면 흐림 없이 투명도만 켜짐."""
    rgn = _g.CreateRectRgn(0, 0, -1, -1)
    _d.DwmEnableBlurBehindWindow(hwnd, C.byref(_Blur(3, on, rgn, False)))
    _g.DeleteObject(rgn)


def blur_level(v) -> int:
    return max(0, min(len(BLUR) - 1, int(v)))


def blur_taps(level: int) -> list[tuple[int, int, int]]:
    """겹칠 축소판들: (가로 어긋남, 세로 어긋남, 불투명도). 원 안에 고르게 흩고, 겹친 결과가 똑같은 비율의 평균이 되게."""
    _s, radius, n = BLUR[blur_level(level)]
    out = []
    for i in range(n):
        r = radius * math.sqrt(i / max(1, n - 1))
        a = i * 2.399963                                   # 황금각: 적은 장수로도 고르게
        out.append((round(r * math.cos(a)), round(r * math.sin(a)), round(255 / (i + 1))))
    return out


def source_size(w: int, h: int, blur: int, quality: float = 1.0) -> tuple[int, int]:
    """원본 창 크기: 화질대로, 흐리게면 그보다 작게 (비율은 그대로)."""
    s = min(quality, BLUR[blur_level(blur)][0]) if blur_level(blur) else quality
    s = max(s, min(1.0, MIN_SRC / max(1, min(w, h))))
    return max(1, round(w * s)), max(1, round(h * s))


# ---------------- 영상 원본 ----------------
class VideoSource(QWidget):
    """영상을 되풀이해 트는 안 보이는 창. 소리는 기본으로 끔."""
    failed = Signal(str)

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.WindowTransparentForInput)
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.view = QVideoWidget()
        self.view.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatioByExpanding)
        lay.addWidget(self.view)
        self.audio = None
        self._audio_cls = QAudioOutput
        self.player = QMediaPlayer(self)
        self.player.setVideoOutput(self.view)
        self.player.setLoops(QMediaPlayer.Loops.Infinite)
        self.player.errorOccurred.connect(lambda _e, msg: self.failed.emit(msg))

    def show_hidden(self):
        """보이지만 투명도 0 으로. (Qt 의 setWindowOpacity(0) 은 창을 아예 안 띄워서 축소판에 아무것도 안 나옴)"""
        if not self.isVisible():
            self.setGeometry(-6000, 0, 640, 360)
            self.show()
            we.conceal(int(self.winId()))

    def set_sound(self, on: bool):
        """끄면 소리 장치를 아예 안 엶 (음악 프로그램과 섞이거나 EQ 를 거치지 않게)."""
        if on and self.audio is None:
            self.audio = self._audio_cls(self)
            self.player.setAudioOutput(self.audio)
        elif not on and self.audio is not None:
            self.player.setAudioOutput(None)
            self.audio.deleteLater()
            self.audio = None

    def play(self, path: str):
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()

    def stop(self):
        self.player.stop()
        self.player.setSource(QUrl())


# ---------------- 배경 창 ----------------
class _Window(QWidget):
    """앱 창 바로 뒤의 창. 원본이 준비되기 전엔 미리보기 그림."""

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.pix: QPixmap | None = None

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(12, 12, 16))
        if self.pix is not None and not self.pix.isNull():
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            s = self.pix.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding)
            p.drawPixmap((self.width() - s.width()) // 2, (self.height() - s.height()) // 2, s.width(), s.height(), self.pix)


class Backdrop(QObject):
    """main(앱 창)에 배경을 붙임. set_wallpaper(None) = 끔. 상태 글은 status 로 알림."""
    status = Signal(str)
    engine_changed = Signal()                             # 월페이퍼 엔진이 꺼져서 기본 테마로 · 켜져서 다시 월페이퍼로

    def __init__(self, main: QWidget):
        super().__init__(main)
        self.main = main
        self.wall: Wallpaper | None = None
        self.engine_dir = None
        self.blur = 0
        self.sound = False
        self.quality = 1.0
        self.interactive = False                          # '접기': 마우스를 월페이퍼가 받음
        self.empty_at = None                              # (x, y 화면 픽셀) → 앱 단추가 없는 곳인지
        self._hit = False
        self._top = False                                 # 엔진 창을 앱 창 위에 올려 둔 상태인지
        self._moved = None
        self.here = True                                  # 지금 탭에 배경을 깔지 ('월페이퍼 탭에만'이면 다른 탭에서 False)
        self.win: _Window | None = None
        self.video: VideoSource | None = None
        self.we_hwnd = 0
        self._thumbs: list = []
        self._thumb_src = 0
        self._job: dict | None = None
        self._again = False
        self._we_id = ""                                  # 엔진 창에 지금 그려진 월페이퍼
        self._opened_at = 0.0
        self._waiting = False                             # 엔진이 꺼져 있어서 기다리는 중 (그동안 배경을 치워 기본 테마로 보임)
        self._gone = False                                # 방금 엔진 창이 없어짐 (엔진이 꺼지는 중일 수 있어 한 번 더 보고 엶)
        self._failed = ""                                 # 열지 못한 월페이퍼 (다시 고를 때까지 안 엶)
        self._glass = 0                                   # 투명하게 만든 앱 창 번호 (창이 다시 만들어지면 또 해야 함)
        self._poll = QTimer(self)                         # 엔진 창을 여는 스레드가 끝났는지
        self._poll.setInterval(50)
        self._poll.timeout.connect(lambda: self._on_poll())
        self._settle = QTimer(self)                       # 옮기거나 크기를 바꾸는 동안은 원본을 안 건드리고, 멈추면 맞춤
        self._settle.setSingleShot(True)
        self._settle.setInterval(180)
        self._settle.timeout.connect(lambda: self.place_source())
        self._late = QTimer(self)                         # 원본 창 크기가 실제로 바뀐 뒤 한 번 더 맞춤
        self._late.setSingleShot(True)
        self._late.setInterval(250)
        self._late.timeout.connect(lambda: self._fit_late())
        self._mouse = QTimer(self)                        # 원본 창이 마우스를 앱 창에서의 자리 그대로 느끼게
        self._mouse.setInterval(33)
        self._mouse.timeout.connect(lambda: self._follow_mouse())
        self._sleep = QTimer(self)
        self._sleep.setSingleShot(True)
        self._sleep.setInterval(CLOSE_AFTER_MS)
        self._sleep.timeout.connect(lambda: self._drop_source())
        self._watch = QTimer(self)                        # 엔진이 꺼지거나 창이 닫혔는지
        self._watch.setInterval(1000)
        self._watch.timeout.connect(lambda: self._check_engine())
        main.installEventFilter(self)
        QGuiApplication.instance().aboutToQuit.connect(self.shutdown)     # 어떻게 끝나든 엔진 창을 안 남기게

    # ---------- 바깥에서 ----------
    @property
    def active(self) -> bool:
        return self.wall is not None

    @property
    def shown(self) -> bool:
        """지금 탭에 배경이 깔려 있는지 (월페이퍼 엔진이 꺼져 있으면 멈춘 그림 대신 기본 테마)."""
        return self.active and self.here and not self._waiting

    def _set_waiting(self, on: bool):
        if on == self._waiting:
            return
        self._waiting = on
        if on:
            self._clear_window()
        self.engine_changed.emit()

    def _clear_window(self):
        """배경 창을 치우고 앱 창을 원래대로 불투명하게."""
        if self.win is not None:
            self.win.hide()
        if self._glass:
            set_see_through(self._glass, False)
            self._glass = 0

    def set_wallpaper(self, wall: Wallpaper | None, preview: QPixmap | None = None):
        old, self.wall = self.wall, wall
        self._failed, self._waiting, self._gone = "", False, False
        if wall is None:
            self.set_interactive(False)
            self._drop_source()
            self._clear_window()
            self._watch.stop()
            self.status.emit("")
            return
        if not supported():
            return
        if self.win is None:
            self.win = _Window()
        self.win.pix = preview
        self.win.update()
        if old is not None and old.needs_engine != wall.needs_engine:
            self._drop_source()
        self._wake()

    @staticmethod
    def clean_leftover():
        """앱이 갑자기 꺼져서 못 닫은 엔진 창이 남아 있으면 닫음."""
        if supported():
            we.close()

    def set_here(self, on: bool):
        """이 탭에 깔지 말지. False 면 창을 숨긴 것처럼 쉼."""
        if bool(on) != self.here:
            self.here = bool(on)
            self._wake()

    def set_blur(self, level: int):
        self.blur = int(level)
        src, self._thumb_src = self._thumb_src, 0         # 겹치는 장수가 달라져서 다시
        self.place_source()
        self._set_thumb(src)

    def set_sound(self, on: bool):
        self.sound = bool(on)
        if self.video is not None:
            self.video.set_sound(self.sound)

    def set_quality(self, scale: float):
        self.quality = float(scale)
        self.place_source()

    def set_interactive(self, on: bool, empty_at=None):
        """'접기': 빈 곳에서는 (안 보이는) 엔진 창이 마우스를 받게. 영상은 만질 게 없어서 그대로."""
        if bool(on) == self.interactive:
            return
        self.interactive, self.empty_at = bool(on), empty_at
        self.place_source()

    def _src_size(self, w: int, h: int) -> tuple[int, int]:
        return source_size(w, h, self.blur, self.quality)

    def _on_top(self) -> bool:
        """엔진 창을 앱 창 위에 둘지 (마우스를 받으려면 위에 있어야 함). 앱이 앞에 있을 때만."""
        return self.interactive and is_foreground(int(self.main.winId()))

    def _follow_mouse(self):
        """월페이퍼 엔진은 '마우스가 자기 창 어디에 있나'로 반응함. 원본 창은 화질 · 흐리게에 따라 앱 창과 크기가 달라서,
        마우스가 앱 창에서와 같은 비율 자리에 오게 (안 보이는) 원본 창을 옮김. 앱 단추 위에서는 클릭이 앱으로 가게."""
        if not (self.we_hwnd and self._visible() and self.wall is not None and self.wall.needs_engine):
            self._mouse.stop()
            return
        x, y, w, h = client_rect(int(self.main.winId()))
        cx, cy = we.cursor()
        inside = x <= cx < x + w and y <= cy < y + h
        sw, sh = self._src_size(w, h)
        to = (round(cx - (cx - x) * sw / w), round(cy - (cy - y) * sh / h)) if inside and (sw, sh) != (w, h) else (x, y)
        if to != self._moved:
            self._moved = to
            we.move(self.we_hwnd, *to)
        top = self._on_top()
        if top != self._top:                               # 앱이 앞으로 왔거나 뒤로 감 (알림이 안 오는 경우도 있어서 여기서도 봄)
            self.place_source()
        hit = bool(inside and top and QApplication.activePopupWidget() is None
                   and self.empty_at is not None and self.empty_at(cx, cy))
        if hit != self._hit:
            self._hit = hit
            we.set_hit(self.we_hwnd, hit)

    def shutdown(self):
        self.wall = None
        for t in (self._poll, self._settle, self._late, self._sleep, self._watch, self._mouse):
            t.stop()
        self._drop_source()
        if self.win is not None:
            self.win.close()
            self.win.deleteLater()
            self.win = None
        if self._job is not None:                         # 여는 중에 끝남: 창이 뜨는 대로 닫히게 잠깐 기다림
            self._job["th"].join(3)
            we.close()
            self._job = None

    # ---------- 앱 창 따라다니기 ----------
    def eventFilter(self, o, e):  # noqa: N802
        if o is self.main and self.wall is not None and supported():
            t = e.type()
            if t in (QEvent.Type.Move, QEvent.Type.Resize):
                self.sync()
                self._settle.start()
            elif t in (QEvent.Type.Show, QEvent.Type.WindowStateChange, QEvent.Type.WinIdChange):
                QTimer.singleShot(0, self, lambda: self._wake())
            elif t == QEvent.Type.Hide:
                self._rest()
            elif t in (QEvent.Type.WindowActivate, QEvent.Type.ZOrderChange):
                self.sync()
                if self.interactive:
                    self._settle.start()                  # 앱 창이 앞으로 왔으니 엔진 창을 다시 그 위로
            elif t == QEvent.Type.WindowDeactivate and self.interactive:
                self.place_source()
        return False

    def _visible(self) -> bool:
        return self.here and self.main.isVisible() and not self.main.isMinimized()

    def _wake(self):
        """앱 창이 보임: 배경을 맞추고 원본을 (다시) 엶."""
        if self.wall is None or not supported():
            return
        if not self._visible():
            self._rest()
            return
        self._sleep.stop()
        self._watch.start()
        self.sync()
        self.load_source()

    def _rest(self):
        """앱 창이 안 보임: 배경을 숨기고 쉼."""
        if self.win is not None:
            self.win.hide()
        if self.video is not None:
            self.video.player.pause()
        self._watch.stop()
        self._mouse.stop()
        if self.we_hwnd and self._hit:
            self._hit = False
            we.set_hit(self.we_hwnd, False)
        self._sleep.start()

    def sync(self):
        """배경 창을 앱 창 바로 뒤 같은 자리에."""
        if self.win is None or self.wall is None or self._waiting or not self._visible():
            return
        hm = int(self.main.winId())
        if self._glass != hm:
            set_see_through(hm, True)
            self._glass = hm
        x, y, w, h = client_rect(hm)
        if w <= 0 or h <= 0:
            return
        hb = int(self.win.winId())
        if not self.win.isVisible():
            self.win.show()
        top = TOP_OVERLAP if not self.main.isFullScreen() else 0
        corner = C.c_int(1 if self.main.isMaximized() or self.main.isFullScreen() else 2)      # 1 = 각지게, 2 = 둥글게
        _d.DwmSetWindowAttribute(hb, 33, C.byref(corner), 4)
        _u.SetWindowPos(hb, hm, x, y - top, w, h + top, 0x10)
        self._update_thumb(w, h, top)

    # ---------- 원본 ----------
    def load_source(self):
        wall = self.wall
        if wall is None:
            return
        if not wall.needs_engine:
            if self.video is None:
                self.video = VideoSource()
                self.video.failed.connect(lambda msg: self.status.emit(f"영상을 틀지 못했어요: {msg}"))
                self.video.set_sound(self.sound)
                self.video.path = None
            if self.video.path != wall.file:
                self.video.path = wall.file
                self.video.play(wall.file)
                self.status.emit("")
            else:
                self.video.player.play()
            self.video.show_hidden()
            self.place_source()
            self._set_thumb(int(self.video.winId()))
            return
        if self.we_hwnd and we.alive(self.we_hwnd) and self._we_id == wall.id:
            self.place_source()
            self._set_thumb(self.we_hwnd)
            return
        if self._job is not None:                         # 여는 중: 끝나면 마지막에 고른 것으로 다시
            self._again = True
            return
        exe = we.running_exe(self.engine_dir)
        if exe is None:
            self._set_waiting(True)                       # 켜지면 알아서 이어짐
            self.status.emit("월페이퍼 엔진이 꺼져 있어서 기본 테마로 보여요 — 켜면 다시 깔려요." if self.engine_dir else
                             "월페이퍼 엔진 폴더를 찾지 못했어요.")
            return
        self._set_waiting(False)
        self.sync()
        self.status.emit("월페이퍼를 여는 중…")
        x, y, w, h = client_rect(int(self.main.winId()))
        sw, sh = self._src_size(w, h)
        engine = self.engine_dir
        job = self._job = {"id": wall.id}
        project = wall.file

        def work():                                       # Qt 객체를 붙들지 않음 (main_gc.py)
            try:
                job["hwnd"] = we.open_window(exe, project, (x, y, sw, sh), saved_props(engine, project))
            except Exception as e:  # noqa: BLE001
                job["err"] = str(e)
        job["th"] = threading.Thread(target=work, daemon=True)
        job["th"].start()
        self._poll.start()

    def _on_poll(self):
        job = self._job
        if job is None or job["th"].is_alive():
            return
        self._poll.stop()
        self._job = None
        again, self._again = self._again, False
        hwnd = job.get("hwnd", 0)
        if self.wall is None or not self.wall.needs_engine:
            we.close(hwnd)
            return
        if not hwnd and we.running_exe(self.engine_dir) is None:      # 여는 사이에 엔진이 꺼짐
            self.load_source()
            return
        if not hwnd:
            self._failed = job["id"]
            self.status.emit("월페이퍼 엔진이 응답하지 않았어요. 엔진을 다시 켠 뒤 다시 골라 주세요.")
            return
        self.we_hwnd, self._we_id, self._opened_at = hwnd, job["id"], time.monotonic()
        if again and self.wall.id != job["id"]:
            self.load_source()
            return
        self.status.emit("")
        self.place_source()
        self._set_thumb(hwnd)

    def place_source(self):
        """원본 창을 앱 창과 같은 자리 · 맨 아래로 (흐리게면 작게)."""
        if self.wall is None or not supported() or not self._visible():
            return
        x, y, w, h = client_rect(int(self.main.winId()))
        if w <= 0 or h <= 0:
            return
        sw, sh = self._src_size(w, h)
        if not self.wall.needs_engine:
            if self.video is not None:
                _u.SetWindowPos(int(self.video.winId()), we.HWND_BOTTOM, x, y, sw, sh, 0x10)
        elif self.we_hwnd and we.alive(self.we_hwnd):
            if self._hit:                                  # 자리를 옮기는 동안은 안 받음 (_follow_mouse 가 다시 켬)
                self._hit = False
                we.set_hit(self.we_hwnd, False)
            self._moved = None
            self._top = self._on_top()
            we.place(self.we_hwnd, x, y, sw, sh, we.HWND_TOP if self._top else we.HWND_BOTTOM)
            self._mouse.start()
        self.sync()
        self._late.start()

    def _fit_late(self):
        if self._on_top() and not self._hit and self.we_hwnd and we.alive(self.we_hwnd):      # 늦게 처리된 '맨 아래로'가 덮어썼을 수 있음
            x, y, w, h = client_rect(int(self.main.winId()))
            self._moved = None
            we.place(self.we_hwnd, x, y, *self._src_size(w, h), we.HWND_TOP)
        self.sync()

    def _check_engine(self):
        if self.wall is None or not self._visible():
            return
        if self.win is not None and not self.interactive and _u.GetWindow(int(self.main.winId()), 2) != int(self.win.winId()):
            self.sync()                                   # 다른 창이 사이에 끼었으면 다시 바로 뒤로
        if not self.wall.needs_engine or self._job is not None or (self.we_hwnd and we.alive(self.we_hwnd)):
            return
        off = we.running_exe(self.engine_dir) is None
        if self.we_hwnd and not off and not self._gone:   # 창이 먼저 닫히고 엔진은 조금 늦게 꺼짐 → 바로 열면 꺼지던 엔진을 다시 켜게 됨
            self._gone = True
            return
        self._gone = False
        if self.we_hwnd and not off and time.monotonic() - self._opened_at < 10:      # 열자마자 닫힘: 되풀이해 열지 않음
            self._failed = self.wall.id
            self.status.emit("월페이퍼가 열리자마자 닫혔어요. 다시 고르면 또 열어 봐요.")
        self.we_hwnd = 0
        self._set_thumb(0)
        if self._failed != self.wall.id and not (self._waiting and off):
            self.load_source()

    def _drop_source(self):
        self._set_thumb(0)
        if self.video is not None:
            self.video.stop()
            self.video.hide()
            self.video.deleteLater()
            self.video = None
        if self.we_hwnd:
            we.close(self.we_hwnd)
            self.we_hwnd, self._hit, self._moved = 0, False, None

    # ---------- DWM 축소판 ----------
    def _set_thumb(self, src: int):
        """원본을 바꿈 (0 = 없음 → 미리보기 그림이 보임)."""
        if self._thumbs and src == self._thumb_src:
            return
        old = self._thumbs
        self._thumbs, self._thumb_src = [], 0
        if src and self.win is not None:
            for _ in range(BLUR[blur_level(self.blur)][2]):
                t = C.c_void_p()
                if _d.DwmRegisterThumbnail(int(self.win.winId()), src, C.byref(t)) == 0:
                    self._thumbs.append(t)
            if self._thumbs:
                self._thumb_src = src
        for t in old:
            _d.DwmUnregisterThumbnail(t)
        self.sync()

    def _update_thumb(self, w: int, h: int, top: int):
        """축소판을 배경 창에 꽉 차게. 어긋남은 원본에서 잘라 오는 자리로 (붙일 자리를 창 밖으로 주면 그쪽이 비어 버림)."""
        if not self._thumbs:
            return
        s = W.SIZE()
        _d.DwmQueryThumbnailSourceSize(self._thumbs[0], C.byref(s))
        radius, scale = BLUR[blur_level(self.blur)][1], s.cx / max(1, w)
        pad = math.ceil(radius * scale)
        dst = W.RECT(0, top, w, top + h)
        for t, (dx, dy, alpha) in zip(self._thumbs, blur_taps(self.blur)):
            x, y = pad + round(dx * scale), pad + round(dy * scale)
            src = W.RECT(x, y, x + max(1, s.cx - 2 * pad), y + max(1, s.cy - 2 * pad))
            _d.DwmUpdateThumbnailProperties(t, C.byref(_Thumb(1 | 2 | 4 | 8, dst, src, alpha, True, False)))
