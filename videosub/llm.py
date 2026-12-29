"""Gọi endpoint OpenAI-compatible: hàm chat dùng chung, test kết nối và gợi ý name."""
from __future__ import annotations

import asyncio
import ipaddress
import re
import time
from collections import Counter
from urllib.parse import urlsplit

import httpx

from . import config, names
from .jobs import Job, UserError, run_async

CONNECT_TIMEOUT = 5.0


class ApiError(UserError):
    """kind: connect (không nối được), timeout (nối được nhưng trả lời quá lâu), http (có mã status), format."""

    def __init__(self, message: str, kind: str, status: int = 0, retry_after: float | None = None):
        super().__init__(message)
        self.kind, self.status, self.retry_after = kind, status, retry_after


def endpoint(base_url: str) -> str:
    """Điền nốt phần /v1/chat/completions nếu người dùng chỉ nhập host hoặc .../v1."""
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


def _connect_hint(url: str) -> str:
    host = urlsplit(url).hostname or ""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if host == "localhost" or (ip and ip.is_loopback):
        return ("Địa chỉ này là chính máy đang chạy app (trên Termux là điện thoại, trong Docker là container). "
                "Hãy kiểm tra server AI đã bật chưa.")
    if ip and ip.is_private:
        return ("Đây là địa chỉ trong mạng nội bộ. Hãy kiểm tra server còn chạy và hai máy cùng mạng. Trên Termux, dù "
                "trình duyệt vào được, Android hoặc VPN vẫn có thể chặn riêng Termux: xem quyền \"Thiết bị ở gần\" và "
                "quyền dùng Wi-Fi của Termux, rồi tắt thử VPN.")
    return "Hãy kiểm tra mạng và địa chỉ."


def retry_after(r: httpx.Response) -> float | None:
    try:
        return max(0.0, float(r.headers["retry-after"]))
    except (KeyError, ValueError):
        return None


async def post(client: httpx.AsyncClient, url: str, *, timeout: float, key: str = "", hint: str | None = None, **kw) -> httpx.Response:
    """POST, đổi mọi lỗi mạng và mã >= 400 thành ApiError có thông báo dễ hiểu."""
    where = f"{urlsplit(url).scheme}://{urlsplit(url).netloc.rpartition('@')[2]}"
    try:
        r = await client.post(url, timeout=httpx.Timeout(timeout, connect=min(timeout, CONNECT_TIMEOUT), pool=None), **kw)
    except (httpx.ConnectError, httpx.ConnectTimeout) as e:
        why = "không phản hồi" if isinstance(e, httpx.ConnectTimeout) else str(e) or type(e).__name__
        raise ApiError(config.redact(f"Không nối được tới {where} ({why}). {hint or _connect_hint(url)}", key), "connect") from None
    except httpx.TimeoutException:
        raise ApiError(f"Đã nối được tới {where} nhưng chờ quá {timeout:g} giây chưa có trả lời. "
                       "Hãy tăng Timeout hoặc giảm số dòng mỗi lần gọi.", "timeout") from None
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError) as e:
        raise ApiError(config.redact(f"Mất kết nối tới {where}: {e or type(e).__name__}", key), "http", 503) from None
    if r.status_code >= 400:
        text = {401: "API key sai hoặc thiếu", 403: "bị từ chối, API key không có quyền", 404: "sai URL hoặc tên model",
                429: "bị giới hạn lượt gọi hoặc hết hạn mức"}.get(r.status_code, "endpoint báo lỗi")
        raise ApiError(config.redact(f"HTTP {r.status_code}: {text}. {r.text[:300]}", key), "http", r.status_code, retry_after(r))
    return r


