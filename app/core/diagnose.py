"""진단: 한 번에 점검 + 문제 보고서 (화면을 모름).

run(facts, probe) → [Check]. facts 는 화면 스레드에서 모은 앱 상태(그냥 값들), probe 는 PC 를 들여다보는 함수들(시험에서 바꿔 끼움).
보고서는 글 파일 몇 개를 zip 하나로. API 키 · 폰 연결 암호 · 사용자 이름 · PC 이름은 뺌. 어디로도 보내지 않음."""
from __future__ import annotations

import io
import json
import os
import platform
import re
import sys
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import engine_ctl, paths, ui_prefs, vst_files

OK, WARN, BAD, SKIP = "ok", "warn", "bad", "skip"
QUIET = 1e-4                    # 이보다 작으면 (-80 dB) 소리가 없는 것으로
LISTEN_S = 1.2                  # 소리를 지켜보는 시간
LATE_RELOAD_S = 20.0            # 설정을 바꾼 지 이만큼 지났는데 엔진이 안 읽었으면 이상 (무거운 VST 는 몇 초 걸림)
MARKS = {OK: "정상", WARN: "주의", BAD: "문제", SKIP: "건너뜀"}


@dataclass
class Check:
    title: str
    state: str
    text: str
    how: str = ""               # 해결 방법 한 줄
    fix: str = ""               # 화면이 할 수 있는 일: install · repair · update · restart · connect · enable · cpu_floor · sound · ai · stems
    arg: str = ""               # connect: 장치 id

    def line(self) -> str:
        return f"[{MARKS[self.state]}] {self.title}: {self.text}" + (f"\n        → {self.how}" if self.how else "")


@dataclass
class Facts:
    """앱이 지금 들고 있는 것."""
    enabled: bool = True
    vsts: list = field(default_factory=list)        # 지금 걸린 VST 이름들
    chains: list = field(default_factory=list)      # [(장치 id, 이름, 블록 수)] — id "" = 모든 장치
    stems: dict = field(default_factory=dict)       # {} = 안 씀. why · state · gpu · ms · error · late · missed · delay
    playing: bool | None = None                     # 재생 앱이 알려 준 것 (None = 모름)
    media_error: str = ""                           # 재생 정보를 못 읽은 까닭
    lyrics: bool = False                            # 가사 탭을 써 본 적이 있는지
    wallpaper: str = ""                             # "" = 안 씀 · "engine" = 월페이퍼 엔진이 필요한 것 · "missing" = 파일이 없어짐
    wallpaper_dir: str = ""
    ai: str = ""                                    # 고른 AI 이름 ("" = 연결 안 함)


