"""The full score: the split instruments on staves lined up bar by bar, four bars a line, on portrait pages.

Each pitched part is drawn by its own StaffWidget, sharing one set of spacing so
that every beat lines up down the page. Drums are drawn here in drum notation.
"""

import bisect
from collections import OrderedDict

from PySide6.QtCore import QMarginsF, QRectF, QSize, Qt, QPointF
from PySide6.QtGui import QFont, QImage, QPageLayout, QPageSize, QPainter, QPdfWriter, QPen, QColor
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget

from src.features.drums import DRUM_STAFF, HANDS, foot_hihat
from src.ui.notes_panel import FLAGS_DOWN, FLAGS_UP, HEAD_BLACK, INK, StaffWidget

PAGE_DPI = 150
PAGE_WIDTH, PAGE_HEIGHT = 1133, 1508  # US Letter inside 12 mm margins, at PAGE_DPI
TITLE_HEIGHT = 70
STEP = 7  # pixels per diatonic step at PAGE_DPI
SYSTEM_GAP = 2 * STEP
BARS_PER_LINE = 4
MIN_BEAT = 3.5 * STEP  # the least room a beat gets on paper, before notes and accidentals ask for more
HEAD_X = ""  # SMuFL noteheadXBlack
DRUM_CLEF = ""  # SMuFL unpercussionClef1
LETTERS = "CDEFGAB"
PART_HEIGHT = {"grand": 46 * STEP, "treble": 24 * STEP, "bass": 24 * STEP, "drums": 22 * STEP}


