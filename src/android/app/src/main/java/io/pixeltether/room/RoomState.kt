package io.pixeltether.room

/** What the screen shows; written by RoomService on the main thread, read by MainActivity. */
object RoomState {
    enum class Phase { CLOSED, OPENING, OPEN, PLAYING, FAILED }

    data class Slot(var name: String = "", var state: Int = 0, var progress: Int = -1, var what: String = "",
                    var frame: Long = 0, var rttMs: Double = 0.0, var resyncs: Int = 0)

    var phase = Phase.CLOSED
    var ssid = ""
    var ownerIp = ""
    var message = ""            // last status / error line, already localized
    var jit = true
    var stationLost = false     // this phone could not keep its Wi-Fi together with the room
    val slots = Array(4) { Slot() }
    val asks = ArrayDeque<Pair<Int, String>>()   // (peer, console name) waiting for "Accept?"
    var trustStatus = ""
    var lastIssue = ""          // last refusal / start failure reported by the server (why a console could not join)
    var localSlot = -1          // slot of the phone's own game, -1 when the phone is not a player

    private val listeners = mutableListOf<() -> Unit>()
    fun listen(l: () -> Unit) { listeners += l }
    fun unlisten(l: () -> Unit) { listeners -= l }
    fun changed() { listeners.toList().forEach { it() } }

    fun reset() {
        lastIssue = ""; localSlot = -1; phase = Phase.CLOSED; ssid = ""; ownerIp = ""; stationLost = false
        slots.indices.forEach { slots[it] = Slot() }
        asks.clear()
    }
}