class Probe:
    """PC 상태 읽기. 모두 읽기만 함."""

    def devices(self):
        return engine_ctl.list_devices()

    def available(self) -> bool:
        return engine_ctl.available()

    def outdated(self) -> bool:
        return engine_ctl.engine_outdated()

    def dll_there(self) -> bool:
        p = engine_ctl.installed_dll()
        return p is not None and p.is_file()

    def effects_off(self, guid: str) -> bool:
        """Windows 소리 설정에서 '오디오 향상'을 껐는지 (끄면 엔진이 아예 안 불림)."""
        if os.name != "nt":
            return False
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
                                                           rf"\{guid}\FxProperties") as k:
                return winreg.QueryValueEx(k, "{1da5d803-d492-4edd-8c23-e0c0ffee7f0e},5")[0] == 1
        except OSError:
            return False

    def status(self, info):
        return engine_ctl.read_status(info)

    def status_time(self, info, guid: str) -> float:
        return _mtime(engine_ctl.status_dir(info) / f"{guid.strip('{}').lower()}_post-mix.txt")

    def load(self, guid: str, info):
        return engine_ctl.read_load(guid, info=info, keep_stale=True)

    def plugin_crashes(self, info) -> list[str]:
        """엔진이 남긴 VST 가 터진 기록 (줄마다: 시각 · 플러그인 · 예외 코드 · 터진 모듈 · 덤프 · 프로세스)."""
        return [x for x in _read(engine_ctl.status_dir(info) / "crash" / "crash.log", 30_000).splitlines() if x.strip()]

    def listen(self, devices, seconds: float = LISTEN_S) -> dict[str, dict]:
        """장치마다 {"peak": Windows 가 본 크기, "engine": 엔진에 들어온 크기(None = 엔진이 안 돎), "out", "clips"}."""
        from . import volume
        got = {d.id: {"peak": 0.0, "engine": None, "out": 0.0, "clips": 0} for d in devices}
        readers = {d.id: engine_ctl.MeterReader() for d in devices if d.attached}
        end, n = time.monotonic() + seconds, 0
        try:
            while time.monotonic() < end:
                for gid, r in readers.items():
                    lv, g = r.read(gid), got[gid]
                    if lv is not None:
                        g["engine"] = max(g["engine"] or 0.0, *lv.inp)
                        g["out"] = max(g["out"], *lv.out)
                        g["clips"] = lv.clips
                if n % 4 == 0:
                    for d in devices:
                        if d.kind != "asio":
                            got[d.id]["peak"] = max(got[d.id]["peak"], volume.device_peak(d.id) or 0.0)
                n += 1
                time.sleep(0.05)
        finally:
            for r in readers.values():
                r.close()
        return got

    def lyrics_servers(self) -> dict[str, str]:
        """가사 서버마다 '' = 됨, 아니면 까닭. (이 앱이 가사를 찾을 때 쓰는 그 서버들 · 고정된 낱말로)"""
        from . import lyrics_sources as ls
        out = {}
        for src in (ls.Alsong(), ls.Lrclib()):
            try:
                src.search(ls.Query("love", ""), 6.0)
                out[src.label] = ""
            except Exception as e:  # noqa: BLE001
                out[src.label] = str(e) or type(e).__name__
        return out

    def ai(self) -> str:
        """'' = 됨. 모델 목록만 받아 봄 (요금 없음)."""
        from . import llm
        try:
            llm.list_models(llm.prefs()["provider"])
            return ""
        except Exception as e:  # noqa: BLE001
            return str(e) or type(e).__name__

    def wallpaper_engine(self, folder: str) -> str:
        """running · stopped · none"""
        from . import wallpapers, we_window
        d = wallpapers.normalize_engine_dir(folder) or wallpapers.find_engine()
        if d is None:
            return "none"
        return "running" if we_window.running_exe(d) else "stopped"


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


# ---------------- 점검 항목 ----------------
def check_engine(p: Probe, info) -> Check:
    t = "엔진"
    if not p.available():
        return Check(t, BAD, "프로그램 폴더에 엔진 파일이 없어요.", "프로그램을 다시 받아서 압축을 새로 풀어 주세요.")
    if not info.installed:
        return Check(t, BAD, "엔진이 설치되지 않아서 EQ 가 안 걸려요.", "'엔진 설치'를 누르고 장치를 연결하세요.", "install")
    if not p.dll_there():
        return Check(t, BAD, "설치된 엔진 파일이 없어졌어요 (백신이 지웠을 수 있어요).", "'엔진 복구'를 누르면 다시 설치해요.", "repair")
    if info.protected_dg != 1:
        return Check(t, BAD, "Windows 가 엔진을 막는 상태로 돌아갔어요 (Equalizer APO 를 지우거나 Windows 를 크게 업데이트하면 생겨요).",
                     "지금은 EQ 가 걸리더라도 PC 를 다시 켜면 안 걸려요. '엔진 복구'를 누르세요.", "repair")
    if p.outdated():
        return Check(t, WARN, "설치된 엔진이 예전 버전이에요.", "새 기능이 안 될 수 있으니 업데이트하세요.", "update")
    return Check(t, OK, "설치됨 · 최신이에요.")


