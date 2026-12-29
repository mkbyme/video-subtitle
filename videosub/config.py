"""Đường dẫn và cấu hình dịch. API key chỉ nằm ở env hoặc config.local.json (0600)."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("VIDEOSUB_DATA") or ROOT)  # nơi ghi dữ liệu; Docker đặt thành /data
TRANSLATOR_DIR = ROOT / "subtitle-translator"
TRANSLATOR_BUNDLE = os.environ.get("VIDEOSUB_TRANSLATOR", "")  # CLI đã gói thành một file (Docker)
NAME_DIR = DATA / "name"
STATIC_DIR = ROOT / "static"
CACHE_DIR = DATA / ".cache"
WORK_DIR = CACHE_DIR / "work"          # upload, proxy, track tạm
TTS_CACHE_DIR = CACHE_DIR / "tts"      # clip của lần render đầy đủ
PREVIEW_DIR = DATA / "preview_cache"   # clip nghe thử
OUTPUT_DIR = DATA / "output"
CONFIG_FILE = DATA / "config.local.json"
ENV_KEYS = ("VIDEOSUB_API_KEY", "OPENAI_API_KEY")

DEFAULT_PROMPT = """Bạn là dịch giả phụ đề phim chuyên nghiệp, dịch sang tiếng Việt tự nhiên như lời thoại thật.

Quy tắc:
- Dịch đúng nghĩa và sắc thái, câu ngắn gọn để kịp đọc thành tiếng trong thời gian hiển thị.
- Chọn cách xưng hô hợp với quan hệ nhân vật và bối cảnh, giữ nhất quán từ đầu đến cuối.
- Nếu có bảng thuật ngữ (glossary), bắt buộc dùng đúng cách dịch trong bảng.
- Tên riêng tiếng Trung không có trong bảng: dùng âm Hán Việt, không dùng pinyin.
- Giữ nguyên các thẻ đánh dấu và số thứ tự trong yêu cầu. Mỗi dòng dịch riêng, không gộp, không bỏ dòng.
- Chỉ trả về bản dịch, không giải thích hay ghi chú."""

DEFAULTS = {
    "base_url": "http://localhost:11434/v1",
    "model": "",
    "temperature": 0.3,
    "timeout": 180,
    "batch_size": 30,
    "system_prompt": DEFAULT_PROMPT,
    "source_lang": "auto",
    "target_lang": "vi",
}
_lock = threading.Lock()


def ensure_dirs() -> None:
    if not NAME_DIR.exists() and DATA != ROOT and (ROOT / "name").is_dir():
        shutil.copytree(ROOT / "name", NAME_DIR)  # bộ name mẫu cho lần chạy đầu
    for d in (WORK_DIR, TTS_CACHE_DIR, PREVIEW_DIR, OUTPUT_DIR, NAME_DIR):
        d.mkdir(parents=True, exist_ok=True)


def write_atomic(path: Path, text: str, mode: int = 0o644) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def _read() -> dict:
    try:
        data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def settings() -> dict:
    saved = _read()
    return {k: saved.get(k, v) for k, v in DEFAULTS.items()}


def api_key() -> tuple[str, str]:
    """(key, nguồn). Key lưu trong app được ưu tiên hơn env."""
    if key := str(_read().get("api_key") or "").strip():
        return key, "config"
    for name in ENV_KEYS:
        if key := os.environ.get(name, "").strip():
            return key, name
    return "", ""


def public_settings() -> dict:
    key, source = api_key()
    masked = ("•" * 8 + (key[-4:] if len(key) >= 12 else "")) if key else ""
    return {**settings(), "has_key": bool(key), "key_masked": masked, "key_source": source,
            "default_prompt": DEFAULT_PROMPT}


def save_settings(values: dict, key: str | None = None) -> None:
    """key=None: giữ key cũ; key="": xóa key đã lưu."""
    with _lock:
        data = {**_read(), **{k: v for k, v in values.items() if k in DEFAULTS}}
        if key is not None:
            data.pop("api_key", None)
            if key.strip():
                data["api_key"] = key.strip()
        write_atomic(CONFIG_FILE, json.dumps(data, ensure_ascii=False, indent=2), 0o600)


def redact(text: str, *keys: str) -> str:
    for key in (*keys, api_key()[0]):
        if key:
            text = text.replace(key, "***")
    return text
