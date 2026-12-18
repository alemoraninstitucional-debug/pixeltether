package io.pixeltether.room

import android.view.KeyEvent
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.IOException
import java.io.InputStream

class NativeGamesTest {

    /** Fake stream that tracks how many bytes were read and fails if the validator ever reads past [maxAllowed]. */
    private class BoundedInputStream(
        private val data: ByteArray,
        private val maxChunk: Int = 64,
        private val maxAllowed: Int = MeleeDiscValidator.HEADER_READ_BYTES,
    ) : InputStream() {
        var bytesRead = 0
            private set
        var closed = false
            private set

        override fun read(): Int {
            if (bytesRead >= data.size) return -1
            check(bytesRead < maxAllowed) { "Validator read past $maxAllowed bytes" }
            return data[bytesRead++].toInt() and 0xFF
        }

        override fun read(b: ByteArray, off: Int, len: Int): Int {
            if (bytesRead >= data.size) return -1
            val remaining = data.size - bytesRead
            val n = minOf(len, remaining, maxChunk)
            check(bytesRead + n <= maxAllowed) { "Validator requested ${bytesRead + n} bytes (> $maxAllowed)" }
            System.arraycopy(data, bytesRead, b, off, n)
            bytesRead += n
            return n
        }

        override fun close() {
            closed = true
        }
    }

    private fun makeHeader(id: String, discNum: Int = 0, version: Int = 0x02, extraBytes: Int = 64): ByteArray {
        val idBytes = id.toByteArray(Charsets.US_ASCII)
        val buf = ByteArray(8 + extraBytes)
        System.arraycopy(idBytes, 0, buf, 0, minOf(6, idBytes.size))
        buf[6] = discNum.toByte()
        buf[7] = version.toByte()
        return buf
    }

    // ---- 1. Melee disc validator (fake streams, 8-byte header only)

    @Test
    fun meleeValidatorAcceptsValidIsoAndReadsOnly8Bytes() {
        val stream = BoundedInputStream(makeHeader("GALE01", discNum = 0, version = 0x02, extraBytes = 1024))
        val res = MeleeDiscValidator.validate("Super Smash Bros. Melee (USA) (En,Ja) (Rev 2).iso") { stream }
        assertEquals(NativeFileValidation.Valid, res)
        assertTrue(res.accepted)
        assertEquals(8, stream.bytesRead)
        assertTrue(stream.closed)
    }

    @Test
    fun meleeValidatorAcceptsValidGcmWithChunkedReads() {
        val stream = BoundedInputStream(makeHeader("GALE01", discNum = 0, version = 0x02), maxChunk = 2)
        val res = MeleeDiscValidator.validate("MELEE.GCM") { stream }
        assertEquals(NativeFileValidation.Valid, res)
        assertEquals(8, stream.bytesRead)
        assertTrue(stream.closed)
    }

    @Test
    fun meleeValidatorDefersCompressedCisoAndRvz() {
        var opened = false
        val ciso = MeleeDiscValidator.validate("melee.ciso") { opened = true; ByteArrayInputStream(ByteArray(0)) }
        val rvz = MeleeDiscValidator.validate("Melee.RVZ") { opened = true; ByteArrayInputStream(ByteArray(0)) }
        assertEquals(NativeFileValidation.Deferred, ciso)
        assertEquals(NativeFileValidation.Deferred, rvz)
        assertTrue(ciso.accepted && rvz.accepted)
        assertFalse(opened)
    }

    @Test
    fun meleeValidatorRejectsWrongExtension() {
        val zip = MeleeDiscValidator.validate("melee.zip") { ByteArrayInputStream(makeHeader("GALE01")) }
        val none = MeleeDiscValidator.validate("melee") { ByteArrayInputStream(makeHeader("GALE01")) }
        assertTrue(zip is NativeFileValidation.InvalidExtension)
        assertTrue(none is NativeFileValidation.InvalidExtension)
        assertFalse(zip.accepted)
    }

