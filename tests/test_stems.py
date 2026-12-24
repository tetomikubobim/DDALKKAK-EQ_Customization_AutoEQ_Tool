"""스템별 EQ: 설정 줄 · 모델 받기 · 분리 프로그램 돌보기 (화면 · GPU 없이)."""
import hashlib
import io
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(TMP / "cfg")
os.environ["XDG_CONFIG_HOME"] = str(TMP / "cfg")

import numpy as np  # noqa: E402

from app.core import chains, engine_ctl, stems  # noqa: E402


def _d(**kw) -> dict:
    d = stems.default()
    d["on"] = True
    for k, v in kw.items():
        d[k].update(v)
    return d


def test_lines():
    assert stems.lines({}) == [] and stems.lines(stems.default()) == [], "꺼져 있으면 아무 줄도 없음"
    assert stems.lines(_d()) == ["StemSplit: Delay 600 Auto"], "안 건드리면 나누기만 (원음 그대로)"
    f = [chains.new_filter(fc=3000, gain=4), chains.new_filter(fc=100, gain=0), {**chains.new_filter(fc=50, gain=3), "on": False}]
    ls = stems.lines(_d(vocals={"gain": -6.0, "filters": f}, drums={"mute": True}))
    assert ls[1] == "Copy: L=L+-1*VOCL+-1*DRUML R=R+-1*VOCR+-1*DRUMR"
    assert ls[2:5] == ["Channel: VOCL VOCR", "Preamp: -6.00 dB", "Filter: ON PK Fc 3000 Hz Gain 4 dB Q 1"], ls
    assert ls[5:] == ["Channel: all", "Copy: L=L+VOCL R=R+VOCR"], ls
    ls = stems.lines(_d(vocals={"solo": True}))
    assert ls[1].count("VOC") == 0 and ls[1].count("-1*") == 6 and ls[-1] == "Channel: all", "이것만 = 나머지 셋을 뺌"
    ls = stems.lines(_d(vocals={"solo": True, "use": False}, drums={"mute": True, "use": False}, bass={"gain": 3.0}))
    assert ls[1] == "Copy: L=L+-1*BASSL R=R+-1*BASSR", "꺼 둔 갈래는 설정이 모두 빠지고 원래 소리"
    six = {**_d(guitar={"gain": 2.0}, piano={"mute": True}), "auto": False, "delay": 1000}
    assert stems.lines(six) == ["StemSplit: Delay 1000"], "네 갈래에서는 기타 · 피아노 설정이 안 걸림"
    ls = stems.lines({**six, "six": True})
    assert ls[1] == "Copy: L=L+-1*GTRL+-1*PNOL R=R+-1*GTRR+-1*PNOR" and ls[-1] == "Copy: L=L+GTRL R=R+GTRR", ls
    assert stems.KEYS[-2:] == ("drums", "piano") and stems.boost_db(six) == 0.0 and stems.boost_db({**six, "six": True}) == 2.0
    assert stems.boost_db(_d(bass={"gain": 5.0})) == 5.0 and stems.boost_db(_d(bass={"gain": 5.0, "mute": True})) == 0.0


def test_clean():
    bad = {"on": 1, "delay": "x", "vocals": {"gain": float("nan"), "filters": [1, {"type": "PK"}]}, "bass": {"gain": 99}, "drums": 3}
    d = stems.clean(bad)
    assert d["on"] is True and d["delay"] == 600 and d["vocals"]["gain"] == 0 and d["vocals"]["filters"] == [{"type": "PK"}]
    assert d["bass"]["gain"] == stems.GAIN_RANGE[1] and d["drums"] == stems.default()["drums"]
    assert stems.is_default({}) and not stems.is_default(d)
    assert d["auto"] and not stems.clean({"delay": 1500})["auto"] and stems.clean({"delay": 1500, "auto": True})["auto"], "예전에 직접 고른 길이는 그대로"


def test_setup():
    s = chains.Setup()
    m = s.main_chain()
    m.stems = _d(vocals={"gain": 3.0})
    m.blocks.append(chains.Block.new("peq", filters=[chains.new_filter(fc=1000, gain=-2)]))
    s.chains.append(chains.Chain("{AB-1}", "헤드폰", True, [], _d(drums={"mute": True})))
    s.preamp_db = -1.0
    text, _ = chains.build_text(s, TMP)
    pos = [text.index(x) for x in ("Device: all\nChannel: all\nStemSplit", "Device: {AB-1}\nChannel: all\nStemSplit", "# master preamp",
                                   "Gain -2 dB")]
    assert pos == sorted(pos), "스템은 늘 맨 앞, 장치 것이 '모든 장치' 것 다음"
    r = chains.Setup.from_json(s.to_json())
    assert r == s and r.chains[1].used(), "저장했다 읽어도 같음"
    assert chains.Setup.from_json(json.dumps({"chains": [{"device": ""}]})).chains[0].stems == {}, "예전 파일"
    assert s.stems_for(s.chains[1]) is s.chains[1].stems and s.stems_for(None) is m.stems
    s.chains[1].stems["on"] = False
    assert s.stems_for(s.chains[1]) is m.stems
    assert chains.auto_preamp_db(s, TMP) == -3.0, "스템을 키운 만큼"
    assert chains.chain_response(s, m, np.array([100.0, 1000.0]), TMP).skipped == [chains.STEMS_SKIP]
    m.enabled = False
    assert "StemSplit" not in chains.build_text(s, TMP)[0]


