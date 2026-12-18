package io.pixeltether.room

import android.app.ActivityManager
import android.content.Context
import android.content.pm.PackageManager
import android.net.Uri
import android.opengl.EGL14
import android.opengl.EGLConfig
import android.opengl.GLES20
import android.os.Build
import android.os.StatFs
import android.provider.OpenableColumns
import android.view.KeyEvent
import java.io.File
import java.io.InputStream
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean

/** Describes a user-supplied file a native game needs (no game data is shipped or downloaded). */
data class NativeFileKind(
    val id: String,
    val labelRes: Int,
    val directExtensions: List<String>,
    val deferredExtensions: List<String> = emptyList(),
) {
    val allExtensions: List<String> get() = directExtensions + deferredExtensions
}

/** Result of validating a user-picked file for a native game (header check only; never hashes or uploads). */
sealed class NativeFileValidation {
    object Valid : NativeFileValidation()
    /** Compressed container accepted by extension; inner disc header is verified when the game starts. */
    object Deferred : NativeFileValidation()
    data class InvalidExtension(val allowed: List<String>) : NativeFileValidation()
    data class WrongHeader(val foundId: String) : NativeFileValidation()
    data class WrongVersion(val foundVersion: Int) : NativeFileValidation()
    object TooShort : NativeFileValidation()
    data class Unreadable(val detail: String) : NativeFileValidation()

    val accepted: Boolean get() = this is Valid || this is Deferred
}

/** Pure stream-based file validator so SAF picking and JVM unit tests share identical logic. */
fun interface NativeFileValidator {
    fun validate(fileName: String, openStream: () -> InputStream?): NativeFileValidation
}

/** Static registry descriptor for one native game port (Melee first; SpaghettiKart and others later). */
data class NativeGameSpec(
    val id: String,
    val nameRes: Int,
    val iconRes: Int,
    val fileKinds: List<NativeFileKind>,
    val validator: NativeFileValidator,
    val padLayoutId: String,
    val maxPlayers: Int,
    val padBytes: Int,
    /** The game's library, shipped inside the APK as lib<name>.so (jniLibs/arm64-v8a) and loaded by name. */
    val moduleLibName: String,
) {
    /** Name for System.loadLibrary / SDLActivity.getLibraries ("libmelee.so" -> "melee"). */
    val libraryName: String get() = moduleLibName.removePrefix("lib").removeSuffix(".so")
}

/**
 * Melee US 1.02 disc image validator:
 *  - .iso / .gcm: reads ONLY the first 8 bytes; bytes 0..5 must be "GALE01" (US) and byte 7 must be 0x02 (1.02).
 *  - .ciso / .rvz: accepted by extension and flagged "checked when the game starts" (compressed containers).
 * Never hashes, copies or uploads the disc image.
 */
object MeleeDiscValidator : NativeFileValidator {
    val DIRECT_EXTS = listOf("iso", "gcm")
    val DEFERRED_EXTS = listOf("ciso", "rvz")
    val ALL_EXTS = DIRECT_EXTS + DEFERRED_EXTS
    private val EXPECTED_ID = byteArrayOf(
        'G'.code.toByte(), 'A'.code.toByte(), 'L'.code.toByte(),
        'E'.code.toByte(), '0'.code.toByte(), '1'.code.toByte()
    )
    const val EXPECTED_VERSION = 0x02
    const val HEADER_READ_BYTES = 8

