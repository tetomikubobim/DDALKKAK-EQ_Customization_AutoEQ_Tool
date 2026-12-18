"""
키네틱 타이포그래피의 '테마' (곡마다 다른 색 · 글꼴 · 배치 · 움직임) 와 뒤에서 움직이는 모션 그래픽.

모두 (시각, 곡 번호) 만으로 정해지는 벡터 그림. beat(0~1) 는 음악이 튀는 정도.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient, QTransform

from ..core import paths
from .lyrics_view import FAMILIES, Palette

_REST = ["Yu Gothic UI", "Segoe UI", "Malgun Gothic", "Microsoft YaHei UI"]
FACES = {                        # 글꼴 묶음 (앞 글꼴에 없는 글자는 뒤에서)
    "sans": (FAMILIES, QFont.Weight.Black),
    "heavy": (["Black Han Sans", "Dela Gothic One", *_REST], QFont.Weight.Normal),
    "pop": (["Dela Gothic One", "Black Han Sans", *_REST], QFont.Weight.Normal),
    "round": (["Jua", "BIZ UDPGothic", *_REST], QFont.Weight.Normal),
    "serif": (["Song Myung", "Noto Serif JP", "Yu Mincho", "BIZ UDPMincho", "Batang", "SimSun", *_REST], QFont.Weight.Normal),
}
_loaded = False


def load_fonts():
    """앱에 든 글꼴(assets/fonts)을 한 번만 올림."""
    global _loaded
    if not _loaded:
        _loaded = True
        for f in sorted((paths.assets_dir() / "fonts").glob("*.ttf")):
            QFontDatabase.addApplicationFont(str(f))


def face_font(face: str, px: float) -> QFont:
    fam, weight = FACES[face]
    f = QFont()
    f.setFamilies(fam)
    f.setPixelSize(max(6, round(px)))
    f.setWeight(weight)
    return f


# ---------------- 색 ----------------
@dataclass(frozen=True)
class Scheme:
    bg: QColor
    ink: QColor                  # 글자
    a: QColor                    # 강조하는 글자 (바탕에서 잘 보임)
    b: QColor
    sa: QColor                   # 뒤의 모양 (원래 색 그대로)
    sb: QColor


def hsv(h: float, s: float, v: float) -> QColor:
    return QColor.fromHsvF(h % 1.0, min(1.0, max(0.0, s)), min(1.0, max(0.0, v)))


def mix(c: QColor, to: QColor, k: float) -> QColor:
    return QColor(*(round(x + (y - x) * k) for x, y in zip(c.getRgb()[:3], to.getRgb()[:3])))


def lum(c: QColor) -> float:
    r, g, b = ((x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4) for x in (c.redF(), c.greenF(), c.blueF()))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: QColor, b: QColor) -> float:
    x, y = sorted((lum(a), lum(b)))
    return (y + 0.05) / (x + 0.05)


def scheme(bg, ink, a, b) -> Scheme:
    """글자 · 강조색이 바탕에서 잘 안 보이면 검정이나 흰색 쪽으로."""
    best = max((QColor(16, 14, 20), QColor(255, 255, 255)), key=lambda c: contrast(c, bg))
    down = lum(best) < 0.5                                   # 밝은 바탕: 색을 진하게, 어두운 바탕: 밝게

    def seen(c, least):
        h, s, v = max(0.0, c.hsvHueF()), c.hsvSaturationF(), c.valueF()
        for k in range(8):
            q = hsv(h, s + (0.06 * k if down and s > 0.05 else -0.08 * k if k > 3 else 0), v - 0.09 * k if down else v + 0.12 * k)
            if contrast(q, bg) >= least:
                return q
        return best
    return Scheme(bg, ink if contrast(ink, bg) >= 4.5 else best, seen(a, 2.6), seen(b, 2.6), seen(a, 1.15), seen(b, 1.15))


# ---------------- 테마 ----------------
@dataclass(frozen=True)
class Look:
    name: str
    schemes: tuple[Scheme, ...]
    faces: tuple[str, ...]
    motifs: tuple[str, ...]
    layouts: tuple[str, ...]
    enters: tuple[str, ...]
    exits: tuple[str, ...]
    extras: tuple[str, ...]      # 줄마다 번갈아: 뒤집힌 색 half · circle · band, 뒤 글자 marquee · ring, "" 없음
    wipes: tuple[str, ...]       # 색이 바뀔 때
    style: str                   # 글자: flat · halo · glow · extrude · rgb · fire · holo · comic
    hold: int                    # 몇 줄마다 색 · 그림을 바꾸는지
    idles: tuple[str, ...] = ("float",)      # 서 있는 동안: float · wave · hop · wobble · shiver · drift


NAMES = {"poster": "포스터", "neon": "네온", "paper": "종이와 먹", "night": "밤하늘", "glitch": "글리치", "bubble": "버블",
         "retro": "레트로", "mono": "흑백 도형", "fire": "불꽃", "water": "물결", "holo": "홀로그램", "comic": "만화 효과음",
         "sakura": "벚꽃", "space": "우주", "rain": "빗방울", "synth": "신스웨이브", "grunge": "그런지", "circuit": "회로", "snow": "눈"}


def make_look(name: str, pal: Palette, seed: int) -> Look:
    r = random.Random(seed ^ 0x5EED)
    gray = pal.sat < 0.12
    h1 = r.random() if gray else max(0.0, pal.a.hsvHueF())
    h2 = (h1 + r.choice((0.33, 0.45, 0.55))) % 1.0 if gray else max(0.0, pal.b.hsvHueF())
    if min(abs(h1 - h2), 1 - abs(h1 - h2)) < 0.1:            # 두 색이 비슷하면 하나를 반대쪽으로
        h2 = (h1 + 0.42) % 1.0
    white, black = QColor(255, 255, 255), QColor(17, 15, 21)
    if name == "poster":
        v1, v2, cream = hsv(h1, 0.82, 0.93), hsv(h2, 0.80, 0.95), hsv(h1, 0.06, 0.97)
        return Look(name, (scheme(v1, white, black, hsv(h2, 0.5, 1)), scheme(black, v2, v1, white), scheme(cream, black, v1, v2),
                           scheme(v2, black, white, v1)),
                    ("heavy", "pop", "serif"), ("stripes", "halftone", "shapes", "burst"), ("mix", "stack", "giant", "tilt", "focus", "orbit", "arc", "stairs"),
                    ("pop", "slide", "shards", "stretch", "zoom", "streak", "spin"), ("zoom", "shatter", "split", "fall", "shrink"),
                    ("half", "", "marquee", "circle", "rays", "band", "ring", "wall"), ("slash", "bars", "iris", "blinds"), "flat", 1, ("hop", "float"))
    if name == "neon":
        n1, n2 = hsv(h1, 0.62, 1), hsv(h2, 0.62, 1)
        return Look(name, (scheme(hsv(h1, 0.75, 0.10), white, n1, n2), scheme(hsv(h2, 0.7, 0.12), white, n2, n1),
                           scheme(QColor(8, 7, 14), white, n1, n2)),
                    ("sans", "heavy"), ("grid", "rings", "tunnel", "bars"), ("stack", "center", "road", "tilt", "arc", "orbit", "focus"),
                    ("zoom", "streak", "gather", "turn", "stretch", "type"), ("scatter", "dust", "zoom", "turn", "split"),
                    ("", "ring", "rays", "marquee"), ("blinds", "iris"), "glow", 2, ("float", "hop"))
    if name == "paper":
        p1, p2, ink = hsv(h1, 0.07, 0.96), hsv(0.11, 0.10, 0.94), hsv(h1, 0.5, 0.18)
        red = hsv(h2, 0.62, 0.72)
        return Look(name, (scheme(p1, ink, red, hsv(h1, 0.35, 0.6)), scheme(p2, ink, hsv(h1, 0.5, 0.55), red),
                           scheme(ink, p2, red, hsv(h1, 0.2, 0.75))),
                    ("serif",), ("ink", "petals", "ribbon"), ("column", "center", "giant", "stairs", "focus"),
                    ("rise", "dust", "type", "gather", "swing"), ("fade", "dust", "wind", "melt", "rise"), ("", "", "circle", ""), ("ink", "ink", "wave"), "flat", 3)
    if name == "night":
        l1, l2 = hsv(h1, 0.28, 1), hsv(h2, 0.32, 1)
        return Look(name, (scheme(hsv(0.62 + (h1 - 0.5) * 0.16, 0.72, 0.20), white, l1, l2),
                           scheme(hsv(0.70 + (h2 - 0.5) * 0.14, 0.66, 0.17), white, l2, l1), scheme(hsv(0.55, 0.75, 0.16), white, l1, l2)),
                    ("serif", "sans"), ("stars", "waves", "ribbon"), ("center", "stairs", "wavy", "arc", "focus", "column", "spiral"),
                    ("rise", "dust", "gather", "swing", "type"), ("rise", "dust", "fade", "wind"), ("", "ring", "", ""), ("wave", "iris"), "glow", 3, ("drift", "float"))
    if name == "glitch":
        v = hsv(h1, 0.85, 0.95)
        return Look(name, (scheme(black, white, v, hsv(h1 + 0.5, 0.8, 1)), scheme(white, black, v, hsv(h1 + 0.5, 0.8, 0.75)),
                           scheme(v, black, black, white)),
                    ("heavy", "sans", "serif"), ("scan", "barcode", "tunnel", "halftone"), ("mix", "stack", "road", "tilt", "giant", "stairs", "focus"),
                    ("glitch", "shards", "slide", "streak", "zoom", "type"), ("glitch", "shatter", "split", "shrink"),
                    ("marquee", "half", "wall", "", "band"), ("bars", "blinds", "slash"), "rgb", 1, ("shiver", "float"))
    if name == "bubble":
        k1, k2 = hsv(h1, 0.80, 0.48), hsv(h2, 0.80, 0.46)
        return Look(name, (scheme(hsv(h1, 0.26, 1), k1, hsv(h2, 0.6, 0.95), white), scheme(hsv(h2, 0.24, 1), k2, hsv(h1, 0.6, 0.95), white),
                           scheme(hsv(h1 + 0.12, 0.22, 1), k1, hsv(h2, 0.55, 0.95), white)),
                    ("round",), ("bubbles", "confetti", "shapes", "waves"), ("arc", "wavy", "center", "stack", "orbit", "mix", "stairs"),
                    ("pop", "drop", "swing", "turn", "spin"), ("shrink", "rise", "implode", "fall"), ("", "circle", "", "ring"), ("iris", "wave"), "halo", 2, ("hop", "wobble"))
    if name == "retro":
        o, y, t = hsv(0.03 + (h1 - 0.5) * 0.06, 0.78, 0.92), hsv(0.12, 0.55, 0.97), hsv(h2, 0.62, 0.42)
        return Look(name, (scheme(y, hsv(0.02, 0.8, 0.35), o, t), scheme(t, hsv(0.12, 0.28, 1), o, y), scheme(o, hsv(0.02, 0.9, 0.22), y, t)),
                    ("pop", "round"), ("burst", "arcs", "waves", "stripes"), ("arc", "stack", "wavy", "tilt", "focus", "orbit", "center"),
                    ("drop", "stretch", "turn", "swing", "pop"), ("fall", "shrink", "turn", "wind"), ("", "ring", "rays", "half"), ("iris", "slash", "wave"), "extrude", 2, ("hop", "float"))
    if name == "fire":
        cold = 0.48 < h1 < 0.75                              # 파란 표지면 푸른 불
        y, o, deep = (hsv(0.50, 0.45, 1), hsv(0.60, 0.80, 1), 0.63) if cold else (hsv(0.13, 0.70, 1), hsv(0.035, 0.88, 1), 0.01)
        return Look(name, (scheme(hsv(deep, 0.85, 0.10), white, y, o), scheme(hsv(deep, 0.92, 0.30), white, y, o),
                           scheme(QColor(12, 9, 10), white, o, y)),
                    ("heavy", "pop"), ("flames", "embers", "flames", "burst"), ("stack", "giant", "tilt", "focus", "mix", "road"),
                    ("shards", "rise", "zoom", "stretch", "dust", "drop"), ("dust", "shatter", "rise", "zoom"),
                    ("", "rays", "", "wall"), ("wave", "slash", "ink"), "fire", 2, ("shiver", "hop"))
    if name == "water":
        c1 = 0.52 + (h1 - 0.5) * 0.10
        foam, aqua = hsv(c1, 0.16, 1), hsv(c1 - 0.05, 0.50, 1)
        return Look(name, (scheme(hsv(c1 + 0.04, 0.88, 0.38), white, aqua, foam), scheme(hsv(c1 - 0.02, 0.20, 0.98), hsv(c1 + 0.08, 0.9, 0.34), hsv(c1 + 0.03, 0.8, 0.75), hsv(h2, 0.5, 0.8)),
                           scheme(hsv(c1 + 0.09, 0.85, 0.20), white, foam, aqua)),
                    ("round", "sans", "serif"), ("sea", "caustic", "waves", "ribbon"), ("wavy", "center", "arc", "orbit", "stairs", "focus"),
                    ("rise", "dust", "swing", "pop", "gather"), ("melt", "wind", "melt", "fade", "implode"), ("", "ring", "circle", ""), ("wave", "iris"),
                    "halo", 2, ("wave", "drift"))
    if name == "holo":
        ink = hsv(0.72, 0.75, 0.26)
        return Look(name, (scheme(hsv(0.72, 0.07, 0.99), ink, hsv(0.90, 0.70, 0.90), hsv(0.52, 0.70, 0.85)),
                           scheme(hsv(0.72, 0.60, 0.13), white, hsv(0.88, 0.35, 1), hsv(0.50, 0.40, 1)),
                           scheme(hsv(0.55, 0.10, 0.98), ink, hsv(0.62, 0.65, 0.92), hsv(0.92, 0.6, 0.92))),
                    ("sans", "heavy", "pop"), ("facets", "sheen", "rings", "facets"), ("stack", "orbit", "road", "center", "spiral", "giant", "focus"),
                    ("turn", "shards", "streak", "flip", "zoom"), ("turn", "shatter", "zoom", "dust"), ("", "wall", "ring", "rays", ""),
                    ("iris", "blinds", "slash"), "holo", 2, ("float", "wave"))
    if name == "comic":
        yel, red, cy = hsv(0.145, 0.85, 1), hsv(0.0 if h1 < 0.5 else 0.95, 0.80, 0.95), hsv(0.54, 0.75, 0.98)
        return Look(name, (scheme(yel, black, red, cy), scheme(white, black, red, yel), scheme(cy, black, red, yel), scheme(red, black, yel, white)),
                    ("pop", "heavy"), ("speed", "pow", "halftone", "speed", "burst"), ("tilt", "giant", "stack", "mix", "focus", "arc", "stairs"),
                    ("pop", "zoom", "streak", "drop", "spin", "stretch"), ("shatter", "shrink", "zoom", "fall"), ("splash", "", "splash", "half", "rays"),
                    ("slash", "iris", "bars"), "comic", 1, ("hop", "shiver"))
    if name == "sakura":
        pk, deep = hsv(0.94, 0.42, 0.98), hsv(0.93, 0.68, 0.72)
        return Look(name, (scheme(hsv(0.94, 0.09, 1), hsv(0.92, 0.75, 0.32), pk, deep), scheme(hsv(0.78, 0.55, 0.20), white, pk, hsv(0.94, 0.16, 1)),
                           scheme(hsv(0.55, 0.22, 0.98), hsv(0.90, 0.70, 0.32), pk, white)),
                    ("serif", "round"), ("blossom", "petals", "blossom", "ribbon"), ("column", "center", "wavy", "arc", "stairs", "orbit"),
                    ("dust", "swing", "rise", "gather", "type"), ("wind", "dust", "fade", "wind"), ("", "ring", "", "circle"), ("wave", "iris"),
                    "halo", 3, ("drift", "wave"))
    if name == "space":
        l1, l2 = hsv(h1, 0.42, 1), hsv(h2, 0.50, 1)
        return Look(name, (scheme(hsv(0.70, 0.80, 0.11), white, l1, l2), scheme(hsv(0.64 + (h1 - 0.5) * 0.12, 0.85, 0.22), white, l2, l1), scheme(QColor(7, 6, 14), white, l1, l2)),
                    ("sans", "heavy"), ("galaxy", "warp", "planets", "galaxy"), ("road", "orbit", "spiral", "center", "focus", "arc"),
                    ("streak", "gather", "dust", "turn", "zoom"), ("implode", "dust", "zoom", "scatter"), ("", "ring", "rays", ""), ("iris", "blinds"),
                    "holo", 2, ("drift", "float"))
    if name == "rain":
        c1, lamp = 0.58 + (h1 - 0.5) * 0.10, hsv(0.10 if gray else h2, 0.45, 1)      # 흐린 푸른 밤 + 표지 색 가로등
        return Look(name, (scheme(hsv(c1, 0.35, 0.16), white, lamp, hsv(c1, 0.25, 0.85)), scheme(hsv(c1, 0.20, 0.30), white, hsv(c1, 0.15, 0.95), lamp),
                           scheme(hsv(c1 + 0.03, 0.10, 0.88), hsv(c1, 0.6, 0.22), hsv(c1, 0.55, 0.55), lamp)),
                    ("serif", "sans", "round"), ("rain", "bokeh", "rain", "bokeh"), ("center", "column", "stairs", "focus", "wavy", "giant"),
                    ("rise", "dust", "gather", "type", "swing"), ("melt", "fade", "dust", "wind"), ("", "", "circle", ""), ("wave", "iris", "ink"),
                    "halo", 3, ("drift", "float"))
    if name == "synth":
        pk, cy, sun = hsv(0.90 + (h1 - 0.5) * 0.08, 0.70, 1), hsv(0.52 + (h2 - 0.5) * 0.06, 0.65, 1), hsv(0.08, 0.75, 1)
        return Look(name, (scheme(hsv(0.75, 0.80, 0.16), white, pk, sun), scheme(hsv(0.83, 0.75, 0.22), white, cy, pk), scheme(hsv(0.68, 0.85, 0.10), white, sun, cy)),
                    ("heavy", "sans", "pop"), ("palms", "skyline", "grid", "palms"), ("road", "center", "stack", "tilt", "arc", "giant", "focus"),
                    ("streak", "zoom", "slide", "stretch", "turn"), ("zoom", "split", "turn", "scatter"), ("", "rays", "marquee", "ring"),
                    ("blinds", "iris", "bars"), "extrude", 2, ("float", "wave"))
    if name == "grunge":
        hot, off, dirt = hsv(0.0, 0.85, 0.9) if gray else hsv(h1, 0.85, 0.95), hsv(0.12, 0.10, 0.90), hsv(0.08, 0.25, 0.22)
        return Look(name, (scheme(black, off, hot, off), scheme(off, black, hot, dirt), scheme(hot, black, black, off), scheme(dirt, off, hot, hsv(h2, 0.6, 0.9))),
                    ("heavy", "pop", "sans"), ("torn", "spray", "halftone", "torn"), ("tilt", "giant", "mix", "stack", "stairs", "focus"),
                    ("shards", "slide", "drop", "glitch", "stretch", "zoom"), ("shatter", "fall", "split", "dust"), ("half", "", "wall", "band", "splash"),
                    ("slash", "bars", "ink"), "flat", 1, ("shiver", "hop"))
    if name == "circuit":
        c = 0.47 if gray else h1                                 # 무채색 표지면 청록
        n1, n2 = hsv(c, 0.70, 1), hsv(c + 0.5, 0.55, 1)
        return Look(name, (scheme(hsv(c, 0.6, 0.09), white, n1, n2), scheme(QColor(8, 12, 14), white, n1, n2),
                           scheme(hsv(c, 0.12, 0.95), hsv(c, 0.8, 0.22), hsv(c, 0.85, 0.55), hsv(c + 0.5, 0.7, 0.55))),
                    ("sans", "heavy"), ("circuit", "pixels", "scan", "circuit"), ("stack", "road", "giant", "focus", "mix", "column", "center"),
                    ("type", "glitch", "streak", "slide", "gather", "zoom"), ("glitch", "dust", "split", "scatter"), ("", "marquee", "band", "ring"),
                    ("bars", "blinds"), "glow", 1, ("shiver", "float"))
    if name == "snow":
        ice, warm = hsv(0.56 + (h1 - 0.5) * 0.06, 0.30, 1), hsv(0.02 if gray else h2, 0.6, 0.95)
        return Look(name, (scheme(hsv(0.62, 0.65, 0.20), white, ice, warm), scheme(hsv(0.58, 0.08, 0.97), hsv(0.62, 0.7, 0.28), hsv(0.60, 0.65, 0.6), warm),
                           scheme(hsv(0.66, 0.55, 0.12), white, warm, ice)),
                    ("round", "serif", "sans"), ("snow", "sparkle", "snow", "bokeh"), ("center", "column", "stairs", "wavy", "arc", "focus", "orbit"),
                    ("dust", "rise", "gather", "swing", "pop"), ("dust", "fade", "wind", "rise"), ("", "ring", "", "circle"), ("iris", "wave"),
                    "halo", 3, ("drift", "float"))
    acc, light = hsv(h1, 0.85, 0.92), QColor(244, 243, 240)
    return Look("mono", (scheme(light, black, acc, QColor(150, 150, 156)), scheme(black, light, acc, QColor(120, 120, 128)),
                         scheme(QColor(206, 206, 210), black, acc, white)),
                ("sans", "serif", "heavy"), ("shapes", "tunnel", "barcode", "rings"), ("focus", "stairs", "giant", "mix", "column", "road", "center"),
                ("slide", "turn", "shards", "rise", "stretch"), ("split", "shatter", "fade", "turn", "shrink"), ("half", "", "circle", "wall", "band"), ("slash", "iris", "bars"),
                "flat", 2)


def choose(pal: Palette, pace: float, seed: int) -> str:
    """표지 색과 가사 빠르기(초당 글자 수, 0 = 모름)로 어울리는 테마. 비슷하면 곡마다 다르게."""
    pts = dict.fromkeys(NAMES, 0.0)

    def add(k, *names):
        for n in names:
            pts[n] += k
    if pace > 0:
        slow = pace < 2.6
        add(1.6, *(("paper", "night", "sakura", "water", "rain", "snow") if slow else ("poster", "retro", "bubble", "mono", "neon", "holo", "synth") if pace < 5
                   else ("glitch", "poster", "neon", "comic", "fire", "grunge", "circuit")))
        if slow:
            add(0.6, "retro", "mono", "space", "synth")
            add(-9.0, "glitch", "comic", "fire", "grunge", "circuit")
    if pal.sat < 0.12:
        add(1.2, "mono", "glitch", "paper", "space", "grunge", "rain")
    else:
        add(1.1, *(("bubble", "paper", "retro", "holo", "sakura", "snow") if pal.light > 0.62 else ("neon", "night", "glitch", "space", "fire", "rain", "circuit", "synth")
                   if pal.light < 0.3 else ("poster", "retro", "bubble", "comic", "water", "grunge", "synth")))
        h = pal.a.hsvHueF()
        add(0.5, *(("retro", "poster", "fire", "comic", "grunge", "synth") if h < 0.17 or h > 0.97 else ("night", "neon", "water", "space", "rain", "snow")
                   if 0.48 < h < 0.78 else ("sakura", "bubble", "holo", "synth") if h > 0.78 else ("bubble", "water", "circuit")))
    r = random.Random(seed ^ 0xA11)
    pts = {n: v + r.random() * 4.0 for n, v in pts.items()}
    return max(pts, key=pts.get)


# ---------------- 모션 그래픽 ----------------
def _c(c: QColor, alpha: float) -> QColor:
    c = QColor(c)
    c.setAlphaF(min(1.0, max(0.0, alpha)))
    return c


def _rnd(seed: int, n: int) -> list[float]:
    r = random.Random(seed)
    return [r.random() for _ in range(n)]


def _at(x, y, q, ang):
    """(x, y) 에서 각도 ang 로 q 만큼 간 자리."""
    return QPointF(x + q * math.cos(ang), y + q * math.sin(ang))


def _stripes(p, w, h, t, beat, s, r):
    gap, d = h * 0.22, math.hypot(w, h) / 2
    p.save()
    p.translate(w / 2, h / 2)
    p.rotate(-28 if r[0] < 0.5 else 28)
    x = -d - gap * 2 + (t * h * 0.09) % (gap * 2)
    while x < d:
        p.fillRect(QRectF(x, -d, gap * (0.72 + 0.35 * beat), d * 2), _c(s.a, 0.16))
        x += gap * 2
    p.restore()


def _halftone(p, w, h, t, beat, s, r):
    step = max(24.0, h / 14)
    p.setBrush(_c(s.a, 0.42))
    for j in range(int(h / step) + 2):
        for i in range(int(w / step) + 2):
            x, y = i * step + (step / 2 if j % 2 else 0), j * step
            edge = min(1.0, math.hypot((x / w - 0.5) * 1.7, (y / h - 0.5) * 1.7))
            k = edge ** 2 * (0.55 + 0.45 * math.sin(i * 0.45 + j * 0.3 - t * 2.2)) * (0.46 + 0.25 * beat)
            if k > 0.05:
                p.drawEllipse(QPointF(x, y), step * k, step * k)


def _shape(p, kind, q):
    if kind == 0:
        p.drawEllipse(QPointF(0, 0), q, q)
    elif kind == 1:
        p.drawRect(QRectF(-q * 0.85, -q * 0.85, q * 1.7, q * 1.7))
    elif kind == 2:
        p.drawPolygon(QPolygonF([_at(0, 0, q, a) for a in (-1.571, 0.524, 2.618)]))
    elif kind == 3:
        p.drawPie(QRectF(-q * 1.3, -q * 1.3, q * 2.6, q * 2.6), 0, 90 * 16)
    elif kind == 4:
        path = QPainterPath()
        path.addEllipse(QPointF(0, 0), q, q)
        path.addEllipse(QPointF(0, 0), q * 0.58, q * 0.58)
        p.drawPath(path)
    else:
        for k in range(3):
            p.drawRect(QRectF(-q, (k - 1) * q * 0.6 - q * 0.15, q * 2, q * 0.3))


def _shapes(p, w, h, t, beat, s, r):
    for i in range(8):
        a, b, c, d, e = r[i * 5:i * 5 + 5]
        ang, k = i / 8 * math.tau + t * 0.10, (0.36 + 0.16 * a) * 1.15      # 가운데 글자를 비켜 둘레를 돎
        p.save()
        p.translate(w * (0.5 + k * math.cos(ang)), h * (0.5 + k * math.sin(ang)))
        p.rotate(math.degrees(t * (0.3 + 0.5 * b)) * (1 if c < 0.5 else -1) + d * 360)
        p.setBrush(_c(s.a if i % 2 else s.b, 0.62))
        _shape(p, int(e * 6) % 6, h * (0.06 + 0.11 * c) * (1 + 0.35 * beat))
        p.restore()


def _burst(p, w, h, t, beat, s, r):
    n, d = 18, math.hypot(w, h)
    cx, cy, rot = w * (0.3 + 0.4 * r[0]), h * (1.05 if r[1] < 0.6 else 0.5), t * 0.12
    p.setBrush(_c(s.a, 0.17 + 0.08 * beat))
    for i in range(n):
        p.drawPolygon(QPolygonF([QPointF(cx, cy), _at(cx, cy, d, rot + i / n * math.tau), _at(cx, cy, d, rot + (i + 0.5) / n * math.tau)]))
    p.setBrush(_c(s.b, 0.30))
    q = h * (0.24 + 0.05 * beat)
    p.drawEllipse(QPointF(cx, cy), q, q)


def _grid(p, w, h, t, beat, s, r):
    top, R = h * 0.60, h * (0.30 + 0.03 * beat)
    sun = QPainterPath()
    sun.addEllipse(QPointF(w / 2, top - h * 0.06), R, R)
    p.save()
    p.setClipRect(QRectF(0, 0, w, top), Qt.ClipOperation.IntersectClip)
    p.fillPath(sun, _c(s.b, 0.34))
    for k in range(6):                                           # 해를 가르는 줄
        y = top - h * 0.02 - k * h * 0.052 - (t * h * 0.015) % (h * 0.052)
        p.fillRect(QRectF(w / 2 - R, y, 2 * R, h * 0.004 * (7 - k)), s.bg)
    p.restore()
    p.setPen(QPen(_c(s.a, 0.55 + 0.4 * beat), max(1.2, h * 0.003)))
    for i in range(-14, 15):
        p.drawLine(QPointF(w / 2 + i * w * 0.035, top), QPointF(w / 2 + i * w * 0.22, h))
    f = (t * 0.7) % 1.0
    for k in range(12):
        y = top + (h - top) * ((k + f) / 12) ** 2.2
        p.drawLine(QPointF(0, y), QPointF(w, y))


def _rings(p, w, h, t, beat, s, r):
    p.setBrush(Qt.BrushStyle.NoBrush)
    for k in range(7):
        f = ((k + t * 0.35) / 7) % 1.0
        q = h * (0.1 + 0.95 * f)
        pen = QPen(_c(s.a if k % 2 else s.b, (0.55 + 0.35 * beat) * math.sin(math.pi * f)), h * (0.006 + 0.02 * f))
        if k % 3 == 0:
            pen.setDashPattern([6, 3])
            pen.setDashOffset(t * 4)
        p.setPen(pen)
        p.drawEllipse(QPointF(w / 2, h / 2), q, q)


def _tunnel(p, w, h, t, beat, s, r):
    p.setBrush(Qt.BrushStyle.NoBrush)
    sides = 3 + int(r[0] * 4)
    for k in range(9):
        f = ((k + t * 0.5) / 9) % 1.0
        q = math.hypot(w, h) * 0.62 * f ** 1.8 * (1 + 0.1 * beat)
        p.setPen(QPen(_c(s.a if k % 2 else s.b, 0.55 * min(1.0, f * 2)), max(1.0, h * 0.014 * f)))
        p.drawPolygon(QPolygonF([_at(w / 2, h / 2, q, t * 0.18 + f * 1.6 + i * math.tau / sides) for i in range(sides)]))


def _bars(p, w, h, t, beat, s, r):
    n = 40
    for i in range(n):
        k = 0.5 + 0.5 * math.sin(t * (1.6 + 2.2 * r[i]) + r[i + 40] * 6.3)
        q, x, c = h * (0.03 + 0.13 * k * (0.45 + 1.1 * beat)), w * (i + 0.18) / n, _c(s.a if i % 2 else s.b, 0.62)
        p.fillRect(QRectF(x, h - q, w / n * 0.64, q), c)
        p.fillRect(QRectF(x, 0, w / n * 0.64, q * 0.6), c)


def _ink(p, w, h, t, beat, s, r):
    for i in range(5):                                           # 번지는 먹 얼룩
        x, y = w * (0.1 + 0.8 * r[i * 3]) + w * 0.02 * math.sin(t * 0.3 + i), h * (0.1 + 0.8 * r[i * 3 + 1])
        q = h * (0.10 + 0.16 * r[i * 3 + 2]) * (1 + 0.06 * math.sin(t * 0.5 + i * 2) + 0.1 * beat)
        p.setBrush(_c(s.b if i % 2 else s.a, 0.13))
        p.drawPolygon(QPolygonF([_at(x, y, q * (1 + 0.08 * math.sin(j / 60 * math.tau * 3 + i * 5 + t * 0.4) + 0.04 * math.sin(j / 60 * math.tau * 8 + i)),
                                     j / 60 * math.tau) for j in range(60)]))
    p.setPen(QPen(_c(s.a, 0.42), h * 0.035, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))      # 붓으로 그리는 원
    p.setBrush(Qt.BrushStyle.NoBrush)
    q, f = h * 0.40, min(1.0, (t * 0.12) % 1.3)
    p.drawArc(QRectF(w / 2 - q, h / 2 - q, q * 2, q * 2), round(16 * (100 + 20 * r[0])), -round(16 * 335 * f))


def _petals(p, w, h, t, beat, s, r):
    for i in range(30):
        a, b, c, d = r[i * 4:i * 4 + 4]
        x, q = (c + 0.05 * math.sin(t * 0.6 + d * 9) + t * 0.012) % 1.1 - 0.05, h * (0.012 + 0.018 * d)
        p.save()
        p.translate(w * x, h * ((a + t * (0.03 + 0.05 * b)) % 1.15 - 0.07))
        p.rotate(math.degrees(t * (0.5 + b)) + d * 360)
        p.scale(1, 0.35 + 0.65 * abs(math.sin(t * (0.7 + a) + c * 6)))
        path = QPainterPath(QPointF(0, -q * 1.5))
        path.quadTo(QPointF(q * 1.3, 0), QPointF(0, q * 1.5))
        path.quadTo(QPointF(-q * 1.3, 0), QPointF(0, -q * 1.5))
        p.setBrush(_c(s.a if i % 3 else s.b, 0.66))
        p.drawPath(path)
        p.restore()


def _ribbon(p, w, h, t, beat, s, r):
    p.setBrush(Qt.BrushStyle.NoBrush)
    for k in range(7):
        path = QPainterPath()
        for j in range(33):
            u = j / 32
            y = h * (0.5 + (0.26 + 0.05 * beat) * math.sin(u * 5 + t * 0.5 + k * 0.16 + r[0] * 6) * math.cos(u * 2.1 - t * 0.3 + k * 0.07))
            pt = QPointF(w * (u * 1.1 - 0.05), y + (k - 3) * h * 0.022)
            path.lineTo(pt) if j else path.moveTo(pt)
        p.setPen(QPen(_c(s.a if k % 2 else s.b, 0.42), max(1.2, h * 0.005)))
        p.drawPath(path)


def _stars(p, w, h, t, beat, s, r):
    pts = []
    for i in range(70):
        x, y, z = w * ((r[i * 3] + t * 0.004) % 1.0), h * r[i * 3 + 1] * 0.95, r[i * 3 + 2]
        q = h * (0.0015 + 0.0035 * z) * (1 + 0.8 * beat)
        p.setBrush(_c(s.a if i % 3 else s.b, 0.35 + 0.65 * abs(math.sin(t * (0.5 + z) + z * 20))))
        p.drawEllipse(QPointF(x, y), q, q)
        if i < 9:
            pts.append((x, y))
    p.setPen(QPen(_c(s.a, 0.28), max(1.0, h * 0.0018)))          # 별자리
    pts.sort()
    for a, b in zip(pts, pts[1:]):
        if b[0] - a[0] < w * 0.3:
            p.drawLine(QPointF(*a), QPointF(*b))
    n = math.floor(t / 4.5)                                      # 별똥별
    f, rr = (t / 4.5 - n) / 0.22, _rnd(n * 77 + 5, 2)
    if f < 1:
        x, y = w * (0.1 + 0.6 * rr[0] + 0.3 * f), h * (0.05 + 0.25 * rr[1] + 0.22 * f)
        p.setPen(QPen(_c(s.b, 0.9 * (1 - f)), max(1.5, h * 0.004), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(x, y), QPointF(x - w * 0.09, y - h * 0.065))
    p.setPen(Qt.PenStyle.NoPen)
    m, x = h * 0.13, w * (0.14 + 0.72 * round(r[3]))             # 달
    moon, cut = QPainterPath(), QPainterPath()
    moon.addEllipse(QPointF(x, h * 0.2), m, m)
    cut.addEllipse(QPointF(x + m * 0.45, h * 0.2 - m * 0.18), m * 0.95, m * 0.95)
    p.fillPath(moon.subtracted(cut), _c(s.a, 0.55))


def _waves(p, w, h, t, beat, s, r):
    for k in range(4):
        path = QPainterPath(QPointF(0, h))
        for j in range(29):
            u = j / 28
            path.lineTo(QPointF(w * u, h * (0.70 + 0.08 * k) + h * (0.030 + 0.03 * beat) * math.sin(u * (7 + k) + t * (0.8 + 0.25 * k) + k * 2)
                                + h * 0.016 * math.sin(u * 15 - t * 1.1 + k)))
        path.lineTo(QPointF(w, h))
        path.closeSubpath()
        p.fillPath(path, _c(s.a if k % 2 else s.b, 0.20))


def _scan(p, w, h, t, beat, s, r):
    rr = _rnd(math.floor(t * 7) * 31 + int(r[0] * 999), 28)      # 초당 7 번 자리를 바꾸는 깨진 띠 (작고 옅게)
    for i in range(7):
        a, b, c, d = rr[i * 4:i * 4 + 4]
        p.fillRect(QRectF(w * (a * 1.2 - 0.2), h * b, w * (0.08 + 0.4 * c), h * (0.006 + 0.035 * d * d)), _c(s.a if i % 2 else s.b, 0.34 + 0.3 * beat))
    for k in range(int(h / 6)):
        p.fillRect(QRectF(0, k * 6 + (t * 12) % 6, w, 1.4), _c(s.ink, 0.055))
    p.fillRect(QRectF(0, (t * 0.23) % 1.2 * h - h * 0.1, w, h * 0.07), _c(s.ink, 0.06))


def _barcode(p, w, h, t, beat, s, r):
    tall = h * (0.10 + 0.05 * beat)
    for side in (0, 1):
        n = [(h * (0.006 + 0.03 * r[(i * 7 + side) % 60] ** 2), h * (0.006 + 0.02 * r[(i * 3 + 11) % 60])) for i in range(60)]
        x, i = -((t * h * 0.12) % sum(a + b for a, b in n)), 0   # 60 개가 한 바퀴
        while x < w:
            q, gap = n[i % 60]
            if x + q > 0:
                p.fillRect(QRectF(x if not side else w - x - q, 0 if not side else h - tall, q, tall), _c(s.ink if i % 5 else s.a, 0.60))
            x, i = x + q + gap, i + 1


def _bubbles(p, w, h, t, beat, s, r):
    for i in range(4):                                           # 구석의 큰 말랑한 덩어리
        q = h * (0.22 + 0.14 * r[i * 2]) * (1 + 0.07 * math.sin(t * 0.8 + i) + 0.1 * beat)
        p.setBrush(_c(s.a if i % 2 else s.b, 0.62))
        p.drawEllipse(QPointF(w * ((0.04, 0.95, 0.1, 0.88)[i] + 0.02 * math.sin(t * 0.4 + i)), h * (0.08, 0.12, 0.95, 0.9)[i]),
                      q, q * (1 + 0.08 * math.sin(t * 1.3 + i * 2)))
    for i in range(20):
        a, b, c = r[10 + i * 3:13 + i * 3]
        q = h * (0.012 + 0.04 * c) * (1 + 0.25 * beat)
        x, y = w * (b + 0.015 * math.sin(t + c * 9)), h * (1.1 - (a + t * (0.05 + 0.08 * b)) % 1.2)
        p.setPen(QPen(_c(s.b if i % 2 else s.a, 0.85), max(1.5, q * 0.14)))
        p.setBrush(_c(s.b, 0.20))
        p.drawEllipse(QPointF(x, y), q, q)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_c(s.b, 0.9))
        p.drawEllipse(QPointF(x - q * 0.35, y - q * 0.35), q * 0.16, q * 0.16)


def _confetti(p, w, h, t, beat, s, r):
    for i in range(44):
        a, b, c, d = r[i * 4:i * 4 + 4]
        p.save()
        p.translate(w * (c + 0.02 * math.sin(t * 1.3 + d * 9)), h * ((a + t * (0.06 + 0.1 * b)) % 1.1 - 0.05))
        p.rotate(d * 360 + math.degrees(t * (1 + b * 2)))
        p.setBrush(_c((s.a, s.b, s.ink)[i % 3], 0.75))
        _shape(p, (1, 2, 0, 4)[i % 4], h * (0.008 + 0.012 * d) * (1 + 0.5 * beat))
        p.restore()


def _arcs(p, w, h, t, beat, s, r):
    cx, cy = w * (0.08 if r[0] < 0.5 else 0.92), h * 1.02
    p.setBrush(Qt.BrushStyle.NoBrush)
    for k in range(6):
        q = h * (0.34 + 0.12 * k + 0.02 * math.sin(t * 1.2 - k * 0.5) + 0.04 * beat)
        p.setPen(QPen(_c((s.a, s.b, s.ink)[k % 3], 0.46), h * 0.085))
        p.drawArc(QRectF(cx - q, cy - q, q * 2, q * 2), 0, 180 * 16)


def _flames(p, w, h, t, beat, s, r):
    for k in range(3):                                           # 뒤에서 앞으로 세 겹의 불길 (끝이 뾰족한 불꽃 여럿)
        path, n = QPainterPath(), 11 + 3 * k
        path.setFillRule(Qt.FillRule.WindingFill)
        path.addRect(QRectF(0, h * (0.97 - 0.02 * k), w, h * 0.1))
        for i in range(n):
            z = r[(k * 40 + i * 3) % 240]
            x, wide = w * ((i + 0.5 + 0.5 * (z - 0.5)) / n), w / n * (1.25 + 0.5 * z)
            side = abs(2 * x / w - 1)                            # 가운데 글자 뒤는 낮게
            q = h * (0.50 - 0.12 * k + 0.12 * beat) * (0.42 + 0.58 * side) * (0.70 + 0.30 * math.sin(t * (2.1 + z) + z * 30)) * (0.7 + 0.5 * r[(i * 7 + k) % 240])
            sway = wide * 0.45 * math.sin(t * (2.6 + z) + i * 1.9)
            path.moveTo(x - wide / 2, h * 1.02)
            path.cubicTo(QPointF(x - wide * 0.62, h - q * 0.42), QPointF(x - wide * 0.10 + sway * 0.2, h - q * 0.55), QPointF(x + sway, h - q))
            path.cubicTo(QPointF(x + wide * 0.16 + sway * 0.5, h - q * 0.62), QPointF(x + wide * 0.62, h - q * 0.40), QPointF(x + wide / 2, h * 1.02))
            path.closeSubpath()
        g = QLinearGradient(0, h, 0, h * 0.45)
        g.setColorAt(0, _c((s.b, s.b, s.a)[k], (0.45, 0.60, 0.85)[k]))
        g.setColorAt(1, _c((s.b, s.b, s.b)[k], (0.12, 0.16, 0.20)[k]))
        p.fillPath(path, g)
    _embers(p, w, h, t, beat, s, r, 22)


def _embers(p, w, h, t, beat, s, r, n=46):
    for i in range(n):                                           # 떠오르는 불티
        a, b, c, d = r[i * 4:i * 4 + 4]
        f = (a + t * (0.09 + 0.14 * b)) % 1.0
        x = w * (c + 0.04 * math.sin(t * (0.9 + d) + d * 9) * (0.3 + f))
        q = h * (0.0025 + 0.006 * d) * (1 - 0.6 * f) * (1 + 0.8 * beat)
        al = math.sin(math.pi * f) * (0.65 + 0.35 * math.sin(t * 6 + d * 30))
        p.setBrush(_c(s.b, al * 0.28))
        p.drawEllipse(QPointF(x, h * (1.05 - 1.1 * f)), q * 2.8, q * 2.8)
        p.setBrush(_c(s.a, al))
        p.drawEllipse(QPointF(x, h * (1.05 - 1.1 * f)), q, q)


def _sea(p, w, h, t, beat, s, r):
    p.save()
    for i in range(6):                                           # 위에서 내려오는 빛줄기
        x, q = w * (0.04 + 0.19 * i + 0.03 * math.sin(t * 0.35 + i * 2)), w * (0.035 + 0.05 * r[i])
        g = QLinearGradient(0, 0, 0, h * 0.95)
        g.setColorAt(0, _c(s.a, 0.26 + 0.10 * math.sin(t * 0.8 + i * 1.7) + 0.08 * beat))
        g.setColorAt(1, _c(s.a, 0.0))
        p.setBrush(g)
        p.drawPolygon(QPolygonF([QPointF(x, -5), QPointF(x + q, -5), QPointF(x + q * 2.2 - w * 0.16, h), QPointF(x - q * 0.6 - w * 0.16, h)]))
    p.restore()
    for k in range(3):                                           # 바닥의 물결
        path = QPainterPath(QPointF(0, h))
        for j in range(33):
            u = j / 32
            path.lineTo(QPointF(w * u, h * (0.80 + 0.07 * k) + h * (0.022 + 0.03 * beat) * math.sin(u * (6 + 2 * k) + t * (0.9 + 0.3 * k) + k * 2)))
        path.lineTo(QPointF(w, h))
        path.closeSubpath()
        p.fillPath(path, _c(s.b, 0.22))
    for i in range(16):                                          # 올라가는 물방울
        a, b, c = r[20 + i * 3:23 + i * 3]
        q = h * (0.006 + 0.022 * c) * (1 + 0.2 * beat)
        x, y = w * (b + 0.012 * math.sin(t * 1.6 + c * 9)), h * (1.08 - (a + t * (0.06 + 0.07 * c)) % 1.16)
        p.setPen(QPen(_c(s.a, 0.75), max(1.2, q * 0.16)))
        p.setBrush(_c(s.a, 0.12))
        p.drawEllipse(QPointF(x, y), q, q)
        p.drawArc(QRectF(x - q * 0.6, y - q * 0.6, q * 1.2, q * 1.2), 100 * 16, 70 * 16)
    p.setPen(Qt.PenStyle.NoPen)


def _caustic(p, w, h, t, beat, s, r):
    p.setBrush(Qt.BrushStyle.NoBrush)                            # 수면에 번지는 동그라미
    for i in range(6):
        f, n = math.modf(t * 0.16 + i / 6)
        a, b = _rnd(int(n) * 13 + i * 7 + int(r[0] * 999), 2)
        for k in range(3):
            q = h * (0.5 * f - 0.055 * k)
            if q > 0:
                p.setPen(QPen(_c(s.a if i % 2 else s.b, (1 - f) * (0.62 - 0.16 * k + 0.2 * beat)), max(1.2, h * 0.005)))
                p.drawEllipse(QPointF(w * (0.06 + 0.88 * a), h * (0.1 + 0.8 * b)), q, q * 0.42)
    p.setPen(Qt.PenStyle.NoPen)


def _facets(p, w, h, t, beat, s, r):
    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)     # 맞닿은 판 사이에 틈이 안 보이게 (빠르기도 함)
    nx, ny = 7, 4                                                # 빛에 따라 색이 도는 세모 판
    pts = {}
    for j in range(ny + 1):
        for i in range(nx + 1):
            k = (i * 7 + j * 13) % 110
            e = 0 if i in (0, nx) or j in (0, ny) else 1
            pts[i, j] = QPointF(w * (i + e * (r[k * 2] - 0.5) * 0.8 + e * 0.08 * math.sin(t * 0.5 + k)) / nx,
                                h * (j + e * (r[k * 2 + 1] - 0.5) * 0.8 + e * 0.08 * math.cos(t * 0.4 + k)) / ny)
    light, base = s.bg.valueF() > 0.5, max(0.0, s.a.hsvHueF())
    for j in range(ny):
        for i in range(nx):
            for k, tri in enumerate(((pts[i, j], pts[i + 1, j], pts[i, j + 1]), (pts[i + 1, j], pts[i + 1, j + 1], pts[i, j + 1]))):
                z = math.sin(i * 0.55 + j * 0.9 + k * 0.6 - t * 0.7)
                c = hsv(base + 0.13 * z + 0.05 * i, 0.42 if light else 0.62, 1.0)
                p.setBrush(_c(c, (0.34 if light else 0.20) + 0.16 * z + 0.08 * beat))
                p.drawPolygon(QPolygonF(tri))
    p.setRenderHint(QPainter.RenderHint.Antialiasing)


def _sheen(p, w, h, t, beat, s, r):
    d = math.hypot(w, h)                                         # 비스듬히 지나가는 무지갯빛
    g = QLinearGradient(0, 0, w, h)
    base = max(0.0, s.b.hsvHueF())
    for k in range(9):
        u = k / 8
        g.setColorAt(u, _c(hsv(base + 0.45 * math.sin(u * 3.4 + t * 0.35), 0.45, 1.0), 0.30 + 0.12 * math.sin(u * 14 - t * 1.4)))
    p.fillRect(QRectF(0, 0, w, h), g)
    p.save()
    p.translate(w / 2, h / 2)
    p.rotate(28)
    for i in range(4):
        x = ((r[i] + t * (0.05 + 0.03 * i)) % 1.0 - 0.5) * d * 1.2
        q = h * (0.02 + 0.07 * r[i + 4])
        p.fillRect(QRectF(x, -d / 2, q, d), _c(QColor(255, 255, 255), 0.20 + 0.14 * beat))
    p.restore()


def _speed(p, w, h, t, beat, s, r):
    n, d = 70, math.hypot(w, h)                                  # 만화 집중선 (조금씩 떨림)
    rr = _rnd(math.floor(t * 8) + int(r[0] * 999), n)
    p.setBrush(_c(s.ink, 0.82))
    for i in range(n):
        ang, half = (i + 0.7 * r[i % 120]) / n * math.tau, 0.004 + 0.013 * r[(i * 3) % 120]
        q = d * (0.36 + 0.10 * rr[i] - 0.04 * beat)
        p.drawPolygon(QPolygonF([_at(w / 2, h / 2, q, ang), _at(w / 2, h / 2, d, ang - half), _at(w / 2, h / 2, d, ang + half)]))


def star_path(cx, cy, rx, ry, n, deep, rnd, turn=0.0) -> QPainterPath:
    """뾰족뾰족한 말풍선 · 폭발 모양."""
    path = QPainterPath()
    for j in range(n * 2):
        k = (1.0 + 0.28 * (rnd[j % len(rnd)] - 0.5)) if j % 2 == 0 else deep
        ang = turn + j / (n * 2) * math.tau
        pt = QPointF(cx + rx * k * math.cos(ang), cy + ry * k * math.sin(ang))
        path.lineTo(pt) if j else path.moveTo(pt)
    path.closeSubpath()
    return path


def _pow(p, w, h, t, beat, s, r):
    _halftone(p, w, h, t * 0.5, beat, s, r)
    for i in range(5):                                           # 구석에서 터지는 별
        f = (t * 0.45 + i * 0.37) % 1.0
        k = min(1.0, f * 7) * (1 - max(0.0, f - 0.75) / 0.25)
        if k <= 0.02:
            continue
        a, b = _rnd(int(t * 0.45 + i * 0.37) * 17 + i, 2)
        x, y = w * ((0.02 if i % 2 else 0.82) + 0.16 * a), h * (0.06 + 0.88 * b)
        path = star_path(x, y, h * 0.15 * k * (1 + 0.15 * beat), h * 0.13 * k, 11, 0.58, r[i * 7:i * 7 + 23], a * 3)
        p.setBrush(_c(s.b if i % 2 else s.a, 1.0))
        p.setPen(QPen(QColor(17, 15, 21), h * 0.007, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPath(path)
    p.setPen(Qt.PenStyle.NoPen)


def _flower(q: float) -> QPainterPath:
    path = QPainterPath()                                        # 끝이 갈라진 꽃잎 다섯
    path.setFillRule(Qt.FillRule.WindingFill)
    m = QTransform()
    for _ in range(5):
        leaf = QPainterPath(QPointF(0, 0))
        leaf.cubicTo(QPointF(-q * 0.62, -q * 0.35), QPointF(-q * 0.45, -q * 1.0), QPointF(-q * 0.14, -q))
        leaf.lineTo(QPointF(0, -q * 0.84))
        leaf.lineTo(QPointF(q * 0.14, -q))
        leaf.cubicTo(QPointF(q * 0.45, -q * 1.0), QPointF(q * 0.62, -q * 0.35), QPointF(0, 0))
        path.addPath(m.map(leaf))
        m.rotate(72)
    return path


def _blossom(p, w, h, t, beat, s, r):
    side = 1 if r[0] < 0.5 else -1                               # 위 구석에서 뻗은 가지
    p.save()
    if side < 0:
        p.translate(w, 0)
        p.scale(-1, 1)
    sway = math.sin(t * 0.6) * h * 0.008 * (1 + beat)
    wood = mix(s.ink, s.b, 0.25)
    joints = [QPointF(-10, h * 0.10), QPointF(h * 0.30, h * 0.13 + sway), QPointF(h * 0.62, h * 0.07 + sway * 2), QPointF(h * 0.92, h * 0.15 + sway * 3)]
    p.setBrush(Qt.BrushStyle.NoBrush)
    for a, b, k in zip(joints, joints[1:], (0.022, 0.014, 0.008)):
        p.setPen(QPen(_c(wood, 0.85), h * k, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(a, b)
        tip = QPointF((a.x() + b.x()) / 2 + h * 0.10, (a.y() + b.y()) / 2 + h * 0.13 + sway * 2)
        p.setPen(QPen(_c(wood, 0.85), h * k * 0.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF((a.x() + b.x()) / 2, (a.y() + b.y()) / 2), tip)
        joints.append(tip)
    p.setPen(Qt.PenStyle.NoPen)
    for i in range(26):
        o = joints[1 + i % (len(joints) - 1)]
        a, b, c = r[i * 3 + 30:i * 3 + 33]
        p.save()
        p.translate(o.x() + (a - 0.5) * h * 0.20, o.y() + (b - 0.5) * h * 0.13 + sway)
        p.rotate(c * 360 + 5 * math.sin(t * 0.8 + c * 9))
        q = h * (0.022 + 0.022 * c) * (1 + 0.12 * beat)
        p.fillPath(_flower(q), _c(s.a if i % 3 else s.b, 0.92))
        p.setBrush(_c(s.bg, 0.9))
        p.drawEllipse(QPointF(0, 0), q * 0.17, q * 0.17)
        p.restore()
    p.restore()
    _petals(p, w, h, t, beat, s, r)


def _galaxy(p, w, h, t, beat, s, r):
    cx, cy = w * (0.32 + 0.36 * r[0]), h * (0.40 + 0.2 * r[1])
    g = QRadialGradient(cx, cy, h * 0.62)
    g.setColorAt(0, _c(s.a, 0.50 + 0.2 * beat))
    g.setColorAt(0.28, _c(s.b, 0.26))
    g.setColorAt(1, _c(s.b, 0.0))
    p.fillRect(QRectF(0, 0, w, h), g)
    for i in range(230):                                         # 기울어진 소용돌이 팔 세 개
        a, b = r[i % 240], r[(i * 7 + 3) % 240]
        k = (i / 230) ** 0.75
        ang = k * 5.2 + (i % 3) * math.tau / 3 + t * 0.10 * (1.6 - k) + (a - 0.5) * 0.7
        x, y = h * 0.95 * k * math.cos(ang), h * 0.38 * k * math.sin(ang)
        q = h * (0.0014 + 0.004 * b * b) * (1 + 0.6 * beat)
        p.setBrush(_c((s.a, s.b, s.ink)[i % 3], 0.45 + 0.5 * abs(math.sin(t * (0.6 + a) + b * 20))))
        p.drawEllipse(QPointF(cx + x * 0.94 - y * 0.34, cy + x * 0.34 + y * 0.94), q, q)


def _warp(p, w, h, t, beat, s, r):
    d = math.hypot(w, h) * 0.56                                  # 별 사이를 날아감
    for i in range(90):
        a, b, c = r[(i * 2) % 240], r[(i * 2 + 1) % 240], r[(i * 5 + 2) % 240]
        f = (b + t * (0.14 + 0.12 * c)) % 1.0
        q0, q1, ang = d * f ** 2.2, d * max(0.0, f - 0.05 - 0.05 * beat) ** 2.2, (a + i / 90) * math.tau
        p.setPen(QPen(_c((s.a, s.b, s.ink)[i % 3], min(1.0, f * 2.2)), max(1.0, h * 0.006 * f), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(_at(w / 2, h / 2, q1, ang), _at(w / 2, h / 2, q0 + 1, ang))
    p.setPen(Qt.PenStyle.NoPen)


def _planets(p, w, h, t, beat, s, r):
    for i in range(60):
        q = h * (0.001 + 0.0025 * r[i * 3 + 2])
        p.setBrush(_c(s.ink, 0.25 + 0.6 * abs(math.sin(t * 0.7 + i * 2.3))))
        p.drawEllipse(QPointF(w * r[i * 3], h * r[i * 3 + 1]), q, q)
    for k, (x, y, q) in enumerate(((0.13, 0.24, 0.17), (0.88, 0.74, 0.25), (0.80, 0.13, 0.055))):
        x, y, q = w * (x + 0.006 * math.sin(t * 0.3 + k)), h * (y + 0.012 * math.cos(t * 0.4 + k)), h * q * (1 + 0.04 * beat)
        c = (s.a, s.b, s.a)[k]
        ring = QRectF(-q * 1.75, -q * 0.42, q * 3.5, q * 0.84)
        p.save()
        p.translate(x, y)
        p.rotate(-18 + 10 * k)
        if k < 2:                                                # 고리의 뒤쪽 → 행성 → 앞쪽
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(_c(s.ink, 0.45), h * 0.008))
            p.drawArc(ring, 0, 180 * 16)
            p.setPen(Qt.PenStyle.NoPen)
        g = QRadialGradient(-q * 0.4, -q * 0.45, q * 1.6)
        g.setColorAt(0, mix(c, QColor(255, 255, 255), 0.35))
        g.setColorAt(0.5, mix(c, s.bg, 0.25))
        g.setColorAt(1, mix(c, s.bg, 0.85))
        p.setBrush(g)
        p.drawEllipse(QPointF(0, 0), q, q)
        if k < 2:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(_c(s.ink, 0.75), h * 0.008))
            p.drawArc(ring, 180 * 16, 180 * 16)
            p.setPen(Qt.PenStyle.NoPen)
        p.restore()


# ---- 빗방울 · 신스웨이브 · 그런지 · 회로 · 눈 (12-18) ----
def _bokeh(p, w, h, t, beat, s, r):
    for i in range(22):                                          # 흐린 빛망울
        a, b, c, d = r[i * 4:i * 4 + 4]
        x = w * ((a + t * 0.006 * (0.5 + b)) % 1.2 - 0.1)
        y = h * (0.12 + 0.76 * c + 0.03 * math.sin(t * 0.3 + d * 9))
        q = h * (0.04 + 0.11 * d) * (1 + 0.15 * beat)
        al = (0.16 + 0.22 * b) * (0.6 + 0.4 * math.sin(t * (0.4 + c) + a * 20))
        col = s.a if i % 3 else s.b
        g = QRadialGradient(QPointF(x, y), q)
        g.setColorAt(0, _c(col, al))
        g.setColorAt(0.75, _c(col, al * 0.8))
        g.setColorAt(1, _c(col, 0))
        p.setBrush(g)
        p.drawEllipse(QPointF(x, y), q, q)


def _rain(p, w, h, t, beat, s, r):
    L = h * 0.07
    p.setPen(QPen(_c(s.a, 0.30 + 0.15 * beat), max(1.0, h * 0.0022), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for i in range(60):                                          # 내리는 빗줄기
        a, b, c = r[i * 3:i * 3 + 3]
        y = h * ((a + t * (0.9 + 0.8 * b)) % 1.2 - 0.1)
        x = w * c + y * 0.12
        x = x % (w * 1.05)
        p.drawLine(QPointF(x, y), QPointF(x - L * 0.12, y + L * (0.6 + 0.6 * b)))
    p.setPen(Qt.PenStyle.NoPen)
    for i in range(14):                                          # 유리창을 타고 내려오는 물방울
        a, b, c, d = r[180 + i * 4:184 + i * 4]
        f = (a + t * (0.02 + 0.05 * b)) % 1.0
        x, y, q = w * (0.04 + 0.92 * c) + w * 0.003 * math.sin(t * 2 + d * 9), h * (f * 1.1 - 0.05), h * (0.008 + 0.012 * d)
        trail = QLinearGradient(0, y - h * 0.10 * (0.3 + b), 0, y)       # 지나온 자국: 위로 갈수록 옅게
        trail.setColorAt(0, _c(s.b, 0.0))
        trail.setColorAt(1, _c(s.b, 0.14))
        p.setBrush(trail)
        p.drawRoundedRect(QRectF(x - q * 0.3, y - h * 0.10 * (0.3 + b), q * 0.6, h * 0.10 * (0.3 + b)), q * 0.3, q * 0.3)
        p.setBrush(_c(s.b, 0.45))
        p.drawEllipse(QPointF(x, y), q * 0.8, q)
        p.setBrush(_c(QColor(255, 255, 255), 0.35))
        p.drawEllipse(QPointF(x - q * 0.25, y - q * 0.3), q * 0.22, q * 0.28)


def _palm(p, x, base, hgt, lean, sway, col):
    top = QPointF(x + lean * hgt * 0.25, base - hgt)
    trunk = QPainterPath(QPointF(x - hgt * 0.025, base))
    trunk.quadTo(QPointF(x + lean * hgt * 0.05, base - hgt * 0.5), QPointF(top.x() - hgt * 0.012, top.y()))
    trunk.lineTo(QPointF(top.x() + hgt * 0.012, top.y()))
    trunk.quadTo(QPointF(x + lean * hgt * 0.05 + hgt * 0.03, base - hgt * 0.5), QPointF(x + hgt * 0.025, base))
    trunk.closeSubpath()
    for k in range(7):                                           # 잎: 위로 펼쳐졌다 끝이 처짐
        ang = math.radians(-172 + k * 27) + sway
        L = hgt * (0.38 + 0.08 * math.sin(k * 1.7))
        end = _at(top.x(), top.y(), L, ang)
        end.setY(end.y() + L * 0.35)
        up, down = _at(top.x(), top.y(), L * 0.62, ang - 0.20), _at(top.x(), top.y(), L * 0.5, ang + 0.14)
        up.setY(up.y() - L * 0.12)
        trunk.moveTo(top)
        trunk.quadTo(up, end)
        trunk.quadTo(down, top)
    p.fillPath(trunk, col)


def _palms(p, w, h, t, beat, s, r):
    hor = h * 0.66
    g = QLinearGradient(0, 0, 0, hor)                            # 노을 하늘
    g.setColorAt(0, _c(s.b, 0.0))
    g.setColorAt(1, _c(s.a, 0.32))
    p.fillRect(QRectF(0, 0, w, hor), g)
    R, cx = h * (0.26 + 0.02 * beat), w * (0.5 + 0.12 * (r[0] - 0.5))
    cy = hor - R * 0.35
    sun, cut, sky = QPainterPath(), QPainterPath(), QPainterPath()
    sun.addEllipse(QPointF(cx, cy), R, R)
    gap = R * 0.15
    for k in range(8):                                           # 아래쪽 가로줄이 위로 올라감
        yy = cy + R * 0.02 + k * gap - (t * R * 0.05) % gap
        cut.addRect(QRectF(cx - R, yy, 2 * R, gap * (0.12 + 0.07 * k)))
    sky.addRect(QRectF(0, 0, w, hor))
    sg = QLinearGradient(0, cy - R, 0, cy + R)
    sg.setColorAt(0, _c(s.b, 0.85))
    sg.setColorAt(1, _c(s.a, 0.85))
    p.fillPath(sun.subtracted(cut).intersected(sky), sg)
    p.fillRect(QRectF(0, hor, w, h - hor), _c(QColor(0, 0, 0), 0.28))
    p.setPen(QPen(_c(s.a, 0.45), max(1.0, h * 0.0025)))           # 바닥 격자
    for k in range(10):
        f = ((k + t * 0.8) % 10) / 10
        y = hor + (h - hor) * f * f
        p.drawLine(QPointF(0, y), QPointF(w, y))
    for k in range(-8, 9):
        p.drawLine(QPointF(w / 2 + k * w * 0.02, hor), QPointF(w / 2 + k * w * 0.16, h))
    p.setPen(Qt.PenStyle.NoPen)
    dark = _c(QColor(10, 6, 18), 0.88)
    sway = 0.06 * math.sin(t * 0.7)
    _palm(p, w * 0.08, hor + h * 0.02, h * 0.62, 0.5, sway, dark)
    _palm(p, w * 0.17, hor + h * 0.02, h * 0.42, 0.9, sway * 1.3, dark)
    _palm(p, w * 0.91, hor + h * 0.02, h * 0.56, -0.6, -sway, dark)


def _skyline(p, w, h, t, beat, s, r):
    for k in range(2):                                           # 뒤 · 앞 두 겹이 다른 빠르기로 흐름
        n = 12 + 6 * k
        bw = w / n * 1.3
        pos = t * w * (0.006 + 0.010 * k) / bw
        i0, frac = math.floor(pos), pos - math.floor(pos)
        body = _c(mix(s.bg, QColor(0, 0, 0), 0.55), 0.55 + 0.35 * k)
        for j in range(n + 2):
            idx = i0 + j
            z = r[(idx * 7 + k * 31) % 240]
            H = h * ((0.30 + 0.32 * z) if k == 0 else (0.14 + 0.24 * z))
            x, bwi = (j - frac) * bw, bw * (0.78 + 0.18 * r[(idx * 11 + 5) % 240])
            p.fillRect(QRectF(x, h - H, bwi, H), body)
            if k == 1:                                           # 앞 건물 창문
                q = h * 0.022
                for row in range(int(H / (q * 1.8))):
                    for col in range(max(1, int(bwi / (q * 1.6)))):
                        z2 = r[(idx * 13 + row * 5 + col * 3) % 240]
                        if z2 > 0.58 - 0.12 * beat:
                            p.fillRect(QRectF(x + q * 0.4 + col * q * 1.6, h - H + q * 0.6 + row * q * 1.8, q * 0.8, q), _c(s.a if z2 > 0.9 else s.b, 0.75))


def _torn(p, w, h, t, beat, s, r):
    for i in range(5):                                           # 찢어 붙인 종이띠 + 테이프
        a, b, c, d = r[i * 4:i * 4 + 4]
        p.save()
        p.translate(w * (0.1 + 0.8 * a), h * (0.1 + 0.8 * b) + h * 0.01 * math.sin(t * 0.5 + i))
        p.rotate((c - 0.5) * 50 + 3 * math.sin(t * 0.3 + d * 6))
        L, H = w * (0.35 + 0.3 * d), h * (0.08 + 0.07 * c) * (1 + 0.1 * beat)
        path, m = QPainterPath(QPointF(-L / 2, -H / 2)), 18
        for j in range(1, m + 1):
            path.lineTo(QPointF(-L / 2 + L * j / m, -H / 2 + H * 0.14 * (r[(i * 37 + j) % 240] - 0.5)))
        for j in range(m, -1, -1):
            path.lineTo(QPointF(-L / 2 + L * j / m, H / 2 + H * 0.20 * (r[(i * 53 + j * 3) % 240] - 0.5)))
        path.closeSubpath()
        p.fillPath(path, _c(s.a if i % 2 else s.b, 0.5))
        p.rotate(-8)
        p.fillRect(QRectF(-L / 2 - H * 0.25, -H * 0.3, H * 0.75, H * 0.45), _c(QColor(245, 240, 225), 0.35))
        p.restore()


def _spray(p, w, h, t, beat, s, r):
    cyc = 9.0
    for i in range(4):                                           # 뿌리고 흘러내리고 사라짐
        u = (t + i * cyc / 4) / cyc
        n, f = math.floor(u), u - math.floor(u)
        rr = _rnd(n * 31 + i * 7 + 3, 40)
        cx, cy = w * (0.08 + 0.84 * rr[0]), h * (0.10 + 0.5 * rr[1])
        p.setBrush(_c(s.a if (n + i) % 2 else s.b, 0.55 * min(1.0, f * 6) * (1 - max(0.0, (f - 0.8) / 0.2))))
        R = h * (0.05 + 0.05 * rr[2]) * (1 + 0.1 * beat)
        p.drawEllipse(QPointF(cx, cy), R, R)
        for k in range(10):
            q = R * (0.08 + 0.12 * rr[23 + k])
            p.drawEllipse(_at(cx, cy, R * (1.1 + 0.9 * rr[13 + k]), rr[3 + k] * math.tau), q, q)
        for k in range(4):
            x, L = cx + R * (rr[27 + k] - 0.5) * 1.4, h * (0.05 + 0.25 * rr[31 + k]) * min(1.0, f * 1.6)
            p.drawRoundedRect(QRectF(x - R * 0.06, cy, R * 0.12, L + R * 0.5), R * 0.06, R * 0.06)
            p.drawEllipse(QPointF(x, cy + L + R * 0.5), R * 0.09, R * 0.09)


def _along(pts, f):
    """꺾은선 위의 f (0~1) 자리."""
    seg = [math.hypot(b.x() - a.x(), b.y() - a.y()) for a, b in zip(pts, pts[1:])]
    d = f * sum(seg)
    for (a, b), L in zip(zip(pts, pts[1:]), seg):
        if d <= L and L > 0:
            k = d / L
            return QPointF(a.x() + (b.x() - a.x()) * k, a.y() + (b.y() - a.y()) * k)
        d -= L
    return pts[-1]


def _circuit(p, w, h, t, beat, s, r):
    g = h / 18
    for i in range(14):                                          # 가장자리에서 들어오는 회로선 + 지나가는 신호
        a, b, c = r[i * 3:i * 3 + 3]
        left = i % 2 == 0
        x, y, dx = (0.0 if left else w), g * round((0.05 + 0.9 * a) * 18), (1 if left else -1)
        pts = [QPointF(x, y)]
        for k in range(3):
            x += dx * g * (2 + int(5 * r[(i * 11 + k * 3 + 50) % 240]))
            pts.append(QPointF(x, y))
            dy = g * (1 + int(2 * r[(i * 7 + k * 5 + 90) % 240])) * (1 if r[(i * 13 + k + 130) % 240] > 0.5 else -1)
            x, y = x + dx * abs(dy), y + dy
            pts.append(QPointF(x, y))
        col = s.a if i % 3 else s.b
        p.setPen(QPen(_c(col, 0.32), max(1.2, h * 0.003)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolyline(QPolygonF(pts))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_c(col, 0.55))
        p.drawEllipse(pts[-1], g * 0.2, g * 0.2)
        q = g * 0.16 * (1 + 0.8 * beat)
        at = _along(pts, (t * 0.22 * (0.6 + b) + c) % 1.0)
        p.setBrush(_c(s.b if i % 3 else s.a, 0.9))
        p.drawEllipse(at, q, q)


def _pixels(p, w, h, t, beat, s, r):
    q = max(8.0, h / 28)
    cols = int(w / q) + 1
    for i in range(40):                                          # 떨어지는 픽셀 줄 (머리가 밝음)
        a, b, c, d = r[i * 4:i * 4 + 4]
        n = 3 + int(d * 6)
        y0 = int(((c + t * (0.05 + 0.12 * b)) % 1.0) * (h / q + n))
        for k in range(n):
            y = (y0 - k) * q
            if 0 <= y < h:
                p.fillRect(QRectF(int(a * cols) * q, y, q * 0.86, q * 0.86), _c(s.b if k == 0 else s.a, (1 - k / n) * 0.5 * (0.7 + 0.3 * beat)))


def _snow(p, w, h, t, beat, s, r):
    for i in range(70):                                          # 멀고 가까운 눈송이
        a, z, c = r[i * 3:i * 3 + 3]
        y = h * ((a + t * (0.025 + 0.06 * z)) % 1.1 - 0.05)
        x = w * ((c + 0.03 * math.sin(t * (0.5 + z) + a * 20) + t * 0.004) % 1.0)
        q = h * (0.003 + 0.009 * z) * (1 + 0.3 * beat)
        p.setBrush(_c(s.a if i % 4 else s.b, 0.35 + 0.5 * z))
        p.drawEllipse(QPointF(x, y), q, q)
    for i in range(6):                                           # 큰 결정 몇 개
        a, b, c, d, e = r[210 + i * 5:215 + i * 5]
        q = h * (0.025 + 0.03 * d)
        p.save()
        p.translate(w * (0.05 + 0.9 * c) + w * 0.02 * math.sin(t * 0.4 + e * 9), h * ((a + t * 0.02 * (0.6 + b)) % 1.2 - 0.1))
        p.rotate(t * 20 * (1 if b > 0.5 else -1) + e * 60)
        p.setPen(QPen(_c(s.a, 0.55), max(1.2, q * 0.08), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        for _k in range(6):
            p.rotate(60)
            p.drawLine(QPointF(0, 0), QPointF(0, -q))
            p.drawLine(QPointF(0, -q * 0.55), QPointF(q * 0.22, -q * 0.78))
            p.drawLine(QPointF(0, -q * 0.55), QPointF(-q * 0.22, -q * 0.78))
        p.restore()
    p.setPen(Qt.PenStyle.NoPen)


def _sparkle(p, w, h, t, beat, s, r):
    for i in range(26):                                          # 반짝이는 네 갈래 별
        a, b, c, d = r[i * 4:i * 4 + 4]
        tw = max(0.0, math.sin(t * (1.2 + 1.5 * b) + d * 30)) ** 3
        if tw < 0.05:
            continue
        x, y, q = w * a, h * c, h * (0.012 + 0.03 * d) * tw * (1 + 0.4 * beat)
        k = q * 0.18
        p.setBrush(_c(s.a if i % 3 else s.b, 0.85 * tw))
        p.drawPolygon(QPolygonF([QPointF(x, y - q), QPointF(x + k, y - k), QPointF(x + q, y), QPointF(x + k, y + k),
                                 QPointF(x, y + q), QPointF(x - k, y + k), QPointF(x - q, y), QPointF(x - k, y - k)]))


MOTIFS = {"stripes": _stripes, "halftone": _halftone, "shapes": _shapes, "burst": _burst, "grid": _grid, "rings": _rings, "tunnel": _tunnel,
          "bars": _bars, "ink": _ink, "petals": _petals, "ribbon": _ribbon, "stars": _stars, "waves": _waves, "scan": _scan,
          "barcode": _barcode, "bubbles": _bubbles, "confetti": _confetti, "arcs": _arcs, "flames": _flames, "embers": _embers, "sea": _sea,
          "caustic": _caustic, "facets": _facets, "sheen": _sheen, "speed": _speed, "pow": _pow, "blossom": _blossom, "galaxy": _galaxy,
          "warp": _warp, "planets": _planets, "bokeh": _bokeh, "rain": _rain, "palms": _palms, "skyline": _skyline, "torn": _torn,
          "spray": _spray, "circuit": _circuit, "pixels": _pixels, "snow": _snow, "sparkle": _sparkle}
_RND: dict[int, list[float]] = {}


def paint_motif(name: str, p: QPainter, w: float, h: float, t: float, beat: float, s: Scheme, seed: int):
    if seed not in _RND:
        _RND.clear()
        _RND[seed] = _rnd(seed, 240)
    p.setPen(Qt.PenStyle.NoPen)
    MOTIFS[name](p, w, h, t, beat, Scheme(s.bg, s.ink, s.sa, s.sb, s.sa, s.sb), _RND[seed])
    p.setPen(Qt.PenStyle.NoPen)


# ---------------- 색이 바뀔 때 쓸고 지나가는 모양 ----------------
def wipe_path(kind: str, u: float, w: float, h: float) -> QPainterPath:
    """u(0~1) 만큼 새 색이 덮은 자리."""
    e = 1 - (1 - min(1.0, max(0.0, u))) ** 3
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    if kind == "slash":
        x = -h * 0.5 + (w + h) * e
        path.addPolygon(QPolygonF([QPointF(-h, 0), QPointF(x + h * 0.5, 0), QPointF(x - h * 0.5, h), QPointF(-h, h)]))
    elif kind == "bars":
        for i in range(6):
            k = min(1.0, max(0.0, e * 1.6 - i * 0.12))
            path.addRect(QRectF(0 if i % 2 else w * (1 - k), h * i / 6, w * k, h / 6 + 1))
    elif kind == "blinds":
        for i in range(10):
            path.addRect(QRectF(w * i / 10, 0, w / 10 * e + 1, h))
    elif kind == "wave":
        y = h * (1.12 - 1.24 * e)
        path.moveTo(0, h)
        for j in range(25):
            path.lineTo(w * j / 24, y + h * 0.05 * math.sin(j * 0.7 + u * 5))
        path.lineTo(w, h)
    else:                                                        # iris · ink (가장자리가 울퉁불퉁)
        q, rough = math.hypot(w, h) * 0.5 * 1.16 * e, 0.05 if kind == "ink" else 0.0
        path.addPolygon(QPolygonF([_at(w / 2, h / 2, q * (1 + rough * (math.sin(j / 72 * math.tau * 7) + math.sin(j / 72 * math.tau * 13 + 1))),
                                       j / 72 * math.tau) for j in range(72)]))
    path.closeSubpath()
    return path
