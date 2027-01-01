"""메인 창(처리 체인) · 설정 창 · 트레이. 실제 Qt 로 화면 없이. 실제 UAC·레지스트리는 건드리지 않음."""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(TMP / "cfg")
os.environ["XDG_CONFIG_HOME"] = str(TMP / "cfg")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox, QFileDialog  # noqa: E402

app = QApplication.instance() or QApplication([])

from app.core import chains, engine_ctl, ui_prefs  # noqa: E402
from app.core.filters import Biquad  # noqa: E402
from app.ui import processor_window as pw, settings_dialog as sdlg, tray as tray_mod  # noqa: E402
from app.ui.block_editors import PeqEditor, BasicEditor, GeqEditor  # noqa: E402

CFG = TMP / "data" / "config" / "config.txt"
DEV = engine_ctl.Device("{e6e3c705-a659-44ce-a5f6-c08d55621003}", "VB-Audio Virtual Cable", "CABLE In 16ch")
SMSL = engine_ctl.Device("{8e8788ea-b71d-4344-bcad-eeae48a60c06}", "SMSL USB DAC", "스피커", default=True,
                         slots={"SFX": "equalizerapo", "EFX": "equalizerapo"})
LOG = []
NAMED_TEXT = pw.named_profile_text


class Fake:
    """DdkSetup 대신: 명령을 기억하고 상태를 바꿈."""

    def __init__(self):
        self.installed = False
        self.attached: set[str] = set()
        self.calls: list[list[str]] = []
        self.cancel = False
        self.asio: list[engine_ctl.Device] = []

    def list_devices(self):
        devs = []
        for d in (SMSL, DEV):
            x = engine_ctl.Device(d.id, d.name, d.connection, d.default, dict(d.slots))
            if d.id in self.attached:
                x.attached = x.backup = True
                x.slots = {"SFX": "ddalkkak", "MFX": "ddalkkak"}
            devs.append(x)
        for d in self.asio:
            devs.append(engine_ctl.Device(d.id, d.name, d.connection, attached=d.id in self.attached, kind="asio"))
        return devs, engine_ctl.EngineInfo(self.installed, "C:\\x", str(CFG) if self.installed else "", 1)

    def run_elevated(self, args):
        self.calls.append(args)
        if self.cancel:
            return engine_ctl.SetupResult(False, [], cancelled=True)
        groups, cur = [], []
        for a in args + [";"]:
            if a == ";":
                groups.append(cur)
                cur = []
            else:
                cur.append(a)
        for g in groups:
            if g[0] == "install":
                self.installed = True
            elif g[0] in ("attach", "asio-attach"):
                self.attached.add(g[1])
            elif g[0] in ("detach", "asio-detach"):
                self.attached.discard(g[1])
            elif g[0] == "uninstall":
                self.installed = False
                self.attached.clear()
        return engine_ctl.SetupResult(True, ["ok\tdone", "exit\t0"])


FAKE = Fake()
engine_ctl.available = lambda: True
engine_ctl.list_devices = FAKE.list_devices
engine_ctl.run_elevated = FAKE.run_elevated
REAL_STAMP, STAMP = engine_ctl.device_stamp, [0]
engine_ctl.device_stamp = lambda: STAMP[0]              # 이 PC 의 실제 장치가 바뀌는 것을 안 보게
ENGINE_OLD = [False]
engine_ctl.engine_outdated = lambda: ENGINE_OLD[0]      # 이 PC 의 실제 엔진과 비교하지 않게
QMessageBox.question = staticmethod(lambda *a, **k: (LOG.append(("q", a[1:])), QMessageBox.StandardButton.Yes)[1])
QMessageBox.warning = staticmethod(lambda *a, **k: LOG.append(("warn", a[1:])))
QMessageBox.information = staticmethod(lambda *a, **k: LOG.append(("info", a[1:])))
NEXT_OPEN: list[str] = []
QFileDialog.getOpenFileNames = staticmethod(lambda *a, **k: (list(NEXT_OPEN), ""))
QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: ((NEXT_OPEN or [""])[0], ""))


def _sync(w):
    w._run_bg = lambda fn, done: _call(fn, done)       # 스레드 대신 바로
    w._save_timer.start = lambda *a: w.apply(quiet=True)


def _call(fn, done):
    try:
        r = fn()
    except Exception as e:  # noqa: BLE001
        return done(None, e)
    done(r, None)


def chains_txt() -> str:
    return (CFG.parent / "chains.txt").read_text("utf-8")


def test_flow():
    w = pw.ProcessorWindow()
    _sync(w)
    assert "설치되지" in w.engine_lb.text() and not w.chk_on.isEnabled()
    assert [b.kind for b in w.setup.main_chain().blocks] == ["profile"], "처음엔 빈 Auto EQ 하나"
    assert "측정을 고르세요" in w.block_row_text(0)

    # ⋯ → 장치 추가 → CABLE: 엔진 설치 + 연결 (UAC 한 번) → 장치 줄이 생기고 체인이 엔진으로
    assert w.chain_cb.count() == 4 and w.chain_cb.itemText(0).startswith("○"), "장치 하나 + 구분선 + '장치 추가' · '장치 빼기'"
    assert w.chain_cb.itemData(2) == "add" and "장치 추가" in w.chain_cb.itemText(2)
    shown = []
    w.show_device_menu = lambda *_a: shown.append(1)
    assert w.btn_connect.text() == "장치 연결…" and w.btn_connect.isVisibleTo(w) and w.on_lb.text() == "연결 전"
    w.btn_connect.click()                                          # 처음: 바로 장치 고르는 메뉴
    assert shown.pop() == 1
    w.chain_cb.setCurrentIndex(2)                                  # 맨 밑칸 → 메뉴, 고른 장치는 그대로
    app.processEvents()
    assert shown and w.chain_cb.currentIndex() == 0
    del w.show_device_menu
    n_q = len(LOG)
    w.add_device(w._device(DEV.id))
    assert LOG[n_q][0] == "q" and "EqualizerAPO" not in LOG[n_q][1][1], "CABLE 에는 다른 효과 없음"
    assert FAKE.calls[-1][0] == "install" and FAKE.calls[-1][-3:] == ["attach", DEV.id, "sfx-mfx"], FAKE.calls[-1]
    assert w.info.installed and w.chk_on.isEnabled() and w.engine_lb.text() == ""
    assert "Include: chains.txt" in CFG.read_text("utf-8") and "Include: profile.txt" not in chains_txt()
    assert len(w.setup.chains) == 2 and w.chain_cb.currentIndex() == 1 and "CABLE In 16ch" in w.chain_cb.itemText(1)
    assert w.btn_connect.text() == "연결 해제"
    assert "◐" in w.dev_status_lb.text(), w.dev_status_lb.text()
    assert f"Device: {DEV.id}" not in chains_txt(), "블록 없는 장치 줄은 엔진에 안 씀"
    w._fill_chain_menu()
    acts = [a.text() for a in w.chain_menu.actions()]
    # 빈 장치 줄은 목록에 안 보임 (고른 동안만) — '+ 장치 추가…' 메뉴에서 다시 고름
    w.chain_cb.setCurrentIndex(0)
    w._fill_chains()
    assert w.chain_cb.findData(1) < 0, "블록 없는 CABLE 줄은 숨김"
    m = pw.QMenu()
    w._device_menu(m)
    a = next(x for x in m.actions() if "CABLE" in x.text())
    a.trigger()
    assert w._chain_pos() == 1 and w.chain_cb.findData(1) >= 0
    assert "연결 해제" in acts and "이 장치 빼기" in acts and "블록 모두 끄기" in acts and not any("장치 추가" in a for a in acts), acts
    w.chain_cb.setCurrentIndex(0)
    assert "CABLE In 16ch" in w.dev_status_lb.text()

    # Auto EQ 창에서 고치면 블록에 바로 · 개인화 창에서 하는 것은 메인에 안 걸림
    w._bind_ae(w._pick_ae())
    ast = w.ae.state
    ast.device_fit = [Biquad("PK", 3000, 4.0, 2.0)]
    ast.notify("fit")
    assert "Fc 3000" in chains_txt() and "Gain 4" in chains_txt()
    st = w.state
    assert st is not ast and not st.device_fit
    st.device_fit = [Biquad("PK", 700, 5.0, 2.0)]
    st.spatial_on = True
    st.notify("fit")
    w.apply(quiet=True)
    assert "Fc 700" not in chains_txt() and "XL=R" not in chains_txt(), "개인화 창 것은 안 걸림"
    w._sync_spatial()
    assert not st.spatial_on, "크로스피드 블록이 없으면 개인화 창 상태도 끔"

    # 기본 조정: 프리앰프 → 값 바꾸기 → 순서 → 끄기 → 삭제
    b = w.add_block("basic")
    assert w._block() is b and w.editors["basic"].isVisibleTo(w)
    spin = w.ed_basic.grid.itemAtPosition(0, 2).widget().findChildren(pw.QWidget)[0]
    spin.setValue(-4.5)
    assert "Preamp: -4.5 dB" in chains_txt() and "프리앰프 -4.5 dB" in w.block_row_text(1)
    w.ed_basic.add_item("delay")
    w.ed_basic.add_item("balance")
    b.params["items"][1]["ms"], b.params["items"][1]["ch"], b.params["items"][2]["db"] = 1.25, "L", 2.0
    w._editor_changed()
    t = chains_txt()
    assert "Channel: L\nDelay: 1.25 ms\nChannel: all" in t and "Channel: L\nPreamp: -2 dB" in t, t
    w.move_block(-1)
    assert [x.kind for x in w.setup.main_chain().blocks] == ["basic", "profile"]
    w.toggle_block()
    assert "(off) 기본 조정" in chains_txt() and "Preamp: -4.5" not in chains_txt()
    w.remove_block()
    assert [x.kind for x in w.setup.main_chain().blocks] == ["profile"]

    # PEQ: 넣으면 필터 하나로 시작 → 종류(로우컷 48) · 필터 더하기 · 필터별 채널 · 적용 채널
    peq = w.add_block("peq")
    assert len(peq.params["filters"]) == 1 and w.editors["peq"].isVisibleTo(w)
    ty = w.ed_peq.grid.itemAtPosition(1, 1).widget()
    ty.setCurrentIndex(ty.findData("HP"))
    ty.activated.emit(ty.currentIndex())
    slope = next(x for x in w.ed_peq.grid_w.findChildren(pw.QComboBox) if x.findData("48") >= 0)
    slope.setCurrentIndex(slope.findData("48"))
    slope.activated.emit(slope.currentIndex())
    fc = w.ed_peq.grid.itemAtPosition(1, 2).widget()
    fc.setValue(30)
    assert chains_txt().count("Filter: ON HPQ Fc 30 Hz") == 4, "48 dB/oct = 2차 네 개"
    w.ed_peq.add_filter(type="PK", fc=1000.0, gain=3.0, q=1.0, ch="R")
    assert "Channel: R\nFilter: ON PK Fc 1000 Hz Gain 3 dB Q 1\nChannel: all" in chains_txt()
    w._set_channels("L R")
    assert "Channel: L R\nFilter: ON HPQ" in chains_txt() and "L R" in w.block_list.itemWidget(
        w.block_list.item(w._row_of(peq))).tag.text()
    w._set_channels("")
    assert "PEQ · 필터 2" in w.block_row_text(w._row_of(peq))
    # 적용 채널 상자: 기본 L R 켜짐 · 누르면 꺼짐 · 마지막 하나는 못 끔 · '+' 로 RL 더하기
    w._show_detail()
    chip = w.ch_chip
    assert list(chip.boxes) == ["L", "R"] and all(b.isChecked() for b in chip.boxes.values())
    chip.boxes["L"].click()
    assert peq.params["ch"] == "R" and not chip.boxes["L"].isChecked() and "Channel: R\nFilter: ON HPQ" in chains_txt()
    chip.boxes["R"].click()
    assert peq.params["ch"] == "R" and chip.boxes["R"].isChecked(), "마지막 채널은 못 끔"
    chip.boxes["L"].click()
    assert peq.params["ch"] == "" and "Channel: all\nFilter: ON HPQ" in chains_txt()
    assert chip.btn_add.isVisibleTo(w) and "RL" in chip._extra()
    chip.add("RL")
    assert peq.params["ch"] == "L R RL" and list(chip.boxes) == ["L", "R", "RL"]
    chip.boxes["RL"].click()
    assert peq.params["ch"] == "" and list(chip.boxes) == ["L", "R"]
    w.remove_block()

    # 프리셋 가져오기 (+ 추가 메뉴): 목록엔 한 줄 · 안의 내용은 블록 설정에 한꺼번에 · 원본 보기 · 원본대로
    src = TMP / "presets"
    src.mkdir()
    (src / "spk.txt").write_text("Preamp: -3 dB\nFilter: ON PK Fc 100 Hz Gain 2 dB Q 1\nChannel: R\nConvolution: ir.wav\n", "utf-8")
    (src / "ir.wav").write_bytes(b"RIFF")
    nrows = w.block_list.count()
    NEXT_OPEN[:] = [str(src / "spk.txt")]
    w.import_preset_blocks()
    g = w._block()
    assert g.kind == "group" and g.params["source"] == "spk" and [x.kind for x in g.children] == ["basic", "peq", "convolution"]
    assert w.block_list.count() == nrows + 1, "가져온 프리셋은 목록에 한 줄"
    assert w.block_row_text(w._row_of(g)).endswith("프리셋 · spk")
    assert g.children[2].params["ch"] == "R" and g.children[2].params["file"] == "imported\\spk\\ir.wav"
    assert 'Convolution: "imported\\spk\\ir.wav"' in chains_txt() and "Include: imported" not in chains_txt()
    assert w.ed_group_view.isVisibleTo(w) and "Preamp" in w._group_source_text(g)
    # 블록 설정 안: 세 칸이 한꺼번에 (PEQ 표 · 기본 조정 · 컨볼루션) — 여기서 바로 고침
    peq_eds = w.grp_w.findChildren(PeqEditor)
    assert len(peq_eds) == 1 and len(w.grp_w.findChildren(BasicEditor)) == 1
    peq_eds[0].grid.itemAtPosition(1, 2).widget().setValue(120)
    assert g.children[1].params["filters"][0]["fc"] == 120.0 and "Fc 120 Hz" in chains_txt()
    w._group_child_enable(g.children[0], False)
    assert "Preamp: -3 dB" not in chains_txt()
    x = w.group_add(g, "geq")
    assert g.children[-1] is x and w.block_list.count() == nrows + 1 and len(w.grp_w.findChildren(GeqEditor)) == 1
    w._group_child_remove(g, x)
    # 프리셋 줄 가운데로 끌어 놓으면 안으로 (VST 등) · 설정 칸의 '밖으로'로 다시 꺼냄
    top = w.setup.main_chain().blocks
    ae = top[0]
    bl = w.block_list
    rg = bl.visualItemRect(bl.item(w._row_of(g)))
    assert bl.drop_target(rg.center().y(), ae)[:2] == (g, len(g.children)), "프리셋 줄 가운데 = 안으로"
    w.drop_block(ae, g, len(g.children))
    assert g.children[-1] is ae and ae not in top and w.block_list.count() == nrows
    w.block_list.setCurrentRow(w._row_of(g))
    w._group_child_open(g, ae)
    assert ae in top and top.index(ae) == top.index(g) + 1 and w._block() is ae, "밖으로 = 프리셋 바로 아래"
    w.drop_block(ae, None, 0)
    w.block_list.setCurrentRow(w._row_of(g))
    # 그룹을 고른 채로 블록을 끌어 오른쪽 그룹 설정 칸에 놓기 → 그 그룹 안 (끄는 동안 선택은 안 바뀜)
    w.show()
    app.processEvents()
    centre = w.detail.mapToGlobal(w.detail.rect().center())
    w._drag_hover(ae, centre)
    assert w.drop_overlay.isVisible() and "안으로" in w.drop_overlay.text()
    w._drag_drop_outside(ae, centre)
    assert g.children[-1] is ae and not w.drop_overlay.isVisible() and w._block() is g
    w._group_child_open(g, ae)
    w.drop_block(ae, None, 0)
    w.block_list.setCurrentRow(w._row_of(g))
    assert w._drag_group_target(ae, w.block_list.mapToGlobal(w.block_list.rect().center())) is None, "목록 위는 그룹 칸 아님"
    g.children.pop()
    w.reset_group_source()
    assert len(g.children) == 3 and g.children[0].enabled
    # 이름 옆 폴더 아이콘: 다른 프리셋 파일로 바꾸기 (자리 · 켜짐 · 채널 그대로) · 되돌리기 · 못 펼치는 파일이면 통째로
    (src / "other.txt").write_text("Preamp: -5 dB\n", "utf-8")
    (src / "cond.txt").write_text("Device: Speakers\nPreamp: -2 dB\n", "utf-8")
    assert w.ed_group_swap.isVisibleTo(w)
    gid, row = g.id, w._row_of(g)
    g.enabled = False
    g.params["ch"] = "L"
    w._changed()
    NEXT_OPEN[:] = []
    w.ed_group_swap.click()
    assert g.params["source"] == "spk" and len(g.children) == 3, "취소하면 그대로"
    NEXT_OPEN[:] = [str(src / "other.txt")]
    w.ed_group_swap.click()
    g = w._block()
    assert (g.id, g.enabled, g.params["ch"], g.params["name"], g.params["source"]) == (gid, False, "L", "other", "other")
    assert [x.kind for x in g.children] == ["basic"] and w._row_of(g) == row and w.block_list.count() == nrows + 1
    assert ui_prefs.get("pick_dirs")["preset"] == str(src), "다음에는 이 폴더에서 시작"
    w.undo()
    g = w._block()
    assert g.params["source"] == "spk" and len(g.children) == 3
    NEXT_OPEN[:] = [str(src / "cond.txt")]
    w.ed_group_swap.click()
    assert w._block().kind == "preset" and w._block().id == gid and w._block().params["name"] == "cond" and w._block().params["ch"] == "L"
    w.undo()
    g = w._block()
    # 프리셋 안 컨볼루션도 이름 옆 폴더 아이콘으로 바꿈
    (src / "ir2.wav").write_bytes(b"RIFF2")
    NEXT_OPEN[:] = [str(src / "ir2.wav")]
    next(x for x in w.grp_w.findChildren(pw.QToolButton) if "WAV" in x.toolTip()).click()
    assert g.children[2].params["file"] == "convolution\\ir2.wav" and g.children[2].params["source"] == str(src / "ir2.wav")
    w.remove_block()
    # 예전 방식 프리셋 블록 (파일 통째로): 가져오면 알아서 한 블록 프리셋으로 · 못 펼치는 파일은 그대로 통째로
    w.add_block("preset")
    NEXT_OPEN[:] = [str(src / "spk.txt")]
    w.import_preset()
    assert w._block().kind == "group" and w._block().params["source"].startswith("spk") and "Include: imported" not in chains_txt()
    w.remove_block()
    (src / "dev.txt").write_text("Device: Speakers\nPreamp: -2 dB\n", "utf-8")
    w.add_block("preset")
    NEXT_OPEN[:] = [str(src / "dev.txt")]
    w.import_preset()
    assert w._block().kind == "preset" and "Include: imported\\dev\\dev.txt" in chains_txt()
    assert "통째로" in w.ed_preset_note.text() and not w.ed_preset_expand.isVisibleTo(w)
    w.remove_block()

    # VST: 추가 (설정 폴더로 복사 · 업믹서면 배치 자동) · 편집 결과 · 건너뛰기
    plug = TMP / "myplugs" / "Up.vst3" / "Contents" / "x86_64-win"
    plug.mkdir(parents=True)
    (plug / "Up.vst3").write_bytes(b"MZ")
    engine_ctl.vst_info = lambda path, timeout=30.0: engine_ctl.parse_vst_output(
        "name\tUpmixer\nkind\tVST3\nchannels\t2\t8\nlatency\t512\n")
    w.add_plugin(plug / "Up.vst3")
    b = w._block()
    assert b.kind == "vst" and b.params["name"] == "Upmixer" and b.params["layout"] == 0   # 장치 채널 모름/2채널 → 자동
    assert engine_ctl.LAYOUTS[pw.upmix_layout((2, 8), 8)][2] == "7.1" and pw.upmix_layout((2, 8), 2) == 0
    assert engine_ctl.LAYOUTS[pw.upmix_layout((2, 6), 8)][2] == "5.1" and pw.upmix_layout((2, 2), 8) == 0
    b.params["layout"] = pw.upmix_layout((2, 8), 8)
    w._changed()
    w._save_timer.stop(); w.apply(quiet=True)
    assert (CFG.parent / "plugins" / "Up.vst3" / "Contents" / "x86_64-win" / "Up.vst3").is_file()
    assert 'VSTPlugin: Library "' in chains_txt() and "Input Stereo Output 7.1" in chains_txt() and "512" in w.ed_vst_msg.text()
    w.editor_finished(b, "name\tUpmixer\nready\nstate\tQUJD\n")
    assert 'ChunkData "QUJD"' in chains_txt()
    # 편집 창이 열린 동안의 바로 적용 ('live' 줄) — 마지막 줄이 덜 써졌으면 건너뜀 · '바꾸면 바로 적용'을 끄면 닫을 때만
    live_out = TMP / "live.txt"
    live_out.write_bytes(b"name\tUpmixer\nready\nlive\tTElWRQ==\nlive\tTElWRTI=")
    w.chk_vst_live.setChecked(False)
    w._apply_live(b, live_out)
    assert b.params["chunk"] == "QUJD", "바로 적용 끔"
    w.chk_vst_live.setChecked(True)
    w._apply_live(b, live_out)
    assert b.params["chunk"] == "TElWRQ=="
    live_out.write_bytes(b"name\tUpmixer\nready\nlive\tTElWRQ==\nlive\tTElWRTI=\n")
    w._apply_live(b, live_out)
    w._save_timer.stop(); w.apply(quiet=True)
    assert b.params["chunk"] == "TElWRTI=" and 'ChunkData "TElWRTI="' in chains_txt()
    w.editor_finished(b, "name\tUpmixer\nlive\tTElWRTI=\nstate\tTElWRTI=\n")
    assert b.params["chunk"] == "TElWRTI="
    # 편집 창 명령: 엔진과 같은 채널 · 장치 소리 넣기
    assert engine_ctl.editor_io(0, 2) == (2, 2) and engine_ctl.editor_io(1, 2) == (2, 6)
    assert engine_ctl.editor_io(2, 8) == (2, 8) and engine_ctl.editor_io(4, 8) == (2, 8) and engine_ctl.editor_io(4, 2) == (2, 2)
    e = engine_ctl.PluginEntry("U", r"C:\p\U.vst3", "VST3", True, "", 1)
    real_exe = engine_ctl.vst_exe
    engine_ctl.vst_exe = lambda: Path(r"C:\x\DdkVst.exe")
    try:
        cmd = engine_ctl.editor_command(e, TMP / "ck.txt", feed="{abc}", device_channels=2)
        assert cmd[1:] == ["edit", r"C:\p\U.vst3", "-", "--io", "2", "6", "--feed", "{abc}"], cmd
        e.chunk, e.layout = "QUJD", 0
        cmd = engine_ctl.editor_command(e, TMP / "ck.txt")
        assert cmd[3] == "@" + str(TMP / "ck.txt") and cmd[4:] == ["--io", "2", "2"], cmd
    finally:
        engine_ctl.vst_exe = real_exe
    w.editor_finished(b, "error\tboom\n")
    assert "boom" in w.ed_vst_msg.text() and b.params["chunk"] == "TElWRTI="
    assert w.chk_bypass.isEnabled()
    w.chk_bypass.setChecked(True)
    assert "VSTPlugin" not in chains_txt() and "(VST bypassed)" in chains_txt()
    w.chk_bypass.setChecked(False)
    # 같은 블록에서 다른 플러그인으로 바꾸기: 블록 수 그대로, 이름·경로 바뀌고 이전 설정은 버림
    nb = len(w._chain().blocks)
    other = TMP / "Common" / "Other.vst3"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"MZ")
    engine_ctl.vst_info = lambda path, timeout=30.0: engine_ctl.parse_vst_output("name\tOther\nkind\tVST3\nchannels\t2\t2\n")
    w.add_plugin(other, b)
    assert len(w._chain().blocks) == nb and b.params["name"] == "Other" and b.params["chunk"] == "" and b.params["layout"] == 0
    w._save_timer.stop(); w.apply(quiet=True)
    assert "Other.vst3" in chains_txt() and "Up.vst3" not in chains_txt()

    # 그룹: 추가 · 안에 넣기 · 끌어서 안팎 옮기기 · 왼쪽 전원 버튼 · 그룹 끄면 한꺼번에
    n0 = len(w._chain().blocks)
    g = w.add_block("group")
    assert g.params["name"] == "그룹1" and w._block() is g and "그룹1  (0개)" in chains_txt()
    inner = w.add_block("basic", items=[chains.new_item("preamp", db=-7.0)])
    assert inner in g.children and w._block() is inner and "Preamp: -7 dB" in chains_txt()
    w.block_list.setCurrentRow(w._row_of(g))
    w.add_block("peq", filters=[chains.new_filter(fc=500.0, gain=2.0)])
    assert [x.kind for x in g.children] == ["basic", "peq"]
    top = w._chain().blocks
    w.drop_block(inner, None, top.index(g))              # 끌어서 그룹 밖 (그룹 바로 위)
    assert inner not in g.children and top.index(inner) == top.index(g) - 1
    w.drop_block(inner, g, 0)                            # 다시 그룹 안 맨 앞
    assert g.children[0] is inner
    w.drop_block(g, g, 0)                                # 그룹은 그룹 안에 못 들어감
    assert g in top
    # 그룹 안 그룹: 가져온 프리셋(그룹)을 직접 만든 그룹 안으로 — 목록 줄 가운데 · 그룹 설정 칸 둘 다
    pg = chains.Block.new("group", name="secs", source="secs")
    pg.children = [chains.Block.new("basic", items=[chains.new_item("preamp", db=-2.0)])]
    top.append(pg)
    w._fill_blocks(select=w._row_of(g))
    rg = bl.visualItemRect(bl.item(w._row_of(g)))
    assert bl.drop_target(rg.center().y(), pg)[:2] == (g, len(g.children)), "프리셋을 그룹 줄 가운데 = 그룹 안"
    w.show()
    app.processEvents()
    centre = w.detail.mapToGlobal(w.detail.rect().center())
    assert w._drag_group_target(pg, centre) is g
    w._drag_drop_outside(pg, centre)
    assert g.children[-1] is pg and pg not in top and w._row_of(pg) == w._row_of(g) + len(g.children)
    assert w.block_row_text(w._row_of(pg)).startswith("3)"), w.block_row_text(w._row_of(pg))
    assert "#   [" in chains_txt() and "프리셋 · secs" in chains_txt() and "Preamp: -2 dB" in chains_txt()
    w.block_list.setCurrentRow(w._row_of(pg))
    assert w._drag_group_target(g, centre) is None, "바깥 그룹을 자기 안 그룹으로는 못 넣음"
    w.drop_block(pg, None, len(top))
    top.remove(pg)
    w._fill_blocks(select=w._row_of(g))
    # 접기 ▾: 목록에서 안의 줄이 숨고, 그룹 설정엔 안의 블록이 한꺼번에
    nr = w.block_list.count()
    w.toggle_fold(g)
    assert w.block_list.count() == nr - 2 and "접힘" in w.block_list.itemWidget(w.block_list.item(w._row_of(g))).tag.text(), (nr, w.block_list.count(), len(g.children), w._folded, g.id)
    assert w._block() is g and len(w.grp_w.findChildren(BasicEditor)) == 1 and len(w.grp_w.findChildren(PeqEditor)) == 1
    w.toggle_fold(g)
    assert w.block_list.count() == nr
    # 끌어서 놓을 자리 계산 (줄 위·아래 절반 / 그룹 줄 가운데)
    bl = w.block_list
    rg = bl.visualItemRect(bl.item(w._row_of(g)))
    assert bl.drop_target(rg.center().y(), top[0])[:2] == (g, len(g.children)), "그룹 줄 가운데 = 그룹 안 끝"
    assert bl.drop_target(rg.top() + 1, top[0])[:2] == (None, top.index(g)), "그룹 줄 위쪽 = 그룹 앞"
    ri = bl.visualItemRect(bl.item(w._row_of(inner)))
    assert bl.drop_target(ri.top() + 1, top[0])[:2] == (g, 0)
    assert bl.drop_target(ri.top() + 1, g) is None, "그룹을 자기 안 줄에는 못 놓음"
    it = w.block_list.item(w._row_of(g))
    pwr = w.block_list.itemWidget(it).power
    assert pwr.isChecked()
    pwr.click()                                          # 그룹 끄기 → 안의 블록이 다 빠짐 · 회색
    w._save_timer.stop(); w.apply(quiet=True)
    assert not g.enabled and "Preamp: -7 dB" not in chains_txt() and "(off) 그룹1" in chains_txt()
    row_in = w.block_list.itemWidget(w.block_list.item(w._row_of(inner)))
    assert row_in.power.isChecked() and pw.theme.TEXT_OFF in row_in.label.styleSheet()
    w.block_list.itemWidget(w.block_list.item(w._row_of(g))).power.click()
    w._save_timer.stop(); w.apply(quiet=True)
    assert "Preamp: -7 dB" in chains_txt()
    w.block_list.setCurrentRow(w._row_of(g))
    w.remove_block()
    assert len(w._chain().blocks) == n0 and "그룹1" not in chains_txt()
    # 그래프 경계: 끌어서 크기 (저장) · 두 번 누르면 원래대로 · 블록 설정 크게 보기
    assert w.split.count() == 2 and w.split.handle(1).toolTip()
    w.toggle_big()
    assert w._big is not None and w.detail.parent() is not w._detail_host
    w.toggle_big()
    assert w._big is None and w.detail.parent() is w._detail_host

    # 되돌리기: 바로 전 상태로
    n = len(w._chain().blocks)
    rows = w.block_list.count()
    w.dsp.checks["crossfeed"].click()
    assert w.block_list.count() == rows, "크로스피드는 블록 목록이 아니라 DSP 탭에"
    assert len(w._chain().blocks) == n + 1 and "Copy: XL=R XR=L" in chains_txt()
    w._sync_spatial()
    assert st.spatial_on, "크로스피드 블록 → 개인화 창 미리 듣기 · 내보내기 · 폰도 크로스피드"
    w.undo()
    assert len(w._chain().blocks) == n and "Copy: XL=R XR=L" not in chains_txt() and not st.spatial_on

    # 장치 줄: SMSL (엔진 연결 안 됨) 에 PEQ → 다른 장치는 그대로
    w.add_chain(SMSL.id, SMSL.label)
    assert w._chain_pos() == 2 and w.block_list.count() == 0
    assert w.chain_cb.currentText().startswith("○") and "연결 안 됨" in w.dev_status_lb.text()
    assert w.btn_connect.text() == "장치 연결"
    pq = w.add_block("peq", filters=[chains.new_filter(fc=2000.0, gain=-3.0, q=2.0)])
    assert f"Device: {SMSL.id}" in chains_txt() and "Fc 2000 Hz" in chains_txt()
    pq.params["filters"][0]["fc"] = 2500.0
    w._editor_changed()
    assert "Fc 2500 Hz" in chains_txt()
    assert "xtc" not in chains.KIND_NAMES and "upmix" not in chains.KIND_NAMES and "channel" not in chains.KIND_NAMES
    w.toggle_chain()
    assert f"Device: {SMSL.id}" not in chains_txt() and "(off) chain" in chains_txt()
    w.toggle_chain()
    w.remove_chain()
    assert len(w.setup.chains) == 2 and "Fc 2500 Hz" not in chains_txt() and FAKE.calls[-1][0] != "detach"
    w.chain_cb.setCurrentIndex(0)

    # 직접 쓰기 + 적용 채널 R
    w.add_block("text")
    w.ed_text.setPlainText("Preamp: -1 dB")
    w.ed_text_apply.click()
    w._set_channels("R")
    t = chains_txt()
    assert "Channel: R\nPreamp: -1 dB" in t

    # 전역 EQ 끄기·켜기 · 저장된 상태로 다시 열기
    w.chk_on.setChecked(False)
    assert "Include: chains.txt" not in CFG.read_text("utf-8") and "꺼짐" in w.on_lb.text()
    w.chk_on.setChecked(True)
    assert "Include: chains.txt" in CFG.read_text("utf-8")
    kinds = [b.kind for b in w.setup.main_chain().blocks]
    w2 = pw.ProcessorWindow(w.cal)
    assert [b.kind for b in w2.setup.main_chain().blocks] == kinds
    w2.tray.shutdown()

    # 상태 파일 → 표시, 엔진이 안 읽으면 안내
    sd = CFG.parent.parent / "status"
    sd.mkdir(parents=True, exist_ok=True)
    (sd / f"{DEV.id.strip('{}')}_post-mix.txt").write_text(
        "device=VB-Audio Virtual Cable\nsampleRate=48000\nchannels=16\nloaded=2026-12-14 21:00:00\nerrors=0\n", "utf-8")
    w._applied_at = 0
    w._show_status()
    assert "48 kHz" in w.apply_lb.text() and "16채널" in w.apply_lb.text(), w.apply_lb.text()
    assert w._chain_title(w.setup.chains[1]).startswith("●") and w.chain_cb.itemText(0).startswith("●")
    assert "● CABLE In 16ch" in w.dev_status_lb.text(), w.dev_status_lb.text()
    w._applied_at = 4e9
    w._watch_left = 1
    w._check_status()
    assert "다음에 소리가 날 때" in w.apply_lb.text()
    assert w._chain_title(w.setup.chains[1]).startswith("◐")
    # ASIO 장치를 골랐는데 우리 드라이버로 재생이 온 적이 없으면 알림
    asio = engine_ctl.Device(id="{66CB9278-7132-426F-86FF-D4EBDEB9FA32}", name="USB DAC ASIO", connection="ASIO", attached=True, kind="asio")
    devs, chain = w.devices, w._chain
    w.devices = devs + [asio]
    w._chain = lambda: chains.Chain(asio.id, asio.label)
    w._applied_at = 0
    w._show_status()
    assert w.apply_lb.text().startswith("⚠ 이 ASIO") and "(DDALKKAK EQ)" in w.apply_lb.text()
    (sd / f"{asio.id.strip('{}').lower()}_post-mix.txt").write_text(
        f"device=USB DAC ASIO\nguid={asio.id}\nstage=post-mix\nsampleRate=48000\nchannels=2\nloaded=2026-12-14 21:00:00\nerrors=0\n", "utf-8")
    w._show_status()
    assert "⚠" not in w.apply_lb.text()
    w.devices, w._chain = devs, chain
    (sd / f"{asio.id.strip('{}').lower()}_post-mix.txt").unlink()

    # EQ 그래프: 체인 EQ + Auto EQ 만(점선) + (측정치가 있으면) 원래 · 바뀐 측정
    from app.core.fr import GRID
    import numpy as np
    w.update_graph()
    assert "eq_l" in w.plot._curves and "eq" not in w.plot._curves, "앞에서 넣은 R 만 -1 dB → 좌우 따로"
    assert abs((w.plot._curves["eq_l"].yData - w.plot._curves["eq_r"].yData).mean() - 1.0) < 1e-6
    assert "autoeq" in w.plot._curves, "Auto EQ 만 점선"
    assert "meas" not in w.plot._curves and "보정 전 · 후" in w.graph_note.text()
    assert "EQ · 모든 장치" in w.graph_title.text()
    for b in list(w.setup.main_chain().blocks):
        if b.kind == "text":
            w.setup.main_chain().blocks.remove(b)
    w._fill_blocks()
    w._changed()                                   # 저장 → 엔진으로 잰 그래프 (VST 블록이 있어서)
    w.update_graph()
    assert "VST 까지 포함해" in w.graph_note.text(), w.graph_note.text()
    assert "eq" in w.plot._curves and "eq_l" not in w.plot._curves
    eq = w.plot._curves["eq"].yData
    k1 = int(np.argmin(abs(GRID - 3000)))
    assert eq[k1] - eq[0] > 3.5 and eq[0] < -3.5, "Auto EQ 의 3 kHz +4 dB · 프리앰프 -4 dB 가 보임"
    st.measurement = np.zeros(len(GRID))
    st.notify("measurement")
    w.update_graph()
    assert "meas" not in w.plot._curves, "개인화 창에서 불러온 측정은 메인 그래프에 안 나옴"
    ast.measurement = np.zeros(len(GRID))
    ast.notify("measurement")
    w.update_graph()
    meas, after = w.plot._curves["meas"].yData, w.plot._curves["after"].yData
    pre = max(w_r for w_r in chains.chain_response(w.setup, w.setup.main_chain(), GRID, CFG.parent,
                                                   ).preamp.values())
    assert np.allclose(after, meas + eq - pre), "바뀐 측정 = 원래 + EQ (프리앰프 빼고)"
    assert "프리앰프" in w.graph_note.text()
    w.add_block("convolution")
    w.update_graph()
    assert "VST 까지 포함해" in w.graph_note.text()
    w.remove_block()
    ast.measurement = None
    ast.notify("measurement")
    w.update_graph()
    assert "meas" not in w.plot._curves

    # 전체 프리앰프: 노브 · 자동 (결과가 0 dB 를 넘는 만큼)
    w.pre_knob.dial.setValue(-25)
    assert w.setup.preamp_db == -2.5 and "Preamp: -2.50 dB" in chains_txt()
    w.chk_pre_auto.setChecked(True)
    assert w.setup.preamp_auto and abs(w.setup.preamp_db) < 0.01, "Auto EQ 가 이미 프리앰프로 내려서 넘는 게 없음"
    peq2 = w.add_block("peq", filters=[chains.new_filter(fc=1000.0, gain=12.0, q=1.0)])
    assert w.setup.preamp_db < -7.0 and "(auto)" in chains_txt(), w.setup.preamp_db
    w.remove_block()
    w.chk_limiter.setChecked(True)
    assert w.setup.limiter and "Limiter: Ceiling -0.1" in chains_txt()
    w.chk_limiter.setChecked(False)
    assert not w.setup.limiter and "Limiter" not in chains_txt()
    w.chk_pre_auto.setChecked(False)
    w.pre_knob.dial.setValue(0)
    assert "master preamp" not in chains_txt()
    assert peq2 not in w.setup.main_chain().blocks

    # Auto EQ 블록: PEQ로 꺼내기 (같은 소리) · 요약
    w.block_list.setCurrentRow(w._row_of(next(b for b in w.setup.main_chain().blocks if b.kind == "profile")))
    assert "Auto EQ" in w.detail.title_lb.text() and [f["gain"] for f in w.ed_ae_flt.filters] == [4.0] \
        and not w.ed_ae_list.isVisibleTo(w), "txt 대신 바로 고치는 표"
    ae = w._block()
    w.extract_peq()
    gx = w._block()
    assert ae not in chains.leaves(w._chain().blocks) and gx.enabled and gx.kind == "group" \
        and any(x.kind == "peq" for x in gx.children), "그 자리에서 바뀜 (둘이 같이 안 남음)"
    py = chains.chain_response(w.setup, w.setup.main_chain(), GRID, CFG.parent)
    assert abs(py.db["L"][k1] - eq[k1]) < 0.05, "꺼낸 PEQ = 같은 소리"
    w.undo()
    assert next(b for b in w.setup.main_chain().blocks if b.kind == "profile").enabled

    # 트레이: 단축키 동작 · 프로필 돌리기
    from app.core.profile import profile_path
    names = ["a", "b"]
    pw.list_profiles = lambda: [profile_path(n) for n in names]
    pw.named_profile_text = lambda n: f"Preamp: -{len(n)} dB\n"
    w.tray.cycle_profile()
    assert w.current_profile() == "a" and "Include: profiles\\a.txt" in chains_txt()
    w.tray.cycle_profile()
    w.tray.cycle_profile()
    assert w.current_profile() == chains.LIVE and "Fc 3000" in chains_txt()
    w.tray.toggle_eq()
    assert not w.setup.enabled and not w.chk_on.isChecked()
    w.tray.toggle_eq()
    w.tray.toggle_bypass()
    assert w.setup.vst_bypass and w.chk_bypass.isChecked()
    w.tray._build_menu()
    texts = [a.text() for a in w.tray.menu.actions()]
    assert any("전역 EQ" in x for x in texts) and any("개인화 보정" in x for x in texts), texts

    # 연결 해제 (블록은 남음) · UAC 취소 · 방식 (설정) · 장치 빼기 · 제거
    w._fill_chains(select=1)
    w.add_block("basic")
    w.connect_selected()
    assert FAKE.calls[-1] == ["detach", DEV.id] and not w._device(DEV.id).attached
    assert len(w.setup.chains) == 2 and w.chain_cb.currentText().startswith("○") and w.btn_connect.text() == "장치 연결"
    FAKE.cancel = True
    w.connect_selected()
    assert "취소" in w.apply_lb.text()
    FAKE.cancel = False
    sp = sdlg.EnginePanel(w)
    assert "설치됨" in sp.engine_lb.text() and not sp.btn_install.isVisibleTo(sp)
    sp.mode_cb.setCurrentIndex(2)
    sp.mode_cb.activated.emit(2)
    w.connect_selected()
    assert FAKE.calls[-1] == ["attach", DEV.id, "lfx-gfx"]
    w._fill_chains(select=1)
    w.remove_chain()
    assert FAKE.calls[-1] == ["detach", DEV.id] and w.chain_cb.count() == 4
    sp.uninstall()
    assert FAKE.calls[-1] == ["uninstall"] and not w.info.installed
    warns = [x for x in LOG if x[0] == "warn"]
    assert not warns, warns
    w.tray.shutdown()