    override fun validate(fileName: String, openStream: () -> InputStream?): NativeFileValidation {
        val ext = fileName.substringAfterLast('.', "").lowercase(Locale.ROOT)
        if (ext.isEmpty() || ext == fileName.lowercase(Locale.ROOT)) {
            return NativeFileValidation.InvalidExtension(ALL_EXTS)
        }
        if (ext in DEFERRED_EXTS) return NativeFileValidation.Deferred
        if (ext !in DIRECT_EXTS) return NativeFileValidation.InvalidExtension(ALL_EXTS)

        val header = ByteArray(HEADER_READ_BYTES)
        var total = 0
        try {
            val stream = openStream() ?: return NativeFileValidation.Unreadable("cannot open file")
            stream.use { inp ->
                while (total < HEADER_READ_BYTES) {
                    val n = inp.read(header, total, HEADER_READ_BYTES - total)
                    if (n <= 0) break
                    total += n
                }
            }
        } catch (e: Exception) {
            return NativeFileValidation.Unreadable(e.message?.takeIf { it.isNotBlank() } ?: e.javaClass.simpleName)
        }
        if (total < HEADER_READ_BYTES) return NativeFileValidation.TooShort

        var idMatch = true
        for (i in 0 until 6) {
            if (header[i] != EXPECTED_ID[i]) {
                idMatch = false
                break
            }
        }
        if (!idMatch) {
            val shown = buildString(6) {
                for (i in 0 until 6) {
                    val c = header[i].toInt() and 0xFF
                    append(if (c in 0x20..0x7E) c.toChar() else '?')
                }
            }
            return NativeFileValidation.WrongHeader(shown)
        }

        val ver = header[7].toInt() and 0xFF
        if (ver != EXPECTED_VERSION) return NativeFileValidation.WrongVersion(ver)
        return NativeFileValidation.Valid
    }
}

/**
 * Melee render & stick settings, stored in SharedPreferences and exported to the native module using the exact
 * same PT_MELEE_* environment variable names and values as the console pre-launch menu (ui/melee_menu.py).
 */
data class MeleeSettings(
    val screen: String = SCREEN_ORIGINAL,
    val perf: String = PERF_AUTO,
    val deadzone: Int = DEFAULT_DEADZONE,
    val showFps: Boolean = false,
) {
    fun sanitized(): MeleeSettings = MeleeSettings(
        screen = if (screen in SCREENS) screen else SCREEN_ORIGINAL,
        perf = if (perf in PERFS) perf else PERF_AUTO,
        deadzone = deadzone.coerceIn(MIN_DEADZONE, MAX_DEADZONE),
        showFps = showFps,
    )

    /** Builds the PT_MELEE_* (and room-mode MELEE_ONLINE_* / PT_MELEE_ROOM*) environment variable pairs. */
    fun toEnv(
        mode: String = MODE_SOLO,
        roomHost: String? = null,
        roomPort: Int = DEFAULT_ROOM_PORT,
        roomSid: String? = null,
        roomKey: String? = null,
    ): Map<String, String> {
        val s = sanitized()
        val m = if (mode == MODE_ROOM) MODE_ROOM else MODE_SOLO
        val env = LinkedHashMap<String, String>()
        env["PT_MELEE_MODE"] = m
        env["PT_MELEE_SCREEN"] = s.screen
        env["PT_MELEE_PERF"] = s.perf
        env["PT_MELEE_DEADZONE"] = s.deadzone.toString()
        env["PT_MELEE_SHOW_FPS"] = if (s.showFps) "1" else "0"
        if (m == MODE_ROOM) {
            env["MELEE_ONLINE_ROLE"] = "room"
            if (!roomHost.isNullOrBlank() && roomPort > 0) {
                env["PT_MELEE_ROOM"] = "$roomHost:$roomPort"
            }
            if (!roomSid.isNullOrBlank()) {
                env["PT_MELEE_ROOM_SID"] = roomSid
            }
            if (!roomKey.isNullOrBlank()) {
                env["PT_MELEE_ROOM_KEY"] = roomKey
            }
        }
        return env
    }

    companion object {
        const val MODE_SOLO = "solo"
        const val MODE_ROOM = "room"
        const val SCREEN_ORIGINAL = "original"
        const val SCREEN_ADAPTIVE = "adaptive"
        const val PERF_AUTO = "auto"
        const val PERF_QUALITY = "quality"
        const val PERF_PERFORMANCE = "performance"
        const val MIN_DEADZONE = 0
        const val MAX_DEADZONE = 30
        const val DEFAULT_DEADZONE = 10
        const val DEFAULT_ROOM_PORT = 47775

        val SCREENS = listOf(SCREEN_ORIGINAL, SCREEN_ADAPTIVE)
        val PERFS = listOf(PERF_AUTO, PERF_QUALITY, PERF_PERFORMANCE)
    }
}

