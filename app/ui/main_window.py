"""개인화 보정 창: 기기 보정 → 개인화 → 취향 → 내보내기. 메인(처리 체인) 창에서 버튼으로 띄움."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
import time
from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QComboBox,
                               QPushButton, QLabel, QSlider, QMessageBox, QFileDialog, QListWidget, QMenu,
                               QListWidgetItem)

from ..audio.engine import AudioEngine
import json
from pathlib import Path

from ..core import paths
from ..core.profile import (list_profiles, load_profile, save_profile_to, delete_profile, profile_path,
                            safe_filename)
from ..state import AppState
from .playback import Playback
from .tab_device import DeviceTab
from .tab_calibration import CalibrationTab
from .tab_preference import PreferenceTab
from .tab_export import ExportTab
from .music import MusicStore
from . import theme
from .theme import role
from .common import ElideCombo


class CalibrationWindow(QMainWindow):
    def __init__(self, state: AppState | None = None):
        super().__init__()
        self.setWindowTitle(f"{paths.APP_TITLE} — 개인화 보정")
        self.resize(1500, 900)
        self.state = state or AppState()
        self.on_saved = []                 # 프로필을 저장하면 부름 (메인 창이 체인을 다시 만듦)
        self.engine = AudioEngine()
        self.pb = Playback(self.engine, self)
        self.pb.channel_provider = lambda: self.state.channel_sos()     # 좌우 밸런스는 모든 재생에
        self.music = MusicStore()          # 취향 A/B · EQ 미리 듣기가 같이 씀

        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- 왼쪽 사이드바 (애플 뮤직처럼) ----
        side = QWidget()
        side.setObjectName("sidebar")
        side.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        side.setFixedWidth(196)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(12, 18, 12, 14)
        sl.setSpacing(2)
        t = QLabel(paths.APP_NAME_KO)
        t.setObjectName("appTitle")
        sub = QLabel(f"{paths.APP_NAME}  v{paths.APP_VERSION}")
        sub.setObjectName("appSub")
        nh = QLabel("단계")
        nh.setObjectName("navHeader")
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for w_ in (t, sub, nh, self.nav):
            sl.addWidget(w_)
        sl.setStretchFactor(self.nav, 1)
        root.addWidget(side)

        # ---- 오른쪽: 상단 바 + 본문 ----
        main = QWidget()
        main.setObjectName("content")
        main.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QVBoxLayout(main)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        root.addWidget(main, 1)

        top = QWidget()
        top.setObjectName("topbar")
        top.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        bar = QHBoxLayout(top)
        bar.setContentsMargins(theme.PAGE_MARGIN, 10, theme.PAGE_MARGIN, 10)
        bar.setSpacing(theme.SP2)

        def muted(text):
            return role(QLabel(text), "muted")

        bar.addWidget(muted("프로필"))
        self.profile_cb = ElideCombo()
        self.profile_cb.setMinimumWidth(150)
        self._shrinkable(self.profile_cb, 14)
        bar.addWidget(self.profile_cb)
        self.btn_save = QPushButton("저장")
        self.btn_save.setToolTip("지금 프로필 파일에 덮어쓰기 (처음 저장이면 저장 창이 떠요)")
        role(self.btn_save, "primary")
        bar.addWidget(self.btn_save)
        # 자주 안 쓰는 프로필 동작은 ⋯ 메뉴로 (상단 바가 화면보다 넓어지지 않게)
        self.btn_more = QPushButton("•••")
        self.btn_more.setToolTip("새 프로필 · 다른 이름으로 저장 · 다시 불러오기 · 삭제")
        self.btn_more.setFixedWidth(44)
        role(self.btn_more, "small")
        menu = QMenu(self.btn_more)
        act_new = menu.addAction("새 프로필")
        act_save_as = menu.addAction("다른 이름으로 저장…")
        act_load = menu.addAction("다시 불러오기 (저장된 상태로)")
        menu.addSeparator()
        act_delete = menu.addAction("삭제…")
        self.btn_more.setMenu(menu)
        bar.addWidget(self.btn_more)
        bar.addStretch(1)
        # ---- 재생 묶음 (오른쪽) ----
        bar.addWidget(muted("출력"))
        self.dev_cb = ElideCombo()
        self.dev_cb.setMinimumWidth(120)
        self.dev_cb.setMaximumWidth(280)
        self._shrinkable(self.dev_cb, 16)            # 장치 이름이 길어도 창이 넓어지지 않게
        bar.addWidget(self.dev_cb, 1)
        bar.addSpacing(theme.SP2)
        bar.addWidget(muted("볼륨"))
        self.vol = QSlider(Qt.Orientation.Horizontal)
        self.vol.setRange(-50, 0)
        self.vol.setValue(0)               # 음원은 -14 LUFS 로 맞춰 두고 EQ 부스트는 프리앰프가 낮추니 기본은 0
        self.vol.setFixedWidth(100)
        self.vol_lb = QLabel("0 dB")
        self.vol_lb.setMinimumWidth(44)
        bar.addWidget(self.vol)
        bar.addWidget(self.vol_lb)
        self.pre_lb = muted("")
        self.pre_lb.setToolTip("EQ 부스트만큼 자동으로 낮춘 양 (EqualizerAPO Preamp 와 같은 개념). 볼륨과는 별개예요.")
        try:                                       # 재생 중에 글자가 생겨도 잘리지 않게 자리를 잡아 둠
            self.pre_lb.setMinimumWidth(int(self.pre_lb.fontMetrics().horizontalAdvance("프리앰프 -12.0 dB")) + 4)
        except (TypeError, ValueError):            # 테스트용 가짜 Qt
            pass
        bar.addWidget(self.pre_lb)
        self.clip_lb = QLabel("● 클리핑 없음")
        self.clip_lb.setToolTip("출력이 0dBFS를 넘으면 빨간불이 켜져요. 볼륨을 낮추거나 EQ 부스트를 줄여 주세요.")
        # 글자가 바뀌어도(클리핑! (12) 등) 잘리지 않게 가장 긴 문구 폭만큼 (+ 빨간 배경 여백)
        try:
            fm = self.clip_lb.fontMetrics()
            self.clip_lb.setMinimumWidth(int(max(fm.horizontalAdvance(t) for t in (
                "● 클리핑 없음", "● 클리핑 기록 99", "● 클리핑! (99)"))) + 22)
        except (TypeError, ValueError):            # 테스트용 가짜 Qt
            pass
        bar.addWidget(self.clip_lb)
        self.btn_stop = QPushButton("■ 정지")
        self.btn_stop.setToolTip("지금 나는 소리를 멈춰요 (어느 탭에서든).")
        bar.addWidget(self.btn_stop)
        self.btn_refit = QPushButton("⟳ 필터 재계산")
        role(self.btn_refit, "ghost")
        self.btn_refit.setToolTip("지금 측정치·타겟·조정값으로 기기 보정 필터(AutoEQ)를 다시 계산해요. "
                                  "손으로 고친 PEQ 값은 새로 계산한 값으로 바뀌어요.")
        bar.addWidget(self.btn_refit)
        lay.addWidget(top)

        self.tabs = QTabWidget()
        self.tabs.tabBar().hide()               # 탭 이동은 사이드바로
        self.tabs.setDocumentMode(True)
        self.device_tab = DeviceTab(self.state, self.pb)
        self.cal_tab = CalibrationTab(self.state, self.pb)
        self.pref_tab = PreferenceTab(self.state, self.pb, self.music)
        self.export_tab = ExportTab(self.state, self.pb, self.music)
        self.cal_tab.get_music = self.music.get
        # 측정 · AutoEQ 도 이 창에서 처음부터 (메인 창의 Auto EQ 블록과는 따로 — 서로 안 바꿈)
        pages = ((self.device_tab, "1. 기기 보정", "①  기기 보정"), (self.cal_tab, "2. 개인화", "②  개인화"),
                 (self.pref_tab, "3. 취향", "③  취향"), (self.export_tab, "4. 내보내기", "④  내보내기"))
        self._nav_names = []
        for page, tab_name, nav_name in pages:
            self.tabs.addTab(page, tab_name)
            self.nav.addItem(QListWidgetItem(nav_name))
            self._nav_names.append(nav_name.split(maxsplit=1)[1])
        self.state.subscribe(lambda _what: self._update_nav_done())
        self.export_tab.export_listeners.append(self._update_nav_done)
        self._update_nav_done()
        self.nav.setCurrentRow(0)
        # 항목 간격이 스타일시트(패딩) 적용 전 높이로 계산된 채 남으면 항목이 겹쳐 보임 → 창이 뜬 뒤 한 번 다시 배치
        QTimer.singleShot(0, self.nav.doItemsLayout)
        self.nav.currentRowChanged.connect(lambda r: r >= 0 and self.tabs.setCurrentIndex(r))
        self.tabs.currentChanged.connect(lambda i: self.nav.currentRow() != i and self.nav.setCurrentRow(i))
        body = QWidget()
        bl = QVBoxLayout(body)
        bl.setContentsMargins(theme.PAGE_MARGIN, 16, theme.PAGE_MARGIN, 16)
        bl.addWidget(self.tabs)
        lay.addWidget(body, 1)
        self.setCentralWidget(central)

        self._current_path: str | None = None    # 지금 프로필이 저장된(불러온) 파일
        self._dirty = False
        self._fill_devices()
        try:                                     # 예전 버전이 따로 두던 폰 프리셋 폴더 → 프로필 폴더로 (한 번)
            from ..core.phone_link import migrate_phone_presets
            migrate_phone_presets()
        except Exception:  # noqa: BLE001
            pass
        self._fill_profiles()
        self.profile_cb.activated.connect(self._on_profile_picked)
        self.vol.valueChanged.connect(self._vol)
        self.dev_cb.currentIndexChanged.connect(self._device)
        self.btn_stop.clicked.connect(self.pb.stop)
        self.btn_refit.clicked.connect(self._refit)
        act_load.triggered.connect(self._load_profile)
        act_new.triggered.connect(self._new_profile)
        self.btn_save.clicked.connect(lambda: self.save_profile())
        act_save_as.triggered.connect(lambda: self.save_profile(ask_name=True))
        act_delete.triggered.connect(self._delete_profile)
        self.export_tab.on_save = self.save_profile
        self.state.subscribe(self._on_state)
        from .common import EditGuard
        self.edit_guard = EditGuard(self, self.state)
        self._audio_err = ""                             # 재생 스레드에서 난 오류 — 화면 타이머(_tick)가 보여 줌
        self.engine.on_error = lambda msg: setattr(self, "_audio_err", self._audio_err or msg)
        self._vol(self.vol.value())
        self._clip_seen = 0
        self._clip_until = 0.0
        self._meter = QTimer(self)
        self._meter.setInterval(100)
        self._meter.timeout.connect(self._update_meter)
        self._meter.start()

    @staticmethod
    def _shrinkable(cb: QComboBox, chars: int):
        """콤보박스 너비를 글자 길이에 안 맞추고 chars 글자 정도로 (펼친 목록에서는 전체 이름이 보임)."""
        cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        cb.setMinimumContentsLength(chars)
        cb.view().setMinimumWidth(320)

    def _fill_devices(self):
        self.dev_cb.blockSignals(True)
        self.dev_cb.clear()
        self.dev_cb.addItem("시스템 기본 장치", None)
        for _i, name in AudioEngine.output_devices():
            self.dev_cb.addItem(name, name)
        self.dev_cb.blockSignals(False)

    def _device(self, i):
        try:
            self.engine.set_device(self.dev_cb.itemData(i))
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "장치 오류", str(e))

    def _vol(self, v):
        self.engine.set_master_db(v)
        self.vol_lb.setText(f"{v} dB")

    def _update_meter(self):
        if self._audio_err:
            from .common import toast
            toast(self, f"소리를 내다가 문제가 생겼어요: {self._audio_err}", 5000)
            self._audio_err = ""
        n = self.engine.clip_count
        now = time.monotonic()
        if n != self._clip_seen:
            self._clip_seen = n
            self._clip_until = now + 2.0
        if now < self._clip_until:
            self.clip_lb.setText(f"● 클리핑! ({n if n < 100 else '99+'})")
            self.clip_lb.setStyleSheet(f"color: white; background: {theme.RED}; font-weight: 600;"
                                       " padding: 3px 9px; border-radius: 10px;")
        else:
            self.clip_lb.setText("● 클리핑 없음" if n == 0 else f"● 클리핑 기록 {n if n < 100 else '99+'}")
            self.clip_lb.setStyleSheet(f"color: {theme.GREEN if n == 0 else theme.ORANGE}; padding: 3px 9px;")
        self.pre_lb.setText(f"프리앰프 {self.pb.applied_db:+.1f} dB" if self.pb.playing else "")

    def _refit(self):
        """수동 필터 재계산 (기기 보정 탭의 AutoEQ 와 같음, 어느 탭에서든)."""
        st = self.state
        before = st.fit
        self.device_tab._fit()
        if st.fit is not None and st.fit is not before:
            self.statusBar().showMessage(f"필터 재계산 완료 · 필터 {len(st.device_fit)}개 · "
                                         f"오차 {st.fit.error_before:.2f} → {st.fit.error_after:.2f} dB", 6000)

    # ---------- 프로필 ----------
    CHANGES = ("measurement", "fit", "target", "tilt", "pref_live", "ear", "balance", "points")

    def _on_state(self, what):
        if what == "profiles":
            self._fill_profiles()
        elif what in self.CHANGES and not self._dirty:
            self._dirty = True
            self._update_title()

    def _update_title(self):
        self.setWindowTitle(f"{paths.APP_TITLE} — 개인화 보정 — {self.state.profile_name}{' *' if self._dirty else ''}")

    def current_path(self) -> str | None:
        return self._current_path

    def _recent_file(self) -> Path:
        return paths.user_dir() / "profiles_recent.json"

    def _recent(self) -> list[str]:
        """기본 폴더 밖에 저장한 프로필 (목록에 같이 보여줌)."""
        try:
            items = json.loads(self._recent_file().read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return []
        return [x for x in items if isinstance(x, str) and Path(x).exists()]

    def _remember(self, path: str):
        if Path(path).parent.resolve() == paths.profiles_dir().resolve():
            return
        items = [path] + [x for x in self._recent() if x != path]
        try:
            self._recent_file().write_text(json.dumps(items[:20], ensure_ascii=False), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    def _fill_profiles(self):
        self.profile_cb.blockSignals(True)
        self.profile_cb.clear()
        self.profile_cb.addItem("프로필 고르기…", None)
        for p in list_profiles():
            self.profile_cb.addItem(p.stem, str(p))
        for x in self._recent():
            self.profile_cb.addItem(f"{Path(x).stem}  ({Path(x).parent.name} 폴더)", x)
        cur = getattr(self, "_current_path", None)
        self.profile_cb.setCurrentIndex(0)
        for i in range(self.profile_cb.count()):
            if cur and self.profile_cb.itemData(i) and Path(self.profile_cb.itemData(i)) == Path(cur):
                self.profile_cb.setCurrentIndex(i)
        self.profile_cb.blockSignals(False)

    def _on_profile_picked(self, i: int):
        """목록에서 고르면 바로 불러옴 (같은 걸 다시 고르면 다시 불러옴)."""
        path = self.profile_cb.itemData(i) if i >= 0 else None
        if path:
            self._load_profile()

    def _confirm_discard(self) -> bool:
        if not self._dirty:
            return True
        r = QMessageBox.question(self, "저장 안 한 변경",
                                 f"'{self.state.profile_name}' 에 저장하지 않은 변경이 있어요.\n저장하지 않고 계속할까요?")
        return r == QMessageBox.StandardButton.Yes

    def save_profile(self, ask_name: bool = False) -> bool:
        """
        저장: 지금 파일에 그대로 덮어씀 (이름 묻지 않음).
        아직 파일이 없거나(새 프로필) 다른 이름으로 저장이면 → 탐색기 저장 창.
        내보내기 탭에서 이름을 바꿨으면 그 이름으로 기본 폴더에 새로 저장.
        """
        st = self.state
        path = self._current_path
        if path and not ask_name and Path(path).stem != safe_filename(st.profile_name):
            path = str(profile_path(st.profile_name))
            if Path(path).exists():
                r = QMessageBox.question(self, "덮어쓰기", f"'{st.profile_name}' 프로필이 이미 있어요. 덮어쓸까요?")
                if r != QMessageBox.StandardButton.Yes:
                    return False
        if ask_name or not path:
            name = "" if st.profile_name == "새 프로필" else st.profile_name
            start = str(Path(path).parent / f"{safe_filename(name or 'profile')}.json") if path else                 str(profile_path(name or "새 프로필"))
            path, _ = QFileDialog.getSaveFileName(self, "프로필 저장", start, f"{paths.APP_NAME_KO} 프로필 (*.json)")
            if not path:
                return False                     # 취소 (덮어쓰기 확인은 저장 창이 함)
            if not path.lower().endswith(".json"):
                path += ".json"
            st.profile_name = Path(path).stem
        try:
            path = str(save_profile_to(st.to_profile(), path))
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "저장 실패", str(e))
            return False
        self._current_path = path
        self._remember(path)
        self._dirty = False
        self.export_tab.refresh("all")           # 이름 칸 맞추기
        st.notify("profiles")
        self._update_title()
        self.statusBar().showMessage(f"프로필 저장: {path}", 5000)
        from .common import toast
        toast(self, f"저장했어요 · {Path(path).stem}")
        for fn in list(self.on_saved):
            fn(Path(path).stem)
        return True

    def _load_profile(self):
        path = self.profile_cb.currentData()
        if not path:
            return
        if not self._confirm_discard():
            self._fill_profiles()                # 목록 선택을 지금 프로필로 되돌림
            return
        try:
            self.pb.stop()
            self.state.apply_profile(load_profile(path))
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "불러오기 실패", str(e))
            self._fill_profiles()
            return
        self._current_path = path
        self._dirty = False
        self._update_title()
        st = self.state
        if st.measurement is None:
            meas = "측정치 없음 (이 프로필은 측정치를 올리기 전에 저장됐어요 — 측정 불러오기 후 다시 저장하세요)"
        else:
            names = ", ".join(Path(f).name for f in st.measurement_files) or "저장된 값"
            meas = f"측정치 {names}"
        self.statusBar().showMessage(f"불러옴: {Path(path).stem} · {meas} · 보정 필터 {len(st.device_fit)}개", 8000)

    def _delete_profile(self):
        path = self.profile_cb.currentData()
        if not path:
            return
        r = QMessageBox.question(self, "프로필 삭제", f"'{Path(path).stem}' 프로필 파일을 지울까요? 되돌릴 수 없어요.")
        if r != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_profile(path)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "삭제 실패", str(e))
            return
        if path == self._current_path:
            self._current_path = None
            self._dirty = True                   # 지금 내용은 남아 있지만 파일은 없음
            self._update_title()
        self._fill_profiles()

    def _new_profile(self):
        if not self._confirm_discard():
            return
        self.pb.stop()
        self.state.reset()
        self._current_path = None
        self._dirty = False
        self._fill_profiles()
        self._update_title()

    def changeEvent(self, e):
        super().changeEvent(e)
        from PySide6.QtCore import QEvent
        if e.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.check_target_files()

    def check_target_files(self):
        """창으로 돌아왔을 때: 켜 둔 사이에 타겟 파일을 바꿔 넣었으면 다시 읽음 (곡선이 바뀌면 AutoEQ 다시)."""
        try:
            listed, curve_changed = self.state.reload_targets_if_changed()
        except Exception:  # noqa: BLE001 — 폴더 접근 실패 등은 조용히 넘김
            return
        if not listed:
            return
        self.state.notify("target")
        if curve_changed:
            self.device_tab._auto_refit()
            self.statusBar().showMessage("타겟 파일이 바뀌어서 다시 읽고 AutoEQ 를 다시 했어요", 6000)

    # ---------- 사이드바 완료 표시 ----------
    NAV_NUMS = ("①", "②", "③", "④")

    def steps_done(self) -> list[bool]:
        """[기기 보정, 개인화, 취향, 내보내기] 완료 여부."""
        st = self.state
        device = st.measurement is not None and bool(st.device_fit)
        ear = bool((st.ear_log or {}).get("trials"))          # 개인화를 검수까지 끝내면 기록이 남음
        pref = st.group_result is not None
        export = bool(getattr(self.export_tab, "exported", False))
        return [device, ear, pref, export]

    def _update_nav_done(self):
        for i, done in enumerate(self.steps_done()):
            it = self.nav.item(i)
            if it is None:
                continue
            it.setText(f"{'✓' if done else self.NAV_NUMS[i]}  {self._nav_names[i]}")
            it.setToolTip("완료" if done else "")

    def open_profile_path(self, path: str) -> bool:
        """메인 창에서 고른 프로필을 이 창에서 열기 (저장 안 한 변경이 있으면 물어봄)."""
        if self._current_path and Path(self._current_path) == Path(path):
            return True
        if not self._confirm_discard():
            return False
        try:
            self.pb.stop()
            self.state.apply_profile(load_profile(path))
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "불러오기 실패", str(e))
            return False
        self._current_path = path
        self._dirty = False
        self._fill_profiles()
        self._update_title()
        return True

    def closeEvent(self, e):
        """창만 닫음 — 프로그램은 메인 창·트레이에서 계속 돌고, 고치던 내용도 그대로 남음 (종료할 때 물어봄)."""
        self.pb.stop()
        super().closeEvent(e)

    def confirm_quit(self) -> bool:
        """프로그램을 끝낼 때: 프로필 파일이 있는데 저장 안 한 변경이 있으면 물어봄."""
        if self._current_path is None:
            return True
        return self._confirm_discard()

    def shutdown(self):
        self.pb.stop()


MainWindow = CalibrationWindow       # 예전 이름 (테스트·스크립트)
