package io.pixeltether.room

import android.content.Context
import android.content.Intent
import android.graphics.Typeface
import android.net.Uri
import android.os.Bundle
import android.provider.OpenableColumns
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.progressindicator.LinearProgressIndicator
import java.io.File
import java.util.concurrent.atomic.AtomicBoolean

/**
 * "Play": the system list of offline play on the phone (GBA, GB/GBC, NES, SNES, Neo Geo, PlayStation). Pick a game with the system
 * file picker (the grant is remembered), then the game screen starts. The BIOS picker of Neo Geo copies neogeo.zip into
 * the app's system folder. Everything is reachable with the D-pad; B goes back.
 */
class PlayActivity : PadActivity() {
    companion object {
        const val EXTRA_ROOM_SYS = "room_sys"

        fun displayName(ctx: Context, u: Uri): String = try {
            ctx.contentResolver.query(u, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
                if (it.moveToFirst()) it.getString(0) else null } ?: u.lastPathSegment ?: "game"
        } catch (_: Exception) { u.lastPathSegment ?: "game" }

        fun copyTo(ctx: Context, u: Uri, dst: File): Boolean {
            val want = try {
                ctx.contentResolver.query(u, arrayOf(OpenableColumns.SIZE), null, null, null)?.use { if (it.moveToFirst()) it.getLong(0) else -1L } ?: -1L
            } catch (_: Exception) { -1L }
            if (dst.isFile && want > 0 && dst.length() == want) return true     // same size: already copied
            dst.parentFile?.mkdirs()
            val tmp = File(dst.path + ".part")
            return try {
                ctx.contentResolver.openInputStream(u)!!.use { i -> tmp.outputStream().use { o -> i.copyTo(o, 65536) } }
                dst.delete(); tmp.renameTo(dst)
            } catch (_: Exception) { tmp.delete(); false }
        }

        /** the BIOS files SwanStation looks for in the system folder */
        private val PSX_BIOS_NAME = Regex("(scph5500|scph5501|scph5502|psxonpsp660|scph101|scph7001|scph1001)\\.bin")
        fun psxBiosFiles(ctx: Context): List<File> =
            (EmuActivity.systemDir(ctx).listFiles() ?: emptyArray()).filter { PSX_BIOS_NAME.matches(it.name.lowercase()) }.sortedBy { it.name }

        /** a .cue / .m3u is useless without the files it names next to it: the picker hands over one file at a time */
        private fun psxListComplete(list: File): Boolean = try {
            val cue = list.extension.lowercase() == "cue"
            val refs = list.readLines().mapNotNull { l ->
                val t = l.trim()
                if (cue) Regex("(?i)^FILE\\s+(?:\"([^\"]+)\"|(\\S+))").find(t)?.let { it.groupValues[1].ifEmpty { it.groupValues[2] } }
                else t.takeIf { it.isNotEmpty() && !it.startsWith("#") }
            }
            refs.isNotEmpty() && refs.all { File(list.parentFile, it.substringAfterLast('/')).isFile }
        } catch (_: Exception) { false }

        /** the game inside a .zip: N64 cores take it unpacked. It stays next to the copy, which tells whether it is still the same */
        private fun unzip(zip: File, exts: List<String>): File? = try {
            java.util.zip.ZipFile(zip).use { z ->
                val e = z.entries().asSequence().firstOrNull { !it.isDirectory && it.name.substringAfterLast('.', "").lowercase().let { x -> x != "zip" && x in exts } }
                if (e == null || e.size !in 1..(128L shl 20)) null else {
                    val out = File(zip.path.removeSuffix(".zip") + "." + e.name.substringAfterLast('.').lowercase())
                    if (out.length() != e.size || out.lastModified() < zip.lastModified()) {
                        val tmp = File(out.path + ".part")
                        z.getInputStream(e).use { i -> tmp.outputStream().use { o -> i.copyTo(o, 65536) } }
                        out.delete()
                        if (!tmp.renameTo(out)) tmp.delete()
                    }
                    out.takeIf { it.isFile }
                }
            }
        } catch (_: Exception) { null }

        private fun safe(s: String) = s.replace(Regex("[^A-Za-z0-9._-]"), "_").take(80)

        /** Validates, caches [u] if needed, verifies the core for [s], and launches [EmuActivity]. */
        fun launchGame(
            activity: androidx.appcompat.app.AppCompatActivity,
            s: Sys,
            u: Uri,
            onDialog: (androidx.appcompat.app.AlertDialog?) -> Unit = {},
            onCoreMissing: () -> Unit = {}
        ) {
            val name = displayName(activity, u)
            val ext = name.substringAfterLast('.', "").lowercase()
            if (ext !in s.exts) {
                Toast.makeText(activity, activity.getString(R.string.play_bad_ext, s.exts.joinToString(", ") { ".$it" }), Toast.LENGTH_LONG).show(); return
            }
            if (s == Sys.NEOGEO && !File(EmuActivity.systemDir(activity), "neogeo.zip").isFile)
                Toast.makeText(activity, R.string.play_bios_needed, Toast.LENGTH_LONG).show()
            val dlg = MaterialAlertDialogBuilder(activity).setMessage(R.string.play_loading).setCancelable(false).create().also { it.show() }
            onDialog(dlg)
            val dst = File(activity.filesDir, "play/${s.id}/roms/${safe(name.substringBeforeLast('.'))}.$ext")
            val app = activity.applicationContext
            Thread {
                val core = Cores.resolve(app, s)
                val copied = if (core != null) (copyTo(app, u, dst) || dst.isFile) else false   // lost permission: the copy made earlier still plays
                val game = if (copied && s == Sys.N64 && ext == "zip") unzip(dst, s.exts) else dst
                val ok = copied && game != null
                activity.runOnUiThread {
                    try { dlg.dismiss() } catch (_: Exception) {}
                    onDialog(null)
                    if (activity.isFinishing || activity.isDestroyed) return@runOnUiThread
                    if (core == null) { onCoreMissing(); Toast.makeText(activity, R.string.play_core_missing, Toast.LENGTH_LONG).show(); return@runOnUiThread }
                    if (!ok) { Toast.makeText(activity, R.string.err_local_rom, Toast.LENGTH_LONG).show(); return@runOnUiThread }
                    if (s == Sys.PSX && (ext == "cue" || ext == "m3u") && !psxListComplete(dst)) {
                        dst.delete()
                        Toast.makeText(activity, R.string.play_psx_cue_bin, Toast.LENGTH_LONG).show(); return@runOnUiThread
                    }
                    activity.startActivity(Intent(activity, EmuActivity::class.java).putExtra(EmuActivity.EXTRA_SYS, s.id)
                        .putExtra(EmuActivity.EXTRA_ROM, game!!.absolutePath).putExtra(EmuActivity.EXTRA_KEY, safe(name.substringBeforeLast('.')))
                        .putExtra(EmuActivity.EXTRA_NAME, name))
                }
            }.start()
        }
    }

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
    private val psxBiosPicker = registerForActivityResult(MainActivity.OpenDoc()) { u -> if (u != null) { persist(u); installPsxBios(u) } }