/**
 * Hardware GPU capability probe for native games (NATIVE-GAMES.md: GPU always, never a software renderer).
 * Requires at least OpenGL ES 3.1 (0x00030001) and refuses known CPU/software renderers (SwiftShader, llvmpipe).
 */
object GpuCheck {
    const val GLES_3_1 = 0x00030001
    private const val EGL_OPENGL_ES3_BIT_KHR = 0x0040
    private val SOFTWARE_TOKENS = listOf("swiftshader", "llvmpipe", "softpipe", "swrast", "software renderer")

    data class Result(
        val supported: Boolean,
        val glesVersion: String,
        val hasVulkan: Boolean,
        val renderer: String,
        val vendor: String,
        val softwareOnly: Boolean,
    ) {
        val summary: String
            get() {
                val api = if (hasVulkan) "Vulkan + GLES $glesVersion" else "GLES $glesVersion"
                return if (renderer.isNotEmpty()) "$api ($renderer)" else api
            }
    }

    fun isGles31Supported(reqGlEsVersion: Int): Boolean = reqGlEsVersion >= GLES_3_1

    fun formatGlEsVersion(reqGlEsVersion: Int): String {
        val major = (reqGlEsVersion ushr 16) and 0xFFFF
        val minor = reqGlEsVersion and 0xFFFF
        return "$major.$minor"
    }

    fun isSoftwareRenderer(renderer: String?): Boolean {
        if (renderer.isNullOrBlank()) return false
        val low = renderer.lowercase(Locale.ROOT)
        return SOFTWARE_TOKENS.any { it in low }
    }

    fun probe(ctx: Context): Result {
        val am = ctx.getSystemService(Context.ACTIVITY_SERVICE) as? ActivityManager
        val reqVer = am?.deviceConfigurationInfo?.reqGlEsVersion ?: 0
        val verStr = formatGlEsVersion(reqVer)
        val hasVulkan = ctx.packageManager.hasSystemFeature(PackageManager.FEATURE_VULKAN_HARDWARE_LEVEL)
        if (!isGles31Supported(reqVer)) {
            return Result(
                supported = false,
                glesVersion = verStr,
                hasVulkan = hasVulkan,
                renderer = "",
                vendor = "",
                softwareOnly = false,
            )
        }
        val (renderer, vendor, eglEs3Ok) = probeEgl31()
        val sw = isSoftwareRenderer(renderer)
        val ok = eglEs3Ok && !sw
        return Result(
            supported = ok,
            glesVersion = verStr,
            hasVulkan = hasVulkan,
            renderer = renderer,
            vendor = vendor,
            softwareOnly = sw,
        )
    }

