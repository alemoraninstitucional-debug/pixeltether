package io.pixeltether.room

import android.content.Intent
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.os.Bundle
import android.util.TypedValue
import android.view.View
import androidx.core.content.ContextCompat
import com.google.android.material.card.MaterialCardView

/** Controls input mode (on-screen / native gamepad / auto), controller configuration, battery help. */
class SettingsActivity : PadActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_settings)
        fitTiles()

        val tv = TypedValue()
        val primaryColor = if (theme.resolveAttribute(androidx.appcompat.R.attr.colorPrimary, tv, true)) tv.data
                           else 0xFF9D8CF0.toInt()
        val checkedStroke = ColorStateList.valueOf(primaryColor)
        val defaultStroke = ContextCompat.getColorStateList(this, R.color.tile_stroke)

        val inputs = listOf(
            Triple(findViewById<MaterialCardView>(R.id.inOnscreen), RoomPrefs.IN_ONSCREEN, getString(R.string.input_onscreen)),
            Triple(findViewById<MaterialCardView>(R.id.inPad), RoomPrefs.IN_PAD, getString(R.string.input_pad)),
            Triple(findViewById<MaterialCardView>(R.id.inAuto), RoomPrefs.IN_AUTO, getString(R.string.input_auto))
        )
        fun renderInput(selected: Int) {
            for ((card, mode, label) in inputs) {
                val checked = mode == selected
                Tiles.setTitle(card, if (checked) "✓ $label" else label)
                if (checked) card.setStrokeColor(checkedStroke)
                else if (defaultStroke != null) card.setStrokeColor(defaultStroke)
            }
        }
        renderInput(RoomPrefs.input(this))
        for ((card, mode, _) in inputs) {
            card.setOnClickListener {
                RoomPrefs.setInput(this, mode)
                renderInput(mode)
            }
        }

        findViewById<View>(R.id.configure).setOnClickListener {
            startActivity(Intent(this, ControlsActivity::class.java))
        }
        findViewById<View>(R.id.editOnscreen).setOnClickListener {
            val i = Intent(this, PadEditorActivity::class.java)
            intent.getStringExtra(PadEditorActivity.EXTRA_SYS)?.let { s -> i.putExtra(PadEditorActivity.EXTRA_SYS, s) }
            startActivity(i)
        }
        findViewById<View>(R.id.battery).setOnClickListener { Preflight.batteryStep(this, true) {} }
        findViewById<View>(R.id.shareRec).setOnClickListener {
            // the server writes <room dir>/link.rec for every game; a copy goes to cache/share/ (the only folder the
            // FileProvider exposes) and is sent as a file
            // + link-resync.rec: the last game that needed repeated resyncs, kept apart by the room server
            val room = RoomService.roomDir(this)
            val srcs = listOf("link.rec" to "pixeltether-link.rec", "link-resync.rec" to "pixeltether-link-resync.rec")
                .map { (n, out) -> java.io.File(room, n) to out }.filter { it.first.isFile && it.first.length() >= 24 }
            if (srcs.isEmpty()) {
                android.widget.Toast.makeText(this, R.string.rec_empty, android.widget.Toast.LENGTH_LONG).show()
                return@setOnClickListener
            }
            try {
                val dir = java.io.File(cacheDir, "share").apply { mkdirs() }
                val uris = ArrayList<android.net.Uri>()
                for ((src, name) in srcs) {
                    val out = java.io.File(dir, name)
                    src.copyTo(out, overwrite = true)
                    uris.add(androidx.core.content.FileProvider.getUriForFile(this, "io.pixeltether.room.share", out))
                }
                val i = (if (uris.size == 1) android.content.Intent(android.content.Intent.ACTION_SEND)
                            .putExtra(android.content.Intent.EXTRA_STREAM, uris[0])
                         else android.content.Intent(android.content.Intent.ACTION_SEND_MULTIPLE)
                            .putParcelableArrayListExtra(android.content.Intent.EXTRA_STREAM, uris))
                    .setType("application/octet-stream")
                    .addFlags(android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION)
                startActivity(android.content.Intent.createChooser(i, getString(R.string.rec_share)))
            } catch (_: Exception) {
                android.widget.Toast.makeText(this, R.string.rec_empty, android.widget.Toast.LENGTH_LONG).show()
            }
        }
        findViewById<View>(R.id.shareLog).setOnClickListener {
            // as a FILE: apps cut a long shared text (field: pasted logs always ended mid-line, the newest part lost)
            val txt = RoomLog.tail(this).ifEmpty { getString(R.string.log_empty) }
            val i = android.content.Intent(android.content.Intent.ACTION_SEND).setType("text/plain")
                .putExtra(android.content.Intent.EXTRA_SUBJECT, "PixelTether Room log")
            try {
                val out = java.io.File(java.io.File(cacheDir, "share").apply { mkdirs() }, "pixeltether-room-log.txt")
                out.writeText(txt)
                i.putExtra(android.content.Intent.EXTRA_STREAM,
                    androidx.core.content.FileProvider.getUriForFile(this, "io.pixeltether.room.share", out))
                    .addFlags(android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION)
            } catch (_: Exception) {
                i.putExtra(android.content.Intent.EXTRA_TEXT, txt)
            }
            try { startActivity(android.content.Intent.createChooser(i, getString(R.string.log_share))) } catch (_: Exception) {}
        }
        findViewById<View>(R.id.inOnscreen).requestFocus()
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        fitTiles()
    }

    private fun fitTiles() {
        Tiles.fitIcons(findViewById(R.id.inputGroup))
        Tiles.fitIcons(findViewById(R.id.settingsActions))
    }
}
