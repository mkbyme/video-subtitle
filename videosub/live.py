"""Lồng tiếng trong khi render: chọn câu cần đọc trước theo vị trí đang xem và xếp dần các câu đã đọc."""
from __future__ import annotations

import threading
from pathlib import Path

from . import srt, timeline
from .srt import Cue


class Picker:
    """Phát câu cần đọc: từ vị trí đang xem trở đi, hết thì quay lại phần đầu. Câu trùng lời chỉ phát một lần."""

    def __init__(self, cues: list[Cue], position: float = 0.0):
        self.cues = cues
        self.order = sorted(range(len(cues)), key=lambda i: cues[i].start)
        self.groups: dict[str, list[int]] = {}
        for i, c in enumerate(cues):
            self.groups.setdefault(srt.spoken(c.text), []).append(i)
        self._lock = threading.Lock()
        self._taken: set[str] = set()
        self.seek(position)

    def index(self, position: float) -> int:
        """Vị trí trong `order` của câu đầu tiên chưa hết ở giây này."""
        return next((n for n, i in enumerate(self.order) if self.cues[i].end > position * 1000), len(self.order))

    def seek(self, position: float) -> None:
        at = self.index(position)
        with self._lock:
            self._queue = iter(self.order[at:] + self.order[:at])

    def take(self) -> str | None:
        with self._lock:
            for i in self._queue:
                text = srt.spoken(self.cues[i].text)
                if text not in self._taken:
                    self._taken.add(text)
                    return text
        return None


class Live:
    def __init__(self, cues: list[Cue], duration: float, mode: str, max_speed: float, position: float = 0.0):
        self.cues, self.duration, self.mode, self.max_speed = cues, duration, mode, max_speed
        self.picker = Picker(cues, position)
        self.job = None
        self._lock = threading.RLock()
        self._clips: list[Path | None] = [None] * len(cues)
        self._lengths: list[int | None] = [None if srt.readable(c.text) else 0 for c in cues]   # None: chưa đọc
        self._sr = 0
        self.gen = 0
        self._restart(position)

    def _restart(self, position: float) -> None:
        self._begin = self.picker.index(position)
        self._cursor = 0
        self._placed: list[timeline.Placement] = []

    def seek(self, position: float) -> None:
        self.picker.seek(position)
        with self._lock:
            self.gen += 1   # xếp lại từ điểm mới; các câu đã phát hành của lượt trước không còn dùng
            self._restart(position)
            self._advance()

    def add(self, ids: list[int], path: Path | None) -> None:
        """Nhận clip vừa đọc xong. Gọi được từ luồng khác với seek và state."""
        length = 0
        if path:
            x, sr = timeline.load_clip(path)
            length = len(x)
        with self._lock:
            if path:
                self._sr = sr
            for i in ids:
                self._clips[i], self._lengths[i] = path, length
            self._advance()

    def _advance(self) -> None:
        if not self._sr:
            return
        new, self._begin = timeline.plan_ready(self.cues, self._lengths, self.picker.order, self._begin, self._cursor,
                                               self._sr, round(self.duration * self._sr), self.mode, self.max_speed)
        self._placed += new
        if new:
            self._cursor = new[-1].at + new[-1].length

    def state(self, gen: int, after: int) -> dict:
        """Các câu nghe được, bỏ `after` câu mà trình duyệt đã có nếu vẫn là lượt `gen`."""
        with self._lock:
            order, skip = self.picker.order, after if gen == self.gen else 0
            if self._begin >= len(order):
                ready = self.duration
            else:
                ready = self.cues[order[self._begin]].start / 1000
                if self._sr:
                    ready = max(ready, self._cursor / self._sr)
            return {"gen": self.gen, "after": skip, "ready": min(ready, self.duration),
                    "clips": [{"at": p.at / self._sr, "length": p.length / self._sr} for p in self._placed[skip:]]}

    def clip(self, gen: int, n: int):
        """(mẫu âm thanh, sample rate) của câu thứ n đã xếp; None nếu lượt đó không còn."""
        with self._lock:
            if gen != self.gen or not 0 <= n < len(self._placed):
                return None
            p = self._placed[n]
            path, sr = self._clips[p.cue], self._sr
        return timeline.shape(timeline.load_clip(path)[0], sr, p), sr
