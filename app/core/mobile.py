"""
폰 앱으로 보내는 묶음 (ddalkkak-mobile v1).

폰 앱은 '적용하는 곳'이라 PC 계산(측정·AutoEQ·개인화)은 안 옮기고 결과만 보냄:
- peq: EqualizerAPO txt 와 같은 값 (반올림된 필터 + 프리앰프) → 폰은 DynamicsProcessing 으로 전역 적용
- balance: 좌우 밸런스 대역 값 + 피팅 결과 (폰에서 다시 맞추면 대역 값을 고쳐 쓰고 다시 피팅 → 필터가 쌓이지 않음)
- graph: 보기 전용 곡선 (측정치 · 타겟 · 보정 결과)
- bypass_match_db: 꺼짐 비교 음량 맞춤용 (EQ 를 켠 소리가 원음보다 몇 dB 큰지, 프리앰프 포함)
- convolution: IR WAV (44.1k · 48k) → 폰은 재생 캡처 방식으로 컨볼루션
- 크로스피드·리버브는 안 넣음: 측정과 무관한 고정 필터라 폰 앱에 내장 (앱에서 따로 켬)
형식은 docs/mobile/protocol.md
"""
from __future__ import annotations

from datetime import datetime, timezone
import io
from pathlib import Path

import numpy as np

from .balance import BAL_BANDS, ChannelEQ, _FIT_FC, _FIT_Q, _FIT_SHELF
from .export import _written, fmt_num, impulse_response
from .filters import Biquad, chain_response_db, preamp_for
from .fr import GRID
from . import paths

FORMAT = "ddalkkak-mobile"
FORMAT_VERSION = 1
IR_RATES = (44100, 48000)            # 폰 출력은 거의 48k. 그 밖의 레이트는 폰이 48k IR 을 리샘플링
GRAPH_N = 241                        # 20Hz~20kHz 1/24 옥타브 (폰 화면엔 충분)
GRAPH_F = np.geomspace(20.0, 20000.0, GRAPH_N)


def _flt(f: Biquad) -> dict:
    return {"type": f.kind, "fc": round(float(f.fc), 1), "gain": round(float(f.gain), 2), "q": round(float(f.q), 3)}


def _channel(c: ChannelEQ) -> dict:
    return {"preamp": round(float(c.preamp), 2), "filters": [_flt(f) for f in c.filters]}


def _curve(y) -> list | None:
    if y is None:
        return None
    return [round(float(v), 2) for v in np.interp(np.log(GRAPH_F), np.log(GRID), np.asarray(y, float))]


# ---------- 꺼짐 비교 음량 맞춤 ----------
# 음악 평균 스펙트럼(대략 핑크, 저역 조금 더) 에 K-가중(BS.1770)을 건 파워 합으로 체감 음량을 잼.
# 폰도 같은 식으로 계산 (필터를 고치면 다시 계산). 기준값은 docs/mobile/golden.json
_LM_F = np.geomspace(20.0, 20000.0, 481)


def _k_weight_db(f: np.ndarray) -> np.ndarray:
    from scipy.signal import sosfreqz
    from ..audio.loudness import K_SOS_48K
    _, h = sosfreqz(K_SOS_48K, worN=f, fs=48000)
    return 20 * np.log10(np.abs(h) + 1e-30)


def _music_db(f: np.ndarray) -> np.ndarray:
    """
    음악 평균 스펙트럼 근사 (로그 간격 점마다의 파워, dB = 핑크 노이즈 기준):
    50Hz~1kHz 평평(핑크), 1kHz 위 -3dB/oct, 50Hz 아래 -6dB/oct.
    """
    return -3.0 * np.log2(np.maximum(f / 1000.0, 1.0)) - 6.0 * np.log2(np.maximum(50.0 / f, 1.0))


def loudness_offset_db(filters: list[Biquad], preamp: float, channels=None) -> float:
    """EQ(프리앰프·좌우 포함)를 켠 소리가 원음보다 체감상 몇 dB 큰지 (보통 음수)."""
    base = chain_response_db(filters, _LM_F) + preamp
    return curves_offset_db([base + (c.response_db(_LM_F) if c is not None else 0.0) for c in (channels or (None,))])


def curves_offset_db(curves) -> float:
    """채널마다의 크기 곡선(dB, _LM_F 위)을 거친 소리가 원음보다 체감상 몇 dB 큰지."""
    w = 10 ** ((_k_weight_db(_LM_F) + _music_db(_LM_F)) / 10)
    return float(10 * np.log10(np.mean([np.sum(w * 10 ** (r / 10)) for r in curves]) / np.sum(w)))


