"""4단계: 결과 확인 · EQ 미리 듣기 · 프로필 저장 · EqualizerAPO txt 내보내기."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QGuiApplication
import numpy as np
from PySide6.QtWidgets import (QComboBox, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QLineEdit,
                               QPlainTextEdit, QFileDialog, QMessageBox, QSplitter, QCheckBox, QGridLayout, QSlider)
from PySide6.QtCore import Qt, QTimer

from ..core.export import (CONV_RATES, CONV_RECOMMENDED, conv_files, conv_warnings, equalizer_apo_text,
                           graphic_eq_text, write_convolution_wavs)
from ..core.filters import chain_response_db, preamp_for
from ..core.fr import GRID, align_to
from ..core.profile import save_profile, safe_filename
from .common import FRPlot, FilterTable, heading, hint, page_header, help_icon, Card, button_row, muted_label, hline, toast
from . import theme
from .theme import role
from .music import MusicPicker, SeekBar


class ExportTab(QWidget):
    def __init__(self, state, playback=None, music=None, parent=None):
        super().__init__(parent)
        self.state = state
        self.pb = playback
        self.music = music
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(150)
        self._preview_timer.timeout.connect(self._apply_preview)
        self.exported = False                   # 이번 실행에서 txt·WAV 를 저장했거나 폰으로 보냄 (사이드바 ✓)
        self.export_listeners = []              # fn() — exported 가 바뀌면
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.SP3)
        head = QHBoxLayout()
        head.setSpacing(theme.SP2)
        head.addWidget(page_header("결과와 내보내기", "최종 EQ 를 들어 보고 저장해요."), 1)
        # 프로필 이름 · 저장 (머리 오른쪽)
        head.addWidget(muted_label("프로필 이름"))
        self.name_ed = QLineEdit(state.profile_name)
        self.name_ed.setPlaceholderText("예: IE200 + 폼팁")
        self.name_ed.setMinimumWidth(220)
        head.addWidget(self.name_ed)
        self.btn_save = QPushButton("프로필 저장")
        head.addWidget(self.btn_save)
        head.addWidget(help_icon("프로필은 기기(이어폰·헤드폰 + 팁/패드 조합)마다 따로 저장하세요. "
                                 "고음은 기기마다 귀에서 다르게 들려요."))
        lay.addLayout(head)

        # ---------- 카드: EQ 미리 듣기 (내보낼 EQ 그대로, 자동 프리앰프만) ----------
        pvc = Card("EQ 미리 듣기", help_text=(
            "EqualizerAPO 로 들을 때와 같은 소리예요 (음량 맞춤 없이 자동 프리앰프만). "
            "체크를 하나씩 꺼 보면서 어느 단계가 소리를 바꾸는지 비교해 보세요. 듣기에만 적용되고 저장되는 EQ는 그대로예요.\n"
            "'취향' = 타겟의 저음·고음(취향 탭 결과 포함), '개인화' = 이어 게인 3.5k·6k·8k·10k·초고역, '좌우' = 좌우 밸런스.\n\n"
            "EQ 끄기: 원음을 EQ 켠 소리와 체감 음량이 같게 낮춰서 들려줘요 (음색 차이만 비교).\n\n"
            "HRTF 크로스피드: 앞 ±30° 스피커 두 개로 듣는 것처럼 좌우를 섞어요 (5128 머리 측정 HRIR 에서 뽑은 시간차·크기차, IIR). "
            "가운데 소리의 음색·크기는 그대로 두도록 맞췄어요. 켜 두면 txt·WAV·폰 내보내기에도 들어가요 "
            "(txt 는 EqualizerAPO 1.2 이상). 리버브 추가: 작은 방의 짧은 울림을 더해요 (켜도 음색은 그대로 맞춤) — "
            "컨볼루션 WAV·폰·미리 듣기에 들어가요 (txt 엔 못 넣음)."))
        pv = QHBoxLayout()
        pv.setSpacing(theme.SP2)
        if music is not None:
            self.picker = MusicPicker(music)
            self.btn_music = self.picker.btn_add
            pv.addWidget(self.picker, 1)
        else:
            self.btn_music = QPushButton("음원 업로드")
            pv.addWidget(self.btn_music)
        self.btn_preview = QPushButton("▶ 재생")
        role(self.btn_preview, "primary")
        pv.addWidget(self.btn_preview)
        self.music_lb = hint(music.label if music else "")
        pv.addWidget(self.music_lb, 1)
        pvc.body.addLayout(pv)
        pv2 = QHBoxLayout()
        pv2.setSpacing(theme.SP3)
        self.chk_eq_off = QCheckBox("EQ 끄기")
        pv2.addWidget(self.chk_eq_off)
        pv2.addSpacing(theme.SP2)
        pv2.addWidget(muted_label("듣기"))
        self.layer_chks = {}
        for key, name in (("device", "기기 보정"), ("pref", "취향"), ("ear", "개인화"), ("balance", "좌우")):
            c = QCheckBox(name)
            c.setChecked(True)
            c.toggled.connect(lambda b, k=key: self._on_layer(k, b))
            pv2.addWidget(c)
            self.layer_chks[key] = c
        pv2.addSpacing(theme.SP2)
        self.chk_spatial = QCheckBox("HRTF 크로스피드")
        self.chk_spatial.setToolTip("앞 ±30° 스피커로 듣는 것처럼 (5128 HRIR 기반, 켜 두면 내보내기에도 들어가요)")
        self.chk_room = QCheckBox("리버브 추가")
        self.chk_room.setToolTip("작은 방의 짧은 울림 — 컨볼루션 WAV·폰·미리 듣기에 (EqualizerAPO txt 엔 못 넣음)")
        pv2.addWidget(self.chk_spatial)
        # 머리 크기 맞춤 (크로스피드): 너비 = 반대쪽 귀까지 지연, 좌우 = 반대쪽 귀로 새는 크기
        from ..core.spatial import HEAD_SHADOW_NAMES, HEAD_STEPS, HEAD_WIDTH_NAMES
        self.cb_width, self.cb_shadow = QComboBox(), QComboBox()
        for cb, names, tip in ((self.cb_width, HEAD_WIDTH_NAMES,
                                "머리 크기 — 반대쪽 귀에 소리가 닿는 시간. 한쪽 소리가 귀에 붙어 들리면 바꿔 보세요"),
                               (self.cb_shadow, HEAD_SHADOW_NAMES,
                                "좌우 분리 — 반대쪽 귀로 새는 소리 크기. 가운데 소리가 가장 앞에 맺히는 쪽으로")):
            for k in HEAD_STEPS:
                cb.addItem(names[k], k)
            cb.setToolTip(tip)
            cb.currentIndexChanged.connect(self._on_head)
        pv2.addWidget(muted_label("머리"))
        pv2.addWidget(self.cb_width)
        pv2.addWidget(muted_label("좌우"))
        pv2.addWidget(self.cb_shadow)
        pv2.addWidget(self.chk_room)
        self.room_sl = QSlider(Qt.Orientation.Horizontal)
        self.room_sl.setRange(0, 100)
        self.room_sl.setFixedWidth(90)
        self.room_sl.setValue(int(state.spatial_room_amount))
        self.room_lb = muted_label("")
        pv2.addWidget(self.room_sl)
        pv2.addWidget(self.room_lb)
        self._room_timer = QTimer(self)
        self._room_timer.setSingleShot(True)
        self._room_timer.setInterval(250)                # 끄는 동안엔 안 바꾸고 멈추면 한 번 (리버브 다시 만드는 시간)
        self._room_timer.timeout.connect(self._apply_room_amount)
        pv2.addSpacing(theme.SP4)
        self.seek = None
        if playback is not None:
            # 곡 재생바: 미리 듣기 중에 원하는 구간으로 옮기기 (EQ 끄기·층 체크를 바꿔도 위치 유지)
            self.seek = SeekBar(playback, self._seek_active)
            pv2.addWidget(self.seek)
        pv2.addStretch(1)
        pvc.body.addLayout(pv2)
        lay.addWidget(pvc)

        # ---------- 아래: 그래프·필터 카드 | 저장 카드 ----------
        body = QHBoxLayout()
        body.setSpacing(theme.SP3)
        gc = Card(margins=(theme.SP2, theme.SP2, theme.SP2, theme.SP2))
        split = QSplitter(Qt.Orientation.Vertical)
        self.plot = FRPlot()
        split.addWidget(self.plot)
        self.table = FilterTable()
        split.addWidget(self.table)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        gc.body.addWidget(split, 1)
        body.addWidget(gc, 1)

        sc = Card("저장", help_text=(
            "EqualizerAPO: 저장한 txt를 EqualizerAPO\\config 폴더에 넣고 Configuration Editor에서 "
            "'Include'로 불러오거나, config.txt 내용을 이걸로 바꾸면 돼요. Peace에서도 'Load'로 불러올 수 있어요.\n\n"
            "컨볼루션 WAV: PEQ 를 못 읽는 재생기용 (폰은 '📱 폰으로 주고받기'로 우리 앱이 컨볼루션까지 바로 받아요). "
            "HRTF 크로스피드를 켜면 폴더를 고르면 레이트마다 WAV 2개(입력 L 용 · R 용) + EqualizerAPO txt 가 생겨요 — "
            "EqualizerAPO 에선 WAV 를 직접 부르지 말고 그 txt 를 Include 하세요 (WAV 는 같은 폴더에). "
            "txt 와 같은 소리이고 좌우 밸런스·프리앰프까지 들어가요. 재생 샘플레이트와 같은 파일을 쓰세요 "
            "(다르면 보정 주파수가 어긋나요). 잘 모르겠으면 48k."))
        sc.setFixedWidth(430)
        self.pre_lb = hint("")
        sc.body.addWidget(self.pre_lb)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setStyleSheet("font-family: Consolas, monospace;")
        sc.body.addWidget(self.text, 1)
        self.btn_apo = QPushButton("EqualizerAPO용 txt 저장…")
        role(self.btn_apo, "primary")
        self.btn_geq = QPushButton("GraphicEQ txt 저장…")
        self.btn_copy = QPushButton("클립보드에 복사")
        self.btn_phone = QPushButton("📱 폰으로 주고받기…")
        self.btn_phone.setToolTip("같은 와이파이의 폰 앱으로 지금 보정값(PEQ·좌우 밸런스·그래프·컨볼루션 IR)을 보내요. QR 로 처음 한 번 페어링.")
        bg = QGridLayout()
        bg.setSpacing(theme.SP2)
        bg.addWidget(self.btn_apo, 0, 0)
        bg.addWidget(self.btn_geq, 0, 1)
        bg.addWidget(self.btn_copy, 1, 0)
        bg.addWidget(self.btn_phone, 1, 1)
        sc.body.addLayout(bg)
        sc.body.addWidget(hline())
        ch_row = QHBoxLayout()
        ch_row.setSpacing(theme.SP2)
        sc.body.addWidget(muted_label("컨볼루션 WAV — PEQ 를 못 읽는 재생기용 (샘플레이트별)"))
        self.rate_chks = {}
        for fs in CONV_RATES:
            txt = f"{fs / 1000:g}k" + (" 권장" if fs == CONV_RECOMMENDED else "")
            c = QCheckBox(txt)
            c.setChecked(fs == CONV_RECOMMENDED)
            if fs == CONV_RECOMMENDED:
                c.setToolTip("권장 — 잘 모르겠으면 48k")
            ch_row.addWidget(c)
            self.rate_chks[fs] = c
        ch_row.addStretch(1)
        sc.body.addLayout(ch_row)
        self.btn_conv = QPushButton("WAV 저장…")
        sc.body.addLayout(button_row(self.btn_conv))
        body.addWidget(sc)
        lay.addLayout(body, 1)

        self.name_ed.textChanged.connect(lambda t: setattr(self.state, "profile_name", t.strip() or "새 프로필"))
        self.btn_save.clicked.connect(self._save_profile)
        self.btn_apo.clicked.connect(self._save_apo)
        self.btn_geq.clicked.connect(self._save_geq)
        self.btn_conv.clicked.connect(self._save_conv)
        self.btn_phone.clicked.connect(self._send_phone)
        self.btn_copy.clicked.connect(self._copy_apo)
        if music is None:
            self.btn_music.clicked.connect(self._open_music)
        self.btn_preview.clicked.connect(self._toggle_preview)
        self.chk_eq_off.toggled.connect(lambda _: self._apply_preview())
        self.chk_spatial.toggled.connect(self._on_spatial)
        self.chk_room.toggled.connect(self._on_spatial)
        self.room_sl.valueChanged.connect(self._on_room_amount)
        if self.pb is not None:
            self.pb.listeners.append(self._on_owner)
        if self.music is not None:
            self.music.listeners.append(self._on_music)
        state.subscribe(self.refresh)
        self.refresh("all")

    def _apo_text(self) -> str:
        return equalizer_apo_text(self.state.all_filters(), self.state.profile_name, channels=self.state.channel_eq(),
                                  note=self.state.ear_note(), spatial=self.state.spatial_model())

    # ---------- 가상 음장 ----------
    def _on_spatial(self, *_):
        st = self.state
        st.spatial_on = self.chk_spatial.isChecked()
        st.spatial_room = self.chk_room.isChecked()
        self.chk_room.setEnabled(st.spatial_on)
        self.cb_width.setEnabled(st.spatial_on)
        self.cb_shadow.setEnabled(st.spatial_on)
        self._room_ui()
        st.notify("spatial")

    def _on_head(self, *_):
        st = self.state
        st.spatial_width = int(self.cb_width.currentData())
        st.spatial_shadow = int(self.cb_shadow.currentData())
        st.notify("spatial")

    def _room_ui(self):
        st = self.state
        on = st.spatial_on and st.spatial_room
        self.room_sl.setEnabled(on)
        self.room_sl.setVisible(on)
        self.room_lb.setText(f"{st.spatial_room_amount}%" if on else "")
        self.room_lb.setVisible(on)
        self.room_sl.setToolTip("리버브 양 — 왼쪽 = 살짝, 오른쪽 = 많이 (기본 50%)")

    def _on_room_amount(self, v: int):
        self.state.spatial_room_amount = int(v)
        self._room_ui()
        self._room_timer.start()

    def _apply_room_amount(self):
        self.state.notify("spatial")

    def _sync_spatial_checks(self):
        st = self.state
        for c, v in ((self.chk_spatial, st.spatial_on), (self.chk_room, st.spatial_room)):
            if c.isChecked() != v:
                c.blockSignals(True)
                c.setChecked(v)
                c.blockSignals(False)
        self.chk_room.setEnabled(st.spatial_on)
        for cb, v in ((self.cb_width, st.spatial_width), (self.cb_shadow, st.spatial_shadow)):
            cb.setEnabled(st.spatial_on)
            i = cb.findData(int(v))
            if i >= 0 and cb.currentIndex() != i:
                cb.blockSignals(True)
                cb.setCurrentIndex(i)
                cb.blockSignals(False)
        if self.room_sl.value() != st.spatial_room_amount:
            self.room_sl.blockSignals(True)
            self.room_sl.setValue(int(st.spatial_room_amount))
            self.room_sl.blockSignals(False)
        self._room_ui()

    def _engine_spatial(self, on: bool):
        """미리 듣기 엔진에 가상 음장 걸기/풀기 (다른 탭이 재생하면 풂)."""
        eng = getattr(self.pb, "engine", None) if self.pb is not None else None
        if eng is None or not hasattr(eng, "set_spatial"):
            return
        m = self.state.spatial_model() if on else None
        if m is None:
            eng.set_spatial(None, False)
            return
        key = (id(m), self.state.spatial_room_arg(), eng.sr)
        if getattr(self, "_sp_key", None) != key:
            from ..core.spatial import make_processor
            self._sp_key = key
            eng.set_spatial(make_processor(m, eng.sr, self.state.spatial_room_arg()), True)
        else:
            eng.set_spatial(None, True)

    # ---------- 미리 듣기 ----------
    def _seek_active(self) -> bool:
        key = self.pb.source_key if self.pb is not None else None
        return self.pb.owner is self and isinstance(key, str) and key.startswith("music:")

    def _open_music(self):
        if self.music is not None:
            self.music.open_dialog(self)

    def _on_music(self):
        self.music_lb.setText(self.music.label)
        if self.pb is not None and self.pb.owner is self:
            if self.music.x is None:            # 듣던 곡을 라이브러리에서 뺐음
                self.pb.stop()
                return
            self.pb.set_source(self.music.key, self.music.x, restart=True)
            self._apply_preview()

    def _toggle_preview(self):
        if self.pb is None:
            return
        if self.pb.owner is self and self.pb.playing:
            self.pb.stop()
            return
        if self.music is None or self.music.get() is None:
            QMessageBox.information(self, "음원 필요", "먼저 '음원 추가'로 곡을 불러오거나 라이브러리에서 골라 주세요.")
            return
        self.pb.set_source(self.music.key, self.music.x)
        self._apply_preview(force=True)

    def _apply_preview(self, force: bool = False):
        if self.pb is None or self.music is None or self.music.get() is None:
            return
        if not force and self.pb.owner is not self:
            return
        st = self.state
        lay = st.listen_layers
        sos = st.sos(layers=lay)
        ch = st.channel_sos(layers=lay)
        on_db = self._preview_gain_db(sos)
        if self.chk_eq_off.isChecked():
            # 원음: EQ 켠 소리(프리앰프 포함)와 체감 음량이 같게 (안 그러면 끄는 순간 몇 dB 커져서 '좋게' 들림)
            from ..core.mobile import loudness_offset_db
            off = loudness_offset_db(st.all_filters(layers=lay), on_db, st.channel_eq(layers=lay))
            self.pb.play_chain(self, np.zeros((0, 6)), ch=None, gain_db=min(0.0, off))
        else:
            self.pb.play_chain(self, sos, ch=ch, gain_db=on_db)
        self._engine_spatial(not self.chk_eq_off.isChecked())

    def _preview_gain_db(self, sos) -> float:
        """EqualizerAPO 와 같은 자동 프리앰프. 크로스피드를 켜면 EQ + 크로스피드(+리버브)를 주파수별로 합친 최대로."""
        from ..audio.loudness import auto_preamp_db
        st = self.state
        sp = st.spatial_model()
        if sp is None:
            return float(auto_preamp_db(sos))
        from ..core.spatial import eq_preamp_db
        sr = getattr(getattr(self.pb, "engine", None), "sr", 48000)
        return eq_preamp_db(st.all_filters(layers=st.listen_layers), sp, st.spatial_room_arg(), rates=(int(sr),))

    def _on_owner(self, owner):
        self.btn_preview.setText("■ 정지" if owner is self else "▶ 재생")
        if owner is not self:
            self._engine_spatial(False)

    def _on_layer(self, key: str, on: bool):
        self.state.listen_layers[key] = on
        self.state.notify("layers")

    def refresh(self, what="all"):
        st = self.state
        if what in ("pref_live", "tilt", "fit", "ear", "layers", "target", "all", "balance", "spatial"):
            self._preview_timer.start()          # 미리 듣는 중이면 바뀐 EQ 로
        if what == "all" and self.name_ed.text() != st.profile_name:
            self.name_ed.blockSignals(True)
            self.name_ed.setText(st.profile_name)
            self.name_ed.blockSignals(False)
        if what == "all":
            self._sync_spatial_checks()
            # 새 프로필 등으로 상태가 초기화되면 듣기 레이어 체크도 맞춰 줌
            for k, c in self.layer_chks.items():
                if c.isChecked() != st.listen_layers.get(k, True):
                    c.blockSignals(True)
                    c.setChecked(st.listen_layers.get(k, True))
                    c.blockSignals(False)
        flt = st.all_filters()
        self.table.set_filters(flt)
        if st.spatial_model() is not None:                      # txt 에 적히는 값과 같게
            from ..core.spatial import eq_preamp_db
            pre = eq_preamp_db(flt, st.spatial_model())
        else:
            pre = preamp_for(flt)
        n_dev = len(st.device_fit)
        ch = st.channel_eq()
        bal = ""
        if ch:
            def desc(c):
                items = ([f"{c.preamp:+.1f}"] if abs(c.preamp) >= 0.05 else []) + \
                        [f"{f.fc / 1000:g}k {f.gain:+.1f}" for f in c.filters]
                return " ".join(items) or "0"
            bal = f"  ·  좌우 밸런스 L {desc(ch[0])} / R {desc(ch[1])} dB"
        over = st.total_over_cap()
        warn = (f"\n⚠ 합친 부스트가 게인 상한(+{st.autoeq.g_hi:g}dB)을 {over:.1f}dB 넘어요 — "
                "기기 보정 탭에서 AutoEQ 를 다시 누르면 맞춰져요") if over else ""
        self.pre_lb.setText(f"필터 {len(flt)}개 (기기 보정 {n_dev} · 타겟 조정 · 고역 피크)  ·  프리앰프 {pre:.1f} dB  ·  "
                            f"{st.target_label()}{bal}{warn}")
        self.text.setPlainText(self._apo_text())
        self.plot.set_band("range", st.pref_range_band(), name="취향 범위 (Harman 2025)")
        # EQ 곡선은 옅은 회색 점선 (취향 범위 띠와 구분), 측정치는 EQ 화면과 같은 회색 실선
        self.plot.set_curve("eq", chain_response_db(flt, GRID) if flt else None, "#8E8E93", 1.5, dash=True, name="EQ 곡선")
        if st.fit is not None:
            m = st.fit.measurement_aligned
        else:
            m, tgt = st.measurement, st.device_target()
            if m is not None and tgt is not None:
                m = align_to(m, tgt)
        self.plot.set_curve("meas", m, "#111111", 1.4, name="측정치")
        self.plot.set_curve("target", st.personal_target_curve(), "#e0533d", 2, dash=True, name=st.target_label())
        self.plot.set_curve("result", st.corrected_curve(), "#1f6fd1", 2.2, name="보정 결과 (개인화 포함)" if st.ear_applied() else "보정 결과")

    on_save = None                    # MainWindow 연결: 상단 '저장'과 같은 동작 (이름 묻기·덮어쓰기 확인)

    def _save_profile(self):
        if self.on_save is not None:
            self.on_save()
            return
        try:
            path = save_profile(self.state.to_profile())
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "저장 실패", str(e))
            return
        QMessageBox.information(self, "저장", f"프로필을 저장했어요.\n{path}")
        self.state.notify("profiles")

    def _mark_exported(self):
        if not self.exported:
            self.exported = True
            for fn in self.export_listeners:
                fn()

    def _save_to(self, default_suffix: str, text: str):
        name = safe_filename(self.state.profile_name) + default_suffix
        path, _ = QFileDialog.getSaveFileName(self, "저장", name, "텍스트 (*.txt)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "저장 실패", str(e))
            return
        self._mark_exported()
        toast(self, f"저장했어요 · {Path(path).name}")

    def _reverb_ok_for_txt(self) -> bool:
        """리버브를 켰으면 txt 엔 못 들어간다고 한 번 알림. 계속하면 True."""
        st = self.state
        if st.spatial_model() is None or not st.spatial_room:
            return True
        r = QMessageBox.question(
            self, "리버브는 txt 에 안 들어가요",
            "리버브는 EqualizerAPO txt(바이쿼드)로는 만들 수 없어서 HRTF 크로스피드까지만 저장돼요.\n"
            "리버브까지 쓰려면 아래 'WAV 저장…'으로 저장해서 같이 생기는 EqualizerAPO txt 를 Include 하세요.\n\n"
            "그래도 리버브 없이 txt 로 할까요?")
        return r == QMessageBox.StandardButton.Yes

    def _copy_apo(self):
        if self._reverb_ok_for_txt():
            QGuiApplication.clipboard().setText(self._apo_text())
            toast(self, "클립보드에 복사했어요")

    def _save_apo(self):
        if not self._reverb_ok_for_txt():
            return
        self._save_to(" ParametricEQ.txt", self._apo_text())

    def _save_geq(self):
        has_bal = self.state.channel_eq() is not None
        self._save_to(" GraphicEQ.txt", graphic_eq_text(self.state.all_filters(), has_balance=has_bal))
        if has_bal:
            QMessageBox.information(self, "GraphicEQ", "GraphicEQ 형식은 좌우를 따로 못 담아서 좌우 밸런스는 빠졌어요. "
                                                       "좌우까지 쓰려면 EqualizerAPO용 txt 를 쓰세요.")

    def _send_phone(self):
        if not self.state.all_filters() and not self.state.balance:
            QMessageBox.information(self, "폰으로 주고받기", "보낼 보정값이 없어요. 기기 보정 탭에서 먼저 AutoEQ 를 해 주세요.")
            return
        from .phone_dialog import PhoneDialog
        dlg = PhoneDialog(self, self.state)
        dlg.exec()
        link = getattr(dlg, "link", None)
        if any(not str(w).startswith("upload:") for _t, _ip, w in (getattr(link, "events", None) or [])):
            self._mark_exported()                # 폰이 받아 감

    def selected_rates(self) -> list[int]:
        return [fs for fs, c in self.rate_chks.items() if c.isChecked()]

    def _save_conv(self):
        rates = self.selected_rates()
        if not rates:
            QMessageBox.information(self, "컨볼루션 WAV", "저장할 샘플레이트를 하나 이상 골라 주세요.")
            return
        if self.state.spatial_model() is not None:
            # 크로스피드: 레이트마다 파일 3개(WAV 2개 + EqualizerAPO txt) → 폴더만 고름 (이름은 프로필 이름)
            folder = QFileDialog.getExistingDirectory(self, "크로스피드 WAV 를 저장할 폴더")
            if folder:
                self.save_conv_to(folder, rates)
            return
        # 파일 하나씩: 이름을 정해서 저장 (레이트가 여러 개면 이름 뒤에 _레이트)
        default = safe_filename(self.state.profile_name) + (f"_{rates[0]}" if len(rates) == 1 else "") + ".wav"
        path, _ = QFileDialog.getSaveFileName(self, "컨볼루션 WAV 저장", default, "WAV (*.wav)")
        if not path:
            return
        p = Path(path)
        stem = p.name[:-4] if p.name.lower().endswith(".wav") else p.name
        self.save_conv_to(str(p.parent), rates, stem=stem, asked=True)

    def save_conv_to(self, folder: str, rates: list[int], stem: str | None = None, asked: bool = False):
        flt = self.state.all_filters()
        name = self.state.profile_name
        sp = self.state.spatial_model()
        stem = stem or safe_filename(name)
        files = [fn for fs in rates for fn in conv_files(stem, fs, sp is not None, len(rates))]
        exist = [fn for fn in files if (Path(folder) / fn).exists()]
        # 저장 창에서 이미 덮어쓰기를 물어본 파일(고른 이름 그대로)은 다시 안 물어봄
        if asked and len(rates) == 1 and sp is None:
            exist = []
        if exist and QMessageBox.question(self, "덮어쓰기", "이미 있는 파일을 덮어쓸까요?\n" + "\n".join(exist)) \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            paths = write_convolution_wavs(folder, name, flt, rates, channels=self.state.channel_eq(),
                                           spatial=sp, room=self.state.spatial_room_arg(), stem=stem)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "저장 실패", str(e))
            return
        self._mark_exported()
        warns = [w for fs in rates for w in conv_warnings(flt, fs)]
        if sp is not None:
            toast(self, f"저장했어요 · 파일 {len(paths)}개 — EqualizerAPO 에선 'EqualizerAPO.txt' 를 Include", 4000)
        else:
            toast(self, "저장했어요 · " + ", ".join(p.name for p in paths))
        if warns:
            QMessageBox.information(self, "컨볼루션 WAV", "⚠ 나이퀴스트 근처라 주파수가 눌린 필터:\n" + "\n".join(warns))
