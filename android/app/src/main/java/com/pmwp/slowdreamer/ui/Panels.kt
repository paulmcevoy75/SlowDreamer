package com.pmwp.slowdreamer.ui

import android.annotation.SuppressLint
import android.content.Context
import android.content.SharedPreferences
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.text.InputType
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.widget.CheckBox
import android.widget.EditText
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import com.pmwp.slowdreamer.core.Drums
import com.pmwp.slowdreamer.core.Midi
import com.pmwp.slowdreamer.core.NoteEvent
import com.pmwp.slowdreamer.core.NoteTools
import java.util.Locale
import kotlin.math.abs
import kotlin.math.log2
import kotlin.math.pow
import kotlin.math.roundToInt

/** What the panels need from the song window. */
interface PanelHost {
    val position: Double
    val playing: Boolean
    val loop: Pair<Double, Double>?
    val songName: String
    val bpm: Double?
    val beats: List<Double>?
    val bars: Set<Int>
    val perBar: Int
    val pitchSemitones: Double
    fun setLoop(start: Double, end: Double)
    fun seekTo(seconds: Double)
    fun hideTool()
    fun setPitchTotal(semitones: Double)
    fun saveFile(name: String, mime: String, bytes: ByteArray)
    fun toast(text: String)
}

private fun Context.headerRow(vararg views: View) = HorizontalScrollView(this).apply {
    isHorizontalScrollBarEnabled = false
    addView(row(*views).apply {
        for (i in 0 until childCount) (getChildAt(i).layoutParams as? LinearLayout.LayoutParams)?.setMargins(dpx(2), dpx(2), dpx(2), dpx(2))
    })
}

private fun Context.form() = column().apply { setPadding(dpx(20), dpx(8), dpx(20), 0) }

private fun Context.check(text: String, on: Boolean) = CheckBox(this).apply {
    this.text = text
    isChecked = on
}

private fun Context.number(value: Int) = EditText(this).apply {
    inputType = InputType.TYPE_CLASS_NUMBER
    setText(value.toString())
    minWidth = dpx(80)
}

private fun Context.slider(max: Int, value: Int, shown: TextView, describe: (Int) -> String) = SeekBar(this).apply {
    this.max = max
    progress = value
    shown.text = describe(value)
    setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
        override fun onProgressChanged(bar: SeekBar?, value: Int, fromUser: Boolean) { shown.text = describe(value) }
        override fun onStartTrackingTouch(bar: SeekBar?) = Unit
        override fun onStopTrackingTouch(bar: SeekBar?) = Unit
    })
}

/** The note guess view with its filters, tuning, staff options, MIDI and status, as on Windows. */
@SuppressLint("ViewConstructor")
class NotesPanel(context: Context, private val host: PanelHost, private val settings: SharedPreferences) : LinearLayout(context) {
    val view = NotesView(context, onLoop = { start, end -> host.setLoop(start, end) }, onSeek = { host.seekTo(it) })
    private val pianoButton = context.button("Piano") { setMode(NotesView.Mode.PIANO) }
    private val staffButton = context.button("Staff") { setMode(NotesView.Mode.STAFF) }
    private val staffOptions = context.button("Staff options ▾") { showStaffOptions() }
    private val status = context.label("", 12f).apply { setTextColor(Colors.TEXT_DIM); setPadding(dp(6), 0, dp(6), 0) }
    private val live = LiveMidi(context)
    private var raw: List<NoteEvent> = emptyList()
    private var shown: List<NoteEvent> = emptyList()
    private var progress = 0.0
    private var chosenKey: Int? = null
    private var manualReference: Double? = null

    private lateinit var midiButton: View

    init {
        orientation = VERTICAL
        setBackgroundColor(Colors.PANEL)
        midiButton = context.button("MIDI ▾") { showMidi(midiButton) }
        addView(context.headerRow(
            pianoButton, staffButton,
            context.button("Filters ▾") { showFilters() },
            context.button("Tuning ▾") { showTuning() },
            staffOptions,
            midiButton,
            status,
            context.button("▾ Hide") { host.hideTool() },
        ))
        addWeighted(view)
        view.onZoom = { pixels ->
            settings.edit().putBoolean("notes/auto_spacing", false).putInt("notes/spacing", pixels.roundToInt()).apply()
        }
        setMode(if (settings.getInt("notes/view_index", 0) == 1) NotesView.Mode.STAFF else NotesView.Mode.PIANO)
        applyOptions()
    }

