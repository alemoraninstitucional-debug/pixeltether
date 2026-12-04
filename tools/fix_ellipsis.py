import json, collections
for lang in ("en", "es"):
    p = '/root/gbl/v07/src/app/pixeltether/locales/%s.json' % lang
    d = json.load(open(p, encoding='utf-8'), object_pairs_hook=collections.OrderedDict)
    for k, v in d.items():
        if isinstance(v, str) and '…' in v:
            d[k] = v.replace('…', '...')
    with open(p, 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False, indent=2); f.write('\n')
print('ok')
