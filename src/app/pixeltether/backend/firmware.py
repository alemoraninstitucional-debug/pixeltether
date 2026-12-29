#!/usr/bin/env python3
"""PixelTether firmware detection (Python 3.7+ stdlib only).

Every function takes a ``root`` prefix so tests can run on fake trees.
Nothing here has been run on a real device: rules marked "unverified" in the
returned ``evidence`` list could not be confirmed against a firmware source and
must be treated as best-effort.

Sources (checked while writing this module; see docs/COMPATIBILITY.md):
  muOS      https://github.com/MustardOS/internal  (script/launch/lr-general.sh,
            script/var/retro.sh, script/var/base.sh, script/var/manifest.sh,
            script/mux/launch.sh) -- core dir, override dir, retroarch.cfg path
            were read from a local snapshot of those scripts.
  ArkOS     https://github.com/christianhaitian/arkos/wiki  ("dArkOS has replaced
  dArkOS    ArkOS"); https://github.com/christianhaitian/dArkOS (README: Debian based,
            RK3326/RK3566; folders retroarch + retroarch32). Exact core paths
            under /home/ark/.config are unverified.
  Knulli    https://knulli.org/ (fork of Batocera, H700 support, PortMaster in
            device settings); https://wiki.batocera.org/notable_files
            (cores live in /usr/lib/libretro, built into the image).
  ROCKNIX   https://github.com/ROCKNIX/distribution ("fork of JELOS").
  UnofficialOS  no primary source reached: everything unverified.
  AmberELEC https://github.com/AmberELEC/AmberELEC ; global es_systems.cfg in
            /usr/config/emulationstation (community wiki, secondary source).

Core install strategies (``core_install``; research 2026-12-04, sources read from GitHub raw files):
  dir             cores dir is a normal writable directory (muOS, ArkOS, dArkOS).
  overlay         RetroArch loads from /tmp/cores, an overlayfs (lower /usr/lib/libretro read-only
                  squashfs, upper /storage/cores) -> ROCKNIX / UnofficialOS / AmberELEC
                  (tmp-cores.mount + runemu -L /tmp/cores/<core>_libretro.so + retroarch.cfg
                  libretro_directory/libretro_info_path = /tmp/cores). Writes go through the merged
                  mount and persist in the upper dir.
  readonly_image  (no firmware uses it now) cores only inside a read-only image: install refused.
  boot_overlay    Knulli/Batocera: configgen hard-codes -L /usr/lib/libretro/<core>_libretro.so and requires
                  /usr/share/libretro/info/<core>_libretro.info (libretroPaths.py / libretroGenerator.py), both on the
                  read-only squashfs. Our cores live in /userdata/system/pixeltether/cores; a marked block in
                  /userdata/system/custom.sh (S99userservices runs `bash /userdata/system/custom.sh start|stop`)
                  mounts a NEW overlay (tmpfs upper/work, because /userdata may be exFAT) over both directories
                  at boot. Never a remount, never a write into the squashfs.
Selection (``register``): es_overlay = es_systems_pixeltether_<system>.cfg in the user ES dir adds the core to
the system's emulator list (ES-next SystemData::loadAdditionnalConfig replaces <emulators> per system;
getCore() ignores <system>.core when the core is not in that list); muos_manifest = user system definition
in <store>/info/manifest/core/<namespace>/<system>.json (MustardOS script/var/manifest.sh, frontend coredb.c);
es_systems_cfg (ArkOS / dArkOS) = our <core> appended to the retroarch core list of each system in the es_systems.cfg
that EmulationStation reads (user file first, else /etc/emulationstation).
"""
import os

KNOWN = ("muos", "arkos", "darkos", "rocknix", "knulli", "amberelec",
         "unofficialos")


def _p(root, path):
    return os.path.join(root, path.lstrip("/"))


def _read(root, path, limit=65536):
    try:
        with open(_p(root, path), "r", errors="replace") as f:
            return f.read(limit)
    except OSError:
        return None


