"""폰으로 보내기 창: QR 로 페어링 → 같은 와이파이에서 폰 앱이 지금 보정값(PEQ·좌우·그래프·IR)을 받아 감."""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout

from ..core.mobile import bundle_from_state
from ..core.phone_link import PhoneLink
from .common import heading, hint
from . import theme

QR_PX = 260


def qr_pixmap(text: str, size: int = QR_PX) -> QPixmap:
    import qrcode
    q = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=4)
    q.add_data(text)
    q.make(fit=True)
    m = q.get_matrix()
    n = len(m)
    cell = max(1, size // n)
    pm = QPixmap(cell * n, cell * n)
    pm.fill(QColor("#FFFFFF"))
    p = QPainter(pm)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#000000"))
    for y, row in enumerate(m):
        for x, on in enumerate(row):
            if on:
                p.drawRect(x * cell, y * cell, cell, cell)
    p.end()
    return pm


_WHAT = {"bundle": "보정값", "ir44100": "컨볼루션 44.1k", "ir48000": "컨볼루션 48k"}


def _what(w: str) -> str:
    return f"폰 프리셋 '{w[7:]}' 받음" if w.startswith("upload:") else _WHAT.get(w, w)


class PhoneDialog(QDialog):
    def __init__(self, parent, state):
        super().__init__(parent)
        self.state = state
        self.setWindowTitle("폰으로 보내기")
        self.link: PhoneLink | None = None
        self._seen = 0
        self._err: str | None = None
        self._closed = False

        lay = QVBoxLayout(self)
        lay.addWidget(heading("폰으로 보내기"))
        lay.addWidget(hint("폰 앱에서 'PC에서 받기'를 누르고 이 QR 을 찍으세요. PC 와 폰이 같은 와이파이에 있어야 해요. "
                           "처음 한 번 찍으면 다음부터는 이 창을 열어 두고 폰에서 '다시 받기'만 누르면 돼요."))
        row = QHBoxLayout()
        self.qr = QLabel("보낼 파일 만드는 중…")
        self.qr.setFixedSize(QR_PX + 20, QR_PX + 20)
        self.qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr.setStyleSheet(f"background: #FFFFFF; border: 1px solid {theme.LINE}; border-radius: 12px;")
        row.addWidget(self.qr)
        side = QVBoxLayout()
        self.what_lb = QLabel("")
        self.what_lb.setWordWrap(True)
        self.what_lb.setStyleSheet("font-weight: 600;")
        side.addWidget(self.what_lb)
        self.addr_lb = hint("")
        self.addr_lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        side.addWidget(self.addr_lb)
        self.status_lb = QLabel("")
        self.status_lb.setWordWrap(True)
        side.addWidget(self.status_lb)
        side.addStretch(1)
        row.addLayout(side, 1)
        lay.addLayout(row)
        lay.addWidget(hint("처음 열 때 Windows 방화벽 창이 뜨면 '개인 네트워크'를 허용해 주세요. "
                           "회사·학교·공용 와이파이는 기기끼리 통신을 막아 둔 경우가 많아요 (그럴 땐 휴대폰 핫스팟에 PC 를 연결해도 돼요). "
                           "이 창을 닫으면 서버도 꺼져요."))
        # ----- 폰 권한 설정 (USB, DUMP) -----
        lay.addWidget(heading("폰 권한 설정 (USB)"))
        lay.addWidget(hint(
            "유튜브처럼 '지금 재생 중'을 알려 주지 않는 앱에도 EQ 를 걸려면 폰 앱에 권한(DUMP)이 하나 더 필요해요. "
            "한 번만 하면 앱을 지우기 전까지 유지돼요.\n"
            "1. 폰 설정 → 휴대전화 정보 → 소프트웨어 정보 → '빌드번호'를 7번 눌러 개발자 옵션 켜기\n"
            "2. 설정 → 개발자 옵션 → 'USB 디버깅' 켜기\n"
            "3. 폰을 이 PC 에 USB 로 연결하고, 폰에 뜨는 'USB 디버깅을 허용할까요?'에서 허용\n"
            "4. 아래 버튼 → 끝나면 USB 디버깅은 다시 꺼도 돼요"))
        ph = QHBoxLayout()
        self.btn_grant = QPushButton("폰 권한 설정")
        self.grant_lb = QLabel("")
        self.grant_lb.setWordWrap(True)
        ph.addWidget(self.btn_grant)
        ph.addWidget(self.grant_lb, 1)
        lay.addLayout(ph)
        self.btn_grant.clicked.connect(self._grant)

        # ----- 폰 → PC -----
        lay.addWidget(heading("폰에서 받은 프리셋"))
        lay.addWidget(hint("이 창이 열려 있는 동안 폰 앱의 프로필 화면 → 'PC로 보내기'로 폰에서 고친 프리셋을 받아요. "
                           "EqualizerAPO / Peace 에서 바로 쓸 수 있는 txt 로 저장돼요."))
        pr = QHBoxLayout()
        self.btn_presets = QPushButton("받은 프리셋 폴더 열기")
        self.btn_presets.clicked.connect(self._open_presets)
        pr.addWidget(self.btn_presets)
        pr.addStretch(1)
        lay.addLayout(pr)

        bh = QHBoxLayout()
        self.btn_reset = QPushButton("페어링 초기화")
        self.btn_reset.setToolTip("새 QR 을 만들어요. 예전에 페어링한 폰은 다시 QR 을 찍어야 받을 수 있어요.")
        self.btn_close = QPushButton("닫기")
        bh.addWidget(self.btn_reset)
        bh.addStretch(1)
        bh.addWidget(self.btn_close)
        lay.addLayout(bh)
        self.btn_reset.clicked.connect(self._reset)
        self.btn_close.clicked.connect(self.close)

        self.timer = QTimer(self)
        self.timer.setInterval(400)
        self.timer.timeout.connect(self._poll)
        self._start()

    def _open_presets(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from ..core.phone_link import phone_presets_dir
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(phone_presets_dir())))

    # ----- 폰 권한 (adb) -----
    def _say(self, text: str, color: str | None = None):
        self.grant_lb.setText(text)
        self.grant_lb.setStyleSheet(f"color: {color};" if color else "")
        QApplication.processEvents()

    def _grant(self):
        from ..core import adb as A
        exe = A.find_adb()
        if exe is None:
            if QMessageBox.question(
                    self, "adb 받기",
                    "폰과 통신하는 도구(adb, Google 공식 platform-tools 약 7MB)가 이 PC 에 없어요.\n"
                    "받아서 사용자 폴더에 둘까요? (한 번만 받으면 돼요)") != QMessageBox.StandardButton.Yes:
                return
            self.btn_grant.setEnabled(False)
            try:
                self._say("adb 받는 중…")
                exe = A.download_adb(lambda got, total: self._say(
                    f"adb 받는 중… {got * 100 // total}%" if total else f"adb 받는 중… {got // 1024} KB"))
            except Exception as e:  # noqa: BLE001
                self._say(f"⚠ adb 를 받지 못했어요: {e}", theme.RED)
                self.btn_grant.setEnabled(True)
                return
        self.btn_grant.setEnabled(False)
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
            if len(ready) > 1:
                self._say("⚠ 폰이 여러 대 연결돼 있어요. 하나만 연결해 주세요.", theme.ORANGE)
                return
            self._say(f"{ready[0].model or ready[0].serial} 에 권한 주는 중…")
            ok, msg = A.grant(exe, ready[0].serial)
            self._say(("✔ " if ok else "⚠ ") + msg, theme.GREEN if ok else theme.RED)
        except Exception as e:  # noqa: BLE001
            self._say(f"⚠ {e}", theme.RED)
        finally:
            self.btn_grant.setEnabled(True)

    # ----- 서버 -----
    def _start(self, reset: bool = False):
        self.btn_reset.setEnabled(False)
        self.qr.setPixmap(QPixmap())
        self.qr.setText("보낼 파일 만드는 중…\n(컨볼루션 IR 계산)")
        self._ready = False
        self._err = None
        st = self.state
        snap = bundle_from_state                     # 지금 보정값을 한 번 만들어 둠 (창이 열려 있는 동안 그대로)

        def work():
            try:
                link = PhoneLink(lambda: snap(st), reset=reset)
                link.rebuild()
                link.start()
                if self._closed:                     # 만드는 사이에 창을 닫음
                    link.stop()
                    return
                self.link = link
            except Exception as e:  # noqa: BLE001
                self._err = str(e)
            self._ready = True

        threading.Thread(target=work, daemon=True).start()
        self.timer.start()

    def _show_ready(self):
        self.btn_reset.setEnabled(True)
        if self._err or self.link is None:
            self.qr.setText("서버를 못 열었어요")
            self.status_lb.setText(f"⚠ {self._err or ''}")
            self.status_lb.setStyleSheet(f"color: {theme.RED};")
            return
        uri = self.link.uri()
        self.qr.setPixmap(qr_pixmap(uri))
        b = self.link.bundle or {}
        prof = b.get("profile", {})
        n = len(b.get("peq", {}).get("filters", []))
        bal = " · 좌우 밸런스" if b.get("balance") else ""
        self.what_lb.setText(f"{prof.get('name', '')}\n필터 {n}개 · 프리앰프 {(b.get('spatial') or b.get('peq') or {}).get('preamp', 0):.1f} dB{bal} · "
                             f"컨볼루션 44.1k/48k")
        ips = [h for h in uri.split("&h=")[1].split("&")[0].split(",") if h]
        self.addr_lb.setText(("주소: " + " / ".join(f"{ip}:{self.link.port}" for ip in ips)) if ips
                             else "⚠ 네트워크 주소를 못 찾았어요. 와이파이(또는 유선) 연결을 확인하세요.")
        extra = "" if self.link.discovery_ok else "\n(자동 찾기 포트를 못 열어서 이번엔 QR 로만 받을 수 있어요)"
        self.status_lb.setText("폰을 기다리는 중…" + extra)
        self.status_lb.setStyleSheet(f"color: {theme.TEXT2};")

    def _poll(self):
        if getattr(self, "_ready", False) and not getattr(self, "_shown", False):
            self._shown = True
            self._show_ready()
        if self.link is None:
            return
        ev = self.link.events
        if len(ev) > self._seen:
            new = ev[self._seen:]
            self._seen = len(ev)
            t, ip, _ = new[-1]
            last = new[-1][2]
            when = time.strftime('%H:%M:%S', time.localtime(t))
            if last.startswith("upload:"):
                self.status_lb.setText(f"✔ {when} 폰({ip})에서 프리셋 '{last[7:]}'을 받았어요 → '받은 프리셋 폴더 열기'")
            else:
                got = sorted({_what(w) for _, i, w in ev if i == ip and not w.startswith("upload:")})
                self.status_lb.setText(f"✔ {when} 폰({ip})이 받아 갔어요: " + ", ".join(got))
            self.status_lb.setStyleSheet(f"color: {theme.GREEN};")

    def _reset(self):
        if QMessageBox.question(self, "페어링 초기화", "새 QR 을 만들까요? 예전에 페어링한 폰은 QR 을 다시 찍어야 해요.") \
                != QMessageBox.StandardButton.Yes:
            return
        self._stop()
        self._shown = False
        self._seen = 0
        self._start(reset=True)

    def _stop(self):
        self.timer.stop()
        if self.link is not None:
            self.link.stop()
            self.link = None

    def closeEvent(self, ev):  # noqa: N802
        self._closed = True
        self._stop()
        super().closeEvent(ev)
