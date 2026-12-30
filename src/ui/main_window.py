import bisect
import json
import logging
import math
import shutil
import os
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
from PySide6.QtWidgets import (QScrollArea,
    QApplication, QMainWindow, QFileDialog, QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QDoubleSpinBox, QSpinBox, QMessageBox, QInputDialog, QDialog, QScrollBar, QComboBox,
    QCheckBox, QMenu, QDockWidget, QListWidget, QAbstractItemView, QListWidgetItem, QToolButton, QFrame,
)
from PySide6.QtCore import Qt, QTimer, QObject, Signal
from PySide6.QtGui import QAction, QCursor, QFont, QFontMetrics, QImage, QKeySequence, QShortcut

from src.core.audio_engine import AudioEngine
from src.core.project import Project, Marker, bar_indexes
from src.core.media_cache import extract_cover, probe_media
from src.features.tempo_scale import scale_result
from src.ui.beat_tools import BeatSettingsDialog, DownbeatClicksDialog, DownbeatTapDialog, TapDialog
from src.ui.drums_panel import DrumsPanel
from src.ui.mixer_panel import ORIGINAL, SCORE, MixerPanel, choose_instrument
from src.features.worker import NOTE_CHUNK_SECONDS as NOTE_SECONDS, PIECE_SECONDS
from src.features.instruments import horns_without_voice, parts_from_list, wants_six_parts as _lists_guitar_or_piano

# The guitar/piano (6-part) split is hidden (owner, 19 Nov): on Ah-Leu-Cha it moved all of "Other" (guitar and sax) into
# "Guitar", and on UMMG its piano part was empty (sdtest sixcompare.py). Tracks already split that way still play.
# True brings back the menu item, the split box's tick and choosing it from a typed instrument list.
SIX_PART_SPLIT = False


def wants_six_parts(text):
    return SIX_PART_SPLIT and _lists_guitar_or_piano(text)
from src.features.bar_fit import fit_between_marks
from src.features.leads import recipes as lead_recipes
from src.features import kept as kept_stretches
from src.ui.notes_panel import NotesPanel, tuning_reference
from src.version import __version__
from src.ui.waveform_widget import WaveformWidget, SECTION_COLOR
from src.ui.video_panel import VideoPanel
from src.ui.widgets import ElideLabel, FlowLayout, ResetSlider, GripSplitter, VideoWindow, fit_to_screen, format_time, grip_separator_style, group, place_beside

AUDIO_EXTENSIONS = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac", ".wma", ".opus", ".aiff", ".aif"}
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".wmv", ".m4v", ".mpeg", ".mpg"}
MEDIA_FILTER = (
    "Audio and video (" + " ".join(f"*{ext}" for ext in sorted(AUDIO_EXTENSIONS | VIDEO_EXTENSIONS)) + ");;"
    "All files (*)"
)
SPEED_MIN, SPEED_MAX = 10, 190  # what can be typed or set
EXPORT_FORMATS = (("MP4 video", ".mp4"), ("MP3", ".mp3"), ("WAV", ".wav"), ("FLAC", ".flac"), ("M4A", ".m4a"))


def export_seconds(span, loops, speed):
    """How long an exported file is: the stretch played ``loops`` times at ``speed`` (0.5 = half speed, twice as long)."""
    return max(0.0, span) * max(1, loops) / max(0.01, speed)


def export_length_text(span, loops, speed):
    seconds = round(export_seconds(span, loops, speed))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours} h {minutes} min {secs} s"
    if minutes:
        return f"{minutes} min {secs} s" if secs else f"{minutes} min"
    return f"{secs} s"


BEAT_HALF_SPEED = "behaviors/beat_half_speed"  # Settings > Behaviors: a click on one beat repeats it at half speed
BEAT_SPEED = 0.5  # (owner, 28 Nov 2026: "click on one beat without drag selects just that beat and repeats it but at 50% tempo")
SLIDER_MAX = 130  # the main slider: 100% three-quarters along, more room to slow down (owner, 24 Nov 2026)
IDLE_RELEASE_SECONDS = 20 * 60
log = logging.getLogger("slowdreamer")


def is_media(path):
    return Path(path).suffix.lower() in AUDIO_EXTENSIONS | VIDEO_EXTENSIONS


def media_type(path):
    return "video" if Path(path).suffix.lower() in VIDEO_EXTENSIONS else "audio"


class _Relay(QObject):
    """Delivers background-thread results on the GUI thread."""
    finished = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.finished.connect(lambda callback, result: callback(result))


def run_in_background(relay, work, on_done):
    def runner():
        try:
            result = work()
        except Exception as error:  # reported to the GUI thread
            result = error
        relay.finished.emit(on_done, result)
    threading.Thread(target=runner, daemon=True).start()


def count_in_plan(track, position, bars, speed):
    """The count-in before playing from ``position``: ([(seconds, accented)], lead seconds), or None without a beat.

    It counts the beats leading up to the first beat at or after ``position``, at the tempo there and the playing
    speed. A part bar (playing from the middle of a bar, a pickup) counts as one of the bars. With two bars the
    first is in half time (one... two... one two three four). Counting stops when the music starts."""
    beats = np.asarray(track.beats or [], dtype=float)
    if len(beats) < 4 or bars not in (1, 2):
        return None
    i = int(np.searchsorted(beats, position - 0.03))
    if i >= len(beats):
        return None
    near = np.diff(beats[max(0, i - 4):i + 5])
    beat = float(np.median(near)) if len(near) else 0.0
    if beat <= 0.05:
        return None
    starts = sorted(bar_indexes(list(beats), track.per_bar, track.downbeat, track.sections))
    before = [b for b in starts if b <= i]
    per_bar = track.per_bar or 4
    if len(before) >= 2:
        per_bar = before[-1] - before[-2] or per_bar
    elif before and len(starts) > len(before):
        per_bar = starts[len(before)] - before[-1] or per_bar
    into = (i - before[-1]) % per_bar if before else 0  # beats of this bar before the first beat played
    count = (bars - 1) * per_bar + (into or per_bar)
    gap = beat / speed  # seconds between clicks as heard
    lead = count * gap - max(0.0, beats[i] - position) / speed
    clicks = []
    for m in range(count, 0, -1):  # m beats before beat i
        at = (count - m) * gap
        if at >= lead - 0.01:
            break  # the music has started
        place = (into - m) % per_bar  # where this beat falls in its bar
        j = count - m  # beats counted so far
        if bars == 2 and j < per_bar and (j % 2 if per_bar % 2 == 0 else j):
            continue  # the first of two bars in half time: every other beat (once a bar in 3/4)
        clicks.append((at, place == 0))
    return clicks, max(0.0, lead)


NO_QUESTIONS = bool(os.environ.get("SD_NO_ANALYSIS_QUESTION"))  # the automatic tests answer for themselves


class MainWindow(QMainWindow):
    PAN_UNITS = 10000
    _scoreRendered = Signal(int, object)  # Score notes: (render number, the sound) from the helper thread

    def __init__(self, app, project_name=None):
        super().__init__()
        self.app = app
        self.store = app.store
        self.settings = app.settings
        self.engine = AudioEngine()
        self.relay = _Relay()
        self.tracks = []
        self.active = -1
        self.project_name = project_name
        self._load_token = 0
        self._heard_beats = None  # the beats as found, before fitting them between the player's downbeats
        self._counted_with_notes = None  # the notes the bars were last counted with (outside 4/4)
        self._note_undo = []  # [(track, what, fields before)]: Ctrl+Z on the score (a user, 24 Nov 2026)
        self._audio_ready = False
        self._released = False
        self._last_activity = time.time()
        self._scrub_was_playing = False
        self._pan_scrub_active = False
        self._pan_scrub_was_playing = False
        self._splitter_sizes_before_crop = None
        self._video_crop_zoomed = False
        self._video_failed = False
        self._retried_video = False
        self._was_maximized_before_fullscreen = False
        self._video_window = None
        self._video_placeholder = None
        self._splitter_sizes_before_detach = None
        self._video_still = False
        self._force_close = False
        self._notes_key = None
        self._pitch_lines = {}  # (media, part): the pitch line found for Microtonal mode
        self._last_notes_refresh = 0.0
        self._last_focus = -100.0
        self._side_by_side = False
        self._beat_dialog = None
        self._side_row = None
        self._side_split = None  # side by side: the handle between the waveform and the score
        self._stems_job = None
        self._leads_stop = None  # set while lead instruments are being taken out (Analyze menu): stops it
        self._tip_card, self._tip_until = None, 0  # the tip jar (tip_card.py)
        self._beside = None  # the Analyze, Split or Django window open beside the song
        self._smart_job = None
        self._stems_waiting = []
        self._current_tune = None
        self._underflow_mark = 0
        self._last_performance_check = 0.0
        self._blank = Project()
        fit_to_screen(self, 1600, 820)
        self.setAcceptDrops(True)

        self._build_ui()
        self._build_menu()
        self._start_pedals()
        self._update_title()
        self._activities = {}
        self._activity_started = {}
        self._last_activity_second = 0
        self.activity_label = QLabel()
        self.activity_label.setStyleSheet("color: #ff9933; font-size: 14px; font-weight: 600; padding: 0 8px;")
        self.activity_label.hide()
        self.statusBar().addPermanentWidget(self.activity_label)
        # Each job in orange, with its own X to cancel it.
        self.activity_bar = QWidget()
        self.activity_row = QHBoxLayout(self.activity_bar)
        self.activity_row.setContentsMargins(0, 0, 0, 0)
        self.activity_row.setSpacing(2)
        self.activity_widgets = {}
        self.statusBar().addPermanentWidget(self.activity_bar)
        self._build_finder_bar()
        self._toast = QLabel(self)
        self._toast.setStyleSheet("background: rgba(30, 30, 46, 235); color: #ff9933; font-size: 17px; font-weight: 600;"
                                  "border: 2px solid #ff9933; border-radius: 10px; padding: 14px 22px;")
        self._toast.hide()
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._toast.hide)
        # Short messages float at the bottom left and fade, and the strip along the bottom shows only while work runs
        # (owner, 25 Nov: "there's a grey bar on the screen that takes up a lot of space and does nothing").
        self._note = QLabel(self)
        self._note.setStyleSheet("background: rgba(30, 30, 46, 225); color: #cdd6f4; font-size: 13px; padding: 4px 10px;"
                                 " border-radius: 6px;")
        self._note.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._note.hide()
        self._note_timer = QTimer(self)
        self._note_timer.setSingleShot(True)
        self._note_timer.timeout.connect(self._note.hide)
        self.statusBar().hide()

        self._last_tick_state = None
        self._beat_job = None
        self._drums_job = None
        self._score_job = None
        self._score_window = None
        self._play_beat = False  # the Beat menu's "Play the beat" box: off until asked for
        self._click_series = None  # clicks so far while setting the downbeat on the waveform
        self._beat_clicks = None  # clicks so far while giving the beat by clicking two beats
        self._deeper_job = None
        self._split_run = None
        self._tap_dialog = None
        self._stems_partial = False
        self._selection_button = None
        self._rest_button = None
        self._selection_goal = None  # the passage being worked on first
        self._after_beat = None  # a selection's notes and split, waiting for the beat
        self._analysis_started = False  # nothing is analyzed until the player chooses
        self._waiting_for_section = False
        self._notes_finished_key = None
        self._score_when_ready = False  # the score opens once the notes being found are all found
        self._steps_tried = set()  # analysis steps started for this track (a failed or stopped one isn't tried again)
        self._showing_stems = None
        self._part_keys = {}
        self._last_parts_refresh = 0.0
        self._started = False  # playing or paused part-way, rather than just opened or finished
        self._preview = None  # while a loop's edge is dragged: whether it was playing, and when it last restarted
        self._resume_after_busy = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(33)
        self._persist_timer = QTimer(self)
        self._persist_timer.setSingleShot(True)
        self._persist_timer.timeout.connect(self._persist)
        self._analyze_timer = QTimer(self)
        self._analyze_timer.setInterval(2000)
        self._analyze_timer.timeout.connect(self._update_analyze_button)
        self._analyze_timer.start()
        self._idle_timer = QTimer(self)
        self._idle_timer.timeout.connect(self._release_if_idle)
        self._idle_timer.start(60_000)

    # ----- state helpers ----------------------------------------------------
    @property
    def project(self):
        return self.tracks[self.active] if 0 <= self.active < len(self.tracks) else self._blank

    @property
    def is_empty(self):
        return not self.tracks and not self.project_name

    @property
    def is_video(self):
        return self.project.media_type == "video" and not self._video_failed and not self._video_still and (
            self.video.isVisible() or self._video_window is not None
        )

    def _status(self, text, ms=4000):
        note = getattr(self, "_note", None)
        if note is None:  # still being built
            return
        trainer = self._trainer_open()
        if trainer is not None:
            # In the Trainer, messages go in its own strip above the score (owner, 25 Nov: "is there another place to put
            # the notifications when in trainer?"), not over the score.
            note.hide()
            trainer.show_message(text, ms if ms > 0 else 8000)
            return
        note.setText(text)
        note.setMaximumWidth(max(200, self.width() - 40))
        note.adjustSize()
        self._place_note()
        note.show()
        note.raise_()
        self._note_timer.start(ms if ms > 0 else 8000)

    def _place_note(self):
        bar = self.statusBar()
        below = bar.height() if bar.isVisible() else 0
        self._note.move(8, self.height() - below - self._note.height() - 8)

    def _fit_status_bar(self):
        """The strip along the bottom only while work runs or its buttons are wanted."""
        bar = self.statusBar()
        wanted = bool(self._activities) or any(b is not None and b.isVisibleTo(bar) for b in
                                                (getattr(self, "_selection_button", None), getattr(self, "_rest_button", None),
                                                 getattr(self, "finder_bar", None)))
        if wanted != self.statusBar().isVisible():
            self.statusBar().setVisible(wanted)
            if self._note.isVisible():
                self._place_note()
            if getattr(self, "_trainer_top", None) is not None:
                QTimer.singleShot(0, self._fit_trainer)

    def _activity(self, key, text=None):
        """Work going on in the background, shown in orange at the bottom right; None removes it."""
        if text:
            self._activity_started.setdefault(key, time.monotonic())
            self._activities[key] = text
        else:
            self._activities.pop(key, None)
            self._activity_started.pop(key, None)
        self._show_activities()

    def _update_selection_button(self):
        """A way to interrupt long work for what's selected now."""
        if self._selection_button is None:
            self._selection_button = QPushButton("Do my selection first")
            self._selection_button.setToolTip("Works on the selected passage next, then carries on with the rest of the track")
            self._selection_button.clicked.connect(self._selection_first)
            self.activity_row.insertWidget(0, self._selection_button)
            self._rest_button = QPushButton("Analyze the rest of the track")
            self._rest_button.setToolTip("Only a section was analyzed: carry on with the rest of the track")
            self._rest_button.clicked.connect(self._analyze_rest)
            self.activity_row.insertWidget(0, self._rest_button)
        track = self.project
        selected = (track.loop_start, track.loop_end) if track.loop_start is not None else None
        notes = self.app.analysis.tracks.get(self._notes_key) if self._notes_key else None
        busy = (notes is not None and (notes.next_chunk(0.0) is not None if hasattr(notes, "next_chunk") else notes.progress < 1.0)) or self._split_run is not None
        self._selection_button.setVisible(bool(busy and selected and selected != self._selection_goal))
        self._rest_button.setVisible(bool(self.tracks) and track.analysis_mode == "section_only" and self._selection_goal is not None)
        self._fit_status_bar()

    def _analyze_rest(self):
        """Only a section was analyzed: now the rest, as if a section first had been chosen."""
        track = self.project
        track.analysis_mode = "section"
        track.section_span = None
        self.app.analysis.limit(track.media_path, None)
        self._schedule_persist()
        steps = tuple(track.analysis_steps or ("notes", "beat"))
        if "split" in steps and not self._stems_manifest() and self._split_run is None and self._stems_job is None:
            self._start_split(self.STEM_MODELS["best"], "play", None, selection=self._selection_goal)
        if self._notes_key:
            self._notes_updated(self._notes_key)
        self._status("Carrying on with the rest of the track.")
        self._update_selection_button()
        QTimer.singleShot(0, self._continue_analysis)

    def _show_activities(self):
        # Everything shows how long it has been going, so it never looks stuck: a split's first piece takes minutes
        # at 0%, and note finding waits its turn meanwhile (owner, 15 Nov: "0% for two processes").
        parts = []
        for key, text in self._activities.items():
            elapsed = int(time.monotonic() - self._activity_started.get(key, time.monotonic()))
            if elapsed >= (10 if "%" in text else 2) and "min left" not in text:  # a countdown needs no clock
                text += f" {elapsed // 60}:{elapsed % 60:02d}"
            parts.append((key, text))
        order = self.ACTIVITY_ORDER
        parts.sort(key=lambda item: order.index(item[0]) if item[0] in order else len(order))
        self.activity_label.setText("   •   ".join(text for _key, text in parts))
        self._update_selection_button()
        self.activity_label.hide()
        for key in [key for key in self.activity_widgets if key not in self._activities]:
            for widget in self.activity_widgets.pop(key):
                self.activity_row.removeWidget(widget)
                widget.deleteLater()
        for key, text in parts:
            if key not in self.activity_widgets:
                label = ElideLabel()  # shortens with "…" rather than pushing the window past the screen
                label.setStyleSheet("color: #ff9933; font-size: 14px; font-weight: 600; padding: 0 4px;")
                self.activity_row.addWidget(label)
                widgets = [label]
                if key in self.CANCELLABLE:
                    stop = QToolButton()
                    stop.setText("✕")
                    stop.setToolTip("Stop this")
                    stop.setAutoRaise(True)
                    stop.clicked.connect(lambda _checked=False, k=key: self._cancel_activity(k))
                    self.activity_row.addWidget(stop)
                    widgets.append(stop)
                self.activity_widgets[key] = widgets
            self.activity_widgets[key][0].setText(text)
        # In the order the work gets done (owner, 15 Nov: "in order of priority of what it's working on").
        place = 1 if self._selection_button is not None else 0
        for key, _text in parts:
            for widget in self.activity_widgets[key]:
                if self.activity_row.indexOf(widget) != place:
                    self.activity_row.removeWidget(widget)
                    self.activity_row.insertWidget(place, widget)
                place += 1

    # The order things are worked on: opening first, then the steps chosen at opening, then the rest.
    ACTIVITY_ORDER = ("load", "reload", "video", "beat", "notes", "stems", "leads", "parts", "drums", "score", "smart",
                      "deeper", "export", "shrink")

    CANCELLABLE = ("notes", "beat", "drums", "stems", "leads", "score", "deeper", "smart")

    def _cancel_activity(self, key):
        """The X beside a job in the status line."""
        if key == "notes":
            self._forget_notes()
        elif key == "smart" and getattr(self, "_smart_job", None) is not None:
            self.app.analysis.cancel(self._smart_job)
            self._smart_job = None
            self._activity("smart")
            self.notes_panel.smart.setChecked(False)
        elif key == "beat" and self._beat_job is not None:
            self.app.analysis.cancel(self._beat_job)
            self._beat_job = None
            self._activity("beat")
        elif key == "drums" and self._drums_job is not None:
            self.app.analysis.cancel(self._drums_job)
            self._drums_job = None
            self._activity("drums")
            self.drums_panel.status.setText("Stopped")
        elif key == "stems" and self._stems_job is not None:
            self._separate_stems()
        elif key == "leads" and self._leads_stop is not None:
            self._leads_stop.set()
        elif key == "score":
            self._score_cancelled()
        elif key == "deeper" and self._deeper_job is not None:
            self.app.analysis.cancel(self._deeper_job)
            self._deeper_job = None
            self._activity("deeper")

    def _refuse_when_overloaded(self):
        if not self.app.analysis.overloaded():
            return False
        QMessageBox.information(self, "SlowDreamer", "At this time, the processor is overloaded. Please wait for other processes to complete.")
        return True

    def _announce(self, text):
        """A short note in the middle of the window that work has started; it fades by itself."""
        toast = self._toast
        toast.setText(text)
        toast.setMaximumWidth(max(200, self.width() - 40))  # never past the right edge on a small screen
        toast.setWordWrap(True)
        toast.adjustSize()
        # With the Trainer open it goes low, over the score or waveform, not over the Trainer's controls.
        y = (self.height() - toast.height() - 70) if getattr(self, "_trainer_top", None) is not None else max(40, self.height() // 3)
        toast.move(max(0, (self.width() - toast.width()) // 2), y)
        toast.show()
        toast.raise_()
        self._toast_timer.start(3500)

    # ----- the tip jar (tip_card.py; owner, 27 Dec 2026) ----------------------
    TIP_WAIT_MS = 3000  # between looks for a quiet moment
    TIP_PATIENCE = 30 * 60  # seconds after which that good moment is over

    def _good_moment(self):
        """Something just finished well (an export, a split, a Trainer session): perhaps ask for a tip, once it's quiet."""
        if NO_QUESTIONS or self._tip_until or not self.app.tips.due():
            return
        self._tip_until = time.monotonic() + self.TIP_PATIENCE
        QTimer.singleShot(self.TIP_WAIT_MS, self._try_tip)

    def _try_tip(self):
        """Never over music, a question or an open window, and never in a window that isn't being used."""
        if not self._tip_until:
            return
        if self not in self.app.windows or time.monotonic() > self._tip_until or not self.app.tips.due():
            self._tip_until = 0
            return
        if not self._quiet():
            QTimer.singleShot(self.TIP_WAIT_MS, self._try_tip)
            return
        self._tip_until = 0
        self.app.tips.later()  # left unanswered, it counts as Maybe later
        self._show_tip_card()

    def _quiet(self):
        """Nothing playing, no question or other window open, no card showing, and this window in use."""
        return not (any(window.engine.playing for window in self.app.windows) or not self.isActiveWindow()
                    or QApplication.activeModalWidget() is not None or QApplication.activePopupWidget() is not None
                    or self._beside is not None or getattr(self, "_trainer_top", None) is not None
                    or self._tip_card is not None)

    def show_update(self, version):
        """The app found a newer version (core/updates.py). False when this isn't a quiet moment, or a tip is waiting."""
        if self._tip_until or not self._quiet():
            return False
        from src.ui.update_card import UpdateCard
        self._tip_card = UpdateCard(self, version)
        self._tip_card.show()
        self._tip_card.raise_()
        return True

    def _show_tip_card(self, asked=False):
        from src.ui.tip_card import TipCard
        if self._tip_card is not None:
            self._tip_card._away()
        self._tip_card = TipCard(self, self.app.tips, asked)
        self._tip_card.show()
        self._tip_card.raise_()

    def _update_title(self):
        # The project comes first so the taskbar preview shows it even when cut short.
        if self.project_name:
            title = f"Project: {self.project_name}"
            if self.tracks:
                title += f"  –  Track: {self.project.name}"
        elif self.tracks:
            title = f"{self.project.name} – SlowDreamer"
        else:
            title = "SlowDreamer"
        self.setWindowTitle(title)
        if self._video_window is not None:
            self._video_window.setWindowTitle(f"{self.project.name} (video) – SlowDreamer")

    # ----- UI ---------------------------------------------------------------
    def _build_ui(self):
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(4)

        self.tools_widget = QWidget()
        tools = QHBoxLayout(self.tools_widget)
        tools.setContentsMargins(0, 1, 6, 1)
        tools.setSpacing(4)
        self.btn_trim = QPushButton("Trim")
        self.btn_trim.setToolTip("Choose new start and end points (Ctrl+T)")
        self.btn_trim.clicked.connect(self._trim_button)
        self.btn_notes = QPushButton("Show Notes")
        self.btn_notes.setToolTip("Show or hide the notes found in this track")
        self.btn_notes.clicked.connect(self._detect_notes)
        self.btn_stems = QPushButton("Split Instruments")
        self.btn_stems.setToolTip("Create separate files for vocals, drums, bass, and other instruments")
        self.btn_stems.clicked.connect(self._separate_stems)
        self.btn_video_window = QPushButton("Pop Out Video")
        self.btn_video_window.clicked.connect(self._toggle_video_window)
        self.btn_youtube = QPushButton("YouTube")
        self.btn_youtube.clicked.connect(lambda: self.app.open_youtube(self))
        self.btn_beat = QPushButton("Beat")
        self.btn_beat.setToolTip("Find the tempo, then control speed in BPM")
        self.btn_beat.clicked.connect(self._beat_button)
        self.btn_drums = QPushButton("Drums")
        self.btn_drums.setToolTip("Show drum hits by instrument, with export")
        self.btn_drums.clicked.connect(self._drums_button)
        # One Analyze button for finding notes, splitting and drums (owner, 11 Nov); Beat stays its own button.
        self.btn_analyze = QPushButton("Analyze")
        self.btn_analyze.setToolTip("The beat, notes, note finders, splitting and drums: everything in one window")
        self.btn_analyze.clicked.connect(lambda: self._analyze_button())
        self.project_label = QLabel("Project:")
        self.project_combo = QComboBox()
        self.project_combo.setProperty("learn_name", "Project")  # for Learning mode
        self.project_combo.setFixedWidth(150)
        self.project_combo.view().setMinimumWidth(240)
        self.project_combo.setToolTip("Switch project, or add, organize and delete")
        self.project_combo.activated.connect(self._project_chosen)
        self.track_separator = QLabel(":")
        self.track_combo = QComboBox()
        self.track_combo.setFixedWidth(170)
        self.track_combo.setToolTip("Tracks in this project")
        self.track_combo.currentIndexChanged.connect(self._tab_changed)
        self.track_separator.hide()
        self.track_combo.hide()
        tools.addWidget(self.project_label)
        tools.addWidget(self.project_combo)
        tools.addWidget(self.track_separator)
        tools.addWidget(self.track_combo)
        # Trim lives in the Edit menu (owner, 19 Nov: "it doesn't have to be out on the screen"); its button shows
        # only while trimming, as "Commit Trim", so the handles always have a visible way to finish.
        self.tool_buttons = [self.btn_analyze, self.btn_beat, self.btn_video_window, self.btn_youtube]
        tools.addWidget(self.btn_trim)
        self.btn_trim.hide()
        # Analyzing a section (owner, 19 Nov): select it, play it, move it about until it's right, then this starts
        # the analysis. Shown only while a section is being chosen.
        self.btn_commit_section = QPushButton("Commit selection")
        self.btn_commit_section.setToolTip("Analyze the selected section (play it and adjust it first)")
        self.btn_commit_section.setStyleSheet("QPushButton { background: #2e7d32; color: white; font-weight: bold; padding: 3px 12px; }"
                                              " QPushButton:disabled { background: #5a6b5b; color: #c8d0c8; }")
        self.btn_commit_section.clicked.connect(self._commit_section)
        self.btn_commit_section.hide()
        tools.addWidget(self.btn_commit_section)
        for button in self.tool_buttons:
            tools.addWidget(button)
        self.btn_more = QToolButton()
        self.btn_more.setText("More ▾")
        self.btn_more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_more.setMenu(QMenu(self.btn_more))
        self.btn_more.hide()
        tools.addWidget(self.btn_more)

        self.splitter = GripSplitter(Qt.Orientation.Vertical)
        # Every area can be dragged all the way shut, the video too (owner, 15 Nov): its divider stays to drag it back.
        self.splitter.setChildrenCollapsible(True)
        self.splitter.push_past = self._push_past_waveform
        self.video = VideoPanel()
        self.video.cropChanged.connect(self._on_video_crop_changed)
        self.video.decodeFailed.connect(self._on_video_failed)
        self.video.ready.connect(self._on_video_ready)
        self.video.stillNoPicture.connect(self._on_video_slow)
        self.wave_follow_setting()
        self.video.hide()
        self.splitter.addWidget(self.video)

        self.wave = WaveformWidget()
        self.wave.seeked.connect(self._seek)
        self.wave.markerRequested.connect(self._add_marker_at)
        self.wave.loopDragged.connect(self._set_loop)
        self.wave.loopAdjusted.connect(self._move_loop)
        self.wave.loopPreview.connect(self._loop_preview)
        self.wave.loopCleared.connect(self._clear_loop)
        self.wave.clickedInLoop.connect(self._score_clear_loop)  # the same as a click on the score
        self.wave.sectionLoopRequested.connect(self._set_loop)
        self.wave.scrubStarted.connect(self._begin_scrub)
        self.wave.scrubbed.connect(self._scrub_to)
        self.wave.scrubFinished.connect(self._end_scrub)
        self.wave.viewChanged.connect(self._sync_pan_slider)
        self.wave_follow_setting()
        self.wave.playFromRequested.connect(self._play_from)
        self.wave.markerMoved.connect(self._marker_moved)
        self.wave.markerMenuRequested.connect(self._marker_menu)
        self.wave.downbeatPicked.connect(self._downbeat_clicked)
        self.wave.pickCancelled.connect(self._beat_clicks_stopped)
        self.wave.contextRequested.connect(lambda seconds, where: self._context_menu(seconds, where))
        self.wave.beatMoved.connect(self._beat_moved)
        self.pan_slider = QScrollBar(Qt.Orientation.Horizontal)
        self.pan_slider.setRange(0, 0)
        self.pan_slider.setMinimumHeight(16)
        self.pan_slider.setToolTip("Zoom in, then slide to move through the track; hold and drag the handle to scrub")
        self.pan_slider.valueChanged.connect(self._pan_changed)
        self.pan_slider.sliderPressed.connect(self._begin_pan_scrub)
        self.pan_slider.sliderReleased.connect(self._end_pan_scrub)
        self.pan_slider.setEnabled(False)
        wave_area = self.wave_area = QWidget()
        wave_layout = self.wave_layout = QVBoxLayout(wave_area)
        wave_layout.setContentsMargins(0, 0, 0, 0)
        wave_layout.setSpacing(0)
        wave_layout.addWidget(self.wave, 1)
        wave_layout.addWidget(self.pan_slider)
        self.splitter.addWidget(wave_area)
        # Dragging the divider to the bottom hides the waveform, to the top hides the video.
        self.splitter.setCollapsible(0, True)
        self.splitter.setCollapsible(1, True)
        self.splitter.setStretchFactor(0, 2)
        self.splitter.setStretchFactor(1, 1)
        root.addWidget(self.splitter, 1)

        # The controls under the waveform wrap onto more rows when the window is narrow (owner, 16 Nov: "make everything
        # fit cleanly on any size screen"); wide, they look as before: playing at the left, zoom in the middle, time at the right.
        controls = self.controls = QWidget()
        flow = self.controls_flow = FlowLayout(controls, spacing=12, row_spacing=6)
        flow.setContentsMargins(10, 6, 10, 4)
        self.btn_play = QPushButton("Play")
        self.btn_play.clicked.connect(self._play_button)
        self.btn_stop = QPushButton("Pause")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._pause_button)
        # The waveform's zoom right by Play (owner, 16 Nov); no Fit button: - stops at the whole track.
        self.zoom_buttons = []
        for text, tip, handler in (("−", "Zoom out (all the way shows the whole track)", lambda: self._adjust_zoom(1 / 1.25)),
                                   ("+", "Zoom in", lambda: self._adjust_zoom(1.25))):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.setFixedWidth(34)
            button.clicked.connect(handler)
            self.zoom_buttons.append(button)
        self.zoom_label = QLabel("1.0x")
        self.zoom_label.setMinimumWidth(34)

        self.speed_title = QLabel("Speed")
        self.speed_slider = ResetSlider(Qt.Orientation.Horizontal, reset_value=100, snap=5)
        self.speed_slider.setProperty("learn_name", "Speed slider")  # for Learning mode
        self.speed_slider.setRange(SPEED_MIN, SLIDER_MAX)
        self.speed_slider.setValue(100)
        self.speed_slider.setFixedWidth(170)
        self.speed_slider.setMinimumHeight(28)  # room for the taller 100% mark
        self.speed_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.speed_slider.setToolTip("Drag in 5% steps • click the handle to return to 100%")
        self.speed_slider.valueChanged.connect(self._slider_changed)
        self.btn_speed = QPushButton("100%")
        self.btn_speed.setProperty("learn_name", "Speed box")  # for Learning mode
        self.btn_speed.setToolTip("Open the larger speed control for 1% steps")
        self.btn_speed.setMinimumWidth(64)
        self.btn_speed.clicked.connect(self._open_speed_adjustment)
        # With a tempo, the speed as a percentage too: type either one and the other follows.
        self.speed_pct = QSpinBox()
        self.speed_pct.setRange(SPEED_MIN, SPEED_MAX)
        self.speed_pct.setSuffix("%")
        self.speed_pct.setValue(100)
        self.speed_pct.setToolTip("Speed as a percentage of the original tempo")
        self.speed_pct.valueChanged.connect(lambda v: self._set_speed(v / 100.0))
        self.speed_pct.hide()
        trainer = QPushButton("Trainer")
        trainer.setToolTip("Practise the loop from slow up to a target speed, or round the keys")
        trainer.clicked.connect(self._open_trainer)

        self.pitch = QDoubleSpinBox()
        self.pitch.setRange(-12, 12)
        # Half steps only, no decimals (owner, 4 Dec: -7.5 played between the notes); the Cents box does fine tuning.
        self.pitch.setDecimals(0)
        self.pitch.setSingleStep(1)
        self.pitch.setSuffix(" st")
        self.pitch.setProperty("learn_name", "Pitch")  # for Learning mode
        self.pitch.setFixedWidth(76)
        self.pitch.valueChanged.connect(self._pitch_changed)
        self.pitch_cents = QSpinBox()
        self.pitch_cents.setRange(-99, 99)
        self.pitch_cents.valueChanged.connect(self._pitch_changed)
        self.btn_cents = QPushButton("Cents 0¢")
        self.btn_cents.setToolTip("Open the fine pitch control")
        self.btn_cents.clicked.connect(self._open_cents_adjustment)

        # Snap to beat where Fit was (owner, 16 Nov): a dragged loop takes whole beats.
        self.snap_box = QCheckBox("Snap to beat")
        self.snap_box.setToolTip("Loops dragged on the waveform take whole beats; a red line marks every bar (needs a beat)")
        self.snap_box.setChecked(self.settings.value("wave/snap_to_beat", False, type=bool))
        self.snap_box.toggled.connect(self._snap_toggled)
        self.wave.snap_to_beat = self.snap_box.isChecked()
        # Select full measures, under Snap to beat (owner, 17 Dec 2026): a drag on the waveform or the score takes a
        # whole number of measures from the beat it started on, which needn't be beat 1.
        self.measures_box = QCheckBox("Select full measures")
        self.measures_box.setToolTip("Dragged selections take whole measures, counted from the beat you start on "
                                     "(start on beat 2 and it runs to beat 2 of the next bar); needs a beat")
        self.measures_box.setChecked(self.settings.value("wave/full_measures", False, type=bool))
        self.measures_box.toggled.connect(self._measures_toggled)
        self._measures_toggled(self.measures_box.isChecked(), save=False)

        self.time_label = QLabel("0:00.0 / 0:00.0")
        self.time_label.setStyleSheet("font-size: 14px; font-weight: 600;")
        # A fixed size, so the counter changing 30 times a second doesn't lay out the button rows again each time.
        counter_font = QFont(self.time_label.font())
        counter_font.setPixelSize(14)
        counter_font.setWeight(QFont.Weight.DemiBold)
        counter = QFontMetrics(counter_font)
        self.time_label.setFixedSize(counter.horizontalAdvance("000:00.0 / 000:00.0") + 12, counter.height() + 6)
        self.btn_side = QPushButton("Side by side")
        self.btn_side.setCheckable(True)
        self.btn_side.setToolTip("Waveform and controls on the left, video on the right")
        self.btn_side.clicked.connect(self._toggle_side_by_side)
        self.btn_fullscreen = QPushButton("Full screen")
        self.btn_fullscreen.clicked.connect(self._toggle_fullscreen)
        self.btn_metronome = QPushButton("Metronome")
        self.btn_metronome.setToolTip("An on-screen metronome (Songtronome's Simple mode), at the music's playback tempo once the beat is found")
        self.btn_metronome.clicked.connect(self._show_metronome)
        self._metronome = None

        self.play_group = group(self.btn_play, self.btn_stop, *self.zoom_buttons, self.zoom_label)
        # Count in (owner, 16 Nov): 1 or 2 bars of clicks at the music's tempo before it plays.
        self.count_box = QCheckBox("Count in")
        self.count_box.setToolTip("Before the music plays, count in at its tempo (needs a beat)")
        self.count_bars = QComboBox()
        self.count_bars.addItem("1 bar", 1)
        self.count_bars.addItem("2 bars", 2)
        self.count_bars.setItemData(1, "Two bars, the first in half time: one... two... one two three four", Qt.ItemDataRole.ToolTipRole)
        self.count_bars.setToolTip("How many bars to count in; a pickup's part bar counts as one")
        count = self.settings.value("count_in", 0, type=int)
        self.count_box.setChecked(count > 0)
        self.count_bars.setCurrentIndex(1 if count == 2 else 0)
        self.count_box.toggled.connect(self._count_in_changed)
        self.count_bars.currentIndexChanged.connect(self._count_in_changed)
        self.speed_group = group(self.speed_title, self.speed_slider, self.btn_speed, self.speed_pct, trainer, self.count_box, self.count_bars)
        self.pitch_group = group(QLabel("Pitch"), self.pitch, self.btn_cents)
        self.snap_group = QWidget()
        snaps = QVBoxLayout(self.snap_group)
        snaps.setContentsMargins(0, 0, 0, 0)
        snaps.setSpacing(0)
        snaps.addWidget(self.snap_box)
        snaps.addWidget(self.measures_box)
        self.right_group = group(self.time_label, self.btn_metronome)
        # Side by side and Full screen sit at the right end of the menu bar (owner, 28 Nov 2026: "Put side by side and
        # full screen on the right side of that menu bar"), after the tool buttons.
        self.tools_widget.layout().addWidget(self.btn_side)
        self.tools_widget.layout().addWidget(self.btn_fullscreen)
        flow.addWidget(self.play_group)
        flow.addWidget(self.speed_group)
        flow.addWidget(self.pitch_group)
        flow.addWidget(self.snap_group, spread=True)
        flow.addWidget(self.right_group, spread=True)
        root.addWidget(controls)
        # A hidden score stays at the bottom as a slim bar with its grip, one click to open again (owner, 15 Nov:
        # "when you hide it there's no obvious way to reopen it").
        self.score_bar = QPushButton("▲   Score   ▲")
        self.score_bar.setToolTip("Open the score")
        self.score_bar.setFixedHeight(22)
        self.score_bar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.score_bar.setStyleSheet("QPushButton { background: #45475a; color: #cdd6f4; border: none; font-weight: 600; }"
                                     " QPushButton:hover { background: #585b70; }")  # the same dark grip as the dividers
        self.score_bar.clicked.connect(self._open_score_from_bar)
        self.score_bar.hide()
        root.addWidget(self.score_bar)
        self.root_layout = root
        self.setCentralWidget(central)

        self.notes_panel = NotesPanel(self.settings)
        self.notes_panel.seekRequested.connect(self._seek)
        self.notes_panel.playPauseRequested.connect(self._space)
        self.notes_panel.filesDropped.connect(lambda paths: self.app.open_paths(paths, None))
        self.notes_panel.hideRequested.connect(lambda: self.notes_dock.hide())
        self.notes_panel.part.currentIndexChanged.connect(lambda _index: self._part_changed())
        self.notes_panel.listeningChanged.connect(self._listening_changed)
        self.notes_panel.busyChanged.connect(self._set_busy)
        self.notes_panel.fullScoreRequested.connect(self._full_score)
        self.notes_panel.staff.loopDragged.connect(self._set_loop)
        self.notes_panel.staff.loopAdjusted.connect(self._move_loop)
        self.notes_panel.staff.loopPreview.connect(self._loop_preview)
        self.notes_panel.staff.section_source = self.wave
        self.notes_panel.staff.beatPicked.connect(self._score_beat_picked)
        self.notes_panel.staff.beatClicked.connect(self._score_beat_clicked)
        self.notes_panel.tabStringChosen.connect(self._tab_string_chosen)
        self.wave.seeked.connect(lambda _s: self._forget_score_beat())
        self.wave.loopDragged.connect(lambda *_a: self._forget_score_beat())
        self.notes_panel.mixerRequested.connect(self._mixer_bar)
        self.notes_panel.drumsRequested.connect(self._drums_button)
        self.notes_panel.smartRequested.connect(self._smart_filter)
        self.notes_panel.meterChosen.connect(self._meter_chosen)
        self.notes_panel.retuneRequested.connect(self._retune_to_440)
        self.notes_panel.barLinesChosen.connect(lambda on: (setattr(self.project, "bar_lines", on), self._sync_grid(), self._schedule_persist()))
        self.notes_panel.irealRelocateRequested.connect(self._relocate_ireal)
        self.notes_panel.irealDeleteRequested.connect(self._delete_ireal)
        self.notes_panel.irealKeyRequested.connect(self._choose_ireal_key)
        # With split parts on the score, Staff options' Clefs and Written apply to the parts (the mixer shows the same choice).
        self.notes_panel.partStaffChosen.connect(lambda kind, octave: self._showing_stems and (
            self.mixer_panel.set_staff(kind, octave) or self.mixer_panel.partsChanged.emit()))
        self.notes_panel.filtersChanged.connect(lambda: [self._part_notes_updated(key, True) for key in list(self._part_keys.values())])
        self.notes_panel.staff.listenDeeperRequested.connect(self._listen_deeper)
        self.notes_panel.staff.contextRequested.connect(lambda seconds, where: self._context_menu(seconds, where, on_score=True))
        self.notes_panel.pitch_page.lineWanted.connect(self._pitch_line)
        self.notes_panel.hipHopChanged.connect(lambda on: on and QTimer.singleShot(0, self._hip_hop))
        self.notes_panel.pitch_page.contextRequested.connect(lambda seconds, where: self._context_menu(seconds, where))
        self.notes_panel.pitch_page.marker_source = lambda: [(m.time, m.label) for m in self.project.markers]
        self.notes_panel.staff.beatLineMoved.connect(self._beat_line_moved)
        self.notes_panel.staff.beatLineMenu.connect(self._beat_line_menu)
        self.notes_panel.staff.partContextRequested.connect(lambda part, seconds, where: self._context_menu(seconds, where, on_score=True, part=part))
        self.notes_panel.staff.loopCleared.connect(self._score_clear_loop)
        self.notes_dock = QDockWidget("Notes", self)
        self.notes_dock.setObjectName("notes")
        self.notes_dock.setWidget(self.notes_panel)
        # The score can be dragged down to nothing too: its edge stays, to drag it back up (owner, 15 Nov).
        self.notes_panel.setMinimumHeight(1)
        self.notes_dock.visibilityChanged.connect(self._update_notes_button)
        self.notes_dock.visibilityChanged.connect(lambda _shown: self._update_finder_bar())
        self.drums_panel = DrumsPanel()
        self.drums_panel.filesDropped.connect(lambda paths: self.app.open_paths(paths, None))
        self.drums_panel.hideRequested.connect(lambda: self.drums_dock.hide())
        self.drums_panel.busyChanged.connect(self._set_busy)
        self.mixer_panel = MixerPanel()
        self.mixer_panel.gainsChanged.connect(self.engine.set_stem_gains)
        self.mixer_panel.partsChanged.connect(self._parts_changed)
        self.mixer_panel.heardChanged.connect(self._heard_changed)
        self.mixer_panel.metronomeToggled.connect(self._play_beat_toggled)
        self.mixer_panel.renamedTo.connect(lambda part, text: QTimer.singleShot(0, lambda: self._part_renamed(part, text)))
        self.mixer_panel.backToMixRequested.connect(self._back_to_mix)
        self.mixer_panel.scoreToggled.connect(self._score_notes)
        self.mixer_panel.splitRequested.connect(self._separate_stems)
        self._scoreRendered.connect(self._score_ready)
        self._score_sound = None  # the score played back, once rendered
        self._score_number = 0
        self._score_rendering = False
        self._score_signature = None
        self._score_watch = QTimer(self)
        self._score_watch.setInterval(1000)
        self._score_watch.timeout.connect(self._score_changed)
        self.mixer_panel.instrumentsRequested.connect(self._change_instruments)
        self.mixer_panel.resetNamesRequested.connect(self._reset_part_names)
        self.mixer_panel.singleNoteRequested.connect(lambda part, on: self._single_note(part, on, whole=True))
        self.mixer_dock = QDockWidget("Mixer", self)
        self.mixer_dock.setObjectName("mixer")
        self.mixer_dock.setWidget(self.mixer_panel)
        self.drums_dock = QDockWidget("Drums", self)
        self.drums_dock.setObjectName("drums")
        self.drums_dock.setWidget(self.drums_panel)
        # The edge above these panels gets the same grip as the video's, so both look draggable alike.
        self.setStyleSheet(grip_separator_style())
        for dock in (self.notes_dock, self.drums_dock, self.mixer_dock):
            dock.setAllowedAreas(Qt.DockWidgetArea.BottomDockWidgetArea)
            # Locked in place: no popping out, and the panels' own Hide buttons are the way to close them.
            dock.setFeatures(QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
            dock.setTitleBarWidget(QWidget())
            self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
            dock.hide()
        self.mixer_dock.visibilityChanged.connect(lambda on: self.notes_panel.mixer_open(on))
        # The drum grid and the drum staff take turns: opening the grid takes the drums off the score.
        self.drums_dock.visibilityChanged.connect(lambda _on: self._showing_stems and QTimer.singleShot(0, self._parts_changed))
        # Once the drums are found and their panel is hidden, a Drums button on the score brings it back (owner, 14 Nov).
        self.drums_dock.visibilityChanged.connect(lambda _on: QTimer.singleShot(0, self._update_drums_back))
        self.app.analysis.notesUpdated.connect(self._notes_updated)
        self.app.analysis.notesUpdated.connect(self._score_progress)
        self.app.analysis.notesUpdated.connect(self._part_notes_updated)
        self.wave.set_message("Open a song or video (Ctrl+O), or drag files here")

    def _build_menu(self):
        bar = self.menuBar()
        bar.setCornerWidget(self.tools_widget, Qt.Corner.TopRightCorner)
        file_menu = bar.addMenu("&File")
        file_menu.addAction(self._action("&Open…", self._open_dialog, QKeySequence.StandardKey.Open))
        self.recent_menu = file_menu.addMenu("Open &Recent")
        self.recent_menu.aboutToShow.connect(self._refresh_recent_menu)
        self.favorites_menu = file_menu.addMenu("F&avorites")
        self.favorites_menu.aboutToShow.connect(self._refresh_favorites_menu)
        file_menu.addSeparator()
        file_menu.addAction(self._action("&New Window", self.app.new_window, QKeySequence.StandardKey.New))
        file_menu.addAction(self._action("&Close Window", self.close, QKeySequence("Ctrl+W")))
        file_menu.addSeparator()
        file_menu.addAction(self._action("&Save", self._save, QKeySequence.StandardKey.Save))
        export_menu = file_menu.addMenu("&Export")
        export_menu.addAction(self._action("Whole track…", lambda: self._export("whole", False)))
        export_menu.addSeparator()
        export_menu.addAction(self._action("Selection…", lambda: self._export("selection", False)))
        export_menu.addAction(self._action("Selection, looped…", lambda: self._export("selection", True)))
        export_menu.addSeparator()
        export_menu.addAction(self._action("Trimmed part…", lambda: self._export("trim", False)))
        export_menu.addAction(self._action("Trimmed part, looped…", lambda: self._export("trim", True)))
        file_menu.addSeparator()
        file_menu.addAction(self._action("Se&ttings…", self._open_settings))
        file_menu.addSeparator()
        file_menu.addAction(self._action("E&xit", self.app.quit, QKeySequence("Ctrl+Q")))

        edit_menu = bar.addMenu("&Edit")
        edit_menu.addAction(self._action("&Trim / Done / Untrim", self._trim_button, QKeySequence("Ctrl+T")))
        edit_menu.addAction(self._action("Add &Section Marker\tS", self._add_section_marker))
        edit_menu.addAction(self._action("&Clear Loop", self._clear_loop))
        edit_menu.addAction(self._action("Add &Beat Mark\tB", self._add_tap_mark))
        edit_menu.addAction(self._action("Clear Beat &Marks", self._clear_tap_marks))
        edit_menu.addSeparator()
        edit_menu.addAction(self._action("Step &Back One Frame", lambda: self._step_frame(-1), QKeySequence(Qt.Key.Key_Left)))
        edit_menu.addAction(self._action("Step &Forward One Frame", lambda: self._step_frame(1), QKeySequence(Qt.Key.Key_Right)))

        view_menu = bar.addMenu("&View")
        view_menu.addAction(self._action("&Full Screen", self._toggle_fullscreen, QKeySequence("F11")))
        view_menu.addAction(self._action("&Pop Out Video", self._toggle_video_window))
        self.side_action = self._action("&Side by Side (video on the right)", self._toggle_side_by_side)
        self.side_action.setCheckable(True)
        view_menu.addAction(self.side_action)
        view_menu.addAction(self._action("&Storage…", self._show_storage))
        view_menu.addSeparator()
        view_menu.addAction(self._action("Zoom &In", lambda: self._adjust_zoom(1.25), QKeySequence("Ctrl+=")))
        view_menu.addAction(self._action("Zoom &Out", lambda: self._adjust_zoom(1 / 1.25), QKeySequence("Ctrl+-")))
        view_menu.addAction(self._action("&Fit Waveform", self._fit_zoom, QKeySequence("Ctrl+0")))

        analyze_menu = bar.addMenu("&Analyze and Split")
        # Everything in one window (owner, 23 Dec 2026): each item opens it at its section. The Splits menu's items are
        # here too since 26 Dec 2026 (owner: "combine the splits menu and the analysis menu").
        analyze_menu.addAction(self._action("&Analyze Window (everything in one place)…", self._analyze_button))
        analyze_menu.addSeparator()
        for title, focus in (("&Beat…", "beat"), ("&Notes and Note Finders…", "notes"), ("&Split the Instruments…", "split"),
                             ("&Drums…", "drums"), ("Special &Modes…", "modes"), ("&Helper…", "helper")):
            analyze_menu.addAction(self._action(title, lambda f=focus: self._analyze_button(f)))

        analyze_menu.addSeparator()
        analyze_menu.addAction(self._action("Split with the &Helper…", self._open_split_window))
        analyze_menu.addAction(self._action("Split &Again at Best Quality…", self._split_again_best))
        if SIX_PART_SPLIT:
            analyze_menu.addAction(self._action("Split with a &Guitar or Piano Part…", lambda: self._separate_stems(six=True)))
        analyze_menu.addAction(self._action("Split &Percussive Sounds (dance, hand drums)…", lambda: self._separate_stems(percussive=True)))
        analyze_menu.addAction(self._action("Take Out the &Lead Instruments (backing track)…", self._take_out_leads))
        analyze_menu.addAction(self._action("&Keep the Original in the Selection (leads in)", self._keep_original_selection))
        analyze_menu.addAction(self._action("Take Out &Every Kept Stretch", self._clear_kept))
        analyze_menu.addAction(self._action("Show &Mixer", self._show_mixer))
        analyze_menu.addAction(self._action("&Export Stems…", self._export_stems))

        tools_menu = bar.addMenu("&Tools")
        tools_menu.addAction(self._action("Show or Hide &Notes", self._detect_notes))
        tools_menu.addAction(self._action("Show or Hide &Drums", self._drums_button))
        tools_menu.addAction(self._action("&Split Instruments…", self._separate_stems))
        tools_menu.addAction(self._action("&Beat…", self._beat_button))
        tools_menu.addAction(self._action("&Tap Tempo…", self._tap_tempo))
        # Owner, 24 Nov 2026: only once a track is open, as something added afterwards (also in Analyze).
        self.ireal_action = self._action("Add an iReal Pro &Chart…", lambda: self._load_ireal())
        tools_menu.addAction(self.ireal_action)
        tools_menu.addAction(self._action("Load or Update an iReal Pro &Library…", self._load_ireal_library))
        tools_menu.aboutToShow.connect(lambda: self.ireal_action.setEnabled(bool(self._audio_ready)))
        tools_menu.addAction(self._action("&Drums", self._drums_button))
        tools_menu.addAction(self._action("&YouTube…", lambda: self.app.open_youtube(self)))
        tools_menu.addAction(self._action("Foot &Pedals…", self._show_pedals))
        tools_menu.addAction(self._action("&Convert Video for Playback…", self._convert_current_video))

        # Django (owner, 23 Dec 2026): the splits made for Django Reinhardt's records.
        django_menu = bar.addMenu("&Django")
        from src.ui.django_window import WANTS as DJANGO_WANTS
        for want, (title, _heard, _solos) in DJANGO_WANTS.items():
            django_menu.addAction(self._action(title + "…", lambda w_=want: self._django(w_)))

        help_menu = bar.addMenu("&Help")
        # Learning mode: hover over anything to see what it does (owner, 16 Nov). One switch for all windows, kept.
        from src.ui import learning
        self.learning_action = QAction("&Learning Mode (hover over anything to see what it does)", self)
        self.learning_action.setCheckable(True)
        self.learning_action.setChecked(learning.is_on())
        self.learning_action.toggled.connect(self._set_learning)
        learning.learning().changed.connect(self._learning_changed)
        help_menu.addAction(self.learning_action)
        help_menu.addSeparator()
        help_menu.addAction(self._action("&Keyboard Shortcuts", self._show_shortcuts))
        help_menu.addAction(self._action("&Support SlowDreamer", lambda: self._show_tip_card(asked=True)))
        help_menu.addAction(self._action("&About SlowDreamer", self._show_about))

        space = QShortcut(QKeySequence("Space"), self, activated=self._space)
        space.activatedAmbiguously.connect(self._space)  # one press, one start or pause, whatever else listens
        QShortcut(QKeySequence("S"), self, activated=self._add_section_marker)
        QShortcut(QKeySequence("B"), self, activated=self._add_tap_mark)
        QShortcut(QKeySequence("Escape"), self, activated=self._escape)
        QShortcut(QKeySequence("Ctrl+Z"), self, activated=self._undo)
        QShortcut(QKeySequence("Ctrl+Y"), self, activated=lambda: self.video.view.redo_zoom())

    def _set_learning(self, on):
        from src.ui import learning
        learning.learning().set_on(on)
        self.settings.setValue("learning_mode", bool(on))

    def _learning_changed(self, on):
        if self.learning_action.isChecked() != on:
            self.learning_action.setChecked(on)

    def _action(self, text, fn, shortcut=None):
        action = QAction(text, self)
        action.triggered.connect(lambda _checked=False: fn())
        if shortcut:
            action.setShortcut(shortcut)
        return action

    # ----- recent / favorites / projects menus -------------------------------
    def _refresh_recent_menu(self):
        self.recent_menu.clear()
        paths = [path for path in self.settings.value("recent_files", [], type=list) if os.path.isfile(path)]
        if not paths:
            self.recent_menu.addAction("No recent files").setEnabled(False)
        for path in paths[:24]:
            action = self.recent_menu.addAction(Path(path).name)
            action.setToolTip(path)
            action.triggered.connect(lambda _c=False, item=path: self.app.open_paths([item], self))

    def _refresh_favorites_menu(self):
        self.favorites_menu.clear()
        add_action = self.favorites_menu.addAction("Add Current Song to Favorites")
        add_action.setEnabled(bool(self.project.media_path and os.path.isfile(self.project.media_path)))
        add_action.triggered.connect(self._add_favorite)
        self.favorites_menu.addSeparator()
        paths = [path for path in self.settings.value("favorite_files", [], type=list) if os.path.isfile(path)]
        if not paths:
            self.favorites_menu.addAction("No saved favorites").setEnabled(False)
            return
        remove_menu = self.favorites_menu.addMenu("Remove Favorite")
        for path in paths:
            action = self.favorites_menu.addAction(Path(path).name)
            action.setToolTip(path)
            action.triggered.connect(lambda _c=False, item=path: self.app.open_paths([item], self))
            remove_menu.addAction(Path(path).name).triggered.connect(lambda _c=False, item=path: self._remove_favorite(item))

    def _add_favorite(self):
        path = self.project.media_path
        favorites = self.settings.value("favorite_files", [], type=list)
        if path and path not in favorites:
            favorites.insert(0, path)
            self.settings.setValue("favorite_files", favorites)
            self._status(f"Added {Path(path).name} to Favorites")

    def _remove_favorite(self, path):
        favorites = self.settings.value("favorite_files", [], type=list)
        self.settings.setValue("favorite_files", [item for item in favorites if item != path])
        self._status(f"Removed {Path(path).name} from Favorites")

    # ----- opening media ----------------------------------------------------
    def _open_dialog(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Open", self.app.default_open_dir(), MEDIA_FILTER)
        if paths:
            self.app.open_paths(paths, self)

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() and (is_media(url.toLocalFile()) or os.path.isdir(url.toLocalFile()))
               for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.app.open_paths(paths, self)

    def _new_track(self, path):
        saved = self.store.load_media_settings(path)
        track = saved or Project(name=Path(path).stem, media_path=path, media_type=media_type(path))
        track.media_path, track.media_type = path, media_type(path)
        if not track.name or track.name == "Untitled":
            track.name = Path(path).stem
        return track

    def open_media(self, path):
        """Load one file into this (empty) window, restoring its saved settings."""
        self.tracks = [self._new_track(path)]
        self.active = -1
        self._refresh_tabs()
        self._activate_track(0)

    def add_tracks(self, paths):
        """Add files to this project as tabs and switch to the first new one (or, while the current track is being
        worked on and the player wants it kept, open that one in a new window and stay here)."""
        choice = self.keep_working_choice(f"Open “{Path(paths[0]).stem}”") if paths else "close"
        if choice is None:
            return
        first_new = len(self.tracks)
        self.tracks.extend(self._new_track(path) for path in paths)
        self._refresh_tabs()
        if choice == "new":
            self.app.new_window().open_media(paths[0])
        else:
            self._activate_track(first_new)
        self._persist()

    def load_project(self, name, tracks, active):
        self.project_name = name
        self.tracks = tracks
        self.active = -1
        self._refresh_tabs()
        if tracks:
            self._activate_track(active)
        else:
            self._update_title()
            self.wave.set_message(f"Project “{name}” is empty: open or drag songs here to add them")

    def become_project(self, name):
        self.project_name = name
        self._refresh_tabs()
        self._update_title()
        self._persist()

    def leave_project(self):
        """The project was deleted: keep the current song as a plain window."""
        self.project_name = None
        self.tracks = [self.project] if self.tracks else []
        self.active = 0 if self.tracks else -1
        self._refresh_tabs()
        self._update_title()

    def mouseDoubleClickEvent(self, event):
        """Double-click on the divider above the score: the score goes off the screen, or comes back (owner, 25 Nov:
        "When the score is open, double click on the handle should minimize the score or waveform off the screen")."""
        dock = self.notes_dock
        if event.button() == Qt.MouseButton.LeftButton and dock.isVisible() and not dock.isFloating():
            y = event.position().y()
            top = dock.geometry().top()
            central = self.centralWidget().geometry()
            if central.bottom() - 2 <= y <= top + 2 and central.left() <= event.position().x() <= central.right():
                if dock.height() > 4:
                    self._score_was = dock.height()
                    self.resizeDocks([dock], [1], Qt.Orientation.Vertical)
                else:
                    back = getattr(self, "_score_was", 0) or self.height() // 3
                    self.resizeDocks([dock], [back], Qt.Orientation.Vertical)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_note", None) is not None and self._note.isVisible():
            self._place_note()
        QTimer.singleShot(0, self._layout_tools)
        if getattr(self, "_tip_card", None) is not None:
            self._tip_card.place()
        if getattr(self, "_trainer_top", None) is not None:
            self._fit_trainer()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._layout_tools)

    def _layout_tools(self):
        """Fit the top row: buttons that don't fit move into the More menu."""
        bar = self.menuBar()
        used = sum(bar.fontMetrics().horizontalAdvance(a.text().replace("&", "")) + 44 for a in bar.actions()) + 24
        for widget in (self.project_label, self.project_combo, self.track_separator, self.track_combo):
            if not widget.isHidden():
                used += (widget.width() if isinstance(widget, QComboBox) else widget.sizeHint().width()) + 4
        room = self.width() - used - sum(button.sizeHint().width() + 4 for button in (self.btn_side, self.btn_fullscreen))
        needed = sum(button.sizeHint().width() + 4 for button in self.tool_buttons)
        menu = self.btn_more.menu()
        moved = []
        if needed <= room:
            for button in self.tool_buttons:
                button.show()
            self.btn_more.hide()
        else:
            room -= self.btn_more.sizeHint().width() + 8
            for button in self.tool_buttons:
                width = button.sizeHint().width() + 4
                if width <= room:
                    button.show()
                    room -= width
                else:
                    room = -1
                    button.hide()
                    moved.append(button)
            self.btn_more.show()
        # The More menu is rebuilt only when what's in it changes, and never while it's open: this runs on every
        # progress update and resize, and clearing it then deleted the item being clicked (t150, 24 Nov 2026).
        wanted = [(button.text(), button) for button in moved]
        if wanted != getattr(self, "_more_items", None):
            if menu.isVisible():
                QTimer.singleShot(500, self._layout_tools)
            else:
                self._more_items = wanted
                menu.clear()
                # Clicked a moment later: a button opening a box (Analyze) would otherwise run inside the menu item,
                # and a rebuild meanwhile deleted the item still being handled (t150, 28 Nov 2026).
                for text, button in wanted:
                    menu.addAction(text, lambda *_, b=button: QTimer.singleShot(0, b.click))
        # Size the row to what is really showing, so the menus keep their room.
        layout = self.tools_widget.layout()
        layout.invalidate()
        layout.activate()
        self.tools_widget.setFixedSize(layout.sizeHint())
        bar.updateGeometry()
        bar.adjustSize()

    def _refresh_project_combo(self):
        combo = self.project_combo
        combo.blockSignals(True)
        combo.clear()
        names = self.store.list_names()
        if not self.project_name:
            combo.addItem("None", "none:")
        for name in names:
            combo.addItem(name, f"open:{name}")
        combo.insertSeparator(combo.count())
        combo.addItem("New Project…", "new:")
        if self.project_name:
            combo.addItem("Add Files to This Project…", "add:")
            combo.addItem("Organize This Project…", "organize:")
        if names:
            combo.addItem("Delete a Project…", "delete:")
        current = combo.findData(f"open:{self.project_name}") if self.project_name else 0
        combo.setCurrentIndex(max(0, current))
        combo.blockSignals(False)

    def _project_chosen(self, index):
        choice = self.project_combo.itemData(index)
        if not isinstance(choice, str) or ":" not in choice:
            return  # the separator line
        action, name = choice.split(":", 1)
        # The box goes back to showing the project; the choice is an action.
        self._refresh_project_combo()
        if action == "open" and name != self.project_name:
            self.app.switch_project(self, name)
        elif action == "new":
            self.app.new_project(self)
        elif action == "add":
            self._open_dialog()
        elif action == "organize":
            self._organize_project()
        elif action == "delete":
            self.app.delete_project(self)
        self._refresh_project_combo()

    def _refresh_tabs(self):
        self._refresh_project_combo()
        self.track_combo.blockSignals(True)
        self.track_combo.clear()
        for track in self.tracks:
            self.track_combo.addItem(track.name)
        self.track_combo.setCurrentIndex(max(0, self.active))
        self.track_combo.blockSignals(False)
        show_tracks = bool(self.project_name and self.tracks)
        self.track_combo.setVisible(show_tracks)
        self.track_separator.setVisible(show_tracks)
        self._layout_tools()

    def _organize_project(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(f"Organize {self.project_name}")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Drag tracks into the order you want."))
        items = QListWidget()
        items.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        for index, track in enumerate(self.tracks):
            item = QListWidgetItem(track.name)
            item.setData(Qt.ItemDataRole.UserRole, index)
            items.addItem(item)
        layout.addWidget(items, 1)
        row = QHBoxLayout()
        remove = QPushButton("Remove from project")
        remove.clicked.connect(lambda: items.takeItem(items.currentRow()) if items.currentRow() >= 0 else None)
        done = QPushButton("Done")
        done.clicked.connect(dialog.accept)
        row.addWidget(remove)
        row.addStretch()
        row.addWidget(done)
        layout.addLayout(row)
        dialog.resize(420, 480)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if self._audio_ready:
            self._capture_settings()
        current = self.project
        order = [items.item(i).data(Qt.ItemDataRole.UserRole) for i in range(items.count())]
        self.tracks = [self.tracks[i] for i in order]
        if not self.tracks:
            self.active = -1
            self._unload_media()
            self._refresh_tabs()
            self._update_title()
            self.wave.set_message(f"Project “{self.project_name}” is empty: open or drag songs here to add them")
        elif current in self.tracks:
            self.active = self.tracks.index(current)
            self._refresh_tabs()
        else:
            self.active = -1
            self._audio_ready = False
            self._refresh_tabs()
            self._activate_track(0)
        self._persist()

    def _tab_changed(self, index):
        if 0 <= index < len(self.tracks) and index != self.active:
            choice = self.keep_working_choice(f"Open “{self.tracks[index].name}”")
            if choice != "close":
                self.track_combo.blockSignals(True)
                self.track_combo.setCurrentIndex(max(0, self.active))  # this window stays on the track being worked on
                self.track_combo.blockSignals(False)
                if choice == "new":
                    self.app.new_window().open_media(self.tracks[index].media_path)
                return
            self._activate_track(index)

    @property
    def is_working(self):
        """Is something still being worked out for the track showing (notes, split, beat, drums, score…)?"""
        return bool(self.tracks) and any(key != "load" for key in self._activities)

    def keep_working_choice(self, what):
        """Opening something else here would close the track and stop its work, so while it's being worked on, ask:
        the default keeps it working and opens the new one in a new window (owner, 15 Nov: a project opened over
        Boplicity stopped its analysis). Returns "new", "close" (go ahead here) or None (cancelled)."""
        if not self.is_working:
            return "close"
        doing = "; ".join(text for key, text in self._activities.items() if key != "load")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Still working")
        box.setText(f"“{self.project.name}” is still being worked on ({doing}).\n\n"
                    f"{what} in a new window, so this one carries on? Or close this track here, which stops its work?")
        new = box.addButton("Open in a new window", QMessageBox.ButtonRole.AcceptRole)
        close = box.addButton("Close current track", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(new)
        box.exec()
        clicked = box.clickedButton()
        return "new" if clicked is new else "close" if clicked is close else None

    def _unload_media(self):
        self._load_token += 1
        self._heard_beats = None
        self._counted_with_notes = None
        self.engine.stop()
        self._audio_ready = False
        self.video.unload()
        self.video.hide()
        self.wave.clear()
        self.notes_panel.set_events([], 1.0)
        self._forget_notes()

    # ----- full score -----------------------------------------------------------
    SCORE_PARTS = (("vocals", "Vocals", "treble"), ("guitar", "Guitar", "treble"), ("piano", "Piano", "grand"),
                   ("other", "Guitar, keys and others", "grand"), ("bass", "Bass", "bass"))

    def _full_score(self):
        if not self._audio_ready or self.engine.original is None:
            QMessageBox.information(self, "Full score", "Open a song or video first.")
            return
        if not self.project.beats:
            QMessageBox.information(self, "Full score", "Find the beat first (the Beat button): a score needs bars.")
            return
        if self._tool_blocked("notes", "The note finder"):
            return
        if self._score_job is not None:
            self._announce("The full score is already being prepared. Progress shows at the bottom right.")
            return
        if self._refuse_when_overloaded():
            return
        self._score_job = {"token": self._load_token, "keys": {}, "hits": None}
        self._activity("score", "Full score: splitting first…")
        self._with_stems(self._score_from_stems)

    def _score_from_stems(self, stems):
        job = self._score_job
        if job is None or job["token"] != self._load_token:
            self._score_cancelled()
            return
        loudest = max((stem[3] for stem in stems), default=0.0)
        heard = set(self.mixer_panel.heard()) if self._showing_stems else None
        for part, _name, _kind in self.SCORE_PARTS:
            if heard is not None and part not in heard:
                continue  # turned off in the mixer
            path = self._part(stems, part)
            loudness = next((stem[3] for stem in stems if stem[0] == part), 0.0)
            # An instrumental's "vocals" part is close to silence: it gets no staff.
            if path and loudness >= self.FOLD_SHARE * loudest and part not in self._folded_parts(stems):  # folded into another
                job["keys"][part] = self.app.analysis.register_track(self.project.media_path, path, self.engine.duration_seconds, part,
                                                                     slow=self._listening_speed(part))
        self._score_drums(stems, job)
        self._score_progress(None)

    def _score_drums(self, stems, job):
        key = self.app.cache.key(self.project.media_path, "drums3")
        cached = self.app.cache.lookup(key)
        if cached is not None:
            try:
                job["hits"] = [tuple(hit) for hit in json.loads(Path(cached).read_text(encoding="utf-8"))]
                return
            except (OSError, ValueError):
                pass
        drum_part = self._part(stems, "drums")
        if drum_part is None:
            job["hits"] = []
            return

        def done(success, hits):
            if self._score_job is not job:
                return
            job["hits"] = [tuple(hit) for hit in hits] if success else []
            if not success:
                log.warning("Drums for the full score failed: %s", hits)
            self._score_progress(None)
        self.app.analysis.request("drums", (drum_part,), done)

    def _score_progress(self, _key):
        job = self._score_job
        if job is None or not job["keys"] and job["hits"] is None:
            return
        tracks = [self.app.analysis.tracks.get(key) for key in job["keys"].values()]
        if job["token"] != self._load_token or any(track is None for track in tracks):
            self._score_cancelled()  # another song was opened in this window
            return
        progress = sum(track.progress for track in tracks) / len(tracks) if tracks else 1.0
        if progress < 1.0 or job["hits"] is None:
            self._activity("score", f"Full score: finding each part's notes {progress * 100:.0f}%")
            return
        self._score_cancelled()
        self._open_full_score(job, tracks)

    def _score_cancelled(self):
        self._score_job = None
        self._activity("score")

    def _open_full_score(self, job, tracks):
        from src.ui.full_score import ScoreBook, ScoreWindow
        self._set_busy(True)
        try:
            track = self.project
            parts, every = [], []
            events_of = dict(zip(job["keys"], tracks))
            for part, name, kind in self.SCORE_PARTS:
                if part in events_of:
                    # The same filters as the score: every note unless one is on.
                    notes = [(n[0], n[1], max(0, min(127, n[2] + self.notes_panel.transpose)), n[3], n[4], 0.0)
                             for n in self.notes_panel.filter_part(events_of[part].events, part)]
                    if self.notes_panel.single_for(part):  # Single note: one per written spot, as on its staff
                        notes = self.notes_panel.staff.written_notes(notes, self.notes_panel.single_for(part))
                    if notes:
                        if self._showing_stems:
                            kind = self.mixer_panel.clefs().get(part, kind)
                        label = self.mixer_panel.labels().get(part) if self._showing_stems else None
                        label = label or (self.project.part_names or {}).get(part)
                        entry = {"name": label or ("Others" if part == "other" and "guitar" in events_of else name), "kind": kind, "notes": notes,
                                 "spans": [(s["start"], s["end"], s["mode"]) for s in sorted(track.quantize_spans or [], key=lambda s: bool(s.get("whole")))
                                           if s.get("part") in (part, None)]}
                        if self._showing_stems:
                            entry["octave"] = self.mixer_panel.octaves().get(part, 0)
                        parts.append(entry)
                        every += notes
            if job["hits"]:
                parts.append({"name": "Drums", "kind": "drums", "hits": job["hits"]})
            if not parts:
                QMessageBox.information(self, "Full score", "No notes were found in the split parts.")
                return
            panel = self.notes_panel
            bars = bar_indexes(track.beats, track.per_bar, track.downbeat, track.sections)
            key = panel.chosen_key()
            chosen = panel.subdivision.currentData()
            from src.features.chords import find_chords
            chords = find_chords(sorted(every), track.beats, bars, key) if panel.staff.show_chords else None
            book = ScoreBook(parts, track.beats, bars, track.bpm, key, track.per_bar, track.name, chosen, panel.even.isChecked(),
                             panel.swing.isChecked(), chords, track.loop_start, track.loop_end, 0, track.compound, panel.staff.use_ottava,
                             key_changes=panel.staff.key_changes, meter_changes=panel.staff.meter_changes, bar_lines=track.bar_lines,
                             fermatas=track.fermatas)
            self._score_window = ScoreWindow(book, None, self._set_busy)
            self._score_window.show()
        finally:
            for key in job["keys"].values():
                if key != self._notes_key:
                    self.app.analysis.forget(key)  # the notes are in the score now
            self._set_busy(False)

    def _set_busy(self, busy):
        """Pause the sound and show a spinning cursor while something slow runs, then carry on."""
        if busy:
            self._resume_after_busy = self.engine.playing
            if self.engine.playing:
                self.engine.pause()
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            QApplication.processEvents()
        else:
            QApplication.restoreOverrideCursor()
            if self._resume_after_busy:
                self.engine.play()

    def _forget_notes(self):
        self._cancel_pending_finder(keep_choice=True)
        self._activity("notes")
        self.notes_panel.set_waiting(None)
        if self._notes_key:
            self.app.analysis.forget(self._notes_key)
            self._notes_key = None

    def _offer_to_find(self, index, token):
        """Tracks whose files have moved: offer to reconnect them by choosing the folder they are in now."""
        if token != self._load_token or not 0 <= index < len(self.tracks):
            return
        while True:
            missing = [track for track in self.tracks if not os.path.isfile(track.media_path)]
            if not missing:
                break
            what = f"{len(missing)} tracks have" if len(missing) > 1 else f"{Path(missing[0].media_path).name} has"
            answer = QMessageBox.question(self, "Tracks have moved", f"{what} moved or been renamed.\n\nDo you want to reconnect them? "
                                          "Choose the folder they are in now, and SlowDreamer will find them inside it.")
            if answer != QMessageBox.StandardButton.Yes:
                return
            folder = QFileDialog.getExistingDirectory(self, "Choose the folder the tracks are in now", self.app.default_open_dir())
            if not folder:
                return
            found = {}
            for place, _folders, names in os.walk(folder):
                for name in names:
                    found.setdefault(name.lower(), os.path.join(place, name))
            joined = 0
            for track in missing:
                match = found.get(Path(track.media_path).name.lower())
                if match:
                    track.media_path = match
                    joined += 1
            self._status(f"Reconnected {joined} of {len(missing)}.")
            if not joined:
                QMessageBox.information(self, "Tracks have moved", "None of them are in that folder.")
        self._schedule_persist()
        self._activate_track(index)

    def _activate_track(self, index):
        self._close_beside()
        trainer = self._trainer_open()
        if trainer is not None:
            trainer.close()  # its speeds and loop were for the track it was opened on
        self._beat_loop = self._half_speed_from = self._beat_pick = None  # the track's own saved speed is kept
        self._started = False
        self._analysis_started = False
        self._waiting_for_section = False
        if hasattr(self, "btn_commit_section"):
            self.btn_commit_section.hide()
        self._beat_clicks = None  # clicks waiting for beats belonged to the track before
        if getattr(self, "_click_panel", None) is None and hasattr(self, "wave"):
            self.wave.stop_downbeat_pick()
        self._steps_tried = set()
        self._score_when_ready = False
        self._selection_goal = None
        if self._audio_ready:
            self._persist()
        self.active = index
        track = self.project
        self._load_token += 1
        self._heard_beats = None
        self._counted_with_notes = None
        token = self._load_token
        self.engine.stop()
        self._audio_ready = False
        self._released = False
        self._video_failed = False
        self._video_still = False
        self._retried_video = False
        self._forget_notes()
        self.notes_panel.set_events([], 0.0)
        self.notes_panel.apply_track_state(self.project.score_settings)  # this track's own settings, or the defaults
        self.notes_panel.part_keys = {p: v[1] for p, v in (self.project.part_keys or {}).items() if v and v[1]}
        self.notes_panel.part_instruments = {p: v[0] for p, v in (self.project.part_keys or {}).items() if v}
        self._clear_parts()
        self._refresh_parts()
        self.drums_panel.set_hits([])
        self._current_tune = None
        self.mixer_dock.hide()
        self.wave.set_trim_mode(False)
        self.track_combo.blockSignals(True)
        self.track_combo.setCurrentIndex(index)
        self.track_combo.blockSignals(False)
        self._update_title()
        self._update_trim_button()
        self.wave.clear()
        if not os.path.isfile(track.media_path):
            self.wave.set_message(f"Can't find {track.media_path}")
            self.video.unload()
            self.video.hide()
            QTimer.singleShot(0, lambda: self._offer_to_find(index, token))
            return
        self.app.remember_recent(track.media_path)
        self.wave.set_message(f"Loading {Path(track.media_path).name}…")
        self._video_crop_zoomed = False
        if track.media_type == "video":
            # Show the spinner straight away; the audio is read in the background.
            self.video.show()
            if self._video_window is None:
                total = max(400, sum(self.splitter.sizes()))
                self.splitter.setSizes([int(total * 0.62), int(total * 0.38)])
            self.video.load(str(self.app.cache.playable_video(track.media_path) or track.media_path))
        else:
            self.video.unload()
            self.video.hide()
            self.splitter.setSizes([0, max(400, sum(self.splitter.sizes()))])
        path = track.media_path
        name = Path(path).name

        def probe():
            kind = probe_media(path)
            copy = None
            if kind == "video+extras" and not self.app.cache.playable_video(path):
                # Extra picture streams confuse the player: make a plain copy, no re-encoding.
                copy = self.app.cache.video_copy(path)
            return kind, extract_cover(path) if kind == "cover" else None, copy
        self._activity("load", "Opening…")  # replaced by the loading percentage, removed once it's open
        run_in_background(self.relay, probe, lambda result: self._media_probed(token, result))

        def show_progress(fraction):
            if token == self._load_token and fraction is not None:
                self.wave.set_message(f"Loading {name}… {fraction * 100:.0f}%")
                self._activity("load", f"Loading {fraction * 100:.0f}%")

        def work():
            last = [0.0]

            def progress(fraction):
                now = time.monotonic()
                if now - last[0] > 0.25:
                    last[0] = now
                    self.relay.finished.emit(show_progress, fraction)
            samples = self.app.cache.load_audio(path, progress)
            return samples, self.app.cache.load_peaks(path, samples)
        run_in_background(self.relay, work, lambda result: self._audio_loaded(token, result))

    def _audio_loaded(self, token, result):
        if token == self._load_token:
            self._activity("load")
        if token != self._load_token:
            return
        if isinstance(result, Exception):
            self.wave.set_message("Could not read the audio from this file")
            QMessageBox.critical(self, "Load error", str(result) or "Could not read the media file.")
            return
        samples, peaks = result
        self.engine.load_samples(samples)
        self.wave.set_kept([])
        self.wave.set_audio(samples, self.engine.duration_seconds, peaks)
        self._audio_ready = True
        self._score_signature, self._score_sound = None, None  # a new track: its own score sound
        self.notes_panel.pitch_page.clear()
        if self.notes_panel._view_index == 2:
            self.notes_panel.pitch_page.request()
            if (self.project.score_settings or {}).get("view") == 2:
                QTimer.singleShot(0, lambda: self._show_score(force=True))  # closed in Microtonal mode: opens in it
        if self.notes_panel.hip_hop_on():
            QTimer.singleShot(0, self._hip_hop)
        self._update_notes_button()  # the score's bar, if the score is hidden
        self._apply_track_settings(self.project)
        if self.notes_panel.smart.isChecked():
            QTimer.singleShot(0, lambda: self._smart_filter(True))
        self._persist()
        if self.project.beats and self.project.beat_version < 2 and self.project.analysis_mode != "none":
            # Beats from before the trained beat finder drifted: find them again once (taps and beat 1s go too).
            self.project.beat_anchors, self.project.beat_fixed, self.project.beat_replaced, self.project.downbeat_marks, self.project.bar_restarts = [], [], [], [], []
            self._find_beat("Finding the beat again with the new beat finder…")
        if NO_QUESTIONS or self.project.analysis_mode == "whole":
            self._begin_whole()
        elif self.project.analysis_mode == "section_only" and self.project.section_span:
            # Only a section: that section again, nothing more until "Analyze the rest of the track".
            self._analysis_started = True
            self._selection_goal = tuple(self.project.section_span)
            self.app.analysis.limit(self.project.media_path, self._selection_goal)
            self._start_notes(self.engine.original)
            self._show_score()
        elif self._has_saved_work():
            self._analysis_started = True  # this track has been worked on: never ask again
            self._start_notes(self.engine.original)  # instant when saved; found again in the background when not
            self._show_score()
        if not NO_QUESTIONS and self.settings.value("analyze/at_opening", True, type=bool):
            # The Analyze window opens beside the track (owner, 26 Dec 2026: "show that on startup"); a track already
            # worked on gets it once a session, not each time a set list comes back to it.
            if not self._analysis_started or self.project.media_path not in self.app.analyze_shown:
                token = self._load_token
                QTimer.singleShot(0, lambda: self._ask_on_load(token))

    # ----- what to analyze ---------------------------------------------------
    def _has_saved_work(self):
        """Whether the beat, notes or a split have already been done for this track."""
        path = self.project.media_path
        return bool(self.project.bpm or (self.app.cache.lookup(self.app.cache.key(path, "notes5")) or self.app.cache.lookup(self.app.cache.key(path, "notes4"))) or self._stems_manifest())

    ANALYSIS_STEPS = (
        ("beat", "Find the beat", "Bar lines and the tempo. The notes then come in with their bar lines.", True),
        ("notes", "Find the notes", "Writes the notes on a score as the music plays, for any instrument.", True),
        ("split", "Split the instruments", "Separates vocals, drums, bass and the rest, each with its own staff and a mixer. "
                  "Takes a few minutes, after the notes.", True),
        ("drums", "Find the drums", "Writes the drums in drum notation, after the split.", False),
    )

    def _begin_whole(self, steps=None):
        self._analysis_started = True
        self.project.analysis_mode = "whole"
        if steps is not None:
            self.project.analysis_steps = list(steps)
            self._schedule_persist()
        if not self.project.analysis_steps:
            # Chosen before the opening question listed the steps: the notes and the beat together, as then.
            self._start_notes(self.engine.original)
            self._show_score()
            if not self.project.beats and self._beat_job is None:
                self._find_beat()
            return
        self._continue_analysis()

    def _continue_analysis(self):
        """The steps chosen at opening, one after another (owner, 14 Nov): the beat, then the notes (so they arrive
        with their bar lines, and are listened to at the speed the tempo calls for), then the split, then the drums.
        Each result shows as soon as it's ready. Called again whenever a step finishes."""
        track = self.project
        if not self.tracks or not self._audio_ready or self.engine.original is None:
            return
        # A section first, then the rest: once the section is under way the steps carry on as for the whole piece
        # (the drums after the split, say). Only a section stops at the section.
        if not (track.analysis_mode == "whole" or (track.analysis_mode == "section" and self._selection_goal is not None)):
            return
        if not os.path.isfile(track.media_path):
            self._status(f"Can't find {Path(track.media_path).name} any more (moved or deleted?): the analysis stops here.", 10000)
            return
        steps = [step for step, *_rest in self.ANALYSIS_STEPS if step in (track.analysis_steps or [])]
        tried = self._steps_tried
        for step in steps:
            if step == "beat":
                if self._beat_job is not None:
                    self._show_score_waiting("Finding the beat first; the notes come next, with their bar lines…")
                    return
                if (track.beats and track.beat_version >= 2) or "beat" in tried:
                    continue
                tried.add("beat")
                self._find_beat()
                if self._beat_job is not None:
                    self._show_score_waiting("Finding the beat first; the notes come next, with their bar lines…")
                    return
            elif step == "notes":
                if self.app.blocked("notes"):
                    continue
                if not self._notes_key and "notes" not in tried:
                    tried.add("notes")
                    self._start_notes(self.engine.original)
                notes = self.app.analysis.tracks.get(self._notes_key) if self._notes_key else None
                if notes is None:
                    continue
                self._show_score()
                if notes.progress < 1.0:
                    return
            elif step == "split":
                if self._stems_job is not None:
                    return
                if "split" in tried or self._stems_manifest():
                    continue
                tried.add("split")
                best = self.settings.value("analyze/best", False, type=bool)
                model = self.STEM_MODELS["six" if wants_six_parts(track.instruments) else "best" if best else "standard"]
                self._start_split(model, "play", None)
                if self._stems_job is not None:
                    return
            elif step == "drums":
                if self._drums_job is not None or self._stems_job is not None:
                    return
                if "drums" in tried:
                    continue
                tried.add("drums")
                key = self.app.cache.key(track.media_path, "drums3")
                cached = self.app.cache.lookup(key)
                if cached is not None:
                    try:
                        self.drums_panel.set_hits([tuple(hit) for hit in json.loads(Path(cached).read_text(encoding="utf-8"))])
                        self._update_drums_back()
                        continue
                    except (OSError, ValueError):
                        pass
                self._with_stems(lambda stems: self._find_drums(key, stems))
                if self._drums_job is not None or self._stems_job is not None:
                    return

    def _show_score_waiting(self, text):
        """The score opens straight away, saying what it's waiting for."""
        self._show_score()
        if not self._notes_key:
            self.notes_panel.set_events([], 0.0)
        self._status(text, 8000)

    def _ask_on_load(self, token):
        """A track has opened: the Analyze window beside it. Closing it analyzes nothing."""
        if token != self._load_token or not self._audio_ready:
            return
        self.app.analyze_shown.add(self.project.media_path)
        self._analyze_button(opening=True)

    def _open_beside(self, window, done):
        """Open a window that stays beside its song while the waveform, Play and the rest still work (owner, 26 Dec 2026:
        "when the menu is open you can't get into the waveform"). One at a time; ``done`` runs when it closes."""
        self._close_beside()
        self._beside = window

        def finished(_result):
            if self._beside is window:
                self._beside = None
            done()
            window.deleteLater()
        window.finished.connect(finished)
        window.setModal(False)
        place_beside(window, self.wave)
        window.show()

    def _close_beside(self):
        """Another track, or the song closing: the window open beside it was about this one."""
        if self._beside is not None:
            self._beside.reject()

    def _show_commit_section(self):
        """While a section is being chosen: the Commit selection button, usable once there is a selection."""
        waiting = bool(self._waiting_for_section)
        self.btn_commit_section.setVisible(waiting)
        self.btn_commit_section.setEnabled(waiting and self.project.loop_start is not None)

    def _commit_section(self):
        """Commit selection: the chosen section is analyzed (only it, or it first and then the rest)."""
        if not self._waiting_for_section:
            return
        if self.project.loop_start is None:
            self._status("Drag across the waveform to select a section first.", 5000)
            return
        self._waiting_for_section = False
        self._show_commit_section()
        chosen = tuple(self.project.analysis_steps or [])
        if chosen:
            QTimer.singleShot(0, lambda: self._process_selection(chosen, "notes"))
        else:
            QTimer.singleShot(0, lambda: self._ask_all_at_once("notes"))

    def _use_modes(self, modes):
        """The special modes ticked when the track was brought in: Hip hop, Microtonal, and Speech (Microtonal's
        notes, one a syllable)."""
        panel = self.notes_panel
        if modes.get("speech"):
            panel.pitch_page.notes_box.setChecked(True)
            panel.pitch_page.speech_box.setChecked(True)
        elif modes.get("micro"):
            panel.pitch_page.speech_box.setChecked(False)
        panel.hip_hop.setChecked(bool(modes.get("hip_hop")))  # starts the split and the syllables when ticked
        if modes.get("micro"):
            self._show_score(force=True)
            panel._show_view(2)
        elif panel._view_index == 2:
            panel._show_view(1)

    def _first_use(self, tool):
        """The first press of Notes, Beat or Split. True: carry on with the whole track. False: it's been dealt with here."""
        if self._analysis_started or NO_QUESTIONS:
            return True
        box = QMessageBox(self)
        box.setWindowTitle("What should I examine?")
        box.setText("Do you want me to examine the whole track or a selection?")
        whole = box.addButton("The whole track", QMessageBox.ButtonRole.AcceptRole)
        selection = box.addButton("A selection", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is whole:
            self._begin_whole()
            return True
        if box.clickedButton() is selection:
            self._choose_selection(tool)
        return False

    def _choose_selection(self, tool):
        track = self.project
        if track.loop_start is None:
            QMessageBox.information(self, "Selection", "Make a selection and press again.")
            return
        here = f"{format_time(track.loop_start)} to {format_time(track.loop_end)}"
        if QMessageBox.question(self, "Selection", f"Is it what's selected now ({here})?") != QMessageBox.StandardButton.Yes:
            QMessageBox.information(self, "Selection", "Make a selection and press again.")
            return
        self._ask_all_at_once(tool)

    def _ask_all_at_once(self, tool):
        everything = QMessageBox.question(self, "Selection", "Do you want me to find the notes, find the beat and split instruments all at once?")
        self._process_selection(("notes", "beat", "split") if everything == QMessageBox.StandardButton.Yes else (tool,), tool)

    def _process_selection(self, tools, pressed):
        """The selection first, one job at a time, then the rest of the track: the beat and bar lines first, then the
        selection's notes, then its split and the split score (owner, 21 Nov), each before moving on."""
        track = self.project
        self._analysis_started = True
        self._selection_goal = (track.loop_start, track.loop_end)
        if "beat" in tools and not track.beats and "beat" not in self._steps_tried:
            if self._beat_job is None:
                self._steps_tried.add("beat")
                self._find_beat()
            if self._beat_job is not None:
                rest = [tool for tool in tools if tool != "beat"]
                self._after_beat = lambda: self._process_selection(rest, pressed)
                self._status("Finding the beat first, so the selection's notes come with their bar lines…", 8000)
                return
        track.analysis_mode = track.analysis_mode or "section"
        only = track.analysis_mode == "section_only"
        track.section_span = list(self._selection_goal) if only else None
        self.app.analysis.limit(track.media_path, self._selection_goal if only else None)
        self._schedule_persist()
        if "notes" in tools:
            if not self._notes_key:
                self._start_notes(self.engine.original)
            if self._notes_key:
                self.app.analysis.set_focus(self._notes_key, track.loop_start)
            self._show_score()  # opens once the section's notes are found, not empty before (owner, 18 Nov)
            self._sync_grid()
        if "beat" in tools and not track.beats and self._beat_job is None:
            self._find_beat()  # the whole track: it takes seconds
        if "split" in tools:
            existing = self._stems_manifest()
            if existing:
                self._play_stems(existing)  # a track is never split twice
            else:
                self._start_split(self.STEM_MODELS["best"], "play", None, selection=self._selection_goal)
                if only and self._split_run is not None:
                    self._split_run["only"] = True  # stops once the section is split
        if "drums" in tools and only:
            self._status('Find the drums needs the whole track split: it runs after "Analyze the rest of the track".', 8000)
        elif "drums" in tools or "split" in tools:
            QTimer.singleShot(0, self._continue_analysis)  # the drums after the split, as for the whole piece

    def _selection_first(self):
        """Interrupt the whole-track work to do what's selected now, then carry on."""
        track = self.project
        if track.loop_start is None:
            return
        self._selection_goal = (track.loop_start, track.loop_end)
        if track.analysis_mode == "section_only":  # Only a section: now this one
            track.section_span = list(self._selection_goal)
            self.app.analysis.limit(track.media_path, self._selection_goal)
            self._schedule_persist()
        if self._notes_key and self._notes_key in self.app.analysis.tracks:
            self.app.analysis.set_focus(self._notes_key, track.loop_start)
            self._notes_updated(self._notes_key)
        run = self._split_run
        if run is not None:
            self._split_order(run, self._selection_goal)
        self._status("Doing your selection first, then the rest of the track.")
        self._show_activities()

    def _selection_chunks_left(self, notes):
        goal = self._selection_goal
        if goal is None:
            return 0
        wanted = range(int(goal[0] // NOTE_SECONDS), int((goal[1] - 0.001) // NOTE_SECONDS) + 1)
        return sum(1 for index in wanted if index not in notes.chunks and index < notes.total)

    # ----- splitting in pieces, so it can be interrupted and resumed ------------
    def _split_order(self, run, selection):
        pieces = range(run["total"])
        wanted = [i for i in pieces if selection and i * PIECE_SECONDS < selection[1] and (i + 1) * PIECE_SECONDS > selection[0]]
        run["selection"] = set(wanted)
        run["order"] = wanted + [i for i in pieces if i not in wanted]
        run["delivered"] = not wanted

    def _split_show(self, run):
        left_in_selection = len(run["selection"] - run["done"])
        if left_in_selection:
            percent = 100 * (len(run["selection"]) - left_in_selection) / len(run["selection"])
            text = f"Splitting: processing selection {percent:.0f}%"
        else:
            text = f"Splitting: processing entire track {100 * len(run['done']) / run['total']:.0f}%"
        if run["began_pieces"] and len(run["done"]) > run["began_pieces"][1]:
            now = time.monotonic()
            last = run.get("last_done_at", now)
            each = (last - run["began_pieces"][0]) / (len(run["done"]) - run["began_pieces"][1])
            # Counting down while a piece is under way, not only when one finishes (owner, 15 Nov: "still stuck on
            # 72 minutes"); a piece running long holds at a minute rather than going below.
            remaining = max(60.0, each * (run["total"] - len(run["done"])) - (now - last))
            text += f", about {round(remaining / 60)} min left"
        self.btn_stems.setText(f"Splitting {100 * len(run['done']) / run['total']:.0f}% (click to stop)")
        self._activity("stems", text)
        self._layout_tools()

    def _notes_come_first(self, run):
        """True while the selection still needs its notes, unless they've stopped arriving for three minutes."""
        notes = self.app.analysis.tracks.get(self._notes_key) if self._notes_key else None
        left = self._selection_chunks_left(notes) if notes is not None and run["token"] == self._load_token else 0
        if not left:
            run.pop("waiting", None)
            return False
        now = time.monotonic()
        count, since = run.get("waiting", (None, now))
        if count != left:
            run["waiting"] = (left, now)
            return True
        return now - since < 180

    def _split_next(self):
        run = self._split_run
        if run is None:
            return
        if self._notes_come_first(run):
            # Notes never run during a split, so a piece waits for the selection's notes. The job marks the split as still going.
            self._stems_job = self._stems_job or {"kind": "stem_wait", "id": None}
            QTimer.singleShot(1000, self._split_next)
            return
        if run["selection"] <= run["done"] and not run["delivered"]:
            run["delivered"] = True
            self._split_deliver_selection(run)
            return
        remaining = [index for index in run["order"] if index not in run["done"]]
        if remaining:
            index = remaining[0]

            def finished(success, result):
                if self._split_run is not run:
                    return
                if not success:
                    run["done_callback"](False, result)
                    return
                run["done"].add(index)
                run["last_done_at"] = time.monotonic()
                self._split_show(run)
                self._split_next()
            self._stems_job = self.app.analysis.request("stem_piece", (run["pcm"], run["out_dir"], run["model"], index, run["threads"]), finished)
            return

        def joined(success, result):
            if self._split_run is run:
                run["done_callback"](success, result)
        self._activity("stems", "Splitting: putting the parts together…")
        self._stems_job = self.app.analysis.request("stem_join", (run["pcm"], run["out_dir"], run["title"], sorted(run["done"])), joined)

    def _split_deliver_selection(self, run):
        """The selection is split: let it be heard and notated while the rest of the track goes on."""
        def joined(success, result):
            if self._split_run is not run:
                return
            if success and run["token"] == self._load_token and run["action"] == "play":
                self._play_stems([list(stem) for stem in result], partial=True)
                self._status("Your section is split and in the mixer." if run.get("only") else
                             "Your selection is split and in the mixer. The rest is silent there until it's done.")
            if run.get("only"):
                self._stems_finished()  # Only a section: the pieces done stay saved, so the rest carries on from them later
                return
            self._split_next()
        self._stems_job = self.app.analysis.request("stem_join", (run["pcm"], run["out_dir"], run["title"], sorted(run["done"]), True), joined)

    def _media_probed(self, token, result):
        """Close the video area when there's no real picture; show a cover if there is one."""
        if token != self._load_token or isinstance(result, Exception):
            return
        kind, cover, copy = result
        if kind == "convert" and self.project.media_type == "video" and not self.app.cache.playable_video(self.project.media_path):
            if self.settings.value("video/auto_convert", True, type=bool):
                self._video_failed = True
                self._start_conversion(self.project.media_path)
            else:
                self._on_video_failed("This video's format can't be shown directly.")
            return
        if copy and self.project.media_type == "video" and not self.video.view.has_frame:
            self.video.load(str(copy))
        if kind == "none" and self.project.media_type == "video":
            self._video_still = True
            self.video.unload()
            self.video.hide()
            self.splitter.setSizes([0, max(400, sum(self.splitter.sizes()))])
        elif kind == "cover":
            self._video_still = True
            image = QImage.fromData(cover) if cover else QImage()
            if image.isNull():
                self.video.unload()
                self.video.hide()
                return
            # Only a cover picture: it starts tucked away, and the divider slides it open.
            self.video.show_still(image)
            self.video.show()
            index = self.splitter.indexOf(self.video)
            if index >= 0:
                self.splitter.setCollapsible(index, True)
                sizes = self.splitter.sizes()
                total = max(400, sum(sizes))
                sizes = [0 if i == index else total for i in range(len(sizes))]
                self.splitter.setSizes(sizes)

    # ----- notes ------------------------------------------------------------
    def _start_notes(self, samples):
        if not os.path.isfile(self.project.media_path):
            return  # the file was moved or deleted while it was open: nothing to key the notes to
        if self.app.blocked("notes") or not self.settings.value("notes/prepare", True, type=bool) and not self.notes_dock.isVisible():
            return
        part = self.notes_panel.part.currentData()
        if part != "whole":
            # One instrument's notes: from its separated part, splitting the track first if needed.
            if not self.notes_dock.isVisible():
                return
            self._with_stems(lambda stems: self._start_part_notes(part, stems))
            return
        self._notes_key = self.app.analysis.register_track(
            self.project.media_path, str(samples.filename), self.engine.duration_seconds, slow=self._listening_speed())
        self.app.analysis.set_focus(self._notes_key, self.engine.position_seconds)
        if self.app.analysis.tracks[self._notes_key].progress < 1.0:
            self._announce("Finding notes… Progress shows at the bottom right.")
        self._notes_updated(self._notes_key)
        older = self.app.analysis.tracks[self._notes_key].older
        if older and older[0] not in (self.project.upgrades_declined or []):
            token = self._load_token
            QTimer.singleShot(400, lambda: self._offer_upgrade(token, older))

    # ----- switching note finders (owner, 1 Dec 2026) ---------------------------------------------------------------
    # "When you switch to a new note finder, leave the old notes on the screen until the new note finder is finished,
    # then have a pop up ... when you click ok it switches"; buttons for the finders along the bottom left, each with an
    # X to delete its notes; a split waits while the new finder works.
    def _build_finder_bar(self):
        self._pending_finder = None  # (notes key, finder) being found while the old notes stay on screen
        self._shown_finder = None
        self._finder_box = None
        self.finder_bar = QWidget()
        row = QHBoxLayout(self.finder_bar)
        row.setContentsMargins(6, 0, 0, 0)
        row.setSpacing(2)
        title = QLabel("Notes by:")
        title.setStyleSheet("color: #a6adc8; padding-right: 4px;")
        row.addWidget(title)
        self.finder_buttons = {}
        for key, name in NotesPanel.FINDERS:
            button = QToolButton()
            button.setText(name)
            button.setCheckable(True)
            button.setToolTip(f"Show the notes the {name} note finder finds")
            button.clicked.connect(lambda _checked=False, k=key: self._finder_clicked(k))
            delete = QToolButton()
            delete.setText("\u2715")
            delete.setAutoRaise(True)
            delete.setToolTip(f"Delete the notes the {name} finder found")
            delete.clicked.connect(lambda _checked=False, k=key: self._delete_finder_notes(k))
            row.addWidget(button)
            row.addWidget(delete)
            self.finder_buttons[key] = (button, delete)
        row.addSpacing(10)
        self.statusBar().addWidget(self.finder_bar)
        self.finder_bar.hide()

    def _use_finder(self, finder):
        """The note finder chosen in the Analyze window, on Start."""
        self.settings.setValue("analyze/finder", finder)
        if finder != self.notes_panel.finder():
            # No notes yet: just chosen, and the analysis steps find them in their turn. Notes already on the score
            # stay until the new finder is done, as with the buttons.
            self.notes_panel.set_finder(finder, quiet=not self._notes_key)

    def _finder_name(self, finder):
        return dict(NotesPanel.FINDERS).get(finder, finder)

    def _finder_key(self, finder):
        """Where the whole recording's notes by this finder are kept."""
        return self.app.analysis.notes_key(self.project.media_path, "whole", self._listening_speed(finder=finder))

    def _update_finder_bar(self):
        bar = getattr(self, "finder_bar", None)
        if bar is None:
            return
        wanted = bool(self._audio_ready and self.engine.original is not None and self.notes_dock.isVisible()
                      and self.notes_panel.part.currentData() == "whole" and not self.app.blocked("notes")
                      and getattr(self, "_trainer_top", None) is None)  # the Trainer keeps the bottom clear (25 Nov)
        if wanted:
            pending = self._pending_finder
            for finder, (button, delete) in self.finder_buttons.items():
                key = self._finder_key(finder)
                name = self._finder_name(finder)
                waiting = bool(pending and pending[0] == key)
                track = self.app.analysis.tracks.get(key)
                button.setText(f"{name} {track.progress * 100:.0f}%" if waiting and track else name)
                button.setChecked(key == self._notes_key)
                delete.setVisible(self.app.analysis.has_notes(key) and not waiting)
        if bar.isVisible() != wanted:
            bar.setVisible(wanted)
            self._fit_status_bar()

    def _finder_clicked(self, finder):
        if finder == self.notes_panel.finder() and not self._pending_finder:
            self._update_finder_bar()
            return
        self.notes_panel.set_finder(finder)  # as ticking it in Staff options: on to _listening_changed

    def _listening_changed(self):
        """The note finder (or how slowly it listens) changed. With notes on the score, they stay until the new
        finder is done; otherwise, as before, the notes are found again at once."""
        panel = self.notes_panel
        shown = self.app.analysis.tracks.get(self._notes_key) if self._notes_key else None
        if (panel.part.currentData() != "whole" or not self._audio_ready or self.engine.original is None
                or shown is None or not shown.events or self.app.blocked("notes")):
            self._cancel_pending_finder(keep_choice=True)
            self._shown_finder = None
            self._part_changed()
            self._update_finder_bar()
            return
        finder = panel.finder()
        if self._shown_finder is None:
            self._shown_finder = self._finder_of(self._notes_key)
        key = self.app.analysis.register_track(self.project.media_path, str(self.engine.original.filename),
                                               self.engine.duration_seconds, slow=self._listening_speed())
        if key == self._notes_key:
            self._cancel_pending_finder(keep_choice=True)
            self._update_finder_bar()
            return
        if self._pending_finder and self._pending_finder[0] != key:
            self._cancel_pending_finder(keep_choice=True)
        if self.app.analysis.is_done(key):
            self._switch_notes(key, finder)
            return
        self._pending_finder = (key, finder)
        self.app.analysis.notes_first.add(key)
        self.app.analysis.set_focus(key, self.engine.position_seconds)
        self._announce(f"Finding the notes with the {self._finder_name(finder)} finder. The notes on the score now stay "
                       "until it is done.")
        self._pending_progress(key)

    def _finder_of(self, key):
        for finder, _name in NotesPanel.FINDERS:
            if self._finder_key(finder) == key:
                return finder
        return "standard"

    def _pending_progress(self, key):
        track = self.app.analysis.tracks.get(key)
        if track is None or not self._pending_finder:
            return
        finder = self._pending_finder[1]
        name = self._finder_name(finder)
        if not self.app.analysis.is_done(key):
            self._activity("finder", f"{name} finder {track.progress * 100:.0f}%")
            self._update_finder_bar()
            return
        self._activity("finder")
        self._update_finder_bar()
        if self._finder_box is not None:
            return
        box = QMessageBox(self)
        box.setWindowTitle("Note finder")
        box.setText(f"The {name} finder is completed.")
        box.setInformativeText("Click OK to show its notes.")
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        self._finder_box = box
        box.finished.connect(lambda _result, k=key, f=finder: self._finder_ok(k, f))
        box.open()

    def _finder_ok(self, key, finder):
        self._finder_box = None
        if self._pending_finder and self._pending_finder[0] == key:
            self._switch_notes(key, finder)

    def _switch_notes(self, key, finder):
        """The score shows these notes (one finder's) from now on."""
        old = self._notes_key
        self._pending_finder = None
        self._activity("finder")
        self.app.analysis.notes_first.discard(key)
        self._notes_key = key
        self._shown_finder = finder
        if old and old != key:
            self.app.analysis.forget(old)  # kept in the cache: switching back is at once
        self.app.analysis.set_focus(key, self.engine.position_seconds)
        self._notes_finished_key = key  # the finder's own finish: not the end of the opening's note step
        self._notes_updated(key)
        self._status(f"Showing the notes the {self._finder_name(finder)} finder found.", 5000)

    def _cancel_pending_finder(self, keep_choice=False):
        """Stop waiting for a different finder's notes; the boxes go back to the finder whose notes are shown."""
        pending = getattr(self, "_pending_finder", None)
        if not pending:
            return
        self._pending_finder = None
        self._activity("finder")
        self.app.analysis.notes_first.discard(pending[0])
        if pending[0] != self._notes_key:
            self.app.analysis.forget(pending[0])  # what it found so far is saved; choosing it again carries on
        if self._finder_box is not None:
            box, self._finder_box = self._finder_box, None
            box.close()
        if not keep_choice and self._shown_finder:
            self.notes_panel.set_finder(self._shown_finder, quiet=True)

    def _delete_finder_notes(self, finder):
        name = self._finder_name(finder)
        answer = QMessageBox.question(self, "Delete notes", f"Do you want to delete the notes that the {name} finder found?",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        key = self._finder_key(finder)
        if self._pending_finder and self._pending_finder[0] == key:
            self._cancel_pending_finder()
        shown = key == self._notes_key
        self.app.analysis.delete_notes(key)
        if shown:
            # The notes on the score went: the Standard finder's are shown (found again if they were the ones deleted).
            self._notes_key = None
            self._shown_finder = None
            if finder != "standard":
                self.notes_panel.set_finder("standard")
            else:
                self._part_changed()
        self._update_finder_bar()
        self._status(f"The notes the {name} finder found are deleted.", 5000)

    def _offer_upgrade(self, token, older):
        """This track's notes came from an older note finder, and the one in this version is measured better: ask once
        whether to find them again (owner, 24 Nov 2026: "offer to do that. But only if it's def better")."""
        if token != self._load_token or not self._notes_key:
            return
        track = self.app.analysis.tracks.get(self._notes_key)
        if track is None or track.older != older:
            return
        answer = QMessageBox.question(
            self, "A better note finder",
            "This track's notes were found by an older version of SlowDreamer. This version finds notes better:\n\n"
            f"{older[1]}\n\nFind this track's notes again? It takes about as long as the first time. Until then the score "
            "shows the notes you have now.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            self.project.upgrades_declined = list(self.project.upgrades_declined or []) + [older[0]]
            self._persist()  # kept now: the next opening mustn't ask again
            return
        key = self._notes_key
        self.app.analysis.forget(key)
        self._notes_key = self.app.analysis.register_track(
            self.project.media_path, str(self.engine.original.filename), self.engine.duration_seconds,
            slow=self._listening_speed(), fresh=True)
        self.app.analysis.set_focus(self._notes_key, self.engine.position_seconds)
        self._announce("Finding the notes again with the better finder… Progress shows at the bottom right.")

    def _start_part_notes(self, part, stems):
        path = self._part(stems, part)
        if path is None or self.notes_panel.part.currentData() != part:
            return
        self._forget_notes()
        self._notes_key = self.app.analysis.register_track(self.project.media_path, path, self.engine.duration_seconds, part,
                                                          slow=self._listening_speed(part))
        self.app.analysis.set_focus(self._notes_key, self.engine.position_seconds)
        if self.app.analysis.tracks[self._notes_key].progress < 1.0:
            self._announce("Finding notes in that part… Progress shows at the bottom right.")
        self._notes_updated(self._notes_key)

    def _listening_speed(self, part=None, finder=None):
        """How slowly the note finder listens: slower for fast music, judged from the tempo.

        At 343 BPM a quarter speed found about a fifth more of Coltrane's eighth
        notes than half speed; slower than needed only adds false notes and time.
        On guitar the finder trained on guitar is used instead; the one trained on jazz solos when chosen (original or new).
        """
        finder = self.notes_panel.finder() if finder is None else finder
        if finder == "guitar" and part in (None, "guitar"):
            return "guitar"
        if finder in ("jazz", "jazz2"):
            return finder
        if not self.notes_panel.slow_motion.isChecked():
            return False
        bpm = self.project.bpm or 0  # the main tempo (the first tune of a concert)
        if bpm >= 300:
            return 0.25
        if bpm >= 220:
            return 0.33
        return True

    def _listen_deeper(self):
        """Listen harder to the selected passage, and add the notes it finds."""
        track = self.project
        if track.loop_start is None:
            QMessageBox.information(self, "Listen deeper", "Select a passage first: drag across the waveform or the score.")
            return
        notes = self.app.analysis.tracks.get(self._notes_key) if self._notes_key else None
        if notes is None or self._deeper_job is not None or self._refuse_when_overloaded():
            return
        key, token = self._notes_key, self._load_token
        self._activity("deeper", "Listening deeper…")

        def done(success, result):
            self._deeper_job = None
            self._activity("deeper")
            if token != self._load_token:
                return
            if not success:
                self._status("Listening deeper didn't work on that passage.")
                return
            added = self.app.analysis.add_notes(key, result)
            self._status(f"Found {added} more note{'' if added == 1 else 's'}." if added else "No more notes found there.")

        def progress(fraction):
            self._activity("deeper", f"Listening deeper {fraction * 100:.0f}%")
        self._deeper_job = self.app.analysis.request("deeper", (notes.pcm_path, track.loop_start, track.loop_end), done, progress)

    def _smart_key(self):
        return self.app.cache.key(self.project.media_path, f"smart1-{self._listening_speed()}")

    def _smart_filter(self, on):
        """The smart filter: its copies are found once per track (in the background) and kept in the cache."""
        if not on or not self._audio_ready or self.engine.original is None:
            return
        cached = self.app.cache.lookup(self._smart_key())
        if cached is not None:
            try:
                self.notes_panel.set_smart_checks(json.loads(Path(cached).read_text(encoding="utf-8")))
                return
            except (OSError, ValueError):
                pass
        if getattr(self, "_smart_job", None) is not None or self._refuse_when_overloaded():
            return
        key, token, media = self._smart_key(), self._load_token, self.project.media_path
        pcm, speed = str(self.engine.original.filename), self._listening_speed()
        total = max(1, math.ceil(self.engine.duration_seconds / NOTE_SECONDS))
        found = {}
        self._activity("smart", "Smart filter: listening to altered copies…")
        self._announce("The smart filter is checking every note against three altered copies of the recording. "
                       "It takes about three times as long as finding the notes; the notes thin out when it's done.")

        def piece(index):
            # One 12-second piece at a time, so a beat correction or the drums can go in between.
            self._smart_job = self.app.analysis.request("smart_chunk", (pcm, index, speed), lambda ok, value: done(index, ok, value))

        def done(index, success, result):
            if token != self._load_token or self._smart_job is None:
                self._smart_job = None
                return
            if not success:
                self._smart_job = None
                self._activity("smart")
                self._status("The smart filter didn't work on this track.")
                return
            for how, notes in result.items():
                found.setdefault(how, []).extend(notes)
            if index + 1 < total:
                self._activity("smart", f"Smart filter {(index + 1) / total * 100:.0f}%")
                piece(index + 1)
                return
            self._smart_job = None
            self._activity("smart")
            partial = self.app.cache.reserve(key, ".json")
            Path(partial).write_text(json.dumps(found), encoding="utf-8")
            self.app.cache.commit(key, partial, media, max_age=31 * 24 * 3600)
            self.notes_panel.set_smart_checks(found)
            self._status("Smart filter done: notes not heard in the altered copies are hidden.", 8000)
        piece(0)

    def _relisten_for_tempo(self):
        """After a new tempo, find notes again if it calls for a different listening speed."""
        track = self.app.analysis.tracks.get(self._notes_key) if self._notes_key else None
        if track is not None and track.slow != self._listening_speed():
            self._part_changed()

    def _back_to_whole_recording(self):
        """A split that was stopped or failed: show the whole recording's notes, and don't try to split again."""
        if self.notes_panel.part.currentData() != "whole":
            self.notes_panel.part.blockSignals(True)
            self.notes_panel.part.setCurrentIndex(max(0, self.notes_panel.part.findData("whole")))
            self.notes_panel.part.blockSignals(False)
            self._part_changed()
        elif not self._notes_key:
            self._part_changed()

    def _part_changed(self):
        if not self._audio_ready or self.engine.original is None:
            return
        if self.notes_panel.part.currentData() != "whole" and not self._stems_manifest():
            # The notes stay on screen while the split happens; they change when the part's notes are ready.
            self._start_notes(self.engine.original)
            return
        self._forget_notes()
        self.notes_panel.set_events([], 0.0)
        self._start_notes(self.engine.original)
        self._update_finder_bar()

    def _notes_updated(self, key):
        if getattr(self, "_pending_finder", None) and key == self._pending_finder[0]:
            self._pending_progress(key)
            return
        if key != self._notes_key or key not in self.app.analysis.tracks:
            return
        self._update_finder_bar()
        track = self.app.analysis.tracks[key]
        self.notes_panel.set_status(track.progress)
        if track.progress >= 1.0:
            self._activity("notes")
            self._ireal_notes_done()
            # Classical beat finding: the bars are counted once more with every note found (they show where beat 1 falls).
            project = self.project
            if ((project.classical or project.experimental_beat) and not project.compound and project.beats and project.beat_version >= 2
                    and self._beat_job is None and self._counted_with_notes != key):
                self._counted_with_notes = key
                QTimer.singleShot(0, lambda: self._find_beat("Counting the bars with the notes found…"))
        elif self._selection_chunks_left(track):
            self._activity("notes", f"Finding notes: processing selection, {self._selection_chunks_left(track)} sections left")
        elif getattr(track, "only", None) is not None:
            if "notes" in self._activities:
                self._status('Your section\'s notes are found. "Analyze the rest of the track" (bottom right) carries on.', 8000)
            self._activity("notes")  # Only a section: done
        elif self._selection_goal:
            self._activity("notes", f"Finding notes: processing entire track {track.progress * 100:.0f}%")
        else:
            self._activity("notes", f"Finding notes {track.progress * 100:.0f}%")
        # The score shows only once every note is found (or the selection asked for first is done): a score filling
        # in bit by bit was distracting (owner, 15 Nov).
        ready = (track.progress >= 1.0 or not self.app.analysis.enabled
                 or (self._selection_goal is not None and not self._selection_chunks_left(track)))
        if not ready:
            self.notes_panel.set_waiting(f"Finding notes… {track.progress * 100:.0f}%\n\nThe score shows here once every note is found.")
        elif self.notes_dock.isVisible():
            self.notes_panel.set_waiting(None)
            # Refiltering is quick, but need not happen more than this during playback.
            now = time.monotonic()
            if track.progress >= 1.0 or now - self._last_notes_refresh > 3.0 or not self.engine.playing:
                self._last_notes_refresh = now
                self.notes_panel.set_events(track.events, track.progress)
        if self._score_when_ready and not self._notes_pending():
            self._score_when_ready = False
            QTimer.singleShot(0, self._show_score)  # every note found: now the score opens
        if track.progress >= 1.0:
            self._check_tuning(track.events)
            if self._notes_finished_key != key:
                self._notes_finished_key = key
                QTimer.singleShot(0, self._continue_analysis)  # the notes are done: on to the split

    def _check_tuning(self, events):
        track = self.project
        if track.tuning_checked or self.app.blocked("notes"):
            return
        track.tuning_checked = True
        self._schedule_persist()
        cents, reliable = tuning_reference(events)
        if not reliable or abs(cents) < 15:
            return
        hz = 440.0 * 2 ** (cents / 1200.0)
        target, ok = QInputDialog.getDouble(
            self, "Tuning", f"Tuning is at {hz:.1f} Hz. Would you like me to retune to 440 Hz or another pitch?",
            440.0, 380.0, 500.0, 1)
        if ok:
            self._set_pitch_total(self.engine.pitch_semitones + 12 * math.log2(target / hz))

    def _set_pitch_total(self, semitones):
        coarse = round(semitones)
        self.pitch.setValue(max(-12, min(12, coarse)))
        self.pitch_cents.setValue(max(-99, min(99, round((semitones - coarse) * 100))))

    def _size_notes(self):
        """Tall enough for both staves with their ledger lines."""
        if not self._side_by_side:
            self.resizeDocks([self.notes_dock], [max(self.notes_dock.height(), 340)], Qt.Orientation.Vertical)

    def _update_notes_button(self):
        self.btn_notes.setText("Hide Notes" if self.notes_dock.isVisible() else "Show Notes")
        self.score_bar.setVisible(not self.notes_dock.isVisible() and bool(getattr(self, "tracks", None)))
        self._layout_tools()

    def _open_score_from_bar(self):
        if not self.notes_dock.isVisible():
            self._detect_notes()

    def _notes_pending(self):
        """Notes are being found, or are next in the steps chosen at opening, and aren't all found yet."""
        if self._notes_key:
            track = self.app.analysis.tracks.get(self._notes_key)
            if track is None or not self.app.analysis.enabled:
                return False
            return not (track.progress >= 1.0 or (self._selection_goal is not None and not self._selection_chunks_left(track)))
        return (self.project.analysis_mode == "whole" and "notes" in (self.project.analysis_steps or [])
                and "notes" not in self._steps_tried and not self.app.blocked("notes"))

    def _show_score(self, force=False):
        """An analyzed track shows its score: the notes panel opens (and gets its room back if it had none). While the
        notes are still being found it stays hidden and opens once they're all found (owner, 18 Nov: an empty score
        was no use); ``force`` (the player asked for it, or Microtonal mode) opens it anyway."""
        if self.app.blocked("notes") or not self._audio_ready:
            return
        if not force and not self.notes_dock.isVisible() and self._notes_pending():
            self._score_when_ready = True
            return
        if not self.notes_dock.isVisible() or self.notes_dock.height() < 80:
            self.notes_dock.show()
            self._size_notes()
        self.notes_panel.title = self.project.name
        self.notes_panel.set_transpose(self.engine.pitch_semitones)
        self._sync_grid()
        if self._notes_key:
            self._notes_updated(self._notes_key)

    def _analysis_done(self):
        """Whether everything Analyze offers is done for this track: notes, beat, split and drums."""
        track = self.project
        if not self._audio_ready or not track.media_path:
            return False
        notes = self._notes_key in self.app.analysis.tracks and self.app.analysis.tracks[self._notes_key].progress >= 1.0
        if not (notes and track.beats):
            return False
        cache = self.app.cache
        # Only a look at the index: lookup() would mark them used and rewrite the index every time.
        known = cache._index
        split = any(self._stems_key(model) in known for model in ("htdemucs_6s", "htdemucs_ft", "htdemucs"))
        drums = cache.key(track.media_path, "drums3") in known
        return bool(split and drums)

    def _update_analyze_button(self):
        self._update_drums_back()
        try:
            done = self._analysis_done()
        except OSError:
            done = False  # the song's file was moved or deleted while open
        # Always available (owner, 20 Nov: there was no way to switch a finished track to Classical or back): with
        # everything done it still opens, for Classical and Experimental beat finding.
        self.btn_analyze.setEnabled(True)
        self.btn_analyze.setToolTip("Everything is analyzed for this track. Open it to switch note finders, Classical beat finding and more"
                                    if done else "The beat, notes, note finders, splitting and drums: everything in one window")

    def _analyze_button(self, focus=None, opening=False):
        """Analyze (button, Analyze menu): every analysis in one window (owner, 23 Dec 2026), each section with what
        it does, how far it got and its own buttons; Start runs the ticked sections in order (src/ui/analyze_window.py).
        It stays open beside the song. ``opening``: the track has just been opened."""
        if not self._audio_ready or self.engine.original is None:
            QMessageBox.information(self, "Analyze", "Open a song or video first.")
            return
        from src.ui.analyze_window import AnalyzeWindow
        track = self.project
        window = AnalyzeWindow(self, focus, opening)
        self._open_beside(window, lambda: self._analyze_done(window, track))

    def _analyze_done(self, window, track):
        self.settings.setValue("analyze/at_opening", window.at_opening.isChecked())
        if track is not self.project:
            return
        listed = window.listed.text().strip()
        if listed != (track.instruments or ""):
            track.instruments = listed
            track.instruments_asked = True
            self._schedule_persist()
        self.settings.setValue("analyze/best", window.best.isChecked())
        if window.action is not None:
            QTimer.singleShot(0, window.action)
            return
        if window.start_steps is None:
            return
        steps, mode = window.start_steps
        if window.opening:  # what was ticked is offered again for the next track
            for step, tick in window.ticks.items():
                self.settings.setValue(f"analyze/{step}", tick.isChecked())
        if "notes" in steps:
            self._use_finder(window.chosen_finder())
        modes = window.modes_changed()
        if modes is not None:
            self._use_modes(modes)
        self._start_steps(steps, mode)

    def _start_steps(self, steps, mode):
        """The Analyze window's Start: these steps, in the usual order, for the whole track or a section (as the
        opening question does). Steps already done are passed over; ones tried before are tried again."""
        steps = [step for step, *_rest in self.ANALYSIS_STEPS if step in steps]
        if not steps:
            return
        if "split" in steps:
            self.project.instruments_asked = True
        for step in steps:
            self._steps_tried.discard(step)
        self.project.analysis_steps = steps
        self._schedule_persist()
        if mode == "whole":
            self._begin_whole(steps)
            return
        self.project.analysis_mode = mode
        self._waiting_for_section = True
        self._show_commit_section()
        self._announce("Drag across the waveform to select the section. Play it and adjust it, then click Commit selection.")

    def _set_beat_way(self, classical=None, experimental=None):
        """Classical or Experimental beat finding switched in the Analyze window: for this track, the beat is found
        again that way (owner, 15 Nov)."""
        track = self.project
        self._analysis_started = True
        if experimental is not None and experimental != bool(track.experimental_beat):
            track.experimental_beat = experimental
            self._counted_with_notes = None
            if track.beats and self._beat_job is None:
                self._find_beat("Finding the beat the experimental way…" if experimental else "Finding the beat…")
        if classical is not None and classical != bool(track.classical):
            track.classical = classical
            self._counted_with_notes = None
            self.notes_panel.classical = classical
            self.notes_panel.refresh()
            if track.beats and self._beat_job is None:
                self._find_beat("Finding the beat the classical way…" if classical else "Finding the beat…")
        self._schedule_persist()

    def _show_score_now(self):
        """The Analyze window's Show the score."""
        if not self._notes_key and not self._tool_blocked("notes", "The note finder"):
            self._start_notes(self.engine.original)
        self._show_score(force=True)

    def _drums_found(self):
        track = self.project
        if self.drums_panel.lanes.hits:
            return True
        try:
            return self.app.cache.key(track.media_path, "drums3") in self.app.cache._index
        except OSError:
            return False

    def _detect_notes(self):
        if not self._audio_ready:
            QMessageBox.information(self, "Notes", "Open a song or video first.")
            return
        if self._tool_blocked("notes", "The note finder"):
            self.notes_dock.hide()
            return
        if self.notes_dock.isVisible():
            self.notes_dock.hide()
            return
        if not self._notes_key and not self._first_use("notes"):
            return
        self.notes_dock.show()
        self._size_notes()
        if not self._notes_key:
            self._start_notes(self.engine.original)
        self.notes_panel.title = self.project.name
        self._last_focus = -100.0
        self.notes_panel.set_transpose(self.engine.pitch_semitones)
        self._sync_grid()
        self._notes_updated(self._notes_key)

    def apply_blocks(self):
        """A block takes effect straight away, and the buttons say so."""
        for feature, buttons, docks in (
            ("notes", [self.btn_notes], [self.notes_dock]),
            ("rhythm", [self.btn_beat, self.btn_drums], [self.drums_dock]),
        ):
            until = self.app.blocked(feature)
            for button in buttons:
                button.setEnabled(not until)
                button.setToolTip(f"Blocked until {self.app.format_time(until)}" if until else "")
            if until:
                for dock in docks:
                    dock.hide()
        if self.app.blocked("notes"):
            self._forget_notes()
            self.notes_panel.set_events([], 1.0)
        elif self._audio_ready and not self._notes_key and self.engine.original is not None and self._analysis_started:
            self._start_notes(self.engine.original)
        until = self.app.blocked("youtube")
        self.btn_youtube.setEnabled(not until)
        self.btn_youtube.setToolTip(f"Blocked until {self.app.format_time(until)}" if until else "")

    def _tool_blocked(self, feature, name):
        until = self.app.blocked(feature)
        if until:
            QMessageBox.information(self, "Blocked", f"{name} is blocked until {self.app.format_time(until)}.")
        return bool(until)

    # ----- beat and drums ---------------------------------------------------
    def _sync_grid(self):
        track = self.project
        beats = track.beats or []
        bars = bar_indexes(beats, track.per_bar, track.downbeat, track.sections)
        self.wave.per_bar = track.per_bar or 4
        self.wave.set_beats(beats, bars if track.bar_lines else set())
        self.wave.set_unfollowed(self._unfollowed_spans())
        self.notes_panel.staff.compound = track.compound
        self.notes_panel.set_quantize_spans(track.quantize_spans)
        changes = sorted((c["time"], c["key"]) for c in track.key_changes or [])
        # Each stretch's time signature where it differs from the one before (back to the usual one after a change, too).
        meters, current = [], track.per_bar
        if any(s.get("per_bar") for s in track.sections or []):
            for s in sorted(track.sections, key=lambda s: s["start"]):
                every = s.get("per_bar") or track.per_bar
                if every != current:
                    meters.append((s["start"] + 0.01, f"{every}/4"))
                    current = every
        self.notes_panel.set_changes(changes, meters)
        self.notes_panel.show_meter(track.per_bar, track.compound)
        self.notes_panel.show_bar_lines(track.bar_lines)
        self.notes_panel.staff.set_grid(beats, bars, track.bpm)
        self._place_ireal()
        if beats and not track.ireal:
            QTimer.singleShot(300, self._offer_ireal)  # a library chart named like the track (owner, 25 Nov)
        self.notes_panel.set_fermatas(track.fermatas or [], track.free_spans or [])
        # Show beats: beat 1s counted from the first one the player set are solid.
        first_mark = min(track.downbeat_marks) - 0.02 if track.downbeat_marks else None
        locked = {i for i in bars if first_mark is not None and i < len(beats) and beats[i] >= first_mark}
        self.notes_panel.set_beat_lines(self.notes_panel.show_beats_box.isChecked(), locked)
        self.notes_panel._apply_key()
        self.notes_panel._sync_parts()
        self.drums_panel.set_grid(beats, track.per_bar, bars, track.bpm, track.compound)
        self._apply_clicks()

    def _apply_clicks(self):
        """The "Play the beat" box: the mapped beat with an accent on beat 1, or silence."""
        track = self.project
        if self._play_beat and track.beats:
            self.engine.set_clicks(track.beats, bar_indexes(track.beats, track.per_bar, track.downbeat, track.sections))
        else:
            self.engine.set_clicks(None)

    def _retune_to_440(self, cents):
        """Tuning menu (owner, 15 Nov): the fine pitch set so the recording plays at A = 440; the notes stay as written."""
        cents = max(-99, min(99, round(cents)))
        self.pitch_cents.setValue(cents)
        hertz = 440.0 * 2 ** (-cents / 1200.0)
        self._status(f"Playing at A = 440: this recording is at about {hertz:.1f} Hz, so the pitch is {cents:+d} cents.", 8000)

    def _meter_chosen(self, per_bar, compound):
        """The time signature from Staff options: the bar lines follow, and a beat found later uses it."""
        track = self.project
        changed = (per_bar, bool(compound)) != (track.per_bar, bool(track.compound))
        track.per_bar, track.compound = per_bar, compound
        self._sync_grid()
        self._schedule_persist()
        # The bars are counted again in the new meter, from where the beat finder hears beat 1 in it (owner, 15 Nov:
        # Shostakovich in 3/4 slipped a beat at a time, as choosing 3/4 only regrouped a count made for 4/4). Quick:
        # the beat finder's listening is saved; taps and set downbeats are kept.
        if changed and not compound and track.beats and track.beat_version >= 2 and self._beat_job is None:  # one running recounts when done
            self._find_beat("Counting the bars in the new time signature…")

    def _play_beat_toggled(self, on):
        """The Beat menu's "Play the beat" and the mixer's Metronome are the same switch."""
        self._play_beat = on
        box = self.mixer_panel.metro_box
        if box.isChecked() != on:
            box.blockSignals(True)
            box.setChecked(on)
            box.blockSignals(False)
        if on and not self.project.beats:
            self._status("Metronome: find the beat first (Beat button), then it clicks along.", 6000)
        self._apply_clicks()

    def _beat_button(self):
        if not self._audio_ready or self.engine.original is None:
            QMessageBox.information(self, "Beat", "Open a song or video first.")
            return
        if self._tool_blocked("rhythm", "The rhythm finder"):
            return
        track = self.project
        if not track.beats:
            if getattr(self, "_beat_failed", None) == self._load_token:
                # The beat finder couldn't find one in this track: the tap box opens, rather than a message saying
                # to tap with nowhere to tap (owner, 19 Nov: Peace on a fresh Windows 10 laptop).
                self._status("No beat found in this track: tap along where the beat is clear.", 6000)
                self._tap_tempo()
            elif self._beat_job is None:
                self._find_beat()  # found by itself; the player's taps and beat 1s then correct it
            else:
                self._status("Still finding the beat… You can tap it in now.", 6000)
                self._tap_tempo()
            return
        # The music plays while this is open, so the beats can be heard.
        was_playing = self.engine.playing
        if not was_playing:
            if track.loop_start is None and self.engine.position_seconds < 0.5:
                self._start_listening()
            else:
                self.app.pause_others(self)
                self.engine.play()
        if self._beat_dialog is not None:
            self._beat_dialog.raise_()
            return
        dialog = BeatSettingsDialog(track, self, self._play_beat)
        dialog.play_beat.toggled.connect(self._play_beat_toggled)
        dialog.scaleChosen.connect(self._scale_tempo)
        # Not modal: playing, looping, the speed and the mixer all still work while it is open.
        dialog.setModal(False)
        self._beat_dialog = dialog
        # What was chosen runs once the box has closed, not inside its own signal (a tapping box opens from here).
        dialog.finished.connect(lambda result: QTimer.singleShot(0, lambda: self._beat_settings_done(dialog, result, was_playing)))
        dialog.show()

    def _beat_settings_done(self, dialog, result, was_playing):
        self._beat_dialog = None
        track = self.project
        accepted = result == QDialog.DialogCode.Accepted
        if not was_playing and not (accepted and dialog.action in (BeatSettingsDialog.PICK_DOWNBEAT, BeatSettingsDialog.TAP)):
            self.engine.pause()
        if not accepted:
            return
        track.per_bar, track.compound = dialog.meter()
        if dialog.action == BeatSettingsDialog.PICK_DOWNBEAT:
            self._ask_downbeat(was_playing)
        elif dialog.action == BeatSettingsDialog.TAP:
            self._tap_tempo()
        elif dialog.action == BeatSettingsDialog.REDETECT:
            # Found again from scratch: the player's taps and beat 1s go too, and any ½× or 2×.
            track.tempo_scale = 1.0
            track.beat_anchors, track.beat_fixed, track.beat_replaced, track.downbeat_marks, track.beat_unsure, track.bar_restarts, track.meter_marks = [], [], [], [], [], [], []
            self._set_beat(None, None, True)
            self._find_beat()
        elif dialog.action == BeatSettingsDialog.REMOVE:
            track.tempo_scale = 1.0
            track.beat_anchors, track.beat_fixed, track.beat_replaced, track.downbeat_marks, track.beat_unsure, track.bar_restarts, track.meter_marks = [], [], [], [], [], [], []
            self._set_beat(None, None, True)
        self._sync_grid()
        self._schedule_persist()

    def _pick_downbeats(self):
        """Click as many downbeats on the waveform as you like; the bar lines follow as you go."""
        track = self.project
        saved = (track.downbeat, [dict(section) for section in track.sections] if track.sections else track.sections,
                 list(track.downbeat_marks or []), list(track.beat_fixed or []))
        self._click_series = []
        panel = DownbeatClicksDialog(self)
        panel.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self._click_panel = panel

        def finished(result):
            self._click_series = None
            self._click_panel = None
            self.wave.stop_downbeat_pick()
            if result != QDialog.DialogCode.Accepted:
                track.downbeat, track.sections, track.downbeat_marks, track.beat_fixed = saved
                self._sync_grid()
                self._schedule_persist()
        panel.finished.connect(finished)
        self.wave.start_downbeat_pick(series=True)
        panel.show()
        corner = self.frameGeometry().topRight()
        panel.move(corner.x() - panel.width() - 40, corner.y() + 90)

    def _beat_clicks_stopped(self):
        """A drag while beats were being clicked on the waveform: the clicking stops, the drag makes a selection."""
        self._beat_clicks = None
        if getattr(self, "_click_panel", None) is not None:
            self._click_panel.reject()
        self._status("Stopped clicking beats: the drag makes a selection.", 5000)

    def _downbeat_clicked(self, seconds):
        if self._beat_clicks is not None:
            self._beat_clicks.append(seconds)
            if len(self._beat_clicks) >= 2:
                clicks, self._beat_clicks = sorted(self._beat_clicks), None
                self.wave.stop_downbeat_pick()
                self._follow_beat(clicks)
            else:
                self._status("Now click the next beat.")
            return
        if self._click_series is None:
            self._set_downbeat_near(seconds)
            return
        self._click_series.append(seconds)
        self._click_panel.set_count(len(self._click_series))
        self._set_downbeat_near(self._agreed_downbeat(self._click_series))

    def _agreed_downbeat(self, times):
        """The beat where most of these clicks or taps say a bar starts; on a tie, the latest one wins."""
        track = self.project
        beats = track.beats

        def nearest(seconds):
            index = bisect.bisect_left(beats, seconds)
            return min((i for i in (index - 1, index) if 0 <= i < len(beats)), key=lambda i: abs(beats[i] - seconds))
        votes = {}
        for seconds in times:
            # Every click or tap in one go counts together (the beat 1s it sets are what divide the bars).
            index = nearest(seconds)
            votes.setdefault(index % track.per_bar, []).append(index)
        # ``votes`` keeps the order of first appearance, so compare the latest vote too.
        best = max(votes.values(), key=lambda indexes: (len(indexes), max(times.index(t) for t in times if nearest(t) in indexes)))
        # Beat 1 from the earliest of the agreeing clicks on, so the whole clicked stretch counts the same way.
        return beats[min(best)]

    def _set_downbeat_near(self, seconds):
        """Beat 1 here: bars count from this beat on, until the next beat 1 the player set."""
        track = self.project
        if not track.beats:
            return
        beats = track.beats
        index = min(range(len(beats)), key=lambda i: abs(beats[i] - seconds))
        here = beats[index]
        # A new beat 1 replaces any the player set within two bars of it (taps refining the same place).
        span = 2 * track.per_bar * (60.0 / (track.bpm or 120.0))
        track.downbeat_marks = sorted([t for t in track.downbeat_marks or [] if abs(t - here) > span] + [here])
        # That beat stays where it is when the beat is found again.
        gap = 60.0 / (track.bpm or 120.0)
        track.beat_fixed = sorted([t for t in track.beat_fixed or [] if abs(t - here) > 0.3 * gap] + [here])
        track.beats = beats = self._fit_bars()
        track.sections = self._sections_from_marks(beats, track.downbeat)
        self._sync_grid()
        self._schedule_persist()

    def _set_downbeat_at(self, seconds):
        """Beat 1 exactly here (a note picked on the score). Beat 1 is always on a beat: when the beats found are
        off from it (half a beat, owner 15 Nov: Melissa Aldana's bass came out on the "and"), the beat is found again
        through it as if tapped there, which moves that whole stretch onto it."""
        track = self.project
        beats = track.beats or []
        if not beats:
            return
        array = np.asarray(beats)
        index = int(np.argmin(np.abs(array - seconds)))
        near = array[max(0, index - 4):index + 5]
        gap = float(np.median(np.diff(near))) if len(near) > 1 else 60.0 / (track.bpm or 120.0)
        if abs(beats[index] - seconds) <= 0.2 * gap:
            self._set_downbeat_near(beats[index])  # already on a beat found
            return
        # Taken as the player's own beats (beat 1 and the next two), and beat 1 held there.
        taps = [seconds, seconds + gap, seconds + 2 * gap]
        track.beat_anchors = sorted([t for t in track.beat_anchors or [] if not seconds - 2 * gap <= t <= seconds + 4 * gap] + taps)
        track.beat_fixed = sorted([t for t in track.beat_fixed or [] if abs(t - seconds) > 0.6 * gap] + [seconds])
        span = 2 * track.per_bar * gap
        track.downbeat_marks = sorted([t for t in track.downbeat_marks or [] if abs(t - seconds) > span] + [seconds])
        # Shown at once (the stretch's beats moved onto the note); the beat found again follows in a moment.
        shift = seconds - beats[index]
        track.beats = [t + shift for t in beats]
        track.sections = self._sections_from_marks(track.beats, track.downbeat)
        self._sync_grid()
        self._schedule_persist()
        self._find_beat("Finding the beat again from your beat 1…")

    def _ask_downbeat(self, was_playing=True):
        """Tap beat 1 while the music plays (no click: it gets in the way), so bar lines start in the right place."""
        track = self.project
        if not track.beats:
            return
        self.engine.set_clicks(None)
        if not self.engine.playing:
            self._start_listening()
        saved = (track.downbeat, [dict(section) for section in track.sections] if track.sections else track.sections,
                 list(track.downbeat_marks or []), list(track.beat_fixed or []))
        dialog = DownbeatTapDialog(self, position=lambda: self.engine.heard_seconds,
                                   tapped=lambda taps: self._set_downbeat_near(self._agreed_downbeat(taps)))
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        self._apply_clicks()
        if not was_playing:
            self.engine.pause()
        if not accepted or len(dialog.taps) < 2:
            track.downbeat, track.sections, track.downbeat_marks, track.beat_fixed = saved
            self._sync_grid()
            self._schedule_persist()
            return
        self._set_downbeat_near(self._agreed_downbeat(dialog.positions))
        self._status("Downbeat set from your taps.")

    def _start_listening(self):
        """Play from the selection, or the middle of the track."""
        track = self.project
        start = track.loop_start if track.loop_start is not None else self.engine.duration_seconds / 2
        self.engine.seek(start)
        if self.is_video:
            self.video.seek(start)
        self.app.pause_others(self)
        self.engine.play()

    def _push_past_waveform(self, distance):
        """The video's divider dragged on down with the waveform already shut: the score shuts too, by as much
        (owner, 19 Nov). The other way, the score's divider dragged up past a shut waveform shrinks the video by
        itself, as the splitter gives up the room."""
        dock = self.notes_dock
        if not dock.isVisible() or dock.isFloating() or dock.height() <= 0:
            return
        self.resizeDocks([dock], [max(0, dock.height() - int(distance))], Qt.Orientation.Vertical)

    def _tap_tempo(self):
        self._give_beat()

    # ----- the beat, given by the player and followed through the music ------
    def _give_beat(self, around=None):
        """Tap along where the beat is clear (or click two beats); it is followed forwards and backwards from there."""
        if not self._audio_ready or self.engine.original is None:
            return
        if self._tap_dialog is not None:
            self._tap_dialog.raise_()
            return
        if around is not None:
            self.engine.seek(max(0.0, around - 1.0))
            if self.is_video:
                self.video.seek(max(0.0, around - 1.0))
            self.app.pause_others(self)
            self.engine.play()
        elif not self.engine.playing:
            self._start_listening()
        dialog = self._tap_dialog = TapDialog(self, position=lambda: self.engine.heard_seconds)
        dialog.setWindowModality(Qt.WindowModality.NonModal)  # the waveform can still be clicked to move somewhere clearer

        def finished(result):
            self._tap_dialog = None
            if result == QDialog.DialogCode.Accepted and len(dialog.positions) >= 2:
                self._follow_beat(dialog.beat_times())
            elif result == TapDialog.CLICK_TWO:
                self._beat_clicks = []
                self.wave.start_downbeat_pick(series=True)
                self._announce("Click two neighbouring beats on the waveform, where the beat is clear.")
        dialog.finished.connect(finished)
        dialog.show()

    def _scale_tempo(self, factor):
        """½× or 2× in the Beat window (owner, 18 Nov): the beat found halved or doubled, kept from now on."""
        track = self.project
        if not track.beats or self._beat_job is not None:
            self._status("Still finding the beat… try again in a moment.", 4000)
            return
        track.tempo_scale = max(0.25, min(4.0, (track.tempo_scale or 1.0) * factor))
        self._find_beat("Halving the tempo…" if factor < 1 else "Doubling the tempo…")

    def _region_at(self, seconds):
        """The stretch with beats that holds this moment, or None."""
        return next((s for s in self.project.sections or [] if s["start"] <= seconds <= s["end"]), None)

    def _follow_beat(self, taps):
        """The player's taps (or two clicked beats): the beat is found again through them, the rest kept as heard."""
        if len(taps) < 2:
            return
        track = self.project
        lo, hi = min(taps), max(taps)
        gap = (hi - lo) / max(1, len(taps) - 1)
        # New taps replace earlier ones close by; others elsewhere stay. Taps give the tempo: no more ½× or 2×.
        track.tempo_scale = 1.0
        track.beat_anchors = sorted([t for t in track.beat_anchors or [] if not lo - 2 * gap <= t <= hi + 2 * gap] + list(taps))
        self._find_beat(f"Following the beat through your taps at {format_time(lo)}…")

    def _find_beat(self, message="Finding the beat…", source=None):
        """The whole track's beat, from the trained beat finder and the player's own beats; quick once listened to.
        ``source``: another recording of the track to listen to (Hip hop: the backing track, without the rap)."""
        if not self._audio_ready or self.engine.original is None:
            return
        track = self.project
        self._activity("beat", message)
        token = self._load_token
        source = source or (self._backing_path() if track.beat_source == "backing" else None)
        pcm = str(source or self.engine.original.filename)
        key = self.app.cache.key(track.media_path, "beatnet1" + ("-backing" if source else ""))
        saved = str(self.app.cache.root / (key + ".npy"))
        counted_in = track.per_bar  # a time signature chosen while this runs counts the bars again after it

        def done(success, result):
            self._activity("beat")
            self._beat_job = None
            if token != self._load_token:
                return
            if not success or len(result.get("beats", [])) < 4:
                self.project.beat_version = 2  # tried with the new finder: don't try again on every opening
                self._beat_failed = token  # the Beat button now opens the tap box
                self._status("Couldn't find a beat in this track. Tap along where it's clear (Beat).")
                return
            if os.path.isfile(saved) and self.app.cache._index.get(key) is None:
                self.app.cache.adopt(key, saved, track.media_path, max_age=31 * 24 * 3600)
            self._beat_found(result)
            if track.per_bar != counted_in and not track.compound:
                QTimer.singleShot(0, lambda: self._find_beat("Counting the bars in the new time signature…"))
        # Classical beat finding (Analyze): the found notes help place beat 1 (where nothing starts on a beat, the next
        # is likelier beat 1) and the count may start again after a hold. Off, the beat is found as before.
        onsets = ([float(n[0]) for n in self.notes_panel.notes if len(n) > 3 and n[3] >= 0.4]
                  if track.classical or track.experimental_beat else None)
        # Experimental beat finding (Analyze, a test setting): the notes' harmony too (chords change at bar lines).
        notes = ([[float(n[0]), float(n[1]), int(n[2]), float(n[3])] for n in self.notes_panel.notes if len(n) > 3]
                 if track.experimental_beat else None)
        self._beat_job = self.app.analysis.request("track_beat", (pcm, track.per_bar, list(track.beat_anchors or []), saved, list(track.beat_fixed or []),
                                                                         [list(span) for span in track.beat_replaced or []], onsets or None, bool(track.classical),
                                                                          notes or None, bool(track.experimental_beat)),
                                                   lambda success, result: (done(success, result), self._run_after_beat(token),
                                                                            QTimer.singleShot(0, self._continue_analysis)))

    def _run_after_beat(self, token):
        """What was waiting for the beat (a selection's notes and split) goes ahead, found or not."""
        waiting, self._after_beat = getattr(self, "_after_beat", None), None
        if waiting is not None and token == self._load_token:
            waiting()

    # ----- iReal Pro charts (owner, 20 Nov) ----------------------------------------------------------------------------
    def _bar_times(self):
        track = self.project
        beats = track.beats or []
        bars = bar_indexes(beats, track.per_bar, track.downbeat, track.sections)
        return [beats[i] for i in sorted(bars) if 0 <= i < len(beats)]

    def _load_ireal(self, file_only=False):
        """Tools > Add an iReal Pro Chart… (or Analyze): a page or file with iReal Pro links (a playlist exported from iReal Pro); the
        tune is chosen (the one named like the track first), lined up with the bars found, and its chords shown."""
        from src.features import ireal
        if not self._audio_ready or not self.project.beats:
            QMessageBox.information(self, "iReal Pro chart", "Open a track and find its beat first (Beat): the chart is lined up with the bars.")
            return
        library = None if file_only else self._ireal_library()
        if library:
            # From the library loaded once (owner, 25 Nov: "It shouldn't prompt you to open a file on the computer"),
            # found by searching its titles (owner, 25 Nov: "an option to manually match the tune to a list of titles in
            # irealpro, by searching for the title"); a file can still be opened instead.
            from src.ui import ireal_search
            name = Path(self.project.media_path).stem if self.project.media_path else ""
            chart = ireal_search.choose(self, library, name)
            if chart is None:
                return
            if chart != ireal_search.ANOTHER_FILE:
                self.project.ireal = {"title": chart["title"], "raw": "irealb://" + chart["raw"]}
                self._match_ireal()
                return
        path, _ = QFileDialog.getOpenFileName(self, "Load iReal Pro chart", self.settings.value("ireal/folder", str(Path.home() / "Downloads"), type=str),
                                              "iReal Pro charts (*.html *.htm *.txt);;All files (*)")
        if not path:
            return
        self.settings.setValue("ireal/folder", str(Path(path).parent))
        try:
            songs = ireal.songs_in(Path(path).read_text(encoding="utf-8", errors="replace"))
        except OSError as error:
            QMessageBox.warning(self, "iReal Pro chart", f"Couldn't read it: {error}")
            return
        if not songs:
            QMessageBox.information(self, "iReal Pro chart", "No iReal Pro charts in that file. In iReal Pro, share a playlist or a song "
                                    "(as HTML or a link) and choose the file it makes.")
            return
        import difflib
        name = Path(self.project.media_path).stem.lower() if self.project.media_path else ""
        ranked = sorted(songs, key=lambda s: -difflib.SequenceMatcher(None, s.title.lower(), name).ratio()
                        - (0.5 if s.title.lower() in name else 0))
        titles = [f"{s.title}  ({s.composer})" if s.composer else s.title for s in ranked]
        chosen, ok = QInputDialog.getItem(self, "iReal Pro chart", f"{len(songs)} charts. Which tune is this track?", titles, 0, False)
        if not ok:
            return
        song = ranked[titles.index(chosen)]
        self.project.ireal = {"title": song.title, "raw": "irealb://" + song.raw}
        self._match_ireal()

    def _ireal_library(self):
        """The player's iReal Pro library (loaded once from a backup), kept while the app runs."""
        from src.features import ireal_library
        cached = getattr(self.app, "_ireal_library", None)
        if cached is None:
            cached = self.app._ireal_library = ireal_library.load()
        return cached

    def _load_ireal_library(self):
        """Tools > Load an iReal Pro Library…: a backup or playlist page from iReal Pro, read once and kept (owner, 25 Nov:
        "There should be a means to upload an irealpro library backup and have it indexed"). With a library already
        there it can be updated (new and changed charts added) or replaced (owner: "you should be able to update")."""
        from src.features import ireal_library
        existing = self._ireal_library()
        mode = "replace"
        if existing:
            box = QMessageBox(QMessageBox.Icon.Question, "iReal Pro library",
                              f"Your library has {ireal_library.tune_count(existing)} tunes. Add the charts from another backup or "
                              "playlist to it (new tunes added, changed ones updated), or replace it?", parent=self)
            update = box.addButton("Update it", QMessageBox.ButtonRole.AcceptRole)
            replace = box.addButton("Replace it", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() not in (update, replace):
                return
            mode = "update" if box.clickedButton() is update else "replace"
        path, _ = QFileDialog.getOpenFileName(self, "Load iReal Pro library", self.settings.value("ireal/folder", str(Path.home() / "Downloads"), type=str),
                                              "iReal Pro backup or playlist (*.html *.htm *.txt);;All files (*)")
        if not path:
            return
        self.settings.setValue("ireal/folder", str(Path(path).parent))
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            charts = ireal_library.index(Path(path).read_text(encoding="utf-8", errors="replace"))
            added = len(charts)
            if charts and mode == "update":
                before = ireal_library.tune_count(existing)
                charts = ireal_library.merged(existing, charts)
                added = ireal_library.tune_count(charts) - before
            if charts:
                ireal_library.save(charts)
        except OSError as error:
            charts = None
            QMessageBox.warning(self, "iReal Pro library", f"Couldn't read it: {error}")
        finally:
            QApplication.restoreOverrideCursor()
        if charts is None:
            return
        if not charts:
            QMessageBox.information(self, "iReal Pro library", "No iReal Pro charts in that file. In iReal Pro, make a backup "
                                    "(Settings, Backup) or share a playlist as HTML, and choose the file it makes.")
            return
        self.app._ireal_library = charts
        news = f"{added} new tunes added. " if mode == "update" else ""
        QMessageBox.information(self, "iReal Pro library", f"{news}{ireal_library.tune_count(charts)} tunes ({len(charts)} charts) "
                                "are in your library now. When a track's name matches one, SlowDreamer offers its chart.")
        self._offered_ireal = None
        self._offer_ireal()

    def _offer_ireal(self):
        """When the track's name matches a tune in the library (same, very like it, or many of the same words) and it
        has bars to line a chart up with: "Do you want to match this to the iReal Pro chart called …?" Once per track."""
        track = self.project
        if (not self._audio_ready or not track.beats or track.ireal or not track.media_path
                or getattr(self, "_offered_ireal", None) == track.media_path):
            return
        if self._notes_still_coming():
            return  # asked once every note is found (owner, 2 Dec 2026): _ireal_notes_done
        asked = self.settings.value("ireal/asked", [], type=list) or []
        if track.media_path in asked:
            return
        library = self._ireal_library()
        if not library:
            return
        from src.features import ireal_library
        found = ireal_library.matches(library, Path(track.media_path).stem, limit=1)
        self._offered_ireal = track.media_path
        if not found:
            return
        chart = found[0][1]
        self.settings.setValue("ireal/asked", (asked + [track.media_path])[-500:])
        box = QMessageBox(QMessageBox.Icon.Question, "iReal Pro chart",
                          f"Do you want to match this to the iReal Pro chart called “{chart['title']}”?", parent=self)
        yes = box.addButton(QMessageBox.StandardButton.Yes)
        other = box.addButton("Choose another…", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.No)
        box.exec()
        if self.project is not track:
            return
        if box.clickedButton() is other:
            # The wrong tune offered: search the library for the right one.
            from src.ui import ireal_search
            chart = ireal_search.choose(self, library, Path(track.media_path).stem)
            if chart is None or chart == ireal_search.ANOTHER_FILE:
                if chart == ireal_search.ANOTHER_FILE:
                    self._load_ireal(file_only=True)
                return
        elif box.clickedButton() is not yes:
            return
        track.ireal = {"title": chart["title"], "raw": "irealb://" + chart["raw"]}
        self._match_ireal()

    def _steady_bar(self, bar_times):
        """The bar where the beat steps in after an out-of-time intro (an unsure stretch at the start), else None."""
        beats = self.project.beats or []
        if not beats or not bar_times:
            return None
        opening = [span for span in self.project.beat_unsure or [] if span[0] <= beats[0] + 2.0]
        if not opening:
            return None
        end = max(span[1] for span in opening)
        return next((j for j, t in enumerate(bar_times) if t >= end - 0.25), None)

    def _ireal_song(self):
        from src.features import ireal
        info = self.project.ireal or {}
        songs = ireal.songs_in(info.get("raw", "")) if info.get("raw") else []
        return songs[0] if songs else None

    def _match_ireal(self):
        """Line the chart up with the bars and the chords found (where the tune starts, which key)."""
        from src.features import ireal
        song = self._ireal_song()
        bar_times = self._bar_times()
        if song is None or not bar_times:
            return
        if self._notes_still_coming():
            # Lined up with every chord, so only once all the notes are found (owner, 2 Dec 2026: "it offered to place
            # the ireal chart before it found all the notes").
            self.project.ireal.update({"first": None, "waiting": True})
            self._schedule_persist()
            self._place_ireal()
            self._status(f"iReal Pro: {song.title} will be lined up once all the notes are found.", 10000)
            return
        self.project.ireal.pop("waiting", None)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            found = self.notes_panel.staff.chord_symbols(wait=True)
            first, semitones, fit, clear = ireal.match(song.chorus(), found, bar_times, steady_from=self._steady_bar(bar_times))
        finally:
            QApplication.restoreOverrideCursor()
        if not clear:
            # No place stands out (another tune, or too few chords found yet). The player chose this chart, so offer the
            # best guess to check by eye (owner's Countdown, 23 Nov: two chords a bar at 345 BPM with only sax and bass;
            # the guess had the form and key right, but the fit was too low to be sure).
            # The player shows where it starts (owner, 2 Dec 2026: "if it can't find a positive match it should ask
            # the player 'right click on the first measure of the progression'").
            box = QMessageBox(QMessageBox.Icon.Question, "iReal Pro chart",
                              f"Couldn't find where {song.title} starts in this recording.\n\nRight-click the first bar "
                              "of the progression, on the score or the waveform, and the chart goes there.", parent=self)
            pick = box.addButton("Right-click the first bar", QMessageBox.ButtonRole.AcceptRole)
            guess = box.addButton(f"Use the best guess (bar {first + 1})", QMessageBox.ButtonRole.ActionRole)
            box.addButton("Don't place it", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(pick)
            box.exec()
            if box.clickedButton() is not guess:
                self.project.ireal.update({"first": None})
                self._schedule_persist()
                self._place_ireal()
                if box.clickedButton() is pick:
                    self._start_ireal_pick()
                return
        if self.project.ireal.get("key_chosen"):
            semitones = int(self.project.ireal.get("semitones", 0))  # the key the player chose stays
        self.project.ireal.update({"first": first, "semitones": semitones, "fit": round(fit, 2)})
        # The chart's key sets the key signature the first time it's placed (owner, 25 Nov: "the irealpro key should
        # set the initial key signature"); a key chosen afterwards stays.
        signature = ireal.key_signature(song.key, semitones)
        if signature is not None and not self.project.ireal.get("key_set"):
            self.project.ireal["key_set"] = True
            box = self.notes_panel.key_box
            box.setCurrentIndex(max(0, box.findData(signature)))
        self._schedule_persist()
        self._place_ireal()
        moved = f", moved {semitones if semitones <= 6 else semitones - 12:+d} semitones to the recording's key" if semitones else ""
        start = f"from bar {first + 1}" + (" (the bars before are an intro)" if first else "")
        self._status(f"iReal Pro: {song.title} lined up {start}{moved}. It matches the chords found {round(fit * 100)}%.", 12000)
        if not found:
            self._status(f"iReal Pro: {song.title} placed from bar {first + 1}; no chords were found yet to line it up with, "
                         "so check where it starts.", 12000)

    def _notes_still_coming(self):
        """Notes are being found for the score and aren't all in yet."""
        key = getattr(self, "_notes_key", None)
        analysis = self.app.analysis
        return analysis.enabled and bool(key) and key in analysis.tracks and not analysis.is_done(key)

    def _ireal_notes_done(self):
        """Every note is found: a chart waiting is lined up now, or a library chart named like the track is offered."""
        info = self.project.ireal
        if info and info.get("waiting"):
            QTimer.singleShot(300, self._match_ireal)
        elif not info:
            QTimer.singleShot(300, self._offer_ireal)

    def _start_ireal_pick(self):
        """The next right-click on the score or waveform starts the chart at that bar (owner, 2 Dec 2026)."""
        if self._ireal_song() is None:
            return
        self._set_ireal_picking(True)
        self._status("iReal Pro: click the first bar of the progression, on the score or the waveform (Esc to stop).", 60000)
        self._announce("Click the first bar of the progression")

    def _set_ireal_picking(self, on):
        """While picking, a plain click (or right-click) on the score or waveform picks the bar instead of playing
        it (owner, 3 Dec 2026: a click selected and played the beat, so the bar couldn't be picked)."""
        self._ireal_picking = bool(on)
        pick = self._ireal_pick_at if on else None
        panel = self.notes_panel
        panel.staff.picking = pick
        for sheet in panel.part_area.sheets.values():
            sheet.picking = pick
        self.wave.picking = pick
        cursor = Qt.CursorShape.CrossCursor
        for view in [panel.staff, self.wave] + list(panel.part_area.sheets.values()):
            if on:
                view.setCursor(cursor)
            else:
                view.unsetCursor()

    def _ireal_pick_at(self, seconds):
        """The chart from the bar right-clicked, in the key that fits there best."""
        from src.features import ireal
        self._set_ireal_picking(False)
        song = self._ireal_song()
        bar_times = self._bar_times()
        if song is None or not bar_times:
            return
        length = (bar_times[-1] - bar_times[0]) / max(1, len(bar_times) - 1)
        first = max([j for j, t in enumerate(bar_times) if t <= seconds + 0.15 * length] or [0])
        found = self.notes_panel.staff.chord_symbols(wait=True)
        semitones, fit = ireal.key_from(song.chorus(), found, bar_times, first)
        if self.project.ireal.get("key_chosen"):
            semitones = int(self.project.ireal.get("semitones", 0))  # the key the player chose stays
        self.project.ireal.pop("waiting", None)
        self.project.ireal.update({"first": first, "semitones": semitones, "fit": round(fit, 2), "picked": True})
        signature = ireal.key_signature(song.key, semitones)
        if signature is not None and not self.project.ireal.get("key_set"):
            self.project.ireal["key_set"] = True
            box = self.notes_panel.key_box
            box.setCurrentIndex(max(0, box.findData(signature)))
        self._schedule_persist()
        self._place_ireal()
        moved = f", moved {semitones if semitones <= 6 else semitones - 12:+d} semitones" if semitones else ""
        self._status(f"iReal Pro: {song.title} starts at bar {first + 1}{moved}.", 10000)

    def _relocate_ireal(self):
        """Notation options > Relocate iReal Pro chart."""
        if self._ireal_song() is None:
            QMessageBox.information(self, "iReal Pro chart", "There's no iReal Pro chart on this track yet (Tools > Add an iReal Pro Chart…).")
            return
        self._start_ireal_pick()

    def _choose_ireal_key(self):
        """Notation options > Chart key: the key the recording is in (before any pitch change). The chart moves there,
        and the Pitch box then moves it with the music (owner, 4 Dec 2026)."""
        from src.features import ireal
        song = self._ireal_song()
        info = self.project.ireal
        if song is None or not info:
            QMessageBox.information(self, "iReal Pro chart", "There's no iReal Pro chart on this track yet (Tools > Add an iReal Pro Chart…).")
            return
        tonic, minor = ireal.key_tonic(song.key)
        if tonic is None:
            tonic, minor = 0, False
        names = ireal.MINOR_NAMES if minor else ireal.MAJOR_NAMES
        mode = " minor" if minor else ""
        items = [name + mode for name in names]
        now = (tonic + int(info.get("semitones", 0))) % 12
        chart_key = names[tonic] + mode
        choice, ok = QInputDialog.getItem(
            self, "iReal Pro chart key",
            f"The chart is written in {chart_key}.\nWhat key is the recording in (with the Pitch box at 0)?",
            items, now, False)
        if not ok or choice not in items:
            return
        semitones = (items.index(choice) - tonic) % 12
        info.update({"semitones": semitones, "key_chosen": True})
        signature = ireal.key_signature(song.key, semitones)
        if signature is not None:
            box = self.notes_panel.key_box
            box.setCurrentIndex(max(0, box.findData(signature)))
        self._schedule_persist()
        self._place_ireal()
        shift = round(self.engine.pitch_semitones)
        heard = names[(tonic + semitones + shift) % 12] + mode
        after = f"; with the pitch at {shift:+d} it reads {heard}" if shift else ""
        self._status(f"iReal Pro: {song.title} is now in {choice}{after}.", 10000)

    def _delete_ireal(self):
        """Notation options > Delete iReal Pro chart (it asks first)."""
        song = self._ireal_song()
        if song is None:
            return
        if QMessageBox.question(self, "iReal Pro chart", f"Delete the iReal Pro chart {song.title} from this track?") \
                != QMessageBox.StandardButton.Yes:
            return
        self._set_ireal_picking(False)
        self.project.ireal = None
        self._offered_ireal = self.project.media_path  # not offered again straight away
        self._schedule_persist()
        self._place_ireal()
        self._status(f"iReal Pro chart {song.title} deleted.", 6000)

    def _place_ireal(self):
        """The chart's chords at the bars (again whenever the beat changes)."""
        from src.features import ireal
        staff = self.notes_panel.staff
        info = self.project.ireal
        self.notes_panel.set_ireal_loaded(bool(info and info.get("raw")))
        song = self._ireal_song() if info else None
        if song is None or info.get("first") is None:
            staff.ireal_chords = []
        else:
            flats = (self.notes_panel.staff.key or 0) <= 0
            staff.ireal_chords = ireal.place(song.chorus(), self._bar_times(), int(info["first"]), int(info.get("semitones", 0)), flats)
        staff.update()
        for sheet in self.notes_panel.part_area.sheets.values():
            sheet.ireal_chords = staff.ireal_chords
            sheet.update()

    def _keep_time(self, result):
        """Where the band plays across the beat or the bar and then lands back on the same pulse, it kept time all
        along (owner, 20 Nov, "Matrix"): wandering beats become even, and beat 1 moving and coming back is dropped.
        The player's own beats (taps, set beat 1s, dragged beats) are never moved. Not in classical mode, where holds
        and rubato are real."""
        from src.features.steady import bridge, drop_returning_restarts
        track = self.project
        keep = [a[0] if isinstance(a, (list, tuple)) else a for a in (track.beat_anchors or [])]
        keep += list(track.downbeat_marks or []) + [f[0] if isinstance(f, (list, tuple)) else f for f in (track.beat_fixed or [])]
        beats = list(result.get("beats", []))
        if len(beats) < 30:
            return result
        first_bar = beats[min(int(result.get("downbeat", 0) or 0), len(beats) - 1)]
        evened, _done = bridge(beats, keep)
        downbeat = int(np.argmin(np.abs(np.asarray(evened) - first_bar)))
        restarts = drop_returning_restarts(evened, downbeat, result.get("restarts", []), track.per_bar or 4)
        return {**result, "beats": evened, "downbeat": downbeat, "restarts": restarts}

    def _beat_found(self, result):
        """New beats for the whole track; bars count from each beat 1 the player set, else from the one heard."""
        track = self.project
        track.beat_unsure = [list(span) for span in result.get("unsure", [])]
        if (track.tempo_scale or 1.0) != 1.0:
            result = scale_result(result, track.tempo_scale, list(track.downbeat_marks or []) + list(track.beat_fixed or []))
        if not track.classical:
            result = self._keep_time(result)
        result = self._lead_in(result)
        beats = self._fit_bars(list(result["beats"]))
        track.bar_restarts = list(result.get("restarts", []))
        track.beat_version = 2
        self._set_beat(result["bpm"], beats, True, result.get("downbeat", 0), self._sections_from_marks(beats, result.get("downbeat", 0)))
        if self._beat_dialog is not None:
            self._beat_dialog.show_bpm(track.bpm)
        if not track.downbeat_marks:
            self._status(f"Beat found: about {result['bpm']:.0f} BPM. If beat 1 is wrong, right-click the real beat 1 and choose Set downbeat here.", 10000)

    def _lead_in(self, result):
        """Beats back to the first sound, so a pickup (or any sound before the first beat heard) can be selected and
        looped (owner, 1 Dec 2026). Up to a bar of them; the bar count is unchanged."""
        from src.features.beat_track import first_sound, lead_in
        beats = list(result.get("beats") or [])
        if len(beats) < 3:
            return result
        samples = getattr(self.engine, "original", None)
        beats, added = lead_in(beats, first_sound(samples, self.engine.sample_rate, beats[0]), self.project.per_bar or 4)
        if not added:
            return result
        result = dict(result)
        result["beats"] = beats
        result["downbeat"] = int(result.get("downbeat", 0)) + added
        return result

    def _per_bar_at(self, seconds):
        """Beats in a bar at this moment: the last time signature change at or before it, else the usual one."""
        found = self.project.per_bar
        for when, per_bar in sorted(self.project.meter_marks or []):
            if when <= seconds + 0.05:
                found = per_bar
        return found

    def _fit_bars(self, beats=None):
        """The beats fitted between the player's downbeats (owner, 15 Nov): a held chord loses the beats the beat
        finder counted through it and gets a fermata; whole bars that don't fit are left without bar lines.
        ``beats`` are new ones from the beat finder; without them the ones found last are fitted again."""
        track = self.project
        if beats is not None:
            self._heard_beats = list(beats)
        heard = self._heard_beats if self._heard_beats is not None else list(track.beats or [])
        if track.compound:
            track.fermatas, track.free_spans = [], []
            return heard
        fitted, fermatas, free = fit_between_marks(heard, track.downbeat_marks or [], self._per_bar_at,
                                                   [tuple(span) for span in track.beat_unsure or []])
        track.fermatas, track.free_spans = fermatas, [list(span) for span in free]
        return fitted

    def _sections_from_marks(self, beats, heard_downbeat):
        """Bars count from each beat 1: the player's (which hold until the next one the player set), and before
        the first of those, where the beat finder heard the count start again."""
        track = self.project
        if not beats:
            return None
        beats_array = np.asarray(beats)

        def nearest(t):
            return int(np.argmin(np.abs(beats_array - t)))
        marks = sorted(set(nearest(t) for t in track.downbeat_marks or []))
        heard = [nearest(t) for t in track.bar_restarts or []]
        first_mark = marks[0] if marks else len(beats)
        meter_marks = sorted(track.meter_marks or [])
        # Each beat 1 the player set also counts back in whole bars (owner, 15 Nov), over the guessed bar starts,
        # until something stops it: a pink stretch (beat unclear), a time signature change or an earlier beat 1.
        back = []
        for number, mark in enumerate(marks):
            at = beats[mark]
            limit = max([e for s_, e in track.beat_unsure or [] if e <= at]
                        + [e for s_, e in track.free_spans or [] if e <= at + 0.05]  # nor across beats left without bar lines
                        + [when for when, _per in meter_marks if when <= at + 0.05]  # one on the mark itself: no counting back
                        + ([beats[marks[number - 1]]] if number else []) + [beats[0] - 1.0])
            lowest = int(np.searchsorted(beats_array, limit - 1e-6))
            per = next((p for when, p in reversed(meter_marks) if when <= at + 0.05), None) or track.per_bar
            start = mark - per * ((mark - lowest) // per)
            heard = [i for i in heard if not lowest <= i <= mark]
            if start < mark:
                back.append(start)
        first_mark = min([first_mark] + back)
        starts = sorted(set([i for i in heard if i < first_mark] + marks + back))
        if not starts:
            return None  # one count through the whole track, from ``downbeat``

        def meter_at(t):
            """The time signature in force from a beat: the last change at or before it, else the usual one."""
            found = None
            for when, per_bar in meter_marks:
                if when <= t + 0.05:
                    found = per_bar
            return found
        sections = []
        if starts[0] > 0:
            sections.append({"start": beats[0] - 0.01, "end": beats[starts[0]] - 0.005, "bpm": track.bpm, "downbeat": heard_downbeat % track.per_bar})
        for number, index in enumerate(starts):
            last = starts[number + 1] - 1 if number + 1 < len(starts) else len(beats) - 1
            section = {"start": beats[index] - 0.004, "end": beats[last] + (0.01 if last == len(beats) - 1 else 0.004), "bpm": track.bpm, "downbeat": 0}
            per_bar = meter_at(beats[index])
            if per_bar and per_bar != track.per_bar:
                section["per_bar"] = per_bar
            sections.append(section)
        # Beats left without bar lines, where whole bars don't fit between two set downbeats: the bars before carry
        # on up to them, and the bars after count from the bar line they end on.
        for free_start, free_end in track.free_spans or []:
            split = []
            for section in sections:
                if section.get("free") or section["end"] <= free_start or section["start"] >= free_end - 0.01:
                    split.append(section)
                    continue
                if section["start"] < free_start - 0.01:
                    split.append(dict(section, end=free_start - 0.005))
                split.append(dict(section, start=max(section["start"], free_start - 0.004), end=free_end - 0.005, free=True))
                if section["end"] > free_end:
                    split.append(dict(section, start=free_end - 0.004, downbeat=0))
            sections = split
        return sections

    def _unfollowed_spans(self):
        """Stretches where the beat is only a guess (pink): the beat finder hardly heard a beat there."""
        return [tuple(span) for span in self.project.beat_unsure or []]

    def _tab_string_chosen(self, part, start, midi, string):
        """A tab number dragged to another string: kept with the track (saved in the project file)."""
        self._remember_edit("moving a tab number")
        track = self.project
        midi -= self.notes_panel.transpose if part is None else 0
        kept = [c for c in track.tab_strings or [] if not (c[2] == part and abs(c[0] - start) < 0.0005 and c[1] == midi)]
        track.tab_strings = kept + [[round(start, 3), midi, part, string]]
        self.notes_panel.set_tab_strings(track.tab_strings)
        self._schedule_persist()

    UNDO_FIELDS = ("deleted_notes", "single_notes", "tab_strings", "quantize_spans", "key_changes")

    def _remember_edit(self, what):
        """Keep the score's edits as they are now, so Ctrl+Z can put them back (a user, 24 Nov 2026: "an undo
        function when adjusting/removing notes")."""
        import copy
        track = self.project
        kept = [entry for entry in self._note_undo if entry[0] is track][-49:]
        self._note_undo = kept + [(track, what, {name: copy.deepcopy(getattr(track, name, None)) for name in self.UNDO_FIELDS})]

    def can_undo_edit(self):
        return bool(self._note_undo) and self._note_undo[-1][0] is self.project

    def _undo(self):
        """Ctrl+Z: the last change to the notes on this track, else the video's last zoom."""
        if not self.can_undo_edit():
            self._note_undo = []
            self.video.view.undo_zoom()
            return
        track, what, saved = self._note_undo.pop()
        for name, value in saved.items():
            setattr(track, name, value)
        panel = self.notes_panel
        for sheet in [panel.staff] + list(panel.part_area.sheets.values()):
            sheet.selected_notes = set()
        panel.set_deleted(track.deleted_notes or [])
        panel.set_tab_strings(track.tab_strings or [])
        self.mixer_panel.single_parts = {s.get("part") for s in track.single_notes or [] if s.get("whole")}
        panel.set_single_notes(track.single_notes or [])
        panel.set_quantize_spans(track.quantize_spans)
        self._sync_grid()
        self._refresh_part_notes()
        self._schedule_persist()
        self._status(f"Undone: {what}")

    def _delete_notes(self, sheet, part):
        """The red notes go from the score (or that instrument's staff) and stay gone for this track."""
        self._remember_edit("deleting notes")
        track = self.project
        offset = self.notes_panel.transpose if part is None else 0
        track.deleted_notes = list(track.deleted_notes or []) + [[start, midi - offset, part] for start, midi in sheet.selected_notes]
        sheet.selected_notes = set()
        self.notes_panel.set_deleted(track.deleted_notes)
        self._refresh_part_notes()
        self._schedule_persist()

    def _single_note(self, part, on, whole=False):
        """Single note (owner, 15 Nov): only the likeliest note at each moment, for an instrument that plays one at
        a time (``whole``), or in the selection (an instrument's or the main score's). Nothing is deleted."""
        track = self.project
        self._remember_edit("single note")
        spans = list(track.single_notes or [])
        if whole:
            spans = [s for s in spans if not (s.get("part") == part and s.get("whole"))]
            if on:
                spans.append({"start": 0.0, "end": 1e12, "part": part, "whole": True})
        else:
            start, end = track.loop_start, track.loop_end
            if start is None or end is None:
                return
            kept = []
            for span in spans:
                if span.get("part") != part or span.get("whole") or span["end"] <= start or span["start"] >= end:
                    kept.append(span)
                    continue
                if span["start"] < start:
                    kept.append({**span, "end": start})
                if span["end"] > end:
                    kept.append({**span, "start": end})
            if on:
                kept.append({"start": start, "end": end, "part": part})
            spans = sorted(kept, key=lambda s: (s.get("part") or "", s["start"]))
        track.single_notes = spans
        self.mixer_panel.single_parts = {s.get("part") for s in spans if s.get("whole")}
        self.notes_panel.set_single_notes(spans)
        self._refresh_part_notes()
        self._schedule_persist()

    def _single_in_selection(self, part):
        """Is the whole selection one note at a time on this instrument (None: the main score)?"""
        track = self.project
        spans = [s for s in track.single_notes or [] if s.get("part") == part]
        if any(s.get("whole") for s in spans):
            return True
        return any(s["start"] <= track.loop_start + 1e-6 and s["end"] >= track.loop_end - 1e-6 for s in spans)

    def _quantize_instrument(self, mode, part):
        """One instrument quantized its own way over the whole track; selections set on it still win where they are."""
        self._remember_edit("quantizing")
        track = self.project
        kept = [s for s in track.quantize_spans or [] if not (s.get("part") == part and s.get("whole"))]
        if mode is not None:
            # Listed first, so a selection's own setting (checked first by its start) still wins inside it.
            kept.insert(0, {"start": 0.0, "end": 1e9, "mode": mode, "part": part, "whole": True})
        track.quantize_spans = kept
        self.notes_panel.set_quantize_spans(track.quantize_spans)
        self._schedule_persist()

    def _unquantize_span(self, span):
        self._remember_edit("quantizing")
        track = self.project
        track.quantize_spans = [s for s in track.quantize_spans or [] if s is not span]
        self.notes_panel.set_quantize_spans(track.quantize_spans)
        self._schedule_persist()

    def _quantize_selection(self, mode, part):
        """This selection only (and this instrument only, on a split part): quantize to a grid, or show exactly as played; None: back to the score's setting."""
        track = self.project
        start, end = track.loop_start, track.loop_end
        if start is None or end is None:
            return
        self._remember_edit("quantizing")
        kept = []
        for span in track.quantize_spans or []:
            if span.get("part") != part or span.get("whole") or span["end"] <= start or span["start"] >= end:
                kept.append(span)
                continue
            if span["start"] < start:
                kept.append({**span, "end": start})
            if span["end"] > end:
                kept.append({**span, "start": end})
        if mode is not None:
            kept.append({"start": start, "end": end, "mode": mode, "part": part})
        # Selections first, then whole-instrument settings: the first that covers a moment decides it.
        track.quantize_spans = sorted(kept, key=lambda s: (bool(s.get("whole")), s["start"]))
        self.notes_panel.set_quantize_spans(track.quantize_spans)
        self._schedule_persist()

    def _part_notation_menu(self, menu, part, name):
        """Right-click an instrument's staff: Notation options for that instrument only (owner, 17 Dec 2026). Its clef,
        whether it is written an octave up, and tab for guitars and basses; the rest of Notation options is the score's."""
        row = self.mixer_panel.rows.get(part)
        if part == "drums" or row is None:
            return
        sub = menu.addMenu(f"Notation options ({name})")
        clef_now, octave_now = row[3].currentData(), row[4].currentData()
        sub.addSection("Clef")
        for label, kind in (("Treble", "treble"), ("Bass", "bass"), ("Treble and bass", "grand")):
            act = sub.addAction(label, lambda k=kind: self.mixer_panel.set_staff(kind=k, names={part}))
            act.setCheckable(True)
            act.setChecked(clef_now == kind)
        sub.addSection("Written")
        for label, octave in (("As heard (concert pitch)", 0), ("An octave higher (guitar, bass guitar)", 12)):
            act = sub.addAction(label, lambda o=octave: self.mixer_panel.set_staff(octave=o, names={part}))
            act.setCheckable(True)
            act.setChecked(octave_now == octave)
        instrument = (getattr(self.notes_panel, "part_instruments", None) or {}).get(part) or ""
        lower = f"{name} {instrument}".lower()
        if "guitar" in lower or "bass" in lower:
            panel = self.notes_panel
            own = getattr(panel, "part_tabs", {}).get(name)
            now = own if own is not None else panel._tab_for(name)[0] or ""
            sub.addSection("Tab")
            for label, mode in (("No tab", ""), ("Staff with tab below", "both"), ("Tab only", "only")):
                act = sub.addAction(label, lambda m=mode: (panel.set_part_tab(name, m), self._schedule_persist()))
                act.setCheckable(True)
                act.setChecked(now == mode)
            if own is not None:
                sub.addAction("Tab as in Notation options", lambda: (panel.set_part_tab(name, None), self._schedule_persist()))
        sub.addSeparator()
        sub.addAction(f"Set instrument ({name})…", lambda: self._set_instrument(part))

    def _context_menu(self, seconds, where, on_score=False, part=None):
        """Right-click on the waveform or score: the beat and downbeat here, markers, and Listen deeper."""
        if getattr(self, "_ireal_picking", False):
            self._ireal_pick_at(seconds)
            return
        menu = QMenu(self)
        track = self.project
        sheet = self.notes_panel.staff if part is None else self.notes_panel.part_area.sheets.get(part)
        if on_score and self.can_undo_edit():
            menu.addAction(f"Undo {self._note_undo[-1][1]}	Ctrl+Z", self._undo)
            menu.addSeparator()
        if self._audio_ready:
            # A note picked (red) near where you right-clicked: beat 1 goes on that note, even between the beats found.
            picked = sorted(sheet.selected_notes, key=lambda n: abs(n[0] - seconds)) if on_score and sheet is not None else []
            note_time = picked[0][0] if picked and abs(picked[0][0] - seconds) < 1.0 else None
            if track.beats and note_time is not None:
                menu.addAction("Set downbeat on this note", lambda: self._set_downbeat_at(note_time))
            elif track.beats:
                menu.addAction("Set downbeat here", lambda: self._set_downbeat_near(seconds))
                menu.addAction("Correct the downbeat here (tap beat 1)…", lambda: self._correct_downbeat(seconds))
                menu.addAction("Correct the beat here (tap along)…", lambda: self._give_beat(around=seconds))
                menu.addSeparator()
                menu.addAction("Change the key signature from this bar…", lambda: self._change_key_at(seconds))
                menu.addAction("Change the time signature from this bar…", lambda: self._change_meter_at(seconds))
                if on_score:
                    # The chart's first bar of the form (pickups left out) goes on the bar right-clicked (owner, 17 Dec 2026).
                    place = menu.addAction("Place first bar of iReal Pro chart here", lambda: self._ireal_pick_at(seconds))
                    if self._ireal_song() is None:
                        place.setEnabled(False)
                        place.setToolTip("Add an iReal Pro chart first (Tools > Add an iReal Pro Chart…)")
            else:
                menu.addAction("Find the beat", self._find_beat)
        if on_score and sheet is not None and sheet.selected_notes:
            count = len(sheet.selected_notes)
            label = "Delete this note" if count == 1 else f"Delete these {count} notes"
            menu.addAction(label, lambda: self._delete_notes(sheet, part))
            menu.addSeparator()
        if on_score and part:
            # This instrument quantized its own way over the whole track (bass in quarter notes, say).
            name = self.mixer_panel.labels().get(part, part)
            sub = menu.addMenu(f"Quantize {name} only")
            for label, mode in (("Quarter notes", 1), ("8th notes", 2), ("16th notes", 4), ("As played (not quantized)", 0)):
                sub.addAction(label, lambda m=mode: self._quantize_instrument(m, part))
            if any(s.get("part") == part and s.get("whole") for s in track.quantize_spans or []):
                sub.addAction("Back to the score's setting", lambda: self._quantize_instrument(None, part))
            self._part_notation_menu(menu, part, name)
            single = menu.addAction(f"Single note instrument ({name})")
            single.setToolTip("Only the most likely note at each moment, for instruments that play one note at a time")
            single.setCheckable(True)
            single.setChecked(part in self.mixer_panel.single_parts)
            single.toggled.connect(lambda on: self._single_note(part, on, whole=True))
        here = [span for span in track.quantize_spans or [] if span.get("part") == part and not span.get("whole")
                and span["start"] - 1e-6 <= seconds < span["end"]] if on_score else []
        if here:
            # Anywhere in a stretch requantized its own way (the dotted line under the staff): back to the score's setting.
            menu.addAction("Return to default quantization here", lambda: self._unquantize_span(here[0]))
        if on_score and track.loop_start is not None:
            whose = f" ({self.mixer_panel.labels().get(part, part)} only)" if part else ""
            menu.addSeparator()
            sub = menu.addMenu(f"Requantize this section{whose}")
            if track.beats:
                for label, mode in (("Quarter notes", 1), ("8th notes", 2), ("16th notes", 4)):
                    sub.addAction(label, lambda m=mode: self._quantize_selection(m, part))
            sub.addAction("As played (not quantized)", lambda: self._quantize_selection(0, part))
            if any(s.get("part") == part and not s.get("whole") and s["start"] < track.loop_end and s["end"] > track.loop_start for s in track.quantize_spans or []):
                sub.addAction("Return to default quantization", lambda: self._quantize_selection(None, part))
            whole_part = part is not None and part in self.mixer_panel.single_parts
            single = menu.addAction(f"Single note selection{whose}")
            single.setToolTip("Only the most likely note at each moment in the selection, for a one-note passage showing extra notes")
            single.setCheckable(True)
            single.setChecked(self._single_in_selection(part))
            single.setEnabled(not whole_part)  # the whole instrument already is
            single.toggled.connect(lambda on: self._single_note(part, on))
            menu.addSeparator()
            menu.addAction("Listen deeper in this selection", self._listen_deeper)
        if track.loop_start is not None and track.loop_start <= seconds <= track.loop_end and self.notes_panel.notes:
            menu.addSeparator()
            low, high = track.loop_start, track.loop_end
            menu.addAction("Create lead sheet…", lambda: self.notes_panel.create_lead_sheet(low, high))
        if on_score and (part is not None or not self.notes_panel.part_area.sheets):
            # Set instrument (owner, 17 Nov): the score (unsplit) or this instrument's staff gets that instrument's limits.
            menu.addSeparator()
            whose = self.mixer_panel.labels().get(part, part) if part else None
            menu.addAction(f"Set instrument ({whose})…" if whose else "Set instrument…", lambda: self._set_instrument(part))
        if self.engine.playing_stems:
            # Keep the leads (the untouched recording) in chosen stretches, the split parts elsewhere (owner, 9 Dec 2026).
            menu.addSeparator()
            if track.loop_start is not None and track.loop_start <= seconds <= track.loop_end:
                menu.addAction(self._kept_wording(True), self._keep_original_selection)
            if kept_stretches.at(track.kept_original, seconds):
                menu.addAction(self._kept_wording(False), lambda: self._unkeep_at(seconds))
        if not on_score:
            menu.addSeparator()
            menu.addAction("Add a marker here", lambda: self._add_marker_at(seconds))
        menu.exec(where)

    # ----- kept stretches: the untouched recording over the split parts (owner, 9 Dec 2026) --------------
    def _kept_wording(self, keep):
        leads = getattr(self, "_kept_leads", False)
        if keep:
            return "Keep the lead instruments here (original recording)" if leads else "Play the original recording here"
        return "Take the lead instruments out here again" if leads else "Play the split parts here again"

    def _apply_kept(self):
        """Hand the kept stretches to the sound and the waveform (only while split parts play)."""
        spans = self.project.kept_original or []
        if not self.engine.playing_stems:
            self.wave.set_kept([])
            return
        self.engine.set_kept(spans, ORIGINAL)
        self.wave.set_kept(spans, "Leads in" if getattr(self, "_kept_leads", False) else "Original")

    def _keep_original_selection(self):
        track = self.project
        if not self.engine.playing_stems:
            QMessageBox.information(self, "Keep the original", "This works while the split parts play: use Take Out the "
                                    "Lead Instruments (or Split Instruments) first.")
            return
        if track.loop_start is None or track.loop_end <= track.loop_start:
            QMessageBox.information(self, "Keep the original", "Select the part to keep first (drag across the waveform, "
                                    "or click a section band).")
            return
        track.kept_original = kept_stretches.merged(track.kept_original, (track.loop_start, track.loop_end))
        self._kept_changed(f"The original recording plays from {format_time(track.loop_start)} to {format_time(track.loop_end)}")

    def _unkeep_at(self, seconds):
        span = kept_stretches.at(self.project.kept_original, seconds)
        if span:
            self.project.kept_original = kept_stretches.removed(self.project.kept_original, *span)
            self._kept_changed("The split parts play there again")

    def _clear_kept(self):
        if not self.project.kept_original:
            self._status("Nothing is kept", 3000)
            return
        self.project.kept_original = []
        self._kept_changed("The split parts play everywhere again")

    def _kept_changed(self, text):
        self._apply_kept()
        self._schedule_persist()
        self._status(text, 5000)

    def _pitch_line(self, part):
        """Microtonal mode: follow the pitch of the recording or one split part, in the background (owner, 17 Nov)."""
        if not self._audio_ready or self.engine.original is None:
            self.notes_panel.pitch_page.status.setText("Open a recording first.")
            return
        page = self.notes_panel.pitch_page
        token = self._load_token
        saved = self._pitch_lines.get((self.project.media_path, part))
        if saved is not None:
            page.set_line(part, saved)
            return

        def start(path):
            if path is None:
                page.status.setText("That part isn't there.")
                return

            def done(success, result):
                self._activity("pitch")
                if token != self._load_token:
                    return
                if not success:
                    page.status.setText("Couldn't follow the pitch.")
                    return
                self._pitch_lines[(self.project.media_path, part)] = result
                page.set_line(part, result)

            self._activity("pitch", "Following the pitch…")
            self.app.analysis.request("pitch_line", (str(path),), done,
                                      lambda fraction: self._activity("pitch", f"Following the pitch {fraction * 100:.0f}%"))

        if part == "whole":
            start(getattr(self.engine.original, "filename", None) or self._pitch_source())
        else:
            self._with_stems(lambda stems: start(self._part(stems, part)))

    def _hip_hop(self):
        """Hip hop mode (owner, 17 Nov): split the vocals from the beat, follow the rapper's pitch, and give the score a
        note a syllable on the nearest semitone; the beat, bars and quantizing are the score's as ever."""
        panel = self.notes_panel
        if not panel.hip_hop_on() or not self._audio_ready or self.engine.original is None:
            return
        token = self._load_token

        def use(result):
            from src.features.pitch_line import syllable_notes
            if token != self._load_token or not panel.hip_hop_on():
                return
            hop = result["hop"]
            midi = np.array([np.nan if m is None else m for m in result["midi"]], dtype=np.float64)
            level = np.array(result.get("level") or [0.0] * len(midi), dtype=np.float64)
            events = syllable_notes(np.arange(len(midi)) * hop, midi, level, onsets=result.get("onsets"))
            if events:
                middle = float(np.median([e[2] for e in events]))
                events = [e for e in events if e[2] >= middle - 12]  # far below the voice: what's left of the beat's bass
            panel.set_rap_events(events)
            self._status(f"Hip hop: {len(events)} syllables written from the {'vocals' if part == 'vocals' else 'recording'}.")

        def follow(path, which):
            nonlocal part
            part = which
            saved = self._pitch_lines.get((self.project.media_path, which))
            if saved is not None:
                use(saved)
                return

            def done(success, result):
                self._activity("rap")
                if token != self._load_token:
                    return
                if not success:
                    self._status("Hip hop: couldn't follow the voice.")
                    return
                self._pitch_lines[(self.project.media_path, which)] = result
                use(result)

            self._activity("rap", "Hip hop: following the voice…")
            self.app.analysis.request("pitch_line", (str(path),), done,
                                      lambda fraction: self._activity("rap", f"Hip hop: following the voice {fraction * 100:.0f}%"))

        part = "vocals"

        def with_parts(stems):
            vocals = self._part(stems, "vocals")
            backing = self._backing_path(stems)
            if backing and self.project.beat_source != "backing" and self._beat_job is None:
                # The beat from the backing track: the rap's own rhythm can't pull it off (owner, 17 Nov).
                self.project.beat_source = "backing"
                self._find_beat("Hip hop: finding the beat from the backing track…", source=backing)
            if vocals is None:
                self._status("Hip hop: no vocal part was split off, so the whole recording is followed.")
                follow(getattr(self.engine.original, "filename", None) or self._pitch_source(), "whole")
            else:
                follow(vocals, "vocals")

        if not self._stems_manifest():
            self._status("Hip hop: splitting the vocals from the beat first…")
        self._with_stems(with_parts)

    def _backing_path(self, stems=None):
        """The backing track (every split part but the vocals, added together) as a file the workers can read, made
        once per track; None if the track isn't split."""
        stems = stems or self._stems_manifest()
        if not stems:
            return None
        parts = [stem[2] for stem in stems if stem[0] != "vocals"]
        if not parts or not any(stem[0] == "vocals" for stem in stems):
            return None
        key = self.app.cache.key(self.project.media_path, "backing1")
        found = self.app.cache.lookup(key)
        if found is not None:
            return str(found)
        total = None
        for path in parts:
            part = np.memmap(path, dtype=np.float32, mode="r")
            total = np.array(part, dtype=np.float32) if total is None else total[:len(part)] + part[:len(total)]
        partial = self.app.cache.reserve(key, ".f32")
        total.astype(np.float32).tofile(partial)
        self.app.cache.commit(key, partial, self.project.media_path)
        return str(self.app.cache.root / f"{key}.f32")

    def _pitch_source(self):
        """The recording as a file the worker can read, when it isn't one already."""
        import tempfile
        handle, path = tempfile.mkstemp(suffix=".f32", prefix="slowdreamer-pitch-")
        os.close(handle)
        np.asarray(self.engine.original, dtype=np.float32).tofile(path)
        return path

    def _set_instrument(self, part=None):
        """Choose the instrument for the score (``part`` None, unsplit) or one split part: its range, clef, octave
        and one note at a time; a transposing one asks whether to write it in its own key (owner, 17 Nov)."""
        from src.features.instruments import ONE_NOTE_AT_A_TIME
        current = self.notes_panel.chosen_instrument()[0] if part is None else self.mixer_panel.labels().get(part)
        name = choose_instrument(self, current)
        if name is None:
            return
        name = name or None  # "" is No instrument
        key_name = self._ask_transposed(name)
        if key_name is False:
            return
        if part is None:
            self.notes_panel.set_instrument(name, key_name)
            self._single_note(None, name in ONE_NOTE_AT_A_TIME, whole=True)
        else:
            self.project.part_keys[part] = [name, key_name]
            self.notes_panel.part_keys = {p: v[1] for p, v in self.project.part_keys.items() if v and v[1]}
            self.notes_panel.part_instruments = {p: v[0] for p, v in self.project.part_keys.items() if v}
            if name:
                self.mixer_panel.rename(part, name)
            self._single_note(part, name in ONE_NOTE_AT_A_TIME, whole=True)
            self._parts_changed()
        self._schedule_persist()

    def _ask_transposed(self, name):
        """For a transposing instrument: "Do you want this instrument transposed?" and then which key.
        The key's name, None for concert pitch, or False if the player cancelled the key list."""
        from src.features.instruments import transposing_keys
        keys = transposing_keys(name) if name else ()
        if not keys:
            return None
        answer = QMessageBox.question(self, "Transpose", f"Do you want this instrument ({name}) transposed?",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes)
        if answer != QMessageBox.StandardButton.Yes:
            return None
        names = [keyed.name for keyed in keys]
        choice, chosen = QInputDialog.getItem(self, "Transpose", f"Write the {name.lower()} part for:", names, 0, False)
        return choice if chosen else False

    def _part_renamed(self, part, text):
        """A split part named as a transposing instrument in the mixer: ask once whether to write it in its own key."""
        from src.features.instruments import instrument_named, transposing_keys
        instrument = instrument_named(text)
        asked = (self.project.part_keys.get(part) or [None, None])[0]
        if instrument is None or not transposing_keys(text) or asked == instrument.name:
            if instrument is None and part in self.project.part_keys:
                self.project.part_keys.pop(part)  # renamed to something that doesn't transpose
                self.notes_panel.part_keys = {p: v[1] for p, v in self.project.part_keys.items() if v and v[1]}
                self.notes_panel.part_instruments = {p: v[0] for p, v in self.project.part_keys.items() if v}
                self._parts_changed()
            return
        key_name = self._ask_transposed(instrument.name)
        self.project.part_keys[part] = [instrument.name, key_name or None]
        self.notes_panel.part_keys = {p: v[1] for p, v in self.project.part_keys.items() if v and v[1]}
        self.notes_panel.part_instruments = {p: v[0] for p, v in self.project.part_keys.items() if v}
        self._parts_changed()
        self._schedule_persist()

    def _bar_start_at(self, seconds):
        """The start of the bar holding this moment, or None."""
        track = self.project
        if not track.beats:
            return None
        starts = [track.beats[i] for i in sorted(bar_indexes(track.beats, track.per_bar, track.downbeat, track.sections))]
        earlier = [t for t in starts if t <= seconds + 0.02]
        return earlier[-1] if earlier else None

    def _change_key_at(self, seconds):
        from src.ui.notes_panel import KEYS
        start = self._bar_start_at(seconds)
        if start is None:
            return
        names = [name for name, _value in KEYS] + ["Remove the key change here"]
        choice, chosen = QInputDialog.getItem(self, "Key signature", "From this bar on:", names, 0, False)
        if not chosen:
            return
        self._remember_edit("the key change")
        track = self.project
        kept = [c for c in track.key_changes or [] if abs(c["time"] - start) > 0.02]
        if choice in dict(KEYS):
            kept.append({"time": start, "key": dict(KEYS)[choice]})
        track.key_changes = sorted(kept, key=lambda c: c["time"])
        self._sync_grid()
        self._schedule_persist()

    def _change_meter_at(self, seconds):
        """A new time signature from this bar on (until the next change): kept as a beat 1 and a meter mark,
        so it holds when beat 1 is set elsewhere or the beat is found again."""
        track = self.project
        start = self._bar_start_at(seconds)
        if start is None:
            return
        choices = [f"{n}/4" for n in (2, 3, 4, 5, 6, 7, 9, 12)]
        choice, chosen = QInputDialog.getItem(self, "Time signature", "From this bar on:", choices, 1, False)
        if not chosen:
            return
        per_bar = int(choice.split("/")[0])
        gap = 60.0 / (track.bpm or 120.0)
        track.meter_marks = sorted([m for m in track.meter_marks or [] if abs(m[0] - start) > 0.3 * gap] + [[start, per_bar]])
        if not any(abs(t - start) < 0.3 * gap for t in track.downbeat_marks or []):
            track.downbeat_marks = sorted(list(track.downbeat_marks or []) + [start])
        track.beat_fixed = sorted([t for t in track.beat_fixed or [] if abs(t - start) > 0.3 * gap] + [start])
        track.sections = self._sections_from_marks(track.beats, track.downbeat)
        self._sync_grid()
        self._schedule_persist()

    def _beat_moved(self, index, seconds):
        """A beat dragged (waveform dot or score line): the beat is found again through its new place."""
        track = self.project
        beats = list(track.beats or [])
        if not 0 <= index < len(beats) or abs(beats[index] - seconds) < 1e-3:
            return
        old = beats[index]
        gap = 60.0 / (track.bpm or 120.0)
        # It replaces any earlier correction close to where it was, and holds wherever it's put.
        near = lambda t: abs(t - old) <= 0.3 * gap or abs(t - seconds) <= 0.3 * gap
        track.beat_anchors = [t for t in track.beat_anchors or [] if not near(t)]
        track.beat_fixed = sorted([t for t in track.beat_fixed or [] if not near(t)] + [seconds])
        if any(abs(t - old) < 0.3 * gap for t in track.downbeat_marks or []) or index in self.notes_panel.staff.locked_beats:
            # A solid line (a beat 1) moved: it is beat 1 where it's put, and the bars back to the previous beat 1 the
            # player set keep their number of beats, stretched or squeezed to fit (how the beat between is recalculated).
            earlier = [t for t in track.downbeat_marks or [] if t < old - 0.3 * gap]
            track.downbeat_marks = sorted([t for t in track.downbeat_marks or [] if abs(t - old) > 0.3 * gap] + [seconds])
            if earlier and seconds > earlier[-1] + gap * 0.5:
                start = earlier[-1]
                first = int(np.argmin(np.abs(np.asarray(beats) - start)))
                scale = (seconds - beats[first]) / (old - beats[first])
                fitted = [beats[first] + (beats[i] - beats[first]) * scale for i in range(first + 1, index)]
                for i, t in zip(range(first + 1, index), fitted):
                    beats[i] = t
                track.beat_fixed = sorted([t for t in track.beat_fixed or [] if not beats[first] + 0.3 * gap < t < seconds - 0.3 * gap] + fitted)
                span = [beats[first] + 0.3 * gap, seconds - 0.3 * gap]
                track.beat_replaced = [s for s in track.beat_replaced or [] if s[1] < span[0] or s[0] > span[1]] + [span]
        # Shown at once where it was put; the found beat follows in a moment.
        beats[index] = seconds
        track.beats = sorted(beats)
        self._sync_grid()
        self._schedule_persist()
        self._find_beat("Finding the beat again through the moved beat…")

    def _beat_line_moved(self, index, seconds):
        self._beat_moved(index, seconds)

    def _beat_line_menu(self, index, where):
        """Right-click on a beat line (Show beats): set it as beat 1, or take back the player's beat 1 there."""
        track = self.project
        if not track.beats or not 0 <= index < len(track.beats):
            return
        here = track.beats[index]
        if getattr(self, "_ireal_picking", False):
            self._ireal_pick_at(here)
            return
        menu = QMenu(self)
        menu.addAction("Set downbeat here", lambda: self._set_downbeat_near(here))
        gap = 60.0 / (track.bpm or 120.0)
        if any(abs(t - here) < 0.3 * gap for t in track.downbeat_marks or []):
            menu.addAction("Remove this downbeat", lambda: self._remove_downbeat_mark(here))
        menu.exec(where)

    def _remove_downbeat_mark(self, seconds):
        track = self.project
        gap = 60.0 / (track.bpm or 120.0)
        track.downbeat_marks = [t for t in track.downbeat_marks or [] if abs(t - seconds) >= 0.3 * gap]
        if track.fermatas and self._heard_beats is None:
            self._find_beat()  # the beats a hold took out come back with the beat found again
            return
        track.beats = self._fit_bars()
        track.sections = self._sections_from_marks(track.beats, track.downbeat)
        self._sync_grid()
        self._schedule_persist()

    def _correct_downbeat(self, seconds):
        self.engine.seek(max(0.0, seconds - 2.0))
        self.app.pause_others(self)
        self.engine.play()
        self._ask_downbeat()

    def _set_beat(self, bpm, beats, locked, downbeat=0, sections=None):
        track = self.project
        track.sections = sections
        self._current_tune = None
        track.bpm = bpm
        track.beats = beats
        track.beat_locked = locked
        track.downbeat = downbeat
        self._configure_speed_control()
        self._sync_grid()
        self._schedule_persist()
        self._relisten_for_tempo()

    def _update_drums_back(self):
        found = bool(getattr(self.drums_panel.lanes, "hits", None))
        self.notes_panel.drums_back.setVisible(found and not self.drums_dock.isVisible())

    def _drums_button(self, *_signal_args, show=True):
        if not self._audio_ready or self.engine.original is None:
            QMessageBox.information(self, "Drums", "Open a song or video first.")
            return
        if self.drums_dock.isVisible():
            self.drums_dock.hide()
            return
        if self._tool_blocked("rhythm", "The rhythm finder"):
            return
        if show:
            self.drums_dock.show()
        self.drums_panel.title = self.project.name
        self._sync_grid()
        key = self.app.cache.key(self.project.media_path, "drums3")
        cached = self.app.cache.lookup(key)
        if cached is not None:
            try:
                self.drums_panel.set_hits([tuple(hit) for hit in json.loads(Path(cached).read_text(encoding="utf-8"))])
                self._update_drums_back()
                return
            except (OSError, ValueError):
                pass
        if self._refuse_when_overloaded():
            self.drums_panel.status.setText("")
            return
        # Drums are found far better in the drum part alone, so the track is split first.
        self.drums_panel.status.setText("Separating the drums first…")
        self._with_stems(lambda stems: self._find_drums(key, stems))

    def _with_stems(self, then):
        """Hand the separated parts to ``then``, splitting the track first (best quality) if needed."""
        stems = self._stems_manifest()
        if stems:
            then(stems)
        else:
            self._start_split(self.STEM_MODELS["best"], None, None, then=then)

    @staticmethod
    def _part(stems, name):
        """The mono audio file of one separated part."""
        return next((stem[2] for stem in stems if stem[0] == name), None)

    def _find_drums(self, key, stems):
        drum_part = self._part(stems, "drums")
        if drum_part is None:
            self.drums_panel.status.setText("No drum part was found")
            return
        self.drums_panel.status.setText("Finding drums…")
        self._activity("drums", "Finding drums…")
        token, source = self._load_token, self.project.media_path

        def done(success, hits):
            self._activity("drums")
            self._drums_job = None
            if token != self._load_token:
                return
            if not success:
                self.drums_panel.status.setText("Drum detection failed")
                log.warning("Drum detection failed: %s", hits)
                return
            self.drums_panel.set_hits([tuple(hit) for hit in hits])
            self._update_drums_back()
            partial = self.app.cache.reserve(key, ".drums.json")
            Path(partial).write_text(json.dumps(hits), encoding="utf-8")
            self.app.cache.commit(key, partial, source, max_age=31 * 24 * 3600)
            if self._showing_stems:
                self._parts_changed()  # the drum staff fills in
        self._drums_job = self.app.analysis.request("drums", (drum_part,), lambda success, hits: (done(success, hits), QTimer.singleShot(0, self._continue_analysis)))

    def _apply_track_settings(self, track):
        self.notes_panel.single_spans = [dict(span) for span in track.single_notes or []]  # (set_deleted refreshes)
        self.notes_panel.classical = bool(track.classical)
        self.mixer_panel.single_parts = {s.get("part") for s in track.single_notes or [] if s.get("whole")}
        self.notes_panel.set_deleted(track.deleted_notes)
        self.notes_panel.set_tab_strings(track.tab_strings)
        duration = self.engine.duration_seconds
        trim_end = track.trim_end if track.trim_end is not None else duration
        self.engine.set_trim(track.trim_start, trim_end)
        self.wave.set_trim(track.trim_start, trim_end, show_only_trim=self._is_trimmed(track))
        self._fit_zoom()
        self._configure_speed_control()
        self._sync_grid()
        coarse = round(track.pitch)  # a song saved at -7.5 opens as -8 and +50 cents: it sounds the same
        self.pitch.blockSignals(True)
        self.pitch_cents.blockSignals(True)
        self.pitch.setValue(max(-12, min(12, coarse)))
        self.pitch_cents.setValue(max(-99, min(99, round((track.pitch - coarse) * 100))))
        self.pitch.blockSignals(False)
        self.pitch_cents.blockSignals(False)
        self._pitch_changed(persist=False)
        self._apply_loop(track.loop_start, track.loop_end)
        self._refresh_markers()
        self._refresh_tap_marks()
        self._update_trim_button()
        if track.media_type == "video":
            self.video.view.set_normalized_crop(track.crop_region)
        self.engine.seek(track.trim_start)

    def _is_trimmed(self, track=None):
        track = track or self.project
        duration = self.engine.duration_seconds
        return track.trim_end is not None and (track.trim_start > 0.001 or track.trim_end < duration - 0.001)

    def _capture_settings(self):
        track = self.project
        track.score_settings = self.notes_panel.track_state()
        track.speed = self.engine.speed
        track.pitch = self.engine.pitch_semitones
        track.crop_region = self.video.view.normalized_crop if track.media_type == "video" else None

    def _schedule_persist(self):
        self._persist_timer.start(400)

    def _persist(self):
        if self.project.media_path and self._audio_ready:
            self._capture_settings()
            self.store.save_media_settings(self.project)
        if self.project_name:
            self.store.save_set(self.project_name, self.tracks, max(0, self.active))

    # ----- memory -----------------------------------------------------------
    def _release_if_idle(self):
        # Never while work for it runs (owner, 15 Nov: a split finishing in an idle window found no sound to mix,
        # so the mixer and each instrument's notes never started).
        if (self._audio_ready and not self._released and not self.engine.playing and not self.is_working
                and not self.isActiveWindow() and time.time() - self._last_activity > IDLE_RELEASE_SECONDS):
            self.engine.release()
            self.wave.set_samples(None)
            self._released = True

    def _restore_if_released(self, then=None):
        if not self._released:
            if then:
                then()
            return
        self._released = False
        token = self._load_token
        path = self.project.media_path

        self._activity("reload", "Reloading the sound…")

        def restored(result):
            self._activity("reload")
            if token != self._load_token or isinstance(result, Exception):
                return
            self.engine.restore(result)
            self.wave.set_samples(result)
            if then:
                then()
        run_in_background(self.relay, lambda: self.app.cache.load_audio(path), restored)

    def changeEvent(self, event):
        if event.type() == event.Type.ActivationChange and self.isActiveWindow():
            self._last_activity = time.time()
            self._restore_if_released()
            self._refresh_project_combo()
        super().changeEvent(event)

    # ----- transport --------------------------------------------------------
    def _play_from(self, seconds):
        if not self._audio_ready:
            return
        self._seek(seconds)
        self.app.pause_others(self)
        self._restore_if_released(self.engine.play)

    def _toggle_play(self):
        if not self._audio_ready:
            return
        self.apply_performance()
        self._last_activity = time.time()
        if self.engine.playing:
            self.engine.pause()
            return

        def start():
            try:
                track = self.project
                if track.loop_start is not None and not (self._started and track.loop_start <= self.engine.position_seconds < track.loop_end):
                    self._seek(track.loop_start)
                self.app.pause_others(self)
                self._start_count_in()
                self.engine.play()
            except Exception as error:
                QMessageBox.critical(self, "Playback error", str(error))
        self._restore_if_released(start)

    def _count_in_changed(self, *_):
        bars = self.count_bars.currentData() if self.count_box.isChecked() else 0
        self.settings.setValue("count_in", bars)

    def _start_count_in(self):
        if not self.count_box.isChecked():
            return
        plan = count_in_plan(self.project, self.engine.position_seconds, self.count_bars.currentData(), self.engine.speed)
        if plan is not None:
            self.engine.count_in(*plan)

    def pause(self):
        self.engine.pause()

    # ----- foot pedals (owner, 24 Nov 2026) -----------------------------------------------------------------------
    def _start_pedals(self):
        """MIDI pedals are listened for once per program; keyboard pedals are window shortcuts (no event filter: every
        event in the program would pass through Python, which crashed on the Mac before; t67)."""
        from src.features.pedals import Pedals, load_bindings
        app = QApplication.instance()
        if getattr(app, "_sd_pedals", None) is None:
            app._sd_pedals = Pedals(app)
        self.pedals = app._sd_pedals
        self.pedals.pressed.connect(self._pedal_midi)
        self._pedals_seen = set(self.pedals.devices)
        self.pedals.devicesChanged.connect(self._pedals_changed)
        self._pedal_shortcuts = []
        self._set_pedal_bindings(load_bindings(self.settings))

    def _set_pedal_bindings(self, bindings):
        """One shortcut per keyboard pedal, for this window and everything in it."""
        from PySide6.QtCore import QKeyCombination
        self._pedal_bindings = bindings
        for shortcut in self._pedal_shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self._pedal_shortcuts = []
        for action, b in bindings.items():
            if b.get("kind") != "key" or not b.get("key"):
                continue
            seq = QKeySequence(QKeyCombination(Qt.KeyboardModifier(b.get("mods", 0)), Qt.Key(b["key"])))
            shortcut = QShortcut(seq, self)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(lambda a=action: self._pedal_key(a))
            shortcut.activatedAmbiguously.connect(lambda a=action: self._pedal_key(a))  # a key the app uses too
            self._pedal_shortcuts.append(shortcut)

    def _pedal_key(self, action):
        if not getattr(self, "_pedals_learning", False):
            self.pedal_action(action)

    def _show_pedals(self):
        from src.features.pedals import load_bindings
        from src.ui.pedals_dialog import PedalsDialog
        self._pedals_learning = True
        try:
            PedalsDialog(self, getattr(self, "pedals", None), self.settings).exec()
        finally:
            self._pedals_learning = False
            self._set_pedal_bindings(load_bindings(self.settings))

    def _pedals_changed(self, names):
        """Say so when a pedal connects, and where to set it up if nothing is learnt yet (owner, 29 Nov 2026: "make it
        easier to connect")."""
        new = [n for n in names if n not in self._pedals_seen]
        self._pedals_seen = set(names)
        if new:
            hint = "" if getattr(self, "_pedal_bindings", {}) else " (set its buttons in Tools > Foot Pedals)"
            self._status(f"Pedal connected: {', '.join(new)}{hint}", 6000)

    def _pedal_midi(self, kind, number):
        from src.features.pedals import action_for_midi, midi_name
        if getattr(self, "_pedals_learning", False) or not self.isActiveWindow() and QApplication.activeWindow() is not None:
            return
        action = action_for_midi(getattr(self, "_pedal_bindings", {}), kind, number)
        if action:
            self.pedal_action(action)
        else:
            self._status(f"Pedal heard ({midi_name(kind, number)}), but it isn't set to anything: Tools > Foot Pedals", 4000)

    def pedal_action(self, action):
        """A pedal: Play / Pause, Restart from beginning, Hold this (the Trainer's), Stop."""
        if not self._audio_ready:
            return
        trainer = self._trainer_open()
        if action == "restart":
            self._play_button()
        elif action == "resume":
            if trainer is not None and (trainer.running or trainer.picked or trainer.finished):
                trainer.pause()  # the Trainer's own Pause / Resume, so the pedal does what its button does
            elif trainer is not None and trainer.can_start() and not self.engine.playing:
                trainer.play()  # Trainer open and stopped: Play starts the training, as the main Play button does
            else:
                self._toggle_play()
        elif action == "hold":
            if trainer is not None:
                trainer.btn_hold.toggle()
        elif action == "stop":
            if trainer is not None and (trainer.running or trainer.armed):
                trainer.stop()
            else:
                if self.engine.playing:
                    self._toggle_play()
                track = self.project
                self._seek(track.loop_start if track.loop_start is not None else track.trim_start)
        self._status({"restart": "Pedal: Restart from beginning", "resume": "Pedal: Play / Pause", "hold": "Pedal: Hold this",
                      "stop": "Pedal: Stop"}[action], 1500)

    def _trainer_open(self):
        trainer = getattr(self, "_trainer", None)
        return trainer if trainer is not None and trainer.isVisible() else None

    def _play_from_selection(self):
        """From the start of the selection (or the trim), playing."""
        track = self.project
        self._seek(track.loop_start if track.loop_start is not None else track.trim_start)
        if not self.engine.playing:
            self._toggle_play()

    def _play_button(self):
        """Play on a new or finished track; after that, Start goes back to the beginning. With the Trainer open and a
        selection made, Start starts the training from the selection's beginning (owner, 15 Nov)."""
        if not self._audio_ready:
            return
        trainer = self._trainer_open()
        if trainer is not None and trainer.can_start():
            trainer.play()  # the Trainer drives the playing while it's open (owner, 21 and 22 Nov)
            return
        if not self._started:
            self._toggle_play()
            return
        track = self.project
        self._seek(track.loop_start if track.loop_start is not None else track.trim_start)
        if not self.engine.playing:
            self._toggle_play()

    def _pause_button(self):
        """Pause, and Resume where it was paused."""
        trainer = self._trainer_open()
        if trainer is not None and trainer.running:
            trainer.pause()
            return
        if self._started:
            self._toggle_play()

    def _space(self):
        """Space: play or pause; while the Trainer is open, it pauses and resumes the practice (owner, 22 Nov)."""
        trainer = self._trainer_open()
        if trainer is not None and trainer.sections():
            trainer.space()
            return
        self._toggle_play()

    def _seek(self, seconds):
        trainer = self._trainer_open()
        start, end = self.project.loop_start, self.project.loop_end
        if trainer is not None and trainer.running and start is not None and end is not None and not start <= seconds < end:
            # Practising a loop: a click outside it plays from its start, or the loop (and the tempo rising with
            # each time round) would be left behind (owner, 25 Nov: "tempo doesn't appear to increase").
            seconds = start
        self.engine.seek(seconds)
        if self.is_video:
            self.video.seek(self.engine.position_seconds)

    def _step_frame(self, direction):
        if not self._audio_ready:
            return
        self.engine.pause()
        step = self.video.frame_duration if self.is_video else 0.05
        self._seek(self.engine.position_seconds + direction * step)

    def _tick(self):
        # While playing, what you see follows what you hear: the sound card's delay and the speaker's own (Bluetooth,
        # Settings > Speaker delay; owner, 20 Nov) are allowed for.
        pos = self.engine.heard_seconds if self.engine.playing else self.engine.position_seconds
        if self._activities and int(time.monotonic()) != self._last_activity_second:
            self._last_activity_second = int(time.monotonic())
            run = self._split_run
            if run is not None and self._last_activity_second % 5 == 0 and "stems" in self._activities:
                self._split_show(run)  # its minutes left count down
            self._show_activities()
        # A paused window where nothing moved doesn't redraw: with several windows
        # open, that drawing competed with playback and made it stutter.
        track = self.project
        if self.engine.playing:
            self._started = True
            self.app.tips.used()
            if self._tip_card is not None and not self._tip_card.asked:
                self._tip_card._away()  # never over the music
        elif self.engine._ending:
            self._started = False  # the track played to its end
        state = (pos, self.engine.playing, self._started, track.loop_start, track.loop_end, self.isMinimized(),
                 self.notes_dock.isVisible(), self.drums_dock.isVisible())
        if state == self._last_tick_state and not self.engine.playing:
            return
        self._last_tick_state = state
        if self.isMinimized() and not self.engine.playing:
            return
        self.wave.set_position(pos)
        self._follow_tune(pos)
        if not self.pan_slider.isSliderDown():
            self._sync_pan_slider()
        self.time_label.setText(f"{format_time(pos)} / {format_time(self.engine.duration_seconds)}")
        self.btn_play.setText("Start" if self._started else "Play")
        self.btn_stop.setText("Pause" if self.engine.playing or not self._started else "Resume")
        self.btn_stop.setEnabled(self._started)
        if self.engine.playing:
            self._last_activity = time.time()
            self._check_audio_health()
        if self.is_video and self._audio_ready:
            # While playing, the picture goes with the sound coming out of the speakers, not the sound being made.
            # Sharpen applies while playing only when nothing's running, in any window (they share the screen thread).
            self.video.view.set_busy(any(window._activities for window in self.app.windows))
            self.video.sync(self.engine.heard_seconds if self.engine.playing else pos, self.engine.playing)
        if self.notes_dock.isVisible():
            self.notes_panel.set_playhead(pos, self.engine.playing)
            track = self.project
            self.notes_panel.selection = (track.loop_start, track.loop_end) if track.loop_start is not None else None
            focus_track = self.app.analysis.tracks.get(self._notes_key) if self._notes_key else None
            selection_busy = focus_track is not None and self._selection_chunks_left(focus_track) > 0
            if self._notes_key and abs(pos - self._last_focus) > 2.0 and not selection_busy:
                self._last_focus = pos
                self.app.analysis.set_focus(self._notes_key, pos)
        if self.drums_dock.isVisible():
            self.drums_panel.set_playhead(pos)
            track = self.project
            self.drums_panel.selection = (track.loop_start, track.loop_end) if track.loop_start is not None else None

    def _follow_tune(self, pos):
        """With several tunes, the BPM control shows the tempo of the one playing."""
        track = self.project
        if not track.sections:
            return
        current = next((i for i, section in enumerate(track.sections) if section["start"] <= pos < section["end"]), None)
        if current is None or current == self._current_tune:
            return
        self._current_tune = current
        bpm = track.sections[current]["bpm"]
        if bpm:
            track.bpm = bpm
            self._configure_speed_control()
            self.notes_panel.staff.bpm = bpm

    def _check_audio_health(self):
        state = self.engine.check_health()
        if state == "reconnected":
            self._status("Sound connection dropped and was reconnected.")
        elif state == "failed":
            trainer = self._trainer_open()
            if trainer is not None and trainer.running:
                trainer.paused = True  # Resume carries on where it was
                trainer._buttons()
                self._status("Sound stopped and could not reconnect. Press Resume to try again.", 10000)
            else:
                self._status("Sound stopped and could not reconnect. Press Play to try again.", 10000)
        now = time.monotonic()
        if now - self._last_performance_check < 2.0:
            return
        self._last_performance_check = now
        self.apply_performance()

    def apply_performance(self):
        """Fit the audio buffer and redraw rate to the computer, or to the chosen setting."""
        mode = self.app.performance_mode()
        if mode == "high":
            level = 0
        elif mode == "low":
            level = 2
        else:
            level = self.app.auto_latency_level
            if self.engine.underflows - self._underflow_mark >= 3 and level < 2:
                level += 1
                log.info("Audio gaps detected: using a longer sound buffer (level %d)", level)
                self.app.set_auto_latency_level(level)
        self._underflow_mark = self.engine.underflows
        self.engine.set_latency_level(level)
        self.timer.setInterval(66 if level == 2 else 33)

    # ----- speed and pitch --------------------------------------------------
    def _slider_changed(self, value):
        bpm = self.project.bpm
        self._set_speed(value / bpm if bpm else value / 100.0)

    def _set_speed(self, speed, persist=True):
        speed = max(SPEED_MIN / 100.0, min(SPEED_MAX / 100.0, speed))
        self.engine.set_speed(speed)
        self.video.set_playback_rate(speed)
        bpm = self.project.bpm
        value = round(speed * bpm) if bpm else round(speed * 100)
        if self.speed_slider.value() != value:
            self.speed_slider.blockSignals(True)
            self.speed_slider.setValue(value)
            self.speed_slider.blockSignals(False)
        self.btn_speed.setText(f"{value} BPM" if bpm else f"{value}%")
        self.speed_pct.blockSignals(True)
        self.speed_pct.setValue(round(speed * 100))
        self.speed_pct.blockSignals(False)
        self.speed_pct.setVisible(bool(bpm))
        self.project.speed = speed
        metronome = getattr(self, "_metronome", None)
        if metronome is not None and metronome.isVisible() and not metronome.engine.playing:
            metronome.follow(self.playback_bpm())
        if persist:
            self._schedule_persist()

    def _open_trainer(self):
        if not self._audio_ready:
            QMessageBox.information(self, "Trainer", "Open a song or video first.")
            return
        if getattr(self, "_trainer", None) is not None and self._trainer.isVisible():
            self._trainer.raise_()
            return
        from src.ui.trainer import TrainerDialog
        # The Trainer takes the whole window, with the score or the waveform docked below it (owner, 22 Nov): the same
        # selecting and dragging works there as usual. Everything else is put back as it was when it closes.
        if self._side_by_side:
            self._toggle_side_by_side()
        docks = (self.notes_dock, self.drums_dock, self.mixer_dock)
        self._trainer_saved = {"tools": self.tools_widget.isVisible(), "controls": self.controls.isVisible(),
                               "video": self.video.isVisible(), "docks": [dock.isVisible() for dock in docks],
                               "maximized": self.isMaximized(), "parts": list(self.mixer_panel.heard())}
        self._toast.hide()  # a note from before would sit over the Trainer's controls
        trainer = self._trainer = TrainerDialog(self, embedded=True)
        self.notes_panel.set_score_floor(self.TRAINER_SCORE_FLOOR)  # smaller than this, the score scrolls up and down
        trainer.viewChosen.connect(self._trainer_view)
        trainer.staffChosen.connect(self._trainer_staff)
        trainer.closed.connect(self._leave_trainer)
        trainer.staff_box.blockSignals(True)
        trainer.staff_box.addItem("Grand staff (treble and bass)", "")
        for part in self.notes_panel.part_area.sheets:
            trainer.staff_box.addItem(self.mixer_panel.labels().get(part, part.capitalize()), part)
        trainer.staff_box.blockSignals(False)
        for widget in (self.tools_widget, self.controls, self.video, self.score_bar, self.drums_dock, self.mixer_dock):
            widget.hide()
        # The Trainer scrolls when the screen is short (owner, 24 Nov 2026: "On a small screen the bottom of the
        # trainer is cut off"), and a divider below it lets the waveform take up to a third of the window or more.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(trainer)
        # The Trainer above, its shared row of controls under it, then the score or waveform (owner, 25 Nov: "Trainer
        # window should take up upper 2/3 of screen but everything on the screen should shrink so all controls are
        # available"). The graphs shrink first; the divider and the score stop where the Trainer would be covered.
        top = self._trainer_top = QWidget()
        self._update_finder_bar()
        column = QVBoxLayout(top)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(scroll, 1)
        column.addWidget(trainer.control_bar)
        self._trainer_scroll = scroll
        index = self.root_layout.indexOf(self.splitter)
        self._trainer_place = (index, self.root_layout.stretch(index))
        split = self._trainer_split = GripSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(top)
        split.addWidget(self.splitter)  # moves the waveform into the divider, below the Trainer
        self.root_layout.insertWidget(index, split, 1)
        split.show()
        scroll.show()
        trainer.show()
        trainer.control_bar.show()
        if not self.isFullScreen():
            self.showMaximized()
        self._fit_trainer()
        third = max(160, self.height() // 3)
        split.setSizes([max(200, self.height() - third), third])
        trainer.choose_view("score" if self.notes_dock.isVisible() else "waveform")

    def _trainer_zoom(self, bigger):
        """The Trainer's − and +: the score's zoom when it's below, else the waveform's."""
        if self.notes_dock.isVisible():
            self.notes_panel._zoom_score(1.4 if bigger else 1 / 1.4)
        else:
            self._adjust_zoom(1.25 if bigger else 1 / 1.25)

    def _trainer_view(self, key):
        """Trainer: the score or the waveform docked below it."""
        if key == "score":
            self.splitter.hide()
            self.notes_dock.show()
            # A third of the window, and never less than the grand staff, treble and bass (owner, 24 Nov 2026).
            # The bottom third; the staves shrink to fit it (owner, 25 Nov: "the two staffs should shrink vertically so
            # they are fully visible on a small laptop and just snap into the bottom 1/3").
            self._fit_trainer()
            self.resizeDocks([self.notes_dock], [self._trainer_third()], Qt.Orientation.Vertical)
            self._trainer_staff(self._trainer.staff_box.currentData() or "")
        else:
            self.notes_dock.hide()
            self.splitter.show()
            self._fit_trainer()  # showing the waveform drops its height limit: the half is put back
            split = getattr(self, "_trainer_split", None)
            if split is not None:
                total = sum(split.sizes()) or self.height()
                third = max(160, total // 3)
                split.setSizes([max(120, total - third), third])  # the waveform a third of the way up

    TRAINER_SCORE_FLOOR = 300  # the score's own height in the Trainer: a shorter panel scrolls it up and down
    TRAINER_SCORE_MIN = 150  # the least the score below the Trainer shrinks to

    def _trainer_third(self):
        return max(self.TRAINER_SCORE_MIN, self.height() // 3)

    def _fit_trainer(self):
        """Keep the whole Trainer in view: it needs at least its smallest size (graphs shrunk), and the score dock and
        the divider may not take that room. On a screen too short even for that, the Trainer scrolls."""
        top = getattr(self, "_trainer_top", None)
        trainer = getattr(self, "_trainer", None)
        if top is None or trainer is None or getattr(self, "_trainer_split", None) is None:
            return
        room = self.height() - self.menuBar().height() - (self.statusBar().height() if self.statusBar().isVisible() else 0)
        bar = trainer.control_bar.sizeHint().height()
        # Smaller writing until the Trainer fits its two thirds (down to 70%), then it may scroll.
        base = getattr(self, "_trainer_font_base", None)
        if base is None:
            base = self._trainer_font_base = trainer.font().pointSizeF()
        goal = room * 2 // 3 - bar
        for scale in (1.0, 0.9, 0.8, 0.7):
            if abs(trainer.font().pointSizeF() - base * scale) > 0.01:
                font = trainer.font()
                font.setPointSizeF(base * scale)
                trainer.setFont(font)
            # ...and narrow enough that nothing runs off the right side (owner, 25 Nov: "make sure stuff doesn't get
            # cut off on the right side of the screen").
            if trainer.minimumSizeHint().height() <= goal and trainer.minimumSizeHint().width() <= self.width() - 24:
                break
        wanted = trainer.minimumSizeHint().height() + 4
        slack = max(0, self.centralWidget().minimumSizeHint().height() - top.minimumSizeHint().height())  # the window's other rows
        # The score opened all the way still leaves every Trainer control in view (owner, 25 Nov: "when the score is
        # fully open, all the controls in the trainer need to be fully exposed"); only a screen too short for even the
        # smallest Trainer scrolls it.
        need = min(wanted, max(120, room - bar - slack - 60))
        self._trainer_scroll.setMinimumHeight(need)
        self.notes_dock.setMinimumHeight(1)  # it can still be dragged or double-clicked off the screen
        # Never more than half the window, so the Trainer's graphs keep room for their writing (owner, 25 Nov: "don't
        # let it squash so much that overlaps happen. no more than a 1/2 of the screen anyway").
        half = room // 2
        self.notes_dock.setMaximumHeight(max(60, min(half, room - need - bar - slack - 8)))
        self.splitter.setMaximumHeight(max(60, half))  # the waveform below, the same

    def _trainer_staff(self, part):
        """Trainer's score: one instrument's staff, or the grand staff."""
        panel = self.notes_panel
        if part:
            panel.set_parts_shown([part])
            panel._show_view(1)
        else:
            panel._show_view(1)
            panel.stack.setCurrentWidget(panel.staff)

    def _leave_trainer(self):
        trainer, saved = getattr(self, "_trainer", None), getattr(self, "_trainer_saved", None)
        if trainer is None or saved is None:
            return
        self._trainer_saved = None
        trainer.hide()
        self.notes_panel.set_score_floor(0)
        split = getattr(self, "_trainer_split", None)
        if split is not None:
            index, stretch = self._trainer_place
            self.root_layout.removeWidget(split)
            self.root_layout.insertWidget(index, self.splitter, stretch)  # the waveform back where it was
            split.hide()
            split.deleteLater()
            self._trainer_split = None
        else:
            self.root_layout.removeWidget(trainer)
        self.notes_dock.setMinimumHeight(0)
        self.notes_dock.setMaximumHeight(16777215)
        self.splitter.setMaximumHeight(16777215)
        self._trainer_top = None
        self._trainer_font_base = None
        self._update_finder_bar()
        self.splitter.show()
        self.tools_widget.setVisible(saved["tools"])
        self.controls.setVisible(saved["controls"])
        self.video.setVisible(saved["video"])
        for dock, shown in zip((self.notes_dock, self.drums_dock, self.mixer_dock), saved["docks"]):
            dock.setVisible(shown)
        self.notes_panel.set_parts_shown(saved["parts"])
        # An analysed track always shows its notes when the Trainer closes (owner, 24 Nov 2026: "When I came out the
        # analysis was gone. If something has already been analyzed, it should always show the notes.")
        if self._notes_key and not self._notes_pending():
            self._show_score()
        self._update_notes_button()
        if not saved["maximized"] and not self.isFullScreen():
            self.showNormal()
        self._trainer = None
        trainer.deleteLater()

    def _configure_speed_control(self):
        """Show the slider in BPM once a tempo is known, otherwise in percent."""
        bpm = self.project.bpm
        self.speed_title.setText("BPM" if bpm else "Speed")
        self.speed_slider.blockSignals(True)
        if bpm:
            self.speed_slider.setRange(round(bpm * SPEED_MIN / 100), round(bpm * SLIDER_MAX / 100))
            self.speed_slider.reset_value = round(bpm)
            self.speed_slider.setToolTip("Drag in 5 BPM steps • click the handle to return to the original tempo")
        else:
            self.speed_slider.setRange(SPEED_MIN, SLIDER_MAX)
            self.speed_slider.reset_value = 100
            self.speed_slider.setToolTip("Drag in 5% steps • click the handle to return to 100%")
        self.speed_slider.blockSignals(False)
        self._set_speed(self.project.speed, persist=False)

    def _pitch_changed(self, _value=None, persist=True):
        self.btn_cents.setText(f"Cents {self.pitch_cents.value():+d}¢")
        semitones = self.pitch.value() + self.pitch_cents.value() / 100.0
        self.engine.set_pitch(semitones)
        self.notes_panel.set_transpose(semitones)
        self.project.pitch = semitones
        if persist:
            self._schedule_persist()

    def _slider_dialog(self, title, value, minimum, maximum, reset_value, text_for, on_change, reset_text):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        layout = QVBoxLayout(dialog)
        label = QLabel(text_for(value))
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet("font-size: 24px; font-weight: 600; padding: 8px;")
        layout.addWidget(label)
        slider = ResetSlider(Qt.Orientation.Horizontal, reset_value=reset_value)
        slider.setRange(minimum, maximum)
        slider.setValue(value)
        slider.setMinimumWidth(480)
        slider.setToolTip("Click the handle to reset")
        slider.setStyleSheet("QSlider::groove:horizontal { height: 12px; } QSlider::handle:horizontal { width: 24px; margin: -8px 0; }")
        slider.valueChanged.connect(on_change)
        slider.valueChanged.connect(lambda v: label.setText(text_for(v)))
        layout.addWidget(slider)
        entry = QSpinBox()
        entry.setRange(minimum, maximum)
        entry.setValue(value)
        entry.setKeyboardTracking(False)
        entry.setMaximumWidth(110)
        entry.valueChanged.connect(slider.setValue)
        slider.valueChanged.connect(entry.setValue)
        layout.addWidget(entry, alignment=Qt.AlignmentFlag.AlignCenter)
        buttons = QHBoxLayout()
        reset = QPushButton(reset_text)
        close = QPushButton("Done")
        # Move the dialog's own slider so its handle returns to the centre too.
        reset.clicked.connect(lambda: slider.setValue(reset_value))
        close.clicked.connect(dialog.accept)
        buttons.addWidget(reset)
        buttons.addStretch()
        buttons.addWidget(close)
        layout.addLayout(buttons)
        dialog.resize(560, 150)
        dialog.exec()

    def _open_speed_adjustment(self):
        bpm = self.project.bpm
        if bpm:
            self._slider_dialog(
                "Adjust Tempo", self.speed_slider.value(), self.speed_slider.minimum(), self.speed_slider.maximum(), round(bpm),
                lambda v: f"{v} BPM  ({v / bpm * 100:.0f}%)", self._slider_changed, f"Reset to {round(bpm)} BPM",
            )
            return
        self._slider_dialog(
            "Adjust Playback Speed", self.speed_slider.value(), SPEED_MIN, SPEED_MAX, 100,
            lambda v: f"{v}%  ({v / 100:.2f}x)", self._slider_changed, "Reset to 100%",
        )

    def _open_cents_adjustment(self):
        self._slider_dialog(
            "Fine Pitch Adjustment", self.pitch_cents.value(), -99, 99, 0,
            lambda v: f"{v:+d} cents", self.pitch_cents.setValue, "Reset to 0",
        )

    # ----- zoom and the time slider -----------------------------------------
    def _adjust_zoom(self, multiplier):
        self._set_zoom_factor(self.wave.zoom_factor * multiplier)

    def _set_zoom_factor(self, factor):
        center = self.engine.position_seconds if self.engine.playing else None
        self.wave.set_zoom(factor, center)
        self.zoom_label.setText(f"{self.wave.zoom_factor:.1f}x")
        self._sync_pan_slider()

    def _fit_zoom(self):
        self._set_zoom_factor(1.0)

    def _measures_toggled(self, on, save=True):
        from src.ui.notes_panel import StaffWidget
        if save:
            self.settings.setValue("wave/full_measures", bool(on))
        self.wave.full_measures = bool(on)
        StaffWidget.full_measures = bool(on)  # every score in every window, as the setting is the app's
        for window in [w for w in QApplication.topLevelWidgets() if isinstance(w, MainWindow) and w is not self]:
            window.wave.full_measures = bool(on)
            window.measures_box.blockSignals(True)
            window.measures_box.setChecked(bool(on))
            window.measures_box.blockSignals(False)
        self.wave.update()

    def _snap_toggled(self, on):
        self.settings.setValue("wave/snap_to_beat", bool(on))
        self.wave.snap_to_beat = bool(on)
        self.wave.update()

    def _pan_changed(self, value):
        self.wave.set_view_start_fraction(value / max(1, self.pan_slider.maximum()))
        if self._pan_scrub_active:
            self._seek(self.wave.view_center_time)
            if not self.engine.playing:
                self.engine.play()

    def _sync_pan_slider(self):
        # The handle width shows how much of the track is visible.
        page = max(1, round(self.PAN_UNITS / max(1.0, self.wave.zoom_factor)))
        self.pan_slider.blockSignals(True)
        self.pan_slider.setPageStep(page)
        self.pan_slider.setSingleStep(max(1, page // 10))
        self.pan_slider.setRange(0, self.PAN_UNITS - page)
        self.pan_slider.setValue(round(self.wave.view_start_fraction * self.pan_slider.maximum()))
        self.pan_slider.blockSignals(False)
        self.pan_slider.setEnabled(self.wave.zoom_factor > 1.001)
        self.zoom_label.setText(f"{self.wave.zoom_factor:.1f}x")

    def _begin_pan_scrub(self):
        if not self._audio_ready or self.wave.zoom_factor <= 1.001:
            return
        self._pan_scrub_active = True
        self._pan_scrub_was_playing = self.engine.playing
        self.engine.pause()
        scrub_speed = min(self.engine.speed, 0.25)
        self.engine.set_speed(scrub_speed)
        self.video.set_playback_rate(scrub_speed)
        self._seek(self.wave.view_center_time)
        self.engine.play()

    def _end_pan_scrub(self):
        if not self._pan_scrub_active:
            return
        self._pan_scrub_active = False
        self.engine.pause()
        self._set_speed(self.project.speed, persist=False)
        if self._pan_scrub_was_playing:
            self.engine.play()

    # ----- scrubbing --------------------------------------------------------
    def _begin_scrub(self):
        self._scrub_was_playing = self.engine.playing
        self.engine.pause()
        self.wave.slow_scrub = self.notes_dock.isVisible()
        if self.wave.slow_scrub:
            self.wave.fine_seconds_per_pixel = 0.008
        else:
            self.wave.fine_seconds_per_pixel = self.video.frame_duration / 4 if self.is_video else 0.005

    def _scrub_to(self, seconds):
        self.engine.seek(seconds)
        if self.is_video:
            self.video.seek(seconds)

    def _end_scrub(self):
        if self._scrub_was_playing:
            self.engine.play()
        self._scrub_was_playing = False

    # ----- trim -------------------------------------------------------------
    def _update_trim_button(self):
        self.btn_trim.setVisible(bool(self.wave.trim_mode))
        if self.wave.trim_mode:
            self.btn_trim.setText("Commit Trim")
            self.btn_trim.setToolTip("Use the handles' positions as the new start and end (Ctrl+T)")
        elif self._audio_ready and self._is_trimmed():
            self.btn_trim.setText("Untrim")
            self.btn_trim.setToolTip("Show the whole song again (Ctrl+T)")
        else:
            self.btn_trim.setText("Trim")
            self.btn_trim.setToolTip("Choose new start and end points (Ctrl+T)")

    def _trim_button(self):
        if not self._audio_ready:
            self._status("Open a song or video before trimming.")
            return
        track = self.project
        duration = self.engine.duration_seconds
        if self.wave.trim_mode:
            start, end = self.wave.trim_range
            self.wave.set_trim_mode(False)
            self._apply_trim(start, end)
            self._status(f"Trimmed to {format_time(start)} – {format_time(end)}" if self._is_trimmed() else "No trim set.")
        elif self._is_trimmed():
            self._apply_trim(0.0, duration)
            self._status("Showing the whole song again.")
        else:
            self.wave.set_trim(track.trim_start, track.trim_end if track.trim_end is not None else duration)
            self.wave.set_trim_mode(True)
            self._status("Drag the top handle for the start and the bottom handle for the end, then press Commit Trim.", 8000)
        self._update_trim_button()

    def _apply_trim(self, start, end):
        track = self.project
        track.trim_start, track.trim_end = start, end
        self.engine.set_trim(start, end)
        self.wave.set_trim(start, end, show_only_trim=self._is_trimmed())
        self._fit_zoom()
        if track.loop_start is not None:
            self._apply_loop(track.loop_start, track.loop_end)
        if not start <= self.engine.position_seconds <= end:
            self._seek(start)
        self._update_trim_button()
        self._schedule_persist()

    # ----- loops and markers ------------------------------------------------
    def _apply_loop(self, start, end):
        """Set the loop (clamped to the trim); returns False when nothing usable is left."""
        if start is not None and end is not None:
            track = self.project
            trim_end = track.trim_end if track.trim_end is not None else self.engine.duration_seconds
            start, end = max(track.trim_start, start), min(trim_end, end)
            if end - start <= 0.05:
                start = end = None
        else:
            start = end = None
        self.project.loop_start, self.project.loop_end = start, end
        beat_loop = getattr(self, "_beat_loop", None)
        if beat_loop is not None and (start, end) != beat_loop:
            # The beat repeated at half speed is let go: the speed goes back to what it was.
            self._beat_loop = None
            back, self._half_speed_from = self._half_speed_from, None
            if getattr(self, "_beat_pick", None) is None:
                self.notes_panel.pin_view(None, None)  # (a click on another beat keeps the view it just pinned)
            if back is not None:
                self._set_speed(back)
        self.engine.set_loop(start, end)
        self.wave.set_loop(start, end)
        self.notes_panel.set_loop(start, end)
        trainer = self._trainer_open()
        if trainer is not None:
            trainer.loop_changed()  # its curve follows the selection; a waiting Trainer starts now
        return start is not None

    def _set_loop(self, start, end):
        if not self._apply_loop(start, end):
            self._status("Choose a loop inside the trimmed part.")
            return
        if self._waiting_for_section:
            # Nothing starts yet: the player plays and adjusts the selection, then clicks Commit selection.
            self._show_commit_section()
        self._seek(self.project.loop_start)
        if not self.engine.playing:
            self.app.pause_others(self)
            self.engine.play()
        self._status(f"Loop: {format_time(self.project.loop_start)} – {format_time(self.project.loop_end)}"
                     " • drag the middle to move it, the edges to resize"
                     + (" • then click Commit selection to analyze it" if self._waiting_for_section else ""))
        self._schedule_persist()

    PREVIEW_SECONDS = 1.0

    def _loop_preview(self, kind, start, end):
        """While a loop is dragged: show it on both views, and let an edge be heard where it now is."""
        self.wave.set_loop(start, end)
        self.notes_panel.set_loop(start, end)
        if kind not in ("start", "end"):
            return
        window = (start, min(end, start + self.PREVIEW_SECONDS)) if kind == "start" else (max(start, end - self.PREVIEW_SECONDS), end)
        if self._preview is None:
            self._preview = {"playing": self.engine.playing, "restarted": 0.0}
            if not self.engine.playing:
                self.app.pause_others(self)
                self.engine.play()
        self.engine.set_loop(*window)
        now = time.monotonic()
        outside = not window[0] <= self.engine.position_seconds < window[1]
        if outside or (kind == "start" and now - self._preview["restarted"] > 0.2):
            self._preview["restarted"] = now
            self._seek(window[0])

    def _move_loop(self, start, end):
        # Keep playing while a loop is moved or resized; jump in only if the playhead is now outside it.
        preview, self._preview = self._preview, None
        if not self._apply_loop(start, end):
            return
        if preview and not preview["playing"]:
            self.engine.pause()
        if not self.project.loop_start <= self.engine.position_seconds < self.project.loop_end:
            self._seek(self.project.loop_start)
        self._status(f"Loop: {format_time(self.project.loop_start)} – {format_time(self.project.loop_end)}", 2500)
        self._schedule_persist()

    def _score_clear_loop(self):
        """A click on the score (or inside the selection on the waveform) clears the selection, except while the Trainer is open: there the selection is what's
        practised, so a click only plays from there (owner, 25 Nov: in score view the tempo stopped rising, as a
        click on the score had cleared the loop). A drag still makes a new selection."""
        if self._trainer_open() is None:
            self._clear_loop()

    def _clear_loop(self):
        if self.project.loop_start is None:
            return
        self._apply_loop(None, None)
        if self._waiting_for_section:
            self._show_commit_section()
        self._status("Loop cleared", 2500)
        self._schedule_persist()

    def _add_marker_at(self, time_seconds):
        if not self._audio_ready:
            return
        track = self.project
        if track.beats:
            menu = QMenu(self)
            add = menu.addAction("Add marker…")
            downbeat = menu.addAction("Make this the downbeat")
            chosen = menu.exec(QCursor.pos())
            if chosen == downbeat:
                self._set_downbeat_near(time_seconds)
                return
            if chosen != add:
                return
        label, ok = QInputDialog.getText(self, "New marker", f"Label at {format_time(time_seconds)}:")
        if ok:
            self.project.markers.append(Marker(time=time_seconds, label=label))
            self._refresh_markers()
            self._schedule_persist()

    def _beat_repeats(self):
        """Settings > Behaviors: a click on one beat repeats it at half speed (on unless turned off; never while the
        Trainer is open, where clicks keep the Trainer's selection)."""
        return (self.settings.value(BEAT_HALF_SPEED, True, type=bool) and self._trainer_open() is None
                and len(self.project.beats or []) >= 2)

    def _score_beat_picked(self, start, end):
        """A click on one beat, before the old selection is cleared: the score is kept just as it is on screen."""
        self._beat_pick = (start, end) if self._beat_repeats() else None
        if self._beat_pick is not None:
            self.notes_panel.pin_view(start, end)

    def _score_beat_clicked(self, start, end):
        """A beat clicked on the score: S then marks that beat (owner, 19 Nov). With Settings > Behaviors' beat repeat
        on (owner, 28 Nov 2026), the beat becomes the selection and repeats at half speed until the next click."""
        self._score_beat = (start, end)
        if getattr(self, "_beat_pick", None) != (start, end):
            return
        self._beat_pick = None
        if self.project.loop_start is not None:
            return  # the old selection stayed (it can't be cleared now): leave it be
        if not self._apply_loop(start, end):
            self.notes_panel.pin_view(None, None)
            return
        self._half_speed_from = self.engine.speed
        self._beat_loop = (self.project.loop_start, self.project.loop_end)
        self._set_speed(min(self._half_speed_from, BEAT_SPEED), persist=False)
        self.project.speed = self._half_speed_from  # what's saved is the speed it goes back to
        self._seek(start)
        if not self.engine.playing:
            self.app.pause_others(self)
            self.engine.play()
        self._status("Repeating one beat at half speed • click again to stop (Settings > Behaviors to turn this off)", 4000)

    def _forget_score_beat(self):
        self._score_beat = None

    def _add_section_marker(self):
        if not self._audio_ready:
            return
        track = self.project
        beat = getattr(self, "_score_beat", None)
        if beat is not None and track.loop_start is None:
            # Clicked into the score (owner, 19 Nov): S marks the start of the beat clicked; S on a later beat after
            # that marks the end of that beat, so the section holds both beats whole (and loops from the start of
            # the first to the end of the last). A selection (score selections are whole beats) is marked at both
            # ends, below, as before.
            start, end = beat
            opened = getattr(self, "_section_open", None)
            if opened is not None and start > opened + 1e-3 and any(abs(m.time - opened) < 1e-3 for m in track.markers):
                seconds, self._section_open = end, None
            else:
                seconds, self._section_open = start, start
            if not any(abs(marker.time - seconds) < 1e-3 for marker in track.markers):
                track.markers.append(Marker(time=seconds, label="", color=SECTION_COLOR))
            self._refresh_markers()
            self._schedule_persist()
            return
        # Where it's heard, not where the player has got to: the sound card and the speaker (Settings > Speaker delay)
        # are behind, so markers landed early (owner, 28 Nov 2026: "they are landing ahead of where I'm intending").
        times = [self._heard_now()]
        if track.loop_start is not None:
            # With a loop selected, mark both of its ends; once they have markers, S marks the current moment as usual.
            ends = [track.loop_start, track.loop_end]
            if not all(any(abs(marker.time - seconds) < 1e-3 for marker in track.markers) for seconds in ends):
                times = ends
        for seconds in times:
            if not any(abs(marker.time - seconds) < 1e-3 for marker in track.markers):
                track.markers.append(Marker(time=seconds, label="", color=SECTION_COLOR))
        self._refresh_markers()
        self._schedule_persist()

    def _heard_now(self):
        """The moment being heard: while playing, the speakers are behind the player by their delay."""
        return self.engine.heard_seconds if self.engine.playing else self.engine.position_seconds

    def _add_tap_mark(self):
        """B marks a beat where it's heard, as a guide; the beat finder doesn't use these."""
        if not self._audio_ready:
            return
        self.project.tap_marks.append(round(self._heard_now(), 3))
        self._refresh_tap_marks()
        self._schedule_persist()

    def _clear_tap_marks(self):
        self.project.tap_marks = []
        self._refresh_tap_marks()
        self._schedule_persist()

    def _refresh_tap_marks(self):
        self.wave.set_tap_marks(self.project.tap_marks)
        self.notes_panel.staff.set_tap_marks(self.project.tap_marks)

    def _marker_moved(self, index, seconds):
        if 0 <= index < len(self.project.markers):
            self.project.markers[index].time = seconds
            self._refresh_markers()
            self._schedule_persist()

    def _marker_menu(self, index, position):
        if not 0 <= index < len(self.project.markers):
            return
        marker = self.project.markers[index]
        kind = "section marker" if marker.color.lower() == SECTION_COLOR else "marker"
        menu = QMenu(self)
        # A label first, then Rename and Delete once it has one (owner, 14 Nov).
        name = menu.addAction("Rename…" if marker.label else "Add a label…")
        delete = menu.addAction(f"Delete {kind}")
        chosen = menu.exec(position)
        if chosen == delete:
            del self.project.markers[index]
            self._refresh_markers()
            self._schedule_persist()
        elif chosen == name:
            text, given = QInputDialog.getText(self, "Section label" if kind == "section marker" else "Marker label",
                                               "Name this section (e.g. Intro, Head, Solo):" if kind == "section marker" else "Label:",
                                               text=marker.label)
            if given:
                marker.label = text.strip()
                self._refresh_markers()
                self._schedule_persist()

    def _refresh_markers(self):
        self.wave.set_markers([(marker.time, marker.label, marker.color) for marker in self.project.markers])
        for sheet in self.notes_panel.findChildren(type(self.notes_panel.staff)):
            sheet.update()  # the markers show above the score and every instrument's staff too

    # ----- video ------------------------------------------------------------
    def _on_video_crop_changed(self, _active):
        self._schedule_persist()

    def _escape(self):
        if getattr(self, "_ireal_picking", False):
            self._set_ireal_picking(False)
            self._status("iReal Pro: not moved.", 4000)
        elif self.isFullScreen():
            self._exit_fullscreen()
        elif self.video.view.is_zoomed:
            self.video.view.clear_crop()

    def _toggle_side_by_side(self):
        on = not self._side_by_side
        self._side_by_side = on
        self.side_action.setChecked(on)
        self.btn_side.setChecked(on)
        # The controls wrap by themselves (FlowLayout), so the narrow left column needs nothing special for them.
        docks = (self.notes_dock, self.drums_dock, self.mixer_dock)
        showing = [dock.isVisible() for dock in docks]
        if on:
            self.root_layout.removeWidget(self.controls)
            # The waveform and its controls above, the score below, with a handle between them to drag
            # (owner, 14 Nov): either can take the whole space.
            top = QWidget()
            top_layout = QVBoxLayout(top)
            top_layout.setContentsMargins(0, 0, 0, 0)
            top_layout.setSpacing(0)
            for widget, stretch in ((self.wave, 1), (self.pan_slider, 0)):
                self.wave_layout.removeWidget(widget)
                top_layout.addWidget(widget, stretch)
            top_layout.addWidget(self.controls)
            # The score with the mixer at its right, next to its Mixer bar, as at the bottom; the drums below.
            self._side_row = QWidget()
            row = QHBoxLayout(self._side_row)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(0)
            for dock in docks:
                self.removeDockWidget(dock)
            row.addWidget(self.notes_dock, 1)
            row.addWidget(self.mixer_dock, 0)  # the mixer at its own narrow width
            bottom = QWidget()
            bottom_layout = QVBoxLayout(bottom)
            bottom_layout.setContentsMargins(0, 0, 0, 0)
            bottom_layout.setSpacing(0)
            bottom_layout.addWidget(self._side_row, 3)
            bottom_layout.addWidget(self.drums_dock, 2)
            # The same grip (dots) as the video's divider, so it's plain it can be dragged (owner, 15 Nov).
            split = self._side_split = GripSplitter(Qt.Orientation.Vertical)
            split.addWidget(top)
            split.addWidget(bottom)
            split.handle(1).setToolTip("Drag to give the waveform or the score more room, all the way to shut one")
            split.setCollapsible(0, True)
            split.setCollapsible(1, True)
            split.setSizes([300, 600])
            self.wave_layout.addWidget(split, 1)
            self.splitter.setOrientation(Qt.Orientation.Horizontal)
            self.splitter.insertWidget(0, self.wave_area)
        else:
            split = self._side_split
            self.wave_layout.removeWidget(split)
            for widget, stretch in ((self.wave, 1), (self.pan_slider, 0)):
                widget.setParent(None)
                self.wave_layout.addWidget(widget, stretch)
            self.controls.setParent(None)
            self.root_layout.addWidget(self.controls)
            self.root_layout.removeWidget(self.score_bar)
            self.root_layout.addWidget(self.score_bar)  # the score's bar stays at the very bottom
            for dock in docks:
                dock.setParent(None)
                self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
            split.deleteLater()
            self._side_split = None
            self._side_row = None
            self.splitter.setOrientation(Qt.Orientation.Vertical)
            self.splitter.insertWidget(1, self.wave_area)
        for dock, visible in zip(docks, showing):
            dock.setVisible(visible)
        self.splitter.setCollapsible(self.splitter.indexOf(self.wave_area), True)
        total = max(400, sum(self.splitter.sizes()))
        self.splitter.setSizes([total // 2, total // 2])

    def wave_follow_setting(self):
        if hasattr(self, "wave"):
            self.wave.follow_center = self.settings.value("waveform/follow", True, type=bool)

    def _on_video_ready(self):
        self.app.mark_video_played(self.project.media_path)
        self._retried_video = False
        if self._audio_ready:
            self.video.seek(self.engine.position_seconds)

    def _on_video_slow(self):
        path = self.project.media_path
        if not self.app.video_has_played(path) and not self.app.cache.converted_video(path) and self.settings.value("video/auto_convert", True, type=bool):
            self._video_failed = True
            self._start_conversion(path)
        else:
            self._status("The video is taking a long time to appear. Tools → Convert Video for Playback may help.", 15000)

    def _convert_current_video(self):
        if self.project.media_type != "video":
            QMessageBox.information(self, "Convert video", "Open a video first.")
            return
        self._start_conversion(self.project.media_path)

    def _on_video_failed(self, reason):
        if self.project.media_type != "video":
            return
        self._video_failed = True
        path = self.project.media_path
        log.warning("Video failed for %s: %s", path, reason)
        if self.app.video_has_played(path) and not self._retried_video:
            # It has worked before, so this is not the format: try once more.
            self._retried_video = True
            self._video_failed = False
            converted = self.app.cache.converted_video(path)
            self.video.load(str(converted or path))
            return
        if self.app.cache.converted_video(path):
            QMessageBox.warning(self, "Video", f"{reason}\n\nThe audio still works.")
            return
        if self.settings.value("video/auto_convert", True, type=bool):
            self._start_conversion(path)
            return
        answer = QMessageBox.question(
            self, "Video can't be shown",
            f"{reason}\n\nThe audio still works. Make a playable copy? Your file stays unchanged; "
            "the copy is kept in the cache for next time.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            self.video.hide()
            return
        self._start_conversion(path)

    def _start_conversion(self, path):
        self.video.show()
        token = self._load_token
        self.video.cancel_waiting()
        self.video.show_busy("Preparing video… This video needs a playable copy, once. You can play the audio now.")
        self._activity("video", "Preparing video…")

        began = time.monotonic()

        def show_progress(fraction):
            if token == self._load_token:
                done = f"{fraction * 100:.0f}%, " if fraction is not None else ""
                elapsed = int(time.monotonic() - began)
                self.video.show_busy(f"Preparing video… {done}{elapsed // 60}:{elapsed % 60:02d} so far. This happens once. You can play the audio now.")
                self._activity("video", f"Preparing video {fraction * 100:.0f}%" if fraction is not None else "Preparing video…")

        last = [0.0]

        def progress(fraction):
            now = time.monotonic()
            if now - last[0] > 0.5:
                last[0] = now
                self.relay.finished.emit(show_progress, fraction)

        def converted(result):
            self._activity("video")
            if token != self._load_token:
                return
            if isinstance(result, Exception):
                self.video.view.set_loading(False)
                QMessageBox.critical(self, "Conversion failed", str(result))
                return
            self._video_failed = False
            self.video.load(str(result))
        run_in_background(self.relay, lambda: self.app.cache.convert_video(path, progress), converted)

    def _toggle_video_window(self):
        if self._video_window is not None:
            self._reattach_video()
            return
        if self.project.media_type != "video" or not self.video.isVisible():
            QMessageBox.information(self, "Pop out video", "Open a video first.")
            return
        sizes = self.splitter.sizes()
        index = self.splitter.indexOf(self.video)
        placeholder = QWidget()
        placeholder.setStyleSheet("background: #181825;")
        self.splitter.insertWidget(index, placeholder)
        self._video_placeholder = placeholder
        self._splitter_sizes_before_detach = sizes
        window = VideoWindow(self)
        window.setCentralWidget(self.video)
        fit_to_screen(window, 900, 600)
        window.closeRequested.connect(self._reattach_video)
        self._video_window = window
        self._update_title()
        self.btn_video_window.setText("Return Video")
        window.show()

    def _reattach_video(self):
        window, placeholder = self._video_window, self._video_placeholder
        if window is None:
            return
        self._video_window = None
        self.video.setParent(None)
        index = self.splitter.indexOf(placeholder) if placeholder is not None else 0
        self.splitter.insertWidget(max(0, index), self.video)
        if placeholder is not None:
            placeholder.deleteLater()
        self._video_placeholder = None
        self.video.setVisible(self.project.media_type == "video")
        self.btn_video_window.setText("Pop Out Video")
        self.splitter.setSizes(self._splitter_sizes_before_detach or [420, 280])
        if not window.isHidden():
            window.close()
        window.deleteLater()

    # ----- saving and exporting ---------------------------------------------
    def _save(self):
        if not self.tracks:
            self._status("Nothing to save yet.")
            return
        if self.project_name:
            self._persist()
            self._status(f"Saved project “{self.project_name}”")
            return
        name, ok = QInputDialog.getText(self, "Save as project", "Project name:", text=self.project.name)
        name = name.strip()
        if not ok or not name:
            return
        if self.store.exists(name) and QMessageBox.question(
            self, "Replace project", f"A project called “{name}” already exists. Replace it?"
        ) != QMessageBox.StandardButton.Yes:
            return
        self.become_project(name)
        self._status(f"Saved project “{name}”")

    def _export(self, kind, looped):
        if not self._audio_ready:
            QMessageBox.information(self, "Export", "Open a song or video first.")
            return
        track = self.project
        if kind == "selection" and track.loop_start is None:
            # Nothing selected: offer everything that plays (owner, 30 Dec 2026: "ask 'export the whole track'").
            everything = "the trimmed part" if self._is_trimmed() else "the whole track"
            if QMessageBox.question(self, "Export", f"Nothing is selected. Export {everything}?",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.Yes) != QMessageBox.StandardButton.Yes:
                return
            kind = "trim"
        if kind == "selection":
            start, end, what = track.loop_start, track.loop_end, "selection"
        elif kind == "whole":
            start, end, what = 0.0, self.engine.duration_seconds, "full"
        else:
            start = track.trim_start
            end = track.trim_end if track.trim_end is not None else self.engine.duration_seconds
            what = "trimmed" if self._is_trimmed() else "full"

        dialog = QDialog(self)
        dialog.setWindowTitle("Export")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(f"Export {format_time(start)} – {format_time(end)}"))
        repeats = QSpinBox()
        repeats.setRange(2, 1_000_000)
        repeats.setValue(4)
        if looped:
            row = QHBoxLayout()
            row.addWidget(QLabel("Number of times to play it:"))
            row.addWidget(repeats)
            layout.addLayout(row)
        use_current = QCheckBox(
            f"Use current speed and pitch ({round(self.engine.speed * 100)}%, {self.engine.pitch_semitones:+.2f} st)"
        )
        use_current.setChecked(True)
        layout.addWidget(use_current)
        # How long the file will be (owner, 23 Dec 2026: "say how long it will be based on the number of repeats").
        length = QLabel()
        length.setStyleSheet("font-weight: 600;")
        layout.addWidget(length)

        def show_length():
            speed = self.engine.speed if use_current.isChecked() else 1.0
            loops = repeats.value() if looped else 1
            length.setText(f"The file will be {export_length_text(end - start, loops, speed)} long.")
            length.setProperty("seconds", export_seconds(end - start, loops, speed))
        repeats.valueChanged.connect(show_length)
        use_current.toggled.connect(show_length)
        show_length()
        # The format, asked here (owner, 23 Dec 2026: "ask what format you want on export (can convert mp4 to mp3)").
        form_row = QHBoxLayout()
        form_row.addWidget(QLabel("Save as:"))
        formats = QComboBox()
        for label, suffix in (EXPORT_FORMATS if track.media_type == "video" else EXPORT_FORMATS[1:]):
            formats.addItem(label, suffix)
        chosen = self.settings.value("export/format_video" if track.media_type == "video" else "export/format_audio",
                                     ".mp4" if track.media_type == "video" else ".mp3", type=str)
        formats.setCurrentIndex(max(0, formats.findData(chosen)))
        form_row.addWidget(formats)
        form_row.addStretch()
        layout.addLayout(form_row)
        # The mixer's sound (owner, 9 Dec 2026: the backing track, with the leads kept where chosen), while parts play.
        mixed = QCheckBox("Use the mixer's sound (what you hear now: its parts, levels and synth)")
        mixed.setChecked(True)
        if self._mix_for_export() is not None:
            layout.addWidget(mixed)
        clicks = self.engine.click_times()  # the mixer's Click, while it's on (owner, 30 Dec 2026: what's playing is exported)
        with_click = QCheckBox("Include the click")
        with_click.setChecked(clicks is not None)
        if clicks is not None:
            layout.addWidget(with_click)
        crop = self.video.view.normalized_crop if track.media_type == "video" else None
        keep_zoom = QCheckBox("Keep the video zoom")
        keep_zoom.setChecked(True)
        if crop:
            layout.addWidget(keep_zoom)
            formats.currentIndexChanged.connect(lambda: keep_zoom.setEnabled(formats.currentData() == ".mp4"))
        buttons = QHBoxLayout()
        buttons.addStretch()
        ok_button, cancel = QPushButton("Export…"), QPushButton("Cancel")
        ok_button.clicked.connect(dialog.accept)
        cancel.clicked.connect(dialog.reject)
        buttons.addWidget(ok_button)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        suffix = formats.currentData() or ".mp3"
        self.settings.setValue("export/format_video" if track.media_type == "video" else "export/format_audio", suffix)
        is_video = track.media_type == "video" and suffix == ".mp4"  # a video saved as MP3 and the like: its sound only
        loops = repeats.value() if looped else 1
        speed = self.engine.speed if use_current.isChecked() else 1.0
        semitones = self.engine.pitch_semitones if use_current.isChecked() else 0.0
        crop = crop if crop and keep_zoom.isChecked() and is_video else None
        name = f"{Path(track.media_path).stem} {what}{' x' + str(loops) if loops > 1 else ''}{suffix}"
        label = dict((s_, l_) for l_, s_ in EXPORT_FORMATS)[suffix]
        out, _ = QFileDialog.getSaveFileName(self, "Export as", str(Path(self.app.default_open_dir()) / name),
                                             f"{label} (*{suffix})")
        if not out:
            return
        if Path(out).suffix.lower() != suffix:
            out = str(Path(out).with_suffix(suffix)) if Path(out).suffix else out + suffix
        from src.features.video_export import export_selection
        self._activity("export", "Exporting…")
        source = track.media_path
        mix = self._mix_for_export() if mixed.isChecked() else None
        clicks = clicks if with_click.isChecked() else None

        def done(result):
            self._activity("export")
            if isinstance(result, Exception):
                QMessageBox.critical(self, "Export failed", str(result))
            else:
                self._status(f"Exported {Path(out).name}", 6000)
                self._good_moment()

        def work():
            if mix is None and clicks is None:
                return export_selection(source, out, start, end, loops=loops, is_video=is_video, speed=speed,
                                        semitones=semitones, crop=crop)
            from src.core.audio_engine import click_high, click_low
            from src.features import mix_render
            with tempfile.TemporaryDirectory(prefix="slowdreamer-mix-") as folder:
                wav = os.path.join(folder, "mix.wav") if mix else None
                if mix:
                    mix_render.render(wav, mix["parts"], source, start, end, mix["gains"], ORIGINAL, mix["kept"],
                                      mix["ffmpeg"], score=mix["score"])
                if clicks:
                    plain, clicked = os.path.join(folder, "plain.wav"), os.path.join(folder, "clicked.wav")
                    export_selection(source, plain, start, end, is_video=False, speed=speed, semitones=semitones, mixed_audio=wav)
                    mix_render.add_clicks(plain, clicked, *clicks, start, speed, click_high, click_low)
                    wav = clicked
                return export_selection(source, out, start, end, loops=loops, is_video=is_video, speed=speed,
                                        semitones=semitones, crop=crop, mixed_audio=wav, sound_ready=bool(clicks))
        run_in_background(self.relay, work, done)

    def _mix_for_export(self):
        """What Export needs to make the mixer's sound, or None while the recording plays as it is (not split, or
        every part as split with nothing kept, the Original full up and no synth)."""
        if not self.engine.playing_stems:
            return None
        stems = self._showing_stems or []
        gains = self.mixer_panel.gains()
        score = self.engine.score_sound() if gains.get(SCORE, 0.0) > 0.0 else None
        if (self.mixer_panel.plays_original() and gains.get(ORIGINAL) == 1.0 and score is None
                and not self.project.kept_original):
            return None
        from src.core.system import find_ffmpeg
        folded = {} if getattr(self, "_kept_leads", False) else self._folded_parts(stems)
        parts = [(folded.get(stem[0], stem[0]), stem[1]) for stem in stems]
        return {"parts": parts, "gains": gains, "score": score, "kept": list(self.project.kept_original or []),
                "ffmpeg": find_ffmpeg()}

    # ----- analysis ---------------------------------------------------------
    STEM_MODELS = {"standard": "htdemucs", "best": "htdemucs_ft", "six": "htdemucs_6s", "percussive": "percussive"}

    def _stems_key(self, model):
        return self.app.cache.key(self.project.media_path, f"stems-{model}")

    def _stems_manifest(self, model=None):
        """The finished stems for this song, from the cache: list of (name, wav, mono, loudness)."""
        for candidate in ([model] if model else ["htdemucs_6s", "htdemucs_ft", "htdemucs"]):  # six parts only exist if asked for
            cached = self.app.cache.lookup(self._stems_key(candidate))
            if cached is None:
                continue
            try:
                stems = json.loads(Path(cached).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if all(os.path.isfile(stem[1]) for stem in stems) and not all(os.path.isfile(stem[2]) for stem in stems):
                self._unpack_stems(candidate, stems)
            if all(os.path.isfile(stem[1]) and os.path.isfile(stem[2]) for stem in stems):
                # Using them counts for their files too, so they stay in the cache together.
                for stem in stems:
                    self.app.cache.lookup(f"{self._stems_key(candidate)}-{stem[0]}-wav")
                    self.app.cache.lookup(f"{self._stems_key(candidate)}-{stem[0]}-mono")
                if any(stem[1].lower().endswith(".wav") and "partial-" not in stem[1] for stem in stems):
                    self._shrink_old_split(candidate, stems)
                return stems
        return None

    def _shrink_old_split(self, model, stems):
        """A split saved before 2.9.6 is WAV: make it FLAC in the background (lossless, about half the room), once."""
        key = self._stems_key(model)
        busy = self.app.__dict__.setdefault("_shrinking", set())
        if key in busy:
            return
        busy.add(key)
        source = self.project.media_path

        def work():
            import soundfile as sf
            done = []
            for stem in stems:
                wav = Path(stem[1])
                if wav.suffix.lower() != ".wav":
                    continue
                flac = wav.with_suffix(".flac")
                sound, rate = sf.read(str(wav), dtype="float32", always_2d=True)
                partial = flac.with_suffix(".flac.partial")
                sf.write(str(partial), sound, rate, format="FLAC")
                os.replace(partial, flac)
                done.append((stem[0], str(wav), str(flac)))
            return done

        def finished(result):
            busy.discard(key)
            self._activity("shrink")
            if isinstance(result, Exception):
                log.warning("Couldn't shrink a saved split: %s", result)
                return
            changed = {name: flac for name, _wav, flac in result}
            updated = [[stem[0], changed.get(stem[0], stem[1]), *stem[2:]] for stem in stems]
            cache = self.app.cache
            for name, flac in changed.items():
                cache.adopt(f"{key}-{name}-wav", flac, source, max_age=31 * 24 * 3600)
            partial = cache.reserve(key, ".stems.json")
            Path(partial).write_text(json.dumps(updated), encoding="utf-8")
            cache.commit(key, partial, source, max_age=31 * 24 * 3600)
            for _name, wav, _flac in result:
                try:
                    os.remove(wav)
                except OSError:
                    pass
            log.info("Saved split made smaller: %d parts now FLAC", len(result))
        self._activity("shrink", "Saving the split in less room…")
        run_in_background(self.relay, work, finished)

    def _unpack_stems(self, model, stems):
        """A saved split whose quick mono copies were cleared: make them again from the saved parts (a few seconds)."""
        import soundfile as sf
        self._status("Unpacking the saved split…")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for name, saved, mono, _level in stems:
                if not os.path.isfile(mono):
                    sound, _rate = sf.read(saved, dtype="float32", always_2d=True)
                    sound.mean(axis=1).astype(np.float32).tofile(mono)
                    self.app.cache.adopt(f"{self._stems_key(model)}-{name}-mono", mono, self.project.media_path)
        except (OSError, RuntimeError) as error:
            log.warning("Couldn't unpack a saved split: %s", error)
        finally:
            QApplication.restoreOverrideCursor()

    def _storage_full_warning(self):
        """Saved work nearly fills (or has passed) its room: nothing is deleted by itself (owner, 19 Nov: "it should
        clue you in and give you the choice of what to erase or to increase the memory size")."""
        cache = self.app.cache
        used, room = cache.kept_bytes(), cache.kept_max_bytes
        full = used >= room
        if used < 0.9 * room or getattr(self.app, "_storage_warned", None) == ("full" if full else "nearly"):
            return
        self.app._storage_warned = "full" if full else "nearly"
        try:
            free = shutil.disk_usage(str(cache.root)).free / 1024 ** 3
        except OSError:
            free = None
        box = QMessageBox(self)
        box.setWindowTitle("Saved work is full" if full else "Saved work is nearly full")
        box.setText(f"Saved splits, notes and drums take {used / 1024 ** 3:.1f} GB of the {room / 1024 ** 3:.0f} GB you allowed"
                    + (f" ({free:.0f} GB free on the disk)" if free is not None else "") + ".\n\n"
                    "Nothing is deleted without asking. You can choose songs to delete, or give saved work more room.")
        storage = box.addButton("Choose what to delete…", QMessageBox.ButtonRole.ActionRole)
        more = box.addButton("Add 10 GB", QMessageBox.ButtonRole.ActionRole)
        if free is not None and free < 12:
            more.setEnabled(False)
            more.setToolTip("Not enough free space on the disk")
        box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is storage:
            self._show_storage()
        elif box.clickedButton() is more:
            gigabytes = int(round(room / 1024 ** 3)) + 10
            self.settings.setValue("cache/kept_gb", gigabytes)
            cache.kept_max_bytes = gigabytes * 1024 ** 3
            self._status(f"Saved work now has {gigabytes} GB of room.", 6000)

    def _show_storage(self):
        """View > Storage: each song with saved work, its size, and a Delete."""
        cache = self.app.cache
        dialog = QDialog(self)
        dialog.setWindowTitle("Storage")
        layout = QVBoxLayout(dialog)
        summary = QLabel()
        layout.addWidget(summary)
        listing = QListWidget()
        # Ctrl-click and Shift-click pick several songs to delete at once (owner, 15 Nov).
        listing.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        layout.addWidget(listing)

        def fill():
            listing.clear()
            for source, size in cache.sources().items():
                item = QListWidgetItem(f"{size / 1024 ** 3:6.2f} GB    {Path(source).name}")
                item.setData(Qt.ItemDataRole.UserRole, source)
                item.setToolTip(source)
                listing.addItem(item)
            summary.setText(f"Saved splits, notes and drums: {cache.kept_bytes() / 1024 ** 3:.1f} GB of {cache.kept_max_bytes / 1024 ** 3:.0f} GB "
                            "(change the room in Settings). Deleting a song's saved work means splitting it again next time.\n"
                            "Ctrl-click or Shift-click to pick several songs.")
            delete_all.setEnabled(listing.count() > 0)
            picked()
        row = QHBoxLayout()
        delete = QPushButton("Delete the selected song's saved work")
        delete_all = QPushButton("Delete all")
        delete_all.setToolTip("Delete the saved work of every song in the list")

        def picked():
            count = len(listing.selectedItems())
            delete.setText("Delete the selected song's saved work" if count <= 1 else f"Delete the {count} selected songs' saved work")
            delete.setEnabled(count > 0)
        listing.itemSelectionChanged.connect(picked)

        def forget(sources):
            if self.project.media_path in sources and self.engine.playing_stems:
                self._back_to_mix()
            for source in sources:
                cache.forget_source(source)
            fill()
            self._refresh_parts()

        def remove():
            sources = [item.data(Qt.ItemDataRole.UserRole) for item in listing.selectedItems()]
            if not sources:
                return
            if len(sources) == 1:
                question = f"Delete everything saved for {Path(sources[0]).name}? Its splits and notes will have to be made again."
            else:
                question = f"Delete everything saved for these {len(sources)} songs? Their splits and notes will have to be made again."
            if QMessageBox.question(dialog, "Storage", question) != QMessageBox.StandardButton.Yes:
                return
            forget(sources)

        def remove_all():
            sources = [listing.item(i).data(Qt.ItemDataRole.UserRole) for i in range(listing.count())]
            if not sources:
                return
            if QMessageBox.question(dialog, "Storage", f"Delete the saved work of all {len(sources)} songs? "
                                    "Their splits and notes will have to be made again.") != QMessageBox.StandardButton.Yes:
                return
            forget(sources)
        fill()
        delete.clicked.connect(remove)
        delete_all.clicked.connect(remove_all)
        row.addWidget(delete)
        row.addWidget(delete_all)
        row.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(dialog.accept)
        row.addWidget(close)
        layout.addLayout(row)
        dialog.resize(640, 420)
        dialog.exec()

    def _split_again_best(self):
        self._separate_stems(again=True)

    def _separate_stems(self, again=False, six=False, percussive=False):
        if not self._audio_ready or self.engine.original is None:
            QMessageBox.information(self, "Split instruments", "Open a song or video first.")
            return
        if self._stems_job is not None:
            self.app.analysis.cancel(self._stems_job)
            self._stems_finished()
            self._score_cancelled()
            self._stems_waiting = []
            self._status("Stopped splitting instruments.")
            self._back_to_whole_recording()
            return
        # A track is never split twice: finished splits come straight from the cache.
        wanted = self.STEM_MODELS["percussive"] if percussive else self.STEM_MODELS["six"] if six else self.STEM_MODELS["best"] if again else None
        existing = self._stems_manifest(wanted)
        if not existing and self._refuse_when_overloaded():
            return
        if existing:
            self._play_stems(existing)
            return
        if wanted:
            self._start_split(wanted, "play", None)
            return
        if not self._first_use("split"):  # the first press of the track still asks whole track or selection (21 Nov)
            return
        self._open_split_window()

    # ----- The Split window and its helper (owner, 17 Dec 2026) -----------------
    def _split_facts(self):
        """What the Split window's helper is told about the track (never the sound)."""
        track = self.project
        marks = sorted(track.markers or [], key=lambda m: m.time)
        length = self.engine.duration_seconds
        sections = [(m.time, marks[i + 1].time if i + 1 < len(marks) else length, m.label) for i, m in enumerate(marks)]
        stems = self._stems_manifest() or []
        try:
            saved = json.loads(self.settings.value(f"leads/{track.media_path}", "") or "{}")
        except (TypeError, ValueError):
            saved = {}
        return {"name": track.name or Path(track.media_path).stem, "length": length, "bpm": track.bpm,
                "sections": sections, "split": bool(stems), "parts": [stem[0] for stem in stems],
                "instruments": track.instruments, "saved_leads": saved}

    def _open_split_window(self, start="separate"):
        """Split Instruments… (and Take Out the Lead Instruments, Analyze's split): one window for every kind
        of split, with the helper beside it."""
        from src.ui.split_window import SplitWindow
        if not self._audio_ready or self.engine.original is None:
            QMessageBox.information(self, "Split", "Open a song or video first.")
            return
        track = self.project
        window = SplitWindow(self, self.settings, self._split_facts(),
                             lambda: (track.loop_start, track.loop_end) if track.loop_start is not None else None, start)

        def done():  # Start sets window.result; Cancel or closing leaves it None
            self.settings.setValue(f"leads/{track.media_path}", json.dumps(window.leads.saved()))
            if window.result and track is self.project:
                self._run_split_choice(window.result)
        self._open_beside(window, done)

    def _run_split_choice(self, result):
        choice = result["choice"]
        self._split_after = result.get("after") or None
        if choice == "rhythm":
            self._separate_stems(percussive=True)
            return
        if choice == "backing":
            self._take_out_leads(choice=result["leads"])
            return
        track = self.project
        track.instruments = result.get("instruments", "")
        track.instruments_asked = True
        self._schedule_persist()
        chosen_six = SIX_PART_SPLIT and wants_six_parts(track.instruments)
        model = self.STEM_MODELS["six" if chosen_six else "best" if result.get("quality") == "best" else "standard"]
        existing = self._stems_manifest(model)
        if existing and result.get("then") != "save":
            self._play_stems(existing)
            return
        if self._refuse_when_overloaded():
            return
        folder = None
        if result.get("then") == "save":
            folder = QFileDialog.getExistingDirectory(self, "Choose where to save the instrument files", self.app.default_open_dir())
            if not folder:
                return
        selection = None
        if result.get("selection_first") and track.loop_start is not None:
            selection = (track.loop_start, track.loop_end)
            self._analysis_started = True
            self._selection_goal = selection
        if selection:
            self._start_split(model, result.get("then") or "play", folder, selection=selection)
        else:
            self._start_split(model, result.get("then") or "play", folder)

    def _apply_split_after(self):
        """What the helper asked for once the parts play: parts muted at first, stretches of the untouched recording."""
        after, self._split_after = getattr(self, "_split_after", None), None
        if not after:
            return
        for name in after.get("mute") or []:
            for part, mute in self.mixer_panel.mutes.items():
                if (part == name or part == f"lead_{name}") and not mute.isChecked():
                    mute.click()
        for name in after.get("hear") or []:  # lead parts start muted: the Django window's wanted ones are heard
            mute = self.mixer_panel.mutes.get(name)
            if mute is not None and mute.isChecked():
                mute.click()
        for start, end in after.get("keep") or []:
            self.project.kept_original = kept_stretches.merged(self.project.kept_original, (start, end))
        if after.get("keep"):
            self._kept_changed("The untouched recording plays in the stretches the helper set")
        if after.get("loop"):
            self._set_loop(*after["loop"])  # the Django window's solo: Play and Export give just the solo

    # ----- The Django menu (owner, 23 Dec 2026) -----------------------------------
    def _django(self, want="django"):
        """Django menu: the Hot Club splits (src/ui/django_window.py), from one run of the recipe with Django's
        clean-up; the parts not wanted are muted and a solo becomes the selection."""
        from src.ui.django_window import DjangoWindow, after_for
        if not self._audio_ready or self.engine.original is None:
            QMessageBox.information(self, "Django", "Open a song or video first.")
            return
        if self._leads_stop is not None:
            self._take_out_leads(choice={})  # asks whether to stop the one running
            return
        track = self.project
        try:
            saved = json.loads(self.settings.value(f"leads/{track.media_path}", "") or "{}")
        except (TypeError, ValueError):
            saved = {}
        window = DjangoWindow(self, lambda: (track.loop_start, track.loop_end) if track.loop_start is not None else None,
                              saved, want)

        def done():
            if track is not self.project or window.choice is None:
                return
            self.settings.setValue(f"leads/{track.media_path}", json.dumps({**saved, **window.saved()}))
            self._split_after = after_for(window.want, window.choice)
            self._take_out_leads(choice=window.choice)
        self._open_beside(window, done)

    # ----- Take out the lead instruments (owner, 9 Dec 2026) ------------------
    def _leads_manifest(self, key):
        """A backing track made before with the same answers, from the cache: list of (name, saved, mono, level)."""
        cached = self.app.cache.lookup(key)
        if cached is None:
            return None
        try:
            stems = json.loads(Path(cached).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not all(os.path.isfile(stem[1]) for stem in stems):
            return None
        try:
            import soundfile as sf
            for _name, saved, mono, _level in stems:
                if not os.path.isfile(mono):
                    sound, _rate = sf.read(saved, dtype="float32", always_2d=True)
                    sound.mean(axis=1).astype(np.float32).tofile(mono)
        except (OSError, RuntimeError) as error:
            log.warning("Couldn't unpack a saved backing track: %s", error)
            return None
        return stems

    def _take_out_leads(self, choice=None):
        """Take Out the Lead Instruments: a backing track with the soloists taken out of the split. Without
        ``choice`` (the answers) it opens the Split window on Make a backing track."""
        import hashlib
        if not self._audio_ready or self.engine.original is None:
            QMessageBox.information(self, "Take out the lead instruments", "Open a song or video first.")
            return
        if self._leads_stop is not None:
            answer = QMessageBox.question(self, "Take out the lead instruments",
                                          "The lead instruments are still being taken out. Stop?")
            if answer == QMessageBox.StandardButton.Yes:
                self._leads_stop.set()
            return
        if choice is None:
            self._open_split_window("backing")
            return
        track = self.project
        name = "leads1-" + hashlib.sha1(json.dumps(choice, sort_keys=True).encode()).hexdigest()[:12]
        key = self.app.cache.key(track.media_path, name)
        cached = self._leads_manifest(key)
        if cached:
            self._play_stems(cached)
            return
        stems = self._stems_manifest()
        if stems and {"other", "bass", "drums"} <= {stem[0] for stem in stems} and not any("partial-" in stem[1] for stem in stems):
            self._run_leads(choice, key, stems)
            return
        if self._refuse_when_overloaded():
            return
        self._announce("Splitting the instruments first, then taking out the lead instruments.")
        self._start_split(self.STEM_MODELS["standard"], "play", None, then=lambda result: self._run_leads(choice, key, result))

    def _run_leads(self, choice, key, stems):
        """Runs the recipe in the background (each step its own low-priority process), then plays the parts."""
        if self._leads_stop is not None:
            return
        parts = {stem[0]: stem for stem in stems}
        if not {"bass", "drums"} <= set(parts):
            QMessageBox.critical(self, "Take out the lead instruments", "The split has no bass or drum part.")
            return
        token, path = self._load_token, self.project.media_path
        length = len(self.engine.original)
        out_dir = self.app.cache.root / key
        stop = threading.Event()
        self._leads_stop = stop
        began = time.monotonic()
        from src.core.system import find_ffmpeg
        ffmpeg = find_ffmpeg()

        def progress(value):
            fraction, label = value
            if self._leads_stop is not stop:
                return
            left = ""
            if fraction > 0.05:
                remaining = (time.monotonic() - began) * (1 - fraction) / fraction
                left = f", about {max(1, round(remaining / 60))} min left"
            self._activity("leads", f"Taking out the leads {fraction * 100:.0f}% ({label.lower()}){left}")

        def report(fraction, label):  # on the recipe's thread
            self.relay.finished.emit(progress, (fraction, label))

        def work():
            if choice["kind"] == "hotclub":
                other = [parts[n][1] for n in ("other", "guitar", "piano") if n in parts]
                return lead_recipes.hot_club(out_dir, other, choice["guitar"], choice["violin"], length, ffmpeg, stop, report,
                                             **({"clean": True} if choice.get("clean") else {}))
            melody = [stem[1] for stem in stems if stem[0] not in ("bass", "drums")]
            return lead_recipes.horns(out_dir, melody, choice["piano"], choice["horns"], length, ffmpeg, stop, report)

        def finished(result):
            if self._leads_stop is stop:
                self._leads_stop = None
            self._activity("leads")
            work_dir = out_dir / "work"
            try:
                if (work_dir / "log.txt").is_file():
                    shutil.copyfile(work_dir / "log.txt", out_dir / "log.txt")
            except OSError:
                pass
            shutil.rmtree(work_dir, ignore_errors=True)
            if isinstance(result, lead_recipes.Stopped):
                self._status("Stopped taking out the lead instruments.")
                return
            if isinstance(result, Exception):
                log.warning("Taking out the lead instruments failed: %s", result)
                QMessageBox.critical(self, "Take out the lead instruments", str(result))
                return
            cache = self.app.cache
            for name, flac, mono, _level in result:
                cache.adopt(f"{key}-{name}-wav", flac, path, max_age=31 * 24 * 3600)
                cache.adopt(f"{key}-{name}-mono", mono, path)
            manifest = [list(part) for part in result] + [["lead_" + n, *parts[n][1:]] for n in ("bass", "drums")]
            partial = cache.reserve(key, ".stems.json")
            Path(partial).write_text(json.dumps(manifest), encoding="utf-8")
            cache.commit(key, partial, path, max_age=31 * 24 * 3600)
            log.info("Lead instruments taken out (%s) in %.0f s", choice["kind"], time.monotonic() - began)
            if token == self._load_token:
                self._play_stems(manifest)
                self._announce("The backing track is ready: mute the lead parts in the mixer.")
                self._good_moment()
            else:
                self._status("The backing track for that song is ready (Analyze menu, Take Out the Lead Instruments).")

        log.info("Taking out the lead instruments (%s): %s", choice["kind"], choice)
        self._activity("leads", "Taking out the lead instruments…")
        self._announce("Taking out the lead instruments… It takes about 20 to 30 minutes; progress shows at the bottom right.")
        run_in_background(self.relay, work, finished)

    def _stems_finished(self):
        self._activity("stems")
        self._stems_job = None
        self._split_run = None
        self.btn_stems.setText("Split Instruments")
        self._layout_tools()
        QTimer.singleShot(0, self._continue_analysis)

    def _start_split(self, model, action, folder, then=None, selection=None):
        """Split the track; then play or save the parts, or hand them to ``then`` (for transcribing)."""
        track = self.project
        if not track.instruments and not track.instruments_asked and not NO_QUESTIONS:
            # However the split started (mixer bar, drums, an instrument's staff, a selection), ask once what's on the recording.
            track.instruments_asked = True
            text, given = QInputDialog.getText(self, "Split instruments", "What's on this recording? (optional, e.g. piano bass drums)\n"
                                               "It names the parts, leaves out the ones that aren't there.")
            if given and text.strip():
                track.instruments = text.strip()
                if wants_six_parts(track.instruments) and model in (self.STEM_MODELS["standard"], self.STEM_MODELS["best"]):
                    model = self.STEM_MODELS["six"]
            self._schedule_persist()
        if self._stems_job is not None:
            if then:
                self._stems_waiting.append(then)  # already splitting: carry on when it's done
            return
        self._stems_waiting = [then] if then else []
        self.btn_stems.setText("Splitting… (click to stop)")
        self._activity("stems", "Splitting instruments…")
        self._announce("Splitting instruments first, at best quality… Progress and time left show at the bottom right."
                       if then else "Splitting instruments… Progress shows at the bottom right.")
        self._layout_tools()
        began = time.monotonic()
        token, path, pcm = self._load_token, self.project.media_path, str(self.engine.original.filename)
        out_dir = str(self.app.cache.root / self._stems_key(model))
        key = self._stems_key(model)

        def progress(fraction):
            self.btn_stems.setText(f"Splitting {fraction * 100:.0f}% (click to stop)")
            left = ""
            if fraction > 0.03:
                remaining = (time.monotonic() - began) * (1 - fraction) / fraction
                left = f", about {max(1, round(remaining / 60))} min left" if remaining >= 60 else ", under a minute left"
            self._activity("stems", f"Splitting instruments {fraction * 100:.0f}%{left}")
            self._layout_tools()

        def done(success, result):
            self._stems_finished()
            if not success:
                self._score_cancelled()
                self._stems_waiting = []
                self._back_to_whole_recording()
                QMessageBox.critical(self, "Split instruments failed", str(result))
                return
            for name, wav, mono, _level in result:
                self.app.cache.adopt(f"{key}-{name}-wav", wav, path, max_age=31 * 24 * 3600)
                # The mono copy for playing is quick to make again from the saved part, so it counts as ordinary cache.
                self.app.cache.adopt(f"{key}-{name}-mono", mono, path)
            partial = self.app.cache.reserve(key, ".stems.json")
            Path(partial).write_text(json.dumps(result), encoding="utf-8")
            self.app.cache.commit(key, partial, path, max_age=31 * 24 * 3600)
            QTimer.singleShot(500, self._storage_full_warning)
            if token == self._load_token:
                self._refresh_parts()
            waiting, self._stems_waiting = self._stems_waiting, []
            if token != self._load_token:
                self._status("Instruments are ready for that track.")
            elif waiting:
                for step in waiting:
                    step(result)
            else:
                self._stems_ready(result, action, folder)
                self._good_moment()

            def remove_partial():  # once the mixer has let go of the selection's files
                for old in Path(out_dir).glob("partial-*"):
                    shutil.rmtree(old, ignore_errors=True)
            QTimer.singleShot(8000, remove_partial)
        # Smoother playback (the default) leaves most of the processor free; Faster uses what it can.
        smooth = self.settings.value("split/smooth", True, type=bool)
        threads = max(2, (os.cpu_count() or 4) // 4) if smooth else None
        if model == self.STEM_MODELS["percussive"]:
            self._stems_job = self.app.analysis.request("stems", (path, pcm, out_dir, model, threads), done, progress)
            return
        total = max(1, math.ceil(self.engine.duration_seconds / PIECE_SECONDS))
        run = {"model": model, "pcm": pcm, "out_dir": out_dir, "threads": threads, "total": total, "done": set(), "token": token, "action": action,
               "title": Path(path).stem, "done_callback": done, "began_pieces": (time.monotonic(), 0)}
        self._split_order(run, selection)
        self._split_run = run
        self._split_show(run)
        self._split_next()

    def _refresh_parts(self):
        """Offer only the parts really in this recording, once it has been split."""
        exists = self.tracks and os.path.isfile(self.project.media_path)  # a track whose file has moved has no parts
        if self.notes_panel.set_available_parts(self._stems_manifest() if exists else None):
            self._part_changed()

    def _stems_ready(self, stems, action, folder):
        if action == "save":
            self._copy_stems(stems, folder)
        else:
            self._play_stems(stems)

    def _copy_stems(self, stems, folder):
        title = Path(self.project.media_path).stem
        try:
            for name, wav, _mono, _level in stems:
                target = Path(folder) / f"{title}__{name}.wav"
                if wav.lower().endswith(".flac"):
                    import soundfile as sf
                    sound, rate = sf.read(wav, dtype="float32")
                    sf.write(str(target), sound, rate)  # saved as WAV, which every program opens
                else:
                    shutil.copy2(wav, target)
        except OSError as error:
            QMessageBox.critical(self, "Export stems", str(error))
            return
        QMessageBox.information(self, "Export stems", "Stems exported successfully.")

    FOLD_SHARE = 0.2  # a part under this share of the loudest part's level goes in with another part
    # Drums keep their own part down to this share (owner, 12 Dec: Chet Baker's "Have You Met Miss Jones" has brushes at
    # 13% of the loudest part, and they vanished into Other). An instrumental's empty drum part measures about 1%.
    DRUMS_FOLD_SHARE = 0.05

    def _folded_parts(self, stems):
        """{quiet part: the part it goes in with}: parts under FOLD_SHARE of the loudest join "Other" (or, when
        "Other" is itself quiet or missing, the loudest part)."""
        loudest = max((stem[3] for stem in stems), default=0.0) or 1.0
        quiet = {stem[0] for stem in stems
                 if stem[3] < loudest * (self.DRUMS_FOLD_SHARE if stem[0] == "drums" else self.FOLD_SHARE)}
        kept = [stem for stem in stems if stem[0] not in quiet]
        if not kept:
            return {}
        into = "other" if any(stem[0] == "other" for stem in kept) else max(kept, key=lambda stem: stem[3])[0]
        folded = {part: into for part in quiet}
        # An instrumental with horns: the split's "vocals" part is phrases of the horns it took for a voice, so it goes
        # in with them (owner, 24 Nov, Tenor Madness: "splitting the tenor sax between two tracks, tenor sax and
        # unknown").
        names = {stem[0] for stem in kept}
        if {"vocals", "other"} <= names and horns_without_voice(self.project.instruments):
            folded["vocals"] = "other"
        return folded

    def _play_stems(self, stems, partial=False):
        if self._released or self.engine.original is None:
            # The sound was let go while the window sat idle: bring it back, then set up the mixer.
            if self._released:
                self._restore_if_released(lambda: self._play_stems(stems, partial))
            return
        self._stems_partial = partial
        # A much quieter track is probably not a real part of the recording: it
        # stays in the mix so nothing is lost, but is labelled and listed last.
        loudest = max((stem[3] for stem in stems), default=0.0) or 1.0
        # A part with little sound in it (an instrumental's vocals, a piano part with only leakage) isn't a track of
        # its own: its sound goes in with another part, "Other" when there is one, so every track in the mixer has
        # sound on it and nothing is lost (owner, 19 Nov: "I don't want it to make a bunch of empty tracks").
        leads = bool(stems) and all(stem[0].startswith("lead_") for stem in stems)
        folded = {} if leads else self._folded_parts(stems)
        quiet = []
        empty = set(folded)
        arrays = {stem[0]: np.memmap(stem[2], dtype=np.float32, mode="r") for stem in stems}
        for part, into in folded.items():
            arrays[into] = np.add(arrays[into], arrays.pop(part)[:len(arrays[into])]) if len(arrays[part]) >= len(arrays[into])                 else np.add(arrays[into][:len(arrays[part])], arrays.pop(part))
        arrays[ORIGINAL] = self.engine.original  # the mixer's "Original recording"
        self.engine.set_stems(arrays)
        self._kept_leads = leads
        self._apply_kept()
        if self.mixer_panel.score_box.isChecked() and self._score_sound is not None:
            self.engine.set_score(self._score_sound, ORIGINAL)
        listed, absent = parts_from_list(self.project.instruments, [stem[0] for stem in stems])
        if leads:  # parts made by Take Out the Lead Instruments name themselves
            listed = {stem[0]: lead_recipes.part_label(stem[0]) for stem in stems}
        # Every part with real sound in it stays, listed or not: together they are the whole recording, so whatever
        # the list says, every note is somewhere (owner, 15 Nov: "the sax should have been SOMEWHERE"). The list only
        # names the parts; one with next to nothing in it is still left out below.
        absent = []
        # A saved name that is only words from the typed list was the list's label, not one typed in the mixer:
        # it follows the list (so an old misreading like "Bass sax" for the bass goes away).
        typed = (self.project.instruments or "").lower()
        self.project.part_names = {part: name for part, name in (self.project.part_names or {}).items()
                                   if not (name and name.lower() in typed and listed.get(part, name) != name)}
        # The same name on several parts came from the mouse wheel over the name boxes (owner, 4 Dec 2026: Ah-Leu-Cha
        # showed "Violin" four times): those parts go back to their own names, Drums, Bass, Other.
        counts = {}
        for name in self.project.part_names.values():
            counts[name] = counts.get(name, 0) + 1
        repeated = {part for part, name in self.project.part_names.items() if name and counts[name] > 1}
        if repeated:
            self.project.part_names = {p: n for p, n in self.project.part_names.items() if p not in repeated}
            for part in repeated:
                self.project.part_keys.pop(part, None)
            self.notes_panel.part_keys = {p: v[1] for p, v in self.project.part_keys.items() if v and v[1]}
            self.notes_panel.part_instruments = {p: v[0] for p, v in self.project.part_keys.items() if v}
            self._schedule_persist()
        if listed:
            stems_shown = [stem for stem in stems if stem[0] not in absent]  # only what the player listed
        else:
            stems_shown = stems
        stems_shown = [stem for stem in stems_shown if stem[0] not in empty] or stems_shown
        if listed:
            # A part with sound in it that the list names nothing for: "Unknown" (owner, 15 Nov), still there to hear.
            unknown = [stem[0] for stem in stems_shown if stem[0] not in listed]
            for number, name in enumerate(unknown, 1):
                listed[name] = "Unknown" if len(unknown) == 1 else f"Unknown {number}"
        self._list_labels = dict(listed)  # names that come from the list: not kept as if typed in the mixer
        self.mixer_panel.set_stems([stem[0] for stem in stems_shown if stem[0] not in quiet] + [q for q in quiet if q in {s[0] for s in stems_shown}], quiet, {**listed, **self.project.part_names}, self.project.part_clefs, self.project.part_octaves)
        self._showing_stems = stems
        if leads:
            # Taken out to make a backing track: the leads start muted (kept stretches still play them, owner 9 Dec 2026).
            for name, mute in self.mixer_panel.mutes.items():
                if name not in lead_recipes.BACKING_PARTS and not mute.isChecked():
                    mute.click()
        if not partial:
            self._apply_split_after()
        self._parts_changed()
        self._open_mixer()
        self._status("Now playing the separated instruments.")

    def _reset_part_names(self):
        """Right-click on the mixer > Reset instrument names: every part back to its own name (Drums, Bass, Other, or
        the instrument list's), and no instrument chosen for it (owner, 4 Dec 2026)."""
        if not self.tracks:
            return
        self.project.part_names = {}
        self.project.part_keys = {}
        self.notes_panel.part_keys = {}
        self.notes_panel.part_instruments = {}
        self._schedule_persist()
        if self._showing_stems:
            self._play_stems(self._showing_stems, self._stems_partial)
            self._parts_changed()

    def _change_instruments(self):
        """Right-click on the mixer: what's on the recording, to name the parts and leave out the ones not there."""
        if not self.tracks:
            return
        track = self.project
        text, given = QInputDialog.getText(self, "Instruments", "What's on this recording? (e.g. tenor bass drums)\n"
                                           "It names the parts and leaves out the ones that aren't there.", text=track.instruments or "")
        if not given:
            return
        track.instruments = text.strip()
        track.instruments_asked = True
        self._schedule_persist()
        stems = self._showing_stems
        if stems:
            self._play_stems(stems, self._stems_partial)  # renamed and re-chosen straight away
            if wants_six_parts(track.instruments) and not {"guitar", "piano"} & {stem[0] for stem in stems}:
                self._status("To get guitar or piano on their own, split again (Analyze menu): this split has no separate guitar and piano.", 10000)

    def _mixer_bar(self):
        """The bar beside the score: opens or closes the mixer, offering to split if there is nothing to mix yet."""
        if self.mixer_dock.isVisible():
            self.mixer_dock.hide()
        elif self.engine.playing_stems or (self.tracks and self._stems_manifest()):
            self._show_mixer()
        elif self._stems_job is not None:
            self._status("Still splitting: the mixer will be ready when it's done.")  # clicking here must not stop the split
        elif self._audio_ready:
            # Not split: the original and Score notes, with a button to split (owner, 17 Nov).
            self.mixer_panel.set_plain()
            self._open_mixer()
        else:
            self._separate_stems()

    # ----- Score notes: the score played back (owner, 17 Nov) ------------------
    DRUM_SOUNDS = {62: "hihat_foot", 65: "kick", 72: "snare", 74: "tom", 77: "ride", 79: "hihat", 81: "cymbal"}

    def _score_notes(self, on):
        if on:
            if self._score_sound is not None and self._score_signature == self._score_state():
                # Got ready in advance, after the split (owner, 20 Nov): plays straight away.
                self.engine.set_score(self._score_sound, ORIGINAL)
            else:
                self._score_signature = None
                self._score_changed()
            self._score_watch.start()
        else:
            self._score_watch.stop()
            self.engine.set_score(None, ORIGINAL)
            self._activity("score sound")
        self.mixer_panel._emit()

    def _score_parts(self):
        """What the score shows now, as (piano notes, drum hits): the notes as they were played, not where the score
        writes them (owner, 22 Nov: "they should play the real version, not whatever it's quantized to"), each
        instrument that's on (split) or the one score, at the recording's own pitch. Drum hits carry how hard they
        were played."""
        panel = self.notes_panel
        shift = panel.transpose  # the score is written at the shifted pitch; the sound is shifted again as it plays
        piano, drums = [], []
        found = {round(t, 2): strength for t, _name, strength, *_rest in (getattr(self.drums_panel, "hits", None) or [])}

        def add(sheet, notes, percussion=False):
            for note in notes:
                start, length = note[0], max(0.05, note[1] - note[0])
                if percussion:
                    drums.append((start, self.DRUM_SOUNDS.get(note[2], "snare"), found.get(round(start, 2), note[4] if len(note) > 4 else None)))
                else:
                    piano.append((start, length, note[2] - shift, note[4] if len(note) > 4 else 0.8))

        sheets = panel.part_area.sheets
        if sheets:
            skips = self.mixer_panel.synth_skips()  # muted, not soloed, or turned off in the mixer
            for name, sheet in sheets.items():
                if name in skips:
                    continue
                add(sheet, sheet.notes if sheet.percussion else sheet.written_notes(), sheet.percussion)
        else:
            staff = panel.staff
            add(staff, staff.written_notes())
            hits = getattr(self.drums_panel, "hits", None) or []
            for t, name, *rest in hits:  # drums found on the track, as played
                drums.append((t, name, rest[0] if rest else None))
        return piano, drums

    def _score_state(self):
        panel, staff = self.notes_panel, self.notes_panel.staff
        sheets = panel.part_area.sheets
        def notes_key(notes):
            return hash(tuple((round(n[0], 3), round(n[1], 3), n[2]) for n in notes))  # what's there, not which list
        parts = tuple((name, notes_key(sheet.notes)) for name, sheet in sheets.items())
        return (notes_key(staff.notes), parts, staff.quantize, staff.subdivision, staff.even, staff.swing,
                tuple(map(tuple, staff.quantize_spans)), len(staff.beats), staff.beats[0] if staff.beats else None,
                panel.transpose, len(getattr(self.drums_panel, "hits", []) or []), tuple(staff.single_spans or ()),
                tuple(sorted(self.mixer_panel.synth_skips())))

    def _score_changed(self, prepare=False):
        """While Score notes is on: when what the score shows changes (filters, quantize, an instrument turned
        off), sound it again. ``prepare``: get it ready in advance while it's off (after a split), so turning it on
        plays at once."""
        if not (self.mixer_panel.score_box.isChecked() or prepare) or not self._audio_ready or self._score_rendering:
            return
        state = self._score_state()
        if state == self._score_signature:
            return
        self._score_signature = state
        piano, drums = self._score_parts()
        if not piano and not drums:
            self.engine.set_score(None, ORIGINAL)
            self._status("Play synth: there are no notes on the score yet.")
            return
        self._score_rendering = True
        self._score_number += 1
        number, length = self._score_number, self.engine.duration_seconds
        self._activity("score sound", "Getting the synth ready…" if prepare and not self.mixer_panel.score_box.isChecked() else "Play synth: getting ready…")

        def work():
            from src.features.score_sound import render
            try:
                sound = render(piano, drums, length)
            except Exception as error:
                sound = error
            try:
                self._scoreRendered.emit(number, sound)
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True, name="score sound").start()

    def _score_ready(self, number, sound):
        self._score_rendering = False
        self._activity("score sound")
        if number != self._score_number:
            return
        if isinstance(sound, Exception):
            if self.mixer_panel.score_box.isChecked():
                self._status(f"Play synth didn't work: {sound}")
            return
        self._score_sound = sound
        if not self.mixer_panel.score_box.isChecked():
            return  # ready for when it's turned on
        self.engine.set_score(sound, ORIGINAL)
        self.mixer_panel._emit()

    def _open_mixer(self):
        """Show the mixer at its own width: narrow strips side by side, the score keeps the rest (owner, 15 Nov)."""
        self.mixer_dock.show()
        width = self.mixer_panel.sizeHint().width() + 8
        if self._side_row is None:
            self.resizeDocks([self.mixer_dock], [width], Qt.Orientation.Horizontal)

    def _show_mixer(self):
        if self.engine.playing_stems:
            self._open_mixer()
            return
        stems = self._stems_manifest() if self.tracks else None
        if not stems:
            QMessageBox.information(self, "Mixer", "Use Split Instruments first.")
            return
        self._play_stems(stems)

    def _parts_changed(self):
        """The one mixer decides what is heard and what the score shows: each instrument that's on gets a staff."""
        stems = self._showing_stems
        if not stems:
            return
        labels = self.mixer_panel.labels()
        self.notes_panel.pitch_page.set_parts([(name, label) for name, label in labels.items() if name != "drums"])
        made = getattr(self, "_list_labels", {})
        self.project.part_names = {name: label for name, label in labels.items()
                                   if label != name.capitalize() and label != made.get(name)}  # only names typed in the mixer
        clefs, octaves = self.mixer_panel.clefs(), self.mixer_panel.octaves()
        self.project.part_clefs, self.project.part_octaves = clefs, octaves
        self._schedule_persist()
        goal = self._selection_goal
        if self._stems_partial and goal is None:
            return  # note finding on a part that's mostly silence would be saved as the part's real notes
        # Mute and Solo decide what's heard and what the score shows (owner, 18 Nov). A part muted later keeps its
        # notes and its staff, only hidden, so muting and unmuting never rebuilds the score (that drew odd things).
        heard = set(self.mixer_panel.heard())
        order = ("vocals", "melody", "guitar", "piano", "other", "bass")
        in_mixer = set(self.mixer_panel.rows)
        for name in [n for n in self._part_keys if n not in in_mixer]:
            self.app.analysis.forget(self._part_keys.pop(name))  # taken off the mixer
        for name in order:
            if name in heard and name not in self._part_keys and self._part(stems, name):
                self._part_keys[name] = self.app.analysis.register_track(self.project.media_path, self._part(stems, name), self.engine.duration_seconds,
                                                                         name, slow=self._listening_speed(name))
        # A split selection (owner, 21 Nov: "do the splits for that section and display the split score"): its parts'
        # notes are found in the selection only, as the rest of each part is silence until the split is done; once it
        # is, they carry on from the finished parts.
        span = self.app.analysis.only_spans.get(self.project.media_path)
        for name, key in self._part_keys.items():
            notes = self.app.analysis.tracks.get(key)
            if notes is None or not self._part(stems, name):
                continue
            notes.pcm_path = self._part(stems, name)
            if self._stems_partial:
                inside = notes.chunk_range(goal[0], goal[1] - 0.001)  # a selection ending on a piece's edge stops there
                notes.only = inside & notes.chunk_range(*span) if span else inside
            else:
                notes.only = notes.chunk_range(*span) if span else None
        chosen = [(name, labels.get(name, name.capitalize()), clefs.get(name, "grand"), octaves.get(name, 0))
                  for name in order if name in self._part_keys and self._part(stems, name)]
        # Drums in drum notation at the bottom, unless the drum grid is open (owner, 11 Nov).
        drums = (("drums" in heard or "drums" in self.notes_panel.part_area.sheets) and self._part(stems, "drums")
                 and not self.drums_dock.isVisible())
        if drums:
            chosen.append(("drums", labels.get("drums", "Drums"), "drums", 0))
        # An instrument gets its staff once all its notes are found: a staff filling in bit by bit was distracting
        # (owner, 15 Nov). Meanwhile the bottom right says how far each has got.
        shown = [part for part in chosen if part[0] != "drums" and self._part_ready(part[0])]
        # The drum staff waits too (owner, 20 Nov: it showed while everything else was still being worked on): only
        # once the split is finished and every other instrument that's heard has its staff.
        others_done = all(self._part_ready(part[0]) for part in chosen if part[0] != "drums" and part[0] in heard)
        shown = [part for part in chosen if part[0] == "drums" and not getattr(self, "_stems_partial", False) and others_done] + shown
        shown.sort(key=lambda part: chosen.index(part))
        waiting = [part for part in chosen if part[0] in heard and part not in shown
                   and not (part[0] == "drums" and getattr(self, "_stems_partial", False))]
        # The first score stays until every instrument heard has its notes, then the split score takes over in one go
        # (owner, 17 Dec 2026: "Don't hide the initial score until the note finding is finished and prepared to show
        # the split score"). Before, it went as soon as the split began, leaving a waiting message.
        if waiting:
            shown = []
        self.notes_panel.set_parts_waiting(bool(waiting))
        rebuilt = {part[0] for part in shown} != set(self.notes_panel.part_area.sheets)
        area = self.notes_panel.part_area
        if rebuilt:
            area.setUpdatesEnabled(False)  # new staves are drawn once they're filled, not half-made
        self.notes_panel.show_parts(shown or None)
        self.notes_panel.set_quantize_spans(self.project.quantize_spans)
        if drums:
            self._show_drum_staff(stems)
        for name, _label, _clef, _octave in shown:
            if name != "drums":
                self._part_notes_updated(self._part_keys[name], True)
        self.notes_panel.set_parts_shown(heard)
        if rebuilt:
            QTimer.singleShot(250, lambda: area.setUpdatesEnabled(True))
        self._show_parts_progress()
        if shown and not waiting and not getattr(self, "_stems_partial", False):
            # Every staff is written: the synth gets ready now, so it plays at once when turned on (owner, 20 Nov).
            QTimer.singleShot(1500, lambda: self._score_changed(prepare=True))

    def _heard_changed(self):
        """Mute or Solo: the staves of what's heard show, the rest hide. Only a part never written out yet (muted
        from the start, say) needs its notes found first."""
        stems = self._showing_stems
        if not stems:
            return
        heard = set(self.mixer_panel.heard())
        # A part shown by Solo or Unmute takes the Staff options' one clef, when one is chosen (owner, 1 Dec 2026:
        # "other" soloed with "treble only" chosen still had a bass clef). Only a part on both clefs: one given its own
        # single clef on its mixer strip keeps it.
        shown_before = getattr(self, "_heard_before", None)
        self._heard_before = set(heard)
        one_clef = self.notes_panel.clef_box.currentData()
        rows = self.mixer_panel.rows
        both = {name for name in heard - (shown_before or set()) if name in rows and rows[name][3].currentData() == "grand"}
        if one_clef in ("treble", "bass") and shown_before is not None and both:
            if self.mixer_panel.set_staff(one_clef, names=both, emit=False):
                self._parts_changed()
                return
        sheets = self.notes_panel.part_area.sheets
        new = [name for name in heard if self._part(stems, name)
               and (name not in self._part_keys if name != "drums" else name not in sheets and not self.drums_dock.isVisible())]
        if new:
            self._parts_changed()
        else:
            self.notes_panel.set_parts_shown(heard)

    def _part_ready(self, name):
        """All this instrument's notes are found (or the selection asked for first is done, or note finding is off)."""
        track = self.app.analysis.tracks.get(self._part_keys.get(name))
        return track is not None and (track.progress >= 1.0 or not self.app.analysis.enabled
                                      or (self._selection_goal is not None and not self._selection_chunks_left(track)))

    # Where each drum sits on a drum staff (as a MIDI note on the treble lines), and which get a cross.
    DRUM_PLACES = {"hihat_foot": 62, "kick": 65, "snare": 72, "tom": 74, "ride": 77, "hihat": 79, "open_hat": 79, "cymbal": 81}
    DRUM_CROSSES = {62, 77, 79, 81}

    def _show_drum_staff(self, stems):
        """The drum part as drum notation: from the drums found (finding them first if needed)."""
        key = self.app.cache.key(self.project.media_path, "drums3")
        cached = self.app.cache.lookup(key)
        hits = None
        if cached is not None:
            try:
                hits = [tuple(hit) for hit in json.loads(Path(cached).read_text(encoding="utf-8"))]
            except (OSError, ValueError):
                hits = None
        sheet = self.notes_panel.part_area.sheets.get("drums")
        if sheet is None:
            return
        sheet.x_heads = self.DRUM_CROSSES
        if hits is None:
            if self._drums_job is None:
                self._find_drums(key, stems)  # the staff fills in when they're found
            return
        notes = [(t, t + 0.1, self.DRUM_PLACES.get(name, 72), 1.0, 1.0, 0.0) for t, name, *_rest in hits]
        sheet.set_notes(sorted(notes))

    def _refresh_part_notes(self):
        for key in list(self._part_keys.values()):
            self._part_notes_updated(key, always=True)

    def _part_notes_updated(self, key, always=False):
        name = next((part for part, known in self._part_keys.items() if known == key), None)
        track = self.app.analysis.tracks.get(key)
        if name is None or track is None:
            return
        self._show_parts_progress()
        if name not in self.notes_panel.part_area.sheets:
            if self._part_ready(name):
                QTimer.singleShot(0, self._parts_changed)  # its notes are all in: its staff now
            return
        now = time.monotonic()
        if always or track.progress >= 1.0 or not self.engine.playing or now - self._last_parts_refresh > 3.0:
            self._last_parts_refresh = now
            # Every note, unless a filter is on (owner, 10 Nov): the same filters as the main score.
            self.notes_panel.set_part_notes(name, self.notes_panel.filter_part(track.events, name))

    def _show_parts_progress(self):
        """Each instrument's notes are found one after another, which can take a while: say so at the bottom right,
        so an empty staff doesn't look broken (owner, 15 Nov: "there's no status bar that it's doing anything")."""
        labels = {"vocals": "Vocals", "melody": "Melody", "guitar": "Guitar", "piano": "Piano", "other": "Keys and others", "bass": "Bass"}
        waiting = []
        for name, key in self._part_keys.items():
            track = self.app.analysis.tracks.get(key)
            if track is not None and track.progress < 1.0:
                waiting.append(f"{labels.get(name, name.capitalize())} {track.progress * 100:.0f}%")
        text = "Finding each instrument's notes: " + ", ".join(waiting) if waiting else None
        if self._activities.get("parts") != text:
            self._activity("parts", text)

    def _clear_parts(self):
        self._showing_stems = None
        for key in self._part_keys.values():
            self.app.analysis.forget(key)
        self._part_keys = {}
        self._activity("parts")
        self.notes_panel.set_parts_waiting(False)
        self.notes_panel.show_parts(None)

    def _back_to_mix(self):
        self.engine.set_stems(None)
        self.wave.set_kept([])
        self._score_signature = None  # Score notes, if on, goes back in
        self.mixer_dock.hide()
        self._clear_parts()

    def _export_stems(self):
        stems = self._stems_manifest() if self.tracks else None
        if not stems:
            QMessageBox.information(self, "Export stems", "Use Split Instruments first.")
            return
        folder = QFileDialog.getExistingDirectory(self, "Choose where to save the instrument files", self.app.default_open_dir())
        if folder:
            self._copy_stems(stems, folder)

    # ----- misc -------------------------------------------------------------
    def _show_shortcuts(self):
        QMessageBox.information(
            self, "Shortcuts",
            "Space: play / pause\n"
            "Ctrl+O: open songs or videos (or drag files onto the window)\n"
            "Ctrl+S: save (as a project)\n"
            "Ctrl+T: Trim → Commit Trim → Untrim\n"
            "S: add a section marker (with a loop: at both of its ends)\n"
            "Left / Right: step one frame\n"
            "F11: full screen, Esc: leave full screen or zoom\n"
            "Video: left drag zooms, right drag moves, wheel zooms, Ctrl+Z / Ctrl+Y go back and forward\n\n"
            "Waveform:\n"
            "  Click: jump there (leaves a loop)\n"
            "  Drag across: make a loop\n"
            "  Drag the middle of a loop: move it\n"
            "  Drag a loop edge: change its start or end\n"
            "  Drag the red playhead: scrub (hold Shift for frame-by-frame)\n"
            "  Drag a marker: move it; right-click a marker: delete it\n"
            "  Right-click elsewhere: add a labelled marker\n"
            "  Double-click: play from there\n"
            "  Mouse wheel: zoom around the time marker or loop\n"
            "  Click the pink band between two section markers: loop that section\n"
            "  Ctrl+click the next band: add it; Shift+click a band: add every section up to it\n\n"
            "Speed slider: 5% steps; click its handle to return to 100%"
        )

    def _show_about(self):
        QMessageBox.about(self, "About SlowDreamer", f"SlowDreamer\nVersion {__version__}")

    def _open_settings(self):
        self.app.open_settings(self)

    def playback_bpm(self):
        """The music's tempo as it plays now (its BPM at this speed), or None before the beat is found."""
        track = self.project
        if not (track.beats and track.bpm):
            return None
        return track.bpm * self.engine.speed

    def _show_metronome(self):
        """The Metronome button (owner, 24 Nov 2026): a metronome window at the playback tempo."""
        from src.ui.metronome_window import MetronomeWindow
        if self._metronome is None:
            self._metronome = MetronomeWindow(self)
        if not self._metronome.engine.playing:
            self._metronome.follow(self.playback_bpm(), self.project.per_bar if self.project.beats else None, bool(self.project.compound))
        self._metronome.show()
        self._metronome.raise_()
        self._metronome.activateWindow()

    def _toggle_fullscreen(self):
        if self.isFullScreen():
            self._exit_fullscreen()
        else:
            self._was_maximized_before_fullscreen = self.isMaximized()
            self.showFullScreen()
            self.btn_fullscreen.setText("Exit full screen")

    def _exit_fullscreen(self):
        if self.isFullScreen():
            self.showMaximized() if self._was_maximized_before_fullscreen else self.showNormal()
            self.btn_fullscreen.setText("Full screen")

    def _close_song(self):
        """X with something open: close it and keep the program open for the next song."""
        self._close_beside()
        self._persist()
        self.tracks = []
        self.active = -1
        self.project_name = None
        self._unload_media()
        self.notes_dock.hide()
        self.drums_dock.hide()
        self._refresh_tabs()
        self._update_title()
        self._update_trim_button()
        self.wave.set_message("Open a song or video (Ctrl+O), or drag files here")

    def closeEvent(self, event):
        # The last window stays open and empty; any other simply closes.
        others = [window for window in self.app.windows if window is not self]
        if not self._force_close and not others and (self.tracks or self.project_name):
            self._close_song()
            event.ignore()
            return
        self._close_beside()
        self._persist()
        self.timer.stop()
        self._idle_timer.stop()
        self.engine.stop()
        self.video.unload()
        self._forget_notes()
        if self._stems_job is not None:
            self.app.analysis.cancel(self._stems_job)
            self._stems_job = None
        self._split_run = None
        if self._video_window is not None:
            self._video_window.closeRequested.disconnect()
            self._video_window.close()
        self.app.window_closed(self)
        super().closeEvent(event)
