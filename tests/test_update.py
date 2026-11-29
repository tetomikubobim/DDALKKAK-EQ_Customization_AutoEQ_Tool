"""업데이트: 버전 비교 · 릴리스 고르기 · zip 검사 · 폴더 교체(되돌리기 포함) · 버튼 흐름 (네트워크 없이)."""
import os
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["APPDATA"] = tempfile.mkdtemp(prefix="ddalkkak_test_appdata_")   # 사용자 설정을 건드리지 않게

from app.core import update as upd, paths  # noqa: E402

EXE = upd.EXE_NAME


def test_versions():
    assert upd.parse_version("v1.2.3") == (1, 2, 3) and upd.parse_version("1.2") == (1, 2, 0)
    assert upd.parse_version("v2.0.1-beta") == (2, 0, 1) and upd.parse_version("latest") == ()
    assert upd.is_newer("v1.0.1", "1.0.0") and upd.is_newer("1.10.0", "1.9.9")
    assert not upd.is_newer("v1.0.0", "1.0.0") and not upd.is_newer("0.9", "1.0.0") and not upd.is_newer("", "1.0")


def _rel(**k):
    d = {"tag_name": "v9.1.0", "html_url": f"https://github.com/{upd.REPO}/releases/tag/v9.1.0", "body": "고친 것",
         "assets": [{"name": "notes.txt", "browser_download_url": upd.ASSET_PREFIX + "v9.1.0/notes.txt"},
                    {"name": "DDALKKAK_EQ_v9.1.0.zip", "size": 123,
                     "browser_download_url": upd.ASSET_PREFIX + "v9.1.0/DDALKKAK_EQ_v9.1.0.zip"}]}
    d.update(k)
    return lambda url: d


def test_latest_release():
    r = upd.latest_release(_rel())
    assert r.version == "9.1.0" and r.newer and r.asset_url.endswith(".zip") and r.asset_size == 123 and r.notes == "고친 것"
    # 다른 곳의 파일·페이지는 안 씀
    r = upd.latest_release(_rel(assets=[{"name": "x.zip", "browser_download_url": "https://evil.example/x.zip"}],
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


def _make_zip(path: Path, files: dict):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return path


def test_extract():
    t = Path(tempfile.mkdtemp())
    z = _make_zip(t / "a.zip", {f"DDALKKAK_EQ/{EXE}": "new", "DDALKKAK_EQ/_internal/a.dll": "x",
                                "DDALKKAK_EQ/읽어주세요.txt": "한글"})
    root = upd.extract(z, t / "out")
    assert root.name == "DDALKKAK_EQ" and (root / EXE).read_text() == "new" and (root / "읽어주세요.txt").exists()
    for bad in ({"../evil.txt": "x", f"D/{EXE}": "", "D/_internal/a": ""}, {"D/readme.txt": "no exe"}):
        try:
            upd.extract(_make_zip(t / "b.zip", bad), t / "out2")
            raise AssertionError(bad)
        except IOError:
            pass


def _install(d: Path, ver: str, extra=()):
    (d / "_internal").mkdir(parents=True)
    (d / EXE).write_text(ver)
    (d / "_internal" / f"{ver}.dll").write_text(ver)
    for f in extra:
        (d / f).write_text("user")
    return d


def test_apply_update():
    t = Path(tempfile.mkdtemp())
    dst = _install(t / "app", "old", extra=("내 메모.txt",))
    src = _install(t / "new" / "DDALKKAK_EQ", "new")
    (src / "LICENSE.txt").write_text("mit")
    upd.apply_update(src, dst)
    assert (dst / EXE).read_text() == "new" and (dst / "LICENSE.txt").exists()
    assert sorted(p.name for p in (dst / "_internal").iterdir()) == ["new.dll"], "_internal 은 통째로 바뀜"
    assert (dst / "내 메모.txt").read_text() == "user", "사용자 파일은 그대로"
    assert not list(dst.glob("*.old"))
    # 중간에 실패하면 원래대로
    dst2 = _install(t / "app2", "old")
    real = upd.shutil.copy2
    calls = {"n": 0}

    def flaky(a, b, *k, **kw):
        calls["n"] += 1
        raise OSError("디스크 꽉 참")
    upd.shutil.copy2 = flaky
    real_retry = upd._retry
    upd._retry = lambda fn, tries=1, delay=0: fn()
    try:
        upd.apply_update(src, dst2)
        raise AssertionError("실패해야 함")
    except OSError:
        pass
    finally:
        upd.shutil.copy2 = real
        upd._retry = real_retry
    assert (dst2 / EXE).read_text() == "old" and (dst2 / "_internal" / "old.dll").exists(), "되돌림"
    assert not list(dst2.glob("*.old")) and not (dst2 / "LICENSE.txt").exists()
    try:
        upd.apply_update(src, t / "empty")
        raise AssertionError("exe 없는 폴더는 거부")
    except IOError:
        pass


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
        rel = upd.Release("99.0.0", "v99.0.0", upd.RELEASES_PAGE, upd.ASSET_PREFIX + "v99.0.0/x.zip", "x.zip", 0, "새 기능")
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
