"""
'AI EQ' 창 (빠른 칸): 말로 부탁 → 제안(필터 · 까닭) → 그래프로 미리 보기 → 적용하면 'AI EQ' PEQ 블록.
API 를 안 연결했으면 '복사하기'로 다른 AI 채팅에 붙여 넣고, 답을 '답 붙여넣기'로 가져옴.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QFileDialog, QFrame, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout

from ..core import ai_eq, chains, llm
from ..core.fr import GRID
from . import theme
from .common import plain, Card, FRPlot, button_row, hint, muted_label, status_label, toast
from .theme import role

EXAMPLES = ("보컬을 앞으로", "치찰음 줄이기", "저음을 단단하게", "따뜻하게", "더 선명하게")


def find_block(chain: chains.Chain | None) -> chains.Block | None:
    """이 장치의 AI EQ 블록 (꺼져 있어도)."""
    return next((b for b in chains.leaves(chain.blocks) if b.kind == "peq" and b.params.get("ai")), None) if chain is not None else None


class PasteDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("AI 의 답 붙여넣기")
        self.resize(560, 420)
        self.proposal: ai_eq.Proposal | None = None
        lay = QVBoxLayout(self)
        lay.addWidget(hint("AI 채팅이 준 답을 통째로 붙여 넣으세요. 앞뒤에 다른 말이 있어도 되고, EqualizerAPO 필터 줄도 읽어요."))
        self.edit = QPlainTextEdit()
        lay.addWidget(self.edit, 1)
        self.err_lb = status_label(theme.RED, bold=False)
        lay.addWidget(self.err_lb)
        ok, no = QPushButton("가져오기"), QPushButton("취소")
        role(ok, "primary")
        ok.clicked.connect(self.take)
        no.clicked.connect(self.reject)
        lay.addLayout(button_row(None, no, ok))

    def take(self):
        try:
            self.proposal = ai_eq.parse(self.edit.toPlainText())
        except ValueError as e:
            self.err_lb.setText(str(e))
            return
        self.accept()


class AiEqDialog(QDialog):
    def __init__(self, win, parent=None):
        super().__init__(parent or win)
        self.win = win
        self.setWindowTitle("AI EQ")
        self.resize(860, 760)
        self.proposal: ai_eq.Proposal | None = None
        self._asked: list[str] = []                      # 이 제안까지 부탁한 말
        self._sent = ""                                  # 복사해서 보낸 부탁
        self._waiting = False
        self._closed = False
        lay = QVBoxLayout(self)
        lay.setSpacing(theme.SP3)

        c = Card("어떻게 바꿀까요?", help_text="AI 는 소리를 직접 듣지 못하고 곡선과 말만 보고 정해요. 기기 보정은 Auto EQ 가 맡고, "
                                               "여기는 취향을 더하는 곳이에요.\n\n보내는 것: 기기 이름 · 측정과 타겟 곡선 · 지금 걸린 EQ · 부탁한 말. "
                                               "음악 소리는 보내지 않아요.")
        self.where_lb = muted_label("")
        c.body.addWidget(self.where_lb)
        self.ask_ed = QLineEdit()
        self.ask_ed.setMaxLength(600)
        self.ask_ed.setPlaceholderText("예: 보컬을 조금 앞으로, 저음은 그대로")
        self.btn_ask = QPushButton("제안 받기")
        role(self.btn_ask, "primary")
        row = button_row(self.ask_ed, self.btn_ask, stretch=False)
        row.setStretch(0, 1)
        c.body.addLayout(row)
        chips = []
        for t in EXAMPLES:
            b = QPushButton(t)
            b.setObjectName("cardBtn")
            role(b, "ghost")
            b.setAutoDefault(False)
            b.clicked.connect(lambda _c=False, t=t: (self.ask_ed.setText(t), self.ask_ed.setFocus()))
            chips.append(b)
        c.body.addLayout(button_row(*chips))
        self.llm_lb = hint("")
        self.llm_lb.setWordWrap(False)
        self.btn_settings = QPushButton("AI 설정…")
        self.btn_settings.setObjectName("cardBtn")
        role(self.btn_settings, "ghost")
        c.body.addLayout(button_row(self.llm_lb, None, self.btn_settings))
        lay.addWidget(c)

        g = Card("미리 보기")
        self.plot = FRPlot(y_range=(-15, 15))
        self.plot.setMinimumHeight(170)
        g.body.addWidget(self.plot, 1)
        self.sum_lb = plain(QLabel(""))
        self.sum_lb.setWordWrap(True)
        self.sum_lb.setTextFormat(Qt.TextFormat.PlainText)
        g.body.addWidget(self.sum_lb)
        self.rows_lb = plain(QLabel(""))
        self.rows_lb.setWordWrap(True)
        self.rows_lb.setTextFormat(Qt.TextFormat.PlainText)
        role(self.rows_lb, "hint")
        self.rows_lb.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.rows_area = QScrollArea()                   # 필터가 많아도 창이 길어지지 않게
        self.rows_area.setWidgetResizable(True)
        self.rows_area.setFrameShape(QFrame.Shape.NoFrame)
        self.rows_area.setWidget(self.rows_lb)
        g.body.addWidget(self.rows_area)
        self.note_lb = status_label(theme.ORANGE, bold=False)
        self.err_lb = status_label(theme.RED, bold=False)
        for lb in (self.note_lb, self.err_lb):
            lb.setTextFormat(Qt.TextFormat.PlainText)
            g.body.addWidget(lb)
        self.btn_apply = QPushButton("적용")
        role(self.btn_apply, "primary")
        self.btn_ab = QPushButton("원래 소리와 비교")
        self.btn_ab.setCheckable(True)
        role(self.btn_ab, "soft")
        self.btn_ab.setToolTip("켜 두는 동안 AI EQ 만 빼고 같은 크기로 들려줘요 (커진 걸 좋아진 걸로 착각하지 않게)")
        self.btn_remove = QPushButton("AI EQ 빼기")
        role(self.btn_remove, "ghost")
        g.body.addLayout(button_row(self.btn_apply, self.btn_ab, self.btn_remove))
        lay.addWidget(g, 1)

        x = Card("API 없이 쓰기", "부탁할 말을 위에 적고 복사해서, 쓰던 AI 채팅(ChatGPT · Claude · Gemini 등)에 붙여 넣으세요. 받은 답은 '답 붙여넣기'로 가져와요.")
        self.btn_copy, self.btn_save, self.btn_paste = QPushButton("복사하기"), QPushButton("파일로 저장…"), QPushButton("답 붙여넣기…")
        for b in (self.btn_copy, self.btn_paste):
            role(b, "soft")
        role(self.btn_save, "ghost")
        close = QPushButton("닫기")
        x.body.addLayout(button_row(self.btn_copy, self.btn_save, self.btn_paste, None, close))
        lay.addWidget(x)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)

        self.ask_ed.returnPressed.connect(self.request)
        self.btn_ask.clicked.connect(self.request)
        self.btn_settings.clicked.connect(self.open_settings)
        self.btn_apply.clicked.connect(self.apply)
        self.btn_ab.toggled.connect(self._compare)
        self.btn_remove.clicked.connect(self.remove)
        self.btn_copy.clicked.connect(self.copy)
        self.btn_save.clicked.connect(self.save)
        self.btn_paste.clicked.connect(self.paste)
        close.clicked.connect(self.close)
        self.finished.connect(lambda _r: self._end())
        self.refresh()

    # ---------- 지금 상태 ----------
    def chain(self) -> chains.Chain | None:
        return self.win._chain()

    def block(self) -> chains.Block | None:
        return find_block(self.chain())

    def _current(self) -> list[dict]:
        b = self.block()
        return [] if b is None else [{"type": f["type"], "fc": float(f["fc"]), "gain": float(f["gain"]), "q": float(f["q"])}
                                     for f in b.params.get("filters") or [] if f.get("on", True) and f.get("type") in ai_eq.Q_RANGE]

    def base_eq(self) -> np.ndarray:
        """AI EQ 를 뺀 지금 EQ (전체 프리앰프 빼고, 왼쪽 · 오른쪽 평균)."""
        c, b = self.chain(), self.block()
        s = chains.Setup.from_json(self.win.setup.to_json())
        s.enabled = True
        k = next(i for i, x in enumerate(self.win.setup.chains) if x is c)
        for x in chains.leaves(s.chains[k].blocks):
            if b is not None and x.id == b.id:
                x.enabled = False
        db = self.win.chain_db(s, s.chains[k])
        return (np.asarray(db["L"]) + np.asarray(db["R"])) / 2

    def context(self) -> ai_eq.Context:
        c, b, g = self.chain(), self.block(), self.win._graph_measurement(self.chain())
        mb = self.win._graph_meas_block(c)
        st = ((mb.params.get("ae") or {}).get("state") or {}) if mb is not None else {}
        main = self.win.setup.main_chain()
        live = [x for y in ([main] if c is main else [main, c]) if y.enabled for x in chains.leaves(y.blocks, True) if x is not b]
        return ai_eq.Context(
            device=str((mb.params["ae"].get("name") if mb is not None else "") or st.get("measurement_source") or ""),
            measured=None if g is None else np.asarray(g["meas"], float),
            target=None if g is None or g.get("target") is None else np.asarray(g["target"], float),
            target_name=str(g.get("label") or "") if g is not None else "", eq=self.base_eq(),
            blocks=[chains.KIND_NAMES.get(x.kind, "Auto EQ") if not x.params.get("profile") else "개인화" for x in live],
            current=self._current(), asked=list((b.params["ai"].get("asked") or []) if b is not None else []))

    def refresh(self):
        c, b, p = self.chain(), self.block(), self.proposal
        ready = llm.ready()
        self.where_lb.setText(f"걸리는 곳: {self.win._chain_title(c).lstrip('●◐○ ')}" if c is not None else "")
        self.llm_lb.setText(f"물어볼 AI: {llm.name()}" if ready else "AI 가 아직 연결 안 됐어요. 연결하거나, 아래 '복사하기'로 쓰세요.")
        self.btn_ask.setEnabled(ready and not self._busy() and c is not None)
        self.btn_ask.setText("생각하는 중…" if self._busy() else "더 바꾸기" if b is not None or p is not None else "제안 받기")
        shown = p.filters if p is not None else self._current()
        summary = p.summary if p is not None else (b.params["ai"].get("summary") or "") if b is not None else ""
        why = {} if p is not None or b is None else {(f["type"], f["fc"], f["gain"], f["q"]): f.get("why", "") for f in b.params["ai"].get("filters") or []}
        self.sum_lb.setText(summary or ("" if shown else "부탁을 적고 '제안 받기'를 누르면 여기에 바뀔 모습이 나와요."))
        lines = []
        for f in shown:
            w = f.get("why") or why.get((f["type"], f["fc"], f["gain"], f["q"]), "")
            lines.append("· " + ai_eq.filter_text(f).replace("PK ", "피크 ").replace("LSC ", "저음 셸프 ").replace("HSC ", "고음 셸프 ") + (f" — {w}" if w else ""))
        self.rows_lb.setText("\n".join(lines))
        self.rows_area.setVisible(bool(lines))
        self.rows_area.setFixedHeight(min(92, self.rows_lb.heightForWidth(max(300, self.width() - 80)) + 4))
        self.note_lb.setText(" · ".join(p.notes) if p is not None else "")
        self.btn_apply.setEnabled(p is not None and bool(p.filters))
        self.btn_apply.setText("적용" if p is not None or b is None else "적용됨")
        self.btn_ab.setEnabled(b is not None and b.enabled and p is None)
        self.btn_remove.setEnabled(b is not None)
        self._draw(shown)

    def _draw(self, filters: list[dict]):
        base = self.base_eq()
        g = self.win._graph_measurement(self.chain())
        new = base + ai_eq.response(filters) if filters else None
        add = np.zeros_like(base)
        if g is not None:
            add = np.asarray(g["meas"], float)
            add = add - float(np.interp(np.log(1000), np.log(GRID), add))
        t = None if g is None or g.get("target") is None else np.asarray(g["target"], float)
        if t is not None:
            t = t - float(np.interp(np.log(1000), np.log(GRID), t))
            add = add - float(np.interp(np.log(1000), np.log(GRID), base))      # 타겟과 1 kHz 에서 맞춤
        self.plot.set_curve("target", t, theme.GRAY_CURVE, 1.2, dash=True, name="타겟" if t is not None else None)
        self.plot.set_curve("now", base + add, theme.INK, 1.4, name="AI EQ 없이")
        self.plot.set_curve("new", None if new is None else new + add, theme.ACCENT, 2.2, name="AI EQ 걸면" if new is not None else None)

    # ---------- 물어보기 ----------
    def _busy(self) -> bool:
        return self._waiting

    def request(self):
        ask = self.ask_ed.text().strip()
        if not ask or self._busy() or not llm.ready() or self.chain() is None:
            if not ask:
                self.ask_ed.setFocus()
            return
        ctx = self._pending_context()
        self.err_lb.setText("")
        self._waiting = True
        self.refresh()

        def done(p, err):
            self._waiting = False
            if self._closed:
                return
            if err is not None:
                self.err_lb.setText(str(err))
            else:
                self._take(p, ask)
            self.refresh()
        self.win._run_bg(lambda: ai_eq.propose(ctx, ask), done)

    def _pending_context(self) -> ai_eq.Context:
        """아직 적용 안 한 제안이 있으면 거기서 이어서."""
        ctx = self.context()
        if self.proposal is not None:
            ctx.current = [dict(f) for f in self.proposal.filters]
            ctx.asked = list(self._asked)
        return ctx

    def _take(self, p: ai_eq.Proposal, ask: str):
        if not p.filters:                                # EQ 로 못 하는 부탁 등: 지금 것은 그대로 두고 까닭만
            self.err_lb.setText(p.summary or "바꿀 게 없다고 해요.")
            return
        self._end_compare()
        self._asked = [a for a in self._pending_context().asked + [ask] if a][-8:]
        self.proposal = p
        self.ask_ed.clear()

    # ---------- 적용 ----------
    def apply(self):
        p, c = self.proposal, self.chain()
        if p is None or not p.filters or c is None:
            return
        self._end_compare()
        filters = [chains.new_filter(type=f["type"], fc=f["fc"], gain=f["gain"], q=f["q"]) for f in p.filters]
        info = {"asked": self._asked, "summary": p.summary, "filters": p.filters}
        b = self.block()
        if b is None:
            b = chains.Block.new("peq", title="AI EQ", filters=filters, ai=info)
            c.blocks.append(b)
            chains.settle_dsp(c)
        else:
            b.params.update(filters=filters, ai=info)
            b.enabled = True
        self.proposal = None
        self.win.block_list_changed(b, "AI EQ 를 적용했어요")
        self.refresh()

    def remove(self):
        c, b = self.chain(), self.block()
        if b is None:
            return
        self._end_compare()
        chains.find_parent(c, b)[0].remove(b)
        self.proposal = None
        self.win.block_list_changed(None, "AI EQ 를 뺐어요")
        self.refresh()

    def _compare(self, on: bool):
        b = self.block()
        self.win.setup.ai_ab = b.id if on and b is not None else ""
        self.win.apply(quiet=True)

    def _end_compare(self):
        if self.btn_ab.isChecked():
            self.btn_ab.setChecked(False)

    def _end(self):
        self._closed = True
        self._end_compare()

    # ---------- API 없이 ----------
    def text(self) -> str:
        return ai_eq.export_text(self._pending_context(), self.ask_ed.text().strip() or "(여기에 원하는 소리를 적으세요)")

    def copy(self):
        self._sent = self.ask_ed.text().strip()
        QGuiApplication.clipboard().setText(self.text())
        toast(self, "복사했어요 — AI 채팅에 붙여 넣으세요" if self._sent else "복사했어요 — 맨 아래에 원하는 소리를 적어서 보내세요")

    def save(self):
        path, _f = QFileDialog.getSaveFileName(self, "AI 에게 줄 글 저장", "AI_EQ_부탁.txt", "텍스트 (*.txt)")
        if not path:
            return
        self._sent = self.ask_ed.text().strip()
        try:
            Path(path).write_text(self.text(), "utf-8")
        except OSError as e:
            self.err_lb.setText(f"저장하지 못했어요: {e}")
            return
        toast(self, "저장했어요 — 파일을 AI 채팅에 올리세요")

    def paste(self):
        d = PasteDialog(self)
        if d.exec() and d.proposal is not None:
            self.err_lb.setText("")
            self._take(d.proposal, self._sent or self.ask_ed.text().strip())
            self._sent = ""
            self.refresh()
        d.deleteLater()

    def open_settings(self):
        self.win.open_ai_settings(self)
        self.refresh()
