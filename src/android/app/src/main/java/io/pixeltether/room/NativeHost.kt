package io.pixeltether.room

/** JNI bridge to the portable link server (src/pt_host). */
object NativeHost {
    init { System.loadLibrary("pthost_jni") }

    const val EV_LOG = 1
    const val EV_ASK = 2
    const val EV_ROSTER = 3
    const val EV_PROGRESS = 4
    const val EV_STARTED = 5
    const val EV_ENDED = 6
    const val EV_NOTICE = 7
    const val EV_ERROR = 8
    const val EV_RESYNC = 9

    @JvmStatic external fun jitProbe(): Boolean
    @JvmStatic external fun start(cacheDir: String, systemDir: String, name: String, abi: String, trusted: String,
                                  bundledCorePath: String, bundledBuildId: String, bindIp: String,
                                  maxPlayers: Int, interpreter: Int, delay: Int): Int
    @JvmStatic external fun stop()
    @JvmStatic external fun answer(peer: Int, accept: Boolean): Int
    @JvmStatic external fun startGame(): Int
    @JvmStatic external fun endGame(): Int
    @JvmStatic external fun nextEvent(): String?
    @JvmStatic external fun stats(): String

    data class Event(val ev: Int, val slot: Int, val value: Int, val text: String)
    data class Player(val slot: Int, val state: Int, val name: String, val frame: Long, val lead: Long,
                      val rttMs: Double, val resyncs: Int, val delay: Int)

    fun parseEvent(s: String): Event {
        val p = s.split('|', limit = 4)
        return Event(p[0].toInt(), p[1].toInt(), p[2].toInt(), p.getOrElse(3) { "" })
    }

    fun players(): List<Player> = stats().lineSequence().filter { it.isNotBlank() }.mapNotNull { l ->
        val p = l.split('|')
        if (p.size < 8) null else Player(p[0].toInt(), p[1].toInt(), p[2], p[3].toLong(), p[4].toLong(),
            p[5].toDouble(), p[6].toInt(), p[7].toInt())
    }.toList()
}
