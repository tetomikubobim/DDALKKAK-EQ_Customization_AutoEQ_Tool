"""DDALKKAK EQ - 딸깍EQ 실행 파일."""
import faulthandler
import sys
import time
import traceback
from pathlib import Path


def _log_dir() -> Path:
    from app.core import paths
    return paths.user_dir()


def main():
    log = _log_dir() / "crash.log"
    # 파이썬 밖(Qt 내부 등)에서 죽어도 위치가 남도록
    from app.core import paths
    fh = open(paths.fault_log(), "a", encoding="utf-8")
    faulthandler.enable(fh)

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMessageBox

    try:
        if log.stat().st_size > 1_000_000:      # 너무 커지면 뒤쪽만 남김
            log.write_bytes(log.read_bytes()[-200_000:])
    except OSError:
        pass
    seen: dict[str, float] = {}             # 같은 오류가 타이머마다 나도 창과 기록은 1분에 한 번

    def excepthook(et, ev, tb):
        text = "".join(traceback.format_exception(et, ev, tb))
        if sys.__stderr__ is not None:      # 창만 있는 프로그램(exe)은 콘솔이 없음
            sys.__stderr__.write(text)
        now = time.monotonic()
        if now - seen.get(text, -60.0) < 60.0:
            return
        seen[text] = now
        try:
            with open(log, "a", encoding="utf-8") as f:
                f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + text + "\n")
        except OSError:
            pass
        if excepthook.showing:              # 오류 창이 떠 있는 동안 또 나면 기록만
            return
        excepthook.showing = True
        try:
            QMessageBox.critical(None, "딸깍EQ 오류",
                                 f"{et.__name__}: {ev}\n\n자세한 내용: {log}\n설정 창에서 문제 보고서를 저장하거나 개발자에게 로그를 보낼 수 있어요.")
        except Exception:  # noqa: BLE001
            pass
        finally:
            excepthook.showing = False

    excepthook.showing = False
    sys.excepthook = excepthook

    import threading

    def thread_hook(a):
        """뒤에서 도는 작업(가사 · 스템 · 내려받기 등)의 오류는 창 없이 기록만 (화면 스레드가 아니라 창을 띄우면 안 됨)."""
        if a.exc_type is SystemExit:
            return
        text = f"(thread {a.thread.name if a.thread else '?'}) " + "".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback))
        if sys.__stderr__ is not None:
            sys.__stderr__.write(text)
        try:
            with open(log, "a", encoding="utf-8") as f:
                f.write(time.strftime("[%Y-%m-%d %H:%M:%S] ") + text + "\n")
        except OSError:
            pass
    threading.excepthook = thread_hook

    try:
        from app.core import update
        update.cleanup()                   # 지난 업데이트의 임시 폴더
    except Exception:  # noqa: BLE001
        pass

    if sys.platform == "win32":
        # 파이썬으로 실행해도 작업 표시줄에 python 아이콘 대신 앱 아이콘이 뜨게
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DDALKKAK.EQ")
        except Exception:  # noqa: BLE001
            pass

    app = QApplication(sys.argv)
    from app.ui import main_gc
    main_gc.install(app)                   # 백그라운드 스레드에서 Qt 쪽 객체가 치워져 죽는 것 막기
    # 하나만 실행: 이미 켜져 있으면 그 창을 띄우라고 알리고 끝냄 (트레이로 돌고 있을 때 등)
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    _first, _lock = True, None
    if sys.platform == "win32":            # 거의 동시에 두 번 켜도 하나만: 이름 붙은 뮤텍스는 먼저 만든 쪽만 가짐
        import ctypes
        _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _k32.CreateMutexW.restype = ctypes.c_void_p
        _lock = _k32.CreateMutexW(None, False, "DDALKKAK_EQ_instance_lock")      # 프로그램이 끝나면 Windows 가 풂
        _first = ctypes.get_last_error() != 183                                 # ERROR_ALREADY_EXISTS
    for _ in range(1 if _first else 20):   # 먼저 켜진 쪽이 아직 시작하는 중이면 조금 기다림
        _sock = QLocalSocket()
        _sock.connectToServer("DDALKKAK_EQ_instance")
        if _sock.waitForConnected(300):
            _sock.write(b"show")
            _sock.waitForBytesWritten(500)
            _sock.disconnectFromServer()
            sys.exit(0)
        if not _first:
            time.sleep(0.25)
    if not _first:
        QMessageBox.information(None, "딸깍EQ", "딸깍EQ 가 이미 켜져 있는데 응답이 없어요.\n"
                                              "잠시 뒤 다시 켜 보고, 그래도 안 되면 작업 관리자에서 끝낸 뒤 켜 주세요.")
        sys.exit(1)
    QLocalServer.removeServer("DDALKKAK_EQ_instance")
    _server = QLocalServer()
    _server.listen("DDALKKAK_EQ_instance")
    start_hidden = "--tray" in sys.argv
    from app.core.paths import APP_NAME, APP_NAME_KO, APP_VERSION, assets_dir
    app.setApplicationName(APP_NAME)
    from PySide6.QtGui import QIcon
    app.setWindowIcon(QIcon(str(assets_dir() / "ui" / "icon.png")))
    from app.ui import theme
    theme.apply(app)
    from app.ui import quiet_dialogs
    quiet_dialogs.install()               # 알림창이 시스템 소리를 안 내게 (볼륨을 크게 올려 둔 상태에서 귀 아픔)

    # 시작 화면: 무거운 모듈(numpy·scipy·화면)을 불러오기 전에 띄움
    splash = None
    try:
        if start_hidden:
            raise RuntimeError("tray start")
        from app.ui.splash import Splash
        splash = Splash(str(assets_dir() / "ui" / "splash.png"), APP_NAME_KO, f"{APP_NAME} · v{APP_VERSION}")
        splash.show()
        splash.step(0.12, "소리 엔진 깨우는 중…")
    except Exception:  # noqa: BLE001 - 시작 화면이 안 떠도 프로그램은 켜져야 함
        splash = None

    def step(progress, message):
        if splash is not None:
            splash.step(progress, message)

    import numpy  # noqa: F401           # scipy 는 개인화 보정 창을 열 때 (시작 뒤 쉬는 동안 미리 읽음)
    step(0.45, "화면 준비하는 중…")
    from app.ui.processor_window import ProcessorWindow
    step(0.75, "체인 불러오는 중…")
    w = ProcessorWindow()
    step(1.0, "준비 완료!")

    def _other_instance():
        c = _server.nextPendingConnection()
        if c is not None:
            c.waitForReadyRead(300)
            c.close()
        w.tray.show_window()
    _server.newConnection.connect(_other_instance)
    w.tray.start()
    if w.tray.available:
        # 창을 숨겨도 트레이로 계속. 실제 종료는 ProcessorWindow.closeEvent 가 받아들일 때 (트레이 '종료' 또는 트레이로 닫기 끔)
        app.setQuitOnLastWindowClosed(False)
        app.aboutToQuit.connect(w.tray.shutdown)
    if not (start_hidden and w.tray.available):
        w.show()
        QTimer.singleShot(600, w.maybe_guide)      # 처음 켰을 때만 안내
    if "--engine-updated" in sys.argv:             # 앱을 업데이트하면서 설치 파일이 엔진도 바꿨음
        QTimer.singleShot(1500, w.engine_updated)
    if splash is not None:
        splash.finish(w)
    code = app.exec()
    main_gc.shutdown(app)               # 창부터 차례로 치움 (안 하면 끝나는 순간 가끔 죽음)
    sys.exit(code)


if __name__ == "__main__":
    main()
