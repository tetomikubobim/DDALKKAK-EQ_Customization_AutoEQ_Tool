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
    from app.core.paths import APP_NAME, assets_dir
    app.setApplicationName(APP_NAME)
    from PySide6.QtGui import QIcon
    app.setWindowIcon(QIcon(str(assets_dir() / "ui" / "icon.png")))
    from app.ui import theme
    theme.apply(app)
    from app.ui.main_window import MainWindow
    w = MainWindow()
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
