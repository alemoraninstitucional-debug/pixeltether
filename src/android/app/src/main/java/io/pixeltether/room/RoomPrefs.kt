package io.pixeltether.room

import android.content.Context
import android.net.Uri

/** The remembered options of the main screen and the settings (SharedPreferences "room"). */
object RoomPrefs {
    const val Q_NORMAL = 0; const val Q_OPTIMIZED = 1; const val Q_TURBO = 2
    const val IN_ONSCREEN = 0; const val IN_PAD = 1; const val IN_AUTO = 2

    private fun p(c: Context) = c.getSharedPreferences("room", Context.MODE_PRIVATE)

    fun band5(c: Context) = p(c).getBoolean("band5", false)
    fun setBand5(c: Context, v: Boolean) = p(c).edit().putBoolean("band5", v).apply()
    fun quality(c: Context) = p(c).getInt("quality", Q_OPTIMIZED)
    fun setQuality(c: Context, v: Int) = p(c).edit().putInt("quality", v).apply()
    fun playLocal(c: Context) = p(c).getBoolean("playLocal", false)
    fun setPlayLocal(c: Context, v: Boolean) = p(c).edit().putBoolean("playLocal", v).apply()
    /** "Turn off video and audio of the background players": ON by default */
    fun bgOff(c: Context) = p(c).getBoolean("bgOff", true)
    fun setBgOff(c: Context, v: Boolean) = p(c).edit().putBoolean("bgOff", v).apply()
    fun input(c: Context) = p(c).getInt("input", IN_AUTO)
    fun setInput(c: Context, v: Int) = p(c).edit().putInt("input", v).apply()
    fun batteryAsked(c: Context) = p(c).getBoolean("batteryAsked", false)
    fun setBatteryAsked(c: Context) = p(c).edit().putBoolean("batteryAsked", true).apply()
    fun drcWarned(c: Context) = p(c).getBoolean("drcWarned", false)
    fun setDrcWarned(c: Context) = p(c).edit().putBoolean("drcWarned", true).apply()
    fun perfOverlay(c: Context) = p(c).getBoolean("perfOverlay", false)
    fun setPerfOverlay(c: Context, v: Boolean) = p(c).edit().putBoolean("perfOverlay", v).apply()

    fun romUri(c: Context): Uri? = p(c).getString("romUri", null)?.let { Uri.parse(it) }
    fun romName(c: Context) = p(c).getString("romName", "") ?: ""
    fun setRom(c: Context, uri: Uri?, name: String) = p(c).edit().putString("romUri", uri?.toString())
        .putString("romName", name).apply()
    fun saveUri(c: Context): Uri? = p(c).getString("saveUri", null)?.let { Uri.parse(it) }
    fun saveName(c: Context) = p(c).getString("saveName", "") ?: ""
    fun setSave(c: Context, uri: Uri?, name: String) = p(c).edit().putString("saveUri", uri?.toString())
        .putString("saveName", name).apply()
    /** the user's PixelTether folder (persisted tree grant): saves/<ROM>.srm and roms/ */
    fun folderUri(c: Context): Uri? = p(c).getString("folderUri", null)?.let { Uri.parse(it) }
    fun setFolder(c: Context, uri: Uri?) = p(c).edit().putString("folderUri", uri?.toString()).apply()
}
