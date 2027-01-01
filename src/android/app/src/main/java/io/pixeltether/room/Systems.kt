package io.pixeltether.room

import android.content.Context
import java.io.File
import java.security.MessageDigest

/** On-screen button of a system: libretro joypad bit, label, and where it sits in the pad layout. */
data class PadBtn(val bit: Int, val label: String, val slot: Int, val id: String = label.lowercase())

/**
 * The systems of the Play screen. Bundled cores live in jniLibs (nativeLibraryDir) and each is checked against the
 * SHA-256 written at build time (assets/play_cores.txt) before it is loaded. Neo Geo (FBNeo + lock core) is downloaded
 * on demand from the official neogeo core release, verified against its pt-trust block, and stored in filesDir/cores/neogeo.
 */
enum class Sys(
    val id: String,
    val nameRes: Int,
    val exts: List<String>,
    val extra: List<String>,
    val maxPlayers: Int,
    val fps: Double
) {
    GBA("gba", R.string.sys_gba, listOf("gba"), emptyList(), 4, 16777216.0 / 280896.0),
    GB("gb", R.string.name_gb, listOf("gb", "gbc"), emptyList(), 2, 59.7275),
    NES("nes", R.string.name_nes, listOf("nes", "fds", "unf", "unif"), listOf("libfceumm_libretro.so"), 2, 60.0988),
    SNES("snes", R.string.name_snes, listOf("smc", "sfc", "swc", "fig", "bs", "st"), listOf("libsnes9x_libretro.so"), 2, 60.0988),
    NEOGEO("neogeo", R.string.name_neo, listOf("zip", "neo"), listOf("libfbneo_libretro.so"), 2, 59.1856),
    // SwanStation (src/ptvk, the emulator of the consoles' PS1 cores, on Vulkan or OpenGL: GfxApi) behind the lock core; a disc is one file (.chd / .iso / .pbp / .bin) or a .cue next to its .bin
    PSX("psx", R.string.name_psx, listOf("cue", "bin", "img", "iso", "chd", "pbp", "m3u", "exe"), emptyList(), 2, 59.94),
    // parallel-n64 (src/ptvk, the emulator of the consoles' N64 cores, on Vulkan or OpenGL: GfxApi) behind the lock core; rooms of up to
    // 4 players with 6-byte pads. A linked game needs every player to have the same core, or all of them in Fast
    N64("n64", R.string.sys_n64, listOf("n64", "z64", "v64", "zip"), emptyList(), 4, 60.0),
    // Open lockstep room ("Game room" / "Sala de juego"): relays controller inputs only (up to 4 players, pad_bytes up to 16,
    // no savestate/resync) for native games such as the Melee port; asks for no ROM and the phone does not play in it
    GENERIC("any", R.string.sys_generic, emptyList(), emptyList(), 4, 60.0);

    /** true for the generic open lockstep room ("Game room" / "Sala de juego") */
    val isGeneric: Boolean get() = this == GENERIC
    /** true when games cannot upload savestates (no PTH_LS_STATE_REQ, hash mismatch logs/events only) */
    val noResync: Boolean get() = this == GENERIC
    /** false for the Game room: the phone only hosts that room (not offered on the Play screen / pad editor) */
    val playsOnPhone: Boolean get() = this != GENERIC
    /** drawn by the GPU: there is a Vulkan and an OpenGL core of it, chosen by [GfxApi] */
    val hasGfxApi: Boolean get() = this == PSX || this == N64
    /** played with an analog stick; its C buttons are the right one ([N64Pad]) */
    val hasStick: Boolean get() = this == N64
    /** L2 / R2 are game buttons, so the link key is R3 (the Link button, or a gamepad's right stick click) */
    val linkOnR3: Boolean get() = this == PSX || this == N64

    /** true for the relay rooms: star lockstep (NES, SNES, Neo Geo, PS1, N64, generic Game room) and the GB/GBC serial relay.
     *  In all of them the phone's server runs no emulator; GBA uses gpSP twins */
    val isLockstep: Boolean get() = this == NES || this == SNES || this == NEOGEO || this == GB || this == PSX || this == N64 || this == GENERIC
    /** pt_host room kind: 0 GBA twins, 1 lockstep, 2 GB/GBC serial relay (different games allowed) */
    val roomKind: Int get() = when (this) { GBA -> NativeHost.KIND_LINKED; GB -> NativeHost.KIND_SERIAL; else -> NativeHost.KIND_LOCKSTEP }
    val supportsRoom: Boolean get() = this == GBA || isLockstep

    /** the lib*.so of the core (relative to nativeLibraryDir) */
    fun coreLib(ctx: Context): String = when (this) {
        GBA -> "libgpsp_pt_${TrustList.bundledBuildId(ctx).substringAfterLast(':')}.so"
        GB -> "libgambatte_pixeltether_libretro.so"
        NES -> "libnes_pixeltether_libretro.so"
        SNES -> "libsnes_pixeltether_libretro.so"
        NEOGEO -> "libneogeo_pixeltether_libretro.so"
        PSX, N64 -> "lib${id}${GfxApi.suffix(ctx, this)}_pixeltether_libretro.so"
        GENERIC -> ""                                // host-only: native games run on the players' devices
    }

    /** the cores it loads from the same directory */
    fun extraLibs(ctx: Context): List<String> =
        if (hasGfxApi) listOf("lib${id}${GfxApi.suffix(ctx, this)}_pixeltether_stock.so") else extra

    /** on-screen buttons (libretro bit, label, slot in the button cluster) */
    val buttons: List<PadBtn> get() = when (this) {
        GBA -> listOf(PadBtn(GamepadMap.A, "A", 0), PadBtn(GamepadMap.B, "B", 1), PadBtn(GamepadMap.L, "L", 10), PadBtn(GamepadMap.R, "R", 11))
        GB -> listOf(PadBtn(GamepadMap.A, "A", 0), PadBtn(GamepadMap.B, "B", 1))
        NES -> listOf(PadBtn(GamepadMap.A, "A", 0), PadBtn(GamepadMap.B, "B", 1))
        SNES -> listOf(PadBtn(GamepadMap.A, "A", 0), PadBtn(GamepadMap.B, "B", 1), PadBtn(GamepadMap.X, "X", 2),
            PadBtn(GamepadMap.Y, "Y", 3), PadBtn(GamepadMap.L, "L", 10), PadBtn(GamepadMap.R, "R", 11))
        // FBNeo maps the Neo Geo buttons A B C D to the libretro pad B A Y X (its own default layout)
        NEOGEO -> listOf(PadBtn(GamepadMap.B, "A", 4), PadBtn(GamepadMap.A, "B", 5), PadBtn(GamepadMap.Y, "C", 6), PadBtn(GamepadMap.X, "D", 7))
        // SwanStation digital pad: libretro B = cross, A = circle, Y = square, X = triangle; L2 / R2 are game buttons
        // (the link key is R3, so the Link button / a gamepad's right stick click does it)
        PSX -> listOf(PadBtn(GamepadMap.B, "✕", 4, "cross"), PadBtn(GamepadMap.A, "○", 5, "circle"),
            PadBtn(GamepadMap.Y, "□", 6, "square"), PadBtn(GamepadMap.X, "△", 7, "triangle"),
            PadBtn(GamepadMap.L, "L1", 10, "l1"), PadBtn(GamepadMap.R, "R1", 11, "r1"),
            PadBtn(GamepadMap.L2, "L2", 12, "l2"), PadBtn(GamepadMap.R2, "R2", 13, "r2"))
        // the emulator's own pad: libretro B = A, Y = B, L2 = Z; the C buttons are bits of ours that become the right stick
        N64 -> listOf(PadBtn(GamepadMap.B, "A", 4, "a"), PadBtn(GamepadMap.Y, "B", 5, "b"),
            PadBtn(N64Pad.C_UP, "C↑", 6, "cu"), PadBtn(N64Pad.C_DOWN, "C↓", 7, "cd"),
            PadBtn(N64Pad.C_LEFT, "C←", 8, "cl"), PadBtn(N64Pad.C_RIGHT, "C→", 9, "cr"),
            PadBtn(GamepadMap.L2, "Z", 10, "z"), PadBtn(GamepadMap.L, "L", 11, "l"), PadBtn(GamepadMap.R, "R", 12, "r"))
        GENERIC -> emptyList()                        // host-only: no on-screen pad
    }

    val selectLabel get() = if (this == NEOGEO) "COIN" else "SELECT"

    companion object {
        fun of(id: String?) = values().firstOrNull { it.id == id }
    }
}

