package io.pixeltether.room

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.opengl.GLES20
import android.opengl.GLSurfaceView
import android.opengl.GLUtils
import android.util.AttributeSet
import java.nio.ByteBuffer
import java.nio.ByteOrder
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.min

/**
 * GLES 2.0 surface for the room game screen (RENDERMODE_WHEN_DIRTY): uploads tapped RGB565 frames from
 * pt_host's wait-free triple buffers as GL textures and draws them aspect-correct (integer scale when one
 * game fits, nearest filtering) with no polling thread or fixed sleeps.
 */
class GameSurfaceView @JvmOverloads constructor(c: Context, a: AttributeSet? = null) : GLSurfaceView(c, a) {
    @Volatile private var slotMask = 0

    @Volatile var slots: List<Int> = emptyList()
        set(v) {
            field = v
            var m = 0
            for (s in v) if (s in 0..3) m = m or (1 shl s)
            slotMask = m
            requestRender()
        }

    @Volatile var names: Map<Int, String> = emptyMap()

    /** fraction of the height kept free at the bottom in portrait (on-screen controls) */
    @Volatile var bottomReserve = 0f
        set(v) {
            if (field != v) {
                field = v
                requestRender()
            }
        }

    private val renderer = GameRenderer()

    init {
        setEGLContextClientVersion(2)
        preserveEGLContextOnPause = true
        setRenderer(renderer)
        renderMode = RENDERMODE_WHEN_DIRTY
    }

    fun redraw() { requestRender() }

    /** Called on the room server thread whenever a tapped slot publishes a new frame. */
    fun onNativeFrame(slot: Int) {
        if (slot in 0..3 && (slotMask and (1 shl slot)) != 0) requestRender()
    }

    private class SlotState {
        var buf: ByteBuffer? = null
        var texId = 0
        var texW = 0
        var texH = 0
        var lastW = 0
        var lastH = 0
        var hasFrame = false
        var labelText = ""
        var labelTexId = 0
        var labelW = 0
        var labelH = 0

        fun ensureBuf(): ByteBuffer = buf ?: ByteBuffer.allocateDirect(512 * 512 * 2)
            .order(ByteOrder.nativeOrder()).also { buf = it }
    }

    private inner class GameRenderer : Renderer {
        private val quad = GlQuad()
        private val states = Array(4) { SlotState() }
        private var waitTexId = 0
        private var waitW = 0
        private var waitH = 0
        private var viewW = 0
        private var viewH = 0
        private val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            textSize = 14f * resources.displayMetrics.density
            setShadowLayer(3f, 1f, 1f, Color.BLACK)
        }

