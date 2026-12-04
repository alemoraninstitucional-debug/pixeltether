# PixelTether v0.8 — requested by the user (2026-12-03)

## 1. Permissions on every firmware (field reports: Knulli + dArkOS "Wi-Fi Direct unsupported";
##    RG353V dArkOS "no permission to change network state" over USB)
## DECISION 2026-12-04: no typed password, no stored password, no sudoers.d install. Elevate the
## SAME WAY the firmware's own Wi-Fi app does (that app never prompts) — through the elevation the
## firmware already grants the port:
- Detect firmware + how ports run and pick the existing elevation helper, in order:
  1. already root (muOS / Knulli / ROCKNIX / AmberELEC) → run directly.
  2. PortMaster `$ESUDO` (its controlled.txt exports sudo/doas; this is how PortMaster ports elevate).
  3. passwordless `sudo -n` (ArkOS / dArkOS grant `ark` NOPASSWD — same channel their WiFi tool uses).
  The RG353V/dArkOS "no permission" report = the broker was NOT routing the net op through $ESUDO/sudo;
  fix = always run ptctl.py through the detected helper. No password UI at all.
- Prefer the firmware's own network manager the native app uses: `nmcli` where NetworkManager runs,
  else the firmware's wpa_cli/scripts. SoftAP + LAN via that same manager.
- "Wi-Fi Direct" (P2P) is NOT a permission problem: it needs P2P built into wpa_supplicant/driver.
  Where absent (Knulli/dArkOS), the native-app equivalent is SoftAP (a normal hotspot via nmcli),
  NOT P2P. Do not promise Wi-Fi Direct everywhere; auto-offer SoftAP/LAN instead.
- Where a method truly can't work (no P2P, no USB gadget), grey it out with the reason + suggest
  SoftAP/LAN, instead of failing after selection.
- Standing constraints still hold: no global sudoers edits, no chmod 777, no PolicyKit changes, no remounts.
- Ask testers for a photo of "Permissions and compatibility" per device.

## 2. Controls consistent on all consoles (Nintendo vs Xbox layouts were confusing)
- Launcher: source PortMaster `control.txt` / `get_controls` and pass `SDL_GAMECONTROLLERCONFIG`
  so SDL GameController mappings come from PortMaster's gamecontrollerdb.
- Use positional buttons: confirm = south/east per a setting; first-run "Press the button you want
  to use to ACCEPT" test, saved in settings, re-run from Language/Settings.
- Footer badges show the console's real label (A/B vs cross/circle vs Xbox A/B) from the mapping.
- Tests: mapping per layout (Nintendo, Xbox, raw joystick fallback).

## 3. USB cable warning (user, 2026-12-04)
- USB Direct screen (before "Start USB Direct") + README: warn that it needs a USB-C <-> USB-C DATA
  cable (charge-only cables do not work), and that at least one console must support USB device
  (gadget/OTG) mode; many handhelds' ports are host-only. If caps say no usb_gadget/usb_host_net,
  show the warning in warn colour and suggest Wi-Fi Direct/SoftAP. EN + ES, fits all resolutions.
