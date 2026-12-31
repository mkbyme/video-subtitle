"""Đọc/ghi SRT, giữ nguyên index, mốc thời gian và ngắt dòng.

Không dùng apps/srt_speech.parse_srt của VieNeu vì hàm đó đánh lại index và gộp dòng.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

_T = r"(\d{1,3}):(\d{1,2}):(\d{1,2})[,.](\d{1,3})"
_TIMING = re.compile(rf"^\s*{_T}\s*-->\s*{_T}")
_TAG = re.compile(r"</?[a-zA-Z][^>]*>|\{\\[^}]*\}")


@dataclass
class Cue:
    index: int
    start: int  # ms
    end: int
    text: str

    def dict(self) -> dict:
        return asdict(self)


def _ms(h: str, m: str, s: str, f: str) -> int:
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(f.ljust(3, "0"))


def stamp(ms: int) -> str:
    s, ms = divmod(ms, 1000)
    return f"{s // 3600:02}:{s // 60 % 60:02}:{s % 60:02},{ms:03}"


def parse(text: str) -> list[Cue]:
    lines = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    hits = [(i, m) for i, line in enumerate(lines) if (m := _TIMING.match(line))]
    # Dòng số ngay trên dòng thời gian là index.
    has_index = [i > 0 and lines[i - 1].strip().isdigit() for i, _ in hits]
    cues = []
    for n, (i, m) in enumerate(hits):
        stop = len(lines)
        if n + 1 < len(hits):
            stop = hits[n + 1][0] - (1 if has_index[n + 1] else 0)
        body = "\n".join(s for line in lines[i + 1:stop] if (s := line.strip()))
        g = m.groups()
        cues.append(Cue(int(lines[i - 1]) if has_index[n] else n + 1, _ms(*g[:4]), _ms(*g[4:]), body))
    return cues


def dump(cues: list[Cue]) -> str:
    return "\n".join(f"{c.index}\n{stamp(c.start)} --> {stamp(c.end)}\n{c.text}\n" for c in cues)


def spoken(text: str) -> str:
    """Nội dung để đọc: bỏ thẻ định dạng, gộp dòng."""
    return re.sub(r"\s+", " ", _TAG.sub("", text).replace("♪", " ")).strip()


_FORMAT = r"</?(?:i|b|u|s|font)\b[^<>]*>|\{\\[^{}]*\}"  # thẻ của phụ đề: <i>, <font …>, {\an8}
_EDGE_FORMAT = re.compile(rf"((?:{_FORMAT}|\s)*)(.*?)((?:{_FORMAT}|\s)*)", re.S | re.I)
INNER_TAG = re.compile(r"(</?(?:i|b|u|s|font)\b[^<>]*>)", re.I)


def split_format(line: str) -> tuple[str, str, str]:
    """(thẻ đầu dòng, phần cần dịch, thẻ cuối dòng). Thẻ mở/đóng cặp với thẻ nằm giữa dòng thì để lại trong phần cần dịch."""
    head, body, tail = _EDGE_FORMAT.fullmatch(line).groups()
    def surplus() -> int:
        tags = INNER_TAG.findall(body)
        return len(tags) - 2 * sum(t.startswith("</") for t in tags)
    while surplus() > 0 and (m := re.match(r"\s*</[^<>]*>", tail)):
        body, tail = body + m[0], tail[m.end():]
    while surplus() < 0 and (m := re.search(r"<[^/<>][^<>]*>\s*$", head)):
        body, head = m[0] + body, head[:m.start()]
    return head, body, tail


def from_plain(text: str) -> list[Cue]:
    """Bọc text thường thành SRT tạm để đưa qua CLI; index là số dòng gốc."""
    rows = [(i, s) for i, line in enumerate(text.splitlines()) if (s := line.strip())]
    return [Cue(i + 1, n * 2000, n * 2000 + 1900, s) for n, (i, s) in enumerate(rows)]


def to_plain(cues: list[Cue], original: str) -> str:
    out = [""] * len(original.splitlines())
    for c in cues:
        out[c.index - 1] = " ".join(c.text.split("\n"))
    return "\n".join(out)
