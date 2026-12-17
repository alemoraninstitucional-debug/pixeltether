package io.pixeltether.room

import android.app.Dialog
import android.content.Context
import android.content.Intent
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
import android.os.SystemClock
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.GridLayout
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

/**
 * The room game screen. Phone is a player: only its own game (GLES 2 video + low-latency audio + controls);
 * the others are never shown unless "background players off" is OFF and the user asks for them in the menu
 * (video only, no audio). The room scheduler sets the pace for all players identically; audio resampling/trimming
 * is strictly consumer-side so emulation speed and determinism are never altered.
 * Phone is not a player: a grid of the playing slots (only when "background players off" is OFF), or just the
 * stats view. The menu never pauses the emulation.
 */
class GameActivity : AppCompatActivity(), InputManager.InputDeviceListener {
    private lateinit var root: FrameLayout
    private lateinit var surface: GameSurfaceView
    private lateinit var pad: TouchPadView
    private lateinit var statsScroll: ScrollView
    private lateinit var statsGrid: GridLayout
    private lateinit var menuBtn: MaterialButton
    private lateinit var ffBtn: MaterialButton
    // solo controls (the phone is the last player in the room): fast forward, pause, reset, save / load state
    private var soloOk = false
    private var ffOn = false
    private var soloPaused = false
    private lateinit var statusBtn: MaterialButton
    private lateinit var perfOverlay: TextView
    private lateinit var osdText: TextView
    private var padEditor: PadEditorController? = null
    private val main = Handler(Looper.getMainLooper())
    private var local = -1
    private var bgOff = true
    private var surfaceResumed = false
    private var perfOverlayOn = false
    private var lastFpsFrame = -1L
    private var lastFpsMs = 0L
    private var measuredFps = 0.0
    private var touchMask = 0
    private var sentMask = -1
    private lateinit var padInput: PadInput
    private var audio: AudioPump? = null
    private var tapped = emptySet<Int>()
    private var showOthers = false
    private var showStats = false
    private var comboLatched = false
    private var menuDialog: Dialog? = null
    private var statusDialog: Dialog? = null
    private var statusText: TextView? = null
    private val hideOsd = Runnable { osdText.visibility = View.GONE }
    private val roomListener = { if (RoomState.phase != RoomState.Phase.PLAYING) finish() else { renderPause(); renderAsk() } }
    private var askDialog: android.app.Dialog? = null
    private var askSid: String? = null
    private val askToasted = HashSet<String>()
    private var pausePanel: View? = null
    private var pauseText: TextView? = null
    private val poll = object : Runnable {
        override fun run() { tick(); main.postDelayed(this, 500) }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        setContentView(R.layout.activity_game)
        local = RoomState.localSlot
        bgOff = RoomPrefs.bgOff(this)
        if (RoomState.phase != RoomState.Phase.PLAYING) { finish(); return }
        padInput = PadInput(this)
        root = findViewById(R.id.root)
        surface = findViewById(R.id.surface); pad = findViewById(R.id.pad)
        statsScroll = findViewById(R.id.statsScroll); statsGrid = findViewById(R.id.statsGrid)
        menuBtn = findViewById(R.id.menuBtn); statusBtn = findViewById(R.id.statusBtn)
        perfOverlay = findViewById(R.id.perfOverlay); osdText = findViewById(R.id.osdText)
        menuBtn.setOnClickListener { openMenu() }
        ffBtn = findViewById(R.id.ffBtn)
        ffBtn.setOnClickListener { toggleFf() }
        padInput.onHotkey = { hk -> onHotkey(hk) }
        buildPausePanel()
        pad.onMask = { m -> touchMask = m; sendInput() }
        perfOverlayOn = RoomPrefs.perfOverlay(this)
        perfOverlay.visibility = if (perfOverlayOn) View.VISIBLE else View.GONE
        Focus.watch(window.decorView)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowInsetsControllerCompat(window, window.decorView).apply {
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            hide(WindowInsetsCompat.Type.systemBars())
        }
        if (local >= 0) {
            padEditor = PadEditorController(
                activity = this,
                root = root,
                pad = pad,
                allowSystemSwitch = false,
                onClosed = {
                    menuBtn.visibility = View.VISIBLE
                    applyInputMode()
                    menuBtn.requestFocus()
                },
            )
            surface.slots = listOf(local)
            statusBtn.visibility = View.GONE
            if (!RoomState.jit && !RoomPrefs.drcWarned(this)) {
                RoomPrefs.setDrcWarned(this)
                showOsd(getString(R.string.drc_unavailable_notice), 5000)
            }
        } else if (bgOff || RoomState.isLockstep) {
            // nothing is rendered (bgOff or lockstep relay with 0 emulators on phone): the stats view only
            surface.visibility = View.GONE; pad.visibility = View.GONE; statusBtn.visibility = View.GONE
            statsScroll.visibility = View.VISIBLE; showStats = true
        } else {
            pad.visibility = View.GONE
            statusBtn.visibility = View.VISIBLE
            statusBtn.setOnClickListener {
                showStats = !showStats
                statsScroll.visibility = if (showStats) View.VISIBLE else View.GONE
                statusBtn.setText(if (showStats) R.string.show_games else R.string.conn_status)
                tick()
            }
        }
        menuBtn.requestFocus()
    }

