package io.pixeltether.room

import android.content.Context
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent
import org.json.JSONObject
import kotlin.math.hypot
import kotlin.math.round
import kotlin.math.roundToInt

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
    fun clear() { held.clear(); axis.clear(); mask = 0; leftX = 0f; leftY = 0f; rightX = 0f; rightY = 0f }

    /** N64: the sticks are sticks (and the left one no D-pad) */
    var sticks = false
    var leftX = 0f; private set
    var leftY = 0f; private set
    var rightX = 0f; private set
    var rightY = 0f; private set

    /** PS1, N64: the L2 / R2 triggers are game buttons of their own (bits 12 / 13) instead of copies of L / R */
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
        var x = e.getAxisValue(MotionEvent.AXIS_X); var y = e.getAxisValue(MotionEvent.AXIS_Y)
        val hx = e.getAxisValue(MotionEvent.AXIS_HAT_X); val hy = e.getAxisValue(MotionEvent.AXIS_HAT_Y)
        var b = 0
        if (sticks) {
            leftX = x; leftY = y; x = 0f; y = 0f
            val useZ = e.device?.let { it.getMotionRange(MotionEvent.AXIS_Z, e.source) != null || it.getMotionRange(MotionEvent.AXIS_RZ, e.source) != null } ?: true
            rightX = e.getAxisValue(if (useZ) MotionEvent.AXIS_Z else MotionEvent.AXIS_RX)
            rightY = e.getAxisValue(if (useZ) MotionEvent.AXIS_RZ else MotionEvent.AXIS_RY)
            // triggers that only are axes
            if (maxOf(e.getAxisValue(MotionEvent.AXIS_LTRIGGER), e.getAxisValue(MotionEvent.AXIS_BRAKE)) > 0.5f) b = b or (1 shl GamepadMap.L2)
            if (maxOf(e.getAxisValue(MotionEvent.AXIS_RTRIGGER), e.getAxisValue(MotionEvent.AXIS_GAS)) > 0.5f) b = b or (1 shl GamepadMap.R2)
        }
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

/**
 * GameCube 8-byte pad encoding matching the Melee room transport (native/netplay_session.h `Pad` bit layout):
 *   bytes 0..1 : u16 buttons (big-endian wire order matching pth_proto.h / ptlock.c):
 *                  bit 0 LEFT, bit 1 RIGHT, bit 2 DOWN, bit 3 UP, bit 4 Z, bit 5 R, bit 6 L,
 *                  bit 8 A, bit 9 B, bit 10 X, bit 11 Y, bit 12 START
 *   byte  2    : main stick X  (0..255, centre 128; 0 = left, 255 = right)
 *   byte  3    : main stick Y  (0..255, centre 128; 0 = down, 255 = up)
 *   byte  4    : C-stick X     (0..255, centre 128; 0 = left, 255 = right)
 *   byte  5    : C-stick Y     (0..255, centre 128; 0 = down, 255 = up)
 *   byte  6    : L trigger     (0..255)
 *   byte  7    : R trigger     (0..255)
 */
object GameCubePad {
    const val PAD_BYTES = 8
    const val STICK_CENTER = 128
    const val FULL_TRIGGER_THRESHOLD = 230

    const val BIT_LEFT = 0
    const val BIT_RIGHT = 1
    const val BIT_DOWN = 2
    const val BIT_UP = 3
    const val BIT_Z = 4
    const val BIT_R = 5
    const val BIT_L = 6
    const val BIT_A = 8
    const val BIT_B = 9
    const val BIT_X = 10
    const val BIT_Y = 11
    const val BIT_START = 12

