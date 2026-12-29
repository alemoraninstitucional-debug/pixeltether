"""Fake firmware trees for tests (NOT real firmware images; layout from firmware.py rules)."""
import json
import os
import struct

HERE = os.path.dirname(os.path.abspath(__file__))

OS_RELEASE = {
    "muos": None,
    "muos_2606": None,
    "muos_2612": None,
    "arkos": 'NAME="Ubuntu"\nID=ubuntu\nVERSION_ID="19.10"\n',
    "darkos": 'NAME="Debian GNU/Linux"\nID=debian\nVERSION_ID="12"\n',
    "rocknix": 'NAME="ROCKNIX"\nOS_NAME="ROCKNIX"\nVERSION_ID="20250101"\n',
    "unofficialos": 'NAME="UnofficialOS"\nVERSION_ID="2025.1"\n',
    "amberelec": 'NAME="AmberELEC"\nVERSION_ID="20240101"\n',
    "knulli": 'NAME="Knulli"\nVERSION_ID="2025.1"\n',
    "unknown": 'NAME="SomethingElse"\nID=other\n',
}
ARCHES = {  # arch -> (bits, e_machine, e_flags, interp, multiarch dir)
    "aarch64": (64, 183, 0, "/lib/ld-linux-aarch64.so.1", "aarch64-linux-gnu"),
    "armhf": (32, 40, 0x5000400, "/lib/ld-linux-armhf.so.3", "arm-linux-gnueabihf"),
    "armel": (32, 40, 0x5000200, "/lib/ld-linux.so.3", "arm-linux-gnueabi"),
    "x86_64": (64, 62, 0, "/lib64/ld-linux-x86-64.so.2", "x86_64-linux-gnu"),
}
RA_PATH = {"arkos": "/opt/retroarch/bin/retroarch", "darkos": "/opt/retroarch/bin/retroarch"}

ES_CFG = """<?xml version="1.0"?>
<systemList>
  <system>
    <name>gba</name>
    <fullname>GBA</fullname>
    <path>/roms/gba</path>
    <extension>.gba .GBA .zip</extension>
    <command>/usr/local/bin/retroarch -L /home/ark/.config/retroarch/cores/mgba_libretro.so %ROM%</command>
  </system>
  <system>
    <name>gb</name>
    <fullname>GB</fullname>
    <path>/roms/gb</path>
    <extension>.gb .GB</extension>
    <command>/usr/local/bin/retroarch -L /home/ark/.config/retroarch/cores/gambatte_libretro.so %ROM%</command>
  </system>
  <system>
    <name>gbc</name>
    <fullname>GBC</fullname>
    <path>/roms/gbc</path>
    <extension>.gbc .GBC</extension>
    <command>/usr/local/bin/retroarch -L /home/ark/.config/retroarch/cores/gambatte_libretro.so %ROM%</command>
  </system>
</systemList>
"""


ES_CFG_CORE = """<?xml version="1.0"?>
<systemList>
%s</systemList>
"""
ES_SYS_CORE = """  <system>
    <name>%(n)s</name>
    <path>/roms/%(n)s</path>
    <extension>%(e)s</extension>
    <command>/usr/local/bin/%%EMULATOR%% -L /home/ark/.config/%%EMULATOR%%/cores/%%CORE%%_libretro.so %%ROM%%</command>
    <emulators>
      <emulator name="retroarch">
        <cores>
          <core>%(c)s</core>
        </cores>
      </emulator>
    </emulators>
  </system>
"""


# ES-next style system definitions (ROCKNIX/AmberELEC format: <core>name</core> inside <emulator><cores>)
ES_SYS_RA = """  <system>
    <name>%(n)s</name>
    <fullname>%(n)s</fullname>
    <path>/storage/roms/%(n)s</path>
    <extension>%(e)s</extension>
    <command>/usr/bin/runemu.sh %%ROM%% -P%%SYSTEM%% --core=%%CORE%% --emulator=%%EMULATOR%%</command>
    <emulators>
      <emulator name="%(emu)s">
        <cores>
%(c)s        </cores>
      </emulator>
    </emulators>
  </system>
"""
ES_CORES = {"gba": ("mgba", "gpsp", "vbam"), "gb": ("gambatte", "mgba"), "gbc": ("gambatte", "mgba")}
# muOS core manifest (schema read from MustardOS/frontend coredb.c; the stock definitions are not in the repo)
MUOS_SYSTEMS = (("Nintendo", "Nintendo Game Boy Advance", "mGBA", ("mgba", "gpsp")),
                ("Nintendo", "Nintendo Game Boy", "Gambatte", ("gambatte",)),
                ("Nintendo", "Nintendo Game Boy Color", "Gambatte", ("gambatte",)))
