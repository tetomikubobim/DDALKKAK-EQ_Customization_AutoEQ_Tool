"""
딸깍EQ 엔진(전역 EQ) 제어.

- 엔진 = Windows 오디오 서비스 안에서 도는 APO DLL (engine/ 의 C++). 설정은 EqualizerAPO 문법 config.txt.
- 설치·장치 연결은 DdkSetup.exe 가 함 (관리자 권한 — UAC 한 번). 장치 목록은 권한 없이.
- 설정 파일은 사용자가 쓸 수 있는 폴더(ProgramData\\DDALKKAK_EQ\\config)에 있어서 앱이 바로 씀 → 엔진이 감시하다 바로 반영.

config.txt (앱이 관리):
    # DDALKKAK EQ engine configuration (managed by the app)
    Include: profile.txt        ← 지금 프로필 (끄면 이 줄이 빠짐)
    Include: presets.txt        ← 가져온 EqualizerAPO 프리셋 중 켠 것 (앱이 관리)
    (Include: user.txt)         ← 예전 판에서 직접 넣어 둔 줄이 있을 때만 (앱에서는 더 안 보여 줌)

가져오기: 오디오 서비스(LOCAL SERVICE)는 사용자 폴더(바탕화면·문서)를 못 읽으므로, 프리셋과 그 프리셋이 부르는
파일(Include · Convolution · MultiConvolution)을 config\\imported\\<이름>\\ 로 복사해서 씀.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import paths, vst_files

SETUP_EXE = "DdkSetup.exe"
ASIO_DLL = "DdkAsio.dll"                  # ASIO 드라이버를 감싸는 DLL (GPLv3 — engine/asio)
ASIO_SUFFIX = " (DDALKKAK EQ)"            # 재생 프로그램에 보이는 이름 = 원래 이름 + 이것
ENGINE_DLL = "DdalkkakEngine.dll"
PROFILE_FILE = "profile.txt"
PRESETS_FILE = "presets.txt"
USER_FILE = "user.txt"
PLUGINS_FILE = "plugins.txt"
SPEAKER_FILE = "speaker.txt"
PLUGINS_JSON = "plugins.json"
PLUGINS_DIR = "plugins"
VST_EXE = "DdkVst.exe"
CHECK_EXE = "DdkCheck.exe"
IMPORTED_DIR = "imported"
MODES = ("sfx-mfx", "sfx-efx", "lfx-gfx")

# FX 자리 이름 (DdkSetup list 순서)
SLOTS = ("LFX", "GFX", "SFX", "MFX", "EFX")


@dataclass
class Device:
    id: str                      # "{guid}"
    name: str                    # 장치 이름 (예: SMSL USB DAC)
    connection: str              # 연결 이름 (예: 스피커)
    default: bool = False
    slots: dict = field(default_factory=dict)   # {"SFX": "equalizerapo" | "other" | "ddalkkak" | ""}
    attached: bool = False       # 딸깍EQ 엔진이 걸려 있음
    backup: bool = False         # 이 도구가 원래 상태를 기억하고 있음 (되돌리기 가능)
    kind: str = ""               # "asio" = ASIO 드라이버 (id 는 우리가 감싼 드라이버의 CLSID)
    present: bool = True         # ASIO: 원래 드라이버가 아직 깔려 있는지

    @property
    def label(self) -> str:
        if self.kind == "asio":
            return f"ASIO · {self.name}"
        return f"{self.connection} ({self.name})" if self.name else self.connection

    @property
    def others(self) -> list[str]:
        """딸깍EQ 말고 걸려 있는 효과 (equalizerapo / other)."""
        return sorted({v for v in self.slots.values() if v in ("equalizerapo", "other")})


@dataclass
class EngineInfo:
    installed: bool = False
    install_path: str = ""
    config_path: str = ""
    protected_dg: int = 0


@dataclass
class DeviceStatus:
    """엔진이 설정을 읽을 때마다 남기는 상태 파일."""
    guid: str
    stage: str
    device: str = ""
    sample_rate: float = 0.0
    channels: int = 0
    loaded: str = ""
    errors: int = 0
    messages: list = field(default_factory=list)   # [(level, where, message)]


def engine_dir() -> Path | None:
    """DdkSetup.exe · DdalkkakEngine.dll 이 있는 폴더 (배포판: 프로그램 폴더\\engine, 개발: engine\\out)."""
    for d in (paths.bundle_dir() / "engine", Path(sys.executable).resolve().parent / "engine",
              paths.bundle_dir() / "engine" / "out"):
        if (d / SETUP_EXE).is_file() and (d / ENGINE_DLL).is_file():
            return d
    return None


def available() -> bool:
    return os.name == "nt" and engine_dir() is not None


def _no_window() -> dict:
    if os.name == "nt":
        return {"creationflags": 0x08000000}   # CREATE_NO_WINDOW
    return {}


def parse_list(text: str) -> tuple[list[Device], EngineInfo]:
    devices: list[Device] = []
    info = EngineInfo()
    for line in text.splitlines():
        parts = line.rstrip("\r").split("\t")
        if parts[0] == "device" and len(parts) >= 5:
            d = Device(id=parts[1], name=parts[2], connection=parts[3], default=parts[4] == "1")
            for i, slot in enumerate(SLOTS):
                v = parts[5 + i] if len(parts) > 5 + i else ""
                if v:
                    d.slots[slot] = v
            d.attached = len(parts) > 10 and parts[10] == "1"
            d.backup = len(parts) > 11 and parts[11] == "1"
            devices.append(d)
        elif parts[0] == "asio" and len(parts) >= 5:
            devices.append(Device(id=parts[1], name=parts[2], connection="ASIO", attached=parts[4] == "1", kind="asio",
                                  present=len(parts) < 6 or parts[5] == "1"))
        elif parts[0] == "engine" and len(parts) >= 4:
            info.installed = parts[1] == "installed"
            info.install_path = parts[2]
            info.config_path = parts[3]
            for p in parts[4:]:
                if p.startswith("protectedAudioDG="):
                    try:
                        info.protected_dg = int(p.split("=", 1)[1])
                    except ValueError:
                        pass
    return devices, info


def list_devices() -> tuple[list[Device], EngineInfo]:
    """출력 장치와 엔진 상태 (관리자 권한 불필요)."""
    d = engine_dir()
    if d is None:
        return [], EngineInfo()
    r = subprocess.run([str(d / SETUP_EXE), "list"], capture_output=True, timeout=20, **_no_window())
    return parse_list(r.stdout.decode("utf-8", "replace"))


def endpoint_name(guid: str) -> tuple[str, str] | None:
    """Windows 가 기억하는 출력 장치의 (장치 이름, 연결 이름). 뽑혀 있어도 나옴, Windows 가 잊은 장치면 None."""
    if os.name != "nt":
        return None
    import winreg
    out = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render" + "\\" + guid + r"\Properties",
                            0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            for name in ("{b3f8fa53-0004-438e-9003-51a46e139bfc},6", "{a45c254e-df1c-4efd-8020-67d146a850e0},2"):
                try:
                    out.append(str(winreg.QueryValueEx(k, name)[0]))
                except OSError:
                    out.append("")
    except OSError:
        return None
    return out[0], out[1]


def unplugged(devices: list[Device], info: EngineInfo) -> list[Device]:
    """엔진이 걸린 채 지금은 안 꽂힌 장치 (list_devices 에는 꽂힌 것만 나옴). 그냥 두면 다시 꽂을 때 또 걸림."""
    if not info.installed:
        return []
    have, out = {d.id.lower() for d in devices}, []
    for f in sorted((config_path(info).parent.parent / "backup").glob("*.txt")):      # DdkSetup 이 걸 때 남기는 원래 상태
        guid = "{" + f.stem + "}"
        if guid.lower() not in have and (n := endpoint_name(guid)) is not None:
            out.append(Device(guid, n[0], n[1] or guid, attached=True, backup=True, present=False))
    return out


def device_stamp() -> tuple | None:
    """출력 장치가 바뀌었는지 가볍게 보는 표시 (꽂기 · 빼기 · 기본 장치 · 걸린 효과). 레지스트리를 읽기만 함 (3 ms 쯤).
    달라지면 list_devices 로 제대로 읽음. 못 읽으면 None."""
    if os.name != "nt":
        return None
    import winreg
    read = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
    out = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render", 0, read) as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                name = winreg.EnumKey(root, i)
                with winreg.OpenKey(root, name, 0, read) as k:
                    state, changed = winreg.QueryValueEx(k, "DeviceState")[0], winreg.QueryInfoKey(k)[2]      # 기본 장치로 고르면 여기 값이 바뀜
                    try:
                        with winreg.OpenKey(k, "FxProperties", 0, read) as fx:
                            fx_changed = winreg.QueryInfoKey(fx)[2]
                    except OSError:
                        fx_changed = 0
                out.append((name, state, changed, fx_changed))
    except OSError:                                      # 읽는 사이에 장치가 빠짐 등 → 다음에 다시
        return None
    return tuple(out)


def installed_dll(value: str = "EngineDll") -> Path | None:
    """지금 등록된 엔진 DLL (레지스트리 EngineDll · AsioDll — 관리자 권한 없이 읽음)."""
    if os.name != "nt":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\DDALKKAK_EQ") as k:
            v, _t = winreg.QueryValueEx(k, value)
        return Path(v) if v else None
    except OSError:
        return None


def engine_outdated() -> bool:
    """설치된 엔진이 이 앱에 들어 있는 엔진과 다른지 (내용 비교). 모르면 False."""
    d = engine_dir()
    cur = installed_dll()
    if d is None or cur is None:
        return False
    if _differs(cur, d / ENGINE_DLL):
        return True
    asio = installed_dll("AsioDll")                         # ASIO 드라이버를 감싸 둔 적이 있으면 그것도
    return asio is not None and _differs(asio, d / ASIO_DLL)


def _differs(a: Path, b: Path) -> bool:
    try:
        return a.stat().st_size != b.stat().st_size or a.read_bytes() != b.read_bytes()
    except OSError:
        return False


def build_update_commands() -> list[str]:
    """엔진만 새로 (장치 연결은 그대로) + 오디오 서비스 다시 시작 → 새 엔진이 바로 돎."""
    args = setup_args_install()
    return args + [";", "restart-audio"] if args else []


def setup_args_install() -> list[str]:
    d = engine_dir()
    return ["install", str(d / ENGINE_DLL)] if d else []


def build_commands(install: bool = False, attach=(), detach=(), mode: str = "sfx-mfx", uninstall: bool = False) -> list[str]:
    """DdkSetup 에 줄 명령 묶음 (';' 로 이어 UAC 한 번에). attach · detach: 장치 id 나 Device (ASIO 는 Device 로)."""
    groups: list[list[str]] = []
    if uninstall:
        groups.append(["uninstall"])
    else:
        if install:
            groups.append(setup_args_install())
        for dev in attach:
            if isinstance(dev, Device):
                if dev.kind == "asio":
                    groups.append(["asio-attach", dev.id])
                    continue
                dev = dev.id
            groups.append(["attach", dev, mode if mode in MODES else "sfx-mfx"])
        for dev in detach:
            asio = isinstance(dev, Device) and dev.kind == "asio"
            groups.append(["asio-detach" if asio else "detach", dev.id if isinstance(dev, Device) else dev])
    args: list[str] = []
    for g in groups:
        if args:
            args.append(";")
        args += g
    return args


@dataclass
class SetupResult:
    ok: bool
    lines: list
    cancelled: bool = False

    @property
    def errors(self) -> list[str]:
        return [ln.split("\t", 1)[1] for ln in self.lines if ln.startswith("error\t")]

    @property
    def warnings(self) -> list[str]:
        return [ln.split("\t", 1)[1] for ln in self.lines if ln.startswith("warning\t")]


WARNINGS = {"audio restart failed": "Windows 오디오를 다시 시작하지 못했어요 — PC 를 다시 켜 주세요",
            "uninstalled with restore failures": "몇몇 장치를 원래대로 돌리지 못했어요",
            "cannot update DdkAsio.dll": "ASIO 드라이버 파일을 바꾸지 못했어요 — 재생 프로그램을 닫고 다시 해 보세요"}


def warning_texts(res: SetupResult) -> list[str]:
    """사용자에게 보여 줄 알림 ('replaces' 는 연결할 때 이미 물어봐서 뺌)."""
    return [WARNINGS.get(w, w.replace("\t", " ")) for w in res.warnings if not w.startswith("replaces")]


def _quote(a: str) -> str:
    if not a or any(c in a for c in ' \t"'):
        return '"' + a.replace('"', '\\"') + '"'
    return a


def run_elevated(args: list[str], timeout: float = 120.0) -> SetupResult:
    """DdkSetup 을 관리자 권한으로 (UAC). 결과는 --out 파일로 받음."""
    d = engine_dir()
    if d is None or os.name != "nt":
        return SetupResult(False, ["error\tengine files not found"])
    fd, out = tempfile.mkstemp(prefix="ddk_setup_", suffix=".txt")
    os.close(fd)
    params = " ".join(_quote(a) for a in ["--out", out] + args)

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_ulong), ("fMask", ctypes.c_ulong), ("hwnd", ctypes.c_void_p),
                    ("lpVerb", ctypes.c_wchar_p), ("lpFile", ctypes.c_wchar_p), ("lpParameters", ctypes.c_wchar_p),
                    ("lpDirectory", ctypes.c_wchar_p), ("nShow", ctypes.c_int), ("hInstApp", ctypes.c_void_p),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", ctypes.c_wchar_p), ("hkeyClass", ctypes.c_void_p),
                    ("dwHotKey", ctypes.c_ulong), ("hIconOrMonitor", ctypes.c_void_p), ("hProcess", ctypes.c_void_p)]

    sei = SHELLEXECUTEINFOW()
    sei.cbSize = ctypes.sizeof(sei)
    sei.fMask = 0x00000040 | 0x00000400        # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_FLAG_NO_UI
    sei.lpVerb = "runas"
    sei.lpFile = str(d / SETUP_EXE)
    sei.lpParameters = params
    sei.lpDirectory = str(d)
    sei.nShow = 0                                # 창 없이
    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32
    if not shell32.ShellExecuteExW(ctypes.byref(sei)):
        err = kernel32.GetLastError()
        _remove(out)
        if err == 1223:                          # ERROR_CANCELLED — UAC 에서 '아니요'
            return SetupResult(False, [], cancelled=True)
        return SetupResult(False, [f"error\tcannot start setup ({err})"])
    kernel32.WaitForSingleObject(ctypes.c_void_p(sei.hProcess), int(timeout * 1000))
    code = ctypes.c_ulong(1)
    kernel32.GetExitCodeProcess(ctypes.c_void_p(sei.hProcess), ctypes.byref(code))
    kernel32.CloseHandle(ctypes.c_void_p(sei.hProcess))
    try:
        lines = Path(out).read_text("utf-8", "replace").splitlines()
    except OSError:
        lines = []
    _remove(out)
    return SetupResult(code.value == 0 and not any(ln.startswith("error\t") for ln in lines), lines)


def _remove(p: str):
    try:
        os.remove(p)
    except OSError:
        pass


# ---------- 설정 파일 ----------
def config_path(info: EngineInfo | None = None) -> Path:
    if info and info.config_path:
        return Path(info.config_path)
    root = Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "DDALKKAK_EQ"
    return root / "config" / "config.txt"


def atomic_write(path: Path, text: str):
    """엔진이 반쯤 쓴 파일을 읽지 않게: 임시 파일에 쓰고 바꿔치기."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


