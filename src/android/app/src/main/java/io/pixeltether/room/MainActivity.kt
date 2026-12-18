package io.pixeltether.room

import android.Manifest
import android.animation.ObjectAnimator
import android.animation.PropertyValuesHolder
import android.animation.ValueAnimator
import android.content.BroadcastReceiver
import android.content.Context
import android.content.IntentFilter
import android.content.res.Configuration
import androidx.activity.OnBackPressedCallback
import android.content.DialogInterface
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.net.wifi.WifiManager
import android.provider.OpenableColumns
import android.text.InputFilter
import android.text.TextUtils
import android.view.LayoutInflater
import android.view.View
import android.view.WindowManager
import android.view.animation.AccelerateDecelerateInterpolator
import android.view.inputmethod.EditorInfo
import android.widget.ImageView
import android.widget.Toast
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import com.google.android.material.button.MaterialButton
import com.google.android.material.card.MaterialCardView
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.google.android.material.progressindicator.LinearProgressIndicator
import com.google.android.material.textfield.TextInputEditText
import org.json.JSONArray
import java.util.concurrent.atomic.AtomicBoolean

class MainActivity : PadActivity() {
    companion object { private var gameLaunched = false; private var localGameLaunched = false; private var introShown = false }
    private var intro: IntroView? = null

    /** the main screen's pages (one visible at a time); Back goes one page up */
    enum class Page { HOME, MULTI, CREATE, SEARCH, CONSOLE }
    private var page = Page.HOME
    private var wasServer = false
    private var wasConsole = false
    private var scanRx: BroadcastReceiver? = null
    private var scanning = false

    private lateinit var buddy: PixeltheView
    private lateinit var status: TextView
    private lateinit var hint: TextView
    private lateinit var createClosedBox: View
    private lateinit var createLobbyBox: View
    private lateinit var namePlate: MaterialCardView
    private lateinit var nameValue: TextView
    private var roomNameVal = ""
    private lateinit var keep: MaterialCardView
    private lateinit var keepState: TextView
    private lateinit var openClose: MaterialCardView
    private lateinit var openCloseText: TextView
    private lateinit var closeRoom: MaterialCardView
    private lateinit var consoleRoom: MaterialButton
    private lateinit var consoleCard: View
    private lateinit var consoleInfo: TextView
    private lateinit var pairBox: View
    private lateinit var pairPrompt: TextView
    private lateinit var pairCode: TextView
    private lateinit var pairConfirm: MaterialButton
    private lateinit var pairReject: MaterialButton
    private lateinit var consolePlay: MaterialButton
    private lateinit var lobbySysIcon: ImageView
    private lateinit var lobbyRoomName: TextView
    private lateinit var lobbySysBadge: TextView
    private lateinit var lobbyLiveBadge: TextView
    private lateinit var lobbyMarquee: TextView
    private lateinit var playersGrid: SlotGrid
    private lateinit var startWarn: TextView
    private lateinit var start: MaterialCardView
    private lateinit var startText: TextView
    private lateinit var lobbyActions: TileGrid
    private lateinit var end: MaterialCardView
    private lateinit var stats: TextView
    private lateinit var updateBanner: TextView
    private lateinit var checkUpdateBtn: MaterialCardView
    private lateinit var bandGroup: TileGrid
    private lateinit var band24: MaterialCardView
    private lateinit var band5: MaterialCardView
    private lateinit var bandNote: TextView
    private lateinit var qualityGroup: TileGrid
    private lateinit var q0: MaterialCardView
    private lateinit var q1: MaterialCardView
    private lateinit var q2: MaterialCardView
    private lateinit var qualityHint: TextView
    private lateinit var systemGroup: TileGrid
    private lateinit var sysGba: MaterialCardView
    private lateinit var sysNes: MaterialCardView
    private lateinit var sysSnes: MaterialCardView
    private lateinit var sysNeo: MaterialCardView
    private lateinit var sysGb: MaterialCardView
    private lateinit var sysPsx: MaterialCardView
    private lateinit var sysN64: MaterialCardView
    private lateinit var sysGeneric: MaterialCardView
    private lateinit var roomCapText: TextView
    private lateinit var extraOptsGrid: TileGrid
    private lateinit var bgOff: MaterialCardView
    private lateinit var bgOffState: TextView
    private lateinit var playLocal: MaterialCardView
    private lateinit var playLocalState: TextView
    private lateinit var localBox: TileGrid
    private lateinit var pickRom: MaterialCardView
    private lateinit var pickRomIcon: ImageView
    private lateinit var pickFolder: MaterialCardView
    private lateinit var romText: TextView
    private lateinit var saveText: TextView
    private lateinit var gameScreen: MaterialCardView
    private lateinit var lobbyCoreOpts: MaterialCardView
    private lateinit var nativeGamesGrid: TileGrid
    private val nativeGameTiles = HashMap<String, MaterialCardView>()
    private var pendingNativeGame: NativeGameSpec? = null
    private var nativeDialog: AlertDialog? = null
    private var nativeCopyDialog: AlertDialog? = null
    private var nativeCopyCancel: AtomicBoolean? = null
    private var relaunchingNative = false
    private var pendingNativeRelaunch: Runnable? = null
    private val mainHandler = android.os.Handler(android.os.Looper.getMainLooper())
    private var launchBusy: AlertDialog? = null
    private var nameDialog: AlertDialog? = null
    private val romDoc = OpenDoc()
    private val nativeDiscDoc = OpenDoc()
    private val nativeDiscPicker = registerForActivityResult(nativeDiscDoc) { u ->
        val g = pendingNativeGame
        pendingNativeGame = null
        if (u != null && g != null) onNativeDiscPicked(g, u)
    }
    private val romPicker = registerForActivityResult(romDoc) { u -> if (u != null) {
        val sys = selectedSys()
        val n = displayName(u)
        if (sys.isLockstep) {
            val ext = n.substringAfterLast('.', "").lowercase()
            if (ext !in sys.exts) {
                Toast.makeText(this, getString(R.string.play_bad_ext, sys.exts.joinToString(", ") { ".$it" }), Toast.LENGTH_LONG).show()
                return@registerForActivityResult
            }
        }
        persist(u, false); RoomPrefs.setRom(this, sys, u, n); renderOptions() } }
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
    private data class SlotView(
        val root: View,
        val stripe: View,
        val avatar: PlayerAvatarView,
        val name: TextView,
        val blink: TextView,
        val sub: TextView,
        val progress: LinearProgressIndicator,
        val badge: TextView,
        val flash: View
    )
    private val slotViews = ArrayList<SlotView>()
    private val prevSlotStates = IntArray(4)
    private val pulseAnims = HashMap<View, ObjectAnimator>()
    private var activityStarted = false
    private var blinkRunning = false
    private var blinkOn = true
    private val blinkTick = object : Runnable {
        override fun run() {
            if (!blinkRunning) return
            blinkOn = !blinkOn
            for (sv in slotViews) {
                if (sv.root.visibility == View.VISIBLE && sv.blink.tag == true) {
                    sv.blink.visibility = if (blinkOn) View.VISIBLE else View.INVISIBLE
                }
            }
            playersGrid.postDelayed(this, 550L)
        }
    }
    private var askDialog: AlertDialog? = null
    private var askSid: String? = null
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
        pendingNativeGame = NativeGames.of(savedInstanceState?.getString("pending_native_game"))
        setContentView(R.layout.activity_main)
        buddy = findViewById(R.id.buddy); status = findViewById(R.id.status); hint = findViewById(R.id.hint)
        createClosedBox = findViewById(R.id.createClosedBox)
        createLobbyBox = findViewById(R.id.createLobbyBox)
        namePlate = findViewById(R.id.namePlate); nameValue = findViewById(R.id.nameValue)
        keep = findViewById(R.id.keep); keepState = findViewById(R.id.keepState)
        openClose = findViewById(R.id.openClose); openCloseText = findViewById(R.id.openCloseText)
        closeRoom = findViewById(R.id.closeRoom)
        consoleRoom = findViewById(R.id.consoleRoom); consoleCard = findViewById(R.id.consoleCard)
        consoleInfo = findViewById(R.id.consoleInfo); pairBox = findViewById(R.id.pairBox)
        pairPrompt = findViewById(R.id.pairPrompt); pairCode = findViewById(R.id.pairCode)
        pairConfirm = findViewById(R.id.pairConfirm); pairReject = findViewById(R.id.pairReject)
        consolePlay = findViewById(R.id.consolePlay)
        lobbySysIcon = findViewById(R.id.lobbySysIcon)
        lobbyRoomName = findViewById(R.id.lobbyRoomName)
        lobbySysBadge = findViewById(R.id.lobbySysBadge)
        lobbyLiveBadge = findViewById(R.id.lobbyLiveBadge)
        lobbyMarquee = findViewById(R.id.lobbyMarquee)
        playersGrid = findViewById(R.id.players)
        startWarn = findViewById(R.id.startWarn)
        start = findViewById(R.id.start); startText = findViewById(R.id.startText)
        lobbyActions = findViewById(R.id.lobbyActions)
        end = findViewById(R.id.end); stats = findViewById(R.id.stats)
        updateBanner = findViewById(R.id.updateBanner); checkUpdateBtn = findViewById(R.id.checkUpdate)

        bandGroup = findViewById(R.id.bandGroup); band24 = findViewById(R.id.band24); band5 = findViewById(R.id.band5)
        bandNote = findViewById(R.id.bandNote)
        qualityGroup = findViewById(R.id.qualityGroup)
        q0 = findViewById(R.id.q0); q1 = findViewById(R.id.q1); q2 = findViewById(R.id.q2)
        qualityHint = findViewById(R.id.qualityHint)
        systemGroup = findViewById(R.id.systemGroup)
        sysGba = findViewById(R.id.sysGba); sysNes = findViewById(R.id.sysNes)
        sysSnes = findViewById(R.id.sysSnes); sysNeo = findViewById(R.id.sysNeo)
        sysGb = findViewById(R.id.sysGb); sysPsx = findViewById(R.id.sysPsx); sysN64 = findViewById(R.id.sysN64)
        sysGeneric = findViewById(R.id.sysGeneric)
        roomCapText = findViewById(R.id.roomCapText)
        extraOptsGrid = findViewById(R.id.extraOptsGrid)
        bgOff = findViewById(R.id.bgOff); bgOffState = findViewById(R.id.bgOffState)
        playLocal = findViewById(R.id.playLocal); playLocalState = findViewById(R.id.playLocalState)
        localBox = findViewById(R.id.localBox)
        pickRom = findViewById(R.id.pickRom); pickRomIcon = findViewById(R.id.pickRomIcon)
        pickFolder = findViewById(R.id.pickFolder)
        romText = findViewById(R.id.romText); folderText = findViewById(R.id.folderText); saveText = findViewById(R.id.saveText)
        gameScreen = findViewById(R.id.gameScreen)
        lobbyCoreOpts = findViewById(R.id.lobbyCoreOpts)
        nativeGamesGrid = findViewById(R.id.nativeGamesGrid)
        buildNativeGamesGrid()

