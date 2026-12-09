package com.pmwp.slowdreamer.core

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.os.Handler
import android.os.Looper
import android.util.Log
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock

private const val BLOCK = 1024

/** Plays a [PlaybackCore] through the phone's audio output on its own thread. */
class AudioEngine {
    private val lock = ReentrantLock()
    private val wake = lock.newCondition()
    private val core = PlaybackCore()
    private val main = Handler(Looper.getMainLooper())
    private var thread: Thread? = null
    private var running = false
    @Volatile private var latencySeconds = 0.0

    /** Performance, as on Windows: "auto" grows the buffer when the phone can't keep up, "high" stays quickest, "low" starts safe. */
    @Volatile var performance = "auto"

    var onFinished: (() -> Unit)? = null
    var onError: ((String) -> Unit)? = null

    val playing get() = lock.withLock { core.playing }
    val durationSeconds get() = lock.withLock { core.durationSeconds }

    /** What is coming out of the speaker now, allowing for sound still in the output buffer. */
    val positionSeconds: Double
        get() = lock.withLock {
            var position = core.positionSeconds
            if (core.playing) position -= latencySeconds * core.speed
            val low = if (core.loopStart != null && core.loopEnd != null) core.loopStart!! else core.trimStart
            maxOf(low, position)
        }

    fun load(source: SampleSource?) = lock.withLock {
        core.playing = false
        core.load(source)
    }

    fun play() = lock.withLock {
        if (core.source != null) {
            core.prepareToPlay()
            core.playing = true
            if (thread == null) start()
            wake.signalAll()
        }
    }

    fun pause() = lock.withLock { core.playing = false }

    fun seek(seconds: Double) = lock.withLock { core.seek(seconds) }

    fun setSpeed(value: Double) = lock.withLock { core.speed = value }

    fun setPitch(semitones: Double) = lock.withLock { core.pitchSemitones = semitones }

    fun setLoop(start: Double?, end: Double?) = lock.withLock {
        core.loopStart = start
        core.loopEnd = end
    }

    fun setTrim(start: Double, end: Double?) = lock.withLock { core.setTrim(start, end) }

    fun setClicks(beats: List<Double>?, bars: Set<Int> = emptySet()) = lock.withLock { core.setClicks(beats, bars) }

    fun release() {
        val running = lock.withLock {
            this.running = false
            core.playing = false
            wake.signalAll()
            thread
        }
        running?.join(500)
    }

    private fun start() {
        running = true
        thread = Thread({ run() }, "SlowDreamer audio").apply {
            priority = Thread.MAX_PRIORITY
            start()
        }
    }

    private fun openTrack(): AudioTrack {
        val format = AudioFormat.Builder()
            .setEncoding(AudioFormat.ENCODING_PCM_FLOAT)
            .setSampleRate(SAMPLE_RATE)
            .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
            .build()
        val minimum = AudioTrack.getMinBufferSize(SAMPLE_RATE, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_FLOAT)
        return AudioTrack.Builder()
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                    .build(),
            )
            .setAudioFormat(format)
            .setBufferSizeInBytes(maxOf(minimum, BLOCK * 4 * 16))
            .setTransferMode(AudioTrack.MODE_STREAM)
            .build()
    }

    private fun run() {
        val block = FloatArray(BLOCK)
        var track: AudioTrack? = null
        var underruns = 0
        var active = false
        try {
            track = openTrack()
            var mode = ""
            fun applyMode() {
                mode = performance
                val frames = when (mode) {
                    "low" -> BLOCK * 12
                    else -> BLOCK * 4
                }
                track!!.bufferSizeInFrames = minOf(track!!.bufferCapacityInFrames, frames)
                latencySeconds = track!!.bufferSizeInFrames / SAMPLE_RATE.toDouble()
            }
            applyMode()
            while (true) {
                var finished = false
                var hasSound = false
                lock.lock()
                try {
                    if (!running) break
                    if (core.playing) {
                        finished = core.fill(block, BLOCK)
                        hasSound = true
                    } else {
                        if (active) {
                            track.pause()
                            track.flush()
                            active = false
                        }
                        wake.await()
                    }
                } finally {
                    lock.unlock()
                }
                if (mode != performance) applyMode()
                if (!hasSound) continue
                if (!active) {
                    track.play()
                    active = true
                }
                track.write(block, 0, BLOCK, AudioTrack.WRITE_BLOCKING)
                // A busy phone can't keep up: give it a longer buffer, as Windows does.
                if (track.underrunCount > underruns && performance != "high") {
                    underruns = track.underrunCount
                    track.bufferSizeInFrames = minOf(track.bufferCapacityInFrames, track.bufferSizeInFrames * 2)
                    latencySeconds = track.bufferSizeInFrames / SAMPLE_RATE.toDouble()
                    Log.w("SlowDreamer", "Audio underrun; buffer now ${track.bufferSizeInFrames} frames")
                }
                if (finished) main.post { onFinished?.invoke() }
            }
        } catch (error: Exception) {
            Log.e("SlowDreamer", "Audio failed", error)
            lock.withLock { core.playing = false }
            main.post { onError?.invoke("Audio stopped: ${error.message}") }
        } finally {
            track?.release()
            lock.withLock { thread = null }
        }
    }
}
