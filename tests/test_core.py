"""핵심 계산 검증. 실행: python -m pytest tests  또는  python tests/test_core.py"""
import json
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.filters import Biquad, chain_response_db, chain_sos, preamp_for  # noqa: E402
from app.core.fr import GRID, read_fr_text, to_grid, load_on_grid, smooth  # noqa: E402
from app.core.targets import Pref, MOA_AVG, personal_target, scan_targets, tilt_curve  # noqa: E402
from app.core.fitting import fit_peq, AutoEQSettings, q_max  # noqa: E402
from app.core.calibration import Staircase, EarOffsets, CAL_STEPS  # noqa: E402
from app.core.export import equalizer_apo_text, graphic_eq_text, final_filters  # noqa: E402
from app.core.profile import Profile, save_profile, load_profile  # noqa: E402

DF_PATH = ROOT / "assets" / "targets" / "5128" / "IEM" / "5128 DF Target.txt"
# Squiglink 에서 받은 Harman 2025 MoA Average 파일 (저장소에 넣지 않음): 환경 변수나 저장소 최상위 'HARMAN MOA.txt'
import os  # noqa: E402
HARMAN_PATH = Path(os.environ.get("DDALKKAK_HARMAN_MOA", ROOT / "HARMAN MOA.txt"))


def test_parser_variants():
    txt = "* REW\nFrequency,dB\n20, 1.0\n20.5\t1.1\n21 1.2 0.0\n" + "\n".join(
        f"{20 * 1.1 ** i:.3f};{i / 10}" for i in range(3, 80))
    f, d = read_fr_text(txt)
    assert f[0] == 20 and d[0] == 1.0 and len(f) == 80
    assert np.all(np.diff(f) > 0)


def test_grid_matches_squiglink():
    f = np.loadtxt(DF_PATH)[:, 0]
    assert len(GRID) == len(f) and np.allclose(GRID, f, rtol=1e-9)


def test_harman_moa_reproduction():
    """DF + 평균 프리셋 필터(논문 셸프 그대로) == Harman 2025 MoA Average (18k 이하, 레벨 오프셋 제외)"""
    if not HARMAN_PATH.exists():
        print("  (Harman 파일 없음 — 건너뜀)")
        return
    df = load_on_grid(DF_PATH)
    h = load_on_grid(HARMAN_PATH)
    mine = personal_target(df, Pref(*MOA_AVG))
    d = (mine - h)[GRID < 18500]
    d -= d.mean()
    rms = float(np.sqrt(np.mean(d ** 2)))
    print(f"  Harman MoA 재현 RMS 오차: {rms:.3f} dB, 최대 {np.abs(d).max():.2f} dB")
    assert rms < 0.1 and np.abs(d).max() < 0.25, "12kHz 위도 원본과 같아야 함 (초고역 되돌림 없음)"


def test_shelf_matches_scipy():
    from scipy.signal import sosfreqz
    flt = [Biquad("LSC", 164, 5.6, 0.4), Biquad("HSC", 4304, -1.8, 0.41), Biquad("PK", 3000, 2, 2)]
    w, h = sosfreqz(chain_sos(flt), worN=GRID, fs=48000)
    assert np.allclose(20 * np.log10(abs(h)), chain_response_db(flt, GRID), atol=1e-6)


def _fake_iem(df):
    rng = np.random.default_rng(1)
    m = df.copy()
    m += chain_response_db([Biquad("LSC", 120, 3.0, 0.7), Biquad("PK", 5500, -5, 3),
                            Biquad("PK", 8200, 7, 5), Biquad("PK", 2500, 2.5, 1.5)], GRID)
    m[GRID > 12000] -= (np.log2(GRID[GRID > 12000] / 12000)) * 10
    m += smooth(rng.normal(0, 0.8, len(GRID)), 24)
    return m + 7.3   # 레벨 다름


def test_fit_quality():
    df = load_on_grid(DF_PATH)
    meas = _fake_iem(df)
    r = fit_peq(meas, df)
    print(f"  피팅 오차: {r.error_before:.2f} → {r.error_after:.2f} dB, 필터 {len(r.filters)}개")
    for f in r.filters:
        print(f"    {f.kind:3s} {f.fc:8.1f} Hz {f.gain:+5.1f} dB Q {f.q:.2f}")
    assert r.error_after < 0.8
    assert r.error_after < r.error_before / 3
    s = AutoEQSettings()
    for f in r.filters:
        assert s.g_lo <= f.gain <= s.g_hi
        assert s.q_lo - 0.01 <= f.q <= s.q_hi + 0.01, f
        assert s.f_lo <= f.fc <= s.f_hi, f
        if f.fc > 5000:
            assert abs(f.gain) <= 8.0, f


def test_fit_total_and_sub_bass_caps():
    """
    게인 상한은 합계 한도(기기 보정 + 다른 단계), 극저역(40Hz 아래) 부스트는 +6 까지.
    예: 오픈형 헤드폰(극저역 롤오프) + 취향 저음 +8.6 → 예전엔 20Hz 에서 합계 +16dB.
    """
    from app.core.filters import PREAMP_GRID
    from app.core.fitting import SUB_BOOST_MAX
    from app.core.targets import BASS_FC, BASS_Q
    df = load_on_grid(DF_PATH)
    roll = df - np.clip(np.log2(80 / GRID), 0, None) * 12            # 80Hz 아래 옥타브당 -12dB
    at = lambda r, f, hz: float(np.interp(np.log10(hz), np.log10(f), r))
    # 다른 단계 없음: 극저역은 +6 언저리까지만
    r = fit_peq(roll, df)
    dev = chain_response_db(r.filters, PREAMP_GRID)
    assert dev[PREAMP_GRID < 40].max() <= SUB_BOOST_MAX + 0.5, dev[PREAMP_GRID < 40].max()
    # 취향 저음 +8.6 이 얹히면 합계가 +12 를 넘지 않게 기기 보정이 줄어듦
    pref = [Biquad("LSC", BASS_FC, 8.6, BASS_Q)]
    extra = chain_response_db(pref, GRID)
    r2 = fit_peq(roll, df, extra_db=extra)
    tot = chain_response_db(r2.filters + pref, PREAMP_GRID)
    assert tot.max() <= 12.0 + 0.3, (tot.max(), PREAMP_GRID[tot.argmax()])
    assert at(chain_response_db(r2.filters, PREAMP_GRID), PREAMP_GRID, 20) < at(dev, PREAMP_GRID, 20)
    # 극저역 말고는 예전처럼 잘 맞춤
    assert r2.error_after < r2.error_before / 3
    # 취향 차이로 저음 +3 을 얹으면(pref_db) 극저역 합계는 취향 전과 같고, 80Hz 위만 취향만큼 올라감 (롤오프를 더 안 메움)
    p3 = [Biquad("LSC", BASS_FC, 3.0, BASS_Q)]
    p3db = chain_response_db(p3, GRID)
    r3 = fit_peq(roll, df, extra_db=p3db, pref_db=p3db)
    tot3 = chain_response_db(r3.filters + p3, PREAMP_GRID)
    assert abs(at(tot3, PREAMP_GRID, 20) - at(dev, PREAMP_GRID, 20)) < 1.0, (at(tot3, PREAMP_GRID, 20), at(dev, PREAMP_GRID, 20))
    assert at(tot3, PREAMP_GRID, 150) > at(dev, PREAMP_GRID, 150) + 1.0, "80Hz 위는 취향만큼 올라감"


def test_fit_high_boost_caps():
    """
    2kHz 위 부스트: 넓게 모자란 부분은 +6 까지, 넓은 추세보다 더 메우는 좁은 골은 +3 까지. 깎기는 제한 없음.
    (예전: 2~6kHz 는 +12 까지 — 온이어 헤드폰의 좁은 측정 골을 +12 Q3 로 메우고 옆 필터와 싸움)
    """
    from app.core.fitting import HIGH_BOOST_MAX
    df = load_on_grid(DF_PATH)
    at = lambda r, hz: float(np.interp(np.log10(hz), np.log10(GRID), r))
    # 좁고 깊은 골 (3.8k -12dB Q3) + 옆 피크
    m1 = df + chain_response_db([Biquad("PK", 3800, -12, 3), Biquad("PK", 4700, 8, 3)], GRID)
    eq1 = chain_response_db(fit_peq(m1, df).filters, GRID)
    assert eq1[GRID > 2000].max() <= HIGH_BOOST_MAX + 0.3
    assert at(eq1, 3800) < 7.0, "좁은 골을 다 메우지 않음 (필요량 +8.7)"
    assert at(eq1, 4700) < -2.0, "피크 깎기는 그대로"
    # 넓게 어두운 리시버 (2.5k 위 옥타브당 -4dB): 넓은 부족분은 +6 근처까지 채움
    m3 = df - np.clip(np.log2(GRID / 2500), 0, None) * 4
    eq3 = chain_response_db(fit_peq(m3, df).filters, GRID)
    assert at(eq3, 7000) > 4.5 and eq3[GRID > 2000].max() <= HIGH_BOOST_MAX + 0.3
    # 저역 좁은 딥(패드 공진 등, 200Hz -10 Q4): 추세 +3 언저리까지만. 넓게 빠진 저음은 그대로 채움
    m5 = df + chain_response_db([Biquad("PK", 200, -10, 4)], GRID)
    eq5 = chain_response_db(fit_peq(m5, df).filters, GRID)
    assert at(eq5, 200) < 5.5, at(eq5, 200)
    m6 = df + chain_response_db([Biquad("LSC", 150, -5, 0.7)], GRID)
    eq6 = chain_response_db(fit_peq(m6, df).filters, GRID)
    assert at(eq6, 80) > 3.5, at(eq6, 80)
    # 깎는 쪽: 좁은 피크 +10 은 그대로 깎음
    m4 = df + chain_response_db([Biquad("PK", 3000, 10, 3)], GRID)
    eq4 = chain_response_db(fit_peq(m4, df).filters, GRID)
    assert at(eq4, 3000) < -7.0


