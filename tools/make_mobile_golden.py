"""
폰 앱이 PC 와 같은 계산을 하는지 확인할 기준값 → docs/mobile/golden.json
(필터 응답 · 프리앰프 · 꺼짐 비교 음량 · 좌우 밸런스 차이 곡선·피팅). 실행: python tools/make_mobile_golden.py
폰 앱 단위 테스트가 이 파일을 읽어 같은 입력으로 계산하고 허용 오차 안인지 봄.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.balance import _F, balance_channels, diff_curve  # noqa: E402
from app.core.filters import Biquad, PREAMP_GRID, chain_response_db, preamp_for  # noqa: E402
from app.core.mobile import _LM_F, _k_weight_db, _music_db, loudness_offset_db  # noqa: E402

FREQS = [20, 31.5, 50, 100, 200, 500, 1000, 2000, 3000, 5000, 8000, 10000, 12500, 16000, 20000]

CHAINS = [
    [Biquad("PK", 1000, 6, 1.0)],
    [Biquad("LSC", 105, 4.5, 0.7)],
    [Biquad("HSC", 10000, -3, 0.7)],
    [Biquad("LSC", 105, 4, 0.7), Biquad("PK", 3000, -3, 1.4), Biquad("PK", 8000, 2.5, 2.5), Biquad("HSC", 12000, 2, 0.7)],
    [Biquad("PK", 22000, 3, 1.0)],                    # 나이퀴스트 근처: fc 는 fs*0.49 로 눌림
]

BALANCES = [
    {"1k": 1.0},
    {"1k": 0.5, "2k": 1, "3k": -2, "4k": 2, "6k": -1, "8k": 1},
    {"1k": 1, "3k": -3, "8k": 1, "10k": -2},
]


def flt(f: Biquad) -> dict:
    return {"type": f.kind, "fc": f.fc, "gain": f.gain, "q": f.q}


def spatial_golden() -> dict:
    """가상 스피커 IIR: 모델 + 정해진 입력(왼쪽 임펄스 · 오른쪽 반 크기 임펄스 3샘플 뒤)의 처음 64샘플 출력."""
    from app.core.spatial import default_model
    m = default_model()
    x = np.zeros((64, 2))
    x[0, 0] = 1.0
    x[3, 1] = 0.5
    y = m.process(x, 48000)
    # 머리 크기 맞춤 모델 하나 (폰이 내장 heads 에서 같은 모델을 골라 같은 소리를 내는지)
    from app.core.spatial import head_model
    hm = head_model(*HEAD_GOLDEN)
    yh = hm.process(x, 48000)
    return {"model": m.to_dict(), "fs": 48000, "delay_samples": m.delay_samples(48000),
            "input": {"L": [[0, 1.0]], "R": [[3, 0.5]]}, "n": 64,
            "out_L": [round(float(v), 7) for v in y[:, 0]], "out_R": [round(float(v), 7) for v in y[:, 1]],
            "head": {"width": HEAD_GOLDEN[0], "shadow": HEAD_GOLDEN[1], "delay_samples": hm.delay_samples(48000),
                     "out_L": [round(float(v), 7) for v in yh[:, 0]], "out_R": [round(float(v), 7) for v in yh[:, 1]]}}


HEAD_GOLDEN = (2, -1)


REVERB_AMOUNT = 30


def reverb_golden() -> dict:
    """리버브 양 조절: 100% 방 IR(golden_room_*.wav)로 폰이 계산한 4경로 FIR 이 PC reverb_paths(양 30%)와 같은지.
    wav 는 [시간, 출력 L/R] 스테레오, 입력(스피커) L/R 마다 한 파일."""
    import soundfile as sf
    from app.core.spatial import (ROOM_AMOUNT_DEFAULT, ROOM_DRR_DB, ROOM_DRR_SPAN_DB, default_model, headroom_db,
                                  reverb_paths, room_ir)
    m = default_model()
    room = room_ir(48000, 7, ROOM_DRR_DB)
    rv = reverb_paths(m, 48000, REVERB_AMOUNT)
    d = ROOT / "docs" / "mobile"
    for s, side in ((0, "L"), (1, "R")):
        sf.write(d / f"golden_room_{side}.wav", room[:, s, :].astype(np.float32), 48000, subtype="FLOAT")
        sf.write(d / f"golden_reverb{REVERB_AMOUNT}_{side}.wav", rv[:, s, :].astype(np.float32), 48000, subtype="FLOAT")
    # 폰 앱 내장용 (크로스피드·리버브는 측정과 무관한 고정 필터 → 프로필이 아니라 앱 설정. app/src/main/assets/spatial/ 로 복사)
    builtin = {"note": "DDALKKAK EQ 크로스피드·리버브 내장 모델 (tools/make_mobile_golden.py 가 만듦). 방 IR = golden_room_L/R.wav",
               "model": m.to_dict(),
               "heads": heads_builtin(),
               "reverb": {"rate": 48000, "taps": int(room.shape[0]), "drr_db": ROOM_DRR_DB, "drr_span_db": ROOM_DRR_SPAN_DB,
                          "amount": ROOM_AMOUNT_DEFAULT,
                          "headroom_table": [[a, round(headroom_db(m, a if a else False), 2)] for a in range(0, 101, 10)]}}
    (d / "spatial_builtin.json").write_text(json.dumps(builtin, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"amount": REVERB_AMOUNT, "drr_db": ROOM_DRR_DB, "drr_span_db": ROOM_DRR_SPAN_DB, "taps": int(rv.shape[0]),
            "room": ["golden_room_L.wav", "golden_room_R.wav"],
            "result": [f"golden_reverb{REVERB_AMOUNT}_L.wav", f"golden_reverb{REVERB_AMOUNT}_R.wav"],
            "peak": round(float(np.max(np.abs(rv))), 7)}


def heads_builtin() -> dict:
    """머리 크기 맞춤 24개 (키 '너비,그림자', 0,0 = model). PC assets/spatial/virtual_speakers_heads.json 과 같은 모델."""
    from app.core.spatial import HEAD_STEPS, head_model
    sys.path.insert(0, str(ROOT / "tools"))
    import make_spatial as ms
    return {"width_step_us": round(ms.WIDTH_STEP_US, 4), "shadow_step_db": ms.SHADOW_STEP_DB, "steps": list(HEAD_STEPS),
            "variants": {f"{w},{s}": head_model(w, s).to_dict() for w in HEAD_STEPS for s in HEAD_STEPS if (w, s) != (0, 0)}}


def main():
    f = np.array(FREQS, float)
    chains = []
    for c in CHAINS:
        pre = preamp_for(c)
        chains.append({
            "filters": [flt(x) for x in c],
            "fs": 48000,
            "response_db": [round(float(v), 4) for v in chain_response_db(c, f)],
            "preamp": pre,
            "bypass_match_db": round(loudness_offset_db(c, pre), 4),
        })
    bals = []
    for b in BALANCES:
        L, R = balance_channels(b)
        bals.append({
            "bands": b,
            "diff_db": [round(float(v), 4) for v in diff_curve(b, f)],
            "L": {"preamp": L.preamp, "filters": [flt(x) for x in L.filters]},
            "R": {"preamp": R.preamp, "filters": [flt(x) for x in R.filters]},
            "fit_error_max_db": round(float(np.max(np.abs((R.response_db(_F) - L.response_db(_F)) - diff_curve(b, _F))[
                (_F >= 700) & (_F <= 14000)])), 3),
        })
    out = {
        "note": "DDALKKAK EQ 기준값. 응답은 48kHz RBJ 바이쿼드, 허용 오차: 응답 0.01dB, 프리앰프 정확히 같음, "
                "음량 0.05dB, 밸런스 피팅은 같은 값이 아니어도 fit_error 가 0.7dB 안이면 통과",
        "freqs": FREQS,
        "preamp_grid": {"start": float(PREAMP_GRID[0]), "per_octave": 48, "n": len(PREAMP_GRID)},
        "loudness_grid": {"start": float(_LM_F[0]), "stop": float(_LM_F[-1]), "n": len(_LM_F)},
        "loudness_weight_db_samples": {str(int(x)): round(float(k + m), 4) for x, k, m in
                                       zip(_LM_F[::60], _k_weight_db(_LM_F[::60]), _music_db(_LM_F[::60]))},
        "chains": chains,
        "balances": bals,
        "spatial": spatial_golden(),
        "reverb": reverb_golden(),
    }
    p = ROOT / "docs" / "mobile" / "golden.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(p)


if __name__ == "__main__":
    main()
