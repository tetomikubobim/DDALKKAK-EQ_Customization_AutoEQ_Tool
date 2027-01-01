"""진단: 점검 항목 판단 · 보고서에서 이름과 키 빼기 (이 PC 의 엔진 · 인터넷은 안 건드림)."""
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(TMP / "cfg")
os.environ["XDG_CONFIG_HOME"] = str(TMP / "cfg")

from app.core import diagnose as D, engine_ctl as E, paths, secret_store, ui_prefs  # noqa: E402

A, B = "{aaaaaaaa-0000-0000-0000-000000000001}", "{bbbbbbbb-0000-0000-0000-000000000002}"
CFG = TMP / "data" / "config"
STATUS = TMP / "data" / "status"
CFG.mkdir(parents=True)
STATUS.mkdir()


class Fake(D.Probe):
    def __init__(self, **kw):
        self.devs = [E.Device(A, "DAC", "스피커", True, attached=True, backup=True), E.Device(B, "모니터", "HDMI")]
        self.info = E.EngineInfo(True, "C:\\x", str(CFG / "config.txt"), 1)
        self.kw = {"available": True, "outdated": False, "dll": True, "off": False, "load": None, "servers": {"알송": "", "LRCLIB": ""},
                   "ai": "", "wall": "running", "sound": {}, **kw}

    def devices(self): return self.devs, self.info
    def available(self): return self.kw["available"]
    def outdated(self): return self.kw["outdated"]
    def dll_there(self): return self.kw["dll"]
    def effects_off(self, guid): return self.kw["off"]
    def load(self, guid, info): return self.kw["load"]
    def lyrics_servers(self): return self.kw["servers"]
    def ai(self): return self.kw["ai"]
    def wallpaper_engine(self, folder): return self.kw["wall"]

    def listen(self, devices, seconds=0):
        return {d.id: {"peak": 0.0, "engine": None, "out": 0.0, "clips": 0, **self.kw["sound"].get(d.id, {})} for d in devices}


def got(p=None, **f) -> dict:
    return {c.title: c for c in D.run(D.Facts(**f), p or Fake())}


def write(chains="Preamp: -3 dB\n", messages="", age=0.0):
    (CFG / "chains.txt").write_text(chains, "utf-8")
    (STATUS / f"{A[1:-1]}_post-mix.txt").write_text("device=DAC\nsampleRate=48000\nchannels=2\nloaded=2026-12-18 00:10:20\nerrors=0\n" + messages, "utf-8")
    t = time.time() - age
    os.utime(CFG / "chains.txt", (t, t))


PLAY = {A: {"peak": 0.3, "engine": 0.3, "out": 0.3}}


def test_fine():
    write()
    r = got(Fake(sound=PLAY, load=E.LoadStatus(period_ms=10, avg_pct=12, max_ms=3)), ai="Gemini", lyrics=True, wallpaper="engine")
    assert [c.state for c in r.values()] == [D.OK] * 7 + [D.SKIP] + [D.OK] * 3, [c.line() for c in r.values()]
    assert D.summary(list(r.values())) == ("문제를 찾지 못했어요.", D.OK)


def test_engine():
    r = got(Fake(available=False))
    assert r["엔진"].state == D.BAD and not r["엔진"].fix
    p = Fake()
    p.info.installed = False
    r = got(p)
    assert r["엔진"].fix == "install" and "장치 연결" not in r, "엔진이 없으면 소리 쪽은 안 봄"
    assert got(Fake(dll=False))["엔진"].fix == "repair" and got(Fake(outdated=True))["엔진"].fix == "update"
    p = Fake()
    p.info.protected_dg = 0
    c = got(p)["엔진"]
    assert (c.state, c.fix) == (D.BAD, "repair") and "Equalizer APO" in c.text

    class Broken(Fake):
        def devices(self): raise OSError("막힘")
    r = got(Broken())
    assert "막힘" in r["엔진"].text and "가사" in r, "하나가 잘못돼도 나머지는 계속"


