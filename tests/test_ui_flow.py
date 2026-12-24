"""가짜 Qt 로 UI 흐름 전체를 한 번 돌려 본다 (PySide6 없는 환경용)."""
import os, sys, tempfile
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
os.environ["XDG_CONFIG_HOME"] = str(TMP / "cfg")
os.environ["APPDATA"] = str(TMP / "cfg")

from tests import fakeqt  # noqa: E402
fakeqt.install()

from app.audio.engine import AudioEngine  # noqa: E402
AudioEngine.start = lambda self: setattr(self, "playing", True)
AudioEngine.stop = lambda self: setattr(self, "playing", False)
AudioEngine.output_devices = staticmethod(lambda: [])

from app.ui import common  # noqa: E402
common._Legend.place = lambda self: None               # 글자 폭을 재서 줄을 나누는 일 (진짜 Qt 로는 test_ui_processor 가)
from app.ui.main_window import MainWindow  # noqa: E402
from app.core.fr import GRID  # noqa: E402
from app.core.calibration import CAL_STEPS  # noqa: E402
from tests.test_core import _fake_iem  # noqa: E402
QMB, QFD = fakeqt.QMessageBox, fakeqt.QFileDialog


def pump(w, n=4):
    for _ in range(n):
        y = w.engine.process(512)
        assert np.all(np.isfinite(y))
    return y


