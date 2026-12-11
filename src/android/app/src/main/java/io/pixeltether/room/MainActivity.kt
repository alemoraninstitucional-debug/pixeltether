package io.pixeltether.room

import android.Manifest
import android.content.DialogInterface
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.net.wifi.WifiManager
import android.provider.OpenableColumns
import android.view.View
import android.view.WindowManager
import android.widget.Toast
import com.google.android.material.button.MaterialButtonToggleGroup
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import com.google.android.material.button.MaterialButton
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.materialswitch.MaterialSwitch
import com.google.android.material.progressindicator.LinearProgressIndicator
import com.google.android.material.textfield.TextInputEditText
import org.json.JSONArray
import java.util.concurrent.atomic.AtomicBoolean

class MainActivity : PadActivity() {
    companion object { private var gameLaunched = false; private var introShown = false }
    private var intro: IntroView? = null

    private lateinit var buddy: PixeltheView
    private lateinit var status: TextView
    private lateinit var hint: TextView
    private lateinit var name: TextInputEditText
    private lateinit var keep: MaterialSwitch
    private lateinit var openClose: MaterialButton
    private lateinit var consoleRoom: MaterialButton
    private lateinit var consoleCard: View
    private lateinit var consoleInfo: TextView
    private lateinit var pairBox: View
    private lateinit var pairPrompt: TextView
    private lateinit var pairCode: TextView
    private lateinit var pairConfirm: MaterialButton
    private lateinit var pairReject: MaterialButton
    private lateinit var consolePlay: MaterialButton
    private lateinit var serverCard: View
    private lateinit var startWarn: TextView
    private lateinit var serverControls: View
    private lateinit var start: MaterialButton
    private lateinit var end: MaterialButton
    private lateinit var stats: TextView
    private lateinit var updateBanner: TextView
    private lateinit var checkUpdateBtn: MaterialButton
    private lateinit var bandGroup: MaterialButtonToggleGroup
    private lateinit var qualityGroup: MaterialButtonToggleGroup
    private lateinit var bgOff: MaterialSwitch
    private lateinit var playLocal: MaterialSwitch
    private lateinit var localBox: View
    private lateinit var romText: TextView
    private lateinit var saveText: TextView
    private lateinit var gameScreen: MaterialButton
    private lateinit var lobbyCoreOpts: MaterialButton
    private val romDoc = OpenDoc()
    private val romPicker = registerForActivityResult(romDoc) { u -> if (u != null) {
        persist(u, false); RoomPrefs.setRom(this, u, displayName(u)); renderOptions() } }
    private val savePicker = registerForActivityResult(OpenDoc()) { u -> if (u != null) {
        persist(u, true); RoomPrefs.setSave(this, u, displayName(u)); renderOptions() } }
    private lateinit var folderText: TextView
    private val folderPicker = registerForActivityResult(ActivityResultContracts.OpenDocumentTree()) { u -> if (u != null) {
        persist(u, true)
        if (SaveFolder.setup(this, u)) RoomPrefs.setFolder(this, u)
        else Toast.makeText(this, R.string.folder_failed, Toast.LENGTH_LONG).show()
        renderOptions() } }

