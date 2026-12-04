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

# Precompile bytecode with a CPython 3.12 (the Lambda runtime's version). /var/task is
# read-only, so without .pyc files Lambda recompiles the ~3,000-file anthropic SDK on
# every cold start, which alone can exceed the 15 s timeout. unchecked-hash pycs stay
# valid even though zip mangles source mtimes.
PY312="${PY312:-$(command -v python3.12 || (command -v uv >/dev/null && uv python find 3.12) || true)}"
if [ -n "$PY312" ] && "$PY312" -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))'; then
  "$PY312" -m compileall -q -j 0 --invalidation-mode unchecked-hash "$BUILD_DIR" >/dev/null
  echo "Precompiled bytecode with $("$PY312" -V)"
else
  echo "WARNING: no python3.12 found (try: uv python install 3.12); shipping without .pyc, cold starts will be slow" >&2
fi

(cd "$BUILD_DIR" && zip -qr9 "../$ZIP_NAME" .)
echo "Built $(pwd)/$ZIP_NAME ($(du -h "$ZIP_NAME" | cut -f1)). Handler: lambda_handler.lambda_handler"
