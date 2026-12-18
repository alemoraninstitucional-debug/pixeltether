package io.pixeltether.room

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.util.AttributeSet
import android.view.View
import android.view.ViewGroup
import kotlin.math.min

/**
 * Small static pixel-art Pixelthe handheld avatar used in Lobby player cartridges.
 * Reuses Pixelthe's four signature palette colours (purple, mint, yellow, pink) so each player slot has an instant
 * colour identity without adding any animation loop.
 */
class PlayerAvatarView @JvmOverloads constructor(
    ctx: Context,
    attrs: AttributeSet? = null
) : View(ctx, attrs) {

    enum class Mood { EMPTY, JOINING, READY, GONE }

    companion object {
        /** P1 purple, P2 mint, P3 yellow, P4 pink — same palette as PixeltheView. */
        val SLOT_COLORS = intArrayOf(
            0xFF9D8CF0.toInt(),
            0xFF43D1C0.toInt(),
            0xFFFFCF5A.toInt(),
            0xFFFF6B8A.toInt()
        )
    }

    var slotColor: Int = SLOT_COLORS[0]
        set(v) { if (field != v) { field = v; invalidate() } }

    var mood: Mood = Mood.EMPTY
        set(v) { if (field != v) { field = v; invalidate() } }

    private val grid = arrayOf(
        ".BBBBBBBBBBBBBB.", "BhhhhhhhhhhhhhhB", "BBSSSSSSSSSSSSBB", "BBSLLLLLLLLLLSBB",
        "BBSLLLLLLLLLLSBB", "BBSLLLLLLLLLLSBB", "BBSLLLLLLLLLLSBB", "BBSLLLLLLLLLLSBB",
        "BBSLLLLLLLLLLSBB", "BBSLLLLLLLLLLSBB", "BBSLLLLLLLLLLSBB", "BBSSSSSSSSSSSSBB",
        "BBBBBBBBBBBBBBBB", "BBBBBBBBBBBBBBBB", "BBBDBBBBBBBBKBBB", "BBDDDBBBBBBKBKBB",
        "BBBDBBBBBBBBKBBB", "BBBBBBBBBBBBBBBB", "BBBBBBDDBDDBBBBB", "BBBBBBBBBBBBBBBB",
        "BBBBBBBBBBDBDBDB", "BBBBBBBBBBBBBBBB", "BBBBBBBBBBBBBBBB", ".BBBBBBBBBBBBBB."
    )
    private val faces = mapOf(
        Mood.READY to arrayOf(
            "..........", "..X....X..", ".X.X..X.X.", "..........",
            ".P......P.", "..X....X..", "...XXXX...", ".........."
        ),
        Mood.JOINING to arrayOf(
            "..........", "........W.", ".XX....XX.", "..........",
            "..........", "....XX....", "....XX....", ".........."
        ),
        Mood.GONE to arrayOf(
            "..........", ".X.X..X.X.", "..X....X..", ".X.X..X.X.",
            "..........", "...XXXX...", "..X....X..", ".........."
        )
    )

    private val ink = Color.rgb(28, 26, 51)
    private val bezel = Color.rgb(21, 19, 42)
    private val lcd = Color.rgb(158, 226, 216)
    private val blush = Color.rgb(255, 130, 158)
    private val wifi = Color.rgb(67, 209, 192)
    private val paint = Paint().apply { isAntiAlias = false }

    private fun mix(a: Int, b: Int, t: Float) = Color.rgb(
        (Color.red(a) + (Color.red(b) - Color.red(a)) * t).toInt(),
        (Color.green(a) + (Color.green(b) - Color.green(a)) * t).toInt(),
        (Color.blue(a) + (Color.blue(b) - Color.blue(a)) * t).toInt()
    )

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val u = min(width / 16f, height / 24f)
        if (u <= 0f) return
        val ox = (width - 16f * u) / 2f
        val oy = (height - 24f * u) / 2f

        val empty = mood == Mood.EMPTY
        val bodyCol = if (empty) 0xFF332D60.toInt() else slotColor
        val hiCol = if (empty) 0xFF433B78.toInt() else mix(slotColor, Color.WHITE, 0.35f)
        val lcdCol = if (empty) 0xFF211D42.toInt() else lcd
        val keyCol = if (empty) 0xFF26214A.toInt() else mix(ink, Color.WHITE, 0.15f)
        val dpadCol = if (empty) 0xFF241F46.toInt() else ink

        for ((y, row) in grid.withIndex()) {
            for ((x, ch) in row.withIndex()) {
                val col = when (ch) {
                    'B' -> bodyCol
                    'h' -> hiCol
                    'S' -> bezel
                    'L' -> lcdCol
                    'D' -> dpadCol
                    'K' -> keyCol
                    else -> continue
                }
                paint.color = col
                canvas.drawRect(ox + x * u, oy + y * u, ox + (x + 1) * u + 0.5f, oy + (y + 1) * u + 0.5f, paint)
            }
        }
        val face = faces[mood] ?: return
        for ((y, row) in face.withIndex()) {
            for ((x, ch) in row.withIndex()) {
                val col = when (ch) {
                    'X' -> ink
                    'P' -> blush
                    'W' -> wifi
                    else -> continue
                }
                paint.color = col
                canvas.drawRect(
                    ox + (3 + x) * u,
                    oy + (3 + y) * u,
                    ox + (4 + x) * u + 0.5f,
                    oy + (4 + y) * u + 0.5f,
                    paint
                )
            }
        }
    }
}

/**
 * Responsive cartridge bay for Lobby player slots: 1 column stacked in portrait for roomy player names and upload bars,
 * 2 columns in landscape so 2P/4P slots stretch cleanly across wide screens and handhelds.
 */
class SlotGrid @JvmOverloads constructor(
    ctx: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : ViewGroup(ctx, attrs, defStyleAttr) {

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

        val dm = resources.displayMetrics
        val landscape = dm.widthPixels > dm.heightPixels
        val cols = (if (landscape) 2 else 1).coerceAtMost(visible.size)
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