def test_preamp_covers_below_20hz():
    """저음 셸프는 20Hz 아래에서도 올라감 → 프리앰프는 10Hz 부터 보고, 0.1dB 단위로 내림 (EqualizerAPO 클리핑 경고 방지)."""
    from app.core.filters import PREAMP_GRID
    fl = [Biquad("LSC", 33.1, 9.3, 0.76), Biquad("LSC", 164, 8.6, 0.4), Biquad("PK", 3827, 12.0, 3.0)]
    peak = chain_response_db(fl, PREAMP_GRID).max()
    assert peak > chain_response_db(fl, GRID).max() + 1.0           # 20Hz 부터만 보면 1dB 넘게 모자람
    pre = preamp_for(fl)
    assert peak + pre <= 1e-9 and peak + pre > -0.11
    line = equalizer_apo_text(fl).splitlines()[1]
    assert float(line.split()[1]) == pre, line


def test_fit_no_twin_filters():
    """
    같은 필터 두 개(종류·주파수·Q 같음)가 나오면 안 됨. 원인: L2 게인 규제는 필터 하나를 똑같은 두 개로 나누면
    규제가 절반이라(응답 차이 0.005dB) 쌍둥이로 가기 쉬움 + Q 상한에 막힌 자리에 피크를 계속 추가함.
    """
    from app.core.fitting import _merge_twins, MERGE_OCT
    from app.core.filters import Biquad as B
    df = load_on_grid(DF_PATH)
    rng = np.random.default_rng(7)
    meas_list = [_fake_iem(df)]
    for k in range(4):
        fl = [B("PK", float(np.exp(rng.uniform(np.log(100), np.log(10000)))), rng.uniform(-6, 6), rng.uniform(1, 5))
              for _ in range(5)]
        meas_list.append(df + chain_response_db(fl, GRID) + smooth(rng.normal(0, 0.5, len(GRID)), 6))
    for m in meas_list:
        r = fit_peq(m, df)
        fl = r.filters
        for i in range(len(fl)):
            for j in range(i + 1, len(fl)):
                a, b = fl[i], fl[j]
                twin = a.kind == b.kind and abs(np.log2(a.fc / b.fc)) < 1 / 6 and abs(np.log(a.q / b.q)) < 0.25
                assert not twin, (a, b)
        assert r.error_after < r.error_before / 3
    # 합치기: 같은 종류·가까운 주파수·비슷한 Q 만, 게인은 더함
    p = np.array([np.log10(1000), 2.0, 0.0, np.log10(1000 * 2 ** (MERGE_OCT / 2)), 1.5, 0.02,
                  np.log10(1000), 3.0, 0.0, np.log10(4000), 1.0, 0.0])
    q, k = _merge_twins(p, ["PK", "PK", "HSC", "PK"])
    assert k == ["PK", "HSC", "PK"] and abs(q[1] - 3.5) < 1e-9


def _run(sc, true):
    """가상의 사용자: 정답에 가까운 쪽, 거리가 같으면 '차이 없음'."""
    pairs = []
    while not sc.done:
        a, b = sc.value_a, sc.value_b
        pairs.append(tuple(sorted((a, b))))
        da, db = abs(a - true), abs(b - true)
        sc.choose("same" if abs(da - db) < 1e-6 else ("A" if da < db else "B"))
    return pairs


def test_staircase():
    # 첫 판은 0 vs +3, 0 이 이기면 0 vs -3
    sc = Staircase(-6, 6, rng=random.Random(3))
    assert sorted(sc.pair) == [0, 3]
    assert sorted(Staircase(-2, 2, steps=(2.0, 1.0)).pair) == [0, 2]
    assert all((c.lo, c.hi) == (-6, 3) for c in CAL_STEPS if c.key in ("6k", "8k", "10k")), "피크는 -6dB 까지"
    assert [c.key for c in CAL_STEPS] == ["3.5k", "6k", "8k", "10k", "fill", "air"]
    e35 = CAL_STEPS[0]
    assert (e35.kind, e35.fc, e35.q, e35.lo, e35.hi, e35.band, e35.ref) == ("PK", 3500, 1.4, -6, 3, 3500, 1000.0)
    assert not e35.movable and not e35.free and not e35.rough
    from app.core.bandmatch import BandStaircase
    b2 = BandStaircase(steps=(2.0, 1.0)); b2.choose("high"); assert b2.x == -2.0
    sc.choose("A" if sc.value_a == 0 else "B")
    assert sorted(sc.pair) == [-3, 0]
    # 예시: 최적점 +2 / +5 / 0 / -2
    for true, want, n_max in ((2, 2, 4), (5, 5, 4), (0, 0, 4), (-2, -2, 5), (2.2, 2, 4), (-4, -4, 5)):
        sc = Staircase(-6, 6, rng=random.Random(1))
        pairs = _run(sc, true)
        print(f"  계단법 정답 {true:+} → {sc.result:+} ({sc.rounds}회) {pairs}")
        assert abs(sc.result - want) <= 0.5 and sc.rounds <= n_max, (true, sc.result, pairs)
        # 간격은 3·2·1 만, 범위 안
        for lo_v, hi_v in pairs:
            assert hi_v - lo_v in (1, 2, 3) and -6 <= lo_v and hi_v <= 6
    # 같은 쌍은 다시 안 나옴 (이미 진 쪽은 다시 안 감)
    for true in np.arange(-6, 6.01, 0.5):
        pairs = _run(Staircase(-6, 4, rng=random.Random(2)), true)
        assert len(pairs) == len(set(pairs)), pairs
    # 피크 범위 -6..+4: 계속 올리면 +4 에서 멈춤
    sc = Staircase(-6, 4, rng=random.Random(5))
    while not sc.done:
        sc.choose("A" if sc.value_a > sc.value_b else "B")
    assert sc.result == 4.0
    # 차이 없음 = 중간으로, 간격 1 에서 차이 없음 = 끝
    s4 = Staircase(-6, 6); s4.choose("same")
    assert not s4.done and s4.current == 1.5
    while not s4.done:
        s4.choose("same")
    assert s4.done
    # 되돌리기 / 확정
    s5 = Staircase(-6, 6, rng=random.Random(1))
    p0 = s5.pair
    s5.choose("A"); s5.undo()
    assert s5.pair == p0 and s5.rounds == 0
    s5.choose("A"); v = s5.current
    s5.finish(); assert s5.done and s5.result == v
    s5.undo(); assert not s5.done


def test_export_and_preamp():
    filters = final_filters([Biquad("PK", 1000, 3, 1)], Pref(5.6, -1.8, 0).filters(),
                            EarOffsets({"6k": -2.0, "8k": 1.5}).filters())
    txt = equalizer_apo_text(filters, "test")
    print("  " + txt.replace("\n", "\n  "))
    assert txt.splitlines()[2].startswith("Preamp: -")
    assert "LSC Fc 164 Hz Gain 5.6 dB Q 0.40" in txt
    assert "PK Fc 3000" not in txt          # 0dB 필터는 빠짐
    pre = preamp_for(filters, GRID)
    assert np.max(chain_response_db(filters, GRID)) + pre <= 1e-6
    g = graphic_eq_text(filters)
    line = next(l for l in g.splitlines() if l.startswith("GraphicEQ: "))
    vals = [float(p.split()[1]) for p in line[len("GraphicEQ: "):].split(";")]
    assert all(ord(ch) < 128 for ch in txt + g), "APO 파일은 ASCII 만"
    assert max(vals) <= 0.0 and len(vals) == 127


