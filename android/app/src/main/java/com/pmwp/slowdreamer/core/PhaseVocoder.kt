package com.pmwp.slowdreamer.core

import kotlin.math.PI
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.floor
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Streaming phase vocoder: the stretch rate may change between blocks.
 *
 * Each output block of [hop] samples is synthesised from two analysis frames
 * [hop] apart, so speed changes take effect on the next block. At rate 1.0 it
 * reconstructs the input exactly. Same method as the Windows engine.
 */
class PhaseVocoder(val nFft: Int = 2048, val hop: Int = 512) {
    private val bins = nFft / 2 + 1
    private val fft = Fft(nFft)
    private val window = FloatArray(nFft) { (0.5 - 0.5 * cos(2 * PI * it / nFft)).toFloat() }
    private val omega = DoubleArray(bins) { 2 * PI * hop * it / nFft }

    // Hann analysis x synthesis windows at 75% overlap sum to 1.5.
    private val norm = (hop / window.sumOf { (it * it).toDouble() }).toFloat()
    private val segment = FloatArray(nFft)
    private val re = DoubleArray(nFft)
    private val im = DoubleArray(nFft)
    private val magnitude = DoubleArray(bins)
    private val angleA = DoubleArray(bins)
    private val angleB = DoubleArray(bins)
    private val phase = DoubleArray(bins)
    private var hasPhase = false
    private val ola = FloatArray(nFft)

    var position = 0.0
        private set

    fun reset(position: Double) {
        this.position = position
        hasPhase = false
        ola.fill(0f)
    }

    /** Jump (e.g. a loop wrap) while letting already-synthesised tails fade out. */
    fun restartPhase(position: Double) {
        this.position = position
        hasPhase = false
    }

    private fun spectrum(source: SampleSource, start: Int) {
        source.read(start, segment, nFft)
        for (i in 0 until nFft) {
            re[i] = (segment[i] * window[i]).toDouble()
            im[i] = 0.0
        }
        fft.forward(re, im)
    }

    fun nextBlock(source: SampleSource, rate: Double, out: FloatArray, offset: Int) {
        val start = position.toInt()
        spectrum(source, start)
        for (k in 0 until bins) {
            magnitude[k] = sqrt(re[k] * re[k] + im[k] * im[k])
            angleA[k] = atan2(im[k], re[k])
        }
        if (!hasPhase) {
            System.arraycopy(angleA, 0, phase, 0, bins)
            hasPhase = true
        }
        spectrum(source, start + hop)
        for (k in 0 until bins) angleB[k] = atan2(im[k], re[k])
        for (k in 0 until bins) {
            re[k] = magnitude[k] * cos(phase[k])
            im[k] = magnitude[k] * sin(phase[k])
        }
        for (k in 1 until nFft / 2) {
            re[nFft - k] = re[k]
            im[nFft - k] = -im[k]
        }
        fft.inverse(re, im)
        for (i in 0 until nFft) ola[i] += re[i].toFloat() * window[i]
        for (i in 0 until hop) out[offset + i] = ola[i] * norm
        System.arraycopy(ola, hop, ola, 0, nFft - hop)
        ola.fill(0f, nFft - hop, nFft)
        for (k in 0 until bins) {
            var delta = angleB[k] - angleA[k] - omega[k]
            delta -= 2 * PI * floor(delta / (2 * PI) + 0.5)
            val next = phase[k] + omega[k] + delta
            phase[k] = next - 2 * PI * floor(next / (2 * PI) + 0.5)
        }
        position += hop * rate
    }
}
