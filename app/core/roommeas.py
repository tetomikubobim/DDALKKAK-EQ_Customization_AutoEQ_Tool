"""
스피커 방 측정: 로그 스윕 → 임펄스 응답 (스피커마다, 마이크 위치마다).

- 스윕: 지수(로그) 사인 스윕 (Farina), 앞뒤 짧은 페이드. 스피커를 차례로 한 스트림 안에서 재생하므로
  스피커 사이 상대 시간(도착 시각 차)이 그대로 남음 → 지연 맞추기에 씀.
- 역산: 정규화한 스펙트럼 나누기 (스윕 대역 밖은 크게 눌러 잡음이 안 커지게). 고조파 왜곡은 음의 시간 쪽
  (원형 버퍼 끝)으로 가므로 앞쪽만 잘라 쓰면 빠짐.
- 마이크 보정 파일: "주파수 dB" 줄들 (UMIK 식 머리 줄은 건너뜀). 응답에서 빼서 씀.
- 주파수 응답: 주파수마다 창 길이를 바꾸는 FDW (저역은 길게 = 방 모드 포함, 고역은 짧게 = 반사 제외).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .fr import GRID


# ---------- 스윕 ----------
@dataclass
class Sweep:
    fs: int = 48000
    f1: float = 10.0
    f2: float = 23000.0
    seconds: float = 4.0
    level_db: float = -12.0            # 디지털 최대 대비
    fade_s: float = 0.05

    def signal(self) -> np.ndarray:
        n = int(self.seconds * self.fs)
        t = np.arange(n) / self.fs
        w1, w2 = 2 * np.pi * self.f1, 2 * np.pi * min(self.f2, 0.48 * self.fs)
        k = self.seconds / np.log(w2 / w1)
        x = np.sin(w1 * k * (np.exp(t / k) - 1.0))
        m = max(1, int(self.fade_s * self.fs))
        fade = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, m))
        x[:m] *= fade
        me = max(1, m // 4)                                       # 끝은 짧게 (고역 끝을 덜 깎게)
        x[-me:] *= 0.5 + 0.5 * np.cos(np.linspace(0, np.pi, me))
        return (x * 10 ** (self.level_db / 20)).astype(np.float64)


def deconvolve(recorded: np.ndarray, sweep: np.ndarray, fs: int, f1: float, f2: float, ir_len: int) -> np.ndarray:
    """녹음 / 스윕 → 임펄스 응답 (앞 ir_len 샘플). 대역 밖은 정규화로 눌러 둠."""
    n = 1 << int(np.ceil(np.log2(len(recorded) + len(sweep))))
    X = np.fft.rfft(sweep, n)
    Y = np.fft.rfft(recorded, n)
    f = np.fft.rfftfreq(n, 1 / fs)
    pk = np.max(np.abs(X)) ** 2
    lo, hi = f1, min(f2, 0.48 * fs)
    inband = (f >= lo) & (f <= hi)
    eps = np.where(inband, 1e-6, 1.0) * pk                       # 대역 밖: 거의 0 으로
    # 대역 끝만 부드럽게 (끝에서 ×1.2 안쪽까지) — 쓰는 대역(20 Hz ~ 20 kHz)은 건드리지 않음
    edge = np.clip(np.minimum(np.log2(np.maximum(f, 1e-9) / lo), np.log2(hi / np.maximum(f, 1e-9))) / np.log2(1.2), 0, 1)
    H = Y * np.conj(X) / (np.abs(X) ** 2 + eps) * (0.5 - 0.5 * np.cos(np.pi * edge))
    h = np.fft.irfft(H, n)
    return h[:ir_len].copy()


# ---------- 마이크 보정 ----------
def read_mic_cal(path: str | Path) -> tuple[np.ndarray, np.ndarray]:
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-16", "cp949", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    fs_, db_ = [], []
    for ln in text.splitlines():
        parts = [p for p in ln.replace(",", " ").replace(";", " ").replace("\t", " ").split() if p]
        if len(parts) < 2:
            continue
        try:
            fr_, d_ = float(parts[0]), float(parts[1])
        except ValueError:
            continue                                   # 머리 줄 ("Sens Factor …" 등)
        if fr_ > 0:
            fs_.append(fr_)
            db_.append(d_)
    if len(fs_) < 2:
        raise ValueError("마이크 보정 파일에서 '주파수 dB' 줄을 찾지 못했어요")
    order = np.argsort(fs_)
    return np.asarray(fs_)[order], np.asarray(db_)[order]


# ---------- 응답 ----------
def first_arrival(ir: np.ndarray, rel_db: float = -20.0) -> int:
    """직접음 도착: 최대치의 -20 dB 를 처음 넘는 곳 (조금 앞). 피크보다 안정적."""
    a = np.abs(ir)
    pk = a.max()
    if pk <= 0:
        return 0
    idx = int(np.argmax(a >= pk * 10 ** (rel_db / 20)))
    return max(0, idx - 4)


def fdw_response(ir: np.ndarray, fs: int, grid: np.ndarray = GRID, cycles: float = 15.0,
                 min_ms: float = 3.0, max_ms: float = 500.0, start: int | None = None) -> np.ndarray:
    """주파수마다 창 길이 = cycles / f (min_ms ~ max_ms). dB, grid 위."""
    s = first_arrival(ir) if start is None else start
    pre = min(s, int(0.001 * fs))                                 # 직접음 앞 1 ms 도 포함
    x = ir[s - pre:]
    lengths = np.unique(np.clip(np.geomspace(min_ms, max_ms, 24) / 1000 * fs, 32, len(x)).astype(int))
    out = np.empty(len(grid))
    resp = []
    for L in lengths:
        w = np.ones(L)
        tail = max(1, L // 4)
        w[-tail:] = 0.5 + 0.5 * np.cos(np.linspace(0, np.pi, tail))
        seg = x[:L] * w
        n = 1 << int(np.ceil(np.log2(max(L, 8192))))
        H = np.abs(np.fft.rfft(seg, n))
        f = np.fft.rfftfreq(n, 1 / fs)
        resp.append(np.interp(grid, f, 20 * np.log10(H + 1e-12)))
    want = cycles / grid * fs                                     # 주파수마다 원하는 창 길이 (샘플)
    for i, wl in enumerate(want):
        k = int(np.clip(np.searchsorted(lengths, wl), 0, len(lengths) - 1))
        out[i] = resp[k][i]
    return out


def apply_mic_cal(db: np.ndarray, cal: tuple[np.ndarray, np.ndarray] | None, grid: np.ndarray = GRID) -> np.ndarray:
    if cal is None:
        return db
    f, c = cal
    return db - np.interp(np.log(grid), np.log(f), c)


# ---------- 측정 묶음 ----------
@dataclass
class RoomMeasurement:
    fs: int
    speakers: list[str]                                  # 채널 이름 (L, R, C, …)
    irs: list[list[np.ndarray]] = field(default_factory=list)   # [위치][스피커] → IR
    mic_cal: tuple[np.ndarray, np.ndarray] | None = None
    note: str = ""

    @property
    def positions(self) -> int:
        return len(self.irs)

    def responses(self, k: int, grid: np.ndarray = GRID) -> list[np.ndarray]:
        """스피커 k 의 위치별 응답 (dB, 마이크 보정 반영)."""
        return [apply_mic_cal(fdw_response(p[k], self.fs, grid), self.mic_cal, grid) for p in self.irs]

    def resampled(self, fs: int) -> "RoomMeasurement":
        """다른 샘플레이트로 (장치 레이트마다 보정 필터를 따로 만들 때)."""
        from math import gcd
        from scipy.signal import resample_poly
        g = gcd(int(fs), int(self.fs))
        up, down = int(fs) // g, int(self.fs) // g
        irs = [[resample_poly(ir, up, down) for ir in row] for row in self.irs]
        return RoomMeasurement(int(fs), list(self.speakers), irs, self.mic_cal, self.note)

    def save(self, path: str | Path):
        path = Path(path)
        arrays = {f"ir_{p}_{k}": ir for p, row in enumerate(self.irs) for k, ir in enumerate(row)}
        if self.mic_cal is not None:
            arrays["cal_f"], arrays["cal_db"] = self.mic_cal
        meta = json.dumps({"fs": self.fs, "speakers": self.speakers, "positions": self.positions, "note": self.note})
        np.savez_compressed(path, meta=np.frombuffer(meta.encode("utf-8"), dtype=np.uint8), **arrays)

    @staticmethod
    def load(path: str | Path) -> "RoomMeasurement":
        z = np.load(Path(path), allow_pickle=False)
        meta = json.loads(bytes(z["meta"]).decode("utf-8"))
        m = RoomMeasurement(int(meta["fs"]), list(meta["speakers"]), note=meta.get("note", ""))
        for p in range(int(meta["positions"])):
            m.irs.append([z[f"ir_{p}_{k}"] for k in range(len(m.speakers))])
        if "cal_f" in z:
            m.mic_cal = (z["cal_f"], z["cal_db"])
        return m


# ---------- 실제 재생·녹음 ----------
def plan_playback(sweep: np.ndarray, out_channels: int, speakers: list[int], fs: int,
                  gap_s: float = 1.2, lead_s: float = 0.5) -> tuple[np.ndarray, list[int]]:
    """스피커마다 차례로 스윕 (사이 gap 은 방 울림이 잦아들 시간). (재생 배열, 스윕 시작 위치들)."""
    lead, gap = int(lead_s * fs), int(gap_s * fs)
    starts, pos = [], lead
    for _ in speakers:
        starts.append(pos)
        pos += len(sweep) + gap
    play = np.zeros((pos, out_channels), dtype=np.float32)
    for st, ch in zip(starts, speakers):
        play[st:st + len(sweep), ch] = sweep
    return play, starts


def split_irs(rec: np.ndarray, sweep: Sweep, starts: list[int], ir_len: int) -> list[np.ndarray]:
    """녹음 (마이크 1채널) 을 스피커별 IR 로. 모두 같은 '스윕 시작' 기준 시간이라 서로 지연을 비교할 수 있음."""
    x = sweep.signal()
    seg_len = len(x) + ir_len
    out = []
    for st in starts:
        seg = rec[st:st + seg_len]
        if len(seg) < seg_len:
            seg = np.pad(seg, (0, seg_len - len(seg)))
        out.append(deconvolve(seg, x, sweep.fs, sweep.f1, sweep.f2, ir_len))
    return out


def measure_position(out_device, in_device, out_channels: int, speakers: list[int], sweep: Sweep,
                     in_channel: int = 0, ir_seconds: float = 1.0, gap_s: float = 1.2) -> list[np.ndarray]:
    """한 마이크 위치에서 스피커들을 차례로 재봄 (sounddevice). 스피커별 IR."""
    import sounddevice as sd
    x = sweep.signal()
    play, starts = plan_playback(x, out_channels, speakers, sweep.fs, gap_s=max(gap_s, ir_seconds))
    from . import audio_devices
    audio_devices.hold(sweep)
    try:
        rec = sd.playrec(play, sweep.fs, input_mapping=[in_channel + 1], device=(in_device, out_device),
                         dtype="float32", blocking=True)[:, 0].astype(np.float64)
    finally:
        audio_devices.release(sweep)
    peak = float(np.max(np.abs(rec)))
    if peak >= 0.99:
        raise RuntimeError("마이크 입력이 너무 커서 잘렸어요 (클리핑). 스윕 음량이나 마이크 입력을 낮춰 주세요.")
    if peak < 1e-4:
        raise RuntimeError("마이크로 들어온 소리가 거의 없어요. 장치·채널·음량을 확인해 주세요.")
    return split_irs(rec, sweep, starts, int(ir_seconds * sweep.fs))


def snr_db(ir: np.ndarray, fs: int) -> float:
    """직접음 근처 에너지 vs IR 끝 1/4 의 잡음 바닥 (대략)."""
    s = first_arrival(ir)
    head = ir[s:s + int(0.01 * fs)]
    tail = ir[-len(ir) // 4:]
    return float(10 * np.log10((np.mean(head ** 2) + 1e-30) / (np.mean(tail ** 2) + 1e-30)))
