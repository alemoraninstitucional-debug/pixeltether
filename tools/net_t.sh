#!/bin/bash
# usage: net_t.sh [module ...]   (no args: discover everything)
cd /root/gbl/v07/src/app/pixeltether/backend/tests || exit 1
if [ $# -eq 0 ]; then python3 -W ignore -m unittest discover -p 'test_*.py' 2>&1 | grep -v "^ResourceWarning\|^  .*open(" | tail -60
else for m in "$@"; do python3 -W ignore -m unittest "$m" 2>&1 | tail -60; done; fi