def test_devices():
    assert "오디오 향상" in got(Fake(off=True))["장치 연결"].text
    p = Fake()
    p.devs[0].attached = False
    c = got(p)["장치 연결"]
    assert (c.state, c.fix, c.arg) == (D.BAD, "connect", A) and "풀렸어요" in c.text
    p.devs[0].slots = {"SFX": "equalizerapo", "EFX": "equalizerapo"}
    c = got(p)["장치 연결"]
    assert (c.state, c.fix, c.arg) == (D.BAD, "connect", A) and "가져갔어요" in c.text and "Windows" not in c.text
    p = Fake()
    p.devs[0].default, p.devs[1].default = False, True
    c = got(p)["장치 연결"]
    assert (c.state, c.arg) == (D.WARN, B) and "기본 출력" in c.text
    p.devs[0].attached = p.devs[0].backup = False
    c = got(p)["장치 연결"]
    assert c.state == D.BAD and "연결한 장치가 없어요" in c.text


def test_config():
    write()
    assert got(enabled=False)["설정 적용"].fix == "enable"
    write("Convolution: \"없는 파일.wav\"\n")
    c = got()["설정 적용"]
    assert c.state == D.BAD and "없는 파일.wav" in c.text
    write(messages="error\tC:\\a\\chains.txt:3\tbad filter\nwarning\tC:\\a\\chains.txt:4\tignored\n")
    c = got()["설정 적용"]
    assert c.state == D.BAD and "chains.txt:3" in c.text and "bad filter" in c.text and "2개" in c.text
    write(messages="note\tC:\\a\\chains.txt:3 latency 5\n")
    assert got()["설정 적용"].state == D.OK, "참고 글은 문제가 아님"
    write()
    old = time.time() - 300
    os.utime(STATUS / f"{A[1:-1]}_post-mix.txt", (old, old))
    assert got(Fake(sound=PLAY))["설정 적용"].state == D.OK, "방금 바꿨으면 기다려 줌"
    os.utime(CFG / "chains.txt", (old + 200, old + 200))
    assert got(Fake(sound=PLAY))["설정 적용"].fix == "restart"
    assert got()["설정 적용"].state == D.OK, "소리가 안 나면 아직 안 읽는 게 정상"


def test_sound():
    write()
    assert got()["소리 길"].state == D.SKIP and got()["크기"].state == D.SKIP
    assert "ASIO" in got(playing=True)["소리 길"].how
    c = got(Fake(sound={A: {"peak": 0.2}}))["소리 길"]
    assert c.state == D.BAD and c.fix == "restart" and "독점" in c.how
    c = got(Fake(sound={B: {"peak": 0.2}}))["소리 길"]
    assert (c.state, c.fix, c.arg) == (D.WARN, "connect", B)
    silent = Fake(sound={A: {"peak": 0.0, "engine": 0.5, "out": 0.0}})
    c = got(silent, vsts=["Room"])["소리 길"]
    assert c.state == D.BAD and "Room" in c.text and "바이패스" in c.how, "엔진에 들어온 소리가 VST 에서 사라짐"
    assert got(silent)["소리 길"].state == D.WARN and got(Fake(sound=PLAY), vsts=["Room"])["소리 길"].state == D.OK
    c = got(Fake(sound={A: {"engine": 0.5, "out": 2.0}}))["크기"]
    assert c.state == D.WARN and "6.0 dB" in c.text
    assert "7번" in got(Fake(sound={A: {"engine": 0.5, "out": 0.5, "clips": 7}}))["크기"].text


def test_load_and_rest():
    write()
    ui_prefs.put("cpu_floor", False)
    c = got(Fake(load=E.LoadStatus(period_ms=10, avg_pct=50, total_over=3, stale=True)))["성능"]
    assert c.state == D.WARN and "마지막 재생 때" in c.text and "3번" in c.text and c.fix == "cpu_floor"
    ui_prefs.put("cpu_floor", True)
    assert not got(Fake(load=E.LoadStatus(period_ms=10, avg_pct=50)))["성능"].fix, "이미 켰으면 권하지 않음"
    assert got(stems={"state": "ready", "gpu": "RTX", "ms": 100.0})["스템EQ"].state == D.OK
    assert got(stems={"state": "ready", "late": True})["스템EQ"].state == D.WARN
    assert got(stems={"state": "error", "error": "x"})["스템EQ"].fix == "stems"
    assert got(Fake(servers={"알송": "x", "LRCLIB": ""}), lyrics=True)["가사"].state == D.WARN
    assert got(Fake(servers={"알송": "x", "LRCLIB": "y"}), lyrics=True)["가사"].state == D.BAD
    assert got(Fake(ai="키가 틀려요"), ai="Gemini")["AI"].fix == "ai"
    assert got(Fake(wall="stopped"), wallpaper="engine")["월페이퍼"].state == D.WARN and got(Fake(wall="none"), wallpaper="file")["월페이퍼"].state == D.OK


