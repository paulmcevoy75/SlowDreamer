import ctypes
import logging
import os
import sys
import threading
import time
import weakref
import numpy as np
from src.features import kept as kept_stretches
import sounddevice as sd

log = logging.getLogger("slowdreamer")

# Output buffer lengths in seconds: longer survives busier computers.
LATENCY_LEVELS = (0.05, 0.1, 0.2)
STALL_SECONDS = 1.5
# How often Python hands over between threads. The sound callback makes dozens of small numpy calls a block, and
# after each one it waits up to this long for the screen's thread to hand back: at 2 ms that added up to 100-300 ms
# gaps while the score was busy with new notes (measured 14 Nov, sdtest t124: 17 gaps a minute); at 0.2 ms, none.
SWITCH_INTERVAL = 0.0002
MAX_RECONNECTS = 6  # about ten seconds of trying; the later tries use the plain sound path

# Every player with its own output (song windows, the metronome, the speaker-delay clicks). The sound library may only
# be restarted (a new speaker) once every one of them has let go: restarting it under a live stream freed memory the
# sound thread was still using, an access violation in the callback (owner's laptop, 7 Dec).
_players = weakref.WeakSet()


def register_player(player):
    """``player`` has ``let_go_of_output()`` (close its stream) and ``take_new_output()`` (open one again if it had
    one)."""
    _players.add(player)


def players():
    return list(_players)


def close_stream(stream, drain=True):
    """Stop and close ``stream``, each step tried on its own: when the speaker has vanished, stop() fails, and the
    close() after it was skipped, leaving the stream alive inside the sound library."""
    if stream is None:
        return
    try:
        stream.stop() if drain else stream.abort()
    except Exception:
        pass
    try:
        stream.close()
    except Exception as error:
        log.warning("Could not close an audio output: %s", error)


def _hands_free(name):
    from src.core.output_device import is_hands_free
    return is_hands_free(name)


def _stereo_sibling(devices, api_index, default):
    """When the default output is a Bluetooth device's phone-call side, the same device's stereo side if listed."""
    name = str(devices[default]["name"])
    if not _hands_free(name):
        return default
    inside = name[name.find("(") + 1:].split() if "(" in name else name.split()
    word = inside[0].lower() if inside else ""
    for device in devices:
        if (device["hostapi"] == api_index and device["max_output_channels"] > 0 and word
                and word in str(device["name"]).lower() and not _hands_free(device["name"])):
            log.info("Not playing into %s: using %s", name, device["name"])
            return device["index"]
    return default


def open_output_stream(sample_rate, callback, finished_callback, latency, plain_first=False):
    """Open audio output, preferring the low-latency WASAPI path on Windows; ``plain_first`` tries the ordinary path
    first (after the WASAPI one dropped: another program, such as a browser playing YouTube, can change the speaker's
    settings under it)."""
    attempts = []
    try:
        devices = None
        for index, api in enumerate(sd.query_hostapis()):
            if "WASAPI" in api["name"] and api["default_output_device"] >= 0:
                device = api["default_output_device"]
                try:
                    devices = devices or sd.query_devices()
                    device = _stereo_sibling(devices, index, device)
                except Exception as error:
                    log.warning("Could not check the output's name: %s", error)
                attempts.append({
                    "device": device,
                    "extra_settings": sd.WasapiSettings(auto_convert=True),
                })
    except Exception as error:
        log.warning("Could not list audio systems: %s", error)
    if plain_first:
        attempts.insert(0, {})
    else:
        attempts.append({})
    last_error = None
    # Two channels, the same sound in each (the callback copies it): a one-channel stream was sometimes played on the
    # left speaker only (owner, 19 Nov: "sounds like it's only playing one channel"). One channel is the fallback.
    for channels in (2, 1):
        for options in attempts:
            try:
                stream = sd.OutputStream(
                    samplerate=sample_rate, channels=channels, blocksize=1024, latency=latency,
                    callback=callback, finished_callback=finished_callback, **options,
                )
                stream.start()
                return stream
            except Exception as error:
                log.warning("Could not open audio output %s (%d channels): %s", options.get("device", "default"), channels, error)
                last_error = error
    raise last_error


