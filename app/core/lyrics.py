"""
지금 곡의 싱크 가사 찾기 · 저장: 저장해 둔 것 → 알송 → LRCLIB → (LLM 이 있으면 검색어를 고쳐서 다시). Project Miku 에서 옮김.

저장: %APPDATA%/DDALKKAK_EQ/lyrics/<곡 해시>.json — 가사 · 곡별 싱크 보정 · LLM 번역 · 직접 고른 것인지 · 키네틱 테마(look).
Finder 는 화면을 모름: 일은 백그라운드 스레드가 하고, 화면 쪽이 poll() 로 결과를 가져감.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from . import lyrics_llm as llm, paths
from .lyrics_sources import Alsong, Item, Line, Lrclib, Query, build_queries, direct_queries, parse_lrc

BROWSER_RE = re.compile(r"chrome|msedge|edge|firefox|brave|opera|vivaldi|whale|browser|iexplore|safari", re.I)
TR_RETRY_S = 600                 # 번역이 안 된 곡을 알아서 다시 묻기 전 쉬는 시간
NOT_FOUND_TTL_S = 300            # 못 찾은 곡을 다시 찾기 전 쉬는 시간
MAX_DETAIL = 3                   # 후보 중 본문까지 받아 볼 개수
MAX_OFFSET = 30.0
MAX_CANDIDATES = 40


@dataclass(frozen=True)
class Track:
    title: str
    artist: str = ""
    album: str = ""
    app: str = ""
    duration: float = 0.0        # 초, 0 = 모름

    @property
    def key(self) -> str:
        return "\x1f".join(re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s).lower()).strip() for s in (self.title, self.artist))

    @property
    def id(self) -> str:
        return f"{self.app}|{self.title}|{self.artist}"


@dataclass
class Result:
    ok: bool
    lines: list[Line] = field(default_factory=list)
    provider: str = ""
    title: str = ""
    artist: str = ""
    item_id: str = ""
    offset: float = 0.0
    chosen: bool = False
    reason: str = ""             # 못 찾았을 때: none · error · not-music


# ---------------- 얼마나 같은 곡인지 ----------------
def norm(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", str(s or "")).lower() if unicodedata.category(c)[0] not in "PSZC")


def dice(a: str, b: str) -> float:
    if a == b:
        return 1.0 if a else 0.0
    if len(a) < 2 or len(b) < 2:
        return 0.0
    left = [a[i:i + 2] for i in range(len(a) - 1)]
    right = [b[i:i + 2] for i in range(len(b) - 1)]
    n = 0
    for g in left:
        if g in right:
            right.remove(g)
            n += 1
    return 2 * n / (len(a) + len(b) - 2)


def score(it: Item, q: Query, strict: bool = False) -> tuple[float, bool]:
    """(점수, 써도 되는지). strict: 가수를 아는데 다르면 제목이 똑같아도 안 씀 (음악 앱이 알려 준 가수는 믿음)."""
    it_t, q_t = norm(it.title), norm(q.title)
    it_a, q_a = norm(it.artist), norm(q.artist or q.ref)
    exact = bool(it_t) and it_t == q_t
    title = 0.0
    if exact:
        title = 50
    elif it_t and q_t and (it_t in q_t or q_t in it_t) and min(len(it_t), len(q_t)) >= 2:
        title = 25
    elif dice(it_t, q_t) >= 0.7:
        title = 20 * dice(it_t, q_t)
    artist = 0.0
    if q_a and it_a:
        if q_a == it_a:
            artist = 30
        elif q_a in it_a or it_a in q_a:
            artist = 15
        elif dice(it_a, q_a) >= 0.5:
            artist = 10 * dice(it_a, q_a)
    mismatch = bool(q_a and it_a) and artist == 0
    return title + artist - (10 if mismatch else 0), title > 0 and (not mismatch or (exact and not strict))


# ---------------- 저장 ----------------
class Store:
    def __init__(self, folder: Path | None = None):
        self.dir = Path(folder) if folder else paths.user_dir() / "lyrics"

    def _file(self, key: str) -> Path:
        return self.dir / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".json")

    def read(self, key: str) -> dict | None:
        try:
            d = json.loads(self._file(key).read_text("utf-8"))
            return d if isinstance(d, dict) and d.get("lines") else None
        except (OSError, ValueError):
            return None

    def _write(self, key: str, d: dict):
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._file(key).write_text(json.dumps(d, ensure_ascii=False), "utf-8")
        except OSError:
            pass

    def get(self, track: Track) -> Result | None:
        d = self.read(track.key)
        try:
            lines = [Line.from_json(x) for x in d["lines"]] if d else []
        except (KeyError, TypeError, ValueError):
            return None
        if not lines:
            return None
        off = float(d.get("offset") or 0)
        if track.duration > 0 and d.get("duration") and abs(d["duration"] - track.duration) > 3:
            off = 0.0                                        # 이름만 같은 다른 버전(라이브 등)에는 싱크 보정을 안 씀
        return Result(True, lines, d.get("provider", ""), d.get("title", ""), d.get("artist", ""), d.get("item", ""), off,
                      bool(d.get("chosen")))

    def put(self, track: Track, r: Result):
        old = self.get(track)
        if old is not None and [x.text for x in old.lines] == [x.text for x in r.lines]:
            r.offset = old.offset                            # 같은 가사를 다시 받은 것: 맞춰 둔 싱크 · 번역은 그대로
            for a, b in zip(r.lines, old.lines):
                a.tr = a.tr or b.tr
        self._write(track.key, {"provider": r.provider, "title": r.title, "artist": r.artist, "item": r.item_id, "offset": r.offset,
                                "chosen": r.chosen, "duration": track.duration, "lines": [x.to_json() for x in r.lines], "look": self.look(track)})

    def set_offset(self, track: Track, sec: float):
        d = self.read(track.key)
        if d:
            self._write(track.key, {**d, "offset": sec, "duration": track.duration or d.get("duration", 0)})

    def look(self, track: Track) -> dict:
        """이 곡에 고른 키네틱 테마 {"theme", "words", "ai"}, 없으면 {} (알아서)."""
        d = (self.read(track.key) or {}).get("look")
        d = d if isinstance(d, dict) else {}
        words = d.get("words")
        return {"theme": str(d["theme"]), "words": [w for w in (words if isinstance(words, list) else []) if isinstance(w, str)],
                "ai": bool(d.get("ai"))} if d.get("theme") else {}

    def set_look(self, track: Track, look: dict):
        d = self.read(track.key)
        if d:
            self._write(track.key, {**d, "look": look})

    def remove(self, track: Track):
        try:
            self._file(track.key).unlink()
        except OSError:
            pass


# ---------------- 찾기 ----------------
def pick_best(provider, items: list[Item], q: Query, duration: float, strict: bool) -> Result | None:
    """후보 → 가장 맞는 가사. 길이와 마지막 가사 시각으로 다른 버전을 거름."""
    ranked = sorted(((s, i, it) for i, it in enumerate(items) for s, ok in [score(it, q, strict)] if ok), key=lambda x: (-x[0], x[1]))
    best = None
    for s, _i, it in [x for x in ranked if x[0] >= ranked[0][0] - 20][:MAX_DETAIL]:
        try:
            d = provider.fetch(it)
        except OSError:
            continue
        lines = parse_lrc(d.lyric) if d else []
        if not lines or (duration > 0 and lines[-1].t > duration + 30):
            continue
        if duration > 0 and d.playtime > 0:
            s -= min(abs(d.playtime - duration), 30) * 0.8
        if best is None or s > best[0]:
            best = (s, Result(True, lines, provider.name, d.title, d.artist, d.id))
    return best[1] if best else None


class Finder:
    """곡 하나의 가사를 백그라운드에서 찾음. 화면: start(track) → poll() 이 (track, Result) 를 한 번 돌려줌."""

    def __init__(self, store: Store | None = None, providers=None):
        self.store = store or Store()
        self.providers = providers if providers is not None else [Alsong(), Lrclib()]
        self._miss: dict[str, tuple[float, str]] = {}
        self._tr_fail: dict[str, float] = {}                 # 번역이 안 된 곡: 이때까지는 알아서 다시 안 물음 (요금)
        self.use_fix = True                                  # 못 찾은 곡을 LLM 에 물어볼지 (화면이 설정대로 넣음)
        self._tr_out: list[tuple[Track, Result | None, str]] = []
        self._tr_busy: set[str] = set()                      # 번역하는 중인 곡 (track.key)
        self._look_out: list[tuple[Track, dict | None, str]] = []
        self._look_busy: set[str] = set()
        self._look_fail: dict[str, float] = {}
        self._token = 0
        self._out: list[tuple[int, Track, Result]] = []

    def _search(self, queries: list[Query], track: Track, strict: bool, alive, errors: list) -> Result | None:
        for p in self.providers:
            for q in queries[:p.max_queries]:
                if not alive():
                    return None
                try:
                    items = p.search(q)
                except (OSError, ValueError) as e:
                    errors.append(f"{p.label}: {e}")
                    continue
                r = pick_best(p, items, q, track.duration, strict) if items else None
                if r is not None:
                    return r
        return None

    def resolve(self, track: Track, force: bool = False, alive=lambda: True) -> Result:
        """기다리는 찾기 (스레드에서)."""
        if not force:
            saved = self.store.get(track)
            if saved is not None:
                return saved
            until, why = self._miss.get(track.key, (0, ""))
            if until > time.monotonic():
                return Result(False, reason=why)
        strict = not BROWSER_RE.search(track.app)            # 브라우저는 채널 이름이 가수 칸에 옴
        errors: list[str] = []
        r = self._search(build_queries(track.title, track.artist), track, strict, alive, errors)
        if r is None and self.use_fix and llm.available() and alive():
            try:
                more = llm.fix_query(track.title, track.artist)
            except Exception as e:  # noqa: BLE001 - 보정이 안 돼도 '못 찾음'일 뿐
                more = []
                errors.append(f"LLM: {e}")
            if more is None:
                self._miss[track.key] = (time.monotonic() + 3600, "not-music")
                return Result(False, reason="not-music")
            r = self._search(more, track, strict, alive, errors)
        if r is None:
            if errors:
                return Result(False, reason="error")         # 인터넷 문제일 수 있으니 기억 안 함
            self._miss[track.key] = (time.monotonic() + NOT_FOUND_TTL_S, "none")
            return Result(False, reason="none")
        self.store.put(track, r)
        return r

    def start(self, track: Track, force: bool = False, translate: bool = True):
        self._token += 1
        token = self._token
        if force:
            self._miss.pop(track.key, None)

        def alive():
            return token == self._token

        def work():
            try:
                r = self.resolve(track, force, alive)
            except Exception:  # noqa: BLE001
                r = Result(False, reason="error")
            self._out.append((token, track, r))
            if r.ok and translate and llm.available() and llm.needs_translation(r.lines) and alive() \
                    and self._tr_fail.get(track.key, 0) <= time.monotonic():
                self.translate(track, r)
        threading.Thread(target=work, daemon=True).start()

    # ---------- 번역 ----------
    def translating(self, track: Track | None) -> bool:
        return track is not None and track.key in self._tr_busy

    def translate(self, track: Track, r: Result):
        """지금 가사를 (이미 번역했어도) 번역해서 저장. 곡마다 한 번씩만 돌고, 결과는 poll_translation()."""
        if track.key in self._tr_busy:
            return
        self._tr_busy.add(track.key)
        threading.Thread(target=self._translate, args=(track, r), daemon=True).start()

    def _translate(self, track: Track, r: Result):
        try:
            tr = llm.translate(r.lines, track.title, track.artist)
            r2 = Result(**{**r.__dict__, "lines": [Line(x.t, x.text, x.subs, t) for x, t in zip(r.lines, tr)]})
            saved = self.store.get(track)
            if saved is not None and [x.text for x in saved.lines] != [x.text for x in r2.lines]:
                return                                       # 그사이 다른 가사를 골랐음
            if saved is not None:
                r2.offset = saved.offset                     # 번역하는 동안 맞춘 싱크는 그대로
            self.store.put(track, r2)
            self._tr_fail.pop(track.key, None)
            self._tr_out.append((track, r2, ""))
        except Exception as e:  # noqa: BLE001 - 번역이 안 되면 원문만
            self._tr_fail[track.key] = time.monotonic() + TR_RETRY_S
            self._tr_out.append((track, None, str(e) or type(e).__name__))
        finally:
            self._tr_busy.discard(track.key)

    # ---------- 키네틱 테마 (AI) ----------
    def ask_look(self, track: Track, r: Result, auto: bool = False):
        """AI 가 가사를 읽고 테마를 고름 → 저장. 결과는 poll_look()."""
        if track.key in self._look_busy or (auto and self._look_fail.get(track.key, 0) > time.monotonic()):
            return
        self._look_busy.add(track.key)

        def work():
            try:
                d = {**llm.pick_look(r.lines, track.title, track.artist), "ai": True}
                self.store.set_look(track, d)
                self._look_out.append((track, d, ""))
            except Exception as e:  # noqa: BLE001 - 안 되면 알아서 고른 테마 그대로
                self._look_fail[track.key] = time.monotonic() + TR_RETRY_S
                self._look_out.append((track, None, str(e) or type(e).__name__))
            finally:
                self._look_busy.discard(track.key)
        threading.Thread(target=work, daemon=True).start()

    def poll_look(self) -> tuple[Track, dict | None, str] | None:
        return self._look_out.pop(0) if self._look_out else None

    def poll_translation(self) -> tuple[Track, Result | None, str] | None:
        """(곡, 번역이 든 결과 또는 None, 오류). 곡이 바뀐 뒤에 올 수도 있음 (저장은 돼 있음) — 화면이 곡을 비교."""
        return self._tr_out.pop(0) if self._tr_out else None

    def cancel(self):
        self._token += 1

    def poll(self) -> tuple[Track, Result] | None:
        while self._out:
            token, track, r = self._out.pop(0)
            if token == self._token:
                return track, r
        return None

    # ---------- 직접 고르기 ----------
    def candidates(self, track: Track, text: str = "") -> tuple[list[tuple[Item, bool]], list[str]]:
        """(후보 [(항목, 맞는 곡 같은지)], 오류). 거르지 않고 점수순으로 전부. 기다리는 함수."""
        queries = (direct_queries(text) if text.strip() else build_queries(track.title, track.artist))[:3]
        found: dict[tuple, Item] = {}
        errors = []
        lock = threading.Lock()

        def one(p, q):
            try:
                items = p.search(q, 8)
            except (OSError, ValueError) as e:
                with lock:
                    errors.append(f"{p.label}: {e}")
                return
            with lock:
                for it in items:
                    found.setdefault((it.provider, it.id), it)
        ths = [threading.Thread(target=one, args=(p, q), daemon=True) for p in self.providers for q in queries]
        for t in ths:
            t.start()
        for t in ths:
            t.join(20)
        ref = queries[0] if queries else Query(track.title, track.artist)
        with lock:
            ranked = sorted(((score(it, ref), n, it) for n, it in enumerate(found.values())), key=lambda x: (not x[0][1], -x[0][0], x[1]))
            return [(it, s[1]) for s, _n, it in ranked[:MAX_CANDIDATES]], list(dict.fromkeys(errors))

    def fetch(self, it: Item) -> Result:
        """후보 하나의 가사. 싱크가 없으면 ok=False. 기다리는 함수."""
        p = next(x for x in self.providers if x.name == it.provider)
        d = p.fetch(it)
        lines = parse_lrc(d.lyric) if d else []
        return Result(bool(lines), lines, it.provider, d.title if d else it.title, d.artist if d else it.artist, it.id, chosen=True,
                      reason="" if lines else "none")

    def choose(self, track: Track, r: Result):
        """직접 고른 가사를 이 곡의 것으로 저장."""
        self.cancel()
        self._miss.pop(track.key, None)
        self.store.put(track, r)

    def forget(self, track: Track):
        self._miss.pop(track.key, None)
        self.store.remove(track)
