package io.pixeltether.room

import android.content.Context
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent
import org.json.JSONObject
import kotlin.math.round

/** GBA pad bits (libretro joypad ids) and the per-gamepad key assignment. */
object GamepadMap {
    const val B = 0; const val SELECT = 2; const val START = 3
    const val UP = 4; const val DOWN = 5; const val LEFT = 6; const val RIGHT = 7
    const val A = 8; const val X = 9; const val Y = 1; const val L = 10; const val R = 11
    /** PS1 triggers (libretro L2 / R2); R3 (15) is the PS1 link key, never an on-screen button */
    const val L2 = 12; const val R2 = 13; const val R3 = 15

    val BITS = intArrayOf(A, B, X, Y, L, R, START, SELECT, UP, DOWN, LEFT, RIGHT)

    /** Shortcuts (not GBA buttons; unassigned until the user picks a key): only act while the phone is the last
     *  player in the room (fast forward, save / load state). Stored in the same map as the buttons. */
    const val HK_FF = 100; const val HK_SAVE = 101; const val HK_LOAD = 102
    val HOTKEYS = intArrayOf(HK_FF, HK_SAVE, HK_LOAD)
    val HOTKEY_LABELS = intArrayOf(io.pixeltether.room.R.string.hk_ff, io.pixeltether.room.R.string.hk_save,
        io.pixeltether.room.R.string.hk_load)
    fun isHotkey(bit: Int) = bit >= 100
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
    @Volatile var mask = 0
        private set
    /** a shortcut key (GamepadMap.HK_*) went down */
    var onHotkey: ((Int) -> Unit)? = null

    fun reload() { maps.clear() }
    fun clear() { held.clear(); axis.clear(); mask = 0 }

    /** PS1: the L2 / R2 triggers are game buttons of their own (bits 12 / 13) instead of copies of L / R */
    var triggers = false
        set(v) { field = v; maps.clear() }

    private fun mapFor(d: InputDevice?): Map<Int, Int> = maps.getOrPut(d?.id ?: -1) {
        val base = GamepadMap.load(ctx, d?.name ?: "default")
        val m = HashMap(GamepadMap.invert(base))
        if (triggers) {
            if (KeyEvent.KEYCODE_BUTTON_L2 !in base.values) m[KeyEvent.KEYCODE_BUTTON_L2] = GamepadMap.L2
            if (KeyEvent.KEYCODE_BUTTON_R2 !in base.values) m[KeyEvent.KEYCODE_BUTTON_R2] = GamepadMap.R2
        }
        m
    }

    private fun recompute() {
        var m = 0
        held.values.forEach { if (!GamepadMap.isHotkey(it)) m = m or (1 shl it) }
        axis.values.forEach { m = m or it }
        mask = m
    }

