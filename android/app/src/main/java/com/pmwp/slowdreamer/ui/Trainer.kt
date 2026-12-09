package com.pmwp.slowdreamer.ui

import android.app.Activity
import android.app.AlertDialog
import android.app.Dialog
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.CheckBox
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import com.pmwp.slowdreamer.core.TrainerPlan
import java.util.Locale
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.roundToInt

/** What the Trainer needs from the main screen. */
interface TrainerHost {
    val position: Double
    val isPlaying: Boolean
    /** The selection, or null for none. */
    val selection: Pair<Double, Double>?
    /** The whole (trimmed) tune. */
    val tuneSpan: Pair<Double, Double>
    val tempo: Double?
    val pitchTotal: Double
    fun trainerSpeed(fraction: Double)
    fun trainerPitch(semitones: Double)
    fun trainerPlayFrom(seconds: Double)
    fun trainerPause()
    fun trainerResume()
    fun trainerSeek(seconds: Double)
    fun trainerStatus(text: String)
}

private val GREEN = Color.parseColor("#A6E3A1")
private val BLOCK = Color.parseColor("#F9E2AF")
private val CURVE_LINE = Color.parseColor("#89B4FA")
private val GRAPH_BACK = Color.parseColor("#1E1E2E")
private val AXIS = Color.parseColor("#45475A")
private val AXIS_TEXT = Color.parseColor("#A6ADC8")
private val ON_GREEN = Color.parseColor("#2E7D32")

/** A plan drawn as blocks; a tap picks the nearest block. */
abstract class PlanView(context: Context) : View(context) {
    var now: Int? = null
        set(value) { field = value; invalidate() }
    var onPicked: (Int) -> Unit = {}
    protected val centres = mutableListOf<Pair<Float, Float>>()
    protected val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    protected val text = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = AXIS_TEXT; textSize = dp(11).toFloat() }

    init { minimumHeight = dp(190) }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        setMeasuredDimension(MeasureSpec.getSize(widthMeasureSpec), dp(190))
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (event.actionMasked == MotionEvent.ACTION_UP && centres.isNotEmpty()) {
            val best = centres.indices.minByOrNull { val (x, y) = centres[it]; (x - event.x) * (x - event.x) + 0.25f * (y - event.y) * (y - event.y) }
            if (best != null) onPicked(best)
        }
        return true
    }

    protected fun labelAbove(canvas: Canvas, centreX: Float, top: Float, label: String) {
        val bold = Paint(text).apply { color = GREEN; isFakeBoldText = true; textSize = dp(13).toFloat() }
        val width = bold.measureText(label)
        val x = (centreX - width / 2).coerceIn(0f, this.width - width)
        canvas.drawText(label, x, top - dp(5), bold)
    }

    protected fun frame(canvas: Canvas): FloatArray {
        canvas.drawColor(GRAPH_BACK)
        val left = dp(40).toFloat(); val right = width - dp(10).toFloat()
        val top = dp(30).toFloat(); val bottom = height - dp(22).toFloat()
        paint.color = AXIS; paint.strokeWidth = 1f; paint.style = Paint.Style.STROKE
        canvas.drawLine(left, bottom, right, bottom, paint)
        canvas.drawLine(left, top, left, bottom, paint)
        return floatArrayOf(left, right, top, bottom)
    }
}

/** Tempo up the side, minutes across, the curve, a block per repeat; the one playing green with its tempo above. */
class RhythmGraph(context: Context) : PlanView(context) {
    var repeats: List<TrainerPlan.Repeat> = emptyList()
    var curve: List<Pair<Double, Double>> = emptyList()
    var unit = "BPM"

