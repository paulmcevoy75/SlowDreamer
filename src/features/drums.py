"""Drum detection by instrument, and export. The detector runs in the worker process; no Qt here."""


import numpy as np

SAMPLE_RATE = 44100
ANALYSIS_RATE = 22050
HOP = 256
# name: (General MIDI drum note, row label)
INSTRUMENTS = {
    "kick": (36, "Kick"),
    "snare": (38, "Snare"),
    "tom": (47, "Tom"),
    "hihat": (42, "Hi-hat"),
    "hihat_foot": (44, "Hi-hat (foot)"),
    "open_hat": (46, "Open hat"),
    "ride": (51, "Ride"),
    "cymbal": (49, "Crash"),
}
LANE_ORDER = ["cymbal", "ride", "open_hat", "hihat", "snare", "tom", "kick", "hihat_foot"]
# Frequency ranges (Hz) listened to separately, so hits played together are each heard.
BANDS = {"low": (30, 150), "mid": (180, 2500), "high": (5000, 11000)}


def _band_onsets(spectrogram, frequencies, low, high, delta):
    """Times (frames) where one frequency range suddenly gets louder, judged against its surroundings."""
    rows = (frequencies >= low) & (frequencies < high)
    energy = np.log1p(100 * spectrogram[rows])
    flux = np.maximum(0.0, np.diff(energy, axis=1, prepend=energy[:, :1])).mean(axis=0)
    # Loudness changes over a song: compare each moment with the few seconds around it.
    window = int(3 * ANALYSIS_RATE / HOP)
    local = np.array([np.percentile(flux[max(0, i - window):i + window + 1], 95) for i in range(0, len(flux), 16)])
    scale = np.repeat(local, 16)[:len(flux)] + 1e-6
    normal = flux / scale
    peaks = _peak_pick(normal, pre_max=2, post_max=2, pre_avg=8, post_avg=8, delta=delta, wait=int(0.06 * ANALYSIS_RATE / HOP))
    return peaks, normal