# muOS 2606.0 "Andromeda" single-file core.json layout (one file with all systems + folder names)
MUOS_2606_SYSTEMS = (
    ("Nintendo Game Boy Advance", "mGBA", ("mgba", "gpsp"),
     ["gba", "game boy advance", "nintendo game boy advance"]),
    ("Nintendo Game Boy", "Gambatte", ("gambatte",),
     ["gb", "game boy", "nintendo game boy"]),
    ("Nintendo Game Boy Color", "Gambatte", ("gambatte",),
     ["gbc", "game boy color", "nintendo game boy color"]),
    ("Nintendo NES-Famicom", "FCEUmm", ("fceumm", "nestopia"),
     ["nes", "fc", "famicom", "nintendo nes-famicom"]),
    ("Nintendo SNES-SFC", "Snes9x", ("snes9x",),
     ["snes", "sfc", "super famicom", "nintendo snes-sfc"]),
    ("SNK Neo Geo", "FBNeo", ("fbneo",),
     ["neogeo", "neo geo", "snk neo geo"]),
)
# muOS 2612 per-system manifest layout (<Brand>/<System>.json, lowercase libretro keys, runtime "libretro")
MUOS_2612_SYSTEMS = (
    ("Nintendo", "Nintendo Game Boy Advance", "mgba", ("mgba", "gpsp"), ["gba"]),
    ("Nintendo", "Nintendo Game Boy", "gambatte", ("gambatte",), ["gb"]),
    ("Nintendo", "Nintendo Game Boy Color", "gambatte", ("gambatte",), ["gbc"]),
    ("Nintendo", "Nintendo NES - Famicom", "fceumm", ("fceumm", "nestopia"), ["nes", "fc"]),
    ("Nintendo", "Nintendo SNES - SFC", "snes9x", ("snes9x",), ["snes", "sfc"]),
    ("SNK", "SNK Neo Geo", "fbneo", ("fbneo",), ["neogeo"]),
)


def es_systems_ra(extra="", emulator="retroarch"):
    exts = {"gba": ".gba .zip", "gb": ".gb .zip", "gbc": ".gbc .zip"}
    body = "".join(ES_SYS_RA % {"n": n, "e": exts[n], "emu": emulator,
                                "c": "".join("          <core%s>%s</core>\n" % (' default="true"' if i == 0 else "", c)
                                             for i, c in enumerate(cs))} for n, cs in ES_CORES.items())
    return '<?xml version="1.0" encoding="UTF-8"?>\n<systemList>\n' + body + extra + "</systemList>\n"


def muos_manifest(root):
    names = {"mgba": "mGBA", "gpsp": "gpSP", "gambatte": "Gambatte"}
    for ns, key, dflt, stock in MUOS_SYSTEMS:
        ents = {names[c]: {"name": names[c], "core": "%s_libretro.so" % c, "launcher": "general.sh",
                           "config": names[c]} for c in stock}
        _w(root, "/opt/muos/share/info/manifest/core/%s/%s.json" % (ns, key),
           json.dumps({"catalogue": key, "runtime": "retroarch", "default": dflt, "libretro": ents}, indent=4) + "\n")
    os.makedirs(os.path.join(root, "run/muos/storage/info/manifest/core"), exist_ok=True)


