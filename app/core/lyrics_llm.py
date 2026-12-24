"""
가사에 쓰는 LLM 자리: 번역(번역이 없는 가사에 번역 줄 붙이기) · 검색어 보정(지저분한 제목 정리) · 키네틱 타이포그래피의 분위기. Project Miku 서버의 것을 옮김.

연결은 core/llm.py 의 connect() 가 설정대로 connect(ask, 모델 이름) 으로 꽂음 (키가 없으면 안 꽂힘):
    ask(system, prompt, max_tokens, temperature) -> 응답 글자   (기다리는 함수. 백그라운드 스레드에서 부름)
"""
from __future__ import annotations

import json
import re
from typing import Callable

from .lyrics_sources import Line, Query, clean_artist, looks_like_channel

Ask = Callable[[str, str, int, float], str]
_ask: Ask | None = None
model = ""
LANG_NAMES = {"ko": "한국어", "en": "영어", "ja": "일본어", "zh": "중국어"}
CHUNK, MAX_LINES, MAX_LINE_CHARS = 80, 300, 300


def connect(ask: Ask | None, model_name: str = ""):
    """LLM 을 꽂음 (None = 뺌)."""
    global _ask, model
    _ask, model = ask, model_name


def available() -> bool:
    return _ask is not None


# ---------------- 번역 ----------------
TR_SYSTEM = "당신은 노래 가사 번역가입니다. 설명 없이 번역한 줄들만 출력합니다."
TR_PROMPT = """노래 "{title}" ({artist}) 의 가사입니다. 각 줄을 {lang_name}로 번역하세요.

규칙:
- 입력과 같은 번호표 [번호] 를 앞에 붙여서 한 줄에 하나씩 출력한다. 예: [3] 번역한 글
- 줄을 합치거나 나누거나 빼지 않는다. 같은 가사가 반복돼도 줄마다 따로 번역한다.
- 앞뒤 줄의 문맥을 참고해 자연스럽게, 의미 위주로 옮긴다.
- 이미 {lang_name}이거나 추임새/의성어(la la la, 아아 등)인 줄은 그대로 둔다.
- 해설, 주석, 따옴표 장식을 붙이지 않는다.

입력:
{lines_text}"""


def detect_lang(lines: list[Line]) -> str:
    """가사가 어느 나라 글자인지: ko · ja · zh · en(로마자) · other."""
    letters = [c for x in lines for c in x.text if c.isalpha()]
    if not letters:
        return "other"

    def share(pat):
        return sum(1 for c in letters if re.match(pat, c)) / len(letters)
    if share("[\u3040-\u30ff]") >= 0.1:
        return "ja"
    if share("[\uac00-\ud7a3]") >= 0.3:
        return "ko"
    if share("[\u4e00-\u9fff]") >= 0.3:
        return "zh"
    return "en" if share("[A-Za-z\u00c0-\u024f]") >= 0.5 else "other"


def has_subs(lines: list[Line]) -> bool:
    """가사에 발음 · 번역 줄이 이미 들어 있는지."""
    rows = [x for x in lines if x.text]
    return bool(rows) and sum(1 for x in rows if x.subs) / len(rows) >= 0.3


def needs_translation(lines: list[Line], to: str = "ko") -> bool:
    n = sum(1 for x in lines if x.text)
    return 3 <= n <= MAX_LINES and not has_subs(lines) and not any(x.tr for x in lines) and detect_lang(lines) != to


def can_translate(lines: list[Line], to: str = "ko") -> str:
    """'번역' 버튼으로 시킬 수 있는지 ('' = 됨, 아니면 이유). 자동과 달리 이미 번역 줄이 있어도 됨."""
    n = sum(1 for x in lines if x.text)
    if n < 1 or detect_lang(lines) == to:
        return "한국어 가사라 번역할 게 없어요"
    return "가사가 너무 길어요" if n > MAX_LINES else ""


