package com.pmwp.slowdreamer.core

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.Process
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import org.tensorflow.lite.Interpreter
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.ceil
import kotlin.math.sqrt

const val NOTE_CHUNK_SECONDS = 12.0
private const val NOTES_MAX_AGE = 31L * 24 * 3600 * 1000

/** Runs the Basic Pitch model on the phone, one 12-second chunk at a time. */
class NoteModel(context: Context) {
    private val interpreter: Interpreter
    private val signature: String
    private val inputName: String

    init {
        val bytes = context.assets.open("basic_pitch_nmp.tflite").use { it.readBytes() }
        val model = ByteBuffer.allocateDirect(bytes.size).order(ByteOrder.nativeOrder()).put(bytes)
        model.rewind()
        interpreter = Interpreter(model, Interpreter.Options().setNumThreads(2))
        signature = interpreter.signatureKeys.first()
        inputName = interpreter.getSignatureInputs(signature).first()
    }

    /** Frame and onset activations (frames x 88) for mono audio at 22050 Hz. */
    fun run(audio: FloatArray): Pair<Array<FloatArray>, Array<FloatArray>> {
        val notes = ArrayList<Array<FloatArray>>()
        val onsets = ArrayList<Array<FloatArray>>()
        for (window in BasicPitch.windows(audio)) {
            val input = arrayOf(Array(BasicPitch.WINDOW) { floatArrayOf(window[it]) })
            val note = arrayOf(Array(BasicPitch.FRAMES_PER_WINDOW) { FloatArray(BasicPitch.PITCHES) })
            val onset = arrayOf(Array(BasicPitch.FRAMES_PER_WINDOW) { FloatArray(BasicPitch.PITCHES) })
            val contour = arrayOf(Array(BasicPitch.FRAMES_PER_WINDOW) { FloatArray(BasicPitch.PITCHES * 3) })
            interpreter.runSignature(mapOf(inputName to input), mapOf("note" to note, "onset" to onset, "contour" to contour), signature)
            notes.add(note[0])
            onsets.add(onset[0])
        }
        return BasicPitch.unwrap(notes, audio.size) to BasicPitch.unwrap(onsets, audio.size)
    }

    fun close() = interpreter.close()
}

/** Note guesses for one chunk, in the Windows app's format. */
fun detectChunk(model: NoteModel, source: SampleSource, index: Int): List<NoteEvent> {
    val start = (index * NOTE_CHUNK_SECONDS * SAMPLE_RATE).toInt()
    val pad = SAMPLE_RATE / 2
    val end = start + (NOTE_CHUNK_SECONDS * SAMPLE_RATE).toInt()
    val first = maxOf(0, start - pad)
    val last = minOf(source.length, end + pad)
    if (last - first < SAMPLE_RATE / 10 || start >= last) return emptyList()
    val audio = FloatArray(last - first)
    source.read(first, audio, audio.size)
    if (audio.maxOf { kotlin.math.abs(it) } < 1e-4f) return emptyList()
    // Halve the sample rate for the model, smoothing first so high sounds don't fold down.
    val half = FloatArray(audio.size / 2) { i ->
        val j = i * 2
        0.25f * audio[maxOf(0, j - 1)] + 0.5f * audio[j] + 0.25f * audio[minOf(audio.size - 1, j + 1)]
    }
    // As on Windows, notes are found in the tuned part only, so drums are ignored.
    val tuned = runCatching { Dsp.harmonic(half) }.getOrDefault(half)
    val (frames, onsets) = model.run(tuned)
    val raw = BasicPitch.notes(frames, onsets, onsetThreshold = 0.3f, frameThreshold = 0.2f, minimumLength = BasicPitch.minimumFrames(50.0))
    val offset = first / SAMPLE_RATE.toDouble()
    val windowStart = start / SAMPLE_RATE.toDouble()
    val windowEnd = end / SAMPLE_RATE.toDouble()
    val notes = ArrayList<NoteEvent>()
    for (note in raw) {
        val begin = BasicPitch.frameToSeconds(note.startFrame) + offset
        if (begin < windowStart || begin >= windowEnd) continue // a neighbouring chunk owns this note
        val finish = BasicPitch.frameToSeconds(note.endFrame) + offset
        val i = ((begin - offset) * SAMPLE_RATE).toInt().coerceIn(0, audio.size - 1)
        val j = ((finish - offset) * SAMPLE_RATE).toInt().coerceIn(i + 1, audio.size)
        val piece = audio.copyOfRange(i, j)
        val loudness = sqrt(piece.sumOf { (it * it).toDouble() } / piece.size)
        val cents = NoteTools.measureCents(piece, SAMPLE_RATE, note.midi)
        notes.add(NoteEvent(round4(begin), round4(finish), note.midi, note.amplitude.toDouble(), loudness, 0.0, cents))
    }
    return notes
}

private fun round4(value: Double) = Math.round(value * 10000) / 10000.0

