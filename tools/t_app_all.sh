#!/bin/bash
# All Python app tests (UI + backend). Fake backends / dummy SDL only.
A=~/gbl/v07/src/app/pixeltether
mkdir -p ~/gbl/v07/tmp/t
cd $A
echo "### UI"
PT_TEST_TMP=~/gbl/v07/tmp/t SDL_VIDEODRIVER=dummy python3 -m unittest discover -s tests -p 'test_ui_*.py' 2>&1 | tail -3
echo "### backend"
cd $A/backend/tests && python3 -m unittest discover -p 'test_*.py' 2>&1 | tail -3
echo "### parse_cores against real cores.py shape"
cd $A && python3 - <<'EOF'
import sys; sys.path.insert(0, '.')
from ui.screens import parse_cores
d = {"cores": [{"name": "gpsp", "systems": ["gba"], "installed": True, "defaults": ["gba"]},
               {"name": "gambatte", "systems": ["gb", "gbc"], "installed": False, "defaults": []}],
     "defaults": {"gbc": {"core": "gambatte", "backup": "x"}}}
r = {c["name"]: c["default_for"] for c in parse_cores(d)}
print(r); assert r == {"gpsp": ["gba"], "gambatte": ["gbc"]}; print("parse_cores OK")
EOF
