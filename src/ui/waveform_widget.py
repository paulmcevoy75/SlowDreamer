import bisect
import math

import numpy as np
from PySide6.QtWidgets import QToolTip, QWidget
from PySide6.QtCore import QEvent, Qt, QTimer, Signal, QPoint, QPointF, QRect, QRectF
from PySide6.QtGui import QImage, QMouseEvent, QPainter, QColor, QPen, QPolygon

from src.core.media_cache import PEAK_BLOCK

SECTION_COLOR = "#f38ba8"
OFF_BEAT_COLOR = "#64b4ff"  # a section marker not on a beat: a dotted blue triangle (owner, 19 Nov)


def draw_section_marker(painter, x, top, height, on_beat):
    """A section marker's triangle, point down: filled pink on a beat, a dotted blue outline off one."""
    from PySide6.QtGui import QPolygonF
    half = height * 0.6
    shape = QPolygonF([QPointF(x - half, top), QPointF(x + half, top), QPointF(x, top + height)])
    painter.save()
    if on_beat:
        painter.setPen(QPen(QColor(SECTION_COLOR), 1))
        painter.setBrush(QColor(SECTION_COLOR))
    else:
        painter.setPen(QPen(QColor(OFF_BEAT_COLOR), 2, Qt.PenStyle.DotLine))
        painter.setBrush(QColor(100, 180, 255, 50))
    painter.drawPolygon(shape)
    painter.restore()
WAVE_SCROLL_PIXELS = 1_200_000  # the most pixels redrawn per frame while the waveform scrolls


