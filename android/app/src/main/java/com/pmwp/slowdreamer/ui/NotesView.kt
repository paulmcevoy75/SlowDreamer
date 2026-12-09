package com.pmwp.slowdreamer.ui

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import android.view.View
import com.pmwp.slowdreamer.core.NoteEvent
import com.pmwp.slowdreamer.core.NoteTools
import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * Note guesses shown two ways: notes falling onto a piano, or a scrolling grand
 * staff. Pinch to show more or less time. On the staff, drag to make a loop.
 */
@SuppressLint("ViewConstructor", "ClickableViewAccessibility")
class NotesView(
    context: Context,
    private val onLoop: (Double, Double) -> Unit,
    private val onSeek: (Double) -> Unit,
) : View(context) {
    enum class Mode { PIANO, STAFF }

    var mode = Mode.PIANO
        set(value) { field = value; invalidate() }
    var key = 0
        set(value) { field = value; invalidate() }
    var transpose = 0
        set(value) { field = value; invalidate() }
    /** Notes this many cents or more from the 12 pitches are marked; null hides marks. */
    var truePitchFrom: Double? = null
        set(value) { field = value; invalidate() }
    var markArrows = true
    var markCents = false
    var markColor = false
    var noTails = false
    var extended = false

    /** Staff spacing: how many pixels a second of music takes. */
    var pixelsPerSecond = 220f
        set(value) { field = value; invalidate() }

    private var notes: List<NoteEvent> = emptyList()
    private var starts = DoubleArray(0)
    private var longest = 0.0
    private var position = 0.0
    private var seconds = 6.0
    private var downX = 0f
    private var moved = false
    private var message: String? = null
    private var beats: List<Double> = emptyList()
    private var bars: Set<Int> = emptySet()
    private var bpm: Double? = null
    private var loopStart: Double? = null
    private var loopEnd: Double? = null

    private val density = resources.displayMetrics.density
    private val fill = Paint(Paint.ANTI_ALIAS_FLAG)
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply { strokeWidth = density }
    private val text = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Colors.TEXT
        textSize = 13 * density
    }

    private var dragFrom: Double? = null
    private var dragTo: Double? = null
    private val scale = ScaleGestureDetector(context, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
        override fun onScale(detector: ScaleGestureDetector): Boolean {
            if (mode == Mode.PIANO) {
                seconds = (seconds / detector.scaleFactor).coerceIn(1.5, 30.0)
            } else {
                pixelsPerSecond = (pixelsPerSecond * detector.scaleFactor).coerceIn(30f, 1200f)
                onZoom?.invoke(pixelsPerSecond)
            }
            invalidate()
            return true
        }
    })

    /** Called when a pinch changes the staff spacing, so automatic spacing can switch off. */
    var onZoom: ((Float) -> Unit)? = null

    fun setNotes(events: List<NoteEvent>, status: String?) {
        notes = events
        starts = DoubleArray(events.size) { events[it].start }
        longest = events.maxOfOrNull { it.end - it.start } ?: 0.0
        message = status
        invalidate()
    }

    fun setGrid(beats: List<Double>?, bars: Set<Int>, bpm: Double?) {
        this.beats = beats ?: emptyList()
        this.bars = bars
        this.bpm = bpm
        invalidate()
    }

    fun setLoop(start: Double?, end: Double?) {
        loopStart = start
        loopEnd = end
        invalidate()
    }

    fun setPosition(seconds: Double) {
        position = seconds
        invalidate()
    }

    private fun visible(from: Double, to: Double): List<NoteEvent> {
        var index = starts.binarySearch(from - longest).let { if (it < 0) -it - 1 else it }
        val result = ArrayList<NoteEvent>()
        while (index < notes.size && notes[index].start <= to) {
            if (notes[index].end >= from) result.add(notes[index])
            index++
        }
        return result
    }

    /** Off-tune notes get a warm or cool colour depending on direction. */
    // Each note's cents are already measured from the nearest of the 12 pitches around the recording's tuning.
    private fun tint(note: NoteEvent, base: Int): Int {
        val limit = truePitchFrom ?: return base
        if (!markColor || abs(note.cents) < limit) return base
        return if (note.cents > 0) Color.parseColor("#FF8A50") else Color.parseColor("#50C8FF")
    }

    private fun mark(note: NoteEvent): String? {
        val limit = truePitchFrom ?: return null
        if (abs(note.cents) < limit) return null
        val arrow = if (markArrows) (if (note.cents > 0) "↑" else "↓") else ""
        val number = if (markCents) "${if (note.cents > 0) "+" else "−"}${abs(note.cents).roundToInt()}¢" else ""
        return (arrow + number).takeIf { it.isNotEmpty() }
    }

    override fun onDraw(canvas: Canvas) {
        canvas.drawColor(Colors.PANEL)
        if (mode == Mode.PIANO) drawPiano(canvas) else drawStaff(canvas)
        message?.let {
            text.textAlign = Paint.Align.LEFT
            text.color = Colors.TEXT_DIM
            canvas.drawText(it, 8 * density, 18 * density, text)
            text.color = Colors.TEXT
        }
    }

    // ----- falling notes ----------------------------------------------------

    private val low = 21
    private val high = 108
    private val whiteKeys = (low..high).filter { it % 12 !in setOf(1, 3, 6, 8, 10) }

    private fun keyRect(midi: Int, keyboardTop: Float): RectF {
        val whiteWidth = width / whiteKeys.size.toFloat()
        val black = midi % 12 in setOf(1, 3, 6, 8, 10)
        val whiteIndex = whiteKeys.indexOfFirst { it >= midi }.let { if (black) it - 1 else it }
        val left = whiteIndex * whiteWidth + if (black) whiteWidth * 0.65f else 0f
        val keyWidth = if (black) whiteWidth * 0.7f else whiteWidth
        return RectF(left, keyboardTop, left + keyWidth, height.toFloat() - if (black) (height - keyboardTop) * 0.4f else 0f)
    }

    private fun drawPiano(canvas: Canvas) {
        val keyboard = minOf(height * 0.28f, 70 * density)
        val top = height - keyboard
        val ahead = seconds / 2
        val shown = visible(position, position + ahead)
        val sounding = shown.filter { it.start <= position && it.end > position }.map { it.midi + transpose }.toSet()
        for (note in shown) {
            val midi = note.midi + transpose
            if (midi !in low..high) continue
            val rect = keyRect(midi, 0f)
            val bottom = top - ((note.start - position) / ahead * top).toFloat()
            val upper = top - ((note.end - position) / ahead * top).toFloat()
            fill.color = tint(note, if (midi % 12 in setOf(1, 3, 6, 8, 10)) Color.parseColor("#3D8FD6") else Colors.WAVE)
            canvas.drawRoundRect(rect.left + 1, maxOf(0f, upper), rect.right - 1, minOf(top, bottom), 3 * density, 3 * density, fill)
        }
        for (black in listOf(false, true)) {
            for (midi in low..high) {
                if ((midi % 12 in setOf(1, 3, 6, 8, 10)) != black) continue
                val rect = keyRect(midi, top)
                fill.color = when {
                    midi in sounding -> Colors.LOOP
                    black -> Color.parseColor("#111317")
                    else -> Color.parseColor("#E8E8E8")
                }
                canvas.drawRect(rect.left + 0.5f, rect.top, rect.right - 0.5f, rect.bottom, fill)
            }
        }
        text.textAlign = Paint.Align.CENTER
        text.textSize = 10 * density
        text.color = Color.DKGRAY
        for (c in listOf(24, 36, 48, 60, 72, 84, 96)) {
            val rect = keyRect(c, top)
            canvas.drawText(NoteTools.midiName(c), rect.centerX(), height - 4 * density, text)
        }
        text.color = Colors.TEXT
        text.textSize = 13 * density
    }

    private fun noteAt(x: Float, y: Float): NoteEvent? {
        val keyboard = minOf(height * 0.28f, 70 * density)
        val top = height - keyboard
        val ahead = seconds / 2
        val slack = 8 * density
        return visible(position, position + ahead).firstOrNull { note ->
            val rect = keyRect(note.midi + transpose, 0f)
            val bottom = top - ((note.start - position) / ahead * top).toFloat()
            val upper = top - ((note.end - position) / ahead * top).toFloat()
            x in rect.left - slack..rect.right + slack && y in upper - slack..bottom + slack
        }
    }

    // ----- grand staff ------------------------------------------------------

    private fun stepY(step: Int, gap: Float, middleC: Float) = middleC - (step - 28) * gap / 2

    private fun drawStaff(canvas: Canvas) {
        val gap = minOf(height / 22f, 12 * density)
        val middleC = height / 2f
        val headX = width * 0.3f
        fun x(time: Double) = headX + ((time - position) * pixelsPerSecond).toFloat()

        val from = position - headX / pixelsPerSecond
        val to = position + (width - headX) / pixelsPerSecond
        val start = loopStart
        val end = loopEnd
        if (start != null && end != null) {
            fill.color = Colors.LOOP_FILL
            canvas.drawRect(x(start), 0f, x(end), height.toFloat(), fill)
        }
        val dragA = dragFrom
        val dragB = dragTo
        if (dragA != null && dragB != null) {
            fill.color = Colors.LOOP_FILL
            canvas.drawRect(x(minOf(dragA, dragB)), 0f, x(maxOf(dragA, dragB)), height.toFloat(), fill)
        }

        line.color = Color.parseColor("#9AA0AA")
        line.strokeWidth = density
        for (step in listOf(30, 32, 34, 36, 38, 18, 20, 22, 24, 26)) {
            val y = stepY(step, gap, middleC)
            canvas.drawLine(0f, y, width.toFloat(), y, line)
        }
        // Bar lines from the beat grid.
        if (beats.isNotEmpty()) {
            line.color = Color.parseColor("#707680")
            for ((index, beat) in beats.withIndex()) {
                if (index !in bars || beat < from || beat > to) continue
                val bx = x(beat)
                canvas.drawLine(bx, stepY(38, gap, middleC), bx, stepY(18, gap, middleC), line)
            }
        }
        fitGlyph(canvas, "𝄞", stepY(38, gap, middleC) - gap * 1.4f, stepY(30, gap, middleC) + gap * 1.6f)
        fitGlyph(canvas, "𝄢", stepY(26, gap, middleC) - gap * 0.15f, stepY(21, gap, middleC))
        drawKeySignature(canvas, gap, middleC)

        val beat = bpm?.let { 60.0 / it }
        for (note in visible(from, to)) {
            val (step, accidental) = NoteTools.spell(note.midi + transpose, key)
            val y = stepY(step, gap, middleC)
            val nx = x(note.start)
            line.color = Color.parseColor("#9AA0AA")
            // Ledger lines above, below and at middle C.
            val ledgers = when {
                step >= 40 -> (40..step step 2).toList()
                step <= 16 -> (16 downTo step step 2).toList()
                step == 28 -> listOf(28)
                else -> emptyList()
            }
            for (ledger in ledgers) {
                val ly = stepY(ledger, gap, middleC)
                canvas.drawLine(nx - gap * 0.9f, ly, nx + gap * 0.9f, ly, line)
            }
            val color = tint(note, Colors.TEXT)
            fill.color = color
            val length = note.end - note.start
            val hollow = beat != null && length >= beat * 1.8
            if (beat != null) {
                // A faint bar shows roughly how long the note lasts.
                fill.alpha = 60
                canvas.drawRect(nx, y - gap * 0.25f, x(note.end), y + gap * 0.25f, fill)
                fill.alpha = 255
            }
            fill.style = if (hollow) Paint.Style.STROKE else Paint.Style.FILL
            fill.strokeWidth = 1.6f * density
            if (extended) {
                // Long shapes that last as long as the note.
                val end = maxOf(x(note.end), nx + gap * 1.2f)
                canvas.drawRoundRect(nx - gap * 0.62f, y - gap * 0.45f, end, y + gap * 0.45f, gap * 0.45f, gap * 0.45f, fill)
            } else {
                canvas.drawOval(nx - gap * 0.62f, y - gap * 0.45f, nx + gap * 0.62f, y + gap * 0.45f, fill)
            }
            fill.style = Paint.Style.FILL
            if (beat != null && !noTails && !extended && onGrid(note.start, beat)) {
                val up = step < 34 && step != 28 && step >= 22 || step < 16
                val stemX = if (up) nx + gap * 0.58f else nx - gap * 0.58f
                val tip = if (up) y - gap * 3.3f else y + gap * 3.3f
                line.color = color
                line.strokeWidth = 1.2f * density
                if (length < beat * 0.95) canvas.drawLine(stemX, y, stemX, tip, line)
                val flags = when {
                    length < beat * 0.35 -> 2
                    length < beat * 0.7 -> 1
                    else -> 0
                }
                for (flag in 0 until flags) {
                    val fy = tip + (if (up) 1 else -1) * flag * gap * 0.7f
                    canvas.drawLine(stemX, fy, stemX + gap * 0.8f, fy + (if (up) 1 else -1) * gap, line)
                }
                line.strokeWidth = density
            }
            if (accidental != null) {
                text.textSize = gap * 1.6f
                text.textAlign = Paint.Align.RIGHT
                text.color = color
                canvas.drawText(accidental, nx - gap * 0.75f, y + gap * 0.55f, text)
            }
            mark(note)?.let {
                text.textSize = 10 * density
                text.textAlign = Paint.Align.CENTER
                text.color = color
                canvas.drawText(it, nx, y - gap * 0.8f, text)
            }
            text.color = Colors.TEXT
        }
        line.color = Colors.HEAD
        line.strokeWidth = 2 * density
        canvas.drawLine(headX, 0f, headX, height.toFloat(), line)
        line.strokeWidth = density
        text.textSize = 13 * density
    }

    private val bounds = android.graphics.Rect()

    /** Draws a clef so its ink fills the space from [top] to [bottom], whatever the font. */
    private fun fitGlyph(canvas: Canvas, glyph: String, top: Float, bottom: Float) {
        text.textAlign = Paint.Align.LEFT
        text.textSize = 100f
        text.getTextBounds(glyph, 0, glyph.length, bounds)
        if (bounds.height() <= 0) return
        val scale = (bottom - top) / bounds.height()
        text.textSize = 100f * scale
        canvas.drawText(glyph, 4 * density - bounds.left * scale, top - bounds.top * scale, text)
    }

    /** Stems and flags only on notes that clearly sit on a sixteenth of the beat grid. */
    private fun onGrid(time: Double, beat: Double): Boolean {
        val reference = beats.firstOrNull() ?: 0.0
        val sixteenth = beat / 4
        val offset = ((time - reference) / sixteenth)
        return abs(offset - offset.roundToInt()) < 0.15
    }

    private fun drawKeySignature(canvas: Canvas, gap: Float, middleC: Float) {
        if (key == 0) return
        val sharps = listOf(38, 35, 39, 36, 33, 37, 34)
        val flats = listOf(34, 37, 33, 36, 32, 35, 31)
        val steps = if (key > 0) sharps.take(key) else flats.take(-key)
        text.textSize = gap * 1.6f
        text.textAlign = Paint.Align.CENTER
        for ((index, step) in steps.withIndex()) {
            val kx = gap * 4.2f + index * gap * 0.9f
            val sign = if (key > 0) NoteTools.SHARP else NoteTools.FLAT
            canvas.drawText(sign, kx, stepY(step, gap, middleC) + gap * 0.55f, text)
            canvas.drawText(sign, kx, stepY(step - 14, gap, middleC) + gap * 0.55f, text)
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        parent?.requestDisallowInterceptTouchEvent(true)
        scale.onTouchEvent(event)
        if (event.pointerCount > 1 || scale.isInProgress) {
            dragFrom = null
            moved = true
            return true
        }
        if (mode == Mode.PIANO) {
            // Tapping a falling note jumps to it.
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    downX = event.x
                    moved = false
                }
                MotionEvent.ACTION_MOVE -> if (abs(event.x - downX) > 12 * density) moved = true
                MotionEvent.ACTION_UP -> if (!moved) noteAt(event.x, event.y)?.let { onSeek(it.start) }
            }
            return true
        }
        val time = position + (event.x - width * 0.3f) / pixelsPerSecond
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                dragFrom = time
                dragTo = time
                downX = event.x
                moved = false
            }
            MotionEvent.ACTION_MOVE -> {
                if (abs(event.x - downX) > 12 * density) moved = true
                dragTo = time
                invalidate()
            }
            MotionEvent.ACTION_UP -> {
                val a = dragFrom
                val b = dragTo
                // A tap jumps there; a drag makes a loop.
                if (!moved) onSeek(time.coerceAtLeast(0.0))
                else if (a != null && b != null && abs(b - a) > 0.1) onLoop(minOf(a, b).coerceAtLeast(0.0), maxOf(a, b))
                dragFrom = null
                invalidate()
            }
            MotionEvent.ACTION_CANCEL -> dragFrom = null
        }
        return true
    }
}