def test_air_shelf_and_merge():
    # 논문 셸프 그대로: 고음 셸프는 초고역(18k~20k)까지 거의 다 걸림 (12kHz 되돌림 없음)
    f = np.array([4000.0, 8000.0, 18000.0, 20000.0])
    for t in (-4.8, -1.8, 4.0):
        r = chain_response_db(Pref(0, t, 0).filters(), f)
        assert abs(r[2] - t) < 0.15 * abs(t) and abs(r[3] - t) < 0.15 * abs(t) and abs(r[1]) > 0.4 * abs(t), (t, r)
    assert len(Pref(5.6, -1.8, 0).filters()) == 3 and not [x for x in Pref(5.6, -1.8, 0).filters() if x.fc == 12000]
    # 12k 셸프는 개인화 '초고역' 단계만
    flt = final_filters([], Pref(5.6, -1.8, 0).filters(), EarOffsets({"air": 2.0, "10k": -1.0}).filters())
    hsc = [x for x in flt if x.kind == "HSC" and x.fc == 12000]
    assert len(hsc) == 1 and abs(hsc[0].gain - 2.0) < 1e-6, hsc
    assert not [x for x in final_filters([], Pref(5, -3, 0).filters(), []) if x.fc == 12000]
    # 고역 합계 제한: 10k 포함, 올리는 쪽 +3 (고음 셸프 포함), 깎는 쪽 -5
    from app.core.calibration import HIGH_KEYS, CAL_STEPS as CS
    def boost(e, tr=0.0):
        flt = e.filters(treble_rel=tr) + ([Biquad("HSC", 4304, tr, 0.41)] if tr else [])
        r = chain_response_db(flt, GRID)
        return float(r[(GRID > 2500) & (GRID < 14000)].max())
    assert EarOffsets({"8k": 4, "10k": 4}).high_scale() < 1.0
    assert boost(EarOffsets({"6k": 2, "8k": 2, "10k": 4})) <= 3.05
    assert boost(EarOffsets({"6k": 2, "8k": 2, "10k": 4}), 1.5) <= 3.05          # 사용자 사례
    assert EarOffsets({"6k": 2}).high_scale(6.0) == 0.0                           # 고음만으로 이미 넘음
    assert EarOffsets({"6k": -4, "8k": -4}).high_scale(6.0) > 0.5                 # 깎는 건 허용
    assert EarOffsets({"air": 6}).high_scale() == 1.0
    assert all(st.band for st in CS), "개인화은 전부 크기 비교"


def test_bandmatch():
    from app.core.bandmatch import (BandStaircase, predicted_offset_db, filter_gain_for, pair_signal,
                                    phon_at, spl_for_phon, band_mean_db)
    # ISO 226: 1kHz 는 phon = SPL, 역변환 일치
    assert abs(phon_at(1000, 60) - 60) < 0.3
    for f in (6000, 8000, 10000, 12500):
        assert abs(phon_at(f, spl_for_phon(f, 50)) - 50) < 0.1
    # 곡선이 테스트 대역에서 +3 이면 예측 레벨은 3 dB 덜 틀어야 함
    z = np.zeros_like(GRID)
    c = z.copy(); c[(GRID > 6500) & (GRID < 9500)] = 3.0
    assert abs((predicted_offset_db(z, 8000, 60) - predicted_offset_db(c, 8000, 60)) - 3.0) < 0.1
    # 필터 게인 변환: 밴드 평균이 x 가 되는 게인 (셸프는 더 커짐)
    from app.core.filters import chain_response_db
    g = filter_gain_for("PK", 8000, 2.5, 8000, -3.0)
    assert abs(band_mean_db(chain_response_db([Biquad("PK", 8000, g, 2.5)], GRID), 8000) + 3.0) < 0.05
    assert abs(filter_gain_for("HSC", 12000, 0.71, 12500, 2.0)) > 2.5
    # 신호: 기준(통통통) → 쉼 → 테스트(통통통) → 긴 쉼, 테스트 레벨 반영
    from app.core.bandmatch import side_len, second_start, PULSES, PULSE_S
    x = pair_signal(8000, 6.0)[:, 0]
    n, g0 = side_len(), second_start()
    r = 20 * np.log10(np.sqrt(np.mean(x[g0:g0 + n] ** 2)) / np.sqrt(np.mean(x[:n] ** 2)))
    assert abs(r - 6.0) < 0.05
    seg = np.abs(x[:n]) > 1e-6                                     # 한쪽 = 짧게 3번 (사이에 쉼)
    starts = np.flatnonzero(seg[1:] & ~seg[:-1]) + 1
    assert PULSES == 3 and len(starts) + (1 if seg[0] else 0) == 3, starts
    assert x[n:g0].max() == 0 and len(x) - (g0 + n) > (g0 - n), "쌍 사이 쉼이 두 소리 사이보다 김"
    # 초고역은 기준 8kHz, 범위 -4..+4 (롤오프 리시버도 어느 정도 채울 수 있게)
    air = next(c for c in CAL_STEPS if c.key == "air")
    assert air.ref == 8000 and (air.lo, air.hi) == (-4, 4)
    assert abs(predicted_offset_db(c, 12500, 60, 8000) - predicted_offset_db(z, 12500, 60, 8000) - 3.0) < 0.1
    # 계단: 가상 청취자 (같은 크기 점 = t)
    for t in (-5.0, -2.0, 0.0, 0.5, 1.5, 4.0, 8.5):
        sc = BandStaircase()
        while not sc.done:
            d = sc.x - t
            sc.choose("high" if d > 0.25 else ("low" if d < -0.25 else "same"))
        print(f"  크기 비교 정답 {t:+} → {sc.result:+} ({sc.rounds}회)")
        assert abs(sc.result - t) <= 0.75 and sc.rounds <= 6, (t, sc.result, sc.history)
    sc = BandStaircase(); sc.choose("high"); assert sc.x == -3.0
    sc.undo(); assert sc.x == 0.0 and not sc.done
    sc.choose("low"); sc.finish(); assert sc.done and sc.result == 3.0
    # 2바퀴(무작위 시작)에서 '비슷해요'만 누르면: 예전엔 시작값(+2 등)이 그대로 결과 → 1바퀴 0 과 평균 +1
    # → 반대쪽에서 한 번 더 묻고, 거기서도 '비슷해요'면 가운데(0)
    for start in (-3.0, -2.0, 2.0, 3.0):
        for steps in ((3.0, 2.0, 1.0), (2.0,)):
            sc = BandStaircase(steps=steps, start=start)
            sc.choose("same")
            assert not sc.done and sc.x == -start, "반대쪽에서 한 번 더"
            sc.choose("same")
            assert sc.done and sc.result == 0.0, (start, steps, sc.result)
    # 진짜 같은 점이 +2 인 사람은 반대쪽에서 '앞이 더 커요' → 계단이 이어져 +2 근처로
    sc = BandStaircase(start=2.0)
    while not sc.done:
        d = sc.x - 2.0
        sc.choose("high" if d > 0.25 else ("low" if d < -0.25 else "same"))
    assert abs(sc.result - 2.0) <= 0.75, sc.history
    # 1바퀴(시작 0)는 '비슷해요' 한 번이면 끝, 되돌리기는 반대쪽 질문 전으로
    sc = BandStaircase(); sc.choose("same"); assert sc.done and sc.result == 0.0
    # 위·아래 두 계단 (개인화): 듣는 대로 답하면 같은 크기 점 근처로, 확정·되돌리기
    import random as _r
    from app.core.bandmatch import PairedBandStaircase
    for truth in (-4.0, -1.3, 0.0, 2.6, 5.0):
        for seed in range(6):
            sc = PairedBandStaircase(start=_r.Random(seed).choice((-3.0, 0.0, 2.0)), rng=_r.Random(seed))
            assert sorted(t.start for t in sc.tracks) == [sc.start - 2.0, sc.start + 2.0]
            n = 0
            while not sc.done and n < 40:
                d = sc.x - truth
                sc.choose("same" if abs(d) < 0.4 else ("high" if d > 0 else "low")); n += 1
            assert sc.done and abs(sc.result - truth) <= 1.0 and n <= 14, (truth, seed, sc.result, n)
            assert not sc.shaky, "한결같이 답하면 흔들림 아님"
    # 흔들림: 위 계단엔 -1, 아래 계단엔 -5 처럼 답함 → 두 결과가 2dB 넘게 다름. '여기서 확정'으로 끝내면 아님
    for seed in range(4):
        sc = PairedBandStaircase(rng=_r.Random(seed))
        while not sc.done:
            d = sc.x - (-1.0 if sc.cur == 0 else -5.0)
            sc.choose("same" if abs(d) < 0.4 else ("high" if d > 0 else "low"))
        assert sc.shaky, [t.result for t in sc.tracks]
        sc.undo(); sc.finish(); assert sc.done and not sc.shaky
    sc = PairedBandStaircase(rng=_r.Random(1))
    a = sc.cur; sc.choose("high"); assert sc.rounds == 1 and sc.tracks[a].rounds == 1
    sc.finish(); assert sc.done
    sc.undo(); assert not sc.done and sc.rounds == 1, "확정만 풀림"
    sc.undo(); assert sc.rounds == 0 and sc.cur == a and sc.tracks[a].x == sc.tracks[a].start
    sc.done = True; assert sc.done; sc.done = False; assert not sc.done
    from app.core.bandmatch import pair_signal as _ps, side_len as _sl, second_start as _s2
    k, k2 = _sl(), _s2()
    for tf in (False, True):
        y = _ps(6000.0, 6.0, test_first=tf)[:, 0]
        first = float(np.sqrt(np.mean(y[:k] ** 2))); last = float(np.sqrt(np.mean(y[k2:k2 + k] ** 2)))
        assert (first > last * 1.8) == tf, (tf, first, last)    # 테스트(+6dB)가 앞이면 앞이 큼
    sc = BandStaircase(start=3.0); sc.choose("same"); sc.undo(); assert sc.x == 3.0 and sc.rounds == 0