def _exists(root, path):
    return os.path.exists(_p(root, path))


def _os_release(root):
    txt = _read(root, "/etc/os-release") or _read(root, "/usr/lib/os-release") or ""
    data = {}
    for line in txt.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, _, v = line.partition("=")
            data[k.strip()] = v.strip().strip('"').strip("'")
    return data


def _first_line(root, path):
    txt = _read(root, path, 512)
    if txt is None:
        return None
    for line in txt.splitlines():
        if line.strip():
            return line.strip()
    return None


def _mountpoint(root, path):
    """Mount point (relative to root, '/' = root) holding ``path``."""
    real_root = os.path.realpath(root)
    cur = os.path.realpath(_p(root, path))
    while not os.path.exists(cur) and cur != real_root:
        cur = os.path.dirname(cur)
    while cur != real_root and not os.path.ismount(cur):
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    if cur == real_root or not cur.startswith(real_root):
        return "/"
    return "/" + os.path.relpath(cur, real_root)


# ---------------------------------------------------------------- per firmware
def _muos(root, osr):
    ev = []
    if not (_exists(root, "/opt/muos/script") or _exists(root, "/opt/muos/share")):
        return None
    ev.append("/opt/muos (muOS tree; MUOS_SHARE_DIR=/opt/muos/share verified in base.sh)")
    version = None
    for cand in ("/opt/muos/config/system/version", "/opt/muos/config/version.txt",
                 "/opt/muos/version"):
        v = _first_line(root, cand)
        if v:
            version = v
            ev.append(cand + " (unverified: version file path from memory)")
            break
    return {
        "id": "muos", "version": version,
        # verified: lr-general.sh launches `-L "$MUOS_SHARE_DIR/core/$CORE"`
        "cores_dir": "/opt/muos/share/core",
        # unverified: where muOS keeps libretro .info files
        "core_info_dir": "/opt/muos/share/emulator/retroarch/info",   # verified: retroarch.default.cfg
        "core_info_dirs": ["/opt/muos/share/emulator/retroarch/info", "/opt/muos/share/info/core_info"],
        "core_install": {
            "strategy": "dir", "register": "muos_manifest", "frontend_restart": False,
            # one JSON per system, core/<Brand>/<System>.json: before 2606 and again from 2612 on (2612 image checked)
            "manifest_base": "/opt/muos/share/info/manifest/core",
            "manifest_user": "/run/muos/storage/info/manifest/core",
            # a single core.json for every system: muOS 2606 only (2612 splits a user's one at boot, manifest.sh)
            "manifest_file_base": "/opt/muos/share/info/manifest/core.json",
            "manifest_file_user": "/run/muos/storage/info/manifest/core.json",
            "select_via": "muOS Core Assign (user manifest entry); per-folder default via override script",
        },
        "default_assign": {
            "adapter": "muos", "method": "muos-override-script",
            "override_dir": "/opt/muos/share/info/override",   # verified (mux/launch.sh)
            "launcher": "/opt/muos/script/launch/lr-general.sh",  # verified
            "key": "ROM folder name (matches ${R_DIR##*/} in mux/launch.sh)",
            "core_manifest_dir": "/opt/muos/share/info/manifest/core",  # verified (manifest.sh)
            "core_manifest_file": "/opt/muos/share/info/manifest/core.json",
            "verified": True,
        },
        "frontends": ["muxapp", "retroarch", "pickles"],
        "evidence": ev + ["/opt/muos/share/core (verified: lr-general.sh, retroarch.default.cfg)",
                          "/opt/muos/share/emulator/retroarch/info (verified: retroarch.default.cfg)"],
        "retroarch_cfg": ["/opt/muos/share/info/config/retroarch.cfg"],  # verified: retro.sh RA_CONF
        "retroarch_cfg_verified": True,
    }