    const val MASK_LEFT = 1 shl BIT_LEFT
    const val MASK_RIGHT = 1 shl BIT_RIGHT
    const val MASK_DOWN = 1 shl BIT_DOWN
    const val MASK_UP = 1 shl BIT_UP
    const val MASK_Z = 1 shl BIT_Z
    const val MASK_R = 1 shl BIT_R
    const val MASK_L = 1 shl BIT_L
    const val MASK_A = 1 shl BIT_A
    const val MASK_B = 1 shl BIT_B
    const val MASK_X = 1 shl BIT_X
    const val MASK_Y = 1 shl BIT_Y
    const val MASK_START = 1 shl BIT_START
    const val VALID_BUTTON_MASK = 0x1F7F

    data class State(
        val buttons: Int = 0,
        val stickX: Int = STICK_CENTER,
        val stickY: Int = STICK_CENTER,
        val cstickX: Int = STICK_CENTER,
        val cstickY: Int = STICK_CENTER,
        val triggerL: Int = 0,
        val triggerR: Int = 0,
    )

    fun neutralBytes(): ByteArray = encode(0, STICK_CENTER, STICK_CENTER, STICK_CENTER, STICK_CENTER, 0, 0)

    fun encode(
        buttons: Int,
        stickX: Int,
        stickY: Int,
        cstickX: Int,
        cstickY: Int,
        triggerL: Int,
        triggerR: Int,
        out: ByteArray = ByteArray(PAD_BYTES),
    ): ByteArray {
        // Wire format of the Melee room transport (melee native/netplay_room.cpp encode_room_pad): buttons
        // little-endian, sticks as signed bytes around 0 (PADStatus s8). This class keeps 0..255 / centre 128
        // internally and converts here.
        val b = buttons and VALID_BUTTON_MASK
        out[0] = (b and 0xFF).toByte()
        out[1] = ((b ushr 8) and 0xFF).toByte()
        out[2] = (stickX.coerceIn(0, 255) - STICK_CENTER).toByte()
        out[3] = (stickY.coerceIn(0, 255) - STICK_CENTER).toByte()
        out[4] = (cstickX.coerceIn(0, 255) - STICK_CENTER).toByte()
        out[5] = (cstickY.coerceIn(0, 255) - STICK_CENTER).toByte()
        out[6] = triggerL.coerceIn(0, 255).toByte()
        out[7] = triggerR.coerceIn(0, 255).toByte()
        return out
    }

    fun encode(state: State, out: ByteArray = ByteArray(PAD_BYTES)): ByteArray =
        encode(state.buttons, state.stickX, state.stickY, state.cstickX, state.cstickY, state.triggerL, state.triggerR, out)

    fun decode(raw: ByteArray): State {
        require(raw.size >= PAD_BYTES) { "GameCube pad requires $PAD_BYTES bytes" }
        val buttons = ((raw[0].toInt() and 0xFF) or ((raw[1].toInt() and 0xFF) shl 8)) and VALID_BUTTON_MASK
        return State(
            buttons = buttons,
            stickX = raw[2].toInt() + STICK_CENTER,           // signed byte -128..127 -> 0..255
            stickY = raw[3].toInt() + STICK_CENTER,
            cstickX = raw[4].toInt() + STICK_CENTER,
            cstickY = raw[5].toInt() + STICK_CENTER,
            triggerL = raw[6].toInt() and 0xFF,
            triggerR = raw[7].toInt() and 0xFF,
        )
    }

    /** Normalized GameCube axis in -1..1 (right/up positive) -> byte 0..255 with exact centre 128. */
    fun axisToByte(v: Float): Int {
        if (!v.isFinite()) return STICK_CENTER
        val clamped = v.coerceIn(-1f, 1f)
        if (clamped == 0f) return STICK_CENTER
        return if (clamped < 0f) {
            (STICK_CENTER + clamped * 128f).roundToInt().coerceIn(0, 255)
        } else {
            (STICK_CENTER + clamped * 127f).roundToInt().coerceIn(0, 255)
        }
    }

