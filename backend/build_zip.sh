#!/usr/bin/env bash
# Build a Lambda deployment zip (python3.12, x86_64) from any host OS.
# Usage: backend/build_zip.sh   -> backend/syntra-prebill-auditor.zip
set -euo pipefail
cd "$(dirname "$0")"

BUILD_DIR="build"
ZIP_NAME="syntra-prebill-auditor.zip"
PYTHON="${PYTHON:-python3}"

rm -rf "$BUILD_DIR" "$ZIP_NAME"
mkdir -p "$BUILD_DIR"

"$PYTHON" -m pip install \
  --requirement requirements.txt \
  --target "$BUILD_DIR" \
  --platform manylinux2014_x86_64 \
  --implementation cp \
  --python-version 3.12 \
  --only-binary=:all: \
  --upgrade \
  --quiet

cp audit_core.py spend_guard.py lambda_handler.py "$BUILD_DIR"/
find "$BUILD_DIR" -type d -name "__pycache__" -prune -exec rm -rf {} +

(cd "$BUILD_DIR" && zip -qr9 "../$ZIP_NAME" .)
echo "Built $(pwd)/$ZIP_NAME ($(du -h "$ZIP_NAME" | cut -f1)). Handler: lambda_handler.lambda_handler"
