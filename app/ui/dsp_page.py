"""
'DSP' 탭: 쓸 DSP 를 '+ DSP 추가'로 골라 카드로 놓음 (위에서 고른 장치마다 따로). 카드가 있다 = 그 장치 체인에 블록이 있다.

블록은 그 장치 체인(chain.blocks)의 맨 끝에 있고 — 블록 목록에는 안 보이고 여기서만 켜고 조절함. 걸리는 차례는 앱이 정함
(chains.DSP_KINDS, chains.settle_dsp 가 자리를 지킴). 그래프는 DSP 만 엔진으로 잰 것.
"""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QToolButton, QVBoxLayout,
                               QWidget)

from ..core import chains, engine_ctl, paths, song_level, tube, ui_prefs, vital
from . import night, theme
from .block_editors import (DeepBassEditor, DeEsserEditor, LoudnessEditor, ReverbEditor, TubeEditor, VirtualBassEditor, VitalEditor)
from .common import Card, FRPlot, StatusLine, button_row, hint, muted_label, quick_tip
from .theme import role

TITLES = {k: "HRTF 크로스피드" if k == "crossfeed" else chains.KIND_NAMES[k] for k in chains.DSP_KINDS}
VIEW_FILE = "dsp.txt"
FOLD_KEY = "dsp_folded"                                    # 접어 둔 카드 (settings.json)
WIDE = ("level", "vital", "tube")                          # 한 줄을 다 쓰는 카드. 나머지는 둘씩

# '+ DSP 추가' 에서 고르는 묶음과 한 줄 설명
MENU = (("저음", (("deepbass", "맨 밑의 저음을 키워요. 저음이 약한 헤드폰 · 이어폰에"),
                 ("virtualbass", "작은 스피커에서도 저음이 있는 것처럼 들려요"),
                 ("loudness", "작게 들어도 저음이 안 사라져요"))),
        ("보컬 · 음색", (("vital", "저음 · 고음 · 넓이를 한꺼번에 또렷하고 풍성하게"),
                      ("tube", "진공관을 지난 듯 따뜻하고 도톰하게"),
                      ("deesser", "귀를 찌르는 'ㅅ' · 'ㅊ' 소리만 줄여요"))),
        ("공간", (("crossfeed", "헤드폰인데 앞에 놓인 스피커로 듣는 것처럼"),
                 ("reverb", "작은 방에서 듣는 듯한 울림을 더해요"))),
        ("음량", (("level", "곡이 바뀌어도 소리 크기가 비슷해요"),)))

