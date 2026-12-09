package com.pmwp.slowdreamer.core

import org.json.JSONArray
import org.json.JSONObject
import java.io.File

class Marker(var time: Double, var label: String = "", var color: String = "#ffcc00")

/** One tune and its settings. Field names match the Windows app's saved projects. */
class Track(
    var name: String = "Untitled",
    var mediaPath: String = "",
    var mediaType: String = "audio",
    var speed: Double = 1.0,
    var pitch: Double = 0.0,
    var loopStart: Double? = null,
    var loopEnd: Double? = null,
    var markers: MutableList<Marker> = mutableListOf(),
    var notes: String = "",
    var cropRegion: List<Double>? = null,
    var trimStart: Double = 0.0,
    var trimEnd: Double? = null,
    var bpm: Double? = null,
    var beats: List<Double>? = null,
    var perBar: Int = 4,
    var downbeat: Int = 0,
    var beatLocked: Boolean = true,
    var tuningChecked: Boolean = false,
    var sections: List<Section>? = null,
) {
    fun toJson(): JSONObject = JSONObject().apply {
        put("name", name)
        put("media_path", mediaPath)
        put("media_type", mediaType)
        put("speed", speed)
        put("pitch", pitch)
        putOpt("loop_start", loopStart)
        putOpt("loop_end", loopEnd)
        put("markers", JSONArray().also { list ->
            markers.forEach { marker ->
                list.put(JSONObject().put("time", marker.time).put("label", marker.label).put("color", marker.color))
            }
        })
        put("notes", notes)
        cropRegion?.let { put("crop_region", doubles(it)) }
        put("trim_start", trimStart)
        putOpt("trim_end", trimEnd)
        putOpt("bpm", bpm)
        beats?.let { put("beats", doubles(it)) }
        put("per_bar", perBar)
        put("downbeat", downbeat)
        put("beat_locked", beatLocked)
        put("tuning_checked", tuningChecked)
        sections?.let { list -> put("sections", JSONArray().also { out -> list.forEach { out.put(it.toJson()) } }) }
    }

    companion object {
        /** Builds a track from saved data, ignoring fields from other app versions. */
        fun fromJson(data: JSONObject) = Track(
            name = data.optString("name", "Untitled"),
            mediaPath = data.optString("media_path", ""),
            mediaType = data.optString("media_type", "audio"),
            speed = data.optDouble("speed", 1.0),
            pitch = data.optDouble("pitch", 0.0),
            loopStart = data.optNumber("loop_start"),
            loopEnd = data.optNumber("loop_end"),
            markers = mutableListOf<Marker>().also { list ->
                val saved = data.optJSONArray("markers") ?: return@also
                for (i in 0 until saved.length()) {
                    val item = saved.optJSONObject(i) ?: continue
                    if (!item.has("time")) continue
                    list.add(Marker(item.getDouble("time"), item.optString("label", ""), item.optString("color", "#ffcc00")))
                }
            },
            notes = data.optString("notes", ""),
            cropRegion = data.optJSONArray("crop_region")?.toDoubles(),
            trimStart = data.optDouble("trim_start", 0.0),
            trimEnd = data.optNumber("trim_end"),
            bpm = data.optNumber("bpm"),
            beats = data.optJSONArray("beats")?.toDoubles(),
            perBar = data.optInt("per_bar", 4),
            downbeat = data.optInt("downbeat", 0),
            beatLocked = data.optBoolean("beat_locked", true),
            tuningChecked = data.optBoolean("tuning_checked", false),
            sections = data.optJSONArray("sections")?.let { saved ->
                (0 until saved.length()).mapNotNull { saved.optJSONObject(it)?.let(Section::fromJson) }
            },
        )
    }
}

/** A tune inside a recording of several, with its own tempo and downbeat. */
class Section(val start: Double, val end: Double, var bpm: Double? = null, var downbeat: Int = 0) {
    fun toJson(): JSONObject = JSONObject().put("start", start).put("end", end).put("downbeat", downbeat).putOpt("bpm", bpm)