def muos_manifest_single(root):
    names = {"mgba": "mGBA", "gpsp": "gpSP", "gambatte": "Gambatte",
             "fceumm": "FCEUmm", "nestopia": "Nestopia", "snes9x": "Snes9x", "fbneo": "FBNeo"}
    doc = {}
    for key, dflt, stock, folders in MUOS_2606_SYSTEMS:
        ents = {names[c]: {"name": names[c], "core": "%s_libretro.so" % c, "launcher": "general.sh",
                           "config": names[c]} for c in stock}
        doc[key] = {"catalogue": key, "runtime": "retroarch", "default": dflt,
                    "folders": list(folders), "libretro": ents}
    _w(root, "/opt/muos/share/info/manifest/core.json", json.dumps(doc, indent=4) + "\n")
    os.makedirs(os.path.join(root, "run/muos/storage/info/manifest"), exist_ok=True)


def muos_manifest_2612(root):
    names = {"mgba": "mGBA", "gpsp": "gpSP", "gambatte": "Gambatte",
             "fceumm": "FCEUmm", "nestopia": "Nestopia", "snes9x": "Snes9x", "fbneo": "FBNeo"}
    for brand, sysname, dflt, stock, friendly in MUOS_2612_SYSTEMS:
        ents = {c: {"name": names[c], "core": "%s_libretro.so" % c, "config": names[c],
                    "bios_required": 0} for c in stock}
        doc = {"catalogue": sysname, "lookup": 0, "default": dflt, "friendly": list(friendly),
               "libretro": ents, "runtime": "libretro"}
        _w(root, "/opt/muos/share/info/manifest/core/%s/%s.json" % (brand, sysname),
           json.dumps(doc, indent=4) + "\n")
    os.makedirs(os.path.join(root, "run/muos/storage/info/manifest/core"), exist_ok=True)


def _w(root, path, text="", mode=None):
    full = os.path.join(root, path.lstrip("/"))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w") as f:
        f.write(text)
    if mode:
        os.chmod(full, mode)


def elf_bytes(bits=64, machine=183, flags=0, interp="/lib/ld-linux-aarch64.so.1", endian="<"):
    ip = interp.encode() + b"\0" if interp else b""
    if bits == 64:
        eh = b"\x7fELF" + bytes([2, 1 if endian == "<" else 2, 1]) + b"\0" * 9
        eh += struct.pack(endian + "HHIQQQIHHHHHH", 2, machine, 1, 0, 64, 0, flags, 64, 56, 1 if ip else 0, 0, 0, 0)
        ph = struct.pack(endian + "IIQQQQQQ", 3, 4, 120, 0, 0, len(ip), len(ip), 1) if ip else b""
    else:
        eh = b"\x7fELF" + bytes([1, 1 if endian == "<" else 2, 1]) + b"\0" * 9
        eh += struct.pack(endian + "HHIIIIIHHHHHH", 2, machine, 1, 0, 52, 0, flags, 52, 32, 1 if ip else 0, 0, 0, 0)
        ph = struct.pack(endian + "IIIIIIII", 3, 84, 0, 0, len(ip), len(ip), 4, 1) if ip else b""
    return eh + ph + ip + b"\0" * 64


def make_elf(root, path, arch="aarch64"):
    bits, mach, flags, interp, _ = ARCHES[arch]
    full = os.path.join(root, path.lstrip("/"))
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "wb") as f:
        f.write(elf_bytes(bits, mach, flags, interp))
    os.chmod(full, 0o755)


def make_libc(root, arch="aarch64", version="2.28", name_style="file"):
    """libc.so.6 whose real file carries the glibc version (as file name or only as a string)."""
    _, _, _, interp, multi = ARCHES[arch]
    d = os.path.join(root, "lib", multi)
    os.makedirs(d, exist_ok=True)
    body = b"x" * 100 + b"GNU C Library (Debian GLIBC %s-1) stable release version %s.\n" % (
        version.encode(), version.encode())
    real = "libc-%s.so" % version if name_style == "file" else "libc.so.6"
    with open(os.path.join(d, real), "wb") as f:
        f.write(body)
    if real != "libc.so.6":
        if os.path.lexists(os.path.join(d, "libc.so.6")):
            os.unlink(os.path.join(d, "libc.so.6"))
        os.symlink(real, os.path.join(d, "libc.so.6"))


