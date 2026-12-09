"""Dialogs for confirming a tempo, tapping one, and setting the bar grid."""

import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout



class DownbeatClicksDialog(QDialog):
    """Stays open while beat 1 is clicked on the waveform, as many times as you like."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Downbeat")
        self.setModal(False)
        layout = QVBoxLayout(self)
        title = QLabel("Click beat 1 on the waveform. Click as many bars as you like.")
        title.setStyleSheet("font-size: 15px; font-weight: 600; padding: 6px;")
        layout.addWidget(title)
        self.count = QLabel("The bar lines follow your clicks.")
        layout.addWidget(self.count)
        row = QHBoxLayout()
        done = QPushButton("Done")
        done.setAutoDefault(False)
        done.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row.addWidget(done)
        row.addWidget(cancel)
        layout.addLayout(row)

    def set_count(self, clicks):
        self.count.setText(f"{clicks} click{'' if clicks == 1 else 's'}. It goes with where most of them agree.")


class DownbeatTapDialog(QDialog):
    """Tap along on beat 1 of each bar while the music and click play."""

    REACTION = 0.05  # people tap a little after they hear the beat

    def __init__(self, parent=None, position=None, tapped=None):
        super().__init__(parent)
        self.setWindowTitle("Downbeat")
        self._tapped = tapped  # told after each tap, so the bar lines can move as you go
        self.taps = []
        self.positions = []  # where the music was at each tap, which stays right even when a loop jumps back
        self._position = position
        layout = QVBoxLayout(self)
        title = QLabel("Tap on beat 1 of each bar")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 20px; font-weight: 600; padding: 8px;")
        layout.addWidget(title)
        self.count = QLabel("A few taps are enough.")
        self.count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.count)
        tap = QPushButton("Tap (or press D)")
        tap.setMinimumHeight(70)
        tap.setAutoDefault(False)
        tap.clicked.connect(self.tap)
        layout.addWidget(tap)
        QShortcut(QKeySequence("D"), self, activated=self.tap)
        row = QHBoxLayout()
        self.use = QPushButton("Use my taps")
        self.use.setEnabled(False)
        self.use.setAutoDefault(False)
        self.use.clicked.connect(self.accept)
        keep = QPushButton("Keep the guess")
        keep.setAutoDefault(False)
        keep.clicked.connect(self.reject)
        for button in (self.use, keep):
            row.addWidget(button)
        layout.addLayout(row)
        self.resize(460, 220)

    def tap(self):
        self.taps.append(time.monotonic())
        if self._position:
            self.positions.append(max(0.0, self._position() - self.REACTION))
            if self._tapped:
                self._tapped(self.positions)
        self.count.setText(f"{len(self.taps)} tap{'' if len(self.taps) == 1 else 's'}")
        self.use.setEnabled(len(self.taps) >= 2)


class TapDialog(QDialog):
    """Tap along with the music where the beat is clear; the beat is then followed from there both ways."""
    ENOUGH = 6  # taps before following can start
    CLICK_TWO = 2  # result: the player would rather click two beats on the waveform

    def __init__(self, parent=None, position=None):
        super().__init__(parent)
        self.setWindowTitle("Give the beat")
        self.taps = []
        self.positions = []  # where in the track each tap was heard
        self.position = position
        self.bpm = None
        self.factor = 1.0
        layout = QVBoxLayout(self)
        self.label = QLabel("Tap along with the beat")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setStyleSheet("font-size: 22px; font-weight: 600; padding: 8px;")
        layout.addWidget(self.label)
        self.enough = QLabel(f"Tap at least {self.ENOUGH} beats.")
        self.enough.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.enough.setStyleSheet("font-size: 14px; padding: 2px;")
        layout.addWidget(self.enough)
        moving = QLabel("Tap where the beat is clear. Hard to hear it here? Click somewhere else on the waveform: this box stays open. "
                        "The beat is then followed forwards and backwards from your taps.")
        moving.setWordWrap(True)
        layout.addWidget(moving)
        tap = QPushButton("Tap (or press T)")
        tap.setMinimumHeight(70)
        tap.setAutoDefault(False)
        tap.clicked.connect(self.tap)
        layout.addWidget(tap)
        # T taps even after a click on the waveform has moved the focus to the main window.
        QShortcut(QKeySequence("T"), self, activated=self.tap, context=Qt.ShortcutContext.ApplicationShortcut)
        row = QHBoxLayout()
        for text, multiplier in (("½", 0.5), ("2×", 2.0)):
            scale = QPushButton(text)
            scale.setAutoDefault(False)
            scale.setToolTip("For very fast music: tap half as often and use 2×")
            scale.clicked.connect(lambda _c=False, m=multiplier: self._scale(m))
            row.addWidget(scale)
        clicks = QPushButton("Click two beats instead")
        clicks.setAutoDefault(False)
        clicks.setToolTip("Click two neighbouring beats on the waveform")
        clicks.clicked.connect(lambda: self.done(self.CLICK_TWO))
        row.addWidget(clicks)
        self.use = QPushButton("Use these taps")
        self.use.setEnabled(False)
        self.use.setAutoDefault(False)
        self.use.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row.addStretch()
        row.addWidget(self.use)
        row.addWidget(cancel)
        layout.addLayout(row)
        self.resize(360, 200)

    def tap(self):
        now = time.monotonic()
        if self.taps and now - self.taps[-1] > 2.5:
            self.taps, self.positions = [], []
        self.taps = (self.taps + [now])[-24:]
        if self.position is not None:
            # Allow about 50 ms for reacting, as with downbeat taps.
            self.positions = (self.positions + [max(0.0, self.position() - 0.05)])[-24:]
        if len(self.taps) >= 3 and self.taps[-1] > self.taps[0]:
            self.bpm = 60.0 * (len(self.taps) - 1) / (self.taps[-1] - self.taps[0]) * self.factor
            self.label.setText(f"{self.bpm:.1f} BPM   ({len(self.taps)} taps)")
        steady = self.steady()
        self.use.setEnabled(len(self.taps) >= self.ENOUGH)
        if len(self.taps) < self.ENOUGH:
            self.enough.setText(f"Keep tapping: {len(self.taps)} of {self.ENOUGH}")
            self.enough.setStyleSheet("font-size: 14px; padding: 2px; color: #fab387;")
        elif steady:
            self.enough.setText("\u2713 Enough: the beat is steady. Keep going to make it more exact, or Use these taps.")
            self.enough.setStyleSheet("font-size: 14px; padding: 2px; color: #a6e3a1; font-weight: 600;")
        else:
            self.enough.setText("Enough taps, but they're uneven: keep tapping evenly.")
            self.enough.setStyleSheet("font-size: 14px; padding: 2px; color: #fab387;")

    def steady(self):
        """Whether the taps are even enough to follow from (within about 8% of each other)."""
        if len(self.taps) < self.ENOUGH:
            return False
        gaps = [b - a for a, b in zip(self.taps, self.taps[1:])]
        mean = sum(gaps) / len(gaps)
        spread = (sum((g - mean) ** 2 for g in gaps) / len(gaps)) ** 0.5
        return spread < 0.08 * mean

    def beat_times(self):
        """Where the beats tapped are in the track, allowing for ½ and 2×."""
        times = list(self.positions)
        if self.factor >= 2.0:
            for _ in range(round(self.factor).bit_length() - 1):
                times = sorted(times + [(a + b) / 2 for a, b in zip(times, times[1:])])
        elif self.factor <= 0.5 and len(times) >= 4:
            times = times[::round(1 / self.factor)]
        return times

    def _scale(self, multiplier):
        self.factor *= multiplier
        if self.bpm:
            self.bpm *= multiplier
            self.label.setText(f"{self.bpm:.1f} BPM")


class BeatSettingsDialog(QDialog):
    """Change the time signature or downbeat, or start over."""
    REDETECT, TAP, REMOVE, PICK_DOWNBEAT = 10, 11, 12, 13
    scaleChosen = Signal(float)  # ½× or 2× (owner, 18 Nov): the window stays open, so the change can be heard
    METERS = (("2/4", 2, False), ("3/4", 3, False), ("4/4", 4, False), ("5/4", 5, False), ("6/4", 6, False), ("7/4", 7, False),
              ("9/4", 9, False), ("12/4", 12, False), ("6/8", 2, True), ("9/8", 3, True), ("12/8", 4, True))

    def meter(self):
        """(beats in a bar, whether each beat is a dotted quarter of three eighths)."""
        return self.METERS[self.per_bar.currentIndex()][1:]

    def __init__(self, track, parent=None, play_beat=False):
        super().__init__(parent)
        self.setWindowTitle("Beat")
        self.action = None
        layout = QVBoxLayout(self)
        self.bpm_label = QLabel()
        self.show_bpm(track.bpm)
        layout.addWidget(self.bpm_label)
        # The beat finder sometimes hears half or double the real tempo (Black Thought came out at half).
        scale_row = QHBoxLayout()
        scale_row.addWidget(QLabel("Tempo is wrong?"))
        for text, factor, tip in (("½×  Half the tempo", 0.5, "The beat found is twice too fast: keep every other beat"),
                                  ("2×  Double the tempo", 2.0, "The beat found is half the real tempo: add a beat between each")):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, f=factor: self.scaleChosen.emit(f))
            scale_row.addWidget(button)
        layout.addLayout(scale_row)
        tip = QLabel("To fix one stretch, right-click it on the waveform or score: correct the beat or the downbeat there, "
                     "or find the beat in a pink stretch.")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        row = QHBoxLayout()
        row.addWidget(QLabel("Time signature"))
        self.per_bar = QComboBox()
        for label, _beats, _compound in self.METERS:
            self.per_bar.addItem(label)
        self.per_bar.setCurrentIndex(next((i for i, m in enumerate(self.METERS) if m[1:] == (track.per_bar, bool(track.compound))), 2))
        self.per_bar.setToolTip("In 6/8, 9/8 and 12/8 the beat is the dotted quarter: tap or count one for every three eighth notes")
        row.addWidget(self.per_bar)
        layout.addLayout(row)
        self.play_beat = QCheckBox("Play the beat (accent on beat 1)")
        self.play_beat.setToolTip("Sounds the mapped beat over the music, with beat 1 of each bar accented")
        self.play_beat.setChecked(play_beat)
        layout.addWidget(self.play_beat)
        pick = QPushButton("Tap the downbeat")
        pick.setMinimumHeight(46)
        pick.setStyleSheet("font-size: 15px; font-weight: 600;")
        pick.setToolTip("Tap a button on beat 1 along with the music, for as many bars as you like")
        pick.setAutoDefault(False)
        pick.clicked.connect(lambda: self._finish(self.PICK_DOWNBEAT))
        layout.addWidget(pick)
        tap = QPushButton("Tap the tempo")  # always here (owner, 16 Nov)
        tap.setMinimumHeight(46)
        tap.setStyleSheet("font-size: 15px; font-weight: 600;")
        tap.setToolTip("Tap along with the beat where it's clear; the beat is followed from there both ways")
        tap.setAutoDefault(False)
        tap.clicked.connect(lambda: self._finish(self.TAP))
        layout.addWidget(tap)
        for text, handler in (
            ("Find the beat again from scratch", lambda: self._finish(self.REDETECT)),
            ("Remove the beat (back to Speed %)", lambda: self._finish(self.REMOVE)),
        ):
            button = QPushButton(text)
            button.setAutoDefault(False)
            button.clicked.connect(handler)
            layout.addWidget(button)
        done = QPushButton("Done")
        done.clicked.connect(self.accept)
        layout.addWidget(done)

    def show_bpm(self, bpm):
        self.bpm_label.setText(f"{bpm:.1f} BPM at normal speed" if bpm else "Finding the beat…")
        self.bpm_label.setStyleSheet("font-size: 15px; font-weight: 600;")

    def _finish(self, action):
        self.action = action
        self.accept()