/** Where the cores live and whether they match their verified SHA-256 list (assets/play_cores.txt or Neo Geo manifest). */
object Cores {
    const val NEO_MANIFEST = "installed.txt"
    private val SHA_RE = Regex("[0-9a-f]{64}")
    private val verified = HashSet<String>()

    private data class InstalledFile(val sha256: String, val size: Long)

    fun dir(ctx: Context) = File(ctx.applicationInfo.nativeLibraryDir)
    fun neoGeoDir(ctx: Context) = File(ctx.filesDir, "cores/neogeo")

    fun invalidateNeoGeoCache() {
        synchronized(verified) { verified.clear() }
    }

    private fun sha(f: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        f.inputStream().use { i -> val b = ByteArray(65536); while (true) { val n = i.read(b); if (n <= 0) break; md.update(b, 0, n) } }
        return md.digest().joinToString("") { "%02x".format(it) }
    }

    private fun expected(ctx: Context): Map<String, String> = try {
        ctx.assets.open("play_cores.txt").bufferedReader().readLines().map { it.trim() }
            .filter { it.isNotEmpty() && !it.startsWith("#") }
            .associate { l -> val p = l.split(Regex("\\s+")); p[1] to p[0] }
    } catch (_: Exception) { emptyMap() }

    private fun neoGeoExpected(ctx: Context): Map<String, InstalledFile> {
        val f = File(neoGeoDir(ctx), NEO_MANIFEST)
        if (!f.isFile) return emptyMap()
        val out = HashMap<String, InstalledFile>()
        try {
            for (raw in f.readLines()) {
                val l = raw.trim()
                if (l.isEmpty() || l.startsWith("#")) continue
                val p = l.split(Regex("\\s+"))
                if (p.size != 3) continue
                val hash = p[0]; val size = p[1].toLongOrNull() ?: continue; val name = p[2]
                if (!hash.matches(SHA_RE) || size <= 0L) continue
                if (name != TrustList.NEO_LINK_FILE && name != TrustList.NEO_STOCK_FILE) continue
                out[name] = InstalledFile(hash, size)
            }
        } catch (_: Exception) { return emptyMap() }
        val link = out[TrustList.NEO_LINK_FILE] ?: return emptyMap()
        val stock = out[TrustList.NEO_STOCK_FILE] ?: return emptyMap()
        return if (link.sha256 != stock.sha256) out else emptyMap()
    }

