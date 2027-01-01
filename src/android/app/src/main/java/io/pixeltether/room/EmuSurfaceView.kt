package io.pixeltether.room

import android.content.Context
import android.opengl.GLES20
import android.opengl.GLSurfaceView
import android.util.AttributeSet
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10
import kotlin.math.floor
import kotlin.math.min

/** Shared minimal GLES 2.0 textured-quad helper (nearest filtering, zero per-frame allocations). */
internal class GlQuad {
    private var prog = 0
    private var aPos = -1
    private var aTex = -1
    private var uTex = -1
    private val verts: FloatBuffer = ByteBuffer.allocateDirect(16 * 4)
        .order(ByteOrder.nativeOrder()).asFloatBuffer()
    private val vdata = FloatArray(16)

    fun init() {
        val vs = compile(GLES20.GL_VERTEX_SHADER, VERT)
        val fs = compile(GLES20.GL_FRAGMENT_SHADER, FRAG)
        prog = GLES20.glCreateProgram()
        GLES20.glAttachShader(prog, vs)
        GLES20.glAttachShader(prog, fs)
        GLES20.glLinkProgram(prog)
        GLES20.glDeleteShader(vs)
        GLES20.glDeleteShader(fs)
        aPos = GLES20.glGetAttribLocation(prog, "aPos")
        aTex = GLES20.glGetAttribLocation(prog, "aTex")
        uTex = GLES20.glGetUniformLocation(prog, "uTex")
        GLES20.glPixelStorei(GLES20.GL_UNPACK_ALIGNMENT, 1)
    }

    fun createTexture(nearest: Boolean = true): Int {
        val ids = IntArray(1)
        GLES20.glGenTextures(1, ids, 0)
        val id = ids[0]
        val filt = if (nearest) GLES20.GL_NEAREST else GLES20.GL_LINEAR
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, id)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MIN_FILTER, filt)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_MAG_FILTER, filt)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE)
        GLES20.glTexParameteri(GLES20.GL_TEXTURE_2D, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE)
        return id
    }

    /** Draws [texId] into pixel rectangle ([left], [top], [width], [height]) in a ([viewW] x [viewH]) surface. */
    fun drawRect(texId: Int, left: Float, top: Float, width: Float, height: Float, viewW: Float, viewH: Float) {
        if (prog == 0 || texId == 0 || viewW <= 0f || viewH <= 0f) return
        val x0 = (left / viewW) * 2f - 1f
        val x1 = ((left + width) / viewW) * 2f - 1f
        val yTop = 1f - (top / viewH) * 2f
        val yBot = 1f - ((top + height) / viewH) * 2f
        vdata[0] = x0; vdata[1] = yTop; vdata[2] = 0f; vdata[3] = 0f
        vdata[4] = x0; vdata[5] = yBot; vdata[6] = 0f; vdata[7] = 1f
        vdata[8] = x1; vdata[9] = yTop; vdata[10] = 1f; vdata[11] = 0f
        vdata[12] = x1; vdata[13] = yBot; vdata[14] = 1f; vdata[15] = 1f
        verts.clear()
        verts.put(vdata)
        verts.position(0)

        GLES20.glUseProgram(prog)
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0)
        GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, texId)
        GLES20.glUniform1i(uTex, 0)

        verts.position(0)
        GLES20.glEnableVertexAttribArray(aPos)
        GLES20.glVertexAttribPointer(aPos, 2, GLES20.GL_FLOAT, false, 16, verts)

        verts.position(2)
        GLES20.glEnableVertexAttribArray(aTex)
        GLES20.glVertexAttribPointer(aTex, 2, GLES20.GL_FLOAT, false, 16, verts)

        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4)

        GLES20.glDisableVertexAttribArray(aPos)
        GLES20.glDisableVertexAttribArray(aTex)
    }

    private fun compile(type: Int, src: String): Int {
        val s = GLES20.glCreateShader(type)
        GLES20.glShaderSource(s, src)
        GLES20.glCompileShader(s)
        return s
    }

    companion object {
        private const val VERT = """
            attribute vec2 aPos;
            attribute vec2 aTex;
            varying vec2 vTex;
            void main() {
                gl_Position = vec4(aPos, 0.0, 1.0);
                vTex = aTex;
            }
        """
        private const val FRAG = """
            precision mediump float;
            uniform sampler2D uTex;
            varying vec2 vTex;
            void main() {
                gl_FragColor = texture2D(uTex, vTex);
            }
        """
    }
}

/**
 * GLES 2.0 surface for the generic frontend (RGB565 or RGBA) using RENDERMODE_WHEN_DIRTY:
 * frames arrive from the native triple buffer and trigger requestRender() with no polling sleeps.
 */
