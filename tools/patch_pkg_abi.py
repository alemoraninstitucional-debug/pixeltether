p = '/root/gbl/v07/packaging/build_package.py'
s = open(p).read()
if '_max_glibc' in s:
    print('already'); raise SystemExit
old = '''                    d = "build/%s-%s" % (name, suf)
                    cands += [(d + "-" + vname) if vname != variants["default"] else d]
'''
assert s.count(old) == 1
s = s.replace(old, '''                    d = "build/%s-%s" % (name, suf)
                    if vname != variants["default"]:
                        cands += [d + "-" + vname]
                    else:
                        cands += [d + "-buster", d]   # buster chroot build (glibc 2.28) first
''')
old2 = '''                if not found:
                    notes.append("WARNING: no %s core for %s/%s (looked in %s)" % (name, arch, vname, ", ".join(cands)))
                    continue
'''
assert s.count(old2) == 1
s = s.replace(old2, old2 + '''                need = _max_glibc(found)
                if var.get("min_glibc") and need and _vkey(need) > _vkey(var["min_glibc"]):
                    raise SystemExit("ABI check failed: %s needs GLIBC_%s but variant %s promises %s"
                                     % (found, need, vname, var["min_glibc"]))
                notes.append("%s %s/%s: %s (needs GLIBC_%s)" % (name, arch, vname, os.path.relpath(found, root), need))
''')
old3 = 'VERSION = "0.7"\n'
assert s.count(old3) == 1
s = s.replace(old3, old3 + r'''

def _vkey(v):
    return tuple(int(x) for x in v.split("."))


def _max_glibc(path):
    """Highest GLIBC_x.y version name referenced by a shared object (scans .dynstr bytes)."""
    import re as _re
    with open(path, "rb") as f:
        data = f.read()
    vs = {m.decode() for m in _re.findall(rb"GLIBC_(\d+\.\d+(?:\.\d+)?)\x00", data)}
    return max(vs, key=_vkey) if vs else None
''')
open(p, 'w').write(s)
print('ok')
