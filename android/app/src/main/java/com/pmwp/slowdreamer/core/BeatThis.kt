package com.pmwp.slowdreamer.core

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.floor
import kotlin.math.hypot
import kotlin.math.ln
import kotlin.math.ln1p
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.math.sqrt

/**
 * The beat over a whole track, as the Windows app finds it (owner, 17 Nov: the phone gets the trained beat finder).
 *
 * 1. A trained network (Beat This!, Foscarin, Schlüter and Widmer, JKU Linz 2024, MIT licence), run with ONNX
 *    Runtime, says 50 times a second how likely a beat and a downbeat are. Its input is a log mel spectrogram made
 *    here exactly as torchaudio makes it (checked against it: equal to 0.00003).
 * 2. A port of the Windows follower (beat_track.py `follow`): the most likely steady chain of beats, the tempo
 *    drifting at most 4% a beat, so it can't slip a beat where the network is unsure.
 * 3. Bars from the downbeat likelihood (`downbeat_index`); the player then taps beat 1 to be sure.
 *
 * The network itself is in [Network] so the follower can be unit-tested on the computer.
 */
object BeatThis {
    const val NET_RATE = 22050
    const val NET_FPS = 50
    const val FPS = 100
    private const val N_FFT = 1024
    private const val HOP = 441
    private const val MELS = 128
    private const val CHUNK = 1500
    private const val BORDER = 6
    private const val MIN_BPM = 40.0
    private const val MAX_BPM = 400.0
    private const val DRIFT = 0.04
    private const val HIT = 3.0
    private const val MISS = 0.4
    private const val CLEAR_LEVEL = 0.6

    /** Runs the trained network on one chunk: (1, CHUNK, MELS) log mel frames in, beat and downbeat logits out. */
    interface Network {
        fun run(spect: FloatArray, frames: Int): Pair<FloatArray, FloatArray>
    }

    /** The log mel spectrogram, as torchaudio's MelSpectrogram (centred, reflect-padded, Hann, power 1, slaney) then log1p(1000x). */
    fun logMel(source: SampleSource, filters: FloatArray, report: ((Double) -> Unit)? = null): Array<FloatArray> {
        val length = source.length
        val count = 1 + length / HOP
        val fft = Fft(N_FFT)
        val window = DoubleArray(N_FFT) { 0.5 - 0.5 * cos(2 * PI * it / N_FFT) }
        val scale = 1.0 / sqrt(N_FFT.toDouble())
        val buffer = FloatArray(N_FFT)
        val re = DoubleArray(N_FFT)
        val im = DoubleArray(N_FFT)
        val magnitude = DoubleArray(N_FFT / 2 + 1)
        val out = Array(count) { FloatArray(MELS) }
        for (frame in 0 until count) {
            val start = frame * HOP - N_FFT / 2
            readReflected(source, start, buffer)
            for (i in 0 until N_FFT) { re[i] = buffer[i] * window[i]; im[i] = 0.0 }
            fft.forward(re, im)
            for (k in 0..N_FFT / 2) magnitude[k] = hypot(re[k], im[k]) * scale
            val row = out[frame]
            for (m in 0 until MELS) {
                var sum = 0.0
                for (k in 0..N_FFT / 2) sum += magnitude[k] * filters[k * MELS + m]
                row[m] = ln1p(1000.0 * sum).toFloat()
            }
            if (report != null && frame % 2000 == 0) report(frame.toDouble() / count)
        }
        return out
    }

    /** Samples [start, start + N_FFT) with the ends mirrored, as torch's reflect padding does. */
    private fun readReflected(source: SampleSource, start: Int, dest: FloatArray) {
        val length = source.length
        if (start >= 0 && start + dest.size <= length) {
            source.read(start, dest, dest.size)
            return
        }
        val one = FloatArray(1)
        for (i in dest.indices) {
            var index = start + i
            if (length <= 1) { index = 0 } else {
                while (index < 0 || index >= length) {
                    if (index < 0) index = -index
                    if (index >= length) index = 2 * (length - 1) - index
                }
            }
            source.read(index, one, 1)
            dest[i] = one[0]
        }
    }

