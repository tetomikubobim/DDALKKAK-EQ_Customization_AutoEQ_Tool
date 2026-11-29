"""
업데이트: GitHub 릴리스에서 새 버전을 찾아 받고, 프로그램 폴더를 새 버전으로 바꿈.

흐름
1. 확인: GitHub API 의 최신 릴리스(초안·프리릴리스 제외) 태그를 지금 버전(paths.APP_VERSION)과 비교
2. 받기: 릴리스에 붙은 zip(이 저장소의 releases/download 주소만)을 임시 폴더로 받아 풀기
   — zip 안에 DDALKKAK_EQ.exe 가 있어야 하고, 폴더 밖으로 나가는 경로(../, 절대 경로)는 거부
3. 적용: 지금 프로그램을 닫고, '새 exe' 를 `--apply-update <프로그램 폴더> <PID>` 로 실행
   → 새 exe 가 옛 프로세스가 끝나길 기다렸다가 자기 폴더(새 버전)를 프로그램 폴더에 복사하고 다시 실행
   (배치 파일을 안 쓰는 이유: 사용자 이름이 한글이면 임시 폴더 경로가 cmd 인코딩에서 깨지기 쉬움)
   복사 전에 옛 파일을 *.old 로 옮겨 두고, 실패하면 되돌림

개발 중(파이썬으로 실행)에는 3 을 못 하므로 릴리스 페이지를 열어 줌.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import paths

REPO = "tetomikubobim/DDALKKAK-EQ_Customization_AutoEQ_Tool"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
ASSET_PREFIX = f"https://github.com/{REPO}/releases/download/"
USER_AGENT = "DDALKKAK-EQ-updater"      # 일반 이름만 (사용자 정보 없음)
EXE_NAME = f"{paths.DATA_DIR_NAME}.exe"
TMP_PREFIX = "ddalkkak_update_"
TIMEOUT_S = 15.0


# ---------------- 버전 ----------------
def parse_version(s: str) -> tuple[int, ...]:
    """'v1.2.3' · '1.2' · 'v1.2.3-beta' → (1, 2, 3) / (1, 2, 0) / (1, 2, 3). 숫자가 없으면 ()."""
    m = re.match(r"\s*[vV]?(\d+(?:\.\d+)*)", s or "")
    if not m:
        return ()
    nums = [int(x) for x in m.group(1).split(".")]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def is_newer(remote: str, local: str = paths.APP_VERSION) -> bool:
    r, l_ = parse_version(remote), parse_version(local)
    return bool(r) and r > l_


# ---------------- 네트워크 ----------------
def _ctx_certifi():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001
        return None


def _open(url: str, timeout: float = TIMEOUT_S, accept: str | None = None):
    """https 만. 인증서 검증은 항상 켬 (OS 저장소로 안 되면 certifi 로 한 번 더)."""
    if not url.startswith("https://"):
        raise ValueError("https 주소만 받아요")
    headers = {"User-Agent": USER_AGENT}
    if accept:
        headers["Accept"] = accept
    req = urllib.request.Request(url, headers=headers)
    try:
        return urllib.request.urlopen(req, timeout=timeout)      # noqa: S310
    except urllib.error.URLError as e:
        if not isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError):
            raise
        ctx = _ctx_certifi()
        if ctx is None:
            raise
        return urllib.request.urlopen(req, timeout=timeout, context=ctx)   # noqa: S310


def _fetch_json(url: str) -> dict:
    with _open(url, accept="application/vnd.github+json") as r:
        return json.loads(r.read().decode("utf-8"))


@dataclass
class Release:
    version: str            # '1.2.0'
    tag: str                # 'v1.2.0'
    page_url: str           # 릴리스 페이지
    asset_url: str | None   # 받을 zip (없으면 페이지만 열어 줌)
    asset_name: str = ""
    asset_size: int = 0
    notes: str = ""

    @property
    def newer(self) -> bool:
        return is_newer(self.version)


def latest_release(fetch=_fetch_json) -> Release | None:
    """최신 릴리스. 릴리스가 없으면(404) None. 네트워크 오류는 그대로 올림."""
    try:
        d = fetch(API_LATEST)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    if not isinstance(d, dict) or d.get("draft") or d.get("prerelease"):
        return None
    tag = str(d.get("tag_name") or "")
    v = parse_version(tag)
    if not v:
        return None
    asset = None
    for a in d.get("assets") or []:
        url = str(a.get("browser_download_url") or "")
        name = str(a.get("name") or "")
        if name.lower().endswith(".zip") and url.startswith(ASSET_PREFIX):
            asset = (url, name, int(a.get("size") or 0))
            break
    page = str(d.get("html_url") or RELEASES_PAGE)
    if not page.startswith(f"https://github.com/{REPO}/"):
        page = RELEASES_PAGE
    return Release(".".join(str(x) for x in v), tag, page,
                   asset[0] if asset else None, asset[1] if asset else "", asset[2] if asset else 0,
                   str(d.get("body") or "").strip())


def download(url: str, dest: Path, progress=None, cancel=None) -> Path:
    """url → dest (받는 중엔 .part). progress(받은 바이트, 전체 바이트 또는 0). cancel() 이 True 면 멈춤."""
    if not url.startswith(ASSET_PREFIX):
        raise ValueError("이 저장소의 릴리스 파일만 받아요")
    dest = Path(dest)
    part = dest.with_name(dest.name + ".part")
    with _open(url, timeout=60.0) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            if cancel is not None and cancel():
                raise InterruptedError("취소했어요")
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            got += len(chunk)
            if progress is not None:
                progress(got, total)
    if total and got != total:
        part.unlink(missing_ok=True)
        raise IOError(f"받다가 끊겼어요 ({got}/{total} 바이트)")
    os.replace(part, dest)
    return dest


def extract(zip_path: Path, out_dir: Path) -> Path:
    """zip 을 풀고 DDALKKAK_EQ.exe 가 있는 폴더를 돌려줌. 위험한 경로가 있거나 exe 가 없으면 오류."""
    out_dir = Path(out_dir).resolve()
    with zipfile.ZipFile(zip_path) as z:
        bad = z.testzip()
        if bad is not None:
            raise IOError(f"zip 파일이 손상됐어요 ({bad})")
        for info in z.infolist():
            target = (out_dir / info.filename).resolve()
            if not str(target).startswith(str(out_dir) + os.sep) and target != out_dir:
                raise IOError(f"zip 안에 이상한 경로가 있어요: {info.filename}")
        z.extractall(out_dir)
    hits = sorted(out_dir.rglob(EXE_NAME), key=lambda p: len(p.parts))
    if not hits:
        raise IOError(f"zip 안에 {EXE_NAME} 이 없어요")
    root = hits[0].parent
    if not (root / "_internal").is_dir():
        raise IOError("zip 안에 _internal 폴더가 없어요")
    return root


# ---------------- 적용 ----------------
def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def install_dir() -> Path:
    return Path(sys.executable).resolve().parent


def can_self_update() -> tuple[bool, str]:
    """(가능, 안 되는 이유). exe 로 실행 중이고 프로그램 폴더에 쓸 수 있어야 함."""
    if not frozen():
        return False, "개발용(파이썬)으로 실행 중이라 자동 교체는 안 돼요"
    d = install_dir()
    probe = d / f".write_test_{os.getpid()}"
    try:
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
    except OSError:
        return False, f"프로그램 폴더에 쓸 수 없어요 ({d}) — 다른 폴더로 옮기거나 직접 받아 주세요"
    return True, ""


def new_workdir() -> Path:
    return Path(tempfile.mkdtemp(prefix=TMP_PREFIX))


def launch_apply(new_root: Path, target: Path | None = None) -> None:
    """새 exe 를 '적용 모드'로 띄움 (이 프로세스가 끝나면 복사 시작). 부른 뒤 프로그램을 닫아야 함."""
    target = target or install_dir()
    exe = Path(new_root) / EXE_NAME
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP   # type: ignore[attr-defined]
    subprocess.Popen([str(exe), "--apply-update", str(target), str(os.getpid())],   # noqa: S603
                     cwd=str(new_root), creationflags=flags, close_fds=True)


def _wait_pid(pid: int, timeout_s: float = 60.0) -> None:
    if os.name != "nt" or pid <= 0:
        time.sleep(1.0)
        return
    import ctypes
    k32 = ctypes.windll.kernel32                     # type: ignore[attr-defined]
    SYNCHRONIZE = 0x00100000
    h = k32.OpenProcess(SYNCHRONIZE, False, pid)
    if not h:
        return                                       # 이미 끝남
    try:
        k32.WaitForSingleObject(h, int(timeout_s * 1000))
    finally:
        k32.CloseHandle(h)


def _retry(fn, tries: int = 20, delay: float = 0.5):
    """백신·탐색기가 잠깐 잡고 있는 파일 때문에 실패할 수 있어서 몇 번 다시."""
    for i in range(tries):
        try:
            return fn()
        except OSError:
            if i == tries - 1:
                raise
            time.sleep(delay)


def apply_update(src: Path, dst: Path) -> None:
    """
    src(새 버전 폴더) → dst(프로그램 폴더). 옛 파일은 *.old 로 옮겨 두었다가 성공하면 지우고, 실패하면 되돌림.
    프로필·설정은 %APPDATA% 에 있어서 건드리지 않음. dst 에 사용자가 따로 넣은 파일도 그대로 둠.
    """
    src, dst = Path(src).resolve(), Path(dst).resolve()
    if src == dst:
        raise ValueError("같은 폴더예요")
    if not (dst / EXE_NAME).exists():
        raise IOError(f"{dst} 에 {EXE_NAME} 이 없어요 — 프로그램 폴더가 맞는지 확인해 주세요")
    moved: list[tuple[Path, Path]] = []             # (원래, .old)
    copied: list[Path] = []
    try:
        for item in src.iterdir():
            cur = dst / item.name
            if cur.exists():
                old = dst / (item.name + ".old")
                if old.exists():
                    _retry(lambda o=old: shutil.rmtree(o) if o.is_dir() else o.unlink())
                _retry(lambda c=cur, o=old: os.replace(c, o))
                moved.append((cur, old))
            if item.is_dir():
                _retry(lambda i=item, c=cur: shutil.copytree(i, c))
            else:
                _retry(lambda i=item, c=cur: shutil.copy2(i, c))
            copied.append(cur)
    except Exception:
        for c in copied:                            # 되돌리기
            try:
                shutil.rmtree(c) if c.is_dir() else c.unlink()
            except OSError:
                pass
        for cur, old in reversed(moved):
            try:
                os.replace(old, cur)
            except OSError:
                pass
        raise
    for _cur, old in moved:
        try:
            shutil.rmtree(old) if old.is_dir() else old.unlink()
        except OSError:
            pass                                     # 다음 실행 때 cleanup() 이 지움


def run_apply_mode(argv: list[str]) -> int:
    """main.py: `DDALKKAK_EQ.exe --apply-update <프로그램 폴더> <PID>` (새 exe 가 임시 폴더에서 실행됨)."""
    log = paths.user_dir() / "update.log"
    try:
        target, pid = Path(argv[0]), int(argv[1])
        _wait_pid(pid)
        apply_update(install_dir(), target)
        flags = subprocess.DETACHED_PROCESS if os.name == "nt" else 0   # type: ignore[attr-defined]
        subprocess.Popen([str(target / EXE_NAME)], cwd=str(target), creationflags=flags, close_fds=True)  # noqa: S603
        log.write_text(f"ok {paths.APP_VERSION} → {target}\n", encoding="utf-8")
        return 0
    except Exception as e:  # noqa: BLE001
        msg = f"업데이트를 적용하지 못했어요: {type(e).__name__}: {e}"
        try:
            log.write_text(msg + "\n", encoding="utf-8")
        except OSError:
            pass
        if os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg + f"\n\n원래 버전은 그대로예요. 릴리스 페이지에서 직접 받아 주세요:\n{RELEASES_PAGE}",
                                             "딸깍EQ 업데이트", 0x10)   # type: ignore[attr-defined]
        return 1


def cleanup() -> None:
    """앱 시작 때: 지난 업데이트의 임시 폴더와 프로그램 폴더의 *.old 를 지움 (실패해도 조용히)."""
    tmp = Path(tempfile.gettempdir())
    for d in tmp.glob(TMP_PREFIX + "*"):
        if d.is_dir() and time.time() - d.stat().st_mtime > 60:
            shutil.rmtree(d, ignore_errors=True)
    if frozen():
        for old in install_dir().glob("*.old"):
            try:
                shutil.rmtree(old) if old.is_dir() else old.unlink()
            except OSError:
                pass


# ---------------- 설정 (자동 확인 · 건너뛴 버전) ----------------
def _settings_path() -> Path:
    return paths.user_dir() / "update.json"


def load_settings() -> dict:
    try:
        d = json.loads(_settings_path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(d: dict) -> None:
    try:
        _settings_path().write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
