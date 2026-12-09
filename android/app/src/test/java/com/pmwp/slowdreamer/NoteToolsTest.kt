package com.pmwp.slowdreamer

import com.pmwp.slowdreamer.core.BasicPitch
import com.pmwp.slowdreamer.core.NoteEvent
import com.pmwp.slowdreamer.core.NoteTools
import com.pmwp.slowdreamer.core.Section
import com.pmwp.slowdreamer.core.Track
import com.pmwp.slowdreamer.core.barIndexes
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.sin

class NoteToolsTest {
    private fun note(start: Double, end: Double, midi: Int, loudness: Double = 0.1, cents: Double = 0.0) =
        NoteEvent(start, end, midi, 0.8, loudness, 0.0, cents)

    @Test fun namesNotes() {
        assertEquals("C4", NoteTools.midiName(60))
        assertEquals("A4", NoteTools.midiName(69))
        assertEquals("A0", NoteTools.midiName(21))
    }

    @Test fun guessesKeys() {
        val gMajor = listOf(67, 71, 74, 66, 69, 72, 64, 67).mapIndexed { i, m -> note(i.toDouble(), i + 0.9, m) }
        assertEquals(1, NoteTools.guessKey(gMajor))
        val fMajor = listOf(65, 69, 72, 70, 67, 64, 65).mapIndexed { i, m -> note(i.toDouble(), i + 0.9, m) }
        assertEquals(-1, NoteTools.guessKey(fMajor))
    }

    @Test fun spellsNotesForTheKey() {
        assertEquals(28 to null, NoteTools.spell(60, 0))
        // F# in G major needs no sign; in C major it is a sharp.
        assertEquals(31 to null, NoteTools.spell(66, 1))
        assertEquals(31 to NoteTools.SHARP, NoteTools.spell(66, 0))
        // Bb in F major is in the key; B natural there needs a natural sign.
        assertEquals(34 to null, NoteTools.spell(70, -1))
        assertEquals(34 to NoteTools.NATURAL, NoteTools.spell(71, -1))
        // Outside the key, sharp keys spell upward and flat keys downward.
        assertEquals(33 to NoteTools.SHARP, NoteTools.spell(70, 0))
        assertEquals(34 to null, NoteTools.spell(70, -2))
        assertEquals(32 to NoteTools.FLAT, NoteTools.spell(66, -1))
    }

    @Test fun joinsHeldNotes() {
        val merged = NoteTools.mergeHeld(listOf(note(0.0, 1.0, 60), note(1.03, 2.0, 60), note(3.0, 4.0, 60)))
        assertEquals(2, merged.size)
        assertEquals(2.0, merged[0].end, 1e-9)
    }

    @Test fun findsTheRecordingsTuning() {
        val sharp = (0 until 20).map { note(it.toDouble(), it + 0.5, 60 + it % 5, cents = 18.0 + (it % 3)) }
        val (cents, reliable) = NoteTools.tuningReference(sharp)
        assertEquals(19.0, cents, 1.0)
        assertTrue(reliable)
        assertEquals(0.0, NoteTools.tuningReference(sharp.take(3)).first, 1e-9)
    }

    @Test fun filtersRemoveOnlySilenceWhenOff() {
        val events = listOf(note(0.0, 1.0, 60, loudness = 0.5), note(0.0, 1.0, 72, loudness = 0.0001))
        assertEquals(1, NoteTools.filterNotes(events).size)
        val octave = listOf(note(0.0, 1.0, 48, loudness = 0.5), note(0.0, 1.0, 60, loudness = 0.3))
        assertEquals(2, NoteTools.filterNotes(octave).size)
        assertEquals(1, NoteTools.filterNotes(octave, NoteTools.Filters(on = true)).size)
    }

    @Test fun measuresCents() {
        val rate = 44100
        val sharpA = FloatArray(rate / 2) { (0.5 * sin(2 * PI * 445.0 * it / rate)).toFloat() }
        assertEquals(19.6, NoteTools.measureCents(sharpA, rate, 69), 2.0)
    }

    @Test fun basicPitchWindowsCoverTheAudio() {
        val windows = BasicPitch.windows(FloatArray(22050 * 5))
        assertTrue(windows.size * BasicPitch.STEP >= 22050 * 5)
        assertEquals(BasicPitch.WINDOW, windows[0].size)
    }

    @Test fun basicPitchTurnsActivationsIntoNotes() {
        // One clear note at C4 from frame 20 to 60.
        val frames = Array(100) { t -> FloatArray(88) { p -> if (p == 39 && t in 20 until 60) 0.9f else 0f } }
        val onsets = Array(100) { t -> FloatArray(88) { p -> if (p == 39 && t == 20) 0.9f else 0f } }
        val notes = BasicPitch.notes(frames, onsets, 0.3f, 0.2f, BasicPitch.minimumFrames(50.0))
        assertEquals(1, notes.size)
        assertEquals(60, notes[0].midi)
        assertEquals(20, notes[0].startFrame)
        assertEquals(60, notes[0].endFrame)
    }

    @Test fun barsFollowTheDownbeatAndEachTune() {
        val beats = (0 until 16).map { it * 0.5 }
        assertEquals(setOf(1, 5, 9, 13), barIndexes(beats, 4, 1))
        val tunes = listOf(Section(0.0, 4.0, downbeat = 0), Section(4.0, 8.0, downbeat = 2))
        assertEquals(setOf(0, 4, 10, 14), barIndexes(beats, 4, 0, tunes))
    }

    @Test fun tracksSaveInTheWindowsFormat() {
        val track = Track(name = "Song", speed = 0.75, loopStart = 1.0, loopEnd = 2.0, beats = listOf(0.5, 1.0))
        track.markers.add(com.pmwp.slowdreamer.core.Marker(3.0, "Verse"))
        val json = track.toJson()
        assertEquals(0.75, json.getDouble("speed"), 1e-9)
        assertTrue(json.has("loop_start"))
        val back = Track.fromJson(JSONObject(json.toString()))
        assertEquals("Verse", back.markers[0].label)
        assertEquals(listOf(0.5, 1.0), back.beats)
        assertNull(Track.fromJson(JSONObject("{\"loop_start\": null}")).loopStart)
        assertFalse(back.tuningChecked)
    }
}
