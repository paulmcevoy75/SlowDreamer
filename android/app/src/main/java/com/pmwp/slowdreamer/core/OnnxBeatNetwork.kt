package com.pmwp.slowdreamer.core

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.content.Context
import java.io.File
import java.nio.FloatBuffer

/** The trained beat network (assets/beat_this.onnx, 42 MB: its middle layers stored as 8-bit, the first and last sixth full size) run with ONNX Runtime; copied out of the app once, then opened from there. */
class OnnxBeatNetwork(context: Context) : BeatThis.Network, AutoCloseable {
    private val env = OrtEnvironment.getEnvironment()
    private val session: OrtSession

    init {
        val file = File(context.filesDir, "beat_this.onnx")
        val size = context.assets.openFd("beat_this.onnx").use { it.length }
        if (!file.exists() || file.length() != size) {
            val partial = File(context.filesDir, "beat_this.onnx.partial")
            context.assets.open("beat_this.onnx").use { input -> partial.outputStream().use { input.copyTo(it, 1 shl 16) } }
            partial.renameTo(file)
        }
        val options = OrtSession.SessionOptions().apply {
            setIntraOpNumThreads(Runtime.getRuntime().availableProcessors().coerceIn(1, 4))
        }
        session = env.createSession(file.absolutePath, options)
    }

    override fun run(spect: FloatArray, frames: Int): Pair<FloatArray, FloatArray> {
        OnnxTensor.createTensor(env, FloatBuffer.wrap(spect), longArrayOf(1, frames.toLong(), 128)).use { tensor ->
            session.run(mapOf("spect" to tensor)).use { result ->
                @Suppress("UNCHECKED_CAST")
                val beat = (result[0].value as Array<FloatArray>)[0]
                @Suppress("UNCHECKED_CAST")
                val down = (result[1].value as Array<FloatArray>)[0]
                return beat to down
            }
        }
    }

    override fun close() = session.close()

    companion object {
        fun filters(context: Context): FloatArray =
            BeatThis.readFilters(context.assets.open("mel_fb_513x128.f32").use { it.readBytes() })
    }
}
