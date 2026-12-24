"""
메인 창 오른쪽 빠른 칸 (접고 펼 수 있음): 처음 쓰는 사람은 여기만.
  장치 상태 → Auto EQ (기기 찾기 창 → 타겟 창) → AI EQ (말로 부탁) → 개인화 보정 열기.
고르면 'Auto EQ' 블록이 생기거나 바뀜 (창이 on_search 로 처리).
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QScrollArea, QToolButton, QFrame)

from ..core import ui_prefs
from .common import hint, hline, section
from . import theme
from .theme import role


class QuickPanel(QWidget):
    WIDTH = 290

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("quickPanel")
        self.on_search = lambda: None
        self.on_open_personal = lambda: None
        self.on_import_personal = lambda: None
        self.on_open_autoeq = lambda: None
        self.on_open_phone = lambda: None
        self.on_open_ai = lambda: None

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.btn_fold = QToolButton()
        self.btn_fold.setObjectName("foldButton")
        self.btn_fold.setAutoRaise(True)
        self.btn_fold.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fold.setFixedSize(14, 96)                 # 얇고 긴 손잡이 — 칸 높이 한가운데
        outer.addWidget(self.btn_fold, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addSpacing(4)

        self.body = QFrame()
        self.body.setObjectName("card")
        self.body.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.body.setFixedWidth(self.WIDTH)
        inner = QWidget()                                  # 창이 낮으면 스크롤 (이 칸 때문에 창이 못 줄어들지 않게)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(inner)
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(0, 1, 0, 1)                  # 카드 테두리는 가리지 않게
        bl.addWidget(area)
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(theme.SP3, theme.SP3, theme.SP3, theme.SP3)
        lay.setSpacing(theme.SP2)
        outer.addWidget(self.body)

        def split():
            """묶음 사이 옅은 줄."""
            lay.addSpacing(theme.SP1)
            lay.addWidget(hline())
            lay.addSpacing(theme.SP1)

        # ---- 장치 ----
        lay.addWidget(section("장치"))
        self.dev_lb = QLabel("")
        self.dev_lb.setWordWrap(True)
        role(self.dev_lb, "hint")
        lay.addWidget(self.dev_lb)
        self.btn_connect = QPushButton("장치 연결…")
        role(self.btn_connect, "soft")
        lay.addWidget(self.btn_connect)

        # ---- Auto EQ ----
        split()
        lay.addWidget(section("Auto EQ"))
        lay.addWidget(hint("내 헤드폰·이어폰을 찾으면, 타겟을 고르고 바로 적용돼요."))
        self.btn_search = QPushButton("헤드폰 · 이어폰 찾기…")
        role(self.btn_search, "primary")
        self.btn_search.setToolTip("기기 이름으로 측정을 찾거나 PC 의 측정 파일을 골라요")
        lay.addWidget(self.btn_search)
        self.btn_more = QPushButton("Auto EQ 자세히…")
        self.btn_more.setToolTip("측정 · 타겟 · AutoEQ 범위 · 필터를 크게 보고 고쳐요")
        lay.addWidget(self.btn_more)

        # ---- AI EQ ----
        split()
        lay.addWidget(section("AI EQ"))
        lay.addWidget(hint("'보컬을 앞으로'처럼 말하면 AI 가 필터를 제안해요."))
        self.btn_ai = QPushButton("AI 에게 부탁하기…")
        role(self.btn_ai, "soft")
        self.btn_ai.setToolTip("미리 보고 적용해요. API 키가 없어도 복사해서 다른 AI 채팅에 쓸 수 있어요.")
        lay.addWidget(self.btn_ai)

        # ---- 개인화 ----
        split()
        lay.addWidget(section("개인화 보정"))
        lay.addWidget(hint("소리를 비교하며 내 귀와 취향에 맞춰요. 저장한 프로필은 '가져오기'로 걸어요."))
        self.btn_personal = QPushButton("개인화 보정 열기 →")
        role(self.btn_personal, "soft")
        lay.addWidget(self.btn_personal)
        self.btn_import = QPushButton("개인화 프로필 가져오기 ▾")
        self.btn_import.setToolTip("개인화 창에서 저장한 프로필을 지금 장치의 블록으로 넣어요")
        lay.addWidget(self.btn_import)

        # ---- 폰 ----
        split()
        lay.addWidget(section("폰"))
        self.btn_phone = QPushButton("폰으로 보정값 보내기")
        self.btn_phone.setToolTip("같은 와이파이의 폰 앱으로 Auto EQ · 개인화 보정을 보내요")
        lay.addWidget(self.btn_phone)
        lay.addStretch(1)

        self.btn_fold.clicked.connect(lambda: self.set_open(not self.body.isVisible()))
        self.btn_search.clicked.connect(lambda: self.on_search())
        self.btn_more.clicked.connect(lambda: self.on_open_autoeq())
        self.btn_personal.clicked.connect(lambda: self.on_open_personal())
        self.btn_import.clicked.connect(lambda: self.on_import_personal())
        self.btn_phone.clicked.connect(lambda: self.on_open_phone())
        self.btn_ai.clicked.connect(lambda: self.on_open_ai())
        self.set_open(bool(ui_prefs.get("quick_panel_open", True)), save=False)

    # ---------- 접기 ----------
    def set_open(self, on: bool, save: bool = True):
        self.body.setVisible(on)
        self.btn_fold.setText("▸" if on else "◂")
        self.btn_fold.setToolTip("빠른 칸 접기" if on else "빠른 칸 펼치기 (장치 · Auto EQ · AI EQ · 개인화)")
        if save:
            ui_prefs.put("quick_panel_open", bool(on))

    def is_open(self) -> bool:
        return self.body.isVisible()

    # ---------- 장치 ----------
    def set_device(self, text: str, connect_text: str | None, attached: bool = False, first: bool = False):
        self.dev_lb.setText(text)
        self.btn_connect.setVisible(connect_text is not None)
        if connect_text:
            self.btn_connect.setText(connect_text)
            for b, r in ((self.btn_connect, "ghost" if attached else "primary" if first else "soft"),
                         (self.btn_search, "soft" if first else "primary")):      # 처음엔 '장치 연결'이 먼저 할 일
                role(b, r)
                b.style().unpolish(b)
                b.style().polish(b)
