"""방 보정(유사 디락) 블록: 방 측정 + 보정 설정. 측정은 엔진 설정 폴더의 speaker\\measurement.npz 하나를 같이 씀."""
from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QPushButton, QCheckBox, QComboBox, QDoubleSpinBox, QSpinBox,
                               QFileDialog, QMessageBox)

from ..core import speaker
from ..core.fr import GRID
from .common import Card, hint, status_label, button_row, muted_label, toast, FRPlot
from . import theme
from .theme import role

CORRECTIONS = (("single", "유사 디락 (스피커마다)"), ("art", "유사 디락 ART (저역을 모든 스피커가 함께)"))
SPEAKER_COLORS = ("#DD4B5C", "#0062C4")


class RoomDialog(QDialog):
    def __init__(self, params: dict, folder: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("방 보정 (유사 디락)")
        self.resize(980, 820)
        self.params = dict(params)
        self.folder = Path(folder)
        self.meas = speaker.load_measurement(self.folder)
        self.mic_cal = self.meas.mic_cal if self.meas is not None else None
        self._job = None
        lay = QVBoxLayout(self)

        ms = Card("방 측정", "듣는 자리에 마이크를 두고 '이 자리 측정' — 자리를 조금씩 옮겨 3~5번 재면 좋아요.",
                  help_text="스윕(낮은 음 → 높은 음)이 왼쪽·오른쪽 스피커에서 차례로 나와요. 첫 번째 자리(가운데)는 "
                            "두 배로 쳐요. 마이크가 너무 크게 받아 잘리면 알려 줘요.\n\n"
                            "마이크 보정 파일: miniDSP UMIK·Dayton 등의 '주파수 dB' 텍스트 파일.\n\n"
                            "재는 동안은 EQ 를 꺼 두는 게 좋아요 (보정이 걸린 소리를 재면 안 돼요).")
        self.out_cb = QComboBox()
        self.in_cb = QComboBox()
        self.in_ch = QSpinBox()
        self.in_ch.setRange(1, 32)
        ms.body.addLayout(button_row(muted_label("재생"), self.out_cb, muted_label("마이크"), self.in_cb,
                                     muted_label("채널"), self.in_ch))
        self.btn_cal = QPushButton("마이크 보정 파일…")
        self.cal_lb = muted_label("보정 파일 없음")
        self.btn_measure = QPushButton("이 자리 측정")
        role(self.btn_measure, "primary")
        self.btn_clear = QPushButton("측정 지우기")
        role(self.btn_clear, "ghost")
        ms.body.addLayout(button_row(self.btn_measure, self.btn_clear, self.btn_cal, self.cal_lb))
        self.meas_lb = status_label(theme.TEXT2, bold=False)
        ms.body.addWidget(self.meas_lb)
        self.err_lb = status_label(theme.RED, bold=False)
        ms.body.addWidget(self.err_lb)
        self.plot = FRPlot(y_range=(-30, 15))
        self.plot.setMinimumHeight(220)
        ms.body.addWidget(self.plot)
        lay.addWidget(ms)

        cr = Card("보정", help_text="최대 부스트: 방의 골(딥)은 올려도 잘 안 채워져서 조금만 올려요. ART 는 3 dB 까지.\n\n"
                                    "위상까지 맞추기: 저역(300 Hz 아래)의 시간 번짐도 줄여요. 지연이 조금 늘어요(43 ms).")
        self.corr_cb = QComboBox()
        for key, name in CORRECTIONS:
            self.corr_cb.addItem(name, key)
        self.chk_phase = QCheckBox("위상까지 맞추기")
        cr.body.addLayout(button_row(self.corr_cb, self.chk_phase))
        self.boost = QDoubleSpinBox()
        self.boost.setRange(0, 12)
        self.boost.setSuffix(" dB")
        self.bass = QDoubleSpinBox()
        self.bass.setRange(-6, 12)
        self.bass.setSuffix(" dB")
        self.tilt = QDoubleSpinBox()
        self.tilt.setRange(-3, 1)
        self.tilt.setSingleStep(0.1)
        self.tilt.setSuffix(" dB/oct")
        cr.body.addLayout(button_row(muted_label("최대 부스트"), self.boost, muted_label("저역"), self.bass,
                                     muted_label("기울기"), self.tilt))
        lay.addWidget(cr)
        lay.addWidget(hint("'확인'을 누르면 적용돼요. 필터를 만드는 데 몇 초 걸려요."))
        self.btn_ok = QPushButton("확인")
        role(self.btn_ok, "primary")
        btn_cancel = QPushButton("취소")
        lay.addLayout(button_row(None, btn_cancel, self.btn_ok))

        p = self.params
        self.corr_cb.setCurrentIndex(max(0, self.corr_cb.findData(p.get("correction", "single"))))
        self.chk_phase.setChecked(bool(p.get("phase", True)))
        self.boost.setValue(float(p.get("max_boost_db", 6)))
        self.bass.setValue(float(p.get("bass_db", 3)))
        self.tilt.setValue(float(p.get("tilt_db", -0.6)))
        self.btn_ok.clicked.connect(self._ok)
        btn_cancel.clicked.connect(self.reject)
        self.btn_measure.clicked.connect(self.measure)
        self.btn_clear.clicked.connect(self.clear_measurement)
        self.btn_cal.clicked.connect(self.pick_cal)
        self.bass.valueChanged.connect(lambda *_: self._show_measurement())
        self.tilt.valueChanged.connect(lambda *_: self._show_measurement())
        self._fill_audio()
        self._show_measurement()
        self._update()

    def result_params(self) -> dict:
        return {"correction": self.corr_cb.currentData(), "phase": self.chk_phase.isChecked(),
                "max_boost_db": self.boost.value(), "bass_db": self.bass.value(), "tilt_db": self.tilt.value()}

    def _ok(self):
        self.params = self.result_params()
        self.accept()

    def _fill_audio(self):
        self.out_cb.clear()
        self.in_cb.clear()
        try:
            from ..core import audio_devices
            audio_devices.refresh()
            import sounddevice as sd
            apis = sd.query_hostapis()
            for i, d in enumerate(sd.query_devices()):
                api = apis[d["hostapi"]]["name"]
                if "WDM-KS" in api:
                    continue
                label = f"{d['name']} ({api})"
                if d["max_output_channels"] >= 2:
                    self.out_cb.addItem(label, i)
                if d["max_input_channels"] >= 1:
                    self.in_cb.addItem(label, i)
        except Exception:  # noqa: BLE001
            pass

    def _update(self):
        busy = self._job is not None
        self.btn_measure.setEnabled(not busy)
        self.btn_ok.setEnabled(not busy)
        self.btn_clear.setEnabled(not busy and self.meas is not None)

    def _show_measurement(self):
        m = self.meas
        if m is None or not m.positions:
            self.meas_lb.setText("아직 측정하지 않았어요.")
            for k in range(2):
                self.plot.set_curve(f"spk{k}", None, SPEAKER_COLORS[k])
            self.plot.set_curve("target", None, theme.TEXT3)
            return
        self.meas_lb.setText(f"측정한 자리 {m.positions}곳 · {m.fs} Hz" + (f" · {m.note}" if m.note else ""))
        from ..core.roomcorr import RoomTarget
        mid = (GRID >= 300) & (GRID <= 3000)
        level = None
        for k, name in enumerate(m.speakers[:2]):
            y = speaker.avg_response_db(m, k)
            if level is None:
                level = float(np.mean(y[mid]))
            self.plot.set_curve(f"spk{k}", y - level, SPEAKER_COLORS[k], name=f"{name} (자리 평균)")
        tgt = RoomTarget(bass_db=self.bass.value(), tilt_db_oct=self.tilt.value()).db(GRID)
        self.plot.set_curve("target", tgt - float(np.mean(tgt[mid])), theme.TEXT3, dash=True, name="목표")

    def _run_bg(self, fn, done):
        box = {}

        def work():
            try:
                box["ok"] = fn()
            except Exception as e:  # noqa: BLE001
                box["err"] = e
        th = threading.Thread(target=work, daemon=True)
        self._job = th
        self._update()
        th.start()

        def poll():
            if th.is_alive():
                QTimer.singleShot(100, poll)
                return
            self._job = None
            self._update()
            done(box.get("ok"), box.get("err"))
        poll.keep = (fn, work)               # 화면 쪽이 계속 붙들고 있게 (스레드가 마지막으로 놓으면 거기서 Qt 객체가 치워짐)
        QTimer.singleShot(100, poll)

    def pick_cal(self):
        fn, _ = QFileDialog.getOpenFileName(self, "마이크 보정 파일", "", "보정 파일 (*.txt *.cal *.frd);;모든 파일 (*)")
        if not fn:
            return
        from ..core.roommeas import read_mic_cal
        try:
            self.mic_cal = read_mic_cal(fn)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "마이크 보정", str(e))
            return
        self.cal_lb.setText(Path(fn).name)
        if self.meas is not None:
            self.meas.mic_cal = self.mic_cal
            self._save_measurement()
            self._show_measurement()

    def measure(self):
        from ..core import roommeas
        out_dev, in_dev = self.out_cb.currentData(), self.in_cb.currentData()
        if out_dev is None or in_dev is None:
            QMessageBox.information(self, "방 측정", "재생 장치와 마이크를 골라 주세요.")
            return
        fs = self.meas.fs if self.meas is not None else 48000
        sw = roommeas.Sweep(fs)
        in_ch = self.in_ch.value() - 1
        self.err_lb.setText("")
        self.meas_lb.setText("측정 중이에요 — 조용히 해 주세요 (10초쯤)")

        def job():
            return roommeas.measure_position(out_dev, in_dev, 2, [0, 1], sw, in_channel=in_ch)

        def done(irs, err):
            if err is not None:
                self.err_lb.setText(f"측정 실패: {err}")
                self._show_measurement()
                return
            if self.meas is None:
                self.meas = roommeas.RoomMeasurement(fs, ["L", "R"], [], self.mic_cal, time.strftime("%Y-%m-%d"))
            self.meas.irs.append(list(irs))
            snr = min(roommeas.snr_db(x, fs) for x in irs)
            self._save_measurement()
            self._show_measurement()
            msg = f"{self.meas.positions}번째 자리 측정 끝 (신호 대 잡음 {snr:.0f} dB)"
            if snr < 30:
                msg += " — 잡음이 많아요. 조용할 때 다시 재 보세요"
            toast(self, msg)
            self._update()
        self._run_bg(job, done)

    def _save_measurement(self):
        sub = self.folder / speaker.SPEAKER_DIR
        try:
            sub.mkdir(parents=True, exist_ok=True)
            self.meas.save(sub / speaker.MEAS_FILE)
        except OSError as e:
            self.err_lb.setText(f"측정을 저장하지 못했어요: {e}")

    def clear_measurement(self):
        if self.meas is None:
            return
        if QMessageBox.question(self, "측정 지우기", "측정한 자리를 모두 지울까요?") != QMessageBox.StandardButton.Yes:
            return
        self.meas = None
        try:
            (self.folder / speaker.SPEAKER_DIR / speaker.MEAS_FILE).unlink()
        except OSError:
            pass
        self._show_measurement()
        self._update()
