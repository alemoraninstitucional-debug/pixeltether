package io.pixeltether.room

import android.app.Activity
import android.content.Context
import android.content.pm.ActivityInfo
import android.content.res.ColorStateList
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.text.TextUtils
import android.view.DisplayCutout
import android.view.Gravity
import android.view.KeyEvent
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.SeekBar
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.google.android.material.button.MaterialButton
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Floating, translucent, gamepad-navigable editor HUD attached on top of an [EmuPadView].
 * Reused in-game ([EmuActivity], [GameActivity]) without pausing emulation, and standalone from
 * Settings ([PadEditorActivity]).
 */
class PadEditorController(
    private val activity: Activity,
    private val root: FrameLayout,
    private val pad: EmuPadView,
    private val allowSystemSwitch: Boolean = false,
    private val onToggleOrientation: (() -> Unit)? = null,
    private val onSysChanged: ((Sys) -> Unit)? = null,
    private val onLayoutChanged: ((String?, Sys) -> Unit)? = null,
    private val onClosed: () -> Unit,
) {
    var isOpen: Boolean = false
        private set

    private var panel: LinearLayout? = null
    private var titleText: TextView? = null
    private var moveBarBtn: MaterialButton? = null
    private var sysBtn: MaterialButton? = null
    private var orientBtn: MaterialButton? = null
    private var layoutBtn: MaterialButton? = null
    private var controlBtn: MaterialButton? = null
    private var dpadBtn: MaterialButton? = null
    private var resetBtn: MaterialButton? = null
    private var doneBtn: MaterialButton? = null
    private var sizeLabel: TextView? = null
    private var sizeSeek: SeekBar? = null
    private var opacityLabel: TextView? = null
    private var opacitySeek: SeekBar? = null

    private var panelAtBottom = false
    private var builtWide = false
    private var updatingSliders = false
    private var trackingSize = false
    private var trackingOpacity = false
    private var activeDialog: AlertDialog? = null

    private fun dp(v: Int): Int = (v * activity.resources.displayMetrics.density).roundToInt()

    fun open() {
        if (isOpen) return
        isOpen = true
        panelAtBottom = false
        pad.startEdit(
            onChanged = { refresh() },
            onOrientationChanged = {
                root.post {
                    if (isOpen) {
                        rebuildPanel(keepFocus = true)
                        refresh()
                    }
                }
            },
        )
        rebuildPanel(keepFocus = false)
        refresh()
        root.post {
            if (isOpen) {
                updatePanelGravity()
                if (panel?.findFocus() == null) (sysBtn ?: layoutBtn ?: doneBtn)?.requestFocus()
            }
        }
        (sysBtn ?: layoutBtn ?: doneBtn)?.requestFocus()
    }

    /** Closes editor mode, persists changes, removes the HUD, and notifies [onClosed] unless [silent]. */
    fun close(silent: Boolean = false) {
        if (!isOpen) return
        isOpen = false
        dismissDialogs()
        pad.stopEdit()
        panel?.let { root.removeView(it) }
        panel = null
        if (!silent) onClosed()
    }

    fun dismissDialogs() {
        activeDialog?.dismiss()
        activeDialog = null
        if (isOpen) pad.commitEdits()
    }

    /**
     * Handles Back / Gamepad B while the inline editor is active in [EmuActivity] / [GameActivity].
     * All other gamepad keys (D-pad, A confirm, SeekBar Left/Right) pass through to Android's focus system.
     */
    fun handleKeyEvent(e: KeyEvent): Boolean {
        if (!isOpen) return false
        if (e.keyCode == KeyEvent.KEYCODE_BACK || e.keyCode == KeyEvent.KEYCODE_BUTTON_B) {
            if (e.action == KeyEvent.ACTION_UP && !e.isCanceled) close()
            return true
        }
        return false
    }

    private fun isWide(): Boolean {
        val wPx = if (root.width > 0) root.width else activity.resources.displayMetrics.widthPixels
        val wDp = wPx / activity.resources.displayMetrics.density
        return wDp >= 540f
    }

    private fun panelWidthPx(wide: Boolean): Int {
        val wPx = if (root.width > 0) root.width else activity.resources.displayMetrics.widthPixels
        val margin = dp(if (wide) 24 else 16)
        val cap = dp(if (wide) 540 else 420)
        return min((wPx - margin).coerceAtLeast(dp(260)), cap)
    }

    private fun compactBtn(text: String, primary: Boolean = false, click: () -> Unit): MaterialButton {
        val style = if (primary) com.google.android.material.R.attr.materialButtonStyle
                    else com.google.android.material.R.attr.materialButtonOutlinedStyle
        return MaterialButton(activity, null, style).apply {
            this.text = text
            isAllCaps = false
            textSize = 12f
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            insetTop = 0
            insetBottom = 0
            minHeight = dp(34)
            minimumHeight = dp(34)
            minWidth = 0
            minimumWidth = 0
            setPadding(dp(8), dp(2), dp(8), dp(2))
            if (primary) {
                backgroundTintList = ColorStateList.valueOf(0xFF43D1C0.toInt())
                setTextColor(0xFF0D1A1C.toInt())
            } else {
                backgroundTintList = ColorStateList.valueOf(0x28FFFFFF)
                strokeColor = ColorStateList.valueOf(0x889D8CF0.toInt())
                strokeWidth = dp(1).coerceAtLeast(1)
                setTextColor(0xFFF2F2FA.toInt())
            }
            setOnClickListener { click() }
        }
    }

    private fun makeRow(topMarginDp: Int): LinearLayout = LinearLayout(activity).apply {
        orientation = LinearLayout.HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            topMargin = dp(topMarginDp)
        }
    }

    private fun addWeighted(row: LinearLayout, view: View, first: Boolean) {
        val lp = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
            if (!first) marginStart = dp(6)
        }
        row.addView(view, lp)
    }

    private fun makeSlider(maxVal: Int): SeekBar = SeekBar(activity).apply {
        max = maxVal
        keyProgressIncrement = 5
        isFocusable = true
        isFocusableInTouchMode = false
        minHeight = dp(30)
        setPadding(dp(8), dp(4), dp(8), dp(4))
        progressTintList = ColorStateList.valueOf(0xFF43D1C0.toInt())
        thumbTintList = ColorStateList.valueOf(0xFF43D1C0.toInt())
        progressBackgroundTintList = ColorStateList.valueOf(0x55FFFFFF)
    }

    private fun rebuildPanel(keepFocus: Boolean) {
        val prevFocusTag = if (keepFocus) panel?.findFocus()?.tag else null
        panel?.let { root.removeView(it) }
        val wide = isWide()
        builtWide = wide

        val card = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            isClickable = true
            isFocusable = false
            setPadding(dp(10), dp(8), dp(10), dp(8))
            elevation = dp(8).toFloat()
            background = GradientDrawable().apply {
                setColor(0xDC141422.toInt())
                setStroke(dp(1).coerceAtLeast(1), 0x889D8CF0.toInt())
                cornerRadius = dp(14).toFloat()
            }
        }

        // Header row: title + hint + top/bottom bar toggle
        val header = makeRow(0)
        val titleCol = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        titleText = TextView(activity).apply {
            setTextColor(0xFFFFFFFF.toInt())
            textSize = 13f
            setTypeface(typeface, Typeface.BOLD)
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
        }
        val hintText = TextView(activity).apply {
            setText(R.string.pad_edit_hint)
            setTextColor(0xB8D0D8FF.toInt())
            textSize = 11f
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
        }
        titleCol.addView(titleText)
        titleCol.addView(hintText)
        header.addView(titleCol)

        moveBarBtn = compactBtn(if (panelAtBottom) "▲" else "▼") {
            panelAtBottom = !panelAtBottom
            updatePanelGravity()
            moveBarBtn?.text = if (panelAtBottom) "▲" else "▼"
        }.apply {
            tag = "move"
            contentDescription = activity.getString(R.string.pad_edit_move_bar)
            setPadding(dp(10), dp(2), dp(10), dp(2))
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                marginStart = dp(6)
            }
        }
        header.addView(moveBarBtn)
        card.addView(header)

        // Settings-only system & orientation row
        if (allowSystemSwitch) {
            val sysRow = makeRow(6)
            sysBtn = compactBtn("") { pickSystem() }.apply { tag = "sys" }
            addWeighted(sysRow, sysBtn!!, true)
            if (onToggleOrientation != null) {
                orientBtn = compactBtn("") {
                    pad.commitEdits()
                    onToggleOrientation.invoke()
                }.apply { tag = "orient" }
                addWeighted(sysRow, orientBtn!!, false)
            } else {
                orientBtn = null
            }
            card.addView(sysRow)
        } else {
            sysBtn = null
            orientBtn = null
        }

        // Action buttons: 1 row in landscape / wide screens, 2 rows in narrow portrait
        layoutBtn = compactBtn("") { pickPreset() }.apply { tag = "layout" }
        controlBtn = compactBtn("") { pickControl() }.apply { tag = "control" }
        dpadBtn = if (pad.isGameCube) {
            compactBtn("") {
                pad.updateOptionalDpad(!pad.showOptionalDpad)
                refresh()
            }.apply { tag = "dpad" }
        } else null
        resetBtn = compactBtn(activity.getString(R.string.pad_edit_reset)) { confirmReset() }.apply { tag = "reset" }
        doneBtn = compactBtn(activity.getString(R.string.pad_edit_done), primary = true) { close() }.apply { tag = "done" }

        if (wide) {
            val row = makeRow(6)
            addWeighted(row, layoutBtn!!, true)
            addWeighted(row, controlBtn!!, false)
            dpadBtn?.let { addWeighted(row, it, false) }
            addWeighted(row, resetBtn!!, false)
            addWeighted(row, doneBtn!!, false)
            card.addView(row)
        } else {
            val row1 = makeRow(6)
            addWeighted(row1, layoutBtn!!, true)
            addWeighted(row1, controlBtn!!, false)
            card.addView(row1)
            val row2 = makeRow(6)
            dpadBtn?.let { addWeighted(row2, it, true) }
            addWeighted(row2, resetBtn!!, dpadBtn == null)
            addWeighted(row2, doneBtn!!, false)
            card.addView(row2)
        }

        // Selected button size slider (50%..200%)
        val labelWidth = dp(if (wide) 156 else 140)
        val sizeRow = makeRow(6)
        sizeLabel = TextView(activity).apply {
            setTextColor(0xFF43D1C0.toInt())
            textSize = 12f
            setTypeface(typeface, Typeface.BOLD)
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            layoutParams = LinearLayout.LayoutParams(labelWidth, ViewGroup.LayoutParams.WRAP_CONTENT)
        }
        sizeSeek = makeSlider(150).apply {
            tag = "size"
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
            setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                    if (updatingSliders || !fromUser) return
                    val scale = (50 + progress) / 100f
                    pad.setSelectedScale(scale, commit = !trackingSize)
                }

                override fun onStartTrackingTouch(sb: SeekBar?) { trackingSize = true }
                override fun onStopTrackingTouch(sb: SeekBar?) {
                    trackingSize = false
                    pad.commitEdits()
                }
            })
        }
        sizeRow.addView(sizeLabel)
        sizeRow.addView(sizeSeek)
        card.addView(sizeRow)

        // Global opacity slider (15%..100%)
        val opRow = makeRow(2)
        opacityLabel = TextView(activity).apply {
            setTextColor(0xFFE6E6F2.toInt())
            textSize = 12f
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            layoutParams = LinearLayout.LayoutParams(labelWidth, ViewGroup.LayoutParams.WRAP_CONTENT)
        }
        opacitySeek = makeSlider(85).apply {
            tag = "opacity"
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
            setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                override fun onProgressChanged(sb: SeekBar?, progress: Int, fromUser: Boolean) {
                    if (updatingSliders || !fromUser) return
                    val op = (15 + progress) / 100f
                    pad.setPadOpacity(op, commit = !trackingOpacity)
                    updateSliderTexts()
                }

                override fun onStartTrackingTouch(sb: SeekBar?) { trackingOpacity = true }
                override fun onStopTrackingTouch(sb: SeekBar?) {
                    trackingOpacity = false
                    pad.commitEdits()
                }
            })
        }
        opRow.addView(opacityLabel)
        opRow.addView(opacitySeek)
        card.addView(opRow)

        panel = card
        val lp = FrameLayout.LayoutParams(panelWidthPx(wide), ViewGroup.LayoutParams.WRAP_CONTENT)
        applyPanelMargins(lp)
        card.setOnApplyWindowInsetsListener { _, insets ->
            val cur = card.layoutParams as? FrameLayout.LayoutParams
            if (cur != null && applyPanelMargins(cur, insets.displayCutout)) {
                card.layoutParams = cur
            }
            insets
        }
        root.addView(card, lp)
        Focus.apply(card)

        if (prevFocusTag != null) {
            card.findViewWithTag<View>(prevFocusTag)?.requestFocus()
        }
    }

    private fun applyPanelMargins(
        lp: FrameLayout.LayoutParams,
        cutout: DisplayCutout? = root.rootWindowInsets?.displayCutout,
    ): Boolean {
        val m = dp(10)
        val topExtra = if (!panelAtBottom) (cutout?.safeInsetTop ?: 0) else 0
        val botExtra = if (panelAtBottom) (cutout?.safeInsetBottom ?: 0) else 0
        val newGravity = (if (panelAtBottom) Gravity.BOTTOM else Gravity.TOP) or Gravity.CENTER_HORIZONTAL
        val newTop = m + topExtra
        val newBot = m + botExtra
        val changed = lp.gravity != newGravity || lp.leftMargin != m || lp.rightMargin != m ||
            lp.topMargin != newTop || lp.bottomMargin != newBot
        lp.gravity = newGravity
        lp.setMargins(m, newTop, m, newBot)
        return changed
    }

    private fun updatePanelGravity() {
        val p = panel ?: return
        val lp = (p.layoutParams as? FrameLayout.LayoutParams) ?: return
        if (applyPanelMargins(lp)) p.layoutParams = lp
    }

    private fun orientationName(): String =
        activity.getString(if (pad.isLandscape) R.string.pad_edit_orient_land else R.string.pad_edit_orient_port)

    private fun refresh() {
        if (!isOpen) return
        val needDpadBtn = pad.isGameCube
        if (isWide() != builtWide || (dpadBtn != null) != needDpadBtn) {
            root.post {
                if (isOpen && (isWide() != builtWide || (dpadBtn != null) != pad.isGameCube)) {
                    rebuildPanel(keepFocus = true)
                    refresh()
                }
            }
            return
        }
        val sysShort = PadLayouts.shortLayoutName(pad.layoutId, pad.sys)
        val orient = orientationName()
        titleText?.text = activity.getString(R.string.pad_edit_title, sysShort, orient)
        sysBtn?.text = activity.getString(R.string.pad_edit_sys, sysShort)
        orientBtn?.text = activity.getString(R.string.pad_edit_rotate)
        layoutBtn?.text = activity.getString(R.string.pad_edit_layout, PadLayouts.presetName(activity, pad.currentPreset))
        val ctrlName = PadLayouts.controlNameFor(activity, pad.layoutId, pad.sys, pad.selectedId)
        controlBtn?.text = activity.getString(R.string.pad_edit_button, ctrlName)
        dpadBtn?.text = activity.getString(if (pad.showOptionalDpad) R.string.pad_edit_dpad_on else R.string.pad_edit_dpad_off)
        updateSliderTexts()
    }

    private fun updateSliderTexts() {
        val ctrlName = PadLayouts.controlNameFor(activity, pad.layoutId, pad.sys, pad.selectedId)
        val sizePct = (pad.selectedScale() * 100f).roundToInt().coerceIn(50, 200)
        val opPct = (pad.padOpacity * 100f).roundToInt().coerceIn(15, 100)
        sizeLabel?.text = activity.getString(R.string.pad_edit_size, ctrlName, sizePct)
        opacityLabel?.text = activity.getString(R.string.pad_edit_opacity, opPct)
        updatingSliders = true
        if (!trackingSize) sizeSeek?.progress = sizePct - 50
        if (!trackingOpacity) opacitySeek?.progress = opPct - 15
        updatingSliders = false
    }

    private fun pickSystem() {
        pad.commitEdits()
        val emuSystems = Sys.values().filter { it.playsOnPhone }
        val names = (emuSystems.map { activity.getString(it.nameRes) } + activity.getString(R.string.pad_layout_gamecube)).toTypedArray()
        val cur = if (pad.isGameCube) emuSystems.size else emuSystems.indexOf(pad.sys)
        activeDialog?.dismiss()
        activeDialog = MaterialAlertDialogBuilder(activity)
            .setTitle(R.string.pad_edit_pick_sys)
            .setSingleChoiceItems(names, cur) { d, which ->
                if (which == emuSystems.size) {
                    pad.setLayoutProfile(PadLayouts.LAYOUT_GAMECUBE)
                    onLayoutChanged?.invoke(PadLayouts.LAYOUT_GAMECUBE, pad.sys)
                } else {
                    val chosen = emuSystems[which]
                    pad.sys = chosen
                    onSysChanged?.invoke(chosen)
                    onLayoutChanged?.invoke(null, chosen)
                }
                refresh()
                d.dismiss()
            }
            .setNegativeButton(android.R.string.cancel, null)
            .setOnDismissListener { activeDialog = null }
            .showPad()
    }

    private fun pickPreset() {
        val presets = PadPreset.CHOICES
        val names = presets.map { PadLayouts.presetName(activity, it) }.toTypedArray()
        val cur = presets.indexOf(pad.currentPreset)
        activeDialog?.dismiss()
        activeDialog = MaterialAlertDialogBuilder(activity)
            .setTitle(R.string.pad_edit_pick_layout)
            .setSingleChoiceItems(names, cur) { d, which ->
                pad.applyPreset(presets[which])
                refresh()
                d.dismiss()
            }
            .setNegativeButton(android.R.string.cancel, null)
            .setOnDismissListener { activeDialog = null }
            .showPad()
    }

    private fun pickControl() {
        val specs = pad.specs()
        val names = specs.map { PadLayouts.controlNameFor(activity, pad.layoutId, pad.sys, it.id) }.toTypedArray()
        val cur = specs.indexOfFirst { it.id == pad.selectedId }
        activeDialog?.dismiss()
        activeDialog = MaterialAlertDialogBuilder(activity)
            .setTitle(R.string.pad_edit_pick_button)
            .setSingleChoiceItems(names, cur) { d, which ->
                pad.selectControl(specs[which].id)
                refresh()
                d.dismiss()
            }
            .setNegativeButton(android.R.string.cancel, null)
            .setOnDismissListener { activeDialog = null }
            .showPad()
    }

    private fun confirmReset() {
        val sysName = if (pad.isGameCube) activity.getString(R.string.pad_layout_gamecube) else activity.getString(pad.sys.nameRes)
        val orient = orientationName()
        activeDialog?.dismiss()
        activeDialog = MaterialAlertDialogBuilder(activity)
            .setTitle(R.string.pad_edit_reset_title)
            .setMessage(activity.getString(R.string.pad_edit_reset_msg, sysName, orient))
            .setPositiveButton(R.string.pad_edit_reset) { _, _ ->
                pad.resetToDefault()
                refresh()
                Toast.makeText(activity, R.string.pad_edit_reset_done, Toast.LENGTH_SHORT).show()
            }
            .setNegativeButton(android.R.string.cancel, null)
            .setOnDismissListener { activeDialog = null }
            .showPad()
    }
}