    private fun setMode(mode: NotesView.Mode) {
        view.mode = mode
        pianoButton.setButtonOn(mode == NotesView.Mode.PIANO)
        staffButton.setButtonOn(mode == NotesView.Mode.STAFF)
        staffOptions.visibility = if (mode == NotesView.Mode.STAFF) VISIBLE else GONE
        settings.edit().putInt("notes/view_index", if (mode == NotesView.Mode.STAFF) 1 else 0).apply()
    }

    private fun filters() = NoteTools.Filters(
        on = settings.getBoolean("notes/filters_on", false),
        sensitivity = settings.getInt("notes/sensitivity", 50),
        lowest = settings.getInt("notes/lowest", NoteTools.LOW),
        highest = settings.getInt("notes/highest", NoteTools.HIGH),
        reduceOctaves = settings.getBoolean("notes/octaves", true),
        minLength = settings.getInt("notes/min_length", 0) / 1000.0,
    )

    /** (cents from A440, reliable?) for the current note data. */
    val tuning: Pair<Double, Boolean> get() = NoteTools.tuningReference(raw)

    private val reference get() = manualReference ?: tuning.first

    fun reset() {
        raw = emptyList()
        manualReference = null
        chosenKey = null
        progress = 0.0
        refresh()
    }

    fun setEvents(events: List<NoteEvent>, done: Double) {
        raw = events
        progress = done
        refresh()
    }

    fun refreshGrid() {
        view.setGrid(host.beats, host.bars, host.bpm)
        refresh()
    }

    fun refresh() {
        val ref = reference
        val transpose = host.pitchSemitones.roundToInt()
        var notes = NoteTools.filterNotes(raw, filters()).map { note ->
            // Snap to the nearest of the 12 pitches around the recording's own tuning.
            val truePitch = note.midi + (note.cents - ref) / 100.0
            val midi = truePitch.roundToInt()
            note.copy(midi = (midi + transpose).coerceIn(0, 127), cents = (truePitch - midi) * 100.0)
        }
        val beats = host.beats
        val bpm = host.bpm
        if (settings.getBoolean("notes/quantize", false) && beats != null && beats.size > 1 && bpm != null) {
            val step = 60.0 / bpm / settings.getInt("notes/subdivision", 4)
            val origin = beats[0]
            notes = notes.map { note ->
                val start = origin + ((note.start - origin) / step).roundToInt() * step
                val end = maxOf(start + step, origin + ((note.end - origin) / step).roundToInt() * step)
                note.copy(start = start, end = end)
            }
        }
        shown = notes
        view.transpose = 0
        view.key = chosenKey ?: NoteTools.guessKey(shown)
        applySpacing()
        status.text = if (progress < 1.0) "Finding notes… ${(progress * 100).toInt()}% of track" else ""
        view.setNotes(shown, null)
    }

    fun setPosition(seconds: Double) {
        view.setPosition(seconds)
        if (live.isOpen) {
            live.update(if (host.playing) shown.filter { it.start <= seconds && it.end > seconds }.map { it.midi }.toSet() else emptySet())
        }
    }

    fun close() = live.close()

    private fun applyOptions() {
        view.truePitchFrom = if (settings.getBoolean("notes/mark_true_pitch", false)) settings.getInt("notes/mark_threshold", 25).toDouble() else null
        view.markArrows = settings.getBoolean("notes/mark_arrows", true)
        view.markCents = settings.getBoolean("notes/mark_cents", false)
        view.markColor = settings.getBoolean("notes/mark_color", false)
        view.noTails = settings.getBoolean("notes/no_tails", false)
        view.extended = settings.getBoolean("notes/extended", false)
        applySpacing()
        view.invalidate()
    }

