package io.pixeltether.room

import android.app.Dialog
import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import android.graphics.Typeface
import android.hardware.input.InputManager
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.Process
import android.view.Gravity
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.google.android.material.button.MaterialButton
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import org.json.JSONArray
import java.util.Locale

/**
 * Offline game screen of the generic frontend: GLES 2 video (when-dirty), audio-paced emulation thread,
 * low-latency AudioTrack with DRC, lock-free touch/gamepad input, and the in-game menu (core options,
 * controls, FPS/latency overlay, save/load state, exit). The menu never pauses the emulation.
 * Battery RAM is saved to the app storage when the app goes to the background and when the game is closed.
 */
class EmuActivity : AppCompatActivity(), InputManager.InputDeviceListener {
    companion object {
        const val EXTRA_SYS = "sys"; const val EXTRA_ROM = "rom"; const val EXTRA_KEY = "key"; const val EXTRA_NAME = "name"
        fun saveDir(c: Context, s: Sys) = java.io.File(c.filesDir, "play/${s.id}/save")
        fun systemDir(c: Context) = java.io.File(c.filesDir, "play/system")
    }

    private lateinit var root: FrameLayout
    private lateinit var surface: EmuSurfaceView
    private lateinit var pad: EmuPadView
    private lateinit var menuBtn: MaterialButton
    private lateinit var linkBtn: MaterialButton
    private lateinit var roomStartBtn: MaterialButton
    private lateinit var osdText: TextView
    private lateinit var perfOverlay: TextView
    private var padEditor: PadEditorController? = null
    private val main = Handler(Looper.getMainLooper())
    private var sys = Sys.GBA
    private var open = false
    private var surfaceResumed = false
    private var folderName: String? = null
    private fun sramFile() = java.io.File(saveDir(this, sys), (intent.getStringExtra(EXTRA_KEY) ?: "game") + ".srm")
    /** after the core wrote its SRAM: a copy into <PixelTether folder>/saves (the private file stays) */
    private fun copySramToFolder() {
        val n = folderName ?: return
        val f = sramFile()
        if (f.isFile && f.length() > 0) try { SaveFolder.write(this, n, f.readBytes()) } catch (_: Exception) {}
    }
    private var perfOverlayOn = false
    private var touchMask = 0
    private var linkPulseMask = 0
    private var r2PadMask = 0
    private var sentMask = -1
    private var comboLatched = false
    private lateinit var padInput: PadInput
    private var emuThread: Thread? = null
    private var audio: AudioPump? = null
    private var menuDialog: Dialog? = null
    private var askDialog: Dialog? = null
    private var askSid: String? = null
    private var statusDialog: Dialog? = null
    private var statusText: TextView? = null
    private var lastRoomIssue = ""
    private val roomListener = { updateRoomUi() }
    private val hideOsd = Runnable { osdText.visibility = View.GONE }
    private val releaseLink = Runnable { linkPulseMask = 0; sendInput() }
    private fun canLink() = RoomState.isConsoleLinked || RoomJoin.isJoined || RoomState.isLocalLockstep
    private val pollOsd = object : Runnable {
        override fun run() {
            if (!open) return
            while (true) {
                val m = Frontend.nextMessage() ?: break
                showOsd(m)
            }
            updateRoomUi()
            // drawing for about five seconds: the phone's Vulkan can be trusted
            if (gfxTrial && ++gfxPolls >= 20 && Frontend.measuredFps() > 1.0) gfxWorks()
            if (perfOverlayOn) {
                val mf = Frontend.measuredFps().let { if (it > 0.1) it else Frontend.fps() }
                val a = audio
                val latMs = Frontend.audioQueuedMs() + (a?.devLatencyMs ?: 0.0)
                val u = a?.underrunCount ?: 0
                perfOverlay.text = getString(R.string.perf_overlay, mf, latMs, u)
                perfOverlay.visibility = View.VISIBLE
            }
            main.postDelayed(this, 250)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        setContentView(R.layout.activity_emu)
        sys = Sys.of(intent.getStringExtra(EXTRA_SYS)) ?: run { finish(); return }
        val rom = intent.getStringExtra(EXTRA_ROM) ?: run { finish(); return }
        padInput = PadInput(this)
        padInput.triggers = sys.linkOnR3
        padInput.sticks = sys.hasStick
        root = findViewById(R.id.root)
        surface = findViewById(R.id.surface); pad = findViewById(R.id.pad); menuBtn = findViewById(R.id.menuBtn)
        linkBtn = findViewById(R.id.linkBtn); roomStartBtn = findViewById(R.id.roomStartBtn)
        osdText = findViewById(R.id.osdText); perfOverlay = findViewById(R.id.perfOverlay)
        pad.sys = sys
        surface.smooth = sys.hasGfxApi
        padEditor = PadEditorController(
            activity = this,
            root = root,
            pad = pad,
            allowSystemSwitch = false,
            onClosed = {
                menuBtn.visibility = View.VISIBLE
                updateRoomUi()
                applyInputMode()
                menuBtn.requestFocus()
            },
        )
        menuBtn.setOnClickListener { openMenu() }
        placeMenu(resources.configuration)
        linkBtn.setOnClickListener { triggerLink() }
        roomStartBtn.setOnClickListener { RoomService.send(this, RoomService.ACTION_START) }
        updateRoomUi()
        pad.onMask = { m -> touchMask = m; sendInput() }
        pad.onStick = { x, y -> touchX = x; touchY = y; sendInput() }
        perfOverlayOn = RoomPrefs.perfOverlay(this)
        perfOverlay.visibility = if (perfOverlayOn) View.VISIBLE else View.GONE
        Focus.watch(window.decorView)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowInsetsControllerCompat(window, window.decorView).apply {
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            hide(WindowInsetsCompat.Type.systemBars())
        }
        val core = Cores.resolve(this, sys)
        if (core == null) { Toast.makeText(this, R.string.play_core_missing, Toast.LENGTH_LONG).show(); finish(); return }
        saveDir(this, sys).mkdirs(); systemDir(this).mkdirs()
        // the PixelTether folder's save, when there is one, is the one to play: copied over the private copy
        folderName = intent.getStringExtra(EXTRA_NAME)
        folderName?.let { n -> SaveFolder.read(this, n)?.let { b ->
            try { sramFile().writeBytes(b) } catch (_: Exception) {} } }
        // the recompiler needs writable + executable memory: without it the GBA core runs its interpreter
        val jitOk = if (sys == Sys.GBA || sys.hasGfxApi) NativeHost.jitProbe() else true
        val opts = when {
            sys == Sys.GBA && !jitOk -> "gpsp_drc=disabled\n"
            sys == Sys.PSX && !jitOk -> "swanstation_CPU_ExecutionMode=CachedInterpreter\n"      // the interpreter: only links with another interpreter
            sys == Sys.N64 && !jitOk -> "parallel-n64-cpucore=cached_interpreter\n"
            else -> ""
        }
        gfxTrial = sys.hasGfxApi && GfxApi.vulkan(this, sys)
        if (gfxTrial) GfxApi.trying(this)
        val lang = if (Locale.getDefault().language == "es") 3 else 0
        val err = Frontend.open(core, rom, systemDir(this).absolutePath, saveDir(this, sys).absolutePath,
            intent.getStringExtra(EXTRA_KEY) ?: "game", lang, opts)
        if (err != null) gfxWorks()
        if (err != null) { Toast.makeText(this, getString(R.string.play_open_failed, err), Toast.LENGTH_LONG).show(); finish(); return }
        open = true
        if (sys.hasGfxApi && GfxApi.takeFailedNotice(this)) showOsd(getString(R.string.gfx_failed_notice), 6000)
        if (sys == Sys.GBA && !jitOk && !RoomPrefs.drcWarned(this)) {
            RoomPrefs.setDrcWarned(this)
            showOsd(getString(R.string.drc_unavailable_notice), 5000)
        }
        menuBtn.requestFocus()
    }

    /** a Vulkan game is starting: if the app ends before [gfxWorks], the next one uses OpenGL (GfxApi) */
    private var gfxTrial = false
    private var gfxPolls = 0
    private fun gfxWorks() { if (gfxTrial) { gfxTrial = false; GfxApi.works(this) } }

    private fun setSustainedPerformance(on: Boolean) {
        val pm = getSystemService(PowerManager::class.java)
        if (pm != null && pm.isSustainedPerformanceModeSupported) {
            try { window.setSustainedPerformanceMode(on) } catch (_: Exception) {}
        }
    }

    private fun usePad(): Boolean = when (RoomPrefs.input(this)) {
        RoomPrefs.IN_ONSCREEN -> false
        RoomPrefs.IN_PAD -> true
        else -> GamepadMap.hasGamepad()
    }

    private fun applyInputMode() {
        val showOnscreen = padEditor?.isOpen == true || !usePad()
        pad.visibility = if (showOnscreen) View.VISIBLE else View.GONE
        surface.bottomReserve = if (showOnscreen) 0.42f else 0f
        surface.redraw()
    }

    private fun openPadEditor() {
        if (padEditor?.isOpen == true || isFinishing || !open) return
        padInput.clear(); pad.release(); touchMask = 0; r2PadMask = 0; sendInput()
        menuBtn.visibility = View.GONE
        linkBtn.visibility = View.GONE
        roomStartBtn.visibility = View.GONE
        pad.visibility = View.VISIBLE
        surface.bottomReserve = 0.42f
        surface.redraw()
        padEditor?.open()
    }

    private fun togglePerfOverlay() {
        perfOverlayOn = !perfOverlayOn
        RoomPrefs.setPerfOverlay(this, perfOverlayOn)
        perfOverlay.visibility = if (perfOverlayOn) View.VISIBLE else View.GONE
    }

    override fun onResume() {
        super.onResume()
        if (!open) return
        setSustainedPerformance(true)
        if (!surfaceResumed) { surface.onResume(); surfaceResumed = true }
        getSystemService(InputManager::class.java).registerInputDeviceListener(this, main)
        padInput.reload(); padInput.clear()
        pad.reloadLayout()
        applyInputMode()

        val am = getSystemService(Context.AUDIO_SERVICE) as? AudioManager
        val nativeRate = am?.getProperty(AudioManager.PROPERTY_OUTPUT_SAMPLE_RATE)?.toIntOrNull()
            ?.takeIf { it in 8000..192000 } ?: 48000
        val burstFrames = am?.getProperty(AudioManager.PROPERTY_OUTPUT_FRAMES_PER_BUFFER)?.toIntOrNull()
            ?.takeIf { it in 32..2048 } ?: 256
        Frontend.setAudioOutputRate(nativeRate)

        Frontend.setFrameListener { surface.onNativeFrame() }
        Frontend.prepareStart()
        emuThread = Thread({
            Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_DISPLAY)
            Frontend.runLoop()
        }, "pt-emu").also { it.start() }
        audio = AudioPump(nativeRate, burstFrames).also { it.start() }
        lastRoomIssue = RoomState.lastIssue
        RoomState.listen(roomListener)
        updateRoomUi()
        main.post(pollOsd)
    }

