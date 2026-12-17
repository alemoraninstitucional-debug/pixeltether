package io.pixeltether.room

import org.json.JSONObject

/**
 * JNI bridge to the console-style link agent (src/pt_host/adapters/libretro/pt_netlink.c).
 * Runs while the phone hosts a console room ("DIRECT-PT-*"): pairs via PTC7 over UDP 47771, answers PT1/PTD1
 * heartbeats, and serves link info on @pixeltether-link so cores in the in-app frontend link like two consoles.
 */
object NetLink {
    init { System.loadLibrary("pthost_jni") }

    /** null = running, else error text. Pass peerIp = null with role = "host" to latch the joining console. */
    @JvmStatic external fun open(localIp: String, peerIp: String?, role: String, name: String,
                                 sockDir: String?, abstractSock: Boolean, peerKind: String?): String?
    /** null = running, else error text. Registers a local loopback key in pt_host and serves static android_host
     *  link info on @pixeltether-link so this phone's own lockstep cores join the room over 127.0.0.1. */
    @JvmStatic external fun openLocalRoom(roomName: String, localName: String, sockDir: String?,
                                          abstractSock: Boolean): String?
    @JvmStatic external fun close()
    @JvmStatic external fun confirm(): Boolean
    @JvmStatic external fun reject(): Boolean
    /** JSON without secret key: state, message, code, local_confirmed, peer_confirmed, peer_name, rtt_ms, paired, role, local_ip, peer_ip */
    @JvmStatic external fun status(): String
    @JvmStatic external fun isOpen(): Boolean
    @JvmStatic external fun hasAbstract(): Boolean

    data class Status(
        val state: String = "",
        val message: String = "",
        val code: String = "",
        val localConfirmed: Boolean = false,
        val peerConfirmed: Boolean = false,
        val peerName: String = "",
        val peerIp: String = "",
        val rttMs: Double? = null,
        val paired: Boolean = false
    )

    private fun optStr(o: JSONObject, k: String): String =
        if (o.isNull(k)) "" else o.optString(k, "")

    fun parseStatus(json: String): Status = try {
        val o = JSONObject(json)
        Status(
            state = optStr(o, "state"),
            message = optStr(o, "message"),
            code = optStr(o, "code"),
            localConfirmed = o.optBoolean("local_confirmed", false),
            peerConfirmed = o.optBoolean("peer_confirmed", false),
            peerName = optStr(o, "peer_name"),
            peerIp = optStr(o, "peer_ip"),
            rttMs = if (o.isNull("rtt_ms")) null else o.optDouble("rtt_ms").takeIf { !it.isNaN() },
            paired = o.optBoolean("paired", false)
        )
    } catch (_: Exception) { Status() }
}