    /** Spreads notes so those not played together don't overlap, unless a spacing was chosen. */
    private fun applySpacing() {
        if (!settings.getBoolean("notes/auto_spacing", true)) {
            view.pixelsPerSecond = settings.getInt("notes/spacing", 220) * resources.displayMetrics.density / 2
            return
        }
        val starts = shown.map { it.start }.sorted()
        val gaps = starts.zipWithNext { a, b -> b - a }.filter { it > 0.04 }.sorted()
        val pixels = if (starts.size < 4 || gaps.isEmpty()) 220.0 else (26.0 / gaps[(gaps.size * 0.15).toInt()]).coerceIn(140.0, 900.0)
        view.pixelsPerSecond = (pixels * resources.displayMetrics.density / 2).toFloat()
    }

    private fun midiName(midi: Int) = "$midi (${NoteTools.midiName(midi)})"

    private fun showFilters() {
        val form = context.form()
        val on = context.check("Use filters", settings.getBoolean("notes/filters_on", false))
        val sensitivityLabel = TextView(context)
        val sensitivity = context.slider(100, settings.getInt("notes/sensitivity", 50), sensitivityLabel) { "Sensitivity $it (lower hides quiet and doubtful notes)" }
        val lowestLabel = TextView(context)
        val lowest = context.slider(NoteTools.HIGH - NoteTools.LOW, settings.getInt("notes/lowest", NoteTools.LOW) - NoteTools.LOW, lowestLabel) { "Lowest note: ${midiName(it + NoteTools.LOW)}" }
        val highestLabel = TextView(context)
        val highest = context.slider(NoteTools.HIGH - NoteTools.LOW, settings.getInt("notes/highest", NoteTools.HIGH) - NoteTools.LOW, highestLabel) { "Highest note (low pass): ${midiName(it + NoteTools.LOW)}" }
        val shortest = context.number(settings.getInt("notes/min_length", 0))
        val octaves = context.check("Hide octave doubling", settings.getBoolean("notes/octaves", true))
        form.addView(on)
        for (view in listOf(sensitivityLabel, sensitivity, lowestLabel, lowest, highestLabel, highest)) form.addView(view)
        form.addView(context.label("Ignore notes shorter than (ms)", 14f))
        form.addView(shortest)
        form.addView(octaves)
        form.addView(context.label("Percussion is always ignored.", 13f).apply { setTextColor(Colors.TEXT_DIM) })
        AlertDialog.Builder(context).setTitle("Filters").setView(ScrollView(context).apply { addView(form) })
            .setPositiveButton("Apply") { _, _ ->
                settings.edit()
                    .putBoolean("notes/filters_on", on.isChecked)
                    .putInt("notes/sensitivity", sensitivity.progress)
                    .putInt("notes/lowest", minOf(lowest.progress, highest.progress) + NoteTools.LOW)
                    .putInt("notes/highest", maxOf(lowest.progress, highest.progress) + NoteTools.LOW)
                    .putInt("notes/min_length", (shortest.text.toString().toIntOrNull() ?: 0).coerceIn(0, 1000))
                    .putBoolean("notes/octaves", octaves.isChecked)
                    .apply()
                refresh()
            }
            .setNegativeButton("Cancel", null).show()
    }

    private fun hertz(cents: Double) = 440.0 * 2.0.pow(cents / 1200.0)

