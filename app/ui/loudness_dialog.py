"""
라우드니스 보정 맞추기: 핑크 노이즈를 틀고 소음계로 잰 음압을 적으면 '기준 볼륨 · 기준 음압'을 정함.
창이 열려 있는 동안 보정 자체는 꺼 둠 (부르는 쪽 ProcessorWindow.calibrate_loudness 가).
"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QDialog, QLabel, QPushButton, QVBoxLayout

from ..core import audio_devices
from . import theme
from .block_editors import PHON_MAX, PHON_MIN, LoudnessEditor, _spin
from .common import button_row, hint, muted_label, status_label
from .theme import role

NOISE_RMS_DB = -17.0                      # 채널마다. 양쪽이면 스트리밍 음악 평균(-14 LUFS)과 비슷한 크기
SIDES = (("양쪽", (1.0, 1.0)), ("왼쪽만", (1.0, 0.0)), ("오른쪽만", (0.0, 1.0)))


def pink_noise(fs: int, seconds: float = 8.0, rms_db: float = NOISE_RMS_DB, seed: int = 7) -> np.ndarray:
    """(n, 2) 좌우가 서로 다른 핑크 노이즈, 20 Hz~20 kHz. 이어서 반복해도 끊기지 않음 (주기 신호)."""
    n = int(fs * seconds)
    f = np.fft.rfftfreq(n, 1 / fs)
    amp = np.where((f >= 20) & (f <= min(20000, fs * 0.45)), 1 / np.sqrt(np.maximum(f, 1.0)), 0.0)
    rng = np.random.default_rng(seed)
    out = np.stack([np.fft.irfft(amp * np.exp(2j * np.pi * rng.random(len(f))), n) for _ in range(2)], 1)
    out *= 10 ** (rms_db / 20) / np.sqrt(np.mean(out ** 2, axis=0))
    return np.clip(out, -1, 1).astype(np.float32)


def reference_from(volume_db: float, spl_db: float) -> tuple[float, float]:
    """볼륨 volume_db 에서 소음계가 spl_db → (기준 볼륨, 기준 음압). 다룰 수 있는 음압 밖이면 볼륨 쪽을 그만큼 옮김."""
    phon = min(PHON_MAX, max(PHON_MIN, float(spl_db)))
    return round(volume_db + phon - spl_db, 1), phon


class NoisePlayer:
    """장치 하나에 핑크 노이즈를 되풀이 (0.5 초 동안 서서히 커짐)."""

    def __init__(self):
        self._stream = None
        self.gains = (1.0, 1.0)

    @staticmethod
    def find_output(name: str) -> int | None:
        """이름에 name 이 든 출력 (DirectSound 먼저 — 샘플레이트를 알아서 맞춤). 없으면 None = 기본 출력."""
        import sounddevice as sd
        apis = sd.query_hostapis()
        hit = {}
        for i, d in enumerate(sd.query_devices()):
            if name and d["max_output_channels"] >= 2 and name.lower() in d["name"].lower():
                hit.setdefault(apis[d["hostapi"]]["name"], i)
        return hit.get("Windows DirectSound", hit.get("Windows WASAPI"))

    @property
    def playing(self) -> bool:
        return self._stream is not None

    def start(self, device: int | None):
        import sounddevice as sd
        self.stop()
        fs = int(sd.query_devices(device, "output")["default_samplerate"])
        x = pink_noise(fs)
        pos = [0]

        def cb(out, frames, _t, _s):
            i = (pos[0] + np.arange(frames)) % len(x)
            fade = np.minimum(1.0, (pos[0] + np.arange(frames)) / (0.5 * fs))[:, None]
            out[:] = x[i] * np.asarray(self.gains, np.float32) * fade.astype(np.float32)
            pos[0] += frames
        audio_devices.hold(self)
        try:
            st = sd.OutputStream(samplerate=fs, channels=2, dtype="float32", device=device, callback=cb)
            st.start()
        except BaseException:
            audio_devices.release(self)
            raise
        self._stream = st

    def stop(self):
        st, self._stream = self._stream, None
        if st is not None:
            try:
                st.stop()
                st.close()
            finally:
                audio_devices.release(self)


class LoudnessCalDialog(QDialog):
    def __init__(self, parent, device: str, device_name: str):
        """device: Windows 볼륨을 볼 장치 ("" = 기본 출력) · device_name: 소리를 낼 장치 이름."""
        super().__init__(parent)
        self.setWindowTitle("라우드니스 보정 — 소음계로 맞추기")
        self.setMinimumWidth(560)
        self.device, self.device_name = device, device_name
        self.player = NoisePlayer()
        self.result_ref: tuple[float, float] | None = None       # (기준 볼륨, 기준 음압)
        lay = QVBoxLayout(self)
        lay.setSpacing(theme.SP2)
        lay.addWidget(hint("창이 열려 있는 동안 라우드니스 보정은 꺼 둬요."))
        lay.addWidget(QLabel("1. 듣는 자리에 소음계를 두고 노이즈를 트세요. 볼륨을 먼저 낮춰 두는 게 안전해요."))
        self.side_cb = QComboBox()
        for n, g in SIDES:
            self.side_cb.addItem(n, g)
        self.btn_play = QPushButton("▶ 핑크 노이즈")
        role(self.btn_play, "soft")
        lay.addLayout(button_row(theme.SP3, self.btn_play, muted_label("스피커"), self.side_cb, None))
        lay.addWidget(QLabel("2. 평소 크게 듣는 만큼 Windows 볼륨을 올리세요."))
        self.vol_lb = QLabel("")
        self.vol_lb.setStyleSheet("font-weight: 700;")
        lay.addLayout(button_row(theme.SP3, self.vol_lb, None))
        lay.addWidget(QLabel("3. 소음계에 나온 값을 적고 '맞추기'를 누르세요."))
        self.spl = _spin(40, 110, 1, 1, " dB", 96)
        self.spl.setValue(75)
        lay.addLayout(button_row(theme.SP3, muted_label("소음계"), self.spl, None))
        lay.addWidget(hint("맞춘 뒤에는 소리 크기를 Windows 볼륨으로만 조절하세요 — 앰프 · DAC 노브를 돌리면 기준이 어긋나요. "
                           "헤드폰 · 이어폰은 소음계로 재기 어려우니 맞추지 말고 75 dB 그대로 쓰세요."))
        self.err_lb = status_label(theme.RED, bold=False)
        lay.addWidget(self.err_lb)
        self.btn_ok = QPushButton("맞추기")
        role(self.btn_ok, "primary")
        cancel = QPushButton("취소")
        lay.addLayout(button_row(None, cancel, self.btn_ok))
        self.btn_play.clicked.connect(lambda: self.toggle_noise())
        self.side_cb.currentIndexChanged.connect(lambda _i: self._set_side())
        self.btn_ok.clicked.connect(lambda: self.take())
        cancel.clicked.connect(self.reject)
        self._timer = QTimer(self)
        self._timer.setInterval(300)
        self._timer.timeout.connect(lambda: self.show_volume())
        self._timer.start()
        self.show_volume()

    def show_volume(self):
        v = LoudnessEditor.read_volume(self.device)
        self.btn_ok.setEnabled(v is not None)
        self.vol_lb.setText("Windows 볼륨을 읽지 못했어요" if v is None else f"지금 볼륨 {v:.1f} dB")

    def _set_side(self):
        self.player.gains = self.side_cb.currentData()

    def toggle_noise(self):
        self.err_lb.setText("")
        if self.player.playing:
            self.player.stop()
        else:
            self._set_side()
            try:
                dev = self.player.find_output(self.device_name) if self.device_name else None
                if self.device_name and dev is None:
                    self.err_lb.setText(f"'{self.device_name}' 에 소리를 낼 수 없어요. Windows 기본 출력으로 바꾸고 다시 해 보세요.")
                    return
                self.player.start(dev)
            except Exception as e:  # noqa: BLE001 — 장치가 쓰는 중 · 드라이버 오류
                self.err_lb.setText(f"노이즈를 못 틀었어요: {e}")
        self.btn_play.setText("■ 멈추기" if self.player.playing else "▶ 핑크 노이즈")

    def take(self):
        v = LoudnessEditor.read_volume(self.device)
        if v is None:
            return
        self.result_ref = reference_from(v, self.spl.value())
        self.accept()

    def done(self, r):
        self._timer.stop()
        self.player.stop()
        super().done(r)
