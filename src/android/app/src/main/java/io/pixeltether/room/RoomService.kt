package io.pixeltether.room

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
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
        const val ACTION_OPEN = "open"; const val ACTION_CLOSE = "close"
        const val ACTION_START = "start"; const val ACTION_END = "end"; const val ACTION_ANSWER = "answer"
        const val EXTRA_NAME = "name"; const val EXTRA_PEER = "peer"; const val EXTRA_OK = "ok"
        const val KEEP_MAX = 32L * 1024 * 1024
        private const val CH = "room"; private const val NOTE_ID = 1
        @Volatile var running = false
            private set

        fun send(ctx: Context, action: String, fill: (Intent) -> Unit = {}) {
            val i = Intent(ctx, RoomService::class.java).setAction(action).also(fill)
            if (action == ACTION_OPEN) ctx.startForegroundService(i) else ctx.startService(i)
        }

        fun roomDir(ctx: Context) = File(ctx.filesDir, "room")
        fun keep(ctx: Context) = ctx.getSharedPreferences("room", MODE_PRIVATE).getBoolean("keep", false)
        fun setKeep(ctx: Context, v: Boolean) = ctx.getSharedPreferences("room", MODE_PRIVATE).edit()
            .putBoolean("keep", v).apply()
    }

    private val main = Handler(Looper.getMainLooper())
    private var room: WifiDirectRoom? = null
    private var serverUp = false
    private var wake: PowerManager.WakeLock? = null
    private var wlock: WifiManager.WifiLock? = null
    private var name = ""

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        running = true
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_OPEN -> open(intent.getStringExtra(EXTRA_NAME) ?: Build.MODEL)
            ACTION_CLOSE -> close(null)
            ACTION_START -> if (serverUp) NativeHost.startGame()
            ACTION_END -> if (serverUp) NativeHost.endGame()
            ACTION_ANSWER -> if (serverUp) {
                val peer = intent.getIntExtra(EXTRA_PEER, -1)
                NativeHost.answer(peer, intent.getBooleanExtra(EXTRA_OK, false))
                RoomState.asks.removeAll { it.first == peer }; RoomState.changed()
            }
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

    private fun open(n: String) {
        if (RoomState.phase == RoomState.Phase.OPENING || RoomState.phase == RoomState.Phase.OPEN) return
        running = true
        name = n
        val note = notification(getString(R.string.note_opening))
        if (Build.VERSION.SDK_INT >= 34) startForeground(NOTE_ID, note, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
        else startForeground(NOTE_ID, note)
        // locks for the room's whole life: the CPU stays awake (screen off) and, by quality, the Wi-Fi radio too
        wake = (getSystemService(POWER_SERVICE) as PowerManager).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK,
            "PixelTether:room").apply { setReferenceCounted(false); acquire(6 * 3600_000L) }
        val mode = when (RoomPrefs.quality(this)) {
            RoomPrefs.Q_TURBO -> WifiManager.WIFI_MODE_FULL_LOW_LATENCY
            RoomPrefs.Q_OPTIMIZED -> @Suppress("DEPRECATION") WifiManager.WIFI_MODE_FULL_HIGH_PERF
            else -> 0
        }
        wlock = if (mode == 0) null else (applicationContext.getSystemService(WIFI_SERVICE) as WifiManager)
            .createWifiLock(mode, "PixelTether:room").apply { setReferenceCounted(false); acquire() }
        RoomState.reset(); RoomState.phase = RoomState.Phase.OPENING
        RoomState.message = getString(R.string.status_opening); RoomState.changed()
        room = WifiDirectRoom(this, this, RoomPrefs.band5(this)).also { it.open(n) }
    }

    override fun onRoomUp(ssid: String, ownerIp: String) {
        val dir = roomDir(this).apply { mkdirs() }
        val sys = File(filesDir, "system").apply { mkdirs() }
        RoomState.jit = NativeHost.jitProbe()
        // one twin per bundled official build: libgpsp_pt_<12 hex of the build id>.so
        val ids = TrustList.bundledBuildIds(this)
        val corePaths = ids.joinToString("\n") {
            File(applicationInfo.nativeLibraryDir, "libgpsp_pt_${it.substringAfterLast(':')}.so").absolutePath }
        val rc = NativeHost.start(dir.absolutePath, sys.absolutePath, name, TrustList.ABI, TrustList.current(this),
            corePaths, ids.joinToString("\n"), ownerIp, 4, if (RoomState.jit) 0 else 1, 2)
        if (rc != 0) { close(getString(R.string.err_server, rc)); return }
        serverUp = true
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

    /** "Play on this phone": the ROM (and optional save) chosen on the main screen becomes the local slot */
    private fun addLocalPlayer() {
        RoomState.localSlot = -1
        RoomState.message = ""
        if (!RoomPrefs.playLocal(this)) return
        val rom = readUri(RoomPrefs.romUri(this))
        if (rom == null || rom.isEmpty()) { RoomState.message = getString(R.string.err_local_rom); return }
        val save = readUri(RoomPrefs.saveUri(this))?.takeIf { it.isNotEmpty() }
            ?: File(roomDir(this), "local.sav").takeIf { it.isFile }?.readBytes()
        val rc = NativeHost.addLocal(rom, save, name.take(31))
        if (rc >= 0) RoomState.localSlot = rc else RoomState.message = getString(R.string.err_local, rc)
    }

    /** battery save of the phone's game: back to the chosen save file, else app-private storage */
    private fun saveLocal() {
        if (RoomState.localSlot < 0) return
        val b = NativeHost.localSave() ?: return
        val u = RoomPrefs.saveUri(this)
        try {
            if (u != null) { contentResolver.openOutputStream(u, "wt")?.use { it.write(b) }; return }
        } catch (_: Exception) {}
        try { File(roomDir(this).apply { mkdirs() }, "local.sav").writeBytes(b) } catch (_: Exception) {}
    }

    override fun onRoomFailed(reason: Int, detail: String) {
        close(when (reason) {
            WifiDirectRoom.FAIL_NO_P2P -> getString(R.string.err_no_p2p)
            WifiDirectRoom.FAIL_WIFI_OFF -> getString(R.string.err_wifi_off)
            else -> getString(R.string.err_create, detail)
        })
    }

    /** The phone dropped its normal Wi-Fi when the room started: say so, the user chooses (MainActivity). */
    override fun onStationLost() {
        RoomState.stationLost = true
        RoomState.message = getString(R.string.err_concurrency)
        RoomState.changed()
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
                NativeHost.players().forEach { p ->
                    if (p.slot in 0..3) RoomState.slots[p.slot].apply {
                        name = p.name; state = p.state; frame = p.frame; rttMs = p.rttMs; resyncs = p.resyncs
                    }
                }
                RoomState.changed()
            }
            main.postDelayed(this, 100)
        }
    }

    private fun handle(e: NativeHost.Event) {
        when (e.ev) {
            NativeHost.EV_ASK -> RoomState.asks.addLast(e.slot to e.text)
            NativeHost.EV_PROGRESS -> if (e.slot in 0..3) RoomState.slots[e.slot].apply { progress = e.value; what = e.text }
            NativeHost.EV_STARTED -> { RoomState.phase = RoomState.Phase.PLAYING; RoomState.message = getString(R.string.status_playing, e.value) }
            NativeHost.EV_ENDED -> if (e.value == -1) { close(null); return } else {
                saveLocal()
                RoomState.phase = RoomState.Phase.OPEN; RoomState.message = getString(R.string.status_ended)
                RoomState.slots.forEach { it.progress = -1 }
            }
            NativeHost.EV_NOTICE, NativeHost.EV_ERROR -> RoomState.message = e.text
            NativeHost.EV_RESYNC -> if (e.slot in 0..3) RoomState.slots[e.slot].resyncs++
        }
        RoomState.changed()
    }

    private fun close(error: String?) {
        if (serverUp) { saveLocal(); serverUp = false; NativeHost.stop() }
        room?.close(); room = null
        cleanup()
        try { wake?.release() } catch (_: Exception) {}
        try { wlock?.release() } catch (_: Exception) {}
        wake = null; wlock = null
        RoomState.reset()
        RoomState.phase = if (error != null) RoomState.Phase.FAILED else RoomState.Phase.CLOSED
        RoomState.message = error ?: getString(R.string.status_closed)
        RoomState.changed()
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

    override fun onDestroy() {
        if (serverUp || room != null) close(null)
        running = false
        super.onDestroy()
    }
}