def test_bracket_ladder():
    """취향 사다리: 처음에 시작값 vs 위 / 시작값 vs 아래를 둘 다 → 판단 표대로. 화면 쪽 이름(pair 등)은 Staircase 와 같음."""
    from app.core.calibration import BracketLadder

    def run(answers: dict, start=2, n=4, seed=0):
        """answers: 방향(+1/-1) → 'nb' | 'avg' | 'same' (첫 단계), 그 뒤엔 'nb' 쪽(이웃)을 계속 고름."""
        sc = BracketLadder(n, start, random.Random(seed))
        guard = 0
        while not sc.done and guard < 20:
            guard += 1
            a, b = sc.pair
            if sc.inner is None:
                side = 1 if max(a, b) > sc.start else -1
                ans = answers[side]
                if ans == "same":
                    sc.choose("same")
                    continue
                want = max(a, b) if (ans == "nb") == (side > 0) else min(a, b)
            else:
                want = max(a, b) if answers.get("go", 1) > 0 else min(a, b)
            sc.choose("A" if a == want else "B")
        return sc.result, sc

    for seed in range(6):                                       # 순서가 무작위여도 결과는 같아야 함
        assert run({1: "avg", -1: "avg"}, seed=seed)[0] == 2      # 둘 다 평균 → 그대로
        assert run({1: "same", -1: "same"}, seed=seed)[0] == 2    # 둘 다 구분 안 됨 → 그대로 (예전: 2.5)
        assert run({1: "nb", -1: "nb"}, seed=seed)[0] == 2        # 모순 → 그대로
        assert run({1: "same", -1: "avg"}, seed=seed)[0] == 2.5   # 위는 괜찮고 아래는 싫음 → 중간
        assert run({1: "avg", -1: "same"}, seed=seed)[0] == 1.5
        assert run({1: "nb", -1: "avg", "go": 1}, seed=seed)[0] == 3      # 위로 계속 → 맨 위
        assert run({1: "avg", -1: "nb", "go": -1}, seed=seed)[0] == 0     # 아래로 계속 → 맨 아래
        assert run({1: "nb", -1: "same", "go": 1}, seed=seed)[0] == 3
    # 위로 갔다가 '시작값 쪽'은 이미 졌으니 다시 안 묻고, 한 칸 위에서 멈추고 싶으면 그 자리
    sc = BracketLadder(5, 1, random.Random(1))
    while sc.inner is None:
        a, b = sc.pair
        side = 1 if max(a, b) > sc.start else -1
        sc.choose("A" if a == (max(a, b) if side > 0 else sc.start) else "B")
    a, b = sc.pair
    assert set(sc.pair) == {2.0, 3.0}, sc.pair
    sc.choose("A" if a == 2.0 else "B")                         # 3 보다 2 가 좋음
    assert sc.done and sc.result == 2.0, (sc.pair, sc.result)
    # 끝에서 시작하면 한쪽만 비교
    sc = BracketLadder(4, 3, random.Random(0))
    assert set(sc.pair) == {3.0, 2.0}
    sc.choose("same"); assert sc.done and sc.result == 3.0
    # 되돌리기: 방향을 정한 직후 → 첫 단계 마지막 비교로
    sc = BracketLadder(4, 2, random.Random(3))
    first = sc.pair
    sc.choose("A" if sc.pair[0] == max(sc.pair) else "B")
    second = sc.pair
    sc.choose("A" if sc.pair[0] == max(sc.pair) else "B")        # 많은 쪽 둘 다 → 위로 계속
    assert sc.inner is not None or sc.done
    assert sc.undo() and sc.inner is None and sc.pair == second and sc.rounds == 1
    assert sc.undo() and sc.pair == first and sc.rounds == 0 and not sc.undo()
    # 확정: 아무것도 안 고르고 확정 = 시작값
    sc = BracketLadder(4, 2); sc.finish(); assert sc.done and sc.result == 2.0


def test_pref_levels():
    """취향 후보 값 = 프리셋 값 (가까운 건 합침), 결과는 가장 가까운 프리셋."""
    from app.core.targets import MOA_FAMILY, preset_levels, level_at
    bass = preset_levels([v[0] for _, v, _ in MOA_FAMILY])
    treble = preset_levels([v[1] for _, v, _ in MOA_FAMILY])
    assert bass == [2.0, 4.2, 5.6, 8.8] and treble == [-4.8, -3.4, -1.8, 0.0], (bass, treble)
    assert abs(level_at(bass, 1.5) - 4.9) < 1e-9 and level_at(bass, 3) == 8.8


def test_profile_roundtrip():
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    p = Profile(name="IE200 / 폼팁", device_fit=[Biquad("PK", 100, -2, 1, "기기 보정")],
                pref=Pref(5, -2, 0.5), ear=EarOffsets({"5k": -1.5}), measurement_db=[1.0, 2.0])
    path = save_profile(p, tmp)
    q = load_profile(path)
    assert q.name == p.name and q.pref == p.pref and q.ear.gains == p.ear.gains
    assert q.device_fit[0].fc == 100 and path.name == "IE200 _ 폼팁.json"


def test_scan_targets():
    # 내장 타겟만 보기: 실제 사용자 타겟 폴더(%APPDATA%)에 넣어 둔 내 타겟이 목록에 끼지 않게 빈 폴더로
    import tempfile
    from app.core import paths
    real = paths.user_targets_dir
    empty = Path(tempfile.mkdtemp())
    paths.user_targets_dir = lambda: empty
    try:
        t = scan_targets()
    finally:
        paths.user_targets_dir = real
    iem = [s.name for s in t[("5128", "IEM")]]
    hp = [s.name for s in t[("5128", "HP")]]
    print("  5128 이어폰:", iem, "/ 헤드폰:", hp)
    fam = ["Harman 2025 MoA Average", "C1 저음 조금 적게·고음 조금 어둡게", "C2 저음 적게·고음 밝게",
           "C3 저음 많이·고음 밝게", "C4 저음 많이·고음 어둡게"]
    assert iem == fam + ["5128 DF"]
    assert hp == fam + ["5128 DF"]
    c4 = t[("5128", "IEM")][4]
    assert c4.is_moa and c4.tilt_locked and c4.default_pref() == Pref(9.0, -4.8, 0.0) and "16.5%" in c4.tooltip
    moa, df = (t[("5128", "IEM")][i] for i in (0, 5))
    assert moa.is_moa and moa.tilt_locked and moa.default_tilt == 0 and moa.default_pref() == Pref(*MOA_AVG)
    assert df.is_df and not df.tilt_locked and df.default_tilt == -1.0 and df.default_pref() == Pref()
    # 높이 맞춤: 파일 기준이 달라도(REW 절대 음압 87dB 등) DF 와 같은 높이로 → 그래프 범위 안. DF 는 그대로
    from app.core.targets import TARGET_LEVEL_DB, _LEVEL_BAND
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    (tmp / "Loud Target.txt").write_text("\n".join(f"{f}\t{v + 81.0}" for f, v in zip(GRID, load_on_grid(DF_PATH))))
    from app.core.targets import TargetSpec
    loud = TargetSpec("711", "HP", "Loud", tmp / "Loud Target.txt", False)
    assert abs(loud.curve()[_LEVEL_BAND].mean() - TARGET_LEVEL_DB) < 1e-6
    assert np.allclose(np.diff(loud.curve()), np.diff(load_on_grid(DF_PATH))), "모양은 그대로"
    assert np.allclose(df.curve(), load_on_grid(df.path))
    # 틸트 -1 은 DF 만. 완성형 타겟(Harman 등)은 0 — 붙이면 저음·고음이 두 번 들어감
    assert all(s.default_tilt == (-1.0 if s.is_df and not s.is_moa else 0.0) for v in t.values() for s in v)
    # 다른 장비(711·GRAS)엔 MoA 프리셋이 없음 (5128 DF 기준 연구 값이라). 함께 넣은 Harman 타겟 등은 보통 타겟으로
    assert all(not s.is_moa for k, v in t.items() if k[0] != "5128" for s in v)


def test_warm_df_equals_df_tilt():
    """Squig 'WARM DF' (틸트 -1) 를 재현: 1k 기준 직선"""
    tc = tilt_curve(-1.0)
    assert abs(np.interp(np.log10(1000), np.log10(GRID), tc)) < 1e-9
    assert abs(tc[0] - (-np.log2(20 / 1000))) < 1e-9          # 20Hz: +5.64 dB
    assert abs(tc[-1] - (-np.log2(GRID[-1] / 1000))) < 1e-9


def test_fit_tilted_targets():
    """WARM(틸트 -1) / 밝은(+0.5) 타겟에서도 셸프 덕분에 잘 맞는지"""
    df = load_on_grid(DF_PATH)
    meas = _fake_iem(df)
    for tilt in (-1.0, -2.0, 0.5):
        r = fit_peq(meas, df + tilt_curve(tilt))
        print(f"  틸트 {tilt:+.1f}: {r.error_before:.2f} → {r.error_after:.2f} dB, 필터 {len(r.filters)}개 "
              f"({', '.join(f.kind for f in r.filters if f.kind != 'PK')})")
        assert r.error_after < 0.6


