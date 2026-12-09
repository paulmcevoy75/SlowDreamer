"""Microtonal mode (owner, 17 Nov): the pitch you hear, moment by moment, for anything: voice, speech, bird song,
microtonal music, melisma. No note model and no AI: the YIN method (de Cheveigné and Kawahara, 2002), which finds
how often the wave repeats itself. No Qt here; it runs in a worker process.

``track_pitch`` gives the line; ``quarter_tone_notes`` rounds it into notes a quarter tone apart; ``pitch_xml``
writes those as MusicXML with quarter-tone accidentals."""

import math

import numpy as np

HOP = 256  # 5.8 ms at 44.1 kHz: a fast trill or a bird's sweep still shows its shape
WINDOW = 768  # samples compared each time: down to 57 Hz (a low voice) at 44.1 kHz
CLEAR = 0.2  # how unlike itself the wave may be and still have a pitch (0: a pure tone)


def _frames(samples, start, count, length):
    return np.lib.stride_tricks.as_strided(samples[start:], shape=(count, length),
                                           strides=(samples.strides[0] * HOP, samples.strides[0]), writeable=False)


def track_pitch(samples, sample_rate, low_hz=55.0, high_hz=11000.0, report=None):
    """The pitch moment by moment: (times, midi with NaN where there's none, clarity 0-1, level in dB)."""
    samples = np.asarray(samples, dtype=np.float32)
    window = WINDOW
    length = 2 * window
    padded = np.concatenate([np.zeros(window, np.float32), samples, np.zeros(length, np.float32)])
    count = max(0, 1 + (len(padded) - length) // HOP)
    shortest = max(2, int(sample_rate / high_hz))
    longest = min(window - 1, int(math.ceil(sample_rate / low_hz)))
    size = 3 * window  # room for every lag without wrapping round
    midi = np.full(count, np.nan, np.float32)
    clarity = np.zeros(count, np.float32)
    level = np.full(count, -120.0, np.float32)
    lags = np.arange(window + 1)
    step = 2048
    for first in range(0, count, step):
        n = min(step, count - first)
        frames = _frames(padded, first * HOP, n, length).astype(np.float64)
        frames = frames - frames.mean(axis=1, keepdims=True)
        spectrum = np.fft.rfft(frames, size)
        head = np.fft.rfft(frames[:, :window], size)
        r = np.fft.irfft(spectrum * np.conj(head), size)[:, :window + 1]
        energy = np.concatenate([np.zeros((n, 1)), np.cumsum(frames ** 2, axis=1)], axis=1)
        e0 = energy[:, window:window + 1]
        e_lag = energy[:, lags + window] - energy[:, lags]
        d = np.maximum(e0 + e_lag - 2 * r, 0.0)
        running = np.cumsum(d[:, 1:], axis=1)
        cmnd = np.ones_like(d)
        cmnd[:, 1:] = d[:, 1:] * lags[1:] / np.maximum(running, 1e-12)
        span = cmnd[:, shortest:longest + 1]
        # The first dip under the threshold (its lowest point), else the deepest dip anywhere.
        dip = (span[:, 1:-1] < span[:, :-2]) & (span[:, 1:-1] <= span[:, 2:]) & (span[:, 1:-1] < CLEAR)
        has = dip.any(axis=1)
        pick = np.where(has, dip.argmax(axis=1) + 1, span.argmin(axis=1))
        pick = np.clip(pick, 1, span.shape[1] - 2)
        rows = np.arange(n)
        a, b, c = span[rows, pick - 1], span[rows, pick], span[rows, pick + 1]
        bend = a - 2 * b + c
        offset = np.where(np.abs(bend) > 1e-12, 0.5 * (a - c) / np.where(np.abs(bend) > 1e-12, bend, 1.0), 0.0)
        lag = shortest + pick + np.clip(offset, -0.5, 0.5)
        hz = sample_rate / lag
        midi[first:first + n] = 69 + 12 * np.log2(hz / 440.0)
        clarity[first:first + n] = np.clip(1.0 - b, 0, 1)
        level[first:first + n] = 10 * np.log10(e0[:, 0] / window + 1e-12)
        if report:
            report(min(1.0, (first + n) / count))
    loud = level > max(-60.0, float(np.percentile(level, 99)) - 45.0)
    voiced = loud & (clarity > 1 - 2 * CLEAR)
    midi[~voiced] = np.nan
    midi = _tidy(midi)
    times = np.arange(count) * HOP / sample_rate
    return times, midi, clarity, level


def _tidy(midi, shortest=5):
    """Clean the line: a one-moment slip goes (median of three); a short jump far from the line around it (a wrong
    octave or a bit of the accompaniment, under ~45 ms) goes; stretches shorter than ~30 ms are dropped."""
    from scipy.ndimage import median_filter
    out = midi.copy()
    voiced = ~np.isnan(out)
    if voiced.sum() >= 3:
        index = np.arange(len(out))
        filled = np.interp(index, index[voiced], out[voiced])
        out = np.where(voiced, median_filter(filled, size=3, mode="nearest"), np.nan)
        around = median_filter(filled, size=15, mode="nearest")
        out[voiced & (np.abs(filled - around) > 5)] = np.nan
    voiced = ~np.isnan(out)
    edges = np.flatnonzero(np.diff(np.concatenate([[0], voiced.astype(np.int8), [0]])))
    for start, end in zip(edges[::2], edges[1::2]):
        if end - start < shortest:
            out[start:end] = np.nan
    return out


def written_shift(midi):
    """Octaves to write a line down so it sits on the staff: bird song two octaves (15mb), very high one (8vb)."""
    voiced = midi[~np.isnan(midi)] if len(midi) else midi
    if not len(voiced):
        return 0
    middle = float(np.median(voiced))
    return 24 if middle > 90 else 12 if middle > 82 else 0


def quarter_tone_notes(times, midi, shortest=0.05, hold=0.32):
    """The line rounded into notes a quarter tone apart: [(start, end, pitch in half-semitone steps as a float)].
    A note lasts while the line stays within ``hold`` semitones of it; a blip shorter than ``shortest`` joins its
    neighbour; a glide becomes the run of quarter tones it passes through."""
    notes = []
    current = None
    hop = float(times[1] - times[0]) if len(times) > 1 else HOP / 44100
    for t, m in zip(times, midi):
        if np.isnan(m):
            if current is not None:
                notes.append(current)
                current = None
            continue
        if current is not None and abs(m - current[2]) <= hold and t - current[1] <= 2.5 * hop:
            current[1] = t + hop
            current[3].append(m)
            continue
        if current is not None:
            notes.append(current)
        current = [t, t + hop, round(m * 2) / 2, [m]]
    if current is not None:
        notes.append(current)
    # Settle each note on the quarter tone nearest its middle, then fold blips into a touching neighbour.
    settled = [[s, e, round(float(np.median(v)) * 2) / 2, float(np.median(v))] for s, e, _p, v in notes]
    merged = []
    for note in settled:
        if merged and note[0] - merged[-1][1] < 0.02 and (note[1] - note[0] < shortest or merged[-1][2] == note[2]):
            merged[-1][1] = note[1]
            continue
        if merged and merged[-1][1] - merged[-1][0] < shortest and note[0] - merged[-1][1] < 0.02:
            merged[-1] = [merged[-1][0], note[1], note[2], note[3]]
            continue
        merged.append(note)
    return [(s, e, p, m) for s, e, p, m in merged if e - s >= shortest]


def speech_notes(times, midi, level, onsets=None):
    """Speech (owner, 17 Nov): one note a syllable at the syllable's middle pitch, instead of following every glide,
    in ``quarter_tone_notes``' shape (start, end, nearest quarter tone, actual) so ``round_notes`` and the export
    take them as they are. Syllables as Hip hop mode finds them (``syllable_notes``)."""
    spans = syllable_notes(times, midi, level, onsets=onsets, exact=True)
    # A held vowel struck again on the same pitch (or cut by a flicker) stays one note: touching pieces under half a
    # semitone apart are joined, at their length-weighted pitch.
    joined = []  # [start, end, pitch, weight]
    for s, e, m in spans:
        if joined and s - joined[-1][1] < 0.05 and abs(m - joined[-1][2]) < 0.5:
            last = joined[-1]
            weight = last[3] + (e - s)
            last[1], last[2], last[3] = e, (last[2] * last[3] + m * (e - s)) / weight, weight
        else:
            joined.append([s, e, m, e - s])
    return [(s, e, round(m * 2) / 2, m) for s, e, m, _w in joined]


def round_notes(notes, step):
    """Notes from ``quarter_tone_notes`` rounded to ``step`` (0.5 quarter tones, 1.0 semitones), joining repeats."""
    if step == 0.5:
        return list(notes)
    out = []
    for s, e, _p, m in notes:
        p = float(round(m))
        if out and out[-1][2] == p and s - out[-1][1] < 0.02:
            out[-1] = (out[-1][0], e, p, out[-1][3])
        else:
            out.append((s, e, p, m))
    return out


# Spelled with sharps: letter, then how far up from it in semitones (quarter tones as .5).
_LETTERS = ((0, "C"), (2, "D"), (4, "E"), (5, "F"), (7, "G"), (9, "A"), (11, "B"))
QUARTER_ACCIDENTALS = {0.5: "quarter-sharp", 1.0: "sharp", 1.5: "three-quarters-sharp",
                       -0.5: "quarter-flat", -1.0: "flat", -1.5: "three-quarters-flat"}

# How microtonal music is written (owner, 17 Nov: "research how classical microtonal music is notated"):
#   stein   Stein-Zimmermann quarter-tone sharps and flats, the usual in Western scores (Gould, Behind Bars):
#           sharps going up, flats coming down.
#   arabic  Arabic maqam accidentals; a quarter tone is written as the half-flat of the note above (E half-flat,
#           B half-flat) where that's a natural, as maqam music is.
#   cents   the nearest semitone with how many cents off it's played written above (spectral and just-intonation scores).
#   plain   semitones, sharps going up and flats coming down.
STYLES = ("stein", "arabic", "plain", "cents")
_NATURAL_AT = {semis: name for semis, name in _LETTERS}


def _spelled(pitch, flats):
    """(letter, octave, alter) with the letter at or below (sharps) or at or above (flats) the pitch."""
    base = math.floor(pitch + 1e-9) if not flats else math.ceil(pitch - 1e-9)
    while base % 12 not in _NATURAL_AT:
        base += 1 if flats else -1
    return _NATURAL_AT[base % 12], base // 12 - 1, round((pitch - base) * 2) / 2


def spell_micro(pitch, style="stein", rising=True):
    """(letter, octave, alter in semitones) for a pitch in quarter tones, written the ``style`` way."""
    if style == "arabic":
        fraction = pitch - math.floor(pitch)
        if fraction and (math.ceil(pitch) % 12) in _NATURAL_AT:
            return _spelled(pitch, flats=True)  # E half-flat, B half-flat
        if not fraction and pitch % 12 in (3, 8, 10):
            return _spelled(pitch, flats=True)  # E flat, A flat, B flat
        return _spelled(pitch, flats=False)
    if pitch == math.floor(pitch) and pitch % 12 in _NATURAL_AT:
        return _spelled(pitch, flats=False)
    return _spelled(pitch, flats=not rising)


def cents_label(actual, written):
    """How far the note is played from where it's written: "+23", "−31", or "" within 5 cents."""
    cents = round((actual - written) * 100)
    return "" if abs(cents) < 5 else (f"+{cents}" if cents > 0 else f"−{-cents}")


def spell_quarter(pitch):
    """(letter, octave, alter): 61.5 is C♯ and a quarter (C, 4, 1.5); 64.5 is E a quarter sharp."""
    base = math.floor(pitch)
    fraction = pitch - base
    octave, within = divmod(base, 12)
    letter_at, letter = max((semis, name) for semis, name in _LETTERS if semis <= within)
    return letter, octave - 1, (within - letter_at) + fraction


DIVISIONS = 8  # per quarter note: a 32nd is the shortest written
NOTE_TYPES = ((32, "whole", 0), (24, "half", 1), (16, "half", 0), (12, "quarter", 1), (8, "quarter", 0), (6, "eighth", 1),
              (4, "eighth", 0), (3, "16th", 1), (2, "16th", 0), (1, "32nd", 0))


def _pieces(length):
    """A length in 32nds as written notes (dotted where it fits), longest first."""
    out = []
    while length > 0:
        for size, kind, dot in NOTE_TYPES:
            if size <= length:
                out.append((size, kind, dot))
                length -= size
                break
    return out


def pitch_xml(notes, title, seconds_per_quarter=0.5, bar_times=None, style="stein"):
    """MusicXML of quarter-tone notes, as played: a quarter note is ``seconds_per_quarter``, every length rounded to
    the nearest 32nd, 4/4 bars (from the start; ``bar_times`` are not used for lengths, only bars of 4)."""
    from xml.sax.saxutils import escape
    tick = seconds_per_quarter / DIVISIONS
    origin = notes[0][0] if notes else 0.0
    events = []  # (start tick, length, pitch or None for a rest)
    at = 0
    previous = None
    for note in notes:
        start, end, pitch = note[:3]
        actual = note[3] if len(note) > 3 else pitch
        rising = previous is None or pitch >= previous
        previous = pitch
        s = int(round((start - origin) / tick))
        e = max(s + 1, int(round((end - origin) / tick)))
        if s < at:
            s = at
            if e <= s:
                continue
        if s > at:
            events.append((at, s - at, None))
        events.append((s, e - s, (pitch, actual, rising)))
        at = e
    bar = 4 * DIVISIONS
    measures = []
    current, filled = [], 0
    for start, length, pitch in events:
        while length > 0:
            room = bar - filled
            take = min(length, room)
            length -= take
            pieces = _pieces(take)
            for index, (size, kind, dot) in enumerate(pieces):
                tie_on = pitch is not None and (index < len(pieces) - 1 or length > 0)
                tie_off = pitch is not None and current and current[-1][4]
                current.append((size, kind, dot, pitch, tie_on, tie_off))
            filled += take
            if filled == bar:
                measures.append(current)
                current, filled = [], 0
    if current:
        for size, kind, dot in _pieces(bar - filled):
            current.append((size, kind, dot, None, False, False))
        measures.append(current)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">',
           '<score-partwise version="4.0">', f"<work><work-title>{escape(title)}</work-title></work>",
           '<part-list><score-part id="P1"><part-name>Pitch</part-name></score-part></part-list>', '<part id="P1">']
    for number, measure in enumerate(measures or [[(32, "whole", 0, None, False, False)]], start=1):
        out.append(f'<measure number="{number}">')
        if number == 1:
            bpm = 60.0 / seconds_per_quarter
            out.append(f"<attributes><divisions>{DIVISIONS}</divisions><key><fifths>0</fifths></key>"
                       "<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>")
            out.append(f'<direction placement="above"><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>{bpm:g}</per-minute>'
                       f'</metronome></direction-type><sound tempo="{bpm:g}"/></direction>')
        for size, kind, dot, pitch, tie_on, tie_off in measure:
            dots = "<dot/>" if dot else ""
            if pitch is None:
                out.append(f"<note><rest/><duration>{size}</duration><type>{kind}</type>{dots}</note>")
                continue
            pitch, actual, rising = pitch
            letter, octave, alter = spell_micro(pitch, style, rising)
            alter_xml = f"<alter>{alter:g}</alter>" if alter else ""
            label = cents_label(actual, pitch) if style == "cents" and not tie_off else ""
            if label:
                out.append(f'<direction placement="above"><direction-type><words>{label}</words></direction-type></direction>')
            ties = ("<tie type=\"stop\"/>" if tie_off else "") + ("<tie type=\"start\"/>" if tie_on else "")
            tied = ("<tied type=\"stop\"/>" if tie_off else "") + ("<tied type=\"start\"/>" if tie_on else "")
            accidental = f"<accidental>{QUARTER_ACCIDENTALS[alter]}</accidental>" if alter in QUARTER_ACCIDENTALS and not tie_off else ""
            out.append(f"<note><pitch><step>{letter}</step>{alter_xml}<octave>{octave}</octave></pitch><duration>{size}</duration>{ties}"
                       f"<type>{kind}</type>{dots}{accidental}" + (f"<notations>{tied}</notations>" if tied else "") + "</note>")
        out.append("</measure>")
    out += ["</part>", "</score-partwise>"]
    return "\n".join(out)


