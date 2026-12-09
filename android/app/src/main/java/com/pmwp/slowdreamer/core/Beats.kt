package com.pmwp.slowdreamer.core

import kotlin.math.PI
import kotlin.math.exp
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.sqrt

/** Tempo, beats that follow the performance, downbeat, and tunes. Ported from the Windows beats.py. */
object Beats {
    private const val RATE = Dsp.RATE
    private const val HOP = 512
    private const val FRAMES_PER_SECOND = RATE.toDouble() / HOP

    class Result(
        val start: Double,
        val end: Double,
        val bpm: Double,
        val beats: List<Double>,
        val locked: Boolean,
        val downbeat: Int,
        val doubleBpm: Double?,
        val sections: List<Result>? = null,
        val breaks: List<Double> = emptyList(),
    )

    /**
     * The tempo, beats and downbeat, optionally per tune. [hintBpm] (from tap
     * tempo) guides the tracker. [boundaries] are times between tunes: each part
     * then gets its own tempo and bar lines.
     */
    fun track(source: SampleSource, hintBpm: Double? = null, perBar: Int = 4, boundaries: List<Double>? = null): Result {
        val audio = Dsp.halfRate(source)
        val duration = audio.size / RATE.toDouble()
        val edges = listOf(0.0) + (boundaries ?: emptyList()).sorted() + listOf(duration)
        val sections = edges.zipWithNext().map { (start, end) ->
            val piece = audio.copyOfRange((start * RATE).toInt().coerceIn(0, audio.size), (end * RATE).toInt().coerceIn(0, audio.size))
            analyse(piece, start, hintBpm, perBar)
        }
        val first = sections[0]
        if (sections.size == 1) {
            return Result(first.start, first.end, first.bpm, first.beats, first.locked, first.downbeat, first.doubleBpm, breaks = findTuneBreaks(audio))
        }
        return Result(
            first.start, sections.last().end, first.bpm, sections.flatMap { it.beats }, sections.all { it.locked },
            first.downbeat, first.doubleBpm, sections = sections,
        )
    }

    private fun refinePeriod(fullEnvelope: DoubleArray, framesPerBeat: Double): Double {
        // Two minutes from the middle is plenty, and keeps this quick on long tracks.
        val span = (120 * FRAMES_PER_SECOND).toInt()
        val start = maxOf(0, (fullEnvelope.size - span) / 2)
        val piece = fullEnvelope.copyOfRange(start, minOf(fullEnvelope.size, start + span))
        val mean = piece.average()
        val envelope = DoubleArray(piece.size) { piece[it] - mean }
        var best = framesPerBeat
        var bestScore = Double.NEGATIVE_INFINITY
        for (step in 0..240) {
            val period = framesPerBeat * (0.94 + 0.12 * step / 240)
            var score = 0.0
            for (multiple in intArrayOf(1, 2, 4, 8, 16)) {
                val lag = (period * multiple).roundToInt()
                if (lag in 1 until envelope.size) {
                    var dot = 0.0
                    for (i in 0 until envelope.size - lag) dot += envelope[i] * envelope[i + lag]
                    score += dot / (envelope.size - lag)
                }
            }
            if (score > bestScore) {
                best = period
                bestScore = score
            }
        }
        return best
    }

    /** Local tempo for every frame, allowed to drift 20% either side of [bpm], smoothed. */
    private fun localTempo(envelope: DoubleArray, bpm: Double): DoubleArray {
        val window = (12 * FRAMES_PER_SECOND).toInt()
        val step = (2 * FRAMES_PER_SECOND).toInt()
        val points = ArrayList<Pair<Int, Double>>()
        var centre = 0
        while (centre < envelope.size) {
            val from = maxOf(0, centre - window / 2)
            val to = minOf(envelope.size, centre + window / 2)
            val piece = envelope.copyOfRange(from, to)
            val local = if (piece.size > FRAMES_PER_SECOND * 3) Dsp.estimateTempo(piece, HOP, bpm, 1.0 / 12) else bpm
            points.add(centre to local.coerceIn(bpm * 0.8, bpm * 1.2))
            centre += step
        }
        val raw = DoubleArray(envelope.size) { frame ->
            val index = (frame / step).coerceAtMost(points.size - 1)
            points[index].second
        }
        val width = 201
        return DoubleArray(envelope.size) { frame ->
            var sum = 0.0
            for (offset in -width / 2..width / 2) sum += raw[(frame + offset).coerceIn(0, raw.size - 1)]
            sum / width
        }
    }

