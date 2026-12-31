"""Đọc/ghi SRT, giữ nguyên index, mốc thời gian và ngắt dòng.

Không dùng apps/srt_speech.parse_srt của VieNeu vì hàm đó đánh lại index và gộp dòng.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from unicodedata import category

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


def readable(text: str) -> bool:
    return any(ch.isalnum() for ch in spoken(text))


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


# ── Tách câu dài ─────────────────────────────────────────────────────────────

_CLOSE = "\"'”’»)]」』）】"
_ABBR = re.compile(r"(?:mr|mrs|ms|dr|prof|st|jr|sr|vs|no|tp|ts|ths|gs)\.|(?:[^\W\d_]\.)+", re.I)


def _han(c: str) -> bool:
    return "\u3040" <= c <= "\u30ff" or "\u3400" <= c <= "\u9fff" or "\uf900" <= c <= "\ufaff" or "\u3000" <= c <= "\u303f" \
        or "\uff00" <= c <= "\uff65" or c >= "\U00020000"


def _ends(text: str) -> bool:
    t = text.rstrip(_CLOSE)
    return t[-1:] != "" and t[-1] in ".?!…。？！।॥۔؟።" and not _ABBR.fullmatch(t.lstrip("\"'“‘(["))


@dataclass
class _Unit:
    """Phần không được cắt rời: một từ, hoặc một chữ Hán kèm dấu câu."""
    text: str
    sep: str        # nối với phần đứng trước
    newline: bool   # đứng đầu một dòng của câu gốc

    @property
    def plain(self) -> str:
        return _TAG.sub("", self.text)


_WORD = re.compile(rf"(?:{_TAG.pattern}|\S)+")
_PIECE = re.compile(rf"{_TAG.pattern}|.", re.S)
_POSITION = re.compile(r"\s*((?:\{\\[^}]*\})+)")
_DASH = ("-", "–", "—")


def _word_parts(word: str) -> list[str]:
    """Chữ Hán, Kana viết liền nên cắt được giữa hai chữ; dấu câu không đứng đầu đoạn, dấu mở ngoặc không đứng cuối."""
    parts, last, opening = [""], "", ""
    for piece in _PIECE.findall(word):
        if len(piece) > 1:  # thẻ: thẻ đóng theo chữ trước, thẻ mở theo chữ sau
            if piece.startswith("</"):
                parts[-1] += opening + piece
                opening = ""
            else:
                opening += piece
            continue
        if last and (_han(last) or _han(piece)) and category(last) not in ("Ps", "Pi") \
                and category(piece) not in ("Pe", "Pf", "Po", "Mn", "Mc") and piece not in "ー々":
            parts.append("")
        parts[-1] += opening + piece
        last, opening = piece, ""
    parts[-1] += opening
    return parts


def _units(text: str) -> list[_Unit]:
    units: list[_Unit] = []
    pending = ""  # thẻ mở đứng riêng, chờ chữ sau
    for line in text.split("\n"):
        first = True
        for word in _WORD.findall(line):
            for k, part in enumerate(_word_parts(word)):
                part, pending = pending + part, ""
                plain = _TAG.sub("", part)
                if not plain:
                    if units and part.startswith("</"):
                        units[-1].text += part
                    else:
                        pending = part
                    continue
                prev = units[-1].plain if units else ""
                if not first and prev in _DASH and units[-1].newline:
                    units[-1].text += " " + part  # gạch đầu lời thoại đi liền với lời
                    continue
                if k or not prev or (_han(prev[-1]) and _han(plain[0])):
                    sep = ""
                else:
                    sep = "\n" if first and plain[0] in _DASH else " "
                units.append(_Unit(part, sep, first))
                first = False
    if pending and units:
        units[-1].text += pending
    return units


_PAUSE = 0.3  # phí cao nhất của chỗ cắt tự nhiên (dấu câu, xuống dòng)


def _slack(limit: int) -> int:
    """Số ký tự một đoạn được vượt giới hạn để kết thúc ở dấu câu thay vì cụt giữa chừng."""
    return min(15, limit // 3)


def _cut_cost(a: _Unit, b: _Unit) -> float:
    left, right = a.plain, b.plain
    if _ends(left):
        return 0
    if b.newline:
        return 0.1
    if left == "-" or left[-1] in ")]）】" or left.rstrip(_CLOSE)[-1:] in tuple(",;:，、；：،–—"):
        return _PAUSE
    return 6.4 if left[:1].isupper() and right[:1].isupper() else 6  # tránh cắt đôi tên riêng


def _split_cue(cue: Cue, limit: int) -> list[Cue]:
    position = m[1] if (m := _POSITION.match(cue.text)) else ""
    units = _units(cue.text[m.end():] if m else cue.text)
    sizes = [len(u.plain) for u in units]
    if sum(sizes) + sum(len(u.sep) for u in units) <= limit:
        return [cue]
    slack = _slack(limit)
    # best[j]: (phí, điểm cắt trước đó, độ dài đoạn) khi chia xong j phần đầu.
    best: list[tuple[float, int, int]] = [(0, 0, 0)]
    for j in range(1, len(units) + 1):
        after = _cut_cost(units[j - 1], units[j]) if j < len(units) else 0
        size, options = 0, []
        for i in range(j - 1, -1, -1):
            size += sizes[i] + (len(units[i + 1].sep) if i + 1 < j else 0)
            if size > limit + slack and i < j - 1:
                break
            if size > limit and after > _PAUSE and i < j - 1:
                continue
            fit = (1 - size / limit) ** 2 if size <= limit else 1.5 + (size - limit) / slack
            options.append((best[i][0] + 1 + fit + after, i, size))
        best.append(min(options, key=lambda o: (round(o[0], 6), -o[1])))  # hòa thì đoạn đầu dài hơn
    cuts, j = [], len(units)
    while j:
        cuts.append((best[j][1], j, best[j][2]))
        j = best[j][1]
    cuts.reverse()
    span, total = cue.end - cue.start, sum(size for *_, size in cuts)
    if len(cuts) < 2 or span < total:  # mỗi ký tự chưa được 1 ms: mốc thời gian hỏng, để yên
        return [cue]
    out, opened, done = [], [], 0
    for i, j, size in cuts:
        body = units[i].text + "".join(u.sep + u.text for u in units[i + 1:j])
        head = "".join(opened)
        for tag in INNER_TAG.findall(body):
            if not tag.startswith("</"):
                opened.append(tag)
            elif opened:
                opened.pop()
        tail = "".join(f"</{re.match(r'<([a-zA-Z]+)', t)[1]}>" for t in reversed(opened))
        start = cue.start + span * done // total
        done += size
        out.append(Cue(cue.index, start, cue.start + span * done // total, position + head + body + tail))
    return out


def split_long(cues: list[Cue], limit: int) -> tuple[list[Cue], dict]:
    """Chia câu dài hơn `limit` ký tự (không tính thẻ) thành các phụ đề nối tiếp nhau, thời gian chia theo số ký tự.

    Đoạn kết thúc ở dấu câu được vượt giới hạn tối đa `_slack(limit)` ký tự.
    Trả thêm số câu đã tách, số đoạn hiện quá ngắn để kịp đọc và số câu vẫn dài hơn cả mức được vượt."""
    groups = [_split_cue(c, limit) for c in cues]
    parts = [c for g in groups if len(g) > 1 for c in g]
    out = [c for g in groups for c in g]
    stats = {"split": sum(len(g) > 1 for g in groups), "short": sum(c.end - c.start < 700 for c in parts),
             "long": sum(len(spoken(c.text)) > limit + _slack(limit) for c in out)}
    if stats["split"]:
        out = [Cue(n, c.start, c.end, c.text) for n, c in enumerate(out, 1)]
    return out, stats
