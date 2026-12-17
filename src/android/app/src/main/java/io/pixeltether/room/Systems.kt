package io.pixeltether.room

import android.content.Context
import java.io.File
import java.security.MessageDigest

/** On-screen button of a system: libretro joypad bit, label, and where it sits in the pad layout. */
data class PadBtn(val bit: Int, val label: String, val slot: Int)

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
    NEOGEO("neogeo", R.string.name_neo, listOf("zip", "neo"), listOf("libfbneo_libretro.so"), 2, 59.1856);

    /** true for star lockstep rooms (NES, SNES, Neo Geo); GBA uses gpSP twins and GB/GBC is not a room kind yet */
    val isLockstep: Boolean get() = this == NES || this == SNES || this == NEOGEO
    val supportsRoom: Boolean get() = this == GBA || isLockstep

    /** the lib*.so of the core (relative to nativeLibraryDir) */
    fun coreLib(ctx: Context): String = when (this) {
        GBA -> "libgpsp_pt_${TrustList.bundledBuildId(ctx).substringAfterLast(':')}.so"
        GB -> "libgambatte_pixeltether_libretro.so"
        NES -> "libnes_pixeltether_libretro.so"
        SNES -> "libsnes_pixeltether_libretro.so"
        NEOGEO -> "libneogeo_pixeltether_libretro.so"
    }

    /** on-screen buttons (libretro bit, label, slot in the button cluster) */
    val buttons: List<PadBtn> get() = when (this) {
        GBA -> listOf(PadBtn(GamepadMap.A, "A", 0), PadBtn(GamepadMap.B, "B", 1), PadBtn(GamepadMap.L, "L", 10), PadBtn(GamepadMap.R, "R", 11))
        GB -> listOf(PadBtn(GamepadMap.A, "A", 0), PadBtn(GamepadMap.B, "B", 1))
        NES -> listOf(PadBtn(GamepadMap.A, "A", 0), PadBtn(GamepadMap.B, "B", 1))
        SNES -> listOf(PadBtn(GamepadMap.A, "A", 0), PadBtn(GamepadMap.B, "B", 1), PadBtn(GamepadMap.X, "X", 2),
            PadBtn(GamepadMap.Y, "Y", 3), PadBtn(GamepadMap.L, "L", 10), PadBtn(GamepadMap.R, "R", 11))
        // FBNeo maps the Neo Geo buttons A B C D to the libretro pad B A Y X (its own default layout)
        NEOGEO -> listOf(PadBtn(GamepadMap.B, "A", 4), PadBtn(GamepadMap.A, "B", 5), PadBtn(GamepadMap.Y, "C", 6), PadBtn(GamepadMap.X, "D", 7))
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
        val need = listOf(core) + s.extra.map { File(dir(ctx), it) }
        val exp = expected(ctx)
        for (f in need) {
            if (!f.isFile) { reason(f.name); return null }
            val want = exp[f.name]
            if (want == null) { reason(f.name); return null }
            val key = "${f.absolutePath}:$want"
            if (synchronized(verified) { key in verified }) continue
            if (sha(f) != want) { reason(f.name); return null }
            synchronized(verified) { verified += key }
        }
        return core.absolutePath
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
