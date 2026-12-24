#!/usr/bin/env bash
# Chạy app: ./run.sh (tự mở trình duyệt khi app sẵn sàng)
set -euo pipefail
cd "$(dirname "$0")"
PORT="${PORT:-8765}" URL="http://127.0.0.1:${PORT:-8765}"

browse() {
  [ -t 1 ] || return 0  # chỉ tự mở khi có người ngồi ở cửa sổ lệnh
  if command -v explorer.exe >/dev/null; then explorer.exe "$URL" || true; else xdg-open "$URL" >/dev/null 2>&1 || true; fi
}

if curl -sf -m 3 -o /dev/null "$URL/api/settings"; then
  echo "App đang chạy sẵn ở $URL"
  browse
  exit 0
fi

command -v ffmpeg >/dev/null || { echo "Thiếu ffmpeg"; exit 1; }
# Lúc xuất, app nối nhiều bộ lọc thành dây chuyền; ffmpeg cũ hơn 7.1 không làm được.
ffmpeg -v quiet -f lavfi -i color=s=16x16:d=0.1 -filter_complex '[0]null[a]' -filter_complex '[a]null[b]' -map '[b]' -f null - \
  || { echo "ffmpeg trên máy quá cũ, cần bản 7.1 trở lên"; exit 1; }

if [ requirements.txt -nt .venv/.da-cai ]; then
  echo "Đang cài thư viện Python (lần đầu khoảng 2 GB)..."
  [ -x .venv/bin/python ] || python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
  touch .venv/.da-cai
fi
if [ ! -f frontend/dist/index.html ]; then
  (cd frontend && npm install --no-fund --no-audit && npm run build)
fi

echo "Mở trình duyệt: $URL  (Ctrl+C để tắt)"
(for _ in $(seq 60); do curl -sf -m 3 -o /dev/null "$URL/api/settings" && break; sleep .5; done; browse) &
exec .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" --no-access-log
