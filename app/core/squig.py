"""
Squiglink 연동: 모든 Squiglink 사이트의 측정 목록을 받아 검색하고, 고른 측정(L/R txt)을 내려받음.

- 사이트 목록: https://squig.link/squigsites.json (사이트마다 DB 여러 개: 종류 "IEMs"/"Headphones"/"Earbuds"/"5128" + 폴더)
- DB 하나 = <기본 주소>data/phone_book.json (브랜드 → 기기, file 은 문자열 또는 변형 목록) + data/<file> L.txt / R.txt
- 측정 장비는 따로 적혀 있지 않음. 종류가 "5128" 이거나 폴더에 5128 이 있으면 5128, 나머지는 '표시 없음'(대부분 711 계열)
- oratory1990 측정도 같이 검색됨: AutoEq 저장소(github.com/jaakkopasanen/AutoEq)의 목록 · csv 를 그때그때 받음 (앱에 넣어 배포하지 않음).
  장비는 목록에 전부 GRAS(43AG · 45BC · 43AC)로 적혀 있음 → 타겟은 GRAS 폴더의 Harman IE 2019v2 / OE 2018
- 어떤 사이트를 쓸지는 앱이 고르지 않음: 전부 검색되고, 지금 장비·종류와 다르면 화면에서 주의만 줌
- 받은 목록·측정은 사용자 폴더에 캐시 (요청에 사용자 정보는 넣지 않음)
"""
from __future__ import annotations

import csv
import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

SITES_URL = "https://squig.link/squigsites.json"
USER_AGENT = "DDALKKAK-EQ"          # 일반 이름만 (사용자 정보 없음)
TIMEOUT_S = 15
MAX_BYTES = 30_000_000              # 측정 · 목록 하나의 최대 크기
LIST_TTL_S = 24 * 3600              # 사이트 목록·phone_book 은 하루 동안 다시 안 받음
CHANNELS = ("L", "R")


# ---------------- 네트워크 + 캐시 ----------------
def _certifi_context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001
        return None


def http_get(url: str, timeout: float = TIMEOUT_S) -> bytes:
    """
    인증서 검증은 항상 켬. OS 인증서 저장소로 먼저, 실패하면 certifi 묶음으로 한 번 더
    (Windows 파이썬은 OS 가 아직 안 받아 둔 새 루트 인증서를 몰라서 '만료'로 실패할 때가 있음 — 예: hangout.audio).
    """
    if not url.lower().startswith(("https://", "http://")):        # 사이트 목록에 file:// 같은 주소가 섞여 와도 안 염
        raise ValueError("인터넷 주소가 아니에요")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})

    def read(r) -> bytes:
        data = r.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError("받을 파일이 너무 커요")
        return data
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310 (위에서 확인)
            return read(r)
    except urllib.error.URLError as e:
        if not isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError):
            raise
        ctx = _certifi_context()
        if ctx is None:
            raise
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:   # noqa: S310
            return read(r)


