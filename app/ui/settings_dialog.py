"""⚙ 설정: 엔진 설치·제거, 연결 방식, 화면(밝게·어둡게), 트레이·단축키·시작 프로그램.
장치 연결·해제는 메인 화면의 '장치 · 체인' 목록에서 함."""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QPushButton, QCheckBox, QMessageBox, QComboBox, QWidget, QApplication, QFrame,
                               QScrollArea, QListWidget, QListWidgetItem)

from ..core import chains, engine_ctl, feedback, setup_backup, ui_prefs
from .common import Card, hint, status_label, button_row, muted_label, toast
from . import theme
from .ai_settings import AiCard
from .theme import role

MODE_NAMES = (("sfx-mfx", "기본 (SFX + MFX)"), ("sfx-efx", "SFX + EFX"), ("lfx-gfx", "LFX + GFX (예전 방식)"))


class EnginePanel(QWidget):
    """ctrl: 메인 창 (info · devices · run_setup() · attach_mode() · tray)."""

    def __init__(self, ctrl, parent=None):
        super().__init__(parent)
        self.ctrl = ctrl
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.SP3)

        eng = Card("엔진", help_text="컴퓨터 소리 전체에 EQ 를 거는 작은 프로그램이에요 (Windows 오디오 안에서 돌아요).\n"
                                    "설치하거나 장치를 연결 · 해제할 때만 관리자 승인이 필요해요. 제거하면 장치는 모두 원래대로 돌아가요.\n\n"
                                    "엔진: C:\\Program Files\\DDALKKAK_EQ\n설정: C:\\ProgramData\\DDALKKAK_EQ")
        self.engine_lb = status_label(theme.TEXT, bold=True)
        eng.body.addWidget(self.engine_lb)
        self.btn_install = QPushButton("엔진 설치")
        role(self.btn_install, "primary")
        self.btn_uninstall = QPushButton("엔진 제거…")
        role(self.btn_uninstall, "danger")
        eng.body.addLayout(button_row(self.btn_install, self.btn_uninstall))
        self.mode_cb = QComboBox()
        for key, name in MODE_NAMES:
            self.mode_cb.addItem(name, key)
        eng.body.addLayout(button_row(muted_label("연결 방식"), self.mode_cb))
        eng.body.addWidget(hint("연결했는데 소리가 안 바뀌는 장치가 있으면 방식을 바꾸고, 메인 화면에서 그 장치를 연결 해제했다가 다시 연결해 보세요."))
        lay.addWidget(eng)

        dia = Card("진단")
        self.btn_check = QPushButton("점검하기")
        self.btn_report = role(QPushButton("문제 보고서 저장…"), "ghost")
        dia.body.addWidget(hint("소리가 안 바뀌거나 끊길 때 눌러 보세요. 무엇이 문제인지 찾아서 고치는 방법을 알려 줘요."))
        dia.body.addLayout(button_row(self.btn_check, self.btn_report))
        self.btn_check.clicked.connect(self.diagnose)
        self.btn_report.clicked.connect(self.save_report)
        lay.addWidget(dia)

        bak = Card("설정 백업")
        self.btn_restore = QPushButton("예전 설정으로 되돌리기…")
        bak.body.addWidget(hint("블록 · DSP · 스템 설정이 저절로 저장돼요 (최근 10개 + 하루에 하나씩 2주)."))
        bak.body.addLayout(button_row(self.btn_restore))
        self.btn_restore.clicked.connect(lambda: self._open_dialog(BackupDialog(self.ctrl, self)))
        lay.addWidget(bak)

        look = Card("화면")
        self.theme_cb = QComboBox()
        for key, name in theme.THEME_MODES:
            self.theme_cb.addItem(name, key)
        look.body.addLayout(button_row(muted_label("테마"), self.theme_cb))
        lay.addWidget(look)

        app = Card("프로그램")
        self.chk_tray = QCheckBox("창을 닫으면 트레이로")
        self.chk_boot = QCheckBox("Windows 시작 시 트레이로 실행")
        self.chk_keys = QCheckBox("단축키  Ctrl+Alt+E 켜기/끄기 · V VST/DSP 바이패스 · P 프로필 돌리기 · 모드에 정한 키")
        app.body.addWidget(self.chk_tray)
        app.body.addWidget(self.chk_boot)
        app.body.addWidget(self.chk_keys)
        self.keys_lb = status_label(theme.ORANGE, bold=False)
        app.body.addWidget(self.keys_lb)
        self.btn_guide = QPushButton("시작 안내 다시 보기")
        self.btn_guide.clicked.connect(self._open_guide)
        app.body.addLayout(button_row(self.btn_guide))
        lay.addWidget(app)

        phone = Card("폰 앱")
        self.btn_phone_setup = QPushButton("폰 설정…")
        phone.body.addWidget(hint("폰의 딸깍 EQ 앱이 스포티파이에도 컨볼루션 · 크로스피드를 걸 수 있게 해요. USB 로 한 번만 연결하면 돼요."))
        phone.body.addLayout(button_row(self.btn_phone_setup))
        self.btn_phone_setup.clicked.connect(self.phone_setup)
        self.chk_remote = QCheckBox("폰 리모컨 허용")
        phone.body.addWidget(self.chk_remote)
        phone.body.addWidget(hint("폰 앱의 '리모컨' 탭에서 이 PC 의 재생 · 볼륨 · 모드를 바꿔요. 같은 와이파이에서, 이 PC 의 QR 을 찍은 폰만 돼요 "
                                  "('폰으로 보정값 보내기'의 QR). Windows 방화벽 창이 뜨면 '개인 네트워크'를 허용해 주세요."))
        self.remote_lb = status_label(theme.ORANGE, bold=False)
        self.remote_lb.hide()
        phone.body.addWidget(self.remote_lb)
        self.chk_remote.setEnabled(getattr(ctrl, "phone_remote", None) is not None)
        self.chk_remote.setChecked(bool(getattr(getattr(ctrl, "phone_remote", None), "running", False)))
        self.chk_remote.toggled.connect(self._on_remote)
        lay.addWidget(phone)

        self.ai = AiCard()
        lay.addWidget(self.ai)

        dit = Card("디더", help_text="EQ 를 거친 소리를 16비트 같은 낮은 비트로 내보낼 때, 아주 작은 소리가 거칠게 깨지는 것을 "
                                    "들리지 않는 잡음으로 바꿔 줘요 (TPDF).\n\n"
                                    "Windows 소리 설정에서 그 장치의 형식이 16비트면 16비트, 24비트면 24비트를 고르세요. "
                                    "24·32비트 장치에 16비트를 고르면 오히려 잡음만 늘어요. 24비트는 차이를 듣기 어려워요.\n\n"
                                    "Windows 볼륨이 100 % 가 아니면 디더 뒤에 음량이 바뀌어서 효과가 줄어요 (볼륨을 DAC · 앰프로 "
                                    "조절할 때 제대로 돼요).")
        self.dither_cb = QComboBox()
        for bits, name in ((0, "끔"), (16, "16비트"), (24, "24비트")):
            self.dither_cb.addItem(name, bits)
        self.chk_dither_hp = QCheckBox("잡음을 높은 음으로 밀기 (덜 들림)")
        dit.body.addLayout(button_row(muted_label("비트"), self.dither_cb, self.chk_dither_hp))
        lay.addWidget(dit)
        setup = getattr(ctrl, "setup", None)
        self.dither_cb.setCurrentIndex(max(0, self.dither_cb.findData(getattr(setup, "dither", 0))))
        self.chk_dither_hp.setChecked(bool(getattr(setup, "dither_hp", False)))
        self.chk_dither_hp.setEnabled(bool(self.dither_cb.currentData()))
        self.dither_cb.activated.connect(lambda _i: self._on_dither())
        self.chk_dither_hp.toggled.connect(lambda _on: self._on_dither())

        perf = Card("성능", help_text="오디오 서비스는 10 ms 마다 엔진을 깨우는데, Windows 는 막 깨어난 CPU 를 느리게 돌려요. "
                                     "무거운 VST·긴 컨볼루션을 쓰면 가끔 한 블록이 늦어져서 소리가 '틱' 하고 튈 수 있어요.\n\n"
                                     "켜 두면 엔진 부하가 높을 때만 전원 구성표의 '최소 프로세서 상태'를 40 → 60 → 80 → 100 % 로 "
                                     "올려서 CPU 가 덜 잠들게 해요. 한가해지면 천천히 내리고, 소리가 멈추거나 배터리로 바뀌거나 "
                                     "프로그램을 끄면 원래 값으로 돌려놔요. 블록이 가벼우면 아무것도 안 바꿔요.\n\n"
                                     "대신 올라가 있는 동안 전기를 몇 W 더 써요 (노트북이면 팬이 조금 더 돌 수 있어요).")
        self.chk_floor = QCheckBox("재생 중 CPU 깨워 두기 (끊김 줄이기 · 전기를 조금 더 씀)")
        perf.body.addWidget(self.chk_floor)
        perf.body.addWidget(hint("엔진 부하는 메인 화면 왼쪽에 소리가 나는 동안 보여요. '늦음'이 보이면 켜 보세요."))
        lay.addWidget(perf)
        self.chk_floor.setChecked(bool(ui_prefs.get("cpu_floor", False)))
        self.chk_floor.toggled.connect(self._on_floor)

        dev = Card("개발자에게")
        self.btn_send = QPushButton("로그 보내기…")
        self.btn_send.setEnabled(feedback.ready())
        if not feedback.ready():
            self.btn_send.setToolTip("아직 준비 중이에요.")
        self.btn_coffee = QPushButton("☕ 커피 보내기")
        self.btn_coffee.setToolTip("브라우저에서 Buy Me a Coffee 페이지를 열어요.")
        self.btn_coffee.setVisible(feedback.coffee_ready())
        dev.body.addLayout(button_row(self.btn_send, muted_label("문제가 있을 때 · 내용을 보고 직접 보내요")))
        self.coffee_lb = muted_label("마음에 들었다면 · 브라우저로 열려요")
        self.coffee_lb.setVisible(feedback.coffee_ready())
        dev.body.addLayout(button_row(self.btn_coffee, self.coffee_lb))
        self.btn_send.clicked.connect(self.send_log)
        self.btn_coffee.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(feedback.COFFEE_URL)))
        lay.addWidget(dev)                                   # 맨 아래 (사용자 결정)

        from . import tray as tray_mod
        self.chk_tray.setChecked(bool(ui_prefs.get("tray_close", True)))
        self.chk_keys.setChecked(bool(ui_prefs.get("hotkeys", True)))
        self.chk_boot.setChecked(tray_mod.autostart_enabled())
        self.mode_cb.setCurrentIndex(max(0, self.mode_cb.findData(ctrl.attach_mode())))
        self.theme_cb.setCurrentIndex(max(0, self.theme_cb.findData(theme.mode_pref())))
        self.chk_tray.toggled.connect(lambda on: ui_prefs.put("tray_close", bool(on)))
        self.chk_keys.toggled.connect(self._on_keys)
        self.chk_boot.toggled.connect(self._on_boot)
        self.mode_cb.activated.connect(lambda _i: ui_prefs.put("attach_mode", self.mode_cb.currentData()))
        self.theme_cb.activated.connect(lambda _i: self.set_theme(self.theme_cb.currentData()))
        self.btn_install.clicked.connect(self.install)
        self.btn_uninstall.clicked.connect(self.uninstall)
        self.refresh()

    def refresh(self):
        info, devs = self.ctrl.info, self.ctrl.devices
        if not engine_ctl.available():
            t = "엔진 파일이 없어요 (개발판이면 engine\\build.bat 로 먼저 빌드하세요)."
        elif not info.installed:
            t = "엔진이 아직 설치되지 않았어요. 메인 화면의 '장치 연결…'을 누르면 설치까지 한 번에 해요."
        else:
            att = [d.label for d in devs if d.attached]
            t = "엔진 설치됨 · " + (f"연결한 장치 {len(att)}개" if att else "아직 연결한 장치가 없어요")
        old = info.installed and engine_ctl.available() and engine_ctl.engine_outdated()
        if info.installed and info.protected_dg != 1 and any(d.attached and d.kind != "asio" for d in devs):
            t += "\nWindows 가 엔진을 막는 상태예요 — 아래 '점검하기'에서 '엔진 복구'를 누르세요."
        elif old:
            t += "\n설치된 엔진이 예전 버전이에요 — 메인 창 위의 '⬆ 엔진 업데이트'를 누르세요."
        self.engine_lb.setText(t)
        self.btn_install.setVisible(not info.installed)
        self.btn_install.setEnabled(engine_ctl.available())
        self.btn_restore.setEnabled(info.installed)
        self.btn_uninstall.setVisible(info.installed)

    def set_theme(self, mode: str):
        ui_prefs.put("theme", mode)
        app = QApplication.instance()
        if app is not None:
            theme.apply(app, mode)

    def _open_guide(self):
        self.window().close()                             # 설정 창은 모달이라 닫고 나서
        QTimer.singleShot(0, self.ctrl.show_guide)

    # ---------- 트레이·단축키 ----------
    def _on_keys(self, on: bool):
        ui_prefs.put("hotkeys", bool(on))
        tray = getattr(self.ctrl, "tray", None)
        failed = tray.apply_hotkey_pref() if tray else []
        self.keys_lb.setText(("다른 프로그램이 이미 쓰고 있어서 못 쓰는 단축키: " + ", ".join(failed)) if failed else "")

    def _on_dither(self):
        self.chk_dither_hp.setEnabled(bool(self.dither_cb.currentData()))
        self.ctrl.set_dither(int(self.dither_cb.currentData() or 0), self.chk_dither_hp.isChecked())

    def _on_floor(self, on: bool):
        ui_prefs.put("cpu_floor", bool(on))
        cf = getattr(self.ctrl, "cpu_floor", None)
        if not on and cf is not None:
            cf.restore()

    def _on_boot(self, on: bool):
        from . import tray as tray_mod
        if not tray_mod.set_autostart(bool(on)):
            self.keys_lb.setText("시작 프로그램 등록을 못 했어요.")
        elif on and not self.chk_tray.isChecked():
            self.chk_tray.setChecked(True)

    # ---------- 진단 ----------
    def diagnose(self):
        from .diagnose_dialog import DiagnoseDialog
        self._open_dialog(DiagnoseDialog(self.ctrl, self))

    def save_report(self):
        from .diagnose_dialog import ReportDialog
        self._open_dialog(ReportDialog(self.ctrl, self))

    def send_log(self):
        from .diagnose_dialog import SendDialog
        self._open_dialog(SendDialog(self.ctrl, self))

    def _on_remote(self, on: bool):
        r = self.ctrl.phone_remote
        ok = r.set_on(on)
        if ok != on:
            self.chk_remote.blockSignals(True)
            self.chk_remote.setChecked(ok)
            self.chk_remote.blockSignals(False)
        self.remote_lb.setText(f"⚠ 못 켰어요: {r.error}" if on and not ok else "")
        self.remote_lb.setVisible(on and not ok)

    def phone_setup(self):
        from .phone_setup import PhoneSetupDialog
        self._open_dialog(PhoneSetupDialog(self))

    def _open_dialog(self, d):
        d.exec()
        d.deleteLater()
        self.refresh()
        self.chk_floor.setChecked(bool(ui_prefs.get("cpu_floor", False)))      # 점검 창에서 켰을 수 있음

    # ---------- 설치·제거 (UAC) ----------
    def install(self):
        if self.ctrl.run_setup(engine_ctl.build_commands(install=True), "엔진 설치"):
            toast(self, "엔진을 설치했어요 — 이제 메인 화면의 '장치 연결…'을 누르세요")
        self.refresh()

    def uninstall(self):
        if QMessageBox.question(self, "엔진 제거", "딸깍EQ 엔진을 제거할까요?\n연결했던 장치는 모두 원래 상태로 돌아가요.") \
                != QMessageBox.StandardButton.Yes:
            return
        if self.ctrl.run_setup(engine_ctl.build_commands(uninstall=True), "엔진 제거"):
            toast(self, "엔진을 제거했어요")
        self.refresh()


