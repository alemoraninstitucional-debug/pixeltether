#!/usr/bin/env python3
"""Frontend-side Cable Link protection (contract section 6): `ptctl protection check|apply|restore`.

Disables, through a reversible RetroArch *core override* for the two PixelTether cores only
(config/<library_name>/<library_name>.cfg), the frontend features that would break a link
session: rewind, run-ahead, preemptive frames, auto save/load state, auto-applied cheats.
Global retroarch.cfg and per-game files are never modified. apply is atomic and idempotent;
restore is byte-identical (key-level revert if the user changed the file meanwhile) and idempotent.
Tested on fake trees only; RetroArch override semantics are from its documented behaviour (unverified here).
"""
import json
import os
import re
import shutil
import sys
import time

try:
    from . import cores
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import cores

# keys that must be off during a session, with RetroArch's default when absent
SUSPEND_KEYS = ("rewind_enable", "run_ahead_enabled", "preemptive_frames_enable", "savestate_auto_save",
                "savestate_auto_load", "apply_cheats_after_load", "apply_cheats_after_toggle")
# keys that must be ON during a session (RetroArch default is on when absent): opening the
# quick menu must pause the core so the 400 ms rule ends the link on both consoles
FORCE_ON = ("menu_pause_libretro",)
INFO_KEYS = ("fastforward_ratio", "slowmotion_ratio")
HOTKEYS = ("input_toggle_slowmotion", "input_frame_advance", "input_pause_toggle", "input_rewind")
DEFAULT_LIBS = {"gpsp": "gpSP", "gambatte": "Gambatte"}
TRUE = ("true", "1")


def _bad(key, value):
    """True when this value of key would break a link session."""
    if key in FORCE_ON:
        return value is not None and not _truthy(value)
    return _truthy(value)


def _lines_get(lines, key):
    rx = re.compile(r'^\s*%s\s*=\s*"?([^"\r\n]*?)"?\s*$' % re.escape(key))
    hit = None
    for i, ln in enumerate(lines):
        m = rx.match(ln.rstrip("\r\n"))
        if m:
            hit = (i, m.group(1))
    return hit


def _state_paths(ctx):
    base = os.path.join(os.path.dirname(ctx.conf), "protection")
    return base, os.path.join(base, "state.json"), os.path.join(base, "backups")


def _read_lines(path):
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "surrogateescape").splitlines(True)
    except OSError:
        return None


def _libs(ctx):
    man = ctx.manifest()
    libs = {}
    for e in man["entries"]:
        if e["kind"] == "core":
            libs[e["core"]] = e.get("library_name") or DEFAULT_LIBS.get(e["core"], e["core"])
    for k, v in DEFAULT_LIBS.items():
        libs.setdefault(k, v)
    return libs


def _override_dir(ctx, gl):
    cfgp = ctx.ra.get("cfg")
    if not cfgp:
        return None
    raw = None
    if gl is not None:
        hit = _lines_get(gl, "rgui_config_directory")
        raw = hit[1] if hit else None
    d = retroarch_resolve(ctx, raw, cfgp)
    return d or os.path.join(os.path.dirname(cfgp), "config")


def retroarch_resolve(ctx, raw, cfgp):
    return cores.retroarch.resolve_cfg_path(raw, ctx.root, ctx.ra.get("exe"), cfgp)


def _truthy(v):
    return v is not None and v.strip().lower() in TRUE


