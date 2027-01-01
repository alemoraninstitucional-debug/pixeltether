package io.pixeltether.room

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.abs
import kotlin.math.hypot

class GfxApiTest {
    private fun never(): Int = throw AssertionError("the test must not run")
    private fun axis(s: Long, i: Int) = (s shr (16 * i)).toShort().toInt()
    private fun bit(b: Int) = 1 shl b

    @Test fun choice() {
        fun used(set: Int, rc: Int, s: Sys = Sys.N64) = GfxApi.useVulkan(s, set, true, false) { rc }
        for (s in listOf(Sys.N64, Sys.PSX)) {
            assertTrue(used(GfxApi.AUTO, 0, s)); assertTrue(used(GfxApi.VULKAN, 0, s))
            for (rc in listOf(-1, 5)) { assertFalse(used(GfxApi.AUTO, rc, s)); assertTrue(used(GfxApi.VULKAN, rc, s)) }
            for (rc in listOf(2, 3, 4, 139)) { assertFalse(used(GfxApi.AUTO, rc, s)); assertFalse(used(GfxApi.VULKAN, rc, s)) }
            assertFalse(GfxApi.useVulkan(s, GfxApi.AUTO, true, true, ::never))
            assertTrue(GfxApi.useVulkan(s, GfxApi.VULKAN, true, true) { 0 })
            for (set in listOf(GfxApi.AUTO, GfxApi.VULKAN)) assertFalse(GfxApi.useVulkan(s, set, false, false, ::never))
            assertFalse(GfxApi.useVulkan(s, GfxApi.OPENGL, true, false, ::never))
        }
        // a GPU without what the N64 emulator needs still draws PS1
        for (set in listOf(GfxApi.AUTO, GfxApi.VULKAN)) { assertFalse(used(set, 6, Sys.N64)); assertTrue(used(set, 6, Sys.PSX)) }
    }

    @Test fun gamepadAsN64() {
        assertEquals(bit(GamepadMap.B), N64Pad.fromGamepad(bit(GamepadMap.A)))
        assertEquals(bit(GamepadMap.Y), N64Pad.fromGamepad(bit(GamepadMap.X)))
        assertEquals(bit(N64Pad.C_DOWN), N64Pad.fromGamepad(bit(GamepadMap.B)))
        assertEquals(bit(N64Pad.C_LEFT), N64Pad.fromGamepad(bit(GamepadMap.Y)))
        assertEquals(bit(GamepadMap.L2), N64Pad.fromGamepad(bit(GamepadMap.R2)))
        // Select would change the emulator's button scheme, R2 its C mode: neither reaches it
        assertEquals(0, N64Pad.fromGamepad(bit(GamepadMap.SELECT)))
        val same = bit(GamepadMap.START) or bit(GamepadMap.L) or bit(GamepadMap.R) or bit(GamepadMap.UP)
        assertEquals(same, N64Pad.fromGamepad(same))
    }

    @Test fun sticks() {
        assertEquals(0L, N64Pad.sticks(0, 0.05f, -0.05f, 0f, 0f))
        val s = N64Pad.sticks(0, -1f, 0f, 0f, 0f)
        assertEquals(listOf(-32767, 0, 0, 0), (0..3).map { axis(s, it) })
        val c = N64Pad.sticks(bit(N64Pad.C_UP) or bit(N64Pad.C_RIGHT), 0f, 1f, 0f, 0f)
        assertEquals(listOf(0, 32767, 32767, -32767), (0..3).map { axis(c, it) })
        assertEquals(0, axis(N64Pad.sticks(bit(N64Pad.C_LEFT) or bit(N64Pad.C_RIGHT), 0f, 0f, 0f, 0f), 2))
    }

    /** every N64 control has its place in every preset, and no two overlap on the usual screens */
    @Test fun n64Layout() {
        val ids = PadLayouts.specs(Sys.N64).map { it.id }
        assertEquals(listOf("stick", "dpad", "a", "b", "cu", "cd", "cl", "cr", "z", "l", "r", "start"), ids)
        fun half(k: PadControlKind): Pair<Float, Float> = when (k) {
            PadControlKind.DPAD -> 1.7f to 1.7f; PadControlKind.FACE -> 0.95f to 0.95f; PadControlKind.STICK -> 1.55f to 1.55f
            PadControlKind.META -> 1.5f to 0.45f; else -> 1.7f to 0.6f
        }
        for ((w, h) in listOf(2400f to 1080f, 1920f to 1080f, 1080f to 2400f, 1080f to 1920f)) for (p in PadPreset.CHOICES) {
            val u = minOf(w / 12f, h / 7f)
            val lay = PadLayouts.preset(Sys.N64, w > h, p)
            val at = PadLayouts.specs(Sys.N64).map { sp ->
                val it = lay.item(sp.id); assertNotNull(sp.id, it); Triple(sp, it!!.x * w to it.y * h, half(sp.kind).let { e -> e.first * u * it.scale to e.second * u * it.scale })
            }
            for (i in at.indices) for (j in 0 until i) {
                val (a, pa, ea) = at[i]; val (b, pb, eb) = at[j]
                val dx = abs(pa.first - pb.first); val dy = abs(pa.second - pb.second)
                val flat = { k: PadControlKind -> k == PadControlKind.SHOULDER || k == PadControlKind.META }
                val apart = if (flat(a.kind) || flat(b.kind)) dx >= ea.first + eb.first - 1 || dy >= ea.second + eb.second - 1
                            else hypot(dx, dy) >= ea.first + eb.first - 1
                assertTrue("${a.id} and ${b.id} overlap, $w x $h $p", apart)
            }
        }
    }
}
