"""Dịch qua CLI của subtitle-translator (method `llm`)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import config, srt
from .jobs import Job, UserError, run_process
from .llm import endpoint

_PROGRESS = re.compile(r"^(\d+)/(\d+)$")


def find_node() -> str | None:
    local = config.ROOT / ".tools/node/bin/node"
    for node in (shutil.which("node"), str(local) if local.exists() else None):
        if node:
            try:
                v = subprocess.run([node, "-v"], capture_output=True, text=True, timeout=10).stdout
                if int(v.lstrip("v").split(".")[0]) >= 24:
                    return node
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
    return None


def problem() -> str:
    if not find_node():
        return "Thiếu Node.js >= 24. Chạy: bash setup.sh"
    if not config.TRANSLATOR_BUNDLE and not (config.TRANSLATOR_DIR / "node_modules/.bin/tsx").exists():
        return "subtitle-translator chưa cài dependencies. Chạy: bash setup.sh"
    return ""


def translate(job: Job, cues: list[srt.Cue], cfg: dict, key: str, terms: list[tuple[str, str]],
              *, use_cache: bool = True) -> dict:
    if msg := problem():
        raise UserError(msg)
    # Câu trống không gửi đi: CLI bỏ qua chúng, và số câu phải khớp lại khi đọc kết quả.
    todo = [c for c in cues if c.text.strip()]
    if not todo:
        raise UserError("Không có nội dung để dịch.")
    lang = cfg["target_lang"]
    payload = {
        "translationMethod": "llm",
        "targetLanguages": [lang],
        "translationConfigs": {"llm": {
            "url": endpoint(cfg["base_url"]), "apiKey": key, "model": cfg["model"].strip(),
            "temperature": cfg["temperature"], "contextWindow": cfg["batch_size"],
            "contextBatchSize": cfg["translate_concurrency"]}},
        "systemPrompt": cfg["system_prompt"],
        "requestTimeoutSec": cfg["timeout"],
        "glossaryEnabled": bool(terms),
        "activeGlossaryPresetId": "map",
        "glossaryPresets": [{"id": "map", "name": "map", "terms": [
            {"source": k, "target": v, "targetLang": lang} for k, v in terms]}],
    }
    job.update(0, "Đang khởi động bộ dịch…")
    # mkdtemp tạo thư mục 0700, nên file chứa key không ai khác đọc được.
    with tempfile.TemporaryDirectory(prefix="videosub-") as tmp:
        settings = Path(tmp, "settings.json")
        settings.touch(0o600)
        settings.write_text(json.dumps(payload), encoding="utf-8")
        # Đánh số lại 1..n cho CLI; index gốc được gắn lại từ `todo` ở dưới.
        Path(tmp, "in.srt").write_text(
            srt.dump([srt.Cue(i, c.start, c.end, c.text) for i, c in enumerate(todo, 1)]), encoding="utf-8")
        cli = [config.TRANSLATOR_BUNDLE] if config.TRANSLATOR_BUNDLE else [
            str(config.TRANSLATOR_DIR / "node_modules/tsx/dist/cli.mjs"), "scripts/cli.ts"]
        cmd = [find_node() or "node", *cli, "-i", f"{tmp}/in.srt", "-m", "llm", "-f", cfg["source_lang"], "-t", lang, "-o", f"{tmp}/out",
               "-s", str(settings)]
        cmd += ["--cache-file", str(config.CACHE_DIR / "translate-cache.json")] if use_cache else ["--no-cache"]
        notes: list[str] = []

        def on_output(line: str) -> None:
            if m := _PROGRESS.match(line):
                done, total = int(m[1]), max(1, int(m[2]))
                job.update(done / total, f"Đang dịch {done}/{total} dòng")
            elif line.startswith(("⚠", "last error", "✖", "error", "fatal")):
                notes.append(config.redact(line, key))
            elif line.startswith("rate-limited"):
                job.update(message="Bị giới hạn lượt gọi, đang chờ…")

        env = {k: v for k, v in os.environ.items() if k not in (*config.ENV_KEYS, "VIDEOSUB_PASSWORD")}
        code, tail = run_process(cmd, job=job, on_output=on_output, cwd=tmp if config.TRANSLATOR_BUNDLE else str(config.TRANSLATOR_DIR), env=env)
        out = Path(tmp, "out", f"in.{lang}.srt")
        if code not in (0, 1) or not out.exists():
            detail = "\n".join(notes) or config.redact(tail[-500:], key)
            raise UserError(f"Dịch thất bại (mã {code}).\n{detail}")
        result = srt.parse(out.read_text(encoding="utf-8"))

    if [(c.start, c.end) for c in result] != [(c.start, c.end) for c in todo]:
        raise UserError("Bộ dịch trả về phụ đề không khớp mốc thời gian với bản gốc.")
    texts = {id(c): r.text for c, r in zip(todo, result)}
    merged = [srt.Cue(c.index, c.start, c.end, texts.get(id(c), c.text)) for c in cues]
    kept = [i for i, (a, b) in enumerate(zip(cues, merged)) if code == 1 and a.text.strip() and a.text == b.text]
    return {"cues": [c.dict() for c in merged], "partial": code == 1, "notes": notes, "untranslated": kept}
