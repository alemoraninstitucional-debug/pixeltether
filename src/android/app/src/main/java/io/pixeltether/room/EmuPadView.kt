package io.pixeltether.room

import android.content.Context
import android.content.res.Configuration
import android.graphics.Canvas
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.RectF
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import android.view.View
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Translucent on-screen controls adapted per system: D-pad, the face buttons of the system (A B / A B X Y / A B C D),
 * shoulder buttons when it has them, Start and Select (Coin on Neo Geo). Multi-touch; reports the libretro joypad mask.
 * Loads per-system, per-orientation normalized layouts and global opacity from [PadLayouts], and supports an
 * interactive edit mode (touch drag to move, two-finger pinch or slider to resize).
 * Not focusable: the game is played with the touch screen or a gamepad.
 */
open class EmuPadView @JvmOverloads constructor(c: Context, a: AttributeSet? = null) : View(c, a) {
    var onMask: ((Int) -> Unit)? = null
    /** the analog stick of a system that has one ([Sys.hasStick]): -1..1, right and down positive */
    var onStick: ((Float, Float) -> Unit)? = null
    /** Called whenever the 8-byte GameCube pad changes (when [layoutId] is [PadLayouts.LAYOUT_GAMECUBE]). */
    var onGameCubePad: ((ByteArray) -> Unit)? = null

    var sys: Sys = Sys.GBA
        set(v) {
            if (field == v && layoutId == null && layoutLoaded) return
            if (editMode && layoutLoaded && dirty) commitEdits()
            field = v
            layoutId = null
            loadFromPrefs()
            rebuildControls(width, height)
            invalidate()
            if (editMode) onEditChanged?.invoke()
        }

    /** Optional native-game layout profile id (e.g. [PadLayouts.LAYOUT_GAMECUBE]); null uses [sys]. */
    var layoutId: String? = null
        private set

    fun setLayoutProfile(id: String?) {
        if (layoutId == id && layoutLoaded) return
        if (editMode && layoutLoaded && dirty) commitEdits()
        layoutId = id
        release()
        loadFromPrefs()
        rebuildControls(width, height)
        invalidate()
        if (editMode) onEditChanged?.invoke()
    }

    val effectiveLayoutId: String get() = layoutId ?: sys.id
    val isGameCube: Boolean get() = effectiveLayoutId == PadLayouts.LAYOUT_GAMECUBE

    var showOptionalDpad: Boolean = false
        private set

    fun updateOptionalDpad(show: Boolean) {
        if (!isGameCube) return
        PadLayouts.setShowDpad(context, effectiveLayoutId, show)
        showOptionalDpad = show
        if (!show && selectedId == "dpad") selectedId = "stick"
        rebuildControls(width, height)
        invalidate()
        if (editMode) onEditChanged?.invoke()
    }

    var editMode: Boolean = false
        private set

    var selectedId: String = "dpad"
        private set

    private var mask = 0
    // GameCube analog / multi-touch state
    private var gcButtons = 0
    private var stickPtr = MotionEvent.INVALID_POINTER_ID
    private var stickX = 0f
    private var stickY = 0f
    private var cstickPtr = MotionEvent.INVALID_POINTER_ID
    private var cstickX = 0f
    private var cstickY = 0f
    private var lPtr = MotionEvent.INVALID_POINTER_ID
    private var lDownX = 0f
    private var lDownY = 0f
    private var lDragging = false
    private var lAnalog = 0
    private var lDigital = false
    private var rPtr = MotionEvent.INVALID_POINTER_ID
    private var rDownX = 0f
    private var rDownY = 0f
    private var rDragging = false
    private var rAnalog = 0
    private var rDigital = false
    private val gcPadBuf = GameCubePad.neutralBytes()
    private val lastGcPad = GameCubePad.neutralBytes()
    private var u = 10f
    private var landscape = resources.configuration.orientation == Configuration.ORIENTATION_LANDSCAPE
    private var layoutLoaded = false
    private var layout: PadLayout = PadLayouts.preset(Sys.GBA, landscape, PadPreset.DEFAULT)
    private var opacity: Float = PadLayouts.DEFAULT_OPACITY
    private var dirty = false

    private var onEditChanged: (() -> Unit)? = null
    private var onEditOrientationChanged: ((Boolean) -> Unit)? = null

    private var dragPointerId = MotionEvent.INVALID_POINTER_ID
    private var grabDx = 0f
    private var grabDy = 0f
    private var pinching = false

    private class RenderedControl(
        val spec: PadControlSpec,
        val item: PadItem,
        val cx: Float,
        val cy: Float,
        val hw: Float,
        val hh: Float,
        val radius: Float,
        val rect: RectF,
    )

    private var controls: List<RenderedControl> = emptyList()

