#!/bin/bash
cd ~/gbl/v07/src/app/pixeltether
PT_TEST_TMP=~/gbl/v07/tmp/t SDL_VIDEODRIVER=dummy python3 -m unittest discover -s tests -p 'test_ui_*.py' 2>&1 | grep -E -A20 '^(FAIL|ERROR):' | head -30
