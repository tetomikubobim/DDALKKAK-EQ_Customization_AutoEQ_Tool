"""EqualizerAPO 등으로 내보내기."""
from __future__ import annotations

import numpy as np

from .filters import Biquad, chain_response_db, preamp_for
from .fr import GRID

# EqualizerAPO 버전에 따라 비ASCII 주석에서 문제가 날 수 있어 내보내는 파일은 ASCII 만 (한글 이름 X)
HEADER = "# DDALKKAK EQ export"


def fmt_num(x: float, nd: int = 1) -> str:
    s = f"{x:.{nd}f}"
    return "0.0" if s in ("-0.0", "-0.00") else s


def _fc_text(f: Biquad) -> str:
    return f"{f.fc:.0f}" if f.fc >= 100 else f"{f.fc:.1f}"


def _filter_line(i: int, f: Biquad) -> str:
    return f"Filter {i}: ON {f.kind} Fc {_fc_text(f)} Hz Gain {fmt_num(f.gain)} dB Q {f.q:.2f}"


def equalizer_apo_text(filters: list[Biquad], title: str = "", margin_db: float = 0.0, channels=None) -> str:
    """
    EqualizerAPO / Peace 에서 바로 읽을 수 있는 ParametricEQ 형식.
    channels: 좌우 밸런스 (ChannelEQ L, ChannelEQ R) — Channel: L / R 블록으로 붙임 (깎기만 해서 프리앰프 영향 없음).
    """
    active = [f for f in filters if f.enabled and abs(f.gain) >= 0.05]
    # 프리앰프는 파일에 실제로 적히는(반올림된) 값으로, 10Hz 아래 셸프 꼬리까지 보고 계산
    written = [Biquad(f.kind, float(_fc_text(f)), float(fmt_num(f.gain)), float(f"{f.q:.2f}")) for f in active]
    pre = preamp_for(written, margin_db=margin_db)
    lines = []
    lines.append(HEADER)
    safe = "".join(ch for ch in (title or "") if 32 <= ord(ch) < 127).strip()
    if safe:
        lines.append(f"# {safe}")
    lines.append(f"Preamp: {fmt_num(pre)} dB")
    for i, f in enumerate(active, 1):
        lines.append(_filter_line(i, f))
    if channels:
        n = len(active)
        lines.append("# L/R balance")
        for name, ch in zip(("L", "R"), channels):
            if ch.empty:
                continue
            lines.append(f"Channel: {name}")
            if abs(ch.preamp) >= 0.05:
                lines.append(f"Preamp: {fmt_num(ch.preamp)} dB")
            for f in ch.filters:
                n += 1
                lines.append(_filter_line(n, f))
        lines.append("Channel: all")
    return "\n".join(lines) + "\n"


def graphic_eq_text(filters: list[Biquad], n_points: int = 127, has_balance: bool = False) -> str:
    """'GraphicEQ: 20 -3.1; 21 -3.0; ...' 형식. 최대값이 0dB 이 되도록 내림. 좌우 따로는 못 담음."""
    f = np.geomspace(20, 20000, n_points)
    r = chain_response_db(filters, f)
    r -= max(0.0, float(r.max()))
    parts = [f"{int(round(x))} {fmt_num(y)}" for x, y in zip(f, r)]
    note = "# L/R balance not included (GraphicEQ is the same for both channels)\n" if has_balance else ""
    return HEADER + "\n" + note + "GraphicEQ: " + "; ".join(parts) + "\n"


def merge_same(filters: list[Biquad]) -> list[Biquad]:
    """종류·주파수·Q 가 같은 필터는 게인을 더해서 하나로 (예: 고음 되돌림 + 초고역 = HSC 12kHz 하나)."""
    out: list[Biquad] = []
    for f in filters:
        if not f.enabled:
            continue
        same = next((g for g in out if g.kind == f.kind and abs(g.fc - f.fc) < 1e-6 and abs(g.q - f.q) < 1e-6), None)
        if same is None:
            out.append(Biquad(f.kind, f.fc, f.gain, f.q, f.label, f.enabled))
        else:
            same.gain = round(same.gain + f.gain, 2)
            same.label = f"{same.label} + {f.label}"
    return out


def final_filters(device_fit: list[Biquad], pref_filters: list[Biquad],
                  ear_filters: list[Biquad]) -> list[Biquad]:
    """최종 필터 순서: 기기 보정 → 취향 → 개인화. 취향·개인화 중 같은 필터는 하나로 합침."""
    dev = [f for f in device_fit if f.enabled and abs(f.gain) >= 0.05]
    rest = [f for f in merge_same(pref_filters + ear_filters) if abs(f.gain) >= 0.05]
    return dev + rest


def total_response(filters: list[Biquad]) -> np.ndarray:
    return chain_response_db(filters, GRID)
