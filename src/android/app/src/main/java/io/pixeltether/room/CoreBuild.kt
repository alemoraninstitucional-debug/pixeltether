package io.pixeltether.room

/** Parses and formats core build IDs (e.g. "gpsp 2.2.0 src:abcdef012345" -> "gpSP 2.2.0"). */
object CoreBuild {
    private val MIN_SOLO_GPSP = Updater.SemVer(2, 2, 0)
    private val SHORT_VER_RE = Regex("^(\\d+)\\.(\\d+)$")

    /** Human-readable core build label for roster rows, e.g. "gpSP 2.2.0". Empty if blank. */
    fun format(build: String): String {
        val parts = build.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }
        if (parts.isEmpty()) return ""
        val core = when (parts[0].lowercase()) {
            "gpsp" -> "gpSP"
            "gambatte" -> "Gambatte"
            else -> parts[0]
        }
        val ver = parts.getOrNull(1)?.takeUnless { it.startsWith("src:", ignoreCase = true) }
        return if (ver != null) "$core $ver" else core
    }

    /** True iff [build] identifies a gpSP core older than 2.2.0. */
    fun isGpspOlderThan220(build: String): Boolean {
        val parts = build.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }
        if (parts.size < 2 || !parts[0].equals("gpsp", ignoreCase = true)) return false
        val ver = parts[1]
        val parsed = Updater.SemVer.parse(ver)
            ?: SHORT_VER_RE.matchEntire(ver)?.let {
                val maj = it.groupValues[1].toIntOrNull() ?: return false
                val min = it.groupValues[2].toIntOrNull() ?: return false
                Updater.SemVer(maj, min, 0)
            }
            ?: return false
        return parsed < MIN_SOLO_GPSP
    }

    /** True when Start would launch ONE console alone (phone not playing) whose gpSP is older than 2.2.0. */
    fun blocksSoloStart(slots: Array<RoomState.Slot>, localSlot: Int): Boolean {
        if (localSlot in slots.indices) return false
        var solo: RoomState.Slot? = null
        for (i in slots.indices) {
            val sl = slots[i]
            if (sl.state == 3) {
                if (solo != null) return false
                solo = sl
            }
        }
        return solo != null && isGpspOlderThan220(solo.build)
    }
}
