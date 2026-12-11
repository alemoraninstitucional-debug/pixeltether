package io.pixeltether.room

import android.content.Context
import android.util.AttributeSet

/**
 * Translucent GBA on-screen controls for the room game screen: D-pad, A, B, L, R, Start, Select.
 * Shares the customizable per-system/per-orientation GBA layout and inline editor engine of [EmuPadView].
 */
class TouchPadView @JvmOverloads constructor(c: Context, a: AttributeSet? = null) : EmuPadView(c, a) {
    init {
        sys = Sys.GBA
    }
}
