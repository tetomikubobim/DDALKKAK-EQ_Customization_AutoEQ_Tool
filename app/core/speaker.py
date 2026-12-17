"""
방 측정 파일 (방 보정 블록이 같이 씀): 엔진 설정 폴더의 speaker\\measurement.npz.
예전 '스피커 모드'(speaker.json · speaker.txt)는 처리 체인(chains.py)으로 옮겨짐.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

SPEAKER_DIR = "speaker"
MEAS_FILE = "measurement.npz"


def load_measurement(folder: Path):
    from .roommeas import RoomMeasurement
    p = Path(folder) / SPEAKER_DIR / MEAS_FILE
    if not p.is_file():
        return None
    try:
        return RoomMeasurement.load(p)
    except Exception:  # noqa: BLE001 — 깨진 파일은 없는 것으로
        return None


def avg_response_db(meas, k: int) -> np.ndarray:
    """스피커 k 의 위치 평균 응답 (GRID, dB) — 그래프용."""
    from .roommeas import fdw_response, apply_mic_cal
    arr = [apply_mic_cal(fdw_response(p[k], meas.fs), meas.mic_cal) for p in meas.irs]
    return 10 * np.log10(np.mean([10 ** (a / 10) for a in arr], axis=0))