class ScoreBook:
    """Lays out and draws the pages. ``parts`` is a list of dicts: name, kind, and notes or hits."""

    def __init__(self, parts, beats, bars, bpm, key=0, per_bar=4, title="Score", subdivision=2, even=True, swing=True,
                 chords=None, start=None, end=None, written_octave=0, compound=False, use_ottava=True,
                 key_changes=None, meter_changes=None, bar_lines=True, fermatas=None):
        self.parts = parts
        # From a bar on: a new key or time signature, each starting a new line so it is written in full there.
        self.key, self.key_changes = key, sorted(key_changes or [])
        self.meter_changes = sorted(meter_changes or [])
        self.bar_lines = bar_lines
        self.beats, self.bars, self.bpm, self.per_bar, self.title = list(beats), set(bars), bpm, per_bar, title
        self.sheets, self.heights = [], []
        self.compound = compound
        for number, part in enumerate(parts):
            sheet = StaffWidget()
            sheet.clef = {"treble": "treble", "bass": "bass", "drums": "treble"}.get(part["kind"])
            sheet.fixed_step = STEP
            sheet.percussion = part["kind"] == "drums"
            sheet.compound = compound
            sheet.use_ottava = use_ottava
            sheet.tab_mode = part.get("tab")
            if part.get("tuning"):
                sheet.tab_tuning = tuple(part["tuning"])  # the guitar's tuning, a 7-string or a bass (2.10.74)
            sheet.tab_strings = dict(part.get("tab_strings") or {})  # strings the player chose on the tab
            sheet.time_signature, sheet.time_lower = (per_bar * 3, 8) if compound else (per_bar, 4)
            sheet.key = 0 if part["kind"] == "drums" else key
            sheet.written_octave = part.get("octave", written_octave)
            sheet.concert_shift = tuple(part.get("shift") or (0, 0))  # a transposing instrument's part, in its own key
            sheet.quantize, sheet.subdivision, sheet.even, sheet.swing = True, subdivision, even, swing
            sheet.quantize_spans = list(part.get("spans") or [])
            sheet.key_changes = [] if part["kind"] == "drums" else list(self.key_changes)
            sheet.show_bar_lines = bar_lines
            sheet.fermatas = [] if part["kind"] == "drums" else list(fermatas or [])
            sheet.resize(PAGE_WIDTH, PART_HEIGHT[part["kind"]])
            sheet.set_grid(self.beats, self.bars, bpm)
            sheet.playhead = -1.0
            sheet.show_chords = number == 0 and bool(chords)
            sheet.fixed_chords = chords if number == 0 else []
            if part["kind"] == "drums":
                part["written"] = self._write_drums(part["hits"], sheet)
                sheet.set_notes([(t, t + 0.05, 64, 1.0, 1.0, 0.0) for t, _names in part["written"]])
            else:
                sheet.set_notes(part["notes"])
            height = PART_HEIGHT[part["kind"]]
            if part.get("tab"):
                strings = len(sheet.tab_tuning)
                height = ((42 + max(0, sheet._tab_gap() - 10)) if part["tab"] == "both" else 18) * STEP + 2 * max(0, strings - 6) * STEP
                sheet.resize(PAGE_WIDTH, height)
            elif part["kind"] in ("treble", "bass"):  # notes far from a single staff need room, or they run into the next line
                height = max(height, 2 * (sheet.steps_from_middle() + 6) * STEP)
                sheet.resize(PAGE_WIDTH, height)
            self.heights.append(height)
            sheet._layout()
            self.sheets.append(sheet)
        # Every part makes room for every other, so the beats line up down the page.
        for sheet in self.sheets:
            sheet.spacing_peers = [other for other in self.sheets if other is not sheet]
        self.systems = self._systems(start, end)
        self.system_height = sum(self.heights) + SYSTEM_GAP
        self.per_page = max(1, int((PAGE_HEIGHT - TITLE_HEIGHT) / self.system_height))
        self.page_count = max(1, (len(self.systems) + self.per_page - 1) // self.per_page)

    def _write_drums(self, hits, sheet):
        """[(snapped time, set of drums)], with the foot hi-hat worked out as in the MusicXML."""
        origin = min(self.bars) if self.bars else 0
        def position(seconds):
            grid = sheet._grid_step(seconds)
            if grid is None:
                return 0.0
            return bisect.bisect_left(self.beats, grid[0]) + (seconds - grid[0]) / grid[1] - origin
        chosen = foot_hihat([(t, name) for t, name, _strength in hits], position, self.per_bar * 3 if self.compound else self.per_bar)
        grouped = {}
        for t, name in chosen:
            grouped.setdefault(round(sheet._snap(t), 3), set()).add(name)
        return sorted(grouped.items())

    def _systems(self, start, end):
        firsts, lasts = [], []
        for part, sheet in zip(self.parts, self.sheets):
            if sheet.notes:
                firsts.append(sheet.notes[0][0])
                lasts.append(max(note[1] for note in sheet.notes))
        begin = max(min(firsts, default=0.0), start or 0.0)
        finish = min(max(lasts, default=0.0), end if end is not None else 1e12)
        times = [self.beats[i] for i in sorted(self.bars) if 0 <= i < len(self.beats)]
        if len(times) < 2 or finish <= begin:
            return [(begin, max(finish, begin + 1.0))]
        first = max(0, next((i for i, t in enumerate(times) if t > begin), len(times)) - 1)
        last = next((i for i, t in enumerate(times) if t >= finish), len(times) - 1)
        # As in printed music: up to four bars a line, fewer when busy bars need more room than the page has.
        # A key or time signature change starts a new line.
        breaks = {i for i, t in enumerate(times) for when, _value in self.key_changes + self.meter_changes if abs(t - when) < 0.05}
        marks, index = [times[first]], first
        while index < last:
            count = 1
            while (count < BARS_PER_LINE and index + count < last and index + count not in breaks
                   and self._fits(times[index], times[index + count + 1])):
                count += 1
            index += count
            marks.append(times[index])
        return list(zip(marks, marks[1:])) or [(times[first], times[last])]

    def _fits(self, a, b):
        """Whether the music from a to b fits on one line with at least the least room a beat should have."""
        sheet = self.sheets[0]
        length = sheet._c(b) - sheet._c(a)
        beats = sum(1 for t in self.beats if a - 1e-3 <= t < b - 1e-3)
        if length <= 0 or not beats:
            return True
        scale = MIN_BEAT * beats / length
        width = length * scale + sheet._offset(b, scale) - sheet._offset(a, scale)
        return width <= PAGE_WIDTH - sheet.MARGIN - 40

    # ----- drawing ------------------------------------------------------------
    def draw_page(self, painter, number):
        painter.fillRect(QRectF(0, 0, PAGE_WIDTH, PAGE_HEIGHT), Qt.GlobalColor.white)
        painter.setPen(INK)
        if number == 0:
            font = QFont()
            font.setPixelSize(36)
            painter.setFont(font)
            painter.drawText(QRectF(0, 0, PAGE_WIDTH, TITLE_HEIGHT), Qt.AlignmentFlag.AlignCenter, self.title)
        else:
            font = QFont()
            font.setPixelSize(20)
            painter.setFont(font)
            painter.drawText(QRectF(0, 0, PAGE_WIDTH, 30), Qt.AlignmentFlag.AlignRight, str(number + 1))
        first = number * self.per_page
        for row, (a, b) in enumerate(self.systems[first:first + self.per_page]):
            painter.save()
            painter.translate(0, TITLE_HEIGHT + row * self.system_height)
            self._draw_system(painter, a, b, first + row == 0)
            painter.restore()

    def _draw_system(self, painter, a, b, opening):
        y = 0
        tops = []
        name_font = QFont()
        name_font.setPixelSize(15)
        for number, (part, sheet) in enumerate(zip(self.parts, self.sheets)):
            painter.save()
            painter.translate(0, y)
            sheet.loop = (a, b)
            sheet.fit_exactly = True
            sheet.show_time = opening
            if part["kind"] != "drums":
                sheet.key = self._in_force(self.key_changes, a, self.key)
            meter = self._in_force(self.meter_changes, a, None) if self.meter_changes else None
            if meter is not None or self.meter_changes:
                meter = meter or f"{self.per_bar}/4"
                upper = int(str(meter).split("/")[0])
                sheet.time_signature, sheet.time_lower = (upper * 3, 8) if self.compound else (upper, 4)
                sheet.show_time = opening or any(abs(a - when) < 0.05 for when, _m in self.meter_changes)
            sheet._layout()
            if part["kind"] == "drums":
                self._draw_drums(painter, part, sheet, a, b)
            else:
                # The staff ends at the line's last bar line, as in print.
                last_bar = sheet._x_of(b - 1e-4) if self.bar_lines and any(abs(self.beats[i] - b) < 1e-3 for i in self.bars if 0 <= i < len(self.beats)) else PAGE_WIDTH
                sheet._draw_staves(painter, min(PAGE_WIDTH, last_bar + 1.0))
                sheet.draw_notes(painter, printing=True, tempo=opening and number == 0)
            top = sheet._y(26 if part["kind"] == "bass" else 38, part["kind"] != "bass")
            bottom = sheet._y(18, False) if part["kind"] in ("bass", "grand") else sheet._y(30, True)
            tops.append((y + top, y + bottom))
            painter.setFont(name_font)
            painter.setPen(INK)
            painter.drawText(QPointF(2, top - 2.3 * STEP), part["name"])
            painter.restore()
            y += self.heights[number]
        # One line joins the staves of a system at the left, as in a printed score.
        painter.setPen(QPen(INK, 2.5))
        painter.drawLine(QPointF(1, tops[0][0]), QPointF(1, tops[-1][1]))

    @staticmethod
    def _in_force(changes, at, default):
        """The value of the last change at or before this time (changes sit a little after their bar line)."""
        value = default
        for when, changed in changes:
            if when <= at + 0.05:
                value = changed
        return value

    def _draw_drums(self, painter, part, sheet, a, b):
        space = 2 * STEP
        width = PAGE_WIDTH
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(INK, max(1.0, 0.13 * space)))
        for line in range(5):
            y = sheet._y(30 + 2 * line, True)
            painter.drawLine(QPointF(0, y), QPointF(width, y))
        painter.setFont(sheet._font)
        painter.setPen(INK)
        painter.drawText(QPointF(0.6 * space, sheet._y(34, True)), DRUM_CLEF)
        sheet.draw_time_signature(painter)
        top, bottom = sheet._y(38, True), sheet._y(30, True)
        painter.setPen(QPen(INK, max(1.0, 0.16 * space)))
        for index, beat in enumerate(self.beats):
            if self.bar_lines and index in self.bars and a + 1e-3 < beat < b + 1e-3:
                x = sheet._x_of(beat - 1e-4)
                painter.drawLine(QPointF(x, top), QPointF(x, bottom))
        head = sheet._head
        written = [(t, names) for t, names in part["written"] if a - 0.01 <= t < b - 0.01]
        for voice_up, members in ((True, HANDS), (False, set(DRUM_STAFF) - HANDS)):
            chords = [(t, sorted(n for n in names if n in members)) for t, names in written if names & members]
            beam_y = sheet._y(46, True) if voice_up else sheet._y(21, True)
            by_beat = OrderedDict()
            for t, names in chords:
                by_beat.setdefault(sheet._beat_number(t), []).append((t, names))
            for beat_number, group in by_beat.items():
                stems = []
                for t, names in group:
                    x = sheet._x_of(t)
                    left = x - head / 2
                    positions = []
                    for name in names:
                        letter, octave, shape = DRUM_STAFF[name]
                        position = LETTERS.index(letter) + 7 * octave
                        positions.append(position)
                        painter.setFont(sheet._font)
                        painter.setPen(INK)
                        painter.drawText(QPointF(left, sheet._y(position, True)), HEAD_X if shape == "x" else HEAD_BLACK)
                        if name == "open_hat":
                            painter.setPen(QPen(INK, 1.3))
                            painter.setBrush(Qt.BrushStyle.NoBrush)
                            painter.drawEllipse(QPointF(x, sheet._y(position, True) - 1.7 * space), 0.3 * space, 0.3 * space)
                    stem_x = left + head - 0.5 if voice_up else left + 0.5
                    edge = sheet._y(min(positions) if voice_up else max(positions), True)
                    stems.append((stem_x, edge, t))
                self._draw_stems(painter, sheet, stems, beam_y, voice_up, space)

    def _draw_stems(self, painter, sheet, stems, beam_y, voice_up, space):
        painter.setPen(QPen(INK, max(1.0, 0.12 * space)))
        for stem_x, edge, _t in stems:
            painter.drawLine(QPointF(stem_x, edge), QPointF(stem_x, beam_y))
        thickness = 0.5 * space
        inward = 1 if voice_up else -1

        def beam(x1, x2, level):
            y = beam_y + inward * level * (thickness + 0.25 * space)
            painter.fillRect(QRectF(x1, min(y, y + inward * thickness), x2 - x1, thickness), INK)
        if len(stems) > 1:
            beam(stems[0][0], stems[-1][0], 0)
            for (x1, _e1, t1), (x2, _e2, t2) in zip(stems, stems[1:]):
                grid = sheet._grid_step(t1)
                if grid and (t2 - t1) / grid[1] < 0.3:
                    beam(x1, x2, 1)
            return
        stem_x, _edge, t = stems[0]
        grid = sheet._grid_step(t)
        if grid and abs((t - grid[0]) / grid[1]) > 0.05:  # a lone hit off the beat is an eighth
            painter.setFont(sheet._font)
            painter.setPen(INK)
            painter.drawText(QPointF(stem_x, beam_y), (FLAGS_UP if voice_up else FLAGS_DOWN)[0])

    def save_pdf(self, path, on_page=None):
        writer = QPdfWriter(path)
        writer.setResolution(PAGE_DPI)
        writer.setPageLayout(QPageLayout(QPageSize(QPageSize.PageSizeId.Letter), QPageLayout.Orientation.Portrait,
                                         QMarginsF(12, 12, 12, 12), QPageLayout.Unit.Millimeter))
        writer.setTitle(self.title)
        painter = QPainter(writer)
        for number in range(self.page_count):
            if number:
                writer.newPage()
            self.draw_page(painter, number)
            if on_page:
                on_page(number)
        painter.end()


