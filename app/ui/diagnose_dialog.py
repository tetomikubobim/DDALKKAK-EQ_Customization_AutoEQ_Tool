"""설정 창에서 여는 창들: 한 번에 점검 · 문제 보고서 저장 · 개발자에게 로그 보내기 (내용을 먼저 보여 주고, 누를 때만)."""
from __future__ import annotations

import os
from pathlib import Path

import shiboken6
from PySide6.QtCore import QStandardPaths, Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFrame, QGridLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from ..core import diagnose, engine_ctl, feedback, llm, paths, stems, ui_prefs, wallpapers
from . import theme
from .common import plain, button_row, hint, muted_label, status_label, toast
from .theme import role

ICONS = {diagnose.OK: ("✓", "GREEN"), diagnose.WARN: ("!", "ORANGE"), diagnose.BAD: ("✕", "RED"), diagnose.SKIP: ("–", "TEXT3")}
FIXES = {"install": "엔진 설치", "update": "엔진 업데이트", "repair": "엔진 복구", "restart": "오디오 다시 시작", "connect": "장치 연결", "enable": "EQ 켜기",
         "cpu_floor": "깨워 두기 켜기", "sound": "소리 설정 열기", "ai": "AI 설정", "stems": "다시 시도"}


def facts(win) -> diagnose.Facts:
    """점검에 쓸 앱 상태 (화면 스레드에서)."""
    f = diagnose.Facts(enabled=win.setup.enabled, chains=[(c.device, c.name, len(c.blocks)) for c in win.setup.chains])
    f.vsts = win.live_vsts(win._volume_device())
    d = win.setup.stems_for(win.setup.chain_for(win._volume_device()))
    if d:
        h = win.stems.helper
        why = win.stems._blocked()
        if not why and not stems.model_ready(d.get("six", False)):
            why = "분리 모델을 아직 다 받지 않았어요."
        f.stems = {"why": why, "state": h.state, "gpu": h.gpu, "ms": h.ms, "error": h.error, "late": win.stems._late()}
    w = win.lyrics.watcher
    f.playing, f.media_error = (w.state.playing if w.state is not None else None), w.error
    f.lyrics = w.running or (paths.user_dir() / "lyrics").is_dir()
    p = ui_prefs.get("wallpaper", {})
    if isinstance(p, dict) and p.get("on") and p.get("id"):
        x = wallpapers.load_one(str(p["id"]))
        f.wallpaper = "missing" if x is None or not x.exists else "engine" if x.needs_engine else "file"
        f.wallpaper_dir = str(p.get("engine") or "")
    f.ai = llm.name() if llm.ready() else ""
    return f


class _Checking(QDialog):
    """점검을 뒤에서 돌리고, 창이 아직 있으면 ready(결과) 를 부름."""

    def __init__(self, win, parent):
        super().__init__(parent)
        self.win, self.checks, self._turn = win, None, 0

    def check(self):
        self._turn += 1
        turn, f, me = self._turn, facts(self.win), self

        def done(res, err):
            if shiboken6.isValid(me) and turn == me._turn:      # 닫았거나 그 사이 다시 누름
                me.checks = res if err is None else [diagnose.Check("점검", diagnose.BAD, f"점검하지 못했어요: {err}")]
                me.ready()
        self.win._run_bg(lambda: diagnose.run(f), done)

    def ready(self):
        raise NotImplementedError


