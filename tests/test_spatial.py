"""가상 음장 (가상 스피커 IIR · 방 울림 · 내보내기)."""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.spatial import SpatialProcessor, default_model, make_processor, room_ir, true_stereo_paths  # noqa: E402
from app.core.filters import Biquad  # noqa: E402
from app.core.fr import GRID  # noqa: E402

M = default_model()
EQ = [Biquad("PK", 3000, 4.0, 1.0), Biquad("LSC", 105, 5.0, 0.7)]


def _band_db(h, fs, f0, f1):
    n = 1 << 16
    fr = np.fft.rfftfreq(n, 1 / fs)
    H = np.abs(np.fft.rfft(h, n))
    return 10 * np.log10(np.mean(H[(fr >= f0) & (fr <= f1)] ** 2))


def test_model_shape():
    assert M is not None, "assets/spatial/virtual_speakers.json"
    assert 250 < M.delay_us < 340, M.delay_us                       # ±30° ITD
    for p in (M.ipsi, M.contra, M.center):
        assert len(p.filters) <= 16                                  # 맞춘 15개 + 반대쪽 경로 극저역 셸프
        assert all((f.kind, f.fc, f.gain, f.q) == ("LSC", 80.0, -20.0, 1.0)          # 극저역 살리기 셸프
                   or (abs(f.gain) <= 15.05 and 0.39 <= f.q <= 6.01) for f in p.filters)
    # 크기 차이(ILD): 저역은 거의 없고 고역으로 갈수록 커짐
    ild = lambda f: float(20 * np.log10(np.abs(M.ipsi.response(np.array([f]))[0]) / np.abs(M.contra.response(np.array([f]))[0])))  # noqa: E731
    # 200~300Hz 는 크기 차이 거의 없음 (그 아래는 극저역 살리기로 반대쪽 경로를 일부러 줄임)
    assert abs(ild(250)) < 1.5 and 3 < ild(1000) < 10 and ild(5000) > 8, (ild(250), ild(1000), ild(5000))
    assert ild(40) > 15                                              # 극저역은 거의 안 섞음
    assert 0 <= M.headroom_db() < 6


def test_center_is_transparent():
    """가운데 소리(L=R): 500Hz 아래 실제 합, 1kHz 위 파워 합이 ±1dB 안 (켜도 음색·크기가 그대로)."""
    t = np.clip((np.log10(GRID) - np.log10(500)) / (np.log10(1000) - np.log10(500)), 0, 1)
    tot = (1 - t) * M.center_sum_db(GRID) + t * M.power_sum_db(GRID) + M.center_db(GRID)
    # 설계 기준 = 1/3 옥타브 (남의 귓바퀴 좁은 굴곡은 일부러 따라가지 않음)
    lg = np.log2(GRID)
    sm = np.array([tot[np.abs(lg - x) <= 1 / 6].mean() for x in lg])
    sel = (GRID >= 30) & (GRID <= 16000)
    assert np.max(np.abs(sm[sel])) < 1.0, float(np.max(np.abs(sm[sel])))
    assert np.max(np.abs(tot[sel])) < 2.0, float(np.max(np.abs(tot[sel])))


def test_no_ultrasonic_peak():
    """20kHz 위(나이퀴스트까지) 솟음 없음 — EqualizerAPO 피크·프리앰프 여유를 잡아먹지 않게 (예전 +11dB)."""
    for fs in (44100, 48000, 96000):
        assert M.headroom_db(fs=fs) < 4.5, (fs, M.headroom_db(fs=fs))
        top = M.headroom_db(np.geomspace(20000.0, 0.48 * fs, 200), fs)
        assert top <= M.headroom_db(np.geomspace(20.0, 20000.0, 800), fs) + 0.5, (fs, top)