class PhaseVocoder:
    """Streaming phase vocoder: the stretch rate may change between blocks.

    Each output block of ``hop`` samples is synthesised from two analysis
    frames ``hop`` apart, so speed changes take effect on the next block
    instead of after re-rendering the whole track. At rate 1.0 it reconstructs
    the input exactly.
    """

    def __init__(self, n_fft=2048, hop=512):
        self.n_fft = n_fft
        self.hop = hop
        self.window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n_fft) / n_fft)).astype(np.float32)
        self.omega = 2 * np.pi * hop * np.arange(n_fft // 2 + 1) / n_fft
        # Hann analysis x synthesis windows at 75% overlap sum to 1.5.
        self.norm = hop / float(np.sum(self.window ** 2))
        self.reset(0.0)

    def reset(self, position):
        self.position = float(position)
        self.phase = None
        self.ola = np.zeros(self.n_fft, dtype=np.float32)

    def restart_phase(self, position):
        """Jump (e.g. a loop wrap) while letting already-synthesised tails fade out."""
        self.position = float(position)
        self.phase = None

    def _spectrum(self, source, start):
        n = self.n_fft
        if 0 <= start and start + n <= len(source):
            segment = np.asarray(source[start:start + n])  # a plain array: no subclass work in the sound thread
        else:
            segment = np.zeros(n, dtype=np.float32)
            lo, hi = max(0, start), min(len(source), start + n)
            if hi > lo:
                segment[lo - start:hi - start] = source[lo:hi]
        return np.fft.rfft(segment * self.window)

    def next_block(self, source, rate):
        start = int(self.position)
        a = self._spectrum(source, start)
        b = self._spectrum(source, start + self.hop)
        if self.phase is None:
            self.phase = np.angle(a)
        frame = np.fft.irfft(np.abs(a) * np.exp(1j * self.phase), self.n_fft).astype(np.float32)
        delta = np.angle(b) - np.angle(a) - self.omega
        delta -= 2 * np.pi * np.round(delta / (2 * np.pi))
        self.phase = self.phase + self.omega + delta
        self.ola += frame * self.window
        block = self.ola[:self.hop] * self.norm
        self.ola[:-self.hop] = self.ola[self.hop:]
        self.ola[-self.hop:] = 0.0
        self.position += self.hop * rate
        return block


class StemMix:
    """Looks like one audio array, but mixes the separated instruments on demand."""

    def __init__(self, stems):
        self.stems = stems
        self.length = min(len(stem) for stem in stems.values())
        self.gains = {name: 1.0 for name in stems}
        self.kept = None  # kept.to_samples: stretches where the untouched recording plays (owner, 9 Dec 2026)
        self.original_key = None
        self.fade = 1.0

    def __len__(self):
        return self.length

    def _sum(self, key, skip=None):
        total = None
        for name, stem in self.stems.items():
            gain = self.gains.get(name, 0.0)
            if gain > 0.0 and name != skip:
                part = np.asarray(stem[key]) * gain
                total = part if total is None else total + part
        if total is None:
            return np.zeros_like(np.asarray(next(iter(self.stems.values()))[key]))
        return total

    def __getitem__(self, key):
        if self.kept is None or not isinstance(key, slice) or self.original_key not in self.stems:
            return self._sum(key)
        music = self._sum(key, skip=AudioEngine.SCORE)
        w = kept_stretches.weight(key.start or 0, len(music), self.kept, self.fade)
        if w is not None:
            original = np.asarray(self.stems[self.original_key][key])[:len(music)] * self.gains.get(kept_stretches.KEPT, 1.0)
            if len(original) < len(music):
                original = np.concatenate([original, np.zeros(len(music) - len(original), original.dtype)])
            music = music + w * (original - music)
        score = self.stems.get(AudioEngine.SCORE)
        gain = self.gains.get(AudioEngine.SCORE, 0.0)
        if score is not None and gain > 0.0:
            music = music + np.asarray(score[key])[:len(music)] * gain
        return music


def _click_sound(frequency, sample_rate=44100, length=0.065):
    """A click with a little body: longer and fuller than before, as Bluetooth speakers turned the short one right
    down (owner, 25 Nov: "Metronome volume seems very low on bluetooth speaker")."""
    t = np.arange(int(sample_rate * length)) / sample_rate
    tone = np.sin(2 * np.pi * frequency * t) + 0.5 * np.sin(2 * np.pi * frequency / 2 * t)
    sound = np.tanh(2.0 * tone * np.exp(-t * 45)) * 0.9
    return sound.astype(np.float32)


def click_low(sample_rate):
    return _click_sound(1000.0, sample_rate)


def click_high(sample_rate):
    return _click_sound(1800.0, sample_rate)


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                ("available", ctypes.c_ulonglong), ("page_total", ctypes.c_ulonglong),
                ("page_available", ctypes.c_ulonglong), ("virtual_total", ctypes.c_ulonglong),
                ("virtual_available", ctypes.c_ulonglong), ("extended", ctypes.c_ulonglong)]


