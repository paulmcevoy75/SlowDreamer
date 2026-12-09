"""Microtonal mode (owner, 17 Nov): the pitch line on a tall treble and bass staff with a guide line for every
semitone and quarter tone, for speech, bird song, melisma and microtonal music. "Notes" rounds the line into
notes a quarter tone (or a semitone) apart. Bar lines from the beat, none, or every so many seconds; section
markers show and can be added from the right-click menu."""

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QVBoxLayout,
                               QWidget)

from src.features.pitch_line import cents_label, quarter_tone_notes, round_notes, speech_notes, spell_micro, written_shift
from src.ui.notes_panel import INK, PAPER, HIGHLIGHT, F_CLEF, G_CLEF, music_font

LINE = QColor("#0b3fc4")  # dark blue, thick enough to read (owner, 17 Nov: "too thin and light")
# Note-high line (owner, 17 Nov): black, one staff space tall where the pitch holds ("the height of one space, like a
# real note"), thinning to a quarter of that where it moves fast, on a staff twice as tall again so changes show.
BAND = QColor("#000000")
BAND_STEP = 30  # pixels per staff step with the note-high line (about 4x the score's)
BAND_STEADY, BAND_RACING, BAND_THINNEST = 3.0, 30.0, 0.25  # semitones a second: full height below, thinnest above
GUIDE = QColor(0, 0, 0, 38)
QUARTER_GUIDE = QColor(0, 0, 0, 18)
MARKER = QColor("#d20f39")
BAR = QColor(0, 0, 0, 120)
# Bravura (SMuFL): sharp, quarter-tone sharp and three-quarter-tone sharp (Stein), and treble clefs written lower.
ACCIDENTAL = {0.5: "", 1.0: "", 1.5: "", -0.5: "", -1.0: "", -1.5: ""}  # Stein-Zimmermann
ARABIC = {0.5: "", 1.0: "", 1.5: "", -0.5: "", -1.0: "", -1.5: ""}  # maqam
# Write as (owner, 17 Nov): (label, rounding step, style).
WRITE_AS = (("Quarter tones (Stein-Zimmermann)", 0.5, "stein"), ("Arabic maqam quarter tones", 0.5, "arabic"),
            ("Semitones", 1.0, "plain"), ("Semitones with cents", 1.0, "cents"))
