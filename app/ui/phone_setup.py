"""폰 앱 설정 창 (⚙ 설정 → 폰 앱): USB 로 한 번 연결해 폰 앱에 권한을 줌. 보정값 보내기(phone_dialog)와는 따로."""
from __future__ import annotations

import threading

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QInputDialog, QLabel, QMessageBox, QPushButton, QVBoxLayout

from .common import plain, heading, hint
from . import theme


class PhoneSetupDialog(QDialog):
    running: dict | None = None                  # 창을 닫아도 뒤에서 끝까지 도는 설정 (다시 열면 이어서 보여 줌)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("폰 앱 설정")
        lay = QVBoxLayout(self)
        lay.setSpacing(theme.SP3)
        lay.addWidget(heading("스포티파이까지 컨볼루션 걸기"))
        lay.addWidget(hint(
            "폰의 딸깍 EQ 앱이 스포티파이처럼 캡처를 막는 앱에도 컨볼루션 · 크로스피드를 걸고, 켤 때마다 캡처 동의를 묻지 않게 해요. "
            "한 번만 하면 돼요 (안드로이드 13 이상, 폰 앱 1.4.0 이상)."))
        lay.addWidget(plain(QLabel(
            "1. 폰 설정 → 휴대전화 정보 → 소프트웨어 정보 → '빌드번호'를 7번 눌러 개발자 옵션 켜기\n"
            "2. 폰 설정 → 개발자 옵션 → 'USB 디버깅' 켜기\n"
            "3. 폰을 집 와이파이에 연결하고, 이 PC 에 USB 로 연결 (음악은 멈추고 화면은 켜 두세요)\n"
            "4. 아래 '폰 설정' 누르기 → 폰에 뜨는 허용 창마다 '항상 허용'을 체크하고 허용\n"
            "    (처음이면 세 번: PC · 폰 앱 · 와이파이)")))
        ph = QHBoxLayout()
        self.btn_setup = theme.role(QPushButton("폰 설정"), "primary")
        self.btn_grant = theme.role(QPushButton("재생 앱 찾기 권한만"), "ghost")
        self.btn_grant.setToolTip("유튜브처럼 재생을 알려 주지 않는 앱에도 일반 EQ 가 걸리게만 해요. 끝나면 USB 디버깅을 꺼도 돼요.")
        ph.addWidget(self.btn_setup)
        ph.addWidget(self.btn_grant)
        ph.addStretch(1)
        lay.addLayout(ph)
        self.grant_lb = plain(QLabel(""))
        self.grant_lb.setWordWrap(True)
        self.grant_lb.setMinimumHeight(44)
        lay.addWidget(self.grant_lb)
        lay.addWidget(hint(
            "알아 둘 점: 폰 앱이 그 폰의 디버깅(ADB) 권한을 계속 갖게 돼요. 재부팅 뒤 스스로 다시 켜는 데 써요. "
            "안 쓴 디버깅 허용이 7일 뒤 지워지지 않게 폰 설정도 바꿔요 (그 폰에 허용한 PC 에도 같이 적용). "
            "폰 앱 설정 → '모든 앱 컨볼루션'에서 끄면 되돌려요."))
        lay.addStretch(1)
        bh = QHBoxLayout()
        bh.addStretch(1)
        self.btn_close = QPushButton("닫기")
        self.btn_close.setAutoDefault(False)
        bh.addWidget(self.btn_close)
        lay.addLayout(bh)
        self.resize(620, 460)
        self.btn_close.clicked.connect(self.close)
        self.btn_grant.clicked.connect(lambda: self._phone(full=False))
        self.btn_setup.clicked.connect(lambda: self._phone(full=True))
        self._job = PhoneSetupDialog.running     # 진행 상태 (일하는 스레드는 여기에만 적음)
        self.job_timer = QTimer(self)
        self.job_timer.setInterval(200)
        self.job_timer.timeout.connect(self._job_poll)
        if self._job is not None:
            self._buttons(False)
            self.job_timer.start()

    def _say(self, text: str, color: str | None = None):
        self.grant_lb.setText(text)
        self.grant_lb.setStyleSheet(f"color: {color};" if color else "")
        QApplication.processEvents()

    def _buttons(self, on: bool):
        self.btn_grant.setEnabled(on)
        self.btn_setup.setEnabled(on)

    def _phone(self, full: bool):
        """full: '모든 앱 컨볼루션'까지 (폰 허용 창을 기다려서 1~2분) / 아니면 DUMP 권한만."""
        from ..core import adb as A
        exe = A.find_adb()
        if exe is None:
            if QMessageBox.question(
                    self, "adb 받기",
                    "폰과 통신하는 도구(adb, Google 공식 platform-tools 약 7MB)가 이 PC 에 없어요.\n"
                    "받아서 사용자 폴더에 둘까요? (한 번만 받으면 돼요)") != QMessageBox.StandardButton.Yes:
                return
            self._buttons(False)
            try:
                self._say("adb 받는 중…")
                exe = A.download_adb(lambda got, total: self._say(
                    f"adb 받는 중… {got * 100 // total}%" if total else f"adb 받는 중… {got // 1024} KB"))
            except Exception as e:  # noqa: BLE001
                self._say(f"⚠ adb 를 받지 못했어요: {e}", theme.RED)
                self._buttons(True)
                return
        self._buttons(False)
        try:
            self._say("폰 찾는 중…")
            devs = A.devices(exe)
            ready = [d for d in devs if d.state == "device"]
            if not devs:
                self._say("⚠ 폰이 안 보여요. USB 디버깅을 켜고 케이블로 연결했는지 확인해 주세요 "
                          "(충전 전용 케이블이면 안 돼요).", theme.ORANGE)
                return
            if not ready:
                self._say("⚠ 폰 화면에 'USB 디버깅을 허용할까요?'가 떠 있으면 '허용'을 누르고 다시 눌러 주세요.", theme.ORANGE)
                return
            dev = ready[0]
            if len(ready) > 1:                       # 폰 · 태블릿이 같이 꽂혀 있으면 고름
                names = [f"{d.model or '이름 모름'}  ({d.serial})" for d in ready]
                name, ok = QInputDialog.getItem(self, "기기 고르기", "연결된 기기가 여러 대예요. 어느 기기에 설정할까요?", names, 0, False)
                if not ok:
                    self._say("")
                    return
                dev = ready[names.index(name)]
            self._say(f"{dev.model or dev.serial} 에 권한 주는 중…")
            if full:
                self._run_setup(A, exe, dev.serial)
                return
            ok, msg = A.grant(exe, dev.serial)
            self._say(("✔ " if ok else "⚠ ") + msg, theme.GREEN if ok else theme.RED)
        except Exception as e:  # noqa: BLE001
            self._say(f"⚠ {e}", theme.RED)
        finally:
            if self._job is None:
                self._buttons(True)

    def _run_setup(self, A, exe, serial: str):
        job = self._job = PhoneSetupDialog.running = {"msg": "", "done": None}

        def work():                                  # 화면 객체를 붙들지 않음 (job 에만 적음)
            try:
                job["done"] = A.setup(exe, serial, lambda text: job.update(msg=text))
            except Exception as e:  # noqa: BLE001
                job["done"] = (False, str(e))

        threading.Thread(target=work, daemon=True).start()
        self.job_timer.start()

    def _job_poll(self):
        job = self._job
        if job is None:
            return
        if job["done"] is None:
            if job["msg"] and job["msg"] != self.grant_lb.text():
                self._say(job["msg"], theme.ORANGE)
            return
        ok, msg = job["done"]
        self._job = PhoneSetupDialog.running = None
        self._say(("✔ " if ok else "⚠ ") + msg, theme.GREEN if ok else theme.RED)
        self._buttons(True)

    def closeEvent(self, ev):  # noqa: N802
        self.job_timer.stop()                    # 하던 설정은 뒤에서 끝까지 (폰에 잠깐 연 문을 닫아야 해서)
        super().closeEvent(ev)
