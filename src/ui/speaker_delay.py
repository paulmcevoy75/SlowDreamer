"""Bluetooth and speaker delay (owner, 19-20 Nov; as in his Songtronome app).

Bluetooth speakers and headphones play sound late, often 100 to 300 ms. The app can't make the sound arrive sooner,
but it can move everything you see (the playheads on the waveform and score, and taps) so it lines up with what you
hear. Each output (speaker, headphones) keeps its own delay; the one playing is used.

Two ways to measure: tap along with clicks at 100 BPM, or let the microphone hear eight clicks.
"""
import json
import time

import numpy as np
from PySide6.QtCore import QEventLoop, Qt, QTimer, Signal
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QSlider, QVBoxLayout,
                               QWidget)

SR = 44100
MAX_MS = 500


def output_name():
    """The output the app plays through (the system's default), by name."""
    try:
        import sounddevice as sd
        return str(sd.query_devices(kind="output")["name"]).strip() or "this computer's speakers"
    except Exception:
        return "this computer's speakers"


def stored(settings):
    try:
        data = json.loads(settings.value("speaker_delay/devices", "{}", type=str) or "{}")
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def delay_ms(settings, name=None):
    return int(stored(settings).get(name or output_name(), 0))


def set_delay(settings, name, ms):
    data = stored(settings)
    ms = int(max(0, min(MAX_MS, round(ms / 5) * 5)))
    if ms:
        data[name] = ms
    else:
        data.pop(name, None)
    settings.setValue("speaker_delay/devices", json.dumps(data))


def forget(settings, name):
    data = stored(settings)
    data.pop(name, None)
    settings.setValue("speaker_delay/devices", json.dumps(data))


def click(frequency=1568.0, length=0.06, level=0.8):
    t = np.arange(int(SR * length)) / SR
    return (level * np.sin(2 * np.pi * frequency * t) * np.exp(-t * 60)).astype(np.float32)


class ClickPlayer:
    """Clicks every ``period`` seconds on their own output stream. ``dac_times`` collects when each click reaches the
    sound card's output (PortAudio's stream clock); ``now()`` reads the same clock."""

    def __init__(self, period, count=None, sound=None, lead=0.4):
        import sounddevice as sd
        self.period, self.count = period, count
        self.sound = click() if sound is None else sound
        self.dac_times = []
        self._first = int(lead * SR)  # sample where the first click starts
        self._step = int(period * SR)
        self._written = 0
        self.stream = sd.OutputStream(samplerate=SR, channels=1, blocksize=512, callback=self._fill)
        self.stream.start()
        from src.core.audio_engine import register_player
        register_player(self)

    def let_go_of_output(self):
        """A new speaker mid-measurement: the clicks stop (the measurement says it heard too few)."""
        self.close()
        return False

    def take_new_output(self):
        pass

    def _fill(self, out, frames, time_info, status):
        """Every click overlapping this block is drawn in (one may run over from the block before)."""
        out.fill(0)
        start, end = self._written, self._written + frames
        k = max(0, (start - self._first - len(self.sound)) // self._step)
        while True:
            at = self._first + k * self._step
            if at >= end or (self.count is not None and k >= self.count):
                break
            if at + len(self.sound) > start:
                a, b = max(at, start), min(at + len(self.sound), end)
                out[a - start:b - start, 0] += self.sound[a - at:b - at]
                if at >= start:  # its first sample is in this block: when it reaches the output
                    self.dac_times.append(time_info.outputBufferDacTime + (at - start) / SR)
            k += 1
        self._written = end

    def now(self):
        return self.stream.time if self.stream is not None else 0.0

    def close(self):
        from src.core.audio_engine import close_stream
        stream, self.stream = self.stream, None
        close_stream(stream)


def median(values):
    return float(np.median(values)) if len(values) else 0.0


class TapDialog(QDialog):
    """Tap along: clicks at 100 BPM; tap the pad or any key on each click. The first four taps are a warm-up; it ends
    by itself when the taps are steady (12 or more within 25 ms), or after 24."""
    PERIOD = 0.6

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Tap along")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Clicks at 100 BPM. Tap the pad (or press any key) exactly when you hear each click,\n"
                                "about 15 to 25 taps. It finishes by itself when your taps are steady."))
        self.pad = QPushButton("Tap here on each click")
        self.pad.setMinimumHeight(90)
        self.pad.pressed.connect(self._tap)
        layout.addWidget(self.pad)
        self.message = QLabel("Listen, then tap on each click…")
        layout.addWidget(self.message)
        stop = QPushButton("Stop")
        stop.clicked.connect(self.reject)
        layout.addWidget(stop, alignment=Qt.AlignmentFlag.AlignRight)
        self.taps, self.offsets, self.result = 0, [], None
        self.player = ClickPlayer(self.PERIOD)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
        elif not event.isAutoRepeat():
            self._tap()

    def _tap(self):
        if not self.player.dac_times:
            return
        now = self.player.now()
        nearest = min(self.player.dac_times, key=lambda t: abs(now - t))
        off = now - nearest
        if off > 0.5 * self.PERIOD:
            off -= self.PERIOD
        self.taps += 1
        if self.taps <= 4:
            self.message.setText(f"Warming up… {self.taps} of 4")
            return
        self.offsets.append(off)
        m = median(self.offsets)
        spread = median([abs(x - m) for x in self.offsets])
        n = len(self.offsets)
        if (n >= 12 and spread < 0.025) or n >= 24:
            if spread >= 0.05:
                self.message.setText("Those taps were too uneven to be sure. Try again, tapping right as each click sounds.")
                self.offsets, self.taps = [], 0
                return
            self.result = max(0.0, m * 1000)
            self.accept()
        else:
            self.message.setText(f"Tap {n} · about {max(0, round(m * 1000))} ms so far" + (f" (±{round(spread * 1000)} ms)" if n >= 6 else ""))

    def done(self, result):
        self.player.close()
        super().done(result)