    /** Beat and downbeat likelihoods (0 to 1) at NET_FPS: the network over 30-second chunks that overlap a little, as Beat This! does. */
    fun likelihoods(spect: Array<FloatArray>, network: Network, report: ((Double) -> Unit)? = null): Pair<DoubleArray, DoubleArray> {
        val total = spect.size
        val beat = DoubleArray(total)
        val down = DoubleArray(total)
        val starts = ArrayList<Int>()
        var s = -BORDER
        while (s < total - BORDER) { starts.add(s); s += CHUNK - 2 * BORDER }
        if (total > CHUNK - 2 * BORDER) starts[starts.size - 1] = total - (CHUNK - BORDER)
        // The first chunk wins where two overlap (keep_first): so the later ones go in first.
        for ((done, start) in starts.reversed().withIndex()) {
            val lo = max(start, 0)
            val hi = min(start + CHUNK, total)
            val padLeft = max(0, -start)
            val used = padLeft + (hi - lo) + max(0, min(BORDER, start + CHUNK - total))  // zero frames at either end, as Beat This! pads
            val input = FloatArray(used * MELS)
            for (f in lo until hi) System.arraycopy(spect[f], 0, input, (f - lo + padLeft) * MELS, MELS)
            val (b, d) = network.run(input, used)
            for (i in BORDER until used - BORDER) {
                val frame = start + i
                if (frame in 0 until total) {
                    beat[frame] = 1.0 / (1.0 + exp(-b[i].toDouble()))
                    down[frame] = 1.0 / (1.0 + exp(-d[i].toDouble()))
                }
            }
            report?.invoke((done + 1).toDouble() / starts.size)
        }
        return beat to down
    }

    fun upsample(values: DoubleArray, factor: Int): DoubleArray {
        val n = values.size
        return DoubleArray(n * factor) { i ->
            val x = i.toDouble() / factor
            val a = min(n - 1, floor(x).toInt())
            val b = min(n - 1, a + 1)
            values[a] + (values[b] - values[a]) * (x - a)
        }
    }

    /** 1 on each of the network's own beat peaks, fading over a frame or two (beat_track.beat_peaks). */
    fun beatPeaks(a: DoubleArray, fps: Int): DoubleArray {
        val half = max(1, Math.rint(0.035 * fps).toInt())
        val n = a.size
        val peaks = ArrayList<Int>()
        for (i in 0 until n) {
            var biggest = Double.NEGATIVE_INFINITY
            for (j in i - half..i + half) biggest = max(biggest, a[j.coerceIn(0, n - 1)])
            if (a[i] >= biggest && a[i] > 0.5) peaks.add(i)
        }
        val keep = ArrayList<Int>()
        var group = ArrayList<Int>()
        for (f in peaks) {
            if (group.isNotEmpty() && f - group.last() > 1) { keep.add(group[group.size / 2]); group = ArrayList() }
            group.add(f)
        }
        if (group.isNotEmpty()) keep.add(group[group.size / 2])
        val spread = DoubleArray(n)
        val width = max(1.0, 0.012 * fps)
        for (f in keep) {
            val lo = max(0, f - 3 * width.toInt() - 1)
            val hi = min(n, f + 3 * width.toInt() + 2)
            for (x in lo until hi) spread[x] = max(spread[x], exp(-0.5 * ((x - f) / width) * ((x - f) / width)))
        }
        return spread
    }

    /** How clearly beats are heard around each frame: the mean of the top fifth over 4 seconds (beat_track.local_level). */
    fun localLevel(a: DoubleArray, fps: Int, seconds: Double = 4.0): DoubleArray {
        val width = max(1, (seconds * fps).toInt())
        val hop = max(1, fps / 4)
        val centres = (a.indices step hop).toList()
        val values = centres.map { c ->
            val window = a.copyOfRange(max(0, c - width / 2), min(a.size, c + width / 2 + 1)).sortedArray()
            val top = max(1, window.size / 5)
            window.copyOfRange(window.size - top, window.size).average()
        }
        return DoubleArray(a.size) { i ->
            val k = i / hop
            if (k >= centres.size - 1) values.last() else values[k] + (values[k + 1] - values[k]) * (i - centres[k]).toDouble() / hop
        }
    }