    @Test
    fun meleeValidatorRejectsWrongGameIdAndVersion() {
        val pal = MeleeDiscValidator.validate("melee_pal.iso") {
            ByteArrayInputStream(makeHeader("GALP01", version = 0x02))
        }
        assertEquals(NativeFileValidation.WrongHeader("GALP01"), pal)

        val v100 = MeleeDiscValidator.validate("melee_100.iso") {
            ByteArrayInputStream(makeHeader("GALE01", version = 0x00))
        }
        assertEquals(NativeFileValidation.WrongVersion(0), v100)

        val v101 = MeleeDiscValidator.validate("melee_101.gcm") {
            ByteArrayInputStream(makeHeader("GALE01", version = 0x01))
        }
        assertEquals(NativeFileValidation.WrongVersion(1), v101)
    }

    @Test
    fun meleeValidatorHandlesShortAndUnreadableStreams() {
        val shortRes = MeleeDiscValidator.validate("tiny.iso") {
            ByteArrayInputStream("GALE01".toByteArray(Charsets.US_ASCII))
        }
        assertEquals(NativeFileValidation.TooShort, shortRes)

        val nullRes = MeleeDiscValidator.validate("missing.iso") { null }
        assertTrue(nullRes is NativeFileValidation.Unreadable)

        val errRes = MeleeDiscValidator.validate("broken.iso") { throw IOException("permission revoked") }
        assertTrue(errRes is NativeFileValidation.Unreadable)
    }

    // ---- 2. GameCube 8-byte pad encoding & physical controller mapping

    @Test
    fun gameCubeNeutralPadBytes() {
        val neutral = GameCubePad.neutralBytes()
        assertEquals(8, neutral.size)
        assertArrayEquals(
            byteArrayOf(0, 0, 0, 0, 0, 0, 0, 0),             // wire: sticks are signed around 0
            neutral
        )
        val decoded = GameCubePad.decode(neutral)
        assertEquals(0, decoded.buttons)
        assertEquals(128, decoded.stickX)
        assertEquals(128, decoded.stickY)
        assertEquals(128, decoded.cstickX)
        assertEquals(128, decoded.cstickY)
        assertEquals(0, decoded.triggerL)
        assertEquals(0, decoded.triggerR)
    }

    @Test
    fun gameCubePadEncodesAllButtonBitsAndAnalogValues() {
        val bits = listOf(
            GameCubePad.BIT_LEFT to 0x0001,
            GameCubePad.BIT_RIGHT to 0x0002,
            GameCubePad.BIT_DOWN to 0x0004,
            GameCubePad.BIT_UP to 0x0008,
            GameCubePad.BIT_Z to 0x0010,
            GameCubePad.BIT_R to 0x0020,
            GameCubePad.BIT_L to 0x0040,
            GameCubePad.BIT_A to 0x0100,
            GameCubePad.BIT_B to 0x0200,
            GameCubePad.BIT_X to 0x0400,
            GameCubePad.BIT_Y to 0x0800,
            GameCubePad.BIT_START to 0x1000,
        )
        for ((bit, expectedMask) in bits) {
            val raw = GameCubePad.encode(1 shl bit, 128, 128, 128, 128, 0, 0)
            // little-endian, as the Melee room transport sends it (native/netplay_room.cpp encode_room_pad)
            assertEquals((expectedMask and 0xFF).toByte(), raw[0])
            assertEquals(((expectedMask ushr 8) and 0xFF).toByte(), raw[1])
            assertEquals(0.toByte(), raw[2])                    // centred stick is 0 on the wire (signed)
            assertEquals(expectedMask, GameCubePad.decode(raw).buttons)
        }

        // Combined buttons + full sticks + triggers + masking of invalid bits (bit 7, bits 13..15)
        val combinedMask = GameCubePad.MASK_A or GameCubePad.MASK_L or GameCubePad.MASK_Z or GameCubePad.MASK_START or 0xE080
        val raw = GameCubePad.encode(combinedMask, 255, 0, 64, 192, 120, 255)
        val st = GameCubePad.decode(raw)
        assertEquals(GameCubePad.MASK_A or GameCubePad.MASK_L or GameCubePad.MASK_Z or GameCubePad.MASK_START, st.buttons)
        assertEquals(255, st.stickX)
        assertEquals(0, st.stickY)
        assertEquals(64, st.cstickX)
        assertEquals(192, st.cstickY)
        assertEquals(120, st.triggerL)
        assertEquals(255, st.triggerR)
    }