    private fun stopRunning() {
        main.removeCallbacks(pollOsd)
        main.removeCallbacks(releaseLink)
        main.removeCallbacks(hideOsd)
        Frontend.setFrameListener(null)
        audio?.finish(); audio = null
        Frontend.stop()
        try { emuThread?.join(2000) } catch (_: InterruptedException) {}
        emuThread = null
        if (surfaceResumed) { surface.onPause(); surfaceResumed = false }
        setSustainedPerformance(false)
    }

    override fun onPause() {
        if (open) {
            RoomState.unlisten(roomListener)
            getSystemService(InputManager::class.java).unregisterInputDeviceListener(this)
            padInput.clear(); pad.release(); touchMask = 0; linkPulseMask = 0; r2PadMask = 0; sendInput()
            stopRunning()
            gfxWorks()
            Frontend.saveSram()                                  // the app may be killed while in the background
            copySramToFolder()
            menuDialog?.dismiss()
            askDialog?.dismiss(); askDialog = null; askSid = null
            statusDialog?.dismiss(); statusDialog = null; statusText = null
            padEditor?.dismissDialogs()
        } else if (surfaceResumed) {
            surface.onPause(); surfaceResumed = false
            setSustainedPerformance(false)
        }
        super.onPause()
    }

    override fun onDestroy() {
        menuDialog?.dismiss()
        askDialog?.dismiss(); statusDialog?.dismiss()
        padEditor?.close(silent = true)
        if (open) { open = false; stopRunning(); Frontend.close(); copySramToFolder() }   // close() saves the SRAM
        super.onDestroy()
    }