    /**
     * absolute path of the core when it is present and byte-identical to its verified SHA-256 list, along with its
     * sibling stock core (lock cores). null otherwise: [reason] tells why.
     */
    fun resolve(ctx: Context, s: Sys, reason: (String) -> Unit = {}): String? {
        if (s == Sys.NEOGEO) return resolveNeoGeo(ctx, reason)
        val core = File(dir(ctx), s.coreLib(ctx))
        return if (bundled(ctx, listOf(core) + s.extraLibs(ctx).map { File(dir(ctx), it) }, reason)) core.absolutePath else null
    }

    /** true when every one of [need] is byte for byte the file this app was built with */
    fun bundled(ctx: Context, need: List<File>, reason: (String) -> Unit = {}): Boolean {
        val exp = expected(ctx)
        for (f in need) {
            if (!f.isFile) { reason(f.name); return false }
            val want = exp[f.name]
            if (want == null) { reason(f.name); return false }
            val key = "${f.absolutePath}:$want"
            if (synchronized(verified) { key in verified }) continue
            if (sha(f) != want) { reason(f.name); return false }
            synchronized(verified) { verified += key }
        }
        return true
    }

    private fun resolveNeoGeo(ctx: Context, reason: (String) -> Unit): String? {
        val dir = neoGeoDir(ctx)
        val exp = neoGeoExpected(ctx)
        if (exp.size != 2) { reason(TrustList.NEO_STOCK_FILE); return null }
        for (name in listOf(TrustList.NEO_LINK_FILE, TrustList.NEO_STOCK_FILE)) {
            val info = exp[name] ?: run { reason(name); return null }
            val f = File(dir, name)
            if (!f.isFile || f.length() != info.size) { reason(name); return null }
            val key = "${f.absolutePath}:${info.sha256}"
            if (synchronized(verified) { key in verified }) continue
            if (sha(f) != info.sha256) {
                File(dir, NEO_MANIFEST).delete()
                reason(name)
                return null
            }
            synchronized(verified) { verified += key }
        }
        return File(dir, TrustList.NEO_LINK_FILE).absolutePath
    }

    /** True when both verified Neo Geo libraries (lock core + FBNeo) are installed together in [neoGeoDir]. */
    fun neoGeoAvailable(ctx: Context): Boolean {
        val dir = neoGeoDir(ctx)
        val exp = neoGeoExpected(ctx)
        if (exp.size != 2) return false
        return exp.all { (name, info) ->
            val f = File(dir, name)
            f.isFile && f.length() == info.size
        }
    }
}
