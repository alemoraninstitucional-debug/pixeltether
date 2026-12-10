package io.pixeltether.room

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.RectF
import android.os.SystemClock
import android.util.AttributeSet
import android.view.SurfaceHolder
import android.view.SurfaceView
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.min

/**
 * Blits the RGB565 frames of one or more slots: a render thread polls NativeHost.frame (~60 Hz) into Bitmaps and
 * draws them aspect-correct (integer scale when one game fits), in a grid when there are several.
 */
class GameSurfaceView @JvmOverloads constructor(c: Context, a: AttributeSet? = null) : SurfaceView(c, a),
    SurfaceHolder.Callback {
    @Volatile var slots: List<Int> = emptyList()
    @Volatile var names: Map<Int, String> = emptyMap()
    /** fraction of the height kept free at the bottom in portrait (on-screen controls) */
    @Volatile var bottomReserve = 0f
    @Volatile private var force = true
    private var thread: Thread? = null
    @Volatile private var running = false

    init { holder.addCallback(this) }

    override fun surfaceCreated(h: SurfaceHolder) {
        force = true; running = true
        thread = Thread({ loop(h) }, "pt-render").also { it.start() }
    }

    override fun surfaceChanged(h: SurfaceHolder, f: Int, w: Int, hh: Int) { force = true }

    override fun surfaceDestroyed(h: SurfaceHolder) {
        running = false
        try { thread?.join(1000) } catch (_: InterruptedException) {}
        thread = null
    }

    fun redraw() { force = true }

    private fun loop(h: SurfaceHolder) {
        val bufs = HashMap<Int, ByteBuffer>()
        val bmps = HashMap<Int, Bitmap>()
        var last: List<Int>? = null
        val paint = Paint()
        val label = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.WHITE; textSize = 14f * resources.displayMetrics.density
            setShadowLayer(3f, 1f, 1f, Color.BLACK) }
        while (running) {
            val t0 = SystemClock.uptimeMillis()
            val cur = slots
            var changed = force || cur != last
            force = false; last = cur
            for (s in cur) {
                val buf = bufs.getOrPut(s) { ByteBuffer.allocateDirect(512 * 512 * 2).order(ByteOrder.nativeOrder()) }
                val r = NativeHost.frame(s, buf)
                if (r == 0L) continue
                val w = (r and 0xFFFF).toInt(); val hh = ((r shr 16) and 0xFFFF).toInt()
                val pitch = ((r shr 32) and 0xFFFF).toInt()
                if (w <= 0 || hh <= 0 || pitch != w * 2 || w * hh * 2 > buf.capacity()) continue
                var bm = bmps[s]
                if (bm == null || bm.width != w || bm.height != hh) {
                    bm = Bitmap.createBitmap(w, hh, Bitmap.Config.RGB_565); bmps[s] = bm
                }
                buf.rewind()
                bm.copyPixelsFromBuffer(buf)
                changed = true
            }
            if (changed) draw(h, cur, bmps, paint, label)
            val dt = SystemClock.uptimeMillis() - t0
            if (dt < 16) try { Thread.sleep(16 - dt) } catch (_: InterruptedException) {}
        }
        bmps.values.forEach { it.recycle() }
    }

    private fun draw(h: SurfaceHolder, cur: List<Int>, bmps: Map<Int, Bitmap>, paint: Paint, label: Paint) {
        val cv: Canvas = try { h.lockCanvas() } catch (_: Exception) { null } ?: return
        try {
            cv.drawColor(Color.BLACK)
            val W = cv.width.toFloat(); var H = cv.height.toFloat()
            val n = cur.size
            if (n == 0) return
            val portrait = H > W
            if (n == 1 && portrait && bottomReserve > 0f) H *= (1f - bottomReserve)
            val cols = if (n == 1) 1 else if (n == 2 && portrait) 1 else 2
            val rows = ceil(n / cols.toDouble()).toInt()
            val cw = W / cols; val ch = H / rows
            for ((i, s) in cur.withIndex()) {
                val cell = RectF((i % cols) * cw, (i / cols) * ch, (i % cols + 1) * cw, (i / cols + 1) * ch)
                val bm = bmps[s]
                if (bm == null) {
                    label.textAlign = Paint.Align.CENTER
                    cv.drawText(context.getString(R.string.waiting_video), cell.centerX(), cell.centerY(), label)
                    continue
                }
                var sc = min(cell.width() / bm.width, cell.height() / bm.height)
                val integer = n == 1 && sc >= 1f
                if (integer) sc = floor(sc)
                val dw = bm.width * sc; val dh = bm.height * sc
                val x = cell.centerX() - dw / 2
                val y = if (n == 1 && portrait && bottomReserve > 0f) cell.top + (cell.height() - dh) / 2 else cell.centerY() - dh / 2
                paint.isFilterBitmap = !integer
                cv.drawBitmap(bm, Rect(0, 0, bm.width, bm.height), RectF(x, y, x + dw, y + dh), paint)
                if (n > 1) {
                    label.textAlign = Paint.Align.LEFT
                    cv.drawText(names[s] ?: "P${s + 1}", cell.left + 8f, cell.top + label.textSize + 4f, label)
                }
            }
        } finally { h.unlockCanvasAndPost(cv) }
    }
}
