"""
싱크 가사 받아 오기: 알송(먼저) · LRCLIB(없을 때). Project Miku (같은 만든이, MIT) 의 가사 코드를 파이썬으로 옮긴 것.

- 알송은 비공식 SOAP 이라 서버가 바꾸면 안 될 수 있음. 요청 형식 · encData 상수는 medAndro/lyrs-eggsong (Apache-2.0),
  BayernMuller/alsong-time-synced-lyrics 를 참고함. 주소가 http 뿐 (https 를 안 받음).
- 보내는 것은 곡 제목과 가수뿐. 사용자 정보는 안 넣음.
"""
from __future__ import annotations

import html
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from . import squig

ALSONG_URL = "http://lyrics.alsong.co.kr/alsongwebservice/service1.asmx"
LRCLIB_URL = "https://lrclib.net/api/search"
TIMEOUT_S = 10
_ENC = ("7c2d15b8f51ac2f3b2a37d7a445c3158455defb8a58d621eb77a3ff8ae4921318e49cefe24e515f79892a4c29c9a3e204358698c1cfe79c151c04f95"
        "61e945096ccd1d1c0a8d8f265a2f3fa7995939b21d8f663b246bbc433c7589da7e68047524b80e16f9671b6ea0faaf9d6cde1b7dbcf1b89aa8a1d67a"
        "8bbc566664342e12")


@dataclass
class Line:
    t: float                        # 초
    text: str                       # 원문 ('' = 쉼)
    subs: list[str] = field(default_factory=list)     # 같은 시각에 든 줄 (알송은 보통 발음 · 번역 차례)
    tr: str = ""                    # LLM 번역 (있으면 subs 의 번역 대신)
    pr: str = ""                    # LLM 이 한글로 적은 발음 (있으면 subs 의 발음 대신)

    def to_json(self) -> dict:
        return {"t": self.t, "text": self.text, "subs": self.subs, **({"tr": self.tr} if self.tr else {}), **({"pr": self.pr} if self.pr else {})}

    @staticmethod
    def from_json(d: dict) -> "Line":
        return Line(float(d["t"]), str(d.get("text") or ""), [str(x) for x in d.get("subs") or []], str(d.get("tr") or ""), str(d.get("pr") or ""))


@dataclass
class Item:
    """검색 결과 하나. lyric 은 LRCLIB 처럼 검색 결과에 본문이 든 것만."""
    provider: str
    id: str
    title: str
    artist: str
    album: str = ""
    playtime: int = 0
    lyric: str = ""


# ---------------- LRC 해석 ----------------
_TAG = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")


def parse_lrc(raw: str) -> list[Line]:
    """"[mm:ss.xx]글자" → 시간순 줄. 같은 시각이 여러 개면 첫 줄이 원문, 나머지는 subs. 싱크가 없거나 두 줄 미만이면 []."""
    found = []
    for row in re.split(r"\r?\n|<br\s*/?>", str(raw or ""), flags=re.I):
        tags = list(_TAG.finditer(row))
        body = re.sub(r"\s+", " ", _TAG.sub("", row)).strip()
        for m in tags:
            frac = int(m[3]) / 10 ** len(m[3]) if m[3] else 0.0
            found.append((int(m[1]) * 60 + int(m[2]) + frac, len(found), body))
    out: list[Line] = []
    for t, _n, body in sorted(found):
        last = out[-1] if out else None
        if last is not None and abs(last.t - t) < 0.005:
            if not last.text:
                last.text = body
            elif body and body != last.text and body not in last.subs:
                last.subs.append(body)
            continue
        out.append(Line(round(t, 3), body))
    return out if sum(1 for x in out if x.text) >= 2 else []


# ---------------- 제목 · 가수 정리 (유튜브 제목의 잡음) ----------------
_NOISE = ["official", "mv", "m/v", "music video", "lyric video", "lyrics", "lyric", "audio", "video", "visualizer", "hd", "4k", "1080p",
          "8k", "live", "performance", "teaser", "trailer", "full ver", "full version", "ver.", "version", "remaster", "remastered",
          "mono", "stereo", "inst", "instrumental", "mr", "karaoke", "cover", "prod.", "color coded", "eng sub", "sub", "subs",
          "subtitle", "subtitles", "가사", "뮤직비디오", "뮤비", "공식", "자막", "라이브", "직캠", "음원", "발음", "해석", "번역",
          "歌詞", "歌ってみた", "公式", "ミュージックビデオ", "字幕", "和訳"]
