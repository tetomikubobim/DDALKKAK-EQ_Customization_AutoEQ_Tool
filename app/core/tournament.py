"""취향 프리셋 토너먼트: 지금 챔피언 vs 다음 도전자 A/B."""
from __future__ import annotations

import random


class Tournament:
    """후보 n 개 중 하나 고르기. 지금 챔피언 vs 다음 도전자."""

    def __init__(self, n: int, rng: random.Random | None = None):
        self._rng = rng or random.Random()
        order = list(range(n))
        self._rng.shuffle(order)
        self.champs = [order[0]]
        self.queue = order[1:]
        self.tie_pass = 0
        self.rounds = 0
        self.done = n <= 1
        self.history: list[tuple[int, int, str]] = []
        self._snapshots: list[tuple] = []
        self.pair = (0, 0)
        self._make_pair()

    def _make_pair(self):
        if self.done:
            self.pair = (self.champs[0], self.champs[0])
            return
        a, b = self.champs[0], self.queue[0]
        self.pair = (a, b) if self._rng.random() < 0.5 else (b, a)

    def _state(self):
        return (list(self.champs), list(self.queue), self.tie_pass, self.rounds, self.done, self.pair)

    def choose(self, which: str):
        """which: 'A' | 'B' | 'same'"""
        if self.done:
            return
        self._snapshots.append(self._state())
        self.history.append((self.pair[0], self.pair[1], which))
        self.rounds += 1
        challenger = self.queue.pop(0)
        if which == "same":
            self.champs.append(challenger)
        else:
            winner = self.pair[0] if which == "A" else self.pair[1]
            if winner == challenger:
                self.champs = [challenger]
        if not self.queue:
            if len(self.champs) > 1 and self.tie_pass == 0:
                # 비슷했던 것끼리 한 번 더
                self.tie_pass = 1
                self.queue = self.champs[1:]
                self.champs = self.champs[:1]
            else:
                self.done = True
        self._make_pair()

    def can_undo(self) -> bool:
        return bool(self._snapshots)

    def undo(self) -> bool:
        if not self._snapshots:
            return False
        self.champs, self.queue, self.tie_pass, self.rounds, self.done, self.pair = self._snapshots.pop()
        self.history.pop()
        return True

    @property
    def winner(self) -> int:
        return self.champs[0]

    @property
    def total(self) -> int:
        return self.rounds + len(self.queue)
