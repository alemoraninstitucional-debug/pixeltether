"""Wi-Fi tool outputs of real consoles (test fixtures only, never packaged).

miyoo_flip_knulli: Miyoo Flip, Knulli (Batocera 42), kernel 5.10.209, Realtek rtl8733bu on the internal USB
port (0bda:b733). Facts from the field report: `iw list` lists AP, P2P-GO and P2P-client but has NO "valid
interface combinations" block (single interface: no AP next to the station); `iw reg get` is the world domain
"country 00" (every 5 GHz rule PASSIVE-SCAN = no-IR); connmand runs, wpa_supplicant runs WITHOUT a
ctrl_interface dir (D-Bus only); hostapd v2.11 and dnsmasq 2.90 are installed and not running.
The `iw list` layout follows the Realtek vendor driver's cfg80211 output with those facts; the `iw reg get` text
is the kernel's world domain as `iw` prints it.
"""

KNULLI_FLIP_IW_LIST = """Wiphy phy0
\tmax # scan SSIDs: 9
\tmax scan IEs length: 2304 bytes
\tmax # sched scan SSIDs: 0
\tmax # match sets: 0
\tRetry short limit: 7
\tRetry long limit: 4
\tCoverage class: 0 (up to 0m)
\tSupported Ciphers:
\t\t* WEP40 (00-0f-ac:1)
\t\t* WEP104 (00-0f-ac:5)
\t\t* TKIP (00-0f-ac:2)
\t\t* CCMP-128 (00-0f-ac:4)
\t\t* 00-0f-ac:10
\t\t* GCMP-128 (00-0f-ac:8)
\t\t* 00-0f-ac:9
\t\t* CMAC (00-0f-ac:6)
\t\t* 00-0f-ac:13
\tAvailable Antennas: TX 0 RX 0
\tSupported interface modes:
\t\t * IBSS
\t\t * managed
\t\t * AP
\t\t * monitor
\t\t * P2P-client
\t\t * P2P-GO
\tBand 1:
\t\tCapabilities: 0x1862
\t\t\tHT20/HT40
\t\t\tStatic SM Power Save
\t\t\tRX HT20 SGI
\t\t\tRX HT40 SGI
\t\t\tNo RX STBC
\t\t\tMax AMSDU length: 7935 bytes
\t\t\tNo DSSS/CCK HT40
\t\tMaximum RX AMPDU length 65535 bytes (exponent: 0x003)
\t\tMinimum RX AMPDU time spacing: 16 usec (0x07)
\t\tHT TX/RX MCS rate indexes supported: 0-7
\t\tBitrates (non-HT):
\t\t\t* 1.0 Mbps
\t\t\t* 2.0 Mbps
\t\t\t* 5.5 Mbps
\t\t\t* 11.0 Mbps
\t\t\t* 6.0 Mbps
\t\t\t* 9.0 Mbps
\t\t\t* 12.0 Mbps
\t\t\t* 18.0 Mbps
\t\t\t* 24.0 Mbps
\t\t\t* 36.0 Mbps
\t\t\t* 48.0 Mbps
\t\t\t* 54.0 Mbps
\t\tFrequencies:
\t\t\t* 2412 MHz [1] (20.0 dBm)
\t\t\t* 2417 MHz [2] (20.0 dBm)
\t\t\t* 2422 MHz [3] (20.0 dBm)
\t\t\t* 2427 MHz [4] (20.0 dBm)
\t\t\t* 2432 MHz [5] (20.0 dBm)
\t\t\t* 2437 MHz [6] (20.0 dBm)
\t\t\t* 2442 MHz [7] (20.0 dBm)
\t\t\t* 2447 MHz [8] (20.0 dBm)
\t\t\t* 2452 MHz [9] (20.0 dBm)
\t\t\t* 2457 MHz [10] (20.0 dBm)
\t\t\t* 2462 MHz [11] (20.0 dBm)
\t\t\t* 2467 MHz [12] (20.0 dBm) (no IR)
\t\t\t* 2472 MHz [13] (20.0 dBm) (no IR)
\t\t\t* 2484 MHz [14] (disabled)
\tBand 2:
\t\tCapabilities: 0x1862
\t\t\tHT20/HT40
\t\t\tStatic SM Power Save
\t\t\tRX HT20 SGI
\t\t\tRX HT40 SGI
\t\t\tNo RX STBC
\t\t\tMax AMSDU length: 7935 bytes
\t\t\tNo DSSS/CCK HT40
\t\tMaximum RX AMPDU length 65535 bytes (exponent: 0x003)
\t\tMinimum RX AMPDU time spacing: 16 usec (0x07)
\t\tHT TX/RX MCS rate indexes supported: 0-7
\t\tVHT Capabilities (0x03c00122):
\t\t\tMax MPDU length: 11454
\t\t\tSupported Channel Width: neither 160 nor 80+80
\t\t\tshort GI (80 MHz)
\t\tBitrates (non-HT):
\t\t\t* 6.0 Mbps
\t\t\t* 9.0 Mbps
\t\t\t* 12.0 Mbps
\t\t\t* 18.0 Mbps
\t\t\t* 24.0 Mbps
\t\t\t* 36.0 Mbps
\t\t\t* 48.0 Mbps
\t\t\t* 54.0 Mbps
\t\tFrequencies:
\t\t\t* 5180 MHz [36] (20.0 dBm) (no IR)
\t\t\t* 5200 MHz [40] (20.0 dBm) (no IR)
\t\t\t* 5220 MHz [44] (20.0 dBm) (no IR)
\t\t\t* 5240 MHz [48] (20.0 dBm) (no IR)
\t\t\t* 5260 MHz [52] (20.0 dBm) (no IR, radar detection)
\t\t\t* 5280 MHz [56] (20.0 dBm) (no IR, radar detection)
\t\t\t* 5300 MHz [60] (20.0 dBm) (no IR, radar detection)
\t\t\t* 5320 MHz [64] (20.0 dBm) (no IR, radar detection)
\t\t\t* 5500 MHz [100] (20.0 dBm) (no IR, radar detection)
\t\t\t* 5745 MHz [149] (20.0 dBm) (no IR)
\t\t\t* 5765 MHz [153] (20.0 dBm) (no IR)
\t\t\t* 5785 MHz [157] (20.0 dBm) (no IR)
\t\t\t* 5805 MHz [161] (20.0 dBm) (no IR)
\t\t\t* 5825 MHz [165] (20.0 dBm) (no IR)
\tSupported commands:
\t\t * new_interface
\t\t * set_interface
\t\t * new_key
\t\t * start_ap
\t\t * new_station
\t\t * set_bss
\t\t * join_ibss
\t\t * set_pmksa
\t\t * del_pmksa
\t\t * flush_pmksa
\t\t * remain_on_channel
\t\t * frame
\t\t * set_wiphy_netns
\t\t * set_channel
\t\t * connect
\t\t * disconnect
\tsoftware interface modes (can always be added):
\t\t * monitor
\tDevice supports roaming.
\tSupported extended features:
\t\t* [ 4WAY_HANDSHAKE_STA_PSK ]: 4-way handshake with PSK in station mode
"""

