"""업데이트: 버전 비교 · 릴리스 고르기 · 받은 설치 파일 검사 · 설치 명령 · 버튼 흐름 (네트워크 없이)."""
import hashlib
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="ddalkkak_test_appdata_")   # 사용자 설정을 건드리지 않게

from app.core import update as upd, paths  # noqa: E402


def test_versions():
    assert upd.parse_version("v1.2.3") == (1, 2, 3) and upd.parse_version("1.2") == (1, 2, 0)
    assert upd.parse_version("v2.0.1-beta") == (2, 0, 1) and upd.parse_version("latest") == ()
    assert upd.is_newer("v1.0.1", "1.0.0") and upd.is_newer("1.10.0", "1.9.9")
    assert not upd.is_newer("v1.0.0", "1.0.0") and not upd.is_newer("0.9", "1.0.0") and not upd.is_newer("", "1.0")


def _rel(**k):
    d = {"tag_name": "v9.1.0", "html_url": f"https://github.com/{upd.REPO}/releases/tag/v9.1.0", "body": "고친 것",
         "assets": [{"name": "notes.txt", "browser_download_url": upd.ASSET_PREFIX + "v9.1.0/notes.txt"},
                    {"name": "DDALKKAK_EQ_v9.1.0.zip", "size": 5, "browser_download_url": upd.ASSET_PREFIX + "v9.1.0/DDALKKAK_EQ_v9.1.0.zip"},
                    {"name": "DDALKKAK_EQ_setup_v9.1.0.exe", "size": 123, "digest": "sha256:ABcd",
                     "browser_download_url": upd.ASSET_PREFIX + "v9.1.0/DDALKKAK_EQ_setup_v9.1.0.exe"}]}
    d.update(k)
    return lambda url: d


def test_latest_release():
    r = upd.latest_release(_rel())
    assert r.version == "9.1.0" and r.newer and r.asset_url.endswith("_setup_v9.1.0.exe") and r.asset_size == 123 and r.notes == "고친 것" and r.sha256 == "abcd"
    # 다른 곳의 파일·페이지는 안 씀
    r = upd.latest_release(_rel(assets=[{"name": "DDALKKAK_EQ_setup_v9.1.0.exe", "browser_download_url": "https://evil.example/x.exe"}],
                                html_url="https://evil.example/"))
    assert r.asset_url is None and r.page_url == upd.RELEASES_PAGE
    assert upd.latest_release(_rel(prerelease=True)) is None and upd.latest_release(_rel(tag_name="nightly")) is None
    import urllib.error

    def nf(url):
        raise urllib.error.HTTPError(url, 404, "nf", None, None)
    assert upd.latest_release(nf) is None, "릴리스가 아직 없음"
    try:
        upd.download("https://evil.example/x.zip", Path(tempfile.mkdtemp()) / "x.zip")
        raise AssertionError("다른 주소는 거부해야 함")
    except ValueError:
        pass


def test_check_setup():
    t = Path(tempfile.mkdtemp())
    data = b"MZ" + bytes(1000)
    ok = dict(asset_size=len(data), sha256=hashlib.sha256(data).hexdigest())
    f = t / "s.exe"

    def check(blob, **k):
        f.write_bytes(blob)
        return upd.check_setup(f, upd.Release("9.0.0", "v9.0.0", "", "", "s.exe", notes="", **{**ok, **k}))
    assert check(data) == f and check(data, sha256="", asset_size=0) == f
    for blob, k in ((data[:-1], {}), (b"MZ" + bytes([1]) * 1000, {}), (b"PK" + bytes(1000), dict(sha256=""))):
        try:
            check(blob, **k)
            raise AssertionError("거부해야 함")
        except IOError:
            assert not f.exists(), "이상한 파일은 지움"


