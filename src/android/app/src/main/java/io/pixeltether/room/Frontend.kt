package io.pixeltether.room

/** JNI bridge to the generic libretro frontend (src/pt_host/adapters/libretro/pt_frontend.c): offline play. One game at a time. */
object Frontend {
    init { System.loadLibrary("pthost_jni") }

    /** null = running (not started yet: [start]); else the error text */
    @JvmStatic external fun open(core: String, rom: String, systemDir: String, saveDir: String, key: String,
                                 language: Int, initialOptions: String): String?
    @JvmStatic external fun start(): Boolean
    @JvmStatic external fun stop()
    /** stops, writes the battery RAM, unloads */
    @JvmStatic external fun close()
    /** libretro joypad bits: B Y Select Start Up Down Left Right A X L R = 0..11 */
    @JvmStatic external fun setInput(pad: Int)
    /** newest not yet returned frame (tight rows): 0 = nothing new, else w | h shl 16 | fmt shl 32 | aspect*1000 shl 40;
     *  fmt 0 = RGB565, 1 = RGBA bytes */
    @JvmStatic external fun frame(buf: java.nio.ByteBuffer): Long
    @JvmStatic external fun audioRead(dst: ShortArray): Int
    @JvmStatic external fun audioRate(): Int
    @JvmStatic external fun fps(): Double
    @JvmStatic external fun saveSram(): Boolean
    @JvmStatic external fun saveState(slot: Int): Boolean
    @JvmStatic external fun loadState(slot: Int): Boolean
    @JvmStatic external fun hasState(slot: Int): Boolean
    /** JSON [{"key","desc","values":[..],"cur","def"}] */
    @JvmStatic external fun options(): String
    @JvmStatic external fun setOption(key: String, value: String): Boolean
}
