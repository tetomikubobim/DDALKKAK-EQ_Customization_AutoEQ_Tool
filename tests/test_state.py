"""AppState 흐름 검증 (GUI 없이)."""
import sys, tempfile
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.state import AppState  # noqa: E402
from app.core.fr import GRID  # noqa: E402
from app.core.profile import save_profile, load_profile  # noqa: E402
from app.core.export import equalizer_apo_text  # noqa: E402
from tests.test_core import _fake_iem  # noqa: E402


def test_full_flow():
    st = AppState()
    events = []
    st.subscribe(events.append)
    assert st.target and st.target.is_df and st.pref.bass == 5.6
    # 측정치 파일 두 개 (L/R)
    m = _fake_iem(st.base_curve)
    tmp = Path(tempfile.mkdtemp())
    for ch, off in (("L", 0.3), ("R", -0.3)):
        (tmp / f"X {ch}.txt").write_text("* test\n" + "\n".join(f"{f}\t{v + off}" for f, v in zip(GRID, m)))
    st.load_measurements([str(tmp / "X L.txt"), str(tmp / "X R.txt")])
    r = st.run_fit()
    assert r.error_after < 0.5
    st.ear.gains.update({"6k": -1.5, "8k": 1.0})
    flt = st.all_filters()
    kinds = [f.label for f in flt]
    # MoA 평균은 기기 보정에 선보정 → 취향을 안 건드리면 취향 필터 없음
    assert any(k.startswith("개인화") for k in kinds) and not any(k.startswith("취향") for k in kinds), kinds
    from app.core.filters import chain_response_db as _crd
    from app.core.targets import MOA_AVG, Pref
    assert np.allclose(r.target, st.base_curve + _crd(Pref(*MOA_AVG).filters(), GRID)), "AutoEQ 가 MoA 평균에 바로 맞춤"
    # 저음을 +2 올리면 차이(+2)만 취향 필터로
    st.set_pref_rel(bass=2.0)
    pf = [f for f in st.all_filters() if f.label.startswith("취향")]
    assert len(pf) == 1 and pf[0].kind == "LSC" and abs(pf[0].gain - 2.0) < 1e-9, pf
    st.set_pref_rel(bass=0.0)
    txt = equalizer_apo_text(flt, "t")
    assert "Preamp" in txt
    # 결과 곡선 ≈ 개인 타겟 + 개인화 (8k 아래)
    from app.core.filters import chain_response_db
    want = st.personal_target_curve() + chain_response_db(st.ear.filters(), GRID)
    d = (st.corrected_curve() - want)[(GRID > 30) & (GRID < 8000)]
    print(f"  결과-목표 RMS(30~8k): {np.sqrt(np.mean((d - d.mean())**2)):.2f} dB")
    assert np.sqrt(np.mean((d - d.mean()) ** 2)) < 0.6
    # 프로필 왕복
    st.profile_name = "테스트 기기"
    path = save_profile(st.to_profile(), tmp)
    st2 = AppState()
    st2.apply_profile(load_profile(path))
    assert st2.fit is not None and len(st2.device_fit) == len(st.device_fit)
    assert st2.pref == st.pref and st2.ear.gains == st.ear.gains
    assert np.allclose(st2.corrected_curve(), st.corrected_curve(), atol=0.01)
    # 예전(v4) 프로필: 기기 보정이 DF 기준이었음 → 불러오면 MoA 셸프를 기기 보정 쪽에 붙여 소리가 그대로
    import json
    d = json.loads(path.read_text(encoding="utf-8"))
    old_dev = [f for f in st.device_fit]
    d["version"] = 4
    st3 = AppState()
    from app.core.profile import Profile
    st3.apply_profile(Profile.from_dict(d))
    added = [f for f in st3.device_fit if "이전 프로필" in f.label]
    assert len(st3.device_fit) == len(old_dev) + len(added) and {f.kind for f in added} == {"LSC", "HSC"}
    assert not any(f.label.startswith("취향") for f in st3.all_filters())
    st.reset()
    assert st.measurement is None and st._listeners == [events.append] or len(st._listeners) == 1


