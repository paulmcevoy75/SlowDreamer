"""Tools > Foot Pedals: learn which pedal does Play / Pause, Restart from beginning, Hold this and Stop (owner, 24 Nov 2026).

The window keeps the keyboard focus itself (its buttons take none, Tab is caught while learning), so a pedal that types
Space, Enter, Tab or an arrow is heard instead of pressing or moving between buttons; the owner's Chocolate in keyboard
mode did nothing before (29 Nov 2026). No event filters: they crashed the Mac before (t67). Every press, key or MIDI,
shows on the "Heard:" line."""

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from src.features.pedals import ACTIONS, load_bindings, midi_name, save_bindings

MODIFIERS = Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier


def key_name(key, mods):
    return QKeySequence(int(mods) | int(key)).toString() or f"key {key}"


class PedalsDialog(QDialog):
    def __init__(self, window, pedals, settings=None):
        super().__init__(window)
        self.setWindowTitle("Foot Pedals")
        self.pedals = pedals
        self.settings = settings
        self.bindings = load_bindings(settings)
        self.learning = None
        layout = QVBoxLayout(self)
        import sys
        pair = ("pair the pedal first in System Settings > Bluetooth (a MIDI pedal: Audio MIDI Setup > Window > "
                "Show MIDI Studio > Bluetooth button)" if sys.platform == "darwin" else
                "pair the pedal first in Windows Settings > Bluetooth &amp; devices > Add device")
        intro = QLabel("Press <b>Learn</b>, then the pedal for that control. MIDI pedals (like the M-VAVE Chocolate) and "
                       "pedals that type a key (USB foot switches, Bluetooth page turners, a Chocolate in keyboard mode) "
                       f"all work, by USB cable or Bluetooth. For Bluetooth, {pair}; it shows below a few seconds later. "
                       "Not showing? Press <b>Look again</b>, or switch the pedal off and on.")
        intro.setWordWrap(True)
        intro.setMinimumWidth(460)
        layout.addWidget(intro)
        self.devices = QLabel()
        self.devices.setWordWrap(True)
        layout.addWidget(self.devices)
        self.bluetooth = QLabel("")  # what Windows' Bluetooth MIDI side sees, to tell why a pedal isn't listed
        self.bluetooth.setWordWrap(True)
        self.bluetooth.setStyleSheet("color: gray;")
        layout.addWidget(self.bluetooth)
        self.heard = QLabel("Heard: nothing yet. Press a pedal.")  # proof the pedal reaches the app, learning or not
        self.heard.setStyleSheet("color: #40a02b;")
        layout.addWidget(self.heard)
        grid = QGridLayout()
        self.labels, self.learn_buttons = {}, {}
        for row, (action, title) in enumerate(ACTIONS):
            name = QLabel(title)
            name.setStyleSheet("font-weight: 600;")
            grid.addWidget(name, row, 0)
            current = QLabel()
            current.setMinimumWidth(160)
            grid.addWidget(current, row, 1)
            learn = QPushButton("Learn")
            learn.clicked.connect(lambda _=False, a=action: self.learn(a))
            grid.addWidget(learn, row, 2)
            clear = QPushButton("Clear")
            clear.clicked.connect(lambda _=False, a=action: self.clear(a))
            grid.addWidget(clear, row, 3)
            self.labels[action], self.learn_buttons[action] = current, learn
        layout.addLayout(grid)
        self.hint = QLabel("")
        self.hint.setStyleSheet("color: #8839ef; font-weight: 600;")
        layout.addWidget(self.hint)
        buttons = QHBoxLayout()
        buttons.addStretch()
        again = QPushButton("Look again")
        again.setToolTip("Look for pedals afresh (as restarting SlowDreamer would)")
        again.setAutoDefault(False)
        again.clicked.connect(self.look_again)
        buttons.addWidget(again)
        self.again = again
        done = QPushButton("Done")
        done.setAutoDefault(False)
        done.clicked.connect(self.accept)
        buttons.addWidget(done)
        layout.addLayout(buttons)
        if pedals is not None:
            pedals.devicesChanged.connect(self._show_devices)
            pedals.pressed.connect(self._midi)
        self._show_devices(pedals.devices if pedals is not None else [])
        self._show()
        self._status_timer = QTimer(self)
        self._status_timer.timeout.connect(self._show_bluetooth)
        self._status_timer.start(1000)
        self._show_bluetooth()
        for button in self.findChildren(QPushButton):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # a click leaves the focus here, so keys reach _key
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.finished.connect(lambda *_: self._status_timer.stop())

    def look_again(self):
        if self.pedals is not None:
            self.devices.setText("Looking for pedals…")
            self.pedals.look_again()

    def _show_bluetooth(self):
        if self.pedals is not None:
            self.pedals.refresh()  # look every second while this window is open, not every three
        status = getattr(self.pedals, "bluetooth_status", None)
        self.bluetooth.setText(f"Bluetooth: {status()}" if status else "")

    def _show_devices(self, names):
        self.devices.setText("MIDI pedals found: " + ", ".join(names) if names else
                             "No MIDI pedal found yet. Switch it on (for Bluetooth, pair it in Windows first). "
                             "A pedal that types keys (keyboard mode) isn't listed here: press Learn and then the pedal.")

    def _show(self):
        for action, _title in ACTIONS:
            b = self.bindings.get(action)
            self.labels[action].setText(b.get("name", "?") if b else "(none)")
            self.learn_buttons[action].setText("Waiting…" if self.learning == action else "Learn")
        self.hint.setText(f"Press the pedal (or key) for {dict(ACTIONS)[self.learning]}…" if self.learning else "")

    def learn(self, action):
        self.learning = action
        self.setFocus()
        self._show()

    def clear(self, action):
        self.bindings.pop(action, None)
        save_bindings(self.bindings, self.settings)
        self._show()

    def _bind(self, binding):
        action, self.learning = self.learning, None
        # one pedal does one thing: the same pedal learnt again moves to the new control
        for other in [a for a, b in self.bindings.items() if {k: v for k, v in b.items() if k != "name"} ==
                      {k: v for k, v in binding.items() if k != "name"}]:
            self.bindings.pop(other)
        self.bindings[action] = binding
        save_bindings(self.bindings, self.settings)
        self._show()

    def event(self, event):
        # Tab and Shift+Tab never reach keyPressEvent (Qt moves the focus with them first)
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) and self._key(event):
            return True
        return super().event(event)

    def _key(self, event):
        """A key from a keyboard pedal (or the keyboard). True when it was used to learn."""
        key = event.key()
        if key in (Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Meta, 0, Qt.Key.Key_unknown):
            return False
        if event.isAutoRepeat():
            return bool(self.learning)
        mods = event.modifiers().value & MODIFIERS.value
        self.heard.setText(f"Heard: key {key_name(key, mods)}")
        if not self.learning:
            return False
        if key == Qt.Key.Key_Escape:
            self.learning = None
            self._show()
            return True
        self._bind({"kind": "key", "key": int(key), "mods": mods, "name": key_name(key, mods)})
        return True

    def _midi(self, kind, number):
        self.heard.setText(f"Heard: {midi_name(kind, number)}")
        if self.learning:
            self._bind({"kind": "midi", "status": kind, "number": number, "name": midi_name(kind, number)})

    def keyPressEvent(self, event):
        if not self._key(event):
            super().keyPressEvent(event)
