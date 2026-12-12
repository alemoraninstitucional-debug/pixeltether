package io.pixeltether.room

import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.wifi.WifiManager
import android.net.wifi.p2p.WifiP2pConfig
import android.net.wifi.p2p.WifiP2pManager
import android.os.Handler
import android.os.Looper
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * The room is a Wi-Fi Direct group "DIRECT-PT-<name>" (this phone is the group owner and the DHCP gateway).
 * A P2P group runs beside the phone's normal Wi-Fi connection: this class never turns Wi-Fi off, never
 * disconnects the station and never uses tethering. Some phones cannot keep both: the station connection is
 * watched after the group comes up and, if it drops, the caller is told (onStationLost) so the app can say so
 * clearly and offer to close the room, instead of silently leaving the user without internet.
 */
class WifiDirectRoom(private val ctx: Context, private val cb: Callback, private val band5: Boolean = false) {
    interface Callback {
        fun onRoomUp(ssid: String, ownerIp: String)
        fun onRoomFailed(reason: Int, detail: String)
        fun onStationLost()
        /** diagnostics for the room log (group frequency, clients, a lost group re-created) */
        fun onRoomNote(text: String) {}
    }

    companion object {
        const val FAIL_NO_P2P = 1
        const val FAIL_WIFI_OFF = 2
        const val FAIL_CREATE = 3
        const val FAIL_INFO = 4
        private const val PSK_KEY = "PixelTether/wifi-direct-ap/v1"
        private const val WATCH_MS = 20_000L
        private const val HEALTH_MS = 15_000L

        /** room name -> SSID: "DIRECT-PT-" + up to 22 safe ASCII characters (SSIDs are 32 bytes at most) */
        fun ssidFor(name: String): String {
            val clean = name.map { if (it.isLetterOrDigit() && it.code < 128 || it == '-' || it == '_') it else '-' }
                .joinToString("").trim('-').ifEmpty { "Phone" }.take(22)
            return "DIRECT-PT-$clean"
        }

        /** the same derivation as the consoles (backend/net_wfd.py): HMAC-SHA256(key, ssid), first 16 hex digits */
        fun pskFor(ssid: String): String {
            val mac = Mac.getInstance("HmacSHA256")
            mac.init(SecretKeySpec(PSK_KEY.toByteArray(), "HmacSHA256"))
            return mac.doFinal(ssid.toByteArray()).joinToString("") { "%02x".format(it) }.take(16)
        }
    }

    private val main = Handler(Looper.getMainLooper())
    @Volatile private var closed = false
    private val p2p = ctx.getSystemService(Context.WIFI_P2P_SERVICE) as WifiP2pManager?
    private val wifi = ctx.applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager
    private val cm = ctx.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
    private var channel: WifiP2pManager.Channel? = null
    private var stationNet: Network? = null
    private var stationBefore = false
    private var watching = false
    private var upOnce = false             // onRoomUp was reported: a re-created group must not report it again
    private var groupConfig: WifiP2pConfig? = null
    private var healthMisses = 0
    private var lastGroupNote = ""
    var ssid = ""
        private set

