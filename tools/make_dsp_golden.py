"""
폰 앱의 딸깍 인핸서 · 디에서 · 딥 베이스 · 진공관이 PC 와 같은지 확인할 기준값 → docs/mobile/golden_vital.json · golden_deesser.json · golden_tube.json (폰 저장소의 app/src/test/resources/ 로 복사).
선형 응답 · 음량 맞춤 · 자동 프리앰프는 app/core/vital.py · chains.py, 처리 결과는 엔진 코드(engine/core/Vital.cpp · DeEsser.h · Tube.cpp)를 그대로 빌드해 돌린 것.
실행: python tools/make_dsp_golden.py  (Visual Studio Build Tools 필요)
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import chains, tube, vital  # noqa: E402

FREQS = [20, 31.5, 50, 57, 80, 100, 200, 500, 1000, 2000, 3000, 5000, 8000, 10000, 12500, 16000, 20000]
CASES = [
    {},
    {"process": 0},
    {"process": 100, "bass": -100, "mid_hi": 5000},
    {"process": 80, "bass": 70, "mid_hi": 3500},
    {"process": 100, "bass": -80, "bass_comp": 60},
    {"process": 100, "bass": 100, "bass_comp": 80, "drive": 50},
    {"process": 70, "bass": 0, "mid_hi": 22000, "lc_freq": 2600, "lc_gain": 80},
    {"process": 60, "drive": 60, "expander": 50, "lc_gain": 60, "lc_freq": 4000},
    {"process": 0, "expander": 100},
    {"process": 60, "mid_hi_on": 0, "bass": -70, "drive": 80},
    {"process": 60, "bass_on": 0, "bass": -70, "mid_hi": 1200},
    {"process": 90, "bass": -60, "bass_comp": 40, "drive": 100, "expander": 30, "lc_gain": 100, "lc_freq": 12000, "mid_hi": 9000},
    {"process": 70, "drive": 40, "harmonics_on": 0, "lc_on": 0, "lc_gain": 50, "expander_on": 0, "expander": 70},
    {"process": 80, "bass": -50, "bass_comp": 30, "drive": -60},
    {"process": 60, "split": 1, "soft": 60, "tight": 50, "bass_comp": 30, "drive": 50, "lc_gain": 70},
    {"process": 0, "split": 1, "soft": 100, "bass": -80, "expander": 20},
    {"process": 90, "split": 1, "soft": 30, "tight": 100, "bass_comp": 60, "mid_hi_on": 0, "harmonics_on": 0, "drive": 80},
    {"process": 60, "split": 1, "soft": 60, "tight": 50, "bass_on": 0},
]
# 예전 눈금(2 · 3판)으로 저장된 값 → 지금 눈금 (폰 앱도 읽을 때 같은 값으로 옮기는지)
OLD = [
    {"process": 50, "bass": -30, "bass_comp": 0, "mid_hi": 2000, "lc_gain": 0, "expander": 0},
    {"process": 100, "bass": -100, "bass_comp": 100, "mid_hi": 1000, "lc_gain": 100, "expander": 100},
    {"process": 35, "bass": 0, "bass_comp": 20, "mid_hi": 3500, "lc_gain": 40, "expander": 30},
    {"process": 72, "bass": 45, "bass_comp": 63, "mid_hi": 9300, "lc_gain": 65, "expander": 81, "mid_hi_on": 0},
    {"process": 0, "bass": -65, "bass_comp": 7, "mid_hi": 22000, "lc_gain": 12, "expander": 5},
    {"process": 40, "bass": -12, "bass_comp": 20, "mid_hi": 3000, "lc_gain": 30, "expander": 50, "drive": 45, "rev": 3},
]
# 디에서: (세기, 주파수, 들어오는 크기 배수). 마지막은 -60 dB 아래라 안 건드림
DEESS = [(50, 7000, 1.0), (100, 6500, 1.0), (20, 8000, 1.0), (70, 5000, 0.1), (0, 7000, 1.0), (50, 7000, 0.001)]
# 진공관: (따뜻함, 또렷함, 들어오는 크기 배수)
TUBES = [(30, 0, 1.0), (0, 40, 1.0), (30, 50, 1.0), (100, 100, 1.0), (73, 12, 0.1), (47, 0, 2.0), (5, 97, 0.01), (100, 0, 3.0)]
DEEP = [(hz, a) for hz in (10, 20, 40) for a in (0, 25, 50, 100)]
# 자동 프리앰프 (EQ 는 빼고): 켠 블록들
PREAMP = [{"deepbass": {"hz": 20, "amount": 50}}, {"deepbass": {"hz": 40, "amount": 100}}, {"tube": {"warm": 30, "clear": 0}}, {"tube": {"warm": 0, "clear": 60}},
          {"deepbass": {"hz": 10, "amount": 100}, "tube": {"warm": 60, "clear": 100}},
          {"vital": {"process": 80, "bass": -60, "bass_comp": 40, "expander": 30}, "deepbass": {"hz": 40, "amount": 70}, "tube": {"warm": 40, "clear": 30}}]
VCVARS = [Path(rf"C:\Program Files (x86)\Microsoft Visual Studio\{v}\BuildTools\VC\Auxiliary\Build\vcvars64.bat") for v in (18, 2022)]


def build(d: Path) -> Path:
    vc = next(p for p in VCVARS if p.exists())
    core = ROOT / "engine" / "core"
    src = " ".join(f'"{p}"' for p in (ROOT / "tools" / "dsp_golden.cpp", core / "Vital.cpp", core / "Tube.cpp", core / "Biquad.cpp", core / "Text.cpp", core / "Expr.cpp"))
    bat = d / "b.bat"
    bat.write_text(f'@call "{vc}" >nul\r\n@cl /nologo /O2 /EHsc /std:c++17 /utf-8 /DUNICODE /D_UNICODE /DNOMINMAX /D_CRT_SECURE_NO_WARNINGS {src} '
                   f'/Fe:"{d / "g.exe"}" /link advapi32.lib\r\n', encoding="mbcs")
    r = subprocess.run(["cmd", "/c", str(bat)], cwd=d, capture_output=True)
    if r.returncode:
        raise SystemExit(r.stdout.decode("mbcs", "replace") + r.stderr.decode("mbcs", "replace"))
    return d / "g.exe"


def main():
    rows, out = [], []
    for c in CASES:
        p = {**vital.DEFAULTS, **c}
        v = vital.live(p)
        rows.append("V " + " ".join(repr(float(x)) for x in (
            v["process"], v["bass"], v["bass_comp"], v["mid_hi"], v["lc_freq"], v["lc_gain"], v["expander"],
            p["harmonics_on"], vital.drive_db(v["drive"]), v["mid_hi_on"], v["bass_on"], v["split"], v["soft"], vital.trim_db(p))))
        s = chains.Setup(chains=[chains.Chain(blocks=[chains.Block.new("vital", **p)])])
        out.append({"params": p,
                    "response_db": [round(float(x), 5) for x in vital.response_db(p, np.array(FREQS, float))],
                    "trim": vital.trim_db(p), "bass_up": round(vital.bass_up_db(p), 4),
                    "auto_preamp": chains.auto_preamp_db(s, Path("."))})
    rows += [f"D {a} {f} {g}" for a, f, g in DEESS] + [f"T {a} {c} {g}" for a, c, g in TUBES]
    with tempfile.TemporaryDirectory(dir=ROOT.anchor) as t:      # 한글 사용자 폴더를 피함
        r = subprocess.run([str(build(Path(t)))], input="\n".join(rows) + "\n", capture_output=True, text=True, check=True)
    lines = r.stdout.strip().splitlines()
    assert len(lines) == len(rows)
    for o, line in zip(out, lines):
        o["out"] = [float(x) for x in line.split()]
    f = ROOT / "docs" / "mobile" / "golden_vital.json"
    old = [{"old": o, "new": vital.upgrade(o)} for o in ({"rev": 2, **o} for o in OLD)]
    f.write_text(json.dumps({"note": "tools/make_dsp_golden.py", "freqs": FREQS, "n": 9600, "from": 7680, "step": 7, "cases": out, "old": old},
                            ensure_ascii=False), encoding="utf-8")
    print(f, f.stat().st_size)
    f = f.with_name("golden_deesser.json")
    f.write_text(json.dumps({"note": "tools/make_dsp_golden.py", "n": 14400, "step": 23, "cases": [
        {"amount": a, "freq": q, "level": g, "out": [float(x) for x in line.split()]} for (a, q, g), line in zip(DEESS, lines[len(CASES):])]}),
        encoding="utf-8")
    print(f, f.stat().st_size)
    fr, here = np.array(FREQS, float), Path(".")

    def setup(blocks: dict) -> chains.Setup:
        return chains.Setup(chains=[chains.Chain(blocks=[chains.Block.new(k, **v) for k, v in blocks.items()])])

    def deep(p: dict) -> list[float]:
        s = setup({"deepbass": p})
        return [round(float(x), 6) for x in chains.chain_response(s, s.chains[0], fr, here, master=False).db["L"]]

    f = f.with_name("golden_tube.json")
    f.write_text(json.dumps({
        "note": "tools/make_dsp_golden.py", "freqs": FREQS, "n": 9600, "step": 11,
        "tube": [{"warm": a, "clear": c, "level": g, "out": [float(x) for x in line.split()],
                  "response_db": [round(float(x), 6) for x in tube.response_db({"warm": a, "clear": c}, fr)],
                  "distortion": [[db, round(tube.distortion({"warm": a, "clear": c}, db), 6)] for db in (-50, -33, -14, -3)]}
                 for (a, c, g), line in zip(TUBES, lines[len(CASES) + len(DEESS):])],
        "deep": [{"hz": h, "amount": a, "response_db": deep({"hz": h, "amount": a})} for h, a in DEEP],
        "preamp": [{"blocks": b, "db": chains.auto_preamp_db(setup(b), here)} for b in PREAMP]}, ensure_ascii=False), encoding="utf-8")
    print(f, f.stat().st_size)


if __name__ == "__main__":
    main()
