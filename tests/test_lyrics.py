"""가사: 해석 · 곡 고르기 · 저장 · LLM 자리 · 재생 시계. 인터넷 · 실제 재생 정보는 안 씀."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core import lyrics as L, lyrics_llm as llm, now_playing as N  # noqa: E402
from app.core.lyrics_sources import Item, Line, Query, _tag, build_queries, clean_title, direct_queries, parse_lrc  # noqa: E402

LRC = "[00:01.00]夜に<br>[00:01.00]요루니<br>[00:01.00]밤에<br>[00:05.50]駆ける<br>[00:09]<br>[00:20.0]끝"


class Src:
    """정해 둔 가사만 주는 곳."""
    max_queries = 8

    def __init__(self, name, items, lyric=LRC, playtime=0, fail=False):
        self.name = self.label = name
        self.items, self.lyric, self.playtime, self.fail = items, lyric, playtime, fail
        self.asked = []

    def search(self, q, timeout=0):
        self.asked.append(q)
        if self.fail:
            raise OSError("끊김")
        return [Item(self.name, str(i), t, a) for i, (t, a) in enumerate(self.items)]

    def fetch(self, it, timeout=0):
        ly = self.lyric[int(it.id)] if isinstance(self.lyric, list) else self.lyric
        return Item(self.name, it.id, it.title, it.artist, "", self.playtime, ly)


def finder(*src):
    return L.Finder(L.Store(Path(tempfile.mkdtemp())), list(src))


def test_parse():
    x = parse_lrc(LRC)
    assert [(a.t, a.text, a.subs) for a in x] == [(1.0, "夜に", ["요루니", "밤에"]), (5.5, "駆ける", []), (9.0, "", []), (20.0, "끝", [])]
    assert parse_lrc("싱크 없음\n그냥 글") == [] and parse_lrc("[00:01.00]한 줄") == [] and parse_lrc("") == []
    assert [a.t for a in parse_lrc("[00:30.00][00:10.00]후렴\n[00:20.00]절")] == [10, 20, 30]
    assert _tag("<a><title><![CDATA[A &lt; B]]></title></a>", "title") == "A < B" and _tag("<a/>", "title") == ""


def test_queries():
    assert clean_title("Blueming (Official MV) [4K]") == "Blueming"
    assert build_queries("YOASOBI「アイドル」 Official Music Video", "Ayase / YOASOBI")[0] == Query("アイドル", "YOASOBI", "Ayase / YOASOBI")
    assert all("yoasobi" != q.title.lower() for q in build_queries("YOASOBI「アイドル」 Official Music Video", "Ayase / YOASOBI"))
    assert build_queries("夜に駆ける「Into the Night」", "YOASOBI")[0].title == "夜に駆ける"
    q = build_queries("IU(아이유) - Blueming MV", "1theK (원더케이)")
    assert q[0].title == "Blueming" and q[0].ref == "", "채널 이름은 가수로 안 씀"
    assert build_queries("Kiss", "IU - Topic")[0] == Query("Kiss", "IU", "IU")
    assert direct_queries("아이유 - 밤편지") == [Query("밤편지", "아이유"), Query("밤편지")] and direct_queries(" ") == []


def test_pick():
    a = Src("알송", [("밤편지", "다른 사람"), ("밤편지", "아이유")])
    f = finder(a)
    t = L.Track("밤편지", "아이유", app="Spotify.exe", duration=25)
    r = f.resolve(t)
    assert r.ok and r.artist == "아이유" and r.provider == "알송"
    n = len(a.asked)
    assert f.resolve(t).ok and len(a.asked) == n, "저장한 것을 씀"
    # 음악 앱이 알려 준 가수와 다르면 제목이 같아도 안 씀. 브라우저는 채널 이름일 수 있어서 씀
    other = [("밤편지", "전혀 다른 이")]
    assert not finder(Src("알송", other)).resolve(t).ok
    assert finder(Src("알송", other)).resolve(L.Track("밤편지", "아이유", app="Brave")).ok
    # 곡보다 훨씬 긴 가사 = 다른 버전 → 다음 곳에서
    r = finder(Src("알송", [("밤편지", "아이유")], "[00:01.00]가\n[09:00.00]나"), Src("LRCLIB", [("밤편지", "아이유")])).resolve(t)
    assert r.ok and r.provider == "LRCLIB"


def test_miss():
    a = Src("알송", [])
    f = finder(a)
    t = L.Track("없는 곡", "누구", app="x")
    assert f.resolve(t).reason == "none"
    n = len(a.asked)
    assert f.resolve(t).reason == "none" and len(a.asked) == n, "못 찾은 곡은 잠시 안 물음"
    b = Src("알송", [], fail=True)
    f = finder(b)
    assert f.resolve(t).reason == "error"
    b.fail, b.items = False, [("없는 곡", "누구")]
    assert f.resolve(t).ok, "연결 문제는 기억 안 함"


def test_store():
    f = finder(Src("알송", [("곡", "가수")]))
    t = L.Track("곡", "가수", duration=200)
    f.resolve(t)
    f.store.set_offset(t, 1.5)
    assert f.resolve(t).offset == 1.5
    assert f.store.get(L.Track("곡", "가수", duration=260)).offset == 0, "다른 버전에는 싱크 보정을 안 씀"
    f.store.put(t, L.Result(True, parse_lrc(LRC), "알송"))
    assert f.store.get(t).offset == 1.5, "같은 가사면 맞춘 싱크는 그대로"
    f.store.put(t, L.Result(True, [Line(1, "다른"), Line(2, "가사")], "알송", chosen=True))
    r = f.store.get(t)
    assert r.offset == 0 and r.chosen
    f.forget(t)
    assert f.store.get(t) is None
    f.store._file(t.key).write_text("{깨짐", "utf-8")
    assert f.store.get(t) is None


def test_candidates():
    f = finder(Src("알송", [("딴 곡", "딴 이"), ("곡", "가수")]), Src("LRCLIB", [], fail=True))
    items, err = f.candidates(L.Track("곡", "가수"))
    assert [(x.title, ok) for x, ok in items] == [("곡", True), ("딴 곡", False)] and len(err) == 1
    r = f.fetch(items[1][0])
    t = L.Track("곡", "가수")
    f.choose(t, r)
    assert f.resolve(t).chosen and f.resolve(t).title == "딴 곡"


def test_llm():
    lines = [Line(i, s) for i, s in enumerate(["hello there", "", "my old friend", "good night"])]
    assert not llm.available() and llm.needs_translation(lines) and not llm.needs_translation([Line(i, "안녕하세요") for i in range(4)])
    asked = []

    def ask(system, prompt, max_tokens, temperature):
        asked.append(prompt)
        if system == llm.FIX_SYSTEM:
            return '```json\n{"is_music": true, "candidates": [{"title": "진짜 곡", "artist": "가수"}]}\n```'
        return "[0] 안녕\n[2] 오랜 친구" if len(asked) == 1 else "[3] 잘 자"
    try:
        llm.connect(ask, "시험")
        assert llm.translate(lines, "곡", "가수") == ["안녕", "", "오랜 친구", "잘 자"] and len(asked) == 2, "빠진 줄만 다시"

        class Only(Src):
            def search(self, q, timeout=0):
                return super().search(q) if q.title == "진짜 곡" else []
        f = finder(Only("알송", [("진짜 곡", "가수")]))
        assert f.resolve(L.Track("지저분한 제목", "채널", app="Brave")).ok, "못 찾으면 검색어를 고쳐서 다시"
        # 화면 쪽: 가사 먼저, 번역은 다 되면
        f = finder(Src("알송", [("곡", "가수")], "[00:01.00]hello there\n[00:03.00]my old friend\n[00:05.00]good night"))
        llm.connect(lambda *a: "[0] 안녕\n[1] 친구\n[2] 잘 자")
        t = L.Track("곡", "가수")
        f.start(t)
        import time
        got, end = [], time.time() + 5
        while len(got) < 2 and time.time() < end:
            x = f.poll() or f.poll_translation()
            got += [x[1]] if x else []
            time.sleep(0.01)
        assert [[x.tr for x in r.lines] for r in got] == [["", "", ""], ["안녕", "친구", "잘 자"]]
        assert f.resolve(t).lines[0].tr == "안녕", "번역도 저장"
        llm.connect(lambda *a: '{"is_music": false}')
        assert finder(Src("알송", [])).resolve(t).reason == "not-music"
    finally:
        llm.connect(None)


def test_clock():
    def s(pos, at, dur=0.0, playing=True, title="곡"):
        return N.State("b", title, "", "", playing, pos, at, dur)
    c = N.Clock()
    c.fix(s(0, 100))
    assert c.fix(s(30, 130)).pos == 30
    assert abs(c.fix(s(0.2, 131)).pos - 31) < 0.01, "길이를 모르는 곳이 처음으로 튀면 이어 감"
    assert abs(c.fix(s(5.2, 136)).pos - 36) < 0.01
    assert c.fix(s(0, 137, title="다음 곡")).pos == 0
    c = N.Clock()
    c.fix(s(50, 100, 200))
    assert c.fix(s(0, 101, 200)).pos == 0, "길이를 아는 곳은 그대로 믿음"
    c = N.Clock()
    c.fix(s(0, 100))
    c.last_line = 40
    c.fix(s(39, 139))
    assert c.fix(s(0, 140)).pos == 0, "가사가 끝난 뒤는 진짜 반복"
    assert s(10, 100, 12).position(105) == 12 and s(10, 100, 0, False).position(105) == 10


def test_look():
    """키네틱 테마: AI 응답 읽기 · 저장 (가사를 다시 받아도 남음)."""
    ll = llm
    ls = [Line(1, "밤하늘의 별"), Line(3, "너를 부른다")]
    ll.connect(lambda s, p, n, t: '```json\n{"theme": "night", "words": ["별", "달", 3]}\n```' if "너를 부른다" in p else "")
    try:
        assert ll.pick_look(ls, "곡", "가수") == {"theme": "night", "words": ["별"]}
        for bad in ("", "{}", '{"theme": "없는 테마"}', "{깨짐"):
            ll.connect(lambda *a, bad=bad: bad)
            try:
                ll.pick_look(ls)
                raise AssertionError(bad)
            except ValueError:
                pass
    finally:
        ll.connect(None)
    s, tr = L.Store(tempfile.mkdtemp()), L.Track("곡", "가수")
    s.set_look(tr, {"theme": "neon"})
    assert s.look(tr) == {}, "가사가 없는 곡은 저장 안 함"
    s.put(tr, L.Result(True, ls))
    s.set_look(tr, {"theme": "neon", "words": ["별"], "ai": True})
    s.set_offset(tr, 1.5)
    s.put(tr, L.Result(True, ls))
    assert s.look(tr) == {"theme": "neon", "words": ["별"], "ai": True} and s.get(tr).offset == 1.5


if __name__ == "__main__":
    fns = [f for n, f in list(globals().items()) if n.startswith("test_") and callable(f)]
    for fn in fns:
        fn()
        print("ok", fn.__name__)
    print(len(fns), "passed")
