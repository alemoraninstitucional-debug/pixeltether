package io.pixeltether.room

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.wifi.WifiNetworkSpecifier
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.system.Os

/**
 * This phone joins ANOTHER phone ("DIRECT-PT-<name>") the way a console does, for every system:
 *  1. connect to that phone's Wi-Fi with a network request for its SSID and derived password (Android asks the
 *     user once; the app never switches the phone's normal Wi-Fi or mobile data off),
 *  2. run the console-side link agent (NetLink, role guest): PTC7 pairing on UDP 47771 (the other phone's owner
 *     accepts), heartbeats, and @pixeltether-link for the in-app cores,
 *  3. the cores read the session there like on a console: a phone game room (the pairing says the other phone
 *     hosts a game room) is announced as peer_kind "android_host", so gpSP and the NES/SNES/Neo Geo lock cores
 *     join the room with Link (R2); a console link (the other phone in "Link with a console") is a normal
 *     two-console link for GBA, GB, NES, SNES and Neo Geo alike.
 * A console's own room ("PixelTether-<name>", the console is the access point at 192.168.77.1 and hands this phone
 * the guest address 192.168.77.2 by DHCP, backend/net_dhcp.py) is joined exactly the same way: same derived Wi-Fi
 * password, same PTC7 pairing, and the cores see a normal two-console link (peer_kind "console").
 * leave() undoes all of it.
 */
object RoomJoin {
    interface Listener {
        fun onStep(text: String)
        fun onJoined(room: String)
        fun onFailed(text: String)
    }

    @Volatile var joinedRoom: String? = null
        private set
    /** true while the other phone hosts a game room (GBA or lockstep, not a console link) */
    @Volatile var gameRoom = false
        private set
    /** IP address of the joined room host (e.g. 192.168.49.1 or 192.168.77.1). */
    @Volatile var hostIp = ""
        private set
    /** Active Wi-Fi Direct Network object (passed to the :nativegame process so its sockets route to the room). */
    @Volatile var activeNetwork: Network? = null
        private set
    val isJoined get() = joinedRoom != null
    private var callback: ConnectivityManager.NetworkCallback? = null
    private val main = Handler(Looper.getMainLooper())
    @Volatile private var attempt = 0

    /** "DIRECT-PT-<name>" (a phone) or "PixelTether-<name>-<mac tail>" (a console's own room) -> <name> */
    fun roomName(ssid: String) =
        if (ssid.startsWith("PixelTether-")) ssid.removePrefix("PixelTether-").replace(Regex("-[0-9a-f]{4}$"), "")
        else ssid.removePrefix("DIRECT-PT-")

    fun join(ctx: Context, ssid: String, myName: String, l: Listener) {
        val app = ctx.applicationContext
        if (Build.VERSION.SDK_INT < 29) { l.onFailed(app.getString(R.string.join_needs_android10)); return }
        leave(app)
        val my = ++attempt
        val cm = app.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        val spec = WifiNetworkSpecifier.Builder().setSsid(ssid).setWpa2Passphrase(WifiDirectRoom.pskFor(ssid)).build()
        val req = NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .removeCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET).setNetworkSpecifier(spec).build()
        l.onStep(app.getString(R.string.join_step_wifi, roomName(ssid)))
        var done = false
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(n: Network) {
                if (done) return
                done = true
                activeNetwork = n
                cm.bindProcessToNetwork(n)               // pairing, heartbeats and game sockets use the room's Wi-Fi
                val lp = cm.getLinkProperties(n)
                val host = (if (Build.VERSION.SDK_INT >= 30) lp?.dhcpServerAddress?.hostAddress else null)
                    ?: lp?.routes?.firstOrNull { it.hasGateway() }?.gateway?.hostAddress ?: "192.168.49.1"
                val local = lp?.linkAddresses?.firstOrNull { it.address is java.net.Inet4Address }?.address?.hostAddress
                if (local == null) { main.post { leave(app); l.onFailed(app.getString(R.string.join_not_found, roomName(ssid))) }; return }
                Thread { connect(app, my, ssid, host, local, myName, l) }.start()
            }
            override fun onUnavailable() {
                if (done) return
                done = true
                main.post { leave(app); l.onFailed(app.getString(R.string.join_not_found, roomName(ssid))) }
            }
            override fun onLost(n: Network) {
                if (joinedRoom == null) return
                main.post { RoomLog.add(app, "left the room of $joinedRoom (Wi-Fi lost)"); leave(app) }
            }
        }
        callback = cb
        try { cm.requestNetwork(req, cb, 60_000) }
        catch (e: Exception) { callback = null; l.onFailed(app.getString(R.string.join_not_found, roomName(ssid))) }
    }

    /** background thread: which kind of room, the link agent as guest, then wait for the owner to accept */
    private fun connect(app: Context, my: Int, ssid: String, host: String, local: String, myName: String, l: Listener) {
        val dir = java.io.File(app.filesDir, "netlink-join").apply { mkdirs() }
        try { Os.setenv("PIXELTETHER_NAME", myName.take(31), true) } catch (_: Exception) {}
        val err = NetLink.open(local, host, "guest", myName.take(24), dir.absolutePath, true, null)
        if (err != null) {
            main.post { if (my == attempt) { leave(app); l.onFailed(app.getString(R.string.join_pair_failed, roomName(ssid))) } }
            return
        }
        main.post { if (my == attempt) l.onStep(app.getString(R.string.join_step_pair, roomName(ssid))) }
        val until = System.currentTimeMillis() + 120_000
        while (System.currentTimeMillis() < until && my == attempt) {
            val st = NetLink.parseStatus(NetLink.status())
            if (st.paired && st.state == "connected") {
                val game = org.json.JSONObject(NetLink.status()).optString("peer_kind") == "android_host"
                main.post {
                    if (my != attempt) return@post
                    joinedRoom = roomName(ssid); gameRoom = game; hostIp = host
                    RoomLog.add(app, "joined ${if (game) "the game room" else "the console link"} of ${roomName(ssid)} at $host")
                    RoomState.changed()
                    l.onJoined(roomName(ssid))
                }
                return
            }
            if (st.state == "error") break
            Thread.sleep(300)
        }
        main.post { if (my == attempt) { leave(app); l.onFailed(app.getString(R.string.join_pair_failed, roomName(ssid))) } }
    }

    /** back to normal networking; the link agent stops */
    fun leave(ctx: Context) {
        attempt++
        val cm = ctx.applicationContext.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        if (!RoomState.isConsoleActive && !RoomState.isLocalLockstep) try { NetLink.close() } catch (_: Exception) {}
        try { cm.bindProcessToNetwork(null) } catch (_: Exception) {}
        activeNetwork = null
        callback?.let { try { cm.unregisterNetworkCallback(it) } catch (_: Exception) {} }
        callback = null
        if (joinedRoom != null) { joinedRoom = null; gameRoom = false; hostIp = ""; RoomState.changed() }
    }
}
