#!/usr/bin/env bash
# Tải các module trong modules.txt vào thư mục hiện hành. Thư mục đã có thì giữ nguyên.
#   bash fetch-modules.sh [tên module]
set -euo pipefail
LIST="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/modules.txt"
while read -r name url commit; do
  case "$name" in ""|\#*) continue ;; esac
  [ -z "${1:-}" ] || [ "$1" = "$name" ] || continue
  if [ -e "$name" ]; then echo "Đã có: $name"; continue; fi
  echo "Tải $name từ $url"
  tmp=".fetch-$name"
  rm -rf "$tmp" && mkdir "$tmp"
  git -C "$tmp" init -q
  git -C "$tmp" remote add origin "$url"
  git -C "$tmp" fetch -q --depth 1 origin "$commit"
  git -C "$tmp" -c advice.detachedHead=false checkout -q FETCH_HEAD
  mv "$tmp" "$name"
done < "$LIST"
