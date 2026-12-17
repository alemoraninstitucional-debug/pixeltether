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
import kotlin.math.floor

/**
 * Equal-width responsive tile grid for gamepad-navigable menus. Computes its column count from the available width
 * in dp so phones (portrait and landscape), 4:3 handhelds, and tablets all get a clean 2D grid inside a ScrollView.
 */
class TileGrid @JvmOverloads constructor(
    ctx: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : ViewGroup(ctx, attrs, defStyleAttr) {

    /** Minimum target width of one cell in dp. */
    var minCellDp: Int = 150
        set(value) {
            if (field != value) { field = value; requestLayout() }
        }

    /** Upper bound on column count on wide screens. */
    var maxCols: Int = 4
        set(value) {
            if (field != value) { field = value; requestLayout() }
        }

    private val gapPx = (10 * resources.displayMetrics.density).toInt()
    private var colsUsed = 1
    private var cellWidth = 0
    private var rowHeights = IntArray(0)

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

        val dp = resources.displayMetrics.density
        val widthDp = availWidth / dp
        val rawCols = floor(widthDp / minCellDp.coerceAtLeast(1)).toInt().coerceIn(1, maxCols.coerceAtLeast(1))
        val cols = rawCols.coerceAtMost(visible.size)
        val totalGap = gapPx * (cols - 1)
        val cellW = ((availWidth - totalGap) / cols).coerceAtLeast(0)
        val cellWSpec = MeasureSpec.makeMeasureSpec(cellW, MeasureSpec.EXACTLY)
        val unspecH = MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED)

        for (v in visible) v.measure(cellWSpec, unspecH)

        val rows = (visible.size + cols - 1) / cols
        val heights = IntArray(rows)
        for (i in visible.indices) {
            val r = i / cols
            val h = visible[i].measuredHeight
            if (h > heights[r]) heights[r] = h
        }
        // Re-measure shorter tiles in each row so every tile in the row shares the same height.
        for (i in visible.indices) {
            val h = heights[i / cols]
            if (visible[i].measuredHeight != h) {
                visible[i].measure(cellWSpec, MeasureSpec.makeMeasureSpec(h, MeasureSpec.EXACTLY))
            }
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

/** Factory and helpers for menu tile cards styled with @style/PT.Tile. */
object Tiles {
    /** Builds a vertical tile card (icon, bold title, optional 2-line subtitle). */
    fun make(
        ctx: Context,
        iconRes: Int,
        title: CharSequence,
        sub: CharSequence?,
        onClick: () -> Unit
    ): MaterialCardView {
        val card = LayoutInflater.from(ctx).inflate(R.layout.item_tile, null) as MaterialCardView
        val dp = ctx.resources.displayMetrics.density
        val iconPx = ((if (ctx.resources.configuration.screenHeightDp < 420) 36 else 48) * dp).toInt()
        val icon = card.findViewById<ImageView>(R.id.tileIcon)
        val titleView = card.findViewById<TextView>(R.id.tileTitle)
        val subView = card.findViewById<TextView>(R.id.tileSub)
        icon.layoutParams = icon.layoutParams.apply { width = iconPx; height = iconPx }
        icon.setImageResource(iconRes)
        titleView.text = title
        card.setTag(R.id.tile_icon_view, icon)
        card.setTag(R.id.tile_title_view, titleView)
        card.setTag(R.id.tile_sub_view, subView)
        setSub(card, sub)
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
        val titleView = card.getTag(R.id.tile_title_view) as? TextView
        titleView?.textSize = 13f
        return card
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

    /** Updates a tile's title text. */
    fun setTitle(card: MaterialCardView, text: CharSequence) {
        val tv = card.getTag(R.id.tile_title_view) as? TextView
            ?: card.findViewById<TextView>(R.id.tileTitle)
            ?: card.findViewWithTag<TextView>("tileTitle")
            ?: return
        tv.text = text
    }

    /** Applies the enabled/disabled look (alpha 0.5 and non-clickable when disabled). */
    fun setEnabled(card: MaterialCardView, enabled: Boolean) {
        card.isEnabled = enabled
        card.isClickable = enabled
        card.alpha = if (enabled) 1f else 0.5f
    }

    /** Resizes tile icons inside a container for short screens (< 420dp height -> 36dp, else 48dp). */
    fun fitIcons(grid: ViewGroup) {
        val dp = grid.resources.displayMetrics.density
        val h = grid.resources.configuration.screenHeightDp
        val iconPx = ((if (h < 480) 32 else 48) * dp).toInt()
        for (i in 0 until grid.childCount) {
            val child = grid.getChildAt(i)
            // phones turned sideways (~410dp tall): one subtitle line, so two rows of tiles fit under the title
            (child.getTag(R.id.tile_sub_view) as? TextView ?: child.findViewWithTag<TextView>("tileSub"))
                ?.maxLines = if (h < 480) 1 else 2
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
