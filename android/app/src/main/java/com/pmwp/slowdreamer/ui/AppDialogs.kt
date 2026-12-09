package com.pmwp.slowdreamer.ui

import android.app.Activity
import android.app.Dialog
import android.content.SharedPreferences
import android.graphics.Color
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.InputType
import android.view.Gravity
import android.view.ViewGroup
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import androidx.appcompat.app.AlertDialog
import com.pmwp.slowdreamer.core.Blocks
import com.pmwp.slowdreamer.core.Licensing
import java.text.DateFormat
import java.util.Date
import kotlin.math.PI
import kotlin.math.sin
import kotlin.random.Random

/**
 * The fully featured trial reminder; it closes with a tap once the wait is over.
 *
 * It grows more insistent month by month. Any flashing stays slow: one gentle
 * pulse a second, well under the three a second that can harm people.
 */
fun Activity.showTrialScreen(prefs: SharedPreferences, waitSeconds: Int, monthsIn: Int? = null, onLicensed: () -> Unit = {}) {
    val months = monthsIn ?: Licensing.monthsOfUse(prefs)
    val demo = Licensing.canSkipWait()
    val main = Handler(Looper.getMainLooper())
    val dialog = Dialog(this)
    dialog.setCancelable(demo)
    dialog.setCanceledOnTouchOutside(false)

    val layout = column().apply {
        setPadding(dpx(20), dpx(20), dpx(20), dpx(20))
        setBackgroundColor(Colors.PANEL)
    }
    val message = label(
        if (months >= 1) "Still on the free version, ${months + 1} months in!\nEvery feature is included. Buying it removes this screen."
        else "You're using the free version of SlowDreamer.\nEvery feature is included. Buying it removes this screen.",
        when {
            months >= 5 -> 26f
            months >= 1 -> 18f
            else -> 15f
        },
        bold = months >= 1,
    ).apply { setPadding(dpx(10), dpx(10), dpx(10), dpx(10)) }
    layout.addView(message)
    if (demo) {
        layout.addView(label("Demonstration: the wait is $waitSeconds seconds once you tap. Close it any time with ✕ or Back.\nIn the final version it only closes once the wait is over.", 12f).apply {
            setTextColor(Colors.TEXT_DIM)
            setPadding(0, dpx(8), 0, dpx(8))
        })
    }
    val key = EditText(this).apply {
        hint = "Licence key"
        setTextColor(Colors.TEXT)
        setHintTextColor(Colors.TEXT_DIM)
        isEnabled = !demo
    }
    val activate = button("Activate") {}.apply { isEnabled = !demo }
    layout.addView(row().apply {
        addWeighted(key)
        addView(activate)
    })
    val progress = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
        max = maxOf(1, waitSeconds * 10)
        progress = 0
    }
    layout.addView(progress)
    val start = button("Tap to start") {}
    if (months >= 4) {
        // The button wanders a little, but can always be tapped.
        val stage = FrameLayout(this).apply { minimumHeight = dpx(140) }
        stage.addView(start, FrameLayout.LayoutParams(dpx(180), ViewGroup.LayoutParams.WRAP_CONTENT))
        layout.addView(stage, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dpx(140)))
        val hop = object : Runnable {
            override fun run() {
                if (!dialog.isShowing) return
                start.x = Random.nextInt(0, maxOf(1, stage.width - start.width)).toFloat()
                start.y = Random.nextInt(0, maxOf(1, stage.height - start.height)).toFloat()
                main.postDelayed(this, 1500)
            }
        }
        main.post(hop)
    } else {
        layout.addView(start)
    }
    if (demo) {
        layout.addView(button("✕ Close") { dialog.dismiss() })
    }
    if (months >= 2) {
        val began = SystemClock.uptimeMillis()
        val pulse = object : Runnable {
            override fun run() {
                if (!dialog.isShowing) return
                val strength = 0.5 + 0.5 * sin((SystemClock.uptimeMillis() - began) / 1000.0 * 2 * PI)
                val color = Color.rgb((120 + 120 * strength).toInt(), (70 + 40 * strength).toInt(), 90)
                message.setBackgroundColor(color)
                message.setTextColor(Color.WHITE)
                if (months >= 5) layout.setBackgroundColor(color)
                main.postDelayed(this, 50)
            }
        }
        main.post(pulse)
    }

    var began = 0L
    val tick = object : Runnable {
        override fun run() {
            val elapsed = (SystemClock.uptimeMillis() - began) / 1000.0
            progress.progress = (minOf(elapsed, waitSeconds.toDouble()) * 10).toInt()
            val remaining = waitSeconds - elapsed
            if (remaining > 0) {
                start.text = "Please wait ${remaining.toInt() + 1}…"
                main.postDelayed(this, 100)
                return
            }
            dialog.setCancelable(true)
            start.text = "Continue"
            start.isEnabled = true
            start.setOnClickListener { dialog.dismiss() }
        }
    }
    if (waitSeconds > 0) {
        start.setOnClickListener {
            // The wait only counts while someone is there to see it.
            start.isEnabled = false
            began = SystemClock.uptimeMillis()
            main.post(tick)
        }
    } else {
        // The hourly reminder has no wait: one tap dismisses it.
        dialog.setCancelable(true)
        start.text = "Continue"
        start.setOnClickListener { dialog.dismiss() }
    }
    activate.setOnClickListener {
        activate.isEnabled = false
        Thread {
            val error = Licensing.activate(prefs, key.text.toString())
            main.post {
                activate.isEnabled = true
                if (error != null) {
                    AlertDialog.Builder(this).setTitle("Licence").setMessage(error).setPositiveButton("OK", null).show()
                } else {
                    onLicensed()
                    dialog.dismiss()
                }
            }
        }.start()
    }
    dialog.setOnDismissListener { main.removeCallbacksAndMessages(null) }
    dialog.setContentView(ScrollView(this).apply { addView(layout) })
    dialog.window?.setLayout(
        if (months >= 3) ViewGroup.LayoutParams.MATCH_PARENT else (resources.displayMetrics.widthPixels * 0.9).toInt(),
        if (months >= 3) (resources.displayMetrics.heightPixels * 0.7).toInt() else ViewGroup.LayoutParams.WRAP_CONTENT,
    )
    dialog.show()
}

