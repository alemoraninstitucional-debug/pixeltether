package io.pixeltether.room

import android.app.Dialog
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.Typeface
import android.hardware.input.InputManager
import android.net.ConnectivityManager
import android.net.LocalSocket
import android.net.LocalSocketAddress
import android.net.Network
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.os.PowerManager
import android.system.ErrnoException
import android.system.Os
import android.util.Log
import android.view.KeyEvent
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.RelativeLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.core.content.ContextCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.google.android.material.button.MaterialButton
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import dev.encounter.aurora.AuroraSurface
import org.json.JSONObject
import org.libsdl.app.SDLActivity
import org.libsdl.app.SDLPadBridge
import org.libsdl.app.SDLSurface
import java.io.File
import kotlin.system.exitProcess

/**
 * Tracks the currently launched native game session in the main process so that when `libmelee.so`
 * restarts itself through the app's launch activity ([MainActivity]), the exact same launch extras
 * (including room mode and joined Wi-Fi Direct network) are re-sent to a fresh `:nativegame` process.
 */
object NativeGameSession {
    @Volatile var activeParams: NativeGameLaunchParams? = null
        private set
    @Volatile var activeRoomNetwork: Network? = null
        private set

    fun markLaunched(params: NativeGameLaunchParams, roomNetwork: Network? = null) {
        activeParams = params
        activeRoomNetwork = roomNetwork
    }

    fun clear() {
        activeParams = null
        activeRoomNetwork = null
    }
}

/**
 * Fullscreen SDL3 + Aurora host activity for native game modules (`lib<id>.so` shipped inside the APK).
 *
 * Subclasses [SDLActivity], provides [AuroraSurface] from [createSDLSurface] (required for Aurora's
 * renderer to start), loads `libmelee.so` by name from the APK's native library directory (SDL3 is
 * statically linked into the module; nothing is loaded from writable storage), enforces hardware GPU support (GLES 3.1 / Vulkan, refusing
 * software renderers), opens the user's disc image via SAF (`/proc/self/fd/N` in `MELEE_DISC`, kept
 * open for the game's lifetime), exports `MELEE_DATA_DIR`, `MELEE_CACHE_DIR`, `PT_MELEE_*` and
 * room-mode `MELEE_ONLINE_ROLE=room` + `PT_MELEE_ROOM` / `PT_MELEE_ROOM_SID` / `PT_MELEE_ROOM_KEY`,
 * lets SDL3 read physical controllers directly, and injects the on-screen GameCube pad as an SDL
 * virtual gamepad via [SDLPadBridge].
 */