    @Test
    fun gameCubePhysicalControllerMappingAndAnalogTriggers() {
        assertEquals(GameCubePad.BIT_A, GameCubePad.mapPhysicalKey(KeyEvent.KEYCODE_BUTTON_A))
        assertEquals(GameCubePad.BIT_B, GameCubePad.mapPhysicalKey(KeyEvent.KEYCODE_BUTTON_B))
        assertEquals(GameCubePad.BIT_X, GameCubePad.mapPhysicalKey(KeyEvent.KEYCODE_BUTTON_X))
        assertEquals(GameCubePad.BIT_Y, GameCubePad.mapPhysicalKey(KeyEvent.KEYCODE_BUTTON_Y))
        assertEquals(GameCubePad.BIT_Z, GameCubePad.mapPhysicalKey(KeyEvent.KEYCODE_BUTTON_R1))
        assertEquals(GameCubePad.BIT_L, GameCubePad.mapPhysicalKey(KeyEvent.KEYCODE_BUTTON_L2))
        assertEquals(GameCubePad.BIT_R, GameCubePad.mapPhysicalKey(KeyEvent.KEYCODE_BUTTON_R2))
        assertEquals(GameCubePad.BIT_START, GameCubePad.mapPhysicalKey(KeyEvent.KEYCODE_BUTTON_START))
        assertEquals(GameCubePad.BIT_UP, GameCubePad.mapPhysicalKey(KeyEvent.KEYCODE_DPAD_UP))
        assertEquals(GameCubePad.BIT_DOWN, GameCubePad.mapPhysicalKey(KeyEvent.KEYCODE_DPAD_DOWN))
        assertEquals(GameCubePad.BIT_LEFT, GameCubePad.mapPhysicalKey(KeyEvent.KEYCODE_DPAD_LEFT))
        assertEquals(GameCubePad.BIT_RIGHT, GameCubePad.mapPhysicalKey(KeyEvent.KEYCODE_DPAD_RIGHT))

        // Left stick full up-right (Android Y = -1 is up -> GameCube stickY = 255),
        // Right stick (C-stick) full down-left (Android Y = +1 is down -> GameCube cstickY = 0),
        // L2 light pull (0.5 -> analog 128, digital L bit OFF), R2 full pull (1.0 -> analog 255, digital R bit ON),
        // Hat left (-1.0 -> LEFT bit ON)
        val st = GameCubePad.fromPhysical(
            buttonMask = GameCubePad.MASK_A or GameCubePad.MASK_L,
            leftX = 1.0f,
            leftY = -1.0f,
            rightX = -1.0f,
            rightY = 1.0f,
            lTrigger = 0.5f,
            rTrigger = 1.0f,
            hatX = -1.0f,
            hatY = 0f,
            deadzonePct = 10,
            hasAnalogL = true,
            hasAnalogR = true,
        )
        assertTrue((st.buttons and GameCubePad.MASK_A) != 0)
        assertTrue((st.buttons and GameCubePad.MASK_LEFT) != 0)
        assertTrue((st.buttons and GameCubePad.MASK_R) != 0)
        assertEquals(0, st.buttons and GameCubePad.MASK_L) // partial L pull stays light-shield (analog only)
        assertEquals(128, st.triggerL)
        assertEquals(255, st.triggerR)
        assertTrue(st.stickX > 200)
        assertTrue(st.stickY > 200)
        assertTrue(st.cstickX < 55)
        assertTrue(st.cstickY < 55)

        // Deadzone filters small stick drift back to exact center 128
        val drift = GameCubePad.fromPhysical(
            buttonMask = 0,
            leftX = 0.08f,
            leftY = -0.05f,
            rightX = 0.04f,
            rightY = 0.04f,
            lTrigger = 0f,
            rTrigger = 0f,
            deadzonePct = 10,
        )
        assertEquals(128, drift.stickX)
        assertEquals(128, drift.stickY)
        assertEquals(128, drift.cstickX)
        assertEquals(128, drift.cstickY)

        // Digital-only L2/R2 controller (no analog axes) sends full 255 + digital bit
        val dig = GameCubePad.fromPhysical(
            buttonMask = GameCubePad.MASK_L,
            leftX = 0f, leftY = 0f, rightX = 0f, rightY = 0f,
            lTrigger = 0f, rTrigger = 0f,
            hasAnalogL = false, hasAnalogR = false,
        )
        assertEquals(255, dig.triggerL)
        assertTrue((dig.buttons and GameCubePad.MASK_L) != 0)
        assertEquals(0, dig.triggerR)
    }

