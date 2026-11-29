"""오디오 파일 / 내장 신호 불러오기. 출력은 항상 48kHz float32 스테레오 (n, 2)."""
from __future__ import annotations

from dataclasses import dataclass
from math import gcd
from pathlib import Path
import wave

import numpy as np
from scipy.signal import resample_poly

from ..core import paths

SR = 48000
SUPPORTED_EXT = (".wav", ".flac", ".mp3")
# 재생 음원(내장 믹스·업로드 곡)은 불러올 때 같은 체감 음량으로 맞춤 — 스포티파이 기본 정규화와 같은 -14 LUFS.
# 다만 피크가 이걸 넘으면 거기까지만 올림 (조용한 곡·피크가 튀는 신호). EQ 부스트는 재생할 때 프리앰프가 따로 낮춤
TARGET_LUFS = -14.0
PEAK_CEILING_DB = -1.0


def normalize_loudness(x: np.ndarray) -> tuple[np.ndarray, float]:
    """-14 LUFS 로 (피크 -1dBFS 상한). → (맞춘 신호, 준 게인 dB)."""
    from ..audio.loudness import integrated_lufs
    if not len(x):
        return x, 0.0
    peak = float(np.max(np.abs(x)))
    if peak <= 0:
        return x, 0.0
    g_db = TARGET_LUFS - integrated_lufs(x, SR)
    g_db = min(g_db, PEAK_CEILING_DB - 20 * np.log10(peak))
    return (x * np.float32(10 ** (g_db / 20))).astype(np.float32), float(g_db)


@dataclass
class AudioInfo:
    path: str
    fmt: str
    samplerate: int
    channels: int
    duration: float
    kbps: float | None   # 압축 파일의 평균 비트레이트 추정

    @property
    def is_lossy(self) -> bool:
        return self.fmt.upper() == "MP3"

    def warning(self) -> str:
        if not self.is_lossy:
            return ""
        msg = "MP3는 보통 16kHz 위가 잘려 있어요. 초고역(10k 이상) 판단은 내장 신호로 해 주세요."
        if self.kbps and self.kbps < 160:
            msg += f" 비트레이트가 낮아요(약 {self.kbps:.0f}kbps). 고음 판단이 흐려질 수 있어요."
        return msg


def _to_stereo_48k(x: np.ndarray, sr: int) -> np.ndarray:
    if x.ndim == 1:
        x = x[:, None]
    if x.shape[1] == 1:
        x = np.repeat(x, 2, axis=1)
    elif x.shape[1] > 2:
        x = x[:, :2]
    if sr != SR:
        g = gcd(SR, sr)
        x = resample_poly(x, SR // g, sr // g, axis=0)
    return np.ascontiguousarray(x, dtype=np.float32)


def _read_wav_fallback(path: Path) -> tuple[np.ndarray, int]:
    """soundfile 이 없을 때용 (16/24/32bit PCM wav)."""
    with wave.open(str(path), "rb") as w:
        sr, ch, sw, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        raw = w.readframes(n)
    if sw == 2:
        x = np.frombuffer(raw, "<i2").astype(np.float32) / 32768
    elif sw == 3:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3)
        i = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16))
        i = np.where(i >= 1 << 23, i - (1 << 24), i)
        x = i.astype(np.float32) / (1 << 23)
    elif sw == 4:
        x = np.frombuffer(raw, "<i4").astype(np.float32) / (1 << 31)
    else:
        raise ValueError("지원하지 않는 WAV 형식")
    return x.reshape(-1, ch), sr


def load_audio_file(path: str | Path) -> tuple[np.ndarray, AudioInfo]:
    path = Path(path)
    if path.suffix.lower() not in SUPPORTED_EXT:
        raise ValueError("WAV, FLAC, MP3 파일만 지원해요")
    try:
        import soundfile as sf
        info = sf.info(str(path))
        x, sr = sf.read(str(path), dtype="float32", always_2d=True)
        fmt = info.format
    except ImportError:
        if path.suffix.lower() != ".wav":
            raise RuntimeError("soundfile 라이브러리가 필요해요 (pip install soundfile)")
        x, sr = _read_wav_fallback(path)
        fmt = "WAV"
    dur = len(x) / sr
    kbps = None
    if fmt.upper() == "MP3" and dur > 0:
        kbps = path.stat().st_size * 8 / dur / 1000
    out, _ = normalize_loudness(_to_stereo_48k(x, sr))
    return out, AudioInfo(str(path), fmt, sr, x.shape[1], dur, kbps)


_signal_cache: dict[str, np.ndarray] = {}


def load_signal(name: str) -> np.ndarray:
    if name not in _signal_cache:
        p = paths.assets_dir() / "signals" / f"{name}.wav"
        try:
            import soundfile as sf
            x, sr = sf.read(str(p), dtype="float32", always_2d=True)
        except ImportError:
            x, sr = _read_wav_fallback(p)
        _signal_cache[name], _ = normalize_loudness(_to_stereo_48k(x, sr))
    return _signal_cache[name]


def excerpt(x: np.ndarray, seconds: float = 20.0) -> np.ndarray:
    """음량 계산용 구간: 곡 중간 부분."""
    n = int(seconds * SR)
    if len(x) <= n:
        return x
    start = (len(x) - n) // 2
    return x[start:start + n]
