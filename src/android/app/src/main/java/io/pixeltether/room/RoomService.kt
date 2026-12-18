package io.pixeltether.room

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.BroadcastReceiver
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import java.io.File

/**
 * Foreground service that owns the room: the Wi-Fi Direct group, the native link server and the locks.
 * Content the consoles send (games, states, cores) lives in app-private storage (filesDir/room); the
 * server never sends a game to a console. Games are deleted when the room closes unless the user chose
 * "Keep for next time" (then at most KEEP_MAX bytes are kept, oldest removed first).
 */
class RoomService : Service(), WifiDirectRoom.Callback {
    companion object {
        const val ACTION_OPEN = "open"; const val ACTION_OPEN_CONSOLE = "open_console"
        const val ACTION_CLOSE = "close"
        const val ACTION_START = "start"; const val ACTION_END = "end"; const val ACTION_ANSWER = "answer"
        const val ACTION_PAUSE = "pause"
        const val ACTION_CONFIRM_PAIR = "confirm_pair"; const val ACTION_REJECT_PAIR = "reject_pair"
        const val ACTION_SNAPSHOT = "snapshot"
        const val BROADCAST_ROOM_STATE = "io.pixeltether.room.ROOM_STATE"
        const val EXTRA_SNAP_HOST_OPEN = "host_open"
        const val EXTRA_SNAP_PLAYING = "playing"
        const val EXTRA_SNAP_READY = "ready"
        const val EXTRA_SNAP_ISSUE = "issue"
        const val EXTRA_SNAP_ASK_SID = "ask_sid"
        const val EXTRA_SNAP_ASK_WHO = "ask_who"
        const val EXTRA_SNAP_SUMMARY = "summary"
        const val EXTRA_NAME = "name"; const val EXTRA_SYS = "sys"; const val EXTRA_SID = "sid"; const val EXTRA_OK = "ok"
        const val KEEP_MAX = 32L * 1024 * 1024
        private const val CH = "room"; private const val NOTE_ID = 1
        @Volatile var running = false
            private set

        fun send(ctx: Context, action: String, fill: (Intent) -> Unit = {}) {
            val i = Intent(ctx, RoomService::class.java).setAction(action).also(fill)
            if (action == ACTION_OPEN || action == ACTION_OPEN_CONSOLE) ctx.startForegroundService(i) else ctx.startService(i)
        }

        fun roomDir(ctx: Context) = File(ctx.filesDir, "room")
        fun keep(ctx: Context) = ctx.getSharedPreferences("room", MODE_PRIVATE).getBoolean("keep", false)
        fun setKeep(ctx: Context, v: Boolean) = ctx.getSharedPreferences("room", MODE_PRIVATE).edit()
            .putBoolean("keep", v).apply()
    }

