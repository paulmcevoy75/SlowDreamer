package com.pmwp.slowdreamer.core

import java.nio.FloatBuffer

/** Mono audio that can be read from anywhere; reads past either end give silence. */
interface SampleSource {
    val length: Int
    fun read(start: Int, dest: FloatArray, count: Int)

    /** A copy that is safe to read from another thread. */
    fun reader(): SampleSource = this
}

class ArraySource(private val samples: FloatArray) : SampleSource {
    override val length get() = samples.size

    override fun read(start: Int, dest: FloatArray, count: Int) {
        dest.fill(0f, 0, count)
        val lo = maxOf(0, start)
        val hi = minOf(samples.size, start + count)
        if (hi > lo) System.arraycopy(samples, lo, dest, lo - start, hi - lo)
    }
}

/** Decoded audio mapped from disk rather than held in memory. */
class BufferSource(private val buffer: FloatBuffer) : SampleSource {
    private val view = buffer.duplicate()
    override val length = buffer.capacity()

    override fun read(start: Int, dest: FloatArray, count: Int) {
        dest.fill(0f, 0, count)
        val lo = maxOf(0, start)
        val hi = minOf(length, start + count)
        if (hi > lo) {
            view.position(lo)
            view.get(dest, lo - start, hi - lo)
        }
    }

    override fun reader() = BufferSource(buffer)
}
