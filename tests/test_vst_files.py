"""플러그인 설정 안의 경로 찾기 · 오디오 서비스가 읽을 수 있는지 · 읽게 해 주기 · 늦게 준비되는 플러그인의 그래프."""
import base64
import html
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import vst_files as V  # noqa: E402

CHECK = ROOT / "engine" / "out" / "DdkCheck.exe"
TMP = Path(tempfile.mkdtemp(dir=Path.home() / "AppData" / "Local" / "Temp")).resolve()      # 내 계정만 읽는 곳


def b64(b) -> str:
    return base64.b64encode(b if isinstance(b, bytes) else b.encode("utf-8")).decode()


def same(got, want):
    assert sorted(map(os.path.normcase, got)) == sorted(os.path.normcase(str(x)) for x in want), got


def make():
    d = TMP / "측정 (1) & 방" / "profile-1F"
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.json").write_text("{}", "utf-8")
    w = TMP / "room.wav"
    w.write_bytes(b"x")
    return d, w


def test_find_paths():
    d, w = make()
    esc = "".join(c if ord(c) < 128 else f"&#{ord(c)};" for c in html.escape(str(d)))
    same(V.paths_in(b64(b'VC2!\x01\x02<?xml?><S profileDirectory="' + esc.encode() + b'" presetSlot="0"/>\x00')), [d])   # 폴더만 (JUCE)
    same(V.paths_in(b64(html.escape(f'<in path="{w}" a="1"/>'))), [w])                # XML 안의 XML
    same(V.paths_in(b64('{"f": "' + str(w).replace("\\", "\\\\") + '"}')), [w])        # JSON
    same(V.paths_in(b64(b"\x07" + str(d).encode("utf-16-le") + b"\0\0")), [d])        # 두 바이트 글자, 홀수 자리
    same(V.paths_in(b64(str(w).encode() + b"abc\x01")), [w])                          # 뒤에 딴 글자가 붙음
    same(V.paths_in(b64(str(w).replace("\\", "/"))), [w])
    same(V.paths_in(b64(f"{TMP}\\none.wav|http://a.b/c")), [])                        # 없는 파일 · 주소
    assert V.paths_in("") == V.paths_in("!!") == V.paths_in(b64(bytes(range(256)) * 50)) == []
    home = Path.home()
    same(V.paths_in(b64(f'"{home}" "{home / "Documents"}" "C:\\" "{home / "AppData" / "Local"}"')), [])      # 통째로 열면 안 되는 곳


def test_rights_text():
    me = "(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;OICIID;FA;;;S-1-5-21-1-2-3-1001)"
    assert not V._can_read("D:AI" + me)
    assert V._can_read("D:AI" + me + "(A;;0x1200a9;;;BU)") and V._can_read("D:(A;;FR;;;LS)") and V._can_read("D:(A;;GR;;;WD)")
    assert not V._can_read("D:(D;;FA;;;LS)(A;;FA;;;WD)")                              # 막는 것이 먼저
    assert not V._can_read("D:(A;OICIIO;FA;;;WD)") and not V._can_read("D:(A;;0x100000;;;WD)")      # 안의 것에만 · 읽기가 아닌 권한
    assert V._can_read("D:NO_ACCESS_CONTROL")


def test_allow():
    d, w = make()
    assert V.readable(str(Path(os.environ["SystemRoot"]) / "System32" / "kernel32.dll"))
    chunk = b64(f'"{d}" "{w}"')
    same(V.unreadable(chunk), [d, w])
    before = V._sddl(str(TMP))
    assert V.allow(V.unreadable(chunk)) == [] and V.unreadable(chunk) == []
    assert V._sddl(str(TMP)) == before, "고른 것만 (위 폴더는 그대로)"
    (d / "new.bin").write_bytes(b"1")
    assert V.readable(str(d)), "나중에 생긴 파일도"
    out = subprocess.run(["icacls", str(d)], capture_output=True).stdout.decode("mbcs")
    assert "(RX)" in out and "(OI)(CI)" in out, out


