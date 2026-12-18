package io.pixeltether.room

/** JNI bridge to the portable link server (src/pt_host). */
object NativeHost {
    init { System.loadLibrary("pthost_jni") }

    @Volatile private var frameListener: ((Int) -> Unit)? = null

    /** Called on the server/emulation thread when a tapped slot publishes a new frame to its triple buffer. */
    @JvmStatic fun onNativeFrame(slot: Int) { frameListener?.invoke(slot) }

    fun setFrameListener(listener: ((Int) -> Unit)?) {
        frameListener = listener
        setFrameCallbackEnabled(listener != null)
    }

    const val EV_LOG = 1
    const val EV_ASK = 2
    const val EV_ROSTER = 3
    const val EV_PROGRESS = 4
    const val EV_STARTED = 5
    const val EV_ENDED = 6
    const val EV_NOTICE = 7
    const val EV_ERROR = 8
    const val EV_RESYNC = 9
    const val EV_PAUSED = 11           // the phone paused its game to wait for players
    const val EV_REFUSED = 10          // a console was refused: value = reason code, text = "<console>: <reason>"

    const val KIND_LINKED = 0
    const val KIND_LOCKSTEP = 1
    const val KIND_SERIAL = 2          // GB / GBC: serial + IR relay, 2 players

    @JvmStatic external fun jitProbe(): Boolean
    @JvmStatic external fun start(cacheDir: String, systemDir: String, name: String, abi: String, trusted: String,
                                  bundledCorePaths: String, bundledBuildIds: String, bindIp: String,
                                  maxPlayers: Int, interpreter: Int, delay: Int,
                                  kind: Int, sysId: String, fps: Double, noResync: Boolean): Int
    @JvmStatic external fun stop()
    @JvmStatic external fun answer(sid: String, accept: Boolean): Int
    @JvmStatic external fun startGame(): Int
    @JvmStatic external fun endGame(): Int
    /** pause the phone's game (saved) and take players again; startGame() continues it with everybody ready */
    @JvmStatic external fun pauseForPlayers(): Int
    /** solo controls while the phone is the last player: op SOLO_QUERY (1 allowed), SOLO_PAUSE, SOLO_SPEED, SOLO_RESET */
    @JvmStatic external fun solo(op: Int, value: Int): Int
    /** save (true) / load (false) the phone's game state to / from a file (only while alone): 0 ok */
    @JvmStatic external fun soloState(save: Boolean, path: String): Int
    /** SHA-256 hex of the room's game ("" when none) */
    @JvmStatic external fun roomGameSha(): String
    /** active system id of the room (e.g. "melee" once Player 1 joins a generic room, "" before) */
    @JvmStatic external fun roomSys(): String
    const val SOLO_QUERY = 0; const val SOLO_PAUSE = 1; const val SOLO_SPEED = 2; const val SOLO_RESET = 3
    const val SOLO_FF_SPEED = 4
    @JvmStatic external fun nextEvent(): String?
    @JvmStatic external fun stats(): String

    // the phone as a player (local slot of the link server)
    /** slot 0 (the phone is always Player 1), < 0 error: -1 bad argument / game running / already added, -2 no trusted core,
     *  -3 link rules differ, -4 room full, -5 not a GBA game (size or header). Call before startGame(). */
    @JvmStatic external fun addLocal(rom: ByteArray, save: ByteArray?, name: String): Int
    @JvmStatic external fun removeLocal(): Int
    /** current pad, libretro joypad bits (B Y Select Start Up Down Left Right A X L R = bits 0..11) */
    @JvmStatic external fun localInput(buttons: Int)
    /** battery save of the local game (live, or the last one after the game); null when none */
    @JvmStatic external fun localSave(): ByteArray?
    @JvmStatic external fun setFrameCallbackEnabled(on: Boolean)
    @JvmStatic external fun resetFrameSeq()
    /** newest not yet returned frame of [slot] into a direct buffer (tight rows, RGB565 for gpSP). 0 = nothing new,
     *  else w | h shl 16 | pitchBytes shl 32 | format shl 48 (format 0 = RGB565) */
    @JvmStatic external fun frame(slot: Int, buf: java.nio.ByteBuffer): Long
    /** spectator view of any slot (the local slot is always on) */
    @JvmStatic external fun setTap(slot: Int, on: Boolean): Boolean
    /** 0 off, 1 every frame, 2 every second frame */
    @JvmStatic external fun setTapMode(slot: Int, mode: Int): Boolean
    /** the phone's own player's slot now (-1: none); it is Player 1 (slot 0); consoles follow in arrival order */
    @JvmStatic external fun localSlot(): Int
    /** interleaved stereo int16 of the local slot; returns stereo frames copied (samples = 2 x) */
    @JvmStatic external fun audioRead(dst: ShortArray): Int
    /** waits up to [timeoutMs] for stereo frames from the local slot */
    @JvmStatic external fun audioReadWait(dst: ShortArray, maxFrames: Int, timeoutMs: Int): Int
    @JvmStatic external fun audioQueued(): Int
    @JvmStatic external fun audioDiscard(frames: Int): Int
    @JvmStatic external fun audioWake()
    @JvmStatic external fun audioRate(): Int
    /** JSON [{"key","desc","values":[..],"cur","def","locked"}] of the local core, "[]" while no game runs */
    @JvmStatic external fun coreOptions(): String
    /** false: unknown key / value, locked while playing, no local player */
    @JvmStatic external fun setCoreOption(key: String, value: String): Boolean

    data class Event(val ev: Int, val slot: Int, val value: Int, val text: String)
    data class Player(val slot: Int, val state: Int, val name: String, val frame: Long, val lead: Long,
                      val rttMs: Double, val resyncs: Int, val delay: Int, val build: String = "")

    fun parseEvent(s: String): Event {
        val p = s.split('|', limit = 4)
        return Event(p[0].toInt(), p[1].toInt(), p[2].toInt(), p.getOrElse(3) { "" })
    }

    fun players(): List<Player> = stats().lineSequence().filter { it.isNotBlank() }.mapNotNull { l ->
        val p = l.split('|', limit = 9)
        if (p.size < 8) null else Player(p[0].toInt(), p[1].toInt(), p[2], p[3].toLong(), p[4].toLong(),
            p[5].toDouble(), p[6].toInt(), p[7].toInt(), p.getOrElse(8) { "" })
    }.toList()
}