def test_engine_reads_lines():
    exe = engine_ctl.check_exe()
    if exe is None:
        return
    from app.core import apo_response as ar
    from app.core.fr import GRID
    f = TMP / "c.txt"
    f.write_text("\n".join(stems.lines(_d(vocals={"gain": 6.0}, other={"mute": True}))), "utf-8")
    db, msg = ar.engine_response(f, GRID, "", 2)
    assert db is not None and float(np.abs(db["L"]).max()) < 1e-6, (msg, "나눈 소리가 없을 때는 원음 그대로")


def test_auto_delay():
    a, st = stems.AutoDelay(), {"missed": 0, "flag": 1, "delay": 600.0}

    def step(now, missed, want=600, **kw):
        return a.push("x", {**st, "missed": missed, **kw}, want, now)
    assert step(0, 0) == 600 and step(2, 5000) == 600, "막 켠 뒤 몇 초는 안 셈"
    assert step(20, 9000) == 600 and step(21, 12000) == 600, "한 번(이어진 것)은 봐줌"
    assert step(60, 12000) == 600 and step(90, 15000) == 1000, "2분 안에 두 번이면 한 단계 길게"
    assert step(95, 18000, 1000) == 1000 and step(99, 20000, 1000) == 1000 and step(110, 22000, 1000) == 1000, "엔진이 아직 안 바꿈"
    assert step(120, 22000, 1000, delay=1000.0) == 1000, "바뀌면 처음부터 다시"
    assert step(300, 23000, 1000, delay=1000.0) == 1000 and step(500, 24000, 1000, delay=1000.0) == 1000, "드문드문은 그대로"
    b = stems.AutoDelay()
    for t in range(0, 200, 5):
        assert b.push("x", {"missed": t, "flag": 1, "delay": 2000.0}, 2000, t) == 2000, "가장 긴 것에서 멈춤"


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_download():
    data = os.urandom(700_000)
    sha = hashlib.sha256(data).hexdigest()
    keep = stems.MODELS[True]
    stems.MODELS[True] = stems.Model("u", len(data), sha, "w.th", keep.graph)
    try:
        assert not stems.model_ready(True)
        for got in (b"y" + data[1:], data[:-5], data + b"x" * 600_000):
            bad = stems.Download(True, lambda u, got=got: _Resp(got))
            try:
                bad.run()
                raise AssertionError("받은 파일이 다르면 안 씀")
            except OSError:
                pass
            assert not stems.model_ready(True) and not list(stems.model_dir().glob("*.part"))
        c = stems.Download(True, lambda u: _Resp(data))
        c.cancelled = True
        assert c.run() is False and not stems.model_ready(True)
        d = stems.Download(True, lambda u: _Resp(data))
        assert d.run() is True and d.got == len(data) and stems.model_ready(True) and not stems.model_ready(False)
    finally:
        stems.MODELS[True] = keep
    for six in (False, True):
        g = stems.place_graph(six) / stems.MODELS[six].graph
        g.write_bytes(b"old")
        stems.place_graph(six)
        assert g.stat().st_size > 1_000_000, "앱이 바뀌면 계산 구조도 다시"
    stems.delete_model()
    assert not stems.model_dir().exists()


FAKE = r'''
import sys, time
mode = sys.argv[1]
def p(s): sys.stdout.buffer.write((s + "\n").encode("utf-8")); sys.stdout.flush()
p("gpu\t그래픽 카드\t12000"); p("loading")
if mode == "slow": p("slow\t2000"); sys.exit(1)
if mode == "err": p("error\t메모리 부족"); sys.exit(1)
p("ready\t90.5")
if mode == "crash": sys.exit(3)
p("stat\tab-1\t95\t120\t255\t180\t7\t1\t600")
for line in sys.stdin:
    if line.startswith("devices"): p("stat\t" + line.split()[1] + "\t95\t120\t255\t180\t0\t1")
open(sys.argv[2], "w").close()
'''


def _wait(ok, t=10.0):
    end = time.time() + t
    while time.time() < end:
        if ok():
            return True
        time.sleep(0.02)
    return False


