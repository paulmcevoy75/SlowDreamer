package com.pmwp.slowdreamer

import com.pmwp.slowdreamer.core.ArraySource
import com.pmwp.slowdreamer.core.BeatFollow
import com.pmwp.slowdreamer.core.SAMPLE_RATE
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.sin
import kotlin.random.Random

class BeatFollowTest {
    /** Beats speeding up from 120 to 132 BPM for 40 s, 11 s of noise with no beat, then 100 BPM. */
    private fun drift(): Triple<FloatArray, List<Double>, List<Double>> {
        val out = FloatArray(80 * SAMPLE_RATE)
        val first = ArrayList<Double>()
        var t = 0.5
        var period = 0.5
        while (t < 40) {
            first.add(t); t += period; period = maxOf(60.0 / 132, period * 0.9985)
        }
        val second = generateSequence(52.3) { it + 0.6 }.takeWhile { it < 79.5 }.toList()
        for ((i, beat) in (first + second).withIndex()) {
            val start = (beat * SAMPLE_RATE).toInt()
            val pitch = if (i % 4 == 0) 80.0 else 1000.0
            for (k in 0 until 2000) if (start + k < out.size) {
                out[start + k] += ((if (i % 4 == 0) 0.9 else 0.5) * exp(-k / 300.0) * sin(2 * PI * pitch * k / SAMPLE_RATE)).toFloat()
            }
        }
        val random = Random(3)
        for (k in (40.5 * SAMPLE_RATE).toInt() until (51.5 * SAMPLE_RATE).toInt()) out[k] += (0.05 * random.nextDouble(-1.7, 1.7)).toFloat()
        return Triple(out, first, second)
    }

    @Test
    fun followsTheTapsBothWaysAndStopsWhereTheBeatIsLost() {
        val (audio, first, second) = drift()
        val envelope = BeatFollow.envelope(ArraySource(audio))
        val result = BeatFollow.follow(envelope, first.subList(20, 30).map { it + 0.01 })!!
        val inFirst = result.beats.filter { it < 41 }
        val errors = inFirst.map { b -> first.minOf { abs(it - b) } }.sorted()
        assertTrue("covers the speeding-up stretch: ${inFirst.size} of ${first.size}", inFirst.size >= first.size * 0.9)
        assertTrue("on the beats: median ${errors[errors.size / 2]}", errors[errors.size / 2] < 0.04)
        assertTrue("stops before the later tune: ${result.end}", result.end < 46)
        val later = BeatFollow.follow(envelope, listOf(second[10], second[11]), start = result.end)!!
        assertTrue("two taps find the later stretch: ${later.beats.size} of ${second.size}", later.beats.count { it > 51 } >= second.size * 0.85)
        assertTrue("at its own tempo: ${later.bpm}", abs(later.bpm - 100) < 3)
    }
}