CHAINS_FILE = "chains.txt"


def _user_has_lines(folder: Path | None) -> bool:
    """예전 판의 user.txt 에 주석 말고 실제 줄이 있는지 (있으면 계속 읽어 줌 — 지우지 않음)."""
    if folder is None:
        return False
    try:
        text = (Path(folder) / USER_FILE).read_text("utf-8", "replace")
    except OSError:
        return False
    return any(ln.strip() and not ln.lstrip().startswith("#") for ln in text.splitlines())


def main_config_text(enabled: bool, folder: Path | None = None) -> str:
    """config.txt: 장치별 처리 체인(chains.txt, 앱이 관리). 끄면 체인이 빠짐."""
    lines = ["# DDALKKAK EQ engine configuration (managed by the app)"]
    if enabled:
        lines.append(f"Include: {CHAINS_FILE}")
    if _user_has_lines(folder):
        lines.append(f"Include: {USER_FILE}")
    return "\n".join(lines) + "\n"


def _ensure_side_files(folder: Path):
    """config.txt 가 부르는 파일이 없으면 만들어 둠 (엔진이 '못 읽음' 오류를 내지 않게)."""
    for name, text in ((PRESETS_FILE, "# Imported presets switched on in the app (managed by the app)\n"),
                       (PLUGINS_FILE, "# VST plug-in chain (managed by the app)\n"),
                       (CHAINS_FILE, "# DDALKKAK EQ processing chains (managed by the app)\nInclude: profile.txt\n"),
                       (PROFILE_FILE, "# DDALKKAK EQ profile (not applied yet)\n")):
        if not (folder / name).exists():
            atomic_write(folder / name, text)


