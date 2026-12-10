package io.pixeltether.room

import android.content.Context
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent

/** GBA pad bits (libretro joypad ids) and the per-gamepad key assignment. */
object GamepadMap {
    const val B = 0; const val SELECT = 2; const val START = 3
    const val UP = 4; const val DOWN = 5; const val LEFT = 6; const val RIGHT = 7
    const val A = 8; const val X = 9; const val Y = 1; const val L = 10; const val R = 11

    val BITS = intArrayOf(A, B, X, Y, L, R, START, SELECT, UP, DOWN, LEFT, RIGHT)
    val LABELS = intArrayOf(io.pixeltether.room.R.string.gba_a, io.pixeltether.room.R.string.gba_b, io.pixeltether.room.R.string.pad_x, io.pixeltether.room.R.string.pad_y, io.pixeltether.room.R.string.gba_l, io.pixeltether.room.R.string.gba_r, io.pixeltether.room.R.string.gba_start,
        io.pixeltether.room.R.string.gba_select, io.pixeltether.room.R.string.gba_up, io.pixeltether.room.R.string.gba_down, io.pixeltether.room.R.string.gba_left, io.pixeltether.room.R.string.gba_right)

    /** bit -> keycode. Android keycodes are positional: BUTTON_A = bottom face button, BUTTON_B = right one. */
    fun preset(nintendo: Boolean): Map<Int, Int> = mapOf(
        A to (if (nintendo) KeyEvent.KEYCODE_BUTTON_B else KeyEvent.KEYCODE_BUTTON_A),
        B to (if (nintendo) KeyEvent.KEYCODE_BUTTON_A else KeyEvent.KEYCODE_BUTTON_B),
        X to (if (nintendo) KeyEvent.KEYCODE_BUTTON_Y else KeyEvent.KEYCODE_BUTTON_X),
        Y to (if (nintendo) KeyEvent.KEYCODE_BUTTON_X else KeyEvent.KEYCODE_BUTTON_Y),
        L to KeyEvent.KEYCODE_BUTTON_L1, R to KeyEvent.KEYCODE_BUTTON_R1,
        START to KeyEvent.KEYCODE_BUTTON_START, SELECT to KeyEvent.KEYCODE_BUTTON_SELECT,
        UP to KeyEvent.KEYCODE_DPAD_UP, DOWN to KeyEvent.KEYCODE_DPAD_DOWN,
        LEFT to KeyEvent.KEYCODE_DPAD_LEFT, RIGHT to KeyEvent.KEYCODE_DPAD_RIGHT)

    private fun prefs(c: Context) = c.getSharedPreferences("controls", Context.MODE_PRIVATE)

    fun load(c: Context, device: String): Map<Int, Int> {
        val s = prefs(c).getString("map:$device", null) ?: return preset(false)
        val m = HashMap(preset(false))
        s.split(',').forEach { e ->
            val p = e.split(':')
            if (p.size == 2) { val b = p[0].toIntOrNull(); val k = p[1].toIntOrNull(); if (b != null && k != null) m[b] = k }
        }
        return m
    }

    fun save(c: Context, device: String, m: Map<Int, Int>) {
        prefs(c).edit().putString("map:$device", m.entries.joinToString(",") { "${it.key}:${it.value}" }).apply()
    }

    /** keycode -> bit, with the fixed extras (D-pad keys, triggers) when the user did not take those keys */
    fun invert(m: Map<Int, Int>): Map<Int, Int> {
        val r = HashMap<Int, Int>()
        m.forEach { (bit, key) -> r[key] = bit }
        fun extra(k: Int, b: Int) { if (!r.containsKey(k)) r[k] = b }
        extra(KeyEvent.KEYCODE_DPAD_UP, UP); extra(KeyEvent.KEYCODE_DPAD_DOWN, DOWN)
        extra(KeyEvent.KEYCODE_DPAD_LEFT, LEFT); extra(KeyEvent.KEYCODE_DPAD_RIGHT, RIGHT)
        extra(KeyEvent.KEYCODE_BUTTON_L2, L); extra(KeyEvent.KEYCODE_BUTTON_R2, R)
        return r
    }

    fun isPadSource(src: Int) = (src and InputDevice.SOURCE_GAMEPAD) == InputDevice.SOURCE_GAMEPAD ||
        (src and InputDevice.SOURCE_JOYSTICK) == InputDevice.SOURCE_JOYSTICK

    fun devices(): List<InputDevice> = InputDevice.getDeviceIds().toList().mapNotNull { InputDevice.getDevice(it) }
        .filter { !it.isVirtual && isPadSource(it.sources) }

    fun hasGamepad() = devices().isNotEmpty()

    fun keyName(code: Int) = KeyEvent.keyCodeToString(code).removePrefix("KEYCODE_")
}

/** Turns gamepad key / axis events into the GBA button mask. */
class PadInput(private val ctx: Context) {
    private val held = HashMap<Long, Int>()
    private val axis = HashMap<Int, Int>()
    private val maps = HashMap<Int, Map<Int, Int>>()
    var mask = 0
        private set

    fun reload() { maps.clear() }
    fun clear() { held.clear(); axis.clear(); mask = 0 }

    private fun mapFor(d: InputDevice?): Map<Int, Int> = maps.getOrPut(d?.id ?: -1) {
        GamepadMap.invert(GamepadMap.load(ctx, d?.name ?: "default"))
    }

    private fun recompute() {
        var m = 0
        held.values.forEach { m = m or (1 shl it) }
        axis.values.forEach { m = m or it }
        mask = m
    }

    /** true when the key is a mapped button (consumed) */
    fun onKey(e: KeyEvent): Boolean {
        val bit = mapFor(e.device)[e.keyCode] ?: return false
        val k = (e.deviceId.toLong() shl 32) or e.keyCode.toLong()
        if (e.action == KeyEvent.ACTION_DOWN) held[k] = bit else if (e.action == KeyEvent.ACTION_UP) held.remove(k)
        recompute()
        return true
    }

    fun onMotion(e: MotionEvent) {
        val x = e.getAxisValue(MotionEvent.AXIS_X); val y = e.getAxisValue(MotionEvent.AXIS_Y)
        val hx = e.getAxisValue(MotionEvent.AXIS_HAT_X); val hy = e.getAxisValue(MotionEvent.AXIS_HAT_Y)
        var b = 0
        if (hx < -0.5f || x < -0.5f) b = b or (1 shl GamepadMap.LEFT)
        if (hx > 0.5f || x > 0.5f) b = b or (1 shl GamepadMap.RIGHT)
        if (hy < -0.5f || y < -0.5f) b = b or (1 shl GamepadMap.UP)
        if (hy > 0.5f || y > 0.5f) b = b or (1 shl GamepadMap.DOWN)
        axis[e.deviceId] = b
        recompute()
    }

    fun comboMenu(): Boolean {
        val c = (1 shl GamepadMap.SELECT) or (1 shl GamepadMap.START)
        return (mask and c) == c
    }
}