KNULLI_FLIP_IW_REG = """global
country 00: DFS-UNSET
\t(2402 - 2472 @ 40), (6, 20), (N/A)
\t(2457 - 2482 @ 20), (6, 20), (N/A), AUTO-BW, PASSIVE-SCAN
\t(2474 - 2494 @ 20), (6, 20), (N/A), NO-OFDM, PASSIVE-SCAN
\t(5170 - 5250 @ 80), (6, 20), (N/A), AUTO-BW, PASSIVE-SCAN
\t(5250 - 5330 @ 80), (6, 20), (0 ms), DFS, AUTO-BW, PASSIVE-SCAN
\t(5490 - 5730 @ 160), (6, 20), (0 ms), DFS, PASSIVE-SCAN
\t(5735 - 5835 @ 80), (6, 20), (N/A), PASSIVE-SCAN
\t(57240 - 63720 @ 2160), (N/A, 0), (N/A)

phy#0
country 00: DFS-UNSET
\t(2402 - 2472 @ 40), (6, 20), (N/A)
\t(5170 - 5250 @ 80), (6, 20), (N/A), AUTO-BW, PASSIVE-SCAN
"""

# a driver that CAN run an AP next to the station (brcmfmac-like), for the positive case
COMBO_IW_LIST = """Wiphy phy1
\tSupported interface modes:
\t\t * IBSS
\t\t * managed
\t\t * AP
\t\t * P2P-client
\t\t * P2P-GO
\tvalid interface combinations:
\t\t * #{ managed } <= 1, #{ P2P-device } <= 1, #{ P2P-client, P2P-GO } <= 1,
\t\t   total <= 3, #channels <= 2
\t\t * #{ managed } <= 1, #{ AP } <= 1, #{ P2P-device } <= 1,
\t\t   total <= 3, #channels <= 1
\t\tFrequencies:
\t\t\t* 5180 MHz [36] (20.0 dBm)
"""

