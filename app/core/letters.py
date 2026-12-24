"""노래방 글자 맞추기: 나뉜 보컬을 들어 가사의 글자마다 언제 부르는지 찾음 (강제 정렬). Qt 를 쓰지 않음.
가사 줄 → 음소(phones · plan) → 'DdkStem align' 이 준 0.02초마다의 음소 확률 → 비터비(align) → 글자마다 시각.
노래방은 소리를 6초 늦추고 스템은 2초쯤이면 나오므로, 들리기 4초쯤 전에 맞출 수 있음 (처음 듣는 곡부터).
줄이 끝나면 한 번 더 맞춰 곡마다 저장해 두고(보컬 소리는 저장 안 함) 다음엔 그것을 씀.
시각은 모두 '곡 위치'(heard_pos). 싱크 보정은 줄의 시작을 찾을 때만 뺌.
모델 = wav2vec2-lv-60-espeak-cv-ft (Meta, Apache-2.0), 영어 발음 = CMUdict.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import struct
import subprocess
import sys
import threading
import time
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import paths, stems
from .karaoke import VocalTap

DELAY_MS = 6000                      # 노래방에서 소리를 늦추는 길이 (engine/apo/StemShm.h 의 kStemMaxDelay 까지)
MODEL = "letters"                    # stems.MODELS 의 이름
RATE, HOP = 16000, 0.02
WIN_S = 12.0                         # 늘 이만큼을 한 번에 (길이가 바뀌면 그래픽 카드가 다시 준비하느라 3배 걸림)
BEFORE_S, AFTER_S = 2.6, 0.8         # 가사 시각이 틀릴 수 있는 만큼 줄의 앞뒤로 더 들음 (알송은 1초쯤, 가끔 2초 넘게 늦음)
LINE_S = 10.4                        # 한 줄은 길어야 이만큼
SURE, SURE_LIVE = -3.3, -3.6         # 이보다 낮으면 자신 없음 → 안 채움 (맞는 가사는 보통 -3 위, 틀린 가사는 -3.3 아래)
KNOWN_S = 1.6                        # 이 곡의 가사가 얼마나 늦는지 배운 뒤에는 앞뒤로 이만큼
NEAR_S, EASY = 0.8, 1.2              # 배운 자리에서 이 안에 찾은 줄은 덜 또렷해도 (자신이 이만큼 더 낮아도) 믿음
MISS, OTHER, FAR, SKIP = 6.0, 8.0, 1.5, 5.0     # 맞출 때의 벌점: 안 들리는 음소 · 가사에 없는 소리 · 가사 시각에서 벗어난 1초 · 건너뛴 줄
GAP = 2.5                            # 〃 줄 안에서 쉬는 1초 (첫 글자나 끝 글자만 옆 줄의 소리에 붙지 않게)
STILL_S = 0.9                        # 줄이 끝나고 이만큼 더 들으면 그 줄은 다 맞춘 것
SLOW_MS = 450.0                      # 이보다 느린 그래픽 카드: 듣는 중에는 안 맞추고, 끝난 줄만 저장해 다음에 씀
HOLD_S = 1.2                         # 한 글자가 차오르는 가장 긴 시간

# 음소 → 모델의 번호 (vocab.json 에서 쓰는 것만)
ID = {"k": 11, "n": 4, "t": 6, "ɾ": 15, "m": 13, "p": 18, "s": 5, "tɕ": 84, "h": 39, "a": 9, "ɛ": 14, "ʌ": 33, "e": 16, "o": 19, "u": 34,
      "ɯ": 120, "i": 10, "j": 24, "w": 32, "ŋ": 42, "l": 8, "ɑː": 41, "æ": 36, "ə": 7, "ɔː": 67, "aʊ": 53, "aɪ": 37, "b": 26, "tʃ": 66, "d": 12,
      "ð": 22, "ɜː": 63, "ɚ": 43, "eɪ": 44, "f": 23, "ɡ": 35, "ɪ": 17, "iː": 30, "dʒ": 60, "oʊ": 49, "ɔɪ": 100, "ɹ": 27, "ʃ": 38, "θ": 52,
      "ʊ": 29, "uː": 46, "v": 25, "z": 21, "ʒ": 65, "ɕ": 74, "ts": 54, "dʑ": 121, "ɸ": 313}

# ---------------- 글자 → 음소 ----------------
_FIRST = "k k n t t ɾ m p p s s _ tɕ tɕ tɕ k t p h".split()
_MID = [x.split() for x in "a|ɛ|j a|j ɛ|ʌ|e|j ʌ|j e|o|w a|w ɛ|w e|j o|u|w ʌ|w e|w i|j u|ɯ|ɯ i|i".split("|")]
_LAST = "_ k k k n n n t l l l l l l l l m p p t t ŋ t t k t p _".split()
_KANA = dict(zip("あいうえおかきくけこさしすせそたちつてとなにぬねのはひふへほまみむめもやゆよらりるれろわをんがぎぐげござじずぜぞだぢづでどばびぶべぼぱぴぷぺぽ",
                 "a i u e o ka ki ku ke ko sa ɕi su se so ta tɕi tsu te to na ni nu ne no ha hi ɸu he ho ma mi mu me mo ja ju jo ɾa ɾi ɾu ɾe ɾo wa o n "
                 "ɡa ɡi ɡu ɡe ɡo za dʑi zu ze zo da dʑi zu de do ba bi bu be bo pa pi pu pe po".split()))
_SMALL = {"ゃ": "a", "ゅ": "u", "ょ": "o", "ぁ": "a", "ぃ": "i", "ぅ": "u", "ぇ": "e", "ぉ": "o"}
_ARPA = dict(zip("AA AE AH AO AW AY B CH D DH EH ER EY F G HH IH IY JH K L M N NG OW OY P R S SH T TH UH UW V W Y Z ZH".split(),
                 "ɑː æ ʌ ɔː aʊ aɪ b tʃ d ð ɛ ɜː eɪ f ɡ h ɪ iː dʒ k l m n ŋ oʊ ɔɪ p ɹ s ʃ t θ ʊ uː v w j z ʒ".split())) | {"AH0": "ə", "ER0": "ɚ", "IY0": "i"}
_SPELL = [(a, b.split()) for a, b in (x.split("=") for x in (                # 사전에 없는 영어 낱말
    "tion=ʃ ə n|ough=ʌ f|igh=aɪ|tch=tʃ|sch=s k|ch=tʃ|sh=ʃ|th=θ|ph=f|wh=w|ck=k|ng=ŋ|qu=k w|ee=iː|ea=iː|oo=uː|ou=aʊ|ow=oʊ|ai=eɪ|ay=eɪ|oy=ɔɪ|oi=ɔɪ|"
    "au=ɔː|aw=ɔː|ey=i|er=ɚ|ar=ɑː ɹ|or=ɔː ɹ|a=æ|b=b|c=k|d=d|e=ɛ|f=f|g=ɡ|h=h|i=ɪ|j=dʒ|k=k|l=l|m=m|n=n|o=oʊ|p=p|q=k|r=ɹ|s=s|t=t|u=ʌ|v=v|w=w|x=k s|y=i|z=z").split("|"))]
_words: bytes | None = None


def _look_up(w: str) -> list[str] | None:
    global _words
    if _words is None:
        try:
            _words = gzip.decompress((paths.assets_dir() / "letters" / "cmudict.gz").read_bytes())
        except OSError:
            _words = b"\n"
    key = b"\n" + w.encode() + b" "
    i = _words.find(key)
    return None if i < 0 else [_ARPA.get(p) or _ARPA[p.rstrip("0")] for p in _words[i + len(key):_words.index(b"\n", i + 1)].decode().split()]


@lru_cache(4000)
def english(word: str) -> list[str]:
    w = re.sub(r"[^a-z']", "", word.lower().replace("’", "'"))
    bare = w.strip("'")
    for c in (w, bare, bare + "g" if w.endswith("in'") else "", bare.replace("'", "")):
        got = _look_up(c) if c else None
        if got:
            return got
    w = re.sub(r"(.)\1+", r"\1", bare.replace("'", ""))
    if len(w) > 3:
        w = re.sub(r"(?<=[^aeiou])e$", "", w)
    out: list[str] = []
    while w:
        a, b = next(((a, b) for a, b in _SPELL if w.startswith(a)), (w[0], []))
        out += b
        w = w[len(a):]
    return out


def hangul(ch: str) -> list[str]:
    c = ord(ch) - 0xAC00
    return [x for x in (_FIRST[c // 588], *_MID[c % 588 // 28], _LAST[c % 28]) if x != "_"]


def _hira(c: str) -> str:
    return chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c


def kana(text: str, i: int) -> tuple[list[str], int]:
    """text[i] 의 가나 (뒤의 작은 글자까지) → (음소들, 글자 수)."""
    c, nx = _hira(text[i]), _hira(text[i + 1]) if i + 1 < len(text) else ""
    if c not in _KANA:                                     # っ · ー · 홀로 있는 작은 글자
        return ([_SMALL[c]] if c in _SMALL else []), 1
    s = _KANA[c]
    p = [s] if len(s) == 1 else [s[:-1], s[-1]]
    if nx in _SMALL:
        return p[:-1] + ([] if len(p) < 2 or p[0] in ("ɕ", "tɕ", "dʑ") or nx not in "ゃゅょ" else ["j"]) + [_SMALL[nx]], 2
    return p, 1


_HAN = re.compile("[㐀-鿿々〆]")
_TOKEN = re.compile("[가-힣]|[A-Za-zÀ-ɏ][A-Za-zÀ-ɏ'’]*|[ぁ-ゖァ-ヶー]|.", re.S)


@dataclass
class Part:
    """이어서 부르는 한 덩어리: 글자 [a, b) 와 그 음소들."""
    a: int
    b: int
    ps: list[str]


def phones(text: str) -> list[Part] | None:
    """부르는 글자마다. 읽는 법을 모르는 글자(한자 · 키릴 …)가 있으면 None. 숫자 · 기호는 건너뜀."""
    out, i = [], 0
    while i < len(text):
        w = _TOKEN.match(text, i).group()
        c, n = w[0], len(w)
        if "가" <= c <= "힣":
            out.append(Part(i, i + 1, hangul(c)))
        elif "ぁ" <= c <= "ヶ" or c == "ー":
            ps, n = kana(text, i)
            out.append(Part(i, i + n, ps))
        elif c.isalpha():
            if c > "ɏ" or _HAN.match(c):
                return None
            out.append(Part(i, i + n, english(w)))
        elif _HAN.match(c):
            return None
        i += n
    return out


# ---------------- 원문 ↔ 발음 줄 ----------------
_KIND = {p: k for k, ps in enumerate(("k ɡ", "t d tɕ dʑ ts tʃ dʒ s z ɕ ʃ θ ð", "n m ŋ", "ɾ l ɹ", "p b ɸ h f v", "w", "j", "a ɑː ʌ æ ə", "i iː ɪ", "u uː ɯ ʊ",
                                              "e ɛ eɪ", "o ɔː oʊ")) for p in ps.split()}


def _differ(a: list[str], b: list[str]) -> float:
    if not a:                                              # っ · ー
        return 0.4 * len(b)
    same = sum(_KIND.get(x) == _KIND.get(y) for x, y in zip(a, b))
    return max(len(a), len(b)) - same


def spread(text: str, ps: list[str]) -> list[tuple[int, int]]:
    """발음 줄의 음소들을 원문의 글자에 나눔: [(글자, 몇 번째 음소부터)]. 가나는 제 소리에, 한자는 남는 만큼."""
    us, i = [], 0                                          # (글자, 가나의 음소 또는 None = 한자)
    while i < len(text):
        c, n = text[i], 1
        if "ぁ" <= c <= "ヶ" or c == "ー":
            p, n = kana(text, i)
            us.append((i, p))
        elif "가" <= c <= "힣":
            us.append((i, hangul(c)))
        elif c.isalpha():
            us.append((i, None))
        i += n
    if not us or not ps:
        return []
    chinese = all(p is None for _i, p in us)               # 한자뿐: 한 글자가 한 음절
    m, big = len(ps), 1e9
    cost, back = [0.0] + [big] * m, []
    for _i, p in us:
        new, frm = [big] * (m + 1), [0] * (m + 1)
        for j in range(m + 1):
            if cost[j] >= big:
                continue
            for k in range(0, (9 if p is None else len(p) + 3)):
                if j + k > m:
                    break
                c = cost[j] + (_differ(p, ps[j:j + k]) if p is not None else 3.0 if k == 0 else 0.15 * abs(k - (2.5 if chinese else 4)) + 0.3 * (_KIND.get(ps[j], 0) == 2 and k == 1))
                if c < new[j + k]:
                    new[j + k], frm[j + k] = c, j
        cost = new
        back.append(frm)
    if cost[m] >= big:                                     # 글자 수가 너무 안 맞음: 고르게
        return [(i, round(k * m / len(us))) for k, (i, _p) in enumerate(us)]
    out, j = [], m
    for (i, _p), frm in zip(reversed(us), reversed(back)):
        j = frm[j]
        out.append((i, j))
    return out[::-1]


@dataclass
class Plan:
    """한 줄을 맞출 준비: 음소들과, 화면의 두 줄(원문 · 발음)에서 어느 글자가 몇 번째 음소부터인지."""
    ids: list[int]
    main: list[tuple[int, int]]
    pron: list[tuple[int, int]]
    ends: tuple[int, int] = (0, 0)                         # 두 줄의 부르는 마지막 글자 다음


def _marks(parts: list[Part]) -> tuple[list[str], list[tuple[int, int]]]:
    ps, at = [], []
    for p in parts:
        if p.ps and p.b - p.a > 1:           # 낱말: 안에서도 고르게
            at += [(p.a + round(k * (p.b - p.a) / len(p.ps)), len(ps) + k) for k in range(len(p.ps))]
        elif p.ps:
            at.append((p.a, len(ps)))
        ps += p.ps
    return ps, at


def _word_ends(text: str) -> list[tuple[int, int]]:
    return [m.span() for m in re.finditer(r"\S+", text)]


def plan(text: str, pron: str = "") -> Plan | None:
    """맞출 수 없는 줄이면 None."""
    a, b = phones(text), phones(pron) if pron else None
    by_pron = b is not None and (a is None or re.search("[ぁ-ヶ]", text) is not None)
    if by_pron:
        ps, pr = _marks(b)
        main = spread(text, ps)
    elif a is not None:
        ps, main = _marks(a)
        pr, ws, vs = [], _word_ends(text), _word_ends(pron)
        if vs and ps:                                      # 낱말 수가 같으면 낱말끼리, 아니면 줄 전체를 고르게
            pairs = list(zip(ws, vs)) if len(ws) == len(vs) else [((0, len(text)), (0, len(pron)))]
            for (x0, x1), (y0, y1) in pairs:
                ts = [t for c, t in main if x0 <= c < x1]
                pr += [(y0 + round(k * (y1 - y0) / len(ts)), t) for k, t in enumerate(ts)]
    else:
        return None
    ids = [ID[p] for p in ps]
    if len(ids) < 3:
        return None
    return Plan(ids, main, pr, (len(text.rstrip()), len(pron.rstrip())))


# ---------------- 맞추기 ----------------
def best_path(x: np.ndarray, skip: np.ndarray, first: np.ndarray) -> np.ndarray:
    """x [프레임][상태] 로그 확률 → 프레임마다 상태 (짝수 = 쉼, 2k+1 = k번째 음소).
    skip = 쉼을 안 거치고 와도 되는 상태, first = 시작할 수 있는 상태의 점수. 끝은 어디여도 됨 (아직 부르는 중)."""
    frames, n = x.shape
    d = x[0] + first
    back = np.zeros((frames, n), np.int8)
    a, b, c = np.empty(n), np.empty(n), np.arange(n)
    for t in range(1, frames):
        a[0], a[1:] = -1e9, d[:-1]
        b[:2], b[2:] = -1e9, d[:-2]
        b[~skip] = -1e9
        m = np.stack((d, a, b))
        k = m.argmax(0)
        back[t] = k
        d = m[k, c] + x[t]
    j = int(d.argmax())
    path = np.zeros(frames, int)
    for t in range(frames - 1, -1, -1):
        path[t] = j
        j -= int(back[t, j])
    return path


def align(e: np.ndarray, lines: list[list[int]], spans: list[tuple[float, float]]) -> list[tuple[np.ndarray, float, float]]:
    """이어지는 줄들을 차례대로 한 번에 맞춤. e [프레임][쉼 · 줄들의 음소 · 가장 큰 것] 로그 확률, spans = 줄마다 부를 만한 (처음, 끝) 프레임.
    → 줄마다 (음소의 시작 프레임 — 아직이면 nan, 마지막 음소가 끝난 프레임, 자신 있는 만큼)."""
    ids, top = [i for x in lines for i in x], e[:, -1]
    n, at = 2 * len(ids) + 1, np.cumsum([0] + [len(x) for x in lines])
    x = np.empty((len(e), n))
    x[:, 0::2] = e[:, :1] - GAP * HOP
    x[:, 1::2] = np.maximum(e[:, 1:-1], top[:, None] - MISS)      # 흐리게 부른 소리 하나에 걸려 멈추지 않게
    x[:, 2 * at] = np.maximum(e[:, :1], top[:, None] - OTHER)      # 줄 사이에는 가사에 없는 소리가 있을 수 있음
    t = np.arange(len(e))
    for k, (a, b) in enumerate(spans):                     # 가사 시각에서 많이 벗어난 곳은 덜 믿음
        far = np.maximum(0, a - t) + np.maximum(0, t - b)
        x[:, 2 * at[k] + 1:2 * at[k + 1]] -= FAR * HOP * far[:, None]
    skip = np.zeros(n, bool)
    skip[3::2] = np.asarray(ids[1:]) != np.asarray(ids[:-1])      # 같은 음소끼리는 쉼을 거쳐야
    first = np.full(n, -1e9)
    first[2 * at[:-1]] = -SKIP * np.arange(len(lines))
    first[1] = 0.0
    path = best_path(x, skip, first)
    seen, out = {}, []
    for f, j in enumerate(path):
        if j % 2:
            p = seen.setdefault(j // 2, [f, f])
            p[1] = f
    for a, b in zip(at[:-1], at[1:]):
        go, sure, end = np.full(b - a, np.nan), [], 0.0
        last = max((k for k in range(a, b) if k in seen), default=a - 1)
        for k in range(a, last + 1):
            if k in seen:
                f, g = seen[k]
                go[k - a], end = f, g + 1
                sure.append(max(-12.0, float((e[f:g + 1, k + 1] - top[f:g + 1]).max())))
            else:
                sure.append(-12.0)
        out.append((go, end, float(np.mean(sure)) if sure else -12.0))
    return out


class Sung:
    """한 줄의 음소마다 시각 (곡 위치) → 그때까지 부른 글자. rough = 못 맞춰서 어림한 것."""

    def __init__(self, p: Plan, at: list[float], end: float, rough: bool = False):
        self.plan, self.at, self.end, self.rough = p, at, end, rough
        self._rows = [self._row(m, e) for m, e in ((p.main, p.ends[0]), (p.pron, p.ends[1]))]

    def _row(self, marks, last) -> tuple[list[float], list[float]]:
        ts, cs = [], []
        for c, k in marks:
            if k < len(self.at) and self.at[k] == self.at[k]:
                t = max(self.at[k], ts[-1]) if ts else self.at[k]
                if ts and t - ts[-1] > HOLD_S:             # 길게 쉬었다 부름: 앞 글자는 다 채워 놓고 기다림
                    ts.append(ts[-1] + HOLD_S)
                    cs.append(float(c))
                ts.append(t)
                cs.append(float(c))
        if ts and self.done():
            ts.append(min(max(self.end, ts[-1] + 0.12), ts[-1] + HOLD_S))
            cs.append(float(last))
        return ts, cs

    def done(self) -> bool:
        return bool(self.at) and self.at[-1] == self.at[-1]

    def upto(self, t: float) -> tuple[float, float]:
        """t 까지 부른 글자 수 (원문, 발음). 3.4 = 네 번째 글자를 40 % 부름."""
        out = []
        for ts, cs in self._rows:
            i = bisect_right(ts, t)
            if i == 0:
                out.append(0.0)
            elif i == len(ts):
                out.append(cs[-1])
            else:
                out.append(cs[i - 1] + (cs[i] - cs[i - 1]) * (t - ts[i - 1]) / max(1e-6, ts[i] - ts[i - 1]))
        return out[0], out[1]


# ---------------- 곡마다 저장 ----------------
class Store:
    VERSION = 3

    def __init__(self, folder: Path | None = None):
        self.dir = Path(folder) if folder else Path(paths.user_dir()) / "letters"

    def _file(self, key: str) -> Path:
        return self.dir / (hashlib.sha1(key.encode("utf-8")).hexdigest() + ".json")

    def read(self, key: str, duration: float) -> dict[str, list[float]]:
        try:
            d = json.loads(self._file(key).read_text("utf-8"))
            if d["v"] != self.VERSION or duration > 0 and d["duration"] and abs(d["duration"] - duration) > 3:      # 이름만 같은 다른 버전 (라이브 등)
                return {}
            return {str(k): [float(x) for x in v] for k, v in d["lines"].items()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def write(self, key: str, duration: float, lines: dict[str, list[float]]):
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            f = self._file(key)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(json.dumps({"v": self.VERSION, "duration": duration, "lines": lines}, separators=(",", ":")), "utf-8")
            tmp.replace(f)
        except OSError:
            pass


# ---------------- 계산 프로그램 ----------------
class Engine:
    """DdkStem align. 한 스레드에서만 씀 (답이 올 때까지 기다림)."""

    def __init__(self, command=None):
        exe = stems.stem_exe()
        cmd = command or ([str(exe), "align", str(stems.model_dir())] if exe else None)
        if cmd is None:
            raise OSError("no DdkStem")
        self._p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                   creationflags=0x08000000 if sys.platform == "win32" else 0)
        self.ms = 0.0
        while True:
            s = self._p.stdout.readline().decode("utf-8", "replace").strip()
            if s == "ready":
                break
            if not s or s.startswith(("error", "unsupported", "usage")):      # usage = 예전 엔진
                self.close()
                raise OSError(s or "DdkStem align ended")

    def emit(self, x: np.ndarray, ids: list[int]) -> np.ndarray | None:
        """16 kHz 소리 → [프레임][쉼 · ids · 가장 큰 것]. 못 했으면 None."""
        x = np.asarray(x, np.float32)
        x = (x - x.mean()) / (x.std() + 1e-7)
        want = [0, *ids]
        self._p.stdin.write(struct.pack("<2I", len(x), len(want)) + np.asarray(want, "<i4").tobytes() + x.astype("<f4").tobytes())
        self._p.stdin.flush()
        n, ms = struct.unpack("<If", self._read(8))
        y = np.frombuffer(self._read(4 * n * (len(want) + 1)), "<f4").reshape(n, len(want) + 1)
        if not n or not np.isfinite(y).all():
            return None
        self.ms = ms if not self.ms else self.ms + 0.2 * (ms - self.ms)
        return y.astype(np.float64)

    def _read(self, n: int) -> bytes:
        b = self._p.stdout.read(n)
        if len(b) != n:
            raise OSError("DdkStem align ended")
        return b

    def close(self):
        for f in (self._p.stdin, self._p.stdout):
            try:
                f.close()
            except OSError:
                pass
        try:
            self._p.wait(1.0)
        except subprocess.TimeoutExpired:
            self._p.kill()


def to_16k(x: np.ndarray, rate: int, n: int) -> np.ndarray:
    """x (rate) → n 샘플 (16 kHz)."""
    f, keep = np.fft.rfft(x), n // 2 + 1
    y = np.zeros(keep, complex)
    k = min(keep, len(f), int(7800 * len(x) / rate))
    y[:k] = f[:k]
    return np.fft.irfft(y, n) * (n / len(x))


# ---------------- 듣는 동안 ----------------
@dataclass
class _Line:
    t: float                             # 가사 시각
    until: float                         # 다음 줄의 가사 시각
    plan: Plan
    key: str                             # 저장할 때 이름


@dataclass
class _Song:
    key: str = ""
    duration: float = 0.0
    lines: list[_Line] = field(default_factory=list)
    sung: dict[float, Sung] = field(default_factory=dict)      # 가사 시각 → 찾은 것
    final: dict[str, list[float]] = field(default_factory=dict)
    changed: bool = False
    tried: set = field(default_factory=set)                    # 다 들은 줄

    def lag(self, off: float) -> float | None:
        """가사 시각보다 이만큼 뒤에 부름 (초, 음수 = 가사가 늦음). 맞춘 줄이 적으면 None."""
        d = [self.final[x.key][0] - (x.t - off) for x in self.lines if x.key in self.final]
        return float(np.median(d)) if len(d) >= 3 else None

    def guess(self, off: float, pos: float):
        """또렷이 안 들려서 못 맞춘 줄이 시작할 때가 되면: 배운 늦음과 빠르기로 고르게 채움 (저장은 안 함)."""
        lag = self.lag(off)
        x = None if lag is None else next((x for x in reversed(self.lines) if x.t - off + lag <= pos), None)
        if x is None or x.t in self.sung:
            return
        got = [self.final[y.key] for y in self.lines if y.key in self.final]
        a, n = x.t - off + lag, len(x.plan.ids)
        each = min(float(np.median([(f[-1] - f[0]) / (len(f) - 1) for f in got])), max(0.3, x.until - x.t) * 0.95 / n)
        self.sung[x.t] = Sung(x.plan, [a + k * each for k in range(n)], a + n * each, True)


class Letters:
    """노래방을 켠 동안 스레드 하나에서 보컬을 듣고 맞춤. 화면은 0.1초마다 mark() 로 지금 자리를 알려 주고 upto() 로 읽음."""

    def __init__(self, tap=VocalTap, engine=Engine, store: Store | None = None):
        self._new_tap, self._new_engine, self.store = tap, engine, store or Store()
        self.device = ""
        self.state = "off"                                     # off · loading · on · slow · error
        self.error = ""
        self._song = _Song()
        self._want: tuple | None = None                        # 새 곡 (듣는 스레드가 준비함)
        self._stop: threading.Event | None = None
        self._base: deque = deque(maxlen=9)                    # 프레임 0 의 곡 위치 (최근 것들의 가운데 값을 씀)
        self._gen, self._from, self._head, self._off = None, 0, 0, 0.0
        self._ok = False                                       # 지금 소리와 가사 자리가 이어져 있음

    # ---------- 화면 스레드 ----------
    @property
    def running(self) -> bool:
        return self._stop is not None

    def start(self):
        if self._stop is None:
            self._stop, self.state, self.error = threading.Event(), "loading", ""
            threading.Thread(target=self._run, args=(self._stop,), daemon=True).start()

    def stop(self):
        if self._stop is not None:
            self._stop.set()
            self._stop = None
        self.state, self._ok = "off", False
        self._save(self._song)

    def set_song(self, key: str, duration: float, lines):
        """lines = [(가사 시각, 원문, 발음)] 시각 차례. 곡이나 가사가 바뀌었을 때만."""
        old, self._song = self._song, _Song()
        self._save(old)
        self._want = key, duration, list(lines)

    def _load(self):
        want, self._want = self._want, None
        if want is None:
            return
        key, duration, lines = want
        s, saved = _Song(key, duration), self.store.read(key, duration) if key else {}
        for i, (t, text, pron) in enumerate(lines):
            p = plan(text, pron) if text.strip() else None
            if p is None:
                continue
            until = lines[i + 1][0] if i + 1 < len(lines) else t + LINE_S      # 마지막 줄은 곡이 끝날 때까지
            x = _Line(t, until, p, f"{i}|{hashlib.sha1(json.dumps([text, p.ids]).encode()).hexdigest()[:12]}")
            s.lines.append(x)
            got = saved.get(x.key)
            if got and len(got) == len(p.ids) + 1:
                s.final[x.key], s.sung[t] = got, Sung(p, got[:-1], got[-1])
        if self._want is None:
            self._song = s

    def mark(self, line, pos: float, offset: float, live: bool, begin: tuple[float, float] | None = None):
        """line = VocalTap.line() · pos = 지금 들리는 곡 위치 · live = 재생 중 (멈췄거나 가사와 다른 곡이면 False).
        begin = 옮긴 자리의 소리가 나오기를 기다리는 중: 그 (프레임, 곡 위치) — 소리는 이미 들어오고 있으므로 미리 맞춰 둠."""
        if line is None or line[2] <= 0 or not live:
            self._ok = False
            return
        gen, write, delay, rate = line
        head = write - delay
        base = pos - head / rate if begin is None else begin[1] - begin[0] / rate
        if gen != self._gen or not self._ok or self._base and abs(base - self._base[-1]) > 0.25:      # 되감기 · 멈춤 뒤: 여기서부터 새로
            self._gen, self._from = gen, max(0, head if begin is None else int(begin[0]))
            self._base.clear()
            for t in [t for t, s in list(self._song.sung.items()) if s.rough]:      # 어림한 줄은 다시 (그 사이 더 배웠음)
                self._song.sung.pop(t, None)
        self._base.append(base)
        self._head, self._off, self._ok = head, offset, True
        self._song.guess(offset, pos)

    def upto(self, t: float, pos: float) -> tuple[float, float] | None:
        """가사 시각 t 의 줄을 곡 위치 pos 까지 부른 글자 수 (원문, 발음). 모르면 None."""
        s = self._song.sung.get(t)
        return s.upto(pos) if s is not None else None

    def share(self, t: float, pos: float) -> float | None:
        """가사 시각 t 의 줄을 얼마나 불렀는지 0~1. 모르면 None."""
        s = self._song.sung.get(t)
        return None if s is None else max(a / max(1, n) for a, n in zip(s.upto(pos), s.plan.ends))

    def lag(self, key: str, offset: float) -> tuple[float, int] | None:
        """이 곡을 가사 시각보다 얼마나 뒤에 부르는지 (초, 음수 = 가사가 늦음)와 맞춘 줄 수. 아직 모르면 None."""
        s = self._song
        got = s.lag(offset) if s.key and s.key == key else None
        return None if got is None else (got, len(s.final))

    def _save(self, s: _Song):
        if s.changed and s.key:
            s.changed = False
            self.store.write(s.key, s.duration, dict(s.final))

    # ---------- 듣는 스레드 ----------
    def _run(self, stop: threading.Event):
        tap, eng = self._new_tap(), None
        buf, end, gen, rate = np.zeros(0, np.float32), 0, None, 0
        try:
            eng = self._new_engine()
            if not stop.is_set():
                self.state = "on"
            while not stop.wait(0.05):
                self._load()
                got = tap.read(self.device)
                if got is None:
                    continue
                g, at = tap.seen
                if g != gen or got[2] != rate or at - len(got[0]) != end:
                    buf, gen, rate = np.zeros(0, np.float32), g, got[2]
                buf, end = np.concatenate([buf, got[0]])[-int((WIN_S + 1) * rate):], at
                if self._ok and self._base and g == self._gen:
                    self._listen(eng, buf, end, rate)
                    if not stop.is_set():
                        self.state = "slow" if eng.ms > SLOW_MS else "on"
        except Exception as e:  # noqa: BLE001 - 글자만 안 차오르고 노래방은 그대로
            if not stop.is_set():
                self.state, self.error = "error", str(e) or type(e).__name__
        finally:
            tap.close()
            if eng is not None:
                eng.close()

    def _listen(self, eng, buf: np.ndarray, end: int, rate: int):
        """buf 의 끝 = 프레임 end. 지금 들려 있는 데까지로 걸친 줄들을 맞춤."""
        song, base, off, begun = self._song, float(np.median(list(self._base))), self._off, self._from
        cover, since = base + end / rate, base + begun / rate  # 들은 끝 · 믿을 수 있는 처음 (곡 위치)
        now, start = base + self._head / rate, cover - WIN_S
        lag = song.lag(off)
        early, late = (BEFORE_S, AFTER_S) if lag is None else (KNOWN_S - lag, KNOWN_S + lag)
        todo, a = [], max(start, since)                        # (줄, 부를 만한 처음, 끝)
        for x in song.lines:
            lo, hi = x.t - off - early, min(x.until, x.t + LINE_S) - off + late
            if song.duration > x.t - off + 2:
                hi = min(hi, song.duration - 0.5)              # 마지막 줄은 곡이 끝날 때까지
            if lo + 0.4 > cover:
                break
            if x.key in song.final:                            # 맞춘 줄 다음부터
                last = song.final[x.key][-1]
                if last < cover - 0.4 and last > a - 1.0 or not todo:
                    todo.clear()
                    a = max(a, last - 0.06)
            elif hi > a and (hi > start + 1.0):
                todo.append((x, lo, hi))
        if all(x.key in song.tried for x, *_ in todo) or cover - a < 0.6:
            return
        if eng.ms > SLOW_MS and not any(hi <= cover and x.key not in song.tried for x, _lo, hi in todo):
            return
        n = int(WIN_S * rate)
        ids = sorted({i for x, *_ in todo for i in x.plan.ids})
        e = eng.emit(to_16k(np.concatenate([np.zeros(max(0, n - len(buf)), np.float32), buf])[-n:], rate, int(WIN_S * RATE)), ids)
        if e is None or song is not self._song or not self._ok or begun != self._from:      # 계산하는 사이 곡이 바뀌었거나 되감음
            return
        col, i = {p: k + 1 for k, p in enumerate(ids)}, max(0, int((a - start) / HOP))
        a = start + i * HOP
        part = e[i:][:, [0] + [col[p] for x, *_ in todo for p in x.plan.ids] + [-1]]
        got = align(part, [x.plan.ids for x, *_ in todo], [((lo - a) / HOP, (hi - a) / HOP) for _x, lo, hi in todo])
        for (x, lo, hi), (at, last, sure) in zip(todo, got):
            at, last = [a + k * HOP for k in at], a + last * HOP
            whole, over = at[-1] == at[-1] and last < cover - STILL_S, x.key in song.tried
            if whole or hi <= cover:
                song.tried.add(x.key)
            old = song.sung.get(x.t)
            need = SURE if whole else SURE_LIVE
            if lag is not None and abs(at[0] - (x.t - off + lag)) < NEAR_S:
                need -= EASY
            ok = sure >= need
            if not ok and (over or old is not None and old.rough):      # 다 들었던 줄 · 어림한 줄은 더 잘 맞았을 때만 고침
                continue
            if not ok and (old is None or not old.at[0] <= now):      # 이미 차오르던 줄은 끝까지 채움 (저장만 안 함)
                song.sung.pop(x.t, None)
                if whole and hi > cover:                       # 다른 소리를 잘못 봤을 수 있음: 더 들어 봄
                    song.tried.discard(x.key)
                continue
            if whole and ok and at[0] == at[0] and at[0] > since + 0.1:
                song.final[x.key] = [round(v, 3) for v in fill_gaps(at)] + [round(last, 3)]
                song.changed = True
            if old is not None:                                # 이미 채운 글자는 안 바꿈
                at = [p if p == p and p <= now else max(q, now) if q == q else q for p, q in zip(old.at, at)]
            song.sung[x.t] = Sung(x.plan, at, last)


def fill_gaps(at: list[float]) -> list[float]:
    """못 찾은 음소는 앞뒤 사이에 (모두 찾은 줄에만 쓰므로 보통 그대로)."""
    a = np.asarray(at, float)
    ok = np.isfinite(a)
    return list(np.interp(np.arange(len(a)), np.flatnonzero(ok), a[ok])) if ok.any() else list(a)