def _batocera_like(fid, root, osr, markers):
    ev = []
    blob = " ".join([osr.get("NAME", ""), osr.get("ID", ""), osr.get("PRETTY_NAME", ""),
                     osr.get("OS_NAME", ""), _read(root, "/usr/share/batocera/batocera.version") or "",
                     _read(root, "/etc/hostname") or ""]).lower()
    hit = any(m in blob for m in markers)
    if not hit:
        return None
    ev.append("/etc/os-release name matched %s" % "/".join(markers))
    version = osr.get("VERSION_ID") or osr.get("VERSION") or _first_line(
        root, "/usr/share/batocera/batocera.version")
    if version:
        ev.append("version from os-release or /usr/share/batocera/batocera.version (unverified)")
    return version, ev


def _knulli(root, osr):
    r = _batocera_like("knulli", root, osr, ("knulli",))
    if r is None:
        return None
    version, ev = r
    return {
        "id": "knulli", "version": version,
        # wiki.batocera.org/notable_files: cores at /usr/lib/libretro, not for manual placement
        "cores_dir": "/usr/lib/libretro", "core_info_dir": "/usr/share/libretro/info",
        "core_install": {
            "strategy": "boot_overlay", "register": "es_overlay", "frontend_restart": True,
            "emulator": "libretro", "es_user_dir": "/userdata/system/configs/emulationstation",   # configgen: libretro
            "src_dir": "/userdata/system/pixeltether/cores", "run_dir": "/run/pixeltether-ovl",
            "custom_sh": "/userdata/system/custom.sh",
            "overlay_targets": [["lib", "/usr/lib/libretro", ".so"], ["info", "/usr/share/libretro/info", ".info"]],
            "es_base": ["/userdata/system/configs/emulationstation/es_systems.cfg",
                        "/usr/share/emulationstation/es_systems.cfg", "/etc/emulationstation/es_systems.cfg"],
            "select_via": "batocera.conf <system>.emulator=libretro / <system>.core + es_systems_pixeltether_*.cfg",
        },
        "default_assign": {"adapter": "kv", "method": "batocera.conf (<system>.emulator / <system>.core)",
                           "path": "/userdata/system/batocera.conf", "emulator": "libretro",
                           "verified": False},
        "frontends": ["emulationstation", "retroarch", "portmaster"],
        "evidence": ev + ["/usr/lib/libretro (verified for Batocera; Knulli unverified; image is read-only)",
                          "knulli.org: PortMaster supported from device settings"],
        "retroarch_cfg": ["/userdata/system/configs/retroarch/retroarchcustom.cfg"],
        "retroarch_cfg_verified": False,
    }


def _rocknix_like(fid, root, osr, markers, verified_src):
    blob = " ".join(osr.get(k, "") for k in ("NAME", "ID", "PRETTY_NAME", "OS_NAME")).lower()
    if not any(m in blob for m in markers):
        return None
    version = osr.get("VERSION_ID") or osr.get("OS_VERSION") or osr.get("VERSION")
    return {
        "id": fid, "version": version,
        # verified (ROCKNIX tmp-cores.mount, retroarch.cfg, runemu.sh): RetroArch loads /tmp/cores (overlay)
        "cores_dir": "/tmp/cores", "core_info_dir": "/tmp/cores",
        "core_install": {
            "strategy": "overlay", "register": "es_overlay", "frontend_restart": True,
            "runtime_dir": "/tmp/cores", "lower_dir": "/usr/lib/libretro", "persist_dir": "/storage/cores",
            "emulator": "retroarch", "es_user_dir": "/storage/.config/emulationstation",   # Paths.cpp (ES-next)
            "es_base": ["/storage/.config/emulationstation/es_systems_custom.cfg",
                        "/storage/.config/emulationstation/es_systems.cfg",
                        "/etc/emulationstation/es_systems.cfg", "/usr/config/emulationstation/es_systems.cfg"],
            "select_via": "system.cfg <system>.emulator=retroarch / <system>.core + es_systems_pixeltether_*.cfg",
        },
        "default_assign": {"adapter": "kv", "method": "system.cfg",
                           "path": "/storage/.config/system/configs/system.cfg", "emulator": "retroarch",
                           "verified": False},
        "frontends": ["emulationstation", "retroarch", "portmaster"],
        "evidence": ["/etc/os-release name matched %s (unverified field names)" % "/".join(markers),
                     "/tmp/cores overlay (lower /usr/lib/libretro squashfs, upper /storage/cores): verified for ROCKNIX "
                     "and UnofficialOS in tmp-cores.mount; UnofficialOS emulator/ES names unverified",
                     verified_src],
        "retroarch_cfg": ["/storage/.config/retroarch/retroarch.cfg"],
        "retroarch_cfg_verified": False,
    }


