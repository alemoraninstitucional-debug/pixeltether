package io.pixeltether.room

import android.app.Dialog
import android.content.Intent
import android.graphics.Typeface
import android.hardware.input.InputManager
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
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
 * The game screen. Phone is a player: only its own game (video + audio + controls); the others are never shown
 * unless "background players off" is OFF and the user asks for them in the menu (video only, no audio).
 * Phone is not a player: a grid of the playing slots (only when "background players off" is OFF), or just the
 * stats view. The menu never pauses the emulation.
 */
class GameActivity : AppCompatActivity(), InputManager.InputDeviceListener {
    private lateinit var surface: GameSurfaceView
    private lateinit var pad: TouchPadView
    private lateinit var statsScroll: ScrollView
    private lateinit var statsGrid: GridLayout
    private lateinit var menuBtn: MaterialButton
    private lateinit var statusBtn: MaterialButton
    private val main = Handler(Looper.getMainLooper())
    private var local = -1
    private var bgOff = true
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
    private val roomListener = { if (RoomState.phase != RoomState.Phase.PLAYING) finish() }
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
        surface = findViewById(R.id.surface); pad = findViewById(R.id.pad)
        statsScroll = findViewById(R.id.statsScroll); statsGrid = findViewById(R.id.statsGrid)
        menuBtn = findViewById(R.id.menuBtn); statusBtn = findViewById(R.id.statusBtn)
        menuBtn.setOnClickListener { openMenu() }
        pad.onMask = { m -> touchMask = m; sendInput() }
        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowInsetsControllerCompat(window, window.decorView).apply {
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            hide(WindowInsetsCompat.Type.systemBars())
        }
        if (local >= 0) {
            surface.slots = listOf(local)
            statusBtn.visibility = View.GONE
        } else if (bgOff) {
            // nothing is rendered: the stats view only
            surface.visibility = View.GONE; pad.visibility = View.GONE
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

    private fun usePad(): Boolean = when (RoomPrefs.input(this)) {
        RoomPrefs.IN_ONSCREEN -> false
        RoomPrefs.IN_PAD -> true
        else -> GamepadMap.hasGamepad()
    }

    private fun applyInputMode() {
        if (local < 0) return
        pad.visibility = if (usePad()) View.GONE else View.VISIBLE
        surface.bottomReserve = if (usePad()) 0f else 0.42f
        surface.redraw()
    }

    override fun onResume() {
        super.onResume()
        if (RoomState.phase != RoomState.Phase.PLAYING) { finish(); return }
        RoomState.listen(roomListener)
        getSystemService(InputManager::class.java).registerInputDeviceListener(this, main)
        padInput.reload(); padInput.clear()
        applyInputMode()
        if (local >= 0) {
            audio = AudioPump().also { it.start() }
        }
        tick()
        main.postDelayed(poll, 500)
    }

    override fun onPause() {
        main.removeCallbacks(poll)
        RoomState.unlisten(roomListener)
        getSystemService(InputManager::class.java).unregisterInputDeviceListener(this)
        audio?.finish(); audio = null
        // release the taps and the pad: nothing renders or reads input while we are away
        tapped.forEach { if (it != local) NativeHost.setTapMode(it, 0) }
        tapped = emptySet()
        padInput.clear(); pad.release(); touchMask = 0; sendInput()
        menuDialog?.dismiss(); statusDialog?.dismiss()
        super.onPause()
    }

    override fun onInputDeviceAdded(id: Int) = applyInputMode()
    override fun onInputDeviceRemoved(id: Int) { padInput.clear(); sendInput(); applyInputMode() }
    override fun onInputDeviceChanged(id: Int) = applyInputMode()

    // ---- input

    private fun sendInput() {
        if (local < 0) return
        val m = touchMask or padInput.mask
        if (m != sentMask) { sentMask = m; NativeHost.localInput(m) }
    }

    private fun isPad(e: KeyEvent) = GamepadMap.isPadSource(e.source) || (e.source and android.view.InputDevice.SOURCE_DPAD) ==
        android.view.InputDevice.SOURCE_DPAD && e.device?.isVirtual == false

    override fun dispatchKeyEvent(e: KeyEvent): Boolean {
        if (e.keyCode == KeyEvent.KEYCODE_BACK) {
            if (e.action == KeyEvent.ACTION_UP) openMenu()
            return true
        }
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
        if (local >= 0 && usePad() && (e.source and android.view.InputDevice.SOURCE_JOYSTICK) ==
            android.view.InputDevice.SOURCE_JOYSTICK && e.action == MotionEvent.ACTION_MOVE) {
            padInput.onMotion(e); sendInput(); return true
        }
        return super.dispatchGenericMotionEvent(e)
    }

    // ---- polling: slots, taps, stats

    private fun stateName(s: Int) = when (s) {
        1 -> getString(R.string.st_joined); 2 -> getString(R.string.st_uploading); 3 -> getString(R.string.st_ready)
        4 -> getString(R.string.st_playing); 5 -> getString(R.string.st_gone); else -> "-"
    }

    private fun tick() {
        if (isFinishing) return
        val ps = NativeHost.players()
        val playing = ps.filter { it.state in 3..4 }.map { it.slot }.sorted()
        val want: List<Int> = when {
            local >= 0 -> if (showOthers && !bgOff) (listOf(local) + playing.filter { it != local }) else listOf(local)
            !bgOff && !showStats -> playing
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

    // ---- menu (does not pause the emulation)

    private fun openMenu() {
        if (menuDialog?.isShowing == true || isFinishing) return
        padInput.clear(); pad.release(); touchMask = 0; sendInput()
        val items = ArrayList<Pair<String, () -> Unit>>()
        if (local >= 0) {
            items += getString(R.string.menu_core) to { coreOptions() }
            items += getString(R.string.menu_controls) to { startActivity(Intent(this, SettingsActivity::class.java)) }
            if (!bgOff) items += getString(if (showOthers) R.string.menu_hide_others else R.string.menu_show_others) to {
                showOthers = !showOthers; tick()
            }
        }
        items += getString(R.string.conn_status) to { connStatus() }
        items += getString(R.string.menu_end) to { confirmEnd() }
        items += getString(R.string.menu_resume) to {}
        menuDialog = MaterialAlertDialogBuilder(this).setTitle(R.string.menu)
            .setItems(items.map { it.first }.toTypedArray()) { _, i -> items[i].second() }.showPad()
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
        super.onDestroy()
    }

    /** drains the local slot's audio (already local only) into an AudioTrack */
    private class AudioPump : Thread("pt-audio") {
        @Volatile private var run = true
        fun finish() { run = false; interrupt(); try { join(1000) } catch (_: InterruptedException) {} }

        override fun run() {
            var rate = 0
            while (run && NativeHost.audioRate().also { rate = it } <= 0) {
                try { sleep(50) } catch (_: InterruptedException) { return }
            }
            if (!run) return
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
                    val n = NativeHost.audioRead(buf)
                    if (n <= 0) { try { sleep(4) } catch (_: InterruptedException) { break }; continue }
                    track.write(buf, 0, n * 2)
                }
            } finally { try { track.stop() } catch (_: Exception) {}; track.release() }
        }
    }
}
