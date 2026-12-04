#!/bin/sh
# Build PixelTether packages into dist/ (reproducible). Usage: sh tools/package.sh [builder args]
set -eu
HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
ROOT=$(dirname -- "$HERE")
exec python3 "$ROOT/packaging/build_package.py" --root "$ROOT" "$@"