        override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
            quad.init()
            for (st in states) {
                st.texId = 0; st.texW = 0; st.texH = 0
                st.labelTexId = 0; st.labelText = ""
            }
            waitTexId = 0; waitW = 0; waitH = 0
            GLES20.glClearColor(0f, 0f, 0f, 1f)
            NativeHost.resetFrameSeq()
        }

        override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) {
            viewW = width; viewH = height
            GLES20.glViewport(0, 0, width, height)
        }

        override fun onDrawFrame(gl: GL10?) {
            GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
            val cur = slots
            val n = cur.size
            if (n == 0 || viewW <= 0 || viewH <= 0) return

            val W = viewW.toFloat()
            val fullH = viewH.toFloat()
            val portrait = fullH > W
            val reserve = bottomReserve
            val H = if (n == 1 && portrait && reserve > 0f) fullH * (1f - reserve) else fullH
            val cols = if (n == 1) 1 else if (n == 2 && portrait) 1 else 2
            val rows = ceil(n / cols.toDouble()).toInt()
            val cw = W / cols
            val ch = H / rows

            for ((i, s) in cur.withIndex()) {
                if (s !in 0..3) continue
                val st = states[s]
                val buf = st.ensureBuf()
                val r = NativeHost.frame(s, buf)
                if (r != 0L) {
                    val w = (r and 0xFFFF).toInt()
                    val h = ((r shr 16) and 0xFFFF).toInt()
                    val pitch = ((r shr 32) and 0xFFFF).toInt()
                    if (w > 0 && h > 0 && pitch == w * 2 && w * h * 2 <= buf.capacity()) {
                        uploadSlot(st, buf, w, h)
                        st.lastW = w; st.lastH = h; st.hasFrame = true
                    }
                } else if (st.hasFrame && st.texW == 0 && st.lastW > 0 && st.lastH > 0) {
                    uploadSlot(st, buf, st.lastW, st.lastH)
                }

                val cellLeft = (i % cols) * cw
                val cellTop = (i / cols) * ch
                if (!st.hasFrame || st.texW <= 0 || st.texH <= 0) {
                    drawWaitLabel(cellLeft, cellTop, cw, ch, W, fullH)
                    continue
                }

                var sc = min(cw / st.texW, ch / st.texH)
                if (n == 1 && sc >= 1f) sc = floor(sc)
                val dw = st.texW * sc
                val dh = st.texH * sc
                val x = cellLeft + (cw - dw) / 2f
                val y = cellTop + (ch - dh) / 2f
                quad.drawRect(st.texId, x, y, dw, dh, W, fullH)

                if (n > 1) {
                    val text = names[s] ?: "P${s + 1}"
                    drawSlotLabel(st, text, cellLeft + 8f, cellTop + 4f, W, fullH)
                }
            }
        }

        private fun uploadSlot(st: SlotState, buf: ByteBuffer, w: Int, h: Int) {
            if (st.texId == 0) st.texId = quad.createTexture(nearest = true)
            buf.position(0)
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, st.texId)
            if (w != st.texW || h != st.texH) {
                GLES20.glTexImage2D(GLES20.GL_TEXTURE_2D, 0, GLES20.GL_RGB, w, h, 0,
                    GLES20.GL_RGB, GLES20.GL_UNSIGNED_SHORT_5_6_5, buf)
                st.texW = w; st.texH = h
            } else {
                GLES20.glTexSubImage2D(GLES20.GL_TEXTURE_2D, 0, 0, 0, w, h,
                    GLES20.GL_RGB, GLES20.GL_UNSIGNED_SHORT_5_6_5, buf)
            }
        }

        private fun renderTextTexture(existingId: Int, text: String): Triple<Int, Int, Int> {
            val fm = labelPaint.fontMetrics
            val pad = 8
            val bw = (ceil(labelPaint.measureText(text)).toInt() + pad * 2).coerceAtLeast(16)
            val bh = (ceil(fm.descent - fm.ascent).toInt() + pad * 2).coerceAtLeast(16)
            val bm = Bitmap.createBitmap(bw, bh, Bitmap.Config.ARGB_8888)
            val cv = Canvas(bm)
            cv.drawColor(Color.TRANSPARENT)
            cv.drawText(text, pad.toFloat(), pad - fm.ascent, labelPaint)
            val id = if (existingId != 0) existingId else quad.createTexture(nearest = false)
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, id)
            GLUtils.texImage2D(GLES20.GL_TEXTURE_2D, 0, bm, 0)
            bm.recycle()
            return Triple(id, bw, bh)
        }

        private fun drawBlended(texId: Int, x: Float, y: Float, w: Float, h: Float, viewW: Float, viewH: Float) {
            GLES20.glEnable(GLES20.GL_BLEND)
            GLES20.glBlendFunc(GLES20.GL_SRC_ALPHA, GLES20.GL_ONE_MINUS_SRC_ALPHA)
            quad.drawRect(texId, x, y, w, h, viewW, viewH)
            GLES20.glDisable(GLES20.GL_BLEND)
        }

        private fun drawSlotLabel(st: SlotState, text: String, x: Float, y: Float, viewW: Float, viewH: Float) {
            if (st.labelTexId == 0 || st.labelText != text) {
                val (id, w, h) = renderTextTexture(st.labelTexId, text)
                st.labelTexId = id; st.labelW = w; st.labelH = h; st.labelText = text
            }
            drawBlended(st.labelTexId, x, y, st.labelW.toFloat(), st.labelH.toFloat(), viewW, viewH)
        }

        private fun drawWaitLabel(cellLeft: Float, cellTop: Float, cw: Float, ch: Float, viewW: Float, viewH: Float) {
            if (waitTexId == 0) {
                val (id, w, h) = renderTextTexture(0, context.getString(R.string.waiting_video))
                waitTexId = id; waitW = w; waitH = h
            }
            val x = cellLeft + (cw - waitW) / 2f
            val y = cellTop + (ch - waitH) / 2f
            drawBlended(waitTexId, x, y, waitW.toFloat(), waitH.toFloat(), viewW, viewH)
        }
    }
}
