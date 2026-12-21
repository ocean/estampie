#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Leo Kuroshita (@kurogedelic), Hügelton Instruments
# Build Felucca on macOS (see BUILDING.md).
#   ./build.sh [--release X.Y]
# ESTAMPIE: the compiler and the SDK's package files are in the pinned :llvm image (tools/build.py): Docker must run.
set -e
cd "$(dirname "$0")"
# ESTAMPIE: Python lives in the repo (.venv/: tools/setup_toolchain.sh).
[ -x .venv/bin/python3 ] && DEFAULT_PY="$PWD/.venv/bin/python3" || DEFAULT_PY=python3
PY="${PYTHON:-$DEFAULT_PY}"

"$PY" -c 'import PIL' 2>/dev/null || { echo "build.sh: $PY has no Pillow (run tools/setup_toolchain.sh)"; exit 1; }
docker info >/dev/null 2>&1 || { echo "build.sh: Docker is not running (the build runs in the :llvm image)"; exit 1; }
exec "$PY" tools/build.py "$@"