DE_IW_REG = """global
country DE: DFS-ETSI
\t(2400 - 2483 @ 40), (N/A, 20), (N/A)
\t(5150 - 5250 @ 80), (N/A, 23), (N/A), NO-OUTDOOR, AUTO-BW
"""

US_IW_REG = """global
country US: DFS-FCC
\t(2400 - 2472 @ 40), (N/A, 30), (N/A)
\t(5150 - 5250 @ 80), (N/A, 23), (N/A), AUTO-BW
"""

# `connmanctl technologies` / process list facts of the same console
KNULLI_FLIP_PROCS = ("connmand", "wpa_supplicant")          # wpa_supplicant -u (D-Bus), no -C / ctrl_interface
KNULLI_FLIP_INSTALLED = {"hostapd": "hostapd v2.11", "dnsmasq": "Dnsmasq version 2.90"}


# rg35xxh_muos_wifi: Anbernic RG35XX-H, muOS 2606 (H700). Realtek rtl8821cs over SDIO exposing TWO wiphys:
# phy0/wlan0 (IBSS, managed, AP) and phy1/wlan1 (IBSS, managed, AP, P2P-client, P2P-GO), both managed and down;
# no "valid interface combinations" block; country 00. wpa_supplicant v2.10 present but not running (ctrl dirs
# empty); hostapd and dnsmasq ABSENT; udhcpc and dhcpcd present; no connman / NetworkManager / iwd.
# Facts from the field report; the text layout follows `iw` output.
def _wiphy(name, modes):
    return ("Wiphy %s\n\tmax # scan SSIDs: 9\n\tSupported interface modes:\n" % name
            + "".join("\t\t * %s\n" % m for m in modes)
            + "\tBand 1:\n\t\tFrequencies:\n\t\t\t* 2412 MHz [1] (20.0 dBm)\n\t\t\t* 2437 MHz [6] (20.0 dBm)\n"
              "\t\t\t* 2467 MHz [12] (20.0 dBm) (no IR)\n"
              "\tBand 2:\n\t\tFrequencies:\n\t\t\t* 5180 MHz [36] (20.0 dBm) (no IR)\n"
              "\tSupported commands:\n\t\t * new_interface\n\t\t * set_interface\n\t\t * start_ap\n"
              "\tsoftware interface modes (can always be added):\n\t\t * monitor\n")


RG35XXH_MUOS_IW_LIST = (_wiphy("phy0", ("IBSS", "managed", "AP"))
                        + _wiphy("phy1", ("IBSS", "managed", "AP", "P2P-client", "P2P-GO")))
RG35XXH_MUOS_IW_DEV = ("phy#1\n\tInterface wlan1\n\t\tifindex 4\n\t\twdev 0x100000001\n\t\ttype managed\n"
                       "phy#0\n\tInterface wlan0\n\t\tifindex 3\n\t\twdev 0x1\n\t\ttype managed\n")
RG35XXH_MUOS_IW_REG = KNULLI_FLIP_IW_REG
RG35XXH_MUOS_INSTALLED = {"wpa_supplicant": "wpa_supplicant v2.10", "udhcpc": "busybox", "dhcpcd": "dhcpcd"}
RG35XXH_MUOS_ABSENT = ("hostapd", "dnsmasq", "connmand", "NetworkManager", "iwd")