- Do it AFTER the controls agent finishes (it edits locales/*.json and ui/screens.py).

## 4. Fake Wi-Fi Direct (user, 2026-12-04): when P2P is missing, Wi-Fi Direct screen silently uses
   AP + join via whatever the firmware has (nmcli / connmanctl / iwd / hostapd / wpa_supplicant mode=2),
   same UI (wait / search / floating consoles), restore the user's Wi-Fi after. Wait for research.
## 5. Core install on every firmware: writable cores dir RetroArch honours + frontend core selection,
   never remount. Wait for research.

## 6. USB role choice: RECEIVES (device, VBUS off) / TRANSMITS (host, VBUS on) — user, 2026-12-04
Research findings (partly unconfirmed, see session report):
- Most OTG ports are PERIPHERAL-only in mainline kernels (RG353 mainline dr_mode="peripheral";
  H700 mainline peripheral, OTG RFC pending). RK3326/RK3566 BSP kernels expose
  /sys/devices/platform/*/*usb2-phy*/otg_mode (otg|peripheral, host unconfirmed) — muOS
  script/var/storage.sh SET_PIXEL_USB_ROLE writes it (root).
- muOS usb_gadget.sh: configfs gadget /sys/kernel/config/usb_gadget/muos, FunctionFS adb/mtp only,
  NO ecm/ncm/rndis; daemon usb_gadgetd may rebind -> pause it or use our own gadget dir.
- No Type-C PD controller confirmed on these boards: treat all as ID-pin/PMIC OTG.
Design:
- USB Direct asks first: "This console RECEIVES (safe, default)" / "This console TRANSMITS (gives power)".
- RECEIVES: set device role (usb_role/*/role=device | otg_mode=peripheral | musb mode | dwc debugfs),
  then our own configfs gadget (ecm, ncm fallback), bind UDC; pause muOS usb_gadgetd if running.
- TRANSMITS: read power-present first (power_supply type USB online=1, extcon USB/CHG, typec partner);
  if power present OR unreadable -> refuse ("the other console is also transmitting / choose RECEIVES on one").
  Then force host (usb_role host | otg_mode host | mode file); re-check; if no control path -> refuse:
  "this console cannot transmit; choose RECEIVES here and TRANSMITS on the other".
  A console with a separate host-only USB port may transmit from that port (it is host by design).
- NEVER write regulator/GPIO files. Restore original role on disconnect (journal).
- Permissions: root -> direct; else sudo -n via broker (same as Wi-Fi), else explain.
- caps report: usb_roles: {"receive": bool, "transmit": bool, "how": "..."}; the UI shows which roles
  this console can take. Do after the Wi-Fi agent finishes (same backend files).

## 7. muOS Device Link compatibility (user, 2026-12-04)
- On muOS: use muOS's own Device Link (status file /run/muos/network/link: status/cable/interface/
  mac/peer_mac/address/peer_address); never touch UDC/gadgets while mulink owns them. (backend agent)
- On other firmwares: CLEAN-ROOM reimplementation of the mulink wire protocol (muOS code is GPL-3.0;
  do NOT copy code, implement from the protocol description only):
  USB 1d6b:0110, one vendor interface ff/4d/4c, bulk IN 0x81 / OUT 0x02 (64 FS / 512 HS);
  record = 2-byte BE length + one Ethernet frame (<=1518), +1 zero byte when (len+2)%64==0;
  device side FunctionFS gadget, host side usbfs (USBDEVFS_CLAIMINTERFACE / SUBMITURB), TAP usblink0;
  beacon EtherType 0x88B5 "MUOSLINK"+0x01 (60 B broadcast, 1 s searching / 5 s paired, 15 s timeout);
  address 169.254.(FNV1a32(lowMAC||highMAC)%254+1).{1 low MAC,2 high MAC}/24.
  Fallback to CDC ECM/NCM when FunctionFS missing (non-muOS pairs only).
- Cores: PixelTether<->PixelTether over that IP needs NO core changes (cores accept any IPv4 from
  status). Playing against muOS stock Pickles: GB via Gambatte Network Server/Client mode (feasible);
  GBA needs Pickles netplay v4 over TLS (big; not planned).

## NEXT VERSION (user, 2026-12-04): netplay core pack
- Add link/netplay cores beyond GBA/GB: SNES, NES, N64 (and maybe PS1 - doubtful: big ISOs, both
  consoles need the same disc image). Pick the best netplay-capable libretro core per system.
- The core assigns the controller port to each player over netplay automatically.
- Same rules as the GBA cable link: fast-forward, pause, save/load states end the session.
- Same install/replace/restore flow as gpSP/Gambatte. NES+SNES(+N64) planned for the next version, not v0.8.
