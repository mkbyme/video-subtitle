# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands and layout

```bash
bash setup.sh                                  # fetch VieNeu-TTS, venv, TTS model
PORT=11080 bash run.sh [--skip-model]          # check environment, then python app.py (one port for UI and API)
bash install.sh                                # the README's curl one-liner: clone or update, setup, run
.venv/bin/pytest                               # all tests (pytest.ini limits them to tests/)
.venv/bin/pytest tests/test_core.py -k <name>  # single test
```

- `videosub/`: `api.py` (FastAPI routes), `jobs.py` (background jobs, cancellable subprocesses and coroutines), `translator.py` (Google and LLM translation), `offline.py` (local CTranslate2 translation), `store.py` (pinned model downloads), `llm.py` (HTTP errors, chat call, connection test, name suggestions), `names.py`, `srt.py`, `stt.py`, `tts.py`, `timeline.py`, `media.py`, `mixer.py`, `separate.py` (removes speech from the original audio), `live.py` (dubbing while watching), `config.py`.
- `modules.txt` pins the upstream commits; `fetch-modules.sh` downloads them for both `setup.sh` and the `Dockerfile`.
- The Docker image writes all data to `VIDEOSUB_DATA=/data`. `.github/workflows/docker.yml` tests it and pushes amd64 + arm64 to GHCR.
- The image compiles its own FFmpeg with every decoder and demuxer but only the encoders and muxers the app writes: a new output format must be added to `Dockerfile` (configure names differ, e.g. `movtext`). It also leaves out `gradio`, `librosa` and `pytest`.
- Without `VIDEOSUB_PASSWORD` only a localhost `Host` is accepted. With it, any host is, behind HTTP Basic.
- `static/`: plain HTML/JS, no build step. `names.js` holds the shared helpers and the name manager; `stt.js` and `stt-worker.js` hold the speech recognition tab; `live.js` holds live dubbing; `theme.js` holds the light/dark switch (loaded in `<head>`; colours must use the `light-dark()` variables in `style.css`); `app.js` holds the rest.
- Long work returns `{"job": id}` and the UI polls `/api/jobs/{id}`. Raise `UserError` for messages meant for the user.
- Media, tracks and file tokens live in memory only; subtitles are kept by the browser (localStorage).
- `srt.split_long` (the Tách câu button) breaks the one-to-one match between source and translated cues. The UI therefore sets `S.source = null` and keeps the earlier pair in `S.unsplit` for undo and name suggestions; clear it with `dropUnsplit` whenever other subtitles are loaded.
- `timeline.plan` is pure and works in samples. `write_track` must produce exactly `total` samples.
- `README.md` has the user guide first, then the original spec.

`VieNeu-TTS/` is an independent upstream git clone, ignored by this repo and possibly absent: `setup.sh` fetches it at the commit in `modules.txt`. Changes inside it are not versioned here, so keep integration code in the root project and call into it.

## What is being built

A local Python web app, started with `bash run.sh` (checks venv, `ffmpeg` and model, then runs `python app.py`), with four tabs that feed each other, plus a settings tab (`config.DEFAULTS`; TTS parallelism resolves UI value, then env, then auto in `config.tts_plan`):

1. **Nhận dạng**: video or audio in, `.srt` in the source language out, through TinyASR in the browser (default) or on the server.
2. **Dịch**: text or `.srt` in, translated `.srt` out, through Google's free endpoint (default until an AI is configured), any **OpenAI-compatible** endpoint (OpenAI, OpenRouter, Ollama, vLLM, local proxy), or AI Offline (zh → vi and en → vi only). The UI exposes base URL, API key, model, temperature, timeout, lines per batch, a connection test, and an editable system prompt with reset to default. Translation must preserve SRT indexes and timestamps and follow the name map.
   - The API key is masked in the UI, may come from env or an untracked local config, and must never be logged or committed.
   - Name maps are `Key=Value` lines (`Jin=Lý`) in `name/<lang>/<domain>.txt` (e.g. `name/vi/lich_su.txt`), chosen from a dropdown, uploadable/editable, and saved back after AI translation for reuse.
