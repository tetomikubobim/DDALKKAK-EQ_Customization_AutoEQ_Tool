"""
가상 음장(가상 스피커 ±30°) IIR 모델 만들기 — 개발할 때 한 번만 돌림 (앱은 결과 JSON 만 씀, h5py 불필요).

입력: 5128 HRIR SOFA (SimpleFreeFieldHRIR, 바닥 반사 없는 측정)
  python tools/make_spatial.py <sofa 파일> [assets/spatial/virtual_speakers.json]
  (h5py 필요: pip install h5py)

만드는 것 (좌우 대칭 — 왼쪽 스피커 ↔ 오른쪽 스피커를 평균):
  ipsi   : 같은 쪽 귀 경로   = 게인 + 바이쿼드
  contra : 반대쪽 귀 경로    = 지연(ITD) + 게인 + 바이쿼드
  center : 두 채널 모두에 거는 보정 — 가운데 소리(L=R)가 귀에 '켜기 전과 같은 음색·크기'로 오게
처리 순서 (채널마다): 입력 → center → [같은 쪽 ipsi] + [반대쪽 채널 contra(지연)] → 출력 (그 뒤에 헤드폰 EQ)

정규화
- 측정 SOFA 에는 측정 스피커 응답이 그대로 들어 있음 → 같은 귀의 '전 방향 평균 파워'(확산음장, DF)로 나눠서 없앰
  (헤드폰 EQ 타겟이 DF 기준이라 귀 응답이 두 번 들어가지 않음. 남는 건 방향에 따른 차이뿐)
- 1/3 옥타브로 부드럽게 (남의 귀라 날카로운 귓바퀴 노치는 오히려 앞뒤를 헷갈리게 함)
- 200Hz 아래는 측정 신뢰도가 낮고 머리가 소리를 거의 안 가림 → 100Hz 에서 0dB(크기 차이 없음)로 이어 붙임
- 극저역 살리기 (BASS_KEEP): 그대로면 저역에서 좌우가 반씩 섞여 좌우가 다른 저음(넓은 베이스·신스·잔향)은 -3dB,
  위상이 반대인 저음은 -27dB 로 사라짐 → 반대쪽 귀 경로에 80Hz 로우셸프 -20dB(저역은 거의 안 섞음) + center 로
  가운데 소리 크기를 되돌림. 160Hz 위는 원래와 같음 (좌우 무상관 소리 기준 ±0.4dB)
- 바이쿼드는 EqualizerAPO 파일에 적히는 정밀도(주파수·게인 0.1·Q 0.01)로 반올림해서 저장 → 미리 듣기 = 내보낸 소리
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from scipy.optimize import least_squares

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.core.filters import Biquad, chain_response_db  # noqa: E402
from app.core.fr import GRID  # noqa: E402

ANGLE = 30.0
NFFT = 16384
LOW_BLEND = (100.0, 200.0)       # 이 아래는 0dB 로 (100Hz 에서 완전히 0, 200Hz 에서 측정값)
SMOOTH_OCT = 1 / 3
FIT_RANGE = (20.0, 20000.0)
TOL_DB = 0.35                     # 바이쿼드 맞춤 목표 (가중 RMS)
MAX_PK = 14
MAX_ERR_DB = 0.7
GAIN_MAX = 15.0
GAIN_REG = 0.15


def read_sofa(path):
    import h5py
    f = h5py.File(path, "r")
    ir = f["Data.IR"][:]                      # (M, 2, N)
    pos = f["SourcePosition"][:]              # (M, 3) az, el, r
    fs = float(f["Data.SamplingRate"][0])
    return ir, pos, fs


def smooth_oct(y, frac=SMOOTH_OCT):
    lg = np.log2(GRID)
    out = np.empty_like(y)
    for i in range(len(GRID)):
        w = np.abs(lg - lg[i]) <= frac / 2
        out[i] = y[w].mean()
    return out


def mag_on_grid(ir, fs):
    fr = np.fft.rfftfreq(NFFT, 1 / fs)
    p = np.abs(np.fft.rfft(ir, NFFT)) ** 2
    return fr, p


def to_grid(fr, p_db):
    return np.interp(np.log10(GRID), np.log10(fr[1:]), p_db[1:])


def diffuse_field_db(ir, pos, fs, ear):
    """전 방향 파워 평균 (높이 cos 가중) → dB on GRID."""
    w = np.cos(np.radians(pos[:, 1]))
    acc = None
    for i in range(len(pos)):
        fr, p = mag_on_grid(ir[i, ear], fs)
        acc = p * w[i] if acc is None else acc + p * w[i]
    return to_grid(fr, 10 * np.log10(acc / w.sum() + 1e-30))


def nearest(pos, az, el=0.0):
    d = np.abs(((pos[:, 0] - az + 180) % 360) - 180) + np.abs(pos[:, 1] - el)
    return int(np.argmin(d))


def onset_delay_us(a, b, fs):
    """b 가 a 보다 늦은 시간: 16배 올려 샘플링 후 1.5kHz 아래 상호상관 (저역 ITD 가 방향 판단에 가장 중요)."""
    from scipy.signal import butter, resample_poly, sosfiltfilt
    up = 16
    x, y = resample_poly(a, up, 1), resample_poly(b, up, 1)
    sos = butter(4, 1500, fs=fs * up, output="sos")
    x, y = sosfiltfilt(sos, x), sosfiltfilt(sos, y)
    xc = np.correlate(y, x, "full")
    return (int(np.argmax(xc)) - (len(x) - 1)) / (fs * up) * 1e6


def low_blend(y):
    lo, hi = LOW_BLEND
    t = np.clip((np.log10(GRID) - np.log10(lo)) / (np.log10(hi) - np.log10(lo)), 0, 1)
    return y * t


# ---------- 바이쿼드 맞추기 ----------
def _rounded(flts):
    out = []
    for f in flts:
        fc = round(f.fc) if f.fc >= 100 else round(f.fc, 1)
        out.append(Biquad(f.kind, float(fc), round(f.gain, 1), round(f.q, 2)))
    return out


# 96k 는 30kHz 까지만 봄 (그 위까지 맞추면 필터가 두 배로 늘고 가청 대역이 나빠짐)
HF_CHECK = ((48000, np.geomspace(20500.0, 23700.0, 8)), (44100, np.geomspace(20500.0, 21800.0, 5)),
            (96000, np.geomspace(20500.0, 30000.0, 6)))
OTHER_RATES = (44100, 96000)
RATE_W = 0.7
HF_W = 1.0
HF_DROP_DB = 2.0


def hf_report(m, label=""):
    """20kHz 아래 / 위 최대 크기 (레이트별) — 확인용."""
    print(f"  {label}20Hz~20kHz 최대 {m.headroom_db(GRID[GRID <= 20000]):+.1f} dB")
    for fs, top in ((44100, 21800.0), (48000, 23900.0), (96000, 40000.0)):
        f = np.geomspace(20000.0, top, 40)
        print(f"  {label}{fs // 1000}k: 20k~{top / 1000:g}k 최대 {m.headroom_db(f, fs):+.1f} dB")


def _weights():
    lo, hi = FIT_RANGE
    return ((GRID >= lo) & (GRID <= hi)).astype(float)


def fit_iir(target: np.ndarray, label: str, max_pk: int | None = None) -> tuple[float, list[Biquad], float]:
    """target(dB on GRID) ≈ gain + 바이쿼드 체인. → (gain_db, filters, rms). max_pk: 더하는 PK 개수 상한 (기본 MAX_PK)."""
    max_pk = MAX_PK if max_pk is None else max_pk
    w = _weights()
    gain0 = float(np.average(target, weights=w * (GRID < 300) + 1e-9))
    flts: list[Biquad] = [Biquad("HSC", 8000.0, float(np.average(target[GRID > 10000]) - gain0), 0.7)]

    def pack(g, fl):
        v = [g]
        for f in fl:
            v += [np.log10(f.fc), f.gain, np.log10(f.q)]
        return np.array(v)

    def unpack(v, kinds):
        g = v[0]
        fl = [Biquad(k, 10 ** v[1 + 3 * i], v[2 + 3 * i], 10 ** v[3 + 3 * i]) for i, k in enumerate(kinds)]
        return g, fl

    # 20kHz 위(나이퀴스트까지)도 봄: 안 보면 나이퀴스트 근처에서 필터가 좁아지며 응답이 +8dB 까지 솟아
    # EqualizerAPO 피크(24kHz 까지 봄)·클리핑 여유를 크게 잡아먹음 → 16~20kHz 평균보다 위로는 못 가게.
    # 44.1k 에서도 (나이퀴스트 22.05k) 같은 조건으로 봄
    hold = float(np.mean(target[(GRID >= 16000) & (GRID <= 20000)]))

    def resid(v, kinds):
        g, fl = unpack(v, kinds)
        e = (g + chain_response_db(fl, GRID) - target) * w
        # 다른 레이트에서도 같은 소리 (나이퀴스트 근처 필터 모양에 기대지 않게)
        e_rates = [RATE_W * (g + chain_response_db(fl, GRID, fs) - target) * w for fs in OTHER_RATES]
        # 위로만 벌점 (안 들리는 대역이라 내려가는 건 괜찮음, 16~20kHz 평균보다 HF_DROP_DB 낮은 선까지)
        tops = [HF_W * np.maximum(0.0, g + chain_response_db(fl, fr, fs) - (hold - HF_DROP_DB)) for fs, fr in HF_CHECK]
        # 게인 규제: 서로 상쇄하는 큰 필터 쌍(예: 10k -24 / 12.5k +24) 방지 — 반올림에 민감하고 기기 레이트마다 어긋남
        return np.concatenate([e, *e_rates, *tops, GAIN_REG * np.array([f.gain for f in fl])])

    def bounds(kinds):
        lo, hi = [-40.0], [40.0]
        for k in kinds:
            qlo, qhi = (0.4, 1.2) if k != "PK" else (0.4, 6.0)
            lo += [np.log10(20.0), -GAIN_MAX, np.log10(qlo)]
            hi += [np.log10(20000.0), GAIN_MAX, np.log10(qhi)]
        return np.array(lo), np.array(hi)

    def refine(g, fl):
        kinds = [f.kind for f in fl]
        lo, hi = bounds(kinds)
        v0 = np.clip(pack(g, fl), lo + 1e-9, hi - 1e-9)
        r = least_squares(resid, v0, bounds=(lo, hi), args=(kinds,), max_nfev=4000)
        return unpack(r.x, kinds)

    def rms(g, fl):
        e = (g + chain_response_db(fl, GRID) - target)[w > 0]
        return float(np.sqrt(np.mean(e ** 2)))

    def worst(g, fl):
        sel = (GRID >= 30) & (GRID <= 16000)
        return float(np.max(np.abs(smooth_oct(g + chain_response_db(fl, GRID) - target, 1 / 6)[sel])))

    g, flts = refine(gain0, flts)
    # 평균 오차만 보면 좁은 곳(예: 10~12kHz)에서 ±2dB 어긋난 채 끝남 → 최대 오차도 봄
    while (rms(g, flts) > TOL_DB or worst(g, flts) > MAX_ERR_DB) and len(flts) < max_pk + 1:
        e = smooth_oct(target - g - chain_response_db(flts, GRID), 1 / 6) * w
        i = int(np.argmax(np.abs(e)))
        flts.append(Biquad("PK", float(GRID[i]), float(e[i]), 2.0))
        g, flts = refine(g, flts)
    g = round(g, 1)
    flts = _rounded(flts)
    flts = [f for f in flts if abs(f.gain) >= 0.05]
    r = rms(g, flts)
    print(f"  {label}: 필터 {len(flts)}개, 게인 {g:+.1f} dB, 오차 {r:.2f} dB")
    return g, flts, r


def center_now_db(m) -> np.ndarray:
    """가운데 소리(L=R)가 귀에 오는 크기 (center 보정 전): 500Hz 아래 실제 합, 1kHz 위 파워 합 (그 사이는 섞음)."""
    t = np.clip((np.log10(GRID) - np.log10(500)) / (np.log10(1000) - np.log10(500)), 0, 1)
    return (1 - t) * m.center_sum_db(GRID) + t * m.power_sum_db(GRID)


# ---------- 극저역 살리기 ----------
BASS_KEEP = ["LSC", 80.0, -20.0, 1.0]      # 반대쪽 귀 경로에 (Q 1.0: 160Hz 위는 거의 안 건드림)


def add_bass_keep(d: dict) -> dict:
    """반대쪽 귀 경로 저역을 줄이고 center 에 보정 필터를 덧붙여 가운데 소리는 그대로. 이미 있으면 그대로 (bass_keep 표시)."""
    from app.core.spatial import SpatialModel
    d = json.loads(json.dumps(d))
    if d.get("bass_keep"):
        return d
    d["contra"]["filters"] = list(d["contra"]["filters"]) + [list(BASS_KEEP)]
    m = SpatialModel.from_dict(d)
    # 1kHz 아래만 다시 맞춤 (셸프가 닿는 곳) — 고역까지 맞추면 상관없는 고역 필터가 붙음. 1~2kHz 에서 0 으로 이어짐
    w = np.clip((np.log10(2000) - np.log10(GRID)) / (np.log10(2000) - np.log10(1000)), 0, 1)
    target = -smooth_oct(center_now_db(m) + m.center_db(GRID), 1 / 3) * w
    g, flts, _ = fit_iir(target, "center 극저역 보정", max_pk=CORR_MAX_PK)
    # 셸프가 반올림돼서 고역에 남는 작은 차이(~0.2dB)를 게인으로 없앰 (고역은 예전과 똑같게)
    hf = (GRID >= 2000) & (GRID <= 16000)
    g = round(g - float(np.mean((g + chain_response_db(flts, GRID) - target)[hf])), 1)
    d["center"]["gain_db"] = round(d["center"]["gain_db"] + g, 1)
    d["center"]["filters"] = list(d["center"]["filters"]) + [[f.kind, f.fc, f.gain, f.q] for f in flts]
    d["bass_keep"] = list(BASS_KEEP)
    return d


# ---------- 머리 크기 맞춤 (크로스피드 개인화) ----------
HEAD_STEPS = (-2, -1, 0, 1, 2)
WIDTH_STEP_US = 1e6 / 48000       # 너비 한 단계 = 48kHz 한 샘플 (EqualizerAPO 도 지연을 정수 샘플로 씀)
SHADOW_STEP_DB = 1.5              # 그림자 한 단계 = 반대쪽 귀 경로 크기 (+ = 반대쪽 귀에 더 크게 = 덜 가려짐)
CORR_MAX_PK = 4                   # center 보정에 덧붙이는 PK 상한


def head_variant(base: dict, width: int, shadow: int) -> dict:
    """
    기본 모델에서 너비(반대쪽 귀 지연)·그림자(반대쪽 귀 크기)만 바꾼 모델.
    center 는 기본 것 뒤에 보정 필터를 덧붙여 가운데 소리가 그대로 오게 (main 과 같은 기준).
    처음부터 다시 맞추면 필터가 15개로 늘고 단계마다 모양이 달라져서, 바뀐 만큼만 고침.
    """
    from app.core.spatial import SpatialModel
    d = json.loads(json.dumps(base))
    if width == 0 and shadow == 0:
        return d
    d["delay_us"] = round(base["delay_us"] + width * WIDTH_STEP_US, 1)
    d["contra"]["gain_db"] = round(base["contra"]["gain_db"] + shadow * SHADOW_STEP_DB, 2)
    m = SpatialModel.from_dict(d)
    g, flts, _ = fit_iir(-smooth_oct(center_now_db(m) + m.center_db(GRID), 1 / 3), f"center 보정 {width:+d},{shadow:+d}",
                         max_pk=CORR_MAX_PK)
    d["center"]["gain_db"] = round(base["center"]["gain_db"] + g, 1)
    d["center"]["filters"] = list(base["center"]["filters"]) + [[f.kind, f.fc, f.gain, f.q] for f in flts]
    return d


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    sofa = sys.argv[1]
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "assets" / "spatial" / "virtual_speakers.json"
    ir, pos, fs = read_sofa(sofa)
    df = [diffuse_field_db(ir, pos, fs, e) for e in (0, 1)]
    paths = {"ipsi": [], "contra": []}
    delays = []
    for az, ipsi_ear in ((ANGLE, 0), (360 - ANGLE, 1)):         # 왼쪽 스피커(+30) → 왼쪽 귀가 같은 쪽
        i = nearest(pos, az)
        contra_ear = 1 - ipsi_ear
        for name, ear in (("ipsi", ipsi_ear), ("contra", contra_ear)):
            fr, p = mag_on_grid(ir[i, ear], fs)
            paths[name].append(to_grid(fr, 10 * np.log10(p + 1e-30)) - df[ear])
        delays.append(onset_delay_us(ir[i, ipsi_ear], ir[i, contra_ear], fs))
    delay_us = float(np.mean(delays))
    print(f"ITD(반대쪽 귀 지연): {delays[0]:.0f} / {delays[1]:.0f} μs → {delay_us:.0f} μs")
    tg = {k: low_blend(smooth_oct(np.mean(v, axis=0))) for k, v in paths.items()}
    # 같은 쪽 경로를 기준(1kHz 아래 평균 0)으로 두 경로를 같이 옮김 — 크기 차이(ILD)는 그대로
    ref = float(np.mean(tg["ipsi"][(GRID > 200) & (GRID < 1000)]))
    tg = {k: low_blend(v - ref) for k, v in tg.items()}
    model = {"angle": ANGLE, "delay_us": round(delay_us, 1), "source": "5128 HRIR (free field, ±30°), DF-normalized"}
    for k in ("ipsi", "contra"):
        g, flts, _ = fit_iir(tg[k], k)
        model[k] = {"gain_db": g, "filters": [[f.kind, f.fc, f.gain, f.q] for f in flts]}
    # 가운데 소리 보정: 실제로 쓸 IIR 로 L=R 일 때 귀에 오는 소리(복소 합)를 계산 → 그 반대
    from app.core.spatial import SpatialModel
    m = SpatialModel.from_dict(model)
    # 500Hz 아래 = 실제 합(같은 위상으로 더해져 +6dB) · 1kHz 위 = 파워 합. 실제 합을 1~3kHz 까지 그대로 맞추면
    # 콤필터 첫 골(1/(2·ITD) ≈ 1.7kHz)을 +15dB 로 메워서 한쪽으로 쏠린 소리가 거칠어짐 (실제 스피커에서도 생기는 골)
    center_now = center_now_db(m)
    target = -smooth_oct(center_now, 1 / 3)
    g, flts, _ = fit_iir(target, "center")
    model["center"] = {"gain_db": g, "filters": [[f.kind, f.fc, f.gain, f.q] for f in flts]}
    m = SpatialModel.from_dict(model)
    left = center_now_db(m) + m.center_db(GRID)
    print(f"가운데 소리 (보정 후, 귀): 100Hz {np.interp(100, GRID, left):+.2f} · 1k {np.interp(1000, GRID, left):+.2f} · "
          f"3k {np.interp(3000, GRID, left):+.2f} · 10k {np.interp(10000, GRID, left):+.2f} dB")
    model = add_bass_keep(model)
    m = SpatialModel.from_dict(model)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(model, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"최악 헤드룸(같은 위상으로 더해질 때, 44.1k·48k·96k): +{m.headroom_all_db():.1f} dB")
    hf_report(m)
    print("저장:", out)


if __name__ == "__main__":
    main()
