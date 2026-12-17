"""
업데이트: GitHub 릴리스에서 새 버전의 설치 파일(setup.exe)을 받아 지금 폴더에 조용히 설치.

1. 확인: GitHub API 의 최신 릴리스(초안·프리릴리스 제외) 태그를 지금 버전(paths.APP_VERSION)과 비교
2. 받기: 릴리스에 붙은 DDALKKAK_EQ_setup_v*.exe (이 저장소의 releases/download 주소만)를 임시 폴더로.
   크기와 GitHub 가 알려 주는 sha256 을 확인
3. 적용: 프로그램을 닫고 설치 파일을 /SILENT /UPDATE=1 로 실행 → 앱이 끝나길 기다렸다가 바꾸고 다시 켬 (installer/DDALKKAK_EQ.iss)

1.x 는 zip 을 받아 폴더를 바꾸는 방식이었음. 2.0 부터 릴리스에 zip 을 안 올리므로 1.x 는 릴리스 페이지를 열어 줌.
개발 중(파이썬으로 실행)에는 3 을 못 하므로 릴리스 페이지를 열어 줌.
"""
from __future__ import annotations

import hashlib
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
from dataclasses import dataclass
from pathlib import Path

from . import paths

REPO = "tetomikubobim/DDALKKAK-EQ_Customization_AutoEQ_Tool"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"
ASSET_PREFIX = f"https://github.com/{REPO}/releases/download/"
USER_AGENT = "DDALKKAK-EQ-updater"      # 일반 이름만 (사용자 정보 없음)
SETUP_NAME = re.compile(rf"^{paths.DATA_DIR_NAME}_setup_v[\w.\-]+\.exe$", re.I)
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
    asset_url: str | None   # 받을 설치 파일 (없으면 페이지만 열어 줌)
    asset_name: str = ""
    asset_size: int = 0
    notes: str = ""
    sha256: str = ""        # GitHub 가 알려 준 값 (없을 수 있음)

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
        if SETUP_NAME.match(name) and url.startswith(ASSET_PREFIX):
            algo, _, digest = str(a.get("digest") or "").partition(":")
            asset = (url, name, int(a.get("size") or 0), digest.lower() if algo == "sha256" else "")
            break
    page = str(d.get("html_url") or RELEASES_PAGE)
    if not page.startswith(f"https://github.com/{REPO}/"):
        page = RELEASES_PAGE
    return Release(".".join(str(x) for x in v), tag, page,
                   asset[0] if asset else None, asset[1] if asset else "", asset[2] if asset else 0,
                   str(d.get("body") or "").strip(), asset[3] if asset else "")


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


def check_setup(path: Path, rel: Release) -> Path:
    """받은 설치 파일이 릴리스에 올라온 그 파일인지. 아니면 지우고 오류."""
    path = Path(path)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        head = f.read(2)
        f.seek(0)
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    why = ("설치 파일이 아니에요" if head != b"MZ" else
           "크기가 달라요" if rel.asset_size and path.stat().st_size != rel.asset_size else
           "내용이 달라요" if rel.sha256 and h.hexdigest() != rel.sha256 else "")
    if why:
        path.unlink(missing_ok=True)
        raise IOError(f"받은 파일이 올바르지 않아요 ({why})")
    return path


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
        return False, f"프로그램 폴더에 쓸 수 없어요 ({d}) — 직접 받아 주세요"
    return True, ""


def new_workdir() -> Path:
    return Path(tempfile.mkdtemp(prefix=TMP_PREFIX))


def launch_setup(setup: Path, target: Path | None = None) -> None:
    """설치 파일을 조용히 실행 (앱이 끝나길 기다렸다 지금 폴더에 깔고 다시 켬). 부른 뒤 프로그램을 닫아야 함."""
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP   # type: ignore[attr-defined]
    subprocess.Popen([str(setup), "/SILENT", "/SP-", "/NORESTART", "/UPDATE=1", f"/DIR={target or install_dir()}"],   # noqa: S603
                     cwd=str(Path(setup).parent), creationflags=flags, close_fds=True, env=_clean_env())


def _clean_env() -> dict:
    """PyInstaller 가 넣은 환경 변수를 뺌 (새로 켜질 앱이 옛 폴더의 라이브러리를 찾지 않게)."""
    return {k: v for k, v in os.environ.items() if not k.startswith(("_PYI", "_MEI", "QT_PLUGIN", "QML2_"))}


def cleanup() -> None:
    """앱 시작 때: 지난 업데이트의 임시 폴더를 지움 (실패해도 조용히)."""
    tmp = Path(tempfile.gettempdir())
    for d in tmp.glob(TMP_PREFIX + "*"):
        if d.is_dir() and time.time() - d.stat().st_mtime > 60:
            shutil.rmtree(d, ignore_errors=True)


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
