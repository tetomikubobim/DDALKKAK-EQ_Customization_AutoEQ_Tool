"""폰으로 주고받기 창: QR 로 페어링 → 같은 와이파이에서 폰 앱이 지금 보정값(PEQ·좌우·그래프·IR)을 받아 감."""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ..core.mobile import bundle_from_state
from ..core.phone_link import PhoneLink
from ..core import phone_scope
from .common import plain, heading, hint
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
        self.setWindowTitle("폰으로 주고받기")
        self.link: PhoneLink | None = None
        self._seen = 0
        self._err: str | None = None
        self._closed = False

        outer = QVBoxLayout(self)                      # 내용이 화면보다 길면 글이 겹치지 않고 스크롤
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setSpacing(theme.SP3)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        self.resize(600, 700)
        lay.addWidget(heading("폰으로 주고받기"))
        lay.addWidget(hint("폰 앱에서 'PC에서 받기'를 누르고 이 QR 을 찍으세요 (같은 와이파이).\n"
                           "다음부터는 이 창을 열어 두고 폰에서 '다시 받기'만 누르면 돼요."))
        row = QHBoxLayout()
        self.qr = QLabel("보낼 파일 만드는 중…")
        self.qr.setFixedSize(QR_PX + 20, QR_PX + 20)
        self.qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.qr.setStyleSheet(f"background: #FFFFFF; border: 1px solid {theme.LINE}; border-radius: 12px;")
        row.addWidget(self.qr)
        side = QVBoxLayout()
        self.what_lb = plain(QLabel(""))
        self.what_lb.setWordWrap(True)
        self.what_lb.setStyleSheet("font-weight: 600;")
        side.addWidget(self.what_lb)
        self.addr_lb = hint("")
        self.addr_lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        side.addWidget(self.addr_lb)
        self.status_lb = plain(QLabel(""))
        self.status_lb.setWordWrap(True)
        side.addWidget(self.status_lb)
        side.addStretch(1)
        row.addLayout(side, 1)
        lay.addLayout(row)
        lay.addWidget(hint("안 되면: Windows 방화벽 창에서 '개인 네트워크'를 허용했는지 보세요. 회사 · 학교 와이파이면 휴대폰 핫스팟에 PC 를 연결해 보세요.\n"
                           "이 창을 닫으면 연결도 끝나요."))
        # ----- 전역 적용 중인 것: 폰으로 / PC 에서만 -----
        lay.addWidget(heading("무엇이 폰으로 가나요"))
        self.scope_lb = plain(QLabel(""))
        self.scope_lb.setWordWrap(True)
        lay.addWidget(self.scope_lb)
        sc = QHBoxLayout()
        self.btn_convert = QPushButton("프로필로 옮기기")
        self.btn_convert.setToolTip("PK·셸프 필터만 있는 EqualizerAPO 프리셋을 PC 프로필로 만들어요. 그 프로필을 고르고 이 창을 다시 열면 폰으로 가요.")
        self.btn_convert.setVisible(False)
        self.btn_convert.clicked.connect(self._convert)
        sc.addWidget(self.btn_convert)
        sc.addStretch(1)
        lay.addLayout(sc)
        self.blocks = []

        # ----- 폰 → PC -----
        lay.addWidget(heading("폰 → PC"))
        lay.addWidget(hint("폰 앱의 프로필 화면에서 'PC로 보내기'를 누르면 PC 프로필로 저장돼요 (이 창이 열려 있는 동안)."))

        # ----- 폰 권한 설정 (USB, DUMP) — 한 번만 필요한 것이라 접어 둠 -----
        self.btn_usb = QPushButton("유튜브 같은 앱에도 EQ 걸기 (USB, 한 번만) ▾")
        theme.role(self.btn_usb, "ghost")
        uh = QHBoxLayout()
        uh.addWidget(self.btn_usb)
        uh.addStretch(1)
        lay.addLayout(uh)
        self.usb_box = QWidget()
        ub = QVBoxLayout(self.usb_box)
        ub.setContentsMargins(0, 0, 0, 0)
        ub.addWidget(hint(
            "'지금 재생 중'을 알려 주지 않는 앱에도 걸려면 폰 앱에 권한이 하나 더 필요해요.\n"
            "1. 폰 설정 → 휴대전화 정보 → 소프트웨어 정보 → '빌드번호'를 7번 눌러 개발자 옵션 켜기\n"
            "2. 설정 → 개발자 옵션 → 'USB 디버깅' 켜기\n"
            "3. 폰을 이 PC 에 USB 로 연결하고, 폰에 뜨는 창에서 허용\n"
            "4. 아래 버튼 누르기 → 끝나면 USB 디버깅은 다시 꺼도 돼요"))
        ph = QHBoxLayout()
        self.btn_grant = QPushButton("폰 권한 설정")
        self.grant_lb = plain(QLabel(""))
        self.grant_lb.setWordWrap(True)
        ph.addWidget(self.btn_grant)
        ph.addWidget(self.grant_lb, 1)
        ub.addLayout(ph)
        self.usb_box.setVisible(False)
        lay.addWidget(self.usb_box)
        self.btn_usb.clicked.connect(lambda: self.usb_box.setVisible(self.usb_box.isHidden()))
        self.btn_grant.clicked.connect(self._grant)
        lay.addStretch(1)

        bh = QHBoxLayout()
        self.btn_reset = QPushButton("폰 연결 초기화")
        self.btn_reset.setToolTip("새 QR 을 만들어요. 전에 연결한 폰은 QR 을 다시 찍어야 해요.")
        self.btn_close = QPushButton("닫기")
        bh.addWidget(self.btn_reset)
        bh.addStretch(1)
        bh.addWidget(self.btn_close)
        outer.addLayout(bh)
        self.btn_reset.clicked.connect(self._reset)
        self.btn_close.clicked.connect(self.close)

        self.timer = QTimer(self)
        self.timer.setInterval(400)
        self.timer.timeout.connect(self._poll)
        self._start()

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
                try:
                    self.blocks = phone_scope.engine_blocks(state=st)
                    link.scope = phone_scope.info_payload(self.blocks)
                except Exception:  # noqa: BLE001 — 목록은 보조 정보
                    self.blocks = []
                link.rebuild()
                link.start()
                if self._closed:                     # 만드는 사이에 창을 닫음
                    link.stop()
                    return
                self.link = link
            except Exception as e:  # noqa: BLE001
                self._err = str(e)
            self._ready = True

        self._work = work                        # 화면 쪽이 계속 붙들고 있게 (스레드가 마지막으로 놓으면 거기서 Qt 객체가 치워짐)
        threading.Thread(target=work, daemon=True).start()
        self.timer.start()

    def _show_scope(self):
        self.scope_lb.setText(phone_scope.summary_text(self.blocks) if self.blocks else "")
        conv = [b for b in self.blocks if b.where == phone_scope.CONVERTIBLE]
        self.btn_convert.setVisible(bool(conv))
        self.btn_convert.setText(f"프로필로 옮기기 ({len(conv)}개)")

    def _convert(self):
        from ..core import engine_ctl
        done, failed = [], []
        conv = {b.name for b in self.blocks if b.where == phone_scope.CONVERTIBLE}
        for p in engine_ctl.list_imported():
            if p.name not in conv:
                continue
            try:
                done.append(phone_scope.preset_to_profile(p.name, engine_ctl._decode(p.main.read_bytes())))
            except (OSError, ValueError) as e:
                failed.append(f"{p.name}: {e}")
        win = self.parent().window() if self.parent() is not None else None
        if done and hasattr(win, "_fill_profiles"):
            win._fill_profiles()
        msg = ("PC 프로필로 만들었어요: " + ", ".join(done) + "\n프로필 목록에서 고르고 이 창을 다시 열면 폰으로 보낼 수 있어요."
               if done else "옮긴 프리셋이 없어요.")
        if failed:
            msg += "\n\n못 옮긴 것:\n" + "\n".join(failed)
        QMessageBox.information(self, "프로필로 옮기기", msg)

    def _show_ready(self):
        self._show_scope()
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
        self.what_lb.setText(f"{prof.get('name', '')}\n필터 {n}개 · 프리앰프 {(b.get('peq') or {}).get('preamp', 0):.1f} dB{bal} · "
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
            if any(w.startswith("upload:") for _, _, w in new):    # 받은 게 있으면 PC 프로필 목록 새로 고침
                win = self.parent().window() if self.parent() is not None else None
                if hasattr(win, "_fill_profiles"):
                    win._fill_profiles()
            if last.startswith("upload:"):
                self.status_lb.setText(f"✔ {when} 폰({ip})에서 '{last[7:]}'을 받아 PC 프로필로 저장했어요 (프로필 목록에 있어요)")
            else:
                got = sorted({_what(w) for _, i, w in ev if i == ip and not w.startswith("upload:")})
                self.status_lb.setText(f"✔ {when} 폰({ip})이 받아 갔어요: " + ", ".join(got))
            self.status_lb.setStyleSheet(f"color: {theme.GREEN};")

    def _reset(self):
        if QMessageBox.question(self, "폰 연결 초기화", "새 QR 을 만들까요? 전에 연결한 폰은 QR 을 다시 찍어야 해요.") \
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
