package io.pixeltether.room

/** What the screen shows; written by RoomService on the main thread, read by MainActivity. */
object RoomState {
    enum class Phase { CLOSED, OPENING, OPEN, PLAYING, FAILED }
    enum class Mode { NONE, SERVER, CONSOLE }

    data class Slot(var name: String = "", var state: Int = 0, var progress: Int = -1, var what: String = "",
                    var frame: Long = 0, var rttMs: Double = 0.0, var resyncs: Int = 0, var build: String = "")

    var phase = Phase.CLOSED
    var mode = Mode.NONE
    var roomName = ""
    var roomSys = Sys.GBA
    var detectedSys = ""        // generic Game room: system id reported by the first seated player (e.g. "melee")
    var maxPlayers = 4
    var localLockstep = false   // lockstep room with "Play on this phone" enabled (@pixeltether-link -> 127.0.0.1)
    var localNativeGameId = ""  // Game room with "Play on this phone": selected native game id (e.g. "melee")
    var ssid = ""
    var ownerIp = ""
    var message = ""            // last status / error line, already localized
    var jit = true
    var paused = false          // the phone's game is paused, the room takes players until it is resumed
    var stationLost = false     // this phone could not keep its Wi-Fi together with the room
    val slots = Array(4) { Slot() }
    val asks = ArrayDeque<Pair<String, String>>()   // (sid, console name) waiting for "Accept?"
    var trustStatus = ""
    var lastIssue = ""          // last refusal / start failure reported by the server (why a console could not join)
    var localSlot = -1          // slot of the phone's own game, -1 when the phone is not a player

    // console-room mode (phone hosts a Wi-Fi Direct group and links like a console via @pixeltether-link)
    var linkState = ""          // connecting | pairing | connected | error
    var linkMessage = ""        // msg.*
    var pairCode = ""           // 4-digit PTC7 confirmation code (shown, never the session key)
    var peerName = ""
    var peerIp = ""
    var localConfirmed = false
    var peerConfirmed = false
    var rttMs: Double? = null

    val isServerActive: Boolean
        get() = mode == Mode.SERVER && (phase == Phase.OPENING || phase == Phase.OPEN || phase == Phase.PLAYING)
    val isLockstep: Boolean
        get() = isServerActive && roomSys.isLockstep
    val isLocalLockstep: Boolean
        get() = isServerActive && localLockstep && (phase == Phase.OPEN || phase == Phase.PLAYING)
    val isConsoleActive: Boolean
        get() = mode == Mode.CONSOLE && (phase == Phase.OPENING || phase == Phase.OPEN)
    val isConsoleLinked: Boolean
        get() = mode == Mode.CONSOLE && phase == Phase.OPEN && linkState == "connected"

    private val listeners = mutableListOf<() -> Unit>()
    fun listen(l: () -> Unit) { listeners += l }
    fun unlisten(l: () -> Unit) { listeners -= l }
    fun changed() { listeners.toList().forEach { it() } }

    fun reset() {
        lastIssue = ""; localSlot = -1; phase = Phase.CLOSED; mode = Mode.NONE
        roomName = ""; roomSys = Sys.GBA; detectedSys = ""; maxPlayers = 4; localLockstep = false; localNativeGameId = ""
        ssid = ""; ownerIp = ""; stationLost = false; paused = false
        linkState = ""; linkMessage = ""; pairCode = ""; peerName = ""; peerIp = ""
        localConfirmed = false; peerConfirmed = false; rttMs = null
        slots.indices.forEach { slots[it] = Slot() }
        asks.clear()
    }
}