def check_devices(f: Facts, p: Probe, devs) -> Check:
    t = "장치 연결"
    att = [d for d in devs if d.attached]
    used = {c[0].lower() for c in f.chains if c[0] and c[2]}
    lost = [d for d in devs if not d.attached and (d.backup or d.id.lower() in used) and d.kind != "asio"]
    for d in att:
        if d.kind == "asio" and not d.present:
            return Check(t, WARN, f"{d.label}: 원래 ASIO 드라이버가 없어졌어요.", "장치 메뉴에서 '연결 해제'로 치우거나 드라이버를 다시 설치하세요.")
        if d.kind != "asio" and p.effects_off(d.id):
            return Check(t, BAD, f"{d.label}: Windows 소리 설정에서 '오디오 향상'이 꺼져 있어서 엔진이 안 돌아요.",
                         "소리 설정 → 이 장치 → '오디오 향상'을 '장치 기본 효과'로 바꾸세요.", "sound")
    if lost:
        d = next((x for x in lost if x.default), lost[0])
        if "equalizerapo" in d.slots.values():
            return Check(t, BAD if d.default or not att else WARN, f"{d.label}: Equalizer APO 가 이 장치를 가져갔어요. 한 장치에는 하나만 걸려요.",
                         "딸깍EQ 로 듣는다면 다시 연결하고, Equalizer APO 의 장치 설정(Device Selector)에서는 이 장치를 빼 주세요.", "connect", d.id)
        return Check(t, BAD if d.default or not att else WARN, f"{d.label}: 연결이 풀렸어요 (Windows 업데이트나 드라이버 재설치 뒤에 생겨요).",
                     "다시 연결하면 쓰던 블록이 그대로 걸려요.", "connect", d.id)
    main = next((d for d in devs if d.default), None)
    if not att:
        return Check(t, BAD, "엔진을 연결한 장치가 없어요.", "소리를 듣는 장치에 연결하세요.", "connect" if main else "", main.id if main else "")
    if main is not None and not main.attached and main.kind != "asio":
        return Check(t, WARN, f"기본 출력 장치({main.label})에는 엔진이 연결되지 않았어요.", "이 장치로 듣는다면 연결하세요.", "connect", main.id)
    return Check(t, OK, "연결됨 · " + ", ".join(d.label for d in att))


def missing_files(folder: Path) -> list[str]:
    """지금 설정이 부르는데 없는 파일들."""
    out = []
    try:
        lines = (folder / engine_ctl.CHAINS_FILE).read_text("utf-8", "replace").splitlines()
    except OSError:
        return out
    for ln in lines:
        ref = engine_ctl.file_refs(ln)
        if ref is None:
            continue
        name = ref[1].strip().strip('"')
        path = Path(name)
        if name and not (path if path.is_absolute() else folder / path).exists() and name not in out:
            out.append(name)
    return out


def check_config(f: Facts, p: Probe, devs, info, sound: dict) -> Check:
    t = "설정 적용"
    if not f.enabled:
        return Check(t, WARN, "전역 EQ 가 꺼져 있어서 원음이 나와요.", "왼쪽 위 전원 버튼으로 켜세요.", "enable")
    folder = engine_ctl.config_path(info).parent
    gone = missing_files(folder)
    if gone:
        return Check(t, BAD, "설정이 부르는 파일이 없어요: " + ", ".join(Path(x).name for x in gone[:3]) + (" …" if len(gone) > 3 else ""),
                     "파일을 되돌려 놓거나 그 블록에서 다시 고르세요.")
    att = {d.id.lower(): d for d in devs if d.attached}
    sts = [s for s in p.status(info) if s.stage == "post-mix" and s.guid.lower() in att]
    errs = [(lv, where, msg) for s in sts for lv, where, msg in s.messages if lv in ("error", "warning")]
    if errs:
        bad = [e for e in errs if e[0] == "error"]
        _lv, where, msg = (bad or errs)[0]
        more = f" (모두 {len(errs)}개)" if len(errs) > 1 else ""
        return Check(t, BAD if bad else WARN, f"엔진이 읽지 못한 줄이 있어요 — {Path(where).name}: {msg}{more}",
                     "그 블록을 다시 저장하거나 잠깐 꺼 보세요. 계속되면 문제 보고서를 보내 주세요.")
    wrote = _mtime(folder / engine_ctl.CHAINS_FILE)
    for s in sts:
        d = att[s.guid.lower()]
        if (sound.get(d.id, {}).get("engine") or 0) > QUIET and p.status_time(info, s.guid) < wrote - 1 and time.time() - wrote > LATE_RELOAD_S:
            return Check(t, BAD, f"{d.label}: 소리는 나는데 엔진이 바꾼 설정을 안 읽었어요.", "Windows 오디오를 다시 시작하세요 (소리가 1~2초 끊겨요).", "restart")
    if not sts:
        return Check(t, SKIP, "아직 엔진이 설정을 읽은 적이 없어요.", "음악을 틀고 다시 점검하세요.")
    s = max(sts, key=lambda x: x.loaded)
    return Check(t, OK, f"오류 없이 읽었어요 · {s.sample_rate / 1000:g} kHz · {s.channels}채널 · {s.loaded[-8:]}")