    fun show(repeats: List<TrainerPlan.Repeat>, curve: List<Pair<Double, Double>>, unit: String) {
        this.repeats = repeats; this.curve = curve; this.unit = unit
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        centres.clear()
        val (left, right, top, bottom) = frame(canvas)
        if (curve.isEmpty() && repeats.isEmpty()) return
        val values = curve.map { it.second } + repeats.map { it.value }
        var low = values.min(); var high = values.max()
        if (high - low < 1) { low -= 1; high += 1 }
        val pad = 0.08 * (high - low); low -= pad; high += pad
        val end = max(0.1, (curve.map { it.first } + repeats.map { it.to }).maxOrNull() ?: 0.1)
        fun x(t: Double) = (left + (right - left) * t / end).toFloat()
        fun y(v: Double) = (bottom - (bottom - top) * (v - low) / (high - low)).toFloat()
        for (k in 0..4) {
            val value = low + (high - low) * k / 4
            val label = value.roundToInt().toString()
            canvas.drawText(label, left - dp(4) - text.measureText(label), y(value) + dp(4), text)
        }
        val step = max(1, ceil(end / 5).toInt())
        for (minute in 0..end.toInt() step step) canvas.drawText("${minute}m", x(minute.toDouble()) - dp(6), bottom + dp(15), text)
        canvas.drawText(unit, left + dp(6), dp(14).toFloat(), text)
        if (curve.isNotEmpty()) {
            paint.color = CURVE_LINE; paint.strokeWidth = dp(2).toFloat(); paint.style = Paint.Style.STROKE
            val path = Path()
            curve.forEachIndexed { i, (t, v) -> if (i == 0) path.moveTo(x(t), y(v)) else path.lineTo(x(t), y(v)) }
            canvas.drawPath(path, paint)
        }
        paint.style = Paint.Style.FILL
        var current: Pair<Float, Float>? = null
        var currentValue = 0.0
        repeats.forEachIndexed { index, r ->
            val l = x(r.from); val w = max(2f, x(r.to) - l - 1); val cy = y(r.value)
            centres.add(l + w / 2 to cy)
            paint.color = if (index == now) GREEN else BLOCK
            canvas.drawRect(l, cy - dp(2), l + w, cy + dp(2), paint)
            if (index == now) { current = (l + w / 2) to (cy - dp(2)); currentValue = r.value }
        }
        current?.let { labelAbove(canvas, it.first, it.second, "${currentValue.roundToInt()} $unit") }
    }
}

/** The keys to come: a block for each time through, up or down from the recording's key; the one playing green. */
class KeyGraph(context: Context) : PlanView(context) {
    var shifts: List<Int> = emptyList()

    fun show(shifts: List<Int>) {
        this.shifts = shifts
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        centres.clear()
        val (left, right, top, bottom) = frame(canvas)
        if (shifts.isEmpty()) return
        fun y(shift: Int) = bottom - (bottom - top) * (shift + 6.5f) / 12f
        canvas.drawLine(left, y(0), right, y(0), paint)
        for (shift in listOf(-6, -3, 0, 3, 5)) {
            val label = if (shift > 0) "+$shift" else "$shift"
            canvas.drawText(label, left - dp(4) - text.measureText(label), y(shift) + dp(4), text)
        }
        canvas.drawText("Semitones from the recording", left + dp(6), dp(14).toFloat(), text)
        val width = (right - left) / shifts.size
        paint.style = Paint.Style.FILL
        val names = Paint(text).apply { color = Color.parseColor("#CDD6F4") }
        var current: Pair<Float, Float>? = null
        shifts.forEachIndexed { index, shift ->
            val l = left + index * width + 1; val cy = y(shift)
            centres.add(l + width / 2 to cy)
            paint.color = if (index == now) GREEN else BLOCK
            canvas.drawRect(l, cy - dp(4), l + max(2f, width - 2), cy + dp(4), paint)
            val first = index == 0 || shifts[index - 1] != shift
            if (first && index != now && width * shifts.count { it == shift } >= dp(16)) {
                canvas.drawText(TrainerPlan.KEY_NAMES[Math.floorMod(shift, 12)], l, cy + dp(16), names)
            }
            if (index == now) current = (l + width / 2) to (cy - dp(4))
        }
        current?.let { labelAbove(canvas, it.first, it.second, TrainerPlan.keyName(shifts[now!!])) }
    }
}