def _amberelec(root, osr):
    blob = " ".join(osr.get(k, "") for k in ("NAME", "ID", "PRETTY_NAME", "OS_NAME")).lower()
    if "amberelec" not in blob and not (_exists(root, "/usr/config/emulationstation") and "amber" in blob):
        return None
    return {
        "id": "amberelec", "version": osr.get("VERSION_ID") or osr.get("OS_VERSION") or osr.get("VERSION"),
        # verified (AmberELEC tmp-cores.mount, retroarch.cfg, runemu.py): RetroArch loads /tmp/cores (overlay)
        "cores_dir": "/tmp/cores", "core_info_dir": "/tmp/cores",
        "core_install": {
            "strategy": "overlay", "register": "es_overlay", "frontend_restart": True,
            "runtime_dir": "/tmp/cores", "lower_dir": "/usr/lib/libretro", "persist_dir": "/storage/cores",
            "emulator": "retroarch",
            # AmberELEC ES: Paths.cpp = $HOME/.emulationstation (HOME=/storage: unverified)
            "es_user_dir": "/storage/.emulationstation",
            "es_base": ["/storage/.emulationstation/es_systems_custom.cfg",
                        "/storage/.emulationstation/es_systems.cfg", "/usr/config/emulationstation/es_systems.cfg",
                        "/etc/emulationstation/es_systems.cfg"],
            "select_via": "distribution.conf <system>.emulator=retroarch / <system>.core + es_systems_pixeltether_*.cfg",
        },
        # verified: AmberELEC ES Paths.cpp mSystemConfFilePath
        "default_assign": {"adapter": "kv", "method": "distribution.conf (<system>.emulator / <system>.core)",
                           "path": "/storage/.config/distribution/configs/distribution.conf", "emulator": "retroarch",
                           "verified": False},
        "frontends": ["emulationstation", "retroarch"],
        "evidence": ["/etc/os-release name matched AmberELEC (unverified field names)",
                     "/usr/config/emulationstation/es_systems.cfg is global (secondary source)",
                     "/tmp/cores overlay (upper /storage/cores): verified in tmp-cores.mount / retroarch.cfg / runemu.py"],
        "retroarch_cfg": ["/storage/.config/retroarch/retroarch.cfg"],
        "retroarch_cfg_verified": False,
    }


