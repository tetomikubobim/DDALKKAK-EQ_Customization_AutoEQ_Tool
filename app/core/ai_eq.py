"""
AI EQ: 말로 부탁한 취향 조절을 필터 몇 개로. 물어볼 글 만들기 · 답(필터) 읽고 검사하기. 화면은 ui/ai_eq_dialog.py.

AI 는 소리를 못 듣고 곡선(숫자)과 말만 봄 → 측정 보정은 Auto EQ 가, 여기는 취향만.
보내는 것: 기기 이름 · 측정/타겟 곡선 · 지금 걸린 EQ · 부탁한 말. API 없이 다른 AI 채팅에 붙여 넣을 때도 같은 글(export_text).
답은 믿지 않음: 종류 · 개수 · 주파수 · 게인 · Q 를 모두 여기서 검사하고, 합친 크기도 제한함.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field

import numpy as np

from .filters import Biquad, chain_response_db
from .fr import GRID

MAX_FILTERS = 10
GAIN = (-9.0, 6.0)
Q_RANGE = {"PK": (0.3, 6.0), "LSC": (0.4, 1.2), "HSC": (0.4, 1.2)}
FC = (20.0, 20000.0)
MAX_BOOST = 8.0                 # 필터를 다 합친 곡선이 이보다 커지면 전체를 줄임 (dB)
MAX_ANSWER = 200_000
POINTS = (20, 30, 45, 60, 80, 100, 130, 170, 220, 300, 400, 550, 700, 1000, 1400, 1800, 2300, 3000, 3500, 4200, 5000, 6000, 7000, 8000,
          9000, 10000, 11500, 13000, 15000, 17000, 20000)
KINDS = {"PK": "PK", "PEQ": "PK", "PEAK": "PK", "PEAKING": "PK", "BELL": "PK", "LSC": "LSC", "LS": "LSC", "LOWSHELF": "LSC",
         "HSC": "HSC", "HS": "HSC", "HIGHSHELF": "HSC"}

SYSTEM = f"""당신은 헤드폰 · 스피커 음색을 다듬는 이퀄라이저 전문가입니다. 사용자의 취향 부탁을 파라메트릭 EQ 필터로 바꿉니다.

규칙:
- 필터는 1~6개로 적게. 종류는 PK(피크), LSC(로우 셸프), HSC(하이 셸프)만.
- gain 은 {GAIN[0]:g} ~ +{GAIN[1]:g} dB. 보통 ±1 ~ ±4 dB 면 충분하다. 올리기보다 거슬리는 곳을 내리는 쪽을 먼저 생각한다.
- PK 의 q 는 0.4 ~ 4, 셸프의 q 는 0.7 근처.
- 주어진 곡선(기기 · 타겟 · 지금 EQ)을 보고 정한다. 이미 튀어 있는 곳을 더 올리지 않는다.
- 측정 보정은 이미 다른 블록이 맡고 있다. 타겟에 맞추는 보정은 하지 말고 부탁한 취향만 다룬다.
- '지금 AI EQ' 가 있으면 그것을 고친 결과를 통째로 다시 준다 (남길 필터도 모두 다시 적기). 부탁과 상관없는 필터는 그대로 둔다.
- EQ 로 할 수 없는 부탁이면 filters 를 빈 목록으로 두고 summary 에 까닭을 적는다.
- why 와 summary 는 쉬운 한국어로 짧게. 어느 소리가 어떻게 달라지는지 적는다.