def test_processor_block_and_delay():
    x = np.random.default_rng(0).standard_normal((9000, 2)) * 0.1
    a = M.process(x)
    p = SpatialProcessor(M)
    b = np.concatenate([p.process(x[i:i + 333]) for i in range(0, len(x), 333)])
    assert np.max(np.abs(a - b)) < 1e-12, "블록으로 나눠도 같은 결과"
    h = true_stereo_paths(M, 48000, 2048)
    d = M.delay_samples(48000)
    assert np.argmax(np.abs(h[:, 0, 1])) >= d and np.argmax(np.abs(h[:, 0, 0])) < d, "반대쪽 귀가 늦게"
    assert np.allclose(h[:, 0, 0], h[:, 1, 1]) and np.allclose(h[:, 0, 1], h[:, 1, 0]), "좌우 대칭"
    # 한쪽(왼쪽)만 소리: 1kHz 위 오른쪽 귀가 확실히 작음
    assert _band_db(h[:, 0, 0], 48000, 2000, 8000) - _band_db(h[:, 0, 1], 48000, 2000, 8000) > 6


def test_room():
    for fs in (44100, 48000):
        r = room_ir(fs)
        assert r.shape[1:] == (2, 2) and np.all(np.isfinite(r))
        # 직접음(0dB) 대비 확실히 작고, 150Hz 아래는 거의 없음
        assert -12 < _band_db(r[:, 0, 0], fs, 300, 3000) < -4
        assert _band_db(r[:, 0, 0], fs, 20, 60) < -20
        # 네 경로가 서로 다름 (무상관 꼬리)
        c = np.corrcoef(r[int(0.05 * fs):, 0, 0], r[int(0.05 * fs):, 1, 0])[0, 1]
        assert abs(c) < 0.2, c
    x = np.random.default_rng(1).standard_normal((4800, 2)) * 0.1
    a = make_processor(M, 48000, room=True)
    b = make_processor(M, 48000, room=True)
    ya = a.process(x)
    yb = np.concatenate([b.process(x[i:i + 512]) for i in range(0, len(x), 512)])
    assert np.max(np.abs(ya - yb)) < 1e-9


def test_reverb_keeps_tone_and_headroom():
    """리버브를 켜도 가운데 소리 음색이 크로스피드만 켰을 때와 ±1dB 안 · 프리앰프 여유는 리버브까지 포함."""
    from app.core.spatial import headroom_db, reverb_paths
    fs, n = 48000, 1 << 15
    fr = np.fft.rfftfreq(2 * n, 1 / fs)

    def tone(room):
        h = true_stereo_paths(M, fs, n, room)
        p = np.abs(np.fft.rfft(h[:, 0, 0], 2 * n)) ** 2 + np.abs(np.fft.rfft(h[:, 1, 0], 2 * n)) ** 2
        return np.array([10 * np.log10(np.mean(p[(fr > f / 1.26) & (fr < f * 1.26)])) for f in (300, 1000, 3000, 6000, 10000, 15000)])

    assert np.max(np.abs(tone(True) - tone(False))) < 1.0, tone(True) - tone(False)
    assert headroom_db(M, True) >= headroom_db(M) > 0
    # 리버브 FIR = 크로스피드 IIR 에 '더하는' 몫: 첫 반사(9ms) 앞쪽은 거의 비어 있음 (음색 맞춤만)
    rv = reverb_paths(M, fs)
    assert np.max(np.abs(rv[:int(0.008 * fs), 0, 0])) < 0.2


def test_reverb_amount():
    """리버브 양 %: 많을수록 리버브 에너지·여유가 커지고, 0% 는 끔."""
    from app.core.spatial import headroom_db, make_processor, reverb_paths, room_amount, room_drr_db, SpatialProcessor
    assert room_amount(False) == 0 and room_amount(True) == 50 and room_amount(20) == 20
    assert room_drr_db(100) == 9.0 and room_drr_db(50) == 15.0 and room_drr_db(0) == 21.0
    assert isinstance(make_processor(M, 48000, 0), SpatialProcessor)
    tail = lambda a: float(np.sum(reverb_paths(M, 48000, a)[int(0.03 * 48000):, 0, 0] ** 2))  # noqa: E731
    assert tail(20) < tail(50) < tail(100)
    assert 10 * np.log10(tail(100) / tail(50)) > 4, "50% → 100% 면 6dB 쯤 커짐"
    assert headroom_db(M, 20) <= headroom_db(M, 100) + 1e-9