    override fun onInputDeviceAdded(id: Int) = applyInputMode()
    override fun onInputDeviceRemoved(id: Int) { padInput.clear(); sendInput(); applyInputMode() }
    override fun onInputDeviceChanged(id: Int) = applyInputMode()

    private fun showOsd(msg: String, durationMs: Long = 3500L) {
        osdText.text = msg
        osdText.visibility = View.VISIBLE
        main.removeCallbacks(hideOsd)
        main.postDelayed(hideOsd, durationMs)
    }

    /** libretro pad bit that toggles link mode: R2 (13), but L2 / R2 are game buttons on PS1 and N64, so R3 (15) there */
    private val linkBit get() = if (sys.linkOnR3) GamepadMap.R3 else GamepadMap.R2
    private val linkKey get() = if (sys.linkOnR3) KeyEvent.KEYCODE_BUTTON_THUMBR else KeyEvent.KEYCODE_BUTTON_R2

    /** Pulses libretro JOYPAD_R2 (bit 13; R3 on PS1) so gpSP / Gambatte / ptlock toggle link mode just like on a console. */
    private fun triggerLink() {
        if (!open) return
        main.removeCallbacks(releaseLink)
        linkPulseMask = 1 shl linkBit
        sendInput()
        // R2 held ~1.1 s: starts a link (the press edge) and also leaves a running one (gpSP >= 2.3.3 and
        // Gambatte >= 1.3.5 only end a link after R2 is held 60 frames; a 250 ms tap could no longer leave)
        main.postDelayed(releaseLink, 1100)
    }

