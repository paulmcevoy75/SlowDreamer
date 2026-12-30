"""Trainer: two trainers side by side (owner, 21 Nov 2026), each with its own On button; both can run at once.

Transpose (left): plays the selection (or the whole tune) in one key after another, round an interval chosen from a
drop-down (the circle of fifths, which is up in 4ths, backwards, minor 3rds and so on): some intervals don't reach
every key. Every shift is kept within a tritone of the recording's own key, so it sounds as natural as it can.

Rhythm (right): from a slow speed up to a target, in steps, on a curve (fast at first, gentler near the target; the
default), or a steady rise ("frog in a boiling pot").

Each has a graph of its plan (click it to go to that tempo or key; the one playing is bright pink) and its own Hold /
Continuous (stay here until pressed again). One row under both (owner, 22 Nov) has Play (Restart once playing), Pause
(press again to carry on; Space does the same), Stop, the exercise's time (the time left while it plays) and Show new
key. While the Trainer is open it drives the playing; closing it hands back to the usual controls. The next tempo and
key go in as the loop starts again, in the sound engine itself (``AudioEngine.on_loop``).
"""

import logging
import math
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QToolButton, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QMessageBox, QPushButton, QRadioButton, QSizePolicy, QSpinBox, QVBoxLayout, QWidget)

from src.ui.widgets import fit_to_screen

log = logging.getLogger(__name__)  # what the Trainer did, in the app's log: to find out why it stuck on someone's computer

STEPPED, TAPERED, STEADY = "stepped", "tapered", "steady"  # TAPERED is shown as "Curve" (owner, 21 Nov)
# How sharply a curve rises at first: progress = 1 - (1 - time)^power.
CURVES = (("Gentle (more even steps)", 1.6), ("Standard", 2.4), ("Steep start (big early jumps)", 3.6))
DEFAULT_MINUTES = 5.0
# The owner's order (21 Nov). Semitones up each time.
INTERVALS = (("Circle of fifths (up in 4ths)", 5), ("Backwards round the circle (up in 5ths)", 7), ("Minor 3rds", 3),
             ("Major 3rds", 4), ("Tritones", 6), ("Major 2nds", 2), ("Minor 2nds", 1), ("Major 6ths", 9),
             ("Minor 6ths", 8), ("Major 7ths", 11), ("Minor 7ths", 10))
KEY_NAMES = ("C", "D♭", "D", "E♭", "E", "F", "G♭", "G", "A♭", "A", "B♭", "B")
GRAPH_SIZE = (300, 90)  # small enough for a small laptop with the waveform below (owner, 24 Nov; 25 Nov: "The graphs don't have to be so big")
# The least a graph shrinks to, so on a short screen the whole Trainer still fits above the score or waveform rather
# than being covered or scrolled away (owner, 25 Nov: "everything on the screen should shrink so all controls are
# available").
GRAPH_MIN = (150, 84)  # tall enough that the writing in a graph never overlaps (owner, 25 Nov)
ON_STYLE = "QPushButton:checked { background: #2e7d32; color: white; font-weight: 600; }"
NOW = "#ff3fd5"  # the tempo and key playing now: bright pink (owner, 22 Nov: "make the current tempo and key highlight brighter")


def tapered(fraction, power):
    """Progress from start to target after this fraction of the time: fast at first, slower near the end."""
    fraction = min(1.0, max(0.0, fraction))
    return 1.0 - (1.0 - fraction) ** power


def tempo_text(value, values=()):
    """A BPM or % to show: whole numbers, or with decimals when the plan moves by less than one at a time (owner,
    17 Dec 2026: "the displayed beats should include decimals if they are incrementing in smaller amounts than a whole
    beat"); two places when the steps are under a tenth."""
    ordered = sorted({round(float(v), 3) for v in values})
    gaps = [b - a for a, b in zip(ordered, ordered[1:]) if b - a > 1e-6]
    smallest = min(gaps) if gaps else 1.0
    if smallest >= 1 - 1e-6:
        return f"{value:.0f}"
    # As few places as show every step exactly (half beats 100.5, quarter beats 100.25); a curve's uneven steps get
    # one place, or two when they're under a tenth.
    exact = next((d for d in (1, 2) if all(abs(v * 10 ** d - round(v * 10 ** d)) < 1e-6 for v in ordered + [round(float(value), 3)])), None)
    places = exact if exact is not None else 2 if smallest < 0.1 - 1e-6 else 1
    return f"{value:.{places}f}"


def plan(settings, loop_seconds):
    """The repeats: [(start minute, end minute, BPM or %)], plus the curve to draw [(minute, value)].

    ``loop_seconds`` is the loop's length at normal speed: at a slower speed it takes longer.
    """
    start, target = settings["start"], settings["target"]
    reference = settings["reference"]  # the value that is normal speed (the track's BPM, or 100%)
    mode = settings["mode"]
    repeats, curve = [], []
    elapsed = 0.0
    if mode == STEPPED:
        value, step = start, max(0.01, settings["step"])
        direction = 1 if target >= start else -1
        while len(repeats) < 400:
            for _ in range(settings["repeats"]):
                length = loop_seconds * reference / max(value, 1e-6) / 60.0
                repeats.append((elapsed, elapsed + length, value))
                elapsed += length
            if (value - target) * direction >= 0:
                break
            value = target if abs(target - value) <= step else value + direction * step
        curve = [point for a, b, v in repeats for point in ((a, v), (b, v))]  # stairs: each speed held for its repeats
    elif mode == TAPERED:
        total = max(0.1, settings["minutes"])
        power = settings["power"]
        while elapsed < total and len(repeats) < 2000:
            value = start + (target - start) * tapered(elapsed / total, power)
            length = loop_seconds * reference / max(value, 1e-6) / 60.0
            repeats.append((elapsed, elapsed + length, value))
            elapsed += length
        curve = [(total * k / 100, start + (target - start) * tapered(k / 100, power)) for k in range(101)]
    else:
        total = max(0.1, settings["minutes"])
        curve = [(0.0, start), (total, target)]
        while elapsed < total and loop_seconds > 0 and len(repeats) < 2000:
            value = start + (target - start) * elapsed / total
            length = loop_seconds * reference / max(value, 1e-6) / 60.0
            repeats.append((elapsed, elapsed + length, value))
            elapsed += length
    return repeats, curve


def fold(semitones):
    """A shift kept within a tritone of the original: -6 to +5 semitones."""
    value = semitones % 12
    return value - 12 if value >= 6 else value


def key_cycle(step):
    """The shifts round an interval from the original key until it comes back: [0, ...]."""
    shifts, value = [0], 0
    for _ in range(11):
        value = (value + step) % 12
        if value == 0:
            break
        shifts.append(fold(value))
    return shifts


def key_plan(step, each):
    """One shift for each time through: every key of the cycle ``each`` times."""
    return [shift for shift in key_cycle(step) for _ in range(max(1, each))]


MINOR_NAMES = ("C", "C\u266f", "D", "E\u266d", "E", "F", "F\u266f", "G", "G\u266f", "A", "B\u266d", "B")  # as minor keys are named


def tonic_name(fifths, shift, minor=False):
    """The key's name a shift reaches from the key signature (sharps positive): "F", or with ``minor`` the relative
    minor of that key signature, "Dm" (owner, 25 Nov: a "minor key" box)."""
    if minor:
        return MINOR_NAMES[(7 * fifths + 9 + shift) % 12] + "m"
    return KEY_NAMES[(7 * fifths + shift) % 12]


def key_name(fifths, shift, minor=False):
    """The key a shift reaches from the score's key (a key signature, sharps positive), e.g. "F (+5)"."""
    name = tonic_name(fifths, shift, minor)
    return f"{name} ({shift:+d})" if shift else f"{name} (as recorded)"


def plan_minutes(settings, loop_seconds):
    """How long a Rhythm plan takes, in minutes."""
    repeats, _curve = plan(settings, loop_seconds)
    return repeats[-1][1] if repeats else 0.0


def both_minutes(settings, keys, loop_seconds):
    """Both trainers on (owner, 22 Nov): Rhythm moves on each time through, and so does Transpose; once the Rhythm plan
    is done the rest of the keys go round at the target. How long the whole thing takes, in minutes."""
    repeats, _curve = plan(settings, loop_seconds)
    total = repeats[-1][1] if repeats else 0.0
    left = keys - len(repeats)
    if left > 0:
        total += left * loop_seconds * settings["reference"] / max(settings["target"], 1e-6) / 60.0
    return total


def minutes_to_fit(settings, keys, loop_seconds):
    """The practice time a Curve or Steady rise needs so every key gets a time through before it reaches the target."""
    if settings["mode"] == STEPPED or len(plan(settings, loop_seconds)[0]) >= keys:
        return None
    low, high = settings["minutes"], 240.0
    if len(plan(dict(settings, minutes=high), loop_seconds)[0]) < keys:
        return high
    for _ in range(30):
        middle = (low + high) / 2
        if len(plan(dict(settings, minutes=middle), loop_seconds)[0]) >= keys:
            high = middle
        else:
            low = middle
    return math.ceil(high * 2) / 2  # to the half minute


