package com.pmwp.slowdreamer.core

import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.ln
import kotlin.math.log10
import kotlin.math.max
import kotlin.math.pow
import kotlin.math.sqrt

/**
 * The few librosa pieces the beat and drum finders need, rebuilt in Kotlin:
 * spectrograms, onset strength, peak picking and percussive separation.
 */
object Dsp {
    const val RATE = 22050

    /** Reads mono audio at 44.1 kHz and halves the rate, smoothing first. */
    fun halfRate(source: SampleSource, startSample: Int = 0, endSample: Int = source.length): FloatArray {
        val count = maxOf(0, endSample - startSample)
        val full = FloatArray(count)
        source.read(startSample, full, count)
        return FloatArray(count / 2) { i ->
            val j = i * 2
            0.25f * full[maxOf(0, j - 1)] + 0.5f * full[j] + 0.25f * full[minOf(count - 1, j + 1)]
        }
    }

    fun hann(n: Int) = DoubleArray(n) { 0.5 - 0.5 * cos(2 * PI * it / n) }

    /** Magnitude spectrogram, frames centred like librosa: [frame][bin]. */
    fun magnitudes(audio: FloatArray, nFft: Int, hop: Int): Array<DoubleArray> {
        val fft = Fft(nFft)
        val window = hann(nFft)
        val frames = 1 + audio.size / hop
        val re = DoubleArray(nFft)
        val im = DoubleArray(nFft)
        return Array(frames) { f ->
            val start = f * hop - nFft / 2
            for (i in 0 until nFft) {
                val index = start + i
                // librosa pads by reflection; zeros are close enough at the very ends.
                re[i] = if (index in audio.indices) audio[index] * window[i] else 0.0
                im[i] = 0.0
            }
            fft.forward(re, im)
            DoubleArray(nFft / 2 + 1) { k -> sqrt(re[k] * re[k] + im[k] * im[k]) }
        }
    }

    private fun hzToMel(hz: Double) = 2595.0 * log10(1.0 + hz / 700.0)

    private fun melToHz(mel: Double) = 700.0 * (10.0.pow(mel / 2595.0) - 1.0)

    /** Triangular mel filters: [band][bin]. */
    fun melFilters(nFft: Int, bands: Int, rate: Int = RATE): Array<DoubleArray> {
        val bins = nFft / 2 + 1
        val top = hzToMel(rate / 2.0)
        val edges = DoubleArray(bands + 2) { melToHz(top * it / (bands + 1)) }
        return Array(bands) { b ->
            DoubleArray(bins) { k ->
                val hz = k * rate.toDouble() / nFft
                val rising = (hz - edges[b]) / (edges[b + 1] - edges[b])
                val falling = (edges[b + 2] - hz) / (edges[b + 2] - edges[b + 1])
                max(0.0, minOf(rising, falling)) * 2.0 / (edges[b + 2] - edges[b])
            }
        }
    }

    /** librosa.onset.onset_strength: rises in loudness across mel bands, one value per hop. */
    fun onsetStrength(audio: FloatArray, hop: Int, nFft: Int = 2048, bands: Int = 64, align: Boolean = true): DoubleArray {
        val spectrum = magnitudes(audio, nFft, hop)
        val filters = melFilters(nFft, bands)
        val decibels = Array(spectrum.size) { f ->
            DoubleArray(bands) { b ->
                var power = 0.0
                val filter = filters[b]
                val row = spectrum[f]
                for (k in row.indices) if (filter[k] > 0) power += filter[k] * row[k] * row[k]
                10 * log10(max(power, 1e-10))
            }
        }
        val peak = decibels.maxOfOrNull { row -> row.max() } ?: 0.0
        for (row in decibels) for (b in row.indices) row[b] = max(row[b], peak - 80.0)
        // Report each rise where the sound starts, not where the window's edge first reaches it.
        // A Hann window only notices a sound near its middle, so the delay is a quarter of the window.
        val shift = if (align) nFft / (4 * hop) else 0
        return DoubleArray(spectrum.size) { index ->
            val f = index - shift
            if (f < 1) 0.0 else (0 until bands).sumOf { max(0.0, decibels[f][it] - decibels[f - 1][it]) } / bands
        }
    }

    /** librosa.util.peak_pick, with librosa.onset.onset_detect's defaults. */
    fun pickOnsets(envelope: DoubleArray, hop: Int): IntArray {
        if (envelope.isEmpty()) return IntArray(0)
        val low = envelope.min()
        val range = envelope.max() - low
        if (range <= 0) return IntArray(0)
        val normal = DoubleArray(envelope.size) { (envelope[it] - low) / range }
        val perSecond = RATE.toDouble() / hop
        val preMax = (0.03 * perSecond).toInt()
        val postMax = 1
        val preAvg = (0.10 * perSecond).toInt()
        val postAvg = (0.10 * perSecond).toInt() + 1
        val wait = (0.03 * perSecond).toInt()
        val delta = 0.07
        val peaks = ArrayList<Int>()
        var last = -wait - 1
        for (i in normal.indices) {
            val from = maxOf(0, i - preMax)
            val to = minOf(normal.size, i + postMax)
            var biggest = normal[from]
            for (j in from until to) biggest = max(biggest, normal[j])
            if (normal[i] < biggest) continue
            val avgFrom = maxOf(0, i - preAvg)
            val avgTo = minOf(normal.size, i + postAvg)
            var sum = 0.0
            for (j in avgFrom until avgTo) sum += normal[j]
            if (normal[i] < sum / (avgTo - avgFrom) + delta) continue
            if (i - last <= wait) continue
            peaks.add(i)
            last = i
        }
        return peaks.toIntArray()
    }

