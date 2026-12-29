"""Bọc VieNeu-TTS: một model dùng chung, danh sách voice, cache clip."""
from __future__ import annotations

import contextlib
import gc
import hashlib
import json
import os
import shutil
import threading
import uuid
from pathlib import Path

import numpy as np
import soundfile as sf

from . import config, srt
from .jobs import Job, UserError
from .model_check import MODELS, available

_lock = threading.RLock()  # giữ khi nạp/đổi model; chỉ có một model trong RAM, mọi luồng dùng chung
_idle = threading.Condition(_lock)
_active = 0  # số lượt đang dùng model: chưa về 0 thì chưa được đổi model
_serial = contextlib.nullcontext()  # thành Lock khi backend không gọi song song được
_tts = None
_kind = ""
_threads = 0


def _engine(kind: str, job: Job | None = None):
    """Gọi khi đang giữ _lock và không có lượt nào dùng model khác."""
    global _tts, _kind, _threads, _serial
    if kind not in MODELS:
        raise UserError("Model TTS không hợp lệ.")
    threads = config.tts_plan()[1]
    # Số luồng chỉ đổi được khi nạp lại; đang có câu đọc dở thì dùng tiếp, lần rảnh sau mới nạp.
    if _tts is not None and _kind == kind and (_active or _threads == threads):
        return _tts
    if job:
        job.update(message="Đang nạp model TTS…" if available(kind) else "Đang tải model TTS lần đầu, có thể lâu…")
    if _tts is not None:
        _tts.close()
        _tts, _kind = None, ""
        gc.collect()
    try:
        from vieneu import Vieneu
        tts = Vieneu(mode=kind, threads=threads)
    except Exception as e:  # noqa: BLE001 - thư viện ném nhiều loại lỗi
        raise UserError(f"Không nạp được model {kind}: {e}. Nếu chưa tải model, chạy: bash setup.sh") from e
    if getattr(tts, "backend", "") == "onnx":
        # Thư viện khóa cả lượt đọc, nhưng InferenceSession.run gọi song song được và trạng thái
        # sinh là biến cục bộ, nên bỏ khóa. Rẻ hơn nhiều so với nạp mỗi luồng một model.
        tts.engine._lock = contextlib.nullcontext()
        _serial = contextlib.nullcontext()
    else:
        _serial = threading.Lock()
    _tts, _kind, _threads = tts, kind, threads
    return _tts


@contextlib.contextmanager
def _use(kind: str, job: Job):
    """Mượn model. Nhiều lượt cùng model chạy song song; muốn đổi model thì chờ các lượt kia xong."""
    global _active
    while not _lock.acquire(timeout=0.3):
        job.check()
        job.update(message="Đang chờ model TTS…")
    try:
        while _active and _kind != kind:
            job.check()
            job.update(message="Đang chờ lượt đọc bằng model khác xong…")
            _idle.wait(0.3)
        tts = _engine(kind, job)
        _active += 1
    finally:
        _lock.release()
    try:
        yield tts
    finally:
        with _idle:
            _active -= 1
            _idle.notify_all()


def prepare(job: Job, kind: str) -> int:
    """Nạp model trước khi render; trả về số câu nên đọc song song."""
    with _use(kind, job) as tts:
        return config.tts_plan()[0] if getattr(tts, "backend", "") == "onnx" else 1


def voices(job: Job, kind: str) -> dict:
    with _use(kind, job) as tts, _lock:
        from apps.user_voices import load_user_voices
        saved = set(load_user_voices(tts))
        items = [{"id": vid, "label": label, "saved": vid in saved} for label, vid in tts.list_preset_voices()]
        return {"voices": items, "default": getattr(tts, "_default_voice", None)}


def _key(tts, kind: str, voice: str, text: str, params: dict) -> str:
    # Voice clone có thể được lưu lại cùng tên với giọng khác, nên hash cả embedding.
    emb = np.asarray(tts.get_preset_voice(voice).get("speaker_emb"), dtype=np.float32).tobytes()
    raw = json.dumps([kind, voice, text, params], ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(raw + emb).hexdigest()[:32]


def clip(job: Job, kind: str, voice: str, text: str, params: dict, *, preview: bool, force: bool = False) -> Path | None:
    """File WAV của một câu; None nếu câu không có gì để đọc. Render dùng lại clip đã nghe thử.
    Gọi được từ nhiều luồng cùng lúc."""
    text = srt.spoken(text)
    if not any(ch.isalnum() for ch in text):
        return None
    with _use(kind, job) as tts:
        job.check()
        try:
            tts.get_preset_voice(voice)
        except ValueError:
            raise UserError(f"Không có voice “{voice}”. Bấm làm mới danh sách.") from None
        name = _key(tts, kind, voice, text, params) + ".wav"
        dirs = [config.PREVIEW_DIR, config.TTS_CACHE_DIR]
        path = (dirs[0] if preview else dirs[1]) / name
        # Tên riêng cho mỗi lượt: hai luồng có thể cùng đọc một câu.
        tmp = path.with_suffix(f".{uuid.uuid4().hex}.part")
        try:
            if force:
                for d in dirs:
                    (d / name).unlink(missing_ok=True)
            for d in dirs:
                if (d / name).exists():
                    if d / name != path:
                        shutil.copyfile(d / name, tmp)
                        os.replace(tmp, path)
                    return path
            kwargs = {"temperature": params["temperature"]} if kind == "v3turbo" else {}
            with _serial:
                wav = np.asarray(tts.infer(text, voice=voice, **kwargs), dtype=np.float32).reshape(-1)
            if not wav.size:
                return None
            sf.write(tmp, np.clip(wav, -1, 1), int(tts.sample_rate), format="WAV", subtype="PCM_16")
            os.replace(tmp, path)
            return path
        finally:
            tmp.unlink(missing_ok=True)


def preview_cache_size() -> dict:
    files = list(config.PREVIEW_DIR.glob("*.wav"))
    return {"files": len(files), "bytes": sum(f.stat().st_size for f in files)}


def clear_preview_cache() -> None:
    for f in config.PREVIEW_DIR.glob("*.wav"):
        f.unlink(missing_ok=True)
