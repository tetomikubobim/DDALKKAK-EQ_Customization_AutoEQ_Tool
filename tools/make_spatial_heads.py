"""
크로스피드 머리 크기 맞춤 모델 만들기 — 개발할 때 한 번 (앱은 결과 JSON 만 씀).
  python tools/make_spatial_heads.py   → assets/spatial/virtual_speakers_heads.json

기본 모델(virtual_speakers.json)에서 너비(반대쪽 귀 지연, 48kHz 한 샘플씩)·그림자(반대쪽 귀 크기, 1.5dB 씩)를
-2~+2 단계로 바꾼 24개. center 는 기본 것 + 보정 필터 (tools/make_spatial.head_variant).
기본 모델을 다시 만들면 이것도 다시 돌림 (tests/test_spatial.py 가 기본 모델과 맞는지 봄).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import make_spatial as ms  # noqa: E402


def main():
    src = ROOT / "assets" / "spatial" / "virtual_speakers.json"
    base = json.loads(src.read_text(encoding="utf-8"))
    if not base.get("bass_keep"):           # 예전 기본 모델: 극저역 살리기를 덧붙여 저장
        base = ms.add_bass_keep(base)
        src.write_text(json.dumps(base, ensure_ascii=False, indent=1), encoding="utf-8")
        print("기본 모델에 극저역 살리기를 덧붙임:", src)
    out = {"note": "크로스피드 머리 크기 맞춤 (tools/make_spatial_heads.py). 키 = '너비,그림자', 0,0 = 기본 모델이라 없음",
           "base_delay_us": base["delay_us"], "base_contra_db": base["contra"]["gain_db"],
           "width_step_us": round(ms.WIDTH_STEP_US, 4), "shadow_step_db": ms.SHADOW_STEP_DB,
           "steps": list(ms.HEAD_STEPS), "variants": {}}
    for w in ms.HEAD_STEPS:
        for s in ms.HEAD_STEPS:
            if w == 0 and s == 0:
                continue
            out["variants"][f"{w},{s}"] = ms.head_variant(base, w, s)
    p = ROOT / "assets" / "spatial" / "virtual_speakers_heads.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("저장:", p)


if __name__ == "__main__":
    main()
