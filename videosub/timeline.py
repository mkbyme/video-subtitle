"""Xếp clip đọc vào timeline và ghi track dài đúng bằng video."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf

from .srt import Cue

MODES = ("speed_push", "speed_cut", "push", "auto")
AUTO_MAX = 3.0
SAME_START_MS = 100


@dataclass
class Placement:
    cue: int          # vị trí trong danh sách cue
    at: int           # mẫu bắt đầu
    length: int       # số mẫu ghi ra
    speed: float = 1.0
    shift: float = 0.0  # giây bị lùi so với phụ đề
    cut: float = 0.0    # giây (sau tăng tốc) bị cắt
    flags: list[str] = field(default_factory=list)


def _starts(cues: list[Cue], order: list[int], lengths: list[int], sr: int, total: int) -> list[int]:
    """Mốc bắt đầu theo mẫu. Các câu cùng mốc (hai người nói) chia nhau khung theo độ dài clip."""
    starts = [round(cues[i].start * sr / 1000) for i in order]
    a = 0
    while a < len(order):
        b = a + 1
        while b < len(order) and cues[order[b]].start - cues[order[a]].start < SAME_START_MS:
            b += 1
        if b - a > 1:
            limit = starts[b] if b < len(order) else total
            limit = min(limit, max(round(cues[i].end * sr / 1000) for i in order[a:b]))
            window, weight = max(0, limit - starts[a]), sum(lengths[i] for i in order[a:b]) or 1
            pos = 0
            base = starts[a]
            for k in range(a, b):
                starts[k] = base + window * pos // weight
                pos += lengths[order[k]]
        a = b
    return starts


def plan(cues: list[Cue], lengths: list[int], sr: int, total: int, mode: str, max_speed: float = 1.5,
         cursor: int = 0) -> list[Placement]:
    """lengths[i] là số mẫu của clip i (0 = không đọc). Kết quả không chồng nhau, nằm trong [cursor, total]."""
    if mode not in MODES:
        raise ValueError(mode)
    order = sorted((i for i in range(len(cues)) if lengths[i] > 0), key=lambda i: cues[i].start)
    starts = _starts(cues, order, lengths, sr, total)
    out: list[Placement] = []
    for n, i in enumerate(order):
        want, length = starts[n], lengths[i]
        at = max(want, cursor)
        if at >= total:
            out.append(Placement(i, total, 0, cut=length / sr, flags=["outside"]))
            continue
        limit = min(starts[n + 1] if n + 1 < len(order) else total, total)
        if mode == "auto":
            end = round(cues[i].end * sr / 1000)
            limit, ceiling = min(limit, end) if end > want else limit, AUTO_MAX
        else:
            ceiling = 1.0 if mode == "push" else max(1.0, max_speed)
        room = limit - at
        speed = min(ceiling, max(1.0, length / room)) if room > 0 else ceiling
        # Làm tròn xuống khi câu vừa khung, để không lấn 1 mẫu sang câu sau.
        new = length if speed == 1.0 else max(1, int(length / speed + 1e-6))
        p = Placement(i, at, new, round(speed, 3), (at - want) / sr)
        hard = min(limit, total) if mode == "speed_cut" else total
        if at + new > hard:
            p.length = max(0, hard - at)
            p.cut = (new - p.length) / sr
        if p.speed > 1.3:
            p.flags.append("fast")
        if p.shift > 0.05:
            p.flags.append("shifted")
        if p.cut > 0.02:
            p.flags.append("cut")
        out.append(p)
        cursor = at + p.length
    return out


def plan_ready(cues: list[Cue], lengths: list[int | None], order: list[int], begin: int, cursor: int, sr: int, total: int,
               mode: str, max_speed: float = 1.5) -> tuple[list[Placement], int]:
    """Xếp tiếp các câu đã đọc liền nhau từ order[begin], dừng trước câu chưa đọc (length None).
    Trả về (các câu xếp thêm, begin mới). Gọi dần tới hết cho cùng kết quả với plan()."""
    spoken = []   # vị trí trong order của các câu có tiếng
    pending = False
    for n in range(begin, len(order)):
        length = lengths[order[n]]
        if length != 0:
            spoken.append(n)
        if length is None:
            pending = True
            break
    if not pending:
        picked, begin = spoken, len(order)
    else:
        # Nhóm câu cùng mốc chia khung theo độ dài của cả nhóm nên phải chờ đủ. Câu đầu nhóm vẫn đưa vào
        # để câu trước nó biết phải dừng ở đâu; độ dài của nó không ảnh hưởng gì.
        head = spoken[0]
        for n in spoken:
            if cues[order[n]].start - cues[order[head]].start >= SAME_START_MS:
                head = n
        picked, begin = [n for n in spoken if n <= head], head
    ids = [order[n] for n in picked]
    placed = plan([cues[i] for i in ids], [lengths[i] or 1 for i in ids], sr, total, mode, max_speed, cursor)
    if pending:
        placed.pop()
    for p in placed:
        p.cue = ids[p.cue]
    return placed, begin


def load_clip(path: Path) -> tuple[np.ndarray, int]:
    """Đọc clip, bỏ khoảng lặng đầu/cuối (chừa 30 ms) để câu dễ vừa khung."""
    x, sr = sf.read(path, dtype="float32", always_2d=False)
    loud = np.flatnonzero(np.abs(x) > 0.004)
    if not loud.size:
        return x[:0], sr
    pad = int(sr * 0.03)
    return x[max(0, loud[0] - pad): loud[-1] + pad + 1], sr


def stretch(x: np.ndarray, sr: int, speed: float) -> np.ndarray:
    """Tăng tốc, giữ cao độ. atempo trên 2x bỏ mẫu, nên nối nhiều tầng."""
    stages = []
    while speed > 2.0:
        stages.append(2.0)
        speed /= 2.0
    stages.append(speed)
    fmt = ["-f", "f32le", "-ar", str(sr), "-ac", "1"]
    r = subprocess.run(["ffmpeg", "-v", "error", *fmt, "-i", "pipe:0", "-af",
                        ",".join(f"atempo={s:.6f}" for s in stages), *fmt, "pipe:1"],
                       input=x.astype("<f4").tobytes(), capture_output=True, check=True)
    return np.frombuffer(r.stdout, dtype="<f4").copy()


def _fade(x: np.ndarray, sr: int, out_ms: int) -> np.ndarray:
    x = x.copy()
    n = min(len(x), sr * 5 // 1000)
    x[:n] *= np.linspace(0, 1, n, dtype=np.float32)
    n = min(len(x), sr * out_ms // 1000)
    if n:
        x[-n:] *= np.linspace(1, 0, n, dtype=np.float32)
    return x


def shape(x: np.ndarray, sr: int, p: Placement) -> np.ndarray:
    """Clip đã chỉnh tốc độ, cắt và làm mượt hai đầu theo cách xếp."""
    if p.speed > 1.0:
        x = stretch(x, sr, p.speed)
    return np.clip(_fade(x[:p.length], sr, 30 if p.cut else 5), -0.98, 0.98)


def write_track(path: Path, placements: list[Placement], load: Callable[[int], np.ndarray], sr: int, total: int,
                progress: Callable[[int], None] = lambda n: None) -> None:
    """Ghi tuần tự, không giữ cả track trong RAM. File có đúng `total` mẫu."""
    with sf.SoundFile(path, "w", sr, 1, "PCM_16", format="WAV") as f:
        pos = 0

        def silence(until: int) -> None:
            nonlocal pos
            while pos < until:
                n = min(until - pos, sr * 10)
                f.write(np.zeros(n, dtype=np.float32))
                pos += n

        for n, p in enumerate(placements):
            progress(n)
            if not p.length:
                continue
            silence(p.at)
            x = shape(load(p.cue), sr, p)
            f.write(x)
            pos += len(x)
        silence(total)
        assert pos == total, (pos, total)
