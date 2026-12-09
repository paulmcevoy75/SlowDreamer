package com.pmwp.slowdreamer.core

import kotlin.math.floor
import kotlin.math.max
import kotlin.math.roundToInt

/**
 * The parts of Spotify's Basic Pitch that surround its model: cutting audio into
 * the model's windows, joining the results, and turning them into notes. Ported
 * from basic_pitch/inference.py and note_creation.py (Apache-2.0).
 */
object BasicPitch {
    const val RATE = 22050
    const val HOP = 256
    const val WINDOW = RATE * 2 - HOP
    private const val OVERLAP_FRAMES = 30
    private const val OVERLAP = OVERLAP_FRAMES * HOP
    const val STEP = WINDOW - OVERLAP
    const val FRAMES_PER_WINDOW = 172
    const val PITCHES = 88
    const val LOWEST_MIDI = 21
    private const val FPS = 86.0

    class RawNote(val startFrame: Int, val endFrame: Int, val midi: Int, val amplitude: Float)

    /** The audio padded and cut into overlapping model windows. */
    fun windows(audio: FloatArray): List<FloatArray> {
        val padded = FloatArray(audio.size + OVERLAP / 2)
        System.arraycopy(audio, 0, padded, OVERLAP / 2, audio.size)
        val result = ArrayList<FloatArray>()
        var start = 0
        while (start < padded.size) {
            val window = FloatArray(WINDOW)
            System.arraycopy(padded, start, window, 0, minOf(WINDOW, padded.size - start))
            result.add(window)
            start += STEP
        }
        return result
    }

    /** Joins per-window outputs (frames x pitches), dropping the overlapping halves. */
    fun unwrap(outputs: List<Array<FloatArray>>, originalLength: Int): Array<FloatArray> {
        val half = OVERLAP_FRAMES / 2
        val joined = ArrayList<FloatArray>()
        for (output in outputs) {
            for (frame in half until output.size - half) joined.add(output[frame])
        }
        val wanted = floor(originalLength * (FPS / RATE)).toInt()
        return Array(minOf(wanted, joined.size)) { joined[it] }
    }

    fun frameToSeconds(frame: Int): Double {
        val window = frame / FRAMES_PER_WINDOW
        val offset = HOP.toDouble() / RATE * (FRAMES_PER_WINDOW - WINDOW.toDouble() / HOP) + 0.0018
        return frame * HOP.toDouble() / RATE - offset * window
    }

    fun minimumFrames(milliseconds: Double) = (milliseconds / 1000 * (RATE.toDouble() / HOP)).roundToInt()

    /** Basic Pitch's output_to_notes_polyphonic, with inferred onsets and the melodia trick. */
    fun notes(
        frames: Array<FloatArray>,
        onsetsIn: Array<FloatArray>,
        onsetThreshold: Float,
        frameThreshold: Float,
        minimumLength: Int,
        melodiaTrick: Boolean = true,
        energyTolerance: Int = 11,
    ): List<RawNote> {
        val count = frames.size
        if (count == 0) return emptyList()
        val onsets = inferOnsets(onsetsIn, frames)
        val peaks = ArrayList<Pair<Int, Int>>()
        for (t in 1 until count - 1) {
            for (p in 0 until PITCHES) {
                val value = onsets[t][p]
                if (value >= onsetThreshold && value > onsets[t - 1][p] && value > onsets[t + 1][p]) peaks.add(t to p)
            }
        }
        val remaining = Array(count) { frames[it].copyOf() }
        val notes = ArrayList<RawNote>()
        // Latest onsets first, as Basic Pitch does.
        peaks.sortWith(compareByDescending<Pair<Int, Int>> { it.first }.thenByDescending { it.second })
        for ((start, pitch) in peaks) {
            if (start >= count - 1) continue
            var i = start + 1
            var k = 0
            while (i < count - 1 && k < energyTolerance) {
                if (remaining[i][pitch] < frameThreshold) k++ else k = 0
                i++
            }
            i -= k
            if (i - start <= minimumLength) continue
            clear(remaining, start, i, pitch)
            notes.add(RawNote(start, i, pitch + LOWEST_MIDI, mean(frames, start, i, pitch)))
        }
        if (melodiaTrick) {
            while (true) {
                var best = frameThreshold
                var middle = -1
                var pitch = -1
                for (t in 0 until count) for (p in 0 until PITCHES) {
                    if (remaining[t][p] > best) {
                        best = remaining[t][p]
                        middle = t
                        pitch = p
                    }
                }
                if (middle < 0) break
                remaining[middle][pitch] = 0f
                var i = middle + 1
                var k = 0
                while (i < count - 1 && k < energyTolerance) {
                    if (remaining[i][pitch] < frameThreshold) k++ else k = 0
                    clearOne(remaining, i, pitch)
                    i++
                }
                val end = i - 1 - k
                i = middle - 1
                k = 0
                while (i > 0 && k < energyTolerance) {
                    if (remaining[i][pitch] < frameThreshold) k++ else k = 0
                    clearOne(remaining, i, pitch)
                    i--
                }
                val start = i + 1 + k
                if (end - start <= minimumLength) continue
                notes.add(RawNote(start, end, pitch + LOWEST_MIDI, mean(frames, start, end, pitch)))
            }
        }
        return notes
    }

    private fun inferOnsets(onsets: Array<FloatArray>, frames: Array<FloatArray>, steps: Int = 2): Array<FloatArray> {
        val count = frames.size
        val diff = Array(count) { FloatArray(PITCHES) }
        var biggest = 0f
        for (t in 0 until count) for (p in 0 until PITCHES) {
            var smallest = Float.MAX_VALUE
            for (n in 1..steps) {
                val before = if (t - n >= 0) frames[t - n][p] else 0f
                smallest = minOf(smallest, frames[t][p] - before)
            }
            val value = if (t < steps) 0f else max(0f, smallest)
            diff[t][p] = value
            biggest = max(biggest, value)
        }
        var onsetMax = 0f
        for (row in onsets) for (value in row) onsetMax = max(onsetMax, value)
        val scale = if (biggest > 0f) onsetMax / biggest else 0f
        return Array(count) { t -> FloatArray(PITCHES) { p -> max(onsets[t][p], diff[t][p] * scale) } }
    }

    private fun clear(energy: Array<FloatArray>, start: Int, end: Int, pitch: Int) {
        for (t in start until end) clearOne(energy, t, pitch)
    }

    private fun clearOne(energy: Array<FloatArray>, t: Int, pitch: Int) {
        energy[t][pitch] = 0f
        if (pitch < PITCHES - 1) energy[t][pitch + 1] = 0f
        if (pitch > 0) energy[t][pitch - 1] = 0f
    }

    private fun mean(frames: Array<FloatArray>, start: Int, end: Int, pitch: Int): Float {
        if (end <= start) return 0f
        var sum = 0f
        for (t in start until end) sum += frames[t][pitch]
        return sum / (end - start)
    }
}