    /** Dynamic-programming beat tracking (Ellis 2007, as librosa does it) with a tempo that may drift. */
    private fun trackFrames(envelope: DoubleArray, bpm: Double, tightness: Double = 150.0): IntArray {
        if (envelope.isEmpty()) return IntArray(0)
        val tempo = localTempo(envelope, bpm)
        val std = sqrt(envelope.map { it * it }.average() - envelope.average().pow(2)).takeIf { it > 0 } ?: 1.0
        val normal = DoubleArray(envelope.size) { envelope[it] / std }
        val local = DoubleArray(envelope.size) { frame ->
            val period = FRAMES_PER_SECOND * 60.0 / tempo[frame]
            val reach = period.roundToInt()
            var sum = 0.0
            for (offset in -reach..reach) {
                val index = frame + offset
                if (index in normal.indices) sum += normal[index] * exp(-0.5 * (offset * 32.0 / period).pow(2))
            }
            sum
        }
        val score = DoubleArray(envelope.size)
        val back = IntArray(envelope.size) { -1 }
        var firstBeat = true
        for (frame in envelope.indices) {
            val period = FRAMES_PER_SECOND * 60.0 / tempo[frame]
            var bestScore = Double.NEGATIVE_INFINITY
            var bestFrom = -1
            val from = (frame - 2 * period).roundToInt()
            val to = (frame - period / 2).roundToInt()
            for (previous in maxOf(0, from)..to) {
                if (previous < 0 || previous >= frame) continue
                val gap = (frame - previous).toDouble()
                val candidate = score[previous] - tightness * ln(gap / period).pow(2)
                if (candidate > bestScore) {
                    bestScore = candidate
                    bestFrom = previous
                }
            }
            score[frame] = local[frame] + if (bestFrom >= 0) bestScore else 0.0
            if (firstBeat && local[frame] < 0.01 * local.max()) back[frame] = -1 else {
                back[frame] = bestFrom
                firstBeat = false
            }
        }
        // The last beat: the latest strong peak of the running score.
        val peaks = (1 until score.size - 1).filter { score[it] > score[it - 1] && score[it] >= score[it + 1] }
        if (peaks.isEmpty()) return IntArray(0)
        val median = peaks.map { score[it] }.sorted()[peaks.size / 2]
        var frame = peaks.last { score[it] >= 0.5 * median }
        val beats = ArrayList<Int>()
        while (frame >= 0) {
            beats.add(frame)
            frame = back[frame]
        }
        return beats.reversed().toIntArray()
    }

    /** Stretches of near silence, as (start, end) seconds. */
    fun quietSpans(audio: FloatArray, minSeconds: Double = 2.0): List<Pair<Double, Double>> {
        val window = RATE / 2
        val count = audio.size / window
        if (count < 4) return emptyList()
        val levels = DoubleArray(count) { w ->
            var sum = 0.0
            for (i in w * window until (w + 1) * window) sum += audio[i] * audio[i]
            sqrt(sum / window)
        }
        val median = levels.sorted()[count / 2]
        val spans = ArrayList<Pair<Double, Double>>()
        var start = -1
        for (index in 0..count) {
            val quiet = index < count && levels[index] < median * 0.03
            if (quiet && start < 0) start = index
            else if (!quiet && start >= 0) {
                if ((index - start) * 0.5 >= minSeconds) spans.add(start * 0.5 to index * 0.5)
                start = -1
            }
        }
        return spans
    }

    /** Likely points between tunes: long silences, away from the ends of the track. */
    fun findTuneBreaks(audio: FloatArray, minGap: Double = 2.5, minTune: Double = 45.0): List<Double> {
        val duration = audio.size / RATE.toDouble()
        val breaks = ArrayList<Double>()
        for ((start, end) in quietSpans(audio, minGap)) {
            val middle = (start + end) / 2
            if (middle > minTune && duration - middle > minTune && (breaks.isEmpty() || middle - breaks.last() > minTune)) {
                breaks.add((middle * 100).roundToInt() / 100.0)
            }
        }
        return breaks
    }

