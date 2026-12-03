"""DDALKKAK EQ - 딸깍EQ 실행 파일."""
import faulthandler
import os
import sys
import traceback
from pathlib import Path


def _log_dir() -> Path:
    from app.core import paths
    return paths.user_dir()


def main():
    # 업데이트 적용 모드: 새 버전 exe 가 임시 폴더에서 `--apply-update <프로그램 폴더> <PID>` 로 실행됨 (창 없음)
    if len(sys.argv) >= 4 and sys.argv[1] == "--apply-update":
        from app.core import update
        sys.exit(update.run_apply_mode(sys.argv[2:4]))
    log = _log_dir() / "crash.log"
    # 파이썬 밖(Qt 내부 등)에서 죽어도 위치가 남도록
    fh = open(_log_dir() / "fault.log", "w", encoding="utf-8")
    faulthandler.enable(fh)

    from PySide6.QtWidgets import QApplication, QMessageBox

    def excepthook(et, ev, tb):
        text = "".join(traceback.format_exception(et, ev, tb))
        sys.__stderr__.write(text)
        with open(log, "a", encoding="utf-8") as f:
            f.write(text + "\n")
        try:
            QMessageBox.critical(None, "딸깍EQ 오류",
                                 f"{et.__name__}: {ev}\n\n자세한 내용: {log}\n이 파일 내용을 보내 주면 원인을 찾을 수 있어요.")
        except Exception:  # noqa: BLE001
            pass

    sys.excepthook = excepthook

    try:
        from app.core import update
        update.cleanup()                   # 지난 업데이트의 임시 폴더·*.old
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
        from app.ui.splash import Splash
        splash = Splash(str(assets_dir() / "ui" / "splash.png"), APP_NAME_KO, f"{APP_NAME} · v{APP_VERSION}")
        splash.show()
        splash.step(0.12, "소리 엔진 깨우는 중…")
    except Exception:  # noqa: BLE001 - 시작 화면이 안 떠도 프로그램은 켜져야 함
        splash = None

    def step(progress, message):
        if splash is not None:
            splash.step(progress, message)

    import numpy  # noqa: F401
    import scipy.signal  # noqa: F401
    step(0.45, "화면 준비하는 중…")
    from app.ui.main_window import MainWindow
    step(0.75, "타겟·프로필 불러오는 중…")
    w = MainWindow()
    step(1.0, "준비 완료!")
    w.show()
    if splash is not None:
        splash.finish(w)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
