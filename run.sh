#!/usr/bin/env bash
# Kiểm tra môi trường rồi chạy app.
#   bash run.sh [--skip-model]
#   PORT=8080 bash run.sh      đổi cổng (mặc định 11080)
#   HOST=0.0.0.0 VIDEOSUB_PASSWORD=mat-khau bash run.sh      cho máy khác trong mạng truy cập
# --check: chỉ kiểm tra môi trường, không chạy app.
# --skip-model: chạy khi chưa có model TTS (chỉ dùng tab Dịch và Mixer).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
SKIP=0; CHECK=0; ARGS=()
for a in "$@"; do
  case "$a" in --skip-model) SKIP=1 ;; --check) CHECK=1 ;; *) ARGS+=("$a") ;; esac
done
ERR=0
err() { printf '\033[31m✖ %s\033[0m\n  → %s\n' "$1" "$2" >&2; ERR=1; }

command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null || err "Thiếu ffmpeg/ffprobe" "sudo apt install ffmpeg"
[ -d subtitle-translator ] || err "Thiếu thư mục subtitle-translator/" "bash setup.sh"
[ -d VieNeu-TTS ] || err "Thiếu thư mục VieNeu-TTS/" "bash setup.sh"
if ! .venv/bin/python -c 'import fastapi, uvicorn, httpx, vieneu, apps' 2>/dev/null; then
  err "Chưa có venv hoặc thiếu thư viện Python" "bash setup.sh"
elif [ "$SKIP" = 0 ] && ! .venv/bin/python -m videosub.model_check v3turbo >/dev/null 2>&1; then
  err "Chưa tải model VieNeu-TTS v3 Turbo" "bash setup.sh   (hoặc: bash run.sh --skip-model)"
fi
[ -x subtitle-translator/node_modules/.bin/tsx ] || err "subtitle-translator chưa cài dependencies" "bash setup.sh"
[ "$ERR" = 0 ] || exit 1
[ "$CHECK" = 0 ] || exit 0
exec .venv/bin/python app.py ${ARGS[@]+"${ARGS[@]}"}
