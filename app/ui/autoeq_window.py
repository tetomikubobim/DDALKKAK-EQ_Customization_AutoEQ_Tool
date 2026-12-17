"""
Auto EQ 창: 측정값 · 타겟 · AutoEQ · 필터. 메인 창의 'Auto EQ' 블록 설정 · 오른쪽 빠른 칸에서 엶.
자기 상태(AppState)를 쓰고, 내용은 고른 Auto EQ 블록에 저장됨 (개인화 창과는 따로).
"""
from __future__ import annotations

from PySide6.QtWidgets import QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel

from ..core import paths
from . import theme
from .theme import role


class AutoEqWindow(QMainWindow):
    def __init__(self, device_tab, open_personal=None):
        super().__init__()
        self.setWindowTitle(f"{paths.APP_TITLE} — Auto EQ")
        self.resize(1440, 860)
        self.device_tab = device_tab
        self.state = device_tab.state
        from .common import EditGuard
        self.edit_guard = EditGuard(self, self.state)
        central = QWidget()
        central.setObjectName("content")
        lay = QVBoxLayout(central)
        lay.setContentsMargins(theme.PAGE_MARGIN, 14, theme.PAGE_MARGIN, 14)
        lay.setSpacing(theme.SP3)
        top = QHBoxLayout()
        t = QLabel("Auto EQ")
        t.setObjectName("appTitle")
        top.addWidget(t)
        sub = QLabel("측정값을 불러오고 타겟을 고르면 헤드폰·이어폰 보정 필터를 만들어요. 고치면 메인 창에서 고른 'Auto EQ' 블록에 바로 들려요.")
        role(sub, "hint")
        top.addWidget(sub, 1)
        self.btn_personal = QPushButton("개인화 보정 열기 →")
        role(self.btn_personal, "soft")
        top.addWidget(self.btn_personal)
        lay.addLayout(top)
        lay.addWidget(device_tab, 1)
        self.setCentralWidget(central)
        if open_personal is not None:
            self.btn_personal.clicked.connect(open_personal)

