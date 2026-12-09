"""The on-screen metronome (owner, 24 Nov 2026: "Next to the full screen button put a metronome button ... Use the basic
metronome from Songtronome"). Songtronome's Simple mode in Qt: one bar of any time signature, looping; each beat can
be subdivided, and every dot can be normal, accented, a crash or silent. It has its own sound output, so it plays with
or without the music, and opens at the music's playback tempo when the beat has been found."""

import json
import threading
import time

import numpy as np
from PySide6.QtCore import QEvent, QSettings, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QSlider, QSpinBox, QToolButton, QVBoxLayout, QWidget)

from src.features import tempo_trainer

RATE = 44100
SOUNDS = [("click", "Click"), ("beep", "Beep"), ("clave", "Clave"), ("wood", "Woodblock"), ("cowbell", "Cowbell"),
          ("rim", "Rimshot"), ("hat", "Hi-hat")]
SUBS = [(1, "Sub"), (2, "2 · 8ths"), (3, "3 · triplets"), (4, "4 · 16ths"), (6, "6 · sextuplets"), (8, "8 · 32nds"),
        (5, "5"), (7, "7"), (9, "9"), (10, "10"), (11, "11")]
MARKS = ["", "acc", "crash", "mute"]  # tap a dot: accent, crash, silent, back to normal
DOT_COLOURS = {"": "#cdd3e6", "acc": "#fe640b", "crash": "#d20f39", "mute": "#ffffff"}
LOW, HIGH = 4, 300


ONLY = (("all", "All"), ("one", "Only 1"), ("two_four", "Only 2 and 4"))  # which beats sound (owner, 25 Nov: "metronome
# options for "1" and "2+4" which would play only those beats. like the basic metronome in songtronome")


def default_state():
    return {"n": 4, "d": 4, "bpm": 100, "sound": "click", "vol": 1.0, "beats": [], "top": "off", "top_every": True,
            "only": "all", "swing": 0}


SWING_MOST = 1 / 6  # at 100% swing the second eighth note lands on the last triplet (2/3 of the beat)


def swung(fraction, sub, swing):
    """Where a part of a beat falls: with eighth notes (2 to a beat) the second is pushed late by the swing (0-100 %)
    (owner, 25 Nov: "a swing option in the metronome for if eighth notes are selected as a subdivision")."""
    if sub == 2 and fraction == 0.5 and swing:
        return 0.5 + SWING_MOST * max(0, min(100, swing)) / 100
    return fraction


def beat_sounds(state, k):
    """Whether beat ``k`` (0 = beat 1) sounds with the "Beats" choice: all, only 1, or only 2 and 4 (every even beat)."""
    only = state.get("only", "all")
    return only == "all" or (only == "one" and k == 0) or (only == "two_four" and k % 2 == 1)


def clean_state(state):
    s = {**default_state(), **(state or {})}
    s["n"] = max(1, min(16, int(s["n"] or 4)))
    s["d"] = s["d"] if s["d"] in (2, 4, 8, 16) else 4
    s["bpm"] = max(LOW, min(HIGH, int(round(s["bpm"] or 100))))
    s["sound"] = s["sound"] if s["sound"] in dict(SOUNDS) else "click"
    s["top"] = s["top"] if s["top"] in ("off", "crash", "cowbell") else "off"
    s["only"] = s["only"] if s["only"] in dict(ONLY) else "all"
    try:
        s["swing"] = max(0, min(100, int(round(float(s["swing"] or 0) / 5) * 5)))
    except (TypeError, ValueError):
        s["swing"] = 0
    beats = list(s["beats"]) if isinstance(s["beats"], list) else []
    for k in range(s["n"]):
        beat = beats[k] if k < len(beats) and isinstance(beats[k], dict) else {}
        sub = int(beat.get("sub", 1)) if 1 <= int(beat.get("sub", 1)) <= 11 else 1
        marks = {str(j): m for j, m in (beat.get("marks") or {}).items() if m in MARKS[1:] and int(j) < sub}
        if k < len(beats):
            beats[k] = {"sub": sub, "marks": marks}
        else:
            beats.append({"sub": sub, "marks": marks})
    s["beats"] = beats
    s["trainer"] = tempo_trainer.clean_config(s.get("trainer"))
    return s