def check_sound(f: Facts, devs, sound: dict) -> Check:
    t = "소리 길"
    by = {d.id: d for d in devs}
    through = [by[g] for g, s in sound.items() if by[g].attached and (s["engine"] or 0) > QUIET]
    around = [by[g] for g, s in sound.items() if by[g].attached and s["peak"] > QUIET and not (s["engine"] or 0) > QUIET]
    other = [by[g] for g, s in sound.items() if not by[g].attached and s["peak"] > QUIET]
    gone = [d for d in through if sound[d.id]["engine"] > vst_files.Vanishing.LOUD and sound[d.id]["out"] < vst_files.Vanishing.GONE]
    if gone and f.vsts:
        return Check(t, BAD, f"{gone[0].label}: 들어온 소리가 엔진에서 사라지고 있어요 (VST: {', '.join(f.vsts[:3])}).",
                     "'VST/DSP 바이패스'를 켜서 소리가 나면 VST 때문이에요. 인증이 끝났는지, 쓰는 파일이 그대로 있는지 편집 창에서 보세요.")
    if gone:
        return Check(t, WARN, f"{gone[0].label}: 들어온 소리가 엔진에서 사라지고 있어요.",
                     "방금 재생을 시작했으면 몇 초 뒤 다시 점검하세요. 계속되면 블록을 하나씩 꺼 보세요.")
    if through:
        return Check(t, OK, f"소리가 엔진을 거쳐 나가고 있어요 · {through[0].label}")
    if around:
        return Check(t, BAD, f"{around[0].label}: 소리는 나는데 엔진을 안 거쳐요.",
                     "재생 프로그램의 '독점 모드'를 끄고, 그래도 안 되면 Windows 오디오를 다시 시작하세요.", "restart")
    if other:
        d = other[0]
        return Check(t, WARN, f"소리가 엔진을 연결하지 않은 장치로 나가고 있어요 · {d.label}", "이 장치에 연결하거나 출력 장치를 바꾸세요.", "connect", d.id)
    if f.playing:
        return Check(t, WARN, "재생 중인데 Windows 에는 소리가 안 보여요.",
                     "ASIO 나 독점 모드로 재생하면 엔진을 안 거쳐요. ASIO 는 장치 메뉴에서 연결한 뒤 이름 끝에 "
                     f"'{engine_ctl.ASIO_SUFFIX.strip()}' 가 붙은 것을 고르세요.")
    return Check(t, SKIP, "지금 소리가 안 나서 확인하지 못했어요.", "음악을 틀고 다시 점검하세요.")


def check_level(devs, sound: dict) -> Check:
    t = "크기"
    live = [(d, sound[d.id]) for d in devs if d.attached and (sound.get(d.id, {}).get("engine") or 0) > QUIET]
    if not live:
        return Check(t, SKIP, "지금 소리가 안 나서 확인하지 못했어요.")
    how = "프리앰프를 낮추거나 왼쪽 띠의 '자동' · '리미터'를 켜세요."
    for d, s in live:
        if s["out"] > 1.0:
            import math
            return Check(t, WARN, f"{d.label}: 방금 0 dB 를 {20 * math.log10(s['out']):.1f} dB 넘었어요. 큰 소리가 깨질 수 있어요.", how)
        if s["clips"]:
            return Check(t, WARN, f"{d.label}: 소리를 내기 시작한 뒤 0 dB 를 {s['clips']}번 넘었어요.", how)
    return Check(t, OK, "0 dB 를 넘지 않아요.")


