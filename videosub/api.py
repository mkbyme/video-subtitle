"""HTTP API cho UI. Chỉ phục vụ localhost, một người dùng."""
from __future__ import annotations

import base64
import io
import os
import re
import secrets
import shutil
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import soundfile as sf
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, jobs, live, llm, media, mixer, model_check, names, offline, separate, srt, stt, timeline, translator, tts
from .jobs import Job, UserError

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
LANG = r"^[A-Za-z]{2,4}(-[A-Za-z0-9]{2,8})?$"

PASSWORD = os.environ.get("VIDEOSUB_PASSWORD", "")

app = FastAPI(title="video-subtitle", docs_url=None, redoc_url=None, openapi_url=None)
_files: dict[str, Path] = {}      # token -> file được phép tải
_media: dict[str, dict] = {}      # id -> {path, name, info}
_tracks: dict[str, dict] = {}     # id -> {path, duration, media}
_lives: dict[str, live.Live] = {}  # id của job -> phiên lồng tiếng, chỉ giữ phiên mới nhất
_stem_lock = threading.Lock()


def _authorized(header: str) -> bool:
    """HTTP Basic; tên đăng nhập nhập gì cũng được."""
    scheme, _, value = header.partition(" ")
    try:
        given = base64.b64decode(value).partition(b":")[2]
    except ValueError:
        return False
    return scheme.lower() == "basic" and secrets.compare_digest(given, PASSWORD.encode())


@app.middleware("http")
async def local_only(request: Request, call_next):
    """Chặn trang web khác gọi vào app (Origin lạ). Không đặt mật khẩu thì chỉ nhận localhost (chặn cả
    DNS rebinding); có mật khẩu thì nhận mọi địa chỉ nhưng phải đăng nhập."""
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    try:
        ok = (bool(PASSWORD) or urlsplit(f"//{host}").hostname in LOCAL_HOSTS) and (origin is None or urlsplit(origin).netloc == host)
    except ValueError:
        ok = False
    if not ok:
        return JSONResponse({"detail": "Chỉ chấp nhận truy cập từ localhost. Muốn mở từ máy khác, đặt biến VIDEOSUB_PASSWORD."}, 403)
    if PASSWORD and not _authorized(request.headers.get("authorization", "")):
        return JSONResponse({"detail": "Cần đăng nhập."}, 401, {"WWW-Authenticate": 'Basic realm="video-subtitle", charset="UTF-8"'})
    response = await call_next(request)
    response.headers.setdefault("Cache-Control", "no-cache")
    return response


@app.exception_handler(UserError)
async def user_error(_: Request, e: UserError):
    return JSONResponse({"detail": config.redact(str(e))}, 400)


def _token(path: Path) -> str:
    token = uuid.uuid4().hex
    _files[token] = path
    return token


def _get(store: dict, key: str, what: str):
    if key not in store:
        raise UserError(f"{what} không còn trong phiên này (app đã khởi động lại?). Hãy chọn hoặc tạo lại.")
    return store[key]


def _started(kind: str, fn) -> dict:
    return {"job": jobs.start(kind, fn).id}


class CueIn(BaseModel):
    index: int
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    text: str

    def cue(self) -> srt.Cue:
        return srt.Cue(self.index, self.start, self.end, self.text)


# ── Trạng thái, cấu hình, job, file ──────────────────────────────────────────

@app.get("/api/state")
def state() -> dict:
    return {"models": {m: model_check.available(m) for m in model_check.MODELS}}


class SettingsIn(BaseModel):
    method: Literal["gtxFreeAPI", "llm", "offline"] | None = None  # None: giữ cách đang dùng
    base_url: str = Field(max_length=2000)
    model: str = Field(max_length=300)
    temperature: float = Field(ge=0, le=2)
    timeout: int = Field(ge=5, le=1200)
    batch_size: int = Field(ge=1, le=200)
    translate_concurrency: int = Field(1, ge=1, le=50)
    google_chunk_size: int = Field(500, ge=50, le=20000)
    google_concurrent_lines: int = Field(100, ge=1, le=1000)
    google_delay_ms: int = Field(200, ge=0, le=60000)
    tts_workers: int | None = Field(None, ge=1, le=256)  # None: tự chọn
    tts_cores: int | None = Field(None, ge=1, le=256)
    system_prompt: str = Field(max_length=20000)
    refine_prompt: str = Field("", max_length=20000)   # trống: về mặc định
    suggest_prompt: str = Field("", max_length=20000)  # trống: về mặc định
    source_lang: str = Field(pattern=LANG)
    target_lang: str = Field(pattern=LANG)
    api_key: str | None = None  # None: giữ key đang lưu; "": xóa


