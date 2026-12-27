"""The Split window (owner, 17 Dec 2026: "currently it's very unclear how it works, what the different options are and
how to pick them"): three plain choices, and beside them a helper (an AI of the player's choosing, with their own key)
that fills the choices in from what the player says they want to hear. The AI only chooses settings; splitting runs on
this computer as before."""
import threading

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QPushButton, QRadioButton, QStackedWidget, QTextBrowser,
                               QVBoxLayout, QWidget)

from src.features import split_helper
from src.features.leads import recipes
from src.ui.leads_dialog import HORNS, HOT_CLUB, NO_HORN, LeadsForm

SEPARATE, BACKING, RHYTHM = "separate", "backing", "rhythm"
CHOICE_TEXT = {
    SEPARATE: ("Separate the instruments", "Vocals, bass, drums and the rest, each on its own: mute, solo or fade any."),
    BACKING: ("Make a backing track", "Take the soloists out to play along (a Hot Club band, or horns with a rhythm section)."),
    RHYTHM: ("Pull out the rhythm", "Instant and rough: tap, steps, hand drums apart from everything with a pitch."),
}
SMALL = "color: #a6adc8; font-size: 11px;"


def split_minutes(seconds, best):
    """A rough time for a split on this kind of laptop: about 0.7 of the track's length, four times that at best."""
    minutes = max(1, round(seconds / 60.0 * 0.7 * (4 if best else 1)))
    return f"about {minutes} min"


class _Answer(QObject):
    arrived = Signal(object)