def parse_numbered(text: str, allowed: set[int]) -> dict[int, str]:
    """"[번호] 글" 줄들 → {번호: 글}. 번호 없이 이어지는 줄은 앞 번호에 붙임."""
    out: dict[int, str] = {}
    cur = None
    for row in re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", (text or "").strip()).split("\n"):
        m = re.match(r"^\s*\[(\d+)\]\s?(.*)$", row)
        if m:
            cur = int(m[1]) if int(m[1]) in allowed else None
            if cur is not None:
                out[cur] = m[2].strip()
        elif cur is not None and row.strip():
            out[cur] = (out[cur] + " " + row.strip()).strip()
    return out


def has_pron(lines: list[Line]) -> bool:
    """발음 줄이 이미 있는지 (알송은 발음 · 번역이 같이 들어서 두 줄)."""
    rows = [x for x in lines if x.text]
    return bool(rows) and (any(x.pr for x in rows) or sum(1 for x in rows if len(x.subs) >= 2) / len(rows) >= 0.3)


def needs_pron(lines: list[Line], english: bool = False) -> bool:
    """한글 발음을 붙일 만한 가사인지. 영어는 시켰을 때만."""
    n, lang = sum(1 for x in lines if x.text), detect_lang(lines)
    return 1 <= n <= MAX_LINES and not has_pron(lines) and lang != "ko" and (lang != "en" or english) and any(c.isalpha() for x in lines for c in x.text)


PRON_SYSTEM = "당신은 외국어 노래를 한국 사람이 따라 부를 수 있게 한글로 발음을 적는 사람입니다. 설명 없이 적은 줄들만 출력합니다."
PRON_PROMPT = """노래 "{title}" ({artist}) 의 가사입니다. 각 줄을 실제로 부르는 소리대로 한글로 적으세요.

규칙:
- 입력과 같은 번호표 [번호] 를 앞에 붙여서 한 줄에 하나씩 출력한다. 예: [3] 요루니 카케루
- 뜻을 번역하지 않는다. 소리만 적는다.
- 일본어 한자는 이 가사에서 부르는 읽기로 (노래에서 다르게 읽으면 그대로). は・へ・を 조사는 와・에・오, 장음은 늘여 적는다 (예: とうきょう -> 토오쿄오).
- 줄을 합치거나 나누거나 빼지 않는다. 띄어쓰기는 부를 때 끊는 대로.
- 이미 한글인 부분은 그대로 둔다. 해설, 괄호, 따옴표를 붙이지 않는다.

입력:
{lines_text}"""


def pronounce(lines: list[Line], title: str = "", artist: str = "") -> list[str]:
    """줄마다 한글 발음 ('' = 쉼 · 빠진 줄)."""
    return translate(lines, title, artist, system=PRON_SYSTEM, form=PRON_PROMPT, what="발음")