def check_load(p: Probe, devs, info) -> Check:
    t = "성능"
    rows = [(d, ld) for d in devs if d.attached for ld in [p.load(d.id, info)] if ld is not None]
    if not rows:
        return Check(t, SKIP, "아직 잰 기록이 없어요.")
    d, ld = max(rows, key=lambda x: (not x[1].stale, x[1].over, x[1].total_over, x[1].avg_pct))
    when = "마지막 재생 때 " if ld.stale else ""
    floor = bool(ui_prefs.get("cpu_floor", False))
    how = "무거운 VST 나 긴 컨볼루션을 줄여 보세요." if floor else "'재생 중 CPU 깨워 두기'를 켜 보세요. 그래도 끊기면 무거운 VST 를 줄이세요."
    fix = "" if floor else "cpu_floor"
    if ld.total_over:
        return Check(t, WARN, f"{when}계산이 늦어서 소리가 {ld.total_over}번 끊겼을 수 있어요 · 평균 {ld.avg_pct:.0f}%", how, fix)
    if ld.level == "busy":
        return Check(t, WARN, f"{when}여유가 적어요 · 평균 {ld.avg_pct:.0f}% · 가장 높을 때 {ld.max_pct:.0f}%", how, fix)
    return Check(t, OK, f"{when}끊김 없음 · 평균 {ld.avg_pct:.0f}% · 가장 높을 때 {ld.max_pct:.0f}%")


CRASH_DAYS = 7
CRASH_KINDS = {"0xC0000005": "메모리 오류", "0xC00000FD": "스택 넘침", "0xE06D7363": "처리 못 한 오류"}


def check_plugins(p: Probe, info) -> Check:
    """엔진이 막아 낸 VST 고장 (플러그인만 빠지고 소리는 계속 남)."""
    t = "VST"
    since = time.strftime("%Y-%m-%d", time.localtime(time.time() - CRASH_DAYS * 86400))
    rows = [x.split("\t") for x in p.plugin_crashes(info)]
    rows = [r for r in rows if len(r) >= 3 and r[0][:10] >= since]
    if not rows:
        return Check(t, OK, "최근에 터진 VST 가 없어요.")
    names = list(dict.fromkeys(r[1] for r in rows))
    last = rows[-1]
    kind = CRASH_KINDS.get(last[2].upper().replace("0X", "0x"), last[2])
    return Check(t, WARN, f"최근 {CRASH_DAYS}일에 VST 가 {len(rows)}번 멈춰서 빠졌어요: {', '.join(names[:3])}"
                          + (f" 외 {len(names) - 3}개" if len(names) > 3 else "") + f" (마지막 {last[0]}, {kind})",
                 "소리는 그 VST 만 빼고 계속 나요. 그 VST 를 업데이트하거나 블록에서 빼 보세요. 계속되면 '로그 보내기'로 알려 주세요.")


def check_stems(f: Facts) -> Check:
    t, s = "스템EQ", f.stems
    if not s:
        return Check(t, SKIP, "꺼져 있어요.")
    if s.get("why"):
        return Check(t, WARN, s["why"])
    st = s.get("state")
    if st in ("slow", "unsupported"):
        return Check(t, BAD, f"이 PC 의 그래픽 카드({s.get('gpu') or '없음'})로는 실시간으로 못 나눠서 원음이 나와요.", "그래픽 드라이버를 업데이트해 보고, 그래도 안 되면 꺼 두세요.")
    if st == "error":
        return Check(t, BAD, f"분리 프로그램이 멈춰서 원음이 나와요: {s.get('error')}", "다시 시도해 보세요.", "stems")
    if st != "ready":
        return Check(t, SKIP, "준비하는 중이에요.", "몇 초 뒤에 다시 점검하세요.")
    if s.get("late"):
        return Check(t, WARN, f"계산이 늦어서 원음이 섞여요 · {s.get('gpu')} · {s.get('ms', 0):.0f} ms",
                     "'지연'을 자동으로 두거나 늘리고, 그래픽 카드를 쓰는 다른 프로그램을 줄이세요.")
    return Check(t, OK, f"{s.get('gpu')} · 한 번 계산 {s.get('ms', 0):.0f} ms")