JSON 하나만 출력한다. 다른 글은 쓰지 않는다:
{{"summary": "한두 문장", "filters": [{{"type": "PK", "fc": 3000, "gain": 2.0, "q": 1.0, "why": "짧은 까닭"}}]}}"""


@dataclass
class Context:
    device: str = ""                            # 기기(측정) 이름
    measured: np.ndarray | None = None          # GRID 위 측정 (EQ 걸기 전, dB)
    target: np.ndarray | None = None
    target_name: str = ""
    eq: np.ndarray | None = None                # 지금 걸린 EQ 전체 (AI EQ 빼고)
    blocks: list[str] = field(default_factory=list)     # 걸린 블록 이름
    current: list[dict] = field(default_factory=list)   # 지금 AI EQ 필터
    asked: list[str] = field(default_factory=list)      # 지금까지 부탁한 말


@dataclass
class Proposal:
    filters: list[dict] = field(default_factory=list)   # {type, fc, gain, q, why}
    summary: str = ""
    notes: list[str] = field(default_factory=list)      # 검사하면서 고친 것

    def response(self, f=GRID) -> np.ndarray:
        return response(self.filters, f)


def biquads(filters: list[dict]) -> list[Biquad]:
    return [Biquad(f["type"], float(f["fc"]), float(f["gain"]), float(f["q"])) for f in filters]


def response(filters: list[dict], f=GRID) -> np.ndarray:
    return chain_response_db(biquads(filters), f)


def match_db(filters: list[dict]) -> float:
    """이 필터들을 켠 소리가 끈 소리보다 몇 dB 크게 들리는지 (음악 평균 · K-가중)."""
    from .mobile import loudness_offset_db
    return round(float(loudness_offset_db(biquads(filters), 0.0)), 2) if filters else 0.0


def block_match_db(params: dict) -> float:
    """AI EQ 블록(PEQ)을 끄고 비교할 때 대신 걸 음량."""
    return match_db([f for f in params.get("filters") or [] if f.get("on", True) and f.get("type") in Q_RANGE])


# ---------------- 물어볼 글 ----------------
def _at_points(y, zero: bool) -> str:
    y = np.interp(np.log(POINTS), np.log(GRID), np.asarray(y, float))
    if zero:
        y = y - np.interp(np.log(1000), np.log(POINTS), y)
    return ", ".join(f"{f}:{v:+.1f}" for f, v in zip(POINTS, y))


def filter_text(f: dict) -> str:
    return f"{f['type']} {f['fc']:g} Hz, {f['gain']:+.1f} dB, Q {f['q']:g}"


def prompt(ctx: Context, ask: str) -> str:
    out = ["# 듣는 환경", f"기기: {ctx.device or '모름'}"]
    if ctx.blocks:
        out.append("걸려 있는 처리: " + " → ".join(ctx.blocks))
    out += ["", "# 곡선 (주파수Hz:dB)"]
    eq = ctx.eq if ctx.eq is not None else np.zeros_like(GRID)
    if ctx.measured is not None:
        out.append("귀에 들리는 소리 (측정 + 지금 EQ, 1 kHz = 0): " + _at_points(np.asarray(ctx.measured) + eq, True))
        if ctx.target is not None:
            out.append(f"타겟 '{ctx.target_name or '이름 없음'}' (1 kHz = 0): " + _at_points(ctx.target, True))
    else:
        out.append("이 기기의 측정은 없음 — 일반적인 기기로 보고 조심스럽게.")
    out.append("지금 EQ (AI EQ 빼고): " + (_at_points(eq, False) if float(np.max(np.abs(eq))) > 0.05 else "없음"))
    out += ["", "# 지금 AI EQ", *([f"- {filter_text(f)}" for f in ctx.current] or ["없음"])]
    if ctx.asked:
        out += ["", "# 지금까지 한 부탁 (차례대로)", *[f"- {a}" for a in ctx.asked[-8:]]]
    return "\n".join(out + ["", "# 이번 부탁", ask.strip()[:600]])


def export_text(ctx: Context, ask: str) -> str:
    """API 없이 다른 AI 채팅에 통째로 붙여 넣을 글."""
    return SYSTEM + "\n\n---\n\n" + prompt(ctx, ask) + "\n"


# ---------------- 답 읽기 ----------------
_APO = re.compile(r"\bON\s+(PK|PEQ|LSC|LS|HSC|HS)\s+Fc\s+([\d.,]+)\s*(k?)Hz\s+Gain\s+([-+\u2212]?[\d.]+)\s*dB(?:\s+Q\s+([\d.]+))?",
                  re.I)


def _json_answer(text: str) -> dict | None:
    dec = json.JSONDecoder()
    for m in re.finditer(r"[{\[]", text):
        try:
            d = dec.raw_decode(text[m.start():])[0]
        except (ValueError, RecursionError):
            continue
        if isinstance(d, list) and d and all(isinstance(x, dict) and "fc" in x for x in d):
            return {"filters": d}
        if isinstance(d, dict) and isinstance(d.get("filters"), list):
            return d
    return None


def _num(v) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, str):
        m = re.fullmatch(r"\s*([-+]?\d+(?:\.\d+)?)\s*(k?)(?:hz)?(?:\s*db)?\s*", v.replace("\u2212", "-").replace(",", ""), re.I)
        if not m:
            return None
        v = float(m[1]) * (1000 if m[2] else 1)
    try:
        v = float(v)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) else None


def _line(s, n: int) -> str:
    return " ".join(str(s or "").split())[:n]


def parse(text: str) -> Proposal:
    """AI 의 답(JSON, 또는 EqualizerAPO 필터 줄) → 검사한 제안. 못 읽으면 ValueError."""
    text = (text or "")[:MAX_ANSWER]
    d = _json_answer(text)
    if d is None:
        rows = [{"type": m[1], "fc": float(m[2].replace(",", "")) * (1000 if m[3] else 1), "gain": m[4], "q": m[5] or 0.7} for m in _APO.finditer(text)
                if re.fullmatch(r"[\d,]*\d(?:\.\d+)?", m[2])]
        if not rows:
            raise ValueError("답에서 필터를 찾지 못했어요. AI 의 답을 통째로 붙여 넣어 주세요.")
        d = {"filters": rows}
    out = Proposal(summary=_line(d.get("summary"), 400))
    bad, clipped = 0, 0
    for f in d["filters"]:
        kind = KINDS.get(re.sub(r"[^A-Z]", "", str(f.get("type", "PK")).upper())) if isinstance(f, dict) else None
        fc, gain = (_num(f.get("fc")), _num(f.get("gain"))) if kind else (None, None)
        if kind is None or fc is None or gain is None or not 10 <= fc <= 24000:
            bad += 1
            continue
        q = _num(f.get("q"))
        q = q if q is not None and q > 0 else (1.0 if kind == "PK" else 0.7)
        c = {"type": kind, "fc": round(min(FC[1], max(FC[0], fc)), 1), "gain": round(min(GAIN[1], max(GAIN[0], gain)), 1),
             "q": round(min(Q_RANGE[kind][1], max(Q_RANGE[kind][0], q)), 2), "why": _line(f.get("why"), 120)}
        clipped += abs(c["gain"] - gain) > 0.06 or abs(c["q"] - q) > 0.011
        if abs(c["gain"]) >= 0.1:
            out.filters.append(c)
    if bad:
        out.notes.append(f"읽을 수 없는 필터 {bad}개를 뺐어요")
        if not out.filters:
            raise ValueError("답에 쓸 수 있는 필터가 없어요. 다시 물어봐 주세요.")
    if clipped:
        out.notes.append(f"너무 센 필터 {clipped}개를 안전한 범위로 줄였어요")
    if len(out.filters) > MAX_FILTERS:
        out.filters = out.filters[:MAX_FILTERS]
        out.notes.append(f"필터가 너무 많아서 앞의 {MAX_FILTERS}개만 써요")
    out.filters.sort(key=lambda x: x["fc"])
    if out.filters:
        top = float(np.max(out.response()))
        if top > MAX_BOOST:
            for _ in range(60):                           # 겹쳐서 커진 만큼 전체를 줄임
                for f in out.filters:
                    f["gain"] *= 0.93
                if float(np.max(out.response())) <= MAX_BOOST:
                    break
            for f in out.filters:
                f["gain"] = round(f["gain"], 1)
            out.notes.append("겹친 필터가 너무 커서 전체를 줄였어요")
    return out


def propose(ctx: Context, ask: str) -> Proposal:
    """연결한 LLM 에 물어봄. 기다리는 함수 (못 읽는 답이면 한 번 더)."""
    from . import llm
    text = prompt(ctx, ask)
    try:
        return parse(llm.chat(SYSTEM, text, 2500, 0.3, "medium"))
    except ValueError:
        return parse(llm.chat(SYSTEM, text + "\n\n(JSON 하나만 출력하세요.)", 2500, 0.2, "medium"))