    /** Creates a temporary 1x1 EGL ES3 pbuffer to confirm a GLES 3.1 context and read GL_RENDERER/GL_VENDOR. */
    private fun probeEgl31(): Triple<String, String, Boolean> {
        var display = EGL14.EGL_NO_DISPLAY
        var surface = EGL14.EGL_NO_SURFACE
        var context = EGL14.EGL_NO_CONTEXT
        try {
            display = EGL14.eglGetDisplay(EGL14.EGL_DEFAULT_DISPLAY)
            if (display == EGL14.EGL_NO_DISPLAY) return Triple("", "", false)
            val vers = IntArray(2)
            if (!EGL14.eglInitialize(display, vers, 0, vers, 1)) return Triple("", "", false)
            val cfgAttrs = intArrayOf(
                EGL14.EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT_KHR,
                EGL14.EGL_SURFACE_TYPE, EGL14.EGL_PBUFFER_BIT,
                EGL14.EGL_RED_SIZE, 8,
                EGL14.EGL_GREEN_SIZE, 8,
                EGL14.EGL_BLUE_SIZE, 8,
                EGL14.EGL_NONE
            )
            val configs = arrayOfNulls<EGLConfig>(1)
            val numCfg = IntArray(1)
            if (!EGL14.eglChooseConfig(display, cfgAttrs, 0, configs, 0, 1, numCfg, 0) || numCfg[0] <= 0) {
                return Triple("", "", false)
            }
            val config = configs[0] ?: return Triple("", "", false)
            val ctxAttrs = intArrayOf(
                EGL14.EGL_CONTEXT_CLIENT_VERSION, 3,
                EGL14.EGL_NONE
            )
            context = EGL14.eglCreateContext(display, config, EGL14.EGL_NO_CONTEXT, ctxAttrs, 0)
            if (context == EGL14.EGL_NO_CONTEXT) return Triple("", "", false)
            val pbAttrs = intArrayOf(EGL14.EGL_WIDTH, 1, EGL14.EGL_HEIGHT, 1, EGL14.EGL_NONE)
            surface = EGL14.eglCreatePbufferSurface(display, config, pbAttrs, 0)
            if (surface == EGL14.EGL_NO_SURFACE) return Triple("", "", false)
            if (!EGL14.eglMakeCurrent(display, surface, surface, context)) return Triple("", "", false)
            val renderer = GLES20.glGetString(GLES20.GL_RENDERER).orEmpty()
            val vendor = GLES20.glGetString(GLES20.GL_VENDOR).orEmpty()
            return Triple(renderer, vendor, true)
        } catch (_: Throwable) {
            return Triple("", "", false)
        } finally {
            if (display != EGL14.EGL_NO_DISPLAY) {
                try {
                    EGL14.eglMakeCurrent(display, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_SURFACE, EGL14.EGL_NO_CONTEXT)
                    if (surface != EGL14.EGL_NO_SURFACE) EGL14.eglDestroySurface(display, surface)
                    if (context != EGL14.EGL_NO_CONTEXT) EGL14.eglDestroyContext(display, context)
                    EGL14.eglTerminate(display)
                } catch (_: Throwable) {}
            }
        }
    }
}

/**
 * Registry and storage contract for native Android game modules.
 *
 * A module's library (libmelee.so) ships INSIDE the APK as a normal jniLib (arm64-v8a) and is loaded by name from the
 * app's native library directory: no code is ever loaded from writable storage. "Module installed" therefore only
 * means "this phone runs the arm64-v8a build". The writable folder `filesDir/native/<id>/` holds data only (memory
 * cards, settings, pipeline cache, the optional private copy of the disc).
 * User game files stay at their SAF URI with persisted read permission unless the user explicitly chooses
 * "Copy into the app" for speed (copied into `filesDir/native/<id>/disc/` with free-space check and progress).
 */
object NativeGames {
    private const val PREFS = "native_games"
    const val COPY_MARGIN_BYTES = 64L * 1024 * 1024
    const val COPY_UNKNOWN_MIN_FREE = 256L * 1024 * 1024

    val MELEE = NativeGameSpec(
        id = "melee",
        nameRes = R.string.ng_melee_name,
        iconRes = R.drawable.ic_ng_melee,
        fileKinds = listOf(
            NativeFileKind(
                id = "disc",
                labelRes = R.string.ng_file_disc,
                directExtensions = MeleeDiscValidator.DIRECT_EXTS,
                deferredExtensions = MeleeDiscValidator.DEFERRED_EXTS,
            )
        ),
        validator = MeleeDiscValidator,
        padLayoutId = PadLayouts.LAYOUT_GAMECUBE,
        maxPlayers = 4,
        padBytes = GameCubePad.PAD_BYTES,
        moduleLibName = "libmelee.so",
    )

    /** All registered native games in display order. */
    val all: List<NativeGameSpec> = listOf(MELEE)