    /** Which beat starts a bar: low notes and chord changes tend to land there. */
    private fun findDownbeat(audio: FloatArray, allTimes: List<Double>, perBar: Int): Int {
        if (allTimes.size < perBar * 4) return 0
        val limit = allTimes.indexOfFirst { it >= allTimes[0] + 180.0 }.let { if (it < 0) allTimes.size else it }
        val times = if (limit > perBar * 4) allTimes.subList(0, limit - limit % perBar) else allTimes
        val first = (times[0] * RATE).toInt()
        val relative = times.map { it - times[0] }
        val end = minOf(audio.size, first + ((relative.last() + 2.0) * RATE).toInt())
        val piece = audio.copyOfRange(first, maxOf(first, end))
        val nFft = 4096
        val hop = 1024
        val spectrum = Dsp.magnitudes(piece, nFft, hop)
        val bins = nFft / 2 + 1
        val low = DoubleArray(spectrum.size) { f -> (0 until bins).filter { it * RATE.toDouble() / nFft < 250 }.sumOf { spectrum[f][it] } }
        val pitchClass = IntArray(bins) { k ->
            val hz = k * RATE.toDouble() / nFft
            if (hz < 30) -1 else Math.floorMod((12 * ln(hz / 440.0) / ln(2.0)).roundToInt() + 9, 12)
        }
        val chroma = Array(spectrum.size) { f ->
            val row = DoubleArray(12)
            for (k in 0 until bins) if (pitchClass[k] >= 0) row[pitchClass[k]] += spectrum[f][k] * spectrum[f][k]
            val top = row.max().takeIf { it > 0 } ?: 1.0
            DoubleArray(12) { row[it] / top }
        }
        val beatFrames = relative.map { (it * RATE / hop).roundToInt().coerceIn(0, spectrum.size - 1) }
        val lowAt = DoubleArray(beatFrames.size) { low[beatFrames[it]] }
        val change = DoubleArray(beatFrames.size)
        for (index in 1 until beatFrames.size - 1) {
            val before = average(chroma, beatFrames[index - 1], maxOf(beatFrames[index - 1] + 1, beatFrames[index]))
            val after = average(chroma, beatFrames[index], maxOf(beatFrames[index] + 1, beatFrames[index + 1]))
            change[index] = sqrt((0 until 12).sumOf { (after[it] - before[it]).pow(2) })
        }
        val score = normal(lowAt).zip(normal(change)) { a, b -> a + 1.5 * b }
        return (0 until perBar).maxBy { phase -> score.filterIndexed { i, _ -> i % perBar == phase }.average() }
    }

    private fun average(rows: Array<DoubleArray>, from: Int, to: Int): DoubleArray {
        val result = DoubleArray(12)
        val end = minOf(to, rows.size)
        if (end <= from) return result
        for (f in from until end) for (c in 0 until 12) result[c] += rows[f][c]
        for (c in 0 until 12) result[c] /= (end - from)
        return result
    }

    private fun normal(values: DoubleArray): List<Double> {
        val mean = values.average()
        val std = max(sqrt(values.map { (it - mean).pow(2) }.average()), 1e-9)
        return values.map { (it - mean) / std }
    }

    private fun analyse(audio: FloatArray, offset: Double, hintBpm: Double?, perBar: Int): Result {
        val end = offset + audio.size / RATE.toDouble()
        if (audio.size < RATE) return Result(offset, end, 0.0, emptyList(), false, 0, null)
        val envelope = Dsp.onsetStrength(audio, HOP)
        val guess = hintBpm ?: Dsp.estimateTempo(envelope, HOP)
        val period = refinePeriod(envelope, FRAMES_PER_SECOND * 60.0 / guess)
        val bpm = FRAMES_PER_SECOND * 60.0 / period
        val doublePeriod = refinePeriod(envelope, period / 2)
        val doubleBpm = (FRAMES_PER_SECOND * 60.0 / doublePeriod * 100).roundToInt() / 100.0
        val rounded = (bpm * 100).roundToInt() / 100.0
        val frames = trackFrames(envelope, bpm)
        if (frames.size < 4) return Result(offset, end, rounded, emptyList(), false, 0, doubleBpm)
        var times = frames.map { it * HOP.toDouble() / RATE }
        // No beats during pauses in the music.
        for ((start, stop) in quietSpans(audio)) times = times.filter { it < start || it > stop }
        if (times.size < 4) return Result(offset, end, rounded, emptyList(), false, 0, doubleBpm)
        val intervals = times.zipWithNext { a, b -> b - a }
        val median = intervals.sorted()[intervals.size / 2]
        val steady = intervals.filter { it < median * 1.5 }
        val steadyMean = steady.average()
        val steadiness = sqrt(steady.map { (it - steadyMean).pow(2) }.average()) / max(median, 1e-6)
        val onBeat = times.map { envelope[(it * RATE / HOP).roundToInt().coerceIn(0, envelope.size - 1)] }.average()
        val overall = envelope.average().takeIf { it > 0 } ?: 1e-6
        return Result(
            offset, end, rounded,
            times.map { ((it + offset) * 10000).roundToInt() / 10000.0 },
            steadiness < 0.2 && onBeat / overall > 1.15,
            findDownbeat(audio, times, perBar),
            doubleBpm,
        )
    }

    /** BPM from taps: the median gap between the latest taps. */
    fun tapTempo(taps: List<Double>): Double? {
        if (taps.size < 3) return null
        val gaps = taps.takeLast(9).zipWithNext { a, b -> b - a }.filter { it in 0.15..3.0 }.sorted()
        if (gaps.isEmpty()) return null
        return 60.0 / gaps[gaps.size / 2]
    }

}
