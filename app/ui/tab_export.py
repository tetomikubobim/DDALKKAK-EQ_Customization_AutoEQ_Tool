"""4단계: 결과 확인 · EQ 미리 듣기 · 프로필 저장 · EqualizerAPO txt 내보내기."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QGuiApplication
import numpy as np
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QLineEdit,
                               QPlainTextEdit, QFileDialog, QMessageBox, QSplitter, QCheckBox)
from PySide6.QtCore import Qt, QTimer

from ..core.export import (CONV_RATES, CONV_RECOMMENDED, conv_filename, conv_warnings, equalizer_apo_text,
                           graphic_eq_text, write_convolution_wavs)
from ..core.filters import chain_response_db, preamp_for
from ..core.fr import GRID, align_to
from ..core.profile import save_profile, safe_filename
from .common import FRPlot, FilterTable, heading, hint
from .music import MusicPicker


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
        lay = QVBoxLayout(self)
        lay.addWidget(heading("결과와 내보내기"))

        h = QHBoxLayout()
        h.addWidget(QLabel("프로필 이름"))
        self.name_ed = QLineEdit(state.profile_name)
        self.name_ed.setPlaceholderText("예: IE200 + 폼팁")
        h.addWidget(self.name_ed, 1)
        self.btn_save = QPushButton("프로필 저장")
        h.addWidget(self.btn_save)
        lay.addLayout(h)
        lay.addWidget(hint("프로필은 기기(이어폰·헤드폰 + 팁/패드 조합)마다 따로 저장하세요. 고음은 기기마다 귀에서 다르게 들려요."))

        # ---------- EQ 미리 듣기 (내보낼 EQ 그대로, 자동 프리앰프만) ----------
        pv = QHBoxLayout()
        pv.addWidget(QLabel("EQ 미리 듣기"))
        if music is not None:
            self.picker = MusicPicker(music)
            self.btn_music = self.picker.btn_add
            pv.addWidget(self.picker, 1)
        else:
            self.btn_music = QPushButton("음원 업로드")
            pv.addWidget(self.btn_music)
        self.btn_preview = QPushButton("▶ 재생")
        self.chk_eq_off = QCheckBox("EQ 끄기")
        pv.addWidget(self.btn_preview)
        pv.addWidget(self.chk_eq_off)
        pv.addSpacing(16)
        pv.addWidget(QLabel("듣기:"))
        self.layer_chks = {}
        for key, name in (("device", "기기 보정"), ("pref", "취향"), ("ear", "개인화"), ("balance", "좌우")):
            c = QCheckBox(name)
            c.setChecked(True)
            c.toggled.connect(lambda b, k=key: self._on_layer(k, b))
            pv.addWidget(c)
            self.layer_chks[key] = c
        pv.addStretch(1)
        lay.addLayout(pv)
        self.music_lb = hint(music.label if music else "")
        lay.addWidget(self.music_lb)
        lay.addWidget(hint("EqualizerAPO 로 들을 때와 같은 소리예요 (음량 맞춤 없이 자동 프리앰프만). "
                           "체크를 하나씩 꺼 보면서 어느 단계가 소리를 바꾸는지 비교해 보세요. 듣기에만 적용되고 저장되는 EQ는 그대로예요. "
                           "'취향' = 타겟의 저음·고음(취향 탭 결과 포함), '개인화' = 이어 게인 3.5k·6k·8k·10k·초고역, '좌우' = 좌우 밸런스."))

        split = QSplitter(Qt.Orientation.Vertical)
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        self.plot = FRPlot()
        tl.addWidget(self.plot)
        self.table = FilterTable()
        tl.addWidget(self.table)
        split.addWidget(top)

        bottom = QWidget()
        bl = QVBoxLayout(bottom)
        bl.setContentsMargins(0, 0, 0, 0)
        self.pre_lb = QLabel("")
        bl.addWidget(self.pre_lb)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setStyleSheet("font-family: Consolas, monospace;")
        bl.addWidget(self.text, 1)
        bh = QHBoxLayout()
        self.btn_apo = QPushButton("EqualizerAPO용 txt 저장…")
        self.btn_geq = QPushButton("GraphicEQ txt 저장…")
        self.btn_copy = QPushButton("클립보드에 복사")
        self.btn_phone = QPushButton("📱 폰으로 보내기…")
        self.btn_phone.setToolTip("같은 와이파이의 폰 앱으로 지금 보정값(PEQ·좌우 밸런스·그래프·컨볼루션 IR)을 보내요. QR 로 처음 한 번 페어링.")
        for b in (self.btn_apo, self.btn_geq, self.btn_copy, self.btn_phone):
            bh.addWidget(b)
        bh.addStretch(1)
        bl.addLayout(bh)
        ch_row = QHBoxLayout()
        ch_row.addWidget(QLabel("컨볼루션 WAV:"))
        self.rate_chks = {}
        for fs in CONV_RATES:
            txt = f"{fs / 1000:g}k" + (" (권장)" if fs == CONV_RECOMMENDED else "")
            c = QCheckBox(txt)
            c.setChecked(fs == CONV_RECOMMENDED)
            ch_row.addWidget(c)
            self.rate_chks[fs] = c
        self.btn_conv = QPushButton("WAV 저장…")
        ch_row.addWidget(self.btn_conv)
        ch_row.addStretch(1)
        bl.addLayout(ch_row)
        bl.addWidget(hint("EqualizerAPO: 저장한 txt를 EqualizerAPO\\config 폴더에 넣고 Configuration Editor에서 "
                          "'Include'로 불러오거나, config.txt 내용을 이걸로 바꾸면 돼요. Peace에서도 'Load'로 불러올 수 있어요."))
        bl.addWidget(hint("컨볼루션 WAV: PEQ 를 못 읽는 재생기(foobar2000 Convolver, Roon, HQPlayer, JamesDSP 등)용. "
                          "txt 와 같은 소리이고 좌우 밸런스·프리앰프까지 들어가요. 재생 샘플레이트와 같은 파일을 쓰세요 "
                          "(다르면 보정 주파수가 어긋나요). 잘 모르겠으면 48k."))
        split.addWidget(bottom)
        lay.addWidget(split, 1)

        self.name_ed.textChanged.connect(lambda t: setattr(self.state, "profile_name", t.strip() or "새 프로필"))
        self.btn_save.clicked.connect(self._save_profile)
        self.btn_apo.clicked.connect(self._save_apo)
        self.btn_geq.clicked.connect(self._save_geq)
        self.btn_conv.clicked.connect(self._save_conv)
        self.btn_phone.clicked.connect(self._send_phone)
        self.btn_copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self._apo_text()))
        if music is None:
            self.btn_music.clicked.connect(self._open_music)
        self.btn_preview.clicked.connect(self._toggle_preview)
        self.chk_eq_off.toggled.connect(lambda _: self._apply_preview())
        if self.pb is not None:
            self.pb.listeners.append(self._on_owner)
        if self.music is not None:
            self.music.listeners.append(self._on_music)
        state.subscribe(self.refresh)
        self.refresh("all")

    def _apo_text(self) -> str:
        return equalizer_apo_text(self.state.all_filters(), self.state.profile_name, channels=self.state.channel_eq())

    # ---------- 미리 듣기 ----------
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
        if self.chk_eq_off.isChecked():
            sos, ch = np.zeros((0, 6)), None
        else:
            sos = self.state.sos(layers=self.state.listen_layers)
            ch = self.state.channel_sos(layers=self.state.listen_layers)
        self.pb.play_chain(self, sos, match=False, ch=ch)

    def _on_owner(self, owner):
        self.btn_preview.setText("■ 정지" if owner is self else "▶ 재생")

    def _on_layer(self, key: str, on: bool):
        self.state.listen_layers[key] = on
        self.state.notify("layers")

    def refresh(self, what="all"):
        st = self.state
        if what in ("pref_live", "tilt", "fit", "ear", "layers", "target", "all", "balance"):
            self._preview_timer.start()          # 미리 듣는 중이면 바뀐 EQ 로
        if what == "all" and self.name_ed.text() != st.profile_name:
            self.name_ed.blockSignals(True)
            self.name_ed.setText(st.profile_name)
            self.name_ed.blockSignals(False)
        if what == "all":
            # 새 프로필 등으로 상태가 초기화되면 듣기 레이어 체크도 맞춰 줌
            for k, c in self.layer_chks.items():
                if c.isChecked() != st.listen_layers.get(k, True):
                    c.blockSignals(True)
                    c.setChecked(st.listen_layers.get(k, True))
                    c.blockSignals(False)
        flt = st.all_filters()
        self.table.set_filters(flt)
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

    def _save_apo(self):
        self._save_to(" ParametricEQ.txt", self._apo_text())

    def _save_geq(self):
        has_bal = self.state.channel_eq() is not None
        self._save_to(" GraphicEQ.txt", graphic_eq_text(self.state.all_filters(), has_balance=has_bal))
        if has_bal:
            QMessageBox.information(self, "GraphicEQ", "GraphicEQ 형식은 좌우를 따로 못 담아서 좌우 밸런스는 빠졌어요. "
                                                       "좌우까지 쓰려면 EqualizerAPO용 txt 를 쓰세요.")

    def _send_phone(self):
        if not self.state.all_filters() and not self.state.balance:
            QMessageBox.information(self, "폰으로 보내기", "보낼 보정값이 없어요. 기기 보정 탭에서 먼저 AutoEQ 를 해 주세요.")
            return
        from .phone_dialog import PhoneDialog
        dlg = PhoneDialog(self, self.state)
        dlg.exec()

    def selected_rates(self) -> list[int]:
        return [fs for fs, c in self.rate_chks.items() if c.isChecked()]

    def _save_conv(self):
        rates = self.selected_rates()
        if not rates:
            QMessageBox.information(self, "컨볼루션 WAV", "저장할 샘플레이트를 하나 이상 골라 주세요.")
            return
        folder = QFileDialog.getExistingDirectory(self, "WAV 를 저장할 폴더")
        if not folder:
            return
        self.save_conv_to(folder, rates)

    def save_conv_to(self, folder: str, rates: list[int]):
        flt = self.state.all_filters()
        name = self.state.profile_name
        exist = [conv_filename(name, fs) for fs in rates if (Path(folder) / conv_filename(name, fs)).exists()]
        if exist and QMessageBox.question(self, "덮어쓰기", "이미 있는 파일을 덮어쓸까요?\n" + "\n".join(exist)) \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            paths = write_convolution_wavs(folder, name, flt, rates, channels=self.state.channel_eq())
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "저장 실패", str(e))
            return
        warns = [w for fs in rates for w in conv_warnings(flt, fs)]
        msg = "저장했어요.\n" + "\n".join(p.name for p in paths)
        if warns:
            msg += "\n\n⚠ 나이퀴스트 근처라 주파수가 눌린 필터:\n" + "\n".join(warns)
        QMessageBox.information(self, "컨볼루션 WAV", msg)