class NativeGameActivity : SDLActivity(), InputManager.InputDeviceListener {
    companion object {
        private const val TAG = "NativeGame"

        // Sample-compatible SDL3 launch extras (.melee-drop/java/dev/pixeltether/nativegame/NativeGameActivity.java)
        const val EXTRA_ENVIRONMENT = "env"
        const val EXTRA_ARGUMENTS = "args"

        // PixelTether app-level launch & room extras
        const val EXTRA_GAME_ID = "game_id"
        const val EXTRA_ROOM_MODE = "room_mode"
        const val EXTRA_LOCAL_HOST = "local_host"
        const val EXTRA_ROOM_HOST = "room_host"
        const val EXTRA_ROOM_PORT = "room_port"
        const val EXTRA_ROOM_NAME = "room_name"
        const val EXTRA_PLAYER_NAME = "player_name"
        const val EXTRA_ROOM_NETWORK = "room_network"

        // Internal restart / exit handshake with MainActivity
        const val EXTRA_NATIVE_GAME_RESTART = "native_game_restart"
        const val EXTRA_NATIVE_GAME_EXIT = "native_game_exit"

        private data class LinkCredentials(
            val sid: String = "",
            val key: String = "",
            val peerIp: String = "",
            val serverPort: Int = 0,
        )

        /** Checks disc presence, hardware GPU (GLES 3.1 / Vulkan), and installed module before spawning :nativegame. */
        private fun preflightOrToast(
            ctx: Context,
            game: NativeGameSpec,
            allowExplicitDisc: Boolean = false,
        ): GpuCheck.Result? {
            val gameName = ctx.getString(game.nameRes)
            if (!allowExplicitDisc && NativeGames.localCopyFile(ctx, game.id) == null && NativeGames.fileUri(ctx, game.id) == null) {
                Toast.makeText(ctx, ctx.getString(R.string.ng_file_missing_toast, gameName), Toast.LENGTH_LONG).show()
                return null
            }
            val gpu = GpuCheck.probe(ctx)
            RoomLog.add(ctx, "native ${game.id}: gpu=${gpu.summary} ok=${gpu.supported} sw=${gpu.softwareOnly}")
            if (!gpu.supported) {
                val msg = if (gpu.softwareOnly) {
                    ctx.getString(R.string.ng_gpu_software_refused, gpu.renderer.ifEmpty { "software" })
                } else {
                    ctx.getString(R.string.ng_gpu_gles31_required, gpu.glesVersion)
                }
                Toast.makeText(ctx, msg, Toast.LENGTH_LONG).show()
                return null
            }
            if (!NativeGames.isModuleInstalled(ctx, game)) {      // the library is in the APK: only the ABI can be wrong
                Toast.makeText(ctx, ctx.getString(R.string.ng_module_not_installed, gameName), Toast.LENGTH_LONG).show()
                return null
            }
            return gpu
        }

        fun writeLaunchParams(intent: Intent, params: NativeGameLaunchParams): Intent {
            intent.putExtra(EXTRA_GAME_ID, params.gameId)
            intent.putExtra(EXTRA_ROOM_MODE, params.roomMode)
            intent.putExtra(EXTRA_LOCAL_HOST, params.localHost)
            intent.putExtra(EXTRA_ROOM_HOST, params.roomHost)
            intent.putExtra(EXTRA_ROOM_PORT, params.roomPort)
            intent.putExtra(EXTRA_ROOM_NAME, params.roomName)
            intent.putExtra(EXTRA_PLAYER_NAME, params.playerName)
            if (params.extraEnv.isNotEmpty()) {
                intent.putExtra(EXTRA_ENVIRONMENT, params.extraEnv.toTypedArray())
            }
            if (params.arguments.isNotEmpty()) {
                intent.putExtra(EXTRA_ARGUMENTS, params.arguments.toTypedArray())
            }
            return intent
        }

        fun readLaunchParams(intent: Intent?): NativeGameLaunchParams? {
            if (intent == null) return null
            val hasAppId = intent.hasExtra(EXTRA_GAME_ID)
            val hasEnv = intent.hasExtra(EXTRA_ENVIRONMENT)
            if (!hasAppId && !hasEnv) return null
            val explicitEnv = intent.getStringArrayExtra(EXTRA_ENVIRONMENT)?.toList() ?: emptyList()
            val parsedEnv = NativeGameEnv.parseEntries(intent.getStringArrayExtra(EXTRA_ENVIRONMENT))
            val roomMode = intent.getBooleanExtra(EXTRA_ROOM_MODE, false) || parsedEnv["MELEE_ONLINE_ROLE"] == "room"
            return NativeGameLaunchParams(
                gameId = intent.getStringExtra(EXTRA_GAME_ID).orEmpty().ifBlank { NativeGames.MELEE.id },
                roomMode = roomMode,
                localHost = intent.getBooleanExtra(EXTRA_LOCAL_HOST, false),
                roomHost = intent.getStringExtra(EXTRA_ROOM_HOST).orEmpty(),
                roomPort = intent.getIntExtra(EXTRA_ROOM_PORT, MeleeSettings.DEFAULT_ROOM_PORT),
                roomName = intent.getStringExtra(EXTRA_ROOM_NAME).orEmpty(),
                playerName = intent.getStringExtra(EXTRA_PLAYER_NAME).orEmpty(),
                extraEnv = explicitEnv,
                arguments = intent.getStringArrayExtra(EXTRA_ARGUMENTS)?.toList() ?: emptyList(),
            )
        }

        fun buildLaunchIntent(ctx: Context, params: NativeGameLaunchParams, roomNetwork: Network? = null): Intent {
            val intent = Intent(ctx, NativeGameActivity::class.java)
            writeLaunchParams(intent, params)
            if (params.roomMode && !params.localHost && roomNetwork != null) {
                intent.putExtra(EXTRA_ROOM_NETWORK, roomNetwork)
            }
            return intent
        }

        private fun defaultLaunchParams(
            ctx: Context,
            game: NativeGameSpec,
            roomMode: Boolean,
            localHost: Boolean,
            roomHost: String,
            roomPort: Int,
            roomName: String,
            playerName: String,
        ): NativeGameLaunchParams {
            val settings = NativeGames.loadMeleeSettings(ctx)
            val dataDir = NativeGames.dataDir(ctx, game.id).apply { mkdirs() }.absolutePath
            val cacheDir = NativeGames.cacheDir(ctx, game.id).apply { mkdirs() }.absolutePath
            val envMap = NativeGameEnv.build(
                settings = settings,
                discPath = null, // opened inside :nativegame so /proc/self/fd/N matches the game process
                dataDir = dataDir,
                cacheDir = cacheDir,
                roomMode = roomMode,
                roomHost = roomHost,
                roomPort = roomPort,
            )
            return NativeGameLaunchParams(
                gameId = game.id,
                roomMode = roomMode,
                localHost = localHost,
                roomHost = roomHost,
                roomPort = roomPort,
                roomName = roomName,
                playerName = playerName,
                extraEnv = NativeGameEnv.toEntries(envMap).toList(),
                arguments = emptyList(),
            )
        }

        fun launchSolo(ctx: Context, gameId: String) {
            val game = NativeGames.of(gameId) ?: return
            if (preflightOrToast(ctx, game) == null) return
            val params = defaultLaunchParams(
                ctx = ctx,
                game = game,
                roomMode = false,
                localHost = false,
                roomHost = "",
                roomPort = MeleeSettings.DEFAULT_ROOM_PORT,
                roomName = "",
                playerName = "",
            )
            launchFromParams(ctx, params, roomNetwork = null)
        }

        fun launchRoom(
            ctx: Context,
            gameId: String,
            localHost: Boolean,
            roomHost: String,
            roomPort: Int,
            roomName: String,
            playerName: String,
            roomNetwork: Network? = if (!localHost) RoomJoin.activeNetwork else null,
        ) {
            val game = NativeGames.of(gameId) ?: return
            if (preflightOrToast(ctx, game) == null) return
            val params = defaultLaunchParams(
                ctx = ctx,
                game = game,
                roomMode = true,
                localHost = localHost,
                roomHost = roomHost,
                roomPort = roomPort,
                roomName = roomName,
                playerName = playerName,
            )
            launchFromParams(ctx, params, roomNetwork = roomNetwork)
        }

        fun launchFromParams(ctx: Context, params: NativeGameLaunchParams, roomNetwork: Network? = null) {
            NativeGameSession.markLaunched(params, roomNetwork)
            ctx.startActivity(buildLaunchIntent(ctx, params, roomNetwork))
        }
    }

