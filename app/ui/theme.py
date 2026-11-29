"""앱 전체 테마 (애플 뮤직 느낌의 밝은 테마). 색은 여기서만 정하고 다른 파일은 이 상수를 씀."""
from __future__ import annotations

# ---- 색 ----
BG = "#FFFFFF"            # 본문
SIDEBAR = "#F5F5F7"       # 사이드바 · 상단 바
CARD = "#FAFAFC"          # 묶음 상자
FILL = "#EBEBEF"          # 기본 버튼
FILL_HOVER = "#E1E1E6"
FILL_PRESS = "#D5D5DB"
LINE = "#E3E3E8"          # 구분선
BORDER = "#CFCFD6"        # 입력칸 테두리

TEXT = "#1D1D1F"          # 본문 글자
TEXT2 = "#48484D"         # 보조 글자 (흰 바탕 대비 8:1 — 옅은 회색 안 씀)
TEXT3 = "#6E6E73"         # 비활성 글자 (4.9:1, 비활성이어도 읽힘)

ACCENT = "#DD4B5C"        # 애플 뮤직 빨강보다 채도 조금 낮춘 로즈
ACCENT_HOVER = "#CF4152"
ACCENT_PRESS = "#BB3A4A"
ACCENT_SOFT = "#FAE3E6"

GREEN = "#1E7F36"
ORANGE = "#B04F00"
RED = "#D70015"
BLUE = "#0062C4"

FONT_FAMILIES = ["Segoe UI", "Noto Sans KR", "Malgun Gothic"]   # 영문은 Segoe, 한글은 Noto → 맑은 고딕


