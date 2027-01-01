"""
메인 창 = 사운드 프로세서 (EqualizerAPO 처럼): 장치별 처리 체인에 블록을 추가해서 꾸밈.
개인화 보정(기기 보정 → 개인화 → 취향 → 내보내기)은 버튼으로 따로 띄우는 창.
닫으면 트레이로 (설정에서 끌 수 있음), 트레이 '종료'로 끝냄.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtCore import QEvent
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QIcon
from PySide6.QtWidgets import (QGraphicsDropShadowEffect, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QCheckBox, QFrame,
                               QListWidgetItem, QMessageBox, QComboBox, QPlainTextEdit, QFileDialog, QMenu, QLabel,
                               QLineEdit, QSplitter, QToolButton, QDialog, QScrollArea, QInputDialog)

from ..core import auto_mode, chains, engine_ctl, llm, paths, ui_prefs, vst_files
from ..core.cpu_floor import CpuFloor
from ..core.export import equalizer_apo_text
from ..core.filters import Biquad
from ..core.profile import list_profiles, load_profile, profile_path
from .common import plain, Card, ElideCombo, ElideLabel, StatusLine, hint, status_label, button_row, muted_label, toast, refresh_plot_backgrounds
from .block_editors import ChannelChip, PeqEditor, BasicEditor, GeqEditor, ReverbEditor, LoudnessEditor, device_channels, ch_label
from . import theme
from .theme import role


def profile_apo_text(state) -> str:
    """Auto EQ 블록이 엔진에 거는 것 = Auto EQ + 개인화 + 좌우 (크로스피드 · 리버브는 이제 따로 블록)."""
    return equalizer_apo_text(state.all_filters(), state.profile_name, channels=state.channel_eq(),
                              note=state.ear_note())


_PROF_LOCK = threading.RLock()                 # 화면에서 고치는 중에 저장 스레드가 읽지 않게
_PROF_CACHE: dict[str, tuple] = {}              # 프로필 이름 → ((경로, 수정 시각, 크기), Profile, AppState)


def named_state(name: str):
    """저장된 프로필 → (Profile, AppState). 파일이 그대로면 앞에 읽은 것을 다시 씀."""
    from ..state import AppState
    with _PROF_LOCK:
        path = profile_path(name)
        s = path.stat()
        key = (str(path), s.st_mtime_ns, s.st_size)
        hit = _PROF_CACHE.get(name)
        if hit is None or hit[0] != key:
            p, st = load_profile(path), AppState()
            st.apply_profile(p)
            hit = _PROF_CACHE[name] = (key, p, st)
            while len(_PROF_CACHE) > 8:
                _PROF_CACHE.pop(next(iter(_PROF_CACHE)))
        return hit[1], hit[2]


def write_named_edits(name: str, st, profile):
    """고친 필터(st)를 프로필 파일에 — 나머지(측정 · 개인화 기록 등)는 파일에 있던 그대로."""
    from ..core.profile import save_profile_to
    with _PROF_LOCK:
        profile.device_fit, profile.hand = list(st.device_fit), st.to_profile().hand
        path = save_profile_to(profile, profile_path(name))
        s = path.stat()
        _PROF_CACHE[name] = ((str(path), s.st_mtime_ns, s.st_size), profile, st)


def named_profile_text(name: str) -> str:
    """저장된 프로필 → APO txt (체인의 '프로필' 블록이 이름으로 고른 것)."""
    with _PROF_LOCK:
        return profile_apo_text(named_state(name)[1])


def autoeq_data(st) -> dict:
    """Auto EQ 창의 상태 → 블록에 넣을 것 (chains.LIVE 참고). 측정도 필터도 없으면 빈 dict."""
    if st.measurement is None and not st.device_fit:
        return {}
    if st.measurement_source:
        name = st.measurement_source.split(" · ")[0]
    elif st.measurement_files:
        name = Path(st.measurement_files[0]).stem
    else:
        name = "불러온 측정" if st.measurement is not None else "직접 만든 필터"
    d = {"name": name, "text": profile_apo_text(st) if st.device_fit or st.rest_manual else "", "state": st.to_profile().to_dict()}
    if st.measurement is not None:
        meas = st.fit.measurement_aligned if st.fit is not None else st.measurement
        target = st.personal_target_curve()
        if target is not None and st.fit is None:          # 아직 맞추기 전: 타겟을 측정치 높이에 맞춤
            from ..core.fr import GRID
            mid = (GRID >= 300) & (GRID <= 3000)
            target = target - float(np.mean(target[mid])) + float(np.mean(meas[mid]))
        d["graph"] = {"meas": [round(float(v), 3) for v in meas], "label": st.target_label(),
                      "target": None if target is None else [round(float(v), 3) for v in target]}
    return d


_POWER_ICONS: dict[str, QIcon] = {}


def power_icon(color: str):
    """전원 기호 (열린 고리 + 세로 막대) — 글꼴에 ⏻ 가 없는 경우가 많아 직접 그림."""
    from PySide6.QtGui import QIcon, QPainter, QPen, QPixmap
    if color in _POWER_ICONS:
        return _POWER_ICONS[color]
    n = 56
    pm = QPixmap(n, n)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color), 6.5)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    m = 9
    p.drawArc(m, m + 2, n - 2 * m, n - 2 * m, 125 * 16, 290 * 16)    # 위가 트인 고리
    p.drawLine(n // 2, 6, n // 2, n // 2)
    p.end()
    _POWER_ICONS[color] = QIcon(pm)
    return _POWER_ICONS[color]


_PENCIL: dict = {}


def pencil_icon(color: str):
    """연필 (이름 바꾸기) — 글꼴에 ✎ 가 없을 수 있어 직접 그림."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QIcon, QPainter, QPen, QPixmap, QPolygonF
    if color not in _PENCIL:
        pm = QPixmap(56, 56)
        pm.fill(QColor(0, 0, 0, 0))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(color), 4.5)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.drawPolygon(QPolygonF([QPointF(*q) for q in ((8, 48), (11, 35), (38, 8), (48, 18), (21, 45))]))
        p.drawLine(QPointF(31, 15), QPointF(41, 25))
        p.end()
        _PENCIL[color] = QIcon(pm)
    return _PENCIL[color]


_FOLDER: dict = {}


def folder_icon(color: str) -> QIcon:
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPainter, QPen, QPixmap, QPolygonF
    if color not in _FOLDER:
        pm = QPixmap(56, 56)
        pm.fill(QColor(0, 0, 0, 0))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(color), 4.5)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.drawPolygon(QPolygonF([QPointF(*q) for q in ((6, 46), (6, 12), (22, 12), (28, 19), (50, 19), (50, 46))]))
        p.drawLine(QPointF(6, 27), QPointF(50, 27))
        p.end()
        _FOLDER[color] = QIcon(pm)
    return _FOLDER[color]


def folder_button(tip: str) -> QToolButton:
    """이름 바로 옆의 폴더 아이콘 (다른 파일로 바꾸기)."""
    b = QToolButton()
    b.setObjectName("cardTool")
    b.setProperty("folder", True)
    b.setIcon(folder_icon(theme.TEXT2))
    b.setIconSize(QSize(18, 18))
    b.setFixedSize(30, 28)
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def name_label(text: str = "") -> ElideLabel:
    lb = ElideLabel()
    lb.set_full(text)
    return lb


def upmix_layout(plugin_ch, device_ch: int) -> int:
    """업믹서 VST 의 배치 (engine_ctl.LAYOUTS 번호). 장치에 그만큼 채널이 있을 때만 '스테레오 → 5.1/7.1…'로 잡고,
    아니면 0 (자동 — EqualizerAPO 처럼 장치 채널에 맞춤). 2채널 장치에 5.1 로 잡으면 센터 · LFE 소리가 버려짐."""
    if not plugin_ch or plugin_ch[0] != 2 or plugin_ch[1] <= 2 or device_ch < plugin_ch[1]:
        return 0
    want = {6: "5.1", 8: "7.1", 12: "7.1.4"}.get(plugin_ch[1])
    for k, (_n, li, lo) in enumerate(engine_ctl.LAYOUTS):
        if li == "Stereo" and lo == want:
            return k
    return 0