    private fun setSustainedPerformance(on: Boolean) {
        val pm = getSystemService(PowerManager::class.java)
        if (pm != null && pm.isSustainedPerformanceModeSupported) {
            try { window.setSustainedPerformanceMode(on) } catch (_: Exception) {}
        }
    }

    private fun showOsd(msg: String, durationMs: Long = 3500L) {
        osdText.text = msg
        osdText.visibility = View.VISIBLE
        main.removeCallbacks(hideOsd)
        main.postDelayed(hideOsd, durationMs)
    }

    private fun togglePerfOverlay() {
        perfOverlayOn = !perfOverlayOn
        RoomPrefs.setPerfOverlay(this, perfOverlayOn)
        perfOverlay.visibility = if (perfOverlayOn) View.VISIBLE else View.GONE
    }

    private fun usePad(): Boolean = when (RoomPrefs.input(this)) {
        RoomPrefs.IN_ONSCREEN -> false
        RoomPrefs.IN_PAD -> true
        else -> GamepadMap.hasGamepad()
    }

    private fun applyInputMode() {
        if (local < 0) return
        val showOnscreen = padEditor?.isOpen == true || !usePad()
        pad.visibility = if (showOnscreen) View.VISIBLE else View.GONE
        surface.bottomReserve = if (showOnscreen) 0.42f else 0f
        surface.redraw()
    }

    private fun openPadEditor() {
        if (local < 0 || padEditor?.isOpen == true || isFinishing) return
        padInput.clear(); pad.release(); touchMask = 0; sendInput()
        menuBtn.visibility = View.GONE
        pad.visibility = View.VISIBLE
        surface.bottomReserve = 0.42f
        surface.redraw()
        padEditor?.open()
    }

    override fun onResume() {
        super.onResume()
        if (RoomState.phase != RoomState.Phase.PLAYING) { finish(); return }
        setSustainedPerformance(true)
        if (surface.visibility == View.VISIBLE) {
            if (!surfaceResumed) { surface.onResume(); surfaceResumed = true }
            NativeHost.resetFrameSeq()
            NativeHost.setFrameListener { slot -> surface.onNativeFrame(slot) }
        }
        RoomState.listen(roomListener)
        getSystemService(InputManager::class.java).registerInputDeviceListener(this, main)
        padInput.reload(); padInput.clear()
        if (local >= 0) pad.reloadLayout()
        applyInputMode()
        lastFpsFrame = -1L; lastFpsMs = 0L; measuredFps = 0.0
        if (local >= 0) {
            val am = getSystemService(Context.AUDIO_SERVICE) as? AudioManager
            val nativeRate = am?.getProperty(AudioManager.PROPERTY_OUTPUT_SAMPLE_RATE)?.toIntOrNull()
                ?.takeIf { it in 8000..192000 } ?: 48000
            val burstFrames = am?.getProperty(AudioManager.PROPERTY_OUTPUT_FRAMES_PER_BUFFER)?.toIntOrNull()
                ?.takeIf { it in 32..2048 } ?: 256
            audio = AudioPump(nativeRate, burstFrames).also { it.start() }
        }
        tick()
        main.postDelayed(poll, 500)
    }

