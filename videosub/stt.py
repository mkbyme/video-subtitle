"""Nhận dạng lời nói bằng TinyASR: tải model (một lần, giữ ở server), tách audio, nhận dạng, gom từ thành phụ đề.

Trình duyệt và server chạy cùng một file .wasm. Trình duyệt chỉ lấy file từ app, không gọi thẳng Hugging Face.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import threading
import time
from pathlib import Path

import httpx
import soundfile as sf

from . import config, media
from .jobs import Job, UserError
from .srt import Cue

SAMPLE_RATE = 16000
CATALOG = json.loads((Path(__file__).parent / "stt_models.json").read_text(encoding="utf-8"))
FILES: dict[str, dict] = CATALOG["files"]
LANGS: dict[str, dict] = {x["code"]: x for x in CATALOG["langs"]}
VAD, WASM, WASM_RELAXED = "silero_vad.onnx.gz", "tinyasr.wasm", "tinyasr-relaxed.wasm"

_locks = {name: threading.Lock() for name in FILES}
_verified: set[Path] = set()   # file đã kiểm sha256 trong lần chạy này
_run_lock = threading.Lock()   # nhận dạng ngốn CPU và RAM, mỗi lúc một việc
_module = None                 # (engine, module) đã biên dịch


# ── Kho model trên server ────────────────────────────────────────────────────

def language(code: str) -> dict:
    if code not in LANGS:
        raise UserError("Chưa hỗ trợ nhận dạng ngôn ngữ này.")
    return LANGS[code]


def _path(name: str) -> Path:
    # Tên kèm mã băm: đổi phiên bản chỉ phải tải lại những gói thật sự khác.
    return config.CACHE_DIR / "stt" / f"{FILES[name]['sha256'][:12]}-{name}"


def cached(name: str) -> Path | None:
    """File đã tải đủ và đúng nội dung, không thì None."""
    path, want = _path(name), FILES[name]
    try:
        if path.stat().st_size != want["size"]:
            return None
        if path not in _verified:
            if hashlib.sha256(path.read_bytes()).hexdigest() != want["sha256"]:
                return None
            _verified.add(path)
        return path
    except OSError:
        return None


def _acquire(lock: threading.Lock, job: Job, message: str) -> None:
    while not lock.acquire(timeout=0.3):
        job.update(message=message)
        job.check()


def _download(job: Job, name: str) -> Path:
    path, want, label = _path(name), FILES[name], f"Server đang tải {name}"
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    digest, got = hashlib.sha256(), 0
    try:
        with httpx.stream("GET", want["url"], follow_redirects=True, timeout=httpx.Timeout(60, connect=10),
                          headers={"Accept-Encoding": "identity"}) as r, part.open("wb") as f:
            r.raise_for_status()
            for chunk in r.iter_raw(1 << 18):
                job.check()
                f.write(chunk)
                digest.update(chunk)
                got += len(chunk)
                job.update(got / want["size"], f"{label}: {got / 1e6:.0f}/{want['size'] / 1e6:.0f} MB")
        if got != want["size"] or digest.hexdigest() != want["sha256"]:
            raise UserError(f"File {name} tải về không đúng nội dung. Hãy thử lại.")
        part.replace(path)
        _verified.add(path)
        return path
    finally:
        part.unlink(missing_ok=True)


def asset(job: Job, name: str) -> Path:
    """Đường dẫn file model; thiếu mới tải. Nhiều việc cùng cần một file thì chỉ tải một lần."""
    _acquire(_locks[name], job, "Đang chờ model tải xong…")
    try:
        if path := cached(name):
            return path
        for attempt in range(3):
            try:
                return _download(job, name)
            except httpx.HTTPError as e:
                if attempt == 2:
                    raise UserError(f"Server không tải được {name} ({type(e).__name__}). Kiểm tra mạng rồi thử lại.") from None
                for _ in range(10 * (attempt + 1)):
                    job.check()
                    time.sleep(0.2)
        raise AssertionError
    finally:
        _locks[name].release()


def needed(lang: str) -> list[str]:
    return [WASM_RELAXED, WASM, VAD, language(lang)["model"]]


def prepare(job: Job, lang: str) -> None:
    for name in needed(lang):
        asset(job, name)


def ready(name: str) -> bool:
    """Bản nhanh của cached() cho danh sách trên giao diện: chỉ xem size."""
    try:
        return _path(name).stat().st_size == FILES[name]["size"]
    except OSError:
        return False


# ── Audio và nhận dạng ───────────────────────────────────────────────────────

def extract(job: Job, src: Path, info: dict, out: Path) -> None:
    """WAV mono 16 kHz, header đúng 44 byte (stt-worker.js bỏ qua ngần đó). first_pts=0 chèn khoảng lặng khi
    audio bắt đầu trễ hơn hình, để mốc thời gian khớp video."""
    if not info["acodec"]:
        raise UserError("File này không có tiếng nên không nhận dạng được.")
    try:
        media.ffmpeg(["-i", str(src), "-map", "0:a:0", "-af", "aresample=async=1:first_pts=0", "-ac", "1",
                      "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", "-map_metadata", "-1", "-fflags", "+bitexact",
                      "-flags:a", "+bitexact", str(out)], job=job, duration=info["duration"], message="Đang tách âm thanh…")
    except BaseException:
        out.unlink(missing_ok=True)
        raise


class _Engine:
    """Một instance WebAssembly với model đã nạp. Hàm C API: xem include/tinyasr.h của TinyASR."""

    def __init__(self, job: Job, lang: str):
        global _module
        import wasmtime as w
        if _module is None:
            cfg = w.Config()
            cfg.wasm_relaxed_simd = True
            engine = w.Engine(cfg)
            _module = engine, w.Module.from_file(engine, str(asset(job, WASM_RELAXED)))
        engine, module = _module
        self.store = w.Store(engine)
        linker = w.Linker(engine)
        linker.define_func("env", "now", w.FuncType([], [w.ValType.f64()]), time.monotonic)
        self.fn = linker.instantiate(self.store, module).exports(self.store)
        self.mem = self.fn["memory"]
        files = [self.put(gzip.decompress(asset(job, n).read_bytes())) for n in (language(lang)["model"], VAD)]
        err = self.call("alloc", 512)
        self.mem.write(self.store, b"\0", err)
        models = self.call("load", *files[0], *files[1], err, 512)
        if not models:
            raise RuntimeError(f"TinyASR không nạp được model: {self.text(err)}")
        for f in files:
            self.call("dealloc", *f)
        self.file = self.call("file_new", models, self.put(lang.encode() + b"\0")[0], 0, err, 512)
        if not self.file:
            raise RuntimeError(f"TinyASR không bắt đầu được: {self.text(err)}")

    def call(self, name: str, *args):
        return self.fn[f"tinyasr_{name}"](self.store, *args)

    def put(self, data: bytes) -> tuple[int, int]:
        p = self.call("alloc", len(data))
        self.mem.write(self.store, data, p)
        return p, len(data)

    def text(self, p: int) -> str:
        out, size = b"", self.mem.data_len(self.store)
        while b"\0" not in out:
            out += self.mem.read(self.store, p + len(out), min(p + len(out) + 4096, size))
        return out.split(b"\0")[0].decode()

    def push(self, pcm: bytes) -> list[dict]:
        buf = self.put(pcm)
        self.call("file_push", self.file, buf[0], len(pcm) // 4)
        self.call("dealloc", *buf)
        return self.drain()

    def drain(self) -> list[dict]:
        words = []
        while p := self.call("file_next", self.file):
            words += json.loads(self.text(p))
        return words

    def finish(self) -> list[dict]:
        self.call("file_finish", self.file)
        return self.drain()


def transcribe(job: Job, wav: Path, lang: str) -> list[dict]:
    """Các từ {text, start, end, join?} (giây) của cả file."""
    prepare(job, lang)
    _acquire(_run_lock, job, "Đang chờ lượt nhận dạng trước…")
    try:
        job.update(0, "Đang nạp model…")
        engine, words = _Engine(job, lang), []
        total, done = max(sf.info(wav).frames, 1), 0
        for block in sf.blocks(wav, blocksize=5 * SAMPLE_RATE, dtype="float32"):
            job.check()
            words += engine.push(block.tobytes())
            done += len(block)
            job.update(done / total, f"Đang nhận dạng trên server: {done // SAMPLE_RATE // 60}/{total // SAMPLE_RATE // 60} phút")
        return words + engine.finish()
    finally:
        _run_lock.release()


# ── Từ → câu phụ đề ──────────────────────────────────────────────────────────

PAUSE = 0.8          # giây lặng thì sang câu mới
MAX_SECONDS = 7.0
MAX_WIDTH = 84       # hai dòng 42 ký tự Latinh, hoặc 28 chữ Hán
MIN_SECONDS = 0.7    # ngắn hơn thì khó kịp đọc
_CLOSE = "\"'”’»)]」』）】"
_ABBR = re.compile(r"(?:mr|mrs|ms|dr|prof|st|jr|sr|vs|no|tp|ts|ths|gs)\.|(?:[^\W\d_]\.)+", re.I)


def _han(c: str) -> bool:
    return "\u3040" <= c <= "\u30ff" or "\u3400" <= c <= "\u9fff" or "\uf900" <= c <= "\ufaff" or "\u3000" <= c <= "\u303f" \
        or "\uff00" <= c <= "\uff65" or c >= "\U00020000"


def _ends(text: str) -> bool:
    t = text.rstrip(_CLOSE)
    return t[-1:] != "" and t[-1] in ".?!…。？！।॥۔؟።" and not _ABBR.fullmatch(t.lstrip("\"'“‘(["))


def _join(words: list[dict]) -> str:
    out = ""
    for w in words:
        t = w["text"].strip()
        if out and t and not w.get("join") and not (_han(out[-1]) and _han(t[0])):
            out += " "
        out += t
    return out


def _split(words: list[dict]) -> list[list[dict]]:
    """Chia câu quá dài: ưu tiên dấu phẩy, khoảng nghỉ và chỗ gần giữa."""
    out, stack = [], [words]
    while stack:
        g = stack.pop()
        width = sum(3 if _han(c) else 2 if "\uac00" <= c <= "\ud7a3" else 1 for c in _join(g))
        if len(g) < 2 or (g[-1]["end"] - g[0]["start"] <= MAX_SECONDS and width <= MAX_WIDTH):
            out.append(g)
            continue

        def score(i: int) -> float:
            a, b = g[i - 1], g[i]
            comma = a["text"].rstrip(_CLOSE)[-1:] in tuple(",;:，、；：،")
            inside = b.get("join") and not _han(b["text"][:1] or " ")
            return min(b["start"] - a["end"], 1) + (0.5 if comma else 0) - (1 if inside else 0) + 1.2 * min(i, len(g) - i) / len(g)

        cut = max(range(1, len(g)), key=score)
        stack += [g[cut:], g[:cut]]
    return out


def to_cues(words: list[dict]) -> list[Cue]:
    """Gom từ thành phụ đề: hết câu hoặc nghỉ lâu thì ngắt. Mốc thời gian tăng dần, không chồng nhau."""
    words = sorted((w for w in words if w["text"].strip()), key=lambda w: w["start"])
    groups: list[list[dict]] = []
    for w in words:
        if groups and not _ends(groups[-1][-1]["text"]) and w["start"] - groups[-1][-1]["end"] < PAUSE:
            groups[-1].append(w)
        else:
            groups.append([w])
    cues: list[Cue] = []
    for g in (part for group in groups for part in _split(group)):
        start = max(round(g[0]["start"] * 1000), cues[-1].end if cues else 0)
        cues.append(Cue(len(cues) + 1, start, max(round(g[-1]["end"] * 1000), start + 1), _join(g)))
    for i, c in enumerate(cues):
        limit = cues[i + 1].start if i + 1 < len(cues) else c.end + 10_000
        c.end = max(c.end, min(c.start + round(MIN_SECONDS * 1000), limit))
    return cues