HELP = {
    "level": ("곡이 바뀌어도 볼륨을 안 만져도 되게 크기를 맞춰요.\n\n"
              "큰 곡은 바로 줄이고, 작은 곡은 끝까지 한 번 들은 뒤부터 키워요.\n"
              "곡 안의 크고 작음은 그대로예요.\n\n"
              "소리가 0.1초 늦게 나와요. 게임할 때는 끄는 게 좋아요.\n"
              "재생 앱의 볼륨은 그대로 두고 Windows 볼륨으로 조절하세요.\n"
              "스포티파이의 '음량 정규화'를 켜 뒀다면 거의 안 바뀌어요.\n"
              "'VST/DSP 바이패스'를 켜도 이건 계속 걸려요."),
    "vital": ("소리가 또렷하고 풍성해져요.\n\n"
              "처음이라면 Bass 와 Mid-Hi Tune 을 켜고 Process 를 조금씩 올려 보세요.\n"
              "노브에 마우스를 올리면 설명이 나와요.\n\n"
              "전체 소리 크기는 비슷하게 맞춰요.\n"
              "만료된 특허(US 7,352,872)의 구조를 따라 직접 만들었어요."),
    "deepbass": ("맨 밑의 저음이 묵직해져요. 중역과 고음은 그대로예요.\n\n"
                 "숫자가 클수록 더 높은 저음까지 커져요.\n"
                 "10 Hz: 맨 밑의 울림만\n20 Hz: 서브베이스까지\n40 Hz: 킥 · 베이스까지\n\n"
                 "큰 소리에서 깨지면 왼쪽 프리앰프의 '자동'을 켜세요.\n"
                 "작은 스피커에는 '가상 저음'이 더 잘 맞아요."),
    "virtualbass": ("노트북 · 책상 스피커에서도 저음이 있는 것처럼 들려요.\n\n"
                    "주파수는 80 Hz 부터 시작해서 들으면서 맞추세요.\n"
                    "저음을 잘 내는 헤드폰에서는 지저분해질 수 있어요.\n\n"
                    "못 내는 저음 대신 배음을 들려주면 귀가 저음으로 느끼는 원리예요."),
    "tube": ("소리가 따뜻하고 도톰해져요.\n\n"
             "따뜻함: 배음을 더하고(주로 2차) 큰 소리를 부드럽게 눌러요\n"
             "또렷함: 음색(FR)만 바꿔요. 6 kHz 둘레를 넓게 올려요\n\n"
             "또렷함이 먼저 걸려요. 둘 다 올리면 배음도 더 늘어요.\n"
             "오른쪽 램프는 지금 소리가 얼마나 찌그러지는지 알려 줘요.\n"
             "노브를 돌려도 전체 소리 크기는 비슷하게 맞춰요."),
    "deesser": ("귀를 찌르는 'ㅅ' · 'ㅊ' 이나 따가운 심벌만 줄여요.\n\n"
                "튀는 순간에만 걸려서 나머지 고음은 그대로예요."),
    "crossfeed": ("헤드폰 소리가 머릿속이 아니라 앞에 놓인 스피커 두 개에서 나는 것처럼 들려요.\n\n"
                  "가운데 소리(보컬)는 그대로예요.\n"
                  "'모든 장치'에 켜면 개인화 창의 미리 듣기 · 내보내기에도 들어가요."),
    "reverb": ("작은 방에서 듣는 듯한 짧은 울림이 생겨요.\n\n"
               "보컬의 음색과 크기는 그대로예요.\n크로스피드와 같이 쓰도록 만들었어요."),
    "loudness": ("볼륨을 줄여도 저음이 안 사라져요.\n\n"
                 "Windows 볼륨을 기준보다 낮춘 만큼만 걸려요.\n"
                 "전체가 조금 작아지면 볼륨을 올리면 돼요.\n"
                 "DAC · 앰프의 노브로 줄인 건 알 수 없어요.\n\n"
                 "귀가 작은 소리에서 저음을 못 듣는 만큼(ISO 226) 채워요."),
}

# 같이 켜면 겹치는 짝: (이름, 알림, 종류들). 실제로 겹칠 만큼 올렸는지는 DspPage._strong
OVERLAPS = (("bass", "저음이 겹쳐요", ("deepbass", "vital", "loudness")),
            ("virtual", "저음이 겹쳐요", ("deepbass", "virtualbass")),
            ("treble", "고음이 겹쳐요", ("vital", "tube")),
            ("width", "서로 반대로 작용해요", ("vital", "crossfeed")))
VITAL_PART = {"bass": ("bass_on",), "treble": ("mid_hi_on", "lc_on"), "width": ("expander_on",)}       # '이쪽 끄기'가 끄는 인핸서 항목
VITAL_WORD = {"bass": "인핸서의 저음", "treble": "인핸서의 고음", "width": "Stereo Expander"}


class DspTile(QFrame):
    """고를 DSP 하나: 이름 + 한 줄 설명."""
    picked = Signal(str)

    def __init__(self, kind: str, text: str):
        super().__init__()
        self.kind, self.text = kind, text
        self.setObjectName("dspTile")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(theme.SP3, theme.SP2, theme.SP3, theme.SP2)
        lay.setSpacing(2)
        self.name_lb = role(QLabel(TITLES[kind]), "section")
        self.text_lb = hint(text)
        self.note_lb = hint("", autohide=True)
        self.note_lb.setStyleSheet(f"color: {theme.ORANGE};")
        for x in (self.name_lb, self.text_lb, self.note_lb):
            x.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            lay.addWidget(x)
        lay.addStretch(1)

    def set_state(self, added: bool, note: str):
        self.setEnabled(not added)
        self.setCursor(Qt.CursorShape.ArrowCursor if added else Qt.CursorShape.PointingHandCursor)
        self.name_lb.setText(TITLES[self.kind] + ("  ✓" if added else ""))
        self.note_lb.setText("" if added else note)

    def mousePressEvent(self, e):  # noqa: N802
        e.accept()                                        # 받아야 뗀 것도 옴

    def mouseReleaseEvent(self, e):  # noqa: N802
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.picked.emit(self.kind)

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.picked.emit(self.kind)
        else:
            super().keyPressEvent(e)