    fun of(id: String?): NativeGameSpec? = if (id.isNullOrEmpty()) null else all.firstOrNull { it.id == id }

    private fun prefs(c: Context) = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    // ---- Data folder: files/native/<id>/ (data, disc copy); the library itself is in the APK

    fun moduleDir(c: Context, gameId: String): File = File(c.filesDir, "native/$gameId")

    fun dataDir(c: Context, gameId: String): File = File(moduleDir(c, gameId), "data")

    fun cacheDir(c: Context, gameId: String): File = File(c.cacheDir, "native/$gameId")

    const val MODULE_ABI = "arm64-v8a"

    /** Pure: the APK carries the game's library for arm64-v8a only. */
    fun moduleAbiSupported(supportedAbis: Array<String>): Boolean = supportedAbis.contains(MODULE_ABI)

    fun isModuleInstalled(@Suppress("UNUSED_PARAMETER") c: Context, @Suppress("UNUSED_PARAMETER") game: NativeGameSpec): Boolean =
        moduleAbiSupported(Build.SUPPORTED_ABIS)

    // ---- Picked file state (SAF URI + optional private copy)

    fun fileUri(c: Context, gameId: String): Uri? =
        prefs(c).getString("uri:$gameId", null)?.takeIf { it.isNotBlank() }?.let { Uri.parse(it) }

    fun fileName(c: Context, gameId: String): String =
        prefs(c).getString("name:$gameId", "") ?: ""

    fun isFileDeferred(c: Context, gameId: String): Boolean =
        prefs(c).getBoolean("deferred:$gameId", false)

    fun localCopyFile(c: Context, gameId: String): File? {
        val path = prefs(c).getString("local_copy:$gameId", null)?.takeIf { it.isNotBlank() } ?: return null
        val f = File(path)
        return if (f.isFile && f.length() > 0L) f else null
    }

    fun isFileSet(c: Context, gameId: String): Boolean =
        localCopyFile(c, gameId) != null || fileUri(c, gameId) != null

    /** True only when both the user's game file is set AND the native module library is installed. */
    fun isReady(c: Context, game: NativeGameSpec): Boolean =
        isFileSet(c, game.id) && isModuleInstalled(c, game)

    fun readyGames(c: Context): List<NativeGameSpec> = all.filter { isReady(c, it) }

    fun readyGameById(c: Context, id: String?): NativeGameSpec? = of(id)?.takeIf { isReady(c, it) }

    fun setPickedFile(c: Context, gameId: String, uri: Uri, displayName: String, deferred: Boolean) {
        val prevUri = prefs(c).getString("uri:$gameId", null)
        if (prevUri != uri.toString()) {
            clearLocalCopy(c, gameId)
        }
        prefs(c).edit()
            .putString("uri:$gameId", uri.toString())
            .putString("name:$gameId", displayName)
            .putBoolean("deferred:$gameId", deferred)
            .apply()
    }

    fun clearLocalCopy(c: Context, gameId: String) {
        val oldPath = prefs(c).getString("local_copy:$gameId", null)
        if (!oldPath.isNullOrBlank()) {
            try { File(oldPath).delete() } catch (_: Exception) {}
        }
        val discDir = File(moduleDir(c, gameId), "disc")
        if (discDir.isDirectory) {
            discDir.listFiles()?.forEach { try { it.delete() } catch (_: Exception) {} }
        }
        prefs(c).edit().remove("local_copy:$gameId").apply()
    }

    /** Validates a SAF URI using [game]'s validator (reads at most the header bytes; never uploads or hashes). */
    fun validateUri(c: Context, game: NativeGameSpec, uri: Uri, displayName: String): NativeFileValidation =
        game.validator.validate(displayName) {
            c.contentResolver.openInputStream(uri)
        }

    // ---- Per-native-game controller input choice (remembered)

    fun inputMode(c: Context, gameId: String): Int {
        val p = prefs(c)
        val key = "input:$gameId"
        return if (p.contains(key)) p.getInt(key, RoomPrefs.IN_AUTO) else RoomPrefs.input(c)
    }

