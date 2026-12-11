package io.pixeltether.room

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.provider.OpenableColumns
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import com.google.android.material.button.MaterialButton
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.progressindicator.LinearProgressIndicator
import java.io.File
import java.util.concurrent.atomic.AtomicBoolean

/**
 * "Play": the system list of offline play on the phone (GBA, GB/GBC, NES, SNES, Neo Geo). Pick a game with the system
 * file picker (the grant is remembered), then the game screen starts. The BIOS picker of Neo Geo copies neogeo.zip into
 * the app's system folder. Everything is reachable with the D-pad; B goes back.
 */
class PlayActivity : PadActivity() {
    private lateinit var box: LinearLayout
    private var pendingSys: Sys? = null
    private var busy: androidx.appcompat.app.AlertDialog? = null
    private var neoDlg: androidx.appcompat.app.AlertDialog? = null
    private var neoCancel: AtomicBoolean? = null
    private var neoBusy = false
    private var focusNeo = false

    private val romPicker = registerForActivityResult(MainActivity.OpenDoc()) { u ->
        val s = pendingSys
        if (u != null && s != null) { persist(u); remember(s, u); startGame(s, u) }
    }
    private val biosPicker = registerForActivityResult(MainActivity.OpenDoc()) { u -> if (u != null) { persist(u); installBios(u) } }

    private fun prefs() = getSharedPreferences("play", MODE_PRIVATE)
    private fun persist(u: Uri) {
        try { contentResolver.takePersistableUriPermission(u, Intent.FLAG_GRANT_READ_URI_PERMISSION) } catch (_: Exception) {}
    }
    private fun remember(s: Sys, u: Uri) = prefs().edit().putString("uri:${s.id}", u.toString()).putString("name:${s.id}", displayName(u)).apply()
    private fun lastUri(s: Sys): Uri? = prefs().getString("uri:${s.id}", null)?.let { Uri.parse(it) }
    private fun lastName(s: Sys) = prefs().getString("name:${s.id}", "") ?: ""

