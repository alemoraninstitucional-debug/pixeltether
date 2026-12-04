#!/bin/bash
cd ~/gbl/v07/src/app/pixeltether
python3 - <<'EOF'
import json, re, glob
en = json.load(open('locales/en.json')); es = json.load(open('locales/es.json'))
used = set()
for f in glob.glob('backend/*.py'):
    used |= set(re.findall(r'["\'](msg\.[a-z0-9_]+)["\']', open(f).read()))
print("backend msg keys:", len(used))
print("missing in en:", sorted(k for k in used if k not in en))
print("missing in es:", sorted(k for k in used if k not in es))
EOF
echo "--- UI calls to ptctl transports"
grep -n -E "\"(connect|listen|join|start|scan|wait)\"|'(connect|listen|join|start|scan|wait)'" ui/*.py | head -30
