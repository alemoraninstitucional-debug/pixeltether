package io.pixeltether.room

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RectF
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import kotlin.math.hypot
import kotlin.math.min

/**
 * Translucent on-screen controls adapted per system: D-pad, the face buttons of the system (A B / A B X Y / A B C D),
 * shoulder buttons when it has them, Start and Select (Coin on Neo Geo). Multi-touch; reports the libretro joypad mask.
 * Not focusable: the game is played with the touch screen or a gamepad.
 */
class EmuPadView @JvmOverloads constructor(c: Context, a: AttributeSet? = null) : View(c, a) {
    var onMask: ((Int) -> Unit)? = null
    var sys: Sys = Sys.GBA
        set(v) { field = v; layoutPad(width, height); invalidate() }
    private var mask = 0
    private var u = 10f
    private var dcx = 0f; private var dcy = 0f; private var dr = 0f; private var br = 0f
    private class Face(val bit: Int, val label: String, val x: Float, val y: Float)
    private var faces = listOf<Face>()
    private val shoulders = ArrayList<Pair<Int, RectF>>()
    private val rs = RectF(); private val rsel = RectF()
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG)
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; color = 0x99FFFFFF.toInt() }
    private val txt = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xDDFFFFFF.toInt(); textAlign = Paint.Align.CENTER }

    init { isFocusable = false }

    override fun onSizeChanged(w: Int, h: Int, ow: Int, oh: Int) = layoutPad(w, h)

    private fun layoutPad(w: Int, h: Int) {
        if (w <= 0 || h <= 0) return
        u = min(w / 12f, h / 7f)
        dr = 1.7f * u; dcx = dr + 0.6f * u; dcy = h - dr - 0.8f * u
        br = 0.95f * u
        val bs = sys.buttons
        val fl = ArrayList<Face>()
        val fcx = w - 0.6f * u - br                   // right edge of the cluster
        val acy = dcy - 0.9f * br
        when {
            sys == Sys.NEOGEO -> {                    // 2 x 2: C D above, A B below
                val gx = 2.2f * br
                bs.forEach { b ->
                    val col = (b.slot - 4) % 2; val row = (b.slot - 4) / 2        // A B / C D
                    fl += Face(b.bit, b.label, fcx - (1 - col) * gx, dcy + 0.9f * br - row * 2.0f * br)
                }
            }
            bs.any { it.bit == GamepadMap.X } -> {    // diamond: A right, B bottom, X top, Y left
                val cx = fcx - 1.15f * br; val cy = dcy
                val d = 1.45f * br
                bs.filter { it.slot < 4 }.forEach { b ->
                    val (dx, dy) = when (b.slot) { 0 -> d to 0f; 1 -> 0f to d; 2 -> 0f to -d; else -> -d to 0f }
                    fl += Face(b.bit, b.label, cx + dx, cy + dy)
                }
            }
            else -> bs.filter { it.slot < 4 }.forEach { b ->   // A upper right, B lower left
                fl += if (b.slot == 0) Face(b.bit, b.label, fcx, acy) else Face(b.bit, b.label, fcx - 2.2f * br, acy + 1.6f * br)
            }
        }
        faces = fl
        shoulders.clear()
        val ly1 = dcy - dr - 0.3f * u; val ly0 = ly1 - 1.2f * u
        bs.filter { it.slot >= 10 }.forEach { b ->
            val r = if (b.slot == 10) RectF(dcx - dr, ly0, dcx + dr, ly1) else RectF(w - 0.6f * u - 3.4f * u, ly0, w - 0.6f * u, ly1)
            shoulders += b.bit to r
        }
        val py = h - 0.9f * u
        rsel.set(w / 2f - 3.2f * u, py - 0.45f * u, w / 2f - 0.2f * u, py + 0.45f * u)
        rs.set(w / 2f + 0.2f * u, py - 0.45f * u, w / 2f + 3.2f * u, py + 0.45f * u)
        line.strokeWidth = u * 0.06f
        txt.textSize = u * 0.6f
    }

    private fun hit(x: Float, y: Float): Int {
        var m = 0
        shoulders.forEach { (bit, r) -> if (r.contains(x, y)) m = m or (1 shl bit) }
        if (rs.contains(x, y)) m = m or (1 shl GamepadMap.START)
        if (rsel.contains(x, y)) m = m or (1 shl GamepadMap.SELECT)
        val reach = if (sys == Sys.NEOGEO) 1.1f else 1.3f
        faces.forEach { if (hypot(x - it.x, y - it.y) <= br * reach) m = m or (1 shl it.bit) }
        if (m == 0) {
            val dx = x - dcx; val dy = y - dcy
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
        invalidate()
        onMask?.invoke(m)
    }

    override fun onTouchEvent(e: MotionEvent): Boolean {
        val up = e.actionMasked == MotionEvent.ACTION_UP || e.actionMasked == MotionEvent.ACTION_CANCEL
        var m = 0
        if (!up) for (i in 0 until e.pointerCount) {
            if (e.actionMasked == MotionEvent.ACTION_POINTER_UP && i == e.actionIndex) continue
            m = m or hit(e.getX(i), e.getY(i))
        }
        setMask(m)
        return true
    }

    private fun on(bit: Int) = (mask and (1 shl bit)) != 0

    private fun circle(c: Canvas, x: Float, y: Float, bit: Int, label: String) {
        fill.color = if (on(bit)) 0x99FFFFFF.toInt() else 0x44FFFFFF
        c.drawCircle(x, y, br, fill); c.drawCircle(x, y, br, line)
        c.drawText(label, x, y + txt.textSize / 3, txt)
    }

    private fun pill(c: Canvas, r: RectF, bit: Int, label: String) {
        fill.color = if (on(bit)) 0x99FFFFFF.toInt() else 0x44FFFFFF
        c.drawRoundRect(r, u * 0.3f, u * 0.3f, fill); c.drawRoundRect(r, u * 0.3f, u * 0.3f, line)
        c.drawText(label, r.centerX(), r.centerY() + txt.textSize / 3, txt)
    }

    override fun onDraw(c: Canvas) {
        fill.color = 0x33FFFFFF
        c.drawCircle(dcx, dcy, dr, fill); c.drawCircle(dcx, dcy, dr, line)
        val k = dr * 0.33f
        fun arm(bit: Int, l: Float, t: Float, r: Float, b: Float) {
            fill.color = if (on(bit)) 0x99FFFFFF.toInt() else 0x44FFFFFF
            c.drawRoundRect(l, t, r, b, u * 0.2f, u * 0.2f, fill)
        }
        arm(GamepadMap.UP, dcx - k, dcy - dr, dcx + k, dcy - k)
        arm(GamepadMap.DOWN, dcx - k, dcy + k, dcx + k, dcy + dr)
        arm(GamepadMap.LEFT, dcx - dr, dcy - k, dcx - k, dcy + k)
        arm(GamepadMap.RIGHT, dcx + k, dcy - k, dcx + dr, dcy + k)
        faces.forEach { circle(c, it.x, it.y, it.bit, it.label) }
        shoulders.forEach { (bit, r) -> pill(c, r, bit, if (bit == GamepadMap.L) "L" else "R") }
        pill(c, rs, GamepadMap.START, "START"); pill(c, rsel, GamepadMap.SELECT, sys.selectLabel)
    }
}
