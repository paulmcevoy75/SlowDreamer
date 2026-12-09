package com.pmwp.slowdreamer.core

import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt
import kotlin.math.sqrt

/** Drum hits by instrument, and their export. Ported from the Windows drums.py. */
object Drums {
    private const val RATE = Dsp.RATE
    private const val HOP = 256

    class Instrument(val midi: Int, val label: String)

    val INSTRUMENTS = linkedMapOf(
        "kick" to Instrument(36, "Kick"),
        "snare" to Instrument(38, "Snare"),
        "tom" to Instrument(47, "Tom"),
        "hihat" to Instrument(42, "Hi-hat"),
        "open_hat" to Instrument(46, "Open hat"),
        "cymbal" to Instrument(49, "Cymbal"),
    )
    val LANE_ORDER = listOf("cymbal", "open_hat", "hihat", "snare", "tom", "kick")

    class Hit(val time: Double, val instrument: String, val strength: Double)

    /** Drum hits between [start] and [end] seconds, sorted by time. */
    fun detect(source: SampleSource, start: Double = 0.0, end: Double? = null, progress: (Double) -> Unit = {}): List<Hit> {
        val first = (start * SAMPLE_RATE).toInt()
        val last = end?.let { (it * SAMPLE_RATE).toInt() } ?: source.length
        val audio = Dsp.halfRate(source, first, last)
        if (audio.size < RATE / 2) return emptyList()
        progress(0.05)
        val percussive = Dsp.percussive(audio)
        progress(0.7)
        // Each hit is measured from just before it starts, so the window is not aligned.
        val envelope = Dsp.onsetStrength(percussive, HOP, align = false)
        val onsets = Dsp.pickOnsets(envelope, HOP).map { it * HOP }
        progress(0.8)
        val nFft = 2048
        val fft = Fft(nFft)
        val window = Dsp.hann(nFft)
        val peak = percussive.maxOf { abs(it) }.toDouble().takeIf { it > 0 } ?: 1.0
        val hits = ArrayList<Hit>()
        for (sample in onsets) {
            val piece = FloatArray(nFft) { if (sample + it < percussive.size) percussive[sample + it] else 0f }
            val level = piece.maxOf { abs(it) } / peak
            if (level < 0.08) continue
            val re = DoubleArray(nFft) { piece[it] * window[it] }
            val im = DoubleArray(nFft)
            fft.forward(re, im)
            var total = 0.0
            val bands = DoubleArray(4)
            for (k in 0..nFft / 2) {
                val power = re[k] * re[k] + im[k] * im[k]
                total += power
                val hz = k * RATE.toDouble() / nFft
                when {
                    hz < 150 -> bands[0] += power
                    hz < 400 -> bands[1] += power
                    hz < 3000 -> bands[2] += power
                    hz >= 5000 -> bands[3] += power
                }
            }
            if (total <= 0) total = 1.0
            val (low, lowMid, mid, high) = bands.map { it / total }
            val tailStart = sample + nFft
            val tailEnd = minOf(percussive.size, sample + RATE / 3)
            val decay = if (tailEnd > tailStart) {
                rms(percussive, tailStart, tailEnd) / maxOf(rms(piece, 0, nFft), 1e-6)
            } else {
                0.0
            }
            // Several instruments often hit together, so each one is judged separately.
            val names = ArrayList<String>()
            if (low > 0.3) names.add("kick")
            if (high > 0.05 && high > mid) names.add(if (decay > 0.55) "cymbal" else if (decay > 0.3) "open_hat" else "hihat")
            else if (mid > 0.06) names.add("snare")
            else if (lowMid > 0.4) names.add("tom")
            for (name in names.ifEmpty { listOf("snare") }) {
                hits.add(Hit(((sample.toDouble() / RATE + start) * 10000).roundToInt() / 10000.0, name, (level * 1000).roundToInt() / 1000.0))
            }
        }
        progress(1.0)
        return hits
    }

    private fun rms(values: FloatArray, from: Int, to: Int): Double {
        var sum = 0.0
        for (i in from until to) sum += values[i] * values[i]
        return sqrt(sum / maxOf(1, to - from))
    }

    fun toMidiNotes(hits: List<Hit>, start: Double = 0.0, end: Double? = null) =
        hits.filter { it.time >= start && (end == null || it.time < end) }
            .map { Midi.Note(it.time, it.time + 0.08, INSTRUMENTS.getValue(it.instrument).midi, minOf(127, 40 + (it.strength * 87).toInt())) }

    /** Plain drum tab: one row per instrument, sixteenth notes, one line per bar. */
    fun toTextGrid(hits: List<Hit>, beats: List<Double>, perBar: Int = 4, start: Double = 0.0, end: Double? = null): String {
        val grid = beats.filter { it >= start && (end == null || it <= end) }
        if (grid.size < 2) return "No beat grid: run Beat detection first."
        val step = grid.zipWithNext { a, b -> b - a }.sorted()[grid.size / 2 - (if (grid.size % 2 == 0) 1 else 0)].let { it } / 4
        val origin = grid[0]
        val slots = ((grid.last() - origin) / step).roundToInt() + 4
        val rows = LANE_ORDER.associateWith { CharArray(slots) { '-' } }
        for (hit in hits) {
            val slot = ((hit.time - origin) / step).roundToInt()
            if (slot in 0 until slots && (end == null || hit.time < end)) rows.getValue(hit.instrument)[slot] = 'x'
        }
        val lines = ArrayList<String>()
        val bar = perBar * 4
        for (offset in 0 until slots step bar) {
            for (name in LANE_ORDER) {
                val row = rows.getValue(name)
                lines.add(String.format(Locale.US, "%-9s|", INSTRUMENTS.getValue(name).label) + String(row, offset, minOf(bar, slots - offset)) + "|")
            }
            lines.add("")
        }
        return lines.joinToString("\n")
    }

