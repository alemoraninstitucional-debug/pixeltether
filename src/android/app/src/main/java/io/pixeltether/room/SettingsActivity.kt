package io.pixeltether.room

import android.content.Intent
import android.os.Bundle
import android.widget.RadioGroup
import com.google.android.material.button.MaterialButton

/** Controls input mode (on-screen / native gamepad / auto), controller configuration, battery help. */
class SettingsActivity : PadActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_settings)
        val g = findViewById<RadioGroup>(R.id.inputGroup)
        g.check(when (RoomPrefs.input(this)) {
            RoomPrefs.IN_ONSCREEN -> R.id.inOnscreen; RoomPrefs.IN_PAD -> R.id.inPad; else -> R.id.inAuto
        })
        g.setOnCheckedChangeListener { _, id ->
            RoomPrefs.setInput(this, when (id) {
                R.id.inOnscreen -> RoomPrefs.IN_ONSCREEN; R.id.inPad -> RoomPrefs.IN_PAD; else -> RoomPrefs.IN_AUTO
            })
        }
        findViewById<MaterialButton>(R.id.configure).setOnClickListener {
            startActivity(Intent(this, ControlsActivity::class.java))
        }
        findViewById<MaterialButton>(R.id.editOnscreen).setOnClickListener {
            val i = Intent(this, PadEditorActivity::class.java)
            intent.getStringExtra(PadEditorActivity.EXTRA_SYS)?.let { s -> i.putExtra(PadEditorActivity.EXTRA_SYS, s) }
            startActivity(i)
        }
        findViewById<MaterialButton>(R.id.battery).setOnClickListener { Preflight.batteryStep(this, true) {} }
        findViewById<MaterialButton>(R.id.shareLog).setOnClickListener {
            val txt = RoomLog.tail(this).ifEmpty { getString(R.string.log_empty) }
            val i = android.content.Intent(android.content.Intent.ACTION_SEND).setType("text/plain")
                .putExtra(android.content.Intent.EXTRA_SUBJECT, "PixelTether Room log")
                .putExtra(android.content.Intent.EXTRA_TEXT, txt)
            try { startActivity(android.content.Intent.createChooser(i, getString(R.string.log_share))) } catch (_: Exception) {}
        }
        findViewById<android.view.View>(R.id.inAuto).requestFocus()
    }
}
