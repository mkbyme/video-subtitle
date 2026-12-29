#!/usr/bin/env bash
# Cài đặt mọi thứ app cần, vào trong thư mục project (không cần sudo).
# Chạy lại được nhiều lần. Tùy chọn: --no-model để bỏ qua bước tải model TTS.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
WITH_MODEL=1
[ "${1:-}" = "--no-model" ] && WITH_MODEL=0

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
die() { printf '\033[31mLỖI: %s\033[0m\n' "$*" >&2; exit 1; }

command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null \
  || die "Thiếu ffmpeg. Cài bằng: sudo apt install ffmpeg"
command -v curl >/dev/null || die "Thiếu curl. Cài bằng: sudo apt install curl"
command -v git >/dev/null || die "Thiếu git. Cài bằng: sudo apt install git"

say "Module nguồn mở"
bash fetch-modules.sh || die "Không tải được module. Kiểm tra mạng rồi chạy lại."

say "Python venv"
PY="${PYTHON:-python3}"
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 10))' || die "Cần Python >= 3.10"
[ -x .venv/bin/python ] || "$PY" -m venv .venv || die "Không tạo được venv. Thử: sudo apt install python3-venv"
.venv/bin/python -m pip install -q --upgrade pip
.venv/bin/python -m pip install -q -r requirements.txt -e ./VieNeu-TTS

if [ "$WITH_MODEL" = 1 ]; then
  say "Model VieNeu-TTS v3 Turbo (lần đầu tải khá lâu)"
  .venv/bin/python -m videosub.model_check --download v3turbo
fi
say "Xong. Chạy app bằng: bash run.sh"