    private val main = Handler(Looper.getMainLooper())
    private var room: WifiDirectRoom? = null
    private var serverUp = false
    private var consoleMode = false
    private var netLinkUp = false
    private var lastNote = ""
    private var wake: PowerManager.WakeLock? = null
    private var wlock: WifiManager.WifiLock? = null
    private var name = ""
    private var roomSys = Sys.GBA
    /** diagnostics: when the phone's own Wi-Fi finished a scan (field: input gaps every ~20 s with the console fine) */
    private var scanRx: BroadcastReceiver? = null
    private var localSav: File? = null        // app-private battery save of the phone's game, one per ROM

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        running = true
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_OPEN -> open(
                intent.getStringExtra(EXTRA_NAME) ?: Build.MODEL,
                asConsole = false,
                sys = Sys.of(intent.getStringExtra(EXTRA_SYS)) ?: RoomPrefs.roomSys(this)
            )
            ACTION_OPEN_CONSOLE -> open(intent.getStringExtra(EXTRA_NAME) ?: Build.MODEL, asConsole = true, sys = Sys.GBA)
            ACTION_CLOSE -> close(null)
            ACTION_START -> if (serverUp) {
                syncPlayers()
                if (!CoreBuild.blocksSoloStart(RoomState.slots, RoomState.localSlot)) NativeHost.startGame()
                else RoomState.changed()
            }
            ACTION_END -> if (serverUp) NativeHost.endGame()
            ACTION_PAUSE -> if (serverUp && RoomState.phase == RoomState.Phase.PLAYING && !RoomState.paused) NativeHost.pauseForPlayers()
            ACTION_ANSWER -> if (serverUp) {
                val sid = intent.getStringExtra(EXTRA_SID).orEmpty()
                if (sid.isNotEmpty()) NativeHost.answer(sid, intent.getBooleanExtra(EXTRA_OK, false))
                RoomState.asks.removeAll { it.first == sid }; RoomState.changed()
                if (RoomState.localNativeGameId.isNotEmpty()) broadcastNativeSnapshot()
            }
            ACTION_SNAPSHOT -> {
                broadcastNativeSnapshot()
                if (!serverUp && !consoleMode && room == null) stopSelf(startId)
            }
            ACTION_CONFIRM_PAIR -> if (consoleMode && netLinkUp) { NetLink.confirm(); pollConsoleOnce() }
            ACTION_REJECT_PAIR -> if (consoleMode && netLinkUp) { NetLink.reject(); pollConsoleOnce() }
        }
        return START_NOT_STICKY
    }

    private fun notification(text: String): Notification {
        val nm = getSystemService(NotificationManager::class.java)
        if (nm.getNotificationChannel(CH) == null)
            nm.createNotificationChannel(NotificationChannel(CH, getString(R.string.app_name), NotificationManager.IMPORTANCE_LOW))
        val pi = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, CH).setSmallIcon(R.drawable.ic_room).setContentTitle(getString(R.string.app_name))
            .setContentText(text).setContentIntent(pi).setOngoing(true).build()
    }

    private fun open(n: String, asConsole: Boolean, sys: Sys) {
        if (RoomState.phase == RoomState.Phase.OPENING || RoomState.phase == RoomState.Phase.OPEN ||
            RoomState.phase == RoomState.Phase.PLAYING) return
        if (RoomJoin.isJoined) RoomJoin.leave(this)
        running = true
        consoleMode = asConsole
        name = n
        roomSys = if (asConsole || !sys.supportsRoom || (sys == Sys.NEOGEO && !Cores.neoGeoAvailable(this))) Sys.GBA else sys
        lastNote = getString(if (asConsole) R.string.console_opening else R.string.note_opening)
        val note = notification(lastNote)
        if (Build.VERSION.SDK_INT >= 34) startForeground(NOTE_ID, note, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
        else startForeground(NOTE_ID, note)
        // locks for the room's whole life: the CPU stays awake (screen off) and, by quality, the Wi-Fi radio too
        wake = (getSystemService(POWER_SERVICE) as PowerManager).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK,
            "PixelTether:room").apply { setReferenceCounted(false); acquire(6 * 3600_000L) }
        val mode = when (RoomPrefs.quality(this)) {
            RoomPrefs.Q_TURBO -> WifiManager.WIFI_MODE_FULL_LOW_LATENCY
            // HIGH_PERF is a no-op on Android 10+; LOW_LATENCY turns Wi-Fi power save off and holds back background
            // scans while the room is in front (field: 2 s freezes every 20 s during a game)
            RoomPrefs.Q_OPTIMIZED -> if (Build.VERSION.SDK_INT >= 29) WifiManager.WIFI_MODE_FULL_LOW_LATENCY
                                     else @Suppress("DEPRECATION") WifiManager.WIFI_MODE_FULL_HIGH_PERF
            else -> 0
        }
        wlock = if (mode == 0) null else (applicationContext.getSystemService(WIFI_SERVICE) as WifiManager)
            .createWifiLock(mode, "PixelTether:room").apply { setReferenceCounted(false); acquire() }
        if (scanRx == null) scanRx = object : BroadcastReceiver() {
            override fun onReceive(c: Context, i: Intent) {
                RoomLog.add(c, "phone wifi scan finished (new results ${i.getBooleanExtra(WifiManager.EXTRA_RESULTS_UPDATED, false)})")
            }
        }.also {
            try {
                val f = IntentFilter(WifiManager.SCAN_RESULTS_AVAILABLE_ACTION)
                if (Build.VERSION.SDK_INT >= 33) registerReceiver(it, f, Context.RECEIVER_NOT_EXPORTED) else registerReceiver(it, f)
            } catch (_: Exception) {}
        }
        RoomState.reset()
        RoomState.mode = if (asConsole) RoomState.Mode.CONSOLE else RoomState.Mode.SERVER
        RoomState.roomName = n
        RoomState.roomSys = roomSys
        RoomState.maxPlayers = roomSys.maxPlayers
        RoomState.phase = RoomState.Phase.OPENING
        RoomState.message = getString(if (asConsole) R.string.console_opening else R.string.status_opening)
        RoomState.changed()
        room = WifiDirectRoom(this, this, RoomPrefs.band5(this)).also { it.open(n) }
    }

    override fun onRoomUp(ssid: String, ownerIp: String) {
        if (!running || room == null) return          // a late group callback after the room was closed
        if (consoleMode) {
            val nlDir = File(filesDir, "netlink").apply { mkdirs() }
            val err = NetLink.open(ownerIp, null, "host", name, nlDir.absolutePath, true, null)
            if (err != null) { close(getString(R.string.err_netlink, err)); return }
            netLinkUp = true
            RoomState.mode = RoomState.Mode.CONSOLE
            RoomState.phase = RoomState.Phase.OPEN
            RoomState.ssid = ssid; RoomState.ownerIp = ownerIp
            RoomState.linkState = "connecting"; RoomState.linkMessage = "msg.waiting_console"
            RoomState.message = getString(R.string.console_status_waiting, name)
            updateNote(RoomState.message)
            RoomState.changed()
            main.post(pollConsole)
            return
        }
        val dir = roomDir(this).apply { mkdirs() }
        val sys = File(filesDir, "system").apply { mkdirs() }
        if (roomSys.isLockstep) {
            // Non-GBA lockstep room: server relays inputs only (0 emulators inside pt_host).
            val sysId = if (roomSys.isGeneric) "" else roomSys.id
            val rc = NativeHost.start(dir.absolutePath, sys.absolutePath, name, TrustList.ABI, "", "", "",
                ownerIp, roomSys.maxPlayers, 0, 0, roomSys.roomKind, sysId, roomSys.fps, roomSys.noResync)
            if (rc != 0) { close(getString(R.string.err_server, rc)); return }
            serverUp = true
            RoomState.roomName = name; RoomState.roomSys = roomSys; RoomState.maxPlayers = roomSys.maxPlayers
            RoomState.detectedSys = ""
            RoomState.localSlot = -1; RoomState.localLockstep = false; RoomState.localNativeGameId = ""; RoomState.message = ""
            if (RoomPrefs.playLocal(this) && roomSys.playsOnPhone) {      // emulated lockstep rooms
                // Phone plays as a normal lockstep player connecting to 127.0.0.1 via @pixeltether-link.
                try { android.system.Os.setenv("PIXELTETHER_NAME", name.take(31), true) } catch (_: Exception) {}
                val nlDir = File(filesDir, "netlink-local").apply { mkdirs() }
                val err = NetLink.openLocalRoom(name.take(24), name.take(24), nlDir.absolutePath, true)
                if (err != null) RoomState.message = getString(R.string.err_local, err)
                else { netLinkUp = true; RoomState.localLockstep = true }
            } else if (roomSys.isGeneric && RoomPrefs.playLocalNative(this)) {
                // Game room with "Play on this phone": register pth_host_local_key via NetLink.openLocalRoom
                // so NativeGameActivity joins 127.0.0.1 as a normal player slot.
                val ng = NativeGames.readyGameById(this, RoomPrefs.localNativeGameId(this))
                    ?: NativeGames.readyGames(this).firstOrNull()
                if (ng != null) {
                    try { android.system.Os.setenv("PIXELTETHER_NAME", name.take(31), true) } catch (_: Exception) {}
                    val nlDir = File(filesDir, "netlink-local").apply { mkdirs() }
                    val err = NetLink.openLocalRoom(name.take(24), name.take(24), nlDir.absolutePath, true)
                    if (err != null) RoomState.message = getString(R.string.err_local, err)
                    else { netLinkUp = true; RoomState.localLockstep = true; RoomState.localNativeGameId = ng.id }
                }
            }
            RoomState.phase = RoomState.Phase.OPEN; RoomState.ssid = ssid; RoomState.ownerIp = ownerIp
            val openMsg = getString(R.string.status_open_sys, name, getString(roomSys.nameRes))
            if (RoomState.message.isEmpty()) RoomState.message = openMsg
            updateNote(openMsg)
            RoomState.changed()
            main.post(poll)
            return
        }
        RoomState.jit = NativeHost.jitProbe()
        // one twin per bundled official build: libgpsp_pt_<12 hex of the build id>.so
        val ids = TrustList.bundledBuildIds(this)
        val paths = ids.map { File(applicationInfo.nativeLibraryDir, "libgpsp_pt_${it.substringAfterLast(':')}.so").absolutePath }
        // + official twins downloaded by "Update official cores" (files/room/cores/<sha256>.so), found by build id; the native
        // host loads one only if its SHA-256 is in the trusted list
        val extra = TrustList.downloadedTwins(this, dir)
        val rc = NativeHost.start(dir.absolutePath, sys.absolutePath, name, TrustList.ABI, TrustList.current(this),
            (paths + extra.map { it.second }).joinToString("\n"), (ids + extra.map { it.first }).joinToString("\n"),
            ownerIp, 4, if (RoomState.jit) 0 else 1, 0, NativeHost.KIND_LINKED, Sys.GBA.id, 0.0, false)   // 0 = adaptive shared delay (was fixed 2: field, a console
                                                          // with 33 ms RTT/jitter waited on 75% of the frames)
        if (rc != 0) { close(getString(R.string.err_server, rc)); return }
        serverUp = true
        RoomState.roomName = name; RoomState.roomSys = Sys.GBA; RoomState.maxPlayers = 4
        addLocalPlayer()
        RoomState.phase = RoomState.Phase.OPEN; RoomState.ssid = ssid; RoomState.ownerIp = ownerIp
        if (RoomState.message.isEmpty() || RoomState.localSlot >= 0 || !RoomPrefs.playLocal(this))
            RoomState.message = getString(R.string.status_open, name)
        getSystemService(NotificationManager::class.java).notify(NOTE_ID, notification(getString(R.string.status_open, name)))
        RoomState.changed()
        main.post(poll)
    }

    private fun readUri(u: android.net.Uri?): ByteArray? = try {
        if (u == null) null else contentResolver.openInputStream(u)?.use { it.readBytes() }
    } catch (_: Exception) { null }

    /** a reason in words (shown as is) */
    private class LocalError(msg: String) : Exception(msg)

    /** the game of "Play on this phone", read with its exact size (a 32 MiB game must not be copied around) */
    private fun readRom(u: android.net.Uri?): ByteArray {
        if (u == null) throw LocalError(getString(R.string.rom_none))
        try {
            contentResolver.openFileDescriptor(u, "r").use { pfd ->
                if (pfd == null) throw LocalError(getString(R.string.local_err_read, "no file descriptor"))
                val size = pfd.statSize
                if (size > TrustList.MAX_ROM) throw LocalError(getString(R.string.local_err_big, size / (1024 * 1024)))
                if (size in 0..0xBF) throw LocalError(getString(R.string.local_err_small, size))
                java.io.FileInputStream(pfd.fileDescriptor).use { inp ->
                    val buf = if (size > 0) ByteArray(size.toInt()) else ByteArray(0)
                    var n = 0
                    if (size > 0) {
                        while (n < buf.size) { val k = inp.read(buf, n, buf.size - n); if (k < 0) break; n += k }
                        if (n != buf.size) throw LocalError(getString(R.string.local_err_read, "$n / ${buf.size} bytes"))
                        return checkRom(buf)
                    }
                    val all = inp.readBytes()                     // size unknown (a provider that does not say)
                    if (all.size > TrustList.MAX_ROM) throw LocalError(getString(R.string.local_err_big, all.size / (1024 * 1024)))
                    if (all.size < 0xC0) throw LocalError(getString(R.string.local_err_small, all.size.toLong()))
                    return checkRom(all)
                }
            }
        } catch (e: LocalError) { throw e
        } catch (e: SecurityException) { throw LocalError(getString(R.string.local_err_perm, e.message ?: ""))
        } catch (e: java.io.FileNotFoundException) { throw LocalError(getString(R.string.local_err_perm, e.message ?: ""))
        } catch (e: OutOfMemoryError) { throw LocalError(getString(R.string.local_err_mem))
        } catch (e: Exception) { throw LocalError(getString(R.string.local_err_read, e.javaClass.simpleName + ": " + (e.message ?: ""))) }
    }

    private fun checkRom(b: ByteArray): ByteArray {
        if (b.size >= 4 && b[0] == 'P'.code.toByte() && b[1] == 'K'.code.toByte()) throw LocalError(getString(R.string.local_err_zip))
        return b
    }

    private fun localReason(rc: Int): String = when (rc) {
        -1 -> getString(R.string.local_rc_1)
        -2 -> getString(R.string.local_rc_2)
        -3 -> getString(R.string.local_rc_3)
        -4 -> getString(R.string.local_rc_4)
        -5 -> getString(R.string.local_rc_5)
        else -> getString(R.string.local_rc_x, rc)
    }

    /** "Play on this phone": the ROM (and optional save) chosen on the main screen becomes the local slot */
    private fun addLocalPlayer() {
        RoomState.localSlot = -1
        RoomState.message = ""
        if (!RoomPrefs.playLocal(this)) return
        val rom = try { readRom(RoomPrefs.romUri(this)) }
                  catch (e: LocalError) { RoomState.message = getString(R.string.err_local, e.message); return }
        // without a chosen save file the save lives in app storage, one file per game (SHA-256 of the ROM): the old
        // shared local.sav could hand one game's save to another (field: Four Swords never linked until it was cleared)
        val key = java.security.MessageDigest.getInstance("SHA-256").digest(rom).joinToString("") { "%02x".format(it) }.take(16)
        localSav = File(File(roomDir(this), "saves"), "$key.sav")
        // saves always live in one place: <PixelTether folder>/saves/<ROM>.srm, else the private copy (ROMs can come
        // from anywhere; a separately chosen save file is no longer used)
        val save = SaveFolder.read(this, RoomPrefs.romName(this))
            ?: localSav?.takeIf { it.isFile }?.readBytes()
        val rc = try { NativeHost.addLocal(rom, save, name.take(31)) } catch (e: Throwable) { Int.MIN_VALUE }
        if (rc >= 0) {
            RoomState.localSlot = rc            // Player 1 from the room's opening, under the phone's name
            RoomState.slots[rc].apply { this.name = this@RoomService.name; state = 3; progress = -1 }
            syncPlayers()
        } else RoomState.message = getString(R.string.err_local, localReason(rc))
    }

    /** battery save of the phone's game: back to the chosen save file, else app-private storage */
    private fun saveLocal() {
        if (RoomState.localSlot < 0) return
        val b = NativeHost.localSave() ?: return
        SaveFolder.write(this, RoomPrefs.romName(this), b)
        // always also the app-private copy (one per ROM): a backup if the chosen file or folder goes away
        val f = localSav ?: return
        try { f.parentFile?.mkdirs(); f.writeBytes(b) } catch (_: Exception) {}
    }

    override fun onRoomFailed(reason: Int, detail: String) {
        close(when (reason) {
            WifiDirectRoom.FAIL_NO_P2P -> getString(R.string.err_no_p2p)
            WifiDirectRoom.FAIL_WIFI_OFF -> getString(R.string.err_wifi_off)
            else -> getString(R.string.err_create, detail)
        })
    }

    /** The phone dropped its normal Wi-Fi when the room started: say so, the user chooses (MainActivity). */
    override fun onRoomNote(text: String) { RoomLog.add(this, text) }

    override fun onStationLost() {
        RoomState.stationLost = true
        RoomState.message = getString(R.string.err_concurrency)
        RoomState.changed()
    }

    private fun syncPlayers() {
        if (RoomState.localSlot >= 0) {             // the phone's player is Player 1; re-read after a start
            val ls = NativeHost.localSlot()
            if (ls >= 0) RoomState.localSlot = ls
        }
        val ps = NativeHost.players()
        val seen = BooleanArray(4)
        for (p in ps) {
            if (p.slot in 0..3) {
                seen[p.slot] = true
                RoomState.slots[p.slot].apply {
                    name = p.name; state = p.state; build = p.build
                    frame = p.frame; rttMs = p.rttMs; resyncs = p.resyncs
                    if (state != 2) { progress = -1; what = "" }
                }
            }
        }
        for (i in 0..3) if (!seen[i]) RoomState.slots[i] = RoomState.Slot()
        if (RoomState.roomSys.isGeneric) {
            val prevSys = RoomState.detectedSys
            val det = NativeHost.roomSys()
            RoomState.detectedSys = det
            if (det != prevSys && RoomState.phase == RoomState.Phase.OPEN) {
                val label = det.ifEmpty { getString(roomSys.nameRes) }
                val msg = getString(R.string.status_open_sys, name, label)
                RoomState.message = msg
                updateNote(msg)
            }
        }
    }

    private var tick = 0
    private val poll = object : Runnable {
        override fun run() {
            if (!serverUp) return
            while (true) {
                val s = NativeHost.nextEvent() ?: break
                handle(NativeHost.parseEvent(s))
            }
            if (++tick % 5 == 0) {
                syncPlayers()
                RoomState.changed()
                if (RoomState.localNativeGameId.isNotEmpty()) broadcastNativeSnapshot()
            }
            main.postDelayed(this, 100)
        }
    }

    private fun handle(e: NativeHost.Event) {
        if (e.ev != NativeHost.EV_PROGRESS && e.ev != NativeHost.EV_ROSTER && e.ev != NativeHost.EV_ASK)
            RoomLog.add(this, "ev ${e.ev} slot ${e.slot} v ${e.value}: ${e.text}")
        when (e.ev) {
            NativeHost.EV_ASK -> {
                val parts = e.text.split('|', limit = 2)
                val sid = parts[0]
                val who = parts.getOrElse(1) { "?" }.ifEmpty { "?" }
                if (sid.length == 16 && RoomState.asks.none { it.first == sid }) {
                    while (RoomState.asks.size >= 32) RoomState.asks.removeFirst()
                    RoomState.asks.addLast(sid to who)
                }
            }
            NativeHost.EV_ROSTER -> syncPlayers()
            NativeHost.EV_PROGRESS -> if (e.slot in 0..3) RoomState.slots[e.slot].apply { progress = e.value; what = e.text }
            NativeHost.EV_STARTED -> {
                RoomState.paused = false
                syncPlayers()
                RoomState.phase = RoomState.Phase.PLAYING
                RoomState.message = getString(R.string.status_playing, e.value)
            }
            NativeHost.EV_PAUSED -> {               // still PLAYING for the screens: the game waits, it did not end
                saveLocal()
                RoomState.paused = true
                syncPlayers()
                RoomState.message = getString(R.string.paused_waiting)
            }
            NativeHost.EV_ENDED -> if (e.value == -1) { close(null); return } else {
                RoomState.paused = false
                saveLocal()
                syncPlayers()
                RoomState.phase = RoomState.Phase.OPEN; RoomState.message = getString(R.string.status_ended)
                RoomState.slots.forEach { it.progress = -1 }
            }
            NativeHost.EV_NOTICE -> RoomState.message = e.text
            NativeHost.EV_ERROR, NativeHost.EV_REFUSED -> {        // the reason a console could not join / the game could not start
                RoomState.message = e.text; RoomState.lastIssue = e.text
            }
            NativeHost.EV_RESYNC -> if (e.slot in 0..3) RoomState.slots[e.slot].resyncs++
        }
        RoomState.changed()
        if (RoomState.localNativeGameId.isNotEmpty()) broadcastNativeSnapshot()
    }

    private fun slotStateLabel(s: Int) = when (s) {
        1 -> getString(R.string.st_joined); 2 -> getString(R.string.st_uploading); 3 -> getString(R.string.st_ready)
        4 -> getString(R.string.st_playing); 5 -> getString(R.string.st_gone); else -> "-"
    }

    /** Publishes a compact room snapshot to the isolated :nativegame process for its host overlay UI. */
    private fun broadcastNativeSnapshot() {
        val hostOpen = RoomState.isLocalLockstep && RoomState.phase == RoomState.Phase.OPEN
        val playing = RoomState.isLocalLockstep && RoomState.phase == RoomState.Phase.PLAYING
        val ready = if (hostOpen) RoomState.slots.take(RoomState.maxPlayers).count { it.state == 3 } else 0
        val ask = if (RoomState.isLocalLockstep) RoomState.asks.firstOrNull() else null
        val ps = if (serverUp) NativeHost.players() else emptyList()
        val summary = if (ps.isEmpty()) RoomState.message else ps.joinToString("\n\n") { p ->
            getString(R.string.stat_card, p.slot + 1, p.name, slotStateLabel(p.state), p.rttMs, p.delay, p.lead, p.resyncs, p.frame)
        }
        sendBroadcast(
            Intent(BROADCAST_ROOM_STATE)
                .setPackage(packageName)
                .putExtra(EXTRA_SNAP_HOST_OPEN, hostOpen)
                .putExtra(EXTRA_SNAP_PLAYING, playing)
                .putExtra(EXTRA_SNAP_READY, ready)
                .putExtra(EXTRA_SNAP_ISSUE, RoomState.lastIssue)
                .putExtra(EXTRA_SNAP_ASK_SID, ask?.first.orEmpty())
                .putExtra(EXTRA_SNAP_ASK_WHO, ask?.second.orEmpty())
                .putExtra(EXTRA_SNAP_SUMMARY, summary)
        )
    }

    private fun updateNote(text: String) {
        if (text == lastNote) return
        lastNote = text
        getSystemService(NotificationManager::class.java).notify(NOTE_ID, notification(text))
    }

    private fun pollConsoleOnce() {
        if (!netLinkUp) return
        val st = NetLink.parseStatus(NetLink.status())
        val peerLabel = st.peerName.ifEmpty { st.peerIp.ifEmpty { getString(R.string.console_peer_fallback) } }
        val msg = when (st.state) {
            "pairing" -> getString(R.string.console_status_pairing, peerLabel, st.code.ifEmpty { "----" })
            "connected" -> {
                val rtt = st.rttMs?.let { getString(R.string.console_rtt_ms, it) } ?: st.peerIp
                getString(R.string.console_status_connected, peerLabel, rtt)
            }
            "error" -> when (st.message) {
                "msg.pair_rejected" -> getString(R.string.console_status_rejected)
                "msg.pair_timeout" -> getString(R.string.console_status_timeout)
                "msg.peer_lost" -> getString(R.string.console_status_peer_lost, peerLabel)
                "msg.version_mismatch" -> getString(R.string.console_status_version)
                else -> getString(R.string.console_status_error, st.message)
            }
            else -> if (st.peerIp.isEmpty()) getString(R.string.console_status_waiting, name)
                    else getString(R.string.console_status_connecting, st.peerIp)
        }
        val changed = RoomState.linkState != st.state || RoomState.linkMessage != st.message ||
            RoomState.pairCode != st.code || RoomState.peerName != st.peerName ||
            RoomState.peerIp != st.peerIp || RoomState.localConfirmed != st.localConfirmed ||
            RoomState.peerConfirmed != st.peerConfirmed || RoomState.rttMs != st.rttMs ||
            RoomState.message != msg
        RoomState.linkState = st.state
        RoomState.linkMessage = st.message
        RoomState.pairCode = st.code
        RoomState.peerName = st.peerName
        RoomState.peerIp = st.peerIp
        RoomState.localConfirmed = st.localConfirmed
        RoomState.peerConfirmed = st.peerConfirmed
        RoomState.rttMs = st.rttMs
        RoomState.message = msg
        updateNote(msg)
        if (changed) RoomState.changed()
    }

    private val pollConsole = object : Runnable {
        override fun run() {
            if (!netLinkUp) return
            pollConsoleOnce()
            main.postDelayed(this, 200)
        }
    }

    private fun close(error: String?) {
        RoomLog.add(this, "room closed" + (error?.let { ": $it" } ?: ""))
        main.removeCallbacks(poll)
        main.removeCallbacks(pollConsole)
        if (netLinkUp) { netLinkUp = false; NetLink.close() }
        if (serverUp) { saveLocal(); serverUp = false; NativeHost.stop() }
        consoleMode = false
        room?.close(); room = null
        cleanup()
        try { wake?.release() } catch (_: Exception) {}
        try { wlock?.release() } catch (_: Exception) {}
        wake = null; wlock = null
        scanRx?.let { try { unregisterReceiver(it) } catch (_: Exception) {} }
        scanRx = null
        RoomState.reset()
        RoomState.phase = if (error != null) RoomState.Phase.FAILED else RoomState.Phase.CLOSED
        RoomState.message = error ?: getString(R.string.status_closed)
        RoomState.changed()
        broadcastNativeSnapshot()
        running = false
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    /** slot copies and partial uploads always go; games go too unless "keep for next time" (then <= 32 MiB) */
    private fun cleanup() {
        val dir = roomDir(this)
        File(dir, "slots").deleteRecursively()
        File(dir, "states").deleteRecursively()
        dir.walk().filter { it.isFile && it.name.contains(".part") }.forEach { it.delete() }
        val content = File(dir, "content")
        if (!keep(this)) { content.deleteRecursively(); return }
        val files = content.listFiles()?.sortedByDescending { it.lastModified() } ?: return
        var total = 0L
        for (f in files) { total += f.length(); if (total > KEEP_MAX) f.delete() }
    }

    override fun onTrimMemory(level: Int) {
        RoomLog.add(this, "system trim memory level $level")
        super.onTrimMemory(level)
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        RoomLog.add(this, "app task removed (swiped away)")
        super.onTaskRemoved(rootIntent)
    }

    override fun onDestroy() {
        RoomLog.add(this, "room service destroyed")
        if (serverUp || netLinkUp || room != null) close(null)
        running = false
        super.onDestroy()
    }
}
