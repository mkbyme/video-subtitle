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

DEFAULT_REFINE_PROMPT = """Bạn là biên tập viên phụ đề phim. Bạn nhận câu gốc và bản dịch nháp do máy dịch, nhiệm vụ là sửa bản nháp cho đúng và tự nhiên như lời thoại thật.

Quy tắc:
- Đối chiếu từng câu với câu gốc. Sửa chỗ dịch sai nghĩa, thiếu ý, thừa ý hoặc dịch từng chữ cứng nhắc.
- Dựa vào các câu xung quanh để hiểu ai đang nói với ai, rồi chọn cách xưng hô hợp quan hệ nhân vật và giữ nhất quán.
- Nếu có bảng thuật ngữ (glossary), bắt buộc dùng đúng cách dịch trong bảng, thay cho cách gọi khác trong bản nháp.
- Câu nháp đã đúng và tự nhiên thì giữ nguyên, không sửa chỉ để cho khác đi.
- Câu ngắn gọn để kịp đọc thành tiếng trong thời gian hiển thị.
- Giữ nguyên các thẻ đánh dấu và số thứ tự trong yêu cầu. Không gộp, không bỏ câu, không chuyển ý từ câu này sang câu khác.
- Chỉ trả về bản đã sửa, không giải thích hay ghi chú."""

DEFAULT_SUGGEST_PROMPT = """Bạn trích xuất tên riêng từ phụ đề. Mỗi mục đầu vào có dạng:
[số]
Gốc: câu gốc
Dịch: câu dịch

Hãy tìm tên riêng trong câu gốc và cách gọi tương ứng đang dùng trong câu dịch. Mỗi tên một dòng, đúng dạng:
LOẠI|tên gốc|tên dịch

LOẠI là một trong:
- NGƯỜI: tên người, họ, biệt danh
- ĐỊA DANH: thành phố, núi, sông, quốc gia, nơi chốn có tên riêng
- TỔ CHỨC: môn phái, triều đại, gia tộc, thế lực
- DANH XƯNG: chức danh, tước hiệu gắn với nhân vật

Ví dụ, với "Gốc: 李世民到长安了。" và "Dịch: Lý Thế Dân đến Trường An rồi." thì trả về:
NGƯỜI|李世民|Lý Thế Dân
ĐỊA DANH|长安|Trường An

Quy tắc:
- Chỉ chép phần tên. Tuyệt đối không chép cả câu thoại, ví dụ sai: NGƯỜI|李世民到长安了|Lý Thế Dân đến Trường An rồi
- Không liệt kê từ thông thường, đại từ, động từ hay lời chào.
- Chép chính xác từng chữ như trong câu gốc và câu dịch. Mỗi tên chỉ ghi một lần.
- Không giải thích. Không có tên riêng nào thì để trống."""

DEFAULTS = {
    "method": "",                # "gtxFreeAPI" (Google miễn phí), "llm" hoặc "offline"; trống: xem settings()
    "google_chunk_size": 500,    # ký tự mỗi request
    "google_concurrent_lines": 100,
    "google_delay_ms": 200,
    "base_url": "http://localhost:11434/v1",
    "model": "",
    "temperature": 0.3,
    "timeout": 180,
    "batch_size": 30,
    "translate_concurrency": 1,  # nhiều server local và gói API miễn phí không chịu được gọi dồn
    "tts_workers": None,         # None: tự chọn, xem tts_plan
    "tts_cores": None,
    "system_prompt": DEFAULT_PROMPT,
    "refine_prompt": DEFAULT_REFINE_PROMPT,
    "suggest_prompt": DEFAULT_SUGGEST_PROMPT,
    "source_lang": "auto",
    "target_lang": "vi",
}
_lock = threading.Lock()


def cpus() -> int:
    return len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1


def _tts_auto(cores: int | None = None) -> dict:
    """Giá trị khi ô trong tab Cài đặt để trống: biến môi trường, rồi mới tới mặc định.
    Mặc định dừng ở 4 core: đo trên Ryzen 7 5825U, dùng 8 core chỉ nhanh hơn trong khoảng sai số."""
    def env(name: str, default: int) -> int:
        try:
            return max(int(os.environ.get(name) or 0), 0) or default
        except ValueError:
            return default
    cores = min(cores or env("VIDEOSUB_TTS_CORES", min(max(cpus() // 2, 1), 4)), cpus())
    return {"cores": cores, "workers": min(env("VIDEOSUB_TTS_WORKERS", cores), cores)}


def tts_plan() -> tuple[int, int]:
    """(số câu đọc song song, số luồng ONNX). Các câu dùng chung một pool ONNX và mỗi câu tự góp
    một luồng, nên tổng số core là khoảng workers + threads - 1."""
    saved = settings()
    auto = _tts_auto(saved["tts_cores"])
    workers = min(saved["tts_workers"] or auto["workers"], auto["cores"])
    return workers, auto["cores"] - workers + 1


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
    values = {k: saved.get(k, v) for k, v in DEFAULTS.items()}
    values["method"] = values["method"] or ("llm" if ai_configured(values) else "gtxFreeAPI")
    return values


def ai_configured(cfg: dict) -> bool:
    """Server chỉ có một model (vLLM, llama.cpp) không cần tên model, nên base URL riêng cũng tính là đã cấu hình."""
    return bool(cfg["model"].strip()) or cfg["base_url"].strip() != DEFAULTS["base_url"]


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
    workers, threads = tts_plan()
    return {**settings(), "cpus": cpus(), "tts_auto": _tts_auto(settings()["tts_cores"]),
            "tts_plan": {"workers": workers, "cores": workers + threads - 1}, "has_key": bool(key), "key_masked": masked, "key_source": source,
            "default_prompt": DEFAULT_PROMPT, "default_refine_prompt": DEFAULT_REFINE_PROMPT, "default_suggest_prompt": DEFAULT_SUGGEST_PROMPT}


def save_settings(values: dict, key: str | None = None) -> None:
    """key=None: giữ key cũ; key="": xóa key đã lưu."""
    with _lock:
        data = {**_read(), **{k: v for k, v in values.items() if k in DEFAULTS}}
        # Không lưu giá trị trùng mặc định, để bản sau đổi mặc định (nhất là prompt) thì máy cũ cũng nhận được.
        data = {k: v for k, v in data.items() if k not in DEFAULTS or v != DEFAULTS[k]}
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
