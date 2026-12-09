package com.pmwp.slowdreamer.core

import android.content.Context
import android.graphics.RectF
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.media.MediaMuxer
import android.net.Uri
import android.os.Handler
import android.os.Looper
import androidx.annotation.OptIn
import androidx.media3.common.Effect
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.util.UnstableApi
import androidx.media3.effect.Crop
import androidx.media3.effect.SpeedChangeEffect
import androidx.media3.transformer.Composition
import androidx.media3.transformer.EditedMediaItem
import androidx.media3.transformer.EditedMediaItemSequence
import androidx.media3.transformer.Effects
import androidx.media3.transformer.ExportException
import androidx.media3.transformer.ExportResult
import androidx.media3.transformer.ProgressHolder
import androidx.media3.transformer.Transformer
import java.io.File
import kotlin.math.roundToLong

/**
 * Saves the selection or trimmed part, looped any number of times without
 * gaps, at the current speed and pitch, and for videos with the zoom.
 */
object Exporter {
    class Request(
        val start: Double,
        val end: Double,
        val loops: Int,
        val speed: Double,
        val semitones: Double,
    )

    /** Renders the sound and saves it as an uncompressed 16-bit .wav file. */
    fun renderWav(source: SampleSource, request: Request, out: File, progress: (Double) -> Unit) {
        val core = prepare(source, request)
        val total = totalSamples(request)
        java.io.RandomAccessFile(out, "rw").use { file ->
            file.setLength(0)
            val header = java.nio.ByteBuffer.allocate(44).order(java.nio.ByteOrder.LITTLE_ENDIAN)
            header.put("RIFF".toByteArray()).putInt((36 + total * 2).toInt()).put("WAVE".toByteArray())
            header.put("fmt ".toByteArray()).putInt(16).putShort(1).putShort(1).putInt(SAMPLE_RATE).putInt(SAMPLE_RATE * 2)
            header.putShort(2).putShort(16).put("data".toByteArray()).putInt((total * 2).toInt())
            file.write(header.array())
            val block = FloatArray(4096)
            val bytes = java.nio.ByteBuffer.allocate(block.size * 2).order(java.nio.ByteOrder.LITTLE_ENDIAN)
            var written = 0L
            var lastReported = -1
            while (written < total) {
                val count = minOf(block.size.toLong(), total - written).toInt()
                core.fill(block, count)
                bytes.clear()
                for (i in 0 until count) bytes.putShort((block[i].coerceIn(-1f, 1f) * 32767).toInt().toShort())
                file.write(bytes.array(), 0, count * 2)
                written += count
                val percent = (written * 100 / total).toInt()
                if (percent != lastReported) {
                    lastReported = percent
                    progress(percent / 100.0)
                }
            }
        }
    }