BLUETOOTH_MIC = ("hands-free", "handsfree", "bthhfenum", "headset", "ag audio")
NOT_A_MIC = ("sound mapper", "stereo mix", "pc speaker", "primary sound capture", "what u hear", "loopback")
LEAD = 1.2  # seconds of silence before the first click: a sleeping Bluetooth speaker wakes up and loses the start


def _inner(name):
    """ "Speakers (Tribit XSound Go)" -> "tribit xsound go"."""
    name = str(name).lower()
    return name[name.rfind("(") + 1:name.rfind(")")].strip() if "(" in name and ")" in name else ""


def pick_microphone(devices, default_input, output, hostapi=0):
    """The microphone for the test, as (index, name), or (None, why not). Never a Bluetooth headset's or speaker's own
    "Hands-Free" microphone: opening it switches that device to phone-call sound and the clicks go silent (owner, 25 Nov:
    "I tried to do the automatic Bluetooth calibration but it didn't make any sounds"). The computer's own microphone
    (or a USB one) is used instead, the default one if it's fine."""
    speaker = _inner(output)

    def usable(index):
        if index is None or index < 0 or index >= len(devices):
            return False
        device = devices[index]
        name = str(device["name"]).lower()
        if device["max_input_channels"] < 1 or any(word in name for word in BLUETOOTH_MIC + NOT_A_MIC):
            return False
        return not (speaker and len(speaker) > 2 and speaker in name)

    if usable(default_input):
        return default_input, str(devices[default_input]["name"])
    choices = [i for i in range(len(devices)) if usable(i)]
    # The ordinary kind of sound connection the app plays through (MME on Windows), a "Microphone" first.
    choices.sort(key=lambda i: (devices[i]["hostapi"] != hostapi, "microphone" not in str(devices[i]["name"]).lower(), i))
    if choices:
        return choices[0], str(devices[choices[0]]["name"])
    return None, ("The only microphone is the Bluetooth device's own, and using it would switch its sound off. Use "
                  "Tap along instead.")


