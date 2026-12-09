package com.pmwp.slowdreamer.ui

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.view.GestureDetector
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import android.view.View
import com.pmwp.slowdreamer.core.Marker
import com.pmwp.slowdreamer.core.PEAK_BLOCK
import com.pmwp.slowdreamer.core.Peaks
import com.pmwp.slowdreamer.core.SAMPLE_RATE
import kotlin.math.abs

/**
 * The waveform, adapted to touch. Tap moves the time marker, double-tap plays
 * from there. Dragging makes a loop; its middle slides it and its edges resize
 * it. Dragging the time marker scrubs (move the finger down below the waveform
 * for fine control). Two fingers pinch to zoom and slide along. Holding on a
 * marker or the loop offers to delete it; holding elsewhere adds a marker.
 * Tapping the top strip between two section markers loops that section.
 */
@SuppressLint("ViewConstructor")
class WaveformView(context: Context, private val listener: Listener) : View(context) {
    interface Listener {
        fun onSeek(seconds: Double, finished: Boolean)
        fun onPlayFrom(seconds: Double)
        fun onLoopChanged(start: Double?, end: Double?, finished: Boolean)
        fun onMarkersChanged()
        fun onTrimChanged(start: Double, end: Double)
        fun onHold(seconds: Double, marker: Marker?, insideLoop: Boolean)
        fun onDownbeatPicked(seconds: Double)
        fun onSectionLoop(start: Double, end: Double)
        fun onViewChanged()
    }

    companion object {
        /** Section markers (S) have their own colour, as on Windows; tapping between two loops that section. */
        const val SECTION_COLOR = "#f38ba8"
    }

    /** The next tap sets the downbeat instead of moving the time marker. */
    var pickDownbeat = false
        set(value) { field = value; invalidate() }

    /** What a tap does while picking: set where a bar starts, or tap beats to give the beat. */
    var pickText = "Tap where a bar starts"
        set(value) { field = value; invalidate() }

    /** Stretches where the beat couldn't be followed: shown pink, with no bar lines. */
    private var unfollowed: List<Pair<Double, Double>> = emptyList()

    fun setUnfollowed(spans: List<Pair<Double, Double>>) {
        unfollowed = spans
        invalidate()
    }

    /** With a beat, loops are made of whole beats: from the start of the first beat touched to the end of the last. */
    private fun beatStart(time: Double): Double {
        if (beats.size < 2) return time
        val index = beats.binarySearch(time).let { if (it < 0) -it - 2 else it }.coerceIn(0, beats.size - 1)
        return beats[index]
    }

    private fun beatEnd(time: Double): Double {
        if (beats.size < 2) return time
        val index = beats.binarySearch(time).let { if (it < 0) -it - 1 else it + 1 }.coerceIn(0, beats.size - 1)
        return beats[index]
    }

    private enum class Drag { NONE, PENDING, NEW_LOOP, LOOP_START, LOOP_END, LOOP_MOVE, PLAYHEAD, MARKER, TRIM_START, TRIM_END, PINCH }

    private val density = resources.displayMetrics.density
    private val touchSlop = 24 * density
    private val headZone = 26 * density

    private var peaks: Peaks? = null
    private var duration = 0.0
    private var rangeStart = 0.0
    private var rangeEnd = 0.0
    private var viewStart = 0.0
    private var viewSpan = 0.0
    private var position = 0.0
    private var message: String? = "Tap Open to choose a song or video"

    var loopStart: Double? = null
        private set
    var loopEnd: Double? = null
        private set
    var markers: MutableList<Marker> = mutableListOf()
    var trimMode = false
        private set
    var trimStart = 0.0
        private set
    var trimEnd = 0.0
        private set
    var keepCentered = false
    private var beats: List<Double> = emptyList()
    private var bars: Set<Int> = emptySet()

    private var columnsLow = FloatArray(0)
    private var columnsHigh = FloatArray(0)
    private var columnsDirty = true

    private var drag = Drag.NONE
    private var downX = 0f
    private var downY = 0f
    private var grabOffset = 0.0
    private var loopLength = 0.0
    private var dragMarker: Marker? = null
    private var anchor = 0.0
    private var scrubLastX = 0f
    private var scrubTime = 0.0

