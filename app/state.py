"""
앱 전체 상태. GUI 와 분리돼 있어서 테스트에서도 그대로 쓸 수 있다.

기기 보정 목표 = 기준 타겟 + 틸트 + 그래프 점 편집(적용된 것)
최종 EQ = 기기 보정(측정치 → 위 목표) + 취향 필터(저/고/중) + 개인화 오프셋
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .core.filters import Biquad, chain_sos, chain_response_db
from .core.fr import GRID, average_channels, load_on_grid, align_to
from .core.fitting import fit_peq, FitResult, AutoEQSettings, weights, weighted_rms, _desired_correction
from .core.targets import (Pref, TargetSpec, scan_targets, personal_target, tilt_curve, RIGS, KINDS,
                           TILT_RANGE, edit_offset, clamp_point, POINT_MIN_GAP_OCT, MOA_AVG)
from .core.calibration import EarOffsets, HIGH_KEYS
from .core.balance import balance_channels, ChannelEQ
from .core.export import final_filters
from .core.profile import Profile
from .core import paths, ui_prefs


class AppState:
    def __init__(self):
        self.targets: dict[tuple[str, str], list[TargetSpec]] = scan_targets()
        self.rig: str = "5128"
        self.kind: str = "IEM"
        self.target: TargetSpec | None = None
        self.base_curve: np.ndarray | None = None
        self.tilt: float = 0.0
        # 그래프에서 점으로 편집한 타겟 [(Hz, 타겟 대비 dB)]. 편집 중(화면) / 적용됨(AutoEQ 가 맞추는 곡선)
        # AutoEQ 버튼을 눌러야 편집 중 → 적용됨. 타겟(장비·종류·이름)이 바뀌면 둘 다 지움
        self.target_points: list[tuple[float, float]] = []
        self.applied_points: list[tuple[float, float]] = []
        self._points_owner: tuple | None = None
        self._points_undo: list[list] = []
        self._points_redo: list[list] = []
        self.measurement: np.ndarray | None = None
        self.measurement_files: list[str] = []
        self.measurement_source: str | None = None          # 화면 표시용 출처 (Squiglink 등)
        self.measurement_channels: list[np.ndarray] = []   # 파일별 (L/R) 곡선
        self.meas_pick: int = -1                           # -1 = 평균, 0.. = 그 파일만
        self.fit: FitResult | None = None
        self.fit_pref_bass = 0.0                 # 기기 보정을 맞출 때의 취향 저음 차이 (바뀌면 극저역 한도가 달라져 다시 맞춤)
        self.device_fit: list[Biquad] = []
        self.hand_edited = False                 # 기기 보정 필터를 손으로 고쳤는지 (AutoEQ 를 다시 하면 사라짐 → 물어봄)
        self.rest_manual: list[Biquad] | None = None   # 취향·개인화 필터를 손으로 고친 목록 (None = 계산값 그대로)
        self.rest_base: list = []                # 고칠 때의 계산값 (그 뒤로 취향·개인화가 바뀌었는지 비교)
        self.edits_kept = False                  # '고친 것 유지'를 골랐음 (이번 실행에서 다시 안 물음)
        self.pref = Pref()
        self.ear = EarOffsets()
        self.ear_uncertain: set[str] = set()     # 두 번 결과가 2dB 넘게 달랐던 개인화 단계
        self.ear_notches: list[float] = []       # 스윕에서 표시한 골 (보정 안 함, 참고용)
        self.ear_log: dict = {}                  # 개인화 기록: 바퀴별 결과·검수·이전 값 (결과 비교표, 프로필에 저장)
        self.balance: dict[str, float] = {}      # 좌우 밸런스 (core/balance.py)
        self.moa_trials: list[dict] = []
        self.group_result: str | None = None
        self.df_curve: np.ndarray | None = None
        self.profile_name = "새 프로필"
        self.autoeq = AutoEQSettings()
        # 미리 듣기 전용 레이어 스위치 (내보내기에는 영향 없음)
        self.listen_layers = {"device": True, "pref": True, "ear": True, "balance": True}
        # 가상 음장 (가상 스피커 ±30° IIR, 방 울림은 컨볼루션 WAV·미리 듣기만) — 켜면 txt·WAV·폰 내보내기에 들어감
        self.spatial_on = False
        self.spatial_room = False
        from .core.spatial import ROOM_AMOUNT_DEFAULT
        self.spatial_room_amount = ROOM_AMOUNT_DEFAULT        # 리버브 양 % (0~100)
        self.fill_version = 0                    # 'AutoEQ 컷 되돌리기' 후보가 바뀔 때마다 +1 (화면이 진행 중이던 비교를 버림)
        self._listeners = []
        self.select_rig(self.rig, self.kind)
        self._target_sig = self._target_signature()

    def reset(self):
        """새 프로필: 구독자는 유지하고 나머지를 초기화."""
        listeners = self._listeners
        self.__init__()
        self._listeners = listeners
        self.notify("all")

    # ---------- 알림 ----------
    def subscribe(self, fn):
        self._listeners.append(fn)

    def notify(self, what: str = "all"):
        if what in ("all", "fit", "ear"):
            self.refresh_fill()
        for fn in list(self._listeners):
            fn(what)

    # ---------- 타겟 ----------
    @property
    def target_list(self) -> list[TargetSpec]:
        return self.targets.get((self.rig, self.kind), [])

    @staticmethod
    def _target_signature() -> dict:
        """타겟 파일들 (경로 → 수정 시각·크기). 바뀌었는지 볼 때 씀."""
        from .core import paths
        sig = {}
        for root in (paths.assets_dir() / "targets", paths.user_targets_dir()):
            for p in root.rglob("*.txt"):
                try:
                    s = p.stat()
                    sig[str(p)] = (s.st_mtime_ns, s.st_size)
                except OSError:
                    pass
        return sig

    def reload_targets_if_changed(self) -> tuple[bool, bool]:
        """
        앱이 켜진 채 타겟 파일을 바꿔 넣었으면 다시 읽음. → (목록·파일이 바뀌었나, 지금 타겟 곡선이 바뀌었나)
        지금 타겟이 그대로 있으면 틸트·취향 조정·점 편집은 유지하고 곡선만 새로. 곡선이 바뀌면 기기 보정은 다시 해야 함.
        """
        sig = self._target_signature()
        if sig == getattr(self, "_target_sig", None):
            return False, False
        self._target_sig = sig
        cur = self.target.name if self.target else None
        self.targets = scan_targets()
        specs = self.target_list
        spec = next((s for s in specs if s.name == cur), None)
        df = next((s for s in specs if s.is_df and not s.is_moa), None)
        self.df_curve = df.curve() if df else None
        if spec is None:                                 # 지금 타겟 파일이 없어짐 → 기본 타겟으로
            self.select_rig(self.rig, self.kind)
            return True, True
        self.target = spec
        new = spec.curve()
        changed = self.base_curve is None or not np.allclose(new, self.base_curve, atol=1e-6)
        if changed:
            self.base_curve = new
            self._clear_fit()
        return True, changed

    def rescan_targets(self):
        cur = self.target.name if self.target else None
        tilt = self.tilt
        self.targets = scan_targets()
        self.select_rig(self.rig, self.kind, prefer=cur)
        if self.target and self.target.name == cur and not self.target.tilt_locked:
            self.tilt = tilt

    def select_rig(self, rig: str, kind: str | None = None, prefer: str | None = None):
        self.rig = rig if rig in RIGS else "5128"
        if kind is not None:
            self.kind = kind if kind in KINDS else "IEM"
        specs = self.target_list
        df = next((s for s in specs if s.is_df and not s.is_moa), None)
        # 기본 타겟: 이어폰 = 목록 첫째(5128 은 Harman 2025 MoA 평균), 헤드폰 = DF (+ 기본 틸트 -1 = Squig WARM DF)
        # — Harman 2025 연구는 이어폰만 대상이라 헤드폰엔 근거가 없음 (MoA·C1~C4 는 고를 수는 있게 목록에 둠)
        # 711·GRAS 는 Harman IE 2019v2 / OE 2018 이 기본 (DF 는 개인화 예측용으로 같이 넣은 것 — 목록 정렬상 맨 앞이라 건너뜀)
        if self.rig == "5128":
            default = df if (self.kind == "HP" and df is not None) else (specs[0] if specs else None)
        else:
            default = next((s for s in specs if not s.is_df), specs[0] if specs else None)
        spec = next((s for s in specs if s.name == prefer), default)
        self.df_curve = df.curve() if df else None
        self.select_target(spec, notify=False)

    def _fit_basis(self) -> tuple | None:
        """기기 보정이 맞춘 기준 (곡선 파일, 틸트, 미리 넣은 선호 셸프). 같으면 기기 보정을 그대로 씀."""
        if self.target is None:
            return None
        b = self.baked_pref
        return self.target.path, self.tilt, (b.bass, b.treble, b.mid)

    @property
    def baked_pref(self) -> Pref:
        """
        기기 보정 타겟에 미리 넣어 두는 선호 셸프. MoA 계열(평균·C1~C4)은 전부 'MoA 평균'으로 선보정하고,
        취향 필터는 MoA 평균에서 달라진 만큼만 따로 얹음 → 취향을 안 건드리면 취향 필터가 없음.
        C1~C4 로 바꿔도 선보정 기준이 같아서 AutoEQ 를 다시 할 필요 없음. 그 밖의 타겟은 없음(0).
        """
        t = self.target
        return Pref(*MOA_AVG) if (t is not None and t.is_moa) else Pref()

    def pref_delta(self, pref: Pref | None = None) -> Pref:
        """따로 얹을 취향 필터 = 지금 취향 − 선보정에 넣은 셸프."""
        p, b = pref or self.pref, self.baked_pref
        return Pref(round(p.bass - b.bass, 2), round(p.treble - b.treble, 2), round(p.mid - b.mid, 2))

    def select_target(self, spec: TargetSpec | None, notify: bool = True):
        old = self._fit_basis()
        self.target = spec
        self.base_curve = spec.curve() if spec else None
        if spec is not None:
            # 타겟을 바꾸면 그 타겟의 기본값으로 (MoA 계열 = DF + 저음/고음, 그 외 = 틸트 -1)
            self.pref = spec.default_pref()
            self.tilt = spec.default_tilt
        had_applied = self._drop_points_if_new_target()
        # 선보정 기준(곡선·틸트·미리 넣은 셸프)이 그대로면(예: MoA 평균 ↔ C1~C4) 기기 보정도 그대로 유효
        if had_applied or spec is None or old != self._fit_basis():
            self._clear_fit()
        if notify:
            self.notify("target")

    # ---------- 점 편집 ----------
    def _target_key(self) -> tuple | None:
        return (self.rig, self.kind, self.target.name) if self.target else None

    def _drop_points_if_new_target(self, force: bool = False) -> bool:
        """타겟이 바뀌었으면(또는 force) 점을 지움. 적용된 점이 있었으면 True (기기 보정 무효)."""
        key = self._target_key()
        if not force and key == self._points_owner:
            return False
        had = bool(self.applied_points)
        self.target_points, self.applied_points = [], []
        self._points_owner = key
        self._points_undo, self._points_redo = [], []     # 다른 타겟의 편집으로 되돌아가면 안 됨
        return had

    # ----- 되돌리기 (Ctrl+Z / Ctrl+Y) -----
    POINTS_UNDO_MAX = 100

    def push_points_undo(self):
        """지금 점 상태를 되돌리기 목록에 (바꾸기 직전에 부름)."""
        self._points_undo.append(list(self.target_points))
        del self._points_undo[:-self.POINTS_UNDO_MAX]
        self._points_redo.clear()

    def drop_noop_undo(self):
        """끌기를 끝냈는데 바뀐 게 없으면 방금 넣은 되돌리기 항목을 뺌."""
        if self._points_undo and self._points_undo[-1] == self.target_points:
            self._points_undo.pop()

    def undo_points(self) -> bool:
        if not self._points_undo:
            return False
        self._points_redo.append(list(self.target_points))
        self.target_points = self._points_undo.pop()
        return True

    def redo_points(self) -> bool:
        if not self._points_redo:
            return False
        self._points_undo.append(list(self.target_points))
        self.target_points = self._points_redo.pop()
        return True

    @property
    def can_undo_points(self) -> bool:
        return bool(self._points_undo)

    @property
    def can_redo_points(self) -> bool:
        return bool(self._points_redo)

    @property
    def points_dirty(self) -> bool:
        """편집한 점이 아직 AutoEQ 에 반영 안 됨 (곡선이 같으면 — 예: 0dB 점만 찍음 — 아님)."""
        if self.target_points == self.applied_points:
            return False
        return not np.allclose(edit_offset(self.target_points), edit_offset(self.applied_points), atol=0.01)

    def target_without_points(self) -> np.ndarray | None:
        """화면의 타겟 선(점 편집 중)에서 점 편집만 뺀 곡선 — 점 높이 ↔ 오프셋 변환에 씀."""
        if self.base_curve is None:
            return None
        return personal_target(self.base_curve, self.pref, self.tilt)

    def add_target_point(self, freq: float) -> int | None:
        """freq 위치의 타겟 선 위에 점 추가 (그 자리의 지금 편집 높이 그대로) → 새 점 번호. 너무 가까우면 None."""
        if self.base_curve is None:
            return None
        pts = self.target_points
        gap = 2 ** POINT_MIN_GAP_OCT
        if any(f / gap < freq < f * gap for f, _ in pts):
            return None
        g = float(np.interp(np.log2(freq), np.log2(GRID), edit_offset(pts)))
        i = sum(1 for f, _ in pts if f < freq)
        f, g = clamp_point(pts[:i] + [(freq, g)] + pts[i:], i, freq, g)
        self.push_points_undo()
        pts.insert(i, (f, g))
        return i

    def move_target_point(self, i: int, freq: float, offset: float) -> bool:
        """
        i 번째 점을 옮김 (되돌리기 항목은 끌기 시작할 때 UI 가 넣음).
        높이는 타겟 대비 POINT_DB_RANGE 안으로만 (내리는 쪽 -12dB) → 끝에 걸리면 True.
        """
        pts = self.target_points
        if not (0 <= i < len(pts)):
            return False
        new = clamp_point(pts, i, freq, offset)
        pts[i] = new
        return abs(new[1] - offset) > 1e-6

    def remove_target_point(self, i: int):
        if 0 <= i < len(self.target_points):
            self.push_points_undo()
            self.target_points.pop(i)

    def clear_target_points(self):
        """리셋: 편집 중인 점을 모두 지움 (적용된 점이 있었으면 AutoEQ 를 눌러야 원래 타겟으로)."""
        if self.target_points:
            self.push_points_undo()
        self.target_points = []

    def apply_target_points(self):
        """편집 중인 점을 AutoEQ 기준 타겟에 반영 (run_fit 전에)."""
        self.applied_points = list(self.target_points)

    # ---------- 취향 (프리셋 토너먼트) ----------
    def pref_candidates(self) -> list[tuple[str, TargetSpec, Pref]]:
        """
        취향 결과로 쓸 프리셋: MoA 평균 + C1~C4 (DF + 저음·고음 셸프, 틸트 0 → 기기 보정은 같음).
        """
        return [(s.name, s, s.default_pref()) for s in self.target_list if s.is_moa]

    def nearest_preset(self, bass: float, treble: float) -> tuple[str, TargetSpec, Pref] | None:
        """고른 저음·고음(DF 대비)에 가장 가까운 프리셋."""
        c = self.pref_candidates()
        if not c:
            return None
        return min(c, key=lambda t: (t[2].bass - bass) ** 2 + (t[2].treble - treble) ** 2)

    PRESET_SNAP_DB = 0.5          # 프리셋과 이만큼 안이면 (들어서 구분 안 되는 차이) 프리셋 그대로

    def nearest_presets(self, bass: float, treble: float) -> list[tuple[float, str]]:
        """(거리 dB, 프리셋 이름) 가까운 순."""
        return sorted((float(np.hypot(p.bass - bass, p.treble - treble)), n) for n, _s, p in self.pref_candidates())

    def pref_result(self, bass: float, treble: float):
        """
        취향 결과: 고른 저음·고음(DF 대비)을 그대로. → (이름, spec, Pref, 참고 프리셋 목록)
        프리셋과 0.5dB 안이면 그 프리셋 그대로. 아니면 MoA 평균 타겟(같은 DF·틸트 0 → 기기 보정 그대로)에
        고른 값을 얹고, 가까운 프리셋은 참고로만 (1위와 0.5dB 안으로 비슷한 것까지).
        """
        c = self.pref_candidates()
        if not c:
            return None
        near = self.nearest_presets(bass, treble)
        d0, n0 = near[0]
        if d0 <= self.PRESET_SNAP_DB:
            n, spec, p = next(t for t in c if t[0] == n0)
            return n, spec, Pref(p.bass, p.treble, p.mid), [n0]
        refs = [n for d, n in near if d <= d0 + 0.5]
        return (f"직접 고름 (저음 {bass:+.1f} · 고음 {treble:+.1f})", c[0][1],
                Pref(round(bass, 2), round(treble, 2), 0.0), refs)

    def pref_ready(self) -> bool:
        """지금 기기 보정이 후보들과 같은 기준(DF, 틸트 0)인가."""
        t = self.target
        return bool(t and (t.is_moa or t.is_df) and abs(self.tilt) < 1e-9
                    and not self.target_points and not self.applied_points)

    def apply_candidate(self, spec: TargetSpec, pref: Pref, label: str | None = None, notify: bool = True):
        """후보를 타겟으로. 선보정 기준이 같으면 기기 보정은 그대로. 프리셋은 DF 기준이라 점 편집은 지움."""
        old = self._fit_basis()
        self.target = spec
        self.base_curve = spec.curve()
        self.pref = Pref(pref.bass, pref.treble, pref.mid)
        self.tilt = 0.0
        had_applied = self._drop_points_if_new_target(force=True)
        if had_applied or old != self._fit_basis():
            self._clear_fit()
        if label is not None:
            self.group_result = label
        if notify:
            self.notify("target")

    def set_tilt(self, value: float) -> bool:
        """틸트 변경. 잠긴 타겟이면 무시하고 False."""
        if self.target is None or self.target.tilt_locked:
            return False
        self.tilt = float(np.clip(round(value, 2), *TILT_RANGE))
        return True

    @property
    def bounds(self) -> dict:
        return self.target.bounds() if self.target else {"bass": (-3.5, 3.5), "treble": (-3.5, 3.5), "mid": (-2, 2)}

    def device_target(self) -> np.ndarray | None:
        """기기 보정이 맞출 곡선 = 기준 타겟 + 틸트 + 미리 넣은 선호 셸프(MoA 평균) + 적용된 점 편집."""
        if self.base_curve is None:
            return None
        return (self.base_curve + tilt_curve(self.tilt) + chain_response_db(self.baked_pref.filters(), GRID)
                + edit_offset(self.applied_points))

    # ---------- 측정치 / 보정 ----------
    def load_measurements(self, files: list[str], source: str | None = None):
        """source: 어디서 왔는지 화면 표시용 (예: Squiglink 기기·사이트). 없으면 파일 이름."""
        curves = [load_on_grid(f) for f in files]
        self.measurement_channels = curves
        self.measurement_files = list(files)
        self.measurement_source = source
        self.meas_pick = -1
        self.measurement = average_channels(curves)
        self._clear_fit(force=True)
        self.notify("measurement")

    def clear_measurement(self):
        """불러온 측정과 그걸로 만든 기기 보정을 지움 (타겟 · 취향 · 개인화는 그대로)."""
        self.measurement, self.measurement_files, self.measurement_source = None, [], None
        self.measurement_channels, self.meas_pick = [], -1
        self._clear_fit(force=True)
        self.notify("measurement")

    def set_meas_pick(self, pick: int):
        """기기 보정에 쓸 측정: -1 = 평균, i = i 번째 파일만 (좌우 측정이 크게 틀어졌을 때)."""
        ch = self.measurement_channels
        if not ch:
            return
        pick = pick if 0 <= pick < len(ch) else -1
        self.meas_pick = pick
        self.measurement = average_channels(ch) if pick < 0 else np.asarray(ch[pick])
        self._clear_fit(force=True)
        self.notify("measurement")

    def channel_mismatch_db(self) -> float | None:
        """측정 파일끼리 모양 차이 (100Hz~8kHz RMS, 레벨 차 제외). 파일이 하나면 None."""
        ch = self.measurement_channels
        if len(ch) < 2:
            return None
        m = (GRID >= 100) & (GRID <= 8000)
        d = np.asarray(ch[0])[m] - np.asarray(ch[1])[m]
        return float(np.sqrt(np.mean((d - d.mean()) ** 2)))

    def fit_needs_pref_refit(self) -> bool:
        """취향 저음이 기기 보정을 맞출 때와 달라졌는지 (극저역 채우기 한도가 바뀜 → AutoEQ 다시)."""
        if self.fit is None or self.measurement is None or self.base_curve is None:
            return False
        return abs(self.pref_delta().bass - getattr(self, "fit_pref_bass", 0.0)) >= 0.05

    def run_fit(self) -> FitResult:
        if self.measurement is None or self.base_curve is None:
            raise RuntimeError("측정치와 타겟이 먼저 필요해요")
        # 게인 상한은 합계 한도: 기기 보정 위에 얹히는 취향 차이·개인화 필터를 같이 넘겨서 그만큼 덜 올림
        other = self.all_filters(include_device=False)
        extra = chain_response_db(other, GRID) if other else None
        # 타겟에 미리 넣은 MoA 셸프만큼은 극저역·중고역 '채우기 한도'를 더 허용 (롤오프 채우기 제한과 별개)
        baked = self.baked_pref.filters()
        base = chain_response_db(baked, GRID) if any(abs(f.gain) >= 0.05 for f in baked) else None
        # 취향 차이(저음 셸프)는 극저역 채우기 한도에서 뺌 → 취향에서 저음을 올려도 롤오프를 더 메우지 않음
        pf = self.pref_delta().filters()
        pref = chain_response_db(pf, GRID) if any(abs(f.gain) >= 0.05 for f in pf) else None
        self.fit = fit_peq(self.measurement, self.device_target(), self.autoeq, extra_db=extra, base_db=base,
                           pref_db=pref)
        self.fit_pref_bass = self.pref_delta().bass
        self.device_fit = self.fit.filters
        self.hand_edited = self.edits_kept = False
        self.notify("fit")
        return self.fit

    # ---------- 손으로 고친 필터 (메인 창 · 필터 표) ----------
    def _clear_fit(self, force: bool = False):
        """기기 보정 지우기. 손으로 고친 것을 유지하기로 했으면(edits_kept) 필터는 남김 (force = 무조건)."""
        self.fit = None
        if force or not (self.hand_edited and self.edits_kept):
            self.device_fit, self.hand_edited = [], False

    @staticmethod
    def _flt_key(fs) -> list:
        return [[f.kind, round(f.fc, 2), round(f.gain, 3), round(f.q, 4), bool(f.enabled)] for f in fs]

    def rest_computed(self) -> list[Biquad]:
        """취향 · 개인화 값에서 계산한 필터 (손으로 고친 것 무시)."""
        pf = self.pref_delta().filters()
        ef = [] if self.ear_off else self.ear.filters(treble_rel=self.treble_rel())
        return final_filters([], pf, ef)

    def filter_rows(self) -> list[tuple[str, Biquad]]:
        """표에 보일 필터 전부: ("dev", 기기 보정 — 끈 것도) 다음에 ("rest", 취향 · 개인화)."""
        rest = self.rest_manual if self.rest_manual is not None else self.rest_computed()
        return [("dev", f) for f in self.device_fit] + [("rest", f) for f in rest]

    def set_filter_rows(self, rows: list[tuple[str, Biquad]], notify: bool = True):
        """표에서 고친 필터 전부를 넣음. 바뀐 쪽만 '손으로 고침' 표시."""
        dev, rest = [f for k, f in rows if k != "rest"], [f for k, f in rows if k == "rest"]
        old = self.filter_rows()
        if self._flt_key(rest) != self._flt_key([f for k, f in old if k == "rest"]):
            self.rest_manual, self.rest_base = rest, self._flt_key(self.rest_computed())
            self.edits_kept = False
        if self._flt_key(dev) != self._flt_key(self.device_fit):
            self.device_fit, self.hand_edited = dev, True
            if self.fit is not None:
                self.fit.filters = self.device_fit
                self.fit.recompute_error()
        if notify:
            self.notify("fit")

    def has_edits(self) -> bool:
        return self.hand_edited or self.rest_manual is not None

    def rest_changed(self) -> bool:
        """취향 · 개인화 필터를 손으로 고친 뒤에 취향 · 개인화 값이 바뀌었는지 (유지할지 물어볼 때)."""
        return self.rest_manual is not None and self._flt_key(self.rest_computed()) != self.rest_base

    def drop_rest_edits(self, notify: bool = True):
        self.rest_manual, self.rest_base = None, []
        if notify:
            self.notify("fit")

    def keep_rest_edits(self):
        """바뀐 값은 두고 손으로 고친 필터를 계속 씀."""
        self.rest_base = self._flt_key(self.rest_computed())
        self.edits_kept = True

    def _after_edit(self):
        self.hand_edited = True
        if self.fit is not None:
            self.fit.filters = self.device_fit
            self.fit.recompute_error()
        self.notify("fit")

    def edit_device_filter(self, index: int, fc: float | None = None, gain: float | None = None,
                           q: float | None = None, kind: str | None = None, enabled: bool | None = None):
        """보정 필터를 손으로 수정. 범위 밖 값은 안전 범위로 자름."""
        f = self.device_fit[index]
        if fc is not None:
            f.fc = float(np.clip(fc, 20, 20000))
        if gain is not None:
            f.gain = float(np.clip(gain, -30, 30))
        if q is not None:
            f.q = float(np.clip(q, 0.1, 20))
        if kind in ("PK", "LSC", "HSC"):
            f.kind = kind
        if enabled is not None:
            f.enabled = bool(enabled)
        self._after_edit()

    def add_device_filter(self, fc: float = 1000, gain: float = 0.0, q: float = 1.0, kind: str = "PK",
                          enabled: bool = False):
        """손으로 추가하는 필터는 기본 꺼짐 — 값을 맞춘 뒤 '사용'을 체크해서 켬."""
        f = Biquad(kind, fc, gain, q, "수동")
        f.enabled = enabled
        self.device_fit.append(f)
        self._after_edit()

    def remove_device_filter(self, index: int | None = None):
        if not self.device_fit:
            return
        index = len(self.device_fit) - 1 if index is None else index
        if 0 <= index < len(self.device_fit):
            del self.device_fit[index]
            self._after_edit()

    def sort_device_filters(self):
        self.device_fit.sort(key=lambda f: f.fc)
        self._after_edit()

    def toggle_device_filters(self):
        """전체 비활성화 ↔ 활성화."""
        any_on = any(f.enabled for f in self.device_fit)
        for f in self.device_fit:
            f.enabled = not any_on
        self._after_edit()

    # ---------- 선호도 조정 (선택한 타겟 기준 값, Squig 방식) ----------
    @property
    def pref_base(self) -> Pref:
        return self.target.default_pref() if self.target else Pref()

    def pref_rel(self) -> Pref:
        b = self.pref_base
        return Pref(round(self.pref.bass - b.bass, 2), round(self.pref.treble - b.treble, 2),
                    round(self.pref.mid - b.mid, 2))

    def bounds_rel(self) -> dict:
        b = self.pref_base
        base = {"bass": b.bass, "treble": b.treble, "mid": b.mid}
        return {k: (round(lo - base[k], 2), round(hi - base[k], 2)) for k, (lo, hi) in self.bounds.items()}

    def set_pref_rel(self, bass: float | None = None, treble: float | None = None, mid: float | None = None):
        b, cur = self.pref_base, self.pref
        p = Pref(cur.bass if bass is None else b.bass + bass,
                 cur.treble if treble is None else b.treble + treble,
                 cur.mid if mid is None else b.mid + mid)
        # 수동 조정은 넓게 허용 (±12dB). 연구 범위는 그래프의 '취향 범위' 띠로 보여 줌
        self.pref = p.clamped(self.manual_range_abs())

    def manual_range_abs(self) -> dict:
        b = self.pref_base
        return {"bass": (b.bass - 12, b.bass + 12), "treble": (b.treble - 12, b.treble + 12),
                "mid": (b.mid - 6, b.mid + 6)}

    def reset_pref(self):
        """
        취향만 초기화 (개인화·기기 보정·틸트는 그대로). 지금 타겟이 Harman 프리셋(MoA·C1~C4)이면 MoA 평균으로
        — 프리셋끼리는 선보정 기준이 같아서 AutoEQ 를 다시 할 필요 없음. 그 밖의 타겟은 그 타겟의 기본값으로.
        """
        if self.target is None:
            return
        cands = self.pref_candidates()
        # pref_ready = 틸트 0·점 편집 없음 → 프리셋을 바꿔도 기기 보정이 그대로 (아니면 타겟 기본값만)
        if self.pref_ready() and any(spec.name == self.target.name for _, spec, _ in cands):
            _, spec, p = cands[0]
            self.group_result = None
            self.apply_candidate(spec, p)                     # 타겟 파일이 바뀔 수 있음 (C1 → MoA 평균)
        else:
            self.pref = self.target.default_pref()
            self.group_result = None
            self.notify("pref_live")

    def reset_adjustments(self):
        """조정값 제거: 타겟 기본값으로 (틸트 포함)."""
        if self.target is None:
            return
        self.pref = self.target.default_pref()
        self.tilt = self.target.default_tilt

    # ---------- 곡선 ----------
    def personal_target_curve(self, pending: bool = True) -> np.ndarray | None:
        """화면의 타겟 선. pending=True 면 편집 중인 점(아직 AutoEQ 전)까지 반영."""
        if self.base_curve is None:
            return None
        pts = self.target_points if pending else self.applied_points
        return personal_target(self.base_curve, self.pref, self.tilt, pts)

    def all_filters(self, pref: Pref | None = None, ear: EarOffsets | None = None,
                    extra: list[Biquad] | None = None, include_device: bool = True,
                    layers: dict | None = None) -> list[Biquad]:
        lay = layers or {}
        manual = pref is None and ear is None and self.rest_manual is not None \
            and lay.get("pref", True) and lay.get("ear", True)
        dev = self.device_fit if include_device and lay.get("device", True) else []
        p = pref or self.pref
        # 취향 필터는 선보정(MoA 평균)에서 달라진 만큼만 — 취향을 안 건드리면 없음
        pf = self.pref_delta(p).filters() if lay.get("pref", True) else []
        # 개인화를 뺀 타겟(다른 기기 측정 등)이면 빼기. ear 를 직접 넘긴 계산(개인화 탭의 크기 예측)은 그대로
        ear_on = lay.get("ear", True) and (ear is not None or not self.ear_off)
        ef = (ear or self.ear).filters(treble_rel=self.treble_rel(p)) if ear_on else []
        flt = final_filters(dev, pf, ef) if not manual else \
            final_filters(dev, [], []) + [f for f in self.rest_manual if f.enabled and abs(f.gain) >= 0.05]
        if extra:
            flt = flt + [f for f in extra if abs(f.gain) >= 0.05]
        return flt

    def channel_eq(self, bal: dict | None = None, layers: dict | None = None) -> tuple[ChannelEQ, ChannelEQ] | None:
        """좌우 밸런스 (L, R). 없거나 듣기 레이어에서 껐으면 None."""
        if not (layers or {}).get("balance", True):
            return None
        return balance_channels(self.balance if bal is None else bal)

    def channel_sos(self, bal: dict | None = None, layers: dict | None = None):
        ch = self.channel_eq(bal, layers)
        return None if ch is None else (ch[0].sos(), ch[1].sos())

    def treble_rel(self, pref: Pref | None = None) -> float:
        """고음 셸프의 타겟 기준 조정값 (고역 피크 합계 제한에 씀)."""
        return (pref or self.pref).treble - self.pref_base.treble

    # ---------- 다른 기기 타겟일 때 개인화 빼기 ----------
    # 개인화는 '평균 귀 → 내 귀' 보정이라 평균 귀 기준 타겟(DF·Harman·리뷰어 선호 타겟)에서만 의미가 있음.
    # 다른 이어폰 측정을 타겟으로 쓰면 그 이어폰도 내 귀를 거쳐 들리므로, 얹으면 내 귀 보정이 두 번 들어감.
    # 파일만으로는 구분이 안 돼서 내 타겟(사용자 폴더)을 고를 때 물어보고, 타겟마다 결정을 앱 설정에 저장.
    EAR_OFF_PREF = "ear_off_targets"

    def is_user_target(self, spec: TargetSpec | None = None) -> bool:
        spec = spec if spec is not None else self.target
        if spec is None or spec.is_moa:
            return False
        try:
            Path(spec.path).resolve().relative_to(paths.user_targets_dir().resolve())
            return True
        except ValueError:
            return False

    @staticmethod
    def _ear_key(spec: TargetSpec) -> str:
        return f"{spec.rig}|{spec.kind}|{spec.name}"

    def ear_off_decision(self, spec: TargetSpec | None = None) -> dict | None:
        """{'off': 개인화 뺌, 'ask': 고를 때 다시 물어봄} 또는 None (아직 안 물어봄)."""
        spec = spec if spec is not None else self.target
        if not self.is_user_target(spec):
            return None
        d = ui_prefs.get(self.EAR_OFF_PREF, {}).get(self._ear_key(spec))
        return d if isinstance(d, dict) else None

    @property
    def ear_off(self) -> bool:
        d = self.ear_off_decision()
        return bool(d and d.get("off"))

    def set_ear_off(self, off: bool, ask: bool = True, spec: TargetSpec | None = None):
        spec = spec if spec is not None else self.target
        if not self.is_user_target(spec):
            return
        allp = dict(ui_prefs.get(self.EAR_OFF_PREF, {}))
        allp[self._ear_key(spec)] = {"off": bool(off), "ask": bool(ask)}
        ui_prefs.put(self.EAR_OFF_PREF, allp)
        self.notify("ear")

    def ear_applied(self) -> bool:
        """저장 EQ 에 개인화 필터가 실제로 들어가는지 (그래프 범례용)."""
        return bool(self.ear.filters()) and not self.ear_off

    def ear_filters(self, pref: Pref | None = None, ear: EarOffsets | None = None, skip=()) -> list:
        return (ear or self.ear).filters(skip=skip, treble_rel=self.treble_rel(pref))

    def sos(self, **kw) -> np.ndarray:
        return chain_sos(self.all_filters(**kw))

    def target_label(self) -> str:
        """그래프 범례용: 지금 타겟이 정확히 뭔지."""
        if self.target is None:
            return "타겟 없음"
        parts = [self.target.name]
        if not self.target.tilt_locked:
            parts.append(f"틸트 {self.tilt:+.1f}")
        r = self.pref_rel()
        adj = [f"{n} {v:+.1f}" for n, v in (("저음", r.bass), ("고음", r.treble), ("이어게인", r.mid)) if abs(v) >= 0.05]
        if adj:
            parts.append(" ".join(adj))
        if self.target_points:
            parts.append(f"점 편집 {len(self.target_points)}개")
        return "타겟: " + " · ".join(parts)

    # ---------- 취향 범위 띠 ----------
    def pref_range_band(self) -> tuple[np.ndarray, np.ndarray] | None:
        """
        그래프용 '취향 범위' 띠 (위, 아래) = DF + Harman 2025 연구에서 관찰된 저음·고음 범위
        (DF 대비 저음 +2~+9 / 고음 -5~+2, 같은 셸프 필터). 이어폰·헤드폰 모두 표시, 5128 만 (711·GRAS 는 None).
        틸트·점 편집과 상관없이 DF 기준 고정 (내 타겟이 연구 범위 어디쯤인지 보는 용도 — 판정·제한은 안 함).
        """
        if self.df_curve is None or self.rig != "5128":     # 연구 값은 5128 DF 기준이라 다른 장비엔 안 그림
            return None
        from .core.targets import BOUNDS_MOA
        b, t = BOUNDS_MOA["bass"], BOUNDS_MOA["treble"]
        hi = chain_response_db(Pref(b[1], t[1], 0.0).filters(), GRID)
        lo = chain_response_db(Pref(b[0], t[0], 0.0).filters(), GRID)
        return self.df_curve + np.maximum(hi, lo), self.df_curve + np.minimum(hi, lo)

    def step_range(self, step) -> tuple[float, float, bool]:
        """
        단계의 조절 범위 (lo, hi, 연구 범위로 좁혔는지).
        개인화(피크·초고역)는 단계 고정 범위. 저음·고음은 타겟 기준 상대값으로, 연구 범위(DF 대비)와 겹치는 부분만.
        """
        lo, hi = step.lo, step.hi
        if getattr(step, "free", False) or step.dest == "ear" or step.dest not in ("bass", "treble"):
            return lo, hi, False
        rlo, rhi = self.bounds_rel()[step.dest]
        if not getattr(step, "research", False):
            return rlo, rhi, False
        lo, hi = max(lo, rlo), min(hi, rhi)
        if lo > hi:
            lo = hi = min(max(0.0, rlo), rhi)
        return lo, hi, True

    def current_step_value(self, step) -> float:
        if step.dest in ("bass", "treble"):
            return getattr(self.pref_rel(), step.dest)
        return self.ear.gains.get(step.key, 0.0)

    def step_candidate(self, step, v: float) -> tuple[Pref, EarOffsets]:
        """단계 값을 v 로 바꾼 (선호도, 고역 피크)."""
        if step.dest in ("bass", "treble"):
            base = self.pref_base
            p = Pref(self.pref.bass, self.pref.treble, self.pref.mid)
            setattr(p, step.dest, getattr(base, step.dest) + v)
            return p, self.ear
        g = dict(self.ear.gains)
        g[step.key] = v
        return self.pref, self.ear.copy(g)

    def apply_step(self, step, v: float) -> float:
        """단계 값 적용 → 실제로 들어간 값 (개인화는 이웃 단계와 차이 제한)."""
        if step.dest in ("bass", "treble"):
            # 범위는 이미 step_range(연구 범위)로 정해졌으니 다시 자르지 않음
            self.pref, _ = self.step_candidate(step, v)
            self.notify("pref_live")
            return v
        from .core.calibration import limit_to_neighbors
        v = round(limit_to_neighbors(step.key, v, self.ear.gains), 2)
        self.ear.gains[step.key] = v
        self.notify("ear")
        return v

    # ---------- 고역 대역 노이즈 크기 비교 ----------
    def field_curve(self, step, reference: bool = False) -> np.ndarray:
        """
        지금 EQ(이 단계 필터는 뺌)를 거친 소리의 '음장 기준' 레벨 곡선 = 5128 고막 응답 - DF.
        보정 결과(측정치 + EQ)가 있으면 그것, 없으면 타겟. DF 가 없으면 0 (등청감 곡선만 씀).
        """
        pref, ear = self.band_base(step)
        if reference and getattr(step, "moa_bass_ref", False):
            pref = Pref(self.pref_base.bass, pref.treble, pref.mid)   # 타겟 기본 저음일 때 기준
        return self.field_for(pref, ear)

    def field_for(self, pref: Pref | None = None, ear: EarOffsets | None = None) -> np.ndarray:
        """주어진 (취향, 개인화) EQ 를 거친 소리의 음장 기준 레벨 곡선 (= 5128 응답 - DF)."""
        pref, ear = pref or self.pref, ear or self.ear
        if self.df_curve is None:
            return np.zeros_like(GRID)
        if self.fit is not None:
            c = self.fit.measurement_aligned + chain_response_db(self.all_filters(pref=pref, ear=ear), GRID)
        else:
            if self.base_curve is None:
                return np.zeros_like(GRID)
            t = personal_target(self.base_curve, pref, self.tilt, self.applied_points)
            c = t + chain_response_db(self.ear_filters(pref, ear), GRID)
        return c - self.df_curve

    def ear_without_peaks(self) -> EarOffsets:
        """고역 피크(6k·8k·10k)와 AutoEQ 컷 되돌리기를 뺀 개인화 — 스윕은 이 상태에서 들어야 공진이 그대로 드러남."""
        return self.ear.copy({k: v for k, v in self.ear.gains.items() if k not in HIGH_KEYS and k != "fill"})

    def refresh_fill(self) -> bool:
        """
        'AutoEQ 컷 되돌리기' 후보를 지금 스윕 위치 + 기기 보정으로 다시 찾음 (calibration.fill_candidate). 바뀌었으면 True.
        자리가 그대로면(AutoEQ 를 다시 해도 같은 컷) 값은 남기고 상한만 다시 자름, 자리가 바뀌거나 없어지면 값을 지움.
        """
        from .core.calibration import CAL_STEPS, fill_candidate
        from .core.sweep import MAX_MOVE_OCT
        movable = [st for st in CAL_STEPS if st.movable]
        moved = [self.ear.fc[st.key] for st in movable if st.key in self.ear.fc]
        pos = [self.ear.fc.get(st.key, st.fc) for st in movable]
        new = fill_candidate(moved, pos, self.device_fit, MAX_MOVE_OCT)
        old = self.ear.fill
        if new == old:
            return False
        self.ear.fill = new
        moved_away = old is not None and (new is None or abs(np.log2(new[0] / old[0])) > 0.03)
        if new is None or moved_away:
            self.ear.gains.pop("fill", None)
            self.ear_uncertain.discard("fill")
        elif "fill" in self.ear.gains:            # 같은 자리 (또는 프로필을 불러와 처음 찾음) → 상한만
            self.ear.gains["fill"] = float(min(max(self.ear.gains["fill"], 0.0), new[2]))
        self.fill_version += 1
        return True

    def band_base(self, step) -> tuple[Pref, EarOffsets]:
        """크기 비교 때 깔고 들을 상태: 이 단계만 0 (고음은 타겟 값, 피크는 필터 없음)."""
        if step.dest in ("bass", "treble"):
            return self.step_candidate(step, 0.0)
        g = dict(self.ear.gains)
        g.pop(step.key, None)
        return self.pref, self.ear.copy(g)

    def band_gain(self, step, x_db: float, rng: tuple[float, float] | None = None) -> float:
        """크기 비교 결과(밴드에서 x_db 필요) → 이 단계 필터 게인 (범위로 자름)."""
        from .core.bandmatch import filter_gain_for
        lo, hi = rng if rng is not None else self.step_range(step)[:2]
        g = filter_gain_for(step.kind, step.fc, step.q, step.band, x_db)
        return float(np.clip(round(g * 2) / 2, lo, hi))        # 반올림 → 범위 (범위 밖으로 안 넘어가게)

    def total_boost_db(self) -> float:
        """기기 보정 + 취향 + 개인화를 합친 최대 부스트 (10Hz~22kHz)."""
        from .core.filters import max_boost_db
        return max_boost_db(self.all_filters())

    def total_over_cap(self) -> float:
        """합계 부스트가 게인 상한을 넘은 양 (dB, 0 = 안 넘음). AutoEQ 뒤에 취향·개인화를 바꾸면 생길 수 있음."""
        if not self.device_fit:
            return 0.0
        over = self.total_boost_db() - self.autoeq.g_hi
        return over if over > 0.3 else 0.0

    def final_target_curve(self) -> np.ndarray | None:
        """내 타겟 + 개인화 (보정 결과가 따라가야 하는 곡선)."""
        t = self.personal_target_curve(pending=False)
        if t is None:
            return None
        return t if self.ear_off else t + chain_response_db(self.ear_filters(), GRID)

    def corrected_curve(self) -> np.ndarray | None:
        """측정치 + 최종 EQ (화면 표시용)."""
        if self.fit is None:
            return None
        return self.fit.measurement_aligned + chain_response_db(self.all_filters(), GRID)

    # ---------- 프로필 ----------
    def ear_note(self) -> str:
        """내보내기 주석 한 줄 (ASCII): 개인화 값 · 바퀴 수 · 폐기한 단계."""
        from .core.calibration import CAL_STEPS
        tr = self.treble_rel()
        vals = []
        for st in CAL_STEPS:
            if st.dest == "ear" and abs(self.ear.gains.get(st.key, 0.0)) >= 0.05 and self.ear.active(st):
                v = self.ear.applied(st.key, tr)
                name = f"fill {self.ear.fill[0] / 1000:.1f}k" if st.optional and self.ear.fill else st.key
                vals.append(f"{name} {v:+.1f}")
        if not vals:
            return ""
        txt = "Personalization: " + ", ".join(vals) + " dB"
        n = int(self.ear_log.get("passes", 0) or 0)
        if n:
            txt += f" | {n} pass" + ("es" if n > 1 else "")
        dropped = [k for k, v in (self.ear_log.get("review") or {}).items() if v == "drop"]
        if dropped:
            txt += " | dropped: " + ", ".join(dropped)
        if self.ear_off:
            txt += " | NOT applied (target excludes personalization)"
        return txt

    def to_profile(self) -> Profile:
        return Profile(
            name=self.profile_name, rig=self.rig, kind=self.kind, tilt=self.tilt, autoeq=self.autoeq.to_dict(),
            target_name=self.target.name if self.target else "",
            measurement_files=self.measurement_files, measurement_source=self.measurement_source or "",
            measurement_db=[] if self.measurement is None else [float(v) for v in self.measurement],
            device_fit=list(self.device_fit), pref=self.pref, ear=self.ear,
            moa_trials=list(self.moa_trials), group_result=self.group_result,
            measurement_channels_db=[[float(v) for v in c] for c in self.measurement_channels],
            meas_pick=self.meas_pick, balance=dict(self.balance),
            ear_uncertain=sorted(self.ear_uncertain), ear_notches=list(self.ear_notches), ear_log=dict(self.ear_log),
            target_points=list(self.applied_points), target_points_pending=list(self.target_points),
            spatial={"on": self.spatial_on, "room": self.spatial_room, "amount": self.spatial_room_amount},
            hand={} if not self.has_edits() else {
                "device": self.hand_edited, "base": self.rest_base,
                "rest": None if self.rest_manual is None else [f.to_dict() for f in self.rest_manual]},
        )

    def spatial_room_arg(self):
        """리버브 인자: 끄면 False, 켜면 양 %."""
        return self.spatial_room_amount if self.spatial_room else False

    def spatial_model(self):
        """켜져 있으면 가상 스피커 모델, 아니면 None."""
        if not self.spatial_on:
            return None
        from .core.spatial import default_model
        return default_model()

    def apply_profile(self, p: Profile):
        self.profile_name = p.name
        self.spatial_on = bool(p.spatial.get("on", False))
        self.spatial_room = bool(p.spatial.get("room", False))
        from .core.spatial import ROOM_AMOUNT_DEFAULT
        self.spatial_room_amount = int(p.spatial.get("amount", ROOM_AMOUNT_DEFAULT))
        self.autoeq = AutoEQSettings.from_dict(p.autoeq)
        from .core.targets import OLD_TARGET_NAMES
        p.target_name = OLD_TARGET_NAMES.get(p.target_name, p.target_name)     # C1~C4 예전 이름
        self.select_rig(p.rig, p.kind, prefer=p.target_name)
        if self.target and not self.target.tilt_locked:
            self.tilt = p.tilt
        self._drop_points_if_new_target(force=True)
        if self.target and self.target.name == p.target_name:
            self.applied_points = list(p.target_points)
            self.target_points = list(p.target_points_pending)
        # 앞 프로필의 측정치·보정이 남지 않게 (같은 타겟이면 select_rig 가 fit 을 그대로 둠)
        self.measurement, self.measurement_files, self.fit = None, [], None
        self.measurement_source = p.measurement_source or None
        self.measurement_channels, self.meas_pick = [], -1
        if p.measurement_db and len(p.measurement_db) == len(GRID):
            self.measurement = np.asarray(p.measurement_db)
            self.measurement_files = p.measurement_files
            chans = [np.asarray(c) for c in p.measurement_channels_db if len(c) == len(GRID)]
            if chans:
                self.measurement_channels = chans
                self.meas_pick = p.meas_pick if -1 <= p.meas_pick < len(chans) else -1
        self.device_fit = list(p.device_fit)
        hand = p.hand or {}
        self.hand_edited, self.edits_kept = bool(hand.get("device")), False
        self.rest_manual = None if hand.get("rest") is None else [Biquad.from_dict(x) for x in hand["rest"]]
        self.rest_base = list(hand.get("base") or [])
        if p.version < 5 and self.device_fit:
            # 예전 프로필: 기기 보정이 DF 기준이고 MoA 셸프는 취향 필터로 따로 얹었음 → 이제 취향 필터는 차이만이라
            # 소리가 그대로 나게 MoA 셸프를 기기 보정 쪽에 붙임 (AutoEQ 를 다시 누르면 선보정 방식으로 새로 맞춤)
            for f in self.baked_pref.filters():
                if abs(f.gain) >= 0.05:
                    self.device_fit.append(Biquad(f.kind, f.fc, f.gain, f.q, "기기 보정 (이전 프로필 MoA 셸프)"))
        if self.measurement is not None and self.base_curve is not None and self.device_fit:
            tgt = self.device_target()
            m = align_to(self.measurement, tgt)
            e = _desired_correction(m, tgt, self.autoeq)
            from .core.fitting import inside
            w = weights(self.autoeq) * inside(self.autoeq)
            self.fit = FitResult(self.device_fit, weighted_rms(e, w),
                                 weighted_rms(e - chain_response_db(self.device_fit, GRID), w), m, tgt,
                                 self.autoeq)
        self.pref = p.pref
        # 저장된 기기 보정은 저장할 때의 취향으로 맞춘 것 → 불러오자마자 다시 맞추지 않음 (필터 재계산하면 새 한도로)
        self.fit_pref_bass = self.pref_delta().bass
        self.ear = p.ear
        self.ear_uncertain = set(p.ear_uncertain)
        self.ear_notches = list(p.ear_notches)
        self.ear_log = dict(p.ear_log)
        self.balance = dict(p.balance)
        self.moa_trials = list(p.moa_trials)
        self.group_result = OLD_TARGET_NAMES.get(p.group_result, p.group_result)
        self.notify("all")