    override fun onPause() {
        RoomLog.add(this, "game screen paused (app minimized or covered)")
        main.removeCallbacks(poll)
        main.removeCallbacks(hideOsd)
        RoomState.unlisten(roomListener)
        getSystemService(InputManager::class.java).unregisterInputDeviceListener(this)
        NativeHost.setFrameListener(null)
        audio?.finish(); audio = null
        // release the taps and the pad: nothing renders or reads input while we are away
        tapped.forEach { if (it != local) NativeHost.setTapMode(it, 0) }
        tapped = emptySet()
        padInput.clear(); pad.release(); touchMask = 0; sendInput()
        if (surfaceResumed) { surface.onPause(); surfaceResumed = false }
        setSustainedPerformance(false)
        menuDialog?.dismiss(); statusDialog?.dismiss()
        padEditor?.dismissDialogs()
        super.onPause()
    }

    override fun onInputDeviceAdded(id: Int) = applyInputMode()
    override fun onInputDeviceRemoved(id: Int) { padInput.clear(); sendInput(); applyInputMode() }
    override fun onInputDeviceChanged(id: Int) = applyInputMode()

    // ---- input (atomic pad sampled directly by the room scheduler)

    private fun sendInput() {
        if (local < 0) return
        val m = touchMask or padInput.mask
        if (m != sentMask) { sentMask = m; NativeHost.localInput(m) }
    }

    private fun isPad(e: KeyEvent) = GamepadMap.isPadSource(e.source) || (e.source and android.view.InputDevice.SOURCE_DPAD) ==
        android.view.InputDevice.SOURCE_DPAD && e.device?.isVirtual == false

    override fun dispatchKeyEvent(e: KeyEvent): Boolean {
        if (padEditor?.isOpen == true) {
            if (padEditor?.handleKeyEvent(e) == true) return true
            return super.dispatchKeyEvent(e)
        }
        if (e.keyCode == KeyEvent.KEYCODE_BACK) {
            if (e.action == KeyEvent.ACTION_UP) openMenu()
            return true
        }
        if (menuDialog?.isShowing == true || statusDialog?.isShowing == true) return super.dispatchKeyEvent(e)
        if (isPad(e)) {
            if (e.keyCode == KeyEvent.KEYCODE_BUTTON_MODE) {
                if (e.action == KeyEvent.ACTION_DOWN && e.repeatCount == 0) openMenu()
                return true
            }
            if (local >= 0 && usePad()) {
                if (padInput.onKey(e)) {
                    if (padInput.comboMenu()) { if (!comboLatched) { comboLatched = true; openMenu(); return true } }
                    else comboLatched = false
                    sendInput(); return true
                }
            }
        }
        return super.dispatchKeyEvent(e)
    }

    override fun dispatchGenericMotionEvent(e: MotionEvent): Boolean {
        if (padEditor?.isOpen == true) return super.dispatchGenericMotionEvent(e)
        if (local >= 0 && usePad() && (e.source and android.view.InputDevice.SOURCE_JOYSTICK) ==
            android.view.InputDevice.SOURCE_JOYSTICK && e.action == MotionEvent.ACTION_MOVE &&
            menuDialog?.isShowing != true && statusDialog?.isShowing != true) {
            padInput.onMotion(e); sendInput(); return true
        }
        return super.dispatchGenericMotionEvent(e)
    }

