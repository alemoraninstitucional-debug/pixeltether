package io.pixeltether.room

import android.content.DialogInterface
import android.view.KeyEvent
import android.view.View
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity

/** Base of the menu screens: gamepad B = back (A confirms through the normal focus handling, D-pad moves focus). */
open class PadActivity : AppCompatActivity() {
    override fun onContentChanged() {
        super.onContentChanged()
        Focus.watch(window.decorView)                       // visible focus outline on every focusable view
    }

    override fun onKeyDown(keyCode: Int, event: KeyEvent): Boolean {
        if (keyCode == KeyEvent.KEYCODE_BUTTON_B && event.repeatCount == 0) {
            onBackPressedDispatcher.onBackPressed(); return true
        }
        return super.onKeyDown(keyCode, event)
    }
}

/**
 * Shows the dialog with gamepad support: B closes it (on a dialog that cannot be cancelled, B presses its negative
 * button: Cancel / Reject / Later; a dialog without one ignores B), and the focus outline is drawn.
 */
fun AlertDialog.Builder.showPad(): AlertDialog {
    val d = create()
    d.setOnKeyListener { dlg: DialogInterface, code: Int, e: KeyEvent ->
        if (code == KeyEvent.KEYCODE_BUTTON_B) {
            if (e.action == KeyEvent.ACTION_UP) {
                val neg = (dlg as AlertDialog).getButton(DialogInterface.BUTTON_NEGATIVE)
                if (neg != null && neg.visibility == View.VISIBLE) neg.performClick() else dlg.dismiss()
            }
            true
        } else false
    }
    d.show()
    Focus.watch(d.window!!.decorView)
    return d
}