    // ---- input (lock-free atomic shared pad sampled immediately before each retro_run)

    private var touchX = 0f
    private var touchY = 0f
    private var sentSticks = 0L

    private fun sendInput() {
        if (!open) return
        val m = touchMask or (if (sys == Sys.N64) N64Pad.fromGamepad(padInput.mask) else padInput.mask) or linkPulseMask or r2PadMask
        if (sys.hasStick) {
            val touched = touchX != 0f || touchY != 0f
            val st = N64Pad.sticks(m, if (touched) touchX else padInput.leftX, if (touched) touchY else padInput.leftY, padInput.rightX, padInput.rightY)
            if (st != sentSticks) { sentSticks = st; Frontend.setSticks(st) }
        }
        val b = m and 0xFFFF
        if (b != sentMask) { sentMask = b; Frontend.setInput(b) }
    }

    private fun isPad(e: KeyEvent) = GamepadMap.isPadSource(e.source) ||
        ((e.source and InputDevice.SOURCE_DPAD) == InputDevice.SOURCE_DPAD && e.device?.isVirtual == false)

    override fun dispatchKeyEvent(e: KeyEvent): Boolean {
        if (padEditor?.isOpen == true) {
            if (padEditor?.handleKeyEvent(e) == true) return true
            return super.dispatchKeyEvent(e)
        }
        if (e.keyCode == KeyEvent.KEYCODE_BACK) {
            if (e.action == KeyEvent.ACTION_UP) openMenu()
            return true
        }
        if (menuDialog?.isShowing == true || askDialog?.isShowing == true || statusDialog?.isShowing == true)
            return super.dispatchKeyEvent(e)
        if (isPad(e)) {
            if (e.keyCode == KeyEvent.KEYCODE_BUTTON_MODE) {
                if (e.action == KeyEvent.ACTION_DOWN && e.repeatCount == 0) openMenu()
                return true
            }
            // While linked or hosting a local lockstep room, physical gamepad R2 (R3 on PS1) triggers the core's link toggle
            if (open && canLink() && e.keyCode == linkKey) {
                if (e.action == KeyEvent.ACTION_DOWN) r2PadMask = 1 shl linkBit
                else if (e.action == KeyEvent.ACTION_UP) r2PadMask = 0
                sendInput()
                return true
            }
            // Start is a game button here: Select + Start (or the Mode / Home button of the pad) opens the menu
            if (open && usePad() && padInput.onKey(e)) {
                if (padInput.comboMenu()) { if (!comboLatched) { comboLatched = true; openMenu(); return true } }
                else comboLatched = false
                sendInput(); return true
            }
        }
        return super.dispatchKeyEvent(e)
    }

