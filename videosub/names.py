"""Bộ map tên riêng `Key=Value` trong name/<ngôn ngữ>/<chủ đề>.txt."""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from . import config
from .jobs import UserError

_LANG = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?")
_DOMAIN = re.compile(r"\w[\w\- ]{0,63}")
MAX_BYTES = 2 * 1024 * 1024


def _path(lang: str, domain: str) -> Path:
    domain = unicodedata.normalize("NFC", domain)
    if not _LANG.fullmatch(lang):
        raise UserError("Mã ngôn ngữ không hợp lệ (ví dụ đúng: vi, en, zh-hant).")
    if not _DOMAIN.fullmatch(domain) or domain != domain.strip():
        raise UserError("Tên bộ chỉ gồm chữ, số, dấu cách, _ và - (tối đa 64 ký tự).")
    return config.NAME_DIR / lang / f"{domain}.txt"


def parse(text: str) -> tuple[list[tuple[str, str]], list[dict]]:
    """Trả về (các cặp, các lỗi). Bỏ qua dòng trống và dòng ghi chú bắt đầu bằng #."""
    pairs, issues, seen = [], [], {}
    for n, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = (p.strip() for p in line.partition("="))
        if not sep:
            issues.append({"line": n, "message": "thiếu dấu ="})
        elif not key:
            issues.append({"line": n, "message": "tên gốc trống"})
        elif not value:
            issues.append({"line": n, "message": f"“{key}” chưa có tên dịch"})
        elif key in seen:
            issues.append({"line": n, "message": f"“{key}” trùng với dòng {seen[key]}"})
        else:
            seen[key] = n
            pairs.append((key, value))
    return pairs, issues


_WORD = r"[^\W\u2e80-\uffff]"  # chữ của ngôn ngữ viết có dấu cách; chữ Hán, kana, hangul không tính


def pattern(keys: list[str], flags: int = 0) -> re.Pattern | None:
    """Regex tìm các tên, tên dài trước. Tên chữ Latin chỉ khớp nguyên từ: "Jin" không khớp "Jinx" nhưng khớp "Jin来了"."""
    def one(key: str) -> str:
        left = f"(?<!{_WORD})" if re.match(_WORD, key[0]) else ""
        right = f"(?!{_WORD})" if re.match(_WORD, key[-1]) else ""
        return left + re.escape(key) + right
    return re.compile("|".join(one(k) for k in sorted(keys, key=len, reverse=True)), flags) if keys else None


def list_all() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if config.NAME_DIR.is_dir():
        for d in sorted(config.NAME_DIR.iterdir()):
            if d.is_dir() and _LANG.fullmatch(d.name):
                out[d.name] = sorted(p.stem for p in d.glob("*.txt") if _DOMAIN.fullmatch(p.stem))
    return out


def read(lang: str, domain: str) -> str:
    try:
        return _path(lang, domain).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise UserError(f"Không có bộ name {lang}/{domain}.") from None


def save(lang: str, domain: str, text: str, *, create: bool = False) -> None:
    path = _path(lang, domain)
    if create and path.exists():
        raise UserError(f"Bộ {lang}/{domain} đã tồn tại.")
    if len(text.encode()) > MAX_BYTES:
        raise UserError("Bộ name quá lớn (tối đa 2 MB).")
    if issues := parse(text)[1]:
        raise UserError("Chưa lưu được: " + "; ".join(f"dòng {i['line']}: {i['message']}" for i in issues[:5]))
    path.parent.mkdir(parents=True, exist_ok=True)
    config.write_atomic(path, text.replace("\r\n", "\n").rstrip("\n") + "\n" if text.strip() else "")


def rename(lang: str, domain: str, new: str) -> None:
    src, dst = _path(lang, domain), _path(lang, new)
    if not src.exists():
        raise UserError(f"Không có bộ name {lang}/{domain}.")
    if dst.exists():
        raise UserError(f"Bộ {lang}/{new} đã tồn tại.")
    src.rename(dst)


def delete(lang: str, domain: str) -> None:
    _path(lang, domain).unlink(missing_ok=True)
