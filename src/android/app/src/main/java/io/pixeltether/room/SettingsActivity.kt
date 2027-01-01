package io.pixeltether.room

import android.content.Intent
import android.content.res.Configuration
import android.os.Bundle
import android.view.View
import com.google.android.material.card.MaterialCardView

/** Controls input mode (on-screen / native gamepad / auto), controller configuration, battery help. */
class SettingsActivity : PadActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_settings)
        fitTiles()

        val inputs = listOf(
            Triple(findViewById<MaterialCardView>(R.id.inOnscreen), RoomPrefs.IN_ONSCREEN, getString(R.string.input_onscreen)),
            Triple(findViewById<MaterialCardView>(R.id.inPad), RoomPrefs.IN_PAD, getString(R.string.input_pad)),
            Triple(findViewById<MaterialCardView>(R.id.inAuto), RoomPrefs.IN_AUTO, getString(R.string.input_auto))
        )
        fun renderInput(selected: Int) {
            for ((card, mode, label) in inputs) {
                val checked = mode == selected
                Tiles.setTitle(card, if (checked) "✓ $label" else label)
                card.isSelected = checked
            }
        }
        renderInput(RoomPrefs.input(this))
        for ((card, mode, _) in inputs) {
            card.setOnClickListener {
                RoomPrefs.setInput(this, mode)
                renderInput(mode)
            }
        }

        val gfxGroup = findViewById<TileGrid>(R.id.gfxGroup)
        val apis = listOf(
            Triple(GfxApi.AUTO, R.drawable.ic_tile_settings, R.string.gfx_auto),
            Triple(GfxApi.VULKAN, R.drawable.ic_tile_perf, R.string.gfx_vulkan),
            Triple(GfxApi.OPENGL, R.drawable.ic_tile_cores, R.string.gfx_opengl)
        )
        val apiTiles = ArrayList<MaterialCardView>()
        val gfxNote = findViewById<android.widget.TextView>(R.id.gfxNote)
        fun renderApi() {
            val vk = GfxApi.hasVulkan(this)
            val cur = GfxApi.setting(this)
            for ((i, a) in apis.withIndex()) {
                val label = getString(a.third)
                Tiles.setTitle(apiTiles[i], if (a.first == cur) "✓ $label" else label)
                apiTiles[i].isSelected = a.first == cur
                Tiles.setEnabled(apiTiles[i], a.first != GfxApi.VULKAN || vk)
            }
            if (!vk) { gfxNote.setText(R.string.gfx_note_none); return }
            gfxNote.setText(R.string.gfx_note)
            Thread {                                         // the first time it tests the phone
                val (n64, psx) = listOf(Sys.N64, Sys.PSX).map { getString(if (GfxApi.vulkan(applicationContext, it)) R.string.gfx_vulkan else R.string.gfx_opengl) }
                runOnUiThread {
                    if (!isDestroyed && GfxApi.setting(this) == cur) gfxNote.text = getString(R.string.gfx_note_used, n64, psx) + " " + getString(R.string.gfx_note)
                }
            }.start()
        }
        for (a in apis) {
            val t = Tiles.make(this, a.second, getString(a.third), "") { GfxApi.setSetting(this, a.first); renderApi() }
            apiTiles += t
            gfxGroup.addView(t)
        }
        renderApi()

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
        val dp = resources.displayMetrics.density
        val sidePad = ((if (resources.configuration.screenWidthDp >= 840) 32 else 16) * dp).toInt()
        val padV = (16 * dp).toInt()
        findViewById<View>(R.id.settingsContent).setPadding(sidePad, padV, sidePad, padV)
        Tiles.fitIcons(findViewById(R.id.inputGroup))
        Tiles.fitIcons(findViewById(R.id.gfxGroup))
        Tiles.fitIcons(findViewById(R.id.settingsActions))
    }
}
