"""
설치 파일 만들기: dist/DDALKKAK_EQ → dist/DDALKKAK_EQ_setup_v<버전>.exe  (Inno Setup 6, installer/DDALKKAK_EQ.iss)

사용: python tools/make_installer.py      (build.bat 이 빌드 뒤에 부름)
- 버전은 app/core/paths.py 의 APP_VERSION. 파일 이름은 업데이트 기능(update.SETUP_NAME)이 알아보는 꼴이어야 함
- Inno Setup 이 없으면:  winget install JRSoftware.InnoSetup
- 시험용: --test (다른 이름으로 깔리고 엔진 · 사용자 설정을 안 건드림)  --src <폴더>  --version <버전>
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import paths, update  # noqa: E402


def iscc() -> Path | None:
    for base in (os.environ.get("LOCALAPPDATA", "") + "\\Programs", os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")):
        for n in ("Inno Setup 6", "Inno Setup 7"):
            p = Path(base) / n / "ISCC.exe"
            if p.is_file():
                return p
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--src", default=str(ROOT / "dist" / paths.DATA_DIR_NAME))
    ap.add_argument("--version", default=paths.APP_VERSION)
    a = ap.parse_args()
    src = Path(a.src).resolve()
    if not (src / f"{paths.DATA_DIR_NAME}.exe").exists():
        print(f"{src} 에 exe 가 없어요 — build.bat 으로 먼저 빌드해 주세요")
        return 1
    cc = iscc()
    if cc is None:
        print("Inno Setup 6 이 없어요 — winget install JRSoftware.InnoSetup")
        return 1
    r = subprocess.run([str(cc), "/Qp", f"/DAppVer={a.version}", f"/DSrc={src}", *(["/DTest=1"] if a.test else []),
                        str(ROOT / "installer" / "DDALKKAK_EQ.iss")])
    if r.returncode:
        return r.returncode
    out = ROOT / "dist" / f"{paths.DATA_DIR_NAME}{'_TEST' if a.test else ''}_setup_v{a.version}.exe"
    if not a.test and not update.SETUP_NAME.match(out.name):
        print(f"업데이트 기능이 못 알아보는 이름이에요: {out.name}")
        return 1
    print(f"{out}  ({out.stat().st_size / 1e6:.1f}MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