@app.get("/api/settings")
def get_settings() -> dict:
    return config.public_settings()


@app.put("/api/settings")
def put_settings(body: SettingsIn) -> dict:
    llm.endpoint(body.base_url)
    values = body.model_dump(exclude={"api_key"}, exclude_unset=True)
    for name in ("system_prompt", "refine_prompt", "suggest_prompt"):
        if name in values and not values[name].strip():
            values[name] = config.DEFAULTS[name]
    if values.get("method", "") is None:
        del values["method"]
    config.save_settings(values, body.api_key)
    return config.public_settings()


@app.post("/api/llm/test")
def llm_test() -> dict:
    return llm.test(config.settings(), config.api_key()[0])


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    if not (job := jobs.get(job_id)):
        raise HTTPException(404, "Không có job này.")
    return job.public()


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict:
    if job := jobs.get(job_id):
        job.cancel()
    return {"ok": True}


@app.get("/api/file/{token}")
def get_file(token: str, download: str | None = None):
    path = _files.get(token)
    if not path or not path.exists():
        raise HTTPException(404, "File không còn.")
    if download is not None:
        return FileResponse(path, filename=path.name)
    return FileResponse(path)


# ── Dịch ─────────────────────────────────────────────────────────────────────

class TextIn(BaseModel):
    text: str = Field(max_length=20_000_000)


@app.post("/api/srt/parse")
def parse_srt(body: TextIn) -> dict:
    return {"cues": [c.dict() for c in srt.parse(body.text)]}


@app.post("/api/srt/dump", response_class=PlainTextResponse)
def dump_srt(cues: list[CueIn]) -> str:
    return srt.dump([c.cue() for c in cues])


class SplitIn(BaseModel):
    cues: list[CueIn]
    limit: int = Field(ge=10, le=500)


@app.post("/api/srt/split")
def split_srt(body: SplitIn) -> dict:
    cues, stats = srt.split_long([c.cue() for c in body.cues], body.limit)
    return {"cues": [c.dict() for c in cues], **stats}


class MapRef(BaseModel):
    lang: str
    domain: str


class TranslateIn(BaseModel):
    text: str | None = Field(None, max_length=20_000_000)  # text hoặc SRT ở tab Dịch
    cues: list[CueIn] | None = None                        # dịch lại từ tab TTS
    only: list[int] | None = None                          # vị trí các câu cần dịch lại
    map: MapRef | None = None
    use_cache: bool = True


@app.post("/api/translate")
def translate(body: TranslateIn) -> dict:
    cfg, key = config.settings(), config.api_key()[0]
    terms = names.parse(names.read(body.map.lang, body.map.domain))[0] if body.map else []
    plain = None
    if body.cues is not None:
        cues = [c.cue() for c in body.cues]
    else:
        cues = srt.parse(body.text or "")
        if not cues:
            plain = body.text or ""
            cues = srt.from_plain(plain)
    if not cues:
        raise UserError("Chưa có nội dung để dịch.")
    pick = range(len(cues)) if body.only is None else sorted({i for i in body.only if 0 <= i < len(cues)})
    subset = [cues[i] for i in pick]

    def run(job: Job) -> dict:
        r = translator.translate(job, subset, cfg, key, terms, use_cache=body.use_cache)
        r["positions"] = list(pick)
        r["untranslated"] = [pick[i] for i in r["untranslated"]]
        r["source"] = [c.dict() for c in cues]
        r["plain"] = None if plain is None else srt.to_plain([srt.Cue(**c) for c in r["cues"]], plain)
        return r

    return _started("translate", run)


class RefineIn(BaseModel):
    """Bản gốc và bản dịch cần sửa: hai danh sách câu, hoặc hai đoạn text thường."""
    source: list[CueIn] | None = None
    cues: list[CueIn] | None = None
    source_text: str = Field("", max_length=20_000_000)
    text: str = Field("", max_length=20_000_000)
    map: MapRef | None = None
    use_cache: bool = True