    private var libraries: Array<String> = arrayOf(NativeGames.MELEE.libraryName)
    private var arguments: Array<String> = emptyArray()

    private var game: NativeGameSpec = NativeGames.MELEE
    private var gpuResult: GpuCheck.Result? = null
    private var currentParams = NativeGameLaunchParams()
    private var preflightFailed = false
    private var loadError: String? = null
    private var overlayReady = false
    @Volatile private var sdlMainStarted = false
    @Volatile private var restarting = false
    private var boundRoomNetwork = false
    private var safPfd: ParcelFileDescriptor? = null

    private var inRoom = false
    private var localHost = false
    private var roomHost = ""
    private var roomPort = MeleeSettings.DEFAULT_ROOM_PORT
    private var roomName = ""
    private var playerName = ""

    private var auroraSurface: AuroraSurface? = null
    private lateinit var root: FrameLayout
    private lateinit var pad: EmuPadView
    private lateinit var menuBtn: MaterialButton
    private lateinit var roomStartBtn: MaterialButton
    private lateinit var osdText: TextView

    private var padEditor: PadEditorController? = null
    private val mainHandler = Handler(Looper.getMainLooper())
    private val virtualPad = SdlVirtualPad()

    // Passive Select+Start combo tracking (never consumes regular physical gamepad events)
    private var selectHeld = false
    private var startHeld = false
    private var comboLatched = false

    // Room host overlay state synced from RoomService via package-scoped broadcast
    private var hostOpen = false
    private var hostPlaying = false
    private var hostReadyCount = 0
    private var hostSummary = ""
    private var lastRoomIssue = ""
    private var pendingAskSid = ""
    private var pendingAskWho = ""

    private var menuDialog: Dialog? = null
    private var askDialog: Dialog? = null
    private var askSid: String? = null
    private var statusDialog: Dialog? = null
    private var statusText: TextView? = null
    private var snapReceiverRegistered = false

    private val hideOsd = Runnable { if (overlayReady) osdText.visibility = View.GONE }
    private val syncPadTask = Runnable { syncVirtualPad() }
    private val pollStatusTask = object : Runnable {
        override fun run() {
            if (statusDialog?.isShowing != true || isFinishing || isDestroyed) return
            RoomService.send(this@NativeGameActivity, RoomService.ACTION_SNAPSHOT)
            mainHandler.postDelayed(this, 1000L)
        }
    }

