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

/**
 * Translucent on-screen controls adapted per system: D-pad, the face buttons of the system (A B / A B X Y / A B C D),
 * shoulder buttons when it has them, Start and Select (Coin on Neo Geo). Multi-touch; reports the libretro joypad mask.
 * Loads per-system, per-orientation normalized layouts and global opacity from [PadLayouts], and supports an
 * interactive edit mode (touch drag to move, two-finger pinch or slider to resize).
 * Not focusable: the game is played with the touch screen or a gamepad.
 */
open class EmuPadView @JvmOverloads constructor(c: Context, a: AttributeSet? = null) : View(c, a) {
    var onMask: ((Int) -> Unit)? = null

    var sys: Sys = Sys.GBA
        set(v) {
            if (field == v && layoutLoaded) return
            if (editMode && layoutLoaded && dirty) commitEdits()
            field = v
            loadFromPrefs()
            rebuildControls(width, height)
            invalidate()
            if (editMode) onEditChanged?.invoke()
        }

    var editMode: Boolean = false
        private set

    var selectedId: String = "dpad"
        private set

    private var mask = 0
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
    fun specs(): List<PadControlSpec> = PadLayouts.specs(sys)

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
        layout = PadLayouts.load(context, sys, landscape)
        layoutLoaded = true
        dirty = false
        if (layout.item(selectedId) == null) selectedId = layout.items.firstOrNull()?.id ?: "dpad"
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
        layout = PadLayouts.preset(sys, landscape, preset)
        PadLayouts.save(context, layout)
        dirty = false
        if (layout.item(selectedId) == null) selectedId = layout.items.firstOrNull()?.id ?: "dpad"
        rebuildControls(width, height)
        invalidate()
        onEditChanged?.invoke()
    }

    fun resetToDefault() {
        layout = PadLayouts.reset(context, sys, landscape)
        opacity = PadLayouts.DEFAULT_OPACITY
        dirty = false
        if (layout.item(selectedId) == null) selectedId = layout.items.firstOrNull()?.id ?: "dpad"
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
    }

    private fun clampItemInBounds(item: PadItem, w: Int, h: Int) {
        if (w <= 0 || h <= 0) return
        val spec = PadLayouts.specs(sys).firstOrNull { it.id == item.id } ?: return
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
        for (spec in PadLayouts.specs(sys)) {
            val item = layout.item(spec.id) ?: PadItem(spec.id, 0.5f, 0.5f, 1f).also { layout.items += it }
            val (hw, hh) = halfExtents(spec.kind, item.scale, u)
            val cx = (item.x * w).coerceIn(hw.coerceAtMost(w / 2f), (w - hw).coerceAtLeast(w / 2f))
            val cy = (item.y * h).coerceIn(hh.coerceAtMost(h / 2f), (h - hh).coerceAtLeast(h / 2f))
            val radius = if (spec.kind == PadControlKind.DPAD || spec.kind == PadControlKind.FACE) hw else 0f
            list += RenderedControl(spec, item, cx, cy, hw, hh, radius, RectF(cx - hw, cy - hh, cx + hw, cy + hh))
        }
        controls = list
        line.strokeWidth = max(2f, u * 0.055f)
    }

    // ---- Play-mode touch handling

    private fun hitPlay(x: Float, y: Float): Int {
        var m = 0
        val faceReach = if (sys == Sys.NEOGEO) 1.1f else 1.25f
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

    fun release() { setMask(0) }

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
                PadControlKind.DPAD, PadControlKind.FACE -> hypot(x - c.cx, y - c.cy) <= max(c.radius * 1.15f, minTouch)
                PadControlKind.SHOULDER, PadControlKind.META -> {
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
                        val spec = PadLayouts.specs(sys).firstOrNull { it.id == selectedId }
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
        val up = e.actionMasked == MotionEvent.ACTION_UP || e.actionMasked == MotionEvent.ACTION_CANCEL
        var m = 0
        if (!up) for (i in 0 until e.pointerCount) {
            if (e.actionMasked == MotionEvent.ACTION_POINTER_UP && i == e.actionIndex) continue
            m = m or hitPlay(e.getX(i), e.getY(i))
        }
        setMask(m)
        return true
    }

    // ---- Rendering

    private fun on(bit: Int) = !editMode && bit >= 0 && (mask and (1 shl bit)) != 0

    private fun alphaColor(baseAlpha: Int): Int {
        val a = (baseAlpha * opacity).toInt().coerceIn(0, 255)
        return (a shl 24) or 0x00FFFFFF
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
            PadControlKind.DPAD, PadControlKind.FACE -> {
                if (selected) {
                    c.drawCircle(ctrl.cx, ctrl.cy, ctrl.radius + pad, selFill)
                    c.drawCircle(ctrl.cx, ctrl.cy, ctrl.radius + pad, selStroke)
                } else {
                    c.drawCircle(ctrl.cx, ctrl.cy, ctrl.radius + pad, editOutline)
                }
            }
            PadControlKind.SHOULDER, PadControlKind.META -> {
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
                    arm(GamepadMap.UP, ctrl.cx - k, ctrl.cy - dr, ctrl.cx + k, ctrl.cy - k)
                    arm(GamepadMap.DOWN, ctrl.cx - k, ctrl.cy + k, ctrl.cx + k, ctrl.cy + dr)
                    arm(GamepadMap.LEFT, ctrl.cx - dr, ctrl.cy - k, ctrl.cx - k, ctrl.cy + k)
                    arm(GamepadMap.RIGHT, ctrl.cx + k, ctrl.cy - k, ctrl.cx + dr, ctrl.cy + k)
                }
                PadControlKind.FACE -> {
                    val r = ctrl.radius
                    fill.color = alphaColor(if (on(ctrl.spec.bit)) 0xBB else 0x55)
                    c.drawCircle(ctrl.cx, ctrl.cy, r, fill)
                    c.drawCircle(ctrl.cx, ctrl.cy, r, line)
                    drawCenteredText(c, ctrl.spec.label, ctrl.cx, ctrl.cy, u * 0.62f * ctrl.item.scale)
                }
                PadControlKind.SHOULDER, PadControlKind.META -> {
                    val cr = ctrl.hh * 0.55f
                    fill.color = alphaColor(if (on(ctrl.spec.bit)) 0xBB else 0x55)
                    c.drawRoundRect(ctrl.rect, cr, cr, fill)
                    c.drawRoundRect(ctrl.rect, cr, cr, line)
                    val textScale = if (ctrl.spec.kind == PadControlKind.META) 0.48f else 0.58f
                    drawCenteredText(c, ctrl.spec.label, ctrl.cx, ctrl.cy, u * textScale * ctrl.item.scale)
                }
            }
            if (editMode && !isSel) drawEditHighlight(c, ctrl, selected = false, dp = dp)
        }
        if (editMode && selectedCtrl != null) drawEditHighlight(c, selectedCtrl, selected = true, dp = dp)
    }
}