private fun Activity.when_(seconds: Double): String =
    DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT).format(Date((seconds * 1000).toLong()))

/** Blocks for streaming, the note finder and the rhythm finder. They can't be lifted early. */
fun Activity.showBlocks(blocks: Blocks, changed: () -> Unit) {
    val form = column().apply { setPadding(dpx(20), dpx(8), dpx(20), dpx(8)) }
    val units = listOf("minutes" to 60L, "hours" to 3600L, "days" to 86400L, "weeks" to 7 * 86400L)
    var dialog: AlertDialog? = null
    for ((feature, title) in Blocks.TITLES) {
        form.addView(label(title, 16f, bold = true).apply { setPadding(0, dpx(12), 0, dpx(2)) })
        val until = blocks.until(feature)
        form.addView(label(
            if (until != null) "Blocked until ${when_(until)}. It can't be unblocked early."
            else "Available. Once blocked, it stays blocked until the time runs out, even if you reinstall.",
            13f,
        ).apply { setTextColor(Colors.TEXT_DIM) })
        if (feature == Blocks.YOUTUBE) {
            form.addView(button("ⓘ Why block streaming?") {
                AlertDialog.Builder(this).setMessage(Blocks.INFO).setPositiveButton("OK", null).show()
            })
        }
        val amount = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_NUMBER
            setText("1")
            setTextColor(Colors.TEXT)
            minWidth = dpx(56)
            gravity = Gravity.CENTER
        }
        var unit = 2
        val unitButton = button(units[unit].first) {}
        unitButton.setOnClickListener {
            unit = (unit + 1) % units.size
            unitButton.text = units[unit].first
        }
        form.addView(row().apply {
            addView(label("Block for ", 14f))
            addView(amount)
            addView(unitButton)
            addView(this@showBlocks.button("Block…") {
                val count = amount.text.toString().toLongOrNull()?.coerceIn(1, 999) ?: return@button
                val seconds = count * units[unit].second
                val ends = maxOf(blocks.until(feature) ?: 0.0, System.currentTimeMillis() / 1000.0 + seconds)
                AlertDialog.Builder(this@showBlocks)
                    .setTitle("Block")
                    .setMessage("Block $title until ${when_(ends)}?\n\nThis cannot be undone from inside SlowDreamer.")
                    .setPositiveButton("Block") { _, _ ->
                        blocks.start(feature, seconds)
                        changed()
                        dialog?.dismiss()
                        showBlocks(blocks, changed)
                    }
                    .setNegativeButton("Cancel", null)
                    .show()
            })
        })
    }
    dialog = AlertDialog.Builder(this).setTitle("Blocks").setView(ScrollView(this).apply { addView(form) })
        .setPositiveButton("Done", null).show()
}

/** Help → About, with the version, trial screen previews and licence entry. */
fun Activity.showAbout(prefs: SharedPreferences, version: String, buildDate: String, onLicensed: () -> Unit) {
    val licensed = Licensing.isLicensed(prefs)
    val days = Licensing.testBuildDaysLeft(buildDate)
    val text = buildString {
        append("SlowDreamer for Android $version\nTest build of $buildDate")
        if (days != null) append(", stops working in $days day${if (days == 1) "" else "s"}")
        append(".\n\n")
        append(if (licensed) "Licensed. Thank you!" else "Free version: every feature is included.")
    }
    val choices = mutableListOf<Pair<String, () -> Unit>>()
    choices += "Show the trial screen as it is now" to { showTrialScreen(prefs, Licensing.splashSeconds(prefs), onLicensed = onLicensed) }
    for (month in listOf(1, 2, 3, 4, 5)) {
        choices += "Preview month ${month + 1}" to { showTrialScreen(prefs, Licensing.secondsForMonth(month), month, onLicensed) }
    }
    AlertDialog.Builder(this).setTitle("About SlowDreamer").setMessage(text)
        .setPositiveButton("OK", null)
        .setNeutralButton("Trial screen…") { _, _ ->
            AlertDialog.Builder(this).setTitle("Show trial screen")
                .setItems(choices.map { it.first }.toTypedArray()) { _, which -> choices[which].second() }
                .show()
        }
        .show()
}