def test_apo_text():
    from app.core.export import equalizer_apo_text
    plain = equalizer_apo_text(EQ, "x")
    txt = equalizer_apo_text(EQ, "x", spatial=M)
    assert "Copy: XL=R XR=L" in txt and "Copy: L=L+XL R=R+XR" in txt and "Delay: 0.296 ms" in txt.replace("0.295", "0.296")
    pre = lambda t: float(next(l for l in t.splitlines() if l.startswith("Preamp:")).split()[1])  # noqa: E731
    from app.core.spatial import eq_preamp_db
    assert pre(txt) == eq_preamp_db(EQ, M) < pre(plain), (pre(txt), pre(plain))
    # EQ 피크 + 크로스피드 피크를 따로 더한 것보다 덜 깎음 (서로 다른 주파수)
    assert pre(txt) >= pre(plain) - M.headroom_all_db() - 0.05
    nums = [int(l.split(":")[0].split()[1]) for l in txt.splitlines() if l.startswith("Filter ")]
    assert nums == list(range(1, len(nums) + 1)), "필터 번호 이어짐"
    assert txt.index("Copy: L=L+XL") < txt.index("# Headphone EQ"), "가상 스피커 → 헤드폰 EQ"
    assert all(ord(c) < 128 for c in txt)


def test_true_stereo_ir_matches_processing():
    """4채널 IR 로 컨볼루션한 결과 = 가상 스피커 처리 → EQ (프리앰프만 다름)."""
    from scipy.signal import fftconvolve, sosfilt
    from app.core.export import true_stereo_ir
    from app.core.filters import chain_sos
    fs = 48000
    ir, pre = true_stereo_ir(EQ, fs, None, M, room=False)
    assert ir.shape[1] == 4 and pre < -5
    x = np.random.default_rng(2).standard_normal((6000, 2)) * 0.1
    y_ir = np.stack([fftconvolve(x[:, 0], ir[:, 0]) + fftconvolve(x[:, 1], ir[:, 2]),
                     fftconvolve(x[:, 0], ir[:, 1]) + fftconvolve(x[:, 1], ir[:, 3])], axis=1)[:6000]
    y = sosfilt(chain_sos(EQ, fs), M.process(x), axis=0) * 10 ** (pre / 20)
    assert np.max(np.abs(y_ir - y)) < 1e-3 * np.max(np.abs(y)), np.max(np.abs(y_ir - y))
    ir_r, pre_r = true_stereo_ir(EQ, 44100, None, M, room=True)
    assert ir_r.shape[0] >= int(0.4 * 44100) and pre_r > pre - 3, (pre_r, pre)


def test_wav_for_equalizer_apo(tmp=None):
    """크로스피드 WAV: 입력 L·R 용 스테레오 2개 + txt. 4경로를 Copy 로 걸면 = true stereo IR."""
    import tempfile
    import soundfile as sf
    from app.core.export import true_stereo_ir, write_convolution_wavs
    d = Path(tempfile.mkdtemp())
    paths = write_convolution_wavs(d, "x", EQ, [48000], spatial=M, stem="xf")
    assert [p.name for p in paths] == ["xf_fromL.wav", "xf_fromR.wav", "xf EqualizerAPO.txt"]
    ir, _ = true_stereo_ir(EQ, 48000, None, M)
    l, _ = sf.read(str(d / "xf_fromL.wav"))
    r, _ = sf.read(str(d / "xf_fromR.wav"))
    assert np.allclose(l, ir[:, 0:2]) and np.allclose(r, ir[:, 2:4])
    assert np.allclose(l[:, 0], r[:, 1], atol=1e-6), "좌우 대칭"
    txt = (d / "xf EqualizerAPO.txt").read_text(encoding="utf-8")
    assert all(ord(c) < 128 for c in txt) and txt.index("XLL XLR") < txt.index("xf_fromL.wav") < txt.index("XRL XRR")
    assert [p.name for p in write_convolution_wavs(d, "x", EQ, [44100, 48000], stem="n")] == ["n_44100.wav", "n_48000.wav"]