def main():
    w = MainWindow()
    st = w.state
    assert w.vol.value() == 0 and abs(20 * np.log10(w.engine.master)) < 1e-9, "시작 볼륨 0dB"
    dt = w.device_tab
    names = [b.text() for b in dt.target_btns]
    print("  타겟 버튼(이어폰):", names)
    assert names[0] == "Harman 2025 MoA Average" and names[5:] == ["5128 DF"] and len(names) == 6
    DF_I = names.index("5128 DF")
    # 그래프 세로 범위: 기본 50dB, 바꾸면 모든 그래프가 같이 바뀌고 설정 파일에 남음
    from app.core import ui_prefs
    assert dt.plot._yr == (-22.0, 28.0) and w.export_tab.plot._yr == (-22.0, 28.0), dt.plot._yr
    assert dt.span_cb.currentText() == "세로 50 dB (기본값)" and [dt.span_cb.itemData(i) for i in range(3)] == [40, 50, 60]
    dt.span_cb.setCurrentIndex(0)
    assert dt.plot._yr == (-17.0, 23.0) and w.export_tab.plot._yr == (-17.0, 23.0)
    ui_prefs._cache = None
    assert ui_prefs.get("graph_y_span") == 40, "다시 켜도 유지"
    dt.span_cb.setCurrentIndex(1)
    assert dt.plot._yr == (-22.0, 28.0)
    dt.target_btns[4].click()                           # C4
    assert (st.pref.bass, st.pref.treble) == (9.0, -4.8) and st.tilt == 0.0 and dt.adj_bass.sb.value() == 0.0
    dt.target_btns[0].click()
    assert st.target.name == "Harman 2025 MoA Average" and st.pref.bass == 5.6 and st.tilt == 0.0
    assert dt.adj_bass.sb.value() == 0.0, "선호도 조정은 타겟 기준 0"
    assert not dt.adj_tilt.sb.isEnabled() if hasattr(dt.adj_tilt.sb, "isEnabled") else True
    dt.adj_tilt.sb.setValue(-2.0)                       # MoA: 틸트 잠금 → 무시
    assert st.tilt == 0.0
    dt.adj_bass.plus.click()                            # +0.5
    assert abs(st.pref.bass - 6.1) < 1e-9 and abs(st.pref_rel().bass - 0.5) < 1e-9
    dt.btn_reset_adj.click()
    assert st.pref.bass == 5.6
    dt.target_btns[DF_I].click()                           # 5128 DF
    assert st.target.name == "5128 DF" and st.tilt == -1.0 and st.pref.bass == 0.0
    assert dt.adj_tilt.sb.value() == -1.0
    dt.target_btns[0].click()
    assert st.pref.bass == 5.6 and st.tilt == 0.0
    # AutoEQ 기본값 = Squig
    a = st.autoeq
    assert (a.f_lo, a.f_hi, a.g_lo, a.g_hi, a.q_lo, a.q_hi, a.n_filters) == (20, 8000, -12, 12, 0.5, 3.0, 10)

    # 1. 측정치 → AutoEQ
    m = _fake_iem(st.base_curve)
    for ch in "LR":
        (TMP / f"IEM {ch}.txt").write_text("\n".join(f"{f:.4f}\t{v:.3f}" for f, v in zip(GRID, m)))
    modes = []
    dt.open_squig = lambda parent, rig, kind, mode="meas": modes.append(mode) or (
        [str(TMP / "IEM L.txt"), str(TMP / "IEM R.txt")], None)       # 불러오기 창에서 'PC에서 파일 선택'
    asked = []
    dt.ask_meas_pick = lambda parent, names, chans, tgt, mm: asked.append((names, len(chans), mm)) or 1
    dt.btn_fr.click()                                              # 처음 불러올 때 그래프 창에서 고름 → 'R 만'
    assert asked and asked[0][0] == ["IEM L.txt", "IEM R.txt"] and asked[0][1] == 2, asked
    assert modes == ["meas"]
    local_pick = dt.open_squig
    assert st.meas_pick == 1 and st.fit is not None and dt.meas_cb.currentIndex() == 2
    from app.ui.tab_device import channel_label
    assert channel_label("IEM L.txt", 0).startswith("L") and channel_label("x_R.txt", 1).startswith("R")
    assert channel_label("meas.txt", 1).startswith("2번")
    dt.ask_meas_pick = lambda *a: -1
    dt.btn_fr.click()                                              # 다시 불러오고 '평균'
    assert st.fit is not None, QMB.log
    assert len(dt.rows) == len(st.device_fit)
    assert dt.meas_cb.count() == 3 and st.meas_pick == -1 and "괜찮아요" in dt.meas_lb.text()
    dt.meas_cb.setCurrentIndex(2)                                  # R 만
    assert st.meas_pick == 1 and st.fit is not None and np.allclose(st.measurement, st.measurement_channels[1])
    assert "meas_ch0" in dt.plot._curves and "meas_ch1" not in dt.plot._curves, "안 고른 쪽만 회색"
    dt.meas_cb.setCurrentIndex(0)
    assert st.meas_pick == -1 and st.fit is not None
    print(f"  AutoEQ: {st.fit.error_before:.2f} → {st.fit.error_after:.2f} dB, 필터 {len(st.device_fit)}")
    # Squiglink 에서 불러오기 (검색 창은 바꿔 끼움): 같은 흐름 + 출처 표시
    from app.core.squig import SquigDB, SquigPhone
    sph = SquigPhone(SquigDB("Archive (IEMs)", "arc", "5128", "/", "https://arc.squig.link/"), "Test", "IEM", "Test IEM")
    asked_sq = []
    dt.open_squig = lambda parent, rig, kind, mode="meas": asked_sq.append((rig, kind)) or (
        [TMP / "IEM L.txt", TMP / "IEM R.txt"], sph)
    dt.btn_fr.click()
    assert asked_sq == [("5128", "IEM")] and st.fit is not None and len(st.measurement_channels) == 2
    assert "Squiglink Archive (IEMs)" in dt.files_lb.text() and "장비 5128" in dt.files_lb.text(), dt.files_lb.text()
    assert st.to_profile().measurement_source.startswith("Test IEM")
    fit_sq = st.fit
    dt.open_squig = lambda *a, **k: None
    dt.btn_fr.click()                                              # 창에서 취소 → 그대로
    assert st.fit is fit_sq
    dt.open_squig = local_pick
    dt.btn_fr.click()                                              # 파일로 다시 넣으면 출처 표시는 파일 이름
    assert "IEM L.txt" in dt.files_lb.text() and st.measurement_source is None
    assert all(0.5 <= f.q <= 3.0 for f in st.device_fit)
    assert all(f.q <= 2.01 for f in st.device_fit if f.fc > 8000)
    # Q 범위 바꾸고 다시
    dt.q_hi.setValue(1.2)
    dt.btn_fit.click()
    assert all(f.q <= 1.21 for f in st.device_fit), [f.q for f in st.device_fit]
    dt.btn_defaults.click()
    assert st.autoeq.q_hi == 3.0 and dt.q_hi.value() == 3.0
    dt.btn_fit.click()
    n0 = len(st.device_fit)
    # PEQ 표 직접 수정
    dt.rows[0].q.setValue(0.9)
    assert st.device_fit[0].q == 0.9
    dt.rows[1].type_cb.setCurrentText("HSC")
    assert st.device_fit[1].kind == "HSC"
    dt.rows[1].type_cb.setCurrentText("PK")
    dt.rows[2].chk.setChecked(False)
    assert not st.device_fit[2].enabled and st.device_fit[2] not in st.all_filters()
    dt.rows[2].chk.setChecked(True)
    assert not dt.btn_remove.isEnabled(), "고른 줄이 없으면 빼기 꺼짐"
    dt.btn_add.click()
    assert len(st.device_fit) == n0 + 1 and len(dt.rows) == n0 + 1
    assert not st.device_fit[-1].enabled and not dt.rows[-1].chk.isChecked(), "추가한 필터는 기본 꺼짐"
    dt.rows[-1].chk.setChecked(True)
    dt.rows[-1].fc.setValue(1500); dt.rows[-1].gain.setValue(-1.0)
    dt.btn_sort.click()
    assert [f.fc for f in st.device_fit] == sorted(f.fc for f in st.device_fit)
    dt.btn_toggle.click()
    assert not any(f.enabled for f in st.device_fit) and dt.btn_toggle.text() == "활성화"
    dt.btn_toggle.click()
    assert all(f.enabled for f in st.device_fit)
    i = [f.fc for f in st.device_fit].index(1500)
    last = st.device_fit[-1]
    dt.rows[i].select()                                  # 줄을 눌러 고르고 빼기 → 그 줄만 (맨 아래가 아니라)
    assert dt.btn_remove.isEnabled()
    dt.btn_remove.click()
    assert len(st.device_fit) == n0 and 1500 not in [f.fc for f in st.device_fit]
    assert (i == n0) or st.device_fit[-1] is last, "다른 줄은 그대로"
    assert not dt.btn_remove.isEnabled(), "뺀 뒤엔 선택 없음"
    # DF + 틸트 → 자동 재보정 (타이머는 가짜라 즉시)
    dt.target_btns[DF_I].click()
    assert st.fit is not None and st.tilt == -1.0
    dt.adj_tilt.minus.click()                           # -1.1
    dt.adj_tilt.sb.setValue(-1.5)
    assert st.tilt == -1.5
    from app.core.targets import tilt_curve
    from app.core.filters import chain_response_db
    extra = st.personal_target_curve() - st.base_curve - chain_response_db(st.pref.filters(), GRID)
    assert np.allclose(extra, tilt_curve(-1.5))
    assert np.allclose(st.fit.target, st.base_curve + tilt_curve(-1.5)), "틸트 바꾸면 재보정"
    print(f"  틸트 -1.5 재보정: {st.fit.error_before:.2f} → {st.fit.error_after:.2f} dB")
    # 그래프 점 편집: 끌어도 AutoEQ 는 그대로, AutoEQ 버튼을 눌러야 적용
    from app.core.targets import edit_offset
    fit_before, tgt_before = st.fit, st.device_target().copy()
    dt.on_add(1000.0)
    assert st.target_points == [(1000.0, 0.0)] and not st.points_dirty, "0dB 점만으로는 바뀐 것 없음"
    y0 = dt._point_heights()[0]
    assert abs(y0 - float(np.interp(3.0, np.log10(GRID), st.personal_target_curve()))) < 1e-6, "점은 타겟 선 위"
    band0 = st.pref_range_band()
    dt.on_drag(0, 1000.0, y0 + 1.0)                         # 끄는 중
    dt.on_drag(0, 1000.0, y0 - 20.0)                        # 너무 많이 내림 → -12dB 에서 멈춤
    assert st.target_points[0][1] == -12.0, st.target_points
    assert all(np.allclose(a, b) for a, b in zip(band0, st.pref_range_band())), "점을 끌어도 띠는 그대로"
    dt.on_drag(0, 1000.0, y0 + 2.0, finish=True)            # 놓음
    assert st.target_points == [(1000.0, 2.0)]
    # 되돌리기: 끌기 한 번 = 한 칸
    dt._undo_points()
    assert st.target_points == [(1000.0, 0.0)]
    dt._redo_points()
    assert st.target_points == [(1000.0, 2.0)]
    st.move_target_point(0, 1000.0, 8.0)                    # 올리는 쪽은 넉넉하게
    assert st.target_points == [(1000.0, 8.0)]
    dt._undo_points()                                       # (state 직접 이동은 되돌리기 항목 없음 → 끌기 전으로)
    assert st.target_points == [(1000.0, 0.0)]
    dt._redo_points(); dt.chk_range.setChecked(False); dt.chk_range.setChecked(True)
    assert st.target_points == [(1000.0, 8.0)]
    st.target_points = [(1000.0, 2.0)]
    assert st.fit is fit_before and np.allclose(st.device_target(), tgt_before), "놓아도 재계산 안 함"
    assert st.points_dirty and "AutoEQ" in dt.points_dirty_lb.text() and "점 편집 1개" in st.target_label()
    assert np.allclose(st.personal_target_curve() - st.target_without_points(), edit_offset(st.target_points))
    assert "points" in dt.plot._curves and "target_orig" in dt.plot._curves
    dt.on_add(4000.0)
    dt.on_add(1010.0)                                       # 기존 점과 너무 가까우면 무시
    assert [f for f, _ in st.target_points] == [1000.0, 4000.0]
    dt.on_drag(1, 500.0, 0.0)                               # 왼쪽 점을 넘어가지 못함
    assert st.target_points[1][0] > 1000.0
    dt.on_drag(1, 4000.0, dt._point_heights()[1] - 2.0, finish=True)
    dt.adj_tilt.sb.setValue(-1.4); dt.adj_tilt.sb.setValue(-1.5)     # 자동 재보정도 점은 반영 안 함
    assert st.points_dirty and np.allclose(st.fit.target, st.base_curve + tilt_curve(-1.5))
    dt.btn_fit.click()                                      # = 재계산
    assert not st.points_dirty and dt.points_dirty_lb.text() == ""
    assert np.allclose(st.fit.target, st.base_curve + tilt_curve(-1.5) + edit_offset(st.target_points))
    print(f"  점 편집 적용: 점 {st.target_points}, 오차 {st.fit.error_after:.2f} dB")
    # 프로필에 남음
    prof = st.to_profile()
    assert prof.target_points == st.applied_points and prof.target_points_pending == st.target_points
    # 리셋 → 아직 적용 전, AutoEQ 누르면 원래 타겟
    dt.btn_reset_points.click()
    assert st.target_points == [] and st.points_dirty
    dt._undo_points()                                       # 리셋도 되돌릴 수 있음
    assert len(st.target_points) == 2
    dt.btn_reset_points.click()
    dt.btn_fit.click()
    assert not st.points_dirty and np.allclose(st.fit.target, st.base_curve + tilt_curve(-1.5))
    # 불러오면 점과 보정 기준이 돌아옴
    st.apply_profile(prof)
    assert st.target_points == prof.target_points_pending and st.applied_points == prof.target_points
    assert np.allclose(st.fit.target, st.base_curve + tilt_curve(-1.5) + edit_offset(st.applied_points))
    # 타겟을 바꾸면 점은 지움 (한 번 물어봄)
    n_q = len(QMB.log)
    dt.target_btns[0].click()                               # MoA 평균
    assert QMB.log[n_q][0] == "question" and st.target_points == [] == st.applied_points
    dt._undo_points()                                       # 다른 타겟의 점으로는 되돌아가지 않음
    assert st.target_points == [] and not st.can_undo_points
    assert np.allclose(st.fit.target, st.device_target())
    dt.target_btns[DF_I].click()
    dt.adj_tilt.sb.setValue(-1.5)
    # EQ 저장
    QFD.next_save = str(TMP / "eq.txt")
    dt.btn_save_eq.click()
    assert (TMP / "eq.txt").read_text(encoding="utf-8").count("Filter") == len(st.all_filters())
    # 타겟 업로드
    (TMP / "My Target.txt").write_text("\n".join(f"{f}\t{v}" for f, v in zip(GRID, st.base_curve + 1)))
    tmodes = []
    dt.open_squig = lambda parent, rig, kind, mode="meas": tmodes.append(mode) or ([str(TMP / "My Target.txt")], None)
    dt.btn_target_up.click()
    user_items = lambda: [dt.user_cb.itemText(i) for i in range(1, dt.user_cb.count())]
    assert tmodes == ["target"] and user_items() == ["My"], user_items()
    assert "My" not in [b.text() for b in dt.target_btns], "업로드한 타겟은 버튼이 아니라 '내 타겟' 드롭다운에"
    assert len(dt.target_btns) == 6 and dt.user_cb.isEnabled()
    # 다른 기기의 측정(L/R)을 타겟으로 → L/R 평균으로 타겟 파일을 만들고 바로 그 타겟으로
    tgt_ph = SquigPhone(SquigDB("Archive (IEMs)", "arc", "5128", "/", "https://arc.squig.link/"), "Ref", "IEM", "Ref IEM")
    ref0 = np.array(st.base_curve, float)
    (TMP / "Ref L.txt").write_text("\n".join(f"{f}\t{v}" for f, v in zip(GRID, ref0 + 2)))
    (TMP / "Ref R.txt").write_text("\n".join(f"{f}\t{v}" for f, v in zip(GRID, ref0 + 4)))
    dt.open_squig = lambda parent, rig, kind, mode="meas": ([TMP / "Ref L.txt", TMP / "Ref R.txt"], tgt_ph)
    asked_ear = []
    # 다른 기기 측정 타겟 → 개인화를 쓸지 물어봄 (측정에서 만든 타겟이라 빼기 추천). 빼기 + 다음에도 물어봄
    dt.ask_ear_off = lambda parent, name, from_meas, cur: asked_ear.append((name, from_meas, cur)) or (
        (True, True) if from_meas else None)
    st.ear.gains["8k"] = 2.0
    n_with_ear = len(st.all_filters())
    dt.btn_target_up.click()
    assert st.target is not None and st.target.name == tgt_ph.title, (st.target, tgt_ph.title)
    assert asked_ear == [(tgt_ph.title, True, None)], asked_ear
    assert st.ear_off and dt.chk_ear_off.isChecked() and not st.ear_applied()
    assert not any("개인화" in f.label for f in st.all_filters()), "저장 EQ 에서 개인화 빠짐"
    assert any("개인화" in f.label for f in st.all_filters(ear=st.ear)), "개인화 탭 예측(ear 직접 넘김)은 그대로"
    dt.chk_ear_off.setChecked(False)                      # 기기 보정 탭 체크로 다시 켜기
    assert not st.ear_off and st.ear_applied()
    dt.chk_ear_off.setChecked(True)
    assert st.ear_off
    assert user_items() == ["My", tgt_ph.title] and st.fit is not None, user_items()
    assert dt.user_cb.currentText() == tgt_ph.title, "지금 타겟이 드롭다운에 표시"
    assert not any(b.isChecked() for b in dt.target_btns), "내 타겟을 쓰는 중엔 버튼은 모두 꺼짐"
    # 드롭다운으로 다른 내 타겟 고르기 → 버튼으로 돌아가면 드롭다운은 '고르기…'
    dt.user_cb.setCurrentIndex(1); dt.user_cb.activated.emit(1)
    assert st.target.name == "My" and st.fit is not None
    assert asked_ear[-1] == ("My", False, None) and not st.ear_off, "측정 아닌 내 타겟: 물어보되 닫으면 그대로"
    dt.target_btns[DF_I].click()
    assert st.target.name == "5128 DF" and dt.user_cb.currentIndex() == 0 and dt.target_btns[DF_I].isChecked()
    assert not st.ear_off and not st.is_user_target() and len(asked_ear) == 2, "내장 타겟은 안 물어보고 개인화 그대로"
    # 내 타겟 삭제: 지금 쓰는 타겟을 지우면 기본 타겟으로
    dt.user_cb.setCurrentIndex(1); dt.user_cb.activated.emit(1)
    my_path = st.target.path
    dt.btn_user_del.click()
    assert not my_path.exists() and user_items() == [tgt_ph.title], user_items()
    assert st.target is not None and st.target.name != "My" and st.fit is not None
    dt.user_cb.setCurrentIndex(1); dt.user_cb.activated.emit(1)
    assert st.target.name == tgt_ph.title and st.ear_off and asked_ear[-1] == (tgt_ph.title, True, True), "결정은 타겟마다 저장"
    st.set_ear_off(True, ask=False)                        # '다시 묻지 않기'
    n_ask = len(asked_ear)
    dt.target_btns[DF_I].click(); dt.user_cb.setCurrentIndex(1); dt.user_cb.activated.emit(1)
    assert len(asked_ear) == n_ask and st.ear_off
    st.ear.gains.pop("8k", None)
    from app.core.fr import load_on_grid as _log
    from app.core.fr import normalize_at as _na
    assert np.allclose(_log(st.target.path), _na(ref0), atol=2e-3), "L/R 평균, 1kHz = 0dB"
    assert "Squiglink Archive" in st.target.path.read_text(encoding="utf-8").splitlines()[0]
    dt.open_squig = local_pick
    # 헤드폰 / 다른 장비
    dt.kind_cb.setCurrentIndex(1)
    assert st.kind == "HP" and [s.name for s in st.target_list][-1] == "5128 DF" and len(st.target_list) == 6
    dt.rig_cb.setCurrentText("GRAS")                     # GRAS 헤드폰: 함께 넣은 Harman OE 2018 (MoA 프리셋은 5128 전용)
    assert st.target is not None and not st.target.is_moa and "harman oe 2018" in [s.name for s in st.target_list]
    assert not any(s.is_moa for s in st.target_list) and st.fit is not None, "다른 장비로 바꾸면 그 타겟으로 다시 보정"
    dt.rig_cb.setCurrentText("5128")
    dt.kind_cb.setCurrentIndex(0)
    assert st.kind == "IEM" and st.fit is not None, "복귀 시 자동 재보정"
    dt.target_btns[[b.text() for b in dt.target_btns].index("5128 DF")].click()
    # 켜 둔 채 타겟 파일을 바꿔 넣으면 창으로 돌아올 때 다시 읽음 (틸트 유지, 곡선이 바뀌면 AutoEQ 다시)
    from app.core import paths as _paths
    from app.core.targets import tilt_curve as _tc
    w.check_target_files()                                       # 바뀐 것 없음 → 그대로
    tilt0, fit0 = st.tilt, st.fit
    assert st.fit is fit0
    new_curve = st.base_curve + _tc(0.5)
    swap = _paths.user_targets_dir() / "5128" / "IEM" / "5128 DF Target.txt"
    swap.write_text("\n".join(f"{f}\t{v}" for f, v in zip(GRID, new_curve)), encoding="utf-8")
    w.check_target_files()
    assert st.target.name == "5128 DF" and st.tilt == tilt0 and np.allclose(st.base_curve, new_curve, atol=1e-3)
    assert st.fit is not None and st.fit is not fit0 and np.allclose(st.fit.target, st.device_target())
    swap.unlink()
    w.check_target_files()                                       # 지우면 원래 파일로
    assert not np.allclose(st.base_curve, new_curve, atol=1e-3) and st.fit is not None

    # 2. 개인화 — 6k·8k·10k·초고역 크기 비교
    cal = w.cal_tab
    import random as _random
    cal._rng = _random.Random(7)
    dt.target_btns[0].click()                                    # Harman 2025 MoA Average
    assert st.target.is_moa and st.fit is not None
    assert [c.key for c in CAL_STEPS] == ["3.5k", "6k", "8k", "10k", "fill", "air"]
    assert "팁" in cal.fit_lb.text()
    cal._seal(); pump(w)
    assert w.pb._src_id == "seal:side"
    cal._seal_answer(0)                                            # 왼쪽으로 쏠림
    assert w.pb._src_id.startswith("seal:pair"); pump(w)
    cal._seal_answer(1); cal._seal_answer(1)                       # 작아요 → +6 해도 작아요
    assert "오른쪽" in cal.seal_lb.text() and "6dB" in cal.seal_lb.text(), cal.seal_lb.text()
    assert "취향" in cal.seal_lb.text() and "EQ 로 메우기보다" in cal.seal_lb.text(), "누설은 EQ 대신 착용·취향으로 안내"
    cal._seal(); cal._seal_answer(1); cal._seal_answer(0)
    assert "정상" in cal.seal_lb.text()
    row = {c.key: i for i, c in enumerate(CAL_STEPS)}
    assert w.steps_done()[0] and w.nav.count() == 4 and w.nav.item(0).text().startswith("✓") \
        and not w.nav.item(1).text().startswith("✓"), "사이드바 완료 표시"
    assert "기기 보정" in w.nav.item(0).text() and "개인화" in w.nav.item(1).text(), "개인화 창에서도 측정 · AutoEQ 부터"
    assert cal.btn_begin.isEnabled() and cal.btn_begin.text() == "▶ 개인화 시작", cal.btn_begin.text()
    assert cal.passes == 1, "기본 1바퀴 (흔들린 단계만 한 번 더)"
    cal.pass_sb.setValue(3)                                        # 여러 바퀴 흐름 확인 (설정으로 늘릴 수 있음)
    cal.btn_begin.click()                                          # 가운데 시작 버튼 = 1단계부터
    assert cal.idx == 0 and not cal.btn_begin.isEnabled()
    assert cal.sc is not None and cal._band_mode
    band_truth = {"3.5k": -1.5, "6k": -2.0, "8k": 1.5, "10k": -1.0, "air": 0.5}   # 같은 크기 점(dB)
    guard = 0
    while cal.sc is not None and guard < 60:
        guard += 1
        key = CAL_STEPS[cal.idx].key
        assert cal._band_mode and w.pb._src_id.startswith("band:")
        dx = cal.sc.x - band_truth[key]
        cal._pick("A" if dx > 0.4 else ("B" if dx < -0.4 else "same"))
    assert any(x[0] == "info" and x[1][0] == "착용 확인" for x in QMB.log), "처음 시작할 때 착용 주의"
    assert cal.between and "다시 착용" in cal.title_lb.text(), cal.title_lb.text()
    assert cal.passes == 3 and "2바퀴 시작" in cal.btn_next_pass.text(), "3바퀴 설정"
    from app.core import ui_prefs as _up
    cal.pass_sb.setValue(5); assert _up.get("cal_passes_v2") == 5 and cal.passes == 5, "바퀴 수 설정은 기억"
    cal.pass_sb.setValue(3); assert _up.get("cal_passes_v2") == 3
    assert cal.btn_end_now.text().startswith("1바퀴로 끝내기")

    def run_pass(truth):
        guard, seen = 0, set()
        while cal.sc is not None and guard < 60:
            guard += 1
            key = CAL_STEPS[cal.idx].key
            seen.add(key)
            dx = cal.sc.x - truth[key]
            cal._pick("A" if dx > 0.4 else ("B" if dx < -0.4 else "same"))
        return seen

    cal.btn_next_pass.click()
    assert cal.pass_no == 2 and CAL_STEPS[cal.idx].key == "3.5k"
    assert cal.sc.start == round(cal.trials["3.5k"][1] * 2) / 2, "2바퀴부터 앞 결과 근처에서 출발"
    assert "2/3바퀴" in cal.title_lb.text(), cal.title_lb.text()
    seen2 = run_pass(dict(band_truth, **{"10k": 3.0}))              # 10k 만 2바퀴가 4dB 튐
    assert "air" in seen2 and set(cal.trials["air"]) == {1, 2}, "초고역도 여러 바퀴 (러프 = 2dB 간격·1dB 단위만)"
    assert cal.between and "2바퀴 끝" in cal.title_lb.text(), "기본 3바퀴: 2바퀴 뒤에도 다시 착용 안내"
    assert st.ear_uncertain == {"10k"}, "2바퀴까지는 10k 가 불확실"
    cal.btn_next_pass.click()
    assert cal.pass_no == 3
    assert cal.sc.start == round(np.mean([cal.trials["3.5k"][1], cal.trials["3.5k"][2]]) * 2) / 2, "앞 바퀴들 평균"
    seen3 = run_pass(dict(band_truth, **{"10k": -1.5}))             # 3바퀴는 1바퀴와 비슷 → 2바퀴만 빼고 평균
    assert "air" in seen3 and set(cal.trials["air"]) == {1, 2, 3}
    assert st.ear_uncertain == set(), st.ear_uncertain
    # 검수: 바퀴를 다 돌면 단계마다 값이 적용된 비교 소리 → 유지 / 폐기 / 다시 하기
    assert not cal.between and cal.reviewing and "검수 1/5" in cal.title_lb.text(), cal.title_lb.text()
    assert w.pb._src_id.startswith("band:3.5k:") and w.pb.owner is cal and cal.sc is None
    g35 = st.ear.gains["3.5k"]
    cal._prev_step(); cal._skip(); assert cal.review_pos == 0 and cal.reviewing, "검수 중엔 단계 이동 버튼 무시"
    assert not cal.btn_rev_back.isEnabled(), "첫 검수엔 되돌릴 결정이 없음"
    cal.btn_rev_drop.click()                                        # 3.5k 폐기 → 이전 값(없음)으로
    assert "3.5k" not in st.ear.gains and cal.btn_rev_back.isEnabled()
    cal.btn_rev_back.click()                                        # 잘못 눌렀음 → 이전 검수 다시 하기
    assert "검수 1/5" in cal.title_lb.text() and st.ear.gains["3.5k"] == g35 and "3.5k" not in cal.review_result
    assert not cal.btn_rev_back.isEnabled()
    cal.btn_rev_drop.click()
    assert "3.5k" not in st.ear.gains and cal.review_result["3.5k"] == "drop"
    assert "검수 2/5" in cal.title_lb.text() and w.pb._src_id.startswith("band:6k:")
    cal.btn_rev_ok.click(); cal.btn_rev_ok.click()                  # 6k · 8k 유지
    assert "검수 4/5" in cal.title_lb.text() and w.pb._src_id.startswith("band:10k:")
    old10 = dict(cal.trials["10k"])
    cal.btn_rev_redo.click()                                        # 10k 다시 하기 → 1바퀴부터
    assert cal.sc is not None and CAL_STEPS[cal.idx].key == "10k" and "1/3바퀴" in cal.title_lb.text(), cal.title_lb.text()
    assert cal.pass_no == 1 and cal.sc.start == 0 and "10k" not in cal.trials
    for n in (1, 2, 3):
        seen = run_pass(dict(band_truth, **{"10k": -1.0}))
        assert seen == {"10k"}, "그 단계만"
        if n < 3:
            assert cal.between and f"{n}바퀴 끝" in cal.title_lb.text() and not cal.btn_rev_ok.isEnabled()
            cal.btn_next_pass.click()
    assert cal.reviewing and "검수 4/5" in cal.title_lb.text(), "다시 한 뒤 같은 단계를 새 값으로 다시 검수"
    assert set(cal.trials["10k"]) == {1, 2, 3} and cal.trials["10k"] != old10
    assert st.ear.gains["10k"] == st.band_gain(CAL_STEPS[row["10k"]], cal.combined_x("10k")[0], cal.ranges["10k"][:2])
    cal.btn_rev_ok.click()                                          # 새 값 유지 → '다시 함'
    assert cal.review_result["10k"] == "redo" and "검수 5/5" in cal.title_lb.text()
    cal.btn_rev_ok.click()                                          # 초고역 유지
    assert not cal.reviewing and "완료" in cal.title_lb.text() and "폐기" in cal.hint_lb.text()
    assert cal.review_result == {"3.5k": "drop", "6k": "keep", "8k": "keep", "10k": "redo", "air": "keep"}
    d10 = cal.combine_detail("10k")
    d10 = cal.combine_detail("10k")
    assert d10["dropped"] is None and not d10["unc"] and d10["rule"] == "평균", (cal.trials["10k"], d10)
    # 결과 비교표: 바퀴별 값 · 이전 → 지금 · 실제 소리 변화
    rows = {r["key"]: r for r in cal.result_rows()}
    assert set(rows) == {"3.5k", "6k", "8k", "10k", "air"}, rows.keys()
    assert all(set(r["passes"]) == {1, 2, 3} and r["before"] == 0.0 for r in rows.values())
    assert rows["3.5k"]["after"] == 0.0 and rows["3.5k"]["review"] == "drop" and rows["10k"]["review"] == "redo"
    assert all(abs(r["delta"] - (r["after"] - r["before"])) < 0.051 for r in rows.values())
    assert rows["6k"]["after"] < 0 and rows["6k"]["heard"] < 0, rows["6k"]
    # 합친 소리 = 이 단계 효과 + 이웃이 번진 몫. 이웃이 1dB 넘게 번지면 이름 표시
    for r in rows.values():
        assert abs(r["self_heard"]) <= abs(r["heard"]) + 3.0
        assert r["near"] is None or r["near"] != r["title"]
    from app.core.calibration import CAL_STEPS as _CS
    st8 = next(s_ for s_ in _CS if s_.key == "8k")
    saved = dict(cal.trials.get("8k", {}))
    cal.trials["8k"] = {1: -9.0, 2: -9.0, 3: -9.0}                 # 범위(-6) 넘게 필요 → '범위 끝에 막힘'
    r8 = {r["key"]: r for r in cal.result_rows()}["8k"]
    assert r8["need"] is not None and r8["need"] < r8["combined"] == st8.lo, r8
    cal.trials["8k"] = saved
    tbl = cal.result_table
    assert tbl.rowCount() == 5
    r10 = [r for r in range(5) if tbl.item(r, 0).text().startswith("고역 피크 10")][0]
    assert "다시 함" in tbl.item(r10, 6).text() and tbl.item(r10, 4).text().startswith("±")
    r6 = [r for r in range(5) if tbl.item(r, 0).text().startswith("고역 피크 6")][0]
    assert "유지" in tbl.item(r6, 6).text() and "낮춤" in tbl.item(r6, 10).text(), [tbl.item(r6, c).text() for c in range(11)]
    assert rows["10k"]["spread"] is not None and rows["10k"]["spread"] <= 1.0, rows["10k"]
    # 기록은 state.ear_log 로 (프로필 저장) · 내보내기 주석 한 줄
    log = st.ear_log
    assert log["passes"] == 3 and log["review"]["3.5k"] == "drop" and set(log["trials"]["6k"]) == {"1", "2", "3"}
    note = st.ear_note()
    assert note.startswith("Personalization: ") and "6k -" in note and "3 passes" in note and "dropped: 3.5k" in note, note
    apo = w.export_tab._apo_text().splitlines()
    assert "# " + note in apo[:3], apo[:3]
    assert "낮아진 곳" in cal.result_lb.text() and "6kHz" in cal.result_lb.text(), cal.result_lb.text()
    print("  결과 비교:", cal.result_lb.text())
    # 합치는 규칙: 2개는 2dB 넘게 다르면 방향이 다르면 0, 같으면 작은 쪽 / 3개는 혼자 튀는 한 번을 빼고
    saved_trials = dict(cal.trials["10k"])
    cal.trials["10k"] = {1: -1.0, 2: -4.0}
    assert cal.combined_x("10k") == (-1.0, True)
    cal.trials["10k"] = {1: 2.0, 2: -1.5}
    assert cal.combined_x("10k") == (0.0, True)
    cal.trials["10k"] = {1: -2.0, 2: -3.0}
    assert cal.combined_x("10k") == (-2.5, False)
    cal.trials["10k"] = {1: -1.0, 2: -4.0, 3: -1.5}
    assert cal.combined_x("10k") == (-1.25, False) and cal.combine_detail("10k")["dropped"] == 2
    cal.trials["10k"] = {1: 2.0, 2: -1.5, 3: -4.0}
    assert cal.combined_x("10k") == (0.0, True)
    cal.trials["10k"] = {1: -1.0, 2: -4.0, 3: -5.0}
    assert cal.combined_x("10k") == (-4.5, False), "1바퀴가 혼자 튐"
    cal.trials["10k"] = saved_trials
    st.apply_step(CAL_STEPS[row["3.5k"]], g35)                     # 폐기한 3.5k 는 아래 확인을 위해 되돌려 둠
    for k, xt in band_truth.items():
        stp = CAL_STEPS[row[k]]
        got = st.current_step_value(stp)
        want = st.band_gain(stp, cal.combined_x(k)[0] if k == "10k" else xt, cal.ranges[k][:2])
        assert abs(got - want) <= 1.0, (k, got, want)
    assert float(st.ear.gains["air"]).is_integer(), "러프: 1dB 단위"
    print(f"  개인화 → {st.ear.gains}")
    assert cal.ranges["air"] == (-4, 4, False), "초고역은 고정 범위"
    hsc12 = [f for f in st.all_filters() if f.kind == "HSC" and f.fc == 12000]
    # 12k 셸프 = 개인화 초고역만 (취향 고음은 논문 셸프 그대로 20kHz 까지, 되돌림 없음)
    air = st.ear.gains["air"]
    assert (len(hsc12) == 1 and abs(hsc12[0].gain - air) < 0.06) if abs(air) >= 0.05 else not hsc12, (hsc12, air)
    # AutoEQ 범위를 8kHz 위로: 개인화 고역과 겹친다는 경고 + AutoEQ 누르면 확인
    assert dt.range_warn_lb.text() == ""
    fit_prev = st.fit
    dt.f_hi.setValue(14000)
    assert "개인화 고역" in dt.range_warn_lb.text(), dt.range_warn_lb.text()
    n_q = len(QMB.log)
    QMB.question = staticmethod(lambda *a: (QMB.log.append(("question", a[1:])), QMB.StandardButton.No)[1])
    dt.btn_fit.click()                                           # 아니요 → 안 돌림
    assert QMB.log[n_q][0] == "question" and "두 번" in QMB.log[n_q][1][1] and st.fit is fit_prev
    QMB.question = staticmethod(lambda *a: (QMB.log.append(("question", a[1:])), QMB.StandardButton.Yes)[1])
    dt.btn_fit.click()                                           # 예 → 돌림
    assert st.fit is not fit_prev and st.autoeq.f_hi == 14000
    saved_ear = dict(st.ear.gains)
    st.ear.gains = {}
    st.notify("ear")
    assert "삽입 깊이" in dt.range_warn_lb.text()                 # 개인화 전: 다른 안내
    st.ear.gains = saved_ear
    dt.btn_defaults.click(); dt.btn_fit.click()
    assert st.autoeq.f_hi == 8000 and dt.range_warn_lb.text() == ""
    # 초고역을 많이 올리면 프리앰프 안내
    flashes = []
    cal._flash = lambda text, *a: flashes.append(text)          # 가짜 타이머가 바로 지워서 내용을 따로 받음
    cal._apply_done(CAL_STEPS[row["air"]], 4.0)
    assert "프리앰프" in flashes[-1] and st.ear.gains["air"] == 4.0, flashes
    del cal._flash
    cal._apply_done(CAL_STEPS[row["air"]], saved_ear["air"])
    # 범위 끝까지 밀어도 경계 표시는 그대로 (개인화는 판정에서 빠짐)
    for k in ("6k", "8k", "10k"):
        stp = CAL_STEPS[row[k]]
        st.apply_step(stp, st.step_range(stp)[1])
    # 되돌리기 / 확정 / 건너뛰기
    cal.list.setCurrentRow(row["6k"]); cal._restart_selected()
    cal._pick("B")                                               # 기준이 더 큼 → 테스트 올림
    cal._undo(); assert cal.sc.rounds == 0
    assert cal.sc.start == 0, "끝난 단계 다시 하기 = 1바퀴부터 (예측값에서 시작)"
    assert sorted(t.x for t in cal.sc.tracks) == [-2.0, 2.0], "위·아래 두 계단"
    cal._pick("B")
    sc6 = cal.sc
    cal.btn_confirm.click()
    assert sc6.done and cal.trials["6k"] == {1: sc6.result}, (sc6.result, cal.trials["6k"])
    assert cal.between and cal.btn_end_now.text().startswith("1바퀴로 끝내기")
    cal.btn_end_now.click()
    assert st.ear.gains["6k"] == st.band_gain(CAL_STEPS[row["6k"]], cal.combined_x("6k")[0], cal.ranges["6k"][:2])
    assert cal.reviewing and "검수 1/1" in cal.title_lb.text(), "끝난 뒤 한 단계만 다시 하면 그 단계만 검수"
    cal.btn_rev_ok.click()
    assert not cal.reviewing and "완료" in cal.title_lb.text()
    cal.list.setCurrentRow(row["8k"])
    assert cal.sc is None and "완료" in cal.title_lb.text()
    assert w.pb._src_id.startswith("band:8k:"), w.pb._src_id     # 옛 A/B 합성 신호(hihat_open 등) 아님
    for k in ("10k", "air"):
        cal.list.setCurrentRow(row[k])
        assert w.pb._src_id.startswith(f"band:{k}:"), w.pb._src_id
    cal.list.setCurrentRow(row["8k"])
    cal._restart_selected(); assert cal.sc is not None and CAL_STEPS[cal.idx].key == "8k"
    cal.btn_skip.click(); assert cal.sc is None
    assert cal.list.currentRow() == -1 or "완료" not in cal.title_lb.text()
    # ---- 앞·뒤 순서 무작위: 버튼(앞/뒤)을 순서에 맞게 '테스트가 큼 / 기준이 큼'으로 ----
    cal.list.setCurrentRow(row["6k"]); cal._restart_selected()
    assert cal.sc is not None and cal._band_mode
    assert cal.btn_pick_a.text() == "낮은 소리가 더 커요" and cal.btn_pick_b.text() == "높은 소리가 더 커요"
    assert "앞" not in cal.round_lb.text() and "기준 1kHz" in cal.round_lb.text(), "순서는 안 보여줌"
    orders = set()
    for _ in range(16):
        cal._round()
        orders.add(cal._test_first)
        assert w.pb._src_id.endswith(":t" if cal._test_first else ":r"), w.pb._src_id
    assert orders == {True, False}, "순서는 매번 무작위"
    sc = cal.sc
    for tf, btn, want in ((True, cal.btn_pick_b, "high"), (False, cal.btn_pick_a, "low")):   # 순서와 상관없이 높낮이로
        cal._test_first = tf                                      # B = 높은 소리(6k 테스트)가 큼 → 내림 / A = 낮은 소리(기준)가 큼 → 올림
        tr, x0 = sc.active, sc.x
        btn.click()
        assert tr.history[-1] == (x0, want), tr.history
    # 비교가 바뀌면 새 쌍은 끝쪽 쉼(0.4초)에서 시작 → 잠깐 쉬고 처음부터
    from app.ui.tab_calibration import ROUND_LEAD_S
    assert abs((w.engine.duration_sec - w.engine.position_sec) - ROUND_LEAD_S) < 0.01, w.engine.position_sec
    cal._confirm()
    cal.btn_end_now.click()
    if cal.reviewing:
        cal.btn_rev_ok.click()
    assert not cal.reviewing and "catch" not in st.ear_log
    # ---- 설정한 바퀴 뒤에도 갈린 단계는 그 단계만 한 바퀴 더 (최대 5바퀴) ----
    cal.list.setCurrentRow(row["10k"]); cal._restart_selected()
    for n, t10 in enumerate((-3.5, 1.0, 4.0), 1):                 # 바퀴마다 크게 다름 → 혼자 튄 한 번을 빼도 갈림
        run_pass(dict(band_truth, **{"10k": t10}))
        if n < 3:
            cal.btn_next_pass.click()
    assert cal.between and cal._extra_keys == {"10k"} and "갈린" in cal.title_lb.text(), cal.title_lb.text()
    assert "4바퀴" in cal.btn_next_pass.text() and "10k만" in cal.btn_next_pass.text(), cal.btn_next_pass.text()
    cal.btn_next_pass.click()
    assert cal.pass_no == 4 and CAL_STEPS[cal.idx].key == "10k"
    run_pass(dict(band_truth, **{"10k": 1.5}))
    while cal.between:                                            # 아직 갈렸으면 5바퀴까지
        assert cal.pass_no < 5
        cal.btn_next_pass.click()
        run_pass(dict(band_truth, **{"10k": 1.5}))
    assert {1, 2, 3, 4} <= set(cal.trials["10k"]) and max(cal.trials["10k"]) <= 5, cal.trials["10k"]
    if cal.reviewing:
        cal.btn_rev_ok.click()
    assert not cal.reviewing and not cal.between and cal._extra_keys is None
    # ---- 기본 1바퀴: 한 바퀴 안에서 대답이 흔들린 단계만 한 번 더 → 검수에서 0.5dB 씩 다듬기 ----
    cal.pass_sb.setValue(1)
    cal.list.setCurrentRow(row["10k"]); cal._restart_selected()
    guard = 0
    while cal.sc is not None and guard < 60:                      # 위 계단엔 +2, 아래 계단엔 -2 처럼 답함 → 흔들림
        guard += 1
        dx = cal.sc.x - (-1.0 if cal.sc.cur == 0 else -5.0)
        cal._pick("A" if dx > 0.4 else ("B" if dx < -0.4 else "same"))
    assert cal.between and cal._extra_keys == {"10k"} and "2바퀴" in cal.btn_next_pass.text(), cal.btn_next_pass.text()
    cal.btn_next_pass.click()
    run_pass(dict(band_truth, **{"10k": -3.0}))                    # 이번엔 안 흔들림 → 검수로
    assert not cal.between and cal.reviewing and "검수 1/1" in cal.title_lb.text(), (cal.review_result, cal.trials["10k"], cal._baseline, st.ear.gains.get("10k"))
    assert cal.btn_rev_up.isVisible() and cal.btn_rev_down.isVisible()
    g0 = st.ear.gains["10k"]
    cal.btn_rev_up.click()
    assert abs(st.ear.gains["10k"] - (g0 + 0.5)) < 1e-9 and w.pb._src_id.startswith("band:10k:"), st.ear.gains["10k"]
    for _ in range(10):
        cal.btn_rev_up.click()
    assert st.ear.gains["10k"] <= g0 + 3.0 + 1e-9, "맞춘 값 +3dB 까지만"
    for _ in range(4):
        cal.btn_rev_down.click()
    g1 = st.ear.gains["10k"]
    assert abs(g1 - round(g1 * 2) / 2) < 1e-9, "0.5dB 단위"
    cal.btn_rev_ok.click()
    assert not cal.reviewing and st.ear.gains["10k"] == g1 and cal.review_result["10k"] == "keep"
    # 단계 목록에서 끝난 단계 고르기 → '다시' 옆 ±0.5dB 로 바로 다듬기 (단계 범위 안)
    cal.list.setCurrentRow(row["6k"]); cal.list.setCurrentRow(row["10k"])
    assert cal.btn_adj_up.isVisible() and cal.btn_adj_down.isVisible() and cal.btn_restart.isVisible()
    st.ear_uncertain.add("10k")
    cal.btn_adj_down.click()
    assert abs(st.ear.gains["10k"] - (g1 - 0.5)) < 1e-9 and "10k" not in st.ear_uncertain
    assert w.pb._src_id.startswith("band:10k:") and cal.list.currentRow() == row["10k"] and cal.btn_adj_up.isVisible()
    st10 = cal._st(row["10k"])
    for _ in range(30):
        cal.btn_adj_down.click()
    assert st.ear.gains["10k"] >= st10.lo - 1e-9, "단계 범위 아래로는 안 감"
    cal.btn_adj_up.click()
    cal.level_cb.setCurrentText("크게"); assert w.pb.listen_spl == 85.0
    # 톤 제너레이터: 슬라이더로 직접 움직이며 튀는 곳·꺼지는 곳 표시 → 적용
    from app.core import sweep as _sw
    assert not cal.btn_peak.isEnabled() and not cal.btn_sweep_apply.isEnabled(), "톤을 켜야 표시"
    cal.btn_sweep.click()
    assert w.pb._src_id.startswith("tone:") and cal._tone is not None and w.engine._tone is cal._tone and not st.ear.fc
    assert cal.btn_sweep.text().startswith("■")
    g8 = st.ear.gains["8k"]
    cal.tone_slider.setValue(_sw.freq_to_slider(8600.0))
    assert abs(cal._tone.freq / 8600.0 - 1) < 0.002 and "8.60 kHz" in cal.tone_lb.text(), cal.tone_lb.text()
    cal.btn_peak.click()
    cal.btn_tone_up.click(); cal.btn_tone_down.click()             # ◀ ▶ 로 미세 조정
    cal.btn_peak.click()                                           # 같은 곳 근처 두 번 → 하나로
    cal.tone_slider.setValue(_sw.freq_to_slider(11000.0)); cal.btn_peak.click()
    cal.btn_mark_undo.click()                                      # 잘못 눌렀음 → 지움
    cal.tone_slider.setValue(_sw.freq_to_slider(9550.0)); cal.btn_notch.click()
    assert [k for k, _ in cal._marks] == ["peak", "peak", "notch"] and "튐" in cal.marks_lb.text()
    cal.btn_sweep_apply.click()
    assert cal._tone is None and not cal._sweep_on and cal._marks == []
    assert st.ear.fc == {"8k": 8600.0}, st.ear.fc
    assert "8k" not in st.ear.gains and "6k" in st.ear.gains, "옮긴 단계만 값 지움"
    assert len(st.ear_notches) == 1 and 9000 < st.ear_notches[0] < 9600
    assert cal._st(row["8k"]).title == "고역 피크 8.6kHz"
    cal.list.setCurrentRow(row["8k"])
    assert cal.sc is not None and w.pb._src_id.startswith("band:8k:") and cal.pass_no == 1
    cal._confirm()                                                 # 바로 확정 = 두 계단 가운데(0) → 바뀐 값 없음
    cal.btn_end_now.click()
    assert not cal.reviewing and cal.review_result.get("8k") == "auto", "0.5dB 안 바뀐 단계는 검수 없이 자동 유지"
    # AutoEQ 컷 되돌리기: 해당 없으면 목록에서 건너뜀, 옮긴 피크(8.6k) 옆에 AutoEQ 컷이 남으면 생김
    assert st.ear.fill is None and "해당 없음" in cal.list.item(row["fill"]).text()
    cal.list.setCurrentRow(row["fill"]); assert cal.sc is None, "해당 없으면 시작 안 함"
    from app.core.filters import Biquad as _Bq
    st.device_fit.append(_Bq("PK", 7500, -3.0, 3.0, "기기 보정"))
    st.notify("fit")
    assert st.ear.fill == (7500, 3.0, 3.0), st.ear.fill
    assert "7.5kHz" in cal.list.item(row["fill"]).text()
    cal.list.setCurrentRow(row["fill"])
    assert cal.sc is not None and w.pb._src_id.startswith("band:fill:") and cal.ranges["fill"][:2] == (0, 3.0)
    assert "올리기만" in cal.range_lb.text()
    for _ in range(3):
        cal._pick("B")                                            # 기준이 더 큼 → 올림 (상한에서 멈춤)
        if cal.sc is None:
            break
    if cal.sc is not None:
        cal._confirm()
    assert 0 < st.ear.gains["fill"] <= 3.0, st.ear.gains
    st.device_fit.pop(); st.notify("fit")                         # AutoEQ 를 다시 해서 컷이 없어짐 → 값도 지움
    assert st.ear.fill is None and "fill" not in st.ear.gains and "fill" not in cal.trials
    assert "8k" in st.ear.gains
    st.apply_step(cal._st(row["8k"]), g8)
    assert any(f.kind == "PK" and f.fc == 8600 for f in st.all_filters()), "내보내기에 옮긴 위치"
    # 좌우 밸런스 (자세히: 1k · 250 · 500 · 700 · 2k · 3k · 4k · 6k · 8k, 한 대역씩): 1k 오른쪽 +1 → L 을 1dB 깎음
    assert cal.bal_mode_cb.currentData() == "detail" and "1/9" in cal.bal_band_lb.text()
    cal.bal_slider.setValue(2)
    assert st.balance == {"1k": 1.0}
    cal.btn_bal_play.click()
    ys = np.concatenate([w.engine.process(512) for _ in range(300)])[48000:]
    lr = 20 * np.log10(np.sqrt(np.mean(ys[:, 1] ** 2)) / np.sqrt(np.mean(ys[:, 0] ** 2)))
    assert abs(lr - 1.0) < 0.15, lr
    cal.btn_bal_next.click()                                        # 250Hz: 안 맞춘 대역은 이어짐(1k 값)
    assert "2/9 · 250Hz" in cal.bal_band_lb.text() and cal.bal_slider.value() == 2 and "이어짐" in cal.bal_val.text()
    assert w.pb._src_id.startswith("bal:250:"), "듣는 중이면 다음 대역도 바로"
    cal.bal_slider.setValue(-2)                                     # 250Hz 는 왼쪽 +1 (베이스가 오른쪽으로 쏠림)
    for _ in range(7):
        cal.btn_bal_next.click()                                    # 500 · 700 · 2k · 3k · 4k · 6k 는 지금 값으로 확정
    assert "9/9" in cal.bal_band_lb.text() and set(st.balance) == {"1k", "250", "500", "700", "2k", "3k", "4k", "6k"}
    f250 = np.array([60.0, 250.0])
    L, R = st.channel_eq()
    assert np.all(np.abs((R.response_db(f250) - L.response_db(f250)) + 1.0) < 0.5), "250 아래도 그 값 그대로"
    cal.bal_slider.setValue(-2)                                     # 8k 는 왼쪽 +1
    from app.core.balance import diff_curve
    L, R = st.channel_eq()
    fchk = np.geomspace(800, 9000, 60)
    err = (R.response_db(fchk) - L.response_db(fchk)) - diff_curve(st.balance, fchk)
    assert np.max(np.abs(err)) < 0.6, np.max(np.abs(err))
    assert max(L.response_db(fchk).max(), R.response_db(fchk).max()) <= 1e-6, "깎기만"
    cal.bal_slider.setValue(9)
    assert "⚠" in cal.bal_lb.text(), "3dB 넘으면 경고"
    cal.bal_slider.setValue(-2)
    assert "⚠" not in cal.bal_lb.text()
    cal.btn_bal_next.click()
    assert "끝" in cal.bal_lb.text() and w.pb.owner is None
    cal.bal_mode_cb.setCurrentIndex(cal.bal_mode_cb.findData("detail10"))   # 자세히 + 10k: 10번째 대역
    for _ in range(9):
        cal.btn_bal_next.click()
    assert "10/10" in cal.bal_band_lb.text() and "이어짐" in cal.bal_val.text() and cal.bal_slider.value() == -2
    cal.bal_slider.setValue(-4)                                     # 10k 는 왼쪽 +2
    assert st.balance["10k"] == -2.0
    L, R = st.channel_eq()
    f10 = np.array([10000.0])
    assert abs(float((R.response_db(f10) - L.response_db(f10))[0]) + 2.0) < 0.6
    cal.bal_mode_cb.setCurrentIndex(0)                              # 자세히로 돌아가면 10k 는 빠짐
    assert "10k" not in st.balance and "1/9" in cal.bal_band_lb.text()
    st.balance["10k"] = -2.0; cal._sync_balance()                   # 10k 값이 있는 프로필 → '자세히 + 10k'
    assert cal.bal_mode_cb.currentData() == "detail10"
    cal.bal_mode_cb.setCurrentIndex(1)                              # 빠르게: 250 · 700 · 2k · 3k · 6k · 10k 는 빠짐
    assert set(st.balance) == {"1k", "500", "4k", "8k"} and "1/4" in cal.bal_band_lb.text()
    cal.bal_mode_cb.setCurrentIndex(0)

    # 3. 취향 — 저음 → 고음 A/B, 결과는 가장 가까운 프리셋 (내 음악)
    pt = w.pref_tab
    from tests.fixtures import drum_like, hats_like, write_wav
    from app.audio.loudness import integrated_lufs
    write_wav(TMP / "songs" / "drum.wav", drum_like() * 2.5)       # 업로드 음원 흉내 (자산 파일 대신)
    write_wav(TMP / "songs" / "chime.wav", hats_like())
    QFD.next_open = [str(TMP / "songs" / "drum.wav")]
    pt.btn_music.click()
    assert w.music.get() is not None and "drum" in pt.music_lb.text() and "drum" in w.export_tab.music_lb.text()
    assert abs(integrated_lufs(w.music.get()[1]) + 14.0) < 0.2, "업로드 음원도 -14 LUFS 로"
    QFD.next_open = [str(TMP / "songs" / "chime.wav")]
    w.export_tab.btn_music.click()
    assert [Path(p).name for p in w.music.library] == ["chime.wav", "drum.wav"], w.music.library
    assert pt.picker.combo.count() == 3 and w.export_tab.picker.combo.currentText() == "chime.wav"
    pt.picker.combo.setCurrentIndex(2)                            # 라이브러리에서 drum 다시 고르기
    assert "drum" in w.music.key and w.export_tab.picker.combo.currentText() == "drum.wav"
    from app.ui.music import MusicStore
    again = MusicStore()                                          # 다음 실행: 목록·마지막 곡 기억
    assert [Path(p).name for p in again.library] == ["drum.wav", "chime.wav"] and again.x is None
    assert again.get() is not None and "drum" in again.key
    again.remove(again.library[1])
    assert [Path(p).name for p in MusicStore().library] == ["drum.wav"]
    w.music.library = list(again.library)
    names = [n for n, _, _ in st.pref_candidates()]
    assert names[0] == "Harman 2025 MoA Average" and len(names) == 5, names
    pt.btn_start.click(); pump(w)
    assert pt.stage == "bass" and w.pb._src_id == w.music.key and w.pb.owner is pt, (pt.stage, w.pb._src_id, w.music.key, pt.src_cb.currentData())
    assert pt.src_cb.count() == 2, "내장은 합성 믹스만 (드럼·베이스 그루브 뺌)"
    pt.src_cb.setCurrentIndex(1)                                   # 음원을 넣은 뒤에도 내장 합성 믹스로
    assert w.pb._src_id == "sig:mix" and pt.stage == "bass"; pump(w)
    pt.src_cb.setCurrentIndex(0)
    assert w.pb._src_id == w.music.key
    # 곡 재생바: 옮기면 A/B 둘 다 그 위치에서, A/B 를 바꿔도 위치 유지
    dur = w.engine.duration_sec
    assert dur > 1 and pt._seek_active()
    pt.seek.slider.setValue(500)
    assert abs(w.engine.position_sec - dur / 2) < 0.01, (w.engine.position_sec, dur)
    pump(w)
    pos = w.engine.position_sec
    pt._listen(1)
    assert w.engine.position_sec == pos, "A/B 전환은 위치 그대로"
    # 구간 반복: 버튼 하나 (시작 → 끝 → 해제)
    pt.seek.slider.setValue(200); a0 = w.engine.position_sec
    pt.seek.loop_click(); assert "끝 찍기" in pt.seek.btn_loop.text()
    pt.seek.slider.setValue(300); b0 = w.engine.position_sec
    pt.seek.loop_click()
    lp = w.engine.loop_sec
    assert lp and abs(lp[0] - a0) < 0.01 and abs(lp[1] - b0) < 0.01 and "반복 중" in pt.seek.btn_loop.text()
    for _ in range(int((b0 - a0) * 48000 / 512) + 50):            # 끝을 지나면 시작으로
        w.engine.process(512)
        assert a0 - 0.01 <= w.engine.position_sec < b0 + 0.01
    pt._listen(0); assert w.engine.loop_sec == lp, "A/B 바꿔도 같은 구간"
    pt.seek.loop_click(); assert w.engine.loop_sec is None and pt.seek.btn_loop.text() == "⟲ 구간 시작"
    pt.seek.slider.setValue(400); pt.seek.loop_click(); pt.seek.slider.setValue(500); pt.seek.loop_click()
    assert w.engine.loop_sec is not None
    pt.seek.slider.setValue(100)                                   # 구간 밖으로 → 해제
    assert w.engine.loop_sec is None
    assert abs(w.engine.position_sec - dur / 10) < 0.01 and "/" in pt.seek.time_lb.text()
    pt.src_cb.setCurrentIndex(1)                                   # 내장 신호면 재생바 꺼짐
    assert not pt._seek_active(); pt.seek.refresh()
    assert pt.seek.time_lb.text().startswith("—")
    pt.src_cb.setCurrentIndex(0)
    assert pt.levels["bass"] == [2.0, 4.2, 5.6, 8.8] and pt.levels["treble"] == [-4.8, -3.4, -1.8, 0.0]

    def listener(want_b, want_t):
        """단계마다 원하는 값에 가장 가까운 후보를 눌러 듣고 '이걸로' — 결정은 단계당 1번."""
        guard = 0
        while pt.stage in ("bass", "treble") and guard < 5:
            guard += 1
            lv = pt.levels[pt.stage]
            want = want_b if pt.stage == "bass" else want_t
            i = min(range(len(lv)), key=lambda k: abs(lv[k] - want))
            pt.cand_btns[i].click()
            assert pt.cur == i
            pt.btn_choose.click()
        assert guard == 2, "저음·고음 한 번씩"
        return pt.result

    n, _spec, p = listener(8.7, 0.2)                              # 저음 많이 · 고음 그대로 → C3
    print(f"  취향 → {n} (저음 {p.bass:+.1f} 고음 {p.treble:+.1f})")
    assert n.startswith("C3") and st.target.name == n and st.group_result == n
    assert st.pref_rel().bass == 0 and st.pref_rel().treble == 0, "결과는 프리셋 값 그대로"
    assert st.fit is not None, "같은 DF·틸트 0 → 기기 보정 그대로"
    assert pt.stage == "done" and "결과" in pt.result_lb.text()
    pt.start()
    n2, _, _ = listener(4.0, -3.6)                                 # → C1
    assert n2.startswith("C1"), n2
    # 프리셋에 없는 조합: 저음 +4.2 · 고음 0 → 고른 값 그대로 (예전엔 C2 로 저음 +2.0 이 됐음)
    pt.start()
    n3, spec3, p3 = listener(4.2, 0.0)
    assert n3.startswith("직접 고름") and (p3.bass, p3.treble) == (4.2, 0.0), (n3, p3)
    assert (st.pref.bass, st.pref.treble) == (4.2, 0.0) and st.target.name == names[0] and st.fit is not None
    assert pt.refs[:2] == [names[2], names[0]] and "참고" in pt.result_lb.text(), (pt.refs, pt.result_lb.text())
    assert abs(st.pref_rel().bass - (4.2 - 5.6)) < 1e-9, "MoA 평균 기준 조정값으로"
    # 후보 버튼: 적게 → 많이 순서, 값은 안 보여줌. 바꿔도 곡 위치 그대로. 고음 단계에서 '이전 단계' = 저음 다시
    pt.start()
    assert pt.stage == "bass" and pt.cur is not None and pt.btn_choose.isEnabled() and not pt.btn_undo.isEnabled()
    assert [b.text() for b in pt.cand_btns[:4]] == ["1", "2", "3", "4"] and "적게" in pt.axis_lo.text()
    assert "1/2" in pt.title_lb.text()
    for _ in range(20):
        w.engine.process(512)
    pos = w.engine.position_sec
    pt.cand_btns[0].click(); pt.cand_btns[3].click()
    assert w.engine.position_sec == pos and pt.cand_btns[3].isChecked(), "후보를 바꿔도 위치 그대로"
    pt.btn_choose.click()
    assert pt.stage == "treble" and pt.chosen["bass"] == 8.8 and pt.btn_undo.isEnabled() and "밝게" in pt.axis_hi.text()
    pt.btn_undo.click()
    assert pt.stage == "bass" and "bass" not in pt.chosen
    pt.cand_btns[0].click(); pt.btn_choose.click()
    pt.cand_btns[2].click(); pt.btn_choose.click()
    assert pt.stage == "done" and pt.chosen == {"bass": 2.0, "treble": -1.8}, pt.chosen
    # 한쪽만 다시 (진행 목록의 단계 줄): 다른 쪽은 지금 값 그대로
    keep_b = st.pref.bass
    pt._on_list_row(1)
    assert pt.stage == "treble" and pt.chosen == {"bass": round(keep_b, 2)} and "다시" in pt.title_lb.text()
    assert not pt.btn_undo.isEnabled(), "한 단계만 할 땐 이전 단계 없음"
    pt.cand_btns[3].click(); pt.btn_choose.click()
    assert pt.stage == "done" and abs(st.pref.bass - keep_b) < 0.51 and pt.chosen["treble"] == 0.0
    keep_t = st.pref.treble
    pt._on_list_row(0)
    assert pt.stage == "bass" and pt.chosen == {"treble": round(keep_t, 2)}
    pt.cand_btns[1].click(); pt.btn_choose.click()
    assert pt.stage == "done" and pt.chosen["bass"] == 4.2 and abs(st.pref.treble - keep_t) < 0.51
    # 프리셋이 아닌 타겟(5128 DF, 틸트 -1): 타겟·틸트는 그대로, 하만 '그룹 차이'만 조정값으로
    dt.target_btns[[b.text() for b in dt.target_btns].index("5128 DF")].click()
    tgt0, tilt0 = st.target.name, st.tilt
    assert tilt0 == -1.0 and not st.target.is_moa
    pt.start()
    assert st.target.name == tgt0 and st.tilt == tilt0 and pt.stage == "bass", "타겟·틸트 그대로"
    base = st.pref_base
    assert pt.levels["bass"] == [round(base.bass + v - 5.6, 2) for v in (2.0, 4.2, 5.6, 8.8)], pt.levels
    assert pt.levels["treble"] == [round(base.treble + v + 1.8, 2) for v in (-4.8, -3.4, -1.8, 0.0)], pt.levels
    pt.cand_btns[3].click(); pt.btn_choose.click()                 # 저음 그룹 최대 (+3.2)
    pt.cand_btns[2].click(); pt.btn_choose.click()                 # 고음 평균 (0)
    assert pt.stage == "done" and st.target.name == tgt0 and st.tilt == tilt0
    assert abs(st.pref_rel().bass - 3.2) < 1e-6 and abs(st.pref_rel().treble) < 1e-6, st.pref_rel()
    assert "타겟 대비" in pt.result_lb.text() and st.group_result and "하만 그룹 차이" in st.group_result
    assert any("C3" in r or "C4" in r for r in pt.refs), pt.refs
    pt._on_list_row(1)                                             # 한쪽만 다시: 저음 조정값 유지
    pt.cand_btns[3].click(); pt.btn_choose.click()
    assert abs(st.pref_rel().bass - 3.2) < 1e-6 and abs(st.pref_rel().treble - 1.8) < 1e-6
    st.reset_pref()
    dt.target_btns[0].click()                                      # MoA 평균으로 돌아가기
    assert st.target.is_moa

    # 취향 초기화: 저음 많이(C3 쪽) 고른 뒤 → MoA 평균으로, 기기 보정·개인화는 그대로
    pt.start()
    listener(8.8, -1.8)
    assert pt.stage == "done" and st.pref.bass > 6, st.pref
    fit_before, ear_before = st.fit, dict(st.ear.gains)
    st.ear.gains["6k"] = -1.0
    QMB.question = staticmethod(lambda *a: (QMB.log.append(("question", a[1:])), QMB.StandardButton.No)[1])
    pt.btn_reset.click()
    assert pt.stage == "done", "아니요 → 그대로"
    QMB.question = staticmethod(lambda *a: (QMB.log.append(("question", a[1:])), QMB.StandardButton.Yes)[1])
    pt.btn_reset.click()
    assert pt.stage is None and pt.result is None and not pt.chosen and st.group_result is None
    assert st.target.name == names[0] and (st.pref.bass, st.pref.treble) == (5.6, st.target.default_pref().treble)
    assert st.fit is not None and st.device_fit, "프리셋끼리는 기기 보정 그대로"
    assert st.ear.gains["6k"] == -1.0, "개인화는 그대로"
    # 개인화 초기화: 개인화 값만 (취향은 그대로)
    st.set_pref_rel(bass=2.0)
    bass_now = st.pref.bass
    log_before = dict(st.ear_log)
    assert log_before
    cal.btn_reset_all.click()
    assert not st.ear.gains and st.pref.bass == bass_now, "개인화 초기화가 취향을 건드리면 안 됨"
    assert st.ear_log == {} and not cal.trials, "개인화 초기화는 기록도 지움"
    st.set_pref_rel(bass=0.0)
    st.ear.gains.update(ear_before)
    st.ear_log = log_before
    del fit_before

    # 다른 장비 → 5128 로 돌아오기
    dt.rig_cb.setCurrentText("GRAS")
    dt.rig_cb.setCurrentText("5128")
    dt.target_btns[0].click()
    # 취향 범위 띠 (EQ 화면 / 내보내기)
    assert st.pref_range_band() is not None
    dt.chk_range.setChecked(False)
    assert "range" not in dt.plot._bands, "끄면 띠 없음"
    dt.chk_range.setChecked(True)
    w.export_tab.refresh("all")
    assert "타겟:" in w.export_tab.pre_lb.text() and "Bounds" not in w.export_tab.pre_lb.text()
    cv = w.export_tab.plot._curves
    assert "meas" in cv and "eq" in cv, "내보내기 그래프에 측정치·EQ 곡선"
    # 고역 합계 제한
    from app.core.calibration import EarOffsets as EO
    big = EO({"6k": -6, "8k": -6})
    assert big.high_scale() < 1.0
    # 듣기 레이어 + 미리 듣기 (내보내기 탭)
    ex = w.export_tab
    ex.btn_preview.click(); pump(w)
    assert w.pb.owner is ex and w.engine.playing and w.pb._src_id == w.music.key
    assert ex._seek_active() and not pt._seek_active(), "재생바는 지금 틀고 있는 탭에서만"
    ex.seek.slider.setValue(250)
    assert abs(w.engine.position_sec - w.engine.duration_sec / 4) < 0.01
    pos = w.engine.position_sec
    ex.layer_chks["pref"].setChecked(False)
    assert st.listen_layers["pref"] is False
    ex.layer_chks["pref"].setChecked(True)
    ex.chk_eq_off.setChecked(True); pump(w); ex.chk_eq_off.setChecked(False); pump(w)
    assert w.engine.position_sec > pos, "층·EQ 끄기를 바꿔도 처음으로 안 돌아감"
    # 가상 스피커: 미리 듣기 엔진에 좌우 섞기 단계 · 방 울림은 가상 스피커를 켜야 고를 수 있음
    assert not ex.chk_room.isEnabled() and not w.engine.spatial_on
    ex.chk_spatial.setChecked(True); pump(w)
    assert st.spatial_on and w.engine.spatial_on and ex.chk_room.isEnabled()
    assert "Copy: XL=R XR=L" in ex._apo_text()
    ex.chk_room.setChecked(True); pump(w)
    from app.core.spatial import RoomProcessor
    assert st.spatial_room and isinstance(w.engine._spatial, RoomProcessor)
    pump(w, 5)
    assert np.all(np.isfinite(w.engine.process(512)))
    on_db = w.pb.applied_db
    from app.core.spatial import eq_preamp_db
    assert abs(on_db - eq_preamp_db(st.all_filters(layers=st.listen_layers), st.spatial_model(), st.spatial_room_arg(), rates=(48000,))) < 1e-6, "EQ + 크로스피드·리버브를 합친 최대만큼 프리앰프"
    assert ex.chk_spatial.text() == "HRTF 크로스피드" and ex.chk_room.text() == "리버브 추가"
    ex.chk_eq_off.setChecked(True); pump(w)
    assert not w.engine.spatial_on, "EQ 끄기 = 원음 (크로스피드도 끔)"
    from app.core.mobile import loudness_offset_db
    want = min(0.0, loudness_offset_db(st.all_filters(layers=st.listen_layers), on_db, st.channel_eq(layers=st.listen_layers)))
    assert abs(w.pb.applied_db - want) < 1e-6 and w.pb.applied_db < 0, (w.pb.applied_db, want)
    ex.chk_eq_off.setChecked(False); pump(w)
    assert w.engine.spatial_on
    ex.chk_spatial.setChecked(False); pump(w)
    assert not st.spatial_on and not w.engine.spatial_on and "Copy:" not in ex._apo_text()
    # 틸트 + 저음 같이 쓰면 경고
    dt.target_btns[[b.text() for b in dt.target_btns].index("5128 DF")].click()
    st.set_pref_rel(bass=3.0); st.notify("pref_live")
    assert "두 번" in dt.mode_lb.text()
    dt.btn_reset_adj.click()
    assert "두 번" not in dt.mode_lb.text()
    dt.target_btns[0].click()
    w._update_meter()
    assert w.pb.applied_db <= 0 and "프리앰프" in w.pre_lb.text()
    w.vol.setValue(0); pump(w, 20); w._update_meter()
    assert w.engine.clip_count == 0, "자동 프리앰프로 클리핑 없음"
    w.engine.clip_count = 3; w._update_meter()
    assert "클리핑!" in w.clip_lb.text()

    # 4. 내보내기
    ex = w.export_tab
    ex.name_ed.setText("테스트 IEM")
    assert st.profile_name == "테스트 IEM"
    from app.core import paths as _paths
    PDIR = _paths.profiles_dir()
    QFD.next_save = ""                                             # 처음 저장 → 저장 창, 취소하면 저장 안 함
    assert w.save_profile() is False and not list(PDIR.glob("*.json"))
    QFD.next_save = str(PDIR / "테스트 IEM")                        # 확장자 없이 골라도 .json
    ex._save_profile()
    assert (PDIR / "테스트 IEM.json").exists() and w._current_path == str(PDIR / "테스트 IEM.json")
    QFD.next_save = str(TMP / "out.txt")
    assert not w.nav.item(3).text().startswith("✓")
    ex._save_apo()
    assert w.nav.item(3).text().startswith("✓") and w.steps_done()[1], "내보내기·개인화 완료 표시"
    txt = (TMP / "out.txt").read_text(encoding="utf-8")
    print("  " + "\n  ".join(txt.splitlines()[:6]) + "\n  ...")
    L, R = st.channel_eq()
    assert txt.count("Filter") == len(st.all_filters()) + len(L.filters) + len(R.filters), txt
    assert "Channel: L" in txt and "Channel: R" in txt and txt.rstrip().endswith("Channel: all")
    QFD.next_save = str(TMP / "geq.txt")
    ex._save_geq()
    assert "balance not included" in (TMP / "geq.txt").read_text(encoding="utf-8")
    assert ex.selected_rates() == [48000] and "권장" in ex.rate_chks[48000].text()
    ex.rate_chks[44100].setChecked(True)
    assert set(ex.rate_chks) == {44100, 48000, 96000}, "192k 이상은 뺌"
    import soundfile as _sf
    QFD.next_save = str(TMP / "내 IR.wav")                          # 저장 창에서 이름을 정함 (여러 레이트면 이름_레이트)
    ex._save_conv()
    for fs in (44100, 48000):
        assert _sf.info(str(TMP / f"내 IR_{fs}.wav")).samplerate == fs
    ex.rate_chks[44100].setChecked(False)
    QFD.next_save = str(TMP / "하나만.wav")                         # 레이트 하나면 고른 이름 그대로
    ex._save_conv()
    assert _sf.info(str(TMP / "하나만.wav")).samplerate == 48000
    QFD.next_save = ""                                             # 취소
    ex._save_conv()
    ex.save_conv_to(str(TMP), [48000])
    assert (TMP / "테스트 IEM.wav").exists()
    # 크로스피드: EqualizerAPO 는 4채널 true stereo 를 못 읽어서(1번 → L, 2번 → R) 입력 L·R 용 WAV 2개 + 거는 txt
    from app.ui import common as _common
    assert "저장했어요" in _common.last_toast
    ex.chk_spatial.setChecked(True)                                # 크로스피드: 파일 3개라 폴더만 고름 (이름 = 프로필)
    XD = TMP / "xf"; XD.mkdir(exist_ok=True)
    QFD.getExistingDirectory = staticmethod(lambda *a: str(XD))
    ex._save_conv()
    assert "파일 3개" in _common.last_toast, _common.last_toast
    # EqualizerAPO 는 txt 안 한글 파일 이름이 깨질 수 있어서 크로스피드 파일 이름은 ASCII 만 ("테스트 IEM" → "IEM")
    for fn in ("IEM_fromL.wav", "IEM_fromR.wav", "IEM EqualizerAPO.txt"):
        (XD / fn).replace(TMP / fn.replace("IEM", "XF"))
    l, r = _sf.read(str(TMP / "XF_fromL.wav"))[0], _sf.read(str(TMP / "XF_fromR.wav"))[0]
    assert l.shape[1] == 2 and r.shape[1] == 2
    apo_xf = (TMP / "XF EqualizerAPO.txt").read_text(encoding="utf-8")
    assert "Convolution: IEM_fromL.wav" in apo_xf and "Copy: L=XLL+XRL R=XLR+XRR" in apo_xf
    # 좌우 대칭 (좌우 밸런스 없을 때): 왼쪽 입력→왼쪽 귀 = 오른쪽 입력→오른쪽 귀 (예전엔 R 에 반대쪽 경로가 걸려 임밸)
    if st.channel_eq() is None:
        assert np.allclose(l[:, 0], r[:, 1], atol=1e-6) and np.allclose(l[:, 1], r[:, 0], atol=1e-6)
    assert st.to_profile().spatial == {"on": True, "room": True, "amount": 50}
    # 리버브 양: 슬라이더(%) → 멈추면 한 번 다시 만듦 · 프로필에 저장
    assert ex.room_sl.hide_forever and ex.room_lb.text() == "50%", "크로스피드·리버브는 메인 창 블록에서 켬 (여기선 숨김)"
    assert "리버브 50%" in ex.spatial_lb.text() and "크로스피드" in ex.spatial_lb.text()
    ex.room_sl.setValue(20); ex._apply_room_amount()
    assert st.spatial_room_amount == 20 and st.spatial_room_arg() == 20 and ex.room_lb.text() == "20%"
    from app.core.profile import Profile as _P0
    assert _P0.from_dict(st.to_profile().to_dict()).spatial["amount"] == 20
    ex.room_sl.setValue(50); ex._apply_room_amount()
    # 리버브를 켜고 txt 저장·복사 → 리버브는 안 들어간다고 한 번 물어봄
    QMB.log.clear()
    QFD.next_save = str(TMP / "rv.txt")
    ex._save_apo()
    assert any(k == "question" and "리버브" in a[0] for k, a in QMB.log), QMB.log
    assert "Copy: XL=R XR=L" in (TMP / "rv.txt").read_text(encoding="utf-8")
    assert ex.btn_apo.text().startswith("txt 파일로")
    from app.core.profile import Profile as _P
    assert _P.from_dict(st.to_profile().to_dict()).spatial["on"]
    ex.chk_spatial.setChecked(False); ex.chk_room.setChecked(False)
    ex.layer_chks["balance"].setChecked(False); assert st.listen_layers["balance"] is False
    ex.layer_chks["balance"].setChecked(True)

    # 프로필 불러오기 / 새 프로필
    w._fill_profiles()
    assert w.profile_cb.count() == 2 and w.profile_cb.currentText() == "테스트 IEM"     # + '프로필 고르기…'
    assert not w._dirty
    # 저장 = 지금 파일에 그대로 (창 안 뜸)
    QFD.next_save = "SHOULD-NOT-BE-USED"
    st.set_tilt(st.tilt); st.notify("ear"); assert w._dirty
    assert w.save_profile() and not w._dirty and w._current_path == str(PDIR / "테스트 IEM.json")
    # 다른 이름으로 = 저장 창 (기본 폴더 밖도 됨 → 목록에 기억)
    ext = TMP / "elsewhere"; ext.mkdir()
    QFD.next_save = str(ext / "다른 IEM.json")
    w.save_profile(ask_name=True)
    assert st.profile_name == "다른 IEM" and (ext / "다른 IEM.json").exists()
    assert w.profile_cb.count() == 3 and w.profile_cb.currentText().startswith("다른 IEM"), w.profile_cb.currentText()
    w._delete_profile()
    assert w.profile_cb.count() == 2 and w._current_path is None
    # 목록에서 고르면 바로 불러옴
    w._dirty = False
    w.profile_cb.setCurrentIndex(1); w.profile_cb._emit("activated", 1)
    assert w._current_path == str(PDIR / "테스트 IEM.json") and st.profile_name == "테스트 IEM"
    assert st.measurement is not None
    st.autoeq.q_hi = 1.7
    w.export_tab._save_profile()
    saved = (st.pref, dict(st.ear.gains), len(st.device_fit), st.tilt, st.kind, st.target.name, st.autoeq.q_hi,
             dict(st.ear.fc), dict(st.balance), set(st.ear_uncertain), len(st.measurement_channels))
    w._new_profile()
    assert st.measurement is None and not st.ear.gains and not st.balance and not st.ear.fc
    assert cal.bal_slider.value() == 0 and not st.balance
    assert dt.files_lb.text().startswith("측정치 없음"), dt.files_lb.text()
    assert pt.result is None and pt.stage is None
    assert w.profile_cb.currentData() is None, "새 프로필 → '프로필 고르기…'"
    w.profile_cb.setCurrentIndex(1); w.profile_cb._emit("activated", 1)      # 고르면 바로 불러옴
    assert (st.pref, dict(st.ear.gains), len(st.device_fit), st.tilt, st.kind, st.target.name,
            st.autoeq.q_hi, dict(st.ear.fc), dict(st.balance), set(st.ear_uncertain),
            len(st.measurement_channels)) == saved, saved
    assert cal.bal_idx == 0 and cal.bal_slider.value() == 2 and "8.6" in cal.sweep_lb.text()
    assert st.ear_log and cal.trials and cal.result_table.rowCount() >= 1, (st.ear_log, cal.trials)
    assert cal.review_result == st.ear_log["review"]
    assert dt.q_hi.value() == 1.7
    assert st.fit is not None

    # 닫기: 개인화 창은 그냥 닫힘 (프로그램은 계속). 종료할 때만 저장 안 한 변경을 물어봄
    class _CloseEv:
        ignored = False

        def ignore(self):
            self.ignored = True

        def isAccepted(self):
            return not self.ignored
    st.set_tilt(st.tilt); st.notify("ear"); assert w._dirty and w._current_path
    n_q, ev = len(QMB.log), _CloseEv()
    w.closeEvent(ev)
    assert len(QMB.log) == n_q and not ev.ignored, "창 닫기는 묻지 않음"
    QMB.question = staticmethod(lambda *a: (QMB.log.append(("question", a[1:])), QMB.StandardButton.No)[1])
    assert not w.confirm_quit() and len(QMB.log) == n_q + 1, "파일 있는 프로필: 종료할 때 물어보고, 아니요면 안 끝냄"
    QMB.question = staticmethod(lambda *a: (QMB.log.append(("question", a[1:])), QMB.StandardButton.Yes)[1])
    w._new_profile()
    st.set_tilt(st.tilt); st.notify("ear"); assert w._dirty and w._current_path is None
    n_q = len(QMB.log)
    assert w.confirm_quit() and len(QMB.log) == n_q, "새 프로필: 묻지 않음"

    warns = [x for x in QMB.log if x[0] == "warning"]
    assert not warns, warns
    print("UI 흐름 통과")


if __name__ == "__main__":
    main()