def _env(n, decay, attack=0.002):
    t = np.arange(n) / RATE
    rise = np.minimum(1.0, t / attack)
    return rise * np.exp(-t / (decay / 6.9))  # about -60 dB at ``decay``


def _osc(kind, freq, peak, decay):
    n = int((decay + 0.02) * RATE)
    t = np.arange(n) / RATE
    phase = (freq * t) % 1.0
    wave = {"sine": np.sin(2 * np.pi * phase), "triangle": 4 * np.abs(phase - 0.5) - 1,
            "square": np.where(phase < 0.5, 1.0, -1.0)}[kind]
    return peak * wave * _env(n, decay)


def _mix(*parts):
    n = max(len(p) for p in parts)
    out = np.zeros(n)
    for p in parts:
        out[:len(p)] += p
    return out


def _noise(n, seed):
    return np.random.default_rng(seed).uniform(-1, 1, n)


LIFT = 2.2  # how much the metronome is lifted before it is rounded off at full level


def hit_sound(sound, level):
    """One hit as samples. ``level`` 2: beat 1, 1: a beat, 0: a subdivision, 3: a tapped accent (as Songtronome)."""
    gain = {3: 1.15, 2: 1.0, 1: 0.75, 0: 0.45}[level]
    accent = level >= 2
    if sound == "beep":
        hit = _osc("sine", 1760 if accent else 1320 if level == 1 else 990, 0.7, 0.07)
    elif sound == "clave":
        hit = _mix(*(_osc("sine", f * (1.12 if accent else 1), a, 0.07) for f, a in ((2480, 0.8), (1650, 0.28))))
    elif sound == "wood":
        f = 1100 if accent else 880 if level == 1 else 760
        hit = _mix(_osc("triangle", f, 0.9, 0.06), _osc("sine", f * 2.7, 0.25, 0.03))
    elif sound == "cowbell":
        hit = _cowbell(accent)
    elif sound == "rim":
        n = int(0.06 * RATE)
        hit = _mix(_osc("square", 1700 if not accent else 1900, 0.35, 0.04), 0.5 * _noise(n, 3) * _env(n, 0.03))
    elif sound == "hat":
        n = int((0.25 if accent else 0.06) * RATE)
        noise = np.diff(_noise(n + 1, 5))  # bright
        hit = 0.5 * noise * _env(n, 0.25 if accent else 0.05)
    else:  # click: a short triangle, beat 1 higher
        f = 2637 if level == 0 else 1046 if level == 1 else 1760
        hit = _osc("triangle", f, 0.35 if level == 0 else 0.5 if level == 1 else 0.9, 0.03 if level == 0 else 0.06)
    return (gain * hit).astype(np.float32)


def _cowbell(accent):
    parts = [_osc("square", f * (1.1 if accent else 1), 0.45, 0.3) for f in (587, 845)]
    hit = _mix(*parts)
    # a rough band-pass: take away the low end and the very top
    smooth = np.convolve(hit, np.ones(4) / 4, mode="same")
    return 0.8 * (smooth - np.convolve(smooth, np.ones(40) / 40, mode="same"))


def crash_sound():
    n = int(1.2 * RATE)
    noise = np.diff(_noise(n + 1, 11))
    return (0.55 * noise * _env(n, 1.2, attack=0.001)).astype(np.float32)