    private val fill = Paint(Paint.ANTI_ALIAS_FLAG)
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    private val txt = Paint(Paint.ANTI_ALIAS_FLAG).apply { textAlign = Paint.Align.CENTER }
    private val gridPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; strokeWidth = 1f }
    private val editOutline = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    private val selFill = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = 0x2E43D1C0 }
    private val selStroke = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; color = 0xFF43D1C0.toInt() }
    private val triggerMeterRect = RectF()

    private val scaleDetector = ScaleGestureDetector(c, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
        override fun onScale(detector: ScaleGestureDetector): Boolean {
            if (!editMode || !pinching) return false
            val item = layout.item(selectedId) ?: return false
            val factor = detector.scaleFactor
            if (!factor.isFinite() || factor <= 0f) return false
            val next = (item.scale * factor).coerceIn(PadLayouts.MIN_SCALE, PadLayouts.MAX_SCALE)
            if (abs(next - item.scale) < 0.002f) return true
            item.scale = next
            layout.preset = PadPreset.CUSTOM
            clampItemInBounds(item, width, height)
            dirty = true
            rebuildControls(width, height)
            invalidate()
            onEditChanged?.invoke()
            return true
        }
    }).apply {
        isQuickScaleEnabled = false
        isStylusScaleEnabled = false
    }

    val isLandscape: Boolean get() = landscape
    val currentPreset: PadPreset get() = layout.preset
    val padOpacity: Float get() = opacity
    fun selectedScale(): Float = layout.item(selectedId)?.scale ?: 1f
    fun specs(): List<PadControlSpec> = PadLayouts.specsFor(layoutId, sys, includeDpad = !isGameCube || showOptionalDpad)

    init {
        isFocusable = false
        val dp = resources.displayMetrics.density
        editOutline.strokeWidth = max(1.5f, 1.5f * dp)
        editOutline.color = 0x77FFFFFF
        editOutline.pathEffect = DashPathEffect(floatArrayOf(6f * dp, 5f * dp), 0f)
        selStroke.strokeWidth = max(2.5f, 3f * dp)
        loadFromPrefs()
    }

    private fun loadFromPrefs() {
        opacity = PadLayouts.opacity(context)
        showOptionalDpad = PadLayouts.showDpad(context, effectiveLayoutId)
        layout = PadLayouts.loadProfile(context, effectiveLayoutId, sys, landscape)
        layoutLoaded = true
        dirty = false
        val visibleSpecs = specs()
        if (visibleSpecs.none { it.id == selectedId }) {
            selectedId = visibleSpecs.firstOrNull()?.id ?: "dpad"
        }
    }

    /** Re-reads saved layout & global opacity from SharedPreferences (e.g., on Activity resume). */
    fun reloadLayout() {
        if (editMode) return
        landscape = if (width > 0 && height > 0) width >= height
                    else resources.configuration.orientation == Configuration.ORIENTATION_LANDSCAPE
        loadFromPrefs()
        rebuildControls(width, height)
        invalidate()
    }

    /** Enters interactive layout edit mode (touch moves/pinches buttons instead of sending inputs). */
    fun startEdit(onChanged: () -> Unit, onOrientationChanged: ((Boolean) -> Unit)? = null) {
        release()
        landscape = if (width > 0 && height > 0) width >= height
                    else resources.configuration.orientation == Configuration.ORIENTATION_LANDSCAPE
        loadFromPrefs()
        editMode = true
        onEditChanged = onChanged
        onEditOrientationChanged = onOrientationChanged
        dragPointerId = MotionEvent.INVALID_POINTER_ID
        pinching = false
        rebuildControls(width, height)
        invalidate()
        onChanged()
    }

    /** Saves any pending edits and returns to normal play mode. */
    fun stopEdit() {
        if (!editMode) return
        commitEdits()
        editMode = false
        onEditChanged = null
        onEditOrientationChanged = null
        dragPointerId = MotionEvent.INVALID_POINTER_ID
        pinching = false
        invalidate()
    }

    fun commitEdits() {
        if (dirty) {
            PadLayouts.save(context, layout)
            dirty = false
        }
        PadLayouts.setOpacity(context, opacity)
    }

    fun applyPreset(preset: PadPreset) {
        layout = PadLayouts.presetProfile(effectiveLayoutId, sys, landscape, preset)
        PadLayouts.save(context, layout)
        dirty = false
        val visibleSpecs = specs()
        if (visibleSpecs.none { it.id == selectedId }) selectedId = visibleSpecs.firstOrNull()?.id ?: "dpad"
        rebuildControls(width, height)
        invalidate()
        onEditChanged?.invoke()
    }

    fun resetToDefault() {
        layout = PadLayouts.resetProfile(context, effectiveLayoutId, sys, landscape)
        showOptionalDpad = PadLayouts.showDpad(context, effectiveLayoutId)
        opacity = PadLayouts.DEFAULT_OPACITY
        dirty = false
        val visibleSpecs = specs()
        if (visibleSpecs.none { it.id == selectedId }) selectedId = visibleSpecs.firstOrNull()?.id ?: "dpad"
        rebuildControls(width, height)
        invalidate()
        onEditChanged?.invoke()
    }

    fun selectControl(id: String) {
        if (layout.item(id) == null) return
        selectedId = id
        invalidate()
        onEditChanged?.invoke()
    }

    fun setSelectedScale(scale: Float, commit: Boolean) {
        val item = layout.item(selectedId) ?: return
        val clamped = scale.coerceIn(PadLayouts.MIN_SCALE, PadLayouts.MAX_SCALE)
        if (abs(item.scale - clamped) >= 0.001f) {
            item.scale = clamped
            layout.preset = PadPreset.CUSTOM
            clampItemInBounds(item, width, height)
            dirty = true
            rebuildControls(width, height)
            invalidate()
        }
        if (commit) commitEdits()
        onEditChanged?.invoke()
    }

    fun setPadOpacity(value: Float, commit: Boolean) {
        opacity = value.coerceIn(PadLayouts.MIN_OPACITY, PadLayouts.MAX_OPACITY)
        if (commit) PadLayouts.setOpacity(context, opacity)
        invalidate()
    }

    override fun onSizeChanged(w: Int, h: Int, ow: Int, oh: Int) {
        if (w <= 0 || h <= 0) return
        val newLand = w >= h
        if (newLand != landscape || !layoutLoaded) {
            if (editMode && layoutLoaded && dirty) commitEdits()
            landscape = newLand
            loadFromPrefs()
            rebuildControls(w, h)
            invalidate()
            if (editMode) {
                onEditOrientationChanged?.invoke(landscape)
                onEditChanged?.invoke()
            }
        } else {
            rebuildControls(w, h)
            invalidate()
        }
    }

    private fun halfExtents(kind: PadControlKind, scale: Float, unit: Float): Pair<Float, Float> = when (kind) {
        PadControlKind.DPAD -> (1.7f * unit * scale).let { it to it }
        PadControlKind.FACE -> (0.95f * unit * scale).let { it to it }
        PadControlKind.SHOULDER -> (1.7f * unit * scale) to (0.6f * unit * scale)
        PadControlKind.META -> (1.5f * unit * scale) to (0.45f * unit * scale)
        PadControlKind.STICK -> (1.55f * unit * scale).let { it to it }
        PadControlKind.CSTICK -> (1.20f * unit * scale).let { it to it }
        PadControlKind.TRIGGER -> (1.7f * unit * scale) to (0.68f * unit * scale)
    }

    private fun clampItemInBounds(item: PadItem, w: Int, h: Int) {
        if (w <= 0 || h <= 0) return
        val spec = PadLayouts.specsFor(layoutId, sys, includeDpad = true).firstOrNull { it.id == item.id } ?: return
        val unit = min(w / 12f, h / 7f)
        val (hw, hh) = halfExtents(spec.kind, item.scale, unit)
        val cx = (item.x * w).coerceIn(hw.coerceAtMost(w / 2f), (w - hw).coerceAtLeast(w / 2f))
        val cy = (item.y * h).coerceIn(hh.coerceAtMost(h / 2f), (h - hh).coerceAtLeast(h / 2f))
        item.x = cx / w
        item.y = cy / h
    }

    private fun rebuildControls(w: Int, h: Int) {
        if (w <= 0 || h <= 0) {
            controls = emptyList()
            return
        }
        u = min(w / 12f, h / 7f)
        val list = ArrayList<RenderedControl>()
        for (spec in specs()) {
            val item = layout.item(spec.id) ?: PadItem(spec.id, 0.5f, 0.5f, 1f).also { layout.items += it }
            val (hw, hh) = halfExtents(spec.kind, item.scale, u)
            val cx = (item.x * w).coerceIn(hw.coerceAtMost(w / 2f), (w - hw).coerceAtLeast(w / 2f))
            val cy = (item.y * h).coerceIn(hh.coerceAtMost(h / 2f), (h - hh).coerceAtLeast(h / 2f))
            val radius = when (spec.kind) {
                PadControlKind.DPAD, PadControlKind.FACE, PadControlKind.STICK, PadControlKind.CSTICK -> hw
                else -> 0f
            }
            list += RenderedControl(spec, item, cx, cy, hw, hh, radius, RectF(cx - hw, cy - hh, cx + hw, cy + hh))
        }
        controls = list
        line.strokeWidth = max(2f, u * 0.055f)
    }

    // ---- Play-mode touch handling

    private fun hitPlay(x: Float, y: Float): Int {
        var m = 0
        val faceReach = if (sys == Sys.NEOGEO || sys == Sys.N64) 1.1f else 1.25f
        var dpad: RenderedControl? = null
        for (c in controls) {
            when (c.spec.kind) {
                PadControlKind.DPAD -> dpad = c
                PadControlKind.FACE -> {
                    if (hypot(x - c.cx, y - c.cy) <= c.radius * faceReach) m = m or (1 shl c.spec.bit)
                }
                PadControlKind.SHOULDER, PadControlKind.META -> {
                    if (c.rect.contains(x, y)) m = m or (1 shl c.spec.bit)
                }
                else -> {}
            }
        }
        if (m == 0 && dpad != null) {
            val dx = x - dpad.cx; val dy = y - dpad.cy; val dr = dpad.radius
            if (hypot(dx, dy) <= dr * 1.25f) {
                if (dx > dr * 0.33f) m = m or (1 shl GamepadMap.RIGHT)
                if (dx < -dr * 0.33f) m = m or (1 shl GamepadMap.LEFT)
                if (dy > dr * 0.33f) m = m or (1 shl GamepadMap.DOWN)
                if (dy < -dr * 0.33f) m = m or (1 shl GamepadMap.UP)
            }
        }
        return m
    }

    private fun controlById(id: String): RenderedControl? = controls.firstOrNull { it.spec.id == id }

    private fun updateStickFromPointer(ctrl: RenderedControl, px: Float, py: Float): Pair<Float, Float> {
        val travel = max(ctrl.radius * 0.72f, 1f)
        var dx = (px - ctrl.cx) / travel
        var dy = (py - ctrl.cy) / travel
        val mag = hypot(dx, dy)
        if (mag > 1f) {
            dx /= mag
            dy /= mag
        }
        return dx to dy
    }

    private fun hitGcDigital(x: Float, y: Float): Int {
        var m = 0
        var dpad: RenderedControl? = null
        for (c in controls) {
            when (c.spec.kind) {
                PadControlKind.DPAD -> dpad = c
                PadControlKind.FACE -> {
                    if (hypot(x - c.cx, y - c.cy) <= c.radius * 1.15f) m = m or (1 shl c.spec.bit)
                }
                PadControlKind.SHOULDER, PadControlKind.META -> {
                    if (c.rect.contains(x, y)) m = m or (1 shl c.spec.bit)
                }
                else -> {}
            }
        }
        if (m == 0 && dpad != null) {
            val dx = x - dpad.cx; val dy = y - dpad.cy; val dr = dpad.radius
            if (hypot(dx, dy) <= dr * 1.25f) {
                if (dx > dr * 0.33f) m = m or GameCubePad.MASK_RIGHT
                if (dx < -dr * 0.33f) m = m or GameCubePad.MASK_LEFT
                if (dy > dr * 0.33f) m = m or GameCubePad.MASK_DOWN
                if (dy < -dr * 0.33f) m = m or GameCubePad.MASK_UP
            }
        }
        return m
    }

    private fun onGcTouch(e: MotionEvent): Boolean {
        val action = e.actionMasked
        if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
            releaseGc()
            return true
        }
        val dp = resources.displayMetrics.density
        val stickCtrl = controlById("stick")
        val cstickCtrl = controlById("cstick")
        val lCtrl = controlById("l")
        val rCtrl = controlById("r")

        if (action == MotionEvent.ACTION_DOWN || action == MotionEvent.ACTION_POINTER_DOWN) {
            val idx = e.actionIndex
            val pid = e.getPointerId(idx)
            val px = e.getX(idx)
            val py = e.getY(idx)
            when {
                stickCtrl != null && stickPtr == MotionEvent.INVALID_POINTER_ID &&
                    hypot(px - stickCtrl.cx, py - stickCtrl.cy) <= stickCtrl.radius * 1.2f -> {
                    stickPtr = pid
                    val (sx, sy) = updateStickFromPointer(stickCtrl, px, py)
                    stickX = sx; stickY = sy
                }
                cstickCtrl != null && cstickPtr == MotionEvent.INVALID_POINTER_ID &&
                    hypot(px - cstickCtrl.cx, py - cstickCtrl.cy) <= cstickCtrl.radius * 1.2f -> {
                    cstickPtr = pid
                    val (cx, cy) = updateStickFromPointer(cstickCtrl, px, py)
                    cstickX = cx; cstickY = cy
                }
                lCtrl != null && lPtr == MotionEvent.INVALID_POINTER_ID && lCtrl.rect.contains(px, py) -> {
                    lPtr = pid; lDownX = px; lDownY = py; lDragging = false
                    lAnalog = 255; lDigital = true
                }
                rCtrl != null && rPtr == MotionEvent.INVALID_POINTER_ID && rCtrl.rect.contains(px, py) -> {
                    rPtr = pid; rDownX = px; rDownY = py; rDragging = false
                    rAnalog = 255; rDigital = true
                }
            }
        } else if (action == MotionEvent.ACTION_POINTER_UP) {
            val lifted = e.getPointerId(e.actionIndex)
            if (lifted == stickPtr) { stickPtr = MotionEvent.INVALID_POINTER_ID; stickX = 0f; stickY = 0f }
            if (lifted == cstickPtr) { cstickPtr = MotionEvent.INVALID_POINTER_ID; cstickX = 0f; cstickY = 0f }
            if (lifted == lPtr) { lPtr = MotionEvent.INVALID_POINTER_ID; lDragging = false; lAnalog = 0; lDigital = false }
            if (lifted == rPtr) { rPtr = MotionEvent.INVALID_POINTER_ID; rDragging = false; rAnalog = 0; rDigital = false }
        }

        // Track active analog pointers on move / multi-touch updates
        var digButtons = 0
        for (i in 0 until e.pointerCount) {
            if (action == MotionEvent.ACTION_POINTER_UP && i == e.actionIndex) continue
            val pid = e.getPointerId(i)
            val px = e.getX(i)
            val py = e.getY(i)
            when (pid) {
                stickPtr -> if (stickCtrl != null) {
                    val (sx, sy) = updateStickFromPointer(stickCtrl, px, py)
                    stickX = sx; stickY = sy
                }
                cstickPtr -> if (cstickCtrl != null) {
                    val (cx, cy) = updateStickFromPointer(cstickCtrl, px, py)
                    cstickX = cx; cstickY = cy
                }
                lPtr -> if (lCtrl != null) {
                    val thresh = max(12f * dp, lCtrl.hh * 0.45f)
                    if (!lDragging && hypot(px - lDownX, py - lDownY) >= thresh) lDragging = true
                    if (lDragging) {
                        val travel = max(lCtrl.hh * 3.5f, 72f * dp)
                        val frac = (1f - ((py - lDownY) / travel)).coerceIn(0.18f, 1f)
                        lAnalog = (frac * 255f).roundToInt().coerceIn(45, 255)
                        lDigital = lAnalog >= GameCubePad.FULL_TRIGGER_THRESHOLD
                    }
                }
                rPtr -> if (rCtrl != null) {
                    val thresh = max(12f * dp, rCtrl.hh * 0.45f)
                    if (!rDragging && hypot(px - rDownX, py - rDownY) >= thresh) rDragging = true
                    if (rDragging) {
                        val travel = max(rCtrl.hh * 3.5f, 72f * dp)
                        val frac = (1f - ((py - rDownY) / travel)).coerceIn(0.18f, 1f)
                        rAnalog = (frac * 255f).roundToInt().coerceIn(45, 255)
                        rDigital = rAnalog >= GameCubePad.FULL_TRIGGER_THRESHOLD
                    }
                }
                else -> digButtons = digButtons or hitGcDigital(px, py)
            }
        }
        if (lDigital) digButtons = digButtons or GameCubePad.MASK_L
        if (rDigital) digButtons = digButtons or GameCubePad.MASK_R
        gcButtons = digButtons
        emitGcPad()
        invalidate()
        return true
    }

    private fun releaseGc() {
        stickPtr = MotionEvent.INVALID_POINTER_ID; stickX = 0f; stickY = 0f
        cstickPtr = MotionEvent.INVALID_POINTER_ID; cstickX = 0f; cstickY = 0f
        lPtr = MotionEvent.INVALID_POINTER_ID; lDragging = false; lAnalog = 0; lDigital = false
        rPtr = MotionEvent.INVALID_POINTER_ID; rDragging = false; rAnalog = 0; rDigital = false
        gcButtons = 0
        emitGcPad()
        invalidate()
    }

    private fun emitGcPad() {
        // Screen touch Y is +down; GameCube stick Y is +up.
        GameCubePad.encode(
            buttons = gcButtons,
            stickX = GameCubePad.axisToByte(stickX),
            stickY = GameCubePad.axisToByte(-stickY),
            cstickX = GameCubePad.axisToByte(cstickX),
            cstickY = GameCubePad.axisToByte(-cstickY),
            triggerL = lAnalog,
            triggerR = rAnalog,
            out = gcPadBuf,
        )
        if (!gcPadBuf.contentEquals(lastGcPad)) {
            gcPadBuf.copyInto(lastGcPad)
            onGameCubePad?.invoke(gcPadBuf.copyOf())
        }
    }

    fun release() {
        if (isGameCube) releaseGc() else { setMask(0); dropStick() }
    }

    private fun setStick(x: Float, y: Float) {
        if (x == stickX && y == stickY) return
        stickX = x; stickY = y
        onStick?.invoke(x, y)
        invalidate()
    }

    private fun dropStick() { stickPtr = MotionEvent.INVALID_POINTER_ID; setStick(0f, 0f) }

    /** The finger that landed on the stick is its own until it is lifted, wherever it goes. */
    private fun trackStick(e: MotionEvent) {
        val ctrl = controlById("stick") ?: return
        val i = e.actionIndex
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN, MotionEvent.ACTION_POINTER_DOWN ->
                if (stickPtr == MotionEvent.INVALID_POINTER_ID && hypot(e.getX(i) - ctrl.cx, e.getY(i) - ctrl.cy) <= ctrl.radius * 1.2f)
                    stickPtr = e.getPointerId(i)
            MotionEvent.ACTION_POINTER_UP -> if (e.getPointerId(i) == stickPtr) dropStick()
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> dropStick()
        }
        val at = if (stickPtr == MotionEvent.INVALID_POINTER_ID) -1 else e.findPointerIndex(stickPtr)
        if (at >= 0) { val (x, y) = updateStickFromPointer(ctrl, e.getX(at), e.getY(at)); setStick(x, y) }
    }

    private fun setMask(m: Int) {
        if (m == mask) return
        mask = m
        onMask?.invoke(m)
        invalidate()
    }

    // ---- Edit-mode touch handling (drag to move, two-finger pinch to resize)

    private fun hitEdit(x: Float, y: Float): RenderedControl? {
        val minTouch = 28f * resources.displayMetrics.density
        var best: RenderedControl? = null
        var bestDist = Float.MAX_VALUE
        for (c in controls) {
            val inside = when (c.spec.kind) {
                PadControlKind.DPAD, PadControlKind.FACE, PadControlKind.STICK, PadControlKind.CSTICK ->
                    hypot(x - c.cx, y - c.cy) <= max(c.radius * 1.15f, minTouch)
                PadControlKind.SHOULDER, PadControlKind.META, PadControlKind.TRIGGER -> {
                    val padX = max(c.hw * 1.1f, minTouch)
                    val padY = max(c.hh * 1.25f, minTouch)
                    abs(x - c.cx) <= padX && abs(y - c.cy) <= padY
                }
            }
            if (!inside) continue
            val d = hypot(x - c.cx, y - c.cy)
            // Prefer closer centers; break near-ties in favor of smaller controls so they can't get trapped under D-pad
            val score = d + (if (c.spec.id == selectedId) -4f else 0f)
            if (score < bestDist) {
                bestDist = score
                best = c
            }
        }
        return best
    }

    private fun onEditTouch(e: MotionEvent): Boolean {
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                parent?.requestDisallowInterceptTouchEvent(true)
                pinching = false
                dragPointerId = MotionEvent.INVALID_POINTER_ID
                val hit = hitEdit(e.x, e.y)
                if (hit != null) {
                    selectedId = hit.spec.id
                    dragPointerId = e.getPointerId(0)
                    grabDx = hit.cx - e.x
                    grabDy = hit.cy - e.y
                    onEditChanged?.invoke()
                    invalidate()
                }
            }
            MotionEvent.ACTION_POINTER_DOWN -> {
                val hadGrab = dragPointerId != MotionEvent.INVALID_POINTER_ID
                dragPointerId = MotionEvent.INVALID_POINTER_ID
                pinching = true
                if (!hadGrab && e.pointerCount >= 2) {
                    val mx = (e.getX(0) + e.getX(1)) / 2f
                    val my = (e.getY(0) + e.getY(1)) / 2f
                    val hit = hitEdit(mx, my)
                    if (hit != null && hit.spec.id != selectedId) {
                        selectedId = hit.spec.id
                        onEditChanged?.invoke()
                        invalidate()
                    }
                }
            }
        }
        scaleDetector.onTouchEvent(e)
        when (e.actionMasked) {
            MotionEvent.ACTION_MOVE -> {
                if (!pinching && dragPointerId != MotionEvent.INVALID_POINTER_ID && width > 0 && height > 0) {
                    val idx = e.findPointerIndex(dragPointerId)
                    if (idx >= 0) {
                        val item = layout.item(selectedId)
                        val spec = PadLayouts.specsFor(layoutId, sys, includeDpad = true).firstOrNull { it.id == selectedId }
                        if (item != null && spec != null) {
                            val (hw, hh) = halfExtents(spec.kind, item.scale, u)
                            val ncx = (e.getX(idx) + grabDx).coerceIn(hw.coerceAtMost(width / 2f), (width - hw).coerceAtLeast(width / 2f))
                            val ncy = (e.getY(idx) + grabDy).coerceIn(hh.coerceAtMost(height / 2f), (height - hh).coerceAtLeast(height / 2f))
                            val prevPreset = layout.preset
                            item.x = ncx / width
                            item.y = ncy / height
                            layout.preset = PadPreset.CUSTOM
                            dirty = true
                            rebuildControls(width, height)
                            invalidate()
                            if (prevPreset != layout.preset) onEditChanged?.invoke()
                        }
                    }
                }
            }
            MotionEvent.ACTION_POINTER_UP -> {
                if (e.getPointerId(e.actionIndex) == dragPointerId) {
                    dragPointerId = MotionEvent.INVALID_POINTER_ID
                }
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                dragPointerId = MotionEvent.INVALID_POINTER_ID
                pinching = false
                if (dirty) commitEdits()
            }
        }
        return true
    }

    override fun onTouchEvent(e: MotionEvent): Boolean {
        if (editMode) return onEditTouch(e)
        if (isGameCube) return onGcTouch(e)
        if (sys.hasStick) trackStick(e)
        val up = e.actionMasked == MotionEvent.ACTION_UP || e.actionMasked == MotionEvent.ACTION_CANCEL
        var m = 0
        if (!up) for (i in 0 until e.pointerCount) {
            if (e.actionMasked == MotionEvent.ACTION_POINTER_UP && i == e.actionIndex) continue
            if (sys.hasStick && e.getPointerId(i) == stickPtr) continue
            m = m or hitPlay(e.getX(i), e.getY(i))
        }
        setMask(m)
        return true
    }

    // ---- Rendering

    private fun on(bit: Int) = !editMode && bit >= 0 && ((if (isGameCube) gcButtons else mask) and (1 shl bit)) != 0

    private fun alphaColor(baseAlpha: Int, rgb: Int = 0x00FFFFFF): Int {
        val a = (baseAlpha * opacity).toInt().coerceIn(0, 255)
        return (a shl 24) or (rgb and 0x00FFFFFF)
    }

    private fun drawCenteredText(c: Canvas, label: String, x: Float, y: Float, size: Float) {
        txt.textSize = size
        txt.color = alphaColor(0xFF)
        c.drawText(label, x, y - (txt.descent() + txt.ascent()) / 2f, txt)
    }

    private fun drawEditGrid(c: Canvas) {
        val w = width.toFloat(); val h = height.toFloat()
        gridPaint.color = 0x1CFFFFFF
        for (i in 1..9) {
            val gx = w * i / 10f
            val gy = h * i / 10f
            c.drawLine(gx, 0f, gx, h, gridPaint)
            c.drawLine(0f, gy, w, gy, gridPaint)
        }
        gridPaint.color = 0x3843D1C0
        c.drawLine(w / 2f, 0f, w / 2f, h, gridPaint)
        c.drawLine(0f, h / 2f, w, h / 2f, gridPaint)
    }

    private fun drawEditHighlight(c: Canvas, ctrl: RenderedControl, selected: Boolean, dp: Float) {
        val pad = 4f * dp
        when (ctrl.spec.kind) {
            PadControlKind.DPAD, PadControlKind.FACE, PadControlKind.STICK, PadControlKind.CSTICK -> {
                if (selected) {
                    c.drawCircle(ctrl.cx, ctrl.cy, ctrl.radius + pad, selFill)
                    c.drawCircle(ctrl.cx, ctrl.cy, ctrl.radius + pad, selStroke)
                } else {
                    c.drawCircle(ctrl.cx, ctrl.cy, ctrl.radius + pad, editOutline)
                }
            }
            PadControlKind.SHOULDER, PadControlKind.META, PadControlKind.TRIGGER -> {
                val cr = ctrl.hh * 0.55f + pad * 0.5f
                val hi = RectF(ctrl.rect.left - pad, ctrl.rect.top - pad, ctrl.rect.right + pad, ctrl.rect.bottom + pad)
                if (selected) {
                    c.drawRoundRect(hi, cr, cr, selFill)
                    c.drawRoundRect(hi, cr, cr, selStroke)
                } else {
                    c.drawRoundRect(hi, cr, cr, editOutline)
                }
            }
        }
    }

    override fun onDraw(c: Canvas) {
        if (editMode) drawEditGrid(c)
        line.color = alphaColor(0xCC)
        val dp = resources.displayMetrics.density
        var selectedCtrl: RenderedControl? = null
        for (ctrl in controls) {
            val isSel = editMode && ctrl.spec.id == selectedId
            if (isSel) selectedCtrl = ctrl
            when (ctrl.spec.kind) {
                PadControlKind.DPAD -> {
                    val dr = ctrl.radius
                    fill.color = alphaColor(0x40)
                    c.drawCircle(ctrl.cx, ctrl.cy, dr, fill)
                    c.drawCircle(ctrl.cx, ctrl.cy, dr, line)
                    val k = dr * 0.33f
                    val armR = dr * 0.12f
                    fun arm(bit: Int, l: Float, t: Float, r: Float, b: Float) {
                        fill.color = alphaColor(if (on(bit)) 0xBB else 0x55)
                        c.drawRoundRect(l, t, r, b, armR, armR, fill)
                    }
                    val bUp = if (isGameCube) GameCubePad.BIT_UP else GamepadMap.UP
                    val bDown = if (isGameCube) GameCubePad.BIT_DOWN else GamepadMap.DOWN
                    val bLeft = if (isGameCube) GameCubePad.BIT_LEFT else GamepadMap.LEFT
                    val bRight = if (isGameCube) GameCubePad.BIT_RIGHT else GamepadMap.RIGHT
                    arm(bUp, ctrl.cx - k, ctrl.cy - dr, ctrl.cx + k, ctrl.cy - k)
                    arm(bDown, ctrl.cx - k, ctrl.cy + k, ctrl.cx + k, ctrl.cy + dr)
                    arm(bLeft, ctrl.cx - dr, ctrl.cy - k, ctrl.cx - k, ctrl.cy + k)
                    arm(bRight, ctrl.cx + k, ctrl.cy - k, ctrl.cx + dr, ctrl.cy + k)
                }
                PadControlKind.STICK, PadControlKind.CSTICK -> {
                    val r = ctrl.radius
                    val isC = ctrl.spec.kind == PadControlKind.CSTICK
                    val sx = if (editMode) 0f else (if (isC) cstickX else stickX)
                    val sy = if (editMode) 0f else (if (isC) cstickY else stickY)
                    val active = !editMode && (if (isC) cstickPtr != MotionEvent.INVALID_POINTER_ID else stickPtr != MotionEvent.INVALID_POINTER_ID)
                    val tint = if (isC) 0xFFCF5A else 0xFFFFFF
                    fill.color = alphaColor(0x36, tint)
                    c.drawCircle(ctrl.cx, ctrl.cy, r, fill)
                    line.color = alphaColor(0xCC, tint)
                    c.drawCircle(ctrl.cx, ctrl.cy, r, line)
                    val travel = r * 0.56f
                    val nubX = ctrl.cx + sx * travel
                    val nubY = ctrl.cy + sy * travel
                    val nubR = r * (if (isC) 0.48f else 0.44f)
                    fill.color = alphaColor(if (active) 0xCC else 0x78, tint)
                    c.drawCircle(nubX, nubY, nubR, fill)
                    c.drawCircle(nubX, nubY, nubR, line)
                    if (isC) drawCenteredText(c, "C", nubX, nubY, nubR * 0.95f)
                    line.color = alphaColor(0xCC)
                }
                PadControlKind.FACE -> {
                    val r = ctrl.radius
                    val rgb = if (isGameCube) when (ctrl.spec.id) {
                        "a" -> 0x43D1C0
                        "b" -> 0xFF6B8A
                        else -> 0xFFFFFF
                    } else if (sys == Sys.N64) when (ctrl.spec.id) {
                        "a" -> 0x5B8CFF
                        "b" -> 0x5BD17A
                        else -> 0xFFCF5A
                    } else 0xFFFFFF
                    fill.color = alphaColor(if (on(ctrl.spec.bit)) 0xCC else 0x5A, rgb)
                    c.drawCircle(ctrl.cx, ctrl.cy, r, fill)
                    line.color = alphaColor(0xCC, rgb)
                    c.drawCircle(ctrl.cx, ctrl.cy, r, line)
                    line.color = alphaColor(0xCC)
                    drawCenteredText(c, ctrl.spec.label, ctrl.cx, ctrl.cy, u * 0.62f * ctrl.item.scale)
                }
                PadControlKind.TRIGGER -> {
                    val cr = ctrl.hh * 0.55f
                    val isL = ctrl.spec.id == "l"
                    val analog = if (editMode) 0 else (if (isL) lAnalog else rAnalog)
                    val dig = !editMode && (if (isL) lDigital else rDigital)
                    fill.color = alphaColor(if (dig) 0xBB else 0x48)
                    c.drawRoundRect(ctrl.rect, cr, cr, fill)
                    if (analog > 0 && !dig) {
                        val frac = (analog / 255f).coerceIn(0f, 1f)
                        val barW = ctrl.rect.width() * frac
                        triggerMeterRect.set(ctrl.rect.left, ctrl.rect.top, ctrl.rect.left + barW, ctrl.rect.bottom)
                        fill.color = alphaColor(0x99, 0x43D1C0)
                        c.drawRoundRect(triggerMeterRect, cr, cr, fill)
                    }
                    c.drawRoundRect(ctrl.rect, cr, cr, line)
                    val label = if (analog in 1 until GameCubePad.FULL_TRIGGER_THRESHOLD) "${ctrl.spec.label} ${(analog * 100) / 255}%" else ctrl.spec.label
                    drawCenteredText(c, label, ctrl.cx, ctrl.cy, u * 0.54f * ctrl.item.scale)
                }
                PadControlKind.SHOULDER, PadControlKind.META -> {
                    val cr = ctrl.hh * 0.55f
                    val rgb = if (isGameCube && ctrl.spec.id == "z") 0x9D8CF0 else 0xFFFFFF
                    fill.color = alphaColor(if (on(ctrl.spec.bit)) 0xBB else 0x55, rgb)
                    c.drawRoundRect(ctrl.rect, cr, cr, fill)
                    line.color = alphaColor(0xCC, rgb)
                    c.drawRoundRect(ctrl.rect, cr, cr, line)
                    line.color = alphaColor(0xCC)
                    val textScale = if (ctrl.spec.kind == PadControlKind.META) 0.48f else 0.58f
                    drawCenteredText(c, ctrl.spec.label, ctrl.cx, ctrl.cy, u * textScale * ctrl.item.scale)
                }
            }
            if (editMode && !isSel) drawEditHighlight(c, ctrl, selected = false, dp = dp)
        }
        if (editMode && selectedCtrl != null) drawEditHighlight(c, selectedCtrl, selected = true, dp = dp)
    }
}
