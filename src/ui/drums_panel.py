"""Drum hits by instrument, following playback, with export."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QMenu, QMessageBox, QPushButton, QToolButton, QVBoxLayout, QWidget

from src.features.drums import INSTRUMENTS, LANE_ORDER, to_midi_notes, to_music_xml, to_text_grid
from src.features.midi import write_midi


class DrumLanes(QWidget):
    seekRequested = Signal(float)
    PIXELS_PER_SECOND = 110
    PLAYHEAD_FRACTION = 0.2
    LABEL = 62

    def __init__(self):
        super().__init__()
        self.hits = []
        self.beats = []
        self.per_bar = 4
        self.compound = False
        self.bars = set()
        self.playhead = 0.0
        self.setMinimumSize(240, 100)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#1e1e2e"))
        lane_height = self.height() / len(LANE_ORDER)
        play_x = self.LABEL + (self.width() - self.LABEL) * self.PLAYHEAD_FRACTION
        first = self.playhead - (play_x - self.LABEL) / self.PIXELS_PER_SECOND
        last = self.playhead + (self.width() - play_x) / self.PIXELS_PER_SECOND
        for index, beat in enumerate(self.beats):
            if first <= beat <= last:
                x = int(play_x + (beat - self.playhead) * self.PIXELS_PER_SECOND)
                bar = index in self.bars
                p.setPen(QPen(QColor("#7f849c" if bar else "#45475a"), 1))
                p.drawLine(x, 0, x, self.height())
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        for t, name, strength in self.hits:
            if first <= t <= last:
                lane = LANE_ORDER.index(name)
                y = (lane + 0.5) * lane_height
                radius = 3 + 4 * strength
                x = play_x + (t - self.playhead) * self.PIXELS_PER_SECOND
                p.setBrush(QColor("#f9e2af") if abs(t - self.playhead) < 0.06 else QColor("#89dceb"))
                p.drawEllipse(int(x - radius), int(y - radius), int(2 * radius), int(2 * radius))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.fillRect(0, 0, self.LABEL, self.height(), QColor("#181825"))
        for lane, name in enumerate(LANE_ORDER):
            p.setPen(QColor("#cdd6f4"))
            p.drawText(4, int((lane + 0.5) * lane_height + 4), INSTRUMENTS[name][1])
            p.setPen(QPen(QColor("#313244"), 1))
            p.drawLine(0, int((lane + 1) * lane_height), self.width(), int((lane + 1) * lane_height))
        p.setPen(QPen(QColor("#f38ba8"), 2))
        p.drawLine(int(play_x), 0, int(play_x), self.height())


class DrumsPanel(QWidget):
    filesDropped = Signal(list)
    hideRequested = Signal()
    busyChanged = Signal(bool)

    def __init__(self):
        super().__init__()
        self.title = "drums"
        self.selection = None
        self.bpm = None
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        row = QHBoxLayout()
        export = QToolButton()
        export.setText("Export ▾")
        export.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(export)
        for label, kind in (("PDF of the drum notation", "pdf"), ("MIDI file", "midi"), ("MusicXML notation", "xml"), ("Text drum tab", "text")):
            menu.addAction(f"Whole performance as {label}…", lambda k=kind: self._export(k, False))
            menu.addAction(f"Selected loop as {label}…", lambda k=kind: self._export(k, True))
        export.setMenu(menu)
        self.status = QLabel("")
        row.addWidget(export)
        row.addStretch()
        row.addWidget(self.status)
        hide = QPushButton("▾ Hide")
        hide.clicked.connect(self.hideRequested)
        row.addWidget(hide)
        layout.addLayout(row)
        self.lanes = DrumLanes()
        layout.addWidget(self.lanes, 1)

    def set_hits(self, hits):
        self.lanes.hits = hits
        self.status.setText(f"{len(hits)} hits (guesses)")
        self.lanes.update()

    def set_grid(self, beats, per_bar, bars, bpm, compound=False):
        self.lanes.beats, self.lanes.per_bar, self.lanes.bars = list(beats or []), per_bar, bars
        self.lanes.compound = compound
        self.bpm = bpm

    def set_playhead(self, seconds):
        self.lanes.playhead = seconds
        self.lanes.update()

    def _export(self, kind, selection_only):
        if selection_only and not self.selection:
            QMessageBox.information(self, "Drums", "Select a loop first.")
            return
        start, end = self.selection if selection_only else (0.0, None)
        hits = self.lanes.hits
        if kind == "pdf" and not self.lanes.beats:
            QMessageBox.information(self, "Drums", "Find the beat first: drum notation needs bars.")
            return
        suffix = {"midi": ".mid", "xml": ".musicxml", "text": ".txt", "pdf": ".pdf"}[kind]
        path, _ = QFileDialog.getSaveFileName(self, "Export drums", f"{self.title} drums{suffix}")
        if not path:
            return
        per_bar = self.lanes.per_bar
        if kind == "pdf":
            # Better a pause and a spinning cursor than stuttering.
            self.busyChanged.emit(True)
            try:
                from src.ui.full_score import ScoreBook
                chosen = [hit for hit in hits if hit[0] >= start and (end is None or hit[0] < end)]
                subdivision = 2 if (self.bpm or 120) > 180 else 4
                ScoreBook([{"name": "Drums", "kind": "drums", "hits": chosen}], self.lanes.beats, self.lanes.bars, self.bpm,
                          per_bar=per_bar, title=self.title, subdivision=subdivision, start=start, end=end, compound=self.lanes.compound).save_pdf(path)
            finally:
                self.busyChanged.emit(False)
        elif kind == "midi":
            notes = to_midi_notes(hits, start, end)
            write_midi(path, notes, self.bpm, channel=9, per_bar=per_bar)
        elif kind == "xml":
            with open(path, "w", encoding="utf-8") as handle:
                bars = sorted(self.lanes.bars)
                handle.write(to_music_xml(hits, self.lanes.beats, self.bpm, per_bar, start, end, self.title,
                                          first_bar=bars[0] if bars else 0, compound=self.lanes.compound))
        else:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(to_text_grid(hits, self.lanes.beats, per_bar, start, end))

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.filesDropped.emit(paths)