def test_launch_setup():
    got = []
    real = upd.subprocess.Popen
    upd.subprocess.Popen = lambda args, **k: got.append((args, k))
    os.environ["_PYI_APPLICATION_HOME_DIR"] = "x"
    try:
        upd.launch_setup(Path("C:/t/s.exe"), Path("C:/내 폴더/app"))
    finally:
        upd.subprocess.Popen = real
        del os.environ["_PYI_APPLICATION_HOME_DIR"]
    args, k = got[0]
    assert "/SILENT" in args and "/UPDATE=1" in args and args[-1].startswith("/DIR=") and "내 폴더" in args[-1]
    assert "_PYI_APPLICATION_HOME_DIR" not in k["env"] and k["env"].get("PATH")
    iss = (ROOT / "installer" / "DDALKKAK_EQ.iss").read_text("utf-8-sig")
    main = (ROOT / "main.py").read_text("utf-8")
    assert "{param:UPDATE|0}" in iss and "DDALKKAK_EQ_instance_lock" in iss and "DDALKKAK_EQ_instance_lock" in main
    assert "--engine-updated" in iss and "--engine-updated" in main, "설치 파일이 엔진도 바꾸고 앱에 알림"
    assert upd.SETUP_NAME.match("DDALKKAK_EQ_setup_v2.0.0.exe") and not upd.SETUP_NAME.match("DDALKKAK_EQ_TEST_setup_v2.0.0.exe")


def test_button_flow():
    from tests import fakeqt
    fakeqt.install()
    from tests.fakeqt import QMessageBox as QMB, QPushButton, QWidget
    from app.ui.updater import UpdateController, IDLE_TEXT
    w = QWidget()
    btn = QPushButton("")
    c = UpdateController(w, btn)
    c.sync = True
    assert btn.text() == IDLE_TEXT
    real = upd.latest_release
    try:
        upd.latest_release = lambda: upd.Release(paths.APP_VERSION, "v" + paths.APP_VERSION, upd.RELEASES_PAGE, None)
        n = len(QMB.log)
        btn.click()
        assert QMB.log[n][0] == "info" and "최신" in QMB.log[n][1][1], QMB.log[n:]
        rel = upd.Release("99.0.0", "v99.0.0", upd.RELEASES_PAGE, upd.ASSET_PREFIX + "v99.0.0/x.exe", "x.exe", 0, "새 기능")
        upd.latest_release = lambda: rel
        opened = []
        c._open_page = lambda url: opened.append(url)
        n = len(QMB.log)
        btn.click()                                   # 개발용 실행 → 자동 교체 대신 릴리스 페이지
        assert QMB.log[n][0] == "question" and "자동으로 바꿀 수 없어요" in QMB.log[n][1][1], QMB.log[n:]
        assert opened == [upd.RELEASES_PAGE] and "99.0.0" in btn.text()
        # 시작할 때 확인: '아니요' → 그 버전은 다시 안 물음
        QMB.question = staticmethod(lambda *a: (QMB.log.append(("question", a[1:])), QMB.StandardButton.No)[1])
        n = len(QMB.log)
        c.check(manual=False)
        assert QMB.log[n][0] == "question" and "새 기능" in QMB.log[n][1][1]
        assert upd.load_settings().get("dismissed") == "99.0.0"
        n = len(QMB.log)
        c.check(manual=False)
        assert len(QMB.log) == n, "건너뛴 버전은 다시 안 물음"
        # 네트워크 실패: 수동이면 알림, 자동이면 조용히
        def boom():
            raise OSError("offline")
        upd.latest_release = boom
        n = len(QMB.log)
        c.check(manual=False)
        assert len(QMB.log) == n and btn.text() != "확인 중…"
        c.check(manual=True)
        assert QMB.log[n][0] == "warning"
        # 받기 → 검사 → 다시 시작 → 설치 파일 실행
        QMB.question = staticmethod(lambda *a: (QMB.log.append(("question", a[1:])), QMB.StandardButton.Yes)[1])
        upd.latest_release = lambda: rel
        keep = upd.can_self_update, upd.download, upd.launch_setup
        ran = []
        upd.can_self_update = lambda: (True, "")
        upd.download = lambda url, dest, **k: (dest.write_bytes(b"MZ123"), dest)[1]
        upd.launch_setup = lambda f: ran.append(f.read_bytes())
        w.close = lambda: c.apply_on_close()
        try:
            c.check(manual=True)
        finally:
            upd.can_self_update, upd.download, upd.launch_setup = keep
        assert ran == [b"MZ123"], QMB.log[-2:]
    finally:
        upd.latest_release = real
        QMB.question = staticmethod(lambda *a: (QMB.log.append(("question", a[1:])), QMB.StandardButton.Yes)[1])


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"OK   {name}")
            except Exception as e:  # noqa: BLE001
                fails += 1
                import traceback
                traceback.print_exc()
                print(f"FAIL {name}: {type(e).__name__}: {e}")
    print("모두 통과" if not fails else f"{fails}개 실패")
    sys.exit(1 if fails else 0)