    // ---- polling: slots, taps, stats, perf overlay

    private fun stateName(s: Int) = when (s) {
        1 -> getString(R.string.st_joined); 2 -> getString(R.string.st_uploading); 3 -> getString(R.string.st_ready)
        4 -> getString(R.string.st_playing); 5 -> getString(R.string.st_gone); else -> "-"
    }

    private fun tick() {
        if (isFinishing) return
        renderSolo()
        val ps = NativeHost.players()
        val playing = ps.filter { it.state in 3..4 }.map { it.slot }.sorted()
        val want: List<Int> = when {
            local >= 0 -> if (showOthers && !bgOff) (listOf(local) + playing.filter { it != local }) else listOf(local)
            !bgOff && !showStats && !RoomState.isLockstep -> playing
            else -> emptyList()
        }
        val tapSet = want.toSet()
        (tapped - tapSet).forEach { if (it != local) NativeHost.setTapMode(it, 0) }
        (tapSet - tapped).forEach { if (it != local) NativeHost.setTapMode(it, 2) }   // never audio of remote slots
        tapped = tapSet
        surface.names = ps.associate { it.slot to it.name }
        surface.slots = want
        if (showStats && local < 0) fillGrid(ps)
        statusText?.text = statusSummary(ps)

        val ref = ps.firstOrNull { it.slot == local } ?: ps.firstOrNull { it.state == 4 }
        if (ref != null) {
            val nowMs = SystemClock.elapsedRealtime()
            if (lastFpsFrame >= 0 && ref.frame >= lastFpsFrame && nowMs > lastFpsMs) {
                val dt = (nowMs - lastFpsMs) / 1000.0
                if (dt >= 0.25) {
                    measuredFps = (ref.frame - lastFpsFrame) / dt
                    lastFpsFrame = ref.frame
                    lastFpsMs = nowMs
                }
            } else {
                lastFpsFrame = ref.frame
                lastFpsMs = nowMs
            }
        }
        if (perfOverlayOn) {
            val a = audio
            perfOverlay.text = if (local >= 0) {
                getString(R.string.perf_overlay, measuredFps, a?.totalLatencyMs ?: 0.0, a?.underrunCount ?: 0)
            } else {
                getString(R.string.perf_overlay_fps, measuredFps)
            }
            perfOverlay.visibility = View.VISIBLE
        }
    }

    private fun card(p: NativeHost.Player) = getString(R.string.stat_card, p.slot + 1, p.name, stateName(p.state),
        p.rttMs, p.delay, p.lead, p.resyncs, p.frame)

    private fun statusSummary(ps: List<NativeHost.Player>) = ps.joinToString("\n\n") { card(it) }

    private fun fillGrid(ps: List<NativeHost.Player>) {
        statsGrid.removeAllViews()
        val dp = resources.displayMetrics.density
        ps.forEach { p ->
            val t = TextView(this).apply {
                text = card(p); setTextColor(0xFFFFFFFF.toInt()); typeface = Typeface.MONOSPACE; textSize = 14f
                setPadding((10 * dp).toInt(), (10 * dp).toInt(), (10 * dp).toInt(), (10 * dp).toInt())
                setBackgroundColor(0xFF22222E.toInt())
            }
            val lp = GridLayout.LayoutParams(GridLayout.spec(GridLayout.UNDEFINED, 1f), GridLayout.spec(GridLayout.UNDEFINED, 1f))
            lp.width = 0; lp.setMargins(6, 6, 6, 6)
            statsGrid.addView(t, lp)
        }
    }

    // ---- solo controls: only while the phone is the last player in the room (the room checks it too)

    private fun renderSolo() {
        val ok = local >= 0 && NativeHost.solo(NativeHost.SOLO_QUERY, 0) == 1
        if (ok != soloOk) {
            soloOk = ok
            if (!ok) { ffOn = false; soloPaused = false }      // a console is in the game: normal play (room side too)
        }
        ffBtn.visibility = if (soloOk && padEditor?.isOpen != true) View.VISIBLE else View.GONE
        ffBtn.alpha = if (ffOn) 1f else 0.6f
    }

