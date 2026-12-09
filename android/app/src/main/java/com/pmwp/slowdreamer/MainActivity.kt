package com.pmwp.slowdreamer

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.res.Configuration
import android.graphics.RectF
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.InputType
import android.text.TextUtils
import android.view.Gravity
import android.view.Menu
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.graphics.Color
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import com.pmwp.slowdreamer.core.AudioEngine
import com.pmwp.slowdreamer.core.BeatThis
import com.pmwp.slowdreamer.core.Beats
import com.pmwp.slowdreamer.core.Blocks
import com.pmwp.slowdreamer.core.DecodedMedia
import com.pmwp.slowdreamer.core.Drums
import com.pmwp.slowdreamer.core.Exporter
import com.pmwp.slowdreamer.core.Licensing
import com.pmwp.slowdreamer.core.Marker
import com.pmwp.slowdreamer.core.MediaCache
import com.pmwp.slowdreamer.core.NoteEvent
import com.pmwp.slowdreamer.core.OnnxBeatNetwork
import com.pmwp.slowdreamer.core.NoteService
import com.pmwp.slowdreamer.core.ProjectStore
import com.pmwp.slowdreamer.core.SAMPLE_RATE
import com.pmwp.slowdreamer.core.Section
import com.pmwp.slowdreamer.core.BeatFollow
import com.pmwp.slowdreamer.core.Track
import com.pmwp.slowdreamer.core.barIndexes
import com.pmwp.slowdreamer.ui.Colors
import com.pmwp.slowdreamer.ui.DrumsPanel
import com.pmwp.slowdreamer.ui.NotesPanel
import com.pmwp.slowdreamer.ui.PanBar
import com.pmwp.slowdreamer.ui.PanelHost
import com.pmwp.slowdreamer.ui.Trainer
import com.pmwp.slowdreamer.ui.TrainerHost
import com.pmwp.slowdreamer.ui.ResetSlider
import com.pmwp.slowdreamer.ui.VideoPanel
import com.pmwp.slowdreamer.ui.WaveformView
import com.pmwp.slowdreamer.ui.addWeighted
import com.pmwp.slowdreamer.ui.adjustDialog
import com.pmwp.slowdreamer.ui.button
import com.pmwp.slowdreamer.ui.column
import com.pmwp.slowdreamer.ui.dpx
import com.pmwp.slowdreamer.ui.label
import com.pmwp.slowdreamer.ui.row
import com.pmwp.slowdreamer.ui.setButtonOn
import com.pmwp.slowdreamer.ui.showAbout
import com.pmwp.slowdreamer.ui.showBlocks
import com.pmwp.slowdreamer.ui.showTrialScreen
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.Locale
import kotlin.math.abs
import kotlin.math.floor
import kotlin.math.ln
import kotlin.math.roundToInt

private const val SPEED_MIN = 10
private const val SPEED_MAX = 190
private const val EMPTY_MESSAGE = "Open a song or video with Open, or from another app"

/**
 * The song window, laid out like the Windows one: the ☰ menu (File, Edit, View,
 * Tools, Help), the Project box and its songs, a row of tools, the video, the
 * waveform with its zoom, and the transport, speed and pitch. Upright the parts
 * stack; sideways (or on a tablet) the picture and waveform sit beside the controls.
 */
class MainActivity : AppCompatActivity(), WaveformView.Listener, PanelHost, TrainerHost {
    private enum class TrimState { NONE, EDITING, COMMITTED }

    private val engine = AudioEngine()
    private val ui = Handler(Looper.getMainLooper())
    private lateinit var cache: MediaCache
    private lateinit var store: ProjectStore
    private lateinit var notes: NoteService
    private lateinit var prefs: android.content.SharedPreferences
    private lateinit var blocks: Blocks
    private val decoding = java.util.concurrent.Executors.newSingleThreadExecutor()
    private val jobs = java.util.concurrent.Executors.newSingleThreadExecutor()

    // Views
    private lateinit var root: LinearLayout
    private lateinit var topBar: View
    private lateinit var toolRow: View
    private lateinit var waveArea: View
    private lateinit var transport: View
    private lateinit var speedRow: View
    private lateinit var pitchRow: View
    private lateinit var menuButton: View
    private lateinit var projectButton: Button
    private lateinit var songButton: Button
    private lateinit var trimButton: Button
    private lateinit var notesButton: Button
    private lateinit var beatButton: Button
    private lateinit var drumsButton: Button
    private lateinit var fullButton: Button
    private lateinit var waveform: WaveformView
    private lateinit var panBar: PanBar
    private lateinit var video: VideoPanel
    private lateinit var notesPanel: NotesPanel
    private lateinit var drumsPanel: DrumsPanel
    private lateinit var timeLabel: TextView
    private lateinit var statusLabel: TextView
    private lateinit var zoomLabel: TextView
    private lateinit var playButton: Button
    private lateinit var loopRow: LinearLayout
    private lateinit var speedSlider: ResetSlider
    private lateinit var speedValue: Button
    private lateinit var pitchValue: TextView
    private lateinit var centsButton: Button

    // The song and its settings
    private var media: DecodedMedia? = null
    private var mediaUri: Uri? = null
    private var track = Track()
    private var openingTrack: Track? = null
    @Volatile private var openToken = 0
    private var speedPercent = 100.0
    private var pitchHalves = 0
    private var cents = 0
    private var trimState = TrimState.NONE
    private var tool: View? = null
    private var notesStarted = false
    private var breaks: List<Double> = emptyList()
    private var clicks = false
    private var tuneBpm: Double? = null

    // Projects
    private var project: String? = null
    private var projectTracks = mutableListOf<Track>()
    private var active = 0

    // Screen and sound
    private var noisyRegistered = false
    private var fullScreen = false
    private var videoOnly = false
    private var sharpen = false
    private var pendingSave: ByteArray? = null
    private var pendingExport: ((Uri) -> Unit)? = null
    private val clearStatus = Runnable { statusLabel.text = "" }

