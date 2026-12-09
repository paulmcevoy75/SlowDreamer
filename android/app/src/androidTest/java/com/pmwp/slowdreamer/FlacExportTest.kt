package com.pmwp.slowdreamer

import android.media.MediaExtractor
import android.media.MediaFormat
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.pmwp.slowdreamer.core.ArraySource
import com.pmwp.slowdreamer.core.Exporter
import com.pmwp.slowdreamer.core.SAMPLE_RATE
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import kotlin.math.PI
import kotlin.math.sin

@RunWith(AndroidJUnit4::class)
class FlacExportTest {
    @Test
    fun aFlacFileOpensAndLastsTheRightTime() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val samples = FloatArray(SAMPLE_RATE * 3) { (0.4 * sin(2 * PI * 330.0 * it / SAMPLE_RATE)).toFloat() }
        val out = File(context.cacheDir, "test.flac")
        Exporter.renderFlac(ArraySource(samples), Exporter.Request(0.0, 2.0, 1, 1.0, 0.0), out) {}
        assertEquals("fLaC", String(out.readBytes().copyOf(4)))
        val extractor = MediaExtractor()
        extractor.setDataSource(out.absolutePath)
        assertEquals(1, extractor.trackCount)
        extractor.selectTrack(0)
        val format = extractor.getTrackFormat(0)
        assertEquals("audio/raw", format.getString(MediaFormat.KEY_MIME))  // Android reads a FLAC file as already decoded sound
        assertEquals(SAMPLE_RATE, format.getInteger(MediaFormat.KEY_SAMPLE_RATE))
        var last = 0L
        var frames = 0
        do {
            last = maxOf(last, extractor.sampleTime)
            frames++
        } while (extractor.advance())
        assertTrue("$frames frames, last at $last us", frames > 10 && last in 1_700_000L..2_100_000L)
        out.delete()
    }
}
