package com.pmwp.slowdreamer.core

import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow

/**
 * The Trainer's plans, the same as on Windows (src/ui/trainer.py; owner, 21 Nov 2026).
 *
 * Rhythm: from a slow speed up to a target, in steps, on a curve (the default) or a steady rise.
 * Transpose: the selection (or the whole tune) in one key after another, round an interval.
 */
object TrainerPlan {
    const val STEPPED = "stepped"
    const val CURVE = "tapered"  // "tapered" on Windows, shown as "Curve"
    const val STEADY = "steady"
    const val DEFAULT_MINUTES = 5.0

    /** How sharply a curve rises at first: progress = 1 - (1 - time)^power. */
    val CURVES = listOf("Gentle" to 1.6, "Standard" to 2.4, "Steep start" to 3.6)

    /** The owner's order (21 Nov). Semitones up each time. */
    val INTERVALS = listOf(
        "Circle of fifths (up in 4ths)" to 5, "Backwards round the circle (up in 5ths)" to 7, "Minor 3rds" to 3,
        "Major 3rds" to 4, "Tritones" to 6, "Major 2nds" to 2, "Minor 2nds" to 1, "Major 6ths" to 9,
        "Minor 6ths" to 8, "Major 7ths" to 11, "Minor 7ths" to 10,
    )
    val KEY_NAMES = listOf("C", "D♭", "D", "E♭", "E", "F", "G♭", "G", "A♭", "A", "B♭", "B")

    data class Settings(
        val mode: String = CURVE,
        val start: Double,
        val target: Double,
        val reference: Double,  // the value that is normal speed: the track's BPM, or 100 (%)
        val repeats: Int = 2,
        val step: Double = 5.0,
        val minutes: Double = DEFAULT_MINUTES,
        val power: Double = 2.4,
    )

    /** One repeat of the loop: when it starts and ends (minutes) and its tempo. */
    data class Repeat(val from: Double, val to: Double, val value: Double)

    fun tapered(fraction: Double, power: Double): Double = 1.0 - (1.0 - fraction.coerceIn(0.0, 1.0)).pow(power)

    /** The repeats, plus the line to draw [(minute, value)]. [loopSeconds] is the loop at normal speed. */
    fun plan(s: Settings, loopSeconds: Double): Pair<List<Repeat>, List<Pair<Double, Double>>> {
        val repeats = mutableListOf<Repeat>()
        var elapsed = 0.0
        fun length(value: Double) = loopSeconds * s.reference / max(value, 1e-6) / 60.0
        when (s.mode) {
            STEPPED -> {
                var value = s.start
                val step = max(0.01, s.step)
                val direction = if (s.target >= s.start) 1 else -1
                while (repeats.size < 400) {
                    repeat(max(1, s.repeats)) {
                        val l = length(value)
                        repeats.add(Repeat(elapsed, elapsed + l, value))
                        elapsed += l
                    }
                    if ((value - s.target) * direction >= 0) break
                    value = if (kotlin.math.abs(s.target - value) <= step) s.target else value + direction * step
                }
                return repeats to repeats.flatMap { listOf(it.from to it.value, it.to to it.value) }
            }
            CURVE -> {
                val total = max(0.1, s.minutes)
                while (elapsed < total && repeats.size < 2000) {
                    val value = s.start + (s.target - s.start) * tapered(elapsed / total, s.power)
                    val l = length(value)
                    repeats.add(Repeat(elapsed, elapsed + l, value))
                    elapsed += l
                }
                return repeats to (0..100).map { k -> total * k / 100 to s.start + (s.target - s.start) * tapered(k / 100.0, s.power) }
            }
            else -> {
                val total = max(0.1, s.minutes)
                while (elapsed < total && loopSeconds > 0 && repeats.size < 2000) {
                    val value = s.start + (s.target - s.start) * elapsed / total
                    val l = length(value)
                    repeats.add(Repeat(elapsed, elapsed + l, value))
                    elapsed += l
                }
                return repeats to listOf(0.0 to s.start, total to s.target)
            }
        }
    }

    /** A shift kept within a tritone of the original: -6 to +5 semitones. */
    fun fold(semitones: Int): Int {
        val value = Math.floorMod(semitones, 12)
        return if (value >= 6) value - 12 else value
    }

    /** The shifts round an interval from the original key until it comes back: [0, ...]. */
    fun keyCycle(step: Int): List<Int> {
        val shifts = mutableListOf(0)
        var value = 0
        for (i in 0 until 11) {
            value = (value + step) % 12
            if (value == 0) break
            shifts.add(fold(value))
        }
        return shifts
    }

    /** One shift for each time through: every key of the cycle [each] times. */
    fun keyPlan(step: Int, each: Int): List<Int> = keyCycle(step).flatMap { shift -> List(max(1, each)) { shift } }

    /** The key a shift reaches from C, e.g. "F (+5)". */
    fun keyName(shift: Int, fifths: Int = 0): String {
        val tonic = Math.floorMod(7 * fifths, 12)
        return if (shift == 0) "${KEY_NAMES[tonic]} (as recorded)" else "${KEY_NAMES[Math.floorMod(tonic + shift, 12)]} (${if (shift > 0) "+" else ""}$shift)"
    }

    /** The repeat under [minutes] of a steady rise. */
    fun indexAt(repeats: List<Repeat>, minutes: Double): Int =
        if (repeats.isEmpty()) 0 else min(repeats.size - 1, max(0, repeats.indexOfFirst { minutes >= it.from && minutes < it.to }.let { if (it < 0) repeats.size - 1 else it }))
}
