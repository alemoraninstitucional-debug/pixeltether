package io.pixeltether.room

import android.content.Context
import android.util.AttributeSet
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import com.google.android.material.card.MaterialCardView

/**
 * Equal-width responsive console tile grid for gamepad-navigable menus: 2 columns in portrait (height > width),
 * 3 columns in landscape, scrolling vertically inside a ScrollView. Tile height adapts to tile width (0.62x in
 * portrait, 0.50x in landscape) without ever shrinking below what its content needs.
 */
class TileGrid @JvmOverloads constructor(
    ctx: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : ViewGroup(ctx, attrs, defStyleAttr) {

    private val gapPx = (10 * resources.displayMetrics.density).toInt()
    private var colsUsed = 1
    private var cellWidth = 0
    private var rowHeights = IntArray(0)
    /** When true, rows hug their tiles' natural height (minHeight) instead of scaling up by column width. */
    var compact = false

    init {
        // Keep focused tiles' 1.04x scale animation unclipped at grid edges.
        clipChildren = false
        clipToPadding = false
    }

    override fun onViewAdded(child: View) {
        super.onViewAdded(child)
        Tiles.attach(child)
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val visible = ArrayList<View>(childCount)
        for (i in 0 until childCount) {
            val child = getChildAt(i)
            if (child.visibility != View.GONE) visible.add(child)
        }
        val widthMode = MeasureSpec.getMode(widthMeasureSpec)
        val rawWidth = if (widthMode == MeasureSpec.UNSPECIFIED) resources.displayMetrics.widthPixels
                       else MeasureSpec.getSize(widthMeasureSpec)
        val availWidth = (rawWidth - paddingLeft - paddingRight).coerceAtLeast(0)

        if (visible.isEmpty()) {
            colsUsed = 1
            cellWidth = 0
            rowHeights = IntArray(0)
            setMeasuredDimension(
                resolveSize(paddingLeft + paddingRight, widthMeasureSpec),
                resolveSize(paddingTop + paddingBottom, heightMeasureSpec)
            )
            return
        }

        val dm = resources.displayMetrics
        val portrait = dm.heightPixels > dm.widthPixels
        val rawCols = if (portrait) 2 else 3
        val cols = rawCols.coerceAtMost(visible.size)
        val totalGap = gapPx * (cols - 1)
        val cellW = ((availWidth - totalGap) / cols).coerceAtLeast(0)
        val targetH = if (compact) 0 else (cellW * (if (portrait) 0.62f else 0.50f)).toInt()
        val cellWSpec = MeasureSpec.makeMeasureSpec(cellW, MeasureSpec.EXACTLY)
        val unspecH = MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED)

        for (v in visible) v.measure(cellWSpec, unspecH)

        val rows = (visible.size + cols - 1) / cols
        val heights = IntArray(rows) { targetH }
        for (i in visible.indices) {
            val r = i / cols
            val h = visible[i].measuredHeight
            if (h > heights[r]) heights[r] = h
        }
        // Re-measure every tile to its row's exact height so borders align and content stays centered.
        for (i in visible.indices) {
            val h = heights[i / cols]
            visible[i].measure(cellWSpec, MeasureSpec.makeMeasureSpec(h, MeasureSpec.EXACTLY))
        }

        colsUsed = cols
        cellWidth = cellW
        rowHeights = heights

        var totalH = paddingTop + paddingBottom
        for (r in 0 until rows) {
            if (r > 0) totalH += gapPx
            totalH += heights[r]
        }
        setMeasuredDimension(
            resolveSize(rawWidth, widthMeasureSpec),
            resolveSize(totalH, heightMeasureSpec)
        )
    }

    override fun onLayout(changed: Boolean, l: Int, t: Int, r: Int, b: Int) {
        var idx = 0
        var y = paddingTop
        for (i in 0 until childCount) {
            val child = getChildAt(i)
            if (child.visibility == View.GONE) continue
            val row = idx / colsUsed
            val col = idx % colsUsed
            if (col == 0 && row > 0) y += rowHeights[row - 1] + gapPx
            val left = paddingLeft + col * (cellWidth + gapPx)
            val h = if (row < rowHeights.size) rowHeights[row] else child.measuredHeight
            child.layout(left, y, left + cellWidth, y + h)
            idx++
        }
    }
}