class _Pages(QWidget):
    """The pages one under another; only those in view are drawn, and a few are kept."""
    GAP = 16

    def __init__(self, book):
        super().__init__()
        self.book = book
        self.scale = 0.75
        self.cache = OrderedDict()
        self._resize()

    def _resize(self):
        self.page_size = QSize(int(PAGE_WIDTH * self.scale), int(PAGE_HEIGHT * self.scale))
        self.setFixedSize(self.page_size.width() + 2 * self.GAP, (self.page_size.height() + self.GAP) * self.book.page_count + self.GAP)

    def zoom(self, factor):
        self.scale = max(0.35, min(2.0, self.scale * factor))
        self.cache.clear()
        self._resize()
        self.update()

    def _image(self, number):
        image = self.cache.get(number)
        if image is None:
            image = QImage(self.page_size, QImage.Format.Format_RGB32)
            painter = QPainter(image)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.scale(self.scale, self.scale)
            self.book.draw_page(painter, number)
            painter.end()
            self.cache[number] = image
            while len(self.cache) > 6:
                self.cache.popitem(last=False)
        return image

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor("#45475a"))
        height = self.page_size.height() + self.GAP
        first = max(0, event.rect().top() // height)
        last = min(self.book.page_count - 1, event.rect().bottom() // height)
        for number in range(first, last + 1):
            painter.drawImage(self.GAP, self.GAP + number * height, self._image(number))


class ScoreWindow(QWidget):
    """Shows the book and saves it as a PDF to print."""

    def __init__(self, book, parent=None, set_busy=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.book = book
        self.set_busy = set_busy or (lambda busy: None)
        self.setWindowTitle(f"Full score: {book.title}")
        self.resize(int(PAGE_WIDTH * 0.75) + 80, 900)
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        save = QPushButton("Save PDF to print…")
        save.clicked.connect(self._save)
        self.pages = _Pages(book)
        zoom_out, zoom_in = QToolButton(), QToolButton()
        zoom_out.setText("−")
        zoom_in.setText("+")
        zoom_out.clicked.connect(lambda: self.pages.zoom(1 / 1.2))
        zoom_in.clicked.connect(lambda: self.pages.zoom(1.2))
        for widget in (save, zoom_out, zoom_in):
            row.addWidget(widget)
        row.addStretch()
        layout.addLayout(row)
        area = QScrollArea()
        area.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        area.setWidget(self.pages)
        layout.addWidget(area, 1)

    def _save(self):
        path, _filter = QFileDialog.getSaveFileName(self, "Save the score", f"{self.book.title} score.pdf", "PDF (*.pdf)")
        if not path:
            return
        self.set_busy(True)
        try:
            self.book.save_pdf(path)
        finally:
            self.set_busy(False)

