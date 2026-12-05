#!/bin/bash
# PixelTether Diagnostics: READ-ONLY. Writes pixeltether-diag.txt into the pixeltether folder (ports/pixeltether/),
# or next to this script if that folder is missing. Changes nothing on the console.
# The report is anonymised (MAC -> vendor part only, IP / Wi-Fi names / serials / host / user names / keys removed):
# attach pixeltether-diag.txt when you open an issue. Never reads wpa_supplicant.conf, connman or NetworkManager
# settings, ROMs, saves or BIOS.
# Same sections in the same order as the in-app report (Tools > Diagnostics): with python3 and the app present the
# app's own report generator is used; otherwise the shell fallback below.
HERE="$(cd "$(dirname "$0")" && pwd)"
DEST="$HERE"
APP=""
for d in "$HERE/pixeltether" "$HERE/PixelTether"; do
  [ -d "$d" ] && [ -w "$d" ] && [ "$DEST" = "$HERE" ] && DEST="$d"
  [ -f "$d/backend/sysreport.py" ] && [ -z "$APP" ] && APP="$d"
done
OUT="$DEST/pixeltether-diag.txt"
HEADER="Anonymised: MAC/IP/SSID/serial/host removed. Safe to share."

t() { if command -v timeout >/dev/null 2>&1; then timeout 3 "$@"; else "$@"; fi; }
t40() { if command -v timeout >/dev/null 2>&1; then timeout 40 "$@"; else "$@"; fi; }

if [ -n "$APP" ] && command -v python3 >/dev/null 2>&1; then
  if ( unset PT_ALLOW_TEST; t40 python3 "$APP/backend/sysreport.py" --out "$OUT" ); then
    sync
    sleep 2
    exit 0
  fi
fi

