"""Splits > Take Out the Lead Instruments: where each soloist plays (owner, 9 Dec 2026)."""
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QGridLayout, QLabel, QLineEdit,
                               QPushButton, QRadioButton, QStackedWidget, QVBoxLayout, QWidget)

from src.features.leads import recipes

HOT_CLUB, HORNS = "hotclub", "horns"
NO_HORN = "(none)"


class LeadsDialog(QDialog):
    """Asks which kind of band and where each lead solos. ``selection()`` gives the waveform's selection (start, end)
    or None, for the Add the selection buttons. ``saved``: the last answers for this track."""

    def __init__(self, parent, selection, saved=None):
        super().__init__(parent)
        self.setWindowTitle("Take out the lead instruments")
        self.selection = selection
        saved = saved or {}
        layout = QVBoxLayout(self)
        intro = QLabel("Makes a backing track by taking the soloists out. Say where each one solos: type the times "
                       "(like 0:18-1:40, 2:55-3:16), or select it on the waveform and press Add the selection.\n"
                       "It takes about 20 to 30 minutes for a three-minute tune, in the background.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.hot = QRadioButton("A guitar and violin band (Hot Club, Django Reinhardt)")
        self.horns = QRadioButton("Horns with piano, bass and drums (Miles Davis, Tenor Madness)")
        layout.addWidget(self.hot)
        layout.addWidget(self.horns)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages)

        hot_page = QWidget()
        grid = QGridLayout(hot_page)
        self.guitar = self._row(grid, 0, "Lead guitar solos:", saved.get("guitar", ""))
        self.violin = self._row(grid, 1, "Violin solos:", saved.get("violin", ""))
        note = QLabel("The lead guitar comes out well. Some violin is left in the violin solos, mostly high notes. "
                      "Where the guitar and violin play the tune together they stay in. Tested on 1930s records.")
        note.setWordWrap(True)
        grid.addWidget(note, 2, 0, 1, 3)
        self.pages.addWidget(hot_page)

        horn_page = QWidget()
        grid = QGridLayout(horn_page)
        self.piano = self._row(grid, 0, "Piano solos:", saved.get("piano", ""))
        self.horn_kinds, self.horn_times = [], []
        kinds = saved.get("horns") or [["Trumpet", ""], ["Tenor sax", ""]]
        for i in range(2):
            kind = QComboBox()
            kind.addItems(list(recipes.HORNS) + ([NO_HORN] if i else []))
            kind.setCurrentText(kinds[i][0] if i < len(kinds) else NO_HORN)
            grid.addWidget(kind, 1 + i, 0)
            times = QLineEdit(kinds[i][1] if i < len(kinds) else "")
            times.setPlaceholderText("where it solos")
            grid.addWidget(times, 1 + i, 1)
            add = QPushButton("Add the selection")
            add.clicked.connect(lambda _c=False, box=times: self._add_selection(box))
            grid.addWidget(add, 1 + i, 2)
            kind.currentTextChanged.connect(lambda text, box=times: box.setEnabled(text != NO_HORN))
            times.setEnabled(kind.currentText() != NO_HORN)
            self.horn_kinds.append(kind)
            self.horn_times.append(times)
        note = QLabel("The horns come out well and get parts of their own. The piano part has some horn left in it, "
                      "so it's meant to be heard with the bass and drums, as the backing.")
        note.setWordWrap(True)
        grid.addWidget(note, 3, 0, 1, 3)
        self.pages.addWidget(horn_page)

        self.problem = QLabel("")
        self.problem.setStyleSheet("color: #c0392b")
        self.problem.setWordWrap(True)
        layout.addWidget(self.problem)
        buttons = QDialogButtonBox()
        buttons.addButton("Start", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._start)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.hot.toggled.connect(lambda on: self.pages.setCurrentIndex(0 if on else 1))
        (self.horns if saved.get("kind") == HORNS else self.hot).setChecked(True)
        self.pages.setCurrentIndex(1 if saved.get("kind") == HORNS else 0)
        self.choice = None
        self.resize(640, self.sizeHint().height())

    def _row(self, grid, row, label, text):
        grid.addWidget(QLabel(label), row, 0)
        box = QLineEdit(text)
        box.setPlaceholderText("e.g. 0:18-1:40, 2:55-3:16")
        grid.addWidget(box, row, 1)
        add = QPushButton("Add the selection")
        add.clicked.connect(lambda _c=False: self._add_selection(box))
        grid.addWidget(add, row, 2)
        return box

    def _add_selection(self, box):
        chosen = self.selection()
        if not chosen:
            self.problem.setText("Select a solo on the waveform first (drag across it), then press Add the selection.")
            return
        try:
            sections = recipes.parse_sections(box.text())
        except ValueError:
            sections = []
        box.setText(recipes.show_sections(sorted(sections + [tuple(chosen)])))
        self.problem.setText("")

    def _sections(self, box, what):
        try:
            sections = recipes.parse_sections(box.text())
        except ValueError as error:
            raise ValueError(f"{what}: {error}")
        if not sections:
            raise ValueError(f"Say where the {what.lower()} plays its solo (at least 20 seconds in all works best).")
        return sections

    def _start(self):
        try:
            if self.hot.isChecked():
                self.choice = {"kind": HOT_CLUB, "guitar": self._sections(self.guitar, "Lead guitar"),
                               "violin": self._sections(self.violin, "Violin")}
            else:
                horns = []
                for kind, times in zip(self.horn_kinds, self.horn_times):
                    if kind.currentText() != NO_HORN:
                        horns.append((kind.currentText(), self._sections(times, kind.currentText())))
                self.choice = {"kind": HORNS, "piano": self._sections(self.piano, "Piano"), "horns": horns}
        except ValueError as error:
            self.problem.setText(str(error))
            return
        self.accept()

    def saved(self):
        """The answers as typed, to offer again next time."""
        return {"kind": HOT_CLUB if self.hot.isChecked() else HORNS, "guitar": self.guitar.text(), "violin": self.violin.text(),
                "piano": self.piano.text(), "horns": [[k.currentText(), t.text()] for k, t in zip(self.horn_kinds, self.horn_times)]}