    override fun dispatchGenericMotionEvent(e: MotionEvent): Boolean {
        if (padEditor?.isOpen == true) return super.dispatchGenericMotionEvent(e)
        if (open && usePad() && (e.source and InputDevice.SOURCE_JOYSTICK) == InputDevice.SOURCE_JOYSTICK &&
            e.action == MotionEvent.ACTION_MOVE && menuDialog?.isShowing != true &&
            askDialog?.isShowing != true && statusDialog?.isShowing != true) {
            padInput.onMotion(e); sendInput(); return true
        }
        return super.dispatchGenericMotionEvent(e)
    }

    // ---- room host overlay (when this phone hosts its own lockstep room and plays in EmuActivity)

    private fun updateRoomUi() {
        val editing = padEditor?.isOpen == true
        linkBtn.visibility = if (canLink() && !editing) View.VISIBLE else View.GONE
        val hostOpen = RoomState.isLocalLockstep && RoomState.phase == RoomState.Phase.OPEN
        val ready = if (hostOpen) RoomState.slots.take(RoomState.maxPlayers).count { it.state == 3 } else 0
        roomStartBtn.visibility = if (hostOpen && ready >= 1 && !editing) View.VISIBLE else View.GONE
        if (hostOpen && ready >= 1) roomStartBtn.text = getString(R.string.emu_room_start, ready)
        if (RoomState.isLocalLockstep && RoomState.lastIssue.isNotEmpty() && RoomState.lastIssue != lastRoomIssue) {
            lastRoomIssue = RoomState.lastIssue
            showOsd(lastRoomIssue, 5000)
        }
        statusText?.let { it.text = statusSummary(NativeHost.players()) }
        renderAsk()
    }

    private fun renderAsk() {
        val head = if (RoomState.isLocalLockstep && padEditor?.isOpen != true) RoomState.asks.firstOrNull() else null
        if (askDialog != null && (head == null || head.first != askSid)) {
            askDialog?.dismiss(); askDialog = null; askSid = null
        }
        if (head == null || askDialog != null || isFinishing || isDestroyed) return
        val (sid, who) = head
        askSid = sid
        askDialog = MaterialAlertDialogBuilder(this).setTitle(R.string.ask_title)
            .setMessage(getString(R.string.ask_text, who)).setCancelable(false)
            .setPositiveButton(R.string.accept) { _, _ -> answerAsk(sid, true) }
            .setNegativeButton(R.string.reject) { _, _ -> answerAsk(sid, false) }.showPad()
    }

    private fun answerAsk(sid: String, ok: Boolean) {
        askDialog = null; askSid = null
        RoomService.send(this, RoomService.ACTION_ANSWER) {
            it.putExtra(RoomService.EXTRA_SID, sid); it.putExtra(RoomService.EXTRA_OK, ok)
        }
    }

    private fun stateName(s: Int) = when (s) {
        1 -> getString(R.string.st_joined); 2 -> getString(R.string.st_uploading); 3 -> getString(R.string.st_ready)
        4 -> getString(R.string.st_playing); 5 -> getString(R.string.st_gone); else -> "-"
    }

    private fun statusSummary(ps: List<NativeHost.Player>) =
        if (ps.isEmpty()) RoomState.message else ps.joinToString("\n\n") { p ->
            getString(R.string.stat_card, p.slot + 1, p.name, stateName(p.state), p.rttMs, p.delay, p.lead, p.resyncs, p.frame)
        }

    private fun connStatus() {
        val t = TextView(this).apply {
            typeface = Typeface.MONOSPACE; textSize = 13f
            val p = (20 * resources.displayMetrics.density).toInt(); setPadding(p, p / 2, p, p / 2)
            text = statusSummary(NativeHost.players())
        }
        statusText = t
        statusDialog = MaterialAlertDialogBuilder(this).setTitle(R.string.conn_status)
            .setView(ScrollView(this).apply { addView(t) })
            .setPositiveButton(android.R.string.ok, null)
            .setOnDismissListener { statusText = null; statusDialog = null }.showPad()
    }

    private fun confirmEndRoomGame() {
        MaterialAlertDialogBuilder(this).setMessage(R.string.end_confirm)
            .setPositiveButton(R.string.menu_end) { _, _ -> RoomService.send(this, RoomService.ACTION_END) }
            .setNegativeButton(android.R.string.cancel, null).showPad()
    }

