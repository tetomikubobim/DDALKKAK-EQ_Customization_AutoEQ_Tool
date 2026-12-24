"""
키네틱 타이포그래피 '가사 무대': 지금 줄만 화면 가득, 줄마다 다른 배치 · 등장 · 퇴장. 음악 크기에 맞춰 튐.
색 · 글꼴 · 뒤의 모션 그래픽은 곡마다 다른 테마에서 (lyrics_motion.py).

모양은 (줄, 시각) 만으로 정해짐 → 되감기 · 일시정지 · 다시 듣기에서도 늘 같은 장면. 줄마다 고르는 것도 곡 · 줄 번호로 정함.
글자는 한 번 그린 그림을 옮기고 돌리고 키우기만 함.
가사가 없는 곡은 스펙트럼 (lyrics_spectrum.py) — 이때만 노래 위치가 아니라 소리가 난 시간으로 움직임.
"""
from __future__ import annotations

import bisect
import math
import random
import time
import zlib
from collections import Counter, OrderedDict
from dataclasses import dataclass, field, replace

from PySide6.QtCore import QPointF, QRectF, Qt, QTextBoundaryFinder, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QWidget

from ..core.lyrics_sources import Line
from . import lyrics_motion as lm, lyrics_spectrum as sp, theme
from .lyrics_view import DEFAULT_PALETTE, GAP_S, Palette, WRAP, font, sub_lines

FRAME_MS = 20
SLOW_MS = 33
OUT_S = 0.55                    # 다음 줄이 나와도 앞 줄이 사라지는 동안 겹쳐 보임
IN_S = 0.5                      # 글자 하나가 자리 잡는 시간
MSG_S = 7.0                     # 스펙트럼이 나오면 '가사를 못 찾았어요' 글은 이만큼만
WIPE_S = 0.55                   # 색이 바뀌며 쓸고 지나가는 시간
MIN_FLIP_S = 1.6                # 색이 바뀌는 사이는 적어도 이만큼 (번쩍거리지 않게)
PIX_BYTES = 120_000_000         # 그려 둔 글자가 쓰는 메모리
LAYERED = ("flat", "halo", "holo", "comic")     # 테두리를 모두 먼저 그리고 글자를 얹음 (옆 글자를 안 덮게)
MAX_PIXELS = 1_600_000          # 이보다 큰 화면은 조금 작게 그려서 키움
LAYOUTS = ("stack", "center", "stairs", "focus", "tilt", "column", "mix", "arc", "orbit", "spiral", "road", "giant", "wavy")
CHORUS_EXTRAS = ("rays", "wall", "splash", "ring")
PIECES = {"shards": (3, 4), "shatter": (3, 4), "dust": (6, 7), "melt": (7, 1)}       # 글자를 몇 조각으로
_R = [random.Random(77).uniform(-1, 1) for _ in range(512)]           # 조각마다 쓰는 정해진 난수


# ---------------- 글자 나누기 ----------------
def pron_first(x: Line, pron: bool, trans: bool) -> bool:
    """sub_lines 의 첫 줄이 발음인지."""
    return len(sub_lines(x, pron, trans)) > len(sub_lines(x, False, trans))


def _complex(text: str) -> bool:
    """글자끼리 이어 쓰는 문자 (아랍 · 인도 · 타이 등): 낱글자로 나누면 깨지므로 낱말째로 움직임."""
    return any("֐" <= c <= "႟" for c in text)


def graphemes(text: str) -> list[str]:
    f = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme, text)
    raw = text.encode("utf-16-le")                          # Qt 의 자리는 UTF-16 기준
    out, a = [], 0
    while (b := f.toNextBoundary()) != -1:
        out.append(raw[a * 2:b * 2].decode("utf-16-le", "replace"))
        a = b
    return [g for g in out if g]


def _kind(c: str) -> int:
    """1 히라가나 · 2 가타카나 · 3 한자 · 0 나머지."""
    return 1 if "぀" <= c <= "ゟ" else 2 if "゠" <= c <= "ヿ" else 3 if "一" <= c <= "鿿" else 0


def chunks(text: str) -> list[str]:
    """낱말로. 띄어쓰기 없는 일본어 · 중국어는 히라가나 다음에 한자 · 가타카나가 오는 곳에서, 아니면 8 자마다."""
    out = []
    for w in text.split():
        if len(w) <= 6 or sum(1 for c in w if _kind(c)) < len(w) / 2:
            out.append(w)
            continue
        cur = ""
        for c in w:
            if len(cur) >= 8 or (len(cur) >= 3 and _kind(cur[-1]) == 1 and _kind(c) in (2, 3)):
                out.append(cur)
                cur = ""
            cur += c
        if len(cur) == 1 and out:
            out[-1] += cur
        elif cur:
            out.append(cur)
    return out


def rows_of(words: list[str], n: int) -> list[str]:
    """낱말들을 길이가 비슷한 n 줄로."""
    n = max(1, min(n, len(words)))
    total, rows, cur, done = sum(len(w) for w in words), [], [], 0
    for i, w in enumerate(words):
        cur.append(w)
        done += len(w)
        left = len(words) - i - 1
        if len(rows) < n - 1 and (done >= total * (len(rows) + 1) / n or left <= n - 1 - len(rows)):
            rows.append(" ".join(cur))
            cur = []
    if cur:
        rows.append(" ".join(cur))
    return rows


# ---------------- 움직임 ----------------
def clamp(v, lo=0.0, hi=1.0):
    return lo if v < lo else hi if v > hi else v


def out_cubic(u):
    return 1 - (1 - u) ** 3


def out_back(u):
    """살짝 넘쳤다 돌아옴."""
    return 1 + 2.7 * (u - 1) ** 3 + 1.7 * (u - 1) ** 2


def out_bounce(u):
    for edge, mid, b in ((1.0, 0.0, 0.0), (2.0, 1.5, 0.75), (2.5, 2.25, 0.9375)):
        if u < edge / 2.75:
            return 7.5625 * (u - mid / 2.75) ** 2 + b
    return 7.5625 * (u - 2.625 / 2.75) ** 2 + 0.984375


@dataclass
class Glyph:
    ch: str
    px: int
    x: float                    # 가운데 자리 (화면 가운데가 0, 0)
    y: float
    row: int
    at: float = 0.0             # 줄이 시작하고 몇 초 뒤 나오는지
    rnd: tuple = (0.0, 0.0, 0.0)
    face: str = "sans"
    tone: int = 0               # 0 글자색 · 1 · 2 강조색 · 3 바탕색 (상자 위)
    rot: float = 0.0


@dataclass
class Box:
    """낱말 뒤의 색 상자."""
    x: float
    y: float
    w: float
    h: float
    rot: float
    tone: int
    first: int                  # 이 글자가 나올 때 같이


@dataclass
class Scene:
    t: float
    end: float
    layout: str
    enter: str
    exit: str
    angle: float
    glyphs: list[Glyph]
    subs: list[str] = field(default_factory=list)
    n: int = 0                  # 몇 번째 줄 (강조색을 번갈아)
    boxes: list[Box] = field(default_factory=list)
    extra: str = ""             # half · circle · band · marquee · ring
    text: str = ""
    face: str = "sans"
    idle: str = "float"         # 서 있는 동안의 움직임
    power: bool = False         # 후렴 (되풀이되는 줄): 더 크고 화려하게


def _row_glyphs(text: str, px: float, cx: float, y: float, row: int, face: str = "sans", tone: int = 0) -> list[Glyph]:
    fm = QFontMetricsF(lm.face_font(face, px))
    w, out, done = fm.horizontalAdvance(text), [], ""
    by_word = _complex(text)
    for g in (text.split(" ") if by_word else graphemes(text)):
        a = fm.horizontalAdvance(done)
        done += g
        b = fm.horizontalAdvance(done)
        if by_word:
            done += " "
        if g.strip():
            out.append(Glyph(g, round(px), cx - w / 2 + (a + b) / 2, y, row, face=face, tone=tone))
    return out


def _key_word(words: list[str], hot=()) -> int:
    """크게 보일 낱말: AI 가 고른 핵심 낱말이 있으면 그것, 없으면 가장 긴 것."""
    return max(range(len(words)), key=lambda i: (any(x in words[i] or (len(words[i]) > 1 and words[i] in x) for x in hot), len(words[i]), i))