# ---------------------------------------------------------------- shell fallback
redact() {
  HN="$(cat /etc/hostname 2>/dev/null | head -1) $(uname -n 2>/dev/null)"
  USR="$(id -un 2>/dev/null)"
  awk -v hn="$HN" -v usr="$USR" '
  function ipmap(ip) {
    if (ip ~ /^(127\.|169\.254\.|192\.168\.77\.|192\.168\.78\.|0\.0\.0\.0|255\.)/) return ip
    if (!(ip in IPS)) { NIP++; IPS[ip] = "<ip-" NIP ">" }
    return IPS[ip]
  }
  function ssmap(s) { if (!(s in SS)) { NS++; SS[s] = "<ssid-" NS ">" }; return SS[s] }
  function repl(line, word, rep,   out, i) {
    out = ""
    while (word != "" && (i = index(line, word)) > 0) { out = out substr(line, 1, i - 1) rep; line = substr(line, i + length(word)) }
    return out line
  }
  BEGIN { n = split(hn, H, " ") }
  {
    line = $0
    low = tolower(line)
    if (match(low, /(psk|passphrase|password|passwd|secret|session_key|wpa_passphrase|sae_password|token)["\047]?[ \t]*[=:][ \t]*/))
      line = substr(line, 1, RSTART + RLENGTH - 1) "<secret>"
    low = tolower(line)
    if (match(low, /(b?ssid|essid)["\047]?[ \t]*[=:][ \t]*/) || match(low, /^[ \t]*ssid[ \t]+/)) {
      v = substr(line, RSTART + RLENGTH); gsub(/^["\047]|["\047]$/, "", v)
      if (v != "") line = substr(line, 1, RSTART + RLENGTH - 1) ssmap(v)
    }
    if (match(line, /^[ \t]*BSS[ \t]+/)) line = substr(line, 1, RSTART + RLENGTH - 1) ssmap(substr(line, RSTART + RLENGTH, 17)) substr(line, RSTART + RLENGTH + 17)
    if (match(low, /serial[ _-]?(number)?[ \t]*[=:][ \t]*/)) line = substr(line, 1, RSTART + RLENGTH - 1) "<serial>"
    out = ""
    while (match(line, /[0-9A-Fa-f][0-9A-Fa-f][:-][0-9A-Fa-f][0-9A-Fa-f][:-][0-9A-Fa-f][0-9A-Fa-f][:-][0-9A-Fa-f][0-9A-Fa-f][:-][0-9A-Fa-f][0-9A-Fa-f][:-][0-9A-Fa-f][0-9A-Fa-f]/)) {
      m = substr(line, RSTART, RLENGTH); s = substr(m, 3, 1)
      out = out substr(line, 1, RSTART - 1) tolower(substr(m, 1, 8)) s "xx" s "xx" s "xx"; line = substr(line, RSTART + RLENGTH)
    }
    line = out line; out = ""
    while (match(line, /[0-9A-Fa-f]+:[0-9A-Fa-f]+:[0-9A-Fa-f]+:[0-9A-Fa-f]+:[0-9A-Fa-f]+:[0-9A-Fa-f]+:[0-9A-Fa-f]+:[0-9A-Fa-f]+|[0-9A-Fa-f]+::[0-9A-Fa-f:]*[0-9A-Fa-f]/)) {
      m = substr(line, RSTART, RLENGTH); out = out substr(line, 1, RSTART - 1) ipmap(tolower(m)); line = substr(line, RSTART + RLENGTH)
    }
    line = out line; out = ""
    while (match(line, /[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+/)) {
      m = substr(line, RSTART, RLENGTH); nx = substr(line, RSTART + RLENGTH, 1); pv = (RSTART > 1) ? substr(line, RSTART - 1, 1) : ""
      out = out substr(line, 1, RSTART - 1) ((nx ~ /[-A-Za-z0-9.]/ || pv ~ /[-A-Za-z.]/) ? m : ipmap(m)); line = substr(line, RSTART + RLENGTH)
    }
    line = out line
    for (i = 1; i <= n; i++) if (length(H[i]) >= 3 && H[i] != "localhost") line = repl(line, H[i], "<host>")
    if (usr != "" && usr !~ /^(root|ark|odroid|pi|muos|batocera|knulli|rocknix|user|nobody)$/) line = repl(line, usr, "<user>")
    print line
  }'
}
sec() { echo; echo "##### $1"; }
rd() { [ -r "$1" ] && tr -d '\0' < "$1" 2>/dev/null; }
{
  echo "PixelTether diagnostics $(date '+%Y-%m-%d %H:%M:%S')  (shell fallback)"
  sec "device"
  echo "model: $(rd /proc/device-tree/model)"; echo "compatible: $(rd /proc/device-tree/compatible | tr '\0' ' ')"
  [ -d /sys/firmware/devicetree/base ] && echo "devicetree base: present" || echo "devicetree base: absent"
  grep -E '^(Hardware|CPU implementer|CPU part|model name|Revision|Serial|Model)' /proc/cpuinfo 2>/dev/null | sort -u
  echo "nproc: $(nproc 2>/dev/null)"; echo "uname: $(uname -a)"; echo "version: $(cat /proc/version 2>/dev/null)"
  sed 's/^/os-release: /' /etc/os-release 2>/dev/null | head -6
  [ -s /etc/hostname ] && echo "hostname: <host>"
  echo "/boot names: $(ls /boot/*.ini /boot/*.txt 2>/dev/null | xargs -n1 basename 2>/dev/null | tr '\n' ' ')"
  [ -d /opt/muos/config ] && echo "muOS config device files: $(ls /opt/muos/config/device 2>/dev/null | tr '\n' ' ')"
  for c in /userdata/system/batocera.conf /userdata/system/knulli.conf; do
    [ -f "$c" ] && echo "$c keys: $(grep -oE '^[^#=]*(model|board|device|system\.)[^=]*' "$c" | head -30 | tr '\n' ' ')"; done
  echo "ArkOS/dArkOS markers: $(ls -d /home/ark/.config/.DEVICE /home/ark/.config/.VERSION /home/ark/.config/.OS /opt/system/Advanced 2>/dev/null | tr '\n' ' ')"
  [ -d /storage/.config/system ] && echo "ROCKNIX-like id file present: /storage/.config/system"
  sec "memory/storage"
  head -6 /proc/meminfo; t df -h 2>&1 | head -30
  awk '$3 !~ /^(proc|sysfs|devpts|cgroup2?|debugfs|tracefs|securityfs|pstore|bpf|mqueue|hugetlbfs|fusectl)$/ { split($4, o, ","); print "mount", $1, $2, $3, o[1] }' /proc/mounts 2>/dev/null | head -60
  sec "display"
  [ -d /sys/class/graphics/fb0 ] && echo "fb0: virtual_size=$(rd /sys/class/graphics/fb0/virtual_size) bits_per_pixel=$(rd /sys/class/graphics/fb0/bits_per_pixel) rotate=$(rd /sys/class/graphics/fb0/rotate)"
  command -v fbset >/dev/null 2>&1 && t fbset -s 2>&1 | head -12
  for c in /sys/class/drm/*; do [ -e "$c/status" ] && echo "drm $(basename $c): status=$(rd $c/status) enabled=$(rd $c/enabled) modes=$(rd $c/modes | head -8 | tr '\n' ' ')"; done
  env | grep -E '^(SDL_VIDEODRIVER|SDL_VIDEO_EGL_DRIVER|SDL_RENDER_DRIVER|DISPLAY|WAYLAND_DISPLAY|SDL_ROTATION)=' | sed 's/^/env /'
  echo "backlight: $(ls /sys/class/backlight 2>/dev/null | tr '\n' ' ')"
  sec "input/controllers"
  awk '/^I:/{i=$0} /^N:/{n=$0} /^H:/{print "input", n, i, $0}' /proc/bus/input/devices 2>/dev/null
  echo "by-id: $(ls /dev/input/by-id 2>/dev/null | tr '\n' ' ')"
  [ -n "$SDL_GAMECONTROLLERCONFIG" ] && { echo "SDL_GAMECONTROLLERCONFIG: set"; echo "$SDL_GAMECONTROLLERCONFIG" | head -3 | cut -d, -f1,2 | sed 's/^/  guid /'; } || echo "SDL_GAMECONTROLLERCONFIG: unset"
  for d in /usr/share/retroarch/autoconfig /opt/muos/share/retroarch/autoconfig /home/ark/.config/retroarch/autoconfig /storage/.config/retroarch/autoconfig; do
    [ -d "$d" ] && find "$d" -name '*.cfg' 2>/dev/null | head -40 | sed 's/^/  /'; done
  sec "audio"
  command -v aplay >/dev/null 2>&1 && t aplay -l 2>&1 | head -20; echo "/proc/asound/cards:"; head -20 /proc/asound/cards 2>/dev/null
  sec "power"
  for p in /sys/class/power_supply/*; do [ -e "$p" ] && echo "supply $(basename $p) type=$(rd $p/type) online=$(rd $p/online) status=$(rd $p/status) capacity=$(rd $p/capacity)"; done
  for r in /sys/class/regulator/*; do [ -e "$r/name" ] && echo "regulator $(rd $r/name) state=$(rd $r/state)"; done
  sec "wifi"
  for n in /sys/class/net/*; do [ -d "$n/wireless" ] || [ -e "$n/phy80211" ] || continue
    echo "iface $(basename $n) driver=$(basename "$(readlink -f $n/device/driver)" 2>/dev/null) ids=$(rd $n/device/vendor):$(rd $n/device/device) modalias=$(rd $n/device/modalias)"; done
  echo "-- iw list (filtered)"
  command -v iw >/dev/null 2>&1 && t iw list 2>&1 | awk '/Wiphy|Band [0-9]|Supported interface modes|software interface modes|valid interface combinations|Frequencies/{print; k=1; next} k && /\* |#\{|total <=/{print; next} {k=0}'
  echo "-- iw dev"; command -v iw >/dev/null 2>&1 && t iw dev 2>&1 | head -60
  echo "-- iw reg get"; command -v iw >/dev/null 2>&1 && t iw reg get 2>&1 | head -30
  echo "-- rfkill"; for r in /sys/class/rfkill/*; do [ -e "$r/name" ] && echo "$(basename $r) name=$(rd $r/name) type=$(rd $r/type) soft=$(rd $r/soft) hard=$(rd $r/hard)"; done
  echo "-- dmesg (wifi / firmware, last 30)"; dmesg 2>/dev/null | grep -iE 'firmware|wlan|cfg80211|8188|8189|8723|8821|rtw|rtl|brcm|aic|ssv|xradio|mt76|ath' | tail -30
  echo "-- network stacks"
  for s in connmand NetworkManager iwd wpa_supplicant hostapd dnsmasq udhcpc dhcpcd; do
    p="$(command -v $s 2>/dev/null)"; r=False; pidof "$s" >/dev/null 2>&1 && r=True
    v=-; case "$s" in wpa_supplicant|hostapd) [ -n "$p" ] && v="$(t $p -v 2>&1 | grep -m1 . )";; udhcpc) ;; *) [ -n "$p" ] && v="$(t $p --version 2>&1 | grep -m1 .)";; esac
    echo "$s path=${p:--} running=$r version=$v"; done
  echo "wpa_supplicant ctrl dirs: $(ls -d /var/run/wpa_supplicant /run/wpa_supplicant 2>/dev/null | while read d; do echo "$d [$(ls $d | tr '\n' ' ')]"; done)"
  sec "usb"
  echo "udc: $(ls /sys/class/udc 2>/dev/null | tr '\n' ' ')"
  for r in /sys/class/usb_role/*; do [ -e "$r/role" ] && echo "usb_role $r = $(rd $r/role)"; done
  mount | grep -E "configfs|functionfs"; ls /sys/kernel/config/usb_gadget 2>&1
  for f in /sys/devices/platform/*/*/otg_mode /sys/devices/platform/*/otg_mode /sys/devices/platform/*/musb-hdrc*/mode /sys/kernel/debug/usb/*/mode; do [ -e "$f" ] && echo "$f = $(rd "$f")"; done
  echo "== sunxi usbc0 (role control discovery) =="
  for d in /sys/devices/platform/soc*/usbc0 /sys/devices/platform/soc*/*/usbc0 /sys/bus/platform/devices/*usbc0*; do [ -e "$d" ] && { echo "$d:"; ls -la "$d/" 2>&1; for f in otg_role usb_host usb_device usb_null; do [ -f "$d/$f" ] && echo "  $f = $(rd "$d/$f")"; done; }; done
  echo "== platform devices (usb) =="; ls /sys/bus/platform/devices/ 2>/dev/null | grep -i usb
  echo "== drivevbus regulator consumers (read-only) =="
  for r in /sys/class/regulator/*; do case "$(rd $r/name)" in *drivevbus*) echo "$(rd $r/name) ($(basename $r)) state=$(rd $r/state) num_users=$(rd $r/num_users)"; ls -la "$r/" 2>&1 | grep -- "->";; esac; done
  echo "== extcon =="; for e in /sys/class/extcon/*; do [ -e "$e" ] && echo "$(basename $e) $(rd $e/name): $(rd $e/state | tr '\n' ' ')"; done
  echo "== typec =="; ls /sys/class/typec 2>&1
  echo "== net links =="; ip -br link 2>&1; ip -br addr 2>&1
  echo "== lsusb-like =="
  for d in /sys/bus/usb/devices/*; do [ -e "$d/idVendor" ] && echo "$(basename $d) $(rd $d/idVendor):$(rd $d/idProduct) class=$(rd $d/bDeviceClass) product=$(rd $d/product) drivers=$(for i in $d/$(basename $d):*; do [ -e "$i/driver" ] && basename "$(readlink -f $i/driver)"; done | sort -u | tr '\n' ',')"; done
  echo "== dmesg (usb, last 40) =="; dmesg 2>/dev/null | grep -iE "dwc|udc|gadget|otg|usb_role|configfs|musb|sunxi" | tail -40
  sec "kernel"
  if [ -r /proc/config.gz ]; then zcat /proc/config.gz | grep -E '^(# )?CONFIG_(NET|WIRELESS|CFG80211|NL80211_TESTMODE|MAC80211|TUN|BRIDGE|VETH|NETFILTER|NF_TABLES|NF_NAT|IP_NF_|USB_NET_|USB_USBNET|USB_GADGET|USB_CONFIGFS|USB_F_|USB_LIBCOMPOSITE|USB_FUNCTIONFS|USB_ROLE_SWITCH|USB_OTG|USB_DWC|USB_MUSB|USB_SUNXI|PACKET|UNIX)' | head -400; else echo "/proc/config.gz not readable"; fi
  echo "modules loaded: $(awk '{print $1}' /proc/modules 2>/dev/null | sort | tr '\n' ' ')"
  sec "software"
  command -v python3 >/dev/null 2>&1 && echo "python: $(python3 -V 2>&1)" || echo "python: missing"
  echo "SDL2: $(ls /usr/lib/libSDL2-2.0.so* /usr/lib/*/libSDL2-2.0.so* /usr/lib64/libSDL2-2.0.so* 2>/dev/null | xargs -n1 basename 2>/dev/null | sort -u | tr '\n' ' ')"
  for p in /roms/ports/PortMaster /mnt/mmc/MUOS/PortMaster /storage/roms/ports/PortMaster /userdata/roms/ports/PortMaster /opt/system/Tools/PortMaster /roms2/ports/PortMaster; do
    [ -d "$p" ] && echo "PortMaster: $p version=$(rd $p/version)"; done
  for r in retroarch /usr/bin/retroarch /opt/muos/bin/retroarch /usr/local/bin/retroarch; do command -v "$r" >/dev/null 2>&1 && { echo "retroarch: $(command -v $r)"; t "$r" --version 2>&1 | head -3 | sed 's/^/  /'; break; }; done
  for d in /usr/lib/libretro /opt/muos/share/core /home/ark/.config/retroarch/cores /tmp/cores /usr/share/libretro/cores /storage/.config/retroarch/cores /userdata/system/cores; do
    [ -d "$d" ] || continue; echo "cores dir $d:"
    for f in "$d"/gpsp*_libretro.so "$d"/gambatte*_libretro.so; do [ -f "$f" ] && echo "  $(basename $f) size=$(wc -c < "$f") sha256=$(sha256sum "$f" 2>/dev/null | cut -c1-12)"; done; done
  sec "privileges"
  echo "euid: $(id -u)"; command -v sudo >/dev/null 2>&1 && { t sudo -n true 2>/dev/null && echo "sudo -n: True" || echo "sudo -n: False"; } || echo "sudo: missing"
  echo "PT_ESUDO: ${PT_ESUDO:-unset}" | cut -d' ' -f1-3
  for d in "$APP" "$DEST"; do [ -n "$d" ] && { [ -w "$d" ] && echo "writable $d: True" || echo "writable $d: False"; }; done
  sec "pixeltether"
  [ -n "$APP" ] && echo "app version: $(grep -m1 -o 'APP_VERSION = "[^"]*"' "$APP/backend/contract.py" 2>/dev/null)"
  [ -n "$APP" ] && [ -f "$APP/conf/settings.json" ] && echo "settings: $(grep -viE 'key|pass|secret|token|psk' "$APP/conf/settings.json" | tr -d '\n' | cut -c1-1500)"
  for l in /tmp/pixeltether/broker.log "$APP/pixeltether.log" /tmp/pixeltether/pixeltether.log; do [ -f "$l" ] && { echo "-- $(basename $l) (last 50)"; tail -50 "$l"; }; done
} 2>&1 | redact > "$OUT.tmp"
{ echo "$HEADER"; cat "$OUT.tmp"; } > "$OUT"; rm -f "$OUT.tmp"
sync
echo "Saved: $OUT"
sleep 2
