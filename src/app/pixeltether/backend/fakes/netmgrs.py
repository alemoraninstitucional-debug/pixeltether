"""Fake NetworkManager / ConnMan / iwd command line tools (simulation only, no radio involved).

Each script logs its argv to $FAKE_LOG and keeps its state in a directory given by an environment
variable, so tests can inspect what the backend asked for and what is left after a restore.
"""

NMCLI_SCRIPT = r"""#!/bin/bash
# fake nmcli (NetworkManager): state in $FAKE_NM (cons = "name iface cidr mode psk", active = tab list)
echo "nmcli $*" >> "$FAKE_LOG"
d="$FAKE_NM"; mkdir -p "$d"
[ "$1" = "-w" ] && shift 2
wlan_state() {
  if [ -f "$d/unmanaged_wlan0" ]; then echo unmanaged
  elif [ -f "$d/radio_off" ] || [ -f "$FAKE_RFKILL" ] || { [ -n "$FAKE_RFKILL_HARD" ] && [ -f "$FAKE_RFKILL_HARD" ]; }; then echo unavailable
  elif [ -f "$d/active" ]; then echo connected
  else echo disconnected
  fi
}
case "$*" in
  "-t -f RUNNING general") [ -f "$d/stopped" ] && echo "not running" || echo running; exit 0;;
  "-t -f DEVICE,TYPE,STATE device") printf 'wlan0:wifi:%s\nlo:loopback:unmanaged\n' "$(wlan_state)"; exit 0;;
  "-t -f DEVICE,STATE dev") printf 'wlan0:%s\nlo:unmanaged\n' "$(wlan_state)"; exit 0;;
  "radio wifi") [ -f "$d/radio_off" ] && echo disabled || echo enabled; exit 0;;
  "radio all")
    w=$([ -f "$d/radio_off" ] && echo disabled || echo enabled)
    printf 'WIFI-HW  WIFI      WWAN-HW  WWAN\nenabled  %-8s  enabled  enabled\n' "$w"; exit 0;;
  "radio wifi on")
    if [ -f "$d/stuck" ]; then echo "Error: failed to enable Wi-Fi radio."; exit 1; fi
    rm -f "$d/radio_off"; exit 0;;
  "radio wifi off")
    : > "$d/radio_off"
    [ -n "$FAKE_NM_RADIO_BLOCKS_RFKILL" ] && : > "$FAKE_RFKILL"
    exit 0;;
  "device set "*|"dev set "*)
    iface="$3"; mode="$5"
    if [ "$mode" = "no" ]; then : > "$d/unmanaged_$iface"
    elif [ "$mode" = "yes" ]; then
      if [ -f "$d/stuck" ]; then echo "Error: device $iface stuck unmanaged."; exit 1; fi
      rm -f "$d/unmanaged_$iface"
    fi
    exit 0;;
  "device disconnect "*) echo "$3" >> "$d/dev_disconnected"; rm -f "$d/active"; exit 0;;
  "-t -f UUID,TYPE,DEVICE connection show --active") [ -f "$d/active" ] && cat "$d/active"; exit 0;;
  "device wifi rescan "*) echo "$*" >> "$d/rescans"; exit 0;;
  "-t -f SSID device wifi list "*) cat "$d/ssids" 2>/dev/null; exit 0;;
  "-t -f SSID,BSSID,SIGNAL device wifi list "*) [ -f "$d/ssids" ] && grep -v '^$' "$d/ssids" | sed 's/$/:AA\\:BB\\:CC\\:DD\\:EE\\:01:80/'; exit 0;;
  "-t -f SSID,FREQ device wifi list "*) [ -f "$d/ssids" ] && sed "s/\$/:${FAKE_NM_FREQ:-2437} MHz/" "$d/ssids"; exit 0;;
  "connection delete "*)
    n="$3"
    if grep -q "^$n " "$d/cons" 2>/dev/null; then
      grep -v "^$n " "$d/cons" > "$d/cons.new"; mv "$d/cons.new" "$d/cons"; echo "Connection '$n' deleted."; exit 0
    fi
    echo "Error: unknown connection '$n'."; exit 10;;
  "connection add "*)
    shift 2; iface=""; name=""; cidr=""; mode="sta"; psk=""
    while [ $# -gt 0 ]; do
      case "$1" in ifname) iface="$2";; con-name) name="$2";; ipv4.addresses) cidr="$2";;
        802-11-wireless.mode) mode="$2";; 802-11-wireless-security.psk) psk="$2";; esac
      shift
    done
    echo "$name $iface $cidr $mode $psk" >> "$d/cons"; echo "Connection '$name' added."; exit 0;;
  "connection up uuid "*) echo "$4:802-11-wireless:wlan0" > "$d/active"; exit 0;;
  "connection up "*)
    if [ -n "$FAKE_NM_UP_RC" ] && [ "$FAKE_NM_UP_RC" != 0 ]; then echo "Error: Connection activation failed."; exit "$FAKE_NM_UP_RC"; fi
    line=$(grep "^$3 " "$d/cons") || { echo "Error: unknown connection"; exit 10; }
    set -- $line
    echo "$2 $3" >> "$FAKE_IP_STATE"
    [ "$4" = ap ] && [ -z "$FAKE_NO_AP" ] && echo "$2 $1 -" >> "$FAKE_AP"
    echo "ffffffff-0000-4000-8000-000000000001:802-11-wireless:$2" > "$d/active"
    exit 0;;
  "connection down "*)
    line=$(grep "^$3 " "$d/cons") || { echo "Error: unknown connection"; exit 10; }
    set -- $line
    grep -vx "$2 $3" "$FAKE_IP_STATE" > "$FAKE_IP_STATE.new" 2>/dev/null; mv "$FAKE_IP_STATE.new" "$FAKE_IP_STATE"
    grep -v " $1 -$" "$FAKE_AP" > "$FAKE_AP.new" 2>/dev/null; mv "$FAKE_AP.new" "$FAKE_AP" 2>/dev/null
    rm -f "$d/active"; exit 0;;
esac
exit 0
"""

