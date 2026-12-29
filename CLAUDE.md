# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands and layout

```bash
bash setup.sh                                  # venv, Node 24 in .tools/, yarn install, TTS model
PORT=11080 bash run.sh [--skip-model]          # check environment, then python app.py (one port for UI and API)
bash install.sh                                # the README's curl one-liner: clone or update, setup, run
.venv/bin/pytest                               # all tests (pytest.ini limits them to tests/)
.venv/bin/pytest tests/test_core.py -k <name>  # single test
```

- `videosub/`: `api.py` (FastAPI routes), `jobs.py` (background jobs, cancellable subprocesses), `translator.py` (runs the CLI), `llm.py` (connection test, name suggestions), `names.py`, `srt.py`, `tts.py`, `timeline.py`, `media.py`, `mixer.py`, `config.py`.
- `modules.txt` pins the upstream commits; `fetch-modules.sh` downloads them for both `setup.sh` and the `Dockerfile`.
- The Docker image bundles the translator CLI into one file (`VIDEOSUB_TRANSLATOR`) and writes all data to `VIDEOSUB_DATA=/data`. `.github/workflows/docker.yml` tests it and pushes amd64 + arm64 to GHCR.
- Without `VIDEOSUB_PASSWORD` only a localhost `Host` is accepted. With it, any host is, behind HTTP Basic.
- `static/`: plain HTML/JS, no build step. `names.js` holds the shared helpers and the name manager; `app.js` holds the rest.
- Long work returns `{"job": id}` and the UI polls `/api/jobs/{id}`. Raise `UserError` for messages meant for the user.
- Media, tracks and file tokens live in memory only; subtitles are kept by the browser (localStorage).
- `timeline.plan` is pure and works in samples. `write_track` must produce exactly `total` samples.
- `README.md` has the user guide first, then the original spec.

`subtitle-translator/` and `VieNeu-TTS/` are independent upstream git clones, ignored by this repo and possibly absent: `setup.sh` fetches them at the commits in `modules.txt`. Changes inside them are not versioned here, so keep integration code in the root project and call into them.

## What is being built

A local Python web app, started with `bash run.sh` (checks venv, `ffmpeg` and model, then runs `python app.py`), with three tabs that feed each other, plus a settings tab (`config.DEFAULTS`; TTS parallelism resolves UI value, then env, then auto in `config.tts_plan`):

1. **Dịch**: text or `.srt` in, translated `.srt` out, through any **OpenAI-compatible** endpoint (OpenAI, OpenRouter, Ollama, vLLM, local proxy). The UI exposes base URL, API key, model, temperature, timeout, lines per batch, a connection test, and an editable system prompt with reset to default. Translation must preserve SRT indexes and timestamps and follow the name map.
   - The API key is masked in the UI, may come from env or an untracked local config, and must never be logged or committed.
   - Name maps are `Key=Value` lines (`Jin=Lý`) in `name/<lang>/<domain>.txt` (e.g. `name/vi/lich_su.txt`), chosen from a dropdown, uploadable/editable, and saved back after AI translation for reuse.
2. **TTS & Video Sync**: takes the translated `.srt`; voice list with refresh, voice preview from typed text or one cue, video with subtitle overlay, quick re-translate with another map. Exports audio **exactly as long as the source video**.
3. **Mixer**: extracts the original audio, denoises/ducks it, mixes in the TTS track, exports audio or video.

Preview audio goes in its own gitignored folder (`preview_cache/` and `.cache/` are already ignored), keyed by `hash(voice_id + text + params)`, with a clear button.

## Integrating subtitle-translator (TypeScript, Node >= 24, Yarn 1)

It has no Python API and no general translation HTTP endpoint. Run its CLI as a subprocess with `cwd=subtitle-translator/`:

```bash
yarn install    # once
yarn cli -i /abs/in.srt -f zh -t vi -o /abs/outdir -s /abs/settings.json   # writes outdir/in.vi.srt
yarn cli --list-methods
```

- The spec's OpenAI-compatible provider is method `llm`. Its key is optional (local servers), and a bare host or `/v1` base URL is completed to `/v1/chat/completions`. The CLI's own default is `gtxFreeAPI` (Google, no key), so always set the method.
- Pass the key in the `-s` file (private temp file, deleted afterwards), not `--api-key`, which is visible in the process list. The CLI does not read keys from env.
- The parser keeps indexes and timestamps away from the model, and only cue text is sent. Batches use `[TRANSLATE_N]…[/TRANSLATE_N]` markers, so a custom system prompt must not tell the model to drop tags or to output SRT.
- There is no CLI connection-test command; send a small chat completion from Python instead.
- Exit codes: `0` ok; `1` finished, but some lines were kept as source text or a file failed (output may still be usable); `2` bad invocation; `130` cancelled.
- Translated lines are cached in `~/.translate-cli-cache.json` (`--no-cache`, `--cache-file`), so re-runs resume.
- Name map, prompt, temperature, timeout and batch size have no flags and go in the `-s` JSON. It is rejected unless it has `translationMethod` (string), `translationConfigs` (object) and `targetLanguages` (array). `contextWindow` is lines per batch, `contextBatchSize` is concurrent requests (1-50, `llm` default 1):
  ```json
  {"translationMethod": "llm", "targetLanguages": ["vi"],
   "translationConfigs": {"llm": {"url": "http://localhost:11434/v1", "apiKey": "", "model": "qwen3", "temperature": 0.3, "contextWindow": 50}},
   "systemPrompt": "...", "requestTimeoutSec": 180,
   "glossaryEnabled": true, "activeGlossaryPresetId": "m",
   "glossaryPresets": [{"id": "m", "name": "m", "terms": [{"source": "Jin", "target": "Lý", "targetLang": "vi"}]}]}
  ```
  Terms whose `targetLang` differs from the `-t` value are ignored.
- With LLM methods, matching glossary terms are added to each prompt, and a violating line gets one strict retry. With GTX and most other machine translation, the glossary only replaces source terms left untranslated, so mistranslated names stay wrong.

Engine: `scripts/cli.ts` → `src/app/lib/translation/pipeline.ts` (batching, retry, cache, glossary) → `services/` (providers); SRT/VTT/ASS parsing is in `formats/subtitle.ts`.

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

## Working inside the modules

| | subtitle-translator | VieNeu-TTS |
| --- | --- | --- |
| Install | `yarn install` | `uv sync` (CPU), `uv sync --extra cuda` (GPU) |
| Run | `yarn dev` (port 3000) | `uv run vieneu-web` |
| Tests | `yarn test` | `uv run --group dev pytest` |
| Single test | `yarn test src/app/subtitleCliSmoke.test.ts` | `uv run --group dev pytest tests/test_factory.py -k <name>` |
| Lint / build | `yarn lint` / `yarn build` | none configured |

`uv sync` alone omits pytest, because `default-groups` is empty.
