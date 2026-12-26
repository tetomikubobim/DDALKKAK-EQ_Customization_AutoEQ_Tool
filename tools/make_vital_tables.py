# -*- coding: utf-8 -*-
"""
딸깍 인핸서 의 표 (app/core/vital_tables.py) → 엔진 VitalTables.h · 폰 앱 VitalTables.kt.

실행 (프로젝트 폴더에서): .venv/Scripts/python.exe -X utf8 tools/make_vital_tables.py
폰 앱 저장소가 옆 폴더(DDALKKAK_EQ_Android)에 있으면 거기까지 씀.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import vital_tables as T     # noqa: E402

NOTE = "app/core/vital_tables.py 로 만든 파일 (tools/make_vital_tables.py) — 여기서 고치지 말 것. 표의 뜻도 거기에"
NAMES = [k for k in vars(T) if k.isupper()]


def _wrap(words: list[str], indent: str) -> str:
    lines, line = [], ""
    for w in words:
        if len(line) + len(w) > 140:
            lines, line = lines + [line.rstrip()], ""
        line += w + ", "
    return ("\n" + indent).join(lines + [line.rstrip(", ")])


def header() -> str:
    """engine/core/VitalTables.h"""
    out = [f"// {NOTE}", "#pragma once", "", "namespace ddk", "{", "namespace vital", "{"]
    for k in NAMES:
        v, name = getattr(T, k), "k" + k.title().replace("_", "")
        if not isinstance(v, tuple):
            out.append(f"const double {name} = {v!r};")
        elif isinstance(v[0], tuple):
            out += [f"const double {name}[][{len(v[0])}] = {{", *("\t{" + ", ".join(map(repr, r)) + "}," for r in v), "};"]
        else:
            out.append(f"const double {name}[] = {{" + _wrap(list(map(repr, v)), "\t") + "};")
    return "\n".join(out + ["}  // namespace vital", "}  // namespace ddk"]) + "\n"


def kotlin() -> str:
    """app/src/main/java/com/ddalkkak/eq/dsp/VitalTables.kt"""
    num = lambda v: repr(float(v))     # noqa: E731
    out = ["package com.ddalkkak.eq.dsp", "", f"/** PC 저장소의 {NOTE} */", "internal object VitalTables {"]
    for k in NAMES:
        v = getattr(T, k)
        if not isinstance(v, tuple):
            out.append(f"    const val {k} = {num(v)}")
        elif isinstance(v[0], tuple):
            out += [f"    val {k} = arrayOf(", *("        doubleArrayOf(" + ", ".join(map(num, r)) + ")," for r in v), "    )"]
        else:
            out.append(f"    val {k} = doubleArrayOf(" + _wrap(list(map(num, v)), "        ") + ")")
    return "\n".join(out + ["}"]) + "\n"


def main():
    phone = ROOT.parent / "DDALKKAK_EQ_Android" / "app" / "src" / "main" / "java" / "com" / "ddalkkak" / "eq" / "dsp"
    for f, text in ((ROOT / "engine" / "core" / "VitalTables.h", header()), (phone / "VitalTables.kt", kotlin())):
        if f.parent.is_dir():
            f.write_text(text, encoding="utf-8", newline="\n")
            print(f, f.stat().st_size)


if __name__ == "__main__":
    main()