def test_helper():
    fake = TMP / "fake.py"
    fake.write_text(FAKE, "utf-8")
    gone = TMP / "gone"

    def make(mode):
        return stems.Helper(lambda _f: [sys.executable, str(fake), mode, str(gone)])
    h = make("ok")
    h.update(False)
    assert h.state == "off" and not h.running()
    h.update(True, ["{AB-1}"])
    assert h.state == "loading" and _wait(lambda: h.stats)
    assert h.state == "ready" and h.gpu == "그래픽 카드" and h.stats["ab-1"]["missed"] == 7 and h.playing() and h.playing("{AB-1}")
    assert h.stats["ab-1"]["delay"] == 600 and len(h.live()) == 1
    assert not h.playing("{zz}")
    h.update(True, ["{AB-1}", "{CD-2}"])                      # 장치가 바뀌면 다시 켜지 않고 알림
    assert _wait(lambda: "ab-1,cd-2" in h.stats), h.stats
    h.update(False)
    assert h.state == "off" and _wait(gone.exists), "표준 입력을 닫으면 스스로 끝남"
    for mode, state in (("slow", "slow"), ("err", "error")):
        h = make(mode)
        h.update(True, [])
        assert _wait(lambda: h.state == state and not h.running()), h.state
        h.update(True, [])
        assert h.state == state and not h.running(), "안 되는 것은 다시 안 켬"
        h.retry()
        h.update(True, [])
        assert h.state == "loading"
        h.stop()
    h = make("crash")
    h.RETRY = (0.0, 0.0)
    n = [0]
    start = h._start
    h._start = lambda ids: (n.__setitem__(0, n[0] + 1), start(ids))
    assert _wait(lambda: (h.update(True, []), time.sleep(0.05), h.state == "error")[-1]), h.state
    assert n[0] == 3 and h.error, "몇 번 다시 켜 보고 그만"



def test_vocal_levels():
    """DdkStem 의 voc 줄: 보컬 크기를 들리는 때와 함께 모음 (가사 자동 싱크용)."""
    import time
    h = stems.Helper(command=lambda folder: ["없음"])
    a = time.monotonic()
    h._line(["voc", "dev", "500", "50", "-200 -315 -1200"])
    h._line(["voc", "dev", "x", "50", "1"])                 # 깨진 줄은 무시
    v = list(h.vocal)
    assert [d for _t, d in v] == [-20.0, -31.5, -120.0]
    assert a + 0.5 <= v[0][0] <= time.monotonic() + 0.5 and abs(v[1][0] - v[0][0] - 0.05) < 1e-9


def test_songs():
    """곡별 기억: 그 곡의 값 ↔ 원래 값, 저장, 켜짐 · 지연은 안 건드림, 다른 장치로 보낼 때는 원래 값."""
    from app.core import chains
    p = Path(tempfile.mkdtemp()) / "songs.json"
    st = stems.SongStore(p)
    c = chains.Chain("{a}", "A", stems={**stems.default(), "on": True, "delay": 1000, "auto": False})
    song = stems.default()
    song["vocals"]["gain"] = 4.0
    song["bass"]["filters"] = [chains.new_filter(fc=80, gain=3)]
    assert st.put("k", "노래", "가수", song) and not st.put("k", "", "", song)
    song["bass"]["filters"][0]["gain"] = 9
    assert st.songs["k"]["stems"]["bass"]["filters"][0]["gain"] == 3, "사본"
    stems.enter_song(c, "k", st.songs["k"])
    assert c.stems["vocals"]["gain"] == 4 and c.stems["on"] and c.stems["delay"] == 1000 and not c.stems["auto"] and c.song == "k"
    assert "Preamp: 4.00 dB" in stems.lines(c.stems) and stems.own(c)["vocals"]["gain"] == 0
    c.stems["bass"]["filters"][0]["gain"] = 7
    assert st.songs["k"]["stems"]["bass"]["filters"][0]["gain"] == 3
    c.stems["on"] = False
    back = chains.Setup.from_json(chains.Setup(chains=[chains.Chain(), c]).to_json()).chain_for("{a}")
    assert back.song == "k" and back.stems["vocals"]["gain"] == 4
    stems.enter_song(back, "k2", {"stems": None})                     # 곡 → 곡: 원래 값은 그대로 기억
    assert back.stems["vocals"]["gain"] == 0 and back.song_base == stems.values(None)
    stems.leave_song(c)
    assert c.song == "" and c.song_base == {} and c.stems["vocals"]["gain"] == 0 and not c.stems["on"] and c.stems["bass"]["filters"] == []
    again = stems.SongStore(p)
    assert again.songs == st.songs and again.songs["k"]["title"] == "노래"
    again.remove("k")
    assert stems.SongStore(p).songs == {}
    p.write_text('["x"]', "utf-8")
    assert stems.SongStore(p).songs == {}


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("passed")
