"""스템 분리에 쓰는 DLL 두 개(onnxruntime · DirectML)를 공식 NuGet 에서 받아 bin 에 둠. 이미 있으면 아무것도 안 함.
git 에는 안 넣음 (35 MB). 버전 · 해시 고정."""
import hashlib
import io
import sys
import urllib.request
import zipfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
FILES = (  # (패키지, 버전, nupkg sha256, 안의 경로, DLL sha256)
    ("microsoft.ml.onnxruntime.directml", "1.24.4", "57e9f11b73437bef7a309496135d4c1f96b1a8e9ddba60013fa27bfc1d788681",
     "runtimes/win-x64/native/onnxruntime.dll", "e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40"),
    ("microsoft.ai.directml", "1.15.4", "4e7cb7ddce8cf837a7a75dc029209b520ca0101470fcdf275c1f49736a3615b9",
     "bin/x64-win/DirectML.dll", "9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1"),
)


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


for name, ver, pkg_sha, inner, dll_sha in FILES:
    out = BIN / inner.rsplit("/", 1)[-1]
    if out.is_file() and sha(out.read_bytes()) == dll_sha:
        continue
    print("get", name, ver)
    with urllib.request.urlopen(f"https://api.nuget.org/v3-flatcontainer/{name}/{ver}/{name}.{ver}.nupkg", timeout=60) as r:
        pkg = r.read()
    data = zipfile.ZipFile(io.BytesIO(pkg)).read(inner) if sha(pkg) == pkg_sha else b""
    if sha(data) != dll_sha:
        sys.exit(f"{name}: hash mismatch")
    BIN.mkdir(exist_ok=True)
    out.write_bytes(data)