    // ---- 3. Settings -> PT_MELEE_* environment variables

    @Test
    fun meleeSettingsToEnvSoloAndRoomAndSanitization() {
        val defEnv = MeleeSettings().toEnv()
        assertEquals("solo", defEnv["PT_MELEE_MODE"])
        assertEquals("original", defEnv["PT_MELEE_SCREEN"])
        assertEquals("auto", defEnv["PT_MELEE_PERF"])
        assertEquals("10", defEnv["PT_MELEE_DEADZONE"])
        assertEquals("0", defEnv["PT_MELEE_SHOW_FPS"])
        assertFalse("MELEE_ONLINE_ROLE" in defEnv)
        assertFalse("PT_MELEE_ROOM" in defEnv)

        val customEnv = MeleeSettings(
            screen = MeleeSettings.SCREEN_ADAPTIVE,
            perf = MeleeSettings.PERF_PERFORMANCE,
            deadzone = 25,
            showFps = true,
        ).toEnv(mode = MeleeSettings.MODE_ROOM, roomHost = "127.0.0.1", roomPort = 47775)
        assertEquals("room", customEnv["PT_MELEE_MODE"])
        assertEquals("adaptive", customEnv["PT_MELEE_SCREEN"])
        assertEquals("performance", customEnv["PT_MELEE_PERF"])
        assertEquals("25", customEnv["PT_MELEE_DEADZONE"])
        assertEquals("1", customEnv["PT_MELEE_SHOW_FPS"])
        assertEquals("room", customEnv["MELEE_ONLINE_ROLE"])
        assertEquals("127.0.0.1:47775", customEnv["PT_MELEE_ROOM"])

        // Invalid / out-of-range settings sanitize safely
        val bad = MeleeSettings(screen = "stretched", perf = "ultra", deadzone = 99, showFps = false).toEnv()
        assertEquals("original", bad["PT_MELEE_SCREEN"])
        assertEquals("auto", bad["PT_MELEE_PERF"])
        assertEquals("30", bad["PT_MELEE_DEADZONE"])
        val neg = MeleeSettings(deadzone = -10).toEnv()
        assertEquals("0", neg["PT_MELEE_DEADZONE"])
    }

    // ---- 4. GameCube on-screen layout, GPU checks & free-space check

    @Test
    fun gameCubeLayoutPresetsAndOptionalDpad() {
        val defaultVisible = PadLayouts.gcSpecs(includeDpad = false)
        assertFalse(defaultVisible.any { it.id == "dpad" })
        assertEquals(
            setOf("stick", "cstick", "a", "b", "x", "y", "z", "l", "r", "start"),
            defaultVisible.map { it.id }.toSet()
        )
        val withDpad = PadLayouts.gcSpecs(includeDpad = true)
        assertTrue(withDpad.any { it.id == "dpad" && it.optional })

        for (landscape in listOf(true, false)) {
            val layout = PadLayouts.gcPreset(landscape, PadPreset.DEFAULT)
            assertEquals(PadLayouts.LAYOUT_GAMECUBE, layout.layoutId)
            val a = layout.item("a")!!
            val b = layout.item("b")!!
            val stick = layout.item("stick")!!
            val cstick = layout.item("cstick")!!
            assertTrue("A should be larger than B", a.scale > b.scale)
            assertTrue("C-stick should be smaller than main stick", cstick.scale < stick.scale)
        }
    }

    @Test
    fun gpuAndFreeSpaceChecks() {
        assertFalse(GpuCheck.isGles31Supported(0x00020000))
        assertFalse(GpuCheck.isGles31Supported(0x00030000))
        assertTrue(GpuCheck.isGles31Supported(0x00030001))
        assertTrue(GpuCheck.isGles31Supported(0x00030002))
        assertEquals("3.1", GpuCheck.formatGlEsVersion(0x00030001))

        assertTrue(GpuCheck.isSoftwareRenderer("Android Emulator OpenGL ES Translator (SwiftShader)"))
        assertTrue(GpuCheck.isSoftwareRenderer("llvmpipe (LLVM 15.0.0, 256 bits)"))
        assertFalse(GpuCheck.isSoftwareRenderer("Adreno (TM) 740"))
        assertFalse(GpuCheck.isSoftwareRenderer("Mali-G710"))

        val discBytes = 1_459_978_240L
        assertFalse(NativeGames.hasEnoughSpace(discBytes, discBytes)) // missing margin
        assertTrue(NativeGames.hasEnoughSpace(discBytes, discBytes + NativeGames.COPY_MARGIN_BYTES))
        assertFalse(NativeGames.hasEnoughSpace(-1L, 100L * 1024 * 1024))
        assertTrue(NativeGames.hasEnoughSpace(-1L, 512L * 1024 * 1024))
    }

