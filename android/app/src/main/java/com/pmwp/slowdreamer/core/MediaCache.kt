package com.pmwp.slowdreamer.core

import android.content.Context
import android.media.MediaCodec
import android.media.MediaExtractor
import android.media.MediaFormat
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.provider.OpenableColumns
import java.io.File
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.channels.FileChannel
import java.security.MessageDigest

const val PEAK_BLOCK = 512
private const val MAX_CACHE_BYTES = 3L * 1024 * 1024 * 1024
private const val MAX_AGE_MILLIS = 14L * 24 * 3600 * 1000

class Peaks(val low: FloatArray, val high: FloatArray) {
    val size get() = low.size
}

class DecodedMedia(
    val source: SampleSource,
    val peaks: Peaks,
    val displayName: String,
    val byteSize: Long,
    val hasVideo: Boolean,
    val hasAudio: Boolean,
    val pcmFile: File,
)

/**
 * Decoded audio and waveform data cached on disk (two-week expiry, about 3 GB
 * cap) and mapped from disk rather than held in memory, like the Windows app.
 */
class MediaCache(private val context: Context) {
    private val dir = File(context.cacheDir, "media").apply { mkdirs() }

    /** Only call from one thread at a time. [progress] may throw to abandon the work. */
    fun open(uri: Uri, progress: (Int) -> Unit): DecodedMedia {
        val (name, size) = describe(uri)
        val key = sha1("$uri|$size")
        val pcm = File(dir, "$key.pcm")
        val peaksFile = File(dir, "$key.peaks")
        val info = probe(uri)
        if (!pcm.exists() || !peaksFile.exists()) {
            prune()
            decode(uri, pcm, peaksFile, info, progress)
        }
        val now = System.currentTimeMillis()
        pcm.setLastModified(now)
        peaksFile.setLastModified(now)
        return DecodedMedia(map(pcm), readPeaks(peaksFile), name, size, info.hasVideo, info.hasAudio, pcm)
    }

    private class Probe(val hasVideo: Boolean, val hasAudio: Boolean, val durationMs: Long)

    private fun probe(uri: Uri): Probe {
        val retriever = MediaMetadataRetriever()
        return try {
            retriever.setDataSource(context, uri)
            Probe(
                retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_HAS_VIDEO) == "yes",
                retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_HAS_AUDIO) == "yes",
                retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0L,
            )
        } catch (_: RuntimeException) {
            Probe(hasVideo = false, hasAudio = true, durationMs = 0L)
        } finally {
            retriever.release()
        }
    }

    fun describe(uri: Uri): Pair<String, Long> {
        var name = uri.lastPathSegment ?: "Untitled"
        var size = -1L
        try {
            context.contentResolver.query(uri, null, null, null, null)?.use { cursor ->
                if (cursor.moveToFirst()) {
                    val nameAt = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    val sizeAt = cursor.getColumnIndex(OpenableColumns.SIZE)
                    if (nameAt >= 0 && !cursor.isNull(nameAt)) name = cursor.getString(nameAt)
                    if (sizeAt >= 0 && !cursor.isNull(sizeAt)) size = cursor.getLong(sizeAt)
                }
            }
        } catch (_: RuntimeException) {
            // Some providers refuse queries; the name from the address will do.
        }
        return name to size
    }

    private fun decode(uri: Uri, pcm: File, peaksFile: File, info: Probe, progress: (Int) -> Unit) {
        val tempPcm = File(dir, "${pcm.name}.tmp")
        val writer = PcmWriter(tempPcm)
        try {
            if (info.hasAudio) {
                decodeAudio(uri, writer, info.durationMs, progress)
            } else {
                // A silent video still gets a waveform to loop and trim on.
                writer.writeSilence((info.durationMs * SAMPLE_RATE / 1000).toInt())
            }
        } catch (error: Exception) {
            writer.close()
            tempPcm.delete()
            throw error
        }
        writer.close()
        writePeaks(peaksFile, writer.peaks())
        if (!tempPcm.renameTo(pcm)) throw IllegalStateException("Could not save the decoded audio")
    }

    private fun decodeAudio(uri: Uri, writer: PcmWriter, durationMs: Long, progress: (Int) -> Unit) {
        val extractor = MediaExtractor()
        val file = context.contentResolver.openAssetFileDescriptor(uri, "r")
            ?: throw IllegalStateException("The phone would not hand over this file")
        file.use { extractor.setDataSource(it) }
        val track = (0 until extractor.trackCount).firstOrNull {
            extractor.getTrackFormat(it).getString(MediaFormat.KEY_MIME)?.startsWith("audio/") == true
        } ?: throw IllegalStateException("This file has no sound the phone can read")
        extractor.selectTrack(track)
        val format = extractor.getTrackFormat(track)
        val codec = MediaCodec.createDecoderByType(format.getString(MediaFormat.KEY_MIME)!!)
        var channels = format.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
        var rate = format.getInteger(MediaFormat.KEY_SAMPLE_RATE)
        var floatPcm = false
        val resampler = Resampler()
        val info = MediaCodec.BufferInfo()
        try {
            codec.configure(format, null, null, 0)
            codec.start()
            var inputDone = false
            var outputDone = false
            var lastPercent = -1
            while (!outputDone) {
                if (!inputDone) {
                    val index = codec.dequeueInputBuffer(1_000)
                    if (index >= 0) {
                        val size = extractor.readSampleData(codec.getInputBuffer(index)!!, 0)
                        if (size < 0) {
                            codec.queueInputBuffer(index, 0, 0, 0, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                            inputDone = true
                        } else {
                            codec.queueInputBuffer(index, 0, size, extractor.sampleTime, 0)
                            extractor.advance()
                        }
                    }
                }
                val index = codec.dequeueOutputBuffer(info, 0)
                if (index == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                    val output = codec.outputFormat
                    channels = output.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
                    rate = output.getInteger(MediaFormat.KEY_SAMPLE_RATE)
                    floatPcm = output.containsKey(MediaFormat.KEY_PCM_ENCODING) &&
                        output.getInteger(MediaFormat.KEY_PCM_ENCODING) == android.media.AudioFormat.ENCODING_PCM_FLOAT
                } else if (index >= 0) {
                    if (info.size > 0) {
                        val data = codec.getOutputBuffer(index)!!.order(ByteOrder.nativeOrder())
                        data.position(info.offset)
                        data.limit(info.offset + info.size)
                        resampler.push(toMono(data, channels, floatPcm), rate, writer)
                        if (durationMs > 0) {
                            val percent = (info.presentationTimeUs / 10 / durationMs).toInt().coerceIn(0, 100)
                            if (percent != lastPercent) {
                                lastPercent = percent
                                progress(percent)
                            }
                        }
                    }
                    codec.releaseOutputBuffer(index, false)
                    if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) outputDone = true
                }
            }
        } finally {
            codec.release()
            extractor.release()
        }
    }

    private fun toMono(data: ByteBuffer, channels: Int, floatPcm: Boolean): FloatArray {
        val frames = data.remaining() / ((if (floatPcm) 4 else 2) * channels)
        val mono = FloatArray(frames)
        for (i in 0 until frames) {
            var sum = 0f
            for (c in 0 until channels) sum += if (floatPcm) data.float else data.short / 32768f
            mono[i] = sum / channels
        }
        return mono
    }

    private fun map(file: File): SampleSource {
        RandomAccessFile(file, "r").use { access ->
            val buffer = access.channel.map(FileChannel.MapMode.READ_ONLY, 0, access.length())
            return BufferSource(buffer.order(ByteOrder.nativeOrder()).asFloatBuffer())
        }
    }

    private fun writePeaks(file: File, peaks: Peaks) {
        val buffer = ByteBuffer.allocate(peaks.size * 8).order(ByteOrder.nativeOrder())
        for (i in 0 until peaks.size) {
            buffer.putFloat(peaks.low[i])
            buffer.putFloat(peaks.high[i])
        }
        file.writeBytes(buffer.array())
    }

    private fun readPeaks(file: File): Peaks {
        val buffer = ByteBuffer.wrap(file.readBytes()).order(ByteOrder.nativeOrder())
        val size = buffer.remaining() / 8
        val low = FloatArray(size)
        val high = FloatArray(size)
        for (i in 0 until size) {
            low[i] = buffer.float
            high[i] = buffer.float
        }
        return Peaks(low, high)
    }

    private fun prune() {
        val now = System.currentTimeMillis()
        val files = dir.listFiles()?.toMutableList() ?: return
        files.removeAll { (now - it.lastModified() > MAX_AGE_MILLIS).also { old -> if (old) it.delete() } }
        files.sortBy { it.lastModified() }
        var total = files.sumOf { it.length() }
        for (file in files) {
            if (total <= MAX_CACHE_BYTES) break
            total -= file.length()
            file.delete()
        }
    }

    private fun sha1(text: String) =
        MessageDigest.getInstance("SHA-1").digest(text.toByteArray()).joinToString("") { "%02x".format(it) }
}