def test_place_plugin():
    """잘라내기로 공용 폴더에 옮긴 플러그인은 읽을 수 있게 · 내 폴더의 플러그인은 복사하고, 새 버전이면 새로 복사."""
    from app.core import engine_ctl as E
    pub = Path(tempfile.mkdtemp(dir=os.environ["ProgramData"]))
    try:
        subprocess.run(["icacls", str(pub), "/grant", "*S-1-5-32-545:(OI)(CI)RX"], capture_output=True)
        info = E.EngineInfo(True, "", str(TMP / "cfg" / "config.txt"), 1)
        inner = TMP / "src" / "B.vst3" / "Contents" / "x86_64-win"
        inner.mkdir(parents=True)
        (inner / "B.vst3").write_bytes(b"MZ1")
        moved = pub / "B.vst3"
        os.rename(TMP / "src" / "B.vst3", moved)
        assert not V.readable(str(moved)) and V.unreadable("", str(moved)) == [str(moved)]
        p = moved / "Contents" / "x86_64-win" / "B.vst3"
        assert E.place_plugin(p, info) == str(p) and V.readable(str(moved)), "복사하지 않고 그 자리에서"
        mine = TMP / "src" / "P.vst3"
        mine.write_bytes(b"v1")
        a = E.place_plugin(mine, info)
        assert E.place_plugin(mine, info) == a and Path(a).read_bytes() == b"v1"
        mine.write_bytes(b"v2")
        b = E.place_plugin(mine, info)
        assert b != a and Path(b).name == "P.vst3" and Path(b).read_bytes() == b"v2" and Path(a).read_bytes() == b"v1"
        assert E.place_plugin(mine, info) == b, "같은 내용이면 있던 것"
        shelf = TMP / "src" / "Q.vst3" / "Contents"
        shelf.mkdir(parents=True)
        (shelf / "x.bin").write_bytes(b"1")
        q = E.place_plugin(shelf.parent, info)
        (shelf / "x.bin").write_bytes(b"2")
        assert E.place_plugin(shelf.parent, info) != q and E.place_plugin(shelf.parent, info) == E.place_plugin(shelf.parent, info)
    finally:
        import shutil
        shutil.rmtree(pub, ignore_errors=True)


def test_vanishing():
    v = V.Vanishing()
    for i in range(11):
        v.feed(i * 0.1, [0.3], [0.0])
    assert abs(v.seconds - 1.0) < 1e-6
    v.feed(1.1, [0.0], [0.0])
    assert abs(v.seconds - 1.0) < 1e-6, "입력이 조용하면 안 셈"
    assert v.feed(1.2, [0.3], [0.01]) == 0


def test_late_plugin_graph():
    """필터를 늦게 불러오는 플러그인: 먼저 잰 왼쪽도 준비된 뒤의 소리로 나와야 함."""
    from app.core import apo_response as ar
    from app.core.fr import GRID
    plug = CHECK.parent / "DdkTestGain.vst3"
    if not CHECK.is_file() or not plug.is_file():
        print("  (DdkCheck 없음 — 건너뜀)")
        return
    cfg = TMP / "config.txt"
    for mode in (0, 5):
        cfg.write_text(f'VSTPlugin: Library "{plug}" ChunkData "{b64(struct.pack("<fi", 0.5, mode))}"\n', "utf-8")
        db, err = ar.engine_response(cfg, GRID, "", 2, exe=CHECK)
        band = (GRID >= 30) & (GRID <= 18000)
        for s in ("L", "R"):
            assert not err and abs(np.median(db[s][band]) + 6.02) < 0.1, (mode, s, err, np.median(db[s][band]))


if __name__ == "__main__":
    import shutil
    n = 0
    try:
        for name, f in list(globals().items()):
            if name.startswith("test_") and callable(f):
                f()
                n += 1
                print("ok", name)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    print(f"{n} passed")