G_CLEF_8VA, G_CLEF_15MA = "", ""  # treble clefs with 8 or 15 above: sounds one or two octaves higher than written
LETTER_STEP = {"C": 0, "D": 1, "E": 2, "F": 3, "G": 4, "A": 5, "B": 6}
_NATURALS = [m for m in range(0, 128) if m % 12 in (0, 2, 4, 5, 7, 9, 11)]
_NATURAL_POSITIONS = [(m // 12 - 1) * 7 + (0, 2, 4, 5, 7, 9, 11).index(m % 12) for m in _NATURALS]
LOWEST, HIGHEST = 36, 96  # the written range drawn: C2 to C7


def staff_position(midi):
    """Where a pitch sits on the staff in steps from C0 (a line or a space each step), between steps for sharps and quarter tones."""
    return float(np.interp(midi, _NATURALS, _NATURAL_POSITIONS))


class PitchCanvas(QWidget):
    """The tall staff and the line. Draws any stretch of time into any rectangle, for the screen and for printing."""

    seekRequested = Signal(float)
    contextRequested = Signal(float, object)
    STEP = 15  # pixels per staff step: twice the score's, so quarter tones have room
    MARGIN = 120

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.hop = 0.0
        self.midi = np.zeros(0, np.float32)
        self.notes = []
        self.show_notes = False
        self.round_step = 0.5
        self.style = "stein"
        self.shift = 0  # written this many semitones below how it sounds (bird song: 24, a 15 above the clef)
        self.low = LOWEST  # the lowest written pitch drawn: treble only (from F3) for very high sounds (owner, 17 Nov)
        self.high = HIGHEST  # the highest: lower with Bass only
        self.clef_choice = "both"  # Notation options > Clefs (owner, 2 Dec 2026: "treble only" kept both clefs)
        self.fit_height = None  # the room there is: the staff shrinks to it (owner, 2 Dec 2026, a 13" laptop)
        self.transpose = 0  # the app's pitch shift
        self.pixels_per_second = 120.0
        self.STEP = PitchCanvas.STEP  # taller with the note-high line
        self.band = False
        self.speech = False  # one note a syllable (owner, 17 Nov)
        self.level = None
        self.onsets = None
        self.view_time = 0.0  # the time at the left of the music
        self.playhead = 0.0
        self.bar_times = lambda: []
        self.marker_times = lambda: []
        self.setFixedHeight(self._height())

    @property
    def treble_only(self):
        return bool(self.shift) or self.clef_choice == "treble"

    @property
    def bass_only(self):
        return not self.shift and self.clef_choice == "bass"

    def _steps(self):
        """Staff steps from top to bottom, with room above and below."""
        return staff_position(getattr(self, "high", HIGHEST)) - staff_position(getattr(self, "low", LOWEST)) + 10

    def _height(self):
        return int(self._steps() * self.STEP)

    def _relayout(self):
        """The written range for the clefs shown, and a step that fits the room (never above the usual size, never
        so small the quarter tones run together). Only the range the line uses is drawn, with the staves always whole
        (owner, 2 Dec 2026: speech took up far too much room)."""
        line = self.midi[~np.isnan(self.midi)] - self.shift + self.transpose if len(self.midi) else np.zeros(0)
        lo, hi = (float(np.percentile(line, 2)), float(np.percentile(line, 98))) if len(line) else (99.0, 0.0)
        bottom = 60 if self.treble_only else 41  # middle C under the treble staff; F2 under the bass staff
        top = 60 if self.bass_only else 79  # middle C over the bass staff; G5 over the treble staff
        self.low = int(max(LOWEST, min(bottom, math.floor(lo) - 2)))
        self.high = int(min(HIGHEST, max(top, math.ceil(hi) + 2)))
        usual = BAND_STEP if self.band else PitchCanvas.STEP
        self.STEP = usual if not self.fit_height else max(4.0, min(float(usual), self.fit_height / self._steps()))
        self.setFixedHeight(self._height())
        self.update()

    def set_clef(self, choice):
        self.clef_choice = choice or "both"
        self._relayout()

    def fit_to(self, height):
        self.fit_height = height if height and height > 0 else None
        self._relayout()

    def y_of(self, position, top=0.0, step=None):
        step = step or self.STEP
        return top + (staff_position(self.high) + 4 - position) * step

    def set_line(self, hop, midi, level=None, onsets=None):
        self.hop = float(hop)
        self.midi = np.array([np.nan if m is None else m for m in midi], dtype=np.float32)
        self.level = None if level is None or len(level) != len(self.midi) else np.asarray(level, dtype=np.float64)
        self.onsets = list(onsets or [])
        self.shift = written_shift(self.midi)
        # Bird song and other very high sounds: the treble staff only (owner, 17 Nov), written an octave or two lower.
        self._relayout()
        self._round()

    def set_rounding(self, show, step, style="stein", speech=False):
        self.show_notes, self.round_step, self.style, self.speech = show, step, style, speech
        self._round()

    def set_band(self, on):
        """The note-high line, on a staff stretched to show small changes, or the thin blue line."""
        self.band = bool(on)
        self._relayout()

    def _round(self):
        if not len(self.midi):
            self.notes = []
        else:
            times = np.arange(len(self.midi)) * self.hop
            if self.speech and self.level is not None:
                found = speech_notes(times, self.midi, self.level, self.onsets)
            else:
                found = quarter_tone_notes(times, self.midi, hold=0.32 if self.round_step == 0.5 else 0.6)
            self.notes = round_notes(found, self.round_step)
        self.update()

    def time_at(self, x):
        return self.view_time + (x - self.MARGIN) / self.pixels_per_second

    def set_playhead(self, seconds, playing):
        self.playhead = seconds
        width = max(1, self.width() - self.MARGIN)
        shown = width / self.pixels_per_second
        if playing or not (self.view_time <= seconds <= self.view_time + shown):
            self.view_time = max(0.0, seconds - 0.25 * shown)
        self.update()

    def zoom(self, factor):
        self.pixels_per_second = max(8.0, min(2000.0, self.pixels_per_second * factor))
        self.update()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.25 if event.angleDelta().y() > 0 else 0.8)
            event.accept()
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.view_time = max(0.0, self.view_time - event.angleDelta().y() / 120 * 80 / self.pixels_per_second)
            self.update()
            event.accept()
        else:
            event.ignore()  # the page scrolls up and down

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().x() > self.MARGIN:
            self.seekRequested.emit(max(0.0, self.time_at(event.position().x())))

    def contextMenuEvent(self, event):
        self.contextRequested.emit(max(0.0, self.time_at(event.pos().x())), event.globalPos())

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = self.width() - self.MARGIN
        self.draw(p, QRectF(0, 0, self.width(), self.height()), self.view_time, self.view_time + width / self.pixels_per_second,
                  playhead=self.playhead)
        p.end()

    def draw(self, p, rect, start, end, playhead=None, step=None, title=None):
        """The staff, guides, bar lines, markers and the line (or notes) from ``start`` to ``end`` seconds, in ``rect``."""
        printing = step is not None
        step = step or self.STEP
        top = rect.top()
        margin = self.MARGIN * step / self.STEP
        left, right = rect.left() + margin, rect.right()
        scale = (right - left) / max(1e-6, end - start)
        x_of = lambda t: left + (t - start) * scale
        y_of = lambda midi: self.y_of(staff_position(midi), top, step)
        p.fillRect(rect, PAPER)
        # A guide line for every semitone, a fainter one for every quarter tone, and the C's named.
        small = QFont()
        small.setPixelSize(max(8, int(0.8 * step)))
        p.setFont(small)
        for semi in range(self.low, self.high + 1):
            p.setPen(QPen(GUIDE, 1, Qt.PenStyle.SolidLine if printing else Qt.PenStyle.DotLine))
            y = y_of(semi)
            p.drawLine(QPointF(left, y), QPointF(right, y))
            if semi < self.high:
                p.setPen(QPen(QUARTER_GUIDE, 1, Qt.PenStyle.SolidLine if printing else Qt.PenStyle.DotLine))
                y = y_of(semi + 0.5)
                p.drawLine(QPointF(left, y), QPointF(right, y))
            if semi % 12 == 0:
                p.setPen(QColor(0, 0, 0, 120))
                p.drawText(QPointF(left - 1.9 * step, y_of(semi) + 0.35 * step), f"C{semi // 12 - 1 + self.shift // 12}")
        # The two staves: treble E4 to F5, bass G2 to A3.
        p.setPen(QPen(INK, 1.2))
        lines = (() if self.bass_only else (30, 32, 34, 36, 38)) + (() if self.treble_only else (18, 20, 22, 24, 26))
        for position in lines:
            y = self.y_of(position, top, step)
            p.drawLine(QPointF(rect.left() + 4, y), QPointF(right, y))
        p.setFont(music_font(2 * step))
        treble = {24: G_CLEF_15MA, 12: G_CLEF_8VA}.get(self.shift, G_CLEF)
        if not self.bass_only:
            p.drawText(QPointF(rect.left() + 0.6 * step, self.y_of(32, top, step)), treble)
        if not self.treble_only:
            p.drawText(QPointF(rect.left() + 0.6 * step, self.y_of(24, top, step)), F_CLEF)
        staff_top, staff_bottom = self.y_of(max(lines), top, step), self.y_of(min(lines), top, step)
        p.drawLine(QPointF(rect.left() + 4, staff_top), QPointF(rect.left() + 4, staff_bottom))
        p.save()
        p.setClipRect(QRectF(left, rect.top(), right - left, rect.height()))
        # Bar lines and section markers.
        p.setPen(QPen(BAR, 1.2))
        for t in self.bar_times():
            if start <= t <= end:
                p.drawLine(QPointF(x_of(t), staff_top), QPointF(x_of(t), staff_bottom))
        p.setFont(small)
        for t, label in self.marker_times():
            if start - 1 <= t <= end:
                p.setPen(QPen(MARKER, 1.5))
                p.drawLine(QPointF(x_of(t), rect.top()), QPointF(x_of(t), rect.bottom()))
                if label:
                    p.drawText(QPointF(x_of(t) + 3, rect.top() + 1.2 * step), label)
        offset = self.transpose - self.shift
        if len(self.midi) and self.hop > 0:
            first = max(0, int((start - 0.1) / self.hop))
            last = min(len(self.midi), int((end + 0.1) / self.hop) + 1)
            line = self.midi[first:last] + offset
            if self.band:
                self._draw_band(p, line, first, x_of, y_of, step, right - left)
                line = line[:0]
            colour = QColor(LINE)
            if self.show_notes:
                colour.setAlpha(170)  # under the notes, still easy to see
            p.setPen(QPen(colour, max(3.0, (0.22 if self.show_notes else 0.3) * step), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            path = QPainterPath()
            drawing = False
            previous = 0.0
            every = max(1, int(len(line) / max(1.0, 2 * (right - left))))  # never more than two points a pixel
            for index in range(0, len(line), every):
                m = line[index]
                if np.isnan(m) or not (self.low - 6 <= m <= self.high + 6):
                    drawing = False
                    continue
                point = QPointF(x_of((first + index) * self.hop), y_of(float(m)))
                if drawing and abs(m - previous) > 3:
                    drawing = False  # a leap: no line drawn up or down to it
                previous = m
                if drawing:
                    path.lineTo(point)
                else:
                    path.moveTo(point)
                    drawing = True
            p.drawPath(path)
        if self.show_notes:
            self._draw_notes(p, start, end, x_of, top, step, offset)
        if playhead is not None and start <= playhead <= end:
            p.setPen(QPen(HIGHLIGHT, 2))
            p.drawLine(QPointF(x_of(playhead), rect.top()), QPointF(x_of(playhead), rect.bottom()))
        p.restore()
        if title:
            font = QFont()
            font.setPixelSize(int(1.4 * step))
            p.setFont(font)
            p.setPen(INK)
            p.drawText(QPointF(left, rect.top() + 1.5 * step), title)

    def _draw_band(self, p, line, first, x_of, y_of, step, width):
        """The note-high line: each voiced stretch a filled shape one staff space tall (2 steps) around the pitch,
        thinner where the pitch moves fast, rounded at both ends like a note head. Pitch smoothed over 5 moments
        (about 30 ms) so wobbles don't make ragged edges. Grey under notes so they still read."""
        from scipy.ndimage import uniform_filter1d
        colour = QColor(BAND)
        if self.show_notes:
            colour.setAlpha(80)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(colour)
        half = step  # half a space
        every = max(1, int(len(line) / max(1.0, 2 * width)))
        breaks = np.isnan(line) | (line < self.low - 6) | (line > self.high + 6)
        jumps = np.zeros(len(line), bool)
        jumps[1:] = np.abs(np.diff(np.nan_to_num(line))) > 3  # a leap starts a new shape
        shape = QPainterPath()
        shape.setFillRule(Qt.FillRule.WindingFill)  # one even shape where pieces overlap (grey under notes)
        index = 0
        while index < len(line):
            if breaks[index]:
                index += 1
                continue
            end = index + 1
            while end < len(line) and not breaks[end] and not jumps[end]:
                end += 1
            run = line[index:end].astype(np.float64)
            if len(run) >= 5:
                run = uniform_filter1d(run, 5, mode="nearest")
            if len(run) > 2:
                speed = np.abs(np.gradient(run, self.hop))
                speed = uniform_filter1d(speed, min(9, len(speed)), mode="nearest")
            else:
                speed = np.zeros(len(run))
            thick = np.clip(1 - (speed - BAND_STEADY) / (BAND_RACING - BAND_STEADY) * (1 - BAND_THINNEST), BAND_THINNEST, 1.0)
            picks = list(range(0, len(run), every))
            if picks[-1] != len(run) - 1:
                picks.append(len(run) - 1)
            xs = [x_of((first + index + k) * self.hop) for k in picks]
            ys = [y_of(float(run[k])) for k in picks]
            fs = [float(thick[k]) for k in picks]
            if len(picks) > 1:
                top = [QPointF(x, y - half * f) for x, y, f in zip(xs, ys, fs)]
                bottom = [QPointF(x, y + half * f) for x, y, f in zip(xs, ys, fs)]
                shape.addPolygon(QPolygonF(top + bottom[::-1]))
            for k in ((0, -1) if len(picks) > 1 else (0,)):
                shape.addEllipse(QPointF(xs[k], ys[k]), 0.6 * half * fs[k], half * fs[k])
            index = end
        p.drawPath(shape.simplified())
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _draw_notes(self, p, start, end, x_of, top, step, offset):
        space = 2 * step
        font = music_font(space)
        small = QFont()
        small.setPixelSize(max(8, int(0.9 * step)))
        glyphs = ARABIC if self.style == "arabic" else ACCIDENTAL
        previous = None
        for s, e, pitch, actual in self.notes:
            rising = previous is None or pitch >= previous
            previous = pitch
            if e < start or s > end:
                continue
            written = pitch + offset
            if not (self.low - 4 <= written <= self.high + 4):
                continue
            letter, octave, alter = spell_micro(written, self.style, rising)
            position = octave * 7 + LETTER_STEP[letter]
            y = self.y_of(position, top, step)
            x = x_of(s)
            p.setPen(QPen(INK, 1))
            for ledger in self._ledgers(position, treble_only=self.treble_only, bass_only=self.bass_only):
                ly = self.y_of(ledger, top, step)
                p.drawLine(QPointF(x - 0.3 * space, ly), QPointF(x + 1.55 * space, ly))
            p.setBrush(INK)
            p.drawEllipse(QRectF(x, y - 0.45 * space, 1.25 * space, 0.9 * space))
            p.setPen(QPen(INK, max(1.5, 0.25 * step)))
            p.drawLine(QPointF(x + 1.25 * space, y), QPointF(max(x + 1.25 * space, x_of(e)), y))
            p.setPen(INK)
            if alter in glyphs:
                p.setFont(font)
                p.drawText(QPointF(x - 1.1 * space, y), glyphs[alter])
            if self.style == "cents":
                label = cents_label(actual + offset, written)
                if label:
                    p.setFont(small)
                    p.drawText(QPointF(x, y - 0.9 * space), label)
        p.setBrush(Qt.BrushStyle.NoBrush)

    @staticmethod
    def _ledgers(position, treble_only=False, bass_only=False):
        if treble_only and position <= 28:
            return list(range(28, position - 1, -2))  # below the treble staff: middle C and down
        if bass_only and position >= 28:
            return list(range(28, position + 1, 2))  # above the bass staff: middle C and up
        if position == 28:
            return [28]
        if position >= 40:
            return list(range(40, position + 1, 2))
        if position <= 16:
            return list(range(16, position - 1, -2))
        return []


class PitchPage(QWidget):
    """Microtonal mode in the notes panel: what to follow, notes or the line alone, and bar lines."""

    lineWanted = Signal(str)  # the part to follow ("whole" for the recording)
    seekRequested = Signal(float)
    contextRequested = Signal(float, object)

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        row = QHBoxLayout()
        row.setContentsMargins(4, 0, 4, 0)
        self.follow = QComboBox()
        self.follow.addItem("Whole recording", "whole")
        self.follow.setToolTip("What to follow. On a full band, split the instruments first and follow the voice or the soloist.")
        self.follow.activated.connect(lambda _i: self.request())
        self.notes_box = QCheckBox("Notes")
        self.notes_box.setToolTip("Round the line into notes, for microtonal music and to print or export")
        self.round_box = QComboBox()  # Write as
        for label, _step, style in WRITE_AS:
            self.round_box.addItem(label, style)
        self.round_box.setToolTip("How the notes are written: quarter-tone sharps and flats as in classical scores, Arabic maqam "
                                  "accidentals, or the nearest semitone with the cents it's off written above")
        self.speech_box = QCheckBox("Speech")
        self.speech_box.setToolTip("Speech and rap: one note a syllable, at the syllable's middle pitch, instead of a note for "
                                   "every turn of the voice")
        self.band_box = QCheckBox("Note-high line")
        self.band_box.setToolTip("Draw the pitch as a black line one staff space tall, like a long note, thinning where the "
                                 "pitch moves fast. The staff grows taller so small changes show.")
        self.bars = QComboBox()
        for label, mode in (("Bar lines from the beat", "beat"), ("No bar lines", "none"), ("A bar line every…", "seconds")):
            self.bars.addItem(label, mode)
        self.seconds = QDoubleSpinBox()
        self.seconds.setRange(0.25, 60.0)
        self.seconds.setSingleStep(0.5)
        self.seconds.setSuffix(" s")
        self.seconds.setToolTip("Seconds between bar lines")
        self.status = QLabel("")
        self.status.setStyleSheet("color: gray;")
        for widget in (QLabel("Follow"), self.follow, self.notes_box, self.round_box, self.speech_box, self.band_box, self.bars,
                       self.seconds, self.status):
            row.addWidget(widget)
        row.addStretch()
        layout.addLayout(row)
        # One staff per part when the track is split (owner, 17 Nov: "if it's split put them on different staffs"):
        # every staff moves together; each is named. Unsplit, or following one part, there is one.
        self.holder = QWidget()
        self.column = QVBoxLayout(self.holder)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(0)
        self.column.addStretch()
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.holder)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.scroll, 1)
        self.rows = {}  # key ("whole" or a part): (name label, canvas)
        self.clef_choice = "both"
        self.labels = {"whole": "Whole recording"}
        self.marker_source = lambda: []
        self.transpose = 0
        self.notes_box.setChecked(settings.value("micro/notes", False, type=bool))
        self.round_box.setCurrentIndex(max(0, self.round_box.findData(settings.value("micro/write_as", "stein", type=str))))
        self.speech_box.setChecked(settings.value("micro/speech", False, type=bool))
        self.band_box.setChecked(settings.value("micro/band", False, type=bool))
        self.bars.setCurrentIndex(max(0, self.bars.findData(settings.value("micro/bars", "beat", type=str))))
        self.seconds.setValue(settings.value("micro/seconds", 5.0, type=float))
        for signal in (self.notes_box.toggled, self.round_box.currentIndexChanged, self.bars.currentIndexChanged, self.seconds.valueChanged,
                       self.speech_box.toggled, self.band_box.toggled):
            signal.connect(self._options)
        self.beat_bars = lambda: []
        self.duration = 0.0
        self._row("whole")
        self._options()
        self._centred = set()

    def _row(self, key):
        """The staff for the recording or one part, made the first time it's needed."""
        if key in self.rows:
            return self.rows[key][1]
        title = QLabel(self.labels.get(key, key.capitalize()))
        title.setStyleSheet("font-weight: bold; padding: 4px 8px 0 8px;")
        canvas = PitchCanvas()
        canvas.seekRequested.connect(self.seekRequested)
        canvas.contextRequested.connect(self.contextRequested)
        canvas.bar_times = lambda c=canvas: self._bar_times(c)
        canvas.marker_times = lambda: self.marker_source()
        canvas.transpose = self.transpose
        canvas.clef_choice = self.clef_choice
        lead = self.rows.get("whole")
        if lead is not None:
            canvas.pixels_per_second, canvas.view_time, canvas.playhead = lead[1].pixels_per_second, lead[1].view_time, lead[1].playhead
        style = self.round_box.currentData()
        canvas.set_band(self.band_box.isChecked())
        canvas.set_rounding(self.notes_box.isChecked(), next(step for _l, step, name in WRITE_AS if name == style), style,
                            self.speech_box.isChecked())
        self.column.insertWidget(self.column.count() - 1, title)
        self.column.insertWidget(self.column.count() - 1, canvas)
        self.rows[key] = (title, canvas)
        return canvas

    def shown(self):
        """The keys of the staves showing: every part, or the one followed."""
        follow = self.follow.currentData() or "whole"
        if follow == "all":
            return [key for key in self.labels if key != "whole"] or ["whole"]
        return [follow]

    def _arrange(self):
        keys = self.shown()
        for key in keys:
            self._row(key)
        for key, (title, canvas) in self.rows.items():
            title.setVisible(key in keys and len(keys) > 1)
            canvas.setVisible(key in keys)
        self._fit()

    def _fit(self):
        """Every staff showing fits the room (owner, 2 Dec 2026: on a 13" laptop it didn't show); with many parts
        it scrolls once the staves are as small as they go."""
        keys = [key for key in self.shown() if key in self.rows]
        if not keys:
            return
        room = self.scroll.viewport().height() - (24 * len(keys) if len(keys) > 1 else 0)
        for key in keys:
            self.rows[key][1].fit_to(max(1, room // len(keys)))

    def set_clef(self, choice):
        """Notation options > Clefs: treble and bass, treble only or bass only."""
        self.clef_choice = choice or "both"
        for _title, canvas in self.rows.values():
            canvas.set_clef(self.clef_choice)
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    @property
    def canvas(self):
        """The first staff showing (the one exported as MusicXML)."""
        return self._row(self.shown()[0])

    def canvases(self):
        return [self.rows[key][1] for key in self.shown() if key in self.rows]

    def zoom(self, factor):
        for _title, canvas in self.rows.values():
            canvas.zoom(factor)

    def set_transpose(self, semitones):
        self.transpose = semitones
        for _title, canvas in self.rows.values():
            canvas.transpose = semitones
            canvas.update()

    def _options(self, *_args):
        self.seconds.setVisible(self.bars.currentData() == "seconds")
        self.round_box.setEnabled(self.notes_box.isChecked())
        self.speech_box.setEnabled(self.notes_box.isChecked())
        self.settings.setValue("micro/notes", self.notes_box.isChecked())
        self.settings.setValue("micro/speech", self.speech_box.isChecked())
        self.settings.setValue("micro/band", self.band_box.isChecked())
        self.settings.setValue("micro/write_as", self.round_box.currentData())
        self.settings.setValue("micro/bars", self.bars.currentData())
        self.settings.setValue("micro/seconds", self.seconds.value())
        style = self.round_box.currentData()
        step = next(step for _label, step, name in WRITE_AS if name == style)
        for _title, canvas in getattr(self, "rows", {}).values():
            if canvas.band != self.band_box.isChecked():
                canvas.set_band(self.band_box.isChecked())
            canvas.set_rounding(self.notes_box.isChecked(), step, style, self.speech_box.isChecked())
        if getattr(self, "rows", None):
            self._fit()

    def _bar_times(self, canvas=None):
        canvas = canvas or self.canvas
        mode = self.bars.currentData()
        if mode == "beat":
            return self.beat_bars()
        if mode == "seconds":
            every = self.seconds.value()
            view = canvas.view_time
            first = math.floor(max(0.0, view - 1) / every)
            last = math.ceil((view + canvas.width() / canvas.pixels_per_second + 1) / every)
            return [k * every for k in range(first, last + 1)]
        return []

    def bar_times_between(self, start, end):
        mode = self.bars.currentData()
        if mode == "seconds":
            every = self.seconds.value()
            return [k * every for k in range(int(start // every), int(end // every) + 2)]
        return self.beat_bars() if mode == "beat" else []

    def set_parts(self, parts):
        """The split parts: [(id, label)]. Split, every part gets its own staff unless one was chosen to follow."""
        current = self.follow.currentData()
        had_parts = len(self.labels) > 1
        self.labels = {"whole": "Whole recording", **{part: label for part, label in parts}}
        for key, (title, _canvas) in self.rows.items():
            title.setText(self.labels.get(key, key.capitalize()))
        self.follow.blockSignals(True)
        self.follow.clear()
        if parts:
            self.follow.addItem("Every part", "all")
        self.follow.addItem("Whole recording", "whole")
        for part, label in parts:
            self.follow.addItem(label, part)
        if parts and (not had_parts or current in (None, "whole")):
            current = "all"
        self.follow.setCurrentIndex(max(0, self.follow.findData(current)))
        self.follow.blockSignals(False)
        self._arrange()
        if self.isVisible() and any(len(self._row(key).midi) == 0 for key in self.shown()):
            self.request()

    def request(self):
        self._arrange()
        wanted = [key for key in self.shown() if len(self._row(key).midi) == 0]
        if wanted:
            self.status.setText("Following the pitch…")
        for key in wanted:
            self.lineWanted.emit(key)

    def clear(self):
        for key in [k for k in self.rows if k != "whole"]:
            title, canvas = self.rows.pop(key)
            for widget in (title, canvas):
                self.column.removeWidget(widget)
                widget.deleteLater()
        self.rows["whole"][1].set_line(0.0, [])
        self.set_parts([])
        self._centred = set()
        self.status.setText("")

    def set_line(self, part, result):
        canvas = self._row(part)
        canvas.set_line(result["hop"], result["midi"], result.get("level"), result.get("onsets"))
        self._arrange()
        voiced = [m for m in result["midi"] if m is not None]
        mark = {24: " (sounds two octaves higher than written: 15 on the clef)", 12: " (sounds an octave higher than written: 8 on the clef)"}.get(canvas.shift, "")
        waiting = any(len(self._row(key).midi) == 0 for key in self.shown())
        self.status.setText("Following the pitch…" if waiting else ("" if voiced else "No clear pitch found. ") + (mark if len(self.shown()) == 1 else ""))
        if voiced and part not in self._centred and part == self.shown()[0]:
            self._centred.add(part)
            middle = float(np.median(voiced)) - canvas.shift
            y = canvas.pos().y() + canvas.y_of(staff_position(middle))
            self.scroll.verticalScrollBar().setValue(int(y - self.scroll.viewport().height() / 2))

    def set_playhead(self, seconds, playing):
        for canvas in self.canvases():
            canvas.set_playhead(seconds, playing)

    def has_line(self):
        return all(len(self._row(key).midi) > 0 for key in self.shown())

    def export_pdf(self, path, title, start=0.0, end=None, seconds_per_line=None):
        """Landscape pages. A line is 10 seconds, or less where notes come thick and fast, so each has room for its
        head and sharp. Split: every part's staff in each line, named, one line a page; otherwise two lines a page."""
        from PySide6.QtCore import QMarginsF
        from PySide6.QtGui import QPageLayout, QPageSize, QPdfWriter
        canvases = [(self.labels.get(key, key), self.rows[key][1]) for key in self.shown() if key in self.rows and len(self.rows[key][1].midi)]
        if not canvases:
            return
        lead = canvases[0][1]
        end = end if end is not None else max(len(c.midi) * c.hop for _n, c in canvases)
        writer = QPdfWriter(path)
        writer.setResolution(150)
        writer.setPageLayout(QPageLayout(QPageSize(QPageSize.PageSizeId.Letter), QPageLayout.Orientation.Landscape,
                                         QMarginsF(12, 12, 12, 12), QPageLayout.Unit.Millimeter))
        writer.setTitle(title)
        page = writer.pageLayout().paintRectPixels(writer.resolution())
        per_page = 2 if len(canvases) == 1 else 1
        system = page.height() / per_page
        tall = [c._steps() for _n, c in canvases]
        step = system / sum(tall)
        if seconds_per_line is None:
            seconds_per_line = 10.0
            starts = sorted(n[0] for _name, c in canvases if c.show_notes for n in c.notes if start <= n[0] < end)
            if len(starts) > 4 * len(canvases):
                gap = float(np.percentile(np.diff(starts), 25)) * len(canvases)  # the quicker notes set the room
                room = page.width() - lead.MARGIN * step / lead.STEP
                seconds_per_line = float(np.clip(room * gap / (3.2 * 2 * step), 1.5, 10.0))
        painter = QPainter(writer)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        lines = max(1, math.ceil((end - start) / seconds_per_line))
        kept = [c.bar_times for _n, c in canvases]
        for _n, c in canvases:
            c.bar_times = lambda: self.bar_times_between(start, end)
        font = QFont()
        font.setPixelSize(max(10, int(1.6 * step)))
        font.setBold(True)
        try:
            for index in range(lines):
                if index and index % per_page == 0:
                    writer.newPage()
                a = start + index * seconds_per_line
                y = (index % per_page) * system
                for k, (name, c) in enumerate(canvases):
                    height = tall[k] * step
                    c.draw(painter, QRectF(0, y, page.width(), height), a, a + seconds_per_line, step=step,
                           title=title if index == 0 and k == 0 else None)
                    if len(canvases) > 1:
                        painter.setFont(font)
                        painter.setPen(INK)
                        painter.drawText(QPointF(c.MARGIN * step / c.STEP, y + height - 0.6 * step), name)
                    y += height
        finally:
            for (_n, c), bars in zip(canvases, kept):
                c.bar_times = bars
            painter.end()
