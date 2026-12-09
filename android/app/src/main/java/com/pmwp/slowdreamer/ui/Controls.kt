package com.pmwp.slowdreamer.ui

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.media.midi.MidiDeviceInfo
import android.media.midi.MidiInputPort
import android.media.midi.MidiManager
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.widget.EditText
import androidx.appcompat.app.AlertDialog

/**
 * The bar under a zoomed waveform: its handle shows how much of the song is
 * visible; drag it to move through the song.
 */
@SuppressLint("ViewConstructor", "ClickableViewAccessibility")
class PanBar(context: Context, private val onMove: (Double) -> Unit) : View(context) {
    private var start = 0.0
    private var visible = 1.0
    private var grab = 0f
    private val track = Paint().apply { color = Colors.PANEL }
    private val handle = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Colors.BUTTON_ON }

    fun set(startFraction: Double, visibleFraction: Double) {
        start = startFraction
        visible = visibleFraction.coerceIn(0.0, 1.0)
        visibility = if (visible < 0.999) VISIBLE else GONE
        invalidate()
    }

    private fun handleLeft() = ((width * (1 - visible)) * start).toFloat()

    override fun onDraw(canvas: Canvas) {
        canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), track)
        val left = handleLeft()
        val radius = height / 2f
        canvas.drawRoundRect(left, 2f, left + maxOf((width * visible).toFloat(), height * 2f), height - 2f, radius, radius, handle)
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        parent?.requestDisallowInterceptTouchEvent(true)
        val room = width * (1 - visible)
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                val left = handleLeft()
                val right = left + (width * visible).toFloat()
                // Tapping beside the handle jumps it there.
                grab = if (event.x in left..right) event.x - left else (width * visible / 2).toFloat()
                if (room > 0) onMove(((event.x - grab) / room).coerceIn(0.0, 1.0))
            }
            MotionEvent.ACTION_MOVE -> if (room > 0) onMove(((event.x - grab) / room).coerceIn(0.0, 1.0))
        }
        return true
    }
}

/**
 * The larger control for 1-step changes, as on Windows: a big value, a long
 * slider whose handle resets it, buttons and a box to type in.
 */
fun Context.adjustDialog(
    title: String,
    value: Int,
    minimum: Int,
    maximum: Int,
    resetValue: Int,
    resetText: String,
    describe: (Int) -> String,
    onChange: (Int) -> Unit,
) {
    var current = value.coerceIn(minimum, maximum)
    val big = label(describe(current), 24f, bold = true).apply {
        gravity = Gravity.CENTER
        setPadding(0, dpx(8), 0, dpx(8))
    }
    lateinit var slider: ResetSlider
    val entry = EditText(this).apply {
        inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_SIGNED
        setText(current.toString())
        gravity = Gravity.CENTER
        setTextColor(Colors.TEXT)
        minWidth = dpx(90)
    }
    fun set(newValue: Int, fromEntry: Boolean = false) {
        current = newValue.coerceIn(minimum, maximum)
        big.text = describe(current)
        slider.progress = current - minimum
        if (!fromEntry) entry.setText(current.toString())
        onChange(current)
    }
    slider = ResetSlider(this, maximum - minimum, current - minimum, onReset = { set(resetValue) }, onMove = { set(minimum + it) })
    val form = column().apply {
        setPadding(dpx(16), dpx(8), dpx(16), 0)
        addView(big)
        addView(slider)
        addView(row(
            button("−") { set(current - 1) },
            entry,
            button("+") { set(current + 1) },
            button(resetText) { set(resetValue) },
        ).apply { gravity = Gravity.CENTER })
    }
    entry.setOnEditorActionListener { _, _, _ ->
        entry.text.toString().toIntOrNull()?.let { set(it, fromEntry = true) }
        false
    }
    AlertDialog.Builder(this).setTitle(title).setView(form)
        .setPositiveButton("Done") { _, _ -> entry.text.toString().toIntOrNull()?.takeIf { it != current }?.let { set(it, true) } }
        .show()
}

/** Sends the notes sounding at the playhead to a MIDI keyboard or app connected to the phone. */
class LiveMidi(private val context: Context) {
    private val manager = context.getSystemService(MidiManager::class.java)
    private var port: MidiInputPort? = null
    private var device: android.media.midi.MidiDevice? = null
    private var sounding = emptySet<Int>()
    var name: String? = null
        private set

    /** Devices that can receive notes: those with an input port. */
    @Suppress("DEPRECATION")
    fun devices(): List<MidiDeviceInfo> = manager?.devices?.filter { it.inputPortCount > 0 } ?: emptyList()

    fun label(info: MidiDeviceInfo) =
        info.properties.getString(MidiDeviceInfo.PROPERTY_NAME) ?: info.properties.getString(MidiDeviceInfo.PROPERTY_PRODUCT) ?: "MIDI device"

    fun open(info: MidiDeviceInfo, done: (String?) -> Unit) {
        close()
        val midi = manager ?: return done("This phone has no MIDI support.")
        midi.openDevice(info, { opened ->
            if (opened == null) {
                done("Could not open ${label(info)}.")
                return@openDevice
            }
            device = opened
            port = opened.openInputPort(0)
            name = label(info)
            done(if (port == null) "Could not open ${label(info)}." else null)
        }, Handler(Looper.getMainLooper()))
    }

    /** Makes exactly the notes in [wanted] sound. */
    fun update(wanted: Set<Int>) {
        val out = port ?: return
        try {
            for (note in sounding - wanted) out.send(byteArrayOf(0x80.toByte(), note.toByte(), 0), 0, 3)
            for (note in wanted - sounding) out.send(byteArrayOf(0x90.toByte(), note.toByte(), 90), 0, 3)
            sounding = wanted
        } catch (_: java.io.IOException) {
            close()
        }
    }

    val isOpen get() = port != null

    fun close() {
        if (port != null) update(emptySet())
        runCatching { port?.close() }
        runCatching { device?.close() }
        port = null
        device = null
        name = null
        sounding = emptySet()
    }
}
