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
    /** Game room ("Play on this phone" for native games): off by default, kept separate from emulated rooms. */
    fun playLocalNative(c: Context) = p(c).getBoolean("playLocalNative", false)
    fun setPlayLocalNative(c: Context, v: Boolean) = p(c).edit().putBoolean("playLocalNative", v).apply()
    fun localNativeGameId(c: Context) = p(c).getString("localNativeGameId", "") ?: ""
    fun setLocalNativeGameId(c: Context, id: String) = p(c).edit().putString("localNativeGameId", id).apply()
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

    fun roomSys(c: Context): Sys =
        Sys.of(p(c).getString("roomSys", Sys.GBA.id))?.takeIf { it.supportsRoom } ?: Sys.GBA
    fun setRoomSys(c: Context, s: Sys) = p(c).edit().putString("roomSys", s.id).apply()

    fun romUri(c: Context, s: Sys): Uri? =
        p(c).getString(if (s == Sys.GBA) "romUri" else "romUri:${s.id}", null)?.let { Uri.parse(it) }
    fun romName(c: Context, s: Sys): String =
        p(c).getString(if (s == Sys.GBA) "romName" else "romName:${s.id}", "") ?: ""
    fun setRom(c: Context, s: Sys, uri: Uri?, name: String) = p(c).edit()
        .putString(if (s == Sys.GBA) "romUri" else "romUri:${s.id}", uri?.toString())
        .putString(if (s == Sys.GBA) "romName" else "romName:${s.id}", name).apply()

    fun romUri(c: Context): Uri? = romUri(c, Sys.GBA)
    fun romName(c: Context) = romName(c, Sys.GBA)
    fun setRom(c: Context, uri: Uri?, name: String) = setRom(c, Sys.GBA, uri, name)
    fun saveUri(c: Context): Uri? = p(c).getString("saveUri", null)?.let { Uri.parse(it) }
    fun saveName(c: Context) = p(c).getString("saveName", "") ?: ""
    fun setSave(c: Context, uri: Uri?, name: String) = p(c).edit().putString("saveUri", uri?.toString())
        .putString("saveName", name).apply()
    /** the user's PixelTether folder (persisted tree grant): saves/<ROM>.srm and roms/ */
    fun folderUri(c: Context): Uri? = p(c).getString("folderUri", null)?.let { Uri.parse(it) }
    fun setFolder(c: Context, uri: Uri?) = p(c).edit().putString("folderUri", uri?.toString()).apply()
}
