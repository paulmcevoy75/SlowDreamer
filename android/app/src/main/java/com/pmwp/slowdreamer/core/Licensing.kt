package com.pmwp.slowdreamer.core

import android.content.Context
import android.content.SharedPreferences
import android.os.Build
import android.util.Log
import com.google.android.gms.auth.blockstore.Blockstore
import com.google.android.gms.auth.blockstore.StoreBytesData
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.time.LocalDate
import java.util.UUID

/**
 * Licence key check and the trial screen schedule, as on Windows.
 *
 * Until [SALES_LIVE] is true (once a store and its product exist) the trial
 * screen runs as a demonstration: it appears on schedule, but its X closes it at
 * any time. In the final build it can't be closed until the wait is over.
 */
object Licensing {
    const val SALES_LIVE = false
    private const val FIRST_RUN = "license/first_run"
    private const val KEY = "license/key"
    private const val INSTANCE = "license/instance"
    private const val ACTIVATE_URL = "https://api.lemonsqueezy.com/v1/licenses/activate"
    private const val SECONDS_PER_MONTH = 30L * 24 * 3600
    const val TEST_BUILD_DAYS = 14
    const val TEST_BUILD_WARNING_DAYS = 3

    fun isLicensed(prefs: SharedPreferences) = prefs.getString(KEY, "").orEmpty().isNotEmpty()

    fun monthsOfUse(prefs: SharedPreferences): Int {
        var first = prefs.getLong(FIRST_RUN, 0L)
        val now = System.currentTimeMillis() / 1000
        if (first == 0L) {
            first = now
            prefs.edit().putLong(FIRST_RUN, first).apply()
        }
        return (maxOf(0L, now - first) / SECONDS_PER_MONTH).toInt()
    }

    /** 3 seconds in the first month, 3 more each month, up to 15. */
    fun secondsForMonth(months: Int) = minOf(15, 3 * (months + 1))

    fun splashSeconds(prefs: SharedPreferences) = secondsForMonth(monthsOfUse(prefs))

    fun nagActive(prefs: SharedPreferences) = !isLicensed(prefs)

    fun canSkipWait() = !SALES_LIVE

    /**
     * Days until this test build stops. The build date is written during the
     * GitHub build. Take this out of the final build.
     */
    fun testBuildDaysLeft(buildDate: String, today: LocalDate = LocalDate.now()): Int? {
        val built = runCatching { LocalDate.parse(buildDate) }.getOrNull() ?: return null
        return TEST_BUILD_DAYS - (today.toEpochDay() - built.toEpochDay()).toInt()
    }

    /** Activates a key with the store. Returns null, or an error message. Call off the main thread. */
    fun activate(prefs: SharedPreferences, key: String): String? {
        val instance = prefs.getString(INSTANCE + "_name", null) ?: UUID.randomUUID().toString().also {
            prefs.edit().putString(INSTANCE + "_name", it).apply()
        }
        val body = "license_key=${URLEncoder.encode(key.trim(), "UTF-8")}&instance_name=${URLEncoder.encode("${Build.MODEL} $instance", "UTF-8")}"
        return try {
            val connection = URL(ACTIVATE_URL).openConnection() as HttpURLConnection
            connection.requestMethod = "POST"
            connection.connectTimeout = 15000
            connection.readTimeout = 15000
            connection.doOutput = true
            connection.setRequestProperty("Accept", "application/json")
            connection.setRequestProperty("Content-Type", "application/x-www-form-urlencoded")
            connection.outputStream.use { it.write(body.toByteArray()) }
            val ok = connection.responseCode in 200..299
            val text = (if (ok) connection.inputStream else connection.errorStream)?.bufferedReader()?.use { it.readText() }.orEmpty()
            val result = runCatching { JSONObject(text) }.getOrNull()
            if (!ok || result?.optBoolean("activated") != true) {
                result?.optString("error")?.takeIf { it.isNotEmpty() } ?: "That key was not accepted."
            } else {
                prefs.edit()
                    .putString(KEY, key.trim())
                    .putString(INSTANCE, result.optJSONObject("instance")?.optString("id").orEmpty())
                    .apply()
                null
            }
        } catch (_: IOException) {
            "Could not reach the licence server. Check your connection."
        }
    }
}

