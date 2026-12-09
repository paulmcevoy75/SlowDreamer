package com.pmwp.slowdreamer.core

import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.exp
import kotlin.math.floor
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * Follow the beat from where the player gave it (ported from the Windows beat_follow.py).
 *
 * The player taps along (or taps two beats on the waveform) where the beat is
 * clear. From there the beat is followed forwards and backwards, one beat at a
 * time, speeding up and slowing down with the players. Where the music stops
 * showing the beat for two bars (at least 4 seconds), following stops: that
 * stretch has no beats (pink) until the player gives the beat there too.
 */
object BeatFollow {
    private const val RATE = Dsp.RATE
    private const val HOP = 512
    const val FPS = RATE.toDouble() / HOP
    private const val LOST_AFTER = 8

    class Envelope(val onsets: DoubleArray, val level: DoubleArray)

    class Result(val beats: List<Double>, val bpm: Double, val start: Double, val end: Double)

    /** How sharply sound starts, frame by frame, and how loud each frame is. */
    fun envelope(source: SampleSource): Envelope = envelope(Dsp.halfRate(source))

    fun envelope(audio: FloatArray): Envelope {
        val onsets = Dsp.onsetStrength(audio, HOP)
        val sorted = onsets.sortedArray()
        val top = sorted.getOrElse((sorted.size * 0.99).toInt().coerceAtMost(sorted.size - 1)) { 1.0 }.coerceAtLeast(1e-6)
        val level = DoubleArray(onsets.size) { i ->
            val from = i * HOP
            val to = minOf(audio.size, from + HOP)
            if (from >= to) 0.0 else sqrt((from until to).sumOf { audio[it].toDouble() * audio[it] } / (to - from))
        }
        return Envelope(DoubleArray(onsets.size) { onsets[it] / top }, level)
    }

    /** Each frame against the few seconds around it, so quiet and loud passages count alike. */
    private fun normalised(envelope: DoubleArray): DoubleArray {
        val width = (3 * FPS).toInt().coerceAtLeast(1)
        val half = width / 2
        val prefix = DoubleArray(envelope.size + 1)
        for (i in envelope.indices) prefix[i + 1] = prefix[i] + envelope[i]
        return DoubleArray(envelope.size) { i ->
            val a = (i - half).coerceAtLeast(0)
            val b = (i + half + 1).coerceAtMost(envelope.size)
            envelope[i] / ((prefix[b] - prefix[a]) / (b - a) + 1e-6)
        }
    }

    private fun gauss(distance: Double, width: Double) = exp(-0.5 * (distance / width) * (distance / width))

    /** The next beat about one period on: the clearest sound near where it should be, looking a beat further too. */
    private fun step(strength: DoubleArray, at: Double, period: Double, direction: Int): Pair<Int, Double>? {
        val predicted = at + direction * period
        val reach = 0.16 * period
        val low = floor(predicted - reach).toInt()
        val high = ceil(predicted + reach).toInt()
        if (low < 1 || high >= strength.size - 1) return null
        val candidates = (low..high).sortedByDescending { strength[it] * gauss(it - predicted, 0.07 * period) }.take(5)
        var best = predicted.roundToInt()
        var bestScore = -1.0
        for (candidate in candidates) {
            val ahead = candidate + direction * period
            val a = (ahead - 0.1 * period).toInt().coerceAtLeast(0)
            val b = (ahead + 0.1 * period).toInt().coerceAtMost(strength.size - 1)
            val following = if (a <= b) (a..b).maxOf { strength[it] } else 0.0
            val total = strength[candidate] * gauss(candidate - predicted, 0.07 * period) + 0.5 * following
            if (total > bestScore) {
                bestScore = total
                best = candidate
            }
        }
        return best to strength[best]
    }

