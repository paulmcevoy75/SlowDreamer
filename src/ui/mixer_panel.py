"""Faders and one on/off box for each separated instrument, which also decides what the score shows.

Laid out like a DAW's mixer (owner, 15 Nov: "thinner width wise... sliders vertical... labels and solo buttons
on the top and options below"; 18 Nov: Mute and Solo like a regular mixer, the name right below the fader): one
narrow strip per instrument: a vertical fader, M and S right above the name, then clef and octave. Mute and Solo
decide the sound and the score alike (no separate on/off boxes or Original recording column since 18 Nov).
Below the strips, Play real (the recording, on by default) and Play synth (the score on piano and drums)."""

from PySide6.QtCore import Qt, Signal
from src.core.audio_engine import AudioEngine
from src.features.instruments import FAMILIES, OCTAVE_UP, SET_ORDER, instrument_named, staff_kind, written_octave
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu, QPushButton,
                               QFrame, QSizePolicy, QSlider, QToolButton, QVBoxLayout, QWidget)


ORIGINAL = "original recording"
SCORE = AudioEngine.SCORE  # Play synth: the score played back on piano (and drums)
from src.features.kept import KEPT  # the original inside kept stretches

# An on box is filled green (owner, 14 Nov: instead of an X).
BOX_STYLE = ("QToolButton { border: 1px solid #888; border-radius: 3px; background: transparent; }"
             "QToolButton:checked { background: #2ecc40; border: 1px solid #1a8f2c; }")
# Solo lights yellow, as in most mixers.
SOLO_STYLE = ("QToolButton { border: 1px solid #888; border-radius: 3px; background: transparent; font-weight: bold; }"
              "QToolButton:checked { background: #f2c94c; color: black; border: 1px solid #b8932a; }")
# Mute lights red.
MUTE_STYLE = ("QToolButton { border: 1px solid #888; border-radius: 3px; background: transparent; font-weight: bold; }"
              "QToolButton:checked { background: #e5534b; color: white; border: 1px solid #a8322c; }")
STRIP = 72  # each instrument's strip is this wide (pixels)
# Narrow drop-down arrows so the words fit in a narrow strip.
NARROW_BOX = "QComboBox { padding-left: 3px; font-size: 8pt; }"
FADER, SOLO, NAME, CLEF, OCTAVE = range(5)
# The split bass plays this much louder than split (about +6 dB; owner, 20 Nov: it measured at the recording's own level
# but always sounded quiet next to the other parts). The fader still sets it from there.
BASS_LIFT = 2.0  # the strips' rows (SOLO holds Mute and Solo)


def choose_instrument(parent, current=None):
    """Set instrument (owner, 17 Nov): a list with the most common first (piano, guitar, bass), then woodwinds, then
    brass, then the rest. The name chosen, "" for No instrument, or None if cancelled."""
    dialog = QDialog(parent)
    dialog.setWindowTitle("Set instrument")
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("The score shows only what this instrument can play, on its usual staff, "
                            "written the way it's read (guitar and bass an octave up)."))
    choices = QListWidget()
    headings = ("Most common", "Woodwinds", "Brass", "Others")
    chosen_row = None
    for heading, names in zip(headings, SET_ORDER):
        head = QListWidgetItem(heading)
        head.setFlags(Qt.ItemFlag.NoItemFlags)
        font = head.font()
        font.setBold(True)
        head.setFont(font)
        choices.addItem(head)
        for name in names:
            item = QListWidgetItem("   " + name)
            item.setData(Qt.ItemDataRole.UserRole, name)
            choices.addItem(item)
            if name == current:
                chosen_row = choices.count() - 1
    none = QListWidgetItem("No instrument (every note)")
    none.setData(Qt.ItemDataRole.UserRole, "")
    choices.addItem(none)
    choices.setCurrentRow(chosen_row if chosen_row is not None else 1)
    choices.setMinimumHeight(420)
    choices.itemDoubleClicked.connect(lambda _item: dialog.accept())
    layout.addWidget(choices)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    if dialog.exec() != QDialog.DialogCode.Accepted or choices.currentItem() is None:
        return None
    return choices.currentItem().data(Qt.ItemDataRole.UserRole)