def _safe_name(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", s).strip(" .") or "_"


class Cache:
    """URL → 파일. ttl 안이면 다시 안 받음. 받기 실패하면 오래된 캐시라도 씀."""

    def __init__(self, root: Path, fetch=http_get):
        self.root = Path(root)
        self.fetch = fetch

    def path_for(self, url: str) -> Path:
        u = urllib.parse.urlsplit(url)
        parts = [_safe_name(urllib.parse.unquote(p)) for p in (u.netloc + u.path).split("/") if p]
        return self.root.joinpath(*parts)

    def get(self, url: str, ttl: float | None = LIST_TTL_S) -> bytes:
        p = self.path_for(url)
        if p.exists() and (ttl is None or time.time() - p.stat().st_mtime < ttl):
            return p.read_bytes()
        try:
            data = self.fetch(url)
        except Exception:
            if p.exists():
                return p.read_bytes()
            raise
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return data


# ---------------- 사이트 / DB ----------------
IEM_WORDS = ("iem", "earbud", "earphone", "in-ear")


@dataclass(frozen=True)
class SquigDB:
    site: str           # 사이트 이름 (예: "Earphones Archive (IEMs)")
    username: str
    type: str           # "IEMs" / "Headphones" / "Earbuds" / "5128" …
    folder: str
    base_url: str       # 끝이 / (data/ 를 붙이면 됨)
    rig_tag: str = ""   # 목록에 적힌 장비 ("GRAS"). Squiglink 는 빈 칸 → 이름으로 짐작
    ext: str = ""       # 채널 없는 파일 하나뿐인 곳의 확장자 (".csv"). 빈 칸 = Squiglink 방식 (L/R txt)

    @property
    def kind(self) -> str:
        """앱의 종류: IEM / HP."""
        t, f = self.type.lower(), self.folder.lower()
        if "headphone" in t or "headphone" in f or f.strip("/") in ("hp", "over-ear", "overear"):
            return "HP"
        if "headphone" in self.site.lower() and not any(w in f"{t} {f}" for w in IEM_WORDS):
            return "HP"                                 # 분류 칸이 '5128' 뿐이고 사이트 이름에 (headphones)
        return "IEM"

    @property
    def known_kind(self) -> str | None:
        """사이트가 종류를 적어 둔 것만 IEM / HP. 모르면 None (kind 는 모르면 이어폰으로 봄)."""
        if self.kind == "HP":
            return "HP"
        s = f"{self.type} {self.folder}".lower()
        site = self.site.lower().replace("earphones archive", "")   # 'Earphones Archive' 는 사이트 이름일 뿐 (헤드폰 목록도 있음)
        return "IEM" if any(w in f"{s} {site}" for w in IEM_WORDS) else None

    @property
    def rig(self) -> str | None:
        """확실히 아는 측정 장비 (Squiglink 는 5128 만 표시돼 있음). 모르면 None."""
        if self.rig_tag:
            return self.rig_tag
        return "5128" if "5128" in self.type or "5128" in self.folder else None

    @property
    def kind_label(self) -> str:
        """목록 · 출처 글에 보이는 종류. 사이트가 안 적어 둔 건 '종류 모름' (타겟 창의 '모름'과 맞춤)."""
        if "earbud" in self.type.lower():
            return "이어버드"
        if self.known_kind is None:
            return "종류 모름"
        return "헤드폰" if self.kind == "HP" else "이어폰"

    @property
    def rig_label(self) -> str:
        return self.rig or "표시 없음"

    @property
    def label(self) -> str:
        extra = self.folder.strip("/")
        return f"{self.site}" + (f" ({extra})" if extra and extra.lower() not in self.site.lower() else "")


def base_url(site: dict, folder: str) -> str | None:
    folder = "/" + folder.strip("/") + "/" if folder.strip("/") else "/"
    user = site.get("username", "")
    t = site.get("urlType", "subdomain")
    if t == "altDomain" and site.get("altDomain"):
        return site["altDomain"].rstrip("/") + folder
    if t == "root":
        return "https://squig.link" + folder
    if t == "labFolder" and user:
        return f"https://squig.link/lab/{user}" + folder
    if user:
        return f"https://{user}.squig.link" + folder
    return None


AUTOEQ_ORATORY = "https://raw.githubusercontent.com/jaakkopasanen/AutoEq/master/measurements/oratory1990/"
ORATORY_LIST_URL = AUTOEQ_ORATORY + "name_index.tsv"
ORATORY_DBS = {form: SquigDB("oratory1990 (AutoEq)", "oratory1990", t, "", AUTOEQ_ORATORY, "GRAS", ".csv")
               for form, t in (("over-ear", "Headphones"), ("in-ear", "IEMs"), ("earbud", "Earbuds"))}
# 목록과 실제 파일 이름의 대소문자가 다른 것 (2026-12 확인)
ORATORY_RENAMED = {"AKG K712 (Dekoni sheepskin earpads)": "AKG K712 (Dekoni sheepskin Earpads)"}


def parse_oratory(text: str) -> list[SquigPhone]:
    """AutoEq 의 oratory1990 목록 (tsv: url, source_name, name, form, rig) → 기기들. 같은 기기가 여러 줄이면 하나로."""
    out, seen = [], set()
    for r in csv.DictReader(text.splitlines(), delimiter="\t"):
        form, name = (r.get("form") or "").strip(), (r.get("name") or "").strip()
        db = ORATORY_DBS.get(form)
        if db is None or not name or (form, name) in seen or not (r.get("rig") or "").strip().startswith("GRAS"):
            continue
        seen.add((form, name))
        out.append(SquigPhone(db, "", name, f"{form}/{ORATORY_RENAMED.get(name, name)}", "", _norm(f"{name} oratory1990")))
    if not out:
        raise ValueError("목록 형식이 바뀌었어요")
    return out


def parse_sites(data) -> list[SquigDB]:
    out = []
    for s in data if isinstance(data, list) else []:
        if not isinstance(s, dict):
            continue
        for db in s.get("dbs") or []:
            if not isinstance(db, dict):
                continue
            url = base_url(s, str(db.get("folder", "/")))
            if url:
                out.append(SquigDB(str(s.get("name") or s.get("username")), str(s.get("username", "")),
                                   str(db.get("type", "")), str(db.get("folder", "/")), url))
    return out


# ---------------- 기기 목록 ----------------
def _norm(s: str) -> str:
    return re.sub(r"[^0-9a-z가-힣]+", "", s.lower())


@dataclass(frozen=True)
class SquigPhone:
    db: SquigDB
    brand: str
    name: str
    file: str           # 확장자·채널 없는 파일 이름 (data/<file> L.txt)
    variant: str = ""
    key: str = field(default="", compare=False)

    @property
    def title(self) -> str:
        return f"{self.brand} {self.name}".strip()

    def urls(self) -> list[str]:
        if self.db.ext:
            return []
        q = lambda s: urllib.parse.quote(s)
        return [f"{self.db.base_url}data/{q(f'{self.file} {ch}.txt')}" for ch in CHANNELS]

    def mono_url(self) -> str:
        return f"{self.db.base_url}data/{urllib.parse.quote(self.file + (self.db.ext or '.txt'))}"


def parse_phone_book(db: SquigDB, data) -> list[SquigPhone]:
    out = []
    for b in data if isinstance(data, list) else []:
        if not isinstance(b, dict):
            continue
        brand = " ".join(x for x in (str(b.get("name", "")), str(b.get("suffix", "") or "")) if x).strip()
        for p in b.get("phones") or []:
            if not isinstance(p, dict) or not p.get("file"):
                continue
            files = p["file"] if isinstance(p["file"], list) else [p["file"]]
            sufs = p.get("suffix") if isinstance(p.get("suffix"), list) else []
            prefix = str(p.get("prefix") or "")
            raw_name = p.get("name", "")
            if isinstance(raw_name, list):                    # 이름을 목록으로 적은 사이트도 있음
                raw_name = " / ".join(str(x) for x in raw_name if x)
            name = str(raw_name).strip()
            for i, f in enumerate(files):
                f = str(f).strip()
                if not f:
                    continue
                var = str(sufs[i]).strip() if i < len(sufs) and sufs[i] else ""
                if not var and len(files) > 1 and not sufs:       # suffix 목록에서 "" = 기본 변형
                    var = f[len(prefix):].strip(" -_") if prefix and f.startswith(prefix) else f
                out.append(SquigPhone(db, brand, name, f, var, _norm(f"{brand} {name} {var} {f}")))
    return out


def search(phones: list[SquigPhone], query: str, limit: int = 300,
           kind: str | None = None, rig: str | None = None,
           prefer: tuple[str, str] | None = None) -> list[SquigPhone]:
    """
    검색어의 낱말이 모두 들어간 기기 (대소문자·띄어쓰기·기호 무시).
    kind/rig 를 주면 그것만 (rig="5128" / "none" = 표시 없음).
    순서: 이름이 검색어와 같음 → 검색어로 시작 → 나머지. 같은 등급 안에서는 prefer=(장비, 종류)와 맞는 측정이 먼저
    (숨기지는 않음 — 다른 장비·종류도 전부 나옴).
    """
    toks = [_norm(t) for t in query.split() if _norm(t)]
    if not toks:
        return []
    q = "".join(toks)
    hits = []
    for p in phones:
        if kind and p.db.kind != kind:
            continue
        if rig == "none" and p.db.rig is not None or rig and rig != "none" and p.db.rig != rig:
            continue
        if all(t in p.key for t in toks):
            t, n = _norm(p.title), _norm(p.name)
            score = 0 if q in (t, n) else 1 if t.startswith(q) or n.startswith(q) else 2
            fit = 0
            if prefer:
                r = 0 if p.db.rig == prefer[0] else 1 if p.db.rig else 2       # 같은 장비 → 장비를 아는 것 → 모르는 것
                fit = r * 2 + (p.db.kind != prefer[1])
            hits.append((score, fit, len(n), p.title.lower(), p.variant.lower(), p.db.site, p))
    hits.sort(key=lambda h: h[:6])
    return [h[-1] for h in hits[:limit]]


def parse_share(url: str, dbs: list[SquigDB]) -> tuple[SquigDB | None, list[str]]:
    """Squiglink 공유 링크 (…/?share=Name_A,Name_B) → (DB, 파일 이름들). 아니면 (None, [])."""
    u = urllib.parse.urlsplit(url.strip())
    if not u.scheme.startswith("http"):
        return None, []
    names = []
    for v in urllib.parse.parse_qs(u.query).get("share", []):
        names += [n.replace("_", " ").strip() for n in v.split(",") if n.strip()]
    here = f"{u.scheme}://{u.netloc}{u.path}"
    here = here if here.endswith("/") else here.rsplit("/", 1)[0] + "/"
    best = None
    for db in dbs:
        if here.lower().startswith(db.base_url.lower()) and (best is None or len(db.base_url) > len(best.base_url)):
            best = db
    return best, names


# ---------------- 전체 목록 (백그라운드로 모음) ----------------
class SquigIndex:
    """
    모든 DB 의 phone_book 을 여러 개 동시에 받아 모음. 화면은 progress()/phones() 를 주기적으로 읽음.
    한 번 모으면 앱이 켜져 있는 동안 재사용 (캐시는 디스크에 하루).
    """

    def __init__(self, cache: Cache, workers: int = 8):
        self.cache = cache
        self.workers = workers
        self._lock = threading.Lock()
        self._phones: list[SquigPhone] = []
        self.dbs: list[SquigDB] = []
        self.failed: list[tuple[SquigDB | None, str]] = []
        self.done = 0
        self.started = False
        self.finished = False
        self.version = 0                # 목록이 바뀔 때마다 +1 (화면 다시 검색용)
        self._pool: ThreadPoolExecutor | None = None
        self._blocked_file = self.cache.root / "blocked.json"
        try:
            self.blocked: set[str] = set(json.loads(self._blocked_file.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001
            self.blocked = set()

    def mark_blocked(self, db: SquigDB):
        """파일 받기가 막힌 DB 기억 (검색 결과에 표시)."""
        with self._lock:
            self.blocked.add(db.base_url)
            self.version += 1
        try:
            self._blocked_file.parent.mkdir(parents=True, exist_ok=True)
            self._blocked_file.write_text(json.dumps(sorted(self.blocked)), encoding="utf-8")
        except OSError:
            pass

    def start(self, force: bool = False):
        with self._lock:
            if self.started and not force:
                return
            self.started, self.finished = True, False
            self._phones, self.failed, self.done = [], [], 0
            self.version += 1
        ttl = 0 if force else LIST_TTL_S
        threading.Thread(target=self._run, args=(ttl,), daemon=True).start()

    def _run(self, ttl):
        sites = []
        try:
            sites = parse_sites(json.loads(self.cache.get(SITES_URL, ttl).decode("utf-8")))
        except Exception as e:  # noqa: BLE001
            with self._lock:
                self.failed.append((None, f"사이트 목록: {e}"))
        oratory = next(iter(ORATORY_DBS.values()))           # 목록 파일 하나에 세 종류가 다 있음 → 한 곳으로 셈
        self.dbs = sites + [oratory]
        self._pool = ThreadPoolExecutor(self.workers)
        futs = [self._pool.submit(self._one, db, ttl) for db in self.dbs]
        for f in futs:
            f.result()
        self._pool.shutdown(wait=False)
        with self._lock:
            self.finished = True
            self.version += 1

    def _one(self, db: SquigDB, ttl):
        url = ORATORY_LIST_URL if db.ext else db.base_url + "data/phone_book.json"
        try:
            raw = self.cache.get(url, ttl)
            try:
                text = raw.decode("utf-8-sig")
                phones = parse_oratory(text) if db.ext else parse_phone_book(db, json.loads(text))
            except ValueError:
                self.cache.path_for(url).unlink(missing_ok=True)      # 깨진 파일은 캐시에 남기지 않음
                raise
            err = None
        except Exception as e:  # noqa: BLE001
            phones, err = [], str(e)
        with self._lock:
            self._phones.extend(phones)
            if err:
                self.failed.append((db, err))
            self.done += 1
            self.version += 1

    def phones(self) -> list[SquigPhone]:
        with self._lock:
            return list(self._phones)

    def progress(self) -> tuple[int, int, int, bool]:
        """(받은 DB, 전체 DB, 실패, 끝났나)."""
        with self._lock:
            return self.done, len(self.dbs), len(self.failed), self.finished


class DownloadBlocked(RuntimeError):
    """사이트가 측정 파일 직접 받기를 막아 둠 (403/401). 목록은 공개라도 파일은 막는 곳이 있음 — 우회하지 않음."""


def download(phone: SquigPhone, cache: Cache) -> list[Path]:
    """고른 기기의 측정 파일들 → 로컬 경로 (L, R 순). 채널 파일이 없으면 채널 없는 파일 하나."""
    out, errs, codes = [], [], []
    for url in phone.urls() + [phone.mono_url()]:
        if out and url == phone.mono_url():
            break
        try:
            cache.get(url, ttl=None)
            out.append(cache.path_for(url))
        except urllib.error.HTTPError as e:
            errs.append(f"HTTP {e.code}")
            codes.append(e.code)
        except Exception as e:  # noqa: BLE001
            errs.append(str(e))
            codes.append(None)
    if not out:
        if codes and all(c in (401, 403) for c in codes):
            raise DownloadBlocked(f"{phone.db.label} 은(는) 측정 파일을 직접 받는 걸 막아 뒀어요 (HTTP {codes[0]}).")
        raise RuntimeError("측정 파일을 받지 못했어요: " + "; ".join(errs[:2]))
    return out


def mismatch_notes(db: SquigDB, rig: str, kind: str, follow_rig: bool = False) -> list[str]:
    """지금 장비·종류와 이 DB 가 다르면 주의 문구들 (같으면 빈 목록).
    follow_rig: 불러올 때 앱이 장비를 측정에 맞춰 바꿈 → 장비를 아는 측정은 달라도 괜찮음."""
    notes = []
    ira = lambda w: f"{w}라서" if w == "GRAS" else f"{w}이라서"      # 받침: 이어폰·헤드폰·5128(팔)·711(일) / GRAS(스)
    if kind and db.kind != kind:                  # kind 가 없으면 (불러온 뒤 종류를 정함) 안 따짐
        want = "헤드폰" if kind == "HP" else "이어폰"
        notes.append(f"이 측정은 {db.kind_label} 측정이에요. 지금 종류는 {ira(want)} 타겟이 안 맞아요 — "
                     f"종류를 {'헤드폰' if db.kind == 'HP' else '이어폰'}으로 바꿔 쓰세요.")
    elif "earbud" in db.type.lower():
        notes.append("이어버드 측정이에요. 이어폰 타겟과 착용 방식이 달라서 결과가 덜 맞을 수 있어요.")
    if db.rig is None:
        notes.append(f"이 사이트는 측정 장비가 표시돼 있지 않아요 (대부분 711 계열). 지금 장비({rig}) 측정이 맞는지 "
                     "사이트 설명에서 확인하세요 — 장비가 다르면 고역이 크게 틀어져요.")
    elif db.rig != rig and not follow_rig:
        notes.append(f"이 측정은 {db.rig} 장비예요. 지금 장비는 {ira(rig)} 타겟이 안 맞아요 — 장비를 {db.rig}로 바꿔 쓰세요.")
    return notes