    private fun showTuning() {
        val (auto, reliable) = tuning
        val ref = reference
        val form = context.form()
        form.addView(context.label(
            when {
                manualReference != null -> String.format(Locale.US, "Your setting: A = %.1f Hz", hertz(ref))
                reliable -> String.format(Locale.US, "This recording's A: %.1f Hz", hertz(auto))
                else -> String.format(Locale.US, "A is unclear, about %.1f Hz. Adjust it below if notes look off.", hertz(auto))
            },
            15f, bold = true,
        ))
        val hz = EditText(context).apply {
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
            setText(String.format(Locale.US, "%.1f", hertz(ref)))
        }
        form.addView(context.label("A = (Hz). Change it if notes look a semitone off.", 13f))
        form.addView(hz)
        val show = context.check("Show true pitch (mark notes far from the 12 pitches)", settings.getBoolean("notes/mark_true_pitch", false))
        val arrows = context.check("Arrows on the staff", settings.getBoolean("notes/mark_arrows", true))
        val centsBox = context.check("Cents numbers on the staff", settings.getBoolean("notes/mark_cents", false))
        val color = context.check("Color sharp and flat notes", settings.getBoolean("notes/mark_color", false))
        val threshold = context.number(settings.getInt("notes/mark_threshold", 25))
        for (view in listOf(show, arrows, centsBox, color)) form.addView(view)
        form.addView(context.label("Mark notes off by (cents)", 14f))
        form.addView(threshold)
        AlertDialog.Builder(context).setTitle("Tuning").setView(ScrollView(context).apply { addView(form) })
            .setPositiveButton("Apply") { _, _ ->
                hz.text.toString().toDoubleOrNull()?.takeIf { it in 380.0..500.0 }?.let { value ->
                    val chosen = 1200 * log2(value / 440.0)
                    if (abs(chosen - ref) > 0.5) manualReference = chosen
                }
                settings.edit()
                    .putBoolean("notes/mark_true_pitch", show.isChecked)
                    .putBoolean("notes/mark_arrows", arrows.isChecked)
                    .putBoolean("notes/mark_cents", centsBox.isChecked)
                    .putBoolean("notes/mark_color", color.isChecked)
                    .putInt("notes/mark_threshold", (threshold.text.toString().toIntOrNull() ?: 25).coerceIn(5, 50))
                    .apply()
                applyOptions()
                refresh()
            }
            .setNeutralButton("Work it out again") { _, _ ->
                manualReference = null
                refresh()
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    /** Once all notes are found: if the recording is clearly off A440, offer to retune playback. */
    fun offerRetune() {
        val (cents, reliable) = tuning
        if (!reliable || abs(cents) < 15) return
        val from = hertz(cents)
        val entry = EditText(context).apply {
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
            setText("440.0")
        }
        AlertDialog.Builder(context)
            .setTitle("Tuning")
            .setMessage(String.format(Locale.US, "Tuning is at %.1f Hz. Would you like me to retune to 440 Hz or another pitch?", from))
            .setView(entry)
            .setPositiveButton("Retune") { _, _ ->
                val target = entry.text.toString().toDoubleOrNull()?.takeIf { it in 380.0..500.0 } ?: return@setPositiveButton
                host.setPitchTotal(host.pitchSemitones + 12 * log2(target / from))
            }
            .setNegativeButton("No", null)
            .setNeutralButton("Ask me later", null)
            .show()
    }

    private fun showStaffOptions() {
        val form = context.form()
        val keys = listOf("Suggested key") + NoteTools.KEYS.map { it.first }
        var keyIndex = chosenKey?.let { key -> NoteTools.KEYS.indexOfFirst { it.second == key } + 1 } ?: 0
        val keyButton = context.button("Key signature: ${keys[keyIndex]}") {}
        keyButton.setOnClickListener {
            AlertDialog.Builder(context).setTitle("Key signature").setItems(keys.toTypedArray()) { _, which ->
                keyIndex = which
                keyButton.text = "Key signature: ${keys[which]}"
            }.show()
        }
        val noTails = context.check("No tails", settings.getBoolean("notes/no_tails", false))
        val extended = context.check("Extended notes (long shapes)", settings.getBoolean("notes/extended", false))
        val quantize = context.check("Quantize to the beat (run Beat first)", settings.getBoolean("notes/quantize", false))
        val subdivisions = listOf("Quarter notes" to 1, "8th notes" to 2, "16th notes" to 4)
        var subdivision = subdivisions.indexOfFirst { it.second == settings.getInt("notes/subdivision", 4) }.coerceAtLeast(0)
        val smallest = context.button("Smallest note: ${subdivisions[subdivision].first}") {}
        smallest.setOnClickListener {
            subdivision = (subdivision + 1) % subdivisions.size
            smallest.text = "Smallest note: ${subdivisions[subdivision].first}"
        }
        val auto = context.check("Automatic spacing", settings.getBoolean("notes/auto_spacing", true))
        val spacingLabel = TextView(context)
        val spacing = context.slider(840, settings.getInt("notes/spacing", 220) - 60, spacingLabel) { "Spacing ${it + 60}" }
        spacing.setOnTouchListener { _, _ -> auto.isChecked = false; false }
        for (view in listOf(keyButton, noTails, extended, quantize, smallest, auto, spacingLabel, spacing)) form.addView(view)
        AlertDialog.Builder(context).setTitle("Staff options").setView(ScrollView(context).apply { addView(form) })
            .setPositiveButton("Apply") { _, _ ->
                chosenKey = if (keyIndex == 0) null else NoteTools.KEYS[keyIndex - 1].second
                settings.edit()
                    .putBoolean("notes/no_tails", noTails.isChecked)
                    .putBoolean("notes/extended", extended.isChecked)
                    .putBoolean("notes/quantize", quantize.isChecked)
                    .putInt("notes/subdivision", subdivisions[subdivision].second)
                    .putBoolean("notes/auto_spacing", auto.isChecked)
                    .putInt("notes/spacing", spacing.progress + 60)
                    .apply()
                if (quantize.isChecked && host.bpm == null) host.toast("Quantizing needs a tempo: run Beat first.")
                applyOptions()
                refresh()
            }
            .setNegativeButton("Cancel", null).show()
    }

    private fun showMidi(anchor: View) {
        PopupMenu(context, anchor).apply {
            menu.add("Save whole track as MIDI…").setOnMenuItemClickListener { saveMidi(false); true }
            menu.add("Save selection as MIDI…").setOnMenuItemClickListener { saveMidi(true); true }
            val devices = live.devices()
            val output = menu.addSubMenu("Live MIDI output")
            output.add(if (live.isOpen) "Off" else "✓ Off").setOnMenuItemClickListener { live.close(); true }
            if (devices.isEmpty()) output.add("No MIDI devices connected").isEnabled = false
            for (device in devices) {
                val name = live.label(device)
                output.add(if (live.name == name) "✓ $name" else name).setOnMenuItemClickListener {
                    live.open(device) { error -> if (error != null) host.toast(error) else host.toast("Sending notes to $name.") }
                    true
                }
            }
            show()
        }
    }

    private fun saveMidi(selectionOnly: Boolean) {
        val loop = host.loop
        if (selectionOnly && loop == null) {
            host.toast("Drag across the waveform or staff to select a part first.")
            return
        }
        val notes = shown.filter { !selectionOnly || (it.start >= loop!!.first && it.start < loop.second) }
        if (notes.isEmpty()) {
            host.toast("No notes found there yet.")
            return
        }
        val events = notes.map { Midi.Note(it.start, it.end, it.midi, (40 + it.confidence * 87).toInt().coerceIn(1, 127)) }
        val base = host.songName.substringBeforeLast('.')
        host.saveFile("$base${if (selectionOnly) " selection" else ""} notes.mid", "audio/midi", Midi.write(events, host.bpm, perBar = host.perBar))
    }
}

/** Drum hits in lanes by instrument, scrolling with the music, over the beat grid. */
@SuppressLint("ViewConstructor")
class DrumsView(context: Context) : View(context) {
    var hits: List<Drums.Hit> = emptyList()
        set(value) { field = value; invalidate() }
    private var position = 0.0
    private var seconds = 6.0
    private var beats: List<Double> = emptyList()
    private var bars: Set<Int> = emptySet()
    private var loop: Pair<Double, Double>? = null
    private val density = resources.displayMetrics.density
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val text = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Colors.TEXT_DIM; textSize = 12 * density }

    fun setPosition(seconds: Double) {
        position = seconds
        invalidate()
    }

    fun setGrid(beats: List<Double>?, bars: Set<Int>, loop: Pair<Double, Double>?) {
        this.beats = beats ?: emptyList()
        this.bars = bars
        this.loop = loop
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        canvas.drawColor(Colors.PANEL)
        val lanes = Drums.LANE_ORDER
        val laneHeight = height / lanes.size.toFloat()
        val labelWidth = 64 * density
        val headX = labelWidth + (width - labelWidth) * 0.25f
        val perSecond = (width - labelWidth) / seconds
        fun x(time: Double) = headX + ((time - position) * perSecond).toFloat()
        for ((index, name) in lanes.withIndex()) {
            val y = index * laneHeight
            paint.color = if (index % 2 == 0) Color.parseColor("#22262D") else Colors.PANEL
            canvas.drawRect(0f, y, width.toFloat(), y + laneHeight, paint)
            canvas.drawText(Drums.INSTRUMENTS.getValue(name).label, 6 * density, y + laneHeight / 2 + 4 * density, text)
        }
        loop?.let { (start, end) ->
            paint.color = Colors.LOOP_FILL
            canvas.drawRect(maxOf(labelWidth, x(start)), 0f, maxOf(labelWidth, x(end)), height.toFloat(), paint)
        }
        for ((index, beat) in beats.withIndex()) {
            val bx = x(beat)
            if (bx < labelWidth || bx > width) continue
            paint.color = if (index in bars) Colors.BAR else Colors.BEAT
            paint.strokeWidth = if (index in bars) 2 * density else 1f
            canvas.drawLine(bx, 0f, bx, height.toFloat(), paint)
        }
        for (hit in hits) {
            val hx = x(hit.time)
            if (hx < labelWidth || hx > width) continue
            val lane = lanes.indexOf(hit.instrument)
            paint.color = Colors.WAVE
            paint.alpha = (90 + hit.strength * 165).toInt().coerceIn(0, 255)
            canvas.drawCircle(hx, lane * laneHeight + laneHeight / 2, minOf(laneHeight * 0.35f, 9 * density), paint)
            paint.alpha = 255
        }
        paint.color = Colors.HEAD
        paint.strokeWidth = 2 * density
        canvas.drawLine(headX, 0f, headX, height.toFloat(), paint)
    }

    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(event: MotionEvent) = true
}

/** Drum hits for the whole performance, found once and remembered, with export. */
@SuppressLint("ViewConstructor")
class DrumsPanel(context: Context, private val host: PanelHost) : LinearLayout(context) {
    val view = DrumsView(context)
    private val status = context.label("", 13f).apply { setTextColor(Colors.TEXT_DIM); setPadding(dp(6), 0, dp(6), 0); gravity = Gravity.CENTER_VERTICAL }
    private lateinit var exportButton: View

