"""Learning mode (Help menu; owner, 16 Nov: "when you hover over anything it tells you the function of that thing ...
in all the menus, dropdown and otherwise"). While it's on, holding the mouse over a button, box, menu item, drop-down
choice or right-click menu item shows what it does, almost at once. The words are the visual guide's
(learning_texts.py); a control the guide doesn't cover keeps its own tooltip.

No event filter on the application (see CLAUDE.md: one crashed PySide on a Mac over the YouTube view, and it runs
Python for every event). Instead, while the mode is on, a timer puts the explanations into the controls' own tooltips,
in each open window, menu and drop-down (a right-click menu as it opens), and switching off puts the old tips back.
The YouTube window is left alone: walking its children would make PySide wrap WebEngine's internal objects."""
import html
import re

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractSpinBox, QApplication, QComboBox, QFormLayout, QLabel, QLineEdit, QListWidget, QMenu,
    QSlider, QWidget,
)

from src.ui.learning_texts import TEXTS, TIP_LABELS

DELAY_MS = 150      # how soon a tip shows while Learning mode is on (Qt's usual wait is 700)
REFRESH_MS = 400    # how often newly opened windows and menus get their explanations
SKIP_WINDOWS = {"YouTubeWindow"}

# Drawn widgets have no text to go by.
CLASS_NAMES = {
    "WaveformWidget": "Waveform", "VideoPanel": "Video", "StaffWidget": "The score", "FallingNotesWidget": "The score",
    "PartStaves": "Instrument staves", "GripHandle": "Divider",
}
EXTRA = {"Divider": "Drag up or down to give more room to one side."}
CONTROLS = (QAbstractButton, QComboBox, QSlider, QAbstractSpinBox, QLineEdit, QListWidget, QLabel)

_ORIGINAL = "learn_original_tip"   # a control's own tooltip, kept while the mode is on


def _norm(text):
    text = (text or "").split("\t")[0]
    text = re.sub(r"&(?!&)", "", text)
    for mark in ("…", "...", "▾", "▸", "◂", "▶", "◀"):
        text = text.replace(mark, "")
    return " ".join(text.split()).lower()


_BY_NORM = {}
for _key, _text in list(TEXTS.items()) + list(EXTRA.items()):
    _BY_NORM.setdefault(_norm(_key), (_key, _text))


def lookup(name):
    """(heading, explanation) for what a control is called, or None. "Cents +0¢" finds "Cents"."""
    n = _norm(name)
    if not n:
        return None
    if n in _BY_NORM:
        return _BY_NORM[n]
    for key, found in _BY_NORM.items():
        if len(key) >= 4 and n.startswith(key + " "):
            return found
    return None


def own_tip(obj):
    """The tooltip a widget or menu item had before Learning mode."""
    kept = obj.property(_ORIGINAL)
    return obj.toolTip() if kept is None else kept


def _names(widget):
    """What a control may be called, most telling first."""
    names = []
    given = widget.property("learn_name")
    if given:
        names.append(given)
    if isinstance(widget, (QAbstractButton, QLabel)):
        names.append(widget.text())
    if isinstance(widget, QComboBox):
        names.append(widget.currentText())
    tip = own_tip(widget)
    for start, name in TIP_LABELS.items():
        if tip.startswith(start):
            names.append(name)
    parent = widget.parentWidget()
    if parent is not None and isinstance(parent.layout(), QFormLayout):
        label = parent.layout().labelForField(widget)
        if isinstance(label, QLabel):
            names.append(label.text())
    names.append(CLASS_NAMES.get(type(widget).__name__, ""))
    return [n for n in names if n]


def explain_widget(widget):
    """(heading, text) for a control: the guide's words, else its own tooltip; None if neither."""
    for name in _names(widget):
        found = lookup(name)
        if found:
            return found
    tip = own_tip(widget)
    return ("", tip) if tip else None


def explain_action(action, menu=None):
    if action is None or action.isSeparator():
        return None
    found = lookup(action.text())
    if found:
        return found
    tip = own_tip(action)
    if tip and _norm(tip) != _norm(action.text()):
        return "", tip
    if action.menu() is not None:
        return "", "Opens more choices."
    # An item without words of its own (a trial month, "No recent files"): what its menu is for.
    if isinstance(menu, QMenu) and menu.menuAction() is not action:
        found = lookup(menu.title())
        if found:
            return found
    return None