class HelperSetup(QDialog):
    """Which AI, the player's key (kept in the system's password store) and the model."""

    def __init__(self, parent, settings):
        super().__init__(parent)
        self.setWindowTitle("Set up the helper")
        self.settings = settings
        layout = QVBoxLayout(self)
        intro = QLabel("The helper uses an AI you choose, with your own key from that company (you pay them for what "
                       "you use: a few cents at most for a question here). The key stays on this computer, in "
                       "Windows' own password store. Only your words and the track's name, length, tempo and section "
                       "times are sent; never the sound.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        form = QFormLayout()
        self.provider = QComboBox()
        for key, (name, _model, _where) in split_helper.PROVIDERS.items():
            self.provider.addItem(name, key)
        self.provider.setCurrentIndex(max(0, self.provider.findData(settings.value("helper/provider", "claude", type=str))))
        form.addRow("AI", self.provider)
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setPlaceholderText("Paste your key here")
        form.addRow("Key", self.key)
        self.where = QLabel()
        self.where.setOpenExternalLinks(True)
        form.addRow("", self.where)
        self.model = QComboBox()  # cheaper or best; another model name can be typed in
        self.model.setEditable(True)
        self.model.setToolTip("The cheaper model is plenty for choosing settings; the best one costs more a question")
        form.addRow("Model", self.model)
        layout.addLayout(form)
        self.problem = QLabel("")
        self.problem.setStyleSheet("color: #c0392b")
        layout.addWidget(self.problem)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        forget = buttons.addButton("Forget the key", QDialogButtonBox.ButtonRole.ResetRole)
        forget.clicked.connect(self._forget)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.provider.currentIndexChanged.connect(self._shown)
        self._shown()
        self.resize(520, self.sizeHint().height())

    def _shown(self, *_args):
        provider = self.provider.currentData()
        name, model, where = split_helper.PROVIDERS[provider]
        has = bool(split_helper.get_key(provider))
        self.key.clear()
        self.key.setPlaceholderText("A key is saved (paste a new one to change it)" if has else "Paste your key here")
        self.where.setText(f'<a href="{where}">Get a {name.split(" (")[0]} key</a>')
        chosen = self.settings.value(f"helper/model/{provider}", model, type=str) or model
        self.model.clear()
        for label, name_ in split_helper.MODELS.get(provider, []):
            self.model.addItem(label, name_)
        index = self.model.findData(chosen)
        if index >= 0:
            self.model.setCurrentIndex(index)
        else:
            self.model.setEditText(chosen)

    def model_name(self):
        """The chosen model, or a name typed in."""
        index = self.model.findText(self.model.currentText())
        return self.model.itemData(index) if index >= 0 else self.model.currentText().strip()

    def _forget(self):
        split_helper.set_key(self.provider.currentData(), "")
        self._shown()

    def _save(self):
        provider = self.provider.currentData()
        if self.key.text().strip() and not split_helper.set_key(provider, self.key.text().strip()):
            self.problem.setText("This computer has no password store to keep the key in.")
            return
        if not split_helper.get_key(provider):
            self.problem.setText("Paste your key first.")
            return
        self.settings.setValue("helper/provider", provider)
        self.settings.setValue(f"helper/model/{provider}", self.model_name() or split_helper.PROVIDERS[provider][1])
        self.accept()


class SplitWindow(QDialog):
    """``track``: facts for the helper (see split_helper.track_facts) plus "saved_leads", the last backing-track
    answers for this track. ``selection()``: the selection now, or None. Once Start closes it, ``result`` holds the settings."""

    def __init__(self, parent, settings, track, selection, start=SEPARATE, ask=None):
        super().__init__(parent)
        self.setWindowTitle("Split")
        self.settings = settings
        self.track = track
        self.selection = selection
        self.ask = ask or split_helper.ask  # tests stand in for the AI
        self.result = None
        self.after = {}
        self.history = []
        self._asking = False
        self._answer = _Answer()
        self._answer.arrived.connect(self._arrived)
        outer = QHBoxLayout(self)

        left = QVBoxLayout()
        heading = QLabel("What do you want to do?")
        heading.setStyleSheet("font-size: 15px; font-weight: 600;")
        left.addWidget(heading)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for key in (SEPARATE, BACKING, RHYTHM):
            title, words = CHOICE_TEXT[key]
            button = QRadioButton(title)
            button.setStyleSheet("font-weight: 600;")
            self.group.addButton(button)
            self.buttons[key] = button
            left.addWidget(button)
            note = QLabel(words)
            note.setStyleSheet(SMALL + " margin-left: 22px;")
            note.setWordWrap(True)
            left.addWidget(note)
        self.pages = QStackedWidget()
        left.addWidget(self.pages, 1)

        separate = QWidget()
        form = QFormLayout(separate)
        form.setContentsMargins(0, 8, 0, 0)
        self.instruments = QLineEdit(track.get("instruments") or "")  # first line edit: older tests find it so
        self.instruments.setPlaceholderText("optional: trumpet piano bass drums")
        self.instruments.setToolTip("Names the parts for you")
        quality = QHBoxLayout()
        length = track.get("length") or 0
        self.quick = QRadioButton(f"Quick ({split_minutes(length, False)})")
        self.best = QRadioButton(f"Best ({split_minutes(length, True)})")
        self.best.setToolTip("Cleaner; downloads a larger model the first time")
        (self.best if settings.value("split/quality", "quick", type=str) == "best" else self.quick).setChecked(True)
        quality.addWidget(self.quick)
        quality.addWidget(self.best)
        quality.addStretch()
        form.addRow("Quality", quality)
        form.addRow("What's playing", self.instruments)
        self.selection_first = QCheckBox()
        self._selected = ()  # not looked at yet
        self._watch_selection()
        self.selection_timer = QTimer(self)
        self.selection_timer.timeout.connect(self._watch_selection)
        self.selection_timer.start(300)
        form.addRow(self.selection_first)
        self.then = QComboBox()
        self.then.addItem("Play them here", "play")
        self.then.addItem("Save them as files", "save")
        form.addRow("Then", self.then)
        self.pages.addWidget(separate)

        self.leads = LeadsForm(selection, track.get("saved_leads"), listed=track.get("instruments") or "")
        self.pages.addWidget(self.leads)

        rhythm = QLabel("Pulls sharp sounds (dance steps, taps, hand drums) apart from everything with a pitch, by the "
                        "shape of the sound rather than a trained model: instant, but rough. Parts: Percussive, Melody.")
        rhythm.setWordWrap(True)
        rhythm.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.pages.addWidget(rhythm)

        self.after_label = QLabel("")
        self.after_label.setWordWrap(True)
        self.after_label.setStyleSheet(SMALL)
        left.addWidget(self.after_label)
        row = QHBoxLayout()
        row.addStretch()
        self.start = QPushButton("Start")
        self.start.setDefault(True)
        self.start.clicked.connect(self._start)
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        row.addWidget(self.start)
        left.addLayout(row)
        holder = QWidget()
        holder.setLayout(left)
        holder.setMinimumWidth(540)
        outer.addWidget(holder, 6)

        line = QFrame()
        line.setFrameShape(QFrame.Shape.VLine)
        line.setStyleSheet("color: #45475a;")
        outer.addWidget(line)

        right = QVBoxLayout()
        top = QHBoxLayout()
        title = QLabel("Ask the helper")
        title.setStyleSheet("font-size: 15px; font-weight: 600;")
        top.addWidget(title)
        top.addStretch()
        self.which = QLabel()
        self.which.setStyleSheet(SMALL)
        top.addWidget(self.which)
        setup = QPushButton("Set up…")
        setup.clicked.connect(self._setup)
        top.addWidget(setup)
        right.addLayout(top)
        self.chat = QTextBrowser()
        self.chat.setOpenExternalLinks(True)
        right.addWidget(self.chat, 1)
        ask_row = QHBoxLayout()
        self.words = QLineEdit()
        self.words.setPlaceholderText("Tell it what you want to hear")
        self.words.returnPressed.connect(self._send)
        self.send = QPushButton("Send")
        self.send.clicked.connect(self._send)
        ask_row.addWidget(self.words, 1)
        ask_row.addWidget(self.send)
        right.addLayout(ask_row)
        privacy = QLabel("Splitting runs on this computer. Only your words and the track's name, length, tempo and "
                         "section times go to the AI; never the sound.")
        privacy.setWordWrap(True)
        privacy.setStyleSheet(SMALL)
        right.addWidget(privacy)
        helper = QWidget()
        helper.setLayout(right)
        helper.setMinimumWidth(260)
        outer.addWidget(helper, 5)

        self.group.buttonToggled.connect(self._chosen)
        self.buttons[start if start in self.buttons else SEPARATE].setChecked(True)
        self._chosen()
        self._show_which()
        self._say("helper", "Tell me what you want to hear, like \"take out the sax but keep the piano solo\" or "
                            "\"just the bass and drums\". I'll fill in the choices on the left for you to check.")
        self.resize(920, 640)

    def _watch_selection(self):
        """The window stays open beside the waveform: Do my selection first follows what is selected there."""
        chosen = self.selection()
        if chosen == self._selected:
            return
        had, self._selected = bool(self._selected), chosen
        self.selection_first.setText(f"Do my selection first ({split_helper.clock(chosen[0])} to {split_helper.clock(chosen[1])})"
                                     if chosen else "Do my selection first (make a selection to use this)")
        self.selection_first.setEnabled(bool(chosen))
        if bool(chosen) != had:
            self.selection_first.setChecked(bool(chosen))

    # ----- the choices ---------------------------------------------------------------------------------------------
    def choice(self):
        return next(key for key, button in self.buttons.items() if button.isChecked())

    def _chosen(self, *_args):
        self.pages.setCurrentIndex((SEPARATE, BACKING, RHYTHM).index(self.choice()))

    def _start(self):
        choice = self.choice()
        result = {"choice": choice, "after": dict(self.after)}
        if choice == SEPARATE:
            result.update(quality="best" if self.best.isChecked() else "quick", instruments=self.instruments.text().strip(),
                          selection_first=self.selection_first.isEnabled() and self.selection_first.isChecked(),
                          then=self.then.currentData())
            self.settings.setValue("split/quality", result["quality"])
        elif choice == BACKING:
            leads = self.leads.choice()
            if leads is None:
                return
            result.update(leads=leads, leads_saved=self.leads.saved())
        self.result = result
        self.accept()

    def apply(self, settings):
        """The helper's settings into the window, for the player to check before Start."""
        choice = settings.get("choice")
        if choice in self.buttons:
            self.buttons[choice].setChecked(True)
        if settings.get("quality"):
            (self.best if settings["quality"] == "best" else self.quick).setChecked(True)
        if "instruments" in settings:
            self.instruments.setText(settings["instruments"])
        if "selection_first" in settings and self.selection_first.isEnabled():
            self.selection_first.setChecked(settings["selection_first"])
        if settings.get("then"):
            self.then.setCurrentIndex(max(0, self.then.findData(settings["then"])))
        if choice == BACKING or settings.get("band"):
            band = settings.get("band")
            filled = {"kind": HORNS if band == "horns" else HOT_CLUB if band == "hotclub" else
                      (HORNS if self.leads.horns.isChecked() else HOT_CLUB)}
            for name in ("guitar", "violin", "piano"):
                if name in settings:
                    filled[name] = settings[name]
            if settings.get("horns"):
                filled["horns"] = [list(pair) for pair in settings["horns"]] + [[NO_HORN, ""]] * (2 - len(settings["horns"]))
            self.leads.fill(filled)
        self.after = {}
        words = []
        if settings.get("keep_original"):
            self.after["keep"] = recipes.parse_sections(settings["keep_original"])
            words.append(f"the untouched recording plays at {settings['keep_original']}")
        if settings.get("mute"):
            self.after["mute"] = list(settings["mute"])
            words.append("muted at first: " + ", ".join(settings["mute"]))
        self.after_label.setText(("Afterwards " + "; ".join(words) + ".") if words else "")

    # ----- the helper --------------------------------------------------------------------------------------------------
    def provider(self):
        return self.settings.value("helper/provider", "claude", type=str)

    def _show_which(self):
        provider = self.provider()
        name = split_helper.PROVIDERS.get(provider, ("?",))[0]
        self.which.setText(name if split_helper.get_key(provider) else "not set up")

    def _setup(self):
        if HelperSetup(self, self.settings).exec():
            self._show_which()

    def _say(self, who, text):
        from html import escape
        colour = "#89b4fa" if who == "you" else "#cdd6f4"
        name = "You" if who == "you" else "Helper"
        self.chat.append(f'<p><b style="color:{colour}">{name}:</b> {escape(text)}</p>')

    def _send(self):
        words = self.words.text().strip()
        if not words or self._asking:
            return
        provider = self.provider()
        key = split_helper.get_key(provider)
        if not key:
            self._say("helper", "First choose which AI to use and paste your key: press Set up.")
            self._setup()
            key = split_helper.get_key(self.provider())
            if not key:
                return
            provider = self.provider()
        self.words.clear()
        self._say("you", words)
        self.history.append({"role": "user", "content": words})
        model = self.settings.value(f"helper/model/{provider}", "", type=str)
        facts = dict(self.track)
        facts["selection"] = self.selection()
        history = list(self.history)
        self._asking = True
        self.send.setEnabled(False)
        self.send.setText("Thinking…")

        def work():
            try:
                answer = ("ok", self.ask(provider, key, model, history, facts))
            except split_helper.HelperError as error:
                answer = ("error", str(error))
            except Exception as error:  # never let the thread die silently
                answer = ("error", f"Something went wrong ({type(error).__name__}).")
            self._answer.arrived.emit(answer)
        threading.Thread(target=work, daemon=True).start()

    def _arrived(self, answer):
        self._asking = False
        self.send.setEnabled(True)
        self.send.setText("Send")
        kind, text = answer
        if kind == "error":
            self.history.pop()  # not answered: the player can say it again
            self._say("helper", text)
            return
        self.history.append({"role": "assistant", "content": text})
        parsed = split_helper.parse_answer(text)
        if parsed["settings"]:
            try:
                self.apply(parsed["settings"])
            except ValueError:
                pass
        reply = parsed["reply"]
        if parsed["ready"]:
            reply += "  (Check the choices on the left, then press Start, or tell me what to change.)"
        self._say("helper", reply)