def check_lyrics(f: Facts, p: Probe) -> Check:
    t = "가사"
    if not f.lyrics:
        return Check(t, SKIP, "아직 안 썼어요.")
    if f.media_error:
        return Check(t, BAD, f"재생 중인 곡 정보를 못 읽어요: {f.media_error}", "PC 를 다시 시작해 보세요.")
    bad = {k: v for k, v in p.lyrics_servers().items() if v}
    if len(bad) >= 2:
        return Check(t, BAD, "가사 서버에 연결하지 못했어요: " + " · ".join(f"{k} ({v})" for k, v in bad.items()), "인터넷과 방화벽을 확인하세요.")
    if bad:
        return Check(t, WARN, "가사 서버 하나가 응답하지 않아요: " + " · ".join(f"{k} ({v})" for k, v in bad.items()), "서버 쪽 문제일 수 있어요. 나머지 서버로 계속 찾아요.")
    return Check(t, OK, "가사 서버에 연결돼요.")


def check_ai(f: Facts, p: Probe) -> Check:
    if not f.ai:
        return Check("AI", SKIP, "연결하지 않았어요.")
    why = p.ai()
    if why:
        return Check("AI", BAD, f"{f.ai}: {why}", "키 · 주소 · 모델을 확인하세요.", "ai")
    return Check("AI", OK, f"{f.ai} 에 연결돼요.")


def check_wallpaper(f: Facts, p: Probe) -> Check:
    t = "월페이퍼"
    if not f.wallpaper:
        return Check(t, SKIP, "안 쓰고 있어요.")
    if f.wallpaper == "missing":
        return Check(t, WARN, "고른 월페이퍼 파일이 없어졌어요.", "월페이퍼 탭에서 다시 고르세요.")
    if f.wallpaper == "engine":
        st = p.wallpaper_engine(f.wallpaper_dir)
        if st == "none":
            return Check(t, WARN, "월페이퍼 엔진을 찾지 못했어요.", "월페이퍼 탭에서 설치 폴더를 골라 주세요.")
        if st == "stopped":
            return Check(t, WARN, "월페이퍼 엔진이 꺼져 있어서 움직이지 않아요.", "월페이퍼 엔진을 켜세요.")
    return Check(t, OK, "문제없어요.")


def run(f: Facts, p: Probe | None = None) -> list[Check]:
    """몇 초 걸림 — 화면 스레드에서 부르지 않기. 한 항목이 잘못돼도 나머지는 계속."""
    p = p or Probe()
    devs, info, sound, why = [], engine_ctl.EngineInfo(), {}, ""
    try:
        devs, info = p.devices()
    except Exception as e:  # noqa: BLE001
        why = str(e) or type(e).__name__
    if info.installed:
        try:
            sound = p.listen(devs)
        except Exception:  # noqa: BLE001
            sound = {}
    out: list[Check] = []

    def add(title, fn):
        try:
            out.append(fn())
        except Exception as e:  # noqa: BLE001
            out.append(Check(title, SKIP, f"점검하지 못했어요: {e or type(e).__name__}"))
    if why:
        out.append(Check("엔진", BAD, f"엔진 상태를 읽지 못했어요: {why}", "백신이 막았는지 확인하고 프로그램을 다시 켜 보세요."))
    else:
        add("엔진", lambda: check_engine(p, info))
    if info.installed:
        add("장치 연결", lambda: check_devices(f, p, devs))
        add("설정 적용", lambda: check_config(f, p, devs, info, sound))
        add("소리 길", lambda: check_sound(f, devs, sound))
        add("크기", lambda: check_level(devs, sound))
        add("성능", lambda: check_load(p, devs, info))
        add("VST", lambda: check_plugins(p, info))
    add("스템EQ", lambda: check_stems(f))
    add("가사", lambda: check_lyrics(f, p))
    add("AI", lambda: check_ai(f, p))
    add("월페이퍼", lambda: check_wallpaper(f, p))
    return out


def summary(checks: list[Check]) -> tuple[str, str]:
    """(한 줄, 가장 나쁜 상태)"""
    bad, warn = sum(c.state == BAD for c in checks), sum(c.state == WARN for c in checks)
    if bad:
        return f"문제 {bad}개" + (f" · 주의 {warn}개" if warn else "") + "를 찾았어요.", BAD
    if warn:
        return f"주의할 것이 {warn}개 있어요.", WARN
    return "문제를 찾지 못했어요.", OK


def headline(checks: list[Check]) -> str:
    """메일 제목에 넣을 한 줄: 문제 · 주의 항목 이름들."""
    return " · ".join(f"{MARKS[c.state]} {c.title}" for s in (BAD, WARN) for c in checks if c.state == s)