def test_quick_panel_autoeq():
    """오른쪽 빠른 칸: '기기 찾기' → 측정 창 → 타겟 창 → Auto EQ 블록이 켜지고 필터가 생김. 접기 상태는 기억."""
    import numpy as np
    from app.core.fr import GRID
    from app.core import ui_prefs
    w = pw.ProcessorWindow()
    _sync(w)
    q = w.quick
    assert not hasattr(q, "target_cb"), "타겟은 측정을 불러온 다음 창에서"
    q.set_open(False)
    assert not q.is_open() and ui_prefs.get("quick_panel_open") is False
    q.set_open(True)
    meas = TMP / "meas.txt"
    curve = 6 * np.exp(-((np.log2(GRID / 3000)) ** 2) / 0.3)
    meas.write_text("\n".join(f"{f:.2f} {v:.3f}" for f, v in zip(GRID, curve)), "utf-8")
    for b in w.setup.main_chain().blocks:
        b.enabled = False
    asked = []
    w.autoeq().device_tab.ask_target = lambda p, st, kind, spec: asked.append((kind, spec.name))
    modes = []
    w.autoeq().device_tab.open_squig = lambda *a, **k: (modes.append(k.get("mode")), ([str(meas)], None))[1]
    assert not hasattr(q, "search_ed"), "검색은 빠른 칸 안이 아니라 창에서"
    q.btn_search.click()
    assert modes == ["meas"]
    assert len(asked) == 1 and asked[0][0] is None and "DF" in asked[0][1], asked
    st = w.ae.state
    assert st.measurement is not None and st.device_fit, "AutoEQ 가 필터를 만듦"
    ae = next(b for _c, b in w.setup.blocks("profile"))
    assert ae.enabled and w._block() is ae and w.cal is None
    w.tray.shutdown()


def _curve_file(name, fc):
    import numpy as np
    from app.core.fr import GRID
    p = TMP / name
    p.write_text("\n".join(f"{f:.2f} {v:.3f}" for f, v in zip(GRID, 6 * np.exp(-((np.log2(GRID / fc)) ** 2) / 0.3))), "utf-8")
    return str(p)


def test_autoeq_blocks_own_measurement():
    """Auto EQ 는 블록마다 자기 측정: 그룹 밖에 생김 · 측정부터 고름 · 지우기 · 되돌리기 · 저장 · 개인화 프로필은 따로 가져옴."""
    import numpy as np
    from app.core.profile import Profile, save_profile
    global_list, global_text = pw.list_profiles, pw.named_profile_text
    from app.core import profile as prof
    pw.list_profiles, pw.named_profile_text = prof.list_profiles, NAMED_TEXT
    w = pw.ProcessorWindow()
    _sync(w)
    cfg = TMP / "own" / "config" / "config.txt"
    cfg.parent.mkdir(parents=True)
    (cfg.parent / "profile.txt").write_text("# ksc75\nPreamp: -6 dB\nFilter 1: ON PK Fc 154 Hz Gain -1.3 dB Q 0.80\n", "utf-8")
    w.info = engine_ctl.EngineInfo(True, "C:\\x", str(cfg), 1)
    w.setup = chains.Setup()
    w._fill_chains(select=0)
    txt = lambda: (cfg.parent / "chains.txt").read_text("utf-8")
    picks = []
    asked = []
    w.autoeq().device_tab.ask_target = lambda p, st, kind, spec: asked.append((kind, spec.is_moa, spec.is_df))
    w.autoeq().device_tab.open_squig = lambda *a, **k: (picks.append(k.get("mode")), NEXT.pop(0) if NEXT else None)[1]
    NEXT = []

    # 그룹 안의 블록을 고른 채로 Auto EQ 추가 → 그룹 밖(바로 아래) · 측정 고르기 창부터 · 취소하면 빈 채로 (예전 ksc75 안 딸려옴)
    g = w.add_block("group")
    inner = w.add_block("basic")
    assert inner in g.children
    top = w._chain().blocks
    b = w.add_block("profile")
    assert top == [g, b] and w._block() is b and picks == ["meas"]
    assert b.params["ae"] == {} and "측정을 고르세요" in b.label()
    assert "Include" not in txt() and "Fc 154" not in txt(), txt()
    assert w.ed_ae_meas.text() == "측정 고르기…" and not w.ed_ae_clear.isVisibleTo(w) and not w.ed_profile_row.isVisibleTo(w)
    w.update_graph()
    assert "meas" not in w.plot._curves

    # 측정 고르기 → 필터 · 그래프
    NEXT.append(([_curve_file("A.txt", 3000)], None))
    w.load_measurement()
    assert b.label() == "Auto EQ · A" and b.params["ae"]["graph"] and "Filter" in txt()
    w.update_graph()
    assert "meas" in w.plot._curves and "after" in w.plot._curves and w.ed_ae_clear.isVisibleTo(w)
    a_text = b.params["ae"]["text"]
    # 두 번째 Auto EQ: 자기 측정을 따로 · 첫 블록은 그대로
    w.block_list.setCurrentRow(w._row_of(g))
    NEXT.append(([_curve_file("B.txt", 600)], None))
    b2 = w.add_block("profile")
    assert top == [g, b2, b] and b2.label() == "Auto EQ · B" and b.params["ae"]["text"] == a_text != b2.params["ae"]["text"]
    w.block_list.setCurrentRow(w._row_of(b))
    w.open_autoeq()
    assert w.ae.state.measurement_files[0].endswith("A.txt"), "자세히 = 고른 블록의 측정"
    w.block_list.setCurrentRow(w._row_of(b2))
    assert w.ae.state.measurement_files[0].endswith("B.txt"), "창이 떠 있으면 고른 블록을 따라감"
    assert b.params["ae"]["text"] == a_text
    # 지우기 → 필터 · 그래프에서 빠짐 · 되돌리기
    w.remove_block()
    assert not w.ae.isVisible() and top == [g, b]
    w.block_list.setCurrentRow(w._row_of(b))
    w.ed_ae_clear.click()
    w.update_graph()
    assert b.params["ae"] == {} and "Filter" not in txt() and "meas" not in w.plot._curves
    w.undo()
    b = next(b for _c, b in w.setup.blocks("profile"))
    assert b.params["ae"]["text"] == a_text and "Filter" in txt()
    b.enabled = False
    w._fill_blocks()
    w.update_graph()
    assert "meas" not in w.plot._curves, "꺼진 Auto EQ 의 측정은 안 그림"
    b.enabled = True
    w.apply(quiet=True)
    assert chains.load(w.info).to_json() == w.setup.to_json(), "측정까지 저장"

    # 개인화 프로필 가져오기: 메뉴에서 따로 · 그룹 밖 · 측정은 그래프에 안 그림
    save_profile(Profile(name="내 ksc75", device_fit=[Biquad("PK", 900, 3.0, 1.0)], measurement_db=[0.0] * 480))
    b.enabled = False
    w._fill_blocks(select=w._row_of(g))
    m = w._add_menu()
    acts = {a.text(): a for a in m.actions()}
    assert "Auto EQ…" in acts and "개인화 보정 프로필" in acts
    sub = acts["개인화 보정 프로필"].menu()
    next(a for a in sub.actions() if a.text() == "내 ksc75").trigger()
    p = w._block()
    assert p.label() == "개인화 · 내 ksc75" and p in w._chain().blocks and "Include: profiles" in txt()
    assert w.ed_profile_row.isVisibleTo(w) and not w.ed_ae_row.isVisibleTo(w) and w.detail.title_lb.text() == "개인화 보정 프로필"
    assert w.ed_ae_flt.filters[0]["gain"] == 3.0 and len(picks) == 3, "측정 고르기 창은 안 뜸"
    w.update_graph()
    assert "meas" not in w.plot._curves and np.max(w.plot._curves["autoeq"].yData) > -0.5
    st = w._phone_state()
    assert st.profile_name == "내 ksc75" and st.all_filters()
    # 개인화 창에서 여는 것은 메인에 영향 없음 · 기기 보정 단계가 있음
    before = txt()
    assert w.calibration().open_profile_path(str(prof.profile_path("내 ksc75"))) and w.state.measurement is not None
    w.apply(quiet=True)
    w.update_graph()
    assert txt() == before and "meas" not in w.plot._curves
    assert w.cal.tabs.widget(0) is w.cal.device_tab and w.cal.device_tab.btn_meas_clear.isEnabled()
    w.cal.device_tab.btn_meas_clear.click()
    assert w.state.measurement is None and not w.state.device_fit and not w.cal.device_tab.btn_meas_clear.isEnabled()
    w.cal.hide()
    w.tray.shutdown()
    pw.list_profiles, pw.named_profile_text = global_list, global_text


def test_squig_enter():
    """측정 검색 칸에서 Enter = 검색 (전엔 기본 단추 '목록 새로 받기'가 눌려 목록이 비었음)."""
    from types import SimpleNamespace as NS
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from app.core.squig import SquigDB, SquigPhone
    from app.ui.squig_dialog import SquigDialog
    db = SquigDB("Earphones Archive (IEMs)", "u", "5128", "/", "https://x/")
    phones = [SquigPhone(db, "Moondrop", "Blessing 3", "Moondrop Blessing 3", key="moondropblessing3")]
    forced = []
    ix = NS(blocked=set(), cache=TMP, dbs=[db], failed=[], mark_blocked=lambda d: None, phones=lambda: phones,
            progress=lambda: (1, 1, 0, True), start=lambda force=False: forced.append(force), version=1)
    d = SquigDialog(None, "5128", None, index=ix)
    d.show()
    d.search_ed.setText("blessing")
    QTest.keyClick(d.search_ed, Qt.Key.Key_Return)
    app.processEvents()
    assert d.table.rowCount() == 1 and True not in forced and d.isVisible(), (d.table.rowCount(), forced)
    assert d.table.item(0, 3).text() == "이어폰", "사이트 이름의 (IEMs) 로 종류를 앎"
    d.close()


def test_target_after_measurement():
    """측정을 불러온 다음 타겟: 이어폰 = Harman 2025 MoA, 헤드폰 · 모름 = 5128 DF. 고른 대로 · 다시 불러오면 쓰던 타겟."""
    from types import SimpleNamespace as NS
    from app.core.squig import SquigDB, SquigPhone
    from app.ui import tab_device as td
    db = lambda t: SquigDB("s", "u", t, "/", "https://x/")
    assert [db(t).known_kind for t in ("IEMs", "Headphones", "Earbuds", "5128", "")] == ["IEM", "HP", "IEM", None, None]
    site = lambda s, f="/": SquigDB(s, "u", "5128", f, "https://x/")   # 분류 칸이 '5128' 뿐 → 사이트 이름으로
    assert [site("Earphones Archive (IEMs)").known_kind, site("Earphones Archive (headphones)", "/headphones/").known_kind,
            site("Earphones Archive (headphones)").known_kind, site("listener", "/5128/").known_kind] == ["IEM", "HP", "HP", None]
    w = pw.ProcessorWindow()
    _sync(w)
    w.setup = chains.Setup()
    w._fill_chains(select=0)
    dt = w.autoeq().device_tab
    st = dt.state
    f = _curve_file("T.txt", 3000)
    kinds, answer = [], [None]
    dt.ask_target = lambda p, s, kind, spec: (kinds.append((kind, spec.kind, spec.is_moa)), answer[0])[1]

    def load(t):
        kinds.clear()
        dt._squig_source = lambda p: "기기"
        dt.open_squig = lambda *a, **k: ([f], NS(db=db(t)) if t is not None else None)
        w.setup = chains.Setup()
        w._fill_chains(select=0)
        w.add_block("profile")
        return kinds[0], st.target
    k, t = load("IEMs")
    assert k == ("IEM", "IEM", True) and t.is_moa and "MoA" in t.name and st.device_fit
    k, t = load("Headphones")
    assert k == ("HP", "HP", False) and t.is_df and st.kind == "HP" and st.device_fit
    for x in ("5128", None):
        k, t = load(x)
        assert k[0] is None and t.is_df and not t.is_moa, (x, k, t.name)
    assert db("5128").kind_label == "종류 모름" and db("IEMs").kind_label == "이어폰", "목록의 종류 = 타겟 창의 종류"
    kinds.clear()                                       # 사이트가 안 적어 둔 측정 + 창에서 '이어폰'으로 거름 → 이어폰
    dt.open_squig = lambda *a, **k: ([f], NS(db=db("5128")), "IEM")
    w.setup = chains.Setup()
    w._fill_chains(select=0)
    w.add_block("profile")
    assert kinds[0][0] == "IEM", kinds
    # 창에서 직접 고름 → 그 타겟 · 같은 종류로 측정만 바꾸면 쓰던 타겟을 먼저
    c2 = next(s for s in st.targets[("5128", "IEM")] if s.is_moa and "C2" in s.name)
    answer[0] = ("IEM", c2)
    _k, t = load("IEMs")
    assert t is c2 and "C2" in w._block().params["ae"]["graph"]["label"]
    answer[0] = None
    w.load_measurement()
    assert st.target.name == c2.name
    # 실제 창: 종류를 바꾸면 기본 타겟이 바뀜
    from PySide6.QtWidgets import QDialog, QComboBox
    seen = {}
    old = QDialog.exec

    def fake_exec(d):
        kc, tc = d.findChildren(QComboBox)[:2]
        seen["iem"] = tc.currentText()
        kc.setCurrentIndex(1)
        seen["hp"] = tc.currentText()
        kc.setCurrentIndex(2)
        seen["none"] = tc.currentText()
        return 1
    QDialog.exec = fake_exec
    try:
        got = td.ask_target_dialog(w, st, "IEM", td.default_target(st, "IEM"))
    finally:
        QDialog.exec = old
    assert "MoA" in seen["iem"] and "(기본)" in seen["iem"] and "DF" in seen["hp"] and "DF" in seen["none"], seen
    assert got[0] is None and got[1].is_df
    w.tray.shutdown()


def test_multi_select():
    """Ctrl+클릭으로 여러 개 · 같이 켜고 끄기 · 묶기 · 끌기 · 지우기 · 되돌리기."""
    from PySide6.QtCore import Qt, QPoint
    from PySide6.QtTest import QTest
    w = pw.ProcessorWindow()
    _sync(w)
    w.info = engine_ctl.EngineInfo(True, "C:\\x", str(TMP / "multi" / "config" / "config.txt"), 1)
    w.setup = chains.Setup()
    top = w.setup.main_chain().blocks
    names = [chains.Block.new("text", text=f"# {n}") for n in "abcde"]
    top += names
    a, b, c, d, e = names
    w._fill_chains(select=0)
    w.apply(quiet=True)
    w.show()
    app.processEvents()
    bl = w.block_list

    def click(x, mod=Qt.KeyboardModifier.NoModifier):
        r = bl.visualItemRect(bl.item(w._row_of(x)))
        QTest.mouseClick(bl.viewport(), Qt.MouseButton.LeftButton, mod, QPoint(r.right() - 60, r.center().y()))
    ctrl, shift = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier
    click(a)
    assert w._multi_blocks() == [] and w._block() is a and not w.multi_w.isVisible()
    click(c, ctrl)
    click(d, ctrl)
    assert w._multi_blocks() == [a, c, d] and w.multi_w.isVisible() and w.detail.title_lb.text() == "블록 3개"
    assert not w.editors["text"].isVisible() and not w.ch_chip.isVisible()
    click(d, ctrl)
    assert w._multi_blocks() == [a, c]
    # 전원 하나를 누르면 같이 · 고른 것은 그대로
    bl.itemWidget(bl.item(w._row_of(c))).power.click()
    assert not a.enabled and not c.enabled and b.enabled and w._multi_blocks() == [a, c]
    w.btn_multi_on.click()
    assert a.enabled and c.enabled and w._multi_blocks() == [a, c]
    # 끌기: 고른 것 하나를 잡아 맨 아래로
    r = bl.visualItemRect(bl.item(w._row_of(e)))
    assert bl.drop_target(r.bottom() - 1, a)[:2] == (None, 5)
    w.drop_block(a, None, 5)
    assert top == [b, d, e, a, c] and w._multi_blocks() == [a, c]
    w.move_block(-1)
    assert top == [b, d, a, c, e]
    click(b)
    assert w._block() is b and w._multi_blocks() == [] and w.editors["text"].isVisible() and not w.multi_w.isVisible()
    click(a, shift)
    assert w._multi_blocks() == [b, d, a]
    g = w.group_selected()
    assert top == [g, c, e] and g.children == [b, d, a] and w._block() is g and w._multi_blocks() == []
    # 그룹과 다른 블록을 같이 → 그룹을 자기 안으로는 못 놓음 · 다른 그룹 안으로는 같이
    click(c, ctrl)
    assert w._multi_blocks() == [g, c]
    assert bl.drop_target(bl.visualItemRect(bl.item(w._row_of(g))).center().y(), c) is None \
        or bl.drop_target(bl.visualItemRect(bl.item(w._row_of(g))).center().y(), c)[0] is not g
    w.drop_block(c, g, 0)
    assert top == [g, c, e], "안 옮겨짐"
    click(c)
    click(e, ctrl)
    w.drop_block(e, g, 1)
    assert top == [g] and g.children == [b, c, e, d, a] and w._multi_blocks() == [c, e]
    w.remove_block()
    assert g.children == [b, d, a] and w._multi_blocks() == []
    w.undo()
    assert len(w._chain().blocks[0].children) == 5
    w.tray.shutdown()


def test_rename_and_indent():
    """연필로 이름 바꾸기 (비우면 자동) · 그룹1, 그룹2 · 그룹 안은 첫 단계만 밀림."""
    from PySide6.QtCore import QPoint
    w = pw.ProcessorWindow()
    _sync(w)
    w.setup = chains.Setup()
    w._fill_chains(select=0)
    g1 = w.add_block("group")
    g2 = chains.Block.new("group", name=w._new_group_name(w._chain()))
    g1.children.append(g2)
    assert g1.params["name"] == "그룹1" and g2.params["name"] == "그룹2" and w._new_group_name(w._chain()) == "그룹3"
    t1, t2 = chains.Block.new("text", text="# 하나"), chains.Block.new("text", text="# " + "아주 긴 이름 " * 20)
    g1.children.append(t1)
    g2.children.append(t2)
    w._fill_blocks(select=0)
    w.show()
    app.processEvents()
    row = lambda b: w.block_list.itemWidget(w.block_list.item(w._row_of(b)))
    x = lambda b: row(b).power.mapTo(w.block_list, QPoint(0, 0)).x()
    assert x(t1) >= x(g1) + 14, "그룹 안의 전원 버튼이 그룹보다 오른쪽"
    assert row(t2).box.x() == row(t1).box.x() == row(g2).box.x() > row(g1).box.x(), "더 깊어도 첫 단계만큼만"
    p = row(t2).pencil
    assert p.isVisible() and p.mapTo(w.block_list, QPoint(p.width(), 0)).x() <= w.block_list.width(), "긴 이름에도 연필이 보임"
    ask, old = [], pw.QInputDialog.getText
    answer = ["내  블록\n이름", True]
    pw.QInputDialog.getText = lambda *a, **k: (ask.append(k["text"]), tuple(answer))[1]
    try:
        row(t1).pencil.click()
        assert ask == ["직접 쓰기 · # 하나"] and t1.label() == "내 블록 이름"
        assert w.block_row_text(w._row_of(t1)).endswith("내 블록 이름")
        assert chains.Setup.from_json(w.setup.to_json()).main_chain().blocks[0].children[1].label() == "내 블록 이름"
        answer[0] = ""
        row(t1).pencil.click()
        assert "title" not in t1.params and t1.label() == "직접 쓰기 · # 하나"
        answer[:] = ["거실", True]
        row(g1).pencil.click()
        assert g1.params["name"] == "거실" and g1.label() == "거실  (2개)"
        answer[:] = ["취소", False]
        row(g1).pencil.click()
        assert g1.params["name"] == "거실"
    finally:
        pw.QInputDialog.getText = old
    w.tray.shutdown()


def test_edit_filters_in_place():
    """Auto EQ · 개인화 필터를 블록 설정 표에서 바로 고침 → 블록 / 원본 프로필 파일에 저장 · 되돌리기 · 개인화 창과 맞춤 · 물어보기."""
    from PySide6.QtWidgets import QDoubleSpinBox
    from app.core import profile as prof
    from app.core.calibration import EarOffsets
    from app.core.profile import Profile, save_profile, load_profile, profile_path
    from app.core.targets import Pref, MOA_AVG
    from app.state import AppState
    global_list, global_text = pw.list_profiles, pw.named_profile_text
    pw.list_profiles, pw.named_profile_text = prof.list_profiles, NAMED_TEXT
    w = pw.ProcessorWindow()
    _sync(w)
    cfg = TMP / "edit" / "config" / "config.txt"
    cfg.parent.mkdir(parents=True)
    w.info = engine_ctl.EngineInfo(True, "C:\\x", str(cfg), 1)
    w.setup = chains.Setup()
    w._fill_chains(select=0)
    w.apply(quiet=True)
    w._history = w._history[-1:]
    txt = lambda: (cfg.parent / "chains.txt").read_text("utf-8")
    ptxt = lambda n: (cfg.parent / "profiles" / f"{n}.txt").read_text("utf-8")
    spin = lambda suffix, row=0: [s for s in w.ed_ae_flt.findChildren(QDoubleSpinBox) if s.suffix() == suffix][row]

    # ---- Auto EQ: 표에서 고치면 그 블록에
    dt = w.autoeq().device_tab
    dt.ask_target = lambda *a: None
    dt.open_squig = lambda *a, **k: ([_curve_file("E.txt", 3000)], None)
    b = w.add_block("profile")
    n = len(b.params["ae"]["state"]["device_fit"])
    assert len(w.ed_ae_flt.filters) == n > 0 and w.ed_ae_flt.isVisibleTo(w) and not w.ed_ae_reset.isVisibleTo(w)
    auto = b.params["ae"]["text"]
    sp = spin(" dB")
    sp.setValue(sp.value() - 2.0)
    assert spin(" dB") is sp, "고치는 중에 표가 다시 만들어지지 않음"
    assert b.params["ae"]["text"] != auto and b.params["ae"]["text"].splitlines()[3] in txt() and w.ed_ae_reset.isVisibleTo(w)
    assert dt.state.device_fit[0].gain == sp.value() and dt.state.hand_edited, "Auto EQ 창도 같은 값"
    w.ed_ae_flt.add_filter(fc=500.0, gain=1.5)
    assert len(b.params["ae"]["state"]["device_fit"]) == n + 1 and "Fc 500 Hz Gain 1.5" in txt()
    # 타겟을 바꾸면 물어봄: 아니요 = 고친 필터 그대로
    old_q, asked = pw.QMessageBox.question, []
    from app.ui import common
    try:
        common.QMessageBox.question = lambda *a, **k: (asked.append(a[1]), pw.QMessageBox.StandardButton.No)[1]
        spec = next(s for s in dt.state.target_list if s.is_df and not s.is_moa) if dt.state.target.is_moa else \
            next(s for s in dt.state.target_list if s.is_moa)
        dt._choose_target(spec)
        assert len(asked) == 1 and dt.state.target is spec and "Fc 500 Hz Gain 1.5" in txt(), asked
        common.QMessageBox.question = lambda *a, **k: pw.QMessageBox.StandardButton.Yes
        dt._fit()
        assert "Fc 500 Hz Gain 1.5" not in txt() and not dt.state.hand_edited
    finally:
        common.QMessageBox.question = old_q
    w.undo()
    b = w._block()
    assert "Fc 500 Hz Gain 1.5" in txt() and any(f["fc"] == 500.0 for f in w.ed_ae_flt.filters)
    w.ed_ae_reset.click()
    assert "Fc 500 Hz" not in txt() and not w.ed_ae_reset.isVisibleTo(w)
    # 그래프의 '측정 지우기'
    w.update_graph()
    assert w.btn_graph_clear.isVisibleTo(w)
    g = w.add_block("text", text="# 다른 블록")
    assert w._block() is g
    w.btn_graph_clear.click()
    w.update_graph()
    assert b.params["ae"] == {} and not w.btn_graph_clear.isVisibleTo(w) and "meas" not in w.plot._curves
    w._chain().blocks.clear()
    w._fill_blocks()

    # ---- 개인화 프로필: 고치면 원본 파일도 · 되돌리면 파일도
    save_profile(Profile(name="원본", device_fit=[Biquad("PK", 900, 3.0, 1.0, "기기 보정")], measurement_source="내 측정",
                         ear=EarOffsets({"6k": -2.0}), pref=Pref(*MOA_AVG)))
    p = w.add_personal("원본")
    path = profile_path("원본")
    rows = w.ed_ae_flt.filters
    assert [f["layer"] for f in rows] == ["dev", "rest"] and abs(rows[1]["gain"] + 2.0) < 1e-6, rows
    before = ptxt("원본")
    spin(" dB", 0).setValue(5.0)
    f1 = load_profile(path)
    assert f1.device_fit[0].gain == 5.0 and f1.hand["rest"] is None and f1.ear.gains["6k"] == -2.0 and f1.measurement_source == "내 측정"
    assert "Gain 5.0 dB" in ptxt("원본")
    spin(" dB", 1).setValue(-4.0)                        # 개인화 필터도 바로
    f2 = load_profile(path)
    assert f2.hand["rest"][0]["gain"] == -4.0 and f2.ear.gains["6k"] == -2.0 and "Gain -4.0 dB" in ptxt("원본")
    st = w._phone_state()
    assert sorted(f.gain for f in st.all_filters()) == [-4.0, 5.0], "폰 · 내보내기도 같은 값"
    # 개인화 창에 열려 있으면 거기도 · 값이 바뀌면 물어봄
    cal = w.calibration()
    assert cal.open_profile_path(str(path)) and cal.state.rest_manual is not None
    spin(" dB", 0).setValue(6.0)
    assert cal.state.device_fit[0].gain == 6.0 and not cal._dirty
    cal.state.ear.gains["6k"] = -3.0
    assert cal.state.rest_changed()
    asked.clear()
    try:
        common.QMessageBox.question = lambda *a, **k: (asked.append(1), pw.QMessageBox.StandardButton.Yes)[1]
        cal.edit_guard.check()
    finally:
        common.QMessageBox.question = old_q
    assert asked and cal.state.rest_manual is None and any(abs(f.gain + 3.0) < 1e-6 for f in cal.state.all_filters())
    cal._dirty = False
    cal.hide()
    for _ in range(3):
        w.undo()
    assert load_profile(path).device_fit[0].gain == 3.0 and not load_profile(path).hand and ptxt("원본") == before, "파일까지 되돌림"
    assert [f["gain"] for f in w.ed_ae_flt.filters] == [3.0, rows[1]["gain"]] or len(w.ed_ae_flt.filters) == 2
    assert p.params["profile"] == "원본"
    # 상태: 저장 · 불러오기 왕복
    s1 = AppState()
    s1.set_filter_rows([("dev", Biquad("PK", 100, 1, 1)), ("rest", Biquad("PK", 200, 2, 1))])
    s2 = AppState()
    s2.apply_profile(Profile.from_dict(s1.to_profile().to_dict()))
    assert [f.fc for f in s2.all_filters()] == [100, 200] and s2.hand_edited and not s2.rest_changed()
    assert [f.fc for f in s2.all_filters(layers={"device": True, "pref": False, "ear": True, "balance": True})] == [100]
    w.tray.shutdown()
    pw.list_profiles, pw.named_profile_text = global_list, global_text


def test_pick_blocks_in_event_loop():
    """블록 고르기: 종류마다 하나씩 실제 이벤트 루프에서 왔다 갔다 (측정 지우기 뒤 포함) — 오류 창이 뜨면 안 됨."""
    import random
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtTest import QTest
    w = pw.ProcessorWindow()
    _sync(w)
    cfg = TMP / "pick" / "config" / "config.txt"
    cfg.parent.mkdir(parents=True)
    w.info = engine_ctl.EngineInfo(True, "C:\\x", str(cfg), 1)
    w.setup = chains.Setup()
    w._fill_chains(select=0)
    w.resize(1400, 860)
    w.show()
    dt = w.autoeq().device_tab
    dt.ask_target = lambda *a: None
    dt.open_squig = lambda *a, **k: ([_curve_file("P.txt", 3000)], None)
    ae = w.add_block("profile")
    N = chains.Block.new
    g = N("group", name="g")
    g.children = [N(k) for k in ("peq", "basic", "geq", "text", *chains.DSP_KINDS)]
    w._chain().blocks += [N(k) for k in chains.KIND_NAMES if k not in ("group", "profile", *chains.DSP_KINDS)] + [g]
    w._fill_blocks(select=0)
    errs, seen, rnd, n = [], set(), random.Random(3), [0]
    old_hook, sys.excepthook = sys.excepthook, lambda et, ev, tb: errs.append(f"{et.__name__}: {ev}")

    def step():
        n[0] += 1
        i = rnd.randrange(w.block_list.count())
        r = w.block_list.visualItemRect(w.block_list.item(i))
        w.block_list.scrollToItem(w.block_list.item(i))
        r = w.block_list.visualItemRect(w.block_list.item(i))
        pt = r.center()
        QTest.mouseClick(w.block_list.viewport(), Qt.MouseButton.LeftButton, pos=pt)     # 진짜 클릭
        b = w._rows()[i][0]
        if w._block() is not b:
            errs.append(f"안 골라짐: {b.kind}")
        seen.add(b.kind)
        if b is ae:
            (w.clear_measurement if ae.params["ae"] else w.load_measurement)()
        if n[0] % 25 == 0:
            w.tabs.setCurrentIndex(1 - w.tabs.currentIndex())
            w.tabs.setCurrentIndex(0)
    tm = QTimer()
    tm.timeout.connect(step)
    tm.start(5)
    QTimer.singleShot(12000, app.quit)
    was = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)
    try:
        app.exec()
    finally:
        tm.stop()
        sys.excepthook = old_hook
        app.setQuitOnLastWindowClosed(was)
    assert not errs, errs[:5]
    assert n[0] > 100 and seen == set(chains.KIND_NAMES), (n, set(chains.KIND_NAMES) - seen)
    print("    고르기", n[0], "번")
    w.tray.shutdown()


def test_oratory_follows_rig():
    """oratory1990(GRAS) 측정을 고르면 장비 · 타겟이 GRAS Harman 으로, 장비 모르는 측정 · 지우기면 쓰던 장비로."""
    from app.core import squig
    from app.ui import tab_device as td
    w = pw.ProcessorWindow()
    _sync(w)
    w.setup = chains.Setup()
    w._fill_chains(select=0)
    dt = w.autoeq().device_tab
    st = dt.state
    f = _curve_file("O.txt", 3000)
    rigs = []
    dt.ask_target = lambda *a: None
    phone = [None]
    dt.open_squig = lambda p, rig, kind, mode: (rigs.append(rig), ([f], phone[0]))[1]
    ora = {k: squig.SquigPhone(db, "", "X 1", f"{k}/X 1") for k, db in squig.ORATORY_DBS.items()}
    other = squig.SquigPhone(squig.SquigDB("s", "u", "Headphones", "/", "https://x/"), "B", "N", "N")
    phone[0] = ora["over-ear"]
    b = w.add_block("profile")
    assert (st.rig, st.kind, st.target.name) == ("GRAS", "HP", "harman oe 2018") and st.device_fit
    assert "oratory1990 (AutoEq)" in st.measurement_source and "Squiglink" not in st.measurement_source
    assert "harman oe 2018" in b.params["ae"]["graph"]["label"]
    phone[0] = ora["in-ear"]
    w.load_measurement()
    assert (st.rig, st.kind, st.target.name) == ("GRAS", "IEM", "harman ie 2019v2")
    phone[0] = other                                     # 장비 표시 없음 → 원래 쓰던 5128
    w.load_measurement()
    assert (st.rig, st.kind) == ("5128", "HP") and st.target.is_df and rigs == ["5128"] * 3
    phone[0] = ora["over-ear"]
    w.load_measurement()
    assert st.rig == "GRAS"
    w.clear_measurement()
    assert st.rig == "5128" and st.measurement is None
    # 저장했다 다시 열어도 (자동으로 바뀐 걸 잊은 뒤에도) 쓰던 장비로
    w.load_measurement()
    dt._rig_before = None
    assert st.rig == "GRAS" and dt._own_rig() == "5128"
    st.select_rig("711")                                 # 직접 고른 장비는 그대로
    assert dt._own_rig() == "711"
    # 실제 타겟 창: 장비를 바꾸면 타겟도
    from PySide6.QtWidgets import QDialog, QComboBox
    st.select_rig("GRAS", "HP")
    old, seen = QDialog.exec, []

    def fake_exec(d):
        kc, tc, rc = d.findChildren(QComboBox)[:3]
        seen.extend([rc.currentText(), tc.currentText()])
        rc.setCurrentText("5128")
        seen.append(tc.currentText())
        return 1
    QDialog.exec = fake_exec
    try:
        kind, spec = td.ask_target_dialog(w, st, "HP", st.target)
    finally:
        QDialog.exec = old
    assert seen == ["GRAS", "harman oe 2018  (기본)", "5128 DF  (기본)"] and (spec.rig, spec.kind) == ("5128", "HP"), seen