def test_autoeq_settings_respected():
    df = load_on_grid(DF_PATH)
    meas = _fake_iem(df)
    st = AutoEQSettings(f_lo=50, f_hi=10000, g_lo=-6, g_hi=4, q_lo=0.7, q_hi=1.5, n_filters=6)
    r = fit_peq(meas, df, st)
    print(f"  제한 설정 피팅: {r.error_before:.2f} → {r.error_after:.2f} dB, 필터 {len(r.filters)}개")
    assert len(r.filters) <= 6
    for f in r.filters:
        assert 50 <= f.fc <= 10000 and -6.05 <= f.gain <= 4.05, f
        assert 0.69 <= f.q <= 1.51, f
    # 설정 저장/복원과 이상값 보정
    st2 = AutoEQSettings.from_dict({"f_lo": 5, "f_hi": 99999, "q_lo": 3, "q_hi": 1, "n_filters": 99})
    assert st2.f_lo == 20 and st2.f_hi == 20000 and st2.q_hi > st2.q_lo and st2.n_filters == 30
    assert AutoEQSettings() == AutoEQSettings(20, 8000, -12, 12, 0.5, 3.0, 10)    # 6~8k 피크까지 보정
    s3 = AutoEQSettings()
    assert q_max(1000, s3) == 3.0 and q_max(9000, s3) == 2.0 and 2.0 < q_max(6000, s3) < 3.0


def test_disabled_filter_ignored():
    a = Biquad("PK", 1000, 6, 1)
    b = Biquad("PK", 1000, 6, 1, enabled=False)
    assert np.allclose(chain_response_db([a, b], GRID), chain_response_db([a], GRID))
    assert len(chain_sos([a, b])) == 1
    assert "Filter 2" not in equalizer_apo_text([a, b])


def test_pref_range_names():
    """C1~C4 이름은 평균 대비 (값은 DF 대비 — C2·C3 '고음 0' 은 평균(-1.8)보다 1.8dB 밝음)."""
    from app.core.targets import MOA_FAMILY, OLD_TARGET_NAMES
    avg_b, avg_t = MOA_AVG[0], MOA_AVG[1]
    word = {n: v for n, v, _ in MOA_FAMILY[1:]}
    for n, (b, t, _m) in word.items():
        assert ("밝게" in n) == (t > avg_t) and ("어둡게" in n) == (t < avg_t), n
        assert ("많이" in n) == (b > avg_b), n
    assert set(OLD_TARGET_NAMES.values()) == set(word), "예전 이름이 모두 지금 이름으로"
    # 좁은 범위 계단법: 들어가는 간격부터 (3, 2 는 안 들어감 → 1)
    s = Staircase(-1.0, 1.5)
    assert abs(s.value_a - s.value_b) == 1.0 and s.lo <= min(s.pair) and max(s.pair) <= s.hi


def test_sweep_estimate_assign():
    from app.core import sweep as sw
    # 슬라이더 ↔ 주파수 (로그 간격, 4k ~ 13k), ◀ ▶ 한 칸
    assert sw.slider_to_freq(0) == sw.SWEEP_LO and abs(sw.slider_to_freq(sw.SLIDER_N) - sw.SWEEP_HI) < 1e-6
    for f in (4000.0, 6000.0, 8800.0, 13000.0):
        assert abs(sw.slider_to_freq(sw.freq_to_slider(f)) / f - 1) < 0.002
    assert abs(sw.step_freq(8000.0, 1) / 8000.0 - 2 ** sw.FINE_OCT) < 1e-12 and sw.step_freq(12990.0, 5) == sw.SWEEP_HI
    # 표시 묶기: MERGE_OCT 안끼리 하나로 (기하 평균), 떨어진 곳은 따로
    got = sw.merge([7300.0, 7450.0, 7200.0])
    assert len(got) == 1 and abs(got[0] / 7316.0 - 1) < 0.01, got
    got = sw.merge([9100.0, 6200.0, 6300.0, 9000.0])
    assert len(got) == 2 and got[0] < got[1] and sw.merge([]) == []
    # 배정: 가까운 단계로, 너무 먼 곳은 무시, 붙으면 거리가 먼 쪽 취소
    steps = [("6k", 6000.0), ("8k", 8000.0), ("10k", 10000.0)]
    assert sw.assign([6800, 9300], steps) == {"6k": 6800, "10k": 9300}
    assert sw.assign([2000], steps) == {}
    for marks in ([8900, 9100], [8700, 9200], [7000, 7600, 9900]):    # 붙는 배정은 취소 → 단계끼리 0.2옥타브 이상
        a = sw.assign(marks, steps)
        fcs = [a.get(k, fc) for k, fc in steps]
        assert all(np.log2(hi / lo) >= sw.MIN_SPACING_OCT - 1e-9 for lo, hi in zip(fcs, fcs[1:])), (marks, a)
    # 톤: 평평한 레벨이면 사인 RMS = 그 dB, 주파수를 바꿔도 끊김 없음(위상 이어짐), 켤 때 0 에서 시작
    t = sw.Tone(lambda fs: [-30.0] * len(fs), 6000.0)
    y = t.render(48000)
    assert y.shape == (48000, 2) and abs(y[0, 0]) < 1e-3 and np.allclose(y[:, 0], y[:, 1])
    assert abs(20 * np.log10(np.sqrt(np.mean(y[24000:, 0] ** 2))) + 30) < 0.1
    t.set_freq(9000.0)
    y2 = t.render(4800)
    assert abs(float(y2[0, 0]) - float(y[-1, 0])) < 0.05, "블록 사이 끊김 없음"
    zc = np.sum(np.diff(np.sign(t.render(48000)[:, 0])) != 0) / 2          # 0.1초 뒤면 새 주파수로 다 따라감
    assert abs(zc - 9000) < 30, zc
    assert t.freq == 9000.0 and sw.Tone(lambda fs: [-30.0] * len(fs), 20000.0).freq == sw.SWEEP_HI


def test_moved_step_filters():
    st = EarOffsets({"8k": 2.0, "6k": -1.0}, {"8k": 8600.0})
    f = {round(b.fc): b.gain for b in st.filters()}
    assert f == {6000: -1.0, 8600: 2.0}, f
    from app.core.calibration import CAL_STEPS
    by = {c.key: c for c in CAL_STEPS}
    s8 = st.step(by["8k"])
    assert s8.fc == 8600 and s8.band == 8600 and "8.6kHz" in s8.title
    assert st.step(by["air"]) is by["air"], "초고역은 안 옮김"
    st35 = EarOffsets({"3.5k": -2.0}, {"3.5k": 3000.0})
    assert st35.step(by["3.5k"]) is by["3.5k"], "이어 게인은 안 옮김 (스윕 대역 밖)"
    assert st.copy({"8k": 1.0}).fc == {"8k": 8600.0}


def test_balance_and_export():
    from app.core.balance import balance_channels, band_value, diff_curve
    from app.core.export import equalizer_apo_text, graphic_eq_text
    assert balance_channels({}) is None and balance_channels({"1k": 0.0}) is None
    L, R = balance_channels({"1k": 1.0})
    assert (L.preamp, R.preamp, L.filters, R.filters) == (-1.0, 0.0, [], [])
    # 안 맞춘 대역은 이웃 사이로 이어짐, 10k 위는 1k 값으로 돌아감
    assert abs(band_value({"1k": 1.0, "4k": 3.0}, "2k") - 2.0) < 1e-9
    assert abs(diff_curve({"1k": 0.0, "8k": 2.0}, [16000])[0]) < 1e-9
    f = np.geomspace(800, 12000, 80)
    for bal in ({"1k": 0, "4k": 2}, {"1k": 1, "4k": -1.5, "8k": 2},
                {"1k": 0.5, "2k": 1, "4k": -2, "6k": 3, "8k": -1}, {"1k": -4, "6k": 4},
                {"1k": 0.5, "2k": 1, "3k": -2, "4k": 2, "6k": -1, "8k": 1}, {"1k": 1, "3k": -3, "8k": 1, "10k": -2}):
        L, R = balance_channels(bal)
        err = (R.response_db(f) - L.response_db(f)) - diff_curve(bal, f)
        assert np.max(np.abs(err)) < 0.7, (bal, np.max(np.abs(err)))
        assert max(L.response_db(f).max(), R.response_db(f).max()) <= 1e-6, "깎기만"
    L, R = balance_channels({"1k": 1.0, "8k": -1.0})
    txt = equalizer_apo_text([Biquad("PK", 1000, 3, 1)], "t", channels=(L, R))
    lines = txt.splitlines()
    assert lines[2] == "Preamp: -3.0 dB", "공통 프리앰프는 공통 필터만"
    assert "Channel: L" in lines and "Channel: R" in lines and lines[-1] == "Channel: all"
    assert txt.count("Filter") == 1 + len(L.filters) + len(R.filters)
    assert "Channel" not in equalizer_apo_text([Biquad("PK", 1000, 3, 1)], "t")
    assert "balance not included" in graphic_eq_text([], has_balance=True)


