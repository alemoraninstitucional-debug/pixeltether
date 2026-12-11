package io.pixeltether.room

import android.app.Dialog
import android.content.Context
import android.content.Intent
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
    private val hideOsd = Runnable { osdText.visibility = View.GONE }
    private val releaseLink = Runnable { linkPulseMask = 0; sendInput() }
    private val pollOsd = object : Runnable {
        override fun run() {
            if (!open) return
            while (true) {
                val m = Frontend.nextMessage() ?: break
                showOsd(m)
            }
            linkBtn.visibility = if ((RoomState.isConsoleLinked || RoomJoin.isJoined) && padEditor?.isOpen != true) View.VISIBLE else View.GONE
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
        root = findViewById(R.id.root)
        surface = findViewById(R.id.surface); pad = findViewById(R.id.pad); menuBtn = findViewById(R.id.menuBtn)
        linkBtn = findViewById(R.id.linkBtn); osdText = findViewById(R.id.osdText); perfOverlay = findViewById(R.id.perfOverlay)
        pad.sys = sys
        padEditor = PadEditorController(
            activity = this,
            root = root,
            pad = pad,
            allowSystemSwitch = false,
            onClosed = {
                menuBtn.visibility = View.VISIBLE
                linkBtn.visibility = if (RoomState.isConsoleLinked || RoomJoin.isJoined) View.VISIBLE else View.GONE
                applyInputMode()
                menuBtn.requestFocus()
            },
        )
        menuBtn.setOnClickListener { openMenu() }
        linkBtn.setOnClickListener { triggerLink() }
        linkBtn.visibility = if (RoomState.isConsoleLinked || RoomJoin.isJoined) View.VISIBLE else View.GONE
        pad.onMask = { m -> touchMask = m; sendInput() }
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
        val jitOk = if (sys == Sys.GBA) NativeHost.jitProbe() else true
        val opts = if (sys == Sys.GBA && !jitOk) "gpsp_drc=disabled\n" else ""
        val lang = if (Locale.getDefault().language == "es") 3 else 0
        val err = Frontend.open(core, rom, systemDir(this).absolutePath, saveDir(this, sys).absolutePath,
            intent.getStringExtra(EXTRA_KEY) ?: "game", lang, opts)
        if (err != null) { Toast.makeText(this, getString(R.string.play_open_failed, err), Toast.LENGTH_LONG).show(); finish(); return }
        open = true
        if (sys == Sys.GBA && !jitOk && !RoomPrefs.drcWarned(this)) {
            RoomPrefs.setDrcWarned(this)
            showOsd(getString(R.string.drc_unavailable_notice), 5000)
        }
        menuBtn.requestFocus()
    }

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
            getSystemService(InputManager::class.java).unregisterInputDeviceListener(this)
            padInput.clear(); pad.release(); touchMask = 0; linkPulseMask = 0; r2PadMask = 0; sendInput()
            stopRunning()
            Frontend.saveSram()                                  // the app may be killed while in the background
            copySramToFolder()
            menuDialog?.dismiss()
            padEditor?.dismissDialogs()
        } else if (surfaceResumed) {
            surface.onPause(); surfaceResumed = false
            setSustainedPerformance(false)
        }
        super.onPause()
    }

    override fun onDestroy() {
        menuDialog?.dismiss()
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

    /** Pulses libretro JOYPAD_R2 (bit 13) so gpSP / Gambatte / ptlock toggle link mode just like on a console. */
    private fun triggerLink() {
        if (!open) return
        main.removeCallbacks(releaseLink)
        linkPulseMask = 1 shl 13
        sendInput()
        main.postDelayed(releaseLink, 250)
    }

    // ---- input (lock-free atomic shared pad sampled immediately before each retro_run)

    private fun sendInput() {
        if (!open) return
        val m = touchMask or padInput.mask or linkPulseMask or r2PadMask
        if (m != sentMask) { sentMask = m; Frontend.setInput(m) }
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
        if (menuDialog?.isShowing == true) return super.dispatchKeyEvent(e)
        if (isPad(e)) {
            if (e.keyCode == KeyEvent.KEYCODE_BUTTON_MODE) {
                if (e.action == KeyEvent.ACTION_DOWN && e.repeatCount == 0) openMenu()
                return true
            }
            // In console-room mode, physical gamepad R2 triggers the core's R2 link toggle (bit 13)
            if (open && RoomState.isConsoleActive && e.keyCode == KeyEvent.KEYCODE_BUTTON_R2) {
                if (e.action == KeyEvent.ACTION_DOWN) r2PadMask = 1 shl 13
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
            e.action == MotionEvent.ACTION_MOVE && menuDialog?.isShowing != true) {
            padInput.onMotion(e); sendInput(); return true
        }
        return super.dispatchGenericMotionEvent(e)
    }

    // ---- menu (does not pause the emulation)

    private fun openMenu() {
        if (menuDialog?.isShowing == true || padEditor?.isOpen == true || isFinishing || !open) return
        padInput.clear(); pad.release(); touchMask = 0; sendInput()
        val items = ArrayList<Pair<String, () -> Unit>>()
        if (RoomState.isConsoleLinked || RoomJoin.isJoined) items += getString(R.string.menu_link_toggle) to { triggerLink() }
        items += getString(R.string.menu_core) to { coreOptions() }
        items += getString(R.string.menu_controls) to {
            startActivity(Intent(this, SettingsActivity::class.java).putExtra(PadEditorActivity.EXTRA_SYS, sys.id))
        }
        items += getString(R.string.edit_onscreen_controls) to { openPadEditor() }
        items += getString(if (perfOverlayOn) R.string.menu_perf_hide else R.string.menu_perf_show) to { togglePerfOverlay() }
        items += getString(R.string.menu_save_state) to { slots(true) }
        items += getString(R.string.menu_load_state) to { slots(false) }
        items += getString(R.string.menu_exit_game) to { exitGame() }
        items += getString(R.string.menu_resume) to {}
        menuDialog = MaterialAlertDialogBuilder(this).setTitle(R.string.menu)
            .setItems(items.map { it.first }.toTypedArray()) { _, i -> items[i].second() }.showPad()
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