# ---------------- 가리기 ----------------
_COMMON = {"user", "users", "admin", "administrator", "owner", "guest", "public", "default", "test", "pc", "desktop", "laptop", "home", "system"}
_RULES = (
    (re.compile(r"([A-Za-z]:[\\/]+Users[\\/]+)[^\\/\"'\r\n\t<>|:*?]+", re.I), r"\1(이름)"),
    (re.compile(r"(ChunkData\s+)\"([^\"]*)\""), lambda m: f'{m[1]}"(플러그인 상태 {len(m[2])}글자 — 뺌)"'),
    (re.compile(r"(?i)(\bbearer\s+)[^\s\"',}]+"), r"\1(뺌)"),
    (re.compile(r"(?i)((?<![a-z])(?:api[_-]?key|key|token|secret|password|passwd)[\"']?\s*[:=]\s*[\"']?)[^\s\"'&,}]+"), r"\1(뺌)"),
    (re.compile(r"\b(?:sk-|gsk_|AIza|ghp_|gho_|github_pat_|xai-|hf_)[\w-]{10,}"), "(키 뺌)"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "(이메일 뺌)"),
    (re.compile(r"\S+?(?:의|'s|’s)(?=\s+(?:AirPods|iPhone|iPad|Galaxy|Buds|Beats))", re.I), "(이름)의"),
)


def private_words() -> list[str]:
    """이 PC 에서 빼야 할 글자들: 사용자 이름 · PC 이름 · 저장한 키 · 폰 연결 암호 (긴 것부터)."""
    names = {os.environ.get("USERNAME", ""), os.environ.get("USER", ""), os.environ.get("COMPUTERNAME", ""),
             os.environ.get("USERDOMAIN", ""), platform.node(), Path.home().name, _display_name()}
    out = {n.strip() for n in names if n and n.strip().lower() not in _COMMON and len(n.strip()) >= (3 if n.isascii() else 2)}
    from . import secret_store
    for k in {*secret_store._read(), *secret_store._memory}:
        v = secret_store.get(k)
        if len(v) >= 6:
            out.add(v)
    link = ui_prefs.get("phone_link", {})
    if isinstance(link, dict):
        out.update(str(v) for v in link.values() if len(str(v)) >= 6)
    return sorted(out, key=len, reverse=True)


def _display_name() -> str:
    """Windows 에 적힌 이름 (계정 이름과 다를 수 있음)."""
    if os.name != "nt":
        return ""
    import ctypes
    buf, n = ctypes.create_unicode_buffer(256), ctypes.c_ulong(256)
    try:
        return buf.value if ctypes.windll.secur32.GetUserNameExW(3, buf, ctypes.byref(n)) else ""
    except (OSError, AttributeError):
        return ""


def mask(text: str, words: list[str] | None = None) -> str:
    for rx, to in _RULES:
        text = rx.sub(to, text)
    for w in private_words() if words is None else words:
        pat = re.escape(w)
        if w.isascii():                                  # 다른 낱말의 일부는 그대로
            pat = rf"(?<![A-Za-z0-9]){pat}(?![A-Za-z0-9])"
        text = re.sub(pat, "(이름)" if len(w) < 40 else "(뺌)", text, flags=re.I)
    return text


# ---------------- 보고서 ----------------
SAFE_PREFS = ("graph_y_span", "cal_passes", "attach_mode", "theme", "tray_close", "hotkeys", "cpu_floor", "lyrics")   # 고른 것만 넣음


def safe_prefs() -> dict:
    d = {k: v for k, v in ui_prefs.load().items() if k in SAFE_PREFS}
    w = ui_prefs.get("wallpaper", {})
    if isinstance(w, dict):
        d["wallpaper"] = {k: w[k] for k in ("on", "quality", "scope", "sound") if k in w}
    from . import llm
    a = llm.prefs()
    d["ai"] = {"provider": a["provider"], "model": llm.model_of(a["provider"]), "other_address": bool(a["urls"].get(a["provider"]))}
    d["ai"]["connected"] = bool(llm.key_of(a["provider"]))
    return d