    private fun displayName(u: Uri): String = try {
        contentResolver.query(u, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst()) it.getString(0) else null } ?: u.lastPathSegment ?: "game"
    } catch (_: Exception) { u.lastPathSegment ?: "game" }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val p = (20 * resources.displayMetrics.density).toInt(); setPadding(p, p, p, p)
        }
        setContentView(ScrollView(this).apply { addView(box); isFillViewport = true })
        build()
    }

    override fun onResume() { super.onResume(); if (!neoBusy) build() }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private fun btn(text: String, tonal: Boolean = true, enabled: Boolean = true, click: () -> Unit) =
        MaterialButton(this, null, if (tonal) com.google.android.material.R.attr.materialButtonStyle
                                   else com.google.android.material.R.attr.materialButtonOutlinedStyle).apply {
            this.text = text; isAllCaps = false; isEnabled = enabled
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { topMargin = dp(8) }
            setOnClickListener { click() }
        }

    private fun note(text: String) = TextView(this).apply {
        this.text = text; textSize = 13f; setPadding(dp(4), dp(4), dp(4), dp(4))
    }

    private fun build() {
        box.removeAllViews()
        box.addView(TextView(this).apply { setText(R.string.play_title); textSize = 22f })
        if (RoomState.isConsoleLinked) {
            val peer = RoomState.peerName.ifEmpty { RoomState.peerIp.ifEmpty { getString(R.string.console_peer_fallback) } }
            box.addView(note(getString(R.string.play_linked_banner, peer)))
        }
        box.addView(note(getString(R.string.play_hint)))
        var first: View? = null
        var neoView: View? = null
        for (s in Sys.values()) {
            if (s == Sys.NEOGEO && !Cores.neoGeoAvailable(this)) {
                val dl = btn(getString(R.string.play_neo_download), tonal = false, enabled = !neoBusy) { downloadNeoGeo() }
                if (first == null) first = dl
                neoView = dl
                box.addView(dl)
                box.addView(note(getString(R.string.play_neo_note)))
                val has = File(EmuActivity.systemDir(this), "neogeo.zip").isFile
                box.addView(btn(getString(R.string.play_bios, getString(if (has) R.string.play_bios_ok else R.string.play_bios_missing)),
                    tonal = false) { biosPicker.launch(arrayOf("*/*")) })
                continue
            }
            val last = lastName(s).ifEmpty { getString(R.string.rom_none) }
            val b = btn(getString(s.nameRes) + "\n" + last) { systemMenu(s) }
            if (first == null) first = b
            if (s == Sys.NEOGEO) neoView = b
            box.addView(b)
            if (s == Sys.GBA) box.addView(note(getString(R.string.play_gba_link_note)))
        }
        if (focusNeo) {
            focusNeo = false
            (neoView ?: first)?.requestFocus()
        } else {
            first?.requestFocus()
        }
    }

    private fun downloadNeoGeo() {
        if (neoBusy) return
        neoBusy = true
        val view = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(24), dp(16), dp(24), dp(8))
        }
        val label = TextView(this).apply { text = getString(R.string.play_neo_checking) }
        val bar = LinearProgressIndicator(this).apply {
            isIndeterminate = true; max = 100
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { topMargin = dp(16) }
        }
        view.addView(label); view.addView(bar)
        val cancel = AtomicBoolean(false)
        neoCancel = cancel
        neoDlg?.dismiss()
        val dlg = MaterialAlertDialogBuilder(this)
            .setTitle(R.string.name_neo)
            .setView(view)
            .setCancelable(false)
            .setNegativeButton(android.R.string.cancel) { _, _ -> cancel.set(true) }
            .showPad()
        neoDlg = dlg
        Thread {
            val res = TrustList.downloadNeoGeo(applicationContext, cancel) { msg, pct ->
                runOnUiThread {
                    if (isFinishing || isDestroyed || neoDlg !== dlg) return@runOnUiThread
                    label.text = msg
                    if (pct in 0..100) { bar.isIndeterminate = false; bar.setProgressCompat(pct, true) }
                    else bar.isIndeterminate = true
                }
            }
            runOnUiThread {
                neoBusy = false
                if (neoCancel === cancel) neoCancel = null
                try { dlg.dismiss() } catch (_: Exception) {}
                if (neoDlg === dlg) neoDlg = null
                if (isFinishing || isDestroyed) return@runOnUiThread
                if (res.ok) focusNeo = true
                build()
                if (res.cancelled) {
                    Toast.makeText(this, res.text, Toast.LENGTH_SHORT).show()
                } else {
                    MaterialAlertDialogBuilder(this)
                        .setTitle(R.string.name_neo)
                        .setMessage(res.text)
                        .setPositiveButton(android.R.string.ok, null)
                        .showPad()
                }
            }
        }.start()
    }

    private fun systemMenu(s: Sys) {
        if (RoomState.isServerActive) { Toast.makeText(this, R.string.play_room_open, Toast.LENGTH_LONG).show(); return }
        val items = ArrayList<Pair<String, () -> Unit>>()
        val u = lastUri(s)
        if (u != null) items += getString(R.string.play_continue, lastName(s)) to { startGame(s, u) }
        items += getString(R.string.play_choose) to { pendingSys = s; romPicker.launch(arrayOf("*/*")) }
        if (s == Sys.NEOGEO) {
            val has = File(EmuActivity.systemDir(this), "neogeo.zip").isFile
            items += getString(R.string.play_bios, getString(if (has) R.string.play_bios_ok else R.string.play_bios_missing)) to {
                biosPicker.launch(arrayOf("*/*"))
            }
            items += getString(R.string.play_neo_update) to { downloadNeoGeo() }
        }
        items += getString(android.R.string.cancel) to {}
        MaterialAlertDialogBuilder(this).setTitle(s.nameRes)
            .setItems(items.map { it.first }.toTypedArray()) { _, i -> items[i].second() }.showPad()
    }

    private fun waiting(msg: Int) {
        busy?.dismiss()
        busy = MaterialAlertDialogBuilder(this).setMessage(msg).setCancelable(false).create().also { it.show() }
    }

    private fun copyTo(u: Uri, dst: File): Boolean {
        val want = try {
            contentResolver.query(u, arrayOf(OpenableColumns.SIZE), null, null, null)?.use { if (it.moveToFirst()) it.getLong(0) else -1L } ?: -1L
        } catch (_: Exception) { -1L }
        if (dst.isFile && want > 0 && dst.length() == want) return true     // same size: already copied
        dst.parentFile?.mkdirs()
        val tmp = File(dst.path + ".part")
        return try {
            contentResolver.openInputStream(u)!!.use { i -> tmp.outputStream().use { o -> i.copyTo(o, 65536) } }
            dst.delete(); tmp.renameTo(dst)
        } catch (_: Exception) { tmp.delete(); false }
    }

    private fun safe(s: String) = s.replace(Regex("[^A-Za-z0-9._-]"), "_").take(80)

    private fun startGame(s: Sys, u: Uri) {
        val name = displayName(u)
        val ext = name.substringAfterLast('.', "").lowercase()
        if (ext !in s.exts) {
            Toast.makeText(this, getString(R.string.play_bad_ext, s.exts.joinToString(", ") { ".$it" }), Toast.LENGTH_LONG).show(); return
        }
        if (s == Sys.NEOGEO && !File(EmuActivity.systemDir(this), "neogeo.zip").isFile)
            Toast.makeText(this, R.string.play_bios_needed, Toast.LENGTH_LONG).show()
        waiting(R.string.play_loading)
        val dst = File(filesDir, "play/${s.id}/roms/${safe(name)}")
        Thread {
            val core = Cores.resolve(this, s)
            val ok = if (core != null) (copyTo(u, dst) || dst.isFile) else false       // lost permission: the copy made earlier still plays
            runOnUiThread {
                busy?.dismiss(); busy = null
                if (isFinishing || isDestroyed) return@runOnUiThread
                if (core == null) { build(); Toast.makeText(this, R.string.play_core_missing, Toast.LENGTH_LONG).show(); return@runOnUiThread }
                if (!ok) { Toast.makeText(this, R.string.err_local_rom, Toast.LENGTH_LONG).show(); return@runOnUiThread }
                startActivity(Intent(this, EmuActivity::class.java).putExtra(EmuActivity.EXTRA_SYS, s.id)
                    .putExtra(EmuActivity.EXTRA_ROM, dst.absolutePath).putExtra(EmuActivity.EXTRA_KEY, safe(name.substringBeforeLast('.')))
                    .putExtra(EmuActivity.EXTRA_NAME, name))
            }
        }.start()
    }

    private fun installBios(u: Uri) {
        val name = displayName(u)
        if (name.lowercase() != "neogeo.zip") { Toast.makeText(this, R.string.play_bios_name, Toast.LENGTH_LONG).show(); return }
        val sys = EmuActivity.systemDir(this)
        val ok = copyTo(u, File(sys, "neogeo.zip")) && copyTo(u, File(sys, "fbneo/neogeo.zip"))
        Toast.makeText(this, if (ok) R.string.play_bios_done else R.string.err_local_rom, Toast.LENGTH_LONG).show()
        build()
    }

    override fun onDestroy() {
        neoCancel?.set(true); neoCancel = null
        try { neoDlg?.dismiss() } catch (_: Exception) {}; neoDlg = null
        busy?.dismiss(); busy = null
        super.onDestroy()
    }
}
