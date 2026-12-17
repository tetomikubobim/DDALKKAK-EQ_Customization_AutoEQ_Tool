"""
알림창을 소리 없이.

Windows 에서 Qt 는 알림창(QMessageBox)이 뜰 때 아이콘 종류(정보·경고·오류)에 맞춰 시스템 소리를 냄.
EQ 앱은 프리앰프 때문에 시스템 볼륨을 크게 올려 두는 경우가 많아서 그 소리가 아주 크게 남.
→ information / warning / critical / question 을 바꿔 끼움: 같은 아이콘 그림을 쓰되(setIconPixmap)
  '아이콘 종류'는 비워 둬서 소리 없음. 모양·버튼·반환값은 원래와 같음.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QStyle, QApplication

_ICON = {
    "information": QStyle.StandardPixmap.SP_MessageBoxInformation,
    "warning": QStyle.StandardPixmap.SP_MessageBoxWarning,
    "critical": QStyle.StandardPixmap.SP_MessageBoxCritical,
    "question": QStyle.StandardPixmap.SP_MessageBoxQuestion,
}
_DEFAULT_BUTTONS = {
    "information": QMessageBox.StandardButton.Ok,
    "warning": QMessageBox.StandardButton.Ok,
    "critical": QMessageBox.StandardButton.Ok,
    "question": QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
}
_installed = False


def quiet_box(kind: str, parent, title: str, text: str, buttons=None,
              defaultButton=QMessageBox.StandardButton.NoButton) -> QMessageBox.StandardButton:
    box = QMessageBox(parent)
    box.setWindowTitle(title)
    box.setTextFormat(Qt.TextFormat.PlainText)      # 파일 · 곡 이름이 HTML 로 읽히지 않게
    box.setText(text)
    box.setStandardButtons(buttons if buttons is not None else _DEFAULT_BUTTONS[kind])
    if defaultButton != QMessageBox.StandardButton.NoButton:
        box.setDefaultButton(defaultButton)
    style = box.style() or QApplication.style()
    size = style.pixelMetric(QStyle.PixelMetric.PM_MessageBoxIconSize, None, box)
    box.setIconPixmap(style.standardIcon(_ICON[kind], None, box).pixmap(size, size))   # 그림만 — 소리 없음
    box.exec()
    clicked = box.clickedButton()
    if clicked is None:
        return QMessageBox.StandardButton.NoButton
    return box.standardButton(clicked)


def install():
    """앱 시작 때 한 번: QMessageBox 정적 함수들을 소리 없는 것으로."""
    global _installed
    if _installed:
        return
    _installed = True
    for kind in _ICON:
        def f(parent, title, text, buttons=None, defaultButton=QMessageBox.StandardButton.NoButton, _k=kind):
            return quiet_box(_k, parent, title, text, buttons, defaultButton)
        setattr(QMessageBox, kind, staticmethod(f))
