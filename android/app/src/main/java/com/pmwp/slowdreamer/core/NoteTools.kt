package com.pmwp.slowdreamer.core

import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.ln
import kotlin.math.log2
import kotlin.math.pow
import kotlin.math.sin
import kotlin.math.sqrt

/** A note guess: times in seconds, confidence 0-1, loudness, how speech-like, and cents from A440. */
data class NoteEvent(
    val start: Double,
    val end: Double,
    val midi: Int,
    val confidence: Double,
    val loudness: Double,
    val speech: Double,
    val cents: Double,
) : Comparable<NoteEvent> {
    override fun compareTo(other: NoteEvent) = compareValuesBy(this, other, { it.start }, { it.end }, { it.midi })
}

/** The note helpers from the Windows notes panel: names, keys, spelling, tuning and filters. */
object NoteTools {
    val NAMES = listOf("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
    const val LOW = 21
    const val HIGH = 108
    const val SHARP = "♯"
    const val FLAT = "♭"
    const val NATURAL = "♮"
    private val NATURAL_SEMITONES = intArrayOf(0, 2, 4, 5, 7, 9, 11)
    private val SHARP_ORDER = intArrayOf(3, 0, 4, 1, 5, 2, 6)
    private val FLAT_ORDER = intArrayOf(6, 2, 5, 1, 4, 0, 3)
    val KEYS = listOf(
        "C major / A minor" to 0, "G major / E minor" to 1, "D major / B minor" to 2, "A major / F# minor" to 3,
        "E major / C# minor" to 4, "B major / G# minor" to 5, "F# major / D# minor" to 6, "F major / D minor" to -1,
        "Bb major / G minor" to -2, "Eb major / C minor" to -3, "Ab major / F minor" to -4, "Db major / Bb minor" to -5,
        "Gb major / Eb minor" to -6,
    )
    private val MAJOR = doubleArrayOf(6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
    private val MINOR = doubleArrayOf(6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)
    private val MAJOR_TONICS = mapOf(0 to 0, 7 to 1, 2 to 2, 9 to 3, 4 to 4, 11 to 5, 6 to 6, 5 to -1, 10 to -2, 3 to -3, 8 to -4, 1 to -5)

    fun midiName(midi: Int) = "${NAMES[Math.floorMod(midi, 12)]}${Math.floorDiv(midi, 12) - 1}"

    /** The most likely key signature (sharps positive, flats negative) from note lengths. */
    fun guessKey(notes: List<NoteEvent>): Int {
        if (notes.isEmpty()) return 0
        val weights = DoubleArray(12)
        for (note in notes) weights[note.midi % 12] += minOf(note.end - note.start, 2.0)
        if (weights.sum() <= 0) return 0
        var best = 0
        var bestScore = -2.0
        for (tonic in 0 until 12) {
            val major = correlation(rolled(MAJOR, tonic), weights)
            val minor = correlation(rolled(MINOR, tonic), weights)
            if (major > bestScore) {
                best = MAJOR_TONICS.getValue(tonic)
                bestScore = major
            }
            if (minor > bestScore) {
                best = MAJOR_TONICS.getValue((tonic + 3) % 12)
                bestScore = minor
            }
        }
        return best
    }

    private fun rolled(values: DoubleArray, by: Int) = DoubleArray(12) { values[Math.floorMod(it - by, 12)] }

    private fun correlation(a: DoubleArray, b: DoubleArray): Double {
        val meanA = a.average()
        val meanB = b.average()
        var top = 0.0
        var sa = 0.0
        var sb = 0.0
        for (i in a.indices) {
            top += (a[i] - meanA) * (b[i] - meanB)
            sa += (a[i] - meanA).pow(2)
            sb += (b[i] - meanB).pow(2)
        }
        return if (sa == 0.0 || sb == 0.0) -1.0 else top / sqrt(sa * sb)
    }

    fun keyAlterations(key: Int): IntArray {
        val alter = IntArray(7)
        if (key > 0) for (letter in SHARP_ORDER.take(key)) alter[letter] = 1
        else for (letter in FLAT_ORDER.take(-key)) alter[letter] = -1
        return alter
    }

    /** Staff step from C0 (C4 = 28), and the accidental to draw (null when the key covers it). */
    fun spell(midi: Int, key: Int): Pair<Int, String?> {
        val alter = keyAlterations(key)
        val pitch = Math.floorMod(midi, 12)
        var chosen = -1
        var chosenAlter = 0
        for (letter in 0 until 7) {
            if (Math.floorMod(NATURAL_SEMITONES[letter] + alter[letter], 12) == pitch) {
                chosen = letter
                chosenAlter = alter[letter]
                break
            }
        }
        if (chosen < 0) {
            val natural = NATURAL_SEMITONES.indexOf(pitch)
            if (natural >= 0) return (Math.floorDiv(midi, 12) - 1) * 7 + natural to NATURAL
            val direction = if (key >= 0) 1 else -1
            for (letter in 0 until 7) {
                if (Math.floorMod(NATURAL_SEMITONES[letter] + alter[letter] + direction, 12) == pitch) {
                    chosen = letter
                    chosenAlter = alter[letter] + direction
                    break
                }
            }
        }
        val octave = Math.floorDiv(midi - chosenAlter, 12) - 1
        val step = octave * 7 + chosen
        if (chosenAlter == alter[chosen]) return step to null
        return step to when (chosenAlter) {
            1 -> SHARP
            -1 -> FLAT
            0 -> NATURAL
            else -> if (chosenAlter > 0) SHARP else FLAT
        }
    }

    /** One held note is sometimes guessed as a row of repeats: join them back up. */
    fun mergeHeld(events: List<NoteEvent>, gap: Double = 0.06): List<NoteEvent> {
        val byPitch = HashMap<Int, MutableList<NoteEvent>>()
        for (event in events.sorted()) {
            val run = byPitch.getOrPut(event.midi) { mutableListOf() }
            val last = run.lastOrNull()
            if (last != null && event.start - last.end <= gap) {
                run[run.size - 1] = last.copy(
                    end = maxOf(last.end, event.end),
                    confidence = maxOf(last.confidence, event.confidence),
                    loudness = maxOf(last.loudness, event.loudness),
                    speech = maxOf(last.speech, event.speech),
                )
            } else {
                run.add(event)
            }
        }
        return byPitch.values.flatten().sorted()
    }

    /** The recording's own tuning in cents from A440, and whether that looks reliable. */
    fun tuningReference(events: List<NoteEvent>): Pair<Double, Boolean> {
        val cents = events.filter { it.end - it.start >= 0.12 && kotlin.math.abs(it.cents) < 60 }.map { it.cents }
        if (cents.size < 8) return 0.0 to true
        val s = cents.map { sin(it / 100.0 * 2 * PI) }.average()
        val c = cents.map { cos(it / 100.0 * 2 * PI) }.average()
        return atan2(s, c) / (2 * PI) * 100.0 to (hypot(s, c) > 0.55)
    }

    class Filters(
        val on: Boolean = false,
        val sensitivity: Int = 50,
        val lowest: Int = LOW,
        val highest: Int = HIGH,
        val reduceOctaves: Boolean = true,
        val minLength: Double = 0.0,
        val ignoreSpeech: Boolean = false,
    )

    /** With filters off, only true silence is removed and held notes joined. */
    fun filterNotes(events: List<NoteEvent>, filters: Filters = Filters()): List<NoteEvent> {
        if (events.isEmpty()) return emptyList()
        val reference = events.maxOf { it.loudness }.takeIf { it > 0 } ?: 1.0
        if (!filters.on) return mergeHeld(events.filter { it.loudness >= reference * 0.001 })
        val confidence = 0.6 - 0.4 * filters.sensitivity / 100
        val gate = reference * 10.0.pow((-18 - 36 * filters.sensitivity / 100.0) / 20)
        val kept = mergeHeld(
            events.filter {
                it.confidence >= confidence && it.loudness >= gate && it.midi in filters.lowest..filters.highest &&
                    !(filters.ignoreSpeech && it.speech > 0.5)
            },
        ).filter { it.end - it.start >= filters.minLength }
        if (!filters.reduceOctaves) return kept
        val byPitch = kept.groupBy { it.midi }
        return kept.filter { event ->
            listOf(event.midi - 12, event.midi - 24).none { below ->
                byPitch[below].orEmpty().any { other ->
                    minOf(event.end, other.end) - maxOf(event.start, other.start) > 0.5 * (event.end - event.start) &&
                        other.loudness >= event.loudness * 0.7
                }
            }
        }
    }

    /**
     * How far a note is from its nominal pitch, in cents from A = 440 Hz, read
     * from the strongest frequency near the note.
     */
    fun measureCents(samples: FloatArray, sampleRate: Int, midi: Int): Double {
        var piece = samples
        if (piece.size < sampleRate / 16) return 0.0
        if (piece.size > sampleRate / 2) {
            val middle = piece.size / 2
            piece = piece.copyOfRange(middle - sampleRate / 4, middle + sampleRate / 4)
        }
        var size = 8192
        while (size < piece.size * 2) size *= 2
        val re = DoubleArray(size)
        val im = DoubleArray(size)
        for (i in piece.indices) re[i] = piece[i] * (0.5 - 0.5 * cos(2 * PI * i / (piece.size - 1)))
        Fft(size).forward(re, im)
        val expected = 440.0 * 2.0.pow((midi - 69) / 12.0)
        val low = kotlin.math.floor(expected * 2.0.pow(-60.0 / 1200) * size / sampleRate).toInt()
        val high = kotlin.math.ceil(expected * 2.0.pow(60.0 / 1200) * size / sampleRate).toInt()
        if (low < 1 || high >= size / 2 - 1 || high <= low) return 0.0
        fun level(bin: Int) = ln(hypot(re[bin], im[bin]) + 1e-9)
        var peak = low
        for (bin in low..high) if (level(bin) > level(peak)) peak = bin
        if (peak == low || peak == high) return 0.0
        val left = level(peak - 1)
        val centre = level(peak)
        val right = level(peak + 1)
        val bend = 0.5 * (left - right) / (left - 2 * centre + right)
        return 1200.0 * log2((peak + bend) * sampleRate / size / expected)
    }
}
