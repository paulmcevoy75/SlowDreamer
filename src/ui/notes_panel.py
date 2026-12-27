"""Note guesses: a falling-notes piano and a scrolling grand staff."""

import bisect
import math
import sys
import threading
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, QRect, QRectF, QPointF, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel, QMessageBox,
    QFrame, QPushButton, QScrollArea, QScrollBar, QSizePolicy, QSlider, QSpinBox, QStackedWidget, QToolButton, QVBoxLayout, QWidget, QWidgetAction, QMenu,
)

from src.features.chords import find_chords
from src.features.measures import full_measures as measures_span
from src.features.midi import write_midi
from src.features.instruments import ANY_INSTRUMENT, BASSES, BY_NAME, FAMILIES, KEYED, OCTAVE_UP, TRANSPOSITION_STEPS, staff_kind, drop_unlikely, in_range, one_note_at_a_time, single_line
from src.features.guitar_tab import BASS_TUNINGS, GUITAR_TUNINGS, OPEN_STRINGS, fingerings, strings_for
from src.features.rhythm import DIVISIONS, beat_grids, snap_to, spell as spell_rhythm, written_ends
from src.features.notation import COMPOUND_PARTS, LIGHT, FLAT, NATURAL, NATURAL_SEMITONES, SHARP, key_alterations, snap_beat, snap_in_beat, spell, triplet_beats, chord_hint
from src.ui.widgets import ElideLabel, FlowLayout, format_time, group as tool_group

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
BLACK_KEYS = {1, 3, 6, 8, 10}
LOW, HIGH = 21, 108
# Staff positions in the treble clef, as diatonic steps from C0.
SHARP_STEPS = [38, 35, 39, 36, 33, 37, 34]
FLAT_STEPS = [34, 37, 33, 36, 32, 35, 31]
KEYS = [("C major / A minor", 0), ("G major / E minor", 1), ("D major / B minor", 2), ("A major / F# minor", 3),
        ("E major / C# minor", 4), ("B major / G# minor", 5), ("F# major / D# minor", 6), ("F major / D minor", -1),
        ("Bb major / G minor", -2), ("Eb major / C minor", -3), ("Ab major / F minor", -4), ("Db major / Bb minor", -5),
        ("Gb major / Eb minor", -6)]


# Symbols from the Bravura music font (SMuFL): each sits on the staff at its own baseline.
G_CLEF, F_CLEF = "", ""
HEAD_X = "\ue0a9"  # a cross note head, for cymbals and hi-hat on a drum staff
PERCUSSION_CLEF = ""
HEAD_WHOLE, HEAD_HALF, HEAD_BLACK = "", "", ""
ACCIDENTALS = {FLAT: "", NATURAL: "", SHARP: ""}
FLAGS_UP, FLAGS_DOWN = ("", ""), ("", "")
OTTAVA_UP, OTTAVA_DOWN = "", ""
REST_WHOLE, REST_HALF, REST_QUARTER, REST_EIGHTH = "\ue4e3", "\ue4e4", "\ue4e5", "\ue4e6"
REST_16TH, REST_32ND = "\ue4e7", "\ue4e8"
REST_GLYPHS = {"whole": REST_WHOLE, "half": REST_HALF, "quarter": REST_QUARTER, "eighth": REST_EIGHTH, "16th": REST_16TH,
               "32nd": REST_32ND}
# A written value's look: (hollow head, stem, flags).
VALUE_SHAPES = {"whole": (True, False, 0), "half": (True, True, 0), "quarter": (False, True, 0), "eighth": (False, True, 1),
                "16th": (False, True, 2), "32nd": (False, True, 2)}
AUGMENTATION_DOT, METRONOME_DOT = "\ue1e7", "\uecb7"
FERMATA = "\ue4c0"  # fermataAbove
METRONOME_QUARTER = ""
G_CLEF_8VB, F_CLEF_8VB = "", ""
TUPLET_3 = ""
INK, PAPER, HIGHLIGHT = QColor("#1e1e2e"), QColor("#fbf8f1"), QColor("#d20f39")
_MUSIC_FAMILY = []


def music_font(space):
    """Bravura at the size where one staff space is ``space`` pixels (the font is 4 spaces high)."""
    if not _MUSIC_FAMILY:
        root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
        loaded = QFontDatabase.addApplicationFont(str(root / "src" / "assets" / "Bravura.otf"))
        families = QFontDatabase.applicationFontFamilies(loaded) if loaded >= 0 else []
        _MUSIC_FAMILY.append(families[0] if families else "Bravura")
    font = QFont(_MUSIC_FAMILY[0])
    font.setPixelSize(max(4, round(4 * space)))
    return font


def midi_name(midi: int) -> str:
    return f"{NOTE_NAMES[midi % 12]}{midi // 12 - 1}"


REPEAT_ATTACK = 1.5  # a repeated note this much louder at its start is struck again, not one held note heard twice


def merge_held(events, gap=0.06):
    """One held note is sometimes guessed as a row of repeats, or twice at once: join them back up.

    A repeat that starts with an attack of its own (``event[7]``, measured when the notes are found)
    is a real repeated note and stays. Notes found before that was measured are joined as before.
    """
    by_pitch = {}
    for event in sorted(events):
        run = by_pitch.setdefault(event[2], [])
        if run:
            last = run[-1]
            same_moment = abs(event[0] - last[0]) < 0.05
            struck_again = len(event) > 7 and event[7] >= REPEAT_ATTACK
            if same_moment or (event[0] - last[1] <= gap and not struck_again):
                run[-1] = (last[0], max(last[1], event[1]), last[2], max(last[3], event[3]), max(last[4], event[4]),
                           max(last[5], event[5]), last[6]) + tuple(last[7:8])
                continue
        run.append(event)
    return sorted(event for run in by_pitch.values() for event in run)


def tuning_reference(events):
    """The recording's own tuning in cents from A440, and whether that looks reliable."""
    cents = np.array([event[6] for event in events if event[1] - event[0] >= 0.12 and abs(event[6]) < 60])
    if cents.size < 8:
        return 0.0, True
    angles = cents / 100.0 * 2 * np.pi
    center = math.atan2(float(np.sin(angles).mean()), float(np.cos(angles).mean()))
    strength = math.hypot(float(np.sin(angles).mean()), float(np.cos(angles).mean()))
    return center / (2 * np.pi) * 100.0, strength > 0.55


def filter_notes(events, filters_on=False, sensitivity=50, lowest=LOW, highest=HIGH, reduce_octaves=True,
                 min_length=0.0, ignore_speech=False):
    """Raw events are (start, end, midi, confidence, loudness, speech, cents).

    With filters off, only true silence is removed and held notes joined.
    """
    if not events:
        return []
    reference = max(event[4] for event in events) or 1.0
    if not filters_on:
        return merge_held(event for event in events if event[4] >= reference * 0.001)
    if sensitivity >= 100:
        confidence, gate = 0.0, reference * 0.001  # "Hide quiet and doubtful notes" off: only true silence goes
    else:
        confidence = 0.6 - 0.4 * sensitivity / 100
        gate = reference * 10 ** ((-18 - 36 * sensitivity / 100) / 20)
    kept = merge_held(
        event for event in events
        if event[3] >= confidence and event[4] >= gate and lowest <= event[2] <= highest
        and not (ignore_speech and event[5] > 0.5)
    )
    kept = [event for event in kept if event[1] - event[0] >= min_length]
    if not reduce_octaves:
        return kept
    by_pitch = {}
    for event in kept:
        by_pitch.setdefault(event[2], []).append(event)
    result = []
    for event in kept:
        start, end, midi = event[:3]
        doubled = False
        for below in (midi - 12, midi - 24):
            for other in by_pitch.get(below, ()):
                if min(end, other[1]) - max(start, other[0]) > 0.5 * (end - start) and other[4] >= event[4] * 0.7:
                    doubled = True
                    break
            if doubled:
                break
        if not doubled:
            result.append(event)
    return result


def smart_kept(events, checks):
    """With the smart filter on (``checks``: its altered copies): only the notes heard in every copy."""
    if not checks:
        return events
    heard = []
    for notes in checks.values():
        by_pitch = {}
        for start, midi in notes:
            by_pitch.setdefault(int(midi), []).append(float(start))
        for starts in by_pitch.values():
            starts.sort()
        heard.append(by_pitch)

    def confirmed(event):
        for by_pitch in heard:
            starts = by_pitch.get(int(event[2]), ())
            i = bisect.bisect_left(starts, event[0] - 0.07)
            if not (i < len(starts) and starts[i] <= event[0] + 0.07):
                return False
        return True
    return [event for event in events if confirmed(event)]


LATE_DOUBLING = 0.3  # classical: a chord note in another octave heard this soon after the chord belongs to it
HEARD_AGAIN = 0.35   # classical: the same note starting again this soon, while it still sounds, is one note
FILL_GAP = 0.4       # classical: a note let go this soon before the next one on its staff is written up to it


def classical_tidy(notes):
    """Written as a score writes them (Classical, owner 15 Nov): a note the note finder heard twice in a row is one
    note, and a chord note heard a moment late (the C5 over a C4 just struck) starts with its chord. Only where the
    music is written, not what's found. Shostakovich Prelude 1: bars with exactly the printed rhythm 11% -> 21%."""
    kept = []
    for note in sorted(notes):
        if any(other[2] == note[2] and 0 < note[0] - other[0] <= HEARD_AGAIN and other[1] > note[0] - 0.02 for other in kept[-40:]):
            continue
        chord = [other for other in kept[-40:] if 0 <= note[0] - other[0] <= LATE_DOUBLING and other[1] > note[0]]
        if chord and any(other[2] % 12 == note[2] % 12 and other[2] != note[2] for other in chord):
            note = (min(other[0] for other in chord),) + tuple(note[1:])
        kept.append(note)
    kept.sort()
    # Scores write a note's full value up to the next one (owner, 15 Nov: Shostakovich's quarters came out as an
    # eighth and a rest, the pianist playing them a little detached); a longer gap stays a rest.
    starts = {True: [], False: []}
    for note in kept:
        starts[note[2] >= 60].append(note[0])
    filled = []
    for note in kept:
        line = starts[note[2] >= 60]
        i = bisect.bisect_right(line, note[0] + 0.05)
        if i < len(line) and note[1] < line[i] <= note[1] + FILL_GAP:
            note = (note[0], line[i]) + tuple(note[2:])
        filled.append(note)
    return filled


def without_deleted(notes, deleted, part, transpose):
    """Leave out the notes the player deleted from this score (``part`` None) or instrument."""
    gone = [(d[0], d[1]) for d in deleted if (d[2] if len(d) > 2 else None) == part]
    if not gone:
        return notes
    offset = transpose if part is None else 0
    return [n for n in notes if not any(abs(n[0] - start) < 0.03 and n[2] - offset == midi for start, midi in gone)]


# Notes to find one's way by in the "Ignore notes lower/higher than" lists (owner, 25 Nov): the lowest note each
# instrument sounds (concert pitch: what is heard, not what a transposing instrument reads) and middle C.
LANDMARKS = {
    28: "lowest bass string",
    37: "lowest baritone sax note",
    40: "lowest guitar string, lowest trombone note",
    44: "lowest tenor sax note",
    49: "lowest alto sax note",
    52: "lowest trumpet note",
    56: "lowest soprano sax note",
    60: "middle C",
}


class _NoteView(QWidget):
    noteClicked = Signal(float)

    def __init__(self):
        super().__init__()
        self.notes = []
        self.starts = []
        self.longest = 0.0
        self.playhead = 0.0
        self.view_time = 0.0
        self.show_true_pitch = False
        self.mark_threshold = 25
        self.mark_color = False
        self.setMouseTracking(True)
        self.setMinimumSize(200, 110)

    def set_notes(self, notes):
        self.notes = sorted(notes)
        self.starts = [note[0] for note in self.notes]
        self.longest = max((note[1] - note[0] for note in self.notes), default=0.0)
        self.update()

    def set_playhead(self, seconds, playing):
        moved = abs(seconds - self.playhead) > 1e-3
        self.playhead = seconds
        self._playing = playing
        # Follow playback; while paused the wheel can look ahead or back. A drag at the edge is steering the view.
        if (playing or moved) and not getattr(self, "_edge_scrolling", False):
            self.view_time = seconds
        self.update()

    def visible(self, first, last):
        begin = bisect.bisect_left(self.starts, first - self.longest)
        end = bisect.bisect_right(self.starts, last)
        return self.notes[begin:end]

    def _tint(self, note, base):
        """Warm for sharp, cool for flat, when that option is on."""
        if not self.mark_color or len(note) < 6 or abs(note[5]) < self.mark_threshold:  # colour works on its own (owner, 14 Nov)
            return base
        return QColor("#e64553") if note[5] > 0 else QColor("#1e66f5")

    def wheelEvent(self, event):
        if getattr(self, "in_part_area", False) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            # One staff per instrument: the wheel goes up and down between them; Shift+wheel moves in time
            # (owner, 15 Nov).
            area = self.parent()
            while area is not None and not isinstance(area, QScrollArea):
                area = area.parent()
            if area is not None:
                bar = area.verticalScrollBar()
                bar.setValue(bar.value() - round(event.angleDelta().y() / 120.0 * 3 * max(20, bar.singleStep())))
            event.accept()
            return
        delta = event.angleDelta().y() or event.angleDelta().x()  # Shift turns some wheels sideways
        self.view_time = max(0.0, self.view_time + delta / 120.0 * 0.5)
        self.update()
        event.accept()


PART_STEP = 7  # each instrument's own staff stays this size
SEMITONE_LIKENESS = 0.85  # two notes a semitone apart struck together: the weaker goes unless nearly as strong


def _strength(note):
    return note[3] * max(note[4], 1e-9) ** 0.5 if len(note) > 4 else note[3]


def drop_semitone_ghosts(notes, together=0.04):
    """Two notes a semitone apart starting together are nearly always one note heard twice (owner, 28 Nov 2026: A-flat
    and A at the same moment in Kurt Rosenwinkel's Peace; the guitar finder wrote 8 such pairs in 30 s there, each with
    one clearly weaker). The weaker is left out unless it's nearly as strong, as in a real close voicing."""
    notes = sorted(notes, key=lambda n: (n[0], n[2]))
    gone = set()
    for i, a in enumerate(notes):
        for j in range(i + 1, len(notes)):
            b = notes[j]
            if b[0] - a[0] > together:
                break
            if abs(a[2] - b[2]) == 1 and i not in gone and j not in gone:
                weak, strong = (i, j) if _strength(a) < _strength(b) else (j, i)
                if _strength(notes[weak]) < SEMITONE_LIKENESS * _strength(notes[strong]):
                    gone.add(weak)
    return [n for k, n in enumerate(notes) if k not in gone] if gone else notes


