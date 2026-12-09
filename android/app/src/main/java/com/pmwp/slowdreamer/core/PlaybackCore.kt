package com.pmwp.slowdreamer.core

import kotlin.math.PI
import kotlin.math.exp
import kotlin.math.pow
import kotlin.math.sin

const val SAMPLE_RATE = 44100

/**
 * The sound-making part of the engine, without any Android audio: instant speed
 * and pitch, trim and gap-free loops. [fill] is called by the audio thread (or a
 * test, or the export). Not thread safe; [AudioEngine] holds the lock.
 */
class PlaybackCore {
    var source: SampleSource? = null
        private set
    var speed = 1.0
        set(value) { field = value.coerceIn(0.05, 3.0) }
    var pitchSemitones = 0.0
    var loopStart: Double? = null
    var loopEnd: Double? = null
    var trimStart = 0.0
        private set
    var trimEnd: Double? = null
        private set
    var durationSeconds = 0.0
        private set
    var playing = false
    var ending = false
        private set

    private val vocoder = PhaseVocoder()
    private var buffer = FloatArray(16384)
    private var bufferLength = 0
    private var read = 0.0
    private var audible = 0.0

    private var clickTimes: DoubleArray? = null
    private var clickBars: Set<Int> = emptySet()
    private var clickTail = FloatArray(0)
    private var clickTailAt = 0
    private val clickLow = clickSound(1000.0)
    private val clickHigh = clickSound(1800.0)

    val positionSeconds get() = audible / SAMPLE_RATE

    fun load(samples: SampleSource?) {
        source = samples
        durationSeconds = (samples?.length ?: 0) / SAMPLE_RATE.toDouble()
        trimStart = 0.0
        trimEnd = null
        loopStart = null
        loopEnd = null
        clickTimes = null
        resetTo(0.0)
    }

    fun setClicks(beats: List<Double>?, bars: Set<Int> = emptySet()) {
        clickTimes = if (beats.isNullOrEmpty()) null else DoubleArray(beats.size) { beats[it] * SAMPLE_RATE }
        clickBars = bars
        clickTail = FloatArray(0)
        clickTailAt = 0
    }

    private fun trimEndSeconds() = trimEnd ?: durationSeconds

    private fun loopSamples(): Pair<Double, Double>? {
        val start = (loopStart ?: return null) * SAMPLE_RATE
        val end = (loopEnd ?: return null) * SAMPLE_RATE
        val valid = trimStart * SAMPLE_RATE <= start && start < end && end <= trimEndSeconds() * SAMPLE_RATE
        return if (valid) start to end else null
    }

    fun setTrim(start: Double, end: Double?) {
        trimStart = start.coerceIn(0.0, durationSeconds)
        trimEnd = if (end == null) durationSeconds else end.coerceIn(trimStart, durationSeconds)
        if (audible < trimStart * SAMPLE_RATE || audible > trimEndSeconds() * SAMPLE_RATE) {
            resetTo(trimStart * SAMPLE_RATE)
        }
    }

    /** Called when playing starts: go back to the start if it had reached the end. */
    fun prepareToPlay() {
        val lo = trimStart * SAMPLE_RATE
        val hi = trimEndSeconds() * SAMPLE_RATE
        if (ending || audible < lo || audible >= hi) resetTo(lo)
    }

    fun seek(seconds: Double) {
        var target = seconds.coerceIn(trimStart, maxOf(trimStart, trimEndSeconds()))
        val start = loopStart
        val end = loopEnd
        if (start != null && end != null && (target < start || target >= end)) target = start
        if (playing) {
            // Let what is already sounding fade out instead of cutting it.
            vocoder.restartPhase(target * SAMPLE_RATE)
            bufferLength = 0
            read = 0.0
            audible = target * SAMPLE_RATE
            ending = false
        } else {
            resetTo(target * SAMPLE_RATE)
        }
    }

    private fun resetTo(sample: Double) {
        vocoder.reset(sample)
        bufferLength = 0
        read = 0.0
        audible = sample
        ending = false
    }

    /** Writes [frames] samples. Returns true when the song reached its end during this call. */
    fun fill(out: FloatArray, frames: Int): Boolean {
        val src = source
        if (!playing || src == null) {
            out.fill(0f, 0, frames)
            return false
        }
        val pitchFactor = 2.0.pow(pitchSemitones / 12.0)
        val rate = speed / pitchFactor
        val loop = loopSamples()
        val hi = trimEndSeconds() * SAMPLE_RATE
        // Synthesise stretched audio, then resample it by the pitch factor.
        val needed = read + frames * pitchFactor + 2
        while (bufferLength < needed && !ending) {
            if (loop != null && vocoder.position >= loop.second) {
                vocoder.restartPhase(loop.first)
            } else if (loop == null && vocoder.position >= hi) {
                ending = true
                break
            }
            if (bufferLength + vocoder.hop > buffer.size) buffer = buffer.copyOf(buffer.size * 2)
            vocoder.nextBlock(src, rate, buffer, bufferLength)
            bufferLength += vocoder.hop
        }
        val available = ((bufferLength - 1 - read) / pitchFactor).toInt()
        val count = available.coerceIn(0, frames)
        for (i in 0 until count) {
            val position = read + i * pitchFactor
            val index = position.toInt()
            val fraction = (position - index).toFloat()
            out[i] = buffer[index] * (1f - fraction) + buffer[index + 1] * fraction
        }
        if (count > 0) {
            read += count * pitchFactor
            val consumed = read.toInt()
            System.arraycopy(buffer, consumed, buffer, 0, bufferLength - consumed)
            bufferLength -= consumed
            read -= consumed
            addClicks(out, count, audible)
            audible += count * speed
            if (loop != null && audible >= loop.second) audible = loop.first + (audible - loop.second)
            audible = minOf(audible, hi)
        }
        out.fill(0f, count, frames)
        if (count < frames && ending) {
            playing = false
            return true
        }
        return false
    }

    private fun addClicks(out: FloatArray, count: Int, startSample: Double) {
        var at = 0
        while (clickTailAt < clickTail.size && at < count) out[at++] += clickTail[clickTailAt++]
        val times = clickTimes ?: return
        val stopSample = startSample + count * speed
        var index = lowerBound(times, startSample)
        while (index < times.size && times[index] < stopSample) {
            val sound = if (index in clickBars) clickHigh else clickLow
            val offset = ((times[index] - startSample) / speed).toInt()
            val used = minOf(sound.size, count - offset)
            for (i in 0 until used) out[offset + i] += sound[i]
            if (used < sound.size) {
                clickTail = sound
                clickTailAt = used
            }
            index++
        }
    }

    private fun lowerBound(values: DoubleArray, target: Double): Int {
        var lo = 0
        var hi = values.size
        while (lo < hi) {
            val mid = (lo + hi) ushr 1
            if (values[mid] < target) lo = mid + 1 else hi = mid
        }
        return lo
    }

    private fun clickSound(frequency: Double): FloatArray {
        val length = (SAMPLE_RATE * 0.04).toInt()
        return FloatArray(length) {
            val t = it / SAMPLE_RATE.toDouble()
            (0.6 * sin(2 * PI * frequency * t) * exp(-t * 90)).toFloat()
        }
    }
}