def clock(minutes):
    """5.5 -> "5:30"."""
    seconds = max(0, int(round(minutes * 60)))
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else f"{seconds // 60}:{seconds % 60:02d}"



class _Graph(QWidget):
    """A plan drawn as blocks; a click picks the nearest block (``picked``). Dimmed, and deaf to clicks, while its trainer
    is off (owner, 25 Nov: "when transpose is off, you can still click in a box to transpose to that key")."""

    picked = Signal(int)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(*GRAPH_MIN)
        self.now = None
        self._centres = []
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Click to go to that point of the plan")

    def sizeHint(self):
        return QSize(*GRAPH_SIZE)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or not self._centres or not self.isEnabled():
            return
        x, y = event.position().x(), event.position().y()
        best = min(range(len(self._centres)), key=lambda i: (self._centres[i][0] - x) ** 2 + 0.25 * (self._centres[i][1] - y) ** 2)
        self.picked.emit(best)

    @staticmethod
    def band(scale):
        """The height of the strip along the top that the name of the one playing is written in."""
        return 16.0 * scale + 6.0

    def paint_off(self, p):
        """Greyed over while the trainer is off."""
        if not self.isEnabled():
            p.fillRect(self.rect(), QColor(30, 30, 46, 150))

    def _label_above(self, p, rect, text, scale=1.0, left=0.0):
        """The one playing, written in the strip along the top over its block: never on the blocks, the curve or the
        numbers up the side (owner, 25 Nov: "don't let it squash so much that overlaps happen"). Returns its box."""
        p.save()
        p.setPen(QColor(NOW))
        font = QFont(p.font())
        font.setBold(True)
        if scale != 1.0:
            font.setPixelSize(int(round(QFontMetrics(p.font()).height() * 0.8 * scale)))
        p.setFont(font)
        height = 16.0 * scale
        width = max(60.0, p.fontMetrics().horizontalAdvance(text) + 10.0)
        box = QRectF(rect.center().x() - width / 2, 2.0, width, height)
        box.moveLeft(max(left, min(self.width() - width, box.left())))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        p.restore()
        return box


