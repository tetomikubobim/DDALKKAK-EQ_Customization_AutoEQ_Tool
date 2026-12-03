"""
폰 단독 보정(피팅·타겟·개인화 계산)이 PC 와 같은지 확인할 기준값 → docs/mobile/golden_phone.json
실행: python tools/make_phone_golden.py  (폰 앱 단위 테스트 app/src/test/resources 로 복사)

- fit: 측정·타겟·설정 → 원하는 보정 곡선(정확히 같아야 함) + PC 피팅 결과(필터·오차. 폰은 최적화 방식이 달라 오차 수준만 비교)
- targets: 내장 타겟 곡선(높이 맞춤 포함) · 점 편집 곡선 · 틸트
- bandmatch: 등청감 · 밴드 평균 · 예측 레벨 · 필터 게인 역산
- ear: 개인화 필터(고역 합계 제한) · 이웃 차이 제한
- stairs: 가상 청취자로 계단 결과 (A/B 순서와 무관하게 같은 결과)
- pipeline: AppState 전체 흐름 (기기 보정 그대로 + 취향 차이 + 개인화 → 최종 필터)
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import paths  # noqa: E402
# 사용자 타겟 폴더(%APPDATA%)는 빼고 내장 타겟만 (기준값에 개인 파일이 섞이지 않게)
_EMPTY = Path(__file__).resolve().parent / "__no_user_targets__"
paths.user_targets_dir = lambda: _EMPTY

from app.core.fr import GRID, smooth  # noqa: E402
from app.core.filters import Biquad, chain_response_db  # noqa: E402
from app.core.fitting import AutoEQSettings, fit_peq, _desired_correction, boost_cap  # noqa: E402
from app.core import targets as T  # noqa: E402
from app.core import bandmatch as B  # noqa: E402
from app.core import calibration as C  # noqa: E402


def flt(f: Biquad) -> dict:
    return {"type": f.kind, "fc": f.fc, "gain": f.gain, "q": f.q}


def arr(x, nd=6) -> list:
    return [round(float(v), nd) for v in x]


def fake(df, seed, peaks, level=7.3, roll=10.0):
    rng = np.random.default_rng(seed)
    m = df + chain_response_db([Biquad(k, f, g, q) for k, f, g, q in peaks], GRID)
    hi = GRID > 12000
    m[hi] -= np.log2(GRID[hi] / 12000) * roll
    m += smooth(rng.normal(0, 0.8, len(GRID)), 24)
    return m + level


def target_specs():
    return T.scan_targets()


def fit_golden(specs) -> list:
    df5128 = next(s for s in specs[("5128", "IEM")] if s.is_df and not s.is_moa).curve()
    moa = specs[("5128", "IEM")][0]
    assert moa.is_moa
    harman711 = next(s for s in specs[("711", "IEM")] if not s.is_df)
    oe = next(s for s in specs[("GRAS", "HP")] if "linear" in s.name.lower())
    baked = chain_response_db(T.Pref(*T.MOA_AVG).filters(), GRID)
    cases = [
        # (이름, 측정, 타겟, 설정, extra, base, pref)
        ("moa_iem", fake(df5128, 1, [("LSC", 120, 3, .7), ("PK", 5500, -5, 3), ("PK", 8200, 7, 5), ("PK", 2500, 2.5, 1.5)]),
         moa.curve() + baked, AutoEQSettings(), None, baked, None),
        ("df_tilt_bassy", fake(df5128, 2, [("LSC", 90, 8, .6), ("PK", 3000, -4, 1.2), ("PK", 6500, 5, 4), ("PK", 400, -2, 2)], roll=4),
         df5128 + T.tilt_curve(-1.0), AutoEQSettings(), None, None, None),
        ("711_harman_n6", fake(harman711.curve(), 3, [("LSC", 60, -9, .7), ("PK", 1500, 3, 2), ("PK", 7000, -6, 3)], level=-4),
         harman711.curve(), AutoEQSettings(n_filters=6, f_hi=10000), None, None, None),
        ("hp_oe_extra", fake(oe.curve(), 4, [("LSC", 50, -10, .6), ("PK", 200, 3, 1), ("PK", 4000, -6, 2), ("PK", 9000, 6, 3)]),
         oe.curve(), AutoEQSettings(g_hi=8, q_hi=4), chain_response_db([Biquad("PK", 6000, -2, 2.5), Biquad("PK", 3500, 1.5, 1.4)], GRID),
         None, None),
        ("moa_pref", fake(df5128, 5, [("LSC", 200, -6, .5), ("PK", 3500, 4, 2), ("PK", 10000, -5, 2)], roll=20),
         moa.curve() + baked, AutoEQSettings(), chain_response_db(T.Pref(2.0, -1.0, 0).filters(), GRID), baked,
         chain_response_db(T.Pref(2.0, -1.0, 0).filters(), GRID)),
    ]
    out = []
    for name, m, t, s, extra, base, pref in cases:
        r = fit_peq(m, t, s, extra_db=extra, base_db=base, pref_db=pref)
        out.append({
            "name": name, "measurement": arr(m), "target": arr(t), "settings": s.to_dict(),
            "extra": None if extra is None else arr(extra), "base": None if base is None else arr(base),
            "pref": None if pref is None else arr(pref),
            "desired": arr(_desired_correction(r.measurement_aligned, t, r.settings, extra, base, pref)),
            "cap": arr(boost_cap(r.settings, extra, base_db=base, pref_db=pref)),
            "filters": [flt(f) for f in r.filters], "error_before": r.error_before, "error_after": r.error_after,
        })
        print(f"  {name}: {r.error_before:.2f} → {r.error_after:.2f} dB, 필터 {len(r.filters)}개")
    return out


def targets_golden(specs) -> dict:
    tg = []
    for (rig, kind), lst in specs.items():
        for s in lst:
            tg.append({"rig": rig, "kind": kind, "name": s.name, "file": s.path.name, "is_df": s.is_df, "is_moa": s.is_moa,
                       "preset": list(s.preset), "default_tilt": s.default_tilt,
                       "curve": arr(s.curve(), 4)})
    pts = [
        [(3000, 2.0)],
        [(100, -3.0), (1000, 1.5), (6000, 4.0)],
        [(8000, 9.0), (12000, -6.0)],
    ]
    return {
        "list": tg,
        "edit_offset": [{"points": p, "curve": arr(T.edit_offset(p))} for p in pts],
        "tilt": {"value": -1.5, "curve": arr(T.tilt_curve(-1.5))},
        "preset_levels": {"bass": T.preset_levels([p[0] for _, p, _ in T.MOA_FAMILY]),
                          "treble": T.preset_levels([p[1] for _, p, _ in T.MOA_FAMILY])},
    }


def bandmatch_golden() -> dict:
    rng = np.random.default_rng(7)
    fields = [np.zeros_like(GRID), smooth(rng.normal(0, 3, len(GRID)), 6)]
    pred = []
    for i, fld in enumerate(fields):
        for fc, ref_fc in ((3500, 1000), (6000, 1000), (8000, 1000), (10000, 1000), (12500, 8000)):
            for spl in (50.0, 60.0, 70.0):
                pred.append({"field": i, "test": fc, "ref": ref_fc, "spl": spl,
                             "offset": B.predicted_offset_db(fld, fc, spl, ref_fc)})
    gains = []
    for kind, fc, q, band in (("PK", 3500, 1.4, 3500), ("PK", 8000, 2.5, 8000), ("HSC", T.AIR_FC, T.AIR_Q, 12500)):
        for x in (-4.0, -1.5, 0.5, 2.0, 5.0):
            gains.append({"kind": kind, "fc": fc, "q": q, "band": band, "x": x,
                          "gain": B.filter_gain_for(kind, fc, q, band, x)})
    return {
        "fields": [arr(f) for f in fields],
        "phon": [{"f": f, "spl": s, "phon": B.phon_at(f, s)} for f in (100, 1000, 3500, 8000, 12500) for s in (40, 60, 80)],
        "spl": [{"f": f, "phon": p, "spl": B.spl_for_phon(f, p)} for f in (1000, 4000, 10000) for p in (40, 60)],
        "predicted": pred,
        "gain_for": gains,
        "pulse": {"side_len": B.side_len(), "second_start": B.second_start()},
    }


def ear_golden() -> list:
    cases = [
        ({"3.5k": -2.0, "6k": 2.5, "8k": 3.0, "10k": 2.0, "air": 1.0}, {}, 0.0),
        ({"6k": 3.0, "8k": 3.0}, {"6k": 5500.0}, 1.5),
        ({"6k": -6.0, "8k": -6.0, "10k": -5.0}, {}, 0.0),
        ({"3.5k": 1.0, "8k": -2.5, "air": -3.0}, {"8k": 7200.0, "10k": 11000.0}, -1.0),
    ]
    out = []
    for g, fc, tr in cases:
        e = C.EarOffsets.from_dict(g, fc)
        out.append({"gains": g, "fc": fc, "treble_rel": tr, "scale": e.high_scale(tr),
                    "filters": [flt(f) for f in e.filters(treble_rel=tr)]})
    return out


def neighbor_golden() -> list:
    out = []
    for key, v, gains in (("8k", -5.0, {"6k": 3.0}), ("6k", 4.0, {"3.5k": -4.0, "8k": -3.0}), ("air", 9.0, {"10k": -6.0}),
                          ("10k", 7.0, {"8k": -1.0})):
        out.append({"key": key, "value": v, "gains": gains, "result": C.limit_to_neighbors(key, v, gains)})
    return out


def stairs_golden() -> dict:
    """가상 청취자 (정답 t): 크기 비교 — 테스트가 t 보다 0.4 넘게 크면 'high'. A/B — t 에 가까운 쪽 (같으면 '차이 없음')."""
    band = []
    for t in (-5.3, -2.2, 0.0, 0.7, 1.6, 3.9, 8.5):
        for start in (0.0, 2.0, -3.0):
            def ans(x):
                return "high" if x > t + 0.4 else "low" if x < t - 0.4 else "same"
            ps = B.PairedBandStaircase(start=start, rng=random.Random(1))
            n = 0
            while not ps.done and n < 60:
                ps.choose(ans(ps.x))
                n += 1
            s1 = B.BandStaircase(-9, 9, start=start, steps=(3.0, 2.0, 1.0))
            while not s1.done:
                s1.choose(ans(s1.x))
            band.append({"t": t, "start": start, "paired": ps.result, "paired_rounds": ps.rounds,
                         "single": s1.result, "single_rounds": s1.rounds})
    ab = []
    for t in (-5.0, -1.2, 0.0, 1.5, 2.6, 4.0):
        for lo, hi, steps in ((-6.0, 3.0, (3.0, 2.0, 1.0)), (-4.0, 4.0, (2.0,))):
            sc = C.Staircase(lo, hi, start=0.0, steps=steps, rng=random.Random(3))
            while not sc.done:
                a, b = sc.value_a, sc.value_b
                da, db = abs(a - t), abs(b - t)
                sc.choose("same" if abs(da - db) < 1e-9 else ("A" if da < db else "B"))
            ab.append({"t": t, "lo": lo, "hi": hi, "steps": list(steps), "result": sc.result, "rounds": sc.rounds})
    return {"band": band, "ab": ab}


def pipeline_golden() -> dict:
    from app.state import AppState
    st = AppState()
    st.select_rig("5128", "IEM")
    m = fake(st.df_curve, 11, [("LSC", 120, 3, .7), ("PK", 5500, -5, 3), ("PK", 8200, 7, 5)])
    st.measurement_channels = [m + 0.3, m - 0.3]
    st.measurement = np.mean(np.vstack(st.measurement_channels), axis=0)
    st.run_fit()
    dev = [flt(f) for f in st.device_fit]
    st.pref = T.Pref(st.pref.bass + 2.0, st.pref.treble - 1.0, 0.0)
    st.ear.gains.update({"3.5k": -1.5, "6k": 2.0, "8k": 2.5, "air": 2.0})
    st.ear.fc.update({"8k": 7500.0})
    allf = st.all_filters()
    # 취향 차이를 반영해 다시 맞춤 (extra·pref 가 PC 와 같게 만들어지는지)
    other = st.all_filters(include_device=False)
    return {
        "target": st.target.name, "rig": st.rig, "kind": st.kind,
        "measurement": arr(st.measurement), "tilt": st.tilt, "pref": st.pref.to_dict(),
        "ear": st.ear.to_dict(), "ear_fc": dict(st.ear.fc), "device_fit": dev,
        "all_filters": [flt(f) for f in allf],
        "other_filters": [flt(f) for f in other],
        "device_target": arr(st.device_target()),
    }


def bundle_golden() -> dict:
    """PC 가 폰으로 보내는 묶음 (recipe 포함, IR 은 뺌) — 폰이 받아서 같은 최종 필터를 다시 만드는지."""
    from app.state import AppState
    from app.core.mobile import bundle_from_state
    st = AppState()
    st.select_rig("5128", "IEM")
    st.profile_name = "레시피 시험"
    m = fake(st.df_curve, 21, [("LSC", 150, 2, .7), ("PK", 6000, 6, 4), ("PK", 3000, -3, 1.5)])
    st.measurement_channels = [m + 0.4, m - 0.4]
    st.measurement = np.mean(np.vstack(st.measurement_channels), axis=0)
    st.measurement_source = "시험 측정"
    st.run_fit()
    st.pref = T.Pref(st.pref.bass - 1.4, st.pref.treble - 1.6, 0.0)    # C1 근처
    st.ear.gains.update({"3.5k": -2.0, "6k": 1.5, "8k": -1.0, "air": 2.0})
    st.ear.fc.update({"6k": 5500.0})
    st.balance = {"1k": 0.5}
    b, _ = bundle_from_state(st)
    b["convolution"] = []
    return b


def main():
    specs = target_specs()
    out = {
        "note": "폰 단독 보정 기준값 (tools/make_phone_golden.py). 원하는 보정 곡선·타겟·등청감·개인화는 같은 값, "
                "피팅 필터는 최적화 방식이 달라 오차(error_after) 수준만 비교",
        "grid": {"n": len(GRID), "first": float(GRID[0]), "last": float(GRID[-1])},
        "fit": fit_golden(specs),
        "targets": targets_golden(specs),
        "bandmatch": bandmatch_golden(),
        "ear": ear_golden(),
        "neighbors": neighbor_golden(),
        "stairs": stairs_golden(),
        "pipeline": pipeline_golden(),
    }
    pb = ROOT / "docs" / "mobile" / "golden_bundle_recipe.json"
    pb.write_text(json.dumps(bundle_golden(), ensure_ascii=False), encoding="utf-8")
    p = ROOT / "docs" / "mobile" / "golden_phone.json"
    p.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(p, f"{p.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