class FallingNotesWidget(_NoteView):
    """A horizontal keyboard with notes falling onto it as they sound."""
    KEYBOARD_FRACTION = 0.28
    PIXELS_PER_SECOND = 110

    def __init__(self):
        super().__init__()
        self.min_midi, self.max_midi = 36, 96
        self._layout()

    def _layout(self):
        self.white_keys = [m for m in range(self.min_midi, self.max_midi + 1) if m % 12 not in BLACK_KEYS]

    def set_notes(self, notes):
        pitches = [note[2] for note in notes] or [48, 84]
        low = max(LOW, (min(pitches) - 2) // 12 * 12)
        high = min(HIGH, (max(pitches) + 2) // 12 * 12 + 11)
        if (low, high) != (self.min_midi, self.max_midi):
            self.min_midi, self.max_midi = low, high
            self._layout()
        super().set_notes(notes)

    @property
    def keyboard_height(self):
        return max(36, int(self.height() * self.KEYBOARD_FRACTION))

    def _key_rect(self, midi):
        white_width = self.width() / max(1, len(self.white_keys))
        top = self.height() - self.keyboard_height
        if midi % 12 not in BLACK_KEYS:
            index = bisect.bisect_left(self.white_keys, midi)
            return QRect(int(index * white_width), top, int(white_width) + 1, self.keyboard_height)
        index = bisect.bisect_left(self.white_keys, midi + 1)
        width = white_width * 0.6
        return QRect(int(index * white_width - width / 2), top, max(2, int(width)), int(self.keyboard_height * 0.62))

    def _note_rect(self, note):
        # Every blob is one black key wide, centred on its key.
        start, end, midi = note[:3]
        key = self._key_rect(midi)
        width = max(3, int(self.width() / max(1, len(self.white_keys)) * 0.6) - 1)
        floor = self.height() - self.keyboard_height
        bottom = floor - (start - self.view_time) * self.PIXELS_PER_SECOND
        top = floor - (end - self.view_time) * self.PIXELS_PER_SECOND
        return QRect(key.center().x() - width // 2, int(top), width, max(3, int(bottom - top)))

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#1e1e2e"))
        floor = self.height() - self.keyboard_height
        for midi in range(self.min_midi, self.max_midi + 1):
            if midi % 12 in BLACK_KEYS:
                key = self._key_rect(midi)
                p.fillRect(key.x(), 0, key.width(), floor, QColor("#181825"))
        seconds_visible = floor / self.PIXELS_PER_SECOND
        second = int(self.view_time)
        while second <= self.view_time + seconds_visible + 1:
            y = floor - int((second - self.view_time) * self.PIXELS_PER_SECOND)
            if 0 <= y <= floor:
                p.setPen(QPen(QColor("#45475a"), 1, Qt.PenStyle.DotLine))
                p.drawLine(0, y, self.width(), y)
                p.setPen(QColor("#7f849c"))
                p.drawText(4, y - 3, format_time(second)[:-2])
            second += 1
        now = self.playhead
        sounding = set()
        p.setClipRect(0, 0, self.width(), floor)
        p.setPen(Qt.PenStyle.NoPen)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for note in self.visible(self.view_time, self.view_time + seconds_visible):
            active = note[0] <= now <= note[1]
            if active:
                sounding.add(note[2])
            p.setBrush(QColor("#f9e2af") if active else self._tint(note, QColor("#89dceb")))
            p.drawRoundedRect(self._note_rect(note), 3, 3)
        p.setClipping(False)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        for midi in self.white_keys:
            key = self._key_rect(midi)
            p.setPen(QPen(QColor("#6c7086"), 1))
            p.setBrush(QColor("#f9e2af") if midi in sounding else QColor("#eff1f5"))
            p.drawRect(key)
            if midi % 12 == 0 and key.height() > 40:
                p.setPen(QColor("#1e1e2e"))
                p.drawText(key.adjusted(0, 0, 0, -3), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom, midi_name(midi))
        for midi in range(self.min_midi, self.max_midi + 1):
            if midi % 12 in BLACK_KEYS:
                p.setPen(QPen(QColor("#11111b"), 1))
                p.setBrush(QColor("#f9e2af") if midi in sounding else QColor("#11111b"))
                p.drawRect(self._key_rect(midi))
        p.setPen(QPen(QColor("#f38ba8"), 2))
        p.drawLine(0, floor, self.width(), floor)

    def _note_at(self, point):
        floor = self.height() - self.keyboard_height
        for note in self.visible(self.view_time, self.view_time + floor / self.PIXELS_PER_SECOND):
            if self._note_rect(note).contains(point):
                return note
        return None

    def mouseMoveEvent(self, event):
        note = self._note_at(event.position().toPoint())
        self.setToolTip(f"{midi_name(note[2])}  {format_time(note[0])}" if note else "")

    def mousePressEvent(self, event):
        note = self._note_at(event.position().toPoint())
        if note and event.button() == Qt.MouseButton.LeftButton:
            self.noteClicked.emit(note[0])


class StaffWidget(_NoteView):
    _chordsFound = Signal(object, object)  # from the chord-symbol thread to the screen
    """Treble and bass staves that scroll while playing; notes stay on screen.

    Dragging makes and edits loops, just as on the waveform.
    """
    OVERVIEW_NOTES = 250  # more notes than this in view are drawn as simple marks
    PLAYHEAD_FRACTION = 0.5  # the current moment is in the middle, with what is coming and what has passed either side
    STEP = 6  # pixels per diatonic step
    MARGIN = 96  # room for the clefs and key signature
    SECTION_BAND = 12  # the strip along the top that shows the song's sections
    # Select full measures (owner, 17 Dec 2026; the box under Snap to beat, shared by every score): a drag takes a whole
    # number of measures counted from the beat it started on. Set on the class by the window.
    full_measures = False
    EDGE_STEP_TICKS = 9  # with the view held still during a drag, the edge scrolls one measure every 9 x 40 ms
    loopDragged = Signal(float, float)
    contextRequested = Signal(float, object)  # right-click: (time, where on screen)
    partContextRequested = Signal(str, float, object)  # the same on one split instrument's staff: (part, time, where)
    loopAdjusted = Signal(float, float)
    loopPreview = Signal(str, float, float)  # while dragging, as on the waveform
    listenDeeperRequested = Signal()
    loopCleared = Signal()
    seekRequested = Signal(float)
    zoomRequested = Signal(float)  # the wheel over the score: zoom by this factor
    beatClicked = Signal(float, float)  # a plain click on the score: the start and end of the beat clicked (S marks it)
    beatPicked = Signal(float, float)  # the same click, sent first, while the old selection is still shown (2.10.74)
    viewMoved = Signal()
    notesSelected = Signal()  # the red notes changed
    tabStringChosen = Signal(float, int, int)  # a tab number dragged to another string: (note start, midi, string)
    beatLineMoved = Signal(int, float)  # Show beats: a beat line dragged to a new time (beat index, seconds)
    beatLineMenu = Signal(int, object)  # Show beats: right-click on a beat line (beat index, where on screen)

    def wheelEvent(self, event):
        """The wheel zooms the score in and out (owner, 19 Nov); Shift+wheel moves through it in time. On the
        instruments' staves the wheel still goes up and down between them, and Ctrl+wheel zooms."""
        mods = event.modifiers()
        delta = event.angleDelta().y()
        part_area = getattr(self, "in_part_area", False)
        zoom = delta and not mods & Qt.KeyboardModifier.ShiftModifier and (not part_area or mods & Qt.KeyboardModifier.ControlModifier)
        if zoom:
            self.zoomRequested.emit(1.15 ** (delta / 120.0))
            event.accept()
            return
        super().wheelEvent(event)
        self.viewMoved.emit()

    def __init__(self):
        super().__init__()
        self.beats = []
        self.bars = set()
        self.bpm = None
        self.quantize = False
        self.quantize_spans = []  # (start, end, mode): 0 = exactly as played, else notes per beat, for that stretch only
        self.key_changes = []  # [(time, key)]: a new key signature from that bar on
        self.show_bar_lines = True  # off: beats only, for music without a steady bar
        self.selected_notes = set()  # (start, midi) of notes clicked while paused: red, ready to delete
        # Tab: strings the player chose by dragging a number up or down (owner, 20 Nov): {(start, midi): string}.
        self.tab_strings = {}
        self._tab_spots = []  # (x, y, width, note, string) of every tab number drawn
        self._tab_drag = None  # while dragging one: (note, string it was on, string it would go to, press y)
        self._head_spots = []  # (x, y, width, note) of every note head drawn, to find the one clicked
        self.show_beat_lines = False  # Show beats: a line on every beat, to drag and to set beat 1 on
        self.locked_beats = set()  # Show beats: beat 1s counted from one the player set (solid, twice as thick)
        self._beat_line_drag = None  # (beat index, x) while a beat line is dragged
        self.meter_changes = []  # [(time, "3/4")]: a new time signature from that bar on, shown above the staff
        self._odd_memo = None
        self._beat_unit = 0.5
        # Semitones between how notes sound and how they're written (12 for guitar and bass guitar).
        self.written_octave = 0
        # Written for a transposing instrument (owner, 17 Nov): (semitones written above sounding, sharps added to the key).
        self.concert_shift = (0, 0)
        self.subdivision = 4
        self.even = True
        self.swing = True
        self.pixels_per_second = 180
        self.key = 0
        self.no_tails = False
        self.extended = False
        self.mark_arrows = False
        self.mark_cents = False
        self.loop = (None, None)
        self.loop_hidden = False  # another instrument's selection: not drawn here (it still sets the view)
        self.fermatas = []  # beat times of chords held longer than written: a fermata over each (owner, 15 Nov)
        self.browsing = False  # the score's scroll bar was dragged while paused: show that place, even over a loop
        # (start, end, frame): a beat clicked to repeat it stays where it was on screen (owner, 28 Nov: "Make it select
        # that beat but leave it where it is on the screen"); used while that beat is the selection.
        self.pin = None
        self.tap_marks = []
        # Chord symbols above the staff, guessed from the notes once there is a beat.
        self.show_chords = True
        self._chord_memo = (None, [])
        self._chord_time = 0.0
        self._chord_pending = False
        self._chord_job = None
        self._signs_view = None
        self._chordsFound.connect(self._chords_found)
        self.fixed_chords = None  # set for printing: the chords worked out from the whole track
        # iReal Pro chart chords lined up with the bars (owner, 20 Nov): [(seconds, label)], and which to show:
        # "found" (worked out from the notes), "ireal" (the chart's, in blue) or "both" (the chart's above, in blue).
        self.ireal_chords = []
        self.sound_shift = 0  # the pitch change in semitones: the notes carry it, chord symbols are moved by it
        self.chord_source = "found"
        # For the full score: one staff instead of two, a set size, spacing shared with the other parts.
        self.clef = None  # "treble" or "bass" for a single staff
        self.percussion = False  # a drum staff: percussion clef, never a treble clef
        self.x_heads = set()  # on a drum staff, the places (as MIDI notes) written with a cross: cymbals and hi-hat
        self.fixed_step = None
        self.spacing_peers = []
        self.time_signature = None
        self.time_lower = 4
        self.use_ottava = True
        self._triplets_memo = None
        self._openings_memo = None
        self._written_memo = None
        self._drag_x = 0.0
        self._edge_scrolling = False
        self._drag_timer = QTimer(self)
        self._drag_timer.setInterval(40)
        self._drag_timer.timeout.connect(self._drag_tick)
        self.section_source = None  # the waveform, whose section markers show along the top here too
        self.tab_mode = None  # None, "both" (staff above tab) or "only"
        self.tab_tuning = OPEN_STRINGS  # the open strings, string 1 (highest) first: guitar tunings, 7-string, bass
        self._tab_memo = None
        self.compound = False  # 6/8, 9/8, 12/8: each beat is a dotted quarter of three eighth notes
        self.show_time = False
        # For printing: the loop always fills the width exactly.
        self.fit_exactly = False
        self._frame_memo = None
        self._fit_memo = None
        self._reach_memo = None
        self._events_memo = None
        self._own_memo = None
        self._glide_memo = None
        self._chord_fit_memo = None
        self._spacing_cache = {}
        # When zoomed far out, the staff and the room around each note shrink too.
        self.proportional = False  # on screen, notes sit strictly by time; printed pages make room as in print
        self.size_factor = 1.0
        self.room_factor = 1.0
        self._drag = None
        self._background = None
        self._laid_out = None
        self.setMinimumSize(240, 200)
        self._layout()

    def set_tap_marks(self, marks):
        self.tap_marks = sorted(marks)
        self.update()

    def set_grid(self, beats, bars, bpm):
        self.beats = list(beats or [])
        self.bars = bars
        self.bpm = bpm
        gaps = np.diff(self.beats) if len(self.beats) > 1 else []
        self._beat_unit = float(np.median(gaps)) if len(gaps) else 0.5
        self.update()

    # Positions follow the music, not the clock: with a beat, every beat is the
    # same width even when the band speeds up or slows down, so bars come out
    # even. The playhead follows the same mapping, so it stays on the notes.
    def _c(self, seconds):
        beats = self.beats
        if len(beats) < 2:
            return seconds
        index = max(0, min(bisect.bisect_right(beats, seconds) - 1, len(beats) - 2))
        return (index + (seconds - beats[index]) / (beats[index + 1] - beats[index])) * self._beat_unit

    def _c_inverse(self, value):
        beats = self.beats
        if len(beats) < 2:
            return value
        position = value / self._beat_unit
        index = max(0, min(int(math.floor(position)), len(beats) - 2))
        return beats[index] + (position - index) * (beats[index + 1] - beats[index])

    def set_key(self, key):
        if key != self.key:
            self.key = key
            self._laid_out = None
            self.update()

    loop_zoom = 1.0  # + and - while a selection is fitted on the staff

    def loop_fitted(self):
        """True while a selection is drawn fitted to the staff (the + and - then zoom it, `loop_zoom`)."""
        start, end = self.loop
        if start is None or end is None or self.browsing or self.fit_exactly:
            return False
        frame = self._frame()
        return frame[2] != self.pixels_per_second or frame[0] == start

    def set_loop(self, start, end):
        if (start, end) != self.loop:
            self.loop = (start, end)
            self.loop_zoom = 1.0  # a new selection starts fitted again
            self.update()

    def resizeEvent(self, event):
        self._laid_out = None
        super().resizeEvent(event)

    def _grid_step(self, seconds):
        """The grid point and spacing around a time, or None without beats."""
        if len(self.beats) < 2:
            return None
        index = max(0, min(bisect.bisect_right(self.beats, seconds) - 1, len(self.beats) - 2))
        return self.beats[index], (self.beats[index + 1] - self.beats[index])

    @property
    def written_shift(self):
        """Semitones from how a note sounds to where it's written: the octave (guitar) and a transposing instrument's key."""
        return self.written_octave + self.concert_shift[0]

    @property
    def shown_key(self):
        """The key signature as written: a transposing instrument's adds its sharps."""
        return self.written_key(self.key)

    def written_key(self, key):
        return (key + self.concert_shift[1] + 6) % 12 - 6 if self.concert_shift[1] else key

    def _key_at(self, seconds):
        """The key signature in force at this moment, as written."""
        key = self.key
        for when, changed in self.key_changes:
            if when - 1e-3 <= seconds:
                key = changed
        return self.written_key(key)

    def _rule(self, seconds):
        """(quantized, notes per beat) here: a stretch set from the right-click menu wins over the score's setting."""
        for start, end, mode in self.quantize_spans:
            if start - 1e-6 <= seconds < end:
                return mode != 0, mode or self.subdivision
        return self.quantize, self.subdivision

    def _snap(self, seconds):
        # With a beat, notes are always written on the rhythm grid, as in print.
        quantized, subdivision = self._rule(seconds)
        grid = self._grid_step(seconds) if quantized else None  # not quantized: exactly when it was played
        if grid is None:
            return seconds
        start, beat = grid
        if subdivision != self.subdivision:
            return start + snap_beat((seconds - start) / beat, subdivision, self.even, self.swing, compound=self.compound) * beat
        if self.subdivision == 2 and not self.compound:
            index = bisect.bisect_right(self.beats, seconds) - 1
            index = max(0, min(index, len(self.beats) - 2))
            return self.beats[index] + (snap_in_beat(index + (seconds - start) / beat, self._triplet_set(), self.swing) - index) * beat
        return start + snap_beat((seconds - start) / beat, self.subdivision, self.even, self.swing, compound=self.compound) * beat

    def _triplet_set(self):
        """With 8ths chosen, the beats written as triplets, worked out once for the whole score."""
        state = (id(self.notes), len(self.notes), id(self.beats), len(self.beats), self.swing)
        if self._triplets_memo is None or self._triplets_memo[0] != state:
            beats = np.array(self.beats, dtype=np.float64)
            starts = np.array([note[0] for note in self.notes], dtype=np.float64)
            found = np.clip(np.searchsorted(beats, starts, side="right") - 1, 0, len(beats) - 2)
            positions = found + (starts - beats[found]) / (beats[found + 1] - beats[found])
            self._triplets_memo = (state, triplet_beats(positions.tolist(), self.swing))
        return self._triplets_memo[1]

    def _snapped_length(self, note):
        """A note's length after quantizing: at least the smallest note chosen."""
        quantized, subdivision = self._rule(note[0])
        if not quantized:
            return note[1] - note[0]
        start, end = self._snap(note[0]), self._snap(note[1])
        grid = self._grid_step(note[0])
        parts = COMPOUND_PARTS.get(subdivision, 3) if self.compound else max(subdivision, 3 if subdivision >= 4 else 1)
        shortest = grid[1] / parts if grid else 0.0
        return max(end - start, shortest)

    def _value(self, note, written_start=None, triplet=False, until=None):
        """(hollow, stem, flags): shapes come only from a clear rhythm on the grid.

        ``until`` is when the next note on the staff starts: as in print, a
        note held into the next one is written only up to it.
        """
        length = self._snapped_length(note)
        if until is not None and written_start is not None and until > written_start:
            length = min(length, until - written_start)
        grid = self._grid_step(note[0]) if self.bpm else None
        if grid is None:
            return False, False, 0
        start, beat = grid
        beats = length / beat
        on_grid = len(self.beats) > 1 or self.quantize
        if self.compound:
            eighths = self._nearest_eighths(beats)
            if eighths is None or not on_grid or self.no_tails:
                return beats >= 4 / 3, False, 0
            if eighths >= 12:
                return True, False, 0
            if eighths >= 4:
                return True, True, 0
            if eighths >= 2:
                return False, True, 0
            return False, True, 1 if eighths >= 1 else 2
        hollow = beats >= 1.5
        if triplet or (written_start is not None and self._is_triplet(written_start)):
            # Triplets look like the next longer value: three triplet eighths fill a beat.
            beats *= 1.5
        standard = min((4.0, 2.0, 1.0, 0.5, 0.25), key=lambda v: abs(math.log(max(beats, 1e-3) / v)))
        clear = abs(math.log(max(beats, 1e-3) / standard)) < 0.45
        if not (on_grid and clear) or self.no_tails:
            return hollow, False, 0
        if standard >= 4.0:
            return True, False, 0
        if standard >= 2.0:
            return True, True, 0
        if standard >= 1.0:
            return False, True, 0
        return False, True, 1 if standard >= 0.5 else 2

    @staticmethod
    def _nearest_eighths(beats):
        """In 6/8 and friends: the written length in eighth notes (0.5 is a 16th), or None if it isn't clear."""
        eighths = max(beats * 3, 1e-3)
        nearest = min((0.5, 1, 2, 3, 4, 6, 12), key=lambda value: abs(math.log(eighths / value)))
        return nearest if abs(math.log(eighths / nearest)) < 0.2 else None

    def _dotted(self, note, written_start, until=None):
        """Whether a note in 6/8 and friends is written with a dot."""
        grid = self._grid_step(note[0]) if self.bpm and self.compound else None
        if grid is None or self.extended:
            return False
        length = self._snapped_length(note)
        if until is not None and until > written_start:
            length = min(length, until - written_start)
        return self._nearest_eighths(length / grid[1]) in (3, 6, 12)

    def _frame(self):
        """(time, x position for that time, pixels per second) for drawing.

        A loop that fits, even squeezed to half the usual spacing, stays still
        with the playhead moving across it; otherwise the staff scrolls.
        """
        held = getattr(self, "_drag_frame", None)
        if held is not None and self._drag and self._drag[0] in ("new", "start", "end", "move"):
            # The view holds still while a selection is made or changed: before, taking hold of an edge swapped the
            # fitted view for the scrolling one, so everything moved under the pointer and the selection ran away
            # (owner, 17 Dec 2026: "the whole thing goes crazy and selects a lot of measures").
            return held
        start, end = self.loop
        pin = self.pin
        if (pin is not None and not self.browsing and start is not None and end is not None
                and abs(start - pin[0]) < 1e-6 and abs(end - pin[1]) < 1e-6):
            return pin[2]
        if self.browsing:
            start = end = None  # looking around with the scroll bar (owner, 15 Nov: it didn't move the score over a loop)
        state = (start, end, self.view_time, self.width(), self.MARGIN, self.pixels_per_second, self.fit_exactly, self.loop_zoom,
                 bool(self._drag and self._drag[0] in ("new", "start", "end")), self._spacing_state())
        if self._frame_memo and self._frame_memo[0] == state:
            return self._frame_memo[1]
        frame = (self.view_time, self.width() * self.PLAYHEAD_FRACTION, self.pixels_per_second)
        if start is not None and end is not None and not (self._drag and self._drag[0] in ("new", "start", "end")):
            # The widest spacing at which the loop, with the room bar lines and
            # accidentals need, still fits. It doesn't change as the music plays, so it's found once.
            fit_state = (start, end, self.width(), self.MARGIN, self._spacing_state())
            if self._fit_memo is None or self._fit_memo[0] != fit_state:
                room = self.width() - self.MARGIN - 40
                length = max(self._c(end) - self._c(start), 1e-3)
                # Printed lines are chosen to fit, so they may squeeze further than the screen ever does.
                low, high = (0.05 if self.fit_exactly else 0.5), room / length
                for _ in range(14):
                    middle = (low + high) / 2
                    if middle * length + self._offset(end, middle) - self._offset(start, middle) <= room:
                        low = middle
                    else:
                        high = middle
                self._fit_memo = (fit_state, low)
            fit = self._fit_memo[1]
            if self.fit_exactly:
                frame = (start, self.MARGIN + 20, fit)
            elif fit >= self.pixels_per_second * 0.5:
                # The loop in the middle, with some of the music either side of it in view. The score's + and - zoom
                # from what is shown (`loop_zoom`): before, the first presses changed a spacing hidden behind the fit, so
                # nothing seemed to happen (owner, 25 Nov). Zoomed in past the fit, the loop scrolls.
                scale = min(fit * 0.75, self.pixels_per_second * 3) * self.loop_zoom
                if scale <= fit:
                    wide = scale * (self._c(end) - self._c(start)) + self._offset(end, scale) - self._offset(start, scale)
                    frame = (start, self.MARGIN + max(20.0, (self.width() - self.MARGIN - wide) / 2), scale)
                else:
                    frame = (self.view_time, self.width() * self.PLAYHEAD_FRACTION, scale)
        self._frame_memo = (state, frame)
        return frame

    # ----- spacing, as in printed music --------------------------------------
    # Notes keep their place in time, but each bar line and accidental is given
    # the room it needs: whenever two things would touch, everything later moves
    # along. The same shift applies to the playhead, so it still lines up.
    ACCIDENTAL_MEMORY = 5.0  # without bar lines, an accidental holds this many seconds, as a bar would

    def _spelled(self, chord):
        """Each note of a chord as (staff step, accidental to draw), as standard notation writes it: an accidental
        holds to the end of its bar, so the same note later in the bar has none, and the plain note after it gets a natural."""
        signs = self._bar_signs(self._signs_view if self.proportional else None)
        result = []
        for note in chord["notes"]:
            step, sign = self._spell(note[2] + self.written_shift, chord["start"], note[2])
            result.append((step, signs.get((round(chord["start"], 4), note[2]), sign)))
        return result

    def _bar_signs(self, view=None):
        """{(written start, midi): accidental}, bar by bar: for the whole score when printing, and on screen only
        around what's showing (``view``: first and last second drawn). Working it out for the whole score each time
        new notes arrived held the screen up for a few tenths of a second (owner, 14 Nov: video stuttering)."""
        # A cheap key (no copy of every bar): set_grid always hands over a new set of bars.
        state = (self._spacing_state(), self.show_bar_lines, id(self.bars), len(self.bars))
        bar_starts = None
        if view is None:
            memo = getattr(self, "_signs_memo", None)
            if memo is not None and memo[0] == state:
                return memo[1]
            chords = self._chords(-1e9, 1e9, everything=True)
        else:
            first, last = view
            memo = getattr(self, "_signs_window", None)
            if memo is not None and memo[0] == state and memo[1] <= first and last <= memo[2]:
                return memo[3]
            low, high = first - 10.0, last + 30.0
            bar_starts = self._bar_starts()
            # Start at the bar line before, so accidentals held from earlier in the bar are known.
            index = bisect.bisect_right(bar_starts, low) - 1
            scan = (bar_starts[index] - 0.5 if index >= 0 else -1e9) if bar_starts else low - self.ACCIDENTAL_MEMORY - 1.0
            chords = self._chords(scan, high)
        signs = self._signs_for(chords, self._bar_starts() if bar_starts is None else bar_starts)
        if view is None:
            self._signs_memo = (state, signs)
        else:
            self._signs_window = (state, low, high, signs)
        return signs

    def odd_meters(self):
        """[(time, "5/4")] where a bar is longer or shorter than the one before, and where it goes back. A user (24 Nov
        2026): bars "with an extra beat" where "the time signature change isn't really indicated". The first bar may be
        a pickup, and a stretch without bar lines (far longer than a bar) isn't a time signature."""
        state = (id(self.bars), len(self.bars), len(self.beats), self.compound, self.show_bar_lines)
        if self._odd_memo is not None and self._odd_memo[0] == state:
            return self._odd_memo[1]
        starts = sorted(i for i in self.bars if 0 <= i < len(self.beats)) if self.beats and self.show_bar_lines else []
        lengths = [b - a for a, b in zip(starts, starts[1:])]
        usual = int(np.median(lengths)) if lengths else 4
        found, before = [], None
        for k, length in enumerate(lengths):
            if length > 2 * usual or length < 1:
                before = None
                continue
            if k > 0 and before is not None and length != before:
                when = self.beats[starts[k]]
                if not any(abs(t - when) < 0.05 for t, _text in self.meter_changes):
                    found.append((when, f"{length * 3}/8" if self.compound else f"{length}/4"))
            before = length
        self._odd_memo = (state, found)
        return found

    def _bar_starts(self):
        return sorted(self.beats[i] for i in self.bars if 0 <= i < len(self.beats)) if self.beats and self.show_bar_lines else []

    def _signs_for(self, chords, bar_starts):
        memory = {True: {}, False: {}}  # per staff: step -> (alteration shown, bar, when)
        signs = {}
        for chord in sorted(chords, key=lambda c: c["start"]):
            start = chord["start"]
            bar = bisect.bisect_right(bar_starts, start + 1e-3) if bar_starts else None
            key = self._key_at(start)
            alter_of = key_alterations(key)
            staff = memory[chord["treble"]]
            for note in chord["notes"]:
                midi = note[2] + self.written_shift
                step, sign = self._spell(midi, start, note[2])
                letter, octave = step % 7, step // 7
                alteration = midi - (12 * (octave + 1) + NATURAL_SEMITONES[letter])
                held = staff.get(step)
                if held is not None and (held[1] != bar if bar is not None else start - held[2] > self.ACCIDENTAL_MEMORY):
                    held = None  # a new bar (or long enough without bar lines): back to the key signature
                in_force = held[0] if held is not None else alter_of[letter]
                if alteration == in_force:
                    shown = None
                else:
                    shown = {1: SHARP, -1: FLAT, 0: NATURAL}.get(alteration, sign)
                signs[(round(start, 4), note[2])] = shown
                if alteration != alter_of[letter] or held is not None:
                    staff[step] = (alteration, bar, start)
        return signs

    def _spacing_state(self):
        frozen = self.__dict__.get("_frozen_state")
        if frozen is not None:
            return frozen  # inside one drawing pass nothing changes: built once, not dozens of times a frame
        return (self.tab_mode, self.use_ottava, self.proportional, self.compound, self.clef, self.room_factor, self.STEP, self.key, self.written_octave, self.concert_shift, self.quantize, self.subdivision, self.even, self.swing, id(self.notes), len(self.notes),
                id(self.beats), len(self.beats), len(self.bars), self.extended, tuple(self.quantize_spans), tuple(self.key_changes))

    def _spacing_events(self):
        """Every chord and bar line with the room it needs, measured once for the whole score.

        (places, room before, room after, length). Measuring is slow on a long track;
        working out the positions for a given spacing from this is instant. In a full
        score each part makes room for the others', so the beats line up down the page.
        """
        state = self._spacing_state()
        if self._events_memo is not None and self._events_memo[0] == state:
            return self._events_memo[1]
        events = dict(self._own_events())
        for peer in self.spacing_peers:
            for place, room in peer._own_events().items():
                old = events.get(place, (0.0, 0.0, 0.0))
                events[place] = (max(old[0], room[0]), max(old[1], room[1]), max(old[2], room[2]))
        moments = sorted(events)
        table = np.array([events[moment] for moment in moments], dtype=np.float64).reshape(-1, 3)
        measured = (np.array(moments, dtype=np.float64), table[:, 0], table[:, 1], table[:, 2], moments)
        self._events_memo = (state, measured)
        return measured

    def _own_events(self):
        """This staff's chords and bar lines: {place: (room before, room after, length)}."""
        state = self._spacing_state()
        if self._own_memo is not None and self._own_memo[0] == state:
            return self._own_memo[1]
        self._layout()
        space = 2 * self.STEP
        head = self._head
        sign_width = self._metrics.horizontalAdvance(ACCIDENTALS[SHARP]) + 0.15 * space
        events = {}
        written = self._written() if not self.proportional and not self.percussion else {"chords": {}}
        dotted = {key[0]: pieces[0][2] for key, pieces in written["chords"].items()}
        for chord in self._chords(-1e9, 1e9, everything=True):
            positions = sorted(self._spelled(chord), key=lambda item: item[0])
            seconds = any(b[0] - a[0] <= 1 for a, b in zip(positions, positions[1:]))
            signs = [p for p, sign in positions if sign]
            columns, used = 0, []
            for position in signs:
                column = 0
                while any(abs(position - other) < 5.5 and other_column == column for other, other_column in used):
                    column += 1
                used.append((position, column))
                columns = max(columns, column + 1)
            left = head / 2 + (head if seconds else 0) + (0.25 * space + columns * sign_width if columns else 0)
            right = head / 2 + (head if seconds else 0) + (0.7 * space if not self.extended else 0) + (0.7 * space if self.compound or dotted.get(round(chord['start'], 4)) else 0)
            place = self._c(chord["start"])
            length = self._c(max(n[1] for n in chord["notes"])) - place if self.extended else 0.0
            old = events.get(place, (0.0, 0.0, 0.0))
            events[place] = (max(old[0], left), max(old[1], right), max(old[2], length))
        if not self.proportional and not self.percussion and not self.no_tails:
            # Printed: rests and the tied heads of held notes need their room too, so nothing runs into them.
            written = self._written()
            for seconds, _treble, name, dots, _tuplet, bar_span in written["rests"]:
                if bar_span is not None:
                    continue  # a bar's rest sits in the middle of the bar, wherever that is
                width = self._metrics.horizontalAdvance(REST_GLYPHS.get(name, REST_QUARTER))
                place = self._c(seconds)
                old = events.get(place, (0.0, 0.0, 0.0))
                events[place] = (max(old[0], width / 2 + 0.2 * space), max(old[1], width / 2 + (0.8 * space if dots else 0.2 * space)), old[2])
            for pieces in written["chords"].values():
                for seconds, _name, dots, _tuplet, _tied, _beat in pieces[1:]:
                    place = self._c(seconds)
                    old = events.get(place, (0.0, 0.0, 0.0))
                    events[place] = (max(old[0], head / 2 + 0.6 * space), max(old[1], head / 2 + (0.9 * space if dots else 0.3 * space)), old[2])
        if self.beats:
            for index in self.bars:
                if 0 <= index < len(self.beats):
                    # A bar line sits a little before its downbeat, with clear space on both sides.
                    events[self._c(self.beats[index]) - 1e-4] = (1.0 * space, 1.2 * space, 0.0)
        self._own_memo = (state, events)
        return events

    def _spacing(self, scale):
        """(times, positions) of every chord and bar line, with the extra room they need."""
        key = (round(scale, 4), self._spacing_state())
        cached = self._spacing_cache.get(key)
        if cached is not None:
            return cached
        places, lefts, rights, lengths, moments = self._spacing_events()
        if len(moments) == 0:
            return ([], [])
        padding = 0.4 * 2 * self.STEP
        after = np.maximum(rights, lengths * scale) if self.extended else rights
        shortfall = np.maximum((after[:-1] + lefts[1:] + padding) * self.room_factor - np.diff(places) * scale, 0.0)
        extra = np.concatenate(([0.0], np.cumsum(shortfall)))
        if self.proportional:
            extra = np.zeros(len(places))
        result = (moments, (places * scale + extra).tolist())
        if len(self._spacing_cache) > 6:
            self._spacing_cache.clear()
        self._spacing_cache[key] = result
        return result

    def _offset(self, seconds, scale):
        """The extra room before a time, in pixels."""
        if self.proportional:
            return 0.0  # on screen everything sits strictly by time: nothing to measure (measuring held up the sound)
        places, keys = self._spacing(scale)
        place = self._c(seconds)
        index = bisect.bisect_right(places, place) - 1
        return keys[index] - places[index] * scale if index >= 0 else 0.0

    def _glide(self, seconds, scale):
        """The extra room as the score scrolls: spread evenly from one bar line to the next.

        So the page moves at a steady speed through each bar, and every bar
        passes in exactly the time it takes in the music, with no jumps.
        """
        if self.proportional:
            return 0.0
        key = (round(scale, 4), self._spacing_state())
        if self._glide_memo is None or self._glide_memo[0] != key:
            places, keys = self._spacing(scale)
            marks = [self._c(self.beats[i]) for i in sorted(self.bars) if 0 <= i < len(self.beats)]
            if len(places) and marks:
                at = np.clip(np.searchsorted(np.array(places), marks, side="right") - 1, 0, len(places) - 1)
                offsets = np.array(keys)[at] - np.array(places)[at] * scale
            else:
                marks, offsets = [], np.zeros(0)
            self._glide_memo = (key, np.array(marks, dtype=np.float64), offsets)
        marks, offsets = self._glide_memo[1:]
        if not len(marks):
            return self._offset(seconds, scale)
        return float(np.interp(self._c(seconds), marks, offsets))

    def _origin_room(self, time, scale):
        """The room before the point the view is anchored to: gliding while it scrolls, exact when it stays still."""
        return self._glide(time, scale) if time == self.view_time else self._offset(time, scale)

    def _x_of(self, seconds):
        time, x, scale = self._frame()
        return x + (self._c(seconds) - self._c(time)) * scale + self._offset(seconds, scale) - self._origin_room(time, scale)

    def _playhead_x(self):
        """Where the playhead goes, moving evenly as the music does."""
        time, x, scale = self._frame()
        return x + (self._c(self.playhead) - self._c(time)) * scale + self._glide(self.playhead, scale) - self._origin_room(time, scale)

    def _time_of(self, x):
        time, origin, scale = self._frame()
        target = x - origin + self._c(time) * scale + self._origin_room(time, scale)
        if self.proportional:
            return max(0.0, self._c_inverse(target / scale))
        places, keys = self._spacing(scale)
        index = bisect.bisect_right(keys, target) - 1
        if index < 0:
            place = target / scale
            place = min(place, places[0]) if places else place
        else:
            place = places[index] + (target - keys[index]) / scale
            if index + 1 < len(places):
                place = min(place, places[index + 1])
        return max(0.0, self._c_inverse(place))

    def _in_loop(self, note):
        start, end = self.loop
        if start is None or end is None or not self.fit_exactly:
            return True  # on screen the music either side of a loop stays (owner, 14 Nov); printed lines keep to their bars
        # Written on the grid, a note belongs where it's written: one played a hair early for the next bar stays in that bar.
        at = self._snap(note[0]) if len(self.beats) > 1 else note[0]
        return start - 0.02 <= at < end - 1e-3

    def _chords(self, first, last, everything=False, within=False):
        """Notes struck together, per staff, drawn on one stem. ``within``: those from ``first`` to ``last`` (seconds),
        loop or not."""
        groups = []
        current = {True: None, False: None}
        notes = self.visible(first, last) if within else self.notes if everything else self.visible(first, last)
        floor = self._tab_floor()
        for note in notes:
            if not everything and not self._in_loop(note):
                continue  # while looping, only the loop's notes show
            if note[2] < floor:
                continue  # with tab on, nothing lower than the instrument's lowest string
            start = self._snap(note[0])
            treble = self.clef == "treble" if self.clef else note[2] + self.written_shift >= 60
            group = current[treble]
            if group is None or abs(start - group["start"]) > (0.03 if self.quantize else 0.06):
                group = {"start": start, "treble": treble, "notes": []}
                groups.append(group)
                current[treble] = group
            if not any(other[2] == note[2] for other in group["notes"]):
                group["notes"].append(note)
        for group in groups:
            if len(group["notes"]) > 1 and not self.percussion:  # drum sounds a semitone apart are two drums
                group["notes"] = drop_semitone_ghosts(group["notes"], together=1.0)
        if self.single_spans:
            groups = self._one_at_a_time(groups)
        return groups

    single_spans = None  # [(start, end)] where this staff is one note at a time (Single note), or None

    def _tab_floor(self):
        """With tab on, the lowest note the guitar (or bass) has; nothing below it is written (owner, 28 Nov 2026)."""
        return min(self.tab_tuning) if self.tab_mode and not self.percussion else -1

    def written_notes(self, notes=None, spans=None):
        """The notes as this staff writes them, for exports and the full score: with Single note, one per written
        spot (two quick notes quantized onto the same spot keep the likelier). ``spans`` for another instrument's."""
        floor = self._tab_floor()
        notes = [n for n in (self.notes if notes is None else notes) if n[2] >= floor]
        if not self.percussion:
            notes = drop_semitone_ghosts(notes)
        spans = self.single_spans if spans is None else spans
        if not spans:
            return notes
        kept = {}
        rest = []
        for note in notes:
            if any(a - 1e-6 <= note[0] < b for a, b in spans):
                spot = round(self._snap(note[0]), 3)
                score = note[3] * max(note[4], 1e-9) ** 0.5 * min(1.0, max(0.0, note[1] - note[0]) / 0.1) ** 0.5
                if spot not in kept or score > kept[spot][0]:
                    kept[spot] = (score, note)
            else:
                rest.append(note)
        return sorted(rest + [note for _score, note in kept.values()])

    def _one_at_a_time(self, groups):
        """Single note: notes that land on the same spot once written (quantized, say) keep only the likeliest,
        on either staff (owner, 15 Nov: two notes were stacked after quantizing)."""
        def covered(group):
            return any(a - 1e-6 <= group["notes"][0][0] < b for a, b in self.single_spans)

        def likely(note):
            length = max(0.0, note[1] - note[0])
            return note[3] * max(note[4], 1e-9) ** 0.5 * min(1.0, length / 0.1) ** 0.5

        kept, last = [], None
        for group in sorted(groups, key=lambda g: g["start"]):
            if not covered(group):
                kept.append(group)
                continue
            best = max(group["notes"], key=likely)
            if last is not None and abs(group["start"] - last["start"]) <= (0.03 if self.quantize else 0.06):
                if likely(best) > likely(last["notes"][0]):  # the other staff's note at the same moment
                    kept[kept.index(last)] = last = {**group, "notes": [best]}
                continue
            last = {**group, "notes": [best]}
            kept.append(last)
        return kept

    def _layout(self):
        """Staff size and positions for this height, keeping the clefs and key clear of the notes.

        The two staves, with room for a few ledger lines above and below, fill
        the height: notes further out are written an octave nearer (8va, 8vb).
        """
        size = (self.width(), self.height(), self.key, self.written_octave, self.concert_shift, self.clef, self.tab_mode, self.tab_tuning, self.fixed_step, self.time_signature, self.time_lower, self.size_factor,
                self.use_ottava, self._fit_reach() if self.clef and not self.use_ottava and not self.fixed_step else 0)
        if self._laid_out == size:
            return
        self._laid_out = size
        # From three ledger lines below the bass staff to four above the treble, with the
        # usual gap between the staves: 46 steps, plus room.
        self.STEP = self.fixed_step or max(3, int(min(9, int(self.height() / 50)) * self.size_factor))
        if not self.fixed_step and self.clef and not self.use_ottava:
            # Without 8va and 8vb (off by default since 25 Nov) the furthest notes stay where they sound, on ledger
            # lines: a single staff shrinks to keep them in view.
            reach = self._fit_reach()
            if reach:
                self.STEP = max(3, min(self.STEP, int((self.height() / 2 - 2) / reach)))
        space = 2 * self.STEP
        self._font = music_font(space)
        self._metrics = QFontMetricsF(self._font)
        self._head = self._metrics.horizontalAdvance(HEAD_BLACK)
        middle = self.height() / 2
        self._treble_bottom = round(middle - 4 * self.STEP)
        self._bass_bottom = self._treble_bottom + 18 * self.STEP
        if self.clef:  # one staff, in the middle
            self._treble_bottom = self._bass_bottom = round(middle + 4 * self.STEP)
        if self.tab_mode:  # the staff above, the tab below
            self._treble_bottom = self._bass_bottom = round(self.height() * 0.42)
            self._tab_top = (self._treble_bottom + self._tab_gap() * self.STEP if self.tab_mode == "both"
                             else round(middle - len(self.tab_tuning) * self.STEP + self.STEP))
        clef_right = 0.6 * space + max(self._metrics.horizontalAdvance(G_CLEF_8VB), self._metrics.horizontalAdvance(F_CLEF_8VB))
        glyph = ACCIDENTALS[SHARP if self.shown_key > 0 else FLAT]
        signature = abs(self.shown_key) * (self._metrics.horizontalAdvance(glyph) + 0.15 * space)
        self._signature_x = clef_right + 0.6 * space
        self.MARGIN = int(self._signature_x + signature + 1.2 * space)
        if self.time_signature:
            self._time_x = self._signature_x + signature + 0.4 * space
            self.MARGIN += int(1.8 * space)
        self._background = None

    def _y(self, position, treble):
        """Where a staff step (from C0) sits on the treble or bass staff."""
        if treble:
            return self._treble_bottom - (position - 30) * self.STEP
        return self._bass_bottom - (position - 18) * self.STEP

    def _staff_lines(self):
        self._layout()
        return self._treble_bottom, self._bass_bottom

    def key_signature_positions(self):
        """(x, y, glyph) for every sharp or flat of the key signature, on both staves."""
        self._layout()
        key = self.shown_key
        steps = SHARP_STEPS[:key] if key > 0 else FLAT_STEPS[:-key]
        glyph = ACCIDENTALS[SHARP if key > 0 else FLAT]
        advance = self._metrics.horizontalAdvance(glyph) + 0.15 * 2 * self.STEP
        placed = []
        for index, step in enumerate(steps):
            x = self._signature_x + index * advance
            if self.clef != "bass":
                placed.append((x, self._y(step, True), glyph))
            if self.clef != "treble":
                placed.append((x, self._y(step - 14, False), glyph))
        return placed

    def _make_background(self):
        # The staves, clefs and key signature never change while playing, so they are drawn once.
        pixmap = QPixmap(self.size())
        pixmap.fill(PAPER)
        p = QPainter(pixmap)
        self._draw_staves(p, self.width())
        p.end()
        return pixmap

    def _tab_gap(self):
        """Staff steps from the staff's bottom line to the tab's top line: below the lowest note the instrument has, with
        its ledger lines, so notes never run into the tab (owner, 28 Nov 2026: "Notes can't intersect with the tab")."""
        midi = min(self.tab_tuning) + self.written_shift
        position = 7 * (midi // 12 - 1) + (0, 0, 1, 1, 2, 3, 3, 4, 4, 5, 5, 6)[midi % 12]  # C0 = 0, E4 = 30
        bottom = 18 if self.clef == "bass" else 30
        return max(10, bottom - position + 5)

    def _draw_staves(self, p, width):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        space = 2 * self.STEP
        p.setPen(QPen(INK, max(1.0, 0.13 * space)))
        if self.tab_mode:
            for string in range(len(self.tab_tuning)):
                y = self._tab_top + string * space
                p.drawLine(QPointF(0, y), QPointF(width, y))
            small = QFont()
            small.setPixelSize(max(9, int(1.3 * space)))
            small.setBold(True)
            p.setFont(small)
            for number, letter in enumerate("TAB"):
                p.drawText(QPointF(0.8 * space, self._tab_top + (number + 1) * 1.6 * space), letter)
            p.setPen(QPen(INK, max(1.0, 0.13 * space)))
            if self.tab_mode == "only":
                return
        for treble in (True, False):
            if self.clef and treble != (self.clef == "treble"):
                continue
            for line in range(5):
                y = self._y((30 if treble else 18) + 2 * line, treble)
                p.drawLine(QPointF(0, y), QPointF(width, y))
        p.setFont(self._font)
        p.setPen(INK)
        # Guitar and bass guitar sound an octave below where they're written: a small 8 under the clef says so.
        if self.percussion:  # drums: the neutral percussion clef, centred on the middle line
            p.drawText(QPointF(0.9 * space, self._y(34, True)), PERCUSSION_CLEF)
        elif self.clef != "bass":
            p.drawText(QPointF(0.6 * space, self._y(32, True)), G_CLEF_8VB if self.written_octave else G_CLEF)
        if self.clef != "treble":
            p.drawText(QPointF(0.6 * space, self._y(24, False)), F_CLEF_8VB if self.written_octave else F_CLEF)
        for x, y, glyph in self.key_signature_positions():
            p.drawText(QPointF(x, y), glyph)
        self.draw_time_signature(p)
        if self.clef:
            return
        # Brace and line joining the two staves, as in printed piano music.
        p.setPen(QPen(INK, max(1.0, 0.16 * space)))
        p.drawLine(QPointF(1, self._y(38, True)), QPointF(1, self._y(18, False)))

    def draw_time_signature(self, p):
        """The time signature, on the first line of a printed score only."""
        if not (self.time_signature and self.show_time):
            return
        p.setFont(self._font)
        p.setPen(INK)
        staves = [(36, 32, True), (24, 20, False)] if not self.clef else ([(36, 32, True)] if self.clef == "treble" else [(24, 20, False)])
        for upper, lower, treble in staves:
            for text, position in ((str(self.time_signature), upper), (str(self.time_lower), lower)):
                glyphs = "".join(chr(0xE080 + int(digit)) for digit in text)
                p.drawText(QPointF(self._time_x, self._y(position, treble)), glyphs)

    def _octave_shift(self, positions, treble):
        """Steps to move a chord so it fits: down an octave (8va) or up (8vb), or 0."""
        if not self.use_ottava:
            return 0  # the player would rather read ledger lines
        if self.clef == "treble":
            return -7 if max(positions) > 44 else 7 if min(positions) < 22 else 0
        if self.clef == "bass":
            return -7 if max(positions) > 34 else 7 if min(positions) < 12 else 0
        if treble and max(positions) > 44:
            return -7
        if not treble and min(positions) < 12:
            return 7
        return 0

    def _fit_reach(self):
        """steps_from_middle for fitting the staff, worked out at most once a second: while notes are being found they
        change all the time, and going through every note on each picture held the screen up (t127)."""
        now = time.monotonic()
        if getattr(self, "_fit_reach_at", None) is None or now - self._fit_reach_at > 1.0:
            self._fit_reach_at = now
            self._fit_reach_value = self.steps_from_middle()
        elif not getattr(self, "_fit_reach_waiting", False):
            # Skipped: measured again a second from now, so the staff always ends up fitting what is there.
            self._fit_reach_waiting = True
            QTimer.singleShot(1000, self._fit_reach_again)
        return self._fit_reach_value

    def _fit_reach_again(self):
        self._fit_reach_waiting = False
        self._fit_reach_at = None
        self._laid_out = None
        self.update()

    def steps_from_middle(self):
        """How far the written notes reach from the middle of a single staff, in staff steps."""
        state = self._spacing_state()
        if self._reach_memo is not None and self._reach_memo[0] == state:
            return self._reach_memo[1]
        middle = 22 if self.clef == "bass" else 34
        farthest = 0
        for chord in self._chords(-1e9, 1e9, everything=True):
            positions = [self._spell(note[2] + self.written_shift, chord["start"], note[2])[0] for note in chord["notes"]]
            shift = self._octave_shift(positions, chord["treble"])
            farthest = max(farthest, max(abs(position + shift - middle) for position in positions))
        self._reach_memo = (state, farthest)
        return farthest

    def grand_reach(self):
        """On a treble and bass staff: how far the written notes reach from the middle between the staves, in staff steps."""
        farthest = 0
        for chord in self._chords(-1e9, 1e9, everything=True):
            positions = [self._spell(note[2] + self.written_shift, chord["start"], note[2])[0] for note in chord["notes"]]
            shift = self._octave_shift(positions, chord["treble"])
            for position in positions:
                farthest = max(farthest, position + shift - 26 if chord["treble"] else 32 - position - shift)
        return farthest

    def _ottava_y(self, shift):
        """Where 8va or 8vb goes: clear of the staves, and on a single staff clear of its furthest notes."""
        if not self.clef:
            return (self._y(46, True) - 0.5 * 2 * self.STEP) if shift < 0 else (self._y(10, False) + 1.5 * 2 * self.STEP)
        treble = self.clef == "treble"
        middle, reach = 34 if treble else 22, max(self.steps_from_middle(), 6)
        return self._y(middle + reach + 2 if shift < 0 else middle - reach - 5, treble)

    def paintEvent(self, event):
        p = QPainter(self)
        self._layout()
        if self._background is None:
            self._background = self._make_background()
        p.drawPixmap(0, 0, self._background)
        self._frozen_state = None
        self._frozen_state = self._spacing_state()
        try:
            self.draw_notes(p)
        finally:
            self._frozen_state = None

    def draw_notes(self, p, printing=False, tempo=True):
        """Everything that moves: bars, notes, loop and playhead. ``printing`` leaves out the screen-only parts."""
        if not printing:
            self._head_spots = []
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        step = self.STEP
        space = 2 * step
        head = self._head
        ink = INK
        scale = self._frame()[2]
        play_x = self._playhead_x()
        first = self._time_of(self.MARGIN)
        last = self._time_of(self.width())
        self._signs_view = None if printing else (first, last)
        top, bottom = self._y(38, True), self._y(18, False)
        if self.clef == "treble":
            bottom = self._y(30, True)
        elif self.clef == "bass":
            top = self._y(26, False)
        # Nothing is drawn over the clefs and key signature.
        p.setClipRect(QRectF(self.MARGIN, 0, self.width() - self.MARGIN, self.height()))

        start, end = self.loop
        if start is not None and end is not None and not printing and not self.loop_hidden:
            x1, x2 = self._edge_x(start), self._edge_x(end)
            p.fillRect(QRectF(x1, 0, x2 - x1, self.height()), QColor(100, 180, 255, 70))
            p.setPen(QPen(QColor("#1e66f5"), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(x1, 0), QPointF(x1, self.height()))
            p.drawLine(QPointF(x2, 0), QPointF(x2, self.height()))
        if self.section_source is not None and not printing:
            for section_start, section_end in self.section_source._section_pairs:
                x1, x2 = self._x_of(section_start), self._x_of(section_end)
                if x2 > self.MARGIN and x1 < self.width():
                    p.fillRect(QRectF(x1 + 1, 0, max(1.0, x2 - x1 - 2), self.SECTION_BAND), QColor(243, 139, 168, 130))
            # The section markers themselves, as on the waveform (owner, 19 Nov): pink on a beat, dotted blue off it.
            from src.ui.waveform_widget import draw_section_marker
            for seconds in self.section_source.section_times():
                x = self._x_of(seconds)
                if self.MARGIN - 8 <= x <= self.width() + 8:
                    draw_section_marker(p, x, 0, self.SECTION_BAND + 4, self.section_source.on_beat(seconds))
        if self._drag and self._drag[0] == "new" and self._drag[2] is not None and not printing and abs(getattr(self, "_drag_x", self._drag[3]) - self._drag[3]) >= 6:
            first_beat, last_beat = self._selection(self._drag[1], self._drag[2])
            x1, x2 = self._edge_x(first_beat), self._edge_x(last_beat)
            p.fillRect(QRectF(x1, 0, x2 - x1, self.height()), QColor(255, 200, 0, 80))

        if self.beats:
            p.setPen(QPen(ink, max(1.0, 0.16 * space)))
            for index in range(bisect.bisect_left(self.beats, first), bisect.bisect_right(self.beats, last)):
                if index in self.bars and self.show_bar_lines:
                    if printing and start is not None and abs(self.beats[index] - start) < 1e-3:
                        continue  # no bar line straight after the clef and key signature
                    # As in print: clear space between the bar line and a note on the first beat, even when zoomed out.
                    x = self._x_of(self.beats[index] - 1e-4) - (min(2.0 * space, 0.35 * self._beat_unit * scale) if self.proportional else 0)
                    p.drawLine(QPointF(x, top), QPointF(x, bottom))
        if self.quantize_spans and not printing:
            # Stretches requantized their own way: a dotted line under the staff (not for a whole instrument's setting).
            p.setPen(QPen(QColor("#8839ef"), max(1.5, 0.2 * space), Qt.PenStyle.DotLine))
            under = bottom + 2.2 * space
            for span_start, span_end, _mode in self.quantize_spans:
                if span_end - span_start > 1e6 or span_end < first or span_start > last:
                    continue
                p.drawLine(QPointF(max(self.MARGIN, self._edge_x(span_start)), under), QPointF(min(self.width(), self._edge_x(span_end)), under))
        if self.show_beat_lines and self.beats and not printing:
            # Show beats: a thin dotted line on every beat; beat 1s counted from one the player set are solid and twice as thick.
            dragged = self._beat_line_drag
            line_top, line_bottom = top - 1.5 * space, bottom + 1.5 * space
            for index in range(max(0, bisect.bisect_left(self.beats, first) - 1), min(len(self.beats), bisect.bisect_right(self.beats, last) + 1)):
                x = dragged[1] if dragged and dragged[0] == index else self._beat_line_x(index)
                if index in self.locked_beats:
                    p.setPen(QPen(QColor("#1e66f5"), max(2.0, 0.32 * space)))
                else:
                    p.setPen(QPen(QColor(30, 102, 245, 170), 1, Qt.PenStyle.DotLine))
                p.drawLine(QPointF(x, line_top), QPointF(x, line_bottom))
        odd = self.odd_meters() if not printing else []
        if (self.key_changes or self.meter_changes or odd) and not printing:
            # A new key or time signature from a bar on: named just after its bar line, above the staff.
            label_font = QFont()
            label_font.setPixelSize(max(10, int(1.2 * space)))
            label_font.setBold(True)
            p.setFont(label_font)
            p.setPen(QColor("#8839ef"))
            names = dict((value, name) for name, value in KEYS)
            for when, key in self.key_changes:
                if first - 1 <= when <= last:
                    p.drawText(QPointF(self._edge_x(when) + 3, max(12.0, top - 1.6 * space)), "Key: " + names.get(self.written_key(key), str(key)).split(" / ")[0])
            for when, text in self.meter_changes + odd:
                if first - 1 <= when <= last:
                    p.drawText(QPointF(self._edge_x(when) + 3, max(12.0, top - 1.6 * space) + (1.4 * space if any(abs(t - when) < 1e-3 for t, _k in self.key_changes) else 0)), text)
        if self.tap_marks:
            # The player's own beat marks (B), as thin dotted lines across both staves.
            p.setPen(QPen(QColor(90, 90, 110), 1, Qt.PenStyle.DotLine))
            for seconds in self.tap_marks[bisect.bisect_left(self.tap_marks, first):bisect.bisect_right(self.tap_marks, last)]:
                x = self._x_of(seconds)
                p.drawLine(QPointF(x, top - space), QPointF(x, bottom + space))

        small = QFont()
        small.setPixelSize(max(9, int(1.1 * space)))
        ottava_font = music_font(0.6 * space)
        tuplet_font = music_font(0.55 * space)
        ottava_runs = {}  # staff -> (shift, x where the run started, y)
        # First work out every chord's shape, so notes sharing a beam can agree on stem direction.
        infos = []
        visible_notes = self.visible(first, last)
        if not printing and len(visible_notes) > self.OVERVIEW_NOTES:
            # Too many to write out at this zoom, and drawing them all would hold up the sound: simple marks instead.
            self._draw_overview(p, visible_notes, head)
            chords = []
        else:
            chords = self._chords(first, last)
        following = {}
        for index, chord in enumerate(chords):
            following[id(chord)] = next((later["start"] for later in chords[index + 1:]
                                         if later["treble"] == chord["treble"]), None)
        for chord in chords:
            treble = chord["treble"]
            placed = sorted((spelled + (note,) for spelled, note in zip(self._spelled(chord), chord["notes"])), key=lambda item: item[0])
            shift = self._octave_shift([item[0] for item in placed], treble)
            placed = [(position + shift, sign, note) for position, sign, note in placed]
            longest = max(placed, key=lambda item: item[2][1] - item[2][0])[2]
            hollow, stem, flags = self._value(longest, chord["start"], until=following[id(chord)])
            if self.extended:
                stem, flags = False, 0
            middle = 34 if treble else 22
            infos.append({
                "chord": chord, "treble": treble, "placed": placed, "shift": shift, "hollow": hollow, "stem": stem,
                "flags": flags, "x": self._x_of(chord["start"]),
                "up": self._stem_up([item[0] for item in placed], middle),
                "dotted": self._dotted(longest, chord["start"], following[id(chord)]),
                "beat": self._beat_number(chord["start"]), "triplet": self._is_triplet(chord["start"]),
            })
        # A beat with any triplet in it is a triplet beat: all its notes take triplet values.
        triplet_beats = {(info["treble"], info["beat"]) for info in infos if info["triplet"]}
        for info in infos:
            if not info["triplet"] and (info["treble"], info["beat"]) in triplet_beats:
                info["triplet"] = True
                longest = max(info["placed"], key=lambda item: item[2][1] - item[2][0])[2]
                info["hollow"], info["stem"], info["flags"] = self._value(longest, info["chord"]["start"], triplet=True,
                                                                          until=following[id(info["chord"])])
                if self.extended:
                    info["stem"], info["flags"] = False, 0
        written = self._written(first, last) if not self.percussion and not self.no_tails else \
            {"chords": {}, "rests": [], "same": {}, "under": {}, "two": []}
        if written["same"]:
            # A chord spread a little (written at the same spot as the one before): drawn as one chord with it.
            by_key = {(round(info["chord"]["start"], 4), info["treble"]): info for info in infos}
            kept = []
            for info in infos:
                primary = by_key.get(written["same"].get((round(info["chord"]["start"], 4), info["treble"])))
                if primary is None or primary is info:
                    kept.append(info)
                    continue
                have = {item[2][2] for item in primary["placed"]}
                primary["placed"] = sorted(primary["placed"] + [item for item in info["placed"] if item[2][2] not in have],
                                           key=lambda item: item[0])
                primary["up"] = self._stem_up([item[0] for item in primary["placed"]], 34 if primary["treble"] else 22)
            infos = kept
        continuations = []

        def shape(info, pieces):
            """Take a chord's written value(s); the tied heads of a held note go into ``continuations``."""
            _seconds, name, dots, tuplet, tied, written_beat = pieces[0]
            info["beat"] = written_beat  # beams follow the beat it's written in, not when it was played
            info["hollow"], info["stem"], info["flags"] = VALUE_SHAPES.get(name, VALUE_SHAPES["quarter"])
            info["whole"] = name == "whole"
            info["dotted"] = bool(dots)
            info["triplet"] = tuplet is not None
            previous = info
            for seconds, name, dots, tuplet, tied, written_beat in pieces[1:]:
                # The rest of a note held over a bar line or a beat: another head, tied to it.
                hollow, stem, flags = VALUE_SHAPES.get(name, VALUE_SHAPES["quarter"])
                more = dict(info, hollow=hollow, stem=stem, flags=flags, whole=name == "whole", dotted=bool(dots),
                            triplet=tuplet is not None, x=self._x_of(seconds), beat=written_beat,
                            tie_from=previous, continuation=True)
                continuations.append(more)
                previous = more
        two = written["two"]
        voiced = []
        for info in infos:
            key = (round(info["chord"]["start"], 4), info["treble"])
            lower = written["under"].get(key)
            if lower:
                # Notes held under moving ones: a second voice, stems down (the moving notes' stems go up).
                midis, pieces = lower
                held = dict(info, placed=[item for item in info["placed"] if item[2][2] in midis], voice=2, up=False)
                if held["placed"]:
                    shape(held, pieces)
                    voiced.append(held)
                    info["placed"] = [item for item in info["placed"] if item[2][2] not in midis]
                if not info["placed"]:
                    continue
            pieces = written["chords"].get(key)
            if pieces:
                shape(info, pieces)
            if any(treble == info["treble"] and a <= info["chord"]["start"] < b for a, b, treble in two):
                info["voice"], info["up"] = 1, True
            voiced.append(info)
        infos = voiced
        continuations = [more for more in continuations if more["placed"]]
        for more in continuations:
            if more.get("voice") is None and any(treble == more["treble"] and a <= more["chord"]["start"] < b for a, b, treble in two):
                more["voice"], more["up"] = 1, True
        if written["rests"] and self.tab_mode != "only":
            self._draw_written_rests(p, written["rests"], first, last, written["two"])
        elif self.quantize and self.beats and self.bars and self.tab_mode != "only":
            self._draw_rests(p, first, last)
        if self.tab_mode:
            self._draw_tab(p, infos, space)
            if self.tab_mode == "only":
                infos = []
        if continuations and infos:
            infos = sorted(infos + continuations, key=lambda info: info["x"])
        infos = [info for info in infos if info["placed"]]  # a chord whose every note went to the other voice
        groups = self._beam_groups(infos)
        for group in groups:
            positions = [item[0] for info in group for item in info["placed"]]
            middle = 34 if group[0]["treble"] else 22
            up = self._stem_up(positions, middle) if group[0].get("voice") is None else group[0]["voice"] == 1
            for info in group:
                info["up"] = up
                info["beamed"] = True

        for info in infos:
            chord, treble, placed, shift = info["chord"], info["treble"], info["placed"], info["shift"]
            hollow, stem, flags, up, x = info["hollow"], info["stem"], info["flags"], info["up"], info["x"]
            # Heads a step apart sit either side of the stem, as in print.
            sides = []
            for index, item in enumerate(placed):
                beside = index > 0 and item[0] - placed[index - 1][0] <= 1 and sides[-1] == 0
                sides.append(1 if beside else 0)
            left = x if self.extended else x - head / 2  # a long note begins exactly at its moment
            info["left"] = left
            active_chord = any(self._sounding(item[2], chord["start"]) for item in placed) and not printing
            info["color"] = HIGHLIGHT if active_chord else ink
            column_edges = []
            for (position, sign, note), side in zip(placed, sides):
                y = self._y(position, treble)
                offset = (head - 0.1 * space) * side * (1 if up else -1)
                nx = left + offset
                active = self._sounding(note, chord["start"]) and not printing
                color = HIGHLIGHT if active else self._tint(note, ink)
                if not printing:
                    if (round(note[0], 3), note[2]) in self.selected_notes:
                        color = QColor("#d20f39")  # clicked while paused: red, ready to delete
                    self._head_spots.append((nx, y, head, note))
                # Ledger lines for notes beyond the staff.
                p.setPen(QPen(ink, max(1.0, 0.16 * space)))
                reference = 30 if treble else 18
                for line in list(range(reference + 10, position + 1, 2)) + list(range(reference - 2, position - 1, -2)):
                    ly = self._y(line, treble)
                    p.drawLine(QPointF(nx - 0.4 * space, ly), QPointF(nx + head + 0.4 * space, ly))
                if self.extended:
                    length = max(head, (self._c(note[1]) - self._c(note[0])) * scale)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(color)
                    p.drawRoundedRect(QRectF(nx, y - 0.45 * space, length, 0.9 * space), 0.45 * space, 0.45 * space)
                else:
                    p.setFont(self._font)
                    p.setPen(color)
                    if "whole" in info:
                        glyph = HEAD_WHOLE if info["whole"] else HEAD_HALF if hollow else HEAD_BLACK
                    else:
                        glyph = HEAD_WHOLE if hollow and not stem and self.bpm and (note[1] - note[0]) >= 3 * self._beat_length(note[0]) \
                            else HEAD_HALF if hollow else HEAD_BLACK
                    if self.percussion:
                        glyph = HEAD_X if note[2] in self.x_heads else HEAD_BLACK  # drums: filled heads, crosses for cymbals
                    p.drawText(QPointF(nx, y), glyph)
                    if info["dotted"]:
                        p.drawText(QPointF(nx + head + 0.3 * space, y - (0.5 * space if position % 2 == 0 else 0)), AUGMENTATION_DOT)
                if info.get("tie_from") is not None:
                    self._draw_tie(p, info["tie_from"], info, y, up, color)
                if sign and not info.get("continuation"):
                    # Accidentals line up in columns to the left, never touching the heads.
                    glyph = ACCIDENTALS[sign]
                    width = self._metrics.horizontalAdvance(glyph)
                    right = left - 0.25 * space - (head if not up and any(sides) else 0)
                    column = 0
                    while any(abs(y - used_y) < 5.5 * step and used_column == column for used_y, used_column in column_edges):
                        column += 1
                    column_edges.append((y, column))
                    p.setFont(self._font)
                    p.setPen(color)
                    p.drawText(QPointF(right - width - column * (width + 0.15 * space), y), glyph)
                if self.show_true_pitch and abs(note[5]) >= self.mark_threshold:
                    if self.mark_arrows:
                        p.setFont(small)
                        p.setPen(QColor("#e64553") if note[5] > 0 else QColor("#1e66f5"))
                        p.drawText(QPointF(nx + head + 0.2 * space, y + 0.4 * space), "↑" if note[5] > 0 else "↓")
                    if self.mark_cents:
                        p.setFont(small)
                        p.setPen(color)
                        p.drawText(QPointF(nx, y - 0.8 * space), f"{note[5]:+.0f}")
            # Notes written an octave nearer: "8va" (or "8vb") once, with a dashed line along the run.
            run = ottava_runs.get(treble)
            if shift and run and run[0] == shift:
                p.setPen(QPen(ink, 1, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(run[1], run[2]), QPointF(left + head, run[2]))
                ottava_runs[treble] = (shift, left + head, run[2])
            elif shift:
                y = self._ottava_y(shift)
                p.setFont(ottava_font)
                p.setPen(ink)
                p.drawText(QPointF(left, y), OTTAVA_UP if shift < 0 else OTTAVA_DOWN)
                ottava_runs[treble] = (shift, left + QFontMetricsF(ottava_font).horizontalAdvance(OTTAVA_UP) + 2, y - 0.5 * space)
            else:
                ottava_runs.pop(treble, None)
            if stem and not info.get("beamed"):
                self._draw_stem(p, info, None)

        # Beams: one for eighths, a second for 16ths, and a "3" over triplets.
        thickness = max(1.0, 0.12 * space)
        for group in groups:
            up = group[0]["up"]
            treble = group[0]["treble"]
            ends = [self._y(info["placed"][-1 if up else 0][0], treble) for info in group]
            xs = [info["left"] + (head - thickness / 2 if up else thickness / 2) for info in group]
            direction = -1 if up else 1
            natural = [end + direction * 3.5 * space for end in ends]
            y1, y2 = natural[0], natural[-1]
            # A gentle slant at most, then moved clear so every stem is long enough.
            y2 = max(y1 - space, min(y1 + space, y2))
            run = max(1.0, xs[-1] - xs[0])

            def beam_y(x, y1=y1, y2=y2, x0=xs[0], run=run):
                return y1 + (y2 - y1) * (x - x0) / run
            need = [beam_y(x) - (end + direction * 3.0 * space) for x, end in zip(xs, ends)]
            move = max(need) if up else min(need)
            if (up and move > 0) or (not up and move < 0):
                y1 -= move
                y2 -= move
            # As in print: a beam over notes far off the staff comes back to the middle line.
            centre = self._y(34 if treble else 22, treble)
            reach = max(y1, y2) - centre if up else min(y1, y2) - centre
            if (up and reach > 0) or (not up and reach < 0):
                y1 -= reach
                y2 -= reach
            beam = max(2.0, 0.5 * space)
            gap = 0.75 * space
            for info, x in zip(group, xs):
                self._draw_stem(p, info, beam_y(x, y1, y2))
            color = HIGHLIGHT if any(info["color"] == HIGHLIGHT for info in group) else ink
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)

            def bar(xa, xb, level):
                offset = -direction * level * gap
                ya, yb = beam_y(xa, y1, y2) + offset, beam_y(xb, y1, y2) + offset
                inward = -direction * beam
                p.drawPolygon(QPolygonF([QPointF(xa, ya), QPointF(xb, yb), QPointF(xb, yb + inward * -1 if up else yb - beam),
                                         QPointF(xa, ya + inward * -1 if up else ya - beam)]))
            bar(xs[0] - thickness / 2, xs[-1] + thickness / 2, 0)
            for index, info in enumerate(group):
                if info["flags"] < 2:
                    continue
                after = index + 1 < len(group) and group[index + 1]["flags"] >= 2
                before = index > 0 and group[index - 1]["flags"] >= 2
                if after:
                    bar(xs[index] - thickness / 2, xs[index + 1] + thickness / 2, 1)
                elif not before:
                    # A lone 16th gets a short stub pointing into the group.
                    toward = 1 if index == 0 else -1
                    bar(min(xs[index], xs[index] + toward * head), max(xs[index], xs[index] + toward * head), 1)
            if any(info["triplet"] for info in group):
                middle_x = (xs[0] + xs[-1]) / 2
                y = beam_y(middle_x, y1, y2) + (-1.1 * space if up else 2.0 * space)
                p.setFont(tuplet_font)
                p.setPen(color)
                p.drawText(QPointF(middle_x - QFontMetricsF(tuplet_font).horizontalAdvance(TUPLET_3) / 2, y), TUPLET_3)
        p.setClipping(False)
        if not printing:
            p.setPen(QPen(QColor("#f38ba8"), 2))
            p.drawLine(QPointF(play_x, 0), QPointF(play_x, self.height()))
        clear_x = self.MARGIN
        if self.bpm and tempo:
            # Tempo mark above the staff: a small quarter note, "= 120".
            y = max(1.4 * space, top - 4.5 * space)
            p.setPen(ink)
            metronome = music_font(0.75 * space)
            p.setFont(metronome)
            mark = METRONOME_QUARTER + (METRONOME_DOT if self.compound else "")
            p.drawText(QPointF(self.MARGIN, y), mark)
            text = QFont()
            text.setPixelSize(max(10, int(1.2 * space)))
            p.setFont(text)
            label_x = self.MARGIN + QFontMetricsF(metronome).horizontalAdvance(mark) + 4
            p.drawText(QPointF(label_x, y), f"= {self.bpm:.0f}")
            clear_x = label_x + QFontMetricsF(text).horizontalAdvance(f"= {self.bpm:.0f}") + space
        if self.show_chords and self.beats:
            self._draw_chord_symbols(p, first, last, top, space, clear_x)
        if self.fermatas:
            self._draw_fermatas(p, first, last, top, space, clear_x)

    def _spell(self, midi, seconds, sounding=None):
        """Spell a note for the key there, naming a note outside the key as the chord symbol there does (A flat in
        Fm7, G sharp in E7; owner, 15 Nov). ``sounding`` is the pitch as heard (chords are found at sounding pitch)."""
        key = self._key_at(seconds)
        hint = None
        chords = self.fixed_chords if self.fixed_chords is not None else self._moved_chords(self._chord_memo[1])
        if chords:
            i = bisect.bisect_right(self._chord_times(chords), seconds + 0.05) - 1
            if i >= 0:
                hint = chord_hint(chords[i][1], (midi if sounding is None else sounding) % 12)
        return spell(midi, key, hint)

    def _chord_times(self, chords):
        if getattr(self, "_chord_times_memo", (None,))[0] is not chords:
            self._chord_times_memo = (chords, [t for t, _label in chords])
        return self._chord_times_memo[1]

    def held_chord_start(self, seconds):
        """Where the chord held at a fermata starts: the last note to start at or just after that beat."""
        starts = [n[0] for n in self.notes if n[0] <= seconds + 0.12]
        return max(starts) if starts else seconds

    def _draw_fermatas(self, p, first, last, top, space, clear_x):
        """A fermata over each chord held longer than written, above the staff."""
        p.save()
        p.setClipRect(QRectF(clear_x, 0, max(0.0, self.width() - clear_x), self.height()))
        p.setFont(music_font(space))
        p.setPen(INK)
        y = max(2.2 * space, top - 1.6 * space)
        for seconds in self.fermatas:
            start = self.held_chord_start(seconds)
            if first - 2.0 <= start <= last and self._in_loop((start, start)):
                x = self._x_of(start)
                p.drawText(QPointF(x - 0.2 * space, y), FERMATA)
        p.restore()

    def chord_symbols(self, wait=False):
        """[(seconds, label)] for the whole track, worked out again only when the notes, beat or key change.

        On screen they're worked out on a separate thread (the ones before showing meanwhile): on a long track it
        took a quarter of a second and held up the screen, so a video stuttered (owner, 14 Nov). ``wait`` (exports)
        works them out here and now."""
        if self.fixed_chords is not None:
            return self.fixed_chords
        if not self.beats or not self.bars or not self.notes:
            return []
        # Found at the recording's pitch (the notes less the pitch change); `_moved_chords` moves them with the music, at
        # once, while they're worked out again.
        shift = self.sound_shift
        key = (id(self.notes), len(self.notes), len(self.beats), self.beats[0], frozenset(self.bars), self.key, shift)
        if self._chord_memo[0] == key:
            return self._chord_memo[1]
        if wait:
            self._chord_memo = (key, self._find_chords(self._unshifted(), self.beats, self.bars, self.key))
            return self._chord_memo[1]
        # While notes are still arriving, at most every six seconds (each run competes with the screen for Python).
        now = time.monotonic()
        if self._chord_job is None:
            if self._chord_memo[1] and now - self._chord_time < 6.0:
                if not self._chord_pending:
                    self._chord_pending = True
                    QTimer.singleShot(6100, self._chord_refresh)
            else:
                self._chord_time = now
                self._chord_job = key
                notes, beats, bars, music_key = self._unshifted(), list(self.beats), set(self.bars), self.key
                threading.Thread(target=self._chord_thread, args=(key, notes, beats, bars, music_key),
                                 daemon=True, name="chord symbols").start()
        return self._chord_memo[1]

    def _unshifted(self):
        """The notes at the recording's pitch (the staff's notes carry the pitch change)."""
        shift = self.sound_shift
        if not shift:
            return list(self.notes)
        return [(n[0], n[1], n[2] - shift) + tuple(n[3:]) for n in self.notes]

    def _moved_chords(self, chords):
        """Chord symbols moved with the pitch change (owner, 25 Nov: "irealpro and SD chord symbols need to transpose
        with the music"), spelled for the key the music has moved to."""
        shift = self.sound_shift
        if not shift or not chords:
            return chords
        memos = self.__dict__.setdefault("_sounding_memos", {})
        memo_key = (id(chords), len(chords), shift, self.key)
        if memo_key not in memos:
            from src.features.chords import transpose_label
            tonic = (7 * self.key + shift) % 12
            spelling = (7 * tonic + 6) % 12 - 6 or -1  # C: flats, as lead sheets do (B♭7, E♭)
            if len(memos) > 8:
                memos.clear()
            memos[memo_key] = (chords, [(t, transpose_label(label, shift, spelling)) for t, label in chords])
        return memos[memo_key][1]

    def _chord_thread(self, key, notes, beats, bars, music_key):
        found = self._find_chords(notes, beats, bars, music_key)
        try:
            self._chordsFound.emit(key, found)
        except RuntimeError:
            pass  # the staff was closed meanwhile

    @staticmethod
    def _find_chords(notes, beats, bars, key):
        try:
            return find_chords(notes, beats, bars, key)
        except Exception:  # a guess that fails must never stop the staff drawing
            return []

    def _chords_found(self, key, found):
        self._chord_job = None
        self._chord_memo = (key, found)
        self.update()

    def _chord_refresh(self):
        self._chord_pending = False
        self.update()

    def _written_chords(self, chords):
        """Chord symbols as written for a transposing instrument (the same list when at concert pitch)."""
        semitones = self.concert_shift[0] % 12
        if not semitones or not chords:
            return chords
        memo = getattr(self, "_written_chord_memo", None)
        if memo is not None and memo[0] == (id(chords), len(chords), self.concert_shift, self.key):
            return memo[1]
        from src.features.chords import transpose_label
        written = [(t, transpose_label(label, self.concert_shift[0], self.shown_key)) for t, label in chords]
        self._written_chord_memo = ((id(chords), len(chords), self.concert_shift, self.key), written)
        return written

    IREAL_INK = QColor("#1e66f5")
    FOUND_WITH_CHART_INK = QColor("#d20f39")

    def shown_chords(self, wait=False):
        """The chord symbols chosen for exports: the chart's when only the chart's are shown, else the ones found."""
        if self.chord_source == "ireal" and self.ireal_chords:
            return self._moved_chords(self.ireal_chords)
        if self.fixed_chords is not None:
            return self.fixed_chords  # a printed copy: already moved
        return self._moved_chords(self.chord_symbols(wait=wait))

    def _draw_chord_symbols(self, p, first, last, top, space, clear_x):
        source = self.chord_source if self.ireal_chords else "found"
        if source in ("ireal", "both"):
            self._draw_chord_row(p, self._written_chords(self._moved_chords(self.ireal_chords)), first, last, top, space, clear_x,
                                 self.IREAL_INK, 1.5 * space if source == "both" else 0.0, "ireal")
        if source in ("found", "both"):
            # With the chart's above, SlowDreamer's own are red (owner, 25 Nov), so the two can be told apart.
            ink = self.FOUND_WITH_CHART_INK if source == "both" else INK
            self._draw_chord_row(p, self._written_chords(self._moved_chords(self.chord_symbols())), first, last, top, space, clear_x, ink, 0.0, "found")

    def _draw_chord_row(self, p, chords, first, last, top, space, clear_x, ink, raise_by, which):
        if not chords:
            return
        font = QFont()
        font.setPixelSize(max(10, int(1.35 * space)))
        font.setBold(True)
        p.setFont(font)
        p.setPen(ink)
        y = max(1.4 * space, top - 4.5 * space - raise_by)
        scale = self._frame()[2]
        shown = self._chords_with_room(chords, scale, QFontMetricsF(font), space, which)
        times = [t for t, _label in shown]
        # They move with the music and slide away under the tempo mark.
        p.save()
        p.setClipRect(QRectF(clear_x, 0, max(0.0, self.width() - clear_x), self.height()))
        for seconds, label in shown[max(0, bisect.bisect_left(times, first) - 1):bisect.bisect_right(times, last)]:
            if self._in_loop((seconds, seconds)):
                p.drawText(QPointF(self._x_of(seconds), y), label)
        p.restore()

    def _chords_with_room(self, chords, scale, metrics, space, which="found"):
        """The chord symbols that fit at this zoom: any that would touch the one before is left out, the same ones every frame."""
        key = (which, id(chords), len(chords), round(scale, 4), space)
        memo = getattr(self, "_chord_fit_memos", {})
        self._chord_fit_memos = memo
        if which in memo and memo[which][0] == key:
            return memo[which][1]
        shown, right = [], -1e12
        for seconds, label in chords:
            x = self._c(seconds) * scale + self._offset(seconds, scale)
            if x >= right:
                shown.append((seconds, label))
                right = x + metrics.horizontalAdvance(label) + 0.8 * space
        memo[which] = (key, shown)
        return shown

    def _draw_overview(self, p, notes, head):
        """Each note as a small mark at its pitch: the shape of the music when zoomed far out."""
        spelled = {}
        height = max(2.0, 0.9 * self.STEP)
        wide = max(2.0, 0.7 * head)
        for note in notes:
            if not self._in_loop(note):
                continue
            midi = note[2] + self.written_shift
            if midi not in spelled:
                treble = self.clef == "treble" if self.clef else midi >= 60
                spelled[midi] = self._y(self._spell(midi, note[0], note[2])[0], treble)
            p.fillRect(QRectF(self._x_of(note[0]) - wide / 2, spelled[midi] - height / 2, wide, height), INK)

    def _beat_number(self, seconds):
        """Which beat a time falls in (beams never cross a beat)."""
        if len(self.beats) < 2:
            return None
        return int(math.floor(self._c(seconds) / self._beat_unit + 1e-6))

    def _is_triplet(self, seconds):
        """Whether a written time sits on a triplet division of its beat."""
        if len(self.beats) < 2 or self.compound:
            return False  # three to a beat is what 6/8 is, so it needs no triplet mark
        position = self._c(seconds) / self._beat_unit
        if self.quantize and self.subdivision == 2:
            return int(math.floor(position + 1e-6)) in self._triplet_set()
        fraction = position - math.floor(position + 1e-6)
        thirds = fraction * 3
        return abs(thirds - round(thirds)) < 0.02 and abs(fraction * 4 - round(fraction * 4)) > 0.05

    def _beat_position(self, seconds):
        return self._c(seconds) / self._beat_unit

    def _seconds_at(self, position):
        return self._c_inverse(position * self._beat_unit)

    def _written(self, first=-1e9, last=1e9):
        """The score as print writes it (owner, 20 Nov: "standard musical notation"), worked out once per set of notes:
        every chord's value (split and tied where it crosses a bar line or hides a beat) and the rests between, per
        staff. Notes still sit where they were played unless quantized; only their shapes come from here.
        {"chords": {(start, treble): [(seconds, name, dots, tuplet, tied, written beat)]},
         "rests": [(seconds, treble, name, dots, tuplet, (bar start, bar end) for a whole bar's rest or None)]}.
        Only the bars around ``first`` to ``last`` (seconds) are written, in blocks of 16 bars, so a long track costs no
        more than a short one."""
        state = self._spacing_state()
        bars = sorted(index for index in self.bars if 0 <= index < len(self.beats)) if self.bars else []
        times = [self.beats[index] for index in bars]
        block = 16
        lo = max(0, (bisect.bisect_right(times, first) - 5) // block * block)
        hi = min(len(bars), (bisect.bisect_right(times, last) + 4) // block * block + block)
        memo = self._written_memo
        if memo is not None and memo[0] == state and memo[1] <= lo and hi <= memo[2]:
            return memo[3]
        found = {"chords": {}, "rests": [], "same": {}, "under": {}, "two": []}
        if len(self.beats) < 2 or not bars or self.extended or not self.bpm or lo >= hi:
            self._written_memo = (state, lo, hi, found)
            return found
        bars = bars[lo:hi + 1]
        window = (self.beats[bars[0]] - 0.15, self.beats[bars[-1]] - 0.15 if hi < len(times) else 1e9)
        # The shortest written: a 16th (as played), or what Quantize was set to (an eighth, a quarter).
        smallest = DIVISIONS // (6 if self.compound else 4)
        if self.quantize and not self.compound and self.subdivision in (1, 2):
            smallest = DIVISIONS // self.subdivision

        grids = {}

        def tick(seconds, snap):
            position = self._beat_position(seconds)
            quantized, _parts = self._rule(seconds)
            if snap and not quantized:
                # As played: on the grid each beat's notes fit (eighths, triplets or 16ths), see ``beat_grids``.
                position = snap_to(position, grids.get(int(position // 1), 4), self.swing)
            return int(round(position * DIVISIONS))
        bar_ticks = [index * DIVISIONS for index in bars]
        if hi >= len(times):  # the last bar line: one more bar after it, as the bars go on
            bar_ticks.append(bar_ticks[-1] + (bar_ticks[-1] - bar_ticks[-2] if len(bar_ticks) > 1 else 4 * DIVISIONS))
        staves = [self.clef == "treble"] if self.clef else [True, False]
        chords = [chord for chord in self._chords(window[0] - 1, window[1] + 1, everything=True, within=True)
                  if window[0] <= chord["start"] < window[1]]
        for treble in staves:
            line = [chord for chord in chords if chord["treble"] == treble]
            grids = beat_grids([self._beat_position(chord["start"]) for chord in line], self.swing, self.compound)
            # One entry per written spot: (tick, key, notes, when played). Chords written at the same spot are one.
            spots = []
            for chord in line:
                on = tick(chord["start"], True)
                key = (round(chord["start"], 4), treble)
                if spots and on <= spots[-1][0]:
                    found["same"][key] = spots[-1][1]  # written at the same spot as the one before: one chord with it
                    have = {note[2] for note in spots[-1][2]}
                    spots[-1][2].extend(note for note in chord["notes"] if note[2] not in have)
                    continue
                spots.append((on, key, list(chord["notes"]), chord["start"]))

            def off_tick(seconds):
                return tick(self._snap(seconds), False) if self._rule(seconds)[0] else tick(seconds, False)
            # Two voices (owner, 20 Nov: "notated the standard way"): a note held while later notes on its staff move
            # above it, by at least a beat, is written in a lower voice with stems down; the moving notes keep stems up.
            under = set()
            for index, (on, key, notes, _when) in enumerate(spots):
                for note in notes:
                    stop = off_tick(note[1])
                    later = [other for other in spots[index + 1:] if other[0] < stop - DIVISIONS // 2]
                    if not later or stop - later[0][0] < DIVISIONS:
                        continue
                    if all(other_note[2] > note[2] for other in later for other_note in other[2]):
                        under.add((index, note[2]))

            def write(voice_spots, voice):
                """Spell one voice: [(tick, key, notes, when)] -> pieces per key, and its rests (the upper voice only)."""
                onsets = [spot[0] for spot in voice_spots]
                heard = [spot[3] for spot in voice_spots]
                played = [max(max(off_tick(note[1]) for note in spot[2]), spot[0] + 1) for spot in voice_spots]
                ends = written_ends(onsets, played, smallest, bar_ticks)
                events = [(on, end - on, number) for number, (on, end) in enumerate(zip(onsets, ends))]
                until = max([bar_ticks[-1]] + ends)

                def placed(start):
                    """Where a rest or tied head goes: between the notes either side as they were played (so a note
                    played a little early or late never lands on it), kept inside its own bar."""
                    seconds = self._seconds_at(start / DIVISIONS)
                    i = bisect.bisect_right(onsets, start)
                    if 0 < i < len(onsets) and onsets[i] > onsets[i - 1]:
                        share = (start - onsets[i - 1]) / (onsets[i] - onsets[i - 1])
                        seconds = heard[i - 1] + share * (heard[i] - heard[i - 1])
                    j = max(0, bisect.bisect_right(bar_ticks, start) - 1)
                    low = self._seconds_at(bar_ticks[j] / DIVISIONS)
                    high = self._seconds_at(bar_ticks[j + 1] / DIVISIONS) if j + 1 < len(bar_ticks) else seconds + 1
                    return min(max(seconds, low + 0.02), high - 0.02) if start > bar_ticks[j] else seconds
                for start, ticks, payload, name, dots, tuplet, tied in spell_rhythm(events, bar_ticks, until, self.compound, self.even):
                    seconds = placed(start)
                    if payload is None:
                        if voice == 2:
                            continue  # the lower voice's rests are left out, as piano music does when it comes and goes
                        bar_index = max(0, bisect.bisect_right(bar_ticks, start) - 1)
                        whole_bar = name == "whole" and start == bar_ticks[bar_index] and bar_index + 1 < len(bar_ticks) \
                            and ticks == bar_ticks[bar_index + 1] - start
                        bar_span = (seconds, self._seconds_at(bar_ticks[bar_index + 1] / DIVISIONS)) if whole_bar else None
                        found["rests"].append((seconds, treble, name, dots, tuplet, bar_span))
                        continue
                    key = voice_spots[payload][1]
                    piece = (seconds, name, dots, tuplet, tied, start // DIVISIONS)
                    if voice == 1:
                        found["chords"].setdefault(key, []).append(piece)
                    else:
                        found["under"].setdefault(key, ({note[2] for note in voice_spots[payload][2]}, []))[1].append(piece)
                if voice == 2:
                    for (on, _key, _notes, _when), stop in zip(voice_spots, ends):
                        found["two"].append((self._seconds_at(on / DIVISIONS) - 0.05, self._seconds_at(stop / DIVISIONS), treble))
            upper = [(on, key, [note for note in notes if (index, note[2]) not in under], when)
                     for index, (on, key, notes, when) in enumerate(spots)]
            lower = [(on, key, [note for note in notes if (index, note[2]) in under], when)
                     for index, (on, key, notes, when) in enumerate(spots)]
            write([spot for spot in upper if spot[2]], 1)
            write([spot for spot in lower if spot[2]], 2)
        self._written_memo = (state, lo, hi, found)
        return found

    def _bar_openings(self):
        """The bars in order, and when each staff's first note comes in each: ([beat indexes], {(bar, treble): seconds})."""
        state = self._spacing_state()
        if self._openings_memo is None or self._openings_memo[0] != state:
            bars = sorted(index for index in self.bars if 0 <= index < len(self.beats))
            times = [self.beats[index] for index in bars]
            first = {}
            for chord in self._chords(-1e9, 1e9, everything=True):
                number = bisect.bisect_right(times, chord["start"] + 1e-6) - 1
                if number >= 0:
                    key = (number, chord["treble"])
                    first[key] = min(first.get(key, chord["start"]), chord["start"])
            self._openings_memo = (state, bars, first)
        return self._openings_memo[1:]

    def _draw_tie(self, p, before, after, y, up, color):
        """A tie from the same note in the chord before (held over a bar line or a beat), curving away from the stems."""
        space = 2 * self.STEP
        head = self._head
        x0 = before.get("left", before["x"] - head / 2) + head + 0.1 * space
        x1 = after["x"] - head / 2 - 0.1 * space
        if x1 - x0 < 0.5 * space:
            return
        side = 1 if up else -1  # stems up: the tie hangs below the heads
        y0 = y + side * 0.55 * space
        lift = side * min(1.1 * space, 0.25 * (x1 - x0))
        path = QPainterPath(QPointF(x0, y0))
        path.cubicTo(QPointF(x0 + (x1 - x0) * 0.25, y0 + lift), QPointF(x0 + (x1 - x0) * 0.75, y0 + lift), QPointF(x1, y0))
        path.cubicTo(QPointF(x0 + (x1 - x0) * 0.75, y0 + lift * 0.7), QPointF(x0 + (x1 - x0) * 0.25, y0 + lift * 0.7), QPointF(x0, y0))
        p.save()
        p.setPen(QPen(color, max(0.8, 0.06 * space)))
        p.setBrush(color)
        p.drawPath(path)
        p.restore()

    def _draw_written_rests(self, p, rests, first_time, last_time, two=()):
        """The rests of the written score (``_written``): in every gap, by the beat, as print writes them."""
        p.setFont(self._font)
        p.setPen(INK)
        space = 2 * self.STEP
        loop_start, loop_end = self.loop
        for seconds, treble, name, dots, _tuplet, bar_span in rests:
            if not first_time - 4 <= seconds <= last_time + 1:
                continue
            if self.fit_exactly and loop_start is not None and loop_end is not None and not loop_start - 1e-3 <= seconds < loop_end - 1e-3:
                continue  # a printed line shows only its own bars
            glyph = REST_GLYPHS.get(name, REST_QUARTER)
            width = self._metrics.horizontalAdvance(glyph)
            steps = 2 if name == "whole" else 0  # a whole rest hangs from the line above the middle; the others sit on it
            if any(t == treble and a <= seconds < b for a, b, t in two):
                steps += 4  # above the lower voice's notes, as with two voices in print
            if bar_span is not None:
                x = (self._edge_x(bar_span[0]) + self._x_of(bar_span[1])) / 2 - width / 2  # a bar's rest: in the middle
            else:
                x = self._x_of(seconds) - width / 2
            y = self._y((34 if treble else 22) + steps, treble)
            p.drawText(QPointF(x, y), glyph)
            if dots:
                p.drawText(QPointF(x + width + 0.25 * space, y - 0.5 * space), AUGMENTATION_DOT)

    def _draw_rests(self, p, first_time, last_time):
        """Rests from the start of a bar to its first note, and a whole rest in an empty bar, as in printed music."""
        bars, openings = self._bar_openings()
        times = [self.beats[index] for index in bars]
        staves = [self.clef == "treble"] if self.clef else [True, False]
        p.setFont(self._font)
        p.setPen(INK)
        lo = max(0, bisect.bisect_right(times, first_time) - 1)
        hi = min(len(bars), bisect.bisect_right(times, last_time) + 1)

        def put(glyph, seconds, treble, steps=0):
            y = self._y((34 if treble else 22) + steps, treble)
            p.drawText(QPointF(self._x_of(seconds) - self._metrics.horizontalAdvance(glyph) / 2, y), glyph)
        for number in range(lo, hi):
            begin = bars[number]
            loop_start, loop_end = self.loop
            if self.fit_exactly and loop_start is not None and loop_end is not None and not loop_start - 1e-3 <= self.beats[begin] < loop_end - 1e-3:
                continue  # a bar outside the loop (or a printed line) gets no rests either
            end = bars[number + 1] if number + 1 < len(bars) else None
            if end is None:
                continue
            for treble in staves:
                opening = openings.get((number, treble))
                if opening is None:
                    # An empty bar: one whole rest in the middle, hanging from the line above the centre.
                    put(REST_WHOLE, (self.beats[begin] + self.beats[end]) / 2, treble, 2)
                    continue
                self._rests_before(put, begin, end, opening, treble)

    def _rests_before(self, put, begin, end, opening, treble):
        """Beat by beat up to the first note: a quarter rest for a whole beat, an eighth for part of one."""
        beat = begin
        while beat < end and self.beats[beat] < opening - 0.01:
            whole = self.beats[beat + 1] <= opening + 0.01 if beat + 1 < len(self.beats) else False
            if whole:
                # Two whole beats at the start of a bar of four or more read as one half rest.
                if not self.compound and beat == begin and end - begin >= 4 and self.beats[beat + 2] <= opening + 0.01:
                    put(REST_HALF, self.beats[beat], treble)
                    beat += 2
                    continue
                put(REST_QUARTER, self.beats[beat], treble)
            else:
                span = self.beats[beat + 1] - self.beats[beat] if beat + 1 < len(self.beats) else 0.5
                fraction = (opening - self.beats[beat]) / max(span, 1e-3)
                put(REST_EIGHTH, self.beats[beat], treble)
                if fraction > 0.6:  # the first two of a triplet
                    put(REST_EIGHTH, self.beats[beat] + span / 3, treble)
            beat += 1

    def _tab_places(self):
        """{(chord time, midi): (string, fret)}, worked out once for the whole score."""
        state = (self._spacing_state(), tuple(sorted(self.tab_strings.items())), tuple(self.tab_tuning))
        if self._tab_memo is None or self._tab_memo[0] != state:
            chords = self._chords(-1e9, 1e9, everything=True)
            forced = [{note[2]: self.tab_strings[(round(note[0], 3), note[2])] for note in chord["notes"]
                       if (round(note[0], 3), note[2]) in self.tab_strings} for chord in chords]
            found = fingerings([[note[2] for note in chord["notes"]] for chord in chords], forced, self.tab_tuning)
            self._tab_memo = (state, {(chord["start"], midi): place for chord, places in zip(chords, found) for midi, place in places.items()})
        return self._tab_memo[1]

    def _draw_tab(self, p, infos, space):
        places = self._tab_places()
        font = QFont()
        font.setPixelSize(max(9, int(1.3 * space)))
        font.setBold(True)
        p.setFont(font)
        metrics = QFontMetricsF(font)
        self._tab_spots = []
        dragging = self._tab_drag
        for info in infos:
            for _position, _sign, note in info["placed"]:
                place = places.get((info["chord"]["start"], note[2]))
                if place is None:
                    continue
                moving = dragging is not None and dragging[0] is note
                if moving:  # shown where it would go, at that string's fret
                    place = (dragging[2], note[2] - self.tab_tuning[dragging[2] - 1])
                text = str(place[1])
                width = metrics.horizontalAdvance(text) + 2
                y = self._tab_top + (place[0] - 1) * space
                p.fillRect(QRectF(info["x"] - width / 2, y - 0.55 * space, width, 1.1 * space), PAPER)
                p.setPen(HIGHLIGHT if moving or self._sounding(note, info["chord"]["start"]) else INK)
                p.drawText(QPointF(info["x"] - width / 2 + 1, y + 0.42 * space), text)
                if not moving:
                    self._tab_spots.append((info["x"] - width / 2, y, width, note, place[0]))

    def _tab_at(self, x, y):
        """The tab number under the pointer: (note, string), or None."""
        space = 2 * self.STEP
        for nx, ny, width, note, string in reversed(self._tab_spots):
            if nx - 2 <= x <= nx + width + 2 and abs(y - ny) <= 0.6 * space:
                return note, string
        return None

    def _tab_target(self, y):
        """While dragging a tab number: the string it would move to, the nearest one the note can be played on."""
        note, string, _target, press_y = self._tab_drag
        wanted = string + round((y - press_y) / (2 * self.STEP))
        possible = strings_for(note[2], self.tab_tuning)
        return min(possible, key=lambda s: (abs(s - wanted), abs(s - string))) if possible else string

    def contextMenuEvent(self, event):
        # The window builds the menu: downbeat and beat corrections here, and Listen deeper with a selection.
        line = self._beat_line_at(event.pos().x())
        if line is not None:
            self.beatLineMenu.emit(line, event.globalPos())
            return
        self.contextRequested.emit(self._time_of(event.pos().x()), event.globalPos())

    def _note_at(self, x, y):
        """The note whose head is under the pointer, or None."""
        space = 2 * self.STEP
        for nx, ny, width, note in reversed(self._head_spots):
            if nx - 2 <= x <= nx + width + 2 and abs(y - ny) <= 0.7 * space:
                return note
        return None

    def _beat_line_x(self, index):
        """Where a beat's line is drawn: where a bar line on that beat would be."""
        x = self._x_of(self.beats[index] - 1e-4)
        if self.proportional:
            space = 2 * self.STEP
            x -= min(2.0 * space, 0.35 * self._beat_unit * self._frame()[2])
        return x

    def _beat_line_at(self, x):
        """Show beats: the beat whose line is under the pointer (within a few pixels), or None."""
        if not self.show_beat_lines or len(self.beats) < 2 or x < self.MARGIN:
            return None
        seconds = self._time_of(x)
        index = bisect.bisect_left(self.beats, seconds)
        best = None
        for candidate in (index - 2, index - 1, index, index + 1):
            if 0 <= candidate < len(self.beats):
                distance = abs(self._beat_line_x(candidate) - x)
                if distance <= 6 and (best is None or distance < best[0]):
                    best = (distance, candidate)
        return best[1] if best else None

    @staticmethod
    def _stem_up(positions, middle):
        """Standard stems: the note furthest from the middle line decides; on the middle line, down."""
        return max(positions, key=lambda position: abs(position - middle)) < middle

    def _sounding(self, note, written_start):
        """Whether a note is lit: from where it is written, so it lights exactly as it crosses the marker."""
        # At least long enough to be drawn lit: the screen updates about every 33 ms, sometimes slower.
        written_end = max(self._snap(note[1]), written_start + 0.15)
        return written_start <= self.playhead < written_end

    def _beam_groups(self, infos):
        """Runs of eighths or shorter on one staff, within one beat, to join with beams."""
        groups = []
        current = {}
        for info in infos:
            lane = (info["treble"], info.get("voice") == 2)  # each voice beams on its own
            run = current.get(lane, [])
            beamable = info["stem"] and info["flags"] >= 1 and info["beat"] is not None
            if beamable and run and run[-1]["beat"] == info["beat"]:
                run.append(info)
                continue
            if len(run) >= 2:
                groups.append(run)
            current[lane] = [info] if beamable else []
        groups += [run for run in current.values() if len(run) >= 2]
        return groups

    def _draw_stem(self, p, info, beam_y):
        """A stem, with flags unless it ends at a beam (``beam_y``)."""
        space = 2 * self.STEP
        head = self._head
        placed, treble, up, left = info["placed"], info["treble"], info["up"], info["left"]
        highest = self._y(placed[-1][0], treble)
        lowest = self._y(placed[0][0], treble)
        thickness = max(1.0, 0.12 * space)
        p.setPen(QPen(info["color"], thickness))
        if up:
            stem_x = left + head - thickness / 2
            tip = beam_y if beam_y is not None else min(highest - 3.5 * space, self._y(34 if treble else 22, treble))
            p.drawLine(QPointF(stem_x, lowest - 0.17 * space), QPointF(stem_x, tip))
        else:
            stem_x = left + thickness / 2
            tip = beam_y if beam_y is not None else max(lowest + 3.5 * space, self._y(34 if treble else 22, treble))
            p.drawLine(QPointF(stem_x, highest + 0.17 * space), QPointF(stem_x, tip))
        if info["flags"] and beam_y is None:
            p.setFont(self._font)
            p.setPen(info["color"])
            glyph = (FLAGS_UP if up else FLAGS_DOWN)[min(info["flags"], 2) - 1]
            p.drawText(QPointF(stem_x - thickness / 2, tip), glyph)

    def _beat_length(self, seconds):
        grid = self._grid_step(seconds)
        return grid[1] if grid else 60.0 / (self.bpm or 120.0)

    # ----- loops, like the waveform, but in whole beats ------------------------
    def _beat_start(self, seconds):
        """The start of the beat a time falls in; without a beat, the time itself."""
        if len(self.beats) < 2:
            return seconds
        return self.beats[max(0, bisect.bisect_right(self.beats, seconds + 1e-6) - 1)]

    def _beat_end(self, seconds):
        """The end of the beat a time falls in."""
        if len(self.beats) < 2:
            return seconds
        return self.beats[min(len(self.beats) - 1, bisect.bisect_right(self.beats, seconds + 1e-6))]

    def _whole_beats(self, one, other):
        """A selection from the start of the first beat touched to the end of the last."""
        low, high = sorted((one, other))
        return self._beat_start(low), self._beat_end(high)

    def _beat_index(self, seconds):
        return max(0, min(len(self.beats) - 1, bisect.bisect_right(self.beats, seconds + 1e-6) - 1))

    def _bar_starts(self):
        return sorted(i for i in self.bars if i < len(self.beats))

    def _per_bar(self):
        starts = self._bar_starts()
        gaps = [b - a for a, b in zip(starts, starts[1:])]
        return max(set(gaps), key=gaps.count) if gaps else 4

    def _selection(self, anchor, pointer):
        """What a drag from ``anchor`` to ``pointer`` selects: whole beats, or with Select full measures a whole number
        of measures counted from the anchor's beat."""
        if not (self.full_measures and len(self.beats) >= 2):
            return self._whole_beats(anchor, pointer)
        first, last = measures_span(len(self.beats), self._bar_starts(), self._beat_index(anchor),
                                    self._beat_index(pointer), self._per_bar())
        if last <= first:
            return self._whole_beats(anchor, pointer)
        return self.beats[first], self.beats[last]

    def _edge_x(self, seconds):
        """Where a selection edge is drawn: on the bar line at the start of a bar, else just before the beat's first note."""
        # Within 20 ms of a bar's first beat counts as on it, so a selection of whole bars fills bar line to bar line
        # (owner, 17 Dec 2026: a sliver of white was left; the times coming back from the player were a hair off).
        index = bisect.bisect_left(self.beats, seconds - 0.02)
        if self.beats and index < len(self.beats) and abs(self.beats[index] - seconds) < 0.02 and index in self.bars:
            space = 2 * self.STEP
            scale = self._frame()[2]
            return self._x_of(self.beats[index] - 1e-4) - (min(2.0 * space, 0.35 * self._beat_unit * scale) if self.proportional else 0)
        return self._x_of(seconds) - self._beat_margin()

    def _click_time(self, x):
        """The moment a click or drag is at, by beat as drawn: from a beat's bar line (or its edge, just before its
        first note) on, it's that beat. By time alone, a click just after a bar line was still the beat before, as
        the bar line is drawn a little before the first note (owner, 19 Nov: "it selects the previous beat")."""
        seconds = self._time_of(x)
        if len(self.beats) >= 2:
            following = bisect.bisect_right(self.beats, seconds)
            if following < len(self.beats) and x >= self._edge_x(self.beats[following]) - 0.5:
                return self.beats[following]
        return seconds

    def _bar_around(self, seconds):
        """The whole bar holding this moment, bar line to bar line; a pickup counts as a full bar before the first."""
        bars = sorted(self.beats[i] for i in self.bars if i < len(self.beats))
        if len(self.beats) < 2 or not bars:
            return None
        index = bisect.bisect_right(bars, seconds) - 1
        if index < 0:  # the pickup
            gap = (bars[1] - bars[0]) if len(bars) > 1 else 4 * (self.beats[1] - self.beats[0])
            return max(0.0, bars[0] - gap), bars[0]
        end = bars[index + 1] if index + 1 < len(bars) else self._beat_end(self.beats[-1])
        return bars[index], end

    def _extend_loop(self, time_at):
        """The selection grows to take in the beat at this moment, from whichever end."""
        self._drag = None
        new = self._whole_beats(min(self.loop[0], time_at), max(self.loop[1] - 1e-3, time_at))
        self.loopCleared.emit()
        self.loopDragged.emit(*new)
        self.update()

    def _section_marker_at(self, x, y):
        """A section marker under the pointer in the band along the top (within 7 px), as the waveform's marker
        index, or None. They can be dragged here as on the waveform (owner, 1 Dec 2026)."""
        if self.section_source is None or y > self.SECTION_BAND + 4:
            return None
        near = [(abs(self._x_of(t) - x), t) for t in self.section_source.section_times()]
        near = [pair for pair in near if pair[0] <= 7]
        if not near:
            return None
        return self.section_source.section_marker_index(min(near)[1], 1e-6)

    def mouseDoubleClickEvent(self, event):
        """Double-click selects the whole bar, the pickup bar included."""
        if event.button() != Qt.MouseButton.LeftButton:
            return
        bar = self._bar_around(self._click_time(event.position().x()))
        if bar is not None:
            self._drag = None
            self.loopCleared.emit()
            self.loopDragged.emit(*bar)
            self.update()

    def _beat_margin(self):
        """The highlight begins just before a beat, so the note on it is inside."""
        return 0.75 * self._head if len(self.beats) >= 2 and not self.extended else 0.0

    def _target(self, x):
        start, end = self.loop
        if start is None or end is None:
            return None
        if abs(x - self._x_of(start)) <= 7:
            return "start"
        if abs(x - self._x_of(end)) <= 7:
            return "end"
        return "move" if self._x_of(start) < x < self._x_of(end) else None

    picking = None  # a function given a time: the next left click picks a bar (iReal Pro placement, owner 3 Dec 2026)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        x = event.position().x()
        if self.picking is not None:
            self._picked_press = True
            self.picking(self._click_time(x))
            return
        self._picked_press = False
        marker = self._section_marker_at(x, event.position().y())
        if marker is not None:
            self._drag = ("marker", marker, x, self.section_source._markers[marker][0])
            self.section_source.begin_marker_drag(marker)
            self.setCursor(Qt.CursorShape.SizeHorCursor)
            return
        if event.position().y() <= self.SECTION_BAND and self.section_source is not None:
            if self.section_source.section_clicked(self._time_of(x), event.modifiers()):
                return
        if self.tab_mode and not self.percussion:
            on_tab = self._tab_at(x, event.position().y())
            if on_tab is not None:
                # Grab a tab number and pull it up or down: the same note on another string (owner, 20 Nov).
                self._tab_drag = (on_tab[0], on_tab[1], on_tab[1], event.position().y())
                self._drag = ("tab",)
                self.setCursor(Qt.CursorShape.SizeVerCursor)
                self.update()
                return
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if shift and self.loop[0] is not None and len(self.beats) >= 2:
            # Shift+click grows the selection to take in this beat, wherever it lands: on a note head or a beat line
            # too (owner, 1 Dec 2026: "shift click is not adding to an already existing selection").
            self._extend_loop(self._click_time(x))
            return
        if not getattr(self, "_playing", False):
            hit = self._note_at(x, event.position().y())
            ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier) or (shift and bool(self.selected_notes))
            if hit is not None:
                # Paused: a click on a note turns it red (Ctrl+click adds more), ready to delete with a right-click.
                spot = (round(hit[0], 3), hit[2])
                if ctrl:
                    self.selected_notes ^= {spot}
                else:
                    self.selected_notes = {spot}
                    # A click in or out of a selection ends it, on a note too (owner, 28 Nov).
                    if self.loop[0] is not None:
                        self.loopCleared.emit()
                self._drag = None
                self.notesSelected.emit()
                self.update()
                return
            if self.selected_notes and not ctrl:
                self.selected_notes = set()
                self.notesSelected.emit()
                self.update()
        line = self._beat_line_at(x)
        if line is not None:
            self._drag = ("beatline", line, x)
            self._beat_line_drag = (line, x)
            self.update()
            return
        target = self._target(x)
        time_at = self._click_time(x)
        extend = event.modifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier)
        if extend and self.loop[0] is not None and len(self.beats) >= 2:
            # Ctrl+click: the selection grows to take in this beat, from whichever end, as Shift does.
            self._extend_loop(time_at)
            return
        self._drag_frame, self._edge_ticks = self._frame(), 0  # the view as it is now, held until the button is let go
        if target in ("start", "end"):
            self._drag = (target,)
        elif target == "move":
            self._drag = ("move", x, time_at, self.loop[0], self.loop[1], False)
        else:
            # With a beat, the beat under the click lights up straight away: a click selects it, a drag carries on from it.
            self._drag = ("new", time_at, time_at if len(self.beats) >= 2 else None, x)
            self.update()

    def mouseMoveEvent(self, event):
        x = event.position().x()
        if self._drag and self._drag[0] == "tab":
            note, string, _old, press_y = self._tab_drag
            self._tab_drag = (note, string, self._tab_target(event.position().y()), press_y)
            self.update()
            return
        if self._drag and self._drag[0] == "beatline":
            self._beat_line_drag = (self._drag[1], x)
            self.update()
            return
        if self._drag and self._drag[0] == "marker":
            self.section_source.marker_drag_to(self._time_of(x))
            self.update()
            return
        if not self._drag:
            if self._section_marker_at(x, event.position().y()) is not None:
                self.setCursor(Qt.CursorShape.SizeHorCursor)
                return
            if self.tab_mode and self._tab_at(x, event.position().y()) is not None:
                self.setCursor(Qt.CursorShape.SizeVerCursor)
                return
            if self._beat_line_at(x) is not None:
                self.setCursor(Qt.CursorShape.SizeHorCursor)
                return
            target = self._target(x)
            self.setCursor(Qt.CursorShape.SizeHorCursor if target in ("start", "end")
                           else Qt.CursorShape.OpenHandCursor if target == "move" else Qt.CursorShape.ArrowCursor)
            return
        self._drag_x = x
        self._edge_scrolling = self._drag[0] in ("new", "start", "end") and self._at_edge(x)
        if self._edge_scrolling and not self._drag_timer.isActive():
            self._drag_timer.start()
        self._apply_drag(x)

    def _at_edge(self, x):
        return x < self.MARGIN + 10 or x > self.width() - 10

    def _drag_tick(self):
        """The pointer is resting at an edge of the score: carry on scrolling and extending the selection."""
        if not self._drag or self._drag[0] not in ("new", "start", "end") or not self._at_edge(self._drag_x):
            self._drag_timer.stop()
            self._edge_scrolling = False
            return
        direction = -1 if self._drag_x < self.MARGIN + 10 else 1
        held = getattr(self, "_drag_frame", None)
        if held is not None:
            # The held view steps a measure at a time at a steady, medium pace (owner, 17 Dec 2026: "it should go at a
            # medium pace selecting measure by measure"), rather than gliding on with the pointer at the edge.
            self._edge_ticks = getattr(self, "_edge_ticks", 0) + 1
            if self._edge_ticks % self.EDGE_STEP_TICKS != 1:
                return
            bar = self._bar_around(held[0])
            step = (bar[1] - bar[0]) if bar else 2.0
            self._drag_frame = (max(0.0, held[0] + direction * step), held[1], held[2])
            self.view_time = max(0.0, self.view_time + direction * step)
            self._frame_memo = None
            self._apply_drag(self._drag_x)
            self.viewMoved.emit()
            return
        self.view_time = max(0.0, self.view_time + direction * 16.0 / max(1.0, self.pixels_per_second))
        self._frame_memo = None
        self._apply_drag(self._drag_x)
        self.viewMoved.emit()

    def _apply_drag(self, x):
        time_at = self._click_time(x)
        kind = self._drag[0]
        if kind == "start" and self.full_measures and len(self.beats) >= 2:
            # By whole measures, counted back from the selection's end (owner, 17 Dec 2026: measure by measure).
            self.loop = (min(self._selection(self.loop[1] - 1e-3, time_at)[0], self.loop[1] - 0.05), self.loop[1])
        elif kind == "end" and self.full_measures and len(self.beats) >= 2:
            self.loop = (self.loop[0], max(self._selection(self.loop[0], time_at)[1], self.loop[0] + 0.05))
        elif kind == "start":
            self.loop = (min(self._beat_start(time_at), self.loop[1] - 0.05), self.loop[1])
        elif kind == "end":
            self.loop = (self.loop[0], max(self._beat_end(time_at), self.loop[0] + 0.05))
        elif kind == "move":
            _kind, press_x, press_time, start, end, moved = self._drag
            if moved or abs(x - press_x) >= 4:
                if len(self.beats) >= 2:
                    # The selection moves by whole beats on the score.
                    first = bisect.bisect_left(self.beats, start - 1e-3)
                    last = bisect.bisect_left(self.beats, end - 1e-3)
                    shift = bisect.bisect_right(self.beats, time_at) - bisect.bisect_right(self.beats, press_time)
                    shift = max(-first, min(shift, len(self.beats) - 1 - last))
                    self.loop = (self.beats[first + shift], self.beats[last + shift] if last + shift < len(self.beats) else end)
                else:
                    begin = max(0.0, start + time_at - press_time)
                    self.loop = (begin, begin + end - start)
                self._drag = ("move", press_x, press_time, start, end, True)
        elif kind == "new":
            self._drag = ("new", self._drag[1], time_at, self._drag[3])
        if kind in ("start", "end", "move") and self.loop[0] is not None:
            self.loopPreview.emit(kind, *self.loop)
        self.update()

    def mouseReleaseEvent(self, event):
        if getattr(self, "_picked_press", False):
            self._picked_press = False
            return
        if event.button() != Qt.MouseButton.LeftButton or not self._drag:
            return
        drag, self._drag = self._drag, None
        self._drag_frame = None
        self._edge_scrolling = False
        kind = drag[0]
        if kind == "marker":
            self.setCursor(Qt.CursorShape.ArrowCursor)
            if abs(event.position().x() - drag[2]) >= 3:
                self.section_source.end_marker_drag()
            else:
                # A click on a marker without moving it: it stays put, and the click does what a click on the band
                # just after it does (loops the section it starts).
                self.section_source.marker_drag_to(drag[3])
                self.section_source._marker_drag = None
                self.section_source._marker_edges = []
                self.section_source.section_clicked(drag[3] + 1e-3, event.modifiers())
            self.update()
            return
        if kind == "tab":
            note, string, target, _press_y = self._tab_drag
            self._tab_drag = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            if target != string:
                self.tab_strings[(round(note[0], 3), note[2])] = target
                self.tabStringChosen.emit(float(note[0]), int(note[2]), int(target))
            elif self.loop[0] is not None:
                self.loopCleared.emit()  # a click on a tab number, not a drag: it ends a selection like any click
            self.update()
            return
        if kind == "beatline":
            self._beat_line_drag = None
            x = event.position().x()
            if abs(x - drag[2]) >= 3:
                # Where the line was let go, in the music's time (the line sits a little before its beat's notes).
                self.beatLineMoved.emit(drag[1], self.beats[drag[1]] + self._time_of(x) - self._time_of(drag[2]))
            self.update()
            return
        if kind in ("start", "end"):
            self.loopAdjusted.emit(*self.loop)
        elif kind == "move":
            if drag[5]:
                self.loopAdjusted.emit(*self.loop)
            else:
                self.loopCleared.emit()
                self.seekRequested.emit(drag[2])
        else:
            # A click plays from there (owner, 14 Nov); only a drag makes a loop, in whole beats. A click on one beat
            # can also repeat that beat at half speed (2.10.74, the window decides): beatPicked goes first, while the
            # score still shows what it did, so the beat can stay where it is on screen.
            dragged = abs(event.position().x() - drag[3]) >= 6
            if not dragged and len(self.beats) >= 2:
                self.beatPicked.emit(self._beat_start(drag[1]), self._beat_end(drag[1]))
            self.loopCleared.emit()
            if dragged and drag[2] is not None:
                self.loopDragged.emit(*self._selection(drag[1], drag[2]))
            else:
                self.seekRequested.emit(self._beat_start(drag[1]) if len(self.beats) >= 2 else drag[1])
                if len(self.beats) >= 2:
                    self.beatClicked.emit(self._beat_start(drag[1]), self._beat_end(drag[1]))
        self.update()


class PartStaves(QScrollArea):
    """One staff per instrument that is turned on, all moving together."""

    def __init__(self, main_staff):
        super().__init__()
        self.main_staff = main_staff
        self.sheets = {}
        self.holder = QWidget()
        self.column = QVBoxLayout(self.holder)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(0)
        self.setWidget(self.holder)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def set_playhead(self, seconds, playing):
        self.main_staff.set_playhead(seconds, playing)
        for sheet in self.sheets.values():
            sheet.set_playhead(seconds, playing)


class NotesPanel(QWidget):
    """The note guess view with its filters, tuning, MIDI output, and status."""
    tabStringChosen = Signal(object, float, int, int)  # a tab number moved: (part or None, start, midi as shown, string)
    hipHopChanged = Signal(bool)  # Notation options > Hip hop: notate the rap from the split vocals (owner, 17 Nov)
    retuneRequested = Signal(float)  # cents to play the track at A = 440
    seekRequested = Signal(float)
    playPauseRequested = Signal()
    filesDropped = Signal(list)
    hideRequested = Signal()
    listeningChanged = Signal()
    busyChanged = Signal(bool)  # something slow is starting (True) or done (False)
    fullScoreRequested = Signal()
    partStaffChosen = Signal(object, object)  # Clefs or Written chosen in Staff options: (clef kind or None, octave or None)
    irealRelocateRequested = Signal()  # Notation options > Relocate iReal Pro chart (owner, 2 Dec 2026)
    irealDeleteRequested = Signal()  # Notation options > Delete iReal Pro chart
    irealKeyRequested = Signal()  # Notation options > Chart key (owner, 4 Dec 2026)
    barLinesChosen = Signal(bool)
    meterChosen = Signal(int, bool)  # beats in a bar, and whether it's 6/8 and friends
    mixerRequested = Signal()
    drumsRequested = Signal()  # the Drums button: bring the drum panel back
    smartRequested = Signal(bool)  # the smart filter turned on or off
    filtersChanged = Signal()  # the split parts' staves follow the same filters
    _notesWorkedOut = Signal(int, object)  # from the note-filtering thread: (generation, result)

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.events = []
        self.notes = []
        self.transpose = 0
        self.reference_cents = 0.0
        self.classical = False  # Analyze > Classical: notes written as a score writes them (classical_tidy)
        self.manual_reference = None
        self.title = "notes"
        self.selection = None
        # How far in the score is shown: under 1 fits more music, so it scrolls more slowly.
        self.score_zoom = self.settings.value("notes/score_zoom", 0.55, type=float)
        self.setAcceptDrops(True)
        self.setMinimumSize(200, 120)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(2)
        # Wraps onto a second row in a narrow window (owner, 16 Nov), instead of pushing the window wider than the screen.
        row = self.tool_row = FlowLayout(spacing=6, row_spacing=3)
        self.btn_piano = QPushButton("Piano")
        self.btn_staff = QPushButton("Staff")
        self.btn_micro = QPushButton("Microtonal")
        self.btn_micro.setToolTip("Microtonal mode: the pitch you hear as a line on a tall staff with quarter tones, "
                                  "for voice, speech, bird song, melisma and microtonal music")
        for button in (self.btn_piano, self.btn_staff, self.btn_micro):
            button.setCheckable(True)
        self.btn_piano.setChecked(True)
        self.btn_piano.clicked.connect(lambda: self._show_view(0))
        self.btn_staff.clicked.connect(lambda: self._show_view(1))
        self.btn_micro.clicked.connect(lambda: self._show_view(2))
        filters = QToolButton()
        filters.setText("Filters ▾")
        filters.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        filters.setMenu(self._build_filter_menu(filters))
        tuning = QToolButton()
        tuning.setText("Tuning ▾")
        tuning.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        tuning.setMenu(self._build_tuning_menu(tuning))
        staff_options = QToolButton()
        staff_options.setText("Notation options ▾")
        staff_options.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        staff_options.setMenu(self._build_staff_menu(staff_options))
        self.staff_options = staff_options
        # The unusual modes, right of Notation options (owner, 18 Nov): Hip hop, Microtonal and Speech mode.
        advanced = QToolButton()
        advanced.setText("Advanced ▾")
        advanced.setToolTip("Special modes: Hip hop, Microtonal and Speech")
        advanced.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        advanced.setMenu(self._build_advanced_menu(advanced))
        self.advanced = advanced
        self.btn_micro.setVisible(False)  # Microtonal mode is in Advanced now
        export = QPushButton("Export…")
        export.setToolTip("Save the notes as MusicXML, MIDI or a printable PDF")
        export.clicked.connect(self._export_dialog)
        self.status = ElideLabel("")  # shortens with "…" in a narrow window
        hide = QPushButton("▾ Hide")
        hide.setToolTip("Hide this panel. Note finding keeps going. The Show Notes button brings it back.")
        hide.clicked.connect(self.hideRequested)
        # Which instrument to notate: one part is separated from the rest first, for the best results.
        self.part = QComboBox()
        for label, part in (("Whole recording", "whole"), ("Guitar, keys and others", "other"), ("Bass", "bass"), ("Vocals", "vocals")):
            self.part.addItem(label, part)
        self.part.setToolTip("Notate one instrument. Its part is separated from the recording first (best quality), "
                             "which takes a few minutes the first time.")
        # Deleted from view (owner, 14 Nov): the main score is always the whole recording; the mixer shows each instrument's own staff.
        self.part.setVisible(False)
        zoom_out = QToolButton()
        zoom_out.setText("\u2212")
        zoom_out.setToolTip("Zoom out: more of the score fits, and it scrolls more slowly")
        zoom_out.clicked.connect(lambda: self._zoom_score(1 / 1.4))
        zoom_in = QToolButton()
        zoom_in.setText("+")
        zoom_in.setToolTip("Zoom in on the score")
        zoom_in.clicked.connect(lambda: self._zoom_score(1.4))
        self.zoom_buttons = (zoom_out, zoom_in)
        full_score = QPushButton("Full score…")
        full_score.setToolTip("Every split instrument on its own staff, lined up bar by bar, to view and print. "
                              "Needs a beat. Splits the track and finds each part's notes first, which can take a while.")
        full_score.clicked.connect(self.fullScoreRequested)
        self.instrument = QComboBox()
        self.instrument.addItem("Any instrument", None)
        for family, members in FAMILIES:
            self.instrument.addItem(family, "")
            header = self.instrument.model().item(self.instrument.count() - 1)
            header.setEnabled(False)
            font = header.font()
            font.setBold(True)
            header.setFont(font)
            for member in members:
                self.instrument.addItem("   " + member.name, member.name)
        self.instrument.setToolTip("Every note is found for every instrument; choosing one only hides notes it can't play (options in Staff options)")
        self.instrument.currentIndexChanged.connect(self._instrument_changed)
        # Instruments are named in Analyze and in the mixer now (owner, 11 Nov); the box stays for older settings but isn't shown.
        self.instrument.setVisible(False)
        # The key the score is written in for a transposing instrument (Set instrument, owner 17 Nov); saved with the track.
        self.score_key = QComboBox()
        self.score_key.addItem("Concert pitch", None)
        for name in KEYED:
            self.score_key.addItem(name, name)
        self.score_key.setVisible(False)
        self.score_key.currentIndexChanged.connect(self._apply_staff_options)
        self.part_keys = {}  # split part: the key it's written in (Set instrument on its staff)
        self.show_beats_box = QCheckBox("Show beats")
        self.show_beats_box.setToolTip("A line on every beat over the score. Drag a line to move that beat; right-click one to set it as beat 1. "
                                       "Beat 1s from there on are solid; drag one to correct the beat between.")
        self.show_beats_box.setChecked(self.settings.value("notes/show_beats", False, type=bool))
        self.show_beats_box.toggled.connect(self._show_beats_toggled)
        # Which chord symbols show, beside Show beats (owner, 25 Nov: a check box for "Slowdreamer Chords" and one for
        # "Irealpro chords": show the one picked; both: SlowDreamer's in red). They set Chord symbols and Chords: in
        # Notation options, and follow them.
        self.found_chords_box = QCheckBox("SlowDreamer chords")
        self.found_chords_box.setToolTip("The chords SlowDreamer found in the recording (in red when the iReal Pro chart's show too)")
        self.ireal_chords_box = QCheckBox("iReal Pro chords")
        self.ireal_chords_box.setToolTip("The chords of the iReal Pro chart placed on this track (Tools > Add an iReal Pro Chart…), in blue")
        self._sync_chord_boxes()
        self.found_chords_box.toggled.connect(self._chord_boxes_changed)
        self.ireal_chords_box.toggled.connect(self._chord_boxes_changed)
        self.chords.toggled.connect(self._sync_chord_boxes)
        self.chord_source.currentIndexChanged.connect(self._sync_chord_boxes)
        # One above the other in one spot (owner, 25 Nov: "need to be above and below each other in the same area").
        self.chord_boxes = QWidget()
        stacked = QVBoxLayout(self.chord_boxes)
        stacked.setContentsMargins(0, 0, 0, 0)
        stacked.setSpacing(0)
        stacked.addWidget(self.ireal_chords_box)
        stacked.addWidget(self.found_chords_box)
        self.drums_back = QPushButton("Drums")
        self.drums_back.setToolTip("Show the drum panel again")
        self.drums_back.clicked.connect(self.drumsRequested)
        self.drums_back.setVisible(False)
        for widget in (self.btn_piano, self.btn_staff, self.btn_micro, zoom_out, zoom_in, self.quantize, self.subdivision, self.part, self.instrument, tuning, filters,
                       staff_options, advanced, export, full_score, self.show_beats_box, self.chord_boxes, self.drums_back):
            row.addWidget(widget)
        row.addWidget(tool_group(self.status, hide), spread=True)  # at the right
        tools = QWidget()  # its own widget, so the row's wrapped height is kept
        tools.setLayout(row)
        layout.addWidget(tools)
        self.stack = QStackedWidget()
        self.piano = FallingNotesWidget()
        self.staff = StaffWidget()
        self.staff.zoomRequested.connect(self._zoom_score)
        self.staff.tabStringChosen.connect(lambda start, midi, string: self.tabStringChosen.emit(None, start, midi, string))
        self.tab_strings = []  # [start, midi, part, string] for this track (midi without the transpose on the main score)
        self.staff.show_beat_lines = self.show_beats_box.isChecked()
        self.piano.noteClicked.connect(self.seekRequested)
        self.staff.seekRequested.connect(self.seekRequested)
        self.stack.addWidget(self.piano)
        self.stack.addWidget(self.staff)
        score_row = QHBoxLayout()
        score_row.setContentsMargins(0, 0, 0, 0)
        score_row.setSpacing(0)
        # The score in a frame that scrolls up and down when it is given more height than the panel has: in the Trainer
        # the score keeps a readable size, with a scroll bar at its side (owner, 25 Nov: "a slider on the side of the
        # score in the trainer to move the score up and down if it's cut off").
        self.score_frame = QScrollArea()
        self.score_frame.setWidgetResizable(True)
        self.score_frame.setFrameShape(QFrame.Shape.NoFrame)
        self.score_frame.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.score_frame.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.score_frame.verticalScrollBar().setToolTip("Move the score up and down")
        self.score_frame.setWidget(self.stack)
        score_row.addWidget(self.score_frame, 1)
        from src.ui.widgets import MixerSwitch
        self.mixer_bar = MixerSwitch()  # a blue switch, like an iPod's (owner, 17 Nov), instead of the arrow bar
        self.mixer_bar.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.mixer_bar.clicked.connect(self.mixerRequested)
        score_row.addWidget(self.mixer_bar)
        layout.addLayout(score_row, 1)
        self.score_scroll = QScrollBar(Qt.Orientation.Horizontal)
        self.score_scroll.setToolTip("While paused, drag to move through the score")
        # Its blue-on-grey look is the app's own for every scroll bar (widgets.SCROLLBAR_STYLE, owner 14-15 Nov).
        self.score_scroll.setPageStep(100)
        self.score_scroll.valueChanged.connect(self._score_scrolled)
        self.score_scroll.sliderPressed.connect(lambda: setattr(self, "_scroll_last", self.score_scroll.value()))
        self.score_scroll.sliderReleased.connect(self._scroll_released)
        layout.addWidget(self.score_scroll)
        self.staff.viewMoved.connect(self._sync_scroll)
        # Space is the window's own shortcut: a second one here made Qt take turns between them, so every
        # other press did nothing (owner, 15 Nov).
        self._write_for = None  # a transposing instrument to write exports for
        self._guitar_listening = self._finder()
        self.staff.proportional = True
        self.part_area = PartStaves(self.staff)
        self.stack.addWidget(self.part_area)
        # While the notes are still being found, this instead of a half-written score (owner, 15 Nov: "don't show
        # notes until the find notes is done. Don't show the staff. It's just distracting").
        self.waiting_page = QLabel()
        self.waiting_page.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.waiting_page.setWordWrap(True)
        self.waiting_page.setStyleSheet("color: #6c7086; font-size: 16px; padding: 20px;")
        self.stack.addWidget(self.waiting_page)
        from src.ui.pitch_view import PitchPage
        self.pitch_page = PitchPage(self.settings)
        self.pitch_page.set_clef(self.clef_box.currentData())
        self.pitch_page.seekRequested.connect(self.seekRequested)
        self.pitch_page.beat_bars = lambda: sorted(self.staff.beats[i] for i in self.staff.bars if i < len(self.staff.beats)) if self.staff.beats else []
        self.stack.addWidget(self.pitch_page)
        for box in (self.pitch_page.notes_box, self.pitch_page.speech_box):
            box.toggled.connect(self._sync_speech_mode)
        self._sync_speech_mode()
        self._waiting_text = None
        self._parts_waiting = False  # instruments split, none of their notes all found yet
        self._view_index = 0
        self._apply_staff_options()
        self._apply_marks()
        self._show_view(self.settings.value("notes/view", 1, type=int))  # the score unless the piano roll was chosen

    # ----- menus ------------------------------------------------------------
    def _menu_with(self, parent, holder):
        menu = QMenu(parent)
        action = QWidgetAction(menu)
        action.setDefaultWidget(holder)
        menu.addAction(action)
        return menu

    def _build_advanced_menu(self, parent):
        """Advanced (owner, 18 Nov): the special modes as ticks."""
        holder = QWidget()
        column = QVBoxLayout(holder)
        self.hip_hop = QCheckBox("Hip hop mode: notate the rap")
        self.hip_hop.setToolTip("The vocals are split from the beat, and each syllable of the rap (or speech) is written on "
                                "the nearest note, on the beat and in bars like any other part. Turn off for the usual notes.")
        self.hip_hop.toggled.connect(self._hip_hop_toggled)
        self.micro_mode = QCheckBox("Microtonal mode")
        self.micro_mode.setToolTip(self.btn_micro.toolTip())
        self.micro_mode.toggled.connect(self._micro_mode_toggled)
        self.speech_mode = QCheckBox("Speech mode (Microtonal, a note a syllable)")
        self.speech_mode.setToolTip("Microtonal mode with its notes on, one a syllable at the syllable's middle pitch")
        self.speech_mode.toggled.connect(self._speech_mode_toggled)
        for box in (self.hip_hop, self.micro_mode, self.speech_mode):
            column.addWidget(box)
        return self._menu_with(parent, holder)

    def _micro_mode_toggled(self, on):
        if on and self._view_index != 2:
            self._show_view(2)
        elif not on and self._view_index == 2:
            self._show_view(1)

    def _speech_mode_toggled(self, on):
        page = self.pitch_page
        if on:
            page.notes_box.setChecked(True)
            page.speech_box.setChecked(True)
            self.micro_mode.setChecked(True)
        else:
            page.speech_box.setChecked(False)

    def _sync_speech_mode(self, *_args):
        page = self.pitch_page
        self.speech_mode.blockSignals(True)
        self.speech_mode.setChecked(page.notes_box.isChecked() and page.speech_box.isChecked())
        self.speech_mode.blockSignals(False)

    def _build_filter_menu(self, parent):
        """Filters: which of the found notes are kept, and how the notes are found. Each filter works on its own
        and all start off, so every note found shows (owner, 14 Nov: no "Use filters" switch)."""
        holder = QWidget()
        form = QFormLayout(holder)
        # Kept for the filtering code underneath: always on now; the filters below decide.
        self.filters_on = QCheckBox()
        self.filters_on.setChecked(True)
        self.filters_on.setVisible(False)
        self.lowest, self.highest = QSpinBox(), QSpinBox()  # the note-name boxes below set the range now
        for box, value in ((self.lowest, LOW), (self.highest, HIGH)):
            box.setRange(LOW, HIGH)
            box.setValue(value)
            box.setVisible(False)
        heading = QLabel("<b>Which notes to show</b>")
        form.addRow(heading)
        # Stored as the old "sensitivity" (100 = hide nothing), shown the other way round.
        self.sensitivity = QSlider(Qt.Orientation.Horizontal)
        self.sensitivity.setRange(0, 100)
        self.sensitivity.setValue(100)
        self.sensitivity.setVisible(False)
        self.hide_doubtful = QSlider(Qt.Orientation.Horizontal)
        self.hide_doubtful.setRange(0, 100)
        self.hide_doubtful.setValue(100 - self.settings.value("notes/sensitivity2", 100, type=int))
        self.hide_doubtful.setToolTip("Off at the far left: every note found shows. Further right hides quiet and doubtful notes.")
        self.hide_doubtful.valueChanged.connect(lambda v: self.sensitivity.setValue(100 - v))
        self.sensitivity.setValue(100 - self.hide_doubtful.value())
        self.sensitivity.valueChanged.connect(self._filters_changed)
        form.addRow("Hide quiet and doubtful notes", self.hide_doubtful)
        self.ignore_low, self.ignore_high = QComboBox(), QComboBox()
        for box, off in ((self.ignore_low, "Nothing"), (self.ignore_high, "Nothing")):
            box.addItem(off, None)
            for midi in range(24, 109):
                landmark = LANDMARKS.get(midi)
                box.addItem(f"{midi_name(midi)}   ({landmark})" if landmark else midi_name(midi), midi)
        self.ignore_low.setCurrentIndex(max(0, self.ignore_low.findData(self.settings.value("notes/ignore_low", -1, type=int))))
        self.ignore_high.setCurrentIndex(max(0, self.ignore_high.findData(self.settings.value("notes/ignore_high", -1, type=int))))
        self.ignore_low.currentIndexChanged.connect(self._range_changed)
        self.ignore_high.currentIndexChanged.connect(self._range_changed)
        form.addRow("Ignore notes lower than", self.ignore_low)
        form.addRow("Ignore notes higher than", self.ignore_high)
        self.min_length = QSpinBox()
        self.min_length.setRange(0, 1000)
        self.min_length.setSingleStep(10)
        self.min_length.setSuffix(" ms")
        self.min_length.setValue(self.settings.value("notes/min_length", 0, type=int))
        self.min_length.valueChanged.connect(self._filters_changed)
        form.addRow("Ignore notes shorter than", self.min_length)
        self.octaves = QCheckBox("Hide octave doubling (a note an octave above a louder one)")
        self.octaves.setChecked(self.settings.value("notes/octaves2", False, type=bool))
        self.octaves.toggled.connect(self._filters_changed)
        form.addRow(self.octaves)
        self.unlikely = QCheckBox("Leave out unlikely notes (a far-off note sounding with a normal one)")
        self.unlikely.setChecked(False)
        self.unlikely.toggled.connect(self._instrument_changed)
        form.addRow(self.unlikely)
        # The instrument box is hidden now (instruments are named in Analyze and the mixer), so this stays off.
        self.in_range = QCheckBox("Leave out notes the chosen instrument can't play")
        self.in_range.setChecked(False)
        self.in_range.setVisible(False)
        self.in_range.toggled.connect(self._instrument_changed)
        self.speech = QCheckBox("Ignore spoken voice (may also hide some singing)")
        self.speech.setChecked(self.settings.value("notes/ignore_speech", False, type=bool))
        self.speech.toggled.connect(self._filters_changed)
        form.addRow(self.speech)
        self.smart = QCheckBox("Smart filter (slower): hide notes that don't survive altered copies of the recording")
        self.smart.setToolTip("Finds the notes again on a low-passed, a compressed and a pitch-shifted copy, and hides notes "
                              "not heard in all of them (often overtones). Takes about three times as long as finding the notes; "
                              "the result is saved with the track.")
        self.smart.setChecked(False)
        self.smart.toggled.connect(self._smart_toggled)
        form.addRow(self.smart)
        form.addRow(QLabel("Percussion is always ignored."))
        form.addRow(QLabel("<b>How the notes are found</b>"))
        self.slow_motion = QCheckBox("Listen in slow motion (catches fast notes; slower still for fast tempos)")
        self.slow_motion.setChecked(self.settings.value("notes/slow_motion", True, type=bool))
        self.slow_motion.toggled.connect(lambda on: (self.settings.setValue("notes/slow_motion", on), self.listeningChanged.emit()))
        form.addRow(self.slow_motion)
        self.guitar_finder = QCheckBox("Use the note finder trained on solo guitar")
        self.guitar_finder.setToolTip("Hears strummed chords far better, but only on guitar alone or a split guitar part: it misses other instruments.")
        self.guitar_finder.setChecked(False)
        self.guitar_finder.toggled.connect(self._guitar_finder_changed)
        form.addRow(self.guitar_finder)
        self.jazz_finder = QCheckBox("Use the note finder trained on jazz solos")
        self.jazz_finder.setToolTip("Hears a jazz solo (sax, trumpet, guitar and the like) in the full band: on solos it never learned from it "
                                    "found more of the notes with far fewer false ones. Not for chords or a whole band's parts.")
        self.jazz_finder.setChecked(False)
        self.jazz_finder.toggled.connect(self._jazz_finder_changed)
        form.addRow(self.jazz_finder)
        self.jazz_finder2 = QCheckBox("Use the horn note finder (test)")
        # Called the horn finder from 1 Dec 2026 (owner): it hardly hears guitar (Kurt Rosenwinkel's "Peace": 6-18 notes in
        # 12 s where the Jazz finder found 45-70), as the solos it learned from left guitar comping unwritten.
        self.jazz_finder2.setToolTip("Trained on horn solos (sax, trumpet) in the full band: on those it found more of the notes than the "
                                     "Jazz finder (87% against 82%). It misses guitar: use the Jazz or Guitar finder for a guitar solo.")
        self.jazz_finder2.setChecked(False)
        self.jazz_finder2.toggled.connect(self._jazz_finder2_changed)
        form.addRow(self.jazz_finder2)
        deeper = QPushButton("Listen deeper in the selection")
        deeper.setToolTip("Listens to the selected passage more slowly and carefully, to catch notes it missed. May add a few wrong ones.")
        deeper.setAutoDefault(False)
        deeper.clicked.connect(lambda: self.staff.listenDeeperRequested.emit())
        form.addRow(deeper)
        again = QPushButton("Find the notes again")
        again.setToolTip("Starts note finding again if it was stopped")
        again.setAutoDefault(False)
        again.clicked.connect(self.listeningChanged)
        form.addRow(again)
        return self._menu_with(parent, holder)

    def _build_tuning_menu(self, parent):
        holder = QWidget()
        form = QFormLayout(holder)
        self.a_label = QLabel("")
        form.addRow(self.a_label)
        self.a_box = QDoubleSpinBox()
        self.a_box.setRange(380.0, 500.0)
        self.a_box.setDecimals(1)
        self.a_box.setSuffix(" Hz")
        self.a_box.setToolTip("What A is tuned to in this recording. Change it if notes look a semitone off.")
        self.a_box.valueChanged.connect(self._reference_changed)
        form.addRow("A =", self.a_box)
        auto = QPushButton("Work it out again")
        auto.clicked.connect(self._reference_auto)
        form.addRow(auto)
        # Plays the recording at A = 440 (owner, 15 Nov): the fine pitch cancels the recording's own tuning.
        retune = QPushButton("Retune track to 440")
        retune.setToolTip("Plays the recording at A = 440 Hz, to play along in standard tuning: the fine pitch (cents) is set "
                          "from this recording's A. The notes on the score don't change.")
        retune.clicked.connect(lambda: self.retuneRequested.emit(-float(self.reference_cents or 0.0)))
        form.addRow(retune)
        self.true_pitch = QCheckBox("Show true pitch")
        self.true_pitch.setToolTip("Mark notes that are far from the 12 pitches")
        self.mark_arrows = QCheckBox("Arrows on the staff")
        self.mark_cents = QCheckBox("Cents numbers on the staff")
        self.mark_color = QCheckBox("Color sharp and flat notes")
        self.threshold = QSpinBox()
        self.threshold.setRange(5, 50)
        self.threshold.setSuffix(" cents")
        for name, box in (("true_pitch", self.true_pitch), ("arrows", self.mark_arrows), ("cents", self.mark_cents), ("color", self.mark_color)):
            box.setChecked(self.settings.value(f"notes/mark_{name}", name == "arrows", type=bool))
            box.toggled.connect(self._apply_marks)
            form.addRow(box)
        self.threshold.setValue(self.settings.value("notes/mark_threshold2", 15, type=int))  # 15 cents (owner, 14 Nov: 25 was too high)
        self.threshold.valueChanged.connect(self._apply_marks)
        form.addRow("Mark notes off by", self.threshold)
        return self._menu_with(parent, holder)

    def _sync_chord_boxes(self, *_args):
        """The two chord boxes from Chord symbols and Chords: in Notation options."""
        if not hasattr(self, "ireal_chords_box"):
            return
        on, source = self.chords.isChecked(), self.chord_source.currentData()
        for box, ticked in ((self.found_chords_box, on and source in ("found", "both")),
                            (self.ireal_chords_box, on and source in ("ireal", "both"))):
            box.blockSignals(True)
            box.setChecked(ticked)
            box.blockSignals(False)

    def _chord_boxes_changed(self, *_args):
        found, chart = self.found_chords_box.isChecked(), self.ireal_chords_box.isChecked()
        source = "both" if found and chart else "ireal" if chart else "found"
        self.chord_source.blockSignals(True)
        self.chord_source.setCurrentIndex(max(0, self.chord_source.findData(source)))
        self.chord_source.blockSignals(False)
        self.chords.setChecked(found or chart)  # (redraws the score)
        self._apply_staff_options()
        if chart and not self.staff.ireal_chords:
            # Ticked, but no chart is placed on this track yet (the "Not sure where it matches" question was closed).
            QMessageBox.information(self, "iReal Pro chords",
                                    "No iReal Pro chart is placed on this track yet. Use Tools > Add an iReal Pro Chart… "
                                    "(and choose Place it at the best guess if it asks), then its chords show here in blue.")

    def set_ireal_loaded(self, loaded):
        """The iReal Pro chart buttons work only with a chart on the track."""
        for button in (getattr(self, "ireal_relocate", None), getattr(self, "ireal_key", None), getattr(self, "ireal_delete", None)):
            if button is not None:
                button.setEnabled(bool(loaded))

    def _build_staff_menu(self, parent):
        """Notation options: only how the notes already found are written (owner, 14 Nov). What's kept is in Filters."""
        holder = QWidget()
        form = QFormLayout(holder)
        self.written = QComboBox()
        self.written.addItem("As heard (concert pitch)", 0)
        self.written.addItem("Guitar or bass guitar: written an octave higher", 12)
        self.written.setToolTip("Guitar and bass guitar music is written an octave above how it sounds, with a small 8 under the clef")
        self.written.setCurrentIndex(max(0, self.written.findData(self.settings.value("notes/written_octave", 0, type=int))))
        self.written.currentIndexChanged.connect(self._apply_staff_options)
        self.written.currentIndexChanged.connect(lambda: self.partStaffChosen.emit(None, self.written.currentData()))
        form.addRow("Written", self.written)
        self.clef_box = QComboBox()
        for label, clef in (("Treble and bass", "both"), ("Treble only", "treble"), ("Bass only", "bass")):
            self.clef_box.addItem(label, clef)
        self.clef_box.setToolTip("With one clef, every note goes on that staff")
        self.clef_box.setCurrentIndex(max(0, self.clef_box.findData(self.settings.value("notes/clef", "both", type=str))))
        self.clef_box.currentIndexChanged.connect(self._apply_staff_options)
        # activated too: choosing the clef already showing still sets every part shown (owner, 1 Dec 2026: "other"
        # soloed, "treble only" selected, but it still showed the bass clef).
        for signal in (self.clef_box.currentIndexChanged, self.clef_box.activated):
            signal.connect(lambda *_: self.partStaffChosen.emit(
                {"both": "grand"}.get(self.clef_box.currentData(), self.clef_box.currentData()), None))
        form.addRow("Clefs", self.clef_box)
        self.key_box = QComboBox()
        for name, value in KEYS:  # C major (no sharps or flats) first: there is no key guessing
            self.key_box.addItem(name, value)
        self.key_box.currentIndexChanged.connect(self._apply_key)
        form.addRow("Key signature", self.key_box)
        from src.ui.beat_tools import BeatSettingsDialog
        self.meter_box = QComboBox()
        for label, per_bar, compound in BeatSettingsDialog.METERS:
            self.meter_box.addItem(label, (per_bar, compound))
        self.meter_box.setCurrentIndex(2)
        self.meter_box.setToolTip("Where the bar lines go. In 6/8, 9/8 and 12/8 the beat is the dotted quarter")
        self.meter_box.currentIndexChanged.connect(lambda i: self.meterChosen.emit(*self.meter_box.itemData(i)))
        form.addRow("Time signature", self.meter_box)
        self.bar_lines_box = QCheckBox("Bar lines (off: beats only, for music without steady bars)")
        self.bar_lines_box.setChecked(True)
        self.bar_lines_box.setToolTip("Off: the beat is still followed and notes are grouped in beats, but no bars are drawn")
        self.bar_lines_box.toggled.connect(self.barLinesChosen)
        form.addRow(self.bar_lines_box)
        self.ottava = QCheckBox("Write very high and low notes with 8va and 8vb")
        self.ottava.setToolTip("Off: every note is written where it sounds, with ledger lines")
        self.ottava.setChecked(self.settings.value("notes/ottava", False, type=bool))  # off by default (owner, 25 Nov)
        self.ottava.toggled.connect(self._apply_staff_options)
        form.addRow(self.ottava)
        self.tab = QComboBox()
        for label, mode in (("Off", ""), ("Staff with tab below", "both"), ("Tab only", "only")):
            self.tab.addItem(label, mode)
        self.tab.setToolTip("Guesses each note's place on the fingerboard, keeping between the 3rd and 9th frets")
        self.tab.setCurrentIndex(max(0, self.tab.findData(self.settings.value("notes/tab", "", type=str))))
        self.tab.currentIndexChanged.connect(self._apply_staff_options)
        form.addRow("Guitar tab", self.tab)
        # Tunings and bass tab (owner, 28 Nov 2026: "a setting for alternate tunings and 7 string guitars", "also a
        # bass tab option").
        self.tuning = QComboBox()
        for label, strings in GUITAR_TUNINGS:
            self.tuning.addItem(label, strings)
        self.tuning.setToolTip("The guitar's tuning for the tab, 7-string guitars too")
        self.tuning.currentIndexChanged.connect(self._apply_staff_options)
        form.addRow("Guitar tuning", self.tuning)
        self.bass_tab = QComboBox()
        self.bass_tab.addItem("Off", None)
        for label, strings in BASS_TUNINGS:
            self.bass_tab.addItem(label, strings)
        self.bass_tab.setToolTip("Tab for bass: on the bass's own staff when the instruments are split, or on the score "
                                 "when guitar tab is off")
        self.bass_tab.currentIndexChanged.connect(self._apply_staff_options)
        form.addRow("Bass tab", self.bass_tab)
        self.no_tails = QCheckBox("No stems")
        self.no_tails.setChecked(self.settings.value("notes/no_tails", False, type=bool))
        self.no_tails.toggled.connect(self._apply_staff_options)
        form.addRow(self.no_tails)
        self.chords = QCheckBox("Chord symbols")
        self.chords.setToolTip("Guessed from the notes found, once there is a beat. Best with the whole recording.")
        self.chords.setChecked(self.settings.value("notes/chords", True, type=bool))
        self.chords.toggled.connect(self._apply_staff_options)
        form.addRow(self.chords)
        # With an iReal Pro chart loaded (Analyze, or Tools > Add an iReal Pro Chart…): its chords, the ones found, or both.
        self.chord_source = QComboBox()
        for text, value in (("Found chords", "found"), ("iReal Pro chart (blue)", "ireal"),
                            ("Both: chart above in blue, found in red", "both")):
            self.chord_source.addItem(text, value)
        self.chord_source.setToolTip("Which chord symbols show: the ones found in the recording, an iReal Pro chart's "
                                     "(Analyze, or Tools > Add an iReal Pro Chart…), or both")
        self.chord_source.setCurrentIndex(max(0, self.chord_source.findData(self.settings.value("notes/chord_source", "both", type=str))))
        self.chord_source.currentIndexChanged.connect(self._apply_staff_options)
        form.addRow("Chords:", self.chord_source)
        # Move or remove a chart that went in the wrong place (owner, 2 Dec 2026).
        ireal_row = QWidget()
        ireal_layout = QHBoxLayout(ireal_row)
        ireal_layout.setContentsMargins(0, 0, 0, 0)
        self.ireal_relocate = QPushButton("Relocate iReal Pro chart")
        self.ireal_relocate.setToolTip("Then right-click the first bar of the progression, on the score or the waveform")
        self.ireal_relocate.clicked.connect(lambda: (parent.menu().close(), self.irealRelocateRequested.emit()))
        self.ireal_delete = QPushButton("Delete iReal Pro chart")
        self.ireal_delete.setToolTip("Take the iReal Pro chart off this track (it asks first)")
        self.ireal_delete.clicked.connect(lambda: (parent.menu().close(), self.irealDeleteRequested.emit()))
        # The chart in the recording's key, chosen by the player (owner, 4 Dec 2026: In A Sentimental Mood is in B♭
        # on the recording, the chart in D minor; pitched back up, it should read D minor).
        self.ireal_key = QPushButton("Chart key…")
        self.ireal_key.setToolTip("Choose the key the recording is in: the iReal Pro chart moves there, then follows the Pitch box")
        self.ireal_key.clicked.connect(lambda: (parent.menu().close(), self.irealKeyRequested.emit()))
        ireal_layout.addWidget(self.ireal_relocate)
        ireal_layout.addWidget(self.ireal_key)
        ireal_layout.addWidget(self.ireal_delete)
        form.addRow(ireal_row)
        self.set_ireal_loaded(False)
        self.extended = QCheckBox("Extended notes (long shapes)")
        self.extended.setChecked(self.settings.value("notes/extended", False, type=bool))
        self.extended.toggled.connect(self._apply_staff_options)
        form.addRow(self.extended)
        # Quantize and its note value sit on the panel's top row, not in this menu.
        self.quantize = QCheckBox("Quantize")
        self.quantize.setStyleSheet("QCheckBox { font-size: 15px; font-weight: 700; }")  # larger and bold (owner, 22 Nov)
        self.quantize.setToolTip("Line notes up on the beat grid, nothing shorter than the note chosen (needs a beat)")
        self.quantize.setChecked(self.settings.value("notes/quantize2", False, type=bool))  # off by default (owner, 10 Nov); a new name so the old saved "on" is ignored
        self.quantize.toggled.connect(self._apply_staff_options)
        self.subdivision = QComboBox()
        for label, parts in (("Quarter notes", 1), ("8th notes", 2), ("16th notes", 4), ("Even subdivisions (light)", LIGHT)):
            self.subdivision.addItem(label, parts)
        self.subdivision.setItemData(3, "A light quantize: notes close to the 16th or triplet grid go onto it, others stay "
                                        "where they were played", Qt.ItemDataRole.ToolTipRole)
        self.subdivision.setToolTip("The shortest note written when quantizing")
        self.subdivision.setCurrentIndex(max(0, self.subdivision.findData(self.settings.value("notes/subdivision", 2, type=int))))
        self.subdivision.currentIndexChanged.connect(self._apply_staff_options)
        # The note value shows only with Quantize ticked; its room is kept, so nothing else on the row moves
        # (owner, 19 Nov).
        keep_room = self.subdivision.sizePolicy()
        keep_room.setRetainSizeWhenHidden(True)
        self.subdivision.setSizePolicy(keep_room)
        self.subdivision.setVisible(self.quantize.isChecked())
        self.quantize.toggled.connect(self.subdivision.setVisible)
        self.even = QCheckBox("Notate in even subdivisions")
        self.even.setToolTip("Off: notes that fall in 5s or 7s are written as quintuplets or septuplets")
        self.even.setChecked(True)  # 2.10.58: "Even subdivisions" is in the Quantize list now (owner, 22 Nov)
        self.even.toggled.connect(self._apply_staff_options)
        even_row = QWidget()
        even_layout = QHBoxLayout(even_row)
        even_layout.setContentsMargins(0, 0, 0, 0)
        even_layout.addWidget(self.even)
        info = QToolButton()
        info.setText("ⓘ")
        info.setAutoRaise(True)
        info.setToolTip("What this does")
        info.clicked.connect(lambda: QMessageBox.information(
            self, "Notate in even subdivisions",
            "On (the usual): every note is written in 8ths, 16ths or triplets.\n\n"
            "Off: when a run of notes clearly falls in 5s or 7s within one beat (fast flourishes), "
            "it's written as a quintuplet or septuplet instead of being forced into 16ths. "
            "Only with Quantize on and 16ths chosen."))
        even_layout.addWidget(info)
        even_layout.addStretch()
        even_row.hide()  # kept for old projects' settings; not in the menu
        self._even_row = even_row  # held here, or Python frees it (and the box inside) at once
        self.swing = QCheckBox("Quantize swing")
        self.swing.setToolTip("Swung 8ths and 16ths are written as plain 8ths and 16ths, as jazz charts do")
        self.swing.setChecked(self.settings.value("notes/swing", True, type=bool))
        self.swing.toggled.connect(self._apply_staff_options)
        form.addRow(self.swing)
        self.auto_spacing = QCheckBox("Automatic spacing")
        self.auto_spacing.setChecked(self.settings.value("notes/auto_spacing", True, type=bool))
        self.auto_spacing.toggled.connect(self._apply_staff_options)
        form.addRow(self.auto_spacing)
        self.spacing = QSlider(Qt.Orientation.Horizontal)
        self.spacing.setRange(60, 900)
        self.spacing.setValue(self.settings.value("notes/spacing", 220, type=int))
        self.spacing.valueChanged.connect(self._spacing_moved)
        form.addRow("Spacing", self.spacing)
        return self._menu_with(parent, holder)

    def set_waiting(self, text):
        """The notes are still being found (text says how far), or None once they're all in."""
        if text != self._waiting_text:
            self._waiting_text = text
            self._show_view(self._view_index)

    def set_parts_waiting(self, waiting):
        """Instruments were split but none has all its notes yet: say so instead of the one score."""
        if bool(waiting) != self._parts_waiting:
            self._parts_waiting = bool(waiting)
            self._show_view(self._view_index)

    def _show_view(self, index):
        self._view_index = index
        self.micro_mode.blockSignals(True)
        self.micro_mode.setChecked(index == 2)
        self.micro_mode.blockSignals(False)
        if index == 2:
            self.stack.setCurrentWidget(self.pitch_page)
            for button, i in ((self.btn_piano, 0), (self.btn_staff, 1), (self.btn_micro, 2)):
                button.setChecked(i == 2)
            self.score_scroll.setVisible(False)
            for button in self.zoom_buttons:
                button.setVisible(True)
            self.settings.setValue("notes/view", index)
            if not self.pitch_page.has_line():
                self.pitch_page.request()
            return
        parts = index == 1 and bool(self.part_area.sheets)
        if index == 1 and self._parts_waiting and (not parts or self._all_muted) and self._waiting_text is None and self.staff.notes:
            waiting = None  # the first score stays in view until the split score is ready (owner, 17 Dec 2026)
        elif index == 1 and self._parts_waiting and (not parts or self._all_muted):
            waiting = "Finding each instrument's notes…\n\nEach instrument's staff shows here once all its notes are found."
        elif parts and self._all_muted:
            waiting = "Every instrument is muted.\n\nUnmute one (M) or solo one (S) in the mixer to see its staff."
        else:
            waiting = None if parts or (self.hip_hop_on() and self._rap_events is not None) else self._waiting_text
        if waiting:
            self.waiting_page.setText(waiting)
            self.stack.setCurrentWidget(self.waiting_page)
        else:
            self.stack.setCurrentIndex(2 if parts else index)
        self.btn_piano.setChecked(index == 0)
        self.btn_staff.setChecked(index == 1)
        self.btn_micro.setChecked(False)
        self.score_scroll.setVisible(index == 1 and not waiting)
        for button in self.zoom_buttons:
            button.setVisible(index == 1)
        self.settings.setValue("notes/view", index)

    def tab_mode(self):
        """The kind of tab to show: choosing tab says the music is for guitar, whatever the instrument box says.
        With guitar tab off and bass tab on, the score shows bass tab (staff above it)."""
        return self.tab.currentData() or ("both" if self.bass_tab.currentData() else None)

    def tab_tuning(self):
        """The open strings of the score's tab: the guitar tuning, or the bass's when only bass tab is on."""
        if not self.tab.currentData() and self.bass_tab.currentData():
            return tuple(self.bass_tab.currentData())
        return tuple(self.tuning.currentData() or OPEN_STRINGS)

    def _tab_for(self, name):
        """(tab mode, tuning) for an instrument's own staff: guitars take the guitar tab, basses the bass tab. A tab
        chosen for that instrument alone (its staff's right-click Notation options, owner 17 Dec 2026) comes first."""
        lower = name.lower()
        own = getattr(self, "part_tabs", {}).get(name)
        if own is not None:
            if not own:
                return None, OPEN_STRINGS
            if "bass" in lower:  # a bass guitar too
                return own, tuple(self.bass_tab.currentData() or BASS_TUNINGS[0][1])
            return own, tuple(self.tuning.currentData() or OPEN_STRINGS)
        if "guitar" in lower and self.tab.currentData():
            return self.tab.currentData(), tuple(self.tuning.currentData() or OPEN_STRINGS)
        if "bass" in lower and "guitar" not in lower and self.bass_tab.currentData():
            return self.tab.currentData() or "both", tuple(self.bass_tab.currentData())
        return None, OPEN_STRINGS

    def set_part_tab(self, name, mode):
        """One instrument's own tab ("" off, "both" staff with tab below, "only"), or None to follow Notation options."""
        tabs = dict(getattr(self, "part_tabs", {}))
        if mode is None:
            tabs.pop(name, None)
        else:
            tabs[name] = mode
        self.part_tabs = tabs
        shown = list(getattr(self, "_shown_parts", []))
        if shown:
            self.show_parts(shown)
            for sheet in self.part_area.sheets.values():
                sheet._laid_out = None
                sheet.update()

    def uses_guitar_finder(self):
        return self.guitar_finder.isChecked()

    def _finder(self):
        """Which trained note finder is chosen: (guitar, jazz, new jazz)."""
        return (self.uses_guitar_finder(), self.jazz_finder.isChecked(), self.jazz_finder2.isChecked())

    # The note finders by name (owner, 1 Dec 2026: buttons to switch between them along the bottom).
    FINDERS = (("standard", "Standard"), ("guitar", "Guitar"), ("jazz", "Jazz"), ("jazz2", "Horn (test)"))

    def finder(self):
        """The note finder chosen: "standard", "guitar", "jazz" or "jazz2"."""
        guitar, jazz, jazz2 = self._finder()
        return "guitar" if guitar else "jazz" if jazz else "jazz2" if jazz2 else "standard"

    def set_finder(self, key, quiet=False):
        """Choose a note finder, as ticking its box in Staff options does (quiet: without finding notes again)."""
        boxes = {"guitar": self.guitar_finder, "jazz": self.jazz_finder, "jazz2": self.jazz_finder2}
        if quiet:
            for name, box in boxes.items():
                box.blockSignals(True)
                box.setChecked(name == key)
                box.blockSignals(False)
            self._guitar_listening = self._finder()
            return
        if key in boxes:
            boxes[key].setChecked(True)
        else:
            for box in boxes.values():
                box.setChecked(False)

    def _only_finder(self, chosen):
        """The trained finders are one at a time: ticking one unticks the others."""
        for box in (self.guitar_finder, self.jazz_finder, self.jazz_finder2):
            if box is not chosen and box.isChecked():
                box.blockSignals(True); box.setChecked(False); box.blockSignals(False)

    def _guitar_finder_changed(self, on=False, *_args):
        if on:
            self._only_finder(self.guitar_finder)
        self._instrument_changed()

    def _jazz_finder_changed(self, on=False, *_args):
        if on:
            self._only_finder(self.jazz_finder)
        self._instrument_changed()

    def _jazz_finder2_changed(self, on=False, *_args):
        if on:
            self._only_finder(self.jazz_finder2)
        self._instrument_changed()

    def _instrument_changed(self, *_args):
        was_guitar = self._guitar_listening
        self._guitar_listening = self._finder()
        self._apply_staff_options()
        if was_guitar != self._guitar_listening:
            self.listeningChanged.emit()
        self.refresh()
        self.filtersChanged.emit()

    def _range_changed(self, *_args):
        self.settings.setValue("notes/ignore_low", self.ignore_low.currentData() if self.ignore_low.currentData() is not None else -1)
        self.settings.setValue("notes/ignore_high", self.ignore_high.currentData() if self.ignore_high.currentData() is not None else -1)
        self.refresh()
        self.filtersChanged.emit()

    def _spacing_moved(self, _value):
        self.auto_spacing.setChecked(False)
        self._apply_staff_options()

    def _apply_staff_options(self, *_args):
        staff = self.staff
        staff.no_tails = self.no_tails.isChecked()
        staff.use_ottava = self.ottava.isChecked() and self.instrument.currentData() != "Guitar"  # guitar reads ledger lines
        self.settings.setValue("notes/tab", self.tab.currentData())
        staff.tab_mode = self.tab_mode()
        staff.tab_tuning = self.tab_tuning()
        self.settings.setValue("notes/ottava", staff.use_ottava)
        staff.extended = self.extended.isChecked()
        self.settings.setValue("notes/quantize2", self.quantize.isChecked())
        self.settings.setValue("notes/subdivision", self.subdivision.currentData())
        staff.show_chords = self.chords.isChecked() and not (hasattr(self, "hip_hop") and self.hip_hop.isChecked())  # chords from a voice mean nothing
        self.settings.setValue("notes/chords", staff.show_chords)
        if hasattr(self, "chord_source"):
            staff.chord_source = self.chord_source.currentData()
            self.settings.setValue("notes/chord_source", staff.chord_source)
        # Extended notes show exactly how long each note was, so they are never quantized (owner, 11 Nov).
        staff.quantize = self.quantize.isChecked() and not self.extended.isChecked()
        self.quantize.setEnabled(not self.extended.isChecked())
        self.quantize.setToolTip("Turn off Extended notes to quantize" if self.extended.isChecked() else "")
        staff.subdivision = self.subdivision.currentData()
        staff.even = self.even.isChecked()
        staff.written_octave = self.written.currentData()
        keyed = KEYED.get(self.score_key.currentData())
        staff.concert_shift = (keyed.semitones, keyed.fifths) if keyed else (0, 0)
        self.settings.setValue("notes/written_octave", staff.written_octave)
        clef = self.clef_box.currentData()
        if getattr(self, "pitch_page", None) is not None:
            self.pitch_page.set_clef(clef)  # Microtonal and Speech too (owner, 2 Dec 2026)
        self.settings.setValue("notes/clef", clef)
        staff.clef = None if clef == "both" else clef
        if staff.tab_mode:
            staff.clef = "bass" if min(staff.tab_tuning) < 33 else "treble"  # bass tab under a bass clef
        staff.swing = self.swing.isChecked()
        self.settings.setValue("notes/even2", staff.even)
        self.settings.setValue("notes/swing", staff.swing)
        self.settings.setValue("notes/no_tails", staff.no_tails)
        self.settings.setValue("notes/extended", staff.extended)
        self.settings.setValue("notes/auto_spacing", self.auto_spacing.isChecked())
        self.settings.setValue("notes/spacing", self.spacing.value())
        self._apply_spacing()
        self._sync_parts()
        staff.update()

    def _apply_spacing(self):
        base = self._auto_spacing() if self.auto_spacing.isChecked() else self.spacing.value()
        self.staff.pixels_per_second = max(4, int(base * self.score_zoom))

    def _zoom_score(self, factor):
        if self._view_index == 2:
            self.pitch_page.zoom(factor)
            return
        self.pin_view(None, None)  # zooming lets go of a beat kept in place
        if self.staff.loop_fitted():
            # A selection fitted on the staff: zoom what is shown, at once (owner, 25 Nov: "you have to press it twice").
            zoom = max(0.05, min(20.0, self.staff.loop_zoom * factor))
            for sheet in [self.staff] + list(self.part_area.sheets.values()):
                sheet.loop_zoom = zoom
                sheet.update()
            return
        self.score_zoom = max(0.03, min(20.0, self.score_zoom * factor))
        self.settings.setValue("notes/score_zoom", self.score_zoom)
        self._apply_spacing()
        self._sync_parts()
        self.staff.update()

    SCROLL_UNITS = 100  # scroll bar steps per second: hundredths, so a zoomed-in score glides instead of jumping

    def _scroll_damping(self):
        """How much of a scroll bar drag the score follows. Zoomed in, the whole bar is a long way for a small handle,
        so the score follows less of it (owner, 28 Nov: "the sliders move too fast and are very jittery")."""
        staff = self.staff
        total = max(1.0, self.score_scroll.maximum() / self.SCROLL_UNITS)
        shown = max(0.5, staff.width() / max(1.0, staff.pixels_per_second * max(staff.loop_zoom, 1e-3)))
        return max(0.15, min(1.0, 4.0 * shown / total))

    def _score_scrolled(self, value):
        """Dragging the bar moves through the score, the instruments' staves too, even over a loop; playing takes it
        back to the music (owner, 15 Nov: the bar didn't seem to move the score). A drag moves the score less than
        the handle when zoomed in (`_scroll_damping`); the handle catches up with the score when let go."""
        sheets = [self.staff] + list(self.part_area.sheets.values())
        if getattr(self.part_area, "main_staff", None) is not None and self.part_area.main_staff not in sheets:
            sheets.append(self.part_area.main_staff)
        last = getattr(self, "_scroll_last", None)
        seconds = value / self.SCROLL_UNITS
        if self.score_scroll.isSliderDown() and last is not None:
            seconds = max(0.0, self.staff.view_time + (value - last) / self.SCROLL_UNITS * self._scroll_damping())
        self._scroll_last = value
        for sheet in sheets:
            sheet.view_time = seconds
            sheet.browsing = True
            sheet.update()

    def _scroll_released(self):
        """The handle goes to where the score now is."""
        self._scroll_last = None
        self.score_scroll.blockSignals(True)
        self.score_scroll.setValue(int(self.staff.view_time * self.SCROLL_UNITS))
        self.score_scroll.blockSignals(False)

    def _sync_scroll(self):
        staff = self.staff
        last = max(staff.beats[-1] if staff.beats else 0.0, staff.starts[-1] if staff.starts else 0.0, 1.0)
        maximum = int(last * self.SCROLL_UNITS)
        if self.score_scroll.maximum() != maximum:
            self.score_scroll.setMaximum(maximum)
        page = int(max(1.0, staff.width() / max(1.0, staff.pixels_per_second)) * self.SCROLL_UNITS)
        if self.score_scroll.pageStep() != page:
            self.score_scroll.setPageStep(page)
            self.score_scroll.setSingleStep(max(1, page // 20))
        value = int(staff.view_time * self.SCROLL_UNITS)
        if not self.score_scroll.isSliderDown() and self.score_scroll.value() != value:
            self.score_scroll.blockSignals(True)
            self.score_scroll.setValue(value)
            self.score_scroll.blockSignals(False)

    def _auto_spacing(self):
        """Spread notes so those not played together don't overlap."""
        if len(self.notes) < 4:
            return 220
        starts = np.array(sorted(note[0] for note in self.notes))
        gaps = np.diff(starts)
        gaps = gaps[gaps > 0.04]
        if not gaps.size:
            return 220
        # Wide enough that nine in ten neighbouring notes have a clear gap between their heads.
        room = 5.5 * self.staff.STEP
        return int(np.clip(room / float(np.percentile(gaps, 10)), 120, 1200))

    def _apply_marks(self, *_args):
        for view in [self.piano, self.staff] + list(self.part_area.sheets.values()):
            view.show_true_pitch = self.true_pitch.isChecked()
            view.mark_threshold = self.threshold.value()
            view.mark_color = self.mark_color.isChecked()
            view.update()
        self.staff.mark_arrows = self.mark_arrows.isChecked()
        self.staff.mark_cents = self.mark_cents.isChecked()
        for name, box in (("true_pitch", self.true_pitch), ("arrows", self.mark_arrows), ("cents", self.mark_cents), ("color", self.mark_color)):
            self.settings.setValue(f"notes/mark_{name}", box.isChecked())
        self.settings.setValue("notes/mark_threshold2", self.threshold.value())

    def chosen_key(self):
        """The key signature chosen (sharps positive, flats negative); C major unless the player picks one."""
        return self.key_box.currentData() or 0

    def _apply_key(self, *_args):
        # Accidentals from a key signature only work with bar lines, so no beat means no key signature.
        self.staff.set_key(self.chosen_key() if self.staff.beats and self.staff.bars else 0)
        self._sync_parts()

    def _filters_changed(self, *_args):
        self.settings.setValue("notes/filters_on", self.filters_on.isChecked())
        self.settings.setValue("notes/sensitivity2", self.sensitivity.value())
        self.settings.setValue("notes/lowest", self.lowest.value())
        self.settings.setValue("notes/highest", self.highest.value())
        self.settings.setValue("notes/min_length", self.min_length.value())
        self.settings.setValue("notes/octaves2", self.octaves.isChecked())
        self.settings.setValue("notes/ignore_speech", self.speech.isChecked())
        self.refresh()
        self.filtersChanged.emit()

    # ----- tuning -----------------------------------------------------------
    def _reference_changed(self, hertz):
        self.manual_reference = 1200.0 * math.log2(hertz / 440.0)
        self.refresh()

    def _reference_auto(self):
        self.manual_reference = None
        self.refresh()

    def tuning_summary(self):
        """(cents from A440, reliable?) for the current note data."""
        return tuning_reference(self.events)

    # ----- notes ------------------------------------------------------------
    def set_status(self, progress):
        self.status.setText("" if progress >= 1.0 else f"Finding notes… {progress * 100:.0f}% of track")

    _rap_events = None  # Hip hop mode: a note a syllable, from the split vocals

    def hip_hop_on(self):
        return self.hip_hop.isChecked()

    def _source_events(self):
        """The notes the score is written from: the rap's syllables in Hip hop mode (once found), else the notes found."""
        return self._rap_events if self.hip_hop_on() and self._rap_events is not None else self.events

    def _hip_hop_toggled(self, on):
        self.hipHopChanged.emit(on)
        self._apply_staff_options()
        self.refresh()
        self._show_view(self._view_index)

    def set_rap_events(self, events):
        """Hip hop mode's notes (None: not found yet, or a new track)."""
        self._rap_events = events
        self.refresh()
        self._show_view(self._view_index)

    def set_events(self, events, progress):
        """New notes found: filtered on a separate thread, as going over the whole track on the screen thread each
        time took up to a fifth of a second and made a video stutter (owner, 14 Nov). The notes already showing
        stay until the new ones are ready."""
        self.events = events
        if progress is not None:
            self.set_status(progress)
        if self.hip_hop_on() and self._rap_events is not None:
            return  # the score is the rap's; the notes found are kept for when Hip hop is turned off
        if not events:
            self.refresh()  # cleared (a new track): at once
            return
        if not getattr(self, "_notes_thread_ready", False):
            self._notes_thread_ready = True
            self._notesWorkedOut.connect(self._notes_arrived)
        if getattr(self, "_notes_working", False):
            self._notes_again = True  # more arrived meanwhile: once more when this finishes
            return
        self._notes_working, self._notes_again = True, False
        generation = self._refresh_generation = getattr(self, "_refresh_generation", 0) + 1
        settings = self._note_settings()
        threading.Thread(target=self._notes_thread, args=(generation, events, settings), daemon=True, name="note filtering").start()

    def _notes_thread(self, generation, events, settings):
        try:
            result = self._work_out_notes(events, settings)
        except Exception as error:  # never leave the panel waiting
            result = error
        try:
            self._notesWorkedOut.emit(generation, result)
        except RuntimeError:
            pass  # the panel was closed meanwhile

    def _notes_arrived(self, generation, result):
        self._notes_working = False
        if generation == self._refresh_generation and not isinstance(result, Exception):
            self._apply_notes(*result)  # not overtaken by a change of filter (which works them out at once)
        if self._notes_again or isinstance(result, Exception):
            self._notes_again = False
            self.set_events(self.events, None) if not isinstance(result, Exception) else self.refresh()

    def set_score_floor(self, pixels):
        """The least height the score is drawn at (0: it fits the panel). Below it the score scrolls up and down."""
        self.stack.setMinimumHeight(max(0, int(pixels)))

    def set_transpose(self, semitones):
        semitones = round(semitones)
        if semitones != self.transpose:
            self.transpose = semitones
            self.staff.sound_shift = semitones
            self.pitch_page.set_transpose(semitones)
            self.staff.tab_strings = self._tab_strings_for(None)  # the chosen strings follow the notes' new pitch
            self.refresh()

    PARTS = (("guitar", "Guitar"), ("piano", "Piano"), ("other", "Guitar, keys and others"), ("bass", "Bass"), ("vocals", "Vocals"))

    def set_available_parts(self, stems):
        """After a split, offer only the parts that are really playing. True if the chosen part is gone."""
        levels = {stem[0]: stem[3] for stem in stems} if stems else None
        loudest = max(levels.values(), default=0.0) if levels else 0.0
        choices = [("Whole recording", "whole")]
        for part, label in self.PARTS:
            if levels is None:
                if part in ("guitar", "piano"):
                    continue  # the usual four parts until a track is split
            elif part not in levels or levels[part] < 0.2 * loudest:  # folded into another part (MainWindow.FOLD_SHARE)
                continue
            choices.append(("Others" if part == "other" and levels and "guitar" in levels else label, part))
        current = self.part.currentData()
        self.part.blockSignals(True)
        self.part.clear()
        for label, part in choices:
            self.part.addItem(label, part)
        index = self.part.findData(current)
        self.part.setCurrentIndex(max(0, index))
        self.part.blockSignals(False)
        return index < 0

    def mixer_open(self, on):
        """The switch beside the score: up and blue while the mixer is open."""
        self.mixer_bar.set_on(on)

    def show_meter(self, per_bar, compound):
        """Show the piece's time signature without changing anything."""
        index = next((i for i in range(self.meter_box.count()) if tuple(self.meter_box.itemData(i)) == (per_bar, bool(compound))), -1)
        self.meter_box.blockSignals(True)
        self.meter_box.setCurrentIndex(index if index >= 0 else 2)
        self.meter_box.blockSignals(False)

    def set_instrument(self, name, key_name=None):
        """Set instrument (owner, 17 Nov): the score is this instrument's: only notes it can play, on its usual staff,
        written as it's read (guitar and bass an octave up), and in ``key_name`` for a transposing one. None: any instrument."""
        boxes = (self.instrument, self.in_range, self.clef_box, self.written, self.score_key)
        for box in boxes:
            box.blockSignals(True)
        self.instrument.setCurrentIndex(max(0, self.instrument.findData(name)) if name else 0)
        self.in_range.setChecked(bool(name))
        kind = {"grand": "both"}.get(staff_kind(name), staff_kind(name)) if name else "both"
        self.clef_box.setCurrentIndex(max(0, self.clef_box.findData(kind)))
        self.written.setCurrentIndex(max(0, self.written.findData(12 if name in OCTAVE_UP else 0)))
        self.score_key.setCurrentIndex(max(0, self.score_key.findData(key_name)) if key_name else 0)
        if name in BASSES:
            # A bass (owner, 3 Dec 2026): octave doubling hidden and unlikely notes left out, to start with.
            for box in (self.octaves, self.unlikely):
                box.blockSignals(True)
                box.setChecked(True)
                box.blockSignals(False)
        for box in boxes:
            box.blockSignals(False)
        self._instrument_changed()

    def chosen_instrument(self):
        """(instrument name or None, key name or None) for the main score."""
        return self.instrument.currentData() or None, self.score_key.currentData()

    def reset_track(self):
        """A new piece starts from the defaults: nothing chosen for the last one carries over.

        How the score looks (zoom, quantize, spacing and the like) is kept.
        """
        self.manual_reference = None
        self.part_tabs = {}
        widgets = (self.key_box, self.instrument, self.score_key, self.hip_hop, self.written, self.clef_box, self.tab, self.tuning, self.bass_tab, self.ignore_low, self.ignore_high, self.guitar_finder, self.jazz_finder, self.jazz_finder2,
                   self.in_range, self.unlikely, self.filters_on, self.sensitivity, self.hide_doubtful, self.lowest, self.highest, self.min_length,
                   self.octaves, self.speech, self.smart)
        for widget in widgets:
            widget.blockSignals(True)
        for box in (self.key_box, self.instrument, self.score_key, self.written, self.clef_box, self.tab, self.tuning, self.bass_tab, self.ignore_low, self.ignore_high):
            box.setCurrentIndex(0)
        self.guitar_finder.setChecked(False)
        self.jazz_finder.setChecked(False)
        self.jazz_finder2.setChecked(False)
        self.hip_hop.setChecked(False)
        self._rap_events = None
        for box in (self.in_range, self.unlikely):
            box.setChecked(False)  # start with every note found, then narrow it down
        self.octaves.setChecked(False)
        self.smart.setChecked(False)
        self.smart_checks = None
        self.filters_on.setChecked(True)  # always: each filter below works on its own, and all start off
        self.speech.setChecked(False)
        self.sensitivity.setValue(100)
        self.hide_doubtful.setValue(0)
        self.lowest.setValue(LOW)
        self.highest.setValue(HIGH)
        self.min_length.setValue(0)
        for widget in widgets:
            widget.blockSignals(False)
        self._guitar_listening = (False, False, False)
        self._filters_changed()
        self._range_changed()
        self._apply_staff_options()
        self._apply_key()

    # Every score setting stays with its track; a new track starts from these (owner, 14 Nov: nothing carries over).
    TRACK_WIDGETS = ("key_box", "instrument", "score_key", "hip_hop", "written", "clef_box", "tab", "tuning", "bass_tab", "ignore_low", "ignore_high", "guitar_finder", "jazz_finder", "jazz_finder2", "in_range",
                     "unlikely", "octaves", "speech", "hide_doubtful", "min_length", "smart",
                     "quantize", "subdivision", "even", "swing", "chords", "no_tails", "extended", "ottava", "auto_spacing", "spacing")
    LOOK_DEFAULTS = {"quantize": False, "subdivision": 2, "even": True, "swing": True, "chords": True, "no_tails": False,
                     "extended": False, "ottava": False, "auto_spacing": True, "spacing": 220}

    def track_state(self):
        """This track's score settings, to save with it."""
        state = {"score_zoom": self.score_zoom, "view": getattr(self, "_view_index", 1)}
        if getattr(self, "part_tabs", None):
            state["part_tabs"] = dict(self.part_tabs)
        page = getattr(self, "pitch_page", None)
        if page is not None:
            state["micro"] = {"notes": page.notes_box.isChecked(), "speech": page.speech_box.isChecked(), "band": page.band_box.isChecked()}
        for name in self.TRACK_WIDGETS:
            widget = getattr(self, name, None)
            if isinstance(widget, QComboBox):
                state[name] = widget.currentIndex()
            elif isinstance(widget, (QCheckBox,)):
                state[name] = widget.isChecked()
            elif widget is not None and hasattr(widget, "value"):
                state[name] = widget.value()
        return state

    def apply_track_state(self, state):
        """A track's own score settings, or for a new track the defaults: nothing carries over from the last one."""
        self.reset_track()
        if not state:
            state = dict(self.LOOK_DEFAULTS, score_zoom=0.55)
            state["subdivision"] = max(0, self.subdivision.findData(self.LOOK_DEFAULTS["subdivision"]))
        # The spacing slider unticks Automatic spacing when it moves, so it goes first and Automatic spacing after.
        order = sorted(state.items(), key=lambda item: {"spacing": 0, "auto_spacing": 2}.get(item[0], 1))
        for name, value in order:
            if name == "score_zoom":
                self.score_zoom = float(value)
                continue
            if name in ("view", "micro"):
                continue
            if name == "part_tabs":
                self.part_tabs = dict(value) if isinstance(value, dict) else {}
                continue
            widget = getattr(self, name, None)
            try:
                if isinstance(widget, QComboBox):
                    if 0 <= int(value) < widget.count():
                        widget.setCurrentIndex(int(value))
                elif isinstance(widget, QCheckBox):
                    widget.setChecked(bool(value))
                elif widget is not None and hasattr(widget, "setValue"):
                    widget.setValue(value)
            except (TypeError, ValueError):
                pass
        self._apply_spacing()
        self._sync_parts()
        self.refresh()
        # Each song opens the way it was closed: the score, the piano roll or Microtonal mode (owner, 3 Dec 2026: a
        # song opened in Microtonal mode because the last one was in it). Songs saved before this open on the score.
        micro = state.get("micro") if isinstance(state.get("micro"), dict) else {}
        page = getattr(self, "pitch_page", None)
        if page is not None:
            for box, key in ((page.notes_box, "notes"), (page.speech_box, "speech"), (page.band_box, "band")):
                box.setChecked(bool(micro.get(key, False)))
        view = state.get("view", 1)
        self._show_view(view if view in (0, 1, 2) else 1)

    def filter_part(self, events, name):
        """A split part's notes through the same filters as the main score: every note unless a filter is on.

        With "Leave out unlikely notes" on, a bass part is also one note at a time
        in bass range, as splits leak other instruments into it.
        """
        bass = name == "bass" or name in self.bass_parts()  # a bass: octave doubling and unlikely notes out (owner, 3 Dec 2026)
        notes = filter_notes(events, self.filters_on.isChecked(), self.sensitivity.value(), self.lowest.value(),
                             self.highest.value(), self.octaves.isChecked() or bass, self.min_length.value() / 1000, self.speech.isChecked())
        low, high = self.ignore_low.currentData(), self.ignore_high.currentData()
        notes = [n for n in notes if (low is None or n[2] >= low) and (high is None or n[2] <= high)]
        if bass:
            notes = single_line(notes)
        elif self.unlikely.isChecked():
            notes = single_line(notes) if name == "bass" else drop_unlikely(notes, ANY_INSTRUMENT)
        spans = self.single_for(name)
        if spans is not None:
            notes = one_note_at_a_time(notes, spans)
        return notes

    def bass_parts(self):
        """Split parts set as a bass (Set instrument on their staff)."""
        return {part for part, instrument in getattr(self, "part_instruments", {}).items() if instrument in BASSES}

    single_spans = ()  # Project.single_notes

    def set_single_notes(self, spans):
        self.single_spans = [dict(s) for s in spans or []]
        self.refresh()

    def _single_for_score(self):
        """Hip hop: one syllable at a time, always (two quick ones quantized onto one spot keep the likelier)."""
        return [(0.0, 1e12)] if self.hip_hop_on() and self._rap_events is not None else self.single_for(None)

    def single_for(self, part):
        """Where this instrument (None: the main score) is one note at a time: [(start, end)], or None for nowhere."""
        mine = [s for s in self.single_spans if s.get("part") == part]
        if not mine:
            return None
        if any(s.get("whole") for s in mine):
            return [(0.0, 1e12)]
        return [(s["start"], s["end"]) for s in mine]

    def refresh(self):
        self._refresh_generation = getattr(self, "_refresh_generation", 0) + 1  # a filtering thread's result is now stale
        self._apply_notes(*self._work_out_notes(self._source_events(), self._note_settings()))

    def _note_settings(self):
        """Everything the filtering needs, read here on the screen thread, so the work itself can go elsewhere."""
        instrument = BY_NAME.get(self.instrument.currentData())
        return {
            "filters": (self.filters_on.isChecked(), self.sensitivity.value(), self.lowest.value(), self.highest.value(),
                        self.octaves.isChecked(), self.min_length.value() / 1000, self.speech.isChecked()),
            "smart": self.smart_checks if self.smart.isChecked() else None,
            "manual": self.manual_reference, "transpose": self.transpose,
            "ignore": (self.ignore_low.currentData(), self.ignore_high.currentData()),
            "instrument": instrument, "in_range": self.in_range.isChecked(), "unlikely": self.unlikely.isChecked(),
            "deleted": list(self.deleted), "single": self._single_for_score(),
            "classical": self.classical,
        }

    def _work_out_notes(self, events, settings):
        """The notes to show, from the raw events: no widgets touched (it may run on another thread)."""
        kept = filter_notes(events, *settings["filters"])
        kept = smart_kept(kept, settings["smart"])
        auto, reliable = tuning_reference(events)
        reference = auto if settings["manual"] is None else settings["manual"]
        notes = []
        for note in kept:
            # Snap to the nearest of the 12 pitches around the recording's own tuning.
            true = note[2] + (note[6] - reference) / 100.0
            midi = int(round(true))
            notes.append((note[0], note[1], max(0, min(127, midi + settings["transpose"])), note[3], note[4], (true - midi) * 100.0))
        low, high = settings["ignore"]
        notes = [n for n in notes if (low is None or n[2] >= low) and (high is None or n[2] <= high)]
        instrument = settings["instrument"]
        if instrument is not None:
            if settings["in_range"]:
                notes = in_range(notes, instrument)
            if settings["unlikely"]:
                notes = drop_unlikely(notes, instrument)
        if settings.get("classical"):
            notes = classical_tidy(notes)
        if settings.get("single") is not None:
            notes = one_note_at_a_time(notes, settings["single"])
        notes = without_deleted(notes, settings["deleted"], None, settings["transpose"])
        return notes, reference, reliable

    def _apply_notes(self, notes, reference, reliable):
        self.reference_cents = reference
        hertz = 440.0 * 2 ** (reference / 1200.0)
        self.a_box.blockSignals(True)
        self.a_box.setValue(hertz)
        self.a_box.blockSignals(False)
        if self.manual_reference is not None:
            self.a_label.setText(f"Your setting: A = {hertz:.1f} Hz")
        elif reliable:
            self.a_label.setText(f"This recording's A: {hertz:.1f} Hz")
        else:
            self.a_label.setText(f"A is unclear, about {hertz:.1f} Hz. Adjust it below if notes look off.")
        self.notes = notes
        self.piano.set_notes(notes)
        self.staff.single_spans = self._single_for_score()
        self.staff.set_notes(notes)
        self._apply_spacing()
        self._apply_key()

    # ----- one staff per instrument ------------------------------------------
    def show_parts(self, parts):
        """Show these parts, each on its own staff: [(id, name)]. None goes back to the one score."""
        area = self.part_area
        self._shown_parts = list(parts or [])
        wanted = {part: (name, kind, octave) for part, name, kind, octave in (parts or [])}
        if set(wanted) != set(area.sheets):
            while area.column.count():
                widget = area.column.takeAt(0).widget()
                if widget is not None:
                    widget.setParent(None)
                    widget.deleteLater()
            area.sheets = {}
            for part in wanted:
                title = QLabel()
                title.setObjectName(f"title-{part}")
                sheet = StaffWidget()
                sheet.fermatas = list(getattr(self, "_fermatas", []))
                sheet.in_part_area = True  # the wheel scrolls between the instruments
                sheet.proportional = True
                sheet.fixed_step = PART_STEP
                sheet.section_source = self.staff.section_source
                # A selection made (or right-clicked) on one instrument shows only there, so it's plain what a
                # quantize change will affect (owner, 15 Nov). Chosen before it's passed on to the window.
                for name in ("loopDragged", "loopAdjusted"):
                    getattr(sheet, name).connect(lambda *_a, p=part: self.select_part(p))
                for name in ("loopDragged", "loopAdjusted", "loopPreview", "loopCleared", "seekRequested", "beatPicked", "beatClicked", "zoomRequested", "listenDeeperRequested"):
                    getattr(sheet, name).connect(getattr(self.staff, name))
                sheet.contextRequested.connect(lambda *_a, p=part: self.staff.loop[0] is not None and self.select_part(p))
                sheet.contextRequested.connect(lambda seconds, where, p=part: self.staff.partContextRequested.emit(p, seconds, where))
                sheet.beatLineMoved.connect(self.staff.beatLineMoved)
                sheet.tabStringChosen.connect(lambda start, midi, string, p=part: self.tabStringChosen.emit(p, start, midi, string))
                sheet.tab_strings = self._tab_strings_for(part)
                sheet.beatLineMenu.connect(self.staff.beatLineMenu)
                area.column.addWidget(title)
                area.column.addWidget(sheet)
                area.sheets[part] = sheet
            area.column.addStretch()
        for part, (name, kind, octave) in wanted.items():
            sheet = area.sheets[part]
            sheet.written_octave = octave
            keyed = KEYED.get(self.part_keys.get(part))
            sheet.concert_shift = (keyed.semitones, keyed.fifths) if keyed and kind != "drums" else (0, 0)
            sheet._laid_out = None
            area.holder.findChild(QLabel, f"title-{part}").setText(name if not keyed else f"{name} (in {keyed.name.split()[0]})")
            sheet.percussion = kind == "drums"
            sheet.clef = None if kind == "grand" else "treble" if kind == "drums" else kind
            sheet.use_ottava = self.ottava.isChecked() and "guitar" not in name.lower()  # guitar reads ledger lines
            sheet.tab_mode, sheet.tab_tuning = self._tab_for(name) if kind != "drums" else (None, OPEN_STRINGS)
            extra = (22 + 2 * max(0, len(sheet.tab_tuning) - 6) + max(0, sheet._tab_gap() - 10)) if sheet.tab_mode else 0
            sheet.setFixedHeight(((46 if kind == "grand" else 30) + extra) * PART_STEP)
        self._sync_parts()
        self._show_view(self._view_index)

    _all_muted = False  # every instrument's staff is hidden (muted, or not soloed)

    def set_parts_shown(self, names):
        """Mute and Solo (owner, 18 Nov): show the staves of what's heard and hide the rest, without rebuilding them."""
        area = self.part_area
        for part, sheet in area.sheets.items():
            on = part in names
            title = area.holder.findChild(QLabel, f"title-{part}")
            if title is not None:
                title.setVisible(on)
            sheet.setVisible(on)
        self._all_muted = bool(area.sheets) and not any(part in names for part in area.sheets)
        self._show_view(self._view_index)

    deleted = ()  # [(start, midi, part)]: notes the player deleted, saved with the track
    smart_checks = None  # the smart filter's copies: {copy: [[start, midi], ...]}, once worked out

    def _smart_toggled(self, on):
        self.smartRequested.emit(on)
        self.refresh()

    def set_smart_checks(self, checks):
        self.smart_checks = checks
        self.refresh()

    def _smart_kept(self, events):
        """With the smart filter on: only the notes heard in every altered copy."""
        return smart_kept(events, self.smart_checks if self.smart.isChecked() else None)

    def set_tab_strings(self, chosen):
        """The strings the player chose on the tab for this track: [start, midi, part, string]."""
        self.tab_strings = [list(c) for c in chosen or []]
        self.staff.tab_strings = self._tab_strings_for(None)
        self.staff.update()
        for part, sheet in self.part_area.sheets.items():
            sheet.tab_strings = self._tab_strings_for(part)
            sheet.update()

    def _tab_strings_for(self, part):
        """{(start, midi as drawn): string} for the main score (``part`` None) or one instrument."""
        shift = self.transpose if part is None else 0
        return {(round(start, 3), midi + shift): string for start, midi, p, string in getattr(self, "tab_strings", []) if p == part}

    def set_deleted(self, deleted):
        self.deleted = [tuple(d) for d in deleted or []]
        self.refresh()

    def _without_deleted(self, notes, part):
        """Leave out the notes the player deleted from this score (``part`` None) or instrument."""
        return without_deleted(notes, self.deleted, part, self.transpose)

    def set_part_notes(self, part, notes):
        sheet = self.part_area.sheets.get(part)
        if sheet is not None:
            low, high = self.ignore_low.currentData(), self.ignore_high.currentData()
            kept = [n for n in notes if (low is None or n[2] >= low) and (high is None or n[2] <= high)]
            # Snapped to the recording's own tuning as on the main score, keeping how far off each note is (for the colours).
            reference = self.reference_cents
            notes = []
            for n in kept:
                true = n[2] + ((n[6] if len(n) > 6 else 0.0) - reference) / 100.0
                midi = int(round(true))
                notes.append((n[0], n[1], midi, n[3], n[4], (true - midi) * 100.0))
            sheet.single_spans = self.single_for(part)
            sheet.set_notes(self._without_deleted(notes, part))  # as shown, so a deleted note stays deleted
            if not sheet.tab_mode:  # as tall as its highest and lowest notes need, so none is cut off
                reach = sheet.steps_from_middle() if sheet.clef else sheet.grand_reach()
                sheet.setFixedHeight(max(30 if sheet.clef else 46, 2 * (reach + 6)) * PART_STEP)

    def part_notes(self):
        """Each instrument on the score now: [(name, notes)]."""
        titles = {part: self.part_area.holder.findChild(QLabel, f"title-{part}").text() for part in self.part_area.sheets}
        return [(titles[part], sheet.written_notes(), sheet.clef, sheet.written_octave) for part, sheet in self.part_area.sheets.items() if sheet.notes]

    def _show_beats_toggled(self, on):
        self.settings.setValue("notes/show_beats", on)
        self.set_beat_lines(on, self.staff.locked_beats)

    def set_beat_lines(self, on, locked):
        """Show beats on or off, and which beat 1s are the player's (solid), for the score and every instrument's staff."""
        for sheet in [self.staff] + list(self.part_area.sheets.values()):
            sheet.show_beat_lines = on
            sheet.locked_beats = set(locked)
            sheet.update()

    def show_bar_lines(self, on):
        """Bar lines on or off, for the score and every instrument's staff, without telling anyone."""
        self.bar_lines_box.blockSignals(True)
        self.bar_lines_box.setChecked(on)
        self.bar_lines_box.blockSignals(False)
        for sheet in [self.staff] + list(self.part_area.sheets.values()):
            sheet.show_bar_lines = on
            sheet._background = None
            sheet.update()

    def set_fermatas(self, times, free=()):
        """Chords held longer than written (between two downbeats the player set): a fermata over each, on every
        staff. ``free`` are the stretches left without bar lines (for exports)."""
        self._fermatas = list(times or [])
        self._free_spans = [tuple(span) for span in free or []]
        for sheet in [self.staff] + list(self.part_area.sheets.values()):
            if sheet.fermatas != self._fermatas:
                sheet.fermatas = list(self._fermatas)
                sheet.update()

    def set_changes(self, key_changes, meter_changes):
        """Key and time signature changes from a bar on, for the score and every instrument's staff."""
        for sheet in [self.staff] + list(self.part_area.sheets.values()):
            sheet.key_changes = list(key_changes)
            sheet.meter_changes = list(meter_changes)
            sheet._laid_out = None
            sheet.update()

    def set_quantize_spans(self, spans):
        """Stretches quantized their own way: the main score takes those for no part, each instrument's staff its own."""
        def mine(part):
            # A selection's own setting first, then the instrument's whole-track one: the first that covers a moment decides.
            chosen = [s for s in spans or [] if s.get("part") == part]
            chosen.sort(key=lambda s: bool(s.get("whole")))
            return [(s["start"], s["end"], s["mode"]) for s in chosen]
        self.staff.quantize_spans = mine(None)
        self.staff._laid_out = None
        self.staff.update()
        for part, sheet in self.part_area.sheets.items():
            sheet.quantize_spans = mine(part)
            sheet.update()

    def pin_view(self, start, end):
        """Keep every staff exactly as it is now while (start, end) is the selection (a beat clicked to repeat it)."""
        for sheet in [self.staff] + list(self.part_area.sheets.values()):
            sheet.pin = (start, end, sheet._frame()) if start is not None else None
            sheet.update()

    def set_loop(self, start, end):
        if start is None:
            self.select_part(None)  # the next selection shows on every instrument until one is picked
        self.staff.set_loop(start, end)
        for sheet in self.part_area.sheets.values():
            sheet.set_loop(start, end)

    selected_part = None  # the instrument whose staff the selection was made on (None: every staff shows it)

    def select_part(self, part):
        self.selected_part = part
        for name, sheet in self.part_area.sheets.items():
            hidden = part is not None and name != part
            if sheet.loop_hidden != hidden:
                sheet.loop_hidden = hidden
                sheet.update()

    def _sync_parts(self):
        staff = self.staff
        for sheet in self.part_area.sheets.values():
            sheet.key, sheet.quantize, sheet.subdivision, sheet.even, sheet.swing = staff.key, staff.quantize, staff.subdivision, staff.even, staff.swing
            if sheet.percussion:
                sheet.key, sheet.quantize = 0, True  # drums: no key, always on the beat grid
            sheet.no_tails, sheet.extended, sheet.compound = staff.no_tails, staff.extended, staff.compound
            sheet.show_beat_lines, sheet.locked_beats = staff.show_beat_lines, staff.locked_beats
            # The chord boxes and Chords: choice reach every instrument's staff (owner, 3 Dec 2026: ticking them
            # changed nothing on a split track), and so does the iReal Pro chart.
            sheet.show_chords, sheet.chord_source, sheet.ireal_chords = staff.show_chords, staff.chord_source, staff.ireal_chords
            sheet.sound_shift = staff.sound_shift
            sheet.picking = staff.picking
            sheet.update()
            sheet.show_true_pitch, sheet.mark_threshold, sheet.mark_color = staff.show_true_pitch, staff.mark_threshold, staff.mark_color
            sheet.mark_arrows, sheet.mark_cents = staff.mark_arrows, staff.mark_cents
            sheet.pixels_per_second = staff.pixels_per_second
            sheet.view_time = staff.view_time
            sheet.loop = staff.loop
            sheet.loop_zoom = staff.loop_zoom
            sheet.loop_hidden = self.selected_part is not None and sheet is not self.part_area.sheets.get(self.selected_part)
            sheet._laid_out = None
            sheet.set_grid(staff.beats, staff.bars, staff.bpm)

    def set_playhead(self, seconds, playing):
        if self.stack.currentWidget() is self.waiting_page:
            return  # nothing to follow while the notes are still being found
        if playing or abs(seconds - getattr(self, "_last_playhead", seconds)) > 1e-3:
            # Playing (or a jump) brings every staff back to the music from wherever the scroll bar took it.
            for sheet in [self.staff] + list(self.part_area.sheets.values()):
                sheet.browsing = False
        self._last_playhead = seconds
        self.stack.currentWidget().set_playhead(seconds, playing)
        if self.stack.currentWidget() in (self.staff, self.part_area):
            self._sync_scroll()

    def _export_microtonal(self):
        """Microtonal mode: a PDF of the line (and notes, if shown), or MusicXML of the notes with quarter-tone accidentals."""
        page = self.pitch_page
        if not page.has_line():
            QMessageBox.information(self, "Export", "No pitch line yet.")
            return
        choice, chosen = QInputDialog.getItem(self, "Export", "Save as:", ["PDF of the pitch line", "MusicXML of the notes (quarter tones)"], 0, False)
        if not chosen:
            return
        pdf = choice.startswith("PDF")
        low, high = self.selection if self.selection else (0.0, None)
        suffix = ".pdf" if pdf else ".musicxml"
        path, _ = QFileDialog.getSaveFileName(self, "Export", f"{self.title} microtonal{suffix}", f"*{suffix}")
        if not path:
            return
        try:
            if pdf:
                page.export_pdf(path, self.title, low, high)
            else:
                from src.features.pitch_line import pitch_xml, quarter_tone_notes
                canvas = page.canvas
                notes = canvas.notes if canvas.show_notes else quarter_tone_notes(np.arange(len(canvas.midi)) * canvas.hop, canvas.midi)
                notes = [(a, b, n + canvas.transpose, m + canvas.transpose) for a, b, n, m in notes if a >= low and (high is None or a < high)]
                if not notes:
                    QMessageBox.information(self, "Export", "No notes here.")
                    return
                bpm = self.staff.bpm or 120.0
                Path(path).write_text(pitch_xml(notes, self.title, 60.0 / bpm, style=canvas.style), encoding="utf-8")
        except Exception as error:
            QMessageBox.critical(self, "Export", f"Could not export: {error}")
            return
        QMessageBox.information(self, "Export", f"Saved {Path(path).name}")

    # ----- export -----------------------------------------------------------
    EXPORTS = (
        ("xml_bars", "MusicXML with bars from the beat", "Opens in MuseScore, Finale, Sibelius, Dorico and Guitar Pro", ".musicxml"),
        ("xml_free", "MusicXML, notes only (no bars)", "The notes in order, without a time signature", ".musicxml"),
        ("midi_bars", "MIDI, quantized with bars", "Lined up on the beat, so bars show in notation programs", ".mid"),
        ("midi_free", "MIDI as played", "Exact timing, at the chosen tempo", ".mid"),
        ("pdf", "PDF of the score (portrait, 4 bars a line)", "Printable pages, as the staff looks here", ".pdf"),
    )

    def export_spans(self):
        """Stretches quantized their own way, for exports: the score's, then each instrument's (exports put them together)."""
        spans = list(self.staff.quantize_spans)
        if self.part_area.sheets:
            for sheet in self.part_area.sheets.values():
                spans += [span for span in sheet.quantize_spans if span not in spans]
        return spans

    def _grid_details(self):
        """(beats, beats per bar, first downbeat index) from the staff's bar lines."""
        staff = self.staff
        bars = sorted(staff.bars)
        per_bar = int(np.median(np.diff(bars))) if len(bars) > 2 else 4
        return staff.beats, max(1, per_bar), bars[0] if bars else 0

    def _export_dialog(self):
        if self._view_index == 2:
            self._export_microtonal()
            return
        from PySide6.QtWidgets import QDialog, QRadioButton, QButtonGroup
        dialog = QDialog(self)
        dialog.setWindowTitle("Export notes")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("<b>Format</b>"))
        formats = QButtonGroup(dialog)
        for index, (kind, name, hint, _suffix) in enumerate(self.EXPORTS):
            button = QRadioButton(name)
            button.setToolTip(hint)
            formats.addButton(button, index)
            layout.addWidget(button)
            note = QLabel(hint)
            note.setStyleSheet("color: gray; margin-left: 24px;")
            layout.addWidget(note)
        remembered = self.settings.value("notes/export_kind", "xml_bars", type=str)
        kinds = [item[0] for item in self.EXPORTS]
        formats.button(kinds.index(remembered) if remembered in kinds else 0).setChecked(True)
        layout.addWidget(QLabel("<b>What to export</b>"))
        layout.addWidget(QLabel("<b>Write for</b>"))
        written_for = QComboBox()
        written_for.addItem("As it sounds (concert pitch)", None)
        for name in KEYED:
            written_for.addItem(name, name)
        current = self.score_key.currentData()
        written_for.setCurrentIndex(max(0, written_for.findData(current)) if current else 0)
        written_for.setToolTip("PDF and MusicXML can be written in the key of a transposing instrument")
        layout.addWidget(written_for)
        whole = QRadioButton("The whole track")
        selection = QRadioButton("The selected loop")
        selection.setEnabled(bool(self.selection))
        (selection if self.selection else whole).setChecked(True)
        layout.addWidget(whole)
        layout.addWidget(selection)
        if not self.staff.beats:
            warning = QLabel("No beat has been found yet, so bars use a steady tempo. Use Beat first for bars that follow the music.")
            warning.setWordWrap(True)
            layout.addWidget(warning)
        buttons = QHBoxLayout()
        buttons.addStretch()
        go, cancel = QPushButton("Export…"), QPushButton("Cancel")
        go.setDefault(True)
        go.clicked.connect(dialog.accept)
        cancel.clicked.connect(dialog.reject)
        buttons.addWidget(go)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        kind, _name, _hint, suffix = self.EXPORTS[formats.checkedId()]
        self.settings.setValue("notes/export_kind", kind)
        self._write_for = KEYED.get(written_for.currentData())
        low, high = self.selection if selection.isChecked() and self.selection else (0.0, float("inf"))
        source = sorted(n for _name, part, _clef, _octave in self.part_notes() for n in part) if self.part_area.sheets else self.notes
        notes = [n for n in source if low <= n[0] < high]
        if not notes:
            QMessageBox.information(self, "Export", "No notes found here yet.")
            return
        what = "selection" if selection.isChecked() else "notes"
        path, _ = QFileDialog.getSaveFileName(self, "Export notes", f"{self.title} {what}{suffix}", f"*{suffix}")
        if not path:
            return
        try:
            self._export(kind, path, notes, low if low > 0 else None, high if high < float("inf") else None)
        except Exception as error:
            QMessageBox.critical(self, "Export", f"Could not export: {error}")
            return
        QMessageBox.information(self, "Export", f"Saved {Path(path).name}")

    def create_lead_sheet(self, start, end):
        """Lead sheet from a selection (owner, 16 Nov): the melody, one note at a time, with chord symbols from every
        instrument, trimmed to whole bars; then saved as MusicXML."""
        from PySide6.QtWidgets import QDialog, QFormLayout, QDialogButtonBox
        from src.features.lead_sheet import lead_sheet, clef_for
        from src.features.score_export import Grid, music_xml
        staff = self.staff
        if len(staff.beats) < 2 or not staff.bars:
            QMessageBox.information(self, "Lead sheet", "A lead sheet needs the beat and bar lines: use Beat first.")
            return
        parts = [(name, notes) for name, notes, _clef, _octave in self.part_notes()] if self.part_area.sheets else []
        everything = sorted(n for _name, notes in parts for n in notes) if parts else list(self.notes)
        if not [n for n in everything if start <= n[0] < end]:
            QMessageBox.information(self, "Lead sheet", "No notes found in the selection yet.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Create lead sheet")
        form = QFormLayout(dialog)
        melody_from = QComboBox()
        for name, notes in parts:
            melody_from.addItem(name, name)
        melody_from.addItem("The whole recording", None)
        lowered = [name.lower() for name, _notes in parts]
        guess = next((i for i, name in enumerate(lowered) if any(w in name for w in ("vocal", "voice", "sax", "trumpet", "melody", "lead"))), 0)
        melody_from.setCurrentIndex(guess)
        melody_from.setToolTip("Which instrument plays the melody. Split the instruments first for the cleanest melody; "
                               "the chords always come from every instrument.")
        form.addRow("Melody from", melody_from)
        bars_box = QSpinBox()
        bars_box.setRange(0, 256)
        bars_box.setSpecialValueText("Guess")
        bars_box.setToolTip("How many bars the tune is (32 for most standards), or Guess: the selection is trimmed to "
                            "whole bars, leaving out an empty bar at either end")
        form.addRow("Bars in the tune", bars_box)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        save = buttons.addButton("Export as MusicXML…", QDialogButtonBox.ButtonRole.AcceptRole)
        save.setDefault(True)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        chosen = melody_from.currentData()
        melody = next((notes for name, notes in parts if name == chosen), None) if chosen else list(self.notes)
        line, chords, lo, hi = lead_sheet(melody or [], everything, list(staff.beats), set(staff.bars), start, end,
                                          staff.key, bars_box.value() or None)
        if not line:
            QMessageBox.information(self, "Lead sheet", "No melody notes in that part of the selection.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export lead sheet", f"{self.title} lead sheet.musicxml", "*.musicxml")
        if not path:
            return
        beats, per_bar, first_bar = self._grid_details()
        self.busyChanged.emit(True)
        try:
            text = music_xml(line, Grid(beats, staff.bpm or 120.0, origin=lo), f"{self.title} (lead sheet)", staff.key,
                             per_bar, 4, first_bar, bars=True, bpm=staff.bpm, chords=chords, clef=clef_for(line),
                             compound=staff.compound, key_changes=staff.key_changes)
            Path(path).write_text(text, encoding="utf-8")
        except Exception as error:
            QMessageBox.critical(self, "Lead sheet", f"Could not export: {error}")
            return
        finally:
            self.busyChanged.emit(False)
        QMessageBox.information(self, "Lead sheet", f"Saved {Path(path).name}: {len(line)} melody notes and "
                                                    f"{len(chords)} chord symbols over {round((hi - lo) / (beats[1] - beats[0]) / per_bar) if len(beats) > 1 else '?'} bars.")

    def _export(self, kind, path, notes, low, high):
        # Better a pause and a spinning cursor than stuttering.
        self.busyChanged.emit(True)
        try:
            self._write_export(kind, path, notes, low, high)
        finally:
            self.busyChanged.emit(False)

    def _write_export(self, kind, path, notes, low, high):
        from src.features.score_export import Grid, music_xml, quantized_midi, span_rules
        notes = self.staff.written_notes(notes)  # Single note: one note per written spot, as on screen
        beats, per_bar, first_bar = self._grid_details()
        bpm = self.staff.bpm or 120.0
        grid = Grid(beats, bpm, origin=notes[0][0])
        key, transpose, chords = self.staff.key, None, self.staff.shown_chords(wait=True) if self.staff.show_chords else None
        instrument = self._write_for if kind in ("xml_bars", "xml_free", "pdf") else None
        if instrument is not None:
            from src.features.chords import transpose_label
            key = (key + instrument.fifths + 6) % 12 - 6
            transpose = (instrument.semitones, TRANSPOSITION_STEPS[instrument.semitones])
            notes = [(n[0], n[1], n[2] + instrument.semitones) + tuple(n[3:]) for n in notes]
            chords = [(t, transpose_label(label, instrument.semitones, key)) for t, label in chords] if chords else chords
        subdivision = self.subdivision.currentData() if self.quantize.isChecked() else 4
        even, swing = self.even.isChecked(), self.swing.isChecked()
        # What the score shows, bar by bar: stretches quantized their own way, key and time signature changes, bar lines off.
        rules = span_rules(self.export_spans(), even)
        key_changes = [(t, (k + instrument.fifths + 6) % 12 - 6 if instrument is not None else k) for t, k in self.staff.key_changes]
        free = getattr(self, "_free_spans", [])
        bar_times = [beats[i] for i in sorted(self.staff.bars) if 0 <= i < len(beats)] if self.staff.meter_changes or free or self.staff.odd_meters() else None
        if kind in ("xml_bars", "xml_free"):
            text = music_xml(notes, grid, self.title, key, per_bar, subdivision, first_bar,
                             bars=kind == "xml_bars", bpm=self.staff.bpm, even=even, swing=swing,
                             written_octave=self.staff.written_octave if transpose is None else 0,
                             chords=chords, clef=self.staff.clef, compound=self.staff.compound, transpose=transpose,
                             tab=None if transpose else self.tab_mode(), tab_strings=self.staff.tab_strings, tab_tuning=self.staff.tab_tuning,
                             bar_times=bar_times, key_changes=key_changes,
                             rules=rules, bar_lines=self.staff.show_bar_lines, fermatas=self.staff.fermatas,
                             free_spans=free)
            Path(path).write_text(text, encoding="utf-8")
        elif kind == "midi_bars":
            quantized_midi(path, notes, grid, bpm, per_bar, subdivision, first_bar, even=even, swing=swing, compound=self.staff.compound, rules=rules)
        elif kind == "midi_free":
            write_midi(path, [(n[0], n[1], n[2], 30 + int(min(n[3], 1.0) * 97)) for n in notes], self.staff.bpm)
        else:
            self._export_pdf(path, notes[0][0] if low is None else low, notes[-1][1] if high is None else high, notes, key, chords, instrument)

    def _export_pdf(self, path, start, end, written=None, key=None, written_chords=None, instrument=None):
        """Portrait pages, four bars a line, when there is a beat; without one, the staff as it looks."""
        staff = self.staff
        if len(staff.beats) > 1 and staff.bars:
            from src.ui.full_score import ScoreBook
            subdivision = self.subdivision.currentData() if self.quantize.isChecked() else 4
            source = written if written is not None else self.notes
            chosen = [n for n in source if start - 0.05 <= n[0] < end]
            chords = [c for c in (written_chords or []) if start - 0.05 <= c[0] < end] if staff.show_chords else None
            title = f"{self.title} ({instrument.name})" if instrument is not None else self.title
            parts = [{"name": "", "kind": staff.clef or "grand", "notes": chosen, "tab": None if instrument else self.tab_mode(),
                      "tab_strings": dict(staff.tab_strings), "tuning": staff.tab_tuning,
                      "spans": self.export_spans()}]
            if self.part_area.sheets and instrument is None:
                # Each instrument that's on, on its own staff, quantized its own way where set.
                spans = {id(sheet.notes): sheet.quantize_spans for sheet in self.part_area.sheets.values()}
                shifts = [(sheet.concert_shift, sheet.tab_strings) for sheet in self.part_area.sheets.values() if sheet.notes]  # in part_notes' order
                parts = [{"name": name, "kind": clef or "grand", "octave": octave, "tab": self._tab_for(name)[0], "tuning": self._tab_for(name)[1],
                          "notes": [n for n in part if start - 0.05 <= n[0] < end], "spans": spans.get(id(part), []), "shift": shift,
                          "tab_strings": dict(strings)}
                         for (name, part, clef, octave), (shift, strings) in zip(self.part_notes(), shifts)]
            per_bar = int(np.median(np.diff(sorted(staff.bars)))) if len(staff.bars) > 2 else 4
            shift = 0 if instrument is None else instrument.fifths
            key_changes = [(t, (k + shift + 6) % 12 - 6) for t, k in staff.key_changes]
            ScoreBook(parts, staff.beats, staff.bars, staff.bpm, staff.key if key is None else key, per_bar, title,
                      subdivision, self.even.isChecked(), self.swing.isChecked(), chords, start, end, staff.written_octave, staff.compound, staff.use_ottava,
                      key_changes=key_changes, meter_changes=staff.meter_changes, bar_lines=staff.show_bar_lines,
                      fermatas=staff.fermatas).save_pdf(path)
            return
        from PySide6.QtCore import QMarginsF
        from PySide6.QtGui import QPageLayout, QPageSize, QPdfWriter
        writer = QPdfWriter(path)
        writer.setResolution(150)
        writer.setPageLayout(QPageLayout(QPageSize(QPageSize.PageSizeId.Letter), QPageLayout.Orientation.Landscape,
                                         QMarginsF(12, 12, 12, 12), QPageLayout.Unit.Millimeter))
        writer.setTitle(self.title)
        page = writer.pageLayout().paintRectPixels(writer.resolution())
        systems_per_page, title_height = 4, 60
        system_height = (page.height() - title_height) / systems_per_page
        # A copy of the staff, drawn off screen at print size.
        sheet = StaffWidget()
        sheet.show_true_pitch, sheet.mark_threshold = self.staff.show_true_pitch, self.staff.mark_threshold
        sheet.key, sheet.no_tails, sheet.extended = self.staff.key, self.staff.no_tails, self.staff.extended
        sheet.quantize, sheet.subdivision = self.staff.quantize, self.staff.subdivision
        sheet.even, sheet.swing = self.staff.even, self.staff.swing
        sheet.written_octave = self.staff.written_octave
        sheet.clef = self.staff.clef
        sheet.compound = self.staff.compound
        sheet.use_ottava = self.staff.use_ottava
        sheet.show_chords = self.staff.show_chords
        sheet.fixed_chords = self.staff.shown_chords(wait=True)
        sheet.set_grid(self.staff.beats, self.staff.bars, self.staff.bpm)
        sheet.set_tap_marks(self.staff.tap_marks)
        sheet.fermatas = list(self.staff.fermatas)
        sheet.set_notes([n for n in self.notes if start - 0.05 <= n[0] < end])
        sheet.playhead = -1.0
        sheet.resize(int(page.width()), int(system_height))
        sheet._layout()
        # Each line holds four bars when bars are known, otherwise a few seconds.
        beats, per_bar, first_bar = self._grid_details()
        bar_times = [beats[i] for i in sorted(self.staff.bars) if start - 1e-3 <= beats[i] <= end] if beats else []
        if len(bar_times) >= 2:
            edges = [start] + [t for t in bar_times[4::4] if t > start + 0.5] + [end]
        else:
            seconds = max(2.0, (page.width() - sheet.MARGIN) / max(self.staff.pixels_per_second, 60))
            edges = [start + i * seconds for i in range(int((end - start) / seconds) + 1)] + [end]
        lines = [(a, b) for a, b in zip(edges, edges[1:]) if b - a > 0.05]
        painter = QPainter(writer)
        title_font = QFont()
        title_font.setPixelSize(36)
        for index, (a, b) in enumerate(lines):
            if index and index % systems_per_page == 0:
                writer.newPage()
            if index % systems_per_page == 0:
                painter.setFont(title_font)
                painter.setPen(INK)
                painter.drawText(QRectF(0, 0, page.width(), title_height), Qt.AlignmentFlag.AlignCenter, self.title)
            painter.save()
            painter.translate(0, title_height + (index % systems_per_page) * system_height)
            sheet.loop = (a, b)
            sheet.fit_exactly = True
            sheet._draw_staves(painter, page.width())
            sheet.draw_notes(painter, printing=True, tempo=index == 0)
            painter.restore()
        painter.end()

    def _copy_list(self):
        QApplication.clipboard().setText("\n".join(f"{format_time(n[0])} {midi_name(n[2])}" for n in self.notes))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.filesDropped.emit(paths)
