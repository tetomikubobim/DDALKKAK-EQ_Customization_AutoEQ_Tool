"""
안내 그림 만들기: 실제 프로그램 화면을 캡처하고 번호 · 설명을 그려 PNG 로 저장.

사용: python tools/make_guide.py [그림 이름 일부…]      (비우면 전부)
- docs/guide/*.png (설명이 붙은 가이드) · docs/images/*.png (깃허브 메인페이지 그림)
- 화면에 창을 띄우지 않음 (offscreen). 장치 · 엔진 · 곡은 시험용 가짜(tests/test_ui_processor.py), 측정치는 가상
- 화면이 바뀌면 다시 돌리면 됨. 표시 위치는 위젯 위치에서 자동으로 계산
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import test_ui_processor as fake  # noqa: E402  (화면 없이 · 설정 폴더를 임시로 · 가짜 장치)

import numpy as np  # noqa: E402
from PySide6.QtCore import Qt, QRect, QRectF, QPoint, QPointF  # noqa: E402
from PySide6.QtGui import (QFont, QFontDatabase, QImage, QPainter, QColor, QPen, QBrush, QPainterPath,  # noqa: E402
                           QFontMetrics, QPixmap)
from PySide6.QtWidgets import QWidget  # noqa: E402

from app.core import chains  # noqa: E402
from app.core.lyrics_sources import Line  # noqa: E402
from app.ui import lyrics_stage as ls, processor_window as pw, theme  # noqa: E402
from app.ui.lyrics_view import Palette  # noqa: E402

GUIDE, IMAGES = ROOT / "docs" / "guide", ROOT / "docs" / "images"
app = fake.app
SIZE = (1360, 800)
SONG = ["창문 너머 별빛이 번져", "말없이 걷던 그 길 위에", "너의 목소리가 들려와", "다시 한번 빛나는 밤", "손끝에 닿은 바람처럼", "멀리 더 멀리 날아가",
        "다시 한번 빛나는 밤", "우리 둘만의 노래를 불러"]                  # 안내 그림용으로 지은 가사


# ---------------------------------------------------------------- 준비
def make_app():
    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for f in ("malgun.ttf", "malgunbd.ttf", "segoeui.ttf", "segoeuib.ttf", "seguisym.ttf", "seguiemj.ttf"):
        if (fonts / f).exists():
            QFontDatabase.addApplicationFont(str(fonts / f))
    theme.FONT_FAMILIES = [*theme.FONT_FAMILIES, "Segoe UI Symbol", "Segoe UI Emoji"]      # offscreen 은 기호 글꼴을 알아서 못 찾음
    theme.apply(app)
    f = app.font()
    f.setFamilies(list(theme.FONT_FAMILIES))
    app.setFont(f)
    from app.audio.engine import AudioEngine
    AudioEngine.start = lambda self: setattr(self, "playing", True)
    AudioEngine.stop = lambda self: setattr(self, "playing", False)
    AudioEngine.output_devices = staticmethod(lambda: [])


def pump(n=8):
    for _ in range(n):
        app.processEvents()
        time.sleep(0.01)


def fake_measurement(df: np.ndarray) -> np.ndarray:
    """가상 이어폰: 저음 조금 많고, 5.5k 골·8k 피크, 12k 위 롤오프 (실제 기기 아님)."""
    from app.core.filters import Biquad, chain_response_db
    from app.core.fr import GRID, smooth
    rng = np.random.default_rng(3)
    m = df + chain_response_db([Biquad("LSC", 120, 3.0, 0.7), Biquad("PK", 5500, -4, 3),
                                Biquad("PK", 8200, 5, 4), Biquad("PK", 2500, 2.0, 1.5)], GRID)
    m[GRID > 12000] -= np.log2(GRID[GRID > 12000] / 12000) * 9
    return m + smooth(rng.normal(0, 0.5, len(GRID)), 4) + 7.0          # 측정처럼 살짝만 울퉁불퉁


# ---------------------------------------------------------------- 그리기
ACCENT = QColor("#DD4B5C")
INK = QColor("#1D1D1F")
SUB = QColor("#48484D")
PANEL = QColor("#FFFFFF")
BG = QColor("#F2F2F5")


def widget_rect(w: QWidget, top: QWidget) -> QRect:
    """top 기준 위젯 영역."""
    p = w.mapTo(top, QPoint(0, 0))
    return QRect(p, w.size())


def union(*rects: QRect) -> QRect:
    r = QRect(rects[0])
    for x in rects[1:]:
        r = r.united(x)
    return r


def font(px: int, bold=False) -> QFont:
    f = QFont()
    f.setFamilies(["Malgun Gothic", "Segoe UI"])
    f.setPixelSize(px)
    f.setBold(bold)
    return f


def draw_badge(p: QPainter, center: QPointF, n: int, r: float = 15):
    p.setPen(QPen(QColor("white"), 2.5))
    p.setBrush(QBrush(ACCENT))
    p.drawEllipse(center, r, r)
    p.setPen(QColor("white"))
    p.setFont(font(int(r * 1.15), True))
    p.drawText(QRectF(center.x() - r, center.y() - r, 2 * r, 2 * r), Qt.AlignmentFlag.AlignCenter, str(n))


def annotate(shot: QImage, title: str, subtitle: str, marks: list[tuple[QRect, str, str]],
             badge_at: str = "tl") -> QImage:
    """
    shot: 화면 캡처. marks: [(강조 영역, 제목, 설명)] → 번호 1..n.
    결과: 위 제목 띠 + 왼쪽 캡처(번호·테두리) + 오른쪽 설명 목록.
    """
    bounds = QRect(0, 0, shot.width(), shot.height())
    marks = [m if len(m) == 4 else (*m, badge_at) for m in marks]          # (영역, 제목, 설명, 번호 위치)
    for r, t, _d, _a in marks:
        if not bounds.contains(r.center()):
            raise ValueError(f"'{t}' 표시 위치가 화면 밖이에요 ({r}) — 창 크기나 스크롤을 확인하세요")
    marks = [(r.intersected(bounds.adjusted(6, 6, -6, -6)), t, d, a) for r, t, d, a in marks]
    pad, head_h, side_w = 28, 96, 440
    W = pad + shot.width() + pad + side_w + pad
    # 설명 높이 계산
    body_w = side_w - 56
    fm_t, fm_b = QFontMetrics(font(19, True)), QFontMetrics(font(16))
    items_h = []
    for _r, t, d, _a in marks:
        hb = fm_b.boundingRect(QRect(0, 0, body_w, 2000), Qt.TextFlag.TextWordWrap, d).height()
        items_h.append(fm_t.height() + 6 + hb + 22)
    H = head_h + max(shot.height(), sum(items_h) + 10) + pad
    img = QImage(W, H, QImage.Format.Format_ARGB32)
    img.fill(BG)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    # 제목
    p.setPen(INK)
    p.setFont(font(30, True))
    p.drawText(QRect(pad, 18, W - 2 * pad, 40), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)
    p.setPen(SUB)
    p.setFont(font(17))
    p.drawText(QRect(pad, 58, W - 2 * pad, 28), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, subtitle)
    # 캡처 + 그림자
    ox, oy = pad, head_h
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(0, 0, 0, 28))
    p.drawRoundedRect(QRectF(ox + 2, oy + 4, shot.width(), shot.height()), 10, 10)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(ox, oy, shot.width(), shot.height()), 10, 10)
    p.save()
    p.setClipPath(clip)
    p.drawImage(ox, oy, shot)
    p.restore()
    p.setPen(QPen(QColor("#D1D1D6"), 1))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(ox, oy, shot.width(), shot.height()), 10, 10)
    # 강조 테두리 먼저 전부, 번호는 맨 위에 (다른 테두리에 가려지지 않게)
    badges = []
    for i, (r, _t, _d, anchor) in enumerate(marks, 1):
        rr = QRectF(r.adjusted(-4, -4, 4, 4)).translated(ox, oy)
        p.setPen(QPen(ACCENT, 3))
        p.setBrush(QColor(221, 75, 92, 18))
        p.drawRoundedRect(rr, 8, 8)
        c = {"tl": rr.topLeft(), "tr": rr.topRight(), "bl": rr.bottomLeft(),
             "l": QPointF(rr.left(), rr.center().y()), "r": QPointF(rr.right(), rr.center().y())}[anchor]
        badges.append((QPointF(min(max(c.x(), ox + 16), ox + shot.width() - 16), max(c.y(), oy + 16)), i))
    for c, i in badges:
        draw_badge(p, c, i)
    # 설명
    sx, sy = pad + shot.width() + pad, head_h
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(PANEL)
    p.drawRoundedRect(QRectF(sx, sy, side_w, H - sy - pad), 12, 12)
    y = sy + 20
    for i, ((_r, t, d, _a), h) in enumerate(zip(marks, items_h), 1):
        draw_badge(p, QPointF(sx + 30, y + fm_t.height() / 2), i, 13)
        p.setPen(INK)
        p.setFont(font(19, True))
        p.drawText(QRect(int(sx + 52), int(y), body_w, fm_t.height()), Qt.AlignmentFlag.AlignLeft, t)
        p.setPen(SUB)
        p.setFont(font(16))
        p.drawText(QRect(int(sx + 52), int(y + fm_t.height() + 6), body_w, 2000),
                   Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft, d)
        y += h
    p.end()
    return img


def grab(widget: QWidget) -> QImage:
    return widget.grab().toImage()


# ---------------------------------------------------------------- 가이드
def load_df():
    from app.core.fr import load_on_grid
    return load_on_grid(ROOT / "assets" / "targets" / "5128" / "IEM" / "5128 DF Target.txt")


def measured(tab, name="예시 이어폰"):
    from app.core.fr import GRID
    y, files = fake_measurement(load_df()), []
    for ch, k in (("L", 0.0), ("R", 0.4)):
        f = fake.TMP / f"{name} {ch}.txt"
        f.write_text("\n".join(f"{a:.4f}\t{v + k * np.sin(np.log2(a / 20)):.3f}" for a, v in zip(GRID, y)), encoding="utf-8")
        files.append(str(f))
    tab.ask_meas_pick = lambda *a: -1                      # 좌우 고르기 창 대신 평균
    tab.ask_target = lambda *a: None                      # 타겟 고르기 창 대신 기본 타겟
    tab._load_files(files, source=name, kind="IEM")
    pump()


_win = None


def window():
    """장치를 연결하고 Auto EQ 를 건 메인 창."""
    global _win
    if _win is None:
        fake.FAKE.installed = True
        fake.SMSL.name, fake.SMSL.connection, fake.SMSL.slots = "헤드폰", "USB DAC", {}
        fake.DEV.name, fake.DEV.connection = "스피커", "Realtek Audio"
        _win = w = pw.ProcessorWindow()
        fake._sync(w)
        w._poll_playing = lambda *_a: None
        w.resize(*SIZE)
        w.show()
        w.add_device(w._device(fake.SMSL.id))
        if not w._device(fake.SMSL.id).attached:
            w.connect_selected()
        w.chk_pre_auto.setChecked(True)
        w.open_autoeq()
        pump()
        measured(w.ae.device_tab)
        w.ae.hide()
        c, m = w._chain(), w.setup.main_chain()
        if c is not m:                                       # Auto EQ 를 이 장치 목록으로
            c.blocks[:0], m.blocks[:] = list(m.blocks), []
        c.blocks.append(chains.Block.new("peq", filters=[chains.new_filter(type="LSC", fc=90.0, gain=2.0, q=0.7), chains.new_filter(fc=3200.0, gain=-1.5, q=1.4)]))
        w._fill_blocks(select=len(c.blocks) - 1)
        w._changed()
        w.update_graph()
        pump()
    w = _win
    w.tabs.setCurrentIndex(0)
    pump(20)
    w.quick.dev_lb.setText(w.quick.dev_lb.text().split("\n")[0] + "\n● 연결됨")
    hide_toasts(w)
    return w


def hide_toasts(w):
    """잠깐 뜨는 알림은 그림에 안 넣음."""
    for x in w.findChildren(QWidget, "toast"):
        x.hide()
    w.apply_lb.setText("")
    pump(2)


def at(w, *xs):
    """위젯들을 감싸는 영역."""
    return union(*[widget_rect(x, w) for x in xs])


def page_start():
    w = window()
    q = w.quick
    meter = at(w, w.chk_on, w.on_lb, w.btn_ab, w.pre_knob, w.chk_pre_auto, w.chk_limiter)
    return annotate(grab(w), "시작하기", "① → ② 만 하면 끝이에요. 처음 켜면 시작 안내가 그대로 따라 하게 해 줘요", [
        (at(w, q.dev_lb, q.btn_connect), "장치 연결", "듣는 장치(헤드폰 · 스피커)를 연결하면 컴퓨터 소리 전체에 EQ 가 걸려요. 관리자 승인이 한 번 떠요."),
        (at(w, q.btn_search), "헤드폰 · 이어폰 찾기", "이름으로 찾아 고르면 자동으로 보정돼요."),
        (meter, "켜고 끄기 · 음량", "'원음과 비교'를 누르면 같은 크기로 원래 소리를 들려줘요. '자동'은 소리가 깨지지 않게 음량을 맞춰요."),
        (at(w, w.block_list), "블록", "걸려 있는 효과 목록이에요. 끌어서 순서를 바꾸고, '+ 추가'로 PEQ · VST 등을 더 넣어요."),
        (at(w, w.plot), "결과", "지금 들리는 소리의 모양이에요. PEQ 블록을 고르면 점을 끌어 바로 고쳐요."),
    ])


def page_target():
    w = window()
    ae = w.ae
    ae.resize(1360, 900)
    ae.show()
    pump()
    t = ae.device_tab
    img = annotate(grab(ae), "Auto EQ 자세히", "기본값 그대로도 좋아요. 취향이 있으면 타겟을 바꿔 보세요", [
        (at(ae, t.btn_fr, t.btn_target_up), "측정 불러오기", "기기 이름 검색, 측정 파일(txt · csv), 그래프 캡처(png · jpg)를 모두 넣을 수 있어요."),
        (at(ae, *t.target_btns), "타겟", "이어폰은 Harman 2025, 헤드폰은 5128 DF 가 기본이에요. C1~C4 는 취향별로 저음 · 고음이 달라요."),
        (at(ae, t.adj_bass, t.adj_treble, t.adj_tilt, t.adj_ear), "조정", "저음 · 고음을 조금씩 더하거나 빼요."),
        (at(ae, t.plot), "그래프", "파란 선(보정 결과)이 빨간 점선(타겟)을 따라가면 잘 된 거예요. 두 번 눌러 점을 찍고 끌면 타겟이 바뀌어요."),
    ])
    ae.hide()
    return img


def page_personal():
    w = window()
    w.open_calibration()
    cal = next(x for x in app.topLevelWidgets() if type(x).__name__ == "CalibrationWindow")
    cal.resize(1360, 960)
    cal.show()
    m = cal
    measured(m.device_tab)
    m.state.ear.gains.update({"3.5k": -2.0, "6k": -1.5})
    m.state.notify("ear")
    m.tabs.setCurrentIndex(1)
    pump()
    t = m.cal_tab
    t.list.setCurrentRow(2)
    pump()
    img = annotate(grab(cal), "개인화", "사람마다 고음이 다르게 들려요. 소리 두 개를 비교해서 내 귀에 맞춰요 (5~10분)", [
        (at(cal, t.btn_seal.parentWidget()), "착용 확인", "이어팁이 새지 않는지 먼저 확인해요. 테스트 중에는 만지지 마세요."),
        (at(cal, t.title_lb, t.btn_a, t.btn_b, t.btn_pick_a, t.btn_confirm, t.btn_undo, t.btn_skip), "크기 비교", "두 소리 중 더 크게 들리는 쪽만 고르면 돼요."),
        (at(cal, t.bal_slider.parentWidget()), "좌우 밸런스", "소리가 가운데서 들리게 맞춰요."),
        (at(cal, m.nav), "순서", "다 하면 ③ 취향에서 저음 · 고음을 고르고 저장해요. 저장한 프로필은 메인 화면의 '개인화 프로필 가져오기'로 걸어요."),
    ])
    cal.hide()
    return img


def page_dsp():
    w = window()
    c = w._chain()
    for kind in ("vital", "tube", "deepbass", "crossfeed"):
        if kind not in [b.kind for b in c.blocks]:
            c.blocks.append(chains.Block.new(kind, on=True))
    w._fill_blocks(select=0)
    w._changed()
    w.resize(SIZE[0], 1200)                                  # 아래 카드까지 다 보이게
    w.show_dsp()
    pump(20)
    hide_toasts(w)
    d = w.dsp
    img = annotate(grab(w), "DSP", "보정과 따로, 소리를 꾸미는 효과예요. 마음에 드는 것만 하나씩 켜 보세요", [
        (at(w, d.btn_add), "+ DSP 추가", "쓸 것만 골라 넣어요. 카드 오른쪽의 X 로 빼고, 이름 앞의 화살표로 접어요."),
        (at(w, d.vital), "딸깍 인핸서", "'Process'부터 올려 보세요. 저음이 단단해지고 소리가 또렷해져요."),
        (at(w, d.cards["deepbass"]), "딥 베이스", "저음이 약한 헤드폰의 맨 밑 저음을 키워요."),
        (at(w, d.cards["tube"]), "딸깍 진공관", "따뜻함은 배음, 또렷함은 음색을 바꿔요. 따뜻함 30 안팎부터 들어 보세요."),
        (at(w, d.cards["crossfeed"]), "크로스피드", "헤드폰 소리를 앞에 놓인 스피커처럼 바꿔요."),
        (at(w, d.chk_bypass), "VST/DSP 바이패스", "한꺼번에 빼고 원래 소리와 비교해요."),
    ])
    w.resize(*SIZE)
    return img


def page_stems():
    from app.core import stems
    w = window()
    s = w.stems

    class Helper:
        state, gpu, ms, error, stats, want, six = "ready", "그래픽 카드", 60.0, "", {}, (True, []), False
        update = retry = stop = lambda self, *_a, **_k: None
        running = lambda self: True
        live = lambda self, device="": []
        playing = lambda self, device="": True
    stems.stem_exe, stems.model_ready = lambda: Path("x"), lambda six=False: True
    s.helper = Helper()
    w.tabs.setCurrentIndex(w._stems_tab)
    s.refresh()
    if not s.chk_on.isChecked():
        s.chk_on.click()
    s.cards["vocals"].knob.dial.setValue(6)
    s.cards["drums"].knob.dial.setValue(-4)
    s.refresh()
    pump(20)
    hide_toasts(w)
    s.songs.song_lb.set_full("♪ 샘플 곡 — 가수 이름")           # 지금 PC 에서 나오는 진짜 곡 제목이 찍히지 않게
    img = annotate(grab(w), "스템EQ", "나오는 소리를 실시간으로 나눠서 따로 조절해요 (전용 그래픽 카드 필요)", [
        (at(w, s.chk_on), "스템 분리", "켜면 소리가 0.6초 이상 늦어져요. 음악 들을 때 켜고, 영상 · 게임 때는 끄세요."),
        (at(w, *[s.cards[k] for k in s.cards if s.cards[k].isVisible()]), "보컬 · 베이스 · 나머지 · 드럼", "음량을 바꾸거나 '음소거' · '이것만 듣기'. 보컬을 음소거하면 노래방처럼 돼요."),
        (at(w, s.eq_card), "갈래별 EQ", "고른 갈래에만 EQ 를 걸어요."),
        (at(w, s.songs.btn_keep), "이 곡에 기억", "지금 값을 이 곡에만 저장해요. 다른 곡에서는 원래 값으로 돌아가요."),
    ])
    s.chk_on.click()
    return img


def lyrics_window(theme_name: str, t: float):
    w = window()
    p = w.lyrics
    w.tabs.setCurrentIndex(w._lyrics_tab)
    p.watcher.stop()
    p.chk_art.setChecked(True)
    p.title_lb.set_full("샘플 곡")
    p.sub_lb.set_full("가수 이름 · 가사: LRCLIB")
    pm = QPixmap(76, 76)
    pm.fill(QColor("#DD4B5C"))
    p.cover.setPixmap(pm.scaled(p.cover.size()))
    for b in (*p.keys.values(), p.btn_early, p.btn_late, p.btn_pick, p.btn_tr):
        b.setEnabled(True)
    p.keys["toggle"].set_playing(True)
    setup_stage(p.stage, theme_name, t)
    return w, p


PAL = Palette(QColor(200, 60, 80), QColor(230, 90, 100), QColor(90, 120, 220), 0.6, 0.45)


def setup_stage(st, name: str, t: float):
    st.clock = lambda: t
    st.set_song("샘플 곡", "가수 이름", PAL)
    st.set_theme(name)
    st.set_lines([Line(2.0 + i * 3.0, x) for i, x in enumerate(SONG)], True, True, 30.0)
    st.beat = 0.35


def page_lyrics():
    w, p = lyrics_window("space", 13.4)
    pump(4)
    p.stage.repaint()
    img = annotate(grab(w), "가사", "스포티파이 · 유튜브 등에서 나오는 곡의 가사를 노래에 맞춰 보여 줘요", [
        (at(w, p.stage), "키네틱 타이포그래피", "가사가 화면 가득 움직여요. 테마 19가지가 곡마다 바뀌고, '보기'에서 직접 골라도 돼요.", "l"),
        (at(w, p.btn_late, p.offset_lb, p.btn_early), "싱크", "가사가 빠르거나 느리면 맞춰요. 곡마다 기억해요."),
        (at(w, p.btn_tr, p.btn_pick), "번역 · 가사 고르기", "AI 번역을 붙이거나(설정에서 연결), 다른 가사로 바꿔요."),
    ])
    return img


# ---------------------------------------------------------------- 깃허브 메인페이지
def image_main():
    w = window()
    return grab(w)


def image_lyrics():
    """테마 모음 한 장."""
    W, H, gap, cols = 480, 270, 12, 3
    picks = [("space", 10.4), ("comic", 7.4), ("fire", 16.4), ("holo", 13.4), ("sakura", 13.4), ("water", 22.6), ("neon", 10.6), ("retro", 4.4), ("poster", 13.6)]
    rows = (len(picks) + cols - 1) // cols
    img = QImage(cols * W + (cols - 1) * gap, rows * H + (rows - 1) * gap, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    for i, (name, t) in enumerate(picks):
        st = ls.LyricsStage(lambda: 0.0)
        st.resize(1200, 675)
        setup_stage(st, name, t)
        one = QImage(1200, 675, QImage.Format.Format_ARGB32)
        one.fill(Qt.GlobalColor.transparent)
        st.render(one, renderFlags=QWidget.RenderFlag.DrawChildren)
        p.drawImage(QPointF(i % cols * (W + gap), i // cols * (H + gap)),
                    one.scaled(W, H, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation))
    p.end()
    return img


# ---------------------------------------------------------------- 메인
PAGES = [(GUIDE / "1_시작하기.png", page_start), (IMAGES / "main.png", image_main),       # DSP 를 켜기 전에 (그래프가 깔끔하게)
         (GUIDE / "2_AutoEQ.png", page_target), (GUIDE / "3_개인화.png", page_personal),
         (GUIDE / "4_DSP.png", page_dsp), (GUIDE / "5_스템EQ.png", page_stems), (GUIDE / "6_가사.png", page_lyrics),
         (IMAGES / "lyrics.png", image_lyrics)]


def main():
    want = sys.argv[1:]
    make_app()
    for path, fn in PAGES:
        if want and not any(x in path.name for x in want):
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        img = fn()
        img.save(str(path))
        print("저장:", path, f"{img.width()}x{img.height()}", flush=True)
    os._exit(0)                                              # 시험용 가짜 창 · 스레드는 정리하지 않고 끝냄


if __name__ == "__main__":
    main()
