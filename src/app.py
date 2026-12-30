"""Application controller: every window shares one process, store and cache."""

import copy
import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QSlider, QComboBox, QDialog, QTabWidget, QWidget, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox,
    QPushButton, QSpinBox, QVBoxLayout, QGroupBox,
)

from src.core import youtube_block
from src.core.analysis import AnalysisService
from src.core.media_cache import MediaCache
from src.core.project import Project, ProjectStore
from src.core.updates import ON as UPDATES_ON
from src.ui.main_window import BEAT_HALF_SPEED, MainWindow, _Relay, is_media, media_type

log = logging.getLogger("slowdreamer")
OUTPUT_POLL_SECONDS = 30  # only when Windows won't send speaker-change notifications
SETTLE_SECONDS = 2.0  # a speaker change is looked at once Windows has said nothing more for this long
MIN_SWITCH_GAP = 10.0  # seconds between two moves to a new speaker

BLOCK_INFO = (
    "The goal of SlowDreamer is to have a very effective slowdowner that works with all sorts of files. "
    "While it will work with different streaming media, much of its best functionality will not work. "
    "Additionally, while practicing, the creators find that staying offline is very beneficial. "
    "We don't want to offer an additional way to get online and waste time. "
    "So if you'd like, you can choose to block streaming media functionality for as long as you like. "
    "Buy, borrow, burn or download the audio and video you want to work on and have a concentrated "
    "experience with it if it so pleases you."
)
BLOCK_UNITS = (("minutes", 60), ("hours", 3600), ("days", 86400), ("weeks", 7 * 86400))
BLOCK_FEATURES = (("youtube", "Streaming (YouTube)", BLOCK_INFO), ("notes", "Note finder", None), ("rhythm", "Rhythm finder and drums", None))