    fun setInputMode(c: Context, gameId: String, mode: Int) {
        prefs(c).edit().putInt("input:$gameId", mode).apply()
    }

    // ---- Melee settings (screen, perf, deadzone, show FPS)

    fun loadMeleeSettings(c: Context): MeleeSettings {
        val p = prefs(c)
        return MeleeSettings(
            screen = p.getString("melee:screen", MeleeSettings.SCREEN_ORIGINAL) ?: MeleeSettings.SCREEN_ORIGINAL,
            perf = p.getString("melee:perf", MeleeSettings.PERF_AUTO) ?: MeleeSettings.PERF_AUTO,
            deadzone = p.getInt("melee:deadzone", MeleeSettings.DEFAULT_DEADZONE),
            showFps = p.getBoolean("melee:show_fps", false),
        ).sanitized()
    }

    fun saveMeleeSettings(c: Context, settings: MeleeSettings) {
        val s = settings.sanitized()
        prefs(c).edit()
            .putString("melee:screen", s.screen)
            .putString("melee:perf", s.perf)
            .putInt("melee:deadzone", s.deadzone)
            .putBoolean("melee:show_fps", s.showFps)
            .apply()
    }

    // ---- Optional "Copy into the app" with free-space check and progress

    sealed class CopyResult {
        data class Success(val file: File) : CopyResult()
        object Cancelled : CopyResult()
        data class InsufficientSpace(val neededBytes: Long, val availableBytes: Long) : CopyResult()
        data class Failed(val detail: String) : CopyResult()
    }

    fun hasEnoughSpace(fileSizeBytes: Long, availableBytes: Long, marginBytes: Long = COPY_MARGIN_BYTES): Boolean {
        if (availableBytes <= 0L) return false
        val required = if (fileSizeBytes > 0L) fileSizeBytes + marginBytes else COPY_UNKNOWN_MIN_FREE
        return availableBytes >= required
    }

    fun queryUriSize(c: Context, uri: Uri): Long {
        try {
            c.contentResolver.query(uri, arrayOf(OpenableColumns.SIZE), null, null, null)?.use { cur ->
                if (cur.moveToFirst() && !cur.isNull(0)) {
                    val sz = cur.getLong(0)
                    if (sz > 0L) return sz
                }
            }
        } catch (_: Exception) {}
        try {
            c.contentResolver.openFileDescriptor(uri, "r")?.use { pfd ->
                if (pfd.statSize > 0L) return pfd.statSize
            }
        } catch (_: Exception) {}
        return -1L
    }

    private fun safeFileName(raw: String): String =
        raw.replace(Regex("[^A-Za-z0-9._-]"), "_").take(80).ifEmpty { "disc.iso" }