def formatted(found):
    heading, text = found
    body = html.escape(text)
    return f"<p><b>{html.escape(heading)}</b><br>{body}</p>" if heading else f"<p>{body}</p>"


def _set_tip(obj, text):
    current = obj.toolTip()
    if obj.property(_ORIGINAL) is None or current != obj.property("learn_tip"):
        obj.setProperty(_ORIGINAL, current)   # first time, or the app has changed the tip since: that's its own now
    if current != text:
        obj.setToolTip(text)
    obj.setProperty("learn_tip", text)


def _restore_tip(obj):
    kept = obj.property(_ORIGINAL)
    if kept is not None:
        if obj.toolTip() == obj.property("learn_tip"):
            obj.setToolTip(kept)
        obj.setProperty(_ORIGINAL, None)
        obj.setProperty("learn_tip", None)


class Learning(QObject):
    """One for the whole app: the switch, and the timer that keeps the explanations in place."""
    changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.on = False
        self._usual_delay = QApplication.styleHints().toolTipWakeUpDelay()
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self.refresh)

    def set_on(self, on):
        on = bool(on)
        if on == self.on:
            return
        self.on = on
        hints = QApplication.styleHints()
        if on:
            self._usual_delay = hints.toolTipWakeUpDelay()
            hints.setToolTipWakeUpDelay(DELAY_MS)
            self.refresh()
            self._timer.start()
        else:
            self._timer.stop()
            hints.setToolTipWakeUpDelay(self._usual_delay)
            self._restore()
        self.changed.emit(on)

    # ----- putting the explanations in -----
    def refresh(self):
        for top in QApplication.topLevelWidgets():
            if top.isVisible() and type(top).__name__ not in SKIP_WINDOWS:
                self.apply(top)

    def apply(self, top):
        for widget in [top] + top.findChildren(QWidget):
            if isinstance(widget, QMenu):
                self._apply_menu(widget)
            elif isinstance(widget, CONTROLS) or type(widget).__name__ in CLASS_NAMES:
                if isinstance(widget, QLineEdit) and isinstance(widget.parentWidget(), (QComboBox, QAbstractSpinBox)):
                    continue  # the box itself carries it
                found = explain_widget(widget)
                if found:
                    _set_tip(widget, formatted(found))
                if isinstance(widget, QComboBox):
                    self._apply_choices(widget, found)

    def _apply_menu(self, menu):
        if menu.property("learn_tips_visible") is None:
            menu.setProperty("learn_tips_visible", menu.toolTipsVisible())
        menu.setToolTipsVisible(True)
        for action in menu.actions():
            found = explain_action(action, menu)
            if found:
                _set_tip(action, formatted(found))

    def _apply_choices(self, combo, combo_found):
        """Each choice in a drop-down list: its own words, else what the drop-down is for."""
        kept = combo.property("learn_item_tips")
        if kept is None or len(kept) != combo.count():
            kept = [combo.itemData(i, Qt.ItemDataRole.ToolTipRole) or "" for i in range(combo.count())]
            combo.setProperty("learn_item_tips", kept)
        for i in range(combo.count()):
            found = lookup(combo.itemText(i)) or (("", kept[i]) if kept[i] else None) or combo_found
            if found:
                text = formatted(found)
                if combo.itemData(i, Qt.ItemDataRole.ToolTipRole) != text:
                    combo.setItemData(i, text, Qt.ItemDataRole.ToolTipRole)

    # ----- taking them out again -----
    def _restore(self):
        for top in QApplication.topLevelWidgets():
            if type(top).__name__ in SKIP_WINDOWS:
                continue
            for widget in [top] + top.findChildren(QWidget):
                _restore_tip(widget)
                if isinstance(widget, QMenu):
                    visible = widget.property("learn_tips_visible")
                    if visible is not None:
                        widget.setToolTipsVisible(bool(visible))
                        widget.setProperty("learn_tips_visible", None)
                    for action in widget.actions():
                        _restore_tip(action)
                if isinstance(widget, QComboBox):
                    kept = widget.property("learn_item_tips")
                    if kept is not None:
                        for i, tip in enumerate(kept[:widget.count()]):
                            widget.setItemData(i, tip or None, Qt.ItemDataRole.ToolTipRole)
                        widget.setProperty("learn_item_tips", None)


_learning = None


def learning():
    global _learning
    if _learning is None:
        _learning = Learning()
    return _learning


def is_on():
    return _learning is not None and _learning.on