    /** true when the key is a mapped button (consumed) */
    fun onKey(e: KeyEvent): Boolean {
        val bit = mapFor(e.device)[e.keyCode] ?: return false
        if (GamepadMap.isHotkey(bit)) {
            if (e.action == KeyEvent.ACTION_DOWN && e.repeatCount == 0) onHotkey?.invoke(bit)
            return true
        }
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

/** Shape / hit-test role of an on-screen control. */
enum class PadControlKind { DPAD, FACE, SHOULDER, META }

/** Static descriptor of one on-screen control for a given [Sys]. */
data class PadControlSpec(
    val id: String,
    val kind: PadControlKind,
    val bit: Int,
    val label: String,
)

/** Named on-screen layout presets plus CUSTOM once the user moves or resizes a control. */
enum class PadPreset(val id: String) {
    DEFAULT("default"),
    COMPACT("compact"),
    LEFT_HANDED("left_handed"),
    CUSTOM("custom");

    companion object {
        val CHOICES = arrayOf(DEFAULT, COMPACT, LEFT_HANDED)
        fun of(id: String?) = values().firstOrNull { it.id == id } ?: DEFAULT
    }
}

/** Normalized center ([x], [y] in 0..1) and per-button [scale] multiplier for one control. */
data class PadItem(
    val id: String,
    var x: Float,
    var y: Float,
    var scale: Float = 1f,
)

/** Editable layout for a specific ([sys], [landscape]) pair. */
data class PadLayout(
    val sys: Sys,
    val landscape: Boolean,
    var preset: PadPreset,
    val items: MutableList<PadItem>,
) {
    fun item(id: String): PadItem? = items.firstOrNull { it.id == id }
    fun deepCopy(): PadLayout = PadLayout(sys, landscape, preset, items.mapTo(ArrayList(items.size)) { it.copy() })
}

/**
 * Per-system, per-orientation on-screen control layouts and global opacity.
 * Layouts are persisted as JSON in SharedPreferences ("controls") using normalized coordinates (0..1)
 * and per-control scale multipliers so they adapt cleanly across screen sizes and aspect ratios.
 */
object PadLayouts {
    const val MIN_SCALE = 0.5f
    const val MAX_SCALE = 2.0f
    const val MIN_OPACITY = 0.15f
    const val MAX_OPACITY = 1.0f
    const val DEFAULT_OPACITY = 0.75f
    private const val PREF_OPACITY = "pad_opacity"

    private fun prefs(c: Context) = c.getSharedPreferences("controls", Context.MODE_PRIVATE)
    private fun key(sys: Sys, landscape: Boolean) = "pad_layout:${sys.id}:${if (landscape) "land" else "port"}"

    /** All on-screen controls belonging to [sys] in display order. */
    fun specs(sys: Sys): List<PadControlSpec> {
        val out = ArrayList<PadControlSpec>(sys.buttons.size + 3)
        out += PadControlSpec("dpad", PadControlKind.DPAD, -1, "")
        for (b in sys.buttons) {
            val kind = if (b.slot >= 10) PadControlKind.SHOULDER else PadControlKind.FACE
            out += PadControlSpec(b.id, kind, b.bit, b.label)
        }
        out += PadControlSpec("select", PadControlKind.META, GamepadMap.SELECT, sys.selectLabel)
        out += PadControlSpec("start", PadControlKind.META, GamepadMap.START, "START")
        return out
    }

    fun opacity(c: Context): Float =
        prefs(c).getFloat(PREF_OPACITY, DEFAULT_OPACITY).let {
            if (it.isFinite()) it.coerceIn(MIN_OPACITY, MAX_OPACITY) else DEFAULT_OPACITY
        }

    fun setOpacity(c: Context, value: Float) {
        val clamped = if (value.isFinite()) value.coerceIn(MIN_OPACITY, MAX_OPACITY) else DEFAULT_OPACITY
        prefs(c).edit().putFloat(PREF_OPACITY, clamped).apply()
    }

    fun load(c: Context, sys: Sys, landscape: Boolean): PadLayout {
        val raw = prefs(c).getString(key(sys, landscape), null)
        return if (raw.isNullOrBlank()) preset(sys, landscape, PadPreset.DEFAULT) else fromJson(sys, landscape, raw)
    }

    fun save(c: Context, layout: PadLayout) {
        prefs(c).edit().putString(key(layout.sys, layout.landscape), toJson(layout)).apply()
    }

    /** Resets the layout for ([sys], [landscape]) and global opacity back to defaults. */
    fun reset(c: Context, sys: Sys, landscape: Boolean): PadLayout {
        prefs(c).edit().remove(key(sys, landscape)).putFloat(PREF_OPACITY, DEFAULT_OPACITY).apply()
        return preset(sys, landscape, PadPreset.DEFAULT)
    }

    private fun round4(v: Float): Double = round(v.toDouble() * 10000.0) / 10000.0

    fun toJson(layout: PadLayout): String {
        val root = JSONObject()
        root.put("version", 1)
        root.put("preset", layout.preset.id)
        val btns = JSONObject()
        for (it in layout.items) {
            val o = JSONObject()
            o.put("x", round4(it.x.coerceIn(0.02f, 0.98f)))
            o.put("y", round4(it.y.coerceIn(0.02f, 0.98f)))
            o.put("s", round4(it.scale.coerceIn(MIN_SCALE, MAX_SCALE)))
            btns.put(it.id, o)
        }
        root.put("buttons", btns)
        return root.toString()
    }

    fun fromJson(sys: Sys, landscape: Boolean, raw: String): PadLayout {
        val fallback = preset(sys, landscape, PadPreset.DEFAULT)
        return try {
            val root = JSONObject(raw)
            val p = PadPreset.of(root.optString("preset", PadPreset.DEFAULT.id))
            val btns = root.optJSONObject("buttons") ?: return fallback
            val base = if (p != PadPreset.CUSTOM) preset(sys, landscape, p) else fallback
            val out = ArrayList<PadItem>(base.items.size)
            for (def in base.items) {
                val o = btns.optJSONObject(def.id)
                if (o != null) {
                    val x = o.optDouble("x", def.x.toDouble()).toFloat()
                    val y = o.optDouble("y", def.y.toDouble()).toFloat()
                    val s = o.optDouble("s", def.scale.toDouble()).toFloat()
                    out += PadItem(
                        def.id,
                        if (x.isFinite()) x.coerceIn(0.02f, 0.98f) else def.x,
                        if (y.isFinite()) y.coerceIn(0.02f, 0.98f) else def.y,
                        if (s.isFinite()) s.coerceIn(MIN_SCALE, MAX_SCALE) else def.scale,
                    )
                } else {
                    out += def.copy()
                }
            }
            PadLayout(sys, landscape, p, out)
        } catch (_: Exception) {
            fallback
        }
    }

    fun preset(sys: Sys, landscape: Boolean, preset: PadPreset): PadLayout {
        val actual = if (preset == PadPreset.CUSTOM) PadPreset.DEFAULT else preset
        val pos = HashMap<String, PadItem>()
        fun put(id: String, x: Float, y: Float, s: Float) { pos[id] = PadItem(id, x, y, s) }
        if (landscape) {
            when (actual) {
                PadPreset.COMPACT -> {
                    put("dpad", 0.13f, 0.75f, 0.78f)
                    put("l", 0.13f, 0.42f, 0.78f)
                    put("r", 0.87f, 0.42f, 0.78f)
                    put("select", 0.42f, 0.93f, 0.68f)
                    put("start", 0.58f, 0.93f, 0.68f)
                    when (sys) {
                        Sys.SNES -> {
                            put("a", 0.93f, 0.74f, 0.68f); put("y", 0.77f, 0.74f, 0.68f)
                            put("x", 0.85f, 0.60f, 0.68f); put("b", 0.85f, 0.88f, 0.68f)
                        }
                        Sys.NEOGEO -> {
                            put("c", 0.78f, 0.60f, 0.75f); put("d", 0.91f, 0.60f, 0.75f)
                            put("a", 0.78f, 0.83f, 0.75f); put("b", 0.91f, 0.83f, 0.75f)
                        }
                        else -> {
                            put("a", 0.91f, 0.66f, 0.78f); put("b", 0.80f, 0.80f, 0.78f)
                        }
                    }
                }
                PadPreset.LEFT_HANDED -> {
                    put("dpad", 0.84f, 0.67f, 1.00f)
                    put("l", 0.16f, 0.25f, 1.00f)
                    put("r", 0.84f, 0.25f, 1.00f)
                    put("select", 0.39f, 0.90f, 0.80f)
                    put("start", 0.61f, 0.90f, 0.80f)
                    when (sys) {
                        Sys.SNES -> {
                            put("a", 0.275f, 0.66f, 0.82f); put("y", 0.085f, 0.66f, 0.82f)
                            put("x", 0.18f, 0.495f, 0.82f); put("b", 0.18f, 0.825f, 0.82f)
                        }
                        Sys.NEOGEO -> {
                            put("c", 0.10f, 0.50f, 0.90f); put("d", 0.26f, 0.50f, 0.90f)
                            put("a", 0.10f, 0.78f, 0.90f); put("b", 0.26f, 0.78f, 0.90f)
                        }
                        else -> {
                            put("a", 0.11f, 0.56f, 1.00f); put("b", 0.24f, 0.74f, 1.00f)
                        }
                    }
                }
                else -> {
                    put("dpad", 0.16f, 0.67f, 1.00f)
                    put("l", 0.16f, 0.25f, 1.00f)
                    put("r", 0.84f, 0.25f, 1.00f)
                    put("select", 0.39f, 0.90f, 0.80f)
                    put("start", 0.61f, 0.90f, 0.80f)
                    when (sys) {
                        Sys.SNES -> {
                            put("a", 0.915f, 0.66f, 0.82f); put("y", 0.725f, 0.66f, 0.82f)
                            put("x", 0.82f, 0.495f, 0.82f); put("b", 0.82f, 0.825f, 0.82f)
                        }
                        Sys.NEOGEO -> {
                            put("c", 0.74f, 0.50f, 0.90f); put("d", 0.90f, 0.50f, 0.90f)
                            put("a", 0.74f, 0.78f, 0.90f); put("b", 0.90f, 0.78f, 0.90f)
                        }
                        else -> {
                            put("a", 0.89f, 0.56f, 1.00f); put("b", 0.76f, 0.74f, 1.00f)
                        }
                    }
                }
            }
        } else {
            when (actual) {
                PadPreset.COMPACT -> {
                    put("dpad", 0.17f, 0.83f, 0.78f)
                    put("l", 0.16f, 0.70f, 0.78f)
                    put("r", 0.84f, 0.70f, 0.78f)
                    put("select", 0.38f, 0.955f, 0.72f)
                    put("start", 0.62f, 0.955f, 0.72f)
                    when (sys) {
                        Sys.SNES -> {
                            put("a", 0.92f, 0.83f, 0.70f); put("y", 0.68f, 0.83f, 0.70f)
                            put("x", 0.80f, 0.775f, 0.70f); put("b", 0.80f, 0.885f, 0.70f)
                        }
                        Sys.NEOGEO -> {
                            put("c", 0.71f, 0.77f, 0.75f); put("d", 0.89f, 0.77f, 0.75f)
                            put("a", 0.71f, 0.87f, 0.75f); put("b", 0.89f, 0.87f, 0.75f)
                        }
                        else -> {
                            put("a", 0.89f, 0.79f, 0.78f); put("b", 0.72f, 0.86f, 0.78f)
                        }
                    }
                }
                PadPreset.LEFT_HANDED -> {
                    put("dpad", 0.80f, 0.79f, 1.00f)
                    put("l", 0.18f, 0.64f, 0.95f)
                    put("r", 0.82f, 0.64f, 0.95f)
                    put("select", 0.35f, 0.94f, 0.85f)
                    put("start", 0.65f, 0.94f, 0.85f)
                    when (sys) {
                        Sys.SNES -> {
                            put("a", 0.355f, 0.79f, 0.85f); put("y", 0.085f, 0.79f, 0.85f)
                            put("x", 0.22f, 0.728f, 0.85f); put("b", 0.22f, 0.852f, 0.85f)
                        }
                        Sys.NEOGEO -> {
                            put("c", 0.12f, 0.72f, 0.90f); put("d", 0.32f, 0.72f, 0.90f)
                            put("a", 0.12f, 0.84f, 0.90f); put("b", 0.32f, 0.84f, 0.90f)
                        }
                        else -> {
                            put("a", 0.12f, 0.75f, 1.00f); put("b", 0.32f, 0.83f, 1.00f)
                        }
                    }
                }
                else -> {
                    put("dpad", 0.20f, 0.79f, 1.00f)
                    put("l", 0.18f, 0.64f, 0.95f)
                    put("r", 0.82f, 0.64f, 0.95f)
                    put("select", 0.35f, 0.94f, 0.85f)
                    put("start", 0.65f, 0.94f, 0.85f)
                    when (sys) {
                        Sys.SNES -> {
                            put("a", 0.915f, 0.79f, 0.85f); put("y", 0.645f, 0.79f, 0.85f)
                            put("x", 0.78f, 0.728f, 0.85f); put("b", 0.78f, 0.852f, 0.85f)
                        }
                        Sys.NEOGEO -> {
                            put("c", 0.68f, 0.72f, 0.90f); put("d", 0.88f, 0.72f, 0.90f)
                            put("a", 0.68f, 0.84f, 0.90f); put("b", 0.88f, 0.84f, 0.90f)
                        }
                        else -> {
                            put("a", 0.88f, 0.75f, 1.00f); put("b", 0.68f, 0.83f, 1.00f)
                        }
                    }
                }
            }
        }
        if (sys == Sys.PSX) psxPositions(landscape, actual, ::put)
        val items = ArrayList<PadItem>()
        for (spec in specs(sys)) {
            items += pos[spec.id] ?: PadItem(spec.id, 0.5f, 0.5f, 1.0f)
        }
        return PadLayout(sys, landscape, actual, items)
    }

    /** PS1: the classic diamond on the right, L1 / R1 with L2 / R2 above them. Left-handed swaps D-pad and diamond only. */
    private fun psxPositions(landscape: Boolean, preset: PadPreset, put: (String, Float, Float, Float) -> Unit) {
        val k = if (preset == PadPreset.COMPACT) 0.85f else 1f
        val flip = preset == PadPreset.LEFT_HANDED
        fun fx(x: Float) = if (flip) 1f - x else x
        if (landscape) {
            put("dpad", fx(0.16f), 0.67f, 1.00f * k)
            put("circle", fx(0.915f), 0.66f, 0.82f * k); put("square", fx(0.725f), 0.66f, 0.82f * k)
            put("triangle", fx(0.82f), 0.495f, 0.82f * k); put("cross", fx(0.82f), 0.825f, 0.82f * k)
            put("l2", 0.16f, 0.07f, 0.70f * k); put("r2", 0.84f, 0.07f, 0.70f * k)
            put("l1", 0.16f, 0.25f, 0.85f * k); put("r1", 0.84f, 0.25f, 0.85f * k)
            put("select", 0.39f, 0.90f, 0.80f * k); put("start", 0.61f, 0.90f, 0.80f * k)
        } else {
            put("dpad", fx(0.20f), 0.81f, 1.00f * k)
            put("circle", fx(0.915f), 0.81f, 0.85f * k); put("square", fx(0.645f), 0.81f, 0.85f * k)
            put("triangle", fx(0.78f), 0.748f, 0.85f * k); put("cross", fx(0.78f), 0.872f, 0.85f * k)
            put("l2", 0.18f, 0.55f, 0.80f * k); put("r2", 0.82f, 0.55f, 0.80f * k)
            put("l1", 0.18f, 0.64f, 0.95f * k); put("r1", 0.82f, 0.64f, 0.95f * k)
            put("select", 0.35f, 0.955f, 0.85f * k); put("start", 0.65f, 0.955f, 0.85f * k)
        }
    }

    fun shortSysName(sys: Sys): String = when (sys) {
        Sys.GBA -> "GBA"
        Sys.GB -> "GB/GBC"
        Sys.NES -> "NES"
        Sys.SNES -> "SNES"
        Sys.NEOGEO -> "Neo Geo"
        Sys.PSX -> "PS1"
        Sys.N64 -> "N64"
    }

    fun controlName(c: Context, sys: Sys, id: String): String = when (id) {
        "dpad" -> c.getString(R.string.pad_ctrl_dpad)
        "start" -> c.getString(R.string.gba_start)
        "select" -> if (sys == Sys.NEOGEO) c.getString(R.string.pad_ctrl_coin) else c.getString(R.string.gba_select)
        else -> specs(sys).firstOrNull { it.id == id }?.label ?: id.uppercase()
    }

    fun presetName(c: Context, p: PadPreset): String = when (p) {
        PadPreset.DEFAULT -> c.getString(R.string.pad_preset_default)
        PadPreset.COMPACT -> c.getString(R.string.pad_preset_compact)
        PadPreset.LEFT_HANDED -> c.getString(R.string.pad_preset_left)
        PadPreset.CUSTOM -> c.getString(R.string.pad_preset_custom)
    }
}