class ProcessorWindow(QMainWindow):
    def __init__(self, cal_window=None):
        super().__init__()
        self.setWindowTitle(paths.APP_TITLE)
        a = QGuiApplication.primaryScreen().availableGeometry()      # 작은 화면(1366×768, 배율 150% 의 FHD)에서도 안 넘치게
        self.resize(min(1400, a.width() - 16), min(860, a.height() - 40))
        self.setObjectName("mainWin")
        from .backdrop import Backdrop, supported
        if supported():                # 창 배경(월페이퍼)이 비치게. 창을 만들기 전에 정해야 함 — 배경이 없을 땐 그냥 불투명하게 칠함
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.backdrop = Backdrop(self)
        self._glass = None                      # (바탕 가리기 %, 카드 진하기 %) 또는 None = 배경 없음
        self.cal = None                 # 개인화 보정 창: '개인화 보정'을 누를 때 처음 만듦 (시작이 빨라지게)
        self.ae = None                  # Auto EQ 창 (자기 상태 · 처음 쓸 때 만듦). 개인화 창과는 따로
        self._ae_id = None              # Auto EQ 창이 지금 고치는 블록 (id) 과 거기서 읽은/넣은 내용
        self._ae_data = None
        self._ae_loading = False
        self.setup = chains.Setup()
        self.info = engine_ctl.EngineInfo()
        self.devices: list[engine_ctl.Device] = []
        self._device_restored = False            # 지난번에 골라 둔 장치로 되돌렸는지 (켤 때 한 번)
        self._applied_at = 0.0
        self._busy = False
        self._again = False
        self._measuring = False                # 라우드니스 보정을 소음계로 맞추는 중 (그동안 보정 끔)
        self._editor = None
        self._adding = False
        self._vst_files = {}              # 플러그인 설정 → (살펴본 때, 재생할 때 못 읽는 파일 · 폴더)
        self._vst_scan = set()
        self._vst_opened = set()               # 엔진이 읽을 수 있는지 살펴본 플러그인 파일
        self._filling = False
        self._folded: set[str] = set(ui_prefs.get("folded_groups", []) or [])   # 접어 둔 그룹 (블록 id)
        self._history: list[tuple[str, dict]] = []   # 되돌리기: (적용한 설정, 쓰던 개인화 프로필의 필터)
        self._big = None                       # '크게 보기' 창

        central = QWidget()
        central.setObjectName("content")
        central.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        root = QVBoxLayout(central)
        root.setContentsMargins(theme.PAGE_MARGIN, 12, theme.PAGE_MARGIN, 10)
        root.setSpacing(theme.SP2)

        # ---- 위: 이름 · 탭 · 되돌리기 · 설정 ----
        top = QHBoxLayout()
        title = QLabel(paths.APP_NAME_KO)
        title.setObjectName("mainTitle")
        top.addWidget(title)
        sub = QLabel(f"v{paths.APP_VERSION}")
        sub.setObjectName("mainVer")
        top.addWidget(sub)
        top.addSpacing(theme.SP5)
        from PySide6.QtWidgets import QTabBar, QStackedWidget
        self.tabs = QTabBar()                            # 기능별 탭 ('보정' · 'DSP', 더 늘면 add_page 로)
        self.tabs.setObjectName("mainTabs")
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        top.addWidget(self.tabs)
        top.addSpacing(theme.SP3)
        self.engine_lb = status_label(theme.ORANGE, bold=False)
        self.head_right = QWidget()                      # 탭 오른쪽 전부 (월페이퍼 탭에서 '접기'면 한꺼번에 숨김)
        hr = QHBoxLayout(self.head_right)
        hr.setContentsMargins(0, 0, 0, 0)
        hr.addWidget(self.engine_lb)
        hr.addStretch(1)
        self.btn_undo = QPushButton("↶ 되돌리기")
        self.btn_undo.setToolTip("바로 전에 바꾼 것을 되돌려요 (Ctrl+Z)")
        role(self.btn_undo, "ghost")
        self.btn_settings = QPushButton("⚙ 설정")
        self.btn_update = QPushButton("업데이트 확인")
        role(self.btn_update, "ghost")
        role(self.btn_settings, "ghost")
        for b in (self.btn_undo, self.btn_settings, self.btn_update):
            hr.addWidget(b)
        p = self.head_right.sizePolicy()                 # 숨겨도 탭이 안 움직이게
        p.setRetainSizeWhenHidden(True)
        self.head_right.setSizePolicy(p)
        top.addWidget(self.head_right, 1)
        self._head = (title, sub, self.tabs, self.head_right)
        root.addLayout(top)

        # ---- 장치가 바뀌었을 때 한 줄 (앱 안에서만 — 다른 일을 하는 중에 끼어들지 않게 창 · 트레이 알림은 안 띄움) ----
        self.notice = QFrame()
        self.notice.setObjectName("notice")
        self.notice_lb = StatusLine(theme.ORANGE, bold=True)
        self.btn_notice = role(QPushButton(""), "soft")
        self.btn_notice.clicked.connect(self._notice_connect)
        self.btn_notice_off = role(QPushButton("✕"), "ghost")
        self.btn_notice_off.setObjectName("cardBtn")
        self.btn_notice_off.setToolTip("이 장치는 다시 알리지 않기")
        self.btn_notice_off.setAccessibleName("이 장치는 다시 알리지 않기")
        self.btn_notice_off.clicked.connect(self._notice_dismiss)
        nl = button_row(self.notice_lb, self.btn_notice, self.btn_notice_off, stretch=False)
        nl.setContentsMargins(theme.SP3, 4, 6, 4)
        nl.setStretch(0, 1)
        self.notice.setLayout(nl)
        self.notice.hide()
        self._notice = None                              # (열쇠, 장치 id)
        self._dev_stamp = None                           # 장치 목록을 읽었을 때의 표시 (engine_ctl.device_stamp)
        self._dev_gen = 0
        self._dev_reading = False
        root.addWidget(self.notice)

        # ---- VST 를 거치며 소리가 사라질 때 한 줄 (인증이 끝남 · 파일을 못 읽음 — 플러그인은 오류를 안 내고 조용하기만 함) ----
        self.gone = QFrame()
        self.gone.setObjectName("notice")
        self.gone_lb = StatusLine(theme.ORANGE, bold=True)
        self.btn_gone = role(QPushButton("VST/DSP 바이패스"), "soft")
        self.btn_gone.setToolTip("VST 와 DSP 를 모두 빼고 들어요. 소리가 나면 VST 때문이에요")
        self.btn_gone.clicked.connect(lambda: self.chk_bypass.setChecked(True))
        btn_gone_off = role(QPushButton("✕"), "ghost")
        btn_gone_off.setObjectName("cardBtn")
        btn_gone_off.setToolTip("닫기")
        btn_gone_off.setAccessibleName("닫기")
        btn_gone_off.clicked.connect(self._gone_dismiss)
        gl = button_row(self.gone_lb, self.btn_gone, btn_gone_off, stretch=False)
        gl.setContentsMargins(theme.SP3, 4, 6, 4)
        gl.setStretch(0, 1)
        self.gone.setLayout(gl)
        self.gone.hide()
        self._gone_watch = vst_files.Vanishing()
        self._gone_guid = ""                             # 마지막으로 본 장치
        self._gone_off: list[str] = []                   # 닫았을 때 걸려 있던 VST (달라지면 다시 알림)
        root.addWidget(self.gone)

        self.pages = QStackedWidget()
        mid = QHBoxLayout()
        mid.setSpacing(theme.SP3)
        root.addLayout(mid, 1)
        page = QWidget()
        body = QHBoxLayout(page)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(theme.SP3)
        self.add_page("보정", page)
        self.tabs.currentChanged.connect(self.pages.setCurrentIndex)

        # ---- 왼쪽 띠: 늘 보이는 것 (전원 · 프리앰프 · CPU) ----
        rail = self.rail = QFrame()
        rail.setObjectName("card")
        rail.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        rail.setFixedWidth(104)
        rl = QVBoxLayout(rail)
        rl.setContentsMargins(6, theme.SP3, 6, theme.SP3)
        rl.setSpacing(theme.SP2)
        self.chk_on = QToolButton()
        self.chk_on.setObjectName("bigPower")
        self.chk_on.setCheckable(True)
        self.chk_on.setFixedSize(58, 58)
        self.chk_on.setIconSize(QSize(26, 26))
        self.chk_on.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chk_on.setToolTip("전역 EQ 켜기 / 끄기 (끄면 원음)")
        rl.addWidget(self.chk_on, 0, Qt.AlignmentFlag.AlignHCenter)
        self.on_lb = QLabel("")
        self.on_lb.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        role(self.on_lb, "muted")
        rl.addWidget(self.on_lb)
        self.btn_ab = QPushButton("원음과 비교")
        self.btn_ab.setObjectName("cardBtn")
        self.btn_ab.setCheckable(True)
        self.btn_ab.setToolTip("켜 두는 동안 EQ 를 모두 빼고 원음을 들려줘요.\n"
                               "소리 크기를 EQ 와 맞춰 두어서, 큰 소리를 좋은 소리로 착각하지 않아요.\n무엇이든 바꾸면 저절로 끝나요.")
        rl.addWidget(self.btn_ab)
        self._raw_key = ""                              # 비교를 시작했을 때의 설정 (달라지면 비교를 끝냄)
        self.btn_mode = role(QPushButton(""), "soft")  # 지금 모드 (모드를 만든 사람만 보임) — 누르면 바꾸는 메뉴
        self.btn_mode.setObjectName("cardBtn")
        self.btn_mode.clicked.connect(lambda: self._mode_menu().exec(self.btn_mode.mapToGlobal(self.btn_mode.rect().bottomLeft())))
        self.btn_mode.hide()
        rl.insertWidget(2, self.btn_mode)
        self._eng_eq = None                             # 엔진으로 잰 곡선 (그래프 차례, 장치 줄, {L, R}) — 비교할 때 음량을 맞추는 데
        rl.addSpacing(theme.SP2)
        from .block_editors import Knob
        self.pre_knob = Knob("프리앰프", -240, 120, "", step=3)
        self.pre_knob.setToolTip("EQ 에 들어가기 전 음량이에요. EQ 로 올린 만큼 내려 두면 소리가 안 깨져요.")
        self.pre_knob.dial.setFixedSize(64, 64)
        rl.addWidget(self.pre_knob, 0, Qt.AlignmentFlag.AlignHCenter)
        self.chk_pre_auto = QCheckBox("자동")
        self.chk_pre_auto.setToolTip("EQ 로 올린 만큼 알아서 내려 소리가 깨지지 않게 해요 (장치마다 따로)")
        rl.addWidget(self.chk_pre_auto, 0, Qt.AlignmentFlag.AlignHCenter)
        self.chk_limiter = QCheckBox("리미터")
        self.chk_limiter.setToolTip("소리가 깨질 만큼 커지는 순간만 부드럽게 줄여요 (VST 처럼 '자동'이 미리 알 수 없는 것까지).\n"
                                    "그 밖에는 소리가 그대로예요. 켜면 2 ms 늦어져요.")
        rl.addWidget(self.chk_limiter, 0, Qt.AlignmentFlag.AlignHCenter)
        rl.addSpacing(theme.SP3)
        from .block_editors import LevelMeter
        self.meter = LevelMeter()                       # L/R 레벨 (엔진이 공유 메모리로 알려 줌)
        rl.addWidget(self.meter, 1)
        self.meter_lb = QLabel("출력")
        self.meter_lb.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        role(self.meter_lb, "muted")
        rl.addWidget(self.meter_lb)
        self._meter_reader = engine_ctl.MeterReader()
        self._meter_timer = QTimer(self)
        self._meter_timer.setInterval(33)
        self._meter_timer.timeout.connect(self._tick_meter)
        self._meter_idle = 0
        self._meter_shown = False
        self._engine_old = None                         # 설치된 엔진이 예전 버전인지 (처음 볼 때 한 번 확인)
        self.load_lb = QLabel("")                       # 엔진 CPU (오디오 서비스 안에서 잰 것)
        self.load_lb.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.load_lb.setWordWrap(True)
        rl.addWidget(self.load_lb)
        mid.addWidget(rail)
        mid.addWidget(self.pages, 1)

        # ---- 가운데: 그래프 / 블록 목록 + 블록 설정 ----
        from .common import FRPlot
        gc = Card("EQ", help_text="고른 장치에서 실제로 들리는 결과예요 ('모든 장치' 블록 + 그 장치 블록, 프리앰프 포함).\n\n"
                                  "PEQ · Auto EQ 블록을 고르면 필터가 점으로 보여요.\n"
                                  "•  끌기 = 주파수 · 게인\n•  점 위에서 휠 = 폭(Q)\n•  빈 곳 두 번 누르기 = 필터 추가\n•  오른쪽 클릭 = 끄기 · 빼기\n\n"
                                  "점선 = Auto EQ 만")
        self.graph_title = gc.title_lb
        self.btn_graph_clear = QPushButton("측정 지우기")
        role(self.btn_graph_clear, "ghost")
        self.btn_graph_clear.setObjectName("cardBtn")
        self.btn_graph_clear.setToolTip("그래프에 보이는 측정과 그걸로 만든 Auto EQ 필터를 지워요 (Ctrl+Z 로 되돌리기)")
        self.btn_graph_clear.setVisible(False)
        self.btn_graph_clear.clicked.connect(lambda: self.clear_measurement(self._graph_meas_block()))
        gc.header.addWidget(self.btn_graph_clear)
        self.plot = FRPlot()
        self.plot.setMinimumHeight(140)
        gc.body.addWidget(self.plot)
        from .graph_points import GraphPoints
        self.points = GraphPoints(self, self.plot)         # 고른 PEQ · Auto EQ 블록의 필터를 점으로
        self.graph_note = plain(QLabel(""))
        self.graph_note.setWordWrap(True)
        role(self.graph_note, "hint")
        gc.body.addWidget(self.graph_note)

        bc = Card("", help_text="위에서 아래로 차례로 처리해요. 줄을 끌어서 순서를 바꾸고, 그룹 줄 가운데에 놓으면 그룹 안으로 들어가요.\n\n"
                                "그룹: 블록을 묶어서 한 번에 켜고 꺼요 (DAC 하나에 스피커 · 헤드폰을 번갈아 쓸 때).\n\n"
                                "'+ 추가'는 큰 블록만 — 필터 · 지연 같은 건 블록 설정 안에서 더해요.")
        self.chain_cb = ElideCombo()
        self.chain_cb.setToolTip("이 장치에 거는 블록들 ('모든 장치' = 엔진을 연결한 모든 장치)")
        self.chain_cb.setMinimumContentsLength(16)
        self.chain_cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        bc.header.insertWidget(0, self.chain_cb, 1)
        self.btn_chain_menu = QToolButton()
        self.btn_chain_menu.setText("⋯")
        self.btn_chain_menu.setToolTip("이 장치: 연결 · 블록 모두 끄기 · 빼기")
        self.btn_chain_menu.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_chain_menu.setAutoRaise(True)
        self.chain_menu = QMenu(self.btn_chain_menu)
        self.chain_menu.aboutToShow.connect(self._fill_chain_menu)
        self.btn_chain_menu.setMenu(self.chain_menu)
        bc.header.addWidget(self.btn_chain_menu)
        from .block_list import BlockList
        self.block_list = BlockList()
        self.block_list.setObjectName("blockList")
        self.block_list.setSpacing(2)
        self.block_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.block_list.rows = self._rows
        self.block_list.on_drop = self.drop_block
        self.block_list.moving = self._moving
        self._multi = False                            # 지금 여러 개를 골랐는지
        self.block_list.hover_outside = self._drag_hover
        self.block_list.drop_outside = self._drag_drop_outside
        bc.body.addWidget(self.block_list, 1)
        self.btn_add = QPushButton("+ 추가 ▾")
        role(self.btn_add, "primary")
        self.btn_remove = QPushButton("삭제")
        role(self.btn_remove, "ghost")
        self.chk_bypass = QCheckBox("VST/DSP 바이패스")
        self.chk_bypass.setToolTip("VST 플러그인과 DSP 탭의 DSP 를 한꺼번에 빼고 들어요 (Ctrl+Alt+V).\n자동 노멀라이즈는 계속 걸려요")
        bc.body.addLayout(button_row(self.btn_add, self.btn_remove, None, self.chk_bypass))

        self.detail = Card("블록 설정")
        self.ch_chip = ChannelChip(self._set_channels)
        self.detail.add_header_widget(self.ch_chip)
        self.btn_big = QToolButton()
        self.btn_big.setText("⤢ 크게 보기")
        self.btn_big.setToolTip("블록 설정을 큰 창으로 (다시 누르거나 창을 닫으면 돌아와요)")
        self.btn_big.setAutoRaise(True)
        self.detail.add_header_widget(self.btn_big)
        self.drop_overlay = QLabel(self.detail)            # 블록을 끌어 그룹 설정 칸 위에 올리면
        self.drop_overlay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.drop_overlay.setWordWrap(True)
        self.drop_overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.drop_overlay.hide()
        self.detail_hint = hint("블록을 고르면 여기서 바꿔요.")
        self.detail.body.addWidget(self.detail_hint, 1, Qt.AlignmentFlag.AlignTop)
        self._build_editors()
        for k, w in self.editors.items():               # 늘어나는 편집기(표·글) 말고는 위에 붙임
            if k not in ("peq", "basic", "geq", "text", "profile", "group"):
                w.layout().addStretch(1)

        lower = QSplitter(Qt.Orientation.Horizontal)
        lower.setObjectName("lowerSplit")
        lower.setChildrenCollapsible(False)
        lower.setHandleWidth(10)
        lower.addWidget(bc)
        self._detail_host = QWidget()
        dh = QVBoxLayout(self._detail_host)
        dh.setContentsMargins(0, 0, 0, 0)
        dh.addWidget(self.detail)
        lower.addWidget(self._detail_host)
        lower.setStretchFactor(0, 3)
        lower.setStretchFactor(1, 5)
        bc.setMinimumWidth(336)
        self.detail.setMinimumWidth(360)
        self.split = QSplitter(Qt.Orientation.Vertical)
        self.split.setObjectName("mainSplit")
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(10)
        self.split.addWidget(gc)
        self.split.addWidget(lower)
        self.split.setStretchFactor(0, 3)              # 기본: 그래프 30 %
        self.split.setStretchFactor(1, 7)
        lower.setMinimumHeight(240)
        h = self.split.handle(1)
        h.setToolTip("끌어서 그래프 크기 조절 · 두 번 누르면 원래대로")
        h.setCursor(Qt.CursorShape.SplitVCursor)
        h.installEventFilter(self)
        sizes = ui_prefs.get("main_split2", None)
        if isinstance(sizes, list) and len(sizes) == 2 and all(isinstance(x, int) and x > 0 for x in sizes):
            QTimer.singleShot(0, lambda: self.split.setSizes(sizes))
        self.split.splitterMoved.connect(lambda *_: ui_prefs.put("main_split2", self.split.sizes()))
        body.addWidget(self.split, 1)

        # ---- 오른쪽 빠른 칸 (접고 펼침) ----
        from .quick_panel import QuickPanel
        self.quick = QuickPanel()
        self.quick.on_search = self.load_measurement
        self.quick.on_open_personal = lambda: self.open_calibration()
        self.quick.on_import_personal = self.show_personal_menu
        self.quick.on_open_autoeq = self.open_autoeq
        self.quick.on_open_phone = self.open_phone
        self.quick.on_open_ai = lambda: self.open_ai_eq()
        llm.connect()                                    # 저장해 둔 API 키가 있으면 가사 번역에 꽂음
        self.btn_phone = self.quick.btn_phone
        self.btn_connect = self.quick.btn_connect
        self.dev_status_lb = self.quick.dev_lb
        body.addWidget(self.quick)

        # ---- 모드 탭 (켜고 끈 상태를 저장해 두고 한 번에 바꾸기) ----
        from .mode_page import ModePage
        self.modes = ModePage(self)
        self._mode_tab = self.add_page("모드", self.modes, scroll=True)
        # ---- DSP 탭 (크로스피드 · 리버브 · 라우드니스 보정) ----
        from .dsp_page import DspPage
        self.dsp = DspPage(self)
        self._dsp_tab = self.add_page("DSP", self.dsp, scroll=True)
        # ---- 스템 탭 (보컬 · 드럼 · 베이스 · 나머지 따로) ----
        from .stems_page import StemsPage
        from .level_match import LevelMatch
        self.level = LevelMatch(self)                         # 자동 노멀라이즈
        self.stems = StemsPage(self)
        self._stems_tab = self.add_page("스템EQ", self.stems, scroll=True)
        # ---- 가사 탭 (지금 재생 중인 곡) ----
        from .lyrics_page import LyricsPage
        self.lyrics = LyricsPage(self)
        self._lyrics_tab = self.add_page("가사", self.lyrics)
        # ---- 월페이퍼 탭 (창 배경) ----
        from .wallpaper_page import WallpaperPage
        self.wall_page = WallpaperPage(self)
        self._wall_tab = self.add_page("월페이퍼", self.wall_page)

        # ---- 아래: 상태 ----
        self.apply_lb = StatusLine(theme.GREEN)          # 늘 한 줄 — 여러 줄로 늘면 위의 그래프가 노브를 돌릴 때마다 줄었다 늘었음
        self.err_lb = status_label(theme.RED, bold=False)
        self.apply_box = QWidget()                       # 글을 넣을 때마다 라벨이 스스로 다시 보이므로, 숨길 때는 이 칸을
        ab = QHBoxLayout(self.apply_box)
        ab.setContentsMargins(0, 0, 0, 0)
        ab.addWidget(self.apply_lb)
        sb = QHBoxLayout()
        sb.addWidget(self.apply_box, 1)
        sb.addWidget(self.err_lb, 1)
        root.addLayout(sb)
        self._viewing = False                            # 월페이퍼 탭을 접음: 이름 · 탭과 접기 막대만 남김
        from .fold_handle import FoldHandle
        self.fold_handle = FoldHandle(central)           # 월페이퍼 탭에서만 보임 (배치 밖: 접어도 펴도 같은 자리)
        self.fold_handle.hide()
        self.fold_handle.clicked.connect(lambda: self.wall_page.set_folded(not self._viewing))
        central.installEventFilter(self)
        self.setCentralWidget(central)

        # ---- 타이머 ----
        self._save_timer = QTimer(self)               # 값을 바꾸는 동안은 모았다가 한 번에
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(350)
        self._save_timer.timeout.connect(lambda: self.apply(quiet=True))
        self._watch = QTimer(self)
        self._watch.setInterval(300)
        self._watch.timeout.connect(self._check_status)
        self._watch_left = 0
        self._graph_timer = QTimer(self)
        self._graph_timer.setSingleShot(True)
        self._graph_timer.setInterval(120)
        self._graph_timer.timeout.connect(self.update_graph)
        self._status_timer = QTimer(self)             # 장치마다 적용 중인지 (상태 파일) 가끔 다시 봄
        self._status_timer.setInterval(3000)
        self._status_timer.timeout.connect(lambda: (self._check_devices(), self._show_status(), self.tick_apps()))
        self._status_timer.start()
        self.auto_mode = auto_mode.AutoMode(ui_prefs.get("mode_auto"))      # 앱별 자동 전환
        # 재생 중 CPU 깨워 두기 (설정에서 켬, 기본 꺼짐) — 지난번에 올린 채로 꺼졌으면 먼저 되돌림
        self.cpu_floor = CpuFloor(paths.user_dir() / "cpu_floor.json")
        self.cpu_floor.recover()
        from PySide6.QtWidgets import QApplication as _QA
        if _QA.instance() is not None:
            _QA.instance().aboutToQuit.connect(self.cpu_floor.restore)
        self._dev_state: dict[str, tuple[str, str]] = {}
        self._editor_timer = QTimer(self)
        self._editor_timer.setInterval(300)
        self._editor_timer.timeout.connect(self._poll_editor)

        # ---- 연결 ----
        self.btn_settings.clicked.connect(self.open_settings)
        self.btn_undo.clicked.connect(self.undo)
        self.chk_on.toggled.connect(self._on_enabled)
        self.btn_ab.toggled.connect(self._compare)
        self.chk_bypass.toggled.connect(self._on_bypass)
        self.chain_cb.currentIndexChanged.connect(self._on_chain_cb)
        self.block_list.currentRowChanged.connect(lambda _r: self._show_detail())
        self.block_list.itemSelectionChanged.connect(self._on_selection)
        self.btn_connect.clicked.connect(self.connect_selected)
        self.btn_add.clicked.connect(self.show_add_menu)
        self.btn_remove.clicked.connect(self.remove_block)
        self.btn_big.clicked.connect(self.toggle_big)
        self.pre_knob.dial.valueChanged.connect(self._on_preamp_knob)
        self.chk_pre_auto.toggled.connect(self._on_preamp_auto)
        self.chk_limiter.toggled.connect(self._on_limiter)
        from PySide6.QtGui import QKeySequence, QShortcut
        QShortcut(QKeySequence("Ctrl+Z"), self, activated=self.undo)
        QShortcut(QKeySequence("Delete"), self.block_list, activated=self.remove_block)
        QShortcut(QKeySequence("F2"), self.block_list, activated=self.rename_block)
        QShortcut(QKeySequence("Ctrl+G"), self.block_list, activated=self.group_selected)
        QShortcut(QKeySequence("Ctrl+Up"), self.block_list, activated=lambda: self.move_block(-1))
        QShortcut(QKeySequence("Ctrl+Down"), self.block_list, activated=lambda: self.move_block(1))
        if cal_window is not None:
            self._attach_cal(cal_window)

        from .tray import Tray
        self.tray = Tray(self)
        from .updater import UpdateController
        self.updater = UpdateController(self, self.btn_update)
        self.updater.engine_check = self.engine_outdated
        self.updater.auto_check_later()
        self.updater.show_state()
        from .phone_remote import PhoneRemote
        self.phone_remote = PhoneRemote(self)
        QTimer.singleShot(1000, self.phone_remote.restore)
        QTimer.singleShot(1500, self._offer_engine_update)
        self.refresh()
        theme.on_change(self._on_theme)                   # 다크 ↔ 라이트: 블록 줄 색 (꺼진 줄 회색 · 전원 아이콘)
        QTimer.singleShot(1500, self._prewarm)
        self._glass_timer = QTimer(self)                  # 슬라이더를 끄는 동안 화면을 너무 자주 다시 안 칠하게
        self._glass_timer.setSingleShot(True)
        self._glass_timer.setInterval(40)
        self._glass_timer.timeout.connect(lambda: self._apply_glass())
        self.tabs.currentChanged.connect(lambda _i: self.wall_page.tab_changed())
        self.wall_page.restore()

    # ---------- 창 배경 (월페이퍼) ----------
    def set_glass(self, on: bool, tint: int, card: int):
        """배경이 비치는 정도. on=False 면 원래대로 불투명."""
        want = (int(tint), int(card)) if on else None
        if want != self._glass:
            self._glass = want
            self._glass_timer.start()

    def _apply_glass(self):
        self.setProperty("glass", self._glass is not None)
        self.setStyleSheet(theme.glass_qss(*self._glass) if self._glass is not None else "")
        for x in self._head:                             # 배경 위의 글자가 묻히지 않게 바탕색 그림자
            fx = None
            if self._glass is not None:
                fx = QGraphicsDropShadowEffect(x)
                fx.setBlurRadius(10)
                fx.setOffset(0, 0)
                fx.setColor(QColor(theme.BG))
            x.setGraphicsEffect(fx)
        refresh_plot_backgrounds()

    def set_viewing(self, on: bool):
        """월페이퍼 탭 접기: 이름 · 탭 · 접기 막대만 두고 나머지는 치움. 빈 곳은 마우스가 월페이퍼로 감."""
        on = bool(on)
        if on == self._viewing:
            return
        self._viewing = on
        self.rail.setVisible(not on)
        self.head_right.setVisible(not on)
        self._show_notice()
        self.apply_box.setVisible(not on)                # 적용 중인 장치 글은 숨기고, 오류 글만 (있을 때) 남김
        self.backdrop.set_interactive(on, self._empty_at if on else None)

    def _empty_at(self, x: int, y: int) -> bool:
        """화면 픽셀 자리에 누를 것이 없는지."""
        c = self.centralWidget()
        p = c.mapFromGlobal(QCursor.pos())
        return c.rect().contains(p) and c.childAt(p) in (None, self.pages, self.wall_page)

    def keyPressEvent(self, e):  # noqa: N802
        if e.key() == Qt.Key.Key_Escape and self.fold_handle.isVisible() and not isinstance(self.focusWidget(), QLineEdit):
            self.wall_page.set_folded(not self._viewing)
            return
        super().keyPressEvent(e)

    def _on_theme(self, *_a):
        try:
            self._relabel()
            self._show_power()
            for b in self.findChildren(QToolButton):
                if b.property("folder"):
                    b.setIcon(folder_icon(theme.TEXT2))
            if self._glass is not None:
                self._apply_glass()
        except RuntimeError:                              # 창이 이미 닫힘
            pass

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Resize and obj is self.centralWidget():
            self.fold_handle.place()
        # 그래프 경계 두 번 누르기 → 원래 비율
        if getattr(self, "split", None) is not None and obj is self.split.handle(1) \
                and ev.type() == QEvent.Type.MouseButtonDblClick:
            total = sum(self.split.sizes())
            self.split.setSizes([total * 3 // 10, total - total * 3 // 10])
            ui_prefs.put("main_split2", None)
            return True
        return super().eventFilter(obj, ev)

    # ================= 블록 설정 편집기 =================
    def _build_editors(self):
        body = self.detail.body
        self.editors: dict[str, QWidget] = {}

        def panel(kind) -> QVBoxLayout:
            w = QWidget()
            lay = QVBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(theme.SP2)
            w.setVisible(False)
            body.addWidget(w, 1)
            self.editors[kind] = w
            return lay

        # 여러 개 골랐을 때
        self.multi_w = QWidget()
        ml = QVBoxLayout(self.multi_w)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(theme.SP2)
        self.multi_lb = plain(QLabel(""))
        self.multi_lb.setWordWrap(True)
        ml.addWidget(self.multi_lb)
        self.btn_multi_group = QPushButton("그룹으로 묶기")
        role(self.btn_multi_group, "primary")
        self.btn_multi_group.setToolTip("고른 블록을 새 그룹 하나로 (Ctrl+G)")
        self.btn_multi_on = QPushButton("모두 켜기")
        self.btn_multi_off = QPushButton("모두 끄기")
        self.btn_multi_del = QPushButton("모두 삭제")
        role(self.btn_multi_del, "danger")
        ml.addLayout(button_row(self.btn_multi_group, self.btn_multi_on, self.btn_multi_off, None, self.btn_multi_del))
        ml.addWidget(hint("고른 줄 하나를 끌면 다 같이 옮겨요. Ctrl+클릭 = 하나씩 더하기/빼기, Shift+클릭 = 사이를 모두."))
        ml.addStretch(1)
        self.multi_w.setVisible(False)
        body.addWidget(self.multi_w, 1)
        self.btn_multi_group.clicked.connect(self.group_selected)
        self.btn_multi_on.clicked.connect(lambda: self.enable_selected(True))
        self.btn_multi_off.clicked.connect(lambda: self.enable_selected(False))
        self.btn_multi_del.clicked.connect(self.remove_block)
        # Auto EQ (블록이 자기 측정을 들고 있음) · 개인화 프로필 (이름으로)
        lay = panel("profile")
        self.ed_ae_sum = plain(QLabel(""))
        self.ed_ae_sum.setWordWrap(True)
        lay.addWidget(self.ed_ae_sum)
        self.ed_ae_meas = QPushButton("측정 고르기…")
        role(self.ed_ae_meas, "primary")
        self.ed_ae_clear = QPushButton("측정 지우기")
        role(self.ed_ae_clear, "ghost")
        self.ed_ae_clear.setToolTip("이 블록에 불러온 측정과 그걸로 만든 필터를 지워요 (되돌리기 가능)")
        self.ed_ae_more = QPushButton("자세히 (타겟 · 필터)…")
        self.ed_ae_row = QWidget()
        self.ed_ae_row.setLayout(button_row(self.ed_ae_meas, self.ed_ae_more, None, self.ed_ae_clear))
        self.ed_ae_row.layout().setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.ed_ae_row)
        self.ed_profile = QComboBox()
        self.ed_profile_open = QPushButton("이 프로필 고치기…")
        role(self.ed_profile_open, "soft")
        self.ed_profile_row = QWidget()
        self.ed_profile_row.setLayout(button_row(muted_label("프로필"), self.ed_profile, None, self.ed_profile_open))
        self.ed_profile_row.layout().setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.ed_profile_row)
        self.ed_ae_list = QPlainTextEdit()
        self.ed_ae_list.setReadOnly(True)
        self.ed_ae_list.setMinimumHeight(90)
        self.ed_ae_list.setStyleSheet("font-family: Consolas, monospace;")
        self.ed_ae_list.setToolTip("만들어진 필터 (읽기 전용)")
        lay.addWidget(self.ed_ae_list, 1)
        self.ed_ae_flt = PeqEditor(types=chains.GAIN_TYPES, source=True)      # 만들어진 필터 = 바로 고치는 표
        self.ed_ae_flt.on_change = self._ae_rows_edited
        self._ae_rows_key = None
        lay.addWidget(self.ed_ae_flt, 1)
        self.ed_ae_reset = QPushButton("자동 값으로 되돌리기")
        role(self.ed_ae_reset, "ghost")
        self.ed_ae_reset.setToolTip("손으로 고친 필터를 버리고 측정 · 타겟 · 개인화 값으로 다시 계산해요 (Ctrl+Z 로 되돌리기)")
        self.ed_ae_flt.bottom.addWidget(self.ed_ae_reset)
        self.ed_ae_reset.clicked.connect(self.reset_ae_rows)
        self.ed_ae_peq = QPushButton("PEQ로 바꿔서 고치기")
        role(self.ed_ae_peq, "ghost")
        self.ed_ae_peq.setToolTip("이전 버전의 보정이라 바로 못 고쳐요 — 같은 소리의 PEQ 그룹으로 바꿔서 고쳐요 (되돌리기 가능)")
        lay.addLayout(button_row(self.ed_ae_peq, None))
        self.ed_ae_hint = hint("")
        lay.addWidget(self.ed_ae_hint)
        self.ed_profile.activated.connect(lambda _i: self._pick_profile(self.ed_profile.currentData() or ""))
        self.ed_profile_open.clicked.connect(self._open_block_profile)
        self.ed_ae_meas.clicked.connect(lambda: self.load_measurement())
        self.ed_ae_clear.clicked.connect(lambda: self.clear_measurement())
        self.ed_ae_more.clicked.connect(self.open_autoeq)
        self.ed_ae_peq.clicked.connect(self.extract_peq)
        # PEQ · 기본 조정 · 그래픽 EQ
        for kind, cls in (("peq", PeqEditor), ("basic", BasicEditor), ("geq", GeqEditor)):
            lay = panel(kind)
            ed = cls()
            ed.on_change = self._editor_changed
            lay.addWidget(ed, 1)
            setattr(self, f"ed_{kind}", ed)
        # 크로스피드
        lay = panel("crossfeed")
        lay.addWidget(hint("헤드폰 · 이어폰 소리를 앞에 놓인 스피커 두 개로 듣는 것처럼 바꿔요. 가운데 소리(보컬)는 그대로예요."))
        lay.addWidget(hint("개인화 창의 미리 듣기 · 내보내기 · 폰에도 같이 들어가요."))
        # 리버브 (노브)
        lay = panel("reverb")
        self.ed_reverb = ReverbEditor()
        self.ed_reverb.on_change = self._editor_changed
        lay.addWidget(self.ed_reverb)
        # 라우드니스 보정
        lay = panel("loudness")
        self.ed_loudness = LoudnessEditor()
        self.ed_loudness.on_change = self._editor_changed
        self.ed_loudness.on_calibrate = self.calibrate_loudness
        lay.addWidget(self.ed_loudness)
        # 프리셋 (예전 방식: 파일을 통째로 Include)
        lay = panel("preset")
        self.ed_preset = QComboBox()
        self.ed_preset_import = folder_button("다른 프리셋 파일 불러오기")
        lay.addLayout(button_row(muted_label("프리셋"), self.ed_preset, self.ed_preset_import))
        self.ed_preset_expand = QPushButton("블록으로 펼치기")
        role(self.ed_preset_expand, "soft")
        self.ed_preset_expand.setToolTip("줄마다 PEQ · 기본 조정 · 컨볼루션 … 블록으로 펼쳐서 하나씩 고칠 수 있게 (소리는 그대로)")
        lay.addLayout(button_row(self.ed_preset_expand))
        self.ed_preset_note = hint("")
        lay.addWidget(self.ed_preset_note)
        self.ed_preset_msg = status_label(theme.ORANGE, bold=False)
        lay.addWidget(self.ed_preset_msg)
        self.ed_preset.activated.connect(lambda _i: self._set_param("name", self.ed_preset.currentData() or ""))
        self.ed_preset_import.clicked.connect(self.import_preset)
        self.ed_preset_expand.clicked.connect(self.expand_preset_block)
        # VST
        lay = panel("vst")
        self.ed_vst_name = name_label()
        self.ed_vst_swap = folder_button("다른 플러그인으로 바꾸기")
        lay.addLayout(button_row(self.ed_vst_name, self.ed_vst_swap, None))
        self.ed_vst_path = plain(QLabel(""))
        self.ed_vst_path.setWordWrap(True)
        role(self.ed_vst_path, "hint")
        lay.addWidget(self.ed_vst_path)
        self.ed_vst_edit = QPushButton("편집 창")
        role(self.ed_vst_edit, "primary")
        lay.addLayout(button_row(self.ed_vst_edit, None))
        self.chk_vst_live = QCheckBox("바꾸면 바로 적용")
        self.chk_vst_live.setToolTip("켜면 편집 창에서 바꾸는 대로 엔진에 바로 걸어요. 플러그인이 불안정하면 꺼 두세요 — "
                                     "그러면 편집 창을 닫을 때 한 번만 저장하고 적용해요.")
        self.chk_vst_live.setChecked(bool(ui_prefs.get("vst_live", True)))
        lay.addWidget(self.chk_vst_live)
        lay.addWidget(hint("편집 창을 닫으면 그 상태가 저장돼요. 채널은 플러그인과 장치에 맞춰 알아서 잡아요."))
        self.ed_vst_msg = status_label(theme.ORANGE, bold=False)
        lay.addWidget(self.ed_vst_msg)
        self.ed_vst_files = status_label(theme.ORANGE, bold=False)
        lay.addWidget(self.ed_vst_files)
        self.ed_vst_allow = QPushButton("읽을 수 있게 하기")
        self.ed_vst_allow.setToolTip(self.ALLOW_TIP)
        self.ed_vst_allow.hide()
        lay.addLayout(button_row(self.ed_vst_allow, None))
        self.ed_vst_allow.clicked.connect(lambda: self.allow_vst_files(self._block()))
        self.ed_vst_edit.clicked.connect(lambda: self.edit_plugin())
        self.ed_vst_swap.clicked.connect(lambda: self.show_swap_menu())
        self.chk_vst_live.toggled.connect(lambda on: ui_prefs.put("vst_live", bool(on)))
        # 컨볼루션
        lay = panel("convolution")
        self.ed_conv_lb = name_label()
        self.ed_conv_pick = folder_button("다른 WAV 파일 고르기")
        lay.addLayout(button_row(self.ed_conv_lb, self.ed_conv_pick, None))
        self.ed_conv_note = status_label(theme.ORANGE, bold=False)
        lay.addWidget(self.ed_conv_note)
        lay.addWidget(hint("WAV 의 채널이 적용 채널에 차례로 걸려요. 여러 채널을 섞는 파일(BRIR)은 '프리셋 가져오기'로 넣으세요."))
        self.ed_conv_pick.clicked.connect(lambda: self.pick_convolution())
        # 방 보정
        lay = panel("room")
        self.ed_room_lb = plain(QLabel(""))
        self.ed_room_open = QPushButton("측정 · 보정…")
        role(self.ed_room_open, "primary")
        lay.addLayout(button_row(self.ed_room_lb, None, self.ed_room_open))
        lay.addWidget(hint("측정 마이크로 듣는 자리 몇 곳을 재서 스피커·방 응답을 보정해요."))
        self.ed_room_open.clicked.connect(self.open_room)
        # 그룹
        lay = panel("group")
        self.ed_group_name = QLineEdit()
        self.ed_group_name.setMaxLength(40)
        self.ed_group_swap = folder_button("다른 프리셋 파일로 바꾸기 (자리 · 켜짐 · 적용 채널은 그대로)")
        lay.addLayout(button_row(muted_label("이름"), self.ed_group_name, self.ed_group_swap))
        self.ed_group_swap.clicked.connect(lambda: self.swap_preset())
        self.ed_group_src = plain(QLabel(""))
        self.ed_group_src.setWordWrap(True)
        role(self.ed_group_src, "hint")
        lay.addWidget(self.ed_group_src)
        self.grp_scroll = QScrollArea()                 # 안의 블록 설정을 한꺼번에
        self.grp_scroll.setWidgetResizable(True)
        self.grp_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.grp_w = QWidget()
        self.grp_lay = QVBoxLayout(self.grp_w)
        self.grp_lay.setContentsMargins(0, 0, 6, 0)
        self.grp_lay.setSpacing(theme.SP3)
        self.grp_scroll.setWidget(self.grp_w)
        lay.addWidget(self.grp_scroll, 1)
        self.ed_group_add = QPushButton("+ 넣기 ▾")
        role(self.ed_group_add, "soft")
        self.ed_group_add.setToolTip("이 그룹 안에 PEQ · 기본 조정 · 그래픽 EQ … 를 더해요")
        self.ed_group_view = QPushButton("원본 txt 보기")
        role(self.ed_group_view, "ghost")
        self.ed_group_reset = QPushButton("원본대로 되돌리기")
        role(self.ed_group_reset, "ghost")
        lay.addLayout(button_row(self.ed_group_add, None, self.ed_group_view, self.ed_group_reset))
        self.ed_group_add.clicked.connect(self._group_add_menu)
        self.ed_group_name.editingFinished.connect(
            lambda: self._set_param("name", self.ed_group_name.text().strip() or "그룹"))
        self.ed_group_view.clicked.connect(self.view_group_source)
        self.ed_group_reset.clicked.connect(self.reset_group_source)
        # 직접 쓰기
        lay = panel("text")
        self.ed_text = QPlainTextEdit()
        self.ed_text.setMinimumHeight(140)
        self.ed_text.setStyleSheet("font-family: Consolas, monospace;")
        lay.addWidget(self.ed_text, 1)
        self.ed_text_apply = QPushButton("적용")
        lay.addLayout(button_row(None, self.ed_text_apply))
        lay.addWidget(hint("EqualizerAPO 문법 그대로 (Filter · Copy · MultiConvolution · If · Hilbert · Velvet …). "
                           "파일 경로는 설정 폴더 기준."))
        self.ed_text_apply.clicked.connect(lambda: self._set_param("text", self.ed_text.toPlainText()))

    # ================= 엔진·장치 =================
    def reload_devices(self):
        if not engine_ctl.available():
            self.devices, self.info = [], engine_ctl.EngineInfo()
            return
        self._dev_gen += 1
        self._dev_stamp = engine_ctl.device_stamp()
        try:
            self.devices, self.info = engine_ctl.list_devices()
        except Exception as e:  # noqa: BLE001
            self.engine_lb.setText(f"장치 목록을 못 읽었어요: {e}")

    # ---------- 켜 둔 동안 장치가 바뀜 (꽂기 · 빼기 · 기본 장치 · Windows 가 연결을 풂) ----------
    def _check_devices(self):
        """가볍게 보고, 달라졌으면 장치 목록을 뒤에서 다시 읽음."""
        if self._dev_reading or not engine_ctl.available():
            return
        stamp = engine_ctl.device_stamp()
        if stamp is None or stamp == self._dev_stamp:
            return
        self._dev_stamp, self._dev_reading, gen = stamp, True, self._dev_gen

        def done(res, err):
            self._dev_reading = False
            if err is None and gen == self._dev_gen:       # 그사이 다른 곳에서 다시 읽었으면 그게 새것
                self._devices_changed(*res)
        self._run_bg(engine_ctl.list_devices, done)

    def _devices_changed(self, devices: list, info):
        if (devices, info) == (self.devices, self.info):
            return
        was, self.devices, self.info = self.info.installed, devices, info
        if info.installed != was:
            return self.refresh()
        for d in devices:                                  # 블록 · 되돌리기는 안 건드리고 줄만 더함 (자리가 안 바뀌게 맨 끝에)
            if d.attached and self.setup.chain_for(d.id) is None:
                self.setup.chains.append(chains.Chain(d.id, d.label))
        self._show_engine()
        self._show_status()
        self._refresh_chain_view()
        self._show_notice()

    def _find_notice(self) -> tuple | None:
        """알릴 것 하나: (열쇠, 장치, 글, 단추). 풀린 장치 → EQ 가 안 걸린 기본 장치. '✕' 를 누른 것은 빼고."""
        if not self.info.installed:
            return None
        off = set(ui_prefs.get("device_notice_off", None) or [])
        again = {d.id.lower() for d in self.devices if d.attached} & off
        if again:                                          # 다시 연결한 장치는 다음에 풀리면 또 알림
            off -= again
            ui_prefs.put("device_notice_off", sorted(off))
        todo = [d for d in sorted(self.devices, key=lambda d: not d.default)
                if not d.attached and d.kind != "asio" and d.id.lower() not in off]
        for d in todo:
            if d.backup:                                   # 우리가 연결해 뒀는데 밖에서 풀림 (직접 해제하면 기록도 지워짐)
                why = ("Equalizer APO 가 이 장치를 가져갔어요" if "equalizerapo" in d.others else "Windows · 드라이버 업데이트 뒤에 생겨요")
                return d.id.lower(), d, f"{d.label}: 연결이 풀려서 EQ 가 안 걸려요 ({why})", "다시 연결"
        if todo and todo[0].default and any(d.attached for d in self.devices):
            return todo[0].id.lower(), todo[0], f"{todo[0].label}: Windows 기본 장치인데 EQ 가 안 걸려 있어요", "연결하기"
        return None

    def _show_notice(self):
        n = self._find_notice()
        self._notice = None if n is None else (n[0], n[1].id)
        if n is not None:
            self.notice_lb.setText(n[2])
            self.btn_notice.setText(n[3])
        self.notice.setVisible(n is not None and not self._viewing)

    def _notice_connect(self):
        d = self._device(self._notice[1]) if self._notice else None
        if d is not None and not d.attached:
            self.connect_device(d)

    def _notice_dismiss(self):
        if self._notice:
            ui_prefs.put("device_notice_off", sorted({*(ui_prefs.get("device_notice_off", None) or []), self._notice[0]}))
        self._show_notice()

    def refresh(self):
        self.reload_devices()
        if self.info.installed:
            first = not (chains.folder_of(self.info) / chains.CHAINS_JSON).is_file()
            before = next((b.params["ae"] for _c, b in self.setup.blocks("profile") if b.params.get("ae")), None)
            kara = self.setup.mr, self.setup.key, self.setup.ahead      # 노래방 중에 설정 창을 닫음 · 백업을 되살림: 노래방은 그대로
            self.setup = chains.load(self.info)
            if first and before:                        # 엔진을 설치하기 전에 불러온 측정은 그대로 이어 씀
                b = next((b for _c, b in self.setup.blocks("profile") if b.params.get("ae") == {}), None)
                if b is not None:
                    b.params["ae"] = before
            expanded = self.auto_expand_presets()       # 파일 통째 프리셋 → 한 블록 (안의 내용은 설정에서 바로)
            if self.setup.ai_ab or self.setup.raw_ab or self.setup.mr:     # 원음과 비교 · 노래방 중에 앱이 꺼졌음 → 원래대로
                self.setup.ai_ab, self.setup.raw_ab, self.setup.mr, expanded = "", False, 0.0, True
            if any(kara):
                self.setup.mr, self.setup.key, self.setup.ahead = kara
                expanded = True
            if self.setup.rescued:                      # 설정 파일이 깨져 있었음 → 되살린 것을 바로 저장하고 알림
                expanded, why = True, self.setup.rescued
                QTimer.singleShot(0, lambda: QMessageBox.information(self, "설정을 되살렸어요", why + "\n\n"
                                  "다른 때의 설정으로 바꾸려면 설정 창의 '예전 설정으로 되돌리기'를 누르세요."))
            if first or expanded:                       # 예전 설정에서 옮겨 왔으면 바로 새 형식으로
                self.apply(quiet=True)
        elif not any(True for _ in self.setup.blocks()):
            self.setup.main_chain().blocks.append(chains.Block.new("profile", ae={}))
        attached = {d.id.lower() for d in self.devices if d.attached}
        self.setup.chains = [c for c in self.setup.chains          # 연결도 안 됐고 블록도 없는 장치 줄은 치움
                             if not c.device or c.used() or c.device.lower() in attached]
        for d in self.devices:                          # 엔진을 연결한 장치는 늘 한 줄 (비어 있어도)
            if d.attached and self.setup.chain_for(d.id) is None:
                self.setup.chains.append(chains.Chain(d.id, d.label))
        self._show_engine()
        self._show_status()
        self._fill_chains(self._first_chain())
        self._show_notice()
        self._history = [(self.setup.to_json(), self._prof_snaps())]
        self.btn_undo.setEnabled(False)
        self._sync_spatial()

    def _show_engine(self):
        att = [d for d in self.devices if d.attached]
        if not engine_ctl.available():
            t = "엔진 파일이 없어요 (개발판이면 engine\\build.bat 로 먼저 빌드하세요)."
        elif not self.info.installed:
            t = "엔진이 설치되지 않았어요 — '보정' 탭 오른쪽의 '장치 연결…'을 누르세요."
        elif not att:
            t = "연결한 장치가 없어요 — '보정' 탭 오른쪽의 '장치 연결…'을 누르세요."
        else:
            t = ""
        self.engine_lb.setText(t)
        self.chk_on.blockSignals(True)
        self.chk_on.setChecked(self.setup.enabled)
        self.chk_on.setEnabled(self.info.installed)
        self.chk_on.blockSignals(False)
        self._show_power()
        self._show_preamp()

    def _show_power(self):
        on = self.chk_on.isChecked()
        self.chk_on.setIcon(power_icon("#FFFFFF" if on else theme.TEXT_OFF))
        raw = self.setup.raw_ab
        self.on_lb.setText("연결 전" if not self.info.installed else "원음 듣는 중" if on and raw else "EQ 켜짐" if on else "EQ 꺼짐 (원음)")
        self.btn_ab.blockSignals(True)
        self.btn_ab.setChecked(raw)
        self.btn_ab.blockSignals(False)
        self.btn_ab.setEnabled(on and self.info.installed)

    def _show_preamp(self):
        db = self.setup.preamp_for(self._chain())          # 자동이면 고른 장치의 값
        self.pre_knob.set(int(round(db * 10)))
        self.pre_knob.value_lb.setText(f"{db:+.1f} dB")
        self.chk_pre_auto.blockSignals(True)
        self.chk_pre_auto.setChecked(self.setup.preamp_auto)
        self.chk_pre_auto.blockSignals(False)
        self.chk_limiter.blockSignals(True)
        self.chk_limiter.setChecked(self.setup.limiter)
        self.chk_limiter.blockSignals(False)

    def _on_preamp_knob(self, v: int):
        self.setup.preamp_db, self.setup.preamp_dev = round(v / 10, 1), {}
        self.pre_knob.value_lb.setText(f"{self.setup.preamp_db:+.1f} dB")
        if self.setup.preamp_auto:
            self.setup.preamp_auto = False
            self.chk_pre_auto.blockSignals(True)
            self.chk_pre_auto.setChecked(False)
            self.chk_pre_auto.blockSignals(False)
        self._changed()

    def _on_preamp_auto(self, on: bool):
        if not on:                                         # 보이던 값 그대로 (이제 모든 장치에 같이)
            self.setup.preamp_db, self.setup.preamp_dev = self.setup.preamp_for(self._chain()), {}
        self.setup.preamp_auto = bool(on)
        if not on:
            self._changed("프리앰프 자동 끔")
        else:
            self._changed("프리앰프 자동 — 결과가 0 dB 를 넘는 만큼 내려요")

    def _on_limiter(self, on: bool):
        self.setup.limiter = bool(on)
        self._changed("리미터 켬 — 0 dB 를 넘는 순간만 줄여요" if on else "리미터 끔")

    # ---------- 엔진 설치·연결 (UAC) ----------
    def attach_mode(self) -> str:
        m = ui_prefs.get("attach_mode", "sfx-mfx")
        return m if m in ("sfx-mfx", "sfx-efx", "lfx-gfx") else "sfx-mfx"

    def run_setup(self, args: list[str], what: str) -> bool:
        """관리자 권한 명령 (설치·연결·해제·제거). 끝나면 장치 목록을 다시 읽음."""
        if not args:
            return False
        self.apply_lb.setText(f"{what} 중… (관리자 승인 창이 뜨면 '예'를 눌러 주세요. 소리가 몇 초 끊겨요)")
        res = engine_ctl.run_elevated(args)
        if res.cancelled:
            self.apply_lb.setText(f"{what}: 취소했어요.")
            return False
        if not res.ok:
            self.apply_lb.setText("")
            QMessageBox.warning(self, f"{what} 실패", "\n".join(res.errors) or "알 수 없는 오류")
        else:
            self.apply_lb.setText(f"{what} 끝")
            if warns := engine_ctl.warning_texts(res):
                toast(self, " · ".join(warns), 4000)
        was = self.info.installed
        self.refresh()
        if res.ok and self.info.installed and not was:
            self.apply(quiet=True)
        return res.ok

    def connect_device(self, dev: engine_ctl.Device, ask: bool = True) -> bool:
        others = ", ".join({"equalizerapo": "EqualizerAPO", "other": "드라이버 효과"}.get(o, o) for o in dev.others)
        msg = f"{dev.label} 에 딸깍EQ 를 연결할까요?\n관리자 승인 창이 한 번 뜨고, 소리가 몇 초 끊겨요."
        asio = dev.kind == "asio"
        if asio:
            msg += (f"\n\n재생 프로그램에 '{dev.name}{engine_ctl.ASIO_SUFFIX}' 라는 ASIO 장치가 새로 생겨요. 원래 장치는 그대로 있고, "
                    "새 장치를 고르면 EQ 가 걸려요 (64비트 프로그램만).")
        if not self.info.installed:
            msg += "\n(엔진 설치도 같이 해요)"
        if others:
            msg += f"\n\n지금 걸린 {others} 은(는) 연결하는 동안 꺼지고, 연결 해제하면 돌아와요."
        if ask and QMessageBox.question(self, "장치 연결", msg) != QMessageBox.StandardButton.Yes:
            return False
        args = engine_ctl.build_commands(install=not self.info.installed, attach=[dev], mode=self.attach_mode())
        if not self.run_setup(args, "장치 연결"):
            return False
        if self.setup.chain_for(dev.id) is None:
            self.setup.chains.append(chains.Chain(dev.id, dev.label))
        self._fill_chains(select=self._chain_index(dev.id))
        self.apply(quiet=True)
        if asio:
            QMessageBox.information(self, "ASIO 연결", f"재생 프로그램을 다시 켜고 출력 장치를\n'{dev.name}{engine_ctl.ASIO_SUFFIX}' 로 고르세요.")
        toast(self, f"{dev.label} 에 연결했어요")
        return True

    def disconnect_device(self, dev: engine_ctl.Device) -> bool:
        return self.run_setup(engine_ctl.build_commands(detach=[dev]), "연결 해제")

    def _chain_index(self, device: str) -> int:
        for i, c in enumerate(self.setup.chains):
            if c.device.lower() == device.lower():
                return i
        return 0

    def _device(self, guid: str) -> engine_ctl.Device | None:
        return next((d for d in self.devices if d.id.lower() == guid.lower()), None) if guid else None

    def connect_selected(self):
        c = self._chain()
        d = self._device(c.device) if c else None
        if d is None:
            if c is not None and not c.device and not any(x.attached for x in self.devices):
                self.show_device_menu(self.btn_connect)
            return
        if d.attached:
            if QMessageBox.question(self, "연결 해제", f"{d.label} 에서 엔진을 빼고 원래 상태로 돌릴까요?\n"
                                                      "이 장치의 블록은 남겨 둬요 (다시 연결하면 그대로).") \
                    == QMessageBox.StandardButton.Yes:
                self.disconnect_device(d)
        else:
            self.connect_device(d)

    def set_dither(self, bits: int, high_pass: bool):
        if (self.setup.dither, self.setup.dither_hp) != (bits, high_pass):
            self.setup.dither, self.setup.dither_hp = bits, high_pass
            self._changed("디더 끔" if not bits else f"디더 {bits}비트")

    def open_settings(self):
        from .settings_dialog import SettingsDialog
        d = SettingsDialog(self, self)
        d.exec()
        self.refresh()
        self.lyrics.ai_changed()

    def open_ai_settings(self, parent=None):
        """설정의 'AI' 칸만 (AI EQ 창 · 가사 탭에서)."""
        from .settings_dialog import AiDialog
        d = AiDialog(parent or self)
        d.exec()
        d.deleteLater()
        self.lyrics.ai_changed()

    def open_ai_eq(self):
        from .ai_eq_dialog import AiEqDialog
        if self._chain() is None:
            return
        d = AiEqDialog(self)
        d.exec()
        d.deleteLater()

    def chain_db(self, setup: chains.Setup, c: chains.Chain) -> dict:
        """체인 c 의 EQ 크기 응답 {"L", "R"} (GRID 위, 전체 프리앰프 빼고)."""
        from ..core.fr import GRID
        folder = chains.folder_of(self.info) if self.info.installed else Path(".")
        return chains.chain_response(setup, c, GRID, folder, live_text=self._live_text, profile_text=named_profile_text, master=False).db

    def block_list_changed(self, b: chains.Block | None, msg: str):
        """다른 창에서 블록을 넣고 · 바꾸고 · 뺀 뒤: 목록 · 설정 · 그래프를 맞추고 적용."""
        self._fill_blocks(select=None if b is None else self._row_of(b))
        self._show_detail()
        self._changed(msg)

    # ---------- 개인화 보정 창 (처음 열 때 만듦) ----------
    @property
    def state(self):
        return self.calibration().state

    def _attach_cal(self, cal):
        self.cal = cal
        cal.state.subscribe(self._on_state)
        cal.on_saved.append(self._on_profile_saved)
        self._sync_spatial()

    @staticmethod
    def _prewarm():
        """시작 화면이 뜬 뒤 쉬는 동안 개인화 창용 무거운 모듈(scipy 등)을 미리 읽어 둠 — 화면은 안 만듦."""
        def work():
            try:
                import app.state  # noqa: F401
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=work, daemon=True).start()

    def calibration(self):
        if self.cal is None:
            from PySide6.QtWidgets import QApplication
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                from .main_window import CalibrationWindow
                self._attach_cal(CalibrationWindow())
            finally:
                QApplication.restoreOverrideCursor()
        return self.cal

    def open_calibration(self, path: str | None = None):
        cal = self.calibration()
        if path and not cal.open_profile_path(path):
            return
        cal.showNormal()
        cal.raise_()
        cal.activateWindow()

    def _live_text(self) -> str:
        """예전 버전의 Auto EQ 블록이 쓰는 profile.txt (새로 쓰지는 않음 — 이제 블록마다 자기 보정을 들고 있음)."""
        try:
            return engine_ctl._decode((chains.folder_of(self.info) / engine_ctl.PROFILE_FILE).read_bytes()) \
                if self.info.installed else ""
        except OSError:
            return ""

    # ================= 체인 목록 =================
    def _chain(self) -> chains.Chain | None:
        r = self._chain_pos()
        return self.setup.chains[r] if 0 <= r < len(self.setup.chains) else None

    def _chain_pos(self) -> int:
        """고른 장치 줄의 setup.chains 자리 (목록에는 빈 줄이 안 보여서 목록 자리와 다름)."""
        d = self.chain_cb.currentData()
        return d if isinstance(d, int) else -1

    def _cb_index(self, chain_pos: int) -> int:
        return self.chain_cb.findData(chain_pos)

    def _chain_title(self, c: chains.Chain) -> str:
        dsp = [b for b in chains.dsp_blocks(c) if b.enabled]
        n = len(chains.leaves(c.blocks, enabled_only=True)) - len(dsp)
        if not c.device:
            on = [d for d in self.devices if d.attached]
            mark = "●" if on and any(self._dev_state.get(d.id.lower(), ("",))[0] == "●" for d in on) else ("◐" if on else "○")
            name = "모든 장치"
        else:
            d = self._device(c.device)
            name = d.label if d else c.name + ("  (장치 없음)" if self.devices else "")
            mark = self._dev_state.get(c.device.lower(), ("○",))[0] if d is not None and d.attached else "○"
        tail = (f"  ·  블록 {n}" if n else "") + (f"  ·  DSP {len(dsp)}" if dsp else "") + ("  ·  스템" if c.stems.get("on") else "") \
            or ("" if c.device else "  ·  비어 있음")
        return f"{mark}  " + ("(꺼짐) " if not c.enabled else "") + name + tail

    def _first_chain(self) -> int | None:
        """앱을 켜고 처음 채울 때만: 지난번에 골라 둔 장치 줄 (그 줄이 없어졌으면 None = 하던 대로)."""
        if self._device_restored:
            return None
        self._device_restored = True
        last = ui_prefs.get("last_device", None)
        if not isinstance(last, str):
            return None
        return next((i for i, c in enumerate(self.setup.chains) if c.device.lower() == last), None)

    def _remember_device(self):
        c = self._chain()
        if c is not None and ui_prefs.get("last_device", None) != c.device.lower():
            ui_prefs.put("last_device", c.device.lower())

    def _fill_chains(self, select: int | None = None):
        """장치 줄 목록: 블록이 있는 줄만 (+ 지금 고른 줄). 빈 줄은 '+ 장치 추가…' 메뉴에서 다시 골라요."""
        keep = self._chain_pos() if select is None else select
        n = len(self.setup.chains)
        if not 0 <= keep < n:
            keep = next((i for i, c in enumerate(self.setup.chains) if c.used()), 0)
        vis = [i for i, c in enumerate(self.setup.chains) if c.used() or i == keep] or [0]
        self._filling = True
        self.chain_cb.blockSignals(True)
        self.chain_cb.clear()
        for i in vis:
            self.chain_cb.addItem(self._chain_title(self.setup.chains[i]), i)
        self.chain_cb.insertSeparator(self.chain_cb.count())
        self.chain_cb.addItem("+ 장치 추가…", "add")                  # 맨 밑 두 칸: 누르면 장치 고르는 메뉴
        self.chain_cb.addItem("− 장치 빼기…", "remove")
        self.chain_cb.setCurrentIndex(max(0, self._cb_index(keep)))
        self._chain_idx = self.chain_cb.currentIndex()
        self.chain_cb.blockSignals(False)
        self._filling = False
        if select is not None:
            self._remember_device()
        self._show_preamp()
        self._fill_blocks()

    def _on_chain_cb(self, i: int):
        what = self.chain_cb.itemData(i)
        if what in ("add", "remove"):                             # '+ 장치 추가…' · '− 장치 빼기…' → 고르던 장치는 그대로 두고 메뉴
            self.chain_cb.blockSignals(True)
            self.chain_cb.setCurrentIndex(getattr(self, "_chain_idx", 0))
            self.chain_cb.blockSignals(False)
            QTimer.singleShot(0, self.show_device_menu if what == "add" else self.show_remove_menu)
            return
        self._chain_idx = i
        self._remember_device()
        self._show_preamp()
        self._fill_blocks()

    def show_device_menu(self, at=None):
        at = at or self.chain_cb
        m = QMenu(self)
        self._device_menu(m)
        m.exec(at.mapToGlobal(at.rect().bottomLeft()))

    def show_remove_menu(self):
        m = QMenu(self)
        self._remove_menu(m)
        m.exec(self.chain_cb.mapToGlobal(self.chain_cb.rect().bottomLeft()))

    def _hooked(self, guid: str) -> engine_ctl.Device | None:
        """엔진이 걸린 장치 (지금 안 꽂혀 있어도)."""
        d = self._device(guid) or next((x for x in engine_ctl.unplugged(self.devices, self.info) if x.id.lower() == guid.lower()), None)
        return d if d is not None and d.attached else None

    def _remove_menu(self, m: QMenu):
        """뺄 수 있는 장치: 줄이 있는 것 + 줄은 없지만 엔진이 걸린 것 (뽑아 둔 것도)."""
        rows = {c.device.lower(): (c.device, c.name) for c in self.setup.chains if c.device}
        for d in [x for x in self.devices if x.attached] + engine_ctl.unplugged(self.devices, self.info):
            rows.setdefault(d.id.lower(), (d.id, d.label))
        for guid, name in rows.values():
            d = self._device(guid)
            text = (d.label if d else name or guid).replace("&", "&&") + ("" if d else "  — 지금 없음")
            m.addAction(text, lambda guid=guid: self.remove_device(guid))
        if m.isEmpty():
            m.addAction("뺄 장치가 없어요").setEnabled(False)

    def _refresh_chain_view(self):
        """목록 글자 · 고른 줄 상태만 다시 (선택은 그대로)."""
        for k in range(self.chain_cb.count()):
            d = self.chain_cb.itemData(k)
            if isinstance(d, int) and 0 <= d < len(self.setup.chains):
                t = self._chain_title(self.setup.chains[d])
                if self.chain_cb.itemText(k) != t:
                    self.chain_cb.setItemText(k, t)
        c = self._chain()
        d = self._device(c.device) if c else None
        if c is None:
            t = ""
        elif not c.device:
            on = [x for x in self.devices if x.attached]
            t = ("모든 장치 · 걸리는 장치:\n" + "\n".join(
                f"{self._dev_state.get(x.id.lower(), ('◐',))[0]} {x.label}" for x in on) if on
                else "듣는 장치를 연결하면 컴퓨터 소리 전체에 EQ 가 걸려요.")
        elif d is None:
            t = f"{c.name}\n이 장치를 지금 찾을 수 없어요 (빠졌거나 꺼짐). 블록은 남아 있어요."
        elif not d.attached:
            t = f"{d.label}\n○ 연결 안 됨 — '장치 연결'을 누르면 이 장치에 걸려요."
        else:
            t = f"{d.label}\n" + " ".join(self._dev_state.get(d.id.lower(), ("◐", "연결됨")))
        self._show_mode()
        none = c is not None and not c.device and not any(x.attached for x in self.devices)     # 처음: 장치 고르는 메뉴
        self.quick.set_device(t, "장치 연결…" if none else None if d is None else ("연결 해제" if d.attached else "장치 연결"),
                              d is not None and d.attached, first=none)

    def _device_menu(self, m: QMenu):
        shown = {self.chain_cb.itemData(k) for k in range(self.chain_cb.count())}
        for i, c in enumerate(self.setup.chains):                  # 블록이 없어서 목록에 안 보이는 줄
            if i not in shown:
                d = self._device(c.device) if c.device else None
                m.addAction("모든 장치" if not c.device else (d.label if d else c.name or c.device),
                            lambda i=i: self._fill_chains(select=i))
        have = {c.device.lower() for c in self.setup.chains}
        asio = False
        for d in self.devices:
            if d.id.lower() in have:
                continue
            if d.kind == "asio" and not asio:
                asio = True
                m.addSection("ASIO (재생 프로그램에서 고르는 장치)")
            m.addAction(d.label + ("" if d.attached else "  — 연결하기"), lambda d=d: self.add_device(d))
        if m.isEmpty():
            m.addAction("더 고를 장치가 없어요" if self.devices else "장치 목록을 못 읽었어요").setEnabled(False)

    def _fill_chain_menu(self):
        m = self.chain_menu
        m.clear()
        c = self._chain()
        if c is None:
            return
        d = self._device(c.device)
        if d is not None:
            m.addAction("연결 해제" if d.attached else "장치 연결", self.connect_selected)
        m.addAction(("블록 모두 켜기" if not c.enabled else "블록 모두 끄기"), self.toggle_chain)
        if c.device:
            m.addAction("이 장치 빼기", self.remove_chain)

    def add_device(self, d: engine_ctl.Device):
        if d.attached:
            self.add_chain(d.id, d.label)
        else:
            self.connect_device(d)

    def add_chain(self, device: str, name: str):
        if self.setup.chain_for(device) is not None:
            return
        self.setup.chains.append(chains.Chain(device, name))
        self._fill_chains(select=len(self.setup.chains) - 1)
        self._changed(f"{name} 줄을 만들었어요 — '+ 추가'로 이 장치에만 걸 블록을 넣으세요")

    def toggle_chain(self):
        c = self._chain()
        if c is None:
            return
        c.enabled = not c.enabled
        self._fill_chains()
        self._changed(("켰어요" if c.enabled else "껐어요") + f" · {'모든 장치' if not c.device else c.name}")

    def remove_chain(self):
        c = self._chain()
        if c is not None and c.device:
            self.remove_device(c.device)

    def remove_device(self, guid: str):
        """장치를 뺌: 엔진이 걸려 있으면 풀고 (뽑아 둔 장치도 — 안 풀면 다시 꽂을 때 또 걸림), 줄과 블록을 지움."""
        c, d, cur = self.setup.chain_for(guid), self._hooked(guid), self._chain()
        known = d or self._device(guid)
        name = known.label if known is not None and known.present else c.name if c is not None else known.label if known else guid
        cur = cur.device if cur is not None else ""
        q = f"'{name}' 을(를) 뺄까요?"
        if gone := [f"{t} {n}개" for t, n in (("블록", len(c.blocks)), ("모드", len(c.modes))) if n] if c is not None else []:
            q += f"\n이 장치의 {' · '.join(gone)}도 지워요."
        if d is not None:
            q += "\n관리자 확인 창이 한 번 뜨고, 소리가 몇 초 끊겨요."
        if QMessageBox.question(self, "장치 빼기", q) != QMessageBox.StandardButton.Yes:
            return
        if d is not None and not self.disconnect_device(d):
            return
        c = self.setup.chain_for(guid)
        if c is not None:
            self.setup.chains.remove(c)
        self._fill_chains(select=self._chain_index(cur))
        self._changed("장치를 뺐어요")

    # ================= 블록 목록 =================
    def _rows(self) -> list[tuple[chains.Block, list, int, bool]]:
        """목록 줄 → (블록, 들어 있는 목록, 깊이, 실제로 켜졌는지). DSP 탭 블록(체인 맨 끝)은 안 보임."""
        c = self._chain()
        out = []
        hidden = {id(b) for b in chains.dsp_blocks(c)} if c is not None else set()

        def add(lst, depth, on):                         # 그룹 안 그룹도 (펼친 그룹만 안의 줄을 보여 줌)
            for b in lst:
                if id(b) in hidden:
                    continue
                eff = on and b.enabled
                out.append((b, lst, depth, eff))
                if self._group_open(b):
                    add(b.children, depth + 1, eff)
        add(c.blocks if c else [], 0, True)
        return out

    def _group_open(self, b: chains.Block) -> bool:
        """목록에 안의 블록이 줄로 보이는 그룹: 직접 만든 그룹이고 접지 않았을 때.
        가져온 프리셋은 늘 한 줄 — 안의 내용은 블록 설정에 한꺼번에."""
        return b.kind == "group" and not b.params.get("source") and b.id not in self._folded

    def toggle_fold(self, b: chains.Block):
        if b.id in self._folded:
            self._folded.discard(b.id)
        else:
            self._folded.add(b.id)
        ids = {x.id for c in self.setup.chains for x, _d, _e in chains.walk(c.blocks) if x.kind == "group"}
        self._folded &= ids
        ui_prefs.put("folded_groups", sorted(self._folded))
        self._fill_blocks(select=self._row_of(b))

    def _row_of(self, b: chains.Block) -> int:
        return next((i for i, r in enumerate(self._rows()) if r[0] is b), -1)

    def _block(self) -> chains.Block | None:
        rows = self._rows()
        r = self.block_list.currentRow()
        return rows[r][0] if 0 <= r < len(rows) else None

    INDENT = 42                                        # 그룹 안 블록을 오른쪽으로 미는 폭
    ID_ROLE = Qt.ItemDataRole.UserRole + 1

    def _selected_ids(self) -> list[str]:
        return [str(it.data(self.ID_ROLE)) for it in self.block_list.selectedItems()]

    def _multi_blocks(self) -> list[chains.Block]:
        """여러 줄을 골랐으면 그 블록들 (위에서 아래로, 고른 그룹 안의 블록은 그룹에 딸려 가니 뺌). 하나면 빈 목록."""
        ids = set(self._selected_ids())
        if len(ids) < 2:
            return []
        out: list[chains.Block] = []
        for b, *_ in self._rows():
            if b.id in ids and not any(x.kind == "group" and chains.contains(x, b) for x in out):
                out.append(b)
        return out

    def _moving(self, b: chains.Block) -> list[chains.Block]:
        """b 를 잡고 끌면 (또는 b 의 전원을 누르면) 같이 바뀌는 블록들."""
        m = self._multi_blocks()
        ids = set(self._selected_ids())
        return m if m and b.id in ids else [b]

    def _on_selection(self):
        self._restyle_rows()
        if self._multi or len(self.block_list.selectedItems()) > 1:
            self._show_detail()

    def enable_selected(self, on: bool, blocks: list | None = None):
        bs = self._multi_blocks() if blocks is None else blocks
        for b in bs:
            b.enabled = on
        self._fill_blocks()
        self._changed(f"블록 {len(bs)}개 {'켬' if on else '끔'}")

    def group_selected(self) -> chains.Block | None:
        """고른 블록들 → 새 그룹 하나 (맨 위 블록 자리에)."""
        c, bs = self._chain(), self._multi_blocks() or ([self._block()] if self._block() is not None else [])
        if c is None or not bs:
            return None
        lst, _g = chains.find_parent(c, bs[0])
        g = chains.Block.new("group", name=self._new_group_name(c))
        lst.insert(next(i for i, x in enumerate(lst) if x is bs[0]), g)
        chains.move_many(c, bs, g, 0)
        self._fill_blocks(select=self._row_of(g))
        self._changed(f"블록 {len(bs)}개를 '{g.params['name']}' 그룹으로 묶었어요")
        self.ed_group_name.setFocus()
        self.ed_group_name.selectAll()
        return g

    def _block_text(self, rows, i: int) -> str:
        b, lst, depth, _eff = rows[i]
        if depth == 0:
            n = sum(1 for r in rows[:i + 1] if r[2] == 0)
            return f"{n}. {b.label()}"
        return f"{lst.index(b) + 1}) {b.label()}"

    def block_row_text(self, i: int) -> str:
        it = self.block_list.item(i)
        return "" if it is None else str(it.data(Qt.ItemDataRole.UserRole) or "")

    def _block_row(self, it: QListWidgetItem, b: chains.Block, text: str, depth: int, eff: bool):
        """한 줄: 왼쪽 전원 버튼 (누르면 켜고 끔) + 이름. 꺼졌으면 (그룹이 꺼져서 같이 꺼진 것도) 회색."""
        it.setText("")
        it.setData(Qt.ItemDataRole.UserRole, text)
        it.setData(self.ID_ROLE, b.id)
        it.setToolTip(text)
        w = self.block_list.itemWidget(it)
        if w is None:
            w = QWidget()                                    # 바깥: 그룹 안이면 왼쪽을 띄움
            outer = QHBoxLayout(w)
            outer.setSpacing(0)
            box = QWidget()                                  # 안쪽: 은은한 둥근 네모
            box.setObjectName("blockRow")
            box.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            outer.addWidget(box)
            lay = QHBoxLayout(box)
            lay.setContentsMargins(6, 0, 4, 0)
            lay.setSpacing(6)
            btn = QToolButton()
            btn.setObjectName("power")
            btn.setCheckable(True)
            btn.setIconSize(QSize(14, 14))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            grip = QLabel("⋮⋮")
            grip.setToolTip("끌어서 옮기기")
            grip.setStyleSheet(f"color: {theme.TEXT3}; background: transparent;")
            grip.setCursor(Qt.CursorShape.OpenHandCursor)
            lb = ElideLabel()
            tag = QLabel()
            fold = QToolButton()
            fold.setAutoRaise(True)
            fold.setFixedWidth(18)
            fold.setCursor(Qt.CursorShape.PointingHandCursor)
            fold.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            lay.addWidget(grip)
            lay.addWidget(fold)
            lay.addWidget(btn)
            lay.addWidget(lb, 1)
            lay.addWidget(tag)
            pen = QToolButton()
            pen.setObjectName("pencil")
            pen.setAutoRaise(True)
            pen.setIconSize(QSize(13, 13))
            pen.setFixedSize(20, 22)
            pen.setIcon(pencil_icon(theme.TEXT3))
            pen.setToolTip("이름 바꾸기 (F2)")
            pen.setCursor(Qt.CursorShape.PointingHandCursor)
            pen.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            rm = QToolButton()
            rm.setObjectName("rowRemove")
            rm.setAutoRaise(True)
            rm.setText("✕")
            rm.setFixedSize(20, 22)
            rm.setToolTip("블록 삭제 (Ctrl+Z 로 되돌리기)")
            rm.setCursor(Qt.CursorShape.PointingHandCursor)
            rm.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            rm.setStyleSheet(f"#rowRemove {{ color: {theme.TEXT3}; background: transparent; border: none; padding: 0; }}"
                             f"#rowRemove:hover {{ color: {theme.ACCENT}; }}")
            ends = QHBoxLayout()
            ends.setSpacing(2)
            ends.addWidget(pen)
            ends.addWidget(rm)
            lay.addLayout(ends)
            rm.clicked.connect(lambda _c=False, it=it: self._remove_clicked(it))
            w.remove = rm
            pen.clicked.connect(lambda _c=False, it=it: self._pencil_clicked(it))
            w.pencil = pen
            w.power, w.label, w.box, w.tag, w.fold = btn, lb, box, tag, fold
            btn.clicked.connect(lambda _c=False, it=it: self._power_clicked(it))
            fold.clicked.connect(lambda _c=False, it=it: self._fold_clicked(it))
            self.block_list.setItemWidget(it, w)
            it.setSizeHint(QSize(0, 42))                    # 둥근 네모 (위아래 여백 포함) — 전원 버튼이 잘리지 않게
        # 그룹 안은 첫 단계만 밀어 둠 (그룹이 겹겹이면 줄이 좁아져서). 접기 화살표 칸(24)보다 더 밀어야 전원 · 글자가 어긋나 보임
        w.layout().setContentsMargins(self.INDENT if depth else 0, 0, 0, 0)
        user_group = b.kind == "group" and not b.params.get("source")
        w.fold.setVisible(user_group)
        if user_group:
            folded = b.id in self._folded
            w.fold.setText("▸" if folded else "▾")
            w.fold.setToolTip("그룹 펼치기 (안의 블록을 줄로)" if folded else "그룹 접기 (한 줄로)")
        w.power.blockSignals(True)
        w.power.setChecked(b.enabled)
        w.power.blockSignals(False)
        w.power.setToolTip("끄기" if b.enabled else "켜기")
        w.power.setIcon(power_icon("#FFFFFF" if b.enabled else theme.TEXT_OFF))
        w.label.set_full(text)
        off = not eff
        w.label.setStyleSheet(f"color: {theme.TEXT_OFF}; background: transparent;" if off else "background: transparent;")
        ch = " ".join(str(b.params.get("ch", "")).split())
        tags = []
        if ch and ch.lower() != "all":
            tags.append(ch_label(ch))
        if b.kind == "group" and not b.params.get("source") and b.id in self._folded:
            tags.append("접힘")
        if not b.enabled:
            tags.append("꺼짐")
        w.tag.setText(" · ".join(tags))
        w.tag.setVisible(bool(tags))
        w.tag.setStyleSheet(f"color: {theme.TEXT3}; background: transparent; font-size: 12px;")
        self._row_style(it, w, off)

    def _row_style(self, it: QListWidgetItem, w: QWidget, off: bool | None = None):
        """줄마다 은은한 둥근 네모 (테두리는 배경에 녹게 옅게). 꺼진 줄은 회색으로 물듦, 고른 줄은 강조색."""
        if off is None:
            off = bool(w.property("off"))
        w.setProperty("off", off)
        sel = it.isSelected()

        def rgba(c: str, a: int) -> str:
            q = QColor(c)
            return f"rgba({q.red()},{q.green()},{q.blue()},{a})"
        bg = rgba(theme.ACCENT_SOFT, 255) if sel else rgba(theme.FILL, 235 if off else 110)
        line = rgba(theme.ACCENT, 70) if sel else rgba(theme.LINE, 110)
        w.box.setStyleSheet(f"#blockRow {{ background: {bg}; border: 1px solid {line}; border-radius: 9px; }}")

    def _restyle_rows(self):
        for i in range(self.block_list.count()):
            it = self.block_list.item(i)
            w = self.block_list.itemWidget(it)
            if w is not None:
                self._row_style(it, w)

    def _fold_clicked(self, it: QListWidgetItem):
        rows = self._rows()
        row = self.block_list.row(it)
        if 0 <= row < len(rows):
            self.toggle_fold(rows[row][0])

    def _pencil_clicked(self, it: QListWidgetItem):
        rows = self._rows()
        row = self.block_list.row(it)
        if 0 <= row < len(rows):
            self.rename_block(rows[row][0])

    def _remove_clicked(self, it: QListWidgetItem):
        """줄의 ✕: 그 블록만 지움 (다른 줄을 고른 채여도 고른 것은 그대로). 안이 찬 그룹만 한 번 물어봄."""
        rows, row, c = self._rows(), self.block_list.row(it), self._chain()
        if c is None or not 0 <= row < len(rows):
            return
        b = rows[row][0]
        if b.kind == "group" and b.children and QMessageBox.question(
                self, "블록 삭제", f"'{b.label()}' 을(를) 뺄까요?\n안의 블록 {len(b.children)}개도 같이 지워요.") \
                != QMessageBox.StandardButton.Yes:
            return
        cur, ids = self._block(), set(self._selected_ids())
        lst, _g = chains.find_parent(c, b)
        lst.pop(next(i for i, x in enumerate(lst) if x is b))
        self._drop_ae_window()
        left = [r[0] for r in self._rows() if r[0].id in ids]
        if len(left) > 1:
            self._fill_blocks(ids=[x.id for x in left])
        else:
            keep = left[0] if left else cur
            r = self._row_of(keep) if keep is not None else -1
            self._fill_blocks(select=r if r >= 0 else row)
        self._changed("블록을 뺐어요 — Ctrl+Z 로 되돌리기")

    def rename_block(self, b: chains.Block | None = None, name: str | None = None):
        """블록 이름 바꾸기 (연필 · F2). 비우면 자동 이름으로."""
        b = b or self._block()
        if b is None:
            return
        own = "name" if b.kind == "group" and not b.params.get("source") else "title"   # 그룹은 원래 이름 칸이 있음
        if name is None:
            name, ok = QInputDialog.getText(self, "이름 바꾸기", "블록 이름 (비우면 자동 이름)",
                                            text=str(b.params.get(own) or b.label()))
            if not ok:
                return
        name = " ".join(name.split())[:40]
        if own == "name":
            name = name or b.params.get("name") or self._new_group_name(self._chain())
        elif not b.params.get("title") and name == b.label():
            return                                      # 자동 이름 그대로 확인만 누름 → 계속 자동
        if name == (b.params.get(own) or ""):
            return
        if name:
            b.params[own] = name
        else:
            b.params.pop(own, None)
        self._fill_blocks()
        self._changed("이름을 바꿨어요")

    def _power_clicked(self, it: QListWidgetItem):
        row = self.block_list.row(it)
        rows = self._rows()
        if not 0 <= row < len(rows):
            return
        b = rows[row][0]
        many = self._moving(b)
        if len(many) > 1:                               # 여러 개 골랐으면 같이
            self.enable_selected(not b.enabled, many)
            return
        b.enabled = not b.enabled
        self._fill_blocks()
        self._changed(f"{b.label()} {'켬' if b.enabled else '끔'}")

    def _fill_blocks(self, select: int | None = None, ids=None):
        """줄 다시 만들기. select = 고를 줄 (없으면 지금 고른 것 그대로, 여러 개면 여러 개) · ids = 여러 개 고를 블록 id."""
        if self._filling:
            return
        ids = set(ids if ids is not None else self._selected_ids() if select is None else ())
        c = self._chain()
        if c is not None:
            chains.settle_dsp(c)
        keep = self.block_list.currentRow() if select is None else select
        rows = self._rows()
        self.block_list.blockSignals(True)
        self.block_list.clear()
        for i, (b, _l, depth, eff) in enumerate(rows):
            it = QListWidgetItem()
            self.block_list.addItem(it)
            self._block_row(it, b, self._block_text(rows, i), depth, eff)
        self.block_list.blockSignals(False)
        if rows:
            again = [i for i, r in enumerate(rows) if r[0].id in ids]
            many = len(again) > 1
            if many and keep not in again:
                keep = again[0]
            self.block_list.setCurrentRow(min(max(keep, 0), len(rows) - 1))
            if many:
                self.block_list.blockSignals(True)
                for i in again:
                    self.block_list.item(i).setSelected(True)
                self.block_list.blockSignals(False)
                self._restyle_rows()
        self.chk_bypass.blockSignals(True)
        self.chk_bypass.setChecked(self.setup.vst_bypass)
        self.chk_bypass.blockSignals(False)
        self._show_detail()
        self._refresh_chain_view()
        self.dsp.refresh()
        self.stems.refresh()
        self._graph_timer.start()

    def _relabel(self):
        """이름만 다시 (편집 중 선택이 흔들리지 않게)."""
        c = self._chain()
        if c is None:
            return
        rows = self._rows()
        for i, (b, _l, depth, eff) in enumerate(rows):
            it = self.block_list.item(i)
            if it is not None:
                self._block_row(it, b, self._block_text(rows, i), depth, eff)
        i = self.chain_cb.currentIndex()
        if isinstance(self.chain_cb.itemData(i), int):
            self.chain_cb.setItemText(i, self._chain_title(c))

    # 크로스피드 등은 DSP 탭에서. 방 보정(room)은 아직 안 내놓음 (12-18 사용자 결정): 메뉴에만 없고, 이미 있는 블록 · 1.x 에서 옮긴 것은 그대로 작동
    MENU_GROUPS = (("peq", "basic", "geq"), ("preset", "vst", "convolution"), ("text",))

    def show_add_menu(self):
        self._add_menu().exec(self.btn_add.mapToGlobal(self.btn_add.rect().bottomLeft()))

    def _add_menu(self) -> QMenu:
        """큰 블록만 (필터 · 지연 같은 건 블록 설정 안에서 더함). 그룹 · Auto EQ · 개인화는 늘 그룹 밖에."""
        m = QMenu(self)
        m.setToolTipsVisible(True)
        cur = self._block()
        g = None if cur is None else (cur if cur.kind == "group" else self._parent_group(cur))
        info = {k: (n, d) for k, n, d in chains.KINDS}
        a = m.addAction(info["group"][0], lambda: self.add_block("group"))
        a.setToolTip(info["group"][1])
        m.addSeparator()
        a = m.addAction("Auto EQ…", lambda: self.add_block("profile"))
        a.setToolTip(info["profile"][1] + " — 먼저 기기 측정을 골라요")
        self._fill_personal_menu(m.addMenu("개인화 보정 프로필"))
        m.addSeparator()
        if g is not None:
            m.addSection(f"'{g.params.get('name') or '그룹'}' 안에 넣기")
        for gi, kinds in enumerate(self.MENU_GROUPS):
            if gi:
                m.addSeparator()
            for kind in kinds:
                name, desc = info[kind]
                if kind == "vst":
                    self._fill_plugin_menu(m.addMenu(name), None)
                    continue
                if kind == "preset":
                    a = m.addAction(name + "…", self.import_preset_blocks)
                else:
                    a = m.addAction(name, lambda k=kind: self.add_block(k))
                a.setToolTip(desc)
        return m

    def _fill_personal_menu(self, m: QMenu):
        """개인화 창에서 저장한 프로필 목록 — 고르면 블록으로."""
        names = [f.stem for f in list_profiles()]
        for n in names:
            m.addAction(n, lambda n=n: self.add_personal(n))
        if not names:
            m.addAction("저장한 프로필이 없어요").setEnabled(False)
        m.addSeparator()
        m.addAction("개인화 보정 열기…", lambda: self.open_calibration())

    def show_personal_menu(self):
        m = QMenu(self)
        self._fill_personal_menu(m)
        btn = self.quick.btn_import
        m.exec(btn.mapToGlobal(btn.rect().bottomLeft()))

    def add_personal(self, name: str) -> chains.Block | None:
        """개인화 프로필 가져오기: 지금 장치에 '개인화 · 이름' 블록."""
        return self.add_block("profile", profile=name)

    def _fill_plugin_menu(self, sub: QMenu, target: chains.Block | None):
        """설치된 플러그인 목록 + 파일에서 찾기. target 이 있으면 그 블록의 플러그인을 바꿈."""
        found = engine_ctl.menu_plugins(engine_ctl.scan_plugins())
        for p in found[:60]:
            sub.addAction(engine_ctl.plugin_display_name(p), lambda p=p: self.add_plugin(p, target))
        if found:
            sub.addSeparator()
        sub.addAction("파일에서 찾기…", lambda: self.add_plugin_file(target))

    def show_swap_menu(self, target: chains.Block | None = None, btn: QWidget | None = None):
        b, btn = target or self._block(), btn or self.ed_vst_swap
        if b is None or b.kind != "vst" or self._editor is not None:
            return
        m = QMenu(self)
        self._fill_plugin_menu(m, b)
        m.exec(btn.mapToGlobal(btn.rect().bottomLeft()))

    def _parent_group(self, b: chains.Block) -> chains.Block | None:
        c = self._chain()
        try:
            return chains.find_parent(c, b)[1] if c is not None else None
        except ValueError:
            return None

    def add_block(self, block_kind: str, /, **params) -> chains.Block | None:
        c = self._chain()
        if c is None:
            return None
        if block_kind == "preset" and not params:
            items = engine_ctl.list_imported_all(chains.folder_of(self.info)) if self.info.installed else []
            if items:
                params = {"name": items[0].name}
        if block_kind == "profile":
            params.setdefault("ae", {})
        b = chains.Block.new(block_kind, **params)
        cur = self._block()
        if block_kind == "profile" and cur is not None:       # 늘 그룹 밖 (그룹을 골라 뒀으면 그 그룹 바로 아래)
            i = next((i for i, x in enumerate(c.blocks) if x.kind == "group" and (x is cur or chains.contains(x, cur))), None)
            c.blocks.insert(len(c.blocks) if i is None else i + 1, b)
            return self._added_profile(b)
        group = None if block_kind == "group" or cur is None else (cur if cur.kind == "group" else self._parent_group(cur))
        if group is not None and group.params.get("source"):
            group = None                              # 가져온 프리셋 안은 블록 설정의 '+ 넣기'로
        if group is not None:
            self._folded.discard(group.id)
        if group is None and cur is not None and cur.kind == "group" and cur.params.get("source") and block_kind != "group":
            lst, group = chains.find_parent(c, cur)   # 프리셋이 직접 만든 그룹 안에 있을 수도
            lst.insert(next(i for i, x in enumerate(lst) if x is cur) + 1, b)
        elif group is None:
            c.blocks.append(b)                        # 그룹은 늘 맨 위 단계에 만듦
            if block_kind == "profile":
                return self._added_profile(b)
        elif cur is group:
            group.children.append(b)
        else:
            group.children.insert(group.children.index(cur) + 1, b)
        if block_kind == "group" and "name" not in params:
            b.params["name"] = self._new_group_name(c)
        self._fill_blocks(select=self._row_of(b))
        where = f" ('{group.params.get('name') or '그룹'}' 안)" if group is not None else ""
        self._changed(f"{chains.KIND_NAMES.get(block_kind, block_kind)} 블록을 넣었어요{where}")
        if block_kind == "room":
            self.open_room()
        elif block_kind == "convolution" and not b.params.get("file"):
            self.pick_convolution()
        elif block_kind == "group":
            self.ed_group_name.setFocus()
            self.ed_group_name.selectAll()
        elif block_kind == "peq" and not b.params.get("filters"):
            self.ed_peq.add_filter()
        return b

    def new_loudness(self) -> dict:
        """새 라우드니스 보정: 지금 볼륨을 기준으로 시작 (켜자마자 소리가 바뀌지 않게)."""
        v = LoudnessEditor.read_volume(self._volume_device())
        return {"ref_db": round(min(0.0, max(-60.0, v)), 1) if v is not None else 0.0}

    def calibrate_loudness(self, b: chains.Block):
        """소음계로 맞추기 창. 열려 있는 동안 보정을 꺼 두고 (되돌리기에는 안 남김) 닫으면 원래대로."""
        from .loudness_dialog import LoudnessCalDialog
        d = self._device(self._volume_device())
        dlg = LoudnessCalDialog(self, self._volume_device(), d.name if d is not None else "")
        was, b.enabled, self._measuring = b.enabled, False, True
        self._changed()
        try:
            ok = dlg.exec()
        finally:
            b.enabled, self._measuring = was, False
        if ok and dlg.result_ref is not None:
            b.params["ref_db"], b.params["phon"] = dlg.result_ref
        dlg.deleteLater()
        self._relabel()
        self._show_detail()
        self.dsp.refresh()
        self._changed(f"기준 볼륨 {b.params['ref_db']:.1f} dB · 기준 음압 {b.params['phon']:.0f} dB 로 맞췄어요" if ok else "")
        self._show_mode()

    def show_dsp(self):
        self.tabs.setCurrentIndex(self._dsp_tab)

    def _added_profile(self, b: chains.Block) -> chains.Block:
        """Auto EQ · 개인화 블록을 넣은 뒤: Auto EQ 면 측정부터 고르게."""
        self._fill_blocks(select=self._row_of(b))
        name = b.params.get("profile")
        self._changed(f"개인화 '{name}' 을(를) 넣었어요{self._double_note(b)}" if name else "Auto EQ 블록을 넣었어요 — 측정을 고르세요")
        if not name:
            self.load_measurement()
        return b

    def _double_note(self, b: chains.Block) -> str:
        """같은 소리에 기기 보정이 두 번 걸리면 알림 글."""
        c = self._chain()
        n = sum(1 for x in (self._live_profiles(c) if c is not None else []) if x is not b)
        return " · 다른 Auto EQ/개인화 블록도 켜져 있어요 (하나만 켜세요)" if n else ""

    def _live_profiles(self, c: chains.Chain) -> list[chains.Block]:
        """체인 c 의 장치에 실제로 걸리는 Auto EQ · 개인화 블록 ('모든 장치' 체인 포함)."""
        cs = [c] + ([self.setup.main_chain()] if c.device else [])
        return [b for x in cs if x.enabled for b in chains.leaves(x.blocks, enabled_only=True)
                if b.kind == "profile" and (b.params.get("profile") or b.params.get("ae") != {})]

    def _drag_group_target(self, b: chains.Block | None, gpos) -> chains.Block | None:
        """끄는 블록을 화면 좌표 gpos 에 놓으면 들어갈 그룹: 오른쪽에 그룹 설정이 떠 있고 그 칸 위면 그 그룹."""
        g = self._block()
        if b is None or gpos is None or g is None or g.kind != "group" or b is g or self._multi:
            return None
        if b.kind == "group" and chains.contains(b, g):          # 그룹을 자기 안의 그룹으로는 못 넣음
            return None
        if not self.detail.isVisible() or not self.detail.rect().contains(self.detail.mapFromGlobal(gpos)):
            return None
        return g

    def _drag_hover(self, b, gpos):
        g = self._drag_group_target(b, gpos)
        if g is None:
            self.drop_overlay.hide()
            return
        name = g.label() if g.params.get("source") else (g.params.get("name") or "그룹")
        self.drop_overlay.setText(f"여기 놓으면\n'{name}' 안으로")
        self.drop_overlay.setStyleSheet(
            f"background: rgba({QColor(theme.ACCENT).red()},{QColor(theme.ACCENT).green()},{QColor(theme.ACCENT).blue()},40);"
            f"border: 2px dashed {theme.ACCENT}; border-radius: 12px; color: {theme.ACCENT}; font-size: 16px; font-weight: 700;")
        self.drop_overlay.setGeometry(self.detail.rect().adjusted(4, 4, -4, -4))
        self.drop_overlay.raise_()
        self.drop_overlay.show()

    def _drag_drop_outside(self, b, gpos):
        g = self._drag_group_target(b, gpos)
        self.drop_overlay.hide()
        if g is not None:
            self.drop_block(b, g, len(g.children))

    def drop_block(self, b: chains.Block, group: chains.Block | None, index: int):
        """끌어서 놓기: b 를 group(없으면 맨 위) 의 index 자리로."""
        c = self._chain()
        if c is None:
            return
        many = self._moving(b)
        if len(many) > 1:
            if not chains.move_many(c, many, group, index):
                return
            if group is not None and self._row_of(many[0]) < 0:
                self._fill_blocks(select=self._row_of(group))
            else:
                self._fill_blocks(ids=[x.id for x in many])
            self._changed(f"블록 {len(many)}개를 옮겼어요")
            return
        if not chains.move_to(c, b, group, index):
            return
        r = self._row_of(b)
        self._fill_blocks(select=r if r >= 0 else self._row_of(group))   # 줄이 안 보이는 그룹(프리셋 · 접힘)이면 그룹을 고름
        if group is None and b is chains.dsp_block(c, b.kind):       # 그룹 안에 있던 크로스피드 등을 밖으로
            self._changed(f"{chains.KIND_NAMES[b.kind]} 은(는) 이제 'DSP' 탭에 있어요")
            return self.show_dsp()
        where = f"'{group.params.get('name') or '그룹'}' 안으로" if group is not None else ""
        self._changed(f"옮겼어요 {where}".strip())

    @staticmethod
    def _new_group_name(c: chains.Chain) -> str:
        names = {b.params.get("name") for b, *_ in chains.walk(c.blocks) if b.kind == "group"}
        return next(n for n in (f"그룹{i}" for i in range(1, len(names) + 2)) if n not in names)

    def _move_target(self, b: chains.Block | None, d: int):
        """▲(-1) ▼(+1) 로 옮길 곳: (원래 목록, 새 목록, 새 자리) 또는 None.
        그룹 안 맨 끝에서 더 가면 그룹 밖으로, 그룹 바로 옆 블록은 그룹 안으로 (그룹은 그룹 안에 못 들어감)."""
        c = self._chain()
        if c is None or b is None:
            return None
        g = self._parent_group(b)
        if g is not None:
            lst = g.children
            i = lst.index(b)
            if 0 <= i + d < len(lst):
                return lst, lst, i + d
            outer = chains.find_parent(c, g)[0]          # 그룹 끝에서 더 가면 그 그룹 밖으로
            gi = outer.index(g)
            return lst, outer, gi if d < 0 else gi + 1
        lst = c.blocks
        i = lst.index(b)
        j = i + d
        if not 0 <= j < len(lst) - len(chains.dsp_blocks(c)):       # 맨 끝 DSP 블록은 목록에 없음
            return None
        nb = lst[j]
        if nb.kind == "group" and self._group_open(nb):
            return lst, nb.children, len(nb.children) if d < 0 else 0
        return lst, lst, j

    def _move_many(self, bs: list, d: int):
        """고른 여러 개를 한 칸 위/아래로 (같은 단계일 때만)."""
        c = self._chain()
        lst, g = chains.find_parent(c, bs[0])
        if any(chains.find_parent(c, b)[0] is not lst for b in bs):
            toast(self, "그룹 안팎의 블록을 같이 골랐어요 — 마우스로 끌어서 옮기세요")
            return
        ids = {b.id for b in bs}
        rest = [x for x in lst if x.id not in ids]
        at = sum(1 for x in lst[:next(i for i, x in enumerate(lst) if x is bs[0])] if x.id not in ids) + d
        if not 0 <= at <= len(rest) - (len(chains.dsp_blocks(c)) if lst is c.blocks else 0):
            return
        lst[:] = rest[:at] + bs + rest[at:]
        self._fill_blocks(ids=ids)
        self._changed()

    def move_block(self, d: int):
        many = self._multi_blocks()
        if many:
            return self._move_many(many, d)
        b = self._block()
        t = self._move_target(b, d)
        if t is None:
            return
        src, dst, j = t
        if src is dst:
            i = src.index(b)
            src[i], src[j] = src[j], src[i]
        else:                                          # 그룹 안 ↔ 밖 (그룹 자리는 그대로라 j 가 맞음)
            src.remove(b)
            dst.insert(min(j, len(dst)), b)
        self._fill_blocks(select=self._row_of(b))
        self._changed()

    def toggle_block(self):
        b = self._block()
        if b is None:
            return
        b.enabled = not b.enabled
        self._fill_blocks()
        self._changed(f"{b.label()} {'켬' if b.enabled else '끔'}")

    def remove_block(self):
        c, b = self._chain(), self._block()
        if b is None:
            return
        many = self._multi_blocks()
        if many:
            if QMessageBox.question(self, "블록 삭제", f"고른 블록 {len(many)}개를 뺄까요?\n"
                                    + "\n".join("· " + x.label() for x in many[:12])) != QMessageBox.StandardButton.Yes:
                return
            for x in many:
                lst, _g = chains.find_parent(c, x)
                lst.pop(next(i for i, y in enumerate(lst) if y is x))
            self._drop_ae_window()
            self._fill_blocks()
            self._changed(f"블록 {len(many)}개를 뺐어요")
            return
        extra = f"\n안의 블록 {len(b.children)}개도 같이 지워요." if b.kind == "group" and b.children else ""
        if QMessageBox.question(self, "블록 삭제", f"'{b.label()}' 블록을 뺄까요?{extra}") != QMessageBox.StandardButton.Yes:
            return
        g = self._parent_group(b)
        (g.children if g is not None else c.blocks).remove(b)
        self._drop_ae_window()
        self._fill_blocks()
        self._changed("블록을 뺐어요")

    def _drop_ae_window(self):
        """Auto EQ 창에서 고치던 블록이 없어졌으면 창을 닫고 비움."""
        if self.ae is not None and self._ae_id and self._find_block(self._ae_id) is None:
            self.ae.hide()
            self._bind_ae(None)

    # ================= 블록 설정 =================
    def _show_detail(self):
        b = self._block()
        c = self._chain()
        many = self._multi_blocks()
        multi = self._multi = len(self.block_list.selectedItems()) > 1
        self.btn_remove.setEnabled(b is not None)
        self.btn_add.setEnabled(c is not None)
        for k, w in self.editors.items():
            w.setVisible(b is not None and b.kind == k and not multi)
        self.multi_w.setVisible(multi)
        self.detail_hint.setVisible(b is None)
        self.btn_big.setVisible(b is not None or self._big is not None)
        title = "블록 설정"
        if b is not None:
            title = (b.label() if b.params.get("source") else (b.params.get("name") or "그룹")) if b.kind == "group" \
                else "개인화 보정 프로필" if b.kind == "profile" and b.params.get("profile") \
                else chains.KIND_NAMES.get(b.kind, "블록 설정")
            title = b.params.get("title") or title
        self.detail.title_lb.setText(f"블록 {len(many)}개" if multi else title)
        self.points.soon.start()                            # 아래에서 표를 채운 뒤에
        if multi:
            self.ch_chip.setVisible(False)
            self.multi_lb.setText("\n".join("· " + x.label() for x in many))
            return
        self.ch_chip.setVisible(b is not None and b.kind not in ("crossfeed", "reverb"))
        if b is None:
            return
        self.ch_chip.set_value(b.params.get("ch", ""), self._dev_chans())
        self._filling = True
        try:
            self._load_editor(b)
        finally:
            self._filling = False

    def _load_editor(self, b: chains.Block):
        p = b.params
        k = b.kind
        if k == "group":
            self.ed_group_name.setText(p.get("name", ""))
        if k == "group":
            src = p.get("source") or ""
            self.ed_group_src.setText(f"가져온 프리셋 '{src}' — 안의 내용을 여기서 바로 고쳐요 (가져온 그대로면 원본과 같은 소리)."
                                      if src else "그룹을 끄면 안의 블록이 한꺼번에 꺼져요. 목록에서 블록을 그룹 줄 가운데로 끌어 놓으면 "
                                                  "안에 들어가요. 줄 앞의 ▾ 로 목록에서 접어요.")
            self.ed_group_swap.setVisible(bool(src))
            self.ed_group_view.setVisible(bool(src))
            self.ed_group_reset.setVisible(bool(src))
            self._fill_group_view(b)
        if k == "profile":
            if self.ae is not None and self.ae.isVisible() and not p.get("profile"):
                self._bind_ae(b)                         # Auto EQ 창이 떠 있으면 고른 블록으로 바꿔 보여 줌
            self._fill_autoeq_summary()
            self.ed_profile.clear()
            if p.get("ae") != {}:                        # 측정이 있는 Auto EQ 블록이 프로필로 바뀐 것 (트레이) → 돌아갈 수 있게
                self.ed_profile.addItem("Auto EQ (이 블록의 측정)", chains.LIVE)
            for f in list_profiles():
                self.ed_profile.addItem(f.stem, f.stem)
            i = self.ed_profile.findData(p.get("profile") or chains.LIVE)
            if i < 0:
                self.ed_profile.addItem(f"{p.get('profile')} (파일 없음)", p.get("profile"))
                i = self.ed_profile.count() - 1
            self.ed_profile.setCurrentIndex(i)
        elif k in ("peq", "basic", "geq"):
            getattr(self, f"ed_{k}").load(b, self._dev_chans())
        elif k == "reverb":
            g = self._parent_group(b)
            lst = g.children if g is not None else (self._chain().blocks if self._chain() else [])
            i = next((n for n, x in enumerate(lst) if x is b), 0)
            self.ed_reverb.load(b, i > 0 and lst[i - 1].kind == "crossfeed")
        elif k == "loudness":
            self.ed_loudness.load(b, self._volume_device())
        elif k == "preset":
            self._fill_preset_combo(p.get("name", ""))
            in_group = self._parent_group(b) is not None
            self.ed_preset_expand.setVisible(in_group)
            self.ed_preset_note.setText(
                "그룹 안이라 파일을 통째로 걸어요. '블록으로 펼치기'를 누르면 그 자리에 블록으로 풀려요." if in_group else
                "장치 · 조건(If)에 따라 채널을 바꾸는 줄이 있어서 파일을 통째로 걸어요 (그대로 엔진이 읽어요).")
        elif k == "vst":
            self.ed_vst_name.set_full(f"{p.get('name', '')}   ({p.get('kind', '')})" if p.get("path") else "아직 플러그인을 안 골랐어요.")
            self.ed_vst_path.setText(p.get("path") or "")
            self.ed_vst_path.setVisible(bool(p.get("path")))
            self.ed_vst_swap.setEnabled(self._editor is None)
            self.ed_vst_edit.setEnabled(self._editor is None and engine_ctl.vst_exe() is not None)
            if self._editor is None:
                self.ed_vst_msg.setText("" if p.get("chunk") or not p.get("path") else
                                        "저장된 설정이 없어서 플러그인 기본값으로 돌아요 — '편집 창'에서 맞추고 닫으면 저장돼요.")
            self._show_vst_files(b)
            self._scan_vst_files(b)
        elif k == "convolution":
            self.ed_conv_lb.set_full(p.get("file") or "파일을 고르세요")
            self.ed_conv_lb.setToolTip(p.get("source") or p.get("file") or "")
            self._show_conv_note(self.ed_conv_note, b)
        elif k == "room":
            from ..core import speaker
            m = speaker.load_measurement(chains.folder_of(self.info)) if self.info.installed else None
            self.ed_room_lb.setText(b.label() + (f" · 측정 {m.positions}곳" if m else " · 아직 측정 안 함"))
        elif k == "text":
            self.ed_text.setPlainText(str(p.get("text", "")))

    # ---------- 그룹 설정: 안의 블록을 한꺼번에 ----------
    GROUP_ADD = ("peq", "basic", "geq", "convolution", "text")

    def _fill_group_view(self, g: chains.Block):
        lay = self.grp_lay
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        chans = self._dev_chans()
        if not g.children:
            lay.addWidget(hint("비어 있어요 — 아래 '+ 넣기'로 더하거나, 목록에서 블록을 그룹 줄 가운데로 끌어 놓으세요."))
        for i, x in enumerate(g.children):
            lay.addWidget(self._group_section(g, i, x, chans))
        lay.addStretch(1)

    def _group_section(self, g: chains.Block, i: int, x: chains.Block, chans: list[str]) -> QWidget:
        """그룹 안 블록 하나: 머리(켜기 · 이름 · 적용 채널 · 빼기) + 그 블록 편집기."""
        box = QFrame()
        box.setObjectName("subCard")
        box.setStyleSheet(f"#subCard {{ border: 1px solid {theme.LINE}; border-radius: 9px; }}")
        v = QVBoxLayout(box)
        v.setContentsMargins(10, 8, 10, 10)
        v.setSpacing(6)
        on = QCheckBox(f"{i + 1}. {chains.KIND_NAMES.get(x.kind, x.kind)}")
        on.setChecked(x.enabled)
        on.setStyleSheet("font-weight: 600;")
        chip = ChannelChip(lambda ch, x=x: self._group_child_set(x, "ch", ch))
        chip.set_value(x.params.get("ch", ""), chans)
        rm = QToolButton()
        rm.setText("✕")
        rm.setAutoRaise(True)
        rm.setToolTip("이 프리셋에서 빼기")
        rm.setVisible(bool(g.params.get("source")))             # 직접 만든 그룹은 목록 줄의 ✕ 로
        out_b = QToolButton()
        out_b.setText("밖으로")
        out_b.setAutoRaise(True)
        out_b.setToolTip("이 블록을 프리셋 밖(바로 아래)으로 꺼내요 — 목록에서 따로 끌어 옮길 수 있게")
        out_b.setVisible(bool(g.params.get("source")))          # 직접 만든 그룹은 목록에서 끌어서 뺌
        out_b.clicked.connect(lambda _c=False, g=g, x=x: self._group_child_open(g, x))
        v.addLayout(button_row(on, None, chip, out_b, rm))
        on.toggled.connect(lambda c, x=x: self._group_child_enable(x, c))
        rm.clicked.connect(lambda _c=False, g=g, x=x: self._group_child_remove(g, x))
        k = x.kind
        if k in ("peq", "basic", "geq"):
            ed = {"peq": PeqEditor, "basic": BasicEditor, "geq": GeqEditor}[k]()
            ed.unscroll()
            ed.on_change = self._editor_changed
            ed.load(x, chans)
            v.addWidget(ed)
        elif k == "convolution":
            lb = name_label(x.params.get("file") or "파일을 고르세요")
            lb.setToolTip(x.params.get("source") or x.params.get("file") or "")
            pick = folder_button("다른 WAV 파일 고르기")
            pick.clicked.connect(lambda _c=False, x=x: self.pick_convolution(x))
            v.addLayout(button_row(lb, pick, None))
            note = status_label(theme.ORANGE, bold=False)
            self._show_conv_note(note, x)
            v.addWidget(note)
            chip.on_change = lambda ch, x=x, note=note: (self._group_child_set(x, "ch", ch), self._show_conv_note(note, x))
        elif k == "text":
            t = QPlainTextEdit(str(x.params.get("text", "")))
            t.setStyleSheet("font-family: Consolas, monospace;")
            n = max(2, min(12, str(x.params.get("text", "")).count("\n") + 2))
            t.setFixedHeight(22 * n + 12)
            ap = QPushButton("적용")
            role(ap, "small")
            ap.clicked.connect(lambda _c=False, x=x, t=t: self._group_child_set(x, "text", t.toPlainText()))
            v.addWidget(t)
            v.addLayout(button_row(None, ap))
        elif k == "reverb":
            ed = ReverbEditor()
            ed.on_change = self._editor_changed
            prev = g.children[i - 1] if i > 0 else None
            ed.load(x, prev is not None and prev.kind == "crossfeed")
            v.addWidget(ed)
        elif k == "loudness":
            ed = LoudnessEditor()
            ed.on_change = self._editor_changed
            ed.on_calibrate = self.calibrate_loudness
            ed.load(x, self._volume_device())
            v.addWidget(ed)
        elif k == "vst":
            lb = name_label(f"{x.params.get('name', '')}   ({x.params.get('kind', '')})")
            swap = folder_button("다른 플러그인으로 바꾸기")
            swap.setEnabled(self._editor is None)
            swap.clicked.connect(lambda _c=False, x=x, btn=swap: self.show_swap_menu(x, btn))
            ed = QPushButton("편집 창")
            role(ed, "primary")
            ed.setEnabled(self._editor is None and engine_ctl.vst_exe() is not None)
            ed.clicked.connect(lambda _c=False, x=x: self.edit_plugin(x))
            v.addLayout(button_row(lb, swap, None, ed))
            if not x.params.get("chunk"):
                v.addWidget(hint("저장된 설정이 없어서 플러그인 기본값으로 돌아요 — '편집 창'에서 맞추고 닫으면 저장돼요."))
            files = self._vst_bad(x)
            if files:
                msg = status_label(theme.ORANGE, bold=False)
                msg.setText(self._vst_files_text(files))
                msg.setToolTip("\n".join(files))
                v.addWidget(msg)
                if not all(map(vst_files.is_remote, files)):
                    go = QPushButton("읽을 수 있게 하기")
                    go.setToolTip(self.ALLOW_TIP)
                    go.clicked.connect(lambda _c=False, x=x: self.allow_vst_files(x))
                    v.addLayout(button_row(go, None))
            self._scan_vst_files(x)
        else:
            lb = name_label(x.label())
            role(lb, "hint")
            swap = None
            if x.kind == "group" and x.params.get("source"):
                swap = folder_button("다른 프리셋 파일로 바꾸기")
                swap.clicked.connect(lambda _c=False, x=x: self.swap_preset(x))
            go = QPushButton("밖으로 꺼내서 고치기" if g.params.get("source") else "열기")
            role(go, "ghost")
            go.setToolTip("목록에서 이 블록을 골라 자세히 봐요")
            go.clicked.connect(lambda _c=False, g=g, x=x: self._group_child_open(g, x))
            v.addLayout(button_row(lb, *([swap] if swap else []), None, go))
        return box

    def _group_child_set(self, x: chains.Block, key: str, value):
        if self._filling or x.params.get(key) == value:
            return
        x.params[key] = value
        self._relabel()
        self._changed()

    def _group_child_enable(self, x: chains.Block, on: bool):
        if self._filling:
            return
        x.enabled = bool(on)
        self._relabel()
        self._changed(f"{x.label()} {'켬' if on else '끔'}")

    def _group_child_remove(self, g: chains.Block, x: chains.Block):
        if x in g.children:
            g.children.remove(x)
            self._fill_blocks(select=self._row_of(g))
            self._changed(f"{chains.KIND_NAMES.get(x.kind, x.kind)} 을(를) 뺐어요")

    def _group_child_open(self, g: chains.Block, x: chains.Block):
        """그룹 설정 안에서 못 고치는 블록 → 그룹 밖 (바로 아래) 으로 꺼내서 고르기 — 가져온 프리셋은 줄이 없어서."""
        c = self._chain()
        if g.params.get("source") and c is not None:
            lst, outer = chains.find_parent(c, g)
            chains.move_to(c, x, outer, lst.index(g) + 1)
            self._fill_blocks(select=max(0, self._row_of(x)))
            self._changed(f"{chains.KIND_NAMES.get(x.kind, x.kind)} 을(를) 프리셋 밖으로 꺼냈어요")
            if x is chains.dsp_block(c, x.kind):
                self.show_dsp()
            return
        self._folded.discard(g.id)
        self._fill_blocks(select=self._row_of(x))

    def _group_add_menu(self):
        g = self._block()
        if g is None or g.kind != "group":
            return
        m = QMenu(self)
        for k in self.GROUP_ADD:
            m.addAction(chains.KIND_NAMES.get(k, k), lambda k=k: self.group_add(g, k))
        m.exec(self.ed_group_add.mapToGlobal(self.ed_group_add.rect().bottomLeft()))

    def group_add(self, g: chains.Block, kind: str) -> chains.Block:
        x = chains.Block.new(kind)
        if kind == "peq":
            x.params["filters"] = [chains.new_filter()]
        elif kind == "basic" and not x.params.get("items"):
            x.params["items"] = [chains.new_item("preamp")]
        g.children.append(x)
        self._fill_blocks(select=self._row_of(g))
        self._changed(f"{chains.KIND_NAMES.get(kind, kind)} 을(를) 넣었어요")
        if kind == "convolution":
            self.pick_convolution(x)
        return x

    def auto_expand_presets(self) -> int:
        """파일 통째로 거는 예전 프리셋 블록 → 가져온 프리셋(한 블록, 안의 내용은 설정에서 바로). 소리는 같음."""
        if not self.info.installed:
            return 0
        n = 0
        for c in self.setup.chains:
            for i, b in enumerate(list(c.blocks)):
                if b.kind != "preset" or not b.params.get("name"):
                    continue
                try:
                    blocks = self._expand(b.params["name"])
                except (OSError, ValueError):
                    blocks = None
                if not blocks:
                    continue
                g = chains.Block.new("group", name=b.params["name"][:40], source=b.params["name"], ch=b.params.get("ch", ""))
                g.enabled, g.id = b.enabled, b.id        # id 그대로: 모드에 적힌 켜짐이 이어지게
                g.children = blocks
                c.blocks[i] = g
                n += 1
        return n

    def _fill_preset_combo(self, current: str):
        items = engine_ctl.list_imported_all(chains.folder_of(self.info)) if self.info.installed else []
        self.ed_preset.clear()
        for it in items:
            self.ed_preset.addItem(it.name, it.name)
        if current and self.ed_preset.findData(current) < 0:
            self.ed_preset.addItem(f"{current} (없음)", current)
        self.ed_preset.setCurrentIndex(max(0, self.ed_preset.findData(current)))
        self.ed_preset_import.setEnabled(self.info.installed)

    def _set_param(self, key: str, value):
        if self._filling:
            return
        b = self._block()
        if b is None or b.params.get(key) == value:
            return
        b.params[key] = value
        self._relabel()
        self._changed()

    def _editor_changed(self, msg: str = ""):
        """블록 안 편집기(PEQ · 기본 조정 …)가 params 를 고친 뒤."""
        if self._filling:
            return
        self._relabel()
        self._changed(msg)

    def _set_channels(self, ch: str):
        b = self._block()
        if b is None:
            return
        b.params["ch"] = ch
        self._relabel()
        self._changed(f"적용 채널: {ch_label(ch)}")
        if b.kind == "convolution":
            self._show_conv_note(self.ed_conv_note, b)
        elif b.kind == "group":                          # 안의 컨볼루션이 이 채널을 물려받음
            self._fill_group_view(b)

    def _show_conv_note(self, lb: QLabel, b: chains.Block):
        """WAV 와 적용 채널 수가 다르면 어떻게 걸리는지. 적용 채널: 블록 → 그룹 → 바깥 그룹 → 장치의 모든 채널."""
        g, ch = b, ""
        while g is not None and not ch:
            ch = " ".join(str(g.params.get("ch", "")).split())
            ch, g = "" if ch.lower() == "all" else ch, self._parent_group(g)
        chans = [c for c in self._dev_chans() if not ch or c in ch.split()]
        f = b.params.get("file")
        text = chains.convolution_note(chains.folder_of(self.info) / f, chans) if f and self.info.installed else ""
        lb.setText(text)
        lb.setVisible(bool(text))

    def _volume_device(self) -> str:
        """라우드니스 보정이 볼 장치: 이 체인의 장치 ('모든 장치'면 기본 출력)."""
        c = self._chain()
        return c.device if c is not None else ""

    def _dev_chans(self) -> list[str]:
        """고른 체인의 장치 채널 (모든 장치면 연결한 장치 중 가장 많은 것)."""
        c = self._chain()
        dc = getattr(self, "_dev_channels", {})
        if c is not None and c.device:
            n = dc.get(c.device.lower(), 2)
        else:
            n = max(dc.values(), default=2)
        return device_channels(n)

    def _pick_profile(self, name: str):
        self._set_param("profile", name)
        self._show_detail()                              # Auto EQ ↔ 개인화: 보이는 단추가 다름

    def _open_block_profile(self):
        b = self._block()
        name = (b.params.get("profile") if b else "") or ""
        self.open_calibration(str(profile_path(name)) if name and profile_path(name).exists() else None)

    PRESET_FILES = "EqualizerAPO 설정 (*.txt);;CamillaDSP 설정 (*.yml *.yaml);;모든 파일 (*)"

    def _pick_files(self, what: str, title: str, pattern: str, many: bool = False, start: str = "") -> list[str]:
        """파일 고르는 창. start(지금 쓰는 파일)가 있으면 거기서, 없으면 지난번에 이 종류를 고른 폴더에서 시작."""
        last = dict(ui_prefs.get("pick_dirs") or {})
        at = next((p for p in (start, last.get(what, "")) if p and os.path.exists(p)), "")
        ask = QFileDialog.getOpenFileNames if many else QFileDialog.getOpenFileName
        got, _ = ask(self, title, at, pattern)
        files = list(got) if many else [got] if got else []
        if files:
            ui_prefs.put("pick_dirs", {**last, what: str(Path(files[0]).parent)})
        return files

    def import_preset(self):
        if not self.info.installed:
            return
        files = self._pick_files("preset", "프리셋 가져오기", self.PRESET_FILES, many=True)
        if not files:
            return
        missing, warns, last = [], [], None
        for f in filter(self._plugins_ok, files):
            try:
                r = engine_ctl.import_and_mark(Path(f), self.info)
            except (OSError, ValueError) as e:
                QMessageBox.warning(self, "가져오기", f"{Path(f).name}: {e}")
                continue
            last = r.name
            missing += [f"{r.name}: {Path(m).name}" for m in r.missing]
            warns += [f"{r.name}: {w}" for w in r.warnings]
        msg = []
        if missing:
            msg.append("찾지 못한 파일 (그 줄은 빠져요): " + ", ".join(missing[:6]))
        if warns:
            msg.append("옮기지 못한 것: " + " · ".join(warns[:4]) + (f" 외 {len(warns) - 4}개" if len(warns) > 4 else ""))
        self.ed_preset_msg.setText("\n".join(msg))
        if last:
            b = self._block()
            if b is not None and b.kind == "preset":
                b.params["name"] = last
                if self._parent_group(b) is None and self.auto_expand_presets():
                    self._fill_blocks(select=self.block_list.currentRow())
                else:
                    self._fill_preset_combo(last)
                    self._relabel()
                self._changed(f"{len(files)}개 가져왔어요")

    def _plugins_ok(self, f: str) -> bool:
        """프리셋에 플러그인 파일(실행 코드)이 딸려 있으면 물어봄."""
        names = engine_ctl.preset_plugins(Path(f))
        if not names:
            return True
        return QMessageBox.question(self, "프리셋 가져오기", f"이 프리셋은 플러그인도 함께 가져와요:\n{', '.join(names[:6])}\n\n"
                                    "플러그인은 이 PC 에서 실행되는 프로그램이에요. 믿을 수 있는 곳에서 받았나요?") == QMessageBox.StandardButton.Yes

    def _import_files(self, title: str, many: bool = True) -> list:
        if not self.info.installed:
            QMessageBox.information(self, "프리셋 가져오기", "먼저 오른쪽 '장치 연결…'으로 듣는 장치를 연결해 주세요.")
            return []
        files = self._pick_files("preset", title, self.PRESET_FILES, many)
        out = []
        for f in filter(self._plugins_ok, files):
            try:
                out.append(engine_ctl.import_and_mark(Path(f), self.info))
            except (OSError, ValueError) as e:
                QMessageBox.warning(self, "가져오기", f"{Path(f).name}: {e}")
        return out

    def _expand(self, r_name: str) -> list | None:
        """가져온 프리셋 이름 → 블록들 (못 펼치면 None)."""
        folder = chains.folder_of(self.info)
        it = next((i for i in engine_ctl.list_imported_all(folder) if i.name == r_name), None)
        if it is None:
            return None
        prefix = str(it.main.parent.relative_to(folder)) + "\\"
        try:
            return chains.expand_preset(engine_ctl._decode(it.main.read_bytes()), prefix)
        except OSError:                                  # 가져온 폴더의 파일이 없어짐
            return None

    def import_preset_blocks(self):
        """'+ 추가 → 프리셋 가져오기': 파일을 가져와서 그룹 안에 줄마다 블록으로 (못 펼치면 파일 통째로 거는 블록)."""
        c = self._chain()
        results = self._import_files("프리셋 가져오기")
        if c is None or not results:
            return
        last, notes = None, []
        for r in results:
            blocks = self._expand(r.name)
            if blocks:
                g = chains.Block.new("group", name=r.name[:40], source=r.name)
                g.children = blocks
                c.blocks.append(g)
                last = g
            else:
                b = chains.Block.new("preset", name=r.name)
                c.blocks.append(b)
                last = b
                notes.append(f"{r.name}: 장치 · 조건(If)에 따라 채널을 바꾸는 줄이 있어 파일 통째로 걸었어요")
            notes += [f"{r.name}: 찾지 못한 파일 {Path(m).name}" for m in r.missing[:3]]
            notes += [f"{r.name}: {w}" for w in r.warnings[:3]]
        self._fill_blocks(select=self._row_of(last))
        self.ed_preset_msg.setText("\n".join(notes))
        if notes:
            self.apply_lb.setText(" · ".join(notes)[:300])
        self._changed(f"{len(results)}개 가져왔어요")

    def swap_preset(self, target: chains.Block | None = None):
        """이름 옆 폴더 아이콘: 가져온 프리셋을 다른 파일로 (자리 · 켜짐 · 적용 채널 · 직접 붙인 이름은 그대로)."""
        b = target or self._block()
        if b is None or b.kind != "group" or not b.params.get("source"):
            return
        r = next(iter(self._import_files("다른 프리셋으로 바꾸기", many=False)), None)
        if r is None:
            return
        blocks, notes = self._expand(r.name), []
        if blocks:
            if b.params.get("name") == b.params["source"][:40]:
                b.params["name"] = r.name[:40]
            b.params["source"], b.children = r.name, blocks
        else:                                           # 못 펼치는 파일 → 그 자리에서 통째로 거는 블록
            keep = {k: b.params[k] for k in ("ch", "title") if b.params.get(k)}
            b.kind, b.params, b.children = "preset", {**chains.Block.new("preset", name=r.name).params, **keep}, []
            notes.append("장치 · 조건(If)에 따라 채널을 바꾸는 줄이 있어 파일 통째로 걸었어요")
        notes += [f"찾지 못한 파일 {Path(m).name}" for m in r.missing[:3]] + r.warnings[:3]
        self._fill_blocks()
        self.ed_preset_msg.setText("\n".join(notes))
        self._changed(f"'{r.name}' 프리셋으로 바꿨어요 — Ctrl+Z 로 되돌리기")
        if notes:
            self.apply_lb.setText(f"{r.name}: " + " · ".join(notes)[:300])

    def expand_preset_block(self):
        b = self._block()
        c = self._chain()
        if b is None or b.kind != "preset" or c is None:
            return
        blocks = self._expand(b.params.get("name", ""))
        if not blocks:
            self.ed_preset_msg.setText("이 프리셋은 블록으로 못 펼쳐요 (장치 · 조건(If)에 따라 채널을 바꾸는 줄이 있어요).")
            return
        lst, group = chains.find_parent(c, b)
        i = next(k for k, x in enumerate(lst) if x is b)
        if group is None:
            g = chains.Block.new("group", name=b.params.get("name", "프리셋")[:40], source=b.params.get("name", ""),
                                 ch=b.params.get("ch", ""))
            g.enabled, g.id = b.enabled, b.id
            g.children = blocks
            lst[i] = g
            sel = g
        else:                                           # 그룹 안에 그룹은 없음 → 그 자리에 펼침
            for x in blocks:
                if not x.params.get("ch"):
                    x.params["ch"] = b.params.get("ch", "")
            lst[i:i + 1] = blocks
            sel = blocks[0]
        self._fill_blocks(select=self._row_of(sel))
        self._changed("블록으로 펼쳤어요 (소리는 그대로)")

    def _group_source_text(self, g: chains.Block) -> str:
        it = next((i for i in engine_ctl.list_imported_all(chains.folder_of(self.info))
                   if i.name == g.params.get("source")), None) if self.info.installed else None
        return engine_ctl._decode(it.main.read_bytes()) if it is not None else ""

    def view_group_source(self):
        b = self._block()
        if b is None or b.kind != "group" or not b.params.get("source"):
            return
        d = QDialog(self)
        d.setWindowTitle(f"원본 — {b.params.get('source')} (읽기 전용)")
        d.resize(760, 560)
        lay = QVBoxLayout(d)
        t = QPlainTextEdit(self._group_source_text(b) or "원본 파일을 찾지 못했어요.")
        t.setReadOnly(True)
        t.setStyleSheet("font-family: Consolas, monospace;")
        lay.addWidget(t)
        d.exec()

    def reset_group_source(self):
        b = self._block()
        if b is None or b.kind != "group" or not b.params.get("source"):
            return
        blocks = self._expand(b.params["source"])
        if not blocks:
            QMessageBox.information(self, "원본대로", "원본 파일을 찾지 못했어요.")
            return
        if QMessageBox.question(self, "원본대로 되돌리기", f"'{b.params.get('name')}' 그룹 안의 블록을 가져온 원본대로 다시 만들까요?\n"
                                                         "그룹 안에서 고친 것은 없어져요.") != QMessageBox.StandardButton.Yes:
            return
        b.children = blocks
        self._fill_blocks(select=self._row_of(b))
        self._changed("원본대로 되돌렸어요")

    def pick_convolution(self, target: chains.Block | None = None):
        if not self.info.installed:
            QMessageBox.information(self, "컨볼루션", "먼저 오른쪽 '장치 연결…'으로 듣는 장치를 연결해 주세요.")
            return
        b = target if target is not None else self._block()
        f = next(iter(self._pick_files("convolution", "IR WAV 고르기", "WAV (*.wav);;모든 파일 (*)",
                                       start=b.params.get("source", "") if b is not None and b.kind == "convolution" else "")), "")
        if not f:
            return
        try:
            rel = chains.import_convolution(Path(f), self.info)
        except OSError as e:
            QMessageBox.warning(self, "컨볼루션", str(e))
            return
        if b is not None and b.kind == "convolution":
            b.params["file"], b.params["source"] = rel, f
            self._show_detail()
            self._relabel()
            self._changed()

    def open_room(self):
        b = self._block()
        if b is None or b.kind != "room":
            return
        if not self.info.installed:
            QMessageBox.information(self, "방 보정", "먼저 오른쪽 '장치 연결…'으로 듣는 장치를 연결해 주세요.")
            return
        from .room_dialog import RoomDialog
        d = RoomDialog(b.params, chains.folder_of(self.info), self)
        if d.exec():
            b.params.update(d.params)
            self._show_detail()
            self._relabel()
            self.apply_lb.setText("방 보정 필터를 만드는 중… (몇 초)")
            self._changed()
        else:
            self._show_detail()

    # ================= VST =================
    def add_plugin_file(self, target: chains.Block | None = None):
        f = next(iter(self._pick_files("vst", "VST 플러그인 고르기", "VST 플러그인 (*.vst3 *.dll);;모든 파일 (*)")), "")
        if f:
            self.add_plugin(Path(f), target)

    def _run_bg(self, fn, done):
        """fn 을 따로 스레드에서 돌리고, 끝나면 done(결과, 예외) 를 화면 스레드에서 부름."""
        box = {}

        def work():
            try:
                box["r"] = fn()
            except Exception as e:  # noqa: BLE001
                box["e"] = e
        th = threading.Thread(target=work, daemon=True)
        th.start()
        timer = QTimer(self)
        timer.setInterval(100)

        def poll():
            if not th.is_alive():
                timer.stop()
                timer.deleteLater()
                done(box.get("r"), box.get("e"))
        poll.keep = (fn, work)               # 화면 쪽이 계속 붙들고 있게 (스레드가 마지막으로 놓으면 거기서 Qt 객체가 치워짐)
        timer.timeout.connect(poll)
        timer.start()

    def add_plugin(self, src: Path, target: chains.Block | None = None):
        if not self.info.installed:
            QMessageBox.information(self, "VST", "먼저 오른쪽 '장치 연결…'으로 듣는 장치를 연결해 주세요.")
            return
        if self._adding:
            return
        src = Path(src)
        self._adding = True
        self.apply_lb.setText(f"{engine_ctl.plugin_display_name(src)} 확인하는 중… (플러그인에 따라 몇 초 걸려요)")
        self._run_bg(lambda: engine_ctl.vst_info(str(src)), lambda info, _e: self._finish_add(src, info, target))

    def _finish_add(self, src: Path, info: dict | None, target: chains.Block | None = None):
        self._adding = False
        info = info or engine_ctl.parse_vst_output("error\tno answer")
        if info["errors"] and not info["name"]:
            self.err_lb.setText("이 플러그인을 열 수 없어요: " + info["errors"][0])
            self.apply_lb.setText("")
            return
        try:
            path = engine_ctl.place_plugin(src, self.info)
        except OSError as e:
            self.err_lb.setText(f"플러그인을 설정 폴더로 복사하지 못했어요: {e}")
            return
        c = self._chain()
        dev_ch = getattr(self, "_dev_channels", {}).get((c.device or "").lower(), 0) if c is not None and c.device else 0
        layout = upmix_layout(info["channels"], dev_ch)
        params = dict(name=info["name"] or engine_ctl.plugin_display_name(src), path=path, kind=info["kind"],
                      layout=layout, source=str(src) if path != str(src) else "")
        if target is not None and target.kind == "vst":      # 블록은 그대로, 플러그인만 바꿈 (이전 설정은 버림 — 같은 플러그인의 새 버전이면 그대로)
            old = Path(target.params.get("path") or "")
            newer = old.name.lower() == Path(path).name.lower() and str(old).lower() != path.lower()
            target.params.update(params)
            if not newer:
                target.params["chunk"] = ""
            self.apply_lb.setText("")
            self._relabel()
            self._show_detail()
            self._changed(f"{params['name']}(으)로 바꿨어요")
        else:
            self.add_block("vst", **params)
        if info["latency"]:
            self.ed_vst_msg.setText(f"지연 {info['latency']} 샘플 (다른 채널은 늦추지 않아요)")

    def edit_plugin(self, target: chains.Block | None = None):
        b = target if target is not None else self._block()
        if b is None or b.kind != "vst" or self._editor is not None:
            return
        e = engine_ctl.PluginEntry(b.params.get("name", ""), b.params.get("path", ""), b.params.get("kind", ""), True,
                                   b.params.get("chunk", ""), int(b.params.get("layout", 0)))
        tmp = Path(tempfile.mkdtemp(prefix="ddk_vst_"))
        c = self._chain()
        guid = (c.device or "") if c is not None else ""
        chs = getattr(self, "_dev_channels", {}).get(guid.lower(), 2) if guid else 2
        cmd = engine_ctl.editor_command(e, tmp / "chunk.txt", feed=guid or "default", device_channels=chs)
        if not cmd:
            self.ed_vst_msg.setText("편집 도구(DdkVst.exe)를 찾지 못했어요.")
            return
        out = tmp / "out.txt"
        try:
            with open(out, "wb") as fo:
                proc = subprocess.Popen(cmd, stdout=fo, stderr=subprocess.DEVNULL,   # 콘솔 창 없이 (편집 창만 뜸)
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as ex:
            self.ed_vst_msg.setText(f"편집 창을 열지 못했어요: {ex}")
            return
        self._editor = (proc, b, out)
        self.ed_vst_msg.setText(f"{e.name} 편집 창이 열려 있어요 — " + ("바꾸면 잠시 뒤 바로 적용돼요" if self.chk_vst_live.isChecked()
                                                                   else "닫으면 저장하고 적용해요") + " (미터는 지금 나오는 소리로 움직여요).")
        self.ed_vst_edit.setEnabled(False)
        self.ed_vst_swap.setEnabled(False)
        self._editor_timer.start()

    def _poll_editor(self):
        if self._editor is None:
            self._editor_timer.stop()
            return
        proc, b, out = self._editor
        if proc.poll() is None:
            self._apply_live(b, out)
            return
        self._editor_timer.stop()
        try:
            text = out.read_bytes().decode("utf-8", "replace")
        except OSError:
            text = ""
        self._editor = None
        self.editor_finished(b, text)

    def _apply_live(self, b: chains.Block, out: Path):
        """편집 창이 열려 있는 동안: 마지막 'live' 상태가 저장된 것과 다르면 바로 저장 → 엔진이 다시 읽음."""
        try:
            text = out.read_bytes().decode("utf-8", "replace")
        except OSError:
            return
        if not self.chk_vst_live.isChecked():         # 바로 적용 끔 → 닫을 때 한 번만
            return
        live = engine_ctl.parse_vst_output(text.rsplit("\n", 1)[0] if not text.endswith("\n") else text)["live"]
        if live and live != b.params.get("chunk", ""):
            b.params["chunk"] = live
            self.apply_lb.setText(f"{b.params.get('name', '')}: 바꾼 설정을 적용하는 중…")
            self._changed()

    def editor_finished(self, b: chains.Block, text: str):
        r = engine_ctl.parse_vst_output(text)
        self.ed_vst_edit.setEnabled(True)
        self.ed_vst_swap.setEnabled(True)
        if r["state"] is None:
            self.ed_vst_msg.setText("편집 창이 상태를 돌려주지 않았어요" + (": " + r["errors"][0] if r["errors"] else "."))
            return
        changed = r["state"] != b.params.get("chunk", "")
        b.params["chunk"] = r["state"]
        self.ed_vst_msg.setText("")
        if changed:
            self._changed(f"{b.params.get('name', '')} 설정을 저장하고 적용했어요")
        self._scan_vst_files(b, ask=True)

    # ---------- 플러그인이 쓰는 파일을 재생할 때 읽을 수 있는지 ----------
    ALLOW_TIP = "이 파일 · 폴더만 Windows 오디오 서비스가 읽을 수 있게 해요 (읽기만). 파일은 옮기거나 바꾸지 않아요."

    def _vst_bad(self, b) -> list[str]:
        """마지막으로 살펴본, 재생할 때 못 읽는 파일 · 폴더."""
        return self._vst_files.get(self._vst_key(b), (0, []))[1]

    @staticmethod
    def _vst_key(b) -> tuple[str, str]:
        return b.params.get("path", ""), b.params.get("chunk", "")

    @staticmethod
    def _vst_file(path: str) -> str:
        """플러그인 파일 (묶음이면 묶음 폴더). 프리셋 안의 상대 경로는 앱이 복사해 둔 것이라 안 봄."""
        return str(engine_ctl._vst_bundle(Path(path))) if path and Path(path).is_absolute() else ""

    def _open_plugins(self):
        """걸려 있는 플러그인을 엔진이 읽을 수 있게 (새로 보이는 것만, 뒤에서). 고친 게 있으면 다시 적용해서 엔진이 새로 열게."""
        new = {b.params.get("path", "") for _c, b in self.setup.blocks("vst")} - self._vst_opened - {""}
        if not new:
            return
        self._vst_opened |= new

        def work():
            bad = [p for p in map(self._vst_file, new) if p and not vst_files.readable(p)]
            return len(bad) - len(vst_files.allow(bad)) if bad else 0
        self._run_bg(work, lambda fixed, _err: self.apply(quiet=True) if fixed else None)

    # ---------- VST 를 거치며 소리가 사라지는지 ----------
    def live_vsts(self, guid: str) -> list[str]:
        """이 장치에 지금 걸린 VST 이름들."""
        s = self.setup
        if not s.enabled or s.vst_bypass or s.raw_ab:
            return []
        return [b.params.get("name", "") for c, b in s.blocks("vst", enabled_only=True)
                if b.params.get("path") and (not c.device or c.device.lower() == (guid or "").lower())]

    def _watch_gone(self, guid: str, lv):
        if lv is None:
            self._gone_watch.reset()
        names = self.live_vsts(guid) if lv is not None else []
        # 스템 분리 · 노래방은 소리를 몇 초 늦춰서 재생을 시작할 때 원래 조용함
        late = bool(self.setup.mr) or bool(self.setup.stems_for(self.setup.chain_for(guid)))
        secs = self._gone_watch.feed(time.monotonic(), lv.inp, lv.out) if lv is not None else 0.0
        on = bool(names) and names != self._gone_off and secs >= (12 if late else 3)
        if on:
            self.gone_lb.setText(f"소리가 VST 를 거치면서 사라지고 있어요: {', '.join(names[:3])}. 인증이나 쓰는 파일을 확인해 보세요.")
        on = on and not self._viewing
        if on == self.gone.isHidden():
            self.gone.setVisible(on)

    def _gone_dismiss(self):
        self._gone_off = self.live_vsts(self._gone_guid)
        self.gone.hide()

    @staticmethod
    def _vst_files_text(files: list[str]) -> str:
        names = ", ".join(Path(p).name for p in files[:3]) + (f" 밖에 {len(files) - 3}개" if len(files) > 3 else "")
        text = f"이 플러그인이 쓰는 파일이나 폴더를 재생할 때 읽을 수 없어요: {names}\n소리가 안 나거나 효과가 빠질 수 있어요."
        if all(map(vst_files.is_remote, files)):
            text += " 네트워크 드라이브에 있어서 그래요 — 이 PC 로 복사한 뒤 편집 창에서 다시 골라 주세요."
        return text

    def _show_vst_files(self, b):
        files = self._vst_bad(b)
        self.ed_vst_files.setText(self._vst_files_text(files) if files else "")
        self.ed_vst_files.setToolTip("\n".join(files))
        self.ed_vst_allow.setVisible(bool(files) and not all(map(vst_files.is_remote, files)))

    def _scan_vst_files(self, b, ask: bool = False):
        """따로 스레드에서 살펴보고, 달라졌으면 화면을 다시. ask: 편집 창을 막 닫음 → 못 읽는 게 있으면 물어봄."""
        chunk = self._vst_key(b)
        at, old = self._vst_files.get(chunk, (None, []))
        if not any(chunk) or (not ask and (chunk in self._vst_scan or (at is not None and time.monotonic() - at < 3))):
            return
        self._vst_scan.add(chunk)

        def done(files, _err):
            self._vst_scan.discard(chunk)
            files = files or []
            while len(self._vst_files) > 50:                # 편집할 때마다 늘지 않게
                self._vst_files.pop(next(iter(self._vst_files)))
            self._vst_files[chunk] = (time.monotonic(), files)
            if self._vst_key(b) != chunk or not any(x is b for _c, x in self.setup.blocks()):
                return                                      # 그 사이에 바꾸거나 지움
            if files != old:
                self._show_detail()
            if ask and files:
                self._ask_vst_files(b, files)
        self._run_bg(lambda: vst_files.unreadable(chunk[1], self._vst_file(chunk[0])), done)

    def _ask_vst_files(self, b, files: list[str]):
        skip = ui_prefs.get("vst_files_skip", []) or []
        if all(p in skip for p in files):                   # 전에 '아니요' 라고 함 (블록에 글은 남아 있음)
            return
        title, text = "플러그인 파일을 읽을 수 없어요", self._vst_files_text(files) + "\n\n" + "\n".join(files[:5])
        if all(map(vst_files.is_remote, files)):
            QMessageBox.warning(self, title, text)
        elif QMessageBox.question(self, title, text + "\n\n지금 읽을 수 있게 할까요?\n" + self.ALLOW_TIP) \
                == QMessageBox.StandardButton.Yes:
            self.allow_vst_files(b)
            return
        ui_prefs.put("vst_files_skip", (skip + [p for p in files if p not in skip])[-50:])

    def allow_vst_files(self, b):
        files = self._vst_bad(b) if b is not None else []
        if not files:
            return
        chunk = self._vst_key(b)
        self.ed_vst_allow.setEnabled(False)

        def done(left, err):
            self.ed_vst_allow.setEnabled(True)
            left = files if err is not None else left
            self._vst_files[chunk] = (time.monotonic(), left)
            self._show_detail()
            if left:
                QMessageBox.warning(self, "플러그인 파일", "이 파일이나 폴더는 읽을 수 있게 하지 못했어요:\n" + "\n".join(left[:5]) +
                                    "\n\nC:\\ 아래에 새 폴더를 만들어 복사한 뒤, 편집 창에서 다시 골라 주세요.")
            if len(left) < len(files):
                self.apply(quiet=True)                      # 설정을 다시 써야 엔진이 플러그인을 새로 열고 파일을 읽음
                toast(self, "이제 읽을 수 있어요")
        self._run_bg(lambda: vst_files.allow(files), done)

    # ================= 적용 =================
    def _changed(self, msg: str = ""):
        if msg:
            toast(self, msg)
        self._keep_modes()
        self._sync_spatial()
        self._save_timer.start()
        self._graph_timer.start()

    def _sync_spatial(self):
        """크로스피드 · 리버브 블록(모든 장치 체인) → 개인화 창 상태 (미리 듣기 · 내보내기 · 폰이 같은 걸 쓰게)."""
        if self.cal is not None:
            self._spatial_into(self.cal.state)

    def _spatial_into(self, st):
        main = self.setup.main_chain()
        live = chains.leaves(main.blocks, enabled_only=True) if self.setup.enabled and main.enabled else []
        cf = any(b.kind == "crossfeed" for b in live)
        rv = next((b for b in live if b.kind == "reverb"), None)
        new = (cf, rv is not None, int(rv.params.get("amount", 50)) if rv is not None else st.spatial_room_amount)
        if (st.spatial_on, st.spatial_room, st.spatial_room_amount) != new:
            st.spatial_on, st.spatial_room, st.spatial_room_amount = new
            st.notify("spatial")

    def _on_enabled(self, on: bool):
        self.setup.enabled = bool(on)
        self._show_power()
        self._sync_spatial()
        self.apply(quiet=True)
        self._graph_timer.start()
        toast(self, "전역 EQ 켬" if on else "전역 EQ 끔 (원음)")

    # ---------- 원음과 비교 (EQ 와 같은 크기로) ----------
    def _setup_key(self) -> str:
        """지금 설정 (비교 중이라는 것 · 앱이 스스로 다시 계산하는 자동 프리앰프는 빼고)."""
        d = json.loads(self.setup.to_json())
        for k in ("raw_ab",) + (("preamp_db", "preamp_dev") if self.setup.preamp_auto else ()):
            d.pop(k, None)
        return json.dumps(d)

    def _compare(self, on: bool):
        self._keep_modes()
        self.setup.raw_ab = bool(on)
        self._raw_key = self._setup_key() if on else ""
        self._show_power()
        toast(self, "원음 — 크기는 EQ 와 맞췄어요" if on else "EQ 를 다시 걸었어요")
        self.apply(quiet=True)

    def end_compare(self):
        if self.setup.raw_ab:
            self.btn_ab.setChecked(False)

    def _on_bypass(self, on: bool):
        self.setup.vst_bypass = bool(on)
        self._fill_blocks()
        self.apply(quiet=True)
        toast(self, "VST/DSP 바이패스 켬" if on else "VST/DSP 바이패스 끔")

    def apply(self, quiet: bool = False) -> bool:
        """체인 전체를 엔진 설정으로 (방 보정 필터 만들기는 따로 스레드에서)."""
        self._save_timer.stop()
        if not self.info.installed:
            if not quiet:
                QMessageBox.information(self, "적용", "먼저 오른쪽 '장치 연결…'으로 듣는 장치를 연결해 주세요.")
            return False
        self._keep_modes()
        if self.setup.raw_ab and self._setup_key() != self._raw_key:      # 비교하다가 무언가 바꿈 → 바꾼 소리가 들리게 비교 끝
            self.setup.raw_ab = False
            self._show_power()
        if self._busy:
            self._again = True
            return True
        self._busy = True
        self._remember()
        setup = chains.Setup.from_json(self.setup.to_json())       # 스레드에 넘길 복사본
        setup.key, setup.ahead = self.setup.key, self.setup.ahead      # 저장 안 하는 값
        info = self.info
        live = self._live_text() if setup.preamp_auto else ""
        folder = chains.folder_of(info)
        attached = [d.id.lower() for d in self.devices if d.attached]
        m, c = self._eng_eq, self._chain()                         # 그래프를 엔진으로 재 뒀으면 (VST 까지) 그걸로 음량을 맞춤
        measured = {c.device: m[2]} if setup.raw_ab and m is not None and c is not None and m[0] == self._graph_gen and m[1] is c else None

        def job():
            if setup.preamp_auto:                                  # 결과가 0 dB 를 넘는 만큼 내림
                known = {s.guid.lower(): s.channels for s in engine_ctl.read_status(info)}
                chains.set_auto_preamp(setup, folder, lambda: live, named_profile_text, {d: known.get(d, 0) for d in attached})
            return chains.save(setup, info, profile_text=named_profile_text, measured=measured) + ((setup.preamp_db, setup.preamp_dev),)

        def done(res, err):
            self._busy = False
            if err is not None:
                self.err_lb.setText(f"설정 파일을 못 썼어요: {err}")
            else:
                text, notes, pre = res
                self.last_text = text
                if self.setup.preamp_auto and (self.setup.preamp_db, self.setup.preamp_dev) != pre:
                    self.setup.preamp_db, self.setup.preamp_dev = pre
                    self._show_preamp()
                    if self._history and not (self.points.dragging or self.stems.points.dragging):
                        self._history[-1] = (self.snap_text(), self._history[-1][1])
                    self._graph_timer.start()
                self.err_lb.setText("")
                self.apply_lb.setText(f"보냈어요 ({time.strftime('%H:%M:%S')})" + (" · " + " · ".join(notes) if notes else ""))
                self._applied_at = time.time() - 0.5
                self._watch_left = 20
                self._watch.start()
                if setup.raw_ab and notes:
                    toast(self, notes[0], 4500)            # 크기를 다 못 맞춤
                elif not quiet:
                    toast(self, "적용했어요")
            if self._again:
                self._again = False
                self.apply(quiet=True)
            else:
                self._kick_engine_graph()                  # 저장이 끝났으니 엔진으로 그래프 재기
                self._open_plugins()
            self.tray.refresh_tip()
        self._run_bg(job, done)
        return True

    # ---------- 되돌리기 ----------
    def snap_text(self) -> str:
        """되돌리기에 남길 설정 (비교 · 노래방 중이라는 것은 빼고)."""
        s = self.setup
        ab = s.ai_ab, s.raw_ab, s.mr
        s.ai_ab, s.raw_ab, s.mr = "", False, 0.0
        text = s.to_json()
        s.ai_ab, s.raw_ab, s.mr = ab
        return text

    def _remember(self):
        if self.points.dragging or self.stems.points.dragging or self._measuring:        # 점을 끄는 중: 놓았을 때 한 번만 남김 · 소음계로 재는 중
            return
        snap = (self.snap_text(), self._prof_snaps())
        if not self._history or self._history[-1] != snap:
            self._history.append(snap)
            del self._history[:-60]
        self.btn_undo.setEnabled(len(self._history) > 1)

    def _prof_snap(self, name: str) -> str | None:
        """개인화 프로필에서 메인 창이 고칠 수 있는 부분 (필터)."""
        try:
            p, _st = named_state(name)
        except Exception:  # noqa: BLE001 — 파일이 없거나 깨짐
            return None
        return json.dumps({"device_fit": [f.to_dict() for f in p.device_fit], "hand": p.hand})

    def _prof_snaps(self) -> dict:
        return {n: self._prof_snap(n) for n in sorted({b.params["profile"] for _c, b in self.setup.blocks("profile")
                                                       if b.params.get("profile")})}

    def _restore_profiles(self, snaps: dict):
        """되돌리기: 그때와 필터가 다른 프로필 파일을 그때 필터로."""
        for name, snap in snaps.items():
            if snap is None or self._prof_snap(name) in (None, snap):
                continue
            d = json.loads(snap)
            from ..state import AppState
            with _PROF_LOCK:
                p = named_state(name)[0]
                p.device_fit, p.hand = [Biquad.from_dict(x) for x in d["device_fit"]], d["hand"]
                st = AppState()
                st.apply_profile(p)
                write_named_edits(name, st, p)
            self._sync_cal_profile(name, st)

    def _sync_cal_profile(self, name: str, st):
        """개인화 창에 같은 프로필이 열려 있으면 거기에도 (안 그러면 거기서 저장할 때 고친 게 지워짐)."""
        cal = self.cal
        if cal is None or not cal.current_path() or Path(cal.current_path()) != profile_path(name):
            return
        s, dirty = cal.state, cal._dirty
        s.device_fit = [Biquad.from_dict(f.to_dict()) for f in st.device_fit]
        s.hand_edited, s.edits_kept, s.rest_base = st.hand_edited, False, list(st.rest_base)
        s.rest_manual = None if st.rest_manual is None else [Biquad.from_dict(f.to_dict()) for f in st.rest_manual]
        if s.fit is not None:
            s.fit.filters = s.device_fit
            s.fit.recompute_error()
        s.notify("fit")
        cal._dirty = dirty                               # 파일에도 같은 게 들어갔으니 '저장 안 함' 표시는 그대로
        cal._update_title()

    def undo(self):
        if len(self._history) < 2:
            toast(self, "되돌릴 게 없어요")
            return
        self._history.pop()
        keep_c, keep_b = self._chain_pos(), self.block_list.currentRow()
        mr, key, ahead = self.setup.mr, self.setup.key, self.setup.ahead
        self.setup = chains.Setup.from_json(self._history[-1][0])
        self.setup.mr, self.setup.key, self.setup.ahead = mr, key, ahead      # 노래방은 되돌리기와 상관없음
        self._restore_profiles(self._history[-1][1])
        self._show_engine()
        self._fill_chains(select=keep_c)
        if 0 <= keep_b < self.block_list.count():
            self.block_list.setCurrentRow(keep_b)
        if self.ae is not None:
            self._bind_ae(self._find_block(self._ae_id))
        self._sync_spatial()
        self.apply(quiet=True)
        toast(self, "되돌렸어요")

    def restore_setup(self, path) -> bool:
        """백업해 둔 설정으로 바꿈 (지금 설정도 백업으로 남김)."""
        if self._busy or not self.info.installed:
            toast(self, "지금은 못 바꿔요 — 잠시 뒤 다시 해 보세요")
            return False
        from ..core import setup_backup
        folder = chains.folder_of(self.info)
        try:
            s = chains.parse(Path(path).read_text("utf-8"), folder)
            s.ai_ab, s.raw_ab, s.mr = "", False, 0.0
            self._save_timer.stop()
            cur = folder / chains.CHAINS_JSON
            if self.setup.to_json() != s.to_json():       # 아직 저장 안 한 것까지 남기고
                engine_ctl.atomic_write(cur, self.setup.to_json())
                setup_backup.before_save(cur, s.to_json(), force=True)
            chains.save(s, self.info, profile_text=named_profile_text)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            QMessageBox.warning(self, "되돌리기", f"이 설정을 못 읽었어요: {e}")
            return False
        self.refresh()
        if self.ae is not None:
            self._bind_ae(self._find_block(self._ae_id))
        self.apply(quiet=True)
        self._graph_timer.start()
        return True

    # ---------- 크게 보기 ----------
    def toggle_big(self):
        if self._big is not None:
            self._big.close()
            return
        d = QDialog(self)
        d.setWindowTitle(f"{paths.APP_TITLE} — 블록 설정")
        d.resize(1000, 700)
        lay = QVBoxLayout(d)
        lay.setContentsMargins(theme.SP3, theme.SP3, theme.SP3, theme.SP3)
        lay.addWidget(self.detail)
        d.finished.connect(self._unbig)
        self._big = d
        self.btn_big.setText("⤡ 원래 자리로")
        d.show()

    def _unbig(self, *_a):
        self._detail_host.layout().addWidget(self.detail)
        self._big = None
        self.btn_big.setText("⤢ 크게 보기")

    # ---------- Auto EQ (블록마다 자기 측정 · 타겟 · 필터) ----------
    def autoeq(self):
        """Auto EQ 창 (처음 쓸 때 만듦). 자기 상태라서 개인화 창에서 연 프로필 · 측정과 섞이지 않음."""
        if self.ae is None:
            from PySide6.QtWidgets import QApplication
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                from ..state import AppState
                from .autoeq_window import AutoEqWindow
                from .tab_device import DeviceTab
                self.ae = AutoEqWindow(DeviceTab(AppState(), personal=False))
                self.ae.state.subscribe(self._on_ae_state)
            finally:
                QApplication.restoreOverrideCursor()
        return self.ae

    def _find_block(self, block_id: str | None) -> chains.Block | None:
        return next((b for _c, b in self.setup.blocks("profile") if b.id == block_id), None) if block_id else None

    def _pick_ae(self) -> chains.Block | None:
        """고칠 Auto EQ 블록: 고른 것 → 이 장치에 켜진 것 → 꺼진 것 → '모든 장치' 체인의 것. 없으면 None."""
        def own(b):
            return b.kind == "profile" and not b.params.get("profile")
        cur, c = self._block(), self._chain()
        if cur is not None and own(cur):
            return cur
        for x in (c, self.setup.main_chain()):
            if x is None:
                continue
            for on in (True, False):
                b = next((b for b in chains.leaves(x.blocks, on) if own(b)), None)
                if b is not None:
                    return b
        return None

    def _bind_ae(self, b: chains.Block | None):
        """Auto EQ 창을 이 블록의 내용으로 (None = 빈 상태 — 측정을 불러오면 새 블록이 생김)."""
        win = self.autoeq()
        data = b.params.get("ae") if b is not None else None
        if (b.id if b is not None else None) == self._ae_id and data is self._ae_data and data is not None:
            return                                       # 이미 그 블록 · 그 내용
        win.device_tab._refit_timer.stop()               # 앞 블록의 예약된 재계산이 이 블록에 걸리지 않게
        self._ae_loading = True
        try:
            if data and data.get("state"):
                from ..core.profile import Profile
                win.state.apply_profile(Profile.from_dict(data["state"]))
            else:
                win.state.reset()
        finally:
            self._ae_loading = False
        self._ae_id, self._ae_data = (b.id if b is not None else None), data

    def _on_ae_state(self, what):
        """Auto EQ 창에서 바뀐 것 → 블록에 (엔진 · 그래프 · 되돌리기가 다 이걸 씀)."""
        if self._ae_loading or what == "profiles":
            return
        data = autoeq_data(self.ae.state)
        b = self._find_block(self._ae_id)
        new = b is None
        if new:
            if not data:
                return
            b = chains.Block.new("profile", ae={})
            c = self._chain() or self.setup.main_chain()
            c.blocks.insert(0, b)                        # 이 장치 체인 맨 앞 (그룹 밖)
        elif not data and "ae" not in b.params:          # 예전 블록: 측정을 불러올 때까지 원래 소리 그대로
            return
        b.params["ae"] = data
        self._ae_id, self._ae_data = b.id, data
        if new:
            self._fill_blocks(select=self._row_of(b))
        else:
            self._relabel()
            if self._block() is b:
                self._fill_autoeq_summary()
        self._changed()

    def open_autoeq(self):
        self._bind_ae(self._pick_ae())
        w = self.ae
        w.showNormal()
        w.raise_()
        w.activateWindow()

    def _phone_state(self):
        """폰으로 보낼 상태: 고른 Auto EQ · 개인화 블록 → 지금 장치에 켜진 것 → 개인화 창에서 만들던 것."""
        from ..core.profile import Profile
        from ..state import AppState
        cur, c = self._block(), self._chain()
        b = cur if cur is not None and cur.kind == "profile" and (cur.params.get("profile") or cur.params.get("ae")) \
            else next((x for x in (self._live_profiles(c) if c is not None else [])
                       if x.params.get("profile") or x.params.get("ae")), None)
        if b is None:
            return self.cal.state if self.cal is not None else None
        st = AppState()
        if b.params.get("profile"):
            st.apply_profile(load_profile(profile_path(b.params["profile"])))
        else:
            st.apply_profile(Profile.from_dict(b.params["ae"]["state"]))
            st.profile_name = b.params["ae"].get("name") or "Auto EQ"
        return st

    def open_phone(self):
        try:
            st = self._phone_state()
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "폰으로 보정값 보내기", f"프로필을 못 읽었어요: {e}")
            return
        if st is None or (not st.all_filters() and not st.balance):
            QMessageBox.information(self, "폰으로 보정값 보내기", "보낼 보정값이 없어요. 먼저 Auto EQ 로 기기 측정을 고르거나 "
                                                      "개인화 프로필을 가져오세요.")
            return
        self._spatial_into(st)
        from .phone_dialog import PhoneDialog
        PhoneDialog(self, st).exec()

    def _show_ae_block(self, b: chains.Block, msg: str):
        """측정을 불러온 뒤: 블록(과 감싼 그룹)을 켜고 골라서 보여 줌."""
        b.enabled = True
        for c in self.setup.chains:
            for g, _d, _e in chains.walk(c.blocks):
                if g.kind == "group" and chains.contains(g, b):
                    g.enabled = True
        i = next((i for i, c in enumerate(self.setup.chains) if any(x is b for x in chains.leaves(c.blocks))), 0)
        if i == self._chain_pos():
            self._fill_blocks()
        else:
            self._fill_chains(select=i)
        self.block_list.setCurrentRow(max(0, self._row_of(b)))
        self._changed(msg + self._double_note(b))

    def load_measurement(self):
        """측정 고르기 창(Squiglink 검색 · PC 파일) → 타겟 → Auto EQ 블록에. 블록이 없으면 새로 만듦.
        블록 설정의 '측정 고르기' 와 오른쪽 빠른 칸의 '기기 찾기' 가 같이 씀."""
        self._bind_ae(self._pick_ae())
        before = self.ae.state.measurement
        self.ae.device_tab._load()
        b = self._find_block(self._ae_id)
        if b is None or self.ae.state.measurement is None or self.ae.state.measurement is before:
            return                                       # 취소
        self._show_ae_block(b, f"{b.label()} — 측정을 불러왔어요")

    def clear_measurement(self, b: chains.Block | None = None):
        """Auto EQ 블록(없으면 고른 것)의 측정 · 필터 지우기 (그래프에서도 빠짐). 되돌리기로 돌아옴."""
        b = b or self._block()
        if b is None or b.kind != "profile" or b.params.get("profile") or b.params.get("ae") == {}:
            return
        b.params["ae"] = {}
        if self.ae is not None and self._ae_id == b.id:
            self._ae_loading = True
            try:
                self.ae.device_tab.drop_measurement()    # 타겟 · 범위 설정은 남겨서 다음 측정에 그대로
            finally:
                self._ae_loading = False
            self._ae_data = b.params["ae"]
        self._relabel()
        self._fill_autoeq_summary()
        self._changed("측정을 지웠어요 (Ctrl+Z 로 되돌리기)")

    def _profile_text_of(self, b: chains.Block) -> str:
        name = b.params.get("profile") or chains.LIVE
        if name == chains.LIVE:
            text = chains.autoeq_text(b)
            return self._live_text() if text is None else text
        try:
            return named_profile_text(name)
        except Exception:  # noqa: BLE001
            return ""

    def extract_peq(self):
        """Auto EQ · 개인화 블록 → 같은 소리의 PEQ · 기본 조정 그룹. 원래 블록 자리에 바꿔 넣음 (둘이 같이 남지 않게)."""
        b, c = self._block(), self._chain()
        if b is None or b.kind != "profile" or c is None:
            return
        blocks = chains.expand_preset(self._profile_text_of(b), "")
        if not blocks:
            toast(self, "꺼낼 필터가 없어요 — 먼저 측정값을 불러와 Auto EQ 를 하세요")
            return
        lst, _group = chains.find_parent(c, b)
        name = (b.params.get("profile") or (b.params.get("ae") or {}).get("name") or "Auto EQ")[:30]
        g = chains.Block.new("group", name=b.params.get("title") or f"{name} PEQ", ch=b.params.get("ch", ""))
        g.enabled, g.children = b.enabled, blocks
        lst[next(k for k, x in enumerate(lst) if x is b)] = g
        self._drop_ae_window()
        self._fill_blocks(select=self._row_of(g))
        self._changed("PEQ 그룹으로 바꿨어요 (같은 소리) — Ctrl+Z 로 되돌리기")

    def _fill_autoeq_summary(self):
        b = self._block()
        if b is None or b.kind != "profile":
            return
        name = b.params.get("profile") or chains.LIVE
        own = name == chains.LIVE
        ae = b.params.get("ae")
        self.ed_ae_row.setVisible(own)
        self.ed_profile_row.setVisible(not own)
        self.ed_ae_clear.setVisible(ae != {})
        role(self.ed_ae_meas, "primary" if not ae else "soft")
        self.ed_ae_meas.style().unpolish(self.ed_ae_meas)
        self.ed_ae_meas.style().polish(self.ed_ae_meas)
        self.ed_ae_meas.setText("측정 바꾸기…" if ae else "측정 고르기…")
        if not own:
            self.ed_ae_sum.setText(f"개인화 창에서 저장한 프로필 '{name}'" + self._balance_note(b))
            self.ed_ae_hint.setText("여기서 고치면 프로필에도 바로 저장돼요 (이 프로필을 쓰는 다른 장치 · 내보내기 · 폰도 같이). "
                                    "기기 보정이 이미 들어 있으니 Auto EQ 와 같이 켜지 마세요.")
        elif ae is None:
            self.ed_ae_sum.setText("이전 버전에서 만든 보정이에요. 측정을 고르면 새로 만들어요.")
            self.ed_ae_hint.setText("")
        elif not ae:
            self.ed_ae_sum.setText("먼저 쓰는 기기의 측정을 고르세요 — 고르기 전에는 아무것도 안 걸려요.")
            self.ed_ae_hint.setText("")
        else:
            d = ae.get("state") or {}
            on = sum(1 for f in d.get("device_fit") or [] if f.get("enabled", True))
            label = (ae.get("graph") or {}).get("label") or "타겟: " + (d.get("target_name") or "없음")
            self.ed_ae_sum.setText(f"측정: {d.get('measurement_source') or ae.get('name')} · {label} · 필터 {on}개")
            self.ed_ae_hint.setText("표에서 바로 고치면 바로 들려요. 타겟 · 범위는 '자세히'에서.")
        old = own and ae is None                         # 이전 버전 블록 (profile.txt): 글자만 있어서 표로 못 고침
        for w in (self.ed_ae_list, self.ed_ae_peq):
            w.setVisible(old)
        self.ed_ae_flt.setVisible(not old and ae != {} or not own)
        if old:
            lines = [ln for ln in self._profile_text_of(b).splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
            self.ed_ae_list.setPlainText("\n".join(lines) if lines else "(필터 없음)")
            self.ed_ae_peq.setEnabled(bool(lines))
            return
        st = self._block_state(b)
        self.ed_ae_flt.setEnabled(st is not None)
        self.ed_ae_reset.setVisible(st is not None and (st.rest_manual is not None
                                                        or (st.hand_edited and st.measurement is not None)))
        key = (b.id, name, [] if st is None else [(k, st._flt_key([f])) for k, f in st.filter_rows()])
        if key != self._ae_rows_key:                     # 밖에서 바뀐 것만 다시 그림 (고치는 중인 칸이 안 튀게)
            self._ae_rows_key = key
            rows = [] if st is None else [chains.new_filter(on=f.enabled, type=f.kind, fc=f.fc, gain=f.gain, q=f.q,
                                                            label=f.label, layer=k) for k, f in st.filter_rows()]
            self.ed_ae_flt.load(chains.Block.new("peq", filters=rows), self._dev_chans())

    def _balance_note(self, b) -> str:
        st = self._block_state(b)
        ch = st.channel_eq() if st is not None else None
        if not ch:
            return ""
        n = " / ".join(f"{s} {c.preamp:+.1f} dB" + (f" · 필터 {len(c.filters)}" if c.filters else "") for s, c in zip("LR", ch))
        return f"\n좌우 밸런스도 들어 있어요 ({n}) — 개인화 창에서 고쳐요"

    def _block_state(self, b: chains.Block):
        """Auto EQ · 개인화 블록의 내용 (AppState). 못 읽으면 None."""
        name = b.params.get("profile")
        if name:
            try:
                return named_state(name)[1]
            except Exception:  # noqa: BLE001 — 파일이 없거나 깨짐
                return None
        data = b.params.get("ae")
        if not data:
            return None
        if self.ae is not None and self._ae_id == b.id and data is self._ae_data:
            return self.ae.state
        hit = getattr(self, "_ae_light", None)
        if hit is None or hit[0] is not data:
            from ..core.profile import Profile
            from ..state import AppState
            st = AppState()
            st.apply_profile(Profile.from_dict(json.loads(json.dumps(data["state"]))))
            hit = self._ae_light = (data, st)
        return hit[1]

    def _ae_rows_edited(self, msg: str = ""):
        """필터 표에서 고침 → Auto EQ 블록이면 블록에, 개인화 프로필이면 프로필 파일에 (원본 = 블록)."""
        b = self._block()
        if self._filling or b is None or b.kind != "profile":
            return
        rows = [("rest" if f.get("layer") == "rest" else "dev",
                 Biquad(str(f["type"]), float(f["fc"]), float(f["gain"]), float(f["q"]),
                        f.get("label") or "직접 추가", bool(f.get("on", True)))) for f in self.ed_ae_flt.filters]
        self._edit_state(b, lambda st: st.set_filter_rows(rows, notify=False), msg)

    def reset_ae_rows(self):
        b = self._block()
        if b is None or b.kind != "profile":
            return

        def back(st):
            st.drop_rest_edits(notify=False)
            if st.hand_edited and st.measurement is not None:
                st.run_fit()
        self._edit_state(b, back, "자동 값으로 되돌렸어요")

    def _edit_state(self, b: chains.Block, fn, msg: str = ""):
        """블록의 내용(AppState)을 fn 으로 고치고 저장할 곳에 저장."""
        st = self._block_state(b)
        if st is None:
            return
        name = b.params.get("profile")
        try:
            with _PROF_LOCK:
                if name:
                    p = named_state(name)[0]
                fn(st)
                if name:
                    write_named_edits(name, st, p)
        except Exception as e:  # noqa: BLE001
            _PROF_CACHE.pop(name, None)
            QMessageBox.warning(self, "필터 고치기", f"저장하지 못했어요: {e}")
            self._fill_autoeq_summary()
            return
        if name:
            self._sync_cal_profile(name, st)
        else:
            data = autoeq_data(st)
            if self.ae is not None and st is self.ae.state:
                self._ae_data = data
                b.params["ae"] = data
                self._ae_loading = True
                try:
                    st.notify("fit")                     # Auto EQ 창의 표 · 그래프
                finally:
                    self._ae_loading = False
            else:
                b.params["ae"] = data
                self._ae_light = (data, st)
        k = self._ae_rows_key
        if k is not None and k[0] == b.id and not msg.startswith("자동"):
            self._ae_rows_key = (k[0], k[1], [(x, st._flt_key([f])) for x, f in st.filter_rows()])
        self._relabel()
        self._fill_autoeq_summary()
        self._changed(msg)

    def _on_state(self, what):
        """개인화 창: 저장한 프로필 목록이 바뀐 것만 — 거기서 만들던 측정 · 보정은 메인에 안 걸림 (저장해서 가져와야)."""
        if what == "profiles" and self._block() is not None and self._block().kind == "profile":
            self._show_detail()

    def _on_profile_saved(self, name: str):
        snap = self._prof_snap(name)                     # 개인화 창에서 저장한 것은 여기 되돌리기로 안 되돌림
        for _json, snaps in self._history:
            if name in snaps:
                snaps[name] = snap
        if self._block() is not None and self._block().params.get("profile") == name:
            self._fill_autoeq_summary()
        if any(b.params.get("profile") == name for _c, b in self.setup.blocks("profile", True)):
            self.apply(quiet=True)
            self._graph_timer.start()

    # ================= EQ 그래프 =================
    def update_graph(self):
        """빠른 그래프 (파이썬, 필터만) → VST · 컨볼루션 등이 있으면 저장 뒤 엔진으로 재서 다시 그림."""
        c = self._chain()
        if c is None:
            return
        from ..core.fr import GRID
        folder = chains.folder_of(self.info) if self.info.installed else Path(".")
        r = chains.chain_response(self.setup, c, GRID, folder, live_text=self._live_text, profile_text=named_profile_text)
        self._ae_curve = None
        if any(True for _c, _b in self.setup.blocks("profile", True)):
            ae = chains.chain_response(self.setup, c, GRID, folder, live_text=self._live_text,
                                       profile_text=named_profile_text, only={"profile"})
            self._ae_curve = ae.db.get("L")
        self._graph_gen = getattr(self, "_graph_gen", 0) + 1
        self._stems_skip = [x for x in r.skipped if x == chains.STEMS_SKIP]      # 엔진으로도 못 잼 (분리는 소리가 나와야 함)
        need = [x for x in dict.fromkeys(r.skipped) if x != chains.STEMS_SKIP]              # 파이썬이 못 그린 것 (VST · 컨볼루션 · 채널 섞기 …) → 엔진으로
        can = bool(need) and self.info.installed and engine_ctl.check_exe() is not None
        self._draw_graph(c, r.db, r.preamp, [x for x in r.skipped if not can or x not in need],
                         "엔진으로 재는 중… (" + ", ".join(need) + " 포함)" if can else "")
        if can:
            self._eng_req = (self._graph_gen, c, r)
            self._kick_engine_graph()

    def _kick_engine_graph(self):
        req = getattr(self, "_eng_req", None)
        if req is None or getattr(self, "_eng_running", False) or self._busy or self._save_timer.isActive() or self.setup.raw_ab:
            return                                         # 저장이 끝나면 apply 가 다시 부름
        self._eng_req = None
        gen, c, r = req
        guid = c.device or ""
        chs = getattr(self, "_dev_channels", {}).get(guid.lower(), 2) if guid else 2
        cfg = engine_ctl.config_path(self.info)
        from ..core import apo_response as ar
        from ..core.fr import GRID
        self._eng_running = True

        def done(res, err):
            self._eng_running = False
            if self.setup.raw_ab:                          # 재는 사이에 '원음과 비교'를 켬 → 원음을 쟀을 수 있으니 끝난 뒤 다시
                self._eng_req = self._eng_req or req
            elif gen == self._graph_gen and self._chain() is c:
                db, msg = res if res else (None, str(err))
                if db is None:
                    self._draw_graph(c, r.db, r.preamp, r.skipped, f"엔진으로 재지 못했어요: {msg}")
                else:
                    db.setdefault("R", db["L"])
                    cross = {k: db.pop(k) for k in ("LR", "RL") if k in db}
                    # 반대쪽으로 넘어가는 소리가 있으면(크로스피드) 같은 쪽 곡선만으로는 크기를 알 수 없음 → 파이썬 곡선으로 맞춤
                    crossed = any(float(np.max(v)) > self.CROSS_FLOOR for v in cross.values())
                    self._eng_eq = None if crossed else (gen, c, (db["L"], db["R"]))
                    note = "VST 까지 포함해 잰 결과"
                    if chains.ripples(self.setup, c):      # (음량을 맞추는 _eng_eq 는 잰 그대로)
                        db, cross = ({k: chains.smooth(v, 9) for k, v in x.items()} for x in (db, cross))
                        note += " (1/6 옥타브로 부드럽게)"
                    self._draw_graph(c, db, r.preamp, self._stems_skip, note, cross)
            self._kick_engine_graph()
        self._run_bg(lambda: ar.engine_response(cfg, GRID, guid, chs), done)

    def _graph_meas_block(self, c=None) -> chains.Block | None:
        """그래프에 측정이 보이는 Auto EQ 블록: 이 장치에 실제로 걸린 것만 (고른 블록 먼저)."""
        c = c or self._chain()
        if c is None:
            return None
        own = [b for b in self._live_profiles(c) if not b.params.get("profile") and (b.params.get("ae") or {}).get("graph")]
        cur = self._block()
        return cur if any(x is cur for x in own) else (own[0] if own else None)

    def _graph_measurement(self, c) -> dict | None:
        b = self._graph_meas_block(c)
        return b.params["ae"]["graph"] if b is not None else None

    CROSS_FLOOR = -60.0     # 반대쪽 경로가 이보다 작으면 안 그림 (없는 것과 같음)

    def _draw_graph(self, c, eq: dict, preamp: dict, skipped: list, engine_note: str = "", cross: dict | None = None):
        p, b_ = self.plot, self._block()
        cross = {k: v for k, v in (cross or {}).items() if float(np.max(v)) > self.CROSS_FLOOR}
        p.set_curve("x_lr", cross.get("LR"), theme.ACCENT, 1.2, dash=True, name="반대쪽으로 (왼→오)" if "LR" in cross else None)
        p.set_curve("x_rl", cross.get("RL"), theme.BLUE, 1.2, dash=True, name="반대쪽으로 (오→왼)" if "RL" in cross else None)
        ae = getattr(self, "_ae_curve", None)
        self.points.draw()
        if b_ is not None and b_.kind == "profile" and self.points.editor() is not None:
            ae = None                                      # 고른 블록의 곡선이 따로 보임
        p.set_curve("autoeq", ae if ae is not None and float(np.max(np.abs(ae))) > 0.05 else None, theme.GRAY_CURVE, 1.4,
                    dash=True, name="Auto EQ 만")
        where = "모든 장치" if not c.device else (self._device(c.device).label if self._device(c.device) else c.name)
        self.graph_title.setText(f"EQ · {where}" + ("" if self.setup.enabled else "  (전역 EQ 꺼짐 — 원음)"))
        two = float(np.max(np.abs(eq["L"] - eq["R"]))) > 0.05
        if two:
            p.set_curve("eq", None, theme.ACCENT)
            p.set_curve("eq_l", eq["L"], theme.ACCENT, 2, name="EQ 왼쪽")
            p.set_curve("eq_r", eq["R"], theme.BLUE, 2, name="EQ 오른쪽")
        else:
            p.set_curve("eq_l", None, theme.ACCENT)
            p.set_curve("eq_r", None, theme.BLUE)
            p.set_curve("eq", eq["L"], theme.ACCENT, 2.6, name="EQ", fill=True)
        self.points.merge_with(None if two else eq["L"])   # 고른 블록 선이 EQ 선과 같은 모양이면 EQ 선 하나로
        g = self._graph_measurement(c)
        self.btn_graph_clear.setVisible(g is not None)
        meas = None if g is None else np.asarray(g["meas"], float)
        target = None if g is None or g.get("target") is None else np.asarray(g["target"], float)
        after = {} if meas is None else {side: meas + eq[side] - preamp[side] for side in ("L", "R")}
        p.set_curve("meas", meas, theme.INK, 1.3, name="원래 측정")
        p.set_curve("target", target, theme.GRAY_CURVE, 1.2, dash=True, name=g["label"] if g is not None else "타겟")
        if after and two:
            p.set_curve("after", None, theme.GREEN)
            p.set_curve("after_l", after["L"], theme.GREEN, 2, name="바뀐 측정 왼쪽")
            p.set_curve("after_r", after["R"], "#8E5BD8", 2, name="바뀐 측정 오른쪽")
        else:
            p.set_curve("after_l", None, theme.GREEN)
            p.set_curve("after_r", None, theme.GREEN)
            p.set_curve("after", after.get("L"), theme.GREEN, 2.2, name="바뀐 측정 (프리앰프 빼고)")
        notes = []
        pre = max(preamp.values())
        if abs(pre) >= 0.05:
            notes.append(f"프리앰프 {pre:+.1f} dB 포함")
        if engine_note:
            notes.append(engine_note)
        if cross:
            notes.append("점선 = 반대쪽 귀로 넘어가는 소리")
        if meas is None:
            notes.append("헤드폰 · 이어폰을 고르면 보정 전 · 후도 같이 보여요")
        if skipped:
            notes.append("그래프에 안 들어간 것: " + ", ".join(skipped))
        self.graph_note.setText(" · ".join(notes))

    # ================= 상태 =================
    def _check_status(self):
        self._watch_left -= 1
        if self._show_status(new_only=True):
            self._watch.stop()
        elif self._watch_left <= 0:
            self._watch.stop()
            if any(d.attached for d in self.devices):
                self.apply_lb.setText(self._asio_hint() or "저장했어요 — 지금 연결한 장치에서 소리가 안 나서, 다음에 소리가 날 때 적용돼요.")

    def _asio_hint(self) -> str:
        """고른 장치가 ASIO 인데 우리 드라이버로 한 번도 재생한 적이 없으면 알림 글 (원래 드라이버를 고르면 EQ 가 안 걸림)."""
        c = self._chain()
        d = next((x for x in self.devices if c is not None and x.kind == "asio" and x.attached and x.present
                  and x.id.lower() == c.device.lower()), None)
        if d is None or not self._dev_state.get(d.id.lower(), ("", "고르고 재생"))[1].count("고르고 재생"):
            return ""
        return (f"⚠ 이 ASIO 장치로는 아직 재생이 안 왔어요 — 프로그램의 출력 장치를 '{d.name}{engine_ctl.ASIO_SUFFIX}' 로 골라야 EQ 가 걸려요 "
                f"('{d.name}' 은(는) 원래 드라이버라 안 걸려요).")

    def _show_status(self, new_only: bool = False) -> bool:
        """상태 파일 → 장치마다 ●(지금 설정 읽음) / ◐(연결됨, 아직) 표시. 새로 읽은 게 있으면 True."""
        attached = {d.id.lower(): d for d in self.devices if d.attached}
        state: dict[str, tuple[str, str]] = {g: ("◐", "연결됨 · 아직 소리가 안 났어요 (소리가 나면 엔진이 읽어요)")
                                             for g in attached}
        for g, d in attached.items():
            if d.kind == "asio":
                state[g] = ("◐", f"연결됨 · 재생 프로그램에서 '{d.name}{engine_ctl.ASIO_SUFFIX}' 를 고르고 재생하면 걸려요"
                            if d.present else "원래 ASIO 드라이버가 없어졌어요 — '연결 해제' 로 치우세요")
        lines, errs, fresh = [], [], False
        if attached and self.info.installed:
            try:
                statuses = engine_ctl.read_status(self.info)
            except Exception:  # noqa: BLE001
                statuses = []
            for st in statuses:
                g = st.guid.lower()
                d = attached.get(g)
                if d is None or st.stage != "post-mix":
                    continue
                try:
                    mtime = (engine_ctl.status_dir(self.info) / f"{st.guid.strip('{}').lower()}_{st.stage}.txt").stat().st_mtime
                except OSError:
                    mtime = 0
                new = mtime >= self._applied_at
                fresh = fresh or new
                self._dev_channels = getattr(self, "_dev_channels", {})
                self._dev_channels[g] = int(st.channels or 2)
                info = f"{st.sample_rate / 1000:g} kHz · {st.channels}채널" + (f" · 오류 {st.errors}" if st.errors else "")
                if new:
                    state[g] = ("●", f"적용 중 · {info} · {st.loaded[-8:]} 에 읽음")
                else:
                    state[g] = ("◐", f"연결됨 · 바꾼 설정은 소리가 날 때 읽어요 (마지막 {st.loaded[-8:]} · {info})")
                lines.append(f"{d.label}: 적용됨 {st.loaded[-8:]} · {info}")
                errs += [f"{where} {msg}" for level, where, msg in st.messages if level == "error"]
        loads = []
        for g, d in attached.items():
            try:
                ld = engine_ctl.read_load(g, info=self.info, keep_stale=True) if self.info.installed else None
            except Exception:  # noqa: BLE001
                ld = None
            if ld is not None:
                loads.append((ld, f"{d.label}: {engine_ctl.load_text(ld)}"))
        worst_pct = max((ld.max_pct for ld, _t in loads if not ld.stale), default=None)
        floor = None
        cf = getattr(self, "cpu_floor", None)
        if cf is not None:
            if ui_prefs.get("cpu_floor", False):
                floor = cf.tick(time.monotonic(), worst_pct)
            elif cf.applied is not None:
                cf.restore()
        if floor is not None and loads:
            loads.append((loads[0][0], f"재생 중 CPU 깨워 두기: 최소 프로세서 상태 {floor}% (소리가 멈추면 원래대로)"))
        if loads:
            fresh_l = [ld for ld, _t in loads if not ld.stale] or [ld for ld, _t in loads]
            top = max(fresh_l, key=lambda ld: ld.avg_pct)
            short = f"CPU {top.avg_pct:.0f}%"
            over = sum(ld.total_over for ld, _t in loads)
            if over:
                short += f"\n끊김 {over}번"
            self.load_lb.setText(short)
        else:
            self.load_lb.setText("")
        self.load_lb.setToolTip("\n".join(t for _l, t in loads) + "\n\n엔진이 CPU 코어 하나를 얼마나 쓰는지예요. "
                                "100%에 가까워지면 소리가 끊길 수 있어요." if loads else "")
        worst = max((["ok", "busy", "over"].index(ld.level) for ld, _t in loads if not ld.stale), default=0)
        self.load_lb.setStyleSheet(f"color: {[theme.TEXT3, theme.ORANGE, theme.RED][worst]};")
        changed = state != self._dev_state
        self._dev_state = state
        if changed:
            self._refresh_chain_view()
        if lines and (fresh or not new_only):
            self.apply_lb.setText("\n".join([t for t in [self._asio_hint()] if t] + lines))
            self.err_lb.setText("\n".join(sorted(set(errs))[:5]))
        return fresh

    def _open(self, path):
        try:
            if not path.exists() and path.suffix == ".txt":
                engine_ctl.atomic_write(path, "# Your own EqualizerAPO-syntax lines.\n")
            os.startfile(str(path))  # noqa: S606
        except (OSError, AttributeError) as e:
            QMessageBox.warning(self, "열기", str(e))

    # ================= 트레이·단축키에서 =================
    def toggle_eq(self) -> bool:
        self.chk_on.setChecked(not self.setup.enabled)
        return self.setup.enabled

    def toggle_bypass(self) -> bool:
        self.chk_bypass.setChecked(not self.setup.vst_bypass)
        return self.setup.vst_bypass

    def _listening(self) -> str:
        """지금 듣는 장치 (id): 연결한 장치 가운데 소리가 나는 것 → Windows 기본 장치 → '보정' 탭에서 고른 것."""
        att = sorted((d for d in self.devices if d.attached), key=lambda d: not d.default)
        for d in att:
            try:
                lv = self._meter_reader.read(d.id)
            except (OSError, ValueError):
                lv = None
            if lv is not None and max(lv.inp, default=0.0) > 0.001:      # -60 dB
                return d.id
        if att and att[0].default:
            return att[0].id
        c = self._chain()
        return c.device if c is not None else ""

    # ---------- 모드 ----------
    def _keep_modes(self):
        for c in self.setup.chains:
            chains.keep_mode(c)

    def use_mode(self, c: chains.Chain, mode_id: str, auto: bool = False) -> str | None:
        """모드로 바꾸고 바로 적용. 모드 이름 (없는 모드면 None). auto = 프로그램 때문에 (저장 안 한 것은 돌아올 때 되살림)."""
        s = (chains.auto_use if auto else chains.use_mode)(c, mode_id)
        if s is None and not (auto and not c.mode):
            return None
        c.enabled = True                                   # '블록 모두 끄기' 해 둔 장치여도 고른 모드가 들리게
        self._fill_blocks()
        self.stems.tick()
        self._sync_spatial()
        self.apply(quiet=True)
        name = s.name if s is not None else "꺼짐"
        toast(self, f"모드: {name}" + (f" · {c.name}" if c.device and sum(bool(x.modes) for x in self.setup.chains) > 1 else ""))
        return name

    def mode_off(self, c: chains.Chain):
        """모드를 끔 — 소리는 그대로."""
        m = chains.mode_of(c)
        if m is None:
            return
        chains.mode_off(c)
        self._refresh_chain_view()
        self._changed(f"'{m.name}' 모드를 껐어요 — 소리는 그대로예요")

    def tick_apps(self):
        """모드에 정해 둔 프로그램이 켜지고 꺼졌는지 (정해 둔 게 없으면 안 봄)."""
        if not self._ready_apps():
            return
        names = auto_mode.running()
        if names is None:
            return
        for c, mode_id in self.auto_mode.step(self.setup, names):
            self.use_mode(c, mode_id, auto=True)
        back = self.auto_mode.saved()
        if back != (ui_prefs.get("mode_auto") or {}):
            ui_prefs.put("mode_auto", back)

    def _ready_apps(self) -> bool:
        """모드를 고치는 중 · 소음계로 재는 중 · 점을 끄는 중에는 다음 번에."""
        return (self.auto_mode.used(self.setup) or bool(self.auto_mode.saved())) and self.can_switch()

    def can_switch(self) -> bool:
        """저절로 (프로그램에 따라 · 폰 리모컨) 모드를 바꿔도 되는 때."""
        return self.modes.editor is None and not (self._measuring or self.points.dragging or self.stems.points.dragging)

    def _mode_menu(self, m: QMenu | None = None, device: str | None = None) -> QMenu:
        """모드 고르기 (왼쪽 띠 · 트레이): 그 장치의 모드, 이어서 '모든 장치'의 모드."""
        m = m or QMenu(self)
        c = self._chain() if device is None else self.setup.chain_for(device)
        main = self.setup.main_chain()
        both = [x for x in ((c, main) if c is not main else (main,)) if x is not None and x.modes]
        for x in both:
            if len(both) > 1:
                m.addAction(x.name if x.device else "모든 장치").setEnabled(False)
            for s in x.modes:
                a = m.addAction(s.name.replace("&", "&&") + (f"\t{s.key}" if s.key else ""), lambda *_a, x=x, s=s: self.use_mode(x, s.id))
                a.setCheckable(True)
                a.setChecked(s.id == x.mode)
            if chains.mode_of(x) is not None:
                m.addAction("모드 끄기", lambda *_a, x=x: self.mode_off(x))
            if x is not both[-1]:
                m.addSeparator()
        return m

    def _show_mode(self):
        """왼쪽 띠의 모드 이름 · 모드 탭 · 단축키 (모드를 안 만들었으면 아무것도 안 보임)."""
        c = self._chain()
        c = c if c is not None and c.modes else self.setup.main_chain()
        s = chains.mode_of(c)
        name, dirty = s.name if s is not None else "모드 고르기", chains.mode_dirty(c)
        self.btn_mode.setText(self.btn_mode.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, 66 if dirty else 76).replace("&", "&&") + (" *" if dirty else ""))
        self.btn_mode.setToolTip(f"모드: {name}" + (f" ({c.name if c.device else '모든 장치'})" if s is not None else "")
                                 + ("\n* 저장 안 한 것이 있어요 (모드 탭 → ⋯ → 지금 상태 저장)" if dirty else "") + "\n누르면 다른 모드로 바꾸거나 꺼요")
        self.btn_mode.setVisible(bool(c.modes))
        self.modes.refresh()
        self.tray.set_modes(tuple((m.id, m.key) for x in self.setup.chains for m in x.modes if m.key))

    def cycle_profile(self) -> str | None:
        name = chains.cycle_profile(self.setup, [f.stem for f in list_profiles()], self._listening())
        if name is not None:
            self._fill_blocks()
            self.apply(quiet=True)
        return name

    def set_profile(self, name: str):
        b = chains.profile_block(self.setup, self._listening())
        if b is not None:
            b.params["profile"] = name
            b.enabled = True
        else:
            self.setup.main_chain().blocks.insert(0, chains.Block.new("profile", profile=name, ae={}))
        self._fill_blocks()
        self.apply(quiet=True)

    def current_profile(self) -> str | None:
        b = chains.profile_block(self.setup, self._listening())
        return b.params.get("profile") or chains.LIVE if b is not None and b.enabled else None

    # ================= 닫기 =================
    # ---------- 탭 ----------
    def add_page(self, name: str, widget: QWidget, scroll: bool = False) -> int:
        """위 탭 하나 더 ('보정' · 'DSP' · 앞으로 늘어날 기능). scroll: 큰 탭 하나 때문에 창 전체가 못 줄어들지 않게, 모자란 만큼 스크롤."""
        if scroll:
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.Shape.NoFrame)
            area.setWidget(widget)
            widget = area
        self.pages.addWidget(widget)
        return self.tabs.addTab(name)

    # ---------- 엔진 업데이트 (앱 업데이트 뒤: 앱에 든 엔진 ≠ 설치된 엔진) ----------
    def engine_blocked(self) -> bool:
        """서명 안 된 엔진을 허용하는 Windows 설정이 꺼졌는지 (Equalizer APO 를 지우거나 Windows 를 크게 업데이트하면 꺼짐). 엔진을 다시 설치하면 켜짐."""
        return self.info.installed and self.info.protected_dg != 1 and any(d.attached and d.kind != "asio" for d in self.devices)

    def engine_outdated(self) -> bool:
        if not self.info.installed:
            return False
        if self.engine_blocked():
            return True
        if self._engine_old is None:
            try:
                self._engine_old = bool(engine_ctl.available() and engine_ctl.engine_outdated())
            except OSError:
                self._engine_old = False
        return self._engine_old

    def _offer_engine_update(self):
        """켤 때 한 번: 엔진이 예전 것이면 바꿀지 물어봄 ('아니요'면 위 버튼에 표시만)."""
        if not self.engine_outdated():
            return
        why = ("Windows 가 엔진을 막는 상태로 돌아갔어요 (Equalizer APO 를 지우거나 Windows 를 크게 업데이트하면 생겨요).\n"
               "그대로 두면 PC 를 다시 켰을 때 EQ 가 안 걸려요. 지금 고칠까요?\n\n" if self.engine_blocked() else
               "새 버전 엔진이 있어요 (지금 설치된 엔진은 예전 것).\n지금 바꿀까요?\n\n")
        r = QMessageBox.question(self, "엔진 업데이트", why +
                                 "관리자 확인 창이 한 번 뜨고, 소리가 1~2초 끊겨요. 장치 연결 · 블록은 그대로예요.")
        if r == QMessageBox.StandardButton.Yes:
            self.update_engine(ask=False)

    def update_engine(self, ask: bool = True) -> bool:
        if not self.engine_outdated():
            return False
        if ask and QMessageBox.question(self, "엔진 업데이트", "엔진을 새 버전으로 바꿀까요?\n관리자 확인 창이 한 번 뜨고, "
                                        "소리가 1~2초 끊겨요.") != QMessageBox.StandardButton.Yes:
            return False
        ok = self.run_setup(engine_ctl.build_update_commands(), "엔진 업데이트")
        if ok:
            self._engine_old = None
            self._meter_reader.close()
            self.engine_updated()
        self.updater.show_state()
        return ok

    def engine_updated(self):
        """엔진이 막 새것으로 바뀜 (위에서, 또는 앱을 업데이트할 때 설치 파일이 — main.py 의 --engine-updated)."""
        self.apply(quiet=True)                      # 새 엔진이 읽는 눈금으로 설정을 다시 씀 (딸깍 인핸서)
        wall = {"wallpaper32.exe", "wallpaper64.exe"} & (auto_mode.running() or set())      # 소리 서비스가 다시 시작되면 예전 연결을 붙들고 있음
        toast(self, "엔진을 새 버전으로 바꿨어요" + ("\n월페이퍼가 음악에 반응하지 않으면 월페이퍼 엔진을 껐다 켜 주세요" if wall else ""), 7000 if wall else 2200)

    # ---------- 첫 실행 안내 ----------
    def maybe_guide(self) -> bool:
        """처음 켰을 때 한 번만. 엔진과 블록이 이미 있으면 안 띄움 (main.py 가 창을 띄운 뒤 부름)."""
        if ui_prefs.get("guide_seen", False) or not engine_ctl.available() or self.engine_outdated():
            return False
        if any(d.attached for d in self.devices) and any(not (b.kind == "profile" and b.params.get("ae") == {}) for _c, b in self.setup.blocks()):
            return False
        self.show_guide()
        return True

    def show_guide(self):
        from .first_guide import FirstGuide
        ui_prefs.put("guide_seen", True)
        if getattr(self, "_guide", None) is not None:
            self._guide.close()
            self._guide.deleteLater()
        self.tabs.setCurrentIndex(0)
        self._guide = FirstGuide(self)
        self._guide.show()

    def input_level(self) -> float:
        """연결한 장치의 엔진에 지금 들어오는 소리의 크기 (0~, 없으면 0)."""
        top = 0.0
        for d in (self._meter_devices() if self.info.installed else []):
            try:
                lv = self._meter_reader.read(d)
            except (OSError, ValueError):
                lv = None
            top = max([top] + (list(lv.inp) if lv is not None else []))
        return top

    # ---------- 레벨 미터 ----------
    def showEvent(self, e):
        super().showEvent(e)
        self._meter_shown = True
        self.run_meter()

    def hideEvent(self, e):
        super().hideEvent(e)
        if not e.spontaneous():                         # 트레이로: 단추가 안 보이는데 원음으로 남지 않게 (최소화는 그대로)
            self.end_compare()
        self._meter_shown = False
        self.run_meter()

    def run_meter(self):
        """창이 보이거나 가사 작은 창이 레벨을 쓸 때만."""
        if self._meter_shown or self.lyrics.wants_levels():
            if not self._meter_timer.isActive():
                self._meter_timer.start()
        else:
            self._meter_timer.stop()
            self._meter_reader.close()

    def _meter_device(self) -> str | None:
        """미터로 볼 장치: 고른 체인의 장치 → 기본 장치 → 엔진을 연결한 첫 장치."""
        att = [d for d in self.devices if d.attached]
        c = self._chain()
        if c is not None and c.device and any(d.id.lower() == c.device.lower() for d in att):
            return c.device
        d = next((d for d in att if getattr(d, "default", False)), None) or (att[0] if att else None)
        return d.id if d is not None else None

    def _meter_devices(self) -> list[str]:
        """차례로 볼 장치들. '모든 장치'를 골랐으면 기본 장치가 조용할 때 다른 연결 장치(ASIO 등)도."""
        first = self._meter_device()
        c = self._chain()
        more = [] if c is not None and c.device else [d.id for d in self.devices if d.attached and d.id != first]
        return ([first] if first else []) + more

    def _tick_meter(self):
        try:
            guid, lv = next(((g, x) for g, x in ((g, self._meter_reader.read(g)) for g in self._meter_devices()) if x is not None),
                            ("", None)) if self.info.installed else ("", None)
        except (OSError, ValueError):
            guid, lv = "", None
        self._gone_guid = guid or self._gone_guid
        self._watch_gone(guid, lv)
        self.meter_lb.setText("입력" if self.meter.show_input else "출력")
        if lv is None and self.info.installed:
            if self.engine_outdated():
                self.meter_lb.setText("엔진\n업데이트\n필요")
                self.meter_lb.setToolTip("설치된 엔진이 예전 버전이라 레벨을 안 보내요. 위의 '⬆ 엔진 업데이트'를 누르세요.")
        self.lyrics.set_levels(lv.out if lv is not None else None, lv.bands if lv is not None else None)
        self.dsp.set_levels(lv)
        if lv is None:
            if self.meter.active:
                self.meter.set_levels(None, None)
            if self._meter_timer.interval() != 500:          # 소리가 없으면 천천히 확인
                self._meter_timer.setInterval(500)
            return
        if self._meter_timer.interval() != 33:
            self._meter_timer.setInterval(33)
        self.meter.set_levels(lv.inp, lv.out, device_channels(lv.channels), time.monotonic())

    def closeEvent(self, e):
        tray = self.tray
        if not tray.quitting and tray.available and ui_prefs.get("tray_close", True):
            e.ignore()
            self.hide()                                 # 알림은 안 띄움 (Windows 알림 소리가 거슬림)
            return
        if self.cal is not None and not self.cal.confirm_quit():
            e.ignore()
            tray.quitting = False
            return
        if self.cal is not None:
            self.cal.shutdown()
            self.cal.hide()
        if self.ae is not None:
            self.ae.hide()
        if (self.setup.ai_ab or self.setup.raw_ab or self.setup.mr) and self.info.installed:      # 비교 · 노래방 중에 끄면 다시 걸어 두고
            self.setup.ai_ab, self.setup.raw_ab, self.setup.mr = "", False, 0.0
            try:
                chains.save(self.setup, self.info, profile_text=named_profile_text)
            except OSError:
                pass
        self.phone_remote.shutdown()
        self.stems.shutdown()
        self.level.shutdown()
        self.lyrics.shutdown()
        self.backdrop.shutdown()
        tray.shutdown()
        self.updater.apply_on_close()
        self.updater.shutdown()
        super().closeEvent(e)
        if e.isAccepted():
            from PySide6.QtWidgets import QApplication
            QApplication.quit()
