"""Dịch phụ đề qua Google miễn phí, endpoint OpenAI-compatible, hoặc model chạy trên máy (offline.py).

Cách gọi Google (translateHtml) và cách đánh dấu lô [TRANSLATE_N] dựa theo rockbenben/subtitle-translator
(MIT, xem licenses/subtitle-translator.txt). Chỉ chữ của câu được gửi đi; index và mốc thời gian ở lại đây."""
from __future__ import annotations

import asyncio
import hashlib
import html
import json
import re
import sqlite3
from typing import Awaitable, Callable, Iterable

import httpx

from . import config, llm, names, offline, srt
from .jobs import Job, UserError, run_async
from .llm import ApiError
from .srt import INNER_TAG, split_format

GOOGLE_URL = "https://translate-pa.googleapis.com/v1/translateHtml"
# Key công khai nằm trong widget dịch trang web của Google, không phải key của ai.
GOOGLE_KEY = "AIzaSyATBXajvzQLTDHEQbcpq0Ihe0vWDHmO520"
GOOGLE_LANG = {"zh": "zh-CN", "zh-hant": "zh-TW", "nn": "no"}
GOOGLE_TIMEOUT = 30
LANG_NAMES = {"zh": "Simplified Chinese", "zh-hant": "Traditional Chinese", "en": "English", "ja": "Japanese", "ko": "Korean",
              "th": "Thai", "fr": "French", "de": "German", "es": "Spanish", "ru": "Russian", "vi": "Vietnamese",
              # Các ngôn ngữ nguồn của tab Nhận dạng
              "yue": "Cantonese", "uk": "Ukrainian", "it": "Italian", "pt": "Portuguese", "uz": "Uzbek", "fa": "Persian",
              "km": "Khmer", "ar": "Arabic", "id": "Indonesian", "ms": "Malay", "tr": "Turkish", "az": "Azerbaijani",
              "hi": "Hindi", "mr": "Marathi", "ur": "Urdu", "pl": "Polish", "cs": "Czech", "sk": "Slovak", "bg": "Bulgarian",
              "sr": "Serbian", "hr": "Croatian", "bs": "Bosnian", "sl": "Slovenian", "mk": "Macedonian", "nl": "Dutch",
              "sv": "Swedish", "no": "Norwegian", "nn": "Norwegian Nynorsk", "da": "Danish", "is": "Icelandic", "af": "Afrikaans",
              "he": "Hebrew", "kk": "Kazakh", "ky": "Kyrgyz", "lo": "Lao", "my": "Burmese", "gu": "Gujarati", "bn": "Bengali",
              "pa": "Punjabi", "si": "Sinhala", "or": "Odia", "as": "Assamese", "ta": "Tamil", "te": "Telugu", "kn": "Kannada",
              "ml": "Malayalam", "hu": "Hungarian", "fi": "Finnish", "et": "Estonian", "ro": "Romanian", "sq": "Albanian",
              "el": "Greek", "ka": "Georgian", "hy": "Armenian", "lt": "Lithuanian", "lv": "Latvian", "ku": "Kurdish (Kurmanji)",
              "ckb": "Kurdish (Sorani)", "tt": "Tatar", "ba": "Bashkir", "mn": "Mongolian", "tg": "Tajik", "tk": "Turkmen",
              "am": "Amharic", "be": "Belarusian"}

RETRIES = 4            # số lần gọi lại khi gặp 429 hoặc 5xx
BACKOFF = 2.0          # giây; gấp đôi sau mỗi lần
MAX_WAIT = 120         # Retry-After dài hơn mức này nghĩa là đã hết hạn mức
CONTEXT = 3            # số câu lân cận gửi kèm mỗi phía
REFINE_CONTEXT = 10    # khi biên tập lại: nhiều hơn, để AI đoán được quan hệ nhân vật

Ask = Callable[[list[int]], Awaitable[dict[int, str]]]


class _Stop(Exception):
    """Gọi tiếp cũng vô ích (sai key, sai địa chỉ, hết hạn mức): dừng cả lượt dịch."""