def voice_onsets(samples, sample_rate, height=0.25):
    """Where the voice is struck: the sudden rises across its spectrum (consonants), in seconds."""
    from scipy.signal import find_peaks, stft
    if len(samples) < 2048:
        return []
    f, t, spectrum = stft(np.asarray(samples, dtype=np.float32), sample_rate, nperseg=1024, noverlap=768)
    band = (f > 150) & (f < 6000)
    loud = np.log1p(100 * np.abs(spectrum[band]))
    flux = np.maximum(np.diff(loud, axis=1), 0).sum(axis=0)
    flux = flux / (np.percentile(flux, 95) + 1e-9)
    peaks, _ = find_peaks(flux, height=height, distance=max(1, int(0.08 * sample_rate / 256)))
    return [round(float(x), 4) for x in t[1:][peaks]]


def syllable_notes(times, midi, level, shortest=0.04, dip=2.0, leap=2.0, onsets=None, exact=False):
    """Hip hop mode (owner, 17 Nov): rap or speech as notes, one a syllable, each on the nearest semitone.

    A syllable is a stretch with a pitch (its vowel); one is cut in two where the sound dips by ``dip`` dB between
    two louder moments (two syllables run together), the pitch leaps by more than ``leap`` semitones, or the voice
    is struck again (``onsets``, a consonant). Tuned on Black Thought's Flex freestyle (split vocals): of the
    syllables it writes, nearly all start where he starts one. Gaps of
    a couple of moments (a voiced consonant) don't end one. Returns events as the note finder gives them:
    (start, end, midi, confidence, loudness 0-1, speech, cents, attack). With ``exact``, (start, end, median pitch)
    unrounded, for Microtonal mode's Speech option."""
    from scipy.ndimage import uniform_filter1d
    midi = np.asarray(midi, dtype=np.float64)
    level = np.asarray(level, dtype=np.float64)
    if len(midi) < 3:
        return []
    hop = float(times[1] - times[0])
    voiced = ~np.isnan(midi)
    # Bridge tiny gaps inside a syllable.
    filled = voiced.copy()
    edges = np.flatnonzero(np.diff(np.concatenate([[0], (~voiced).astype(np.int8), [0]])))
    for a, b in zip(edges[::2], edges[1::2]):
        if 0 < a and b < len(voiced) and b - a <= 2:
            filled[a:b] = True
    smooth = uniform_filter1d(level, 5)
    index = np.arange(len(midi))
    line = np.interp(index, index[voiced], midi[voiced]) if voiced.any() else midi
    pieces = []
    edges = np.flatnonzero(np.diff(np.concatenate([[0], filled.astype(np.int8), [0]])))
    apart = max(3, int(0.1 / hop))
    struck = set()
    for t in onsets or ():
        struck.add(int(round(t / hop)))
    for a, b in zip(edges[::2], edges[1::2]):
        cuts = [a]
        for k in range(a + 2, b - 2):
            if k in struck and k - cuts[-1] >= apart:  # a consonant: a new syllable, not a cluster ("str")
                cuts.append(k)
                continue
            if smooth[k] <= smooth[k - 1] and smooth[k] < smooth[k + 1]:
                before, after = smooth[cuts[-1]:k].max(), smooth[k:b].max()
                if min(before, after) - smooth[k] >= dip and k - cuts[-1] >= 3:
                    cuts.append(k)
            elif abs(line[k] - line[k - 1]) > leap and k - cuts[-1] >= 3:
                cuts.append(k)
        cuts.append(b)
        for start, end in zip(cuts[:-1], cuts[1:]):
            pieces.append((start, end))
    loudest = 10 ** (np.nanmax(level) / 20) if len(level) else 1.0
    events = []
    for start, end in pieces:
        if (end - start) * hop < shortest:
            continue
        sung = midi[start:end][~np.isnan(midi[start:end])]
        if not len(sung):
            continue
        pitch = float(np.median(sung))
        if exact:
            events.append((round(max(0.0, start * hop - 0.03), 4), round(end * hop, 4), pitch))
            continue
        loud = float(10 ** (smooth[start:end].max() / 20) / loudest)
        events.append((round(max(0.0, start * hop - 0.03), 4), round(end * hop, 4),  # a syllable starts with its consonant, just before the vowel
                       int(round(pitch)), 0.9, min(1.0, loud), 0.0, 0.0, 1.0))
    return events


def pitch_file(pcm_path, sample_rate=44100, report=None):
    """For the worker: the whole track's line from its decoded audio, as plain lists."""
    samples = np.memmap(pcm_path, dtype=np.float32, mode="r")
    samples = np.array(samples)
    times, midi, clarity, _level = track_pitch(samples, sample_rate, report=report)
    onsets = voice_onsets(samples, sample_rate)
    return {"hop": float(times[1] - times[0]) if len(times) > 1 else HOP / sample_rate,
            "midi": [None if np.isnan(m) else round(float(m), 3) for m in midi],
            "clarity": [round(float(c), 2) for c in clarity],
            "level": [round(float(v), 1) for v in _level],
            "onsets": onsets}
