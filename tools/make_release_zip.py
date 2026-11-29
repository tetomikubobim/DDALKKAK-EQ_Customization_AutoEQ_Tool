"""
배포 zip 만들기: dist/DDALKKAK_EQ → dist/DDALKKAK_EQ_v<버전>.zip (zip 안 최상위 폴더 'DDALKKAK_EQ').

사용: python tools/make_release_zip.py      (build.bat 이 빌드 뒤에 부름)
- 버전은 app/core/paths.py 의 APP_VERSION
- 한글 파일 이름(읽어주세요.txt, 가이드/)은 UTF-8 표시로 저장 → 윈도우 탐색기·업데이트 기능에서 안 깨짐
- 이 zip 을 GitHub 릴리스(태그 v<버전>)에 올리면 프로그램의 업데이트 기능이 받아 감
"""
from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import paths  # noqa: E402


def main() -> int:
    src = ROOT / "dist" / paths.DATA_DIR_NAME
    if not (src / f"{paths.DATA_DIR_NAME}.exe").exists():
        print(f"{src} 에 exe 가 없어요 — build.bat 으로 먼저 빌드해 주세요")
        return 1
    out = ROOT / "dist" / f"{paths.DATA_DIR_NAME}_v{paths.APP_VERSION}.zip"
    n = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for root, _dirs, files in os.walk(src):
            for f in files:
                p = Path(root) / f
                z.write(p, Path(paths.DATA_DIR_NAME) / p.relative_to(src))
                n += 1
    with zipfile.ZipFile(out) as z:
        bad = z.testzip()
    if bad is not None:
        print(f"zip 검사 실패: {bad}")
        return 1
    print(f"{out}  ({n}개 파일, {out.stat().st_size / 1e6:.1f}MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
