"""앱 전체 테마 (애플 뮤직 느낌의 밝은 테마). 색은 여기서만 정하고 다른 파일은 이 상수를 씀."""
from __future__ import annotations

# ---- 색 (밝게 / 어둡게). 기본은 Windows 설정을 따름. 다른 파일은 theme.X 를 쓸 때 읽음 ----
LIGHT = dict(
    BG="#F6F6F8",            # 본문 바탕 (카드가 떠 보이게 아주 옅은 회색)
    SURFACE="#FFFFFF",       # 카드 · 상단 바 · 입력칸
    SIDEBAR="#EFEFF3",       # 사이드바
    CARD="#FFFFFF",          # 묶음 상자 (= 카드)
    FILL="#EFEFF3",          # 옅은 채움 (호버·비활성·표 머리)
    FILL_HOVER="#E6E6EB",
    FILL_PRESS="#DADADF",
    LINE="#E4E4EA",          # 구분선 · 카드 테두리
    BORDER="#D4D4DB",        # 입력칸 · 보조 버튼 테두리
    BORDER_HOVER="#B9B9C1",
    TEXT="#1D1D1F",          # 본문 글자
    TEXT2="#48484D",         # 보조 글자 (흰 바탕 대비 8:1 — 옅은 회색 안 씀)
    TEXT3="#6E6E73",         # 비활성 글자 (4.9:1, 비활성이어도 읽힘)
    TEXT_OFF="#A1A1A8",      # 꺼진 버튼 글자
    TEXT_GHOST_OFF="#B4B4BA",
    ACCENT="#DD4B5C",        # 애플 뮤직 빨강보다 채도 조금 낮춘 로즈
    ACCENT_HOVER="#CF4152",
    ACCENT_PRESS="#BB3A4A",
    ACCENT_SOFT="#FBE7EA",
    ACCENT_SOFT2="#F7D3D9",  # 옅은 로즈 호버
    ACCENT_OFF="#EEC3C9",    # 꺼진 primary 버튼
    ACCENT_TOP="#EA6878",    # 채운 버튼 · 노브 호의 밝은 쪽 (위에서 아래로 ACCENT 까지)
    ACCENT_TEXT="#B53547",   # 옅은 로즈 바탕 위 글자
    KNOB_TOP="#FFFFFF",      # 노브 몸통 (위 → 아래)
    KNOB_BOTTOM="#E9E9EF",
    ORANGE_SOFT="#FFF4E5",   # 주의 안내 바탕
    ORANGE_LINE="#F6DDBA",
    BLUE_SOFT="#EAF2FC",     # 정보 안내 바탕
    BLUE_LINE="#CFE0F5",
    RED_SOFT="#FDECEE",
    RED_LINE="#F3B8BF",
    GRID="#F0F0F4",          # 표 격자
    GROOVE="#DCDCE2",        # 슬라이더 홈
    GROOVE_OFF="#CFCFD6",
    HANDLE="#FFFFFF",
    HANDLE_LINE="#C2C2C9",
    SCROLL="#C7C7CC",
    SCROLL_HOVER="#A9A9B0",
    TIP_BG="#1D1D1F",
    TIP_TEXT="#FFFFFF",
    PLOT_BG="#FFFFFF",       # 그래프
    PLOT_AXIS="#B4B4BC",
    INK="#111111",           # 그래프의 측정치 선
    GRAY_CURVE="#8E8E93",    # 그래프의 보조 선 (EQ · 타겟)
    GREEN="#1E7F36",
    ORANGE="#B04F00",
    RED="#D70015",
    BLUE="#0062C4",
    PICK="#C27A00",          # 그래프에서 고른 블록만의 선 (EQ 왼쪽 = ACCENT · 오른쪽 = BLUE 와 안 겹치게)
)
DARK = dict(
    BG="#161618", SURFACE="#2A2A2D", SIDEBAR="#1F1F22", CARD="#232326",
    FILL="#313135", FILL_HOVER="#3A3A3F", FILL_PRESS="#46464B",
    LINE="#36363B", BORDER="#47474D", BORDER_HOVER="#5E5E65",
    TEXT="#F2F2F7", TEXT2="#C9C9CF", TEXT3="#9A9AA1", TEXT_OFF="#6C6C73", TEXT_GHOST_OFF="#5E5E65",
    ACCENT="#E5566A", ACCENT_HOVER="#EE6A7C", ACCENT_PRESS="#CC4658",
    ACCENT_SOFT="#47262D", ACCENT_SOFT2="#583039", ACCENT_OFF="#5C3A40",
    ACCENT_TOP="#EC6A7C", ACCENT_TEXT="#FFA3B0", KNOB_TOP="#55555C", KNOB_BOTTOM="#303035",
    ORANGE_SOFT="#3A2D1C", ORANGE_LINE="#5A4424", BLUE_SOFT="#1C2A3B", BLUE_LINE="#2D4562",
    RED_SOFT="#3D1F23", RED_LINE="#6A2E36",
    GRID="#303034", GROOVE="#45454B", GROOVE_OFF="#38383D", HANDLE="#E8E8ED", HANDLE_LINE="#6A6A70",
    SCROLL="#4A4A50", SCROLL_HOVER="#5E5E65", TIP_BG="#3A3A3F", TIP_TEXT="#F2F2F7",
    PLOT_BG="#232326", PLOT_AXIS="#55555C", INK="#EDEDF2", GRAY_CURVE="#9A9AA1",
    GREEN="#5CCB78", ORANGE="#FFA54A", RED="#FF6B6B", BLUE="#5AA6FF", PICK="#FFC24A",
)
DARK_MODE = False
globals().update(LIGHT)

