"""Bọc VieNeu-TTS: một model dùng chung, danh sách voice, cache clip."""
from __future__ import annotations

import gc
import hashlib
import json
import os
import shutil
import threading
from pathlib import Path

import numpy as np
import soundfile as sf

from . import config, srt
from .jobs import Job, UserError
from .model_check import MODELS, available

_lock = threading.RLock()  # model không an toàn khi gọi song song; cũng giữ RAM ở mức một model
_tts = None
_kind = ""


def _engine(kind: str, job: Job | None = None):
    """Gọi khi đang giữ _lock."""
    global _tts, _kind
    if kind not in MODELS:
        raise UserError("Model TTS không hợp lệ.")
    if _tts is not None and _kind == kind:
        return _tts
    if job:
        job.update(message="Đang nạp model TTS…" if available(kind) else "Đang tải model TTS lần đầu, có thể lâu…")
    if _tts is not None:
        _tts.close()
        _tts, _kind = None, ""
        gc.collect()
    try:
        from vieneu import Vieneu
        engine = Vieneu(mode=kind)
    except Exception as e:  # noqa: BLE001 - thư viện ném nhiều loại lỗi
        raise UserError(f"Không nạp được model {kind}: {e}. Nếu chưa tải model, chạy: bash setup.sh") from e
    _tts, _kind = engine, kind
    return _tts


def voices(job: Job, kind: str) -> dict:
    with _lock:
        tts = _engine(kind, job)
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
    """File WAV của một câu; None nếu câu không có gì để đọc. Render dùng lại clip đã nghe thử."""
    text = srt.spoken(text)
    if not any(ch.isalnum() for ch in text):
        return None
    while not _lock.acquire(timeout=0.3):
        job.check()
        job.update(message="Đang chờ lượt đọc trước xong…")
    try:
        job.check()
        tts = _engine(kind, job)
        try:
            tts.get_preset_voice(voice)
        except ValueError:
            raise UserError(f"Không có voice “{voice}”. Bấm làm mới danh sách.") from None
        name = _key(tts, kind, voice, text, params) + ".wav"
        dirs = [config.PREVIEW_DIR, config.TTS_CACHE_DIR]
        path = (dirs[0] if preview else dirs[1]) / name
        if force:
            for d in dirs:
                (d / name).unlink(missing_ok=True)
        for d in dirs:
            if (d / name).exists():
                if d / name != path:
                    shutil.copyfile(d / name, path)
                return path
        kwargs = {"temperature": params["temperature"]} if kind == "v3turbo" else {}
        wav = np.asarray(tts.infer(text, voice=voice, **kwargs), dtype=np.float32).reshape(-1)
        if not wav.size:
            return None
        tmp = path.with_suffix(".part")
        sf.write(tmp, np.clip(wav, -1, 1), int(tts.sample_rate), format="WAV", subtype="PCM_16")
        os.replace(tmp, path)
        return path
    finally:
        _lock.release()


def preview_cache_size() -> dict:
    files = list(config.PREVIEW_DIR.glob("*.wav"))
    return {"files": len(files), "bytes": sum(f.stat().st_size for f in files)}


def clear_preview_cache() -> None:
    for f in config.PREVIEW_DIR.glob("*.wav"):
        f.unlink(missing_ok=True)
