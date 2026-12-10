package io.pixeltether.room

import android.content.Context
import java.io.File
import java.security.MessageDigest

/** On-screen button of a system: libretro joypad bit, label, and where it sits in the pad layout. */
data class PadBtn(val bit: Int, val label: String, val slot: Int)

/**
 * The systems of the Play screen. Cores are only the ones shipped inside the APK (jniLibs, extracted to
 * nativeLibraryDir) and each is checked against the SHA-256 written at build time (assets/play_cores.txt) before it is
 * loaded; the user never supplies a core. FBNeo (Neo Geo) is not in the APK.
 */
enum class Sys(val id: String, val nameRes: Int, val exts: List<String>, val extra: List<String>) {
    GBA("gba", R.string.sys_gba, listOf("gba"), emptyList()),
    GB("gb", R.string.name_gb, listOf("gb", "gbc"), emptyList()),
    NES("nes", R.string.name_nes, listOf("nes", "fds", "unf", "unif"), listOf("libfceumm_libretro.so")),
    SNES("snes", R.string.name_snes, listOf("smc", "sfc", "swc", "fig", "bs", "st"), listOf("libsnes9x_libretro.so")),
    NEOGEO("neogeo", R.string.name_neo, listOf("zip", "neo"), listOf("libfbneo_libretro.so"));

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

/** Where the cores live and whether they are the ones this build shipped (SHA-256 list written by tools/build_android.sh). */
object Cores {
    private val verified = HashSet<String>()

    fun dir(ctx: Context) = File(ctx.applicationInfo.nativeLibraryDir)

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

    /**
     * absolute path of the core when it is shipped in the APK and byte-identical to the build's list, with its stock
     * core (lock cores). null otherwise: [reason] tells why.
     */
    fun resolve(ctx: Context, s: Sys, reason: (String) -> Unit = {}): String? {
        val core = File(dir(ctx), s.coreLib(ctx))
        val need = listOf(core) + s.extra.map { File(dir(ctx), it) }
        val exp = expected(ctx)
        for (f in need) {
            if (!f.isFile) { reason(f.name); return null }
            val want = exp[f.name]
            if (want == null) { reason(f.name); return null }
            if (f.absolutePath in verified) continue
            if (sha(f) != want) { reason(f.name); return null }
            verified += f.absolutePath
        }
        return core.absolutePath
    }

    /** Neo Geo core: not in the APK. TODO(v0.3.x): download it from the official PixelTether releases (about 30 MB
     *  compressed, 81 MB installed), verify it against the release list, keep it in filesDir/cores next to a copy of the
     *  Neo Geo link core (the link core looks for its stock core in its own directory); no download code yet. */
    @Suppress("UNUSED_PARAMETER")
    fun neoGeoAvailable(ctx: Context): Boolean = false
}
