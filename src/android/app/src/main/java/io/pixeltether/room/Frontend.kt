package io.pixeltether.room

/** JNI bridge to the generic libretro frontend (src/pt_host/adapters/libretro/pt_frontend.c): offline play. One game at a time. */
object Frontend {
    init { System.loadLibrary("pthost_jni") }

    @Volatile private var frameListener: (() -> Unit)? = null

    /** Called on the emulation thread when a new video frame is published to the triple buffer. */
    @JvmStatic fun onNativeFrame() { frameListener?.invoke() }

    fun setFrameListener(listener: (() -> Unit)?) {
        frameListener = listener
        setFrameCallbackEnabled(listener != null)
    }

    /** null = running (not started yet: [start] or [prepareStart] + [runLoop]); else the error text */
    @JvmStatic external fun open(core: String, rom: String, systemDir: String, saveDir: String, key: String,
                                 language: Int, initialOptions: String): String?
    @JvmStatic external fun start(): Boolean
    /** Resets stop state before launching a Java-owned emulation thread calling [runLoop]. */
    @JvmStatic external fun prepareStart()
    /** Runs the audio-paced emulation loop on the caller's thread until [stop] is called. */
    @JvmStatic external fun runLoop()
    @JvmStatic external fun stop()
    /** stops, writes the battery RAM, unloads */
    @JvmStatic external fun close()
    /** wait-free atomic pad write; sampled right before each retro_run (B Y Select Start U D L R A X L R = 0..11) */
    @JvmStatic external fun setInput(pad: Int)
    /** the analog sticks, packed by [N64Pad.sticks]; same rules as [setInput] */
    @JvmStatic external fun setSticks(sticks: Long)
    @JvmStatic external fun setFrameCallbackEnabled(on: Boolean)
    /** newest not yet returned frame (tight rows): 0 = nothing new, < 0 = it needs a buffer of that many bytes, else w | h shl 16 | fmt shl 32 | aspect*1000 shl 40;
     *  fmt 0 = RGB565, 1 = RGBA bytes */
    @JvmStatic external fun frame(buf: java.nio.ByteBuffer): Long
    @JvmStatic external fun audioRead(dst: ShortArray): Int
    /** waits up to [timeoutMs] for stereo frames and wakes the emulation thread when space opens */
    @JvmStatic external fun audioReadWait(dst: ShortArray, maxFrames: Int, timeoutMs: Int): Int
    @JvmStatic external fun audioWake()
    @JvmStatic external fun setAudioOutputRate(rate: Int)
    @JvmStatic external fun setAudioLatency(highWaterMs: Int, maxMs: Int)
    @JvmStatic external fun reportAudioDevice(queuedFrames: Int, bufFrames: Int)
    @JvmStatic external fun audioRate(): Int
    @JvmStatic external fun audioQueuedMs(): Double
    @JvmStatic external fun fps(): Double
    @JvmStatic external fun measuredFps(): Double
    @JvmStatic external fun saveSram(): Boolean
    @JvmStatic external fun saveState(slot: Int): Boolean
    @JvmStatic external fun loadState(slot: Int): Boolean
    @JvmStatic external fun hasState(slot: Int): Boolean
    /** JSON [{"key","desc","values":[..],"cur","def"}] */
    @JvmStatic external fun options(): String
    @JvmStatic external fun setOption(key: String, value: String): Boolean
    /** next OSD message from RETRO_ENVIRONMENT_SET_MESSAGE, or null */
    @JvmStatic external fun nextMessage(): String?
}
