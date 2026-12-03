"""앱 전체 테마 (애플 뮤직 느낌의 밝은 테마). 색은 여기서만 정하고 다른 파일은 이 상수를 씀."""
from __future__ import annotations

# ---- 색 ----
BG = "#F6F6F8"            # 본문 바탕 (카드가 떠 보이게 아주 옅은 회색)
SURFACE = "#FFFFFF"       # 카드 · 상단 바 · 입력칸
SIDEBAR = "#EFEFF3"       # 사이드바
CARD = "#FFFFFF"          # 묶음 상자 (= 카드)
FILL = "#EFEFF3"          # 옅은 채움 (호버·비활성·표 머리)
FILL_HOVER = "#E6E6EB"
FILL_PRESS = "#DADADF"
LINE = "#E4E4EA"          # 구분선 · 카드 테두리
BORDER = "#D4D4DB"        # 입력칸 · 보조 버튼 테두리
BORDER_HOVER = "#B9B9C1"

TEXT = "#1D1D1F"          # 본문 글자
TEXT2 = "#48484D"         # 보조 글자 (흰 바탕 대비 8:1 — 옅은 회색 안 씀)
TEXT3 = "#6E6E73"         # 비활성 글자 (4.9:1, 비활성이어도 읽힘)

ACCENT = "#DD4B5C"        # 애플 뮤직 빨강보다 채도 조금 낮춘 로즈
ACCENT_HOVER = "#CF4152"
ACCENT_PRESS = "#BB3A4A"
ACCENT_SOFT = "#FBE7EA"
ACCENT_SOFT2 = "#F7D3D9"  # 옅은 로즈 호버

ORANGE_SOFT = "#FFF4E5"   # 주의 안내 바탕
BLUE_SOFT = "#EAF2FC"     # 정보 안내 바탕

# ---- 간격 · 모서리 (레이아웃에서 같이 씀) ----
SP1, SP2, SP3, SP4, SP5 = 4, 8, 12, 16, 24
RADIUS = 10               # 버튼 · 입력칸
RADIUS_CARD = 14
PAGE_MARGIN = 22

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
QToolTip {{ background: {TEXT}; color: white; border: none; padding: 7px 10px; border-radius: 7px; }}

/* ---- 사이드바 ---- */
QWidget#sidebar {{ background: {SIDEBAR}; border-right: 1px solid {LINE}; }}
QLabel#appTitle {{ font-size: 20px; font-weight: 800; color: {TEXT}; padding: 4px 10px 0 10px; }}
QLabel#appSub {{ font-size: 11px; color: {TEXT3}; padding: 0 10px 12px 10px; }}
QLabel#navHeader {{ font-size: 11px; font-weight: 700; color: {TEXT3}; padding: 12px 10px 6px 10px; }}
QListWidget#nav {{ background: transparent; border: none; outline: 0; padding: 0; }}
QListWidget#nav::item {{ padding: 10px 12px; margin: 2px 0; border-radius: {RADIUS}px; color: {TEXT2}; }}
QListWidget#nav::item:hover:!selected {{ background: {FILL_HOVER}; color: {TEXT}; }}
QListWidget#nav::item:selected {{ background: {SURFACE}; color: {ACCENT}; font-weight: 700;
                                  border: 1px solid {LINE}; }}

/* ---- 상단 바 ---- */
QWidget#topbar {{ background: {SURFACE}; border-bottom: 1px solid {LINE}; }}
QLabel[role="muted"] {{ color: {TEXT3}; font-size: 12px; }}

/* ---- 글자 ---- */
QLabel {{ background: transparent; }}
QLabel[role="hint"] {{ color: {TEXT2}; font-size: 12px; }}
QLabel[role="heading"] {{ font-size: 20px; font-weight: 800; margin: 2px 0 2px 0; }}
QLabel[role="section"] {{ font-size: 14px; font-weight: 700; }}
QLabel[role="title"] {{ font-size: 17px; font-weight: 700; }}
QLabel[role="callout"] {{ color: {ORANGE}; background: {ORANGE_SOFT}; border: 1px solid #F6DDBA;
                         border-radius: {RADIUS}px; padding: 9px 12px; font-weight: 600; }}
QLabel[role="info"] {{ color: {BLUE}; background: {BLUE_SOFT}; border: 1px solid #CFE0F5;
                      border-radius: {RADIUS}px; padding: 9px 12px; }}
