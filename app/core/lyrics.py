"""
지금 곡의 싱크 가사 찾기 · 저장: 저장해 둔 것 → 알송 → LRCLIB → (LLM 이 있으면 검색어를 고쳐서 다시). Project Miku 에서 옮김.

저장: %APPDATA%/DDALKKAK_EQ/lyrics/<곡 해시>.json — 가사 · 곡별 싱크 보정 · LLM 번역 · 직접 고른 것인지 · 키네틱 테마(look).
Finder 는 화면을 모름: 일은 백그라운드 스레드가 하고, 화면 쪽이 poll() 로 결과를 가져감.
"""
from __future__ import annotations

import hashlib
import json
import re
import statistics
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from pathlib import Path

from . import lyrics_llm as llm, paths
from .lyrics_sources import Alsong, Item, Line, Lrclib, Query, build_queries, direct_queries, parse_lrc

BROWSER_RE = re.compile(r"chrome|msedge|edge|firefox|brave|opera|vivaldi|whale|browser|iexplore|safari", re.I)
TR_RETRY_S = 600                 # 번역이 안 된 곡을 알아서 다시 묻기 전 쉬는 시간
NOT_FOUND_TTL_S = 300            # 못 찾은 곡을 다시 찾기 전 쉬는 시간
MAX_DETAIL = 5                   # 후보 중 본문까지 받아 볼 개수 (같은 곡으로 통과한 것만)
MORE_DETAIL = 10                 # 받아 본 것이 다 일찍 끝나면 여기까지
FETCH_WORKERS = 3                # 본문을 한꺼번에 받는 수
COVER_TIE = 0.02                 # 곡을 덮는 정도가 이 안이면 비슷한 것 (곡의 2%)
SHORT = 0.75                     # 마지막 가사가 곡의 이만큼도 안 되면 1절만 있는 가사일 수 있음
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


