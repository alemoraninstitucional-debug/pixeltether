package io.pixeltether.room

import android.content.DialogInterface
import android.view.KeyEvent
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity

/** Base of the menu screens: gamepad B = back (A confirms through the normal focus handling, D-pad moves focus). */
open class PadActivity : AppCompatActivity() {
    override fun onKeyDown(keyCode: Int, event: KeyEvent): Boolean {
        if (keyCode == KeyEvent.KEYCODE_BUTTON_B && event.repeatCount == 0) {
            onBackPressedDispatcher.onBackPressed(); return true
        }
        return super.onKeyDown(keyCode, event)
    }
}

/** Shows the dialog; gamepad B closes it. */
fun AlertDialog.Builder.showPad(): AlertDialog {
    setOnKeyListener { d: DialogInterface, code: Int, e: KeyEvent ->
        if (code == KeyEvent.KEYCODE_BUTTON_B) { if (e.action == KeyEvent.ACTION_UP) d.dismiss(); true } else false
    }
    return create().also { it.show() }
}