def place(text: str, layout: str, w: float, h: float, rng: random.Random, faces=("sans",), hot=()) -> tuple[list[Glyph], list[Box]]:
    """글자마다 자리 · 크기. 폭 86 % · 높이 62 % 안에."""
    words = chunks(text)
    if not words:
        return [], []
    n = len("".join(words))
    max_w, max_h, face = w * 0.86, h * 0.62, faces[0]
    fms: dict[str, QFontMetricsF] = {}

    def width(s, f=face):                                    # 크기 100 일 때
        if f not in fms:
            fms[f] = QFontMetricsF(lm.face_font(f, 100))
        return max(1.0, fms[f].horizontalAdvance(s))

    def fit(s, px_w):                                        # 폭이 px_w 가 되는 글자 크기
        return px_w / width(s) * 100
    if layout == "column" and not (n <= 22 and all(_kind(c) or "가" <= c <= "힣" for c in "".join(words))):
        layout = "stairs"
    if layout == "arc" and (n > 20 or _complex(text)):
        layout = "center"
    if layout == "mix" and not 2 <= len(words) <= 12:
        layout = "stack"
    if layout == "spiral" and (not 5 <= n <= 22 or _complex(text)):
        layout = "center"
    if layout == "giant" and (not 3 <= n <= 26 or _complex(text)):
        layout = "focus"
    if layout == "wavy" and n > 30:
        layout = "center"
    key = _key_word(words, hot)
    if layout == "orbit" and (not 3 <= len(words) or n > 34 or _complex(text)):
        layout = "focus"
    if layout == "orbit":                                    # 핵심 낱말을 가운데 크게, 앞뒤 낱말이 위아래로 감쌈
        big = min(fit(words[key], max_w * 0.52), h * 0.24)
        out = _row_glyphs(words[key], big, 0.0, 0.0, 1, face, 1)
        rx, ry = max(width(words[key]) * big / 200 + big * 0.5, w * 0.26), h * 0.27
        parts = ((" ".join(words[:key]), -1), (" ".join(words[key + 1:]), 1))
        size = min([h * 0.105] + [fit(s, rx * 2.0) for s, _d in parts if s])
        for s, d in parts:
            row = _row_glyphs(s, size, 0.0, 0.0, 0 if d < 0 else 2, face) if s else []
            for g in row:
                a = g.x / rx * 0.92
                g.x, g.y, g.rot = rx * 1.06 * math.sin(a), d * ry * math.cos(a), -d * math.degrees(a) * 0.62
            out = row + out if d < 0 else out + row
        return out, []
    if layout == "spiral":                                   # 바깥에서 안으로 감기며 작아짐 (글자는 거의 바로 섬)
        gs = [g for x in words for g in graphemes(x)]
        for px in (h * 0.185 * 0.93 ** i for i in range(20)):    # 한 바퀴 반 안에 들어가는 크기
            out, ang = [], -math.pi * 0.94
            for k, g in enumerate(gs):
                turn = (ang + math.pi * 0.94) / math.tau
                r, size = 1 - 0.46 * turn, px * (1 - 0.30 * turn)
                rx, ry = w * 0.35 * r, h * 0.31 * r
                out.append(Glyph(g, round(size), rx * math.cos(ang), ry * math.sin(ang), k // 6, face=face, tone=1 if k % 5 == 0 else 0,
                                 rot=8 * math.cos(ang)))
                ang += size * 1.20 / math.hypot(rx * math.sin(ang), ry * math.cos(ang))      # 글자 사이를 고르게
            if turn <= 1.42:
                break
        return out, []
    if layout == "giant":                                    # 첫 글자만 아주 크게, 나머지는 그 옆에
        first = graphemes(words[0])
        head = words[0] if len(first) <= 2 and len(words) > 1 and width(words[0]) < 130 else first[0]
        rest = [x for x in (words[0][len(head):], *words[1:]) if x]
        big = min(h * 0.58, fit(head, w * 0.36))
        head_w, texts = width(head) * big / 100, rows_of(rest, 1 if n <= 7 else 2 if n <= 15 else 3)
        room = max_w - head_w - h * 0.05
        rows = [(r, min(fit(r, room), h * (0.30 if len(texts) == 1 else 0.20))) for r in texts]
        wide = max(width(r) * s / 100 for r, s in rows)
        left = -(head_w + h * 0.05 + wide) / 2
        out = _row_glyphs(head, big, left + head_w / 2, 0.0, 0, face, 1)
        y = -sum(s for _r, s in rows) * 1.18 / 2
        for i, (r, s) in enumerate(rows):
            out += _row_glyphs(r, s, left + head_w + h * 0.05 + width(r) * s / 200, y + s * 0.59, i + 1, faces[i % len(faces)] if i else face)
            y += s * 1.18
        return out, []
    if layout == "column":                                   # 세로쓰기 (오른쪽 → 왼쪽)
        cells = [[g for g in graphemes(c) if g.strip()] for c in rows_of(words, 1 if n <= 7 else 2 if n <= 14 else 3)]
        tall = max(len(c) for c in cells)
        px = min(h * 0.72 / (tall * 1.12 + 0.35 * (len(cells) - 1)), max_w / (len(cells) * 1.5), h * 0.22)
        y0 = -(tall * 1.12 + 0.35 * (len(cells) - 1)) * px / 2
        return [Glyph(g, round(px), ((len(cells) - 1) / 2 - i) * px * 1.5, y0 + (k + 0.5) * px * 1.12 + i * px * 0.35, i, face=face)
                for i, c in enumerate(cells) for k, g in enumerate(c)], []
    if layout == "arc":                                      # 활처럼 휜 한 줄
        s = " ".join(words)
        px = min(fit(s, max_w * 0.94), h * 0.26)
        side = rng.choice((-1, 1))
        out, span = _row_glyphs(s, px, 0.0, 0.0, 0, face), width(s) * px / 100
        turn = min(1.25, span / (h * 0.9))                   # 펼쳐진 각도 (라디안)
        R = span / turn
        for g in out:
            a = g.x / R
            g.x, g.y, g.rot = R * math.sin(a), side * (R * (1 - math.cos(a)) - R * (1 - math.cos(turn / 2)) / 2), side * math.degrees(a)
        return out, []
    if layout == "mix":
        return _place_mix(rows_of(words, 2 if n <= 9 else 3 if n <= 30 else 4), key, width, max_w, max_h, h, rng, faces)
    tones: dict[int, int] = {}
    if layout == "focus" and len(words) >= 2:               # 핵심 낱말만 크게
        big = min(fit(words[key], max_w), h * 0.34)
        rows = [(r, k, min(big * k, fit(r, max_w))) for r, k in ((" ".join(words[:key]), 0.42), (words[key], 1.0), (" ".join(words[key + 1:]), 0.42)) if r]
        tones = {i: 1 for i, r in enumerate(rows) if r[1] == 1.0}
        rows = [(r, px) for r, _k, px in rows]
    else:
        texts = rows_of(words, 1 if n <= 6 else 2 if n <= 16 else 3 if n <= 34 else 4)
        if layout in ("stack", "tilt", "road"):             # 줄마다 폭을 맞춤
            wide = min(max_w * (0.68 if layout == "road" else 0.8), h * 1.15)
            rows = [(r, min(fit(r, wide), h * 0.30)) for r in texts]
        else:
            px = min([fit(r, max_w * (0.8 if layout == "stairs" else 0.94 if layout == "wavy" else 1.0)) for r in texts] + [h * 0.24])
            rows = [(r, px * (rng.choice((0.78, 1.0, 1.0)) if layout == "stairs" else 1.0)) for r in texts]
        if len(rows) > 1 and layout in ("stack", "tilt", "stairs", "road", "wavy"):
            tones = {rng.randrange(len(rows)): 1}
    k = min(1.0, max_h / (sum(s for _r, s in rows) * 1.16))
    y, out, side = -sum(s for _r, s in rows) * k * 1.16 / 2, [], rng.choice((-1, 1))
    for i, (r, s) in enumerate(rows):
        s *= k
        cx = 0.0
        if layout == "stairs" and len(rows) > 1:
            cx = side * (i / (len(rows) - 1) - 0.5) * max(0.0, max_w - width(r) * s / 100)
        out += _row_glyphs(r, s, cx, y + s * 1.16 / 2, i, face, tones.get(i, 0))
        y += s * 1.16
    return out, []


