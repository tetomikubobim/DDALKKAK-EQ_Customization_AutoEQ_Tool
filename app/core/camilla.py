"""
CamillaDSP 설정(yml) → EqualizerAPO 문법 (딸깍EQ 엔진이 읽음).

채널 수가 바뀌는 Mixer 는 가상 채널(X<단계>_<번호>)과 Copy 로, Filter 단계는 Channel: + 필터 줄로 옮김.
- Biquad: Peaking · Lowshelf · Highshelf · Lowpass · Highpass · Notch · Bandpass · Allpass (+ FO 1차형) · Free
- BiquadCombo: Butterworth / LinkwitzRiley Highpass·Lowpass
- Conv: Wav (파일 채널 지정) · Values (WAV 로 만들어 둠)
- Delay (ms · samples · mm) · Gain (dB · linear · 반전 · 음소거)
샘플레이트에 묶인 것(Free 바이쿼드·DiffEq)은 설정의 samplerate 기준이라 장치가 다르면 경고.
1차 필터는 식(`...`)으로 써서 장치 샘플레이트에 맞춰 계산됨.
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Converted:
    text: str
    files: list = field(default_factory=list)        # 부르는 IR 파일 (절대 경로, 있는 것)
    generated: dict = field(default_factory=dict)    # 이름 → WAV 바이트 (Values 컨볼루션)
    warnings: list = field(default_factory=list)
    missing: list = field(default_factory=list)


def _num(x) -> str:
    x = float(x)
    if x == int(x) and abs(x) < 1e15:
        return str(int(x))
    return f"{x:.10g}"


def _db(gain, scale) -> float:
    g = float(gain or 0.0)
    if (scale or "dB") == "linear":
        return 20 * math.log10(abs(g)) if g != 0 else -300.0
    return g


def _factor(gain, scale, inverted) -> float:
    g = float(gain if gain is not None else (1.0 if scale == "linear" else 0.0))
    f = abs(g) if scale == "linear" else 10 ** (g / 20)
    if scale == "linear" and g < 0:
        inverted = not inverted
    return -f if inverted else f


def _wav_bytes(values, rate: int) -> bytes:
    data = struct.pack(f"<{len(values)}f", *[float(v) for v in values])
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " +
            struct.pack("<IHHIIHH", 16, 3, 1, rate, rate * 4, 4, 32) + b"data" + struct.pack("<I", len(data)) + data)


def _butter_qs(order: int) -> tuple[list[float], bool]:
    """버터워스 order 의 2차 섹션 Q 들, 1차 섹션이 있는지."""
    qs = []
    if order % 2 == 0:
        for k in range(1, order // 2 + 1):
            qs.append(1 / (2 * math.cos((2 * k - 1) * math.pi / (2 * order))))
        return qs, False
    for k in range(1, (order - 1) // 2 + 1):
        qs.append(1 / (2 * math.cos(k * math.pi / order)))
    return qs, True


def _first_order(kind: str, f: float, gain: float = 0.0) -> str:
    """1차 필터를 장치 샘플레이트로 계산하는 IIR 줄 (식)."""
    k = f"tan(pi*{_num(f)}/sampleRate)"
    if kind == "HP":
        b0, b1, a1 = f"1/(1+{k})", f"-1/(1+{k})", f"({k}-1)/({k}+1)"
    elif kind == "LP":
        b0, b1, a1 = f"{k}/(1+{k})", f"{k}/(1+{k})", f"({k}-1)/({k}+1)"
    elif kind == "AP":
        b0, b1, a1 = f"({k}-1)/({k}+1)", "1", f"({k}-1)/({k}+1)"
    else:                                                   # LS / HS 1차 셸프 (중간점 = f)
        a = 10 ** (gain / 40)                              # sqrt(선형 게인)
        if kind == "LS":
            # H(s) = (s + w*A) / (s + w/A) · 정규화 → 저역 게인 A^2
            b0, b1 = f"(1+{k}*{_num(a)})/(1+{k}/{_num(a)})", f"({k}*{_num(a)}-1)/(1+{k}/{_num(a)})"
            a1 = f"({k}/{_num(a)}-1)/(1+{k}/{_num(a)})"
        else:
            # H(s) = (A*s + w) / (s/A + w)
            b0, b1 = f"({_num(a)}+{k})/(1/{_num(a)}+{k})", f"({k}-{_num(a)})/(1/{_num(a)}+{k})"
            a1 = f"({k}-1/{_num(a)})/(1/{_num(a)}+{k})"
    return f"Filter: ON IIR Order 1 Coefficients `{b0}` `{b1}` 1 `{a1}`"


def _biquad_line(p: dict, fs_cfg, out: Converted, name: str) -> list[str]:
    t = p.get("type")
    f = p.get("freq")

    def width():
        if p.get("q") is not None:
            return f"Q {_num(p['q'])}"
        if p.get("bandwidth") is not None:
            return f"BW Oct {_num(p['bandwidth'])}"
        return None

    if t == "Peaking":
        w = width()
        return [f"Filter: ON PK Fc {_num(f)} Hz Gain {_num(p.get('gain', 0))} dB {w or 'Q 0.7071'}"]
    if t in ("Lowshelf", "Highshelf"):
        ty = "LSC" if t == "Lowshelf" else "HSC"
        if p.get("slope") is not None:
            return [f"Filter: ON {ty} {_num(p['slope'])} dB Fc {_num(f)} Hz Gain {_num(p.get('gain', 0))} dB"]
        q = p.get("q", 0.7071)
        return [f"Filter: ON {ty} Fc {_num(f)} Hz Gain {_num(p.get('gain', 0))} dB Q {_num(q)}"]
    if t in ("Lowpass", "Highpass"):
        return [f"Filter: ON {'LPQ' if t == 'Lowpass' else 'HPQ'} Fc {_num(f)} Hz Q {_num(p.get('q', 0.7071))}"]
    if t == "Notch":
        return [f"Filter: ON NO Fc {_num(f)} Hz {width() or 'Q 30'}"]
    if t == "Bandpass":
        return [f"Filter: ON BP Fc {_num(f)} Hz {width() or 'Q 0.7071'}"]
    if t == "Allpass":
        return [f"Filter: ON AP Fc {_num(f)} Hz {width() or 'Q 0.7071'}"]
    if t in ("LowpassFO", "HighpassFO", "AllpassFO"):
        return [_first_order({"LowpassFO": "LP", "HighpassFO": "HP", "AllpassFO": "AP"}[t], f)]
    if t in ("LowshelfFO", "HighshelfFO"):
        return [_first_order("LS" if t == "LowshelfFO" else "HS", f, float(p.get("gain", 0)))]
    if t == "Free":
        out.warnings.append(f"{name}: Free 바이쿼드는 {fs_cfg} Hz 기준 계수예요 (장치 샘플레이트가 다르면 틀어짐)")
        return [f"Filter: ON IIR Order 2 Coefficients {_num(p['b0'])} {_num(p['b1'])} {_num(p['b2'])} 1 "
                f"{_num(p['a1'])} {_num(p['a2'])}"]
    out.warnings.append(f"{name}: Biquad {t} 는 아직 못 옮겨요 (빠짐)")
    return []


def _combo_lines(p: dict, out: Converted, name: str) -> list[str]:
    t = p.get("type", "")
    f = float(p.get("freq", 1000))
    order = int(p.get("order", 2))
    hp = t.endswith("Highpass")
    if t.startswith("Butterworth"):
        stages = [order]
    elif t.startswith("LinkwitzRiley"):
        if order % 2:
            out.warnings.append(f"{name}: LinkwitzRiley 차수는 짝수여야 해요 ({order})")
            return []
        stages = [order // 2, order // 2]
    else:
        out.warnings.append(f"{name}: BiquadCombo {t} 는 아직 못 옮겨요 (빠짐)")
        return []
    lines = []
    for n in stages:
        qs, first = _butter_qs(n)
        if first:
            lines.append(_first_order("HP" if hp else "LP", f))
        for q in qs:
            lines.append(f"Filter: ON {'HPQ' if hp else 'LPQ'} Fc {_num(f)} Hz Q {_num(round(q, 10))}")
    return lines


def convert(path: Path) -> Converted:
    """CamillaDSP 설정(yml) → EqualizerAPO 글. 못 읽는 내용이면 ValueError."""
    import yaml
    try:
        return _convert(Path(path))
    except (yaml.YAMLError, AttributeError, TypeError, KeyError, ValueError) as e:
        raise ValueError("CamillaDSP 설정이 아니거나 내용이 깨져 있어요") from e


def _convert(path: Path) -> Converted:
    import yaml

    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    out = Converted("")
    devices = cfg.get("devices") or {}
    fs_cfg = devices.get("samplerate") or 48000
    filters = cfg.get("filters") or {}
    mixers = cfg.get("mixers") or {}
    n_in = int(((devices.get("capture") or {}).get("channels")) or 2)
    n_out = int(((devices.get("playback") or {}).get("channels")) or n_in)
    title = cfg.get("title") or path.stem
    lines = [f"# Converted from CamillaDSP: {path.name}" + (f" ({title})" if title else ""),
             f"# CamillaDSP samplerate {fs_cfg} Hz, {n_in} in / {n_out} out. Channel numbers below are device channels."]
    names = [str(i + 1) for i in range(n_in)]                # 지금 CamillaDSP 채널 i 가 있는 엔진 채널 이름
    step_no = 0
    for step in cfg.get("pipeline") or []:
        if step.get("bypassed"):
            continue
        kind = step.get("type")
        step_no += 1
        if kind == "Mixer":
            mname = step.get("name")
            m = mixers.get(mname)
            if m is None:
                out.warnings.append(f"Mixer {mname} 가 없어요")
                continue
            ch_out = int((m.get("channels") or {}).get("out", len(names)))
            new = [f"X{step_no}_{j}" for j in range(ch_out)]
            assigns = {j: [] for j in range(ch_out)}
            for mp in m.get("mapping") or []:
                if mp.get("mute"):
                    continue
                dest = int(mp["dest"])
                for src in mp.get("sources") or []:
                    if src.get("mute"):
                        continue
                    c = int(src["channel"])
                    if c >= len(names):
                        out.warnings.append(f"Mixer {mname}: 입력 채널 {c} 이 없어요")
                        continue
                    fct = _factor(src.get("gain"), src.get("scale"), bool(src.get("inverted")))
                    assigns.setdefault(dest, []).append((fct, names[c]))
            parts = []
            for j in range(ch_out):
                terms = assigns.get(j) or []
                if not terms:
                    parts.append(f"{new[j]}=0.0")
                    continue
                parts.append(new[j] + "=" + "+".join(n if abs(fct - 1) < 1e-12 else f"{fct:.10g}*{n}" for fct, n in terms))
            lines.append(f"# Mixer {mname}")
            lines.append("Copy: " + " ".join(parts))
            names = new
        elif kind == "Filter":
            chans = step.get("channels")
            if chans is None:
                chans = [step.get("channel", 0)]
            chans = [int(c) for c in chans if int(c) < len(names)]
            if not chans:
                continue
            body = []
            for fname in step.get("names") or []:
                flt = filters.get(fname)
                if flt is None:
                    out.warnings.append(f"필터 {fname} 가 없어요")
                    continue
                body += _filter_lines(fname, flt, fs_cfg, path, out, [names[c] for c in chans])
            if body:
                lines.append(f"# Filter step: {', '.join(step.get('names') or [])}")
                lines.append("Channel: " + " ".join(names[c] for c in chans))
                lines += body
        elif kind == "Processor":
            out.warnings.append(f"Processor {step.get('name')} (컴프레서 등)는 아직 못 옮겨요 (빠짐)")
        else:
            out.warnings.append(f"파이프라인 단계 {kind} 는 몰라서 건너뜀")
    lines.append("Channel: all")
    # 마지막 CamillaDSP 채널 → 장치 채널
    final = [f"{j + 1}={n}" for j, n in enumerate(names[:n_out]) if n != str(j + 1)]
    if final:
        lines.append("# To device channels")
        lines.append("Copy: " + " ".join(final))
    out.text = "\n".join(lines) + "\n"
    return out


def _filter_lines(fname: str, flt: dict, fs_cfg, cfg_path: Path, out: Converted, chan_names: list) -> list[str]:
    t = flt.get("type")
    p = flt.get("parameters") or {}
    if t == "Biquad":
        return _biquad_line(p, fs_cfg, out, fname)
    if t == "BiquadCombo":
        return _combo_lines(p, out, fname)
    if t == "Gain":
        if p.get("mute"):
            return ["Copy: " + " ".join(f"{n}=0.0" for n in chan_names)]
        res = []
        db = _db(p.get("gain", 0), p.get("scale"))
        if p.get("scale") == "linear" and float(p.get("gain", 1)) < 0:
            res.append("Copy: " + " ".join(f"{n}=-1*{n}" for n in chan_names))
        if abs(db) > 1e-9:
            res.append(f"Preamp: {_num(round(db, 6))} dB")
        if p.get("inverted"):
            res.append("Copy: " + " ".join(f"{n}=-1*{n}" for n in chan_names))
        return res
    if t == "Delay":
        d = float(p.get("delay", 0))
        unit = p.get("unit", "ms")
        if unit == "mm":
            d, unit = d / 343.0, "ms"                         # 음속 343 m/s
        if d <= 0:
            return []
        if p.get("subsample"):
            out.warnings.append(f"{fname}: 소수 샘플 지연은 가장 가까운 샘플로 반올림돼요")
        return [f"Delay: {_num(round(d, 6))} {'samples' if unit == 'samples' else 'ms'}"]
    if t == "Conv":
        ct = p.get("type")
        if ct == "Wav":
            fn = Path(str(p.get("filename", "")))
            cand = [fn if fn.is_absolute() else cfg_path.parent / fn, cfg_path.parent / fn.name]
            found = next((c for c in cand if c.is_file()), None)
            if found is None:
                out.missing.append(str(fn))
                out.warnings.append(f"{fname}: IR 파일 {fn.name} 을 못 찾았어요 (yml 옆에 두면 찾아요)")
                return []
            out.files.append(str(found))
            ch = int(p.get("channel") or 0)
            path_text = f'"{found}"' if " " in str(found) else str(found)
            return [f"MultiConvolution: {n}={ch} {path_text}" for n in chan_names]
        if ct == "Values":
            name = f"{fname}_values.wav"
            out.generated[name] = _wav_bytes(p.get("values") or [0.0], int(fs_cfg))
            return [f"Convolution: {name}"]
        out.warnings.append(f"{fname}: Conv {ct} 는 아직 못 옮겨요 (빠짐)")
        return []
    if t == "DiffEq":
        a = [float(v) for v in p.get("a") or [1.0]]
        b = [float(v) for v in p.get("b") or [1.0]]
        n = max(len(a), len(b))
        a += [0.0] * (n - len(a))
        b += [0.0] * (n - len(b))
        out.warnings.append(f"{fname}: DiffEq 는 {fs_cfg} Hz 기준 계수예요")
        return [f"Filter: ON IIR Order {n - 1} Coefficients " + " ".join(_num(v) for v in b + a)]
    out.warnings.append(f"{fname}: {t} 필터는 아직 못 옮겨요 (빠짐)")
    return []
