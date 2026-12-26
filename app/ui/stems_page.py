"""
'스템EQ' 탭: 나오는 소리를 보컬 · 베이스 · 나머지 · 드럼 (· 기타 · 피아노)으로 실시간 분리해서 따로 음량 · EQ (core/stems.py).

설정은 위에서 고른 장치 체인의 chain.stems 에. 분리 프로그램(DdkStem.exe)은 창이 트레이로 숨어도 여기서 켜 두고,
멈추면 엔진이 알아서 원음으로 돌아감.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QBoxLayout, QCheckBox, QComboBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSplitter, QVBoxLayout, QWidget

from ..core import chains, stems
from . import theme
from .block_editors import Knob, PeqEditor
from .common import Card, FRPlot, StatusLine, button_row, help_icon, muted_label
from .graph_points import GraphPoints
from .stem_songs import SongRow
from .theme import role

HELP = ("그래픽 카드로 지금 나오는 소리를 갈래별로 나눠요 (Meta 의 HTDemucs). 바꾼 갈래만 원음에 더하고 빼서, "
        "아무것도 안 건드리면 원음 그대로예요.\n\n"
        "나누려면 조금 앞을 내다봐야 해서 소리가 아래 '지연'만큼 늦어요. 음악을 들을 때 켜고, 영상 · 게임 때는 꺼 두세요.\n"
        "'자동'은 계산이 자꾸 늦을 때만 지연을 늘리고, 듣는 중에 끊기지 않게 소리가 조용해질 때(곡 사이 등) 바꿔요.\n\n"
        "완벽하게 나뉘지는 않아요. 줄이거나 없앤 갈래가 희미하게 남거나 다른 소리가 조금 묻어날 수 있어요. "
        "지연을 늘리면 조금 더 깨끗해져요. '6갈래'는 기타와 피아노도 나누는 대신 보컬 · 드럼이 조금 덜 깨끗해요.")
WEAK_TIP = {"drums": "드럼을 줄이면 심벌 같은 높은 소리가 같이 빠져서 보컬이 먹먹해질 수 있어요",
            "piano": "피아노는 모델이 잘 못 나눠서 다른 소리가 섞이거나 덜 빠질 수 있어요"}


class StemPoints(GraphPoints):
    """이 탭 그래프의 점 = 고른 스템의 필터."""
    CURVE = "필터 (점을 끌어 고치기)"
    COLOR = "BLUE"

    def __init__(self, page):
        self.page = page
        super().__init__(page.win, page.plot)

    def editor(self):
        return self.page.ed if self.page.ed.block is not None and self.page.ed.isEnabled() else None

    def draw(self):
        super().draw()
        self.page.draw_total()


class StemSwitch(QPushButton):
    """맨 왼쪽의 큰 '스템 분리' 스위치."""

    def __init__(self):
        super().__init__("스템 분리")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(self.sizeHint())
        self.toggled.connect(lambda _on: self.update())

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(200, 60)

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on, live, acc = self.isChecked(), self.isEnabled(), QColor(theme.ACCENT)
        p.setOpacity(1.0 if live else 0.5)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        fill = QColor(acc)
        if not on:
            fill.setAlphaF(0.20 if self.underMouse() and live else 0.12)
        p.setPen(QPen(acc if live or on else QColor(theme.TEXT3), 2 if self.hasFocus() else 1.5))
        p.setBrush(fill)
        p.drawRoundedRect(r, 14, 14)
        white = QColor(255, 255, 255)
        track = QRectF(14, r.center().y() - 11, 40, 22)      # 켜고 끄는 단추 모양
        p.setPen(Qt.PenStyle.NoPen)
        c = QColor(white if on else theme.TEXT3)
        if on:
            c.setAlphaF(0.35)
        p.setBrush(c)
        p.drawRoundedRect(track, 11, 11)
        p.setBrush(white)
        p.drawEllipse(QPointF(track.right() - 11 if on else track.x() + 11, track.center().y()), 8, 8)
        f = QFont(self.font())
        f.setPixelSize(16)
        f.setBold(True)
        p.setFont(f)
        p.setPen(white if on else QColor(theme.TEXT))
        x = track.right() + 12
        p.drawText(QRectF(x, r.y() + 9, r.right() - x, 22), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self.text())
        f.setPixelSize(12)
        f.setBold(False)
        p.setFont(f)
        p.setPen(white if on else QColor(theme.TEXT2))
        p.drawText(QRectF(x, r.y() + 31, r.right() - x, 18), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   "켜짐" if on else "꺼짐 · 눌러서 켜기" if live else "꺼짐")


class StemCard(Card):
    """스템 하나: 음량 · 음소거 · 이것만 듣기. 누르면 아래에서 EQ 를 고침."""

    def __init__(self, page, key: str):
        super().__init__(stems.NAMES[key])
        self.page, self.key = page, key
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("눌러서 아래에서 EQ 를 고쳐요")
        self.note = muted_label("")
        self.add_header_widget(self.note)
        self.chk_use = QCheckBox("")
        self.chk_use.setToolTip("끄면 이 갈래에 한 설정만 잠깐 빠지고 원래 소리로 나와요")
        self.chk_use.toggled.connect(lambda on: page.edit(key, "use", on))
        self.add_header_widget(self.chk_use)
        self.warn_lb = QLabel("⚠ 품질이 떨어질 수 있어요" if key in stems.WEAK else " ")      # 빈 줄 = 카드끼리 노브 높이를 맞춤
        self.warn_lb.setStyleSheet(f"color: {theme.ORANGE}; font-size: 11px;")
        self.warn_lb.setToolTip(WEAK_TIP.get(key, ""))
        self.body.addWidget(self.warn_lb)
        lo, hi = stems.GAIN_RANGE
        self.knob = Knob("음량", int(lo * 2), int(hi * 2), fmt=lambda v: f"{v / 2:+.1f} dB" if v else "0 dB", step=1, size=76)
        self.knob.dial.setToolTip("휠 = 0.5 dB")
        self.knob.dial.valueChanged.connect(lambda v: page.edit(key, "gain", v / 2))
        self.body.addWidget(self.knob)
        self.btn_mute, self.btn_solo = QPushButton("음소거"), QPushButton("이것만 듣기")
        self.btn_solo.setToolTip("다른 갈래는 끄고 이것만 들어요 (여러 개를 같이 켤 수 있어요)")
        for b, k in ((self.btn_mute, "mute"), (self.btn_solo, "solo")):
            b.setCheckable(True)
            role(b, "soft")
            b.toggled.connect(lambda on, k=k: page.edit(key, k, on))
        row = self.btn_row = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        row.setSpacing(theme.SP2)
        row.addWidget(self.btn_mute, 1)
        row.addWidget(self.btn_solo, 1)
        self.body.addLayout(row)
        self._sel = None

    def mousePressEvent(self, e):  # noqa: N802
        self.page.select(self.key)
        super().mousePressEvent(e)

    def load(self, d: dict, selected: bool):
        s = d[self.key]
        self.knob.set(round(s["gain"] * 2))
        self.setVisible(self.key in stems.keys(d))
        self.btn_row.setDirection(QBoxLayout.Direction.TopToBottom if d.get("six") else QBoxLayout.Direction.LeftToRight)   # 카드가 여섯이면 좁음
        for b, k in ((self.chk_use, "use"), (self.btn_mute, "mute"), (self.btn_solo, "solo")):
            b.blockSignals(True)
            b.setChecked(s[k])
            b.blockSignals(False)
        self.mark(d, selected)

    def mark(self, d: dict, selected: bool):
        n, use = len(stems.active_filters(d[self.key])), d[self.key]["use"]
        self.note.setText("안 들림" if stems.silent(d, self.key) else "" if not use else f"EQ {n}" if n else "")
        for w in (self.knob, self.btn_mute, self.btn_solo):
            w.setEnabled(use)
        if self._sel != (selected, theme.ACCENT):
            self._sel = (selected, theme.ACCENT)
            self.title_lb.setStyleSheet(f"color: {theme.ACCENT};" if selected else "")
            self.setStyleSheet(f"#card {{ border: 1px solid {theme.ACCENT}; }}" if selected else "")


class _Veil(QWidget):
    """꺼져 있을 때 덮는 흐린 막: 아래가 회색으로 보이고 안 눌림."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setToolTip("위의 '스템 분리'를 켜면 조절할 수 있어요")

    def paintEvent(self, _e):  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QColor(theme.BG)
        c.setAlphaF(0.62)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(self.rect()), theme.RADIUS_CARD, theme.RADIUS_CARD)
        f = QFont(self.font())
        f.setPixelSize(15)
        f.setBold(True)
        p.setFont(f)
        text = "위의 '스템 분리'를 켜면 조절할 수 있어요"
        w = p.fontMetrics().horizontalAdvance(text) + 44
        r = QRectF((self.width() - w) / 2, self.height() / 2 - 22, w, 44)
        p.setPen(QPen(QColor(theme.BORDER), 1))
        p.setBrush(QColor(theme.CARD))
        p.drawRoundedRect(r, 14, 14)
        p.setPen(QColor(theme.TEXT))
        p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), text)


