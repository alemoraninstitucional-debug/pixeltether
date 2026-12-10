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
import kotlin.math.floor
import kotlin.math.min

/** Draws the frames of the generic frontend (RGB565 or RGBA), aspect-correct, integer scale when it fits. */
class EmuSurfaceView @JvmOverloads constructor(c: Context, a: AttributeSet? = null) : SurfaceView(c, a),
    SurfaceHolder.Callback {
    /** fraction of the height kept free at the bottom in portrait (on-screen controls) */
    @Volatile var bottomReserve = 0f
    @Volatile private var force = true
    private var thread: Thread? = null
    @Volatile private var running = false

    init { holder.addCallback(this) }

    override fun surfaceCreated(h: SurfaceHolder) {
        force = true; running = true
        thread = Thread({ loop(h) }, "pt-emu-render").also { it.start() }
    }

    override fun surfaceChanged(h: SurfaceHolder, f: Int, w: Int, hh: Int) { force = true }

    override fun surfaceDestroyed(h: SurfaceHolder) {
        running = false
        try { thread?.join(1000) } catch (_: InterruptedException) {}
        thread = null
    }

    fun redraw() { force = true }

    private fun loop(h: SurfaceHolder) {
        val buf = ByteBuffer.allocateDirect(1024 * 1024 * 4).order(ByteOrder.nativeOrder())
        var bm: Bitmap? = null
        var aspect = 1f
        val paint = Paint()
        while (running) {
            val t0 = SystemClock.uptimeMillis()
            var changed = force
            force = false
            val r = Frontend.frame(buf)
            if (r != 0L) {
                val w = (r and 0xFFFF).toInt(); val hh = ((r shr 16) and 0xFFFF).toInt()
                val fmt = ((r shr 32) and 0xFF).toInt()
                aspect = ((r ushr 40) and 0xFFFFFF).toInt() / 1000f
                val cfg = if (fmt == 1) Bitmap.Config.ARGB_8888 else Bitmap.Config.RGB_565
                if (w > 0 && hh > 0) {
                    val b = bm
                    if (b == null || b.width != w || b.height != hh || b.config != cfg) {
                        b?.recycle(); bm = Bitmap.createBitmap(w, hh, cfg)
                    }
                    buf.rewind()
                    bm!!.copyPixelsFromBuffer(buf)
                    changed = true
                }
            }
            val b = bm
            if (changed && b != null) draw(h, b, aspect, paint)
            val dt = SystemClock.uptimeMillis() - t0
            if (dt < 8) try { Thread.sleep(8 - dt) } catch (_: InterruptedException) {}
        }
        bm?.recycle()
    }

    private fun draw(h: SurfaceHolder, bm: Bitmap, aspect: Float, paint: Paint) {
        val cv: Canvas = try { h.lockCanvas() } catch (_: Exception) { null } ?: return
        try {
            cv.drawColor(Color.BLACK)
            val w = cv.width.toFloat(); var hh = cv.height.toFloat()
            val portrait = hh > w
            if (portrait && bottomReserve > 0f) hh *= (1f - bottomReserve)
            val asp = if (aspect > 0.2f) aspect else bm.width.toFloat() / bm.height
            // fit the display box (aspect-correct), then snap the height to a whole number of source lines when >= 1x
            var dh = min(hh, w / asp)
            var sc = dh / bm.height
            val integer = sc >= 1f
            if (integer) { sc = floor(sc); dh = bm.height * sc }
            val dw = dh * asp
            val x = (w - dw) / 2
            val y = if (portrait && bottomReserve > 0f) (hh - dh) / 2 else (cv.height - dh) / 2
            paint.isFilterBitmap = !integer
            cv.drawBitmap(bm, Rect(0, 0, bm.width, bm.height), RectF(x, y, x + dw, y + dh), paint)
        } finally { h.unlockCanvasAndPost(cv) }
    }
}