def check(ctx):
    """Report what would break a link session. See module doc for apply/restore."""
    cfgp = ctx.ra.get("cfg")
    out = {"incompatible": [], "can_suspend": [], "cannot": [], "retroarch_cfg": cfgp, "override_dir": None,
           "info": {}, "overrides": {}}
    gl = _read_lines(ctx.full(cfgp)) if cfgp else None
    if not cfgp or gl is None:
        out["cannot"].append({"key": "*", "reason": "retroarch.cfg not found; cannot read or override settings"})
        return out
    odir = _override_dir(ctx, gl)
    out["override_dir"] = odir
    for k in INFO_KEYS:
        h = _lines_get(gl, k)
        out["info"][k] = h[1] if h else None
    out["info"]["hotkeys_bound"] = [k for k in HOTKEYS if (_lines_get(gl, k + "_btn") or _lines_get(gl, k)) and
                                    (_lines_get(gl, k + "_btn") or _lines_get(gl, k))[1] not in ("nul", "")]
    seen = {}
    ro_reason = None
    if odir:
        d = cores.describe(ctx.full(odir), ctx.mounts())
        if d["ro"] or (os.path.isdir(ctx.full(odir)) and not os.access(ctx.full(odir), os.W_OK)):
            ro_reason = "override directory is read-only: %s" % odir
    for core, lib in sorted(_libs(ctx).items()):
        target = os.path.join(ctx.full(odir), lib, lib + ".cfg")
        ov = _read_lines(target) or []
        out["overrides"][lib] = target
        for k in SUSPEND_KEYS + FORCE_ON:
            v = None
            for src in (gl, ov):
                h = _lines_get(src, k)
                if h:
                    v = h[1]
            if _bad(k, v):
                seen[k] = v
        # per-game / content-directory overrides are the user's own; we cannot beat them
        ldir = os.path.join(ctx.full(odir), lib)
        if os.path.isdir(ldir):
            for fn in sorted(os.listdir(ldir)):
                if fn.endswith(".cfg") and fn != lib + ".cfg":
                    pl = _read_lines(os.path.join(ldir, fn)) or []
                    for k in SUSPEND_KEYS + FORCE_ON:
                        h = _lines_get(pl, k)
                        if h and _bad(k, h[1]):
                            out["cannot"].append({"key": k, "reason": "per-game/directory override enables it: %s/%s" % (lib, fn)})
    for k, v in sorted(seen.items()):
        out["incompatible"].append({"key": k, "value": v})
        if ro_reason:
            out["cannot"].append({"key": k, "reason": ro_reason})
        else:
            out["can_suspend"].append(k)
    return out


def _state(ctx):
    return cores._load(_state_paths(ctx)[1], {"applied": False, "overrides": []})


def _write_state(ctx, st):
    cores._save_json(_state_paths(ctx)[1], st)


def apply(ctx):
    base, spath, bdir = _state_paths(ctx)
    st = _state(ctx)
    if st.get("applied"):
        cur = [o for o in st["overrides"] if os.path.exists(ctx.full(o["path"])) and
               cores._sha256(ctx.full(o["path"])) == o["sha_after"]]
        if len(cur) == len(st["overrides"]) and st["overrides"] is not None:
            return {"applied": True, "suspended": sorted(st.get("suspended", [])), "refused": [], "already": True}
        restore(ctx)                                    # drifted: start clean
    c = check(ctx)
    cannot = [x for x in c["cannot"] if x["key"] == "*" or x["key"] in {i["key"] for i in c["incompatible"]}
              or x["reason"].startswith("per-game")]
    if cannot:
        return {"error": "msg.protection_refused", "applied": False, "suspended": [], "refused": cannot,
                "detail": cannot[0]["reason"]}
    want = [i["key"] for i in c["incompatible"]]
    if not want:
        return {"applied": True, "suspended": [], "refused": []}
    ctx.log("protection apply: suspending %s" % ",".join(want))
    os.makedirs(bdir, exist_ok=True)
    plans, overrides = [], []
    for core, lib in sorted(_libs(ctx).items()):
        target = c["overrides"][lib]
        lines = _read_lines(target)
        existed = lines is not None
        lines = list(lines or [])
        keys = {}
        for k in want:
            h = _lines_get(lines, k)
            if h and not _bad(k, h[1]):
                continue
            nl = "true" if k in FORCE_ON else "false"
            if h:
                orig = lines[h[0]]
                lines[h[0]] = '%s = "%s"%s' % (k, nl, orig[len(orig.rstrip("\r\n")):])
                keys[k] = {"orig_line": orig}
            else:
                if lines and not lines[-1].endswith("\n"):
                    lines[-1] += "\n"
                    keys.setdefault("__nl__", {"orig_line": None})
                lines.append('%s = "%s"\n' % (k, nl))
                keys[k] = {"orig_line": None}
        if not keys:
            continue
        new = "".join(lines).encode("utf-8", "surrogateescape")
        rec = {"path": os.path.relpath(target, ctx.root), "existed": existed, "keys": keys,
               "sha_after": cores._sha_bytes(new), "mode": None, "backup": None, "orig_sha256": None,
               "created_dirs": []}
        if existed:
            bk = os.path.join(bdir, "%s-%d.bak" % (re.sub(r"[^A-Za-z0-9_.-]", "_", lib), time.time_ns()))
            shutil.copy2(target, bk)
            cores._fsync_file(bk)
            rec.update({"backup": os.path.basename(bk), "orig_sha256": cores._sha256(target),
                        "mode": os.stat(target).st_mode & 0o777})
        else:
            d = os.path.dirname(target)
            missing = []
            while not os.path.isdir(d) and d != os.path.dirname(d):
                missing.append(d)
                d = os.path.dirname(d)
            rec["created_dirs"] = [os.path.relpath(m, ctx.root) for m in missing]
        plans.append((target, new))
        overrides.append(rec)
    st = {"applied": True, "suspended": sorted(want), "overrides": overrides, "at": int(time.time())}
    _write_state(ctx, st)               # state first: a crash mid-write is repaired by restore()
    try:
        for target, new in plans:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            cores._atomic_write(target, new)
        after = check(ctx)
        if after["incompatible"]:
            raise cores.CoreError("msg.protection_refused", "verification failed: %s" % after["incompatible"])
    except (OSError, cores.CoreError) as e:
        restore(ctx)
        return {"error": "msg.protection_refused", "applied": False, "suspended": [], "refused": [],
                "detail": str(e) if isinstance(e, OSError) else e.detail}
    return {"applied": True, "suspended": sorted(want), "refused": []}