    /** Radial deadzone matching ui/melee_menu.py stick_process (deadzone in 0..30 percent). */
    fun applyDeadzone(x: Float, y: Float, deadzonePct: Int): Pair<Float, Float> {
        val fx = if (x.isFinite()) x.coerceIn(-1f, 1f) else 0f
        val fy = if (y.isFinite()) y.coerceIn(-1f, 1f) else 0f
        val mag = hypot(fx.toDouble(), fy.toDouble()).toFloat()
        val dz = deadzonePct.coerceIn(0, 30) / 100f
        if (mag <= dz || mag <= 0f) return 0f to 0f
        val scaled = ((mag - dz) / (1f - dz).coerceAtLeast(0.01f)).coerceIn(0f, 1f)
        return ((fx / mag) * scaled) to ((fy / mag) * scaled)
    }

    /** Normalized analog trigger 0..1 -> byte 0..255. */
    fun triggerToByte(v: Float): Int =
        if (!v.isFinite()) 0 else (v.coerceIn(0f, 1f) * 255f).roundToInt().coerceIn(0, 255)

    /**
     * Standard Android gamepad keycode -> GameCube bit index (-1 when unmapped):
     *   A south, B east, X west, Y north, R1 Z, L2/R2 L/R, D-pad, Start.
     */
    fun mapPhysicalKey(keyCode: Int): Int = when (keyCode) {
        KeyEvent.KEYCODE_BUTTON_A -> BIT_A
        KeyEvent.KEYCODE_BUTTON_B -> BIT_B
        KeyEvent.KEYCODE_BUTTON_X -> BIT_X
        KeyEvent.KEYCODE_BUTTON_Y -> BIT_Y
        KeyEvent.KEYCODE_BUTTON_R1 -> BIT_Z
        KeyEvent.KEYCODE_BUTTON_L2 -> BIT_L
        KeyEvent.KEYCODE_BUTTON_R2 -> BIT_R
        KeyEvent.KEYCODE_BUTTON_START -> BIT_START
        KeyEvent.KEYCODE_DPAD_UP -> BIT_UP
        KeyEvent.KEYCODE_DPAD_DOWN -> BIT_DOWN
        KeyEvent.KEYCODE_DPAD_LEFT -> BIT_LEFT
        KeyEvent.KEYCODE_DPAD_RIGHT -> BIT_RIGHT
        else -> -1
    }

    /**
     * Pure combiner from physical Android button mask + raw Android axes (Y down-positive) into a GameCube [State].
     * Left stick -> main stick, right stick -> C-stick, L2/R2 analog -> L/R triggers (full pull sets digital bit).
     */
    fun fromPhysical(
        buttonMask: Int,
        leftX: Float,
        leftY: Float,
        rightX: Float,
        rightY: Float,
        lTrigger: Float,
        rTrigger: Float,
        hatX: Float = 0f,
        hatY: Float = 0f,
        deadzonePct: Int = MeleeSettings.DEFAULT_DEADZONE,
        hasAnalogL: Boolean = true,
        hasAnalogR: Boolean = true,
    ): State {
        var btns = buttonMask and VALID_BUTTON_MASK
        if (hatX < -0.5f) btns = btns or MASK_LEFT
        if (hatX > 0.5f) btns = btns or MASK_RIGHT
        if (hatY < -0.5f) btns = btns or MASK_UP
        if (hatY > 0.5f) btns = btns or MASK_DOWN

        val (lx, lyDown) = applyDeadzone(leftX, leftY, deadzonePct)
        val (rx, ryDown) = applyDeadzone(rightX, rightY, deadzonePct)
        // Android stick Y is +down; GameCube stick Y is +up.
        val sx = axisToByte(lx)
        val sy = axisToByte(-lyDown)
        val cx = axisToByte(rx)
        val cy = axisToByte(-ryDown)

        val lVal: Int
        if (hasAnalogL) {
            lVal = triggerToByte(lTrigger)
            btns = if (lVal >= FULL_TRIGGER_THRESHOLD) (btns or MASK_L) else (btns and MASK_L.inv())
        } else {
            lVal = if ((btns and MASK_L) != 0) 255 else 0
        }

        val rVal: Int
        if (hasAnalogR) {
            rVal = triggerToByte(rTrigger)
            btns = if (rVal >= FULL_TRIGGER_THRESHOLD) (btns or MASK_R) else (btns and MASK_R.inv())
        } else {
            rVal = if ((btns and MASK_R) != 0) 255 else 0
        }

        return State(btns, sx, sy, cx, cy, lVal, rVal)
    }
}