class MetronomeEngine:
    """The sound: its own output stream; each beat's hits are worked out as it comes round, so a new tempo, time
    signature or dot takes effect at the next beat."""

    def __init__(self, state):
        self.state = state
        self.playing = False
        self.stream = None
        self.lock = threading.Lock()
        self.cache = {}
        self.current = None  # (beat, part) last heard, for the display
        self.bars = 0
        self.trainer = None  # a tempo_trainer.Run while training
        self.done_at = None  # the sample where a training that stops at its target ends
        from src.core.audio_engine import register_player
        register_player(self)

    def let_go_of_output(self):
        """A new speaker: close the stream (the beat carries on counting) until ``take_new_output``."""
        from src.core.audio_engine import close_stream
        stream, self.stream = self.stream, None
        close_stream(stream, drain=False)
        return stream is not None

    def take_new_output(self):
        if self.playing and self.stream is None:
            from src.core.audio_engine import open_output_stream
            self.stream = open_output_stream(RATE, self._callback, None, "low")

    def _hit(self, key):
        if key not in self.cache:
            self.cache[key] = crash_sound() if key == "crash" else _cowbell(True).astype(np.float32) if key == "top-cowbell" \
                else hit_sound(*key)
        return self.cache[key]

    def hits_for_beat(self, k, bar):
        """[(fraction of the beat, samples, part)] for beat ``k`` of bar ``bar`` (0 = the first bar played)."""
        s = self.state
        beat = s["beats"][k]
        out = []
        sounds = beat_sounds(s, k)
        for j in range(beat["sub"]):
            mark = beat["marks"].get(str(j), "") if sounds else "mute"
            top = k == 0 and j == 0 and s["top"] != "off" and (s["top_every"] or bar == 0)
            layers = []
            if top:
                layers.append(self._hit("crash" if s["top"] == "crash" else "top-cowbell"))
            if mark == "crash":
                if not (top and s["top"] == "crash"):
                    layers.append(self._hit("crash"))
            elif mark == "acc":
                if not top:
                    layers.append(self._hit((s["sound"], 3)))
            elif mark != "mute" and not top:
                layers.append(self._hit((s["sound"], 2 if k == 0 and j == 0 else 1 if j == 0 else 0)))
            out.append((swung(j / beat["sub"], beat["sub"], s.get("swing", 0)), [layer * s["vol"] for layer in layers], j))
        return out

    def start(self):
        if self.playing:
            return
        from src.core.audio_engine import open_output_stream
        self.reset()
        self.playing = True
        self.started = time.time()
        try:
            self.stream = open_output_stream(RATE, self._callback, None, "low")
        except Exception:
            self.playing = False
            raise

    def reset(self):
        """From the top: the first beat 50 ms in."""
        with self.lock:
            self.position = 0
            self.next_beat = int(0.05 * RATE)
            self.beat = 0
            self.bars = 0
            self.pending = []  # (sample, layers, beat, part)
            self.voices = []  # (samples, how far in)
            self.heard = []  # (sample, beat, part)
            self.current = None
            self.done_at = None

    def render(self, seconds):
        """The sound for the next ``seconds``, as the output would get it (for tests)."""
        frames = int(seconds * RATE)
        out = np.zeros((frames, 1), np.float32)
        for start in range(0, frames, 1024):
            self._callback(out[start:start + 1024], min(1024, frames - start), None, None)
        return out[:, 0]

    def stop(self):
        self.playing = False
        stream, self.stream = self.stream, None
        from src.core.audio_engine import close_stream
        close_stream(stream)
        self.current = None

    def tempo(self):
        """The tempo playing: the trainer's while it runs."""
        return self.trainer.tempo() if self.trainer is not None else self.state["bpm"]

    def seconds_per_beat(self):
        return 60.0 / self.tempo() * 4.0 / self.state["d"]

    def _callback(self, out, frames, _time, _status):
        with self.lock:
            end = self.position + frames
            s = self.state
            while self.next_beat < end and self.done_at is None:
                k = self.beat % s["n"]
                run = self.trainer
                if run is not None and k == 0 and self.bars and self.bars % run.c["bars"] == 0 and                         getattr(self, "_repeat_seen", None) != self.bars:
                    self._repeat_seen = self.bars  # a repeat ended: the trainer's next step
                    if not run.repeat_done():
                        self.done_at = self.next_beat
                        break
                length = self.seconds_per_beat() * RATE
                hits = self.hits_for_beat(k, self.bars)
                if run is not None and run.marked and k == 0:
                    run.marked = False  # a new tempo: its own sound on that beat 1, as Songtronome
                    mark = self._hit("crash" if run.c["mark"] == "crash" else "top-cowbell")
                    hits[0] = (hits[0][0], hits[0][1] + [mark * s["vol"]], hits[0][2])
                for fraction, layers, j in hits:
                    at = int(self.next_beat + fraction * length)
                    self.pending.append((at, layers, k, j))
                if run is not None:
                    run.advance(length / RATE)
                self.next_beat += int(round(length))
                self.beat = (self.beat + 1) % s["n"]
                if self.beat == 0:
                    self.bars += 1
            block = np.zeros(frames, np.float32)
            keep = []
            for at, layers, k, j in self.pending:
                if at < end:
                    for layer in layers:
                        self.voices.append((layer, self.position - at))
                    self.heard.append((at, k, j))
                else:
                    keep.append((at, layers, k, j))
            self.pending = keep
            alive = []
            for samples, offset in self.voices:
                start = max(0, -offset)
                first = max(0, offset)
                take = min(frames - start, len(samples) - first)
                if take > 0:
                    block[start:start + take] += samples[first:first + take]
                if first + take < len(samples):
                    alive.append((samples, offset + frames))
            self.voices = alive
            while self.heard and self.heard[0][0] <= self.position:
                _at, k, j = self.heard.pop(0)
                self.current = (k, j)
            self.position = end
        # Louder, without harsh clipping (owner, 25 Nov: "Metronome volume seems very low on bluetooth speaker"): a
        # small speaker's own limiter turns short clicks down, so they are lifted and rounded off near full level.
        block = np.tanh(LIFT * block).astype(np.float32) / np.float32(np.tanh(LIFT))
        out[:] = block[:, None]