/**
 * The Trainer (owner, 21 Nov 2026, as on Windows): Transpose and Rhythm, each with its own On button; both can run.
 * Hold / Continuous, Pause (again to carry on), Play (Restart once playing), Stop (stops the track). While it runs it
 * drives the playing; closing it hands back to the usual controls. On a phone the two sit one above the other in a
 * panel over the bottom of the screen, so a selection can still be made on the waveform above.
 */
class Trainer(private val activity: Activity, private val host: TrainerHost) {
    private val ui = Handler(Looper.getMainLooper())
    private val dialog = Dialog(activity)
    var running = false
        private set
    private var armed = false
    private var paused = false
    private var askedBoth = false
    private var basePitch: Double? = null
    private var last: Double? = null
    private val summary = activity.label("", 13f).apply { setTextColor(Colors.TEXT_DIM) }

    private abstract inner class Section(val title: String, holdText: String) {
        val box = activity.column().apply {
            background = GradientDrawable().apply { cornerRadius = dp(10).toFloat(); setColor(Colors.PANEL) }
            setPadding(dp(12), dp(8), dp(12), dp(10))
        }
        val power = activity.button("Off") { setOn(!on) }
        var on = false
            private set
        var held = false
        var index = 0
        var done = false
        val hold: Button = activity.button(holdText) { held = !held; hold.setButtonOn(held) }
        val pause: Button = activity.button("Pause") { this@Trainer.pause() }
        val play: Button = activity.button("Play") { this@Trainer.play(this) }
        val stop: Button = activity.button("Stop") { this@Trainer.stop() }
        abstract val graph: PlanView

        fun header() {
            box.addView(activity.row(activity.label(title, 17f, bold = true)).apply {
                addView(View(activity), LinearLayout.LayoutParams(0, 1, 1f))
                addView(power, LinearLayout.LayoutParams(activity.dpx(72), activity.dpx(40)))
            })
        }

        fun buttons() {
            box.addView(activity.row().apply {
                for (b in listOf(hold, pause, play, stop)) addWeighted(b.apply { (this as TextView).textSize = 13f })
            })
        }

        fun setOn(value: Boolean) {
            on = value
            power.text = if (value) "On" else "Off"
            power.background = GradientDrawable().apply { cornerRadius = power.dp(8).toFloat(); setColor(if (value) ON_GREEN else Colors.BUTTON) }
            if (!value && running) finish()
            sectionsChanged()
        }

        fun finish() {
            done = true
            graph.now = null
        }

        abstract fun needsLoop(): Boolean
        abstract fun changed()
        abstract fun begin(from: Int?)
        abstract fun jump(index: Int)
        abstract fun repeatDone()
        open fun tick(minutes: Double) = Unit
    }