/** Tracks physical Android gamepad keys and axes and encodes them into the 8-byte GameCube pad. */
class GameCubePhysicalInput {
    var deadzonePct: Int = MeleeSettings.DEFAULT_DEADZONE
    private val held = HashMap<Long, Int>()
    private var leftX = 0f
    private var leftY = 0f
    private var rightX = 0f
    private var rightY = 0f
    private var lTrigger = 0f
    private var rTrigger = 0f
    private var hatX = 0f
    private var hatY = 0f
    private var hasAnalogL = false
    private var hasAnalogR = false
    private var selectHeld = false
    private var startHeld = false
    private val encoded = GameCubePad.neutralBytes()

    fun clear() {
        held.clear()
        leftX = 0f; leftY = 0f; rightX = 0f; rightY = 0f
        lTrigger = 0f; rTrigger = 0f; hatX = 0f; hatY = 0f
        hasAnalogL = false; hasAnalogR = false
        selectHeld = false; startHeld = false
        GameCubePad.encode(0, GameCubePad.STICK_CENTER, GameCubePad.STICK_CENTER,
            GameCubePad.STICK_CENTER, GameCubePad.STICK_CENTER, 0, 0, encoded)
    }

    fun comboMenu(): Boolean = selectHeld && startHeld

    fun bytes(): ByteArray = encoded.copyOf()

    private fun detectAnalogTriggers(device: InputDevice?) {
        if (device == null) return
        if (device.getMotionRange(MotionEvent.AXIS_LTRIGGER, InputDevice.SOURCE_JOYSTICK) != null ||
            device.getMotionRange(MotionEvent.AXIS_BRAKE, InputDevice.SOURCE_JOYSTICK) != null) {
            hasAnalogL = true
        }
        if (device.getMotionRange(MotionEvent.AXIS_RTRIGGER, InputDevice.SOURCE_JOYSTICK) != null ||
            device.getMotionRange(MotionEvent.AXIS_GAS, InputDevice.SOURCE_JOYSTICK) != null) {
            hasAnalogR = true
        }
    }

    fun onKey(e: KeyEvent): Boolean {
        if (e.keyCode == KeyEvent.KEYCODE_BUTTON_SELECT) {
            selectHeld = e.action == KeyEvent.ACTION_DOWN
            return true
        }
        val bit = GameCubePad.mapPhysicalKey(e.keyCode)
        if (bit < 0) return false
        detectAnalogTriggers(e.device)
        if (bit == GameCubePad.BIT_START) {
            startHeld = e.action == KeyEvent.ACTION_DOWN
        }
        val k = (e.deviceId.toLong() shl 32) or e.keyCode.toLong()
        if (e.action == KeyEvent.ACTION_DOWN) held[k] = bit
        else if (e.action == KeyEvent.ACTION_UP) held.remove(k)
        recompute()
        return true
    }