def _read(p: Path, tail: int = 0) -> str:
    try:
        b = p.read_bytes()
    except OSError:
        return ""
    cut = tail and len(b) > tail
    return ("(앞부분 생략)\n" if cut else "") + (b[-tail:] if cut else b).decode("utf-8", "replace").replace("\r\n", "\n").strip()


def _windows() -> str:
    if os.name != "nt":
        return platform.platform()
    v = sys.getwindowsversion()
    return f"Windows {11 if v.build >= 22000 else 10} (빌드 {v.build})"


def report(checks: list[Check], note: str = "", info=None, devs=None, words: list[str] | None = None,
           settings: bool = True) -> list[tuple[str, str]]:
    """[(파일 이름, 글)] — 미리 보기와 zip 에 똑같이 들어감. 이름 · 키는 이미 가려져 있음. settings=False 면 EQ · 앱 설정은 뺌."""
    if devs is None or info is None:
        try:
            devs, info = engine_ctl.list_devices()
        except Exception:  # noqa: BLE001
            devs, info = [], engine_ctl.EngineInfo()
    ud, cfg = paths.user_dir(), engine_ctl.config_path(info).parent
    out = [("1_요약.txt", "\n".join([
        f"딸깍EQ {paths.APP_VERSION} · {_windows()} · Python {platform.python_version()}",
        f"만든 때: {time.strftime('%Y-%m-%d %H:%M:%S')}", "",
        "■ 적어 준 내용", note.strip() or "(없음)", "", "■ 점검 결과", *[c.line() for c in checks]]))]
    rows = [f"엔진: {'설치됨' if info.installed else '설치 안 됨'} · {info.install_path} · protectedAudioDG={info.protected_dg}"]
    for d in devs:
        rows.append(("* " if d.default else "  ") + ("[연결] " if d.attached else "[     ] ") + d.label
                    + (" · " + ", ".join(f"{k}={v}" for k, v in d.slots.items()) if d.slots else "") + (" · 되돌리기 기록 있음" if d.backup else ""))
    out.append(("2_장치.txt", "\n".join(rows)))
    if settings:
        out.append(("3_앱설정.txt", json.dumps(safe_prefs(), ensure_ascii=False, indent=2)))
        parts = []
        for name in ("config.txt", engine_ctl.CHAINS_FILE) + ((engine_ctl.USER_FILE,) if engine_ctl._user_has_lines(cfg) else ()):
            parts.append(f"===== {name} =====\n{_read(cfg / name, 200_000) or '(없음)'}")
        out.append(("4_엔진설정.txt", "\n\n".join(parts)))
    parts = []
    for d in devs:
        if d.attached:
            for p in sorted(engine_ctl.status_dir(info).glob(d.id.strip("{}").lower() + "_*.txt")):
                parts.append(f"===== {p.name} =====\n{_read(p, 50_000)}")
    out.append(("5_엔진상태.txt", "\n\n".join(parts) or "(없음)"))
    parts = [f"===== {name} =====\n{t}" for name, n in (("crash.log", 30_000), ("fault.prev.log", 20_000), ("fault.log", 20_000), ("update.log", 5_000))
             for t in [_read(ud / name, n)] if t]
    t = _read(engine_ctl.status_dir(info) / "crash" / "crash.log", 20_000)   # 엔진이 막아 낸 VST 고장 (덤프 파일은 안 보냄)
    if t:
        parts.append(f"===== 엔진 VST crash.log =====\n{t}")
    out.append(("6_오류기록.txt", "\n\n".join(parts) or "(없음)"))
    words = private_words() if words is None else words
    return [(n, mask(t, words)) for n, t in out]


def joined(files: list[tuple[str, str]]) -> str:
    return "\n\n\n".join(f"──────── {n} ────────\n{t}" for n, t in files)


def zip_bytes(files: list[tuple[str, str]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, t in files:
            z.writestr(n, t.replace("\n", "\r\n").encode("utf-8-sig"))          # 메모장에서 바로 읽히게
    return buf.getvalue()


def save_zip(path: Path, files: list[tuple[str, str]]):
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_bytes(zip_bytes(files))
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def default_name() -> str:
    return f"딸깍EQ_문제보고서_{time.strftime('%Y%m%d_%H%M')}.zip"