/**
 * Self-imposed blocks (streaming, note finder, rhythm finder) with no early exit.
 *
 * End times live in the app's settings and in Google's Block Store, which keeps
 * a little data on the phone even when the app is uninstalled, so a block
 * survives reinstalling. Winding the clock back does not shorten a block: the
 * latest time ever seen is used.
 */
class Blocks(context: Context, private val prefs: SharedPreferences) {
    companion object {
        const val YOUTUBE = "youtube"
        const val NOTES = "notes"
        const val RHYTHM = "rhythm"
        private const val SEEN = "youtube/last_seen"
        private val KEYS = mapOf(YOUTUBE to "youtube/block_until", NOTES to "blocks/notes_until", RHYTHM to "blocks/rhythm_until")
        val TITLES = listOf(YOUTUBE to "Streaming (YouTube)", NOTES to "Note finder", RHYTHM to "Rhythm finder and drums")
        const val INFO = "The goal of SlowDreamer is to have a very effective slowdowner that works with all sorts of files. " +
            "While it will work with different streaming media, much of its best functionality will not work. " +
            "Additionally, while practicing, the creators find that staying offline is very beneficial. " +
            "We don't want to offer an additional way to get online and waste time. " +
            "So if you'd like, you can choose to block streaming media functionality for as long as you like. " +
            "Buy, borrow, burn or download the audio and video you want to work on and have a concentrated " +
            "experience with it if it so pleases you."
    }

    private val store = runCatching { Blockstore.getClient(context) }.getOrNull()

    /** Brings back blocks (and the first-run date) kept from before a reinstall. */
    fun restore(done: () -> Unit) {
        val client = store ?: return done()
        client.retrieveBytes()
            .addOnSuccessListener { bytes ->
                runCatching {
                    if (bytes != null && bytes.isNotEmpty()) {
                        val saved = JSONObject(String(bytes))
                        val edit = prefs.edit()
                        for (key in KEYS.values + SEEN) {
                            val value = saved.optLong(key, 0L)
                            if (value > prefs.getLong(key, 0L)) edit.putLong(key, value)
                        }
                        val first = saved.optLong("license/first_run", 0L)
                        val mine = prefs.getLong("license/first_run", 0L)
                        if (first > 0 && (mine == 0L || first < mine)) edit.putLong("license/first_run", first)
                        edit.apply()
                    }
                }
                done()
            }
            .addOnFailureListener {
                Log.w("SlowDreamer", "Block Store unavailable", it)
                done()
            }
    }

    private fun backup() {
        val client = store ?: return
        val data = JSONObject()
        for (key in KEYS.values + SEEN) data.put(key, prefs.getLong(key, 0L))
        data.put("license/first_run", prefs.getLong("license/first_run", 0L))
        client.storeBytes(StoreBytesData.Builder().setBytes(data.toString().toByteArray()).build())
            .addOnFailureListener { Log.w("SlowDreamer", "Could not keep blocks in Block Store", it) }
    }

    private fun now(): Double {
        val seen = prefs.getLong(SEEN, 0L).toDouble()
        val now = maxOf(System.currentTimeMillis() / 1000.0, seen)
        if (now > seen + 60) prefs.edit().putLong(SEEN, now.toLong()).apply()
        return now
    }

    /** The block's end as a UNIX time, or null when the feature is allowed. */
    fun until(feature: String): Double? {
        val until = prefs.getLong(KEYS.getValue(feature), 0L).toDouble()
        return if (until > 0 && now() < until) until else null
    }

    /** Blocks for [seconds]; an existing longer block is kept. */
    fun start(feature: String, seconds: Long): Double {
        val until = maxOf(until(feature) ?: 0.0, now() + seconds)
        prefs.edit().putLong(KEYS.getValue(feature), kotlin.math.ceil(until).toLong()).putLong(SEEN, now().toLong()).commit()
        backup()
        return until
    }

    fun keepFirstRun() = backup()
}