    private fun soloRefused() = showOsd(getString(R.string.solo_only))

    private fun toggleFf() {
        if (!soloOk) return soloRefused()
        val want = !ffOn
        if (NativeHost.solo(NativeHost.SOLO_SPEED, if (want) NativeHost.SOLO_FF_SPEED else 1) == 0) {
            ffOn = want
            showOsd(getString(if (ffOn) R.string.ff_on else R.string.ff_off), 1200)
        } else soloRefused()
        renderSolo()
    }

    private fun setSoloPause(on: Boolean) {
        if (NativeHost.solo(NativeHost.SOLO_PAUSE, if (on) 1 else 0) == 0) {
            soloPaused = on
            showOsd(getString(if (on) R.string.solo_paused else R.string.solo_resumed), 1500)
        } else soloRefused()
    }

    private fun stateFile(): java.io.File? {
        val sha = NativeHost.roomGameSha()
        if (sha.length != 64) return null
        return java.io.File(java.io.File(filesDir, "states").apply { mkdirs() }, "$sha.state")
    }

    private fun soloState(save: Boolean) {
        if (!soloOk) return soloRefused()
        val f = stateFile() ?: return showOsd(getString(R.string.state_failed))
        if (!save && !f.exists()) return showOsd(getString(R.string.state_none))
        Thread {
            val rc = NativeHost.soloState(save, f.absolutePath)      // waits for a frame boundary (up to 3 s)
            main.post {
                showOsd(getString(when {
                    rc != 0 -> R.string.state_failed
                    save -> R.string.state_saved
                    else -> R.string.state_loaded
                }), 1500)
            }
        }.start()
    }

    private fun onHotkey(hk: Int) {
        when (hk) {
            GamepadMap.HK_FF -> toggleFf()
            GamepadMap.HK_SAVE -> soloState(true)
            GamepadMap.HK_LOAD -> soloState(false)
        }
    }

    // ---- menu (does not pause the emulation)

    private fun openMenu() {
        if (menuDialog?.isShowing == true || padEditor?.isOpen == true || isFinishing) return
        padInput.clear(); pad.release(); touchMask = 0; sendInput()
        val items = ArrayList<GridItem>()
        if (local >= 0) {
            items += GridItem(R.drawable.ic_tile_cores, getString(R.string.menu_core)) { coreOptions() }
            items += GridItem(R.drawable.ic_tile_gamepad, getString(R.string.menu_controls)) {
                startActivity(Intent(this, SettingsActivity::class.java).putExtra(PadEditorActivity.EXTRA_SYS, Sys.GBA.id))
            }
            items += GridItem(R.drawable.ic_tile_touch, getString(R.string.edit_onscreen_controls)) { openPadEditor() }
            if (!bgOff) items += GridItem(R.drawable.ic_tile_multi, getString(if (showOthers) R.string.menu_hide_others else R.string.menu_show_others)) {
                showOthers = !showOthers; tick()
            }
        }
        if (soloOk) {                                         // alone in the room: emulator controls
            items += GridItem(if (soloPaused) R.drawable.ic_tile_play else R.drawable.ic_tile_pause,
                getString(if (soloPaused) R.string.menu_solo_resume else R.string.menu_solo_pause)) {
                setSoloPause(!soloPaused)
            }
            items += GridItem(R.drawable.ic_tile_save, getString(R.string.menu_state_save)) { soloState(true) }
            items += GridItem(R.drawable.ic_tile_load, getString(R.string.menu_state_load)) { soloState(false) }
            items += GridItem(R.drawable.ic_tile_reset, getString(R.string.menu_reset)) {
                MaterialAlertDialogBuilder(this).setMessage(R.string.reset_confirm)
                    .setPositiveButton(R.string.menu_reset) { _, _ ->
                        if (NativeHost.solo(NativeHost.SOLO_RESET, 0) == 0) showOsd(getString(R.string.reset_done), 1500)
                        else soloRefused()
                    }.setNegativeButton(android.R.string.cancel, null).showPad()
            }
        }
        items += GridItem(R.drawable.ic_tile_perf, getString(if (perfOverlayOn) R.string.menu_perf_hide else R.string.menu_perf_show)) { togglePerfOverlay() }
        items += GridItem(R.drawable.ic_tile_search, getString(R.string.conn_status)) { connStatus() }
        if (local >= 0 && !RoomState.paused) items += GridItem(R.drawable.ic_tile_pause, getString(R.string.menu_pause_wait)) {
            RoomService.send(this, RoomService.ACTION_PAUSE)
        }
        items += GridItem(R.drawable.ic_tile_exit, getString(R.string.menu_end)) { confirmEnd() }
        items += GridItem(R.drawable.ic_tile_play, getString(R.string.menu_resume)) {}
        menuDialog = MaterialAlertDialogBuilder(this).setTitle(R.string.menu).showGrid(items)
    }