class _Cache:
    """Bản dịch từng câu, để lần chạy sau chỉ dịch phần thiếu."""

    def __init__(self) -> None:
        path = config.CACHE_DIR / "translate.db"
        try:
            self._open(path)
        except sqlite3.DatabaseError:  # file hỏng: cache mất cũng không sao
            path.unlink(missing_ok=True)
            self._open(path)

    def _open(self, path) -> None:
        self.db = sqlite3.connect(path, timeout=10)
        self.db.execute("CREATE TABLE IF NOT EXISTS lines (key TEXT PRIMARY KEY, text TEXT NOT NULL)")

    def get(self, key: str) -> str | None:
        row = self.db.execute("SELECT text FROM lines WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def put(self, items: Iterable[tuple[str, str]]) -> None:
        with self.db:
            self.db.executemany("INSERT OR REPLACE INTO lines VALUES (?, ?)", items)


class _Run:
    """Một lượt dịch: kết quả, tiến độ, thử lại và tạm dừng chung khi bị giới hạn lượt gọi."""

    def __init__(self, job: Job, total: int, save: Callable[[dict[int, str]], None], verb: str):
        self.job, self.total, self.save, self.verb = job, total, save, verb
        self.done: dict[int, str] = {}
        self.failed: set[int] = set()
        self.notes: list[str] = []
        self.answered = False  # đã có câu nào được dịch trong lượt này chưa
        self.strikes = 0       # số lần hỏng khi chưa có câu nào được dịch
        self.resume_at = 0.0

    def progress(self) -> None:
        n = len(self.done) + len(self.failed)
        self.job.update(n / self.total, f"Đang {self.verb} {n}/{self.total} câu")

    def note(self, message: str) -> None:
        if message not in self.notes and len(self.notes) < 5:
            self.notes.append(message)

    async def call(self, send: Callable[[], Awaitable[dict[int, str]]]) -> dict[int, str]:
        loop = asyncio.get_running_loop()
        for attempt in range(RETRIES + 1):
            while (wait := self.resume_at - loop.time()) > 0:
                await asyncio.sleep(wait)
            try:
                return await send()
            except ApiError as e:
                out_of_quota = e.retry_after is not None and e.retry_after > MAX_WAIT
                if e.status in (401, 403, 404) or out_of_quota or (e.kind == "connect" and not self.answered):
                    raise _Stop(str(e)) from None
                again = e.status == 429 or e.status >= 500 or e.kind == "connect"
                if not again or attempt == RETRIES:
                    raise
                delay = e.retry_after if e.retry_after is not None else BACKOFF * 2 ** attempt
                if e.status == 429:
                    self.resume_at = max(self.resume_at, loop.time() + delay)
                    self.job.update(message="Bị giới hạn lượt gọi, đang chờ…")
                else:
                    await asyncio.sleep(delay)
        raise AssertionError("không tới được đây")

    async def batch(self, ids: list[int], ask: Ask, last: bool = False) -> None:
        """Dịch một lô. Câu thiếu được gửi lại theo lô nhỏ dần, tới từng câu."""
        split = True
        try:
            got = await self.call(lambda: ask(ids))
        except ApiError as e:
            self.note(str(e))
            got = {}
            # Lô nhỏ hơn chỉ cứu được khi chính nội dung gây lỗi (quá dài, bị bộ lọc chặn, trả sai dạng).
            split = e.kind == "format" or 400 <= e.status < 500 and e.status != 429
            if not self.answered and not split:
                self.strikes += 1
        if got:
            self.answered = True
            self.done.update(got)
            self.save(got)
        elif not self.answered:
            self.strikes += 1
            if self.strikes >= 4:
                raise _Stop(self.notes[-1] if self.notes else "Model không trả lời đúng dạng yêu cầu. Hãy thử model khác hoặc khôi phục prompt mặc định.")
        missing = [i for i in ids if i not in got]
        if missing and split and not (len(ids) == 1 and last):
            half = len(missing) // 2 if len(missing) == len(ids) else 0
            for part in filter(None, (missing[:half], missing[half:])):
                await self.batch(part, ask, last=len(ids) == 1)
        else:
            self.failed.update(missing)
        self.progress()


async def _gather(tasks: Iterable[Awaitable]) -> None:
    """Một việc lỗi thì hủy các việc còn lại."""
    running = [asyncio.ensure_future(t) for t in tasks]
    try:
        await asyncio.gather(*running)
    finally:
        for t in running:
            t.cancel()
        await asyncio.gather(*running, return_exceptions=True)


# ── Google ──────────────────────────────────────────────────────────────────

def _guess_lang(texts: list[str]) -> str:
    """Đoán nguồn từ loại chữ. Trống: không đoán được."""
    text = "".join(texts)
    if re.search(r"[\u3040-\u30ff]", text):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", text):
        return "ko"
    return "zh" if re.search(r"[\u3400-\u9fff]", text) else ""


def _chunks(texts: list[str], todo: list[int], size: int) -> list[list[int]]:
    out: list[list[int]] = []
    used = 0
    for i in todo:
        if not out or used + len(texts[i]) > size:
            out.append([])
            used = 0
        out[-1].append(i)
        used += len(texts[i])
    return out


def _to_html(text: str, finder: re.Pattern | None, glossary: dict[str, str]) -> str:
    """Tên trong bảng được thay sẵn và đánh dấu "không dịch"; để trần thì Google sửa cả tên (Trương Tam -> Trương Tâm)."""
    def plain(s: str) -> str:
        out, at = [], 0
        for m in finder.finditer(s) if finder else ():
            out += [html.escape(s[at:m.start()], quote=False), f'<span translate="no">{html.escape(glossary[m[0]], quote=False)}</span>']
            at = m.end()
        return "".join(out) + html.escape(s[at:], quote=False)
    return "".join(s if n % 2 else plain(s) for n, s in enumerate(INNER_TAG.split(text)))


def _from_html(text: str) -> str:
    text = re.sub(r"</span>\s+(?=[,.!?…:;])", "", text)  # Google chèn dấu cách giữa tên và dấu câu
    return html.unescape(re.sub(r"</?span\b[^>]*>", "", text)).strip()


async def _google(run: _Run, client: httpx.AsyncClient, texts: list[str], todo: list[int], source: str, cfg: dict,
                  finder: re.Pattern | None, glossary: dict[str, str]) -> None:
    langs = [GOOGLE_LANG.get(x, x) for x in (source, cfg["target_lang"])]

    async def ask(ids: list[int]) -> dict[int, str]:
        # Google gộp dấu xuống dòng thành dấu cách, nên mỗi dòng là một phần tử riêng.
        # Thẻ ở đầu và cuối dòng giữ lại đây, vì <i> thường mở ở dòng này và đóng ở dòng sau.
        parts = [(i, split_format(line)) for i in ids for line in texts[i].splitlines() if line.strip()]
        lines = [_to_html(body, finder, glossary) for _, (_, body, _) in parts if body]
        if not lines:
            return {i: texts[i] for i in ids}
        r = await llm.post(client, GOOGLE_URL, timeout=GOOGLE_TIMEOUT, hint="Hãy kiểm tra kết nối Internet.",
                           headers={"X-Goog-API-Key": GOOGLE_KEY, "Content-Type": "application/json+protobuf"},
                           content=json.dumps([[lines, *langs], "te_lib"]))
        try:
            reply = r.json()[0]
            ok = isinstance(reply, list) and len(reply) == len(lines) and all(isinstance(t, str) for t in reply)
        except (ValueError, LookupError, TypeError):
            ok = False
        if not ok:
            raise ApiError("Google trả về dữ liệu thiếu hoặc sai dạng.", "format")
        got: dict[int, list[str]] = {i: [] for i in ids}
        empty, answers = set(), iter(reply)
        for i, (head, body, tail) in parts:
            text = _from_html(next(answers)) if body else ""
            if body and not text:
                empty.add(i)
            got[i].append(f"{head}{text}{tail}".strip())
        return {i: "\n".join(t) for i, t in got.items() if i not in empty}

    limit, delay = cfg["google_concurrent_lines"], cfg["google_delay_ms"] / 1000
    room = asyncio.Condition()
    active = waiting = 0

    async def one(ids: list[int]) -> None:
        nonlocal active, waiting
        waiting += 1
        async with room:
            await room.wait_for(lambda: not active or active + len(ids) <= limit)
            active += len(ids)
        waiting -= 1
        await run.batch(ids, ask)
        if waiting and delay:
            await asyncio.sleep(delay)
        async with room:
            active -= len(ids)
            room.notify_all()

    await _gather(one(ids) for ids in _chunks(texts, todo, cfg["google_chunk_size"]))


# ── AI ──────────────────────────────────────────────────────────────────────

_TAG = re.compile(r"\[TRANSLATE_(\d+)\]((?:(?!\[TRANSLATE_\d).)*?)\[/\w*?_\1\]", re.S | re.I)
_ANY_TAG = re.compile(r"\[/?(?:(?:TRANSLATE|SOURCE)_\d+|CONTEXT)\]", re.I)


def _parse_reply(reply: str, count: int) -> dict[int, str]:
    """Số thứ tự (từ 1) -> bản dịch. Thẻ trùng, trống hoặc thiếu thẻ đóng thì bỏ để dịch lại."""
    got: dict[int, str] = {}
    bad: set[int] = set()
    for m in _TAG.finditer(reply):
        n, text = int(m[1]), m[2].strip()
        if n in got or not text:
            bad.add(n)
            if not text:
                bad.add(n - 1)  # câu trống thường do model gộp nó vào câu ngay trước
        got[n] = text
    if count == 1 and not got and not _ANY_TAG.search(reply):
        got[1] = reply.strip()  # model nhỏ hay quên thẻ khi chỉ có một câu
    return {n: t for n, t in got.items() if 1 <= n <= count and t and (n not in bad or count == 1)}


async def _ai(run: _Run, client: httpx.AsyncClient, texts: list[str], todo: list[int], cfg: dict, key: str,
              used: list[dict[str, str]], draft: list[str] | None = None) -> None:
    """draft: bản dịch có sẵn của từng câu, khi đó AI sửa lại bản này thay vì dịch từ đầu."""
    source, target = (LANG_NAMES.get(cfg[k], cfg[k]) for k in ("source_lang", "target_lang"))
    task = f"Translate the subtitles below {'' if cfg['source_lang'] == 'auto' else f'from {source} '}into {target}."
    rules = ("Each subtitle is wrapped in [TRANSLATE_N] and [/TRANSLATE_N]. Return every subtitle wrapped in the same "
             "tags with the same number N, one by one. Do not merge, skip or add subtitles, and keep line breaks.")
    system, context = cfg["system_prompt"], CONTEXT
    if draft is not None:
        task = (f"Below are subtitles {'' if cfg['source_lang'] == 'auto' else f'in {source} '}with a draft translation into {target}. "
                "Improve the draft, using the original text to check it.")
        rules = ("The original of subtitle N is wrapped in [SOURCE_N] and [/SOURCE_N], its draft in [TRANSLATE_N] and [/TRANSLATE_N]. "
                 "Return only the final translation of every subtitle, wrapped in [TRANSLATE_N] and [/TRANSLATE_N] with the same "
                 "number N, one by one. Do not return the originals. Do not merge, skip or add subtitles, and keep line breaks.")
        system, context = cfg["refine_prompt"], REFINE_CONTEXT

    async def send(ids: list[int], strict: bool = False) -> dict[int, str]:
        def quote(i: int) -> str:
            return _ANY_TAG.sub("", texts[i])

        def nearby(i: int) -> str:
            return quote(i) if draft is None else f"{quote(i)}\n=> {_ANY_TAG.sub('', draft[i])}"

        def block(n: int, i: int) -> str:
            if draft is None:
                return f"[TRANSLATE_{n}]{quote(i)}[/TRANSLATE_{n}]"
            return f"[SOURCE_{n}]{quote(i)}[/SOURCE_{n}]\n[TRANSLATE_{n}]{_ANY_TAG.sub('', draft[i])}[/TRANSLATE_{n}]"
        terms = {k: v for i in ids for k, v in used[i].items()}
        parts = [task, rules]
        if terms:
            parts.append(("Your previous translation ignored this glossary. Every name below MUST appear exactly as given:\n" if strict
                          else "Glossary, always use these translations:\n") + "\n".join(f"{k} = {v}" for k, v in terms.items()))
        near = [*range(max(0, ids[0] - context), ids[0]), *range(ids[-1] + 1, min(len(texts), ids[-1] + 1 + context))]
        if near:
            parts.append("Nearby subtitles, for context only, do not translate them:\n[CONTEXT]\n" + "\n".join(map(nearby, near)) + "\n[/CONTEXT]")
        parts.append("\n".join(block(n, i) for n, i in enumerate(ids, 1)))
        reply = await llm.chat(client, [{"role": "system", "content": system},
                                        {"role": "user", "content": "\n\n".join(parts)}], cfg, key)
        return {ids[n - 1]: t for n, t in _parse_reply(llm.strip_thinking(reply), len(ids)).items()}

    def broken(i: int, text: str) -> bool:
        return any(v.casefold() not in text.casefold() for v in used[i].values())

    async def ask(ids: list[int]) -> dict[int, str]:
        got = await send(ids)
        if wrong := [i for i, t in got.items() if broken(i, t)]:
            try:
                again = await run.call(lambda: send(sorted(wrong), strict=True))
            except ApiError:
                again = {}  # giữ bản dịch đầu: sai name vẫn hơn không dịch
            got.update({i: t for i, t in again.items() if not broken(i, t)})
            if draft is not None:  # bản nháp đúng name mà AI sửa thành sai thì giữ bản nháp
                got.update({i: draft[i] for i in wrong if broken(i, got[i]) and not broken(i, draft[i])})
        return got

    gate = asyncio.Semaphore(cfg["translate_concurrency"])

    async def one(ids: list[int]) -> None:
        async with gate:
            await run.batch(ids, ask)

    size = cfg["batch_size"]
    await _gather(one(todo[i:i + size]) for i in range(0, len(todo), size))


# ── Điểm vào ────────────────────────────────────────────────────────────────

def _process(job: Job, keys: list[str], work: Callable[[_Run, list[int]], None], use_cache: bool,
             verb: str = "dịch", hint: str = "") -> _Run:
    """Lấy câu đã có trong cache rồi gọi work cho phần thiếu. hint: gợi ý thêm khi thất bại hoàn toàn."""
    failed = f"{verb.capitalize()} thất bại."
    cache = _Cache()
    run = _Run(job, len(keys), lambda got: cache.put((keys[i], t) for i, t in got.items()), verb)
    try:
        if use_cache:
            run.done = {i: t for i, k in enumerate(keys) if (t := cache.get(k)) is not None}
        run.progress()
        try:
            work(run, [i for i in range(len(keys)) if i not in run.done])
        except _Stop as e:
            if not run.done:
                raise UserError(f"{failed} {e}{hint}") from None
            run.note(str(e))
    finally:
        cache.db.close()
    if not run.done:
        raise UserError(f"{failed}\n" + "\n".join(run.notes))
    return run


def _key(*parts) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _names_in(texts: list[str], finder: re.Pattern | None, glossary: dict[str, str]) -> list[dict[str, str]]:
    return [{m[0]: glossary[m[0]] for m in finder.finditer(t)} if finder else {} for t in texts]


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(limits=httpx.Limits(max_connections=None))


def translate(job: Job, cues: list[srt.Cue], cfg: dict, key: str, terms: list[tuple[str, str]],
              *, use_cache: bool = True) -> dict:
    filled = [i for i, c in enumerate(cues) if c.text.strip()]
    if not filled:
        raise UserError("Không có nội dung để dịch.")
    method, source, target = cfg["method"], cfg["source_lang"], cfg["target_lang"]
    google = method not in ("llm", "offline")
    if source == target:
        raise UserError("Ngôn ngữ nguồn và đích đang giống nhau.")
    if method == "offline":
        offline.check(source, target)
    url = llm.endpoint(cfg["base_url"]) if method == "llm" else ""
    texts = [cues[i].text for i in filled]
    glossary, finder, notes = dict(terms), names.pattern([k for k, _ in terms]), []

    if google and finder and source == "auto" and any(finder.search(t) for t in texts):
        # Câu đã thay tên có chữ Việt nên Google dễ nhận nhầm nguồn là tiếng Việt và để nguyên câu.
        source = _guess_lang(texts)
        if not source or source == target:
            source, finder = "auto", None
            notes.append("Chưa áp dụng bộ name vì không đoán được ngôn ngữ nguồn. Hãy chọn ngôn ngữ ở ô Từ rồi dịch lại.")
    if method == "offline" and (_guess_lang(texts) == "zh") != (source == "zh"):
        notes.append("Phụ đề có vẻ không phải ngôn ngữ đã chọn ở ô Từ. Nếu bản dịch sai, hãy đổi ô đó rồi dịch lại.")
    used = _names_in(texts, finder, glossary)

    # Mọi thứ làm đổi kết quả đều nằm trong khóa cache; key và tốc độ gọi thì không.
    scope = (["google"] if google else offline.scope(source) if method == "offline" else
             ["llm", url, cfg["model"].strip(), cfg["temperature"], cfg["system_prompt"]])
    keys = [_key(*scope, source, target, sorted(u.items()), t) for t, u in zip(texts, used)]

    def work(run: _Run, todo: list[int]) -> None:
        async def main() -> None:
            async with _client() as client:
                await (_google(run, client, texts, todo, source, cfg, finder, glossary) if google else _ai(run, client, texts, todo, cfg, key, used))

        if method != "offline":
            run_async(job, main())
        elif todo:
            offline.translate(run, texts, todo, source, finder, glossary)

    run = _process(job, keys, work, use_cache, hint="" if google else "\nCó thể tạm dùng Google miễn phí: Cài đặt > Cách dịch.")
    result = {filled[i]: t for i, t in run.done.items()}
    merged = [srt.Cue(c.index, c.start, c.end, result.get(i, c.text)) for i, c in enumerate(cues)]
    kept = [i for i in filled if i not in result]
    if method == "offline" and (lost := [cues[filled[i]].index for i, t in run.done.items() if any(v.casefold() not in " ".join(t.split()).casefold() for v in used[i].values())]):
        lost.sort()
        notes.append(f"Chưa áp dụng được bộ name ở câu {', '.join(map(str, lost[:20]))}{'…' if len(lost) > 20 else ''}. Hãy sửa tay các câu này.")
    # Lỗi đã được cứu bằng cách thử lại thì không cần báo.
    return {"cues": [c.dict() for c in merged], "partial": bool(kept), "notes": notes + (run.notes if kept else []), "untranslated": kept}


def refine(job: Job, source: list[srt.Cue], draft: list[srt.Cue], cfg: dict, key: str, terms: list[tuple[str, str]],
           *, use_cache: bool = True) -> dict:
    """AI sửa lại bản dịch có sẵn (từ bất kỳ cách dịch nào) theo bản gốc và bộ name. Câu không sửa được giữ bản dịch cũ."""
    if not config.ai_configured(cfg):
        raise UserError("Biên tập lại cần AI. Hãy nhập Base URL và model ở tab Cài đặt (vẫn dịch bằng Google được).")
    filled = [i for i, (a, b) in enumerate(zip(source, draft, strict=True)) if a.text.strip() and b.text.strip()]
    if not filled:
        raise UserError("Không có câu nào có đủ bản gốc và bản dịch để biên tập.")
    texts, drafts = [source[i].text for i in filled], [draft[i].text for i in filled]
    used = _names_in(texts, names.pattern([k for k, _ in terms]), dict(terms))
    scope = ("refine", llm.endpoint(cfg["base_url"]), cfg["model"].strip(), cfg["temperature"], cfg["refine_prompt"], cfg["source_lang"], cfg["target_lang"])
    keys = [_key(*scope, sorted(u.items()), t, d) for t, d, u in zip(texts, drafts, used)]

    def work(run: _Run, todo: list[int]) -> None:
        async def main() -> None:
            async with _client() as client:
                await _ai(run, client, texts, todo, cfg, key, used, drafts)
        run_async(job, main())

    run = _process(job, keys, work, use_cache, verb="biên tập")
    result = {filled[i]: t for i, t in run.done.items()}
    kept = [i for i in filled if i not in result]
    return {"cues": [srt.Cue(c.index, c.start, c.end, result.get(i, c.text)).dict() for i, c in enumerate(draft)],
            "partial": bool(kept), "notes": run.notes if kept else [], "untranslated": kept}