def make(kind, root, retroarch_cfg=None, ra_arch="aarch64", libc="2.28"):
    """Create fake firmware `kind` under `root` (an existing empty directory)."""
    osr = OS_RELEASE[kind]
    if osr:
        _w(root, "/etc/os-release", osr)
    if kind in ("muos", "muos_2606", "muos_2612"):
        os.makedirs(os.path.join(root, "opt/muos/share/core"))
        os.makedirs(os.path.join(root, "opt/muos/share/info/core_info"))
        os.makedirs(os.path.join(root, "opt/muos/share/info/override"))
        rom_dirs = ("Nintendo Game Boy Advance", "Nintendo Game Boy", "Nintendo Game Boy Color")
        if kind == "muos_2606":
            rom_dirs += ("Nintendo NES-Famicom", "Nintendo SNES-SFC", "SNK Neo Geo")
        elif kind == "muos_2612":
            rom_dirs = tuple(s[1] for s in MUOS_2612_SYSTEMS)
        for d in rom_dirs:
            os.makedirs(os.path.join(root, "mnt/mmc/ROMS", d))
        with open(os.path.join(HERE, "muos_lr-general.sh")) as f:
            _w(root, "/opt/muos/script/launch/lr-general.sh", f.read(), 0o755)
        if kind == "muos_2606":
            _w(root, "/opt/muos/config/system/version", "2606.0_ANDROMEDA\n")
            muos_manifest_single(root)
        elif kind == "muos_2612":
            _w(root, "/opt/muos/config/system/version", "2612_TEST\n")
            muos_manifest_2612(root)
            _w(root, "/opt/muos/script/var/retro.sh", "#!/bin/sh\nSETUP_APP() {\n\t:\n}\n")
            _w(root, "/opt/muos/frontend/module/muxretro", "#!/bin/sh\nexit 0\n", 0o755)
            for name, text in (("governor", "ondemand\n"), ("default", "ondemand\n"),
                               ("content_governor", "performance\n")):
                _w(root, "/opt/muos/device/config/cpu/" + name, text)
            for name, text in (("modern.txt", "# modern gamecontrollerdb\n"),
                               ("retro.txt", "# retro gamecontrollerdb\n")):
                _w(root, "/opt/muos/device/control/gamecontrollerdb/" + name, text)
            for name, text in (("core.gov", "ondemand\n"), ("core.con", "retro\n"),
                               ("core.rac", "default\n"), ("Tetris.gov", "powersave\n")):
                _w(root, "/opt/muos/share/info/content/Nintendo Game Boy/" + name, text)
        else:
            _w(root, "/opt/muos/config/system/version", "2508.0_TEST\n")
            muos_manifest(root)
        cfg = "/opt/muos/share/info/config/retroarch.cfg"
    elif kind in ("arkos", "darkos"):
        os.makedirs(os.path.join(root, "home/ark/.config/retroarch/cores"))
        os.makedirs(os.path.join(root, "home/ark/.config/retroarch/playlists"))
        os.makedirs(os.path.join(root, "etc/emulationstation"))
        if kind == "darkos":     # %CORE% layout + es_settings.cfg (real ArkOS mechanism, unverified)
            body = "".join(ES_SYS_CORE % {"n": n, "e": e, "c": c} for n, e, c in
                           (("gba", ".gba .GBA", "mgba"), ("gb", ".gb", "gambatte"), ("gbc", ".gbc", "gambatte")))
            _w(root, "/etc/emulationstation/es_systems.cfg", ES_CFG_CORE % body)
            _w(root, "/home/ark/.emulationstation/es_settings.cfg",
               '<?xml version="1.0"?>' + chr(10) + '<string name="ThemeSet" value="x" />' + chr(10) +
               '<string name="gba.core" value="mgba" />' + chr(10))
        else:
            _w(root, "/etc/emulationstation/es_systems.cfg", ES_CFG)
        for name in ("Nintendo - Game Boy Advance.lpl", "Nintendo - Game Boy.lpl",
                     "Nintendo - Game Boy Color.lpl"):
            _w(root, "/home/ark/.config/retroarch/playlists/" + name,
               json.dumps({"version": "1.5", "default_core_path": "/old/mgba_libretro.so",
                           "default_core_name": "old", "items": []}, indent=2))
        cfg = "/home/ark/.config/retroarch/retroarch.cfg"
    else:
        if kind != "unknown":
            os.makedirs(os.path.join(root, "usr/lib/libretro"))
        if kind in ("rocknix", "unofficialos", "amberelec"):
            # tmp-cores.mount: /tmp/cores = overlay(lower /usr/lib/libretro, upper /storage/cores)
            os.makedirs(os.path.join(root, "tmp/cores"))
            os.makedirs(os.path.join(root, "storage/cores"))
            _w(root, "/usr/config/emulationstation/es_systems.cfg", es_systems_ra())
        if kind == "amberelec":
            os.makedirs(os.path.join(root, "storage/.emulationstation"))
            _w(root, "/storage/.config/distribution/configs/distribution.conf",
               "global.language=en\nnds.core=melonds\ngba.core=mgba\n")
        elif kind in ("rocknix", "unofficialos"):
            os.makedirs(os.path.join(root, "storage/.config/emulationstation"))
        if kind == "knulli":
            os.makedirs(os.path.join(root, "usr/share/libretro/info"))
            os.makedirs(os.path.join(root, "userdata/system/configs/emulationstation"))
            _w(root, "/usr/share/emulationstation/es_systems.cfg", es_systems_ra(emulator="libretro"))
            _w(root, "/userdata/system/batocera.conf", "# user settings\nglobal.language=en\ngba.core=mgba\n")
        elif kind in ("rocknix", "unofficialos"):
            _w(root, "/storage/.config/system/configs/system.cfg",
               "global.language=en\nnds.core=melonds\ngba.core=mgba\n")
        cfg = {"knulli": "/userdata/system/configs/retroarch/retroarchcustom.cfg",
               "unknown": None}.get(kind, "/storage/.config/retroarch/retroarch.cfg")
    if kind != "unknown" and ra_arch:
        make_elf(root, RA_PATH.get(kind, "/usr/bin/retroarch"), ra_arch)
        make_libc(root, ra_arch if ra_arch in ARCHES else "aarch64", libc)
    if retroarch_cfg is not None and cfg:
        _w(root, cfg, retroarch_cfg)


