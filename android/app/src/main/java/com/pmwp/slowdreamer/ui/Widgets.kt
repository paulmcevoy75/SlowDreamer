package com.pmwp.slowdreamer.ui

import android.annotation.SuppressLint
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.SeekBar
import android.widget.TextView
import kotlin.math.abs

object Colors {
    val BACKGROUND = Color.parseColor("#14161A")
    val PANEL = Color.parseColor("#1E2127")
    val BUTTON = Color.parseColor("#2C3038")
    val BUTTON_ON = Color.parseColor("#3D6FB4")
    val TEXT = Color.parseColor("#ECEEF2")
    val TEXT_DIM = Color.parseColor("#A0A6B2")
    val WAVE = Color.parseColor("#6FA8DC")
    val LOOP = Color.parseColor("#FFCC00")
    val LOOP_FILL = Color.parseColor("#33FFCC00")
    val HEAD = Color.parseColor("#FF5A5A")
    val TRIM = Color.parseColor("#4CD08A")
    val TRIM_SHADE = Color.parseColor("#B0000000")
    val BEAT = Color.parseColor("#40FFFFFF")
    val BAR = Color.parseColor("#90FFFFFF")
}

fun View.dp(value: Int) = (value * resources.displayMetrics.density).toInt()

fun Context.dpx(value: Int) = (value * resources.displayMetrics.density).toInt()

fun Context.label(text: String = "", size: Float = 14f, bold: Boolean = false) = TextView(this).apply {
    this.text = text
    textSize = size
    setTextColor(Colors.TEXT)
    if (bold) setTypeface(typeface, Typeface.BOLD)
    gravity = Gravity.CENTER_VERTICAL
}

/** A flat button at least 48 dp tall, the size fingers need. */
fun Context.button(text: String, action: () -> Unit) = Button(this).apply {
    this.text = text
    isAllCaps = false
    textSize = 14f
    setTextColor(Colors.TEXT)
    minHeight = dpx(48)
    minimumHeight = dpx(48)
    minWidth = dpx(48)
    minimumWidth = dpx(48)
    setPadding(dpx(10), 0, dpx(10), 0)
    stateListAnimator = null
    setButtonOn(false)
    setOnClickListener { action() }
}

fun Button.setButtonOn(on: Boolean) {
    background = GradientDrawable().apply {
        cornerRadius = dp(8).toFloat()
        setColor(if (on) Colors.BUTTON_ON else Colors.BUTTON)
    }
}

fun Context.row(vararg children: View) = LinearLayout(this).apply {
    orientation = LinearLayout.HORIZONTAL
    gravity = Gravity.CENTER_VERTICAL
    children.forEach { addView(it) }
}

fun Context.column() = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }

fun LinearLayout.addWeighted(child: View, weight: Float = 1f) {
    val horizontal = orientation == LinearLayout.HORIZONTAL
    addView(
        child,
        LinearLayout.LayoutParams(
            if (horizontal) 0 else ViewGroup.LayoutParams.MATCH_PARENT,
            if (horizontal) ViewGroup.LayoutParams.WRAP_CONTENT else 0,
            weight,
        ),
    )
}

fun View.withMargin(left: Int = 0, top: Int = 0, right: Int = 0, bottom: Int = 0): View {
    layoutParams = LinearLayout.LayoutParams(
        ViewGroup.LayoutParams.WRAP_CONTENT,
        ViewGroup.LayoutParams.WRAP_CONTENT,
    ).apply { setMargins(dp(left), dp(top), dp(right), dp(bottom)) }
    return this
}

/**
 * A slider whose handle resets it when tapped (speed to 100%, cents to 0), and
 * which only reports moves made by the finger.
 */
@SuppressLint("ClickableViewAccessibility")
class ResetSlider(
    context: Context,
    steps: Int,
    start: Int,
    private val onReset: () -> Unit,
    private val onMove: (Int) -> Unit,
) : SeekBar(context) {
    private var downX = 0f
    private var nearHandle = false
    private var moved = false

    init {
        max = steps
        progress = start
        minimumHeight = dp(48)
        val accent = ColorStateList.valueOf(Colors.WAVE)
        progressTintList = accent
        thumbTintList = accent
        setOnSeekBarChangeListener(object : OnSeekBarChangeListener {
            override fun onProgressChanged(bar: SeekBar?, value: Int, fromUser: Boolean) {
                if (fromUser && !nearHandle || fromUser && moved) onMove(value)
            }
            override fun onStartTrackingTouch(bar: SeekBar?) = Unit
            override fun onStopTrackingTouch(bar: SeekBar?) = Unit
        })
    }

    private fun handleX(): Float {
        val track = width - paddingLeft - paddingRight
        return paddingLeft + track * progress / max.toFloat()
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                downX = event.x
                moved = false
                nearHandle = abs(event.x - handleX()) < dp(24)
                parent?.requestDisallowInterceptTouchEvent(true)
            }
            MotionEvent.ACTION_MOVE -> if (abs(event.x - downX) > dp(6)) moved = true
            MotionEvent.ACTION_UP -> if (nearHandle && !moved) {
                onReset()
                return true
            }
        }
        // A still finger on the handle must not nudge the value before it is known to be a tap.
        if (nearHandle && !moved && event.actionMasked == MotionEvent.ACTION_MOVE) return true
        return super.onTouchEvent(event)
    }
}