@app.post("/api/refine")
def refine(body: RefineIn) -> dict:
    cfg, key = config.settings(), config.api_key()[0]
    terms = names.parse(names.read(body.map.lang, body.map.domain))[0] if body.map else []
    plain = body.cues is None
    source = srt.from_plain(body.source_text) if plain else [c.cue() for c in body.source or []]
    draft = srt.from_plain(body.text) if plain else [c.cue() for c in body.cues]
    if len(source) != len(draft):
        raise UserError(f"Bản gốc có {len(source)} câu, bản dịch có {len(draft)} câu nên không đối chiếu được.")

    def run(job: Job) -> dict:
        r = translator.refine(job, source, draft, cfg, key, terms, use_cache=body.use_cache)
        r["plain"] = srt.to_plain([srt.Cue(**c) for c in r["cues"]], body.text) if plain else None
        return r

    return _started("refine", run)


class OfflineIn(BaseModel):
    lang: Literal["zh", "en"]


@app.get("/api/offline/models")
def offline_models() -> dict:
    return {"models": offline.models()}


@app.post("/api/offline/download")
def offline_download(body: OfflineIn) -> dict:
    return _started("offline", lambda job: offline.prepare(job, body.lang))


# ── Name map ─────────────────────────────────────────────────────────────────

@app.get("/api/names")
def names_list() -> dict:
    return names.list_all()


@app.get("/api/names/{lang}/{domain}")
def names_read(lang: str, domain: str) -> dict:
    return {"text": names.read(lang, domain)}


class NameIn(BaseModel):
    text: str
    create: bool = False


@app.put("/api/names/{lang}/{domain}")
def names_save(lang: str, domain: str, body: NameIn) -> dict:
    names.save(lang, domain, body.text, create=body.create)
    return {"text": names.read(lang, domain)}


class RenameIn(BaseModel):
    name: str


@app.post("/api/names/{lang}/{domain}/rename")
def names_rename(lang: str, domain: str, body: RenameIn) -> dict:
    names.rename(lang, domain, body.name)
    return {"ok": True}


@app.delete("/api/names/{lang}/{domain}")
def names_delete(lang: str, domain: str) -> dict:
    names.delete(lang, domain)
    return {"ok": True}


class SuggestIn(BaseModel):
    pairs: list[tuple[str, str]]


@app.post("/api/names-suggest")
def names_suggest(body: SuggestIn) -> dict:
    cfg, key = config.settings(), config.api_key()[0]
    return _started("suggest", lambda job: llm.suggest_names(job, body.pairs, cfg, key))


# ── Video ────────────────────────────────────────────────────────────────────

def _view(job: Job, media_id: str) -> dict:
    """Thông tin video cho trình phát; tạo bản xem trước nếu trình duyệt không phát được bản gốc."""
    m = _media[media_id]
    if "view" not in m:
        view = m["path"]
        if not media.playable(m["info"]):
            view = config.WORK_DIR / f"{uuid.uuid4().hex}.proxy.mp4"
            media.make_proxy(job, m["path"], m["info"], view)
        m["view"] = view
    return {"id": media_id, "name": m["file"], "info": m["info"], "url": f"/api/file/{_token(m['view'])}", "proxy": m["view"] != m["path"]}


def _register(job: Job, path: Path, name: str, for_stt: bool) -> dict:
    """for_stt: nhận cả file chỉ có tiếng, và chưa tạo bản xem trước để khỏi phải chờ trước khi nhận dạng."""
    info = media.probe(path, audio_only=for_stt)
    media_id = uuid.uuid4().hex
    _media[media_id] = {"path": path, "name": Path(name).stem, "file": name, "info": info}
    return {"id": media_id, "name": name, "info": info} if for_stt else _view(job, media_id)


