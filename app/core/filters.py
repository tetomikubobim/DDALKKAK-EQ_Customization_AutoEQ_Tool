"""
바이쿼드 필터 (RBJ Audio EQ Cookbook).
EqualizerAPO의 PK / LSC / HSC 와 같은 정의를 쓴다.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
import numpy as np

FS_DEFAULT = 48000


@dataclass
class Biquad:
    kind: str          # "PK" | "LSC" | "HSC"
    fc: float          # Hz
    gain: float        # dB
    q: float
    label: str = ""    # 어떤 단계에서 만든 필터인지 (UI 표시용)
    enabled: bool = True

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "Biquad":
        return Biquad(d["kind"], float(d["fc"]), float(d["gain"]), float(d["q"]), d.get("label", ""),
                      bool(d.get("enabled", True)))

    @property
    def active(self) -> bool:
        return self.enabled and abs(self.gain) >= 1e-6

    def coeffs(self, fs: int = FS_DEFAULT) -> tuple[np.ndarray, np.ndarray]:
        """정규화된 (b, a). a[0] == 1"""
        A = 10 ** (self.gain / 40)
        w0 = 2 * np.pi * min(self.fc, fs * 0.49) / fs
        cw, sw = np.cos(w0), np.sin(w0)
        alpha = sw / (2 * self.q)
        if self.kind == "PK":
            b = [1 + alpha * A, -2 * cw, 1 - alpha * A]
            a = [1 + alpha / A, -2 * cw, 1 - alpha / A]
        elif self.kind == "LSC":
            s = 2 * np.sqrt(A) * alpha
            b = [A * ((A + 1) - (A - 1) * cw + s), 2 * A * ((A - 1) - (A + 1) * cw), A * ((A + 1) - (A - 1) * cw - s)]
            a = [(A + 1) + (A - 1) * cw + s, -2 * ((A - 1) + (A + 1) * cw), (A + 1) + (A - 1) * cw - s]
        elif self.kind == "HSC":
            s = 2 * np.sqrt(A) * alpha
            b = [A * ((A + 1) + (A - 1) * cw + s), -2 * A * ((A - 1) + (A + 1) * cw), A * ((A + 1) + (A - 1) * cw - s)]
            a = [(A + 1) - (A - 1) * cw + s, 2 * ((A - 1) - (A + 1) * cw), (A + 1) - (A - 1) * cw - s]
        else:
            raise ValueError(f"알 수 없는 필터 종류: {self.kind}")
        b = np.asarray(b, float) / a[0]
        a = np.asarray(a, float) / a[0]
        return b, a

    def response_db(self, f: np.ndarray, fs: int = FS_DEFAULT) -> np.ndarray:
        if abs(self.gain) < 1e-9:
            return np.zeros_like(f, dtype=float)
        b, a = self.coeffs(fs)
        z = np.exp(-1j * 2 * np.pi * np.asarray(f) / fs)
        h = (b[0] + b[1] * z + b[2] * z * z) / (a[0] + a[1] * z + a[2] * z * z)
        return 20 * np.log10(np.abs(h) + 1e-30)


def chain_response_db(filters: list[Biquad], f: np.ndarray, fs: int = FS_DEFAULT) -> np.ndarray:
    out = np.zeros_like(np.asarray(f), dtype=float)
    for flt in filters:
        if flt.active:
            out += flt.response_db(f, fs)
    return out


def chain_sos(filters: list[Biquad], fs: int = FS_DEFAULT) -> np.ndarray:
    """scipy.signal.sosfilt 용 (n, 6) 배열. 0dB 필터는 건너뜀."""
    rows = []
    for flt in filters:
        if not flt.active:
            continue
        b, a = flt.coeffs(fs)
        rows.append(np.concatenate([b, a]))
    if not rows:
        return np.zeros((0, 6))
    return np.vstack(rows)


# 프리앰프 계산 범위: 10Hz ~ 22kHz, 1/48 옥타브. 저음 셸프는 20Hz 아래에서도 계속 올라가서
# 20Hz 부터만 보면 모자람 (EqualizerAPO 는 그 아래까지 보고 클리핑 경고를 띄움)
PREAMP_GRID = 10.0 * 2 ** (np.arange(0, int(np.ceil(np.log2(22000 / 10) * 48)) + 1) / 48)


def max_boost_db(filters: list[Biquad], f: np.ndarray | None = None) -> float:
    """체인의 최대 부스트 (dB, 0 이상)."""
    if not filters:
        return 0.0
    return max(0.0, float(np.max(chain_response_db(filters, PREAMP_GRID if f is None else f))))


def preamp_for(filters: list[Biquad], f: np.ndarray | None = None, margin_db: float = 0.0) -> float:
    """클리핑 방지 프리앰프(dB, 0 이하). 0.1dB 단위로 '내림' (반올림하면 0dB 위로 살짝 넘을 수 있음)."""
    peak = max_boost_db(filters, f)
    if peak + margin_db <= 0:
        return 0.0
    return -float(np.ceil((peak + margin_db) * 10 - 1e-9) / 10)