class _Body(QWidget):
    """갈래 카드 + EQ 칸. 꺼져 있으면 잠금."""

    def __init__(self):
        super().__init__()
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(theme.SP3)
        self.veil = _Veil(self)

    def lock(self, on: bool):
        for i in range(self.lay.count()):
            self.lay.itemAt(i).widget().setEnabled(not on)
        self.veil.setVisible(on)
        self.veil.raise_()

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self.veil.setGeometry(self.rect())


class StemsPage(QWidget):
    TICK_MS = 500

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.sel = stems.KEYS[0]
        self.helper = stems.Helper()
        self.download: stems.Download | None = None
        self._dl_error = ""
        self._auto = stems.AutoDelay()
        self._missed: dict[str, tuple[int, float]] = {}      # 장치 → (지난 늦음 수, 마지막으로 늘어난 때)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.SP3)

        self.chain_cb = QComboBox()                          # '보정' 탭의 장치 고르기와 같은 목록 · 같은 선택
        self.chain_cb.setModel(win.chain_cb.model())
        self.chain_cb.setMinimumWidth(220)
        self.chain_cb.activated.connect(self._pick_chain)
        self.chk_on = StemSwitch()
        self.chk_on.setToolTip("보컬 · 베이스 · 드럼 등을 따로 나눠서 음량과 EQ 를 바꿔요. 켜면 소리가 조금 늦게 나와요")
        self.chk_on.toggled.connect(self.toggle)
        self.six_cb = QComboBox()
        self.six_cb.addItem("4갈래", False)
        self.six_cb.addItem("6갈래 (+ 기타 · 피아노)", True)
        self.six_cb.setToolTip("6갈래는 기타와 피아노도 나누는 대신 보컬 · 드럼이 조금 덜 깨끗해요 (모든 장치에 같이 적용)")
        self.six_cb.activated.connect(lambda _i: self.set_six(bool(self.six_cb.currentData())))
        self.delay_cb = QComboBox()
        self.delay_cb.addItem("자동", 0)
        for v, n in stems.DELAYS:
            self.delay_cb.addItem(n, v)
        self.delay_cb.setToolTip("길수록 앞을 더 내다봐서 조금 더 깨끗하게 나뉘어요.\n자동 = 0.6초에서 시작해서, 계산이 자꾸 늦으면 소리가 조용할 때 늘려요")
        self.delay_cb.activated.connect(lambda _i: self.set_delay(self.delay_cb.currentData()))
        self.btn_model = QPushButton("")
        role(self.btn_model, "primary")
        self.btn_model.clicked.connect(self._model_clicked)
        keep = self.btn_model.sizePolicy()
        keep.setRetainSizeWhenHidden(True)                   # 사라져도 아래가 안 밀리게
        self.btn_model.setSizePolicy(keep)
        self.btn_reset = QPushButton("모두 처음 값으로")
        role(self.btn_reset, "ghost")
        self.btn_reset.clicked.connect(self.reset)
        self.status_lb = StatusLine(theme.TEXT2)
        right = QVBoxLayout()
        right.setSpacing(theme.SP1)
        right.addLayout(button_row(muted_label("장치"), self.chain_cb, theme.SP3, self.six_cb, theme.SP3, muted_label("지연"), self.delay_cb,
                                   help_icon(HELP), None, self.btn_reset))
        under = button_row(self.status_lb, self.btn_model, stretch=False)
        under.setStretch(0, 1)
        right.addLayout(under)
        top = QHBoxLayout()
        top.setSpacing(theme.SP4)
        top.addWidget(self.chk_on, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addLayout(right, 1)
        lay.addLayout(top)

        self.body = _Body()
        self.songs = SongRow(self)                           # 곡별 기억
        self.body.lay.addWidget(self.songs)
        row = QWidget()
        cards = QHBoxLayout(row)
        cards.setContentsMargins(0, 0, 0, 0)
        cards.setSpacing(theme.SP3)
        self.cards = {k: StemCard(self, k) for k in stems.KEYS}
        for c in self.cards.values():
            cards.addWidget(c, 1)
        self.body.lay.addWidget(row)

        self.eq_card = Card(" ", help_text="점을 끌거나 표에서 고쳐요. 빈 곳을 두 번 누르면 필터가 생기고, 점 위에서 휠 = Q 예요.")
        self.plot = FRPlot(y_range=(-18, 18))
        self.plot.setMinimumHeight(160)
        self.plot.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)      # 남는 높이만 (탭이 스크롤될 때 크게 안 잡게)
        self.ed = PeqEditor(channels=False)
        self.ed.on_change = self._edited
        sp = QSplitter(Qt.Orientation.Horizontal)
        sp.setChildrenCollapsible(False)
        sp.addWidget(self.plot)
        sp.addWidget(self.ed)
        sp.setStretchFactor(0, 5)
        sp.setStretchFactor(1, 4)
        sp.setSizes([500, 400])
        self.eq_card.body.addWidget(sp, 1)
        self.body.lay.addWidget(self.eq_card, 1)
        lay.addWidget(self.body, 1)
        self.points = StemPoints(self)

        self._timer = QTimer(self)                           # 창을 숨겨도 계속 (분리 프로그램 돌보기)
        self._timer.setInterval(self.TICK_MS)
        self._timer.timeout.connect(lambda: self.tick())
        self._timer.start()

    # ---------- 설정 ----------
    def data(self, create: bool = False) -> dict:
        c = self.win._chain()
        new = {**stems.default(), "six": stems.six(self.win.setup)}
        if c is None:
            return new
        if not c.stems:
            if not create:
                return new
            c.stems = new
        return c.stems

    def refresh(self):
        """고른 장치의 설정을 화면에 (장치를 바꿈 · 되돌리기 뒤)."""
        self.chain_cb.setCurrentIndex(self.win.chain_cb.currentIndex())
        c, d = self.win._chain(), self.data()
        self.chk_on.blockSignals(True)
        self.chk_on.setChecked(d["on"])
        self.chk_on.blockSignals(False)
        self.delay_cb.setCurrentIndex(max(0, self.delay_cb.findData(0 if d["auto"] else d["delay"])))
        self.six_cb.setCurrentIndex(int(d["six"]))
        if self.sel not in stems.keys(d):
            self.sel = stems.KEYS[0]
        for k, card in self.cards.items():
            card.load(d, k == self.sel)
        self.body.lock(c is None or not d["on"])
        self.btn_reset.setEnabled(d["on"])
        self._load_eq(d)
        self.songs.show_song()
        self.show_status()

    def _load_eq(self, d: dict):
        self.eq_card.title_lb.setText(f"{stems.NAMES[self.sel]} EQ")
        fs = d[self.sel]["filters"]
        b = self.ed.block
        if b is None or b.params.get("filters") is not fs or len(self.ed.row_w) != len(fs):
            self.ed.load(chains.Block("peq", {"filters": fs}), [])
        else:
            self.ed.rebuild()
        self.points.draw()

    def select(self, key: str):
        if key == self.sel:
            return
        self.sel = key
        d = self.data()
        for k, card in self.cards.items():
            card.mark(d, k == key)
        self._load_eq(d)

    def edit(self, key: str, what: str, value):
        d = self.data(create=True)
        if d[key][what] == value:
            return
        d[key][what] = value
        if key != self.sel:
            self.select(key)
        self._edited()

    def _edited(self, msg: str = ""):
        c = self.win._chain()
        if c is not None and not c.stems:                    # 아직 설정이 없던 장치: 표가 고친 목록을 그대로 넣음
            d = self.data(create=True)
            d[self.sel]["filters"] = self.ed.block.params["filters"]
        d = self.data()
        for k, card in self.cards.items():
            card.mark(d, k == self.sel)
        self.points.draw()
        self.win._changed(msg)

    def set_delay(self, ms: int):
        d = self.data(create=True)
        new = (ms == 0, int(ms) or stems.DELAYS[0][0])
        if (d["auto"], d["delay"]) != new:
            d["auto"], d["delay"] = new
            self._edited()
            self.show_status()

    def set_six(self, six: bool):
        """네 갈래 ↔ 여섯 갈래. 모델은 하나만 돌리므로 모든 장치에 같이."""
        d = self.data()
        if d["six"] == six or self.download is not None:
            self.refresh()
            return
        if self.win.setup.stems_on() and not stems.model_ready(six):      # 쓰는 중: 모델부터 받고 바꿈
            self.start_download(six)
            self.refresh()
            return
        self.data(create=True)
        for c in self.win.setup.chains:
            if c.stems:
                c.stems["six"] = six
        self.refresh()
        self._edited()
        self.tick()

    def reset(self):
        d = self.data()
        if stems.is_default({**stems.default(), **{k: d[k] for k in stems.KEYS}}):
            return
        c = self.win._chain()
        c.stems = {**stems.default(), **{k: d[k] for k in ("on", "six", "auto", "delay")}}
        self.refresh()
        self._edited("스템을 모두 처음 값으로 되돌렸어요")

    def toggle(self, on: bool):
        c = self.win._chain()
        why = self._blocked() if on else ""
        if c is None or why:
            self.refresh()
            return
        if on and not stems.model_ready(self.data()["six"]):                   # 처음: 모델부터 받고, 다 받으면 켜짐
            self.start_download()
            self.refresh()
            return
        self.data(create=True)["on"] = bool(on)
        if on and self.helper.state in ("slow", "unsupported", "error"):
            self.helper.retry()
        self.refresh()
        self.win._refresh_chain_view()
        self.win._changed("스템 분리 켬" if on else "스템 분리 끔")
        self.tick()

    def _pick_chain(self, i: int):
        self.win.chain_cb.setCurrentIndex(i)                 # '+ 장치 추가…' 도 거기서 처리
        self.chain_cb.setCurrentIndex(self.win.chain_cb.currentIndex())

    # ---------- 모델 받기 ----------
    def _model_clicked(self):
        if self.download is not None:
            self.download.cancelled = True
        elif self.helper.state == "error":
            self.helper.retry()
            self.tick()
        else:
            self.start_download()

    def start_download(self, six: bool | None = None, then=None):
        """then: 다 받으면 '스템 분리 켜기' 대신 할 일 (노래방)."""
        six = self.data()["six"] if six is None else six
        if self.download is not None:
            return
        self._dl_error = ""
        dl = self.download = stems.Download(six)
        chain = self.win._chain()
        device = chain.device if chain is not None else ""

        def done(ok, err):
            self.download = None
            if err is not None:
                self._dl_error = str(err)
            elif ok and then is not None:
                then()
            elif ok:
                c = self.win.setup.chain_for(device)         # 받는 동안 다른 장치를 골랐어도 누른 장치에
                if c is not None:
                    c.stems = c.stems or stems.default()
                    c.stems["on"] = True
                    for x in self.win.setup.chains:
                        if x.stems:
                            x.stems["six"] = six
                    self.refresh()
                    self.win._refresh_chain_view()
                    self.win._changed("모델을 받았어요 — 스템 분리 켬")
            self.tick()
        self.win._run_bg(dl.run, done)
        self.show_status()

    # ---------- 분리 프로그램 · 상태 ----------
    def _blocked(self) -> str:
        """켤 수 없는 까닭."""
        if not self.win.info.installed:
            return "엔진을 설치하고 장치를 연결하면 쓸 수 있어요 ('보정' 탭)."
        if stems.stem_exe() is None:
            return "분리 프로그램이 없어요 (개발판이면 engine\\build.bat 로 먼저 빌드하세요)."
        if self.win.engine_outdated():
            return "설치된 엔진이 예전 것이라 아직 못 켜요. 위의 '엔진 업데이트'를 눌러 주세요."
        return ""

    def _devices(self) -> list[str]:
        s = self.win.setup
        out = []
        for d in self.win.devices:
            if d.attached and s.split_for(s.chain_for(d.id)):
                out.append(d.id)
        return out

    def tick(self):
        s = self.win.setup
        on = self.win.info.installed and (bool(s.mr) or any(c.enabled and c.stems.get("on") for c in s.chains if c.stems))
        six = stems.six(s)
        want = on and (s.enabled or self.helper.running()) and stems.model_ready(six) and stems.stem_exe() is not None   # 전역 EQ 를 잠깐 끄면 그대로 둠
        self.songs.tick()
        self.win.level.update()
        self.helper.update(bool(want), self._devices() if want else (), six)
        if want:
            self._auto_delay()
        if self.isVisible():
            self.show_status()

    def _auto_delay(self):
        """'자동': 계산이 자꾸 늦는 장치의 지연을 한 단계 늘림. 실제로 바뀌는 때는 엔진이 정함 (조용할 때)."""
        s, done = self.win.setup, False
        for dev in self._devices():
            d, stat = self._home(s.chain_for(dev)), self.helper.stats.get(stems.gid_of(dev))
            if not d or not d["auto"] or not stat:
                continue
            ms = self._auto.push(stems.gid_of(dev), stat, d["delay"], time.monotonic())
            if ms != d["delay"]:
                h = self.win._history                        # 사용자가 고친 게 아니므로 되돌리기 한 칸으로 안 침
                same = bool(h) and h[-1][0] == self.win.snap_text()
                d["delay"], done = ms, True
                if not s.stems_for(s.chain_for(dev)):        # 노래방만 켠 장치
                    s.main_chain().stems = d
                if same:
                    h[-1] = (self.win.snap_text(), h[-1][1])
        if done:
            self.win._changed()

    def _home(self, c) -> dict:
        """이 장치의 지연이 적힌 설정. 노래방만 켠 장치는 '모든 장치' 것 (꺼져 있어도 지연은 거기서 가져다 씀, 없으면 새로 만든 것)."""
        s = self.win.setup
        return s.stems_for(c) or ((s.main_chain().stems or stems.default()) if s.mr else {})

    def live_delay(self) -> float:
        """지금 실제로 늦게 나오는 만큼 (초). 설정을 바꿔도 '자동'이면 조용할 때까지 예전 길이."""
        got = [x["delay"] for x in self.helper.live(self.win._volume_device()) if x.get("delay")]
        d = self.win.setup.split_for(self.win.setup.chain_for(self.win._volume_device()))
        return max(got) / 1000 if got else d["delay"] / 1000 if d else 0.0

    def delay_s(self) -> float:
        """지금 소리가 늦게 나오는 만큼 (초): 스템을 나누는 중이면 그만큼, 아니면 자동 노멀라이즈가 늦추는 만큼 — 가사 싱크용."""
        return self.live_delay() if self.splitting() else self.win.level.delay_s()

    def splitting(self) -> bool:
        return self.win.setup.enabled and self.helper.state == "ready" and self.helper.playing()

    def _late(self) -> bool:
        """최근 20초 안에 스템이 늦어서 원음으로 채운 적이 있는지."""
        now, late = time.monotonic(), False
        for k, s in list(self.helper.stats.items()):
            n, at = self._missed.get(k, (s["missed"], -1e9))
            if s["missed"] > n:
                at = now
            self._missed[k] = (s["missed"], at)
            late = late or now - at < 20 or (s["flag"] == 2 and now - s["t"] < 3)
        return late

    def status(self) -> tuple[str, str]:
        """(글, 색)."""
        d, h, c = self.data(), self.helper, self.win._chain()
        if why := self._blocked():
            return why, theme.ORANGE
        if self.download is not None:
            return f"분리 모델을 받는 중 · {self.download.got / 1e6:.0f} / {self.download.size / 1e6:.0f} MB — 다 받으면 켜져요", theme.TEXT2
        if self._dl_error:
            return f"모델을 못 받았어요: {self._dl_error}", theme.RED
        if not stems.model_ready(d["six"]):
            return f"처음 한 번 분리 모델({stems.MODELS[d['six']].size / 1e6:.0f} MB)을 받아야 해요. 켜면 받기 시작해요.", theme.TEXT2
        live = self.win.setup.split_for(c)
        if self.win.setup.mr and not self.win.setup.stems_for(c):
            return "'가사' 탭의 노래방이 보컬을 줄이는 중이에요.", theme.GREEN if h.playing() else theme.TEXT2
        if not live:
            return "꺼져 있어요 — 원음 그대로예요." + (" 켜면 갈래마다 음량과 EQ 를 바꿀 수 있어요." if stems.is_default(d) else " 켜면 아래 설정이 걸려요."), theme.TEXT3
        if not self.win.setup.enabled:
            return "전역 EQ 가 꺼져 있어요 — 원음이에요.", theme.TEXT3
        if h.state in ("slow", "unsupported"):
            return f"이 PC 의 그래픽 카드({h.gpu or '없음'})로는 실시간으로 나눌 수 없어서 원음이 나와요.", theme.ORANGE
        if h.state == "error":
            return f"분리 프로그램이 멈춰서 원음이 나와요: {h.error}", theme.RED
        if h.state != "ready":
            return "준비하는 중… (몇 초 걸려요. 그동안은 원음)", theme.TEXT2
        real = self.live_delay()
        if live["auto"] and h.playing() and live["delay"] / 1000 > real + 0.05:
            return f"계산이 가끔 늦어서, 소리가 조용해질 때 지연을 {real:g}초 → {live['delay'] / 1000:g}초로 늘릴게요.", theme.TEXT2
        if self._late() and not (live["auto"] and live["delay"] < stems.DELAYS[-1][0]):
            return "⚠ 계산이 늦어서 가끔 원음이 섞여요. '지연'을 늘리거나 그래픽 카드를 쓰는 프로그램을 줄여 보세요.", theme.ORANGE
        t = f"{h.gpu} · 한 번 계산 {h.ms:.0f} ms · 소리가 {real:g}초 늦게 나와요" + (" (자동)" if live["auto"] else "")
        if c is not None and self.win.setup.stems_for(c) is not c.stems:
            t = "'모든 장치'의 설정이 걸려 있어요. 여기서 켜면 이 장치는 아래 설정이 대신 걸려요 · " + t
        return t, theme.GREEN if h.playing() else theme.TEXT2

    def show_status(self):
        t, color = self.status()
        self.status_lb.setText(t)
        self.status_lb.setStyleSheet(f"color: {color};")
        blocked = bool(self._blocked())
        err = self.helper.state == "error" and not blocked
        self.btn_model.setVisible(not blocked and (self.download is not None or err or not stems.model_ready(self.data()["six"])))
        self.btn_model.setText("받기 취소" if self.download is not None else "다시 시도" if err else "모델 받기")
        self.six_cb.setEnabled(self.download is None and self.win._chain() is not None)
        self.chk_on.setEnabled((not blocked or self.data()["on"]) and self.download is None)

    def draw_total(self):
        """이 스템에 걸리는 전체 (음량 + 필터)."""
        from ..core.fr import GRID
        d = self.data()
        self.plot.set_curve("total", None if stems.silent(d, self.sel) else stems.response_db(d[self.sel] if d[self.sel]["use"] else stems.default()[self.sel], GRID), theme.ACCENT, 2.6,
                            name="음량 + EQ", fill=True)

    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        self.refresh()

    def shutdown(self):
        self._timer.stop()
        self.songs.shutdown()
        if self.download is not None:
            self.download.cancelled = True
        self.helper.stop()