    fun onMotion(e: MotionEvent) {
        detectAnalogTriggers(e.device)
        leftX = e.getAxisValue(MotionEvent.AXIS_X)
        leftY = e.getAxisValue(MotionEvent.AXIS_Y)
        val dev = e.device
        val useZ = dev == null || dev.getMotionRange(MotionEvent.AXIS_Z, e.source) != null ||
            dev.getMotionRange(MotionEvent.AXIS_RZ, e.source) != null
        rightX = e.getAxisValue(if (useZ) MotionEvent.AXIS_Z else MotionEvent.AXIS_RX)
        rightY = e.getAxisValue(if (useZ) MotionEvent.AXIS_RZ else MotionEvent.AXIS_RY)
        hatX = e.getAxisValue(MotionEvent.AXIS_HAT_X)
        hatY = e.getAxisValue(MotionEvent.AXIS_HAT_Y)
        val lt = maxOf(e.getAxisValue(MotionEvent.AXIS_LTRIGGER), e.getAxisValue(MotionEvent.AXIS_BRAKE))
        val rt = maxOf(e.getAxisValue(MotionEvent.AXIS_RTRIGGER), e.getAxisValue(MotionEvent.AXIS_GAS))
        if (lt > 0.01f) hasAnalogL = true
        if (rt > 0.01f) hasAnalogR = true
        lTrigger = lt
        rTrigger = rt
        recompute()
    }

    private fun recompute() {
        var mask = 0
        for (bit in held.values) mask = mask or (1 shl bit)
        val st = GameCubePad.fromPhysical(
            buttonMask = mask,
            leftX = leftX,
            leftY = leftY,
            rightX = rightX,
            rightY = rightY,
            lTrigger = lTrigger,
            rTrigger = rTrigger,
            hatX = hatX,
            hatY = hatY,
            deadzonePct = deadzonePct,
            hasAnalogL = hasAnalogL,
            hasAnalogR = hasAnalogR,
        )
        GameCubePad.encode(st, encoded)
    }
}

/** Shape / hit-test role of an on-screen control. */
enum class PadControlKind { DPAD, FACE, SHOULDER, META, STICK, CSTICK, TRIGGER }