def test_empty_editor_reused():
    """표를 비웠다 채웠다 해도 안내 글이 살아 있음 (측정 지우기 → 블록 고르기에서 'already deleted' 오류)."""
    from PySide6.QtCore import QEvent
    for ed, kind, key, item in ((PeqEditor(), "peq", "filters", chains.new_filter()),
                                (BasicEditor(), "basic", "items", {"type": "preamp", "on": True, "db": -3.0})):
        for rows in ([], [item], [], [], [item], []):
            ed.load(chains.Block.new(kind, **{key: [dict(r) for r in rows]}), ["L", "R"])
            app.sendPostedEvents(None, QEvent.Type.DeferredDelete)      # 실제 이벤트 루프처럼 미뤄 둔 삭제까지
            assert ed.empty_lb.isVisibleTo(ed) == (not rows)
        ed.deleteLater()


def test_gc_on_main_thread():
    """시그널이 이어진 일반 객체는 화면 스레드에서만 치워짐 (백그라운드에서 치우면 PySide 가 죽음)."""
    import gc
    import threading
    import time
    import weakref
    from PySide6.QtWidgets import QPushButton
    from app.ui import main_gc
    old, main_gc._timer = main_gc._timer, None
    tm = main_gc.install(app)
    try:
        assert not gc.isenabled() and main_gc.install(app) is tm
        tm.setInterval(10)
        btn, where = QPushButton(), []

        class R:
            def __init__(self):
                self.me = self

            def f(self, *_):
                pass
        n = gc.get_threshold()[0] + 50                     # 청소 기준을 넘게
        for _ in range(n):
            r = R()
            btn.clicked.connect(r.f)
            weakref.finalize(r, lambda: where.append(threading.current_thread())).atexit = False
        del r
        th = threading.Thread(target=lambda: [[[i] for i in range(5000)] for _ in range(200)], daemon=True)
        th.start()
        end = time.time() + 10
        while (len(where) < n or th.is_alive()) and time.time() < end:
            app.processEvents()
        assert len(where) == n and set(where) == {threading.main_thread()}, (len(where), set(where))
    finally:
        tm.stop()
        tm.deleteLater()
        main_gc._timer = old
        gc.enable()


def test_graph_points():
    """그래프에서 점 끌기: 주파수 · 게인, 휠 = Q, 두 번 누르기 = 추가, 오른쪽 = 끄기. 끌기 한 번 = 되돌리기 한 칸."""
    from PySide6.QtCore import Qt, QPointF
    from PySide6.QtTest import QTest
    w = pw.ProcessorWindow()
    _sync(w)
    w.info = engine_ctl.EngineInfo(True, "C:\\x", str(TMP / "pts" / "config" / "config.txt"), 1)
    w.setup = chains.Setup()
    w._fill_chains(select=0)
    w.apply(quiet=True)
    w._history = w._history[-1:]
    vb = w.plot.plotItem.vb
    w.add_block("text", text="# x")
    app.processEvents()
    assert vb.editor is None and "edit" not in w.plot._curves
    b = w.add_block("peq", filters=[chains.new_filter(fc=1000.0, gain=3.0), chains.new_filter(type="HP", fc=30.0)])
    w.update_graph()
    # 고른 블록 선은 없이 EQ 선 하나, 점은 EQ 선 위 (점 높이 = 게인 + 그 주파수에서 다른 블록 · 프리앰프가 더하는 양)
    sh = w.points._shift
    assert w.points.rest is not None and "edit" not in w.plot._curves
    assert vb.editor is w.points and w.points.points_xy()[0] == (3.0, 3.0 + sh(1000)) and w.points.points_xy()[1][1] == sh(30)
    w.points.merge_with(w.points._last - 2.5)            # 프리앰프 -2.5 dB 인 것처럼
    assert abs(sh(1000) + 2.5) < 1e-9 and w.points.points_xy()[0][1] == 3.0 - 2.5
    w.points.on_add_at(5000, 1.0 - 2.5)
    assert b.params["filters"][2]["gain"] == 1.0, "EQ 선 높이에서 누르면 그만큼의 게인"
    w.ed_peq.remove_filter(2)
    # 다른 블록이 곡선을 바꿔도 EQ 선 하나 · 점은 그 위
    w.add_block("peq", filters=[chains.new_filter(fc=200.0, gain=-4.0)])
    w.block_list.setCurrentRow(w._row_of(b))
    app.processEvents()
    w.update_graph()
    assert w.points.rest is not None and "edit" not in w.plot._curves and sh(200) < -3.5
    import numpy as np
    eqc = w.plot._curves["eq"]
    y_eq = float(np.interp(3.0, eqc.xData if eqc.xData.max() < 10 else np.log10(eqc.xData), eqc.yData))
    assert abs(w.points.points_xy()[0][1] - y_eq) < 0.3, "1 kHz 점이 EQ 선 위"
    assert len(w.plot._curves["pts"].xData) == 2
    n = len(w._history)
    w.points.on_drag(0, 2000.4, 5.02 + sh(2000.4))
    assert b.params["filters"][0]["fc"] == 2000.0 and b.params["filters"][0]["gain"] == 5.0
    assert w.ed_peq.row_w[0]["fc"].value() == 2000.0 and w.points.dragging
    w.points._send_live()
    assert len(w._history) == n and "Fc 2000 Hz Gain 5" in (TMP / "pts" / "config" / "chains.txt").read_text("utf-8"), "끄는 중에도 들림"
    w.points.on_drag(0, 2500, 6 + sh(2500), True)
    assert not w.points.dragging and len(w._history) == n + 1 and b.params["filters"][0]["gain"] == 6.0
    w.points.on_drag(1, 60, 9, True)
    assert b.params["filters"][1]["fc"] == 60.0 and b.params["filters"][1]["gain"] == 0.0, "로우컷은 좌우로만"
    w.points.on_wheel(0, 2)
    assert b.params["filters"][0]["q"] == 1.25
    w.points.on_add_at(400, -2.04 + sh(400))
    assert b.params["filters"][2]["fc"] == 400.0 and b.params["filters"][2]["gain"] == -2.0 and len(w.ed_peq.row_w) == 3
    # 좌우 EQ 가 다르면 고른 블록 선을 따로: EQ 왼쪽 · 오른쪽과 다른 색, 점도 그 색
    from app.ui import theme
    b.params["filters"][0]["ch"] = "L"
    w.update_graph()
    cv = w.plot._curves
    pen = lambda k: cv[k].opts["pen"].color().name().upper()
    assert w.points.rest is None and pen("edit") == theme.PICK and len({pen("edit"), pen("eq_l"), pen("eq_r")}) == 3
    assert cv["pts"].opts["symbolBrush"].color().name().upper() == theme.PICK
    b.params["filters"][0]["ch"] = ""
    w.update_graph()
    assert "edit" not in cv and cv["pts"].opts["symbolBrush"].color().name().upper() == theme.BLUE
    # 실제 마우스로 끌기
    w.resize(1400, 860)
    w.show()
    app.processEvents()
    pos = lambda i: w.plot.mapFromScene(vb.mapViewToScene(QPointF(*w.points.points_xy()[i])))
    p0 = pos(0)
    vp = w.plot.viewport()
    QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p0)
    for d in (4, 12, 20, 30):
        QTest.mouseMove(vp, p0 + type(p0)(d, d), 5)
        app.processEvents()
    QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p0 + type(p0)(30, 30))
    app.processEvents()
    f = b.params["filters"][0]
    assert f["fc"] > 2500 and f["gain"] < 6.0, f
    w.undo()
    assert len(w._chain().blocks) == 3
    w.tray.shutdown()


def test_row_remove():
    """줄의 ✕ = 그 블록만 바로 삭제 · 고른 것은 그대로 · 안이 찬 그룹은 물어봄 · 설정 칸의 ✕ 는 가져온 프리셋만."""
    from PySide6.QtWidgets import QToolButton
    w = pw.ProcessorWindow()
    _sync(w)
    w.setup = chains.Setup()
    top = w.setup.main_chain().blocks
    a, b, c, x, y = (chains.Block.new("text", text=f"# {n}") for n in "abcxy")
    g = chains.Block.new("group", name="그룹1")
    g.children += [x, y]
    top += [a, g, b, c]
    w._fill_chains(select=0)
    w.show()
    app.processEvents()
    row = lambda k: w.block_list.itemWidget(w.block_list.item(w._row_of(k)))
    assert row(a).remove.x() > row(a).pencil.x()
    w.block_list.setCurrentRow(w._row_of(b))
    row(a).remove.click()
    assert top == [g, b, c] and w._block() is b, "고른 블록은 그대로"
    row(b).remove.click()
    assert top == [g, c] and w._block() is c
    w.block_list.setCurrentRow(w._row_of(g))
    marks = lambda: [t for t in w.editors["group"].findChildren(QToolButton) if t.text() == "✕" and not t.isHidden()]
    assert not marks(), "그룹 설정 안에는 ✕ 없음"
    row(x).remove.click()
    assert g.children == [y] and w._block() is g
    old, asked = pw.QMessageBox.question, []
    try:
        pw.QMessageBox.question = lambda *a, **k: (asked.append(a[2]), pw.QMessageBox.StandardButton.No)[1]
        row(g).remove.click()
        assert asked and top == [g, c]
        pw.QMessageBox.question = lambda *a, **k: pw.QMessageBox.StandardButton.Yes
        row(g).remove.click()
        assert top == [c] and w._block() is c
    finally:
        pw.QMessageBox.question = old
    row(c).remove.click()
    assert top == [] and w._block() is None
    w.tray.shutdown()


def test_add_below_nested_preset():
    """그룹 안에 든 가져온 프리셋을 고른 채 블록 추가 → 오류 없이 그 프리셋 바로 아래 (같은 그룹 안)에."""
    w = pw.ProcessorWindow()
    _sync(w)
    w.setup = chains.Setup()
    N = chains.Block.new
    pre, inner, outer, last = N("group", name="cut", source="cut"), N("group", name="안"), N("group", name="밖"), N("text", text="# z")
    pre.children = [N("peq")]
    inner.children = [pre]
    outer.children = [inner, last]
    w.setup.main_chain().blocks[:] = [outer]
    w._fill_chains(select=0)
    for kind in ("convolution", "peq", "basic", "geq", "text", "vst"):
        w.block_list.setCurrentRow(w._row_of(pre))
        assert w._block() is pre
        b = w.add_block(kind)
        assert inner.children[:2] == [pre, b] and w._block() is b and len(pre.children) == 1, kind
    w.block_list.setCurrentRow(w._row_of(pre))
    top = w.setup.main_chain().blocks
    assert w.add_block("group") is top[-1], "그룹은 늘 맨 위 단계"
    w.load_measurement = lambda *a: None                 # 측정 고르는 창은 안 띄움
    w.block_list.setCurrentRow(w._row_of(pre))
    assert w.add_block("profile") is top[1], "Auto EQ 는 늘 그룹 밖, 그 그룹 바로 아래"
    w.tray.shutdown()


def test_convolution_channel_note():
    """컨볼루션 칸: WAV 와 적용 채널 수가 다르면 알려 줌 (블록 · 그룹 안 · 그룹의 채널을 물려받을 때, 5.1 장치)."""
    import numpy as np
    from app.core.roomcorr import write_wav
    w = pw.ProcessorWindow()
    _sync(w)
    cfg = TMP / "convui" / "config" / "config.txt"
    cfg.parent.mkdir(parents=True)
    w.info = engine_ctl.EngineInfo(True, "C:\\x", str(cfg), 1)
    write_wav(cfg.parent / "four.wav", np.full((4, 3), 0.1), 48000)
    write_wav(cfg.parent / "two.wav", np.full((2, 3), 0.1), 48000)
    N = chains.Block.new
    a, x, g = N("convolution", file="four.wav"), N("convolution", file="two.wav"), N("group", name="g")
    g.children = [x]
    w.setup = chains.Setup(chains=[chains.Chain(blocks=[a, g])])
    w._dev_channels = {}
    w._fill_chains(select=0)
    w.block_list.setCurrentRow(w._row_of(a))
    assert "앞의 2개만" in w.ed_conv_note.text() and w.ed_conv_note.isVisibleTo(w)
    w._dev_channels = {"d": 6}
    w._show_detail()
    assert "RL ← 1번" in w.ed_conv_note.text(), w.ed_conv_note.text()
    w._set_channels("L R RL RR")
    assert not w.ed_conv_note.isVisibleTo(w)
    w.block_list.setCurrentRow(w._row_of(g))
    notes = lambda: [t for t in (lb.text() for lb in w.grp_w.findChildren(pw.QLabel) if not lb.isHidden()) if "← " in t or "앞의" in t]      # noqa: E731
    assert len(notes()) == 1 and "C ← 1번" in notes()[0]
    w._set_channels("RL RR")
    assert not notes(), "그룹의 적용 채널을 물려받음"
    w._set_channels("R")
    assert "앞의 1개만" in notes()[0]
    w.tray.shutdown()


def test_loudness_block_and_dither():
    """라우드니스 보정: 지금 볼륨을 기준으로 넣음 · '지금 볼륨으로' · 설정 창의 디더."""
    import numpy as np
    from app.ui import block_editors as be
    vol, old = [-12.3], be.LoudnessEditor.read_volume
    be.LoudnessEditor.read_volume = staticmethod(lambda device: vol[0])
    try:
        w = pw.ProcessorWindow()
        _sync(w)
        w.setup = chains.Setup()
        w._fill_chains(select=0)
        w.show()
        assert "loudness" not in sum(w.MENU_GROUPS, ()) and w.tabs.tabText(w._dsp_tab) == "DSP"
        assert "room" not in sum(w.MENU_GROUPS, ()), "방 보정은 아직 메뉴에 안 내놓음"
        w.show_dsp()
        d = w.dsp
        assert not d.loudness.isEnabled() and not d.checks["loudness"].isChecked()
        d.checks["loudness"].click()
        b = chains.dsp_block(w._chain(), "loudness")
        ed = d.loudness
        assert b.params["ref_db"] == -12.3 and b.params["phon"] == 75 and "보정 없음" in ed.now_lb.text() and ed.isEnabled()
        vol[0] = -30.0
        ed.refresh_now()
        assert "18 dB 작아서" in ed.now_lb.text()
        ed.btn_now.click()
        assert b.params["ref_db"] == -30.0
        ed.knob.dial.setValue(40)
        assert b.params["amount"] == 40 and b.label() == "라우드니스 보정 · 40%"
        # 소음계로 맞추기: 재는 동안 꺼짐 · 되돌리기에 안 남음 · 잰 값이 들어감 · 취소하면 그대로
        from app.ui import loudness_dialog as ld
        seen, exec_ = [], ld.LoudnessCalDialog.exec

        def fake(dlg, spl):
            seen.append((b.enabled, w._measuring))
            w._save_timer.stop()
            w._remember()
            dlg.spl.setValue(spl)
            dlg.take() if spl else dlg.reject()
            return dlg.result()
        w._remember()
        n_hist = len(w._history)
        try:
            ld.LoudnessCalDialog.exec = lambda s: fake(s, 70)
            ed.btn_cal.click()
            assert seen == [(False, True)] and b.enabled and not w._measuring and len(w._history) == n_hist
            assert (b.params["ref_db"], b.params["phon"]) == (-30.0, 70.0) and ed.phon.value() == 70
            ld.LoudnessCalDialog.exec = lambda s: fake(s, 0)
            ed.btn_cal.click()
            assert b.enabled and (b.params["ref_db"], b.params["phon"]) == (-30.0, 70.0)
        finally:
            ld.LoudnessCalDialog.exec = exec_
        assert ld.reference_from(-20, 75) == (-20, 75) and ld.reference_from(-20, 45) == (-15, 50)
        x = ld.pink_noise(48000, 2.0)
        assert x.shape == (96000, 2) and abs(20 * np.log10(np.sqrt(np.mean(x ** 2))) - ld.NOISE_RMS_DB) < 0.2
        vol[0] = None
        ed.refresh_now()
        assert not ed.btn_now.isEnabled() and not ed.btn_cal.isEnabled()
        # 켜고 끄기 · 리버브 · 두 번 걸림 알림 · 그룹 안에 있던 것을 밖으로 끌면 DSP 탭으로
        d.checks["reverb"].click()
        assert [x.kind for x in w._chain().blocks] == ["reverb", "loudness"] and "크로스피드가 꺼져" in d.reverb.warn_lb.text()
        d.checks["crossfeed"].click()
        assert [x.kind for x in w._chain().blocks] == ["crossfeed", "reverb", "loudness"] and not d.reverb.warn_lb.text()
        assert w.block_list.count() == 0 and w._chain_title(w._chain()).endswith("DSP 3")
        pq = w.add_block("peq")
        assert w._chain().blocks[0] is pq and w.block_list.count() == 1 and w._move_target(pq, 1) is None
        d.checks["loudness"].click()
        assert not b.enabled and w._chain_title(w._chain()).endswith("블록 1  ·  DSP 2")
        g = w.add_block("group")
        g.children.append(chains.Block.new("loudness"))
        w._fill_blocks(select=w._row_of(g))
        assert w.editors["group"].findChildren(be.LoudnessEditor), "그룹 설정 안에서도 바로 고침"
        d.checks["loudness"].click()
        assert "두 번" in d.warns["loudness"].text()
        w._chain().blocks.remove(b)
        w._fill_blocks()
        w.tabs.setCurrentIndex(0)
        inner = g.children[0]
        w.drop_block(inner, None, 99)
        assert chains.dsp_block(w._chain(), "loudness") is inner and w._chain().blocks[-1] is inner
        assert w.tabs.currentIndex() == w._dsp_tab
        p = sdlg.EnginePanel(w)
        assert p.dither_cb.currentData() == 0 and not p.chk_dither_hp.isEnabled()
        p.dither_cb.setCurrentIndex(p.dither_cb.findData(16))
        p.dither_cb.activated.emit(p.dither_cb.currentIndex())
        p.chk_dither_hp.setChecked(True)
        assert (w.setup.dither, w.setup.dither_hp) == (16, True)
        assert sdlg.EnginePanel(w).dither_cb.currentData() == 16
        w.tray.shutdown()
    finally:
        be.LoudnessEditor.read_volume = staticmethod(old)


def test_asio_device():
    """ASIO 드라이버: 장치 메뉴에 따로 · 연결하면 asio-attach 와 체인 · 해제."""
    from PySide6.QtWidgets import QMenu
    was = (FAKE.installed, set(FAKE.attached))
    FAKE.asio = [engine_ctl.Device("{66CB9278-7132-426F-86FF-D4EBDEB9FA32}", "USB DAC ASIO", "ASIO", kind="asio")]
    try:
        FAKE.installed = False
        w = pw.ProcessorWindow()
        _sync(w)
        FAKE.installed = True
        w.refresh()
        m = QMenu()
        w._device_menu(m)
        act = next(a for a in m.actions() if a.text().startswith("ASIO · USB DAC ASIO"))
        assert any(a.isSeparator() and "ASIO" in a.text() for a in m.actions())
        n = len(FAKE.calls)
        act.trigger()
        assert FAKE.calls[n] == ["asio-attach", FAKE.asio[0].id]
        assert any("USB DAC ASIO (DDALKKAK EQ)" in str(x) for x in LOG[-3:])
        assert w._chain().device == FAKE.asio[0].id and w._chain().name == "ASIO · USB DAC ASIO"
        b = w.add_block("peq")
        assert f"Device: {FAKE.asio[0].id}" in chains_txt() and b in w._chain().blocks
        assert "고르고 재생" in w._dev_state[FAKE.asio[0].id.lower()][1]
        w.disconnect_device(w._device(FAKE.asio[0].id))
        assert FAKE.calls[-1] == ["asio-detach", FAKE.asio[0].id]
        w.remove_chain()
        w._fill_chains(select=0)
        w.tray.shutdown()
    finally:
        FAKE.asio = []
        FAKE.installed, FAKE.attached = was


def test_level_meter():
    """왼쪽 띠 L/R 미터: 출력 (누르면 입력) · 0 dB 넘으면 클리핑 표시 (누르면 지움) · 소리 없으면 비움."""
    w = pw.ProcessorWindow()
    m = w.meter
    m.set_levels([0.5, 0.5], [0.25, 2.0], ["L", "R"], 1.0)
    assert m.active and m.levels == [0.25, 2.0] and m.clipped, "출력 R 이 0 dB 넘음"
    m.mousePressEvent(None)
    assert not m.clipped and not m.show_input, "먼저 클리핑 표시만 지움"
    m.mousePressEvent(None)
    assert m.show_input
    m.set_levels([0.5, 0.4], [0.25, 0.2], ["L", "R"], 2.0)
    assert m.levels == [0.5, 0.4]
    w._tick_meter()
    assert w.meter_lb.text() == "입력" and not m.active, "엔진 미터가 없으면 비움"
    m.grab()
    w.tray.shutdown()


def test_engine_update_via_update_button():
    """앱 업데이트 뒤 설치된 엔진이 예전 것이면: 따로 버튼 없이 위 '업데이트' 버튼이 '⬆ 엔진 업데이트' — 누르면 설치 + 오디오 다시 시작."""
    w = pw.ProcessorWindow()
    w.info = engine_ctl.EngineInfo(True, "C:\\x", str(CFG), 1)
    ENGINE_OLD[0] = True
    try:
        w._engine_old = None
        w.updater.show_state()
        assert w.btn_update.text() == "⬆ 엔진 업데이트"
        w._tick_meter()
        assert "업데이트" in w.meter_lb.text()
        n = len(FAKE.calls)
        FAKE.installed = True
        LOG.clear()
        w.btn_update.click()
        assert any(k == "q" and "엔진" in a[0] for k, a in LOG), LOG
        assert len(FAKE.calls) == n + 1 and FAKE.calls[-1][0] == "install" and FAKE.calls[-1][-1] == "restart-audio"
        ENGINE_OLD[0] = False
        w._engine_old = None
        w.updater.show_state()
        assert w.btn_update.text() != "⬆ 엔진 업데이트"
        assert not hasattr(sdlg.EnginePanel(w), "btn_update"), "설정 창엔 따로 버튼 없음"
        # 설치 파일이 엔진까지 바꾸고 켰을 때: 묻지 않고 설정만 새 눈금으로 다시 씀
        n, seen, real = len(FAKE.calls), [], w.apply
        w.apply = lambda quiet=False: seen.append(quiet)
        LOG.clear()
        w._offer_engine_update()
        w.engine_updated()
        w.apply = real
        assert seen == [True] and len(FAKE.calls) == n and not any(k == "q" for k, _a in LOG), (seen, LOG)
    finally:
        ENGINE_OLD[0] = False
        w.tray.shutdown()


def test_calibration_window_is_lazy():
    """개인화 창은 처음 열 때 만듦. 그 전에는 profile.txt 를 덮어쓰지 않고, 그래프는 그 파일로."""
    import numpy as np
    w = pw.ProcessorWindow()
    _sync(w)
    assert w.cal is None
    cfg = TMP / "lazy" / "config" / "config.txt"
    w.info = engine_ctl.EngineInfo(True, "C:\\x", str(cfg), 1)
    cfg.parent.mkdir(parents=True)
    (cfg.parent / "profile.txt").write_text("Preamp: -7 dB\n", "utf-8")
    w.setup = chains.Setup()
    w.setup.main_chain().blocks.append(chains.Block.new("profile"))
    w._fill_chains(select=0)
    w.apply(quiet=True)
    assert (cfg.parent / "profile.txt").read_text("utf-8") == "Preamp: -7 dB\n", "개인화 창을 안 열었으면 그대로"
    w.update_graph()
    assert np.allclose(w.plot._curves["eq"].yData, -7.0)
    w.open_calibration()
    assert w.cal is not None and w.cal.isVisible()
    w.cal.hide()
    w.tray.shutdown()


def test_dark_theme():
    from app.ui import theme, common
    from app.core import ui_prefs
    w = pw.ProcessorWindow()
    sp = sdlg.EnginePanel(w)
    lb = common.status_label(theme.GREEN)
    sp.set_theme("dark")
    assert theme.DARK_MODE and ui_prefs.get("theme") == "dark" and theme.PLOT_BG == theme.DARK["PLOT_BG"]
    assert app.palette().window().color().name().upper() == theme.DARK["BG"].upper()
    assert theme.DARK["GREEN"] in lb.styleSheet(), "색 글자도 바뀜"
    assert w.ed_conv_pick.icon().cacheKey() == pw.folder_icon(theme.DARK["TEXT2"]).cacheKey(), "폴더 아이콘도 바뀜"
    assert w.plot.backgroundBrush().color().name().upper() == theme.DARK["PLOT_BG"].upper()
    sp.set_theme("light")
    assert not theme.DARK_MODE and theme.LIGHT["GREEN"] in lb.styleSheet()
    sp.set_theme("system")
    assert ui_prefs.get("theme") == "system"
    w.tray.shutdown()


def test_room_dialog():
    from app.core import speaker
    from app.ui.room_dialog import RoomDialog
    from tests import roomsim
    folder = TMP / "room"
    d = RoomDialog(chains.default_params("room"), folder)
    assert "아직" in d.meas_lb.text() and not d.btn_clear.isEnabled()
    (folder / speaker.SPEAKER_DIR).mkdir(parents=True)
    roomsim.measurement(48000).save(folder / speaker.SPEAKER_DIR / speaker.MEAS_FILE)
    d = RoomDialog({"correction": "art", "max_boost_db": 2.0}, folder)
    assert "곳" in d.meas_lb.text() and d.btn_clear.isEnabled()
    d.chk_phase.setChecked(False)
    d._ok()
    assert d.params["correction"] == "art" and d.params["max_boost_db"] == 2.0 and d.params["phase"] is False
    d.clear_measurement()
    assert not (folder / speaker.SPEAKER_DIR / speaker.MEAS_FILE).exists()


def test_hotkey_dispatch():
    w = pw.ProcessorWindow()
    t = w.tray
    calls = []
    t.toggle_eq = lambda: calls.append("e")
    t.cycle_profile = lambda: calls.append("p")
    t._on_hotkey(0xD001)
    t._on_hotkey(0xD003)
    t._on_hotkey(0x1234)
    assert calls == ["e", "p"]
    failed = t.hotkeys.register()
    assert len(t.hotkeys.registered) + len(failed) == 3, "모드가 없으면 숫자 키는 안 잡음"
    t.hotkeys.unregister()
    assert not t.hotkeys.registered
    t.shutdown()


def test_autostart_command():
    cmd = tray_mod.autostart_command()
    assert cmd.endswith("--tray") and "main.py" in cmd


def _fake_engine(root: Path) -> Path:
    """Steam 처럼 생긴 가짜 월페이퍼 엔진 + 구독한 것들."""
    import json
    eng = root / "steamapps" / "common" / "wallpaper_engine"
    ws = root / "steamapps" / "workshop" / "content" / "431960"
    eng.mkdir(parents=True)
    (eng / "wallpaper64.exe").write_bytes(b"")

    def add(wid, d, *files, bom=False):
        (ws / wid).mkdir(parents=True)
        for f in files:
            (ws / wid / f).write_bytes(b"x")
        (ws / wid / "project.json").write_text(json.dumps(d), "utf-8-sig" if bom else "utf-8")
    add("1", {"title": "나 씬", "type": "scene", "file": "scene.json", "preview": "preview.gif",
              "general": {"supportsaudioprocessing": True}}, "preview.gif", bom=True)
    add("2", {"title": "가 영상", "type": "Video", "file": "a.mp4"}, "a.mp4")
    add("3", {"title": "웹", "type": "web", "file": "index.html", "general": {"supportsaudioprocessing": True}})
    add("4", {"title": "없는 영상", "type": "video", "file": "none.mp4"})
    add("5", {"title": "프로그램", "type": "application", "file": "x.exe"})
    add("6", {"title": "프리셋", "dependency": "1", "preset": {}})
    (ws / "7" / "shaders").mkdir(parents=True)
    (ws / "8").mkdir()
    (ws / "8" / "project.json").write_text("{깨짐", "utf-8")
    return eng


def test_wallpaper_library():
    from app.core import wallpapers as wp, we_window as we
    root = TMP / "steam"
    eng = _fake_engine(root)
    steam, wp.steam_dir = wp.steam_dir, lambda: None
    try:
        items = wp.scan_engine(eng)
        assert [(w.title, w.kind, w.audio) for w in items] == [("가 영상", "video", False), ("나 씬", "scene", True),
                                                             ("웹", "web", True), ("프리셋", "preset", False)]
        assert items[0].file.endswith("a.mp4") and not items[0].needs_engine
        assert items[1].file.endswith("project.json") and items[1].needs_engine and items[1].preview
        assert [w.title for w in wp.search(items, audio=True, kind="web")] == ["웹"]
        assert [w.title for w in wp.search(items, "나 씬")] == ["나 씬"]
        assert wp.load_one(items[1].id) == items[1] and wp.load_one("없는 파일") is None
        # 경로는 폴더 · exe · 따옴표 · Steam 폴더 어느 것을 줘도
        for t in (f'"{eng}"', str(eng / "wallpaper64.exe"), str(root)):
            assert wp.normalize_engine_dir(t) == eng
        assert wp.normalize_engine_dir(str(TMP)) is None and wp.normalize_engine_dir("") is None
        (root / "steamapps" / "libraryfolders.vdf").write_text('"0" { "path"  "D:\\\\Steam Lib" }', "utf-8")
        assert wp.libraries(root)[1] == Path("D:\\Steam Lib")
    finally:
        wp.steam_dir = steam
    # 월페이퍼 엔진에서 바꿔 둔 옵션 (경로의 / · 대소문자가 달라도)
    import json
    key = items[1].file.replace("\\", "/").upper().replace("PROJECT.JSON", "scene.pkg")
    (eng / "config.json").write_text(json.dumps({"?x": 1, "사용자": {"wproperties": {
        key: {"Monitor0": {}, "Monitor1": {"guide": False, "list": [1]}}}}}), "utf-8")
    assert wp.saved_props(eng, items[1].file) == {"guide": False}
    assert wp.saved_props(eng, items[2].file) == {} and wp.saved_props(None, items[1].file) == {}
    cmd = we.open_command(eng / "wallpaper64.exe", items[1].file, 1, 2, 3, 4)
    assert cmd[cmd.index("-playInWindow") + 1] == we.NAME and "-activate" not in cmd, "바탕화면이 아니라 우리 창에"
    p = we.property_command(eng / "wallpaper64.exe", {"volume": 0})
    assert 'RAW~({"volume": 0})~END' in p and f'-location "{we.NAME}"' in p, "소리는 우리 창 것만"


def test_backdrop_math():
    from app.ui import backdrop as bd
    assert bd.source_size(1400, 860, 0) == (1400, 860)
    sizes = [bd.source_size(1400, 860, i)[0] for i in range(4)]
    assert sizes == sorted(sizes, reverse=True) and bd.source_size(1400, 860, 99) == bd.source_size(1400, 860, 3)
    assert min(bd.source_size(60, 50, 3)) >= bd.MIN_SRC - 1
    assert bd.source_size(1400, 860, 0, 0.5) == (700, 430) and bd.source_size(1400, 860, 0, 1.5) == (2100, 1290)
    assert bd.source_size(1400, 860, 2, 1.5) == bd.source_size(1400, 860, 2), "흐리게면 크게 그릴 필요 없음"
    assert bd.blur_taps(0) == [(0, 0, 255)]
    for lv in (1, 2, 3):
        taps = bd.blur_taps(lv)
        assert taps[0] == (0, 0, 255) and all(a > 0 for *_, a in taps)
        assert max(abs(x) for x, _y, _a in taps) <= bd.BLUR[lv][1]


def _wait(ok, sec=8):
    import time
    end = time.time() + sec
    while not ok() and time.time() < end:
        app.processEvents()
        time.sleep(0.01)
    assert ok()


def test_ai_settings():
    """설정의 AI 칸: 키는 저장만 되고 화면에 다시 안 나옴, 모델 목록 · 연결 확인."""
    from app.core import llm, lyrics_llm, ui_prefs
    from app.ui.ai_settings import AiCard
    real = llm.list_models, llm.test
    try:
        llm.list_models, llm.test = lambda pid: ["m1", "m2"], lambda: "안녕"
        c = AiCard()
        c.show()
        assert c.pid() == "gemini" and not c.chk_tr.isChecked() and not c.chk_fix.isChecked() and not c.url_row.isVisible()
        c.check()
        assert "키" in c.err_lb.text()
        c.key_ed.setText("sk-abc")
        c.check()
        assert c.key_ed.text() == "" and llm.key_of("gemini") == "sk-abc" and not lyrics_llm.available()
        _wait(lambda: c.btn_test.isEnabled())
        assert c.model_cb.count() == 2 and "고르고" in c.ok_lb.text() and llm.model_of("gemini") == ""
        c.model_cb.hidePopup()
        c.model_cb.setCurrentIndex(1)
        c.check()
        _wait(lambda: c.btn_test.isEnabled())
        assert "연결됐어요" in c.ok_lb.text() and llm.name() == "Gemini · m2" and lyrics_llm.available()
        c.provider_cb.setCurrentIndex(c.provider_cb.findData("ollama"))
        c._pick()
        assert c.url_row.isVisible() and not c.key_row.isVisible() and not lyrics_llm.available()
        c.provider_cb.setCurrentIndex(c.provider_cb.findData("gemini"))
        c._pick()
        assert c.model_cb.currentText() == "m2" and lyrics_llm.available()
        c._forget()
        assert not llm.key_of("gemini") and not lyrics_llm.available()
        c.close()
    finally:
        llm.list_models, llm.test = real
        llm.set_key("gemini", "")
        ui_prefs.put("ai", {})
        llm.connect()


