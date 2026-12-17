"""설정 창의 'AI' 칸: 서비스 · API 키 · 모델 · 연결 확인, 가사에 쓰는 AI 켜고 끄기."""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QPushButton, QWidget

from ..core import llm
from . import theme
from .common import Card, button_row, hint, muted_label, status_label
from .theme import role

HELP = ("가사 번역과 AI EQ 에 써요. 직접 받은 API 키로 그 서비스에 바로 연결하고, 요금도 그 서비스의 내 계정에 나와요.\n\n"
        "키는 이 PC 의 내 Windows 계정으로만 풀 수 있게 암호화해서 따로 저장해요. 설정 파일 · 내보내기 · 로그에는 안 들어가요.\n\n"
        "보내는 것: 가사 번역 · 키네틱 테마 = 가사와 곡 제목 · 가수, AI EQ = 기기 이름 · 곡선 숫자 · 지금 EQ · 부탁한 말. 음악 소리는 보내지 않아요.\n\n"
        "Ollama 는 내 PC 에서 돌아가서 키가 필요 없고 아무것도 밖으로 안 나가요.")


class AiCard(Card):
    def __init__(self, parent=None):
        super().__init__("AI", help_text=HELP, parent=parent)
        self._loading = False
        self._gen = 0
        self.provider_cb = QComboBox()
        for pid, p in llm.PROVIDERS.items():
            self.provider_cb.addItem(p.label, pid)
        self.btn_page = QPushButton("키 받는 곳")
        role(self.btn_page, "ghost")
        self.body.addLayout(button_row(muted_label("서비스"), self.provider_cb, self.btn_page))
        self.url_row = QWidget()
        self.url_ed = QLineEdit()
        self.url_ed.setMinimumWidth(320)
        row = button_row(muted_label("주소"), self.url_ed)
        self.url_row.setLayout(row)
        self.body.addWidget(self.url_row)
        self.key_row = QWidget()
        self.key_ed = QLineEdit()
        self.key_ed.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_ed.setMinimumWidth(320)
        self.btn_forget = QPushButton("키 지우기")
        role(self.btn_forget, "ghost")
        self.key_row.setLayout(button_row(muted_label("API 키"), self.key_ed, self.btn_forget))
        self.body.addWidget(self.key_row)
        self.model_cb = QComboBox()
        self.model_cb.setEditable(True)
        self.model_cb.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.model_cb.setMinimumWidth(320)
        self.model_cb.lineEdit().setPlaceholderText("'연결 확인'을 누르면 목록이 나와요")
        self.btn_test = QPushButton("연결 확인")
        role(self.btn_test, "soft")
        self.body.addLayout(button_row(muted_label("모델"), self.model_cb, self.btn_test))
        self.ok_lb = status_label(theme.GREEN, bold=False)
        self.err_lb = status_label(theme.RED, bold=False)
        for lb in (self.ok_lb, self.err_lb):
            lb.setTextFormat(Qt.TextFormat.PlainText)
            self.body.addWidget(lb)
        d = llm.prefs()
        self.chk_tr = QCheckBox("가사 자동 번역 (외국 곡이 나올 때마다)")
        self.chk_tr.setToolTip("끄면 가사 탭의 '번역' 버튼을 누를 때만 번역해요. 한 번 번역한 곡은 저장돼서 다시 묻지 않아요.")
        self.chk_fix = QCheckBox("못 찾은 곡은 AI 로 제목을 정리해 다시 찾기")
        self.chk_look = QCheckBox("키네틱 타이포그래피 테마를 AI 가 고르기")
        self.chk_look.setToolTip("가사 탭에서 키네틱 타이포그래피를 켜고 볼 때, 가사를 읽고 어울리는 테마와 강조할 낱말을 골라요.\n곡마다 한 번만 묻고 저장해요. 끄면 표지 색과 빠르기로 골라요.")
        self.chk_look.setChecked(bool(d["auto_look"]))
        self.chk_tr.setChecked(bool(d["auto_tr"]))
        self.chk_fix.setChecked(bool(d["fix_query"]))
        self.body.addLayout(button_row(self.chk_tr, self.chk_fix))
        self.body.addLayout(button_row(self.chk_look))
        self.body.addWidget(hint("API 키가 없어도 AI EQ 는 '복사하기'로 쓰던 AI 채팅에 붙여 넣어 쓸 수 있어요."))

        self.provider_cb.setCurrentIndex(max(0, self.provider_cb.findData(d["provider"])))
        self.provider_cb.activated.connect(lambda _i: self._pick())
        self.btn_page.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(llm.PROVIDERS[self.pid()].key_page)))
        self.url_ed.editingFinished.connect(self.save)
        self.key_ed.editingFinished.connect(self.save)
        self.model_cb.activated.connect(lambda _i: self.save())
        self.model_cb.lineEdit().editingFinished.connect(self.save)
        self.btn_forget.clicked.connect(self._forget)
        self.btn_test.clicked.connect(self.check)
        self.chk_tr.toggled.connect(lambda on: llm.put(auto_tr=bool(on)))
        self.chk_look.toggled.connect(lambda on: llm.put(auto_look=bool(on)))
        self.chk_fix.toggled.connect(lambda on: llm.put(fix_query=bool(on)))
        self._timer = QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(lambda: self._poll())
        self._box: dict = {}
        self.show_provider()

    def pid(self) -> str:
        return self.provider_cb.currentData()

    def _pick(self):
        llm.put(provider=self.pid())
        llm.connect()
        self._stop()
        self.show_provider()

    def show_provider(self):
        pid = self.pid()
        p = llm.PROVIDERS[pid]
        self._loading = True
        self.url_row.setVisible(p.url_editable)
        self.url_ed.setText(llm.url_of(pid))
        self.key_row.setVisible(pid != "ollama")
        self.btn_page.setText("Ollama 받는 곳" if pid == "ollama" else "키 받는 곳")
        self.model_cb.clear()
        self.model_cb.setEditText(llm.model_of(pid))
        self._show_key()
        self.ok_lb.setText("")
        self.err_lb.setText("")
        self._loading = False

    def _show_key(self):
        has = bool(llm.key_of(self.pid()))
        self.key_ed.clear()                              # 저장한 키는 화면에 다시 안 보여 줌
        self.key_ed.setPlaceholderText("저장돼 있어요 (바꾸려면 새 키를 붙여 넣으세요)" if has else "여기에 붙여 넣으세요")
        self.btn_forget.setVisible(has)

    def save(self):
        if self._loading:
            return
        pid = self.pid()
        key = self.key_ed.text().strip()
        if key:
            if not llm.set_key(pid, key):
                self.err_lb.setText("키를 파일에 저장하지 못해서, 앱을 끄면 지워져요.")
            self._show_key()
        if llm.PROVIDERS[pid].url_editable and self.url_ed.text().strip() != llm.url_of(pid):
            llm.set_url(pid, self.url_ed.text())
        if self.model_cb.currentText().strip() != llm.model_of(pid):
            llm.set_model(pid, self.model_cb.currentText())
        llm.connect()

    def _forget(self):
        llm.set_key(self.pid(), "")
        llm.connect()
        self.show_provider()

    # ---------- 연결 확인 ----------
    def _stop(self):
        self._gen += 1
        self._timer.stop()
        self.btn_test.setEnabled(True)
        self.btn_test.setText("연결 확인")

    def check(self):
        """모델 목록을 받고, 모델이 정해져 있으면 짧게 물어봄."""
        self.save()
        pid = self.pid()
        self.ok_lb.setText("")
        self.err_lb.setText("")
        if llm.missing(pid).startswith("API"):
            self.err_lb.setText(llm.missing(pid))
            return
        box = self._box = {}
        model = llm.model_of(pid)

        def work():
            try:
                box["models"] = llm.list_models(pid)
            except llm.LLMError as e:
                box["err"] = str(e)
                if e.status in (401, 403) or not model:
                    box["done"] = True
                    return
            except Exception as e:  # noqa: BLE001
                box["err"] = str(e)
            if model:
                try:
                    llm.test()
                    box["ok"] = True
                except Exception as e:  # noqa: BLE001
                    box["err"] = str(e)
            box["done"] = True
        self._gen += 1
        self.btn_test.setEnabled(False)
        self.btn_test.setText("확인 중…")
        threading.Thread(target=work, daemon=True).start()
        self._timer.start()

    def _poll(self):
        box = self._box
        if not box.get("done"):
            return
        self._stop()
        models = box.get("models") or []
        if models:
            cur = self.model_cb.currentText()
            self._loading = True
            self.model_cb.clear()
            self.model_cb.addItems(models)
            self.model_cb.setCurrentIndex(self.model_cb.findText(cur))
            self.model_cb.setEditText(cur)
            self._loading = False
        if box.get("ok"):
            self.ok_lb.setText(f"연결됐어요 — {llm.name()}")
        elif models and not llm.model_of(self.pid()):
            self.ok_lb.setText(f"키가 맞아요. 모델 {len(models)}개 중에서 하나를 고르고 다시 '연결 확인'을 눌러 주세요.")
            self.model_cb.showPopup()
        else:
            self.err_lb.setText(box.get("err") or "쓸 수 있는 모델이 없어요.")