def _place_mix(texts: list[str], key: int, width, max_w, max_h, h, rng, faces) -> tuple[list[Glyph], list[Box]]:
    """낱말마다 다른 글꼴 · 크기 · 색 · 상자. key = 크게 보일 낱말 번호."""
    rows, i = [], 0
    for r in texts:
        row = []                                             # (낱말, 글꼴, 크기, 색, 상자 색 또는 None)
        for wd in r.split(" "):
            hit = i == key
            box = 1 if hit else 0 if rng.random() < 0.3 else None
            row.append((wd, faces[(i + rng.randrange(2)) % len(faces)], 1.3 if hit else rng.choice((0.72, 0.9, 1.0)),
                        rng.choice((0, 0, 1, 2)) if box is None else 3, box))
            i += 1
        unit = sum(width(x[0], x[1]) * x[2] for x in row) + 64 * len(row)
        rows.append((row, min(max_w * 0.9 / unit * 100, h * 0.25)))
    tall = [s * max(x[2] for x in row) * 1.2 for row, s in rows]
    k = min(1.0, max_h * 1.08 / sum(tall))
    y, out, boxes = -sum(tall) * k / 2, [], []
    for j, ((row, s), hh) in enumerate(zip(rows, tall)):
        s, hh = s * k, hh * k
        x = -(sum(width(q[0], q[1]) * q[2] * s / 100 for q in row) + 0.64 * s * (len(row) - 1)) / 2
        for wd, f, kk, tone, box in row:
            px, ww = s * kk, width(wd, f) * s * kk / 100
            cx, cy = x + ww / 2, y + hh / 2
            gs = _row_glyphs(wd, px, cx, cy, j, f, tone)
            if box is not None:                              # 상자와 글자를 같이 기울임
                rot = rng.uniform(-3.5, 3.5)
                c, sn = math.cos(math.radians(rot)), math.sin(math.radians(rot))
                boxes.append(Box(cx, cy, ww + px * 0.28, px * 1.12, rot, box, len(out)))
                for g in gs:
                    g.x, g.y, g.rot = cx + (g.x - cx) * c, cy + (g.x - cx) * sn, rot
            out += gs
            x += ww + 0.64 * s
        y += hh
    return out, boxes


def build_scene(text: str, i: int, seed: int, t: float, end: float, w: float, h: float, look: lm.Look, subs=(), title: bool = False,
                hot=(), power: bool = False) -> Scene:
    def pick(names, salt):                                   # 곡마다 섞은 차례를 돌아가며 (앞 줄과 같은 것이 안 나옴)
        order = list(names)
        random.Random(seed + salt).shuffle(order)
        return order[i % len(order)]
    rng = random.Random(seed * 1000003 + i)
    layout = "stack" if title else pick(look.layouts, 11)
    k0 = i % len(look.faces)
    faces = look.faces[k0:] + look.faces[:k0]
    g, boxes = place(text, layout, w, h, rng, faces, hot)
    span = min((end - t) * 0.55, len(g) * 0.10, 3.0)         # 글자가 차례로 나오는 시간 (줄 길이로 어림)
    for k, x in enumerate(g):
        x.at = span * k / max(1, len(g))
        x.rnd = (rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-1, 1))
    angle = rng.choice((-1, 1)) * rng.uniform(4, 8) if layout == "tilt" else 0.0
    extra = "" if title else look.extras[(i + seed) % len(look.extras)]
    if power and not extra:
        extra = CHORUS_EXTRAS[(i + seed) % len(CHORUS_EXTRAS)]
    idle = "wave" if layout == "wavy" else look.idles[(i + seed) % len(look.idles)]
    return Scene(t, end, layout, "gather" if title else pick(look.enters, 23), pick(look.exits, 37), angle, g, list(subs), i, boxes, extra,
                 text, faces[0], idle, power)


def idle(s: Scene, g: Glyph, k: int, t: float, beat: float):
    """서 있는 동안의 움직임: (x, y, 각도, 배율). k = 몇 번째 글자."""
    px, (r1, r2, r3) = g.px, g.rnd
    if s.idle == "wave":
        a = t * 2.6 - g.x * 0.011
        return 0.0, math.sin(a) * px * 0.12, math.cos(a) * 2.5, 1.0
    if s.idle == "hop":                                      # 차례로 폴짝 + 박자에 번갈아 튐
        u = (t * 0.75 - k * 0.045) % 1.0
        up = math.sin(math.pi * u / 0.22) if u < 0.22 else 0.0
        return 0.0, -px * (0.13 * up + 0.16 * beat * (k % 2)), 0.0, 1 + 0.05 * up
    if s.idle == "wobble":
        return 0.0, math.sin(t * 2.2 + r2 * 3) * px * 0.02, math.sin(t * 2.8 + r1 * 6) * 5.0, 1 + 0.03 * math.sin(t * 3.4 + r3 * 6)
    if s.idle == "shiver":
        q = px * (0.006 + 0.03 * beat)
        return q * math.sin(t * 41 + r1 * 20), q * math.sin(t * 37 + r2 * 20), r3 * beat * 4, 1.0
    if s.idle == "drift":                                    # 무중력
        return math.sin(t * 0.7 + r1 * 6) * px * 0.04, math.cos(t * 0.9 + r2 * 6) * px * 0.08, 5 * math.sin(t * 0.6 + r3 * 6), 1.0
    return 0.0, math.sin(t * 2.2 + g.x * 0.01) * px * 0.02, 0.0, 1.0


def motion(s: Scene, g: Glyph, t: float, w: float, h: float):
    """시각 t 의 글자: (x, y, 가로 배율, 세로 배율, 각도, 진하기, 강조색 정도, 특수 효과). 아직 안 나왔으면 None.
    특수 효과 = (종류, 정도): shards 조각 · dust 가루 · melt 녹기 · turnx / turny 입체로 돌기(도) · streak 잔상."""
    dt = t - s.t - g.at
    if dt < 0 or t >= s.end + OUT_S:
        return None
    x, y, sx, sy, ang, a = g.x, g.y, 1.0, 1.0, g.rot, 1.0
    u = clamp(dt / IN_S)
    r1, r2, r3 = g.rnd
    fx = None
    if u < 1:
        e = out_cubic(u)
        a = clamp(u * 3)
        if s.enter == "pop":
            sx = sy = max(0.01, out_back(u))
        elif s.enter == "drop":
            y -= (1 - out_bounce(u)) * h * 0.45
            ang += (1 - e) * r1 * 25
        elif s.enter == "slide":
            x += (1 - e) * w * 0.35 * (1 if g.row % 2 else -1)
        elif s.enter == "zoom":
            sx = sy = 1 + (1 - e) * 2.2
            a = u
        elif s.enter == "gather":
            x += (1 - e) * r1 * w * 0.45
            y += (1 - e) * r2 * h * 0.45
            ang += (1 - e) * r3 * 160
        elif s.enter == "type":
            sx = sy = 1 + (1 - e) * 0.35
            a = 1.0
        elif s.enter == "spin":
            sx = sy = max(0.01, out_back(u))
            ang += (1 - e) * 200 * (1 if r1 > 0 else -1)
        elif s.enter == "stretch":
            sy = max(0.02, out_back(u))
            sx = 1 + (1 - e) * 0.5
        elif s.enter == "swing":                             # 위에 매달려 흔들리다 멈춤
            ang += math.sin(u * 9) * (1 - u) * 45
            y -= (1 - e) * g.px * 0.5
        elif s.enter == "rise":
            y += (1 - e) * g.px * 0.8
        elif s.enter == "glitch":                            # 몇 번 어긋난 자리에 나타났다 자리 잡음
            q = int(u * 6)
            if q < 4:
                x += math.sin(q * 7.1 + r1 * 9) * g.px * 0.5
                y += math.cos(q * 5.3 + r2 * 9) * g.px * 0.22
                sx = 1 + 0.6 * math.sin(q * 3 + r3 * 9)
            a = 1.0
        elif s.enter in ("shards", "dust"):                  # 흩어진 조각 · 가루가 모여 글자가 됨
            fx = (s.enter, (1 - u) ** 2)
        elif s.enter == "turn":                              # 입체로 돌며 나타남
            fx = ("turnx" if g.row % 2 else "turny", (1 - e) * 170 * (1 if r1 > 0 else -1))
            sx = sy = 0.6 + 0.4 * e
        elif s.enter == "streak":                            # 잔상을 끌며 날아듦
            d = (1 - e) * w * 0.55 * (1 if (g.row + s.n) % 2 else -1)
            x += d
            y -= abs(d) * 0.10
            fx = ("streak", d)
        else:                                                # flip
            sx = max(0.02, e)
            y += (1 - e) * g.px * 0.3
    v = clamp((t - s.end) / OUT_S)
    if v > 0:
        e = v * v
        a *= 1 - v
        if s.exit == "scatter":
            x += r1 * e * w * 0.35
            y += r2 * e * h * 0.45
            ang += r3 * e * 140
        elif s.exit == "fall":
            y += e * h * (0.5 + 0.25 * r1)
            ang += r3 * e * 70
        elif s.exit == "rise":
            y -= e * h * (0.22 + 0.12 * r1)
        elif s.exit == "zoom":
            k = 1 + e * 0.8
            x, y, sx, sy = x * k, y * k, sx * k, sy * k
        elif s.exit == "shrink":
            sx, sy = sx * max(0.01, 1 - e), sy * max(0.01, 1 - e)
            ang += r3 * e * 90
        elif s.exit == "split":                              # 왼쪽은 왼쪽으로, 오른쪽은 오른쪽으로
            x += e * w * 0.6 * (1 if g.x >= 0 else -1)
        elif s.exit == "fade":
            y -= e * g.px * 0.15
        elif s.exit == "glitch":
            x += math.sin(int(v * 6) * 5.7 + r1 * 9) * g.px * 0.8 * v
            sy *= max(0.05, 1 - v * 0.8)
        elif s.exit in ("shatter", "dust", "melt"):          # 깨져 떨어짐 · 가루로 날림 · 녹아내림
            a = 1.0 if s.exit == "melt" and v < 0.5 else min(1.0, 2.2 * (1 - v))
            fx = (s.exit, v)
        elif s.exit == "turn":
            fx = ("turny" if g.row % 2 else "turnx", e * 130 * (1 if r1 > 0 else -1))
            y -= e * h * 0.10
        elif s.exit == "implode":                            # 가운데로 빨려 들어감
            c, sn, k = math.cos(e * 4.2), math.sin(e * 4.2), 1 - e
            x, y = (x * c - y * sn) * k, (x * sn + y * c) * k
            sx, sy, ang = sx * max(0.02, k), sy * max(0.02, k), ang + e * 240
            a = min(1.0, 3 * (1 - v))
        else:                                                # wind
            x += e * w * (0.4 + 0.2 * r1)
            y += r2 * e * h * 0.12
            ang += e * 40 * r3
    return x, y, sx, sy, ang, a, 1 - clamp((dt - 0.15) / 0.7), fx


