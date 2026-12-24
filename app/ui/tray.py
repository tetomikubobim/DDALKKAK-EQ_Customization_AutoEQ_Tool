"""트레이 아이콘 + 전역 단축키. 엔진은 오디오 서비스 안에서 따로 돌고, 여기서는 설정 파일만 바꿈.

단축키 (Windows RegisterHotKey, 앱이 켜져 있는 동안):
  Ctrl+Alt+E  전역 EQ 켜기/끄기
  Ctrl+Alt+V  VST 바이패스 켜기/끄기
  Ctrl+Alt+P  지금 듣는 장치의 프로필 블록을 돌아가며 (실시간 → 저장된 프로필 1 → 2 → … → 실시간)
  Ctrl+Alt+1~9  지금 듣는 장치의 모드 (장치에 모드가 없으면 '모든 장치'의 모드)
  모드에 직접 정한 키  어느 장치를 듣든 그 모드 (core/shortcut.py)
"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QObject, QAbstractNativeEventFilter, QCoreApplication
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QSystemTrayIcon, QMenu, QApplication

from ..core import shortcut, ui_prefs

MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
WM_HOTKEY = 0x0312
HOTKEYS = (  # (id, 가상 키, 이름, 동작 이름)
    (0xD001, ord("E"), "Ctrl+Alt+E", "toggle_eq"),
    (0xD002, ord("V"), "Ctrl+Alt+V", "toggle_bypass"),
    (0xD003, ord("P"), "Ctrl+Alt+P", "cycle_profile"),
)
MODE_KEY, MODE_KEYS = 0xD010, 9                      # Ctrl+Alt+1~9: 지금 듣는 장치의 모드 (모드를 만든 만큼만 등록)
OWN_KEY = 0xD100                                     # 모드에 직접 정한 단축키 (이 번호부터 차례로)
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "DDALKKAK_EQ"


# ---------- Windows 시작 시 실행 ----------
def autostart_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --tray'
    main = Path(__file__).resolve().parents[2] / "main.py"
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")                 # 콘솔 창 없이
    return f'"{pyw if pyw.is_file() else exe}" "{main}" --tray'


def autostart_enabled() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_VALUE)
            return True
    except OSError:
        return False


def set_autostart(on: bool) -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(k, RUN_VALUE)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


# ---------- 단축키 ----------
class _HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, on_hotkey):
        super().__init__()
        self.on_hotkey = on_hotkey

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        if event_type in (b"windows_generic_MSG", "windows_generic_MSG"):
            try:
                import ctypes.wintypes
                msg = ctypes.wintypes.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    self.on_hotkey(int(msg.wParam))
                    return True, 0
            except Exception:  # noqa: BLE001
                pass
        return False, 0


class Hotkeys:
    def __init__(self, on_hotkey):
        self.registered: list[int] = []
        self.failed: list[str] = []
        self.modes = 0                                # 모드 단축키 개수 (Ctrl+Alt+1 부터)
        self.own: tuple = ()                          # 직접 정한 것 ((모드 id, "Ctrl+Shift+1"), …)
        self._filter = _HotkeyFilter(on_hotkey)
        self._installed = False

    def register(self) -> list[str]:
        """등록. 다른 프로그램이 이미 쓰는 단축키 이름 목록을 돌려줌."""
        self.unregister()
        if sys.platform != "win32":
            return []
        import ctypes
        if not self._installed:
            QCoreApplication.instance().installNativeEventFilter(self._filter)
            self._installed = True
        self.failed = []
        taken = {k for _m, k in self.own}
        keys = [(h, MOD_CONTROL | MOD_ALT, vk, n) for h, vk, n, _a in HOTKEYS]
        keys += [(MODE_KEY + i, MOD_CONTROL | MOD_ALT, ord("1") + i, n) for i in range(min(self.modes, MODE_KEYS))
                 if (n := f"Ctrl+Alt+{i + 1}") not in taken]
        keys += [(OWN_KEY + i, *got, k) for i, (_m, k) in enumerate(self.own) if (got := shortcut.parse(k))]
        for hid, mods, vk, name in keys:
            if ctypes.windll.user32.RegisterHotKey(None, hid, mods | MOD_NOREPEAT, vk):
                self.registered.append(hid)
            else:
                self.failed.append(name)
        return self.failed

    @staticmethod
    def free(key: str) -> bool:
        """다른 프로그램이 안 쓰는 키인지 (잠깐 잡아 보고 놓음). 우리 것을 놓아 둔 동안에만 부를 것."""
        got = shortcut.parse(key)
        if sys.platform != "win32" or got is None:
            return got is not None
        import ctypes
        u = ctypes.windll.user32
        ok = bool(u.RegisterHotKey(None, OWN_KEY - 1, got[0] | MOD_NOREPEAT, got[1]))
        if ok:
            u.UnregisterHotKey(None, OWN_KEY - 1)
        return ok

    def unregister(self):
        if sys.platform == "win32" and self.registered:
            import ctypes
            for hid in self.registered:
                ctypes.windll.user32.UnregisterHotKey(None, hid)
        self.registered = []


# ---------- 트레이 ----------
class Tray(QObject):
    """window: ProcessorWindow (toggle_eq · toggle_bypass · cycle_profile · set_profile · setup · info)."""

    def __init__(self, window):
        super().__init__(window)
        self.w = window
        self.icon = QSystemTrayIcon(QApplication.windowIcon(), self)
        self.icon.setToolTip("딸깍EQ")
        self.menu = QMenu()
        self.menu.aboutToShow.connect(self._build_menu)
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self._activated)
        self.hotkeys = Hotkeys(self._on_hotkey)
        self.quitting = False

    # 시작·설정
    def start(self):
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.icon.show()
        self.apply_hotkey_pref()
        self.refresh_tip()

    def apply_hotkey_pref(self) -> list[str]:
        if ui_prefs.get("hotkeys", True):
            return self.hotkeys.register()
        self.hotkeys.unregister()
        return []

    def set_modes(self, n: int, own: tuple = ()):
        """모드 개수 · 직접 정한 키가 바뀜 → 그만큼만 단축키를 잡아 둠 (안 쓰는 키는 다른 프로그램이 쓰게)."""
        if (n, own) != (self.hotkeys.modes, self.hotkeys.own):
            self.hotkeys.modes, self.hotkeys.own = n, own
            if self.hotkeys.registered:                # 단축키를 켜 둔 동안만 (처음에는 start 가)
                self.hotkeys.register()

    def shutdown(self):
        self.hotkeys.unregister()
        self.icon.hide()

    @property
    def available(self) -> bool:
        return self.icon.isVisible()

    def refresh_tip(self):
        s = self.w.setup
        tip = "딸깍EQ · " + ("켬" if s.enabled else "끔")
        prof = self.w.current_profile()
        if s.enabled and prof is not None:
            tip += " · " + (prof or "Auto EQ")
        self.icon.setToolTip(tip)

    # 동작
    def _installed(self) -> bool:
        if self.w.info.installed:
            return True
        self.notify("엔진이 설치되지 않았어요")
        return False

    def toggle_eq(self):
        if self._installed():
            on = self.w.toggle_eq()
            self.notify(f"전역 EQ {'켬' if on else '끔'}")

    def toggle_bypass(self):
        if self._installed():
            on = self.w.toggle_bypass()
            self.notify("VST 바이패스 켬" if on else "VST 바이패스 끔")

    def cycle_profile(self):
        if not self._installed():
            return
        had = self.w.current_profile() is not None
        name = self.w.cycle_profile()
        if name is None:
            return self.notify("바꿀 다른 프로필이 없어요" if had else "듣는 장치에 걸려 있는 개인화 프로필이 없어요")
        self.notify("프로필: " + (name or "Auto EQ"))

    def use_mode(self, i: int):
        if not self._installed():
            return
        name = self.w.mode_at(i)
        self.notify(f"모드: {name}" if name else f"듣는 장치에 {i + 1}번 모드가 없어요")

    def use_own(self, mode_id: str):
        if not self._installed():
            return
        for c in self.w.setup.chains:
            if any(m.id == mode_id for m in c.modes):
                name = self.w.use_mode(c, mode_id)
                far = c.device and c.device.lower() != self.w._listening().lower()      # 지금 듣는 장치의 것이 아님: 어디 것인지도
                return self.notify(f"모드: {name}" + (f" · {c.name}" if far else ""))

    def show_window(self):
        self.w.showNormal()
        self.w.raise_()
        self.w.activateWindow()

    def quit(self):
        self.quitting = True
        self.w.close()

    def notify(self, text: str):
        if self.available:
            self.icon.showMessage("딸깍EQ", text, QSystemTrayIcon.MessageIcon.NoIcon, 1500)
        self.refresh_tip()

    def _on_hotkey(self, hid: int):
        for h, _vk, _name, action in HOTKEYS:
            if h == hid:
                getattr(self, action)()
        if 0 <= hid - MODE_KEY < MODE_KEYS:
            self.use_mode(hid - MODE_KEY)
        if 0 <= hid - OWN_KEY < len(self.hotkeys.own):
            self.use_own(self.hotkeys.own[hid - OWN_KEY][0])

    def _activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_window()

    def _build_menu(self):
        from ..core import chains
        from ..core.profile import list_profiles
        m = self.menu
        m.clear()
        keys = {a: n for _h, _v, n, a in HOTKEYS}
        s = self.w.setup

        def act(menu, text, fn, checked=None, enabled=True):
            a = QAction(text, menu)
            if checked is not None:
                a.setCheckable(True)
                a.setChecked(checked)
            a.setEnabled(enabled)
            a.triggered.connect(lambda _=False: fn())
            menu.addAction(a)
            return a

        if not self.w.info.installed:
            act(m, "엔진이 설치되지 않았어요", lambda: None, enabled=False)
        else:
            act(m, f"전역 EQ 켜기\t{keys['toggle_eq']}", self.toggle_eq, s.enabled)
            cur = self.w.current_profile()
            if cur is not None:
                sub = m.addMenu(f"프로필\t{keys['cycle_profile']}")
                act(sub, "Auto EQ (메인 창에서 불러온 측정)", lambda: self.w.set_profile(chains.LIVE), cur == chains.LIVE)
                for f in list_profiles():
                    act(sub, f.stem, lambda n=f.stem: self.w.set_profile(n), cur == f.stem)
            dev = self.w._listening()
            if chains.mode_chain(s, dev) is not None:
                self.w._mode_menu(m.addMenu("모드"), dev)
            if any(True for _ in s.blocks("vst")):
                act(m, f"VST 바이패스\t{keys['toggle_bypass']}", self.toggle_bypass, s.vst_bypass)
        m.addSeparator()
        act(m, "개인화 보정 열기", lambda: self.w.open_calibration())
        act(m, "가사 작은 창", self.w.lyrics.toggle_mini, self.w.lyrics.mini_on())
        act(m, "창 열기", self.show_window)
        act(m, "종료", self.quit)