def write_profile(text: str, enabled: bool = True, info: EngineInfo | None = None) -> Path:
    """지금 프로필(EqualizerAPO 문법)을 엔진에 적용. 엔진이 곧바로 다시 읽음."""
    cfg = config_path(info)
    folder = cfg.parent
    _ensure_side_files(folder)
    atomic_write(folder / PROFILE_FILE, text)
    atomic_write(cfg, main_config_text(enabled, cfg.parent))
    return cfg


def set_enabled(enabled: bool, info: EngineInfo | None = None) -> Path:
    """전역 EQ 켜기·끄기 (프로필 파일은 그대로 두고 config.txt 의 Include 만)."""
    cfg = config_path(info)
    _ensure_side_files(cfg.parent)
    atomic_write(cfg, main_config_text(enabled, cfg.parent))
    return cfg


def is_enabled(info: EngineInfo | None = None) -> bool:
    """전역 EQ 가 켜져 있는지. 아직 앱이 config.txt 를 안 만들었으면 켜진 것으로 (처음 적용할 때 켬)."""
    p = config_path(info)
    try:
        text = p.read_text("utf-8")
    except OSError:
        return True
    return (f"Include: {CHAINS_FILE}" in text or f"Include: {PROFILE_FILE}" in text
            or "managed by the app" not in text)


# ---------- 상태 파일 ----------
def status_dir(info: EngineInfo | None = None) -> Path:
    return config_path(info).parent.parent / "status"


def parse_status(text: str, name: str) -> DeviceStatus:
    stem = name.rsplit(".", 1)[0]
    guid, _, stage = stem.rpartition("_")
    st = DeviceStatus(guid="{" + guid + "}", stage=stage)
    for line in text.splitlines():
        if "\t" in line:
            level, _, rest = line.partition("\t")
            where, _, msg = rest.partition("\t")
            st.messages.append((level, where, msg))
            continue
        k, _, v = line.partition("=")
        if k == "device":
            st.device = v
        elif k == "sampleRate":
            try:
                st.sample_rate = float(v)
            except ValueError:
                pass
        elif k == "channels":
            st.channels = int(v) if v.isdigit() else 0
        elif k == "loaded":
            st.loaded = v
        elif k == "errors":
            st.errors = int(v) if v.isdigit() else 0
    return st


def read_status(info: EngineInfo | None = None) -> list[DeviceStatus]:
    out = []
    d = status_dir(info)
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*.txt")):
        if p.stem.endswith(LOAD_SUFFIX):
            continue
        try:
            out.append(parse_status(p.read_text("utf-8", "replace"), p.name))
        except OSError:
            continue
    return out


# ---------- 레벨 미터 (엔진이 공유 메모리에 쓰는 채널별 피크 — engine/apo/Meter.h) ----------
METER_MAGIC = 0x4D4B4444
METER_STALE_MS = 400        # 이보다 오래 안 바뀌면 소리가 안 남 (미터를 비움)
METER_STAGES = ("post-mix", "pre-mix")


@dataclass
class MeterLevels:
    channels: int
    sample_rate: int
    inp: list            # 선형 피크 (1.0 = 0 dBFS)
    out: list
    clips: int
    age_ms: int
    bands: list | None = None      # 나가는 소리의 대역별 진폭 48칸 (40 Hz ~ 16 kHz 로그 간격). 예전 엔진이면 None