class MetronomeWindow(QDialog):
    """Songtronome's Simple mode: tempo, time signature, sound, volume, top of bar, and a dot for every beat."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Metronome")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.settings = QSettings()
        try:
            saved = json.loads(self.settings.value("metronome/state", "") or "{}")
        except (TypeError, ValueError):
            saved = {}
        self.state = clean_state(saved)
        self.engine = MetronomeEngine(self.state)
        self._taps = []
        self._dots = {}
        self.on_left = None  # opened from the Trainer: a click outside closes it, then this runs (owner, 4 Dec 2026)
        self._seen_active = False  # only a window that was in front can be clicked away from
        self._lit = None

        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        note = QLabel("♩ =")
        note.setStyleSheet("font-size: 30px;")
        self.bpm = QSpinBox()
        self.bpm.setRange(LOW, HIGH)
        # Room for its big number: in Windows 11's style the box's own padding hid the number altogether.
        big = self.bpm.font()  # the font itself: set by a style rule, Windows 11's box drew no number at all
        big.setPixelSize(32)
        big.setBold(True)
        self.bpm.setFont(big)
        self.bpm.setMinimumWidth(110)
        self.bpm.setMinimumHeight(62)
        self.bpm.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)  # − and + and the slider are beside it
        self.bpm.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.bpm.setToolTip("Tempo, beats per minute: type it, or use the slider, − and +")
        self.position = QLabel("")
        self.position.setMinimumWidth(70)
        self.play = QPushButton("Play")
        self.play.setMinimumSize(90, 44)
        self.play.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.play.clicked.connect(self.toggle)
        top.addWidget(note)
        top.addWidget(self.bpm)
        top.addWidget(self.position)
        top.addStretch()
        top.addWidget(self.play)
        layout.addLayout(top)

        tempo = QHBoxLayout()
        down, up = QToolButton(), QToolButton()
        down.setText("−")
        up.setText("+")
        for button in (down, up):
            button.setAutoRepeat(True)
            button.setFixedSize(30, 30)
        down.clicked.connect(lambda: self.set_bpm(self.state["bpm"] - 1))
        up.clicked.connect(lambda: self.set_bpm(self.state["bpm"] + 1))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(LOW, HIGH)
        self.slider.valueChanged.connect(self.set_bpm)
        self.bpm.valueChanged.connect(self.set_bpm)
        tap = QPushButton("Tap")
        tap.setToolTip("Tap along to set the tempo")
        tap.clicked.connect(self._tap)
        tempo.addWidget(down)
        tempo.addWidget(self.slider, 1)
        tempo.addWidget(up)
        tempo.addWidget(tap)
        layout.addLayout(tempo)

        meter = QHBoxLayout()
        meter.addWidget(QLabel("Time signature"))
        self.beats_box = QSpinBox()
        self.beats_box.setRange(1, 16)
        self.beats_box.valueChanged.connect(self._beats_changed)
        meter.addWidget(self.beats_box)
        meter.addWidget(QLabel("/"))
        self.units = QButtonGroup(self)
        for d in (2, 4, 8, 16):
            chip = QToolButton()
            chip.setText(str(d))
            chip.setCheckable(True)
            chip.setFixedSize(30, 26)
            self.units.addButton(chip, d)
            meter.addWidget(chip)
        self.units.idClicked.connect(self._unit_changed)
        meter.addSpacing(12)
        meter.addWidget(QLabel("Sound"))
        self.sound = QComboBox()
        for value, label in SOUNDS:
            self.sound.addItem(label, value)
        self.sound.currentIndexChanged.connect(self._sound_changed)
        meter.addWidget(self.sound)
        meter.addWidget(QLabel("Volume"))
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 300)  # up to three times as loud (owner, 25 Nov: quiet on a Bluetooth speaker)
        self.volume.setSingleStep(5)
        self.volume.setFixedWidth(90)
        self.volume.valueChanged.connect(self._volume_changed)
        meter.addWidget(self.volume)
        meter.addWidget(QLabel("Beats"))
        self.only = QComboBox()
        for value, label in ONLY:
            self.only.addItem(label, value)
        self.only.setToolTip("Play every beat, only beat 1, or only beats 2 and 4")
        self.only.currentIndexChanged.connect(self._only_changed)
        meter.addWidget(self.only)
        meter.addWidget(QLabel("Top of bar"))
        self.top = QComboBox()
        for value, label in (("off", "Off"), ("crash", "Crash cymbal"), ("cowbell", "Cowbell")):
            self.top.addItem(label, value)
        self.top.currentIndexChanged.connect(self._top_changed)
        meter.addWidget(self.top)
        meter.addWidget(QLabel("Plays"))
        self.every = QComboBox()
        self.every.addItem("Every bar", True)
        self.every.addItem("First bar only", False)
        self.every.currentIndexChanged.connect(self._every_changed)
        meter.addWidget(self.every)
        meter.addStretch()
        layout.addLayout(meter)

        extras = QHBoxLayout()
        extras.addWidget(QLabel("Swing"))
        self.swing = QSlider(Qt.Orientation.Horizontal)
        self.swing.setRange(0, 100)
        self.swing.setSingleStep(5)
        self.swing.setPageStep(10)
        self.swing.setFixedWidth(120)
        self.swing.setToolTip("Swing the eighth notes: the second of each pair comes later, up to a triplet feel at 100%. "
                              "Works on beats split in 2 (8ths).")
        self.swing.valueChanged.connect(self._swing_changed)
        self.swing_value = QLabel("0%")
        self.swing_value.setMinimumWidth(36)
        extras.addWidget(self.swing)
        extras.addWidget(self.swing_value)
        extras.addSpacing(16)
        # Its own trainer (owner, 25 Nov), Songtronome's: start slow and work up to a target tempo.
        self.trainer_box = QCheckBox("Trainer")
        self.trainer_box.setToolTip("Start slow and work up to a target tempo (set it up with Settings…)")
        self.trainer_box.toggled.connect(self._trainer_toggled)
        self.trainer_settings = QPushButton("Settings…")
        self.trainer_settings.clicked.connect(self._open_trainer_settings)
        self.trainer_hold = QPushButton("Hold")
        self.trainer_hold.setCheckable(True)
        self.trainer_hold.setToolTip("Stay at this tempo; press again to carry on")
        self.trainer_hold.toggled.connect(self._trainer_held)
        self.trainer_status = QLabel("")
        self.trainer_status.setStyleSheet("color: #1e66f5; font-weight: 600;")
        for widget in (self.trainer_box, self.trainer_settings, self.trainer_hold, self.trainer_status):
            extras.addWidget(widget)
        extras.addStretch()
        layout.addLayout(extras)

        self.bar = QWidget()
        self.bar_layout = QGridLayout(self.bar)
        self.bar_layout.setContentsMargins(0, 8, 0, 8)
        layout.addWidget(self.bar)
        hint = QLabel("Click any dot: once for an <b>accent</b>, twice for a <b>crash</b>, three times for <b>silent</b>, "
                      "four times to clear. Under each beat, choose how it's subdivided. Space plays and stops.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #6c6f85;")
        layout.addWidget(hint)
        QShortcut(QKeySequence("Space"), self, activated=self.toggle)
        self.timer = QTimer(self)
        self.timer.setInterval(25)
        self.timer.timeout.connect(self._show_position)
        self._render()

    # ----- settings -----
    def _save(self):
        self.settings.setValue("metronome/state", json.dumps(self.state))

    def set_bpm(self, value):
        value = max(LOW, min(HIGH, int(round(value))))
        self.state["bpm"] = value
        for widget in (self.bpm, self.slider):
            if widget.value() != value:
                widget.blockSignals(True)
                widget.setValue(value)
                widget.blockSignals(False)
        self._save()

    def follow(self, bpm, per_bar=None, compound=False):
        """The music's tempo (and time signature), when the window opens or the playback speed changes."""
        if per_bar and not self.engine.playing:
            n, d = (per_bar * 3, 8) if compound else (per_bar, 4)
            if (n, d) != (self.state["n"], self.state["d"]):
                self.state["n"], self.state["d"] = max(1, min(16, n)), d
                self.state.update(clean_state(self.state))
                self._render()
        if bpm:
            # In 6/8 the music's tempo counts dotted quarters; the metronome counts eighths.
            self.set_bpm(bpm * (3 if compound and self.state["d"] == 8 else 1))

    def _tap(self):
        now = time.time()
        self._taps = [t for t in self._taps if now - t < 2.5] + [now]
        if len(self._taps) >= 2:
            self.set_bpm(60.0 / ((self._taps[-1] - self._taps[0]) / (len(self._taps) - 1)))

    def _beats_changed(self, n):
        self.state["n"] = n
        self.state.update(clean_state(self.state))
        self._save()
        self._render()

    def _unit_changed(self, d):
        self.state["d"] = d
        self._save()

    def _sound_changed(self):
        self.state["sound"] = self.sound.currentData()
        self._save()

    def _volume_changed(self, value):
        self.state["vol"] = value / 100.0
        self._save()

    def _top_changed(self):
        self.state["top"] = self.top.currentData()
        self.every.setEnabled(self.state["top"] != "off")
        self._save()
        self._render()

    def _only_changed(self):
        self.state["only"] = self.only.currentData()
        self._save()
        self._render()

    def _every_changed(self):
        self.state["top_every"] = bool(self.every.currentData())
        self._save()

    def _swing_changed(self, value):
        value = int(round(value / 5) * 5)
        self.state["swing"] = value
        self.swing_value.setText(f"{value}%")
        self._save()

    # ----- trainer -----
    def _trainer_toggled(self, on):
        self.state["trainer"]["on"] = on
        self._save()
        if on and not self.engine.playing:
            self._open_trainer_settings()
        elif self.engine.playing:  # on or off while playing: from the next beat
            self.engine.trainer = self._new_run() if on else None
        self._show_trainer()

    def _new_run(self):
        s = self.state
        return tempo_trainer.Run(dict(s["trainer"]), s["bpm"], s["n"], s["d"])

    def _open_trainer_settings(self):
        from src.ui.metronome_trainer import TrainerSettings
        TrainerSettings(self).exec()
        self._save()
        if self.engine.playing and self.state["trainer"]["on"]:
            self.engine.trainer = self._new_run()  # the new plan, from its start
        self._show_trainer()

    def _trainer_held(self, held):
        run = self.engine.trainer
        if run is not None:
            run.held = held
        self.trainer_hold.setText("Continue" if held else "Hold")
        self.trainer_hold.setStyleSheet("background: #40a02b; color: white; font-weight: 600;" if held else "")
        self._show_trainer()

    def _show_trainer(self):
        on = self.state["trainer"]["on"]
        self.trainer_settings.setEnabled(on)
        run = self.engine.trainer if self.engine.playing else None
        self.trainer_hold.setVisible(run is not None)
        if run is not None:
            self.trainer_status.setText(run.status())
        elif on:
            target, start = tempo_trainer.targets(self.state["trainer"], self.state["bpm"])
            self.trainer_status.setText(f"{tempo_trainer.fmt(start)} → {tempo_trainer.fmt(target)} BPM")
        else:
            self.trainer_status.setText("")

    def _dot_clicked(self, k, j):
        marks = self.state["beats"][k]["marks"]
        following = MARKS[(MARKS.index(marks.get(str(j), "")) + 1) % len(MARKS)]
        if following:
            marks[str(j)] = following
        else:
            marks.pop(str(j), None)
        self._save()
        self._render()

    def _sub_changed(self, k, combo):
        beat = self.state["beats"][k]
        beat["sub"] = combo.currentData()
        beat["marks"] = {j: m for j, m in beat["marks"].items() if int(j) < beat["sub"]}
        self._save()
        self._render()

    # ----- display -----
    def _render(self):
        s = self.state
        for widget, value in ((self.bpm, s["bpm"]), (self.slider, s["bpm"]), (self.beats_box, s["n"]),
                              (self.volume, int(round(s["vol"] * 100)))):
            widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(False)
        self.units.button(s["d"]).setChecked(True)
        for combo, value in ((self.sound, s["sound"]), (self.top, s["top"]), (self.every, s["top_every"]),
                             (self.only, s["only"])):
            combo.blockSignals(True)
            combo.setCurrentIndex(combo.findData(value))
            combo.blockSignals(False)
        self.every.setEnabled(s["top"] != "off")
        self.swing.blockSignals(True)
        self.swing.setValue(s["swing"])
        self.swing.blockSignals(False)
        self.swing_value.setText(f"{s['swing']}%")
        eighths = any(beat["sub"] == 2 for beat in s["beats"][:s["n"]])
        for widget in (self.swing, self.swing_value):
            widget.setEnabled(eighths)
        self.trainer_box.blockSignals(True)
        self.trainer_box.setChecked(s["trainer"]["on"])
        self.trainer_box.blockSignals(False)
        self._show_trainer()
        while self.bar_layout.count():
            item = self.bar_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._dots, self._lit = {}, None
        for k in range(s["n"]):
            beat = s["beats"][k]
            number = QLabel(str(k + 1))
            number.setAlignment(Qt.AlignmentFlag.AlignCenter)
            number.setStyleSheet("font-weight: 600;")
            self.bar_layout.addWidget(number, 0, k)
            dots = QWidget()
            row = QHBoxLayout(dots)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(2)
            for j in range(beat["sub"]):
                dot = QToolButton()
                size = 26 if j == 0 else 16 if beat["sub"] <= 6 else 11
                dot.setFixedSize(size, size)
                dot.setToolTip(f"Beat {k + 1}" + (f", part {j + 1}" if j else "") + ": click for accent, crash, silent, normal")
                dot.clicked.connect(lambda _=False, k=k, j=j: self._dot_clicked(k, j))
                self._dots[(k, j)] = dot
                self._paint_dot(k, j, False)
                row.addWidget(dot, alignment=Qt.AlignmentFlag.AlignCenter)
            self.bar_layout.addWidget(dots, 1, k, alignment=Qt.AlignmentFlag.AlignCenter)
            combo = QComboBox()
            for value, label in SUBS:
                combo.addItem(label, value)
            combo.setCurrentIndex(combo.findData(beat["sub"]))
            combo.setToolTip(f"How beat {k + 1} is subdivided")
            combo.currentIndexChanged.connect(lambda _=0, k=k, combo=combo: self._sub_changed(k, combo))
            self.bar_layout.addWidget(combo, 2, k)

    def _paint_dot(self, k, j, lit):
        dot = self._dots.get((k, j))
        if dot is None:
            return
        mark = self.state["beats"][k]["marks"].get(str(j), "") if beat_sounds(self.state, k) else "mute"
        colour = "#1e66f5" if lit else DOT_COLOURS[mark]
        if not mark and not lit and k == 0 and j == 0:
            colour = "#8839ef" if self.state["top"] != "off" else "#7287fd"
        border = "#9ca0b0" if mark == "mute" else colour
        radius = dot.width() // 2
        dot.setStyleSheet(f"QToolButton {{ background: {colour}; border: 2px solid {border}; border-radius: {radius}px; }}")

    def _show_position(self):
        engine = self.engine
        if engine.playing and engine.done_at is not None and engine.position >= engine.done_at + int(0.4 * RATE):
            self.stop()  # the trainer reached its target and stops there
            return
        if engine.trainer is not None:
            self.trainer_status.setText(engine.trainer.status())
        current = self.engine.current if self.engine.playing else None
        if current == self._lit:
            return
        if self._lit is not None:
            self._paint_dot(*self._lit, False)
        self._lit = current
        if current is not None:
            self._paint_dot(*current, True)
            self.position.setText(f"Beat {current[0] + 1}")
        else:
            self.position.setText("")

    # ----- play -----
    def toggle(self):
        if self.engine.playing:
            self.stop()
        else:
            self.start()

    def start(self):
        self.engine.trainer = self._new_run() if self.state["trainer"]["on"] else None
        self.trainer_hold.blockSignals(True)
        self.trainer_hold.setChecked(False)
        self.trainer_hold.blockSignals(False)
        self._trainer_held(False)
        try:
            self.engine.start()
        except Exception as error:
            self.position.setText("No sound")
            self.position.setToolTip(str(error))
            return
        self.play.setText("Stop")
        self.timer.start()
        self._show_trainer()

    def stop(self):
        self.engine.stop()
        self.engine.trainer = None
        self.timer.stop()
        self.play.setText("Play")
        self._show_position()
        self._show_trainer()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.on_left is not None:
            if self.isActiveWindow():
                self._seen_active = True
            elif self._seen_active:
                QTimer.singleShot(0, self._check_left)

    def close_when_left(self, callback):
        """Opened from the Trainer: once it has been in front, a click outside stops and closes it, then ``callback``."""
        self.on_left = callback
        self._seen_active = self.isActiveWindow()

    def _check_left(self):
        """Clicked outside (not into one of its own boxes, such as Settings…): stop and close."""
        if self.on_left is None or not self._seen_active or not self.isVisible() or self.isActiveWindow():
            return
        active = QApplication.activeWindow()
        while active is not None:  # one of its own boxes (Settings…): the parents lead back here
            if active is self:
                return
            active = active.parentWidget()
        self.hide()
        self._left()

    def _left(self):
        self.stop()
        callback, self.on_left = self.on_left, None
        self._seen_active = False
        if callback is not None:
            callback()

    def closeEvent(self, event):
        self._left()
        super().closeEvent(event)

    def reject(self):
        self._left()
        super().reject()