def test_convolution_export():
    import tempfile
    import soundfile as sf
    from app.core.balance import balance_channels
    from app.core.export import (CONV_RATES, _written, conv_warnings, fmt_num, impulse_response,
                                 write_convolution_wavs)
    # 좌우 필터·프리앰프는 txt 에 적히는 반올림 값 그대로 (txt 와 같은 소리)
    flt = [Biquad("LSC", 105, 6.0, 0.7), Biquad("PK", 3000, -4, 2), Biquad("HSC", 10000, 3, 0.7),
           Biquad("PK", 20, 5, 4)]
    L, R = balance_channels({"1k": 1.0, "8k": -1.0})
    lens = []
    for fs in CONV_RATES:
        ir, pre = impulse_response(flt, fs, channels=(L, R))
        assert ir.dtype == np.float32 and ir.shape[1] == 2
        assert pre == preamp_for(flt), "txt 와 같은 프리앰프"
        lens.append(len(ir))
        m = 4 * len(ir)
        fr = np.fft.rfftfreq(m, 1 / fs)
        sel = (fr > 20) & (fr < 20000)
        for k, c in enumerate((L, R)):
            got = 20 * np.log10(np.abs(np.fft.rfft(ir[:, k], m)[sel]))
            want = chain_response_db(flt + _written(c.filters), fr[sel], fs) + float(fmt_num(c.preamp)) + pre
            assert np.max(np.abs(got - want)) < 0.02, (fs, k, np.max(np.abs(got - want)))
        assert conv_warnings(flt, fs) == []
    assert lens == sorted(lens) and lens[-1] >= 2 * lens[1], "레이트가 높을수록 탭이 길어짐"
    assert conv_warnings([Biquad("PK", 22000, 2, 1)], 44100) and not conv_warnings([Biquad("PK", 22000, 2, 1)], 48000)
    ir, pre = impulse_response([], 48000)
    assert pre == 0 and ir[0, 0] == 1 and np.all(ir[1:] == 0) and np.array_equal(ir[:, 0], ir[:, 1])
    tmp = Path(tempfile.mkdtemp())
    paths = write_convolution_wavs(tmp, "IE200: 폼팁", flt, (44100, 48000))
    assert [p.name for p in paths] == ["IE200_ 폼팁_44100.wav", "IE200_ 폼팁_48000.wav"]
    info = sf.info(str(paths[1]))
    assert info.samplerate == 48000 and info.channels == 2 and info.subtype == "FLOAT"


SQUIG_LINES = (30, 40, 50, 60, 80, 100, 150, 200, 300, 400, 500, 600, 800, 1000, 1500, 2000, 3000, 4000,
               5000, 6000, 8000, 10000, 15000)              # squig 처럼: 20Hz·20kHz 자리엔 선 없음, 150·1.5k·15k 있음


