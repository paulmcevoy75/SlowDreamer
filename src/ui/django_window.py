"""The Django window (owner, 23 Dec 2026: "a separate 'django' menu that would have all the splits particular to
Django"): the Hot Club splits, each asking only where Django and the violin (or clarinet) solo.

All four come from one run of the Hot Club recipe with Django's clean-up (``recipes.hot_club(..., clean=True)``), so
after the first, the others play at once. What is wanted decides which mixer parts are heard (``WANTS``) and, for a
solo, the selection is put on it so Play and Export give just the solo.
"""
from PySide6.QtWidgets import (QButtonGroup, QDialog, QDialogButtonBox, QGridLayout, QLabel, QLineEdit, QPushButton,
                               QRadioButton, QVBoxLayout)

from src.features.leads import recipes
from src.ui.leads_dialog import SelectionLabel

# what is wanted -> (title, the parts heard, which solos become the selection)
WANTS = {
    "django": ("Django's solo alone", ["lead_guitar"], "guitar"),
    "violin": ("The violin or clarinet solo alone", ["lead_violin"], "violin"),
    "backing": ("Backing track without Django and the violin or clarinet", ["lead_rhythm", "lead_bass", "lead_drums"], None),
    "rhythm": ("The rhythm guitars alone", ["lead_rhythm"], None),
}
ALL_PARTS = ("lead_rhythm", "lead_guitar", "lead_violin", "lead_bass", "lead_drums")


def after_for(want, choice):
    """What the window does once the parts play: every part but the wanted ones muted, and for a solo its first
    stretch (with the pickup) as the selection."""
    _title, heard, solos = WANTS[want]
    after = {"mute": [part for part in ALL_PARTS if part not in heard], "hear": list(heard)}
    if solos:
        start, end = choice[solos][0]
        after["loop"] = [max(0.0, start - (recipes.PICKUP if solos == "guitar" else 0.0)), end]
    return after


class DjangoWindow(QDialog):
    """``selection()`` gives the waveform's selection or None; ``saved`` the last Hot Club answers for this track
    (the same as the backing track's). After Start: ``want`` and ``choice``."""

    def __init__(self, parent, selection, saved=None, want="django"):
        super().__init__(parent)
        self.setWindowTitle("Django")
        self.selection = selection
        self.want = None
        self.choice = None
        saved = saved or {}
        layout = QVBoxLayout(self)
        intro = QLabel("Splits made for Django Reinhardt's records: his guitar, the violin (or a clarinet), the rhythm "
                       "guitars, bass and drums. Say where Django and the violin or clarinet take their solos: type the "
                       "times (like 0:38-1:15, 2:10-2:40), or select a solo on the waveform and press Add the selection.\n"
                       "The first one takes about 20 to 30 minutes for a three-minute tune; after that the others are "
                       "ready at once.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.selected = SelectionLabel(selection)
        layout.addWidget(self.selected)
        self.group = QButtonGroup(self)
        self.wants = {}
        for key, (title, _heard, _solos) in WANTS.items():
            radio = QRadioButton(title)
            radio.setChecked(key == want)
            self.group.addButton(radio)
            layout.addWidget(radio)
            self.wants[key] = radio
        grid = QGridLayout()
        self.guitar = self._row(grid, 0, "Django's solos:", saved.get("guitar", ""))
        self.violin = self._row(grid, 1, "Violin or clarinet solos:", saved.get("violin", ""))
        layout.addLayout(grid)
        note = QLabel("Django's solo gets an extra clean-up that turns the rhythm guitar and bass right down "
                      "(made for Django; the usual backing track doesn't use it).")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.problem = QLabel()
        self.problem.setStyleSheet("color: #c0392b;")
        layout.addWidget(self.problem)
        buttons = QDialogButtonBox()
        buttons.addButton("Start", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self._start)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(620, self.sizeHint().height())

    def _row(self, grid, row, label, text):
        grid.addWidget(QLabel(label), row, 0)
        box = QLineEdit(text)
        box.setPlaceholderText("e.g. 0:38-1:15")
        grid.addWidget(box, row, 1)
        add = QPushButton("Add the selection")
        add.setAutoDefault(False)
        add.clicked.connect(lambda: self._add_selection(box))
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
            raise ValueError(f"Say where {what} plays a solo (at least 20 seconds in all works best).")
        return sections

    def _start(self):
        try:
            self.choice = {"kind": "hotclub", "guitar": self._sections(self.guitar, "Django"),
                           "violin": self._sections(self.violin, "the violin or clarinet"), "clean": True}
        except ValueError as error:
            self.problem.setText(str(error))
            return
        self.want = next(key for key, radio in self.wants.items() if radio.isChecked())
        self.accept()

    def saved(self):
        """The answers as typed, kept with the backing track's (same keys)."""
        return {"kind": "hotclub", "guitar": self.guitar.text(), "violin": self.violin.text()}