CONNMANCTL_SCRIPT = r"""#!/bin/bash
# fake connmanctl: $FAKE_CM/services (visible services), $FAKE_CM/inrange (SSIDs a provisioned file can
# see), tether, connected, disconnected
echo "connmanctl $*" >> "$FAKE_LOG"
d="$FAKE_CM"; mkdir -p "$d"
hex() { printf %s "$1" | od -An -tx1 | tr -d ' \n'; }
case "$1" in
  technologies)
    pw=True; [ -f "$d/off" ] && pw=False
    th=False; [ -f "$d/tether" ] && th=True
    printf '/net/connman/technology/wifi\n  Name = WiFi\n  Type = wifi\n  Powered = %s\n  Connected = False\n  Tethering = %s\n' "$pw" "$th"; exit 0;;
  enable) if [ -f "$d/off" ]; then rm -f "$d/off"; exit 0; fi; echo "Error wifi: Already enabled"; exit 1;;
  disable) if [ -f "$d/off" ]; then echo "Error wifi: Already disabled"; exit 1; fi; : > "$d/off"; rm -f "$d/tether"; exit 0;;
  scan) echo "Scan completed for wifi"; exit 0;;
  services)
    cat "$d/services" 2>/dev/null
    for f in "$CONNMAN_DIR"/pixeltether-*.config; do
      [ -f "$f" ] || continue
      n=$(sed -n 's/^Name = //p' "$f")
      grep -qx "$n" "$d/inrange" 2>/dev/null && printf '    %-20s wifi_001122334455_%s_managed_psk\n' "$n" "$(hex "$n")"
    done
    exit 0;;
  tether)
    if [ "$3" = on ]; then
      # real connmanctl exits 0 even when the driver cannot do it: the ERROR TEXT is the only signal
      [ -n "$FAKE_CM_TETHER_ERR" ] && { echo "Error enabling wifi tethering: Not supported"; exit 0; }
      [ -n "$FAKE_CM_TETHER_LIE" ] && exit 0          # claims success silently, no access point appears
      echo "$4 $5" > "$d/tether"; mkdir -p "$FAKE_SYSFS/tether"; exit 0
    fi
    if [ -f "$d/tether" ]; then rm -f "$d/tether"; rmdir "$FAKE_SYSFS/tether" 2>/dev/null; exit 0; fi
    echo "Error: not tethering"; exit 1;;
  connect)
    echo "$2" >> "$d/connected"
    cidr=""
    for f in "$CONNMAN_DIR"/pixeltether-*.config; do
      [ -f "$f" ] || continue
      n=$(sed -n 's/^Name = //p' "$f")
      if [ "wifi_001122334455_$(hex "$n")_managed_psk" = "$2" ]; then
        ip=$(sed -n 's/^IPv4 = \([0-9.]*\)\/.*/\1/p' "$f")
        [ -n "$ip" ] && cidr="$ip/24"
        break
      fi
    done
    if [ -z "$cidr" ]; then
      case "$2" in *_001122334455_*) cidr="192.168.77.2/24";; esac
    fi
    if [ -n "$cidr" ]; then
      echo "$2 $cidr" >> "$d/ips"
      echo "wlan0 $cidr" >> "$FAKE_IP_STATE"
    fi
    echo "Connected $2"; exit 0;;
  disconnect)
    echo "$2" >> "$d/disconnected"
    cidr=""
    if [ -f "$d/ips" ]; then
      while read -r svc c; do
        [ "$svc" = "$2" ] && cidr="$c"
      done < "$d/ips"
    fi
    if [ -n "$cidr" ]; then
      grep -vx "wlan0 $cidr" "$FAKE_IP_STATE" > "$FAKE_IP_STATE.new" 2>/dev/null; mv "$FAKE_IP_STATE.new" "$FAKE_IP_STATE"
      grep -v "^$2 " "$d/ips" > "$d/ips.new" 2>/dev/null; mv "$d/ips.new" "$d/ips"
    else
      grep -vx "wlan0 192.168.77.2/24" "$FAKE_IP_STATE" > "$FAKE_IP_STATE.new" 2>/dev/null; mv "$FAKE_IP_STATE.new" "$FAKE_IP_STATE"
    fi
    exit 0;;
esac
exit 0
"""