def detect_drums(pcm_path, start=0.0, end=None):
    """Return drum hits as (time, instrument, strength 0-1), sorted by time.

    Each range is listened to on its own: the low end for the bass drum, the
    middle for snare and toms, the top for cymbals. A cymbal that keeps ringing
    is a ride (or crash, when loud), a short one a hi-hat. Quiet hits count as
    long as they stand out from the music around them, so a soft ride pattern
    under loud accents is still found.
    """
    import librosa
    samples = np.memmap(pcm_path, dtype=np.float32, mode="r")
    first = int(start * SAMPLE_RATE)
    last = len(samples) if end is None else int(end * SAMPLE_RATE)
    audio = librosa.resample(np.array(samples[first:last]), orig_sr=SAMPLE_RATE, target_sr=ANALYSIS_RATE)
    if audio.size < ANALYSIS_RATE // 2:
        return []
    percussive = librosa.effects.percussive(audio, margin=2.0)
    spectrogram = np.abs(librosa.stft(percussive, n_fft=1024, hop_length=HOP))
    frequencies = librosa.fft_frequencies(sr=ANALYSIS_RATE, n_fft=1024)
    loudness = librosa.feature.rms(S=spectrogram, frame_length=1024)[0]
    quiet = np.percentile(loudness, 20) * 0.5
    hits = []

    def strength(frame, normal):
        return round(float(min(1.0, normal[frame] / 3.0)), 3)

    # Each hit must stand well out from the few seconds around it.
    peaks, normal = _band_onsets(spectrogram, frequencies, *BANDS["low"], delta=0.7)
    for frame in peaks:
        if loudness[frame] > quiet and normal[frame] > 0.8:
            hits.append((frame, "kick", strength(frame, normal)))
    peaks, normal = _band_onsets(spectrogram, frequencies, *BANDS["mid"], delta=0.55)
    mid_rows = (frequencies >= 180) & (frequencies < 2500)
    for frame in peaks:
        if loudness[frame] <= quiet or normal[frame] < 0.7:
            continue
        # A tom rings at one pitch; a snare is a burst of noise.
        column = spectrogram[mid_rows, frame:frame + 6].mean(axis=1)
        tonal = float(column.max() / (column.mean() + 1e-9))
        hits.append((frame, "tom" if tonal > 12 else "snare", strength(frame, normal)))
    peaks, normal = _band_onsets(spectrogram, frequencies, *BANDS["high"], delta=0.4)
    high_rows = (frequencies >= 5000) & (frequencies < 11000)
    # How long a cymbal rings is measured on the untouched sound: separating out the
    # drums' attacks also strips a ride's ring, which made rides look like hi-hats.
    full = np.abs(librosa.stft(audio, n_fft=1024, hop_length=HOP))
    high = full[high_rows].mean(axis=0)
    ring = int(0.25 * ANALYSIS_RATE / HOP)
    for frame in peaks:
        if loudness[frame] <= quiet or normal[frame] < 0.6:
            continue
        attack = float(high[frame:frame + 3].max()) or 1e-9
        tail = float(high[frame + ring // 2:frame + ring].mean()) if frame + ring < len(high) else 0.0
        decay = tail / attack
        level = strength(frame, normal)
        if decay > 0.45:
            name = "cymbal" if level > 0.9 and decay > 0.6 else "ride"
        elif decay > 0.28:
            # Rings a little: usually the ride; an open hi-hat is a loud, splashy hit.
            name = "open_hat" if level > 0.85 else "ride"
        else:
            name = "hihat"
        hits.append((frame, name, level))
    seconds = HOP / ANALYSIS_RATE
    return sorted((round(frame * seconds + start, 4), name, level) for frame, name, level in hits)


def to_midi_notes(hits, start=0.0, end=None):
    return [
        (t, t + 0.08, INSTRUMENTS[name][0], min(127, 40 + int(strength * 87)))
        for t, name, strength in hits if t >= start and (end is None or t < end)
    ]


def to_text_grid(hits, beats, per_bar=4, start=0.0, end=None):
    """Plain drum tab: one row per instrument, sixteenth notes, one line per bar."""
    grid_beats = [b for b in beats if b >= start and (end is None or b <= end)]
    if len(grid_beats) < 2:
        return "No beat grid: run Beat detection first."
    lines = []
    rows = {name: [] for name in LANE_ORDER}
    for index in range(len(grid_beats) - 1):
        step = (grid_beats[index + 1] - grid_beats[index]) / 4
        for part in range(4):
            slot_time = grid_beats[index] + part * step
            for name in LANE_ORDER:
                hit = any(abs(t - slot_time) < step / 2 and n == name for t, n, _s in hits)
                rows[name].append("x" if hit else "-")
    bar = per_bar * 4
    for offset in range(0, len(rows[LANE_ORDER[0]]), bar):
        for name in LANE_ORDER:
            lines.append(f"{INSTRUMENTS[name][1]:<9}|" + "".join(rows[name][offset:offset + bar]) + "|")
        lines.append("")
    return "\n".join(lines)


# Where each instrument sits on the drum staff, and its note head, following the standard drum-set
# key (Weinberg, "Guide to Standardized Drumset Notation", Percussive Arts Society): bass drum in
# the bottom space, snare in the third space, tom on the fourth line, ride an x on the top line,
# hi-hat an x above the staff (a small circle above when open), crash an x on a ledger line.
DRUM_STAFF = {"hihat_foot": ("D", 4, "x"), "kick": ("F", 4, None), "tom": ("D", 5, None), "snare": ("C", 5, None), "hihat": ("G", 5, "x"),
              "open_hat": ("G", 5, "x"), "ride": ("F", 5, "x"), "cymbal": ("A", 5, "x")}
DRUM_NAMES = {"hihat_foot": "Pedal Hi-Hat", "kick": "Bass Drum", "tom": "Tom", "snare": "Snare", "hihat": "Hi-Hat", "open_hat": "Open Hi-Hat",
              "ride": "Ride Cymbal", "cymbal": "Crash Cymbal"}
HANDS = {"ride", "cymbal", "hihat", "open_hat", "snare", "tom"}


def _peak_pick(x, pre_max, post_max, pre_avg, post_avg, delta, wait):
    """The same steps as librosa's peak_pick, without its compiled code.

    In the built app that compiled code sometimes crashed the whole background
    process (an access violation inside numba), which is what made Drums fail now and then.
    """
    x = np.asarray(x)
    size = len(x)
    peaks = []
    if not size:
        return np.array(peaks, dtype=int)
    n = 1
    if x[0] >= x[:min(post_max, size)].max() and x[0] >= x[:min(post_avg, size)].mean() + delta:
        peaks.append(0)
        n = wait + 1
    while n < size:
        if x[n] == x[max(0, n - pre_max):min(n + post_max, size)].max() and x[n] >= x[max(0, n - pre_avg):min(n + post_avg, size)].mean() + delta:
            peaks.append(n)
            n += wait + 1
        else:
            n += 1
    return np.array(peaks, dtype=int)


def foot_hihat(chosen, position_of, per_bar):
    """When the ride keeps time, a closed hi-hat on beats 2 and 4 is played with the foot.

    ``chosen`` is [(time, drum)]; ``position_of`` gives a time's beat counted from a downbeat.
    """
    rides = sum(1 for _t, name in chosen if name == "ride")
    hats = sum(1 for _t, name in chosen if name == "hihat")
    if not (rides > 2 * hats and per_bar in (2, 4)):
        return chosen
    relabelled = []
    for t, name in chosen:
        position = position_of(t)
        if name == "hihat" and abs(position - round(position)) < 0.12 and int(round(position)) % per_bar % 2 == 1:
            name = "hihat_foot"
        relabelled.append((t, name))
    return relabelled


def to_music_xml(hits, beats=None, bpm=None, per_bar=4, start=0.0, end=None, title="Drums", first_bar=0,
                 subdivision=None, swing=True, compound=False):
    """MusicXML drum part on the beat grid: hands with stems up, bass drum with stems down.

    Hits are placed on the grid like notes (swung eighths written as eighths),
    and the gaps become ordinary rests.
    """
    from src.features.score_export import COMPOUND_QUARTER, DIVISIONS, Grid, split_for_tuplets, tuplet_beats, written_values
    from src.features.notation import snap_beat
    from xml.sax.saxutils import escape
    grid = Grid(beats, bpm, origin=start)
    if subdivision is None:
        # Fast tunes are written in eighths, as drummers read them; slower ones allow 16ths.
        subdivision = 2 if (bpm or 120) > 180 else 4
    origin = first_bar - per_bar * max(0, -(-first_bar // per_bar))
    chosen = [(t, name) for t, name, _strength in hits if t >= start and (end is None or t < end)]
    # Triplets only when the drummer really plays them: loose timing in straight
    # time would otherwise be written as triplets here and there.
    near_triplet = near_straight = 0
    for t, _name in chosen:
        fraction = (grid.beat_of(t) - origin) % 1.0
        triplet = min(abs(fraction - 1 / 3), abs(fraction - 2 / 3))
        straight = min(abs(fraction - k / 4) for k in range(5))
        near_triplet += triplet < straight and triplet < 0.04
        near_straight += straight <= triplet
    triplets = near_triplet > 0.35 * max(1, near_triplet + near_straight)
    last_tick = round((grid.beat_of(end) - origin) * DIVISIONS) if end is not None else None
    chosen = foot_hihat(chosen, lambda t: grid.beat_of(t) - origin, per_bar * 3 if compound else per_bar)
    voices = {1: {}, 2: {}}
    for t, name in chosen:
        tick = round(snap_beat(grid.beat_of(t) - origin, subdivision, True, swing, triplets, compound) * DIVISIONS)
        if last_tick is not None and tick >= last_tick:
            continue  # pulled past the end by rounding
        voices[1 if name in HANDS else 2].setdefault(tick, set()).add(name)
    every = [tick for voice in voices.values() for tick in voice]
    if not every:
        every = [0]
    bar = per_bar * DIVISIONS
    first = min(every) // bar * bar
    last = (max(every) // bar + 1) * bar
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">',
           '<score-partwise version="4.0">', f"<work><work-title>{escape(title)}</work-title></work>",
           "<part-list><score-part id=\"P1\"><part-name>Drum Set</part-name>"
           + "".join(f'<score-instrument id="P1-{drum}"><instrument-name>{DRUM_NAMES[drum]}</instrument-name></score-instrument>'
                     for drum in DRUM_STAFF)
           + "".join(f'<midi-instrument id="P1-{drum}"><midi-channel>10</midi-channel>'
                     f'<midi-unpitched>{INSTRUMENTS[drum][0] + 1}</midi-unpitched></midi-instrument>' for drum in DRUM_STAFF)
           + "</score-part></part-list>", '<part id="P1">']
    for measure, bar_start in enumerate(range(first, last, bar)):
        out.append(f'<measure number="{measure + 1}">')
        if measure == 0:
            upper, lower = (per_bar * 3, 8) if compound else (per_bar, 4)
            out.append(f"<attributes><divisions>{COMPOUND_QUARTER if compound else DIVISIONS}</divisions><time><beats>{upper}</beats><beat-type>{lower}</beat-type></time>"
                       "<clef><sign>percussion</sign></clef></attributes>")
            if bpm:
                dot = "<beat-unit-dot/>" if compound else ""
                out.append(f'<direction placement="above"><direction-type><metronome><beat-unit>quarter</beat-unit>{dot}'
                           f'<per-minute>{round(bpm)}</per-minute></metronome></direction-type><sound tempo="{round(bpm * 1.5 if compound else bpm)}"/></direction>')
        for voice, stem in ((1, "up"), (2, "down")):
            if voice == 2:
                out.append(f"<backup><duration>{bar}</duration></backup>")
            moments = sorted(tick for tick in voices[voice] if bar_start <= tick < bar_start + bar)
            # Hits and the rests between them; a hit lasts up to the next one, at most a beat.
            items, time = [], bar_start
            for index, tick in enumerate(moments):
                if tick > time:
                    items.append((time, tick - time, None, False))
                following = moments[index + 1] if index + 1 < len(moments) else bar_start + bar
                length = min(following - tick, DIVISIONS)
                items.append((tick, length, tick, False))
                time = tick + length
            if time < bar_start + bar:
                items.append((time, bar_start + bar - time, None, False))
            beats = {} if compound else tuplet_beats(items)
            written = set()
            for start_tick, span, hit, _continues in split_for_tuplets(items, beats):
                pieces = written_values(start_tick, span, beats, compound=compound)
                if hit is None or hit in written:
                    # A rest, or what is left of a hit after its first part: written as rests.
                    for length, name, dots, tuplet in pieces:
                        out.append(f"<note><rest/><duration>{length}</duration><voice>{voice}</voice><type>{name}</type>"
                                   + "<dot/>" * dots + (f"<time-modification><actual-notes>{tuplet[0]}</actual-notes>"
                                                        f"<normal-notes>{tuplet[1]}</normal-notes></time-modification>" if tuplet else "")
                                   + "</note>")
                    continue
                written.add(hit)
                note_length, name, dots, tuplet = pieces[0]
                tick = start_tick
                for chord_index, drum in enumerate(sorted(voices[voice][hit], key=LANE_ORDER.index)):
                    step, octave, head = DRUM_STAFF[drum]
                    out.append("<note>" + ("<chord/>" if chord_index else "")
                               + f"<unpitched><display-step>{step}</display-step><display-octave>{octave}</display-octave></unpitched>"
                               f'<duration>{note_length}</duration><instrument id="P1-{drum}"/><voice>{voice}</voice><type>{name}</type>' + "<dot/>" * dots
                               + (f"<time-modification><actual-notes>{tuplet[0]}</actual-notes><normal-notes>{tuplet[1]}</normal-notes></time-modification>" if tuplet else "")
                               + f"<stem>{stem}</stem>" + (f"<notehead>{head}</notehead>" if head else "")
                               + ("<notations><technical><open/></technical></notations>" if drum == "open_hat" else "") + "</note>")
                for length, name, dots, tuplet in pieces[1:]:
                    out.append(f"<note><rest/><duration>{length}</duration><voice>{voice}</voice><type>{name}</type>"
                               + "<dot/>" * dots + (f"<time-modification><actual-notes>{tuplet[0]}</actual-notes>"
                                                    f"<normal-notes>{tuplet[1]}</normal-notes></time-modification>" if tuplet else "")
                               + "</note>")
        out.append("</measure>")
    out.append("</part></score-partwise>")
    return "\n".join(out)
