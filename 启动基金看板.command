#!/bin/bash
set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_DIR="$SCRIPT_DIR/fund-tracker"
PORT=8788

# Pick Python with openpyxl installed (prefer pyenv shim, fallback to system python3)
if [ -x "$HOME/.pyenv/shims/python3" ]; then
  PYTHON_BIN="$HOME/.pyenv/shims/python3"
else
  PYTHON_BIN="$(command -v python3)"
fi

cd "$APP_DIR"

# Auto-compile macOS Swift tools on first run if missing
if [ ! -x "$APP_DIR/tools/vision_ocr" ] && command -v swiftc >/dev/null 2>&1; then
  swiftc -O "$APP_DIR/tools/vision_ocr.swift" -o "$APP_DIR/tools/vision_ocr" || true
fi
if [ ! -x "$APP_DIR/tools/oppo_crawler" ] && command -v swiftc >/dev/null 2>&1; then
  swiftc -O "$APP_DIR/tools/oppo_crawler.swift" -o "$APP_DIR/tools/oppo_crawler" || true
fi

# If already running on PORT, just open browser
if lsof -iTCP:$PORT -sTCP:LISTEN -t >/dev/null 2>&1; then
  echo "基金真实持仓成本看板已在运行：http://127.0.0.1:$PORT"
  open "http://127.0.0.1:$PORT"
  exit 0
fi

# Ensure initial DB is initialized
"$PYTHON_BIN" -m backend.seed >/dev/null 2>&1 || true

# Open browser shortly after server starts
(sleep 1.2 && open "http://127.0.0.1:$PORT") &

exec "$PYTHON_BIN" -m backend.server $PORT