def test_ai_eq():
    """AI EQ: 제안 → 적용(따로 한 블록) → 더 바꾸기 → 비교 → 되돌리기 · 빼기, API 없이 복사 · 붙여넣기."""
    from PySide6.QtGui import QGuiApplication
    from app.core import ai_eq, llm, ui_prefs
    from app.ui import ai_eq_dialog as ad
    w = pw.ProcessorWindow()
    applied = []
    w.apply = lambda quiet=False: applied.append(w.setup.ai_ab) or w._remember() or True
    w.show()
    asked = []
    real = llm.chat, llm.ready, llm.name

    def chat(system, prompt, *a):
        asked.append(prompt)
        return ('{"summary": "보컬이 앞으로 나와요", "filters": [{"type": "PK", "fc": 3000, "gain": 2, "q": 1, "why": "목소리 자리"}'
                + (', {"type": "PK", "fc": 7000, "gain": -2, "q": 2}' if len(asked) > 1 else "") + "]}")
    try:
        llm.ready = lambda: False
        c = w._chain()
        c.blocks.append(chains.Block.new("crossfeed"))
        n = len(c.blocks)
        d = ad.AiEqDialog(w)
        d.show()
        assert not d.btn_ask.isEnabled() and not d.btn_apply.isEnabled() and not d.btn_ab.isEnabled() and not d.btn_remove.isEnabled()
        llm.chat, llm.ready, llm.name = chat, lambda: True, lambda: "시험"
        d.refresh()
        d.ask_ed.setText("보컬을 앞으로")
        d.request()
        assert not d.btn_ask.isEnabled()
        _wait(lambda: d.proposal is not None)
        assert len(c.blocks) == n and "목소리 자리" in d.rows_lb.text() and "보컬이" in d.sum_lb.text(), "적용 전에는 안 바뀜"
        d.apply()
        b = ad.find_block(c)
        assert b.label().startswith("AI EQ") and len(c.blocks) == n + 1 and c.blocks[-1].kind == "crossfeed", "DSP 탭 것보다 앞에"
        assert b.params["filters"][0]["fc"] == 3000 and b.params["ai"]["asked"] == ["보컬을 앞으로"] and w._block() is b
        assert "목소리 자리" in d.rows_lb.text() and d.btn_ab.isEnabled() and not d.btn_apply.isEnabled()
        # 이어서: 지금 필터와 앞선 부탁을 같이 보내고, 같은 블록을 바꿈
        d.ask_ed.setText("치찰음 줄이기")
        d.request()
        _wait(lambda: d.proposal is not None)
        assert "PK 3000 Hz, +2.0 dB" in asked[1] and "- 보컬을 앞으로" in asked[1] and asked[1].endswith("치찰음 줄이기")
        d.apply()
        assert ad.find_block(c) is b and len(b.params["filters"]) == 2 and b.params["ai"]["asked"] == ["보컬을 앞으로", "치찰음 줄이기"]
        # 비교: 필터 대신 음량만
        on = chains.build_text(w.setup, TMP)[0]
        d.btn_ab.setChecked(True)
        assert w.setup.ai_ab == b.id and applied[-1] == b.id
        assert chains.Setup.from_json(w.setup.to_json()).ai_ab == b.id
        w._remember()
        assert not chains.Setup.from_json(w._history[-1][0]).ai_ab and w.setup.ai_ab == b.id, "비교 중이라는 것은 되돌리기에 안 남음"
        off = chains.build_text(w.setup, TMP)[0]
        assert "Fc 7000" in on and "Fc 7000" not in off and f"Preamp: {ai_eq.block_match_db(b.params):.2f} dB" in off
        d.close()
        app.processEvents()
        assert w.setup.ai_ab == "" and applied[-1] == "", "닫으면 원래대로"
        # API 없이
        llm.ready = lambda: False
        d = ad.AiEqDialog(w)
        d.ask_ed.setText("따뜻하게")
        d.copy()
        t = QGuiApplication.clipboard().text()
        assert "JSON" in t and t.rstrip().endswith("따뜻하게") and "PK 7000 Hz" in t
        p = ad.PasteDialog(d)
        p.edit.setPlainText("몰라요")
        p.take()
        assert p.proposal is None and p.err_lb.text()
        p.edit.setPlainText("여기요: Filter 1: ON LSC Fc 120 Hz Gain 2 dB Q 0.7")
        p.take()
        d._take(p.proposal, d._sent)
        d.refresh()
        d.grab()
        assert d.btn_apply.isEnabled() and d._asked[-1] == "따뜻하게"
        d.apply()
        assert [f["type"] for f in b.params["filters"]] == ["LSC"]
        w.apply()                                            # (잠시 뒤 저장하는 타이머 대신)
        d.remove()
        w.apply()
        assert ad.find_block(c) is None and len(c.blocks) == n and not d.btn_remove.isEnabled()
        w.undo()
        assert ad.find_block(w._chain()) is not None
        # EQ 로 못 하는 부탁이면 지금 것은 그대로
        d._take(ai_eq.Proposal(summary="EQ 로는 안 돼요"), "공간감")
        assert d.proposal is None and "안 돼요" in d.err_lb.text()
        d.close()
    finally:
        llm.chat, llm.ready, llm.name = real
        ui_prefs.put("ai", {})
        w.hide()
        w.tray.shutdown()


def test_lyrics_page():
    """가사 탭: 곡 → 가사 → 줄 따라가기 · 싱크 · 이전/재생/다음 · 키네틱 타이포그래피와 월페이퍼는 번갈아."""
    import time
    from app.core import lyrics as ly, now_playing as np_
    from app.core.lyrics_sources import Line
    from app.ui import lyrics_page as lp, lyrics_stage as ls
    lines = [Line(10, "첫 번째 줄", ["발음", "번역"]), Line(14, "두 번째 줄 입니다", ["번역만"]), Line(18, ""), Line(40, "夜に駆ける 마지막 줄")]

    class FakeWatcher(np_.Watcher):
        def start(self):
            self._stop = True

        def stop(self, wait=0.0):
            self._stop = None

    class FakeFinder(ly.Finder):
        found = True

        def resolve(self, track, force=False, alive=None):
            r = self.store.get(track) or ly.Result(self.found, lines if self.found else [], "alsong", track.title, track.artist, reason="none")
            if r.ok:
                self.store.put(track, r)
            return r
    real, lp.now_playing.Watcher, rf, lp.ly.Finder = np_.Watcher, FakeWatcher, ly.Finder, FakeFinder
    try:
        w = pw.ProcessorWindow()
        p = w.lyrics
        w.show()
        assert not p.watcher.running, "다른 탭에서는 곡을 안 봄"
        w.tabs.setCurrentIndex(w._lyrics_tab)
        assert p.watcher.running and "음악을 틀면" in p.view.message

        def state(pos, title="곡", playing=False):
            p.watcher.state = np_.State("Spotify.exe", title, "가수", "", playing, pos, time.monotonic(), 60, 1.0, True, False, True, True)

        def wait(ok):
            end = time.time() + 5
            while not ok() and time.time() < end:
                app.processEvents()
                time.sleep(0.01)
            assert ok()
        state(11)
        wait(lambda: p.result is not None)
        assert p.title_lb._full == "곡" and "알송" in p.sub_lb._full and p.track.duration == 60
        v = p.view
        assert [r.text for r in v.rows] == ["", "첫 번째 줄", "두 번째 줄 입니다", "", "夜に駆ける 마지막 줄"] and v.index == 1
        assert v.rows[1].subs == ["번역"] and v._fonts()[0].pixelSize() < v._px(), "발음 줄은 기본으로 꺼짐 · 번역이 붙으면 원문은 작게"
        p.act_pron.setChecked(True)
        assert v.rows[1].subs == ["발음", "번역"]
        p.act_pron.setChecked(False)
        assert v.rows[1].subs == ["번역"] and v.rows[2].subs == ["번역만"]
        p.act_trans.setChecked(False)
        assert v.rows[2].subs == []
        # 이전 · 재생/정지 · 다음: 앱이 막은 것은 흐리게
        assert [p.keys[k].isEnabled() for k in ("prev", "toggle", "next")] == [False, True, True] and not p.keys["toggle"].playing
        p.keys["next"].click()
        assert p.watcher._todo[-1:] == ["next"]
        # 한 곡 반복: 되는 앱만 눌리고, 켜지면 표시. 우리가 돌리는 곡이 있으면 다른 탭에서도 계속 봄
        rp = p.keys["repeat"]
        assert not rp.isEnabled() and not rp.on
        p._show_keys(np_.replace(p.watcher.state, can_repeat=True, repeat=True))
        assert rp.isEnabled() and rp.on and "켜짐" in rp.toolTip()
        rp.click()
        assert p.watcher._todo[-1:] == ["repeat"]
        p.bar.grab()
        p.watcher.loop = p.watcher.state.id
        w.tabs.setCurrentIndex(0)
        assert p.watcher.running
        p.watcher.loop = ""
        w.tabs.setCurrentIndex(w._lyrics_tab)
        # 자동 싱크: 다른 가사와 비교는 곡마다 한 번, 보컬(스템)이 있으면 그것이 우선, 직접 맞춘 곡은 손 뗌
        from app.core import lyrics_sync as ls_
        assert not hasattr(p, "act_sync") and not p.btn_vocal.isChecked() and p.btn_vocal.isVisible(), "보컬은 기본 끔"
        p.btn_vocal.click()
        assert lp.prefs()["vsync"] is True
        asked, old_check, old_vo, old_delay = [], p.finder.check_sync, ls_.vocal_offset, w.stems.delay_s
        p.finder.check_sync = lambda t, r: asked.append(t.key)
        try:
            p.finder.store.set_offset(p.track, 0.0, by="")
            p._sync = p._sync_state("")
            p.poll()
            p.poll()
            assert asked == [p.track.key], "한 번만 물음"
            assert "비교 중" in p.offset_lb.toolTip() and "스템EQ 를 켜면" in p.offset_lb.toolTip()
            p.finder._sync_out.append((p.track, 1.2, 3, 4))
            p.poll()
            assert p.offset == 1.2 and p.finder.store.offset_by(p.track) == "auto" and p.finder.store.sync_checked(p.track)
            assert "3개" in p.offset_lb.toolTip()
            # 보컬: 스템이 나누는 중이고 재생 중이면 들은 것을 모아서 맞춤
            heard = []
            ls_.vocal_offset = lambda lines, h: (heard.append(list(h)), (0.4, 7))[1]
            w.stems.delay_s = lambda: 0.5
            state(20.0, playing=True)
            now = time.monotonic()
            w.stems.helper.vocal.extend([(now - 0.2, -20.0), (now + 5, -20.0)])    # 아직 안 들린 것은 안 씀
            p._sync["last"], p._sync["seen"] = 0.0, now - 1    # 곡이 나오기 전 것은 원래 안 씀
            p.poll()
            assert heard and len(heard[0]) == 1 and abs(heard[0][0][0] - 19.3) < 0.2, heard
            assert p.offset == 0.4 and p.finder.store.offset_by(p.track) == "vocal" and "보컬로 맞췄어요" in p.offset_lb.toolTip()
            p.finder._sync_out.append((p.track, 2.0, 3, 3))
            p.poll()
            assert p.offset == 0.4, "보컬로 맞춘 곡은 비교 결과로 안 바꿈"
            p.btn_vocal.click()                                  # 끄면 보컬로 맞춘 값도 안 씀, 켜면 다시
            assert p.offset == 1.2 and p.offset_lb.text() == "+1.2초" and "꺼서" in p.offset_lb.toolTip()
            p.set_result(p.finder.store.get(p.track))
            assert p.offset == 1.2, "곡을 다시 틀어도"
            p.btn_vocal.click()
            assert p.offset == 0.4 and p.offset_lb.text() == "+0.4초"
            p.nudge(0.5)
            assert p.finder.store.offset_by(p.track) == "user" and "직접 맞춘 곡" in p.offset_lb.toolTip()
        finally:
            p.finder.check_sync, ls_.vocal_offset, w.stems.delay_s = old_check, old_vo, old_delay
            w.stems.helper.vocal.clear()
            lp.put(vsync=None)
            p.vsync_changed()
        state(11.0)
        p.offset = 0.0
        p.finder.store.set_offset(p.track, 0.0, by="")
        # 싱크 보정은 곡마다 기억
        p.nudge(3.5)
        v.tick()
        assert v.index == 2 and p.offset_lb.text() == "+3.5초" and p.finder.store.get(p.track).offset == 3.5
        v.can_seek = True
        v.seek.emit(40.0)
        assert p.watcher._seek == 36.5
        v.grab()
        # 재생바: 놓을 때 한 번 옮기고, 앱이 따라올 때까지 그 자리. 싱크 단축키
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        sb, left = p.seek_bar, Qt.MouseButton.LeftButton
        p.watcher._seek = None
        p.poll()
        assert 10.9 < sb.pos < 12 and sb.duration == 60 and sb.can_seek and lp.clock_text(3725) == "1:02:05"
        r = sb._track()
        QTest.mousePress(sb, left, pos=QPoint(int(r.x()) + 5, 10))
        QTest.mouseMove(sb, QPoint(int(r.center().x()), 10))
        sb.grab()
        p.poll()
        assert p.watcher._seek is None and abs(sb._drag - 30) < 1
        QTest.mouseRelease(sb, left, pos=QPoint(int(r.center().x()), 10))
        p.poll()
        assert abs(p.watcher._seek - 30) < 1 and abs(sb.pos - 30) < 1
        state(30.5)
        p.poll()
        assert sb.pos == 30.5 and sb._held is None
        sb.set_state(5, 0, True)
        assert not sb.can_seek
        sb.grab()
        assert p.btn_early.toolTip() == "0.5초 일찍 - 페이지업" and p.btn_late.toolTip() == "0.5초 늦게 - 페이지다운"
        for x in app.topLevelWidgets():                           # 앞 시험이 남긴 창이 앞에 있으면 단축키가 안 옴
            if x is not w and x.isVisible():
                x.hide()
        w.activateWindow()
        assert QTest.qWaitForWindowActive(w, 2000), app.activeWindow()
        QTest.keyClick(w, Qt.Key.Key_PageUp)
        assert p.offset == 4.0
        QTest.keyClick(w, Qt.Key.Key_PageDown)
        assert p.offset == 3.5
        state(11)
        # AI 번역 버튼: 가사에 든 번역 대신 보이고 싱크는 그대로, 안 되면 원문 그대로
        from app.core import lyrics_llm
        p.act_trans.setChecked(True)
        lyrics_llm.connect(lambda *a: "[0] 새 번역 하나\n[1] 새 번역 둘\n[3] 밤을 달리다")
        p._show_tr()
        assert p.btn_tr.text() == "번역" and (p.btn_tr.isEnabled() or "한국어" in p.btn_tr.toolTip())
        if not p.btn_tr.isEnabled():                         # 시험 가사는 한국어라 일본어인 셈 침
            det, lyrics_llm.detect_lang = lyrics_llm.detect_lang, lambda x: "ja"
        else:
            det = lyrics_llm.detect_lang
        try:
            p._show_tr()
            p.btn_tr.click()
            wait(lambda: any(x.tr for x in p.result.lines))
            p.poll()
            assert v.rows[-1].subs == ["밤을 달리다"] and p.btn_tr.text() == "다시 번역"
            assert p.offset_lb.text() == "+3.5초" and p.finder.store.get(p.track).offset == 3.5 and p.finder.store.get(p.track).lines[3].tr

            def broken(*a):
                raise ValueError("한도 초과")
            lyrics_llm.connect(broken)
            p.btn_tr.click()
            wait(lambda: not p.finder.translating(p.track) and not p.finder._tr_out)
            assert p.result.lines[3].tr == "밤을 달리다"
        finally:
            lyrics_llm.detect_lang = det
            lyrics_llm.connect(None)
        # 키네틱 타이포그래피: 모든 줄이 화면 안에 자리 잡음
        p.chk_art.setChecked(True)
        assert p.stack.currentWidget() is p.stage and lp.prefs()["art"]
        st = p.stage
        for pos in (0, 6.6, 7, 10.6, 13, 14.6, 25, 37, 50):
            state(pos)
            p.clock()
            st.grab()
        for lay in ls.LAYOUTS:
            for text in ("가", "두 번째 줄 입니다", "夜に駆ける", "a very long english lyric line that keeps going on and on until it wraps", "สวัสดี ครับ"):
                g, boxes = ls.place(text, lay, 1000, 600, __import__("random").Random(1), ("heavy", "serif", "round"))
                assert all(0 <= b.first < len(g) for b in boxes)
                assert g and all(abs(x.x) <= 500 and abs(x.y) <= 300 for x in g), (lay, text)
        assert "".join(ls.graphemes("가👨‍👩‍👧é")) == "가👨‍👩‍👧é" and len(ls.graphemes("가👨‍👩‍👧é")) == 3
        # 가사가 없는 곡: 소리가 나면 스펙트럼 (찾는 중 · 예전 엔진이면 곡명 그대로), 다시 가사가 나오면 꺼짐
        from app.ui import lyrics_spectrum as sp, lyrics_motion as lm_
        assert set(sp.THEMES) == set(lm_.NAMES) and {x for v in sp.THEMES.values() for x in v} == set(sp.STYLES)
        sx = ls.LyricsStage(lambda: 0.0)
        sx.resize(900, 500)
        sx.set_song("연주곡", "가수", st.pal)
        sx.waiting = True
        sx.set_lines([], True, True, 0, "찾는 중")
        loud = [0.1 * 0.9 ** i for i in range(48)]
        sx.spec.push(loud)
        sx.tick()
        assert not sx.spec_on
        sx.waiting = False
        sx.set_lines([], True, True, 0, "못 찾았어요")
        sx.spec.push(None)
        sx.advance(0.02)
        assert not sx.spec_on and sx.scenes_at(0.0), "소리 정보가 없으면 곡명"
        for name in lm_.NAMES:
            sx.set_theme(name)
            for _ in range(130):                             # 43초: 모양 셋이 모두 나옴
                sx.spec.push(loud)
                sx.advance(0.33)
                if sx._spec_t % sp.PERIOD_S < 1.0:
                    sx.grab()
            sx.grab()
        assert sx.spec_on and max(sx.spec.v) > 0.9 and all(0 <= x <= 1 for x in sx.spec.v + sx.spec.cap)
        quiet = sp.Spectrum()
        for _ in range(400):
            quiet.push([x * 0.02 for x in loud])
        assert max(quiet.want) > 0.85, "볼륨이 작아도 채움"
        sx.spec.push(None)
        for _ in range(300):
            sx.advance(0.02)
        t0 = sx._spec_t
        sx.advance(0.02)
        assert sx.spec_on and sx._spec_t == t0 and not any(sx.spec.v), "멈추면 가만히"
        sx.set_lines(list(p.result.lines), True, True, 60, "")
        assert not sx.spec_on
        sx.deleteLater()
        # 테마: 모두 그려지고, 글자가 잘 보이고, 같은 시각은 같은 그림. 곡마다 저장
        from app.ui import lyrics_motion as lm
        from app.ui.lyrics_view import Palette
        from PySide6.QtGui import QColor
        gray, red = Palette(QColor(30, 30, 30), QColor(236, 236, 242), QColor(150, 156, 172), 0.0, 0.3), st.pal
        for name in lm.NAMES:
            for pal in (gray, red):
                look = lm.make_look(name, pal, 7)
                assert all(lm.contrast(x.ink, x.bg) >= 4.5 and lm.contrast(x.a, x.bg) >= 2.5 for x in look.schemes), name
                assert set(look.motifs) <= set(lm.MOTIFS) and set(look.layouts) <= set(ls.LAYOUTS) and set(look.faces) <= set(lm.FACES)
            p.set_theme(name)
            assert st.look.name == name and p.finder.store.look(p.track)["theme"] == name
            for pos in (6.7, 7.2, 10.6, 10.8, 13, 25, 37):
                state(pos)
                st.grab()
                assert set(look.idles) <= {"float", "wave", "hop", "wobble", "shiver", "drift"}
        # 효과마다: 나오는 중 · 서 있을 때 · 사라지는 중 모두 그려지고, 다 나온 뒤에는 글자가 제자리
        fxs = {f for n in lm.NAMES for f in (lm.make_look(n, red, 7).enters + lm.make_look(n, red, 7).exits)}
        assert {"shards", "dust", "turn", "streak", "shatter", "melt", "implode"} <= fxs
        sc_ = ls.build_scene("너와 나 다시 만날 때까지", 1, 5, 0.0, 4.0, 900, 500, st.look)
        from PySide6.QtGui import QImage, QPainter
        im = QImage(900, 500, QImage.Format.Format_RGB32)
        for f in fxs:
            sc_.enter = sc_.exit = f
            for at in (0.1, 0.6, 3.9, 4.1, 4.4):
                q = QPainter(im)
                st._paint_scene(q, sc_, st._scheme(0), at, 900.0, 500.0)
                q.end()
            m_ = [ls.motion(sc_, x, 3.9, 900, 500) for x in sc_.glyphs]
            assert all(abs(v[0] - x.x) < 1 and abs(v[1] - x.y) < 1 and v[5] == 1 and v[7] is None for v, x in zip(m_, sc_.glyphs)), f
        L_ = lambda *ts: [type(p.result.lines[0])(float(i), t) for i, t in enumerate(ts)]  # noqa: E731
        assert ls.chorus(L_("가나다", "사랑해 너를", "라마바", "사랑해, 너를", "하하하")) == {1, 3} and not ls.chorus(L_("가나다", "가나다"))
        st.clock = lambda: 14.3
        a = st.grab().toImage()
        st.clock = lambda: 41.0
        st.grab()
        st.clock = lambda: 14.3
        assert st.grab().toImage() == a, "되감아도 같은 장면"
        st.clock = p.clock
        assert set(lyrics_llm.THEMES) == set(lm.NAMES)
        assert len({lm.choose(red, 4.0, i) for i in range(40)}) >= 4 and lm.choose(gray, 1.5, 1) != "glitch", "곡마다 다르게"
        keep = p.offset
        p.set_theme("")
        assert st.want == "" and p.finder.store.look(p.track) == {} and p.finder.store.get(p.track).offset == keep
        # AI 가 고르기: 켜지 않으면 안 묻고, 잘못된 응답이면 그대로
        lyrics_llm.connect(lambda *a: 'x {"theme": "night", "words": ["마지막", "없는말"]}')
        p._auto_look()
        assert not p.finder._look_busy
        p.act_look.trigger()
        wait(lambda: st.want == "night")
        assert st.hot == ("마지막",) and p.finder.store.look(p.track)["ai"]
        lyrics_llm.connect(lambda *a: "모르겠어요")
        p.ask_look()
        wait(lambda: not p._look_asked)
        assert st.want == "night"
        p._show_theme()
        assert p.theme_acts["night"].isChecked()
        lyrics_llm.connect(None)
        # 월페이퍼와 번갈아
        w.backdrop.here = False
        w.wall_page.scope.setCurrentIndex(w.wall_page.scope.findData("all"))
        w.wall_page.tab_changed()
        assert not w.backdrop.here
        p.chk_art.setChecked(False)
        assert w.backdrop.here
        p.chk_art.setChecked(True)
        w.tabs.setCurrentIndex(0)
        assert w.backdrop.here and not p.watcher.running, "다른 탭은 그대로"
        w.tabs.setCurrentIndex(w._lyrics_tab)
        p.chk_art.setChecked(False)
        # 작은 창: 같은 가사 · 색, 앱 창을 숨겨도 계속. 키네틱일 때만 레벨을 씀
        from PySide6.QtCore import QRect
        from app.ui import lyrics_mini as lmini
        p.btn_mini.click()
        m = p.mini
        assert m.isVisible() and p.btn_mini.isChecked() and [r.text for r in m.view.rows] == [r.text for r in v.rows] and m.view.pal is v.pal
        assert m.view.isVisible() and not m.stage.isVisible() and m.keys["next"].isEnabled()
        m.keys["next"].click()
        assert p.watcher._todo[-1:] == ["next"]
        m.bg.setValue(0)
        m.grab()
        m.bg.setValue(70)
        # 작은 창 재생바: 큰 재생바와 같은 시각, 옮기면 같은 곳으로
        p.poll()
        ms = m.seek_bar
        assert ms is not p.seek_bar and ms.duration == p.seek_bar.duration > 0 and abs(ms.pos - p.seek_bar.pos) < 0.5
        p.watcher._seek = None
        ms.seek.emit(20.0)
        assert abs(p.watcher._seek - 20) < 0.01
        ms.grab()
        # 배경: 단추를 누르면 세로 슬라이더 팝업, 막 닫힌 팝업은 같은 누름으로 다시 안 열림
        m.btn_bg.click()
        assert m.bg_pop.isVisible() and m.bg_pop.label.text() == "70%"
        m.bg_pop.hide()
        m.btn_bg.click()
        assert not m.bg_pop.isVisible()
        m.bg_pop.closed_at = 0.0
        m.btn_bg.click()
        assert m.bg_pop.isVisible()
        w.hide()
        assert p.watcher.running and p._poll.isActive() and not w._meter_timer.isActive()
        m.chk_art.setChecked(True)
        assert m.stage.isVisible() and not m.view.isVisible() and not m.btn_bg.isEnabled() and not m.bg_pop.isVisible() and w._meter_timer.isActive() and not p.chk_art.isChecked()
        p.set_theme("neon")
        assert m.stage.look.name == "neon" == p.stage.look.name
        p.chk_art.setChecked(False)
        m.grab()
        m.setGeometry(40, 50, 500, 160)
        assert m.edges_at(QPoint(2, 2)) == Qt.Edge.LeftEdge | Qt.Edge.TopEdge and not m.edges_at(QPoint(250, 80))
        m.btn_close.click()
        assert not p.watcher.running and not w._meter_timer.isActive() and not p.btn_mini.isChecked()
        assert lp.prefs()["mini"] == {"rect": [40, 50, 500, 160], "bg": 70, "art": True}
        w.show()
        p.btn_mini.click()
        assert p.mini is m and m.isVisible()
        m.chk_art.setChecked(False)
        m.close()
        sc = [QRect(0, 0, 1920, 1040)]
        assert lmini.place([100, 100, 500, 200], sc) == QRect(100, 100, 500, 200)
        for bad in (None, [5000, 100, 500, 200], ["x"], [0, 0, 0, 0]):
            assert sc[0].contains(lmini.place(bad, sc)), bad
        from PySide6.QtCore import QSize
        assert lmini.pop_place(QRect(100, 500, 40, 24), QSize(50, 150), sc[0]) == QPoint(94, 346)
        assert lmini.pop_place(QRect(0, 10, 40, 24), QSize(50, 150), sc[0]) == QPoint(0, 37), "위에 자리가 없으면 아래로"
        # 못 찾은 곡 · 곡이 없어짐
        FakeFinder.found = False
        state(0, "다른 곡")
        wait(lambda: p.result is not None and p.track.title == "다른 곡")
        assert "못 찾았어요" in v.message and not v.rows and not p.btn_early.isEnabled() and p.offset == 0
        p.watcher.state = None
        wait(lambda: p.track is None)
        assert not p.btn_pick.isEnabled()
        # 시계: 조금 어긋난 보고에는 뒤로 안 가고, 크게 다르면 바로
        c = lp.SongClock()
        s = np_.State("a", "b", "", "", True, 10, 100, 60)
        assert c.position(s, 100) == 10
        s2 = np_.State("a", "b", "", "", True, 10.9, 101, 60)
        assert 10.75 < c.position(s2, 101) < 10.95 and c.position(np_.State("a", "b", "", "", True, 30, 101, 60), 101) == 30
        w.lyrics.shutdown()
        w.hide()
    finally:
        np_.Watcher, ly.Finder = real, rf