_NOISE_RE = re.compile("(?:^|[^a-z0-9])(?:" + "|".join(map(re.escape, _NOISE)) + ")(?:$|[^a-z0-9])", re.I)
_FEAT = r"\b(?:feat|ft|featuring)\b\.?"
_FEAT_RE = re.compile(_FEAT, re.I)
_OPEN, _CLOSE = r"\(\[【〔（［{「『<", r"\)\]】〕）］}」』>"
_BRACKET = re.compile(f"[{_OPEN}]([^{_OPEN}{_CLOSE}]*)[{_CLOSE}]")
_CHANNEL = re.compile(r"(vevo|\btopic\b|records?\b|entertainment|\blabels?\b|\bmusic\b|\bofficial\b|channel|\btv\b|\bent\.?$|레코드|"
                      r"엔터테인먼트|뮤직|채널|공식|1thek|원더케이|hybe|smtown|dingo|mnet|\bkbs\b|\bmbc\b|\bsbs\b|genie|melon|公式|"
                      r"レコード|ミュージック)", re.I)


def _squash(s) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(s or ""))).strip()


def clean_title(raw: str) -> str:
    s = _squash(raw)
    for _ in range(3):                                     # 겹친 괄호까지
        s = _BRACKET.sub(lambda m: " " if _NOISE_RE.search(m[1]) or _FEAT_RE.search(m[1]) else m[0], s)
    s = re.sub(r"\s*[-–—~|]\s*(?:official|mv|m/v|music video|lyric|lyrics|audio|video|live|remaster(?:ed)?|\d{4} remaster(?:ed)?|"
               r"remastered \d{4}|mono|stereo|ver\.?|version)\b.*$", "", s, flags=re.I)
    s = re.sub(rf"\s*{_FEAT}.*$", "", s, flags=re.I)
    s = re.sub(r"\s*(?:\|\s*)?(?:official\s+)?(?:m/v|mv|music video|lyric video|audio|가사|lyrics?)\s*$", "", s, flags=re.I)
    s = re.sub(r"(\S)\s*[「『][^」』]*[」』]\s*$", r"\1", s)   # "YOASOBI「Yoru ni Kakeru」"
    s = re.sub(r"^[「『]([^」』]+)[」』]$", r"\1", s)
    return re.sub(r"\s+", " ", s).strip(" -–—~|:：·")


def clean_artist(raw: str) -> str:
    s = re.sub(r"\s*-\s*topic$", "", _squash(raw), flags=re.I)
    s = re.sub(r"vevo$", "", s, flags=re.I)
    return re.sub(r"\s*(?:official|공식)(?:\s*(?:channel|youtube|채널))?$", "", s, flags=re.I).strip()


def looks_like_channel(raw: str) -> bool:
    """가수가 아니라 채널 이름 같은지. "IU - Topic" · "TaylorSwiftVEVO" 는 꼬리만 떼면 가수."""
    s = str(raw or "").strip()
    return not re.search(r"(\s-\s*topic|[a-z0-9]vevo)$", s, re.I) and bool(_CHANNEL.search(s))


@dataclass(frozen=True)
class Query:
    title: str
    artist: str = ""
    ref: str = ""                   # 플레이어가 알려 준 가수: 제목만으로 찾아도 이 가수의 곡인지 확인
    names: tuple[str, ...] = ()     # 일본 곡을 한국어 제목으로 찾을 때만: 같은 가수의 여러 표기. 하나는 꼭 맞아야 씀


def direct_queries(text: str) -> list[Query]:
    """직접 친 검색어: 그대로. "가수 - 제목" 이면 나눠서, 안 되면 제목만."""
    t = str(text or "").strip()
    m = re.match(r"^(.+?)\s+[-–—]\s+(.+)$", t)
    if m:
        return [Query(m[2].strip(), m[1].strip()), Query(m[2].strip())]
    return [Query(t)] if t else []


def build_queries(title: str, artist: str) -> list[Query]:
    """먼저 시도할 것부터 (최대 8개)."""
    raw = str(title or "").strip()
    name = "" if looks_like_channel(artist) else clean_artist(artist)
    t1 = clean_title(raw)
    out: list[Query] = []
    same = lambda a, b: bool(a and b) and (a.lower() in b.lower() or b.lower() in a.lower())  # noqa: E731
    q = re.match(r"^\s*([^「『]+?)\s*[「『]([^」』]+)[」』]", _squash(raw))       # "가수「제목」" (일본 공식 채널이 흔히 씀)
    front, inner = (clean_title(q[1]), clean_title(q[2])) if q else ("", "")

    def add(t, a=""):
        t, a = t.strip(), a.strip()
        if t and all((q.title.lower(), q.artist.lower()) != (t.lower(), a.lower()) for q in out):
            out.append(Query(t, a, name))
    if front and inner and (not name or same(name, front)):
        add(inner, front)
        if name:                                           # 앞이 가수인 게 확실함: 가수 이름을 제목으로 찾지 않음
            add(inner, name)
            add(inner)
            return out
    m = re.match(r"^(.+?)\s+[-–—|/_]\s+(.+)$", t1)          # "가수 - 제목" (유튜브): 어느 쪽이 가수인지 모르면 둘 다
    left, right = (clean_title(m[1]), clean_title(m[2])) if m else ("", "")
    if left and right:
        if name and name.lower() in left.lower():
            add(right, left)
        elif name and name.lower() in right.lower():
            add(left, right)
        else:
            add(right, left)
            add(left, right)
    add(t1, name)
    if name:
        first = re.split(r"\s*(?:,|;|/|&|、| x | feat\.?| ft\.?| with )\s*", name, flags=re.I)[0].strip()
        if first and first != name:
            add(t1, first)
    add(t1)
    for side in (right, left):
        if side and side.lower() != name.lower():
            add(side)
    if raw and raw != t1:                                  # 정리가 지나쳤을 때를 대비해 원본도
        add(_squash(raw), name)
    return out[:8]