# ---- 간격 · 모서리 (레이아웃에서 같이 씀) ----
SP1, SP2, SP3, SP4, SP5 = 4, 8, 12, 16, 24
RADIUS = 10               # 버튼 · 입력칸
RADIUS_CARD = 14
PAGE_MARGIN = 22

# ---- 노래방 점수판 (밝게 · 어둡게와 상관없이 늘 어두운 무대) ----
KARA_BG, KARA_TEXT, KARA_PANEL = "#0B0912", "#FFFFFF", ("#251B3A", "#120E1E")
KARA_TIERS = {"100": ("#FFB300", "#FFF0A0"), "90": ("#FF4F81", "#FFC46B"), "70": ("#E5566A", "#FF9FC0"), "50": ("#3FA9F5", "#7DF0D8"),
              "30": ("#6C7BD9", "#A8C4FF"), "0": ("#5B6B8C", "#9FB3D1"), "none": ("#8A8FA3", "#D5D9E6")}      # (진한 색, 밝은 색)
KARA_CONFETTI = ("#FF4F81", "#FFC93C", "#4DD8C8", "#5AA6FF", "#B388FF", "#FFFFFF")

# ---- '밤의 스튜디오' 카드 (딸깍 인핸서 · 진공관. 밝게 · 어둡게와 상관없이 늘 어두운 장비, night.py) ----
NIGHT_PANEL, NIGHT_WELL, NIGHT_EDGE, NIGHT_GROOVE = ("#2B2C36", "#191A20"), ("#0B0B0E", "#17141A"), "#0E0F13", "#3C3D48"
NIGHT_KNOB, NIGHT_CAP = ("#5A5C69", "#34353F", "#1E1F26"), ("#2A2B34", "#4C4E5A")
NIGHT_TEXT, NIGHT_TEXT2, NIGHT_TEXT3, NIGHT_OFF, NIGHT_HOVER = "#F6F1F2", "#B9B7C4", "#8F8E9C", "#5C5D69", "#3E3F4B"
NIGHT_GREEN, NIGHT_ORANGE, NIGHT_RED, NIGHT_WARN = "#5FCD7B", "#FFA84E", "#FF5A55", "#FFB765"
NIGHT_TINT = {"vital": "#FF6F9C", "tube": "#FF9A3D"}      # 판에 번지는 빛
NIGHT_GLOW = {"drive": "#FFB25E", "soft": "#FF7F7A", "bass": "#FF7F7A", "bass_comp": "#FF7F7A", "mid_hi": "#FF6F9C", "process": "#FF6F9C",
              "lc_freq": "#B98CFF", "lc_gain": "#B98CFF", "expander": "#6FC7FF", "warm": "#FF9A3D", "clear": "#FFD9A0"}      # 노브마다
