"""The Analyze window (owner, 23 Dec 2026: "one menu that has all the analysis/processing/splitting options laid out
in one place and all the different finders as well").

Every kind of analysis in one window, a section each: the beat, the notes (all four finders side by side), splitting,
the drums, the special modes and the helper. Each section says what it does and how far it got, and has its own
buttons; ticking sections and pressing Start runs them in order, for the whole track or a section, as the opening
question does. The window only gathers: the work itself is done by the main window's own methods, so nothing about
how notes, beats or splits are found changes here.

A button that opens another window (the Split window, the Beat window, iReal Pro) closes this one first and leaves
``action`` for the main window to run, so two boxes are never open at once.
"""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QRadioButton, QScrollArea, QVBoxLayout, QWidget)

FINDER_ABOUT = {
    "standard": "For any instrument. The usual choice.",
    "guitar": "Trained on solo guitar, strummed chords too. Best on guitar alone or a split guitar part.",
    "jazz": "Trained on jazz solos (sax, trumpet, guitar) with the band playing.",
    "jazz2": "Trained on horn solos (sax, trumpet). Misses guitar. A test, to compare with Jazz.",
}

STEPS = ("beat", "notes", "split", "drums")  # the order Start runs them in, as at opening

DONE, WORKING, NOT_YET = "#2e7d32", "#e67e00", "#777777"


def _status(label, text, colour):
    label.setText(text)
    label.setStyleSheet(f"color: {colour}; font-weight: 600;")