/**
 * Simulated aspect-correct game viewport behind [EmuPadView] when editing layouts from Settings.
 * Matches the portrait bottomReserve (0.42) and aspect ratio of [EmuSurfaceView] / [GameSurfaceView].
 */
private class PreviewFrameView(c: Context) : View(c) {
    var sys: Sys = Sys.GBA
        set(v) { field = v; invalidate() }
    var layoutId: String? = null
        set(v) { field = v; invalidate() }

    private val boxFill = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = 0xFF121220.toInt() }
    private val boxStroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        color = 0x559D8CF0
        strokeWidth = 2f * resources.displayMetrics.density
    }
    private val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0x44FFFFFF
        textAlign = Paint.Align.CENTER
        textSize = 18f * resources.displayMetrics.density
    }
    private val rect = RectF()

    init { isFocusable = false }

    private fun aspectFor(s: Sys): Float = when (s) {
        Sys.GBA -> 240f / 160f
        Sys.GB -> 160f / 144f
        Sys.NES, Sys.SNES, Sys.NEOGEO, Sys.PSX, Sys.N64, Sys.GENERIC -> 4f / 3f
    }

    override fun onDraw(c: Canvas) {
        val w = width.toFloat(); val h = height.toFloat()
        if (w <= 0f || h <= 0f) return
        val portrait = h > w
        val availH = if (portrait) h * (1f - 0.42f) else h
        val asp = if (layoutId == PadLayouts.LAYOUT_GAMECUBE) 4f / 3f else aspectFor(sys)
        val dh = min(availH, w / asp)
        val dw = dh * asp
        val x = (w - dw) / 2f
        val y = (availH - dh) / 2f
        rect.set(x, y, x + dw, y + dh)
        c.drawRect(rect, boxFill)
        c.drawRect(rect, boxStroke)
        val title = if (layoutId == PadLayouts.LAYOUT_GAMECUBE) context.getString(R.string.pad_layout_gamecube) else context.getString(sys.nameRes)
        c.drawText(title, rect.centerX(), rect.centerY() - (labelPaint.descent() + labelPaint.ascent()) / 2f, labelPaint)
    }
}

