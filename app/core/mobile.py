"""
폰 앱으로 보내는 묶음 (ddalkkak-mobile v1).

폰 앱은 '적용하는 곳'이라 PC 계산(측정·AutoEQ·개인화)은 안 옮기고 결과만 보냄:
- peq: EqualizerAPO txt 와 같은 값 (반올림된 필터 + 프리앰프) → 폰은 DynamicsProcessing 으로 전역 적용
- balance: 좌우 밸런스 대역 값 + 피팅 결과 (폰에서 다시 맞추면 대역 값을 고쳐 쓰고 다시 피팅 → 필터가 쌓이지 않음)
- graph: 보기 전용 곡선 (측정치 · 타겟 · 보정 결과)
- bypass_match_db: 꺼짐 비교 음량 맞춤용 (EQ 를 켠 소리가 원음보다 몇 dB 큰지, 프리앰프 포함)
- convolution: IR WAV (44.1k · 48k) → 폰은 재생 캡처 방식으로 컨볼루션
- spatial (켰을 때만): HRTF 크로스피드 IIR (좌우 섞기: center → ipsi + 지연된 contra) + 4채널 IR(크로스피드·리버브·EQ 다 포함)
  + 리버브 전용 FIR (48k, 입력 L·R 마다 스테레오 WAV) — 폰이 IIR 크로스피드 출력에 더함 (PEQ 는 폰이 따로)
  예전 폰 앱은 모르는 키라 무시하고 2채널 IR·PEQ 를 그대로 씀
형식은 docs/mobile/protocol.md
"""
from __future__ import annotations

from datetime import datetime, timezone
import io

import numpy as np

from .balance import BAL_BANDS, ChannelEQ, _FIT_FC, _FIT_Q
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
    w = 10 ** ((_k_weight_db(_LM_F) + _music_db(_LM_F)) / 10)
    base = chain_response_db(filters, _LM_F) + preamp
    outs = []
    for c in (channels or (None,)):
        r = base + (c.response_db(_LM_F) if c is not None else 0.0)
        outs.append(np.sum(w * 10 ** (r / 10)))
    return float(10 * np.log10(np.mean(outs) / np.sum(w)))


# ---------- 묶음 ----------
def build_bundle(name: str, kind: str, target_label: str, filters: list[Biquad], channels=None,
                 balance: dict | None = None, measurement=None, target=None, result=None,
                 rates=IR_RATES, spatial=None, room=False, room_amount: float | None = None) -> tuple[dict, dict]:
    """(묶음 JSON, {레이트 또는 "spatial/레이트": IR WAV 바이트})."""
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
            "fit": {"fc": list(_FIT_FC), "q": _FIT_Q},
            "L": _channel(ch[0]) if ch else {"preamp": 0.0, "filters": []},
            "R": _channel(ch[1]) if ch else {"preamp": 0.0, "filters": []},
        },
        "graph": {"freq": [round(float(f), 2) for f in GRAPH_F], "measurement": _curve(measurement),
                  "target": _curve(target), "result": _curve(result)},
        "bypass_match_db": round(loudness_offset_db(written, pre, ch), 2),
        "convolution": conv,
    }
    if spatial is not None:
        from .export import true_stereo_ir
        sp_conv = []
        for fs in rates:
            ir, ir_pre = true_stereo_ir(active, int(fs), ch, spatial, room)
            buf = io.BytesIO()
            sf.write(buf, ir, int(fs), subtype="FLOAT", format="WAV")
            wavs[f"spatial/{int(fs)}"] = buf.getvalue()
            sp_conv.append({"rate": int(fs), "path": f"/v1/ir/spatial/{int(fs)}.wav", "preamp": round(ir_pre, 2),
                            "taps": int(ir.shape[0]), "channels": 4, "order": ["LL", "LR", "RL", "RR"]})
        from .spatial import (ROOM_DRR_DB, ROOM_DRR_SPAN_DB, eq_preamp_db, headroom_db, reverb_paths, room_ir,
                              room_amount as room_amount_of)
        d = spatial.to_dict()
        # 폰 IIR 경로: 크로스피드 → PEQ → 좌우. 크로스피드가 더할 수 있는 만큼 PEQ 프리앰프를 더 내림
        d["preamp"] = float(fmt_num(eq_preamp_db(written, spatial, rates=(48000,))))
        d["room"] = bool(room)
        d["convolution"] = sp_conv
        amount = room_amount if room_amount is not None else (room if room not in (False, True) else True)
        rv = reverb_paths(spatial, 48000, amount).astype(np.float32)
        for s, side in ((0, "L"), (1, "R")):
            buf = io.BytesIO()
            sf.write(buf, rv[:, s, :], 48000, subtype="FLOAT", format="WAV")
            wavs[f"reverb/48000_{side}"] = buf.getvalue()
        hr = headroom_db(spatial, amount)
        # 폰에서 양 조절: 100% 방 IR(직접음 제외, [시간, 스피커, 귀])만 보내고 폰이 양·음색 맞춤을 계산 (reverb_paths 와 같은 식)
        rir = room_ir(48000, 7, ROOM_DRR_DB).astype(np.float32)
        for s, side in ((0, "L"), (1, "R")):
            buf = io.BytesIO()
            sf.write(buf, rir[:, s, :], 48000, subtype="FLOAT", format="WAV")
            wavs[f"room/48000_{side}"] = buf.getvalue()
        d["reverb"] = {"rate": 48000, "taps": int(rv.shape[0]), "headroom_db": round(hr, 2),
                       "preamp": float(fmt_num(eq_preamp_db(written, spatial, room=amount, rates=(48000,)))),
                       "from_L": "/v1/ir/reverb/48000_L.wav", "from_R": "/v1/ir/reverb/48000_R.wav",
                       "amount": room_amount_of(amount),
                       "room": {"rate": 48000, "taps": int(rir.shape[0]), "drr_db": ROOM_DRR_DB,
                                "drr_span_db": ROOM_DRR_SPAN_DB,
                                "from_L": "/v1/ir/room/48000_L.wav", "from_R": "/v1/ir/room/48000_R.wav"},
                       "headroom_table": [[a, round(headroom_db(spatial, a if a else False), 2)]
                                          for a in range(0, 101, 10)]}
        bundle["spatial"] = d
    return bundle, wavs


def bundle_from_state(st) -> tuple[dict, dict]:
    from .fr import align_to
    if st.fit is not None:
        m = st.fit.measurement_aligned
    else:
        m, tgt = st.measurement, st.device_target()
        if m is not None and tgt is not None:
            m = align_to(m, tgt)
    return build_bundle(st.profile_name, st.kind, st.target_label(), st.all_filters(), st.channel_eq(),
                        st.balance, m, st.personal_target_curve(), st.corrected_curve(),
                        spatial=st.spatial_model(), room=st.spatial_room_arg(), room_amount=st.spatial_room_amount)