    // ---- 5. SDL3 host environment, room credentials & GameCube -> SDL virtual pad mapping

    @Test
    fun meleeSettingsToEnvIncludesRoomCredentialsAndOmitsInSolo() {
        val roomEnv = MeleeSettings(
            screen = MeleeSettings.SCREEN_ADAPTIVE,
            perf = MeleeSettings.PERF_QUALITY,
            deadzone = 15,
            showFps = true,
        ).toEnv(
            mode = MeleeSettings.MODE_ROOM,
            roomHost = "192.168.49.1",
            roomPort = 47775,
            roomSid = "0123456789abcdef",
            roomKey = "a".repeat(64),
        )
        assertEquals("room", roomEnv["PT_MELEE_MODE"])
        assertEquals("room", roomEnv["MELEE_ONLINE_ROLE"])
        assertEquals("192.168.49.1:47775", roomEnv["PT_MELEE_ROOM"])
        assertEquals("0123456789abcdef", roomEnv["PT_MELEE_ROOM_SID"])
        assertEquals("a".repeat(64), roomEnv["PT_MELEE_ROOM_KEY"])

        val soloEnv = MeleeSettings().toEnv(
            mode = MeleeSettings.MODE_SOLO,
            roomHost = "127.0.0.1",
            roomPort = 47775,
            roomSid = "0123456789abcdef",
            roomKey = "b".repeat(64),
        )
        assertFalse("MELEE_ONLINE_ROLE" in soloEnv)
        assertFalse("PT_MELEE_ROOM" in soloEnv)
        assertFalse("PT_MELEE_ROOM_SID" in soloEnv)
        assertFalse("PT_MELEE_ROOM_KEY" in soloEnv)
    }

    @Test
    fun nativeGameEnvBuildsAndRoundTripsSampleKeyValues() {
        val env = NativeGameEnv.build(
            settings = MeleeSettings(screen = MeleeSettings.SCREEN_ADAPTIVE, deadzone = 12, showFps = true),
            discPath = "/proc/self/fd/42",
            dataDir = "/data/user/0/io.pixeltether.room/files/native/melee/data",
            cacheDir = "/data/user/0/io.pixeltether.room/cache/native/melee",
            roomMode = true,
            roomHost = "127.0.0.1",
            roomPort = 47775,
            roomSid = "fedcba9876543210",
            roomKey = "01".repeat(32),
            overrides = mapOf("CUSTOM_FLAG" to "a=b=c"),
        )
        assertEquals("/proc/self/fd/42", env["MELEE_DISC"])
        assertEquals("/data/user/0/io.pixeltether.room/files/native/melee/data", env["MELEE_DATA_DIR"])
        assertEquals("/data/user/0/io.pixeltether.room/cache/native/melee", env["MELEE_CACHE_DIR"])
        assertEquals("room", env["MELEE_ONLINE_ROLE"])
        assertEquals("127.0.0.1:47775", env["PT_MELEE_ROOM"])
        assertEquals("fedcba9876543210", env["PT_MELEE_ROOM_SID"])
        assertEquals("01".repeat(32), env["PT_MELEE_ROOM_KEY"])
        assertEquals("a=b=c", env["CUSTOM_FLAG"])

        val entries = NativeGameEnv.toEntries(env)
        val parsed = NativeGameEnv.parseEntries(entries + arrayOf("INVALID_NO_EQ", "=missing_key"))
        assertEquals(env, parsed)
    }

