"""Foot pedals (owner, 24 Nov 2026: "something with midi or bluetooth footpedals for the controls ... restart/resume/
stop and hold buttons"; he is ordering an M-VAVE Chocolate, and asked for all the pedal kinds).

Two kinds of pedal:
- keyboard pedals (USB foot switches, Bluetooth page turners such as AirTurn or PageFlip): they type a key, which the
  main window catches (``key_binding``);
- MIDI pedals (M-VAVE Chocolate and the like): MIDI notes, control changes or program changes, read here through
  Windows' own MIDI functions (winmm) for cables, and Windows' newer MIDI functions (Windows.Devices.Midi, the `winrt`
  packages) for Bluetooth, which winmm never sees (owner, 28 Nov 2026: his Chocolate paired but did nothing). On other
  systems MIDI is read with mido when it has a backend, else not at all.

Each of the four actions (Play / Pause, Restart from beginning, Hold this, Stop) is bound to one key or one MIDI message, learnt by pressing
the pedal in Tools > Foot Pedals. No Qt widgets here (a QObject for the signal only).
"""

import ctypes
import json
import os
import sys
import threading

from PySide6.QtCore import QObject, QSettings, QTimer, Signal

# The owner's order (30 Nov 2026): Play/Pause, Restart from beginning, Hold this, Stop. The keys stay as they were, so
# pedals already learnt keep working.
ACTIONS = (("resume", "Play / Pause"), ("restart", "Restart from beginning"), ("hold", "Hold this"), ("stop", "Stop"))
SETTINGS_KEY = "pedals/bindings"


def load_bindings(settings=None):
    """{action: binding}; a binding is {"kind": "key", "key": int, "mods": int, "name": str} or
    {"kind": "midi", "status": int (the message type, channel left out), "number": int, "name": str}."""
    settings = settings or QSettings()
    try:
        data = json.loads(settings.value(SETTINGS_KEY, "") or "{}")
    except (TypeError, ValueError):
        return {}
    return {action: b for action, b in data.items() if action in dict(ACTIONS) and isinstance(b, dict)}


def save_bindings(bindings, settings=None):
    (settings or QSettings()).setValue(SETTINGS_KEY, json.dumps(bindings))


def midi_press(status, data1, data2):
    """(message type, number) for a pedal press, or None for a release or anything else. A pedal sends a note on, a
    control change (127 down, 0 up) or a program change."""
    kind = status & 0xF0
    if kind == 0x90 and data2 > 0:
        return 0x90, data1
    if kind == 0xB0 and data2 >= 64:
        return 0xB0, data1
    if kind == 0xC0:
        return 0xC0, data1
    return None


def midi_name(kind, number):
    return {0x90: f"MIDI note {number}", 0xB0: f"MIDI control {number}", 0xC0: f"MIDI program {number}"}.get(kind, f"MIDI {kind:#x} {number}")


def action_for_midi(bindings, kind, number):
    for action, b in bindings.items():
        if b.get("kind") == "midi" and b.get("status") == kind and b.get("number") == number:
            return action
    return None


def action_for_key(bindings, key, mods):
    for action, b in bindings.items():
        if b.get("kind") == "key" and b.get("key") == key and b.get("mods", 0) == mods:
            return action
    return None


class _WinMidi:
    """Every MIDI input on Windows, opened with a callback (winmm)."""

    MIM_DATA = 0x3C3
    CALLBACK_FUNCTION = 0x30000

    class _Caps(ctypes.Structure):
        _fields_ = [("wMid", ctypes.c_ushort), ("wPid", ctypes.c_ushort), ("vDriverVersion", ctypes.c_uint),
                    ("szPname", ctypes.c_wchar * 32), ("dwSupport", ctypes.c_uint)]

    def __init__(self, on_message):
        self.winmm = ctypes.WinDLL("winmm")
        self.on_message = on_message
        proto = ctypes.WINFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t)
        self._callback = proto(self._receive)  # kept, or Windows calls freed memory
        self.handles = {}  # device name -> handle

    def names(self):
        out = []
        for index in range(self.winmm.midiInGetNumDevs()):
            caps = self._Caps()
            if self.winmm.midiInGetDevCapsW(index, ctypes.byref(caps), ctypes.sizeof(caps)) == 0:
                out.append(caps.szPname)
        return out

    def refresh(self):
        """Open inputs that appeared, forget ones that went (a pedal switched on or off)."""
        present = self.names()
        for name in [n for n in self.handles if n not in present]:
            self._close(name)
        for index, name in enumerate(present):
            if name in self.handles:
                continue
            handle = ctypes.c_void_p()
            if self.winmm.midiInOpen(ctypes.byref(handle), index, self._callback, 0, self.CALLBACK_FUNCTION) == 0:
                self.winmm.midiInStart(handle)
                self.handles[name] = handle
        return list(self.handles)

    def _receive(self, _handle, message, _instance, param1, _param2):
        if message == self.MIM_DATA:
            value = int(param1 or 0)
            self.on_message(value & 0xFF, (value >> 8) & 0x7F, (value >> 16) & 0x7F)

    def _close(self, name):
        handle = self.handles.pop(name, None)
        if handle is not None:
            self.winmm.midiInStop(handle)
            self.winmm.midiInClose(handle)

    def close(self):
        for name in list(self.handles):
            self._close(name)