/** Static descriptor of one on-screen control for a given [Sys] or native layout profile. */
data class PadControlSpec(
    val id: String,
    val kind: PadControlKind,
    val bit: Int,
    val label: String,
    val optional: Boolean = false,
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

/** Editable layout for a specific ([layoutId], [landscape]) pair. */
data class PadLayout(
    val sys: Sys,
    val landscape: Boolean,
    var preset: PadPreset,
    val items: MutableList<PadItem>,
    val layoutId: String = sys.id,
) {
    fun item(id: String): PadItem? = items.firstOrNull { it.id == id }
    fun deepCopy(): PadLayout = PadLayout(sys, landscape, preset, items.mapTo(ArrayList(items.size)) { it.copy() }, layoutId)
}

/**
 * Per-system (and per-native-layout, e.g. "gamecube"), per-orientation on-screen control layouts and global opacity.
 * Layouts are persisted as JSON in SharedPreferences ("controls") using normalized coordinates (0..1)
 * and per-control scale multipliers so they adapt cleanly across screen sizes and aspect ratios.
 */
object PadLayouts {
    const val LAYOUT_GAMECUBE = "gamecube"
    const val MIN_SCALE = 0.5f
    const val MAX_SCALE = 2.0f
    const val MIN_OPACITY = 0.15f
    const val MAX_OPACITY = 1.0f
    const val DEFAULT_OPACITY = 0.75f
    private const val PREF_OPACITY = "pad_opacity"

    private fun prefs(c: Context) = c.getSharedPreferences("controls", Context.MODE_PRIVATE)
    private fun key(layoutId: String, landscape: Boolean) = "pad_layout:$layoutId:${if (landscape) "land" else "port"}"
    private fun dpadKey(layoutId: String) = "pad_show_dpad:$layoutId"

    /** Optional D-pad visibility for native layouts that hide it by default (GameCube: false by default). */
    fun showDpad(c: Context, layoutId: String): Boolean =
        if (layoutId == LAYOUT_GAMECUBE) prefs(c).getBoolean(dpadKey(layoutId), false) else true

    fun setShowDpad(c: Context, layoutId: String, show: Boolean) {
        prefs(c).edit().putBoolean(dpadKey(layoutId), show).apply()
    }

    /** GameCube on-screen controller specs: main stick, smaller C-stick, big A, B/X/Y, Z, analog L/R, Start, optional D-pad. */
    fun gcSpecs(includeDpad: Boolean = true): List<PadControlSpec> {
        val out = ArrayList<PadControlSpec>(11)
        out += PadControlSpec("stick", PadControlKind.STICK, -1, "L")
        out += PadControlSpec("cstick", PadControlKind.CSTICK, -1, "C")
        out += PadControlSpec("a", PadControlKind.FACE, GameCubePad.BIT_A, "A")
        out += PadControlSpec("b", PadControlKind.FACE, GameCubePad.BIT_B, "B")
        out += PadControlSpec("x", PadControlKind.FACE, GameCubePad.BIT_X, "X")
        out += PadControlSpec("y", PadControlKind.FACE, GameCubePad.BIT_Y, "Y")
        out += PadControlSpec("z", PadControlKind.SHOULDER, GameCubePad.BIT_Z, "Z")
        out += PadControlSpec("l", PadControlKind.TRIGGER, GameCubePad.BIT_L, "L")
        out += PadControlSpec("r", PadControlKind.TRIGGER, GameCubePad.BIT_R, "R")
        out += PadControlSpec("start", PadControlKind.META, GameCubePad.BIT_START, "START")
        if (includeDpad) out += PadControlSpec("dpad", PadControlKind.DPAD, -1, "", optional = true)
        return out
    }

    /** All on-screen controls belonging to [sys] in display order. */
    fun specs(sys: Sys): List<PadControlSpec> {
        val out = ArrayList<PadControlSpec>(sys.buttons.size + 3)
        if (sys.hasStick) out += PadControlSpec("stick", PadControlKind.STICK, -1, "L")
        out += PadControlSpec("dpad", PadControlKind.DPAD, -1, "")
        for (b in sys.buttons) {
            val kind = if (b.slot >= 10) PadControlKind.SHOULDER else PadControlKind.FACE
            out += PadControlSpec(b.id, kind, b.bit, b.label)
        }
        if (sys != Sys.N64) out += PadControlSpec("select", PadControlKind.META, GamepadMap.SELECT, sys.selectLabel)
        out += PadControlSpec("start", PadControlKind.META, GamepadMap.START, "START")
        return out
    }

    fun specsFor(layoutId: String?, sys: Sys, includeDpad: Boolean = true): List<PadControlSpec> =
        if (layoutId == LAYOUT_GAMECUBE) gcSpecs(includeDpad) else specs(sys)

    fun opacity(c: Context): Float =
        prefs(c).getFloat(PREF_OPACITY, DEFAULT_OPACITY).let {
            if (it.isFinite()) it.coerceIn(MIN_OPACITY, MAX_OPACITY) else DEFAULT_OPACITY
        }

    fun setOpacity(c: Context, value: Float) {
        val clamped = if (value.isFinite()) value.coerceIn(MIN_OPACITY, MAX_OPACITY) else DEFAULT_OPACITY
        prefs(c).edit().putFloat(PREF_OPACITY, clamped).apply()
    }

    fun load(c: Context, sys: Sys, landscape: Boolean): PadLayout = loadProfile(c, sys.id, sys, landscape)

    fun loadProfile(c: Context, layoutId: String, sys: Sys, landscape: Boolean): PadLayout {
        val raw = prefs(c).getString(key(layoutId, landscape), null)
        return if (raw.isNullOrBlank()) presetProfile(layoutId, sys, landscape, PadPreset.DEFAULT)
        else fromJsonProfile(layoutId, sys, landscape, raw)
    }

    fun save(c: Context, layout: PadLayout) {
        prefs(c).edit().putString(key(layout.layoutId, layout.landscape), toJson(layout)).apply()
    }

    /** Resets the layout for ([sys], [landscape]) and global opacity back to defaults. */
    fun reset(c: Context, sys: Sys, landscape: Boolean): PadLayout = resetProfile(c, sys.id, sys, landscape)

    fun resetProfile(c: Context, layoutId: String, sys: Sys, landscape: Boolean): PadLayout {
        val ed = prefs(c).edit().remove(key(layoutId, landscape)).putFloat(PREF_OPACITY, DEFAULT_OPACITY)
        if (layoutId == LAYOUT_GAMECUBE) ed.remove(dpadKey(layoutId))
        ed.apply()
        return presetProfile(layoutId, sys, landscape, PadPreset.DEFAULT)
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

    fun fromJson(sys: Sys, landscape: Boolean, raw: String): PadLayout =
        fromJsonProfile(sys.id, sys, landscape, raw)

    fun fromJsonProfile(layoutId: String, sys: Sys, landscape: Boolean, raw: String): PadLayout {
        val fallback = presetProfile(layoutId, sys, landscape, PadPreset.DEFAULT)
        return try {
            val root = JSONObject(raw)
            val p = PadPreset.of(root.optString("preset", PadPreset.DEFAULT.id))
            val btns = root.optJSONObject("buttons") ?: return fallback
            val base = if (p != PadPreset.CUSTOM) presetProfile(layoutId, sys, landscape, p) else fallback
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
            PadLayout(sys, landscape, p, out, layoutId)
        } catch (_: Exception) {
            fallback
        }
    }

    fun presetProfile(layoutId: String, sys: Sys, landscape: Boolean, preset: PadPreset): PadLayout =
        if (layoutId == LAYOUT_GAMECUBE) gcPreset(landscape, preset) else preset(sys, landscape, preset)

    /** GameCube preset: main analog stick, smaller C-stick, big A, B/X/Y crescent, Z, analog L/R triggers, Start, optional D-pad. */
    fun gcPreset(landscape: Boolean, preset: PadPreset): PadLayout {
        val actual = if (preset == PadPreset.CUSTOM) PadPreset.DEFAULT else preset
        val k = if (actual == PadPreset.COMPACT) 0.84f else 1.0f
        val flip = actual == PadPreset.LEFT_HANDED
        fun fx(x: Float) = if (flip) 1f - x else x
        val pos = HashMap<String, PadItem>()
        fun put(id: String, x: Float, y: Float, s: Float) { pos[id] = PadItem(id, x, y, s) }
        if (landscape) {
            put("l", 0.10f, 0.13f, 0.85f * k)
            put("r", 0.90f, 0.13f, 0.85f * k)
            put("z", fx(0.91f), 0.28f, 0.66f * k)
            put("stick", fx(0.14f), 0.62f, 0.95f * k)
            put("dpad", fx(0.28f), 0.85f, 0.62f * k)
            put("cstick", fx(0.61f), 0.84f, 0.72f * k)
            put("a", fx(0.82f), 0.66f, 1.00f * k)
            put("b", fx(0.705f), 0.75f, 0.68f * k)
            put("x", fx(0.935f), 0.56f, 0.68f * k)
            put("y", fx(0.81f), 0.42f, 0.68f * k)
            put("start", 0.48f, 0.92f, 0.72f * k)
        } else {
            put("l", 0.14f, 0.60f, 0.85f * k)
            put("r", 0.86f, 0.60f, 0.85f * k)
            put("z", fx(0.86f), 0.665f, 0.68f * k)
            put("stick", fx(0.18f), 0.76f, 0.95f * k)
            put("dpad", fx(0.26f), 0.91f, 0.65f * k)
            put("cstick", fx(0.62f), 0.91f, 0.72f * k)
            put("a", fx(0.81f), 0.785f, 1.02f * k)
            put("b", fx(0.65f), 0.825f, 0.72f * k)
            put("x", fx(0.93f), 0.755f, 0.70f * k)
            put("y", fx(0.79f), 0.705f, 0.70f * k)
            put("start", 0.44f, 0.955f, 0.72f * k)
        }
        val items = ArrayList<PadItem>()
        for (spec in gcSpecs(includeDpad = true)) {
            items += pos[spec.id] ?: PadItem(spec.id, 0.5f, 0.5f, 1.0f)
        }
        return PadLayout(Sys.GENERIC, landscape, actual, items, LAYOUT_GAMECUBE)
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
        if (sys == Sys.N64) n64Positions(landscape, actual, ::put)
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

    /** N64: the stick under the left thumb with the D-pad below it; A, B and the C diamond on the right; Z and L on the left edge. */
    private fun n64Positions(landscape: Boolean, preset: PadPreset, put: (String, Float, Float, Float) -> Unit) {
        val k = if (preset == PadPreset.COMPACT) 0.85f else 1f
        val flip = preset == PadPreset.LEFT_HANDED
        fun fx(x: Float) = if (flip) 1f - x else x
        fun c(x: Float, y: Float, dx: Float, dy: Float, s: Float) {
            put("cu", fx(x), y - dy, s); put("cd", fx(x), y + dy, s)
            put("cl", fx(x) - dx, y, s); put("cr", fx(x) + dx, y, s)
        }
        if (landscape) {
            put("stick", fx(0.13f), 0.58f, 0.95f * k); put("dpad", fx(0.26f), 0.86f, 0.55f * k)
            put("l", fx(0.10f), 0.08f, 0.65f * k); put("z", fx(0.10f), 0.24f, 0.85f * k); put("r", fx(0.90f), 0.09f, 0.80f * k)
            c(0.86f, 0.36f, 0.055f, 0.115f, 0.52f * k)
            put("a", fx(0.885f), 0.76f, 0.95f * k); put("b", fx(0.755f), 0.66f, 0.85f * k)
            put("start", 0.48f, 0.92f, 0.72f * k)
        } else {
            put("stick", fx(0.19f), 0.765f, 1.00f * k); put("dpad", fx(0.27f), 0.885f, 0.62f * k)
            put("l", fx(0.18f), 0.60f, 0.65f * k); put("z", fx(0.18f), 0.645f, 0.90f * k); put("r", fx(0.82f), 0.60f, 0.90f * k)
            c(0.82f, 0.70f, 0.08f, 0.034f, 0.62f * k)
            put("a", fx(0.86f), 0.835f, 1.05f * k); put("b", fx(0.67f), 0.80f, 0.90f * k)
            put("start", 0.50f, 0.955f, 0.85f * k)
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
        Sys.GENERIC -> "Game"
    }

    fun shortLayoutName(layoutId: String?, sys: Sys): String =
        if (layoutId == LAYOUT_GAMECUBE) "GameCube" else shortSysName(sys)

    fun controlName(c: Context, sys: Sys, id: String): String = controlNameFor(c, sys.id, sys, id)

    fun controlNameFor(c: Context, layoutId: String?, sys: Sys, id: String): String = when (id) {
        "dpad" -> c.getString(R.string.pad_ctrl_dpad)
        "stick" -> c.getString(R.string.pad_ctrl_stick)
        "cstick" -> c.getString(R.string.pad_ctrl_cstick)
        "start" -> c.getString(R.string.gba_start)
        "select" -> if (sys == Sys.NEOGEO) c.getString(R.string.pad_ctrl_coin) else c.getString(R.string.gba_select)
        else -> specsFor(layoutId, sys, includeDpad = true).firstOrNull { it.id == id }?.label ?: id.uppercase()
    }

    fun presetName(c: Context, p: PadPreset): String = when (p) {
        PadPreset.DEFAULT -> c.getString(R.string.pad_preset_default)
        PadPreset.COMPACT -> c.getString(R.string.pad_preset_compact)
        PadPreset.LEFT_HANDED -> c.getString(R.string.pad_preset_left)
        PadPreset.CUSTOM -> c.getString(R.string.pad_preset_custom)
    }
}
