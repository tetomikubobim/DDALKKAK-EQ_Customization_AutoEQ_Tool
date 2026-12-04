"""탭들이 같이 쓰는 재생 도우미 (엔진 + 음량 맞춤)."""
from __future__ import annotations

import numpy as np
from PySide6.QtWidgets import QMessageBox

from ..audio.engine import AudioEngine
from ..audio.loudness import safe_gains, common_gain, equal_loudness_gains
from ..audio.sources import excerpt


class Playback:
    def __init__(self, engine: AudioEngine, parent_widget=None):
        self.engine = engine
        self.parent = parent_widget
        self._src_id = None
        self._src_ref = None      # 음량 계산용 구간
        self.loudness_match = True
        self.owner = None         # 지금 재생을 쥐고 있는 탭
        self.applied_db = 0.0     # 지금 걸린 자동 프리앰프(+음량 맞춤) 게인, dB
        self.listen_spl = 75.0    # 등청감 맞춤에 쓰는 청취 레벨 가정 (dB SPL)
        self._src_full = None
        self.listeners = []
        self.channel_provider = None   # () -> (L 체인, R 체인) | None — 좌우 밸런스 (MainWindow 가 연결)

    def _ensure(self) -> bool:
        if self.engine.playing:
            return True
        try:
            self.engine.start()
            return True
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self.parent, "재생 실패",
                                f"오디오 장치를 열 수 없어요.\n{e}\n\n출력 장치를 바꿔 보세요.")
            return False

    def set_source(self, key: str, x: np.ndarray, restart: bool = False, lead_s: float = 0.0):
        """lead_s: 반복 소리 끝의 쉼 안에서 이만큼 앞부터 재생 → 이전 소리를 줄이고 잠깐 쉰 뒤 처음부터."""
        start = max(0, len(x) - int(self.engine.sr * lead_s)) if lead_s > 0 else 0
        if key != self._src_id:
            self._src_id = key
            self._src_ref = excerpt(x, 10.0)
            self._src_full = x
            self.engine.set_source(x, restart=True, start=start)
        elif restart:
            self.engine.rewind(start)

    def set_tone(self, key: str, tone):
        """톤 제너레이터를 소리로 (공진 찾기). 음량 맞춤 없이 (play_chain(match=False))."""
        self._src_id = key
        self._src_ref = None
        self._src_full = None
        self.engine.set_tone(tone)

    def _gains(self, sos_list, match=True) -> list[float]:
        """
        match=False   : 음량 맞춤 없이 모두 같은 게인 (피크 A/B — 필터 차이가 그대로 들려야 함)
        match="equal" : 등청감 곡선(ISO 226) 기준 체감 음량 맞춤 (그룹 비교 A/B)
        match=True    : K-가중 음량 맞춤
        """
        if match == "equal" and self._src_ref is not None:
            g = equal_loudness_gains(self._src_ref, sos_list, self.listen_spl)
        elif match and match != "equal":
            g = safe_gains(self._src_ref, sos_list, self.loudness_match)
        else:
            g = [common_gain(sos_list)] * len(sos_list)
        self.applied_db = float(20 * np.log10(max(g[0], 1e-9)))
        return g

    def _ch(self, ch):
        """ch: "auto" = 지금 좌우 밸런스, None/False = 없음, (L, R) = 그대로."""
        if isinstance(ch, str):
            return self.channel_provider() if self.channel_provider else None
        return ch or None

    def play_chain(self, owner, sos: np.ndarray, match: bool = True, ch="auto", gain_db: float | None = None) -> bool:
        """gain_db: 게인을 직접 정함 (내보내기 미리 듣기: 크로스피드 여유·EQ 끄기 음량 맞춤)."""
        self._claim(owner)
        if gain_db is not None:
            g = 10 ** (gain_db / 20)
            self.applied_db = float(gain_db)
        else:
            (g,) = self._gains([sos], match)
        self.engine.set_chain(sos, g, self._ch(ch))
        return self._ensure()

    def play_ab(self, owner, sos_a: np.ndarray, sos_b: np.ndarray, start: str = "A",
                match: bool = True, ch="auto") -> tuple[int, int] | None:
        self._claim(owner)
        ga, gb = self._gains([sos_a, sos_b], match)
        slots = self.engine.set_ab(sos_a, ga, sos_b, gb, start, self._ch(ch))
        return slots if self._ensure() else None

    def prepare_multi(self, owner, sos_list: list, match="equal", ch="auto"):
        """여러 후보를 오가며 듣기: 체인들과 (함께 맞춘) 음량 게인을 기억. 소리는 play_multi 로."""
        self._claim(owner)
        self._multi = (list(sos_list), self._gains(list(sos_list), match), self._ch(ch))

    def play_multi(self, owner, i: int) -> bool:
        """prepare_multi 로 넣은 i 번째 후보로 크로스페이드 (곡 위치는 그대로)."""
        multi = getattr(self, "_multi", None)
        if multi is None or not 0 <= i < len(multi[0]):
            return False
        self._claim(owner)
        sos, g, ch = multi
        self.engine.set_chain(sos[i], g[i], ch)
        return self._ensure()

    @property
    def source_key(self):
        return self._src_id

    def seek(self, sec: float):
        self.engine.seek(sec)

    def select(self, slot: int):
        self.engine.select(slot)

    def stop(self):
        self.engine.stop()
        self.engine.clip_count = 0
        self.owner = None
        for fn in self.listeners:
            fn(None)

    def _claim(self, owner):
        if self.owner is not owner:
            self.owner = owner
            for fn in self.listeners:
                fn(owner)

    @property
    def playing(self) -> bool:
        return self.engine.playing
