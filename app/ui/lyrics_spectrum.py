"""
키네틱 무대에서 가사가 없는 곡에 보여 주는 스펙트럼. 값은 엔진의 레벨 미터에 딸려 오는 대역별 크기 (engine/apo/Spectrum.h).
모양 일곱 가지를 테마마다 골라 번갈아 씀 (색은 lyrics_motion 의 Scheme).
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen

N = 48                          # 대역 수 (40 Hz ~ 16 kHz, 로그 간격)
RANGE_DB = 34.0                 # 가장 큰 대역에서 이만큼 아래까지 보임
TILT_DB = 8.6 * 2.0 / N         # 한 칸마다 더하는 값 (음악은 높은 소리가 작아서, 옥타브마다 약 2 dB)
FLOOR_DB = -58.0                # 이보다 작은 소리는 키워 보이지 않음
PERIOD_S = 14.0                 # 이만큼마다 색 · 모양이 바뀜


class Spectrum:
    """대역 크기 → 막대 높이 0~1 (볼륨이 작아도 화면은 채우게 천천히 맞춤). push 는 초당 30번, step 은 그릴 때마다."""

    def __init__(self):
        self.want = [0.0] * N
        self.v = [0.0] * N
        self.cap = [0.0] * N                                 # 천천히 떨어지는 꼭대기
        self._fall = [0.0] * N
        self.top = FLOOR_DB
        self.alive = False

    def push(self, bands):
        self.alive = bool(bands) and len(bands) == N and max(bands) > 1e-5
        if not self.alive:
            self.want = [0.0] * N
            return
        db = [20 * math.log10(max(x, 1e-7)) + TILT_DB * i for i, x in enumerate(bands)]
        m = max(db)
        self.top = max(FLOOR_DB, self.top + (m - self.top) * 0.5 if m > self.top else self.top - min(0.05, self.top - m))
        self.want = [min(1.0, max(0.0, (x - self.top) / RANGE_DB + 1)) ** 1.4 for x in db]

    def step(self, dt: float):
        up, down = 1 - math.exp(-dt / 0.025), 1 - math.exp(-dt / 0.13)
        for i, w in enumerate(self.want):
            x = self.v[i] + (w - self.v[i]) * (up if w > self.v[i] else down)
            self.v[i] = x if x > 1e-4 else 0.0
            if x >= self.cap[i]:
                self.cap[i], self._fall[i] = x, 0.0
            else:
                self._fall[i] += dt * 1.1
                self.cap[i] = max(x, self.cap[i] - self._fall[i] * dt)

    def moving(self) -> bool:
        return self.alive or max(self.cap) > 0.003


def _a(c: QColor, k: float) -> QColor:
    c = QColor(c)
    c.setAlphaF(k)
    return c


def _pairs(v, n):
    """v 를 n 칸으로 줄임 (칸마다 큰 값)."""
    return [max(v[i * len(v) // n:(i + 1) * len(v) // n]) for i in range(n)]


def _bars(p, s, w, h, t, beat, sc):
    gap, base, top = w * 0.94 / N, h * 0.985, h * 0.44
    for i, (v, c) in enumerate(zip(s.v, s.cap)):
        x, q = w * 0.03 + gap * (i + 0.12), h * 0.008 + top * v
        p.fillRect(QRectF(x, base - q, gap * 0.76, q), sc.a if i % 2 else sc.b)
        p.fillRect(QRectF(x, base - h * 0.022 - top * c, gap * 0.76, h * 0.009), sc.ink)


def _mirror(p, s, w, h, t, beat, sc):
    """가운데가 낮은 소리, 양옆으로 높은 소리. 아래는 물에 비친 것처럼."""
    n, mid, gap = N - 6, h * 0.79, w * 0.94 / (2 * (N - 6))
    for i in range(n):
        q = h * 0.006 + h * 0.30 * s.v[i]
        for x in (w / 2 + gap * (i + 0.15), w / 2 - gap * (i + 0.85)):
            p.setBrush(sc.a)
            p.drawRoundedRect(QRectF(x, mid - q, gap * 0.7, q), gap * 0.3, gap * 0.3)
            p.setBrush(_a(sc.b, 0.55))
            p.drawRoundedRect(QRectF(x, mid + h * 0.008, gap * 0.7, q * 0.5), gap * 0.3, gap * 0.3)


def _pulse(p, s, w, h, t, beat, sc):
    """가운데 줄에서 위아래로 자라는 둥근 막대."""
    n, mid = 40, h * 0.745
    gap = w * 0.88 / n
    for k in range(n):
        i = abs(2 * k - n + 1) * (N - 4) // (2 * n) * 2 % N       # 가운데가 낮은 소리
        q = h * 0.21 * s.v[i] + gap * 0.05
        p.setPen(QPen((sc.ink, sc.a, sc.ink, sc.b)[k % 4], gap * 0.46, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        x = w * 0.06 + gap * (k + 0.5)
        p.drawLine(QPointF(x, mid - q), QPointF(x, mid + q))
    p.setPen(Qt.PenStyle.NoPen)


def _curve(pts) -> QPainterPath:
    path = QPainterPath(pts[0])
    for a, b in zip(pts[1:], pts[2:]):
        path.quadTo(a, (a + b) / 2)
    path.lineTo(pts[-1])
    return path


def _wave(p, s, w, h, t, beat, sc):
    v = _pairs(s.v, 24)
    for k, (c, alpha, high) in enumerate(((sc.b, 0.40, 1.0), (sc.a, 0.55, 0.78), (sc.ink, 0.0, 0.56))):
        pts = [QPointF(w * (j - 1) / 23, h * (0.95 - 0.03 * k) - h * 0.46 * high * v[min(23, max(0, j - 1 + (k - 1) * (j % 2)))]
                       - h * 0.012 * math.sin(t * (1.3 + 0.4 * k) + j * 0.9 + k * 2)) for j in range(26)]
        path = _curve(pts)
        if alpha:
            fill = QPainterPath(path)
            fill.lineTo(w * 1.1, h)
            fill.lineTo(-w * 0.1, h)
            g = QLinearGradient(0, h * 0.5, 0, h)
            g.setColorAt(0, _a(c, alpha))
            g.setColorAt(1, _a(c, alpha * 0.35))
            p.fillPath(fill, g)
        p.strokePath(path, QPen(c, max(1.5, h * 0.006)))


def _led(p, s, w, h, t, beat, sc):
    """네모 칸이 쌓이는 옛 오디오 화면."""
    n, rows = 24, 14
    gap, cell = w * 0.92 / n, h * 0.43 / rows
    caps = _pairs(s.cap, n)
    for i, v in enumerate(_pairs(s.v, n)):
        x, lit, c = w * 0.04 + gap * (i + 0.08), round(v * rows), min(rows - 1, round(caps[i] * rows))
        for j in range(rows):
            on = j < lit
            col = sc.ink if j == c and c else (sc.b if j >= rows - 4 else sc.a) if on else _a(sc.ink, 0.07)
            p.fillRect(QRectF(x, h * 0.97 - cell * (j + 1), gap * 0.84, cell * 0.72), col)


def _dots(p, s, w, h, t, beat, sc):
    n = 18
    gap = w * 0.94 / n
    for i, v in enumerate(_pairs(s.v, n)):
        q = min(gap * 0.62, h * 0.11) * (0.16 + 0.84 * v)
        at = QPointF(w * 0.03 + gap * (i + 0.5), h * 0.80 - h * 0.20 * v + h * 0.012 * math.sin(t * 2 + i))
        p.setBrush(_a((sc.a, sc.b)[i % 2], 0.92))
        p.drawEllipse(at, q, q)
        p.setBrush(_a(QColor(255, 255, 255), 0.55))
        p.drawEllipse(at - QPointF(q * 0.35, q * 0.38), q * 0.2, q * 0.16)


def ring_r(h: float, beat: float) -> float:
    return h * (0.285 + 0.018 * beat)


def _ring(p, s, w, h, t, beat, sc):
    """둥글게: 아래가 낮은 소리, 양쪽으로 올라가며 높은 소리. 안에는 곡명."""
    n, q, turn = N - 4, ring_r(h, beat), 0.12 * math.sin(t * 0.25)
    c = QPointF(w / 2, h * 0.49)
    p.setBrush(_a(sc.bg, 0.88))
    p.drawEllipse(c, q, q)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(_a(sc.ink, 0.35), max(1.0, h * 0.003)))
    p.drawEllipse(c, q, q)
    for i in range(n):
        for side in (1, -1):
            ang = math.pi / 2 + side * math.pi * (i + 0.5) / n + turn
            d, a = QPointF(math.cos(ang), math.sin(ang)), q + h * 0.014
            p.setPen(QPen(sc.a if i % 2 else sc.b, math.pi * q / n * 0.58, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(c + d * a, c + d * (a + h * 0.002 + h * 0.19 * s.v[i]))
    p.setPen(Qt.PenStyle.NoPen)


STYLES = {"bars": _bars, "mirror": _mirror, "pulse": _pulse, "wave": _wave, "led": _led, "dots": _dots, "ring": _ring}
THEMES = {"poster": ("bars", "ring", "pulse"), "neon": ("ring", "mirror", "wave"), "paper": ("pulse", "wave", "ring"), "night": ("wave", "ring", "mirror"),
          "glitch": ("led", "bars", "mirror"), "bubble": ("dots", "ring", "wave"), "retro": ("led", "ring", "bars"), "mono": ("pulse", "bars", "ring"),
          "fire": ("bars", "pulse", "ring"), "water": ("wave", "dots", "mirror"), "holo": ("ring", "wave", "led"), "comic": ("bars", "dots", "led"),
          "sakura": ("wave", "pulse", "ring"), "space": ("ring", "mirror", "dots"), "rain": ("wave", "dots", "pulse"), "synth": ("mirror", "ring", "bars"),
          "grunge": ("bars", "led", "pulse"), "circuit": ("led", "mirror", "bars"), "snow": ("dots", "wave", "ring")}


def style_at(theme: str, b: int, seed: int) -> str:
    x = THEMES[theme]
    return x[(b + seed) % len(x)]


def title_rect(style: str, w: float, h: float) -> QRectF:
    """곡명이 들어갈 자리 (글자는 이 안의 폭 86 % · 높이 62 %)."""
    if style == "ring":
        q = h * 0.56
        return QRectF((w - q) / 2, h * 0.45 - h * 0.22, q, h * 0.44)
    return QRectF(w * 0.08, h * 0.03, w * 0.84, h * 0.40)


def paint(name: str, p: QPainter, s: Spectrum, w: float, h: float, t: float, beat: float, sc):
    p.setPen(Qt.PenStyle.NoPen)
    STYLES[name](p, s, w, h, t, beat, sc)
    p.setPen(Qt.PenStyle.NoPen)
