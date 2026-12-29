#!/usr/bin/env bash
# Tải (hoặc cập nhật), cài đặt và chạy app bằng một lệnh:
#   curl -fsSL https://raw.githubusercontent.com/mkbyme/video-subtitle/main/install.sh | bash
# Biến tùy chọn: PORT (mặc định 11080), VIDEOSUB_DIR (mặc định ~/video-subtitle), HOST, VIDEOSUB_PASSWORD.
# Trên Android, chạy trong Termux: script tự cài Ubuntu (proot, không cần root) rồi cài app trong đó.
set -euo pipefail

RAW="${VIDEOSUB_RAW:-https://raw.githubusercontent.com/mkbyme/video-subtitle/main/install.sh}"

# App nằm trong Ubuntu nên không thấy được từ Termux; file này mở lại app mà không cần tải gì.
termux_launcher() {
  local file="$HOME/video-subtitle.sh"
  {
    echo '#!/usr/bin/env bash'
    echo '# Chạy app đã cài trong Ubuntu (proot). Do install.sh tạo, sẽ bị ghi đè khi cài lại.'
    printf 'DIR=%q\n' "${VIDEOSUB_DIR:-}"
    cat <<'EOF'
termux-wake-lock 2>/dev/null || true
vars=()
for v in PORT HOST VIDEOSUB_PASSWORD VIDEOSUB_API_KEY; do
  [ -z "${!v:-}" ] || vars+=("$v=${!v}")
done
exec proot-distro login ubuntu -- env ${vars[@]+"${vars[@]}"} bash -c '
  dir="${1:-$HOME/video-subtitle}"; shift
  [ -f "$dir/run.sh" ] || { echo "✖ Chưa cài xong app. Chạy lại lệnh cài bằng curl trong README." >&2; exit 1; }
  exec bash "$dir/run.sh" "$@"' _ "$DIR" "$@" </dev/null
EOF
  } > "$file"
  chmod +x "$file"
  echo "==> Lần sau chỉ cần chạy: bash ~/video-subtitle.sh"
}

termux() {
  echo "==> Termux: chuẩn bị Ubuntu"
  command -v proot-distro >/dev/null || { pkg update -y </dev/null && pkg install -y proot-distro </dev/null; }
  # "login" thất bại nghĩa là chưa cài.
  proot-distro login ubuntu -- true </dev/null >/dev/null 2>&1 || proot-distro install ubuntu </dev/null
  termux-wake-lock 2>/dev/null || true   # để Android không ngủ giữa chừng khi tắt màn hình
  termux_launcher
  local vars=() v
  for v in PORT HOST VIDEOSUB_PASSWORD VIDEOSUB_API_KEY VIDEOSUB_DIR; do
    [ -z "${!v:-}" ] || vars+=("$v=${!v}")
  done
  exec proot-distro login ubuntu -- env ${vars[@]+"${vars[@]}"} bash -c '
    set -e
    if ! command -v git >/dev/null || ! command -v ffmpeg >/dev/null || ! command -v curl >/dev/null || ! python3 -c "import ensurepip" 2>/dev/null; then
      export DEBIAN_FRONTEND=noninteractive
      apt-get update && apt-get install -y --no-install-recommends python3 python3-venv ffmpeg git curl ca-certificates
    fi
    curl -fsSL "$1" | bash' _ "$RAW" </dev/null
}

# Đặt trong hàm để bash đọc hết script trước khi chạy, tránh chạy dở khi mạng đứt.
main() {
  local repo="${VIDEOSUB_REPO:-https://github.com/mkbyme/video-subtitle.git}"
  local dir="${VIDEOSUB_DIR:-$HOME/video-subtitle}" before="" after=""
  if [ -n "${TERMUX_VERSION:-}" ] && command -v pkg >/dev/null; then termux; fi
  command -v git >/dev/null || { echo "✖ Thiếu git. Cài bằng: sudo apt install git" >&2; exit 1; }

  if [ -d "$dir/.git" ] && [ -f "$dir/videosub/api.py" ]; then
    echo "==> Cập nhật $dir"
    before="$(git -C "$dir" rev-parse HEAD)"
    git -C "$dir" pull -q --ff-only || echo "! Không cập nhật được, dùng bản đang có." >&2
    after="$(git -C "$dir" rev-parse HEAD)"
  elif [ -e "$dir" ] && [ -n "$(ls -A "$dir")" ]; then
    echo "✖ $dir đã có nội dung khác. Chọn chỗ khác bằng biến VIDEOSUB_DIR." >&2; exit 1
  else
    echo "==> Tải app về $dir"
    git clone -q "$repo" "$dir"
  fi
  cd "$dir"
  # Bỏ qua bước cài khi không có gì mới và môi trường đã đủ.
  if [ "$before" != "$after" ] || ! bash run.sh --check >/dev/null 2>&1; then
    bash setup.sh </dev/null
  fi
  exec bash run.sh </dev/null
}
main