    /** Half way between each beat as heard and a steady line through its neighbours. */
    private fun smooth(frames: DoubleArray): DoubleArray {
        if (frames.size < 5) return frames
        val out = frames.copyOf()
        for (i in 2 until frames.size - 2) {
            // A straight line through five neighbours, read at the middle: their mean.
            val steady = (frames[i - 2] + frames[i - 1] + frames[i] + frames[i + 1] + frames[i + 2]) / 5.0
            out[i] = 0.5 * frames[i] + 0.5 * steady
        }
        return out
    }

    /** Beats from the taps outwards, never before [start] or after [end] (where other stretches already have beats). */
    fun follow(envelope: Envelope, tapsSeconds: List<Double>, start: Double = 0.0, end: Double? = null): Result? {
        // Taps closer than 0.15 s (or all at one moment, if the music had stopped) can't give a beat.
        val distinct = tapsSeconds.sorted().fold(ArrayList<Double>()) { kept, t -> if (kept.isEmpty() || t - kept.last() >= 0.15) kept.add(t); kept }
        if (distinct.size < 2) return null
        val strength = normalised(envelope.onsets)
        val frames = strength.size
        val firstFrame = (start * FPS).toInt().coerceAtLeast(0)
        val lastFrame = if (end != null) minOf(frames - 2, (end * FPS).toInt()) else frames - 2
        val sortedLevel = envelope.level.sortedArray()
        val loudEnough = (sortedLevel.getOrElse((sortedLevel.size * 0.95).toInt().coerceAtMost(sortedLevel.size - 1)) { 0.0 } * 0.02).coerceAtLeast(1e-5)
        val taps = distinct.map { it * FPS }
        val gaps = taps.zipWithNext { a, b -> b - a }.sorted()
        var period = gaps[gaps.size / 2]
        val counts = taps.map { ((it - taps[0]) / period).roundToInt().toDouble() }
        var origin = taps[0]
        if (taps.size >= 3 && counts.last() > 0) {
            // A straight line through the taps: the steadiest beat they describe.
            val n = taps.size
            val mx = counts.average()
            val my = taps.average()
            val slope = counts.indices.sumOf { (counts[it] - mx) * (taps[it] - my) } / counts.indices.sumOf { (counts[it] - mx) * (counts[it] - mx) }
            if (slope > 0) {
                period = slope
                origin = my - slope * mx
            }
            check(n > 0)
        }
        val anchors = (0..counts.last().toInt()).map { k ->
            val frame = origin + k * period
            val a = (frame - 0.12 * period).toInt()
            val b = (frame + 0.12 * period).toInt() + 1
            if (a >= 0 && b < frames) (a until b).maxByOrNull { strength[it] }!!.toDouble() else frame
        }
        val found = HashMap<Int, List<Double>>()
        for (direction in intArrayOf(1, -1)) {
            var at = if (direction == 1) anchors.last() else anchors.first()
            var stepSize = period
            val run = ArrayList<Pair<Double, Boolean>>()
            var weak = 0
            while (true) {
                val next = step(strength, at, stepSize, direction) ?: break
                var frame = next.first
                if (frame < firstFrame || frame > lastFrame) break
                if (envelope.level[frame] < loudEnough) weak = LOST_AFTER
                val clear = next.second >= 1.45
                if (clear) {
                    val interval = abs(frame - at)
                    stepSize = (0.9 * stepSize + 0.1 * interval).coerceIn(stepSize * 0.97, stepSize * 1.03).coerceIn(period * 0.6, period * 1.6)
                    weak = 0
                } else {
                    frame = (at + direction * stepSize).roundToInt()
                    weak += 1
                }
                run.add(frame.toDouble() to clear)
                at = frame.toDouble()
                if (weak >= maxOf(LOST_AFTER, ceil(4.0 * FPS / stepSize).toInt())) break
            }
            while (run.isNotEmpty() && !run.last().second) run.removeAt(run.size - 1)
            found[direction] = run.map { it.first }
        }
        val all = (found[-1]!!.reversed() + anchors + found[1]!!).toDoubleArray()
        val times = smooth(all).map { it / FPS }
        return Result(times, 60.0 * FPS / period, times.first(), times.last())
    }
}