PROBE_OK = """#!/bin/sh
# fake pt_probe (tests only): fails when the core file contains BADCORE; library_name comes from a
# LIBNAME=<x> marker in the file, else from the file name (gpsp -> gpSP, gambatte -> Gambatte)
if grep -aq BADCORE "$1"; then
  echo '{"ok":false,"path":"'"$1"'","error":"fake load failure"}'; exit 1
fi
n=$(grep -ao 'LIBNAME=[A-Za-z]*' "$1" | head -1 | cut -d= -f2)
if [ -z "$n" ]; then
  case "$(basename "$1" | tr A-Z a-z)" in
    gpsp*) n=gpSP;; gambatte*) n=Gambatte;; *) n=fake;;
  esac
fi
echo '{"ok":true,"api_version":1,"path":"'"$1"'","library_name":"'"$n"'","library_version":"0.7-test","valid_extensions":"gba"}'
exit 0
"""


def make_package(app_dir, arch="aarch64", core_bytes=b"\x7fELFfake-core-", variant="glibc2.28", probe=True):
    """Create a fake app tree with cores/<arch>/<variant>/ files and a fake bin/<arch>/pt_probe."""
    d = os.path.join(app_dir, "cores", arch, variant) if variant else os.path.join(app_dir, "cores", arch)
    os.makedirs(d, exist_ok=True)
    for n in ("gpsp", "gambatte"):
        with open(os.path.join(d, n + "_pixeltether_libretro.so"), "wb") as f:
            f.write(core_bytes + n.encode() * 100)
        with open(os.path.join(d, n + "_pixeltether_libretro.info"), "w") as f:
            f.write('display_name = "PixelTether Link (%s)"\n' % n)
    if probe:
        _w(app_dir, "bin/%s/pt_probe" % arch, PROBE_OK, 0o755)
    return d