    private fun prefs() = getSharedPreferences("play", MODE_PRIVATE)
    private fun persist(u: Uri) {
        try { contentResolver.takePersistableUriPermission(u, Intent.FLAG_GRANT_READ_URI_PERMISSION) } catch (_: Exception) {}
    }
    private fun remember(s: Sys, u: Uri) = prefs().edit().putString("uri:${s.id}", u.toString()).putString("name:${s.id}", displayName(u)).apply()
    private fun lastUri(s: Sys): Uri? = prefs().getString("uri:${s.id}", null)?.let { Uri.parse(it) }
    private fun lastName(s: Sys) = prefs().getString("name:${s.id}", "") ?: ""

    private fun displayName(u: Uri): String = displayName(this, u)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val sidePad = dp(if (resources.configuration.screenWidthDp >= 840) 32 else 16)
        val padV = dp(16)
        box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            clipChildren = false
            clipToPadding = false
            setPadding(sidePad, padV, sidePad, padV)
        }
        val scroll = ScrollView(this).apply {
            isFillViewport = true
            clipChildren = false
            clipToPadding = false
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)
            addView(box, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        val bottomBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
            setBackgroundResource(R.drawable.bg_bottom_bar)
            setPadding(dp(16), dp(8), dp(16), dp(8))
            addView(TextView(this@PlayActivity).apply {
                setText(R.string.hint_bar_nav)
                typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
                textSize = 12f
                letterSpacing = 0.06f
                setTextColor(0xFF9EE2D8.toInt())
            })
        }
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(scroll)
            addView(bottomBar, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        val root = FrameLayout(this).apply {
            setBackgroundResource(R.drawable.bg_main)
            addView(ConsoleBackdropView(this@PlayActivity).apply { importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO },
                FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            addView(col, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        }
        setContentView(root)
        build()
    }

    override fun onResume() { super.onResume(); if (!neoBusy) build() }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private fun sysIcon(s: Sys): Int = when (s) {
        Sys.GBA -> R.drawable.ic_sys_gba
        Sys.GB -> R.drawable.ic_sys_gb
        Sys.NES -> R.drawable.ic_sys_nes
        Sys.SNES -> R.drawable.ic_sys_snes
        Sys.NEOGEO -> R.drawable.ic_sys_neogeo
        Sys.PSX -> R.drawable.ic_sys_psx
        Sys.N64 -> R.drawable.ic_sys_n64
        Sys.GENERIC -> R.drawable.ic_sys_generic
    }

    private fun note(text: String) = TextView(this).apply {
        this.text = text; textSize = 13f; setPadding(dp(4), dp(4), dp(4), dp(4))
    }

    private fun build() {
        box.removeAllViews()
        box.addView(TextView(this).apply {
            setText(R.string.play_title)
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
            isAllCaps = true
            textSize = 18f
            letterSpacing = 0.10f
            setTextColor(0xFF43D1C0.toInt())
            gravity = Gravity.CENTER
            setShadowLayer(0.01f, 2f, 2f, 0xFF1C1A33.toInt())
        })
        box.addView(View(this).apply {
            setBackgroundResource(R.drawable.bg_header_accent)
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(4)).apply {
                topMargin = dp(4); bottomMargin = dp(8)
            }
        })
        when {
            RoomState.isLocalLockstep ->
                box.addView(note(getString(R.string.play_own_room_banner, RoomState.roomName, getString(RoomState.roomSys.nameRes))))
            RoomJoin.isJoined ->
                box.addView(note(getString(R.string.play_joined_banner, RoomJoin.joinedRoom ?: "")))
            RoomState.isConsoleLinked -> {
                val peer = RoomState.peerName.ifEmpty { RoomState.peerIp.ifEmpty { getString(R.string.console_peer_fallback) } }
                box.addView(note(getString(R.string.play_linked_banner, peer)))
            }
        }
        box.addView(note(getString(R.string.play_hint)))
        box.addView(note(getString(R.string.play_gba_link_note)))
        val neoReady = Cores.neoGeoAvailable(this)
        if (!neoReady) box.addView(note(getString(R.string.play_neo_note)))
        val grid = TileGrid(this).apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { topMargin = dp(12) }
        }
        val focusSys = Sys.of(intent.getStringExtra(EXTRA_ROOM_SYS))
            ?: if (RoomState.isLocalLockstep) RoomState.roomSys else null
        var first: View? = null
        var targetView: View? = null
        var neoView: View? = null
        for (s in Sys.values()) {
            if (!s.playsOnPhone) continue            // the Game room: the phone only hosts it
            if (s == Sys.NEOGEO && !neoReady) {
                val dl = Tiles.make(this, sysIcon(s), getString(s.nameRes), getString(R.string.play_neo_download)) { downloadNeoGeo() }
                Tiles.setEnabled(dl, !neoBusy)
                if (first == null) first = dl
                if (s == focusSys) targetView = dl
                neoView = dl
                grid.addView(dl)
                val has = File(EmuActivity.systemDir(this), "neogeo.zip").isFile
                val bios = Tiles.make(
                    this,
                    R.drawable.ic_tile_cores,
                    getString(R.string.play_bios_only),
                    getString(if (has) R.string.play_bios_ok else R.string.play_bios_missing)
                ) { biosPicker.launch(arrayOf("*/*")) }
                grid.addView(bios)
                continue
            }
            val last = lastName(s).ifEmpty { getString(R.string.rom_none) }
            val tile = Tiles.make(this, sysIcon(s), getString(s.nameRes), last) { systemMenu(s) }
            if (first == null) first = tile
            if (s == focusSys) targetView = tile
            if (s == Sys.NEOGEO) neoView = tile
            grid.addView(tile)
        }
        box.addView(grid)
        Tiles.fitIcons(grid)
        if (focusNeo) {
            focusNeo = false
            (neoView ?: first)?.requestFocus()
        } else {
            (targetView ?: first)?.requestFocus()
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
        if (RoomState.isServerActive) {
            if (RoomState.isLocalLockstep) {
                if (s != RoomState.roomSys) {
                    Toast.makeText(this, getString(R.string.play_room_wrong_sys, getString(RoomState.roomSys.nameRes)), Toast.LENGTH_LONG).show()
                    return
                }
            } else {
                Toast.makeText(this, R.string.play_room_open, Toast.LENGTH_LONG).show(); return
            }
        }
        val items = ArrayList<GridItem>()
        val u = lastUri(s)
        if (u != null) items += GridItem(sysIcon(s), getString(R.string.play_continue, lastName(s))) { startGame(s, u) }
        items += GridItem(R.drawable.ic_tile_search, getString(R.string.play_choose)) { pendingSys = s; romPicker.launch(arrayOf("*/*")) }
        if (s == Sys.NEOGEO) {
            val has = File(EmuActivity.systemDir(this), "neogeo.zip").isFile
            items += GridItem(R.drawable.ic_tile_cores, getString(R.string.play_bios, getString(if (has) R.string.play_bios_ok else R.string.play_bios_missing))) {
                biosPicker.launch(arrayOf("*/*"))
            }
            items += GridItem(R.drawable.ic_tile_update, getString(R.string.play_neo_update)) { downloadNeoGeo() }
        }
        if (s == Sys.PSX) {
            // optional: without a BIOS file the free one built into the emulator runs (both players must use the same one to link)
            val have = psxBiosFiles(this)
            items += GridItem(R.drawable.ic_tile_cores, getString(R.string.play_psx_bios,
                if (have.isEmpty()) getString(R.string.play_psx_bios_hle) else have.joinToString(", ") { it.name })) {
                psxBiosPicker.launch(arrayOf("*/*"))
            }
            if (have.isNotEmpty()) items += GridItem(R.drawable.ic_tile_exit, getString(R.string.play_psx_bios_remove)) {
                have.forEach { it.delete() }
                Toast.makeText(this, R.string.play_psx_bios_removed, Toast.LENGTH_SHORT).show()
            }
        }
        items += GridItem(R.drawable.ic_tile_exit, getString(android.R.string.cancel)) {}
        MaterialAlertDialogBuilder(this).setTitle(s.nameRes).showGrid(items)
    }

    private fun startGame(s: Sys, u: Uri) {
        launchGame(this, s, u, onDialog = { busy?.dismiss(); busy = it }, onCoreMissing = { build() })
    }

    private fun installBios(u: Uri) {
        val name = displayName(u)
        if (name.lowercase() != "neogeo.zip") { Toast.makeText(this, R.string.play_bios_name, Toast.LENGTH_LONG).show(); return }
        val sys = EmuActivity.systemDir(this)
        val ok = copyTo(this, u, File(sys, "neogeo.zip")) && copyTo(this, u, File(sys, "fbneo/neogeo.zip"))
        Toast.makeText(this, if (ok) R.string.play_bios_done else R.string.err_local_rom, Toast.LENGTH_LONG).show()
        build()
    }

    private fun installPsxBios(u: Uri) {
        val name = displayName(u).lowercase()
        if (!PSX_BIOS_NAME.matches(name)) { Toast.makeText(this, R.string.play_psx_bios_name, Toast.LENGTH_LONG).show(); return }
        val ok = copyTo(this, u, File(EmuActivity.systemDir(this), name))
        Toast.makeText(this, if (ok) R.string.play_psx_bios_done else R.string.err_local_rom, Toast.LENGTH_LONG).show()
    }

    override fun onDestroy() {
        neoCancel?.set(true); neoCancel = null
        try { neoDlg?.dismiss() } catch (_: Exception) {}; neoDlg = null
        busy?.dismiss(); busy = null
        super.onDestroy()
    }
}