class AnalyzeWindow(QDialog):
    """``host`` is the song window (MainWindow). ``start_steps`` (steps, mode) is filled by Start; ``action`` by a
    button that opens another window."""

    def __init__(self, host, focus=None, opening=False):
        super().__init__(host)
        self.host = host
        self.opening = opening
        self.setWindowTitle("Analyze and Split")
        self.start_steps = None
        self.action = None
        self.ticks = {}
        self.finder_status = {}
        self.finder_delete = {}
        outer = QVBoxLayout(self)
        intro = QLabel("Everything SlowDreamer can work out about this track, in one place. Use a section's own buttons, "
                       "or tick sections and press Start to run them one after another. This window can stay open "
                       "while you play and select on the waveform.")
        intro.setWordWrap(True)
        outer.addWidget(intro)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget()
        self.body = QVBoxLayout(body)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        self.sections = {}
        self._build_range()
        self._build_beat()
        self._build_notes()
        self._build_split()
        self._build_drums()
        self._build_modes()
        self._build_helper()
        self.body.addStretch()
        if opening:
            # What was ticked last time, less what's done; nothing when this track's analysis is under way already.
            for step, usual in zip(STEPS, (True, True, True, False)):
                done = {"beat": bool(host.project.beats), "notes": bool(host._notes_key), "split": self._split_done()}
                wanted = host.settings.value(f"analyze/{step}", usual, type=bool)
                self.ticks[step].setChecked(wanted and not host._analysis_started and not done.get(step, False))

        buttons = QHBoxLayout()
        self.start_button = QPushButton("Start the ticked sections")
        self.start_button.setDefault(True)
        self.start_button.clicked.connect(self._start)
        close = QPushButton("Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        self.at_opening = QCheckBox("Show this when a track opens")
        self.at_opening.setChecked(host.settings.value("analyze/at_opening", True, type=bool))
        buttons.addWidget(self.at_opening)
        buttons.addStretch()
        buttons.addWidget(self.start_button)
        buttons.addWidget(close)
        outer.addLayout(buttons)

        from src.ui.widgets import fit_to_screen
        fit_to_screen(self, 700, 860)
        self.refresh()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        if focus in self.sections:
            QTimer.singleShot(0, lambda: scroll.ensureWidgetVisible(self.sections[focus]))

    # ----- building ---------------------------------------------------------------------------------------------
    def _section(self, key, title, about, tick=None):
        box = QGroupBox(title)
        box.setStyleSheet("QGroupBox { font-weight: 600; font-size: 11pt; } QGroupBox QLabel, QGroupBox QCheckBox,"
                          " QGroupBox QRadioButton, QGroupBox QPushButton { font-weight: normal; font-size: 9pt; }")
        layout = QVBoxLayout(box)
        top = QHBoxLayout()
        text = QLabel(about)
        text.setWordWrap(True)
        top.addWidget(text, 1)
        status = QLabel()
        top.addWidget(status, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(top)
        if tick:
            box_tick = QCheckBox(tick)
            layout.addWidget(box_tick)
            self.ticks[key] = box_tick
        self.body.addWidget(box)
        self.sections[key] = box
        return layout, status

    def _row(self, layout, *widgets):
        row = QHBoxLayout()
        for widget in widgets:
            row.addWidget(widget)
        row.addStretch()
        layout.addLayout(row)
        return row

    def _button(self, text, about, then, closes=False):
        button = QPushButton(text)
        button.setToolTip(about)
        button.setAutoDefault(False)
        button.clicked.connect((lambda: self._close_then(then)) if closes else then)
        return button

    def _close_then(self, then):
        self.action = then
        self.accept()

    def _build_range(self):
        layout, _status_label = self._section("range", "Whole track or a section",
                                              "What Start works on. A section is chosen by dragging across the waveform "
                                              "after Start, then Commit selection.")
        _status_label.hide()
        self.whole = QRadioButton("The whole track")
        self.section_first = QRadioButton("A section first, then the rest of the track")
        self.only_section = QRadioButton("Only a section")
        self.range_group = QButtonGroup(self)
        for button in (self.whole, self.section_first, self.only_section):
            self.range_group.addButton(button)
            layout.addWidget(button)
        mode = self.host.project.analysis_mode
        {"section": self.section_first, "section_only": self.only_section}.get(mode, self.whole).setChecked(True)

    def _build_beat(self):
        host = self.host
        layout, self.beat_status = self._section(
            "beat", "Beat", "The tempo and bar lines. Notes found after it come with their bar lines.",
            "Find the beat when I press Start")
        self.ticks["beat"].setChecked(not host.project.beats)
        self.ireal = self._button("Add an iReal Pro chart…", "Line up a chart's chords with the bars (needs the beat)",
                                  host._load_ireal, closes=True)
        self._row(layout,
                  self._button("Check or correct the beat…", "The Beat window: is it right, ½×, 2×, tap the tempo or the downbeat",
                               host._beat_button, closes=True),
                  self._button("Tap the tempo…", "Tap along to give the beat yourself", host._tap_tempo, closes=True),
                  self.ireal)
        self.classical = QCheckBox("Classical beat finding (free, changing time; uses the notes)")
        self.classical.setChecked(bool(host.project.classical))
        self.experimental = QCheckBox("Experimental beat finding (test)")
        self.experimental.setChecked(bool(host.project.experimental_beat))
        layout.addWidget(self.classical)
        layout.addWidget(self.experimental)
        self.classical.toggled.connect(lambda on: host._set_beat_way(classical=on))
        self.experimental.toggled.connect(lambda on: host._set_beat_way(experimental=on))

    def _build_notes(self):
        host, panel = self.host, self.host.notes_panel
        layout, self.notes_status = self._section(
            "notes", "Notes", "Writes the notes on a score and piano roll. Choose the note finder: each one's notes are "
            "kept, so you can switch back and forth.", "Find the notes when I press Start")
        self.ticks["notes"].setChecked(not host._notes_key)
        grid = QGridLayout()
        self.finder_group = QButtonGroup(self)
        current = panel.finder()
        if current == "standard" and not host._notes_key:
            current = host.settings.value("analyze/finder", "standard", type=str)
        from src.ui.notes_panel import NotesPanel
        for row, (key, name) in enumerate(NotesPanel.FINDERS):
            radio = QRadioButton(name)
            radio.setProperty("finder", key)
            radio.setChecked(key == current)
            self.finder_group.addButton(radio)
            grid.addWidget(radio, row, 0)
            about = QLabel(FINDER_ABOUT.get(key, ""))
            about.setWordWrap(True)
            grid.addWidget(about, row, 1)
            state = QLabel()
            grid.addWidget(state, row, 2)
            self.finder_status[key] = state
            delete = QPushButton("Delete")
            delete.setToolTip(f"Delete the notes the {name} finder found for this track")
            delete.setAutoDefault(False)
            delete.clicked.connect(lambda _checked=False, k=key: (host._delete_finder_notes(k), self.refresh()))
            grid.addWidget(delete, row, 3)
            self.finder_delete[key] = delete
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        self.finder_group.buttonClicked.connect(self._finder_clicked)
        self.slow_motion = QCheckBox("Listen in slow motion (catches fast notes)")
        self.slow_motion.setChecked(panel.slow_motion.isChecked())
        self.slow_motion.toggled.connect(panel.slow_motion.setChecked)
        self.smart = QCheckBox("Smart filter (slower): hide notes that don't survive altered copies")
        self.smart.setChecked(panel.smart.isChecked())
        self.smart.toggled.connect(panel.smart.setChecked)
        layout.addWidget(self.slow_motion)
        layout.addWidget(self.smart)
        self.deeper = self._button("Listen deeper in the selection", "Listens to the selected passage more slowly to catch "
                                   "missed notes", lambda: panel.staff.listenDeeperRequested.emit(), closes=True)
        self.show_score = self._button("Show the score", "Open the score", host._show_score_now, closes=True)
        self._row(layout, self.show_score, self.deeper)

    def _finder_clicked(self, radio):
        """A finder picked: with notes on the score it starts finding (they stay until it's done), else it's just
        chosen for Start."""
        finder = radio.property("finder")
        host = self.host
        host.settings.setValue("analyze/finder", finder)
        if finder != host.notes_panel.finder():
            host.notes_panel.set_finder(finder, quiet=not host._notes_key)
        self.refresh()

    def _build_split(self):
        host = self.host
        layout, self.split_status = self._section(
            "split", "Split the instruments", "Separate the instruments so you can hear each one alone, make a backing "
            "track without the soloists, or pull out the rhythm (dance steps, hand drums).",
            "Split the usual way when I press Start (vocals, drums, bass, the rest)")
        self.ticks["split"].setChecked(False)
        layout.addWidget(QLabel("What's on this recording? (optional, e.g. piano bass drums)"))
        self.listed = QLineEdit(host.project.instruments)
        self.listed.setToolTip("Names the split parts, leaves out the ones that aren't there")
        layout.addWidget(self.listed)
        self.best = QCheckBox("Best quality (about 4 times slower)")
        self.best.setChecked(host.settings.value("analyze/best", False, type=bool))
        layout.addWidget(self.best)
        self._row(layout,
                  self._button("Separate the instruments…", "The Split window: each instrument on its own",
                               lambda: host._open_split_window("separate"), closes=True),
                  self._button("Make a backing track…", "The Split window: take the soloists out (Hot Club, horns)",
                               lambda: host._open_split_window("backing"), closes=True),
                  self._button("Pull out the rhythm…", "The Split window: sharp sounds (dance steps, hand drums) apart from the rest",
                               lambda: host._open_split_window("rhythm"), closes=True))
        self.again = self._button("Split again at best quality", "For a cleaner split of a track already split",
                                  host._split_again_best, closes=True)
        self.mixer = self._button("Show the mixer", "Hear the parts alone or together", host._show_mixer, closes=True)
        self.export = self._button("Save the parts as files…", "Export Stems", host._export_stems, closes=True)
        self._row(layout, self.again, self.mixer, self.export)
        self.keep = self._button("Leave the original in the selection", "The untouched recording, soloists and all, plays in "
                                 "the selected part", host._keep_original_selection)
        self.unkeep = self._button("Take out every kept stretch", "Undo Leave the original everywhere", host._clear_kept)
        self._row(layout, self.keep, self.unkeep)
        self._row(layout, self._button("Django (Hot Club)…", "Django's solo alone, the violin or clarinet alone, the backing "
                                       "or the rhythm guitars, made for Django Reinhardt's records", host._django, closes=True))

    def _build_drums(self):
        host = self.host
        layout, self.drums_status = self._section(
            "drums", "Drums", "Writes bass drum, snare, cymbals and toms in drum notation. Splits the instruments first "
            "if needed.", "Find the drums when I press Start")
        self.ticks["drums"].setChecked(False)
        # Drums need the split: ticking Drums ticks Split; unticking Split unticks Drums.
        self.ticks["drums"].toggled.connect(lambda on: on and not self._split_done() and self.ticks["split"].setChecked(True))
        self.ticks["split"].toggled.connect(lambda on: on or self._split_done() or self.ticks["drums"].setChecked(False))
        self.show_drums = self._button("Show the drums", "Open the drum grid", host._drums_button, closes=True)
        self._row(layout, self.show_drums)

    def _build_modes(self):
        host, panel = self.host, self.host.notes_panel
        layout, status = self._section("modes", "Special modes", "Different ways of writing what's heard. Applied when "
                                       "you press Start.")
        status.hide()
        pitch = panel.pitch_page
        self.modes = {}
        for key, title, ticked in (
                ("hip_hop", "Hip hop mode: split the vocals from the beat and write the rap a note a syllable",
                 panel.hip_hop.isChecked()),
                ("micro", "Microtonal mode: the pitch as a line on a tall staff, with quarter tones", panel._view_index == 2),
                ("speech", "Speech mode: Microtonal with a note a syllable at its middle pitch",
                 panel._view_index == 2 and pitch.notes_box.isChecked() and pitch.speech_box.isChecked())):
            box = QCheckBox(title)
            box.setChecked(ticked)
            layout.addWidget(box)
            self.modes[key] = box
        self.modes_before = {key: box.isChecked() for key, box in self.modes.items()}
        self.modes["speech"].toggled.connect(lambda on: on and self.modes["micro"].setChecked(True))
        self.modes["micro"].toggled.connect(lambda on: on or self.modes["speech"].setChecked(False))

    def _build_helper(self):
        host = self.host
        layout, status = self._section("helper", "Helper (AI, optional)",
                                       "Describe what you want in your own words and the helper fills in the Split "
                                       "window for you. Needs your own key (Claude, ChatGPT or DeepSeek); everything "
                                       "else here works without it.")
        status.hide()
        self._row(layout, self._button("Ask the helper…", "Opens the Split window with the helper",
                                       lambda: host._open_split_window("separate"), closes=True))

    # ----- state ------------------------------------------------------------------------------------------------
    def _split_done(self):
        return bool(self.host._stems_manifest())

    def refresh(self):
        """Each section's status: done (green), working (orange) or not yet (grey)."""
        host = self.host
        track = host.project
        if host._beat_job is not None:
            _status(self.beat_status, "Finding…", WORKING)
        elif track.beats:
            bpm = f"{track.bpm:.0f} BPM" if track.bpm else "found"
            _status(self.beat_status, f"Done: {bpm}", DONE)
        else:
            _status(self.beat_status, "Not yet", NOT_YET)
        self.ireal.setEnabled(bool(track.beats))

        analysis = host.app.analysis
        shown = host._notes_key
        pending = host._pending_finder[0] if host._pending_finder else None
        any_notes = False
        for finder, label in self.finder_status.items():
            try:
                key = host._finder_key(finder)
            except Exception:  # no track open
                key = None
            found = bool(key) and analysis.has_notes(key)
            notes = analysis.tracks.get(key) if key else None
            if key and key == shown:
                if notes is not None and notes.progress < 1.0:
                    _status(label, f"On the score, {notes.progress * 100:.0f}%", WORKING)
                else:
                    _status(label, "On the score", DONE)
            elif key and key == pending and notes is not None:
                _status(label, f"Finding {notes.progress * 100:.0f}%", WORKING)
            elif found:
                _status(label, "Found (kept)", DONE)
            else:
                _status(label, "Not yet", NOT_YET)
            any_notes = any_notes or found
            self.finder_delete[finder].setEnabled(found)
        notes = analysis.tracks.get(shown) if shown else None
        if notes is not None and notes.progress < 1.0:
            _status(self.notes_status, f"Finding {notes.progress * 100:.0f}%", WORKING)
        elif shown:
            _status(self.notes_status, "Done", DONE)
        else:
            _status(self.notes_status, "Found earlier" if any_notes else "Not yet", DONE if any_notes else NOT_YET)
        self.show_score.setEnabled(bool(shown or any_notes))
        self.deeper.setEnabled(bool(shown) and track.loop_start is not None)

        split = self._split_done()
        if host._stems_job is not None:
            _status(self.split_status, "Splitting…", WORKING)
        elif split:
            _status(self.split_status, "Done", DONE)
        else:
            _status(self.split_status, "Not yet", NOT_YET)
        self.again.setEnabled(split and host._stems_job is None)
        self.mixer.setEnabled(split)
        self.export.setEnabled(split)
        self.keep.setEnabled(bool(host._showing_stems) and track.loop_start is not None)
        self.unkeep.setEnabled(bool(track.kept_original))

        if host._drums_job is not None:
            _status(self.drums_status, "Finding…", WORKING)
        elif host._drums_found():
            _status(self.drums_status, "Done", DONE)
        else:
            _status(self.drums_status, "Not yet", NOT_YET)

    def chosen_steps(self):
        return [step for step in STEPS if self.ticks[step].isChecked()]

    def chosen_finder(self):
        button = self.finder_group.checkedButton()
        return button.property("finder") if button is not None else "standard"

    def mode(self):
        if self.section_first.isChecked():
            return "section"
        if self.only_section.isChecked():
            return "section_only"
        return "whole"

    def modes_changed(self):
        now = {key: box.isChecked() for key, box in self.modes.items()}
        return now if now != self.modes_before else None

    def _start(self):
        self.start_steps = (self.chosen_steps(), self.mode())
        self.accept()

    def done(self, result):
        self.timer.stop()
        super().done(result)
