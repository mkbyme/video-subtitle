#!/usr/bin/env bash
# Cài đặt mọi thứ app cần, vào trong thư mục project (không cần sudo).
# Chạy lại được nhiều lần. Tùy chọn: --no-model để bỏ qua bước tải model TTS.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
TOOLS="$ROOT/.tools"
WITH_MODEL=1
[ "${1:-}" = "--no-model" ] && WITH_MODEL=0

say() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
die() { printf '\033[31mLỖI: %s\033[0m\n' "$*" >&2; exit 1; }

command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null \
  || die "Thiếu ffmpeg. Cài bằng: sudo apt install ffmpeg"
command -v curl >/dev/null || die "Thiếu curl. Cài bằng: sudo apt install curl"
command -v git >/dev/null || die "Thiếu git. Cài bằng: sudo apt install git"

# Hai module nguồn mở, ghim ở phiên bản đã kiểm thử với app. Thư mục đã có thì giữ nguyên.
fetch_module() { # <thư mục> <url> <commit>
  if [ -e "$1" ]; then echo "Đã có: $1"; return; fi
  echo "Tải $1 từ $2"
  local tmp="$ROOT/.tools/fetch-$1"
  rm -rf "$tmp" && mkdir -p "$tmp"
  git -C "$tmp" init -q && git -C "$tmp" remote add origin "$2"
  git -C "$tmp" fetch -q --depth 1 origin "$3" || die "Không tải được $2"
  git -C "$tmp" -c advice.detachedHead=false checkout -q FETCH_HEAD
  mv "$tmp" "$ROOT/$1"
}
say "Module nguồn mở"
fetch_module subtitle-translator https://github.com/rockbenben/subtitle-translator.git 3e9cc059b7ffc720c6706e62968abba957542afe
fetch_module VieNeu-TTS https://github.com/pnnbao97/VieNeu-TTS.git 63aead5deb7b21c1301c6e4dcd6be1edf19a1bbb

say "Python venv"
PY="${PYTHON:-python3}"
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 10))' || die "Cần Python >= 3.10"
[ -x .venv/bin/python ] || "$PY" -m venv .venv || die "Không tạo được venv. Thử: sudo apt install python3-venv"
.venv/bin/python -m pip install -q --upgrade pip
.venv/bin/python -m pip install -q -r requirements.txt -e ./VieNeu-TTS

say "Node.js"
node_ok() { "$1" -e 'process.exit(+process.versions.node.split(".")[0] >= 24 ? 0 : 1)' 2>/dev/null; }
if command -v node >/dev/null && node_ok node; then
  echo "Dùng Node của hệ thống: $(node -v)"
elif [ -x "$TOOLS/node/bin/node" ] && node_ok "$TOOLS/node/bin/node"; then
  echo "Đã có: $("$TOOLS/node/bin/node" -v)"
else
  case "$(uname -s)-$(uname -m)" in
    Linux-x86_64) PLAT=linux-x64 ;;
    Linux-aarch64) PLAT=linux-arm64 ;;
    Darwin-arm64) PLAT=darwin-arm64 ;;
    Darwin-x86_64) PLAT=darwin-x64 ;;
    *) die "Chưa hỗ trợ tự tải Node cho máy này; hãy tự cài Node >= 24" ;;
  esac
  BASE=https://nodejs.org/dist/latest-v24.x
  TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
  curl -fsSL "$BASE/SHASUMS256.txt" -o "$TMP/sums"
  LINE="$(grep -E "node-v[0-9.]+-$PLAT\.tar\.gz$" "$TMP/sums")" || die "Không thấy bản Node cho $PLAT"
  FILE="${LINE##* }"
  echo "Tải $FILE"
  curl -fL --progress-bar "$BASE/$FILE" -o "$TMP/$FILE"
  if command -v sha256sum >/dev/null; then SUM="$(sha256sum "$TMP/$FILE")"; else SUM="$(shasum -a 256 "$TMP/$FILE")"; fi
  [ "${SUM%% *}" = "${LINE%% *}" ] || die "Checksum của Node không khớp, dừng lại"
  mkdir -p "$TMP/node" && tar -xzf "$TMP/$FILE" -C "$TMP/node" --strip-components=1
  mkdir -p "$TOOLS" && rm -rf "$TOOLS/node" && mv "$TMP/node" "$TOOLS/node"
fi
if ! { command -v node >/dev/null && node_ok node; }; then export PATH="$TOOLS/node/bin:$PATH"; fi

say "Dependencies của subtitle-translator"
YARN="$TOOLS/yarn/node_modules/.bin/yarn"
[ -x "$YARN" ] || npm install --silent --no-fund --no-audit --prefix "$TOOLS/yarn" yarn@1.22.22
(cd subtitle-translator && "$YARN" install --frozen-lockfile --non-interactive --silent)

if [ "$WITH_MODEL" = 1 ]; then
  say "Model VieNeu-TTS v3 Turbo (lần đầu tải khá lâu)"
  .venv/bin/python -m videosub.model_check --download v3turbo
fi
say "Xong. Chạy app bằng: bash run.sh"
