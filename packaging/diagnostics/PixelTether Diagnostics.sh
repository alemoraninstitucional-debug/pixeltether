#!/bin/bash
# PixelTether Diagnostics: READ-ONLY. Writes pixeltether-diag.txt into the pixeltether folder (ports/pixeltether/),
# or next to this script if that folder is missing. Changes nothing on the console.
# The report is anonymised (MAC -> vendor part only, IP / Wi-Fi names / serials / host / user names / keys removed):
# attach pixeltether-diag.txt when you open an issue. Never reads wpa_supplicant.conf, connman or NetworkManager
# settings, ROMs, saves or BIOS.
# Same sections in the same order as the in-app report (Tools > Diagnostics): with python3 and an app that has
# backend/sysreport.py the app's own report generator is used; otherwise the shell fallback below (its header
# says why).
HERE="$(cd "$(dirname "$0")" && pwd)"
DEST="$HERE"
APP=""
APPDIR=""
for d in "$HERE/pixeltether" "$HERE/PixelTether"; do
  [ -d "$d" ] && [ -w "$d" ] && [ "$DEST" = "$HERE" ] && DEST="$d"
  [ -z "$APPDIR" ] && { [ -f "$d/pixeltether.py" ] || [ -d "$d/backend" ]; } && APPDIR="$d"
  [ -f "$d/backend/sysreport.py" ] && [ -z "$APP" ] && APP="$d"
done
OUT="$DEST/pixeltether-diag.txt"
HEADER="Anonymised: MAC/IP/SSID/serial/host removed. Safe to share."

t() { if command -v timeout >/dev/null 2>&1; then timeout 3 "$@"; else "$@"; fi; }
t40() { if command -v timeout >/dev/null 2>&1; then timeout 40 "$@"; else "$@"; fi; }

if [ -z "$APPDIR" ]; then
  REASON="app folder not found next to this script"
elif [ -z "$APP" ]; then
  REASON="app without sysreport.py (older version)"
elif ! command -v python3 >/dev/null 2>&1; then
  REASON="python3 missing"
else
  ( unset PT_ALLOW_TEST; t40 python3 "$APP/backend/sysreport.py" --out "$OUT" )
  RC=$?
  if [ "$RC" = "0" ]; then
    sync
    sleep 2
    exit 0
  fi
  REASON="python report failed rc=$RC"
fi