def _qss(icons: str) -> str:
    return f"""
* {{ color: {TEXT}; }}
QMainWindow, QDialog {{ background: {BG}; }}
QWidget#content {{ background: {BG}; }}
QToolTip {{ background: {TEXT}; color: white; border: none; padding: 6px 9px; border-radius: 6px; }}

/* ---- 사이드바 ---- */
QWidget#sidebar {{ background: {SIDEBAR}; border-right: 1px solid {LINE}; }}
QLabel#appTitle {{ font-size: 19px; font-weight: 700; color: {TEXT}; padding: 4px 10px 0 10px; }}
QLabel#appSub {{ font-size: 12px; color: {TEXT2}; padding: 0 10px 10px 10px; }}
QLabel#navHeader {{ font-size: 11px; font-weight: 600; color: {TEXT3}; padding: 10px 10px 4px 10px; }}
QListWidget#nav {{ background: transparent; border: none; outline: 0; padding: 0; }}
QListWidget#nav::item {{ padding: 9px 10px; margin: 1px 0; border-radius: 8px; color: {TEXT}; }}
QListWidget#nav::item:hover:!selected {{ background: {FILL}; }}
QListWidget#nav::item:selected {{ background: {ACCENT}; color: white; }}

/* ---- 상단 바 ---- */
QWidget#topbar {{ background: {SIDEBAR}; border-bottom: 1px solid {LINE}; }}
QLabel[role="muted"] {{ color: {TEXT2}; font-size: 12px; }}

/* ---- 글자 ---- */
QLabel {{ background: transparent; }}
QLabel[role="hint"] {{ color: {TEXT2}; }}
QLabel[role="heading"] {{ font-size: 16px; font-weight: 700; margin-top: 6px; }}
QLabel[role="title"] {{ font-size: 18px; font-weight: 700; }}

/* ---- 버튼 ---- */
QPushButton {{
    background: {FILL}; color: {TEXT}; border: none; border-radius: 8px;
    padding: 7px 12px; min-height: 18px;
}}
QPushButton:hover {{ background: {FILL_HOVER}; }}
QPushButton:pressed {{ background: {FILL_PRESS}; }}
QPushButton:checked {{ background: {ACCENT}; color: white; }}
QPushButton:checked:hover {{ background: {ACCENT_HOVER}; }}
QPushButton:disabled {{ background: #F2F2F5; color: {TEXT3}; }}
QPushButton[role="small"] {{ padding: 4px 0; font-size: 14px; font-weight: 600; }}
QPushButton[role="primary"] {{ background: {ACCENT}; color: white; font-weight: 600; padding: 8px 18px; }}
QPushButton[role="primary"]:hover {{ background: {ACCENT_HOVER}; }}
QPushButton[role="primary"]:pressed {{ background: {ACCENT_PRESS}; }}
QPushButton[role="primary"]:disabled {{ background: #EDC0C6; color: white; }}

/* ---- 입력 ---- */
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {{
    background: white; border: 1px solid {BORDER}; border-radius: 8px; padding: 5px 9px; min-height: 18px;
    selection-background-color: {ACCENT}; selection-color: white;
}}
QComboBox:hover, QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: #B4B4BC; }}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 1px solid {ACCENT}; }}
QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ background: #F6F6F8; color: {TEXT3}; }}
QComboBox {{ padding-right: 26px; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 24px; border: none; }}
QComboBox::down-arrow {{ image: url("{icons}/down.svg"); width: 10px; height: 6px; }}
QSpinBox, QDoubleSpinBox {{ padding-right: 22px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border; subcontrol-position: top right; width: 20px; border: none;
    border-top-right-radius: 8px; background: transparent; margin-top: 2px;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; subcontrol-position: bottom right; width: 20px; border: none;
    border-bottom-right-radius: 8px; background: transparent; margin-bottom: 2px;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: {FILL}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url("{icons}/up.svg"); width: 9px; height: 6px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url("{icons}/down.svg"); width: 9px; height: 6px; }}
QComboBox QAbstractItemView {{
    background: white; border: 1px solid {BORDER}; outline: 0; padding: 4px;
    selection-background-color: {ACCENT_SOFT}; selection-color: {TEXT};
}}
QPlainTextEdit, QTextEdit {{
    background: white; border: 1px solid {BORDER}; border-radius: 10px; padding: 6px;
    selection-background-color: {ACCENT}; selection-color: white;
}}

QCheckBox {{ spacing: 8px; background: transparent; }}
QCheckBox:disabled {{ color: {TEXT3}; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px; border: 1px solid #BDBDC4; background: white; }}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url("{icons}/check.svg"); }}
QCheckBox::indicator:disabled {{ background: #F2F2F5; border-color: {LINE}; }}

QSlider::groove:horizontal {{ height: 4px; background: #D6D6DC; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    background: white; border: 1px solid #C2C2C9; width: 16px; height: 16px; margin: -7px 0; border-radius: 9px;
}}
QSlider::handle:horizontal:hover {{ border-color: {ACCENT}; }}

/* ---- 목록 · 표 ---- */
QListWidget {{
    background: white; border: 1px solid {LINE}; border-radius: 12px; padding: 5px; outline: 0;
}}
QListWidget::item {{ padding: 7px 9px; border-radius: 7px; }}
QListWidget::item:hover:!selected {{ background: #F2F2F5; }}
QListWidget::item:selected {{ background: {ACCENT_SOFT}; color: {TEXT}; }}

QTableWidget {{
    background: white; border: 1px solid {LINE}; border-radius: 12px; gridline-color: #EEEEF2; outline: 0;
    selection-background-color: {ACCENT_SOFT}; selection-color: {TEXT};
}}
QHeaderView::section {{
    background: {SIDEBAR}; color: {TEXT2}; border: none; border-bottom: 1px solid {LINE};
    padding: 7px 6px; font-weight: 600;
}}
QTableCornerButton::section {{ background: {SIDEBAR}; border: none; }}

/* ---- 묶음 ---- */
QGroupBox {{
    background: {CARD}; border: 1px solid {LINE}; border-radius: 12px;
    margin-top: 24px; padding: 14px 12px 10px 12px;
}}
QGroupBox::title {{
    subcontrol-origin: margin; subcontrol-position: top left; left: 6px; top: 2px;
    padding: 0 4px; color: {TEXT}; font-weight: 700;
}}
QTabWidget::pane {{ border: none; background: {BG}; }}
QTabBar::tab {{ background: {FILL}; border-radius: 7px; padding: 6px 14px; margin-right: 4px; }}
QTabBar::tab:selected {{ background: {ACCENT}; color: white; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QSplitter::handle {{ background: {LINE}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QSplitter#deviceSplit::handle:horizontal {{ width: 6px; background: transparent; border-left: 1px solid {LINE}; margin: 0 2px; }}
QSplitter#deviceSplit::handle:horizontal:hover {{ background: {ACCENT}; border-left: none; }}
QFrame[frameShape="4"] {{ color: {LINE}; }}

QStatusBar {{ background: {SIDEBAR}; color: {TEXT2}; border-top: 1px solid {LINE}; }}
QStatusBar QLabel {{ color: {TEXT2}; }}

/* ---- 스크롤바 (얇게) ---- */
QScrollBar:vertical {{ background: transparent; width: 11px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #C7C7CC; border-radius: 3px; min-height: 30px; margin: 0 2px; }}
QScrollBar::handle:horizontal {{ background: #C7C7CC; border-radius: 3px; min-width: 30px; margin: 2px 0; }}
QScrollBar::handle:hover {{ background: #A9A9B0; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

QMenu {{ background: white; border: 1px solid {LINE}; border-radius: 8px; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 5px; }}
QMenu::item:selected {{ background: {ACCENT_SOFT}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 6px; }}
QPushButton::menu-indicator {{ image: none; width: 0; }}
QMessageBox QLabel {{ color: {TEXT}; }}
"""


def apply(app) -> None:
    """QApplication 에 테마 적용: Fusion 스타일 + 밝은 팔레트 고정(윈도 다크 모드여도 같음) + QSS."""
    from PySide6.QtGui import QColor, QFont, QPalette
    from ..core import paths

    app.setStyle("Fusion")
    f = QFont()
    f.setFamilies(FONT_FAMILIES)
    f.setPointSize(10)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(f)

    pal = QPalette()
    R = QPalette.ColorRole
    for role, c in ((R.Window, BG), (R.Base, "#FFFFFF"), (R.AlternateBase, SIDEBAR), (R.Button, FILL),
                    (R.Text, TEXT), (R.WindowText, TEXT), (R.ButtonText, TEXT), (R.ToolTipBase, TEXT),
                    (R.ToolTipText, "#FFFFFF"), (R.Highlight, ACCENT), (R.HighlightedText, "#FFFFFF"),
                    (R.PlaceholderText, TEXT3), (R.Link, BLUE), (R.Mid, BORDER), (R.Midlight, LINE)):
        pal.setColor(role, QColor(c))
    G = QPalette.ColorGroup.Disabled
    for role in (R.Text, R.WindowText, R.ButtonText):
        pal.setColor(G, role, QColor(TEXT3))
    app.setPalette(pal)

    app.setStyleSheet(_qss((paths.assets_dir() / "ui").as_posix()))


def role(widget, name: str):
    """QSS 의 [role="..."] 규칙을 붙임 (primary / small / hint / heading / title / muted)."""
    widget.setProperty("role", name)
    return widget