    /**
     * Copies the picked SAF disc image into app-private storage (`files/native/<id>/disc/<name>`) for faster random
     * reads. Checks available space first, writes to a `.part` file with progress, and cleans up on cancel/error.
     */
    fun copyDiscToApp(
        c: Context,
        gameId: String,
        uri: Uri,
        displayName: String,
        cancel: AtomicBoolean,
        onProgress: (copiedBytes: Long, totalBytes: Long) -> Unit,
    ): CopyResult {
        val discDir = File(moduleDir(c, gameId), "disc").apply { mkdirs() }
        val totalSize = queryUriSize(c, uri)
        val avail = try { StatFs(discDir.absolutePath).availableBytes } catch (_: Exception) { -1L }
        if (avail >= 0L && !hasEnoughSpace(totalSize, avail)) {
            val needed = if (totalSize > 0L) totalSize + COPY_MARGIN_BYTES else COPY_UNKNOWN_MIN_FREE
            return CopyResult.InsufficientSpace(needed, avail)
        }

        val dst = File(discDir, safeFileName(displayName))
        val tmp = File(dst.absolutePath + ".part")
        if (tmp.exists()) tmp.delete()
        try {
            val inp = c.contentResolver.openInputStream(uri)
                ?: return CopyResult.Failed("cannot open file")
            inp.use { src ->
                tmp.outputStream().use { out ->
                    val buf = ByteArray(256 * 1024)
                    var copied = 0L
                    var lastReportMs = 0L
                    onProgress(0L, totalSize)
                    while (true) {
                        if (cancel.get()) {
                            tmp.delete()
                            return CopyResult.Cancelled
                        }
                        val n = src.read(buf)
                        if (n <= 0) break
                        out.write(buf, 0, n)
                        copied += n
                        val now = System.currentTimeMillis()
                        if (now - lastReportMs >= 100L || (totalSize > 0L && copied >= totalSize)) {
                            lastReportMs = now
                            onProgress(copied, totalSize)
                        }
                    }
                    out.flush()
                }
            }
            if (cancel.get()) {
                tmp.delete()
                return CopyResult.Cancelled
            }
            // Remove any older disc file in discDir before moving the new one into place.
            discDir.listFiles()?.forEach { f ->
                if (f != tmp && f != dst) try { f.delete() } catch (_: Exception) {}
            }
            if (dst.exists()) dst.delete()
            if (!tmp.renameTo(dst)) {
                tmp.delete()
                return CopyResult.Failed("rename failed")
            }
            prefs(c).edit().putString("local_copy:$gameId", dst.absolutePath).apply()
            return CopyResult.Success(dst)
        } catch (e: Exception) {
            tmp.delete()
            return CopyResult.Failed(e.message?.takeIf { it.isNotBlank() } ?: e.javaClass.simpleName)
        }
    }
}

/**
 * Pure launch parameters for [NativeGameActivity], kept across game self-restarts
 * (when libmelee.so restarts itself through the app's launch activity).
 */
data class NativeGameLaunchParams(
    val gameId: String = NativeGames.MELEE.id,
    val roomMode: Boolean = false,
    val localHost: Boolean = false,
    val roomHost: String = "",
    val roomPort: Int = MeleeSettings.DEFAULT_ROOM_PORT,
    val roomName: String = "",
    val playerName: String = "",
    val extraEnv: List<String> = emptyList(),
    val arguments: List<String> = emptyList(),
)

/**
 * Pure environment builder and "KEY=VALUE" codec matching the Melee SDL3 host sample
 * (`.melee-drop/java/dev/pixeltether/nativegame/NativeGameActivity.java`).
 */
object NativeGameEnv {
    val CLEAR_BEFORE_LAUNCH = listOf(
        "MELEE_DISC",
        "MELEE_DATA_DIR",
        "MELEE_CACHE_DIR",
        "MELEE_ONLINE_ROLE",
        "PT_MELEE_ROOM",
        "PT_MELEE_ROOM_SID",
        "PT_MELEE_ROOM_KEY",
    )

    fun parseEntries(entries: Array<String>?): LinkedHashMap<String, String> {
        val out = LinkedHashMap<String, String>()
        if (entries == null) return out
        for (entry in entries) {
            val eq = entry.indexOf('=')
            if (eq <= 0) continue
            out[entry.substring(0, eq)] = entry.substring(eq + 1)
        }
        return out
    }

    fun toEntries(env: Map<String, String>): Array<String> =
        env.entries.map { "${it.key}=${it.value}" }.toTypedArray()

