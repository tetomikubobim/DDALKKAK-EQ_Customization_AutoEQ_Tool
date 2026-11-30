"""EqualizerAPO 등으로 내보내기."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .filters import Biquad, chain_response_db, chain_sos, preamp_for
from .fr import GRID

# EqualizerAPO 버전에 따라 비ASCII 주석에서 문제가 날 수 있어 내보내는 파일은 ASCII 만 (한글 이름 X)
HEADER = "# DDALKKAK EQ export"


def fmt_num(x: float, nd: int = 1) -> str:
    s = f"{x:.{nd}f}"
    return "0.0" if s in ("-0.0", "-0.00") else s


def _fc_text(f: Biquad) -> str:
    return f"{f.fc:.0f}" if f.fc >= 100 else f"{f.fc:.1f}"


def _written(filters: list[Biquad]) -> list[Biquad]:
    """파일에 실제로 적히는(반올림된) 값의 필터."""
    return [Biquad(f.kind, float(_fc_text(f)), float(fmt_num(f.gain)), float(f"{f.q:.2f}"))
            for f in filters if f.enabled and abs(f.gain) >= 0.05]


def _filter_line(i: int, f: Biquad) -> str:
    return f"Filter {i}: ON {f.kind} Fc {_fc_text(f)} Hz Gain {fmt_num(f.gain)} dB Q {f.q:.2f}"


def equalizer_apo_text(filters: list[Biquad], title: str = "", margin_db: float = 0.0, channels=None) -> str:
    """
    EqualizerAPO / Peace 에서 바로 읽을 수 있는 ParametricEQ 형식.
    channels: 좌우 밸런스 (ChannelEQ L, ChannelEQ R) — Channel: L / R 블록으로 붙임 (깎기만 해서 프리앰프 영향 없음).
    """
    active = [f for f in filters if f.enabled and abs(f.gain) >= 0.05]
    # 프리앰프는 파일에 실제로 적히는(반올림된) 값으로, 10Hz 아래 셸프 꼬리까지 보고 계산
    pre = preamp_for(_written(active), margin_db=margin_db)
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
    """종류·주파수·Q 가 같은 필터는 게인을 더해서 하나로 (취향·개인화에서 같은 필터를 쓰는 경우)."""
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


# ---------- 컨볼루션 (임펄스 응답 WAV) ----------
CONV_RATES = (44100, 48000, 96000, 192000, 384000)
CONV_RECOMMENDED = 48000
_TAPS_48K = 8192            # 48k 기준 시작 길이. 레이트에 비례해 늘림
_TAPS_MAX = 1 << 20
_TAP_ERR_DB = 0.01          # 잘라낸 IR 이 원래 필터와 다른 정도 (dB) 상한


def conv_warnings(filters: list[Biquad], fs: int) -> list[str]:
    """그 레이트에서 제대로 못 만드는 필터 (나이퀴스트 근처라 주파수가 눌림)."""
    lim = fs * 0.49
    return [f"{f.kind} {_fc_text(f)} Hz: {fs} Hz 에서는 {lim:.0f} Hz 로 눌림"
            for f in _written(filters) if f.fc > lim]


def _sos_with_gain(filters: list[Biquad], fs: int, gain_db: float = 0.0) -> np.ndarray:
    s = chain_sos(filters, fs)
    if abs(gain_db) >= 1e-9:
        s = np.vstack([s, [[10 ** (gain_db / 20), 0, 0, 1, 0, 0]]])
    return s


def _run(sos: np.ndarray, n: int) -> np.ndarray:
    from scipy.signal import sosfilt
    x = np.zeros(n)
    x[0] = 1.0
    return sosfilt(sos, x) if len(sos) else x


def _taps_for(chains: list[tuple[np.ndarray, list[Biquad], float]], fs: int) -> int:
    """
    잘라낸 IR 의 응답이 원래 필터와 10Hz~20kHz 에서 _TAP_ERR_DB 안으로 맞을 때까지 두 배씩 늘린 길이.
    (저역 고Q 필터는 울림이 길어서 레이트가 높을수록 탭이 많이 필요)
    """
    n = 1 << int(np.ceil(np.log2(_TAPS_48K * fs / 48000)))
    while n < _TAPS_MAX:
        nfft = 2 * n
        fr = np.fft.rfftfreq(nfft, 1 / fs)
        sel = (fr >= 10) & (fr <= min(20000, 0.45 * fs))
        ok = True
        for sos, flt, gain in chains:
            got = 20 * np.log10(np.abs(np.fft.rfft(_run(sos, n), nfft)[sel]) + 1e-30)
            want = chain_response_db(flt, fr[sel], fs) + gain
            if np.max(np.abs(got - want)) > _TAP_ERR_DB:
                ok = False
                break
        if ok:
            break
        n *= 2
    return n


def impulse_response(filters: list[Biquad], fs: int, channels=None) -> tuple[np.ndarray, float]:
    """
    EqualizerAPO txt 와 같은 소리의 최소 위상 IR. (n, 2) float32 스테레오, 프리앰프 포함.
    필터는 그 레이트에서 바로 계산 (리샘플링 X). 반환: (IR, 적용한 프리앰프 dB)
    """
    main = _written(filters)
    ch = channels or (None, None)
    chains = []
    for c in ch:
        extra = [] if c is None else _written(c.filters)
        pre_c = 0.0 if c is None or abs(c.preamp) < 0.05 else float(fmt_num(c.preamp))
        chains.append((_sos_with_gain(main + extra, fs, pre_c), main + extra, pre_c))
    n = _taps_for(chains, fs)
    irs = [_run(c[0], n) for c in chains]
    # 프리앰프: txt 와 같은 값, 그 레이트에서 실제 피크가 더 높으면 그만큼 더 내림
    peak = max(float(np.max(20 * np.log10(np.abs(np.fft.rfft(h, 4 * n)) + 1e-30))) for h in irs)
    peak -= 0.005                                            # FFT 계산 오차로 0.1dB 더 내려가지 않게
    pre = min(preamp_for(main), -float(np.ceil(peak * 10) / 10) if peak > 0 else 0.0)
    g = 10 ** (pre / 20)
    fade = max(16, n // 64)                                  # 끝을 짧게 페이드 (반 Hann)
    win = np.ones(n)
    win[-fade:] = 0.5 * (1 + np.cos(np.linspace(0, np.pi, fade)))
    out = np.stack([h * g * win for h in irs], axis=1).astype(np.float32)
    return out, pre


def conv_filename(name: str, fs: int) -> str:
    from .profile import safe_filename
    return f"{safe_filename(name)}_{fs}.wav"


def write_convolution_wavs(folder, name: str, filters: list[Biquad], rates, channels=None) -> list[Path]:
    """레이트마다 32bit float 스테레오 WAV 하나씩."""
    import soundfile as sf
    folder = Path(folder)
    paths = []
    for fs in rates:
        ir, _ = impulse_response(filters, int(fs), channels)
        p = folder / conv_filename(name, int(fs))
        sf.write(str(p), ir, int(fs), subtype="FLOAT")
        paths.append(p)
    return paths
