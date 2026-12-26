# -*- coding: utf-8 -*-
"""
딸깍 진공관 의 표 (engine/core/TubeTables.h · app/core/tube.py) → 폰 앱 TubeTables.kt. 폰은 48 kHz 로만 돌아서 그 줄만.

실행 (프로젝트 폴더에서): .venv/Scripts/python.exe -X utf8 tools/make_tube_tables.py
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import tube     # noqa: E402

OUT = ROOT.parent / "DDALKKAK_EQ_Android" / "app/src/main/java/com/ddalkkak/eq/dsp/TubeTables.kt"


def table(src: str, name: str) -> list[float]:
    body = re.search(rf"{name}\[[^=]*=\s*\{{(.*?)\n\}};", src, re.S).group(1)
    return [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?(?:e-?\d+)?", re.sub(r"//.*", "", body))]


def rows(name: str, data: list[list[float]], kind: str, suffix: str = "") -> list[str]:
    out = [f"    val {name} = arrayOf("]
    for r in data:
        words, line = [f"{v!r}{suffix}" for v in r], "        " + kind + "("
        lines = []
        for w in words:
            if len(line) + len(w) > 150:
                lines, line = lines + [line.rstrip()], " " * 12
            line += w + ", "
        out += lines + [line.rstrip(", ") + "),"]
    return out + ["    )"]


def kotlin() -> str:
    src = (ROOT / "engine" / "core" / "TubeTables.h").read_text(encoding="utf-8")
    soft, coil, curves = table(src, "kTubeSoft"), table(src, "kTubeCoil"), table(src, "kTubeCurves")
    assert (len(soft), len(coil), len(curves)) == (6 * 21, 6 * 21 * 5, 21 * 81)
    coil = coil[21 * 5:2 * 21 * 5]                      # 48 kHz
    row = lambda xs: "doubleArrayOf(" + ", ".join(repr(float(x)) for x in xs) + ")"     # noqa: E731
    out = ["package com.ddalkkak.eq.dsp", "",
           "/** PC 저장소의 engine/core/TubeTables.h · app/core/tube.py 로 만든 파일 (tools/make_tube_tables.py) — 여기서 고치지 말 것. 48 kHz 만. 표의 뜻도 거기에 */",
           "internal object TubeTables {",
           f"    const val L = {tube.L!r}", f"    const val C = {tube.C!r}", f"    val LN_R = {row(tube.LN_R)}",
           f"    val SOFT = {row(soft[21:42])}"]
    out += rows("COIL", [coil[i:i + 5] for i in range(0, 105, 5)], "doubleArrayOf")
    out += rows("CURVES", [curves[i:i + 81] for i in range(0, 21 * 81, 81)], "floatArrayOf", "f")
    out += rows("DIST", [[float(x) for x in r] for r in tube.DIST], "doubleArrayOf")
    return "\n".join(out + ["}"]) + "\n"


if __name__ == "__main__":
    OUT.write_text(kotlin(), encoding="utf-8", newline="\n")
    print(OUT, OUT.stat().st_size)
