# PixelTether

Plug & Play & Transfer. A small link app plus two patched libretro cores (based on
gpSP and Gambatte) for playing GB/GBC/GBA games with a friend on a second handheld.

- Needs: the firmware's Python 3 (PortMaster already requires it) and SDL2. No runtime download.
- Data: nothing is uploaded anywhere. No ROMs, no BIOS images are included; supply your own.
- Cores are installed only from inside the app (Cores menu) into the firmware's own
  core folder, tracked by a manifest, and can be uninstalled again.
- Status: built and tested on emulated/fake trees only; see docs/COMPATIBILITY.md.

Thanks to the gpSP (GPLv2), Gambatte (GPLv2) and PortMaster authors.
Licenses: see licenses/.
