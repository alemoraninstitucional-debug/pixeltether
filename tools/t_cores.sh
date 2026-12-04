#!/bin/bash
# cores workstream tests. usage: bash tools/t_cores.sh [glob pattern] [tail lines]
cd /root/gbl/v07/src/app/pixeltether/backend/tests || exit 1
PAT="${1:-test_*.py}"
python3 -W ignore -m unittest discover -p "$PAT" 2>&1 | tail -n "${2:-70}"
