package io.pixeltether.room

import android.content.Intent
import android.os.Bundle
import android.widget.RadioGroup
import com.google.android.material.button.MaterialButton

/** Controls input mode (on-screen / native gamepad / auto), controller configuration, battery help. */
class SettingsActivity : PadActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_settings)
        val g = findViewById<RadioGroup>(R.id.inputGroup)
        g.check(when (RoomPrefs.input(this)) {
            RoomPrefs.IN_ONSCREEN -> R.id.inOnscreen; RoomPrefs.IN_PAD -> R.id.inPad; else -> R.id.inAuto
        })
        g.setOnCheckedChangeListener { _, id ->
            RoomPrefs.setInput(this, when (id) {
                R.id.inOnscreen -> RoomPrefs.IN_ONSCREEN; R.id.inPad -> RoomPrefs.IN_PAD; else -> RoomPrefs.IN_AUTO
            })
        }
        findViewById<MaterialButton>(R.id.configure).setOnClickListener {
            startActivity(Intent(this, ControlsActivity::class.java))
        }
        findViewById<MaterialButton>(R.id.editOnscreen).setOnClickListener {
            val i = Intent(this, PadEditorActivity::class.java)
            intent.getStringExtra(PadEditorActivity.EXTRA_SYS)?.let { s -> i.putExtra(PadEditorActivity.EXTRA_SYS, s) }
            startActivity(i)
        }
        findViewById<MaterialButton>(R.id.battery).setOnClickListener { Preflight.batteryStep(this, true) {} }
        findViewById<MaterialButton>(R.id.shareRec).setOnClickListener {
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
        findViewById<MaterialButton>(R.id.shareLog).setOnClickListener {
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
        findViewById<android.view.View>(R.id.inAuto).requestFocus()
    }
}
