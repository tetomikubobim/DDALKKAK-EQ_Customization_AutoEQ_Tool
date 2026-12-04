"""
배포용 가이드 이미지 만들기: 실제 프로그램 화면을 띄워 캡처하고, 번호·강조·설명을 그려 PNG 로 저장.

사용: python tools/make_guide.py [출력 폴더]      (기본: docs/guide)
- 화면에 창을 띄우지 않음 (offscreen). 소리도 안 남 (오디오 엔진을 끔)
- 예시 데이터는 가상 측정치 (실제 기기·사이트 자료 아님). Squiglink 창도 가짜 목록으로 그림 (네트워크 안 씀)
- 화면이 바뀌면 이 스크립트를 다시 돌리면 됨. 표시 위치는 위젯 위치에서 자동으로 계산
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
_TMP = Path(tempfile.mkdtemp(prefix="ddalkkak_guide_"))
os.environ["APPDATA"] = str(_TMP / "appdata")          # 사용자 프로필·설정을 건드리지 않게
os.environ["XDG_CONFIG_HOME"] = str(_TMP / "appdata")

import numpy as np  # noqa: E402
from PySide6.QtCore import Qt, QRect, QRectF, QPoint, QPointF  # noqa: E402
from PySide6.QtGui import (QFont, QFontDatabase, QImage, QPainter, QColor, QPen, QBrush, QPainterPath,  # noqa: E402
                           QFontMetrics)
from PySide6.QtWidgets import QApplication, QWidget, QMessageBox  # noqa: E402

# 안내 창(착용 주의 등)이 뜨면 화면 밖이라 아무도 못 눌러서 멈춤 → 가이드 그릴 때만 바로 '예'로 넘김
QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)

from app.audio.engine import AudioEngine  # noqa: E402
AudioEngine.start = lambda self: setattr(self, "playing", True)
AudioEngine.stop = lambda self: setattr(self, "playing", False)
AudioEngine.output_devices = staticmethod(lambda: [])

WIN_W, WIN_H = 1440, 1120          # 기기 보정 왼쪽 칸(AutoEQ 버튼까지)이 스크롤 없이 다 보이는 높이


# ---------------------------------------------------------------- 준비
def make_app() -> QApplication:
    app = QApplication(sys.argv[:1])
    fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    for f in ("malgun.ttf", "malgunbd.ttf", "segoeui.ttf", "segoeuib.ttf", "seguisym.ttf"):
        if (fonts / f).exists():
            QFontDatabase.addApplicationFont(str(fonts / f))
    from app.ui import theme
    theme.apply(app)
    # 화면 밖(offscreen) 렌더링엔 기호 글꼴 대체가 없어서 ⟳ ✔ ↶ 가 네모로 나옴 → 기호 글꼴을 뒤에 붙임 (가이드 그릴 때만)
    f = app.font()
    f.setFamilies(list(theme.FONT_FAMILIES) + ["Segoe UI Symbol"])
    app.setFont(f)
    return app


def pump(app, n=6):
    for _ in range(n):
        app.processEvents()


def fake_measurement(df: np.ndarray) -> np.ndarray:
    """가상 이어폰: 저음 조금 많고, 5.5k 골·8k 피크, 12k 위 롤오프 (실제 기기 아님)."""
    from app.core.filters import Biquad, chain_response_db
    from app.core.fr import GRID, smooth
    rng = np.random.default_rng(3)
    m = df + chain_response_db([Biquad("LSC", 120, 3.0, 0.7), Biquad("PK", 5500, -4, 3),
                                Biquad("PK", 8200, 5, 4), Biquad("PK", 2500, 2.0, 1.5)], GRID)
    m[GRID > 12000] -= np.log2(GRID[GRID > 12000] / 12000) * 9
    return m + smooth(rng.normal(0, 0.5, len(GRID)), 4) + 7.0          # 측정처럼 살짝만 울퉁불퉁


def write_meas(df) -> list[str]:
    from app.core.fr import GRID
    out = []
    base = fake_measurement(df)
    for ch, tweak in (("L", 0.0), ("R", 0.4)):
        p = _TMP / f"예시 이어폰 {ch}.txt"
        y = base + tweak * np.sin(np.log2(GRID / 20))
        p.write_text("\n".join(f"{f:.4f}\t{v:.3f}" for f, v in zip(GRID, y)), encoding="utf-8")
        out.append(str(p))
    return out


# ---------------------------------------------------------------- 캡처 대상 상태 만들기
def build_window(app):
    from app.ui.main_window import MainWindow
    w = MainWindow()
    w.resize(WIN_W, WIN_H)
    w.show()
    pump(app)
    st, dt = w.state, w.device_tab
    dt.ask_meas_pick = lambda *a: -1                       # 좌우 고르기 창 대신 평균
    files = write_meas(st.df_curve)
    dt._load_files(files, source="예시 이어폰 · Squiglink 예시 사이트 [이어폰 · 장비 5128]")
    pump(app)
    return w


def fake_squig_dialog(w):
    """네트워크 없이 그린 Squiglink 창 (가짜 목록)."""
    from app.core import squig
    from app.ui.squig_dialog import SquigDialog
    sites = [{"username": "a", "name": "예시 5128 아카이브 (IEMs)", "urlType": "subdomain",
              "dbs": [{"type": "5128", "folder": "/"}, {"type": "5128", "folder": "/headphones/"}]},
             {"username": "b", "name": "예시 리뷰어 B", "urlType": "subdomain", "dbs": [{"type": "IEMs", "folder": "/"}]},
             {"username": "c", "name": "예시 리뷰어 C", "urlType": "subdomain", "dbs": [{"type": "IEMs", "folder": "/"}]},
             {"username": "d", "name": "예시 헤드폰 랩", "urlType": "subdomain", "dbs": [{"type": "Headphones", "folder": "/"}]}]
    book = [{"name": "Sample", "phones": [
        {"name": "IEM One", "file": ["Sample IEM One", "Sample IEM One deep"], "suffix": ["", "(insert: deep)"]},
        {"name": "IEM One Pro", "file": "Sample IEM One Pro"}]}]
    table = {squig.SITES_URL: sites}
    for s in sites:
        for db in s["dbs"]:
            table[f"https://{s['username']}.squig.link{db['folder']}data/phone_book.json"] = book
    import json

    def fetch(url):
        if url not in table:
            raise OSError("없음")
        return json.dumps(table[url]).encode()
    idx = squig.SquigIndex(squig.Cache(_TMP / "squig", fetch))
    idx.start()
    import time
    t0 = time.time()
    while not idx.finished and time.time() - t0 < 10:
        time.sleep(0.02)
    dlg = SquigDialog(w, w.state.rig, w.state.kind, index=idx)
    return dlg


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


# ---------------------------------------------------------------- 페이지
def page_overview(app, w):
    w.tabs.setCurrentIndex(0)
    pump(app)
    R = lambda x: widget_rect(x, w)
    return annotate(grab(w), "딸깍EQ 화면 구성", "왼쪽 단계를 ① → ④ 순서로 따라가면 EQ 가 완성돼요", [
        (R(w.nav), "단계", "① 기기 보정 → ② 개인화 → ③ 취향 → ④ 내보내기. 순서대로 하는 걸 추천하지만 "
                          "언제든 돌아가서 고칠 수 있어요."),
        (union(R(w.profile_cb), R(w.btn_save), R(w.btn_more)), "프로필",
         "이어폰·헤드폰(+팁/패드 조합)마다 따로 저장해요. ••• 에 새 프로필 · 다른 이름으로 저장 · 삭제가 있어요."),
        (union(R(w.dev_cb), R(w.vol), R(w.vol_lb)), "출력 장치 · 볼륨",
         "테스트 소리를 낼 장치와 볼륨이에요. 비교 테스트는 평소 듣는 크기로 맞춘 뒤에 하세요."),
        (union(R(w.clip_lb), R(w.btn_refit), R(w.btn_stop)), "상태 · 재계산 · 정지",
         "출력이 0dBFS 를 넘으면 빨간불이 켜져요. '필터 재계산'은 지금 설정으로 AutoEQ 를 다시 돌리고, "
         "'정지'는 나오는 소리를 멈춰요."),
    ])


def page_device(app, w):
    w.tabs.setCurrentIndex(0)
    pump(app)
    dt = w.device_tab
    R = lambda x: widget_rect(x, w)
    return annotate(grab(w), "① 기기 보정", "측정치를 타겟에 맞추는 EQ 를 자동으로 만들어요 (AutoEQ)", [
        (union(R(dt.kind_cb), R(dt.rig_cb)), "기기 종류 · 측정 장비",
         "이어폰/헤드폰, 그리고 측정치를 잰 장비(5128 등)를 먼저 고르세요. 측정치와 타겟은 반드시 같은 장비 기준이어야 해요."),
        (union(R(dt.btn_fr), R(dt.btn_target_up)), "측정치 · 타겟 불러오기",
         "'FR 업로드' 한 창에서 Squiglink 검색, PC 파일(txt/csv), 그래프 캡처(png/jpg)를 다 넣을 수 있어요. "
         "좌우 측정이 많이 다르면 믿을 만한(보다 매끄러운) 한쪽만 골라요. '타겟 업로드'는 타겟 파일이나 "
         "Squiglink 에서 고른 다른 기기의 측정을 타겟으로 삼아요."),
        (union(*[R(b) for b in dt.target_btns], R(dt.user_cb), R(dt.btn_target_folder)), "타겟 고르기",
         "이어폰은 Harman 2025 MoA Average, 헤드폰은 5128 DF(틸트 -1)가 기본이에요. C1~C4 는 연구의 청취자 그룹별 "
         "취향(평균 대비 저음·고음)이에요. 업로드한 타겟은 '내 타겟' 드롭다운에 모이고 '삭제'로 지울 수 있어요."),
        (union(R(dt.btn_fit), R(dt.fit_lb)), "AutoEQ",
         "측정치·타겟이 정해지면 자동으로 계산돼요. 설정을 바꾸거나 그래프 점을 편집했다면 이 버튼을 다시 누르세요."),
        (union(R(dt.plot), R(dt.span_cb)), "그래프",
         "검은 선 = 측정치, 빨간 점선 = 타겟, 파란 선 = 보정 결과, 회색 띠 = 취향 범위 "
         "(Harman 2025 연구에서 사람들이 고른 저음·고음 범위, 참고용). 파란 선이 빨간 점선을 따라가면 잘 된 거예요. "
         "아래 '세로 범위'로 40 / 50(기본값) / 60 dB 를 고를 수 있어요."),
        (union(R(dt.rows[0]), R(dt.rows[-1])), "파라메트릭 EQ 표",
         "계산된 필터예요. 값을 직접 고칠 수도 있고, 'EQ 저장'으로 바로 EqualizerAPO txt 를 만들 수 있어요."),
    ])


def page_squig(app, w):
    dlg = fake_squig_dialog(w)
    dlg.resize(980, 560)
    dlg.show()
    dlg.search_ed.setText("sample iem one")
    dlg.run_search()
    pump(app)
    bad = next((r for r in range(dlg.table.rowCount()) if dlg.table.item(r, 4).text() == "표시 없음"), 0)
    dlg.table.selectRow(bad)
    pump(app)
    R = lambda x: widget_rect(x, dlg)
    tbl = R(dlg.table)
    img = annotate(grab(dlg), "측정치 불러오기 (FR 업로드)", "Squiglink 사이트 검색과 PC 파일·그래프 캡처를 한 창에서 불러와요", [
        (R(dlg.search_ed), "검색",
         "기기 이름 일부만 써도 돼요 (대소문자·띄어쓰기 무시). Squiglink 공유 링크를 붙여 넣어도 찾아요."),
        (union(R(dlg.kind_cb), R(dlg.rig_cb)), "거르기",
         "종류(이어폰/헤드폰)와 장비(5128 표시/표시 없음)로 좁힐 수 있어요. 기본은 전부 보여 줘요."),
        (tbl, "결과",
         "지금 설정과 같은 종류·장비 측정이 위에 나와요. 다르거나 장비 표시가 없는 측정은 주황색이에요 — "
         "5128 을 골랐다면 5128 측정, 헤드폰이면 헤드폰 측정을 고르세요."),
        (R(dlg.note_lb), "주의 문구",
         "고른 측정이 지금 설정과 왜 안 맞는지 알려 줘요. 그래도 불러오면 한 번 더 확인해요."),
        (R(dlg.btn_load), "불러오기",
         "더블클릭해도 돼요. 측정 파일을 직접 받지 못하게 막아 둔 사이트는 '직접 받기 막힘'으로 표시돼요 — "
         "그 사이트에서 txt 를 받거나 그래프를 캡처해서 'PC에서 파일 선택'으로 넣으세요."),
        (R(dlg.btn_local), "PC에서 파일 선택",
         "측정(txt/csv)이나 그래프 캡처(png/jpg)를 넣어요. 캡처는 x축(Hz)·y축(dB) 숫자와 격자선이 보이게, "
         "한 채널(또는 평균)만 보이게 찍어 주세요 — 다음 장 참고."),
    ])
    dlg.close()
    return img


def page_points(app, w):
    w.tabs.setCurrentIndex(0)
    st, dt = w.state, w.device_tab
    st.add_target_point(160.0)
    st.move_target_point(0, 160.0, -1.5)
    i = st.add_target_point(3000.0)
    st.move_target_point(i, 3000.0, 2.5)
    st.notify("points")
    pump(app)
    f, g = st.target_points[i]
    dt.plot.set_tip(f"3k Hz  {g:+.1f} dB", f, dt._point_heights()[i])
    pump(app)
    R = lambda x: widget_rect(x, w)
    pr = R(dt.plot)
    vb = dt.plot.plotItem.vb
    pts = []
    for (pf, _), py in zip(st.target_points, dt._point_heights()):
        sp = vb.mapViewToScene(QPointF(np.log10(pf), py))
        q = dt.plot.mapFromScene(sp)
        pts.append(QRect(pr.x() + q.x() - 14, pr.y() + q.y() - 14, 28, 28))
    img = annotate(grab(w), "그래프에서 타겟 다듬기 (선택)", "타겟이 조금 아쉬우면 점을 찍어 직접 바꿀 수 있어요", [
        (pts[0].adjusted(-10, -10, 10, 10), "점 찍고 끌기",
         "그래프를 더블클릭하거나 우클릭 → '여기에 점 추가'. 점을 끌면 주변이 고무줄처럼 부드럽게 따라와요. "
         "흐린 점선은 편집 전 타겟이에요.", "l"),
        (pts[-1].adjusted(-120, -44, 120, 6), "높이 표시",
         "끄는 동안 주파수와 타겟 대비 높이가 떠요. 마음대로 바꿔도 되고, 내리는 쪽만 -12dB 까지예요.", "l"),
        (union(R(dt.points_lb), R(dt.btn_reset_points)), "되돌리기 · 리셋",
         "Ctrl+Z 되돌리기, Ctrl+Y 다시 하기. 우클릭으로 점 삭제, '점 편집 리셋'으로 모두 지워요."),
        (union(R(dt.btn_fit), R(dt.points_dirty_lb)), "AutoEQ 로 적용",
         "점을 움직이는 동안 EQ 는 그대로예요. 다 고쳤으면 AutoEQ 를 눌러야 EQ 에 들어가요."),
    ])
    dt.plot.set_tip(None)
    st.clear_target_points()
    st._points_undo, st._points_redo = [], []
    st.notify("points")
    pump(app)
    return img


def page_calibration(app, w):
    st, cal = w.state, w.cal_tab
    st.ear.gains.update({"3.5k": -2.0, "6k": -1.5})
    st.notify("ear")
    w.tabs.setCurrentIndex(1)
    pump(app)
    cal.list.setCurrentRow(2)                    # 8k 단계 시작 화면 (3.5k·6k 는 끝난 상태)
    pump(app)
    R = lambda x: widget_rect(x, w)
    cmp_area = union(R(cal.title_lb), R(cal.btn_a), R(cal.btn_b), R(cal.btn_pick_a), R(cal.btn_confirm),
                     R(cal.btn_undo), R(cal.btn_skip))
    return annotate(grab(w), "② 개인화", "내 귀가 측정 더미와 다른 고역과 좌우 밸런스를 귀로 맞춰요", [
        (R(cal.btn_seal.parentWidget()), "착용 확인",
         "먼저 이어팁을 깊게, 좌우 같은 깊이로 끼우세요. 씰 확인은 한쪽이 새거나 저음이 빠지는지 알려 줘요."),
        (R(cal.btn_sweep.parentWidget()), "피크 위치 찾기 (선택)",
         "톤을 켜고 슬라이더를 천천히 움직여요. 갑자기 커지는 곳에서 '여기 튀어요' → '적용'하면 그곳으로 단계를 옮겨요. "
         "건너뛰어도 돼요."),
        (R(cal.bal_slider.parentWidget()), "좌우 밸런스",
         "모노 노이즈가 가운데서 들리게 슬라이더를 맞추고 '다음'. 큰 쪽을 깎기만 해서 클리핑이 없어요."),
        (union(R(cal.list), R(cal.btn_reset_all)), "단계 목록",
         "이어 게인 3.5k · 6k · 8k · 10k 피크 · 초고역. 위에서부터 하나씩, 끝난 단계는 값이 표시돼요. "
         "'AutoEQ 컷 되돌리기'는 스윕으로 피크가 옮겨 갔을 때만 해요. '개인화 초기화'는 개인화 값만 지워요."),
        (cmp_area, "크기 비교",
         "낮은 소리와 높은 소리 중 어느 쪽이 더 큰지만 고르세요 (나오는 순서는 상관없어요). 음색은 신경 쓰지 마세요. "
         "Ctrl+Z 되돌리기. 기본 3바퀴(바퀴마다 다시 착용) — 결과가 갈린 단계는 그 단계만 한 바퀴 더 해요. 끝나면 바뀐 dB 를 표로 보여줘요."),
    ])


def page_preference(app, w):
    pt = w.pref_tab
    w.tabs.setCurrentIndex(2)
    pump(app)
    pt.btn_start.click()
    pump(app)
    R = lambda x: widget_rect(x, w)
    return annotate(grab(w), "③ 취향", "저음 양 → 고음 밝기 순서로, 후보를 바꿔 들으며 가장 좋은 걸 골라요", [
        (union(R(pt.src_cb), R(pt.btn_music)), "비교 소리",
         "내장 합성 믹스로도 되지만 평소 듣는 음악(WAV/FLAC/MP3)을 추가해서 하는 걸 추천해요."),
        (union(*[R(b) for b in pt.cand_btns[:4]]), "후보 듣기",
         "체감 음량은 맞춰 뒀어요. 버튼(또는 숫자 키)으로 바꿔 가며 들어 보세요.", "r"),
        (R(pt.btn_choose), "고르기",
         "가장 좋은 후보에서 '이걸로 할게요'. 단계마다 한 번이면 끝나요.", "r"),
        (R(pt.list), "결과",
         "고른 저음·고음이 그대로 타겟이 돼요. 한쪽만 다시 하려면 '저음 양' / '고음 밝기'를 누르세요."),
        (R(pt.btn_reset), "취향 초기화",
         "저음·고음을 MoA 평균으로 되돌려요. 기기 보정·개인화는 그대로예요.", "r"),
    ])


def page_export(app, w):
    ex = w.export_tab
    w.tabs.setCurrentIndex(3)
    pump(app)
    R = lambda x: widget_rect(x, w)
    return annotate(grab(w), "④ 내보내기", "프로필을 저장하고 EqualizerAPO 용 파일을 만들어요", [
        (union(R(ex.name_ed), R(ex.btn_save)), "프로필 저장",
         "기기(+팁/패드)마다 이름을 붙여 저장하세요. 다음에 위쪽 프로필 목록에서 바로 불러와요."),
        (union(R(ex.btn_preview), R(ex.chk_eq_off), *[R(c) for c in ex.layer_chks.values()], R(ex.chk_spatial),
               R(ex.chk_room)), "미리 듣기",
         "EqualizerAPO 로 들을 때와 같은 소리예요. 단계 체크를 하나씩 꺼 보면 어느 단계가 소리를 바꾸는지 비교할 수 있어요. "
         "'HRTF 크로스피드'를 켜면 스피커처럼 소리가 앞에 맺히고(가운데 음색은 그대로), '리버브 추가'로 울림도 더할 수 있어요."),
        (union(R(ex.plot), R(ex.table)), "최종 EQ",
         "모든 단계를 합친 필터와 결과 곡선이에요. 프리앰프는 클리핑이 안 나게 자동으로 정해져요."),
        (union(R(ex.text), R(ex.btn_apo), R(ex.btn_copy)), "EqualizerAPO 에 적용",
         "'EqualizerAPO용 txt 저장' → EqualizerAPO 설치 폴더 안의 config 폴더에 넣고 "
         "Configuration Editor 에서 Include 하세요. "
         "Peace 는 'Load', Wavelet 등은 GraphicEQ txt 를 쓰세요."),
        (union(*[R(c) for c in ex.rate_chks.values()], R(ex.btn_conv)), "컨볼루션 WAV",
         "PEQ 를 못 읽는 재생기용. 좌우 밸런스·프리앰프까지 들어가요. 재생 샘플레이트와 같은 파일을 쓰세요 (잘 모르겠으면 48k). "
         "리버브는 WAV 로만 저장돼요 — 크로스피드를 켜면 같이 생기는 EqualizerAPO txt 를 Include 하세요."),
    ])


def fake_capture_image() -> Path:
    """가이드용 가상 FR 그래프 캡처 (어두운 squig 풍, 실제 사이트 화면 아님)."""
    from PySide6.QtGui import QFont as _F
    from app.core.fr import GRID
    from app.core.digitize import GRID_FREQS
    W, H = 1100, 520
    img = QImage(W, H, QImage.Format.Format_RGB32)
    img.fill(QColor(24, 26, 27))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    L, R_, T, B = 60, W - 20, 30, H - 50
    lx = lambda f: L + (np.log10(f) - np.log10(20)) / 3 * (R_ - L)
    ly = lambda d: B - (d - 40) / 50 * (B - T)
    for f in GRID_FREQS:
        if 30 <= f <= 15000 and f in (30, 40, 50, 60, 80, 100, 150, 200, 300, 400, 500, 600, 800, 1000, 1500, 2000,
                                     3000, 4000, 5000, 6000, 8000, 10000, 15000):
            p.setPen(QPen(QColor(55, 55, 55), 1))
            p.drawLine(QPointF(lx(f), T), QPointF(lx(f), B))
    for d in range(40, 91, 5):
        p.setPen(QPen(QColor(48, 48, 48) if d % 10 else QColor(60, 60, 60), 1))
        p.drawLine(QPointF(L, ly(d)), QPointF(R_, ly(d)))
    p.setPen(QColor(150, 150, 150))
    p.setFont(_F("Segoe UI", 9))
    for f, t in ((20, "20Hz"), (100, "100"), (1000, "1k"), (10000, "10k"), (20000, "20kHz")):
        p.drawText(QPointF(lx(f) - 12, B + 18), t)
    for d in range(40, 91, 10):
        p.drawText(QPointF(L - 30, ly(d) + 4), str(d))
    y = fake_measurement(load_df()) + 55
    pts = [QPointF(lx(f), ly(v)) for f, v in zip(GRID, y) if f <= 20000]
    p.setPen(QPen(QColor(120, 172, 228), 3))
    for a, b in zip(pts, pts[1:]):
        p.drawLine(a, b)
    p.end()
    out = _TMP / "예시 그래프 캡처.png"
    img.save(str(out))
    return out


def load_df():
    from app.core.fr import load_on_grid
    return load_on_grid(ROOT / "assets" / "targets" / "5128" / "IEM" / "5128 DF Target.txt")


def page_capture(app, w):
    from app.ui.capture_dialog import CaptureDialog
    dlg = CaptureDialog(w, str(fake_capture_image()), "meas")
    dlg.resize(1000, 760)
    dlg.show()
    pump(app)
    R = lambda x: widget_rect(x, dlg)
    img = annotate(grab(dlg), "그래프 캡처를 측정치로 (선택)", "측정 파일이 없을 때 FR 그래프 스크린샷(png/jpg)을 읽어 측정치로 바꿔요", [
        (R(dlg.view), "자동으로 읽기",
         "격자선으로 주파수·dB 축을 찾고 선을 따라가요. 원본 위에 점선으로 읽어 낸 선을 겹쳐 보여 주니 "
         "원래 선과 겹치는지 확인하세요. 밝은 배경·어두운 배경 그래프 모두 돼요."),
        (union(*[R(c) for c in dlg.cand_chks]), "선 고르기",
         "그래프에 선이 여러 개면 읽을 선 하나를 고르세요. 좌우(L/R)는 한 채널만 또는 평균만 보이게 캡처하는 게 좋아요."),
        (R(dlg.step_cb), "가로 격자 한 칸",
         "그래프 왼쪽 dB 숫자를 보고 격자선 한 칸이 몇 dB 인지 확인하세요. 숫자가 두 칸마다 붙은 그래프도 있어요."),
        (R(dlg.btn_manual), "축 직접 맞추기",
         "주파수 축을 잘못 읽었으면 세로 격자선 두 개를 클릭하고 주파수를 고르세요. 가까운 격자선에 붙어서 조금 빗나가도 괜찮아요."),
        (R(dlg.btn_ok), "불러오기",
         "읽어 낸 측정치로 AutoEQ 를 해요. 선이 그래프 밖으로 나가 잘린 구간이 있으면 주황색으로 알려 줘요."),
    ])
    dlg.close()
    return img


# ---------------------------------------------------------------- 메인
def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs" / "guide"
    out.mkdir(parents=True, exist_ok=True)
    app = make_app()
    w = build_window(app)
    pages = [("01_화면구성", page_overview), ("02_기기보정", page_device), ("03_Squiglink검색", page_squig),
             ("04_타겟다듬기", page_points), ("05_개인화", page_calibration), ("06_취향", page_preference),
             ("07_내보내기", page_export), ("08_그래프캡처", page_capture)]
    for name, fn in pages:
        img = fn(app, w)
        path = out / f"{name}.png"
        img.save(str(path))
        print("저장:", path, f"{img.width()}x{img.height()}")


if __name__ == "__main__":
    main()