class DiagnoseDialog(_Checking):
    def __init__(self, win, parent=None):
        super().__init__(win, parent)
        self.setWindowTitle("점검")
        self.resize(680, 620)
        lay = QVBoxLayout(self)
        lay.setSpacing(theme.SP3)
        self.sum_lb = role(plain(QLabel()), "title")
        lay.addWidget(self.sum_lb)
        self.note_lb = hint("")
        lay.addWidget(self.note_lb)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.Shape.NoFrame)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        lay.addWidget(self.area, 1)
        self.btn_again = QPushButton("다시 점검")
        self.btn_report = QPushButton("문제 보고서 저장…")
        close = QPushButton("닫기")
        for b in (self.btn_again, self.btn_report, close):
            b.setAutoDefault(False)
        self.btn_again.clicked.connect(self.start)
        self.btn_report.clicked.connect(self._report)
        close.clicked.connect(self.close)
        lay.addLayout(button_row(self.btn_again, self.btn_report, None, close))
        self.fix_buttons: list[QPushButton] = []
        self.start()

    def start(self):
        self.sum_lb.setText("점검하는 중…")
        self.note_lb.setText("몇 초 걸려요. 음악을 틀어 두면 소리 길과 크기까지 볼 수 있어요.")
        self.btn_again.setEnabled(False)
        self.btn_report.setEnabled(False)
        self.check()

    def ready(self):
        text, _state = diagnose.summary(self.checks)
        self.sum_lb.setText(text)
        quiet = any(c.title == "소리 길" and c.state == diagnose.SKIP for c in self.checks)
        self.note_lb.setText("지금 소리가 안 나서 일부는 못 봤어요. 음악을 틀고 '다시 점검'을 누르세요." if quiet else "해결되지 않으면 문제 보고서를 저장해서 보내 주세요.")
        self.btn_again.setEnabled(True)
        self.btn_report.setEnabled(True)
        box = QWidget()
        g = QGridLayout(box)
        g.setContentsMargins(0, 0, theme.SP2, 0)
        g.setHorizontalSpacing(theme.SP3)
        g.setVerticalSpacing(theme.SP3)
        g.setColumnStretch(2, 1)
        self.fix_buttons = []
        for i, c in enumerate(self.checks):
            mark, color = ICONS[c.state]
            ic = status_label(getattr(theme, color))
            ic.setText(mark)
            ic.setToolTip(diagnose.MARKS[c.state])
            ic.setWordWrap(False)
            ic.setFixedWidth(16)
            ic.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            name = plain(QLabel(c.title))
            name.setStyleSheet("font-weight: 600;")
            top = Qt.AlignmentFlag.AlignTop
            g.addWidget(ic, i, 0, top)
            g.addWidget(name, i, 1, top)
            col = QVBoxLayout()
            col.setSpacing(2)
            body = plain(QLabel(c.text))
            body.setWordWrap(True)
            body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            col.addWidget(body)
            if c.how:
                col.addWidget(hint(c.how))
            g.addLayout(col, i, 2)
            if c.fix in FIXES:
                b = role(QPushButton(FIXES[c.fix]), "soft")
                b.setAutoDefault(False)
                b.clicked.connect(lambda _=False, c=c: self.fix(c))
                g.addWidget(b, i, 3, top)
                self.fix_buttons.append(b)
        g.setRowStretch(len(self.checks), 1)
        self.area.setWidget(box)

    def fix(self, c: diagnose.Check):
        w, again = self.win, True
        if c.fix == "install":
            w.run_setup(engine_ctl.build_commands(install=True), "엔진 설치")
        elif c.fix == "repair":
            w.run_setup(engine_ctl.build_update_commands(), "엔진 복구")
            w._engine_old = None
            w.updater.show_state()
        elif c.fix == "update":
            w._engine_old = None
            w.update_engine(ask=False)
        elif c.fix == "restart":
            w.run_setup(["restart-audio"], "오디오 다시 시작")
        elif c.fix == "connect":
            w.reload_devices()
            d = w._device(c.arg)
            again = d is not None and w.connect_device(d)
        elif c.fix == "enable":
            w.chk_on.setChecked(True)
        elif c.fix == "cpu_floor":
            ui_prefs.put("cpu_floor", True)
        elif c.fix == "ai":
            w.open_ai_settings(self)
        elif c.fix == "stems":
            w.stems.helper.retry()
        elif c.fix == "sound":
            again = False
            try:
                os.startfile("ms-settings:sound")  # noqa: S606
            except (OSError, AttributeError) as e:
                QMessageBox.warning(self, "소리 설정", str(e))
        if again:
            self.start()

    def _report(self):
        d = ReportDialog(self.win, self, self.checks)
        d.exec()
        d.deleteLater()


class ReportDialog(_Checking):
    """무엇이 들어가는지 다 보여 준 뒤 저장. checks 가 없으면 먼저 점검."""

    INFO = "API 키와 사용자 이름은 빼고, 이 PC 에만 저장해요. 자동으로 보내지 않아요. 프로필 · 파일 이름은 들어가니 한번 훑어보세요."

    def __init__(self, win, parent=None, checks=None):
        super().__init__(win, parent)
        self.setWindowTitle("문제 보고서 저장")
        self.resize(760, 680)
        self.files: list[tuple[str, str]] = []
        self.saved: Path | None = None
        lay = QVBoxLayout(self)
        lay.setSpacing(theme.SP2)
        lay.addWidget(muted_label("어떤 문제가 있었나요? (안 써도 돼요)"))
        self.note = QPlainTextEdit()
        self.note.setPlaceholderText("예: 유튜브를 틀면 5분쯤 뒤에 소리가 끊겨요")
        self.note.setFixedHeight(64)
        self.note.setTabChangesFocus(True)
        lay.addWidget(self.note)
        self._extra(lay)
        lay.addWidget(muted_label("보고서에 들어가는 내용"))
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        lay.addWidget(self.view, 1)
        lay.addWidget(hint(self.INFO))
        self.done_lb = status_label(theme.GREEN, bold=False)
        lay.addWidget(self.done_lb)
        self.btn_save = role(QPushButton("저장…"), "primary")
        self.btn_folder = QPushButton("폴더 열기")
        self.btn_folder.hide()
        close = QPushButton("닫기")
        for b in (self.btn_save, self.btn_folder, close):
            b.setAutoDefault(False)
        self.btn_save.setEnabled(False)
        self.btn_save.clicked.connect(self.save)
        self.btn_folder.clicked.connect(self._folder)
        close.clicked.connect(self.close)
        self.buttons = button_row(None, self.btn_folder, close, self.btn_save)
        lay.addLayout(self.buttons)
        self._typing = QTimer(self)
        self._typing.setSingleShot(True)
        self._typing.setInterval(400)
        self._typing.timeout.connect(self.build)
        self.note.textChanged.connect(self._typing.start)
        if checks:
            self.checks = checks
            self.build()
        else:
            self.view.setPlainText("점검하는 중… (몇 초 걸려요)")
            self.check()

    def _extra(self, lay):
        pass

    def with_settings(self) -> bool:
        return True

    def ready(self):
        self.build()

    def build(self):
        if self.checks is None:
            return
        self._typing.stop()
        self.files = diagnose.report(self.checks, self.note.toPlainText(), self.win.info, self.win.devices, settings=self.with_settings())
        at = self.view.verticalScrollBar().value()
        self.view.setPlainText(diagnose.joined(self.files))
        self.view.verticalScrollBar().setValue(at)
        self.btn_save.setEnabled(True)

    def save(self):
        self.build()                                         # 방금 친 글까지
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation) or str(Path.home())
        path, _ = QFileDialog.getSaveFileName(self, "문제 보고서 저장", str(Path(base) / diagnose.default_name()), "zip (*.zip)")
        if not path:
            return
        p = Path(path)
        try:
            diagnose.save_zip(p, self.files)
        except OSError as e:
            QMessageBox.warning(self, "문제 보고서", f"저장하지 못했어요: {e}")
            return
        self.saved = p
        self.done_lb.setText(f"저장했어요: {p.name}")
        self.btn_folder.show()
        toast(self, "보고서를 저장했어요")

    def _folder(self):
        try:
            os.startfile(str(self.saved.parent))  # noqa: S606
        except (OSError, AttributeError) as e:
            QMessageBox.warning(self, "폴더 열기", str(e))