    private val openFiles = registerForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        for (uri in uris) {
            try {
                contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION)
            } catch (_: SecurityException) {
                // This provider only lends the file until the app closes.
            }
        }
        if (uris.isNotEmpty()) openChosen(uris)
    }

    private val saveDocument = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        val bytes = pendingSave
        val export = pendingExport
        pendingSave = null
        pendingExport = null
        val uri = result.data?.data
        if (result.resultCode != RESULT_OK || uri == null) return@registerForActivityResult
        if (export != null) export(uri)
        if (bytes != null) {
            try {
                contentResolver.openOutputStream(uri)?.use { it.write(bytes) }
                status("Saved.")
            } catch (error: Exception) {
                toast("Could not save: ${error.message}")
            }
        }
    }

    private val focusRequest by lazy {
        AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN)
            .setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                    .build(),
            )
            .setOnAudioFocusChangeListener { change ->
                if (change == AudioManager.AUDIOFOCUS_LOSS || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT) pause()
            }
            .build()
    }

    /** Stops the music coming out of the speaker when headphones are unplugged. */
    private val noisy = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) = pause()
    }

    private var onScreen = true

    private val ticker = object : Runnable {
        override fun run() {
            val playing = engine.playing
            if (!onScreen) return  // nothing to draw; it starts again when the app comes back
            val now = engine.positionSeconds
            waveform.setPosition(now)
            video.follow(now, speedPercent / 100.0, playing)
            notes.setPosition(now)
            followTune(now)
            updateTime()
            if (playing) ui.postDelayed(this, 33)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        cache = MediaCache(this)
        store = ProjectStore(filesDir)
        prefs = getSharedPreferences("slowdreamer", MODE_PRIVATE)
        blocks = Blocks(this, prefs)
        notes = NoteService(this)
        notes.onUpdate = { events, done -> notesFound(events, done) }
        notes.onError = { toast(it) }
        engine.onFinished = { onFinishedPlaying() }
        engine.onError = { toast(it) }
        engine.performance = prefs.getString("performance", "auto") ?: "auto"
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                when {
                    waveform.pickDownbeat -> waveform.pickDownbeat = false
                    videoOnly -> setVideoOnly(false)
                    fullScreen -> setFullScreen(false)
                    else -> {
                        isEnabled = false
                        onBackPressedDispatcher.onBackPressed()
                        isEnabled = true
                    }
                }
            }
        })
        buildViews()
        arrange()
        refreshProjectBox()
        // A song opened from another app must not reopen itself when Android brings the app back.
        val fromHistory = intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0
        val opened = savedInstanceState == null && !fromHistory && intent?.action == Intent.ACTION_VIEW
        if (opened) handleIntent(intent) else reopenLast()
        if (savedInstanceState == null) startUp()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIntent(intent)
    }

    private fun handleIntent(intent: Intent?) {
        if (intent?.action == Intent.ACTION_VIEW) intent.data?.let { openChosen(listOf(it)) }
    }

    // ----- building the screen ------------------------------------------------

    private fun buildViews() {
        waveform = WaveformView(this, this)
        waveform.keepCentered = prefs.getBoolean("waveform/follow", true)
        waveform.setMessage(EMPTY_MESSAGE)
        panBar = PanBar(this) { fraction -> waveform.viewStartFraction = fraction }
        panBar.visibility = View.GONE
        video = VideoPanel(this, onError = { toast(it) }, onCrop = { region ->
            track.cropRegion = region?.let {
                listOf(it.left.toDouble(), it.top.toDouble(), it.width().toDouble(), it.height().toDouble())
            }
            saveSettings()
        })
        video.visibility = View.GONE
        notesPanel = NotesPanel(this, this, prefs)
        drumsPanel = DrumsPanel(this, this)

        menuButton = button("☰") { showMainMenu(menuButton) }
        projectButton = button("Project: None ▾") { showProjectMenu() }
        songButton = button("No song") { showSongMenu() }.apply {
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            gravity = Gravity.CENTER_VERTICAL or Gravity.START
        }
        topBar = row().apply {
            addView(menuButton)
            addView(projectButton)
            addWeighted(songButton)
        }
        spaceButtons(topBar)

        trimButton = button("Trim") { trimPressed() }
        notesButton = button("Show Notes") { notesPressed() }
        beatButton = button("Beat") { beatPressed() }
        drumsButton = button("Drums") { drumsPressed() }
        fullButton = button("Full screen") { setFullScreen(!fullScreen) }
        // As on Windows: one Analyze button for notes and drums; Beat stays its own button.
        lateinit var analyzeButton: Button
        analyzeButton = button("Analyze ▾") {
            val menu = PopupMenu(this, analyzeButton)
            menu.menu.add(if (tool === notesPanel) "Hide the notes" else "Find and show the notes").setOnMenuItemClickListener { notesPressed(); true }
            menu.menu.add(if (tool === drumsPanel) "Hide the drums" else "Find and show the drums").setOnMenuItemClickListener { drumsPressed(); true }
            menu.show()
        }
        // The phone version (owner, 17 Nov): beat finding and looping by the beat; no notes, drums, splitting or export.
        val tools = row(
            button("Open") { chooseFiles() },
            trimButton, beatButton,
            button("YouTube") { openYouTube() },
            fullButton,
        )
        spaceButtons(tools)
        toolRow = HorizontalScrollView(this).apply {
            isHorizontalScrollBarEnabled = false
            addView(tools)
        }

        timeLabel = label("0:00.0 / 0:00.0", 14f, bold = true).apply { setPadding(dpx(4), 0, dpx(8), 0) }
        statusLabel = label("", 12f).apply {
            setTextColor(Colors.TEXT_DIM)
            maxLines = 2
            ellipsize = TextUtils.TruncateAt.END
        }
        zoomLabel = label("1.0x", 12f).apply { setTextColor(Colors.TEXT_DIM); setPadding(dpx(4), 0, dpx(2), 0) }
        val zoomBar = row(
            small("−") { zoom(1 / 1.25) },
            small("+") { zoom(1.25) },
            small("Fit") { waveform.zoomFit() },
            zoomLabel,
        )
        waveArea = column().apply {
            addView(row().apply {
                addView(timeLabel)
                addWeighted(statusLabel)
                addView(zoomBar)
            })
            addWeighted(waveform)
            addView(panBar, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dpx(14)))
        }

        playButton = button("Play") { togglePlay() }
        transport = row().apply {
            addWeighted(playButton, 1.4f)
            addWeighted(button("Stop") { stop() })
            addWeighted(button("◀") { stepFrame(-1) }, 0.7f)
            addWeighted(button("▶") { stepFrame(1) }, 0.7f)
            addWeighted(button("S") { addSectionMarker() }, 0.7f)
        }
        spaceButtons(transport)
        // Loop by the bar (owner, 17 Nov): from the start of the bar playing now, 1, 2 or 4 bars.
        loopRow = row().apply {
            addView(label("Loop", 13f).apply { minWidth = dpx(52) })
            addWeighted(button("1 bar") { loopBars(1) })
            addWeighted(button("2 bars") { loopBars(2) })
            addWeighted(button("4 bars") { loopBars(4) })
            addWeighted(button("Off") { clearLoop() }, 0.7f)
            addWeighted(button("Trainer") { openTrainer() }, 1.1f)
        }
        spaceButtons(loopRow)

        speedValue = button("100%") { openSpeedAdjustment() }
        speedSlider = ResetSlider(this, SPEED_MAX - SPEED_MIN, 100 - SPEED_MIN, onReset = { resetSpeed() }, onMove = { speedSliderMoved(it) })
        speedRow = row().apply {
            addView(label("Speed", 13f).apply { minWidth = dpx(52) })
            addWeighted(speedSlider)
            addView(speedValue, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dpx(44)))
        }

        pitchValue = label("0 st", 14f).apply { minWidth = dpx(56); gravity = Gravity.CENTER }
        centsButton = button("Cents 0¢") { openCentsAdjustment() }
        pitchRow = row().apply {
            addView(label("Pitch", 13f).apply { minWidth = dpx(52) })
            addView(button("−") { setPitchHalves(pitchHalves - 1) }, LinearLayout.LayoutParams(dpx(48), dpx(44)))
            addView(pitchValue)
            addView(button("+") { setPitchHalves(pitchHalves + 1) }, LinearLayout.LayoutParams(dpx(48), dpx(44)))
            addView(View(this@MainActivity), LinearLayout.LayoutParams(0, 1, 1f))
            addView(centsButton, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dpx(44)))
        }
        pitchValue.setOnClickListener { setPitchHalves(0) }

        root = column().apply { setBackgroundColor(Colors.BACKGROUND) }
        setContentView(FrameLayout(this).apply {
            fitsSystemWindows = true
            setBackgroundColor(Colors.BACKGROUND)
            addView(root)
        })
    }

    private fun small(text: String, action: () -> Unit) = button(text, action).apply {
        minWidth = dpx(40)
        minimumWidth = dpx(40)
        minHeight = dpx(36)
        minimumHeight = dpx(36)
        setPadding(dpx(6), 0, dpx(6), 0)
    }

    private fun spaceButtons(group: View) {
        if (group is ViewGroup) for (i in 0 until group.childCount) spaceButtons(group.getChildAt(i))
        if (group is Button) (group.layoutParams as? ViewGroup.MarginLayoutParams)?.setMargins(dpx(2), dpx(2), dpx(2), dpx(2))
    }

    /** Upright: everything in one column. Sideways or on a big screen: picture and waveform beside the controls. */
    private fun arrange() {
        val wide = resources.configuration.orientation == Configuration.ORIENTATION_LANDSCAPE
        for (view in listOf(topBar, toolRow, video, waveArea, transport, speedRow, pitchRow, notesPanel, drumsPanel)) {
            (view.parent as? ViewGroup)?.removeView(view)
        }
        root.removeAllViews()
        root.setPadding(dpx(6), dpx(6), dpx(6), dpx(6))
        val showPicture = video.visibility == View.VISIBLE
        if (videoOnly && showPicture) {
            root.setPadding(0, 0, 0, 0)
            root.addWeighted(video)
            return
        }
        root.addView(topBar)
        root.addView(toolRow)
        if (wide) {
            val controls = column().apply {
                addView(transport)
                addView(loopRow)
                addView(speedRow)
                addView(pitchRow)
            }
            val scroller = ScrollView(this).apply { addView(controls) }
            val left = column().apply {
                if (showPicture) addWeighted(video, 1.6f)
                tool?.let { addWeighted(it, 1.4f) }
                addWeighted(waveArea)
            }
            root.addWeighted(LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                addWeighted(left, 1.3f)
                addWeighted(scroller, 1f)
                (left.layoutParams as LinearLayout.LayoutParams).height = ViewGroup.LayoutParams.MATCH_PARENT
                (scroller.layoutParams as LinearLayout.LayoutParams).height = ViewGroup.LayoutParams.MATCH_PARENT
            })
        } else {
            if (showPicture) root.addWeighted(video, 1.2f)
            tool?.let { root.addWeighted(it, 1.3f) }
            root.addWeighted(waveArea)
            root.addView(transport)
            root.addView(loopRow)
            root.addView(speedRow)
            root.addView(pitchRow)
        }
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        arrange()
    }

    /** A short message where the desktop shows its status bar. */
    private fun status(text: String, millis: Long = 4000) {
        statusLabel.text = text
        ui.removeCallbacks(clearStatus)
        if (millis > 0) ui.postDelayed(clearStatus, millis)
    }

    // ----- the ☰ menu -------------------------------------------------------------

    private fun showMainMenu(anchor: View) {
        val popup = PopupMenu(this, anchor)
        val menu = popup.menu
        fun Menu.item(text: String, enabled: Boolean = true, action: () -> Unit) =
            add(text).apply { isEnabled = enabled }.setOnMenuItemClickListener { action(); true }
        val open = media != null

        val file = menu.addSubMenu("File")
        file.item("Open…") { chooseFiles() }
        val recentMenu = file.addSubMenu("Open Recent")
        val recent = songList("recent")
        if (recent.isEmpty()) recentMenu.item("No recent files", enabled = false) {}
        for ((uri, name) in recent) recentMenu.item(name) { openChosen(listOf(uri)) }
        val favoritesMenu = file.addSubMenu("Favorites")
        val favorites = songList("favorites")
        val current = mediaUri
        if (open && current != null && favorites.none { it.first == current }) {
            favoritesMenu.item("Add Current Song to Favorites") { remember("favorites", current, media!!.displayName); status("Added to Favorites.") }
        }
        if (favorites.isEmpty()) favoritesMenu.item("No saved favorites", enabled = false) {}
        for ((uri, name) in favorites) favoritesMenu.item(name) { openChosen(listOf(uri)) }
        if (favorites.isNotEmpty()) {
            val remove = favoritesMenu.addSubMenu("Remove Favorite")
            for ((uri, name) in favorites) remove.item(name) { writeSongs("favorites", favorites.filter { it.first != uri }) }
        }
        file.item("Save as a Project…", enabled = open && project == null) { newProject() }
        file.item("Settings…") { showSettings() }
        file.item("Close Song", open) { closeSong() }

        val edit = menu.addSubMenu("Edit")
        edit.item(trimButton.text.toString(), open) { trimPressed() }
        edit.item("Add Section Marker (S)", open) { addSectionMarker() }
        edit.item("Add Marker Here…", open) { askMarker(engine.positionSeconds) }
        edit.item("Clear Loop", open && waveform.loopStart != null) { clearLoop() }
        edit.item("Step Back One Frame", open) { stepFrame(-1) }
        edit.item("Step Forward One Frame", open) { stepFrame(1) }

        val view = menu.addSubMenu("View")
        view.item(if (fullScreen) "Exit Full Screen" else "Full Screen") { setFullScreen(!fullScreen) }
        if (video.hasVideo) {
            view.item("Video Only (full screen)") { setVideoOnly(true) }
            if (video.canSharpen) view.item(if (sharpen) "Sharpen Off" else "Sharpen Video") {
                sharpen = !sharpen
                video.setSharpen(sharpen)
            }
        }
        view.item("Zoom In", open) { zoom(1.25) }
        view.item("Zoom Out", open) { zoom(1 / 1.25) }
        view.item("Fit Waveform", open) { waveform.zoomFit() }

        val tools = menu.addSubMenu("Tools")
        tools.item("Beat…") { beatPressed() }
        tools.item("Trainer…", open) { openTrainer() }
        tools.item("YouTube…") { openYouTube() }
        tools.item("Blocks…") { showBlocks(blocks) { applyBlocks() } }

        val help = menu.addSubMenu("Help")
        help.item("Gestures and Tips") { showGestures() }
        help.item("About SlowDreamer") { showAbout(prefs, BuildConfig.VERSION_NAME, BuildConfig.BUILD_DATE) { ui.removeCallbacks(hourly) } }
        val trial = help.addSubMenu("Show Trial Screen")
        trial.item("As it is now") { showTrialScreen(prefs, Licensing.splashSeconds(prefs)) { ui.removeCallbacks(hourly) } }
        for (month in 1..5) trial.item("Month ${month + 1}") { showTrialScreen(prefs, Licensing.secondsForMonth(month), month) { ui.removeCallbacks(hourly) } }
        popup.show()
    }

    private fun showGestures() {
        val text = """
            Waveform
            • Tap: jump there (leaves a loop)
            • Double-tap: play from there
            • Drag across: make a loop
            • Drag the middle of a loop: move it; drag an edge: change its start or end
            • Drag the red triangle: scrub; slide your finger down below the waveform for frame-by-frame
            • Drag a marker's flag: move it
            • Hold a marker: delete or rename it; hold elsewhere: add a labelled marker
            • Tap the top strip between two section markers: loop that section
            • Pinch: zoom; the bar underneath moves through the song

            Video
            • Drag a box: zoom into it; pinch to zoom; two fingers move
            • ↶ ↷ step back and forward through zooms; ✕ shows the full picture

            Buttons
            • S: section marker (with a loop: at both of its ends)
            • ◀ ▶: step one frame
            • Tap a slider's handle to reset it (speed to 100% or the original BPM)
            • Tap the speed or cents value for the larger control in 1-step changes
            • Tap the pitch value to return it to 0
            • Back: leaves full screen or the downbeat pick
        """.trimIndent()
        AlertDialog.Builder(this).setTitle("Gestures and tips")
            .setView(ScrollView(this).apply { addView(label(text, 14f).apply { setPadding(dpx(20), dpx(8), dpx(20), dpx(8)) }) })
            .setPositiveButton("OK", null).show()
    }

    // ----- opening songs -------------------------------------------------------

    private fun chooseFiles() = openFiles.launch(arrayOf("audio/*", "video/*"))

    /** Songs picked by the user. In a project the app asks "Add to project?", as on Windows. */
    private fun openChosen(uris: List<Uri>) {
        val name = project
        if (name == null) {
            if (uris.size == 1) return openMedia(uris[0])
            AlertDialog.Builder(this)
                .setTitle("${uris.size} songs")
                .setMessage("Make a project of these songs, so you can switch between them? Projects save themselves.")
                .setPositiveButton("Make a project") { _, _ ->
                    askName("New project", "") { projectName ->
                        if (store.exists(projectName)) return@askName toast("A project called $projectName already exists.")
                        saveSettings()
                        project = projectName
                        projectTracks = uris.map(::trackFor).toMutableList()
                        active = 0
                        saveProject()
                        refreshProjectBox()
                        switchTrack(0)
                    }
                }
                .setNegativeButton("Open the first") { _, _ -> openMedia(uris[0]) }
                .show()
            return
        }
        val names = uris.joinToString(", ") { cache.describe(it).first }
        AlertDialog.Builder(this)
            .setTitle("Add to project?")
            .setMessage("Add $names to the project $name?")
            .setPositiveButton("Add") { _, _ ->
                saveSettings()
                val first = projectTracks.size
                projectTracks.addAll(uris.map(::trackFor))
                saveProject()
                switchTrack(first)
            }
            .setNegativeButton("Open on its own") { _, _ ->
                saveSettings()
                leaveProject()
                openMedia(uris[0])
            }
            .show()
    }

    /** A song keeps the loops, markers and settings it already had. */
    private fun trackFor(uri: Uri): Track {
        val (songName, size) = cache.describe(uri)
        val track = store.loadMediaSettings(songName, size) ?: Track()
        track.name = songName
        track.mediaPath = uri.toString()
        return track
    }

    private fun openMedia(uri: Uri, fromProject: Track? = null) {
        saveSettings()
        unloadMedia()
        openingTrack = fromProject
        val token = ++openToken
        val name = fromProject?.name?.takeIf { it.isNotEmpty() } ?: cache.describe(uri).first
        songButton.text = if (project != null) "$name ▾" else name
        waveform.setMessage("Reading $name…")
        decoding.execute {
            try {
                val decoded = cache.open(uri) { percent ->
                    if (token != openToken) throw java.util.concurrent.CancellationException()
                    ui.post { if (token == openToken) waveform.setMessage("Reading $name… $percent%") }
                }
                ui.post { if (token == openToken) mediaReady(uri, decoded) }
            } catch (_: java.util.concurrent.CancellationException) {
                // Another file was opened meanwhile.
            } catch (error: Exception) {
                android.util.Log.e("SlowDreamer", "Could not open $uri", error)
                ui.post {
                    if (token == openToken) {
                        waveform.setMessage("Could not open $name. Open it again with Open; Android may have withdrawn access.")
                    }
                }
            }
        }
    }

    private fun unloadMedia() {
        pause()
        engine.load(null)
        engine.setClicks(null)
        media = null
        mediaUri = null
        notes.clear()
        notesStarted = false
        notesPanel.reset()
        drumsPanel.setHits(emptyList())
        drumsPanel.setStatus("")
        breaks = emptyList()
        tuneBpm = null
        clicks = false
        video.close()
        video.visibility = View.GONE
        waveform.setAudio(null, 0.0)
        onViewChanged()
        trimState = TrimState.NONE
        refreshTrimButton()
        arrange()
    }

    private fun mediaReady(uri: Uri, decoded: DecodedMedia) {
        media = decoded
        mediaUri = uri
        engine.load(decoded.source)
        val duration = decoded.source.length / SAMPLE_RATE.toDouble()
        waveform.setAudio(decoded.peaks, duration)
        onViewChanged()
        track = openingTrack ?: store.loadMediaSettings(decoded.displayName, decoded.byteSize) ?: Track()
        openingTrack = null
        track.name = decoded.displayName
        track.mediaPath = uri.toString()
        track.mediaType = if (decoded.hasVideo) "video" else "audio"
        remember("recent", uri, decoded.displayName, limit = 12)
        prefs.edit().putString("last/uri", uri.toString()).putString("last/project", project).apply()
        refreshProjectBox()
        showPicture(uri, decoded)
        applyTrack(duration)
        applyBeat()
        if (tool === notesPanel || prefs.getBoolean("notes/prepare", true)) startNotes()
        if (tool === drumsPanel) loadDrums()
        updateTime()
    }

    /** A video shows its picture; audio shows any album cover, otherwise the area closes. */
    private fun showPicture(uri: Uri, decoded: DecodedMedia) {
        video.visibility = View.GONE
        if (decoded.hasVideo) {
            video.visibility = View.VISIBLE
            video.open(uri)
            video.restoreCrop(track.cropRegion)
        } else {
            val cover = try {
                val retriever = android.media.MediaMetadataRetriever()
                try {
                    retriever.setDataSource(this, uri)
                    retriever.embeddedPicture?.let { android.graphics.BitmapFactory.decodeByteArray(it, 0, it.size) }
                } finally {
                    retriever.release()
                }
            } catch (_: RuntimeException) {
                null
            }
            if (cover != null) {
                video.visibility = View.VISIBLE
                video.showCover(cover)
            }
        }
        fullButton.visibility = View.VISIBLE
        arrange()
    }

    private fun applyTrack(duration: Double) {
        setSpeedPercent(track.speed * 100, save = false)
        setPitchTotal(track.pitch, save = false)
        waveform.markers = track.markers
        val end = track.trimEnd
        if (track.trimStart > 0 || (end != null && end < duration)) {
            val stop = end ?: duration
            engine.setTrim(track.trimStart, stop)
            waveform.setTrim(track.trimStart, stop)
            waveform.showOnly(track.trimStart, stop)
            trimState = TrimState.COMMITTED
        } else {
            trimState = TrimState.NONE
        }
        refreshTrimButton()
        val start = track.loopStart
        val stop = track.loopEnd
        if (start != null && stop != null && stop > start) {
            engine.setLoop(start, stop)
            waveform.setLoop(start, stop)
            engine.seek(start)
            waveform.setPosition(start)
            video.seek(start, exact = true)
        }
    }

    private fun saveSettings() {
        val decoded = media ?: return
        track.markers = waveform.markers
        track.speed = speedPercent / 100.0
        track.pitch = pitchSemitones
        track.loopStart = waveform.loopStart
        track.loopEnd = waveform.loopEnd
        store.saveMediaSettings(decoded.displayName, decoded.byteSize, track)
        if (project != null && active in projectTracks.indices && projectTracks[active].mediaPath == track.mediaPath) {
            projectTracks[active] = track
            saveProject()
        }
    }

    /** With something open: close it and keep the app open for the next song. */
    private fun closeSong() {
        trainer?.close()
        trainer = null
        saveSettings()
        leaveProject()
        unloadMedia()
        if (tool != null) setTool(null)
        songButton.text = "No song"
        waveform.setMessage(EMPTY_MESSAGE)
        prefs.edit().remove("last/uri").remove("last/project").apply()
        updateTime()
    }

    // ----- projects ------------------------------------------------------------

    private fun saveProject() {
        val name = project ?: return
        store.saveSet(name, projectTracks, active)
    }

    private fun leaveProject() {
        project = null
        projectTracks = mutableListOf()
        active = 0
        refreshProjectBox()
        prefs.edit().remove("last/project").apply()
    }

    private fun refreshProjectBox() {
        val name = project
        projectButton.text = if (name == null) "Project: None ▾" else "Project: ${if (name.length > 14) name.take(13) + "…" else name} ▾"
        projectButton.setButtonOn(name != null)
        songButton.text = media?.displayName?.let { if (name != null) "$it ▾" else it } ?: if (name != null) "Empty project ▾" else "No song"
    }

    private fun loadProject(name: String) {
        saveSettings()
        val (tracks, index) = store.loadSet(name)
        project = name
        projectTracks = tracks.toMutableList()
        active = index
        refreshProjectBox()
        prefs.edit().putString("last/project", name).apply()
        if (projectTracks.isEmpty()) {
            unloadMedia()
            waveform.setMessage("Project “$name” is empty: open songs to add them")
            refreshProjectBox()
            return
        }
        switchTrack(active)
    }

    private fun switchTrack(index: Int) {
        if (index !in projectTracks.indices) return
        saveSettings()
        active = index
        saveProject()
        val saved = projectTracks[index]
        openMedia(Uri.parse(saved.mediaPath), saved)
    }

    /** The Project box, as on Windows: switch, close, add, organize and delete. */
    private fun showProjectMenu() {
        val popup = PopupMenu(this, projectButton)
        val menu = popup.menu
        val names = store.listNames()
        val current = project
        menu.add(if (current == null) "✓ None" else "None (close the project, keep this song)").setOnMenuItemClickListener {
            if (current != null) {
                saveSettings()
                leaveProject()
                status("Project closed. The song stays open on its own.")
            }
            true
        }
        for (name in names) menu.add(if (name == current) "✓ $name" else name).setOnMenuItemClickListener {
            if (name != current) loadProject(name)
            true
        }
        menu.add("New Project…").setOnMenuItemClickListener { newProject(); true }
        if (current != null) {
            menu.add("Add Files to This Project…").setOnMenuItemClickListener { chooseFiles(); true }
            menu.add("Organize This Project…").setOnMenuItemClickListener { organizeProject(); true }
            menu.add("Rename This Project…").setOnMenuItemClickListener { renameProject(); true }
            menu.add("Close Project").setOnMenuItemClickListener {
                saveSettings()
                leaveProject()
                status("Project closed. The song stays open on its own.")
                true
            }
        }
        if (names.isNotEmpty()) menu.add("Delete a Project…").setOnMenuItemClickListener { deleteProject(names); true }
        popup.show()
    }

    /** The song box beside the project: the project's songs. */
    private fun showSongMenu() {
        if (project == null) {
            if (media == null) chooseFiles()
            return
        }
        val popup = PopupMenu(this, songButton)
        for ((index, item) in projectTracks.withIndex()) {
            popup.menu.add(if (index == active && media != null) "▶ ${item.name}" else item.name).setOnMenuItemClickListener {
                if (index != active || media == null) switchTrack(index)
                true
            }
        }
        popup.menu.add("Add Files to This Project…").setOnMenuItemClickListener { chooseFiles(); true }
        popup.show()
    }

    private fun newProject() {
        askName("New project", "") { name ->
            if (store.exists(name)) return@askName toast("A project called $name already exists.")
            saveSettings()
            project = name
            projectTracks = mutableListOf()
            active = 0
            if (media != null) projectTracks.add(track)
            saveProject()
            refreshProjectBox()
            status(if (media != null) "Project $name made with this song. Open songs to add more." else "Project $name made. Open songs to add them.")
        }
    }

    private fun renameProject() {
        val current = project ?: return
        askName("Rename project", current) { name ->
            if (name == current) return@askName
            if (store.exists(name)) return@askName toast("A project called $name already exists.")
            store.delete(current)
            project = name
            saveProject()
            refreshProjectBox()
        }
    }

    /** Put the songs in order, or take some out of the project. */
    private fun organizeProject() {
        val name = project ?: return
        saveSettings()
        val order = projectTracks.toMutableList()
        val list = column().apply { setPadding(dpx(12), dpx(4), dpx(12), 0) }
        fun redraw() {
            list.removeAllViews()
            for ((index, item) in order.withIndex()) {
                list.addView(row().apply {
                    addWeighted(label(item.name, 15f).apply { maxLines = 1; ellipsize = TextUtils.TruncateAt.END })
                    addView(small("↑") { if (index > 0) { java.util.Collections.swap(order, index, index - 1); redraw() } })
                    addView(small("↓") { if (index < order.size - 1) { java.util.Collections.swap(order, index, index + 1); redraw() } })
                    addView(small("✕") { order.removeAt(index); redraw() })
                })
            }
            if (order.isEmpty()) list.addView(label("No songs. Done leaves the project empty.", 14f))
        }
        redraw()
        AlertDialog.Builder(this).setTitle("Organize $name").setView(ScrollView(this).apply { addView(list) })
            .setPositiveButton("Done") { _, _ ->
                val playing = projectTracks.getOrNull(active)
                projectTracks = order
                if (order.isEmpty()) {
                    active = 0
                    saveProject()
                    unloadMedia()
                    refreshProjectBox()
                    waveform.setMessage("Project “$name” is empty: open songs to add them")
                } else if (playing != null && playing in order) {
                    active = order.indexOf(playing)
                    saveProject()
                } else {
                    active = 0
                    saveProject()
                    switchTrack(0)
                }
            }
            .setNegativeButton("Cancel", null).show()
    }

    private fun deleteProject(names: List<String>) {
        AlertDialog.Builder(this).setTitle("Delete which project?")
            .setItems(names.toTypedArray()) { _, which ->
                val name = names[which]
                AlertDialog.Builder(this).setTitle("Delete $name?")
                    .setMessage("The songs themselves are not deleted, only the project and its loops and markers.")
                    .setPositiveButton("Delete") { _, _ ->
                        store.delete(name)
                        if (project == name) leaveProject()
                    }
                    .setNegativeButton("Cancel", null).show()
            }.show()
    }

    private fun askName(heading: String, start: String, done: (String) -> Unit) {
        val entry = EditText(this).apply { setText(start); selectAll() }
        AlertDialog.Builder(this).setTitle(heading).setView(entry)
            .setPositiveButton("OK") { _, _ -> entry.text.toString().trim().takeIf { it.isNotEmpty() }?.let(done) }
            .setNegativeButton("Cancel", null).show()
    }

    private fun songList(kind: String): List<Pair<Uri, String>> {
        val saved = runCatching { JSONArray(prefs.getString(kind, "[]")) }.getOrDefault(JSONArray())
        return (0 until saved.length()).mapNotNull { i ->
            saved.optJSONObject(i)?.let { Uri.parse(it.getString("uri")) to it.getString("name") }
        }
    }

    private fun remember(kind: String, uri: Uri, name: String, limit: Int = 50) =
        writeSongs(kind, (listOf(uri to name) + songList(kind).filter { it.first != uri }).take(limit))

    private fun writeSongs(kind: String, list: List<Pair<Uri, String>>) {
        prefs.edit().putString(kind, JSONArray().also { out ->
            list.forEach { out.put(JSONObject().put("uri", it.first.toString()).put("name", it.second)) }
        }.toString()).apply()
    }

    /** Comes back to the last project or song, when Android still lets the app read it. */
    private fun reopenLast() {
        val name = prefs.getString("last/project", null)
        if (name != null && store.exists(name)) {
            val (tracks, index) = store.loadSet(name)
            project = name
            projectTracks = tracks.toMutableList()
            active = index
            refreshProjectBox()
            if (projectTracks.isNotEmpty() && canRead(Uri.parse(projectTracks[active].mediaPath))) switchTrack(active)
            return
        }
        val last = prefs.getString("last/uri", null)?.let(Uri::parse) ?: return
        if (canRead(last)) openMedia(last)
    }

    private fun canRead(uri: Uri) = contentResolver.persistedUriPermissions.any { it.uri == uri && it.isReadPermission }

    // ----- playing ---------------------------------------------------------------

    private fun togglePlay() {
        val open = trainer
        if (!engine.playing && open != null && open.canStart()) return open.play()  // the Trainer drives the playing
        if (engine.playing) pause() else play()
    }

    private fun play() {
        if (media == null) {
            chooseFiles()
            return
        }
        val audio = getSystemService(AudioManager::class.java)
        if (audio.requestAudioFocus(focusRequest) != AudioManager.AUDIOFOCUS_REQUEST_GRANTED) return
        if (!noisyRegistered) {
            registerReceiver(noisy, IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY))
            noisyRegistered = true
        }
        engine.play()
        keepPlayingOffScreen()
        playButton.text = "Pause"
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        ui.removeCallbacks(ticker)
        ui.post(ticker)
    }

    private fun pause() {
        engine.pause()
        video.follow(engine.positionSeconds, speedPercent / 100.0, false)
        stoppedPlaying()
    }

    /** Android closes apps that aren't on screen unless they show a notification that music is playing. */
    private fun keepPlayingOffScreen() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !prefs.getBoolean("asked/notifications", false)) {
            prefs.edit().putBoolean("asked/notifications", true).apply()
            requestPermissions(arrayOf(android.Manifest.permission.POST_NOTIFICATIONS), 77)
        }
        PlaybackService.onPauseRequested = { pause() }
        try {
            PlaybackService.start(this, media?.displayName?.substringBeforeLast('.') ?: "SlowDreamer")
        } catch (failure: Exception) {
            android.util.Log.w("SlowDreamer", "Could not keep playing off screen", failure)
        }
    }

    private fun stoppedPlaying() {
        PlaybackService.stop(this)
        playButton.text = "Play"
        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        getSystemService(AudioManager::class.java).abandonAudioFocusRequest(focusRequest)
        if (noisyRegistered) {
            unregisterReceiver(noisy)
            noisyRegistered = false
        }
        notesPanel.setPosition(engine.positionSeconds)
        saveSettings()
    }

    private fun stop() {
        pause()
        val start = waveform.loopStart ?: if (trimState == TrimState.COMMITTED) track.trimStart else 0.0
        seekTo(start)
    }

    private fun onFinishedPlaying() {
        stoppedPlaying()
        video.follow(engine.positionSeconds, speedPercent / 100.0, false)
        waveform.setPosition(engine.positionSeconds)
        updateTime()
    }

    private fun stepFrame(direction: Int) {
        if (media == null) return
        pause()
        val target = engine.positionSeconds + direction / 30.0
        engine.seek(target)
        waveform.setPosition(engine.positionSeconds)
        video.seek(engine.positionSeconds, exact = true)
        updateTime()
    }

    /** Plays from the loop, or the middle of the song, so a tempo can be checked by ear. */
    private fun startListening() {
        val start = waveform.loopStart ?: (engine.durationSeconds / 2)
        engine.seek(start)
        video.seek(start, exact = true)
        play()
    }

    // ----- the Trainer (owner, 21 Nov) ---------------------------------------------------

    private var trainer: Trainer? = null

    private fun openTrainer() {
        if (media == null) return chooseFiles()
        val open = trainer?.takeIf { it.showing } ?: Trainer(this, this).also { trainer = it }
        open.show()
    }

    override val isPlaying get() = engine.playing
    override val selection: Pair<Double, Double>?
        get() {
            val start = waveform.loopStart ?: return null
            val end = waveform.loopEnd ?: return null
            return start to end
        }
    override val tuneSpan get() = (if (trimState == TrimState.COMMITTED) track.trimStart else 0.0) to
        (if (trimState == TrimState.COMMITTED) track.trimEnd ?: engine.durationSeconds else engine.durationSeconds)
    override val tempo get() = referenceBpm()
    override val pitchTotal get() = pitchSemitones
    override fun trainerSpeed(fraction: Double) = setSpeedPercent(fraction * 100, save = false)
    override fun trainerPitch(semitones: Double) = setPitchTotal(semitones, save = false)
    override fun trainerPlayFrom(seconds: Double) {
        seekTo(seconds)
        if (!engine.playing) play()
    }
    override fun trainerPause() = pause()
    override fun trainerResume() = play()
    override fun trainerSeek(seconds: Double) = seekTo(seconds)
    override fun trainerStatus(text: String) = status(text, 6000)

    // ----- speed and pitch ---------------------------------------------------------

    /** The tempo the BPM control works from: the current tune's, when a recording holds several. */
    private fun referenceBpm(): Double? = tuneBpm ?: track.bpm

    private fun setSpeedPercent(value: Double, save: Boolean = true) {
        speedPercent = value.coerceIn(SPEED_MIN.toDouble(), SPEED_MAX.toDouble())
        engine.setSpeed(speedPercent / 100.0)
        val bpm = referenceBpm()
        if (bpm != null) {
            // Once a tempo is set, the Speed control works in BPM: 5 BPM steps on the slider.
            val (low, high) = bpmRange(bpm)
            speedSlider.max = high - low
            speedSlider.progress = (bpm * speedPercent / 100).roundToInt() - low
            speedValue.text = "${(bpm * speedPercent / 100).roundToInt()} BPM · ${speedPercent.roundToInt()}%"
        } else {
            speedSlider.max = SPEED_MAX - SPEED_MIN
            speedSlider.progress = speedPercent.roundToInt() - SPEED_MIN
            speedValue.text = "${speedPercent.roundToInt()}%"
        }
        if (save) saveSettings()
    }

    private fun bpmRange(bpm: Double) = (bpm * SPEED_MIN / 100).roundToInt() to (bpm * SPEED_MAX / 100).roundToInt()

    private fun resetSpeed() = setSpeedPercent(100.0)

    /** The slider moves in 5% (or 5 BPM) steps. */
    private fun speedSliderMoved(progress: Int) {
        val bpm = referenceBpm()
        if (bpm == null) {
            setSpeedPercent(((SPEED_MIN + progress) / 5.0).roundToInt() * 5.0)
        } else {
            val low = bpmRange(bpm).first
            val target = ((low + progress) / 5.0).roundToInt() * 5
            setSpeedPercent(target / bpm * 100)
        }
    }

    /** The larger speed control, for 1% (or 1 BPM) steps. */
    private fun openSpeedAdjustment() {
        val bpm = referenceBpm()
        if (bpm != null) {
            val (low, high) = bpmRange(bpm)
            adjustDialog("Adjust Tempo", (bpm * speedPercent / 100).roundToInt(), low, high, bpm.roundToInt(), "Reset to ${bpm.roundToInt()} BPM",
                describe = { "$it BPM  (${(it / bpm * 100).roundToInt()}%)" },
                onChange = { setSpeedPercent(it / bpm * 100) })
        } else {
            adjustDialog("Adjust Playback Speed", speedPercent.roundToInt(), SPEED_MIN, SPEED_MAX, 100, "Reset to 100%",
                describe = { String.format(Locale.US, "%d%%  (%.2fx)", it, it / 100.0) },
                onChange = { setSpeedPercent(it.toDouble()) })
        }
    }

    override val pitchSemitones get() = pitchHalves / 2.0 + cents / 100.0

    /** Pitch moves in half semitones, as on Windows; cents fine-tune it. */
    private fun setPitchHalves(value: Int) {
        pitchHalves = value.coerceIn(-24, 24)
        refreshPitch()
    }

    private fun setCents(value: Int) {
        cents = value.coerceIn(-99, 99)
        refreshPitch()
    }

    private fun openCentsAdjustment() = adjustDialog("Fine Pitch Adjustment", cents, -99, 99, 0, "Reset to 0",
        describe = { String.format(Locale.US, "%+d cents", it) }, onChange = { setCents(it) })

    private fun refreshPitch(save: Boolean = true) {
        val st = pitchHalves / 2.0
        pitchValue.text = if (pitchHalves % 2 == 0) String.format(Locale.US, "%+d st", pitchHalves / 2).replace("+0", "0")
        else String.format(Locale.US, "%+.1f st", st)
        centsButton.text = String.format(Locale.US, "Cents %s¢", if (cents > 0) "+$cents" else "$cents")
        engine.setPitch(pitchSemitones)
        notesPanel.refresh()
        if (save) saveSettings()
    }

    private fun setPitchTotal(semitones: Double, save: Boolean) {
        val coarse = (semitones * 2).roundToInt().coerceIn(-24, 24)
        pitchHalves = coarse
        cents = ((semitones - coarse / 2.0) * 100).roundToInt().coerceIn(-99, 99)
        refreshPitch(save)
    }

    override fun setPitchTotal(semitones: Double) = setPitchTotal(semitones, save = true)

    // ----- waveform zoom -------------------------------------------------------------

    private fun zoom(factor: Double) {
        if (media == null) return
        waveform.zoomBy(factor)
    }

    override fun onViewChanged() {
        zoomLabel.text = String.format(Locale.US, "%.1fx", waveform.zoomFactor)
        panBar.set(waveform.viewStartFraction, waveform.visibleFraction)
    }

    // ----- trim, loops and markers -----------------------------------------------------

    /** Trim → Commit Trim → Untrim. */
    private fun trimPressed() {
        if (media == null) return status("Open a song or video before trimming.")
        val duration = engine.durationSeconds
        when (trimState) {
            TrimState.NONE -> {
                waveform.setTrim(track.trimStart, track.trimEnd ?: duration)
                waveform.setTrimMode(true)
                trimState = TrimState.EDITING
                status("Drag the green handles to the new start and end, then press Commit Trim.", 8000)
            }
            TrimState.EDITING -> {
                val start = waveform.trimStart
                val end = waveform.trimEnd
                waveform.setTrimMode(false)
                applyTrim(start, end)
                status(if (trimState == TrimState.COMMITTED) "Trimmed to ${clock(start)} – ${clock(end)}" else "No trim set.")
            }
            TrimState.COMMITTED -> {
                applyTrim(0.0, duration)
                status("Showing the whole song again.")
            }
        }
        refreshTrimButton()
        updateTime()
    }

    private fun applyTrim(start: Double, end: Double) {
        val duration = engine.durationSeconds
        val trimmed = start > 0.01 || end < duration - 0.01
        engine.setTrim(start, end)
        track.trimStart = if (trimmed) start else 0.0
        track.trimEnd = if (trimmed) end else null
        waveform.setTrim(start, end)
        // After committing, the waveform shows only the trimmed part.
        waveform.showOnly(if (trimmed) start else 0.0, if (trimmed) end else duration)
        trimState = if (trimmed) TrimState.COMMITTED else TrimState.NONE
        val loopStart = waveform.loopStart
        val loopEnd = waveform.loopEnd
        if (loopStart != null && loopEnd != null && (loopStart < start || loopEnd > end)) {
            val clamped = maxOf(start, loopStart) to minOf(end, loopEnd)
            if (clamped.second - clamped.first > 0.05) onLoopChanged(clamped.first, clamped.second, true) else clearLoop()
        }
        if (engine.positionSeconds < start || engine.positionSeconds > end) seekTo(start)
        saveSettings()
    }

    private fun refreshTrimButton() {
        trimButton.text = when (trimState) {
            TrimState.NONE -> "Trim"
            TrimState.EDITING -> "Commit Trim"
            TrimState.COMMITTED -> "Untrim"
        }
        trimButton.setButtonOn(trimState == TrimState.EDITING)
    }

    private fun clearLoop() {
        if (waveform.loopStart == null) return
        engine.setLoop(null, null)
        waveform.setLoop(null, null)
        notesPanel.view.setLoop(null, null)
        drumsPanel.setGrid()
        status("Loop cleared", 2500)
        saveSettings()
    }

    /** With a loop selected, section markers go at both of its ends. */
    private fun addSectionMarker() {
        if (media == null) return
        val start = waveform.loopStart
        val end = waveform.loopEnd
        val times = if (start != null && end != null) listOf(start, end) else listOf(engine.positionSeconds)
        for (time in times) {
            if (waveform.markers.none { abs(it.time - time) < 1e-3 }) waveform.markers.add(Marker(time, "", WaveformView.SECTION_COLOR))
        }
        waveform.invalidate()
        saveSettings()
        status("Section marker added. Tap the top strip between two section markers to loop that section.")
    }

    private fun askMarker(seconds: Double) {
        if (media == null) return
        val entry = EditText(this)
        AlertDialog.Builder(this).setTitle("New marker").setMessage("Label at ${clock(seconds)}:").setView(entry)
            .setPositiveButton("Add") { _, _ ->
                waveform.markers.add(Marker(seconds, entry.text.toString().trim()))
                waveform.invalidate()
                saveSettings()
            }
            .setNegativeButton("Cancel", null).show()
    }

    // ----- waveform callbacks ------------------------------------------------------------

    override fun seekTo(seconds: Double) {
        engine.seek(seconds)
        val now = engine.positionSeconds
        waveform.setPosition(now)
        video.seek(now, exact = true)
        video.follow(now, speedPercent / 100.0, engine.playing)
        notes.setPosition(now)
        updateTime()
    }

    override fun onSeek(seconds: Double, finished: Boolean) {
        engine.seek(seconds)
        video.seek(engine.positionSeconds, exact = finished)
        waveform.setPosition(engine.positionSeconds)
        updateTime()
    }

    override fun onPlayFrom(seconds: Double) {
        engine.seek(seconds)
        video.seek(engine.positionSeconds, exact = true)
        play()
    }

    override fun onLoopChanged(start: Double?, end: Double?, finished: Boolean) {
        waveform.setLoop(start, end)
        if (!finished) return
        engine.setLoop(start, end)
        notesPanel.view.setLoop(start, end)
        drumsPanel.setGrid()
        trainer?.loopChanged()
        if (start != null && end != null) {
            val position = engine.positionSeconds
            if (position < start || position >= end) {
                engine.seek(start)
                waveform.setPosition(start)
                video.seek(start, exact = true)
                updateTime()
            }
            status("Loop: ${clock(start)} – ${clock(end)} • drag the middle to move it, the edges to resize")
        }
        saveSettings()
    }

    override fun onSectionLoop(start: Double, end: Double) {
        onLoopChanged(start, end, true)
        if (!engine.playing) play()
    }

    override fun onMarkersChanged() = saveSettings()

    override fun onTrimChanged(start: Double, end: Double) = Unit

    override fun onDownbeatPicked(seconds: Double) {
        val clicks = beatClicks
        if (clicks == null) return setDownbeatNear(seconds)
        clicks.add(seconds)
        if (clicks.size >= 2) {
            beatClicks = null
            waveform.pickText = "Tap where a bar starts"
            followBeat(clicks.sorted())
        } else {
            waveform.pickDownbeat = true  // one more
            status("Now tap the next beat.")
        }
    }

    override fun onHold(seconds: Double, marker: Marker?, insideLoop: Boolean) {
        val choices = mutableListOf<Pair<String, () -> Unit>>()
        if (marker != null) {
            val kind = if (marker.color.equals(WaveformView.SECTION_COLOR, true)) "section marker" else "marker"
            choices += "Delete $kind" to {
                waveform.markers.remove(marker)
                waveform.invalidate()
                saveSettings()
            }
            choices += "Rename $kind…" to {
                val entry = EditText(this).apply { setText(marker.label) }
                AlertDialog.Builder(this).setTitle("Marker label").setView(entry)
                    .setPositiveButton("OK") { _, _ ->
                        marker.label = entry.text.toString().trim()
                        waveform.invalidate()
                        saveSettings()
                    }.setNegativeButton("Cancel", null).show()
            }
        } else {
            if (insideLoop) choices += "Delete loop" to { clearLoop() }
            choices += "Add marker…" to { askMarker(seconds) }
            val beats = track.beats
            if (beats != null && regionAt(seconds) != null) {
                choices += "Set beat 1 here" to { setDownbeatNear(seconds) }
                choices += "Correct the beat here (tap along)" to { tapBeat(around = seconds) }
            } else if (media != null) {
                choices += "Find the beat here (tap along)" to { tapBeat(around = seconds) }
            }
        }
        AlertDialog.Builder(this)
            .setItems(choices.map { it.first }.toTypedArray()) { _, which -> choices[which].second() }
            .show()
    }

    // ----- notes, beat and drums --------------------------------------------------------

    private fun setTool(panel: View?) {
        tool = panel
        notesButton.text = if (tool === notesPanel) "Hide Notes" else "Show Notes"
        notesButton.setButtonOn(tool === notesPanel)
        drumsButton.setButtonOn(tool === drumsPanel)
        arrange()
        updateTime()
    }

    override fun hideTool() = setTool(null)

    private fun notesPressed() {
        if (tool === notesPanel) return setTool(null)
        if (media == null) return toast("Open a song or video first.")
        if (blocked(Blocks.NOTES, "The note finder")) return
        setTool(notesPanel)
        startNotes()
        notesPanel.refreshGrid()
    }

    private fun drumsPressed() {
        if (tool === drumsPanel) return setTool(null)
        if (media == null) return toast("Open a song or video first.")
        if (blocked(Blocks.RHYTHM, "The rhythm finder")) return
        setTool(drumsPanel)
        drumsPanel.setGrid()
        loadDrums()
    }

    private fun startNotes() {
        val decoded = media ?: return
        if (notesStarted || blocks.until(Blocks.NOTES) != null) return
        notesStarted = true
        notes.enabled = true
        notes.setPosition(engine.positionSeconds)
        notes.setTrack(decoded.pcmFile.nameWithoutExtension, decoded.source, engine.durationSeconds)
    }

    private fun notesFound(events: List<NoteEvent>, done: Double) {
        if (!notesStarted) return
        notesPanel.setEvents(events, done)
        if (done >= 1.0 && !track.tuningChecked && media != null && blocks.until(Blocks.NOTES) == null) {
            track.tuningChecked = true
            saveSettings()
            notesPanel.offerRetune()
        }
    }

    override val bars: Set<Int> get() = barIndexes(track.beats, track.perBar, track.downbeat, track.sections)

    private fun applyBeat() {
        val beats = track.beats
        waveform.setBeats(beats, bars)
        waveform.setUnfollowed(unfollowedSpans())
        notesPanel.refreshGrid()
        drumsPanel.setGrid()
        engine.setClicks(if (clicks) beats else null, bars)
        tuneBpm = null
        followTune(engine.positionSeconds)
        setSpeedPercent(speedPercent, save = false)
    }

    /** Follows which tune is playing, so the BPM control shows that tune's tempo. */
    private fun followTune(position: Double) {
        val sections = track.sections ?: return
        val bpm = sections.firstOrNull { position >= it.start && position < it.end }?.bpm ?: track.bpm
        if (bpm != null && bpm != tuneBpm) {
            tuneBpm = bpm
            setSpeedPercent(speedPercent, save = false)
        }
    }

    private fun beatPressed() {
        if (media == null) return toast("Open a song or video first.")
        if (blocked(Blocks.RHYTHM, "The rhythm finder")) return
        val bpm = track.bpm ?: return findTrainedBeat()  // found by the trained beat finder, then you tap beat 1
        val form = column().apply { setPadding(dpx(20), dpx(8), dpx(20), 0) }
        var dialog: AlertDialog? = null
        fun action(text: String, big: Boolean = false, run: () -> Unit) = form.addView(button(text) {
            dialog?.dismiss()
            run()
        }.apply {
            if (big) textSize = 16f
            (layoutParams as? ViewGroup.MarginLayoutParams)?.setMargins(0, dpx(3), 0, dpx(3))
        }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, if (big) dpx(56) else ViewGroup.LayoutParams.WRAP_CONTENT))
        form.addView(label(String.format(Locale.US, "%.1f BPM at normal speed", bpm), 18f, bold = true))
        form.addView(label("To fix one stretch, hold on the waveform there: set beat 1, correct the beat, or find it in a pink stretch.", 13f).apply { setTextColor(Colors.TEXT_DIM) })
        val signatures = listOf(2, 3, 4, 5, 6, 7, 9, 12)
        action("Time signature: ${track.perBar}/4") {
            AlertDialog.Builder(this).setTitle("Time signature")
                .setItems(signatures.map { "$it/4" }.toTypedArray()) { _, which ->
                    track.perBar = signatures[which]
                    applyBeat()
                    saveSettings()
                }.show()
        }
        action("Tap to set the downbeat", big = true) {
            waveform.pickDownbeat = true
            status("Tap the waveform where a bar starts.", 8000)
        }
        action("Correct the beat here (tap along)") { tapBeat(around = engine.positionSeconds) }
        action("Find the beat again") { setBeat(null, null, true); findTrainedBeat() }
        action("Give the beat by tapping along") { setBeat(null, null, true); tapBeat() }
        action(if (clicks) "Click off" else "Click on the beat") {
            clicks = !clicks
            applyBeat()
        }
        action("Remove the tempo (back to Speed %)") { setBeat(null, null, true) }
        dialog = AlertDialog.Builder(this).setTitle("Beat").setView(ScrollView(this).apply { addView(form) })
            .setPositiveButton("Done", null).show()
    }

    private fun setDownbeatNear(seconds: Double) {
        val beats = track.beats ?: return
        val index = beats.indices.minByOrNull { abs(beats[it] - seconds) } ?: return
        val section = track.sections?.firstOrNull { beats[index] >= it.start && beats[index] < it.end }
        if (section != null) {
            val first = beats.indexOfFirst { it >= section.start }
            section.downbeat = Math.floorMod(index - first, track.perBar)
        } else {
            track.downbeat = index
        }
        applyBeat()
        saveSettings()
        status("Downbeat set.")
    }

    private fun sectionMarkerTimes(): List<Double> {
        val end = engine.durationSeconds
        return waveform.markers.filter { it.color.equals(WaveformView.SECTION_COLOR, true) && it.time > 1.0 && it.time < end - 1.0 }.map { it.time }.sorted()
    }

    private fun findTunesFromMarkers() {
        val times = sectionMarkerTimes()
        if (times.isEmpty()) {
            AlertDialog.Builder(this).setTitle("Tunes")
                .setMessage("Press S at the end of each tune to add a section marker, then choose this again.")
                .setPositiveButton("OK", null).show()
        } else {
            findBeat(boundaries = times)
        }
    }

    private fun setBeat(bpm: Double?, beats: List<Double>?, locked: Boolean, downbeat: Int = 0, sections: List<Section>? = null) {
        track.sections = sections
        track.bpm = bpm
        track.beats = beats
        track.beatLocked = locked
        track.downbeat = downbeat
        if (bpm == null) clicks = false
        applyBeat()
        saveSettings()
    }

    private fun findBeat(hint: Double? = null, boundaries: List<Double>? = null) {
        val decoded = media ?: return
        val perBar = track.perBar
        status("Finding the beat…", 0)
        jobs.execute {
            val result = try {
                Beats.track(decoded.source.reader(), hint, perBar, boundaries)
            } catch (error: Exception) {
                android.util.Log.e("SlowDreamer", "Beat finding failed", error)
                null
            }
            ui.post {
                status("")
                if (media !== decoded) return@post
                if (result == null || result.bpm <= 0) {
                    status("Couldn't find a beat. Try tap tempo.")
                    if (hint == null) tapTempo()
                    return@post
                }
                if (hint != null) {
                    // Tapped: the tap is the tempo; the tracker supplies the grid if it locks.
                    setBeat(hint, if (result.locked) result.beats else emptyList(), result.locked, result.downbeat)
                    if (!result.locked) {
                        AlertDialog.Builder(this).setTitle("Beat")
                            .setMessage("This piece isn't locked to a grid, so no bar lines are shown. The BPM control still works.")
                            .setPositiveButton("OK", null).show()
                    }
                    return@post
                }
                if (boundaries == null && (result.breaks.isNotEmpty() || engine.durationSeconds > 600)) {
                    askAboutTunes(result.breaks) { chosen ->
                        if (chosen != null) findBeat(boundaries = chosen) else confirmBeat(result)
                    }
                    return@post
                }
                confirmBeat(result)
            }
        }
    }

    /** The trained beat finder (as on Windows), in the background, then the usual "is this right?" with a click. */
    private fun findTrainedBeat() {
        val decoded = media ?: return
        val perBar = track.perBar
        status("Finding the beat… (a minute or two the first time)", 0)
        jobs.execute {
            val result = try {
                OnnxBeatNetwork(this).use { network ->
                    BeatThis.track(decoded.source.reader(), OnnxBeatNetwork.filters(this), network, perBar, rate = SAMPLE_RATE) { fraction ->
                        ui.post { if (media === decoded) status("Finding the beat… ${(fraction * 100).roundToInt()}%", 0) }
                    }
                }
            } catch (error: Throwable) {
                android.util.Log.e("SlowDreamer", "Beat finding failed", error)
                null
            }
            ui.post {
                status("")
                if (media !== decoded) return@post
                if (result == null || result.bpm <= 0) {
                    status("Couldn't find a beat. Tap along instead.")
                    tapBeat()
                    return@post
                }
                confirmBeat(result)
            }
        }
    }

    /** Loop the bar playing now and the next ones: 1, 2 or 4 bars, from beat 1 (owner, 17 Nov). */
    private fun loopBars(count: Int) {
        val beats = track.beats
        if (media == null) return toast("Open a song or video first.")
        if (beats == null || beats.size < 2) return toast("Find the beat first (Beat).")
        val starts = bars.sorted().filter { it < beats.size }.map { beats[it] }
        if (starts.isEmpty()) return toast("Tap beat 1 first (Beat > Tap to set the downbeat).")
        val now = engine.positionSeconds + 0.05
        val index = starts.indexOfLast { it <= now }.coerceAtLeast(0)
        val start = starts[index]
        val end = if (index + count < starts.size) starts[index + count] else beats.last()
        if (end <= start) return
        onLoopChanged(start, end, true)
        status("Looping ${if (count == 1) "1 bar" else "$count bars"}.")
    }

    /** Is this one piece, or several tunes? */
    private fun askAboutTunes(found: List<Double>, then: (List<Double>?) -> Unit) {
        val builder = AlertDialog.Builder(this).setTitle("Several tunes?").setCancelable(false)
        if (found.isNotEmpty()) {
            builder.setMessage("I found ${found.size} long pause${if (found.size == 1) "" else "s"}, so this may be several tunes. Should each tune get its own tempo and bar lines?")
            builder.setPositiveButton("Yes, separate tunes") { _, _ ->
                for (seconds in found) {
                    if (waveform.markers.none { abs(it.time - seconds) < 2.0 }) waveform.markers.add(Marker(seconds, "", WaveformView.SECTION_COLOR))
                }
                waveform.invalidate()
                saveSettings()
                then(sectionMarkerTimes())
            }
        } else {
            builder.setMessage("This is a long recording. If it holds several tunes, each can have its own tempo and bar lines.")
        }
        builder.setNeutralButton("I'll mark the tunes myself") { _, _ ->
            AlertDialog.Builder(this).setTitle("Tunes")
                .setMessage("Press S at the end of each tune to add a section marker. Then tap Beat and choose “Detect tunes using my section markers”.")
                .setPositiveButton("OK") { _, _ -> then(null) }.show()
        }
        builder.setNegativeButton("It's one piece") { _, _ -> then(null) }
        builder.show()
    }

    /** Plays with a click: is this tempo right? ½ and 2× fix the wrong subdivision. */
    private fun confirmBeat(result: Beats.Result) {
        val tunes = result.sections ?: listOf(result)
        val perBar = track.perBar
        var factor = 1.0
        fun scaled(beats: List<Double>, by: Double): List<Double> {
            if (by < 1.0) return beats.filterIndexed { i, _ -> i % (1 / by).roundToInt() == 0 }
            var out = beats
            repeat((ln(by) / ln(2.0)).roundToInt()) { out = (out + out.zipWithNext { a, b -> (a + b) / 2 }).sorted() }
            return out
        }
        // At double speed the sharper measured tempo beats simple doubling.
        fun tuneBpm(tune: Beats.Result, by: Double) = if (by == 2.0 && tune.doubleBpm != null) tune.doubleBpm else tune.bpm * by
        fun grid(by: Double): Pair<List<Double>, List<Section>> {
            val beats = ArrayList<Double>()
            val sections = ArrayList<Section>()
            for (tune in tunes) {
                beats.addAll(scaled(tune.beats, by))
                sections.add(Section(tune.start, tune.end, tuneBpm(tune, by), (tune.downbeat * by).toInt()))
            }
            return beats to sections
        }
        fun describe(by: Double): String {
            val speeds = tunes.map { String.format(Locale.US, "%.1f", tuneBpm(it, by)) }
            return if (speeds.size == 1) "${speeds[0]} BPM" else "${speeds.size} tunes: ${speeds.take(6).joinToString(", ")}${if (speeds.size > 6) "…" else ""} BPM"
        }
        fun clickAt(by: Double) {
            val (beats, sections) = grid(by)
            engine.setClicks(beats, barIndexes(beats, perBar, 0, sections))
        }
        val wasPlaying = engine.playing
        clickAt(1.0)
        startListening()
        val big = label(describe(1.0), 22f, bold = true).apply { gravity = Gravity.CENTER; setPadding(0, dpx(8), 0, dpx(8)) }
        var answered = false
        lateinit var dialog: AlertDialog
        fun finish(yes: Boolean) {
            answered = true
            dialog.dismiss()
            engine.setClicks(null)
            if (!wasPlaying) pause()
            if (!yes) return tapTempo()
            val (beats, sections) = grid(factor)
            setBeat(sections[0].bpm, beats, result.locked, sections[0].downbeat, if (sections.size > 1) sections else null)
            // You say where beat 1 is (owner, 17 Nov): the finder's guess is shown until you tap.
            waveform.pickText = "Tap beat 1 (where a bar starts)"
            waveform.pickDownbeat = true
            status("Tempo set. Now tap the waveform on a beat 1, where a bar starts.", 10000)
        }
        val form = column().apply {
            setPadding(dpx(20), dpx(8), dpx(20), 0)
            addView(big)
            addView(label("Listen to the click over the music. Is this right?", 14f))
            addView(row(
                button("Yes") { finish(true) },
                button("½") { factor /= 2; big.text = describe(factor); clickAt(factor) },
                button("2×") { factor *= 2; big.text = describe(factor); clickAt(factor) },
                button("No") { finish(false) },
            ).apply { gravity = Gravity.CENTER })
        }
        dialog = AlertDialog.Builder(this).setTitle("Beat detection").setView(form).setCancelable(true).create()
        dialog.setOnDismissListener {
            if (!answered) {
                engine.setClicks(if (clicks) track.beats else null, bars)
                if (!wasPlaying) pause()
            }
        }
        dialog.show()
    }

    // ----- the beat, given by tapping and followed through the music ----------------------

    private var beatClicks: MutableList<Double>? = null
    private var envelopeFor: DecodedMedia? = null
    private var envelope: BeatFollow.Envelope? = null

    private fun regionAt(seconds: Double): Section? = track.sections?.firstOrNull { seconds >= it.start && seconds <= it.end }

    /** Stretches with no beats (pink), once there are beats somewhere. */
    private fun unfollowedSpans(): List<Pair<Double, Double>> {
        val sections = track.sections ?: return emptyList()
        if (track.beats.isNullOrEmpty()) return emptyList()
        val spans = ArrayList<Pair<Double, Double>>()
        var at = 0.0
        for (section in sections.sortedBy { it.start }) {
            if (section.start - at > 2.0) spans.add(at to section.start)
            at = maxOf(at, section.end)
        }
        if (engine.durationSeconds - at > 2.0) spans.add(at to engine.durationSeconds)
        return spans
    }

    /** Tap along where the beat is clear (6 taps or more), or tap two beats on the waveform; it's followed both ways from there. */
    private fun tapBeat(around: Double? = null) {
        if (media == null) return toast("Open a song or video first.")
        if (around != null) {
            engine.seek(maxOf(0.0, around - 1.0))
            video.seek(maxOf(0.0, around - 1.0), exact = true)
            play()
        } else if (!engine.playing) {
            startListening()
        }
        val taps = ArrayList<Double>()
        val positions = ArrayList<Double>()
        val big = label("Tap along with the beat", 20f, bold = true).apply { gravity = Gravity.CENTER; setPadding(0, dpx(8), 0, dpx(4)) }
        val enough = label("Tap at least 6 beats.", 14f).apply { gravity = Gravity.CENTER }
        lateinit var use: Button
        lateinit var dialog: AlertDialog
        fun steady(): Boolean {
            if (taps.size < 6) return false
            val gaps = taps.zipWithNext { a, b -> b - a }
            val mean = gaps.average()
            return kotlin.math.sqrt(gaps.sumOf { (it - mean) * (it - mean) } / gaps.size) < 0.08 * mean
        }
        val pad = button("Tap") {
            val now = SystemClock.elapsedRealtime() / 1000.0
            if (taps.isNotEmpty() && now - taps.last() > 2.5) { taps.clear(); positions.clear() }
            taps.add(now)
            positions.add(maxOf(0.0, engine.positionSeconds - 0.05))  // about 50 ms for reacting
            while (taps.size > 24) { taps.removeAt(0); positions.removeAt(0) }
            if (taps.size >= 3) big.text = String.format(Locale.US, "%.1f BPM  (%d taps)", 60.0 * (taps.size - 1) / (taps.last() - taps.first()), taps.size)
            use.isEnabled = taps.size >= 6
            when {
                taps.size < 6 -> { enough.text = "Keep tapping: ${taps.size} of 6"; enough.setTextColor(Color.parseColor("#FAB387")) }
                steady() -> { enough.text = "✓ Enough: the beat is steady. Keep going to make it exact, or Use these taps."; enough.setTextColor(Color.parseColor("#A6E3A1")) }
                else -> { enough.text = "Enough taps, but uneven: keep tapping evenly."; enough.setTextColor(Color.parseColor("#FAB387")) }
            }
        }.apply { textSize = 20f }
        use = button("Use these taps") {
            dialog.dismiss()
            followBeat(positions.toList())
        }.apply { isEnabled = false }
        val two = button("Tap two beats instead") {
            dialog.dismiss()
            beatClicks = ArrayList()
            waveform.pickText = "Tap two neighbouring beats"
            waveform.pickDownbeat = true
        }
        val form = column().apply {
            setPadding(dpx(20), dpx(8), dpx(20), 0)
            addView(big)
            addView(enough)
            addView(pad, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dpx(140)))
            addView(row(two, use).apply { gravity = Gravity.CENTER })
            addView(label("Tap where the beat is clear. It's then followed forwards and backwards, speeding up and slowing down with the band.", 12f).apply { setTextColor(Colors.TEXT_DIM) })
        }
        dialog = AlertDialog.Builder(this).setTitle("Give the beat").setView(form).setNegativeButton("Cancel", null).show()
    }

    /** Follow the beat from the taps; a new stretch stops where another already has beats, a correction replaces what it covers. */
    private fun followBeat(taps: List<Double>) {
        val decoded = media ?: return
        if (taps.size < 2) return
        var start = 0.0
        var end: Double? = null
        if (regionAt(taps.first()) == null && regionAt(taps.last()) == null) {
            for (section in track.sections ?: emptyList()) {
                if (section.end <= taps.first()) start = maxOf(start, section.end)
                else if (section.start >= taps.last()) end = minOf(end ?: section.start, section.start)
            }
        }
        status("Following the beat…", 0)
        jobs.execute {
            val env = if (envelopeFor === decoded && envelope != null) envelope!! else BeatFollow.envelope(decoded.source.reader())
            val result = runCatching { BeatFollow.follow(env, taps, start, end) }.getOrNull()
            ui.post {
                if (media !== decoded) return@post
                envelopeFor = decoded
                envelope = env
                if (result == null || result.beats.size < 4) {
                    status("Couldn't follow the beat from those taps. Try somewhere it's clearer.")
                    return@post
                }
                mergeFollowed(result)
            }
        }
    }

    private fun mergeFollowed(result: BeatFollow.Result) {
        val perBar = track.perBar
        val new = result.beats
        val first = new.first()
        val last = new.last()
        val gap = 60.0 / maxOf(result.bpm, 1.0)
        val old = track.beats ?: emptyList()
        val oldBars = bars.sorted().mapNotNull { old.getOrNull(it) }
        val oldSections = track.sections ?: if (old.isNotEmpty()) listOf(Section(old.first() - 0.01, old.last() + 0.01, track.bpm, Math.floorMod(track.downbeat, perBar))) else emptyList()
        val sections = ArrayList<Section>()
        val kept = ArrayList<Double>()
        for (section in oldSections) {
            for ((lo, hi) in listOf(section.start to minOf(section.end, first - 0.3 * gap), maxOf(section.start, last + 0.3 * gap) to section.end)) {
                val part = old.filter { it >= lo && it <= hi }
                if (part.size >= 2) {
                    val bar = part.indexOfFirst { b -> oldBars.any { abs(it - b) < 0.01 } }.coerceAtLeast(0)
                    sections.add(Section(part.first() - 0.01, part.last() + 0.01, section.bpm ?: track.bpm, bar % perBar))
                    kept.addAll(part)
                }
            }
        }
        // The new stretch keeps bar lines it shares with what was there; otherwise the player shows beat 1.
        val shared = new.indexOfFirst { b -> oldBars.any { abs(it - b) < 0.3 * gap } }
        sections.add(Section(first - 0.01, last + 0.01, result.bpm, if (shared >= 0) shared % perBar else 0))
        sections.sortBy { it.start }
        setBeat(track.bpm ?: result.bpm, (kept + new).distinct().sorted(), true, 0, sections)
        status("Beat followed from ${clock(first)} to ${clock(last)}.", 6000)
        if (shared < 0) {
            waveform.pickText = "Tap where a bar starts"
            waveform.pickDownbeat = true
            status("Now tap beat 1 on the waveform (where a bar starts).", 8000)
        }
    }

    /** Tap along with the music; the average of recent taps is the tempo. */
    private fun tapTempo() {
        startListening()
        val taps = ArrayList<Double>()
        var bpm: Double? = null
        var factor = 1.0
        val big = label("Tap along with the beat", 20f, bold = true).apply { gravity = Gravity.CENTER; setPadding(0, dpx(8), 0, dpx(8)) }
        lateinit var use: Button
        fun show() {
            bpm?.let { big.text = String.format(Locale.US, "%.1f BPM", it) }
            use.isEnabled = bpm != null
        }
        val pad = button("Tap") {
            val now = SystemClock.elapsedRealtime() / 1000.0
            if (taps.isNotEmpty() && now - taps.last() > 2.5) taps.clear()
            taps.add(now)
            while (taps.size > 16) taps.removeAt(0)
            if (taps.size >= 3) bpm = 60.0 * (taps.size - 1) / (taps.last() - taps.first()) * factor
            show()
        }.apply { textSize = 20f }
        lateinit var dialog: AlertDialog
        use = button("Use this tempo") {
            dialog.dismiss()
            bpm?.let { findBeat(hint = it) }
        }
        val form = column().apply {
            setPadding(dpx(20), dpx(8), dpx(20), 0)
            addView(big)
            addView(pad, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dpx(140)))
            addView(row(
                button("½") { factor /= 2; bpm = bpm?.let { it / 2 }; show() },
                button("2×") { factor *= 2; bpm = bpm?.let { it * 2 }; show() },
                use,
            ).apply { gravity = Gravity.CENTER })
            addView(label("For very fast music: tap half as often and use 2×.", 12f).apply { setTextColor(Colors.TEXT_DIM) })
        }
        show()
        dialog = AlertDialog.Builder(this).setTitle("Tap tempo").setView(form).setNegativeButton("Cancel", null).show()
    }

    /** Drums for the whole performance, found once and remembered for a month. */
    private fun loadDrums() {
        val decoded = media ?: return
        if (drumsPanel.view.hits.isNotEmpty()) return
        val saved = drumsFile(decoded)
        if (saved.exists() && System.currentTimeMillis() - saved.lastModified() < 31L * 24 * 3600 * 1000) {
            runCatching {
                val list = JSONArray(saved.readText())
                drumsPanel.setHits((0 until list.length()).map { i ->
                    val hit = list.getJSONArray(i)
                    Drums.Hit(hit.getDouble(0), hit.getString(1), hit.getDouble(2))
                })
                return
            }
        }
        drumsPanel.setStatus("Finding drums…")
        jobs.execute {
            val hits = try {
                Drums.detect(decoded.source.reader()) { fraction ->
                    ui.post { if (media === decoded) drumsPanel.setStatus("Finding drums… ${(fraction * 100).toInt()}%") }
                }
            } catch (error: Exception) {
                android.util.Log.e("SlowDreamer", "Drum detection failed", error)
                null
            }
            ui.post {
                if (media !== decoded) return@post
                if (hits == null) return@post drumsPanel.setStatus("Drum detection failed")
                drumsPanel.setHits(hits)
                runCatching {
                    saved.parentFile?.mkdirs()
                    saved.writeText(JSONArray().also { out -> hits.forEach { out.put(JSONArray().put(it.time).put(it.instrument).put(it.strength)) } }.toString())
                }
            }
        }
    }

    private fun drumsFile(decoded: DecodedMedia) = File(File(cacheDir, "drums"), "${decoded.pcmFile.nameWithoutExtension}.json")

    // ----- PanelHost ---------------------------------------------------------------------

    override val position get() = engine.positionSeconds
    override val playing get() = engine.playing
    override val loop: Pair<Double, Double>?
        get() {
            val start = waveform.loopStart ?: return null
            val end = waveform.loopEnd ?: return null
            return start to end
        }
    override val songName get() = media?.displayName ?: "SlowDreamer"
    override val bpm get() = track.bpm
    override val beats get() = track.beats
    override val perBar get() = track.perBar

    override fun setLoop(start: Double, end: Double) = onLoopChanged(start, end, true)

    override fun saveFile(name: String, mime: String, bytes: ByteArray) {
        pendingSave = bytes
        pendingExport = null
        saveDocument.launch(Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = mime
            putExtra(Intent.EXTRA_TITLE, name)
        })
    }

    override fun toast(text: String) = Toast.makeText(this, text, Toast.LENGTH_LONG).show()

    // ----- export ---------------------------------------------------------------------------

    /** The selection or trimmed part, looped any number of times without gaps. */
    private fun showExport(selection: Boolean, looped: Boolean) {
        val decoded = media ?: return toast("Open a song or video first.")
        val (start, end, what) = if (selection) {
            val chosen = loop ?: return toast("Drag across the waveform to select a part first.")
            Triple(chosen.first, chosen.second, "selection")
        } else {
            Triple(track.trimStart, track.trimEnd ?: engine.durationSeconds, if (trimState == TrimState.COMMITTED) "trimmed" else "full")
        }
        val form = column().apply { setPadding(dpx(20), dpx(8), dpx(20), 0) }
        form.addView(label("Export ${clock(start)} – ${clock(end)}", 16f, bold = true))
        val repeats = EditText(this).apply { inputType = InputType.TYPE_CLASS_NUMBER; setText("4") }
        if (looped) {
            form.addView(label("Number of times to play it:", 14f))
            form.addView(repeats)
        }
        val useCurrent = CheckBox(this).apply {
            text = String.format(Locale.US, "Use current speed and pitch (%d%%, %+.2f st)", speedPercent.roundToInt(), pitchSemitones)
            isChecked = true
        }
        form.addView(useCurrent)
        val crop = if (decoded.hasVideo) track.cropRegion else null
        val keepZoom = CheckBox(this).apply { text = "Keep the video zoom"; isChecked = true }
        if (crop != null) form.addView(keepZoom)
        val formats = listOf("m4a" to "Format: M4A", "wav" to "Format: WAV (larger, uncompressed)", "flac" to "Format: FLAC (no quality lost, smaller than WAV)")
        var chosen = 0
        val format = button(formats[0].second) {}
        format.setOnClickListener {
            chosen = (chosen + 1) % formats.size
            format.text = formats[chosen].second
        }
        if (!decoded.hasVideo) form.addView(format)
        AlertDialog.Builder(this).setTitle("Export").setView(form)
            .setPositiveButton("Export…") { _, _ ->
                val loops = if (looped) (repeats.text.toString().toIntOrNull() ?: 4).coerceIn(2, 1_000_000) else 1
                val request = Exporter.Request(
                    start, end, loops,
                    if (useCurrent.isChecked) speedPercent / 100.0 else 1.0,
                    if (useCurrent.isChecked) pitchSemitones else 0.0,
                )
                val region = if (crop != null && keepZoom.isChecked) RectF(crop[0].toFloat(), crop[1].toFloat(), (crop[0] + crop[2]).toFloat(), (crop[1] + crop[3]).toFloat()) else null
                val extension = if (decoded.hasVideo) "mp4" else formats[chosen].first
                val name = "${decoded.displayName.substringBeforeLast('.')} $what${if (loops > 1) " x$loops" else ""}.$extension"
                pendingSave = null
                pendingExport = { target -> runExport(decoded, request, region, extension, target) }
                saveDocument.launch(Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
                    addCategory(Intent.CATEGORY_OPENABLE)
                    type = when (extension) {
                        "mp4" -> "video/mp4"
                        "wav" -> "audio/wav"
                        "flac" -> "audio/flac"
                        else -> "audio/mp4"
                    }
                    putExtra(Intent.EXTRA_TITLE, name)
                })
            }
            .setNegativeButton("Cancel", null).show()
    }

    private fun runExport(decoded: DecodedMedia, request: Exporter.Request, crop: RectF?, extension: String, target: Uri) {
        val shown = label("Preparing the sound…", 15f).apply { setPadding(dpx(24), dpx(20), dpx(24), dpx(20)) }
        val dialog = AlertDialog.Builder(this).setTitle("Exporting").setView(shown).setCancelable(false).show()
        val sound = File(cacheDir, "export-sound.${if (extension == "mp4") "m4a" else extension}")
        val picture = File(cacheDir, "export-video.mp4")
        val uri = mediaUri
        fun finish(error: String?) {
            ui.post {
                dialog.dismiss()
                if (error != null) {
                    AlertDialog.Builder(this).setTitle("Export failed").setMessage(error).setPositiveButton("OK", null).show()
                } else {
                    try {
                        contentResolver.openOutputStream(target)?.use { out -> (if (extension == "mp4") picture else sound).inputStream().use { it.copyTo(out) } }
                        status("Exported.", 6000)
                    } catch (failure: Exception) {
                        toast("Could not save: ${failure.message}")
                    }
                }
                sound.delete()
                picture.delete()
            }
        }
        jobs.execute {
            try {
                val report: (Double) -> Unit = { fraction -> ui.post { shown.text = "Preparing the sound… ${(fraction * 100).toInt()}%" } }
                when (extension) {
                    "wav" -> Exporter.renderWav(decoded.source, request, sound, report)
                    "flac" -> Exporter.renderFlac(decoded.source, request, sound, report)
                    else -> Exporter.renderAudio(decoded.source, request, sound, report)
                }
            } catch (error: Exception) {
                android.util.Log.e("SlowDreamer", "Export failed", error)
                return@execute finish(error.message ?: "unknown problem")
            }
            if (extension != "mp4") return@execute finish(null)
            ui.post {
                shown.text = "Making the video…"
                Exporter.exportVideo(this, uri ?: return@post finish("the video is no longer open"), request, crop, sound, picture,
                    progress = { fraction -> shown.text = "Making the video… ${(fraction * 100).toInt()}%" },
                    done = { error -> finish(error) })
            }
        }
    }

    // ----- settings, YouTube, blocks, trial ---------------------------------------------------

    private fun showSettings() {
        val form = column().apply { setPadding(dpx(20), dpx(8), dpx(20), dpx(8)) }
        val performances = listOf("auto" to "Auto (adjusts to this phone)", "high" to "High (quickest response)", "low" to "Low (for slower phones)")
        var performance = performances.indexOfFirst { it.first == engine.performance }.coerceAtLeast(0)
        val performanceButton = button("Performance: ${performances[performance].second}") {}
        performanceButton.setOnClickListener {
            performance = (performance + 1) % performances.size
            performanceButton.text = "Performance: ${performances[performance].second}"
        }
        var follow = prefs.getBoolean("waveform/follow", true)
        fun followText() = if (follow) "When zoomed in: keep the time marker centred and scroll the waveform" else "When zoomed in: keep the waveform still and move the time marker"
        val followButton = button(followText()) {}
        followButton.setOnClickListener {
            follow = !follow
            followButton.text = followText()
        }
        val prepare = CheckBox(this).apply {
            text = "Prepare note guesses in the background when a file opens"
            isChecked = prefs.getBoolean("notes/prepare", true)
        }
        val cacheLabel = label("", 14f)
        fun showCache() {
            val bytes = listOf("media", "notes", "drums").sumOf { name -> File(cacheDir, name).listFiles()?.sumOf { it.length() } ?: 0L }
            cacheLabel.text = String.format(Locale.US, "Cache: %.2f GB (cleans itself)", bytes / 1024.0 / 1024 / 1024)
        }
        showCache()
        val keep = media?.pcmFile?.nameWithoutExtension
        form.addView(performanceButton)
        form.addView(followButton)
        form.addView(prepare)
        form.addView(row().apply {
            addWeighted(cacheLabel)
            addView(button("Clear cache") {
                for (name in listOf("media", "notes", "drums")) {
                    File(cacheDir, name).listFiles()?.forEach { if (keep == null || !it.name.startsWith(keep)) it.delete() }
                }
                showCache()
            })
        })
        form.addView(button("Blocks…") { showBlocks(blocks) { applyBlocks() } })
        AlertDialog.Builder(this).setTitle("SlowDreamer Settings").setView(ScrollView(this).apply { addView(form) })
            .setPositiveButton("Save") { _, _ ->
                engine.performance = performances[performance].first
                waveform.keepCentered = follow
                prefs.edit()
                    .putString("performance", performances[performance].first)
                    .putBoolean("waveform/follow", follow)
                    .putBoolean("notes/prepare", prepare.isChecked)
                    .apply()
            }
            .setNegativeButton("Cancel", null).show()
    }

    private fun openYouTube() {
        if (blocked(Blocks.YOUTUBE, "YouTube")) return
        pause()
        startActivity(Intent(this, YouTubeActivity::class.java))
    }

    private val TRIAL_SCREEN = false

    private val hourly = object : Runnable {
        override fun run() {
            if (Licensing.nagActive(prefs)) showTrialScreen(prefs, 0)
            ui.postDelayed(this, 3600_000L)
        }
    }

    private fun startUp() {
        blocks.restore {
            blocks.keepFirstRun()
            applyBlocks()
            if (!checkTestBuild()) return@restore
            // Off for now, as on Windows (owner, 11 Nov): test copies simply stop 14 days after they're made.
            if (TRIAL_SCREEN && Licensing.nagActive(prefs)) {
                showTrialScreen(prefs, Licensing.splashSeconds(prefs)) { ui.removeCallbacks(hourly) }
                ui.postDelayed(hourly, 3600_000L)
            }
        }
    }

    /** Test builds stop 14 days after their build date, warning for the last 3. Take this out of the final build. */
    private fun checkTestBuild(): Boolean {
        val left = Licensing.testBuildDaysLeft(BuildConfig.BUILD_DATE) ?: return true
        if (left <= 0) {
            AlertDialog.Builder(this).setTitle("This test build has ended")
                .setMessage("Test builds work for ${Licensing.TEST_BUILD_DAYS} days. Please install the newest one from the android-test release on GitHub. Your projects are kept.")
                .setCancelable(false)
                .setPositiveButton("Close") { _, _ -> finish() }
                .show()
            return false
        }
        if (left <= Licensing.TEST_BUILD_WARNING_DAYS) {
            toast("This test build stops working in $left day${if (left == 1) "" else "s"}. Install the newest one from GitHub.")
        }
        return true
    }

    private fun blocked(feature: String, name: String): Boolean {
        val until = blocks.until(feature) ?: return false
        val time = java.text.DateFormat.getDateTimeInstance(java.text.DateFormat.MEDIUM, java.text.DateFormat.SHORT).format(java.util.Date((until * 1000).toLong()))
        AlertDialog.Builder(this).setTitle("Blocked").setMessage("$name is blocked until $time.").setPositiveButton("OK", null).show()
        return true
    }

    /** A block takes effect straight away, and the buttons say so. */
    private fun applyBlocks() {
        val notesBlocked = blocks.until(Blocks.NOTES) != null
        val rhythmBlocked = blocks.until(Blocks.RHYTHM) != null
        notesButton.alpha = if (notesBlocked) 0.4f else 1f
        beatButton.alpha = if (rhythmBlocked) 0.4f else 1f
        drumsButton.alpha = if (rhythmBlocked) 0.4f else 1f
        if (notesBlocked) {
            notes.enabled = false
            if (tool === notesPanel) setTool(null)
        }
        if (rhythmBlocked && tool === drumsPanel) setTool(null)
    }

    // ----- screen -----------------------------------------------------------------------------

    /** Full screen hides Android's bars; the app's controls stay, as on Windows. */
    private fun setFullScreen(enabled: Boolean) {
        fullScreen = enabled
        fullButton.text = if (enabled) "Exit full screen" else "Full screen"
        val bars = WindowCompat.getInsetsController(window, window.decorView)
        if (enabled || videoOnly) {
            bars.hide(WindowInsetsCompat.Type.systemBars())
            bars.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        } else {
            bars.show(WindowInsetsCompat.Type.systemBars())
        }
    }

    /** Only the picture, filling the screen (the desktop's pop-out video). Back returns. */
    private fun setVideoOnly(enabled: Boolean) {
        videoOnly = enabled
        setFullScreen(fullScreen)
        arrange()
    }

    private fun updateTime() {
        val now = engine.positionSeconds
        if (tool === notesPanel) notesPanel.setPosition(now)
        if (tool === drumsPanel) drumsPanel.view.setPosition(now)
        notesPanel.view.setLoop(waveform.loopStart, waveform.loopEnd)
        timeLabel.text = "${clock(now)} / ${clock(engine.durationSeconds)}"
    }

    private fun clock(seconds: Double): String {
        val whole = floor(seconds).toInt()
        return String.format(Locale.US, "%d:%02d.%d", whole / 60, whole % 60, ((seconds - whole) * 10).toInt())
    }

    override fun onStart() {
        super.onStart()
        onScreen = true
        if (engine.playing) {
            ui.removeCallbacks(ticker)
            ui.post(ticker)
        }
    }

    override fun onStop() {
        super.onStop()
        // The music carries on with the screen off: PlaybackService keeps the app alive.
        onScreen = false
        saveSettings()
    }

    override fun onDestroy() {
        if (noisyRegistered) unregisterReceiver(noisy)
        PlaybackService.onPauseRequested = null
        PlaybackService.stop(this)
        ui.removeCallbacksAndMessages(null)
        saveSettings()
        notesPanel.close()
        video.close()
        notes.enabled = false
        jobs.shutdownNow()
        decoding.shutdown()
        engine.release()
        super.onDestroy()
    }
}
