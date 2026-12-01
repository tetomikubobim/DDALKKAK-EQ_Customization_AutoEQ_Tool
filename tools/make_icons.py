"""
앱 아이콘 만들기: icon.png (정사각, 투명 배경) →
- PC: assets/ui/icon.png (창 아이콘) · assets/ui/icon.ico (exe, 16~256px)
- 안드로이드(경로를 주면): 적응형 아이콘 전경 PNG (432px, 안전 영역 안) + mipmap-anydpi-v26/ic_launcher.xml
실행: python tools/make_icons.py [원본.png] [--android <안드로이드 저장소 경로>]
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
ANDROID_BG = "#1F3C88"          # 짙은 파란색
FG_PX = 432                     # 적응형 아이콘 전경 108dp @ xxxhdpi
FG_CONTENT = 0.66               # 안전 영역(지름 66dp/108dp) 안에 그림이 들어가게


def _qt():
    from PySide6.QtGui import QGuiApplication
    return QGuiApplication.instance() or QGuiApplication([])


def _png_bytes(img) -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(ba.data())


def _scaled(src, n: int):
    from PySide6.QtCore import Qt
    return src.scaled(n, n, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)


def write_ico(src, path: Path):
    """PNG 압축 항목을 담은 ICO (Vista 이후 지원)."""
    imgs = [_png_bytes(_scaled(src, n)) for n in ICO_SIZES]
    head = struct.pack("<HHH", 0, 1, len(imgs))
    off = 6 + 16 * len(imgs)
    dirs, data = b"", b""
    for n, png in zip(ICO_SIZES, imgs):
        dirs += struct.pack("<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(png), off + len(data))
        data += png
    path.write_bytes(head + dirs + data)


def write_android(src, repo: Path):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter
    res = repo / "app" / "src" / "main" / "res"
    fg = QImage(FG_PX, FG_PX, QImage.Format.Format_ARGB32)
    fg.fill(Qt.GlobalColor.transparent)
    n = int(FG_PX * FG_CONTENT)
    s = _scaled(src, n)
    p = QPainter(fg)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.drawImage((FG_PX - s.width()) // 2, (FG_PX - s.height()) // 2, s)
    p.end()
    (res / "drawable-nodpi").mkdir(parents=True, exist_ok=True)
    fg.save(str(res / "drawable-nodpi" / "ic_launcher_fg.png"))
    (res / "values").mkdir(parents=True, exist_ok=True)
    (res / "values" / "ic_launcher_bg.xml").write_text(
        f'<?xml version="1.0" encoding="utf-8"?>\n<resources>\n    <color name="ic_launcher_bg">{ANDROID_BG}</color>\n</resources>\n',
        encoding="utf-8")
    (res / "mipmap-anydpi-v26").mkdir(parents=True, exist_ok=True)
    xml = ('<?xml version="1.0" encoding="utf-8"?>\n'
           '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
           '    <background android:drawable="@color/ic_launcher_bg" />\n'
           '    <foreground android:drawable="@drawable/ic_launcher_fg" />\n'
           '    <monochrome android:drawable="@drawable/ic_eq_mono" />\n'
           '</adaptive-icon>\n')
    for name in ("ic_launcher.xml", "ic_launcher_round.xml"):
        (res / "mipmap-anydpi-v26" / name).write_text(xml, encoding="utf-8")
    print("안드로이드:", res)


def main(argv: list[str]):
    src_path = ROOT / "icon.png"
    android = None
    it = iter(argv)
    for a in it:
        if a == "--android":
            android = Path(next(it))
        else:
            src_path = Path(a)
    _qt()
    from PySide6.QtGui import QImage
    src = QImage(str(src_path))
    if src.isNull():
        raise SystemExit(f"이미지를 못 열었어요: {src_path}")
    if src.width() != src.height():
        raise SystemExit("정사각형 이미지여야 해요")
    out = ROOT / "assets" / "ui"
    _scaled(src, 256).save(str(out / "icon.png"))
    write_ico(src, out / "icon.ico")
    print("PC:", out / "icon.png", out / "icon.ico")
    if android:
        write_android(src, android)
        write_state_images(android)
        write_notification(src, android)


STAT_PX = 96            # 상태 표시줄 아이콘 24dp @ xxxhdpi


def write_notification(src, repo: Path):
    """
    상태 표시줄 작은 아이콘: 시스템이 알파만 써서 한 색으로 칠함 → 얼굴 실루엣에서 어두운 선(외곽선·눈)을
    비워 윤곽이 보이게. (알림 본문 그림은 켜짐/꺼짐 그림을 그대로 씀)
    """
    import numpy as np
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    res = repo / "app" / "src" / "main" / "res"
    s = src.scaled(STAT_PX, STAT_PX, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    s = s.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = s.width(), s.height()
    a = np.frombuffer(s.constBits(), np.uint8, count=s.bytesPerLine() * h).reshape(h, s.bytesPerLine())[:, :w * 4]
    a = a.reshape(h, w, 4).astype(float)
    lum = (0.299 * a[:, :, 0] + 0.587 * a[:, :, 1] + 0.114 * a[:, :, 2]) / 255
    keep = np.clip((lum - 0.25) / 0.2, 0, 1)            # 어두운 선은 비움 (부드럽게)
    out = np.zeros((h, w, 4), np.uint8)
    out[:, :, :3] = 255
    out[:, :, 3] = (a[:, :, 3] * keep).astype(np.uint8)
    img = QImage(out.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
    (res / "drawable-xxxhdpi").mkdir(parents=True, exist_ok=True)
    img.save(str(res / "drawable-xxxhdpi" / "ic_stat_face.png"))
    print("안드로이드: 알림 아이콘")


# EQ 탭 맨 위 그림 (켜짐 / 꺼짐). 원본(1254px, 2MB)을 앱 크기에 맞게 줄임
STATE_IMAGES = {"eq_on.png": "eq 켜졌을 때.png", "eq_off.png": "eq 꺼졌을 때.png"}
STATE_PX = 640


def clear_black_bg(img, thresh: int = 24, min_blob: int = 2000, fringe: int = 70):
    """
    검은 배경 → 투명. 거의 검은(≤thresh) 덩어리 중 가장자리에 닿거나 큰(≥min_blob px, 머리카락 사이 빈틈 등) 것만 지움
    — 캐릭터의 가는 검은 선·눈동자는 덩어리가 작아서 그대로. 지운 곳 바로 옆의 어두운 테(검정과 섞인 경계)는 밝기만큼 반투명.
    """
    import numpy as np
    from scipy import ndimage
    from PySide6.QtGui import QImage
    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = img.width(), img.height()
    a = np.frombuffer(img.constBits(), np.uint8, count=img.bytesPerLine() * h).reshape(h, img.bytesPerLine())[:, :w * 4]
    a = a.reshape(h, w, 4).copy()
    mx = a[:, :, :3].max(axis=2).astype(int)
    lab, n = ndimage.label(mx <= thresh)
    sizes = ndimage.sum(np.ones_like(mx), lab, range(1, n + 1))
    edge = set(np.unique(np.concatenate([lab[0], lab[-1], lab[:, 0], lab[:, -1]]))) - {0}
    kill = [i + 1 for i in range(n) if (i + 1) in edge or sizes[i] >= min_blob]
    bg = np.isin(lab, kill)
    near = ndimage.binary_dilation(bg, iterations=2) & ~bg & (mx < fringe)
    a[bg, 3] = 0
    k = (mx[near] - thresh).clip(0) / (fringe - thresh)
    a[near, 3] = (a[near, 3] * k).astype(np.uint8)
    # 반투명이 된 경계는 검정이 섞인 만큼 색을 되돌림 (어두운 테 방지)
    for c in range(3):
        ch = a[:, :, c].astype(float)
        ch[near] = np.minimum(255, ch[near] / np.maximum(k, 0.05))
        a[:, :, c] = ch.astype(np.uint8)
    out = QImage(a.data, w, h, w * 4, QImage.Format.Format_RGBA8888)
    return out.copy()


def write_state_images(repo: Path):
    from PySide6.QtGui import QImage
    res = repo / "app" / "src" / "main" / "res" / "drawable-nodpi"
    res.mkdir(parents=True, exist_ok=True)
    for dst, name in STATE_IMAGES.items():
        p = ROOT / name
        if not p.exists():
            continue
        img = QImage(str(p))
        if not img.hasAlphaChannel() or (img.pixel(0, 0) >> 24) == 0xFF:
            img = clear_black_bg(img)
        feather_edges(_scaled(img, STATE_PX)).save(str(res / dst))
        print("안드로이드:", res / dst)


def feather_edges(img, frac: float = 0.14):
    """
    가장자리까지 꽉 찬 부분(꺼짐 그림의 이불 등)이 회색 알림 배경 위에서 사각형으로 잘려 보이지 않게,
    네 가장자리에서 frac 만큼 안쪽까지 알파를 부드럽게 0 으로.
    """
    import numpy as np
    from PySide6.QtGui import QImage
    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = img.width(), img.height()
    a = np.frombuffer(img.constBits(), np.uint8, count=img.bytesPerLine() * h).reshape(h, img.bytesPerLine())[:, :w * 4]
    a = a.reshape(h, w, 4).copy()
    yy, xx = np.mgrid[0:h, 0:w]
    d = np.minimum(np.minimum(xx, w - 1 - xx) / (w * frac), np.minimum(yy, h - 1 - yy) / (h * frac)).clip(0, 1)
    k = d * d * (3 - 2 * d)                                    # smoothstep
    a[:, :, 3] = (a[:, :, 3] * k).astype(np.uint8)
    return QImage(a.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()


if __name__ == "__main__":
    main(sys.argv[1:])
