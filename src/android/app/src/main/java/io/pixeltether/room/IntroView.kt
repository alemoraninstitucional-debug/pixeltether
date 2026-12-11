package io.pixeltether.room

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PathMeasure
import android.provider.Settings
import android.view.Gravity
import android.view.animation.BounceInterpolator
import android.view.animation.DecelerateInterpolator
import android.widget.FrameLayout
import android.widget.TextView
import kotlin.math.PI
import kotlin.math.min
import kotlin.math.sin

/**
 * The start-up intro (about 1.5 s): Pixelthe hops in, a USB cable curls out of its base, a sparkle pops and the
 * "PixelTether" title fades in; then the main screen shows. A tap or any key skips it. Skipped completely when the
 * system animations are off ("Remove animations": ANIMATOR_DURATION_SCALE 0).
 */
class IntroView(ctx: Context, private val onDone: () -> Unit) : FrameLayout(ctx) {
    companion object {
        /** the hop, cable and title (t = 0..1 runs over this), then Pixelthe lands from its last jump */
        const val DURATION_MS = 1700L
        /** after landing, Pixelthe stands still with the title for this long before the main screen fades in */
        const val HOLD_MS = 1000L
        /** upper bound of the whole intro (the hold normally ends it first) */
        const val MAX_MS = 4500L
        fun animationsOn(c: Context): Boolean = try {
            Settings.Global.getFloat(c.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) > 0f
        } catch (_: Exception) { true }
    }

    private val buddy = PixeltheView(ctx).apply { mode = PixeltheView.Mode.HAPPY }
    private val title = TextView(ctx).apply {
        setText(R.string.app_title_intro); textSize = 30f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
        typeface = android.graphics.Typeface.create(android.graphics.Typeface.MONOSPACE, android.graphics.Typeface.BOLD)
        alpha = 0f
    }
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val cable = Path()
    private val cableSeg = Path()
    private var t = 0f                       // 0..1 over DURATION_MS
    private var successAt = -1L              // when the celebration jump started (ms since the intro started)
    private var idleAt = -1L                 // when Pixelthe landed and stood still
    private var anim: ValueAnimator? = null
    private var done = false
    private val dp = ctx.resources.displayMetrics.density