    @Test
    fun gameCubeSdlMapperConvertsSticksTriggersAndButtons() {
        val neutralAxes = GameCubeSdlMapper.toAxes(GameCubePad.decode(GameCubePad.neutralBytes()))
        assertEquals(GameCubeSdlMapper.AXIS_COUNT, neutralAxes.size)
        assertEquals(0f, neutralAxes[GameCubeSdlMapper.AXIS_LEFT_X], 0.001f)
        assertEquals(0f, neutralAxes[GameCubeSdlMapper.AXIS_LEFT_Y], 0.001f)
        assertEquals(0f, neutralAxes[GameCubeSdlMapper.AXIS_RIGHT_X], 0.001f)
        assertEquals(0f, neutralAxes[GameCubeSdlMapper.AXIS_RIGHT_Y], 0.001f)
        assertEquals(-1f, neutralAxes[GameCubeSdlMapper.AXIS_TRIGGER_L], 0.001f)
        assertEquals(-1f, neutralAxes[GameCubeSdlMapper.AXIS_TRIGGER_R], 0.001f)

        // GC main stick full up-right (255, 255 -> SDL LX=+1, LY=-1), C-stick full down-left (0, 0 -> RX=-1, RY=+1),
        // L light shield 128 (~0.004), R full digital press (+1.0)
        val raw = GameCubePad.encode(
            buttons = GameCubePad.MASK_A or GameCubePad.MASK_Z or GameCubePad.MASK_R,
            stickX = 255,
            stickY = 255,
            cstickX = 0,
            cstickY = 0,
            triggerL = 128,
            triggerR = 255,
        )
        val st = GameCubePad.decode(raw)
        val axes = GameCubeSdlMapper.toAxes(st)
        assertEquals(1f, axes[GameCubeSdlMapper.AXIS_LEFT_X], 0.001f)
        assertEquals(-1f, axes[GameCubeSdlMapper.AXIS_LEFT_Y], 0.001f)
        assertEquals(-1f, axes[GameCubeSdlMapper.AXIS_RIGHT_X], 0.001f)
        assertEquals(1f, axes[GameCubeSdlMapper.AXIS_RIGHT_Y], 0.001f)
        assertEquals(0.004f, axes[GameCubeSdlMapper.AXIS_TRIGGER_L], 0.01f)
        assertEquals(1f, axes[GameCubeSdlMapper.AXIS_TRIGGER_R], 0.001f)

        val keyMap = GameCubeSdlMapper.BUTTON_MAP.toMap()
        assertEquals(KeyEvent.KEYCODE_BUTTON_A, keyMap[GameCubePad.MASK_A])
        assertEquals(KeyEvent.KEYCODE_BUTTON_B, keyMap[GameCubePad.MASK_B])
        assertEquals(KeyEvent.KEYCODE_BUTTON_X, keyMap[GameCubePad.MASK_X])
        assertEquals(KeyEvent.KEYCODE_BUTTON_Y, keyMap[GameCubePad.MASK_Y])
        assertEquals(KeyEvent.KEYCODE_BUTTON_R1, keyMap[GameCubePad.MASK_Z])
        assertEquals(KeyEvent.KEYCODE_BUTTON_START, keyMap[GameCubePad.MASK_START])
        assertEquals(KeyEvent.KEYCODE_DPAD_UP, keyMap[GameCubePad.MASK_UP])
        assertEquals(KeyEvent.KEYCODE_DPAD_DOWN, keyMap[GameCubePad.MASK_DOWN])
        assertEquals(KeyEvent.KEYCODE_DPAD_LEFT, keyMap[GameCubePad.MASK_LEFT])
        assertEquals(KeyEvent.KEYCODE_DPAD_RIGHT, keyMap[GameCubePad.MASK_RIGHT])
    }

    @Test
    fun meleeLibraryShipsInsideTheApkAndIsLoadedByName() {
        // lib<name>.so in jniLibs/arm64-v8a, System.loadLibrary("melee"): no path from writable storage anywhere
        assertEquals("libmelee.so", NativeGames.MELEE.moduleLibName)
        assertEquals("melee", NativeGames.MELEE.libraryName)
    }

    @Test
    fun moduleIsAvailableOnlyOnArm64() {
        assertTrue(NativeGames.moduleAbiSupported(arrayOf("arm64-v8a", "armeabi-v7a", "armeabi")))
        assertTrue(NativeGames.moduleAbiSupported(arrayOf("arm64-v8a")))
        assertFalse(NativeGames.moduleAbiSupported(arrayOf("armeabi-v7a", "armeabi")))
        assertFalse(NativeGames.moduleAbiSupported(arrayOf("x86_64", "x86")))
        assertFalse(NativeGames.moduleAbiSupported(emptyArray()))
    }
}