QLabel[role="help"] {{ color: {TEXT3}; font-weight: 700; }}
QLabel[role="help"]:hover {{ color: {ACCENT}; }}

/* ---- 버튼: 기본 = 흰 바탕 + 테두리 (보조), primary = 로즈 채움, ghost = 글자만, danger = 빨강 글자 ---- */
QPushButton {{
    background: {SURFACE}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: {RADIUS}px;
    padding: 6px 14px; min-height: 20px;
}}
QPushButton:hover {{ background: {FILL}; border-color: {BORDER_HOVER}; }}
QPushButton:pressed {{ background: {FILL_PRESS}; }}
QPushButton:checked {{ background: {ACCENT}; color: white; border-color: {ACCENT}; }}
QPushButton:checked:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
QPushButton:disabled {{ background: {FILL}; color: #A1A1A8; border-color: {FILL}; }}
QPushButton[role="small"] {{ padding: 4px 0; font-size: 14px; font-weight: 700; }}
QPushButton[role="primary"] {{
    background: {ACCENT}; color: white; font-weight: 700; padding: 7px 18px; border: 1px solid {ACCENT};
}}
QPushButton[role="primary"]:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
QPushButton[role="primary"]:pressed {{ background: {ACCENT_PRESS}; }}
QPushButton[role="primary"]:disabled {{ background: #EEC3C9; color: white; border-color: #EEC3C9; }}
QPushButton[role="soft"] {{ background: {ACCENT_SOFT}; color: {ACCENT_PRESS}; border: 1px solid {ACCENT_SOFT}; font-weight: 600; }}
QPushButton[role="soft"]:hover {{ background: {ACCENT_SOFT2}; border-color: {ACCENT_SOFT2}; }}
QPushButton[role="ghost"] {{ background: transparent; border: 1px solid transparent; color: {TEXT2}; }}
QPushButton[role="ghost"]:hover {{ background: {FILL}; color: {TEXT}; }}
QPushButton[role="danger"] {{ color: {RED}; }}
QPushButton[role="danger"]:hover {{ background: #FDECEE; border-color: #F3B8BF; }}
QPushButton[role="soft"]:disabled, QPushButton[role="danger"]:disabled {{ background: {FILL}; color: #A1A1A8; border-color: {FILL}; }}
QPushButton[role="ghost"]:disabled {{ background: transparent; color: #B4B4BA; border-color: transparent; }}
QPushButton[role="soft"]:checked, QPushButton[role="ghost"]:checked {{ background: {ACCENT}; color: white; border-color: {ACCENT}; }}

QWidget#actRow QPushButton {{ padding: 6px 11px; }}
QWidget#peqRow {{ border-radius: 8px; }}
QWidget#peqRow[selected="true"] {{ background: {ACCENT_SOFT}; }}
QPushButton#bigBtn {{ font-size: 15px; padding: 11px 30px; border-radius: 12px; }}

/* ---- 입력 ---- */
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {{
    background: {SURFACE}; border: 1px solid {BORDER}; border-radius: {RADIUS}px; padding: 5px 10px; min-height: 20px;
    selection-background-color: {ACCENT}; selection-color: white;
}}
QComboBox:hover, QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {BORDER_HOVER}; }}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 1px solid {ACCENT}; }}
QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{ background: {FILL}; color: {TEXT3}; }}
QComboBox {{ padding-right: 28px; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 26px; border: none; }}
QComboBox::down-arrow {{ image: url("{icons}/down.svg"); width: 10px; height: 6px; }}
QSpinBox, QDoubleSpinBox {{ padding-right: 22px; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border; subcontrol-position: top right; width: 20px; border: none;
    border-top-right-radius: {RADIUS}px; background: transparent; margin-top: 2px;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border; subcontrol-position: bottom right; width: 20px; border: none;
    border-bottom-right-radius: {RADIUS}px; background: transparent; margin-bottom: 2px;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{ background: {FILL}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url("{icons}/up.svg"); width: 9px; height: 6px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url("{icons}/down.svg"); width: 9px; height: 6px; }}
QComboBox QAbstractItemView {{
    background: {SURFACE}; border: 1px solid {BORDER}; outline: 0; padding: 4px;
    selection-background-color: {ACCENT_SOFT}; selection-color: {TEXT};
}}
QPlainTextEdit, QTextEdit {{
    background: {SURFACE}; border: 1px solid {LINE}; border-radius: {RADIUS_CARD}px; padding: 8px;
    selection-background-color: {ACCENT}; selection-color: white;
}}

QCheckBox {{ spacing: 8px; background: transparent; }}
QCheckBox:disabled {{ color: {TEXT3}; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px; border: 1px solid {BORDER}; background: {SURFACE}; }}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; image: url("{icons}/check.svg"); }}
QCheckBox::indicator:disabled {{ background: {FILL}; border-color: {LINE}; }}

QSlider::groove:horizontal {{ height: 4px; background: #DCDCE2; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::sub-page:horizontal:disabled {{ background: #CFCFD6; }}
QSlider::handle:horizontal {{
    background: white; border: 1px solid #C2C2C9; width: 16px; height: 16px; margin: -7px 0; border-radius: 9px;
}}
QSlider::handle:horizontal:hover {{ border-color: {ACCENT}; }}

/* ---- 목록 · 표 ---- */
QListWidget {{
    background: {SURFACE}; border: 1px solid {LINE}; border-radius: {RADIUS_CARD}px; padding: 6px; outline: 0;
}}
QListWidget::item {{ padding: 8px 10px; border-radius: 8px; }}
QListWidget::item:hover:!selected {{ background: {FILL}; }}
QListWidget::item:selected {{ background: {ACCENT_SOFT}; color: {TEXT}; }}

QTableWidget {{
    background: {SURFACE}; border: 1px solid {LINE}; border-radius: {RADIUS_CARD}px; gridline-color: #F0F0F4; outline: 0;
    selection-background-color: {ACCENT_SOFT}; selection-color: {TEXT};
}}
QHeaderView::section {{
    background: {FILL}; color: {TEXT2}; border: none; border-bottom: 1px solid {LINE};
    padding: 7px 6px; font-weight: 700; font-size: 12px;
}}
QTableCornerButton::section {{ background: {FILL}; border: none; }}

/* ---- 묶음 = 카드 (제목이 카드 안쪽 위에) ---- */
QGroupBox {{
    background: {CARD}; border: 1px solid {LINE}; border-radius: {RADIUS_CARD}px;
    margin-top: 0px; padding: 38px 14px 12px 14px;
}}
QGroupBox::title {{
    subcontrol-origin: padding; subcontrol-position: top left; left: 14px; top: 12px;
    padding: 0; color: {TEXT}; font-weight: 700; font-size: 14px;
}}
QFrame#card {{ background: {CARD}; border: 1px solid {LINE}; border-radius: {RADIUS_CARD}px; }}
QTabWidget::pane {{ border: none; background: {BG}; }}
QTabBar::tab {{ background: {FILL}; border-radius: 8px; padding: 6px 14px; margin-right: 4px; }}
QTabBar::tab:selected {{ background: {ACCENT}; color: white; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 8px; }}
QSplitter::handle:vertical {{ height: 8px; }}
QSplitter#deviceSplit::handle:horizontal {{ width: 10px; background: transparent; }}
QSplitter#deviceSplit::handle:horizontal:hover {{ background: {ACCENT_SOFT}; }}
QFrame[frameShape="4"] {{ color: {LINE}; }}

QStatusBar {{ background: {SURFACE}; color: {TEXT2}; border-top: 1px solid {LINE}; }}
QStatusBar QLabel {{ color: {TEXT2}; }}

/* ---- 스크롤바 (얇게) ---- */
QScrollBar:vertical {{ background: transparent; width: 11px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #C7C7CC; border-radius: 3px; min-height: 30px; margin: 0 2px; }}
QScrollBar::handle:horizontal {{ background: #C7C7CC; border-radius: 3px; min-width: 30px; margin: 2px 0; }}
QScrollBar::handle:hover {{ background: #A9A9B0; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

QMenu {{ background: {SURFACE}; border: 1px solid {LINE}; border-radius: {RADIUS}px; padding: 5px; }}
QMenu::item {{ padding: 7px 20px; border-radius: 6px; }}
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
    for role, c in ((R.Window, BG), (R.Base, "#FFFFFF"), (R.AlternateBase, FILL), (R.Button, SURFACE),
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
    """QSS 의 [role="..."] 규칙을 붙임.
    버튼: primary(로즈 채움) / soft(옅은 로즈) / ghost(글자만) / danger(빨강 글자) / small. 기본은 흰 바탕 + 테두리.
    글자: heading(페이지 제목) / section(카드·묶음 제목) / title(진행 중 제목) / hint / muted / callout(주의) / info / help(ⓘ)."""
    widget.setProperty("role", name)
    return widget