class SettingsDialog(QDialog):
    def __init__(self, ctrl, parent=None):
        super().__init__(parent)
        self.setWindowTitle("설정")
        lay = QVBoxLayout(self)
        self.panel = EnginePanel(ctrl, self)
        box = QWidget()
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, theme.SP2, 0)
        bl.addWidget(self.panel)
        bl.addStretch(1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(box)
        lay.addWidget(area, 1)
        room = self.screen().availableGeometry().height() if self.screen() is not None else 900
        self.resize(720, max(480, min(box.sizeHint().height() + 90, room - 80)))
        close = QPushButton("닫기")
        close.setAutoDefault(False)
        close.clicked.connect(self.close)
        lay.addLayout(button_row(None, close))


class BackupDialog(QDialog):
    """백업해 둔 설정 목록 → 고른 것으로 되돌리기."""

    def __init__(self, ctrl, parent=None):
        super().__init__(parent)
        self.ctrl = ctrl
        self.setWindowTitle("예전 설정으로 되돌리기")
        self.resize(560, 420)
        lay = QVBoxLayout(self)
        lay.addWidget(hint("고른 때의 블록 · DSP · 스템 설정으로 바꿔요. 지금 설정도 목록에 남아서 다시 돌아올 수 있어요. "
                           "개인화 프로필은 안 바뀌어요."))
        self.list = QListWidget()
        lay.addWidget(self.list, 1)
        self.empty_lb = muted_label("아직 남겨 둔 설정이 없어요. 설정을 바꾸면 생겨요.")
        lay.addWidget(self.empty_lb)
        self.btn_ok = role(QPushButton("이 설정으로 되돌리기"), "primary")
        close = QPushButton("닫기")
        close.setAutoDefault(False)
        close.clicked.connect(self.close)
        lay.addLayout(button_row(None, self.btn_ok, close))
        self.btn_ok.clicked.connect(self.restore)
        self.list.itemDoubleClicked.connect(lambda _i: self.restore())
        self.list.currentRowChanged.connect(lambda r: self.btn_ok.setEnabled(r >= 0))
        for s in setup_backup.snapshots(chains.folder_of(ctrl.info)):
            it = QListWidgetItem(f"{time.strftime('%m월 %d일 %H:%M', time.localtime(s.when))}   ·   블록 {s.blocks}개   ·   {', '.join(s.devices)}")
            it.setData(Qt.ItemDataRole.UserRole, str(s.path))
            self.list.addItem(it)
        self.empty_lb.setVisible(not self.list.count())
        self.list.setCurrentRow(0 if self.list.count() else -1)
        self.btn_ok.setEnabled(self.list.count() > 0)

    def restore(self):
        it = self.list.currentItem()
        if it is not None and self.ctrl.restore_setup(it.data(Qt.ItemDataRole.UserRole)):
            toast(self.ctrl, "되돌렸어요")
            self.accept()


class AiDialog(QDialog):
    """'AI' 칸만 따로 (AI EQ 창 · 가사 탭에서 연결할 때)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("AI 설정")
        self.resize(660, 320)
        lay = QVBoxLayout(self)
        self.ai = AiCard()
        lay.addWidget(self.ai)
        lay.addStretch(1)
        close = QPushButton("닫기")
        close.setAutoDefault(False)
        close.clicked.connect(self.close)
        lay.addLayout(button_row(None, close))