class DspMenu(QFrame):
    """DSP 고르기: 묶음마다 한 칸. 빈 탭에는 그대로, '+ DSP 추가'에서는 뜨는 창으로."""
    picked = Signal(str)

    def __init__(self, parent=None, popup: bool = False):
        super().__init__(parent)
        if popup:
            self.setObjectName("dspPopup")
            self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            self.setWindowFlags(Qt.WindowType.Popup)
        row = QHBoxLayout(self)
        m = theme.SP3 if popup else 0
        row.setContentsMargins(m, m, m, m)
        row.setSpacing(theme.SP3)
        self.tiles: dict[str, DspTile] = {}
        for title, items in MENU:
            col = QVBoxLayout()
            col.setSpacing(6)
            col.addWidget(muted_label(title))
            for kind, text in items:
                t = self.tiles[kind] = DspTile(kind, text)
                t.picked.connect(self.picked)
                col.addWidget(t)
            col.addStretch(1)
            row.addLayout(col, 1)

    def set_state(self, added: set[str], notes: dict[str, str]):
        for k, t in self.tiles.items():
            t.set_state(k in added, notes.get(k, ""))


class DspCard(Card):
    """DSP 카드: [접기 이름 ⓘ …… RESET 켜기 빼기] + 내용. 접으면 머리줄만 (값은 한 줄로)."""

    def __init__(self, kind: str):
        super().__init__(TITLES[kind], help_text=HELP[kind])
        self.kind, self.folded = kind, False
        self.tint = theme.NIGHT_TINT.get(kind, "")          # 있으면 '밤의 스튜디오' 판 (night.py)
        self._panel: tuple | None = None
        if self.tint:
            self.setObjectName("nightCard")
        self.btn_fold = QToolButton()
        self.btn_fold.setObjectName("cardTool")
        self.btn_fold.setText("⌄")
        self.btn_fold.setFixedWidth(20)
        quick_tip(self.btn_fold).setToolTip("접기 · 펴기")
        self.header.insertWidget(0, self.btn_fold)
        self.sum_lb = StatusLine(theme.NIGHT_TEXT2 if self.tint else theme.TEXT2)              # 접었을 때 보이는 값
        self.sum_lb.hide()
        self.header.insertWidget(3, self.sum_lb, 100)
        self.content = QWidget()
        self.inner = QVBoxLayout(self.content)
        self.inner.setContentsMargins(0, 0, 0, 0)
        self.inner.setSpacing(theme.SP2)
        self.body.addWidget(self.content)

    def paintEvent(self, e):  # noqa: N802
        if not self.tint:
            super().paintEvent(e)
            return
        key = (self.size(), self.devicePixelRatioF())
        if self._panel is None or self._panel[0] != key:
            self._panel = (key, night.panel(*key, self.tint))
        p = QPainter(self)
        p.drawPixmap(0, 0, self._panel[1])
        p.end()

    def fold(self, on: bool):
        self.folded = on
        self.content.setVisible(not on)
        self.sum_lb.setVisible(on)
        self.btn_fold.setText("›" if on else "⌄")


class DspPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self._gen = 0
        self._running = self._again = False
        self._last_volume: float | None = None
        self._shown: list | None = None                   # 지금 놓인 카드 (종류, 접힘)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.SP3)

        self.chain_cb = QComboBox()                       # '보정' 탭의 장치 고르기와 같은 목록 · 같은 선택
        self.chain_cb.setModel(win.chain_cb.model())
        self.chain_cb.setMinimumWidth(280)
        self.chain_cb.setToolTip("이 장치에만 걸려요 ('모든 장치' = 엔진을 연결한 모든 장치)")
        self.chain_cb.activated.connect(self._pick_chain)
        self.btn_add = role(QPushButton("+ DSP 추가"), "primary")
        self.btn_add.clicked.connect(self.show_menu)
        self.chk_bypass = QCheckBox("VST/DSP 바이패스")
        quick_tip(self.chk_bypass).setToolTip("VST 와 DSP 를 한꺼번에 빼고 들어요 (Ctrl+Alt+V). 자동 노멀라이즈는 계속 걸려요")
        self.chk_bypass.toggled.connect(lambda on: self.win.chk_bypass.setChecked(on))
        lay.addLayout(button_row(muted_label("장치"), self.chain_cb, self.btn_add, None, self.chk_bypass))

        gc = Card("DSP", help_text="여기서 켠 DSP 가 소리를 어떻게 바꾸는지예요 (EQ · VST 는 빼고).\n\n"
                                   "실선: 같은 쪽 (왼→왼)\n점선: 반대쪽으로 넘어가는 소리 (왼→오)\n\n"
                                   "배음처럼 소리에 따라 달라지는 것은 안 보여요.")
        self.graph_card = gc
        self.plot = FRPlot(y_range=(-30, 15))
        self.plot.setMinimumHeight(170)
        self.plot.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)      # 남는 높이만 (탭이 스크롤될 때 크게 안 잡게)
        gc.body.addWidget(self.plot)
        self.graph_lb = StatusLine(theme.TEXT3)
        gc.header.insertWidget(2, self.graph_lb, 100)               # 머리줄에 — 글이 생겼다 없어져도 그래프 크기가 안 변하게
        lay.addWidget(gc, 1)                              # 카드는 내용만큼, 남는 높이는 그래프가

        self.empty = Card("쓸 DSP 를 골라 보세요", "누르면 바로 켜져요. 언제든 빼거나 더 넣을 수 있어요.")
        self.first = DspMenu()
        self.first.picked.connect(self.add)
        self.empty.body.addWidget(self.first)
        lay.addWidget(self.empty)
        self.menu = DspMenu(self, popup=True)
        self.menu.picked.connect(lambda k: (self.menu.hide(), self.add(k)))

        self.grid = QGridLayout()
        self.grid.setSpacing(theme.SP3)
        self.grid.setColumnStretch(0, 1)
        self.grid.setColumnStretch(1, 1)
        lay.addLayout(self.grid)
        self.vital, self.deepbass, self.virtualbass, self.tube = VitalEditor(), DeepBassEditor(), VirtualBassEditor(), TubeEditor()
        self.deesser, self.reverb, self.loudness = DeEsserEditor(), ReverbEditor(), LoudnessEditor()
        self.loudness.hint_lb.hide()                      # 긴 설명은 카드의 ⓘ 로
        self.reverb.hint_lb.hide()
        self.checks: dict[str, QCheckBox] = {}
        self.warns: dict[str, QLabel] = {}
        self.offs: dict[str, QPushButton] = {}
        self.resets: dict[str, QPushButton] = {}
        self.cards: dict[str, DspCard] = {}
        for kind in chains.DSP_KINDS:
            self._make_card(kind)
        self.cards["crossfeed"].inner.addWidget(hint("앞에 놓인 스피커 두 개로 듣는 것처럼 바꿔요. 가운데 소리(보컬)는 그대로예요."))
        self.cards["crossfeed"].inner.addStretch(1)
        self.editors = {"vital": self.vital, "deepbass": self.deepbass, "virtualbass": self.virtualbass, "tube": self.tube, "deesser": self.deesser,
                        "reverb": self.reverb, "loudness": self.loudness}
        for kind, ed in self.editors.items():
            ed.on_change = self._edited
            self.cards[kind].inner.addWidget(ed)
            self.cards[kind].inner.addStretch(1)
        self.vital.on_switch = self.switch_vital
        self.loudness.on_calibrate = win.calibrate_loudness

        self._timer = QTimer(self)                        # 값을 바꾸는 동안은 모았다가 한 번
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(lambda: self.update_graph())
        self._vol_timer = QTimer(self)                    # 볼륨을 바꾸면 라우드니스 곡선도
        self._vol_timer.setInterval(1000)
        self._vol_timer.timeout.connect(lambda: (self._check_volume(), self._show_level()))

    def _make_card(self, kind: str):
        card = self.cards[kind] = DspCard(kind)
        card.hide()
        card.btn_fold.clicked.connect(lambda: self.fold(kind, not card.folded))
        warn = self.warns[kind] = quick_tip(StatusLine(theme.NIGHT_WARN if card.tint else theme.ORANGE))             # 머리줄에 — 노브를 돌리는 중에 나타나도 카드 높이가 안 변하게
        off = self.offs[kind] = role(QPushButton("이쪽 끄기"), "ghost")
        off.setObjectName("cardBtn")
        quick_tip(off).setToolTip("겹치는 것 가운데 이 카드 쪽을 꺼요")
        off.clicked.connect(lambda: self.turn_off(kind))
        off.hide()
        card.header.insertWidget(3, warn, 100)
        card.add_header_widget(off)
        if kind == "level":
            self.target_cb = QComboBox()
            for v, n in song_level.TARGETS:
                self.target_cb.addItem(f"{n} ({v:g} LUFS)", v)
            quick_tip(self.target_cb).setToolTip("모든 곡을 이 크기에 맞춰요. '보통'은 스포티파이 · 유튜브와 같아요")
            self.target_cb.activated.connect(lambda _i: self._set_target())
            self.level_lb = StatusLine(theme.TEXT2)
            row = QHBoxLayout()
            row.setSpacing(theme.SP2)
            row.addWidget(muted_label("목표 크기"))
            row.addWidget(self.target_cb)
            row.addWidget(self.level_lb, 1)
            card.inner.addLayout(row)
        if kind == "vital":
            role(self.vital.btn_split, "ghost")
            self.vital.btn_split.setObjectName("cardBtn")
            card.add_header_widget(self.vital.btn_split)
        if kind != "crossfeed":                           # 크로스피드는 값이 없음
            b = self.resets[kind] = role(QPushButton("RESET"), "ghost")
            b.setObjectName("cardBtn")
            quick_tip(b).setToolTip("세기를 처음 값으로 (기준 볼륨은 그대로, 되돌리기 가능)" if kind == "loudness" else "노브를 모두 처음 값으로 (되돌리기 가능)")
            b.clicked.connect(lambda: self.reset(kind))
            card.add_header_widget(b)
        if kind != "vital":                               # 인핸서는 노브마다 켬 (전체 켜기 없음)
            chk = self.checks[kind] = night.Switch("켜기", card.tint) if card.tint else QCheckBox("켜기")
            chk.toggled.connect(lambda on: self.toggle(kind, on))
            card.add_header_widget(chk)
        x = card.btn_remove = QToolButton()
        x.setObjectName("cardTool")
        x.setText("✕")
        x.setFixedHeight(off.sizeHint().height())         # 단추가 없는 카드도 머리줄 높이가 같게
        quick_tip(x).setToolTip("이 장치에서 빼기 — 모든 모드에서 없어져요 (되돌리기 가능).\n한 모드에서만 안 쓰려면 끄세요")
        x.clicked.connect(lambda: self.remove(kind))
        card.add_header_widget(x)

    # ---------- 화면 맞추기 ----------
    def block(self, kind: str) -> chains.Block | None:
        c = self.win._chain()
        return chains.dsp_block(c, kind) if c is not None else None

    def added(self) -> list[str]:
        return [k for k in chains.DSP_KINDS if self.block(k) is not None]

    def _arrange(self):
        """넣은 카드만 놓음: 넓은 것 먼저 한 줄씩, 나머지는 둘씩 (걸리는 차례와는 상관없음)."""
        kinds = sorted(self.added(), key=lambda k: k not in WIDE)
        folded = set(ui_prefs.get(FOLD_KEY) or [])
        want = [(k, k in folded) for k in kinds]
        self.empty.setVisible(not kinds)
        self.graph_card.setVisible(bool(kinds))
        if want == self._shown:
            return
        self._shown = want
        while self.grid.count():
            self.grid.takeAt(0)
        rows: list[list[str]] = []
        for k in kinds:
            if k not in WIDE and rows and len(rows[-1]) == 1 and rows[-1][0] not in WIDE:
                rows[-1].append(k)
            else:
                rows.append([k])
        for r, row in enumerate(rows):
            for i, k in enumerate(row):
                self.grid.addWidget(self.cards[k], r, i, 1, 2 if len(row) == 1 else 1,
                                    Qt.AlignmentFlag.AlignTop if k in folded else Qt.AlignmentFlag(0))
        for k, card in self.cards.items():
            card.fold(k in folded)
            card.setVisible(k in kinds)

    def fold(self, kind: str, on: bool):
        keep = [k for k in ui_prefs.get(FOLD_KEY) or [] if k != kind]
        ui_prefs.put(FOLD_KEY, keep + [kind] if on else keep)
        self._arrange()
        self._show_warns()

    def refresh(self):
        """고른 장치의 DSP 를 화면에 (장치를 바꿈 · 되돌리기 · 켜고 끄기 뒤)."""
        self.chain_cb.setCurrentIndex(self.win.chain_cb.currentIndex())
        c = self.win._chain()
        self.btn_add.setEnabled(c is not None and len(self.added()) < len(chains.DSP_KINDS))
        self.empty.setEnabled(c is not None)
        self.first.set_state(set(), {})
        self.chk_bypass.blockSignals(True)
        self.chk_bypass.setChecked(self.win.setup.vst_bypass)
        self.chk_bypass.blockSignals(False)
        self._arrange()
        for kind, chk in self.checks.items():
            b = self.block(kind)
            chk.blockSignals(True)
            chk.setChecked(b is not None and b.enabled)
            chk.blockSignals(False)
        lv, cf = self.block("level"), self.block("crossfeed")
        self.target_cb.setCurrentIndex(max(0, self.target_cb.findData(float((lv.params if lv is not None else {}).get("target", -14)))))
        self._show_level()
        for kind, ed in self.editors.items():
            b = self.block(kind)
            ed.setEnabled(b is not None)
            b = b or chains.Block.new(kind, **(self.win.new_loudness() if kind == "loudness" else {}))
            if kind == "vital":
                ed.load(b, b.enabled and self.block(kind) is not None)
            elif kind == "reverb":
                ed.load(b, not b.enabled or (cf is not None and cf.enabled))
            elif kind == "loudness":
                ed.load(b, self.win._volume_device())
            else:
                ed.load(b)
        self._show_warns()
        self._timer.start()

    def _set_target(self):
        b = self.block("level")
        if b is not None and b.params.get("target") != self.target_cb.currentData():
            b.params["target"] = self.target_cb.currentData()
            self._edited()

    def _show_level(self):
        b = self.block("level")
        on = b is not None and b.enabled and self.win.setup.enabled
        self.level_lb.setText(self.win.level.status(float(b.params.get("target", -14))) if on else "")

    def set_levels(self, lv):
        """미터가 읽은 지금 소리 (안 나면 None) → 진공관의 왜곡 램프."""
        if self.isVisible() and self.block("tube") is not None:
            on = lv is not None and self.win.setup.enabled and not self.win.setup.vst_bypass
            self.tube.set_peak(max(lv.out, default=0.0) if on else None, time.monotonic())

    # ---------- 알림 ----------
    def _show_warns(self):
        c = self.win._chain()
        for kind in chains.DSP_KINDS:
            b = self.block(kind)
            t = self._warn_text(c, kind, b)
            over = "" if t else self._overlap(kind)[1]
            folded = self.cards[kind].folded
            self.warns[kind].setText(t or over)
            self.warns[kind].setVisible(bool(t or over) and not folded)
            self.offs[kind].setVisible(bool(over) and not folded)
            if b is not None:
                now = b.label().partition(" · ")[2] or "켜짐"
                self.cards[kind].sum_lb.setText(("꺼짐" if not b.enabled else f"Process {now}" if kind == "vital" else now) + (" · ⚠" if t or over else ""))

    def _warn_text(self, c, kind: str, b) -> str:
        if b is None or not b.enabled:
            return ""
        if kind in ("level", "tube", "virtualbass", "deesser") and self.win.engine_outdated():
            return "⚠ 설치된 엔진이 예전 것이라 안 걸려요. 위의 '엔진 업데이트'를 눌러 주세요."
        if kind == "level":                               # 두 곳에 켜도 한 번만 걸림
            return ""
        return self._double_text(c, kind, b) or (self._vital_text(b) if kind == "vital" else "")

    def _double_text(self, c, kind: str, b) -> str:
        """같은 DSP 가 다른 곳에도 켜져 있어서 두 번 걸리면 알림 글."""
        if c is None or b is None or not b.enabled:
            return ""
        main = self.win.setup.main_chain()
        if c is not main and main.enabled and any(x.kind == kind for x in chains.leaves(main.blocks, True)):
            return "⚠ '모든 장치'에도 켜져 있어서 두 번 걸려요."
        if any(x.kind == kind and x is not b for x in chains.leaves(c.blocks, True)):
            return "⚠ '보정' 탭 블록 목록에도 켜져 있어서 두 번 걸려요."
        return ""

    def _vital_text(self, b) -> str:
        """켰는데 안 걸리거나 서로 반대로 작용할 때 알림 글."""
        if b is None or not b.enabled:
            return ""
        if self.win.engine_outdated():
            return "⚠ 설치된 엔진이 예전 것이라 일부가 안 걸려요. 위의 '엔진 업데이트'를 눌러 주세요."
        p, out = vital.live(b.params), []
        mid = p["mid_hi_on"]
        filt = p["process"] and (mid or p["bass_on"]) or p["lc_gain"] or p["split"]      # Drive 가 키울 것
        if p["drive"] and not filt:
            out.append("Drive 는 Process 나 Intensity 를 올려야 걸려요.")
        elif not filt and not p["expander"]:
            out.append("켠 항목의 노브가 0 이라 아직 달라지는 게 없어요.")
        return " ".join(out)

    def _strong(self, why: str, kind: str) -> bool:
        """이 DSP 가 실제로 겹칠 만큼 켜져 있는지."""
        b = self.block(kind)
        if b is None or not b.enabled:
            return False
        p = b.params
        if kind == "vital":
            if why == "bass":
                return bool(p.get("bass_on", 1)) and vital.bass_up_db(p) > 2
            if why == "width":
                return vital.live(p)["expander"] >= 20
            r = vital.response_db(p, [1000.0, 4000.0, 7000.0, 10000.0])
            return float(max(r[1:]) - r[0]) > 3
        if kind == "tube":
            return tube.value(p, "clear") >= 30
        return {"deepbass": int(p.get("amount", 50)) >= 30, "virtualbass": int(p.get("harm", 50)) >= 30,
                "loudness": int(p.get("amount", 100)) >= 50}.get(kind, True)

    def _overlap(self, kind: str) -> tuple[str, str]:
        """(겹치는 이유, 알림 글). 안 겹치면 빈 글."""
        for why, text, kinds in OVERLAPS:
            if kind in kinds and self._strong(why, kind):
                others = [VITAL_WORD[why] if k == "vital" else TITLES[k] for k in kinds if k != kind and self._strong(why, k)]
                if others:
                    return why, f"⚠ {text} — {' · '.join(others)}"
        return "", ""

    def _menu_notes(self) -> dict[str, str]:
        """추가 목록에 미리 알릴 것: 켜 둔 것과 겹치는 DSP."""
        out: dict[str, str] = {}
        for why, text, kinds in OVERLAPS:
            for k in kinds:
                on = [TITLES[x] for x in kinds if x != k and self._strong(why, x)]
                if on and k not in out:
                    out[k] = f"⚠ {' · '.join(on)} — {text}"
        return out

    # ---------- 바꾸기 ----------
    def show_menu(self):
        self.menu.set_state(set(self.added()), self._menu_notes())
        w = min(900, max(640, self.width()))
        self.menu.setFixedSize(w, self.menu.layout().totalHeightForWidth(w))
        self.menu.move(self.btn_add.mapToGlobal(QPoint(0, self.btn_add.height() + 4)))
        screen = self.screen().availableGeometry()
        self.menu.move(max(screen.left(), min(self.menu.x(), screen.right() - self.menu.width())), self.menu.y())
        self.menu.show()

    def add(self, kind: str):
        """카드를 놓고 바로 켬."""
        self.toggle(kind, True)

    def remove(self, kind: str):
        c, b = self.win._chain(), self.block(kind)
        if c is None or b is None:
            return
        c.blocks.remove(b)
        self.refresh()
        self.win._refresh_chain_view()
        self.win._changed(f"{TITLES[kind]} 뺌")
        self.win._show_mode()

    def reset(self, kind: str):
        """노브를 처음 값으로 (켜고 끈 것은 그대로). 라우드니스는 재서 맞춘 기준은 두고 세기만."""
        b = self.block(kind)
        if b is None:
            return
        base = chains.default_params(kind)
        skip = {"ch"} | (set(vital.SWITCHES) if kind == "vital" else {"ref_db", "phon"} if kind == "loudness" else set())
        new = {k: v for k, v in base.items() if k not in skip}
        if all(b.params.get(k, v) == v for k, v in new.items()):
            return
        b.params.update(new)
        self.refresh()
        self._edited(f"{TITLES[kind]} 처음 값으로")

    def turn_off(self, kind: str):
        """겹침 알림의 '이쪽 끄기'. 인핸서는 겹치는 항목만."""
        why = self._overlap(kind)[0]
        if kind != "vital":
            self.toggle(kind, False)
            return
        b = self.block(kind)
        for key in VITAL_PART.get(why, ()):
            if b.params.get(key, 1):
                self.switch_vital(key, False)

    def _pick_chain(self, i: int):
        self.win.chain_cb.setCurrentIndex(i)              # '+ 장치 추가…' 도 거기서 처리
        self.chain_cb.setCurrentIndex(self.win.chain_cb.currentIndex())

    def toggle(self, kind: str, on: bool):
        c = self.win._chain()
        if c is None:
            return
        b = chains.dsp_block(c, kind)
        if b is None:
            if not on:
                return
            b = chains.Block.new(kind, **(self.win.new_loudness() if kind == "loudness" else {}))
            c.blocks.append(b)
            chains.settle_dsp(c)
        b.enabled = bool(on)
        if kind == "vital" and on and not any(b.params.get(k, 1) for k in vital.SWITCHES):
            b.params.update({k: 1 for k in vital.SWITCHES})
        self.refresh()
        self.win._refresh_chain_view()
        loud = kind == "deepbass" and on and not (self.win.setup.preamp_auto or self.win.setup.limiter)
        self.win._changed(f"{TITLES[kind]} {'켬' if on else '끔'}" + (" — 큰 소리에서 깨지면 왼쪽 프리앰프의 '자동'을 켜세요" if loud else ""))

    def switch_vital(self, key: str, on: bool):
        """인핸서 항목 하나 켜고 끄기. 하나라도 켜져 있으면 인핸서가 켜진 것."""
        c = self.win._chain()
        if c is None:
            return
        b = chains.dsp_block(c, "vital")
        if b is None:
            b = chains.Block.new("vital")
            b.enabled = False
            c.blocks.append(b)
            chains.settle_dsp(c)
        if not b.enabled:                                 # 다 꺼져 있던 것: 누른 것만 켬
            b.params.update({k: 0 for k in vital.SWITCHES})
        b.params[key] = int(on)
        b.enabled = any(b.params.get(k, 1) for k in vital.SWITCHES)
        self.refresh()
        self.win._refresh_chain_view()
        self.win._changed(f"{TITLES['vital']} · {vital.SWITCHES[key][0]} {'켬' if on else '끔'}")

    def _edited(self, msg: str = ""):
        self._show_warns()
        self.win._changed(msg)
        self.win._show_mode()                             # 모드에 저장 안 한 것 표시
        self._timer.start()

    # ---------- 그래프 ----------
    def _view_setup(self) -> chains.Setup | None:
        """그래프로 잴 것: 이 장치에 걸리는 DSP 만 ('모든 장치' + 그 장치)."""
        c, s = self.win._chain(), self.win.setup
        if c is None or not s.enabled or s.vst_bypass:
            return None
        out = []
        main = s.main_chain()
        for ch in ([main] if c is main else [main, c]):
            if ch.enabled:
                out += [chains.Block(b.kind, dict(b.params)) for b in (chains.dsp_block(ch, k) for k in chains.DSP_KINDS)
                        if b is not None and b.enabled]
        for i, b in enumerate(out):
            b.id = f"{b.kind}{i}"                         # 폴더 이름이 그대로라 리버브 WAV 를 다시 안 만듦
        return chains.Setup(chains=[chains.Chain(blocks=out)]) if out else None

    def update_graph(self):
        if not self.isVisible():
            return
        self._gen += 1
        s = self._view_setup()
        if s is None:
            self._draw(None, "전역 EQ 가 꺼져 있어요 — 원음이에요." if not self.win.setup.enabled else
                       "바이패스 중이에요." if self.win.setup.vst_bypass else "켠 DSP 가 없어요.")
            return
        if engine_ctl.check_exe() is None:
            self._draw(None, "엔진 검사 도구가 없어서 그래프를 못 그려요.")
            return
        if self._running:
            self._again = True
            return
        self._running, gen = True, self._gen
        c = self.win._chain()
        folder, guid = Path(paths.user_dir()) / "dsp_view", c.device if c is not None else ""

        def job():
            from ..core import apo_response as ar
            from ..core.fr import GRID
            folder.mkdir(parents=True, exist_ok=True)
            text, _notes = chains.build_text(s, folder)
            (folder / VIEW_FILE).write_text(text, "utf-8")
            return ar.engine_response(folder / VIEW_FILE, GRID, guid, 2)

        def done(res, err):
            self._running = False
            if self._again:
                self._again = False
                self.update_graph()
            elif gen == self._gen:
                db, msg = res if res else (None, str(err))
                self._draw(db, f"엔진으로 재지 못했어요: {msg}" if db is None else "")
        self.win._run_bg(job, done)

    def _draw(self, db: dict | None, note: str):
        self.graph_lb.setText(note)
        self.plot.set_curve("same", db["L"] if db else None, theme.ACCENT, 2.6, name="같은 쪽 (왼→왼)", fill=True)
        cross = db.get("LR") if db else None
        if cross is not None and float(cross.max()) <= self.win.CROSS_FLOOR:
            cross = None
        self.plot.set_curve("cross", cross, theme.BLUE, 1.6, dash=True, name="반대쪽으로 (왼→오)")

    def _check_volume(self):
        b = self.block("loudness")
        if b is None or not b.enabled:
            return
        v = LoudnessEditor.read_volume(self.win._volume_device())
        if v is not None and (self._last_volume is None or abs(v - self._last_volume) >= 0.3):
            self._last_volume = v
            self._timer.start()

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh()
        self._vol_timer.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._vol_timer.stop()