3. **TTS & Video Sync**: takes the translated `.srt`; voice list with refresh, voice preview from typed text or one cue, video with subtitle overlay, quick re-translate with another map. Exports audio **exactly as long as the source video**.
4. **Mixer**: extracts the original audio, optionally removes its speech, denoises/ducks it, mixes in the TTS track, exports audio or video. Also starts live dubbing.

Preview audio goes in its own gitignored folder (`preview_cache/` and `.cache/` are already ignored), keyed by `hash(voice_id + text + params)`, with a clear button.

## Speech recognition (`stt.py`, `static/stt-worker.js`)

- Browser and server run the same upstream `tinyasr*.wasm` (the server through `wasmtime`), so results match and no Rust or Node is needed. `_Engine` and `stt-worker.js` drive the same C API: change both together. One language per run; TinyASR never guesses it.
- `stt_models.json` pins every file by commit URL, size and SHA-256. The server downloads each once into `.cache/stt` (file name includes the hash) and the browser only fetches `/api/stt/asset/...`, never Hugging Face. Keep it that way.
- To bump TinyASR, update URLs, sizes and hashes together, and recheck `include/tinyasr.h`. Do not add it to `modules.txt`: its repo carries over 1 GB of models. The PyPI package `tinyasr` is an unrelated GPL binding without Linux arm64.
- `to_cues` is pure and shared by both modes. `extract` must write a 44-byte WAV header, because the worker skips exactly that.
- Media opened with `stt=true` may be audio only and has no browser proxy yet; `/api/media/{id}/view` makes it when the TTS or Mixer tab opens.
- `wasmtime` is pinned exactly because its Python API changes between majors.

## Translation (`translator.py`, `llm.py`)

Pure Python with `httpx`; it replaced the `subtitle-translator` CLI in December 2026 to drop Node and its ~660 packages. Do not reintroduce that dependency, even though the original spec in `README.md` asks for it.

- `method` is `gtxFreeAPI` (Google), `llm` or `offline`. Unset, `config.settings()` picks `llm` only if a model or a non-default base URL is saved.
- Only cue text is sent. Results are cached per cue in `.cache/translate.db`; everything that changes the output belongs in the cache key, speed settings and the API key do not.
- `_Run.batch` is shared by both methods: it retries 429/5xx, splits a batch when its content is the problem, keeps the source text of cues that still fail, and raises `_Stop` when more calls are pointless (401/403/404, unreachable host, quota gone).
- LLM: batches of `[TRANSLATE_N]…[/TRANSLATE_N]`, so a custom prompt must not tell the model to drop tags or output SRT. Glossary terms found in the batch go in the prompt; cues that break them get one strict retry.
- `refine` (the "AI biên tập lại" button) improves an existing translation from any method through the same `_ai` and `_process`, with `refine_prompt`, `[SOURCE_N]` next to the draft in `[TRANSLATE_N]`, and more context. It needs a configured AI whatever `method` is, and cues that fail keep the draft, never the source. The UI keeps the earlier version in `S.unrefined`; clear it with `dropUnrefined` whenever other subtitles are loaded.
- The tag instructions in `_ai` stay in code because `_parse_reply` depends on them; style rules belong in the editable prompts.
- Google: `translateHtml`, one array element per line. Names are substituted before sending inside `<span translate="no">`; without it Google alters them. With `sl=auto` those cues are detected as Vietnamese and returned untranslated, so the source language is guessed from the script first.
- `google_concurrent_lines` caps cues in flight across requests, not requests.
- `llm.pick_names` filters suggestions in code because models copy whole dialogue lines; keep that filter independent of the editable `suggest_prompt`.
- Connection failure and slow response are different errors (`ApiError.kind`), and connecting times out after 5 s.

## Offline translation (`offline.py`)