def test_personalization_not_limited_by_bounds():
    """
    예전: 개인화 단계 범위를 Preference Bounds 로 좁혀서, 앞 단계(3.5k·6k)가 경계 여유를 다 쓰면
    뒤 단계(8k·10k)는 깎는 쪽 범위가 0 → '뒤가 더 크게 들리는데 보정이 안 들어감'.
    지금: 개인화는 고정 범위 + 이웃 단계 차이 6dB 제한만. 경계 표시는 타겟·취향 기준(개인화 제외), 허용 1dB.
    """
    from app.core.calibration import CAL_STEPS, NEIGHBOR_MAX_DIFF_DB
    from app.core.bandmatch import BandStaircase
    for kind in ("IEM", "HP"):
        st = AppState()
        st.select_rig("5128", kind)
        st.select_target(st.target_list[0])
        m = _fake_iem(st.base_curve)
        st.measurement, st.measurement_channels = m, [m]
        st.run_fit()
        for s in CAL_STEPS:
            lo, hi, by = st.step_range(s)
            assert (lo, hi, by) == (s.lo, s.hi, False), (s.key, lo, hi, by)
            sc = BandStaircase(steps=s.steps)
            while not sc.done:                                    # 모든 대역에서 '뒤가 4dB 더 큼'
                sc.choose("high" if sc.x > -4 + 0.4 else ("low" if sc.x < -4 - 0.4 else "same"))
            st.apply_step(s, st.band_gain(s, sc.result, (lo, hi)))
        g = st.ear.gains
        assert all(g[k] <= -3.5 for k in ("6k", "8k", "10k")), g     # 예전엔 8k 0, 10k -0.1
    # 이웃 단계 차이 제한: 6k +3 다음 8k -4 → -3 으로
    st = AppState()
    st.apply_step(next(s for s in CAL_STEPS if s.key == "6k"), 3.0)
    got = st.apply_step(next(s for s in CAL_STEPS if s.key == "8k"), -4.0)
    assert got == 3.0 - NEIGHBOR_MAX_DIFF_DB and st.ear.gains["8k"] == got
    assert st.apply_step(next(s for s in CAL_STEPS if s.key == "air"), -4.0) == -4.0, "초고역(셸프)은 제한 밖"


def test_fill_after_sweep():
    """
    스윕으로 피크 단계가 옮겨 가면, 원래 측정 피크 자리의 AutoEQ 컷이 내 귀에선 너무 깎을 수 있음 →
    'AutoEQ 컷 되돌리기' 단계: 그 컷과 같은 fc·Q, 올리기만, 최대 = 컷 크기 (AutoEQ 를 끈 상태까지 = 새 피크 못 만듦).
    """
    from app.core.calibration import CAL_STEPS, fill_candidate
    from app.core.filters import Biquad, chain_response_db
    cut = Biquad("PK", 8200, -4.0, 3.0, "기기 보정")
    # 순수 판정: 옮긴 피크(7k) 근처 큰 컷만, 단계가 컷 바로 위에 있으면 없음, 작은 컷·스윕 대역 밖도 없음
    assert fill_candidate([7000], [6000, 7000, 10000], [cut]) == (8200, 3.0, 4.0)
    assert fill_candidate([], [6000, 8000, 10000], [cut]) is None, "스윕 안 했으면 없음"
    assert fill_candidate([8300], [6000, 8300, 10000], [cut]) is None, "옮긴 피크가 컷 자리 = 내 귀에도 거기 피크"
    assert fill_candidate([6900], [6900, 8000, 10000], [cut]) is None, "안 옮긴 8k 단계가 이미 컷 자리를 맞춤"
    assert fill_candidate([7000], [6000, 7000, 10000], [Biquad("PK", 8200, -1.5, 3.0)]) is None, "작은 컷은 무시"
    assert fill_candidate([7000], [6000, 7000, 10000], [Biquad("PK", 2500, -6.0, 2.0)]) is None
    big = [cut, Biquad("PK", 7700, -6.0, 4.0)]
    assert fill_candidate([6500], [6500, 6000, 10000], big)[0] == 7700, "여러 개면 가장 많이 깎는 것"

    st = AppState()
    m = _fake_iem(st.base_curve)
    st.measurement, st.measurement_channels = m, [m]
    st.run_fit()
    st.device_fit = [f for f in st.device_fit if not 4000 <= f.fc <= 13000] + [cut]
    st.notify("fit")
    by = {c.key: c for c in CAL_STEPS}
    assert st.ear.fill is None and not st.ear.active(by["fill"])
    st.ear.fc = {"8k": 7000.0}                                  # 스윕: 8k 단계 → 7k
    st.notify("ear")
    assert st.ear.fill == (8200, 3.0, 4.0) and st.ear.active(by["fill"])
    s = st.ear.step(by["fill"])
    assert (s.fc, s.q, s.band, s.lo, s.hi) == (8200, 3.0, 8200, 0, 4.0) and "8.2kHz" in s.title
    assert st.step_range(s)[:2] == (0, 4.0)
    assert st.band_gain(s, 10.0) == 4.0 and st.band_gain(s, -5.0) == 0.0, "올리기만, 최대 컷 크기"
    st.apply_step(s, 4.0)
    tot = chain_response_db(st.all_filters(), np.array([8200.0]))[0]
    dev = chain_response_db([f for f in st.device_fit if f is not cut], np.array([8200.0]))[0]
    assert abs(tot - dev - chain_response_db(st.ear_filters(skip=("fill",)), np.array([8200.0]))[0]) < 0.05,         "끝까지 올리면 그 컷이 정확히 없어진 것과 같음"
    assert "fill" not in st.ear_without_peaks().gains, "스윕은 되돌리기 없이"
    # 저장 → 불러오기: 자리는 기기 보정에서 다시 찾고 값은 남음
    saved = save_profile(st.to_profile(), Path(tempfile.mkdtemp()))
    st2 = AppState()
    st2.apply_profile(load_profile(saved))
    assert st2.ear.fill == (8200, 3.0, 4.0) and st2.ear.gains["fill"] == 4.0
    # 컷이 작아지면 상한만 다시 자름, 컷이 없어지면 값도 지움
    st.device_fit[-1] = Biquad("PK", 8200, -2.5, 3.0)
    st.notify("fit")
    assert st.ear.fill == (8200, 3.0, 2.5) and st.ear.gains["fill"] == 2.5
    st.device_fit.pop()
    st.notify("fit")
    assert st.ear.fill is None and "fill" not in st.ear.gains
    assert not any("되돌리기" in f.label for f in st.all_filters())