    private val wavePaint = Paint().apply { color = Colors.WAVE; strokeWidth = 1f }
    private val loopPaint = Paint().apply { color = Colors.LOOP_FILL }
    private val loopEdgePaint = Paint().apply { color = Colors.LOOP; strokeWidth = 2 * density }
    private val headPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Colors.HEAD; strokeWidth = 2 * density }
    private val markerPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { strokeWidth = 2 * density }
    private val trimPaint = Paint().apply { color = Colors.TRIM_SHADE }
    private val trimEdgePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Colors.TRIM; strokeWidth = 3 * density }
    private val unfollowedPaint = Paint().apply { color = Color.parseColor("#2DF38BA8") }
    private val barNumberPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.parseColor("#F9E2AF"); textSize = 11 * resources.displayMetrics.density }
    private val beatPaint = Paint().apply { color = Colors.BEAT; strokeWidth = 1f }
    private val barPaint = Paint().apply { color = Colors.BAR; strokeWidth = 2 * density }
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Colors.TEXT_DIM
        textSize = 14 * density
        textAlign = Paint.Align.CENTER
    }
    private val path = Path()
    private val labelPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { textSize = 12 * density }
    private val pickPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Colors.TEXT
        textSize = 14 * density
        textAlign = Paint.Align.CENTER
    }

    private val scale = ScaleGestureDetector(context, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
        private var lastFocus = 0f

        override fun onScaleBegin(detector: ScaleGestureDetector): Boolean {
            lastFocus = detector.focusX
            cancelDrag()
            drag = Drag.PINCH
            return true
        }

        override fun onScale(detector: ScaleGestureDetector): Boolean {
            val focusTime = xToTime(detector.focusX)
            val full = rangeEnd - rangeStart
            val minimum = minOf(full, 0.25)
            viewSpan = (viewSpan / detector.scaleFactor).coerceIn(minimum, full)
            val slide = (detector.focusX - lastFocus) / width * viewSpan
            lastFocus = detector.focusX
            setViewStart(focusTime - detector.focusX / width * viewSpan - slide)
            return true
        }
    })

    private val gestures = GestureDetector(context, object : GestureDetector.SimpleOnGestureListener() {
        override fun onDoubleTap(event: MotionEvent): Boolean {
            if (peaks != null) listener.onPlayFrom(xToTime(event.x))
            return true
        }

        override fun onSingleTapConfirmed(event: MotionEvent): Boolean {
            if (peaks == null) return true
            val time = xToTime(event.x)
            if (pickDownbeat) {
                pickDownbeat = false
                listener.onDownbeatPicked(time)
                return true
            }
            if (event.y < headZone * 1.6f && markerAt(event.x, event.y) == null) {
                val sections = markers.filter { it.color.equals(SECTION_COLOR, true) }.map { it.time }.sorted()
                val pair = sections.zipWithNext().firstOrNull { (a, b) -> time in a..b }
                if (pair != null) {
                    listener.onSectionLoop(pair.first, pair.second)
                    return true
                }
            }
            listener.onSeek(time, true)
            return true
        }

        override fun onLongPress(event: MotionEvent) {
            if (peaks == null || drag != Drag.PENDING && drag != Drag.LOOP_MOVE && drag != Drag.MARKER) return
            val time = xToTime(event.x)
            val marker = markerAt(event.x, event.y)
            cancelDrag()
            performHapticFeedback(android.view.HapticFeedbackConstants.LONG_PRESS)
            listener.onHold(time, marker, insideLoop(time))
        }
    })

    fun setAudio(peaks: Peaks?, duration: Double) {
        this.peaks = peaks
        this.duration = duration
        rangeStart = 0.0
        rangeEnd = duration
        viewStart = 0.0
        viewSpan = duration
        position = 0.0
        message = null
        loopStart = null
        loopEnd = null
        markers = mutableListOf()
        trimMode = false
        trimStart = 0.0
        trimEnd = duration
        beats = emptyList()
        bars = emptySet()
        columnsDirty = true
        invalidate()
    }

    fun setMessage(text: String?) {
        message = text
        invalidate()
    }

    fun setLoop(start: Double?, end: Double?) {
        loopStart = start
        loopEnd = end
        invalidate()
    }

    fun setBeats(beats: List<Double>?, bars: Set<Int>) {
        this.beats = beats ?: emptyList()
        this.bars = bars
        invalidate()
    }

    fun setTrimMode(enabled: Boolean) {
        trimMode = enabled
        if (enabled) {
            // Handles work across the whole song, even after an earlier commit.
            setRange(0.0, duration)
        }
        invalidate()
    }

    fun setTrim(start: Double, end: Double) {
        trimStart = start
        trimEnd = end
        invalidate()
    }

    /** After committing, the waveform shows only the trimmed part. */
    fun showOnly(start: Double, end: Double) = setRange(start, end)

    private fun setRange(start: Double, end: Double) {
        rangeStart = start
        rangeEnd = end
        viewStart = start
        viewSpan = end - start
        columnsDirty = true
        invalidate()
    }

    fun setPosition(seconds: Double) {
        position = seconds
        if (drag == Drag.NONE && viewSpan < rangeEnd - rangeStart) {
            if (keepCentered) {
                setViewStart(seconds - viewSpan / 2)
            } else if (seconds < viewStart || seconds > viewStart + viewSpan) {
                setViewStart(seconds - viewSpan * 0.1)
            }
        }
        invalidate()
    }

    fun zoomBy(factor: Double) {
        if (peaks == null) return
        val full = rangeEnd - rangeStart
        val center = loopStart?.let { start -> loopEnd?.let { (start + it) / 2 } } ?: position
        viewSpan = (viewSpan / factor).coerceIn(minOf(full, 0.25), full)
        setViewStart(center - viewSpan / 2)
    }

    /** How far in the view is zoomed: 1 shows the whole song (or trimmed part). */
    val zoomFactor get() = if (viewSpan <= 0) 1.0 else (rangeEnd - rangeStart) / viewSpan

    /** Where the view starts, from 0 (the beginning) to 1 (as far right as it goes). */
    var viewStartFraction: Double
        get() {
            val room = (rangeEnd - rangeStart) - viewSpan
            return if (room <= 0) 0.0 else (viewStart - rangeStart) / room
        }
        set(value) {
            val room = (rangeEnd - rangeStart) - viewSpan
            setViewStart(rangeStart + value.coerceIn(0.0, 1.0) * maxOf(0.0, room))
        }

    val visibleFraction get() = if (rangeEnd <= rangeStart) 1.0 else viewSpan / (rangeEnd - rangeStart)

    fun zoomFit() {
        viewSpan = rangeEnd - rangeStart
        setViewStart(rangeStart)
    }

    private fun setViewStart(start: Double) {
        viewStart = start.coerceIn(rangeStart, maxOf(rangeStart, rangeEnd - viewSpan))
        columnsDirty = true
        invalidate()
        listener.onViewChanged()
    }

    private fun timeToX(time: Double) = if (viewSpan <= 0) 0f else ((time - viewStart) / viewSpan * width).toFloat()

    private fun xToTime(x: Float) = (viewStart + x / width * viewSpan).coerceIn(rangeStart, rangeEnd)

    private fun insideLoop(time: Double): Boolean {
        val start = loopStart ?: return false
        val end = loopEnd ?: return false
        return time in start..end
    }

    private fun markerAt(x: Float, y: Float): Marker? {
        if (y > headZone * 1.6f) return null
        return markers.minByOrNull { abs(timeToX(it.time) - x) }?.takeIf { abs(timeToX(it.time) - x) < touchSlop }
    }

    private fun cancelDrag() {
        drag = Drag.NONE
        dragMarker = null
    }

    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (peaks == null) return true
        parent?.requestDisallowInterceptTouchEvent(true)
        scale.onTouchEvent(event)
        gestures.onTouchEvent(event)
        if (event.pointerCount > 1 || scale.isInProgress) return true
        if (drag == Drag.PINCH) {
            if (event.actionMasked == MotionEvent.ACTION_UP) cancelDrag()
            return true
        }
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> begin(event.x, event.y)
            MotionEvent.ACTION_MOVE -> move(event.x, event.y)
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> finish()
        }
        return true
    }

    private fun begin(x: Float, y: Float) {
        downX = x
        downY = y
        val time = xToTime(x)
        grabOffset = 0.0
        if (trimMode) {
            val toStart = abs(timeToX(trimStart) - x)
            val toEnd = abs(timeToX(trimEnd) - x)
            if (minOf(toStart, toEnd) < touchSlop) {
                drag = if (toStart <= toEnd) Drag.TRIM_START else Drag.TRIM_END
                return
            }
        }
        val marker = markerAt(x, y)
        if (marker != null) {
            dragMarker = marker
            grabOffset = marker.time - time
            drag = Drag.MARKER
            return
        }
        if (abs(timeToX(position) - x) < touchSlop && y < headZone * 1.6f) {
            drag = Drag.PLAYHEAD
            scrubLastX = x
            scrubTime = position
            return
        }
        val start = loopStart
        val end = loopEnd
        if (start != null && end != null) {
            val toStart = abs(timeToX(start) - x)
            val toEnd = abs(timeToX(end) - x)
            if (minOf(toStart, toEnd) < touchSlop) {
                drag = if (toStart <= toEnd) Drag.LOOP_START else Drag.LOOP_END
                return
            }
            if (time in start..end) {
                grabOffset = start - time
                loopLength = end - start
                drag = Drag.LOOP_MOVE
                return
            }
        }
        anchor = time
        drag = Drag.PENDING
    }

    private fun move(x: Float, y: Float) {
        val time = xToTime(x)
        val moved = abs(x - downX) > 12 * density
        when (drag) {
            Drag.PENDING -> if (moved) {
                drag = Drag.NEW_LOOP
                listener.onLoopChanged(beatStart(minOf(anchor, time)), beatEnd(maxOf(anchor, time)), false)
            }
            Drag.NEW_LOOP -> {
                edgeScroll(x)
                val now = xToTime(x)
                listener.onLoopChanged(beatStart(minOf(anchor, now)), beatEnd(maxOf(anchor, now)), false)
            }
            Drag.LOOP_START -> {
                edgeScroll(x)
                listener.onLoopChanged(minOf(beatStart(xToTime(x)), loopEnd!! - 0.02), loopEnd, false)
            }
            Drag.LOOP_END -> {
                edgeScroll(x)
                listener.onLoopChanged(loopStart, maxOf(beatEnd(xToTime(x)), loopStart!! + 0.02), false)
            }
            Drag.LOOP_MOVE -> if (moved) {
                val start = (time + grabOffset).coerceIn(rangeStart, rangeEnd - loopLength)
                listener.onLoopChanged(start, start + loopLength, false)
            }
            Drag.MARKER -> if (moved) {
                dragMarker?.time = (time + grabOffset).coerceIn(rangeStart, rangeEnd)
                invalidate()
            }
            Drag.PLAYHEAD -> {
                // The further below the waveform, the finer the control.
                val fine = if (y > height + 40 * density) 0.1 else 1.0
                scrubTime = (scrubTime + (x - scrubLastX) / width * viewSpan * fine).coerceIn(rangeStart, rangeEnd)
                scrubLastX = x
                listener.onSeek(scrubTime, false)
            }
            Drag.TRIM_START -> {
                trimStart = minOf(time, trimEnd - 0.05)
                listener.onTrimChanged(trimStart, trimEnd)
                invalidate()
            }
            Drag.TRIM_END -> {
                trimEnd = maxOf(time, trimStart + 0.05)
                listener.onTrimChanged(trimStart, trimEnd)
                invalidate()
            }
            else -> Unit
        }
    }

    private fun edgeScroll(x: Float) {
        if (viewSpan >= rangeEnd - rangeStart) return
        val edge = width * 0.08f
        if (x < edge) setViewStart(viewStart - viewSpan * 0.02)
        if (x > width - edge) setViewStart(viewStart + viewSpan * 0.02)
    }

    private fun finish() {
        when (drag) {
            Drag.NEW_LOOP, Drag.LOOP_START, Drag.LOOP_END, Drag.LOOP_MOVE ->
                listener.onLoopChanged(loopStart, loopEnd, true)
            Drag.MARKER -> listener.onMarkersChanged()
            Drag.PLAYHEAD -> listener.onSeek(scrubTime, true)
            else -> Unit
        }
        cancelDrag()
    }

    private fun rebuildColumns() {
        val data = peaks ?: return
        val columns = width
        if (columns <= 0) return
        if (columnsLow.size != columns) {
            columnsLow = FloatArray(columns)
            columnsHigh = FloatArray(columns)
        }
        val blocksPerSecond = SAMPLE_RATE / PEAK_BLOCK.toDouble()
        for (x in 0 until columns) {
            val first = ((viewStart + viewSpan * x / columns) * blocksPerSecond).toInt().coerceIn(0, data.size)
            val last = ((viewStart + viewSpan * (x + 1) / columns) * blocksPerSecond).toInt().coerceIn(first, data.size)
            var low = 0f
            var high = 0f
            for (block in first until maxOf(last, minOf(first + 1, data.size))) {
                if (data.low[block] < low) low = data.low[block]
                if (data.high[block] > high) high = data.high[block]
            }
            columnsLow[x] = low
            columnsHigh[x] = high
        }
        columnsDirty = false
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        columnsDirty = true
    }

    // Handles at the screen edges must not trigger Android's back swipe. Android allows 200 dp per edge.
    override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
        super.onLayout(changed, left, top, right, bottom)
        if (android.os.Build.VERSION.SDK_INT >= 29) {
            val edge = (32 * density).toInt()
            val tall = minOf(height, (200 * density).toInt())
            val from = (height - tall) / 2
            systemGestureExclusionRects = listOf(
                android.graphics.Rect(0, from, edge, from + tall),
                android.graphics.Rect(width - edge, from, width, from + tall),
            )
        }
    }

    override fun onDraw(canvas: Canvas) {
        canvas.drawColor(Colors.PANEL)
        val text = message
        if (peaks == null || text != null) {
            canvas.drawText(text ?: "", width / 2f, height / 2f, textPaint)
            if (peaks == null) return
        }
        if (columnsDirty) rebuildColumns()
        val top = headZone
        val middle = (top + height) / 2f
        val half = (height - top) / 2f * 0.95f

        val start = loopStart
        val end = loopEnd
        if (start != null && end != null) {
            canvas.drawRect(timeToX(start), 0f, timeToX(end), height.toFloat(), loopPaint)
        }
        for ((from, to) in unfollowed) {
            val a = timeToX(from)
            val b = timeToX(to)
            if (b > 0 && a < width) canvas.drawRect(a, top, b, height.toFloat(), unfollowedPaint)
        }
        for (x in columnsLow.indices) {
            canvas.drawLine(x.toFloat(), middle - columnsHigh[x] * half, x.toFloat(), middle - columnsLow[x] * half + 1, wavePaint)
        }
        val index = beats.binarySearch(viewStart).let { if (it < 0) -it - 1 else it }
        val visible = beats.subList(index, beats.size).takeWhile { it <= viewStart + viewSpan }
        if (visible.size < width / 6) {
            val barStarts = bars.sorted()
            for ((offset, beat) in visible.withIndex()) {
                val x = timeToX(beat)
                val bar = index + offset in bars
                canvas.drawLine(x, top, x, height.toFloat(), if (bar) barPaint else beatPaint)
                if (bar && visible.size < width / 14) {
                    // Bar numbers along the bottom, so loops can be made by bars.
                    val number = barStarts.binarySearch(index + offset) + 1
                    canvas.drawText("$number", x + 3 * density, height - 4 * density, barNumberPaint)
                }
            }
        }
        if (start != null && end != null) {
            for (edge in listOf(start, end)) {
                val x = timeToX(edge)
                canvas.drawLine(x, 0f, x, height.toFloat(), loopEdgePaint)
            }
        }
        for (marker in markers) {
            val x = timeToX(marker.time)
            if (x < -20 || x > width + 20) continue
            markerPaint.color = runCatching { Color.parseColor(marker.color) }.getOrDefault(Colors.LOOP)
            canvas.drawLine(x, 0f, x, height.toFloat(), markerPaint)
            path.reset()
            path.moveTo(x, 0f)
            path.lineTo(x + 14 * density, 0f)
            path.lineTo(x + 14 * density, 10 * density)
            path.lineTo(x, 16 * density)
            path.close()
            canvas.drawPath(path, markerPaint)
            if (marker.label.isNotEmpty()) {
                labelPaint.color = markerPaint.color
                canvas.drawText(marker.label, x + 16 * density, 12 * density, labelPaint)
            }
        }
        if (trimMode) {
            canvas.drawRect(0f, 0f, timeToX(trimStart), height.toFloat(), trimPaint)
            canvas.drawRect(timeToX(trimEnd), 0f, width.toFloat(), height.toFloat(), trimPaint)
            for (edge in listOf(trimStart, trimEnd)) {
                val x = timeToX(edge)
                canvas.drawLine(x, 0f, x, height.toFloat(), trimEdgePaint)
                canvas.drawCircle(x, height / 2f, 9 * density, trimEdgePaint)
            }
        }
        if (pickDownbeat) {
            canvas.drawColor(Color.parseColor("#3300A0FF"))
            canvas.drawText(pickText, width / 2f, height - 12 * density, pickPaint)
        }
        val x = timeToX(position)
        canvas.drawLine(x, 0f, x, height.toFloat(), headPaint)
        path.reset()
        path.moveTo(x - 11 * density, 0f)
        path.lineTo(x + 11 * density, 0f)
        path.lineTo(x, 18 * density)
        path.close()
        canvas.drawPath(path, headPaint)
    }
}
