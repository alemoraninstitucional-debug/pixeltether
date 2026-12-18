package io.pixeltether.room

import android.content.Context
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.StateListDrawable
import android.view.View
import android.view.ViewGroup
import android.view.ViewTreeObserver
import android.widget.AbsListView

/**
 * Gamepad friendliness: every focusable view of a screen gets a visible focus highlight (a mint outline over a light
 * tint), not only the Material ripple. Views created later (dialogs, rows built at run time) are caught by a layout
 * listener. The highlight is drawn as the view's foreground and never changes the layout.
 */
object Focus {
    private fun drawable(c: Context): StateListDrawable {
        val dp = c.resources.displayMetrics.density
        val on = GradientDrawable().apply {
            setColor(0x2243D1C0); setStroke((3 * dp).toInt().coerceAtLeast(2), 0xFF43D1C0.toInt()); cornerRadius = 8 * dp
        }
        return StateListDrawable().apply {
            addState(intArrayOf(android.R.attr.state_focused), on)
            addState(intArrayOf(), GradientDrawable().apply { setColor(0) })
        }
    }

    /** marks the focusable views below [root] that have not been marked yet */
    fun apply(root: View) {
        if (root is ViewGroup) for (i in 0 until root.childCount) apply(root.getChildAt(i))
        if (root.parent is TileGrid) return                   // tiles draw their own console focus look
        if (root.getTag(R.id.focus_marker) != null || !root.isFocusable) return
        if (root is AbsListView) return                       // list rows already show their own selector
        if (root is android.widget.ScrollView || root is android.widget.HorizontalScrollView) {
            // a scroll container never takes the D-pad focus itself: it goes straight to the tiles inside
            root.isFocusable = false
            if (root is ViewGroup) root.descendantFocusability = ViewGroup.FOCUS_AFTER_DESCENDANTS
            return
        }
        root.setTag(R.id.focus_marker, true)
        root.foreground = drawable(root.context)
    }

    /** marks [root] now and again whenever its layout changes */
    fun watch(root: View) {
        apply(root)
        root.viewTreeObserver.addOnGlobalLayoutListener(object : ViewTreeObserver.OnGlobalLayoutListener {
            override fun onGlobalLayout() { apply(root) }
        })
    }
}
