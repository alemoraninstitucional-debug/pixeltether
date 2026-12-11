package io.pixeltether.room

import android.content.Context
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Phone-side room log (server events: delay switches, waits, ends, errors, app lifecycle), kept in the app's own
 * storage, capped at MAX bytes and rotated once, shared only when the user taps "Share room log". No keys, no
 * game data: the lines are the same texts the server already shows or logs. */
object RoomLog {
    private const val MAX = 256L * 1024
    private val fmt = SimpleDateFormat("yyyy-MM-dd HH:mm:ss.SSS", Locale.US)

    private fun file(ctx: Context) = File(ctx.filesDir, "room.log")

    @Synchronized
    fun add(ctx: Context, what: String) {
        try {
            val f = file(ctx)
            if (f.length() > MAX) f.renameTo(File(ctx.filesDir, "room.log.1"))
            f.appendText(fmt.format(Date()) + " " + what.replace('\n', ' ').take(400) + "\n")
        } catch (_: Exception) {}
    }

    /** the newest lines, oldest first (at most ~60 KB: a share intent carries text, not a file) */
    @Synchronized
    fun tail(ctx: Context): String {
        val parts = listOf(File(ctx.filesDir, "room.log.1"), file(ctx)).filter { it.isFile }
        val all = try { parts.joinToString("") { it.readText() } } catch (_: Exception) { "" }
        return if (all.length > 60_000) all.substring(all.length - 60_000) else all
    }
}
