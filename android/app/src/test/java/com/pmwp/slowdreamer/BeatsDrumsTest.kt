package com.pmwp.slowdreamer

import com.pmwp.slowdreamer.core.ArraySource
import com.pmwp.slowdreamer.core.Beats
import com.pmwp.slowdreamer.core.Drums
import com.pmwp.slowdreamer.core.Midi
import com.pmwp.slowdreamer.core.SAMPLE_RATE
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.exp
import kotlin.math.sin
import kotlin.random.Random

/** A groove with known contents: kick on 1 and 3, snare on 2 and 4, hi-hat on eighths, bass on each downbeat. */
private fun groove(bpm: Double, seconds: Double, firstBeat: Double = 0.5): FloatArray {
    val out = FloatArray((seconds * SAMPLE_RATE).toInt())
    val random = Random(1)
    fun add(at: Double, sound: (Int) -> Double, length: Int) {
        val start = (at * SAMPLE_RATE).toInt()
        for (i in 0 until length) if (start + i < out.size) out[start + i] += sound(i).toFloat()
    }
    val beat = 60.0 / bpm
    var b = 0
    while (firstBeat + b * beat < seconds) {
        val at = firstBeat + b * beat
        if (b % 4 == 0) add(at, { i -> 0.4 * sin(2 * PI * 55 * i / SAMPLE_RATE) * exp(-i / 20000.0) }, (beat * 4 * SAMPLE_RATE).toInt())
        if (b % 2 == 0) {
            add(at, { i -> 0.9 * sin(2 * PI * (60 + 60 * exp(-i / 800.0)) * i / SAMPLE_RATE) * exp(-i / 4000.0) }, 8000)
        } else {
            // A snare's rattle sits mostly below a few kilohertz, so the noise is smoothed.
            var smooth = 0.0
            add(at, { i ->
                smooth += 0.35 * (random.nextDouble(-1.0, 1.0) - smooth)
                0.5 * (smooth * 1.4 + 0.3 * sin(2 * PI * 200 * i / SAMPLE_RATE)) * exp(-i / 2500.0)
            }, 8000)
        }
        for (half in listOf(0.0, beat / 2)) {
            var previous = 0.0
            add(at + half, { i ->
                val noise = random.nextDouble(-1.0, 1.0)
                val value = 0.25 * (noise - previous) * exp(-i / 500.0)
                previous = noise
                value
            }, 3000)
        }
        b++
    }
    return out
}

class BeatsDrumsTest {
    @Test fun findsTheTempoAndBeats() {
        val result = Beats.track(ArraySource(groove(100.0, 30.0)))
        assertEquals(100.0, result.bpm, 1.5)
        assertTrue("beats: ${result.beats.size}", result.beats.size in 44..52)
        // Beats land on the hits, within 30 ms.
        val expected = (0 until 49).map { 0.5 + it * 0.6 }
        val close = result.beats.count { beat -> expected.any { abs(it - beat) < 0.03 } }
        assertTrue("on the beat: $close of ${result.beats.size}: ${result.beats.filter { beat -> expected.none { abs(it - beat) < 0.03 } }}", close >= result.beats.size * 0.9)
        assertTrue(result.locked)
    }

    @Test fun findsTheDownbeatFromTheBass() {
        val result = Beats.track(ArraySource(groove(100.0, 30.0)))
        val first = result.beats[result.downbeat]
        // Bass and kick start each bar of four from 0.5 s.
        val bar = 2.4
        val phase = ((first - 0.5) / bar) - Math.round((first - 0.5) / bar)
        assertEquals(0.0, phase, 0.05)
    }

    @Test fun tapTempoUsesTheMedianGap() {
        assertEquals(120.0, Beats.tapTempo(listOf(0.0, 0.5, 1.0, 1.52, 2.0))!!, 2.0)
    }

    @Test fun findsBreaksBetweenTunes() {
        val first = groove(100.0, 60.0)
        val second = groove(130.0, 60.0)
        val audio = FloatArray(first.size + 4 * SAMPLE_RATE + second.size)
        System.arraycopy(first, 0, audio, 0, first.size)
        System.arraycopy(second, 0, audio, first.size + 4 * SAMPLE_RATE, second.size)
        val halfRate = FloatArray(audio.size / 2) { audio[it * 2] }
        val breaks = Beats.findTuneBreaks(halfRate)
        assertEquals(1, breaks.size)
        assertEquals(62.0, breaks[0], 1.5)
    }

    @Test fun findsDrumsByInstrument() {
        val hits = Drums.detect(ArraySource(groove(100.0, 8.0)))
        val kicks = hits.filter { it.instrument == "kick" }
        val snares = hits.filter { it.instrument == "snare" }
        val hats = hits.filter { it.instrument == "hihat" || it.instrument == "open_hat" || it.instrument == "cymbal" }
        assertTrue("kicks ${kicks.size}", kicks.size in 5..8)
        assertTrue("snares ${snares.size}", snares.size in 4..8)
        assertTrue("hats ${hats.size}", hats.size >= 10)
    }

    @Test fun harmonicPartKeepsTonesAndDropsHits() {
        val rate = 22050
        val tone = FloatArray(rate * 2) { (0.3 * sin(2 * PI * 440.0 * it / rate)).toFloat() }
        val clicks = FloatArray(rate * 2) { if (it % 5000 < 40) 0.9f else 0f }
        fun energy(values: FloatArray) = values.drop(4096).dropLast(4096).sumOf { (it * it).toDouble() }
        val mixed = FloatArray(tone.size) { tone[it] + clicks[it] }
        val kept = com.pmwp.slowdreamer.core.Dsp.harmonic(mixed)
        // Most of the tone survives; the difference from it (the clicks) mostly goes.
        val leftover = FloatArray(kept.size) { kept[it] - tone[it] }
        assertTrue(energy(kept) > energy(tone) * 0.7)
        assertTrue(energy(leftover) < energy(clicks) * 0.5)
    }

    @Test fun drumTabAndMusicXml() {
        val hits = listOf(Drums.Hit(0.0, "kick", 1.0), Drums.Hit(0.5, "snare", 1.0), Drums.Hit(0.25, "hihat", 0.5))
        val beats = (0 until 9).map { it * 0.5 }
        val tab = Drums.toTextGrid(hits, beats)
        assertTrue(tab, tab.contains("Kick     |x---"))
        assertTrue(tab, tab.contains("Hi-hat   |--x-"))
        val xml = Drums.toMusicXml(hits, 120.0)
        assertTrue(xml.contains("<sign>percussion</sign>"))
        assertTrue(xml.contains("<notehead>x</notehead>"))
    }

    @Test fun writesMidiFiles() {
        val bytes = Midi.write(listOf(Midi.Note(0.0, 0.5, 60, 100), Midi.Note(0.5, 1.0, 64, 100)), 120.0)
        assertEquals("MThd", String(bytes, 0, 4))
        assertEquals("MTrk", String(bytes, 14, 4))
        // Ends with the end-of-track event.
        assertEquals(0x2F, bytes[bytes.size - 2].toInt())
    }
}