def test_defaults_and_points():
    """기본 타겟: 이어폰 = MoA 평균, 헤드폰 = DF(틸트 -1). 취향 범위 띠는 둘 다. 점 편집은 -12dB 까지만 내림."""
    from app.core.targets import MOA_NAME
    st = AppState()
    assert st.kind == "IEM" and st.target.name == MOA_NAME
    band = st.pref_range_band()
    assert band is not None and np.all(band[0] >= band[1] - 1e-9)
    at = lambda arr, f: float(np.interp(np.log10(f), np.log10(GRID), arr))
    assert abs((at(band[0], 20) - at(st.df_curve, 20)) - 9.0) < 0.3, "저음 위 = DF +9"
    assert abs((at(band[1], 20) - at(st.df_curve, 20)) - 2.0) < 0.3, "저음 아래 = DF +2"
    assert abs(at(band[0], 1000) - at(band[1], 1000)) < 3.0, "중역은 좁음"
    st.select_rig("5128", "HP")
    assert st.target.is_df and not st.target.is_moa and st.tilt == -1.0, (st.target.name, st.tilt)
    assert st.pref_range_band() is not None, "헤드폰도 띠 표시"
    assert any(s.is_moa for s in st.target_list), "헤드폰도 MoA·C1~C4 는 고를 수 있음"
    st.select_rig("GRAS", "HP")
    assert st.pref_range_band() is None or st.df_curve is not None
    st.select_rig("5128", "IEM")
    i = st.add_target_point(1000.0)
    assert st.move_target_point(i, 1000.0, -20.0) is True and st.target_points[i][1] == -12.0
    assert st.move_target_point(i, 1000.0, 10.0) is False and st.target_points[i][1] == 10.0



def test_pref_bass_does_not_fill_rolloff():
    """취향에서 저음을 올려도 롤오프(극저역)를 더 메우지 않음 — 저음이 바뀌면 AutoEQ 를 다시 해야 한다고 알림."""
    from app.core.filters import chain_response_db
    st = AppState()
    st.select_rig("5128", "HP")
    roll = st.device_target() - np.where(GRID < 60, 12 * np.log2(60 / GRID), 0)
    st.measurement = roll
    at = lambda hz: float(np.interp(np.log10(hz), np.log10(GRID), chain_response_db(st.all_filters(), GRID)))
    st.run_fit()
    assert not st.fit_needs_pref_refit()
    sub0, mid0 = at(20), at(150)
    st.set_pref_rel(bass=st.pref_rel().bass + 3)
    assert st.fit_needs_pref_refit(), "저음이 바뀌면 다시 맞춰야 함"
    assert at(20) > sub0 + 2, "다시 맞추기 전엔 (예전처럼) 롤오프까지 올라감"
    st.run_fit()
    assert not st.fit_needs_pref_refit()
    assert abs(at(20) - sub0) < 1.0 and at(150) > mid0 + 1.0, (sub0, at(20), mid0, at(150))
    # MoA 계열 타겟(저음 셸프 +5.6 을 미리 넣음)이어도 극저역 부스트는 +6 안 (예전: KSC75 20Hz +11)
    st2 = AppState()
    st2.select_rig("5128", "HP")
    moa = next(s_ for s_ in st2.target_list if s_.is_moa)
    st2.select_target(moa)
    assert st2.baked_pref.bass > 3
    st2.measurement = st2.device_target() - np.where(GRID < 80, 15 * np.log2(80 / GRID), 0)
    st2.run_fit()
    dev = chain_response_db(st2.device_fit, GRID)
    assert dev[GRID < 40].max() <= 6.5, dev[GRID < 40].max()


if __name__ == "__main__":
    test_full_flow(); print("OK test_full_flow")
    test_personalization_not_limited_by_bounds(); print("OK test_personalization_not_limited_by_bounds")
    test_fill_after_sweep(); print("OK test_fill_after_sweep")
    test_defaults_and_points(); print("OK test_defaults_and_points")
    test_pref_bass_does_not_fill_rolloff(); print("OK test_pref_bass_does_not_fill_rolloff")
