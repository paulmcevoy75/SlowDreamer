package com.pmwp.slowdreamer

import com.pmwp.slowdreamer.core.ArraySource
import com.pmwp.slowdreamer.core.PlaybackCore
import com.pmwp.slowdreamer.core.SAMPLE_RATE
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sin
import kotlin.math.sqrt

class PlaybackCoreTest {
    private fun tone(frequency: Double, seconds: Double) =
        FloatArray((SAMPLE_RATE * seconds).toInt()) { (0.5 * sin(2 * PI * frequency * it / SAMPLE_RATE)).toFloat() }

    private fun core(samples: FloatArray) = PlaybackCore().apply {
        load(ArraySource(samples))
        playing = true
    }

    private fun render(core: PlaybackCore, seconds: Double): FloatArray {
        val out = FloatArray((SAMPLE_RATE * seconds).toInt())
        val block = FloatArray(1024)
        var at = 0
        while (at < out.size) {
            core.fill(block, 1024)
            val used = minOf(1024, out.size - at)
            System.arraycopy(block, 0, out, at, used)
            at += used
        }
        return out
    }

    private fun frequency(samples: FloatArray): Double {
        var crossings = 0
        for (i in 1 until samples.size) if (samples[i - 1] < 0 && samples[i] >= 0) crossings++
        return crossings * SAMPLE_RATE.toDouble() / samples.size
    }

    private fun rms(samples: FloatArray) = sqrt(samples.sumOf { (it * it).toDouble() } / samples.size)

    @Test fun normalSpeedKeepsToneAndLevel() {
        val out = render(core(tone(440.0, 3.0)), 2.0).copyOfRange(SAMPLE_RATE / 2, SAMPLE_RATE)
        assertEquals(440.0, frequency(out), 3.0)
        assertEquals(0.5 / sqrt(2.0), rms(out), 0.02)
    }

    @Test fun slowingDownKeepsThePitchAndTakesLonger() {
        for (speed in listOf(0.1, 0.5, 1.9)) {
            val core = core(tone(440.0, 6.0)).apply { this.speed = speed }
            val out = render(core, 2.0).copyOfRange(SAMPLE_RATE / 2, SAMPLE_RATE)
            assertEquals("speed $speed", 440.0, frequency(out), 5.0)
            assertEquals("speed $speed", 2.0 * speed, core.positionSeconds, 0.05)
        }
    }

    @Test fun pitchShiftsWithoutChangingSpeed() {
        val core = core(tone(440.0, 6.0)).apply { pitchSemitones = 12.0 }
        val out = render(core, 2.0).copyOfRange(SAMPLE_RATE / 2, SAMPLE_RATE)
        assertEquals(880.0, frequency(out), 8.0)
        assertEquals(2.0, core.positionSeconds, 0.05)
    }

    @Test fun speedChangesTakeEffectOnTheNextBlocks() {
        val core = core(tone(440.0, 6.0))
        render(core, 0.5)
        core.speed = 0.5
        val before = core.positionSeconds
        render(core, 0.5)
        assertEquals(0.25, core.positionSeconds - before, 0.02)
    }

    @Test fun loopRepeatsWithoutGapsAndStaysInside() {
        val core = core(tone(440.0, 4.0)).apply {
            loopStart = 1.0
            loopEnd = 1.5
            seek(1.0)
        }
        val out = render(core, 5.0).copyOfRange(SAMPLE_RATE / 2, SAMPLE_RATE * 5)
        assertTrue(core.positionSeconds in 1.0..1.5)
        assertTrue(core.playing)
        // No dropout: every 20 ms stretch has sound in it.
        val stretch = SAMPLE_RATE / 50
        for (start in 0 until out.size - stretch step stretch) {
            assertTrue("gap at $start", rms(out.copyOfRange(start, start + stretch)) > 0.05)
        }
    }

    @Test fun stopsAtTheTrimEndAndRestartsAtTheTrimStart() {
        val core = core(tone(440.0, 3.0))
        core.setTrim(1.0, 1.5)
        core.seek(1.0)
        val block = FloatArray(1024)
        var finished = false
        var calls = 0
        while (!finished && calls++ < 200) finished = core.fill(block, 1024)
        assertTrue(finished)
        assertFalse(core.playing)
        assertTrue(abs(core.positionSeconds - 1.5) < 0.1)
        core.prepareToPlay()
        assertEquals(1.0, core.positionSeconds, 0.001)
    }

    @Test fun clicksSoundOnTheBeats() {
        val silent = core(FloatArray(SAMPLE_RATE * 3)).apply { setClicks(listOf(1.0, 2.0), setOf(0)) }
        val out = render(silent, 2.5)
        assertTrue(rms(out.copyOfRange(SAMPLE_RATE, SAMPLE_RATE + 1000)) > 0.05)
        assertEquals(0.0, rms(out.copyOfRange(SAMPLE_RATE / 2, SAMPLE_RATE - 100)), 1e-6)
    }
}