/**
 * Standalone full-screen on-screen controls editor launched from [SettingsActivity] or a native game menu.
 * Supports switching among all emulated systems + GameCube layout and toggling between portrait and landscape.
 */
class PadEditorActivity : PadActivity() {
    companion object {
        const val EXTRA_SYS = "sys"
        const val EXTRA_LAYOUT = "layout"
    }

    private lateinit var root: FrameLayout
    private lateinit var preview: PreviewFrameView
    private lateinit var pad: EmuPadView
    private var editor: PadEditorController? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        root = FrameLayout(this).apply { setBackgroundColor(0xFF000000.toInt()) }
        val initialLayout = intent.getStringExtra(EXTRA_LAYOUT)
        val initialSys = Sys.of(intent.getStringExtra(EXTRA_SYS)) ?: Sys.GBA
        preview = PreviewFrameView(this).apply {
            sys = initialSys
            layoutId = initialLayout
        }
        pad = EmuPadView(this).apply {
            sys = initialSys
            if (!initialLayout.isNullOrEmpty()) setLayoutProfile(initialLayout)
        }
        val match = FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        root.addView(preview, match)
        root.addView(pad, match)
        setContentView(root)

        WindowCompat.setDecorFitsSystemWindows(window, false)
        WindowInsetsControllerCompat(window, window.decorView).apply {
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            hide(WindowInsetsCompat.Type.systemBars())
        }

        editor = PadEditorController(
            activity = this,
            root = root,
            pad = pad,
            allowSystemSwitch = true,
            onToggleOrientation = {
                requestedOrientation = if (pad.isLandscape)
                    ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT
                else
                    ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
            },
            onSysChanged = { s -> preview.sys = s; preview.layoutId = null },
            onLayoutChanged = { lid, s -> preview.layoutId = lid; preview.sys = s },
            onClosed = { finish() },
        ).also { it.open() }
    }

    override fun onPause() {
        editor?.dismissDialogs()
        super.onPause()
    }

    override fun onDestroy() {
        editor?.close(silent = true)
        super.onDestroy()
    }
}