def _default_hostapi(sd):
    try:
        return int(sd.query_devices(kind="output")["hostapi"])
    except Exception:
        return 0


def measure_with_microphone(clicks=8, period=1.0, wait=time.sleep, said=None):
    """Eight clicks, one a second; the microphone hears each. Returns (ms, message) or (None, why not). ``wait(seconds)``
    passes the time (the Settings window keeps working); ``said(text)`` reports what is happening."""
    import sounddevice as sd
    blocks = []  # (adc time, peak) per input block

    def heard(indata, frames, time_info, status):
        blocks.append((time_info.inputBufferAdcTime, float(np.max(np.abs(indata)))))
    try:
        default_input = sd.default.device[0]
        default_input = default_input if default_input is not None and default_input >= 0 else sd.query_devices(kind="input")["index"]
    except Exception:
        default_input = None
    try:
        device, mic_name = pick_microphone(sd.query_devices(), default_input, output_name(), _default_hostapi(sd))
    except Exception:
        device, mic_name = None, "The microphone couldn't be found. Use Tap along instead."
    if device is None:
        return None, mic_name
    try:
        mic = sd.InputStream(device=device, samplerate=SR, channels=1, blocksize=128, callback=heard)
        mic.start()
    except Exception:
        return None, (f"The microphone ({mic_name}) couldn't be opened (is it allowed in Windows' privacy settings?). "
                      "Use Tap along instead.")
    sound = (np.sign(np.sin(2 * np.pi * np.cumsum(np.geomspace(1500, 3500, int(0.04 * SR)) / SR))) * 0.7
             * np.exp(-np.arange(int(0.04 * SR)) / (0.01 * SR))).astype(np.float32)
    try:
        player = ClickPlayer(period, clicks, sound, lead=LEAD)
    except Exception as error:
        mic.stop()
        mic.close()
        return None, f"The clicks couldn't play ({error}). Use Tap along instead."
    if said:
        said(f"Playing {clicks} clicks through {output_name()} and listening with {mic_name}… keep quiet.")
    wait(LEAD + clicks * period + 0.9)
    player.close()
    mic.stop()
    mic.close()
    if not player.dac_times:
        return None, "The clicks didn't play (the speaker may have gone to sleep or disconnected). Try again, or use Tap along."
    if not blocks:
        return None, f"The microphone ({mic_name}) gave no sound. Use Tap along instead."
    first = player.dac_times[0]
    quiet = sorted(p for t, p in blocks if t < first - 0.05)
    floor = quiet[int(len(quiet) * 0.95)] if quiet else 0.01
    threshold = max(floor * 4, 0.02)
    delays = []
    for t in player.dac_times:
        hit = next((bt for bt, p in blocks if t - 0.03 <= bt <= t + 0.95 and p > threshold), None)
        if hit is not None:
            delays.append(hit - t)
    if len(delays) < 5:
        loudest = max((p for _t, p in blocks), default=0)
        return None, (f"The microphone ({mic_name}) heard almost nothing. Turn the speaker up and put it near the "
                      "computer, or use Tap along." if loudest < 0.01 else
                      f"The microphone ({mic_name}) heard sound, but not the clicks clearly. Turn the volume up, or use "
                      "Tap along.")
    m = median(delays)
    if median([abs(d - m) for d in delays]) > 0.03:
        return None, "The results jumped around (a noisy room?). Try again, or use Tap along."
    return max(0.0, m * 1000), f"Heard {len(delays)} of {clicks} clicks with {mic_name}."