# ---------------- 알송 ----------------
def _cdata(v) -> str:
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(v or ""))
    return "<![CDATA[" + s.replace("]]>", "]]]]><![CDATA[>") + "]]>"


def _tag(xml: str, name: str) -> str:
    m = re.search(rf"<(?:[\w-]+:)?{name}(?:\s[^>]*)?>(.*?)</(?:[\w-]+:)?{name}>", xml, re.S)
    if not m:
        return ""
    s = re.sub(r"^\s*<!\[CDATA\[(.*?)\]\]>\s*$", r"\1", m[1], flags=re.S)
    return html.unescape(s).strip()


def _alsong_call(action: str, params: dict, timeout: float) -> str:
    err: Exception | None = None
    for ns in ("ALSongWebServer", "ALSongWebService"):      # 서버 버전에 따라 이름이 다름
        body = ('<?xml version="1.0" encoding="utf-8"?><soap:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
                'xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>'
                f'<{action} xmlns="{ns}"><encData>{_ENC}</encData>' + "".join(f"<{k}>{_cdata(v)}</{k}>" for k, v in params.items())
                + f"</{action}></soap:Body></soap:Envelope>")
        req = urllib.request.Request(ALSONG_URL, body.encode("utf-8"), {
            "Content-Type": "text/xml; charset=utf-8", "User-Agent": "gSOAP/2.7", "SOAPAction": f"{ns}/{action}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:      # noqa: S310 (고정 주소)
                text = r.read().decode("utf-8", "replace")
            if not re.search(r"<(?:[\w-]+:)?Fault[\s>]", text):
                return text
            err = OSError("알송이 요청을 거절했어요")
        except urllib.error.HTTPError as e:
            err = e                                         # 다른 이름으로 한 번 더
    raise err or OSError("알송 요청 실패")


class Alsong:
    name = "alsong"
    label = "알송"
    max_queries = 8
    korean = True                                           # 일본 곡이 한국어 제목으로도 올라와 있음

    def search(self, q: Query, timeout: float = TIMEOUT_S) -> list[Item]:
        xml = _alsong_call("GetResembleLyricList2", {"title": q.title, "artist": q.artist, "pageNo": "1"}, timeout)
        out = []
        for m in re.finditer(r"<(?:[\w-]+:)?ST_SEARCHLYRIC_LIST(?:\s[^>]*)?>(.*?)</(?:[\w-]+:)?ST_SEARCHLYRIC_LIST>", xml, re.S):
            if _tag(m[1], "lyricID"):
                out.append(Item(self.name, _tag(m[1], "lyricID"), _tag(m[1], "title"), _tag(m[1], "artist"), _tag(m[1], "album")))
        return out

    def fetch(self, it: Item, timeout: float = TIMEOUT_S) -> Item | None:
        xml = _alsong_call("GetLyricByID2", {"lyricID": it.id}, timeout)
        lyric = _tag(xml, "lyric")
        if not lyric:
            return None
        pt = re.match(r"\d+", _tag(xml, "playtime"))
        return Item(self.name, it.id, _tag(xml, "title") or it.title, _tag(xml, "artist") or it.artist,
                    _tag(xml, "album") or it.album, int(pt[0]) if pt else 0, lyric)


# ---------------- LRCLIB ----------------
class Lrclib:
    """무료 · 키 없음. 개인이 운영하는 서버라 잠깐씩 503 이 나서 한 번 더 시도."""
    name = "lrclib"
    label = "LRCLIB"
    max_queries = 3

    def search(self, q: Query, timeout: float = TIMEOUT_S) -> list[Item]:
        p = {"track_name": q.title, "artist_name": q.artist} if q.artist else {"q": q.title}
        url = LRCLIB_URL + "?" + urllib.parse.urlencode(p)
        for last in (False, True):
            try:
                rows = json.loads(squig.http_get(url, timeout))
                break
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return []
                if last or e.code not in (408, 425, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524):
                    raise
                time.sleep(0.6)
        return [Item(self.name, str(r.get("id")), str(r.get("trackName") or ""), str(r.get("artistName") or ""),
                     str(r.get("albumName") or ""), round(float(r.get("duration") or 0)), str(r["syncedLyrics"]))
                for r in (rows if isinstance(rows, list) else [])
                if isinstance(r, dict) and r.get("syncedLyrics") and not r.get("instrumental")]

    def fetch(self, it: Item, timeout: float = TIMEOUT_S) -> Item | None:
        return it
