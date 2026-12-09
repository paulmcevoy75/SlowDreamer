"""Follow the beat from where the player gave it. Runs in the worker process; no Qt here.

The player taps along (or clicks two beats) somewhere the beat is clear. From
there the beat is followed forwards and backwards through the music, one beat
at a time, speeding up and slowing down with the players. Where the music no
longer shows the beat clearly for a couple of bars, following stops: that
stretch has no beats (the app shows it in pink) until the player gives the
beat there too.
"""

import numpy as np

SAMPLE_RATE = 44100
ANALYSIS_RATE = 22050
HOP = 512
FPS = ANALYSIS_RATE / HOP
# Beats in a row without a clear sound on them before following stops (two bars of 4/4, at least 4 seconds).
LOST_AFTER = 8


def onset_envelope(pcm_path, save_to=None):
    """How sharply sound starts, frame by frame (about 43 a second), with the low end (bass, bass drum) counted extra."""
    if save_to:
        try:
            return np.load(save_to)
        except (OSError, ValueError):
            pass
    import librosa
    samples = np.memmap(pcm_path, dtype=np.float32, mode="r")
    audio = librosa.resample(np.array(samples), orig_sr=SAMPLE_RATE, target_sr=ANALYSIS_RATE)
    whole = librosa.onset.onset_strength(y=audio, sr=ANALYSIS_RATE, hop_length=HOP)
    from src.features.beats import _low_onsets
    low = _low_onsets(audio)[:len(whole)]
    low = np.pad(low, (0, len(whole) - len(low)))
    envelope = whole / max(float(np.percentile(whole, 99)), 1e-6) + low / max(float(np.percentile(low, 99)), 1e-6)
    # Loudness on the same frames, to know where the music stops.
    frames = len(envelope)
    level = np.array([float(np.sqrt(np.mean(np.square(audio[i * HOP:(i + 1) * HOP])))) if i * HOP < len(audio) else 0.0
                      for i in range(frames)], dtype=np.float32)
    result = np.stack([envelope.astype(np.float32), level])
    if save_to:
        try:
            np.save(save_to, result)
        except OSError:
            pass
    return result


def _normalised(envelope):
    """Each frame against the few seconds around it, so quiet and loud passages count alike."""
    width = int(3 * FPS)
    kernel = np.ones(width) / width
    local = np.convolve(np.pad(envelope, width // 2, mode="edge"), kernel, mode="valid")[:len(envelope)]
    return envelope / (local + 1e-6)


def _fit(taps, period=None):
    """A straight beat line through tapped or clicked times (in frames): first beat and period."""
    taps = np.asarray(sorted(taps), dtype=float)
    period = period or float(np.median(np.diff(taps)))
    counts = np.round((taps - taps[0]) / period)
    if len(taps) >= 3 and counts[-1] > 0:
        slope, start = np.polyfit(counts, taps, 1)
        return float(start), float(slope), counts
    return float(taps[0]), period, counts


def _step(strength, at, period, direction):
    """The next beat about one period on: the clearest sound near where it should be, looking a beat further too."""
    predicted = at + direction * period
    reach = 0.16 * period
    low, high = int(np.floor(predicted - reach)), int(np.ceil(predicted + reach))
    if low < 1 or high >= len(strength) - 1:
        return None, 0.0
    candidates = np.arange(low, high + 1)
    closeness = np.exp(-0.5 * ((candidates - predicted) / (0.07 * period)) ** 2)
    score = strength[candidates] * closeness
    best_score, best = -1.0, int(round(predicted))
    for candidate in candidates[np.argsort(score)[-5:]]:
        ahead = candidate + direction * period
        a, b = int(ahead - 0.1 * period), int(ahead + 0.1 * period) + 1
        following = float(strength[max(0, a):max(0, min(len(strength), b))].max(initial=0.0))
        total = float(strength[candidate] * np.exp(-0.5 * ((candidate - predicted) / (0.07 * period)) ** 2)) + 0.5 * following
        if total > best_score:
            best_score, best = total, int(candidate)
    return best, float(strength[best])


def _smooth(frames):
    """Half way between each beat as heard and a steady line through its neighbours: players push and pull a little, the beat less so."""
    if len(frames) < 5:
        return frames
    steady = frames.copy()
    for i in range(2, len(frames) - 2):
        steady[i] = np.polyval(np.polyfit(np.arange(-2, 3), frames[i - 2:i + 3], 1), 0)
    return 0.5 * frames + 0.5 * steady


def follow(envelope, taps_seconds, start=0.0, end=None, lost_after=LOST_AFTER):
    """Beat times (seconds) from the player's taps outwards, and where following stopped each way.

    ``envelope`` is from ``onset_envelope``. Following never goes before ``start``
    or after ``end`` (other stretches the player has already given).
    """
    onsets, level = envelope
    strength = _normalised(onsets)
    frames = len(strength)
    first_frame = max(0, int(start * FPS))
    last_frame = min(frames - 2, int(end * FPS)) if end is not None else frames - 2
    loud = level > max(float(np.percentile(level, 95)) * 0.02, 1e-5)
    distinct = []
    for t in sorted(taps_seconds):
        if not distinct or t - distinct[-1] >= 0.15:
            distinct.append(t)  # taps all at one moment (the music had stopped) can't give a beat
    if len(distinct) < 2:
        return {"beats": [], "bpm": 0.0, "start": 0.0, "end": 0.0}
    taps = [t * FPS for t in distinct]
    origin, period, counts = _fit(taps)
    # The player's taps, moved onto the sounds they meant.
    anchor = [origin + k * period for k in range(int(counts[-1]) + 1)]
    snapped = []
    for frame in anchor:
        low, high = int(frame - 0.12 * period), int(frame + 0.12 * period) + 1
        if 0 <= low and high < frames:
            snapped.append(low + int(np.argmax(strength[low:high])))
        else:
            snapped.append(int(round(frame)))
    beats = [float(f) for f in snapped]
    found = {}
    for direction in (1, -1):
        at = beats[-1] if direction == 1 else beats[0]
        step = period
        run = []
        weak = 0
        while True:
            nxt, evidence = _step(strength, at, step, direction)
            if nxt is None or not first_frame <= nxt <= last_frame:
                break
            if not loud[nxt]:
                weak = lost_after  # the music has stopped
            clear = evidence >= 1.45
            if clear:
                interval = abs(nxt - at)
                # Tempo follows the players, a little at a time.
                step = float(np.clip(0.9 * step + 0.1 * interval, step * 0.97, step * 1.03))
                step = float(np.clip(step, period * 0.6, period * 1.6))
                weak = 0
            else:
                nxt = int(round(at + direction * step))  # keep counting through a quiet beat or two
                weak += 1
            run.append((nxt, clear))
            at = nxt
            if weak >= max(lost_after, int(np.ceil(4.0 * FPS / step))):  # two bars, and at least 4 seconds on fast tunes
                break
        while run and not run[-1][1]:
            run.pop()  # beats counted on after the beat was lost aren't kept
        found[direction] = [float(f) for f, _clear in run]
    frames_all = np.array(list(reversed(found[-1])) + beats + found[1], dtype=float)
    times = list(_smooth(frames_all) / FPS)
    bpm = 60.0 * FPS / period
    return {"beats": times, "bpm": bpm, "start": times[0], "end": times[-1]}


def follow_beat(pcm_path, taps_seconds, start=0.0, end=None, save_to=None):
    """The worker task: the envelope (cached in ``save_to``), then the beats followed from the taps."""
    return follow(onset_envelope(pcm_path, save_to), taps_seconds, start, end)
