package com.pmwp.slowdreamer

import com.pmwp.slowdreamer.core.ArraySource
import com.pmwp.slowdreamer.core.BeatThis
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import kotlin.math.abs

/**
 * The phone's trained beat finder against the Windows one (owner, 17 Nov): a minute of Black Thought's Flex
 * freestyle, its network likelihoods, beats and beat 1, and the spectrogram of two seconds, all saved from the
 * Python code (beat_this_fixture.json).
 */
class BeatThisTest {
    private val fixture = JSONObject(javaClass.classLoader!!.getResource("beat_this_fixture.json").readText())

    private fun doubles(name: String): DoubleArray {
        val array = fixture.getJSONArray(name)
        return DoubleArray(array.length()) { array.getDouble(it) }
    }

    @Test
    fun spectrogramMatchesTorchaudio() {
        val audio = doubles("audio")
        val filters = BeatThis.readFilters(File("src/main/assets/mel_fb_513x128.f32").readBytes())
        val spect = BeatThis.logMel(ArraySource(FloatArray(audio.size) { audio[it].toFloat() }), filters)
        assertEquals(fixture.getInt("spect_frames"), spect.size)
        val rows = fixture.getJSONArray("spect_rows")
        for ((k, frame) in listOf(0, 1, 40, 99).withIndex()) {
            val expected = rows.getJSONArray(k)
            for (m in 0 until 128) assertEquals("frame $frame band $m", expected.getDouble(m), spect[frame][m].toDouble(), 2e-3)
        }
    }

    @Test
    fun beatsMatchTheWindowsFollower() {
        val fine = BeatThis.upsample(doubles("beat"), BeatThis.FPS / BeatThis.NET_FPS)
        val beats = BeatThis.trimSilence(BeatThis.follow(fine), fine, BeatThis.FPS)
        val expected = doubles("beats")
        assertEquals(expected.size, beats.size)
        for (i in expected.indices) assertTrue("beat $i: ${beats[i]} vs ${expected[i]}", abs(beats[i] - expected[i]) < 0.006)
    }

    @Test
    fun beatOneMatches() {
        val beats = doubles("beats")
        assertEquals(fixture.getInt("downbeat"), BeatThis.downbeatIndex(beats, doubles("down"), 4))
    }

    @Test
    fun chunksStitchAsBeatThisDoes() {
        // A fake network that returns each frame's first band as its logit: stitched back, every frame is its own.
        val frames = 4000
        val spect = Array(frames) { f -> FloatArray(128) { if (it == 0) (f % 7 - 3).toFloat() else 0f } }
        val network = object : BeatThis.Network {
            override fun run(spect: FloatArray, frames: Int) = FloatArray(frames) { spect[it * 128] } to FloatArray(frames)
        }
        val (beat, _) = BeatThis.likelihoods(spect, network)
        for (f in 0 until frames) assertEquals(1.0 / (1.0 + Math.exp(-(f % 7 - 3).toDouble())), beat[f], 1e-6)
    }
}

class HalfRateTest {
    @Test
    fun halvesTheRateAsScipyDoes() {
        val fixture = JSONObject(javaClass.classLoader!!.getResource("half_rate_fixture.json").readText())
        val x = fixture.getJSONArray("x")
        val y = fixture.getJSONArray("y")
        val out = BeatThis.halfRate(ArraySource(FloatArray(x.length()) { x.getDouble(it).toFloat() }))
        assertEquals(y.length(), out.size)
        for (i in 50 until y.length() - 50) assertEquals("sample $i", y.getDouble(i), out[i].toDouble(), 2e-4)
    }
}