/** Factory and helpers for console-styled menu tile cards. */
object Tiles {
    private const val FOCUS_SCALE = 1.04f
    private const val FOCUS_ANIM_MS = 120L

    /** Builds a vertical console tile card (inset icon box, uppercase title with focus cursor, optional subtitle). */
    fun make(
        ctx: Context,
        iconRes: Int,
        title: CharSequence,
        sub: CharSequence?,
        onClick: () -> Unit
    ): MaterialCardView {
        val card = LayoutInflater.from(ctx).inflate(R.layout.item_tile, null) as MaterialCardView
        val dp = ctx.resources.displayMetrics.density
        val shortScreen = ctx.resources.configuration.screenHeightDp < 480
        val iconPx = ((if (shortScreen) 32 else 48) * dp).toInt()
        val icon = card.findViewById<ImageView>(R.id.tileIcon)
        val cursor = card.findViewById<TextView>(R.id.tileCursor)
        val titleView = card.findViewById<TextView>(R.id.tileTitle)
        val subView = card.findViewById<TextView>(R.id.tileSub)
        icon.layoutParams = icon.layoutParams.apply { width = iconPx; height = iconPx }
        icon.setImageResource(iconRes)
        titleView.text = title
        subView.maxLines = if (shortScreen) 1 else 2
        card.setTag(R.id.tile_icon_view, icon)
        card.setTag(R.id.tile_cursor_view, cursor)
        card.setTag(R.id.tile_title_view, titleView)
        card.setTag(R.id.tile_sub_view, subView)
        card.contentDescription = title
        setSub(card, sub)
        attach(card)
        card.setOnClickListener { onClick() }
        return card
    }

    /** Builds a compact title-only tile card (32dp icon) used by dialog grids. */
    fun makeCompact(
        ctx: Context,
        iconRes: Int,
        title: CharSequence,
        onClick: () -> Unit
    ): MaterialCardView {
        val card = make(ctx, iconRes, title, null, onClick)
        val dp = ctx.resources.displayMetrics.density
        card.minimumHeight = (64 * dp).toInt()
        val body = card.getChildAt(0) as? LinearLayout
        val pad = (10 * dp).toInt()
        body?.setPadding(pad, pad, pad, pad)
        val iconPx = (32 * dp).toInt()
        val icon = card.getTag(R.id.tile_icon_view) as? ImageView
        icon?.layoutParams = icon?.layoutParams?.apply { width = iconPx; height = iconPx }
        (icon?.parent as? View)?.let { box ->
            val bp = (5 * dp).toInt()
            box.setPadding(bp, bp, bp, bp)
        }
        val titleView = card.getTag(R.id.tile_title_view) as? TextView
        titleView?.textSize = 13f
        return card
    }

    /**
     * Wires console tile focus behavior (mint cursor, 1.0 -> 1.04 scale animation without relayout, accessibility
     * contentDescription) and marks the view so Focus.kt skips adding a duplicate outline. Idempotent.
     */
    fun attach(view: View) {
        view.setTag(R.id.focus_marker, true)
        if (view.getTag(R.id.tile_bound_marker) != null) return
        view.setTag(R.id.tile_bound_marker, true)

        val icon = view.getTag(R.id.tile_icon_view) as? ImageView
            ?: view.findViewById<ImageView>(R.id.tileIcon)
            ?: view.findViewWithTag<ImageView>("tileIcon")
        val cursor = view.getTag(R.id.tile_cursor_view) as? TextView
            ?: view.findViewById<TextView>(R.id.tileCursor)
            ?: view.findViewWithTag<TextView>("tileCursor")
        val titleView = view.getTag(R.id.tile_title_view) as? TextView
            ?: view.findViewById<TextView>(R.id.tileTitle)
            ?: view.findViewWithTag<TextView>("tileTitle")
        val subView = view.getTag(R.id.tile_sub_view) as? TextView
            ?: view.findViewById<TextView>(R.id.tileSub)
            ?: view.findViewWithTag<TextView>("tileSub")

        if (icon != null) view.setTag(R.id.tile_icon_view, icon)
        if (cursor != null) view.setTag(R.id.tile_cursor_view, cursor)
        if (titleView != null) {
            view.setTag(R.id.tile_title_view, titleView)
            view.contentDescription = titleView.text
        }
        if (subView != null) view.setTag(R.id.tile_sub_view, subView)

        applyFocusState(view, cursor, titleView, view.isFocused, animate = false)
        view.setOnFocusChangeListener { v, hasFocus ->
            applyFocusState(v, cursor, titleView, hasFocus, animate = true)
        }
    }

