"""그래프 캡처(png/jpg) → 측정치 창: 자동으로 축·선 색을 찾고, 원본 위에 겹쳐 보여 준 뒤 txt 로 만듦."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QImage, QPixmap, QPainter, QPen, QColor
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QComboBox, QRadioButton,
                               QButtonGroup, QMessageBox, QInputDialog)

from ..core import digitize as dg
from ..core import paths
from ..core.profile import safe_filename
from .common import hint
from . import theme

CAUTION = dg.CAUTION
VIEW_W, VIEW_H = 900, 520


def qimage_to_array(img: QImage) -> np.ndarray:
    img = img.convertToFormat(QImage.Format.Format_RGB888)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    a = np.frombuffer(img.constBits(), np.uint8, count=bpl * h).reshape(h, bpl)[:, :w * 3]
    return a.reshape(h, w, 3).copy()


class _View(QLabel):
    """원본 이미지 + 추출한 선. 축 직접 맞추기 중이면 클릭 좌표(이미지 기준)를 넘김."""
    def __init__(self, on_click, parent=None):
        super().__init__(parent)
        self.on_click = on_click
        self.scale = 1.0
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)

    def mousePressEvent(self, ev):
        p = ev.position()
        self.on_click(p.x() / self.scale, p.y() / self.scale)


class CaptureDialog(QDialog):
    def __init__(self, parent, path: str, mode: str = "meas"):
        super().__init__(parent)
        self.path = Path(path)
        self.mode = mode
        self.setWindowTitle(f"그래프 캡처 읽기 — {self.path.name}")
        self.result_files: list[Path] | None = None
        self.qimg = QImage(str(self.path))
        if self.qimg.isNull():
            raise ValueError("이미지를 열 수 없어요")
        self.img = qimage_to_array(self.qimg)
        self.axes: dg.Axes | None = None
        self.cands: list[dg.Candidate] = []
        self.curves: list[dg.Curve] = []
        self._anchors: list[tuple[float, float]] | None = None    # 축 직접 맞추기 중

        lay = QVBoxLayout(self)
        warn = QLabel("⚠ " + CAUTION)
        warn.setWordWrap(True)
        warn.setStyleSheet(f"color: {theme.ORANGE}; font-weight: 600;")
        lay.addWidget(warn)
        self.view = _View(self._on_view_click)
        lay.addWidget(self.view, 1)

        row = QHBoxLayout()
        row.addWidget(QLabel("선:"))
        self.cand_row = QHBoxLayout()
        row.addLayout(self.cand_row)
        row.addSpacing(16)
        row.addWidget(QLabel("가로 격자 한 칸"))
        self.step_cb = QComboBox()
        for s in dg.DB_STEPS:
            self.step_cb.addItem(f"{s:g} dB", s)
        self.step_cb.setCurrentIndex(list(dg.DB_STEPS).index(dg.DB_STEP_DEFAULT))
        self.step_cb.setToolTip("그래프 왼쪽 dB 숫자를 보고, 가로 격자선 한 칸이 몇 dB 인지 골라 주세요 "
                                "(숫자가 두 칸마다 붙은 그래프도 있어요). 처음엔 그래프 전체 범위로 추정한 값이에요.")
        row.addWidget(self.step_cb)
        row.addStretch(1)
        self.btn_manual = QPushButton("축 직접 맞추기")
        self.btn_manual.setToolTip("주파수 축을 잘못 읽었으면: 세로 격자선 두 개를 클릭하고 주파수를 고르세요 "
                                   "(가장 가까운 격자선에 붙어서 조금 빗나가도 괜찮아요).")
        row.addWidget(self.btn_manual)
        lay.addLayout(row)
        self.status_lb = hint("")
        lay.addWidget(self.status_lb)
        self.note_lb = QLabel("")
        self.note_lb.setWordWrap(True)
        self.note_lb.setStyleSheet(f"color: {theme.ORANGE};")
        lay.addWidget(self.note_lb)
        lay.addWidget(hint("점선(어두운 그래프는 흰색, 밝은 그래프는 검은색) = 읽어 낸 선. 원래 선과 겹쳐 있는지 확인하고 불러오세요. 왼쪽 초록 눈금 = 찾은 가로 격자선. "
                           "dB 칸 크기를 잘못 고르면 모양은 겹쳐 보여도 높낮이가 커지거나 작아져요."))
        bot = QHBoxLayout()
        bot.addStretch(1)
        self.btn_ok = QPushButton("불러오기")
        theme.role(self.btn_ok, "primary")
        self.btn_cancel = QPushButton("취소")
        bot.addWidget(self.btn_ok)
        bot.addWidget(self.btn_cancel)
        lay.addLayout(bot)

        self.step_cb.currentIndexChanged.connect(lambda _: self._retrace())
        self.btn_manual.clicked.connect(self._start_manual)
        self.btn_ok.clicked.connect(self._accept)
        self.btn_cancel.clicked.connect(self.reject)
        self.cand_chks: list[QRadioButton] = []
        self.cand_group = QButtonGroup(self)               # 선은 하나만
        self.cand_group.setExclusive(True)

        try:
            self.axes = dg.detect_axes(self.img)
            self._set_step(dg.guess_db_step(self.axes))
        except dg.DigitizeError as e:
            self.status_lb.setText(f"자동으로 축을 못 찾았어요: {e}. '축 직접 맞추기'로 맞추거나, 격자선이 보이게 다시 캡처해 주세요.")
        self._after_axes()

    def _set_step(self, step: float):
        i = self.step_cb.findData(step)
        if i >= 0 and i != self.step_cb.currentIndex():
            self.step_cb.blockSignals(True)
            self.step_cb.setCurrentIndex(i)
            self.step_cb.blockSignals(False)

    # ---------- 축 ----------
    def _after_axes(self):
        for c in self.cand_chks:
            self.cand_group.removeButton(c)
            c.setParent(None)
        self.cand_chks = []
        self.cands = []
        if self.axes is not None:
            try:
                self.cands = dg.candidates(self.img, self.axes)
            except Exception:  # noqa: BLE001
                self.cands = []
            for i, cd in enumerate(self.cands[:6]):
                r, g, b = cd.rgb
                chk = QRadioButton(f"■ {cd.name or f'선 {i + 1}'}")
                chk.setStyleSheet(f"color: rgb({r},{g},{b}); font-weight: 700;")
                chk.setChecked(i == 0)                       # 그래프 폭에 가장 넓게 걸친 선
                chk.toggled.connect(lambda on: on and self._retrace())
                self.cand_group.addButton(chk)
                self.cand_row.addWidget(chk)
                self.cand_chks.append(chk)
        self._retrace()

    def _start_manual(self):
        self._anchors = []
        self.status_lb.setText("세로 격자선 하나를 클릭하세요 (1/2) — 낮은 주파수 쪽부터")

    def _on_view_click(self, x: float, y: float):
        if self._anchors is None:
            return
        xs, _ = dg.find_lines(self.img)
        sx = dg.snap(x, xs)
        items = [f"{f:g}" for f in dg.GRID_FREQS]
        txt, ok = QInputDialog.getItem(self, "주파수", "이 격자선의 주파수 (Hz)", items, 0, False)
        if not ok:
            self._anchors = None
            self._retrace()
            return
        self._anchors.append((sx, float(txt)))
        if len(self._anchors) < 2:
            self.status_lb.setText("세로 격자선 하나를 더 클릭하세요 (2/2) — 멀리 떨어진 선일수록 정확해요")
            return
        try:
            self.axes = dg.axes_from_anchors(self.img, self._anchors)
            self._set_step(dg.guess_db_step(self.axes))
        except dg.DigitizeError as e:
            QMessageBox.warning(self, "축 맞추기", str(e))
        self._anchors = None
        self._after_axes()

    # ---------- 선 ----------
    def selected(self) -> list[dg.Candidate]:
        return [cd for cd, chk in zip(self.cands, self.cand_chks) if chk.isChecked()]

    def _retrace(self):
        self.curves = []
        notes = []
        sel = self.selected()
        if self.axes is not None:
            step = float(self.step_cb.currentData() or dg.DB_STEP_DEFAULT)
            for cd in sel:
                others = dg.occluders(self.cands, cd)
                try:
                    cv = dg.trace(self.img, self.axes, cd.rgb, db_step=step, others=others)
                except dg.DigitizeError as e:
                    notes.append(f"{cd.name or '선'}: {e}")
                    continue
                self.curves.append(cv)
                notes += cv.warnings
            lo, hi = self.axes.f_range
            how = "직접 맞춤" if self.axes.matched <= 2 else f"격자선 {self.axes.matched}개가 로그 축과 맞음"
            self.status_lb.setText(f"주파수 축 {lo:.0f}Hz ~ {hi / 1000:.1f}kHz ({how}) · "
                                   f"가로 격자 {len(self.axes.y_lines)}줄 · 선 후보 {len(self.cands)}개")
            if not self.cands:
                notes.append("선 색을 찾지 못했어요 (회색 선은 격자와 구분이 안 돼요).")
        self.note_lb.setText("\n".join("⚠ " + n for n in notes))
        self.btn_ok.setEnabled(bool(self.curves))
        self._draw()

    def _draw(self):
        pm = QPixmap.fromImage(self.qimg)
        s = min(1.0, VIEW_W / max(1, pm.width()), VIEW_H / max(1, pm.height()))
        self.view.scale = s
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.axes is not None:
            x0, y0, x1, y1 = self.axes.box
            p.setPen(QPen(QColor(0, 160, 0, 140), 1, Qt.PenStyle.DotLine))
            p.drawRect(x0, y0, x1 - x0, y1 - y0)
            p.setPen(QPen(QColor(0, 220, 0), max(1.0, 1.5 / s)))
            for y in self.axes.y_lines:                     # 찾은 가로 격자선 = 왼쪽 초록 눈금
                p.drawLine(QPointF(0, y), QPointF(14 / s, y))
        ink = QColor("white") if dg.background(self.img).mean() < 128 else QColor("black")
        for cv in self.curves:
            pen = QPen(ink, max(1.0, 1.2 / s), Qt.PenStyle.DashLine)
            p.setPen(pen)
            pts = [QPointF(float(x), float(y)) for x, y in zip(cv.xs[::2], cv.ys[::2])]
            for a, b in zip(pts, pts[1:]):
                p.drawLine(a, b)
        p.end()
        if s < 1.0:
            pm = pm.scaledToWidth(int(pm.width() * s), Qt.TransformationMode.SmoothTransformation)
        self.view.setPixmap(pm)

    def _accept(self):
        if not self.curves:
            return
        out = paths.user_dir() / "captures"
        out.mkdir(parents=True, exist_ok=True)
        stem = safe_filename(self.path.stem)
        files = []
        for i, cv in enumerate(self.curves):
            name = stem if len(self.curves) == 1 else f"{stem} {i + 1}"
            p = out / f"{name}.txt"
            p.write_text(dg.curve_text(cv, self.path.name), encoding="utf-8")
            files.append(p)
        self.result_files = files
        self.accept()


def read_capture(parent, path: str, mode: str = "meas") -> list[Path] | None:
    """창을 띄워 캡처를 읽음 → 만든 txt 경로들, 취소하면 None."""
    try:
        dlg = CaptureDialog(parent, path, mode)
    except Exception as e:  # noqa: BLE001
        QMessageBox.warning(parent, "캡처 읽기", f"{Path(path).name}\n{e}")
        return None
    dlg.exec()
    return dlg.result_files
