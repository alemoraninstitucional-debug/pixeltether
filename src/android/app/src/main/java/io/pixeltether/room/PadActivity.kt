package io.pixeltether.room

import android.content.DialogInterface
import android.view.KeyEvent
import android.view.View
import android.view.ViewGroup
import android.widget.ScrollView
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

/** One tile in a gamepad-friendly dialog grid shown with [AlertDialog.Builder.showGrid]. */
data class GridItem(val iconRes: Int, val title: String, val onClick: () -> Unit)

/**
 * Shows a dialog containing a compact [TileGrid] (2 cols portrait / 3 cols landscape, 32dp icon, title only).
 * Clicking any tile dismisses the dialog and runs its handler; B closes it and the first tile receives focus.
 */
fun AlertDialog.Builder.showGrid(items: List<GridItem>): AlertDialog {
    val ctx = context
    val dp = ctx.resources.displayMetrics.density
    val pad = (16 * dp).toInt()
    val grid = TileGrid(ctx).apply {
        setPadding(pad, (12 * dp).toInt(), pad, pad)
    }
    var dialog: AlertDialog? = null
    var first: View? = null
    for (item in items) {
        val tile = Tiles.makeCompact(ctx, item.iconRes, item.title) {
            dialog?.dismiss()
            item.onClick()
        }
        if (first == null) first = tile
        grid.addView(tile)
    }
    val scroll = ScrollView(ctx).apply {
        isFillViewport = true
        clipChildren = false
        clipToPadding = false
        addView(grid, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
    }
    setView(scroll)
    val d = showPad()
    dialog = d
    first?.requestFocus()
    first?.post { if (d.isShowing) first.requestFocus() }
    return d
}
