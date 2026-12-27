"""
'모드' 탭: 무엇을 켜고 끌지(블록 · DSP · 스템EQ)를 이름 붙여 저장해 두고, 큰 카드에서 하나를 골라 바꿈. 모든 장치의 모드가 한 화면에 있고,
카드마다 어느 장치의 것인지 고름 (지금 듣는 장치의 것이 맨 앞).

모드에는 켜짐/꺼짐과 DSP 탭의 값이 있고, 블록 · 스템EQ 의 값은 모든 모드가 같이 씀 (chains.Mode). 카드 ⋯ 메뉴의 '지금 상태 저장'을 눌러야 저장됨.
켜진 카드를 다시 누르면 저장 안 한 것이 있을 때는 저장해 둔 상태로, 없으면 모드를 끔 (소리는 그대로).
카드의 곡선은 그 모드를 켰을 때의 EQ — 켜지 않은 모드도 따로 계산함 (chains.mode_curve, 실제 설정은 안 건드림).
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu,
                               QMessageBox, QPushButton, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ..core import auto_mode, chains, paths, shortcut, ui_prefs, vital
from ..core.fr import GRID
from . import theme
from .common import Card, ElideLabel, StatusLine, button_row, heading, help_icon, hint, muted_label, plain_tip, section
from .dsp_page import TITLES
from .theme import role

HELP = ("지금 켜진 블록 · DSP · 스템EQ 를 모드로 저장해 두고 한 번에 바꿔요. 한 장치에서 모드는 하나만 켜져요.\n\n"
        "•  모드를 켠 채로 켜고 끈 것, 'DSP' 탭에서 바꾼 값은 바로 들리지만 저장은 안 돼요. 카드 오른쪽 위 ⋯ 메뉴의 '지금 상태 저장'을 눌러야 그 모드에 남아요.\n"
        "•  저장 안 한 채로 카드를 누르거나 다른 모드로 바꾸면 저장해 둔 상태로 돌아가요 (Ctrl+Z 로 되돌리기).\n"
        "•  켜진 카드를 한 번 더 누르면 모드가 꺼져요. 소리는 그대로예요.\n"
        "•  켜고 끈 것과 'DSP' 탭의 값은 모드마다 따로예요. EQ 같은 블록과 스템EQ 의 값은 같은 장치의 모드끼리 같이 써요.\n"
        "•  새로 넣은 블록은 저장한 모드에서만 켜져요. 지우면 그 장치의 모든 모드에서 없어져요 — 한 모드에서만 빼려면 끄세요.\n"
        "•  '+ 프로그램'으로 게임이나 재생 앱을 정해 두면, 켜져 있는 동안 그 모드로 바뀌고 끄면 원래 상태로 돌아와요.\n"
        "•  다른 DAC 에서도 쓰려면 카드의 '장치'에서 고르세요. 필요한 블록까지 복사돼요.\n"
        "•  단축키는 카드 아래의 '+ 단축키'를 눌러 원하는 키로 만들어요. 어느 장치를 듣든 그 모드를 켜요.")
CHIPS = {"level": "노멀라이즈", "vital": "인핸서", "deepbass": "딥 베이스", "virtualbass": "가상 저음", "tube": "진공관", "deesser": "디에서", "crossfeed": "크로스피드", "reverb": "리버브", "loudness": "라우드니스"}
ADD_TEXT = "+\n지금 상태로 모드 만들기"
ADD_FIRST = "+\n지금 상태로 모드 만들기\n\n지금 켜진 블록 · DSP · 스템EQ 를\n저장해 두고 한 번에 바꿔요\n예: 스피커 / 헤드폰, 음악 / 영화"


class MiniCurve(QWidget):
    """카드 속 작은 EQ 곡선 (20 Hz ~ 20 kHz, 옅은 선 = 0 dB). 왼쪽 · 오른쪽이 다르면 두 줄."""

    def __init__(self):
        super().__init__()
        self.db: dict | None = None
        self.span = (-18.0, 6.0)
        self.setMinimumHeight(84)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_curve(self, db: dict | None, span: tuple[float, float]):
        self.db, self.span = db, span
        self.update()

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h, (lo, hi) = self.width(), self.height(), self.span
        y = lambda v: 2 + (hi - v) / (hi - lo) * (h - 4)                       # noqa: E731
        zero = y(0.0)
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.drawLine(QPointF(0, zero), QPointF(w, zero))
        if self.db is None:
            p.setPen(QColor(theme.TEXT3))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "곡선 계산 중…")
            return
        a, b = math.log10(20), math.log10(20000)
        xs = (np.log10(GRID) - a) / (b - a) * w
        two = float(np.max(np.abs(self.db["L"] - self.db["R"]))) > 0.05
        for side, color in ((("R", theme.BLUE), ("L", theme.ACCENT)) if two else (("L", theme.ACCENT),)):
            path = QPainterPath()
            for i, (x, v) in enumerate(zip(xs, self.db[side])):
                q = QPointF(float(x), y(min(hi, max(lo, float(v)))))
                path.moveTo(q) if i == 0 else path.lineTo(q)
            if not two:                                                       # 0 dB 선까지 은은하게 (0 에서 멀수록 진하게)
                fill = QPainterPath(path)
                fill.lineTo(float(xs[-1]), zero)
                fill.lineTo(float(xs[0]), zero)
                box = path.boundingRect().united(QRectF(0, zero, 1, 1))
                g = QLinearGradient(0, box.top(), 0, box.bottom())
                for v, far in ((0.0, zero - box.top()), (1.0, box.bottom() - zero)):
                    c = QColor(color)
                    c.setAlphaF(0.30 * min(1.0, max(0.0, far) / (h * 0.4)))
                    g.setColorAt(v, c)
                c = QColor(color)
                c.setAlphaF(0.02)
                g.setColorAt(min(0.999, max(0.001, (zero - box.top()) / max(1.0, box.height()))), c)
                p.fillPath(fill, g)
            p.setPen(QPen(QColor(color), 2.2))
            p.drawPath(path)


class Chips(QWidget):
    """켠 DSP · 스템EQ 표시들: 왼쪽부터, 넘치면 다음 줄 (세 줄 자리를 늘 잡아 카드마다 자리가 같게)."""
    H, GAP = 22, 5

    def __init__(self):
        super().__init__()
        self.names: list[str] | None = None
        self.labels: list[QLabel] = []
        self.none_lb = muted_label("DSP · 스템EQ 안 씀")
        self.none_lb.setParent(self)
        self.setFixedHeight(3 * self.H + 2 * self.GAP)

    def set_names(self, names: list[str]):
        if names == self.names:
            return
        self.names = names
        for x in self.labels:
            x.hide()
            x.deleteLater()
        self.labels = []
        for n in names:
            x = QLabel(n, self)
            x.setObjectName("modeChip")
            x.show()
            self.labels.append(x)
        self.none_lb.setVisible(not names)
        self._place()

    def _place(self):
        x = y = 0
        for lb in self.labels:
            lb.ensurePolished()
            w = lb.sizeHint().width()
            if x and x + w > self.width():
                x, y = 0, y + self.H + self.GAP
            lb.setGeometry(x, y, w, self.H)
            x += w + self.GAP
        self.none_lb.setGeometry(0, 0, self.width(), self.H)

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self._place()


class ModeCard(QFrame):
    """모드 하나: 누르면 (또는 Enter · Space) 그 모드로, 켜진 것을 누르면 끔."""
    HEIGHT, LINES = 396, 3

    def __init__(self, page, mode: chains.Mode, i: int, n: int, device: str):
        super().__init__()
        self.page, self.id = page, mode.id
        self.setObjectName("modeCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(self.HEIGHT)
        self.setMinimumWidth(160)                             # CARD_W 보다 작게 — 창을 줄이면 한 줄에 놓는 수가 줄게
        self.setAccessibleName(f"{mode.name} 모드")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.SP4, theme.SP3, theme.SP3, theme.SP3)
        lay.setSpacing(6)
        self.name_lb = ElideLabel()
        role(self.name_lb, "title")
        self.name_lb.set_full(mode.name)
        self.name_lb.setToolTip(mode.name)
        self.on_lb = QLabel("켜짐")
        self.on_lb.setStyleSheet(f"color: {theme.ACCENT_TEXT}; font-weight: 700;")
        more = QToolButton()
        more.setText("⋯")
        more.setAutoRaise(True)
        more.setToolTip("지금 상태 저장 · 고치기 · 이름 · 단축키 · 차례 · 지우기")
        more.setAccessibleName(f"{mode.name} 메뉴")
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        m = self.menu = QMenu(more)
        self.act_save = m.addAction("지금 상태 저장", lambda *_a: page.save(self.id))
        m.addSeparator()
        self.act_off = m.addAction("모드 끄기", lambda *_a: page.off(self.id))
        m.addAction("고치기…", lambda *_a: page.edit(self.id))
        m.addAction("이름 바꾸기…", lambda *_a: page.rename(self.id))
        m.addAction("단축키 바꾸기…" if mode.key else "단축키 만들기…", lambda *_a: page.pick_key(self.id))
        if mode.key:
            m.addAction("단축키 지우기", lambda *_a: page.set_key(self.id, ""))
        m.addSeparator()
        m.addAction("앞으로", lambda *_a: page.move(self.id, -1)).setEnabled(i > 0)
        m.addAction("뒤로", lambda *_a: page.move(self.id, 1)).setEnabled(i < n - 1)
        m.addSeparator()
        m.addAction("지우기", lambda *_a: page.remove(self.id))
        more.setMenu(m)
        top = button_row(self.name_lb, self.on_lb, more, stretch=False)
        top.setStretch(0, 1)
        lay.addLayout(top)
        self.device = device
        self.btn_dev = QPushButton("")
        self.btn_dev.setObjectName("modeDev")
        self.btn_dev.setToolTip(f"장치: {device}\n누르면 다른 장치에서도 쓰게 할 수 있어요")
        self.btn_dev.setAccessibleName(f"{mode.name} 장치: {device}")
        self.btn_dev.setMinimumWidth(60)
        self.btn_dev.clicked.connect(lambda: page.device_menu(self.id).exec(self.btn_dev.mapToGlobal(self.btn_dev.rect().bottomLeft())))
        names = [auto_mode.label(a) for a in mode.apps]
        self.btn_app = QPushButton((self.fontMetrics().elidedText(names[0], Qt.TextElideMode.ElideRight, 84).replace("&", "&&")
                                    + (f" 외 {len(names) - 1}" if len(names) > 1 else "") + "  ▾") if names else "+ 프로그램")
        self.btn_app.setObjectName("modeDev")
        self.btn_app.setToolTip(("이 프로그램이 켜지면 저절로 이 모드로 바뀌어요:\n" + "\n".join(names)) if names
                                else "프로그램을 정해 두면, 켜져 있는 동안 저절로 이 모드로 바뀌어요")
        self.btn_app.setAccessibleName(f"{mode.name} 프로그램: {', '.join(names) or '없음'}")
        self.btn_app.clicked.connect(lambda: page.pick_apps(self.id))
        lay.addLayout(button_row(self.btn_dev, self.btn_app, spacing=6))
        self.curve = MiniCurve()
        lay.addWidget(self.curve, 1)
        self.items_lb = QLabel("")
        self.items_lb.setTextFormat(Qt.TextFormat.PlainText)
        self.items_lb.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.items_lb.setFixedHeight(self.items_lb.fontMetrics().lineSpacing() * self.LINES + 4)
        lay.addWidget(self.items_lb)
        self.chips = Chips()
        lay.addWidget(self.chips)
        self.also_lb = ElideLabel()                           # '모든 장치'에 켜 둔 것도 이 장치에 같이 걸림
        role(self.also_lb, "muted")
        self.btn_key = QPushButton(mode.key or "+ 단축키")
        self.btn_key.setObjectName("modeDev")
        self.btn_key.setToolTip("누르면 이 모드의 단축키를 바꾸거나 지워요" if mode.key else "누르면 이 모드를 켜는 단축키를 만들어요")
        self.btn_key.setAccessibleName(f"{mode.name} 단축키: {mode.key or '없음'}")
        self.btn_key.clicked.connect(lambda: page.pick_key(self.id))
        foot = button_row(self.btn_key, theme.SP3, self.also_lb, stretch=False)
        foot.setStretch(2, 1)
        lay.addLayout(foot)

    def show_state(self, on: str, items: list[str], fx: list[str], also: list[str], live: bool = False, dirty: bool = False):
        """on: "true" = 지금 듣는 소리에 걸림 · "other" = 다른 장치에서 켜져 있음 · "" = 꺼짐. live = 그 장치의 켜진 모드, dirty = 저장 안 한 것이 있음."""
        if self.property("on") != on:
            self.setProperty("on", on)
            self.style().unpolish(self)
            self.style().polish(self)
        self.act_save.setEnabled(dirty or not live)
        self.act_off.setEnabled(live)
        self.on_lb.setText("저장 안 됨" if on and dirty else {"true": "켜짐", "other": "그 장치에서 켜짐"}.get(on, ""))
        self.on_lb.setToolTip("" if not on else "켜져 있고, 저장 안 한 것이 있어요.\n⋯ 메뉴의 '지금 상태 저장'을 누르면 남고, 카드를 누르면 저장해 둔 상태로 돌아가요"
                              if dirty else "카드를 한 번 더 누르면 모드가 꺼져요 (소리는 그대로)")
        self.on_lb.setStyleSheet(f"color: {theme.ORANGE if dirty else theme.ACCENT_TEXT if on == 'true' else theme.TEXT3}; font-weight: 700;")
        self.on_lb.setVisible(bool(on))
        n = self.LINES
        cut = items if len(items) <= n else items[:n - 1] + [f"외 {len(items) - n + 1}개"]
        fm, w = self.items_lb.fontMetrics(), max(120, self.width() - 40)
        self.btn_dev.setText(self.btn_dev.fontMetrics().elidedText(self.device, Qt.TextElideMode.ElideRight, max(40, w - 56 - self.btn_app.sizeHint().width())).replace("&", "&&") + "  ▾")
        self.items_lb.setText("\n".join(fm.elidedText(x, Qt.TextElideMode.ElideRight, w) for x in cut) or ("켠 블록 없음" if fx else "켠 것이 없어요 (원음)"))
        self.chips.set_names(fx)
        self.also_lb.set_full("+ 모든 장치: " + " · ".join(also) if also else "")
        self.also_lb.setToolTip("'모든 장치'에 켜 둔 것이라 이 장치에도 같이 걸려요:\n" + "\n".join(also) if also else "")
        self.items_lb.setToolTip("\n".join(items))

    def mouseReleaseEvent(self, e):  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.page.press(self.id)
        else:
            super().mouseReleaseEvent(e)

    def mousePressEvent(self, e):  # noqa: N802
        e.accept()                                            # 받아야 뗀 것도 옴

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.page.press(self.id)
        else:
            super().keyPressEvent(e)


class ModeEditor(QDialog):
    """지금 켜진 모드에서 무엇을 켤지 (바꾸는 대로 들리고, '저장'을 눌러야 남음)."""

    def __init__(self, page):
        super().__init__(page.win)
        self.page, self.win = page, page.win
        self._key = None
        self.checks: dict[str, QCheckBox] = {}                # 블록 id → 체크
        self.setWindowTitle("모드 고치기")
        self.resize(620, 460)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.SP5, theme.SP4, theme.SP5, theme.SP4)
        lay.setSpacing(theme.SP3)
        self.title_lb = heading("")
        lay.addWidget(self.title_lb)
        lay.addWidget(hint("이 모드에서 켤 것을 고르세요. 바로 들리고, '저장'을 눌러야 모드에 남아요."))
        card = Card("")
        cols = QHBoxLayout()
        cols.setSpacing(theme.SP4)
        card.body.addLayout(cols, 1)
        blocks, dsp = QVBoxLayout(), QVBoxLayout()
        blocks.setSpacing(6)
        dsp.setSpacing(6)
        cols.addLayout(blocks, 3)
        cols.addLayout(dsp, 2)
        blocks.addWidget(muted_label("블록"))
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        area.setWidget(inner)
        blocks.addWidget(area, 1)
        self.items_lay = QVBoxLayout(inner)
        self.items_lay.setContentsMargins(0, 0, 4, 0)
        self.items_lay.setSpacing(6)
        self.items_lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        dsp.addWidget(muted_label("DSP"))
        self.dsp_checks, self.vital_checks = {}, {}
        for k in chains.DSP_KINDS:
            if k != "vital":
                chk = self.dsp_checks[k] = self._check(TITLES[k], lambda on, k=k: self.win.dsp.toggle(k, on))
                dsp.addWidget(chk)
                continue
            for sw, (name, _z) in vital.SWITCHES.items():      # 딸깍 인핸서는 항목마다
                chk = self.vital_checks[sw] = self._check(f"인핸서 · {name}", lambda on, sw=sw: self.win.dsp.switch_vital(sw, on))
                dsp.addWidget(chk)
        dsp.addSpacing(theme.SP2)
        dsp.addWidget(muted_label("스템EQ"))
        self.chk_stems = self._check("켜기", self._toggle_stems)
        dsp.addWidget(self.chk_stems)
        dsp.addStretch(1)
        lay.addWidget(card, 1)
        self.btn_save, close = role(QPushButton("저장"), "primary"), role(QPushButton("닫기"), "ghost")
        self.btn_save.setDefault(True)
        self.btn_save.clicked.connect(lambda: self.save())
        close.clicked.connect(self.accept)
        lay.addLayout(button_row(None, close, self.btn_save))
        self.refresh()

    def refresh(self):
        c = self.win._chain()
        cur = chains.mode_of(c)
        self.title_lb.setText(cur.name if cur is not None else "지금 켜진 것")
        self.btn_save.setEnabled(chains.mode_dirty(c))
        rows = _rows(c)
        key = [(b.id, d, b.label()) for b, d, _on in rows]
        if key != self._key:                                  # 켜고 끌 때는 표시만 바꿈
            self._key = key
            while self.items_lay.count():
                w = self.items_lay.takeAt(0).widget()
                if w is not None:
                    w.hide()
                    w.deleteLater()                           # 누른 체크가 자기 신호 안에서 치워질 수 있어서 바로 안 지움
            self.checks = {}
            for b, depth, _on in rows:
                self.items_lay.addWidget(self._block_row(b, depth))
            if not rows:
                self.items_lay.addWidget(hint("블록이 없어요 — '보정' 탭에서 넣어요."))
        for b, _d, on in rows:
            self._set(self.checks[b.id], b.enabled, on)
        for k, chk in self.dsp_checks.items():
            b = chains.dsp_block(c, k) if c is not None else None
            self._set(chk, b is not None and b.enabled, c is not None)
        b = chains.dsp_block(c, "vital") if c is not None else None
        for sw, chk in self.vital_checks.items():
            self._set(chk, b is not None and b.enabled and bool(b.params.get(sw, 1)), c is not None)
        self._set(self.chk_stems, bool(c is not None and c.stems.get("on")), c is not None)

    def save(self):
        m = chains.mode_of(self.win._chain())
        if m is not None:
            self.page.save(m.id)
        self.accept()

    def _block_row(self, b: chains.Block, depth: int) -> QWidget:
        chk = self.checks[b.id] = self._check(b.label(), lambda on, i=b.id: self.toggle(i, on))
        w = QWidget()
        r = button_row(chk)
        r.setContentsMargins(24 * depth, 0, 0, 0)
        w.setLayout(r)
        return w

    def _check(self, text: str, fn) -> QCheckBox:
        chk = QCheckBox(self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 260).replace("&", "&&"))
        chk.setToolTip(text)
        chk.toggled.connect(fn)
        return chk

    @staticmethod
    def _set(chk: QCheckBox, on: bool, enabled: bool):
        chk.blockSignals(True)
        chk.setChecked(on)
        chk.blockSignals(False)
        chk.setEnabled(enabled)

    def toggle(self, block_id: str, on: bool):
        b = next((x for x, _d, _on in _rows(self.win._chain()) if x.id == block_id), None)
        if b is None:
            return
        b.enabled = bool(on)
        self.win._fill_blocks()
        self.win._changed(f"{b.label()} {'켬' if on else '끔'}")

    def _toggle_stems(self, on: bool):
        self.win.stems.toggle(on)
        c = self.win._chain()
        if on and c is not None and not c.stems.get("on"):    # 못 켬 (그래픽 카드 · 모델을 받는 중) → 까닭이 나오는 탭으로
            self.accept()
            self.win.tabs.setCurrentIndex(self.win._stems_tab)


def _rows(c) -> list[tuple[chains.Block, int, bool]]:
    """(블록, 깊이, 감싼 그룹이 켜졌는지). DSP 는 따로 보이고, 가져온 프리셋은 한 블록처럼."""
    out = []
    hidden = {id(b) for b in chains.dsp_blocks(c)} if c is not None else set()

    def add(blocks, depth, on):
        for b in blocks:
            if id(b) in hidden:
                continue
            out.append((b, depth, on))
            if b.kind == "group" and not b.params.get("source"):
                add(b.children, depth + 1, on and b.enabled)
    add(c.blocks if c is not None else [], 0, True)
    return out


def _short(b: chains.Block) -> str:
    return str(b.params.get("name") or "VST") if b.kind == "vst" else chains.KIND_NAMES.get(b.kind, b.kind)


def _items(c: chains.Chain, on: dict, stems_on: bool) -> tuple[list[str], list[str]]:
    """카드에 적을 '켠 것': (블록 — 그룹은 안에 켠 것까지, DSP · 스템EQ). on = {블록 id: 켜짐}."""
    dsp = chains.dsp_blocks(c)
    hidden = {id(b) for b in dsp}
    out = []
    for b in c.blocks:
        if id(b) in hidden or not on.get(b.id):
            continue
        if b.kind == "group" and not b.params.get("source"):
            inside = [str(x.params.get("name") or "그룹") if x.kind == "group" else _short(x) for x in b.children if on.get(x.id)]
            out.append(str(b.params.get("name") or "그룹") + (": " + ", ".join(inside) if inside else " (비어 있음)"))
        else:
            out.append(b.label())
    return out, [CHIPS[b.kind] for b in dsp if on.get(b.id)] + (["스템EQ"] if stems_on else [])


class NewMode(QDialog):
    """새 모드: 이름과 장치. 무엇이 저장되는지도 보여 줌."""

    def __init__(self, page, chain: chains.Chain):
        super().__init__(page.win)
        self.page = page
        self.setWindowTitle("새 모드")
        self.setMinimumWidth(400)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.SP5, theme.SP4, theme.SP5, theme.SP4)
        lay.setSpacing(theme.SP3)
        form = QGridLayout()
        form.setHorizontalSpacing(theme.SP3)
        form.setVerticalSpacing(theme.SP2)
        form.setColumnStretch(1, 1)
        self.name_ed = QLineEdit()
        self.dev_cb = QComboBox()
        self.list = page.targets()
        for c in self.list:
            self.dev_cb.addItem(page.name_of(c))
        self.what_lb = hint("")
        for i, (n, w) in enumerate((("이름", self.name_ed), ("장치", self.dev_cb), ("저장할 것", self.what_lb))):
            form.addWidget(muted_label(n), i, 0)
            form.addWidget(w, i, 1)
        lay.addLayout(form)
        ok, no = role(QPushButton("만들기"), "primary"), role(QPushButton("취소"), "ghost")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        no.clicked.connect(self.reject)
        lay.addLayout(button_row(None, no, ok))
        self._auto = ""
        self.dev_cb.currentIndexChanged.connect(lambda _i: self._show())
        self.dev_cb.setCurrentIndex(max(0, next((i for i, c in enumerate(self.list) if c is chain), 0)))
        self._show()
        self.name_ed.selectAll()

    def chain(self) -> chains.Chain:
        return self.list[self.dev_cb.currentIndex()]

    def name(self) -> str:
        return " ".join(self.name_ed.text().split())[:30] or chains.mode_name(self.chain())

    def _show(self):
        c = self.chain()
        if self.name_ed.text() == self._auto:                 # 직접 적은 이름은 그대로
            self._auto = chains.mode_name(c)
            self.name_ed.setText(self._auto)
        items, fx = _items(c, {b.id: b.enabled for b, _d, _e in chains.walk(c.blocks)}, bool(c.stems.get("on")))
        self.what_lb.setText(" · ".join(items + fx) or "이 장치에 켜 둔 것이 없어요 — 빈 모드가 돼요. 만든 뒤 '보정' 탭에서 블록을 넣으면 돼요.")


class AppsDialog(QDialog):
    """이 모드로 저절로 바뀔 프로그램 고르기: 정해 둔 것 + 지금 창이 떠 있는 것."""

    def __init__(self, page, chain: chains.Chain, mode: chains.Mode):
        super().__init__(page.win)
        self.chain, self.mode = chain, mode
        self.checks: dict[str, tuple[str, QCheckBox]] = {}    # 소문자 → (exe 이름, 체크)
        self.setWindowTitle("프로그램에 맞춰 바꾸기")
        self.resize(460, 440)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.SP5, theme.SP4, theme.SP5, theme.SP4)
        lay.setSpacing(theme.SP3)
        lay.addWidget(heading(mode.name))
        lay.addWidget(hint("고른 프로그램이 켜져 있는 동안 이 모드로 바뀌고, 끄면 원래 모드로 돌아와요. 트레이에 남아 있어도 켜진 것으로 봐요."))
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        area.setWidget(inner)
        self.list_lay = QVBoxLayout(inner)
        self.list_lay.setContentsMargins(0, 0, 4, 0)
        self.list_lay.setSpacing(6)
        self.list_lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        lay.addWidget(area, 1)
        for a in mode.apps:
            self.add(a, True)
        for exe, title in auto_mode.windowed():
            self.add(exe, False, title)
        find = QPushButton("다른 프로그램 찾기…")
        find.clicked.connect(lambda: self.find())
        ok, no = role(QPushButton("확인"), "primary"), role(QPushButton("취소"), "ghost")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        no.clicked.connect(self.reject)
        lay.addLayout(button_row(find, None, no, ok))

    def add(self, exe: str, on: bool, title: str = ""):
        if exe.lower() in self.checks:
            if on:
                self.checks[exe.lower()][1].setChecked(True)
            return
        other = next((m.name for m in self.chain.modes if m is not self.mode and any(a.lower() == exe.lower() for a in m.apps)), "")
        text = auto_mode.label(exe) + (f"  ('{other}' 모드에서 쓰는 중 — 고르면 옮겨 와요)" if other else f"  —  {title}" if title else "")
        chk = QCheckBox(self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 370).replace("&", "&&"))
        chk.setToolTip(plain_tip(f"{exe}\n{title}" if title else exe))
        chk.setChecked(on)
        self.checks[exe.lower()] = (exe, chk)
        self.list_lay.addWidget(chk)

    def find(self):
        f, _ = QFileDialog.getOpenFileName(self, "프로그램 고르기", "", "프로그램 (*.exe)")
        if f:
            self.add(Path(f).name, True)

    def apps(self) -> list[str]:
        return [exe for exe, chk in self.checks.values() if chk.isChecked()]


class KeyBox(QLabel):
    """누른 키를 받는 칸."""

    def __init__(self, on_key):
        super().__init__("")
        self.on_key = on_key
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumHeight(64)
        self.setAccessibleName("누른 단축키")
        self.setStyleSheet(f"border: 1px solid {theme.ACCENT}; border-radius: 8px; font-size: 18px; font-weight: 700;")

    def event(self, e):
        if e.type() == QEvent.Type.ShortcutOverride:          # 창의 다른 단축키로 새지 않게
            e.accept()
            return True
        return super().event(e)

    def keyPressEvent(self, e):  # noqa: N802
        q, mods = e.modifiers(), 0
        for a, b in ((Qt.KeyboardModifier.ControlModifier, shortcut.CTRL), (Qt.KeyboardModifier.AltModifier, shortcut.ALT),
                     (Qt.KeyboardModifier.ShiftModifier, shortcut.SHIFT)):
            mods |= b if q & a else 0
        if e.key() in (Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Shift, Qt.Key.Key_AltGr, Qt.Key.Key_Meta):
            return
        if not mods and e.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab):
            return super().keyPressEvent(e)                   # 창 닫기 · 확인
        self.on_key(mods, e.nativeVirtualKey())


class KeyDialog(QDialog):
    """모드의 단축키 만들기 · 바꾸기 · 지우기: 원하는 키를 함께 누름."""

    def __init__(self, page, mode: chains.Mode, modes: list):
        super().__init__(page.win)
        self.page, self.mode, self.modes, self.key = page, mode, modes, mode.key
        self.setWindowTitle("모드 단축키")
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.SP5, theme.SP4, theme.SP5, theme.SP4)
        lay.setSpacing(theme.SP3)
        lay.addWidget(heading(mode.name))
        lay.addWidget(hint("원하는 키를 함께 누르세요 (예: Ctrl+Shift+1, Ctrl+F5). 딸깍EQ 가 켜져 있으면 게임이나 다른 프로그램을 쓰는 중에도 돼요."
                           + ("" if ui_prefs.get("hotkeys", True) else "\n⚠ 지금은 설정에서 단축키를 꺼 뒀어요 — 켜야 눌러도 바뀌어요.")))
        self.box = KeyBox(self.press)
        lay.addWidget(self.box)
        self.note = hint("")
        self.note.setMinimumHeight(self.note.fontMetrics().lineSpacing() * 2)
        lay.addWidget(self.note)
        self.btn_del = role(QPushButton("단축키 지우기"), "ghost")
        self.btn_del.clicked.connect(lambda: (self._set("", ""), self.accept()))
        self.btn_del.setVisible(bool(mode.key))
        self.btn_ok, no = role(QPushButton("확인"), "primary"), role(QPushButton("취소"), "ghost")
        self.btn_ok.setDefault(True)
        self.btn_ok.clicked.connect(self.accept)
        no.clicked.connect(self.reject)
        lay.addLayout(button_row(self.btn_del, None, no, self.btn_ok))
        self._set(self.key, "")
        self.box.setFocus()

    def _set(self, key: str, note: str):
        self.key = key
        self.box.setText(key or "키를 누르세요")
        self.note.setText(note)
        self.btn_ok.setEnabled(True)
        self.box.setFocus()

    def press(self, mods: int, vk: int):
        key, why = shortcut.text(mods, vk), shortcut.problem(mods, vk)
        if not why and not self.page.win.tray.hotkeys.free(key):
            why = "다른 프로그램이 이미 쓰는 키예요. 다른 키를 눌러 주세요."
        other = next((m.name for m in self.modes if m is not self.mode and m.key == key), "")
        self._set(key if not why else "", why or (f"'{other}' 모드에서 쓰는 중 — 확인을 누르면 옮겨 와요." if other else ""))
        if why:
            self.box.setText(key or "키를 누르세요")
            self.btn_ok.setEnabled(False)


class ModePage(QWidget):
    CARD_W = 300

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.cards: dict[str, ModeCard] = {}
        self.editor: ModeEditor | None = None
        self._key = None                                      # 카드를 다시 만들어야 하는지
        self._cols = 0
        self._first = ""                                      # 듣는 장치 (탭을 열 때 확인 — 보는 중에 카드가 자리를 바꾸지 않게)
        self._curves: dict[str, tuple[dict, str]] = {}        # 설정 → (곡선, 설명)
        self._want: dict[str, tuple[str, chains.Setup, str]] = {}      # 모드 id → (열쇠, 그 모드의 설정, 장치)
        self._running = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.SP3)
        self.warn_lb = StatusLine(theme.ORANGE)
        top = button_row(section("모드"), help_icon(HELP), muted_label("카드를 누르면 바로 바뀌어요"), theme.SP3, self.warn_lb, stretch=False)
        top.setStretch(top.indexOf(self.warn_lb), 1)
        lay.addLayout(top)
        self.grid = QGridLayout()
        self.grid.setSpacing(theme.SP3)
        lay.addLayout(self.grid)
        lay.addStretch(1)
        self.btn_add = QPushButton(ADD_FIRST)
        self.btn_add.setObjectName("modeAdd")
        self.btn_add.setFixedHeight(ModeCard.HEIGHT)
        self.btn_add.setMinimumWidth(160)
        self.btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add.clicked.connect(lambda: self.add())
        self._timer = QTimer(self)                            # 값을 바꾸는 동안은 모았다가 한 번
        self._timer.setSingleShot(True)
        self._timer.setInterval(200)
        self._timer.timeout.connect(lambda: self.update_curves())

    # ---------- 장치 ----------
    def name_of(self, c: chains.Chain) -> str:
        if not c.device:
            return "모든 장치"
        d = self.win._device(c.device)
        return d.label + ("" if d.attached else " (연결 안 됨)") if d is not None else f"{c.name} (장치 없음)"

    def targets(self) -> list[chains.Chain]:
        """모드를 둘 수 있는 장치: 엔진을 연결한 장치 · 블록이 있는 장치 · '모든 장치'. 듣는 장치가 맨 앞."""
        on = {d.id.lower() for d in self.win.devices if d.attached}
        out = [c for c in self.win.setup.chains if not c.device or c.device.lower() in on or c.used()]
        return sorted(out, key=lambda c: (c.device.lower() != self._first.lower() if c.device else 2, not c.device))

    def _chains(self) -> list[chains.Chain]:
        return [c for c in self.targets() if c.modes]

    def _mode(self, mode_id: str) -> tuple[chains.Chain | None, chains.Mode | None]:
        return next(((c, m) for c in self.win.setup.chains for m in c.modes if m.id == mode_id), (None, None))

    def _select(self, c: chains.Chain):
        """'보정' 등 다른 탭도 그 장치를 보게."""
        if self.win._chain() is not c:
            self.win._fill_chains(select=next(i for i, x in enumerate(self.win.setup.chains) if x is c))

    # ---------- 화면 맞추기 ----------
    def refresh(self):
        """모드 카드를 지금 설정대로 (켜고 끔 · 되돌리기 뒤). 안 보일 때는 다음에 열 때."""
        if self.editor is not None:
            self.editor.refresh()
        if not self.isVisible():
            return
        self.win._keep_modes()
        s, cs = self.win.setup, self._chains()
        self.warn_lb.setText("" if s.enabled else "전역 EQ 가 꺼져 있어요 — 원음이에요.")
        rows = [(c, m, i) for c in cs for i, m in enumerate(c.modes)]
        key = [(m.id, m.name, tuple(m.apps), self.name_of(c), m.key) for c, m, _i in rows]
        if key != self._key:
            self._key, self._cols = key, 0
            for w in self.cards.values():
                w.hide()
                w.deleteLater()
            self.cards = {m.id: ModeCard(self, m, i, len(c.modes), self.name_of(c))
                          for c, m, i in rows}
            self.btn_add.setText(ADD_TEXT if rows else ADD_FIRST)
        self._place()
        main = s.main_chain()
        both = _items(main, {b.id: b.enabled for b, _d, _e in chains.walk(main.blocks)}, bool(main.stems.get("on"))) if main.enabled else ([], [])
        for c, m, _i in rows:                                 # 스템EQ 는 장치 것이 켜져 있으면 그것만 걸림
            items, fx = _items(c, m.on, m.stems)
            also = both[0] + [x for x in both[1] if not (x == "스템EQ" and m.stems)] if c is not main else []
            here = not c.device or c.device.lower() == self._first.lower()
            live = m.id == c.mode
            self.cards[m.id].show_state("" if not live or not c.enabled else "true" if here else "other", items, fx, also, live, live and chains.mode_dirty(c))
        self._timer.start()

    def _place(self):
        """창 너비에 맞춰 한 줄에 놓을 만큼씩."""
        cols = max(1, min(4, (self.width() + theme.SP3) // (self.CARD_W + theme.SP3)))
        if cols == self._cols:
            return
        self._cols = cols
        for w in (*self.cards.values(), self.btn_add):
            self.grid.removeWidget(w)
        for i in range(4):
            self.grid.setColumnStretch(i, 1 if i < cols else 0)
        for i, w in enumerate((*self.cards.values(), self.btn_add)):
            self.grid.addWidget(w, i // cols, i % cols)
            w.show()

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self._place()

    # ---------- 카드 곡선 ----------
    def update_curves(self):
        """모드마다 켰을 때의 곡선. 설정이 그대로면 전에 그린 것을 씀."""
        if not self.isVisible():
            return
        self._want = {}
        for c in self._chains():
            for m in c.modes:
                s = chains.with_mode(self.win.setup, c.device, m.id)
                self._want[m.id] = (c.device + s.to_json(), s, c.device)
        self._draw()
        self._next()

    def _draw(self):
        got = {i: self._curves.get(k) for i, (k, _s, _d) in self._want.items()}
        ys = [y for r in got.values() if r is not None for y in r[0].values()]
        span = (min([-12.0] + [float(np.min(y)) - 1 for y in ys]), max([6.0] + [float(np.max(y)) + 1 for y in ys]))
        span = (max(-40.0, span[0]), min(30.0, span[1]))      # 모든 카드가 같은 눈금 — 나란히 비교되게
        for i, r in got.items():
            if i in self.cards:
                self.cards[i].curve.set_curve(r[0] if r is not None else None, span)
                self.cards[i].curve.setToolTip(r[1] if r is not None else "")

    def _next(self):
        todo = next((v for v in self._want.values() if v[0] not in self._curves), None)
        if self._running or todo is None:
            return
        self._running = True
        key, s, device = todo
        win = self.win
        live, text = chains.folder_of(win.info) if win.info.installed else Path("."), win._live_text()
        known = getattr(win, "_dev_channels", {})
        chans = {d.id.lower(): known.get(d.id.lower(), 0) for d in win.devices if d.attached}
        from .processor_window import named_profile_text

        def done(res, _err):
            self._running = False
            if len(self._curves) > 60:
                self._curves.clear()
            self._curves[key] = res or ({k: np.zeros(len(GRID)) for k in "LR"}, "곡선을 그리지 못했어요")
            self._draw()
            self._next()
        win._run_bg(lambda: chains.mode_curve(s, device, live, Path(paths.user_dir()) / "mode_view", text, named_profile_text, chans), done)

    # ---------- 바꾸기 ----------
    def pick(self, mode_id: str, keep: bool = False):
        """keep = 이미 켜져 있으면 저장 안 한 것도 그대로 둠 (아니면 저장해 둔 상태로)."""
        c, m = self._mode(mode_id)
        if m is None:
            return
        self._select(c)
        if c.mode != mode_id or not c.enabled or not keep and chains.mode_dirty(c):
            self.win.use_mode(c, mode_id)

    def press(self, mode_id: str):
        """카드를 누름: 켜져 있고 저장 안 한 것도 없으면 끄고, 아니면 저장해 둔 상태로."""
        c, m = self._mode(mode_id)
        if m is not None and c.mode == mode_id and c.enabled and not chains.mode_dirty(c):
            self.off(mode_id)
        else:
            self.pick(mode_id)

    def off(self, mode_id: str):
        c, m = self._mode(mode_id)
        if m is not None and c.mode == mode_id:
            self._select(c)
            self.win.mode_off(c)

    def save(self, mode_id: str):
        """지금 켜고 끈 상태 · DSP 값을 이 모드에."""
        c, m = self._mode(mode_id)
        if m is None:
            return
        chains.save_mode(c, m)
        self._select(c)
        self.win._refresh_chain_view()
        self.win._changed(f"'{m.name}' 모드에 지금 상태를 저장했어요")

    def edit(self, mode_id: str):
        """고치는 동안 들리게 그 모드를 켜고 엶."""
        self.pick(mode_id, keep=True)
        self.editor = ModeEditor(self)
        try:
            self.editor.exec()
        finally:
            self.editor.deleteLater()
            self.editor = None
            self.refresh()

    def add(self, name: str | None = None, chain: chains.Chain | None = None):
        if chain is None:                                     # 듣는 장치에 블록이 없고 '모든 장치'에만 있으면 그쪽을 먼저 권함
            ts, main = self.targets(), self.win.setup.main_chain()
            chain = main if not ts[0].used() and main.used() else ts[0]
        if name is None:
            dlg = NewMode(self, chain)
            ok = dlg.exec()
            name, chain = dlg.name(), dlg.chain()
            dlg.deleteLater()
            if not ok:
                return
        chains.add_mode(chain, name)
        self._select(chain)
        self.win._refresh_chain_view()
        self.win._changed(f"'{name}' 모드를 만들었어요 — 바꾼 뒤에는 ⋯ 메뉴의 '지금 상태 저장'을 누르세요")

    def rename(self, mode_id: str, name: str | None = None):
        _c, m = self._mode(mode_id)
        if m is None:
            return
        if name is None:
            name, ok = QInputDialog.getText(self, "모드 이름 바꾸기", "모드 이름", QLineEdit.EchoMode.Normal, m.name)
            if not ok:
                return
        name = " ".join(name.split())[:30]
        if name and name != m.name:
            m.name = name
            self.win._refresh_chain_view()
            self.win._changed()

    def pick_apps(self, mode_id: str):
        c, m = self._mode(mode_id)
        if m is None:
            return
        dlg = AppsDialog(self, c, m)
        ok, apps = dlg.exec(), dlg.apps()
        dlg.deleteLater()
        if ok and apps != m.apps:
            auto_mode.set_apps(c, m, apps)
            self.win._refresh_chain_view()
            self.win._changed()
            self.win.tick_apps()                              # 이미 켜져 있으면 바로

    def pick_key(self, mode_id: str):
        c, m = self._mode(mode_id)
        if m is None:
            return
        keys = self.win.tray.hotkeys
        keys.unregister()                                     # 잡아 둔 키는 창까지 안 오므로 고르는 동안 놓아 둠
        dlg = KeyDialog(self, m, [x for d in self.win.setup.chains for x in d.modes])
        try:
            ok, key = dlg.exec(), dlg.key
        finally:
            dlg.deleteLater()
            self.win.tray.apply_hotkey_pref()
        if ok:
            self.set_key(mode_id, key)

    def set_key(self, mode_id: str, key: str):
        """key = "" 면 지움."""
        _c, m = self._mode(mode_id)
        if m is not None and key != m.key:
            for d in self.win.setup.chains:                   # 키 하나는 모드 하나에만
                for x in d.modes:
                    if key and x.key == key:
                        x.key = ""
            m.key = key
            self.win._refresh_chain_view()
            self.win._changed(f"'{m.name}' 모드 단축키: {key}" if key else f"'{m.name}' 모드의 단축키를 지웠어요")

    def move(self, mode_id: str, step: int):
        c, m = self._mode(mode_id)
        if m is None:
            return
        i = c.modes.index(m)
        c.modes.insert(max(0, i + step), c.modes.pop(i))
        self.win._refresh_chain_view()
        self.win._changed()

    def remove(self, mode_id: str):
        c, m = self._mode(mode_id)
        if m is None:
            return
        c.modes.remove(m)
        self.win._refresh_chain_view()
        self.win._changed(f"'{m.name}' 모드를 지웠어요 — 블록은 그대로예요 (Ctrl+Z 로 되돌리기)")

    # ---------- 다른 장치에서도 쓰기 ----------
    def device_menu(self, mode_id: str) -> QMenu:
        menu = QMenu(self)
        cur, _m = self._mode(mode_id)
        for c in self.targets():
            a = menu.addAction(self.name_of(c).replace("&", "&&"), lambda *_a, c=c: self.send(mode_id, c))
            a.setCheckable(True)
            a.setChecked(c is cur)
            a.setEnabled(c is not cur)
        menu.addSeparator()
        menu.addAction("+ 장치 추가…", lambda *_a: self.win.show_device_menu())
        return menu

    def send(self, mode_id: str, dst: chains.Chain):
        src, m = self._mode(mode_id)
        if m is None or dst is src:
            return
        a, b = self.name_of(src), self.name_of(dst)
        moved = not (dst.device and src.device)
        ask = []
        if moved:
            ask.append(f"'{m.name}' 모드를 '{b}'(으)로 옮길까요?\n" + (
                "모든 장치에 걸리고" if not dst.device else f"'{b}'에만 걸리고") + f", 두 번 걸리지 않게 '{a}'에서는 빠져요.")
        if any(x.name == m.name for x in dst.modes):
            ask.append(f"'{b}'에 이미 '{m.name}' 모드가 있어요. 하나 더 만들까요?")
        if ask and QMessageBox.question(self, "모드 장치", "\n\n".join(ask)) != QMessageBox.StandardButton.Yes:
            return
        new = chains.send_mode(dst, src, m)
        self.win._fill_chains(select=next(i for i, x in enumerate(self.win.setup.chains) if x is dst))
        self.win.stems.tick()
        self.win._changed(f"'{new.name}' 모드를 '{b}'{'(으)로 옮겼어요' if moved else '에도 만들었어요 — 여기서 고친 것은 서로 따로예요'}")

    def showEvent(self, e):
        super().showEvent(e)
        self._first = self.win._listening()
        self.refresh()