    init {
        orientation = VERTICAL
        exportButton = context.button("Export ▾") { showExport() }
        addView(context.headerRow(exportButton, status, context.button("▾ Hide") { host.hideTool() }))
        addWeighted(view)
    }

    fun setStatus(text: String) {
        status.text = text
    }

    fun setHits(hits: List<Drums.Hit>) {
        view.hits = hits
        status.text = "${hits.size} hits (guesses)"
    }

    fun setGrid() = view.setGrid(host.beats, host.bars, host.loop)

    private fun showExport() {
        PopupMenu(context, exportButton).apply {
            for ((kind, label) in listOf("mid" to "MIDI", "musicxml" to "MusicXML", "txt" to "text tab")) {
                menu.add("Whole performance as $label…").setOnMenuItemClickListener { export(kind, false); true }
                menu.add("Selected loop as $label…").setOnMenuItemClickListener { export(kind, true); true }
            }
            show()
        }
    }

    private fun export(kind: String, selectionOnly: Boolean) {
        val hits = view.hits
        if (hits.isEmpty()) {
            host.toast("No drums found yet.")
            return
        }
        val loop = host.loop
        if (selectionOnly && loop == null) {
            host.toast("Drag across the waveform to select a loop first.")
            return
        }
        val start = if (selectionOnly) loop!!.first else 0.0
        val end = if (selectionOnly) loop!!.second else null
        val base = "${host.songName.substringBeforeLast('.')} drums${if (selectionOnly) " selection" else ""}"
        when (kind) {
            "mid" -> host.saveFile("$base.mid", "audio/midi", Midi.write(Drums.toMidiNotes(hits, start, end), host.bpm, channel = 9, perBar = host.perBar))
            "musicxml" -> host.saveFile("$base.musicxml", "application/vnd.recordare.musicxml+xml",
                Drums.toMusicXml(hits, host.bpm, host.perBar, start, end, base).toByteArray())
            else -> host.saveFile("$base.txt", "text/plain", Drums.toTextGrid(hits, host.beats ?: emptyList(), host.perBar, start, end).toByteArray())
        }
    }
}