class SlowDreamerApp:
    def __init__(self, qt_app, icon=None):
        self.qt_app = qt_app
        self.icon = icon
        self.store = ProjectStore(Path.home() / ".slowdreamer" / "projects.db")
        self.settings = QSettings("SlowDreamer", "SlowDreamer")
        self.cache = MediaCache(kept_max_bytes=self.settings.value("cache/kept_gb", 40, type=int) * 1024 ** 3)
        self.analysis = AnalysisService(self.cache)
        self.analysis.enabled = not self.blocked("notes")
        self.windows = []
        from src.ui.tip_card import Tips
        self.tips = Tips(self.settings)
        # A newer version on GitHub (core/updates.py): only the built Windows and Mac apps look.
        from src.core.updates import Updates
        from src.version import __version__
        self.updates = Updates(self.settings, __version__)
        self._update_looking, self._update_relay = False, _Relay()
        self._update_timer = QTimer()
        self._update_timer.timeout.connect(self.check_updates)
        if getattr(sys, "frozen", False) and not os.environ.get("SD_NO_ANALYSIS_QUESTION") and not os.environ.get("SD_SELFTEST"):
            self._update_timer.start(15_000)  # a look at the date; GitHub is asked once a day
        self.analyze_shown = set()  # tracks the Analyze window has opened beside this session
        from src.ui.widgets import apply_app_style
        apply_app_style(qt_app)  # blue-on-grey scroll bars everywhere
        from src.ui import learning
        learning.learning().set_on(self.settings.value("learning_mode", False, type=bool))
        self.youtube_window = None
        # Blocks end by themselves; check now and then.
        self._block_timer = QTimer()
        self._block_timer.timeout.connect(self.apply_blocks)
        self._block_timer.start(60_000)
        qt_app.aboutToQuit.connect(self._shutdown)
        self._silenced = False
        qt_app.commitDataRequest.connect(self._session_ending)
        # Bluetooth and speaker delay (owner, 20 Nov): the output playing now decides it. When Windows changes speaker
        # (headphones come and go), every player moves to the new one. Windows says so itself (OutputWatcher): asking
        # it every 4 seconds made the sound click on a slower laptop, in other programs too (owner, 5 Dec).
        self._speaker = None
        self._output_id = None
        self._output_looking = False
        self._output_watcher = None
        self._last_output_poll = 0.0
        self._output_found = None  # (id, name) from the last look, decided on the screen thread
        self._output_settle_at = time.monotonic()  # the first look records where the players are
        self._output_skipped = None
        self._last_output_switch = 0.0
        if not os.environ.get("SD_NO_SPEAKER_CHECK"):
            from src.core import output_device
            watcher = output_device.OutputWatcher()
            if watcher.start():
                self._output_watcher = watcher
        self._speaker_timer = QTimer()
        self._speaker_timer.timeout.connect(self.apply_speaker_delay)
        self._speaker_timer.start(1000)  # only looks at a flag: costs nothing
        QTimer.singleShot(1500, self.apply_speaker_delay)
        # Remembered for this run only; a cold start uses the default folder.
        self.last_open_dir = None

    def check_updates(self):
        """Ask GitHub once a day, in the background; then say so in a quiet moment."""
        if not self.updates.look_due() and self.updates.show_due():  # never on yesterday's answer
            for window in self.windows:
                if window.show_update(self.updates.found):
                    self.updates.later()  # left unanswered, it counts as Not now
                    break
        if self._update_looking or not self.updates.look_due() or not self.windows:
            return
        from src.core.updates import newest
        from src.ui.main_window import run_in_background
        self._update_looking = True

        def done(result):
            self._update_looking = False
            if not isinstance(result, Exception):  # offline: tried again in half an hour
                self.updates.looked(result)
            else:
                self._update_timer.stop()
                QTimer.singleShot(30 * 60_000, lambda: self._update_timer.start(15_000))
        run_in_background(self._update_relay, newest, done)

    def apply_speaker_delay(self):
        """Every window's player allows for the delay measured for the output playing now."""
        from src.ui import speaker_delay
        if os.environ.get("SD_NO_SPEAKER_CHECK"):
            return
        self._follow_output()
        if self._speaker is None:
            self._speaker = speaker_delay.output_name()  # once; read again only when the speaker changes
        seconds = speaker_delay.delay_ms(self.settings, self._speaker) / 1000.0
        for window in self.windows:
            window.engine.extra_delay = seconds

    def _follow_output(self):
        """Move every player to the speaker Windows chose, when it changed (Bluetooth connected, cable plugged in).

        Owner's laptop, 7 Dec: the log showed a switch about once a second between "TX410 Stereo", "TX410 Hands-Free"
        and the laptop speakers. Restarting the sound library touches every device, the speaker's microphone included,
        which puts a Bluetooth speaker into phone-call mode (Hands-Free); Windows reports that as a new speaker, and
        following it restarted the library again. Now a change is looked at only once Windows has been quiet for
        ``SETTLE_SECONDS``, a phone-call (Hands-Free) output is never followed, going back to the speaker already in use
        does nothing, and switches are at least ``MIN_SWITCH_GAP`` apart."""
        import threading
        from src.core import output_device
        now = time.monotonic()
        watcher = self._output_watcher
        if watcher is not None:
            if watcher.changed:
                watcher.changed = False
                self._output_settle_at = now + SETTLE_SECONDS
            due = self._output_settle_at is not None and now >= self._output_settle_at
        else:
            # Windows wouldn't send notifications: ask it now and then, but rarely (each question can click).
            due = now - self._last_output_poll >= OUTPUT_POLL_SECONDS
        if self._output_found is not None:
            self._output_decide(*self._output_found)
        if not due or self._output_looking:
            return
        self._output_settle_at = None
        self._last_output_poll = now

        def look():
            try:
                self._output_found = output_device.default_output()  # decided on the screen thread, next tick
            finally:
                self._output_looking = False
        self._output_looking = True
        threading.Thread(target=look, daemon=True).start()

    def _output_decide(self, device_id, name):
        """Whether to move to the default output Windows names now."""
        from src.core import output_device
        self._output_found = None
        if device_id is None or device_id == self._output_id:
            return
        if self._output_id is None:
            self._output_id = device_id  # the first look: where the players already are
            return
        if output_device.is_hands_free(name):
            if self._output_skipped != device_id:
                log.info("Windows chose %s (phone-call sound): staying on the speaker in use", name)
                self._output_skipped = device_id
            return
        if time.monotonic() - self._last_output_switch < MIN_SWITCH_GAP:
            self._output_found = (device_id, name)  # again next tick, once the gap has passed
            return
        self._output_id = device_id
        self._output_skipped = None
        self._last_output_switch = time.monotonic()
        self.switch_output()

    def switch_output(self):
        """Close every player's sound, read the outputs afresh and reopen on the system's default, playing on."""
        from src.core import audio_engine, output_device
        log.info("Playback device changed: switching to it")
        # Every player lets go first (song windows, the metronome, speaker-delay clicks): restarting the library under a
        # live stream freed memory its sound thread was using (access violation, owner's laptop, 7 Dec).
        open_ones = []
        for player in audio_engine.players():
            try:
                if player.let_go_of_output():
                    open_ones.append(player)
            except Exception as error:
                log.error("Could not close a sound output: %s", error)
        try:
            output_device.refresh_library()
        except Exception as error:
            log.error("Could not read the outputs again: %s", error)
        for player in open_ones:
            try:
                player.take_new_output()
            except Exception as error:
                log.error("Could not open the new output: %s", error)
        self._speaker = None  # its name (and speaker delay) read again now
        from src.ui import speaker_delay
        self._speaker = speaker_delay.output_name()
        log.info("Now playing through %s", self._speaker)

    def _pause_all(self):
        for window in self.windows:
            if window.engine.playing:
                window.engine.pause()

    # ----- windows ----------------------------------------------------------
    def new_window(self, project_name=None):
        window = MainWindow(self, project_name)
        if self.icon is not None:
            window.setWindowIcon(self.icon)
        self.windows.append(window)
        window.showMaximized()
        window.apply_blocks()
        return window

    def window_closed(self, window):
        if window in self.windows:
            self.windows.remove(window)

    def pause_others(self, playing_window):
        for window in self.windows:
            if window is not playing_window:
                window.pause()

    def _session_ending(self, _manager=None):
        """Windows is restarting or shutting down: save and close the sound now, and let every window close.

        The last window with a song normally stays open (it only closes the song), which held up Qt's quitting, so
        Windows ended the app by force with its sound still playing: "SlowDreamer.exe - Application Error ... the
        memory could not be read" (owner's Windows 10 laptop, 5 Dec).
        """
        for window in self.windows:
            window._force_close = True
        self._save_and_silence()
        self.qt_app.session_over = True  # the Quit that follows leaves at once (main._Application.event)

    def _shutdown(self):
        self._save_and_silence()
        if self.youtube_window is not None:
            self.youtube_window.close()
        self.analysis.stop()
        self.store.close()

    def _save_and_silence(self):
        """Save every window and close its sound (the windows aren't always closed one by one before the app goes)."""
        if self._silenced:
            return
        self._silenced = True
        self._speaker_timer.stop()
        self._block_timer.stop()
        for window in list(self.windows):
            try:
                window._persist()
            except Exception as error:
                log.error("Could not save %s on closing: %s", getattr(window, "project_name", ""), error)
            for step in (window.timer.stop, window.engine.stop, window.video.unload):
                try:
                    step()
                except Exception:
                    pass

    def blocked(self, feature):
        return youtube_block.block_until(self.settings, feature)

    def apply_blocks(self):
        self.analysis.enabled = not self.blocked("notes")
        if not self.analysis.enabled:
            self.analysis.forget_all()
        for window in self.windows:
            window.apply_blocks()

    @staticmethod
    def format_time(until):
        return f"{datetime.fromtimestamp(until):%A %d %B %Y, %H:%M}"

    def quit(self):
        for window in list(self.windows):
            window._force_close = True
            window.close()
        if self.youtube_window is not None:
            self.youtube_window.close()
        self.qt_app.quit()

    # ----- files ------------------------------------------------------------
    def default_open_dir(self):
        if self.last_open_dir and Path(self.last_open_dir).is_dir():
            return self.last_open_dir
        configured = self.settings.value("default_open_dir", "", type=str)
        candidate = Path(configured).expanduser() if configured else Path.home() / "Desktop"
        if candidate.is_dir():
            return str(candidate)
        desktop = Path.home() / "Desktop"
        return str(desktop if desktop.is_dir() else Path.home())

    def remember_recent(self, path):
        self.last_open_dir = str(Path(path).parent)
        paths = self.settings.value("recent_files", [], type=list)
        paths = [item for item in paths if os.path.normcase(item) != os.path.normcase(path)]
        paths.insert(0, path)
        self.settings.setValue("recent_files", paths[:24])

    def open_paths(self, paths, source=None):
        """Open files: into an empty window, as project tabs, or each in a new window."""
        folders = [path for path in paths if os.path.isdir(path)]
        for folder in folders:
            tracks = sorted(str(item) for item in Path(folder).rglob("*") if item.is_file() and is_media(item))
            if not tracks:
                continue
            target = source if source is not None and source.project_name else None
            if target is not None:
                question = f"Add {len(tracks)} tracks from “{Path(folder).name}” to project “{target.project_name}”?"
                if QMessageBox.question(target, "Add folder", question) == QMessageBox.StandardButton.Yes:
                    target.add_tracks(tracks)
                    self.last_open_dir = folder
            elif QMessageBox.question(source, "Open folder", f"Make a new project “{Path(folder).name}” from its {len(tracks)} tracks?") == QMessageBox.StandardButton.Yes:
                self.last_open_dir = folder
                name = self._unique_project_name(Path(folder).name)
                self.store.save_set(name, [], 0)
                window = self._target_window(source)
                window.load_project(name, [Project(name=Path(t).stem, media_path=t, media_type=media_type(t)) for t in tracks], 0)
        paths = [path for path in paths if path not in folders]
        missing = [path for path in paths if not os.path.isfile(path)]
        paths = [path for path in paths if os.path.isfile(path) and is_media(path)]
        if missing:
            QMessageBox.warning(source, "File not found", "Could not find:\n" + "\n".join(missing))
        if not paths:
            return
        self.last_open_dir = str(Path(paths[0]).parent)
        if source is not None and source.project_name:
            names = "\n".join(Path(path).name for path in paths)
            answer = QMessageBox.question(
                source, "Add to project?",
                f"Add to project “{source.project_name}”?\n\n{names}\n\n"
                "Yes adds them as tabs in this window; No opens them in new windows.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
            )
            if answer == QMessageBox.StandardButton.Cancel:
                return
            if answer == QMessageBox.StandardButton.Yes:
                source.add_tracks(paths)
                return
        elif source is not None and source.is_empty:
            source.open_media(paths.pop(0))
        for path in paths:
            # A file already open on its own just comes to the front.
            existing = next((w for w in self.windows if not w.project_name and w.tracks
                             and os.path.normcase(w.project.media_path) == os.path.normcase(path)), None)
            if existing is not None:
                existing.raise_()
                existing.activateWindow()
            else:
                self.new_window().open_media(path)

    # ----- projects ---------------------------------------------------------
    def _unique_project_name(self, name):
        candidate, number = name, 2
        while self.store.exists(candidate):
            candidate, number = f"{name} {number}", number + 1
        return candidate

    # ----- memory of what works on this computer ----------------------------
    def performance_mode(self):
        return self.settings.value("performance", "auto", type=str)

    @property
    def auto_latency_level(self):
        # 0.1 s: room for the screen being busy (owner, 14 Nov: it can't glitch). A two-core laptop (four threads or
        # fewer, like the owner's 2015 XPS 13) starts at 0.2 s: there the background work shares the cores the sound needs.
        first = 2 if (os.cpu_count() or 4) <= 4 else 1
        return self.settings.value("auto_latency_level", first, type=int)

    def set_auto_latency_level(self, level):
        self.settings.setValue("auto_latency_level", level)

    def video_has_played(self, path):
        return self.store._media_key(path) in self.settings.value("played_videos", [], type=list)

    def mark_video_played(self, path):
        if not path:
            return
        key = self.store._media_key(path)
        played = self.settings.value("played_videos", [], type=list)
        if key not in played:
            self.settings.setValue("played_videos", (played + [key])[-1000:])

    def switch_project(self, window, name):
        """Show another project in this window; the current one is already saved."""
        for other in self.windows:
            if other is not window and other.project_name == name:
                other.raise_()
                other.activateWindow()
                window._refresh_project_combo()
                return
        choice = window.keep_working_choice(f"Open project “{name}”")
        window._refresh_project_combo()
        if choice is None:
            return
        tracks, active = self.store.load_set(name)
        if choice == "new":
            other = self.new_window()  # this window's track keeps being worked on
            other.load_project(name, tracks, active)
            other.raise_()
            return
        window._persist()
        window._unload_media()
        window.load_project(name, tracks, active)

    def _target_window(self, source):
        return source if source is not None and source.is_empty else self.new_window()

    def new_project(self, source=None):
        has_song = source is not None and bool(source.tracks)
        dialog = QDialog(source)
        dialog.setWindowTitle("New project")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Project name:"))
        name_edit = QLineEdit()
        layout.addWidget(name_edit)
        include = QCheckBox("Include current song")
        include.setChecked(has_song)
        include.setEnabled(has_song)
        layout.addWidget(include)
        buttons = QHBoxLayout()
        buttons.addStretch()
        create, cancel = QPushButton("Create"), QPushButton("Cancel")
        create.setDefault(True)
        create.clicked.connect(dialog.accept)
        cancel.clicked.connect(dialog.reject)
        buttons.addWidget(create)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)
        dialog.resize(380, 120)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name = name_edit.text().strip()
        if not name:
            return
        if self.store.exists(name):
            QMessageBox.information(source, "New project", f"There is already a project called “{name}”. Choose another name.")
            return
        if include.isChecked() and not source.project_name:
            # The single-song window becomes the project: no reload, no duplicate.
            self.store.save_set(name, source.tracks, max(0, source.active))
            source.become_project(name)
            return
        tracks = [copy.deepcopy(source.project)] if include.isChecked() else []
        self.store.save_set(name, tracks, 0)
        window = self._target_window(source)
        window.load_project(name, tracks, 0)
        window.raise_()

    def delete_project(self, source=None):
        names = self.store.list_names()
        if not names:
            QMessageBox.information(source, "Delete project", "There are no saved projects.")
            return
        current = source.project_name if source is not None and source.project_name in names else names[0]
        name, ok = QInputDialog.getItem(source, "Delete project", "Project to delete:", names, names.index(current), False)
        if not ok:
            return
        if QMessageBox.question(
            source, "Delete project", f"Delete project “{name}”? Its songs stay on your computer."
        ) != QMessageBox.StandardButton.Yes:
            return
        self.store.delete(name)
        for window in self.windows:
            if window.project_name == name:
                window.leave_project()
        if source is not None:
            source.statusBar().showMessage(f"Deleted project “{name}”", 4000)

    # ----- YouTube ----------------------------------------------------------
    def youtube_blocked_until(self):
        return youtube_block.block_until(self.settings)

    def open_youtube(self, source=None):
        until = self.youtube_blocked_until()
        if until:
            QMessageBox.information(source, "YouTube is blocked", f"You blocked YouTube until {self.format_time(until)}.")
            return
        # The track stays open but stops, so YouTube isn't playing over it.
        for window in self.windows:
            window.pause()
        if self.youtube_window is None:
            from src.ui.youtube_window import YouTubeWindow
            self.youtube_window = YouTubeWindow()
            self.youtube_window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            self.youtube_window.destroyed.connect(lambda: setattr(self, "youtube_window", None))
            if self.icon is not None:
                self.youtube_window.setWindowIcon(self.icon)
            self.youtube_window.setWindowState(Qt.WindowState.WindowMaximized)  # only when first opened: later it stays as the player left it
        self.youtube_window.show()
        self.youtube_window.raise_()
        self.youtube_window.activateWindow()

    # ----- settings ---------------------------------------------------------
    def open_settings(self, source):
        dialog = QDialog(source)
        dialog.setWindowTitle("SlowDreamer Settings")
        layout = QVBoxLayout(dialog)
        tabs = QTabWidget()
        layout.addWidget(tabs, 1)

        general = QWidget()
        general_layout = QVBoxLayout(general)
        general_layout.addWidget(QLabel("Folder to start in when opening files (after the first file, the last folder is used):"))
        row = QHBoxLayout()
        configured = self.settings.value("default_open_dir", "", type=str) or str(Path.home() / "Desktop")
        folder_edit = QLineEdit(configured)
        row.addWidget(folder_edit, 1)
        browse = QPushButton("Browse…")
        row.addWidget(browse)
        general_layout.addLayout(row)
        performance_row = QHBoxLayout()
        performance_row.addWidget(QLabel("Performance:"))
        performance = QComboBox()
        performance.addItem("Auto (adjusts to this computer)", "auto")
        performance.addItem("High (quickest response)", "high")
        performance.addItem("Low (for slower computers)", "low")
        performance.setCurrentIndex(max(0, performance.findData(self.performance_mode())))
        performance_row.addWidget(performance)
        performance_row.addStretch()
        general_layout.addLayout(performance_row)
        split_row = QHBoxLayout()
        split_row.addWidget(QLabel("While splitting instruments:"))
        split_speed = QComboBox()
        split_speed.addItem("Smoother playback (the split takes longer)", True)
        split_speed.addItem("Faster split (the music may glitch while it runs)", False)
        split_speed.setCurrentIndex(0 if self.settings.value("split/smooth", True, type=bool) else 1)
        split_row.addWidget(split_speed)
        split_row.addStretch()
        general_layout.addLayout(split_row)
        follow_row = QHBoxLayout()
        follow_row.addWidget(QLabel("When zoomed in on the waveform:"))
        follow = QComboBox()
        follow.addItem("Keep the time marker centred and scroll the waveform", True)
        follow.addItem("Keep the waveform still and move the time marker", False)
        follow.setCurrentIndex(0 if self.settings.value("waveform/follow", True, type=bool) else 1)
        follow_row.addWidget(follow)
        follow_row.addStretch()
        general_layout.addLayout(follow_row)
        convert = QCheckBox("Automatically make a playable copy of videos Windows can't show")
        convert.setChecked(self.settings.value("video/auto_convert", True, type=bool))
        general_layout.addWidget(convert)
        prepare = QCheckBox("Prepare note guesses in the background when a file opens")
        prepare.setChecked(self.settings.value("notes/prepare", True, type=bool))
        general_layout.addWidget(prepare)
        cache_row = QHBoxLayout()
        cache_label = QLabel()

        def show_cache():
            cache_label.setText(f"Cache: {self.cache.size_bytes() / 1024 ** 3:.2f} GB (cleans itself)")
        show_cache()
        clear_cache = QPushButton("Clear cache")
        clear_cache.clicked.connect(lambda: (self.cache.clear(), show_cache()))
        cache_row.addWidget(cache_label)
        cache_row.addWidget(clear_cache)
        cache_row.addStretch()
        general_layout.addLayout(cache_row)
        room_row = QHBoxLayout()
        room_row.addWidget(QLabel("Disk space for saved splits and notes:"))
        room = QSlider(Qt.Orientation.Horizontal)
        room.setRange(1, 40)  # steps of 5 GB
        room.setValue(max(1, round(self.settings.value("cache/kept_gb", 40, type=int) / 5)))
        room.setToolTip("Each split song takes about 0.5 to 0.8 GB. When this fills up, you're asked what to delete or to give it more room: nothing is deleted without asking")
        room_label = QLabel()
        room.valueChanged.connect(lambda v: room_label.setText(f"{v * 5} GB (using {self.cache.kept_bytes() / 1024 ** 3:.1f} GB)"))
        room.valueChanged.emit(room.value())
        room_row.addWidget(room, 1)
        room_row.addWidget(room_label)
        general_layout.addLayout(room_row)
        general_layout.addStretch()
        tabs.addTab(general, "General")

        # Behaviors (owner, 28 Nov 2026: "Make it an option in a new settings menu 'behaviors' to shut this off").
        behaviors = QWidget()
        behaviors_layout = QVBoxLayout(behaviors)
        beat_half = QCheckBox("Clicking one beat on the score selects it and repeats it at half speed (to hear single notes)")
        beat_half.setToolTip("A drag over two or more beats makes a selection as usual. Clicking again, inside or outside, "
                             "ends it and the speed goes back to what it was.")
        beat_half.setChecked(self.settings.value(BEAT_HALF_SPEED, True, type=bool))
        behaviors_layout.addWidget(beat_half)
        updates = QCheckBox("Tell me when a newer SlowDreamer is available")
        updates.setToolTip("Asks GitHub at most once a day which version is newest. Nothing about you is sent, and nothing "
                           "is downloaded or installed by itself.")
        updates.setChecked(self.updates.on())
        behaviors_layout.addWidget(updates)
        behaviors_layout.addStretch()
        tabs.addTab(behaviors, "Behaviors")

        blocks = QWidget()
        blocks_layout = QVBoxLayout(blocks)
        for feature, title, info in BLOCK_FEATURES:
            box = QGroupBox(title)
            box_layout = QVBoxLayout(box)
            status = QLabel()
            status.setWordWrap(True)
            top = QHBoxLayout()
            top.addWidget(status, 1)
            if info:
                icon = QLabel("ⓘ")
                icon.setStyleSheet("font-size: 18px;")
                icon.setToolTip(f"<p>{info}</p>")
                top.addWidget(icon)
            box_layout.addLayout(top)
            controls = QHBoxLayout()
            amount = QSpinBox()
            amount.setRange(1, 999)
            unit = QComboBox()
            for name, seconds in BLOCK_UNITS:
                unit.addItem(name, seconds)
            unit.setCurrentIndex(2)
            button = QPushButton("Block…")
            controls.addWidget(QLabel("Block for"))
            controls.addWidget(amount)
            controls.addWidget(unit)
            controls.addWidget(button)
            controls.addStretch()
            box_layout.addLayout(controls)
            blocks_layout.addWidget(box)

            def refresh(feature=feature, status=status):
                until = self.blocked(feature)
                status.setText(f"Blocked until {self.format_time(until)}. It can't be unblocked early."
                               if until else "Available. Once blocked, it stays blocked until the time runs out, even if you reinstall.")
            refresh()

            def block(_checked=False, feature=feature, amount=amount, unit=unit, refresh=refresh, title=title):
                seconds = amount.value() * unit.currentData()
                ends = max(self.blocked(feature) or 0, time.time() + seconds)
                if QMessageBox.question(dialog, "Block", f"Block {title} until {self.format_time(ends)}?\n\nThis cannot be undone from inside SlowDreamer.") != QMessageBox.StandardButton.Yes:
                    return
                youtube_block.start_block(self.settings, seconds, feature)
                if feature == "youtube" and self.youtube_window is not None:
                    self.youtube_window.close()
                self.apply_blocks()
                refresh()
            button.clicked.connect(block)
        blocks_layout.addStretch()
        tabs.addTab(blocks, "Blocks")
        from src.ui.speaker_delay import SpeakerDelayPanel
        speaker = SpeakerDelayPanel(self.settings, before_test=self._pause_all)
        speaker.changed.connect(self.apply_speaker_delay)
        tabs.addTab(speaker, "Speaker delay")

        def choose_folder():
            folder = QFileDialog.getExistingDirectory(dialog, "Choose default folder", folder_edit.text())
            if folder:
                folder_edit.setText(folder)

        buttons = QHBoxLayout()
        buttons.addStretch()
        save, cancel = QPushButton("Save"), QPushButton("Cancel")
        buttons.addWidget(save)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)

        def save_settings():
            folder = Path(folder_edit.text()).expanduser()
            if not folder.is_dir():
                QMessageBox.warning(dialog, "Folder not found", "Choose an existing folder.")
                return
            room_bytes = room.value() * 5 * 1024 ** 3
            if room_bytes < self.cache.kept_bytes() and QMessageBox.question(
                    dialog, "Saved work", "That's less than your saved splits and notes take now, so the oldest will be deleted and would have to be done again. Continue?"
            ) != QMessageBox.StandardButton.Yes:
                return
            self.settings.setValue("cache/kept_gb", room.value() * 5)
            self.cache.kept_max_bytes = room_bytes
            self.cache.prune(allow_finished=True)  # the player agreed above
            self.settings.setValue("default_open_dir", str(folder))
            self.settings.setValue("performance", performance.currentData())
            self.settings.setValue("split/smooth", split_speed.currentData())
            self.settings.setValue("waveform/follow", follow.currentData())
            self.settings.setValue("video/auto_convert", convert.isChecked())
            self.settings.setValue("notes/prepare", prepare.isChecked())
            self.settings.setValue(BEAT_HALF_SPEED, beat_half.isChecked())
            self.settings.setValue(UPDATES_ON, updates.isChecked())
            for window in self.windows:
                window.apply_performance()
                window.wave_follow_setting()
            dialog.accept()

        browse.clicked.connect(choose_folder)
        save.clicked.connect(save_settings)
        cancel.clicked.connect(dialog.reject)
        dialog.resize(680, 460)
        dialog.exec()
