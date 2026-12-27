"""Take Out the Lead Instruments: who solos and where (owner, 9 Dec 2026). Only the soloists on the record are listed:
the player adds and removes them (owner, 26 Dec 2026: it "is wanting a tenor sax solo but there isn't one")."""
import re

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QGridLayout, QLabel, QLineEdit,
                               QPushButton, QRadioButton, QStackedWidget, QVBoxLayout, QWidget)

from src.features.leads import recipes

HOT_CLUB, HORNS = "hotclub", "horns"
NO_HORN = "(none)"
HORN_WORDS = {"trumpet": "Trumpet", "cornet": "Cornet", "flugelhorn": "Flugelhorn", "alto": "Alto sax", "tenor": "Tenor sax",
              "soprano": "Soprano sax", "baritone": "Baritone sax", "bari": "Baritone sax", "clarinet": "Clarinet",
              "trombone": "Trombone"}


def horns_named(text):
    """The horns in a typed list of instruments, in its order ("tenor piano bass" -> ["Tenor sax"])."""
    found = []
    for word in re.findall(r"[a-z]+", (text or "").lower()):
        if HORN_WORDS.get(word) and HORN_WORDS[word] not in found:
            found.append(HORN_WORDS[word])
    return found


class SelectionLabel(QLabel):
    """What is selected on the waveform now, kept up to date while the window is open."""

    def __init__(self, selection):
        super().__init__()
        self.selection = selection
        self.setWordWrap(True)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.show_now)
        self.timer.start(300)
        self.show_now()

    def show_now(self):
        chosen = self.selection()
        self.setText(f"Selected on the waveform now: {recipes.show_sections([tuple(chosen)])}" if chosen else
                     "Nothing is selected yet: drag across a solo on the waveform (this window can stay open).")


