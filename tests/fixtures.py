"""테스트용 소리 (자산 파일 대신 즉석에서 만듦). 시드 고정이라 항상 같은 소리."""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SR = 48000


def drum_like(seconds: float = 8.0, seed: int = 1) -> np.ndarray:
    """킥 + 스네어 느낌 노이즈 버스트 (스테레오 float32, 대략 -20dBFS RMS)."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    x = np.zeros(n)
    t = np.arange(int(0.3 * SR)) / SR
    kick = np.sin(2 * np.pi * (50 + 80 * np.exp(-t * 25)) * t) * np.exp(-t * 8)
    snare = rng.standard_normal(len(t)) * np.exp(-t * 20) * 0.5
    for k, pos in enumerate(range(0, n - len(t), SR // 2)):
        x[pos:pos + len(t)] += kick if k % 2 == 0 else snare
    x *= 10 ** (-20 / 20) / np.sqrt(np.mean(x ** 2))
    return np.repeat(x[:, None], 2, axis=1).astype(np.float32)


def hats_like(seconds: float = 8.0, seed: int = 2) -> np.ndarray:
    """고역 노이즈 버스트 (하이햇 느낌, 에너지가 5~12kHz 에 모임)."""
    from scipy.signal import butter, sosfilt
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    x = np.zeros(n)
    t = np.arange(int(0.15 * SR)) / SR
    hp = butter(4, [5000, 12000], btype="band", fs=SR, output="sos")
    for pos in range(0, n - len(t), SR // 4):
        x[pos:pos + len(t)] += sosfilt(hp, rng.standard_normal(len(t))) * np.exp(-t * 30)
    x *= 10 ** (-20 / 20) / np.sqrt(np.mean(x ** 2))
    return np.repeat(x[:, None], 2, axis=1).astype(np.float32)


def write_wav(path: Path, x: np.ndarray, sr: int = SR) -> Path:
    """16bit PCM WAV 로 저장 (업로드 음원 흉내)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    y = np.clip(np.asarray(x, float), -1, 1)
    if y.ndim == 1:
        y = y[:, None]
    with wave.open(str(path), "wb") as w:
        w.setnchannels(y.shape[1])
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((y * 32767).astype("<i2").tobytes())
    return path