    /** A simple MusicXML percussion part in sixteenth notes, quantised to [bpm]. */
    fun toMusicXml(hits: List<Hit>, bpmIn: Double?, perBar: Int = 4, start: Double = 0.0, end: Double? = null, title: String = "Drums"): String {
        val bpm = bpmIn ?: 120.0
        val step = 60.0 / bpm / 4
        val rows = sortedMapOf<Int, MutableSet<String>>()
        for (hit in hits) {
            if (hit.time < start || (end != null && hit.time >= end)) continue
            rows.getOrPut(((hit.time - start) / step).roundToInt()) { sortedSetOf() }.add(hit.instrument)
        }
        val positions = mapOf("kick" to ("F" to 4), "tom" to ("A" to 4), "snare" to ("C" to 5), "hihat" to ("G" to 5), "open_hat" to ("G" to 5), "cymbal" to ("A" to 5))
        val slotsPerBar = perBar * 4
        val bars = if (rows.isEmpty()) 1 else rows.lastKey() / slotsPerBar + 1
        val out = StringBuilder()
        out.append("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<score-partwise version=\"3.1\">")
        out.append("<work><work-title>").append(escape(title)).append("</work-title></work>")
        out.append("<part-list><score-part id=\"P1\"><part-name>Drums</part-name></score-part></part-list><part id=\"P1\">")
        for (bar in 0 until bars) {
            out.append("<measure number=\"${bar + 1}\">")
            if (bar == 0) {
                out.append("<attributes><divisions>4</divisions><time><beats>$perBar</beats><beat-type>4</beat-type></time>")
                out.append("<clef><sign>percussion</sign></clef></attributes>")
                out.append(String.format(Locale.US, "<sound tempo=\"%.2f\"/>", bpm))
            }
            for (slot in bar * slotsPerBar until (bar + 1) * slotsPerBar) {
                val names = rows[slot]?.toList() ?: emptyList()
                if (names.isEmpty()) out.append("<note><rest/><duration>1</duration><type>16th</type></note>")
                for ((index, name) in names.withIndex()) {
                    val (stepName, octave) = positions.getValue(name)
                    val chord = if (index > 0) "<chord/>" else ""
                    val head = if (name in setOf("hihat", "open_hat", "cymbal")) "<notehead>x</notehead>" else ""
                    out.append("<note>$chord<unpitched><display-step>$stepName</display-step><display-octave>$octave</display-octave></unpitched>")
                    out.append("<duration>1</duration><type>16th</type>$head</note>")
                }
            }
            out.append("</measure>")
        }
        out.append("</part></score-partwise>")
        return out.toString()
    }

    private fun escape(text: String) = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
}

/** Standard MIDI files, without extra libraries. */
object Midi {
    private const val TICKS_PER_BEAT = 480

    class Note(val start: Double, val end: Double, val midi: Int, val velocity: Int)

    private fun variableLength(input: Int): ByteArray {
        var value = input
        val bytes = ArrayList<Byte>()
        bytes.add((value and 0x7F).toByte())
        value = value shr 7
        while (value != 0) {
            bytes.add(0, ((value and 0x7F) or 0x80).toByte())
            value = value shr 7
        }
        return bytes.toByteArray()
    }

    fun write(notes: List<Note>, bpmIn: Double?, channel: Int = 0, perBar: Int = 4): ByteArray {
        val bpm = bpmIn ?: 120.0
        val ticksPerSecond = TICKS_PER_BEAT * bpm / 60.0
        val origin = notes.minOfOrNull { it.start } ?: 0.0
        class Event(val tick: Int, val order: Int, val bytes: ByteArray)
        val events = ArrayList<Event>()
        for (note in notes) {
            val on = ((note.start - origin) * ticksPerSecond).roundToInt()
            val off = maxOf(on + 1, ((note.end - origin) * ticksPerSecond).roundToInt())
            events.add(Event(on, 1, byteArrayOf((0x90 or channel).toByte(), note.midi.toByte(), note.velocity.coerceIn(1, 127).toByte())))
            events.add(Event(off, 0, byteArrayOf((0x80 or channel).toByte(), note.midi.toByte(), 0)))
        }
        events.sortWith(compareBy({ it.tick }, { it.order }))
        val track = java.io.ByteArrayOutputStream()
        val tempo = (60_000_000 / bpm).toInt()
        track.write(variableLength(0))
        track.write(byteArrayOf(0xFF.toByte(), 0x51, 0x03, (tempo shr 16).toByte(), (tempo shr 8).toByte(), tempo.toByte()))
        track.write(variableLength(0))
        track.write(byteArrayOf(0xFF.toByte(), 0x58, 0x04, perBar.toByte(), 2, 24, 8))
        var position = 0
        for (event in events) {
            track.write(variableLength(event.tick - position))
            track.write(event.bytes)
            position = event.tick
        }
        track.write(variableLength(0))
        track.write(byteArrayOf(0xFF.toByte(), 0x2F, 0x00))
        val body = track.toByteArray()
        val out = java.io.ByteArrayOutputStream()
        val header = java.nio.ByteBuffer.allocate(14).put("MThd".toByteArray()).putInt(6).putShort(0).putShort(1).putShort(TICKS_PER_BEAT.toShort())
        out.write(header.array())
        out.write("MTrk".toByteArray())
        out.write(java.nio.ByteBuffer.allocate(4).putInt(body.size).array())
        out.write(body)
        return out.toByteArray()
    }
}