class _MidoMidi:
    """MIDI inputs through mido, where it has a backend (Mac, Linux)."""

    def __init__(self, on_message):
        import mido
        mido.get_input_names()  # raises without a backend
        self.mido, self.on_message, self.ports = mido, on_message, {}

    def names(self):
        try:
            return list(self.mido.get_input_names())
        except Exception:
            return []

    def refresh(self):
        present = self.names()
        for name in [n for n in self.ports if n not in present]:
            self.ports.pop(name).close()
        for name in present:
            if name not in self.ports:
                try:
                    self.ports[name] = self.mido.open_input(name, callback=self._receive)
                except Exception:
                    pass
        return list(self.ports)

    def _receive(self, message):
        data = message.bytes()
        if data:
            self.on_message(data[0], data[1] if len(data) > 1 else 0, data[2] if len(data) > 2 else 0)

    def close(self):
        for port in self.ports.values():
            port.close()
        self.ports = {}


class _BluetoothMidi:
    """Bluetooth MIDI inputs on Windows (Windows.Devices.Midi), which winmm can't see. Windows' calls here are
    asynchronous, so they run on an asyncio loop of their own in a background thread; ``refresh`` only asks for a
    look and returns what is open so far. Inputs winmm already reads (a cable) are skipped so a press isn't doubled."""

    def __init__(self, on_message, skip_names=lambda: []):
        from winrt.windows.devices.enumeration import DeviceInformation  # raises when the packages are missing
        from winrt.windows.devices.midi import MidiInPort
        # Reading a press's bytes needs this projection. Loaded here, on the screen thread: loaded lazily inside the
        # first press, on Windows' own MIDI thread, it crashed the app (access violation while importing, owner's
        # log 17 Dec 2026: "reconnecting the foot pedal crashed SD").
        import winrt.windows.storage.streams  # noqa: F401
        import asyncio
        self.DeviceInformation, self.MidiInPort, self.asyncio = DeviceInformation, MidiInPort, asyncio
        self.on_message, self.skip_names = on_message, skip_names
        self.ports = {}  # device id -> (name, port, token)
        self._handler = self._receive  # one bound method kept alive for every port Windows calls back
        self.status = "looking for Bluetooth MIDI…"  # shown in Tools > Foot Pedals (owner, 29 Nov: "still not seeing it")
        self._busy = False
        self._busy_since = 0.0
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, name="bluetooth-midi", daemon=True).start()

    @staticmethod
    def is_bluetooth(device_id):
        return "BLE" in device_id.upper() or "BTH" in device_id.upper()

    WAIT = 8.0  # seconds one Windows call may take before it is given up and tried again next time

    def refresh(self):
        import time
        # A look that never came back (Windows can stall while a pedal is still connecting) no longer blocks every later
        # one: before, a pedal paired with SlowDreamer open was only found after a restart (owner, 29 Nov 2026).
        if self._busy and time.monotonic() - self._busy_since > 3 * self.WAIT:
            self._busy = False
        if not self._busy:
            self._busy, self._busy_since = True, time.monotonic()
            self.asyncio.run_coroutine_threadsafe(self._look(), self.loop)
        return [name for name, _port, _token in list(self.ports.values())]

    async def _look(self):
        try:
            found = await self.asyncio.wait_for(
                self._call(self.DeviceInformation.find_all_async_aqs_filter, self.MidiInPort.get_device_selector()), self.WAIT)
            present = {d.id: d.name for d in found}
            self.status = (f"Windows lists {len(present)} MIDI input(s): " + ", ".join(present.values()) if present else
                           "Windows lists no MIDI inputs (a pedal paired as a keyboard isn't one)")
            for device_id in [i for i in self.ports if i not in present]:
                self._close(device_id)
            skip = set(self.skip_names())
            for device_id, name in present.items():
                if device_id in self.ports or (name in skip and not self.is_bluetooth(device_id)):
                    continue
                try:
                    port = await self.asyncio.wait_for(self._call(self.MidiInPort.from_id_async, device_id), self.WAIT)
                except self.asyncio.TimeoutError:
                    port, self.status = None, f"{name} is still connecting…"
                except Exception as error:
                    port, self.status = None, f"couldn't open {name}: {error}"
                if port is None:
                    continue
                token = port.add_message_received(self._handler)
                self.ports[device_id] = (name, port, token)
        except Exception as error:
            self.status = f"Bluetooth MIDI error: {error}"
        finally:
            self._busy = False

    @staticmethod
    async def _call(function, *args):
        return await function(*args)

    def _receive(self, _port, args):
        try:
            data = bytes(args.message.raw_data)
        except Exception:
            return
        if data:
            self.on_message(data[0], data[1] if len(data) > 1 else 0, data[2] if len(data) > 2 else 0)

    def _close(self, device_id):
        entry = self.ports.pop(device_id, None)
        if entry is not None:
            _name, port, token = entry
            try:
                port.remove_message_received(token)
                port.close()
            except Exception:
                pass

    def close(self):
        for device_id in list(self.ports):
            self._close(device_id)
        self.loop.call_soon_threadsafe(self.loop.stop)