def test_vital_dsp():
    """DSP 탭의 딸깍 인핸서: 노브 ↔ 블록, 알림 글, RESET."""
    from app.core import vital
    from app.ui.block_editors import VitalEditor as VE
    for key in vital.PARAMS:
        for v in range(vital.PARAMS[key][1], vital.PARAMS[key][2] + 1, 100 if key in VE.LOG else 1):
            assert VE.value(key, VE.pos(key, v)) == v, (key, v)
    assert VE._drive_text(0) == "0 dB" and VE._drive_text(100) == "+5.6 dB" and VE._drive_text(-100) == "-20.7 dB"
    assert VE._bass_text(0) == "0" and VE._bass_text(-12) == "Soft 12" and VE._bass_text(40) == "Tight 40"
    w = pw.ProcessorWindow()
    calls = []
    w.apply = lambda quiet=False: calls.append(1) or True
    w.show()
    w.show_dsp()
    d = w.dsp
    assert list(d.cards) == list(chains.DSP_KINDS) and "vital" not in d.checks and d.cards["vital"].isHidden()
    sw = d.vital.switches
    assert list(d.vital.knobs) == ["drive", "soft", "bass", "bass_comp", "mid_hi", "process", "lc_freq", "lc_gain", "expander"], "원본 차례"
    assert [sw[k].text() for k in vital.SWITCHES] == ["Drive", "Bass", "Mid-Hi Tune", "LC-EQ", "Stereo Expander"]
    assert not any(x.toolTip() for x in sw.values())
    assert not any(x.isChecked() for x in sw.values()) and not any(k.dial.isEnabled() for k in d.vital.knobs.values())
    d.add("vital")
    b = chains.dsp_block(w._chain(), "vital")
    on = lambda: [k for k in vital.SWITCHES if b.params[k]]  # noqa: E731
    assert b.enabled and on() == list(vital.SWITCHES) and not d.cards["vital"].isHidden(), "넣으면 바로 다 켜짐"
    for k in vital.SWITCHES:
        sw[k].click()
    assert not b.enabled and not d.cards["vital"].isHidden(), "다 꺼도 카드는 남음"
    sw["bass_on"].click()                                   # 누른 것만 켜짐
    assert b.enabled and on() == ["bass_on"] and d.vital.knobs["bass_comp"].dial.isEnabled() and not d.vital.knobs["lc_gain"].dial.isEnabled()
    assert d.vital.knobs["process"].dial.isEnabled() and not d.warns["vital"].text(), "Bass 는 0 이어도 걸림"
    assert b.params["bass"] == -12 and d.vital.knobs["bass"].dial.mark == -12 and d.vital.knobs["bass"].value_lb.text() == "Soft 12"
    d.vital.knobs["process"].dial.setValue(0)
    d.vital.on_change("")
    assert "노브가 0" in d.warns["vital"].text()
    d.vital.knobs["process"].dial.setValue(50)
    sw["bass_on"].click()
    assert not b.enabled and not d.warns["vital"].text() and not d.vital.knobs["process"].dial.isEnabled(), "다 끄면 딸깍 인핸서 가 꺼짐"
    sw["lc_on"].click()
    assert b.enabled and on() == ["lc_on"] and not d.vital.knobs["process"].dial.isEnabled()
    for k in ("bass_on", "mid_hi_on", "expander_on", "harmonics_on"):
        sw[k].click()
    assert on() == list(vital.SWITCHES)
    d.vital.knobs["bass"].dial.setValue(25)
    sw["bass_on"].click()
    assert b.params["bass"] == 25 and vital.live(b.params)["bass"] == 0 and d.vital.knobs["bass"].dial.value() == 25, "꺼도 값은 남음"
    sw["bass_on"].click()
    d.vital.knobs["bass"].dial.setValue(0)
    b = chains.dsp_block(w._chain(), "vital")
    assert b.enabled and w._chain().blocks[-1] is b and d.vital.isEnabled()
    d.vital.knobs["bass"].dial.setValue(40)
    d.vital.knobs["mid_hi"].dial.setValue(VE.pos("mid_hi", 6000))
    assert b.params["bass"] == 40 and b.params["mid_hi"] == 6000 and "kHz" in d.vital.knobs["mid_hi"].value_lb.text()
    # 스크롤 한 칸 = 1 % · 0.1 kHz (어느 자리에서든)
    def wheel(dial, n, delta=120):
        for _ in range(abs(n)):
            app.sendEvent(dial, QWheelEvent(QPointF(9, 9), QPointF(9, 9), QPoint(), QPoint(0, delta if n > 0 else -delta), Qt.MouseButton.NoButton,
                                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
    for key, start, step in (("process", 50, 1), ("bass", -2, 1), ("lc_gain", 3, 1), ("mid_hi", 1000, 100), ("mid_hi", 9800, 100), ("lc_freq", 19500, 100)):
        dial = d.vital.knobs[key].dial
        dial.setValue(VE.pos(key, start))
        for k in range(1, 5):
            wheel(dial, 1)
            assert b.params[key] == start + k * step, (key, b.params[key])
        wheel(dial, -4)
        assert b.params[key] == start
    dial = d.vital.knobs["process"].dial
    wheel(dial, 3, 40)
    assert b.params["process"] == 51, "터치패드는 모아서 한 칸"
    from app.ui.block_editors import Knob
    knob = Knob("시험", 0, 100)
    r = knob.dial
    r.setValue(50)
    wheel(r, 1)
    assert r.value() == 51
    # Split Bass: Soft 노브가 나오고 Bass 노브는 Tight 만 (끄면 원래 Bass 값으로)
    d.vital.knobs["bass"].dial.setValue(-40)
    kb, ks, sp = d.vital.knobs["bass"], d.vital.knobs["soft"], d.vital.btn_split
    assert ks.isHidden() and sp.isEnabled() and not sp.isChecked()
    sp.click()
    assert b.params["split"] == 1 and not ks.isHidden() and ks.dial.value() == 50 and (kb.dial.minimum(), kb.dial.value(), kb.value_lb.text(), kb.dial.mark) == (0, 0, "0", None)
    kb.dial.setValue(30)
    ks.dial.setValue(70)
    assert (b.params["bass"], b.params["tight"], b.params["soft"], kb.value_lb.text()) == (-40, 30, 70, "Tight 30")
    d.refresh()
    assert sp.isChecked() and kb.dial.value() == 30 and b.params["bass"] == -40, "다시 채워도 그대로"
    sw["bass_on"].click()
    assert not sp.isEnabled() and not ks.dial.isEnabled() and not kb.dial.isEnabled()
    sw["bass_on"].click()
    sp.click()
    assert b.params["split"] == 0 and ks.isHidden() and (kb.dial.minimum(), kb.dial.value(), kb.value_lb.text(), kb.dial.mark) == (-100, -40, "Soft 40", -12)
    assert (b.params["tight"], b.params["soft"]) == (30, 70), "나눴을 때의 값은 남음"
    # Mid-Hi Tune 따로 끄기
    d.vital.knobs["bass"].dial.setValue(0)
    for k in ("lc_gain", "expander", "drive"):
        d.vital.knobs[k].dial.setValue(0)
    sw["mid_hi_on"].click()
    assert b.params["mid_hi_on"] == 0 and not d.vital.knobs["mid_hi"].dial.isEnabled() and not d.warns["vital"].text()
    sw["bass_on"].click()
    assert "노브가 0" in d.warns["vital"].text()
    sw["bass_on"].click()
    sw["mid_hi_on"].click()
    assert b.params["mid_hi_on"] == 1 and d.vital.knobs["mid_hi"].dial.isEnabled() and not d.warns["vital"].text()
    d.vital.knobs["process"].dial.setValue(0)
    d.vital.knobs["drive"].dial.setValue(30)
    d.vital.on_change("")
    assert "Drive" in d.warns["vital"].text() and not d.warns["vital"].isHidden()
    d.vital.knobs["process"].dial.setValue(60)
    d.vital.knobs["expander"].dial.setValue(30)
    d.checks["crossfeed"].click()
    assert "반대로" in d.warns["vital"].text()
    d.resets["vital"].click()
    assert vital.clean(b.params) == vital.clean({}) and d.vital.knobs["bass"].dial.value() == -12 and b.params["mid_hi"] == 2000 and b.enabled
    # 노브를 돌리고 적용될 때 글이 바뀌어도 그래프 · 노브 자리가 그대로
    w.apply_lb.setText("")
    d._timer.stop()
    app.processEvents()
    app.processEvents()                                     # (앞에서 숨긴 글의 자리는 두 번째에야 다 잡힘)
    size = (d.plot.height(), d.cards["vital"].geometry())
    for text, exp in (("보냈어요 (12:00:00)", 30), ("스피커: 적용됨\n헤드폰: 적용됨\n모니터: 적용됨", 0), ("", 30)):
        w.apply_lb.setText(text)
        d.vital.knobs["expander"].dial.setValue(exp)
        d.vital.on_change("")
        d._draw(None, "글" if exp else "")
        app.processEvents()
        assert (d.plot.height(), d.cards["vital"].geometry()) == size and w.apply_lb.text() == text
    w.engine_outdated = lambda: True
    d.refresh()
    assert "엔진 업데이트" in d.warns["vital"].text()
    keep = pw.engine_ctl.build_update_commands
    pw.engine_ctl.build_update_commands = lambda: []
    try:
        calls.clear()
        w.run_setup = lambda *a: True
        from app.core import auto_mode
        real = auto_mode.running
        auto_mode.running = lambda: {"wallpaper64.exe"}
        try:
            assert w.update_engine(ask=False) and calls == [1], "엔진을 바꾸면 설정을 새 눈금으로 다시 보냄"
        finally:
            auto_mode.running = real
        assert "월페이퍼 엔진을 껐다" in w._toast_lb.text()
    finally:
        pw.engine_ctl.build_update_commands = keep
    w.hide()


def test_fold_handle():
    """접기 막대: 한 번 누를 때마다 접고 폄. 접어도 펴도 같은 자리, 막대 옆은 월페이퍼 자리."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    w = pw.ProcessorWindow()
    w.resize(1100, 700)
    at = [QPoint(550, 350)]

    class Cursor:
        @staticmethod
        def pos():
            return w.centralWidget().mapToGlobal(at[0])
    real, pw.QCursor = pw.QCursor, Cursor
    active = type(w.backdrop).active
    try:
        w.show()
        w.tabs.setCurrentIndex(w._wall_tab)
        app.processEvents()
        p, h, c = w.wall_page, w.fold_handle, w.centralWidget()
        assert not h.isVisible(), "배경이 없으면 막대도 없음"
        type(w.backdrop).active = True
        p.tab_changed()
        assert h.isVisible() and not h.folded and "접기" in h.toolTip()
        here = h.geometry()
        assert here.bottom() == c.height() - 1 and abs(here.center().x() - c.width() // 2) <= 1
        QTest.mouseClick(h, Qt.MouseButton.LeftButton)
        app.processEvents()
        assert w._viewing and h.folded and h.geometry() == here and "펴기" in h.toolTip() and not p.lib_card.isVisible()
        assert w._empty_at(0, 0)
        at[0] = QPoint(60, c.height() - 8)
        assert w._empty_at(0, 0), "막대 옆은 월페이퍼가 마우스를 받음"
        at[0] = here.center()
        assert not w._empty_at(0, 0)
        at[0] = w.tabs.mapTo(c, w.tabs.rect().center())
        assert w.tabs.isVisible() and not w._empty_at(0, 0), "위 탭은 늘 보임"
        w.resize(1180, 740)
        app.processEvents()
        assert h.geometry().bottom() == c.height() - 1 and abs(h.geometry().center().x() - c.width() // 2) <= 1
        QTest.mouseClick(h, Qt.MouseButton.LeftButton)
        assert not w._viewing and not h.folded and p.lib_card.isVisible()
        w.tabs.setCurrentIndex(0)
        assert not h.isVisible()
        w.hide()
    finally:
        type(w.backdrop).active = active
        pw.QCursor = real


def test_wallpaper_page():
    import time
    from app.core import wallpapers as wp
    from app.ui import wallpaper_page as wpg
    eng = _fake_engine(TMP / "steam2")
    steam, wp.steam_dir = wp.steam_dir, lambda: None
    try:
        w = pw.ProcessorWindow()
        p = w.wall_page
        assert w.tabs.tabText(w._wall_tab) == "월페이퍼" and [w.tabs.tabText(i) for i in range(6)] == ["보정", "모드", "DSP", "스템EQ", "가사", "월페이퍼"]
        assert not w.backdrop.active and w._glass is None, "처음엔 꺼짐"

        def load():
            end = time.time() + 10
            while p._box is not None and time.time() < end:
                app.processEvents()
                time.sleep(0.01)
            assert p._box is None
        assert p.set_engine(str(eng))
        load()
        assert p.view.count() == 4 and p.engine == eng
        p.chk_audio.setChecked(True)
        assert [x.title for x in p.shown] == ["나 씬", "웹"]
        p.chk_audio.setChecked(False)
        # 고르면 바로 켜지고 카드가 비침. 영상 소리는 기본으로 꺼짐
        p.choose(p.shown[1])
        d = wpg.prefs()
        assert d["on"] and d["id"] == p.shown[1].id and p.chk_on.isChecked() and not d["sound"] and not w.backdrop.sound
        w._apply_glass()
        assert w.backdrop.active and w._glass == (d["tint"], d["card"]) and w.plot.backgroundBrush().color().alpha() == 0
        # 보이는 곳: 모든 탭 ↔ 월페이퍼 탭만
        w.tabs.setCurrentIndex(0)
        assert w.backdrop.here and w._glass is not None
        p.scope.setCurrentIndex(p.scope.findData("tab"))
        assert not w.backdrop.here and w._glass is None and wpg.prefs()["scope"] == "tab"
        w._apply_glass()
        assert w.plot.backgroundBrush().color().alpha() == 255 and w.styleSheet() == ""
        w.tabs.setCurrentIndex(w._wall_tab)
        assert w.backdrop.here and w._glass is not None
        # 접기: 이 탭에서만. 위 탭과 막대만 남음
        w.show()
        w.apply_lb.setText("스피커 (시험)")
        bar = w.fold_handle
        assert w.apply_lb.isVisible() and bar.isVisible() and not bar.folded
        bar.clicked.emit()
        app.processEvents()
        assert w._viewing and not p.lib_card.isVisible() and not p.top_card.isVisible() and not w.rail.isVisible()
        assert bar.isVisible() and bar.folded and w.tabs.isVisible() and not w.head_right.isVisible() and w.backdrop.interactive
        w.apply_lb.setText("스피커 (시험)")
        assert not w.apply_lb.isVisible(), "적용 중인 장치 글은 숨김"
        w.err_lb.setText("오류")
        assert w.err_lb.isVisible()
        w.err_lb.setText("")
        from app.ui import common
        p.set_status("월페이퍼 엔진이 꺼져 있어요")
        assert common.last_toast == "월페이퍼 엔진이 꺼져 있어요" and not p.btn_start.isHidden(), "접은 동안의 안내는 잠깐 띄움"
        p.set_status("")
        assert w._glass[0] == 0, "배경을 가리지 않음"
        w.tabs.setCurrentIndex(0)
        assert not w._viewing and w.rail.isVisible() and w.head_right.isVisible() and not w.backdrop.interactive
        app.processEvents()
        assert w.apply_lb.isVisible() and not bar.isVisible()
        w.tabs.setCurrentIndex(w._wall_tab)
        assert w._viewing, "켜 두면 계속"
        from PySide6.QtTest import QTest
        from PySide6.QtCore import Qt
        QTest.keyClick(w, Qt.Key.Key_Escape)
        assert not w._viewing and p.lib_card.isVisible() and not wpg.prefs()["view"]
        QTest.keyClick(w, Qt.Key.Key_Escape)
        assert w._viewing and wpg.prefs()["view"]
        p.quality.setCurrentIndex(0)
        assert w.backdrop.quality == 0.5
        # 다시 켜도 그대로
        w2 = pw.ProcessorWindow()
        assert w2.backdrop.active and w2.backdrop.wall.title == "나 씬" and w2.wall_page.scope.currentData() == "tab"
        assert wpg.prefs()["view"] and w2.backdrop.quality == 0.5
        w2.tabs.setCurrentIndex(w2._wall_tab)
        assert w2._viewing
        w2.backdrop.shutdown()
        w2.tray.shutdown()
        # 직접 넣은 영상
        f = TMP / "내 영상.mp4"
        f.write_bytes(b"x")
        p.add_paths([str(f)])
        load()
        assert p.shown[0].mine and w.backdrop.wall.title == "내 영상"
        p.view.setCurrentRow(0)
        p.remove_file()
        load()
        assert not w.backdrop.active and w._glass is None and f.exists() and not any(x.mine for x in p.items)
        w.hide()
        w.backdrop.shutdown()
        w.tray.shutdown()
    finally:
        wp.steam_dir = steam
        from app.core import ui_prefs
        ui_prefs.put("wallpaper", {})


def test_wallpaper_engine_off():
    """월페이퍼 엔진이 꺼지면 멈춘 그림 대신 기본 테마 · 켜지면 저절로 다시 · 꺼지는 중인 엔진을 다시 켜지 않음."""
    from app.core import wallpapers as wp
    from app.ui import backdrop as bd, wallpaper_page as wpg
    eng = _fake_engine(TMP / "steam3")
    run, alive, opened = [True], [True], []
    names = ("running_exe", "open_window", "alive", "close", "place", "set_hit")
    keep = {n: getattr(bd.we, n) for n in names}
    keep2 = wp.steam_dir, bd.supported, bd.set_see_through, bd.client_rect
    wp.steam_dir = lambda: None
    bd.we.running_exe = lambda _d: Path("wallpaper64.exe") if run[0] else None
    bd.we.open_window = lambda *_a: (opened.append(1), alive.__setitem__(0, True), 77)[2]
    bd.we.alive = lambda _h: alive[0]
    bd.we.close = bd.we.place = bd.we.set_hit = lambda *_a, **_k: None
    bd.supported, bd.set_see_through, bd.client_rect = lambda: True, lambda *_a: None, lambda _h: (0, 0, 0, 0)
    try:
        w = pw.ProcessorWindow()
        p, b = w.wall_page, w.backdrop
        assert p.set_engine(str(eng))
        _wait(lambda: p._box is None)
        w.show()
        w.tabs.setCurrentIndex(w._wall_tab)
        p.choose(next(x for x in p.shown if x.needs_engine))
        _wait(lambda: b.we_hwnd == 77)
        b._watch.stop()                                          # 1초마다 보는 것을 손으로
        b._opened_at -= 60
        assert b.shown and w._glass is not None and w.fold_handle.isVisible()
        p.set_folded(True)
        assert w._viewing
        alive[0] = False                                         # 창이 먼저 닫히고
        b._check_engine()
        assert len(opened) == 1, "꺼지는 중일 수 있어 바로 안 엶"
        run[0] = False                                           # 엔진도 꺼짐
        b._check_engine()
        assert not b.shown and w._glass is None and b.win.isHidden() and not w.fold_handle.isVisible()
        assert not w._viewing and p.top_card.isVisible() and "기본 테마" in p.status_lb.text() and not p.btn_start.isHidden()
        w.tabs.setCurrentIndex(0)
        w.tabs.setCurrentIndex(w._wall_tab)
        b._check_engine()
        assert w._glass is None and b.win.isHidden() and b.active, "탭을 옮겨도 그대로, 고른 것은 기억"
        run[0] = True
        b._check_engine()
        _wait(lambda: b.we_hwnd == 77)
        b._watch.stop()
        assert len(opened) == 2 and b.shown and w._glass is not None and w._viewing and p.btn_start.isHidden(), "접어 둔 것도 그대로"
        run[0] = alive[0] = False                                # 연 지 얼마 안 돼 엔진이 꺼져도 '다시 골라 주세요'가 아님
        b._check_engine()
        assert not b.shown and not b._failed
        p.set_on(False)
        assert not b.active and w._glass is None
        w.hide()
        b.shutdown()
        w.tray.shutdown()
    finally:
        for n, f in keep.items():
            setattr(bd.we, n, f)
        wp.steam_dir, bd.supported, bd.set_see_through, bd.client_rect = keep2
        pw.ui_prefs.put("wallpaper", {})


def test_stems():
    """스템 탭: 모델 받기 → 켜짐, 음량 · 음소거 · 이것만 · EQ(표와 점), 장치별, 되돌리기, 상태 글, 가사 싱크."""
    from app.core import stems
    from app.ui import stems_page as sp
    keep = stems.stem_exe, stems.model_ready, stems.Download, FAKE.installed, set(FAKE.attached)
    have = [False, False]

    class DL:
        size, got = 84_000_000, 0

        def __init__(self, six=False):
            self.cancelled, self.six = False, six

        def run(self):
            have[self.six] = True
            return True

    class H:
        state, gpu, ms, error, stats, want = "off", "카드", 94.0, "", {}, None

        def update(self, want, devices=(), six=False):
            self.want, self.six = (want, list(devices)), six
            self.state = "ready" if want else "off"

        def running(self):
            return self.state != "off"

        def live(self, device=""):
            return list(self.stats.values())

        def playing(self, device=""):
            return self.running()

        def retry(self):
            self.state = "off"
        stop = retry
    try:
        stems.stem_exe, stems.model_ready, stems.Download = lambda: Path("x"), lambda six=False: have[six], DL
        FAKE.installed = False
        FAKE.attached.clear()
        w = pw.ProcessorWindow()
        _sync(w)
        w.show()
        w.tabs.setCurrentIndex(w._stems_tab)
        s = w.stems
        assert "엔진을 설치" in s.status_lb.text() and not s.chk_on.isEnabled() and s.btn_model.isHidden()
        w.hide()
        w.tray.shutdown()

        FAKE.installed = True
        FAKE.attached.add(DEV.id)
        chains.save(chains.Setup(), engine_ctl.EngineInfo(True, "", str(CFG), 1))
        w = pw.ProcessorWindow()
        _sync(w)
        w.show()
        w.tabs.setCurrentIndex(w._stems_tab)
        s = w.stems
        s.helper = H()
        ENGINE_OLD[0], w._engine_old = True, None
        s.refresh()
        assert "엔진 업데이트" in s.status_lb.text() and not s.chk_on.isEnabled()
        ENGINE_OLD[0], w._engine_old = False, None
        s.refresh()
        assert "84 MB" in s.status_lb.text() and not s.btn_model.isHidden()
        knob = s.cards["bass"].knob.dial                         # 꺼져 있으면 잠김 (막으로 덮임)
        assert not knob.isEnabled() and not s.ed.isEnabled() and s.points.editor() is None and not s.body.veil.isHidden()
        assert s.six_cb.isEnabled() and s.body.veil.geometry() == s.body.rect()
        s.grab()
        s.chk_on.click()                                         # 모델을 받고 → 켜짐
        assert knob.isEnabled() and s.ed.isEnabled() and s.points.editor() is s.ed and s.body.veil.isHidden()
        c = w.setup.main_chain()
        assert have[0] and c.stems["on"] and s.chk_on.isChecked() and s.btn_model.isHidden(), s.status_lb.text()
        assert s.helper.want == (True, [DEV.id]) and "0.6초 늦게" in s.status_lb.text()
        assert "StemSplit: Delay 600 Auto" in chains_txt() and "Copy: L=L+" not in chains_txt()
        assert "스템" in w.chain_cb.currentText()

        s.cards["bass"].knob.dial.setValue(8)
        assert c.stems["bass"]["gain"] == 4.0 and s.sel == "bass" and "베이스" in s.eq_card.title_lb.text()
        assert "Channel: BASSL BASSR\nPreamp: 4.00 dB" in chains_txt()
        s.select("vocals")
        s.ed.add_filter(fc=3000.0, gain=4.0)
        assert s.cards["vocals"].note.text() == "EQ 1" and "Fc 3000 Hz Gain 4 dB" in chains_txt()
        assert s.points.points_xy()[0][1] == 4.0 and s.plot.plotItem.vb.editor is s.points
        s.points.on_drag(0, 2000.0, 6.0)
        n = len(w._history)
        w.apply(quiet=True)
        assert len(w._history) == n, "끄는 중에는 되돌리기에 안 남김"
        s.points.on_drag(0, 2000.0, 6.0, finish=True)
        assert c.stems["vocals"]["filters"][0]["fc"] == 2000.0 and "Fc 2000 Hz Gain 6 dB" in chains_txt()
        assert all(not x["ch"].isVisible() for x in s.ed.row_w.values() if "ch" in x)
        s.cards["drums"].btn_solo.click()
        assert s.cards["vocals"].note.text() == "안 들림" and s.cards["drums"].note.text() == ""
        assert "VOCL VOCR" not in chains_txt() and "-1*VOCL" in chains_txt()
        s.cards["drums"].btn_solo.click()
        s.cards["bass"].chk_use.click()                          # 잠깐 끄기: 설정은 남고 소리에서만 빠짐
        assert "BASSL" not in chains_txt() and c.stems["bass"]["gain"] == 4.0 and not s.cards["bass"].knob.isEnabled()
        s.cards["bass"].chk_use.click()
        assert "Channel: BASSL BASSR" in chains_txt() and s.cards["bass"].knob.isEnabled()
        # 여섯 갈래: 모델을 받고 바뀜
        assert [k for k in s.cards if not s.cards[k].isHidden()] == ["vocals", "bass", "other", "drums"]
        s.six_cb.setCurrentIndex(1)
        s.six_cb.activated.emit(1)
        assert have[1] and c.stems["six"] and s.helper.six and s.six_cb.currentIndex() == 1
        assert [k for k in s.cards if not s.cards[k].isHidden()] == list(stems.KEYS) and "품질" in s.cards["piano"].warn_lb.text()
        s.cards["piano"].btn_mute.click()
        assert "-1*PNOL" in chains_txt()
        s.six_cb.setCurrentIndex(0)
        s.six_cb.activated.emit(0)
        assert not c.stems["six"] and not s.helper.six and "PNOL" not in chains_txt() and s.sel == "vocals"
        # 지연 자동: 자꾸 늦으면 늘리되 되돌리기에는 안 남고, 화면은 실제 길이
        n = len(w._history)
        s.helper.stats = {stems.gid_of(DEV.id): {"missed": 0, "flag": 1, "delay": 600.0, "t": time.monotonic()}}
        s._auto.SETTLE = s._auto.SPACING = 0.0
        for m in (0, 10, 20):
            s.helper.stats[stems.gid_of(DEV.id)]["missed"] = m
            s.tick()
        w.apply(quiet=True)
        assert c.stems["delay"] == 1000 and c.stems["auto"] and "Delay 1000 Auto" in chains_txt() and len(w._history) == n
        assert "조용해질 때" in s.status()[0] and s.delay_s() == 0.6
        s.helper.stats[stems.gid_of(DEV.id)]["delay"] = 1000.0
        s._missed.clear()
        assert "1초 늦게" in s.status()[0] and "자동" in s.status()[0] and s.delay_s() == 1.0, s.status()
        s.helper.stats = {}
        s.delay_cb.setCurrentIndex(0)
        s.delay_cb.activated.emit(0)
        assert c.stems["delay"] == 600 and c.stems["auto"]
        s.cards["other"].btn_mute.click()
        assert c.stems["other"]["mute"]
        w.undo()                                                 # 되돌리면 새 설정 객체 → 화면도
        c = w.setup.main_chain()
        assert not c.stems["other"]["mute"] and not s.cards["other"].btn_mute.isChecked()
        s.select("vocals")
        assert s.ed.block.params["filters"] is c.stems["vocals"]["filters"]
        s.ed.set_values(0, gain=-3.0)
        s.ed.on_change("")
        assert c.stems["vocals"]["filters"][0]["gain"] == -3.0

        # 장치마다 따로: 장치 것을 켜면 그것이 대신
        w._fill_chains(select=1)                                  # '+ 장치 추가…' 로 고른 것처럼
        dev = w._chain()
        assert dev.device == DEV.id and not s.chk_on.isChecked() and "'모든 장치'의 설정" in s.status_lb.text(), s.status_lb.text()
        assert s.ed.block.params["filters"] == []
        s.ed.add_filter(fc=500.0, gain=1.0)                       # 설정이 없던 장치에 필터부터
        assert dev.stems[s.sel]["filters"][0]["fc"] == 500.0
        s.chk_on.click()
        s.delay_cb.setCurrentIndex(3)
        s.delay_cb.activated.emit(3)
        assert dev.stems["delay"] == 1500 and not dev.stems["auto"] and "1.5초 늦게" in s.status_lb.text()
        assert w.setup.stems_for(dev) is dev.stems and chains_txt().count("StemSplit") == 2
        w._volume_device = lambda: DEV.id
        assert s.delay_s() == 1.5
        t = w.lyrics.clock()
        s.helper.state = "loading"
        assert s.delay_s() == 0 and w.lyrics.clock() - t > 1.4
        s.helper.state = "ready"
        s.reset()
        assert dev.stems["on"] and dev.stems["delay"] == 1500 and not dev.stems[s.sel]["filters"]

        for state, word in (("slow", "그래픽 카드"), ("error", "멈춰서"), ("loading", "준비하는 중")):
            s.helper.state = state
            s.show_status()
            assert word in s.status_lb.text() and s.btn_model.isHidden() == (state != "error")
        s.helper.state = "ready"
        s.helper.stats = {"x": {"missed": 5, "flag": 1, "t": time.monotonic()}}
        s.show_status()
        assert "늦어서" not in s.status_lb.text()
        s.helper.stats["x"]["missed"] = 900
        s.show_status()
        assert "계산이 늦어서" in s.status_lb.text()
        w.setup.enabled = False                                  # 전역 EQ 를 잠깐 꺼도 프로그램은 그대로 (다시 켤 때 안 기다리게)
        s.tick()
        assert s.helper.want[0] and "꺼져 있어요" in s.status_lb.text() and s.delay_s() == 0
        w.setup.enabled = True
        s.chk_on.click()
        assert not s.body.veil.isHidden() and not s.cards["bass"].knob.dial.isEnabled() and not s.btn_reset.isEnabled()
        w.setup.main_chain().stems["on"] = False
        s.tick()
        assert s.helper.want == (False, []) and "StemSplit" not in chains.build_text(w.setup, CFG.parent)[0]
        w.hide()
        w.tray.shutdown()
        s.shutdown()
    finally:
        stems.stem_exe, stems.model_ready, stems.Download, FAKE.installed, att = keep
        FAKE.attached.clear()
        FAKE.attached.update(att)


def test_diagnose():
    """설정 → 진단: 점검 결과 · 고치기 버튼 · 보고서 미리 보기와 저장."""
    from app.core import diagnose
    from app.ui import diagnose_dialog as dd
    FAKE.attached.clear()
    FAKE.installed = False
    w = pw.ProcessorWindow()
    _sync(w)
    keep = diagnose.run, QFileDialog.getSaveFileName, w.update_engine
    seen = []
    result = [diagnose.Check("엔진", diagnose.WARN, "예전 버전", "업데이트하세요", "update"),
              diagnose.Check("장치 연결", diagnose.BAD, "풀렸어요", "", "connect", DEV.id), diagnose.Check("가사", diagnose.OK, "돼요")]
    try:
        diagnose.run = lambda f, p=None: (seen.append(f), result)[1]
        d = dd.DiagnoseDialog(w)
        assert "문제 1개" in d.sum_lb.text() and [b.text() for b in d.fix_buttons] == ["엔진 업데이트", "장치 연결"]
        assert seen[0].enabled and seen[0].stems == {} and seen[0].wallpaper == ""
        calls = []
        w.update_engine = lambda ask=True: calls.append(ask)
        d.fix_buttons[0].click()
        assert calls == [False] and len(seen) == 2, "고친 뒤에는 다시 점검"
        d.fix_buttons[1].click()
        assert DEV.id in FAKE.attached and len(seen) == 3
        result[:] = [diagnose.Check("설정 적용", diagnose.WARN, "꺼짐", "", "enable")]
        w.chk_on.setChecked(False)
        d.start()
        d.fix_buttons[0].click()
        assert w.setup.enabled
        out = TMP / "report.zip"
        QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(out), ""))
        n = len(seen)
        r = dd.ReportDialog(w, None, d.checks)
        assert len(seen) == n, "방금 점검한 것을 그대로 씀"
        r.note.setPlainText("끊겨요")
        r.save()
        assert out.is_file() and "끊겨요" in r.view.toPlainText() and not r.btn_folder.isHidden()
        r2 = dd.ReportDialog(w)
        assert len(seen) == n + 1 and r2.btn_save.isEnabled()
        s = sdlg.SettingsDialog(w)
        opened = []
        s.panel._open_dialog = lambda x: opened.append(type(x).__name__)
        s.panel.btn_check.click()
        s.panel.btn_report.click()
        assert opened == ["DiagnoseDialog", "ReportDialog"]
        # 개발자에게: 주소가 없으면 꺼져 있음, 보내기 → 실패하면 파일 저장이 나타나고 → 다시 보내면 접수 번호
        from app.core import feedback
        urls = feedback.SEND_URL, feedback.COFFEE_URL, feedback.send
        try:
            feedback.SEND_URL = feedback.COFFEE_URL = ""
            s = sdlg.SettingsDialog(w)
            assert not s.panel.btn_send.isEnabled() and s.panel.btn_coffee.isHidden()
            feedback.SEND_URL, feedback.COFFEE_URL = "https://script.google.com/macros/s/x/exec", "https://buymeacoffee.com/x"
            s = sdlg.SettingsDialog(w)
            assert s.panel.btn_send.isEnabled() and not s.panel.btn_coffee.isHidden()
            lay = s.panel.btn_send.parent().parent().layout()
            cards = [x.title_lb.text() for x in (lay.itemAt(i).widget() for i in range(lay.count())) if hasattr(x, "title_lb")]
            assert cards[-1] == "개발자에게" and "진단" in cards, cards
            sent = []

            def fake(data, note, contact, head):
                sent.append((data[:2], note, contact, head))
                if len(sent) == 1:
                    raise feedback.SendError("인터넷 없음")
                return "1218-AAAAAA"
            feedback.send = fake
            x = dd.SendDialog(w)
            assert not x.chk_eq.isChecked() and "4_엔진설정" not in x.view.toPlainText() and x.btn_save.isHidden()
            x.chk_eq.setChecked(True)
            assert "4_엔진설정" in x.view.toPlainText()
            x.note.setPlainText("끊겨요")
            x.contact.setText("me")
            x.btn_send.click()
            assert "인터넷 없음" in x.err_lb.text() and not x.btn_save.isHidden() and x.btn_send.isEnabled() and feedback.sent_today() == 0
            x.btn_send.click()
            assert sent[1] == (b"PK", "끊겨요", "me", "주의 설정 적용") and "1218-AAAAAA" in x.done_lb.text()
            assert not x.btn_send.isEnabled() and feedback.sent_today() == 1
            for _ in range(feedback.PER_DAY):
                feedback.count_sent()
            x = dd.SendDialog(w)
            assert not x.btn_send.isEnabled() and not x.btn_save.isHidden()
        finally:
            feedback.SEND_URL, feedback.COFFEE_URL, feedback.send = urls
        # 닫은 뒤에 결과가 와도 괜찮음
        late = []
        w._run_bg = lambda fn, done: late.append(done)
        d = dd.DiagnoseDialog(w)
        d.deleteLater()
        app.sendPostedEvents(d, 52)                               # DeferredDelete
        late[0](result, None)
        w.hide()
        w.tray.shutdown()
    finally:
        diagnose.run, QFileDialog.getSaveFileName, w.update_engine = keep
        FAKE.attached.clear()
        FAKE.installed = False


def test_untrusted_text_and_crash_hook():
    """곡 제목 같은 바깥 글은 글자 그대로. 콘솔이 없는 exe 에서도 오류가 기록되고 창은 하나만."""
    from app.ui import common, quiet_dialogs  # noqa: F401
    evil = '<img src="file://example.invalid/x.png">'
    for lb in (common.hint("x"), common.ElideLabel(), common.StatusLine("#000000"), common.AutoHideLabel("")):
        assert lb.textFormat() == Qt.TextFormat.PlainText
    assert "<img" not in common.plain_tip(evil) and common.plain_tip("R&B \"x\"") == "R&B \"x\""
    import main as entry
    from PySide6 import QtWidgets
    keep = QtWidgets.QApplication, sys.excepthook, sys.__stderr__, QMessageBox.critical
    shown = []

    class Stop(Exception):
        pass

    def stop(*_a):
        raise Stop
    try:
        QtWidgets.QApplication = stop
        try:
            entry.main()
        except Stop:
            pass
        hook = sys.excepthook
        sys.__stderr__ = None

        def crit(*a):
            shown.append(a[2])
            hook(ValueError, ValueError("둘째"), None)             # 창이 떠 있는 동안 또 나는 오류
        QMessageBox.critical = staticmethod(crit)
        for _ in range(3):
            hook(RuntimeError, RuntimeError("첫째"), None)
    finally:
        QtWidgets.QApplication, sys.excepthook, sys.__stderr__, QMessageBox.critical = keep
    log = (TMP / "cfg" / "DDALKKAK_EQ" / "crash.log").read_text("utf-8")
    assert len(shown) == 1 and "첫째" in shown[0] and log.count("첫째") == 1 and log.count("둘째") == 1, (shown, log)


def test_guide_backup_and_device_preamp():
    """첫 실행 안내 (설치 + 연결 한 번에 → 찾기 → 들어 보기) · 장치별 자동 프리앰프 · 예전 설정으로 되돌리기 · 깨진 설정 알림."""
    import shutil
    from app.core import setup_backup as sb, ui_prefs
    from app.ui import first_guide
    shutil.rmtree(CFG.parent, ignore_errors=True)
    shutil.rmtree(sb.folder(), ignore_errors=True)
    FAKE.installed, FAKE.asio = False, []
    FAKE.attached.clear()
    ui_prefs.put("guide_seen", False)
    w = pw.ProcessorWindow()
    _sync(w)
    w.show()
    assert w.maybe_guide() and not w.maybe_guide(), "한 번만"
    g = w._guide
    assert g.isVisible() and g.title_lb.text() == "엔진 설치" and g.btn_back.isHidden() and not g.btn_eq.isEnabled()
    g.btn_next.click()
    assert g.dev_cb.currentData() == SMSL.id and "EqualizerAPO" in g.dev_lb.text() and g.btn_next.text() == "건너뛰기"
    n, q = len(FAKE.calls), len(LOG)
    g.btn_connect.click()
    assert len(FAKE.calls) == n + 1 and FAKE.calls[-1][0] == "install" and SMSL.id in FAKE.calls[-1] and len(LOG) == q, "한 번에, 되묻지 않고"
    assert g.btn_next.text() == "다음" and not g.btn_connect.isEnabled() and "✓" in g.dev_lb.text()
    g.btn_next.click()
    seen = []

    def fake_load():
        seen.append(g.isVisible())
        b = w._pick_ae()
        b.params["ae"] = {"name": "X", "text": "Filter: ON PK Fc 1000 Hz Gain -2 dB Q 1"}
    w.load_measurement = fake_load
    assert g.btn_next.text() == "건너뛰기"
    # 1.x 부터 쓰던 사람: 저장해 둔 프로필을 바로 (다시 고르면 겹치지 않고 바뀜)
    assert g.prof_box.isHidden() == (not g.prof_cb.count())
    real_names = pw.named_profile_text
    pw.named_profile_text = lambda n: f"Preamp: -1 dB\n# {n}\n"
    g.prof_cb.clear()
    g.prof_cb.addItems(["A", "B"])
    for nm in ("A", "B", "B"):
        g.prof_cb.setCurrentText(nm)
        g.use_profile()
        assert [b.params["profile"] for b in chains.leaves(w._chain().blocks) if b.params.get("profile")] == [nm]
    assert g.btn_next.text() == "다음"
    w.remove_block()
    pw.named_profile_text = real_names
    g.refresh()
    g.btn_find.click()
    assert seen == [False] and g.isVisible() and g.btn_next.text() == "다음" and "✓" in g.eq_lb.text()
    w.input_level = lambda: 0.0                                     # 이 PC 에서 실제로 나는 소리를 안 보게
    g.btn_next.click()
    assert g.btn_next.text() == "끝내기" and g._timer.isActive() and "음악을 틀면" in g.sound_lb.text()
    w.input_level = lambda: 0.5
    g._listen()
    assert "거쳐" in g.sound_lb.text()
    g.btn_eq.click()                                                # EQ ↔ 원음: 끄는 게 아니라 크기를 맞춘 비교
    assert w.setup.enabled and w.setup.raw_ab and g.btn_eq.text().startswith("원음") and "Fc 1000" not in chains_txt()
    g.btn_eq.click()
    assert not w.setup.raw_ab and "켜짐" in g.btn_eq.text() and "Fc 1000" in chains_txt()
    w.chk_on.setChecked(False)
    g.refresh()
    g.btn_eq.click()
    assert w.setup.enabled and not w.setup.raw_ab, "꺼져 있으면 켜기부터"
    g.btn_eq.click()
    g.btn_next.click()
    assert g.isHidden() and not g._timer.isActive() and w.setup.enabled and not w.setup.raw_ab, "안내를 닫으면 비교도 끝"
    ui_prefs.put("guide_seen", False)
    assert not w.maybe_guide(), "엔진과 블록이 있으면 안 뜸"
    assert first_guide.MORE and not sdlg.EnginePanel(w).btn_guide.isHidden()

    # 장치별 자동 프리앰프: 노브는 고른 장치의 값
    w.setup = chains.Setup(preamp_auto=True, chains=[chains.Chain(blocks=[chains.Block.new("peq", filters=[chains.new_filter(fc=1000, gain=2)])]),
                                                     chains.Chain(SMSL.id, "SMSL", True, [chains.Block.new("peq", filters=[chains.new_filter(fc=1000, gain=6)])])])
    w._fill_chains(select=0)
    w.apply(quiet=True)
    assert w.setup.preamp_db == -2 and w.setup.preamp_dev == {SMSL.id: -8} and w.pre_knob.value_lb.text() == "-2.0 dB"
    w.chain_cb.setCurrentIndex(w._cb_index(1))
    assert w.pre_knob.value_lb.text() == "-8.0 dB" and "Preamp: -6.00 dB" in chains_txt()
    w.chk_pre_auto.setChecked(False)
    assert w.setup.preamp_db == -8 and not w.setup.preamp_dev and "Preamp: -8.00 dB" in chains_txt()

    # 되돌리기 창: 지금 설정은 남기고 예전 것으로
    for p in sb.folder().glob("chains-*"):
        p.unlink()
    old = chains.Setup(chains=[chains.Chain(blocks=[chains.Block.new("geq"), chains.Block.new("basic")])])
    sb._write(sb.folder() / "chains-20260101-120000.json", old.to_json().encode("utf-8"))
    d = sdlg.BackupDialog(w)
    assert d.list.count() == 1 and "블록 2개" in d.list.item(0).text() and "01월 01일 12:00" in d.list.item(0).text()
    d.restore()
    assert [b.kind for b in w.setup.main_chain().blocks] == ["geq", "basic"] and w.setup.preamp_db == 0
    d = sdlg.BackupDialog(w)
    assert d.list.count() == 2 and "SMSL" in d.list.item(0).text(), "바꾸기 전 설정도 목록에"
    d.list.setCurrentRow(0)
    d.restore()
    assert w.setup.preamp_db == -8 and len(w.setup.chains) == 2

    # 깨진 파일: 마지막 저장본으로 되살리고 바로 저장, 알림
    (CFG.parent / "chains.json").write_bytes(b"\0" * 100)
    q = len(LOG)
    w.refresh()
    app.processEvents()
    assert w.setup.preamp_db == -8 and chains.load(w.info).preamp_db == -8 and not chains.load(w.info).rescued
    assert LOG[q][0] == "info" and "되살렸어요" in LOG[q][1][0], LOG[q:]
    w.hide()
    w.tray.shutdown()
    FAKE.attached.clear()
    FAKE.installed = False


def _fresh(blocks=(), dev_blocks=None):
    """SMSL 을 연결한 새 창. blocks = '모든 장치', dev_blocks = SMSL."""
    import shutil
    shutil.rmtree(CFG.parent, ignore_errors=True)
    FAKE.installed, FAKE.asio = True, []
    FAKE.attached.clear()
    FAKE.attached.add(SMSL.id)
    CFG.parent.mkdir(parents=True, exist_ok=True)
    w = pw.ProcessorWindow()
    for _ in range(300):                                            # 처음 저장(스레드)이 끝나길 기다림
        if not w._busy:
            break
        app.processEvents()
        time.sleep(0.01)
    _sync(w)
    w._meter_reader.read = lambda _g: None                          # 이 PC 에서 실제로 나는 소리를 안 보게
    w.setup = chains.Setup(chains=[chains.Chain(blocks=list(blocks)), chains.Chain(SMSL.id, SMSL.label, True, list(dev_blocks or []))])
    w._fill_chains(select=1 if dev_blocks else 0)
    w.show()
    w.apply(quiet=True)
    return w


def _gone(w):
    w.hide()
    w.tray.shutdown()
    FAKE.attached.clear()
    FAKE.installed = False


def test_hotkey_switches_listening_device():
    """Ctrl+Alt+P · 트레이: 목록의 첫 블록이 아니라 지금 듣는 장치에서 켜져 있는 프로필을 바꿈. 바뀐 게 없으면 그렇게 알림."""
    from app.core.profile import profile_path
    keep = pw.list_profiles, pw.named_profile_text
    prof = lambda n, on=True: chains.Block.new("profile", profile=n, ae={}) if on else _off(chains.Block.new("profile", profile=n, ae={}))   # noqa: E731

    def _off(b):
        b.enabled = False
        return b
    names = ["a", "b", "c"]
    pw.list_profiles = lambda: [profile_path(n) for n in names]
    pw.named_profile_text = lambda n: f"Preamp: -1 dB\n# {n}\n"
    w = _fresh([], [prof("c", False), prof("b")])
    FAKE.attached.add(DEV.id)
    w.reload_devices()
    w.setup.chains.insert(1, chains.Chain(DEV.id, DEV.label, True, [prof("a")]))
    dev, smsl = w.setup.chain_for(DEV.id), w.setup.chain_for(SMSL.id)
    w._fill_chains(select=1)                                        # 화면에서는 CABLE 을 골라 뒀어도
    said = []
    w.tray.notify = said.append
    w.tray.cycle_profile()                                          # 소리가 안 나면 Windows 기본 장치(SMSL) 의, 켜진 블록
    assert [b.params["profile"] for b in smsl.blocks] == ["c", "c"] and not smsl.blocks[0].enabled and dev.blocks[0].params["profile"] == "a"
    assert said[-1] == "프로필: c" and w.current_profile() == "c"
    loud = engine_ctl.MeterLevels(2, 48000, [0.2, 0.2], [0.2, 0.2], 0, 5)
    w._meter_reader.read = lambda g: loud if g == DEV.id else None   # CABLE 에서 소리가 나면 그것
    assert w.current_profile() == "a"
    w.tray.cycle_profile()
    assert dev.blocks[0].params["profile"] == "b" and smsl.blocks[1].params["profile"] == "c"
    names[:] = ["b"]
    n = len(w._history)
    w.tray.cycle_profile()
    assert "바꿀" in said[-1] and dev.blocks[0].params["profile"] == "b" and len(w._history) == n, said
    dev.blocks.clear()
    w.tray.cycle_profile()
    assert "없어요" in said[-1] and smsl.blocks[1].params["profile"] == "c", "다른 장치 것을 대신 바꾸지 않음"
    pw.list_profiles, pw.named_profile_text = keep
    _gone(w)


def test_device_change_notice():
    """켜 둔 동안 장치가 바뀌면 창 안의 한 줄로만 알림 (창 · 트레이 알림 없음). 되돌리기 · 고르던 블록은 그대로."""
    from app.core import ui_prefs
    ui_prefs.put("device_notice_off", [])
    keep = SMSL.default, DEV.default, FAKE.list_devices
    w = _fresh([chains.Block.new("basic"), chains.Block.new("geq")])
    said = []
    w.tray.notify = w.tray.icon.showMessage = lambda *a: said.append(a)
    w.block_list.setCurrentRow(1)
    q, n = len(LOG), len(w._history)
    assert w.notice.isHidden()

    def change():
        STAMP[0] += 1
        w._check_devices()
    # 기본 장치를 연결 안 한 것으로 바꿈
    SMSL.default, DEV.default = False, True
    w._check_devices()
    assert w.notice.isHidden(), "표시가 그대로면 목록을 다시 안 읽음"
    change()
    assert w.notice.isVisible() and "CABLE" in w.notice_lb.toolTip() + w.notice_lb.text() and w.btn_notice.text() == "연결하기"
    assert w._device(DEV.id).default and not w._device(SMSL.id).default, "단축키가 보는 기본 장치도 새것"
    assert len(LOG) == q and not said, "끼어드는 알림 없음"
    assert len(w._history) == n and w.block_list.currentRow() == 1
    # ✕ → 이 장치는 다시 안 알림
    w.btn_notice_off.click()
    change()
    assert w.notice.isHidden()
    # Windows 가 SMSL 연결을 풂 (원래 상태 기록은 남아 있음)
    real = FAKE.list_devices

    def dropped():
        devs, info = real()
        for d in devs:
            if d.id == SMSL.id and not d.attached:
                d.backup, d.slots = True, {}
        return devs, info
    engine_ctl.list_devices = dropped
    FAKE.attached.clear()
    change()
    assert w.notice.isVisible() and "풀려서" in w._find_notice()[2] and w.btn_notice.text() == "다시 연결"
    w.set_viewing(True)
    assert w.notice.isHidden(), "월페이퍼만 볼 때는 숨김"
    w.set_viewing(False)
    assert w.notice.isVisible()
    w.btn_notice.click()
    assert SMSL.id in FAKE.attached and FAKE.calls[-1][-3:-1] == ["attach", SMSL.id] and w.notice.isHidden()
    # 직접 연결 해제한 것은 안 알림 (기록이 지워짐)
    engine_ctl.list_devices = real
    SMSL.default, DEV.default = True, False
    w.disconnect_device(w._device(SMSL.id))
    assert w.notice.isHidden()
    # 다시 연결하면 '다시 알리지 않기'도 풀림
    FAKE.attached.add(DEV.id)
    change()
    assert ui_prefs.get("device_notice_off") == []
    SMSL.default, DEV.default = keep[:2]
    stamp = REAL_STAMP()
    assert sys.platform != "win32" or stamp and stamp == REAL_STAMP(), "가만히 있으면 안 바뀜"
    _gone(w)


def test_small_window_and_legend():
    """창이 배율 150% 의 FHD(1280×720)에 들어감 · 범례는 그래프 밖 위쪽 줄 (좁으면 다음 줄, 누르면 곡선 숨기기)."""
    from PySide6.QtTest import QTest
    from app.core.fr import GRID
    w = _fresh([chains.Block.new("peq", filters=[chains.new_filter(fc=1000, gain=6)])])
    m = w.minimumSizeHint()
    assert m.width() <= 1264 and m.height() <= 640, m
    w.resize(1264, 640)
    for i in range(w.tabs.count()):
        w.tabs.setCurrentIndex(i)
        app.processEvents()
        assert (w.width(), w.height()) == (1264, 640), w.tabs.tabText(i)
    w.tabs.setCurrentIndex(0)
    w.quick.set_open(True, save=False)
    w.update_graph()
    app.processEvents()
    p = w.plot
    y = GRID * 0.0
    for k in ("a", "b", "c"):
        p.set_curve(k, y, "#000000", name=f"아주 긴 이름의 곡선 하나 {k}")
    p.set_band("band", (y + 3, y - 3), name="띠")
    app.processEvents()
    top = lambda: p.mapFromScene(p.plotItem.vb.sceneBoundingRect()).boundingRect().top()      # noqa: E731
    assert p.legend.height() > 0 and top() >= p.legend.height() - 2, "곡선 자리와 안 겹침"
    one = p.legend.height()
    p.resize(320, p.height())
    app.processEvents()
    assert p.legend.height() > one and top() >= p.legend.height() - 2 and max(r.right() for r in p.legend.rects.values()) <= 320, "좁으면 다음 줄로"
    QTest.mouseClick(p.legend, Qt.MouseButton.LeftButton, pos=p.legend.rects["b"].center())
    assert not p._curves["b"].isVisible() and p._curves["a"].isVisible()
    QTest.mouseClick(p.legend, Qt.MouseButton.LeftButton, pos=p.legend.rects["b"].center())
    assert p._curves["b"].isVisible()
    p.set_band("band", None)
    p.set_curve("a", y, "#000000", name="바뀐 이름")
    for k in ("b", "c"):
        p.set_curve(k, None, "")
    assert "band" not in p.legend.items and p.legend.items["a"][0] == "바뀐 이름" and "b" not in p.legend.rects
    p.grab()                                                        # 그려도 오류 없음
    for k in list(p.legend.items):
        p.set_curve(k, None, "")
    assert p.legend.height() <= 1 and not p.legend.rects
    _gone(w)


def test_knob_and_long_names():
    """노브: 호는 0 (없으면 맨 왼쪽)부터 지금 값까지 채움 · 꺼지면 회색 · 긴 장치 이름은 '…'."""
    from PySide6.QtGui import QColor
    from app.ui.block_editors import Knob
    from app.ui.common import ElideCombo

    def rose(d, deg):
        """호 위의 이 각도가 로즈색인지."""
        import math
        im, s = d.grab().toImage(), d.width()
        r, t, k = s / 2 - s * 0.06 / 2 - 1, math.radians(deg), im.width() / s
        c = QColor(im.pixel(int((s / 2 + r * math.cos(t)) * k), int((s / 2 - r * math.sin(t)) * k)))
        return c.red() - c.green() > 60
    k = Knob("x", 0, 100)
    k.show()
    k.dial.setValue(50)
    assert rose(k.dial, 180) and not rose(k.dial, 0), "0 ~ 50% 만 채움"
    k.dial.setEnabled(False)
    assert not rose(k.dial, 180)
    k = Knob("x", -50, 50)
    k.show()
    assert not rose(k.dial, 45) and not rose(k.dial, 135)
    k.dial.setValue(40)
    assert rose(k.dial, 45) and not rose(k.dial, 135), "0 에서 + 쪽으로만"
    k.dial.setValue(-40)
    assert rose(k.dial, 135) and not rose(k.dial, 45)
    cb = ElideCombo()
    cb.addItem("아주 긴 장치 이름 (USB DAC 스피커) · 블록 12")
    cb.setFixedWidth(120)
    cb.show()
    assert not cb.grab().isNull() and cb.currentText().endswith("블록 12"), "보이는 글자만 줄이고 이름은 그대로"


def test_stem_songs():
    """곡별 스템EQ: 기억 → 다른 곡에서는 원래 값 → 다시 나오면 그 값, 소리가 늦는 만큼 기다림, 되돌리기, 지우기."""
    from app.core import now_playing as np_, stems
    keep = stems.stem_exe, stems.model_ready
    stems.stem_exe, stems.model_ready = lambda: Path("x"), lambda six=False: True
    try:
        w = _fresh([], [chains.Block.new("peq")])
        page, row, c = w.stems, w.stems.songs, w.setup.chain_for(SMSL.id)
        page._timer.stop()
        page.helper.update = lambda *a, **k: None
        page.helper.stop = lambda: None
        page.delay_s = lambda: 1.0
        w._watch.stop()
        w.engine_outdated = lambda: False
        wt = w.lyrics.watcher
        wt.start, wt.stop = lambda: None, lambda *a: None
        w.tabs.setCurrentIndex(w._stems_tab)
        page.tick()
        assert not row._timer.isActive() and not row.btn_keep.isEnabled(), "안 나누면 곡을 안 봄"
        page.toggle(True)
        assert c.stems["on"] and row._timer.isActive() and w.lyrics._keep
        row._timer.stop()
        row._timer.start = lambda: None
        t = [1000.0]

        def play(title, pos=0.0, wait=0.0):
            wt.state = np_.State("a", title, "가수", "", True, pos, t[0], 200.0) if title else None
            row.poll(t[0])
            t[0] += wait
            row.poll(t[0])
            page.tick()
        gain = lambda: c.stems["vocals"]["gain"]              # noqa: E731
        play("하나", 40, 0.3)
        assert row.cur == "하나\x1f가수" and "하나 — 가수" in row.song_lb._full and row.btn_keep.isEnabled()
        page.edit("vocals", "gain", 3.0)
        row.btn_keep.click()
        w.apply(quiet=True)
        assert gain() == 3 and c.song == row.cur and "✓" in row.btn_keep.text() and row.btn_list.text() == "목록 1"
        assert "Preamp: 3.00 dB" in (CFG.parent / "chains.txt").read_text("utf-8")
        n = len(w._history)
        # 다음 곡: 앞 곡 소리가 나오는 동안은 그대로, 지연이 지나면 원래 값 (곡에서 바꾼 것은 그 곡에만)
        play("둘", 0, 0.5)
        assert gain() == 3
        t[0] += 0.5
        row.poll(t[0])
        assert gain() == 0 and c.song == "" and "Preamp: 3.00 dB" not in (CFG.parent / "chains.txt").read_text("utf-8")
        assert page.cards["vocals"].knob.dial.value() == 0 and not row.btn_keep.isChecked() and len(w._history) == n
        page.edit("bass", "gain", -2.0)                       # 기억 안 한 곡에서 바꾼 것 = 원래 값
        # 앞 곡의 위치가 남아 있으면 조금 기다림
        play("하나", 150, 0.3)
        assert gain() == 0
        play("하나", 0.2, 1.2)
        assert gain() == 3 and c.stems["bass"]["gain"] == 0
        page.edit("vocals", "gain", 5.0)                      # 고치면 이 곡에 바로
        w.apply(quiet=True)
        page.tick()
        assert row.store.songs[row.cur]["stems"]["vocals"]["gain"] == 5
        w.undo()
        c = w.setup.chain_for(SMSL.id)
        page.tick()
        assert gain() == 3 and row.store.songs[row.cur]["stems"]["vocals"]["gain"] == 3
        # 재생이 끝남 → 잠깐은 그대로, 그 뒤 원래 값
        play("", 0, 1.0)
        assert gain() == 3
        play("", 0, 3.0)
        assert gain() == 0 and c.stems["bass"]["gain"] == -2 and row.cur == ""
        # 끄면 원래 값, 켜면 다시 그 곡의 값
        play("하나", 50, 0.3)
        assert gain() == 3
        page.toggle(False)
        page.tick()
        assert gain() == 0 and c.song == "" and not c.stems["on"]
        page.toggle(True)
        play("하나", 60, 0.3)
        assert gain() == 3
        row.btn_keep.click()                                  # 지우기
        assert gain() == 0 and c.stems["bass"]["gain"] == -2 and not row.store.songs and row.btn_list.isHidden()
        _gone(w)
    finally:
        stems.stem_exe, stems.model_ready = keep


def test_dsp_level_and_deesser():
    """DSP 탭: 자동 노멀라이즈(엔진이 잰 칸 → 곡마다 → 엔진에 보낼 크기) · 디에서(값)."""
    from app.core import now_playing as np_
    w = _fresh([], [chains.Block.new("peq")])
    w.engine_outdated = lambda: False
    w.stems._timer.stop()
    d, lv, wt, c = w.dsp, w.level, w.lyrics.watcher, w._chain()
    wt.start, wt.stop = lambda: None, lambda *a: None
    lv._timer.start = lambda *a: None
    txt = lambda: (CFG.parent / "chains.txt").read_text("utf-8")   # noqa: E731
    try:
        w.tabs.setCurrentIndex(w._dsp_tab)
        w.stems.tick()
        assert lv.match is None and "level" not in w.lyrics._keep and d.cards["level"].isHidden()
        d.checks["level"].click()
        w.apply(quiet=True)
        w.stems.tick()
        assert "LevelMatch: On" in txt() and "level" in w.lyrics._keep and lv.targets() == {SMSL.id: -14.0} and d.level_lb.text()
        lv._timer.isActive = lambda: True
        seq, sent = [0], []
        ms = [10 ** ((-8 + 0.691) / 10)] * 64

        def level(guid):
            seq[0] += 5
            return seq[0], -4.0, ms, [0.9] * 64
        lv.reader.level, lv.writer.write = level, lambda *a: sent.append(a)
        now = time.monotonic()
        for i in range(80):
            wt.state = np_.State("a", "노래", "가수", "", True, i / 2, now + i / 2, 60.0)
            lv.tick(now + i / 2)
        assert sent[0][0] == SMSL.id and sent[-1][1] == 0 and sent[-1][3] == -8.0, "처음 듣는 곡: 엔진이 큰 소리만 막음"
        lv.heard = time.monotonic()
        assert lv.status(-14.0) == "큰 곡이라 4.0 dB 줄였어요"
        assert w.stems.delay_s() == 0.1 and not w.stems.splitting(), "가사도 0.1초 늦게"
        d.target_cb.setCurrentIndex(2)
        d.target_cb.activated.emit(2)
        assert lv.targets() == {SMSL.id: -18.0} and chains.dsp_block(c, "level").params["target"] == -18
        w.undo()
        assert not lv.match.store.songs
        d.checks["level"].click()
        del lv._timer.isActive
        lv.match.finish()
        assert len(lv.match.store.songs) == 1
        wt.state = np_.State("a", "노래", "가수", "", True, 0.5, now + 50, 60.0)     # 다시 틂
        lv.match._pos = 40.0
        lv.match.feed(wt.state, [], now + 50)
        assert abs(lv.match.gain(-14) + 6) < 0.1
        lv._timer.isActive, lv.heard, known = (lambda: True), time.monotonic(), lv.match.known
        for k, say in ((known, "큰 곡이라 6.0 dB 줄였어요"), ([-17.0, -5.0, 60.0, True, -9.0], "작은 곡이라 3.0 dB 키웠어요"), ([-17.0, -0.5, 60.0, True, -9.0], "키우면 깨져서"),
                       ([-17.0, -5.0, 60.0, False, -9.0], "끝까지 들으면"), ([-14.2, -5.0, 60.0, True, -9.0], "알맞은 크기예요")):
            lv.match.known = k
            assert say in lv.status(-14.0), (k, lv.status(-14.0))
        lv.match.known = known
        del lv._timer.isActive
        w.stems.tick()
        assert "level" not in w.lyrics._keep
        # 디에서
        c = w._chain()
        d.checks["deesser"].click()
        d.deesser.amount.dial.setValue(70)
        d.deesser.freq.dial.setValue(62)
        w.apply(quiet=True)
        assert "DeEsser: Amount 70 Freq 6200" in txt() and not d.warns["deesser"].text()
        w.engine_outdated = lambda: True
        d.refresh()
        assert "엔진 업데이트" in d.warns["deesser"].text()
    finally:
        _gone(w)


def test_dsp_deepbass():
    """DSP 탭의 딥 베이스: 켜기 · 자리 고르기 · 세기 → 엔진 줄, 깨질 수 있으면 알림, 겹치는 카드 둘 다에 알림 · 이쪽 끄기, 좁은 창."""
    from app.ui import common
    w = _fresh([], [chains.Block.new("peq")])
    d, eb = w.dsp, w.dsp.deepbass
    w.engine_outdated = lambda: True                                # 필터라서 예전 엔진에서도 걸림
    lsc = lambda: [ln.strip() for ln in chains_txt().splitlines() if "LSC" in ln]   # noqa: E731
    try:
        w.tabs.setCurrentIndex(w._dsp_tab)
        assert not eb.isEnabled() and eb.hz[20].isChecked() and eb.amount.dial.value() == 50 and not lsc()
        d.checks["deepbass"].click()
        w.apply(quiet=True)
        assert len(lsc()) == 1 and "Fc 49 " in lsc()[0] and "Gain 6.2 " in lsc()[0] and not d.warns["deepbass"].text()
        assert "깨지면" in common.last_toast and "자동" in common.last_toast
        eb.hz[40].click()
        eb.amount.dial.setValue(100)
        assert "Fc 106.7 " in lsc()[0] and "Gain 12.4 " in lsc()[0] and [v for v, b in eb.hz.items() if b.isChecked()] == [40]
        n = len(w._history)
        eb.hz[40].click()
        assert eb.hz[40].isChecked() and len(w._history) == n, "같은 것을 다시 눌러도 그대로"
        w.undo()
        assert eb.amount.dial.value() != 100 and eb.hz[40].isChecked()
        w.undo()
        assert eb.hz[20].isChecked() and not eb.hz[40].isChecked() and "Fc 49 " in lsc()[0]
        # 자동 프리앰프를 켜 두면 알리지 않고 그만큼 내림
        d.checks["deepbass"].click()
        assert not lsc()
        w.chk_pre_auto.setChecked(True)
        d.checks["deepbass"].click()
        assert "깨지면" not in common.last_toast and w.setup.preamp_for(w._chain()) < -4
        # 인핸서의 Bass 를 키우면 두 카드에 겹친다고, '이쪽 끄기'는 그 항목만
        w.engine_outdated = lambda: False
        d.add("vital")
        d.vital.knobs["bass"].dial.setValue(-90)
        d.vital.on_change("")
        assert "저음이 겹쳐요 — 딥 베이스" in d.warns["vital"].text() and "— 인핸서의 저음" in d.warns["deepbass"].text()
        assert not d.offs["vital"].isHidden() and not d.offs["deepbass"].isHidden()
        d.checks["loudness"].click()
        assert "딥 베이스 · 라우드니스 보정" in d.warns["vital"].text() and "인핸서의 저음" in d.warns["loudness"].text()
        eb.amount.dial.setValue(10)
        assert "딥 베이스" not in d.warns["vital"].text() and not d.warns["deepbass"].text(), "조금만 키운 것은 안 알림"
        eb.amount.dial.setValue(60)
        d.offs["vital"].click()
        v = chains.dsp_block(w._chain(), "vital")
        assert v.enabled and not v.params["bass_on"] and v.params["mid_hi_on"] and not d.warns["vital"].text() and "라우드니스" in d.warns["deepbass"].text()
        d.offs["loudness"].click()
        assert not d.checks["loudness"].isChecked() and not d.warns["deepbass"].text() and d.offs["deepbass"].isHidden()
        # 제일 좁은 창에서도 옆으로 안 넘침, 반쪽 카드는 둘씩
        w.resize(w.minimumSizeHint().width(), 760)
        for _ in range(5):
            app.processEvents()
        v, b = d.cards["loudness"].geometry(), d.cards["deepbass"].geometry()
        assert v.top() == b.top() and v.height() == b.height() and b.right() < v.left()
        assert all(x.width() >= x.minimumSizeHint().width() and x.geometry().right() <= d.width() for x in d.cards.values() if not x.isHidden())
    finally:
        _gone(w)


def test_dsp_virtual_bass():
    """DSP 탭의 가상 저음: 노브 → 엔진 줄, 예전 엔진이면 알림, 되돌리기, RESET, 딥 베이스와 겹침."""
    w = _fresh([], [chains.Block.new("peq")])
    d, v = w.dsp, w.dsp.virtualbass
    w.engine_outdated = lambda: False
    lines = lambda k: [ln.strip() for ln in chains_txt().splitlines() if ln.strip().startswith(k)]   # noqa: E731
    try:
        w.tabs.setCurrentIndex(w._dsp_tab)
        d.add("virtualbass")
        v.knobs["fc"].dial.setValue(110)
        v.knobs["orig"].dial.setValue(40)
        w.apply(quiet=True)
        assert lines("BassHarmonics:") == ["BassHarmonics: Freq 110 Amount 50 Original 40"] and not d.warns["virtualbass"].text() and "LSC" not in chains_txt()
        w.undo()
        assert v.knobs["orig"].dial.value() == 100 and v.knobs["fc"].dial.value() == 110
        d.add("deepbass")
        assert "— 딥 베이스" in d.warns["virtualbass"].text() and "— 가상 저음" in d.warns["deepbass"].text()
        d.offs["virtualbass"].click()
        assert not lines("BassHarmonics:") and lines("Filter:") and not d.warns["deepbass"].text()
        d.checks["virtualbass"].click()
        w.engine_outdated = lambda: True
        d.refresh()
        assert "엔진 업데이트" in d.warns["virtualbass"].text() and "엔진 업데이트" not in d.warns["deepbass"].text()
        d.resets["virtualbass"].click()
        w.apply(quiet=True)
        assert lines("BassHarmonics:") == ["BassHarmonics: Freq 80 Amount 50 Original 100"] and v.knobs["fc"].dial.value() == 80
    finally:
        _gone(w)


def test_dsp_tube():
    """DSP 탭의 딸깍 진공관: 노브 → 엔진 줄, 왜곡 램프(지금 소리 크기를 따라감), 예전 엔진이면 알림, 인핸서와 겹침."""
    from types import SimpleNamespace as NS
    from app.ui import theme
    w = _fresh([], [chains.Block.new("peq")])
    d, t = w.dsp, w.dsp.tube
    w.engine_outdated = lambda: False
    line = lambda: [ln.strip() for ln in chains_txt().splitlines() if ln.strip().startswith("Tube:")]   # noqa: E731
    try:
        w.tabs.setCurrentIndex(w._dsp_tab)
        d.add("tube")
        w.apply(quiet=True)
        assert line() == ["Tube: Warm 30 Clear 0"] and not d.warns["tube"].text() and list(t.knobs) == ["warm", "clear"]
        assert t.lamp.value_lb.text().startswith("약 ") and 0 < t.lamp.bar.steps <= 8 and not t.lamp.live
        t.knobs["warm"].dial.setValue(90)
        assert t.lamp.bar.steps > 12, "빨강까지"
        usual, glow = t.lamp.pct, t.window_w
        assert glow.target == t.IDLE, "소리가 없으면 희미하게"
        for i in range(60):                                       # 작은 소리: 덜 찌그러짐
            t.set_peak(0.02, 100 + i)
        assert t.lamp.live and t.lamp.pct < usual / 4
        quiet = glow.target
        for i in range(60):
            t.set_peak(0.9, 200 + i)
        assert t.lamp.pct > usual and t.IDLE < quiet < 0.5 < 0.95 < glow.target
        t.set_peak(None, 300)
        assert not t.lamp.live and t.lamp.pct == usual and glow.target == t.IDLE
        d.set_levels(NS(out=[0.02, 0.01]))
        assert t.db is not None
        d.set_levels(None)
        t.knobs["warm"].dial.setValue(0)
        assert t.lamp.value_lb.text() == "0%"
        t.knobs["clear"].dial.setValue(60)
        w.apply(quiet=True)
        assert line() == ["Tube: Warm 0 Clear 60"]
        d.add("vital")
        d.vital.knobs["process"].dial.setValue(90)
        d.vital.on_change("")
        assert "— 인핸서의 고음" in d.warns["tube"].text() and "— 딸깍 진공관" in d.warns["vital"].text()
        d.offs["vital"].click()
        p = chains.dsp_block(w._chain(), "vital").params
        assert not p["mid_hi_on"] and not p["lc_on"] and p["bass_on"] and not d.warns["tube"].text()
        w.engine_outdated = lambda: True
        d.refresh()
        assert "엔진 업데이트" in d.warns["tube"].text()
        d.checks["tube"].click()
        w.apply(quiet=True)
        assert not line() and t.lamp.value_lb.text() == "0%" and t.lamp.bar.steps == 0 and glow.target == 0
    finally:
        _gone(w)


def test_dsp_cards():
    """DSP 탭: 처음엔 비어 있고 골라 넣음 · 빼기 · 접기 · RESET · 바이패스 · 장치마다 · 모드마다."""
    from app.core import ui_prefs
    from app.ui import dsp_page
    w = _fresh([], [chains.Block.new("peq", filters=[chains.new_filter(fc=1234, gain=3)])])
    d = w.dsp
    w.engine_outdated = lambda: False
    shown = lambda: [k for k, x in d.cards.items() if not x.isHidden()]     # noqa: E731
    fold = ui_prefs.get(dsp_page.FOLD_KEY)
    try:
        ui_prefs.put(dsp_page.FOLD_KEY, [])
        w.tabs.setCurrentIndex(w._dsp_tab)
        assert not shown() and not d.empty.isHidden() and d.graph_card.isHidden()
        assert sorted(d.first.tiles) == sorted(chains.DSP_KINDS) == sorted(d.menu.tiles) == sorted(dsp_page.HELP)
        d.first.tiles["reverb"].picked.emit("reverb")
        assert shown() == ["reverb"] and d.checks["reverb"].isChecked() and d.empty.isHidden() and not d.graph_card.isHidden()
        d.show_menu()
        assert not d.menu.tiles["reverb"].isEnabled() and d.menu.tiles["crossfeed"].isEnabled()
        d.menu.tiles["deepbass"].picked.emit("deepbass")
        assert d.menu.isHidden() and shown() == ["deepbass", "reverb"], "앱이 정한 차례로"
        d.show_menu()
        assert "딥 베이스" in d.menu.tiles["virtualbass"].note_lb.text() and "딥 베이스" in d.menu.tiles["loudness"].note_lb.text() and not d.menu.tiles["crossfeed"].note_lb.text()
        d.menu.hide()
        # 끄면 카드는 남고, 빼면 없어짐 (되돌리기)
        d.checks["deepbass"].click()
        assert shown() == ["deepbass", "reverb"] and "LSC" not in chains_txt()
        w.apply(quiet=True)
        d.cards["deepbass"].btn_remove.click()
        w.apply(quiet=True)
        assert shown() == ["reverb"] and [b.kind for b in w._chain().blocks] == ["peq", "reverb"]
        w.undo()
        assert shown() == ["deepbass", "reverb"] and not d.checks["deepbass"].isChecked()
        d.checks["deepbass"].click()
        # 접기: 값은 머리줄에 한 줄로, 껐다 켜도 그대로
        d.deepbass.amount.dial.setValue(80)
        d.cards["deepbass"].btn_fold.click()
        assert d.cards["deepbass"].content.isHidden() and d.cards["deepbass"].sum_lb.text() == "20 Hz 80%" and ui_prefs.get(dsp_page.FOLD_KEY) == ["deepbass"]
        d.cards["deepbass"].btn_fold.click()
        assert not d.cards["deepbass"].content.isHidden() and ui_prefs.get(dsp_page.FOLD_KEY) == []
        # RESET: 값만 처음으로 (켜짐은 그대로)
        d.resets["deepbass"].click()
        assert d.deepbass.amount.dial.value() == 50 and d.checks["deepbass"].isChecked() and "crossfeed" not in d.resets
        # 바이패스: VST 가 없어도 켤 수 있고, 두 곳의 체크가 같이 움직임
        w.tray._build_menu()
        assert any("바이패스" in x.text() for x in w.tray.menu.actions()), "DSP 만 써도 트레이에서 바이패스"
        d.add("level")
        w.apply(quiet=True)
        assert w.chk_bypass.isEnabled() and "LSC" in chains_txt()
        d.chk_bypass.click()
        assert w.setup.vst_bypass and w.chk_bypass.isChecked() and "LSC" not in chains_txt() and "Fc 1234 " in chains_txt() and "LevelMatch: On" in chains_txt()
        d.update_graph()
        assert "바이패스" in d.graph_lb.text() or "바이패스" in d.graph_lb.toolTip()
        w.tray.toggle_bypass()
        assert not d.chk_bypass.isChecked() and "LSC" in chains_txt()
        # 모드: 뒤에 넣은 DSP 는 먼저 만든 모드에서는 꺼진 채로
        w.modes.add("가")
        d.add("deesser")
        w.modes.add("나")
        c = w._chain()
        w.modes.pick(c.modes[0].id)
        assert "deesser" in shown() and not d.checks["deesser"].isChecked()
        w.modes.pick(c.modes[1].id)
        assert d.checks["deesser"].isChecked()
        # 다른 장치는 따로
        w._fill_chains(select=0)
        d.refresh()
        assert w._chain() is w.setup.main_chain() and not shown() and not d.empty.isHidden()
    finally:
        ui_prefs.put(dsp_page.FOLD_KEY, fold or [])
        _gone(w)


def test_remove_device():
    """장치 빼기: 목록 맨 밑칸 → 뺄 장치. 뽑아 둔 장치도 엔진까지 풀어야 다시 꽂을 때 안 되살아남."""
    keep = FAKE.installed, set(FAKE.attached), engine_ctl.list_devices, engine_ctl.endpoint_name
    FAKE.installed, FAKE.attached = True, {DEV.id, SMSL.id}
    gone = set()

    def listed():
        devs, info = FAKE.list_devices()
        return [d for d in devs if d.id not in gone], info
    engine_ctl.list_devices, engine_ctl.endpoint_name = listed, lambda guid: ("VB-Audio Virtual Cable", "CABLE In 16ch") if guid == DEV.id else None
    back = CFG.parent.parent / "backup"
    back.mkdir(parents=True, exist_ok=True)
    f = back / f"{DEV.id.strip('{}')}.txt"
    f.write_text("x", "utf-8")
    (back / "00000000-0000-0000-0000-000000000000.txt").write_text("x", "utf-8")      # Windows 가 잊은 장치
    w = _fresh([], [chains.Block.new("peq", filters=[chains.new_filter(fc=100, gain=3)])])
    try:
        FAKE.attached.add(DEV.id)
        w.refresh()
        w.setup.chain_for(DEV.id).blocks.append(chains.Block.new("peq", filters=[chains.new_filter(fc=200, gain=1)]))
        w._fill_chains(select=w._chain_index(SMSL.id))
        w.apply(quiet=True)
        names = lambda: (m := pw.QMenu(), w._remove_menu(m), [a.text() for a in m.actions()])[2]
        assert sorted(names()) == sorted([DEV.label, SMSL.label]), names()
        shown = []
        w.show_remove_menu = lambda: shown.append(1)
        at = w.chain_cb.currentIndex()
        w.chain_cb.setCurrentIndex(w.chain_cb.findData("remove"))
        app.processEvents()
        assert shown == [1] and w.chain_cb.currentIndex() == at, "고르던 장치는 그대로"
        del w.show_remove_menu
        gone.add(DEV.id)                                              # 뽑음
        w.refresh()
        assert [x for x in names() if "CABLE" in x] and any("지금 없음" in x for x in names()) and len(names()) == 2, names()
        FAKE.cancel = True
        w.remove_device(DEV.id)
        FAKE.cancel = False
        assert w.setup.chain_for(DEV.id) is not None, "관리자 창을 취소하면 그대로"
        LOG.clear()
        w.remove_device(DEV.id)
        f.unlink()                                                    # (진짜 DdkSetup 은 기록을 지움)
        assert "블록 1개" in LOG[0][1][1] and "관리자" in LOG[0][1][1], LOG
        assert FAKE.calls[-1] == ["detach", DEV.id] and w.setup.chain_for(DEV.id) is None
        assert w._chain().device == SMSL.id, "보고 있던 장치는 그대로"
        gone.clear()                                                  # 다시 꽂음
        w.refresh()
        assert not w._device(DEV.id).attached and w.setup.chain_for(DEV.id) is None and names() == [SMSL.label], "안 되살아남"
        n = len(FAKE.calls)                                           # 연결은 안 하고 줄만 있는 것: 관리자 창 없이
        w.setup.chains.append(chains.Chain(DEV.id, DEV.label))
        LOG.clear()
        w.remove_device(DEV.id)
        assert len(FAKE.calls) == n and "관리자" not in LOG[0][1][1] and w.setup.chain_for(DEV.id) is None
    finally:
        FAKE.cancel = False
        FAKE.installed, FAKE.attached, engine_ctl.list_devices, engine_ctl.endpoint_name = keep
        for x in back.glob("*.txt"):
            x.unlink()
    _gone(w)


def test_mode_keys():
    """모드에 직접 정한 단축키: 창에서 키를 누름 → 카드 · 등록 → 누르면 그 모드 (다른 장치를 듣고 있어도)."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent
    from app.core import shortcut as sc
    from app.ui.mode_page import KeyDialog
    Q = Qt.KeyboardModifier
    w = _fresh([], [chains.Block.new("peq", filters=[chains.new_filter(fc=100, gain=3)])])
    p, c, hk = w.modes, w.setup.chain_for(SMSL.id), w.tray.hotkeys
    real, busy, seen = (hk.free, hk.register), {"Ctrl+Shift+9"}, []
    hk.free = lambda k: k not in busy
    hk.register = lambda: seen.append(hk.own) or hk.registered.append(-1) or []      # 이 PC 의 키를 진짜로 잡지 않게
    try:
        w.tabs.setCurrentIndex(w._mode_tab)
        p.add("기본")
        p.add("게임")
        base, game = c.modes
        assert [p.cards[m.id].btn_key.text() for m in c.modes] == ["+ 단축키"] * 2 and hk.own == (), "처음엔 단축키가 없음"
        texts = lambda m: [a.text() for a in p.cards[m.id].menu.actions()]   # noqa: E731
        assert "단축키 만들기…" in texts(game) and "단축키 지우기" not in texts(game)

        def push(dlg, key, mods, vk):
            app.sendEvent(dlg.box, QKeyEvent(QEvent.Type.KeyPress, key, mods, 0, vk, 0))

        def choose(dlg):
            assert not [h for h in hk.registered if h > 0], "고르는 동안은 우리 키를 놓음"
            assert dlg.btn_del.isHidden(), "지울 것이 없음"
            push(dlg, Qt.Key.Key_Control, Q.ControlModifier, 0x11)
            assert dlg.key == "" and dlg.btn_ok.isEnabled()
            push(dlg, Qt.Key.Key_C, Q.ControlModifier, ord("C"))
            assert dlg.box.text() == "Ctrl+C" and not dlg.btn_ok.isEnabled() and "두 개" in dlg.note.text()
            push(dlg, Qt.Key.Key_ParenLeft, Q.ControlModifier | Q.ShiftModifier, ord("9"))
            assert not dlg.btn_ok.isEnabled() and "다른 프로그램" in dlg.note.text()
            push(dlg, Qt.Key.Key_Exclam, Q.ControlModifier | Q.ShiftModifier, ord("1"))
            assert dlg.key == "Ctrl+Shift+1" and dlg.btn_ok.isEnabled()
            return True
        KeyDialog.exec = choose
        p.cards[game.id].btn_key.click()
        assert game.key == "Ctrl+Shift+1" and p.cards[game.id].btn_key.text() == "Ctrl+Shift+1" and hk.own == ((game.id, "Ctrl+Shift+1"),)
        assert seen[-1] == hk.own and "단축키 바꾸기…" in texts(game)
        w.apply(quiet=True)
        assert '"Ctrl+Shift+1"' in (CFG.parent / chains.CHAINS_JSON).read_text("utf-8")
        p.pick(base.id)
        said = []
        w.tray.notify = said.append
        w.tray._on_hotkey(tray_mod.OWN_KEY)
        assert c.mode == game.id and said == ["모드: 게임"]
        p.pick(base.id)
        w._listening = lambda: DEV.id
        w.tray._on_hotkey(tray_mod.OWN_KEY)
        assert c.mode == game.id and SMSL.label in said[-1], "다른 장치를 듣고 있어도, 어디 것인지 알림"
        del w._listening
        w.tray._on_hotkey(tray_mod.OWN_KEY + 5)
        KeyDialog.exec = lambda dlg: push(dlg, Qt.Key.Key_1, Q.ControlModifier | Q.ShiftModifier, ord("1")) or "'게임' 모드" in dlg.note.text()
        p.pick_key(base.id)
        assert (base.key, game.key) == ("Ctrl+Shift+1", "") and hk.own == ((base.id, "Ctrl+Shift+1"),), "키 하나에 모드 하나"
        KeyDialog.exec = lambda dlg: dlg._set("", "") or False
        p.pick_key(base.id)
        assert base.key == "Ctrl+Shift+1", "취소하면 그대로"
        assert [a.text() for a in w._mode_menu(device=SMSL.id).actions()] == ["기본\tCtrl+Shift+1", "게임", "모드 끄기"]
        KeyDialog.exec = lambda dlg: (not dlg.btn_del.isHidden(), dlg.btn_del.click(), dlg.result() == 1)[2]
        p.pick_key(base.id)
        assert base.key == "" and hk.own == () and p.cards[base.id].btn_key.text() == "+ 단축키", "창에서 지우기"
        p.set_key(base.id, "Ctrl+Shift+2")
        assert hk.own == ((base.id, "Ctrl+Shift+2"),)
        next(a for a in p.cards[base.id].menu.actions() if a.text() == "단축키 지우기").trigger()
        assert base.key == "" and hk.own == () and p.cards[base.id].btn_key.text() == "+ 단축키", "⋯ 메뉴에서 지우기"
    finally:
        hk.registered = []
        del hk.free, hk.register
        if "exec" in vars(KeyDialog):
            del KeyDialog.exec
    # 진짜로 잡아 보기: 정한 것만 (숫자 키는 저절로 안 잡음)
    if sys.platform == "win32":
        hk.own = (("x", "Ctrl+Alt+Shift+F23"), ("y", "Ctrl+Alt+2"))
        failed = hk.register()
        assert len(hk.registered) + len(failed) == 3 + 2 and tray_mod.OWN_KEY in hk.registered, (hk.registered, failed)
        hk.unregister()
        assert hk.free("Ctrl+Alt+Shift+F23") and not hk.registered
    _gone(w)


def test_mode_apps():
    """앱별 자동 전환: 카드에서 프로그램 고르기 → 켜지면 그 모드, 끄면 원래 모드."""
    from app.core import auto_mode
    from app.ui.mode_page import AppsDialog
    w = _fresh([], [chains.Block.new("peq", filters=[chains.new_filter(fc=100, gain=3)])])
    p, c = w.modes, w.setup.chain_for(SMSL.id)
    w.tabs.setCurrentIndex(w._mode_tab)
    p.add("기본")
    p.add("게임")
    base, game = c.modes
    real, now = (auto_mode.running, auto_mode.windowed), set()
    auto_mode.running, auto_mode.windowed = lambda: set(now), lambda: [("Game.exe", "재미있는 <b>게임</b>"), ("vlc.exe", "영화")]
    try:
        p.pick(base.id)
        w.tick_apps()
        assert p.cards[game.id].btn_app.text() == "+ 프로그램" and c.mode == base.id
        now.add("game.exe")

        def choose(dlg):
            assert [x[1].isChecked() for x in dlg.checks.values()] == [False, False]
            dlg.checks["game.exe"][1].click()
            return True
        AppsDialog.exec = choose
        p.cards[game.id].btn_app.click()
        assert game.apps == ["Game.exe"] and "Game" in p.cards[game.id].btn_app.text() and c.mode == game.id, "이미 켜져 있으면 바로"
        w.apply(quiet=True)
        AppsDialog.exec = lambda dlg: "'게임' 모드에서" in dlg.checks["game.exe"][1].text() and False
        p.pick_apps(base.id)
        assert base.apps == []
        p.editor = object()
        now.clear()
        w.tick_apps()
        assert c.mode == game.id, "고치는 중에는 안 바꿈"
        p.editor = None
        w.tick_apps()
        assert c.mode == base.id and p.cards[base.id].property("on") == "true"
        # 저장 안 한 채로 · 모드를 꺼 둔 채로 게임을 켜도, 끄면 그대로
        for off in (False, True):
            c.blocks[0].enabled = False
            w._changed()
            if off:
                w.mode_off(c)
            now.add("game.exe")
            w.tick_apps()
            assert c.mode == game.id and c.blocks[0].enabled
            now.clear()
            w.tick_apps()
            assert c.mode == ("" if off else base.id) and not c.blocks[0].enabled
    finally:
        auto_mode.running, auto_mode.windowed = real
        if "exec" in vars(AppsDialog):
            del AppsDialog.exec
    _gone(w)


def test_modes():
    """모드 탭: 만들기 · 바꾸기 · '지금 상태 저장' · 되돌리기 · 단축키 · 트레이 · '모든 장치' · 카드마다 장치 고르기."""
    from PySide6.QtTest import QTest
    from app.ui import common
    from app.ui.mode_page import NewMode
    pk = lambda fc: chains.Block.new("peq", filters=[chains.new_filter(fc=fc, gain=3)])   # noqa: E731
    spk, hp = chains.Block.new("group", name="스피커"), chains.Block.new("group", name="헤드폰")
    spk.children, hp.children, hp.enabled = [pk(100)], [pk(200)], False
    w = _fresh([pk(900)], [spk, hp])
    chains_txt = lambda: (CFG.parent / "chains.txt").read_text("utf-8")   # noqa: E731
    live = lambda: {f for f in (100, 200, 700, 900) if f"Fc {f} " in chains_txt()}   # noqa: E731
    p, smsl = w.modes, w.setup.chain_for(SMSL.id)
    assert [w.tabs.tabText(i) for i in range(3)] == ["보정", "모드", "DSP"]
    said = []
    w.tray.notify = said.append
    w.tray._build_menu()
    menu = lambda: [a.text().split("\t")[0] for a in w.tray.menu.actions()]   # noqa: E731
    assert w.btn_mode.isHidden() and "모드" not in menu() and w.tray.hotkeys.own == (), "안 만든 사람에게는 안 보임"
    assert live() == {100, 900}

    w.tabs.setCurrentIndex(w._mode_tab)
    assert not p.cards and "헤드폰" in p.btn_add.text()
    # 만들기: 장치를 먼저 안 골라도 듣는 장치가 골라져 있고, 이름은 켜 둔 그룹 이름을 권함. 취소하면 안 만듦
    w._fill_chains(select=0)
    asked = []

    def answer(dlg):
        asked.append((dlg.name(), dlg.chain().device, dlg.what_lb.text()))
        dlg.dev_cb.setCurrentIndex(dlg.dev_cb.count() - 1)
        assert dlg.chain() is w.setup.main_chain() and dlg.name() == "모드 1" and "PEQ" in dlg.what_lb.text()
        dlg.dev_cb.setCurrentIndex(0)
        return len(asked) > 1
    NewMode.exec = answer
    try:
        p.btn_add.click()
        assert not smsl.modes
        p.btn_add.click()
    finally:
        del NewMode.exec
    assert asked == [("스피커", SMSL.id, "스피커: PEQ")] * 2 and w._chain() is smsl and [s.name for s in smsl.modes] == ["스피커"] and len(p.cards) == 1
    assert w.btn_mode.text() == "스피커" and not w.btn_mode.isHidden() and p.cards[smsl.mode].items_lb.text() == "스피커: PEQ" and "모든 장치: PEQ" in p.cards[smsl.mode].also_lb._full
    p.add("헤드폰")
    assert "SMSL" in p.cards[smsl.mode].btn_dev.text()
    # 켜고 끈 것은 들리기만 하고, 저장을 눌러야 모드에 남음 (블록 · DSP)
    from app.ui.mode_page import ModeEditor
    ed = p.editor = ModeEditor(p)
    assert ed.title_lb.text() == "헤드폰" and ed.checks[spk.id].isChecked() and not ed.checks[hp.id].isChecked()
    assert not ed.checks[hp.children[0].id].isEnabled(), "꺼진 그룹 안"
    ed.checks[spk.id].click()
    ed.checks[hp.id].click()
    ed.dsp_checks["crossfeed"].click()
    assert ed.checks[hp.children[0].id].isEnabled()
    w.apply(quiet=True)
    a, b = smsl.modes
    assert live() == {200, 900} and chains.dsp_block(smsl, "crossfeed").enabled and w.dsp.checks["crossfeed"].isChecked()
    lit = lambda: [i for i, x in p.cards.items() if x.property("on") == "true"]   # noqa: E731
    assert lit() == [b.id] and p.cards[b.id].items_lb.text() == "스피커: PEQ" and p.cards[b.id].chips.names == [], "카드에는 저장된 것"
    assert p.cards[b.id].on_lb.text() == "저장 안 됨" and w.btn_mode.text() == "헤드폰 *" and p.cards[b.id].act_save.isEnabled() and ed.btn_save.isEnabled()
    p.cards[b.id].act_save.trigger()
    assert p.cards[b.id].on_lb.text() == "켜짐" and w.btn_mode.text() == "헤드폰" and not p.cards[b.id].act_save.isEnabled() and not ed.btn_save.isEnabled()
    assert live() == {200, 900} and p.cards[b.id].items_lb.text() == "헤드폰: PEQ" and p.cards[b.id].chips.names == ["크로스피드"]
    assert p.cards[a.id].items_lb.text() == "스피커: PEQ" and p.cards[a.id].chips.names == []
    QTest.mouseClick(p.cards[a.id], Qt.MouseButton.LeftButton)
    assert live() == {100, 900} and not w.dsp.checks["crossfeed"].isChecked() and not ed.dsp_checks["crossfeed"].isChecked()
    assert lit() == [a.id] and w.btn_mode.text() == "스피커"
    n = len(w._history)
    p.pick(a.id)
    assert lit() == [a.id] and len(w._history) == n, "켜진 모드를 또 골라도 (트레이 · 단축키) 그대로"
    QTest.keyClick(p.cards[b.id], Qt.Key.Key_Return)
    assert lit() == [b.id]
    p.pick(a.id)
    # 켜진 카드를 한 번 더 누르면 꺼짐: 소리는 그대로, 바꿔도 '저장 안 됨'이 아님. 다시 누르면 저장해 둔 켜짐으로
    QTest.mouseClick(p.cards[a.id], Qt.MouseButton.LeftButton)
    assert smsl.mode == "" and lit() == [] and w.btn_mode.text() == "모드 고르기" and p.cards[a.id].on_lb.isHidden() and not p.cards[a.id].act_off.isEnabled()
    w.apply(quiet=True)
    assert live() == {100, 900} and not any("끄기" in x.text() for x in w._mode_menu().actions())
    spk.enabled = False
    w._changed()
    w.apply(quiet=True)
    assert live() == {900} and w.btn_mode.text() == "모드 고르기"
    QTest.mouseClick(p.cards[a.id], Qt.MouseButton.LeftButton)
    assert live() == {100, 900} and lit() == [a.id]
    # 저장 안 한 것이 있으면 첫 번째는 저장해 둔 상태로 (새로 넣은 블록은 지우지 않고 끔, 고친 값은 그대로), 두 번째에 꺼짐
    more = pk(700)
    smsl.blocks.insert(0, more)
    spk.children[0].params["filters"][0]["fc"] = 200
    w._fill_blocks()
    w._changed()
    w.apply(quiet=True)
    assert live() == {200, 700, 900} and w.btn_mode.text() == "스피커 *"
    QTest.mouseClick(p.cards[a.id], Qt.MouseButton.LeftButton)
    assert live() == {200, 900} and w.btn_mode.text() == "스피커" and smsl.blocks[0] is more and not more.enabled
    spk.children[0].params["filters"][0]["fc"] = 100
    smsl.blocks.remove(more)
    w._fill_blocks()
    p.cards[a.id].act_off.trigger()
    assert smsl.mode == "" and "소리는 그대로" in common.last_toast
    p.pick(a.id)
    next(x for x in w._mode_menu().actions() if x.text() == "모드 끄기").trigger()
    assert smsl.mode == ""
    p.pick(a.id)
    # 저장 안 하고 카드를 누르거나 다른 모드로 갔다 오면 저장해 둔 상태로, 되돌리기로 되살림. '고치기'를 여는 것은 안 건드림
    for back in (lambda: p.pick(a.id), lambda: (p.pick(b.id), p.pick(a.id))):
        ed.checks[spk.id].click()
        w.apply(quiet=True)
        assert live() == {900} and a.on[spk.id]
        p.pick(a.id, keep=True)
        assert live() == {900}
        back()
        assert live() == {100, 900} and w.btn_mode.text() == "스피커"
    ed.accept()
    p.editor = None
    # 보정 탭에서 바꿔도 · 새 블록은 저장한 모드에서만
    new = pk(700)
    smsl.blocks.insert(0, new)
    w._fill_blocks()
    w._changed()
    w.apply(quiet=True)
    assert live() == {100, 700, 900} and not b.on[new.id] and not a.on[new.id] and w.btn_mode.text() == "스피커 *"
    p.save(a.id)
    w.apply(quiet=True)
    assert live() == {100, 700, 900} and not b.on[new.id] and "PEQ" in p.cards[a.id].items_lb.text()
    # 단축키 · 트레이 · 왼쪽 띠
    reg, w.tray.hotkeys.register = w.tray.hotkeys.register, lambda: []      # 이 PC 의 키를 진짜로 잡지 않게
    p.set_key(b.id, "Ctrl+Shift+2")
    w.tray._on_hotkey(tray_mod.OWN_KEY)
    assert said[-1] == "모드: 헤드폰" and live() == {200, 900} and lit() == [b.id]
    p.set_key(b.id, "")
    w.tray.hotkeys.register = reg
    w.tray._build_menu()
    assert "모드" in menu()
    acts = w._mode_menu().actions()
    assert [(x.text(), x.isChecked()) for x in acts] == [("스피커", False), ("헤드폰", True), ("모드 끄기", False)]
    acts[0].trigger()
    assert live() == {100, 700, 900}
    # 되돌리기: 모드 바꾼 것 · 지운 것
    w.undo()
    smsl = w.setup.chain_for(SMSL.id)
    assert live() == {200, 900} and chains.mode_of(smsl).name == "헤드폰"
    p.remove(smsl.mode)
    w.apply(quiet=True)
    assert [s.name for s in smsl.modes] == ["스피커"] and live() == {200, 900} and w.btn_mode.text() == "모드 고르기"
    w.undo()
    smsl = w.setup.chain_for(SMSL.id)
    assert [s.name for s in smsl.modes] == ["스피커", "헤드폰"] and set(p.cards) == {s.id for s in smsl.modes}
    p.move(smsl.modes[1].id, -1)
    p.rename(smsl.modes[0].id, "밤 & 헤드폰")
    assert [s.name for s in smsl.modes] == ["밤 & 헤드폰", "스피커"]
    # 다시 켜도 남아 있음
    w.apply(quiet=True)
    s = chains.load(w.info).chain_for(SMSL.id)
    assert [x.name for x in s.modes] == ["밤 & 헤드폰", "스피커"] and chains.mode_of(s).name == "밤 & 헤드폰"

    # 비교하는 중에 모드를 바꾸면 비교는 끝
    w.btn_ab.click()
    assert w.setup.raw_ab
    p.pick(smsl.modes[1].id)
    assert not w.setup.raw_ab and live() == {100, 700, 900}
    # 카드 곡선: 켜지 않은 모드도, 켰을 때 보정 탭에 그려지는 것과 같음. 그리느라 지금 설정은 안 바뀜
    import numpy as np
    was = w.setup.to_json(), chains_txt()
    p.update_curves()
    assert (w.setup.to_json(), chains_txt()) == was
    drawn = {i: x.curve.db["L"] for i, x in p.cards.items()}
    assert len(drawn) == 2 and len({x.curve.span for x in p.cards.values()}) == 1
    for m in reversed(smsl.modes):
        p.pick(m.id)
        w.update_graph()
        if not chains.dsp_block(smsl, "crossfeed").enabled:           # (크로스피드가 있으면 보정 탭은 엔진이 잰 뒤에)
            assert np.allclose(drawn[m.id], w.plot._curves["eq"].getData()[1], atol=0.01), m.name
    p.pick(smsl.modes[1].id)

    # DSP · 스템EQ 는 다 켜도 하나도 안 숨고 카드 안에 들어감
    from app.ui.mode_page import CHIPS
    m, card = smsl.modes[1], p.cards[smsl.modes[1].id]
    card.show_state("true", ["ㄱ", "ㄴ", "ㄷ", "ㄹ"], [*CHIPS.values(), "스템EQ"], [])
    assert "외 2개" in card.items_lb.text() and len(card.chips.labels) == 10
    assert all(card.chips.rect().contains(x.geometry()) for x in card.chips.labels), [x.geometry() for x in card.chips.labels]
    p.refresh()
    # 창을 줄이면 한 줄에 놓는 카드가 줄고, 옆으로 안 넘침
    for wide in (1900, 1156):
        w.resize(wide, 700)
        for _ in range(5):
            app.processEvents()
        view = p.parentWidget()
        assert p.width() <= view.width() and p.btn_add.height() == next(iter(p.cards.values())).height(), (wide, p.width(), view.width())
    # '모든 장치': 거기 블록만 켜고 끔
    main = w.setup.main_chain()
    p.add("전체", main)
    assert len(p.cards) == 3 and list(p.cards)[-1] == main.mode and w._chain() is main, "한 화면에 전부, 듣는 장치 것이 앞"
    ed = p.editor = ModeEditor(p)
    assert len(ed.checks) == 1
    ed.checks[w.setup.main_chain().blocks[0].id].click()
    ed.btn_save.click()
    p.editor = None
    assert "원음" in p.cards[w.setup.main_chain().mode].items_lb.text()
    w.apply(quiet=True)
    assert live() == {100, 700} and w.setup.main_chain().modes[0].name == "전체" and w.btn_mode.text() == "전체"
    p.pick(smsl.modes[0].id)
    assert [x.text().split("\t")[0] for x in w._mode_menu(device=SMSL.id).actions()] == [SMSL.label, "밤 && 헤드폰", "스피커", "모드 끄기", "", "모든 장치", "전체", "모드 끄기"]

    # 카드에서 다른 장치 고르기: 장치끼리는 복사 (묻지 않음), 빈 장치면 바로 켜짐. SMSL 은 그대로
    FAKE.attached.add(DEV.id)
    w.reload_devices()
    w.setup.chains.append(chains.Chain(DEV.id, DEV.label))
    dev, night = w.setup.chain_for(DEV.id), smsl.modes[0]
    items = p.device_menu(night.id).actions()
    assert [x.isChecked() for x in items[:3]] == [True, False, False] and "모든 장치" in items[2].text() and "추가" in items[-1].text()
    LOG.clear()
    was = [b.id for b in smsl.blocks]
    items[1].trigger()
    assert not LOG and [x.name for x in dev.modes] == ["밤 & 헤드폰"] and dev.mode == dev.modes[0].id and w._chain() is dev
    assert [b.id for b in smsl.blocks] == was and len(smsl.modes) == 2 and p.cards[dev.mode].property("on") == "other"
    w.apply(quiet=True)
    assert chains_txt().count("Fc 200 ") == 2
    # 다른 장치의 카드를 누르면 그 장치만 바뀜
    p.pick(smsl.modes[1].id)
    assert w._chain() is smsl and lit()[0] == smsl.modes[1].id and dev.mode == dev.modes[0].id
    # '블록 모두 끄기' 해 둔 장치도 카드를 누르면 들림
    smsl.enabled = False
    p.refresh()
    assert smsl.modes[1].id not in lit()
    p.pick(smsl.modes[1].id)
    assert smsl.enabled and smsl.modes[1].id in lit()
    # '모든 장치'로는 옮김 (두 번 걸리지 않게 물어봄), 되돌리기
    p.send(smsl.modes[1].id, main)
    assert "두 번 걸리지 않게" in LOG[-1][1][1] and [x.name for x in smsl.modes] == ["밤 & 헤드폰"] and [x.name for x in main.modes] == ["전체", "스피커"]
    w.undo()
    assert len(w.setup.chain_for(SMSL.id).modes) == 2 and [x.name for x in w.setup.main_chain().modes] == ["전체"], common.last_toast
    _gone(w)


def test_mode_dsp_knobs():
    """DSP 탭의 값도 모드마다: 노브만 돌려도 '저장 안 됨', 저장해야 남고 모드를 바꾸면 노브 · 엔진 설정 · 카드 곡선이 따라감."""
    import numpy as np
    from app.ui import block_editors as be, loudness_dialog as ld
    vol, old_v, old_ld = [-20.0], be.LoudnessEditor.read_volume, ld.LoudnessCalDialog.exec
    be.LoudnessEditor.read_volume = staticmethod(lambda device: vol[0])
    try:
        w = _fresh([], [chains.Block.new("peq", filters=[chains.new_filter(fc=100, gain=3)])])
        w.engine_outdated = lambda: False
        d, p = w.dsp, w.modes
        c = w._chain()
        w.tabs.setCurrentIndex(w._dsp_tab)
        for k in ("level", "deesser", "reverb", "loudness"):
            d.checks[k].click()
        d.add("vital")

        def flush():                                                # 돌리는 동안 모아 두는 타이머를 바로
            for ed in (d.vital, d.reverb, d.loudness):
                if ed._timer.isActive():
                    ed._timer.stop()
                    ed._timer.timeout.emit()
        turn = {                                                    # 이름 → (돌리기, 지금 값 읽기 — 화면, 엔진 줄 조각)
            "vital": (lambda v: d.vital.knobs["process"].dial.setValue(v), lambda: d.vital.knobs["process"].dial.value(), "Process {} "),
            "lc": (lambda v: d.vital.knobs["lc_gain"].dial.setValue(v), lambda: d.vital.knobs["lc_gain"].dial.value(), "LCGain {} "),
            "deesser": (lambda v: d.deesser.amount.dial.setValue(v), lambda: d.deesser.amount.dial.value(), "DeEsser: Amount {} "),
            "reverb": (lambda v: d.reverb.knob.dial.setValue(v), lambda: d.reverb.knob.dial.value(), ""),
            "loudness": (lambda v: d.loudness.knob.dial.setValue(v), lambda: d.loudness.knob.dial.value(), ""),
            "ref": (lambda v: d.loudness.ref.setValue(-v), lambda: -d.loudness.ref.value(), "ReferenceOffset -{}"),
        }
        now = lambda: {k: g() for k, (_s, g, _t) in turn.items()}    # noqa: E731
        d.vital.knobs["process"].dial.setValue(31)
        flush()
        assert w.btn_mode.isHidden(), "모드를 안 만든 사람에게는 아무 표시도 없음"
        p.add("낮")
        day, first = c.modes[0], now()
        assert w.btn_mode.text() == "낮"
        # 하나씩 돌리면 저장 안 됨 → 카드를 누르면 저장해 둔 값으로
        for i, (k, (put, get, txt)) in enumerate(turn.items()):
            put(60 + i if k != "ref" else 40)
            flush()
            assert w.btn_mode.text() == "낮 *" and get() != first[k], k
            assert txt.format(int(get())) in chains_txt(), (k, chains_txt())
            w.tabs.setCurrentIndex(w._mode_tab)
            assert p.cards[day.id].on_lb.text() == "저장 안 됨" and p.cards[day.id].act_save.isEnabled()
            p.pick(day.id)
            assert now() == first and w.btn_mode.text() == "낮" and p.cards[day.id].on_lb.text() == "켜짐", k
            w.tabs.setCurrentIndex(w._dsp_tab)
        for go in (lambda: (d.target_cb.setCurrentIndex(2), d.target_cb.activated.emit(2)), d.resets["vital"].click,
                   lambda: (vol.__setitem__(0, -33.0), d.loudness.btn_now.click(), flush())):
            go()
            assert w.btn_mode.text() == "낮 *"
            w.undo()
            c = w.setup.chain_for(SMSL.id)
            day = c.modes[0]
            assert w.btn_mode.text() == "낮" and now() == first, "되돌리기로도"

        def cal(dlg):
            dlg.spl.setValue(70)
            dlg.take()
            return dlg.result()
        ld.LoudnessCalDialog.exec = cal
        d.loudness.btn_cal.click()
        assert w.btn_mode.text() == "낮 *" and d.loudness.phon.value() == 70, "소음계로 맞춘 것도"
        p.pick(day.id)
        assert d.loudness.phon.value() == 75 and now() == first
        # 저장하면 그 모드에만. 껐다 켜도, 단축키로 바꿔도
        for i, (put, _g, _t) in enumerate(turn.values()):
            put(50 + i)
        flush()
        p.add("밤")
        night, second = c.modes[1], now()
        assert w.btn_mode.text() == "밤" and all(second[k] != first[k] for k in first)
        reg, w.tray.hotkeys.register = w.tray.hotkeys.register, lambda: []
        p.set_key(day.id, "Ctrl+Shift+2")
        w.tray._on_hotkey(tray_mod.OWN_KEY)
        w.tray.hotkeys.register = reg
        assert now() == first and w.btn_mode.text() == "낮" and "Process 31 " in chains_txt()
        p.pick(night.id)
        assert now() == second and "Process 50 " in chains_txt() and "DeEsser: Amount 52 " in chains_txt()
        back = chains.load(w.info).chain_for(SMSL.id)
        assert chains.mode_of(back).id == night.id and not chains.mode_dirty(back)
        assert {m.name: m.knobs[chains.dsp_block(back, "reverb").id]["amount"] for m in back.modes} == {"낮": first["reverb"], "밤": second["reverb"]}
        # 끈 DSP 의 노브도: 저장 안 하면 되돌아가니 표시
        d.checks["deesser"].click()
        p.save(night.id)
        d.deesser.amount.dial.setValue(9)
        assert w.btn_mode.text() == "밤 *" and "DeEsser" not in chains_txt()
        p.pick(night.id)
        assert d.deesser.amount.dial.value() == second["deesser"]
        # 카드 곡선은 그 모드의 값으로 (켜지 않은 모드도)
        w.tabs.setCurrentIndex(w._mode_tab)
        p.update_curves()
        ys = {i: x.curve.db["L"] for i, x in p.cards.items()}
        assert np.max(np.abs(ys[day.id] - ys[night.id])) > 1
        _gone(w)
    finally:
        be.LoudnessEditor.read_volume, ld.LoudnessCalDialog.exec = staticmethod(old_v), old_ld


def test_compare_with_original():
    """왼쪽 띠 '원음과 비교': EQ 를 빼되 같은 크기로. 되돌리기에 안 남고, 무엇이든 바꾸거나 창을 숨기면 끝."""
    peq = chains.Block.new("peq", filters=[chains.new_filter(fc=1000, gain=6)])
    w = _fresh([peq])
    w.chk_pre_auto.setChecked(True)
    n = len(w._history)
    assert w.btn_ab.isEnabled() and "Fc 1000" in chains_txt()
    want = chains.match_db(w.setup, w.setup.main_chain(), CFG.parent)
    w.btn_ab.click()
    assert w.setup.raw_ab and w.on_lb.text() == "원음 듣는 중" and "Fc 1000" not in chains_txt()
    assert -6 < want < 0 and f"Preamp: {want:.2f} dB" in chains_txt(), "원음도 EQ 만큼 작게"
    assert len(w._history) == n and '"raw_ab": true' not in w._history[-1][0], "되돌리기에는 안 남음"
    w.apply(quiet=True)
    assert w.setup.raw_ab, "바뀐 게 없으면 그대로"
    # 값을 바꾸면 바꾼 소리가 들리게 끝남
    peq.params["filters"][0]["gain"] = 3
    w._changed()
    assert not w.setup.raw_ab and not w.btn_ab.isChecked() and "Gain 3" in chains_txt()
    # 전원을 끄면 원래 뜻(정말 원음)이고 비교 단추는 잠김
    w.btn_ab.click()
    w.chk_on.setChecked(False)
    assert not w.setup.raw_ab and not w.btn_ab.isEnabled() and "Include: chains.txt" not in CFG.read_text("utf-8")
    w.undo()                                                        # (전원 끈 것을 되돌림)
    # 되돌리기 · 창 숨기기
    w.btn_ab.click()
    w.undo()
    assert not w.setup.raw_ab and not w.btn_ab.isChecked() and "Gain 6" in chains_txt()
    w.btn_ab.click()
    w.hide()
    assert not w.setup.raw_ab and "Fc 1000" in chains_txt()
    # EQ 쪽이 더 크면 원음을 올리지 않고 알림
    w.show()
    w.chk_pre_auto.setChecked(False)
    w.pre_knob.dial.setValue(0)
    w.btn_ab.click()
    from app.ui import common
    assert "Preamp: 0.00 dB" in chains_txt() and "더 커요" in common.last_toast, common.last_toast
    # 비교하다가 앱이 꺼졌으면 다음에 켤 때 EQ 를 다시
    w.refresh()
    assert not w.setup.raw_ab and "Fc 1000" in chains_txt()
    _gone(w)


def test_karaoke():
    """노래방: 켜면 보컬만 빠지고 끄면 원래대로, 모델이 없으면 받고 나서, 되돌리기 · 종료에 안 남음, 발음 줄, 점수판."""
    import numpy as np
    from app.core import karaoke, letters, lyrics as ly, lyrics_llm, now_playing as np_, stems
    from app.core.lyrics_sources import Line
    from dataclasses import replace as pw_replace
    from PySide6.QtTest import QTest
    from app.ui import common, karaoke_bar as kb, karaoke_result as kr, lyrics_page as lp
    keep = stems.stem_exe, stems.model_ready, stems.Download, FAKE.installed, set(FAKE.attached), karaoke.mics, np_.Watcher, ly.Finder
    have, asked, got = [False], [], []

    class DL:
        size, got = 84_000_000, 0

        def __init__(self, six=False):
            self.cancelled, self.six = False, six

        def run(self):
            got.append(self.six)
            have[0] = True
            return True

    class H:
        state, gpu, ms, error, stats, want, vocal = "off", "카드", 94.0, "", {}, None, []

        def update(self, want, devices=(), six=False):
            self.want = want, list(devices)
            self.state = "ready" if want else "off"

        def running(self):
            return self.state != "off"

        def live(self, device=""):
            return []

        def playing(self, device=""):
            return self.running()

        def retry(self):
            self.state = "off"
        stop = retry

    class FakeWatcher(np_.Watcher):
        def start(self):
            self._stop = True

        def stop(self, wait=0.0):
            self._stop = None

    class FakeFinder(ly.Finder):
        def resolve(self, track, force=False, alive=None):
            r = self.store.get(track) or ly.Result(True, [Line(1, "夜に駆ける"), Line(3, "沈むように"), Line(5, "溶けてゆくように")], "alsong", track.title)
            self.store.put(track, r)
            return r

    class FakeMic:
        rate, open = 48000, 0

        def __init__(self, name):
            FakeMic.open += 1

        def take(self):
            return None

        def close(self):
            FakeMic.open -= 1
    try:
        stems.stem_exe, stems.model_ready, stems.Download = lambda: Path("x"), lambda six=False: six in got if six == letters.MODEL else have[0], DL
        lp.now_playing.Watcher, lp.ly.Finder, karaoke.mics = FakeWatcher, FakeFinder, lambda: ["책상 마이크"]
        FAKE.installed = False
        w = pw.ProcessorWindow()
        w.lyrics.kara.btn.click()
        assert not w.lyrics.kara.on and not w.lyrics.kara.btn.isChecked() and "엔진을 설치" in common.last_toast, "못 켜는 까닭을 알림"
        _gone(w)

        FAKE.installed = True
        FAKE.attached.clear()
        FAKE.attached.add(SMSL.id)
        chains.save(chains.Setup(), engine_ctl.EngineInfo(True, "", str(CFG), 1))
        w = pw.ProcessorWindow()
        _sync(w)
        w.show()
        w.tabs.setCurrentIndex(w._lyrics_tab)
        p, k = w.lyrics, w.lyrics.kara
        w.stems.helper = H()
        k.tap = type("Tap", (), {"read": lambda *a: None, "close": lambda *a: None, "hush": lambda *a: True})()
        p.line = type("L", (), {"key": 0, "line": lambda *a: None, "close": lambda *a: None})()      # 켜 둔 진짜 앱의 소리 위치를 안 읽게
        k.letters = letters.Letters(type("Tap", (), {"read": lambda *a: None, "close": lambda *a: None}),
                                    lambda: type("E", (), {"ms": 0.0, "close": lambda _s: None})(), letters.Store(CFG / "letters"))
        k.session = k.line.session = karaoke.Session(type("Tap", (), {"read": lambda *a: None, "close": lambda *a: None}), FakeMic)
        w.apply(quiet=True)
        n = len(w._history)
        assert k.isHidden() and k.btn.isVisible() and "StemSplit" not in chains_txt()
        k.btn.click()                                        # 모델이 없음 → 받고 나서 보컬이 빠짐
        assert have[0] and k.on and k.isVisible() and k.btn.isChecked()
        _sync(w)
        assert got == [False, letters.MODEL] and "StemSplit: Delay 6000" in chains_txt() and k.letters.running, "글자 맞추기 모델도 받고 더 늦춤"
        assert "+-1*VOCL" in chains_txt() and w.setup.main_chain().stems.get("on") in (None, False) and w.stems.helper.want == (True, [SMSL.id])
        assert len(w._history) == n and "노래방" in w.stems.status()[0] and "마이크를 고르면" in k.message()
        k.vocal_cb.setCurrentIndex(2)
        k.vocal_cb.activated.emit(2)
        assert "Preamp: -12.00 dB" in chains_txt() and lp.prefs()["kara_vocal"] == -12.0
        w.setup.main_chain().blocks.append(chains.Block.new("basic"))
        w._changed()
        assert len(w._history) == n + 1, "노래방을 켜고 끄는 것은 되돌리기에 안 남음"
        w.undo()
        assert w.setup.mr == -12.0 and "StemSplit" in chains_txt(), "되돌려도 노래방은 그대로"

        # 발음 줄: AI 가 없으면 연결하라는 단추, 있으면 저절로
        p.watcher.state = np_.State("a", "노래방 곡", "가수", "", True, 2.0, time.monotonic(), 60.0, 1.0, True)

        def wait(ok):
            end = time.time() + 5
            while not ok() and time.time() < end:
                app.processEvents()
                time.sleep(0.01)
            assert ok()
        wait(lambda: p.result is not None and k.btn_ai.isVisible())
        assert p.pron_on() and not p.act_pron.isChecked()
        lyrics_llm.connect(lambda system, *a: (asked.append(system), "[0] 요루니\n[1] 시즈무\n[2] 토케테")[1])
        p.ai_changed()
        wait(lambda: p.view.rows[0].subs == ["요루니"])
        assert len(asked) == 1 and not k.btn_ai.isVisible()
        k.chk_pron.setChecked(False)
        assert p.view.rows[0].subs == []
        k.chk_pron.setChecked(True)
        assert p.view.rows[0].subs == ["요루니"] and len(asked) == 1, "한 번 적은 곡은 다시 안 물음"

        assert p.view.flow and p.stage.lead
        # 기본 화면: 가사가 싱크에 맞춰 멈추지 않고 흐름. 줄이 시작 · 끝날 때 띠 가운데가 그 줄의 위 · 아래 경계
        v, gap = p.view, p.view._px() * 0.72
        p.view.grab()
        for i, r in enumerate(v.rows[:-1]):
            after = v.rows[i + 1].t
            assert abs(v._flow_y(r.t) - (r.y - gap / 2)) < 1e-6 and abs(v._flow_y((r.t + after) / 2) - (r.y + r.h / 2)) < 1e-6
            assert abs(v._flow_y(after - 1e-9) - v._flow_y(after)) < 1e-3, "줄이 바뀔 때 안 튐"
            for y in np.linspace(r.y - gap / 2, r.y + r.h + gap / 2, 9)[:-1]:
                up, down = v._band(y)
                assert up + down > v.height() * 0.8 - 0.01 or y - up <= r.y - gap / 2 + 0.01 and y + down >= r.y + r.h + gap / 2 - 0.01, "부르는 줄은 늘 띠 안에 (창이 낮아서 줄인 띠는 빼고)"
        ys = [v._flow_y(t / 10) for t in range(0, 80)]
        assert all(b >= a for a, b in zip(ys, ys[1:])) and abs(v._flow_y(1e4) - (v.rows[-1].y + v.rows[-1].h / 2)) < 1e-6
        clock, v.clock = v.clock, lambda: v.rows[1].t + 0.5
        v._settle()
        a = v._pos
        v.clock = lambda: v.rows[1].t + 0.7
        v.tick()
        v.grab()
        assert v._pos > a and v.index == 1
        v._hold, v._to = time.monotonic() + 9, v._pos
        v.tick()
        assert v.scroll_pos() == v._to, "휠로 넘겨 보는 동안은 멈춤"
        v._hold, v.clock = 0.0, clock
        v._settle()
        # 글자마다 색: 맞춘 줄만, 부른 데까지 (원문 · 발음 줄 같이)
        k._letters_poll(p.watcher.state)
        k.letters._load()
        wait(lambda: k.letters._song.lines)                    # 듣는 스레드가 먼저 집어 갔으면 다 준비할 때까지
        r = v.rows[0]
        assert k._words[2][0][2] == "요루니" and r.pron and k.sung(r.t) is None
        x = next(x for x in k.letters._song.lines if x.t == r.t)
        k.letters._song.sung[r.t] = letters.Sung(x.plan, [1.0 + 0.1 * i for i in range(len(x.plan.ids))], 1.0 + 0.1 * len(x.plan.ids))
        spots = v._spots_of(0)
        assert len(spots) == 2 and len(spots[0][0][3]) == len(r.text) + 1 and all(b >= a for a, b in zip(spots[0][0][3], spots[0][0][3][1:]))
        wide = [v._sung_path(0, (n, n)).boundingRect().right() for n in (0.5, 1, 2.5, len(r.text))]
        assert wide == sorted(wide) and wide[0] < wide[-1] and v._sung_path(0, (0, 0)).isEmpty()
        keep_letters, v.clock = v.letters, lambda: r.t + 0.3
        v._settle()
        shots = []
        for n in (0.0, 1.5, 9.0):
            v.letters = lambda t, n=n: (n, n) if t == r.t else None
            shots.append(v.grab().toImage())
        assert shots[0] != shots[1] != shots[2], "부른 만큼 색이 바뀜"
        v.letters, v.clock = keep_letters, clock
        v._settle()
        # 키네틱은 노래방에서 안 씀: 켜 두었어도 기본 화면, 단추와 메뉴는 숨김
        assert p.chk_art.isHidden() and not p.theme_menu.menuAction().isVisible() and p.stack.currentWidget() is p.view
        p.chk_art.setChecked(True)
        assert p.stack.currentWidget() is p.view and not p.art_here()
        # 보컬 싱크: 노래방에서는 안 골랐으면 켜짐, 끄면 글자로 맞추지도 않음
        assert p.btn_vocal.isChecked() and p.vocal_on()
        lag, k.letters.lag = k.letters.lag, lambda *_a: (-1.0, 6)
        p.finder.store.set_offset(p.track, 0.0, by="")
        p.offset, p._sync = 0.0, p._sync_state("")
        p.btn_vocal.click()
        p._sync_poll()
        assert p.offset == 0 and p.finder.store.offset_by(p.track) == "", "꺼 두면 그대로"
        p.btn_vocal.click()
        p._sync_poll()
        assert p.offset == 1.0 and p.finder.store.offset_by(p.track) == "vocal"
        p.btn_vocal.click()
        assert p.offset == 0
        k.letters.lag = lag
        p.finder.store.set_offset(p.track, 0.0, by="")
        lp.put(vsync=None)
        p.vsync_changed()
        t0 = v.rows[v.index].t
        assert 0 <= p.stage.fill(t0) <= 1 and p.stage.fill(99.0) is None
        fill = p.stage.fill
        for u in (0.0, 0.5, 1.0):
            p.stage.fill = lambda _t, u=u: u
            p.stage.grab()
        p.stage.fill = fill
        p.stage.resize(800, 450)
        p.stage.grab()

        # 나중에 꽂은 마이크: 목록을 펼치면 보임
        seen = kb.audio_devices.changed
        kb.audio_devices.changed, karaoke.mics = lambda: True, lambda: ["책상 마이크", "유믹"]
        k.mic_cb.showPopup()
        k.mic_cb.hidePopup()
        kb.audio_devices.changed = seen
        assert k.mic_cb.findData("유믹") == 2 and k.mic_cb.currentIndex() == 0 and FakeMic.open == 0

        # 마이크 → 점수
        k.mic_cb.setCurrentIndex(1)
        k.mic_cb.activated.emit(1)
        assert FakeMic.open == 1 and k.session.running and lp.prefs()["kara_mic"] == "책상 마이크" and k.message() == ""
        assert not k.btn_score.isEnabled() and k.songs == [], "아직 끝까지 부른 곡이 없음"
        now = time.monotonic()
        k.session.since = now - 30
        for i in range(500):
            f = (now - 28 + i * 0.05, 60 + i // 8 * 5 % 12, -20.0 - i % 8 * 2)
            k.session.ref.frames.append(f)
            k.session.mine.frames.append(f)
        k.result.show_score(k.session.result(now - 30, now), "곡", True, False)
        assert k.result.isVisible() and k.result.total_text() == "0" and k.result.tier == "100" and not k.result._shown.isNull()
        k.line.grab()
        QTest.mouseClick(k.result, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
        assert k.result.isVisible() and k.result.total_text() == "100", "올라가는 중에 누르면 끝까지 보여 주기만"
        QTest.mouseClick(k.result, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
        assert k.result.isHidden() and not p.watcher._todo, "멈춰 둔 곡이 없으면 닫기만"
        for tier in kr.LINES:
            k.result.show_score(karaoke.Score({n: at for at, n in karaoke.TIERS}.get(tier, 0), 0, 0, 0 if tier == karaoke.NONE else 90), "곡", True, True)
            k.result.grab()
            k.result._t0 -= kr.COUNT_S + 1
            k.result.grab()
            assert k.result.tier == tier and not k.result._shown.isNull()
        w.resize(w.minimumSize())
        app.processEvents()
        c = k.result.panel().toAlignedRect()
        assert k.result.rect().contains(c) and c.contains(k.result.btn_close.geometry()) and c.contains(k.result.btn_again.geometry()), (k.result.rect(), c)
        k.result.btn_again.click()
        assert k.result.isHidden() and p.watcher._seek == 0.0
        # 끝까지 부르면 저절로
        a = now - 30
        k.rounds._cuts = [(now, a, now + 1, "곡", True)]
        k.poll(p.watcher.state)
        assert k.result.isVisible() and k.result.title == "곡" and k.result.btn_close.text() == "닫기"
        k.result.hide()

        # 곡이 끝나기 직전에 멈추고 점수 → 누르면 다음 곡
        W, st = p.watcher, p.watcher.state

        def play(title, pos, playing, at):
            W.state = np_.State("a", title, "가수", "", playing, pos, at, 60.0, 1.0, True, True, True, True)
            k.poll(W.state, at)
        good, let, outs = karaoke.Score(90, 90, 90, 95), karaoke.let_out, []
        karaoke.let_out = outs.append
        k.session.result = lambda a, b, ends=False: good
        k.session.live, k.rounds = good, karaoke.Rounds()
        now = time.monotonic()
        play("곡", 1.0, True, now)
        k.rounds.played = 50.0
        play("곡", 40.0, True, now + 0.1)
        assert W.hold == "", "아직 끝이 아님"
        play("곡", 55.0, True, now + 0.2)
        play("곡", 55.1, True, now + 0.3)
        assert W.hold == W.state.id
        W.held, W.hold = W.hold, ""                          # 재생 정보 쪽이 끝에서 멈춤
        play("곡", 59.6, False, now + 0.4)
        assert k._wait == "next" and k.result.isHidden() and len(outs) == 1 and outs[0] >= 0.5, "늦춰 둔 끝부분을 마저 들려줌"
        play("곡", 59.6, False, now + 5)
        assert k.result.isVisible() and k.result.btn_close.text().startswith("다음 곡") and not k.result._timer.isActive(), "누를 때까지 기다림"
        k.result.btn_close.click()
        assert W._todo[-1:] == ["next"] and k.result.isHidden() and not k._wait
        W._todo = []
        play("다음", 0.0, False, time.monotonic() + 1.5)
        assert W._todo[-1:] == ["play"], "다음 곡이 멈춘 채로 나오면 틀어 줌"
        W._todo = []
        # 바로 결과: 부르다 말고 멈추고 점수 → 다음 곡 · 이어 부르기
        k.session.live = None
        k._show()
        assert not k.btn_now.isEnabled(), "아직 안 부름"
        t1, n1 = time.monotonic(), len(k.songs)
        play("다음", 20.0, True, t1)
        k.session.live = good
        k._show()
        assert k.btn_now.isEnabled()
        k.btn_now.click()
        assert W._todo[-1:] == ["pause"] and k._wait == "next" and k.result.isVisible() and k.result.btn_close.text().startswith("다음 곡")
        assert len(k.songs) == n1 + 1 and k.songs[-1][0] == "다음" and not k.btn_now.isEnabled() and k.btn_score.isEnabled()
        W._todo = []
        play("다음", 20.0, False, t1 + 0.5)
        assert k.result.isVisible() and k._wait == "next" and not k.rounds._cuts, "점수가 두 번 안 나옴"
        play("다음", 20.1, True, t1 + 1)                      # 재생 앱에서 이어 틀면 점수판이 닫히고 거기서부터 다시 셈
        assert k.result.isHidden() and not k._wait and not k.rounds._done
        # 못 맞춰서 다음 곡이 나와 버림 → 그 곡을 멈췄다가 처음부터
        k.session.live, now = good, time.monotonic() + 10
        play("다음", 55.0, True, now)
        k.rounds.played = 50.0
        outs.clear()
        w.stems.live_delay = lambda: 3.0
        play("셋째", 0.1, True, now + 0.1)
        assert W._todo[-1:] == ["pause"] and k._wait == "play" and abs(outs[0] - 2.9) < 0.05, "앞 곡의 끝까지만 마저 들려줌"
        karaoke.let_out = let
        del w.stems.live_delay
        W._todo, W._seek = [], None
        play("셋째", 0.2, False, now + 5)
        assert k.result.isVisible() and k.result.title == "다음"
        # 점수 보기: 노래방을 켠 뒤로 끝까지 부른 곡들. 누르면 그 점수판, 닫으면 그대로 다음 곡
        assert [t for t, _r in k.songs] == ["곡", "곡", "다음", "다음"] and k.btn_score.isEnabled()
        k.btn_score.click()
        k.scores.grab()
        assert k.scores.isVisible() and k.scores._at(k.scores.row(0).center()) == 3
        QTest.mouseClick(k.scores, Qt.MouseButton.LeftButton, pos=k.scores.row(0).center().toPoint())
        assert k.scores.isHidden() and k.result.title == "다음" and k.result.btn_close.text().startswith("다음 곡")
        k.result.btn_close.click()
        assert W._todo[-1:] == ["play"] and W._seek == 0.0
        W._todo, W._seek = [], None
        # 점수판을 두고 재생 앱에서 직접 틀면 비켜 줌
        k._wait, k._stopped = "next", True
        k.result.show_score(good, "셋째", True, True, True)
        play("셋째", 1.0, True, now + 6)
        assert k.result.isHidden() and not k._wait and not W._todo
        del k.session.result

        # 키: 반주의 음정. 예전 엔진이면 알림만, 다음 곡 · 노래방을 끄면 0
        old_engine, w.engine_outdated = w.engine_outdated, lambda: True
        k.btn_up.click()
        assert w.setup.key == 0 and "KeyShift" not in chains_txt()
        w.engine_outdated = lambda: False
        n_hist = len(w._history)
        k.btn_up.click()
        k.btn_up.click()
        assert w.setup.key == 2 and k.key_lb.text() == "+2" and k.session.key == 2 and "KeyShift: Semitones 2" in chains_txt() and len(w._history) == n_hist
        for _ in range(9):
            k.btn_down.click()
        assert w.setup.key == -6 and not k.btn_down.isEnabled() and k.btn_up.isEnabled()
        play("넷째", 0.1, True, now + 7)
        play("넷째", 9.0, True, now + 16)
        assert w.setup.key == 0 and "KeyShift" not in chains_txt() and k.key_lb.text() == "0"
        k.btn_up.click()
        w.engine_outdated = old_engine

        # 간주 점프: 다음 가사 3초 전으로, 부르는 중 · 가까우면 꺼짐
        keep_lines, p.result.lines[:] = list(p.result.lines), [Line(1, "가나다라"), Line(4, "마바사아"), Line(30, "자차카타")]
        k._spans, W.state, p.track = (None, [], {}), st, ly.Track(st.title, st.artist, st.album, st.app, st.duration)
        W.state = pw_replace(st, pos=2.0, at=time.monotonic())
        k._jumped = 0.0
        assert k._ahead(W.state, time.monotonic() + 9) is None or p.clock() < 1
        clock = p.clock
        k.rounds.start = 0.0
        for c, want in ((2.0, None), (12.0, 27.0), (24.0, None), (40.0, None)):
            p.clock = lambda c=c: c
            assert k._ahead(W.state, time.monotonic()) == want, (c, want)
        w.stems.live_delay = lambda: 6.0                       # 옮긴 소리가 6초 뒤에 나오면 9초 남은 간주는 뛰어도 안 빨라짐
        for c, want in ((17.0, 27.0), (19.0, None), (21.0, None)):
            p.clock = lambda c=c: c
            assert k._ahead(W.state, time.monotonic()) == want, (c, want)
        del w.stems.live_delay
        p.clock, before = lambda: 12.0, k.rounds.played
        W.state = pw_replace(st, pos=18.0, at=time.monotonic())      # 재생 앱은 늦춘 만큼 앞서 있음 → 건너뛴 것은 9초
        k.jump()
        assert W._seek is not None and abs(W._seek - 27.0) < 3 and abs(k.rounds.played - before - 9) < 0.2 and not k.btn_jump.isEnabled()
        p.clock, W._seek, p.result.lines[:] = clock, None, keep_lines

        # 곡을 옮김: 옛 소리를 끄고, 남은 초를 알림. 저절로 끝나면 앞 곡의 가사가 그 소리가 끝날 때까지 남아 있음
        write, hushed, line, rate = [48000 * 100], [], p.line, 48000
        p.line = type("L", (), {"key": 0, "line": lambda _s, _d: (3, write[0], 6 * rate, rate), "close": lambda _s: None})()
        k.tap = type("Tap", (), {"key": 0, "read": lambda *a: None, "close": lambda *a: None, "hush": lambda _s, *a: hushed.append(a)})()
        t2, k.session.QUIET_S = [time.monotonic()], 1e9        # 시험 시계가 빨리 가도 마이크가 빠진 것으로 안 봄
        real, lp.time.monotonic = lp.time.monotonic, lambda: t2[0]

        def go(title, pos, sec=0.1, playing=True, length=60.0):
            t2[0] += sec
            write[0] += round(sec * rate)
            W.state = np_.State("a", title, "가수", "", playing, pos, t2[0], length, 1.0, True, True, True, True, moved=t2[0])
            p.poll()
        try:
            p._line_at = -9.0
            p.heard.clear()
            for i in range(20):
                go("다섯째", 20 + i * 0.1)
            wait(lambda: (p.poll(), p.result is not None and p.track.title == "다섯째")[1])
            assert not hushed and abs(p.heard_pos() - 15.9) < 0.2 and not p.heard.waiting
            go("다섯째", 40.0)
            assert len(hushed) == 1 and hushed[0][1] == 3 and abs(hushed[0][2] - write[0]) <= 0.2 * rate and p.heard_pos() == 40.0
            assert k.message() == "6초 뒤에 노래가 나와요" and not k._singing(W.state, t2[0]) and k._ahead(W.state, t2[0]) is None
            for i in range(59):
                go("다섯째", 40.1 + i * 0.1)
            go("다섯째", 46.1, 0.2)
            assert not p.heard.waiting and k.message() == "" and abs(p.heard_pos() - 40.1) < 0.2
            for i in range(130):
                go("다섯째", 46.2 + i * 0.1)
            assert p.track.title == "다섯째" and len(hushed) == 1
            for i in range(20):                              # 저절로 다음 곡으로
                go("여섯째", i * 0.1)
            assert p.ending(W.state) and p.track.title == "다섯째" and abs(p.heard_pos() - 55.1) < 0.4 and len(hushed) == 1 and not p.view.can_seek
            assert k._lines(W.state) and k._ahead(W.state, t2[0]) is None and p._next.title == "여섯째"
            wait(lambda: (p.poll(), p._early is not None)[1])
            assert p.track.title == "다섯째", "다음 곡의 가사는 찾아만 둠"
            for i in range(45):
                go("여섯째", 2 + i * 0.1)
            assert p.track.title == "여섯째" and p.result is not None and p.result.ok and p._early is None and not p.ending(W.state) and p.heard_pos() < 1.0
        finally:
            lp.time.monotonic = real
            p.line = line
            p.heard.clear()
        # 글자 맞추기가 안 되면 길게 늦추지 않음
        assert "StemSplit: Delay 6000" in chains_txt()
        k.letters.state = "error"
        k.poll(W.state)
        assert w.setup.ahead == 0 and "StemSplit: Delay 6000" not in chains_txt() and "StemSplit" in chains_txt()
        W.state = st
        w.tabs.setCurrentIndex(0)
        assert p.watcher.running and p._poll.isActive(), "다른 탭에 가도 계속"
        k.btn.click()
        assert not p.view.flow and not p.stage.lead and p.stage.fill(t0) is None
        assert not p.chk_art.isHidden() and p.stack.currentWidget() is p.stage and not p.btn_vocal.isChecked(), "끄면 고른 대로"
        p.chk_art.setChecked(False)
        assert not k.on and k.isHidden() and w.setup.key == 0 and "StemSplit" not in chains_txt() and FakeMic.open == 0 and not p.watcher.running and w.setup.mr == 0
        assert k.scores.isHidden()
        # 켠 채로 끄면 보컬이 돌아옴, 갑자기 꺼졌어도 다음에 켤 때
        k.btn.click()
        assert "StemSplit" in chains_txt() and FakeMic.open == 1 and k.songs == [] and not k.btn_score.isEnabled()
        w.setup = chains.Setup()                             # 새로 켠 앱처럼
        w.refresh()
        assert w.setup.mr == 0 and "StemSplit" not in chains_txt()
        w.setup.mr = -100.0
        w.apply(quiet=True)
        w.tray.quitting = True
        w.close()
        assert "StemSplit" not in chains_txt() and FakeMic.open == 0
        _gone(w)
    finally:
        lyrics_llm.connect(None)
        stems.stem_exe, stems.model_ready, stems.Download, FAKE.installed, at, karaoke.mics, lp.now_playing.Watcher, lp.ly.Finder = keep
        FAKE.attached.clear()
        FAKE.attached.update(at)


def test_karaoke_trouble():
    """노래방이 중간에 어긋나는 때들: 설정 창 · 백업 되살리기, 모델 받기 취소, 엔진을 뺌, 다음 곡이 안 나옴, 빠진 마이크."""
    from app.core import karaoke, letters, lyrics as ly, now_playing as np_, stems
    from app.ui import common, karaoke_bar as kb, lyrics_page as lp
    keep = stems.stem_exe, stems.model_ready, stems.Download, FAKE.installed, set(FAKE.attached), karaoke.mics, np_.Watcher, ly.Finder, kb.audio_devices.stamp, karaoke.let_out
    have, dls = {False: True, True: True, letters.MODEL: False}, []

    class DL:
        size, got = 100, 0

        def __init__(self, six=False):
            self.cancelled, self.six = False, six
            dls.append(self)

        def run(self):
            return not self.cancelled

    class H:
        state, gpu, ms, error, stats, vocal, sound = "off", "카드", 94.0, "", {}, [], True

        def update(self, want, devices=(), six=False):
            if self.state not in ("slow", "unsupported", "error"):
                self.state = "ready" if want else "off"

        def running(self):
            return self.state == "ready"

        def live(self, device=""):
            return []

        def playing(self, device=""):
            return self.running() and self.sound

        def retry(self):
            self.state = "off"
        stop = retry

    class FakeWatcher(np_.Watcher):
        def start(self):
            self._stop = True

        def stop(self, wait=0.0):
            self._stop = None

    class FakeFinder(ly.Finder):
        def resolve(self, track, force=False, alive=None):
            return ly.Result(False, [], "", "")

    class Mic:
        def __init__(self, name):
            pass

        def take(self):
            return None

        def close(self):
            pass
    tap = type("Tap", (), {"read": lambda *a: None, "close": lambda *a: None, "hush": lambda *a: True})
    try:
        stems.stem_exe, stems.model_ready, stems.Download = lambda: Path("x"), lambda six=False: have[six], DL
        lp.now_playing.Watcher, lp.ly.Finder, karaoke.mics, karaoke.let_out = FakeWatcher, FakeFinder, lambda: ["책상 마이크"], lambda sec: None
        FAKE.installed = True
        FAKE.attached.clear()
        FAKE.attached.add(SMSL.id)
        chains.save(chains.Setup(), engine_ctl.EngineInfo(True, "", str(CFG), 1))
        w = pw.ProcessorWindow()
        _sync(w)
        later, bg = [], w._run_bg
        w._run_bg = lambda fn, done: later.append((fn, done)) if getattr(fn, "__self__", None) in dls else bg(fn, done)
        w.show()
        w.tabs.setCurrentIndex(w._lyrics_tab)
        p, k = w.lyrics, w.lyrics.kara
        p._poll.stop()
        w.stems.helper = h = H()
        k.tap = tap()
        p.line = type("L", (), {"key": 0, "line": lambda *a: None, "close": lambda *a: None})()
        k.letters = letters.Letters(tap, lambda: type("E", (), {"ms": 0.0, "close": lambda _s: None})(), letters.Store(CFG / "letters2"))
        k.session = k.line.session = karaoke.Session(tap, Mic)
        w.engine_outdated = lambda: False

        # 글자 맞추기 모델을 받는 중에 껐다 켬: 다시 받음
        k.set_on(True)
        assert k.on and len(dls) == 1 and k._dl is dls[0]
        k.set_on(False)
        assert dls[0].cancelled
        k.set_on(True)
        later.pop(0)[1](False, None)                         # 앞의 것이 이제야 그만둠
        assert len(dls) == 2 and k._dl is dls[1] and not dls[1].cancelled
        have[letters.MODEL] = True
        later.pop(0)[1](True, None)
        assert k.letters.running and "StemSplit: Delay 6000" in chains_txt()

        # 설정 창을 닫음 · 백업 되살리기: 다시 읽어도 노래방은 그대로
        k.step_key(2)
        w.refresh()
        assert k.on and w.setup.mr and (w.setup.key, w.setup.ahead) == (2, 6000)
        assert "StemSplit: Delay 6000" in chains_txt() and "+-1*VOCL" in chains_txt() and "KeyShift: Semitones 2" in chains_txt()
        k.set_on(False)
        w.refresh()
        assert not w.setup.mr and not w.setup.key and not w.setup.ahead and "StemSplit" not in chains_txt()

        # 그래픽 카드가 안 되면 글자 맞추기 모델은 그만 받음
        have[letters.MODEL] = False
        k.set_on(True)
        h.state, now = "slow", time.monotonic()
        k.poll(None, now)
        assert dls[-1].cancelled
        n = len(dls)
        later.pop(0)[1](False, None)
        assert len(dls) == n and k._dl is None and "보컬을 뺄 수 없어요" in k.message()
        k.set_on(False)
        have[letters.MODEL], h.state = True, "off"

        # 분리 모델 받기를 취소하면 꺼짐 (못 받은 것이면 까닭을 보여 주고 그대로)
        have[False] = False
        k.set_on(True)
        assert k.on and w.stems.download is dls[-1]
        k.poll(None, now + 2)
        assert k.on
        later.pop(0)[1](False, None)
        k.poll(None, now + 4)
        assert not k.on and not k.btn.isChecked() and "모델" in common.last_toast
        k.set_on(True)
        later.pop(0)[1](None, OSError("인터넷"))
        k.poll(None, now + 6)
        assert k.on and "인터넷" in k.message()
        k.set_on(False)
        have[False] = True

        # 켜 둔 채 엔진을 뺌
        k.set_on(True)
        info, w.info = w.info, engine_ctl.EngineInfo(False, "", "", 1)
        k.poll(None, now + 8)
        assert not k.on
        w.info = info

        # 안 연결한 장치로 듣는 중이면 그렇게 알림
        k.set_on(True)
        k._mic_picked()
        s = np_.State("a", "곡", "가수", "", True, 5.0, now, 60.0, 1.0, True, True, True, True)
        W, W.state = p.watcher, s
        h.sound = False
        assert "연결" not in k.message() and "인터넷" not in k.message()
        dev = next(d for d in w.devices if d.id == SMSL.id)
        dev.default, other = False, next(d for d in w.devices if d.id == DEV.id)
        other.default = True
        assert "연결" in k.message() and other.label in k.message(), (k.message(), h.state, k.on)
        dev.default, other.default, h.sound = True, False, True

        # 바로 결과 → 닫음 → 다음 곡이 없어서 같은 곡을 이어 부름: 끝나면 점수가 또 나옴 (멈춘 채로 안 남음)
        good = karaoke.Score(90, 90, 90, 95)

        def play(title, pos, playing, at, **kw):
            W.state = np_.State("a", title, "가수", "", playing, pos, at, 60.0, 1.0, True, True, kw.get("next", False), True)
            k.poll(W.state, at)
        k.mic_cb.setCurrentIndex(1)
        k._mic_picked()
        k.session.result = lambda a, b, ends=False: good
        k.rounds, now = karaoke.Rounds(), time.monotonic()
        k.session.live = good
        play("곡", 5.0, True, now)
        k.finish_now()
        assert k._wait == "next" and k.result.isVisible()
        play("곡", 5.0, False, now + 0.5)
        assert "이어서" in k.result.btn_close.text(), "'다음'이 없는 앱 (유튜브 영상 하나)"
        W._todo = []
        k.result.btn_close.click()
        assert W._todo == ["play"] and not k._wait
        W._todo = []
        k.session.live = good
        play("곡", 5.0, True, now + 5)
        k.rounds.played = 50.0
        play("곡", 55.0, True, now + 6)
        play("곡", 55.1, True, now + 6.1)
        assert W.hold == W.state.id
        W.held, W.hold = W.hold, ""
        play("곡", 59.6, False, now + 11)
        play("곡", 59.6, False, now + 20)
        assert k.result.isVisible() and k._wait == "next"

        # 다음 곡을 눌렀는데 안 나옴 → 한참 뒤에 고른 멈춘 곡은 안 건드림
        play("곡", 59.6, False, now + 21, next=True)
        W._todo = []
        k.result.btn_close.click()
        assert W._todo == ["next"]
        W._todo = []
        at = time.monotonic()
        play("곡", 59.6, False, at + 5)
        play("나중", 0.0, False, at + 60)
        assert not W._todo
        play("나중", 0.0, False, at + 62)
        assert not W._todo

        # 빠진 마이크: 장치가 바뀌면 바로, 아니면 가끔 다시 엶
        tries, k.session.reopen = [], lambda: tries.append(1) or False
        k.session.lost, stamp = True, ["가"]
        kb.audio_devices.stamp = lambda: tuple(stamp)
        for d, n in ((70, 1), (71.1, 1), (73, 1)):
            k.poll(W.state, at + d)
            assert len(tries) == n
        stamp.append("나")
        k.poll(W.state, at + 75)
        k.poll(W.state, at + 77)
        assert len(tries) == 2
        k.poll(W.state, at + 75 + kb.MIC_AGAIN_S + 1)
        assert len(tries) == 3
        k.session.lost = False
        k.poll(W.state, at + 200)
        assert len(tries) == 3
        w.close()
    finally:
        (stems.stem_exe, stems.model_ready, stems.Download, FAKE.installed, attached, karaoke.mics, np_.Watcher, ly.Finder, kb.audio_devices.stamp, karaoke.let_out) = keep
        FAKE.attached.clear()
        FAKE.attached.update(attached)


def test_last_device():
    """앱을 다시 켜면 지난번에 골라 둔 장치가 보임 ('모든 장치'를 골랐으면 그대로, 장치 줄이 없어졌으면 '모든 장치')."""
    from app.core import ui_prefs
    pk = lambda: chains.Block.new("peq", filters=[chains.new_filter(fc=500, gain=3)])   # noqa: E731
    w = _fresh([pk()], [pk()])

    def pick(dev):
        w.chain_cb.setCurrentIndex(w._cb_index(w._chain_index(dev)))

    def again():
        ui_prefs._cache = None                                      # 파일에서 다시 읽게
        w2 = pw.ProcessorWindow()
        w2._meter_reader.read = lambda _g: None
        _sync(w2)
        dev = w2._chain().device
        w2.refresh()                                                # 켜 둔 동안 다시 읽어도 안 바뀜
        assert w2._chain().device == dev
        return dev
    pick(SMSL.id)
    assert again() == SMSL.id
    pick("")
    assert again() == ""
    ui_prefs.put("last_device", "{없는-장치}")
    assert again() == ""


def test_phone_remote():
    """폰 리모컨: 처음엔 꺼짐, 켜면 서버가 뜨고 지금 듣는 장치의 모드를 바꿈. 보정값 보내기 창은 그 서버를 같이 씀."""
    from app.core import remote as rm
    from app.ui.phone_dialog import PhoneDialog
    from app.ui.phone_remote import PhoneRemote
    a, b = chains.Mode("헤드폰"), chains.Mode("끄기")
    w = _fresh()
    r = w.phone_remote
    lw = w.lyrics.watcher
    real = rm.start, lw.start, lw.stop
    ran = []
    lw.start, lw.stop = lambda: ran.append(1), lambda *_a: ran.append(0)
    rm.start = lambda x, **_k: real[0](x, host="127.0.0.1", port=0, discovery=False)
    try:
        assert r.remote._watch is lw, "가사 탭과 같은 재생 정보 (한 곡 반복이 서로 같게)"
        p = sdlg.EnginePanel(w)
        assert not p.chk_remote.isChecked() and not r.running and rm.link() is None and not rm.enabled()
        p.chk_remote.setChecked(True)
        assert r.running and rm.enabled() and rm.link().running and p.remote_lb.isHidden()
        assert sdlg.EnginePanel(w).chk_remote.isChecked()
        c = w.setup.chains[0]
        c.modes, c.mode = [a, b], a.id
        r.tick()
        assert r.remote._modes["list"] == [], "폰이 안 보고 있으면 아무것도 안 함"
        assert not ran
        r.remote.state()
        r.tick()
        r.tick()
        assert ran == [1], "폰이 보는 동안 한 번만 켬"
        assert [m["name"] for m in r.remote._modes["list"]] == ["헤드폰", "끄기"] and r.remote._modes["on"] == a.id
        assert r.remote._modes["where"] == "모든 장치"
        r.remote.do({"do": "mode", "value": b.id})
        w._measuring = True
        r.tick()
        assert c.mode == a.id, "재는 중에는 안 바꿈"
        w._measuring = False
        r.tick()
        assert c.mode == b.id and r.remote._modes["on"] == b.id
        # 보내기 창: 떠 있는 서버를 같이 쓰고, 닫아도 리모컨은 그대로
        link = rm.link()
        fake = type("L", (), {"remote": r.remote, "unshare": lambda s: setattr(s, "left", 1), "stop": lambda s: setattr(s, "left", 2)})()
        PhoneDialog._leave(fake)
        assert fake.left == 1
        fake.remote = None
        PhoneDialog._leave(fake)
        assert fake.left == 2 and rm.link() is link and link.running
        r.remote._seen = 0.0
        r.tick()
        assert ran == [1, 0], "폰이 화면을 닫으면 그만 봄"
        r.remote.state()
        r.tick()
        lw.loop = "곡"
        p.chk_remote.setChecked(False)
        assert ran == [1, 0, 1], "우리가 반복하는 곡이 있으면 계속 봄"
        lw.loop = ""
        assert not r.running and rm.link() is None and not rm.enabled()
        # 켜 둔 채 다시 시작하면 저절로, 못 켜면 이유를 보여 주고 꺼짐
        ui_prefs.put(rm.PREF, True)
        r2 = PhoneRemote(w)
        r2.restore()
        assert r2.running
        r2.shutdown()

        def fail(*_a, **_k):
            raise OSError("포트")
        rm.start = fail
        p.chk_remote.setChecked(True)
        assert not p.chk_remote.isChecked() and "포트" in p.remote_lb.text() and not rm.enabled()
    finally:
        rm.stop()
        rm.start, lw.start, lw.stop = real
        ui_prefs.put(rm.PREF, False)
        _gone(w)


def test_vst_files():
    """플러그인이 쓰는 폴더를 재생할 때 못 읽음: 블록에 글과 버튼 · 편집 창을 닫으면 한 번 물어봄 · 허용하면 다시 적용."""
    import base64
    from app.core import vst_files as V
    w = _fresh()
    chunk = base64.b64encode(b"state").decode()
    bad, allowed, asked, answer = [r"C:\me\Documents\profile-1"], [], [], [QMessageBox.StandardButton.No]
    keep = V.unreadable, V.allow, pw.QMessageBox.question, w.apply, pw.toast
    applied = []
    V.unreadable = lambda c, _plugin="": list(bad) if c == chunk else []
    V.allow = lambda files: (allowed.append(list(files)), bad.clear(), [])[2]
    pw.QMessageBox.question = staticmethod(lambda *a, **k: (asked.append(a[2]), answer[0])[1]
                                           if a[1] == "플러그인 파일을 읽을 수 없어요" else QMessageBox.StandardButton.No)   # 다른 창의 질문은 안 셈
    pw.ui_prefs.put("vst_files_skip", [])

    def wait():
        for _ in range(100):
            app.processEvents()
            if not w._vst_scan and w.ed_vst_allow.isEnabled():
                break
            time.sleep(0.02)
    try:
        b = w.add_block("vst", name="MIMO", path=r"C:\p\M.vst3", kind="VST3", layout=0, chunk="")
        wait()
        assert w.ed_vst_files.isHidden() and w.ed_vst_allow.isHidden() and not asked
        w.editor_finished(b, f"name\tMIMO\nstate\t{chunk}\n")
        wait()
        assert len(asked) == 1 and "profile-1" in asked[0] and not allowed, asked
        assert "profile-1" in w.ed_vst_files.text() and not w.ed_vst_allow.isHidden()      # '아니요' 여도 블록에는 남음
        w.editor_finished(b, f"name\tMIMO\nstate\t{chunk}\n")
        wait()
        assert len(asked) == 1, "같은 폴더는 다시 안 물어봄"
        w.apply = lambda *a, **k: applied.append(1)
        w.ed_vst_allow.click()
        wait()
        assert allowed == [[r"C:\me\Documents\profile-1"]] and applied and w.ed_vst_files.isHidden() and w.ed_vst_allow.isHidden()
        # 물어볼 때 '예' → 바로 허용
        bad.append(r"C:\me\Documents\profile-2")
        answer[0] = QMessageBox.StandardButton.Yes
        w.editor_finished(b, f"name\tMIMO\nstate\t{chunk}\n")
        wait()
        for _ in range(20):
            app.processEvents()
            time.sleep(0.02)
        assert len(asked) == 2 and allowed[-1] == [r"C:\me\Documents\profile-2"] and w.ed_vst_files.isHidden()
        # 그룹 안의 플러그인에도 글과 버튼
        bad.append(r"C:\me\Documents\profile-3")
        w._vst_files.clear()
        g = w.add_block("group")
        g.children.append(chains.Block.new("vst", name="in", path=r"C:\p\M.vst3", kind="VST3", layout=0, chunk=chunk))
        w._show_detail()
        wait()
        from PySide6.QtWidgets import QLabel, QPushButton
        box = w.editors["group"]
        assert any("profile-3" in x.text() for x in box.findChildren(QLabel))
        assert any(x.text() == "읽을 수 있게 하기" for x in box.findChildren(QPushButton))
    finally:
        V.unreadable, V.allow, pw.QMessageBox.question, _a, pw.toast = keep
        w.__dict__.pop("apply", None)


def test_vst_silence_notice():
    """VST 를 거치며 소리가 사라지면 한 줄 · 바이패스 버튼 · 닫으면 VST 가 바뀔 때까지 다시 안 뜸 · 소리가 나면 저절로 없어짐."""
    w = _fresh()
    dead = engine_ctl.MeterLevels(2, 48000, [0.3, 0.3], [0.0, 0.0], 0, 5)
    live = engine_ctl.MeterLevels(2, 48000, [0.3, 0.3], [0.2, 0.2], 0, 5)
    now, lv = [100.0], [dead]
    w._meter_reader.read = lambda _g: lv[0]
    w._run_bg = lambda _fn, _done: None
    keep, pw.time.monotonic = pw.time.monotonic, lambda: now[0]

    def play(x, sec):
        lv[0] = x
        for _ in range(int(sec * 10)):
            now[0] += 0.1
            w._tick_meter()
    try:
        play(dead, 5)
        assert w.gone.isHidden(), "VST 가 없으면 안 알림"
        b = w.add_block("vst", name="Silent", path=r"C:\p\S.vst3", kind="VST3", layout=0, chunk="")
        play(live, 1)
        play(dead, 2)
        assert w.gone.isHidden(), "3초는 지켜봄"
        play(dead, 2)
        assert not w.gone.isHidden() and "Silent" in w.gone_lb.text()
        play(live, 0.2)
        assert w.gone.isHidden()
        play(dead, 4)
        w._gone_dismiss()
        play(dead, 4)
        assert w.gone.isHidden(), "닫으면 그대로"
        b.params["name"] = "Other"
        play(dead, 1)
        assert not w.gone.isHidden()
        w.setup.mr = 0.5                                        # 노래방: 소리가 몇 초 늦게 나옴
        play(live, 0.2)
        play(dead, 8)
        assert w.gone.isHidden()
        w.setup.mr = 0.0
        play(dead, 1)
        w.btn_gone.click()
        assert w.setup.vst_bypass
        play(dead, 4)
        assert w.gone.isHidden(), "바이패스 중에는 안 알림"
    finally:
        pw.time.monotonic = keep


def test_phone_setup_dialog():
    """폰 설정은 설정 창에 있음. 기기가 여러 대면 고르고, 창을 닫았다 열어도 하던 설정을 이어서 보여 줌."""
    import threading
    from app.core import adb as A
    from app.ui import phone_setup as ps
    w = _fresh()
    p = sdlg.EnginePanel(w)
    assert not p.btn_phone_setup.isHidden() and w.quick.btn_phone.text() == "폰으로 보정값 보내기"
    keep = A.find_adb, A.devices, A.setup, ps.QInputDialog.getItem
    go, used, pick = threading.Event(), [], [True]
    A.find_adb = lambda: Path("adb")
    A.devices = lambda _e: [A.Device("AAA", "device", "태블릿"), A.Device("BBB", "device", "폰")]

    def setup(_e, serial, _say):
        used.append(serial)
        go.wait(5)
        return True, "다 됐어요"
    A.setup = setup
    ps.QInputDialog.getItem = lambda _p, _t, _l, names, *_a: (names[1], pick[0])
    try:
        d = ps.PhoneSetupDialog(w)
        pick[0] = False                                             # 고르기 취소 → 아무것도 안 함
        d.btn_setup.click()
        assert not used and d.btn_setup.isEnabled()
        pick[0] = True
        d.btn_setup.click()
        d.close()
        d = ps.PhoneSetupDialog(w)
        assert used == ["BBB"] and not d.btn_setup.isEnabled(), "두 번 겹쳐 돌지 않음"
        go.set()
        for _ in range(100):
            if d.btn_setup.isEnabled():
                break
            app.processEvents()
            time.sleep(0.02)
        assert "다 됐어요" in d.grant_lb.text() and ps.PhoneSetupDialog.running is None
    finally:
        A.find_adb, A.devices, A.setup, ps.QInputDialog.getItem = keep


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
            print("  ok", name)
    from app.ui import main_gc
    main_gc.shutdown(app)
    print(f"{n} passed")