def free_memory_bytes():
    """Physical memory free now, or None if it can't be told."""
    try:
        if sys.platform == "win32":
            status = _MemoryStatus()
            status.length = ctypes.sizeof(_MemoryStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.available)
            return None
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except Exception:
        return None


MEMORY_SHARE = 0.25  # one track (or part) is kept in memory only while it needs under this share of what's free


class InMemory(np.ndarray):
    """A track copied into memory that still knows the file it came from (``filename``, as np.memmap has): the window
    hands that file to the note finder and the splitter."""

    def __array_finalize__(self, source):
        self.filename = getattr(source, "filename", None)


def in_memory(array, free=None):
    """A copy of a disk-mapped track in memory, or None (not mapped, or more than can be spared). Copied a piece at a
    time so the sound thread keeps its turns. Reading from the mapped file in the sound callback made it wait for the
    disk whenever Windows had pushed the track out of memory (8 GB laptop, a split running): gaps (owner, 8 Dec)."""
    if not isinstance(array, np.memmap):
        return None
    free = free_memory_bytes() if free is None else free
    if free is None or array.nbytes > free * MEMORY_SHARE:
        return None
    out = np.empty(array.shape, dtype=np.float32)
    step = 1 << 20
    for start in range(0, len(array), step):
        out[start:start + step] = array[start:start + step]
    out = out.view(InMemory)
    out.filename = array.filename
    return out