@app.post("/api/media/upload")
async def media_upload(request: Request, name: str, stt: bool = False) -> dict:
    ext = Path(name).suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,5}", ext):
        ext = ".bin"
    path = config.WORK_DIR / f"{uuid.uuid4().hex}{ext}"
    size = int(request.headers.get("content-length") or 0)
    if size and shutil.disk_usage(config.WORK_DIR).free < size + 500_000_000:
        raise UserError("Ổ đĩa không đủ chỗ cho video này. Hãy nhập đường dẫn file thay vì upload.")
    try:
        with path.open("wb") as f:
            async for chunk in request.stream():
                f.write(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return _started("media", lambda job: _register(job, path, Path(name).name, stt))


class PathIn(BaseModel):
    path: str
    stt: bool = False


@app.post("/api/media/open")
def media_open(body: PathIn) -> dict:
    path = Path(body.path.strip().strip("'\"").removeprefix("file://")).expanduser()
    if not path.is_absolute() or not path.is_file():
        raise UserError("Không thấy file. Hãy nhập đường dẫn đầy đủ, ví dụ /home/ten/phim.mp4")
    return _started("media", lambda job: _register(job, path, path.name, body.stt))


@app.post("/api/media/{media_id}/view")
def media_view(media_id: str) -> dict:
    if not _get(_media, media_id, "Video")["info"]["vcodec"]:
        raise UserError("File này chỉ có tiếng, không có hình.")
    return _started("media", lambda job: _view(job, media_id))


# ── Nhận dạng (STT) ──────────────────────────────────────────────────────────

class SttIn(BaseModel):
    lang: str
    media: str = ""


def _speech(job: Job, media_id: str) -> Path:
    m = _get(_media, media_id, "File")
    if "speech" not in m:
        out = config.WORK_DIR / f"{uuid.uuid4().hex}.16k.wav"
        stt.extract(job, m["path"], m["info"], out)
        m["speech"] = out
    return m["speech"]


def _asset_url(name: str) -> str:
    return f"/api/stt/asset/{name}?v={stt.FILES[name]['sha256'][:12]}"


@app.get("/api/stt/models")
def stt_models() -> dict:
    return {"langs": [{**x, "size": stt.FILES[x["model"]]["size"], "ready": stt.ready(x["model"])} for x in stt.LANGS.values()]}


@app.get("/api/stt/asset/{name}")
def stt_asset(name: str):
    if name not in stt.FILES or not (path := stt.cached(name)):
        raise HTTPException(404, "Chưa có file này trên server.")
    return FileResponse(path, media_type="application/wasm" if name.endswith(".wasm") else "application/octet-stream",
                        headers={"Cache-Control": "private, max-age=31536000, immutable"})


@app.post("/api/stt/download")
def stt_download(body: SttIn) -> dict:
    stt.language(body.lang)
    return _started("stt", lambda job: stt.prepare(job, body.lang))


@app.post("/api/stt/prepare")
def stt_prepare(body: SttIn) -> dict:
    """Chuẩn bị cho trình duyệt tự nhận dạng: audio 16 kHz và địa chỉ các file model trên chính app này."""
    stt.language(body.lang)
    _get(_media, body.media, "File")

    def run(job: Job) -> dict:
        audio = _speech(job, body.media)
        stt.prepare(job, body.lang)
        return {"audio": f"/api/file/{_token(audio)}", "model": _asset_url(stt.LANGS[body.lang]["model"]), "vad": _asset_url(stt.VAD),
                "wasm": [_asset_url(stt.WASM_RELAXED), _asset_url(stt.WASM)]}

    return _started("stt", run)


@app.post("/api/stt/transcribe")
def stt_transcribe(body: SttIn) -> dict:
    stt.language(body.lang)
    _get(_media, body.media, "File")
    return _started("stt", lambda job: {"cues": [c.dict() for c in stt.to_cues(stt.transcribe(job, _speech(job, body.media), body.lang))]})


class WordIn(BaseModel):
    text: str = Field(max_length=1000)
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    join: bool = False


@app.post("/api/stt/cues")
def stt_cues(words: list[WordIn]) -> dict:
    return {"cues": [c.dict() for c in stt.to_cues([w.model_dump() for w in words])]}


# ── TTS ──────────────────────────────────────────────────────────────────────

class VoiceIn(BaseModel):
    model: Literal["v3turbo", "v3nano"] = "v3turbo"
    voice: str = ""
    temperature: float = Field(0.8, ge=0.1, le=1.5)

    def params(self) -> dict:
        return {"temperature": self.temperature} if self.model == "v3turbo" else {}


@app.post("/api/tts/voices")
def tts_voices(body: VoiceIn) -> dict:
    return _started("voices", lambda job: tts.voices(job, body.model))


class PreviewIn(VoiceIn):
    text: str = Field(max_length=2000)
    force: bool = False


@app.post("/api/tts/preview")
def tts_preview(body: PreviewIn) -> dict:
    def run(job: Job) -> dict:
        job.update(message="Đang đọc thử…")
        path = tts.clip(job, body.model, body.voice, body.text, body.params(), preview=True, force=body.force)
        if not path:
            raise UserError("Câu này không có chữ nào để đọc.")
        return {"url": f"/api/file/{_token(path)}", "duration": sf.info(path).duration}

    return _started("preview", run)


@app.get("/api/tts/preview-cache")
def cache_size() -> dict:
    return tts.preview_cache_size()


@app.delete("/api/tts/preview-cache")
def cache_clear() -> dict:
    tts.clear_preview_cache()
    return tts.preview_cache_size()


class RenderIn(VoiceIn):
    cues: list[CueIn] = Field(min_length=1, max_length=10000)
    media: str | None = None
    mode: Literal["speed_push", "speed_cut", "push", "auto"] = "speed_push"
    max_speed: float = Field(1.5, ge=1, le=3)


def _read_cues(job: Job, body: RenderIn, cues: list, session: live.Live | None = None) -> list[Path | None]:
    """Đọc song song, trả về clip theo thứ tự cue. Các câu trùng lời chỉ đọc một lần.
    session: phiên đang xem, quyết định câu nào đọc trước và nhận từng clip ngay khi xong."""
    picker = session.picker if session else live.Picker(cues)
    clips: list[Path | None] = [None] * len(cues)
    workers = tts.prepare(job, body.model)
    t0, done, n, count = time.monotonic(), 0, 0, len(picker.groups)
    job.update(0, f"Đang đọc {len(cues)} câu…")
    pool = ThreadPoolExecutor(workers, thread_name_prefix="tts")
    running = {}
    try:
        while True:
            # Chỉ giao vừa đủ số luồng, để khi tua thì câu ở vị trí mới được đọc ngay.
            while len(running) < workers and (text := picker.take()) is not None:
                running[pool.submit(tts.clip, job, body.model, body.voice, text, body.params(), preview=False)] = picker.groups[text]
            if not running:
                return clips
            for f in wait(running, return_when=FIRST_COMPLETED).done:
                job.check()
                ids = running.pop(f)
                try:
                    path = f.result()
                except (UserError, jobs.Cancelled):
                    raise
                except Exception as e:
                    raise UserError(f"Lỗi khi đọc câu {cues[ids[0]].index}: {e}") from e
                for i in ids:
                    clips[i] = path
                if session:
                    session.add(ids, path)
                done += len(ids)
                n += 1
                eta = ""
                if n >= max(3, workers):
                    left = (time.monotonic() - t0) / n * (count - n)
                    eta = f", còn khoảng {int(left // 60)}:{int(left % 60):02}"
                job.update(0.95 * done / len(cues), f"Đã đọc {done}/{len(cues)} câu{eta}")
    finally:
        pool.shutdown(cancel_futures=True)  # câu đang đọc dở (vài giây) phải chạy nốt


def _render(job: Job, body: RenderIn, cues: list, duration: float, session: live.Live | None = None) -> dict:
    t0 = time.monotonic()
    clips = _read_cues(job, body, cues, session)
    sr, lengths = 48_000, []
    for p in clips:
        if p:
            x, sr = timeline.load_clip(p)
            lengths.append(len(x))
        else:
            lengths.append(0)
    if not any(lengths):
        raise UserError("Phụ đề không có câu nào để đọc.")
    total = round(duration * sr)
    placed = timeline.plan(cues, lengths, sr, total, body.mode, body.max_speed)

    def progress(n: int) -> None:
        job.check()
        job.update(0.95 + 0.05 * n / len(placed), "Đang ghép vào timeline…")

    track_id = uuid.uuid4().hex
    path = config.WORK_DIR / f"{track_id}.wav"
    timeline.write_track(path, placed, lambda i: timeline.load_clip(clips[i])[0], sr, total, progress)
    _tracks[track_id] = {"path": path, "duration": total / sr, "media": body.media}
    return {"track": track_id, "url": f"/api/file/{_token(path)}", "duration": total / sr,
            "seconds": round(time.monotonic() - t0, 1),
            "report": [{"cue": p.cue, "at": p.at / sr, "speed": p.speed, "shift": round(p.shift, 2),
                        "cut": round(p.cut, 2), "flags": p.flags} for p in placed]}


@app.post("/api/tts/render")
def tts_render(body: RenderIn) -> dict:
    cues = [c.cue() for c in body.cues]
    video = _get(_media, body.media, "Video") if body.media else None
    duration = video["info"]["duration"] if video else max(c.end for c in cues) / 1000 + 0.5
    return _started("render", lambda job: _render(job, body, cues, duration))


# ── Lồng tiếng trong khi xem ─────────────────────────────────────────────────

class LiveIn(RenderIn):
    media: str
    position: float = Field(0, ge=0)


class PositionIn(BaseModel):
    position: float = Field(0, ge=0)


@app.post("/api/live")
def live_start(body: LiveIn) -> dict:
    """Render như bình thường, nhưng nghe được từng câu ngay khi đọc xong. Chỉ giữ một phiên."""
    duration = _get(_media, body.media, "Video")["info"]["duration"]
    cues = [c.cue() for c in body.cues]
    session = live.Live(cues, duration, body.mode, body.max_speed, body.position)
    for old in _lives.values():
        old.job.cancel()
    _lives.clear()
    session.job = jobs.start("live", lambda job: _render(job, body, cues, duration, session))
    _lives[session.job.id] = session
    return {"job": session.job.id}


@app.get("/api/live/{job_id}")
def live_state(job_id: str, gen: int = -1, after: int = 0) -> dict:
    return _get(_lives, job_id, "Phiên lồng tiếng").state(gen, max(after, 0))


@app.post("/api/live/{job_id}/seek")
def live_seek(job_id: str, body: PositionIn) -> dict:
    session = _get(_lives, job_id, "Phiên lồng tiếng")
    session.seek(body.position)
    return session.state(-1, 0)


@app.get("/api/live/{job_id}/clip/{gen}/{n}")
def live_clip(job_id: str, gen: int, n: int) -> Response:
    if not (found := _get(_lives, job_id, "Phiên lồng tiếng").clip(gen, n)):
        raise HTTPException(404, "Câu này đã được xếp lại.")
    buf = io.BytesIO()
    sf.write(buf, *found, format="WAV", subtype="PCM_16")
    return Response(buf.getvalue(), media_type="audio/wav", headers={"Cache-Control": "no-store"})


# ── Bỏ thoại gốc ─────────────────────────────────────────────────────────────

def _stem(media_id: str) -> separate.Stem:
    m = _get(_media, media_id, "Video")
    with _stem_lock:
        if "stem" not in m or not m["stem"].usable():
            m["stem"] = separate.Stem(m["path"], m["info"])
        return m["stem"]


@app.post("/api/media/{media_id}/separate")
def separate_start(media_id: str, body: PositionIn) -> dict:
    """Bỏ thoại cả video, từ vị trí đang xem trước. Gọi lại khi đang chạy thì chỉ đổi vị trí."""
    stem = _stem(media_id)
    stem.position = body.position

    def run(job: Job) -> dict:
        stem.ensure(job)
        return stem.state()   # phải khác None: UI hiểu kết quả rỗng là đã hủy

    with _stem_lock:
        if not stem.job or stem.job.status != "running" or stem.job.cancelled:
            stem.job = jobs.start("separate", run)
        return {"job": stem.job.id}


@app.get("/api/media/{media_id}/stem")
def stem_state(media_id: str) -> dict:
    return _get(_get(_media, media_id, "Video"), "stem", "Âm nền đã bỏ thoại").state()


@app.get("/api/media/{media_id}/stem/{chunk}")
def stem_chunk(media_id: str, chunk: int, strip_db: float = Query(mixer.STRIP_MAX, ge=0)) -> Response:
    stem = _get(_get(_media, media_id, "Video"), "stem", "Âm nền đã bỏ thoại")
    if not 0 <= chunk < stem.chunks or not stem.done[chunk]:
        raise HTTPException(404, "Đoạn này chưa bỏ thoại xong.")
    return Response(stem.chunk(chunk, mixer.keep_ratio(strip_db)), media_type="audio/wav", headers={"Cache-Control": "no-store"})


def _output(stem: str, ext: str) -> Path:
    """Tên file mới trong output/, không ghi đè bản cũ."""
    stem = re.sub(r"[^\w\-. ]", "_", stem).strip(". ")[:100] or "output"
    n = 1
    while (path := config.OUTPUT_DIR / (f"{stem}.{ext}" if n == 1 else f"{stem} ({n}).{ext}")).exists():
        n += 1
    return path


def _export(job: Job, stem: str, ext: str, make) -> dict:
    """Ghi vào work/ trước, xong mới đưa sang output/, để không để lại file dở dang."""
    tmp = config.WORK_DIR / f"{uuid.uuid4().hex}.{ext}"
    try:
        make(tmp)
        out = _output(stem, ext)
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
    return {"url": f"/api/file/{_token(out)}", "path": str(out), "name": out.name}


class ExportIn(BaseModel):
    track: str
    format: Literal["wav", "flac", "mp3", "m4a"] = "wav"


@app.post("/api/tts/export")
def tts_export(body: ExportIn) -> dict:
    track = _get(_tracks, body.track, "Track TTS")
    stem = _media[track["media"]]["name"] if track["media"] else "tts"
    return _started("export", lambda job: _export(
        job, f"{stem}.tts", body.format,
        lambda out: media.convert_audio(job, track["path"], out, body.format, track["duration"])))


# ── Mixer ────────────────────────────────────────────────────────────────────

class MixIn(BaseModel):
    track: str
    media: str
    highpass: int = Field(80, ge=0, le=1000)
    denoise: float = Field(10, ge=0, le=40)
    background_db: float = Field(-3, ge=-60, le=12)
    voice_db: float = Field(0, ge=-30, le=12)
    duck_db: float = Field(10, ge=0, le=19)
    strip_voice: bool = False         # bỏ thoại gốc khỏi âm nền
    strip_db: float = Field(mixer.STRIP_MAX, ge=6, le=mixer.STRIP_MAX)
    start: float = Field(0, ge=0)
    kind: Literal["audio", "video"] = "audio"
    format: Literal["wav", "flac", "mp3", "m4a"] = "wav"
    cues: list[CueIn] | None = None  # phụ đề mềm kèm theo video

    def options(self) -> dict:
        return self.model_dump(include={"highpass", "denoise", "background_db", "voice_db", "duck_db", "strip_db"})

    def sources(self) -> tuple[dict, dict]:
        video, track = _get(_media, self.media, "Video"), _get(_tracks, self.track, "Track TTS")
        if abs(track["duration"] - video["info"]["duration"]) > 0.05:
            raise UserError("Track TTS được tạo cho video khác. Hãy tạo lại track ở tab TTS với video này.")
        return video, track

    def stem(self, job: Job, start: float = 0.0, length: float | None = None) -> separate.Stem | None:
        if not self.strip_voice or not _media[self.media]["info"]["acodec"]:
            return None
        stem = _stem(self.media)
        stem.ensure(job, start, length)
        return stem


@app.post("/api/mix/preview")
def mix_preview(body: MixIn) -> dict:
    video, track = body.sources()
    start = min(body.start, max(0.0, video["info"]["duration"] - 1))
    length = min(30.0, video["info"]["duration"] - start)

    def run(job: Job) -> dict:
        out = config.WORK_DIR / f"{uuid.uuid4().hex}.wav"
        mixer.mix_audio(job, video["path"], video["info"], track["path"], body.options(), out, "wav", start, length,
                        body.stem(job, start, length))
        return {"url": f"/api/file/{_token(out)}", "start": start, "length": length}

    return _started("mix", run)


@app.post("/api/mix/export")
def mix_export(body: MixIn) -> dict:
    video, track = body.sources()
    path, info, opts = video["path"], video["info"], body.options()

    def run(job: Job) -> dict:
        stem = body.stem(job)
        if body.kind == "audio":
            return {"kind": "audio", **_export(job, f"{video['name']}.mix", body.format, lambda out: mixer.mix_audio(
                job, path, info, track["path"], opts, out, body.format, stem=stem))}
        subs = None
        try:
            if body.cues:
                subs = config.WORK_DIR / f"{uuid.uuid4().hex}.srt"
                subs.write_text(srt.dump([c.cue() for c in body.cues]), encoding="utf-8")
            return {"kind": "video", **_export(job, f"{video['name']}.vi", mixer.video_ext(info), lambda out: mixer.mix_video(
                job, path, info, track["path"], opts, out, subs, stem))}
        finally:
            if subs:
                subs.unlink(missing_ok=True)

    return _started("mix", run)


def clean_work_dir(max_age_s: int = 24 * 3600) -> None:
    for f in config.WORK_DIR.iterdir():
        if f.is_file() and time.time() - f.stat().st_mtime > max_age_s:
            f.unlink(missing_ok=True)


app.mount("/", StaticFiles(directory=config.STATIC_DIR, html=True), name="static")