class LeadsForm(QWidget):
    """Which kind of band and where each lead solos: in its own window (LeadsDialog) or in the Split window. ``selection()``
    gives the waveform's selection (start, end) or None, for the Add the selection buttons. ``saved``: the last answers
    for this track."""

    def __init__(self, selection, saved=None, parent=None, listed=""):
        super().__init__(parent)
        self.selection = selection
        saved = saved or {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        intro = QLabel("Makes a backing track by taking the soloists out. Say where each one solos: type the times "
                       "(like 0:18-1:40, 2:55-3:16), or drag across it on the waveform and press Add the selection.\n"
                       "It takes about 20 to 30 minutes for a three-minute tune, in the background.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.selected = SelectionLabel(selection)
        layout.addWidget(self.selected)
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
        self.horn_kinds, self.horn_times, self.horn_adds, self.horn_removes = [], [], [], []
        for i in range(2):
            kind = QComboBox()
            kind.addItems([NO_HORN] + list(recipes.HORNS))
            kind.setToolTip("Which horn solos on this recording")
            grid.addWidget(kind, 1 + i, 0)
            times = QLineEdit()
            times.setPlaceholderText("where it solos")
            times.setMinimumWidth(150)
            grid.addWidget(times, 1 + i, 1)
            add = QPushButton("Add the selection")
            add.clicked.connect(lambda _c=False, box=times: self._add_selection(box))
            grid.addWidget(add, 1 + i, 2)
            remove = QPushButton("Remove")
            remove.setToolTip("This horn isn't on the recording, or doesn't solo")
            remove.clicked.connect(lambda _c=False, row=i: self._remove_horn(row))
            grid.addWidget(remove, 1 + i, 3)
            kind.currentTextChanged.connect(lambda text, box=times, button=add: (box.setEnabled(text != NO_HORN), button.setEnabled(text != NO_HORN)))
            times.setEnabled(False)
            add.setEnabled(False)
            self.horn_adds.append(add)
            self.horn_removes.append(remove)
            self.horn_kinds.append(kind)
            self.horn_times.append(times)
        self.add_horn = QPushButton("Add another horn")
        self.add_horn.clicked.connect(lambda _c=False: self._show_horns(2))
        grid.addWidget(self.add_horn, 3, 0)
        note = QLabel("The horns come out well and get parts of their own. The piano part has some horn left in it, "
                      "so it's meant to be heard with the bass and drums, as the backing.")
        note.setWordWrap(True)
        grid.addWidget(note, 4, 0, 1, 4)
        self.pages.addWidget(horn_page)

        self.problem = QLabel("")
        self.problem.setStyleSheet("color: #c0392b")
        self.problem.setWordWrap(True)
        layout.addWidget(self.problem)
        self.hot.toggled.connect(lambda on: self.pages.setCurrentIndex(0 if on else 1))
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        # Only the horns that solo here: the ones given times before, else those named under What's playing.
        horns = [list(pair) for pair in saved.get("horns") or [] if pair[0] != NO_HORN and pair[1].strip()]
        horns = horns or [[name, ""] for name in horns_named(listed)[:2]]
        self.fill({**saved, "horns": horns})

    def _show_horns(self, count):
        """The first ``count`` horn rows showing (at least one); Add another horn while there's room for it."""
        self.horn_rows = max(1, count)
        for i in range(2):
            for widget in (self.horn_kinds[i], self.horn_times[i], self.horn_adds[i], self.horn_removes[i]):
                widget.setVisible(i < self.horn_rows)
        self.add_horn.setVisible(self.horn_rows < 2)

    def _remove_horn(self, row):
        """Take a horn off the list; the one after it moves up."""
        rows = [[k.currentText(), t.text()] for k, t in zip(self.horn_kinds, self.horn_times)]
        rows.pop(row)
        self._put_horns(rows)
        self.problem.setText("")

    def _put_horns(self, rows):
        for i, (kind, times) in enumerate(zip(self.horn_kinds, self.horn_times)):
            name, text = rows[i] if i < len(rows) else (NO_HORN, "")
            kind.setCurrentText(name if kind.findText(name) >= 0 else NO_HORN)
            times.setText(text)
        self._show_horns(sum(kind.currentText() != NO_HORN for kind in self.horn_kinds))

    def fill(self, saved):
        """Put answers in (the last ones for this track, or the Split window's helper's)."""
        saved = saved or {}
        (self.horns if saved.get("kind") == HORNS else self.hot).setChecked(True)
        self.pages.setCurrentIndex(1 if saved.get("kind") == HORNS else 0)
        for box, name in ((self.guitar, "guitar"), (self.violin, "violin"), (self.piano, "piano")):
            if name in saved:
                box.setText(saved[name])
        if "horns" in saved:
            self._put_horns([list(pair) for pair in saved["horns"] if pair[0] != NO_HORN])

    def _row(self, grid, row, label, text):
        grid.addWidget(QLabel(label), row, 0)
        box = QLineEdit(text)
        box.setPlaceholderText("e.g. 0:18-1:40, 2:55-3:16")
        box.setMinimumWidth(150)
        grid.setColumnStretch(1, 1)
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

    def choice(self):
        """The answers for the recipe, or None with the problem shown."""
        try:
            if self.hot.isChecked():
                return {"kind": HOT_CLUB, "guitar": self._sections(self.guitar, "Lead guitar"),
                        "violin": self._sections(self.violin, "Violin")}
            horns = []
            for kind, times in zip(self.horn_kinds, self.horn_times):
                if kind.currentText() != NO_HORN:
                    if not times.text().strip():
                        raise ValueError(f"Say where the {kind.currentText().lower()} solos, or press Remove if there isn't one.")
                    horns.append((kind.currentText(), self._sections(times, kind.currentText())))
            if not horns:
                raise ValueError("Choose which horn solos on this recording, and say where.")
            return {"kind": HORNS, "piano": self._sections(self.piano, "Piano"), "horns": horns}
        except ValueError as error:
            self.problem.setText(str(error))
            return None

    def saved(self):
        """The answers as typed, to offer again next time."""
        return {"kind": HOT_CLUB if self.hot.isChecked() else HORNS, "guitar": self.guitar.text(), "violin": self.violin.text(),
                "piano": self.piano.text(), "horns": [[k.currentText(), t.text()] for k, t in zip(self.horn_kinds, self.horn_times)]}


class LeadsDialog(QDialog):
    """Splits > Take Out the Lead Instruments on its own: the form with Start and Cancel."""

    def __init__(self, parent, selection, saved=None):
        super().__init__(parent)
        self.setWindowTitle("Take out the lead instruments")
        layout = QVBoxLayout(self)
        self.form = LeadsForm(selection, saved, self)
        layout.addWidget(self.form)
        for name in ("hot", "horns", "pages", "guitar", "violin", "piano", "horn_kinds", "horn_times", "problem", "_add_selection"):
            setattr(self, name, getattr(self.form, name))
        buttons = QDialogButtonBox()
        buttons.addButton("Start", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._start)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.choice = None
        self.resize(640, self.sizeHint().height())

    def _start(self):
        self.choice = self.form.choice()
        if self.choice is not None:
            self.accept()

    def saved(self):
        return self.form.saved()