NIGHT_TUBE = {"lit": "#FF8A2A", "warm": "#FFB060", "hot": "#FFE9C0", "cold": "#7A5A48", "glass": ("#17120F", "#2A1D15"),
              "getter": ("#E8ECF0", "#8C9299"), "wire": "#B9B3AB", "mica": "#E9E4DA", "plate": ("#4A4A4D", "#8A8A8D", "#39393B"),
              "base": ("#1C1816", "#473D39", "#191514"), "ring": "#D9B36A", "pin": ("#6E675C", "#D6CDBB")}

FONT_FAMILIES = ["Segoe UI", "Noto Sans KR", "Malgun Gothic"]   # 영문은 Segoe, 한글은 Noto → 맑은 고딕


def _qss(icons: str) -> str:
    return f"""
* {{ color: {TEXT}; }}
QMainWindow, QDialog {{ background: {BG}; }}
QWidget#content {{ background: {BG}; }}
QToolTip {{ background: {TIP_BG}; color: {TIP_TEXT}; border: none; padding: 7px 10px; border-radius: 7px; }}

/* ---- 사이드바 ---- */
QWidget#sidebar {{ background: {SIDEBAR}; border-right: 1px solid {LINE}; }}
QLabel#appTitle {{ font-size: 20px; font-weight: 800; color: {TEXT}; padding: 4px 10px 0 10px; }}
QLabel#mainTitle {{ font-size: 21px; font-weight: 800; padding: 0 0 2px 4px; }}
QLabel#mainVer {{ font-size: 11px; color: {TEXT3}; padding: 6px 0 0 0; }}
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
QLabel[role="heading"] {{ font-size: 20px; font-weight: 800; padding: 2px 0; qproperty-indent: 0; }}
QLabel[role="section"] {{ font-size: 14px; font-weight: 700; }}
QLabel[role="title"] {{ font-size: 17px; font-weight: 700; }}
QLabel[role="callout"] {{ color: {ORANGE}; background: {ORANGE_SOFT}; border: 1px solid {ORANGE_LINE};
                         border-radius: {RADIUS}px; padding: 9px 12px; font-weight: 600; }}
QLabel[role="info"] {{ color: {BLUE}; background: {BLUE_SOFT}; border: 1px solid {BLUE_LINE};
                      border-radius: {RADIUS}px; padding: 9px 12px; }}
QFrame#notice {{ background: {ORANGE_SOFT}; border: 1px solid {ORANGE_LINE}; border-radius: {RADIUS}px; }}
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
QPushButton:disabled {{ background: {FILL}; color: {TEXT_OFF}; border-color: {FILL}; }}
QPushButton[role="small"] {{ padding: 4px 0; font-size: 14px; font-weight: 700; }}
QPushButton[role="primary"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {ACCENT_TOP}, stop:1 {ACCENT});
    color: white; font-weight: 700; padding: 7px 18px; border: 1px solid {ACCENT};
}}
QPushButton[role="primary"]:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
QPushButton[role="primary"]:pressed {{ background: {ACCENT_PRESS}; }}
QPushButton[role="primary"]:disabled {{ background: {ACCENT_OFF}; color: white; border-color: {ACCENT_OFF}; }}
QPushButton[role="soft"] {{ background: {ACCENT_SOFT}; color: {ACCENT_TEXT}; border: 1px solid {ACCENT_SOFT}; font-weight: 600; }}
QPushButton[role="soft"]:hover {{ background: {ACCENT_SOFT2}; border-color: {ACCENT_SOFT2}; }}
QPushButton[role="ghost"] {{ background: transparent; border: 1px solid transparent; color: {TEXT2}; }}
QPushButton[role="ghost"]:hover {{ background: {FILL}; color: {TEXT}; }}
QPushButton[role="danger"] {{ color: {RED}; }}
QPushButton[role="danger"]:hover {{ background: {RED_SOFT}; border-color: {RED_LINE}; }}
QPushButton[role="soft"]:disabled, QPushButton[role="danger"]:disabled {{ background: {FILL}; color: {TEXT_OFF}; border-color: {FILL}; }}
QPushButton[role="ghost"]:disabled {{ background: transparent; color: {TEXT_GHOST_OFF}; border-color: transparent; }}
QPushButton[role="soft"]:checked, QPushButton[role="ghost"]:checked {{ background: {ACCENT}; color: white; border-color: {ACCENT}; }}

QWidget#actRow QPushButton {{ padding: 6px 11px; }}
QPushButton#cardBtn {{ padding: 4px 6px; }}
QFrame#stepper {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: {RADIUS}px; }}
QFrame#stepper QPushButton {{ min-height: 30px; padding: 0; }}
QLabel#stepName {{ color: {TEXT2}; }}
QLabel#stepValue {{ color: {TEXT}; }}
QFrame#modeCard {{ background: {CARD}; border: 2px solid {LINE}; border-radius: {RADIUS_CARD}px; }}
QFrame#modeCard:hover, QFrame#modeCard:focus {{ border-color: {BORDER_HOVER}; }}
QPushButton#modeDev {{ padding: 3px 9px; background: {FILL}; border: 1px solid {FILL}; color: {TEXT2}; font-size: 12px; }}
QPushButton#modeDev:hover {{ background: {FILL_HOVER}; color: {TEXT}; }}
QFrame#modeCard[on="true"] {{ background: {ACCENT_SOFT}; border-color: {ACCENT}; }}
QLabel#modeChip {{ background: {ACCENT}; color: white; border-radius: 11px; padding: 0 9px; font-size: 12px; font-weight: 700; }}
QPushButton#modeAdd {{ min-height: 380px; background: transparent; border: 2px dashed {BORDER}; border-radius: {RADIUS_CARD}px; color: {TEXT2}; font-size: 14px; font-weight: 600; }}
QPushButton#modeAdd:hover {{ border-color: {ACCENT}; color: {ACCENT_TEXT}; }}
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
QComboBox[role="compact"] {{ padding-left: 7px; padding-right: 20px; }}
QComboBox[role="compact"]::drop-down {{ width: 18px; }}
QSpinBox[role="compact"], QDoubleSpinBox[role="compact"] {{ padding-left: 5px; padding-right: 18px; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 26px; border: none; }}
QComboBox::down-arrow {{ image: url("{icons}/down.svg"); width: 10px; height: 6px; }}
QSpinBox, QDoubleSpinBox {{ padding-right: 22px; qproperty-alignment: "AlignCenter"; }}      /* 왼쪽 여백은 안 먹어서 테두리에 붙음 */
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

QSlider:horizontal {{ min-height: 22px; }}      /* 손잡이 위아래가 안 잘리게 */
QSlider::groove:horizontal {{ height: 4px; background: {GROOVE}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::sub-page:horizontal:disabled {{ background: {GROOVE_OFF}; }}
QSlider::handle:horizontal {{
    background: {HANDLE}; border: 1px solid {HANDLE_LINE}; width: 16px; height: 16px; margin: -7px 0; border-radius: 9px;
}}
QSlider::handle:horizontal:hover {{ border-color: {ACCENT}; }}

/* ---- 목록 · 표 ---- */
QListWidget {{
    background: {SURFACE}; border: 1px solid {LINE}; border-radius: {RADIUS_CARD}px; padding: 6px; outline: 0;
}}
QListWidget::item {{ padding: 8px 10px; border-radius: 8px; }}
QListWidget::item:hover:!selected {{ background: {FILL}; }}
QListWidget::item:selected {{ background: {ACCENT_SOFT}; color: {TEXT}; }}
QListWidget#blockList::item {{ padding: 0; margin: 0; border-radius: 9px; }}
QListWidget#blockList::item:hover:!selected, QListWidget#blockList::item:selected {{ background: transparent; }}
QToolButton#power {{
    min-width: 24px; max-width: 24px; min-height: 24px; max-height: 24px; padding: 0; border-radius: 12px;
    border: 1px solid {LINE}; background: {SURFACE}; color: {TEXT_OFF}; font-size: 13px; font-weight: 700;
}}
QToolButton#power:checked {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {ACCENT_TOP}, stop:1 {ACCENT}); border-color: {ACCENT}; color: #FFFFFF; }}
QToolButton#power:hover {{ border-color: {ACCENT}; }}
QToolButton#bigPower {{ background: {FILL}; border: 2px solid {BORDER}; border-radius: 29px; }}
QToolButton#bigPower:checked {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {ACCENT_TOP}, stop:1 {ACCENT}); border: 4px solid {ACCENT_SOFT2}; }}
QToolButton#bigPower:hover {{ border-color: {ACCENT}; }}
QToolButton#bigPower:disabled {{ background: {FILL}; border-color: {LINE}; }}
QToolButton#chBox {{ min-width: 16px; padding: 2px 5px; border-radius: 6px; font-weight: 600; font-size: 12px;
    color: {TEXT3}; background: transparent; border: 1px solid {BORDER}; }}
QToolButton#chBox:checked {{ color: white; background: {ACCENT}; border-color: {ACCENT}; }}
QToolButton#chBox:disabled {{ color: {TEXT_OFF}; border-color: {LINE}; }}
QToolButton#chBox:checked:disabled {{ background: {FILL}; color: {TEXT3}; }}
QToolButton#chBox:hover {{ border-color: {ACCENT}; }}
QToolButton#chAdd {{ min-width: 22px; padding: 2px 4px; border-radius: 6px; font-weight: 700; color: {TEXT2};
    background: {FILL}; border: 1px solid {BORDER}; }}
QToolButton#chAdd::menu-indicator {{ image: none; width: 0; }}
QToolButton#chAdd:hover {{ color: {ACCENT}; border-color: {ACCENT}; }}
QToolButton#foldButton {{ color: {TEXT2}; background: {FILL}; border: 1px solid {BORDER}; border-radius: 7px;
    font-size: 10px; font-weight: 700; padding: 0; }}
QToolButton#foldButton:hover {{ color: white; background: {ACCENT}; border-color: {ACCENT}; }}
QSplitter#mainSplit::handle:vertical {{ height: 10px; background: transparent; }}
QSplitter#mainSplit::handle:vertical:hover {{ background: {ACCENT_SOFT}; border-radius: 4px; }}

QTableWidget {{
    background: {SURFACE}; border: 1px solid {LINE}; border-radius: {RADIUS_CARD}px; gridline-color: {GRID}; outline: 0;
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
QFrame#dspPopup {{ background: {CARD}; border: 1px solid {BORDER}; }}
QFrame#dspTile {{ background: {FILL}; border: 1px solid {FILL}; border-radius: {RADIUS}px; }}
QFrame#dspTile:hover, QFrame#dspTile:focus {{ background: {ACCENT_SOFT}; border-color: {ACCENT}; }}
QFrame#dspTile:disabled {{ background: transparent; border-color: {LINE}; }}
QToolButton#cardTool {{ background: transparent; border: none; border-radius: 6px; padding: 2px 5px; color: {TEXT3}; font-weight: 700; }}
QToolButton#cardTool:hover {{ background: {FILL}; color: {ACCENT}; }}
QFrame#nightCard QLabel {{ color: {NIGHT_TEXT}; }}
QFrame#nightCard QLabel:disabled {{ color: {NIGHT_TEXT3}; }}
QFrame#nightCard QLabel[role="muted"] {{ color: {NIGHT_TEXT2}; }}
QFrame#nightCard QLabel[role="help"] {{ color: {NIGHT_TEXT3}; }}
QFrame#nightCard QLabel[role="help"]:hover, QFrame#nightCard QToolButton#cardTool:hover {{ color: {NIGHT_TEXT}; }}
QFrame#nightCard QToolButton#cardTool {{ color: {NIGHT_TEXT3}; }}
QFrame#nightCard QToolButton#cardTool:hover, QFrame#nightCard QPushButton#cardBtn:hover {{ background: {NIGHT_HOVER}; }}
QFrame#nightCard QPushButton#cardBtn {{ background: transparent; border-color: transparent; color: {NIGHT_TEXT2}; }}
QFrame#nightCard QPushButton#cardBtn:hover {{ color: {NIGHT_TEXT}; }}
QFrame#nightCard QPushButton#cardBtn:disabled {{ color: {NIGHT_OFF}; }}
QFrame#nightCard QPushButton#cardBtn:checked {{ background: {NIGHT_GLOW["bass"]}; color: {NIGHT_EDGE}; }}
QTabWidget::pane {{ border: none; background: {BG}; }}
QTabBar#mainTabs::tab {{ background: transparent; color: {TEXT2}; border: none; border-radius: 16px; padding: 6px 15px 7px 15px;
    margin-right: 4px; font-size: 14px; font-weight: 700; }}
QTabBar#mainTabs::tab:selected {{ background: {ACCENT_SOFT}; color: {ACCENT_TEXT}; }}
QTabBar#mainTabs::tab:hover:!selected {{ background: {FILL_HOVER}; color: {TEXT}; }}
QTabBar::tab {{ background: {FILL}; border-radius: 8px; padding: 6px 14px; margin-right: 4px; }}
QTabBar::tab:selected {{ background: {ACCENT}; color: white; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QAbstractScrollArea::corner {{ background: transparent; border: none; }}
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
QScrollBar::handle:vertical {{ background: {SCROLL}; border-radius: 3px; min-height: 30px; margin: 0 2px; }}
QScrollBar::handle:horizontal {{ background: {SCROLL}; border-radius: 3px; min-width: 30px; margin: 2px 0; }}
QScrollBar::handle:hover {{ background: {SCROLL_HOVER}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

QMenu {{ background: {SURFACE}; border: 1px solid {LINE}; border-radius: {RADIUS}px; padding: 5px; }}
QMenu::item {{ padding: 7px 20px; border-radius: 6px; }}
QMenu::item:selected {{ background: {ACCENT_SOFT}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 6px; }}
QPushButton::menu-indicator {{ image: none; width: 0; }}
QMessageBox QLabel {{ color: {TEXT}; }}
"""