class EmuSurfaceView @JvmOverloads constructor(c: Context, a: AttributeSet? = null) : GLSurfaceView(c, a) {
    /** fraction of the height kept free at the bottom in portrait (on-screen controls) */
    @Volatile var bottomReserve = 0f
        set(v) {
            if (field != v) {
                field = v
                requestRender()
            }
        }

    /** PS1 and N64: the picture takes all the room there is, filtered. Else whole multiples of the system's lines, sharp */
    @Volatile var smooth = false

    private val renderer = EmuRenderer()

    init {
        setEGLContextClientVersion(2)
        preserveEGLContextOnPause = true
        setRenderer(renderer)
        renderMode = RENDERMODE_WHEN_DIRTY
    }

    fun redraw() { requestRender() }

    /** Called from the native frame callback on the emulation thread; wakes the GL thread immediately. */
    fun onNativeFrame() { requestRender() }

    private inner class EmuRenderer : Renderer {
        private val quad = GlQuad()
        private var buf: ByteBuffer = ByteBuffer.allocateDirect(1024 * 1024 * 4).order(ByteOrder.nativeOrder())
        private var texId = 0
        private var texW = 0
        private var texH = 0
        private var texFmt = -1
        private var lastW = 0
        private var lastH = 0
        private var lastFmt = -1
        private var aspect = 1f
        private var hasFrame = false
        private var viewW = 0
        private var viewH = 0

        override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
            quad.init()
            texId = quad.createTexture(nearest = !smooth)
            texW = 0; texH = 0; texFmt = -1
            GLES20.glClearColor(0f, 0f, 0f, 1f)
        }

        override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) {
            viewW = width; viewH = height
            GLES20.glViewport(0, 0, width, height)
        }

        override fun onDrawFrame(gl: GL10?) {
            var r = Frontend.frame(buf)
            if (r < 0L && r > -(64L shl 20)) {
                buf = ByteBuffer.allocateDirect((-r).toInt()).order(ByteOrder.nativeOrder())
                texW = 0                                        // (the last picture is gone with the old one)
                r = Frontend.frame(buf)
            }
            if (r > 0L) {
                val w = (r and 0xFFFF).toInt()
                val h = ((r shr 16) and 0xFFFF).toInt()
                val fmt = ((r shr 32) and 0xFF).toInt()
                val asp = ((r ushr 40) and 0xFFFFFF).toInt() / 1000f
                if (w > 0 && h > 0) {
                    aspect = asp
                    upload(w, h, fmt)
                    lastW = w; lastH = h; lastFmt = fmt; hasFrame = true
                }
            } else if (hasFrame && texW == 0 && lastW > 0 && lastH > 0 && lastFmt >= 0) {
                upload(lastW, lastH, lastFmt)
            }

            GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT)
            if (!hasFrame || texW <= 0 || texH <= 0 || viewW <= 0 || viewH <= 0) return

            val W = viewW.toFloat()
            val fullH = viewH.toFloat()
            val portrait = fullH > W
            val reserve = bottomReserve
            val availH = if (portrait && reserve > 0f) fullH * (1f - reserve) else fullH
            val asp = if (aspect > 0.2f) aspect else texW.toFloat() / texH.toFloat()
            // fit display box aspect-correctly, snapping to an integer multiple of source lines when >= 1x
            var dh = min(availH, W / asp)
            var sc = dh / texH
            if (sc >= 1f && !smooth) {
                sc = floor(sc)
                dh = texH * sc
            }
            val dw = dh * asp
            val x = (W - dw) / 2f
            val y = if (portrait && reserve > 0f) (availH - dh) / 2f else (fullH - dh) / 2f
            quad.drawRect(texId, x, y, dw, dh, W, fullH)
        }

        private fun upload(w: Int, h: Int, fmt: Int) {
            val glFmt = if (fmt == 1) GLES20.GL_RGBA else GLES20.GL_RGB
            val glType = if (fmt == 1) GLES20.GL_UNSIGNED_BYTE else GLES20.GL_UNSIGNED_SHORT_5_6_5
            buf.position(0)
            GLES20.glBindTexture(GLES20.GL_TEXTURE_2D, texId)
            if (w != texW || h != texH || fmt != texFmt) {
                GLES20.glTexImage2D(GLES20.GL_TEXTURE_2D, 0, glFmt, w, h, 0, glFmt, glType, buf)
                texW = w; texH = h; texFmt = fmt
            } else {
                GLES20.glTexSubImage2D(GLES20.GL_TEXTURE_2D, 0, 0, 0, w, h, glFmt, glType, buf)
            }
        }
    }
}
