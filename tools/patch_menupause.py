"""protection.py: menu_pause_libretro must be ON during a link session.

Opening the quick menu (hotkey never blocked) must stop the hidden gpSP copy on BOTH consoles:
RetroArch stops calling retro_run while the menu is open and the 400 ms rule ends the session
on both sides. With menu_pause_libretro = "false" the core keeps running under the menu and the
rule never fires, so the service forces it on (per-core override, backed up, restored)."""
p = '/root/gbl/v07/src/app/pixeltether/backend/protection.py'
s = open(p).read()
if 'FORCE_ON' in s:
    print('already'); raise SystemExit
def rep(old, new, cnt=1):
    global s
    assert s.count(old) == cnt, (old[:60], s.count(old))
    s = s.replace(old, new)

rep('INFO_KEYS = ("fastforward_ratio", "slowmotion_ratio")\n',
    '# keys that must be ON during a session (RetroArch default is on when absent): opening the\n'
    '# quick menu must pause the core so the 400 ms rule ends the link on both consoles\n'
    'FORCE_ON = ("menu_pause_libretro",)\n'
    'INFO_KEYS = ("fastforward_ratio", "slowmotion_ratio")\n')
rep('def _lines_get(lines, key):\n', '''def _bad(key, value):
    """True when this value of key would break a link session."""
    if key in FORCE_ON:
        return value is not None and not _truthy(value)
    return _truthy(value)


def _lines_get(lines, key):
''')
rep('''        for k in SUSPEND_KEYS:
            v = None
            for src in (gl, ov):
                h = _lines_get(src, k)
                if h:
                    v = h[1]
            if _truthy(v):
                seen[k] = v''', '''        for k in SUSPEND_KEYS + FORCE_ON:
            v = None
            for src in (gl, ov):
                h = _lines_get(src, k)
                if h:
                    v = h[1]
            if _bad(k, v):
                seen[k] = v''')
rep('''                    for k in SUSPEND_KEYS:
                        h = _lines_get(pl, k)
                        if h and _truthy(h[1]):''', '''                    for k in SUSPEND_KEYS + FORCE_ON:
                        h = _lines_get(pl, k)
                        if h and _bad(k, h[1]):''')
rep('''            if h and not _truthy(h[1]):
                continue
            nl = "false"''', '''            if h and not _bad(k, h[1]):
                continue
            nl = "true" if k in FORCE_ON else "false"''')
open(p, 'w').write(s)
print('protection.py patched')