IWCTL_SCRIPT = r"""#!/bin/bash
# fake iwctl (iwd): state in $FAKE_IWD: mode, ap ("ssid psk"), known, cur (connected network), nets
echo "iwctl $*" >> "$FAKE_LOG"
d="$FAKE_IWD"; mkdir -p "$d"
pass=""
if [ "$1" = "--passphrase" ]; then pass="$2"; shift 2; fi
case "$1" in
  device)
    if [ "$2" = list ]; then
      printf '\033[1;90m                         Devices\033[0m\n----------------------------------------\n'
      printf '  Name   Address            Powered   Adapter   Mode\n----------------------------------------\n'
      printf '  \033[0;37mwlan0\033[0m  aa:bb:cc:dd:ee:ff  on        phy0      %s\n' "$(cat "$d/mode" 2>/dev/null || echo station)"
      exit 0
    fi
    [ "$3" = set-property ] && { echo "$5" > "$d/mode"; exit 0; };;
  ap)
    [ "$3" = start ] && { echo "$4 $5" > "$d/ap"; [ -z "$FAKE_NO_AP" ] && echo "$2 $4 -" >> "$FAKE_AP"; exit 0; }
    [ "$3" = stop ] && { rm -f "$d/ap"; grep -v "^$2 " "$FAKE_AP" > "$FAKE_AP.new" 2>/dev/null; mv "$FAKE_AP.new" "$FAKE_AP" 2>/dev/null; exit 0; };;
  station)
    case "$3" in
      show) [ -f "$d/cur" ] && printf '  Connected network      %s\n' "$(cat "$d/cur")"; exit 0;;
      get-networks)
        printf '\033[1;90m              Available networks\033[0m\n  Network name   Security   Signal\n'
        while read -r n; do printf '    \033[0m%-16s psk        ****\n' "$n"; done < "$d/nets" 2>/dev/null; exit 0;;
      connect)
        if [ -n "$pass" ]; then echo "$4 $pass" >> "$d/known"; fi
        echo "$4" > "$d/cur"; exit 0;;
      disconnect) rm -f "$d/cur"; exit 0;;
    esac;;
  known-networks)
    [ "$3" = forget ] && { grep -v "^$2 " "$d/known" > "$d/known.new" 2>/dev/null; mv "$d/known.new" "$d/known"; exit 0; };;
esac
exit 0
"""

SYSTEMCTL_SCRIPT = r"""#!/bin/bash
# fake systemctl: clears NetworkManager stuck latch on `restart NetworkManager`
echo "systemctl $*" >> "$FAKE_LOG"
d="$FAKE_NM"; mkdir -p "$d"
if [ "$1" = "restart" ] && [ "$2" = "NetworkManager" ]; then
  rm -f "$d/stuck" "$d/stopped"
  exit 0
fi
exit 0
"""

SCRIPTS = {"nmcli": NMCLI_SCRIPT, "connmanctl": CONNMANCTL_SCRIPT, "iwctl": IWCTL_SCRIPT,
           "systemctl": SYSTEMCTL_SCRIPT}