        // Option, lobby action, and native games grids hug their tiles' natural height so 1-2 tile rows stay compact on wide screens.
        for (grid in listOf(bandGroup, qualityGroup, localBox, extraOptsGrid, lobbyActions, nativeGamesGrid)) grid.compact = true

        // Pixel player-cap badges ("4P" / "2P") on every system tile.
        findViewById<TextView>(R.id.sysGbaCap).text = getString(R.string.cap_badge, 4)
        findViewById<TextView>(R.id.sysNesCap).text = getString(R.string.cap_badge, 2)
        findViewById<TextView>(R.id.sysSnesCap).text = getString(R.string.cap_badge, 2)
        findViewById<TextView>(R.id.sysNeoCap).text = getString(R.string.cap_badge, 2)
        findViewById<TextView>(R.id.sysGbCap).text = getString(R.string.cap_badge, 2)
        findViewById<TextView>(R.id.sysPsxCap).text = getString(R.string.cap_badge, 2)
        findViewById<TextView>(R.id.sysN64Cap).text = getString(R.string.cap_badge, 4)
        findViewById<TextView>(R.id.sysGenericCap).text = getString(R.string.cap_badge, 4)

        val prefs = getSharedPreferences("room", MODE_PRIVATE)
        roomNameVal = prefs.getString("name", Build.MODEL.take(22)).orEmpty().ifEmpty { Build.MODEL.take(22) }
        nameValue.text = currentRoomName()
        Tiles.attach(namePlate)
        namePlate.contentDescription = getString(R.string.room_name) + ": " + currentRoomName()
        namePlate.setOnClickListener { showRoomNameDialog() }

        attachMintButton(openClose)
        attachMintButton(start)

        val wifi = applicationContext.getSystemService(WIFI_SERVICE) as WifiManager
        val has5 = wifi.is5GHzBandSupported
        if (!has5) {
            RoomPrefs.setBand5(this, false)
            bandNote.visibility = View.VISIBLE
        }
        band24.setOnClickListener { RoomPrefs.setBand5(this, false); renderOptions() }
        band5.setOnClickListener { if (has5) { RoomPrefs.setBand5(this, true); renderOptions() } }
        q0.setOnClickListener { RoomPrefs.setQuality(this, RoomPrefs.Q_NORMAL); renderOptions() }
        q1.setOnClickListener { RoomPrefs.setQuality(this, RoomPrefs.Q_OPTIMIZED); renderOptions() }
        q2.setOnClickListener { RoomPrefs.setQuality(this, RoomPrefs.Q_TURBO); renderOptions() }

        sysGba.setOnClickListener { RoomPrefs.setRoomSys(this, Sys.GBA); render() }
        sysNes.setOnClickListener { RoomPrefs.setRoomSys(this, Sys.NES); render() }
        sysSnes.setOnClickListener { RoomPrefs.setRoomSys(this, Sys.SNES); render() }
        sysGb.setOnClickListener { RoomPrefs.setRoomSys(this, Sys.GB); render() }
        sysPsx.setOnClickListener { RoomPrefs.setRoomSys(this, Sys.PSX); render() }
        sysN64.setOnClickListener { RoomPrefs.setRoomSys(this, Sys.N64); render() }
        sysGeneric.setOnClickListener { RoomPrefs.setRoomSys(this, Sys.GENERIC); render() }
        sysNeo.setOnClickListener {
            if (Cores.neoGeoAvailable(this)) { RoomPrefs.setRoomSys(this, Sys.NEOGEO); render() }
        }

        playLocal.setOnClickListener {
            if (selectedSys().isGeneric) {
                RoomPrefs.setPlayLocalNative(this, !RoomPrefs.playLocalNative(this))
            } else {
                RoomPrefs.setPlayLocal(this, !RoomPrefs.playLocal(this))
            }
            renderOptions()
        }
        keep.setOnClickListener {
            RoomService.setKeep(this, !RoomService.keep(this))
            renderOptions()
        }
        bgOff.setOnClickListener {
            RoomPrefs.setBgOff(this, !RoomPrefs.bgOff(this))
            renderOptions()
        }
        pickFolder.setOnClickListener { folderPicker.launch(RoomPrefs.folderUri(this)) }
        pickRom.setOnClickListener {
            if (selectedSys().isGeneric) {
                pickRoomNativeGame()
            } else {
                romDoc.initial = SaveFolder.romsDir(this); romPicker.launch(arrayOf("*/*"))
            }
        }

        // Cartridge-style player slots (P1..P4) shown in Stage 3 (Lobby).
        val inflater = LayoutInflater.from(this)
        for (i in 0 until 4) {
            val v = inflater.inflate(R.layout.item_player_slot, playersGrid, false)
            val sv = SlotView(
                root = v,
                stripe = v.findViewById(R.id.slotStripe),
                avatar = v.findViewById(R.id.slotAvatar),
                name = v.findViewById(R.id.slotName),
                blink = v.findViewById(R.id.slotBlink),
                sub = v.findViewById(R.id.slotSub),
                progress = v.findViewById(R.id.slotProgress),
                badge = v.findViewById(R.id.slotBadge),
                flash = v.findViewById(R.id.slotFlash)
            )
            sv.avatar.slotColor = PlayerAvatarView.SLOT_COLORS[i]
            sv.flash.setBackgroundColor(PlayerAvatarView.SLOT_COLORS[i])
            playersGrid.addView(v)
            slotViews += sv
        }