class NameBox(QComboBox):
    """What a part really is: choose an instrument from the list, or type anything."""

    def __init__(self, text, renamed):
        super().__init__()
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for _family, members in FAMILIES:
            for member in members:
                self.addItem(member.name)
        self.setCurrentText(text)
        # A name not in the list points at no item: otherwise the list stood on its first item, Violin.
        self.setCurrentIndex(self.findText(text)) if self.findText(text) >= 0 else self._no_item(text)
        self.lineEdit().editingFinished.connect(renamed)
        self.activated.connect(lambda _i: renamed())

    def _no_item(self, text):
        self.setCurrentIndex(-1)
        self.setEditText(text)

    def wheelEvent(self, event):
        """The mouse wheel scrolls the mixer, never renames a part (owner, 4 Dec 2026: Ah-Leu-Cha's split showed
        "Violin" four times, the first name in the list, after scrolling over the names)."""
        event.ignore()

    def text(self):
        return self.currentText()


class MixerPanel(QWidget):

    gainsChanged = Signal(dict)
    partsChanged = Signal()  # an instrument was renamed, or its staff or octave changed
    heardChanged = Signal()  # Mute or Solo changed what's heard (and so which staves show)
    renamedTo = Signal(str, str)  # (part, the name typed or chosen): a transposing instrument is asked about
    hideRequested = Signal()
    backToMixRequested = Signal()
    instrumentsRequested = Signal()  # right-click: change the list of what's on the recording (owner, 15 Nov)
    resetNamesRequested = Signal()  # right-click: every part back to Drums, Bass, Other (owner, 4 Dec 2026)
    singleNoteRequested = Signal(str, bool)  # right-click a part: Single note instrument on or off
    scoreToggled = Signal(bool)  # Play synth on or off (owner, 17 Nov; called Score notes until 18 Nov)
    splitRequested = Signal()  # a track that isn't split: Split the instruments…
    metronomeToggled = Signal(bool)  # the Metronome box (owner, 18 Nov): the beat's clicks over whatever plays
    single_parts = ()  # the parts set to one note at a time (the window keeps this up to date)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.addAction("Change Instrument List…", self.instrumentsRequested.emit)
        menu.addAction("Reset Instrument Names", self.resetNamesRequested.emit)
        menu.exec(event.globalPos())

    def __init__(self):
        super().__init__()
        self.rows = {}
        self.solos = {}
        self.mutes = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(3)
        layout.addLayout(self.grid)
        # Original and Synth (owner, 18 and 22 Nov; Score notes from 17 Nov): strips after the instruments. Original is the
        # recording as mixed above (on by default); synth is the score as written played on piano (drums on drums),
        # quantized and filtered as it shows. Both play only what the mixer lets through (on, muted, soloed).
        score_row = QHBoxLayout()
        self.real_box = QToolButton()
        self.real_box.setCheckable(True)
        self.real_box.setChecked(True)
        self.real_box.setFixedSize(26, 26)
        self.real_box.setStyleSheet(BOX_STYLE)
        self.real_box.setToolTip("Play the recording (as mixed above). Untick it to hear only the synth notes.")
        self.real_box.toggled.connect(self._emit)
        # "Original" (owner, 22 Nov: "instead of play real make another slider to the right of synth"): a strip like
        # the synth's, its box on or off, its fader how loud the recording (as mixed) plays.
        self.real_level = QSlider(Qt.Orientation.Vertical)
        self.real_level.setRange(0, 150)
        self.real_level.setValue(100)
        self.real_level.setMinimumHeight(70)
        self.real_level.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.real_level.setTickPosition(QSlider.TickPosition.TicksLeft)
        self.real_level.setTickInterval(50)
        self.real_level.setToolTip("How loud the recording plays (as mixed by the instruments' faders)")
        self.real_level.valueChanged.connect(self._emit)
        self.real_label = QLabel("Original")
        self.real_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.real_label.setFixedWidth(STRIP)
        self.real_label.setStyleSheet("font-weight: bold;")
        self.real_label.setToolTip(self.real_box.toolTip())
        self.score_box = QToolButton()
        self.score_box.setCheckable(True)
        self.score_box.setFixedSize(26, 26)
        self.score_box.setStyleSheet(BOX_STYLE)
        self.score_box.setToolTip("Play the score as it's written, on piano (drums on drums): quantized and filtered as it shows. "
                                  "Only the instruments the mixer lets through are played.")
        self.score_box.toggled.connect(self._score_toggled)
        # The synth has a strip of its own at the right of the instruments, after a thin black line (owner, 20 Nov):
        # its on/off box where the others have Mute and Solo, its fader with theirs, "Synth" where their names are.
        self.score_level = QSlider(Qt.Orientation.Vertical)
        self.score_level.setRange(0, 150)
        self.score_level.setValue(100)
        self.score_level.setMinimumHeight(70)
        self.score_level.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.score_level.setTickPosition(QSlider.TickPosition.TicksLeft)
        self.score_level.setTickInterval(50)
        self.score_level.setToolTip("How loud the synth notes play")
        self.score_level.valueChanged.connect(self._emit)
        self.score_label = QLabel("Synth")
        self.score_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.score_label.setFixedWidth(STRIP)
        self.score_label.setStyleSheet("font-weight: bold;")
        self.score_label.setToolTip(self.score_box.toolTip())
        self.synth_line = QFrame()
        self.synth_line.setFrameShape(QFrame.Shape.NoFrame)
        self.synth_line.setFixedWidth(2)
        self.synth_line.setStyleSheet("background: black;")
        self._synth_widgets = (self.synth_line, self.score_box, self.score_level, self.score_label,
                               self.real_box, self.real_level, self.real_label)
        score_row = QHBoxLayout()  # the Click (owner, 24 Nov: was "Metronome") on a line of its own, so the mixer stays narrow
        self.metro_box = QToolButton()
        self.metro_box.setCheckable(True)
        self.metro_box.setFixedSize(26, 26)
        self.metro_box.setStyleSheet(BOX_STYLE)
        self.metro_box.setToolTip("Click along with the beat (beat 1 accented), over whatever the mixer plays. Needs the beat found.")
        self.metro_box.toggled.connect(self.metronomeToggled)
        metro_label = QLabel("Click")
        metro_label.setStyleSheet("font-weight: bold;")
        score_row.addWidget(self.metro_box)
        score_row.addWidget(metro_label)
        score_row.addStretch()
        layout.addLayout(score_row)
        self.note = QLabel("")
        layout.addWidget(self.note)
        self.split_button = QPushButton("Split the instruments…")
        self.split_button.setToolTip("Separate the instruments, to mix them and give each its own staff")
        self.split_button.clicked.connect(self.splitRequested)
        self.split_button.setVisible(False)
        layout.addWidget(self.split_button, alignment=Qt.AlignmentFlag.AlignLeft)
        back = QPushButton("Back to the original mix")
        back.clicked.connect(self.backToMixRequested)
        self.back_button = back
        layout.addWidget(back, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(0)  # takes the spare height when there are no strips, so the boxes sit at the top
        self.outer = layout
        self._place_synth(0)

    def _score_toggled(self, on):
        self.scoreToggled.emit(on)
        self._emit()

    def set_plain(self):
        """A track that isn't split: only Play real and Play synth, with a button to split."""
        self.set_stems([], set())
        self.split_button.setVisible(True)
        self.back_button.setVisible(False)

    def _place_synth(self, column):
        """After the instruments' strips (a thin black line): Original, then Synth at the right (owner, 25 Nov: "put
        original on the Left and synth on the right in mixer")."""
        center = Qt.AlignmentFlag.AlignHCenter
        self.grid.addWidget(self.synth_line, FADER, column, OCTAVE - FADER + 1, 1)
        self.grid.addWidget(self.real_level, FADER, column + 1, center)
        self.grid.addWidget(self.real_box, SOLO, column + 1, center)
        self.grid.addWidget(self.real_label, NAME, column + 1, center)
        self.grid.addWidget(self.score_level, FADER, column + 2, center)
        self.grid.addWidget(self.score_box, SOLO, column + 2, center)
        self.grid.addWidget(self.score_label, NAME, column + 2, center)
        for widget in self._synth_widgets:
            widget.show()

    def set_stems(self, names, silent, labels=None, clefs=None, octaves=None):
        while self.grid.count():
            widget = self.grid.takeAt(0).widget()
            if widget in self._synth_widgets:
                continue  # the synth's strip stays; it goes back after the instruments
            if widget:
                widget.hide()  # gone at once, not when Qt gets round to deleting it
                widget.deleteLater()
        for column in range(self.grid.columnCount()):
            self.grid.setColumnStretch(column, 0)
        self.rows = {}
        center = Qt.AlignmentFlag.AlignHCenter
        self.solos = {}
        self.mutes = {}
        for column, name in enumerate(names):
            # The instrument this part is (owner, 11 Nov: named here, not in a box on the score).
            label = NameBox((labels or {}).get(name) or name.capitalize(), lambda n=name: self._renamed(n))
            label.setFixedWidth(STRIP)
            label.setStyleSheet(NARROW_BOX)
            label.lineEdit().setCursorPosition(0)  # show the start of a long name, not its end
            label.setToolTip("Choose or type what this instrument really is")
            solo = QToolButton()
            solo.setText("S")
            solo.setCheckable(True)
            solo.setFixedSize(26, 22)
            solo.setStyleSheet(SOLO_STYLE)
            solo.setToolTip("Solo: hear and show only the soloed instruments (more than one can be soloed)")
            solo.toggled.connect(self._emit)
            solo.toggled.connect(self.heardChanged)
            mute = QToolButton()
            mute.setText("M")
            mute.setCheckable(True)
            mute.setFixedSize(26, 22)
            mute.setStyleSheet(MUTE_STYLE)
            mute.setToolTip("Mute: silence this instrument and take it off the score")
            mute.setChecked(name in silent)  # a part with next to nothing in it starts muted
            mute.toggled.connect(self._emit)
            mute.toggled.connect(self.heardChanged)
            buttons = QWidget()
            pair = QHBoxLayout(buttons)
            pair.setContentsMargins(0, 0, 0, 0)
            pair.setSpacing(2)
            pair.addWidget(mute)
            pair.addWidget(solo)
            fader = QSlider(Qt.Orientation.Vertical)
            fader.setRange(0, 150)
            fader.setValue(100)
            fader.setMinimumHeight(70)
            fader.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
            fader.setTickPosition(QSlider.TickPosition.TicksLeft)
            fader.setTickInterval(50)
            fader.setToolTip("Level: two thirds of the way up is the level as split, the top 150%")
            fader.valueChanged.connect(self._emit)
            clef = QComboBox()
            for text, kind in (("Treble", "treble"), ("Bass", "bass"), ("Both", "grand")):
                clef.addItem(text, kind)
            clef.setToolTip("Which staff this instrument is written on")
            chosen = (clefs or {}).get(name) or staff_kind(label.text())
            clef.setCurrentIndex(max(0, clef.findData(chosen)))
            clef.currentIndexChanged.connect(self.partsChanged)
            clef.setFixedWidth(STRIP)
            clef.setStyleSheet(NARROW_BOX)
            octave = QComboBox()
            octave.addItem("As is", 0)
            octave.setItemData(0, "Written at pitch", Qt.ItemDataRole.ToolTipRole)
            octave.addItem("8va", 12)
            octave.setItemData(1, "Up an octave", Qt.ItemDataRole.ToolTipRole)
            octave.setToolTip("As is (at pitch), or written up an octave (8va): guitar is usually written an octave above how it sounds")
            octave.setFixedWidth(STRIP)
            octave.setStyleSheet(NARROW_BOX)
            saved = (octaves or {}).get(name)
            octave.setCurrentIndex(max(0, octave.findData(written_octave(label.text()) if saved is None else saved)))
            octave.currentIndexChanged.connect(self.partsChanged)
            for row, widget in ((FADER, fader), (SOLO, buttons), (NAME, label), (CLEF, clef), (OCTAVE, octave)):
                self.grid.addWidget(widget, row, column, center)
            self.rows[name] = (fader, mute, label, clef, octave)
            self.solos[name] = solo
            self.mutes[name] = mute
            for widget in (label, fader, clef, octave, solo, mute):
                widget.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
                widget.customContextMenuRequested.connect(lambda point, n=name, w=widget: self._row_menu(n, w.mapToGlobal(point)))
        self.split_button.setVisible(False)
        self.back_button.setVisible(bool(names))
        self.grid.setRowStretch(FADER, 1)
        self.outer.setStretch(0, 1)
        self.outer.setStretch(self.outer.count() - 1, 0)
        self._place_synth(len(names))
        self.grid.setColumnStretch(len(names) + 2, 1)  # spare width stays at the right; the strips keep their size
        self.note.setText("")
        self._emit()

    def _row_menu(self, name, where):
        menu = QMenu(self)
        single = menu.addAction("Single note instrument")
        single.setToolTip("Only the most likely note at each moment, for instruments that play one note at a time")
        single.setCheckable(True)
        single.setChecked(name in self.single_parts)
        single.toggled.connect(lambda on, n=name: self.singleNoteRequested.emit(n, on))
        menu.addSeparator()
        menu.addAction("Remove this part from the mixer", lambda: self.remove_part(name))
        menu.exec(where)

    def remove_part(self, name):
        """Take a part off the mixer (and the score): it isn't heard either."""
        row = self.rows.pop(name, None)
        if row is None:
            return
        self.mutes.pop(name, None)
        for widget in (row[0], row[2], row[3], row[4], self.solos.pop(name).parentWidget()):
            self.grid.removeWidget(widget)
            widget.deleteLater()
        self._emit()
        self.partsChanged.emit()

    def set_staff(self, kind=None, octave=None, names=None, emit=True):
        """Staff options chosen for the score: every part that's on follows them (or only ``names``). Returns whether
        any part changed; partsChanged is sent only then (and only with ``emit``)."""
        changed = False
        for name, (_fader, _mute, _label, clef, octave_box) in self.rows.items():
            if not self.lets_through(name) or (names is not None and name not in names):
                continue
            for box, value in ((clef, kind), (octave_box, octave)):
                if value is not None and box.findData(value) >= 0 and box.currentIndex() != box.findData(value):
                    box.blockSignals(True)
                    box.setCurrentIndex(box.findData(value))
                    box.blockSignals(False)
                    changed = True
        if changed and emit:
            self.partsChanged.emit()
        return changed

    def soloed(self):
        return {name for name, button in self.solos.items() if button.isChecked()}

    def muted(self):
        return {name for name, button in self.mutes.items() if button.isChecked()}

    def lets_through(self, name):
        """Whether an instrument is heard (and shown): soloed ones only when any is soloed (solo beats mute), else every
        one not muted."""
        solo = self.soloed()
        if solo:
            return name in solo
        return name in self.rows and name not in self.muted()

    def synth_skips(self):
        """The split parts Play synth leaves out: muted, or not soloed."""
        return {name for name in self.rows if not self.lets_through(name)}

    def plays_original(self):
        """Nothing muted or soloed and every fader as split: the recording itself, as the separated parts together
        sound a little strange. Not split: always the recording."""
        if self.soloed() or self.muted():
            return False
        return all(fader.value() == 100 for fader, *_rest in self.rows.values())

    def _emit(self, *_args):
        self.gainsChanged.emit(self.gains())

    def gains(self):
        """Each part's gain as heard now (also the original's, the synth's, and the original inside kept stretches)."""
        if self.plays_original():
            gains = {name: 0.0 for name in self.rows}
            gains[ORIGINAL] = 1.0
        else:
            # Soloed parts are heard (even muted ones) and nothing else; otherwise every part not muted.
            gains = {name: fader.value() / 100.0 * (BASS_LIFT if name == "bass" else 1.0) if self.lets_through(name) else 0.0
                     for name, (fader, *_rest) in self.rows.items()}
            gains[ORIGINAL] = 0.0
        level = self.real_level.value() / 100.0 if self.real_box.isChecked() else 0.0
        gains = {name: gain * level for name, gain in gains.items()}  # Original off: only the synth notes
        gains[SCORE] = self.score_level.value() / 100.0 if self.score_box.isChecked() else 0.0
        gains[KEPT] = level  # where the leads are kept (owner, 9 Dec 2026), the untouched recording at the Original level
        return gains

    def heard(self):
        """The parts heard and shown on the score."""
        return [name for name in self.rows if self.lets_through(name)]

    def octaves(self):
        return {name: row[4].currentData() for name, row in self.rows.items()}

    def _renamed(self, name):
        """A typed name sets the usual staff and octave for that instrument; they can still be changed."""
        _fader, _mute, label, clef, octave = self.rows[name]
        for box, value in ((clef, staff_kind(label.text())), (octave, written_octave(label.text()))):
            box.blockSignals(True)
            box.setCurrentIndex(max(0, box.findData(value)))
            box.blockSignals(False)
        self.partsChanged.emit()
        self.renamedTo.emit(name, label.text())

    def rename(self, name, text):
        """Name a part (Set instrument on its staff): its usual staff and octave too, without asking again."""
        row = self.rows.get(name)
        if row is None:
            return
        label, clef, octave = row[2], row[3], row[4]
        named = instrument_named(text)
        for box, value in ((clef, staff_kind(text)), (octave, 12 if named and named.name in OCTAVE_UP else written_octave(text))):
            box.blockSignals(True)
            box.setCurrentIndex(max(0, box.findData(value)))
            box.blockSignals(False)
        label.blockSignals(True)
        label.setCurrentText(text)
        label.blockSignals(False)
        self.partsChanged.emit()

    def clefs(self):
        return {name: row[3].currentData() for name, row in self.rows.items()}

    def labels(self):
        return {name: row[2].text().strip() or name.capitalize() for name, row in self.rows.items()}