    private inner class Rhythm : Section("Rhythm", "Hold") {
        val bpm = host.tempo
        val unit = if (bpm != null) "BPM" else "%"
        val reference = bpm ?: 100.0
        var mode = TrainerPlan.CURVE  // the default (owner, 21 Nov)
        var start = (reference * 0.6).roundToInt()
        var target = reference.roundToInt()
        var repeats = 3
        var step = max(1, (reference * 0.05).roundToInt())
        var minutes = TrainerPlan.DEFAULT_MINUTES
        var shape = 1
        override val graph = RhythmGraph(activity)
        val explain = activity.label("", 13f).apply { setTextColor(Colors.TEXT_DIM) }
        val note = activity.label("", 13f).apply { setTextColor(Colors.TEXT_DIM) }
        private val modeButtons = mutableMapOf<String, Button>()
        private val rows = mutableMapOf<String, View>()
        var plan: List<TrainerPlan.Repeat> = emptyList()
        var elapsed = 0.0

        init {
            header()
            box.addView(activity.row().apply {
                for ((key, label) in listOf(TrainerPlan.STEPPED to "Stepped", TrainerPlan.CURVE to "Curve", TrainerPlan.STEADY to "Steady rise")) {
                    val b = activity.button(label) { mode = key; changed() }
                    modeButtons[key] = b
                    addWeighted(b)
                }
            })
            box.addView(explain)
            rows["start"] = number("Start ($unit)", { start }, { start = it.coerceIn(1, 999) })
            rows["target"] = number("Target ($unit)", { target }, { target = it.coerceIn(1, 999) })
            rows["repeats"] = number("Times at each speed", { repeats }, { repeats = it.coerceIn(1, 50) })
            rows["step"] = number("Then faster by ($unit)", { step }, { step = it.coerceIn(1, 999) })
            rows["minutes"] = number("Practise for (minutes)", { minutes.roundToInt() }, { minutes = it.coerceIn(1, 120).toDouble() })
            val shapes = Spinner(activity).apply {
                adapter = ArrayAdapter(activity, android.R.layout.simple_spinner_dropdown_item, TrainerPlan.CURVES.map { it.first })
                setSelection(shape)
                onItemSelectedListener = selected { shape = it; changed() }
            }
            rows["shape"] = activity.row(activity.label("Shape", 14f).apply { minWidth = activity.dpx(150) }).apply { addWeighted(shapes) }
            for (key in listOf("start", "target", "repeats", "step", "minutes", "shape")) box.addView(rows[key])
            box.addView(graph)
            box.addView(note)
            buttons()
            graph.onPicked = { jump(it) }
        }

        private fun number(title: String, get: () -> Int, set: (Int) -> Unit): View {
            val value = activity.label(get().toString(), 15f).apply { gravity = Gravity.CENTER; minWidth = activity.dpx(52) }
            fun change(by: Int) { set(get() + by); value.text = get().toString(); changed() }
            return activity.row(activity.label(title, 14f)).apply {
                addView(View(activity), LinearLayout.LayoutParams(0, 1, 1f))
                addView(activity.button("−") { change(-1) }, LinearLayout.LayoutParams(activity.dpx(48), activity.dpx(44)))
                addView(value)
                addView(activity.button("+") { change(1) }, LinearLayout.LayoutParams(activity.dpx(48), activity.dpx(44)))
            }
        }

        fun settings() = TrainerPlan.Settings(mode, start.toDouble(), target.toDouble(), reference, repeats, step.toDouble(), minutes,
            TrainerPlan.CURVES[shape].second)

        override fun needsLoop() = mode != TrainerPlan.STEADY

        override fun changed() {
            if (running && on) stopTraining()  // a new plan starts from the beginning
            for ((key, b) in modeButtons) b.setButtonOn(key == mode)
            rows["repeats"]?.visibility = if (mode == TrainerPlan.STEPPED) View.VISIBLE else View.GONE
            rows["step"]?.visibility = if (mode == TrainerPlan.STEPPED) View.VISIBLE else View.GONE
            rows["minutes"]?.visibility = if (mode != TrainerPlan.STEPPED) View.VISIBLE else View.GONE
            rows["shape"]?.visibility = if (mode == TrainerPlan.CURVE) View.VISIBLE else View.GONE
            explain.text = when (mode) {
                TrainerPlan.STEPPED -> "Plays the loop a few times at each speed, then a little faster, up to the target."
                TrainerPlan.CURVE -> "Rises on a curve over the time you choose: big jumps at first, smaller near the target."
                else -> "The speed creeps up continuously over the time you choose."
            }
            val length = loopSeconds()
            val (repeatsPlan, curve) = TrainerPlan.plan(settings(), if (length > 0) length else 10.0)
            graph.show(repeatsPlan, curve, unit)
            val total = repeatsPlan.lastOrNull()?.to ?: 0.0
            note.text = (if (length > 0) "" else "Make a loop first (drag on the waveform). ") +
                String.format(Locale.US, "%d repeats, about %.1f minutes.", repeatsPlan.size, total)
        }

        override fun begin(from: Int?) {
            plan = TrainerPlan.plan(settings(), loopSeconds().takeIf { it > 0 } ?: 10.0).first
            if (plan.isEmpty()) { done = true; return }
            done = false
            index = minOf(from ?: 0, plan.size - 1)
            elapsed = plan[index].from
            apply()
        }

        private fun steadyValue(): Double {
            val fraction = minOf(1.0, elapsed / max(0.1, minutes))
            return start + (target - start) * fraction
        }

        private fun apply() {
            val value = if (mode != TrainerPlan.STEADY) plan[index].value else steadyValue()
            host.trainerSpeed(value / reference)
            host.trainerStatus("Trainer: ${value.roundToInt()} $unit")
            graph.now = index
        }

        override fun jump(index: Int) {
            if (graph.repeats.isEmpty()) return
            val i = index.coerceIn(0, graph.repeats.size - 1)
            this.index = i
            if (running && on && !done) {
                elapsed = plan.getOrNull(i)?.from ?: 0.0
                apply()
            } else {
                graph.now = i
                host.trainerStatus("Trainer: Play starts at ${graph.repeats[i].value.roundToInt()} $unit")
            }
        }

        override fun repeatDone() {
            if (done || held || mode == TrainerPlan.STEADY) return
            index += 1
            if (index >= plan.size) {
                host.trainerStatus("Trainer done: ${plan.last().value.roundToInt()} $unit")
                finish()
                return
            }
            apply()
        }

        override fun tick(minutes: Double) {
            if (done || held || mode != TrainerPlan.STEADY) return
            elapsed += minutes
            host.trainerSpeed(steadyValue() / reference)
            index = TrainerPlan.indexAt(plan, elapsed)
            graph.now = index
            if (elapsed >= this.minutes) {
                host.trainerStatus("Trainer: reached $target $unit")
                finish()
            }
        }
    }