def test_plugin_crashes():
    """엔진이 막아 낸 VST 고장: 최근 7일 것만 · 이름 · 종류 · 보고서에도 (덤프는 안 넣음)."""
    write()
    d = STATUS / "crash"
    d.mkdir(exist_ok=True)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    (d / "crash.log").write_text("2020-01-01 00:00:00\tOld Plug\t0xC0000005\told.dll\t-\taudiodg.exe\n"
                                 f"{now}\tzSonic Upmixer\t0xC00000FD\tzSonic.vst3\tddk_1.dmp\taudiodg.exe\n", "utf-8")
    (d / "ddk_1.dmp").write_bytes(b"MDMP-secret-memory")
    c = got()["VST"]
    assert c.state == D.WARN and "1번" in c.text and "zSonic Upmixer" in c.text and "스택 넘침" in c.text and "Old Plug" not in c.text, c.line()
    p = Fake()
    t = D.joined(D.report(D.run(D.Facts(), p), "", p.info, p.devs))
    assert "엔진 VST crash.log" in t and "zSonic.vst3" in t and "MDMP-secret-memory" not in t
    (d / "crash.log").unlink()
    (d / "ddk_1.dmp").unlink()
    assert got()["VST"].state == D.OK


def test_mask():
    w = ["홍길동", "hong", "SECRETVALUE"]
    for raw, want in (("C:\\Users\\whoever x\\a.txt", "C:\\Users\\(이름)\\a.txt"), ("'C:\\\\Users\\\\kim\\\\b'", "'C:\\\\Users\\\\(이름)\\\\b'"),
                      ("c:/users/kim/b", "c:/users/(이름)/b"), ("D:\\홍길동음악\\a", "D:\\(이름)음악\\a"), ("Hong hongkong", "(이름) hongkong"),
                      ("Authorization: Bearer abc.def", "Authorization: Bearer (뺌)"), ("?key=AbC123&x=1", "?key=(뺌)&x=1"),
                      ("got AIzaSyA1234567890abc", "got (키 뺌)"), ("a.b@c.co.kr 로", "(이메일 뺌) 로"), ("철수의 AirPods Pro", "(이름)의 AirPods Pro"),
                      ("monkey: 3", "monkey: 3"), ("Preamp: -3 dB", "Preamp: -3 dB")):
        assert D.mask(raw, w) == want, (raw, D.mask(raw, w))
    assert "QUJD" not in D.mask('VSTPlugin: Library "a.vst3" ChunkData "QUJD"', [])


def test_report():
    secret_store._memory["llm.gemini"] = "my-private-api-key-value"
    ui_prefs.put("phone_link", {"id": "abcdef012345", "token": "tokentokentoken"})
    ui_prefs.put("ai", {"provider": "gemini", "models": {"gemini": "m1"}, "urls": {"gemini": "http://secret.host"}})
    write("Convolution: \"C:\\Users\\someone\\ir.wav\"\n# tokentokentoken\n")
    (CFG / "config.txt").write_text("Include: chains.txt\n", "utf-8")
    ud = paths.user_dir()
    (ud / "keys.json").write_text('{"llm.groq": "ENCRYPTED"}', "utf-8")
    (ud / "crash.log").write_text("x" * 40000 + "\nBoom my-private-api-key-value", "utf-8")
    p = Fake()
    fs = D.report(D.run(D.Facts(), p), "소리가 끊겨요", p.info, p.devs)
    t = D.joined(fs)
    for bad in ("my-private-api-key-value", "tokentokentoken", "abcdef012345", "ENCRYPTED", "someone", "secret.host", "phone_link"):
        assert bad not in t, bad
    for good in ("소리가 끊겨요", "Boom", "앞부분 생략", '"connected": true', "스피커 (DAC)"):
        assert good in t, good
    z = TMP / "r.zip"
    D.save_zip(z, fs)
    with zipfile.ZipFile(z) as f:
        assert f.namelist() == [n for n, _t in fs]
        assert f.read(fs[0][0]).decode("utf-8-sig").replace("\r\n", "\n") == fs[0][1], "미리 본 것과 똑같이"
    assert not list(TMP.glob("*.tmp"))