    // ---- menu (does not pause the emulation)

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        placeMenu(newConfig)
    }

    /** PS1 and N64 on a phone held sideways: R2 / R is in the corner, so the menu goes to the middle */
    private fun placeMenu(c: Configuration) {
        if (!sys.hasGfxApi) return
        val side = if (c.orientation == Configuration.ORIENTATION_LANDSCAPE) Gravity.CENTER_HORIZONTAL else Gravity.END
        menuBtn.layoutParams = (menuBtn.layoutParams as FrameLayout.LayoutParams).apply { gravity = Gravity.TOP or side }
    }

    private fun openMenu() {
        if (menuDialog?.isShowing == true || padEditor?.isOpen == true || isFinishing || !open) return
        padInput.clear(); pad.release(); touchMask = 0; sendInput()
        val items = ArrayList<GridItem>()
        if (canLink()) items += GridItem(R.drawable.ic_tile_multi, getString(R.string.menu_link_toggle)) { triggerLink() }
        if (RoomState.isLocalLockstep) {
            if (RoomState.phase == RoomState.Phase.OPEN && RoomState.slots.take(RoomState.maxPlayers).any { it.state == 3 })
                items += GridItem(R.drawable.ic_tile_play, getString(R.string.start)) { RoomService.send(this, RoomService.ACTION_START) }
            if (RoomState.phase == RoomState.Phase.PLAYING)
                items += GridItem(R.drawable.ic_tile_exit, getString(R.string.menu_end)) { confirmEndRoomGame() }
            items += GridItem(R.drawable.ic_tile_search, getString(R.string.conn_status)) { connStatus() }
        }
        items += GridItem(R.drawable.ic_tile_cores, getString(R.string.menu_core)) { coreOptions() }
        items += GridItem(R.drawable.ic_tile_gamepad, getString(R.string.menu_controls)) {
            startActivity(Intent(this, SettingsActivity::class.java).putExtra(PadEditorActivity.EXTRA_SYS, sys.id))
        }
        items += GridItem(R.drawable.ic_tile_touch, getString(R.string.edit_onscreen_controls)) { openPadEditor() }
        items += GridItem(R.drawable.ic_tile_perf, getString(if (perfOverlayOn) R.string.menu_perf_hide else R.string.menu_perf_show)) { togglePerfOverlay() }
        items += GridItem(R.drawable.ic_tile_save, getString(R.string.menu_save_state)) { slots(true) }
        items += GridItem(R.drawable.ic_tile_load, getString(R.string.menu_load_state)) { slots(false) }
        items += GridItem(R.drawable.ic_tile_exit, getString(R.string.menu_exit_game)) { exitGame() }
        items += GridItem(R.drawable.ic_tile_play, getString(R.string.menu_resume)) {}
        menuDialog = MaterialAlertDialogBuilder(this).setTitle(R.string.menu).showGrid(items)
    }

    /** saves the battery RAM, closes the core and goes back to the main screen */
    private fun exitGame() {
        if (open) {
            open = false
            stopRunning()
            Frontend.close()
            copySramToFolder()
        }
        startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP))
        finish()
    }

    private fun slots(save: Boolean) {
        val names = Array(3) { i ->
            getString(if (save) R.string.state_slot_save else R.string.state_slot_load, i + 1,
                getString(if (Frontend.hasState(i + 1)) R.string.state_used else R.string.state_empty))
        }
        menuDialog = MaterialAlertDialogBuilder(this).setTitle(if (save) R.string.menu_save_state else R.string.menu_load_state)
            .setItems(names) { _, i ->
                val ok = if (save) Frontend.saveState(i + 1) else Frontend.loadState(i + 1)
                Toast.makeText(this, if (ok) (if (save) R.string.state_saved else R.string.state_loaded) else
                    (if (save) R.string.state_save_failed else R.string.state_load_failed), Toast.LENGTH_SHORT).show()
            }.showPad()
    }

    private fun coreOptions() {
        val arr = try { JSONArray(Frontend.options()) } catch (_: Exception) { JSONArray() }
        if (arr.length() == 0) { Toast.makeText(this, R.string.core_none, Toast.LENGTH_SHORT).show(); return }
        val box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        var dlg: Dialog? = null
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val vals = o.getJSONArray("values")
            val values = Array(vals.length()) { vals.getString(it) }
            if (values.isEmpty()) continue
            val key = o.getString("key"); val cur = o.getString("cur")
            val b = MaterialButton(this, null, com.google.android.material.R.attr.materialButtonOutlinedStyle).apply {
                text = o.getString("desc") + ": " + cur
                isAllCaps = false
                layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                setOnClickListener {
                    MaterialAlertDialogBuilder(this@EmuActivity).setTitle(o.getString("desc"))
                        .setSingleChoiceItems(values, values.indexOf(cur)) { d, which ->
                            if (!Frontend.setOption(key, values[which]))
                                Toast.makeText(this@EmuActivity, R.string.core_set_failed, Toast.LENGTH_SHORT).show()
                            d.dismiss(); dlg?.dismiss(); coreOptions()
                        }.showPad()
                }
            }
            box.addView(b)
        }
        dlg = MaterialAlertDialogBuilder(this).setTitle(R.string.menu_core).setView(ScrollView(this).apply { addView(box) })
            .setPositiveButton(android.R.string.ok, null).showPad()
        menuDialog = dlg
    }

    /**
     * Low-latency audio thread (URGENT_AUDIO): drains pt_frontend's short resampled ring into a FastMixer
     * PERFORMANCE_MODE_LOW_LATENCY AudioTrack (buffer = max(minBuf, 2 x burst)), driving audio-paced
     * emulation and reporting queued/buffer frames + underruns for DRC.
     */
    private class AudioPump(
        private val preferredRate: Int,
        private val burstFrames: Int
    ) : Thread("pt-emu-audio") {
        @Volatile private var run = true
        @Volatile var devLatencyMs = 0.0
        @Volatile var underrunCount = 0

        fun finish() {
            run = false
            Frontend.audioWake()
            interrupt()
            try { join(1000) } catch (_: InterruptedException) {}
        }

        private fun buildTrack(rate: Int): AudioTrack? {
            if (rate <= 0) return null
            val minBuf = AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_STEREO, AudioFormat.ENCODING_PCM_16BIT)
            if (minBuf <= 0) return null
            val bufBytes = maxOf(minBuf, burstFrames * 4 * 2)
            return try {
                AudioTrack.Builder()
                    .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_GAME)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build())
                    .setAudioFormat(AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .setSampleRate(rate).setChannelMask(AudioFormat.CHANNEL_OUT_STEREO).build())
                    .setBufferSizeInBytes(bufBytes)
                    .setTransferMode(AudioTrack.MODE_STREAM)
                    .setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY).build()
            } catch (_: Exception) { null }
        }

        override fun run() {
            Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO)
            var outRate = preferredRate
            var track = buildTrack(outRate)
            if (track == null) {
                Frontend.setAudioOutputRate(0)
                outRate = Frontend.audioRate()
                track = buildTrack(outRate) ?: return
            }
            val bufFrames = track.bufferSizeInFrames.coerceAtLeast(burstFrames)
            val devMs = (bufFrames * 1000) / outRate
            var hwMs = (20 - devMs).coerceIn(6, 12)
            Frontend.setAudioLatency(hwMs, hwMs + 24)
            val chunk = burstFrames.coerceIn(64, 512)
            val buf = ShortArray(chunk * 2)
            var writtenFrames = 0L
            var lastUnderruns = 0
            track.play()
            try {
                while (run) {
                    val n = Frontend.audioReadWait(buf, chunk, 25)
                    if (!run) break
                    if (n > 0) {
                        val w = track.write(buf, 0, n * 2, AudioTrack.WRITE_BLOCKING)
                        if (w > 0) writtenFrames += (w / 2).toLong()
                    }
                    val head = track.playbackHeadPosition.toLong() and 0xFFFFFFFFL
                    val devQueued = if (head > 0L) (writtenFrames - head).coerceIn(0L, bufFrames.toLong()).toInt() else 0
                    devLatencyMs = devQueued * 1000.0 / outRate
                    Frontend.reportAudioDevice(devQueued, bufFrames)
                    val u = track.underrunCount
                    underrunCount = u
                    if (u > lastUnderruns && hwMs < 16) {
                        hwMs = (hwMs + 2).coerceAtMost(16)
                        Frontend.setAudioLatency(hwMs, hwMs + 24)
                    }
                    lastUnderruns = u
                }
            } finally {
                Frontend.reportAudioDevice(0, 0)
                try { track.stop() } catch (_: Exception) {}
                track.release()
            }
        }
    }
}