    /** Beat times in seconds: the most likely steady chain through the likelihoods at [fps] (beat_track.follow, no taps). */
    fun follow(prob: DoubleArray, fps: Int = FPS): DoubleArray {
        val frames = prob.size
        if (frames < 4) return DoubleArray(0)
        val a = DoubleArray(frames) { prob[it].coerceIn(1e-6, 1 - 1e-6) }
        val periods = (floor(60.0 * fps / MAX_BPM).toInt()..ceil(60.0 * fps / MIN_BPM).toInt()).toList().toIntArray()
        val count = periods.size
        val starts = IntArray(count)
        for (p in 1 until count) starts[p] = starts[p - 1] + periods[p - 1]
        val ends = IntArray(count) { starts[it] + periods[it] - 1 }
        val total = starts[count - 1] + periods[count - 1]
        val beatState = BooleanArray(total)
        for (p in 0 until count) beatState[starts[p]] = true
        val reach = max(1, ceil(DRIFT * periods.max()).toInt())
        val width = 2 * reach + 1
        val source = IntArray(count * width)
        val transition = DoubleArray(count * width)
        for (p in 0 until count) for (o in -reach..reach) {
            val index = p * width + o + reach
            val src = p + o
            val valid = src in 0 until count
            val clipped = src.coerceIn(0, count - 1)
            source[index] = clipped
            val change = abs(ln(periods[clipped].toDouble() / periods[p]))
            val allowed = max(DRIFT, 1.05 / periods[p])
            transition[index] = if (valid && change <= allowed) -0.5 * (change / (allowed / 2.5)) * (change / (allowed / 2.5)) else Double.NEGATIVE_INFINITY
        }
        val peaks = beatPeaks(a, fps)
        val level = localLevel(a, fps)
        val logBeat = DoubleArray(frames) { (HIT * peaks[it] - MISS * (1.0 - peaks[it])) * (level[it] / CLEAR_LEVEL).coerceIn(0.0, 1.0) }
        var score = DoubleArray(total) { if (beatState[it]) logBeat[0] else 0.0 }
        var moved = DoubleArray(total)
        val pointers = Array(frames) { ShortArray(count) }
        val last = DoubleArray(count)
        for (t in 1 until frames) {
            for (p in 0 until count) last[p] = score[ends[p]]
            System.arraycopy(score, 0, moved, 1, total - 1)
            for (p in 0 until count) {
                var best = Double.NEGATIVE_INFINITY
                var from = source[p * width]
                for (o in 0 until width) {
                    val value = last[source[p * width + o]] + transition[p * width + o]
                    if (value > best) { best = value; from = source[p * width + o] }
                }
                moved[starts[p]] = best
                pointers[t][p] = from.toShort()
            }
            val add = logBeat[t]
            for (p in 0 until count) moved[starts[p]] += add
            val swap = score; score = moved; moved = swap
        }
        var state = 0
        for (i in 1 until total) if (score[i] > score[state]) state = i
        var index = 0
        while (index + 1 < count && starts[index + 1] <= state) index++
        var position = state - starts[index]
        val beats = ArrayList<Int>()
        var t = frames - 1
        while (t >= 0) {
            if (position == 0) {
                beats.add(t)
                if (t == 0) break
                index = pointers[t][index].toInt()
                position = periods[index] - 1
            } else {
                position -= 1
            }
            t -= 1
        }
        beats.reverse()
        return DoubleArray(beats.size) { i ->
            val frame = beats[i]
            val lo = max(1, frame - 1)
            val hi = min(frames - 2, frame + 1)
            if (lo >= hi) return@DoubleArray frame.toDouble() / fps
            var peak = lo
            for (k in lo..hi) if (a[k] > a[peak]) peak = k
            val y0 = a[peak - 1]; val y1 = a[peak]; val y2 = a[peak + 1]
            val bend = y0 - 2 * y1 + y2
            val nudge = if (bend < -1e-9) (0.5 * (y0 - y2) / bend).coerceIn(-0.5, 0.5) else 0.0
            (0.5 * frame + 0.5 * (peak + nudge)) / fps
        }
    }

    /** No beats before the music starts or after it ends (beat_track._trim_silence). */
    fun trimSilence(beats: DoubleArray, prob: DoubleArray, fps: Int): DoubleArray {
        val strong = beats.indices.filter { prob[min(prob.size - 1, Math.rint(beats[it] * fps).toInt())] > 0.3 }
        if (strong.isEmpty()) return beats
        return beats.copyOfRange(strong.first(), strong.last() + 1)
    }