def test_without_settings():
    p = Fake()
    cs = [D.Check("크기", D.WARN, "x"), D.Check("엔진", D.BAD, "y"), D.Check("가사", D.OK, "z")]
    names = [n for n, _t in D.report(cs, "", p.info, p.devs, settings=False)]
    assert names == ["1_요약.txt", "2_장치.txt", "5_엔진상태.txt", "6_오류기록.txt"]
    assert D.headline(cs) == "문제 엔진 · 주의 크기"


def test_send():
    import base64
    import json
    import urllib.error
    from app.core import feedback as F
    keep = F.SEND_URL
    got_ = []

    def post(answer):
        def f(url, body):
            got_.append((url, json.loads(body)))
            if isinstance(answer, Exception):
                raise answer
            return answer
        return f

    def why(answer, data=b"PK") -> str:
        try:
            F.send(data, post=post(answer))
        except F.SendError as e:
            return str(e)
        raise AssertionError("보내짐")
    try:
        F.SEND_URL = ""
        assert not F.ready() and "접수 주소" in why(b"")
        for bad in ("http://script.google.com/x", "https://evil.com/script.google.com", "https://script.google.com.evil.com/x"):
            F.SEND_URL = bad
            assert not F.ready(), bad
        F.SEND_URL = "https://script.google.com/macros/s/x/exec"
        assert F.send(b"PKzip", " 끊겨요 ", "me@x.y", "주의 성능", post(b'{"ok": true, "id": "1218-ABC123"}')) == "1218-ABC123"
        b = got_[-1][1]
        assert (b["note"], b["contact"], b["headline"], base64.b64decode(b["zip"])) == ("끊겨요", "me@x.y", "주의 성능", b"PKzip")
        assert set(b) == {"v", "app", "note", "contact", "headline", "zip"}, "PC 를 알아볼 것은 안 보냄"
        assert "내일" in why(b'{"ok": false, "error": "busy"}') and "이상한 답" in why(b"<html>") and "이상한 답" in why(b"[]")
        assert "이미 갔을" in why(TimeoutError()) and "인터넷" in why(urllib.error.URLError("x")) and "이미 갔을" in why(urllib.error.URLError(TimeoutError()))
        n = len(got_)
        assert "너무 커요" in why(b"", b"x" * (F.MAX_BYTES + 1)) and len(got_) == n, "크면 아예 안 보냄"
        assert F.sent_today() == 0
        F.count_sent()
        F.count_sent()
        assert F.sent_today() == 2
        ui_prefs.put("feedback", {"day": "2000-01-01", "n": 5})
        assert F.sent_today() == 0, "다음 날이면 다시"
        try:
            F._Redirect().redirect_request(None, None, 302, "", {}, "https://evil.com/")
            raise AssertionError
        except F.SendError:
            pass
    finally:
        F.SEND_URL = keep


def test_script_matches():
    """앱이 만드는 파일 이름 · 크기 제한이 접수 스크립트와 맞는지."""
    import re
    from app.core import feedback as F
    gs = (ROOT / "tools" / "feedback" / "Code.gs").read_text("utf-8")
    p = Fake()
    rx = re.compile(r"^\d_[^/\\]{1,40}\.txt$")
    assert all(rx.match(n) for n, _t in D.report([], "", p.info, p.devs))
    assert f"MAX_ZIP = {F.MAX_BYTES};" in gs and all(f"error: '{k}'" in gs for k in F.ERRORS)


def test_fault_log():
    p = paths.fault_log()
    p.write_text("", "utf-8")
    assert paths.fault_log() == p and not (p.parent / "fault.prev.log").exists(), "빈 기록은 안 남김"
    p.write_text("죽은 자리", "utf-8")
    paths.fault_log()
    assert not p.exists() and (p.parent / "fault.prev.log").read_text("utf-8") == "죽은 자리"
    p.write_text("쓰는 중", "utf-8")
    if os.name == "nt":
        with open(p, "a", encoding="utf-8"):
            paths.fault_log()                  # 먼저 켜진 프로그램이 쓰는 중이면 그대로
            assert p.read_text("utf-8") == "쓰는 중"


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
            print("  ok", name)
    print(f"{n} passed")