# ---------- 묶음 ----------
def build_bundle(name: str, kind: str, target_label: str, filters: list[Biquad], channels=None,
                 balance: dict | None = None, measurement=None, target=None, result=None,
                 rates=IR_RATES, recipe: dict | None = None) -> tuple[dict, dict]:
    """(묶음 JSON, {레이트: IR WAV 바이트}). 크로스피드·리버브는 안 넣음 (폰 앱에 내장, 앱에서 따로 켬).
    recipe: 만드는 법 (recipe_from_state) — 있으면 폰에서 개인화·취향·AutoEQ 를 다시 할 수 있음 (v1.3.1+, 가산적)."""
    import soundfile as sf
    active = [f for f in filters if f.enabled and abs(f.gain) >= 0.05]
    written = _written(active)
    pre = preamp_for(written)                     # equalizer_apo_text 와 같은 값
    pre = float(fmt_num(pre))
    ch = channels if channels and not (channels[0].empty and channels[1].empty) else None
    wavs: dict[int, bytes] = {}
    conv = []
    for fs in rates:
        ir, ir_pre = impulse_response(active, int(fs), ch)
        buf = io.BytesIO()
        sf.write(buf, ir, int(fs), subtype="FLOAT", format="WAV")
        wavs[int(fs)] = buf.getvalue()
        conv.append({"rate": int(fs), "path": f"/v1/ir/{int(fs)}.wav", "preamp": round(ir_pre, 2),
                     "taps": int(ir.shape[0]), "channels": 2})
    bundle = {
        "format": FORMAT,
        "version": FORMAT_VERSION,
        "app_version": paths.APP_VERSION,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "profile": {"name": name, "kind": kind, "target": target_label},
        "peq": {"preamp": pre, "filters": [_flt(f) for f in written]},
        "balance": None if not balance else {
            "bands": {k: round(float(balance[k]), 2) for k, _ in BAL_BANDS if k in balance},
            "band_hz": {k: fc for k, fc in BAL_BANDS},
            "fit": {"fc": list(_FIT_FC), "q": _FIT_Q, "shelf": {"fc": _FIT_SHELF[0], "q": _FIT_SHELF[1]}},
            "L": _channel(ch[0]) if ch else {"preamp": 0.0, "filters": []},
            "R": _channel(ch[1]) if ch else {"preamp": 0.0, "filters": []},
        },
        "graph": {"freq": [round(float(f), 2) for f in GRAPH_F], "measurement": _curve(measurement),
                  "target": _curve(target), "result": _curve(result)},
        "bypass_match_db": round(loudness_offset_db(written, pre, ch), 2),
        "convolution": conv,
    }
    if recipe is not None:
        bundle["recipe"] = recipe
    return bundle, wavs


def _r5(y) -> list:
    return [round(float(v), 5) for v in np.asarray(y, float)]


def _flt_full(f: Biquad) -> dict:
    d = {"type": f.kind, "fc": float(f.fc), "gain": float(f.gain), "q": float(f.q)}
    if not f.enabled:
        d["enabled"] = False
    return d


def recipe_from_state(st) -> dict | None:
    """
    만드는 법 (docs/mobile/protocol.md §3.1): 측정(GRID, 채널별) · 타겟(곡선 포함) · 틸트 · 점 편집 · AutoEQ 설정 ·
    기기 보정 필터 · 취향 · 개인화(값·옮긴 위치·기록) · DF. 폰은 state.py 와 같은 식으로 최종 필터를 다시 계산함.
    측정이나 타겟이 없거나 취향·개인화 필터를 손으로 고쳤으면 None (필터만 보냄).
    """
    if st.target is None or st.base_curve is None:
        return None
    if getattr(st, "rest_manual", None) is not None:
        return None                     # 취향·개인화 필터를 손으로 고침 → 폰이 값에서 다시 계산하면 달라지니 최종 필터만
    chans = list(st.measurement_channels) or ([st.measurement] if st.measurement is not None else [])
    if not chans:
        return None
    t = st.target
    has_fit = st.fit is not None or bool(st.device_fit)
    return {
        "version": 1,
        "target": {"rig": st.rig, "kind": st.kind, "name": t.name, "is_df": bool(t.is_df), "is_moa": bool(t.is_moa),
                   "preset": {"bass": t.preset[0], "treble": t.preset[1], "mid": t.preset[2]}, "curve": _r5(st.base_curve)},
        "measurement": {"channels": [_r5(c) for c in chans], "pick": int(st.meas_pick if st.measurement_channels else -1),
                        "source": st.measurement_source or " · ".join(Path(f).name for f in (st.measurement_files or []))},
        "tilt": float(st.tilt),
        "points": [[float(f), float(g)] for f, g in st.applied_points],
        "autoeq": st.autoeq.to_dict(),
        "device_fit": [_flt_full(f) for f in st.device_fit] if has_fit else None,
        "fit_pref_bass": float(getattr(st, "fit_pref_bass", 0.0)),
        "pref": st.pref.to_dict(),
        "group_result": st.group_result,
        "ear": {"gains": {k: float(v) for k, v in st.ear.gains.items()},
                "fc": {k: float(v) for k, v in st.ear.fc.items()},
                "uncertain": sorted(st.ear_uncertain), "notches": [float(x) for x in st.ear_notches],
                "log": st.ear_log or None, "off": bool(st.ear_off)},
        "df": _r5(st.df_curve) if st.df_curve is not None else None,
    }


def bundle_from_state(st) -> tuple[dict, dict]:
    from .fr import align_to
    if st.fit is not None:
        m = st.fit.measurement_aligned
    else:
        m, tgt = st.measurement, st.device_target()
        if m is not None and tgt is not None:
            m = align_to(m, tgt)
    return build_bundle(st.profile_name, st.kind, st.target_label(), st.all_filters(), st.channel_eq(),
                        st.balance, m, st.personal_target_curve(), st.corrected_curve(), recipe=recipe_from_state(st))
