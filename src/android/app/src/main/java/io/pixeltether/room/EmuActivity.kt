package io.pixeltether.room

import android.app.Dialog
import android.content.Intent
import android.hardware.input.InputManager
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.ScrollView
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
 * Offline game screen of the generic frontend: video, audio, on-screen controls adapted to the system or a gamepad,
 * and the in-game menu (core options, controls, save / load state, exit). The menu never pauses the emulation.
 * Battery RAM is saved to the app storage when the app goes to the background and when the game is closed.
 */
class EmuActivity : AppCompatActivity(), InputManager.InputDeviceListener {
    companion object {
        const val EXTRA_SYS = "sys"; const val EXTRA_ROM = "rom"; const val EXTRA_KEY = "key"
        fun saveDir(c: android.content.Context, s: Sys) = java.io.File(c.filesDir, "play/${s.id}/save")
        fun systemDir(c: android.content.Context) = java.io.File(c.filesDir, "play/system")
    }

    private lateinit var surface: EmuSurfaceView
    private lateinit var pad: EmuPadView
    private lateinit var menuBtn: MaterialButton
    private val main = Handler(Looper.getMainLooper())
    private var sys = Sys.GBA
    private var open = false
    private var touchMask = 0
    private var sentMask = -1
    private var comboLatched = false
    private lateinit var padInput: PadInput
    private var audio: AudioPump? = null
    private var menuDialog: Dialog? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        setContentView(R.layout.activity_emu)
        sys = Sys.of(intent.getStringExtra(EXTRA_SYS)) ?: run { finish(); return }
        val rom = intent.getStringExtra(EXTRA_ROM) ?: run { finish(); return }
        padInput = PadInput(this)
        surface = findViewById(R.id.surface); pad = findViewById(R.id.pad); menuBtn = findViewById(R.id.menuBtn)
        pad.sys = sys
        menuBtn.setOnClickListener { openMenu() }
        pad.onMask = { m -> touchMask = m; sendInput() }
        Focus.watch(window.decorView)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowInsetsControllerCompat(window, window.decorView).apply {
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            hide(WindowInsetsCompat.Type.systemBars())
        }
        val core = Cores.resolve(this, sys)
        if (core == null) { Toast.makeText(this, R.string.play_core_missing, Toast.LENGTH_LONG).show(); finish(); return }
        saveDir(this, sys).mkdirs(); systemDir(this).mkdirs()
        // the recompiler needs writable + executable memory: without it the GBA core runs its interpreter
        val opts = if (sys == Sys.GBA && !NativeHost.jitProbe()) "gpsp_drc=disabled\n" else ""
        val lang = if (Locale.getDefault().language == "es") 3 else 0
        val err = Frontend.open(core, rom, systemDir(this).absolutePath, saveDir(this, sys).absolutePath,
            intent.getStringExtra(EXTRA_KEY) ?: "game", lang, opts)
        if (err != null) { Toast.makeText(this, getString(R.string.play_open_failed, err), Toast.LENGTH_LONG).show(); finish(); return }
        open = true
        menuBtn.requestFocus()
    }

    private fun usePad(): Boolean = when (RoomPrefs.input(this)) {
        RoomPrefs.IN_ONSCREEN -> false
        RoomPrefs.IN_PAD -> true
        else -> GamepadMap.hasGamepad()
    }

    private fun applyInputMode() {
        pad.visibility = if (usePad()) View.GONE else View.VISIBLE
        surface.bottomReserve = if (usePad()) 0f else 0.42f
        surface.redraw()
    }

    override fun onResume() {
        super.onResume()
        if (!open) return
        getSystemService(InputManager::class.java).registerInputDeviceListener(this, main)
        padInput.reload(); padInput.clear()
        applyInputMode()
        Frontend.start()
        audio = AudioPump().also { it.start() }
    }

    override fun onPause() {
        if (open) {
            getSystemService(InputManager::class.java).unregisterInputDeviceListener(this)
            audio?.finish(); audio = null
            padInput.clear(); pad.release(); touchMask = 0; sendInput()
            Frontend.stop()
            Frontend.saveSram()                                  // the app may be killed while in the background
            menuDialog?.dismiss()
        }
        super.onPause()
    }

    override fun onDestroy() {
        menuDialog?.dismiss()
        if (open) { open = false; Frontend.close() }              // saves the SRAM
        super.onDestroy()
    }

    override fun onInputDeviceAdded(id: Int) = applyInputMode()
    override fun onInputDeviceRemoved(id: Int) { padInput.clear(); sendInput(); applyInputMode() }
    override fun onInputDeviceChanged(id: Int) = applyInputMode()

    // ---- input

    private fun sendInput() {
        if (!open) return
        val m = touchMask or padInput.mask
        if (m != sentMask) { sentMask = m; Frontend.setInput(m) }
    }

    private fun isPad(e: KeyEvent) = GamepadMap.isPadSource(e.source) ||
        ((e.source and InputDevice.SOURCE_DPAD) == InputDevice.SOURCE_DPAD && e.device?.isVirtual == false)

    override fun dispatchKeyEvent(e: KeyEvent): Boolean {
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
        if (open && usePad() && (e.source and InputDevice.SOURCE_JOYSTICK) == InputDevice.SOURCE_JOYSTICK &&
            e.action == MotionEvent.ACTION_MOVE && menuDialog?.isShowing != true) {
            padInput.onMotion(e); sendInput(); return true
        }
        return super.dispatchGenericMotionEvent(e)
    }

    // ---- menu (does not pause the emulation)

    private fun openMenu() {
        if (menuDialog?.isShowing == true || isFinishing || !open) return
        padInput.clear(); pad.release(); touchMask = 0; sendInput()
        val items = ArrayList<Pair<String, () -> Unit>>()
        items += getString(R.string.menu_core) to { coreOptions() }
        items += getString(R.string.menu_controls) to { startActivity(Intent(this, SettingsActivity::class.java)) }
        items += getString(R.string.menu_save_state) to { slots(true) }
        items += getString(R.string.menu_load_state) to { slots(false) }
        items += getString(R.string.menu_exit_game) to { exitGame() }
        items += getString(R.string.menu_resume) to {}
        menuDialog = MaterialAlertDialogBuilder(this).setTitle(R.string.menu)
            .setItems(items.map { it.first }.toTypedArray()) { _, i -> items[i].second() }.showPad()
    }

    /** saves the battery RAM, closes the core and goes back to the main screen */
    private fun exitGame() {
        if (open) { open = false; audio?.finish(); audio = null; Frontend.close() }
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

    /** drains the core's audio into an AudioTrack at the core's sample rate */
    private class AudioPump : Thread("pt-emu-audio") {
        @Volatile private var run = true
        fun finish() { run = false; interrupt(); try { join(1000) } catch (_: InterruptedException) {} }

        override fun run() {
            val rate = Frontend.audioRate()
            if (rate <= 0) return
            val minBuf = AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_STEREO, AudioFormat.ENCODING_PCM_16BIT)
            val track = try {
                AudioTrack.Builder()
                    .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_GAME)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC).build())
                    .setAudioFormat(AudioFormat.Builder().setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .setSampleRate(rate).setChannelMask(AudioFormat.CHANNEL_OUT_STEREO).build())
                    .setBufferSizeInBytes(maxOf(minBuf, rate / 10 * 4))
                    .setTransferMode(AudioTrack.MODE_STREAM)
                    .setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY).build()
            } catch (_: Exception) { return }
            val buf = ShortArray(2048 * 2)
            track.play()
            try {
                while (run) {
                    val n = Frontend.audioRead(buf)
                    if (n <= 0) { try { sleep(4) } catch (_: InterruptedException) { break }; continue }
                    track.write(buf, 0, n * 2)
                }
            } finally { try { track.stop() } catch (_: Exception) {}; track.release() }
        }
    }
}
