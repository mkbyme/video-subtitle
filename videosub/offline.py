"""AI Offline: dịch Trung → Việt và Anh → Việt ngay trên máy bằng CTranslate2, mỗi chiều một model Marian nhỏ.

Hai model chỉ hiểu từng đoạn ngắn và không nhận chỉ dẫn, nên việc ngắt câu, thẻ định dạng và bộ name đều xử lý ở đây."""
from __future__ import annotations

import json
import re
import textwrap
import threading
from pathlib import Path

from . import config, store
from .jobs import Job, UserError
from .srt import INNER_TAG, split_format
from .stt import _ends, _han

MODELS: dict[str, dict] = json.loads((Path(__file__).parent / "offline_models.json").read_text(encoding="utf-8"))
# Trung: theo tác giả model; no_repeat_ngram_size làm hỏng tên riêng. Anh: theo generation_config của model.
DECODE = {"zh": {"beam_size": 2, "repetition_penalty": 1.2}, "en": {"beam_size": 4}}
PREFIX = {"zh": [], "en": [">>vie<<"]}
RULES = 2           # tăng khi đổi cách ngắt câu hoặc áp name, để bản dịch cũ trong cache không được dùng lại
MAX_TOKENS = 160    # dài hơn thì model bắt đầu bỏ sót
GROUP = 64          # số câu giữa hai lần xem có bị hủy không
# Các ký hiệu được cả hai model chép nguyên (đã đo). Tên tiếng Việt để trong câu gốc thì bị model làm hỏng.
MARKS = tuple(f"{a}X{n}" for n in "712345689" for a in "QKRVJ")

_run_lock = threading.Lock()   # dịch dùng gần hết CPU, mỗi lúc một việc
_loaded: tuple[str, "_Model"] | None = None


# ── Model ───────────────────────────────────────────────────────────────────

def _commit(lang: str) -> str:
    return MODELS[lang]["url"].split("/resolve/")[1][:12]


def _dir(lang: str) -> Path:
    return config.CACHE_DIR / "translate-models" / f"{lang}-{_commit(lang)}"


def ready(lang: str) -> bool:
    return all(store.ready(_dir(lang) / name, want) for name, want in MODELS[lang]["files"].items())


def models() -> list[dict]:
    return [{"lang": lang, "name": m["name"], "size": sum(f["size"] for f in m["files"].values()), "ready": ready(lang)}
            for lang, m in MODELS.items()]


def prepare(job: Job, lang: str) -> None:
    m = MODELS[lang]
    for name, want in m["files"].items():
        store.fetch(job, _dir(lang) / name, {**want, "url": m["url"] + name}, f"{m['name']}/{name}")


def check(source: str, target: str) -> None:
    if source not in MODELS or target != "vi":
        raise UserError("AI Offline chỉ dịch được Trung (giản thể) → Việt và Anh → Việt. "
                        "Hãy chọn lại ngôn ngữ, hoặc đổi sang Google hay AI ở ô Dịch bằng.")


def scope(lang: str) -> list:
    """Những gì của cách dịch này làm đổi kết quả, để đưa vào khóa cache."""
    return ["offline", _commit(lang), DECODE[lang], RULES]


