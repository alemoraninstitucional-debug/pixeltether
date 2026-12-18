#!/bin/bash
cd ~/gbl/v07/src/app/pixeltether/locales
python3 - <<'EOF'
import json
en = json.load(open('en.json')); es = json.load(open('es.json'))
for k in en:
    if k.split('.')[0] in ('app', 'menu', 'tr', 'status', 'cores', 'exit', 'lang', 'rom'):
        print(k, '|', en[k], '|', es.get(k))
EOF