    /** Renders the sound and saves it as FLAC, using the encoder built into Android. */
    fun renderFlac(source: SampleSource, request: Request, out: File, progress: (Double) -> Unit) {
        val core = prepare(source, request)
        val total = totalSamples(request)
        val format = MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_FLAC, SAMPLE_RATE, 1).apply {
            setInteger(MediaFormat.KEY_FLAC_COMPRESSION_LEVEL, 5)
            setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, 16384)
        }
        val encoder = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_AUDIO_FLAC)
        encoder.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
        encoder.start()
        val info = MediaCodec.BufferInfo()
        val block = FloatArray(1024)
        var written = 0L
        var inputDone = false
        var lastReported = -1
        try {
            out.outputStream().buffered().use { file ->
                val bytes = ByteArray(65536)
                while (true) {
                    if (!inputDone) {
                        val index = encoder.dequeueInputBuffer(10_000)
                        if (index >= 0) {
                            val buffer = encoder.getInputBuffer(index)!!
                            buffer.clear()
                            buffer.order(java.nio.ByteOrder.LITTLE_ENDIAN)
                            val count = minOf(block.size.toLong(), total - written).toInt()
                            if (count <= 0) {
                                encoder.queueInputBuffer(index, 0, 0, written * 1_000_000 / SAMPLE_RATE, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                                inputDone = true
                            } else {
                                core.fill(block, count)
                                for (i in 0 until count) buffer.putShort((block[i].coerceIn(-1f, 1f) * 32767).toInt().toShort())
                                encoder.queueInputBuffer(index, 0, count * 2, written * 1_000_000 / SAMPLE_RATE, 0)
                                written += count
                                val percent = (written * 100 / total).toInt()
                                if (percent != lastReported) {
                                    lastReported = percent
                                    progress(percent / 100.0)
                                }
                            }
                        }
                    }
                    val index = encoder.dequeueOutputBuffer(info, 10_000)
                    if (index >= 0) {
                        // The first buffer is the file's header ("fLaC" and its details), then the audio.
                        val data = encoder.getOutputBuffer(index)!!
                        data.position(info.offset)
                        var left = info.size
                        while (left > 0) {
                            val piece = minOf(left, bytes.size)
                            data.get(bytes, 0, piece)
                            file.write(bytes, 0, piece)
                            left -= piece
                        }
                        encoder.releaseOutputBuffer(index, false)
                        if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) break
                    }
                }
            }
        } finally {
            encoder.stop()
            encoder.release()
        }
    }

    private fun totalSamples(request: Request) =
        ((request.end - request.start) * request.loops / request.speed * SAMPLE_RATE).roundToLong()

    private fun prepare(source: SampleSource, request: Request): PlaybackCore {
        val core = PlaybackCore()
        core.load(source.reader())
        core.speed = request.speed
        core.pitchSemitones = request.semitones
        if (request.loops > 1) {
            core.loopStart = request.start
            core.loopEnd = request.end
        } else {
            core.setTrim(request.start, request.end)
        }
        core.seek(request.start)
        core.playing = true
        return core
    }

    /** Renders the sound through the same engine as playback and saves it as AAC in an .m4a file. */
    fun renderAudio(source: SampleSource, request: Request, out: File, progress: (Double) -> Unit) {
        val core = PlaybackCore()
        core.load(source.reader())
        core.speed = request.speed
        core.pitchSemitones = request.semitones
        if (request.loops > 1) {
            core.loopStart = request.start
            core.loopEnd = request.end
        } else {
            core.setTrim(request.start, request.end)
        }
        core.seek(request.start)
        core.playing = true
        val total = ((request.end - request.start) * request.loops / request.speed * SAMPLE_RATE).roundToLong()

        val format = MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_AAC, SAMPLE_RATE, 1).apply {
            setInteger(MediaFormat.KEY_AAC_PROFILE, MediaCodecInfo.CodecProfileLevel.AACObjectLC)
            setInteger(MediaFormat.KEY_BIT_RATE, 192_000)
            setInteger(MediaFormat.KEY_MAX_INPUT_SIZE, 16384)
        }
        val encoder = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_AUDIO_AAC)
        encoder.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
        encoder.start()
        val muxer = MediaMuxer(out.absolutePath, MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4)
        var track = -1
        val info = MediaCodec.BufferInfo()
        val block = FloatArray(1024)
        var written = 0L
        var inputDone = false
        var lastReported = -1
        try {
            while (true) {
                if (!inputDone) {
                    val index = encoder.dequeueInputBuffer(10_000)
                    if (index >= 0) {
                        val buffer = encoder.getInputBuffer(index)!!
                        buffer.clear()
                        val count = minOf(block.size.toLong(), total - written).toInt()
                        if (count <= 0) {
                            encoder.queueInputBuffer(index, 0, 0, written * 1_000_000 / SAMPLE_RATE, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
                            inputDone = true
                        } else {
                            core.fill(block, count)
                            for (i in 0 until count) buffer.putShort((block[i].coerceIn(-1f, 1f) * 32767).toInt().toShort())
                            encoder.queueInputBuffer(index, 0, count * 2, written * 1_000_000 / SAMPLE_RATE, 0)
                            written += count
                            val percent = (written * 100 / total).toInt()
                            if (percent != lastReported) {
                                lastReported = percent
                                progress(percent / 100.0)
                            }
                        }
                    }
                }
                val index = encoder.dequeueOutputBuffer(info, 10_000)
                if (index == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                    track = muxer.addTrack(encoder.outputFormat)
                    muxer.start()
                } else if (index >= 0) {
                    val data = encoder.getOutputBuffer(index)!!
                    if (info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG != 0) info.size = 0
                    if (info.size > 0 && track >= 0) {
                        data.position(info.offset)
                        data.limit(info.offset + info.size)
                        muxer.writeSampleData(track, data, info)
                    }
                    encoder.releaseOutputBuffer(index, false)
                    if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) break
                }
            }
        } finally {
            encoder.stop()
            encoder.release()
            if (track >= 0) muxer.stop()
            muxer.release()
        }
    }

    /**
     * Makes a video: the picture clipped, slowed or sped up, zoomed and repeated,
     * with the sound from [audio] (already at the right speed and pitch).
     */
    @OptIn(UnstableApi::class)
    fun exportVideo(
        context: Context,
        uri: Uri,
        request: Request,
        crop: RectF?,
        audio: File,
        out: File,
        progress: (Double) -> Unit,
        done: (String?) -> Unit,
    ) {
        val clip = MediaItem.Builder()
            .setUri(uri)
            .setClippingConfiguration(
                MediaItem.ClippingConfiguration.Builder()
                    .setStartPositionMs((request.start * 1000).roundToLong())
                    .setEndPositionMs((request.end * 1000).roundToLong())
                    .build(),
            )
            .build()
        val effects = mutableListOf<Effect>()
        if (request.speed != 1.0) effects.add(SpeedChangeEffect(request.speed.toFloat()))
        // Crop takes edges from -1 to 1, with up being positive.
        crop?.let { effects.add(Crop(it.left * 2 - 1, it.right * 2 - 1, 1 - it.bottom * 2, 1 - it.top * 2)) }
        val picture = EditedMediaItem.Builder(clip)
            .setRemoveAudio(true)
            .setEffects(Effects(emptyList(), effects))
            .build()
        val sound = EditedMediaItem.Builder(MediaItem.fromUri(Uri.fromFile(audio))).build()
        val composition = Composition.Builder(
            listOf(EditedMediaItemSequence(List(request.loops) { picture }), EditedMediaItemSequence(listOf(sound))),
        ).build()
        val main = Handler(Looper.getMainLooper())
        val transformer = Transformer.Builder(context)
            .setVideoMimeType(MimeTypes.VIDEO_H264)
            .setAudioMimeType(MimeTypes.AUDIO_AAC)
            .addListener(object : Transformer.Listener {
                override fun onCompleted(composition: Composition, exportResult: ExportResult) = done(null)

                override fun onError(composition: Composition, exportResult: ExportResult, exportException: ExportException) =
                    done(exportException.message ?: "The video could not be made.")
            })
            .build()
        transformer.start(composition, out.absolutePath)
        val holder = ProgressHolder()
        val poll = object : Runnable {
            override fun run() {
                val state = transformer.getProgress(holder)
                if (state == Transformer.PROGRESS_STATE_NOT_STARTED) return
                if (state == Transformer.PROGRESS_STATE_AVAILABLE) progress(holder.progress / 100.0)
                main.postDelayed(this, 300)
            }
        }
        main.post(poll)
    }
}