# ---------------------------------------------------------------- shell fallback
# Board / OS words (device-tree compatible + model, os-release NAME / ID): a host name equal to one of them is the
# board's name, not the user's, and is kept.
board_words() {
  { for f in /proc/device-tree/compatible /proc/device-tree/model; do [ -r "$f" ] && tr '\0' '\n' < "$f"; done
    grep -E '^(NAME|ID|ID_LIKE|VARIANT_ID)=' /etc/os-release 2>/dev/null | cut -d= -f2- | tr -d '"'
  } 2>/dev/null | tr ', /' '\n\n\n' | awk 'NF' | tr '\n' ' '
}
redact() {
  HN="${PT_REDACT_HOSTS-$(head -1 /etc/hostname 2>/dev/null) $(uname -n 2>/dev/null)}"
  USR="${PT_REDACT_USER-$(id -un 2>/dev/null)}"
  KEEP="${PT_REDACT_KEEP-$(board_words)}"
  awk -v hn="$HN" -v usr="$USR" -v keep="$KEEP" '
  function ipmap(ip) {
    if (ip ~ /^(127\.|169\.254\.|192\.168\.77\.|192\.168\.78\.|0\.0\.0\.0|255\.)/) return ip
    if (!(ip in IPS)) { NIP++; IPS[ip] = "<ip-" NIP ">" }
    return IPS[ip]
  }
  function ssmap(s) { if (!(s in SS)) { NS++; SS[s] = "<ssid-" NS ">" }; return SS[s] }
  function ch(s, i) { return (i < 1 || i > length(s)) ? "" : substr(s, i, 1) }
  function repl(line, word, rep,   out, i) {
    out = ""
    while (word != "" && (i = index(line, word)) > 0) { out = out substr(line, 1, i - 1) rep; line = substr(line, i + length(word)) }
    return out line
  }
  # whole-word host replacement; "<host>.conf" style config file names are left alone
  function hrepl(line, word,   out, i, p, nx, rest) {
    out = ""
    while ((i = index(line, word)) > 0) {
      p = (i > 1) ? substr(line, i - 1, 1) : ""; nx = ch(line, i + length(word)); rest = tolower(substr(line, i + length(word)))
      if (p ~ /[A-Za-z0-9_-]/ || nx ~ /[A-Za-z0-9_-]/ || rest ~ /^\.(conf|cfg|ini|json|sh|txt|log|xml|service|info|so)([^A-Za-z0-9_]|$)/)
        out = out substr(line, 1, i + length(word) - 1)
      else
        out = out substr(line, 1, i - 1) "<host>"
      line = substr(line, i + length(word))
    }
    return out line
  }
  # IPv6: the whole token (compressed, full, IPv4-mapped); "/len" and "%zone" stay; link-local keeps "fe80::"
  function v6(line,   out, tok, p, nx, n, tmp, tail) {
    out = ""
    while (match(line, /[0-9A-Fa-f:.]*:[0-9A-Fa-f:.]*:[0-9A-Fa-f:.]*/)) {
      tok = substr(line, RSTART, RLENGTH); p = (RSTART > 1) ? substr(line, RSTART - 1, 1) : ""
      nx = ch(line, RSTART + RLENGTH); tail = ""
      while (tok ~ /\.$/) { tok = substr(tok, 1, length(tok) - 1); tail = tail "." }
      tmp = tok; n = gsub(/:/, ":", tmp)
      if (p !~ /[A-Za-z0-9_<]/ && nx !~ /[A-Za-z0-9_]/ && tok ~ /[0-9A-Fa-f]/ && tok != "::1" && tok != "::" \
          && (index(tok, "::") > 0 || n == 7 || (n == 6 && index(tok, ".") > 0)) && (tail == "" || nx !~ /[A-Za-z0-9]/)) {
        if (tolower(tok) ~ /^fe[89ab][0-9a-f]:/) out = out substr(line, 1, RSTART - 1) "fe80::" ipmap(tolower(tok)) tail
        else out = out substr(line, 1, RSTART - 1) ipmap(tolower(tok)) tail
      } else out = out substr(line, 1, RSTART + RLENGTH - 1)
      line = substr(line, RSTART + RLENGTH)
    }
    return out line
  }
  # IPv4: exactly 4 octets <= 255, nothing alphanumeric / "." / "-" / "_" glued on (a sentence-ending "." is fine)
  function v4(line,   out, tok, p, nx, n, k, ok, P, tail) {
    out = ""
    while (match(line, /[0-9][0-9.]*/)) {
      tok = substr(line, RSTART, RLENGTH); p = (RSTART > 1) ? substr(line, RSTART - 1, 1) : ""
      nx = ch(line, RSTART + RLENGTH); tail = ""
      if (tok ~ /\.$/) { tok = substr(tok, 1, length(tok) - 1); tail = "."; if (nx ~ /[A-Za-z0-9_]/) tok = tok "x" }
      n = split(tok, P, "."); ok = (n == 4 && p !~ /[A-Za-z_.-]/ && nx !~ /[A-Za-z_-]/)
      for (k = 1; ok && k <= 4; k++) if (P[k] !~ /^[0-9][0-9]?[0-9]?$/ || P[k] + 0 > 255) ok = 0
      if (ok) out = out substr(line, 1, RSTART - 1) ipmap(tok) tail
      else out = out substr(line, 1, RSTART + RLENGTH - 1)
      line = substr(line, RSTART + RLENGTH)
    }
    return out line
  }
  BEGIN {
    ESC = sprintf("%c", 27); BEL = sprintf("%c", 7)
    CTRL = "[" sprintf("%c", 1) "-" sprintf("%c", 8) sprintf("%c", 11) "-" sprintf("%c", 31) sprintf("%c", 127) "]"
    nk = split(tolower(keep), K, " "); for (i = 1; i <= nk; i++) KEEPW[K[i]] = 1
    split("localhost batocera knulli rocknix jelos unofficialos amberelec arkos darkos muos mustardos lakka recalbox retropie odroid minui onion spruce crossmix trimui garlicos emuelec 351elec retroarch", D, " ")
    for (i in D) KEEPW[D[i]] = 1
    nh = split(hn, H0, " "); n = 0
    for (i = 1; i <= nh; i++) if (length(H0[i]) >= 3 && !(tolower(H0[i]) in KEEPW) && !(H0[i] in SEEN)) { SEEN[H0[i]] = 1; H[++n] = H0[i] }
  }
  {
    line = $0
    gsub(ESC "\\[[0-9;?]*[ -/]*[@-~]", "", line); gsub(ESC "\\][^" BEL "]*" BEL, "", line)
    gsub(ESC "[()*+][0-9A-Za-z]", "", line); gsub(ESC "[78=>DEHMNOZc]", "", line); gsub(CTRL, "", line)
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
    line = v4(v6(out line))
    if (line !~ /^[ \t]*(model|compatible|firmware: id=|Hardware|Model)/)
      for (i = 1; i <= n; i++) line = hrepl(line, H[i])
    out = ""
    while (match(line, /\/home\/[A-Za-z0-9._-]+/)) {
      m = substr(line, RSTART + 6, RLENGTH - 6)
      out = out substr(line, 1, RSTART + 5) ((m ~ /^(root|ark|odroid|pi|muos|batocera|knulli|rocknix|user|nobody)$/) ? m : "<user>")
      line = substr(line, RSTART + RLENGTH)
    }
    line = out line
    if (usr != "" && usr !~ /^(root|ark|odroid|pi|muos|batocera|knulli|rocknix|user|nobody)$/) line = repl(line, usr, "<user>")
    print line
  }'
}
sec() { echo; echo "##### $1"; }
rd() { case "${1##*/}" in usb_host|usb_device|usb_null|hw_scan_debug) return 0;; esac; [ -r "$1" ] && tr -d '\0' < "$1" 2>/dev/null; }
# a NUL separated list (device-tree compatible) as "a, b"
rdl() { [ -r "$1" ] && tr '\0' '\n' < "$1" 2>/dev/null | awk 'NF { printf "%s%s", (n++ ? ", " : ""), $0 } END { print "" }'; }
# our cores: a marker string only our builds contain; "older build" = ours but not a hash of the current release
RELEASE_SHAS="252bc182ae53 978c2adf7286 b20345e536f4 0eccd2c1e2a1"
[ -n "$APPDIR" ] && for f in "$APPDIR"/cores/*/*/*.so; do [ -f "$f" ] && RELEASE_SHAS="$RELEASE_SHAS $(sha256sum "$f" 2>/dev/null | cut -c1-12)"; done
core_line() {
  sz="$(wc -c < "$1" 2>/dev/null | tr -d ' ')"; sh="$(sha256sum "$1" 2>/dev/null | cut -c1-12)"
  if [ ! -r "$1" ]; then v="unreadable"
  elif LC_ALL=C grep -q -F -e "Start Link Connection" -e "retro_pixeltether_status" -e "PixelTether" "$1" 2>/dev/null; then
    case " $RELEASE_SHAS " in *" $sh "*) v="yes";; *) v="yes (older build)";; esac
  else v="no"; fi
  echo "  $(basename "$1") size=$sz sha256=$sh pixeltether=$v"
}
{
  echo "PixelTether diagnostics $(date '+%Y-%m-%d %H:%M:%S')  (shell fallback: $REASON)"
  sec "device"
  echo "model: $(rdl /proc/device-tree/model)"; echo "compatible: $(rdl /proc/device-tree/compatible)"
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
  command -v iw >/dev/null 2>&1 && { t iw list 2>/dev/null | grep -q "valid interface combinations" && echo "AP+STA combinations block: present" || echo "AP+STA combinations block: absent (single interface)"; }
  echo "-- iw dev"; command -v iw >/dev/null 2>&1 && t iw dev 2>&1 | grep -vE '^[[:space:]]*(txpower|ssid)\b' | head -60
  echo "-- iw reg get"; command -v iw >/dev/null 2>&1 && t iw reg get 2>&1 | head -30
  echo "-- rfkill"; for r in /sys/class/rfkill/*; do [ -e "$r/name" ] && echo "$(basename $r) name=$(rd $r/name) type=$(rd $r/type) soft=$(rd $r/soft) hard=$(rd $r/hard)"; done
  echo "-- dmesg (wifi / firmware, last 30)"; dmesg 2>/dev/null | grep -iE 'firmware|wlan|cfg80211|8188|8189|8723|8733|8821|rtw|rtl|brcm|aic|ssv|xradio|mt76|ath' | tail -30
  echo "-- network stacks"
  for s in connmand NetworkManager iwd wpa_supplicant hostapd dnsmasq udhcpc dhcpcd; do
    p="$(command -v $s 2>/dev/null)"; r=False; pidof "$s" >/dev/null 2>&1 && r=True
    v=-; case "$s" in wpa_supplicant|hostapd) [ -n "$p" ] && v="$(TERM=dumb t $p -v 2>&1 </dev/null | grep -m1 . )";; udhcpc) ;; *) [ -n "$p" ] && v="$(TERM=dumb t $p --version 2>&1 </dev/null | grep -m1 .)";; esac
    echo "$s path=${p:--} running=$r version=$v"; done
  WD="$(ls -d /var/run/wpa_supplicant /run/wpa_supplicant 2>/dev/null | while read d; do [ -n "$(ls "$d" 2>/dev/null)" ] && echo "$d [$(ls $d | tr '\n' ' ')]"; done)"
  echo "wpa_supplicant ctrl dirs: ${WD:--}"
  pidof wpa_supplicant >/dev/null 2>&1 && { [ -n "$WD" ] && echo "wpa_ctrl: socket" || echo "wpa_ctrl: dbus-only (no ctrl_interface dir; the network manager talks to it over D-Bus)"; }
  sec "usb"
  echo "udc: $(ls /sys/class/udc 2>/dev/null | tr '\n' ' ')"
  for r in /sys/class/usb_role/*; do [ -e "$r/role" ] && echo "usb_role $r = $(rd $r/role)"; done
  mount | grep -E "configfs|functionfs"; ls /sys/kernel/config/usb_gadget 2>&1
  for f in /sys/devices/platform/*/*/otg_mode /sys/devices/platform/*/otg_mode /sys/devices/platform/*/musb-hdrc*/mode /sys/kernel/debug/usb/*/mode; do [ -e "$f" ] && echo "$f = $(rd "$f")"; done
  echo "== sunxi usbc0 (role control discovery; usb_host/usb_device/usb_null are never read: reading switches the role) =="
  for d in /sys/devices/platform/soc*/usbc0 /sys/devices/platform/soc*/*/usbc0 /sys/bus/platform/devices/*usbc0*; do [ -e "$d" ] && { echo "$d:"; ls -la "$d/" 2>&1; for f in otg_role; do [ -f "$d/$f" ] && echo "  $f = $(rd "$d/$f")"; done; }; done
  echo "== platform devices (usb) =="; ls /sys/bus/platform/devices/ 2>/dev/null | grep -i usb
  echo "== drivevbus regulator consumers (read-only) =="
  for r in /sys/class/regulator/*; do case "$(rd $r/name)" in *drivevbus*) echo "$(rd $r/name) ($(basename $r)) state=$(rd $r/state) num_users=$(rd $r/num_users)"; ls -la "$r/" 2>&1 | grep -- "->";; esac; done
  echo "== extcon =="; for e in /sys/class/extcon/*; do [ -e "$e" ] && echo "$(basename $e) $(rd $e/name): $(rd $e/state | tr '\n' ' ')"; done
  echo "== typec =="; ls /sys/class/typec 2>&1
  # BusyBox ip has no -br: the kernel's own files, then the plain `ip addr` lines that matter
  echo "== net links =="
  for n in /sys/class/net/*; do [ -e "$n" ] && echo "$(basename $n) state=$(rd $n/operstate) mac=$(rd $n/address) driver=$(basename "$(readlink -f $n/device/driver 2>/dev/null)" 2>/dev/null)"; done
  ip addr show 2>/dev/null | grep -E '^[0-9]+:|inet6? '
  echo "== lsusb-like =="
  for d in /sys/bus/usb/devices/*; do [ -e "$d/idVendor" ] && echo "$(basename $d) $(rd $d/idVendor):$(rd $d/idProduct) class=$(rd $d/bDeviceClass) product=$(rd $d/product) drivers=$(for i in $d/$(basename $d):*; do [ -e "$i/driver" ] && basename "$(readlink -f $i/driver)"; done | sort -u | tr '\n' ',')"; done
  echo "== dmesg (usb, last 40) =="; dmesg 2>/dev/null | grep -iE "dwc|udc|gadget|otg|usb_role|configfs|musb|sunxi" | tail -40
  sec "kernel"
  if [ -r /proc/config.gz ]; then
    zcat /proc/config.gz | grep -E '^(# )?CONFIG_((NET|WIRELESS|CFG80211|CFG80211_WEXT|NL80211_TESTMODE|MAC80211|TUN|BRIDGE|VETH|PACKET|UNIX|NETFILTER|NF_TABLES|USB_USBNET|USB_GADGET|USB_LIBCOMPOSITE|USB_ROLE_SWITCH|USB_OTG|USB_ETH|USB_ETH_RNDIS|USB_ETH_EEM)[= ]|(USB_NET_|USB_CONFIGFS|USB_F_|USB_FUNCTIONFS|USB_DWC2|USB_DWC3|USB_MUSB|USB_SUNXI|USB_OTG_))' \
      | grep -vE 'CONFIG_(NET_VENDOR_|NETFILTER_XT_|IP_NF_|IP6_NF_)|DEBUG' | head -400
  else echo "/proc/config.gz not readable"; fi
  echo "modules loaded: $(awk '{print $1}' /proc/modules 2>/dev/null | sort | tr '\n' ' ')"
  sec "software"
  command -v python3 >/dev/null 2>&1 && echo "python: $(python3 -V 2>&1)" || echo "python: missing"
  echo "SDL2: $(ls /usr/lib/libSDL2-2.0.so* /usr/lib/*/libSDL2-2.0.so* /usr/lib64/libSDL2-2.0.so* 2>/dev/null | xargs -n1 basename 2>/dev/null | sort -u | tr '\n' ' ')"
  for p in /roms/ports/PortMaster /mnt/mmc/MUOS/PortMaster /storage/roms/ports/PortMaster /userdata/roms/ports/PortMaster /opt/system/Tools/PortMaster /roms2/ports/PortMaster; do
    [ -d "$p" ] && echo "PortMaster: $p version=$(rd $p/version)"; done
  for r in retroarch /usr/bin/retroarch /opt/muos/bin/retroarch /usr/local/bin/retroarch /opt/retroarch/bin/retroarch; do command -v "$r" >/dev/null 2>&1 && { echo "retroarch: $(command -v $r)"; TERM=dumb t "$r" --version 2>&1 </dev/null | head -3 | sed 's/^/  /'; break; }; done
  if [ -d /run/pixeltether-ovl ] || grep -q " /run/pixeltether-ovl " /proc/self/mountinfo 2>/dev/null; then
    ON="$(grep -F "upperdir=/run/pixeltether-ovl/upper/" /proc/self/mountinfo 2>/dev/null | awk '{print $5}' | tr '\n' ' ')"
    HOOK=no; grep -qF "# >>> PixelTether cores overlay >>>" /userdata/system/custom.sh 2>/dev/null && HOOK=yes
    echo "cores overlay: OURS (tmpfs /run/pixeltether-ovl, mounted on ${ON:-nothing (tmpfs only)}): NOT persistent, gone after a reboot; boot hook in /userdata/system/custom.sh: $HOOK"
  fi
  CDIRS="/usr/lib/libretro /opt/muos/share/core /home/ark/.config/retroarch/cores /tmp/cores /opt/retroarch/cores /root/.config/retroarch/cores /usr/share/libretro/cores /storage/.config/retroarch/cores /userdata/system/cores /userdata/system/pixeltether/cores"
  [ -n "$HOME" ] && CDIRS="$CDIRS $HOME/.config/retroarch/cores"
  for c in /home/ark/.config/retroarch/retroarch.cfg /root/.config/retroarch/retroarch.cfg /storage/.config/retroarch/retroarch.cfg /userdata/system/configs/retroarch/retroarchcustom.cfg /opt/muos/share/info/config/retroarch.cfg /run/muos/storage/info/config/retroarch.cfg "$HOME/.config/retroarch/retroarch.cfg"; do
    [ -f "$c" ] || continue
    ld="$(grep -E '^[[:space:]]*libretro_directory[[:space:]]*=' "$c" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"' | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
    case "$ld" in ""|default|:*) continue;; "~"*) ld="${c%%/.config/*}${ld#\~}";; esac
    echo "RetroArch $c libretro_directory = $ld"; CDIRS="$CDIRS $ld"
  done
  SEENC=" "
  for d in $CDIRS; do
    [ -d "$d" ] || continue; rp="$(readlink -f "$d" 2>/dev/null || echo "$d")"
    case "$SEENC" in *" $rp "*) continue;; esac; SEENC="$SEENC$rp "
    tag=""; [ "$d" = "/usr/lib/libretro" ] && grep -qF "upperdir=/run/pixeltether-ovl/upper/lib" /proc/self/mountinfo 2>/dev/null && tag=" [our tmpfs overlay, non-persistent]"
    echo "cores dir $d$tag:"
    for f in "$d"/gpsp*_libretro.so "$d"/gambatte*_libretro.so; do [ -f "$f" ] && core_line "$f"; done; done
  if [ -n "$APPDIR" ]; then
    for b in "$APPDIR"/conf/backups/*.bak "$APPDIR"/core-backups/*.so; do [ -f "$b" ] && { [ -z "$BK" ] && { echo "installer core backups:"; BK=1; }; core_line "$b"; }; done
  fi
  sec "privileges"
  echo "euid: $(id -u)"; command -v sudo >/dev/null 2>&1 && { t sudo -n true 2>/dev/null </dev/null && echo "sudo -n: True" || echo "sudo -n: False"; } || echo "sudo: missing"
  echo "PT_ESUDO: ${PT_ESUDO:-unset}" | cut -d' ' -f1-3
  for d in "$APPDIR" "$DEST"; do [ -n "$d" ] && { [ -w "$d" ] && echo "writable $d: True" || echo "writable $d: False"; }; done
  sec "pixeltether"
  if [ -n "$APPDIR" ]; then
    echo "app folder: $APPDIR"
    V="$(grep -m1 -oE 'APP_VERSION *= *"[^"]*"' "$APPDIR/backend/contract.py" 2>/dev/null | cut -d'"' -f2)"
    for vf in "$APPDIR/VERSION" "$APPDIR/version" "$APPDIR/version.txt"; do [ -z "$V" ] && [ -f "$vf" ] && V="$(head -1 "$vf")"; done
    echo "app version: ${V:--}"
    echo "sysreport.py: $([ -f "$APPDIR/backend/sysreport.py" ] && echo present || echo missing)"
    [ -f "$APPDIR/conf/settings.json" ] && echo "settings: $(tr ',' '\n' < "$APPDIR/conf/settings.json" | grep -viE 'key|pass|secret|token|psk' | tr '\n' ',' | cut -c1-1500)"
  else
    echo "app folder: not found"
  fi
  SEENL=" "
  for l in "$APPDIR/backend.log" "$APPDIR/pixeltether.log" "$APPDIR/log.txt" "$APPDIR/logs/backend.log" "$APPDIR/logs/pixeltether.log" "$APPDIR/logs/log.txt" "$APPDIR/conf/backend.log" \
           /tmp/pixeltether/broker.log /tmp/pixeltether/backend.log /tmp/pixeltether/pixeltether.log /tmp/pixeltether/log.txt; do
    [ -f "$l" ] || continue; rp="$(readlink -f "$l" 2>/dev/null || echo "$l")"
    case "$SEENL" in *" $rp "*) continue;; esac; SEENL="$SEENL$rp "
    echo "-- $l (last 50)"; tail -50 "$l"
  done
  [ "$SEENL" = " " ] && echo "-- logs: none found"
} 2>&1 | redact > "$OUT.tmp"
{ echo "$HEADER"; cat "$OUT.tmp"; } > "$OUT"; rm -f "$OUT.tmp"
sync
echo "Saved: $OUT"
sleep 2