class _MeterShm(ctypes.Structure):
    _fields_ = [("magic", ctypes.c_uint32), ("version", ctypes.c_uint32), ("channels", ctypes.c_uint32),
                ("sampleRate", ctypes.c_uint32), ("tick", ctypes.c_uint64),
                ("inPeak", ctypes.c_float * 8), ("outPeak", ctypes.c_float * 8),
                ("clips", ctypes.c_uint32), ("reserved", ctypes.c_uint32 * 7)]


class _MeterBands(ctypes.Structure):
    """버전 2부터 _MeterShm 바로 뒤에."""
    _fields_ = [("count", ctypes.c_uint32), ("seq", ctypes.c_uint32), ("v", ctypes.c_float * 48)]


class MeterReader:
    """장치 하나의 미터를 읽음. 공유 메모리는 열어 둔 채로 (엔진이 다시 시작하면 다시 엶). 윈도우가 아니면 늘 None."""

    def __init__(self):
        self._key = None
        self._handle = None
        self._view = None
        self._k32 = None
        if sys.platform == "win32":
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenFileMappingW.restype = ctypes.c_void_p
            k.OpenFileMappingW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
            k.MapViewOfFile.restype = ctypes.c_void_p
            k.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_size_t]
            k.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
            k.CloseHandle.argtypes = [ctypes.c_void_p]
            k.GetTickCount64.restype = ctypes.c_uint64
            self._k32 = k

    def close(self):
        if self._k32 is not None:
            if self._view:
                self._k32.UnmapViewOfFile(self._view)
            if self._handle:
                self._k32.CloseHandle(self._handle)
        self._view = self._handle = self._key = None

    def _open(self, guid: str) -> bool:
        k = self._k32
        gid = "".join(c for c in guid.lower() if c.isalnum() or c == "-")
        for stage in METER_STAGES:
            for ns in ("Global\\", "Local\\"):
                h = k.OpenFileMappingW(0x0004, 0, f"{ns}DDALKKAK_EQ_meter_{gid}_{stage}")   # FILE_MAP_READ
                if not h:
                    continue
                v = k.MapViewOfFile(h, 0x0004, 0, 0, 0)               # 0 = 통째 (예전 엔진은 짧음)
                if not v:
                    k.CloseHandle(h)
                    continue
                shm = _MeterShm.from_address(v)
                if shm.magic == METER_MAGIC and shm.tick:
                    self._handle, self._view, self._key = h, v, guid.lower()
                    return True
                k.UnmapViewOfFile(v)
                k.CloseHandle(h)
        return False

    def read(self, guid: str | None) -> MeterLevels | None:
        if self._k32 is None or not guid:
            return None
        if self._key != guid.lower():
            self.close()
        if self._view is None and not self._open(guid):
            return None
        shm = _MeterShm.from_buffer_copy(ctypes.string_at(self._view, ctypes.sizeof(_MeterShm)))
        age = int(self._k32.GetTickCount64() - shm.tick) if shm.tick else 1 << 30
        if shm.magic != METER_MAGIC or age > METER_STALE_MS:
            self.close()                             # 엔진이 멈췄거나 다시 시작함 → 다음에 다시 엶
            return None
        bands = None
        if shm.version >= 2:
            x = _MeterBands.from_buffer_copy(ctypes.string_at(self._view + ctypes.sizeof(_MeterShm), ctypes.sizeof(_MeterBands)))
            if x.count == 48 and x.seq:
                bands = [b if 0.0 <= b < 1e4 else 0.0 for b in x.v]
        n = max(1, min(8, shm.channels))
        return MeterLevels(n, shm.sampleRate, list(shm.inPeak[:n]), list(shm.outPeak[:n]), shm.clips, age, bands)

    def level(self, guid: str | None) -> tuple[int, float, list, list] | None:
        """자동 노멀라이즈: (다 잰 0.1초 칸 수, 지금 걸린 dB, 평균 제곱 64칸, 피크 64칸). 소리가 안 나거나 예전 엔진이면 None."""
        if self.read(guid) is None or _MeterShm.from_buffer_copy(ctypes.string_at(self._view, ctypes.sizeof(_MeterShm))).version < 3:
            return None
        at = self._view + ctypes.sizeof(_MeterShm) + ctypes.sizeof(_MeterBands)
        x = _MeterLevel.from_buffer_copy(ctypes.string_at(at, ctypes.sizeof(_MeterLevel)))
        return x.seq, x.gain, list(x.v), list(x.peak)


LEVEL_SLOTS = 64
LEVEL_DELAY_S = 0.1                   # 자동 노멀라이즈가 미리 보느라 늦추는 만큼 (engine/apo/Level.h kLookSec)
CTL_MAGIC = 0x434B4444


class _MeterLevel(ctypes.Structure):
    """버전 3부터 _MeterBands 바로 뒤에."""
    _fields_ = [("seq", ctypes.c_uint32), ("gain", ctypes.c_float), ("v", ctypes.c_float * LEVEL_SLOTS), ("peak", ctypes.c_float * LEVEL_SLOTS)]


class _CtlShm(ctypes.Structure):
    _fields_ = [("magic", ctypes.c_uint32), ("version", ctypes.c_uint32), ("gain", ctypes.c_float), ("glide", ctypes.c_uint32),
                ("tick", ctypes.c_uint64), ("guard", ctypes.c_float), ("song", ctypes.c_uint32), ("song_ms", ctypes.c_uint32),
                ("playing", ctypes.c_uint32), ("reserved", ctypes.c_uint32 * 6)]


class LevelWriter:
    """장치마다 자동 노멀라이즈의 크기를 엔진에 써 줌 (engine/apo/Level.h). 엔진이 없으면 아무 일도 안 함."""

    def __init__(self):
        self._open: dict[str, tuple[int, int]] = {}          # 장치 → (핸들, 주소)
        self._k = MeterReader()._k32

    def write(self, guid: str, gain_db: float, glide_ms: int, guard: float = 0.0, song: int = 0, song_ms: int = 0, playing: bool = True) -> bool:
        """guard = 나갈 때 이보다 큰 소리(LUFS)는 엔진이 바로 줄임 (0 = 안 함), song = 곡마다 다른 값, song_ms = 그 곡이 이미 나온 시간."""
        k = self._k
        if k is None:
            return False
        got = self._open.get(guid.lower())
        if got is None:
            gid = "".join(c for c in guid.lower() if c.isalnum() or c == "-")
            for ns in ("Global\\", "Local\\"):
                h = k.OpenFileMappingW(0x0006, 0, f"{ns}DDALKKAK_EQ_ctl_{gid}_{METER_STAGES[0]}")      # 읽고 쓰기
                v = k.MapViewOfFile(h, 0x0006, 0, 0, ctypes.sizeof(_CtlShm)) if h else None
                if v and _CtlShm.from_address(v).magic == CTL_MAGIC:
                    got = self._open[guid.lower()] = (h, v)
                    break
                if v:
                    k.UnmapViewOfFile(v)
                if h:
                    k.CloseHandle(h)
        if got is None:
            return False
        c = _CtlShm.from_address(got[1])
        c.gain, c.glide, c.guard, c.playing, c.song_ms = float(gain_db), int(glide_ms), float(guard), int(playing), int(song_ms)
        c.song, c.tick = song & 0xFFFFFFFF, k.GetTickCount64()
        return True

    def close(self):
        for h, v in self._open.values():
            self._k.UnmapViewOfFile(v)
            self._k.CloseHandle(h)
        self._open = {}


