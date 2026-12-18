package io.pixeltether.room

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapShader
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Shader
import android.os.SystemClock
import android.util.AttributeSet
import android.view.View
import kotlin.math.sin

/**
 * Non-interactive retro console backdrop layered over bg_main: gently twinkling pixel stars plus a very faint
 * scanline overlay (<= 5% alpha) so readability stays crisp.
 */
class ConsoleBackdropView @JvmOverloads constructor(
    ctx: Context,
    attrs: AttributeSet? = null
) : View(ctx, attrs) {

    private data class Star(
        val fx: Float,
        val fy: Float,
        val sizeDp: Float,
        val color: Int,
        val speed: Float,
        val phase: Float
    )

    private val stars = arrayOf(
        Star(0.08f, 0.09f, 3f, 0xFFFFFFFF.toInt(), 1.6f, 0.2f),
        Star(0.22f, 0.18f, 2f, 0xFF9EE2D8.toInt(), 2.1f, 1.4f),
        Star(0.84f, 0.11f, 3f, 0xFF43D1C0.toInt(), 1.4f, 2.7f),
        Star(0.92f, 0.24f, 2f, 0xFFFFFFFF.toInt(), 1.9f, 0.8f),
        Star(0.14f, 0.36f, 2f, 0xFFFFCF5A.toInt(), 1.5f, 3.6f),
        Star(0.76f, 0.33f, 2f, 0xFF9D8CF0.toInt(), 2.3f, 4.1f),
        Star(0.06f, 0.58f, 3f, 0xFF9D8CF0.toInt(), 1.7f, 1.9f),
        Star(0.91f, 0.54f, 2f, 0xFF43D1C0.toInt(), 2.0f, 5.0f),
        Star(0.19f, 0.77f, 2f, 0xFFFFFFFF.toInt(), 1.3f, 2.2f),
        Star(0.86f, 0.74f, 3f, 0xFFFFCF5A.toInt(), 1.8f, 4.7f),
        Star(0.47f, 0.06f, 2f, 0xFF9EE2D8.toInt(), 2.2f, 0.5f),
        Star(0.62f, 0.88f, 2f, 0xFFFFFFFF.toInt(), 1.5f, 3.1f)
    )

    private val dp = resources.displayMetrics.density
    private val starPaint = Paint().apply { isAntiAlias = false }
    private val scanPaint = Paint().apply {
        // 1px dark line every 4dp at 0x0C alpha (~4.7%, safely <= 6%)
        val step = (4f * dp).toInt().coerceAtLeast(3)
        val line = (1f * dp).toInt().coerceAtLeast(1)
        val bmp = Bitmap.createBitmap(1, step, Bitmap.Config.ARGB_8888)
        for (y in 0 until line) bmp.setPixel(0, y, 0x0C000000)
        shader = BitmapShader(bmp, Shader.TileMode.REPEAT, Shader.TileMode.REPEAT)
    }

    private var animateStars = true
    private val tick = Runnable { invalidate() }

    init {
        isClickable = false
        isFocusable = false
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        animateStars = IntroView.animationsOn(context)
    }

    override fun onDetachedFromWindow() {
        removeCallbacks(tick)
        super.onDetachedFromWindow()
    }

    override fun onDraw(c: Canvas) {
        super.onDraw(c)
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 0f || h <= 0f) return

        val t = SystemClock.uptimeMillis() / 1000f
        for (s in stars) {
            val wave = if (animateStars) 0.5f + 0.5f * sin(t * s.speed + s.phase).toFloat() else 0.7f
            val alpha = (40 + (150 * wave)).toInt()
            starPaint.color = Color.argb(alpha, Color.red(s.color), Color.green(s.color), Color.blue(s.color))
            val x = s.fx * w
            val y = s.fy * h
            val sz = s.sizeDp * dp
            c.drawRect(x, y, x + sz, y + sz, starPaint)
        }
        c.drawRect(0f, 0f, w, h, scanPaint)

        if (animateStars && isAttachedToWindow && windowVisibility == VISIBLE) {
            removeCallbacks(tick)
            postDelayed(tick, 120L)
        }
    }
}