async def chat(client: httpx.AsyncClient, messages: list[dict], cfg: dict, key: str, timeout: float | None = None) -> str:
    body = {"messages": messages, "temperature": cfg["temperature"], "stream": False}
    if cfg["model"].strip():
        body["model"] = cfg["model"].strip()
    r = await post(client, endpoint(cfg["base_url"]), timeout=timeout or cfg["timeout"], key=key, json=body,
                   headers={"Authorization": f"Bearer {key}"} if key else {})
    try:
        content = r.json()["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise ApiError("Endpoint trả về dữ liệu không đúng chuẩn OpenAI chat completions.", "format") from None
    return content if isinstance(content, str) else ""


def strip_thinking(reply: str) -> str:
    return re.sub(r"^.*</think>", "", reply, flags=re.S)


def test(cfg: dict, key: str) -> dict:
    async def run() -> str:
        async with httpx.AsyncClient() as client:
            return await chat(client, [{"role": "user", "content": "Reply with exactly: OK"}], cfg, key, min(cfg["timeout"], 60))
    t = time.monotonic()
    reply = asyncio.run(run())
    return {"ms": round((time.monotonic() - t) * 1000), "reply": config.redact(reply.strip()[:80], key)}


# ── Gợi ý name ──────────────────────────────────────────────────────────────
# Model hay chép lại cả câu thoại, mà câu thoại thì dĩ nhiên có trong phụ đề. Vì vậy ngoài việc kiểm tra hai vế
# có thật, còn phải loại những gì không giống tên riêng.

_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
_SENTENCE = re.compile(r"[。！？!?…，,、；;：:“”\"「」『』《》()（）\[\]{}<>=|♪~\n]")
_EDGE = " \t*`'\"“”‘’「」『』《》"


def _parse_suggestion(line: str) -> tuple[str, str, str] | None:
    """(LOẠI, gốc, dịch) từ `LOẠI|gốc|dịch` hoặc `gốc=dịch` (khi người dùng tự viết prompt)."""
    line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", line)
    parts = [p.strip(_EDGE) for p in line.strip().strip("|").split("|")]
    if len(parts) != 3:
        parts = ["", *(p.strip(_EDGE) for p in line.split("="))]
    return (parts[0].upper(), parts[1], parts[2]) if len(parts) == 3 and parts[1] and parts[2] else None


def _name_like(key: str, value: str) -> bool:
    for s in (key, value):
        # Dấu chấm chỉ được nằm sau chữ viết tắt ở giữa tên: "Dr. Strange", "J.K. Rowling".
        if _SENTENCE.search(s) or s.endswith(".") or re.search(r"\w{4,}\.", s):
            return False
    if _CJK.search(key):
        if len(key) > (20 if re.search("[·・]", key) else 8):
            return False
    elif len(key.split()) > 5:
        return False
    return len(value.split()) <= 6 and not (_CJK.search(value) and len(value) > 20)


def _capitalized(value: str) -> bool:
    words = value.split()
    return sum(w[0].isupper() for w in words) * 2 > len(words)


def _bare(text: str) -> str:
    return re.sub(r"^[\W_]+|[\W_]+$", "", text)


def pick_names(replies: list[str], pairs: list[tuple[str, str]], target_lang: str) -> dict:
    """Lọc câu trả lời của AI. rejected: số dòng bị loại."""
    seen: dict[str, dict[str, str]] = {}  # tên gốc -> {tên dịch: loại}
    rejected = 0
    for line in "\n".join(replies).splitlines():
        if not line.strip() or line.strip().startswith("```"):
            continue
        item = _parse_suggestion(line)
        if item and _name_like(item[1], item[2]):
            seen.setdefault(item[1], {}).setdefault(item[2], item[0])
        else:
            rejected += 1
    found = []
    for key, values in seen.items():
        key_re = names.pattern([key])
        cues = [(a, b) for a, b in pairs if key_re.search(a)]
        inside = any(_bare(a) != _bare(key) for a, _ in cues)  # có câu dài hơn chính cái tên này
        votes: Counter[str] = Counter()
        for value, kind in values.items():
            value_re = names.pattern([value], re.I)
            # Lấy cách viết hoa thật trong bản dịch, vì model hay tự viết hoa từ thường.
            forms = Counter(m[0] for _, b in cues if (m := value_re.search(b)))
            for form, n in forms.items():
                if inside and (target_lang != "vi" or kind == "DANH XƯNG" or _capitalized(form)):
                    votes[form] += n
        if votes:
            found.append((len(cues), {"key": key, "value": votes.most_common(1)[0][0]}))
        else:
            rejected += 1
    found.sort(key=lambda f: -f[0])
    return {"pairs": [p for _, p in found], "rejected": rejected}


def suggest_names(job: Job, pairs: list[tuple[str, str]], cfg: dict, key: str) -> dict:
    if not config.ai_configured(cfg):
        raise UserError("Gợi ý name cần AI. Hãy nhập Base URL và model ở tab Cài đặt (vẫn dịch bằng Google được).")
    size = 80

    async def run() -> list[str]:
        replies, temperature = [], 0.0
        async with httpx.AsyncClient() as client:
            for i in range(0, len(pairs), size):
                job.update(i / len(pairs), f"Đang tìm tên riêng: câu {i + 1}/{len(pairs)}")
                block = "\n\n".join(f"[{n}]\nGốc: {' '.join(a.split())}\nDịch: {' '.join(b.split())}"
                                    for n, (a, b) in enumerate(pairs[i:i + size], i + 1))
                messages = [{"role": "system", "content": cfg["suggest_prompt"]}, {"role": "user", "content": block}]
                try:
                    reply = await chat(client, messages, {**cfg, "temperature": temperature}, key)
                except ApiError as e:
                    if e.status != 400 or temperature == cfg["temperature"]:
                        raise
                    temperature = cfg["temperature"]  # vài model chỉ nhận một mức temperature
                    reply = await chat(client, messages, cfg, key)
                replies.append(strip_thinking(reply))
        return replies

    return pick_names(run_async(job, run()), pairs, cfg["target_lang"])