    private inner class Transpose : Section("Transpose", "Continuous") {
        var interval = 0
        var each = 1
        override val graph = KeyGraph(activity)
        val again = CheckBox(activity).apply { text = "Keep going round"; setTextColor(Colors.TEXT); setOnCheckedChangeListener { _, _ -> changed() } }
        val note = activity.label("", 13f).apply { setTextColor(Colors.TEXT_DIM) }
        var plan: List<Int> = emptyList()
        private val eachValue = activity.label("1", 15f).apply { gravity = Gravity.CENTER; minWidth = activity.dpx(52) }

        init {
            header()
            box.addView(activity.label("Plays the selection (or the whole tune, with nothing selected) in one key after another.", 13f)
                .apply { setTextColor(Colors.TEXT_DIM) })
            val intervals = Spinner(activity).apply {
                adapter = ArrayAdapter(activity, android.R.layout.simple_spinner_dropdown_item, TrainerPlan.INTERVALS.map { it.first })
                onItemSelectedListener = selected { interval = it; changed() }
            }
            box.addView(activity.row(activity.label("Go round in", 14f).apply { minWidth = activity.dpx(110) }).apply { addWeighted(intervals) })
            fun change(by: Int) { each = (each + by).coerceIn(1, 50); eachValue.text = each.toString(); changed() }
            box.addView(activity.row(activity.label("Times through in each key", 14f)).apply {
                addView(View(activity), LinearLayout.LayoutParams(0, 1, 1f))
                addView(activity.button("−") { change(-1) }, LinearLayout.LayoutParams(activity.dpx(48), activity.dpx(44)))
                addView(eachValue)
                addView(activity.button("+") { change(1) }, LinearLayout.LayoutParams(activity.dpx(48), activity.dpx(44)))
            })
            box.addView(again)
            box.addView(graph)
            box.addView(note)
            buttons()
            graph.onPicked = { jump(it) }
        }

        val step get() = TrainerPlan.INTERVALS[interval].second

        override fun needsLoop() = false

        override fun changed() {
            if (running && on) stopTraining()
            graph.show(TrainerPlan.keyPlan(step, each))
            val keys = TrainerPlan.keyCycle(step).size
            note.text = "$keys keys" + if (again.isChecked) ", round and round." else ", then back to the recording's own key."
        }

        override fun begin(from: Int?) {
            plan = TrainerPlan.keyPlan(step, each)
            done = false
            index = minOf(from ?: 0, plan.size - 1)
            apply()
        }

        private fun apply() {
            setShift(plan[index])
            host.trainerStatus("Transpose: ${TrainerPlan.keyName(plan[index])}")
            graph.now = index
        }

        override fun jump(index: Int) {
            if (graph.shifts.isEmpty()) return
            this.index = index.coerceIn(0, graph.shifts.size - 1)
            if (running && on && !done) apply() else {
                graph.now = this.index
                host.trainerStatus("Transpose: Play starts in ${TrainerPlan.keyName(graph.shifts[this.index])}")
            }
        }

        override fun repeatDone() {
            if (done || held) return
            index += 1
            if (index >= plan.size) {
                if (again.isChecked) index = 0 else {
                    setShift(0)
                    host.trainerStatus("Transpose done: back in the recording's key")
                    finish()
                    return
                }
            }
            apply()
        }
    }