def _rgba(hex_color: str, pct: float) -> str:
    c = hex_color.lstrip("#")
    return f"rgba({int(c[0:2], 16)}, {int(c[2:4], 16)}, {int(c[4:6], 16)}, {round(255 * pct / 100)})"


def glass_qss(tint: int, card: int) -> str:
    """창 배경(월페이퍼)을 깔았을 때 앱 창에만 더하는 QSS: 바탕은 tint %, 카드는 card % 만큼만 칠함 (입력칸 · 버튼은 그대로)."""
    c, f = _rgba(CARD, card), _rgba(FILL, card)
    return f"""
QMainWindow#mainWin {{ background: transparent; }}
QWidget#content {{ background: {_rgba(BG, tint)}; }}
QWidget#content QFrame#card, QWidget#content QGroupBox {{ background: {c}; }}
QWidget#content QListWidget, QWidget#content QTableWidget, QWidget#content QTableView {{ background: transparent; }}
QWidget#content QHeaderView::section {{ background: {f}; }}
QWidget#content QTabWidget::pane {{ background: transparent; }}
"""


THEME_MODES = (("system", "Windows 설정 따라"), ("light", "밝게"), ("dark", "어둡게"))
_listeners: list = []          # 테마가 바뀌면 부름 (그래프·색 글자 등 이미 만든 것 다시 칠하기)
_app = None
_busy = False


