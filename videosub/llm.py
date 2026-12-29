"""Các lời gọi OpenAI-compatible trực tiếp từ Python: test kết nối và gợi ý map tên.
Việc dịch đi qua CLI của subtitle-translator (translator.py)."""
from __future__ import annotations

import re
import time
from urllib.parse import urlsplit

import httpx

from . import config, names
from .jobs import Job, UserError


def endpoint(base_url: str) -> str:
    """Cùng quy tắc với completeOpenAICompatUrl của subtitle-translator."""
    url = base_url.strip().rstrip("/")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise UserError("Base URL phải bắt đầu bằng http:// hoặc https://")
    if url.endswith("/chat/completions"):
        return url
    if re.search(r"/v\d+/(responses|completions)$", url):
        return url.rsplit("/", 1)[0] + "/chat/completions"
    if re.search(r"/v\d+$", url):
        return url + "/chat/completions"
    if parts.path in ("", "/"):
        return f"{parts.scheme}://{parts.netloc}/v1/chat/completions"
    return url


def chat(messages: list[dict], cfg: dict, key: str, timeout: float | None = None) -> str:
    body = {"messages": messages, "temperature": cfg["temperature"], "stream": False}
    if cfg["model"].strip():
        body["model"] = cfg["model"].strip()
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    url = endpoint(cfg["base_url"])
    try:
        r = httpx.post(url, json=body, headers=headers, timeout=timeout or cfg["timeout"])
    except httpx.TimeoutException:
        raise UserError("Endpoint không trả lời kịp (hết timeout).") from None
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError) as e:
        raise UserError(config.redact(f"Không kết nối được tới {url}: {e}", key)) from None
    if r.status_code >= 400:
        hint = {401: "API key sai hoặc thiếu", 403: "API key không có quyền", 404: "sai URL hoặc tên model",
                429: "bị giới hạn lượt gọi hoặc hết hạn mức"}.get(r.status_code, "endpoint báo lỗi")
        raise UserError(config.redact(f"HTTP {r.status_code}: {hint}. {r.text[:300]}", key))
    try:
        content = r.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise UserError("Endpoint trả về dữ liệu không đúng chuẩn OpenAI chat completions.") from None
    return content or ""


def test(cfg: dict, key: str) -> dict:
    t = time.monotonic()
    reply = chat([{"role": "user", "content": "Reply with exactly: OK"}], cfg, key, min(cfg["timeout"], 60))
    return {"ms": round((time.monotonic() - t) * 1000), "reply": config.redact(reply.strip()[:80], key)}


_SUGGEST = """Từ các cặp câu phụ đề gốc và bản dịch, hãy liệt kê tên riêng (người, địa danh, môn phái, triều đại, chức danh đặc thù) và cách dịch đang dùng.
Mỗi dòng đúng dạng: TênGốc=TênDịch
Chép chính xác chữ trong câu gốc và trong bản dịch. Không liệt kê từ thông thường. Không giải thích. Nếu không có thì để trống."""


def suggest_names(job: Job, pairs: list[tuple[str, str]], cfg: dict, key: str) -> list[dict]:
    """Chỉ nhận cặp mà cả hai vế thật sự xuất hiện trong phụ đề, để loại tên model bịa ra."""
    found: dict[str, str] = {}
    size = 80
    source = "\n".join(a for a, _ in pairs)
    target = "\n".join(b for _, b in pairs).casefold()
    for i in range(0, len(pairs), size):
        job.check()
        job.update(i / len(pairs), f"Đang tìm tên riêng: câu {i + 1}/{len(pairs)}")
        block = "\n".join(f"{a.replace(chr(10), ' ')} => {b.replace(chr(10), ' ')}" for a, b in pairs[i:i + size])
        reply = chat([{"role": "system", "content": _SUGGEST}, {"role": "user", "content": block}], cfg, key)
        reply = re.sub(r"<think>.*?</think>", "", reply, flags=re.S)
        for line in reply.splitlines():
            line = re.sub(r"^[-*•\s]+", "", line)
            for k, v in names.parse(line)[0]:
                if k in source and v.casefold() in target:
                    found.setdefault(k, v)
    return [{"key": k, "value": v} for k, v in found.items()]