# ---------- 부하 기록 (오디오 서비스 안에서 잰 블록 처리 시간) ----------
LOAD_SUFFIX = "_load"
LOAD_STALE = 8.0     # 이보다 오래된 기록 = 지금 소리가 안 남


@dataclass
class LoadStatus:
    """엔진이 소리를 내는 동안 2초마다 남김. Pct = 블록 처리 시간 / 블록 주기 (100 % 넘으면 끊길 수 있음)."""
    period_ms: float = 0.0
    avg_pct: float = 0.0
    p99_pct: int = 0
    p999_pct: int = 0
    max_ms: float = 0.0
    over: int = 0            # 최근 2초 동안 주기를 넘긴 블록
    total_over: int = 0      # 켠 뒤 전체
    total_max_ms: float = 0.0
    age: float = 0.0         # 기록한 지 몇 초
    stale: bool = False      # 오래됨 = 지금은 소리가 안 남 (마지막 재생 때 값)

    @property
    def max_pct(self) -> float:
        return 100.0 * self.max_ms / self.period_ms if self.period_ms else 0.0

    @property
    def level(self) -> str:
        """ok · busy (여유가 적음) · over (끊겼을 수 있음)"""
        if self.over or self.max_pct >= 100:
            return "over"
        if self.p999_pct >= 60 or self.avg_pct >= 40:
            return "busy"
        return "ok"


def parse_load(text: str) -> LoadStatus:
    v = {}
    for line in text.splitlines():
        k, _, x = line.partition("=")
        v[k.strip()] = x.strip()

    def num(k, f=float):
        try:
            return f(v.get(k, "0"))
        except ValueError:
            return f(0)
    return LoadStatus(period_ms=num("periodMs"), avg_pct=num("avgPct"), p99_pct=num("p99Pct", int),
                      p999_pct=num("p999Pct", int), max_ms=num("maxMs"), over=num("over", int),
                      total_over=num("totalOver", int), total_max_ms=num("totalMaxMs"))


def read_load(guid: str, stage: str = "post-mix", info: EngineInfo | None = None,
              now: float | None = None, keep_stale: bool = False) -> LoadStatus | None:
    """장치의 최근 부하. 기록이 없으면 None. 오래됐으면 (소리가 안 남) None, keep_stale 이면 stale=True 로."""
    p = status_dir(info) / f"{guid.strip('{}').lower()}_{stage}{LOAD_SUFFIX}.txt"
    try:
        age = (time.time() if now is None else now) - p.stat().st_mtime
        if age > LOAD_STALE and not keep_stale:
            return None
        st = parse_load(p.read_text("utf-8", "replace"))
        st.stale = age > LOAD_STALE
    except OSError:
        return None
    st.age = max(0.0, age)
    return st


def load_text(st: LoadStatus) -> str:
    """사람이 읽는 한 줄: 엔진이 CPU 를 얼마나 쓰는지 (코어 하나 기준) + 늦은 블록이 있으면 끊김 횟수."""
    s = f"엔진 CPU {st.avg_pct:.0f}%"
    if st.stale:
        s += " (마지막 재생 때)"
    if st.total_over:
        s += f" · 끊김 {st.total_over}번"
    elif not st.stale and st.level == "busy":
        s += " · 여유가 적어요"
    return s


def wait_for_status(guid: str, after: float, timeout: float = 3.0, info: EngineInfo | None = None) -> DeviceStatus | None:
    """설정을 쓴 뒤 엔진이 다시 읽었는지 (상태 파일 시각이 after 보다 새로우면)."""
    d = status_dir(info)
    key = guid.strip("{}").lower()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        for p in d.glob(f"{key}_*.txt"):
            if p.stem.endswith(LOAD_SUFFIX):
                continue
            try:
                if p.stat().st_mtime >= after:
                    return parse_status(p.read_text("utf-8", "replace"), p.name)
            except OSError:
                pass
        time.sleep(0.1)
    return None


# ---------- EqualizerAPO 프리셋 가져오기 ----------
import re
import shutil

_CMD = re.compile(r"^\s*([A-Za-z]+)(?:\s+[^:]*)?:\s*(.*?)\s*$")
_MAP = re.compile(r"^\s*[^\s=\"]+\s*=\s*[^\s+]+(?:\s*\+\s*[^\s+]+)*")
FILE_COMMANDS = ("Include", "Convolution", "MultiConvolution", "VSTPlugin")
_LIBRARY = re.compile(r'(?:^|\s)Library\s+("[^"]*"|\S+)')


def _unquote(s: str) -> str:
    s = s.strip()
    return s[1:-1] if len(s) >= 2 and s[0] == s[-1] == '"' else s


def file_refs(line: str) -> tuple[str, str, int, int] | None:
    """설정 한 줄이 파일을 부르면 (명령, 경로 글자, 시작, 끝) — 줄 안 위치. 아니면 None."""
    m = _CMD.match(line)
    if not m or m.group(1) not in FILE_COMMANDS:
        return None
    cmd, rest = m.group(1), m.group(2)
    start = m.start(2)
    if cmd == "VSTPlugin":
        lm = _LIBRARY.search(rest)
        if not lm:
            return None
        return cmd, lm.group(1), start + lm.start(1), start + lm.end(1)
    if cmd == "MultiConvolution":
        k = 0
        found = False
        while True:
            mm = _MAP.match(rest[k:])
            if not mm:
                break
            k += mm.end()
            found = True
        if not found:                                   # 한 토큰 형식: 채널 + 파일
            sp = re.match(r"\s*\S+\s+", rest)
            if not sp:
                return None
            k = sp.end()
        while k < len(rest) and rest[k].isspace():
            k += 1
        start += k
        rest = rest[k:]
    if not rest:
        return None
    return cmd, rest, start, start + len(rest)


def _service_readable(p: Path) -> bool:
    """오디오 서비스(LOCAL SERVICE)가 그대로 읽을 수 있는 곳 — 복사하지 않고 경로를 둠."""
    roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData", "SystemRoot")]
    s = os.path.normcase(str(p))
    return any(r and (s == os.path.normcase(r) or s.startswith(os.path.normcase(r).rstrip("\\") + "\\")) for r in roots)


def _vst_bundle(p: Path) -> Path:
    """X.vst3\\Contents\\x86_64-win\\X.vst3 처럼 묶음 안 파일이면 묶음 폴더, 아니면 그대로."""
    for a in [p, *p.parents]:
        if a.suffix.lower() == ".vst3" and a.is_dir():
            return a
    return p