    init {
        setBackgroundColor(0xFF1E1A3F.toInt())
        setWillNotDraw(false)
        isClickable = true; isFocusable = true
        addView(buddy, LayoutParams(0, 0))
        addView(title, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT, Gravity.CENTER_HORIZONTAL))
        setOnClickListener { finish() }
    }

    override fun onLayout(changed: Boolean, l: Int, tp: Int, r: Int, b: Int) {
        val w = r - l; val h = b - tp
        val s = (min(w, h) * 0.55f).toInt()
        val bw = s; val bh = (s * 40f / 26f).toInt().coerceAtMost((h * 0.45f).toInt())
        val bx = (w - bw) / 2; val by = (h * 0.12f).toInt()
        buddy.layout(bx, by, bx + bw, by + bh)
        val th = title.measuredHeight.takeIf { it > 0 } ?: (48 * dp).toInt()
        title.measure(MeasureSpec.makeMeasureSpec(w, MeasureSpec.EXACTLY), MeasureSpec.makeMeasureSpec(th, MeasureSpec.AT_MOST))
        val ty = (h * 0.76f).toInt()
        title.layout(0, ty, w, ty + title.measuredHeight)
        // the cable leaves the base of the handheld, curls to the right and ends in a plug
        val x0 = w / 2f; val y0 = by + bh * 0.92f
        cable.reset()
        cable.moveTo(x0, y0)
        cable.cubicTo(x0 + w * 0.05f, y0 + h * 0.10f, x0 + w * 0.40f, y0 + h * 0.16f, x0 + w * 0.30f, y0 + h * 0.03f)
        cable.cubicTo(x0 + w * 0.26f, y0 - h * 0.02f, x0 + w * 0.18f, y0 + h * 0.01f, x0 + w * 0.22f, y0 + h * 0.06f)
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        anim = ValueAnimator.ofFloat(0f, MAX_MS.toFloat()).apply {
            duration = MAX_MS
            interpolator = android.view.animation.LinearInterpolator()
            addUpdateListener {
                val ms = (it.animatedValue as Float).toLong()
                t = (ms.toFloat() / DURATION_MS).coerceAtMost(1f)
                step(ms); invalidate()
            }
            addListener(object : android.animation.AnimatorListenerAdapter() { override fun onAnimationEnd(a: android.animation.Animator) { finish() } })
            start()
        }
        requestFocus()
    }

    override fun onDetachedFromWindow() { anim?.cancel(); super.onDetachedFromWindow() }

    private fun step(ms: Long) {
        // hop in: 0..0.35, a bounce from above
        val hop = (t / 0.35f).coerceIn(0f, 1f)
        buddy.translationY = -(1f - BounceInterpolator().getInterpolation(hop)) * height * 0.6f
        buddy.alpha = (t / 0.08f).coerceIn(0f, 1f)
        // title: 0.6..0.85
        title.alpha = ((t - 0.6f) / 0.25f).coerceIn(0f, 1f)
        title.translationY = (1f - DecelerateInterpolator().getInterpolation(title.alpha)) * 12 * dp
        // celebrate with one full jump (SUCCESS: 0.9 s per jump), land, then stand still for HOLD_MS and leave.
        // Field: it used to end mid-jump at 1.5 s, which looked cut off.
        when {
            idleAt >= 0 -> if (ms - idleAt >= HOLD_MS) finish()
            successAt >= 0 -> if (ms - successAt >= 900 && t >= 1f) { idleAt = ms; buddy.mode = PixeltheView.Mode.IDLE }
            t > 0.55f -> { successAt = ms; buddy.mode = PixeltheView.Mode.SUCCESS }
            else -> buddy.mode = PixeltheView.Mode.HAPPY
        }
    }

    override fun onDraw(c: Canvas) {
        super.onDraw(c)
        // cable: grows between 0.3 and 0.62
        val grow = ((t - 0.30f) / 0.32f).coerceIn(0f, 1f)
        if (grow > 0f) {
            val pm = PathMeasure(cable, false)
            cableSeg.reset()
            pm.getSegment(0f, pm.length * DecelerateInterpolator().getInterpolation(grow), cableSeg, true)
            paint.style = Paint.Style.STROKE; paint.strokeCap = Paint.Cap.ROUND; paint.strokeWidth = 5 * dp
            paint.color = 0xFF43D1C0.toInt()
            c.drawPath(cableSeg, paint)
            if (grow >= 1f) {                              // the plug at the end
                val p = FloatArray(2); pm.getPosTan(pm.length, p, null)
                paint.style = Paint.Style.FILL; paint.color = 0xFFEDEBFF.toInt()
                c.drawRoundRect(p[0] - 9 * dp, p[1] - 6 * dp, p[0] + 9 * dp, p[1] + 6 * dp, 3 * dp, 3 * dp, paint)
            }
        }
        // sparkle: pops at 0.58..0.80 near the plug
        val sp = ((t - 0.58f) / 0.22f)
        if (sp in 0f..1f) {
            val pm = PathMeasure(cable, false); val p = FloatArray(2); pm.getPosTan(pm.length, p, null)
            val r = sin(sp * PI).toFloat() * 22 * dp
            paint.style = Paint.Style.FILL; paint.color = 0xFFFFCF5A.toInt()
            val star = Path().apply {
                moveTo(p[0], p[1] - r); lineTo(p[0] + r * 0.22f, p[1] - r * 0.22f); lineTo(p[0] + r, p[1])
                lineTo(p[0] + r * 0.22f, p[1] + r * 0.22f); lineTo(p[0], p[1] + r); lineTo(p[0] - r * 0.22f, p[1] + r * 0.22f)
                lineTo(p[0] - r, p[1]); lineTo(p[0] - r * 0.22f, p[1] - r * 0.22f); close()
            }
            c.drawPath(star, paint)
        }
    }

    private fun finish() {
        if (done) return
        done = true
        anim?.cancel()
        animate().alpha(0f).setDuration(250).withEndAction { (parent as? android.view.ViewGroup)?.removeView(this); onDone() }.start()
    }

    override fun onKeyDown(keyCode: Int, event: android.view.KeyEvent): Boolean { finish(); return true }

    /** any key or gamepad button skips it (called by the activity, which owns the key events) */
    fun skip() = finish()

}