class SendDialog(ReportDialog):
    """개발자에게 로그 보내기. '보내기'를 눌러야만 감. 안 되면 파일로 저장."""

    INFO = ("'보내기'를 누르면 위 내용이 Google 을 거쳐 개발자의 메일로 가요. API 키와 사용자 이름은 빼지만, 장치 · 플러그인 · 파일 이름은 들어갈 수 있어요. "
            "연락처는 답장할 때만 써요.")

    def __init__(self, win, parent=None):
        self._sending = False
        super().__init__(win, parent)
        self.setWindowTitle("개발자에게 로그 보내기")
        self.err_lb = status_label(theme.RED, bold=False)
        self.layout().insertWidget(self.layout().indexOf(self.done_lb), self.err_lb)
        self.done_lb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        role(self.btn_save, "")
        self.btn_save.setText("파일로 저장…")
        self.btn_save.hide()                                 # 못 보냈을 때만
        self.btn_send = role(QPushButton("보내기"), "primary")
        self.btn_send.setAutoDefault(False)
        self.btn_send.setEnabled(False)
        self.btn_send.clicked.connect(self.send)
        self.buttons.addWidget(self.btn_send)
        if feedback.sent_today() >= feedback.PER_DAY:
            self.err_lb.setText(f"하루에 {feedback.PER_DAY}번까지 보낼 수 있어요. 내일 다시 보내거나 파일로 저장해 주세요.")
            self.btn_save.show()

    def _extra(self, lay):
        self.contact = QLineEdit()
        self.contact.setPlaceholderText("답장을 받고 싶으면 메일 주소나 디스코드 이름 (안 써도 돼요)")
        self.contact.setMaxLength(feedback.MAX_CONTACT)
        lay.addWidget(self.contact)
        self.chk_eq = QCheckBox("내 EQ 설정도 보내기 (소리가 이상할 때 도움이 돼요)")
        self.chk_eq.toggled.connect(lambda _on: self.build())
        lay.addWidget(self.chk_eq)

    def with_settings(self) -> bool:
        return self.chk_eq.isChecked()

    def build(self):
        super().build()
        btn = getattr(self, "btn_send", None)
        if btn is not None:
            btn.setEnabled(self.checks is not None and not self._sending and feedback.sent_today() < feedback.PER_DAY)

    def send(self):
        if self._sending:
            return
        self.build()
        self._sending = True
        for w in (self.btn_send, self.note, self.contact, self.chk_eq):
            w.setEnabled(False)
        self.err_lb.setText("")
        self.done_lb.setText("보내는 중…")
        data, note, contact = diagnose.zip_bytes(self.files), diagnose.mask(self.note.toPlainText()), self.contact.text()
        head, me = diagnose.headline(self.checks), self

        def done(num, err):
            if err is None:
                feedback.count_sent()                        # 창을 닫았어도 셈
            if shiboken6.isValid(me):
                me.sent(num, err)
        self.win._run_bg(lambda: feedback.send(data, note, contact, head), done)

    def sent(self, num, err):
        if err is None:
            self.done_lb.setText(f"보냈어요. 고마워요! 접수 번호: {num}")
            self.btn_send.setText("보냄")
            return                                           # 같은 것을 또 보내지 않게 잠근 채로
        self._sending = False
        self.done_lb.setText("")
        self.err_lb.setText(str(err) if isinstance(err, feedback.SendError) else f"보내지 못했어요: {err}")
        self.btn_save.show()
        for w in (self.btn_send, self.note, self.contact, self.chk_eq):
            w.setEnabled(True)