    companion object {
        fun fromJson(data: JSONObject) =
            Section(data.getDouble("start"), data.getDouble("end"), data.optNumber("bpm"), data.optInt("downbeat", 0))
    }
}

/** Which beats start a bar. Each tune in [sections] has its own downbeat. */
fun barIndexes(beats: List<Double>?, perBar: Int, downbeat: Int, sections: List<Section>? = null): Set<Int> {
    if (beats.isNullOrEmpty() || perBar <= 0) return emptySet()
    if (sections.isNullOrEmpty()) return (Math.floorMod(downbeat, perBar) until beats.size step perBar).toSet()
    val bars = mutableSetOf<Int>()
    for (section in sections) {
        val first = beats.indexOfFirst { it >= section.start }.let { if (it < 0) beats.size else it }
        val last = beats.indexOfFirst { it >= section.end }.let { if (it < 0) beats.size else it }
        val start = first + Math.floorMod(section.downbeat, perBar)
        if (start < last) bars.addAll(start until last step perBar)
    }
    return bars
}

private fun doubles(values: List<Double>) = JSONArray().also { out -> values.forEach { out.put(it) } }

private fun JSONArray.toDoubles() = (0 until length()).map { getDouble(it) }

private fun JSONObject.optNumber(key: String): Double? =
    if (isNull(key)) null else optDouble(key).takeUnless { it.isNaN() }

/** Projects and per-song settings, kept as JSON files. Saved automatically by the app. */
class ProjectStore(root: File) {
    private val projects = File(root, "projects").apply { mkdirs() }
    private val media = File(root, "media_settings").apply { mkdirs() }

    private fun safe(name: String) = java.net.URLEncoder.encode(name, "UTF-8")

    private fun projectFile(name: String) = File(projects, "${safe(name)}.json")

    fun saveSet(name: String, tracks: List<Track>, active: Int) {
        val data = JSONObject().put("version", 2).put("name", name).put("active", active)
            .put("tracks", JSONArray().also { list -> tracks.forEach { list.put(it.toJson()) } })
        writeSafely(projectFile(name), data.toString())
    }

    /** Returns the tracks and which one is active. */
    fun loadSet(name: String): Pair<List<Track>, Int> {
        val file = projectFile(name)
        if (!file.exists()) return emptyList<Track>() to 0
        return try {
            val data = JSONObject(file.readText())
            val saved = data.getJSONArray("tracks")
            val tracks = (0 until saved.length()).mapNotNull { saved.optJSONObject(it)?.let(Track::fromJson) }
            tracks to data.optInt("active", 0).coerceIn(0, maxOf(0, tracks.size - 1))
        } catch (_: org.json.JSONException) {
            emptyList<Track>() to 0
        }
    }

    fun exists(name: String) = projectFile(name).exists()

    fun listNames(): List<String> = (projects.listFiles() ?: emptyArray())
        .filter { it.name.endsWith(".json") }
        .map { java.net.URLDecoder.decode(it.name.removeSuffix(".json"), "UTF-8") }
        .sortedBy { it.lowercase() }

    fun delete(name: String) {
        projectFile(name).delete()
    }

    /** Settings follow a song by its name and size, not where it is, so they survive moving it. */
    private fun mediaFile(displayName: String, size: Long) = File(media, "${safe("${displayName.lowercase()}::$size")}.json")

    fun saveMediaSettings(displayName: String, size: Long, track: Track) =
        writeSafely(mediaFile(displayName, size), track.toJson().toString())

    fun loadMediaSettings(displayName: String, size: Long): Track? {
        val file = mediaFile(displayName, size)
        if (!file.exists()) return null
        return try {
            Track.fromJson(JSONObject(file.readText()))
        } catch (_: org.json.JSONException) {
            null
        }
    }

    private fun writeSafely(file: File, text: String) {
        val temp = File(file.parentFile, "${file.name}.tmp")
        temp.writeText(text)
        if (!temp.renameTo(file)) {
            file.delete()
            temp.renameTo(file)
        }
    }
}
