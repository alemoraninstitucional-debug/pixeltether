package io.pixeltether.room

import android.os.Bundle
import android.view.KeyEvent
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import com.google.android.material.button.MaterialButton
import com.google.android.material.dialog.MaterialAlertDialogBuilder

/** Press-to-assign every GBA button to a gamepad key, plus the Nintendo / Xbox presets; saved per gamepad name. */
class ControlsActivity : PadActivity() {
    private var device = "default"
    private var map: MutableMap<Int, Int> = HashMap()
    private lateinit var box: LinearLayout

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val dp = resources.displayMetrics.density
        box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding((20 * dp).toInt(), (20 * dp).toInt(), (20 * dp).toInt(), (20 * dp).toInt()) }
        setContentView(ScrollView(this).apply { addView(box) })
        device = GamepadMap.devices().firstOrNull()?.name ?: "default"
        build()
    }

    private fun btn(text: String, outlined: Boolean = true, click: () -> Unit) =
        MaterialButton(this, null, if (outlined) com.google.android.material.R.attr.materialButtonOutlinedStyle
                                    else com.google.android.material.R.attr.materialButtonStyle).apply {
            this.text = text; isAllCaps = false
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { topMargin = (6 * resources.displayMetrics.density).toInt() }
            setOnClickListener { click() }
        }

    private fun build() {
        box.removeAllViews()
        map = HashMap(GamepadMap.load(this, device))
        box.addView(TextView(this).apply { setText(R.string.ctl_title); textSize = 22f })
        val devs = GamepadMap.devices()
        val label = if (devs.isEmpty()) getString(R.string.ctl_nodevice) else device
        box.addView(btn(getString(R.string.ctl_device, label), false) {
            if (devs.size > 1) {
                MaterialAlertDialogBuilder(this).setTitle(R.string.ctl_pick_device)
                    .setItems(devs.map { it.name }.toTypedArray()) { _, i -> device = devs[i].name; build() }.showPad()
            }
        })
        box.addView(btn(getString(R.string.ctl_nintendo)) { map = HashMap(GamepadMap.preset(true)); store(); build2() })
        box.addView(btn(getString(R.string.ctl_xbox)) { map = HashMap(GamepadMap.preset(false)); store(); build2() })
        rows()
        box.getChildAt(1).requestFocus()
    }

    /** refresh the rows only (after a preset or an assignment) */
    private fun build2() { build() }

    private fun store() = GamepadMap.save(this, device, map)

    private fun rows() {
        GamepadMap.BITS.forEachIndexed { i, bit ->
            val name = getString(GamepadMap.LABELS[i])
            val key = map[bit]?.let { GamepadMap.keyName(it) } ?: getString(R.string.ctl_unset)
            box.addView(btn(getString(R.string.ctl_row, name, key)) { capture(bit, name) })
        }
        box.addView(TextView(this).apply {
            setText(R.string.hk_title); textSize = 18f
            setPadding(0, (16 * resources.displayMetrics.density).toInt(), 0, 0)
        })
        box.addView(TextView(this).apply { setText(R.string.hk_help) })
        GamepadMap.HOTKEYS.forEachIndexed { i, bit ->
            val name = getString(GamepadMap.HOTKEY_LABELS[i])
            val key = map[bit]?.let { GamepadMap.keyName(it) } ?: getString(R.string.ctl_unset)
            box.addView(btn(getString(R.string.ctl_row, name, key)) { capture(bit, name) })
        }
    }

    private fun capture(bit: Int, name: String) {
        val d = MaterialAlertDialogBuilder(this).setMessage(getString(R.string.ctl_press, name))
            .setNegativeButton(android.R.string.cancel, null).create()
        d.setOnKeyListener { dlg, code, e ->
            if (e.action == KeyEvent.ACTION_DOWN && code != KeyEvent.KEYCODE_BACK && code != KeyEvent.KEYCODE_UNKNOWN) {
                if (GamepadMap.isHotkey(bit) && map.any { !GamepadMap.isHotkey(it.key) && it.value == code }) {
                    android.widget.Toast.makeText(this, R.string.hk_key_taken, android.widget.Toast.LENGTH_LONG).show()
                    return@setOnKeyListener true                    // a GBA button keeps its key
                }
                map.entries.removeAll { it.key != bit && it.value == code && GamepadMap.isHotkey(it.key) }
                map[bit] = code; store(); dlg.dismiss(); build(); true
            } else false
        }
        d.show()
    }
}