/** Streams samples to disk at [SAMPLE_RATE] and builds the waveform on the way. */
class PcmWriter(file: File) {
    private val output = file.outputStream().channel
    private val buffer = ByteBuffer.allocate(65536).order(ByteOrder.nativeOrder())
    private var low = FloatArray(4096)
    private var high = FloatArray(4096)
    private var blocks = 0
    private var inBlock = 0
    private var blockLow = 0f
    private var blockHigh = 0f

    fun write(sample: Float) {
        if (buffer.remaining() < 4) flush()
        buffer.putFloat(sample)
        if (inBlock == 0 || sample < blockLow) blockLow = sample
        if (inBlock == 0 || sample > blockHigh) blockHigh = sample
        if (++inBlock == PEAK_BLOCK) endBlock()
    }

    fun writeSilence(count: Int) = repeat(count) { write(0f) }

    private fun endBlock() {
        if (blocks == low.size) {
            low = low.copyOf(blocks * 2)
            high = high.copyOf(blocks * 2)
        }
        low[blocks] = blockLow
        high[blocks] = blockHigh
        blocks++
        inBlock = 0
    }

    private fun flush() {
        buffer.flip()
        while (buffer.hasRemaining()) output.write(buffer)
        buffer.clear()
    }

    fun close() {
        if (inBlock > 0) endBlock()
        flush()
        output.close()
    }

    fun peaks() = Peaks(low.copyOf(blocks), high.copyOf(blocks))
}

/** Linear resampling to [SAMPLE_RATE], carried across decoder buffers. */
class Resampler {
    private var last = 0f
    private var position = 0.0

    fun push(samples: FloatArray, rate: Int, writer: PcmWriter) {
        if (rate == SAMPLE_RATE) {
            for (sample in samples) writer.write(sample)
            return
        }
        val step = rate / SAMPLE_RATE.toDouble()
        // position is measured from the sample before this buffer (index -1 = last).
        while (position < samples.size) {
            val index = position.toInt()
            val fraction = (position - index).toFloat()
            val before = if (index == 0) last else samples[index - 1]
            writer.write(before + (samples[index] - before) * fraction)
            position += step
        }
        position -= samples.size
        if (samples.isNotEmpty()) last = samples[samples.size - 1]
    }
}