def _safe_name(name: str) -> str:
    keep = "".join(c if c.isalnum() or c in " -_.()" else "_" for c in name).strip(" .")
    return keep[:60] or "preset"


@dataclass
class ImportResult:
    name: str
    folder: Path
    main: Path
    copied: list = field(default_factory=list)     # 복사한 파일
    missing: list = field(default_factory=list)    # 찾지 못한 파일 (원래 경로)
    warnings: list = field(default_factory=list)   # 옮기지 못한 것 (CamillaDSP 변환 등)


def is_network(p) -> bool:
    return str(p).replace("/", "\\").startswith("\\\\")


def preset_plugins(src: Path) -> list[str]:
    """프리셋이 데려올 플러그인 파일 중 Program Files 밖에 있는 것 (= 프리셋과 같이 받은 실행 코드). 가져오기 전에 물어볼 때 씀."""
    out: list[str] = []
    seen: set[str] = set()

    def walk(f: Path, depth: int):
        if str(f).lower() in seen or depth > 20:
            return
        seen.add(str(f).lower())
        try:
            text = _decode(f.read_bytes())
        except OSError:
            return
        for line in text.splitlines():
            ref = file_refs(line)
            if not ref or ref[0] not in ("Include", "VSTPlugin"):
                continue
            p = Path(_unquote(os.path.expandvars(ref[1])))
            t = p if p.is_absolute() else f.parent / p
            if is_network(t) and not is_network(src):
                continue
            if ref[0] == "Include":
                walk(t, depth + 1)
            elif not _service_readable(t) and t.exists() and t.name not in out:
                out.append(t.name)
    walk(Path(src).resolve(), 0)
    return out


def import_preset(src: Path, info: EngineInfo | None = None, name: str | None = None) -> ImportResult:
    """EqualizerAPO 프리셋과 부르는 파일을 config\\imported\\<이름> 으로 복사. 경로는 상대 경로로 고쳐 씀."""
    src = Path(src).resolve()
    src.read_bytes()                                # 못 읽는 파일이면 폴더를 만들기 전에 OSError
    base = config_path(info).parent / IMPORTED_DIR
    nm = _safe_name(name or src.stem)
    folder = base / nm
    i = 2
    while folder.exists():
        folder = base / f"{nm} ({i})"
        i += 1
    folder.mkdir(parents=True)
    res = ImportResult(folder.name, folder, folder / src.name)
    done: dict[Path, Path] = {}                     # 원본 → 복사본

    def place(orig: Path, rel_hint: str) -> Path:
        """원본 파일을 folder 안 어디에 둘지 (상대 경로가 안쪽이면 그대로, 아니면 이름만)."""
        rel = Path(rel_hint)
        if not rel.drive and not rel.root and ".." not in rel.parts and rel_hint.strip():   # "\\폴더" · "C:이름" 도 바깥
            dest = folder / rel
        else:
            dest = folder / orig.name
        k = 2
        while dest.exists() and dest.resolve() not in done.values():
            dest = dest.with_name(f"{dest.stem}_{k}{dest.suffix}")
            k += 1
        return dest

    def copy_text(orig: Path, dest: Path, depth: int):
        try:
            raw = orig.read_bytes()
        except OSError:
            res.missing.append(str(orig))
            return
        text = _decode(raw)
        out_lines = []
        for line in text.splitlines():
            ref = file_refs(line)
            if ref and depth < 20:
                cmd, path_text, a, b = ref
                written = _unquote(os.path.expandvars(path_text))
                p = Path(written)
                target = p if p.is_absolute() else (orig.parent / p)
                if is_network(target) and not is_network(src):      # 남의 서버 주소: 열기만 해도 Windows 로그인 정보가 갈 수 있음
                    res.missing.append(str(target))
                    continue
                try:
                    target = target.resolve()
                except OSError:
                    pass
                if cmd == "VSTPlugin":
                    if _service_readable(target) and target.exists():
                        open_plugin(_vst_bundle(target))
                        out_lines.append(line)              # Program Files 등: 서비스가 읽을 수 있음
                        continue
                    bundle = _vst_bundle(target)
                    if not bundle.exists():
                        res.missing.append(str(target))
                        out_lines.append(line)
                        continue
                    if bundle not in done:
                        dest_b = place(bundle, "")
                        if bundle.is_dir():
                            shutil.copytree(bundle, dest_b)
                        else:
                            shutil.copy2(bundle, dest_b)
                        done[bundle] = dest_b
                        res.copied.append(str(dest_b))
                    new = done[bundle] / target.relative_to(bundle) if bundle != target else done[bundle]
                elif target in done:
                    new = done[target]
                elif target.is_file():
                    new = place(target, written if not p.is_absolute() else "")
                    new.parent.mkdir(parents=True, exist_ok=True)
                    done[target] = new
                    if cmd == "Include":
                        copy_text(target, new, depth + 1)
                    else:
                        shutil.copy2(target, new)
                        res.copied.append(str(new))
                else:
                    res.missing.append(str(target))
                    out_lines.append(line)
                    continue
                rel_to = os.path.relpath(new, dest.parent)
                q = f'"{rel_to}"' if " " in rel_to else rel_to
                line = line[:a] + q + line[b:]
            out_lines.append(line)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
        res.copied.append(str(dest))

    done[src] = res.main
    try:
        copy_text(src, res.main, 0)
    except OSError:
        shutil.rmtree(folder, ignore_errors=True)   # 복사하다 만 폴더는 안 남김
        raise
    return res