    private fun applyFocusState(
        tile: View,
        cursor: TextView?,
        titleView: TextView?,
        focused: Boolean,
        animate: Boolean
    ) {
        val dp = tile.resources.displayMetrics.density
        // INVISIBLE <-> VISIBLE never triggers a layout pass, keeping the row geometry stable.
        cursor?.visibility = if (focused) View.VISIBLE else View.INVISIBLE
        titleView?.setTextColor(if (focused) 0xFFFFFFFF.toInt() else 0xFFEDE9FF.toInt())
        tile.translationZ = if (focused) 6f * dp else 0f
        val target = if (focused) FOCUS_SCALE else 1f
        tile.animate().cancel()
        if (animate && IntroView.animationsOn(tile.context)) {
            tile.animate().scaleX(target).scaleY(target).setDuration(FOCUS_ANIM_MS).start()
        } else {
            tile.scaleX = target
            tile.scaleY = target
        }
    }

    /** Updates a tile's subtitle text, hiding the view when null or empty. */
    fun setSub(card: MaterialCardView, text: CharSequence?) {
        val sub = card.getTag(R.id.tile_sub_view) as? TextView
            ?: card.findViewById<TextView>(R.id.tileSub)
            ?: card.findViewWithTag<TextView>("tileSub")
            ?: return
        if (text.isNullOrEmpty()) {
            sub.text = ""
            sub.visibility = View.GONE
        } else {
            sub.text = text
            sub.visibility = View.VISIBLE
        }
    }

    /** Updates a tile's title text and keeps accessibility contentDescription in sync. */
    fun setTitle(card: MaterialCardView, text: CharSequence) {
        val tv = card.getTag(R.id.tile_title_view) as? TextView
            ?: card.findViewById<TextView>(R.id.tileTitle)
            ?: card.findViewWithTag<TextView>("tileTitle")
            ?: return
        tv.text = text
        card.contentDescription = text
    }

    /** Applies the enabled/disabled look (alpha 0.5 and non-clickable when disabled). */
    fun setEnabled(card: MaterialCardView, enabled: Boolean) {
        card.isEnabled = enabled
        card.isClickable = enabled
        card.alpha = if (enabled) 1f else 0.5f
    }

    /** Resizes tile icons and subtitle line limit for short screens (< 480dp height -> 32dp & 1 line). */
    fun fitIcons(grid: ViewGroup) {
        val dp = grid.resources.displayMetrics.density
        val h = grid.resources.configuration.screenHeightDp
        val shortScreen = h < 480
        val iconPx = ((if (shortScreen) 32 else 48) * dp).toInt()
        for (i in 0 until grid.childCount) {
            val child = grid.getChildAt(i)
            attach(child)
            // Short landscape phones (< 480dp tall): one subtitle line so rows stay compact under the header.
            (child.getTag(R.id.tile_sub_view) as? TextView ?: child.findViewWithTag<TextView>("tileSub"))
                ?.maxLines = if (shortScreen) 1 else 2
            val icon = child.getTag(R.id.tile_icon_view) as? ImageView
                ?: child.findViewById<ImageView>(R.id.tileIcon)
                ?: child.findViewWithTag<ImageView>("tileIcon")
                ?: continue
            if (icon.layoutParams.width != iconPx || icon.layoutParams.height != iconPx) {
                icon.layoutParams = icon.layoutParams.apply { width = iconPx; height = iconPx }
            }
        }
    }
}
