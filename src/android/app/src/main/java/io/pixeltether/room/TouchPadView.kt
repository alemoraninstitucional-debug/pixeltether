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

/** Translucent GBA controls: D-pad, A, B, L, R, Start, Select. Multi-touch; reports the libretro joypad mask. */
class TouchPadView @JvmOverloads constructor(c: Context, a: AttributeSet? = null) : View(c, a) {
    var onMask: ((Int) -> Unit)? = null
    private var mask = 0
    private var u = 10f
    private var dcx = 0f; private var dcy = 0f; private var dr = 0f
    private var acx = 0f; private var acy = 0f; private var bcx = 0f; private var bcy = 0f; private var br = 0f
    private val rl = RectF(); private val rr = RectF(); private val rs = RectF(); private val rsel = RectF()
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG)
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE; color = 0x99FFFFFF.toInt() }
    private val txt = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xDDFFFFFF.toInt(); textAlign = Paint.Align.CENTER }

    override fun onSizeChanged(w: Int, h: Int, ow: Int, oh: Int) {
        u = min(w / 12f, h / 7f)
        dr = 1.7f * u; dcx = dr + 0.6f * u; dcy = h - dr - 0.8f * u
        br = 0.95f * u
        acx = w - 0.6f * u - br; acy = dcy - 0.9f * br
        bcx = acx - 2.2f * br; bcy = acy + 1.6f * br
        val ly1 = dcy - dr - 0.3f * u; val ly0 = ly1 - 1.2f * u
        rl.set(dcx - dr, ly0, dcx + dr, ly1)
        val rcx = (acx + bcx) / 2
        rr.set(rcx - dr, ly0, rcx + dr, ly1)
        val py = h - 0.9f * u
        rsel.set(w / 2f - 3.2f * u, py - 0.45f * u, w / 2f - 0.2f * u, py + 0.45f * u)
        rs.set(w / 2f + 0.2f * u, py - 0.45f * u, w / 2f + 3.2f * u, py + 0.45f * u)
        line.strokeWidth = u * 0.06f
        txt.textSize = u * 0.6f
    }

    private fun hit(x: Float, y: Float): Int {
        var m = 0
        if (rl.contains(x, y)) m = m or (1 shl GamepadMap.L)
        if (rr.contains(x, y)) m = m or (1 shl GamepadMap.R)
        if (rs.contains(x, y)) m = m or (1 shl GamepadMap.START)
        if (rsel.contains(x, y)) m = m or (1 shl GamepadMap.SELECT)
        if (hypot(x - acx, y - acy) <= br * 1.3f) m = m or (1 shl GamepadMap.A)
        if (hypot(x - bcx, y - bcy) <= br * 1.3f) m = m or (1 shl GamepadMap.B)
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

    private fun circle(c: Canvas, x: Float, y: Float, r: Float, bit: Int, label: String) {
        fill.color = if (on(bit)) 0x99FFFFFF.toInt() else 0x44FFFFFF
        c.drawCircle(x, y, r, fill); c.drawCircle(x, y, r, line)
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
        circle(c, acx, acy, br, GamepadMap.A, "A")
        circle(c, bcx, bcy, br, GamepadMap.B, "B")
        pill(c, rl, GamepadMap.L, "L"); pill(c, rr, GamepadMap.R, "R")
        pill(c, rs, GamepadMap.START, "START"); pill(c, rsel, GamepadMap.SELECT, "SELECT")
    }
}
