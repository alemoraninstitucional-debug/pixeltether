package io.pixeltether.room

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.os.SystemClock
import android.util.AttributeSet
import android.view.View
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.min
import kotlin.math.sin

/** Pixelthe, the PixelTether mascot (same pixel art as the console app's ui/buddy.py): a happy purple handheld. */
class PixeltheView @JvmOverloads constructor(ctx: Context, attrs: AttributeSet? = null) : View(ctx, attrs) {
    enum class Mode { HAPPY, WORKING, SUCCESS, SCARED, FLOAT, LOOK, IDLE }   // IDLE: standing still, smiling

    var mode = Mode.FLOAT
        set(v) { if (field != v) { field = v; t0 = SystemClock.uptimeMillis() } }
    private var t0 = SystemClock.uptimeMillis()

    private val grid = arrayOf(
        ".BBBBBBBBBBBBBB.", "BhhhhhhhhhhhhhhB", "BBSSSSSSSSSSSSBB", "BBSLLLLLLLLLLSBB", "BBSLLLLLLLLLLSBB",
        "BBSLLLLLLLLLLSBB", "BBSLLLLLLLLLLSBB", "BBSLLLLLLLLLLSBB", "BBSLLLLLLLLLLSBB", "BBSLLLLLLLLLLSBB",
        "BBSLLLLLLLLLLSBB", "BBSSSSSSSSSSSSBB", "BBBBBBBBBBBBBBBB", "BBBBBBBBBBBBBBBB", "BBBDBBBBBBBBKBBB",
        "BBDDDBBBBBBKBKBB", "BBBDBBBBBBBBKBBB", "BBBBBBBBBBBBBBBB", "BBBBBBDDBDDBBBBB", "BBBBBBBBBBBBBBBB",
        "BBBBBBBBBBDBDBDB", "BBBBBBBBBBBBBBBB", "BBBBBBBBBBBBBBBB", ".BBBBBBBBBBBBBB.")
    private val faces = mapOf(
        "happy" to arrayOf("..........", "..X....X..", ".X.X..X.X.", "..........", ".P......P.", "..X....X..", "...XXXX...", ".........."),
        "working" to arrayOf("..........", "........W.", ".XX....XX.", "..........", "..........", "....XX....", "....XX....", ".........."),
        "scared" to arrayOf("..........", ".XXX..XXX.", ".X.X..X.X.", ".XXX..XXX.", "..........", "....XX....", "...X..X...", "....XX...."),
        "success" to arrayOf("..........", "..X....X..", ".XXX..XXX.", "..X....X..", ".P......P.", "..XXXXXX..", "...XXXX...", ".........."),
        "look_l" to arrayOf("..........", "..........", "XX....XX..", "XX....XX..", ".P......P.", "..........", "...XXXX...", ".........."),
        "look_c" to arrayOf("..........", "..........", ".XX....XX.", ".XX....XX.", ".P......P.", "..........", "...XXXX...", ".........."),
        "look_r" to arrayOf("..........", "..........", "..XX....XX", "..XX....XX", ".P......P.", "..........", "...XXXX...", ".........."))

    private fun rgb(r: Int, g: Int, b: Int) = Color.rgb(r, g, b)
    private fun mix(a: Int, b: Int, t: Float) = Color.rgb(
        (Color.red(a) + (Color.red(b) - Color.red(a)) * t).toInt(),
        (Color.green(a) + (Color.green(b) - Color.green(a)) * t).toInt(),
        (Color.blue(a) + (Color.blue(b) - Color.blue(a)) * t).toInt())
    private val body = rgb(157, 140, 240); private val white = rgb(255, 255, 255); private val ink = rgb(28, 26, 51)
    private val lcd = rgb(158, 226, 216); private val heart = rgb(255, 107, 138); private val wifi = rgb(67, 209, 192)
    private val colors = mapOf('B' to body, 'h' to mix(body, white, 0.35f), 'S' to rgb(21, 19, 42), 'L' to lcd,
        'D' to ink, 'K' to mix(ink, white, 0.15f), 'X' to ink, 'P' to mix(heart, lcd, 0.25f), 'W' to wifi)
    private val sparks = intArrayOf(rgb(255, 207, 90), wifi, heart, white)
    private val paint = Paint().apply { isAntiAlias = false }

    /** two Pixelthes (purple and teal) joined by a link cable with a pulse running along it: multiplayer */
    var duo = false
        set(v) { if (field != v) { field = v; invalidate() } }
    private val body2 = rgb(67, 209, 192)
    private val cable = rgb(255, 207, 90)

