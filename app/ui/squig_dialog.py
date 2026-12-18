"""
불러오기 창: 모든 Squiglink 사이트와 oratory1990(AutoEq) 측정에서 기기를 찾아 측정(L/R)을 바로 불러오거나, PC 의 파일을 고름.
mode = "meas" (보정할 기기의 측정) | "target" (다른 기기의 측정을 타겟으로 삼기, 또는 타겟 txt)
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLineEdit, QComboBox, QPushButton, QLabel,
                               QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView, QMessageBox,
                               QApplication, QFileDialog)

from ..core import paths
from ..core import squig
from ..core.digitize import CAUTION, is_image
from .common import plain, hint
from . import theme

_INDEX: squig.SquigIndex | None = None


def get_index() -> squig.SquigIndex:
    """앱이 켜져 있는 동안 하나만 (두 번째 열 때는 바로 검색됨)."""
    global _INDEX
    if _INDEX is None:
        _INDEX = squig.SquigIndex(squig.Cache(paths.user_dir() / "squiglink"))
    return _INDEX


KIND_NAMES = {"IEM": "이어폰", "HP": "헤드폰"}
MAX_ROWS = 300


class SquigDialog(QDialog):
    COLS = ["기기", "변형", "출처", "종류", "장비"]

    def __init__(self, parent, rig: str, kind: str | None, index: squig.SquigIndex | None = None, mode: str = "meas"):
        super().__init__(parent)
        self.mode = mode
        self.setWindowTitle("타겟 불러오기" if mode == "target" else "측정치 불러오기")
        self.resize(900, 600)
        self.rig, self.kind = rig, kind
        self.index = index or get_index()
        # (파일 경로들, SquigPhone) — PC 에서 고른 파일이면 SquigPhone 자리가 None
        self.result: tuple[list, squig.SquigPhone | None] | None = None
        self._shown: list[squig.SquigPhone] = []
        self._seen_version = -1
        self.read_capture = _read_capture                # 테스트에서 바꿔 끼울 수 있게

        lay = QVBoxLayout(self)
        kn = KIND_NAMES.get(kind, kind)
        if mode == "target":
            top = (f"다른 기기의 측정을 타겟으로 삼을 수 있어요 (L/R 평균). 지금 설정: 장비 {rig} · {kn}. "
                   f"{rig} 장비로 잰 {kn} 측정을 골라야 비교가 맞아요 — 다른 종류이거나 장비가 다르거나 "
                   "표시가 없는 측정은 주황색으로 보여요. 갖고 있는 타겟(txt/csv)나 그래프 캡처(png/jpg)는 아래 'PC에서 파일 선택'으로 넣어요.")
        else:
            top = ((f"쓰는 {kn}의 측정을 고르세요 (모든 Squiglink 사이트 · oratory1990). " if kind else
                    "쓰는 기기의 측정을 고르세요 (모든 Squiglink 사이트 · oratory1990). 타겟은 불러온 다음에 정해요. ")
                   + "장비가 적힌 측정(5128 · GRAS)은 타겟도 그 장비 것으로 맞춰 줘요. "
                   + ("종류가 다르거나 " if kind else "") + "장비 표시가 없는 측정은 주황색으로 보여요. ") + (
                   "갖고 있는 측정 파일(txt/csv)이나 그래프 캡처(png/jpg)는 아래 'PC에서 파일 선택'으로 넣어요 "
                   "(L/R 같이 선택하면 평균).")
        lay.addWidget(hint(top + " 캡처는 " + CAUTION))
        row = QHBoxLayout()
        self.search_ed = QLineEdit()
        self.search_ed.setPlaceholderText("기기 이름 (예: blessing 3) 또는 Squiglink 공유 링크")
        self.search_ed.setClearButtonEnabled(True)
        row.addWidget(self.search_ed, 1)
        self.kind_cb = QComboBox()
        for label, v in (("모든 종류", None), ("이어폰", "IEM"), ("헤드폰", "HP")):
            self.kind_cb.addItem(label, v)
        row.addWidget(self.kind_cb)
        self.rig_cb = QComboBox()
        for label, v in (("모든 장비", None), ("5128", "5128"), ("GRAS", "GRAS"), ("장비 표시 없음", "none")):
            self.rig_cb.addItem(label, v)
        row.addWidget(self.rig_cb)
        self.btn_reload = QPushButton("목록 새로 받기")
        self.btn_reload.setToolTip("사이트 목록과 기기 목록을 다시 받아요 (평소엔 하루 동안 저장해 둔 걸 써요).")
        row.addWidget(self.btn_reload)
        lay.addLayout(row)
        self.status_lb = hint("")
        lay.addWidget(self.status_lb)

        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(self.COLS)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setWordWrap(False)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        hh = self.table.horizontalHeader()
        # 기기 = 남는 폭 전부, 나머지는 고정 폭 (변형 이름이 아주 긴 측정이 있어서 내용 맞춤을 쓰면 표가 옆으로 밀림)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c, w in ((1, 170), (2, 230), (3, 70), (4, 80)):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.Interactive)
            hh.resizeSection(c, w)
        lay.addWidget(self.table, 1)

        self.note_lb = plain(QLabel(""))
        self.note_lb.setWordWrap(True)
        self.note_lb.setStyleSheet(f"color: {theme.ORANGE}; font-weight: 600;")
        lay.addWidget(self.note_lb)
        bot = QHBoxLayout()
        bot.addWidget(hint("측정은 각 사이트 운영자와 oratory1990 의 자료예요 (oratory1990 은 AutoEq 저장소에서 받아요). 개인 보정용으로만 쓰세요."), 1)
        self.btn_local = QPushButton("PC에서 파일 선택…")
        self.btn_local.setToolTip("측정(txt/csv) 또는 그래프 캡처(png/jpg). 캡처는 x축(Hz)·y축(dB) 숫자와 격자선이 보이게 찍어 주세요.")
        self.btn_load = QPushButton("타겟으로 불러오기" if mode == "target" else "불러오기")
        theme.role(self.btn_load, "primary")
        self.btn_close = QPushButton("닫기")
        bot.addWidget(self.btn_local)
        bot.addWidget(self.btn_load)
        bot.addWidget(self.btn_close)
        lay.addLayout(bot)
        for b in (self.btn_reload, self.btn_local, self.btn_load, self.btn_close):
            b.setAutoDefault(False)                     # 검색 칸에서 Enter = 검색 (전엔 '목록 새로 받기'가 눌려 목록이 비었음)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self._search_timer.timeout.connect(self.run_search)
        self._poll = QTimer(self)
        self._poll.setInterval(300)
        self._poll.timeout.connect(self._on_poll)

        self.search_ed.textChanged.connect(lambda _: self._search_timer.start())
        self.search_ed.returnPressed.connect(self.run_search)
        self.kind_cb.currentIndexChanged.connect(lambda _: self.run_search())
        self.rig_cb.currentIndexChanged.connect(lambda _: self.run_search())
        self.btn_reload.clicked.connect(lambda: (self.index.start(force=True), self._on_poll()))
        self.table.itemSelectionChanged.connect(self._on_select)
        self.table.cellDoubleClicked.connect(lambda *_: self.load_selected())
        self.btn_load.clicked.connect(self.load_selected)
        self.btn_local.clicked.connect(self.load_local)
        self.btn_close.clicked.connect(self.reject)

        self.index.start()
        self._poll.start()
        self._on_poll()
        self._on_select()

    # ---------- 목록 / 검색 ----------
    def _on_poll(self):
        done, total, failed, finished = self.index.progress()
        n = len(self.index.phones())
        if not total and not finished:
            txt = "측정 목록을 받는 중…"
        elif finished:
            txt = f"{total}곳에서 측정 {n:,}개"
            if failed:
                txt += f" · {failed}곳은 못 불러옴"
        else:
            txt = f"기기 목록 받는 중… {done}/{total} (측정 {n:,}개, 받는 대로 검색돼요)"
        self.status_lb.setText(txt + self._result_suffix())
        if failed:
            self.status_lb.setToolTip("\n".join(f"{db.label if db else '사이트 목록'}: {e}"
                                                for db, e in self.index.failed[:20]))
        if self.index.version != self._seen_version:
            self._seen_version = self.index.version
            if self.search_ed.text().strip():
                self.run_search()
        if finished and self._poll.isActive() and self.index.version == self._seen_version:
            self._poll.stop()

    def _result_suffix(self) -> str:
        if not self.search_ed.text().strip():
            return ""
        n = len(self._shown)
        return f"  ·  결과 {n}개" + (f" (앞 {MAX_ROWS}개만)" if n >= MAX_ROWS else "")

    def run_search(self):
        q = self.search_ed.text().strip()
        phones = self.index.phones()
        kind, rig = self.kind_cb.currentData(), self.rig_cb.currentData()
        db, names = squig.parse_share(q, self.index.dbs) if q.startswith("http") else (None, [])
        if db is not None:
            want = {squig._norm(n) for n in names}
            res = [p for p in phones if p.db == db and (squig._norm(p.file) in want or squig._norm(p.name) in want)]
        else:
            res = squig.search(phones, q, MAX_ROWS, kind=kind, rig=rig, prefer=(self.rig, self.kind))
        self._fill(res)
        self._on_poll_text_only()

    def _on_poll_text_only(self):
        txt = self.status_lb.text().split("  ·  결과")[0]
        self.status_lb.setText(txt + self._result_suffix())

    def _fill(self, res: list[squig.SquigPhone]):
        self._shown = res
        self.table.setRowCount(len(res))
        warn = QColor(theme.ORANGE)
        for r, p in enumerate(res):
            bad = bool(self._notes(p.db))
            blocked = p.db.base_url in self.index.blocked
            site = p.db.label + ("  (직접 받기 막힘)" if blocked else "")
            vals = [p.title, p.variant, site, p.db.kind_label, p.db.rig_label]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                it.setToolTip(v if c != 2 else f"{v}\n{p.db.base_url}")
                if bad or blocked:
                    it.setForeground(warn)
                self.table.setItem(r, c, it)
        if res:
            self.table.selectRow(0)
        self._on_select()

    def selected(self) -> squig.SquigPhone | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        r = rows[0].row() if rows else self.table.currentRow()
        return self._shown[r] if 0 <= r < len(self._shown) else None

    def _notes(self, db: squig.SquigDB) -> list[str]:
        return squig.mismatch_notes(db, self.rig, self.kind, follow_rig=self.mode == "meas")

    def _on_select(self):
        p = self.selected()
        self.btn_load.setEnabled(p is not None)
        if p is None:
            self.note_lb.setText("")
            return
        notes = self._notes(p.db)
        if p.db.base_url in self.index.blocked:
            notes.append("이 사이트는 측정 파일을 직접 받는 걸 막아 뒀어요. 사이트에서 txt 를 받아 'PC에서 파일 선택'으로 넣어 주세요.")
        self.note_lb.setText("\n".join("⚠ " + n for n in notes))

    # ---------- 불러오기 ----------
    def load_selected(self):
        p = self.selected()
        if p is None:
            return
        notes = self._notes(p.db)
        if notes:
            r = QMessageBox.question(self, "주의", "\n\n".join(notes) + "\n\n그래도 불러올까요?")
            if r != QMessageBox.StandardButton.Yes:
                return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            files = squig.download(p, self.index.cache)
        except squig.DownloadBlocked as e:
            QApplication.restoreOverrideCursor()
            self.index.mark_blocked(p.db)
            self.run_search()
            QMessageBox.warning(self, "받기 막힘", f"{e}\n\n사이트에서 측정 txt 를 받아 'PC에서 파일 선택'으로 넣어 주세요.")
            return
        except Exception as e:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "받기 실패", f"{p.title} ({p.db.label})\n{e}")
            return
        QApplication.restoreOverrideCursor()
        self.result = (files, p)
        self.accept()

    def load_local(self):
        if self.mode == "target":
            files, _ = QFileDialog.getOpenFileNames(self, "타겟 txt 또는 그래프 캡처 선택", "",
                                                    "타겟 (*.txt *.csv *.png *.jpg *.jpeg);;모든 파일 (*)")
        else:
            files, _ = QFileDialog.getOpenFileNames(self, "측정치 txt 또는 그래프 캡처 선택 (L/R 같이 선택 가능)", "",
                                                    "측정치 (*.txt *.csv *.png *.jpg *.jpeg);;모든 파일 (*)")
        if not files:
            return
        out = []
        for f in files:
            if is_image(f):
                got = self.read_capture(self, f, self.mode)   # 캡처 → txt (취소하면 전체 취소)
                if not got:
                    return
                out += [str(p) for p in got]
            else:
                out.append(f)
        self.result = (out, None)
        self.accept()

    def done(self, r):
        self._poll.stop()
        super().done(r)


def _read_capture(parent, path, mode):
    from .capture_dialog import read_capture            # 쓸 때만 (이미지 처리 Qt 모듈)
    return read_capture(parent, path, mode)


def pick_squig_measurement(parent, rig: str, kind: str | None, mode: str = "meas"):
    """창을 띄워 고르게 함 → (파일 경로들, SquigPhone 또는 None(PC 파일)) 또는 None(취소)."""
    dlg = SquigDialog(parent, rig, kind, mode=mode)
    dlg.exec()
    if dlg.result is None:
        return None
    return (*dlg.result, dlg.kind_cb.currentData())     # 셋째 = 창에서 거른 종류 (사이트가 안 적어 둔 측정에 씀)
