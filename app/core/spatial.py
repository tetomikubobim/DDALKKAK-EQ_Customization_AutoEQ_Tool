"""
HRTF 크로스피드 (앞 ±30° 스피커, IIR) + 리버브 (FIR).

5128 HRTF 에서 뽑은 모델(assets/spatial/virtual_speakers.json, tools/make_spatial.py 로 만듦):
  center : 두 채널에 먼저 거는 보정 (가운데 소리(L=R)가 켜기 전과 같은 음색·크기로 귀에 오게)
  ipsi   : 같은 쪽 귀 경로 (게인 + 바이쿼드)
  contra : 반대쪽 귀 경로 (지연 + 게인 + 바이쿼드)
왼쪽 귀 = ipsi(center(L)) + contra(center(R)) 지연,  오른쪽 귀 = 거꾸로.

- 전부 바이쿼드 + 정수 샘플 지연이라 폰(재생 캡처 경로)·EqualizerAPO txt 에서 그대로 재현됨 (컨볼루션 불필요)
- HRTF 는 '최소위상 + 지연'으로 바꿔도 구분이 안 된다는 연구가 있어서 크기만 맞추고 위상은 바이쿼드에 맡김
- DF 정규화된 모델이라 헤드폰 EQ(DF 기준 타겟) 앞에 둠: 가상 스피커 → 헤드폰 EQ → 좌우 밸런스
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np
from scipy.signal import sosfilt, sosfreqz

from .filters import Biquad, chain_sos
from . import paths

APO_MIN_VERSION = "1.2"           # Copy 로 가상 채널(XL/XR)을 만드는 기능


@dataclass
class Path_:
    gain_db: float
    filters: list[Biquad]

    def sos(self, fs: int) -> np.ndarray:
        return chain_sos(self.filters, fs)

    def response(self, f: np.ndarray, fs: int = 48000) -> np.ndarray:
        """복소 응답 (게인 포함)."""
        s = self.sos(fs)
        h = np.ones(len(f), complex) if not len(s) else sosfreqz(s, worN=np.asarray(f, float), fs=fs)[1]
        return h * 10 ** (self.gain_db / 20)

    def to_dict(self) -> dict:
        return {"gain_db": self.gain_db,
                "filters": [{"type": b.kind, "fc": b.fc, "gain": b.gain, "q": b.q} for b in self.filters]}


def _path(d: dict | None) -> Path_:
    d = d or {}
    out = []
    for f in d.get("filters", []):              # [종류, fc, 게인, Q] (모델 파일) 또는 {"type", "fc", "gain", "q"} (to_dict)
        k, fc, g, q = (f["type"], f["fc"], f["gain"], f["q"]) if isinstance(f, dict) else f
        out.append(Biquad(k, float(fc), float(g), float(q)))
    return Path_(float(d.get("gain_db", 0.0)), out)


@dataclass
class SpatialModel:
    delay_us: float
    ipsi: Path_
    contra: Path_
    center: Path_ = field(default_factory=lambda: Path_(0.0, []))
    angle: float = 30.0

    @staticmethod
    def from_dict(d: dict) -> "SpatialModel":
        return SpatialModel(float(d["delay_us"]), _path(d.get("ipsi")), _path(d.get("contra")), _path(d.get("center")),
                            float(d.get("angle", 30.0)))

    def delay_samples(self, fs: int) -> int:
        return int(round(self.delay_us * fs / 1e6))

    # ---- 응답 ----
    def center_sum_db(self, f: np.ndarray, fs: int = 48000) -> np.ndarray:
        """가운데 소리(L=R) 가 한쪽 귀에 오는 크기 (center 보정 전) = |ipsi + contra·지연|."""
        f = np.asarray(f, float)
        d = self.delay_samples(fs) / fs
        h = self.ipsi.response(f, fs) + self.contra.response(f, fs) * np.exp(-2j * np.pi * f * d)
        return 20 * np.log10(np.abs(h) + 1e-12)

    def power_sum_db(self, f: np.ndarray, fs: int = 48000) -> np.ndarray:
        """위상을 무시한 합 10·log10(|ipsi|² + |contra|²) — 고역에서 두 귀 신호는 따로 들려서 콤필터 골은 음색으로 안 들림."""
        f = np.asarray(f, float)
        return 10 * np.log10(np.abs(self.ipsi.response(f, fs)) ** 2 + np.abs(self.contra.response(f, fs)) ** 2 + 1e-24)

    def center_db(self, f: np.ndarray, fs: int = 48000) -> np.ndarray:
        return 20 * np.log10(np.abs(self.center.response(np.asarray(f, float), fs)) + 1e-12)

    def gain_curve_db(self, f: np.ndarray, fs: int = 48000) -> np.ndarray:
        """
        주파수별로 출력이 커질 수 있는 정도 (dB): 한쪽만 · L=R(모노) · L=-R(역상) 중 가장 큰 것.
        (|L경로|+|R경로| 는 모든 주파수에서 두 입력이 딱 맞는 위상일 때라 실제 음악엔 거의 없고 몇 dB 과하게 깎음)
        """
        f = np.asarray(f, float)
        c = self.center.response(f, fs)
        a = c * self.ipsi.response(f, fs)
        b = c * self.contra.response(f, fs) * np.exp(-2j * np.pi * f * self.delay_samples(fs) / fs)
        g = np.maximum.reduce([np.abs(a), np.abs(b), np.abs(a + b), np.abs(a - b)])
        return 20 * np.log10(g + 1e-12)

    def headroom_db(self, f: np.ndarray | None = None, fs: int = 48000) -> float:
        """크로스피드가 더할 수 있는 크기 (0 이상). 20Hz ~ 나이퀴스트 가까이(0.48·fs)까지 (EqualizerAPO 피크도 그렇게 봄)."""
        f = np.geomspace(20.0, 0.48 * fs, 800) if f is None else np.asarray(f, float)
        return max(0.0, float(np.max(self.gain_curve_db(f, fs))))

    # ---- 처리 ----
    def headroom_all_db(self) -> float:
        """재생 레이트를 모를 때 (EqualizerAPO txt): 44.1k · 48k · 96k 중 가장 큰 값."""
        return max(self.headroom_db(fs=r) for r in (44100, 48000, 96000))

    def processor(self, fs: int = 48000) -> "SpatialProcessor":
        return SpatialProcessor(self, fs)

    def process(self, x: np.ndarray, fs: int = 48000) -> np.ndarray:
        """오프라인 (IR·테스트용): (N, 2) → (N, 2)."""
        return self.processor(fs).process(np.asarray(x, float))

    # ---- 내보내기 ----
    def to_dict(self) -> dict:
        return {"angle": self.angle, "delay_us": self.delay_us, "ipsi": self.ipsi.to_dict(),
                "contra": self.contra.to_dict(), "center": self.center.to_dict(),
                "headroom_db": round(self.headroom_db(), 2)}

    def apo_lines(self, first_index: int = 1) -> list[str]:
        """EqualizerAPO 블록 (EQ 필터 앞에 둠). Copy 로 가상 채널 XL·XR 을 만들어 반대쪽 경로를 처리."""
        from .export import _filter_line, fmt_num
        out = [f"# Virtual speakers +-{self.angle:g} deg (IIR, from 5128 HRTF) - needs Equalizer APO {APO_MIN_VERSION}+"]
        n = first_index

        def block(p: Path_):
            nonlocal n
            if abs(p.gain_db) >= 0.05:
                out.append(f"Preamp: {fmt_num(p.gain_db)} dB")
            for b in p.filters:
                out.append(_filter_line(n, b))
                n += 1

        out.append("Channel: L R")
        block(self.center)
        out.append("Copy: XL=R XR=L")
        out.append("Channel: XL XR")
        out.append(f"Delay: {self.delay_us / 1000:.3f} ms")
        block(self.contra)
        out.append("Channel: L R")
        block(self.ipsi)
        out.append("Copy: L=L+XL R=R+XR")
        out.append("Channel: all")
        return out


class SpatialProcessor:
    """실시간 블록 처리 (상태 유지). process((F, 2)) → (F, 2)."""

    def __init__(self, model: SpatialModel, fs: int = 48000):
        self.m = model
        self.s_c, self.s_i, self.s_x = model.center.sos(fs), model.ipsi.sos(fs), model.contra.sos(fs)
        self.g_c = 10 ** (model.center.gain_db / 20)
        self.g_i = 10 ** (model.ipsi.gain_db / 20)
        self.g_x = 10 ** (model.contra.gain_db / 20)
        self.z_c = np.zeros((len(self.s_c), 2, 2))
        self.z_i = np.zeros((len(self.s_i), 2, 2))
        self.z_x = np.zeros((len(self.s_x), 2, 2))
        self.d = model.delay_samples(fs)
        self.buf = np.zeros((self.d, 2))                 # 반대쪽 경로 지연 (직전 d 샘플)

    def _f(self, sos, x, zi):
        if not len(sos):
            return x, zi
        return sosfilt(sos, x, axis=0, zi=zi)

    def process(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, float)
        c, self.z_c = self._f(self.s_c, x * self.g_c, self.z_c)
        i, self.z_i = self._f(self.s_i, c, self.z_i)
        xc, self.z_x = self._f(self.s_x, c, self.z_x)
        if self.d:
            full = np.concatenate([self.buf, xc])
            xc, self.buf = full[:len(x)], full[len(x):]
        out = np.empty_like(i)
        out[:, 0] = i[:, 0] * self.g_i + xc[:, 1] * self.g_x
        out[:, 1] = i[:, 1] * self.g_i + xc[:, 0] * self.g_x
        return out


@lru_cache(maxsize=1)
def default_model() -> SpatialModel | None:
    p = paths.assets_dir() / "spatial" / "virtual_speakers.json"
    if not p.is_file():
        return None
    return SpatialModel.from_dict(json.loads(p.read_text(encoding="utf-8")))


# ---------- 머리 크기 맞춤 (tools/make_spatial_heads.py 가 만든 24개) ----------
HEAD_STEPS = (-2, -1, 0, 1, 2)
HEAD_WIDTH_NAMES = {-2: "작게 2", -1: "작게 1", 0: "보통", 1: "크게 1", 2: "크게 2"}            # 머리 너비
HEAD_SHADOW_NAMES = {-2: "또렷하게 2", -1: "또렷하게 1", 0: "보통", 1: "섞이게 1", 2: "섞이게 2"}   # 좌우 분리


@lru_cache(maxsize=1)
def _head_variants() -> dict:
    p = paths.assets_dir() / "spatial" / "virtual_speakers_heads.json"
    return json.loads(p.read_text(encoding="utf-8")).get("variants", {}) if p.is_file() else {}


@lru_cache(maxsize=32)
def head_model(width: int = 0, shadow: int = 0) -> SpatialModel | None:
    """
    머리 크기에 맞춘 모델. width = 너비(반대쪽 귀 지연, 단계마다 48kHz 한 샘플), shadow = 그림자(반대쪽 귀 크기, 1.5dB 씩).
    0,0 이나 없는 값이면 기본 모델. center 는 가운데 소리가 그대로 오게 다시 맞춘 것.
    """
    w, s = int(width), int(shadow)
    if (w, s) == (0, 0):
        return default_model()
    d = _head_variants().get(f"{w},{s}")
    return SpatialModel.from_dict(d) if d else default_model()


# ---------- 리버브 (합성 방 울림, FIR — 컨볼루션 WAV·미리 듣기·폰 컨볼루션) ----------
ROOM_S = 0.4                       # IR 길이
# (대역 위 경계, 잔향 시간) — 고역이 조금 더 빨리 줄어듦 (너무 차이 나면 리버브가 어두워져 먹먹하게 들림)
ROOM_RT60 = ((500.0, 0.30), (4000.0, 0.27), (None, 0.21))
ROOM_DRR_DB = 9.0                  # 직접음 대비 리버브 — 양 100% 일 때 (클수록 마른 방)
ROOM_DRR_SPAN_DB = 12.0            # 양 0% 이면 9 + 12 = 21 dB (거의 안 들림)
ROOM_AMOUNT_DEFAULT = 50           # 기본 양 % (= 직접음 대비 -15 dB)


def room_amount(room) -> float:
    """room 인자 → 리버브 양 (%, 0 = 끔). True = 기본 양, 숫자 = 그 양."""
    if room is True:
        return float(ROOM_AMOUNT_DEFAULT)
    if not room:
        return 0.0
    return float(np.clip(float(room), 1.0, 100.0))


def room_drr_db(amount: float) -> float:
    """양 % → 직접음 대비 리버브 (dB): 100% = 9, 50% = 15, 0% = 21."""
    return ROOM_DRR_DB + ROOM_DRR_SPAN_DB * (1 - float(amount) / 100)
ROOM_PREDELAY_MS = 9.0             # 첫 반사까지 — 너무 가까우면 직접음과 겹쳐 콤필터 색깔(탁함)이 생김
# 초기 반사: (직접음 뒤 ms, 크기 dB) — 적고 작게
ROOM_EARLY = ((0.0, -13.0), (5.3, -15.0), (11.8, -17.0))


def _band_pass_sos(lo, hi, fs):
    from scipy.signal import butter
    if lo is None:
        return butter(2, hi, "low", fs=fs, output="sos")
    if hi is None:
        return butter(2, lo, "high", fs=fs, output="sos")
    return butter(2, [lo, hi], "band", fs=fs, output="sos")


@lru_cache(maxsize=16)
def room_ir(fs: int = 48000, seed: int = 7, drr: float = ROOM_DRR_DB) -> np.ndarray:
    """
    작은 청음실 느낌의 합성 리버브 (직접음 제외). (n, 2, 2) = [시간, 스피커 L/R, 귀 L/R].
    초기 반사 몇 개(같은 쪽 귀가 먼저·더 크게) + 대역별로 줄어드는 서로 다른(무상관) 잡음 꼬리.
    """
    from scipy.signal import butter, sosfilt as _sf
    rng = np.random.default_rng(seed)
    n = int(ROOM_S * fs)
    t = np.arange(n) / fs
    out = np.zeros((n, 2, 2))
    onset = ROOM_PREDELAY_MS / 1000 + 0.010
    env_on = np.clip((t - onset) / 0.02, 0, 1)
    for s in range(2):
        for e in range(2):
            noise = rng.standard_normal(n)
            tail = np.zeros(n)
            lo = None
            for hi, rt in ROOM_RT60:
                # 1/sqrt(rt): 대역마다 에너지 밀도를 같게 (안 그러면 오래 남는 저역이 몇 dB 더 커짐)
                tail += _sf(_band_pass_sos(lo, hi, fs), noise) * 10 ** (-3 * (t - onset).clip(0) / rt) / np.sqrt(rt)
                lo = hi
            out[:, s, e] = tail * env_on * (1.0 if s == e else 0.85)
    # 초기 반사 (부드럽게 고역만 조금 흡수)
    early = np.zeros((n, 2, 2))
    for ms, db in ROOM_EARLY:
        side = rng.integers(0, 2)
        for s in range(2):
            for e in range(2):
                near = (e == (s if side == 0 else 1 - s))
                k = int(((ROOM_PREDELAY_MS + ms) / 1000 + (0.0 if near else 0.00025)) * fs)
                if k < n:
                    early[k, s, e] += 10 ** ((db - (0 if near else 4) - (drr - ROOM_DRR_DB)) / 20)
    sos_abs = butter(1, 12000, "low", fs=fs, output="sos")
    # 150Hz 아래는 뺌: 저역 잔향은 몇 안 되는 방 모드라 무작위로 크게 튀고, 헤드폰에선 웅웅거림으로만 들림
    sos_hp = butter(2, 150, "high", fs=fs, output="sos")
    # 꼬리 크기: 같은 쪽 경로의 200Hz~4kHz 평균 파워를 직접음(0dB) 대비 -DRR 로
    nfft = 1 << int(np.ceil(np.log2(2 * n)))
    fr = np.fft.rfftfreq(nfft, 1 / fs)
    band = (fr >= 200) & (fr <= 4000)
    pw = np.mean([np.mean(np.abs(np.fft.rfft(out[:, k, k], nfft)[band]) ** 2) for k in range(2)])
    out *= np.sqrt(10 ** (-drr / 10) / pw)
    out += early
    for s in range(2):
        for e in range(2):
            out[:, s, e] = _sf(sos_hp, _sf(sos_abs, out[:, s, e]))
    return out


def _minphase_fir(db_at, fs: int, taps: int = 1024, nfft: int = 16384) -> np.ndarray:
    """크기(dB, 주파수 함수) → 최소 위상 FIR (켑스트럼)."""
    fr = np.fft.rfftfreq(nfft, 1 / fs)
    logm = np.log(10 ** (db_at(np.maximum(fr, 1.0)) / 20))
    cep = np.fft.irfft(logm, nfft)
    fold = np.zeros(nfft)
    fold[0] = cep[0]
    fold[1:nfft // 2] = 2 * cep[1:nfft // 2]
    fold[nfft // 2] = cep[nfft // 2]
    h = np.fft.irfft(np.exp(np.fft.rfft(fold)), nfft)[:taps]
    fade = taps // 8
    h[-fade:] *= 0.5 * (1 + np.cos(np.linspace(0, np.pi, fade)))
    return h


@lru_cache(maxsize=16)
def _reverb_paths_cached(model_key: str, fs: int, drr: float) -> np.ndarray:
    m = SpatialModel.from_dict(json.loads(model_key))
    from scipy.signal import fftconvolve
    from .fr import GRID
    n = int(ROOM_S * fs)
    room = room_ir(fs, 7, drr)
    direct = np.zeros((n, 2, 2))
    for s in range(2):
        x = np.zeros((n, 2))
        x[0, s] = 1.0
        direct[:, s, :] = SpatialProcessor(m, fs).process(x)
    # 음색 맞춤: 가운데 소리(L=R)에 리버브가 더하는 파워만큼 (1/3 옥타브) 전체를 내림 → 켜도 음색·크기 그대로
    nfft = 1 << int(np.ceil(np.log2(2 * n)))
    fr = np.fft.rfftfreq(nfft, 1 / fs)
    p_room = np.mean([np.abs(np.fft.rfft(room[:, 0, e], nfft)) ** 2 + np.abs(np.fft.rfft(room[:, 1, e], nfft)) ** 2
                      for e in range(2)], axis=0)
    cs = np.concatenate([[0.0], np.cumsum(p_room)])
    lo = np.searchsorted(fr, GRID * 2 ** (-1 / 6))
    hi = np.maximum(np.searchsorted(fr, GRID * 2 ** (1 / 6)), lo + 1)
    p_g = (cs[np.minimum(hi, len(fr))] - cs[np.minimum(lo, len(fr) - 1)]) / (hi - lo)
    fix_db = -10 * np.log10(1 + p_g)
    fix = _minphase_fir(lambda f: np.interp(np.log10(f), np.log10(GRID), fix_db), fs)
    out = np.zeros((n, 2, 2))
    for s in range(2):
        for e in range(2):
            out[:, s, e] = fftconvolve(direct[:, s, e] + room[:, s, e], fix)[:n] - direct[:, s, e]
    fade = n // 16
    out[-fade:] *= (0.5 * (1 + np.cos(np.linspace(0, np.pi, fade))))[:, None, None]
    return out


def reverb_paths(model: SpatialModel, fs: int = 48000, room=True) -> np.ndarray:
    """
    리버브 4경로 FIR (n, 2, 2) = [시간, 입력 L/R, 출력 L/R]. 크로스피드(IIR) 출력에 '더하는' 몫:
    크로스피드 + 이것 = 음색 맞춤 × (크로스피드 + 방 울림). 폰도 이걸 받아 IIR 크로스피드에 더함 (PEQ 는 따로).
    """
    drr = round(room_drr_db(room_amount(room) or ROOM_AMOUNT_DEFAULT), 3)
    return _reverb_paths_cached(json.dumps(model.to_dict(), sort_keys=True), int(fs), drr)


class RoomProcessor:
    """HRTF 크로스피드(IIR) + 리버브(FIR, 블록 중첩 합). process((F,2)) → (F,2)."""

    def __init__(self, model: SpatialModel, fs: int = 48000, room=True):
        self.sp = SpatialProcessor(model, fs)
        self.h = reverb_paths(model, fs, room)
        self.tail = np.zeros((self.h.shape[0] - 1, 2))

    def process(self, x: np.ndarray) -> np.ndarray:
        from scipy.signal import oaconvolve
        x = np.asarray(x, float)
        y = self.sp.process(x)
        n = len(x)
        full = np.zeros((n + self.h.shape[0] - 1, 2))
        for s in range(2):
            for e in range(2):
                full[:, e] += oaconvolve(x[:, s], self.h[:, s, e])
        full[:len(self.tail)] += self.tail
        self.tail = full[n:]
        return y + full[:n]


def make_processor(model: SpatialModel, fs: int = 48000, room=False):
    """room: False = 크로스피드만, True = 기본 양 리버브, 숫자 = 리버브 양 %."""
    return RoomProcessor(model, fs, room) if room_amount(room) > 0 else SpatialProcessor(model, fs)


def true_stereo_paths(model: SpatialModel, fs: int, n: int, room=False) -> np.ndarray:
    """(n, 2, 2) = [시간, 입력 L/R, 출력 L/R] — 크로스피드(+리버브) 의 4경로 IR."""
    out = np.zeros((n, 2, 2))
    for s in range(2):
        x = np.zeros((n, 2))
        x[0, s] = 1.0
        out[:, s, :] = make_processor(model, fs, room).process(x)
    return out


def headroom_db(model: SpatialModel | None, room=False, fs: int = 48000) -> float:
    """크로스피드(+리버브)가 더할 수 있는 크기 (dB, 0 이상) — 프리앰프를 그만큼 더 내림. 1/6 옥타브 평균, 20Hz~20kHz."""
    if model is None:
        return 0.0
    if not room_amount(room):
        return model.headroom_db(fs=fs)
    return _room_headroom(json.dumps(model.to_dict(), sort_keys=True), int(fs), room_amount(room))


@lru_cache(maxsize=16)
def _room_headroom(model_key: str, fs: int, amount: float) -> float:
    from .fr import GRID
    model = SpatialModel.from_dict(json.loads(model_key))
    n = 1 << int(np.ceil(np.log2(ROOM_S * fs + 0.05 * fs)))
    h = true_stereo_paths(model, fs, n, amount)
    nfft = 2 * n
    fr = np.fft.rfftfreq(nfft, 1 / fs)
    lo = np.searchsorted(fr, GRID * 2 ** (-1 / 12))
    hi = np.maximum(np.searchsorted(fr, GRID * 2 ** (1 / 12)), lo + 1)

    def band(x):
        p = np.abs(np.fft.rfft(x, nfft)) ** 2
        cs = np.concatenate([[0.0], np.cumsum(p)])
        return np.sqrt((cs[np.minimum(hi, len(fr))] - cs[np.minimum(lo, len(fr) - 1)]) / (hi - lo))

    tot = max(float(np.max(band(x))) for e in range(2)
              for x in (h[:, 0, e], h[:, 1, e], h[:, 0, e] + h[:, 1, e], h[:, 0, e] - h[:, 1, e]))
    return max(0.0, 20 * np.log10(tot), model.headroom_db(fs=fs))    # 20kHz 위는 리버브 없는 쪽으로


def eq_preamp_db(filters, model: SpatialModel | None, room=False, rates=(44100, 48000, 96000)) -> float:
    """
    헤드폰 EQ + 크로스피드(+리버브)를 '주파수별로 합친' 최대 크기로 잡은 프리앰프 (0 이하, 0.1dB 내림).
    따로따로 최대를 더하면(EQ 피크 + 크로스피드 피크) 서로 다른 주파수일 때도 다 깎아서 과함.
    """
    from .export import _written
    from .filters import chain_response_db, preamp_for
    act = _written([f for f in filters if f.enabled and abs(f.gain) >= 0.05])
    base = preamp_for(act)                                   # EQ 만 (10Hz 아래 꼬리까지 본 값)
    if model is None:
        return base
    peak = 0.0
    for fs in rates:
        fg = np.geomspace(10.0, 0.48 * fs, 1500)
        sp = model.gain_curve_db(fg, fs)
        if room_amount(room):
            sp = np.maximum(sp, _room_curve(json.dumps(model.to_dict(), sort_keys=True), int(fs), fg, room_amount(room)))
        peak = max(peak, float(np.max(chain_response_db(act, fg, fs) + sp)))
    return 0.0 if peak <= 0 else -float(np.ceil(peak * 10 - 1e-9) / 10)


def _room_curve(model_key: str, fs: int, fg: np.ndarray, amount: float) -> np.ndarray:
    f, db = _room_curve_cached(model_key, fs, amount)
    return np.interp(np.log10(fg), np.log10(f), db, right=-60.0)


@lru_cache(maxsize=16)
def _room_curve_cached(model_key: str, fs: int, amount: float):
    """리버브 켠 크로스피드의 주파수별 최대 크기 (1/6 옥타브 평균, 20Hz~20kHz)."""
    from .fr import GRID
    model = SpatialModel.from_dict(json.loads(model_key))
    n = 1 << int(np.ceil(np.log2(ROOM_S * fs + 0.05 * fs)))
    h = true_stereo_paths(model, fs, n, amount)
    nfft = 2 * n
    fr = np.fft.rfftfreq(nfft, 1 / fs)
    lo = np.searchsorted(fr, GRID * 2 ** (-1 / 12))
    hi = np.maximum(np.searchsorted(fr, GRID * 2 ** (1 / 12)), lo + 1)

    def band(x):
        p = np.abs(np.fft.rfft(x, nfft)) ** 2
        cs = np.concatenate([[0.0], np.cumsum(p)])
        return np.sqrt((cs[np.minimum(hi, len(fr))] - cs[np.minimum(lo, len(fr) - 1)]) / (hi - lo))

    g = np.max([band(x) for e in range(2)
                for x in (h[:, 0, e], h[:, 1, e], h[:, 0, e] + h[:, 1, e], h[:, 0, e] - h[:, 1, e])], axis=0)
    return GRID.copy(), 20 * np.log10(g + 1e-12)
