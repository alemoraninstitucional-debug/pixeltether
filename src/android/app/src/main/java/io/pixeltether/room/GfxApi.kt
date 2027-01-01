package io.pixeltether.room

import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import java.io.File
import java.util.concurrent.TimeUnit

/**
 * What draws N64 and PS1: there are two cores of each, one on Vulkan and one on OpenGL ES, and Settings > Graphics picks.
 * Automatic asks the phone once (libptvk_probe.so, a program of its own, so that a driver that crashes takes only that with
 * it): it draws a picture with Vulkan and compares it. Right = Vulkan, else OpenGL; and where it draws without depth clamp or
 * clip distances, which the N64 emulator has to have, N64 is on OpenGL and PS1 on Vulkan. A Vulkan game that ended the app before it
 * had drawn for a moment also turns Automatic to OpenGL. Both answers hold until the phone's system or the app changes.
 */
object GfxApi {
    const val AUTO = 0; const val VULKAN = 1; const val OPENGL = 2
    private const val PROBE = "libptvk_probe.so"
    private const val NOT_ASKED = -1
    /** what the test returns */
    private const val RIGHT = 0; private const val CPU_ONLY = 5; private const val NOT_N64 = 6

    private fun prefs(c: Context) = c.getSharedPreferences("gfx", Context.MODE_PRIVATE)
    private fun key() = "${BuildConfig.VERSION_CODE} ${Build.FINGERPRINT}"

    fun setting(c: Context) = prefs(c).getInt("api", AUTO)
    /** a choice by hand, or Automatic again, forgets what went wrong before */
    fun setSetting(c: Context, v: Int) { prefs(c).edit().putInt("api", v).remove("trying").remove("failed").apply() }

    fun hasVulkan(c: Context): Boolean = c.packageManager.hasSystemFeature(PackageManager.FEATURE_VULKAN_HARDWARE_VERSION)

    /** the decision itself. [probe]: what the test returned. By hand, Vulkan only needs to be able to draw the system at all */
    fun useVulkan(s: Sys, setting: Int, hasVulkan: Boolean, failed: Boolean, probe: () -> Int): Boolean {
        if (!hasVulkan || setting == OPENGL || (setting == AUTO && failed)) return false
        return when (probe()) {
            RIGHT -> true
            NOT_N64 -> s != Sys.N64
            CPU_ONLY, NOT_ASKED -> setting == VULKAN
            else -> false
        }
    }

    /** the first time it may take a few seconds: not on the UI thread (the Play screen calls it while the game is copied) */
    @Synchronized fun vulkan(c: Context, s: Sys): Boolean {
        val p = prefs(c)
        if (p.getString("trying", null) == key()) p.edit().putString("failed", key()).remove("trying").commit()
        return useVulkan(s, setting(c), hasVulkan(c), p.getString("failed", null) == key()) {
            if (p.getString("probed", null) == key()) p.getInt("probe", NOT_ASKED)
            else probe(c).also { p.edit().putString("probed", key()).putInt("probe", it).apply() }
        }
    }

    fun suffix(c: Context, s: Sys) = if (vulkan(c, s)) "vk" else "gl"

    /** true once, when Automatic has just left Vulkan because of a game that ended the app */
    fun takeFailedNotice(c: Context): Boolean {
        val p = prefs(c)
        if (setting(c) != AUTO || p.getString("failed", null) != key() || p.getString("told", null) == key()) return false
        p.edit().putString("told", key()).apply()
        return true
    }

    /** around the first moments of a Vulkan game */
    fun trying(c: Context) { prefs(c).edit().putString("trying", key()).commit() }
    fun works(c: Context) { prefs(c).edit().remove("trying").apply() }

    private fun probe(c: Context): Int {
        val f = File(c.applicationInfo.nativeLibraryDir, PROBE)
        if (!Cores.bundled(c, listOf(f))) return NOT_ASKED
        return try {
            val pr = ProcessBuilder(f.absolutePath, "--candidate", "libvulkan.so", "", "", "0").redirectErrorStream(true)
                .apply { environment()["PTVK_ASK_N64"] = "1" }.start()
            pr.outputStream.close()
            if (!pr.waitFor(8, TimeUnit.SECONDS)) { pr.destroyForcibly(); return NOT_ASKED }
            val said = pr.inputStream.bufferedReader().use { it.readText() }.trim().take(300)
            val rc = pr.exitValue()
            android.util.Log.i("PixelTetherPlay", "Vulkan test: $rc, $said")
            rc
        } catch (e: Exception) {
            android.util.Log.w("PixelTetherPlay", "Vulkan test: $e")
            NOT_ASKED
        }
    }
}

/** The N64 pad as its core wants it: buttons as a libretro pad, the C buttons as the right stick. */
object N64Pad {
    /** the C buttons on their way from the on-screen pad / gamepad to [sticks] (not libretro bits) */
    const val C_UP = 16; const val C_DOWN = 17; const val C_LEFT = 18; const val C_RIGHT = 19
    private const val DEADZONE_PCT = 12

    /** a gamepad's buttons: A = A, X = B, B = C down, Y = C left, L2 or R2 = Z (as the N64 cores map a gamepad elsewhere) */
    fun fromGamepad(mask: Int): Int {
        fun has(b: Int) = mask and (1 shl b) != 0
        var m = mask and ((1 shl GamepadMap.START) or (1 shl GamepadMap.L) or (1 shl GamepadMap.R) or (1 shl GamepadMap.R3) or
            (1 shl GamepadMap.UP) or (1 shl GamepadMap.DOWN) or (1 shl GamepadMap.LEFT) or (1 shl GamepadMap.RIGHT))
        if (has(GamepadMap.A)) m = m or (1 shl GamepadMap.B)
        if (has(GamepadMap.X)) m = m or (1 shl GamepadMap.Y)
        if (has(GamepadMap.B)) m = m or (1 shl C_DOWN)
        if (has(GamepadMap.Y)) m = m or (1 shl C_LEFT)
        if (has(GamepadMap.L2) || has(GamepadMap.R2)) m = m or (1 shl GamepadMap.L2)
        return m
    }

    private fun axis(v: Float): Long = ((if (v.isFinite()) v.coerceIn(-1f, 1f) else 0f) * 32767f).toInt().toLong() and 0xFFFF

    /** both sticks for [Frontend.setSticks]: right and down are positive; a C button in [mask] is the right one fully pushed */
    fun sticks(mask: Int, lx: Float, ly: Float, rx: Float, ry: Float): Long {
        fun has(b: Int) = mask and (1 shl b) != 0
        val (x, y) = GameCubePad.applyDeadzone(lx, ly, DEADZONE_PCT)
        val cx = if (has(C_LEFT) != has(C_RIGHT)) (if (has(C_LEFT)) -1f else 1f) else rx
        val cy = if (has(C_UP) != has(C_DOWN)) (if (has(C_UP)) -1f else 1f) else ry
        return axis(x) or (axis(y) shl 16) or (axis(cx) shl 32) or (axis(cy) shl 48)
    }
}