def _threads() -> dict[str, int]:
    """Ryzen 7 5825U: 2 nhóm x 4 luồng nhanh hơn 1 x 8 (Trung 186 so với 138 câu/giây)."""
    cores = min(max(config.cpus() // 2, 1), 8)
    groups = 2 if cores >= 4 else 1
    return {"inter_threads": groups, "intra_threads": cores // groups}


class _Model:
    def __init__(self, lang: str):
        import ctranslate2
        import sentencepiece
        path = _dir(lang)
        self.lang = lang
        self.engine = ctranslate2.Translator(str(path), device="cpu", compute_type="int8_float32", **_threads())
        self.source, self.target = (sentencepiece.SentencePieceProcessor(model_file=str(path / f"{x}.spm")) for x in ("source", "target"))

    def size(self, text: str) -> int:
        return len(self.source.encode(text))

    def __call__(self, texts: list[str]) -> list[str]:
        if not texts:
            return []
        tokens = [[*PREFIX[self.lang], *self.source.encode(t, out_type=str), "</s>"] for t in texts]
        found = self.engine.translate_batch(tokens, max_batch_size=16, max_decoding_length=300, **DECODE[self.lang])
        return [self.target.decode([t for t in r.hypotheses[0] if t not in ("</s>", "<pad>")]).strip() for r in found]


def _load(job: Job, lang: str) -> _Model:
    global _loaded
    prepare(job, lang)
    if _loaded is None or _loaded[0] != lang:
        job.update(message="Đang nạp model…")
        _loaded = None  # nhả model cũ trước, để RAM không giữ cả hai
        _loaded = lang, _Model(lang)
    return _loaded[1]


# ── Chia câu ────────────────────────────────────────────────────────────────

def _units(text: str) -> list[tuple[str, int]]:
    """(nội dung, số dòng gốc). Câu bị ngắt dòng giữa chừng được nối lại; mỗi lời thoại và câu trọn vẹn giữ dòng riêng."""
    out: list[tuple[str, int]] = []
    for line in filter(None, map(str.strip, text.splitlines())):
        body = split_format(line)[1]
        before = split_format(out[-1][0])[1] if out else ""
        if not before or not body or re.match(r"[-–—♪]", body) or _ends(before) or before.endswith("♪"):
            out.append((line, 1))
        else:
            gap = "" if _han(before[-1]) and _han(body[0]) else " "
            out[-1] = out[-1][0] + gap + line, out[-1][1] + 1
    return out


def _sentences(text: str) -> list[str]:
    """Model tiếng Anh bỏ sót khi gặp nhiều câu một lúc, nên tách từng câu. Dấu … giữa lời nói không tính là hết câu."""
    out, words = [], text.split()
    start = 0
    for i, w in enumerate(words[:-1], 1):
        if _ends(w) and not re.search(r"(\.\.|…)\W*$", w) and not words[i][0].islower():
            out.append(" ".join(words[start:i]))
            start = i
    return [*out, " ".join(words[start:])]


def _fit(model: _Model, text: str) -> list[str]:
    """Chia đôi đoạn quá dài: ở dấu câu gần giữa nhất, không có thì ở dấu cách, rồi tới chỗ không cắt ngang từ Latin."""
    if len(text) < 2 or model.size(text) <= MAX_TOKENS:
        return [text]
    middle, spots = len(text) / 2, []
    for pattern in (r"[。！？；!?;]+[”」』\"']*|\.(?=\s)", r"[，、：,:]", r"\s", r"(?<![A-Za-z0-9])|(?![A-Za-z0-9])"):
        spots = [m.end() for m in re.finditer(pattern, text) if len(text) * 0.15 < m.end() < len(text) * 0.85]
        if spots:
            break
    cut = min(spots or [int(middle)], key=lambda i: abs(i - middle))
    return [p for half in (text[:cut], text[cut:]) if half.strip() for p in _fit(model, half.strip())]


def _wrap(text: str, count: int) -> str:
    """Ngắt lại thành tối đa `count` dòng dài gần bằng nhau, như bản gốc."""
    if count < 2 or len(text) <= 42:
        return text
    for width in range(-(-len(text) // count), len(text) + 1):
        rows = textwrap.wrap(text, width, break_long_words=False, break_on_hyphens=False)
        if len(rows) <= count:
            return "\n".join(rows)
    return text


# ── Dịch ────────────────────────────────────────────────────────────────────

def _swap(text: str, table: dict[str, str]) -> str:
    return re.sub("|".join(map(re.escape, table)), lambda m: table[m[0]], text) if table else text


def _restore(text: str, back: dict[str, str], glossary: dict[str, str]) -> str:
    """Đổi ký hiệu thành tên dịch: tách khỏi chữ đứng sát, và viết hoa nếu ở đầu câu."""
    if not back:
        return text
    mark = "|".join(back)
    text = re.sub(rf"(?<=\w)(?={mark})|(?<={mark})(?=\w)", " ", text)

    def name(m: re.Match) -> str:
        value, before = glossary[back[m[0]]], text[:m.start()]
        first = not re.search(r"\w", before) or re.search(r"(?<!\.)[.!?][\"'”’)]*\s+[\"'“‘(]*$", before)
        return value[:1].upper() + value[1:] if first else value
    return re.sub(mark, name, text)


def _kept(text: str, source: str, back: dict[str, str]) -> bool:
    """Mọi ký hiệu trong câu gốc đều còn, và không cái nào bị lặp thêm."""
    return all(1 <= text.count(m) <= source.count(m) for m in back if m in source)


def _group(model: _Model, texts: list[str], finder: re.Pattern | None, glossary: dict[str, str]) -> list[str | None]:
    """Bản dịch từng câu; None nếu model không trả về gì."""
    parts: list[tuple[str, dict[str, str]]] = []     # (đoạn đã thay ký hiệu, ký hiệu -> tên gốc)
    plans = []
    for text in texts:
        plan = []
        for unit, count in _units(text):
            head, body, tail = split_format(unit)
            body = re.sub(r"\s+", " ", re.sub(r"\{\\[^{}]*\}", "", INNER_TAG.sub("", body))).strip()
            if not re.search(r"\w", body):
                plan.append((head + body + tail, "", 1, range(0)))  # chỉ có dấu câu hoặc ♪
                continue
            free = [m for m in MARKS if m not in body]
            marks: dict[str, str] = {}   # tên gốc -> ký hiệu

            def mark(m: re.Match) -> str:
                if m[0] not in marks and free:
                    marks[m[0]] = free.pop(0)
                return marks.get(m[0], m[0])
            body = finder.sub(mark, body) if finder else body
            back = {v: k for k, v in marks.items()}
            first = len(parts)
            for s in _sentences(body) if model.lang == "en" else [body]:
                parts += [(p, back) for p in _fit(model, s)]
            plan.append((head, tail, count, range(first, len(parts))))
        plans.append(plan)

    done = [""] * len(parts)
    left = list(range(len(parts)))
    for shift in (0, 2, 11):   # mất hoặc lặp ký hiệu thì thử lại với bộ ký hiệu khác
        moved = {m: MARKS[(n + shift) % len(MARKS)] for n, m in enumerate(MARKS)}
        tries = [(_swap(p, {m: moved[m] for m in back}), {moved[m]: k for m, k in back.items()}) for p, back in (parts[i] for i in left)]
        again = []
        for i, (p, back), text in zip(left, tries, model([p for p, _ in tries])):
            if _kept(text, p, back):
                done[i] = _restore(text, back, glossary)
            else:
                again.append(i)
        left = again
        if not left:
            break
    for i, text in zip(left, model([_swap(*parts[i]) for i in left])):   # đành dịch với tên gốc
        done[i] = text

    out: list[str | None] = []
    for plan in plans:
        rows = []
        for head, tail, count, span in plan:
            body = [done[i] for i in span]
            if not all(body):
                rows = []
                break
            rows.append(head + _wrap(" ".join(body), count) + tail)
        out.append("\n".join(rows) or None)
    return out


def translate(run, texts: list[str], todo: list[int], lang: str, finder: re.Pattern | None, glossary: dict[str, str]) -> None:
    """run: translator._Run. Dịch xong nhóm nào lưu nhóm đó, nên hủy giữa chừng không mất phần đã dịch."""
    store.acquire(_run_lock, run.job, "Đang chờ lượt dịch trước…")
    try:
        model = _load(run.job, lang)
        run.progress()
        for at in range(0, len(todo), GROUP):
            run.job.check()
            ids = todo[at:at + GROUP]
            found = dict(zip(ids, _group(model, [texts[i] for i in ids], finder, glossary)))
            got = {i: t for i, t in found.items() if t}
            run.done.update(got)
            run.failed.update(found.keys() - got.keys())
            run.save(got)
            run.progress()
        if run.failed:
            run.note("Model không dịch được các câu này.")
    finally:
        _run_lock.release()