    private val stationCb = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) { stationNet = network }
        override fun onLost(network: Network) {
            if (network == stationNet) stationNet = null
            if (watching && stationBefore) main.post { cb.onStationLost() }
        }
    }

    fun stationConnected(): Boolean = stationNet != null

    @SuppressLint("MissingPermission")   // the activity asks NEARBY_WIFI_DEVICES / ACCESS_FINE_LOCATION first
    fun open(name: String) {
        if (p2p == null || !ctx.packageManager.hasSystemFeature(PackageManager.FEATURE_WIFI_DIRECT)) {
            cb.onRoomFailed(FAIL_NO_P2P, ""); return
        }
        if (!wifi.isWifiEnabled) {   // never switched on or off by the app: the user decides
            cb.onRoomFailed(FAIL_WIFI_OFF, ""); return
        }
        try {
            cm.registerNetworkCallback(NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
                .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET).build(), stationCb)
        } catch (_: Exception) {}
        // the callback reports the current Wi-Fi network right away; read it again just before the group starts
        stationBefore = cm.allNetworks.any { n ->
            cm.getNetworkCapabilities(n)?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true
        }
        ssid = ssidFor(name)
        val ch = p2p.initialize(ctx, Looper.getMainLooper(), null)
        channel = ch
        val config = WifiP2pConfig.Builder()
            .setNetworkName(ssid)
            .setPassphrase(pskFor(ssid))
            .setGroupOperatingBand(if (band5 && wifi.is5GHzBandSupported) WifiP2pConfig.GROUP_OWNER_BAND_5GHZ
                                   else WifiP2pConfig.GROUP_OWNER_BAND_2GHZ)   // default 2.4 GHz: the consoles' radios
            .enablePersistentMode(false)
            .build()
        groupConfig = config
        // a stale group of this app (crash) would block createGroup: remove it first, ignore the result
        p2p.removeGroup(ch, object : WifiP2pManager.ActionListener {
            override fun onSuccess() = create(ch, config, 0)
            override fun onFailure(reason: Int) = create(ch, config, 0)
        })
    }

    @SuppressLint("MissingPermission")
    private fun create(ch: WifiP2pManager.Channel, config: WifiP2pConfig, attempt: Int) {
        p2p!!.createGroup(ch, config, object : WifiP2pManager.ActionListener {
            override fun onSuccess() { main.postDelayed({ queryInfo(ch, 0) }, 600) }
            override fun onFailure(reason: Int) {
                // BUSY: the framework is still tearing down the previous group or scanning (field: 6 taps in a row
                // until it worked). Wait and retry by ourselves for ~8 s before telling the user.
                if (reason == WifiP2pManager.BUSY && attempt < 8) {
                    main.postDelayed({ if (!closed) create(ch, config, attempt + 1) }, 1000)
                    return
                }
                if (upOnce) { cb.onRoomNote("wifi direct group re-create failed (${reasonText(reason)}), retrying"); return }
                cb.onRoomFailed(FAIL_CREATE, reasonText(reason))
            }
        })
    }

    private fun queryInfo(ch: WifiP2pManager.Channel, attempt: Int) {
        p2p!!.requestConnectionInfo(ch) { info ->
            if (closed) return@requestConnectionInfo
            val ip = info?.groupOwnerAddress?.hostAddress
            if (info != null && info.groupFormed && info.isGroupOwner && ip != null) {
                if (!upOnce) {
                    upOnce = true
                    watching = true
                    main.postDelayed({ watching = false }, WATCH_MS)
                    cb.onRoomUp(ssid, ip)
                    main.postDelayed(health, HEALTH_MS)
                } else cb.onRoomNote("wifi direct group re-created, owner $ip")
            } else if (attempt < 20) {
                main.postDelayed({ queryInfo(ch, attempt + 1) }, 500)
            } else if (!upOnce) cb.onRoomFailed(FAIL_INFO, "")
        }
    }

    /**
     * Every 15 s: is our group still up? Field: after the room was open a long time, consoles took very long to
     * find it. Diagnostics only (0.4.9): frequency and client count go to the room log when they change, and a group
     * the phone stopped reporting is noted. 0.4.7 re-created the group here, which dropped the consoles in it.
     */
    @SuppressLint("MissingPermission")
    private val health: Runnable = object : Runnable {
        override fun run() {
            val ch = channel ?: return
            if (closed) return
            try {
                p2p!!.requestGroupInfo(ch) { g ->
                    if (closed) return@requestGroupInfo
                    if (g == null || !g.isGroupOwner) {
                        healthMisses++
                        // log only: re-creating the group (0.4.7) dropped every console in it (field: "wifi direct
                        // group gone, re-creating" 30 s after opening, while the group was fine). The group is never
                        // touched while the room is open: the check only writes to the room log.
                        if (healthMisses == 3) cb.onRoomNote("wifi direct group info missing for 45 s (left as is)")
                    } else {
                        healthMisses = 0
                        val f = if (android.os.Build.VERSION.SDK_INT >= 29) g.frequency else 0
                        val note = "wifi direct group up: ${f} MHz, ${g.clientList.size} client(s)"
                        if (note != lastGroupNote) { lastGroupNote = note; cb.onRoomNote(note) }
                    }
                    main.postDelayed(this, HEALTH_MS)
                }
            } catch (_: Exception) { main.postDelayed(this, HEALTH_MS) }
        }
    }

    fun close() {
        main.removeCallbacks(health)
        closed = true
        watching = false
        try { cm.unregisterNetworkCallback(stationCb) } catch (_: Exception) {}
        val ch = channel ?: return
        p2p?.removeGroup(ch, null)
        channel = null
    }

    private fun reasonText(r: Int) = when (r) {
        WifiP2pManager.P2P_UNSUPPORTED -> "P2P_UNSUPPORTED"
        WifiP2pManager.BUSY -> "BUSY"
        WifiP2pManager.ERROR -> "ERROR"
        else -> "code $r"
    }
}