    fun build(
        settings: MeleeSettings,
        discPath: String?,
        dataDir: String,
        cacheDir: String,
        roomMode: Boolean,
        roomHost: String? = null,
        roomPort: Int = MeleeSettings.DEFAULT_ROOM_PORT,
        roomSid: String? = null,
        roomKey: String? = null,
        overrides: Map<String, String> = emptyMap(),
    ): LinkedHashMap<String, String> {
        val env = LinkedHashMap<String, String>()
        env.putAll(
            settings.toEnv(
                mode = if (roomMode) MeleeSettings.MODE_ROOM else MeleeSettings.MODE_SOLO,
                roomHost = if (roomMode) roomHost else null,
                roomPort = roomPort,
                roomSid = if (roomMode) roomSid else null,
                roomKey = if (roomMode) roomKey else null,
            )
        )
        if (!discPath.isNullOrBlank()) env["MELEE_DISC"] = discPath
        if (dataDir.isNotBlank()) env["MELEE_DATA_DIR"] = dataDir
        if (cacheDir.isNotBlank()) env["MELEE_CACHE_DIR"] = cacheDir
        for ((k, v) in overrides) {
            if (k.isNotBlank()) env[k] = v
        }
        return env
    }
}

/**
 * Pure mapping from the 8-byte [GameCubePad] wire state to SDL3's Android controller manager
 * virtual gamepad (6 axes: LX, LY, RX, RY, LT, RT; standard Android gamepad keycodes matching
 * Aurora's default SDL gamepad table).
 */
object GameCubeSdlMapper {
    const val VIRTUAL_DEVICE_ID = 0x50544743
    const val VIRTUAL_NAME = "PixelTether GameCube"
    const val VIRTUAL_DESC = "pixeltether-gc-virtual"
    const val BUTTON_MASK = 0x7FFF
    const val AXIS_COUNT = 6
    const val AXIS_MASK = 0x003F

    const val AXIS_LEFT_X = 0
    const val AXIS_LEFT_Y = 1
    const val AXIS_RIGHT_X = 2
    const val AXIS_RIGHT_Y = 3
    const val AXIS_TRIGGER_L = 4
    const val AXIS_TRIGGER_R = 5

    val BUTTON_MAP: List<Pair<Int, Int>> = listOf(
        GameCubePad.MASK_A to KeyEvent.KEYCODE_BUTTON_A,
        GameCubePad.MASK_B to KeyEvent.KEYCODE_BUTTON_B,
        GameCubePad.MASK_X to KeyEvent.KEYCODE_BUTTON_X,
        GameCubePad.MASK_Y to KeyEvent.KEYCODE_BUTTON_Y,
        GameCubePad.MASK_Z to KeyEvent.KEYCODE_BUTTON_R1,
        GameCubePad.MASK_START to KeyEvent.KEYCODE_BUTTON_START,
        GameCubePad.MASK_UP to KeyEvent.KEYCODE_DPAD_UP,
        GameCubePad.MASK_DOWN to KeyEvent.KEYCODE_DPAD_DOWN,
        GameCubePad.MASK_LEFT to KeyEvent.KEYCODE_DPAD_LEFT,
        GameCubePad.MASK_RIGHT to KeyEvent.KEYCODE_DPAD_RIGHT,
    )

    fun stickByteToSdl(v: Int, invert: Boolean = false): Float {
        val c = v.coerceIn(0, 255) - GameCubePad.STICK_CENTER
        val norm = if (c < 0) c / 128f else c / 127f
        val signed = if (invert) -norm else norm
        return signed.coerceIn(-1f, 1f)
    }

    fun triggerByteToSdl(v: Int, digitalPressed: Boolean): Float {
        val eff = if (digitalPressed) 255 else v.coerceIn(0, 255)
        return ((eff / 255f) * 2f - 1f).coerceIn(-1f, 1f)
    }

    fun toAxes(state: GameCubePad.State): FloatArray = floatArrayOf(
        stickByteToSdl(state.stickX, invert = false),
        stickByteToSdl(state.stickY, invert = true),
        stickByteToSdl(state.cstickX, invert = false),
        stickByteToSdl(state.cstickY, invert = true),
        triggerByteToSdl(state.triggerL, (state.buttons and GameCubePad.MASK_L) != 0),
        triggerByteToSdl(state.triggerR, (state.buttons and GameCubePad.MASK_R) != 0),
    )

    fun neutralAxes(): FloatArray = floatArrayOf(0f, 0f, 0f, 0f, -1f, -1f)
}