class SpeakerDelayPanel(QWidget):
    """The Settings tab: the output playing now, its delay, the remembered outputs, and the two tests."""
    changed = Signal()

    def __init__(self, settings, before_test=None):
        super().__init__()
        self.settings = settings
        self.before_test = before_test  # pauses playback first
        layout = QVBoxLayout(self)
        intro = QLabel("Bluetooth headphones and speakers play sound a little late, often 100 to 300 milliseconds. "
                       "SlowDreamer can't make the sound arrive sooner, but it can move what you see (the playheads on "
                       "the waveform and score) and your taps so they line up with what you hear. Measure it once for "
                       "each pair of headphones or speaker.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.device = QLabel()
        layout.addWidget(self.device)
        row = QHBoxLayout()
        row.addWidget(QLabel("Delay correction for it:"))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, MAX_MS)
        self.slider.setSingleStep(5)
        self.slider.setPageStep(25)
        self.slider.valueChanged.connect(self._slid)
        row.addWidget(self.slider, 1)
        self.value = QLabel()
        self.value.setMinimumWidth(60)
        row.addWidget(self.value)
        zero = QPushButton("Set to 0")
        zero.clicked.connect(lambda: self.slider.setValue(0))
        row.addWidget(zero)
        layout.addLayout(row)
        tests = QHBoxLayout()
        tap = QPushButton("Tap along…")
        tap.setToolTip("Clicks at 100 BPM: tap on each one. Works with any headphones.")
        tap.clicked.connect(self._tap_test)
        mic = QPushButton("Measure with the microphone")
        mic.setToolTip("Eight clicks heard by the microphone. Best for Bluetooth speakers; with headphones, hold one "
                       "earcup against the microphone. Nothing is recorded or saved.")
        mic.clicked.connect(self._mic_test)
        tests.addWidget(tap)
        tests.addWidget(mic)
        tests.addStretch()
        layout.addLayout(tests)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        layout.addWidget(QLabel("Remembered for each speaker and headphones; the right one is used when it's playing:"))
        self.list = QListWidget()
        self.list.setMaximumHeight(110)
        layout.addWidget(self.list)
        forget_button = QPushButton("Forget the one chosen")
        forget_button.clicked.connect(self._forget)
        layout.addWidget(forget_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        self.refresh()

    def refresh(self):
        self.name = output_name()
        self.device.setText(f"Playing through: <b>{self.name}</b>")
        self.slider.blockSignals(True)
        self.slider.setValue(delay_ms(self.settings, self.name))
        self.slider.blockSignals(False)
        self.value.setText(f"{self.slider.value()} ms")
        self.list.clear()
        for name, ms in stored(self.settings).items():
            item = QListWidgetItem(f"{name}: {ms} ms" + ("  (playing now)" if name == self.name else ""))
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.list.addItem(item)

    def _slid(self, value):
        set_delay(self.settings, self.name, value)
        self.refresh()
        self.changed.emit()

    def _forget(self):
        item = self.list.currentItem()
        if item is not None:
            forget(self.settings, item.data(Qt.ItemDataRole.UserRole))
            self.refresh()
            self.changed.emit()

    def _use(self, ms, note=""):
        set_delay(self.settings, self.name, ms)
        self.refresh()
        self.changed.emit()
        self.message.setText(f"Measured about {round(ms / 5) * 5} ms{note}, now used for {self.name}.")

    def _tap_test(self):
        if self.before_test:
            self.before_test()
        try:
            dialog = TapDialog(self)
        except Exception as error:
            self.message.setText(f"The clicks couldn't play: {error}")
            return
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.result is not None:
            self._use(dialog.result)

    def _mic_test(self):
        if self.before_test:
            self.before_test()
        self.message.setText("Getting ready… keep quiet for a moment.")
        self.repaint()

        def wait(seconds):  # the window keeps working while the clicks play
            loop = QEventLoop()
            QTimer.singleShot(int(seconds * 1000), loop.quit)
            loop.exec()

        def said(text):
            self.message.setText(text)
            self.repaint()
        self.setEnabled(False)  # no second test on top of this one
        try:
            ms, text = measure_with_microphone(wait=wait, said=said)
        finally:
            self.setEnabled(True)
        if ms is None:
            self.message.setText(text)
        else:
            self._use(ms, f" ({text} This includes a few milliseconds of microphone delay.)")