class PlanGraph(_Graph):
    """BPM (or %) up the side, minutes across, the curve, and a block for each repeat; the one playing in green with
    its tempo above it."""

    def __init__(self):
        super().__init__()
        self.repeats, self.curve, self.unit = [], [], "BPM"

    def show_plan(self, repeats, curve, unit):
        self.repeats, self.curve, self.unit = repeats, curve, unit
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#1e1e2e"))
        self._centres = []
        if not self.curve and not self.repeats:
            return
        short = self.height() < 130  # a small screen: a smaller tempo over the block and fewer numbers up the side
        scale = 1.3 if short else 2.0
        left, right, top, bottom = 52, self.width() - 12, self.band(scale) + 4, self.height() - 22
        values = [v for _t, v in self.curve] + [r[2] for r in self.repeats]
        low, high = min(values), max(values)
        if high - low < 1:
            low, high = low - 1, high + 1
        pad = 0.08 * (high - low)
        low, high = low - pad, high + pad
        end = max([t for t, _v in self.curve] + [r[1] for r in self.repeats] + [0.1])
        x = lambda t: left + (right - left) * t / end
        y = lambda v: bottom - (bottom - top) * (v - low) / (high - low)
        p.setPen(QPen(QColor("#45475a"), 1))
        p.drawLine(QPointF(left, bottom), QPointF(right, bottom))
        p.drawLine(QPointF(left, top), QPointF(left, bottom))
        p.setPen(QColor("#a6adc8"))
        levels = 3 if short else 5
        for k in range(levels):
            value = low + (high - low) * k / (levels - 1)
            mark = min(max(y(value) - 8, top - 8), bottom - 16)  # inside the side column, clear of the minutes under it
            p.drawText(QRectF(0, mark, left - 6, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       tempo_text(value, [low + (high - low) * j / (levels - 1) for j in range(levels)]))
        step = max(1, math.ceil(end / 6))
        for minute in range(0, int(end) + 1, step):
            p.drawText(QRectF(max(left - 8, x(minute) - 20), bottom + 4, 40, 16), Qt.AlignmentFlag.AlignCenter, f"{minute}m")
        p.drawText(QRectF(0, 2, left - 6, 16), Qt.AlignmentFlag.AlignRight, self.unit)  # in the side column
        if self.curve:
            p.setPen(QPen(QColor("#89b4fa"), 2))
            p.drawPolyline(QPolygonF([QPointF(x(t), y(v)) for t, v in self.curve]))
        p.setPen(Qt.PenStyle.NoPen)
        current = None
        for index, (start, finish, value) in enumerate(self.repeats):
            tall = 8 if index == self.now else 4
            rect = QRectF(x(start), y(value) - tall / 2, max(2.0, x(finish) - x(start) - 1), tall)
            self._centres.append((rect.center().x(), rect.center().y()))
            p.setBrush(QColor(NOW) if index == self.now else QColor("#f9e2af"))
            p.drawRect(rect)
            if index == self.now:
                current = (rect, value)
        if current is not None:
            self._label_above(p, current[0], f"{tempo_text(current[1], [r[2] for r in self.repeats])} {self.unit}", scale=scale, left=left)  # twice as large (owner, 24 Nov)
        self.paint_off(p)


class KeyGraph(_Graph):
    """The keys to come: a block for each time through, up or down from the recording's key; the one playing green."""

    def __init__(self):
        super().__init__()
        self.shifts, self.fifths, self.minor = [], 0, False

    def show_plan(self, shifts, fifths, minor=None):
        self.shifts, self.fifths = shifts, fifths
        if minor is not None:
            self.minor = minor
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#1e1e2e"))
        self._centres = []
        if not self.shifts:
            return
        left, right, top, bottom = 52, self.width() - 12, self.band(1.0) + 14, self.height() - 14
        y = lambda shift: bottom - (bottom - top) * (shift + 6.5) / 12.0
        p.setPen(QPen(QColor("#45475a"), 1))
        p.drawLine(QPointF(left, bottom), QPointF(right, bottom))
        p.drawLine(QPointF(left, top), QPointF(left, bottom))
        p.drawLine(QPointF(left, y(0)), QPointF(right, y(0)))
        p.setPen(QColor("#a6adc8"))
        for shift in ((-6, 0, 5) if bottom - top < 70 else (-6, -3, 0, 3, 5)):
            p.drawText(QRectF(0, y(shift) - 8, left - 6, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{shift:+d}")
        width = (right - left) / len(self.shifts)
        current = None
        # Each key's name inside its block, the block tall enough for it (owner, 25 Nov: "put the name of the key in the
        # box instead of below it and make the box large enough to display that letter").
        name_font = QFont(p.font())
        name_font.setBold(True)
        name_font.setPixelSize(max(9, min(15, int((bottom - top) / 7))))
        tall = QFontMetrics(name_font).height() + 2
        index = 0
        while index < len(self.shifts):
            shift, run = self.shifts[index], self._run(index)
            for i in range(index, index + run):
                rect = QRectF(left + i * width + 1, y(shift) - tall / 2, max(2.0, width - 2), tall)
                self._centres.append((rect.center().x(), rect.center().y()))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(NOW) if i == self.now else QColor("#f9e2af"))
                p.drawRect(rect)
                if i == self.now:
                    current = (rect, shift)
            whole = QRectF(left + index * width + 1, y(shift) - tall / 2, width * run - 2, tall)
            name = tonic_name(self.fifths, shift, self.minor)
            p.setFont(name_font)
            if QFontMetrics(name_font).horizontalAdvance(name) <= whole.width() + 2:
                p.setPen(QColor("#1e1e2e"))
                p.drawText(whole, Qt.AlignmentFlag.AlignCenter, name)
            index += run
        p.setFont(self.font())
        taken = (self._label_above(p, current[0], key_name(self.fifths, current[1], self.minor), left=left)
                 if current is not None else None)
        heading = QRectF(left + 6, 2, p.fontMetrics().horizontalAdvance("Semitones from the recording") + 4, 16)
        if taken is None or not heading.intersects(taken):  # the heading only where the key playing isn't
            p.setPen(QColor("#a6adc8"))
            p.drawText(heading, Qt.AlignmentFlag.AlignLeft, "Semitones from the recording")
        self.paint_off(p)

    def _run(self, index):
        """How many times through in a row are in the key at ``index``."""
        count = 1
        while index + count < len(self.shifts) and self.shifts[index + count] == self.shifts[index]:
            count += 1
        return count


def _narrow(combo, letters=12):
    """A drop-down that doesn't make the Trainer wider than a small laptop's screen (owner, 25 Nov: "the right side of
    the screen is getting cut off in the trainer on a small laptop 13 inch"); its list still shows each choice in full."""
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(letters)
    return combo


def _widen_list(combo):
    combo.view().setMinimumWidth(combo.view().sizeHintForColumn(0) + 24)


class _Line(QLabel):
    """One line of text that never wraps or widens the Trainer (a wrapping line kept the whole Trainer at its full
    height, so the graphs couldn't shrink); what doesn't fit is in its tip."""

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def setText(self, text):
        super().setText(text)
        self.setToolTip(text)


class _Fields(QGridLayout):
    """Settings two to a row (label, box, label, box); ``labelForField`` as on a form."""

    def __init__(self):
        super().__init__()
        self.setHorizontalSpacing(6)
        self.setVerticalSpacing(3)
        self.setColumnStretch(1, 1)
        self.setColumnStretch(3, 1)
        self._labels = {}

    def put(self, row, column, text, widget, tip=""):
        label = QLabel(text)
        if tip:
            label.setToolTip(tip)
            widget.setToolTip(tip)
        self.addWidget(label, row, 2 * column)
        self.addWidget(widget, row, 2 * column + 1)
        self._labels[widget] = label

    def labelForField(self, widget):
        return self._labels[widget]


class _Section(QFrame):
    """One trainer's column: On, settings, graph and its own Hold. Play, Pause and Stop are one shared row under both
    (owner, 22 Nov); ``play``, ``pause`` and ``stop`` here are those shared buttons."""

    title = ""
    hold_text = "Hold"
    beside_middle = "left"  # which side of this box the shared controls are on: its name and On switch go that side

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setFrameShape(QFrame.Shape.StyledPanel)
        # One slim row on top: the name, its On switch and the plan in a few words; then the graph; then the settings
        # in two rows at the bottom, near the shared controls (owner, 25 Nov: "The on switches take up a lot of room on
        # that row ... all the drop downs could be on one line or at most two ... all the controls could be below the
        # graphs, so they would be near the other controls").
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(6, 4, 6, 4)
        self.layout_.setSpacing(3)
        top = QHBoxLayout()
        heading = QLabel(self.title)
        heading.setStyleSheet("font-size: 15px; font-weight: 600;")
        self.power = QPushButton("Off")
        self.power.setCheckable(True)
        self.power.setStyleSheet(ON_STYLE)
        self.power.setToolTip(f"Turn the {self.title.lower()} trainer on or off")
        self.power.setFixedWidth(46)
        self.power.toggled.connect(self._power_toggled)
        self.summary = _Line()
        self.summary.setStyleSheet("color: #a6adc8;")
        # The name and On switch beside the shared controls, the plan in words on the far side (owner, 25 Nov: "Move
        # Transpose all the way to the right of its box so that it's next to the controls, move the text to the left").
        if self.beside_middle == "right":
            self.summary.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            top.addWidget(self.summary, 1)
            top.addWidget(heading)
            top.addWidget(self.power)
        else:
            top.addWidget(heading)
            top.addWidget(self.power)
            top.addWidget(self.summary, 1)
            top.addSpacing(24)  # the Trainer's close cross sits in the top right corner
        self.top_row = top
        self.layout_.addLayout(top)
        self.fields = _Fields()
        self.held = False
        self.index = 0  # the time through playing now (or to start from)
        self.done = False

    def add_graph(self, graph):
        """The graph under the top row, then the settings under it."""
        self.graph = graph
        graph.picked.connect(self.jump)
        self.layout_.addWidget(graph, 1)
        self.layout_.addLayout(self.fields)

    def add_buttons(self):
        self.hold = QPushButton(self.hold_text)
        self.hold.setCheckable(True)
        self.hold.setStyleSheet(ON_STYLE)
        self.hold.setToolTip("Stay here (this tempo or key) until pressed again")
        self.hold.toggled.connect(self._hold_toggled)
        self.top_row.addWidget(self.hold)
        self.hold.hide()  # one shared "Hold this" between both trainers drives it (owner, 24 Nov)
        self.play, self.pause, self.stop = self.owner.btn_play, self.owner.btn_pause, self.owner.btn_stop

    def is_on(self):
        return self.power.isChecked()

    def set_on(self, on):
        self.power.setChecked(on)

    def _power_toggled(self, on):
        self.power.setText("On" if on else "Off")
        if hasattr(self, "graph") and self.title != "Transpose":
            self.graph.setEnabled(on)  # Transpose's graph picks a key even while it's off
            self.graph.update()
        if self.owner.running:
            if on:
                self.owner.catch_up()  # the other one's pending time round first
                self.owner.pending_pitch = None
                self.owner.manual_shift = None
                # Turned on while the other one plays: it starts from its beginning now (its plan was empty, and the
                # next time round failed).
                self.begin()
            else:
                self.finish()
                self.switched_off()
            self.owner.update_upcoming()
        self.owner.sections_changed()

    def switched_off(self):
        """Turned off while playing."""

    def _hold_toggled(self, on):
        self.held = on
        self.owner.update_upcoming()

    def finish(self):
        self.done = True
        self.graph.now = None
        self.graph.update()

    def show_start(self):
        """Not playing: the block Play starts from is lit (owner, 22 Nov: changing the time left nothing lit)."""
        count = len(self.graph.repeats if isinstance(self.graph, PlanGraph) else self.graph.shifts)
        self.graph.now = min(self.index, count - 1) if count else None
        self.graph.update()


class RhythmSection(_Section):
    title = "Rhythm"
    hold_text = "Hold"

    def __init__(self, owner, bpm, speed=1.0):
        super().__init__(owner)
        self.unit = "BPM" if bpm else "%"
        self.reference = bpm or 100.0
        # Owner, 24 Nov 2026: the target is the piece at full speed, the start the speed it plays at now (60% when that
        # is already full speed, so there is somewhere to start from).
        now = self.reference * speed if speed < 0.995 else self.reference * 0.6
        modes = QHBoxLayout()
        self.stepped = QRadioButton("Stepped")
        self.tapered = QRadioButton("Curve")
        self.steady = QRadioButton("Steady rise")
        self.tapered.setChecked(True)  # the default (owner, 21 Nov)
        for button in (self.stepped, self.tapered, self.steady):
            button.toggled.connect(self.changed)
            modes.addWidget(button)
        modes.addStretch()
        self.explain = QLabel()  # what the chosen way does: the tip on each way and on the graph, taking no room
        form = self.fields
        self.start = self._number(round(now))
        self.target = self._number(round(self.reference))
        self.repeats = QSpinBox()
        self.repeats.setRange(1, 50)
        self.repeats.setValue(3)
        self.repeats.valueChanged.connect(self.changed)
        # Faster by can be part of a beat, as 0.5 BPM (owner, 17 Dec 2026)
        self.step = QDoubleSpinBox()
        self.step.setDecimals(1)
        self.step.setRange(0.1, 999)
        self.step.setSingleStep(0.5)
        self.step.setValue(max(1, round(self.reference * 0.05)))
        self.step.valueChanged.connect(self.changed)
        self.minutes = QDoubleSpinBox()
        self.minutes.setRange(0.5, 240)
        self.minutes.setValue(DEFAULT_MINUTES)
        self.minutes.setSuffix(" min")
        self.minutes.valueChanged.connect(self.changed)
        self.curve = _narrow(QComboBox(), 7)
        for label, power in CURVES:
            self.curve.addItem(label, power)
        _widen_list(self.curve)
        self.curve.setCurrentIndex(1)
        self.curve.currentIndexChanged.connect(self.changed)
        self.form = form
        self.add_graph(PlanGraph())
        form.addLayout(modes, 0, 0, 1, 4)
        form.put(1, 0, f"Start ({self.unit})", self.start)
        form.put(1, 1, f"Target ({self.unit})", self.target)
        form.put(2, 0, "Times each", self.repeats, "Play the loop this many times at each speed")
        form.put(2, 1, f"Faster by ({self.unit})", self.step, "Then go faster by this much")
        form.put(3, 0, "Practice time", self.minutes)
        form.put(3, 1, "Shape", self.curve)
        self.add_buttons()
        self.plan = []
        self.elapsed = 0.0
        self.set_on(True)

    def _explain(self, text):
        self.explain.setText(text)
        for widget in (self.stepped, self.tapered, self.steady):
            widget.setToolTip(text)
        self.graph.setToolTip(text + "\nClick to go to that point of the plan")

    def _number(self, value, minimum=1):
        box = QSpinBox()
        box.setRange(minimum, 999)
        box.setValue(int(value))
        box.valueChanged.connect(self.changed)
        return box

    def mode(self):
        return STEPPED if self.stepped.isChecked() else TAPERED if self.tapered.isChecked() else STEADY

    def settings(self):
        return {"mode": self.mode(), "start": float(self.start.value()), "target": float(self.target.value()), "reference": self.reference,
                "repeats": self.repeats.value(), "step": float(self.step.value()), "minutes": self.minutes.value(),
                "power": self.curve.currentData()}

    def needs_loop(self):
        return self.mode() != STEADY

    def changed(self, *_args):
        if not hasattr(self, "graph"):
            return  # still being built
        mode = self.mode()
        for widget, shown in ((self.repeats, mode == STEPPED), (self.step, mode == STEPPED), (self.minutes, mode != STEPPED), (self.curve, mode == TAPERED)):
            widget.setVisible(shown)
            self.form.labelForField(widget).setVisible(shown)
        self._explain({
            STEPPED: "Plays the loop a few times at each speed, then a little faster, up to the target.",
            TAPERED: "Rises over the time you choose on a curve: big jumps at first, smaller and smaller near the target, "
                     "where each small increase is harder. The speed changes as each repeat of the loop starts.",
            STEADY: "The speed creeps up continuously over the time you choose, whatever the loop is doing (frog in a "
                    "boiling pot).",
        }[mode])
        length = self.owner.loop_seconds()
        repeats, curve = plan(self.settings(), length or 10.0)
        self.graph.show_plan(repeats, curve, self.unit)
        total = repeats[-1][1] if repeats else 0.0
        self.summary.setText(("" if length else "Make a loop first (drag on the waveform or score). ") +
                             f"{len(repeats)} repeats, about {total:.1f} minutes.")
        if self.owner.running and self.is_on() and not self.done:
            # A new plan carries on from the same point in the practice (owner, 22 Nov: changing the time left the
            # current tempo unlit), rather than stopping.
            self.plan = repeats
            self.index = next((i for i, r in enumerate(repeats) if r[1] > self.elapsed), len(repeats) - 1) if repeats else 0
            if repeats:
                self._apply()
        else:
            self.show_start()
        self.owner.plan_changed()

    def begin(self, from_index=None):
        self.plan, _curve = plan(self.settings(), self.owner.loop_seconds() or 10.0)
        if not self.plan:
            self.done = True
            return
        self.done = False
        self.index = min(from_index or 0, len(self.plan) - 1)
        self.elapsed = self.plan[self.index][0]
        self._apply()

    def value_at(self, index):
        return self.plan[index][2] if 0 <= index < len(self.plan) else None

    def ahead(self, k):
        """The speed ``k`` times round from now (fraction of normal), or None if it stays as it is."""
        if self.done or self.held or self.mode() == STEADY:
            return None
        index = self.index + k
        return self.plan[index][2] / self.reference if index < len(self.plan) else None

    def upcoming(self):
        """The speed for the next time through (fraction of normal), or None if it stays as it is."""
        if self.done or self.held or self.mode() == STEADY or self.index + 1 >= len(self.plan):
            return None
        return self.plan[self.index + 1][2] / self.reference

    def _apply(self):
        value = self.plan[self.index][2] if self.mode() != STEADY else self._steady_value()
        self.owner.set_speed(value / self.reference)
        self.owner.status(f"Trainer: {self._text(value)} {self.unit}")
        self.graph.now = self.index
        self.graph.update()
        self.owner.update_upcoming()

    def _text(self, value):
        return tempo_text(value, [r[2] for r in (self.plan or self.graph.repeats or [])])

    def _steady_value(self):
        settings = self.settings()
        fraction = min(1.0, self.elapsed / max(0.1, settings["minutes"]))
        return settings["start"] + (settings["target"] - settings["start"]) * fraction

    def jump(self, index):
        """A click on the graph: go to that repeat's tempo (or start there)."""
        if not self.graph.repeats:
            return
        self.owner.catch_up()
        index = max(0, min(index, len(self.graph.repeats) - 1))
        if self.owner.running and self.is_on():
            # Playing (even after this plan ran out): go to that tempo now and carry on from there.
            if self.done or not self.plan:
                self.plan, _curve = plan(self.settings(), self.owner.loop_seconds() or 10.0)
                self.done = False
            index = min(index, len(self.plan) - 1)
            self.index = index
            self.elapsed = self.plan[index][0]
            self._apply()
            self.owner.picked_while_paused()
        else:
            self.index = index
            self.graph.now = index
            self.graph.update()
            value = self.graph.repeats[index][2]
            self.owner.picked_while_stopped()
            self.owner.status(f"Trainer: Play or Resume starts at {self._text(value)} {self.unit}")

    def repeat_done(self):
        if self.done or self.held or self.mode() == STEADY:
            return
        self.index += 1
        if self.index >= len(self.plan):
            self.index = len(self.plan) - 1
            self.owner.status(f"Trainer done: {self._text(self.plan[-1][2])} {self.unit}")
            self.finish()
            return
        self.elapsed = self.plan[self.index][0]
        self._apply()

    def tick(self, minutes):
        if self.done or self.held:
            return
        if self.mode() != STEADY:
            return
        self.elapsed += minutes
        settings = self.settings()
        value = self._steady_value()
        self.owner.set_speed(value / self.reference)
        self.index = max(0, min(len(self.plan) - 1, next((i for i, r in enumerate(self.plan) if r[0] <= self.elapsed < r[1]), len(self.plan) - 1)))
        self.graph.now = self.index
        self.graph.update()
        if self.elapsed >= settings["minutes"]:
            self.owner.status(f"Trainer: reached {self._text(settings['target'])} {self.unit}")
            self.finish()


class TransposeSection(_Section):
    title = "Transpose"
    hold_text = "Continuous"
    beside_middle = "right"

    def __init__(self, owner, fifths, now=0):
        super().__init__(owner)
        self.fifths = fifths
        self.now = fold(int(round(now)))  # the key playing now, in semitones from the recording
        self.explain = QLabel("Plays the selection (or the whole tune, with nothing selected) in one key after another. "
                              "Some intervals don't reach every key.")
        self.setToolTip(self.explain.text())
        form = self.fields
        self.interval = _narrow(QComboBox(), 9)
        for label, step in INTERVALS:
            self.interval.addItem(label, step)
        _widen_list(self.interval)
        self.interval.currentIndexChanged.connect(self.changed)
        # Start key (owner, 24 Nov 2026): the key it's playing in now, unless another is chosen.
        self.start_key = _narrow(QComboBox(), 5)
        for shift in sorted(range(-6, 6), key=lambda v: (v != self.now, v != 0, abs(v), v)):
            self.start_key.addItem(key_name(fifths, shift, self._minor_now(owner)) + ("  (playing now)" if shift == self.now and shift else ""), shift)
        self.start_key.setCurrentIndex(0)
        self.start_key.setToolTip("The key the first time through is in: the one playing now, unless you choose another")
        _widen_list(self.start_key)
        self.start_key.currentIndexChanged.connect(self.changed)
        self.each = QSpinBox()
        self.each.setRange(1, 50)
        self.each.setValue(1)
        self.each.valueChanged.connect(self.changed)
        self.again = QCheckBox("Keep going round")
        self.again.toggled.connect(self.changed)
        # Minor key (owner, 25 Nov): the keys named as the relative minor of each key signature.
        self.minor = QCheckBox("Minor key")
        self.minor.setToolTip("Name the keys as minor keys: the relative minor of each key signature (C becomes Am)")
        settings = getattr(owner.window_, "settings", None) if hasattr(owner, "window_") else None
        if settings is not None:
            self.minor.setChecked(settings.value("trainer/minor", False, type=bool))
        self.minor.toggled.connect(self._minor_toggled)
        self.add_graph(KeyGraph())
        self.graph.minor = self.minor.isChecked()
        form.put(0, 0, "Go round in", self.interval)
        form.put(0, 1, "Start in", self.start_key)
        form.put(1, 0, "Times in each key", self.each, "Times through in each key")
        boxes = QHBoxLayout()
        boxes.addWidget(self.again)
        boxes.addWidget(self.minor)
        boxes.addStretch()
        form.addLayout(boxes, 1, 2, 1, 2)
        self.add_buttons()
        self.plan = []
        self.changed()

    def needs_loop(self):
        return False

    @staticmethod
    def _minor_now(owner):
        settings = getattr(getattr(owner, "window_", None), "settings", None)
        return bool(settings.value("trainer/minor", False, type=bool)) if settings is not None else False

    def _minor_toggled(self, on):
        settings = getattr(self.owner.window_, "settings", None)
        if settings is not None:
            settings.setValue("trainer/minor", on)
        self.graph.minor = on
        self.graph.update()
        for i in range(self.start_key.count()):
            shift = self.start_key.itemData(i)
            self.start_key.setItemText(i, key_name(self.fifths, shift, on) + ("  (playing now)" if shift == self.now and shift else ""))
        self.owner.update_upcoming()

    def switched_off(self):
        """Transpose turned off while playing: this time through finishes in its key, then the track goes back to the key
        it was in before the Trainer moved it (owner, 25 Nov: "continue that time through and then return to the original
        key")."""
        if self.owner.base_pitch is not None:
            self.owner.pending_pitch = self.owner.base_pitch

    def changed(self, *_args):
        if not hasattr(self, "graph"):
            return  # still being built
        shifts = self.shifts()
        self.graph.show_plan(shifts, self.fifths)
        keys = len(key_cycle(self.interval.currentData()))
        self.summary.setText(f"{keys} keys" + (", round and round." if self.again.isChecked() else
                                                ", then back to the key it started in."))
        if self.owner.running and self.is_on() and self.done and self.again.isChecked() and shifts:
            # Keep going round ticked after the cycle ended (owner, 25 Nov): the key playing now (the one it started
            # in) finishes, then the cycle starts again.
            self.plan = shifts
            self.done = False
            self.index = 0
            self.graph.now = 0
            self.graph.update()
            self.owner.update_upcoming()
        elif self.owner.running and self.is_on() and not self.done:
            self.plan = shifts
            self.index = min(self.index, len(shifts) - 1)
            self._apply()
        else:
            self.show_start()
        self.owner.plan_changed()

    def set_key(self, fifths):
        self.fifths = fifths
        self.graph.show_plan(self.graph.shifts, fifths)

    def start_shift(self):
        return (self.start_key.currentData() or 0) if hasattr(self, "start_key") else 0

    def shifts(self):
        """The plan, counted from the recording's key, starting in the chosen key."""
        start = self.start_shift()
        return [fold(start + shift) for shift in key_plan(self.interval.currentData(), self.each.value())]

    def begin(self, from_index=None):
        self.plan = self.shifts()
        self.done = False
        self.index = min(from_index or 0, len(self.plan) - 1)
        self._apply()

    def ahead(self, k):
        """The shift ``k`` times round from now, or None if the key stays: round again with Keep going round, else
        back to the key it started in once the keys have gone round."""
        if self.done or self.held or not self.plan:
            return None
        index = self.index + k
        if index < len(self.plan):
            return self.plan[index]
        return self.plan[index % len(self.plan)] if self.again.isChecked() else self.start_shift()

    def next_shift(self):
        """The shift for the next time through, or None if the key stays."""
        if self.done or self.held or not self.plan:
            return None
        if self.index + 1 < len(self.plan):
            return self.plan[self.index + 1]
        return self.plan[0] if self.again.isChecked() else self.start_shift()

    def _apply(self):
        shift = self.plan[self.index]
        self.owner.set_shift(shift)
        self.owner.status(f"Transpose: {key_name(self.fifths, shift, self.minor.isChecked())}")
        self.graph.now = self.index
        self.graph.update()
        self.owner.update_upcoming()

    def jump(self, index):
        shifts = self.graph.shifts
        if not shifts:
            return
        self.owner.catch_up()
        index = max(0, min(index, len(shifts) - 1))
        self.index = index
        if not self.is_on():
            # Transpose off: the graph picks a key, and the track stays in it (owner, 25 Nov: "when transpose is off I
            # want to be able to still click into a key and have it stay in that key").
            self.graph.now = index
            self.graph.update()
            self.owner.manual_key(shifts[index])
            self.owner.status(f"Transpose off: staying in {key_name(self.fifths, shifts[index], self.minor.isChecked())}")
            return
        if self.owner.running:
            # Playing (even after the keys went round): go to that key now and carry on round from there.
            if self.done or not self.plan:
                self.plan = self.shifts()
                self.done = False
            self.index = min(index, len(self.plan) - 1)
            self._apply()
            self.owner.picked_while_paused()
        else:
            self.graph.now = index
            self.graph.update()
            self.owner.picked_while_stopped()
            self.owner.status(f"Transpose: Play or Resume starts in {key_name(self.fifths, shifts[index], self.minor.isChecked())}")

    def repeat_done(self):
        if self.done or self.held:
            return
        self.index += 1
        if self.index >= len(self.plan):
            if self.again.isChecked():
                self.index = 0
            else:
                self.index = len(self.plan) - 1
                self.owner.set_shift(self.start_shift())
                self.owner.status("Transpose done: back in the key it started in")
                self.finish()
                return
        self._apply()

    def tick(self, minutes):
        pass


class NextKey(QLabel):
    """Show new key (owner, 22 Nov): a box that always says the next key, counting 3-2-1 before it comes in. It has its
    own place in the box between the trainers rather than floating over them (owner, 25 Nov: "the show new key box
    obscures some stuff on the trainer")."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(f"QLabel {{ background: #1e1e2e; color: {NOW}; border: 3px solid {NOW}; border-radius: 8px;"
                           " font-size: 18px; font-weight: 700; padding: 2px 4px; }")
        # One fixed size, big enough for the widest ("Next key: G♭   3"), and its place kept when it's hidden, so the
        # buttons around it never move (owner, 25 Nov: "the Next key box is resizing each time and moving the boxes").
        font = QFont(self.font())
        font.setPixelSize(18)
        font.setBold(True)
        metrics = QFontMetrics(font)
        self.setFixedSize(metrics.horizontalAdvance("Next key: G♭   3") + 30, metrics.height() + 16)
        policy = self.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.setSizePolicy(policy)
        self.hide()

    def say(self, key, count):
        text = f"Next key: {key}" + (f"   {count}" if count else "")  # one line: the box doesn't jump
        if text != self.text():
            self.setText(text)


class TrainerDialog(QDialog):
    """Transpose and Rhythm side by side, one row of controls under both. While it's open the Trainer drives the
    playing: the main Play, Pause and Space go to it (owner, 22 Nov: "when trainer is on, the trainer controls should
    control everything"). In the main window it takes the whole window, with the score or the waveform docked below."""

    viewChosen = Signal(str)  # "score" or "waveform"
    staffChosen = Signal(str)  # "" for the grand staff, else a split part's name
    closed = Signal()

    def __init__(self, window, embedded=False):
        super().__init__(window)
        if embedded:
            self.setWindowFlags(Qt.WindowType.Widget)
        self.window_ = window
        self.setWindowTitle("Trainer")
        self.setModal(False)
        track = window.project
        self.position = lambda: window.engine.position_seconds
        self.loop = lambda: (window.project.loop_start, window.project.loop_end)
        self.running = False
        self.armed = False  # Play pressed with no selection yet (Rhythm needs one): starts as soon as one is made
        self.paused = False
        self.finished = False  # the plans ran to their end: Play goes round again
        # A graph click while stopped or finished: Play (or Resume) starts there. While paused: Resume starts that tempo
        # or key from the selection's beginning (owner, 29 Nov 2026: "click into the curve and pick a tempo and then hit
        # resume and it will restart from that tempo").
        self.picked = False
        self._resume_from_start = False
        self.base_pitch = None  # the pitch before Transpose moved it, put back when it stops
        self.last = None
        self.played = 0.0  # minutes of the exercise played (stops while paused or held)
        self.counted_loops = 0
        self.pending_pitch = None  # Transpose turned off while playing: the key to go back to at the next time round
        self.manual_shift = None  # a key clicked while Transpose is off: it stays, even when the practice stops
        self._upcoming_base = 0
        self._engine_counts = False  # the sound engine's loop count is seen going up: it alone says when a time round ends
        self.last_loop_time = 0.0
        self._upcoming = None
        self._tick_time = None
        # The shared controls first: the sections take them as their own play/pause/stop.
        self.btn_play = QPushButton("Play")
        self.btn_play.clicked.connect(lambda: self.play())
        self.btn_pause = QPushButton("Pause")
        self.btn_pause.clicked.connect(self.pause)
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.clicked.connect(self.stop)
        # Hold this (owner, 24 Nov 2026): stay in the key and at the tempo playing now, until pressed again. It replaces
        # Rhythm's Hold and Transpose's Continuous, and sits between Resume and Stop.
        self.btn_hold = QPushButton("Hold this")
        self.btn_hold.setCheckable(True)
        self.btn_hold.setStyleSheet(ON_STYLE)
        self.btn_hold.setToolTip("Stay in this key and at this tempo until pressed again")
        self.btn_hold.toggled.connect(self._hold_this)
        for button in (self.btn_play, self.btn_pause, self.btn_hold, self.btn_stop):
            button.setMinimumWidth(72)
            button.setStyleSheet("QPushButton { font-size: 14px; font-weight: 600; padding: 3px 6px; }")
        # Held: green (this style replaced the green before, so it never showed).
        self.btn_hold.setStyleSheet("QPushButton { font-size: 14px; font-weight: 600; padding: 3px 6px; }"
                                    " QPushButton:checked { background: #2e7d32; color: white; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        columns = QHBoxLayout()
        columns.setSpacing(4)
        self.transpose = TransposeSection(self, window.notes_panel.chosen_key() if hasattr(window, "notes_panel") else 0,
                                          getattr(getattr(window, "engine", None), "pitch_semitones", 0.0) or 0.0)
        self.rhythm = RhythmSection(self, track.bpm, getattr(getattr(window, "engine", None), "speed", 1.0) or 1.0)
        # A third box between the two trainers holds what they share (owner, 25 Nov: "perhaps there could be a third
        # box in between the two graphs that could house the mutual controls and that would save vertical space"):
        # Play, Pause, Hold this, Stop, the time, Show new key and the next key's own place (owner: "It would be nice
        # if that box actually had a home on blank space on the screen"), and the Metronome.
        self.middle = QFrame()
        self.middle.setFrameShape(QFrame.Shape.StyledPanel)
        stack = QGridLayout(self.middle)  # two to a row, so the box is no taller than the trainers beside it
        stack.setContentsMargins(6, 4, 6, 4)
        stack.setSpacing(4)
        for place, button in enumerate((self.btn_play, self.btn_pause, self.btn_hold, self.btn_stop)):
            stack.addWidget(button, place // 2, place % 2)
        self.time_box = QLabel()
        self.time_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.time_box.setToolTip("How long the exercise takes with these settings; while it plays, the time left")
        self.time_box.setStyleSheet("QLabel { background: #313244; color: #f9e2af; font-size: 14px; font-weight: 700;"
                                    " padding: 3px 8px; border-radius: 4px; }")
        stack.addWidget(self.time_box, 2, 0)
        self.show_key = QCheckBox("Show new key")
        self.show_key.setToolTip("Shows the next key here, counting 3-2-1 before it comes in")
        self.show_key.toggled.connect(self._show_key_toggled)
        stack.addWidget(self.show_key, 2, 1)  # beside the time, so the Metronome's row at the bottom adds no height
        self.next_key = NextKey(self.middle)
        stack.addWidget(self.next_key, 3, 0, 1, 2, Qt.AlignmentFlag.AlignHCenter)
        stack.setRowStretch(4, 1)
        columns.addWidget(self.transpose, 1)
        columns.addWidget(self.middle, 0)
        columns.addWidget(self.rhythm, 1)
        layout.addLayout(columns, 1)
        # The window's own controls for what is below are a thin strip: in the window it sits between the Trainer and
        # the score or waveform below, so it is never covered (owner, 25 Nov: "all the standard controls in the middle").
        self.control_bar = QWidget()
        row = QHBoxLayout(self.control_bar)
        row.setContentsMargins(6, 1, 6, 1)
        # Waveform below / Score below first, at the left (owner, 25 Nov: "on the left below where the hide button would be").
        self.view_buttons = {}
        for key, label in (("waveform", "Waveform below"), ("score", "Score below")):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setStyleSheet(ON_STYLE)
            button.clicked.connect(lambda _checked=False, key=key: self.choose_view(key))
            button.setVisible(embedded)
            row.addWidget(button)
            self.view_buttons[key] = button
        self.summary = QLabel()
        row.addWidget(self.summary, 1)
        # In the score below: one instrument's staff, or the grand staff (owner, 22 Nov); filled by the main window.
        self.staff_box = QComboBox()
        self.staff_box.setToolTip("Which staff the score below shows")
        self.staff_box.currentIndexChanged.connect(lambda _i: self.staffChosen.emit(self.staff_box.currentData() or ""))
        self.staff_box.setVisible(False)
        row.addWidget(self.staff_box)
        # Zoom and Snap to beat for the waveform or score below (owner, 24 Nov 2026: "+ and - keys on the screen on
        # the bottom and ... the same selection behaviors"); the main window's own, which are hidden here.
        self.zoom_out = QPushButton("\u2212")
        self.zoom_out.setToolTip("Zoom out on the waveform or score below")
        self.zoom_out.clicked.connect(lambda: self.window_._trainer_zoom(False))
        self.zoom_in = QPushButton("+")
        self.zoom_in.setToolTip("Zoom in on the waveform or score below")
        self.zoom_in.clicked.connect(lambda: self.window_._trainer_zoom(True))
        for button in (self.zoom_out, self.zoom_in):
            button.setFixedWidth(34)
            button.setStyleSheet("font-size: 16px; font-weight: 700;")
            button.setVisible(embedded)
            row.addWidget(button)
        self.snap = QCheckBox("Snap to beat")
        self.snap.setToolTip("Selections start and end on the beat nearest where you drag")
        snap_box = getattr(window, "snap_box", None)
        if snap_box is not None:
            self.snap.setChecked(snap_box.isChecked())
            self.snap.toggled.connect(snap_box.setChecked)
        self.snap.setVisible(embedded and snap_box is not None)
        row.addWidget(self.snap)
        # The Metronome here too (owner, 24 Nov 2026), the main window's, at the tempo playing.
        self.metronome = QPushButton("Metronome")
        # It starts at once at the tempo playing (wherever the graph is) and holds it; the track pauses, and a click
        # outside the metronome closes it and the track carries on (owner, 4 Dec 2026). At the bottom of this box.
        self.metronome.setToolTip("Starts a metronome at the tempo playing now; click outside it to close it and carry on")
        self.metronome.clicked.connect(self._metronome_clicked)
        self.metronome.setVisible(hasattr(window, "_show_metronome"))
        stack.addWidget(self.metronome, 5, 0, 1, 2)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row.addWidget(close)
        # A close cross in the top right corner too (owner, 24 Nov 2026), over the trainers, taking no room.
        self.corner_close = QToolButton(self)
        self.corner_close.setText("\u2715")
        self.corner_close.setToolTip("Close the Trainer and go back to the main screen")
        self.corner_close.setStyleSheet("QToolButton { font-size: 16px; font-weight: 700; border: none; padding: 2px 6px; }"
                                        " QToolButton:hover { background: #d20f39; color: white; border-radius: 4px; }")
        self.corner_close.clicked.connect(self.close)
        self.corner_close.setVisible(embedded)
        if not embedded:
            layout.addWidget(self.control_bar)
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._tick)
        self.rhythm.changed()
        self._buttons()
        self.timer.start()  # keeps Pause and Stop in step with the track, training or not
        self._fix_widths()
        if not embedded:
            fit_to_screen(self, 1120, 700)
        window.engine.on_loop = self._on_loop

    def _metronome_clicked(self):
        """The Metronome button: pause the track (the graph stays where it is), start the metronome at the tempo that
        was playing, and hold it there; clicking outside the metronome closes it and the track carries on."""
        window = self.window_
        was_playing = bool(window.engine.playing)
        bpm = window.playback_bpm() if hasattr(window, "playback_bpm") else None
        if was_playing:
            self.pause()
        window._show_metronome()
        metronome = getattr(window, "_metronome", None)
        if metronome is None:
            return
        if metronome.engine.playing:
            metronome.stop()
        if bpm:
            metronome.follow(bpm)
        metronome.start()
        metronome.close_when_left(lambda: self._metronome_left(was_playing))

    def _metronome_left(self, was_playing):
        """The metronome closed: the track carries on if it was playing."""
        import shiboken6
        if not shiboken6.isValid(self) or not shiboken6.isValid(self.btn_play):
            return  # the Trainer was closed while the metronome was open (sdtest t150)
        if was_playing and not self.window_.engine.playing:
            if self.running:
                self.pause()  # Resume: the exercise carries on from where the graph was
            else:
                self.window_._toggle_play()
        self._buttons()

    def _fix_widths(self):
        """Each shared control as wide as its longest wording, so the box between the trainers never changes size as
        they change (owner, 25 Nov: "the buttons in the middle control also resize the box")."""
        font = QFont(self.font())
        font.setPixelSize(14)
        font.setBold(True)
        metrics = QFontMetrics(font)
        for widget, words, room in ((self.btn_play, ("Play", "Restart"), 26), (self.btn_pause, ("Pause", "Resume"), 26),
                                    (self.btn_hold, ("Hold this", "Continue"), 26), (self.btn_stop, ("Stop",), 26),
                                    (self.time_box, ("Until stopped", "Played 8:88:88", "Left: 88:88", "Time: 88:88"), 30)):
            widget.setFixedWidth(max(72, max(metrics.horizontalAdvance(w) for w in words) + room))

    # Old names some callers use.
    @property
    def unit(self):
        return self.rhythm.unit

    @property
    def reference(self):
        return self.rhythm.reference

    def sections(self):
        return [s for s in (self.transpose, self.rhythm) if s.is_on()]

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "corner_close"):
            size = self.corner_close.sizeHint()
            self.corner_close.setGeometry(self.width() - size.width() - 4, 2, size.width(), size.height())
            self.corner_close.raise_()

    def _hold_this(self, on):
        """Hold this: both trainers stay where they are (the key and the tempo playing now). Held, the button is green
        and says Continue (owner, 25 Nov)."""
        self.btn_hold.setText("Continue" if on else "Hold this")
        log.info("Trainer: Hold this %s (%s)", "on" if on else "off", self._state())
        for section in (self.transpose, self.rhythm):
            section.hold.setChecked(on)
        self.update_upcoming()

    def _state(self):
        """A line for the log: where each trainer is."""
        parts = []
        for s in (self.transpose, self.rhythm):
            if s.is_on():
                parts.append(f"{s.title} {s.index + 1}/{len(s.plan)}{' done' if s.done else ''}{' held' if s.held else ''}")
        engine = self.window_.engine
        return (", ".join(parts) or "both off") + (f"; loops {engine.loops}, counted {self.counted_loops}, speed {engine.speed:.3f}, "
                                                    f"pitch {engine.pitch_semitones:+.2f}, playing {engine.playing}, paused {self.paused}")

    def sections_changed(self):
        if not hasattr(self, "rhythm"):
            return  # still being built
        if self.running and not any(not s.done for s in self.sections()):
            self.stop_training()
        self._buttons()

    def choose_view(self, key):
        for name, button in self.view_buttons.items():
            button.setChecked(name == key)
        self.staff_box.setVisible(key == "score" and self.staff_box.count() > 1)
        self.viewChosen.emit(key)

    def status(self, text):
        self.window_._status(text, 6000)

    def show_message(self, text, ms=6000):
        """A message in the strip under the Trainer for a while; then it says which trainers are on again."""
        if not hasattr(self, "_message_timer"):
            self._message_timer = QTimer(self)
            self._message_timer.setSingleShot(True)
            self._message_timer.timeout.connect(self._message_done)
        self._message = text
        self.summary.setText(text)
        self.summary.setStyleSheet("color: #ff9933; font-weight: 600;")
        self._message_timer.start(ms)

    def _message_done(self):
        self._message = None
        self.summary.setStyleSheet("")
        self._buttons()

    def set_speed(self, speed):
        self.window_._set_speed(speed)

    def set_shift(self, shift):
        if self.base_pitch is None:
            self.base_pitch = self.window_.engine.pitch_semitones
        self.window_._set_pitch_total(self._origin() + shift)

    def _origin(self):
        """The recording's own key as a pitch setting: the pitch before the trainer, less whole semitones of
        transposing (a fine tuning in cents stays). Transpose's shifts count from here."""
        base = self.base_pitch if self.base_pitch is not None else self.window_.engine.pitch_semitones
        return base - round(base)

    def _span(self):
        """What is played round: the selection, or the whole (trimmed) tune; and whether it's the whole tune."""
        start, end = self.loop()
        if start is not None and end is not None:
            return start, end, False
        engine = self.window_.engine
        return engine.trim_start, engine._trim_end_seconds(), True

    def loop_seconds(self):
        start, end = self.loop()
        return (end - start) if start is not None and end is not None else 0.0

    # ----- the time box --------------------------------------------------------------------------------------------
    def total_minutes(self):
        """The exercise's length with these settings, or None when it goes on until stopped."""
        on = self.sections()
        start, end, _whole = self._span()
        seconds = max(0.1, end - start)
        rhythm, transpose = self.rhythm in on, self.transpose in on
        if transpose and self.transpose.again.isChecked() and not rhythm:
            return None
        keys = len(key_plan(self.transpose.interval.currentData(), self.transpose.each.value()))
        if rhythm and transpose and not self.transpose.again.isChecked():
            return both_minutes(self.rhythm.settings(), keys, seconds)
        if rhythm:
            return plan_minutes(self.rhythm.settings(), seconds)
        if transpose:
            return keys * seconds / max(self.window_.engine.speed, 0.05) / 60.0
        return 0.0

    def plan_changed(self):
        if hasattr(self, "time_box"):
            self._show_time()

    def _show_time(self):
        total = self.total_minutes()
        if total is None:
            self.time_box.setText("Until stopped" if not self.running else f"Played {clock(self.played)}")
        elif self.running:
            self.time_box.setText(f"Left: {clock(max(0.0, total - self.played))}")
        else:
            self.time_box.setText(f"Time: {clock(total)}")

    # ----- the controls --------------------------------------------------------------------------------------------
    def _buttons(self):
        playing = bool(getattr(getattr(self.window_, "engine", None), "playing", False))
        self._shown_playing = playing
        self.btn_play.setText("Restart" if self.running else "Play")
        if self.running:
            self.btn_pause.setText("Resume" if self.paused or not playing else "Pause")
        else:
            # Resume only with something to resume: a finished track, or a point clicked on a graph
            self.btn_pause.setText("Resume" if (self.finished or self.picked) and not playing else "Pause")
        self.btn_pause.setEnabled(self.running or playing or self.finished or (self.picked and self.can_start()))
        self.btn_stop.setEnabled(self.running or self.armed or playing)
        names = [s.title for s in self.sections()]
        if not getattr(self, "_message", None):  # while a message shows in the strip, the summary waits
            self.summary.setText(("Waiting for a selection: drag over the part to practise on the waveform or score, and "
                                  "the training starts from its beginning." if self.armed else
                                  "Done. Play goes round again." if self.finished and not self.running else
                                  ("On: " + " and ".join(names)) if names else "Turn a trainer on to start."))
        self._show_time()

    def can_start(self):
        """The main window's Play starts (or restarts) the training while the Trainer is open and a trainer is on and
        has what it needs; with Rhythm on and nothing selected, the main Start just plays (owner, 15 Nov), so a
        selection can be made while listening."""
        on = self.sections()
        return bool(on) and (self.loop_seconds() > 0 or not any(s.needs_loop() for s in on))

    def space(self):
        """Space while the Trainer is open (owner, 22 Nov): pauses the practice, and again carries on; or starts it."""
        if self.running:
            self.pause()
        else:
            self.play()

    def play(self, section=None):
        """Play, or Restart once playing: from the beginning of the selection (or the tune) and of each plan."""
        if section is not None and not section.is_on():
            section.set_on(True)
        # Both on: no "Do you want both trainers on?" question any more (owner, 25 Nov: "you can take it away").
        on = self.sections()
        if not on:
            return
        if any(s.needs_loop() for s in on) and not self.loop_seconds():
            # Rhythm needs a selection: wait for one, and start the moment it's made (owner, 15 Nov).
            self.armed = True
            self.status("Trainer: make a selection, and the training starts from its beginning.")
            self._buttons()
            return
        if not self.running and not self._time_fits():
            return
        # Restart while running; after the plans finished, round again from the start unless a graph click chose where.
        self.begin(restart=self.running or (self.finished and not self.picked))

    def _time_fits(self):
        """Both on (owner, 22 Nov): if the keys won't all come round in the practice time, say how long it would take
        and offer to change to that. Returns False if the player wants to change the values first."""
        if not (self.transpose.is_on() and self.rhythm.is_on()) or self.transpose.again.isChecked():
            return True
        settings = self.rhythm.settings()
        keys = len(key_plan(self.transpose.interval.currentData(), self.transpose.each.value()))
        seconds = self.loop_seconds() or 10.0
        if settings["mode"] == STEPPED:
            needed = None
            if len(plan(settings, seconds)[0]) < keys:
                total = both_minutes(settings, keys, seconds)
                box = QMessageBox(QMessageBox.Icon.Question, "Trainer",
                                  f"The tempo steps finish before every key has come round. The whole progression will take "
                                  f"{clock(total)} (the last keys at the target tempo).", parent=self)
                play = box.addButton("Play it like this", QMessageBox.ButtonRole.AcceptRole)
                box.addButton("Change the values", QMessageBox.ButtonRole.RejectRole)
                box.exec()
                return box.clickedButton() is play
            return True
        needed = minutes_to_fit(settings, keys, seconds)
        if needed is None:
            return True
        box = QMessageBox(QMessageBox.Icon.Question, "Trainer",
                          f"This progression will take {clock(needed)} to go through every key on the way to the target "
                          f"(you chose {clock(settings['minutes'])}). Do you want to change to that time?", parent=self)
        yes = box.addButton("Yes, change the time", QMessageBox.ButtonRole.YesRole)
        play = box.addButton("No, play it like this", QMessageBox.ButtonRole.NoRole)
        box.addButton("No, I'll change the values", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is yes:
            self.rhythm.minutes.setValue(needed)
            return True
        return box.clickedButton() is play

    def begin(self, restart=False):
        on = self.sections()
        if not on:
            return
        self.armed = False
        self.finished = False
        self.picked = False
        self._resume_from_start = False
        if not self.running and self.base_pitch is None:
            self.base_pitch = self.window_.engine.pitch_semitones  # (a key chosen by hand keeps the one from before it)
        if self.transpose.is_on():
            self.manual_shift = None  # Transpose's plan takes over from a key chosen by hand
        for s in on:
            s.begin(None if restart else s.index)  # a click on the graph chose where to start
        self.running = True
        self.paused = False
        self.played = 0.0  # the clock starts again (owner, 22 Nov)
        self._tick_time = None
        start, _end, _whole = self._span()
        self.last = start
        self.counted_loops = self.window_.engine.loops
        self._engine_counts = False
        self.window_._play_from_selection()
        self.timer.start()
        self.update_upcoming()
        self._buttons()

    def pause(self):
        """Pause the track; press again to carry on."""
        engine = self.window_.engine
        if not self.running:
            if not engine.playing and self.picked and self.can_start():
                self.play()  # a point was clicked on a graph: Resume starts the training there
                return
            # The plans are done (or not started) but the track plays: Pause pauses it, and carries on.
            if engine.playing or self.finished:
                self.window_._toggle_play()
            self._buttons()
            return
        log.info("Trainer: %s (%s)", "Resume" if self.paused or not engine.playing else "Pause", self._state())
        if engine.playing:
            engine.pause()
            self.paused = True
        else:
            self.paused = False
            if self._resume_from_start:
                # A tempo or key was clicked while paused: it starts from the selection's beginning. The jump back
                # isn't a time round (it was counted as one, skipping the clicked step).
                self._resume_from_start = False
                start, _end, _whole = self._span()
                self.window_._seek(start)
                self.last = start
            self.window_._toggle_play()
        self._buttons()

    def picked_while_stopped(self):
        if self.running:
            return
        self.picked = True
        if self.window_.engine.playing and self.can_start():
            self.play()  # the track is playing (not training yet): the clicked tempo or key starts now, as while training
            return
        self._buttons()

    def picked_while_paused(self):
        if self.running and not self.window_.engine.playing:
            self._resume_from_start = True

    def stop(self):
        """Stop the track entirely, back at the beginning of the selection; the plans start again next time."""
        self.window_.engine.pause()
        start, _end, _whole = self._span()
        self.window_._seek(start)
        self.stop_training()

    def stop_training(self, finished=False):
        """End the training; the key goes back to the recording's. ``finished``: the plans ran out, the track keeps
        going at the last tempo and Play goes round again."""
        # The timer keeps going while the Trainer is open: it keeps Pause and Stop in step with the track.
        was = self.running
        if was:
            log.info("Trainer: %s (%s)", "finished" if finished else "stopped", self._state())
        self.running = False
        self.armed = False
        self.paused = False
        self.finished = finished
        self.picked = False
        self._resume_from_start = False
        self._upcoming = None
        self.pending_pitch = None
        for s in (self.transpose, self.rhythm):
            s.index = 0
            s.done = False
            s.show_start()
        if self.manual_shift is not None and not self.transpose.is_on():
            pass  # a key chosen by hand stays when the practice stops
        elif was and self.base_pitch is not None:
            self.window_._set_pitch_total(self.base_pitch)
            self.base_pitch = None
        if self.manual_shift is None:
            self.base_pitch = None
        self.next_key.hide()
        self._buttons()

    def loop_changed(self):
        """The selection was made or changed in the main window: redraw the curve for it, and start if waiting."""
        if self.running:
            return  # a moved loop carries on with the plan already under way
        if self.armed and self.loop_seconds():
            self.begin()
        elif not self.armed:
            self.rhythm.changed()

    # ----- the next time through -----------------------------------------------------------------------------------
    def manual_key(self, shift):
        """Transpose off, a key clicked: into that key now, and it stays (the trainers don't move it)."""
        self.pending_pitch = None
        self.manual_shift = shift
        self.set_shift(shift)
        log.info("Trainer: key chosen by hand %+d (%s)", shift, self._state())
        self.update_upcoming()

    def catch_up(self):
        """Count any times round the sound engine made that the screen hasn't yet, before a click changes the plan: a
        click just after the loop went round was otherwise moved on one step past what was clicked."""
        if not self.running:
            return
        engine = self.window_.engine
        while self.counted_loops < engine.loops:
            self.counted_loops += 1
            for s in self.sections():
                if s.plan:  # one just turned on has no plan yet: it begins after this
                    s.repeat_done()
        self._engine_counts = self._engine_counts or engine.loops > 0
        self.update_upcoming()

    def update_upcoming(self):
        """What the sound engine puts in the moment the loop starts again: (speed, total semitones)."""
        if not getattr(self, "running", False):
            self._upcoming = None
            return
        # The next several times round, worked out here so the sound engine has the right tempo and key ready even
        # when the screen falls behind (an old laptop busy finding notes): it went round twice on the same values and
        # the plan slipped a step (owner, 25 Nov: "gets stuck on one key"). ``_upcoming_base`` is the loop count the
        # list starts after.
        changes = []
        for k in range(1, 9):
            speed = self.rhythm.ahead(k) if self.rhythm.is_on() else None
            shift = self.transpose.ahead(k) if self.transpose.is_on() else None
            pitch = None if shift is None or self.base_pitch is None else self._origin() + shift
            if pitch is None and self.pending_pitch is not None and not self.transpose.is_on():
                pitch = self.pending_pitch  # Transpose turned off: back to the recording's key as the loop starts again
            changes.append((speed, pitch) if speed is not None or pitch is not None else None)
        self._upcoming_base = self.counted_loops
        self._upcoming = changes

    def _on_loop(self):
        """Called in the sound thread as the loop starts again: nothing Qt here."""
        changes = self._upcoming
        if not (self.running and not self.paused) or not changes:
            return None
        gone = self.window_.engine.loops - self._upcoming_base  # times round since the list was made (this one too)
        return changes[max(1, gone) - 1] if gone <= len(changes) else None

    def _show_key_toggled(self, on):
        if not on:
            self.next_key.hide()

    def _countdown(self):
        """The box with the next key, counting 3-2-1 in the last three seconds of the time through."""
        if not (self.show_key.isChecked() and self.running and self.transpose.is_on() and self.isVisible()):
            self.next_key.hide()
            return
        shift = self.transpose.next_shift()
        if shift is None:
            self.next_key.hide()
            return
        start, end, _whole = self._span()
        engine = self.window_.engine
        left = (end - engine.heard_seconds) / max(engine.speed, 0.05) if engine.playing else None
        count = math.ceil(left) if left is not None and 0 < left <= 3 else None
        self.next_key.say(tonic_name(self.transpose.fifths, shift, self.transpose.minor.isChecked()), count)
        if not self.next_key.isVisible():
            self.next_key.show()

    def _tick(self):
        if not self.running:
            # Not training, but the track may still play (the plans finished and it carries on at the last tempo):
            # Pause and Stop follow it (owner, 25 Nov: "it was playing and I couldn't stop it, all the control buttons
            # were frozen").
            playing = bool(getattr(getattr(self.window_, "engine", None), "playing", False))
            if playing != getattr(self, "_shown_playing", None):
                self._buttons()
            return
        engine = self.window_.engine
        now = self.position()
        start, end, whole = self._span()
        # Paused or resumed some other way (the main window, a pedal, the sound let go): the Trainer follows the sound.
        # Before, it could think it was paused while the sound played on, and then never changed the tempo at the loop
        # while the curve moved on (owner, 29 Nov 2026: "on a faster tempo but it's displaying a slower tempo").
        stopped = not engine.playing and not (whole and now >= end - 0.3)
        if stopped != self.paused:
            self.paused = stopped
            self._buttons()
        rounds = 0
        if engine.loops != self.counted_loops:
            # The engine went round (and already put in the next tempo and key), perhaps more than once while the
            # screen was busy: each time round is counted, in order.
            wrapped = True
            rounds = max(1, engine.loops - self.counted_loops)
            self.last_loop_time = now
            self._engine_counts = True
        else:
            # Otherwise a jump back from the end of the loop to its start, only while the engine itself hasn't been
            # counting: the heard position catches up after the engine's count, and counting that jump too moved the
            # plan on two steps at once (owner, 25 Nov: "sometimes it seems to skip one rhythmic leap ... and then skip
            # that key"; it then ran out early and looked stuck). A click back inside the loop isn't a time round.
            edge = max(0.4, 0.15 * (end - start))
            wrapped = (not whole and not self._engine_counts and self.last is not None
                       and self.last >= end - edge and now <= start + edge and self.last - now > 0.5 * (end - start))
        if whole and not engine.playing and not self.paused and now >= end - 0.3:
            # The tune ran to its end: once more from the top (in the next key).
            wrapped = True
            nxt = self._upcoming[0] if self._upcoming else None
            if nxt is not None:
                if nxt[0] is not None:
                    self.set_speed(nxt[0])
                if nxt[1] is not None:
                    self.window_._set_pitch_total(nxt[1])
            self.window_._play_from_selection()
        self.last = self.position()
        moment = time.monotonic()
        step = min(0.5, moment - self._tick_time) / 60.0 if self._tick_time else 0.05 / 60.0
        self._tick_time = moment
        if engine.playing:
            if not any(s.held for s in self.sections()):
                self.played += step  # held or paused, the time left stays (owner, 22 Nov)
            for s in self.sections():
                s.tick(step)
        if wrapped:
            log.info("Trainer: round (%d) %s", max(1, rounds), self._state())
            for _ in range(max(1, rounds)):
                if rounds:
                    self.counted_loops += 1
                for s in self.sections():
                    if s.plan:
                        s.repeat_done()
            self.counted_loops = max(self.counted_loops, engine.loops)
            if self.pending_pitch is not None and not self.transpose.is_on():
                self.window_._set_pitch_total(self.pending_pitch)  # the sound went back as the loop started: the screen too
                self.pending_pitch = None
            self.update_upcoming()
        self._countdown()
        self._show_time()
        if not any(not s.done for s in self.sections()):
            self.stop_training(finished=True)
            self.window_._good_moment()  # the tip jar, once the music stops and the Trainer is closed

    def reject(self):
        self.close()  # Esc closes it properly (the usual controls come back)

    def closeEvent(self, event):
        self.stop_training()  # the usual controls take over
        self.timer.stop()
        if self.window_.engine.on_loop == self._on_loop:
            self.window_.engine.on_loop = None
        self.next_key.hide()
        event.accept()  # not QDialog's own close, which would call reject() again
        self.hide()
        self.closed.emit()