def _render_graph(curves, W=800, H=460, f_lo=20, f_hi=20000, db_lo=40, db_hi=100, step=5, ss=4, lw=2.5,
                  bg=(255, 255, 255), grid=(215, 215, 215), minor=None, freqs=None, watermark=None):
    """
    테스트용 FR 그래프 이미지 (numpy, 4배로 그린 뒤 줄여서 안티앨리어싱). curves = [(GRID 위 dB, (r,g,b))].
    minor = 가로 격자 사이사이 흐린 보조선 색, watermark = 그래프 위 큰 글씨 띠 색.
    """
    from app.core.digitize import GRID_FREQS
    Wh, Hh = W * ss, H * ss
    img = np.empty((Hh, Wh, 3))
    img[:] = bg
    L, R, T, B = 60 * ss, (W - 20) * ss, 30 * ss, (H - 50) * ss
    lx = lambda f: L + (np.log10(f) - np.log10(f_lo)) / (np.log10(f_hi) - np.log10(f_lo)) * (R - L)
    ly = lambda d: B - (np.asarray(d) - db_lo) / (db_hi - db_lo) * (B - T)
    for f in (GRID_FREQS if freqs is None else freqs):
        if f_lo <= f <= f_hi:
            x = int(round(lx(f)))
            img[T:B, x:x + ss] = grid
    for d in np.arange(db_lo, db_hi + 0.1, step):
        y = int(round(float(ly(d))))
        img[y:y + ss, L:R] = grid
        if minor is not None and d + step / 2 < db_hi:
            y2 = int(round(float(ly(d + step / 2))))
            img[y2:y2 + ss, L:R] = minor
    if watermark is not None:                                         # 워터마크 글자 띠 (선처럼 보이는 줄)
        for k in range(3):
            yw = int(B - (0.15 + 0.03 * k) * (B - T))
            img[yw:yw + 2 * ss, L + (R - L) // 5:L + 3 * (R - L) // 5] = watermark
    img[B + 6 * ss:B + 10 * ss, L:L + 200 * ss] = 40 if np.mean(bg) > 128 else 200   # 축 글자 대신 띠
    half = lw * ss / 2
    for y, rgb in curves:
        xs = np.arange(int(lx(max(f_lo, GRID[0]))), int(lx(min(f_hi, GRID[-1]))))
        fx = 10 ** (np.log10(f_lo) + (xs - L) / (R - L) * (np.log10(f_hi) - np.log10(f_lo)))
        yy = ly(np.interp(np.log10(fx), np.log10(GRID), y))
        for x, ya, yb in zip(xs, yy, np.r_[yy[1:], yy[-1]]):
            lo, hi = int(min(ya, yb) - half), int(np.ceil(max(ya, yb) + half))
            img[lo:hi, x] = rgb
    return img.reshape(H, ss, W, ss, 3).mean(axis=(1, 3)).astype(np.uint8)


def test_digitize_capture():
    from app.core import digitize as dg
    from app.core.fr import to_grid
    rng = np.random.default_rng(3)
    base = 70 + smooth(np.cumsum(rng.normal(0, 0.6, len(GRID))), 1 / 6)
    base += 8 * np.exp(-((np.log10(GRID) - np.log10(6000)) / 0.03) ** 2)        # 고역 피크
    other = base + 1.5 * np.sin(np.log10(GRID) * 3)
    for step, lo, hi in ((5, 40, 100), (10, 20, 120)):
        img = _render_graph([(base, (31, 119, 180)), (other, (214, 39, 40))], step=step, db_lo=lo, db_hi=hi)
        ax = dg.detect_axes(img)
        f0, f1 = ax.f_range
        assert abs(np.log10(f0 / 20)) < 0.01 and abs(np.log10(f1 / 20000)) < 0.01, ax.f_range
        assert ax.matched >= 20
        cands = dg.candidates(img, ax)
        assert len(cands) == 2, [(c.rgb, c.pixels) for c in cands]
        for truth, want in ((base, (31, 119, 180)), (other, (214, 39, 40))):
            c = min(cands, key=lambda c: np.abs(np.subtract(c.rgb, want)).sum())
            cv = dg.trace(img, ax, c.rgb, db_step=step, others=[o.rgb for o in cands if o is not c])
            g = to_grid(cv.f, cv.db)
            m = (GRID >= 25) & (GRID <= 18000)
            d = (g - truth)[m]
            d -= np.median(d)
            assert np.sqrt(np.mean(d ** 2)) < 0.3 and np.max(np.abs(d)) < 1.5, (step, want, np.sqrt(np.mean(d ** 2)))
            k = np.argmax(np.where((GRID > 4000) & (GRID < 9000), g, -np.inf))
            assert abs(np.log2(GRID[k] / 6000)) < 0.05, ("피크 위치", GRID[k])
    # 자릿수가 한 칸 밀린 배치와 구분 (그래프가 200Hz~20kHz 면 그 범위로)
    img = _render_graph([(base, (31, 119, 180))], f_lo=200, f_hi=20000)
    ax = dg.detect_axes(img)
    f0, f1 = ax.freq(min(ax.x_lines)), ax.freq(max(ax.x_lines))
    assert abs(np.log10(f0 / 200)) < 0.01 and abs(np.log10(f1 / 20000)) < 0.01, (f0, f1)
    assert ax.f_range[0] > 120, ("그래프 밖(y축 숫자 쪽)까지 넓히지 않음", ax.f_range)
    # 축 직접 맞추기: 몇 px 빗나간 클릭도 가장 가까운 격자선에 붙음
    img = _render_graph([(base, (31, 119, 180))])
    ax = dg.detect_axes(img)
    ax2 = dg.axes_from_anchors(img, [(float(ax.x_of(100)) + 4, 100), (float(ax.x_of(10000)) - 5, 10000)])
    assert np.allclose(ax2.f_range, ax.f_range, rtol=0.01), (ax2.f_range, ax.f_range)
    # 실제 캡처에서 나온 모양들: 어두운 배경(squig) + 흐린 보조 격자, 갈색 배경 + 황갈색 격자 + 워터마크
    styles = (dict(bg=(24, 26, 27), grid=(45, 45, 45), minor=(31, 33, 34), freqs=SQUIG_LINES, step=10),
              dict(bg=(60, 40, 4), grid=(95, 80, 50), freqs=SQUIG_LINES, watermark=(110, 90, 60)))
    for st in styles:
        img = _render_graph([(base, (120, 172, 228))], **st)
        ax = dg.detect_axes(img)
        f0, f1 = ax.f_range
        assert abs(np.log10(f0 / 20)) < 0.02 and abs(np.log10(f1 / 20000)) < 0.02, (st["bg"], ax.f_range)
        step = st.get("step", 5) / (2 if st.get("minor") else 1)   # 보조선까지 = 한 칸
        assert abs(ax.y_spacing - (460 - 80) / ((100 - 40) / step)) < 0.5, (st["bg"], ax.y_spacing)
        assert dg.guess_db_step(ax) == step, (st["bg"], dg.guess_db_step(ax))
        cands = dg.candidates(img, ax)
        assert cands and np.abs(np.subtract(cands[0].rgb, (120, 172, 228))).max() < 30, [c.rgb for c in cands]
        assert all(c.name != "검정" for c in cands), "어두운 배경을 검정 선으로 잡으면 안 됨"
        cv = dg.trace(img, ax, cands[0].rgb, db_step=step, others=dg.occluders(cands, cands[0]))
        g = to_grid(cv.f, cv.db)
        m = (GRID >= 25) & (GRID <= 18000)
        d = (g - base)[m]
        d -= np.median(d)
        assert np.sqrt(np.mean(d ** 2)) < 0.3, (st["bg"], np.sqrt(np.mean(d ** 2)))
    # 격자 없는 이미지 → 알기 쉬운 오류
    try:
        dg.detect_axes(np.full((300, 500, 3), 255, np.uint8))
        raise AssertionError("격자 없는 이미지는 실패해야 함")
    except dg.DigitizeError:
        pass
    txt = dg.curve_text(cv, "x.png")
    f, d = read_fr_text(txt)
    assert len(f) == len(cv.f) and txt.startswith("* DDALKKAK EQ digitized")


def test_profile_v3_fields():
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    p = Profile(name="v3", ear=EarOffsets({"8k": 1.0}, {"8k": 8600.0}), balance={"1k": 0.5},
                ear_uncertain=["10k"], ear_notches=[9300.0], measurement_channels_db=[[1.0], [2.0]], meas_pick=1)
    q = load_profile(save_profile(p, tmp))
    assert q.ear.fc == {"8k": 8600.0} and q.balance == {"1k": 0.5} and q.ear_uncertain == ["10k"]
    assert q.ear_notches == [9300.0] and q.measurement_channels_db == [[1.0], [2.0]] and q.meas_pick == 1
    # 옛 프로필(v2)도 읽힘
    old = Profile.from_dict({"name": "old", "ear": {"6k": -1}})
    assert old.ear.fc == {} and old.balance == {} and old.meas_pick == -1


def test_edit_offset_rubber_band():
    from app.core.targets import edit_offset, clamp_point
    at = lambda c, f: float(np.interp(np.log2(f), np.log2(GRID), c))
    assert not edit_offset([]).any()
    # 점 하나: 그 자리 = 값, 1옥타브 밖은 0, 사이엔 넘치지 않음
    c = edit_offset([(1000.0, 3.0)])
    assert abs(at(c, 1000) - 3.0) < 0.05 and at(c, 490) == 0 and at(c, 2050) == 0
    assert c.max() <= 3.0 + 1e-9 and c.min() >= -1e-9
    # 두 점은 사이가 바로 이어짐 (멀리 떨어져 있어도 0 으로 안 내려감)
    c = edit_offset([(200.0, 2.0), (5000.0, 2.0)])
    assert all(abs(at(c, f) - 2.0) < 0.05 for f in (200, 1000, 5000)) and at(c, 95) == 0
    # 순서 바꿔 넣어도 같음
    assert np.allclose(c, edit_offset([(5000.0, 2.0), (200.0, 2.0)]))
    # 크게 올려도 부드럽게: 꼬리 기울기는 높이·폭으로 정해진 값 이하, 꺾이는 곳 없음 (기울기가 연속)
    from app.core.targets import tail_width_oct, POINT_TAIL_MAX_OCT
    fine = np.geomspace(20, 20000, 6000)
    lx = np.log2(fine)
    for pts in ([(1000.0, 12.0)], [(300.0, -10.0), (3000.0, 8.0)], [(500.0, 6.0), (700.0, 6.5), (6000.0, -4.0)]):
        c = edit_offset(pts, fine)
        slope = np.diff(c) / np.diff(lx)
        mid = (lx[:-1] + lx[1:]) / 2
        tails = (mid < np.log2(min(pts)[0])) | (mid > np.log2(max(pts)[0]))   # 점 사이 기울기는 사용자가 정한 것
        tail_max = max(abs(g) * np.pi / (2 * tail_width_oct(g)) for g in (min(pts)[1], max(pts)[1]))
        assert np.abs(slope[tails]).max() <= tail_max * 1.01, (pts, np.abs(slope[tails]).max())
        assert np.abs(np.diff(slope)).max() < 0.3, (pts, np.abs(np.diff(slope)).max())
        for f, g in pts:
            assert abs(float(np.interp(np.log2(f), lx, c)) - g) < 0.02
    c = edit_offset([(1000.0, 12.0)], fine)
    w = tail_width_oct(12.0)
    assert w == POINT_TAIL_MAX_OCT and abs(float(np.interp(np.log2(1000) - w / 2, lx, c)) - 6.0) < 0.1   # 꼬리 가운데 = 절반
    assert float(np.interp(np.log2(1000) - w - 0.01, lx, c)) == 0
    assert tail_width_oct(2.0) == 1.0 and 1.0 < tail_width_oct(4.0) < 1.5
    # 초고역 점 하나는 고역 전체를 끌고 가지 않음: 15kHz +10dB → 1.5옥타브 아래(약 5.3kHz)부터는 0
    c = edit_offset([(15000.0, 10.0)], fine)
    assert float(np.interp(np.log2(5200), lx, c)) == 0 and float(np.interp(np.log2(8000), lx, c)) < 5
    # 옮기기: 범위 안 + 이웃과 1/12 옥타브 이상
    pts = [(500.0, 0.0), (1000.0, 0.0), (2000.0, 0.0)]
    f, g = clamp_point(pts, 1, 3000.0, 40.0)
    assert f < 2000 and g == 15.0
    f, _ = clamp_point(pts, 0, 5.0, 0.0)
    assert f == 20.0


def test_profile_target_points():
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    p = Profile(name="pts", target_points=[(1000.0, 2.0)], target_points_pending=[(1000.0, 2.0), (6000.0, -3.0)])
    q = load_profile(save_profile(p, tmp))
    assert q.target_points == [(1000.0, 2.0)] and q.target_points_pending == [(1000.0, 2.0), (6000.0, -3.0)]
    # 옛 프로필(v3): 점 없음 / 적용된 값만 있으면 편집 중도 같게
    assert Profile.from_dict({"name": "old"}).target_points == []
    r = Profile.from_dict({"target_points": [[500, 1.5], ["x", 1], [5, 1]]})
    assert r.target_points == [(500.0, 1.5)] == r.target_points_pending


SQUIG_SITES = [
    {"username": "arc", "name": "Archive (IEMs)", "urlType": "subdomain",
     "dbs": [{"type": "5128", "folder": "/"}, {"type": "5128", "folder": "/headphones/"}]},
    {"username": "crin", "name": "Hangout", "urlType": "altDomain", "altDomain": "https://graph.example.audio/",
     "dbs": [{"type": "IEMs", "folder": "/iem/711/"}]},
    {"username": "sup", "name": "Super", "urlType": "root", "dbs": [{"type": "IEMs", "folder": "/"}]},
    {"username": "lab1", "name": "Lab", "urlType": "labFolder", "dbs": [{"type": "Earbuds", "folder": "/"}]},
    {"name": "broken"},
]
SQUIG_BOOK = [
    {"name": "Moondrop", "phones": [
        {"name": "Blessing 3", "file": "Moondrop Blessing3"},
        {"name": "Aria", "file": ["Moondrop Aria", "Moondrop Aria deep"], "suffix": ["", "(insert: deep)"]},
        {"name": "No file"}]},
    {"name": "7Hz", "phones": [{"name": "Timeless II", "file": ["7Hz Timeless II (Gold)", "7Hz Timeless II (Silver)"],
                                "prefix": "7Hz Timeless II"}]},
    {"name": "Jomo", "suffix": "Audio", "phones": [{"name": "Trinity", "file": "Trinity"}]},
    {"name": "Odd", "phones": [{"name": ["Listed"], "file": "Odd Listed"}, "junk", {"name": "Empty", "file": ""}]},
]


def _fake_fetch(table):
    import urllib.error

    def fetch(url):
        v = table.get(url)
        if isinstance(v, int):
            raise urllib.error.HTTPError(url, v, "x", {}, None)
        if v is None:
            raise urllib.error.HTTPError(url, 404, "not found", {}, None)
        return v if isinstance(v, bytes) else json.dumps(v).encode()
    return fetch


def test_squig_parse_and_search():
    from app.core import squig
    dbs = squig.parse_sites(SQUIG_SITES)
    urls = [d.base_url for d in dbs]
    assert urls == ["https://arc.squig.link/", "https://arc.squig.link/headphones/",
                    "https://graph.example.audio/iem/711/", "https://squig.link/", "https://squig.link/lab/lab1/"], urls
    assert [(d.kind, d.rig) for d in dbs] == [("IEM", "5128"), ("HP", "5128"), ("IEM", None), ("IEM", None), ("IEM", None)]
    assert dbs[4].kind_label == "이어버드"
    ph = squig.parse_phone_book(dbs[0], SQUIG_BOOK)
    assert [(p.title, p.variant, p.file) for p in ph] == [
        ("Moondrop Blessing 3", "", "Moondrop Blessing3"), ("Moondrop Aria", "", "Moondrop Aria"),
        ("Moondrop Aria", "(insert: deep)", "Moondrop Aria deep"),
        ("7Hz Timeless II", "(Gold)", "7Hz Timeless II (Gold)"), ("7Hz Timeless II", "(Silver)", "7Hz Timeless II (Silver)"),
        ("Jomo Audio Trinity", "", "Trinity"), ("Odd Listed", "", "Odd Listed")]
    assert ph[0].urls() == ["https://arc.squig.link/data/Moondrop%20Blessing3%20L.txt",
                            "https://arc.squig.link/data/Moondrop%20Blessing3%20R.txt"]
    # 검색: 대소문자·띄어쓰기·기호 무시, 낱말 모두 포함
    assert [p.file for p in squig.search(ph, "blessing3")] == ["Moondrop Blessing3"]
    assert [p.file for p in squig.search(ph, "moondrop BLESSING 3")] == ["Moondrop Blessing3"]
    assert {p.file for p in squig.search(ph, "timeless-ii")} == {"7Hz Timeless II (Gold)", "7Hz Timeless II (Silver)"}
    assert [p.file for p in squig.search(ph, "aria deep")] == ["Moondrop Aria deep"]
    assert squig.search(ph, "   ") == []
    other = squig.parse_phone_book(dbs[2], SQUIG_BOOK)
    both = ph + other
    assert len(squig.search(both, "trinity")) == 2
    assert [p.db.rig for p in squig.search(both, "trinity", rig="5128")] == ["5128"]
    assert [p.db.rig for p in squig.search(both, "trinity", rig="none")] == [None]
    assert squig.search(both, "trinity", kind="HP") == []
    # 공유 링크
    db, names = squig.parse_share("https://graph.example.audio/iem/711/?share=Moondrop_Aria,Trinity", dbs)
    assert db is dbs[2] and names == ["Moondrop Aria", "Trinity"]
    assert squig.parse_share("blessing", dbs) == (None, [])
    # 주의 문구: 같으면 없음, 종류·장비 다르거나 장비 표시 없으면 있음
    assert squig.mismatch_notes(dbs[0], "5128", "IEM") == []
    n = squig.mismatch_notes(dbs[1], "5128", "IEM")
    assert len(n) == 1 and "헤드폰 측정" in n[0] and "이어폰이라서" in n[0]
    n = squig.mismatch_notes(dbs[2], "5128", "IEM")
    assert len(n) == 1 and "표시돼 있지 않아요" in n[0]
    n = squig.mismatch_notes(dbs[0], "GRAS", "IEM")
    assert "GRAS라서" in n[0] and "5128로" in n[0]
    assert any("이어버드" in x for x in squig.mismatch_notes(dbs[4], "5128", "IEM"))


ORATORY_TSV = """url\tsource_name\tname\tform\trig
u\tHD600\tSennheiser HD 600\tover-ear\tGRAS 45BC-10
u\tHD600 b\tSennheiser HD 600\tover-ear\tGRAS 43AG
u\tER4SR\tEtymotic ER4SR\tin-ear\tGRAS 43AC\x20
u\tAP\tApple AirPods (1st generation)\tearbud\tGRAS 43AC
u\tX\t\tignore\t
u\tK712\tAKG K712 (Dekoni sheepskin earpads)\tover-ear\tGRAS 43AG
"""


def test_oratory_list():
    """AutoEq 의 oratory1990 목록: GRAS 장비 · 파일 하나(csv) · 종류. 장비는 앱이 맞춰 주므로 주의 안 함 (타겟으로 쓸 때는 함)."""
    from app.core import squig
    ph = squig.parse_oratory(ORATORY_TSV)
    assert [(p.title, p.db.kind, p.db.kind_label, p.db.known_kind, p.db.rig) for p in ph] == [
        ("Sennheiser HD 600", "HP", "헤드폰", "HP", "GRAS"), ("Etymotic ER4SR", "IEM", "이어폰", "IEM", "GRAS"),
        ("Apple AirPods (1st generation)", "IEM", "이어버드", "IEM", "GRAS"),
        ("AKG K712 (Dekoni sheepskin earpads)", "HP", "헤드폰", "HP", "GRAS")]
    assert ph[0].urls() == [] and ph[0].mono_url() == squig.AUTOEQ_ORATORY + "data/over-ear/Sennheiser%20HD%20600.csv"
    assert "sheepskin%20Earpads" in ph[3].mono_url(), "파일 이름의 대소문자가 목록과 다른 것"
    db = ph[0].db
    assert squig.mismatch_notes(db, "5128", None, follow_rig=True) == [] and "GRAS" in squig.mismatch_notes(db, "5128", "HP")[0]
    assert "헤드폰" in squig.mismatch_notes(db, "5128", "IEM", follow_rig=True)[0]
    d5 = squig.SquigDB("a", "a", "Headphones 5128", "/", "https://a/")
    dx = squig.SquigDB("b", "b", "Headphones", "/", "https://b/")
    mix = [squig.SquigPhone(d, "", "Sennheiser HD 600", "x", "", squig._norm("Sennheiser HD 600")) for d in (dx, d5)] + ph
    assert [p.db.rig for p in squig.search(mix, "hd600", prefer=("5128", None))] == ["5128", "GRAS", None]
    assert [p.db.rig for p in squig.search(mix, "hd600", rig="GRAS")] == ["GRAS"]


def test_squig_cache_index_download():
    import tempfile
    import time as _t
    from app.core import squig
    tmp = Path(tempfile.mkdtemp())
    meas = "\n".join(f"{20 * 1.05 ** i:.3f}\t{80 + (i % 7) * 0.1:.2f}" for i in range(150)).encode()
    table = {squig.SITES_URL: SQUIG_SITES,
             squig.ORATORY_LIST_URL: ORATORY_TSV.encode(),
             squig.AUTOEQ_ORATORY + "data/in-ear/Etymotic%20ER4SR.csv": b"frequency,raw\n" + meas.replace(b"\t", b","),
             "https://arc.squig.link/data/phone_book.json": SQUIG_BOOK,
             "https://arc.squig.link/headphones/data/phone_book.json": [{"name": "Senn", "phones": [{"name": "HD600", "file": "HD600"}]}],
             "https://graph.example.audio/iem/711/data/phone_book.json": SQUIG_BOOK,
             "https://squig.link/data/phone_book.json": b"not json",
             "https://arc.squig.link/data/Moondrop%20Blessing3%20L.txt": meas,
             "https://arc.squig.link/data/Moondrop%20Blessing3%20R.txt": meas,
             "https://arc.squig.link/data/Trinity.txt": meas,                     # 채널 없는 파일
             "https://graph.example.audio/iem/711/data/Trinity%20L.txt": 403,
             "https://graph.example.audio/iem/711/data/Trinity%20R.txt": 403,
             "https://graph.example.audio/iem/711/data/Trinity.txt": 403}
    calls = []
    fetch = _fake_fetch(table)
    cache = squig.Cache(tmp, lambda u: (calls.append(u), fetch(u))[1])
    idx = squig.SquigIndex(cache, workers=3)
    idx.start()
    t0 = _t.time()
    while not idx.finished and _t.time() - t0 < 10:
        _t.sleep(0.02)
    done, total, failed, fin = idx.progress()
    assert fin and total == 6 and done == 6 and failed == 2, idx.failed      # 깨진 JSON + lab 404
    assert len(idx.phones()) == 7 + 1 + 7 + 4
    # 캐시: 다시 모아도 네트워크 안 씀
    n_calls = len(calls)
    idx2 = squig.SquigIndex(cache)
    idx2.start()
    while not idx2.finished:
        _t.sleep(0.02)
    assert len(idx2.phones()) == len(idx.phones())
    assert len([c for c in calls[n_calls:] if "phone_book" in c or c == squig.SITES_URL]) == 2, calls[n_calls:]  # 실패한 2곳만 다시
    # 받기: L/R
    bl = squig.search(idx.phones(), "blessing 3", rig="5128")[0]
    files = squig.download(bl, cache)
    assert [f.name for f in files] == ["Moondrop Blessing3 L.txt", "Moondrop Blessing3 R.txt"]
    assert len(load_on_grid(files[0])) == len(GRID)
    er = squig.search(idx.phones(), "er4sr")[0]
    files = squig.download(er, cache)
    assert [f.name for f in files] == ["Etymotic ER4SR.csv"] and len(load_on_grid(files[0])) == len(GRID)
    # 사이트 목록을 못 받아도 oratory1990 은 검색됨
    idx3 = squig.SquigIndex(squig.Cache(Path(tempfile.mkdtemp()), _fake_fetch({squig.ORATORY_LIST_URL: ORATORY_TSV.encode()})))
    idx3.start()
    while not idx3.finished:
        _t.sleep(0.02)
    assert len(idx3.phones()) == 4 and idx3.progress()[2] == 1
    # 채널 파일이 없으면 채널 없는 파일
    tr = [p for p in squig.search(idx.phones(), "trinity") if p.db.rig == "5128"][0]
    assert [f.name for f in squig.download(tr, cache)] == ["Trinity.txt"]
    # 403 = 사이트가 막음 → DownloadBlocked, 기억
    tr711 = [p for p in squig.search(idx.phones(), "trinity") if p.db.rig is None][0]
    try:
        squig.download(tr711, cache)
        assert False, "막혀야 함"
    except squig.DownloadBlocked:
        pass
    idx.mark_blocked(tr711.db)
    assert tr711.db.base_url in squig.SquigIndex(cache).blocked, "다음에 켜도 기억"
    # 받기 실패 시 오래된 캐시라도 씀
    cache2 = squig.Cache(tmp, _fake_fetch({}))
    assert cache2.get(squig.SITES_URL, ttl=0) == cache.get(squig.SITES_URL)


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"OK   {name}")
            except Exception as e:  # noqa: BLE001
                fails += 1
                print(f"FAIL {name}: {type(e).__name__}: {e}")
    print("모두 통과" if not fails else f"{fails}개 실패")
    sys.exit(1 if fails else 0)
