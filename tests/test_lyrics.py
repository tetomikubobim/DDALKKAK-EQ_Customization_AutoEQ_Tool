"""가사: 해석 · 곡 고르기 · 저장 · LLM 자리 · 재생 시계. 인터넷 · 실제 재생 정보는 안 씀."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core import lyrics as L, lyrics_llm as llm, lyrics_sync as S, now_playing as N  # noqa: E402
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


def test_fuller():
    """1절만 있는 가사 대신 끝까지 있는 것. 원래 일찍 끝나는 곡은 그대로."""
    def lrc(last, n=6, shift=0.0):
        return "\n".join(f"[00:{i * last / (n - 1) + shift:05.2f}]줄{round(i * last / (n - 1))}" for i in range(n))
    t = L.Track("곡", "가수", app="Spotify.exe", duration=60)
    same = [("곡", "가수")] * 5
    r = finder(Src("알송", same, [lrc(25), lrc(25), lrc(25), lrc(54), lrc(56)])).resolve(t)
    assert r.lines[-1].t == 56, "짧은 것뿐이면 더 받아 보고, 곡을 가장 많이 덮는 것"
    r = finder(Src("알송", same, [lrc(46), lrc(55), lrc(56), lrc(59), lrc(59)])).resolve(t)
    assert r.lines[-1].t == 59, "같은 곡 중 곡을 가장 많이 덮는 것 (끝 몇 줄 빠진 것 말고)"
    r = finder(Src("알송", same, [lrc(50)] + [lrc(59.5, shift=20)] * 4)).resolve(t)
    assert r.lines[-1].t == 50, "곡보다 늦게 끝나는 것은 끝까지 있는 것으로 안 침"
    b = Src("LRCLIB", [("곡", "가수")], lrc(55))
    assert finder(Src("알송", same[:1], [lrc(25)]), b).resolve(t).provider == "LRCLIB"
    b = Src("LRCLIB", [("곡", "가수")], lrc(30))
    assert finder(Src("알송", same[:1], [lrc(25)]), b).resolve(t).provider == "알송" and len(b.asked) == 1
    assert finder(Src("알송", same[:1], [lrc(25)]), Src("LRCLIB", [], fail=True)).resolve(t).ok
    # 예전에 저장한 1절짜리: 한 번만 다시 찾고, 맞춰 둔 싱크는 같은 줄에 맞춰 옮김
    import json

    def old(f, text, **kv):
        f.store.put(t, L.Result(True, parse_lrc(text), "알송", **kv))
        file = f.store._file(t.key)
        d = json.loads(file.read_text("utf-8"))
        del d["checked"]
        file.write_text(json.dumps(d), "utf-8")
    full = "".join(f"[00:{i * 5 + 2:02d}.00]줄{i * 5}\n" for i in range(11))
    a = Src("알송", same[:1], full)
    f = finder(a)
    old(f, lrc(25), offset=1.0)
    r = f.resolve(t)
    assert r.lines[-1].t == 52 and r.offset == 3.0 and f.resolve(t).offset == 3.0 and len(a.asked) == 1
    for kv, n in (({"chosen": True}, 0), ({}, 1)):
        a = Src("알송", same[:1], lrc(25))
        f = finder(a)
        old(f, lrc(25), **kv)
        assert f.resolve(t).lines[-1].t == 25 == f.resolve(t).lines[-1].t and len(a.asked) == n, kv
    a = Src("알송", same[:1], "[00:01.00]가\n[00:50.00]나")
    f = finder(a)
    old(f, lrc(25), offset=1.0)
    assert f.resolve(t).lines[-1].t == 25, "같은 줄이 없으면 싱크를 못 옮기니 그대로"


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
        # 일본 곡: 한국어 제목으로도 (알송만). 같은 제목의 다른 가수 곡은 안 씀
        ja = ('{"is_music": true, "lang": "%s", "candidates": [{"title": "夜に駆ける", "artist": "YOASOBI"}],'
              ' "korean": [{"title": "밤을 달리다", "artist": "요아소비"}]}')
        llm.connect(lambda *a: ja % "ja")

        class Ko(Src):
            korean = True

            def search(self, q, timeout=0):
                return super().search(q) if q.title == "밤을 달리다" else []
        t = L.Track("Yoru ni Kakeru", "YOASOBI", app="Brave")
        for name in ("요아소비", "YOASOBI"):
            r = finder(Ko("알송", [("밤을 달리다", "스피츠"), ("밤을 달리다", ""), ("밤을 달리다", name)])).resolve(t)
            assert r.ok and r.artist == name, r
        assert not finder(Ko("알송", [("밤을 달리다", "스피츠"), ("밤을 달리다", "")])).resolve(t).ok

        class NoKo(Ko):
            korean = False
        assert not finder(NoKo("LRCLIB", [("밤을 달리다", "요아소비")])).resolve(t).ok
        llm.connect(lambda *a: ja % "en")
        assert not finder(Ko("알송", [("밤을 달리다", "요아소비")])).resolve(t).ok, "일본 곡만"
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


def test_press_queue():
    """잇달아 누른 단추(폰 리모컨 등)가 사라지지 않고 누른 차례로 다 감."""
    import time
    got = []

    class App:
        def __getattr__(self, k):
            if not k.startswith("try_"):
                raise AttributeError(k)

            async def f(*a):
                got.append(k[4:-6])
            return f

    async def pick(_mgr):
        return App(), None

    async def cover(_props):
        return None
    w = N.Watcher()
    st = N.State("x", "곡", "", "", True, 1.0, time.monotonic(), 200.0, can_repeat=True, can_repeat_all=True, can_shuffle=True)
    w._pick, w._read, w._cover = pick, lambda *_a: st, cover
    for keys, want in ((("next", "next", "next"), ["skip_next"] * 3), (("shuffle=on", "repeat=one"), ["change_shuffle_active", "change_auto_repeat_mode"]),
                       (("shuffle=on", "shuffle=off"), ["change_shuffle_active"]), (("play", "next", "pause"), ["skip_next", "pause"])):
        got.clear()
        for k in keys:
            w.press(k)
        w.start()
        end = time.monotonic() + 5
        while len(got) < len(want) and time.monotonic() < end:
            time.sleep(0.02)
        time.sleep(0.15)
        assert got == want and not w._todo and not w.error, (keys, got, w.error)
        w.stop(2)
    w.press("next")
    w.stop()
    assert not w._todo, "멈추면 밀린 것도 버림"


def test_repeat():
    """한 곡 반복: 앱이 반복을 알면 앱의 것(끄면 전에 쓰던 방식으로), 모르면 끝나기 직전에 처음으로 — 그 곡에만."""
    import asyncio
    from types import SimpleNamespace as NS
    M = N.repeat_modes()
    assert M is not None, "winrt-Windows.Media 가 필요함"

    class App:
        def __init__(self, own, mode=None):
            self.own, self.mode = own, mode

        def get_playback_info(self):
            return NS(controls=NS(is_repeat_enabled=self.own), auto_repeat_mode=self.mode)

        async def try_change_auto_repeat_mode_async(self, m):
            self.mode = m
    w, a = N.Watcher(), App(True, M.LIST)
    s = N.State("b", "곡", "", "", True, 99.0, 100.0, 100.0, can_repeat=True)
    asyncio.run(w._repeat(a, s))
    assert a.mode == M.TRACK and not w.loop
    asyncio.run(w._repeat(a, N.replace(s, repeat=True)))
    assert a.mode == M.LIST, "끄면 전에 쓰던 전체 반복으로"
    b = App(False)
    asyncio.run(w._repeat(b, s))
    assert w.loop == s.id and b.mode is None
    assert abs(w.loop_wait(s, 100.4) - 0.25) < 1e-6 and w.loop_wait(s, 101.0) == 0.0
    assert w.loop_wait(N.replace(s, pos=50.0), 100.0) is None, "아직 멀었음"
    assert w.loop_wait(N.replace(s, playing=False), 100.4) is None and w.loop_wait(N.replace(s, title="다음"), 100.4) is None
    w._looped = 100.0
    assert w.loop_wait(s, 100.4) is None, "막 돌린 뒤"
    h = N.Watcher()                                          # 노래방: 끝나기 직전에 멈출 곡
    assert h.loop_wait(s, 100.4) is None
    h.hold = s.id
    assert abs(h.loop_wait(s, 100.4) - 0.25) < 1e-6
    asyncio.run(w._repeat(b, N.replace(s, repeat=True)))
    assert not w.loop
    # 정한 값으로 (폰 리모컨): 앱이 알면 앱의 것, 모르면 한 곡 반복만 우리가
    a.shuf = b.shuf = None

    def shuffled(x):
        async def f(on):
            x.shuf = on
        return f
    a.try_change_shuffle_active_async, b.try_change_shuffle_active_async = shuffled(a), shuffled(b)
    own = N.replace(s, can_repeat_all=True, can_shuffle=True)
    for to, mode in (("all", M.LIST), ("one", M.TRACK), ("off", M.NONE)):
        asyncio.run(w._choose(a, own, "repeat", to))
        assert a.mode == mode and not w.loop
    asyncio.run(w._choose(a, own, "shuffle", "on"))
    asyncio.run(w._choose(b, s, "shuffle", "on"))
    assert a.shuf is True and b.shuf is None
    asyncio.run(w._choose(b, s, "repeat", "one"))
    assert w.loop == s.id
    asyncio.run(w._choose(b, s, "repeat", "all"))
    assert not w.loop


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


def test_sync():
    """자동 싱크: 누가 맞췄는지 저장 · 다른 가사와 비교 · 보컬로 맞추기 · 비교 일 (인터넷은 안 씀)."""
    import random, time
    f = finder(Src("알송", [("곡", "가수")]))
    t = L.Track("곡", "가수", duration=200)
    f.resolve(t)
    assert f.store.offset_by(t) == "" and not f.store.sync_checked(t)
    f.store.set_offset(t, 0.8, by="auto")
    f.store.set_sync_checked(t)
    assert f.store.offset_by(t) == "auto" and f.store.get(t).offset == 0.8
    f.store.put(t, L.Result(True, parse_lrc(LRC), "알송"))
    assert f.store.offset_by(t) == "auto" and f.store.sync_checked(t), "같은 가사를 다시 받아도(번역 등) 그대로"
    f.store.put(t, L.Result(True, [Line(1, "다른"), Line(2, "가사")], "알송"))
    assert not f.store.sync_checked(t), "가사가 바뀌면 다시 비교"
    f.store.set_offset(t, 1.0)
    assert f.store.offset_by(t) == "user"
    d = f.store.read(t.key)
    d.pop("offset_by")
    f.store._write(t.key, d)
    assert f.store.offset_by(t) == "user", "예전에 저장한 값은 사용자가 맞춘 것"

    words = ["가", "나", "다", "라", "마", "바", "사", "아", "자", "차", "카", "타"]
    at = [5.0]
    for g in (3.1, 2.4, 3.8, 2.9, 4.4, 2.2, 3.5, 2.7, 3.9, 2.5, 3.3):          # 실제 곡처럼 줄 간격이 들쭉날쭉
        at.append(at[-1] + g)
    mine = [Line(round(a, 2), f"{w}{w}줄 {i % 6}") for i, (a, w) in enumerate(zip(at, words))]

    def moved(d, jitter=0.0, drop=0):
        return [Line(x.t - d + random.uniform(-jitter, jitter), x.text) for x in mine[drop:]]
    random.seed(1)
    assert abs(S.shift(mine, moved(0.8, 0.1)) - 0.8) < 0.1
    assert S.shift(mine, [Line(x.t - (0.8 if i < 6 else 3.0), x.text) for i, x in enumerate(mine)]) is None, "들쭉날쭉 = 다른 판"
    assert S.shift(mine, moved(0.8)[:4]) is None, "맞는 줄이 적으면 모름"
    assert S.shift(mine, moved(30)) is None, "너무 크게 다르면 다른 버전"
    ups = [(moved(0.8, 0.05), 200), (moved(0.9, 0.05), 201), (moved(0.7, 0.05), 0), (moved(3.0), 200)]
    off, votes, n = S.consensus(mine, ups, 200)
    assert off == 0.8 and votes == 3 and n == 4, (off, votes, n)
    assert S.consensus(mine, [ups[0]] * 3, 200)[0] is None, "베낀 것은 하나로"
    assert S.consensus(mine, [(moved(0.8), 260), ups[0]], 200)[0] is None, "곡 길이가 다른 것은 뺌"
    assert S.consensus(mine, ups[:2], 200)[0] == 0.8, "서로 다른 둘이 같으면 믿음"
    assert S.consensus(mine, ups[:1] + [(moved(-1.0), 0)], 200)[0] is None, "둘이 다르면 모름"
    assert S.consensus(mine, [(moved(0.1, 0.02), 0), (moved(0.0), 0), (moved(-0.1, 0.02), 0)], 200)[0] == 0.0, "작은 차이는 안 고침"
    assert S.consensus(mine, ups[:2] + [(moved(-1.0), 0), (moved(-1.0, 0.05), 0)], 200)[0] is None, "반반이면 모름"

    def heard(off, noise=1.5, gap=None):
        """가사보다 off 초 일찍 부르는 보컬: 줄마다 1.8초 부르고 쉼."""
        out = []
        for k in range(int(45 / 0.05)):
            h = 3 + k * 0.05
            if gap and gap[0] <= h < gap[1]:
                continue
            on = any(0 <= h - (x.t - off) < 1.8 for x in mine)
            out.append((h, (-20 if on else -45) + random.uniform(-noise, noise)))
        return out
    v = S.vocal_offset(mine, heard(0.6))
    assert v[0] is not None and abs(v[0] - 0.6) <= 0.1 and v[1] >= 11, v
    assert abs(S.vocal_offset(mine, heard(-1.2))[0] + 1.2) <= 0.1
    assert abs(S.vocal_offset(mine, heard(0.6, gap=(20, 26)))[0] - 0.6) <= 0.1, "넘긴 곳은 빼고"
    assert S.vocal_offset(mine, [(h, -30 + random.uniform(-2, 2)) for h, _ in heard(0)])[0] is None, "보컬이 없으면 모름"
    assert S.vocal_offset(mine, heard(0.6)[:200])[0] is None, "줄이 적으면 모름"
    even = [Line(5 + 3.1 * i, x.text) for i, x in enumerate(mine)]
    mine, keep = even, mine
    assert S.vocal_offset(even, heard(0.6))[0] is None, "줄 간격이 똑같으면 한 줄 밀린 것과 헷갈림 → 모름"
    mine = keep

    # 비교 일: 다른 업로드 셋이 0.8초 일찍 → 0.8
    lrc = lambda d: "<br>".join(f"[{int((x.t - d) // 60):02d}:{(x.t - d) % 60:05.2f}]{x.text}" for x in mine)
    src = Src("알송", [("곡", "가수")] * 4, lyric=[lrc(0), lrc(0.8), lrc(0.85), lrc(0.75)])
    f = finder(src)
    t = L.Track("곡", "가수")
    r = f.resolve(t)
    f.check_sync(t, r)
    for _ in range(100):
        got = f.poll_sync()
        if got:
            break
        time.sleep(0.05)
    assert got is not None and got[0] is t and got[1:] == (0.8, 3, 3), got


if __name__ == "__main__":
    fns = [f for n, f in list(globals().items()) if n.startswith("test_") and callable(f)]
    for fn in fns:
        fn()
        print("ok", fn.__name__)
    print(len(fns), "passed")