def _ark_family(root, osr):
    if not (_exists(root, "/home/ark/.config") and _exists(root, "/etc/emulationstation")):
        return None
    ev = ["/home/ark/.config + /etc/emulationstation (ArkOS layout; unverified paths)"]
    blob = " ".join(osr.get(k, "") for k in ("ID", "NAME", "PRETTY_NAME", "ID_LIKE")).lower()
    # dArkOS README: "Debian based version of the ArkOS" -> Debian ID means dArkOS.
    if "darkos" in blob or osr.get("ID") == "debian":
        fid = "darkos"
        ev.append("os-release ID=debian/dArkOS -> dArkOS (unverified distinguishing rule)")
    else:
        fid = "arkos"
        ev.append("os-release not Debian -> ArkOS (unverified distinguishing rule)")
    arm32 = _exists(root, "/home/ark/.config/retroarch32") and not _exists(
        root, "/home/ark/.config/retroarch")
    base = "/home/ark/.config/retroarch32" if arm32 else "/home/ark/.config/retroarch"
    return {
        "id": fid, "version": osr.get("VERSION_ID") or osr.get("VERSION"),
        "cores_dir": base + "/cores", "core_info_dir": base + "/cores",
        "core_install": {"strategy": "dir", "register": "es_systems_cfg", "frontend_restart": True,
                         "select_via": "es_systems.cfg core list (install) + es_settings.cfg (set-default step)"},
        "default_assign": {"adapter": "es_systems",
                           "method": "es_systems.cfg -L core + playlist default_core_path",
                           "es_settings": "/home/ark/.emulationstation/es_settings.cfg",
                           "es_systems": ["/home/ark/.emulationstation/es_systems.cfg",
                                          "/etc/emulationstation/es_systems.cfg"],
                           "playlist_dir": base + "/playlists",
                           "note": "affects RetroArch menu only; ES uses es_systems.cfg",
                           "verified": False},
        "frontends": ["emulationstation", "retroarch"],
        "evidence": ev + [base + "/cores (unverified; repo has retroarch + retroarch32 folders)"],
        "retroarch_cfg": [base + "/retroarch.cfg"],
        "retroarch_cfg_verified": False,
    }


def detect(root="/"):
    osr = _os_release(root)
    info = None
    for fn in (_muos, _knulli,
               lambda r, o: _rocknix_like("rocknix", r, o, ("rocknix",),
                                          "ROCKNIX is a fork of JELOS (github.com/ROCKNIX/distribution)"),
               lambda r, o: _rocknix_like("unofficialos", r, o, ("unofficialos", "unofficial os"),
                                          "UnofficialOS: no primary source reached (unverified)"),
               _amberelec, _ark_family):
        info = fn(root, osr)
        if info:
            break
    if info is None:
        return {"id": "unknown", "version": None, "cores_dir": None, "core_info_dir": None,
                "default_assign": {"method": None, "verified": False}, "frontends": [],
                "partition": None, "evidence": ["no firmware marker matched"], "core_install": {"strategy": None},
                "cores_writable": False}
    cd = info["cores_dir"]
    for cand in info.get("core_info_dirs", []):       # first existing candidate wins (layouts differ by release)
        if _exists(root, cand):
            info["core_info_dir"] = cand
            break
    info["partition"] = _mountpoint(root, cd) if cd else None
    info["cores_writable"] = _is_writable_dir(root, cd)
    return info


def _is_writable_dir(root, path):
    if not path:
        return False
    full = _p(root, path)
    if not os.path.isdir(full):
        return False
    try:
        st = os.statvfs(full)
        if st.f_flag & getattr(os, "ST_RDONLY", 1):
            return False
    except (OSError, AttributeError):
        pass
    return os.access(full, os.W_OK)


# -------------------------------------------------------- retroarch menu pause
def retroarch_menu_pause(root="/"):
    """Read menu_pause_libretro from the firmware's retroarch.cfg (never writes).

    value True/False, or None when the file or key is missing (RetroArch's
    own default is true). Config paths: see per-firmware ``retroarch_cfg``.
    """
    fw = detect(root)
    for cfg in fw.get("retroarch_cfg", []):
        txt = _read(root, cfg, 1 << 20)
        if txt is None:
            continue
        value = None
        for line in txt.splitlines():
            line = line.strip()
            if line.startswith("menu_pause_libretro"):
                _, _, v = line.partition("=")
                v = v.strip().strip('"').lower()
                if v in ("true", "1"):
                    value = True
                elif v in ("false", "0"):
                    value = False
        return {"value": value, "config": cfg}
    return {"value": None, "config": None}


if __name__ == "__main__":
    import json
    import sys
    print(json.dumps(detect(sys.argv[1] if len(sys.argv) > 1 else "/"), indent=1))
