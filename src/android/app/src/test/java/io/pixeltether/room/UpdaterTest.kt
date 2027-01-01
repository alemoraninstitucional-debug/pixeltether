package io.pixeltether.room

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** The update is found by its tag, whatever else was released that day (0.4.27 did not see 0.4.28: 32nd in the list, 30 asked for) */
class UpdaterTest {
    private val asked = mutableListOf<String>()
    private fun tags(vararg v: String) = v.joinToString(",", "[", "]") { "{\"ref\": \"refs/tags/android-v$it\", \"url\": \"x\"}" }
    private fun find(current: String, tags: String) = Updater.findUpdate(current) { u ->
        asked += u
        if ("matching-refs" in u) tags else null
    }

    @Test fun upToDateAsksForNoRelease() {
        assertEquals(Updater.CheckResult.UpToDate, find("0.4.28", tags("0.4.9", "0.4.27", "0.4.28")))
        assertEquals(1, asked.size)
    }

    @Test fun newestFirstAndByNumber() {
        find("0.4.8", tags("0.4.10", "0.4.9", "0.4.28", "0.4.27"))
        assertEquals(listOf("0.4.28", "0.4.27", "0.4.10"), asked.drop(1).map { it.substringAfterLast("/android-v") })
    }

    @Test fun aBadAnswerIsAnError() {
        assertTrue(Updater.findUpdate("0.4.28") { null } is Updater.CheckResult.Error)
    }
}