    /**
     * The percussive part of the audio (librosa.effects.percussive): spread-out
     * frequencies are kept, steady tones are removed by median filtering.
     */
    fun percussive(audio: FloatArray, margin: Double = 3.0) = separate(audio, keepPercussive = true, margin = margin)

    /** The tuned part of the audio (librosa.effects.harmonic), with drums and other hits removed. */
    fun harmonic(audio: FloatArray, margin: Double = 1.0) = separate(audio, keepPercussive = false, margin = margin)

    private fun separate(audio: FloatArray, keepPercussive: Boolean, margin: Double, nFft: Int = 2048, hop: Int = 512): FloatArray {
        val fft = Fft(nFft)
        val window = hann(nFft)
        val frames = 1 + audio.size / hop
        val bins = nFft / 2 + 1
        val re = Array(frames) { DoubleArray(nFft) }
        val im = Array(frames) { DoubleArray(nFft) }
        val magnitude = Array(frames) { DoubleArray(bins) }
        for (f in 0 until frames) {
            val start = f * hop - nFft / 2
            for (i in 0 until nFft) {
                val index = start + i
                re[f][i] = if (index in audio.indices) audio[index] * window[i] else 0.0
            }
            fft.forward(re[f], im[f])
            for (k in 0 until bins) magnitude[f][k] = sqrt(re[f][k] * re[f][k] + im[f][k] * im[f][k])
        }
        val half = 15
        val harmonic = Array(frames) { DoubleArray(bins) }
        val percussive = Array(frames) { DoubleArray(bins) }
        val buffer = DoubleArray(2 * half + 1)
        for (k in 0 until bins) {
            for (f in 0 until frames) {
                var n = 0
                for (g in maxOf(0, f - half)..minOf(frames - 1, f + half)) buffer[n++] = magnitude[g][k]
                harmonic[f][k] = median(buffer, n)
            }
        }
        for (f in 0 until frames) {
            for (k in 0 until bins) {
                var n = 0
                for (j in maxOf(0, k - half)..minOf(bins - 1, k + half)) buffer[n++] = magnitude[f][j]
                percussive[f][k] = median(buffer, n)
            }
        }
        val out = DoubleArray(audio.size + nFft)
        val norm = DoubleArray(audio.size + nFft)
        for (f in 0 until frames) {
            for (k in 0 until bins) {
                val kept = if (keepPercussive) percussive[f][k] else harmonic[f][k]
                val other = if (keepPercussive) harmonic[f][k] else percussive[f][k]
                val p = kept * kept
                val h = (other * margin).let { it * it }
                val mask = if (p + h > 0) p / (p + h) else 0.0
                re[f][k] *= mask
                im[f][k] *= mask
                if (k in 1 until nFft / 2) {
                    re[f][nFft - k] = re[f][k]
                    im[f][nFft - k] = -im[f][k]
                }
            }
            fft.inverse(re[f], im[f])
            val start = f * hop
            for (i in 0 until nFft) {
                out[start + i] += re[f][i] * window[i]
                norm[start + i] += window[i] * window[i]
            }
        }
        return FloatArray(audio.size) { i ->
            val j = i + nFft / 2
            if (norm[j] > 1e-8) (out[j] / norm[j]).toFloat() else 0f
        }
    }

    private fun median(values: DoubleArray, count: Int): Double {
        val sorted = values.copyOf(count)
        sorted.sort()
        return if (count % 2 == 1) sorted[count / 2] else (sorted[count / 2 - 1] + sorted[count / 2]) / 2
    }

    /** Tempo estimates from the onset envelope's autocorrelation, favouring tempos near [startBpm]. */
    fun tempoScores(envelope: DoubleArray, hop: Int, startBpm: Double, stdOctaves: Double, maxBpm: Double = 320.0): DoubleArray {
        val perSecond = RATE.toDouble() / hop
        val lags = minOf(envelope.size, (8 * perSecond).toInt())
        val mean = envelope.average()
        val centred = DoubleArray(envelope.size) { envelope[it] - mean }
        val scores = DoubleArray(lags)
        for (lag in 1 until lags) {
            var sum = 0.0
            for (i in 0 until centred.size - lag) sum += centred[i] * centred[i + lag]
            val bpm = 60.0 * perSecond / lag
            if (bpm > maxBpm) continue
            val octaves = ln(bpm / startBpm) / ln(2.0)
            scores[lag] = sum * exp(-0.5 * (octaves / stdOctaves).pow(2))
        }
        return scores
    }

    fun estimateTempo(envelope: DoubleArray, hop: Int, startBpm: Double = 120.0, stdOctaves: Double = 1.0): Double {
        val scores = tempoScores(envelope, hop, startBpm, stdOctaves)
        var best = 1
        for (lag in 1 until scores.size) if (scores[lag] > scores[best]) best = lag
        return 60.0 * RATE / hop / best
    }
}