    private val roomSnapReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action != RoomService.BROADCAST_ROOM_STATE) return
            hostOpen = intent.getBooleanExtra(RoomService.EXTRA_SNAP_HOST_OPEN, false)
            hostPlaying = intent.getBooleanExtra(RoomService.EXTRA_SNAP_PLAYING, false)
            hostReadyCount = intent.getIntExtra(RoomService.EXTRA_SNAP_READY, 0)
            hostSummary = intent.getStringExtra(RoomService.EXTRA_SNAP_SUMMARY).orEmpty()
            val issue = intent.getStringExtra(RoomService.EXTRA_SNAP_ISSUE).orEmpty()
            if (issue.isNotEmpty() && issue != lastRoomIssue) {
                lastRoomIssue = issue
                showOsd(issue, 5000L)
            }
            pendingAskSid = intent.getStringExtra(RoomService.EXTRA_SNAP_ASK_SID).orEmpty()
            pendingAskWho = intent.getStringExtra(RoomService.EXTRA_SNAP_ASK_WHO).orEmpty()
            updateRoomUi()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        val intent = getIntent()
        val parsed = readLaunchParams(intent) ?: NativeGameLaunchParams()
        currentParams = parsed
        game = NativeGames.of(parsed.gameId) ?: NativeGames.MELEE
        inRoom = parsed.roomMode
        localHost = parsed.localHost
        roomHost = parsed.roomHost
        roomPort = if (parsed.roomPort > 0) parsed.roomPort else MeleeSettings.DEFAULT_ROOM_PORT
        roomName = parsed.roomName
        playerName = parsed.playerName

        libraries = arrayOf(game.libraryName)       // lib<name>.so from the APK's native library directory, nothing else
        arguments = parsed.arguments.toTypedArray()

        val explicitEnv = NativeGameEnv.parseEntries(intent?.getStringArrayExtra(EXTRA_ENVIRONMENT))
        val explicitDisc = explicitEnv["MELEE_DISC"]?.takeIf { it.isNotBlank() && !it.startsWith("/proc/self/fd/") }

        // 1. Hardware GPU + disc + installed-module preflight BEFORE SDL loads libmelee.so
        val gpu = preflightOrToast(
            ctx = this,
            game = game,
            allowExplicitDisc = explicitDisc != null,
        )
        if (gpu == null) {
            preflightFailed = true
            super.onCreate(savedInstanceState)
            finish()
            return
        }
        gpuResult = gpu

        // 2. Bind joined room Wi-Fi Direct network into this :nativegame process when playing as guest
        if (inRoom && !localHost) {
            val roomNet = if (Build.VERSION.SDK_INT >= 33) {
                intent?.getParcelableExtra(EXTRA_ROOM_NETWORK, Network::class.java)
            } else {
                @Suppress("DEPRECATION")
                intent?.getParcelableExtra(EXTRA_ROOM_NETWORK)
            }
            if (roomNet != null) {
                val cm = getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
                if (cm != null && cm.bindProcessToNetwork(roomNet)) {
                    boundRoomNetwork = true
                }
            }
        }

        // 3. Open the user's disc image (local app copy or SAF fd kept open for the game's lifetime)
        val discPath = explicitDisc ?: openDiscPath()
        if (discPath == null) {
            preflightFailed = true
            super.onCreate(savedInstanceState)
            finish()
            return
        }

        // 4. Prepare writable data / cache dirs and resolve live room credentials from @pixeltether-link
        val dataDir = NativeGames.dataDir(this, game.id).apply { mkdirs() }.absolutePath
        val cacheDir = NativeGames.cacheDir(this, game.id).apply { mkdirs() }.absolutePath
        val settings = NativeGames.loadMeleeSettings(this)

        var effHost = roomHost
        var effPort = roomPort
        var roomSid = explicitEnv["PT_MELEE_ROOM_SID"].orEmpty()
        var roomKey = explicitEnv["PT_MELEE_ROOM_KEY"].orEmpty()
        val hasExplicitRoom = !explicitEnv["PT_MELEE_ROOM"].isNullOrBlank()
        if (inRoom && (roomSid.isBlank() || roomKey.isBlank() || (!hasExplicitRoom && effHost.isBlank()))) {
            val creds = queryLinkCredentials()
            if (roomSid.isBlank()) roomSid = creds.sid
            if (roomKey.isBlank()) roomKey = creds.key
            if (effHost.isBlank() && creds.peerIp.isNotBlank()) effHost = creds.peerIp
            if (effPort <= 0 && creds.serverPort > 0) effPort = creds.serverPort
            if (roomSid.isBlank() || roomKey.isBlank()) {
                RoomLog.add(this, "native ${game.id}: room credentials not yet available on @pixeltether-link")
            }
        }

        // Strip any stale /proc/self/fd/ entry from overrides so the fresh fd always wins
        val cleanOverrides = LinkedHashMap<String, String>()
        for ((k, v) in explicitEnv) {
            if (k == "MELEE_DISC" && v.startsWith("/proc/self/fd/")) continue
            cleanOverrides[k] = v
        }
        val env = NativeGameEnv.build(
            settings = settings,
            discPath = discPath,
            dataDir = dataDir,
            cacheDir = cacheDir,
            roomMode = inRoom,
            roomHost = effHost.ifBlank { null },
            roomPort = effPort,
            roomSid = roomSid.ifBlank { null },
            roomKey = roomKey.ifBlank { null },
            overrides = cleanOverrides,
        )
        applyProcessEnvironment(env)

        // 5. Let SDLActivity load libmelee.so, set up JNI, and create AuroraSurface
        super.onCreate(savedInstanceState)
        if (SDLActivity.mBrokenLibraries) {
            val gameName = getString(game.nameRes)
            val detail = loadError?.takeIf { it.isNotBlank() } ?: "SDL init failed"
            Toast.makeText(this, getString(R.string.ng_module_load_failed, gameName, detail), Toast.LENGTH_LONG).show()
            closeSafFd()
            finish()
            return
        }

        // 6. Layer our transparent GameCube pad + room host HUD above SDLActivity's AuroraSurface
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val sdlLayout = SDLActivity.getContentView() as? ViewGroup
        if (sdlLayout != null) {
            val overlay = layoutInflater.inflate(R.layout.activity_native_game, sdlLayout, false) as FrameLayout
            sdlLayout.addView(
                overlay,
                RelativeLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.MATCH_PARENT,
                )
            )
            root = overlay
            pad = overlay.findViewById(R.id.pad)
            menuBtn = overlay.findViewById(R.id.menuBtn)
            roomStartBtn = overlay.findViewById(R.id.roomStartBtn)
            osdText = overlay.findViewById(R.id.osdText)
            overlayReady = true

            pad.setLayoutProfile(game.padLayoutId)
            pad.onGameCubePad = { bytes ->
                if (!usePad()) virtualPad.send(bytes)
            }
            padEditor = PadEditorController(
                activity = this,
                root = root,
                pad = pad,
                allowSystemSwitch = false,
                onClosed = {
                    menuBtn.visibility = View.VISIBLE
                    updateRoomUi()
                    applyInputMode()
                    focusGameSurface()
                },
            )
            menuBtn.setOnClickListener { openMenu() }
            roomStartBtn.setOnClickListener { RoomService.send(this, RoomService.ACTION_START) }
            updateRoomUi()
            applyInputMode()
        }

        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowInsetsControllerCompat(window, window.decorView).apply {
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            hide(WindowInsetsCompat.Type.systemBars())
        }
        focusGameSurface()
    }

    // ---- SDLActivity overrides (matching .melee-drop sample) ----

    override fun getLibraries(): Array<String> = libraries

    override fun loadLibraries() {
        if (preflightFailed) {
            throw UnsatisfiedLinkError("native game preflight aborted")
        }
        try {
            super.loadLibraries()          // SDL.loadLibrary -> System.loadLibrary("melee") from the APK's native library dir
        } catch (t: Throwable) {
            loadError = t.message?.takeIf { it.isNotBlank() } ?: t.javaClass.simpleName
            throw t
        }
    }

    override fun getArguments(): Array<String> = arguments

    // Aurora's renderer starts only once AuroraSurface reports nativeSetSurfaceReady(true).
    override fun createSDLSurface(context: Context): SDLSurface {
        val surface = AuroraSurface(context)
        auroraSurface = surface
        return surface
    }

    override fun main() {
        val library = getMainSharedObject()
        val function = getMainFunction()
        val args = getArguments()
        sdlMainStarted = true
        mainHandler.removeCallbacks(syncPadTask)
        mainHandler.postDelayed(syncPadTask, 800L)
        val rc = SDLActivity.nativeRunMain(library, function, args)
        sdlMainStarted = false
        if (rc != 0) {
            RoomLog.add(this, "native ${game.id}: SDL_main exited rc=$rc")
            val gpuSummary = gpuResult?.summary.orEmpty()
            mainHandler.post {
                if (!isFinishing && !isDestroyed) {
                    val msg = when (rc) {
                        1 -> getString(R.string.ng_gpu_software_refused, gpuSummary.ifEmpty { "none" })
                        3 -> getString(R.string.ng_file_open_failed, "disc rejected (rc=3)")
                        else -> getString(R.string.ng_game_exited_err, rc)
                    }
                    Toast.makeText(this, msg, Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    // ---- Self-restart interception (preserve solo/room extras across launch activity restart) ----

    private fun isLaunchRestartIntent(intent: Intent): Boolean {
        if (intent.getBooleanExtra(EXTRA_NATIVE_GAME_EXIT, false)) return false
        if (intent.getBooleanExtra(EXTRA_NATIVE_GAME_RESTART, false)) return false
        val targetPkg = intent.component?.packageName ?: intent.`package`
        if (targetPkg != null && targetPkg != packageName) return false
        if (intent.component?.className == MainActivity::class.java.name) return true
        return intent.action == Intent.ACTION_MAIN && intent.hasCategory(Intent.CATEGORY_LAUNCHER)
    }

    override fun startActivity(intent: Intent?, options: Bundle?) {
        if (intent != null && isLaunchRestartIntent(intent)) {
            restarting = true
            writeLaunchParams(intent, currentParams)
            intent.putExtra(EXTRA_NATIVE_GAME_RESTART, true)
        }
        super.startActivity(intent, options)
    }

    override fun onNewIntent(intent: Intent?) {
        super.onNewIntent(intent)
        if (intent == null || intent.getBooleanExtra(EXTRA_NATIVE_GAME_EXIT, false)) return
        if (sdlMainStarted && !restarting) {
            // If the module re-delivered a restart directly to NativeGameActivity, bounce via MainActivity
            // so the :nativegame process restarts cleanly with identical extras.
            val next = readLaunchParams(intent) ?: currentParams
            val bounce = Intent(this, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                .putExtra(EXTRA_NATIVE_GAME_RESTART, true)
            writeLaunchParams(bounce, next)
            restarting = true
            super.startActivity(bounce, null)
            finish()
        }
    }

    // ---- Disc, environment & @pixeltether-link helpers ----

    private fun openDiscPath(): String? {
        val localCopy = NativeGames.localCopyFile(this, game.id)
        if (localCopy != null) return localCopy.absolutePath
        val fileUri = NativeGames.fileUri(this, game.id)
        if (fileUri == null) {
            Toast.makeText(this, getString(R.string.ng_file_missing_toast, getString(game.nameRes)), Toast.LENGTH_LONG).show()
            return null
        }
        val pfd = try {
            contentResolver.openFileDescriptor(fileUri, "r")
        } catch (e: Exception) {
            Toast.makeText(this, getString(R.string.ng_file_open_failed, e.message ?: e.javaClass.simpleName), Toast.LENGTH_LONG).show()
            return null
        }
        if (pfd == null) {
            Toast.makeText(this, getString(R.string.ng_file_open_failed, "no file descriptor"), Toast.LENGTH_LONG).show()
            return null
        }
        safPfd = pfd
        return "/proc/self/fd/${pfd.fd}"
    }

    private fun closeSafFd() {
        safPfd?.let { try { it.close() } catch (_: Exception) {} }
        safPfd = null
    }

    private fun applyProcessEnvironment(env: Map<String, String>) {
        for (key in NativeGameEnv.CLEAR_BEFORE_LAUNCH) {
            if (key !in env) {
                try { Os.unsetenv(key) } catch (_: ErrnoException) {}
            }
        }
        for ((key, value) in env) {
            try {
                Os.setenv(key, value, true)
            } catch (e: ErrnoException) {
                Log.e(TAG, "setenv $key failed", e)
            }
        }
    }

    private fun queryLinkSocket(addr: LocalSocketAddress): LinkCredentials? {
        return try {
            LocalSocket().use { sock ->
                sock.soTimeout = 1000
                sock.connect(addr)
                sock.outputStream.write("GET\n".toByteArray(Charsets.US_ASCII))
                sock.outputStream.flush()
                val raw = sock.inputStream.bufferedReader().readText().trim()
                if (raw.isEmpty()) return null
                val o = JSONObject(raw)
                LinkCredentials(
                    sid = if (o.isNull("session_id")) "" else o.optString("session_id", ""),
                    key = if (o.isNull("session_key")) "" else o.optString("session_key", ""),
                    peerIp = if (o.isNull("peer_ip")) "" else o.optString("peer_ip", ""),
                    serverPort = o.optInt("server_port", 0),
                )
            }
        } catch (_: Exception) {
            null
        }
    }

    private fun queryLinkCredentials(): LinkCredentials {
        queryLinkSocket(LocalSocketAddress("pixeltether-link", LocalSocketAddress.Namespace.ABSTRACT))
            ?.takeIf { it.sid.isNotBlank() && it.key.isNotBlank() }
            ?.let { return it }
        val fallbackDirs = if (localHost) listOf("netlink-local", "netlink-join") else listOf("netlink-join", "netlink-local")
        for (dirName in fallbackDirs) {
            val sockFile = File(File(filesDir, dirName), "link.sock")
            if (sockFile.exists()) {
                queryLinkSocket(LocalSocketAddress(sockFile.absolutePath, LocalSocketAddress.Namespace.FILESYSTEM))
                    ?.takeIf { it.sid.isNotBlank() && it.key.isNotBlank() }
                    ?.let { return it }
            }
        }
        return LinkCredentials()
    }

    // ---- Activity lifecycle ----

    private fun setSustainedPerformance(on: Boolean) {
        val pm = getSystemService(PowerManager::class.java)
        if (pm != null && pm.isSustainedPerformanceModeSupported) {
            try { window.setSustainedPerformanceMode(on) } catch (_: Exception) {}
        }
    }

    private fun focusGameSurface() {
        if (padEditor?.isOpen == true) return
        if (menuDialog?.isShowing == true || askDialog?.isShowing == true || statusDialog?.isShowing == true) return
        auroraSurface?.requestFocus()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) focusGameSurface()
    }

    override fun onResume() {
        super.onResume()
        if (preflightFailed || SDLActivity.mBrokenLibraries || !overlayReady) return
        setSustainedPerformance(true)
        getSystemService(InputManager::class.java)?.registerInputDeviceListener(this, mainHandler)
        selectHeld = false
        startHeld = false
        comboLatched = false
        pad.reloadLayout()
        applyInputMode()
        if (inRoom && localHost && !snapReceiverRegistered) {
            val f = IntentFilter(RoomService.BROADCAST_ROOM_STATE)
            ContextCompat.registerReceiver(this, roomSnapReceiver, f, ContextCompat.RECEIVER_NOT_EXPORTED)
            snapReceiverRegistered = true
            RoomService.send(this, RoomService.ACTION_SNAPSHOT)
        }
        updateRoomUi()
        focusGameSurface()
    }

    override fun onPause() {
        mainHandler.removeCallbacks(hideOsd)
        mainHandler.removeCallbacks(pollStatusTask)
        mainHandler.removeCallbacks(syncPadTask)
        if (overlayReady) {
            if (snapReceiverRegistered) {
                snapReceiverRegistered = false
                try { unregisterReceiver(roomSnapReceiver) } catch (_: Exception) {}
            }
            getSystemService(InputManager::class.java)?.unregisterInputDeviceListener(this)
            pad.release()
            virtualPad.sendNeutral()
            selectHeld = false
            startHeld = false
            comboLatched = false
            menuDialog?.dismiss(); menuDialog = null
            askDialog?.dismiss(); askDialog = null; askSid = null
            statusDialog?.dismiss(); statusDialog = null; statusText = null
            padEditor?.dismissDialogs()
        }
        setSustainedPerformance(false)
        super.onPause()
    }

    override fun onDestroy() {
        mainHandler.removeCallbacksAndMessages(null)
        menuDialog?.dismiss(); menuDialog = null
        askDialog?.dismiss(); askDialog = null; askSid = null
        statusDialog?.dismiss(); statusDialog = null; statusText = null
        padEditor?.close(silent = true)
        if (snapReceiverRegistered) {
            snapReceiverRegistered = false
            try { unregisterReceiver(roomSnapReceiver) } catch (_: Exception) {}
        }
        if (!SDLActivity.mBrokenLibraries) {
            virtualPad.detach()
        }
        if (boundRoomNetwork) {
            boundRoomNetwork = false
            try {
                (getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager)?.bindProcessToNetwork(null)
            } catch (_: Exception) {}
        }
        super.onDestroy()
        // Close SAF disc fd only after SDLActivity.onDestroy() has joined SDLThread and quit native code.
        closeSafFd()
        if (isFinishing) {
            // Exit the isolated :nativegame process after destroy completes so the next launch or
            // self-restart always gets clean SDLActivity static state and clean module globals.
            Handler(Looper.getMainLooper()).postDelayed({ exitProcess(0) }, 50L)
        }
    }

    // ---- Controller input mode & virtual SDL gamepad ----

    private fun usePad(): Boolean = when (NativeGames.inputMode(this, game.id)) {
        RoomPrefs.IN_ONSCREEN -> false
        RoomPrefs.IN_PAD -> true
        else -> GamepadMap.hasGamepad()
    }

    private fun applyInputMode() {
        if (!overlayReady) return
        val showOnscreen = padEditor?.isOpen == true || !usePad()
        pad.visibility = if (showOnscreen) View.VISIBLE else View.GONE
        syncVirtualPad()
    }

    private fun syncVirtualPad() {
        if (!overlayReady || preflightFailed || SDLActivity.mBrokenLibraries) return
        if (!usePad() && padEditor?.isOpen != true) {
            if (sdlMainStarted) virtualPad.ensureAttached()
        } else {
            virtualPad.detach()
        }
    }

    override fun onInputDeviceAdded(id: Int) = applyInputMode()
    override fun onInputDeviceRemoved(id: Int) {
        pad.release()
        virtualPad.sendNeutral()
        applyInputMode()
    }
    override fun onInputDeviceChanged(id: Int) = applyInputMode()

    /**
     * Bridges the on-screen 8-byte [GameCubePad] into SDL3's Android controller manager as a virtual
     * gamepad (only while on-screen controls are active; detached whenever a physical pad is active).
     */
    private inner class SdlVirtualPad {
        private var attached = false
        private var prevButtons = 0
        private var prevAxes = GameCubeSdlMapper.neutralAxes()

        fun ensureAttached(): Boolean {
            if (attached) return true
            if (SDLActivity.mBrokenLibraries || !sdlMainStarted) return false
            return try {
                SDLPadBridge.addJoystick(
                    GameCubeSdlMapper.VIRTUAL_DEVICE_ID,
                    GameCubeSdlMapper.VIRTUAL_NAME,
                    GameCubeSdlMapper.VIRTUAL_DESC,
                    0,
                    0,
                    GameCubeSdlMapper.BUTTON_MASK,
                    GameCubeSdlMapper.AXIS_COUNT,
                    GameCubeSdlMapper.AXIS_MASK,
                    0,
                )
                attached = true
                prevButtons = 0
                prevAxes = GameCubeSdlMapper.neutralAxes()
                for (i in prevAxes.indices) {
                    SDLPadBridge.joyAxis(GameCubeSdlMapper.VIRTUAL_DEVICE_ID, i, prevAxes[i])
                }
                true
            } catch (_: UnsatisfiedLinkError) {
                false
            }
        }

        fun send(raw: ByteArray) {
            if (!ensureAttached()) return
            val state = GameCubePad.decode(raw)
            val changed = state.buttons xor prevButtons
            if (changed != 0) {
                for ((mask, keyCode) in GameCubeSdlMapper.BUTTON_MAP) {
                    if ((changed and mask) != 0) {
                        try {
                            if ((state.buttons and mask) != 0) {
                                SDLPadBridge.padDown(GameCubeSdlMapper.VIRTUAL_DEVICE_ID, keyCode)
                            } else {
                                SDLPadBridge.padUp(GameCubeSdlMapper.VIRTUAL_DEVICE_ID, keyCode)
                            }
                        } catch (_: UnsatisfiedLinkError) {}
                    }
                }
                prevButtons = state.buttons
            }
            val axes = GameCubeSdlMapper.toAxes(state)
            for (i in axes.indices) {
                if (axes[i] != prevAxes[i]) {
                    prevAxes[i] = axes[i]
                    try {
                        SDLPadBridge.joyAxis(GameCubeSdlMapper.VIRTUAL_DEVICE_ID, i, axes[i])
                    } catch (_: UnsatisfiedLinkError) {}
                }
            }
        }

        fun sendNeutral() {
            if (!attached) return
            send(GameCubePad.neutralBytes())
        }

        fun detach() {
            if (!attached) return
            sendNeutral()
            attached = false
            prevButtons = 0
            prevAxes = GameCubeSdlMapper.neutralAxes()
            try {
                SDLPadBridge.removeJoystick(GameCubeSdlMapper.VIRTUAL_DEVICE_ID)
            } catch (_: UnsatisfiedLinkError) {}
        }
    }

    // ---- Key dispatch (physical controllers pass straight through to SDLActivity / AuroraSurface) ----

    @Suppress("DEPRECATION")
    override fun onBackPressed() {
        if (padEditor?.isOpen == true) {
            padEditor?.close()
            return
        }
        if (overlayReady && !isFinishing) {
            openMenu()
            return
        }
        super.onBackPressed()
    }

    override fun dispatchKeyEvent(e: KeyEvent): Boolean {
        if (padEditor?.isOpen == true) {
            if (padEditor?.handleKeyEvent(e) == true) return true
            return super.dispatchKeyEvent(e)
        }
        val dialogOpen = menuDialog?.isShowing == true || askDialog?.isShowing == true || statusDialog?.isShowing == true
        if (dialogOpen) {
            return super.dispatchKeyEvent(e)
        }
        if (e.keyCode == KeyEvent.KEYCODE_BACK) {
            if (e.action == KeyEvent.ACTION_UP && !e.isCanceled) openMenu()
            return true
        }
        if (GamepadMap.isPadSource(e.source)) {
            if (e.keyCode == KeyEvent.KEYCODE_BUTTON_MODE) {
                if (e.action == KeyEvent.ACTION_DOWN && e.repeatCount == 0) openMenu()
                return true
            }
            if (e.keyCode == KeyEvent.KEYCODE_BUTTON_SELECT || e.keyCode == KeyEvent.KEYCODE_BUTTON_START) {
                val down = e.action == KeyEvent.ACTION_DOWN
                if (e.keyCode == KeyEvent.KEYCODE_BUTTON_SELECT) selectHeld = down
                if (e.keyCode == KeyEvent.KEYCODE_BUTTON_START) startHeld = down
                if (selectHeld && startHeld) {
                    if (!comboLatched) {
                        comboLatched = true
                        openMenu()
                    }
                    return true
                } else {
                    comboLatched = false
                }
            }
        }
        return super.dispatchKeyEvent(e)
    }

    // ---- Room host overlay & in-game menu ----

    private fun showOsd(msg: String, durationMs: Long = 3500L) {
        if (!overlayReady) return
        osdText.text = msg
        osdText.visibility = View.VISIBLE
        mainHandler.removeCallbacks(hideOsd)
        mainHandler.postDelayed(hideOsd, durationMs)
    }

    private fun updateRoomUi() {
        if (!overlayReady) return
        val editing = padEditor?.isOpen == true
        val showStart = inRoom && localHost && hostOpen && hostReadyCount >= 1 && !editing
        roomStartBtn.visibility = if (showStart) View.VISIBLE else View.GONE
        if (showStart) roomStartBtn.text = getString(R.string.emu_room_start, hostReadyCount)
        statusText?.let { it.text = hostSummary }
        renderAsk()
    }

    private fun renderAsk() {
        val sid = if (inRoom && localHost && padEditor?.isOpen != true) pendingAskSid else ""
        if (askDialog != null && (sid.isEmpty() || sid != askSid)) {
            askDialog?.dismiss(); askDialog = null; askSid = null
        }
        if (sid.isEmpty() || askDialog != null || isFinishing || isDestroyed) return
        val who = pendingAskWho.ifEmpty { "?" }
        askSid = sid
        askDialog = MaterialAlertDialogBuilder(this)
            .setTitle(R.string.ask_title)
            .setMessage(getString(R.string.ask_text, who))
            .setCancelable(false)
            .setPositiveButton(R.string.accept) { _, _ -> answerAsk(sid, true) }
            .setNegativeButton(R.string.reject) { _, _ -> answerAsk(sid, false) }
            .setOnDismissListener { focusGameSurface() }
            .showPad()
    }

    private fun answerAsk(sid: String, ok: Boolean) {
        askDialog = null; askSid = null
        RoomService.send(this, RoomService.ACTION_ANSWER) {
            it.putExtra(RoomService.EXTRA_SID, sid)
            it.putExtra(RoomService.EXTRA_OK, ok)
        }
        focusGameSurface()
    }

    private fun connStatus() {
        val t = TextView(this).apply {
            typeface = Typeface.MONOSPACE; textSize = 13f
            val p = (20 * resources.displayMetrics.density).toInt(); setPadding(p, p / 2, p, p / 2)
            text = hostSummary
        }
        statusText = t
        statusDialog = MaterialAlertDialogBuilder(this)
            .setTitle(R.string.conn_status)
            .setView(ScrollView(this).apply { addView(t) })
            .setPositiveButton(android.R.string.ok, null)
            .setOnDismissListener {
                statusText = null
                statusDialog = null
                mainHandler.removeCallbacks(pollStatusTask)
                focusGameSurface()
            }
            .showPad()
        RoomService.send(this, RoomService.ACTION_SNAPSHOT)
        mainHandler.removeCallbacks(pollStatusTask)
        mainHandler.postDelayed(pollStatusTask, 1000L)
    }

    private fun openPadEditor() {
        if (!overlayReady || padEditor?.isOpen == true || isFinishing) return
        pad.release()
        virtualPad.detach()
        menuBtn.visibility = View.GONE
        roomStartBtn.visibility = View.GONE
        pad.visibility = View.VISIBLE
        padEditor?.open()
    }

    private fun pickInputMode() {
        val modes = intArrayOf(RoomPrefs.IN_ONSCREEN, RoomPrefs.IN_PAD, RoomPrefs.IN_AUTO)
        val labels = arrayOf(
            getString(R.string.input_onscreen),
            getString(R.string.input_pad),
            getString(R.string.input_auto),
        )
        val cur = modes.indexOf(NativeGames.inputMode(this, game.id)).coerceAtLeast(0)
        menuDialog = MaterialAlertDialogBuilder(this)
            .setTitle(R.string.ng_controls_input_title)
            .setSingleChoiceItems(labels, cur) { d, which ->
                NativeGames.setInputMode(this, game.id, modes[which])
                applyInputMode()
                d.dismiss()
            }
            .setNegativeButton(android.R.string.cancel, null)
            .setOnDismissListener { menuDialog = null; focusGameSurface() }
            .showPad()
    }

    private fun showGpuInfo() {
        val gpu = gpuResult ?: GpuCheck.probe(this).also { gpuResult = it }
        val msg = buildString {
            append(getString(R.string.ng_gpu_info_device, gpu.summary))
            if (gpu.vendor.isNotEmpty()) append('\n').append(gpu.vendor)
        }
        menuDialog = MaterialAlertDialogBuilder(this)
            .setTitle(R.string.ng_gpu_info_title)
            .setMessage(msg)
            .setPositiveButton(android.R.string.ok, null)
            .setOnDismissListener { menuDialog = null; focusGameSurface() }
            .showPad()
    }

    private fun openMenu() {
        if (!overlayReady || menuDialog?.isShowing == true || padEditor?.isOpen == true || isFinishing) return
        pad.release()
        virtualPad.sendNeutral()
        val items = ArrayList<GridItem>()
        if (inRoom && localHost) {
            if (hostOpen && hostReadyCount >= 1) {
                items += GridItem(R.drawable.ic_tile_play, getString(R.string.start)) {
                    RoomService.send(this, RoomService.ACTION_START)
                }
            }
            if (hostPlaying) {
                items += GridItem(R.drawable.ic_tile_exit, getString(R.string.menu_end)) {
                    MaterialAlertDialogBuilder(this).setMessage(R.string.end_confirm)
                        .setPositiveButton(R.string.menu_end) { _, _ -> RoomService.send(this, RoomService.ACTION_END) }
                        .setNegativeButton(android.R.string.cancel, null)
                        .setOnDismissListener { focusGameSurface() }
                        .showPad()
                }
            }
            items += GridItem(R.drawable.ic_tile_search, getString(R.string.conn_status)) { connStatus() }
        }
        items += GridItem(R.drawable.ic_tile_gamepad, getString(R.string.menu_controls)) { pickInputMode() }
        items += GridItem(R.drawable.ic_tile_touch, getString(R.string.edit_onscreen_controls)) { openPadEditor() }
        items += GridItem(R.drawable.ic_tile_perf, getString(R.string.ng_gpu_info_title)) { showGpuInfo() }
        items += GridItem(R.drawable.ic_tile_exit, getString(R.string.menu_exit_game)) { exitGame() }
        items += GridItem(R.drawable.ic_tile_play, getString(R.string.menu_resume)) {}
        val dlg = MaterialAlertDialogBuilder(this).setTitle(R.string.menu).showGrid(items)
        dlg.setOnDismissListener {
            if (menuDialog === dlg) menuDialog = null
            focusGameSurface()
        }
        menuDialog = dlg
    }

    private fun exitGame() {
        pad.release()
        virtualPad.detach()
        val intent = Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            .putExtra(EXTRA_NATIVE_GAME_EXIT, true)
        super.startActivity(intent, null)
        finish()
    }
}