        findViewById<View>(R.id.settings).setOnClickListener { startActivity(Intent(this, SettingsActivity::class.java)) }
        gameScreen.setOnClickListener {
            if (RoomState.isLocalLockstep) openLocalLockstepGame()
            else startActivity(Intent(this, GameActivity::class.java))
        }
        lobbyCoreOpts.setOnClickListener { showLobbyCoreOptions() }
        openClose.setOnClickListener {
            if (!RoomState.isServerActive && !RoomState.isConsoleActive) {
                pendingOpenConsole = false
                if (permissionsOk()) preflight()
            }
        }
        closeRoom.setOnClickListener {
            if (RoomState.isServerActive) RoomService.send(this, RoomService.ACTION_CLOSE)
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
        findViewById<View>(R.id.cores).setOnClickListener { refreshCores() }
        findViewById<View>(R.id.licenses).setOnClickListener { showLicenses() }
        checkUpdateBtn.setOnClickListener { checkForUpdates(manual = true) }
        updateBanner.setOnClickListener {
            val rel = Updater.availableRelease ?: return@setOnClickListener
            if (Updater.isRoomActive()) {
                showMessage(R.string.update_available_title, getString(R.string.update_room_open_notice, rel.version.raw))
            } else {
                showUpdatePrompt(rel)
            }
        }
        findViewById<View>(R.id.exitApp).setOnClickListener { exitApp() }
        setupPages(savedInstanceState)
        if (savedInstanceState == null && Updater.shouldAutoCheck(this)) {
            checkForUpdates(manual = false)
        }
        focusPage()
        val restartedNative = savedInstanceState == null && handleNativeGameIntent(intent)
        if (savedInstanceState == null && !restartedNative && !introShown && IntroView.animationsOn(this)) {
            introShown = true
            val v = IntroView(this) { intro = null; focusPage() }
            intro = v
            findViewById<ViewGroup>(android.R.id.content).addView(v, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleNativeGameIntent(intent)
    }

    override fun onResume() {
        super.onResume()
        if (relaunchingNative) {
            relaunchingNative = false
        } else if (NativeGameSession.activeParams != null) {
            // Returned to MainActivity normally (game quit without requesting a restart).
            NativeGameSession.clear()
        }
    }

    private fun isNativeGameProcessAlive(): Boolean {
        val target = "$packageName:nativegame"
        val am = getSystemService(Context.ACTIVITY_SERVICE) as? android.app.ActivityManager ?: return false
        return am.runningAppProcesses?.any { it.processName == target } == true
    }

    private fun scheduleNativeRelaunch(params: NativeGameLaunchParams, roomNetwork: android.net.Network?) {
        pendingNativeRelaunch?.let { mainHandler.removeCallbacks(it) }
        relaunchingNative = true
        NativeGameSession.markLaunched(params, roomNetwork)
        var attempts = 0
        val task = object : Runnable {
            override fun run() {
                if (isFinishing || isDestroyed) return
                if (isNativeGameProcessAlive() && attempts++ < 15) {
                    mainHandler.postDelayed(this, 40L)
                    return
                }
                pendingNativeRelaunch = null
                NativeGameActivity.launchFromParams(this@MainActivity, params, roomNetwork)
            }
        }
        pendingNativeRelaunch = task
        if (isNativeGameProcessAlive()) {
            mainHandler.postDelayed(task, 40L)
        } else {
            task.run()
        }
    }

    /**
     * Handles restarts handed to this launch activity by libmelee.so (re-sending the exact same
     * solo or room extras so room mode survives) and explicit exits back to MainActivity.
     */
    private fun handleNativeGameIntent(i: Intent?): Boolean {
        if (i == null) return false
        if (i.getBooleanExtra(NativeGameActivity.EXTRA_NATIVE_GAME_EXIT, false)) {
            pendingNativeRelaunch?.let { mainHandler.removeCallbacks(it) }
            pendingNativeRelaunch = null
            relaunchingNative = false
            NativeGameSession.clear()
            return false
        }
        val explicitRestart = i.getBooleanExtra(NativeGameActivity.EXTRA_NATIVE_GAME_RESTART, false)
        val launcherAction = i.action == Intent.ACTION_MAIN && i.hasCategory(Intent.CATEGORY_LAUNCHER)
        val params = when {
            explicitRestart -> NativeGameActivity.readLaunchParams(i) ?: NativeGameSession.activeParams
            launcherAction -> NativeGameSession.activeParams
            else -> null
        } ?: return false

        if (params.roomMode) {
            val hasExplicitCreds = params.extraEnv.any { it.startsWith("PT_MELEE_ROOM_SID=") }
            val stillInRoom = if (params.localHost) RoomState.isLocalLockstep else RoomJoin.isJoined
            if (!stillInRoom && !hasExplicitCreds) {
                NativeGameSession.clear()
                return false
            }
        }
        val roomNet = if (params.roomMode && !params.localHost) {
            RoomJoin.activeNetwork ?: NativeGameSession.activeRoomNetwork
        } else {
            null
        }
        RoomLog.add(this, "native ${params.gameId}: relaunching after self-restart (room=${params.roomMode})")
        scheduleNativeRelaunch(params, roomNet)
        return true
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
        pendingNativeRelaunch?.let { mainHandler.removeCallbacks(it) }
        pendingNativeRelaunch = null
        relaunchingNative = false
        NativeGameSession.clear()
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
        activityStarted = true
        RoomState.listen(listener)
        Updater.installListener = installListener
        render()
        Updater.consumePendingInstallResult()?.let { showInstallResult(it) }
    }

    override fun onStop() {
        activityStarted = false
        stopAnimations()
        if (Updater.installListener === installListener) Updater.installListener = null
        RoomState.unlisten(listener)
        super.onStop()
    }

    override fun onSaveInstanceState(out: Bundle) {
        super.onSaveInstanceState(out)
        out.putString("page", page.name)
        pendingNativeGame?.let { out.putString("pending_native_game", it.id) }
    }

    /* ---------------------------------------------------------------- pages */

    private fun setupPages(saved: Bundle?) {
        page = saved?.getString("page")?.let { runCatching { Page.valueOf(it) }.getOrNull() } ?: when {
            RoomState.isServerActive -> Page.CREATE
            RoomState.isConsoleActive -> Page.CONSOLE
            else -> Page.HOME
        }
        wasServer = RoomState.isServerActive; wasConsole = RoomState.isConsoleActive
        findViewById<View>(R.id.tileSolo).setOnClickListener { startActivity(Intent(this, PlayActivity::class.java)) }
        findViewById<View>(R.id.tileMulti).setOnClickListener { showPage(Page.MULTI) }
        findViewById<View>(R.id.tileCreate).setOnClickListener { showPage(Page.CREATE) }
        findViewById<View>(R.id.tileSearch).setOnClickListener { showPage(Page.SEARCH) }
        findViewById<View>(R.id.tileConsole).setOnClickListener { showPage(Page.CONSOLE) }
        findViewById<View>(R.id.back).setOnClickListener { goUp() }
        findViewById<View>(R.id.searchScan).setOnClickListener { startSearch() }
        findViewById<View>(R.id.joinPlay).setOnClickListener { startActivity(Intent(this, PlayActivity::class.java)) }
        findViewById<View>(R.id.joinPlayNative).setOnClickListener { openJoinedNativeGamePicker() }
        findViewById<View>(R.id.joinLeave).setOnClickListener { RoomJoin.leave(this); render() }
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (page != Page.HOME) goUp()
                else { isEnabled = false; onBackPressedDispatcher.onBackPressed(); isEnabled = true }
            }
        })
        applyShape()
        showPage(page)
    }

    private fun goUp() = showPage(when (page) { Page.HOME, Page.MULTI -> Page.HOME; else -> Page.MULTI })

    private fun showPage(p: Page) {
        page = p
        val ids = mapOf(Page.HOME to R.id.pageHome, Page.MULTI to R.id.pageMulti, Page.CREATE to R.id.pageCreate,
                        Page.SEARCH to R.id.pageSearch, Page.CONSOLE to R.id.pageConsole)
        for ((k, id) in ids) findViewById<View>(id).visibility = if (k == p) View.VISIBLE else View.GONE
        findViewById<View>(R.id.back).visibility = if (p == Page.HOME) View.GONE else View.VISIBLE
        val appTitle = findViewById<View>(R.id.appTitle)
        val title = findViewById<TextView>(R.id.pageTitle)
        val t = when (p) { Page.HOME -> 0; Page.MULTI -> R.string.page_multi; Page.CREATE -> R.string.page_create
                           Page.SEARCH -> R.string.page_search; Page.CONSOLE -> R.string.page_console }
        if (t == 0) {
            appTitle.visibility = View.VISIBLE
            title.visibility = View.GONE
        } else {
            appTitle.visibility = View.GONE
            title.visibility = View.VISIBLE
            title.setText(t)
        }
        findViewById<TextView>(R.id.bottomHint).setText(
            if (p == Page.HOME) R.string.hint_bar_home else R.string.hint_bar_nav
        )
        applyBuddyHeight()
        // status/hint visibility on CREATE is driven by render() (marquee when open, errors only when closed)
        status.visibility = if (p == Page.CONSOLE) View.VISIBLE else View.GONE
        hint.visibility = if (p == Page.CONSOLE) View.VISIBLE else View.GONE
        if (p == Page.SEARCH) startSearch() else stopSearch()
        findViewById<ScrollView>(R.id.scroll).scrollTo(0, 0)
        render()
        focusPage()
    }

    private fun sysTileFor(s: Sys): MaterialCardView = when (s) {
        Sys.NES -> sysNes
        Sys.SNES -> sysSnes
        Sys.NEOGEO -> sysNeo
        Sys.GB -> sysGb
        Sys.PSX -> sysPsx
        Sys.N64 -> sysN64
        Sys.GENERIC -> sysGeneric
        else -> sysGba
    }

    /** the first thing a gamepad / D-pad lands on, per page */
    private fun focusPage() {
        when (page) {
            Page.HOME -> findViewById<View>(R.id.tileSolo)?.requestFocus()
            Page.MULTI -> findViewById<View>(R.id.tileCreate)?.requestFocus()
            Page.CREATE -> {
                if (RoomState.isServerActive) {
                    val target = listOf(start, gameScreen, lobbyCoreOpts, end, closeRoom)
                        .firstOrNull { it.visibility == View.VISIBLE && it.isEnabled && it.isFocusable }
                        ?: findViewById(R.id.back)
                    target?.requestFocus()
                } else {
                    val target = listOf(sysTileFor(selectedSys()), sysGba, namePlate, openClose)
                        .firstOrNull { it.visibility == View.VISIBLE && it.isEnabled && it.isFocusable }
                        ?: findViewById(R.id.back)
                    target?.requestFocus()
                }
            }
            Page.SEARCH -> findViewById<View>(R.id.searchScan)?.requestFocus()
            Page.CONSOLE -> findViewById<View>(R.id.consoleRoom)?.requestFocus()
        }
    }

    override fun onConfigurationChanged(c: Configuration) { super.onConfigurationChanged(c); applyShape() }

    /**
     * Adapts Pixelthe height, tile icon size, and responsive padding to phones, 4:3 handhelds, and tablets.
     * Grids stretch across the full screen width (no 900/1000dp cap); form pages keep a comfortable reading width.
     */
    private fun applyShape() {
        val cfg = resources.configuration
        val dp = resources.displayMetrics.density
        Tiles.fitIcons(findViewById(R.id.homeTiles))
        Tiles.fitIcons(nativeGamesGrid)
        Tiles.fitIcons(findViewById(R.id.multiTiles))
        Tiles.fitIcons(systemGroup)
        applyBuddyHeight()

        val sidePad = ((if (cfg.screenWidthDp >= 840) 32 else 16) * dp).toInt()
        val topPad = ((if (cfg.screenHeightDp < 480) 10 else 16) * dp).toInt()
        val botPad = (16 * dp).toInt()
        val content = findViewById<View>(R.id.content)
        content.setPadding(sidePad, topPad, sidePad, botPad)
        val lp = content.layoutParams as android.widget.FrameLayout.LayoutParams
        lp.width = ViewGroup.LayoutParams.MATCH_PARENT
        content.layoutParams = lp

        // CREATE ROOM uses responsive tile grids that stretch full width like Home / Multiplayer;
        // Search and Console Link still hold narrow form controls, so cap only those on tablets.
        val formMaxW = (680 * dp).toInt()
        val availPx = (cfg.screenWidthDp * dp).toInt() - sidePad * 2
        val formW = if (availPx > formMaxW) formMaxW else ViewGroup.LayoutParams.MATCH_PARENT
        for (id in intArrayOf(R.id.pageSearch, R.id.pageConsole)) {
            val v = findViewById<View>(id)
            val vlp = v.layoutParams as LinearLayout.LayoutParams
            vlp.width = formW
            vlp.gravity = android.view.Gravity.CENTER_HORIZONTAL
            v.layoutParams = vlp
        }
    }

    /** Keeps Pixelthe prominent on Home and more compact on the multiplayer pages. */
    private fun applyBuddyHeight() {
        val cfg = resources.configuration
        val wide = cfg.screenWidthDp > cfg.screenHeightDp
        val dp = resources.displayMetrics.density
        val hDp = if (page == Page.HOME) {
            if (wide) (cfg.screenHeightDp * (if (cfg.screenHeightDp < 480) 0.16f else 0.24f)).coerceIn(56f, 130f)
            else 140f
        } else {
            if (wide) (cfg.screenHeightDp * (if (cfg.screenHeightDp < 480) 0.12f else 0.16f)).coerceIn(48f, 84f)
            else 80f
        }
        val hPx = (hDp * dp).toInt()
        if (buddy.layoutParams.height != hPx) {
            buddy.layoutParams = buddy.layoutParams.apply { height = hPx }
        }
    }

    /* ---------------------------------------------------------------- find a room */

    private fun startSearch() {
        if (!permissionsOkQuiet()) return
        val info = findViewById<TextView>(R.id.searchInfo)
        val wifi = applicationContext.getSystemService(WIFI_SERVICE) as WifiManager
        if (!wifi.isWifiEnabled) { info.setText(R.string.search_wifi_off); showRoomsQuiet(); return }
        val lm = getSystemService(LOCATION_SERVICE) as android.location.LocationManager
        if (!lm.isLocationEnabled) {          // Android hides the Wi-Fi list while location is off
            info.setText(R.string.search_location_off)
            MaterialAlertDialogBuilder(this).setTitle(R.string.page_search).setMessage(R.string.search_location_off)
                .setPositiveButton(R.string.search_open_location) { _, _ ->
                    try { startActivity(Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS)) } catch (_: Exception) {}
                }.setNegativeButton(android.R.string.cancel, null).showPad()
            return
        }
        if (scanRx == null) {
            scanRx = object : BroadcastReceiver() {
                override fun onReceive(c: Context, i: Intent) { scanning = false; showRooms() }
            }
            val f = IntentFilter(WifiManager.SCAN_RESULTS_AVAILABLE_ACTION)
            if (Build.VERSION.SDK_INT >= 33) registerReceiver(scanRx, f, Context.RECEIVER_NOT_EXPORTED) else registerReceiver(scanRx, f)
        }
        @Suppress("DEPRECATION")
        val started = try { wifi.startScan() } catch (_: Exception) { false }
        scanning = started
        info.setText(if (started) R.string.search_scanning else R.string.search_throttled)
        showRooms()
        // some phones never send the "results ready" broadcast: show what is there after a few seconds anyway
        info.postDelayed({ if (scanning && page == Page.SEARCH) { scanning = false; showRooms() } }, 8000)
        render()
    }

    private fun stopSearch() {
        scanning = false
        scanRx?.let { try { unregisterReceiver(it) } catch (_: Exception) {} }
        scanRx = null
    }

    /** PixelTether rooms in the last scan: phones (DIRECT-PT-*) and consoles (PixelTether-*), strongest first */
    private fun showRoomsQuiet() { scanning = false; findViewById<LinearLayout>(R.id.roomList).removeAllViews() }

    @android.annotation.SuppressLint("MissingPermission")
    private fun showRooms() {
        val wifi = applicationContext.getSystemService(WIFI_SERVICE) as WifiManager
        val rooms = try { wifi.scanResults } catch (e: SecurityException) {
                RoomLog.add(this, "search: Wi-Fi list refused (${e.message})")
                scanning = false
                findViewById<TextView>(R.id.searchInfo).setText(R.string.search_need_location)
                findViewById<LinearLayout>(R.id.roomList).removeAllViews()
                return
            } catch (_: Exception) { emptyList() }
            .mapNotNull { r ->
                @Suppress("DEPRECATION") val ssid = r.SSID ?: return@mapNotNull null
                if (ssid.startsWith("DIRECT-PT-") || (ssid.startsWith("PixelTether-") && '.' !in ssid))
                    Triple(ssid, r.level, r.frequency) else null    // "PixelTether-a.b": a console calling one console
            }.groupBy { it.first }.map { (_, v) -> v.maxBy { it.second } }.sortedByDescending { it.second }
        val box = findViewById<LinearLayout>(R.id.roomList)
        box.removeAllViews()
        val info = findViewById<TextView>(R.id.searchInfo)
        if (!scanning) info.text = if (rooms.isEmpty()) getString(R.string.search_none) else getString(R.string.search_found, rooms.size)
        val dp = resources.displayMetrics.density
        for ((ssid, level, freq) in rooms) {
            val shown = ssid.removePrefix("DIRECT-PT-").removePrefix("PixelTether-")
            val band = if (freq > 4900) "5 GHz" else "2.4 GHz"
            val bars = WifiManager.calculateSignalLevel(level, 4)
            val row = MaterialButton(this, null, com.google.android.material.R.attr.materialButtonOutlinedStyle).apply {
                text = getString(R.string.search_room_row, shown, band) + "  " + "▮".repeat(bars + 1)
                isAllCaps = false
                typeface = android.graphics.Typeface.MONOSPACE
                backgroundTintList = android.content.res.ColorStateList.valueOf(0xFF231F46.toInt())
                strokeColor = androidx.core.content.ContextCompat.getColorStateList(this@MainActivity, R.color.tile_stroke)
                strokeWidth = (2 * dp).toInt()
                cornerRadius = (4 * dp).toInt()
                layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                    .apply { topMargin = (6 * dp).toInt() }
                setOnClickListener { askJoin(ssid) }
            }
            box.addView(row)
        }
    }

    /** a phone room: join it as a player (Wi-Fi of the room, pairing accepted on the other phone, then play) */
    private fun askJoin(ssid: String) {
        val shown = RoomJoin.roomName(ssid)
        if (RoomState.isServerActive || RoomState.isConsoleActive) {
            MaterialAlertDialogBuilder(this).setTitle(getString(R.string.search_join_title, shown))
                .setMessage(R.string.join_close_own_room).setPositiveButton(android.R.string.ok, null).showPad(); return
        }
        MaterialAlertDialogBuilder(this).setTitle(getString(R.string.search_join_title, shown))
            .setMessage(if (ssid.startsWith("DIRECT-PT-")) R.string.join_explain else R.string.join_explain_console)
            .setPositiveButton(R.string.search_join) { _, _ -> doJoin(ssid) }
            .setNegativeButton(android.R.string.cancel, null).showPad()
    }

    private fun doJoin(ssid: String) {
        val me = currentRoomName()
        val msg = TextView(this).apply { setPadding(64, 32, 64, 8); textSize = 16f }
        val dlg = MaterialAlertDialogBuilder(this).setTitle(getString(R.string.search_join_title, RoomJoin.roomName(ssid)))
            .setView(msg).setCancelable(false)
            .setNegativeButton(android.R.string.cancel) { _, _ -> RoomJoin.leave(this); render() }.showPad()
        stopSearch()
        RoomJoin.join(this, ssid, me, object : RoomJoin.Listener {
            override fun onStep(text: String) { msg.text = text; buddy.mode = PixeltheView.Mode.WORKING }
            override fun onJoined(room: String) {
                dlg.dismiss(); render()
                buddy.mode = PixeltheView.Mode.SUCCESS
            }
            override fun onFailed(text: String) {
                dlg.dismiss(); render()
                MaterialAlertDialogBuilder(this@MainActivity).setTitle(R.string.join_failed_title).setMessage(text)
                    .setPositiveButton(android.R.string.ok, null).showPad()
            }
        })
    }

    /** the scan needs the Wi-Fi permission: asked once, then the search starts again from the result */
    private fun permissionsOkQuiet(): Boolean {
        // reading the Wi-Fi list needs precise location on every Android version (13+ included: NEARBY_WIFI_DEVICES
        // alone is not enough, the list came back empty). Only used to list the rooms, never to locate the user.
        val need = mutableListOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)
        if (Build.VERSION.SDK_INT >= 33) need += Manifest.permission.NEARBY_WIFI_DEVICES
        val missing = need.filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        if (missing.isEmpty()) return true
        findViewById<TextView>(R.id.searchInfo).setText(R.string.search_need_location)
        requestPermissions(missing.toTypedArray(), 2)
        return false
    }

    override fun onDestroy() {
        pendingNativeRelaunch?.let { mainHandler.removeCallbacks(it) }
        pendingNativeRelaunch = null
        stopSearch()
        stopAnimations()
        downloadCancel?.set(true)
        nativeCopyCancel?.set(true); nativeCopyCancel = null
        nativeDialog?.dismiss(); nativeDialog = null
        nativeCopyDialog?.dismiss(); nativeCopyDialog = null
        nameDialog?.dismiss(); nameDialog = null
        updateDialog?.dismiss(); updateDialog = null
        downloadDialog?.dismiss(); downloadDialog = null
        askDialog?.dismiss(); askDialog = null
        pairDialog?.dismiss(); pairDialog = null
        lostDialog?.dismiss(); lostDialog = null
        coreOptsDialog?.dismiss(); coreOptsDialog = null
        launchBusy?.dismiss(); launchBusy = null
        super.onDestroy()
    }

    private fun currentRoomName(): String = roomNameVal.trim().ifEmpty { Build.MODEL.take(22) }

    private fun saveRoomName(raw: String) {
        val clean = raw.trim().take(22).ifEmpty { Build.MODEL.take(22) }
        roomNameVal = clean
        getSharedPreferences("room", MODE_PRIVATE).edit().putString("name", clean).apply()
        nameValue.text = clean
        namePlate.contentDescription = getString(R.string.room_name) + ": " + clean
    }

    private fun showRoomNameDialog() {
        if (RoomState.isServerActive || RoomState.isConsoleActive) return
        val dp = resources.displayMetrics.density
        val input = TextInputEditText(this).apply {
            setText(currentRoomName())
            setSelection(text?.length ?: 0)
            isSingleLine = true
            imeOptions = EditorInfo.IME_ACTION_DONE
            filters = arrayOf(InputFilter.LengthFilter(22))
            typeface = android.graphics.Typeface.MONOSPACE
        }
        val wrap = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding((20 * dp).toInt(), (12 * dp).toInt(), (20 * dp).toInt(), (4 * dp).toInt())
            addView(input, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        nameDialog?.dismiss()
        val dlg = MaterialAlertDialogBuilder(this)
            .setTitle(R.string.name_dialog_title)
            .setView(wrap)
            .setPositiveButton(R.string.name_save) { _, _ -> saveRoomName(input.text?.toString().orEmpty()) }
            .setNegativeButton(android.R.string.cancel, null)
            .setOnDismissListener { nameDialog = null }
            .showPad()
        nameDialog = dlg
        input.setOnEditorActionListener { _, actionId, _ ->
            if (actionId == EditorInfo.IME_ACTION_DONE) {
                saveRoomName(input.text?.toString().orEmpty())
                dlg.dismiss()
                true
            } else false
        }
        input.requestFocus()
    }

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

    private fun setTileActive(card: MaterialCardView, enabled: Boolean) {
        Tiles.setEnabled(card, enabled)
        card.isFocusable = enabled
    }

    private fun setChoiceTile(card: MaterialCardView, label: String, selected: Boolean, enabled: Boolean) {
        card.isSelected = selected
        Tiles.setTitle(card, if (selected) "✓ $label" else label)
        setTileActive(card, enabled)
    }

    private fun setTogglePill(card: MaterialCardView, pill: TextView, on: Boolean, enabled: Boolean) {
        card.isSelected = on
        setTileActive(card, enabled)
        pill.setText(if (on) R.string.toggle_on else R.string.toggle_off)
        pill.setBackgroundResource(if (on) R.drawable.bg_toggle_on else R.drawable.bg_toggle_off)
        pill.setTextColor(if (on) 0xFF43D1C0.toInt() else 0xFFC9C3E8.toInt())
    }

    /** Wires focus cursor + gentle pulse animation for bold mint START / OPEN ROOM buttons (keeps dark ink text). */
    private fun attachMintButton(card: MaterialCardView) {
        card.setTag(R.id.focus_marker, true)
        val cursor = card.findViewWithTag<TextView>("tileCursor")
        val title = card.findViewWithTag<TextView>("tileTitle")
        if (title != null) card.contentDescription = title.text
        fun apply(focused: Boolean) {
            val dp = resources.displayMetrics.density
            cursor?.visibility = if (focused) View.VISIBLE else View.INVISIBLE
            card.translationZ = if (focused) 6f * dp else 0f
            updateMintPulse(card, focused)
        }
        apply(card.isFocused)
        card.setOnFocusChangeListener { _, hasFocus -> apply(hasFocus) }
    }

    private fun updateMintPulse(card: MaterialCardView, focused: Boolean = card.isFocused) {
        pulseAnims.remove(card)?.cancel()
        card.animate().cancel()
        val canPulse = activityStarted && page == Page.CREATE && focused && card.isEnabled &&
            IntroView.animationsOn(this) &&
            ((card === openClose && !RoomState.isServerActive) || (card === start && RoomState.isServerActive))
        if (canPulse) {
            val anim = ObjectAnimator.ofPropertyValuesHolder(
                card,
                PropertyValuesHolder.ofFloat(View.SCALE_X, 1.01f, 1.035f),
                PropertyValuesHolder.ofFloat(View.SCALE_Y, 1.01f, 1.035f)
            ).apply {
                duration = 750L
                repeatMode = ValueAnimator.REVERSE
                repeatCount = ValueAnimator.INFINITE
                interpolator = AccelerateDecelerateInterpolator()
                start()
            }
            pulseAnims[card] = anim
        } else {
            val s = if (focused && card.isEnabled) 1.02f else 1f
            card.scaleX = s
            card.scaleY = s
        }
    }

    private fun syncBlink(shouldBlink: Boolean) {
        val animOn = IntroView.animationsOn(this)
        if (shouldBlink && activityStarted && animOn) {
            if (!blinkRunning) {
                blinkRunning = true
                blinkOn = true
                playersGrid.removeCallbacks(blinkTick)
                playersGrid.postDelayed(blinkTick, 550L)
            }
        } else {
            stopBlink()
            for (sv in slotViews) {
                if (sv.blink.tag == true) sv.blink.visibility = View.VISIBLE
            }
        }
    }

    private fun stopBlink() {
        blinkRunning = false
        if (::playersGrid.isInitialized) playersGrid.removeCallbacks(blinkTick)
    }

    private fun stopAnimations() {
        stopBlink()
        for ((v, anim) in pulseAnims) {
            anim.cancel()
            v.scaleX = 1f
            v.scaleY = 1f
        }
        pulseAnims.clear()
    }

    private fun flashSlot(sv: SlotView) {
        if (!IntroView.animationsOn(this)) return
        sv.flash.animate().cancel()
        sv.flash.alpha = 0.55f
        sv.flash.animate().alpha(0f).setDuration(380L).start()
    }

    private fun selectedSys(): Sys {
        if (RoomState.isServerActive) return RoomState.roomSys
        val s = RoomPrefs.roomSys(this)
        return if (s == Sys.NEOGEO && !Cores.neoGeoAvailable(this)) Sys.GBA else s
    }

    private fun openLocalLockstepGame() {
        val sys = RoomState.roomSys
        if (sys.isGeneric && RoomState.localNativeGameId.isNotEmpty()) {
            NativeGameActivity.launchRoom(
                ctx = this,
                gameId = RoomState.localNativeGameId,
                localHost = true,
                roomHost = "127.0.0.1",
                roomPort = MeleeSettings.DEFAULT_ROOM_PORT,
                roomName = RoomState.roomName.ifEmpty { currentRoomName() },
                playerName = currentRoomName(),
            )
            return
        }
        val uri = RoomPrefs.romUri(this, sys)
        if (uri != null) {
            PlayActivity.launchGame(this, sys, uri, onDialog = { launchBusy?.dismiss(); launchBusy = it })
        } else {
            startActivity(Intent(this, PlayActivity::class.java).putExtra(PlayActivity.EXTRA_ROOM_SYS, sys.id))
        }
    }

    private fun renderOptions() {
        val busy = RoomState.isServerActive || RoomState.isConsoleActive
        val sys = selectedSys()
        val neoReady = Cores.neoGeoAvailable(this)
        val has5 = (applicationContext.getSystemService(WIFI_SERVICE) as WifiManager).is5GHzBandSupported

        // Stage 1: System tiles
        setChoiceTile(sysGba, getString(R.string.sys_gba), sys == Sys.GBA, !busy)
        setChoiceTile(sysNes, getString(R.string.sys_nes), sys == Sys.NES, !busy)
        setChoiceTile(sysSnes, getString(R.string.sys_snes), sys == Sys.SNES, !busy)
        setChoiceTile(sysNeo, getString(R.string.sys_neo), sys == Sys.NEOGEO, !busy && neoReady)
        setChoiceTile(sysGb, getString(R.string.name_gb), sys == Sys.GB, !busy)
        Tiles.setSub(sysGb, getString(R.string.sys_gb_diff_ok))
        setChoiceTile(sysPsx, getString(R.string.sys_psx_short), sys == Sys.PSX, !busy)
        Tiles.setSub(sysPsx, getString(R.string.sys_psx_sub))
        setChoiceTile(sysN64, getString(R.string.sys_n64_short), sys == Sys.N64, !busy)
        Tiles.setSub(sysN64, getString(R.string.sys_n64_sub))
        setChoiceTile(sysGeneric, getString(R.string.sys_generic), sys == Sys.GENERIC, !busy)
        Tiles.setSub(sysGeneric, getString(R.string.sys_generic_sub))
        Tiles.setSub(sysNeo, if (neoReady) null else getString(R.string.sys_neo_need_core))
        roomCapText.text = getString(R.string.room_cap_note, getString(sys.nameRes), sys.maxPlayers)

        // Stage 2: Name plate, Wi-Fi band, connection quality, local play & extra toggles
        setTileActive(namePlate, !busy)
        nameValue.text = currentRoomName()

        val band5On = RoomPrefs.band5(this) && has5
        setChoiceTile(band24, getString(R.string.band_24), !band5On, !busy)
        setChoiceTile(band5, getString(R.string.band_5), band5On, !busy && has5)
        Tiles.setSub(band5, getString(if (has5) R.string.band_5_sub else R.string.band_5_no_sub))
        bandNote.visibility = if (has5) View.GONE else View.VISIBLE

        val q = RoomPrefs.quality(this)
        setChoiceTile(q0, getString(R.string.q_normal), q == RoomPrefs.Q_NORMAL, !busy)
        setChoiceTile(q1, getString(R.string.q_opt), q != RoomPrefs.Q_NORMAL && q != RoomPrefs.Q_TURBO, !busy)
        setChoiceTile(q2, getString(R.string.q_turbo), q == RoomPrefs.Q_TURBO, !busy)
        qualityHint.setText(when (q) {
            RoomPrefs.Q_NORMAL -> R.string.q_desc_normal
            RoomPrefs.Q_TURBO -> R.string.q_desc_turbo
            else -> R.string.q_desc_opt
        })

        val n64Host = sys == Sys.N64                       // the phone cannot play N64 yet: it only hosts that room
        val generic = sys == Sys.GENERIC                   // Game room: optional native-game play on this phone
        localBox.visibility = View.VISIBLE
        playLocal.visibility = View.VISIBLE
        if (generic) {
            val nativeLocalOn = RoomPrefs.playLocalNative(this)
            setTogglePill(playLocal, playLocalState, nativeLocalOn, !busy)
            val readyNative = NativeGames.readyGames(this)
            val chosen = NativeGames.readyGameById(this, RoomPrefs.localNativeGameId(this))
                ?: readyNative.firstOrNull()?.also { RoomPrefs.setLocalNativeGameId(this, it.id) }
            pickRom.visibility = if (nativeLocalOn) View.VISIBLE else View.GONE
            pickFolder.visibility = View.GONE
            saveText.visibility = if (nativeLocalOn) View.VISIBLE else View.GONE
            setTileActive(pickRom, !busy)
            Tiles.setTitle(pickRom, getString(R.string.ng_room_pick_game))
            pickRomIcon.setImageResource(chosen?.iconRes ?: R.drawable.ic_sys_generic)
            romText.text = chosen?.let { getString(it.nameRes) } ?: getString(R.string.ng_room_none_ready)
            saveText.text = getString(
                if (chosen != null) R.string.ng_room_ready_hint else R.string.ng_room_need_ready_hint
            )
        } else {
            val localOn = RoomPrefs.playLocal(this)
            setTogglePill(playLocal, playLocalState, localOn, !busy)
            pickRom.visibility = if (localOn && !n64Host) View.VISIBLE else View.GONE
            pickFolder.visibility = if (localOn && !n64Host) View.VISIBLE else View.GONE
            saveText.visibility = if (localOn) View.VISIBLE else View.GONE
            setTileActive(pickRom, !busy)
            setTileActive(pickFolder, !busy)
            Tiles.setTitle(pickRom, getString(R.string.tile_pick_game))
            pickRomIcon.setImageResource(sysIcon(sys))

            val rom = RoomPrefs.romName(this, sys)
            romText.text = rom.ifEmpty { getString(R.string.rom_none_short) }
            val folder = SaveFolder.label(this)
            folderText.text = folder ?: getString(R.string.folder_none_short)
            saveText.text = when {
                n64Host -> getString(R.string.n64_no_local)
                folder != null && rom.isNotEmpty() -> getString(R.string.save_at_folder, SaveFolder.saveName(rom))
                folder != null -> getString(R.string.save_none_folder)
                else -> getString(R.string.save_none)
            }
        }

        val gba = sys == Sys.GBA
        extraOptsGrid.visibility = if (gba) View.VISIBLE else View.GONE
        bgOff.visibility = if (gba) View.VISIBLE else View.GONE
        keep.visibility = if (gba) View.VISIBLE else View.GONE
        setTogglePill(keep, keepState, RoomService.keep(this), !busy)
        setTogglePill(bgOff, bgOffState, RoomPrefs.bgOff(this), !busy)
    }

    /** capability popup (weak phones, GBA only), battery explanation (first open), then the room */
    private fun preflight() {
        val sys = selectedSys()
        if (sys == Sys.GBA) {
            if (RoomPrefs.playLocal(this) && RoomPrefs.romUri(this, Sys.GBA) == null) {
                Toast.makeText(this, R.string.rom_need, Toast.LENGTH_LONG).show(); return
            }
            Preflight.capabilityStep(this) { Preflight.batteryStep(this, false) { openRoom() } }
            return
        }
        if (sys.isGeneric && RoomPrefs.playLocalNative(this)) {
            val ng = NativeGames.readyGameById(this, RoomPrefs.localNativeGameId(this))
                ?: NativeGames.readyGames(this).firstOrNull()
            if (ng == null) {
                Toast.makeText(this, R.string.ng_room_need_ready, Toast.LENGTH_LONG).show()
                return
            }
            RoomPrefs.setLocalNativeGameId(this, ng.id)
        }
        Preflight.batteryStep(this, false) { openRoom() }
    }

    private fun preflightConsole() {
        Preflight.batteryStep(this, false) { openConsoleRoom() }
    }

    private fun openRoom() {
        val n = currentRoomName()
        getSharedPreferences("room", MODE_PRIVATE).edit().putString("name", n).apply()
        val sys = selectedSys()
        RoomService.send(this, RoomService.ACTION_OPEN) {
            it.putExtra(RoomService.EXTRA_NAME, n)
            it.putExtra(RoomService.EXTRA_SYS, sys.id)
        }
    }

    private fun openConsoleRoom() {
        val n = currentRoomName()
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
        if (code == 2) {
            if (page != Page.SEARCH) return
            if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED) startSearch()
            else findViewById<TextView>(R.id.searchInfo).setText(R.string.search_need_location)
            return
        }
        val essential = if (Build.VERSION.SDK_INT >= 33) Manifest.permission.NEARBY_WIFI_DEVICES
                        else Manifest.permission.ACCESS_FINE_LOCATION
        if (checkSelfPermission(essential) == PackageManager.PERMISSION_GRANTED) {
            if (pendingOpenConsole) preflightConsole() else preflight()
        } else { RoomState.message = getString(R.string.err_permission); render() }
    }

    private fun render() {
        if (slotViews.size < 4) return              // still in onCreate before cartridge slots are inflated
        val s = RoomState
        val serverOn = s.isServerActive
        val consoleOn = s.isConsoleActive
        val serverOpen = s.mode == RoomState.Mode.SERVER && (s.phase == RoomState.Phase.OPEN || s.phase == RoomState.Phase.PLAYING)
        val anyActive = serverOn || consoleOn
        val serverToggled = serverOn != wasServer
        val prevServer = wasServer
        val prevConsole = wasConsole
        wasServer = serverOn; wasConsole = consoleOn
        if (serverOn && !prevServer && page != Page.CREATE) showPage(Page.CREATE)
        if (consoleOn && !prevConsole && page != Page.CONSOLE) showPage(Page.CONSOLE)
        findViewById<TextView>(R.id.tileCreateSub).setText(if (serverOn) R.string.tile_create_open else R.string.tile_create_sub)
        findViewById<TextView>(R.id.tileConsoleSub).setText(if (consoleOn) R.string.tile_console_open else R.string.tile_console_sub)
        val joined = RoomJoin.joinedRoom
        findViewById<TextView>(R.id.tileSearchSub).text =
            if (joined != null) getString(R.string.join_tile_sub, joined) else getString(R.string.tile_search_sub)
        findViewById<View>(R.id.joinBox).visibility = if (joined != null) View.VISIBLE else View.GONE
        if (joined != null) findViewById<TextView>(R.id.joinedText).text = getString(R.string.join_joined, joined)

        val statusStr = s.message.ifEmpty { getString(R.string.status_closed) }
        status.text = statusStr
        val peerLabel = s.peerName.ifEmpty { s.peerIp.ifEmpty { getString(R.string.console_peer_fallback) } }
        val hintStr = when {
            consoleOn && s.isConsoleLinked -> getString(R.string.console_hint_linked, peerLabel, s.peerIp)
            consoleOn && s.phase == RoomState.Phase.OPEN -> getString(R.string.console_hint_join, s.ssid.removePrefix("DIRECT-PT-"))
            serverOpen && s.isLocalLockstep && s.roomSys.isGeneric -> {
                val ngLabel = NativeGames.of(s.localNativeGameId)?.let { getString(it.nameRes) }
                    ?: getString(s.roomSys.nameRes)
                getString(R.string.hint_console_local_native, s.ssid.removePrefix("DIRECT-PT-"), ngLabel) +
                    (if (s.lastIssue.isNotEmpty()) "\n" + s.lastIssue else "")
            }
            serverOpen && s.isLocalLockstep -> getString(R.string.hint_console_local_ls, s.ssid.removePrefix("DIRECT-PT-"), getString(s.roomSys.nameRes)) +
                (if (s.lastIssue.isNotEmpty()) "\n" + s.lastIssue else "")
            serverOpen -> getString(R.string.hint_console, s.ssid.removePrefix("DIRECT-PT-")) +
                (if (s.lastIssue.isNotEmpty()) "\n" + s.lastIssue else "")
            else -> s.trustStatus
        }
        hint.text = hintStr

        // Stage visibility on CREATE: closed stages (SYSTEM + ROOM SETUP) vs open stage (LOBBY)
        createClosedBox.visibility = if (serverOn) View.GONE else View.VISIBLE
        createLobbyBox.visibility = if (serverOn) View.VISIBLE else View.GONE
        when (page) {
            Page.CONSOLE -> {
                status.visibility = View.VISIBLE
                hint.visibility = View.VISIBLE
            }
            Page.CREATE -> {
                if (serverOn) {
                    // Lobby header panel owns status + hint via its scrolling marquee.
                    status.visibility = View.GONE
                    hint.visibility = View.GONE
                } else {
                    val showErr = s.phase == RoomState.Phase.FAILED ||
                        (s.message.isNotEmpty() && s.message != getString(R.string.status_closed))
                    status.visibility = if (showErr) View.VISIBLE else View.GONE
                    hint.visibility = if (hintStr.isNotEmpty()) View.VISIBLE else View.GONE
                }
            }
            else -> {
                status.visibility = View.GONE
                hint.visibility = View.GONE
            }
        }

        setTileActive(openClose, !consoleOn)
        openCloseText.setText(R.string.open_room)
        setTileActive(closeRoom, !consoleOn)
        consoleRoom.isEnabled = !serverOn
        consoleRoom.text = getString(if (consoleOn) R.string.close_console_room else R.string.host_console_room)
        consoleCard.visibility = if (consoleOn) View.VISIBLE else View.GONE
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
        val cap = if (serverOn) s.maxPlayers else selectedSys().maxPlayers
        val localOn = s.localSlot in 0..3
        val ready = s.slots.take(cap).withIndex().count { (i, sl) -> sl.state == 3 && i != s.localSlot } + (if (localOn) 1 else 0)
        val soloBlocked = serverOpen && s.phase == RoomState.Phase.OPEN && CoreBuild.blocksSoloStart(s.slots, s.localSlot)
        startWarn.visibility = if (soloBlocked) View.VISIBLE else View.GONE
        val startEnabled = serverOpen && ((s.phase == RoomState.Phase.OPEN && ready >= 1 && !soloBlocked) || s.paused)
        setTileActive(start, startEnabled)
        startText.setText(if (s.paused) R.string.pause_resume else R.string.start)
        start.contentDescription = startText.text

        renderOptions()
        renderNativeGames()

        if (serverOpen && s.isLocalLockstep) {
            setTileActive(gameScreen, true)
            Tiles.setTitle(gameScreen, getString(R.string.play_open_game))
        } else {
            setTileActive(gameScreen, serverOpen && s.phase == RoomState.Phase.PLAYING)
            Tiles.setTitle(gameScreen, getString(R.string.game_screen))
        }
        lobbyCoreOpts.visibility = if (!s.isLockstep && serverOpen && s.phase == RoomState.Phase.OPEN && localOn) View.VISIBLE else View.GONE
        // the screen stays on while consoles are in the room
        if (anyActive) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        if (serverOpen && s.isLocalLockstep) {
            if (!localGameLaunched) { localGameLaunched = true; openLocalLockstepGame() }
        } else localGameLaunched = false
        if (serverOpen && s.phase == RoomState.Phase.PLAYING && !s.isLocalLockstep) {
            if (!gameLaunched) { gameLaunched = true; startActivity(Intent(this, GameActivity::class.java)) }
        } else gameLaunched = false
        setTileActive(end, serverOpen && s.phase == RoomState.Phase.PLAYING)

        // Stage 3 Lobby header + scrolling status/hint marquee
        if (serverOn) {
            lobbySysIcon.setImageResource(sysIcon(s.roomSys))
            lobbyRoomName.text = s.roomName.ifEmpty { currentRoomName() }
            val lobbySysName = if (s.roomSys.isGeneric && s.detectedSys.isNotEmpty()) s.detectedSys
                               else getString(s.roomSys.nameRes)
            lobbySysBadge.text = getString(R.string.lobby_sys_cap, lobbySysName, cap)
            val (liveRes, liveCol, liveBg) = when {
                s.paused -> Triple(R.string.lobby_live_paused, 0xFFFFCF5A.toInt(), R.drawable.bg_badge_cap)
                s.phase == RoomState.Phase.PLAYING -> Triple(R.string.lobby_live_playing, 0xFF43D1C0.toInt(), R.drawable.bg_toggle_on)
                s.phase == RoomState.Phase.OPENING -> Triple(R.string.lobby_live_opening, 0xFFFFCF5A.toInt(), R.drawable.bg_badge_cap)
                else -> Triple(R.string.lobby_live_open, 0xFF43D1C0.toInt(), R.drawable.bg_toggle_on)
            }
            lobbyLiveBadge.setText(liveRes)
            lobbyLiveBadge.setTextColor(liveCol)
            lobbyLiveBadge.setBackgroundResource(liveBg)

            val ticker = listOf(statusStr, hintStr)
                .map { it.replace("\n", " · ").trim() }
                .filter { it.isNotEmpty() }
                .joinToString("   ·   ")
            val animOn = IntroView.animationsOn(this)
            if (animOn) {
                if (lobbyMarquee.ellipsize != TextUtils.TruncateAt.MARQUEE) {
                    lobbyMarquee.isSingleLine = true
                    lobbyMarquee.ellipsize = TextUtils.TruncateAt.MARQUEE
                    lobbyMarquee.marqueeRepeatLimit = -1
                }
                if (!lobbyMarquee.isSelected) lobbyMarquee.isSelected = true
            } else {
                if (lobbyMarquee.ellipsize == TextUtils.TruncateAt.MARQUEE) {
                    lobbyMarquee.isSingleLine = false
                    lobbyMarquee.maxLines = 3
                    lobbyMarquee.ellipsize = TextUtils.TruncateAt.END
                }
                lobbyMarquee.isSelected = false
            }
            // Only set text when changed so Android doesn't reset the marquee scroll offset.
            if (lobbyMarquee.text?.toString() != ticker) lobbyMarquee.text = ticker
        }

        // Cartridge-like player slots (P1..P4)
        var uploading = false
        var hasEmptySlot = false
        for (i in 0 until 4) {
            val sl = s.slots[i]
            val sv = slotViews[i]
            if (i >= cap) {
                sv.root.visibility = View.GONE
                sv.blink.tag = false
                prevSlotStates[i] = 0
                continue
            }
            sv.root.visibility = View.VISIBLE
            val slotCol = PlayerAvatarView.SLOT_COLORS[i]
            val empty = sl.state == 0 && sl.name.isEmpty()
            if (empty) {
                hasEmptySlot = true
                sv.root.setBackgroundResource(R.drawable.bg_cartridge_empty)
                sv.stripe.setBackgroundColor(0xFF463E7A.toInt())
                sv.avatar.mood = PlayerAvatarView.Mood.EMPTY
                sv.name.text = getString(R.string.slot_waiting, i + 1)
                sv.name.setTextColor(0xFF9F96C9.toInt())
                sv.blink.tag = true
                sv.blink.visibility = if (!IntroView.animationsOn(this) || blinkOn) View.VISIBLE else View.INVISIBLE
                sv.sub.visibility = View.GONE
                sv.progress.visibility = View.GONE
                sv.badge.visibility = View.GONE
            } else {
                sv.root.setBackgroundResource(R.drawable.bg_cartridge)
                sv.stripe.setBackgroundColor(slotCol)
                sv.avatar.mood = when (sl.state) {
                    1, 2 -> PlayerAvatarView.Mood.JOINING
                    5 -> PlayerAvatarView.Mood.GONE
                    else -> PlayerAvatarView.Mood.READY
                }
                val who = sl.name.ifEmpty { getString(R.string.empty_slot) }
                sv.name.text = getString(R.string.slot_player, i + 1, who)
                sv.name.setTextColor(0xFFFFFFFF.toInt())
                sv.blink.tag = false
                sv.blink.visibility = View.GONE

                val (badgeRes, badgeCol) = when (sl.state) {
                    1 -> R.string.badge_joined to 0xFFFFCF5A.toInt()
                    2 -> R.string.badge_uploading to 0xFFFFCF5A.toInt()
                    3 -> R.string.badge_ready to 0xFF43D1C0.toInt()
                    4 -> R.string.badge_playing to 0xFF43D1C0.toInt()
                    5 -> R.string.badge_gone to 0xFFFF6B8A.toInt()
                    else -> 0 to 0
                }
                if (badgeRes != 0) {
                    sv.badge.visibility = View.VISIBLE
                    sv.badge.setText(badgeRes)
                    sv.badge.setTextColor(badgeCol)
                } else {
                    sv.badge.visibility = View.GONE
                }

                val core = if (sl.state in 1..4) CoreBuild.format(sl.build) else ""
                val phoneTag = if (i == s.localSlot && sl.state in 3..4) getString(R.string.st_phone) else ""
                if (sl.state == 2 && sl.progress in 0..99) {
                    uploading = true
                    val what = when (sl.what) {
                        "core" -> getString(R.string.what_core)
                        "state" -> getString(R.string.what_state)
                        else -> getString(R.string.what_game)
                    }
                    val rec = getString(R.string.receiving, what, sl.name, sl.progress)
                    sv.sub.text = if (core.isNotEmpty()) "$rec · $core" else rec
                    sv.sub.visibility = View.VISIBLE
                    sv.progress.visibility = View.VISIBLE
                    sv.progress.progress = sl.progress
                } else {
                    val meta = listOf(phoneTag, core).filter { it.isNotEmpty() }.joinToString(" · ")
                    sv.sub.text = meta
                    sv.sub.visibility = if (meta.isNotEmpty()) View.VISIBLE else View.GONE
                    sv.progress.visibility = View.GONE
                }

                if (serverOn && prevSlotStates[i] == 0 && sl.state in 1..4) flashSlot(sv)
            }
            prevSlotStates[i] = if (serverOn) sl.state else 0
        }
        syncBlink(page == Page.CREATE && serverOn && hasEmptySlot)
        updateMintPulse(openClose)
        updateMintPulse(start)

        // Keep D-pad focus valid whenever switching Closed <-> Lobby or when the focused lobby button disables.
        if (page == Page.CREATE) {
            val cur = currentFocus
            if (serverToggled) {
                findViewById<ScrollView>(R.id.scroll).scrollTo(0, 0)
                focusPage()
            } else if (cur == null || !cur.isShown || !cur.isEnabled) {
                focusPage()
            }
        }

        buddy.mode = when {
            s.stationLost || s.phase == RoomState.Phase.FAILED || (consoleOn && s.linkState == "error") -> PixeltheView.Mode.SCARED
            uploading || (consoleOn && s.linkState == "pairing") -> PixeltheView.Mode.WORKING
            (serverOpen && s.phase == RoomState.Phase.PLAYING) || s.isConsoleLinked -> PixeltheView.Mode.HAPPY
            serverOpen || consoleOn -> PixeltheView.Mode.LOOK
            scanning -> PixeltheView.Mode.WORKING
            page == Page.HOME -> PixeltheView.Mode.HAPPY
            else -> PixeltheView.Mode.FLOAT
        }
        buddy.duo = page != Page.HOME
        val statsStr = if (!serverOpen) "" else buildString {
            if (!s.isLockstep) append(getString(if (s.jit) R.string.jit_yes else R.string.jit_no)).append('\n')
            for (i in 0 until cap) {
                val sl = s.slots[i]
                if (sl.state >= 3) append(getString(R.string.stats_row, i + 1, sl.frame, sl.rttMs, sl.resyncs)).append('\n')
            }
        }.trimEnd()
        stats.text = statsStr
        stats.visibility = if (statsStr.isNotEmpty()) View.VISIBLE else View.GONE
        if (askDialog != null && s.asks.none { it.first == askSid }) {   // answered elsewhere (in the game screen)
            askDialog?.dismiss(); askDialog = null; askSid = null
        }
        if (s.asks.isNotEmpty() && askDialog == null) {
            val (sid, who) = s.asks.first()
            askSid = sid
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
        val btn = findViewById<MaterialCardView>(R.id.cores)
        Tiles.setEnabled(btn, false)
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
                Tiles.setEnabled(btn, true)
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
            Tiles.setEnabled(checkUpdateBtn, false)
            Tiles.setSub(checkUpdateBtn, getString(R.string.update_checking))
        }
        Updater.check(this) { result ->
            if (isFinishing || isDestroyed) return@check
            if (manual) {
                Tiles.setEnabled(checkUpdateBtn, true)
                Tiles.setSub(checkUpdateBtn, getString(R.string.tile_update_sub))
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

    /* ---------------------------------------------------------------- Native games */

    private fun buildNativeGamesGrid() {
        nativeGamesGrid.removeAllViews()
        nativeGameTiles.clear()
        for (game in NativeGames.all) {
            val tile = Tiles.make(this, game.iconRes, getString(game.nameRes), nativeGameSubtitle(game)) {
                openNativeGameMenu(game)
            }
            nativeGameTiles[game.id] = tile
            nativeGamesGrid.addView(tile)
        }
        Tiles.fitIcons(nativeGamesGrid)
    }

    private fun nativeFileStatusLabel(game: NativeGameSpec): String {
        val name = NativeGames.fileName(this, game.id)
        val local = NativeGames.localCopyFile(this, game.id)
        val uri = NativeGames.fileUri(this, game.id)
        return when {
            local != null -> getString(R.string.ng_state_file_copied, name.ifEmpty { local.name })
            uri != null && NativeGames.isFileDeferred(this, game.id) -> getString(R.string.ng_state_file_deferred, name)
            uri != null -> getString(R.string.ng_state_file_set, name)
            else -> getString(R.string.ng_state_file_missing)
        }
    }

    private fun nativeModuleStatusLabel(game: NativeGameSpec): String =
        getString(if (NativeGames.isModuleInstalled(this, game)) R.string.ng_state_module_ok else R.string.ng_state_module_missing)

    private fun nativeGameSubtitle(game: NativeGameSpec): String =
        getString(R.string.ng_tile_sub, nativeFileStatusLabel(game), nativeModuleStatusLabel(game))

    private fun renderNativeGames() {
        for (game in NativeGames.all) {
            val tile = nativeGameTiles[game.id] ?: continue
            Tiles.setSub(tile, nativeGameSubtitle(game))
        }
    }

    private fun openNativeGameMenu(game: NativeGameSpec) {
        val items = ArrayList<GridItem>()
        items += GridItem(R.drawable.ic_tile_play, getString(R.string.ng_action_play_solo)) {
            if (!NativeGames.isFileSet(this, game.id)) {
                Toast.makeText(this, getString(R.string.ng_file_missing_toast, getString(game.nameRes)), Toast.LENGTH_LONG).show()
            } else {
                NativeGameActivity.launchSolo(this, game.id)
            }
        }
        items += GridItem(R.drawable.ic_tile_search, getString(R.string.ng_action_choose_disc)) {
            pendingNativeGame = game
            nativeDiscDoc.initial = SaveFolder.romsDir(this)
            nativeDiscPicker.launch(arrayOf("*/*"))
        }
        val uri = NativeGames.fileUri(this, game.id)
        val hasCopy = NativeGames.localCopyFile(this, game.id) != null
        if (hasCopy) {
            items += GridItem(R.drawable.ic_tile_exit, getString(R.string.ng_action_remove_copy)) {
                NativeGames.clearLocalCopy(this, game.id)
                renderNativeGames()
                renderOptions()
                Toast.makeText(this, R.string.ng_copy_removed, Toast.LENGTH_SHORT).show()
            }
        } else if (uri != null) {
            items += GridItem(R.drawable.ic_tile_save, getString(R.string.ng_action_copy_app)) {
                confirmCopyNativeDisc(game, uri, NativeGames.fileName(this, game.id))
            }
        }
        items += GridItem(R.drawable.ic_tile_gamepad, getString(R.string.menu_controls)) {
            openNativeControlsMenu(game)
        }
        items += GridItem(R.drawable.ic_tile_settings, getString(R.string.ng_action_settings)) {
            openNativeSettingsDialog(game)
        }
        items += GridItem(R.drawable.ic_tile_exit, getString(android.R.string.cancel)) {}
        nativeDialog?.dismiss()
        nativeDialog = MaterialAlertDialogBuilder(this)
            .setTitle(getString(R.string.ng_menu_title, getString(game.nameRes), nativeModuleStatusLabel(game)))
            .showGrid(items)
    }

    private fun onNativeDiscPicked(game: NativeGameSpec, uri: Uri) {
        val name = displayName(uri)
        val dlg = MaterialAlertDialogBuilder(this)
            .setMessage(R.string.ng_validating)
            .setCancelable(false)
            .create()
            .also { it.show() }
        val app = applicationContext
        Thread {
            val res = NativeGames.validateUri(app, game, uri, name)
            runOnUiThread {
                try { dlg.dismiss() } catch (_: Exception) {}
                if (isFinishing || isDestroyed) return@runOnUiThread
                when (res) {
                    NativeFileValidation.Valid -> {
                        persist(uri, false)
                        NativeGames.setPickedFile(this, game.id, uri, name, deferred = false)
                        renderNativeGames()
                        renderOptions()
                        Toast.makeText(this, getString(R.string.ng_disc_ok, name), Toast.LENGTH_LONG).show()
                    }
                    NativeFileValidation.Deferred -> {
                        persist(uri, false)
                        NativeGames.setPickedFile(this, game.id, uri, name, deferred = true)
                        renderNativeGames()
                        renderOptions()
                        showMessage(game.nameRes, getString(R.string.ng_disc_deferred, name))
                    }
                    is NativeFileValidation.InvalidExtension -> {
                        showMessage(game.nameRes, getString(R.string.ng_disc_err_ext, res.allowed.joinToString(", ") { ".$it" }))
                    }
                    is NativeFileValidation.WrongHeader -> {
                        showMessage(game.nameRes, getString(R.string.ng_disc_err_header, res.foundId))
                    }
                    is NativeFileValidation.WrongVersion -> {
                        showMessage(game.nameRes, getString(R.string.ng_disc_err_version, res.foundVersion))
                    }
                    NativeFileValidation.TooShort -> {
                        showMessage(game.nameRes, getString(R.string.ng_disc_err_short))
                    }
                    is NativeFileValidation.Unreadable -> {
                        showMessage(game.nameRes, getString(R.string.ng_disc_err_read, res.detail))
                    }
                }
            }
        }.start()
    }

    private fun confirmCopyNativeDisc(game: NativeGameSpec, uri: Uri, name: String) {
        nativeDialog?.dismiss()
        nativeDialog = MaterialAlertDialogBuilder(this)
            .setTitle(R.string.ng_copy_title)
            .setMessage(getString(R.string.ng_copy_confirm, name))
            .setPositiveButton(R.string.ng_action_copy_app) { _, _ -> startCopyNativeDisc(game, uri, name) }
            .setNegativeButton(android.R.string.cancel, null)
            .showPad()
    }

    private fun startCopyNativeDisc(game: NativeGameSpec, uri: Uri, name: String) {
        val dp = resources.displayMetrics.density
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding((24 * dp).toInt(), (16 * dp).toInt(), (24 * dp).toInt(), (8 * dp).toInt())
        }
        val label = TextView(this).apply { text = getString(R.string.ng_copy_progress_unknown, 0) }
        val bar = LinearProgressIndicator(this).apply {
            max = 100
            isIndeterminate = true
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { topMargin = (16 * dp).toInt() }
        }
        box.addView(label)
        box.addView(bar)
        val cancel = AtomicBoolean(false)
        nativeCopyCancel = cancel
        nativeCopyDialog?.dismiss()
        val dlg = MaterialAlertDialogBuilder(this)
            .setTitle(R.string.ng_copy_title)
            .setView(box)
            .setCancelable(false)
            .setNegativeButton(android.R.string.cancel) { _, _ -> cancel.set(true) }
            .showPad()
        nativeCopyDialog = dlg
        val app = applicationContext
        Thread {
            val res = NativeGames.copyDiscToApp(app, game.id, uri, name, cancel) { copied, total ->
                runOnUiThread {
                    if (isFinishing || isDestroyed || nativeCopyDialog !== dlg) return@runOnUiThread
                    val copiedMb = (copied / (1024L * 1024L)).toInt()
                    if (total > 0L) {
                        val pct = ((copied * 100L) / total).toInt().coerceIn(0, 100)
                        val totalMb = (total / (1024L * 1024L)).toInt().coerceAtLeast(1)
                        bar.isIndeterminate = false
                        bar.setProgressCompat(pct, true)
                        label.text = getString(R.string.ng_copy_progress, pct, copiedMb, totalMb)
                    } else {
                        bar.isIndeterminate = true
                        label.text = getString(R.string.ng_copy_progress_unknown, copiedMb)
                    }
                }
            }
            runOnUiThread {
                if (nativeCopyCancel === cancel) nativeCopyCancel = null
                try { dlg.dismiss() } catch (_: Exception) {}
                if (nativeCopyDialog === dlg) nativeCopyDialog = null
                if (isFinishing || isDestroyed) return@runOnUiThread
                renderNativeGames()
                renderOptions()
                when (res) {
                    is NativeGames.CopyResult.Success ->
                        Toast.makeText(this, R.string.ng_copy_done, Toast.LENGTH_LONG).show()
                    NativeGames.CopyResult.Cancelled ->
                        Toast.makeText(this, R.string.ng_copy_cancelled, Toast.LENGTH_SHORT).show()
                    is NativeGames.CopyResult.InsufficientSpace -> {
                        val needMb = (res.neededBytes / (1024L * 1024L)).toInt().coerceAtLeast(1)
                        val availMb = (res.availableBytes / (1024L * 1024L)).toInt().coerceAtLeast(0)
                        showMessage(R.string.ng_copy_title, getString(R.string.ng_copy_no_space, needMb, availMb))
                    }
                    is NativeGames.CopyResult.Failed ->
                        showMessage(R.string.ng_copy_title, getString(R.string.ng_copy_failed, res.detail))
                }
            }
        }.start()
    }

    private fun openNativeControlsMenu(game: NativeGameSpec) {
        val curInput = NativeGames.inputMode(this, game.id)
        fun mark(mode: Int, resId: Int): String {
            val s = getString(resId)
            return if (curInput == mode) "✓ $s" else s
        }
        val dpadShown = PadLayouts.showDpad(this, game.padLayoutId)
        val items = ArrayList<GridItem>()
        items += GridItem(R.drawable.ic_tile_touch, mark(RoomPrefs.IN_ONSCREEN, R.string.input_onscreen)) {
            NativeGames.setInputMode(this, game.id, RoomPrefs.IN_ONSCREEN)
            openNativeControlsMenu(game)
        }
        items += GridItem(R.drawable.ic_tile_gamepad, mark(RoomPrefs.IN_PAD, R.string.input_pad)) {
            NativeGames.setInputMode(this, game.id, RoomPrefs.IN_PAD)
            openNativeControlsMenu(game)
        }
        items += GridItem(R.drawable.ic_tile_settings, mark(RoomPrefs.IN_AUTO, R.string.input_auto)) {
            NativeGames.setInputMode(this, game.id, RoomPrefs.IN_AUTO)
            openNativeControlsMenu(game)
        }
        items += GridItem(R.drawable.ic_tile_touch, getString(R.string.ng_controls_edit_gc)) {
            startActivity(
                Intent(this, PadEditorActivity::class.java)
                    .putExtra(PadEditorActivity.EXTRA_LAYOUT, game.padLayoutId)
            )
        }
        items += GridItem(
            R.drawable.ic_tile_gamepad,
            getString(if (dpadShown) R.string.ng_controls_dpad_shown else R.string.ng_controls_dpad_hidden)
        ) {
            PadLayouts.setShowDpad(this, game.padLayoutId, !dpadShown)
            openNativeControlsMenu(game)
        }
        items += GridItem(R.drawable.ic_tile_search, getString(R.string.ng_controls_phys_info)) {
            val devs = GamepadMap.devices().joinToString(", ") { it.name }
                .ifEmpty { getString(R.string.ng_controls_none_connected) }
            showMessage(R.string.ng_controls_phys_info, getString(R.string.ng_controls_phys_detail, devs))
        }
        items += GridItem(R.drawable.ic_tile_exit, getString(android.R.string.cancel)) {}
        nativeDialog?.dismiss()
        nativeDialog = MaterialAlertDialogBuilder(this)
            .setTitle(getString(R.string.ng_controls_title, getString(game.nameRes)))
            .showGrid(items)
    }

    private fun openNativeSettingsDialog(game: NativeGameSpec) {
        var cur = NativeGames.loadMeleeSettings(this)
        val dp = resources.displayMetrics.density
        val padPx = (20 * dp).toInt()
        val rootBox = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(padPx, (12 * dp).toInt(), padPx, (8 * dp).toInt())
        }

        fun section(titleRes: Int, topDp: Int = 12) {
            rootBox.addView(TextView(this).apply {
                setText(titleRes)
                typeface = android.graphics.Typeface.create(android.graphics.Typeface.MONOSPACE, android.graphics.Typeface.BOLD)
                textSize = 13f
                setTextColor(0xFF9EE2D8.toInt())
                setPadding(0, (topDp * dp).toInt(), 0, (6 * dp).toInt())
            })
        }

        fun optBtn(text: String, onClick: () -> Unit) =
            MaterialButton(this, null, com.google.android.material.R.attr.materialButtonOutlinedStyle).apply {
                this.text = text
                isAllCaps = false
                layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                    .apply { topMargin = (4 * dp).toInt() }
                setOnClickListener { onClick() }
            }

        section(R.string.ng_set_screen, topDp = 0)
        val btnScreenOrig = optBtn("") {}
        val btnScreenAdapt = optBtn("") {}
        rootBox.addView(btnScreenOrig)
        rootBox.addView(btnScreenAdapt)
        rootBox.addView(TextView(this).apply {
            setText(R.string.ng_set_screen_note)
            textSize = 12f
            setTextColor(0xFFC9C3E8.toInt())
            setPadding(0, (4 * dp).toInt(), 0, 0)
        })

        section(R.string.ng_set_perf)
        val btnPerfAuto = optBtn("") {}
        val btnPerfQual = optBtn("") {}
        val btnPerfPerf = optBtn("") {}
        rootBox.addView(btnPerfAuto)
        rootBox.addView(btnPerfQual)
        rootBox.addView(btnPerfPerf)

        val dzLabel = TextView(this).apply {
            typeface = android.graphics.Typeface.create(android.graphics.Typeface.MONOSPACE, android.graphics.Typeface.BOLD)
            textSize = 13f
            setTextColor(0xFF9EE2D8.toInt())
            setPadding(0, (14 * dp).toInt(), 0, (4 * dp).toInt())
        }
        val dzSeek = SeekBar(this).apply {
            max = MeleeSettings.MAX_DEADZONE
            keyProgressIncrement = 5
            progress = cur.deadzone
            isFocusable = true
            isFocusableInTouchMode = false
        }
        rootBox.addView(dzLabel)
        rootBox.addView(dzSeek)

        section(R.string.ng_set_show_fps)
        val btnFps = optBtn("") {}
        rootBox.addView(btnFps)

        fun refresh() {
            fun label(sel: Boolean, resId: Int) = (if (sel) "✓ " else "") + getString(resId)
            btnScreenOrig.text = label(cur.screen == MeleeSettings.SCREEN_ORIGINAL, R.string.ng_set_screen_orig)
            btnScreenAdapt.text = label(cur.screen == MeleeSettings.SCREEN_ADAPTIVE, R.string.ng_set_screen_adapt)
            btnPerfAuto.text = label(cur.perf == MeleeSettings.PERF_AUTO, R.string.ng_set_perf_auto)
            btnPerfQual.text = label(cur.perf == MeleeSettings.PERF_QUALITY, R.string.ng_set_perf_quality)
            btnPerfPerf.text = label(cur.perf == MeleeSettings.PERF_PERFORMANCE, R.string.ng_set_perf_perf)
            dzLabel.text = getString(R.string.ng_set_deadzone, cur.deadzone)
            btnFps.text = getString(
                R.string.ng_set_show_fps_row,
                getString(if (cur.showFps) R.string.toggle_on else R.string.toggle_off)
            )
        }

        fun update(next: MeleeSettings) {
            cur = next.sanitized()
            NativeGames.saveMeleeSettings(this, cur)
            refresh()
        }

        btnScreenOrig.setOnClickListener { update(cur.copy(screen = MeleeSettings.SCREEN_ORIGINAL)) }
        btnScreenAdapt.setOnClickListener { update(cur.copy(screen = MeleeSettings.SCREEN_ADAPTIVE)) }
        btnPerfAuto.setOnClickListener { update(cur.copy(perf = MeleeSettings.PERF_AUTO)) }
        btnPerfQual.setOnClickListener { update(cur.copy(perf = MeleeSettings.PERF_QUALITY)) }
        btnPerfPerf.setOnClickListener { update(cur.copy(perf = MeleeSettings.PERF_PERFORMANCE)) }
        btnFps.setOnClickListener { update(cur.copy(showFps = !cur.showFps)) }
        dzSeek.setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                if (fromUser) update(cur.copy(deadzone = progress))
            }
            override fun onStartTrackingTouch(sb: SeekBar?) {}
            override fun onStopTrackingTouch(sb: SeekBar?) {}
        })
        refresh()

        nativeDialog?.dismiss()
        nativeDialog = MaterialAlertDialogBuilder(this)
            .setTitle(getString(R.string.ng_settings_title, getString(game.nameRes)))
            .setView(ScrollView(this).apply { addView(rootBox) })
            .setPositiveButton(android.R.string.ok, null)
            .showPad()
    }

    private fun pickRoomNativeGame() {
        val ready = NativeGames.readyGames(this)
        if (ready.isEmpty()) {
            showMessage(R.string.ng_room_pick_title, getString(R.string.ng_room_need_ready_hint))
            return
        }
        val names = ready.map { getString(it.nameRes) }.toTypedArray()
        val curId = RoomPrefs.localNativeGameId(this)
        val curIdx = ready.indexOfFirst { it.id == curId }.coerceAtLeast(0)
        nativeDialog?.dismiss()
        nativeDialog = MaterialAlertDialogBuilder(this)
            .setTitle(R.string.ng_room_pick_title)
            .setSingleChoiceItems(names, curIdx) { d, which ->
                RoomPrefs.setLocalNativeGameId(this, ready[which].id)
                renderOptions()
                d.dismiss()
            }
            .setNegativeButton(android.R.string.cancel, null)
            .showPad()
    }

    private fun openJoinedNativeGamePicker() {
        val room = RoomJoin.joinedRoom ?: return
        val items = ArrayList<GridItem>()
        for (game in NativeGames.all) {
            val status = if (NativeGames.isReady(this, game)) {
                getString(R.string.ng_state_module_ok)
            } else if (!NativeGames.isFileSet(this, game.id)) {
                getString(R.string.ng_state_file_missing)
            } else {
                getString(R.string.ng_state_module_missing)
            }
            val label = getString(R.string.join_native_row, getString(game.nameRes), status)
            items += GridItem(game.iconRes, label) {
                if (!NativeGames.isFileSet(this, game.id)) {
                    Toast.makeText(this, getString(R.string.ng_file_missing_toast, getString(game.nameRes)), Toast.LENGTH_LONG).show()
                    openNativeGameMenu(game)
                } else {
                    NativeGameActivity.launchRoom(
                        ctx = this,
                        gameId = game.id,
                        localHost = false,
                        roomHost = RoomJoin.hostIp,
                        roomPort = MeleeSettings.DEFAULT_ROOM_PORT,
                        roomName = room,
                        playerName = currentRoomName(),
                    )
                }
            }
        }
        items += GridItem(R.drawable.ic_tile_exit, getString(android.R.string.cancel)) {}
        nativeDialog?.dismiss()
        nativeDialog = MaterialAlertDialogBuilder(this)
            .setTitle(getString(R.string.join_native_title, room))
            .showGrid(items)
    }

    private fun showMessage(titleRes: Int, message: String) {
        MaterialAlertDialogBuilder(this)
            .setTitle(titleRes)
            .setMessage(message)
            .setPositiveButton(android.R.string.ok, null)
            .showPad()
    }
}