class WaveformWidget(QWidget):
    seeked = Signal(float)
    markerRequested = Signal(float)
    loopDragged = Signal(float, float)
    EDGE = 10  # pixels from the side where a drag starts scrolling the view
    loopAdjusted = Signal(float, float)
    loopPreview = Signal(str, float, float)  # while dragging: "start", "end" or "move", and the loop so far
    loopCleared = Signal()
    clickedInLoop = Signal()  # a plain click inside the selection: the window clears it, except in the Trainer
    sectionLoopRequested = Signal(float, float)
    scrubStarted = Signal()
    scrubbed = Signal(float)
    scrubFinished = Signal()
    trimChanged = Signal(float, float)
    viewChanged = Signal()
    markerMoved = Signal(int, float)
    markerMenuRequested = Signal(int, QPoint)
    playFromRequested = Signal(float)
    downbeatPicked = Signal(float)
    pickCancelled = Signal()  # a drag while clicking beats: the clicking stops and the drag makes a selection
    contextRequested = Signal(float, QPoint)
    beatMoved = Signal(int, float)  # a beat dot dragged to a new time  # a right-click away from markers: (time, where on screen)

    NARROW_LOOP = 4  # pixels: the least a selection is ever drawn
    PLAYHEAD_GRAB = 8
    CLICK_SLOP = 3  # a press that moves less is a click (a wobble is 1-2 px; 3 can be a real drag on a long timeline)
    LOOP_EDGE_GRAB = 7
    MARKER_GRAB = 7
    MARKER_STRIP = 18
    # The band at the top where sections are clicked, and how tall their markers are.
    SECTION_STRIP = 30
    MOVE_HANDLE = (64, 22)  # the selection's middle handle (width, height): drag it to move the selection
    SECTION_MARKER = 22

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(60)
        self.setMouseTracking(True)
        self._duration = 0.0
        self._position = 0.0
        self._zoom = 1.0
        # Visible range: the trim when one is applied, else the whole track.
        self._range_start = 0.0
        self._range_end = 0.0
        self._view_start = 0.0
        self._view_duration = 0.0
        self._envelope = None
        self._samples = None
        self._drag_x = 0
        self._drag_timer = QTimer(self)
        self._drag_timer.setInterval(40)
        self._drag_timer.timeout.connect(self._drag_tick)
        self._peaks = None
        self._sample_count = 0
        self._gain = 1.0
        self._marker_drag = None
        self._ignore_release = False
        self._press = None
        self._press_moved = False
        self._beats = []
        self._bars = set()
        self.snap_to_beat = False  # Snap to beat (owner, 16 Nov): dragged loops take whole beats
        self.full_measures = False  # Select full measures (owner, 17 Dec 2026): whole measures from the beat started on
        self.per_bar = 4
        self._unfollowed = []  # stretches where the beat couldn't be followed: pink
        self._kept = []  # stretches where the untouched recording plays over the split parts: green (owner, 9 Dec 2026)
        self.kept_label = "Original"
        self._beat_drag = None  # the beat dot being dragged, by index
        self._tap_marks = []
        # The next click on the waveform chooses the downbeat.
        self.pick_downbeat = False
        self.pick_series = False
        # Keep the current moment centred while zoomed, or leave the waveform still.
        self.follow_center = True
        self.slow_scrub = False
        self._last_position = -1.0
        self._env_span = (0.0, 0.0)
        self._wave_memo = None
        self.grab_playhead = True  # False: a drag near the playhead makes a selection instead of scrubbing
        self.caption = ""  # small text in the corner, saying what this strip is
        self._message = ""
        self._markers = []
        self._section_pairs = []
        self._loop_start = None
        self._loop_end = None
        self._drag_start = None
        self._drag_cur = None
        self._scrubbing = False
        self._scrub_time = 0.0
        self._scrub_x = 0
        self._hover = None
        self._loop_edge_drag = None
        self._loop_move = None
        self._loop_moving = False
        self._trim_start = 0.0
        self._trim_end = 0.0
        self._trim_mode = False
        self._trim_drag = None
        # Seconds per pixel while Shift-scrubbing; the window sets it from the video frame rate.
        self.fine_seconds_per_pixel = 0.01

    # ----- data -------------------------------------------------------------
    def set_audio(self, samples, duration: float, peaks=None):
        self._duration = max(duration, 0.01)
        self._samples = samples
        self._peaks = peaks
        self._sample_count = len(samples) if samples is not None else 0  # none for a YouTube timeline
        self._gain = 1.0
        if peaks is not None and len(peaks):
            # Fit the height to the song, ignoring the odd extreme peak.
            loudest = np.percentile(np.maximum(np.abs(peaks[:, 0]), np.abs(peaks[:, 1])), 99.9)
            self._gain = 1.0 / max(float(loudest), 1e-3)
        self._message = ""
        self._trim_start, self._trim_end = 0.0, self._duration
        self._range_start, self._range_end = 0.0, self._duration
        self._zoom = 1.0
        self._view_start = 0.0
        self._view_duration = self._duration
        self._resample_envelope()
        self.update()

    def set_samples(self, samples):
        """Swap samples without resetting the view (memory release/restore)."""
        self._samples = samples
        self._resample_envelope()
        self.update()

    def set_message(self, text):
        self._message = text
        self.update()

    def clear(self):
        self._samples = None
        self._peaks = None
        self._sample_count = 0
        self._envelope = None
        self._duration = 0.0
        self._markers = []
        self._section_pairs = []
        self._loop_start = self._loop_end = None
        self.update()

    def set_trim(self, start: float, end: float, show_only_trim=False):
        self._trim_start = max(0.0, min(float(start), self._duration))
        self._trim_end = max(self._trim_start, min(float(end), self._duration))
        if show_only_trim and not self._trim_mode:
            self._set_range(self._trim_start, self._trim_end)
        else:
            self._set_range(0.0, self._duration)

    def _set_range(self, start, end):
        if (start, end) == (self._range_start, self._range_end):
            self.update()
            return
        self._range_start, self._range_end = start, max(start + 0.01, end)
        self.set_zoom(1.0)

    @property
    def trim_mode(self):
        return self._trim_mode

    def set_trim_mode(self, enabled: bool):
        self._trim_mode = bool(enabled)
        self._trim_drag = None
        if enabled:
            self._set_range(0.0, self._duration)
        self.setCursor(Qt.CursorShape.SizeHorCursor if enabled else Qt.CursorShape.ArrowCursor)
        self.update()

    @property
    def trim_range(self):
        return self._trim_start, self._trim_end

    def set_markers(self, markers):
        self._markers = []
        sections = []
        for time, label, color in markers:
            self._markers.append((time, label, color))
            if color.lower() == SECTION_COLOR:
                sections.append(time)
        sections.sort()
        self._section_times = sections
        self._section_pairs = list(zip(sections, sections[1:]))
        self.update()

    # ----- moving a marker: here, or from the score's section band (owner, 1 Dec 2026: "I'm trying to move one of
    # the section markers [in the score] ... I can't drag it at all") ---------------------------------------------
    def section_marker_index(self, seconds, reach):
        """The section marker within ``reach`` seconds of this moment (the nearest), as an index into the markers."""
        best = None
        for index, (time, _label, color) in enumerate(self._markers):
            if color.lower() == SECTION_COLOR and abs(time - seconds) <= reach:
                if best is None or abs(time - seconds) < abs(self._markers[best][0] - seconds):
                    best = index
        return best

    def begin_marker_drag(self, index):
        self._marker_drag = index
        # A selection that starts or ends at this arrow goes with it (owner, 24 Nov 2026: "move the selection
        # with the arrow ... change the looped area and the loop at the same time").
        when = self._markers[index][0]
        self._marker_edges = [edge for edge, at in (("start", self._loop_start), ("end", self._loop_end))
                              if at is not None and abs(at - when) < 0.06]

    def marker_drag_to(self, seconds):
        if self._marker_drag is None:
            return
        time, label, color = self._markers[self._marker_drag]
        when = max(0.0, min(self._duration, seconds))
        self._markers[self._marker_drag] = (when, label, color)
        if color.lower() == SECTION_COLOR:
            self._section_times = sorted(t for t, _l, c in self._markers if c.lower() == SECTION_COLOR)
            self._section_pairs = list(zip(self._section_times, self._section_times[1:]))
        edges = getattr(self, "_marker_edges", [])
        if "start" in edges and self._loop_end is not None:
            self._loop_start = min(when, self._loop_end - 0.05) if "end" not in edges else when
        if "end" in edges and self._loop_start is not None:
            self._loop_end = max(when, self._loop_start + 0.05) if "start" not in edges else when
        self.update()

    def end_marker_drag(self):
        if self._marker_drag is None:
            return
        index, self._marker_drag = self._marker_drag, None
        edges, self._marker_edges = getattr(self, "_marker_edges", []), []
        self.markerMoved.emit(index, self._markers[index][0])
        if edges and self._loop_start is not None and self._loop_end is not None and self._loop_end > self._loop_start:
            self.loopAdjusted.emit(self._loop_start, self._loop_end)
        self.update()

    def loop_now(self):
        """The selection as it stands this moment (during a marker drag it follows the arrow)."""
        return self._loop_start, self._loop_end

    def section_times(self):
        return list(getattr(self, "_section_times", []))

    def on_beat(self, seconds):
        """Whether a marker sits on a found beat (within 20 ms)."""
        if not self._beats:
            return False
        index = bisect.bisect_left(self._beats, seconds)
        return any(abs(self._beats[i] - seconds) <= 0.02 for i in (index - 1, index) if 0 <= i < len(self._beats))

    def set_beats(self, beats, bars):
        self._beats = list(beats or [])
        self._bars = bars
        self.update()

    # ----- Snap to beat ------------------------------------------------------
    @property
    def snapping(self):
        return (self.snap_to_beat or self.full_measures) and len(self._beats) >= 2

    def snap_time(self, seconds):
        """The beat nearest to seconds (Snap to beat on), else seconds."""
        if not self.snapping:
            return seconds
        i = bisect.bisect_left(self._beats, seconds)
        near = [self._beats[k] for k in (i - 1, i) if 0 <= k < len(self._beats)]
        return min(near, key=lambda b: abs(b - seconds))

    def measures_range(self, anchor, pointer):
        """Select full measures: whole measures counted from the beat nearest where the drag started."""
        from src.features.measures import full_measures
        beats = self._beats
        nearest = lambda t: min((k for k in (bisect.bisect_left(beats, t) - 1, bisect.bisect_left(beats, t)) if 0 <= k < len(beats)),
                                key=lambda k: abs(beats[k] - t))
        a = nearest(anchor)
        inside = max(0, min(len(beats) - 1, bisect.bisect_right(beats, pointer) - 1))
        if pointer < beats[a]:
            inside = min(inside, a - 1) if a > 0 else 0
            a = max(0, a - 1)  # dragging back: the anchor is the beat that ends where the drag started
        starts = sorted(i for i in self._bars if i < len(beats))
        first, last = full_measures(len(beats), starts, a, inside, self.per_bar or 4)
        if last <= first:
            return None
        return beats[first], beats[last]

    def snap_range(self, start, end, anchor=None):
        """A dragged stretch on whole beats: from the beat nearest where it started to the beat nearest the pointer
        (owner, 23 Nov: "snap starting with the beat you're hovering over and then be able to drag to new beats"),
        at least one beat long."""
        if not self.snapping:
            return start, end
        if self.full_measures and anchor is not None:
            span = self.measures_range(anchor, end if abs(anchor - start) < abs(anchor - end) else start)
            if span is not None:
                return span
        beats = self._beats
        nearest = lambda t: min((k for k in (bisect.bisect_left(beats, t) - 1, bisect.bisect_left(beats, t)) if 0 <= k < len(beats)),
                                key=lambda k: abs(beats[k] - t))
        i, j = nearest(start), nearest(end)
        if j <= i:
            j = min(len(beats) - 1, i + 1)
        return beats[i], beats[j]

    def bar_marks(self):
        """With Snap to beat, a red line at the loop's start and after every bar's worth of beats in it (owner,
        16 Nov: "4 beats in a row ... keep adding red lines after each additional measure"); none under one bar."""
        if not self.snapping or self._loop_start is None or self._loop_end is None:
            return []
        beats, per_bar = self._beats, max(1, int(round(self.per_bar or 4)))
        first = bisect.bisect_left(beats, self._loop_start - 0.02)
        last = bisect.bisect_right(beats, self._loop_end + 0.02) - 1
        if first >= len(beats) or last - first < per_bar:
            return []
        return [beats[k] for k in range(first, last + 1, per_bar)]

    KEPT_COLOR = QColor(166, 227, 161)

    def set_kept(self, spans, label="Original"):
        self._kept = [tuple(span) for span in spans or []]
        self.kept_label = label
        self.update()

    def set_unfollowed(self, spans):
        self._unfollowed = list(spans or [])
        self.update()

    def set_tap_marks(self, marks):
        self._tap_marks = sorted(marks)
        self.update()

    def start_downbeat_pick(self, series=False):
        """The next click sets the downbeat; with ``series``, every click does until ``stop_downbeat_pick``."""
        self.pick_downbeat = True
        self.pick_series = series
        self._update_cursor()
        self.update()

    def stop_downbeat_pick(self):
        self.pick_downbeat = False
        self.pick_series = False
        self._update_cursor()
        self.update()

    def set_loop(self, start, end):
        self._loop_start = start
        self._loop_end = end
        self.update()

    # ----- view -------------------------------------------------------------
    @property
    def is_interacting(self):
        return any((self._scrubbing, self._drag_start is not None, self._loop_edge_drag,
                    self._loop_move is not None, self._trim_drag, self._marker_drag is not None))

    @property
    def zoom_factor(self):
        return self._zoom

    @property
    def _range_duration(self):
        return max(0.01, self._range_end - self._range_start)

    @property
    def view_start_fraction(self):
        max_start = self._range_duration - self._view_duration
        return max(0.0, min(1.0, (self._view_start - self._range_start) / max_start)) if max_start > 1e-9 else 0.0

    @property
    def view_center_time(self):
        return self._view_start + self._view_duration / 2

    def set_zoom(self, factor: float, center_time=None):
        center_time = self.view_center_time if center_time is None else center_time
        self._zoom = max(1.0, min(64.0, factor))
        self._view_duration = self._range_duration / self._zoom
        self._set_view_start(center_time - self._view_duration / 2, force=True, free=self.follow_center and self._zoom > 1.0)

    def set_view_start_fraction(self, fraction: float):
        max_start = self._range_duration - self._view_duration
        self._set_view_start(self._range_start + max(0.0, min(1.0, fraction)) * max_start)

    def _set_view_start(self, start, force=False, free=False):
        # "free" lets the view run past the ends, which show as black.
        if not free:
            max_start = self._range_end - self._view_duration
            start = max(self._range_start, min(max_start, start))
        if force or abs(start - self._view_start) > 1e-9:
            self._view_start = start
            self._resample_envelope()
            self.update()
            self.viewChanged.emit()

    def _resample_envelope(self):
        width = max(1, self.width())
        count = self._sample_count
        if not count or self._duration <= 0 or (self._samples is None and self._peaks is None):
            self._envelope = None
            return
        start = min(count - 1, max(0, int(self._view_start / self._duration * count)))
        end = max(start + 1, min(count, int((self._view_start + self._view_duration) / self._duration * count)))
        per_pixel = self._view_duration / self._duration * count / width

        def fixed_size(value):
            # Fixed chunk sizes on a fixed grid stop the bars shimmering as the view moves.
            return 2 ** int(math.log2(max(1.0, value)))
        if self._peaks is not None and (per_pixel >= PEAK_BLOCK or self._samples is None):
            # Stored blocks keep long files quick to draw.
            chunk = fixed_size(per_pixel / PEAK_BLOCK)
            first = start // PEAK_BLOCK // chunk * chunk
            data = self._peaks[first:end // PEAK_BLOCK + 1]
            usable = (len(data) // chunk) * chunk
            if not usable:
                self._envelope = None
                return
            self._env_span = (first * PEAK_BLOCK / count * self._duration, (first + usable) * PEAK_BLOCK / count * self._duration)
            group = data[:usable].reshape(-1, chunk, 3)
            self._envelope = (
                group[:, :, 0].min(axis=1), group[:, :, 1].max(axis=1),
                np.sqrt(np.mean(np.square(group[:, :, 2]), axis=1)),
            )
            return
        chunk = fixed_size(per_pixel)
        first = start // chunk * chunk
        visible = np.asarray(self._samples[first:min(end, count)])
        usable = (len(visible) // chunk) * chunk
        if not usable:
            self._envelope = None
            return
        self._env_span = (first / count * self._duration, (first + usable) / count * self._duration)
        values = visible[:usable].reshape(-1, chunk)
        self._envelope = (values.min(axis=1), values.max(axis=1), np.sqrt(np.mean(np.square(values), axis=1)))

    def set_position(self, seconds: float):
        moved = abs(seconds - self._last_position) > 1e-4
        self._last_position = seconds
        self._position = seconds
        if self._zoom > 1.0 and not self.is_interacting and moved:
            loop = self._loop_start is not None and self._loop_end is not None
            if loop and self._loop_end - self._loop_start <= self._view_duration * 0.96 and \
                    self._loop_start - 0.05 <= seconds <= self._loop_end + 0.05:
                # Playing a loop that fits on screen: the waveform stays still (owner, 16 Nov), only moving once if
                # the loop isn't wholly in view. A longer loop scrolls as usual.
                view_end = self._view_start + self._view_duration
                if not (self._view_start <= self._loop_start and self._loop_end <= view_end):
                    middle = (self._loop_start + self._loop_end) / 2
                    self._set_view_start(middle - self._view_duration / 2)
            elif self.follow_center:
                # Glide to the centred view rather than jumping there.
                target = seconds - self._view_duration / 2
                self._set_view_start(self._view_start + (target - self._view_start) * 0.25, free=True)
            elif not self._view_start <= seconds <= self._view_start + self._view_duration:
                self._set_view_start(seconds - self._view_duration * 0.1)
        self.update()

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120.0
        if not steps or not self._duration:
            event.ignore()
            return
        # Zoom around the time marker, or the middle of the selected loop. That
        # point keeps its place on screen and eases toward the centre as you zoom in.
        if self._loop_start is not None and self._loop_end is not None:
            anchor = (self._loop_start + self._loop_end) / 2
        else:
            anchor = self._position
        if not self._view_duration:
            return
        place = (anchor - self._view_start) / self._view_duration
        place = max(0.0, min(1.0, place))
        if steps > 0 and self.follow_center:
            place += (0.5 - place) * min(1.0, 0.2 * steps)
        self._zoom = max(1.0, min(64.0, self._zoom * 1.25 ** steps))
        self._view_duration = self._range_duration / self._zoom
        if self._zoom <= 1.0:
            self._set_view_start(self._range_start, force=True)
        else:
            self._set_view_start(anchor - place * self._view_duration, force=True, free=self.follow_center)
        event.accept()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resample_envelope()

    def _time_to_x(self, seconds):
        if self._view_duration <= 0:
            return 0
        return int((seconds - self._view_start) / self._view_duration * self.width())

    def _x_to_time(self, x) -> float:
        if not self._view_duration or not self.width():
            return 0.0
        low, high = (0.0, self._duration) if self._trim_mode else (self._range_start, self._range_end)
        return max(low, min(high, self._view_start + x / self.width() * self._view_duration))

    # ----- painting ---------------------------------------------------------
    def _wave_image(self):
        """The waveform as a picture at the screen's true resolution, redrawn only when the view changes.

        Filling pixel columns directly takes a few milliseconds. Drawing it as one huge
        smoothed shape took about 0.2 s on tall waveforms, and the sound had to wait for it.
        """
        ratio = self.devicePixelRatioF()
        width, height = max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio))
        envelope = self._envelope
        settings = (width, height, self._view_start, self._view_duration, self._gain, self._env_span)
        memo = self._wave_memo
        if memo is not None and memo[0] is envelope and memo[1] == settings and not memo[3]:
            return memo[2]
        # While scrolling on a very large window, draw coarser; it sharpens as soon as the view stops.
        scrolling = memo is not None and memo[1][:2] == settings[:2] and memo[1][2] != settings[2]
        coarse = scrolling and width * height > WAVE_SCROLL_PIXELS
        if coarse:
            shrink = math.sqrt(WAVE_SCROLL_PIXELS / (width * height))
            width, height, ratio = max(1, round(width * shrink)), max(1, round(height * shrink)), ratio * shrink
        mins, maxs, rms = envelope
        span = self._env_span
        xs = (span[0] - self._view_start + (np.arange(len(mins)) + 0.5) / len(mins) * (span[1] - span[0])) / self._view_duration * width
        columns = np.arange(width, dtype=np.float32) + 0.5
        half_step = 0.5 * (xs[1] - xs[0]) if len(xs) > 1 else width
        inside = (columns >= xs[0] - half_step) & (columns <= xs[-1] + half_step)
        middle = height / 2
        scale = middle * 0.92 * self._gain

        def edge(values):
            return np.clip(np.rint(middle - np.interp(columns, xs, values) * scale), 0, height).astype(np.int32)
        peak_top, peak_bottom = edge(maxs), edge(mins)
        body_top, body_bottom = edge(rms), edge(-rms)
        # Every column shows at least one pixel, so quiet passages keep a visible line.
        peak_bottom = np.maximum(peak_bottom, np.minimum(peak_top + 1, height))
        body_bottom = np.maximum(body_bottom, np.minimum(body_top + 1, height))
        # Each column is five runs from top to bottom: nothing, peak, body, peak, nothing.
        body_top = np.clip(body_top, peak_top, peak_bottom)
        body_bottom = np.clip(body_bottom, body_top, peak_bottom)
        peak_top, peak_bottom, body_top, body_bottom = (np.where(inside, values, height) for values in (peak_top, peak_bottom, body_top, body_bottom))
        runs = np.stack((peak_top, body_top - peak_top, body_bottom - body_top, peak_bottom - body_bottom, height - peak_bottom), axis=1)
        # Dim peaks behind a bright average-loudness body: loud music still shows its shape.
        colours = np.tile(np.array([0, 0xFF3F6F7D, 0xFF89DCEB, 0xFF3F6F7D, 0], dtype=np.uint32), width)
        pixels = np.repeat(colours, runs.ravel()).reshape(width, height).T.copy()
        image = QImage(pixels.data, width, height, 4 * width, QImage.Format.Format_ARGB32_Premultiplied).copy()
        image.setDevicePixelRatio(ratio)
        self._wave_memo = (envelope, settings, image, coarse)
        return image

    def paintEvent(self, event):
        painter = QPainter(self)
        rect = self.rect()
        painter.fillRect(rect, QColor("#1e1e2e"))
        # Beyond the ends of the track is black.
        left_end, right_end = self._time_to_x(self._range_start), self._time_to_x(self._range_end)
        if self._duration and left_end > 0:
            painter.fillRect(0, 0, left_end, rect.height(), QColor("black"))
        if self._duration and right_end < rect.width():
            painter.fillRect(right_end, 0, rect.width() - right_end, rect.height(), QColor("black"))
        if self._message and self._envelope is None:
            painter.setPen(QColor("#a6adc8"))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._message)
        has_loop = self._loop_start is not None and self._loop_end is not None and self._view_duration > 0
        if has_loop:
            x1 = max(0, self._time_to_x(self._loop_start))
            x2 = min(rect.width(), self._time_to_x(self._loop_end))
            if x2 > x1 or (self._loop_end > self._loop_start and 0 <= x1 <= rect.width()):
                # A very short loop on a long track still shows clearly.
                narrow = x2 - x1 < self.NARROW_LOOP
                wide = max(x2 - x1, self.NARROW_LOOP)
                painter.fillRect(x1, 0, wide, rect.height(), QColor(100, 180, 255, 130 if narrow else 70 if self._loop_moving else 55))
        if self._envelope is not None:
            painter.drawImage(0, 0, self._wave_image())
            if self.caption:
                painter.setPen(QColor(255, 255, 255, 170))
                painter.drawText(rect.adjusted(6, 2, -6, -3), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom), self.caption)
        if self._trim_mode or (self._range_start, self._range_end) == (0.0, self._duration):
            # Darken audio outside the trim range.
            if self._trim_start > 0:
                x = max(0, min(rect.width(), self._time_to_x(self._trim_start)))
                painter.fillRect(0, 0, x, rect.height(), QColor(10, 11, 17, 175))
            if self._trim_end < self._duration:
                x = max(0, min(rect.width(), self._time_to_x(self._trim_end)))
                painter.fillRect(x, 0, rect.width() - x, rect.height(), QColor(10, 11, 17, 175))
        if self._unfollowed and self._view_duration > 0:
            # Where the beat couldn't be followed: right-click there to find it.
            for start, end in self._unfollowed:
                a, b = self._time_to_x(start), self._time_to_x(end)
                if b > 0 and a < rect.width():
                    # A thin line along the bottom, not a full-height band: the bands looked like selections (a tester,
                    # 19 Nov, thought an old selection was in the way).
                    painter.fillRect(QRectF(a, rect.height() - 5, b - a, 5), QColor(243, 139, 168, 200))
        if self._kept and self._view_duration > 0:
            # Kept stretches: a green bar along the bottom, named when there's room.
            painter.save()
            font = painter.font()
            font.setPointSizeF(max(7.0, font.pointSizeF() * 0.85))
            painter.setFont(font)
            bar = 7
            for start, end in self._kept:
                a, b = self._time_to_x(start), self._time_to_x(end)
                if b > 0 and a < rect.width():
                    painter.fillRect(QRectF(a, rect.height() - bar, b - a, bar), self.KEPT_COLOR)
                    painter.fillRect(QRectF(a, 0, b - a, rect.height()), QColor(166, 227, 161, 22))
                    label = self.kept_label
                    width = painter.fontMetrics().horizontalAdvance(label) + 8
                    if b - max(a, 0) > width:
                        painter.setPen(self.KEPT_COLOR)
                        painter.drawText(QRectF(max(a, 0) + 4, rect.height() - bar - 16, width, 14),
                                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
            painter.restore()
        if self._beats and self._view_duration > 0:
            pixels_per_beat = rect.width() / self._view_duration * self._duration / max(1, len(self._beats))
            first = bisect.bisect_left(self._beats, self._view_start)
            last = bisect.bisect_right(self._beats, self._view_start + self._view_duration)
            # Beats are dots on the centre line, bigger at the start of each bar,
            # so the waveform stays clear. They show only when there's room.
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            middle = rect.height() / 2
            per_bar = max(1, len(self._beats) / max(1, len(self._bars)))
            for index in range(first, last):
                bar = index in self._bars
                if bar and pixels_per_beat * per_bar >= 10:
                    painter.setBrush(QColor(249, 226, 175, 235))
                    radius = 3.5
                elif not bar and pixels_per_beat >= 9:
                    painter.setBrush(QColor(249, 226, 175, 150))
                    radius = 2.0
                else:
                    continue
                x = (self._beats[index] - self._view_start) / self._view_duration * rect.width()
                painter.drawEllipse(QPointF(x, middle), radius, radius)
            painter.restore()
        if self._tap_marks and self._view_duration > 0:
            # Marks the player tapped with B: short white ticks at top and bottom.
            painter.setPen(QPen(QColor(255, 255, 255, 220), 2))
            first = bisect.bisect_left(self._tap_marks, self._view_start)
            last = bisect.bisect_right(self._tap_marks, self._view_start + self._view_duration)
            for seconds in self._tap_marks[first:last]:
                x = self._time_to_x(seconds)
                painter.drawLine(x, rect.height() - 14, x, rect.height())
                painter.drawLine(x, self.strip() + 2, x, self.strip() + 14)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if has_loop:
            for edge, time in (("start", self._loop_start), ("end", self._loop_end)):
                x = self._time_to_x(time)
                active = self._hover == edge or self._loop_edge_drag == edge
                painter.setPen(QPen(QColor("#64b4ff"), 3 if active else 1,
                                    Qt.PenStyle.SolidLine if active else Qt.PenStyle.DashLine))
                painter.drawLine(x, 0, x, rect.height())
                if active or self._hover == "loop":
                    # Grip handle in the middle of the edge.
                    handle = QRect(x - 5, rect.height() // 2 - 16, 10, 32)
                    painter.setPen(QPen(QColor("#1e1e2e"), 1))
                    painter.setBrush(QColor("#64b4ff"))
                    painter.drawRoundedRect(handle, 4, 4)
                    painter.setPen(QPen(QColor("#1e1e2e"), 1))
                    for dy in (-6, 0, 6):
                        painter.drawLine(x - 2, rect.height() // 2 + dy, x + 2, rect.height() // 2 + dy)
        handle = self._move_handle_rect() if has_loop else None
        if handle is not None:
            # The middle handle (owner, 19 Nov): drag it to move the selection; a drag anywhere else makes a new one.
            active = self._hover == "handle" or self._loop_move is not None
            # Dark blue with white marks, so it stands out on the light waveform.
            painter.setPen(QPen(QColor("white"), 1.5))
            painter.setBrush(QColor("#0b4fd8") if active else QColor("#1e66f5"))
            painter.drawRoundedRect(handle, 6, 6)
            painter.setPen(QPen(QColor("white"), 2))
            cx, cy = handle.center().x(), handle.center().y()
            for dx in (-6, 0, 6):
                painter.drawLine(QPointF(cx + dx, cy - 6), QPointF(cx + dx, cy + 6))
            for side in (-1, 1):  # small arrows: it moves sideways
                tip = cx + side * (handle.width() / 2 - 4)
                painter.drawLine(QPointF(tip, cy), QPointF(tip - side * 6, cy - 5))
                painter.drawLine(QPointF(tip, cy), QPointF(tip - side * 6, cy + 5))
        if has_loop:
            marks = self.bar_marks()
            if marks:
                painter.setPen(QPen(QColor("#f38ba8"), 2))
                for seconds in marks:
                    x = self._time_to_x(seconds)
                    if 0 <= x <= rect.width():
                        painter.drawLine(x, self.strip(), x, rect.height())
        if self._trim_mode:
            for is_start, trim_time in ((True, self._trim_start), (False, self._trim_end)):
                trim_x = max(0, min(rect.width() - 1, self._time_to_x(trim_time)))
                painter.setPen(QPen(QColor("#f9e2af"), 3))
                painter.drawLine(trim_x, 0, trim_x, rect.height())
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#f9e2af"))
                if is_start:
                    points = [QPoint(trim_x, 0), QPoint(trim_x + 12, 8), QPoint(trim_x, 16)]
                else:
                    points = [QPoint(trim_x, rect.height()), QPoint(trim_x - 12, rect.height() - 8), QPoint(trim_x, rect.height() - 16)]
                painter.drawPolygon(QPolygon(points))
        for start, end in self._section_pairs:
            x1 = self._time_to_x(start)
            x2 = self._time_to_x(end)
            if x2 >= 0 and x1 <= rect.width():
                # A band to click on, brighter under the pointer.
                band = QColor(SECTION_COLOR)
                band.setAlpha(110 if self._hover == ("section", start) else 45)
                painter.fillRect(QRect(max(0, x1), 0, min(rect.width(), x2) - max(0, x1), self.strip()), band)
        self._label_hidden = set()
        for index, (time, label, color) in enumerate(self._markers):
            x = self._time_to_x(time)
            if 0 <= x <= rect.width():
                marker_color = QColor(color)
                if color.lower() == SECTION_COLOR:
                    draw_section_marker(painter, x, 0, self.SECTION_MARKER, self.on_beat(time))
                    if label:
                        self._draw_section_label(painter, index, x, label)
                    continue
                painter.setPen(QPen(marker_color, 2))
                painter.drawLine(x, 0, x, 20)
                if label:
                    painter.setPen(QPen(marker_color, 1))
                    painter.drawText(x + 4, 16, label)
        if self._duration and self._view_start <= self._position <= self._view_start + self._view_duration:
            x = self._time_to_x(self._position)
            thick = self._scrubbing or self._hover == "playhead"
            painter.setPen(QPen(QColor(SECTION_COLOR), 4 if thick else 2))
            painter.drawLine(x, 0, x, rect.height())
        if self.pick_downbeat:
            painter.setPen(QColor("#f9e2af"))
            painter.drawText(rect.adjusted(0, 4, 0, 0), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                             "Click where a bar starts (zoom in first if you like)")
        if self._drag_start is not None and self._drag_cur is not None:
            low, high = self.snap_range(*sorted((self._drag_start, self._drag_cur)), anchor=self._drag_start)
            x1 = max(0, self._time_to_x(low))
            x2 = min(rect.width(), self._time_to_x(high))
            if x2 > x1:
                painter.fillRect(x1, 0, x2 - x1, rect.height(), QColor(255, 200, 0, 50))

    # ----- hit testing ------------------------------------------------------
    def strip(self):
        """How far down the section band (and the markers' grab) reaches: SECTION_STRIP, but no more than a sixth of a
        short waveform (owner, 23 Nov: on an 80-pixel waveform the band took a third of it, so presses kept looping
        a section instead of starting a new selection)."""
        return min(self.SECTION_STRIP, max(10, self.height() // 6))

    def _section_at(self, x, y):
        """The section whose band is under the pointer, as (start, end), or None."""
        if y > self.strip() or self._trim_mode:
            return None
        for start, end in self._section_pairs:
            if self._time_to_x(start) <= x <= self._time_to_x(end):
                return start, end
        return None

    def section_clicked(self, seconds, modifiers):
        """A click on a section band elsewhere (the score): the same loop as a click here."""
        for start, end in self._section_pairs:
            if start <= seconds <= end:
                self.sectionLoopRequested.emit(*self._section_choice(start, end, modifiers))
                return True
        return False

    def _section_choice(self, start, end, modifiers):
        """Ctrl adds a neighbouring section to the loop; Shift adds every section up to this one."""
        loop = (self._loop_start, self._loop_end)
        if loop[0] is None or loop[1] is None:
            return start, end
        extend = modifiers & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier)
        if extend and loop[1] - loop[0] > end - start + 1e-3:
            # Several sections selected: Shift or Ctrl+click on the one at either end takes it out, and play starts
            # from the start of what's left (owner, 28 Nov 2026).
            if abs(start - loop[0]) < 1e-3:
                return end, loop[1]
            if abs(end - loop[1]) < 1e-3:
                return loop[0], start
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            return min(start, loop[0]), max(end, loop[1])
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            if abs(start - loop[1]) < 1e-3 or abs(end - loop[0]) < 1e-3 or (start >= loop[0] - 1e-3 and end <= loop[1] + 1e-3):
                return min(start, loop[0]), max(end, loop[1])
        return start, end

    def _section_end_x(self, index):
        """Where the section starting at this marker ends on screen: the next section marker, or the end of the track."""
        time = self._markers[index][0]
        later = [t for t, _label, color in self._markers if color.lower() == SECTION_COLOR and t > time + 1e-6]
        return self._time_to_x(min(later) if later else self._duration)

    def _draw_section_label(self, painter, index, x, label):
        """A section's name between its marker and the next (owner, 14 Nov); where it doesn't fit, an i in a
        circle on the marker, and the name shows on hover."""
        half = self.SECTION_MARKER // 2
        room = self._section_end_x(index) - x - half - 8
        width = painter.fontMetrics().horizontalAdvance(label)
        if width <= room:
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QRect(x + half + 3, 0, int(room) + 4, self.strip() - 6),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
            return
        self._label_hidden.add(index)
        radius = 6
        centre = QPoint(x, 7)
        painter.setPen(QPen(QColor("#ffffff"), 1.2))
        painter.setBrush(QColor("#1e66f5"))
        painter.drawEllipse(centre, radius, radius)
        font = painter.font()
        small = painter.font()
        small.setPixelSize(10)
        small.setBold(True)
        painter.setFont(small)
        painter.drawText(QRect(centre.x() - radius, centre.y() - radius, 2 * radius, 2 * radius), Qt.AlignmentFlag.AlignCenter, "i")
        painter.setFont(font)

    def _marker_at(self, x, y):
        if y > self.strip():
            return None
        best, best_distance = None, self.MARKER_GRAB + 1
        for index, (time, _label, color) in enumerate(self._markers):
            if y > self.MARKER_STRIP and color.lower() != SECTION_COLOR:
                continue
            distance = abs(x - self._time_to_x(time))
            if distance < best_distance:
                best, best_distance = index, distance
        return best

    def _near_playhead(self, x):
        return self._duration > 0 and self.grab_playhead and abs(x - self._time_to_x(self._position)) <= self.PLAYHEAD_GRAB

    def _loop_edge_at(self, x, reach=None):
        if self._loop_start is None or self._loop_end is None or self._trim_mode:
            return None
        to_start = abs(x - self._time_to_x(self._loop_start))
        to_end = abs(x - self._time_to_x(self._loop_end))
        if min(to_start, to_end) > (self.LOOP_EDGE_GRAB if reach is None else reach):
            return None
        return "start" if to_start <= to_end else "end"

    def _move_handle_rect(self):
        """The selection's middle handle: at the middle of the part of it in view, on the waveform's centre line
        (owner, 19 Nov: in the middle, not at the top)."""
        if self._loop_start is None or self._loop_end is None or self._trim_mode or self._view_duration <= 0:
            return None
        x1, x2 = self._time_to_x(self._loop_start), self._time_to_x(self._loop_end)
        a, b = max(0.0, x1), min(float(self.width()), x2)
        if b < a:
            return None
        width, height = self.MOVE_HANDLE
        return QRectF((a + b) / 2 - width / 2, self.height() / 2 - height / 2, width, height)

    def _on_move_handle(self, x, y):
        handle = self._move_handle_rect()
        return handle is not None and handle.adjusted(-3, -3, 3, 3).contains(QPointF(x, y))

    def _loop_edge_in_view(self):
        end = self._view_start + self._view_duration
        return any(edge is not None and self._view_start <= edge <= end for edge in (self._loop_start, self._loop_end))

    def _inside_loop(self, time):
        return self._loop_start is not None and self._loop_end is not None and self._loop_start <= time <= self._loop_end

    def _hover_target(self, x):
        if self._trim_mode:
            return None
        edge = self._loop_edge_at(x)
        if edge:
            return edge
        if self._near_playhead(x):
            # The selection's edge wins over the play line beside it (owner, 16 Nov: near the end of a loop the red
            # line made the right marker hard to grab): with both in reach, the edge is taken.
            return self._loop_edge_at(x, self.LOOP_EDGE_GRAB + self.PLAYHEAD_GRAB) or "playhead"
        if self._inside_loop(self._x_to_time(x)):
            return "loop"
        return None

    def _update_cursor(self):
        if self.pick_downbeat:
            shape = Qt.CursorShape.CrossCursor
        elif self._trim_mode:
            shape = Qt.CursorShape.SizeHorCursor
        elif self._loop_move is not None:
            shape = Qt.CursorShape.ClosedHandCursor
        elif self._hover in ("start", "end", "playhead", "marker"):
            shape = Qt.CursorShape.SizeHorCursor
        elif self._hover == "handle":
            shape = Qt.CursorShape.OpenHandCursor
        elif isinstance(self._hover, tuple):
            shape = Qt.CursorShape.PointingHandCursor
        else:
            shape = Qt.CursorShape.ArrowCursor
        self.setCursor(shape)

    # ----- mouse ------------------------------------------------------------
    picking = None  # a function given a time: the next left click picks a bar (iReal Pro placement, owner 3 Dec 2026)

    def mousePressEvent(self, event):
        x = int(event.position().x())
        time = self._x_to_time(x)
        y = int(event.position().y())
        if self.picking is not None and event.button() == Qt.MouseButton.LeftButton:
            self._picked_press = True
            self.picking(time)
            return
        self._picked_press = False
        if event.button() == Qt.MouseButton.RightButton:
            if not self.is_interacting:
                marker = self._marker_at(x, y)
                if marker is not None:
                    self.markerMenuRequested.emit(marker, event.globalPosition().toPoint())
                else:
                    self.contextRequested.emit(time, event.globalPosition().toPoint())
            return
        if event.button() != Qt.MouseButton.LeftButton or not self._duration:
            return
        # Where the press was: a click that hardly moves always jumps here, whatever it landed on (owner, 15 Nov:
        # clicks while playing took several tries, grabbing the playhead, a beat dot or making a tiny loop).
        self._press = (x, time)
        self._press_moved = False
        if self.pick_downbeat:
            self._pick_press = self.pick_series  # a drag from here stops the clicking (see mouseMoveEvent)
            self.pick_downbeat = self.pick_series
            self._ignore_release = True
            self._update_cursor()
            self.downbeatPicked.emit(time)
            self.update()
            return
        if self._trim_mode:
            y = int(event.position().y())
            if abs(x - self._time_to_x(self._trim_start)) <= 14 and y < self.height() // 2:
                self._trim_drag = "start"
                return
            if abs(x - self._time_to_x(self._trim_end)) <= 14 and y >= self.height() // 2:
                self._trim_drag = "end"
                return
        if not self._trim_mode:
            marker = self._marker_at(x, y)
            if marker is not None:
                self.begin_marker_drag(marker)
                return
            if self._hover_target(x) in ("start", "end"):
                # A loop edge on a beat (Snap to beat) is the edge, not the beat dot under it.
                self._loop_edge_drag = self._hover_target(x)
                return
            if self._on_move_handle(x, y):
                # The middle handle: hold and drag to move the selection (owner, 19 Nov). It sits on the centre line,
                # so it wins over the beat dots under it.
                self._loop_move = (x, time, self._loop_start, self._loop_end)
                self._loop_moving = False
                self._update_cursor()
                return
            beat = self._beat_dot_at(x, y)
            if beat is not None:
                self._beat_drag = beat  # drag a beat dot on the centre line to realign it
                return
        target = self._hover_target(x)
        if target in ("start", "end"):
            self._loop_edge_drag = target
            return
        if target == "playhead":
            self._scrubbing = True
            self._scrub_time = self._position
            self._scrub_x = x
            self.scrubStarted.emit()
            self.update()
            return
        section = self._section_at(x, y)
        self._section_click = None
        if section is not None:
            # A click on the band loops the section; a press that becomes a drag makes a new selection instead (owner,
            # 23 Nov: he couldn't get rid of the old selection to make a new one near the section markers).
            self._section_click = self._section_choice(*section, event.modifiers())
            self._clear_on_drag = self._loop_start is not None
            self._drag_start = time
            self._drag_cur = time
            return
        if target == "loop":
            # Inside the selection but not on its handle: a drag makes a new selection (owner, 19 Nov; a tester
            # couldn't select over an old one). A plain click jumps there and keeps the selection, so the old one
            # goes only once the press becomes a drag (mouseMoveEvent).
            self._clear_on_drag = True
        else:
            self.loopCleared.emit()
        self._drag_start = time
        self._drag_cur = time

    def _auto_scroll(self, x):
        """Dragging up to or past an edge of a zoomed view keeps scrolling toward the pointer."""
        self._drag_x = x
        if self._zoom > 1.0 and (x < self.EDGE or x > self.width() - self.EDGE):
            if not self._drag_timer.isActive():
                self._drag_timer.start()
            overshoot = min(x - self.EDGE, -6) if x < self.EDGE else max(x - self.width() + self.EDGE, 6)
            self._set_view_start(self._view_start + overshoot / max(1, self.width()) * self._view_duration * 0.5)

    def _drag_tick(self):
        """The pointer is resting at an edge: carry on scrolling and extending the drag."""
        if not self.is_interacting or not (self._drag_x < self.EDGE or self._drag_x > self.width() - self.EDGE):
            self._drag_timer.stop()
            return
        position = QPointF(self._drag_x, self.height() / 2)
        self.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, position, self.mapToGlobal(position), Qt.MouseButton.NoButton,
                                        Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._trim_mode:
            return
        x = int(event.position().x())
        if self._loop_edge_at(x) or self._marker_at(x, int(event.position().y())) is not None:
            self.mousePressEvent(event)
            return
        # The first click already jumped here; start playing from this point.
        self._ignore_release = True
        self.playFromRequested.emit(self._x_to_time(x))

    def _beat_dot_at(self, x, y):
        """The beat whose dot is under the pointer (on the centre line), or None."""
        if not self._beats or self._view_duration <= 0 or abs(y - self.height() / 2) > 7:
            return None
        seconds = self._x_to_time(x)
        index = bisect.bisect_left(self._beats, seconds)
        near = [i for i in (index - 1, index) if 0 <= i < len(self._beats)]
        best = min(near, key=lambda i: abs(self._time_to_x(self._beats[i]) - x), default=None)
        return best if best is not None and abs(self._time_to_x(self._beats[best]) - x) <= 5 else None

    def mouseMoveEvent(self, event):
        x = int(event.position().x())
        press = getattr(self, "_press", None)
        if press is not None and not self._press_moved:
            if abs(x - press[0]) < self.CLICK_SLOP:
                return  # still a click
            self._press_moved = True
            if getattr(self, "_clear_on_drag", False):
                self._clear_on_drag = False
                self.loopCleared.emit()
            if getattr(self, "_pick_press", False):
                # Dragging while beats were being clicked: the player wants a selection, so the clicking stops
                # (a tester, 18 Nov: dragging stopped working for a while; clicks waiting for beats were one cause).
                self._pick_press = False
                self.stop_downbeat_pick()
                self._ignore_release = False
                self.pickCancelled.emit()
                self.loopCleared.emit()
                self._drag_start = self._drag_cur = press[1]
        if self._beat_drag is not None:
            index = self._beat_drag
            low = self._beats[index - 1] + 0.03 if index > 0 else 0.0
            high = self._beats[index + 1] - 0.03 if index + 1 < len(self._beats) else self._duration
            self._beats[index] = max(low, min(high, self._x_to_time(x)))
            self.update()
            return
        if self._marker_drag is not None:
            self._auto_scroll(x)
            self.marker_drag_to(self._x_to_time(x))
        elif self._trim_drag is not None:
            time = max(0.0, min(self._duration, self._view_start + x / max(1, self.width()) * self._view_duration))
            if self._trim_drag == "start":
                self._trim_start = max(0.0, min(time, self._trim_end - 0.05))
            else:
                self._trim_end = min(self._duration, max(time, self._trim_start + 0.05))
            self.update()
        elif self._scrubbing:
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier or self.slow_scrub:
                # Fine scrub: move by a fraction of a frame per pixel.
                self._scrub_time += (x - self._scrub_x) * self.fine_seconds_per_pixel
            else:
                self._auto_scroll(x)
                self._scrub_time = self._x_to_time(x)
            self._scrub_time = max(self._range_start, min(self._range_end, self._scrub_time))
            self._scrub_x = x
            self._position = self._scrub_time
            self.scrubbed.emit(self._scrub_time)
            self.update()
        elif self._loop_edge_drag is not None:
            self._auto_scroll(x)
            time = self.snap_time(self._x_to_time(x))
            if self.full_measures and self.snapping:
                # Whole measures, counted from the other end (owner, 17 Dec 2026).
                pointer = self._x_to_time(x)
                if self._loop_edge_drag == "start":
                    span = self.measures_range(self._loop_end, pointer)
                    time = span[0] if span else time
                else:
                    span = self.measures_range(self._loop_start, pointer)
                    time = span[1] if span else time
            if self._loop_edge_drag == "start":
                self._loop_start = max(self._trim_start, min(time, self._loop_end - 0.05))
            else:
                self._loop_end = min(self._trim_end, max(time, self._loop_start + 0.05))
            self.loopPreview.emit(self._loop_edge_drag, self._loop_start, self._loop_end)
            self.update()
        elif self._loop_move is not None:
            press_x, press_time, start, end = self._loop_move
            if not self._loop_moving and abs(x - press_x) < 4:
                return
            self._loop_moving = True
            self._auto_scroll(x)
            length = end - start
            new_start = start + self._x_to_time(x) - press_time
            new_start = max(self._trim_start, min(new_start, self._trim_end - length))
            if self.snapping:
                # On beats: the start goes to the nearest beat and the loop keeps its number of beats.
                index = bisect.bisect_left(self._beats, start - 0.02)
                count = max(1, bisect.bisect_right(self._beats, end + 0.02) - 1 - index)
                snapped = self.snap_time(new_start)
                k = self._beats.index(snapped)
                if k + count < len(self._beats):
                    new_start, length = snapped, self._beats[k + count] - snapped
            self._loop_start, self._loop_end = new_start, new_start + length
            self.loopPreview.emit("move", self._loop_start, self._loop_end)
            self.update()
        elif self._drag_start is not None:
            self._auto_scroll(x)
            self._drag_cur = self._x_to_time(x)
            self.update()
        else:
            y = int(event.position().y())
            section = self._section_at(x, y)
            marker = None if self._trim_mode else self._marker_at(x, y)
            if marker is not None:
                hover = "marker"
                label = self._markers[marker][1]
                if label:
                    QToolTip.showText(event.globalPosition().toPoint(), label, self)
                elif QToolTip.isVisible():
                    QToolTip.hideText()
            elif section is not None:
                hover = ("section", section[0])
            elif not self._trim_mode and self._on_move_handle(x, y):
                hover = "handle"
            else:
                hover = self._hover_target(x)
            if hover != self._hover:
                self._hover = hover
                self.update()
            self._update_cursor()

    def leaveEvent(self, event):
        if self._hover and not self.is_interacting:
            self._hover = None
            self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event):
        if getattr(self, "_picked_press", False):
            self._picked_press = False
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        press, self._press = getattr(self, "_press", None), None
        self._pick_press = False
        inside, self._clear_on_drag = getattr(self, "_clear_on_drag", False), False
        clicked = press is not None and not self._press_moved
        if self._ignore_release:
            self._ignore_release = False
            return
        section, self._section_click = getattr(self, "_section_click", None), None
        if clicked and section is not None and self._drag_start is not None:
            self._drag_start = self._drag_cur = None  # a click on the section band: loop that section
            self.loopCleared.emit()
            self.sectionLoopRequested.emit(*section)
            self.update()
            return
        if clicked and (self._beat_drag is not None or self._scrubbing or self._drag_start is not None):
            # A plain click on a beat dot, on the playhead or anywhere else: jump there.
            self._beat_drag = None
            self._drag_start = self._drag_cur = None
            if self._scrubbing:
                self._scrubbing = False
                self.scrubFinished.emit()
            if (inside or self._loop_start is not None) and section is None:
                # A click inside the selection releases it, as a click on the score does (owner, 25 Nov: "I clicked
                # into the waveform but it didn't release the selection. Only clicking in the score released it").
                # A click on a beat dot or the playhead too (owner, 28 Nov: "If I click in or out of a selection it
                # should break the selection"); one outside it was already cleared when pressed.
                self.clickedInLoop.emit()
            self.seeked.emit(press[1])
            self.update()
            return
        if self._beat_drag is not None:
            index, self._beat_drag = self._beat_drag, None
            self.beatMoved.emit(index, self._beats[index])
            return
        if self._marker_drag is not None:
            self.end_marker_drag()
            return
        if self._trim_drag is not None:
            self._trim_drag = None
            self.trimChanged.emit(self._trim_start, self._trim_end)
            self.update()
            return
        if self._scrubbing:
            self._scrubbing = False
            self.scrubFinished.emit()
            self.update()
            return
        if self._loop_edge_drag is not None:
            self._loop_edge_drag = None
            if clicked and press is not None:
                self.clickedInLoop.emit()  # a click on an edge without moving it: a click like any other
                self.seeked.emit(press[1])
                self.update()
                return
            self.loopAdjusted.emit(self._loop_start, self._loop_end)
            self.update()
            return
        if self._loop_move is not None:
            press_time = self._loop_move[1]
            self._loop_move = None
            if self._loop_moving:
                self._loop_moving = False
                self.loopAdjusted.emit(self._loop_start, self._loop_end)
            else:
                self.loopCleared.emit()
                self.seeked.emit(press_time)
            self._update_cursor()
            self.update()
            return
        if self._drag_start is not None and self._drag_cur is not None:
            anchor = self._drag_start
            start, end = sorted((self._drag_start, self._drag_cur))
            self._drag_start = self._drag_cur = None
            if end - start > 0.05:
                self.loopDragged.emit(*self.snap_range(start, end, anchor=anchor))
            else:
                self.seeked.emit(end)
            self.update()