def chorus(lines: list[Line]) -> set[int]:
    """후렴으로 보이는 줄: 노래에서 되풀이되는 줄 (거의 다 되풀이되면 구별하지 않음)."""
    key = ["".join(c for c in x.text.lower() if c.isalnum()) for x in lines]
    many = {k for k, n in Counter(key).items() if n >= 2 and len(k) >= 3}
    out = {i for i, k in enumerate(key) if k in many}
    return out if len(out) <= len(lines) * 0.6 else set()


def draw_pieces(p: QPainter, pm: QPixmap, kind: str, v: float, k: int, dx: float, px: int):
    """글자 그림을 조각으로 나눠 그림. v = 흩어진 정도 0~1, k = 글자 번호(난수)."""
    size, dpr = pm.deviceIndependentSize(), pm.devicePixelRatio()
    W, H = size.width(), size.height()
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)        # 잠깐 지나가는 조각은 빠르게
    nx, ny = PIECES[kind]
    cw, ch = W / nx, H / ny
    for j in range(ny):
        for i in range(nx):
            n = (k * 37 + j * nx + i) * 3
            a, b, c = _R[n % 512], _R[(n + 1) % 512], _R[(n + 2) % 512]
            x, y, kx, ky = -W / 2 + i * cw + dx, -H / 2 + j * ch, 1.0, 1.0
            if kind == "melt":                               # 세로 줄이 저마다 다른 빠르기로 흘러내림
                q = max(0.0, v * 1.35 - 0.35 * abs(a)) ** 2
                y += q * px * (0.5 + 0.7 * abs(b))
                ky = 1 + q * (0.5 + 0.9 * abs(b))
            elif kind == "shatter":
                x += v * a * px * 1.5 + v * (i - (nx - 1) / 2) * px * 0.7
                y += v * b * px * 0.7 + v * v * px * 2.2
                kx = ky = 1 - 0.35 * v
            elif kind == "dust":                             # 왼쪽부터 바람에 날림
                q = clamp(v * 1.5 - 0.5 * i / nx)
                x += q * px * (1.1 + 0.8 * a)
                y += q * px * (0.9 * b - 0.5)
                kx = ky = max(0.12, 1 - 0.85 * q)
            else:
                x += v * a * px * 3.2
                y += v * b * px * 3.0
                kx = ky = 1 + 0.5 * v * c
            p.drawPixmap(QRectF(x + cw * (1 - kx) / 2, y if kind == "melt" else y + ch * (1 - ky) / 2, cw * kx, ch * ky), pm,
                         QRectF(i * cw * dpr, j * ch * dpr, cw * dpr, ch * dpr))
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)


