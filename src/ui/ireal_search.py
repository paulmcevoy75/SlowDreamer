"""Choosing a tune from the iReal Pro library by hand (owner, 25 Nov 2026: "There should be also an option to manually
match the tune to a list of titles in irealpro, by searching for the title"). A search box over every chart: the
words typed may come in any order and match the title or the composer; with nothing typed, the tunes named most like
the track come first."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                               QVBoxLayout)

from src.features import ireal_library
from src.ui.widgets import fit_to_screen

ANOTHER_FILE = "file"  # what ``choose`` returns when the player wants to open a file instead
SHOWN = 400  # charts listed at once: the search narrows the rest


def label(chart):
    return f"{chart['title']}  ({chart['composer']})" if chart.get("composer") else chart["title"]


def search(charts, text, order=None):
    """The charts whose title or composer has every word typed, in any order; those whose title starts with what was
    typed first, then in ``order`` (likeliest first)."""
    words = ireal_library._plain(text).split()
    pool = order if order is not None else charts
    if not words:
        return list(pool)
    typed = " ".join(words)
    found = []
    for chart in pool:
        title = ireal_library._plain(chart["title"])
        both = title + " " + ireal_library._plain(chart.get("composer", ""))
        if all(word in both for word in words):
            found.append((not ireal_library.clean_title(chart["title"]).startswith(typed), not title.startswith(typed), chart))
    found.sort(key=lambda item: (item[0], item[1]))  # stable: the likeliest order stays within each group
    return [chart for _a, _b, chart in found]


class ChartSearch(QDialog):
    def __init__(self, parent, charts, name="", text=""):
        super().__init__(parent)
        self.setWindowTitle("Choose an iReal Pro chart")
        self.charts = charts
        self.order = []
        seen = set()
        for chart in ireal_library.ranked(charts, name) if name else charts:
            key = label(chart)
            if key not in seen:
                seen.add(key)
                self.order.append(chart)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"{ireal_library.tune_count(charts)} tunes in your iReal Pro library. Which tune is "
                                f"{'“' + name + '”' if name else 'this track'}? Type any words of its title or composer."))
        self.box = QLineEdit()
        self.box.setPlaceholderText("Search titles and composers…")
        self.box.setClearButtonEnabled(True)
        self.box.setText(text)
        layout.addWidget(self.box)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda _item: self.accept())
        layout.addWidget(self.list, 1)
        self.count = QLabel()
        layout.addWidget(self.count)
        buttons = QDialogButtonBox()
        self.use = buttons.addButton("Use this chart", QDialogButtonBox.ButtonRole.AcceptRole)
        other = QPushButton("Another file…")
        buttons.addButton(other, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        other.clicked.connect(self._another_file)
        layout.addWidget(buttons)
        self.wants_file = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)  # waits for a pause in typing: eleven thousand charts
        self._timer.timeout.connect(self._fill)
        self.box.textChanged.connect(lambda _t: self._timer.start())
        self.box.returnPressed.connect(self.accept)
        self._fill()
        fit_to_screen(self, 620, 560)
        self.box.setFocus()

    def _fill(self):
        found = search(self.charts, self.box.text(), self.order)
        self.list.clear()
        for chart in found[:SHOWN]:
            item = QListWidgetItem(label(chart))
            item.setData(Qt.ItemDataRole.UserRole, chart)
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)
        more = f" (the first {SHOWN}: type more to narrow it)" if len(found) > SHOWN else ""
        self.count.setText(f"{len(found)} found{more}" if self.box.text().strip() else f"All {len(found)} charts, the likeliest first{more}")
        self.use.setEnabled(bool(self.list.count()))

    def _another_file(self):
        self.wants_file = True
        self.reject()

    def chosen(self):
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None


def choose(parent, charts, name="", text=""):
    """The chart chosen, ANOTHER_FILE, or None."""
    dialog = ChartSearch(parent, charts, name, text)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        return dialog.chosen()
    return ANOTHER_FILE if dialog.wants_file else None