class AudioEngine:
    """Plays mono audio with immediate speed/pitch changes, trim, and loops."""

    def __init__(self):
        self.sample_rate = 44100
        self.original = None
        self.speed = 1.0
        self.pitch_semitones = 0.0
        self.loops = 0  # times the loop has gone round (the Trainer counts repeats by it)
        self.on_loop = None  # called in the sound thread as the loop starts again: (speed or None, semitones or None)
        self.playing = False
        self.stream = None
        self.lock = threading.Lock()
        self.loop_start = None
        self.loop_end = None
        self.trim_start = 0.0
        self.trim_end = None
        self.on_state = None
        self.latency_level = 0
        self.extra_delay = 0.0  # seconds: the speaker's own delay beyond the sound card's (Bluetooth), measured in Settings
        self.underflows = 0
        self._callbacks = 0
        self._last_callbacks = 0
        self._last_progress = time.monotonic()
        self._reconnects = 0
        self._callback_errors = 0
        self._mix = None
        self._kept = None  # (kept.to_samples, original key): stretches where the untouched recording plays
        self._clicks = None
        self._click_tail = np.zeros(0, dtype=np.float32)
        # _click_high is the accented click (beat 1), _click_low the others. Swapped (owner, 19 Nov: the plain beats
        # sounded accented): beat 1 is now the lower 1000 Hz click, the others the higher 1800 Hz.
        # Swapped back (owner, 22 Nov): beat 1 is the higher click, 1800 Hz, the others 1000 Hz.
        self._click_low = click_low(44100)
        self._click_high = click_high(44100)
        self._duration = 0.0
        self._vocoder = PhaseVocoder()
        self._buffer = np.zeros(0, dtype=np.float32)
        self._read = 0.0
        self._audible = 0.0
        self._ending = False
        self._lead = 0  # count-in: samples of clicks still to sound before the music starts
        self._count_clicks = []  # (sample within the lead, accented)
        self._count_done = 0
        self._count_tail = np.zeros(0, dtype=np.float32)
        self._was_playing = False
        self.keep_in_memory = True  # tests that count disk reads switch it off
        register_player(self)

    def let_go_of_output(self):
        """Close the sound before the sound library restarts (a new speaker); ``take_new_output`` reopens it."""
        self._was_playing = self.playing
        had = self.stream is not None
        self.stop()
        return had

    def take_new_output(self):
        self._open_stream()
        self._last_progress = time.monotonic()
        self.playing = self._was_playing

    def _settle_in_memory(self):
        """Move the playing track (and its split parts) from the disk-mapped files into memory, on a thread."""
        if not self.keep_in_memory:
            return
        original, mix = self.original, self._mix

        def work():
            try:
                copy = in_memory(original) if original is not None else None
                if copy is not None:
                    with self.lock:
                        if self.original is original:
                            self.original = copy
                if mix is not None:
                    for name, stem in list(mix.stems.items()):
                        copy = in_memory(stem)
                        if copy is None:
                            continue
                        with self.lock:
                            if self._mix is not mix:
                                return
                            mix.stems[name] = copy
            except Exception as error:
                log.warning("Could not keep the track in memory: %s", error)

        threading.Thread(target=work, name="track-into-memory", daemon=True).start()

    def count_in(self, clicks, lead):
        """Before the music, ``lead`` seconds of count-in, a click at each of ``clicks`` [(seconds, accented)]."""
        with self.lock:
            self._lead = max(0, int(round(lead * self.sample_rate)))
            self._count_clicks = sorted((int(round(t * self.sample_rate)), bool(a)) for t, a in clicks)
            self._count_done = 0
            self._count_tail = np.zeros(0, dtype=np.float32)

    @property
    def counting_in(self):
        return self.playing and self._lead > 0

    def load_samples(self, samples):
        """Install decoded mono float32 audio at ``sample_rate``."""
        self.pause()
        with self.lock:
            self.original = np.asanyarray(samples, dtype=np.float32)
            self._duration = len(self.original) / self.sample_rate
            self.trim_start = 0.0
            self.trim_end = None
            self.loop_start = None
            self.loop_end = None
            self._mix = None
            self._kept = None
            self._clicks = None
            self._reset_to(0.0)
        self._settle_in_memory()

    def set_stems(self, stems):
        """Play from separated instruments (a dict of arrays), or None for the original."""
        with self.lock:
            self._mix = self._with_kept(StemMix(stems)) if stems else None
        self._settle_in_memory()

    def set_kept(self, spans, original_key):
        """Stretches (seconds) where the untouched recording (the mix's ``original_key`` part) plays instead of the
        parts, crossfaded; None or [] for none."""
        with self.lock:
            self._kept = (kept_stretches.to_samples(spans, self.sample_rate), original_key) if spans else None
            if self._mix is not None:
                self._with_kept(self._mix)

    def _with_kept(self, mix):
        kept = getattr(self, "_kept", None)
        mix.kept, mix.original_key = kept if kept else (None, None)
        mix.fade = kept_stretches.FADE_SECONDS * self.sample_rate
        return mix

    SCORE = "score notes"  # the mixer's Score notes: the score played back (owner, 17 Nov)

    def set_score(self, sound, original_key):
        """Add the score's sound to the mix (``sound`` an array as long as the track), or take it out (None).
        A track that isn't split plays from a mix of the original and the score while the score is in."""
        with self.lock:
            mix = self._mix
            if sound is None:
                if mix is not None and self.SCORE in mix.stems:
                    stems = {k: v for k, v in mix.stems.items() if k != self.SCORE}
                    if set(stems) == {original_key}:
                        self._mix = None  # back to the original on its own
                    else:
                        gains = mix.gains
                        self._mix = self._with_kept(StemMix(stems))
                        self._mix.gains = gains
                return
            if self.original is None:
                return
            sound = np.asarray(sound, dtype=np.float32)
            if len(sound) < len(self.original):
                sound = np.concatenate([sound, np.zeros(len(self.original) - len(sound), np.float32)])
            stems = dict(mix.stems) if mix is not None else {original_key: self.original}
            gains = dict(mix.gains) if mix is not None else {original_key: 1.0}
            stems[self.SCORE] = sound[:len(self.original)]
            self._mix = self._with_kept(StemMix(stems))
            self._mix.gains = gains
        self._settle_in_memory()

    def score_sound(self):
        """The synth's sound while it's in the mix (mono, the length of the track), or None."""
        mix = self._mix
        return mix.stems.get(self.SCORE) if mix is not None else None

    def set_stem_gains(self, gains):
        mix = self._mix
        if mix is not None:
            mix.gains = dict(gains)

    @property
    def playing_stems(self):
        return self._mix is not None

    def set_clicks(self, beats, bars=()):
        """Sound a click on each beat, higher on those listed in ``bars``; None stops it."""
        with self.lock:
            if beats is None or len(beats) == 0:
                self._clicks = None
            else:
                times = np.asarray(beats, dtype=np.float64) * self.sample_rate
                # Which beats start a bar, looked up instantly in the sound callback (searching a
                # long list there took long enough to make the music skip).
                downbeat = np.zeros(len(times), dtype=bool)
                marked = [i for i in (bars or ()) if 0 <= i < len(times)]
                downbeat[marked] = True
                self._clicks = (times, downbeat)
            self._click_tail = np.zeros(0, dtype=np.float32)

    def click_times(self):
        """The click as it plays now, for Export: (beat times in seconds, which start a bar), or None while it's off."""
        clicks = self._clicks
        return None if clicks is None else (clicks[0] / self.sample_rate, clicks[1].copy())

    def _add_clicks(self, out, count, start_sample):
        tail = self._click_tail
        if tail.size:
            used = min(tail.size, count)
            out[:used] += tail[:used]
            self._click_tail = tail[used:]
        if self._clicks is None:
            return
        times, downbeat = self._clicks
        stop_sample = start_sample + count * self.speed
        first, last = np.searchsorted(times, [start_sample, stop_sample])
        for index in range(first, last):
            sound = self._click_high if downbeat[index] else self._click_low
            offset = int((times[index] - start_sample) / self.speed)
            used = min(sound.size, count - offset)
            out[offset:offset + used] += sound[:used]
            if used < sound.size:
                self._click_tail = sound[used:]

    def release(self):
        """Drop the samples to save memory; ``restore`` puts them back in place."""
        self.pause()
        with self.lock:
            self.original = None

    def restore(self, samples):
        with self.lock:
            self.original = np.asanyarray(samples, dtype=np.float32)
            self._reset_to(self._audible)
        self._settle_in_memory()

    @property
    def loaded(self):
        return self.original is not None

    def play(self):
        if self.original is None:
            return
        if self.stream is not None and not self._stream_alive():
            # A connection that stopped on its own (the sound device changed) is opened afresh, not reused (owner,
            # 25 Nov: "the audio from the trainer cut out and would not come back on").
            self.stop()
        if self.stream is None:
            self._open_stream()
        self._last_progress = time.monotonic()
        with self.lock:
            lo, hi = self._range_samples()
            if self._ending or not lo <= self._audible < hi:
                self._reset_to(lo)
        self.playing = True

    def _open_stream(self, plain_first=False):
        self.stream = open_output_stream(
            self.sample_rate, self._callback, self._stream_finished, LATENCY_LEVELS[self.latency_level], plain_first,
        )
        self._last_callbacks = self._callbacks

    def _stream_alive(self):
        try:
            return bool(self.stream.active)
        except Exception:
            return False

    def _stream_finished(self):
        log.info("Audio stream finished")

    def set_latency_level(self, level):
        """Change the output buffer; a playing stream is reopened at the same position."""
        level = max(0, min(len(LATENCY_LEVELS) - 1, level))
        if level == self.latency_level:
            return
        self.latency_level = level
        if self.stream is not None:
            self._reconnect()

    def _reconnect(self):
        was_playing = self.playing
        self.stop()
        self._open_stream(plain_first=self._reconnects >= 2)
        self._last_progress = time.monotonic()
        self.playing = was_playing

    def check_health(self):
        """Notice a stream that stopped while playing, and reconnect it.

        Returns "reconnected" or "failed" when something happened, else None.
        """
        if not self.playing or self.stream is None:
            self._reconnects = 0
            return None
        now = time.monotonic()
        if self._callbacks != self._last_callbacks and self._callback_errors == 0:
            self._last_callbacks = self._callbacks
            self._last_progress = now
            return None
        if now - self._last_progress < STALL_SECONDS:
            return None
        log.warning("Audio stalled at %.2fs (errors=%d, attempt %d)",
                    self.position_seconds, self._callback_errors, self._reconnects + 1)
        self._callback_errors = 0
        self._reconnects += 1
        if self._reconnects > MAX_RECONNECTS:
            self.stop()  # the dead connection goes, so Play opens a new one
            self._reconnects = 0
            return "failed"
        try:
            self._reconnect()
        except Exception as error:
            log.error("Could not reconnect audio: %s", error)
            if self._reconnects < MAX_RECONNECTS:
                self.playing = True  # try again at the next check
                self._last_progress = now
                return None
            self.stop()
            self._reconnects = 0
            return "failed"
        return "reconnected"

    def pause(self):
        self.playing = False
        self._lead = 0  # a count-in stopped part way is counted again next time

    def stop(self):
        self.playing = False
        stream, self.stream = self.stream, None
        close_stream(stream)

    def seek(self, seconds: float):
        with self.lock:
            target = max(self.trim_start, min(seconds, self._trim_end_seconds()))
            if self.loop_start is not None and self.loop_end is not None:
                if target < self.loop_start or target >= self.loop_end:
                    target = self.loop_start
            if self.playing and self.original is not None:
                # What was playing fades into the new place over a hundredth of a second (owner, 5 Dec: a selection
                # made while playing dipped the volume, about 6 dB, and sometimes clicked).
                self._jump(target * self.sample_rate)
                self._audible = target * self.sample_rate
                self._ending = False
            else:
                self._reset_to(target * self.sample_rate)

    def set_speed(self, speed: float):
        with self.lock:
            self.speed = max(0.05, min(3.0, float(speed)))

    def set_pitch(self, semitones: float):
        with self.lock:
            self.pitch_semitones = float(semitones)

    def set_loop(self, start, end):
        with self.lock:
            self.loop_start = start
            self.loop_end = end

    def set_trim(self, start, end):
        with self.lock:
            duration = self.duration_seconds
            self.trim_start = max(0.0, min(float(start or 0.0), duration))
            self.trim_end = duration if end is None else max(self.trim_start, min(float(end), duration))
            lo, hi = self._range_samples()
            if not lo <= self._audible <= hi:
                self._reset_to(lo)

    @property
    def duration_seconds(self) -> float:
        return self._duration

    @property
    def position_seconds(self) -> float:
        return self._audible / self.sample_rate

    @property
    def heard_seconds(self) -> float:
        """Where the music coming out of the speakers is: the sound card's buffer holds what's about to be heard."""
        try:
            delay = float(self.stream.latency) if self.stream is not None else 0.0
        except Exception:
            delay = 0.0
        return max(0.0, self.position_seconds - (delay + self.extra_delay) * self.speed)

    def _trim_end_seconds(self):
        return self.trim_end if self.trim_end is not None else self.duration_seconds

    def _range_samples(self):
        return self.trim_start * self.sample_rate, self._trim_end_seconds() * self.sample_rate

    def _loop_samples(self):
        if self.loop_start is None or self.loop_end is None:
            return None
        lo, hi = self._range_samples()
        start, end = self.loop_start * self.sample_rate, self.loop_end * self.sample_rate
        return (start, end) if lo <= start < end <= hi else None

    def _reset_to(self, sample):
        """Restart synthesis at a source sample. Call with the lock held."""
        self._vocoder.reset(sample)
        self._buffer = np.zeros(0, dtype=np.float32)
        self._read = 0.0
        self._audible = float(sample)
        self._ending = False

    def _jump(self, to_sample, rate=None):
        """Carry on from ``to_sample`` with no dip and no click. Call with the lock held.

        Starting the stretcher afresh there let the old sound's tail overlap the new sound with unrelated phases, which
        partly cancelled: about 5 dB quieter for a moment at every selection made while playing, with a click (owner,
        5 Dec). Now it just reads on from the new place, keeping its running phase: each frequency carries on smoothly
        while the old sound hands over to the new across the stretcher's own overlap (about 50 ms).
        """
        self._vocoder.position = float(to_sample)

    def _finish(self):
        self.playing = False
        self._ending = True
        if self.on_state:
            self.on_state(True)

    def _callback(self, outdata, frames, time_info, status):
        self._callbacks += 1
        if status and status.output_underflow:
            self.underflows += 1
        try:
            self._fill(outdata, frames)
            if outdata.shape[1] > 1:
                outdata[:, 1:] = outdata[:, :1]  # the same sound on both speakers
        except Exception:
            # An exception here would silently end the stream; record it instead.
            self._callback_errors += 1
            log.exception("Audio callback failed at %.2fs", self.position_seconds)
            outdata.fill(0)

    def _count(self, out, frames):
        """The count-in's clicks over silence; how many frames it took."""
        used = min(frames, self._lead)
        out[:used] = 0
        tail = self._count_tail
        if tail.size:
            n = min(tail.size, used)
            out[:n] += tail[:n]
            self._count_tail = tail[n:]
        for at, accented in self._count_clicks:
            offset = at - self._count_done
            if not 0 <= offset < used:
                continue
            sound = self._click_high if accented else self._click_low
            n = min(sound.size, used - offset)
            out[offset:offset + n] += sound[:n]
            if n < sound.size:
                self._count_tail = sound[n:]
        self._count_done += used
        self._lead -= used
        if self._lead <= 0:
            self._count_tail = np.zeros(0, dtype=np.float32)  # counting stops when the music starts
        return used

    def _fill(self, outdata, frames):
        with self.lock:
            out = outdata[:, 0]
            if not self.playing or self.original is None:
                outdata.fill(0)
                return
            if self._lead > 0:
                used = self._count(out, frames)
                if used >= frames:
                    return
                out = out[used:]
                frames -= used
            pitch_factor = 2.0 ** (self.pitch_semitones / 12.0)
            rate = self.speed / pitch_factor
            loop = self._loop_samples()
            _lo, hi = self._range_samples()
            # Synthesise stretched audio, then resample it by the pitch factor.
            needed = self._read + frames * pitch_factor + 2
            while len(self._buffer) < needed and not self._ending:
                if loop and self._vocoder.position >= loop[1]:
                    self._jump(loop[0], rate)
                    self.loops += 1
                    # The Trainer's next tempo and key go in right as the loop starts again (owner, 22 Nov: the new
                    # key came in late), not when the screen next notices.
                    change = self.on_loop() if self.on_loop is not None else None
                    if change:
                        speed, semitones = change
                        if speed is not None:
                            self.speed = max(0.05, min(3.0, float(speed)))
                        if semitones is not None:
                            self.pitch_semitones = float(semitones)
                        pitch_factor = 2.0 ** (self.pitch_semitones / 12.0)
                        rate = self.speed / pitch_factor
                        needed = self._read + frames * pitch_factor + 2
                elif not loop and self._vocoder.position >= hi:
                    self._ending = True
                    break
                block = self._vocoder.next_block(self._mix if self._mix is not None else self.original, rate)
                self._buffer = np.concatenate((self._buffer, block))
            available = int((len(self._buffer) - 1 - self._read) / pitch_factor)
            count = max(0, min(frames, available))
            if count:
                positions = self._read + np.arange(count) * pitch_factor
                indices = positions.astype(np.int64)
                fractions = (positions - indices).astype(np.float32)
                out[:count] = self._buffer[indices] * (1.0 - fractions) + self._buffer[indices + 1] * fractions
                self._read += count * pitch_factor
                consumed = int(self._read)
                self._buffer = self._buffer[consumed:]
                self._read -= consumed
                if self._clicks is not None or self._click_tail.size:
                    self._add_clicks(out, count, self._audible)
                level = np.abs(out[:count])
                if float(level.max()) > 0.95:
                    # Loud peaks are rounded off rather than overloading the sound card, which crackles.
                    over = level > 0.95
                    out[:count][over] = np.sign(out[:count][over]) * (0.95 + 0.05 * np.tanh((level[over] - 0.95) / 0.05))  # clicks on loud music too
                self._audible += count * self.speed
                if loop and self._audible >= loop[1]:
                    self._audible = loop[0] + (self._audible - loop[1])
                self._audible = min(self._audible, hi)
            if count < frames:
                out[count:] = 0
                if self._ending:
                    self._finish()