# ---------------- 화면 ----------------
class LyricsStage(QWidget):
    def __init__(self, clock):
        super().__init__()
        self.clock = clock
        self.playing = False
        self.pal: Palette = DEFAULT_PALETTE
        self.beat = 0.0                                      # 0 ~ 1, 음악이 튀는 정도
        self.spec = sp.Spectrum()
        self.spec_on = False                                 # 스펙트럼을 보여 주는 중 (한 번 나오면 곡이 바뀔 때까지)
        self.waiting = False                                 # 가사를 찾는 중
        self._spec_t = self._tick_at = 0.0
        self._msg_t = 0.0
        self.lines: list[Line] = []
        self._starts: list[float] = []
        self._ends: list[float] = []
        self._opts = (True, True)
        self._seed = 1
        self.title, self.artist, self.message = "", "", ""
        self._scenes: dict[tuple, Scene] = {}
        self._pix: OrderedDict[tuple, QPixmap] = OrderedDict()
        self._pix_bytes = 0
        self._k = 1.0                                        # 큰 화면에서 줄여 그리는 정도
        self._cost = 0.0                                     # 한 장 그리는 데 걸리는 시간 (초, 평균)
        self._buf: QImage | None = None
        self._base = QTransform()
        self._chorus: set[int] = set()
        self._blocks: list[int] = []                         # 줄마다 몇 번째 색 · 그림인지
        self.lead = False                                    # 노래방: 다음 줄과 그때까지 차오르는 막대
        self.fill = lambda _t: None                          # 줄의 시작 시각 → 부른 만큼 0~1 (아직 안 부른 글자는 옅게)
        self.want, self.hot = "", ()                          # 고른 테마 ('' = 알아서) · 크게 보일 낱말
        self.look = lm.make_look("poster", self.pal, 1)
        lm.load_fonts()
        self._last = None
        self.setMinimumHeight(160)
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(lambda: self.tick())

    # ---------- 내용 ----------
    def set_song(self, title: str, artist: str, pal: Palette):
        self.title, self.artist, self.pal = title, artist, pal
        self._seed = zlib.crc32(f"{title}\x1f{artist}".encode("utf-8"))
        self._relook()

    def set_lead(self, on: bool, fill=None):
        self.lead, self.fill = on, fill if on and fill is not None else lambda _t: None
        self.update()

    def set_theme(self, name: str, hot=()):
        """이 곡의 테마 ('' = 표지 색과 빠르기로 알아서) · 크게 보일 낱말."""
        if (name, tuple(hot)) != (self.want, self.hot):
            self.want, self.hot = name, tuple(hot)
            self._relook()

    def pace(self) -> float:
        """가사 빠르기: 줄이 나오는 동안의 초당 글자 수 (가운데 값). 로마자는 잘아서 덜 침."""
        v = sorted(sum(0.45 if c.isascii() else 1.0 for c in x.text if c.isalnum()) / max(0.8, e - x.t) for x, e in zip(self.lines, self._ends))
        return v[len(v) // 2] if v else 0.0

    def _relook(self):
        name = self.want if self.want in lm.NAMES else lm.choose(self.pal, self.pace(), self._seed)
        self.look = lm.make_look(name, self.pal, self._seed)
        self._blocks, held, at, b = [], 0, 0.0, 0
        for x in self.lines:                                 # 몇 줄마다, 너무 잦지 않게
            if held >= self.look.hold and x.t - at >= MIN_FLIP_S:
                b, held, at = b + 1, 0, x.t
            held += 1
            self._blocks.append(b)
        self._reset()

    def set_lines(self, lines: list[Line], pron: bool, trans: bool, duration: float = 0.0, message: str = ""):
        self.lines = [x for x in lines if x.text]
        if message != self.message:
            self._msg_t = self._spec_t
        self._opts, self.message = (pron, trans), message
        if self.lines or self.waiting:
            self.spec_on = False
        starts = [x.t for x in lines]
        self._starts = [x.t for x in self.lines]
        self._chorus = chorus(self.lines)
        self._ends = []
        for x in self.lines:                                 # 다음 줄(쉼도) 시각까지. 간주가 길면 너무 오래 서 있지 않게
            k = bisect.bisect_right(starts, x.t)
            end = starts[k] if k < len(starts) else max(duration, x.t + 6)
            self._ends.append(min(end, x.t + max(6.0, len(x.text) * 0.45)))
        self._relook()

    def _reset(self):
        self._scenes.clear()
        self._pix.clear()
        self._pix_bytes = 0
        self._last = None
        self.update()

    def scenes_at(self, t: float) -> list[Scene]:
        """지금 보일 줄 (사라지는 앞 줄 먼저). 노래 시작 전 · 가사가 없을 때는 곡명."""
        if not self.lines:
            return [self._scene(-1, 0.0, 1e9)] if self.title else []
        i = bisect.bisect_right(self._starts, t) - 1
        out = []
        if self._starts[0] > 2.5 and t < self._starts[0] + OUT_S:
            out.append(self._scene(-1, 0.0, self._starts[0] - 0.2))
        for k in (i - 1, i):
            if k >= 0 and t < self._ends[k] + OUT_S:
                out.append(self._scene(k, self._starts[k], self._ends[k]))
        for key in [k for k in self._scenes if k[0] >= 0 and abs(k[0] - i) > 2]:
            del self._scenes[key]
        return [s for s in out if s.glyphs]

    def _scene(self, i: int, t: float, end: float) -> Scene:
        key = (i, self.width(), self.height())
        s = self._scenes.get(key)
        if s is None:
            w, h = float(self.width()), float(self.height())
            if i < 0:
                s = build_scene(self.title, 0, self._seed, t, end, w, h * 0.8, self.look,
                                [self.artist] if self.artist else [], title=True)
            else:
                s = build_scene(self.lines[i].text, i, self._seed, t, end, w, h, self.look,
                                sub_lines(self.lines[i], *self._opts), hot=self.hot, power=i in self._chorus)
            self._scenes[key] = s
        return s

    # ---------- 시간 ----------
    def tick(self):
        now = time.monotonic()
        dt, self._tick_at = min(0.1, now - self._tick_at), now
        if not self.lines and not self.waiting:
            self.advance(dt)
            if self.spec_on:
                return
        if self.playing or self._last is None or abs(self.clock() - self._last) > 0.02:
            self.update()

    def advance(self, dt: float):
        """스펙트럼의 시간: 소리가 나는 동안만 감."""
        if not self.spec_on:
            if not self.spec.alive:
                return
            self.spec_on, self._spec_t, self._msg_t = True, 0.0, 0.0
        if self.spec.moving():
            self._spec_t += dt
            self.spec.step(dt)
            self.update()

    def showEvent(self, e):  # noqa: N802
        self._timer.start()
        super().showEvent(e)

    def hideEvent(self, e):  # noqa: N802
        self._timer.stop()
        self._pix.clear()
        self._pix_bytes, self._buf = 0, None
        super().hideEvent(e)

    def resizeEvent(self, e):  # noqa: N802
        super().resizeEvent(e)
        self._reset()

    # ---------- 그림 ----------
    def _keep(self, key: tuple, img: QImage, dpr: float) -> QPixmap:
        """그린 것을 간직함. 너무 많으면 오래 안 쓴 것부터 버림."""
        pm = QPixmap.fromImage(img)
        pm.setDevicePixelRatio(dpr)
        self._pix[key] = pm
        self._pix_bytes += img.sizeInBytes()
        while self._pix_bytes > PIX_BYTES and len(self._pix) > 1:
            old = self._pix.popitem(last=False)[1]
            self._pix_bytes -= old.width() * old.height() * 4
        return pm

    def _glyph(self, ch: str, px: int, face: str, color: QColor, style: str, under: QColor) -> QPixmap:
        """꾸민 글자 하나 (한 번 그려 두고 씀). under = 번짐 · 두께 · 테두리 색. style 뒤의 '|under' · '|face' = 테두리만 · 글자만."""
        dpr = self.devicePixelRatioF() * self._k
        key = (ch, px, face, color.rgb(), style, under.rgb(), round(dpr, 3))
        pm = self._pix.get(key)
        if pm is not None:
            self._pix.move_to_end(key)
            return pm
        style, _, part = style.partition("|")
        f = lm.face_font(face, px)
        fm, pad = QFontMetricsF(f), px * 0.30 + 2
        w, h = fm.horizontalAdvance(ch) + 2 * pad, px * 1.4 + 2 * pad
        at = QPointF(pad, (h + fm.ascent() - fm.descent()) / 2)

        def paint(im, k):                                    # 위에서 아래로 색이 바뀌는 글자
            p = QPainter(im)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.scale(k, k)
            path = QPainterPath()
            path.addText(at, f, ch)
            top = at.y() - px * 0.82
            g = QLinearGradient(0, top, 0 if style == "fire" else w, at.y() + px * 0.10)
            hh, light = max(0.0, color.hsvHueF()), lm.lum(color) > 0.35
            if style == "fire":                              # 아래는 하얗게 달아오르고 위는 붉게
                g.setColorAt(0.0, under)
                g.setColorAt(0.45, lm.mix(under, color, 0.65))
                g.setColorAt(0.85, color)
            else:
                for j in range(5):                           # 무지갯빛 (바탕에 맞춰 밝거나 진하게)
                    hue = hh + 0.16 * j
                    g.setColorAt(j / 4, lm.mix(lm.hsv(hue, 0.42, 1.0), color, 0.25) if light else lm.hsv(hue, 0.85, 0.55))
            p.fillPath(path, g)
            if style == "holo":                              # 윗변의 빛
                p.strokePath(path, QPen(QColor(255, 255, 255, 150 if light else 90), max(0.8, px * 0.012)))
            p.end()

        def draw(im, k, col=color, shift=0.0, line=0.0):
            p = QPainter(im)
            p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
            p.scale(k, k)
            p.translate(shift, shift)
            if line:
                path = QPainterPath()
                path.addText(at, f, ch)
                p.strokePath(path, QPen(col, line, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            else:
                p.setFont(f)
                p.setPen(col)
                p.drawText(at, ch)
            p.end()

        def blank(k):
            im = QImage(max(1, math.ceil(w * k)), max(1, math.ceil(h * k)), QImage.Format.Format_ARGB32_Premultiplied)
            im.fill(0)
            return im
        img = blank(dpr)
        if part == "face":
            pass
        elif style in ("glow", "fire") or (style == "holo" and lm.lum(color) > 0.35):          # 아주 작게 줄였다 키우면 번짐
            soft = blank(1.0)
            draw(soft, 1.0, under)
            soft = soft.scaled(max(2, round(w / px * 7)), max(2, round(h / px * 7)), Qt.AspectRatioMode.IgnoreAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
            p = QPainter(img)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.setOpacity(0.85)
            p.drawImage(QRectF(img.rect()), soft)
            p.end()
        elif style == "extrude":                             # 비스듬한 두께
            for i in range(max(3, round(px * 0.09)), 0, -1):
                draw(img, dpr, under, i)
        elif style == "comic":                               # 흰 테 → 검은 테 → 색, 검은 그림자
            black = QColor(17, 15, 21)
            draw(img, dpr, black, px * 0.075, px * 0.17)
            draw(img, dpr, black, line=px * 0.19)
        elif style in ("flat", "halo", "holo"):              # 바탕색 테두리: 뒤에 무엇이 있어도 읽히게
            draw(img, dpr, under, line=px * (0.13 if style == "halo" else 0.07))
        if part == "under":
            pass
        elif style in ("fire", "holo"):
            paint(img, dpr)
        else:
            draw(img, dpr, QColor(255, 255, 255) if style == "comic" and lm.lum(color) < 0.05 else color)
        return self._keep(key, img, dpr)

    def _row_pix(self, text: str, px: int, face: str, color: QColor, solid: bool = False) -> QPixmap:
        """테두리만 있는 (solid 면 속까지 찬) 글자 한 줄."""
        dpr = self.devicePixelRatioF() * self._k
        key = ("row", text, px, face, color.rgb(), round(dpr, 3), solid)
        pm = self._pix.get(key)
        if pm is not None:
            self._pix.move_to_end(key)
            return pm
        f = lm.face_font(face, px)
        fm = QFontMetricsF(f)
        img = QImage(max(1, math.ceil(min(6000.0, fm.horizontalAdvance(text)) * dpr)), math.ceil(px * 1.3 * dpr),
                     QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(0)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(dpr, dpr)
        path = QPainterPath()
        path.addText(QPointF(0, (px * 1.3 + fm.ascent() - fm.descent()) / 2), f, text)
        if solid:
            p.fillPath(path, color)
        else:
            p.strokePath(path, QPen(color, max(1.2, px * 0.016)))
        p.end()
        return self._keep(key, img, dpr)

    def block_at(self, t: float) -> tuple[int, float]:
        """(지금 색 · 그림 번호, 그것이 시작한 시각). 첫 가사 전은 0."""
        i = bisect.bisect_right(self._starts, t) - 1
        if i < 0:
            return 0, 0.0
        b = self._blocks[i]
        return b, self._starts[bisect.bisect_left(self._blocks, b)]

    def paintEvent(self, _e):  # noqa: N802
        t, w, h = self.clock(), float(self.width()), float(self.height())
        began, self._last = time.perf_counter(), t
        dpr = self.devicePixelRatioF()
        self._k = min(1.0, math.sqrt(MAX_PIXELS / max(1.0, w * h * dpr * dpr)))
        size = (max(1, round(w * dpr * self._k)), max(1, round(h * dpr * self._k)))
        if self._buf is None or (self._buf.width(), self._buf.height()) != size:
            self._buf = QImage(*size, QImage.Format.Format_RGB32)
        hints = QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.TextAntialiasing
        p = QPainter(self._buf)
        p.setRenderHints(hints)
        self._base = QTransform.fromScale(size[0] / w, size[1] / h)
        p.setTransform(self._base)
        self._paint_frame(p, t, w, h)
        p.end()
        p = QPainter(self)                                   # 모서리를 둥글게 붙임
        p.setRenderHints(hints)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), theme.RADIUS_CARD, theme.RADIUS_CARD)
        p.setClipPath(path)
        p.drawImage(QRectF(self.rect()), self._buf)
        p.end()
        self._cost += (time.perf_counter() - began - self._cost) * 0.05
        slow = self._timer.interval() != FRAME_MS                # 느린 PC 에서는 초당 30장으로 (다른 화면이 안 버벅이게)
        if self._cost > 0.014 and not slow or self._cost < 0.009 and slow:
            self._timer.setInterval(FRAME_MS if slow else SLOW_MS)

    def _scheme(self, b: int) -> lm.Scheme:
        return self.look.schemes[b % len(self.look.schemes)]

    def _paint_spec(self, p, b: int, w, h):
        """스펙트럼 b 번째 색 · 모양 + 곡명."""
        t, sc = self._spec_t, self._scheme(b + 1)
        m = [x for x in self.look.motifs if x not in ("bars", "barcode")]          # 가짜 막대는 진짜와 헷갈림
        if self.look.name == "bubble" and sc.b.hsvSaturationF() < 0.1:              # 흰 강조색이 회색이 된 것
            sc = replace(sc, b=lm.mix(sc.a, sc.ink, 0.6))
        style = sp.style_at(self.look.name, b, self._seed)
        p.setOpacity(1.0)
        p.fillRect(QRectF(0, 0, w, h), sc.bg)
        p.setOpacity(0.6)
        lm.paint_motif(m[(b + self._seed) % len(m)], p, w, h, t, self.beat, sc, self._seed)
        p.setOpacity(1.0)
        sp.paint(style, p, self.spec, w, h, t, self.beat, sc)
        if not self.title:
            return
        r = sp.title_rect(style, w, h)
        key = (-2 - b, self.width(), self.height())
        s = self._scenes.get(key)
        if s is None:
            for k in [k for k in self._scenes if k[0] < -1 and abs(k[0] - key[0]) > 1]:
                del self._scenes[k]
            at = b * sp.PERIOD_S
            s = self._scenes[key] = build_scene(self.title, 0, self._seed, at, at + sp.PERIOD_S, r.width(), r.height(), self.look, title=True)
        base = self._base
        self._base = QTransform.fromTranslate(r.x(), r.y()) * base
        p.setTransform(self._base)
        self._paint_scene(p, s, sc, t, r.width(), r.height())
        self._base = base
        p.setTransform(base)
        if self.artist:
            px = max(12.0, min(24.0, h * (0.030 if style == "ring" else 0.036)))
            text = QFontMetricsF(font(px, QFont.Weight.DemiBold)).elidedText(self.artist, Qt.TextElideMode.ElideRight, r.width() * 0.8)
            low = max([g.y + g.px * 0.6 for g in s.glyphs], default=0.0)
            y = min(r.y() + r.height() / 2 + low + px * 0.6, r.bottom())
            self._pill(p, text, QRectF(r.x(), y, r.width(), px * 1.6), px, sc, clamp((t - s.t) / 0.4))

    def _paint_frame(self, p, t, w, h):
        if self.spec_on:
            b = int(self._spec_t / sp.PERIOD_S)
            u = (self._spec_t - b * sp.PERIOD_S) / WIPE_S
            if u < 1:
                if b:
                    self._paint_spec(p, b - 1, w, h)
                else:
                    self._paint_block(p, 0, t, w, h, self.scenes_at(t))
                p.save()
                p.setClipPath(lm.wipe_path(self.look.wipes[(b + self._seed) % len(self.look.wipes)], u, w, h))
                self._paint_spec(p, b, w, h)
                p.restore()
            else:
                self._paint_spec(p, b, w, h)
            left = self._msg_t + MSG_S - self._spec_t
            if self.message and left > 0:
                self._pill(p, self.message.split("\n")[0], QRectF(20, h * 0.90, w - 40, h * 0.08), max(12.0, h * 0.022), self._scheme(b + 1), 0.9 * clamp(left / 0.6))
            return
        b, since = self.block_at(t)
        scenes = self.scenes_at(t)
        u = (t - since) / WIPE_S
        if b > 0 and u < 1:                                  # 앞 색 위를 새 색이 쓸고 지나감
            self._paint_block(p, b - 1, t, w, h, [s for s in scenes if s.t < since])
            p.save()
            p.setClipPath(lm.wipe_path(self.look.wipes[(b + self._seed) % len(self.look.wipes)], u, w, h))
            self._paint_block(p, b, t, w, h, [s for s in scenes if s.t >= since])
            p.restore()
        else:
            self._paint_block(p, b, t, w, h, [s for s in scenes if s.t >= since or b == 0])
        if self.lead:
            self._paint_next(p, t, w, h, self._scheme(b))
        if self.message:
            self._pill(p, self.message, QRectF(20, h * 0.86, w - 40, h * 0.12), max(13.0, h * 0.026), self._scheme(b), 0.9)

    def _paint_block(self, p, b, t, w, h, scenes: list[Scene]):
        """색 · 그림 하나와 그 위의 줄들."""
        sc, m = self._scheme(b), self.look.motifs
        p.setOpacity(1.0)
        p.fillRect(QRectF(0, 0, w, h), sc.bg)
        lm.paint_motif(m[(b + self._seed) % len(m)], p, w, h, t, self.beat, sc, self._seed)
        for s in scenes:
            self._paint_decor(p, s, sc, t, w, h)
            self._paint_scene(p, s, sc, t, w, h)
            cut = self._cut(s, t, w, h)
            if cut is not None:                              # 이 자리만 색이 뒤집힘 (글자까지)
                inv = lm.scheme(sc.ink if s.n % 2 else sc.a, sc.bg, sc.bg, sc.b)
                p.save()
                p.setClipPath(cut, Qt.ClipOperation.IntersectClip)
                p.fillRect(QRectF(0, 0, w, h), inv.bg)
                self._paint_scene(p, s, inv, t, w, h)
                p.restore()
            if s.subs:
                self._paint_subs(p, s, sc, t, w, h)

    def _paint_subs(self, p, s: Scene, sc, t, w, h):
        """아래의 발음 · 번역 띠. 노래방이면 발음을 조금 크게 한 띠로."""
        a = clamp((t - s.t) / 0.4) * (1 - clamp((t - s.end) / 0.3))
        px, pron = max(14.0, min(30.0, h * 0.04)), s.n < len(self.lines) and pron_first(self.lines[s.n], *self._opts)
        if not (self.lead and pron):
            self._pill(p, "\n".join(s.subs), QRectF(w * 0.06, h * 0.80, w * 0.88, h * 0.18), px, sc, a, self._sung(s, t) if pron else None)
            return
        rest, big = "\n".join(s.subs[1:]), px * 1.3
        r = QRectF(w * 0.05, h * (0.765 if rest else 0.80), w * 0.90, h * 0.14)
        long = QFontMetricsF(font(big, QFont.Weight.DemiBold)).horizontalAdvance(s.subs[0]) / r.width()
        self._pill(p, s.subs[0], r, big / long * 0.99 if 1 < long < 1.5 else big, sc, a, self._sung(s, t))      # 조금 길면 줄여서 한 줄로 (부른 만큼 진해지게)
        if rest:
            self._pill(p, rest, QRectF(w * 0.06, h * 0.915, w * 0.88, h * 0.07), px * 0.8, sc, a * 0.85)

    def _cut(self, s: Scene, t, w, h) -> QPainterPath | None:
        """색이 뒤집히는 자리."""
        a = out_cubic(clamp((t - s.t) / 0.7)) * (1 - clamp((t - s.end) / OUT_S) ** 2)
        if a <= 0.001 or s.extra not in ("half", "circle", "band"):
            return None
        path, side = QPainterPath(), 1 if s.n % 2 else -1
        if s.extra == "circle":
            q = h * (0.36 + 0.03 * self.beat + 0.02 * math.sin(t)) * a
            path.addEllipse(QPointF(w * (0.5 + side * 0.17 * math.cos(t * 0.35)), h * (0.5 + 0.06 * math.sin(t * 0.5))), q, q)
            return path
        if s.extra == "band":
            q, y, k = h * 0.17 * a, h * (0.5 + 0.10 * math.sin(t * 0.4 + s.n)), h * 0.07 * side
            pts = ((0, y - q + k), (w, y - q - k), (w, y + q - k), (0, y + q + k))
        else:                                                # half: 비스듬히 반으로
            edge, k = w if side > 0 else 0.0, h * 0.16 * side
            x = edge + (w * (0.5 + 0.02 * math.sin(t * 0.6)) + k * 1.2 - edge) * a
            pts = ((edge, 0), (x + k, 0), (x - k, h), (edge, h))
        path.moveTo(*pts[0])
        for q in pts[1:]:
            path.lineTo(*q)
        path.closeSubpath()
        return path

    def _paint_decor(self, p, s: Scene, sc, t, w, h):
        """뒤에서 흐르는 · 도는 같은 가사."""
        a = clamp((t - s.t) / 0.4) * (1 - clamp((t - s.end) / 0.3))
        text = " ".join(s.text.split())
        if a <= 0:
            return
        if s.power:
            self._paint_pop(p, s, sc, t, w, h)
        cy = h * (0.45 if s.subs else 0.5)
        if s.extra == "rays":                                # 글자 뒤에서 도는 빛살
            d, n = math.hypot(w, h), 12
            p.setOpacity((0.20 + 0.14 * self.beat) * a)
            path = QPainterPath()
            for i in range(n):
                ang = t * 0.22 * (1 if s.n % 2 else -1) + i / n * math.tau
                path.moveTo(w / 2, cy)
                path.lineTo(w / 2 + d * math.cos(ang), cy + d * math.sin(ang))
                path.lineTo(w / 2 + d * math.cos(ang + 0.23), cy + d * math.sin(ang + 0.23))
                path.closeSubpath()
            p.fillPath(path, sc.sa)
            p.setOpacity(1.0)
            return
        if s.extra == "splash" and s.glyphs:                 # 글자 뒤에서 터지는 말풍선
            k = out_back(clamp((t - s.t) / 0.32)) * (1 + 0.07 * self.beat) * a
            rx = min(w * 0.62, max(abs(g.x) + g.px * 0.5 for g in s.glyphs) * 1.36) * k
            ry = min(h * 0.60, max(abs(g.y) + g.px * 0.5 for g in s.glyphs) * 1.62) * k
            path = lm.star_path(w / 2, cy, rx, ry, 17, 0.80, [0.5 + 0.5 * x for x in _R[s.n % 200:s.n % 200 + 60]], 0.03 * math.sin(t * 5))
            p.setBrush(lm.mix(sc.bg, sc.sa if s.n % 2 else sc.sb, 1.0 if self.look.style == "comic" else 0.45))
            p.setPen(QPen(sc.ink, h * 0.010, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(path)
            p.setPen(Qt.PenStyle.NoPen)
            return
        if s.extra not in ("marquee", "ring", "wall") or _complex(text):
            return
        if s.extra == "wall":                                # 화면을 가득 채운 가사 벽
            n = 8
            pm = self._row_pix(text + "  ", round(h / n * 0.92), s.face, lm.mix(sc.bg, sc.sa, 0.75), True)
            d = pm.deviceIndependentSize()
            for j in range(n):
                p.setOpacity((0.30 if j % 2 else 0.16) * a + 0.10 * self.beat * a)
                x = -((t * h * (0.05 + 0.05 * (j % 3)) * (1 if j % 2 else -1) + j * h * 0.3) % d.width())
                while x < w:
                    p.drawPixmap(QPointF(x, h * (j + 0.5) / n - d.height() / 2), pm)
                    x += d.width()
            p.setOpacity(1.0)
            return
        if s.extra == "marquee":
            pm = self._row_pix(text + "   ", round(h * 0.19), s.face, lm.mix(sc.bg, sc.ink, 0.55))
            d = pm.deviceIndependentSize()
            p.setOpacity(0.42 * a)
            for j in range(5):
                x = -((t * h * (0.10 + 0.03 * (j % 2)) * (1 if j % 2 else -1)) % d.width())
                while x < w:
                    p.drawPixmap(QPointF(x, h * (j + 0.5) / 5 - d.height() / 2), pm)
                    x += d.width()
            p.setOpacity(1.0)
            return
        px = round(h * 0.055)                                # 글자를 감싸는 원 (넓으면 위아래는 화면 밖)
        q = max([h * 0.40] + [math.hypot(g.x, g.y) + g.px * 0.62 for g in s.glyphs]) + px
        if q > math.hypot(w, h) * 0.5:
            return
        fm = QFontMetricsF(lm.face_font(s.face, px))
        unit = text + " ✦ "
        run = graphemes(unit * max(1, round(math.tau * q / max(1.0, fm.horizontalAdvance(unit)))))[:240]
        adv = [fm.horizontalAdvance(g) for g in run]
        k, x = math.tau / max(1.0, sum(adv)), 0.0
        p.setOpacity(0.85 * a)
        for g, d in zip(run, adv):
            ang = (x + d / 2) * k + t * 0.22 * (1 if s.n % 2 else -1)
            x += d
            if g.strip():
                pm = self._glyph(g, px, s.face, sc.a, "plain", sc.bg)
                size = pm.deviceIndependentSize()
                p.setTransform(QTransform().translate(w / 2 + q * math.sin(ang), h * (0.45 if s.subs else 0.5) - q * math.cos(ang)).rotate(math.degrees(ang)) * self._base)
                p.drawPixmap(QPointF(-size.width() / 2, -size.height() / 2), pm)
        p.setTransform(self._base)
        p.setOpacity(1.0)

    def _paint_pop(self, p, s: Scene, sc: lm.Scheme, t, w, h):
        """후렴이 시작할 때: 번지는 고리와 튀어 나가는 조각."""
        u = (t - s.t) / 1.1
        if not 0 <= u < 1:
            return
        e, cy = out_cubic(u), h * (0.45 if s.subs else 0.5)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for k, c in enumerate((sc.a, sc.b)):
            q = h * (0.10 + (0.75 - 0.2 * k) * e)
            p.setPen(QPen(lm._c(c, 0.75 * (1 - u)), h * 0.035 * (1 - u) + 1))
            p.drawEllipse(QPointF(w / 2, cy), q * 1.25, q)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(34):
            a, b, c = _R[(s.n * 11 + i * 3) % 512], _R[(s.n * 11 + i * 3 + 1) % 512], _R[(s.n * 11 + i * 3 + 2) % 512]
            ang, d = i / 34 * math.tau + a * 0.3, h * (0.55 + 0.30 * b) * e
            p.save()
            p.translate(w / 2 + d * 1.35 * math.cos(ang), cy + d * math.sin(ang) + h * 0.16 * u * u)
            p.rotate(360 * (c + u * a))
            p.setBrush(lm._c((sc.a, sc.b, sc.ink)[i % 3], 1 - u * u))
            lm._shape(p, (0, 1, 2)[i % 3], h * (0.010 + 0.008 * abs(c)))
            p.restore()

    def _sung(self, s: Scene, t: float) -> float | None:
        """이 줄을 부른 만큼 0~1. 노래방이 아니거나 이미 지난 줄이면 None."""
        i = bisect.bisect_right(self._starts, t) - 1
        return self.fill(s.t) if self.lead and i >= 0 and s.n == i and s.t == self._starts[i] else None

    def _paint_scene(self, p, s: Scene, sc: lm.Scheme, t, w, h):
        life = clamp((t - s.t) / max(0.5, s.end - s.t))
        zoom = 1 + 0.05 * life + (0.10 if s.power else 0.06) * self.beat
        base = QTransform().translate(w / 2, h * (0.45 if s.subs else 0.5)).rotate(s.angle).scale(zoom, zoom) * self._base
        if s.layout == "road":                               # 멀리 눕혀 앞으로 다가옴
            lay = QTransform()
            lay.rotate(34 - 8 * life, Qt.Axis.XAxis, h * 1.15)
            base = QTransform.fromScale(0.94 + 0.10 * life, 0.94 + 0.10 * life) * lay * base
        tones, style = (sc.ink, sc.a, sc.b, sc.bg), self.look.style

        fx, k, u = None, 0, self._sung(s, t)

        def stamp(pm, dx=0.0):
            if fx is not None and fx[0] in PIECES:
                draw_pieces(p, pm, fx[0], fx[1], k, dx, g.px)
                return
            size = pm.deviceIndependentSize()
            p.drawPixmap(QPointF(-size.width() / 2 + dx, -size.height() / 2), pm)
        for b in s.boxes:
            dt, v = t - s.t - s.glyphs[b.first].at, clamp((t - s.end) / OUT_S)
            if dt < 0 or v >= 1:
                continue
            p.setTransform(QTransform().translate(b.x, b.y).rotate(b.rot) * base)
            p.setOpacity(1 - v)
            p.fillRect(QRectF(-b.w / 2, -b.h / 2, b.w * out_cubic(clamp(dt / 0.28)) * (1 - v), b.h), tones[b.tone])
        order = [(part, k, g) for part in (("|under", "|face") if style in LAYERED else ("",)) for k, g in enumerate(s.glyphs)]
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)     # 그림을 옮기기만 하므로 필요 없음 (훨씬 빠름)
        for part, k, g in order:
            if part == "|under" and g.tone == 3:
                continue
            m = motion(s, g, t, w, h)
            if m is None or m[5] <= 0.01:
                continue
            x, y, sx, sy, ang, a, hot, fx = m
            if u is not None:
                a *= 0.42 + 0.58 * clamp(u * len(s.glyphs) - k)
            if part and fx is not None and fx[0] in PIECES:  # 조각나는 동안은 테두리째 한 번에
                if part == "|under":
                    continue
                part = ""
            ix, iy, ia, ik = idle(s, g, k, t, self.beat)
            x, y, ang, sx, sy = x + ix, y + iy, ang + ia, sx * ik, sy * ik
            if g.tone == 1:                                  # 강조한 글자는 박자에 더 튐
                sx, sy = sx * (1 + 0.10 * self.beat), sy * (1 + 0.10 * self.beat)
            at = QTransform().translate(x, y).rotate(ang).scale(sx, sy) * base
            if fx is not None and fx[0] in ("turnx", "turny"):
                turn = QTransform()
                turn.rotate(clamp(fx[1], -86, 86) if abs(fx[1]) < 90 else math.copysign(86, fx[1]),
                            Qt.Axis.XAxis if fx[0] == "turnx" else Qt.Axis.YAxis, max(400.0, g.px * 3.0))
                at = turn * at
                a *= clamp((90 - abs(fx[1])) / 25)           # 뒤를 향한 동안은 안 보임
                if a <= 0.01:
                    continue
            elif fx is not None and fx[0] == "streak" and abs(fx[1]) > 2 and part != "|face":
                ghost = self._glyph(g.ch, g.px, g.face, sc.a, "plain", sc.bg)
                for q in (4, 3, 2, 1):
                    p.setTransform(QTransform().translate(fx[1] * 0.16 * q, 0) * at)
                    p.setOpacity(a * 0.42 / q)
                    stamp(ghost)
            p.setTransform(at)
            st = "plain" if g.tone == 3 else style
            under = {"glow": sc.b if g.tone == 1 else sc.a, "extrude": sc.ink if g.tone == 1 else sc.a,
                     "fire": sc.b if lm.lum(sc.b) < lm.lum(sc.a) else sc.a, "holo": sc.a if lm.lum(sc.bg) < 0.3 else sc.bg}.get(st, sc.bg)
            if st == "rgb":                                  # 두 색이 어긋남 (튈 때 더)
                d = g.px * (0.022 + 0.07 * self.beat + max(0.0, math.sin(t * 1.7 + s.n) - 0.93))
                p.setOpacity(a * 0.9)
                stamp(self._glyph(g.ch, g.px, g.face, sc.a, "plain", sc.bg), -d)
                stamp(self._glyph(g.ch, g.px, g.face, sc.b, "plain", sc.bg), d)
                st = "plain"
            p.setOpacity(a)
            stamp(self._glyph(g.ch, g.px, g.face, tones[g.tone], st if g.tone == 3 else st + part, under))
            if hot > 0.02 and part != "|under" and g.tone == 0 and st not in ("extrude", "comic"):   # 막 나온 글자는 강조색에서 글자색으로
                p.setOpacity(a * hot)
                stamp(self._glyph(g.ch, g.px, g.face, tones[1 + s.n % 2], "plain", sc.bg))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setTransform(self._base)
        p.setOpacity(1.0)

    def _paint_next(self, p, t, w, h, sc):
        """위쪽에 다음 줄 · 그 줄이 나올 때 끝까지 차는 막대 (간주에는 남은 초도)."""
        i = bisect.bisect_right(self._starts, t)
        if i >= len(self._starts):
            return
        to, since = self._starts[i], self._starts[i - 1] if i else 0.0
        if i and to - self._ends[i - 1] >= GAP_S:            # 간주: 앞 줄이 사라진 때부터
            if t < self._ends[i - 1]:
                return
            since = self._ends[i - 1]
        px = max(13.0, min(28.0, h * 0.036))
        f = font(px, QFont.Weight.DemiBold)
        text = " ".join(self.lines[i].text.split())
        if to - since >= GAP_S:
            text = f"{max(1, math.ceil(to - t))}   {text}"
        fm = QFontMetricsF(f)
        text = fm.elidedText(text, Qt.TextElideMode.ElideRight, w * 0.8)
        tw, th, pad = max(px * 7, fm.horizontalAdvance(text)), fm.height(), px * 0.7
        r = QRectF((w - tw) / 2 - pad, h * 0.035, tw + 2 * pad, th + px * 0.95)
        p.setPen(Qt.PenStyle.NoPen)
        p.setOpacity(0.9)
        p.setBrush(sc.bg)
        p.drawRoundedRect(r, px * 0.6, px * 0.6)
        p.setFont(f)
        p.setPen(sc.ink)
        p.setOpacity(1.0)
        p.drawText(QRectF(r.x(), r.y() + px * 0.2, r.width(), th), int(Qt.AlignmentFlag.AlignCenter), text)
        k = max(3.0, px * 0.16)
        bar = QRectF(r.x() + pad, r.y() + th + px * 0.42, tw, k)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(sc.ink)
        p.setOpacity(0.22)
        p.drawRoundedRect(bar, k / 2, k / 2)
        p.setOpacity(1.0)
        bar.setWidth(max(k, tw * clamp((t - since) / max(0.1, to - since))))
        p.drawRoundedRect(bar, k / 2, k / 2)

    def _pill(self, p, text: str, r: QRectF, px: float, sc: lm.Scheme, a: float, sung: float | None = None):
        """바탕색 띠 위의 작은 글 (뒤 그림과 안 섞이게). sung = 첫 줄(발음)을 부른 만큼 — 나머지는 옅게."""
        if a <= 0:
            return
        p.setFont(font(px, QFont.Weight.DemiBold))
        flags = int(Qt.AlignmentFlag.AlignCenter) | WRAP
        p.setPen(sc.ink)
        box = p.boundingRect(r, flags, text)                 # 펜이 없으면 빈 칸이 나옴
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(sc.bg)
        p.setOpacity(0.9 * a)
        p.drawRoundedRect(box.adjusted(-px * 0.7, -px * 0.3, px * 0.7, px * 0.3), px * 0.6, px * 0.6)
        p.setOpacity(a)
        p.setPen(sc.ink)
        fm = QFontMetricsF(p.font())
        n = fm.horizontalAdvance(text.split("\n")[0])
        if sung is not None and sung < 1 and n <= r.width():
            x = r.center().x() - n / 2 + n * sung
            rest, whole = QPainterPath(), QPainterPath()
            rest.addRect(QRectF(x, box.y(), r.right() - x, fm.lineSpacing()))
            whole.addRect(r.adjusted(-2, -2, 2, 2))
            for path, k in ((rest, 0.45), (whole.subtracted(rest), 1.0)):
                p.save()
                p.setClipPath(path, Qt.ClipOperation.IntersectClip)
                p.setOpacity(a * k)
                p.drawText(r, flags, text)
                p.restore()
        else:
            p.drawText(r, flags, text)
        p.setOpacity(1.0)
