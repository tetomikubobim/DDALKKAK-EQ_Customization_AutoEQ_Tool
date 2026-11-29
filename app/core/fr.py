"""
주파수 응답(FR) 데이터: 파일 읽기, 공통 격자, 스무딩, 레벨 맞춤.
Squiglink / REW txt 형식 (주석 '*', 탭·공백·쉼표 구분, 앞 2열 = Hz, dB).
"""
from __future__ import annotations

import re
from pathlib import Path
import numpy as np

# 공통 격자: 20Hz ~ 20kHz, 1/48 옥타브 (Squiglink 파일과 같은 간격)
POINTS_PER_OCT = 48
GRID = 20.0 * 2 ** (np.arange(0, int(np.ceil(np.log2(20000 / 20) * POINTS_PER_OCT)) + 1) / POINTS_PER_OCT)  # 480점, 끝 20186Hz

_SPLIT = re.compile(r"[\s,;]+")


def read_fr_text(text: str) -> tuple[np.ndarray, np.ndarray]:
    freqs, vals = [], []
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] in "*#/;" or line[0].isalpha():
            continue
        parts = [p for p in _SPLIT.split(line) if p]
        if len(parts) < 2:
            continue
        try:
            fq, db = float(parts[0]), float(parts[1])
        except ValueError:
            continue
        if fq > 0 and np.isfinite(db):
            freqs.append(fq)
            vals.append(db)
    if len(freqs) < 10:
        raise ValueError("주파수/dB 데이터를 찾지 못했어요 (10줄 미만)")
    f = np.asarray(freqs)
    d = np.asarray(vals)
    order = np.argsort(f)
    f, d = f[order], d[order]
    keep = np.concatenate([[True], np.diff(f) > 0])  # 중복 주파수 제거
    return f[keep], d[keep]


def read_fr_file(path: str | Path) -> tuple[np.ndarray, np.ndarray]:
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp949", "latin-1"):
        try:
            return read_fr_text(raw.decode(enc))
        except UnicodeDecodeError:
            continue
    raise ValueError("파일 인코딩을 읽을 수 없어요")


def to_grid(f: np.ndarray, db: np.ndarray, grid: np.ndarray = GRID) -> np.ndarray:
    """로그 주파수 기준 선형 보간. 범위 밖은 끝값 유지."""
    return np.interp(np.log10(grid), np.log10(f), db)


def load_on_grid(path: str | Path) -> np.ndarray:
    f, d = read_fr_file(path)
    return to_grid(f, d)


def average_channels(curves: list[np.ndarray]) -> np.ndarray:
    """L/R 평균 (dB 평균). 채널 편차가 큰 고역에서도 무난."""
    return np.mean(np.vstack(curves), axis=0)


def _box_smooth(y: np.ndarray, half: int) -> np.ndarray:
    if half <= 0:
        return y.copy()
    pad = np.pad(y, half, mode="edge")
    k = np.ones(2 * half + 1) / (2 * half + 1)
    return np.convolve(pad, k, mode="valid")


def smooth(y: np.ndarray, frac: float, grid: np.ndarray = GRID) -> np.ndarray:
    """1/frac 옥타브 스무딩 (격자가 로그 등간격이라 이동평균으로 충분)."""
    half = int(round(POINTS_PER_OCT / frac / 2))
    return _box_smooth(y, half)


def smooth_variable(y: np.ndarray, grid: np.ndarray = GRID,
                    low_frac: float = 6, high_frac: float = 3,
                    x0: float = 6000, x1: float = 10000) -> np.ndarray:
    """8k 부근 아래는 1/6, 위는 1/3 옥타브. 6k~10k 구간은 부드럽게 섞음."""
    a = smooth(y, low_frac, grid)
    b = smooth(y, high_frac, grid)
    t = np.clip((np.log10(grid) - np.log10(x0)) / (np.log10(x1) - np.log10(x0)), 0, 1)
    return a * (1 - t) + b * t


def band_mean(y: np.ndarray, lo: float, hi: float, grid: np.ndarray = GRID) -> float:
    m = (grid >= lo) & (grid <= hi)
    return float(np.mean(y[m]))


def align_to(measure: np.ndarray, target: np.ndarray, lo: float = 300, hi: float = 3000,
             grid: np.ndarray = GRID) -> np.ndarray:
    """측정치를 타겟과 같은 레벨로 (300Hz~3kHz 평균 일치)."""
    return measure + (band_mean(target, lo, hi, grid) - band_mean(measure, lo, hi, grid))


def normalize_at(y: np.ndarray, freq: float = 1000, grid: np.ndarray = GRID) -> np.ndarray:
    return y - float(np.interp(np.log10(freq), np.log10(grid), y))