def test_bundle_has_no_spatial():
    """폰으로 주고받기: 크로스피드·리버브는 측정과 무관한 고정 필터라 폰 앱에 내장 → 묶음엔 넣지 않음."""
    from app.core.mobile import build_bundle
    b, w = build_bundle("x", "IEM", "t", EQ, rates=(48000,))
    assert "spatial" not in b and set(w) == {48000}

def test_room_ir_scales_with_amount():
    """폰은 내장한 100% 방 IR 에 배율만 곱함 → room_ir(drr) 이 정확히 10^(-(drr-9)/20) 배여야 함 (초기 반사·꼬리 같이)."""
    from app.core.spatial import ROOM_DRR_DB, room_drr_db
    r100 = room_ir(48000, 7, ROOM_DRR_DB)
    for a in (0, 30, 75):
        drr = round(room_drr_db(a), 3)
        assert np.allclose(room_ir(48000, 7, drr), r100 * 10 ** (-(drr - ROOM_DRR_DB) / 20), atol=1e-12)


# ---------- 머리 크기 맞춤 ----------
def _center_flat(m):
    t = np.clip((np.log10(GRID) - np.log10(500)) / (np.log10(1000) - np.log10(500)), 0, 1)
    tot = (1 - t) * m.center_sum_db(GRID) + t * m.power_sum_db(GRID) + m.center_db(GRID)
    lg = np.log2(GRID)
    sm = np.array([tot[np.abs(lg - x) <= 1 / 6].mean() for x in lg])
    sel = (GRID >= 30) & (GRID <= 16000)
    return float(np.max(np.abs(sm[sel]))), float(np.max(np.abs(tot[sel])))


def test_head_variants():
    """24개 모두: 너비 = 48kHz 한 샘플씩 · 그림자 = 1.5dB 씩, 같은 쪽 경로는 그대로, 가운데 소리 투명 (기본과 같은 기준)."""
    from app.core.spatial import HEAD_STEPS, head_model
    assert head_model(0, 0) is M
    for w in HEAD_STEPS:
        for s in HEAD_STEPS:
            v = head_model(w, s)
            assert v is not None
            assert v.delay_samples(48000) == M.delay_samples(48000) + w, (w, s)
            assert abs(v.contra.gain_db - (M.contra.gain_db + 1.5 * s)) < 0.011, (w, s)
            assert v.ipsi.to_dict() == M.ipsi.to_dict()
            assert len(v.center.filters) <= 15
            sm, raw = _center_flat(v)
            assert sm < 1.0 and raw < 2.0, (w, s, sm, raw)
            assert 0 <= v.headroom_db() < 6


def test_bass_kept():
    """극저역: 좌우가 다른 저음(무상관)·반대 위상 저음이 크로스피드로 사라지지 않음 (예전: -3dB · -27dB).
    160Hz 위 무상관 소리는 예전 모델과 같게 (반대쪽 경로 로우셸프가 위로 번지지 않게)."""
    from app.core.spatial import HEAD_STEPS, head_model
    f = np.array([20.0, 30.0, 40.0, 60.0])
    for w in HEAD_STEPS:
        for s in HEAD_STEPS:
            m = head_model(w, s)
            unc = np.interp(f, GRID, m.power_sum_db(GRID) + m.center_db(GRID))
            assert np.all(unc > -1.5), (w, s, unc)
            d = m.delay_samples(48000) / 48000
            side = np.abs(m.ipsi.response(f, 48000) - m.contra.response(f, 48000) * np.exp(-2j * np.pi * f * d))
            side_db = 20 * np.log10(side) + m.center.response_db(f, 48000) if hasattr(m.center, "response_db") else                 20 * np.log10(side * np.abs(m.center.response(f, 48000)))
            assert np.all(side_db > -3.0), (w, s, side_db)


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"OK   {name}")
            except Exception as e:  # noqa: BLE001
                fails += 1
                import traceback
                traceback.print_exc()
                print(f"FAIL {name}: {e}")
    print("모두 통과" if not fails else f"{fails}개 실패")
    sys.exit(1 if fails else 0)

