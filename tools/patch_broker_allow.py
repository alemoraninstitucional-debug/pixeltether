import re
p = '/root/gbl/v07/src/app/pixeltether/backend/broker.py'
s = open(p).read()
if 'ELEVATE_ENTRIES' in s:
    print('already'); raise SystemExit
old = 'FORWARD_ENV = ("PIXELTETHER_STATUS", "PIXELTETHER_CONF_DIR")\n'
assert s.count(old) == 1
s = s.replace(old, old + r'''
# Closed list of what may run elevated: script basename -> argv validator.
# ptctl.py validates its own closed COMMANDS table; cores.py may only act on a manifest entry id.
_EID = re.compile(r"[0-9a-f]{12}")


def _cores_argv_ok(argv):
    a = list(argv)
    if a == ["_probe"]:
        return True
    if len(a) in (3, 4) and a[0] == "_priv" and a[1] in ("replace", "restore") and _EID.fullmatch(a[2]):
        return len(a) == 3 or a[3] == "--force"
    return False


ELEVATE_ENTRIES = {
    "ptctl.py": lambda argv: all(isinstance(x, str) for x in argv),
    "cores.py": _cores_argv_ok,
}
''')
old2 = '''    real = os.path.realpath(script)
    if os.path.dirname(real) != os.path.realpath(HERE) or not real.endswith(".py"):
        raise BrokerError("msg.no_root", "script path not inside the backend directory")
'''
assert s.count(old2) == 1
s = s.replace(old2, old2 + '''    check = ELEVATE_ENTRIES.get(os.path.basename(real))
    if check is None or not check(argv):
        raise BrokerError("msg.no_root", "elevation not allowed for %s %s" % (os.path.basename(real), " ".join(map(str, argv))[:40]))
''')
# root mode must also respect the list: move check before the root shortcut
old3 = '''    mode, prefix = auth_mode()
    if mode == "root":
        return [sys.executable, os.path.realpath(script)] + list(argv)
'''
assert s.count(old3) == 1
s = s.replace(old3, '''    check = ELEVATE_ENTRIES.get(os.path.basename(os.path.realpath(script)))
    if check is None or not check(argv):
        raise BrokerError("msg.no_root", "elevation not allowed for %s" % os.path.basename(script))
''' + old3)
if not re.search(r'^import re\b|^import .*\bre\b', s, re.M):
    s = s.replace('import os', 'import os\nimport re', 1)
open(p, 'w').write(s)
print('ok')