def _decode(raw: bytes) -> str:
    """엔진과 같은 규칙: UTF-16 BOM, UTF-8(BOM 있든 없든), 아니면 ANSI."""
    if raw[:2] == b"\xff\xfe":
        return raw[2:].decode("utf-16-le", "replace")
    if raw[:3] == b"\xef\xbb\xbf":
        return raw[3:].decode("utf-8", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("mbcs" if os.name == "nt" else "latin-1", "replace")


@dataclass
class ImportedPreset:
    name: str
    main: Path
    enabled: bool


def _presets_file(info: EngineInfo | None) -> Path:
    return config_path(info).parent / PRESETS_FILE


def _enabled_includes(info: EngineInfo | None) -> list[str]:
    try:
        return [ln[len("Include:"):].strip().strip('"') for ln in _presets_file(info).read_text("utf-8").splitlines()
                if ln.startswith("Include:")]
    except OSError:
        return []


def list_imported_all(folder: Path) -> list[ImportedPreset]:
    """설정 폴더 기준 가져온 프리셋 (켬 표시는 보지 않음 — 체인이 정함)."""
    base = Path(folder) / IMPORTED_DIR
    out = []
    if not base.is_dir():
        return out
    for d in sorted(base.iterdir(), key=lambda p: p.name.lower()):
        if not d.is_dir():
            continue
        marker = d / ".main"
        main = d / marker.read_text("utf-8").strip() if marker.is_file() else next(iter(sorted(d.glob("*.txt"))), None)
        if main is not None:
            out.append(ImportedPreset(d.name, main, False))
    return out


def list_imported(info: EngineInfo | None = None) -> list[ImportedPreset]:
    base = config_path(info).parent / IMPORTED_DIR
    on = {p.replace("/", "\\").lower() for p in _enabled_includes(info)}
    out = []
    if not base.is_dir():
        return out
    for d in sorted(base.iterdir(), key=lambda p: p.name.lower()):
        if not d.is_dir():
            continue
        mains = [p for p in d.glob("*.txt")]
        marker = d / ".main"
        main = None
        if marker.is_file():
            main = d / marker.read_text("utf-8").strip()
        elif mains:
            main = mains[0]
        if main is None:
            continue
        rel = f"{IMPORTED_DIR}\\{d.name}\\{main.name}"
        out.append(ImportedPreset(d.name, main, rel.lower() in on))
    return out


def set_imported_enabled(name: str, on: bool, info: EngineInfo | None = None):
    items = list_imported(info)
    lines = ["# Imported presets switched on in the app (managed by the app)"]
    for it in items:
        en = on if it.name == name else it.enabled
        if en:
            rel = f"{IMPORTED_DIR}\\{it.name}\\{it.main.name}"
            lines.append(f'Include: "{rel}"' if " " in rel else f"Include: {rel}")
    atomic_write(_presets_file(info), "\n".join(lines) + "\n")


def remove_imported(name: str, info: EngineInfo | None = None):
    set_imported_enabled(name, False, info)
    d = config_path(info).parent / IMPORTED_DIR / name
    if d.is_dir() and d.parent.name == IMPORTED_DIR:
        shutil.rmtree(d, ignore_errors=True)


def import_and_mark(src: Path, info: EngineInfo | None = None) -> ImportResult:
    """가져오고, 어느 파일이 본 파일인지 표시 (Include 로 딸려 온 txt 와 구분). yml 은 CamillaDSP 설정으로 보고 변환."""
    src = Path(src)
    if src.suffix.lower() in (".yml", ".yaml"):
        from .camilla import convert
        conv = convert(src)
        tmp = Path(tempfile.mkdtemp(prefix="ddk_camilla_"))
        try:
            for name, data in conv.generated.items():
                (tmp / name).write_bytes(data)
            txt = tmp / (src.stem + ".txt")
            txt.write_text(conv.text, encoding="utf-8")
            r = import_preset(txt, info, name=src.stem)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        r.missing += conv.missing
        r.warnings += conv.warnings
    else:
        r = import_preset(src, info)
    (r.folder / ".main").write_text(r.main.name, encoding="utf-8")
    return r


# ---------- VST 플러그인 사슬 ----------
import json

# (보이는 이름, Input, Output) — "stereo-input" 은 예전 EqualizerAPO 의 StereoInput 1
LAYOUTS = (("선택한 채널 그대로", "", ""),
           ("스테레오 → 5.1", "Stereo", "5.1"),
           ("스테레오 → 7.1", "Stereo", "7.1"),
           ("스테레오 → 7.1.4", "Stereo", "7.1.4"),
           ("스테레오 → 장치 채널 전부", "stereo-input", ""))


@dataclass
class PluginEntry:
    name: str
    path: str                      # 엔진이 여는 경로 (서비스가 읽을 수 있는 곳)
    kind: str = ""                 # VST3 / VST2
    enabled: bool = True
    chunk: str = ""                # 저장된 상태 (base64), 비면 플러그인 기본값
    layout: int = 0                # LAYOUTS 번호
    source: str = ""               # 원래 고른 경로 (복사했으면)


def plugin_line(e: PluginEntry) -> str:
    parts = [f'VSTPlugin: Library "{e.path}"']
    if e.chunk:
        parts.append(f'ChunkData "{e.chunk}"')
    _, li, lo = LAYOUTS[e.layout] if 0 <= e.layout < len(LAYOUTS) else LAYOUTS[0]
    if li == "stereo-input":
        parts.append("StereoInput 1")
    elif li:
        parts.append(f"Input {li} Output {lo}")
    return " ".join(parts)


def plugins_text(entries: list[PluginEntry], bypass: bool = False) -> str:
    lines = ["# VST plug-in chain (managed by the app — edit in the app, not here)"]
    if bypass:
        lines.append("# all plug-ins bypassed")
        return "\n".join(lines) + "\n"
    for e in entries:
        if e.enabled:
            lines += [f"# {e.name}", plugin_line(e)]
        else:
            lines.append(f"# (off) {e.name}")
    return "\n".join(lines) + "\n"


def load_plugins(info: EngineInfo | None = None) -> list[PluginEntry]:
    f = config_path(info).parent / PLUGINS_JSON
    try:
        raw = json.loads(f.read_text("utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for d in raw.get("plugins", []) if isinstance(raw, dict) else []:
        try:
            out.append(PluginEntry(**{k: v for k, v in d.items() if k in PluginEntry.__dataclass_fields__}))
        except TypeError:
            pass
    return out


def plugins_bypassed(info: EngineInfo | None = None) -> bool:
    try:
        raw = json.loads((config_path(info).parent / PLUGINS_JSON).read_text("utf-8"))
        return bool(raw.get("bypass", False)) if isinstance(raw, dict) else False
    except (OSError, ValueError):
        return False


def save_plugins(entries: list[PluginEntry], info: EngineInfo | None = None, bypass: bool | None = None):
    """plugins.json (앱 몫) 과 plugins.txt (엔진이 읽음) 를 함께 씀. bypass=None 이면 지금 값 유지."""
    folder = config_path(info).parent
    _ensure_side_files(folder)
    if bypass is None:
        bypass = plugins_bypassed(info)
    atomic_write(folder / PLUGINS_JSON, json.dumps({"bypass": bypass, "plugins": [e.__dict__ for e in entries]},
                                                   ensure_ascii=False, indent=1))
    atomic_write(folder / PLUGINS_FILE, plugins_text(entries, bypass))


def scan_plugins() -> list[Path]:
    """설치된 VST3 (Common Files\\VST3) 와 VST2 (흔한 폴더 + 레지스트리 VSTPluginsPath)."""
    found: list[Path] = []
    cf = os.environ.get("CommonProgramW6432") or os.environ.get("CommonProgramFiles") or r"C:\Program Files\Common Files"
    pf = os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or r"C:\Program Files"
    v3 = Path(cf) / "VST3"
    if v3.is_dir():
        for p in sorted(v3.rglob("*.vst3"), key=lambda x: x.name.lower()):
            if any(a.suffix.lower() == ".vst3" for a in p.parents):     # 묶음 안쪽 파일은 묶음으로 셈
                continue
            found.append(p)
    v2dirs = [Path(cf) / "VST2", Path(pf) / "VSTPlugins", Path(pf) / "Steinberg" / "VSTPlugins"]
    try:
        import winreg
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(root, r"SOFTWARE\VST") as k:
                    v2dirs.append(Path(winreg.QueryValueEx(k, "VSTPluginsPath")[0]))
            except OSError:
                pass
    except ImportError:
        pass
    seen = set()
    for d in v2dirs:
        key = os.path.normcase(str(d))
        if key in seen or not d.is_dir():
            continue
        seen.add(key)
        found += sorted(d.rglob("*.dll"), key=lambda x: x.name.lower())
    return found


def menu_plugins(found: list[Path]) -> list[Path]:
    """고르기 메뉴에 보일 것: 같은 플러그인의 VST3 가 있으면 VST2 는 뺌 (이미 VST2 를 쓰는 블록은 그대로 돎)."""
    def key(p: Path) -> str:                                # VST2 는 이름 끝에 비트 수가 붙기도 함
        return re.sub(r"[\s_\-(\[]*(x64|64 ?-?bit|64)[)\]]*$", "", plugin_display_name(p).lower())
    v3 = {key(p) for p in found if _vst_bundle(Path(p)).suffix.lower() == ".vst3"}
    return [p for p in found if _vst_bundle(Path(p)).suffix.lower() == ".vst3" or key(p) not in v3]


def plugin_display_name(p: Path) -> str:
    b = _vst_bundle(Path(p))
    return b.stem if b.suffix.lower() in (".vst3", ".dll") else b.name


def open_plugin(bundle: Path):
    """공용 폴더에 있어도 내 폴더에서 '잘라내기'로 옮긴 것은 권한이 따라와서 오디오 서비스가 못 읽음 → 읽기만 허용."""
    if not vst_files.readable(str(bundle)):
        vst_files.allow([str(bundle)])


def _same_files(a: Path, b: Path) -> bool:
    """두 플러그인(파일 또는 묶음 폴더)의 내용이 같은지."""
    if a.is_dir() != b.is_dir():
        return False
    if not a.is_dir():
        return not _differs(a, b)
    fa, fb = ({str(f.relative_to(r)).lower(): f for f in r.rglob("*") if f.is_file()} for r in (a, b))
    return fa.keys() == fb.keys() and not any(_differs(fa[k], fb[k]) for k in fa)


def place_plugin(src: Path, info: EngineInfo | None = None) -> str:
    """오디오 서비스가 못 읽는 곳(사용자 폴더 등)의 플러그인은 설정 폴더로 복사. 엔진이 열 경로를 돌려줌.
    예전에 복사한 것과 내용이 다르면 (새 버전) 번호 폴더에 따로 둠 — 엔진이 쓰는 중인 파일은 덮어쓸 수 없고 다른 블록 · 모드가 쓸 수 있음."""
    src = Path(src)
    bundle = _vst_bundle(src)
    if _service_readable(bundle):
        open_plugin(bundle)
        return str(src)
    dest_dir = config_path(info).parent / PLUGINS_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest, k = dest_dir / bundle.name, 2
    while dest.exists() and not _same_files(bundle, dest):
        dest, k = dest_dir / str(k) / bundle.name, k + 1
    dest.parent.mkdir(exist_ok=True)
    if not dest.exists():
        if bundle.is_dir():
            shutil.copytree(bundle, dest)
        else:
            shutil.copy2(bundle, dest)
    return str(dest / src.relative_to(bundle)) if bundle != src else str(dest)


def check_exe() -> Path | None:
    d = engine_dir()
    return d / CHECK_EXE if d and (d / CHECK_EXE).is_file() else None


def vst_exe() -> Path | None:
    d = engine_dir()
    return d / VST_EXE if d and (d / VST_EXE).is_file() else None


def parse_vst_output(text: str) -> dict:
    """DdkVst 출력 → {name, kind, channels, latency, state, errors, ready}."""
    r = {"name": "", "kind": "", "channels": None, "latency": 0, "state": None, "live": None, "errors": [], "ready": False}
    for ln in text.splitlines():
        k, _, v = ln.partition("\t")
        if k == "name":
            r["name"] = v
        elif k == "kind":
            r["kind"] = v
        elif k == "channels":
            a, _, b = v.partition("\t")
            r["channels"] = (int(a or 0), int(b or 0))
        elif k == "latency":
            r["latency"] = int(v or 0)
        elif k == "state" and not v.startswith("applied"):
            r["state"] = v
        elif k == "live":
            r["live"] = v
        elif k == "error":
            r["errors"].append(v)
        elif k == "ready":
            r["ready"] = True
    return r


def vst_info(path: str, timeout: float = 30.0) -> dict:
    """플러그인을 따로 띄운 프로세스에서 열어 봄 (앱이 플러그인 때문에 죽지 않게)."""
    exe = vst_exe()
    if not exe:
        return parse_vst_output("error\tDdkVst.exe not found")
    try:
        out = subprocess.run([str(exe), "info", path], capture_output=True, timeout=timeout, **_no_window()).stdout
    except subprocess.TimeoutExpired:
        return parse_vst_output("error\tthe plug-in did not answer in time")
    except OSError as e:
        return parse_vst_output(f"error\t{e}")
    return parse_vst_output(out.decode("utf-8", "replace"))


LAYOUT_OUT = {"5.1": 6, "7.1": 8, "7.1.4": 12}


def editor_io(layout: int, device_channels: int = 2) -> tuple[int, int]:
    """엔진이 이 VST 를 준비하는 채널 수 (입력, 출력) — 편집 창도 같게 열어야 화면 (출력 5.1 등) 이 맞음.
    배치 0 = 선택한 채널 그대로 (체인은 '모든 채널' 이라 장치 채널 수)."""
    n = max(1, int(device_channels or 2))
    _name, li, lo = LAYOUTS[layout] if 0 <= layout < len(LAYOUTS) else LAYOUTS[0]
    if li == "Stereo" and lo in LAYOUT_OUT:
        return 2, LAYOUT_OUT[lo]
    if li == "stereo-input":
        return (2, n) if n > 2 else (n, n)
    return n, n


def editor_command(e: PluginEntry, chunk_file: Path, feed: str = "", device_channels: int = 2) -> list[str]:
    """편집 창 명령. 상태는 파일로 넘김 (명령줄 길이 제한).
    feed: 장치 GUID 또는 "default" — 그 장치 출력을 편집 창 플러그인에 넣어 미터가 움직이게 (비우면 안 넣음)."""
    exe = vst_exe()
    if not exe:
        return []
    cmd = [str(exe), "edit", e.path]
    if e.chunk:
        chunk_file.write_text(e.chunk, "ascii")
        cmd.append("@" + str(chunk_file))
    else:
        cmd.append("-")
    cmd += ["--io", *map(str, editor_io(int(e.layout or 0), device_channels))]
    if feed:
        cmd += ["--feed", feed]
    return cmd
