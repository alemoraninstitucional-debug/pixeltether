#!/bin/bash
cd ~/gbl/v07/src/app/pixeltether/backend/tests && python3 -m unittest discover -p 'test_*.py' 2>&1 | grep -E -A15 '^(FAIL|ERROR):' | head -40