/**
 * Finds notes in the background, always working on what is about to play:
 * chunks from the playhead outward. Results are kept for a month.
 */
class NoteService(private val context: Context) {
    private val main = Handler(Looper.getMainLooper())
    private val dir = File(context.cacheDir, "notes").apply { mkdirs() }
    private val lock = Object()
    private var thread: Thread? = null
    private var model: NoteModel? = null

    private var source: SampleSource? = null
    private var key: String? = null
    private var total = 0
    private val chunks = HashMap<Int, List<NoteEvent>>()
    @Volatile private var position = 0.0
    @Volatile var enabled = true
        set(value) {
            field = value
            synchronized(lock) { lock.notifyAll() }
        }
    private var lastSaved = 0L

    var onUpdate: ((List<NoteEvent>, Double) -> Unit)? = null
    var onError: ((String) -> Unit)? = null

    val progress get() = synchronized(lock) { if (total == 0) 0.0 else chunks.size / total.toDouble() }

    fun events(): List<NoteEvent> = synchronized(lock) { chunks.values.flatten().sorted() }

    /** Starts (or resumes from the cache) note finding for a track. */
    fun setTrack(cacheKey: String?, samples: SampleSource?, duration: Double) {
        synchronized(lock) {
            saveNow()
            key = cacheKey
            source = samples?.reader()
            chunks.clear()
            total = maxOf(1, ceil(duration / NOTE_CHUNK_SECONDS).toInt())
            if (cacheKey != null) load(cacheKey)
            lock.notifyAll()
        }
        if (thread == null && samples != null) start()
        publish()
    }

    fun setPosition(seconds: Double) {
        position = seconds
    }

    fun clear() = setTrack(null, null, 0.0)

    private fun start() {
        thread = Thread({ run() }, "SlowDreamer notes").apply { start() }
    }

    private fun nextChunk(): Int? {
        val first = (position / NOTE_CHUNK_SECONDS).toInt().coerceIn(0, maxOf(0, total - 1))
        return ((first until total) + (0 until first)).firstOrNull { it !in chunks }
    }

    private fun run() {
        Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND)
        while (true) {
            val job: Triple<String?, SampleSource, Int>
            synchronized(lock) {
                var index: Int? = null
                while (true) {
                    val current = source
                    if (enabled && current != null) {
                        index = nextChunk()
                        if (index != null) break
                    }
                    saveNow()
                    lock.wait()
                }
                job = Triple(key, source!!, index!!)
            }
            val found = try {
                val loaded = model ?: NoteModel(context).also { model = it }
                detectChunk(loaded, job.second, job.third)
            } catch (error: Throwable) {
                Log.e("SlowDreamer", "Note finding failed in chunk ${job.third}", error)
                if (error is UnsatisfiedLinkError || error is IllegalArgumentException) {
                    main.post { onError?.invoke("The note finder can't run on this phone.") }
                    enabled = false
                }
                emptyList()
            }
            synchronized(lock) {
                if (job.first == key) {
                    chunks[job.third] = found
                    if (chunks.size == total || System.currentTimeMillis() - lastSaved > 15000) saveNow()
                }
            }
            publish()
        }
    }

    private fun publish() {
        val events = events()
        val done = progress
        main.post { onUpdate?.invoke(events, done) }
    }

    private fun file(cacheKey: String) = File(dir, "$cacheKey.notes.json")

    private fun load(cacheKey: String) {
        val file = file(cacheKey)
        if (!file.exists() || System.currentTimeMillis() - file.lastModified() > NOTES_MAX_AGE) return
        try {
            val data = JSONObject(file.readText())
            for (name in data.keys()) {
                val list = data.getJSONArray(name)
                chunks[name.toInt()] = (0 until list.length()).map { i ->
                    val e = list.getJSONArray(i)
                    NoteEvent(e.getDouble(0), e.getDouble(1), e.getInt(2), e.getDouble(3), e.getDouble(4), e.getDouble(5), e.getDouble(6))
                }
            }
        } catch (error: Exception) {
            Log.w("SlowDreamer", "Could not read saved notes", error)
            chunks.clear()
        }
    }

    /** Call with the lock held. */
    private fun saveNow() {
        val cacheKey = key ?: return
        if (chunks.isEmpty()) return
        lastSaved = System.currentTimeMillis()
        val data = JSONObject()
        for ((index, events) in chunks) {
            data.put(index.toString(), JSONArray().also { list ->
                events.forEach { e ->
                    list.put(JSONArray().put(e.start).put(e.end).put(e.midi).put(e.confidence).put(e.loudness).put(e.speech).put(e.cents))
                }
            })
        }
        try {
            val temp = File(dir, "$cacheKey.tmp")
            temp.writeText(data.toString())
            temp.renameTo(file(cacheKey))
        } catch (error: Exception) {
            Log.w("SlowDreamer", "Could not save notes", error)
        }
    }
}