    /** Which beat is the first beat 1, for bars of [perBar], from the downbeat likelihood (beat_track.downbeat_index). */
    fun downbeatIndex(beats: DoubleArray, down: DoubleArray, perBar: Int): Int {
        val n = beats.size
        if (n < perBar) return 0
        val near = DoubleArray(n) { i ->
            val centre = Math.rint(beats[i] * NET_FPS).toInt()
            var biggest = 0.0
            for (k in max(0, centre - 2) until min(down.size, centre + 3)) biggest = max(biggest, down[k])
            biggest.coerceIn(1e-4, 1 - 1e-4)
        }
        val restart = ln(1e-12)
        var score = DoubleArray(perBar) { if (it == 0) ln(near[0]) else ln(1 - near[0]) }
        val pointers = Array(n) { IntArray(perBar) }
        for (i in 1 until n) {
            val carried = DoubleArray(perBar) { score[(it - 1 + perBar) % perBar] }
            val bestAt = score.indices.maxBy { score[it] }
            val reset = score[bestAt] + restart
            for (k in 0 until perBar) pointers[i][k] = (k - 1 + perBar) % perBar
            if (reset > carried[0]) { carried[0] = reset; pointers[i][0] = -1 - bestAt }
            score = DoubleArray(perBar) { carried[it] + if (it == 0) ln(near[i]) else ln(1 - near[i]) }
        }
        var position = score.indices.maxBy { score[it] }
        val positions = IntArray(n)
        for (i in n - 1 downTo 0) {
            positions[i] = position
            val pointer = pointers[i][position]
            position = if (pointer < 0) -1 - pointer else pointer
        }
        return positions.indexOfFirst { it == 0 }.coerceAtLeast(0)
    }

    /**
     * Half the sample rate (the app decodes at 44.1 kHz; the network listens at 22.05 kHz), as scipy's
     * resample_poly(1, 2) does on Windows: a 41-tap low-pass (Kaiser, beta 5) and every second sample.
     */
    fun halfRate(source: SampleSource): FloatArray {
        val half = 20
        val taps = 2 * half + 1
        fun bessel(x: Double): Double {
            var sum = 1.0; var term = 1.0; var k = 1
            while (term > 1e-12 * sum) { term *= (x / (2 * k)) * (x / (2 * k)); sum += term; k++ }
            return sum
        }
        val beta = 5.0
        val h = DoubleArray(taps) { n ->
            val m = n - half
            val sinc = if (m == 0) 1.0 else kotlin.math.sin(PI * 0.5 * m) / (PI * 0.5 * m)
            val r = 2.0 * n / (taps - 1) - 1.0
            0.5 * sinc * bessel(beta * sqrt(max(0.0, 1 - r * r))) / bessel(beta)
        }
        val gain = h.sum()
        for (i in h.indices) h[i] /= gain
        val out = FloatArray((source.length + 1) / 2)
        val block = 1 shl 16
        val buffer = FloatArray(block * 2 + taps)
        var n = 0
        while (n < out.size) {
            val count = min(block, out.size - n)
            val first = 2 * n - half
            source.read(first, buffer, 2 * count + taps)
            for (k in 0 until count) {
                var sum = 0.0
                val base = 2 * k
                for (j in 0 until taps) sum += h[j] * buffer[base + taps - 1 - j]
                out[n + k] = sum.toFloat()
            }
            n += count
        }
        return out
    }

    /** The whole track: beats, tempo and the first beat 1, for the app's beat screens. [rate] is the source's sample rate. */
    fun track(source: SampleSource, filters: FloatArray, network: Network, perBar: Int, rate: Int = NET_RATE, report: ((Double) -> Unit)? = null): Beats.Result? {
        val audio = if (rate == NET_RATE) source else ArraySource(halfRate(source))
        val spect = logMel(audio, filters) { report?.invoke(0.15 * it) }
        val (beat, down) = likelihoods(spect, network) { report?.invoke(0.15 + 0.75 * it) }
        val fine = upsample(beat, FPS / NET_FPS)
        val beats = trimSilence(follow(fine), fine, FPS)
        report?.invoke(1.0)
        if (beats.size < 2) return null
        val gaps = DoubleArray(beats.size - 1) { beats[it + 1] - beats[it] }.sortedArray()
        val middle = if (gaps.size % 2 == 1) gaps[gaps.size / 2] else 0.5 * (gaps[gaps.size / 2 - 1] + gaps[gaps.size / 2])
        val bpm = 60.0 / middle
        return Beats.Result(beats.first(), beats.last(), bpm, beats.toList(), true, downbeatIndex(beats, down, perBar), null)
    }

    fun readFilters(bytes: ByteArray): FloatArray {
        val buffer = java.nio.ByteBuffer.wrap(bytes).order(java.nio.ByteOrder.LITTLE_ENDIAN).asFloatBuffer()
        return FloatArray(buffer.remaining()).also { buffer.get(it) }
    }
}