    /** ACTION_OPEN_DOCUMENT asking for a persistable (read + write) grant */
    class OpenDoc : ActivityResultContracts.OpenDocument() {
        var initial: Uri? = null                    // opens the picker in the PixelTether folder's roms/
        override fun createIntent(context: android.content.Context, input: Array<String>): Intent =
            super.createIntent(context, input).apply {
                if (initial != null && Build.VERSION.SDK_INT >= 26) putExtra(android.provider.DocumentsContract.EXTRA_INITIAL_URI, initial)
            }.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or
                Intent.FLAG_GRANT_WRITE_URI_PERMISSION or Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION)
    }

    private fun persist(u: Uri, write: Boolean) {
        try {
            contentResolver.takePersistableUriPermission(u, Intent.FLAG_GRANT_READ_URI_PERMISSION or
                (if (write) Intent.FLAG_GRANT_WRITE_URI_PERMISSION else 0))
        } catch (_: Exception) {
            try { contentResolver.takePersistableUriPermission(u, Intent.FLAG_GRANT_READ_URI_PERMISSION) } catch (_: Exception) {}
        }
    }

    private fun displayName(u: Uri): String = try {
        contentResolver.query(u, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
            if (it.moveToFirst()) it.getString(0) else null } ?: u.lastPathSegment ?: "?"
    } catch (_: Exception) { u.lastPathSegment ?: "?" }
    private val rows = ArrayList<Pair<TextView, LinearProgressIndicator>>()
    private var askDialog: AlertDialog? = null
    private var pairDialog: AlertDialog? = null
    private var lastPairKey = ""
    private var pendingOpenConsole = false
    private var lostDialog: AlertDialog? = null
    private var updateDialog: AlertDialog? = null
    private var downloadDialog: AlertDialog? = null
    private var coreOptsDialog: AlertDialog? = null
    private var downloadCancel: AtomicBoolean? = null
    private var pendingInstallRelease: Updater.ReleaseInfo? = null
    private val listener = { render() }
    private val installListener = object : Updater.InstallListener {
        override fun onInstallUserActionStarted() {
            downloadCancel = null
            downloadDialog?.dismiss()
            downloadDialog = null
        }

        override fun onInstallFinished(result: Updater.InstallResult) {
            downloadCancel = null
            downloadDialog?.dismiss()
            downloadDialog = null
            if (!isFinishing && !isDestroyed) showInstallResult(result)
        }
    }
    private val unknownSourcesLauncher =
        registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {
            val rel = pendingInstallRelease
            pendingInstallRelease = null
            if (rel == null || isFinishing || isDestroyed) return@registerForActivityResult
            if (Updater.isRoomActive()) {
                showMessage(R.string.update_available_title, getString(R.string.update_room_open_notice, rel.version.raw))
            } else if (packageManager.canRequestPackageInstalls()) {
                downloadAndInstall(rel)
            } else {
                showMessage(R.string.update_unknown_sources_title, getString(R.string.update_unknown_sources_msg))
            }
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        buddy = findViewById(R.id.buddy); status = findViewById(R.id.status); hint = findViewById(R.id.hint)
        name = findViewById(R.id.name); keep = findViewById(R.id.keep); openClose = findViewById(R.id.openClose)
        consoleRoom = findViewById(R.id.consoleRoom); consoleCard = findViewById(R.id.consoleCard)
        consoleInfo = findViewById(R.id.consoleInfo); pairBox = findViewById(R.id.pairBox)
        pairPrompt = findViewById(R.id.pairPrompt); pairCode = findViewById(R.id.pairCode)
        pairConfirm = findViewById(R.id.pairConfirm); pairReject = findViewById(R.id.pairReject)
        consolePlay = findViewById(R.id.consolePlay)
        serverCard = findViewById(R.id.serverCard); startWarn = findViewById(R.id.startWarn); serverControls = findViewById(R.id.serverControls)
        start = findViewById(R.id.start); end = findViewById(R.id.end); stats = findViewById(R.id.stats)
        updateBanner = findViewById(R.id.updateBanner); checkUpdateBtn = findViewById(R.id.checkUpdate)
        val prefs = getSharedPreferences("room", MODE_PRIVATE)
        name.setText(prefs.getString("name", Build.MODEL.take(22)))
        keep.isChecked = RoomService.keep(this)
        keep.setOnCheckedChangeListener { _, v -> RoomService.setKeep(this, v) }
        bandGroup = findViewById(R.id.bandGroup); qualityGroup = findViewById(R.id.qualityGroup)
        bgOff = findViewById(R.id.bgOff); playLocal = findViewById(R.id.playLocal)
        localBox = findViewById(R.id.localBox); romText = findViewById(R.id.romText); saveText = findViewById(R.id.saveText)
        gameScreen = findViewById(R.id.gameScreen)
        lobbyCoreOpts = findViewById(R.id.lobbyCoreOpts)
        val wifi = applicationContext.getSystemService(WIFI_SERVICE) as WifiManager
        val has5 = wifi.is5GHzBandSupported
        if (!has5) { RoomPrefs.setBand5(this, false); findViewById<View>(R.id.band5).isEnabled = false
            findViewById<View>(R.id.bandNote).visibility = View.VISIBLE }
        bandGroup.check(if (RoomPrefs.band5(this) && has5) R.id.band5 else R.id.band24)
        bandGroup.addOnButtonCheckedListener { _, id, on -> if (on) RoomPrefs.setBand5(this, id == R.id.band5) }
        qualityGroup.check(when (RoomPrefs.quality(this)) { RoomPrefs.Q_NORMAL -> R.id.q0; RoomPrefs.Q_TURBO -> R.id.q2; else -> R.id.q1 })
        qualityGroup.addOnButtonCheckedListener { _, id, on ->
            if (on) RoomPrefs.setQuality(this, when (id) { R.id.q0 -> RoomPrefs.Q_NORMAL; R.id.q2 -> RoomPrefs.Q_TURBO; else -> RoomPrefs.Q_OPTIMIZED })
        }
        bgOff.isChecked = RoomPrefs.bgOff(this)
        bgOff.setOnCheckedChangeListener { _, v -> RoomPrefs.setBgOff(this, v) }
        playLocal.isChecked = RoomPrefs.playLocal(this)
        playLocal.setOnCheckedChangeListener { _, v -> RoomPrefs.setPlayLocal(this, v); renderOptions() }
        folderText = findViewById(R.id.folderText)
        findViewById<MaterialButton>(R.id.pickFolder).setOnClickListener { folderPicker.launch(RoomPrefs.folderUri(this)) }
        findViewById<MaterialButton>(R.id.pickRom).setOnClickListener {
            romDoc.initial = SaveFolder.romsDir(this); romPicker.launch(arrayOf("*/*")) }
        findViewById<MaterialButton>(R.id.pickSave).setOnClickListener { savePicker.launch(arrayOf("*/*")) }
        findViewById<MaterialButton>(R.id.settings).setOnClickListener { startActivity(Intent(this, SettingsActivity::class.java)) }
        gameScreen.setOnClickListener { startActivity(Intent(this, GameActivity::class.java)) }
        lobbyCoreOpts.setOnClickListener { showLobbyCoreOptions() }
        findViewById<MaterialButton>(R.id.play).setOnClickListener { startActivity(Intent(this, PlayActivity::class.java)) }
        findViewById<MaterialButton>(R.id.exitApp).setOnClickListener { exitApp() }
        renderOptions()
        val box = findViewById<LinearLayout>(R.id.players)
        for (i in 0 until 4) {
            val t = TextView(this).apply { textSize = 16f; setPadding(0, 8, 0, 4) }
            val p = LinearProgressIndicator(this).apply { max = 100; visibility = View.GONE }
            box.addView(t); box.addView(p); rows += t to p
        }
        openClose.setOnClickListener {
            if (RoomState.isServerActive) RoomService.send(this, RoomService.ACTION_CLOSE)
            else if (!RoomState.isConsoleActive) {
                pendingOpenConsole = false
                if (permissionsOk()) preflight()
            }
        }
        consoleRoom.setOnClickListener {
            if (RoomState.isConsoleActive) RoomService.send(this, RoomService.ACTION_CLOSE)
            else if (!RoomState.isServerActive) {
                pendingOpenConsole = true
                if (permissionsOk()) preflightConsole()
            }
        }
        pairConfirm.setOnClickListener { RoomService.send(this, RoomService.ACTION_CONFIRM_PAIR) }
        pairReject.setOnClickListener { RoomService.send(this, RoomService.ACTION_REJECT_PAIR) }
        consolePlay.setOnClickListener { startActivity(Intent(this, PlayActivity::class.java)) }
        start.setOnClickListener { RoomService.send(this, RoomService.ACTION_START) }
        end.setOnClickListener { RoomService.send(this, RoomService.ACTION_END) }
        findViewById<MaterialButton>(R.id.cores).setOnClickListener { refreshCores() }
        findViewById<MaterialButton>(R.id.licenses).setOnClickListener { showLicenses() }
        checkUpdateBtn.setOnClickListener { checkForUpdates(manual = true) }
        updateBanner.setOnClickListener {
            val rel = Updater.availableRelease ?: return@setOnClickListener
            if (Updater.isRoomActive()) {
                showMessage(R.string.update_available_title, getString(R.string.update_room_open_notice, rel.version.raw))
            } else {
                showUpdatePrompt(rel)
            }
        }
        if (savedInstanceState == null && Updater.shouldAutoCheck(this)) {
            checkForUpdates(manual = false)
        }
        openClose.requestFocus()
        if (savedInstanceState == null && !introShown && IntroView.animationsOn(this)) {
            introShown = true
            val v = IntroView(this) { intro = null; openClose.requestFocus() }
            intro = v
            findViewById<ViewGroup>(android.R.id.content).addView(v, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        }
    }

    /** any key or gamepad button skips the intro */
    override fun dispatchKeyEvent(e: android.view.KeyEvent): Boolean {
        val v = intro
        if (v != null) { if (e.action == android.view.KeyEvent.ACTION_DOWN) v.skip(); return true }
        return super.dispatchKeyEvent(e)
    }

    /** closes the app cleanly: with a room open the consoles lose the game, so it asks first */
    private fun exitApp() {
        val roomOn = RoomState.isServerActive || RoomState.isConsoleActive
        if (!roomOn) { doExit(); return }
        MaterialAlertDialogBuilder(this).setTitle(R.string.exit_app).setMessage(R.string.exit_room_confirm)
            .setPositiveButton(R.string.exit_app) { _, _ -> doExit() }
            .setNegativeButton(android.R.string.cancel, null).showPad()
    }

    private fun doExit() {
        // close the room first (saves the phone game, releases the Wi-Fi Direct group and the wake / Wi-Fi locks),
        // then stop the service and remove the task
        if (RoomState.phase != RoomState.Phase.CLOSED && RoomState.phase != RoomState.Phase.FAILED)
            RoomService.send(this, RoomService.ACTION_CLOSE)
        Thread {
            var n = 0
            while (n++ < 40 && RoomState.phase != RoomState.Phase.CLOSED && RoomState.phase != RoomState.Phase.FAILED) Thread.sleep(100)
            runOnUiThread {
                stopService(Intent(this, RoomService::class.java))
                finishAndRemoveTask()
            }
        }.start()
    }

    override fun onStart() {
        super.onStart()
        RoomState.listen(listener)
        Updater.installListener = installListener
        render()
        Updater.consumePendingInstallResult()?.let { showInstallResult(it) }
    }

    override fun onStop() {
        if (Updater.installListener === installListener) Updater.installListener = null
        RoomState.unlisten(listener)
        super.onStop()
    }

    override fun onDestroy() {
        downloadCancel?.set(true)
        updateDialog?.dismiss(); updateDialog = null
        downloadDialog?.dismiss(); downloadDialog = null
        askDialog?.dismiss(); askDialog = null
        pairDialog?.dismiss(); pairDialog = null
        lostDialog?.dismiss(); lostDialog = null
        coreOptsDialog?.dismiss(); coreOptsDialog = null
        super.onDestroy()
    }

    private fun renderOptions() {
        val busy = RoomState.isServerActive || RoomState.isConsoleActive
        val has5 = (applicationContext.getSystemService(WIFI_SERVICE) as WifiManager).is5GHzBandSupported
        findViewById<View>(R.id.band24).isEnabled = !busy
        findViewById<View>(R.id.band5).isEnabled = !busy && has5
        listOf(R.id.q0, R.id.q1, R.id.q2, R.id.pickFolder, R.id.pickRom, R.id.pickSave).forEach { findViewById<View>(it).isEnabled = !busy }
        playLocal.isEnabled = !busy; bgOff.isEnabled = !busy
        localBox.visibility = if (playLocal.isChecked) View.VISIBLE else View.GONE
        romText.text = RoomPrefs.romName(this).ifEmpty { getString(R.string.rom_none) }
        val folder = SaveFolder.label(this)
        folderText.text = if (folder != null) getString(R.string.folder_set, folder) else getString(R.string.folder_none)
        saveText.text = RoomPrefs.saveName(this).ifEmpty {
            getString(if (folder != null) R.string.save_none_folder else R.string.save_none) }
    }

    /** capability popup (weak phones), battery explanation (first open), then the room */
    private fun preflight() {
        if (RoomPrefs.playLocal(this) && RoomPrefs.romUri(this) == null) {
            Toast.makeText(this, R.string.rom_need, Toast.LENGTH_LONG).show(); return
        }
        Preflight.capabilityStep(this) { Preflight.batteryStep(this, false) { openRoom() } }
    }

    private fun preflightConsole() {
        Preflight.batteryStep(this, false) { openConsoleRoom() }
    }

    private fun openRoom() {
        val n = name.text?.toString()?.trim().orEmpty().ifEmpty { Build.MODEL.take(22) }
        getSharedPreferences("room", MODE_PRIVATE).edit().putString("name", n).apply()
        RoomService.send(this, RoomService.ACTION_OPEN) { it.putExtra(RoomService.EXTRA_NAME, n) }
    }

    private fun openConsoleRoom() {
        val n = name.text?.toString()?.trim().orEmpty().ifEmpty { Build.MODEL.take(22) }
        getSharedPreferences("room", MODE_PRIVATE).edit().putString("name", n).apply()
        RoomService.send(this, RoomService.ACTION_OPEN_CONSOLE) { it.putExtra(RoomService.EXTRA_NAME, n) }
    }

    private fun permissionsOk(): Boolean {
        val need = mutableListOf<String>()
        if (Build.VERSION.SDK_INT >= 33) {
            need += Manifest.permission.NEARBY_WIFI_DEVICES
            need += Manifest.permission.POST_NOTIFICATIONS
        } else need += Manifest.permission.ACCESS_FINE_LOCATION
        val missing = need.filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        if (missing.isEmpty()) return true
        requestPermissions(missing.toTypedArray(), 1)
        return false
    }

    override fun onRequestPermissionsResult(code: Int, perms: Array<out String>, res: IntArray) {
        super.onRequestPermissionsResult(code, perms, res)
        val essential = if (Build.VERSION.SDK_INT >= 33) Manifest.permission.NEARBY_WIFI_DEVICES
                        else Manifest.permission.ACCESS_FINE_LOCATION
        if (checkSelfPermission(essential) == PackageManager.PERMISSION_GRANTED) {
            if (pendingOpenConsole) preflightConsole() else preflight()
        } else { RoomState.message = getString(R.string.err_permission); render() }
    }

    private fun render() {
        val s = RoomState
        val serverOn = s.isServerActive
        val consoleOn = s.isConsoleActive
        val serverOpen = s.mode == RoomState.Mode.SERVER && (s.phase == RoomState.Phase.OPEN || s.phase == RoomState.Phase.PLAYING)
        val anyActive = serverOn || consoleOn
        status.text = s.message.ifEmpty { getString(R.string.status_closed) }
        val peerLabel = s.peerName.ifEmpty { s.peerIp.ifEmpty { getString(R.string.console_peer_fallback) } }
        hint.text = when {
            consoleOn && s.isConsoleLinked -> getString(R.string.console_hint_linked, peerLabel, s.peerIp)
            consoleOn && s.phase == RoomState.Phase.OPEN -> getString(R.string.console_hint_join, s.ssid.removePrefix("DIRECT-PT-"))
            serverOpen -> getString(R.string.hint_console, s.ssid.removePrefix("DIRECT-PT-")) +
                (if (s.lastIssue.isNotEmpty()) "\n" + s.lastIssue else "")
            else -> s.trustStatus
        }
        openClose.isEnabled = !consoleOn
        openClose.text = getString(if (serverOn) R.string.close_room else R.string.open_room)
        consoleRoom.isEnabled = !serverOn
        consoleRoom.text = getString(if (consoleOn) R.string.close_console_room else R.string.host_console_room)
        name.isEnabled = !anyActive
        consoleCard.visibility = if (consoleOn) View.VISIBLE else View.GONE
        serverCard.visibility = if (consoleOn) View.GONE else View.VISIBLE
        serverControls.visibility = if (consoleOn) View.GONE else View.VISIBLE
        gameScreen.visibility = if (consoleOn) View.GONE else View.VISIBLE
        if (consoleOn) {
            consoleInfo.text = if (s.peerIp.isNotEmpty()) "${s.message}\n${s.ownerIp} ↔ ${s.peerIp}" else s.message
            val showPair = s.linkState == "pairing" && s.pairCode.isNotEmpty()
            pairBox.visibility = if (showPair) View.VISIBLE else View.GONE
            if (showPair) {
                pairCode.text = s.pairCode
                pairPrompt.text = if (s.localConfirmed) getString(R.string.pair_waiting_peer, peerLabel)
                                  else getString(R.string.pair_prompt, peerLabel)
                pairConfirm.isEnabled = !s.localConfirmed
                pairReject.isEnabled = true
                val pk = "${s.pairCode}|${s.peerName}|${s.peerIp}"
                if (!s.localConfirmed && pairDialog == null && pk != lastPairKey) {
                    lastPairKey = pk
                    pairDialog = MaterialAlertDialogBuilder(this).setTitle(R.string.pair_title)
                        .setMessage(getString(R.string.pair_prompt, peerLabel) + "\n\n" + s.pairCode)
                        .setCancelable(false)
                        .setPositiveButton(R.string.pair_confirm) { _, _ ->
                            pairDialog = null
                            RoomService.send(this, RoomService.ACTION_CONFIRM_PAIR)
                        }
                        .setNegativeButton(R.string.pair_reject) { _, _ ->
                            pairDialog = null
                            RoomService.send(this, RoomService.ACTION_REJECT_PAIR)
                        }.showPad()
                } else if (s.localConfirmed && pairDialog != null) {
                    pairDialog?.dismiss(); pairDialog = null
                }
            } else {
                pairDialog?.dismiss(); pairDialog = null
                if (s.linkState != "pairing") lastPairKey = ""
            }
            consolePlay.visibility = if (s.isConsoleLinked) View.VISIBLE else View.GONE
        } else {
            pairDialog?.dismiss(); pairDialog = null; lastPairKey = ""
        }
        // Start with 1 ready player: the phone alone, or a single console (unconnected link cable; gpSP >= 2.2.0)
        val localOn = s.localSlot in 0..3
        val ready = s.slots.withIndex().count { (i, sl) -> sl.state == 3 && i != s.localSlot } + (if (localOn) 1 else 0)
        val soloBlocked = serverOpen && s.phase == RoomState.Phase.OPEN && CoreBuild.blocksSoloStart(s.slots, s.localSlot)
        startWarn.visibility = if (soloBlocked) View.VISIBLE else View.GONE
        start.isEnabled = serverOpen && s.phase == RoomState.Phase.OPEN && ready >= 1 && !soloBlocked
        renderOptions()
        gameScreen.isEnabled = serverOpen && s.phase == RoomState.Phase.PLAYING
        lobbyCoreOpts.visibility = if (serverOpen && s.phase == RoomState.Phase.OPEN && localOn) View.VISIBLE else View.GONE
        // the screen stays on while consoles are in the room
        if (anyActive) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        if (serverOpen && s.phase == RoomState.Phase.PLAYING) {
            if (!gameLaunched) { gameLaunched = true; startActivity(Intent(this, GameActivity::class.java)) }
        } else gameLaunched = false
        end.isEnabled = serverOpen && s.phase == RoomState.Phase.PLAYING
        var uploading = false
        for (i in 0 until 4) {
            val sl = s.slots[i]; val (t, p) = rows[i]
            val who = if (sl.name.isEmpty()) getString(R.string.empty_slot) else sl.name
            val st = when (sl.state) {
                1 -> getString(R.string.st_joined); 2 -> getString(R.string.st_uploading); 3 -> getString(R.string.st_ready)
                4 -> getString(R.string.st_playing); 5 -> getString(R.string.st_gone); else -> ""
            }.let { if (i == s.localSlot && sl.state in 3..4) getString(R.string.st_phone) + " " + it else it }
            val core = if (sl.state in 1..4) CoreBuild.format(sl.build) else ""
            val row = getString(R.string.player_row, i + 1, who, st).trimEnd()
            t.text = if (core.isNotEmpty()) "$row · $core" else row
            if (sl.state == 2 && sl.progress in 0..99) {
                uploading = true
                val what = when (sl.what) { "core" -> getString(R.string.what_core); "state" -> getString(R.string.what_state)
                                            else -> getString(R.string.what_game) }
                val rec = getString(R.string.receiving, what, sl.name, sl.progress)
                t.text = if (core.isNotEmpty()) "$rec · $core" else rec
                p.visibility = View.VISIBLE; p.progress = sl.progress
            } else p.visibility = View.GONE
        }
        buddy.mode = when {
            s.stationLost || s.phase == RoomState.Phase.FAILED || (consoleOn && s.linkState == "error") -> PixeltheView.Mode.SCARED
            uploading || (consoleOn && s.linkState == "pairing") -> PixeltheView.Mode.WORKING
            (serverOpen && s.phase == RoomState.Phase.PLAYING) || s.isConsoleLinked -> PixeltheView.Mode.HAPPY
            serverOpen || consoleOn -> PixeltheView.Mode.LOOK
            else -> PixeltheView.Mode.FLOAT
        }
        stats.text = if (!serverOpen) "" else buildString {
            append(getString(if (s.jit) R.string.jit_yes else R.string.jit_no)).append('\n')
            s.slots.forEachIndexed { i, sl ->
                if (sl.state >= 3) append(getString(R.string.stats_row, i + 1, sl.frame, sl.rttMs, sl.resyncs)).append('\n')
            }
        }
        if (s.asks.isNotEmpty() && askDialog == null) {
            val (sid, who) = s.asks.first()
            askDialog = MaterialAlertDialogBuilder(this).setTitle(R.string.ask_title)
                .setMessage(getString(R.string.ask_text, who)).setCancelable(false)
                .setPositiveButton(R.string.accept) { _, _ -> answer(sid, true) }
                .setNegativeButton(R.string.reject) { _, _ -> answer(sid, false) }.showPad()
        }
        if (s.stationLost && lostDialog == null) {
            lostDialog = MaterialAlertDialogBuilder(this).setTitle(R.string.lost_title)
                .setMessage(R.string.err_concurrency).setCancelable(false)
                .setPositiveButton(R.string.close_room) { _, _ -> RoomService.send(this, RoomService.ACTION_CLOSE) }
                .setNegativeButton(R.string.keep_room) { _, _ -> RoomState.stationLost = false; RoomState.changed() }
                .setOnDismissListener { lostDialog = null }.showPad()
        }
        val avail = Updater.availableRelease
        if (avail != null) {
            updateBanner.visibility = View.VISIBLE
            updateBanner.text = getString(
                if (Updater.isRoomActive()) R.string.update_room_open_notice else R.string.update_available_banner,
                avail.version.raw
            )
        } else {
            updateBanner.visibility = View.GONE
        }
    }

    private fun answer(sid: String, ok: Boolean) {
        askDialog = null
        RoomService.send(this, RoomService.ACTION_ANSWER) {
            it.putExtra(RoomService.EXTRA_SID, sid); it.putExtra(RoomService.EXTRA_OK, ok)
        }
    }

    private var coresBusy = false

    /** "Update official cores": a progress dialog while it runs, then the result (or the error) in a dialog */
    private fun refreshCores() {
        if (coresBusy) return
        coresBusy = true
        val btn = findViewById<MaterialButton>(R.id.cores)
        btn.isEnabled = false
        val dp = resources.displayMetrics.density
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding((24 * dp).toInt(), (16 * dp).toInt(), (24 * dp).toInt(), (8 * dp).toInt())
        }
        val label = TextView(this).apply { text = getString(R.string.cores_checking) }
        val bar = LinearProgressIndicator(this).apply {
            isIndeterminate = true; max = 100
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { topMargin = (16 * dp).toInt() }
        }
        box.addView(label); box.addView(bar)
        val dlg = MaterialAlertDialogBuilder(this).setTitle(R.string.update_cores).setView(box).setCancelable(false).show()
        RoomState.trustStatus = getString(R.string.cores_checking); render()
        Thread {
            val res = TrustList.refresh(this, RoomService.roomDir(this).apply { mkdirs() }) { msg, pct ->
                runOnUiThread {
                    label.text = msg
                    if (pct in 0..100) { bar.isIndeterminate = false; bar.setProgressCompat(pct, true) } else bar.isIndeterminate = true
                }
            }
            runOnUiThread {
                coresBusy = false
                btn.isEnabled = true
                RoomState.trustStatus = getString(R.string.cores_result, res.text)
                if (isFinishing || isDestroyed) return@runOnUiThread
                try { dlg.dismiss() } catch (_: Exception) {}
                render()
                val note = if (res.ok && RoomService.running) "\n\n" + getString(R.string.cores_room_open) else ""
                showMessage(R.string.update_cores, getString(R.string.cores_result, res.text) + note)
            }
        }.start()
    }

    private fun showLicenses() {
        val text = assets.list("licenses")!!.sorted().joinToString("\n\n") { f ->
            "== $f ==\n" + assets.open("licenses/$f").bufferedReader().readText()
        }
        MaterialAlertDialogBuilder(this).setTitle(R.string.licenses).setMessage(text)
            .setPositiveButton(android.R.string.ok, null).showPad()
    }

    private fun checkForUpdates(manual: Boolean) {
        if (manual) {
            val known = Updater.availableRelease
            if (Updater.isRoomActive() && known != null) {
                render()
                showMessage(
                    R.string.update_available_title,
                    getString(R.string.update_room_open_notice, known.version.raw)
                )
                return
            }
            checkUpdateBtn.isEnabled = false
            checkUpdateBtn.text = getString(R.string.update_checking)
        }
        Updater.check(this) { result ->
            if (isFinishing || isDestroyed) return@check
            if (manual) {
                checkUpdateBtn.isEnabled = true
                checkUpdateBtn.text = getString(R.string.check_update)
            }
            render()
            when (result) {
                is Updater.CheckResult.Available -> {
                    if (Updater.isRoomActive()) {
                        if (manual) {
                            showMessage(
                                R.string.update_available_title,
                                getString(R.string.update_room_open_notice, result.release.version.raw)
                            )
                        }
                    } else if (manual || Updater.autoPromptedKey != result.release.tag) {
                        Updater.autoPromptedKey = result.release.tag
                        showUpdatePrompt(result.release)
                    }
                }
                is Updater.CheckResult.UpToDate -> {
                    if (manual) {
                        showMessage(
                            R.string.check_update,
                            getString(R.string.update_up_to_date, BuildConfig.VERSION_NAME)
                        )
                    }
                }
                is Updater.CheckResult.Unverified -> {
                    val key = "unverified:${result.version}"
                    if (manual || (!Updater.isRoomActive() && Updater.autoPromptedKey != key)) {
                        Updater.autoPromptedKey = key
                        showMessage(R.string.update_available_title, getString(R.string.update_not_verified))
                    }
                }
                is Updater.CheckResult.Error -> {
                    if (manual) {
                        showMessage(R.string.check_update, getString(R.string.update_check_failed, result.detail))
                    }
                }
            }
        }
    }

    private fun showUpdatePrompt(release: Updater.ReleaseInfo) {
        if (Updater.isRoomActive()) {
            showMessage(
                R.string.update_available_title,
                getString(R.string.update_room_open_notice, release.version.raw)
            )
            return
        }
        updateDialog?.dismiss()
        updateDialog = MaterialAlertDialogBuilder(this)
            .setTitle(R.string.update_available_title)
            .setMessage(getString(R.string.update_prompt_named, release.version.raw, release.name))
            .setPositiveButton(R.string.update_now) { _, _ -> beginUpdate(release) }
            .setNegativeButton(R.string.update_later, null)
            .setOnDismissListener { updateDialog = null }
            .showPad()
    }

    private fun beginUpdate(release: Updater.ReleaseInfo) {
        if (Updater.isRoomActive()) {
            showMessage(
                R.string.update_available_title,
                getString(R.string.update_room_open_notice, release.version.raw)
            )
            return
        }
        if (!packageManager.canRequestPackageInstalls()) {
            MaterialAlertDialogBuilder(this)
                .setTitle(R.string.update_unknown_sources_title)
                .setMessage(R.string.update_unknown_sources_msg)
                .setPositiveButton(R.string.update_open_settings) { _, _ ->
                    pendingInstallRelease = release
                    try {
                        val intent = Intent(
                            Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                            Uri.parse("package:$packageName")
                        )
                        unknownSourcesLauncher.launch(intent)
                    } catch (e: Exception) {
                        pendingInstallRelease = null
                        val detail = e.message?.takeIf { it.isNotBlank() } ?: e.javaClass.simpleName
                        showMessage(
                            R.string.update_unknown_sources_title,
                            getString(R.string.update_install_failed, detail)
                        )
                    }
                }
                .setNegativeButton(android.R.string.cancel, null)
                .showPad()
            return
        }
        downloadAndInstall(release)
    }

    private fun downloadAndInstall(release: Updater.ReleaseInfo) {
        val dp = resources.displayMetrics.density
        val padH = (24 * dp).toInt()
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(padH, (16 * dp).toInt(), padH, (8 * dp).toInt())
        }
        val label = TextView(this).apply {
            text = getString(R.string.update_downloading, release.version.raw)
        }
        val bar = LinearProgressIndicator(this).apply {
            max = 100
            isIndeterminate = release.expectedSize <= 0L
            progress = 0
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = (16 * dp).toInt() }
        }
        box.addView(label)
        box.addView(bar)

        val cancel = AtomicBoolean(false)
        downloadCancel = cancel
        downloadDialog?.dismiss()
        downloadDialog = MaterialAlertDialogBuilder(this)
            .setTitle(R.string.update_available_title)
            .setView(box)
            .setCancelable(false)
            .setNegativeButton(android.R.string.cancel) { _, _ -> cancel.set(true) }
            .showPad()

        Updater.startDownloadAndInstall(this, release, cancel, object : Updater.DownloadCallback {
            override fun onProgress(stage: Updater.Stage, percent: Int) {
                if (isFinishing || isDestroyed) return
                when (stage) {
                    Updater.Stage.DOWNLOADING -> {
                        if (!bar.isIndeterminate) {
                            bar.progress = percent
                            label.text = getString(R.string.update_downloading_pct, release.version.raw, percent)
                        } else {
                            label.text = getString(R.string.update_downloading, release.version.raw)
                        }
                    }
                    Updater.Stage.VERIFYING -> {
                        label.text = getString(R.string.update_verifying)
                        if (!bar.isIndeterminate) bar.progress = 100
                    }
                    Updater.Stage.INSTALLING -> {
                        label.text = getString(R.string.update_installing)
                        downloadDialog?.getButton(DialogInterface.BUTTON_NEGATIVE)?.isEnabled = false
                    }
                }
            }

            override fun onCommitted() {
                // Keep the dialog open until UpdateInstallReceiver opens the confirmation prompt.
            }

            override fun onError(error: Updater.DownloadError) {
                downloadCancel = null
                downloadDialog?.dismiss()
                downloadDialog = null
                if (isFinishing || isDestroyed) return
                when (error) {
                    Updater.DownloadError.Cancelled -> {}
                    Updater.DownloadError.RoomActive -> showMessage(
                        R.string.update_available_title,
                        getString(R.string.update_room_open_notice, release.version.raw)
                    )
                    Updater.DownloadError.PermissionRequired -> beginUpdate(release)
                    Updater.DownloadError.VerifyFailed -> showMessage(
                        R.string.update_available_title,
                        getString(R.string.update_verify_failed)
                    )
                    Updater.DownloadError.InvalidApk -> showMessage(
                        R.string.update_available_title,
                        getString(R.string.update_bad_apk)
                    )
                    Updater.DownloadError.DifferentSigner -> showMessage(
                        R.string.update_available_title,
                        getString(R.string.update_wrong_signer)
                    )
                    is Updater.DownloadError.Failed -> showMessage(
                        R.string.update_available_title,
                        getString(R.string.update_download_failed, error.detail)
                    )
                }
            }
        })
    }

    private fun showInstallResult(res: Updater.InstallResult) {
        render()
        val msg = when {
            res.success -> getString(R.string.update_install_success)
            res.cancelled -> getString(R.string.update_install_cancelled)
            else -> getString(R.string.update_install_failed, res.detail ?: "unknown")
        }
        showMessage(R.string.update_available_title, msg)
    }

    private fun showLobbyCoreOptions() {
        val arr = try { JSONArray(NativeHost.coreOptions()) } catch (_: Exception) { JSONArray() }
        if (arr.length() == 0) {
            Toast.makeText(this, R.string.core_wait_start, Toast.LENGTH_SHORT).show()
            return
        }
        val box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        var dlg: AlertDialog? = null
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val vals = o.getJSONArray("values")
            val values = Array(vals.length()) { vals.getString(it) }
            if (values.isEmpty()) continue
            val locked = o.optBoolean("locked", false)
            val key = o.getString("key"); val cur = o.getString("cur")
            val b = MaterialButton(this, null, com.google.android.material.R.attr.materialButtonOutlinedStyle).apply {
                text = o.getString("desc") + ": " + cur + if (locked) "\n(" + getString(R.string.locked) + ")" else ""
                isAllCaps = false; isEnabled = !locked
                layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                setOnClickListener {
                    MaterialAlertDialogBuilder(this@MainActivity).setTitle(o.getString("desc"))
                        .setSingleChoiceItems(values, values.indexOf(cur)) { d, which ->
                            if (!NativeHost.setCoreOption(key, values[which]))
                                Toast.makeText(this@MainActivity, R.string.core_set_failed, Toast.LENGTH_SHORT).show()
                            d.dismiss(); dlg?.dismiss(); showLobbyCoreOptions()
                        }.showPad()
                }
            }
            box.addView(b)
        }
        coreOptsDialog?.dismiss()
        dlg = MaterialAlertDialogBuilder(this).setTitle(R.string.menu_core).setView(ScrollView(this).apply { addView(box) })
            .setPositiveButton(android.R.string.ok, null).showPad()
        coreOptsDialog = dlg
    }

    private fun showMessage(titleRes: Int, message: String) {
        MaterialAlertDialogBuilder(this)
            .setTitle(titleRes)
            .setMessage(message)
            .setPositiveButton(android.R.string.ok, null)
            .showPad()
    }
}