    /**
     * "Pause and wait for players": the phone's game is saved and waits while the room takes consoles again (new
     * ones, or ones that left); Resume continues it from the same moment with everybody who is ready.
     */
    private fun buildPausePanel() {
        val dp = resources.displayMetrics.density
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding((20 * dp).toInt(), (18 * dp).toInt(), (20 * dp).toInt(), (18 * dp).toInt())
            background = android.graphics.drawable.GradientDrawable().apply {
                setColor(0xEE1E1A3F.toInt()); cornerRadius = 8 * dp; setStroke((2 * dp).toInt(), 0xFF43D1C0.toInt())
            }
            visibility = View.GONE
            isClickable = true
        }
        box.addView(TextView(this).apply {
            setText(R.string.pause_title); textSize = 20f; setTextColor(0xFFFFFFFF.toInt())
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD); gravity = android.view.Gravity.CENTER
        })
        val t = TextView(this).apply { textSize = 15f; setTextColor(0xFFC9C3E8.toInt()); gravity = android.view.Gravity.CENTER
            setPadding(0, (8 * dp).toInt(), 0, (12 * dp).toInt()) }
        box.addView(t)
        box.addView(MaterialButton(this).apply {
            setText(R.string.pause_resume)
            setOnClickListener { RoomService.send(this@GameActivity, RoomService.ACTION_START) }
        })
        box.addView(MaterialButton(this, null, com.google.android.material.R.attr.materialButtonOutlinedStyle).apply {
            setText(R.string.menu_end)
            setOnClickListener { confirmEnd() }
        })
        root.addView(box, FrameLayout.LayoutParams((340 * dp).toInt(), ViewGroup.LayoutParams.WRAP_CONTENT,
            android.view.Gravity.CENTER))
        pausePanel = box; pauseText = t
        renderPause()
    }

    /**
     * A console asks to join the room ("<name> wants to join. Accept?"): while the game is paused ("Pause and wait
     * for players") the question is answered right here, without leaving the game; while it runs, a short note says
     * to pause first (a dialog would take the controls away mid-game).
     */
    private fun renderAsk() {
        val head = RoomState.asks.firstOrNull()
        if (askDialog != null && (head == null || head.first != askSid)) { askDialog?.dismiss(); askDialog = null; askSid = null }
        if (head == null || askDialog != null) return
        val (sid, who) = head
        if (!RoomState.paused) {
            if (askToasted.add(sid)) Toast.makeText(this, getString(R.string.ask_pause_first, who), Toast.LENGTH_LONG).show()
            return
        }
        askSid = sid
        askDialog = com.google.android.material.dialog.MaterialAlertDialogBuilder(this).setTitle(R.string.ask_title)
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

    private fun renderPause() {
        val box = pausePanel ?: return
        val on = RoomState.paused
        if (on) {
            val ready = RoomState.slots.withIndex().filter { (i, sl) -> i != RoomState.localSlot && sl.state == 3 }
                .map { it.value.name }
            val joining = RoomState.slots.withIndex().count { (i, sl) -> i != RoomState.localSlot && sl.state in 1..2 }
            pauseText?.text = getString(R.string.pause_text, RoomState.ssid.removePrefix("DIRECT-PT-")) + "\n" +
                (if (ready.isEmpty()) getString(R.string.pause_nobody) else getString(R.string.pause_ready, ready.joinToString(", "))) +
                (if (joining > 0) "\n" + getString(R.string.pause_joining, joining) else "")
            if (box.visibility != View.VISIBLE) { box.visibility = View.VISIBLE; (box as ViewGroup).getChildAt(2).requestFocus() }
        } else if (box.visibility == View.VISIBLE) { box.visibility = View.GONE; menuBtn.requestFocus() }
    }

    private fun confirmEnd() {
        MaterialAlertDialogBuilder(this).setMessage(R.string.end_confirm)
            .setPositiveButton(R.string.menu_end) { _, _ -> RoomService.send(this, RoomService.ACTION_END) }
            .setNegativeButton(android.R.string.cancel, null).showPad()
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
            .setOnDismissListener { statusText = null }.showPad()
    }

    private fun coreOptions() {
        val arr = try { JSONArray(NativeHost.coreOptions()) } catch (_: Exception) { JSONArray() }
        if (arr.length() == 0) { Toast.makeText(this, R.string.core_none, Toast.LENGTH_SHORT).show(); return }
        val box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        var dlg: Dialog? = null
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val vals = o.getJSONArray("values")
            val values = Array(vals.length()) { vals.getString(it) }
            if (values.isEmpty()) continue
            val locked = o.getBoolean("locked")
            val key = o.getString("key"); val cur = o.getString("cur")
            val b = MaterialButton(this, null, com.google.android.material.R.attr.materialButtonOutlinedStyle).apply {
                text = o.getString("desc") + ": " + cur + if (locked) "\n(" + getString(R.string.locked) + ")" else ""
                isAllCaps = false; isEnabled = !locked
                layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                setOnClickListener {
                    MaterialAlertDialogBuilder(this@GameActivity).setTitle(o.getString("desc"))
                        .setSingleChoiceItems(values, values.indexOf(cur)) { d, which ->
                            if (!NativeHost.setCoreOption(key, values[which]))
                                Toast.makeText(this@GameActivity, R.string.core_set_failed, Toast.LENGTH_SHORT).show()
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

    override fun onDestroy() {
        menuDialog?.dismiss(); statusDialog?.dismiss()
        padEditor?.close(silent = true)
        super.onDestroy()
    }

    /**
     * Low-latency local audio thread (URGENT_AUDIO) for phone-room play: resamples the local slot's tap to
     * the device's native output rate into a PERFORMANCE_MODE_LOW_LATENCY AudioTrack (max(minBuf, 2 x burst)).
     * Uses consumer-side +-0.5% DRC + overflow discard to keep audio latency <= 40 ms without ever altering
     * the room scheduler's frame pacing or determinism.
     */
    private class AudioPump(
        private val preferredRate: Int,
        private val burstFrames: Int
    ) : Thread("pt-audio") {
        @Volatile private var run = true
        @Volatile var totalLatencyMs = 0.0
        @Volatile var underrunCount = 0

        fun finish() {
            run = false
            NativeHost.audioWake()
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
            var inRate = 0
            while (run && NativeHost.audioRate().also { inRate = it } <= 0) {
                try { sleep(15) } catch (_: InterruptedException) { return }
            }
            if (!run || inRate <= 0) return

            var outRate = preferredRate
            var track = buildTrack(outRate)
            if (track == null) {
                outRate = inRate
                track = buildTrack(outRate) ?: return
            }

            val bufFrames = track.bufferSizeInFrames.coerceAtLeast(burstFrames)
            val devMs = bufFrames * 1000.0 / outRate
            val targetRingMs = (22.0 - devMs).coerceIn(8.0, 14.0)
            val maxRingMs = (40.0 - devMs).coerceIn(24.0, 34.0)
            val targetInFrames = targetRingMs * inRate / 1000.0
            val maxInFrames = (maxRingMs * inRate / 1000.0).toInt().coerceAtLeast(256)
            val wantIn = ((burstFrames.toDouble() * inRate / outRate).toInt()).coerceIn(64, 512)
            val inBuf = ShortArray(512 * 2)
            val outBuf = ShortArray(4096 * 2)
            val maxOut = outBuf.size / 2

            var resampInit = false
            var prevL = 0
            var prevR = 0
            var rpos = 0.0
            var avgQ = targetInFrames
            var writtenFrames = 0L

            track.play()
            try {
                while (run) {
                    val qNow = NativeHost.audioQueued()
                    if (qNow > maxInFrames) {
                        val drop = qNow - targetInFrames.toInt()
                        if (drop > 0) {
                            NativeHost.audioDiscard(drop)
                            resampInit = false
                            avgQ = targetInFrames
                        }
                    }
                    val n = NativeHost.audioReadWait(inBuf, wantIn, 25)
                    if (!run) break
                    val qAfter = NativeHost.audioQueued()
                    if (n > 0) {
                        val curInRate = NativeHost.audioRate().let { if (it > 0) it else inRate }
                        if (curInRate != inRate) {
                            inRate = curInRate
                            resampInit = false
                        }
                        val qMid = qAfter + n * 0.5
                        avgQ = avgQ * 0.85 + qMid * 0.15
                        val err = ((avgQ - targetInFrames) / targetInFrames.coerceAtLeast(1.0)).coerceIn(-1.0, 1.0)
                        val drc = 1.0 + err * 0.005
                        val step = (inRate.toDouble() / outRate.toDouble()) * drc

                        if (!resampInit) {
                            prevL = inBuf[0].toInt()
                            prevR = inBuf[1].toInt()
                            rpos = 1.0
                            resampInit = true
                        }
                        var outN = 0
                        while (rpos < n.toDouble() && outN < maxOut) {
                            val k = rpos.toInt()
                            val frac = rpos - k.toDouble()
                            val l0 = if (k == 0) prevL else inBuf[(k - 1) * 2].toInt()
                            val r0 = if (k == 0) prevR else inBuf[(k - 1) * 2 + 1].toInt()
                            val l1 = inBuf[k * 2].toInt()
                            val r1 = inBuf[k * 2 + 1].toInt()
                            val ol = (l0 + ((l1 - l0) * frac).toInt()).coerceIn(-32768, 32767)
                            val or_ = (r0 + ((r1 - r0) * frac).toInt()).coerceIn(-32768, 32767)
                            outBuf[outN * 2] = ol.toShort()
                            outBuf[outN * 2 + 1] = or_.toShort()
                            outN++
                            rpos += step
                        }
                        prevL = inBuf[(n - 1) * 2].toInt()
                        prevR = inBuf[(n - 1) * 2 + 1].toInt()
                        rpos -= n.toDouble()

                        if (outN > 0) {
                            val w = track.write(outBuf, 0, outN * 2, AudioTrack.WRITE_BLOCKING)
                            if (w > 0) writtenFrames += (w / 2).toLong()
                        }
                    }
                    val head = track.playbackHeadPosition.toLong() and 0xFFFFFFFFL
                    val devQueued = if (head > 0L) (writtenFrames - head).coerceIn(0L, bufFrames.toLong()).toInt() else 0
                    totalLatencyMs = (qAfter * 1000.0 / inRate) + (devQueued * 1000.0 / outRate)
                    underrunCount = track.underrunCount
                }
            } finally {
                try { track.stop() } catch (_: Exception) {}
                track.release()
            }
        }
    }
}