def _revert_keys(path, rec):
    lines = _read_lines(path) or []
    for k, v in sorted(rec["keys"].items(), key=lambda kv: kv[0]):
        if k == "__nl__":
            continue
        h = _lines_get(lines, k)
        if not h or h[1].lower() != "false":
            continue
        if v["orig_line"] is None:
            del lines[h[0]]
        else:
            lines[h[0]] = v["orig_line"]
    if "__nl__" in rec["keys"] and lines and lines[-1].endswith("\n"):
        lines[-1] = lines[-1][:-1]
    cores._atomic_write(path, "".join(lines).encode("utf-8", "surrogateescape"), rec.get("mode"))


def restore(ctx):
    base, spath, bdir = _state_paths(ctx)
    st = _state(ctx)
    if not st.get("applied") and not st.get("overrides"):
        return {"applied": False, "suspended": [], "refused": [], "restored": False}
    ctx.log("protection restore")
    errors = []
    for rec in st.get("overrides", []):
        path = ctx.full(rec["path"])
        try:
            cur = cores._sha256(path) if os.path.exists(path) else None
            if rec["existed"]:
                bak = os.path.join(bdir, rec["backup"] or "")
                if cur == rec["orig_sha256"]:
                    continue
                if cur == rec["sha_after"] or cur is None:
                    if not os.path.isfile(bak) or cores._sha256(bak) != rec["orig_sha256"]:
                        raise OSError("backup missing or corrupt: %s" % rec["backup"])
                    with open(bak, "rb") as f:
                        cores._atomic_write(path, f.read(), rec.get("mode"))
                else:
                    _revert_keys(path, rec)
            else:
                if cur is None:
                    pass
                elif cur == rec["sha_after"]:
                    os.unlink(path)
                else:
                    _revert_keys(path, rec)
                for d in rec.get("created_dirs", []):
                    try:
                        os.rmdir(ctx.full(d))
                    except OSError:
                        pass
        except OSError as e:
            errors.append("%s: %s" % (rec["path"], e))
    if errors:
        # keep the state so a later restore() can retry; never claim success
        return {"error": "msg.protection_refused", "applied": True, "suspended": st.get("suspended", []),
                "refused": [], "detail": "; ".join(errors)}
    for rec in st.get("overrides", []):
        if rec.get("backup"):
            try:
                os.unlink(os.path.join(bdir, rec["backup"]))
            except OSError:
                pass
    _write_state(ctx, {"applied": False, "overrides": [], "suspended": []})
    return {"applied": False, "suspended": [], "refused": [], "restored": True}


def main(argv, root=None, app_dir=None, out=None):
    out = out or sys.stdout
    argv = [a for a in list(argv) if a != "--json"]
    if "--root" in argv:
        i = argv.index("--root")
        root = argv[i + 1]
        del argv[i:i + 2]
    root = root or os.environ.get("PIXELTETHER_FW_ROOT") or "/"
    try:
        if len(argv) != 1 or argv[0] not in ("check", "apply", "restore"):
            res = {"error": "msg.bad_args", "detail": "protection check|apply|restore"}
        else:
            ctx = cores.Ctx(root, app_dir or cores._app_dir())
            res = {"check": check, "apply": apply, "restore": restore}[argv[0]](ctx)
    except OSError as e:
        res = {"error": "msg.protection_refused", "detail": str(e)}
    out.write(json.dumps(res, sort_keys=True) + "\n")
    return 1 if "error" in res else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