    private val transpose = Transpose()
    private val rhythm = Rhythm()

    private val ticker = object : Runnable {
        override fun run() {
            tick()
            if (running) ui.postDelayed(this, 50)
        }
    }

    init {
        rhythm.setOn(true)
        rhythm.changed()
        transpose.changed()
        val content = activity.column().apply {
            setPadding(dp(10), dp(8), dp(10), dp(8))
            addView(transpose.box)
            addView(View(activity), LinearLayout.LayoutParams(1, dp(10)))
            addView(rhythm.box)
            addView(summary)
            addView(activity.row().apply {
                addView(View(activity), LinearLayout.LayoutParams(0, 1, 1f))
                addView(activity.button("Close") { dialog.dismiss() })
            })
        }
        dialog.setContentView(ScrollView(activity).apply { setBackgroundColor(Colors.BACKGROUND); addView(content) })
        dialog.setOnDismissListener { stopTraining() }  // the usual controls take over
        dialog.window?.apply {
            setBackgroundDrawable(ColorDrawable(Colors.BACKGROUND))
            setGravity(Gravity.BOTTOM)
            setLayout(ViewGroup.LayoutParams.MATCH_PARENT, (activity.resources.displayMetrics.heightPixels * 0.58).toInt())
            clearFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND)
            // Touches above the panel reach the waveform, so a selection can be made while it's open.
            addFlags(WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL)
        }
        buttons()
    }

    fun show() = dialog.show()

    fun close() = dialog.dismiss()

    val showing get() = dialog.isShowing

    private fun sections() = listOf(transpose, rhythm).filter { it.on }

    private fun sectionsChanged() {
        if (running && sections().none { !it.done }) stopTraining()
        buttons()
    }

    private fun setShift(shift: Int) {
        if (basePitch == null) basePitch = host.pitchTotal
        host.trainerPitch(basePitch!! + shift)
    }

    /** What is played round: the selection, or the whole tune; and whether it's the whole tune. */
    private fun span(): Triple<Double, Double, Boolean> {
        host.selection?.let { return Triple(it.first, it.second, false) }
        val (start, end) = host.tuneSpan
        return Triple(start, end, true)
    }

    private fun loopSeconds() = host.selection?.let { it.second - it.first } ?: 0.0

    private fun buttons() {
        for (s in listOf(transpose, rhythm)) {
            s.play.text = if (running) "Restart" else "Play"
            s.pause.text = if (paused) "Resume" else "Pause"
            s.pause.isEnabled = running
            s.stop.isEnabled = running || armed
            s.pause.alpha = if (running) 1f else 0.4f
            s.stop.alpha = if (running || armed) 1f else 0.4f
        }
        val names = sections().map { it.title }
        summary.text = when {
            armed -> "Waiting for a selection: drag over the part to practise on the waveform, and the training starts from its beginning."
            names.isNotEmpty() -> "On: " + names.joinToString(" and ")
            else -> "Turn a trainer on to start."
        }
    }

    /** The main Play button starts the training when a trainer is on and has what it needs. */
    fun canStart(): Boolean {
        val on = sections()
        return showing && on.isNotEmpty() && !running && (loopSeconds() > 0 || on.none { it.needsLoop() })
    }

    fun play() = play(null)

    private fun play(section: Section?) {
        if (section != null && !section.on) section.setOn(true)
        val other = when (section) { null -> null; transpose -> rhythm; else -> transpose }
        if (other != null && other.on && !askedBoth) {
            askedBoth = true
            AlertDialog.Builder(activity).setTitle("Trainer").setMessage("Do you want both trainers on?")
                .setPositiveButton("Yes") { _, _ -> go() }
                .setNegativeButton("No") { _, _ -> other.setOn(false); go() }
                .show()
            return
        }
        go()
    }

    private fun go() {
        val on = sections()
        if (on.isEmpty()) return
        if (on.any { it.needsLoop() } && loopSeconds() <= 0) {
            armed = true  // Rhythm needs a selection: start the moment one is made
            host.trainerStatus("Trainer: make a selection, and the training starts from its beginning.")
            buttons()
            return
        }
        begin(restart = running)
    }

    private fun begin(restart: Boolean) {
        val on = sections()
        if (on.isEmpty()) return
        armed = false
        if (!restart) basePitch = host.pitchTotal
        for (s in on) s.begin(if (restart) null else s.index)  // a tap on the graph chose where to start
        running = true
        paused = false
        val (start, _, _) = span()
        last = start
        host.trainerPlayFrom(start)
        ui.removeCallbacks(ticker)
        ui.postDelayed(ticker, 50)
        buttons()
    }

    private fun pause() {
        if (!running) return
        if (host.isPlaying) {
            host.trainerPause()
            paused = true
        } else {
            paused = false
            host.trainerResume()
        }
        buttons()
    }

    private fun stop() {
        host.trainerPause()
        host.trainerSeek(span().first)
        stopTraining()
    }

    /** End the training (the track carries on as it is); the key goes back to the recording's. */
    fun stopTraining() {
        ui.removeCallbacks(ticker)
        val was = running
        running = false
        armed = false
        paused = false
        for (s in listOf(transpose, rhythm)) {
            s.index = 0
            s.done = false
            s.graph.now = null
        }
        if (was) basePitch?.let { host.trainerPitch(it) }
        basePitch = null
        buttons()
    }

    /** The selection was made or changed: redraw the plan for it, and start if waiting for one. */
    fun loopChanged() {
        if (running) return
        if (armed && loopSeconds() > 0) begin(false) else if (!armed) rhythm.changed()
    }

    private fun tick() {
        if (!running) return
        val now = host.position
        val (start, end, whole) = span()
        var wrapped = !whole && last != null && last!! - now > 0.5 * (end - start)
        if (whole && !host.isPlaying && !paused && now >= end - 0.3) {
            wrapped = true  // the tune ran to its end: once more from the top (in the next key)
            host.trainerPlayFrom(start)
        }
        last = host.position
        if (host.isPlaying) for (s in sections()) s.tick(0.05 / 60.0)
        if (wrapped) for (s in sections()) s.repeatDone()
        if (sections().none { !it.done }) stopTraining()
    }
}

private fun selected(action: (Int) -> Unit) = object : AdapterView.OnItemSelectedListener {
    private var first = true
    override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
        (view as? TextView)?.setTextColor(Colors.TEXT)
        if (first) { first = false; return }  // Android reports the starting choice too
        action(position)
    }
    override fun onNothingSelected(parent: AdapterView<*>?) = Unit
}
