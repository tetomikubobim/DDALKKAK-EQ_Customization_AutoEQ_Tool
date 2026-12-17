"""
스피커 방 보정 필터 만들기 (FIR → WAV → 엔진의 Convolution / MultiConvolution).

유사 디락 (스피커마다 따로):
  1) 크기: 마이크 위치들의 FDW 응답을 파워 평균 (첫 위치 = 듣는 자리에 무게 2배) → 주파수 따라 스무딩
     (저역 1/12 → 중역 1/6 → 고역 1/3 옥타브) → 타겟과의 차이를 보정. 부스트는 max_boost 까지, 그리고 '넓게 본
     모자람' 만큼만 (좁은 골 = 방 상쇄는 부스트해도 안 채워지고 앰프만 힘듦). 스피커가 못 내는 저역(롤오프
     아래)과 보정 상한 위는 0 dB 로 부드럽게.
  2) 위상(선택): 듣는 자리 IR 의 초과 위상(측정 위상 - 같은 크기의 최소 위상)을 phase_hi 아래에서만 되돌림
     → 저역 임펄스·스텝이 곧아짐. 그만큼 앞울림(pre-ringing)이 생길 수 있어 지연 latency 만큼만 허용.
  3) 스피커 사이: 도착 시각 차를 지연으로 맞추고, 레벨은 가장 작은 스피커에 맞춤 (부스트 없게).

유사 디락 ART (저역에서 스피커 여럿을 함께):
  주파수마다 모든 위치·스피커 전달함수 H[p, k] 로, 입력 채널 s 가 목표 응답 d_p(f) = T(f)·e^{-j2πf(τ_ps + D)}
  (타겟 크기 + 그 스피커 직접음 도착 + 모델링 지연 D) 에 가장 가깝게 되도록 모든 스피커의 필터를 최소제곱으로
  풂: c = (HᴴH + λI)⁻¹ Hᴴ d. 다른 스피커가 방 모드의 울림을 맞받아 줄여 줌. cutoff 위로는 유사 디락과 같음.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .fr import GRID, smooth
from .roommeas import RoomMeasurement, first_arrival


# ---------- 타겟 ----------
@dataclass
class RoomTarget:
    bass_db: float = 3.0          # 저역 셸프 (100 Hz 아래로 올림)
    tilt_db_oct: float = -0.6     # 1 kHz 기준 옥타브당 기울기 (방 타겟은 보통 조금 내려감)
    hi_cut_db: float = -1.5       # 10 kHz 위 추가로 조금 내림

    def db(self, f: np.ndarray) -> np.ndarray:
        f = np.maximum(np.asarray(f, dtype=float), 1.0)
        shelf = self.bass_db / (1 + (f / 100.0) ** 2)
        tilt = self.tilt_db_oct * np.log2(f / 1000.0)
        hi = self.hi_cut_db / (1 + (10000.0 / f) ** 4)
        return shelf + tilt + hi


@dataclass
class CorrectionOptions:
    target: RoomTarget = field(default_factory=RoomTarget)
    max_boost_db: float = 6.0
    max_cut_db: float = 20.0
    f_hi: float = 20000.0         # 보정 상한 (저역만 보정 = 500)
    phase: bool = True            # 저역 위상(임펄스) 보정
    phase_hi: float = 300.0
    latency: int = 2048           # 위상 보정이 쓰는 지연 (샘플, 48 kHz 기준 43 ms). phase=False 면 0
    taps: int = 16384
    art: bool = False
    art_cutoff: float = 150.0
    art_latency: int = 4096
    art_taps: int = 32768
    art_reg: float = 1.0


# ---------- 기본 도구 ----------
def _min_phase(mag: np.ndarray, n: int) -> np.ndarray:
    """rfft 크기(길이 n//2+1) → 같은 크기의 최소위상 스펙트럼 (켑스트럼)."""
    logm = np.log(np.maximum(mag, 1e-9))
    c = np.fft.irfft(logm, n)
    fold = np.zeros(n)
    fold[0] = c[0]
    fold[1:n // 2] = 2 * c[1:n // 2]
    fold[n // 2] = c[n // 2]
    return np.exp(np.fft.rfft(fold, n))


def _variable_smooth(db: np.ndarray, grid: np.ndarray = GRID) -> np.ndarray:
    a, b, c = smooth(db, 12, grid), smooth(db, 6, grid), smooth(db, 3, grid)
    lg = np.log10(grid)
    t1 = np.clip((lg - np.log10(150)) / (np.log10(300) - np.log10(150)), 0, 1)
    t2 = np.clip((lg - np.log10(800)) / (np.log10(1600) - np.log10(800)), 0, 1)
    return (a * (1 - t1) + b * t1) * (1 - t2) + c * t2


def _on_bins(db_grid: np.ndarray, f: np.ndarray, grid: np.ndarray = GRID) -> np.ndarray:
    return np.interp(np.log10(np.maximum(f, 1.0)), np.log10(grid), db_grid)


def _fade(f: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """lo 아래 0 → lo~hi 코사인 → 1 (로그 주파수)."""
    t = np.clip((np.log(np.maximum(f, 1e-6)) - np.log(lo)) / (np.log(hi) - np.log(lo)), 0, 1)
    return 0.5 - 0.5 * np.cos(np.pi * t)


def _fir_from_spectrum(C: np.ndarray, n: int, delay: int, taps: int) -> np.ndarray:
    """스펙트럼 (이미 delay 만큼 늦춘 것) → 앞 taps 샘플, 끝 1/8 페이드, 앞 delay 구간은 처음 1/4 만 페이드."""
    h = np.fft.irfft(C, n)[:taps].copy()
    tail = max(1, taps // 8)
    h[-tail:] *= 0.5 + 0.5 * np.cos(np.linspace(0, np.pi, tail))
    if delay > 0:
        head = max(1, delay // 4)
        h[:head] *= 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, head))
    return h


def _refine_magnitude(h: np.ndarray, want_mag: np.ndarray, n: int, delay: int, taps: int,
                      f: np.ndarray, lo: float, iters: int = 4) -> np.ndarray:
    """자르기·창 때문에 틀어진 크기를 다시 맞춤: 실제 크기와 원하는 크기의 비(부드럽게)를 최소위상으로 곱함."""
    for _ in range(iters):
        got = np.abs(np.fft.rfft(h, n))
        r = want_mag / np.maximum(got, 1e-9)
        lr = np.log(np.clip(r, 0.25, 4.0))
        k = 2                                                     # 몇 빈만 (저역 모드 보정의 좁은 모양을 살림)
        lr = np.convolve(np.pad(lr, k, mode="edge"), np.ones(2 * k + 1) / (2 * k + 1), mode="valid")
        lr *= _fade(f, lo / 1.5, lo)
        if np.max(np.abs(lr)) < 0.01:
            break
        R = _min_phase(np.exp(lr), n)
        h = _fir_from_spectrum(np.fft.rfft(h, n) * R, n, delay, taps)
    return h


def low_cutoff(db: np.ndarray, grid: np.ndarray = GRID, drop_db: float = 10.0) -> float:
    """스피커가 실제로 내는 가장 낮은 곳: 100~1000 Hz 평균보다 drop_db 낮아지는 첫 주파수 (아래로 내려가며)."""
    ref = float(np.mean(db[(grid >= 100) & (grid <= 1000)]))
    sm = smooth(db, 3, grid)
    idx = np.where((grid < 100) & (sm < ref - drop_db))[0]
    return float(grid[idx.max()]) if len(idx) else float(grid[0])


# ---------- 결과 ----------
@dataclass
class SpeakerCorrection:
    name: str
    fir: np.ndarray
    delay: int                     # 맞추기 지연 (fir 안에 포함됨)
    gain_db: float                 # 레벨 맞추기 (fir 안에 포함됨)
    f_lo: float                    # 보정 하한 (스피커 롤오프)
    measured_db: np.ndarray        # 평균 응답 (GRID, 보정 전)
    predicted_db: np.ndarray       # 보정 뒤 예상 (GRID)


@dataclass
class RoomCorrection:
    fs: int
    speakers: list[str]
    latency: int                   # 모델링 지연 (샘플)
    single: list[SpeakerCorrection] = field(default_factory=list)
    matrix: list[list[np.ndarray]] | None = None    # ART: [입력 s][스피커 k] FIR
    preamp_db: float = 0.0
    notes: list[str] = field(default_factory=list)


# ---------- 유사 디락 ----------
def _avg_response(meas: RoomMeasurement, k: int) -> np.ndarray:
    resp = meas.responses(k)
    w = np.array([2.0] + [1.0] * (len(resp) - 1))
    p = np.sum([wi * 10 ** (r / 10) for wi, r in zip(w, resp)], axis=0) / w.sum()
    return 10 * np.log10(p)


def _excess_phase(ir: np.ndarray, fs: int, n: int, f: np.ndarray, hi: float) -> np.ndarray:
    """듣는 자리 IR 의 초과 위상 (직접음 도착 기준, 선형 성분 뺌, 1/6 옥타브쯤 부드럽게)."""
    s = first_arrival(ir)
    x = ir[s:s + n]
    H = np.fft.rfft(x, n)
    mag = np.abs(H)
    # 크기를 1/24 옥타브 정도 부드럽게 한 최소위상과 비교 (깊은 골의 위상 튐을 줄임)
    k = max(1, int(len(mag) / 4000))
    mag_s = np.convolve(np.pad(mag, k, mode="edge"), np.ones(2 * k + 1) / (2 * k + 1), mode="valid")
    Hm = _min_phase(mag_s, n)
    ex = np.unwrap(np.angle(H) - np.angle(Hm))
    band = (f >= 20) & (f <= hi)
    if band.sum() > 4:
        a, b = np.polyfit(f[band], ex[band], 1)            # 남은 순수 지연 성분은 빼고
        ex = ex - (a * f + b)
    # 로그 주파수에서 부드럽게
    lg = np.log2(np.maximum(f, 1.0))
    out = ex.copy()
    sel = np.where(f <= hi * 2)[0]
    for i in sel:
        m = np.abs(lg - lg[i]) <= 1 / 12
        out[i] = ex[m].mean()
    return out


def design_single(meas: RoomMeasurement, opts: CorrectionOptions | None = None,
                  latency: int | None = None) -> RoomCorrection:
    opts = opts or CorrectionOptions()
    fs = meas.fs
    n = 1 << int(np.ceil(np.log2(max(opts.taps * 4, 65536))))
    f = np.fft.rfftfreq(n, 1 / fs)
    if latency is None:
        latency = opts.latency if opts.phase else 0
    out = RoomCorrection(fs, list(meas.speakers), latency)
    # 도착 시각 (위치들 중앙값) → 지연 맞추기
    arrivals = [float(np.median([first_arrival(p[k]) for p in meas.irs])) for k in range(len(meas.speakers))]
    latest = max(arrivals)
    mids = []
    designs = []
    for k, name in enumerate(meas.speakers):
        avg = _avg_response(meas, k)
        sm = _variable_smooth(avg)
        wide = smooth(avg, 1.5)
        f_lo = max(low_cutoff(sm) * 1.1, 18.0)
        tgt = opts.target.db(GRID)
        m = (GRID >= 300) & (GRID <= 3000)
        level = float(np.mean(sm[m] - tgt[m]))
        corr = (tgt + level) - sm
        # 부스트는 넓게 본 모자람만큼만, 그리고 max_boost 까지
        wide_need = (tgt + level) - wide
        corr = np.where(corr > 0, np.minimum(corr, np.maximum(wide_need, 0)), corr)
        corr = np.clip(corr, -opts.max_cut_db, opts.max_boost_db)
        # 범위 밖은 0 dB
        on = _fade(GRID, f_lo / 1.4, f_lo) * (1 - _fade(GRID, opts.f_hi, opts.f_hi * 1.5))
        corr = corr * on
        designs.append((name, avg, sm, corr, f_lo, level))
        mids.append(level)
    ref_level = min(mids)
    for k, (name, avg, sm, corr, f_lo, level) in enumerate(designs):
        gain = ref_level - level                                     # 큰 스피커를 작은 쪽에 맞춤
        cdb = _on_bins(corr, f) + gain
        mag = 10 ** (cdb / 20)
        C = _min_phase(mag, n)
        if opts.phase:
            ex = _excess_phase(meas.irs[0][k], fs, n, f, opts.phase_hi)
            w = 1 - _fade(f, opts.phase_hi * 0.7, opts.phase_hi * 1.4)
            w = w * _fade(f, f_lo / 1.4, f_lo)
            phi = -w * ex
            # 앞당김(군지연 음수 쪽)이 지연 예산의 절반을 넘지 않게: 위상 기울기를 잘라 다시 쌓음
            dphi = np.diff(phi)
            lim = 2 * np.pi * (f[1] - f[0]) * (0.5 * latency / fs)
            dphi = np.clip(dphi, -lim, lim)
            phi = np.concatenate([[0.0], np.cumsum(dphi)])
            C = C * np.exp(1j * phi)
        d = int(round(latest - arrivals[k]))
        C = C * np.exp(-2j * np.pi * f * (latency + d) / fs)
        fir = _fir_from_spectrum(C, n, latency, opts.taps + d)
        fir = _refine_magnitude(fir, mag, n, latency, opts.taps + d, f, f_lo)
        pred = avg + _on_bins_back(cdb, f)
        out.single.append(SpeakerCorrection(name, fir, d, gain, f_lo, avg, pred))
    peak = max(float(np.max(20 * np.log10(np.abs(np.fft.rfft(s.fir, n)) + 1e-12))) for s in out.single)
    out.preamp_db = -max(0.0, round(peak + 0.5, 1))
    if max(arrivals) - min(arrivals) > 0.002 * fs:
        out.notes.append(f"스피커 도착 시각 차 {1000 * (max(arrivals) - min(arrivals)) / fs:.1f} ms 를 지연으로 맞췄어요")
    return out


def _on_bins_back(cdb_bins: np.ndarray, f: np.ndarray, grid: np.ndarray = GRID) -> np.ndarray:
    return np.interp(np.log10(grid), np.log10(np.maximum(f[1:], 1e-3)), cdb_bins[1:])


# ---------- 유사 디락 ART ----------
def design_art(meas: RoomMeasurement, opts: CorrectionOptions | None = None) -> RoomCorrection:
    """저역은 모든 스피커가 함께 (최소제곱), 위는 유사 디락. 결과는 [입력][스피커] FIR 행렬."""
    opts = opts or CorrectionOptions(art=True)
    K = len(meas.speakers)
    base_opts = CorrectionOptions(**{**opts.__dict__, "taps": opts.art_taps})
    single = design_single(meas, base_opts, latency=opts.art_latency)
    fs = meas.fs
    D = opts.art_latency
    n = 1 << int(np.ceil(np.log2(max(opts.art_taps * 2, 65536))))
    f = np.fft.rfftfreq(n, 1 / fs)
    P = meas.positions
    # 위치마다 공통 시작 (모든 스피커 중 가장 이른 도착 - 1 ms) 을 빼서 같은 시간축
    H = np.zeros((len(f), P, K), dtype=complex)
    tau = np.zeros((P, K))
    for p, row in enumerate(meas.irs):
        start = max(0, min(first_arrival(ir) for ir in row) - int(0.001 * fs))
        for k, ir in enumerate(row):
            seg = ir[start:start + n]
            H[:, p, k] = np.fft.rfft(seg, n)
            tau[p, k] = first_arrival(ir) - start
    # 마이크 보정 (크기)
    if meas.mic_cal is not None:
        cal = 10 ** (-np.interp(np.log10(np.maximum(f, 1.0)), np.log10(meas.mic_cal[0]), meas.mic_cal[1]) / 20)
        H *= cal[:, None, None]
    band = f <= opts.art_cutoff * 1.6
    x_lo, x_hi = opts.art_cutoff, opts.art_cutoff * 1.5
    blend = _fade(f, x_lo, x_hi)                                    # 0 = ART, 1 = 유사 디락
    singles = [np.fft.rfft(s.fir, n) for s in single.single]       # 이미 지연 D(+맞춤) 포함
    matrix = []
    # 보정 필터의 '0 dB' 크기: 스피커 응답을 타겟 레벨에 맞춘 역수 (중역 평균) — 한도 계산 기준
    for s in range(K):
        sc = single.single[s]
        mid = (f >= 300) & (f <= 3000)
        unity = float(np.sqrt(np.mean([np.mean(np.abs(H[mid, p, s]) ** 2) for p in range(P)])))
        unity = unity / (10 ** (np.mean(sc.predicted_db[(GRID >= 300) & (GRID <= 3000)]) / 20))
        # 목표 크기: 그 스피커의 보정 뒤 평균 응답 (= 타겟 + 레벨), 롤오프 아래는 원래대로 둠
        pred = _on_bins(sc.predicted_db, f)
        T = 10 ** (pred / 20)
        C = np.zeros((len(f), K), dtype=complex)
        idx = np.where(band & (f > 5))[0]
        for i in idx:
            Hi = H[i]                                               # P x K
            d = T[i] * np.exp(-2j * np.pi * f[i] * (tau[:, s] + D + sc.delay) / fs)
            lam = opts.art_reg * np.mean(np.abs(Hi) ** 2) + 1e-12
            A = Hi.conj().T @ Hi + lam * np.eye(K)
            c = np.linalg.solve(A, Hi.conj().T @ d)
            g = np.abs(c)
            lim = 10 ** ((opts.max_boost_db + sc.gain_db) / 20) / unity + 1e-12   # 절대 한도: 원래 레벨 + max_boost
            if g.max() > lim:
                c *= lim / g.max()
            C[i] = c
        # 정규화가 줄인 레벨 되살리기: 위치 평균 (실제 / 목표) 를 1/6 옥타브로 부드럽게 해서 나눔
        ach = np.ones(len(f))
        ach[idx] = [np.sqrt(np.mean(np.abs(H[i] @ C[i]) ** 2)) / (T[i] + 1e-12) for i in idx]
        lr = np.zeros(len(f))
        lr[idx] = -np.log(np.maximum(ach[idx], 1e-6))
        lg = np.log2(np.maximum(f, 1.0))
        sm = lr.copy()
        for i in idx:
            mm = idx[np.abs(lg[idx] - lg[i]) <= 1 / 12]
            sm[i] = lr[mm].mean()
        sm = np.clip(sm, -np.log(2.0), np.log(2.0))                 # ±6 dB 까지만
        C *= np.exp(sm)[:, None]
        lim_abs = 10 ** ((opts.max_boost_db + sc.gain_db) / 20) / unity
        g = np.max(np.abs(C), axis=1)
        over = g > lim_abs
        C[over] *= (lim_abs / g[over])[:, None]                     # 한도 다시
        row = []
        for k in range(K):
            own = singles[s] if k == s else np.zeros(len(f), dtype=complex)
            Ck = C[:, k] * (1 - blend) + own * blend
            Ck[~band] = own[~band]
            row.append(_fir_from_spectrum(Ck, n, D, opts.art_taps))
        matrix.append(row)
    out = RoomCorrection(fs, list(meas.speakers), D, single.single, matrix, notes=list(single.notes))
    peak = max(float(np.max(20 * np.log10(np.abs(sum(np.fft.rfft(matrix[s][k], n) for s in range(K))) + 1e-12)))
               for k in range(K))
    out.preamp_db = -max(0.0, round(peak + 0.5, 1))
    return out


# ---------- 엔진 설정으로 ----------
def write_wav(path, data: np.ndarray, fs: int):
    """float32 WAV (채널 x 샘플 또는 샘플)."""
    import soundfile as sf
    arr = np.asarray(data, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr.T
    sf.write(str(path), arr, fs, subtype="FLOAT")


def matrix_text(matrix: list[list[np.ndarray]], names: list[str], fs: int, folder, fn: str, preamp: float,
                header: str, tag: str) -> str:
    """[입력 s][출력 k] FIR 행렬 → 엔진 설정: 가상 채널로 나눠 MultiConvolution 한 번, 다시 합침. WAV 는 folder/fn."""
    from pathlib import Path
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    K = len(names)
    virt = {(s, k): f"{tag}_{names[s]}_{names[k]}" for s in range(K) for k in range(K)}
    L = max(len(matrix[s][k]) for s in range(K) for k in range(K))
    data = np.vstack([np.pad(matrix[s][k], (0, L - len(matrix[s][k]))) for s in range(K) for k in range(K)])
    write_wav(folder / fn, data, fs)
    lines = [header, f"Preamp: {preamp:.1f} dB",
             "Copy: " + " ".join(f"{virt[s, k]}={names[s]}" for s in range(K) for k in range(K)),
             "MultiConvolution: " + " ".join(f"{virt[s, k]}={s * K + k}" for s in range(K) for k in range(K)) + f' "{fn}"',
             "Copy: " + " ".join(f"{names[k]}=" + "+".join(virt[s, k] for s in range(K)) for k in range(K))]
    return "\n".join(lines) + "\n"


def apo_text(rc: RoomCorrection, folder, prefix: str = "room") -> str:
    """보정 → 엔진 설정 텍스트 (EqualizerAPO 문법). WAV 는 folder 에 씀. 줄의 파일 이름은 상대 경로."""
    from pathlib import Path
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    head = f"# DDALKKAK EQ speaker correction ({'ART' if rc.matrix else 'single'}), latency {rc.latency} samples"
    names = rc.speakers
    if rc.matrix is not None:
        return matrix_text(rc.matrix, names, rc.fs, folder, f"{prefix}_art_{rc.fs}.wav", rc.preamp_db, head, "ART")
    data = np.vstack([np.pad(s.fir, (0, max(len(x.fir) for x in rc.single) - len(s.fir))) for s in rc.single])
    fn = f"{prefix}_{rc.fs}.wav"
    write_wav(folder / fn, data, rc.fs)
    maps = " ".join(f"{n}={i}" for i, n in enumerate(names))
    return "\n".join([head, f"Preamp: {rc.preamp_db:.1f} dB", f'MultiConvolution: {maps} "{fn}"']) + "\n"