class Pedals(QObject):
    """MIDI pedal presses, as ``pressed(kind, number)`` in the Qt thread; the devices are looked for every few
    seconds so a pedal switched on later is found. ``devices`` lists the MIDI inputs open."""

    pressed = Signal(int, int)
    devicesChanged = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.devices = []
        self.midi = None
        self.bluetooth = None
        self.bluetooth_problem = "" if sys.platform == "win32" else "not needed here"
        self._lock = threading.Lock()
        self._last = (None, 0.0)
        self.timer = QTimer(self)
        self.timer.setInterval(3000)
        self.timer.timeout.connect(self.refresh)
        self._open_sources()

    def _open_sources(self):
        try:
            self.midi = _WinMidi(self._message) if sys.platform == "win32" else _MidoMidi(self._message)
        except Exception:
            self.midi = None  # no MIDI here: keyboard pedals still work
        if sys.platform == "win32" and not os.environ.get("SD_NO_BLUETOOTH_MIDI"):
            try:
                self.bluetooth = _BluetoothMidi(self._message, lambda: self.midi.names() if self.midi else [])
            except Exception as error:
                self.bluetooth = None  # older Windows or the packages missing: cables still work
                self.bluetooth_problem = f"Bluetooth MIDI can't be read on this computer ({error})"
        if self.midi is not None or self.bluetooth is not None:
            self.refresh()
            self.timer.start()
            if self.bluetooth is not None:
                QTimer.singleShot(800, self.refresh)  # the first Bluetooth look answers a moment later

    def look_again(self):
        """Tools > Foot Pedals > Look again: close every MIDI input and open them afresh, as restarting the program
        did (owner, 29 Nov 2026: "I restarted it and was able to connect the pedal")."""
        self.timer.stop()
        for source in (self.midi, self.bluetooth):
            if source is not None:
                try:
                    source.close()
                except Exception:
                    pass
        self.midi = self.bluetooth = None
        self._open_sources()

    def bluetooth_status(self):
        """One line on what Windows' Bluetooth MIDI side sees, for the Foot Pedals window."""
        if self.bluetooth is not None:
            return self.bluetooth.status
        return self.bluetooth_problem or "Bluetooth MIDI switched off"

    def _message(self, status, data1, data2):
        press = midi_press(status, data1, data2)
        if press is None:
            return
        import time
        now = time.monotonic()
        with self._lock:
            # The same press twice within 60 ms is one pedal heard by both ways in (no foot is that quick).
            if self._last[0] == press and now - self._last[1] < 0.06:
                return
            self._last = (press, now)
        self.pressed.emit(*press)  # a queued signal: safe from Windows' MIDI threads

    def refresh(self):
        found = []
        for source in (self.midi, self.bluetooth):
            if source is None:
                continue
            try:
                found += [name for name in source.refresh() if name not in found]
            except Exception:
                pass
        if found != self.devices:
            self.devices = found
            self.devicesChanged.emit(found)

    def close(self):
        self.timer.stop()
        for source in (self.midi, self.bluetooth):
            if source is not None:
                source.close()