- Two one-way Marian models on the server through `ctranslate2`, pinned in `offline_models.json` by commit, size and SHA-256. There is no browser mode: HachimiMT-60-QT has no official ONNX, and the community export does not load in Transformers.js.
- Glossary terms are replaced by `MARKS` before translating and restored after. Both models copied every mark in our tests but mangle Vietnamese names left in the source, so do not substitute names directly. Lost or repeated marks are retried with other marks; only then is the cue translated without them and reported.
- English must be sent one sentence at a time (the model drops the rest). Do not set `no_repeat_ngram_size`: it corrupts Chinese names.
- Bump `RULES` when sentence splitting or name handling changes, because it is part of the cache key. A model bump changes the key through its commit.
- In the HTML, `data-method` lists the methods an element is shown for.

## Speech removal and live dubbing (`separate.py`, `live.py`, `static/live.js`)

- Spleeter 2-stem through `onnxruntime`, pinned in `separate_models.json`. Only numpy is used for the STFT, because the Docker image has no scipy or librosa. The Hugging Face repo of the ONNX export states no license; MIT is upstream Spleeter's.
- `Stem` holds two sample-aligned 44.1 kHz WAVs (original, background) and processes independent chunks in any order. Extraction runs outside any job, so cancelling one user does not break another.
- Live dubbing is the normal render job plus a `Live` session: `Picker` chooses the next cue from the playing position, `timeline.plan_ready` places finished cues incrementally. Fed from the start it must equal `timeline.plan`; a test checks this. A placed clip never moves within one `gen`; seeking outside the ready range starts a new `gen`.
- `runJob` returns `null` only for a cancelled job, so every job must return a non-null result.
- In the browser all sound is scheduled on one 44.1 kHz `AudioContext` that follows `video.currentTime`. `createMediaElementSource` can run only once per element, so the graph is kept and `plain` carries normal playback. Levels in `live.js` mirror `mixer.graph` except `denoise`.

## Integrating VieNeu-TTS (Python >= 3.10, uv)

```python
from vieneu import Vieneu
tts = Vieneu()                       # v3 Turbo; ONNX without torch on CPU, PyTorch on CUDA
tts.list_preset_voices()             # [(label, voice_id), ...]: pass voice_id, not label
wav = tts.infer(text, voice=voice_id)   # mono float32 ndarray at tts.sample_rate
```

- Read `tts.sample_rate` rather than hardcoding it: 48 kHz for v3 Turbo, 24 kHz for `mode="v3nano"` (lighter, for weak CPUs).
- Weights download from Hugging Face on first load. Load once and share the instance.
- `videosub/__init__.py` sets `OPENBLAS_NUM_THREADS=1` and must run before numpy is imported. Otherwise OpenBLAS spins on every core for the engine's tiny per-frame matmuls and starves ONNX (2.4x slower at 13 cores).
- Renders call one shared model from several threads (`config.tts_plan`), so `tts._engine` replaces the ONNX engine's private `_lock` with a no-op. Recheck that `infer` keeps its state local when bumping the VieNeu commit.
- `infer_batch(texts, voice=...)` uses one voice per call. It only runs faster on CUDA; on CPU it is sequential.
- v3 Turbo has no `speed` parameter, and `**kwargs` swallows unknown arguments silently. Change tempo afterwards (e.g. ffmpeg `atempo`). v3 Nano's `infer` does take `speed`.
- `apps/srt_speech.py` already has `parse_srt`, `lay_on_timeline` and `write_audio`, without importing Gradio. `lay_on_timeline` pushes later cues back when a clip overruns and ends with the last clip, so it does **not** satisfy the "exact video duration" requirement by itself.
- `apps/user_voices.py` stores cloned voices in `~/.vieneu/`; call `load_user_voices(tts)` to include them in the list. Avoid `tts.save_voices()` with no path: it rewrites the packaged preset file.

## Working inside VieNeu-TTS

Install with `uv sync` (CPU) or `uv sync --extra cuda` (GPU), run `uv run vieneu-web`, test with `uv run --group dev pytest [tests/test_factory.py -k <name>]`. `uv sync` alone omits pytest, because `default-groups` is empty.