    override fun onDraw(c: Canvas) {
        super.onDraw(c)
        val t = (SystemClock.uptimeMillis() - t0) / 1000f
        if (!duo) {
            val u = min(width / 26f, height / 40f)                 // pixel unit
            drawBuddy(c, width / 2f, height - 4 * u, u, t, body, 0)
        } else {
            val u = min(width / 52f, height / 40f)
            val ground = height - 4 * u
            val left = width / 2f - 12 * u; val right = width / 2f + 12 * u
            // the cable first (behind them): out of each handheld's side, sagging between them, pixel steps
            paint.color = cable
            val y0 = ground - 10 * u
            var x = left + 8 * u
            while (x < right - 8 * u) {
                val k = (x - (left + 8 * u)) / (16 * u)                  // 0..1 along the cable
                val sag = (sin(k * PI).toFloat() * 3f).toInt()
                c.drawRect(x, y0 + sag * u, x + u, y0 + (sag + 1) * u, paint)
                x += u
            }
            // a data pulse travelling along the cable, back and forth
            val k = ((t * 0.8f) % 2f).let { if (it > 1f) 2f - it else it }
            val px = left + 8 * u + k * 15 * u
            val ps = (sin(k * PI).toFloat() * 3f).toInt()
            paint.color = white
            c.drawRect(px - u * 0.5f, y0 + (ps - 0.5f) * u, px + u * 1.5f, y0 + (ps + 1.5f) * u, paint)
            drawBuddy(c, left, ground, u, t, body, 0)
            drawBuddy(c, right, ground, u, t + 0.45f, body2, 1)
        }
        postInvalidateOnAnimation()
    }

    /** one Pixelthe centred on cx, standing on `ground`; `tint` replaces the purple body (the second player) */
    private fun drawBuddy(c: Canvas, cx: Float, ground: Float, u: Float, t: Float, tint: Int, side: Int) {
        val (period, jump, nspark) = when (mode) {
            Mode.HAPPY -> Triple(1.25f, 9f, 3); Mode.WORKING -> Triple(0.8f, 2.5f, 0)
            Mode.SUCCESS -> Triple(0.9f, 18f, 4); Mode.SCARED -> Triple(0.9f, 0f, 0)
            Mode.FLOAT -> Triple(2.4f, 4f, 2); Mode.LOOK -> Triple(2.8f, 2f, 0); Mode.IDLE -> Triple(1f, 0f, 0)
        }
        val phase = (t % period) / period
        val floating = mode == Mode.FLOAT || mode == Mode.LOOK
        val lift = if (floating) (sin(phase * 2 * PI).toFloat() * 0.5f + 0.5f) * jump else sin(phase * PI).toFloat() * jump
        val squash = if (!floating && jump > 0 && phase < 0.08f) 1f - 0.12f * (1f - phase / 0.08f) else 1f
        val shiver = if (mode == Mode.SCARED) (if ((t * 20).toInt() % 2 == 0) 0.3f else -0.3f) else 0f
        val ox = cx - 8 * u + shiver * u
        val oy = ground - (24 * squash + lift) * u
        // shadow
        paint.color = mix(rgb(30, 26, 63), ink, 0.6f)
        val sw = 12f - lift / 3f
        c.drawRect(cx - sw / 2 * u, ground + u, cx + sw / 2 * u, ground + 2 * u, paint)
        // body
        for ((y, row) in grid.withIndex()) for ((x, ch) in row.withIndex()) {
            val col = when (ch) { 'B' -> tint; 'h' -> mix(tint, white, 0.35f); else -> colors[ch] } ?: continue
            paint.color = col
            c.drawRect(ox + x * u, oy + y * u * squash, ox + (x + 1) * u, oy + (y + 1) * u * squash + 0.5f, paint)
        }
        // face on the screen (10 x 8 units at 3,3); in a duo they look at each other while looking around
        val key = when (mode) {
            Mode.HAPPY, Mode.FLOAT, Mode.IDLE -> "happy"; Mode.WORKING -> "working"; Mode.SCARED -> "scared"
            Mode.SUCCESS -> "success"
            Mode.LOOK -> if (duo) (if (side == 0) "look_r" else "look_l")
                         else arrayOf("look_c", "look_l", "look_c", "look_r")[((t / 0.7f).toInt()) % 4]
        }
        for ((y, row) in faces[key]!!.withIndex()) for ((x, ch) in row.withIndex()) {
            val col = colors[ch] ?: continue
            paint.color = col
            c.drawRect(ox + (3 + x) * u, oy + (3 + y) * u * squash, ox + (4 + x) * u, oy + (4 + y) * u * squash + 0.5f, paint)
        }
        // sparkles
        for (i in 0 until nspark) {
            val a = ((t * 1.3f + i * 0.37f) % 1f)
            paint.color = sparks[i % sparks.size]
            val sx = cx + (if (i % 2 == 0) -1 else 1) * (10 + i * 2) * u
            val sy = oy + (4 + i * 5) * u - a * 6 * u
            val s = (1f - abs(a - 0.5f) * 2f) * u
            c.drawRect(sx - s / 2, sy - s / 2, sx + s / 2, sy + s / 2, paint)
        }
    }
}