def translate(lines: list[Line], title: str = "", artist: str = "", lang: str = "ko", system: str = TR_SYSTEM, form: str = TR_PROMPT,
              what: str = "번역") -> list[str]:
    """줄마다 번역 ('' = 쉼 · 빠진 줄). 번호로 짝을 맞추고 빠진 줄만 한 번 더 물음. 많이 빠지면 ValueError."""
    if _ask is None:
        raise ValueError("LLM 이 연결돼 있지 않아요")
    todo = [(i, x.text[:MAX_LINE_CHARS]) for i, x in enumerate(lines) if x.text][:MAX_LINES]
    res: dict[int, str] = {}
    for k in range(0, len(todo), CHUNK):
        chunk = todo[k:k + CHUNK]
        left = chunk
        for _ in range(2):
            if not left:
                break
            prompt = form.format(title=title[:120] or "(제목 없음)", artist=artist[:80] or "(가수 없음)",
                                      lang_name=LANG_NAMES.get(lang, lang), lines_text="\n".join(f"[{i}] {t}" for i, t in left))
            got = parse_numbered(_ask(system, prompt, min(8192, 400 + 90 * len(left)), 0.2), {i for i, _ in left})
            res.update({i: v for i, v in got.items() if v})
            left = [(i, t) for i, t in left if i not in res]
        if len(left) > max(2, len(chunk) // 5):
            raise ValueError(f"{what}이 {len(left)}줄 빠졌어요")
    return [res.get(i, "") for i in range(len(lines))]


# ---------------- 키네틱 타이포그래피의 분위기 ----------------
THEMES = {
    "poster": "강한 두 색 대비, 힘찬 노래 · 록 · 힙합", "neon": "어두운 밤 도시 네온, 전자음악 · 댄스 · 시티팝",
    "paper": "종이와 먹, 서정적인 발라드 · 옛 느낌", "night": "별과 물결, 잔잔하고 쓸쓸하거나 꿈같은 노래",
    "glitch": "깨진 화면, 빠르고 공격적이거나 불안한 노래", "bubble": "파스텔 거품, 귀엽고 밝은 사랑 노래",
    "retro": "햇살과 무지개 줄무늬, 따뜻하고 흥겨운 노래", "mono": "흑백 기하 도형, 차갑고 세련되거나 담담한 노래",
    "fire": "타오르는 불꽃, 뜨겁고 격한 노래 · 록 · 투지", "water": "물속의 빛과 물결, 시원하거나 맑고 몽환적인 노래 · 여름",
    "holo": "무지갯빛 홀로그램, 세련된 아이돌 · 전자 팝", "comic": "만화 집중선과 폭발, 신나고 익살스러운 노래 · 애니메이션",
    "sakura": "흩날리는 벚꽃, 봄 · 설렘 · 이별", "space": "은하와 별 사이 비행, 웅장하거나 그리운 노래",
    "rain": "빗줄기와 흐린 빛망울, 잔잔하고 쓸쓸한 발라드 · 비 · 그리움", "synth": "노을 속 야자수와 도시, 시티팝 · 신스웨이브 · 드라이브",
    "grunge": "찢어 붙인 포스터와 스프레이, 거친 록 · 펑크 · 반항", "circuit": "회로와 떨어지는 픽셀, 보컬로이드 · 전자음악 · 게임",
    "snow": "내리는 눈과 반짝임, 겨울 · 크리스마스 · 포근한 노래"}
LOOK_SYSTEM = "당신은 가사 영상 디자이너입니다. 설명 없이 JSON 한 개만 출력합니다."
LOOK_PROMPT = """노래 "{title}" ({artist}) 의 가사를 읽고, 움직이는 가사 화면의 테마와 크게 강조할 낱말을 고르세요.

테마:
{themes}

규칙:
- theme: 노래의 분위기에 가장 어울리는 테마 이름 하나.
- words: 노래의 핵심 낱말 최대 12개. 가사에 적힌 글자 그대로 (번역하지 않음).

출력 형식: {{"theme": "", "words": [""]}}

가사:
{lyrics}"""


def pick_look(lines: list[Line], title: str = "", artist: str = "") -> dict:
    """{"theme": 이름, "words": [강조할 낱말]}. 응답을 못 읽으면 ValueError."""
    if _ask is None:
        raise ValueError("LLM 이 연결돼 있지 않아요")
    rows = list(dict.fromkeys(x.text[:MAX_LINE_CHARS] for x in lines if x.text))[:120]
    d = _json(_ask(LOOK_SYSTEM, LOOK_PROMPT.format(title=title[:120] or "(제목 없음)", artist=artist[:80] or "(가수 없음)",
                                                   themes="\n".join(f"- {k}: {v}" for k, v in THEMES.items()), lyrics="\n".join(rows)), 500, 0.3))
    if d is None or d.get("theme") not in THEMES:
        raise ValueError("LLM 응답을 읽지 못했어요")
    words, body = d.get("words"), "\n".join(rows)
    return {"theme": d["theme"], "words": [w.strip() for w in (words if isinstance(words, list) else []) if isinstance(w, str) and w.strip()
                                           and w.strip() in body][:12]}


def _json(text: str) -> dict | None:
    """응답 속의 첫 JSON."""
    at = (text or "").find("{")
    try:
        d = json.JSONDecoder().raw_decode(text[at:])[0] if at >= 0 else None
    except ValueError:
        d = None
    return d if isinstance(d, dict) else None


# ---------------- 검색어 보정 ----------------
FIX_SYSTEM = "당신은 음악 메타데이터 정리 도구입니다. 설명 없이 JSON 한 개만 출력합니다."
FIX_PROMPT = """미디어 플레이어(유튜브, 스포티파이 등)가 알려 준 정보입니다. 한국 가사 DB(알송)에서 검색할 수 있게 정리하세요.

제목: {title}
가수/채널: {artist}

규칙:
- 음악이 아니면(게임 방송, 뉴스, 강의, 예능, 브이로그 등) is_music 을 false 로.
- 제목에서 (Official MV), [MV], Lyrics, 가사, feat. 표기, 채널 꼬리표 같은 잡음을 뺀다.
- 로마자로 적힌 일본어/한국어 곡명은 확실할 때만 원래 표기로 바꾼다 (예: Kiseki -> キセキ). 모르면 그대로 둔다.
- 가수가 채널명이면 그대로, "- Topic"/VEVO/레이블처럼 가수가 아닌 채널이면 제목에서 가수를 찾고 모르면 빈 문자열.
- candidates: 검색에 쓸 후보를 가능성 높은 순으로 최대 3개. 각각 {{"title": "", "artist": ""}}.
  같은 곡의 다른 표기(원어 / 한국어에서 쓰는 표기 / 영어)가 있으면 후보로 넣는다.
- 지어내지 않는다. 확실하지 않으면 입력을 정리만 해서 쓴다.
- lang: 노래의 언어 (ja, ko, en, zh, other).
- korean: 일본 노래(ja)이고 가수를 알 때만 채우고, 아니면 빈 배열. 한국 사람이 올린 한글 제목으로 최대 3개, 이 순서로:
  한국에서 알려진 제목이나 자연스러운 한국어 번역 (예: 夜に駆ける -> 밤을 달리다), 다른 흔한 번역, 한글 발음 (예: 요루니 카케루).
  artist 는 가수의 한글 표기 (예: YOASOBI -> 요아소비).

출력 형식: {{"is_music": true, "lang": "", "candidates": [{{"title": "", "artist": ""}}], "korean": [{{"title": "", "artist": ""}}]}}"""


def fix_query(title: str, artist: str) -> list[Query] | None:
    """못 찾은 곡의 다른 검색어. None = 음악이 아님. 응답을 못 읽으면 ValueError."""
    if _ask is None:
        return []
    text = _ask(FIX_SYSTEM, FIX_PROMPT.format(title=title[:200], artist=artist[:120] or "(없음)"), 600, 0.1)
    at = (text or "").find("{")
    try:
        d = json.JSONDecoder().raw_decode(text[at:])[0] if at >= 0 else None
    except ValueError:
        d = None
    if not isinstance(d, dict):
        raise ValueError("LLM 응답을 읽지 못했어요")
    if str(d.get("is_music", True)).strip().lower() in ("false", "no", "0"):
        return None

    def pairs(key):
        rows = d.get(key)
        return [tuple(str(c.get(k) or "").strip() for k in ("title", "artist")) for c in (rows if isinstance(rows, list) else [])
                if isinstance(c, dict)]
    out = []
    for t, a in pairs("candidates"):
        for q in (Query(t, a, a), Query(t, "", a)):
            if t and q not in out:
                out.append(q)
    out = out[:6]
    if str(d.get("lang") or "").strip().lower() != "ja" and not re.search("[\u3040-\u30ff]", title + artist):
        return out
    known = ["" if looks_like_channel(artist) else clean_artist(artist)] + [a for _t, a in pairs("candidates")]
    for t, a in pairs("korean")[:3]:                        # 일본 곡: 알송에 한국어 제목으로 올라온 것 (가수 표기는 제각각이라 다 봐 줌)
        names = tuple(dict.fromkeys(x for x in [a, *known] if x))
        if names and re.search("[\uac00-\ud7a3]", t):
            out += [Query(t, n, names=names) for n in names[:2]]
    return out