def artist_score(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 30.0
    if a in b or b in a:
        return 15.0
    return 10 * dice(a, b) if dice(a, b) >= 0.5 else 0.0


def score(it: Item, q: Query, strict: bool = False) -> tuple[float, bool]:
    """(점수, 써도 되는지). strict: 가수를 아는데 다르면 제목이 똑같아도 안 씀 (음악 앱이 알려 준 가수는 믿음)."""
    it_t, q_t = norm(it.title), norm(q.title)
    it_a = norm(it.artist)
    exact = bool(it_t) and it_t == q_t
    title = 0.0
    if exact:
        title = 50
    elif it_t and q_t and (it_t in q_t or q_t in it_t) and min(len(it_t), len(q_t)) >= 2:
        title = 25
    elif dice(it_t, q_t) >= 0.7:
        title = 20 * dice(it_t, q_t)
    if q.names:                                              # 번역한 제목은 다른 곡과 잘 겹침 (밤을 달리다 = YOASOBI · 스피츠)
        artist = max(artist_score(it_a, norm(a)) for a in q.names)
        return title + artist, title > 0 and artist > 0
    q_a = norm(q.artist or q.ref)
    artist = artist_score(it_a, q_a)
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
        same = old is not None and [x.text for x in old.lines] == [x.text for x in r.lines]
        if same:
            r.offset = old.offset                            # 같은 가사를 다시 받은 것: 맞춰 둔 싱크 · 번역은 그대로
            for a, b in zip(r.lines, old.lines):
                a.tr, a.pr = a.tr or b.tr, a.pr or b.pr
        by = self.offset_by(track) if old is not None and r.offset == old.offset else ""
        self._write(track.key, {"provider": r.provider, "title": r.title, "artist": r.artist, "item": r.item_id, "offset": r.offset,
                                "offset_by": by if r.offset else "", "chosen": r.chosen, "duration": track.duration, "lines": [x.to_json() for x in r.lines], "look": self.look(track),
                                "offset_base": self.base_offset(track) if by == "vocal" else 0.0,
                                "checked": True, "sync_checked": same and self.sync_checked(track)})

    def checked(self, track: Track) -> bool:
        """더 끝까지 있는 가사가 있는지 이미 비교해 본 것인지 (12-18 전에 저장한 것은 아님)."""
        return bool((self.read(track.key) or {}).get("checked"))

    def set_checked(self, track: Track):
        d = self.read(track.key)
        if d:
            self._write(track.key, {**d, "checked": True})

    def set_offset(self, track: Track, sec: float, by: str = "user"):
        d = self.read(track.key)
        if d:
            base = (self.base_offset(track) if self.offset_by(track) == "vocal" else float(d.get("offset") or 0)) if by == "vocal" else 0.0
            self._write(track.key, {**d, "offset": sec, "offset_by": by, "offset_base": base, "duration": track.duration or d.get("duration", 0)})

    def base_offset(self, track: Track) -> float:
        """보컬로 맞추기 전의 싱크 ('보컬 싱크'를 끄면 이 값으로 돌아감)."""
        return float((self.read(track.key) or {}).get("offset_base") or 0)

    def offset_by(self, track: Track) -> str:
        """싱크를 누가 맞췄는지: user · auto (다른 가사와 비교) · vocal (보컬로) · "" (안 맞춤).
        예전에 저장한 0 이 아닌 값은 사용자가 맞춘 것."""
        d = self.read(track.key) or {}
        by = d.get("offset_by")
        return by if by in ("user", "auto", "vocal") else ("user" if float(d.get("offset") or 0) else "")

    def sync_checked(self, track: Track) -> bool:
        """다른 가사와 비교를 이미 해 봤는지 (가사를 바꾸면 다시)."""
        return bool((self.read(track.key) or {}).get("sync_checked"))

    def set_sync_checked(self, track: Track):
        d = self.read(track.key)
        if d:
            self._write(track.key, {**d, "sync_checked": True})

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
def reach(lines: list[Line], duration: float) -> float:
    """가사가 곡의 어디까지 있는지 (0~1, 곡 길이를 모르면 1). 곡보다 늦게 끝나면 넘친 만큼 뺌 (다른 버전)."""
    last = max((x.t for x in lines if x.text), default=0.0)
    if duration <= 0:
        return 1.0
    return max(0.0, min(1.0, (last if last <= duration + 5 else 2 * duration - last) / duration))


def carry_offset(old: list[Line], new: list[Line], offset: float) -> float | None:
    """맞춰 둔 싱크를 다른 가사로 옮김: 같은 줄이 같은 때 나오게. 같은 줄이 적으면 None."""
    at: dict[str, float] = {}
    for x in new:
        at.setdefault(norm(x.text), x.t)
    seen, diff = set(), []
    for x in old:
        k = norm(x.text)
        if k and k in at and k not in seen:
            diff.append(at[k] - x.t)
        seen.add(k)
    return max(-MAX_OFFSET, min(MAX_OFFSET, round(offset + statistics.median(diff), 1))) if len(diff) >= 3 else None


def pick_best(provider, items: list[Item], q: Query, duration: float, strict: bool) -> Result | None:
    """후보 → 가장 맞는 가사. 같은 곡인지는 이름(score)으로 거르고, 그중 곡 시간을 가장 많이 덮는 것
    (곡보다 늦게 끝나면 다른 버전이라 덜 덮는 것으로 침). 덮는 정도가 COVER_TIE 안으로 비슷하면 이름 점수, 그래도 같으면 먼저 나온 것."""
    ranked = sorted(((s, i, it) for i, it in enumerate(items) for s, ok in [score(it, q, strict)] if ok), key=lambda x: (-x[0], x[1]))
    pool = [x for x in ranked if x[0] >= ranked[0][0] - 20][:MORE_DETAIL]
    got: list[tuple[int, float, float, Result]] = []

    def one(x):
        try:
            d = provider.fetch(x[2])
        except OSError:
            return None
        lines = parse_lrc(d.lyric) if d else []
        if not lines or (duration > 0 and lines[-1].t > duration + 30):
            return None
        s = x[0] - (min(abs(d.playtime - duration), 30) * 0.8 if duration > 0 and d.playtime > 0 else 0)
        return s, reach(lines, duration), Result(True, lines, provider.name, d.title, d.artist, d.id)
    with ThreadPoolExecutor(FETCH_WORKERS) as ex:                 # 알송은 하나씩 받으면 느리고, 한꺼번에 많이 받으면 끊김
        for start in range(0, len(pool), MAX_DETAIL):
            if start and got and max(g[2] for g in got) >= SHORT:
                break                                             # 끝까지 있는 것이 있으면 더 안 받음 (다 짧을 때만 더)
            for n, r in enumerate(ex.map(one, pool[start:start + MAX_DETAIL]), start):
                if r is not None:
                    got.append((n, *r))
    if not got:
        return None
    full = max(g[2] for g in got)
    return max((g for g in got if g[2] >= full - COVER_TIE), key=lambda g: (g[1], -g[0]))[3]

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
        self._pr_busy: set[str] = set()                      # 발음을 적는 중인 곡
        self._pr_fail: dict[str, float] = {}
        self._keep = threading.Lock()                        # 번역과 발음이 같이 끝나도 서로 안 지우게
        self._look_out: list[tuple[Track, dict | None, str]] = []
        self._look_busy: set[str] = set()
        self._sync_out: list[tuple[Track, float | None, int, int]] = []
        self._sync_busy: set[str] = set()
        self._look_fail: dict[str, float] = {}
        self._token = 0
        self._out: list[tuple[int, Track, Result]] = []

    def _search(self, queries: list[Query], track: Track, strict: bool, alive, errors: list) -> Result | None:
        best = None
        for p in self.providers:
            mine = [q for q in queries if not q.names][:p.max_queries]
            if getattr(p, "korean", False):
                mine += [q for q in queries if q.names]
            for q in mine:
                if not alive():
                    return best
                try:
                    items = p.search(q)
                except (OSError, ValueError) as e:
                    errors.append(f"{p.label}: {e}")
                    continue
                r = pick_best(p, items, q, track.duration, strict) if items else None
                if r is None:
                    continue
                if best is None or reach(r.lines, track.duration) > reach(best.lines, track.duration) + 0.15:
                    best = r
                if reach(best.lines, track.duration) >= SHORT:
                    return best
                break                                        # 일찍 끝나는 가사뿐: 다음 곳과도 비교
        return best

    def _fuller(self, track: Track, saved: Result, strict: bool, alive) -> Result:
        """예전에 1절짜리로 저장된 곡: 한 번만 다시 찾아서, 더 끝까지 있으면 바꿈."""
        errors: list[str] = []
        r = self._search(build_queries(track.title, track.artist), track, strict, alive, errors)
        if not alive():
            return saved
        if r is not None and reach(r.lines, track.duration) > reach(saved.lines, track.duration) + 0.05:
            off = carry_offset(saved.lines, r.lines, saved.offset) if saved.offset else 0.0
            if off is not None:
                r.offset = off
                self.store.put(track, r)
                return r
        if not errors:
            self.store.set_checked(track)
        return saved

    def resolve(self, track: Track, force: bool = False, alive=lambda: True) -> Result:
        """기다리는 찾기 (스레드에서)."""
        if not force:
            saved = self.store.get(track)
            if saved is not None:
                if saved.chosen or reach(saved.lines, track.duration) >= SHORT or self.store.checked(track):
                    return saved
                return self._fuller(track, saved, not BROWSER_RE.search(track.app), alive)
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
        self._add_lines(track, r, "tr", llm.translate, self._tr_busy, self._tr_fail)

    # ---------- 발음 (노래방) ----------
    def pronouncing(self, track: Track | None) -> bool:
        return track is not None and track.key in self._pr_busy

    def pronounce(self, track: Track, r: Result, auto: bool = False):
        """한글 발음 줄을 붙여서 저장. auto = 알아서 하는 것 (안 됐던 곡은 잠시 쉼). 결과는 번역과 같이 poll_translation()."""
        if not (auto and self._pr_fail.get(track.key, 0) > time.monotonic()):
            self._add_lines(track, r, "pr", llm.pronounce, self._pr_busy, self._pr_fail)

    def _add_lines(self, track: Track, r: Result, name: str, ask, busy: set, fail: dict):
        """AI 가 쓴 줄(name = Line 의 tr · pr)을 스레드에서 받아 붙이고 저장."""
        if track.key in busy:
            return
        busy.add(track.key)

        def work():
            try:
                got = ask(r.lines, track.title, track.artist)
                with self._keep:
                    r2 = Result(**{**r.__dict__, "lines": [replace(x, **{name: t}) for x, t in zip(r.lines, got)]})
                    saved = self.store.get(track)
                    if saved is not None and [x.text for x in saved.lines] != [x.text for x in r2.lines]:
                        return                               # 그사이 다른 가사를 골랐음
                    if saved is not None:
                        r2.offset = saved.offset             # 그동안 맞춘 싱크는 그대로
                    self.store.put(track, r2)
                fail.pop(track.key, None)
                self._tr_out.append((track, r2, ""))
            except Exception as e:  # noqa: BLE001 - 안 되면 원문만
                fail[track.key] = time.monotonic() + TR_RETRY_S
                self._tr_out.append((track, None, ("발음을 적지" if name == "pr" else "번역하지") + " 못했어요: " + (str(e) or type(e).__name__)))
            finally:
                busy.discard(track.key)
        threading.Thread(target=work, daemon=True).start()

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
        """(곡, 번역 · 발음이 든 결과 또는 None, 오류 글). 곡이 바뀐 뒤에 올 수도 있음 (저장은 돼 있음) — 화면이 곡을 비교."""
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

    # ---------- 자동 싱크: 다른 가사와 비교 ----------
    def check_sync(self, track: Track, r: Result):
        """같은 곡의 다른 업로드들과 비교해서 싱크 값을 짐작 (lyrics_sync.consensus). 결과는 poll_sync(), 저장은 화면이."""
        if track.key in self._sync_busy:
            return
        self._sync_busy.add(track.key)

        def work():
            from . import lyrics_sync as S
            try:
                items, _err = self.candidates(track)
                ups = []
                for it, ok in items:
                    if len(ups) >= S.MAX_UPLOADS:
                        break
                    if not ok or (it.provider, it.id) == (r.provider, r.item_id):
                        continue
                    try:
                        got = self.fetch(it)
                    except (OSError, ValueError):
                        continue
                    if got.ok:
                        ups.append((got.lines, float(it.playtime or 0)))
                self._sync_out.append((track, *S.consensus(r.lines, ups, track.duration)))
            except Exception:  # noqa: BLE001 - 안 되면 그대로
                self._sync_out.append((track, None, 0, 0))
            finally:
                self._sync_busy.discard(track.key)
        threading.Thread(target=work, daemon=True).start()

    def poll_sync(self) -> tuple[Track, float | None, int, int] | None:
        """(곡, 고칠 값 · 0 = 맞음 · None = 모름, 같은 값을 가리킨 업로드 수, 비교한 수)."""
        return self._sync_out.pop(0) if self._sync_out else None

    def choose(self, track: Track, r: Result):
        """직접 고른 가사를 이 곡의 것으로 저장."""
        self.cancel()
        self._miss.pop(track.key, None)
        self.store.put(track, r)

    def forget(self, track: Track):
        self._miss.pop(track.key, None)
        self.store.remove(track)