def mode_pref() -> str:
    from ..core import ui_prefs
    m = ui_prefs.get("theme", "system")
    return m if m in dict(THEME_MODES) else "system"


def system_dark(app=None) -> bool:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    try:
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:  # noqa: BLE001
        return False


def set_dark(dark: bool):
    """색 상수만 바꿈 (위젯은 apply 가 다시 칠함)."""
    global DARK_MODE
    DARK_MODE = bool(dark)
    globals().update(DARK if dark else LIGHT)


def on_change(fn):
    _listeners.append(fn)


def apply(app, mode: str | None = None) -> None:
    """QApplication 에 테마 적용: Fusion 스타일 + 밝은/어두운 팔레트 + QSS. mode = system/light/dark (없으면 설정값)."""
    global _app, _busy
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QFont, QPalette, QGuiApplication
    from ..core import paths

    mode = mode or mode_pref()
    hints = QGuiApplication.styleHints()
    _busy = True
    try:
        if hasattr(hints, "setColorScheme"):           # 창 제목 표시줄까지 같이 (Qt 6.8+)
            hints.setColorScheme({"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}.get(mode, Qt.ColorScheme.Unknown))
    except Exception:  # noqa: BLE001
        pass
    finally:
        _busy = False
    set_dark(system_dark() if mode == "system" else mode == "dark")

    if _app is None:
        _app = app
        app.setStyle("Fusion")
        f = QFont()
        f.setFamilies(FONT_FAMILIES)
        f.setPointSize(10)
        f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        app.setFont(f)
        try:
            hints.colorSchemeChanged.connect(_system_changed)
        except Exception:  # noqa: BLE001
            pass

    pal = QPalette()
    R = QPalette.ColorRole
    for role_, c in ((R.Window, BG), (R.Base, SURFACE), (R.AlternateBase, FILL), (R.Button, SURFACE),
                     (R.Text, TEXT), (R.WindowText, TEXT), (R.ButtonText, TEXT), (R.ToolTipBase, TIP_BG),
                     (R.ToolTipText, TIP_TEXT), (R.Highlight, ACCENT), (R.HighlightedText, "#FFFFFF"),
                     (R.PlaceholderText, TEXT3), (R.Link, BLUE), (R.Mid, BORDER), (R.Midlight, LINE),
                     (R.Light, SURFACE), (R.Dark, BORDER_HOVER), (R.Shadow, "#000000")):
        pal.setColor(role_, QColor(c))
    G = QPalette.ColorGroup.Disabled
    for role_ in (R.Text, R.WindowText, R.ButtonText):
        pal.setColor(G, role_, QColor(TEXT3))
    app.setPalette(pal)
    app.setStyleSheet(_qss((paths.assets_dir() / ("ui_dark" if DARK_MODE and (paths.assets_dir() / "ui_dark").is_dir()
                                                  else "ui")).as_posix()))
    for fn in list(_listeners):
        try:
            fn()
        except RuntimeError:          # 이미 지워진 위젯
            _listeners.remove(fn)


def _system_changed(*_a):
    if not _busy and _app is not None and mode_pref() == "system":
        apply(_app, "system")


def role(widget, name: str):
    """QSS 의 [role="..."] 규칙을 붙임.
    버튼: primary(로즈 채움) / soft(옅은 로즈) / ghost(글자만) / danger(빨강 글자) / small. 기본은 흰 바탕 + 테두리.
    글자: heading(페이지 제목) / section(카드·묶음 제목) / title(진행 중 제목) / hint / muted / callout(주의) / info / help(ⓘ)."""
    widget.setProperty("role", name)
    return widget
