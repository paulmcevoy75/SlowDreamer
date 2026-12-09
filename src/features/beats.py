"""Tempo, beat and downbeat tracking. Runs in the worker process; no Qt here."""

import numpy as np

SAMPLE_RATE = 44100
ANALYSIS_RATE = 22050
HOP = 512
FRAMES_PER_SECOND = ANALYSIS_RATE / HOP


def _load(pcm_path):
    import librosa
    samples = np.memmap(pcm_path, dtype=np.float32, mode="r")
    return librosa.resample(np.array(samples), orig_sr=SAMPLE_RATE, target_sr=ANALYSIS_RATE)


def _refine_period(envelope, frames_per_beat):
    """Sharpen a tempo estimate using periodicity over many beats, not frame steps."""
    # Two minutes from the middle is plenty, and keeps this quick on long tracks.
    span = int(120 * ANALYSIS_RATE / HOP)
    start = max(0, (len(envelope) - span) // 2)
    envelope = envelope[start:start + span]
    envelope = envelope - envelope.mean()
    best, best_score = frames_per_beat, -np.inf
    for period in np.linspace(frames_per_beat * 0.94, frames_per_beat * 1.06, 241):
        score = 0.0
        for multiple in (1, 2, 4, 8, 16):
            lag = int(round(period * multiple))
            if lag < len(envelope):
                score += float(np.dot(envelope[:-lag], envelope[lag:])) / (len(envelope) - lag)
        if score > best_score:
            best, best_score = period, score
    return best


def drum_share(audio):
    """How much of the middle of the track is drum-like sound (0 to 1).

    Jazz and pop with a drummer measure about 0.2 or more; a string quartet
    measures about 0.11 to 0.14.
    """
    import librosa
    middle = len(audio) // 2
    piece = audio[max(0, middle - 60 * ANALYSIS_RATE):middle + 60 * ANALYSIS_RATE]
    spectrum = np.abs(librosa.stft(piece, n_fft=2048, hop_length=512))
    _harmonic, percussive = librosa.decompose.hpss(spectrum, margin=2.0)
    return float(percussive.sum() / (spectrum.sum() + 1e-9))


HAS_DRUMS = 0.16


def walks_double(audio, frames_per_beat, drums=None):
    """Whether the bass walks at twice the tempo first found, judged from the middle of the track.

    Only with a drummer: in classical music, moving string parts can look like
    a walking bass, but there the tempo is what the players feel, not double.
    """
    if (drum_share(audio) if drums is None else drums) < HAS_DRUMS:
        return False
    if bass_walk_score(audio, frames_per_beat) <= 0.6:
        return False
    ratio, pitched = bass_pitch_changes(audio, frames_per_beat)
    return ratio > 0.75 and pitched > 0.12


def bass_walk_score(audio, frames_per_beat):
    """How strongly the low end moves on the off-beats of this tempo, compared with its beats.

    A walking bass plays every beat: if it also moves halfway between the
    beats found, the real tempo is double (fast jazz is often heard at half
    time). Near 1 means the bass walks at double the tempo; near 0 means it doesn't.
    """
    import librosa
    span = int(120 * FRAMES_PER_SECOND) * HOP
    middle = len(audio) // 2
    piece = audio[max(0, middle - span // 2):middle + span // 2]
    mel = librosa.feature.melspectrogram(y=piece, sr=ANALYSIS_RATE, hop_length=HOP, n_mels=24, fmax=300)
    low = librosa.onset.onset_strength(S=librosa.power_to_db(mel), sr=ANALYSIS_RATE, hop_length=HOP)
    low = low - low.mean()

    def correlation(lag):
        lag = int(round(lag))
        if lag < 1 or lag >= len(low):
            return 0.0
        return float(np.dot(low[:-lag], low[lag:])) / (len(low) - lag)
    on_beats = np.mean([correlation(frames_per_beat * k) for k in (1, 2, 3, 4)])
    between = np.mean([correlation(frames_per_beat * k / 2) for k in (1, 3, 5, 7)])
    return float(between / on_beats) if on_beats > 0 else 0.0


def bass_pitch_changes(audio, frames_per_beat):
    """(off-beat changes / on-beat changes, how pitched the low end is) for this tempo.

    A walking bass changes note on every beat. If its notes also change halfway
    between the beats found, it is walking at double that tempo. A kick drum
    has no pitch, so it can't fool this.
    """
    import librosa
    span = int(120 * FRAMES_PER_SECOND) * HOP
    middle = len(audio) // 2
    piece = audio[max(0, middle - span // 2):middle + span // 2]
    cqt = np.abs(librosa.cqt(piece, sr=ANALYSIS_RATE, hop_length=HOP, fmin=librosa.note_to_hz("C1"),
                             n_bins=36, bins_per_octave=12))
    pitched = float(np.mean(cqt.max(axis=0) / (cqt.sum(axis=0) + 1e-9)))
    half = frames_per_beat / 2
    width = max(2, int(half / 2))
    changes = {0: [], 1: []}
    for k in range(1, int(cqt.shape[1] / half) - 1):
        at = int(round(k * half))
        before = cqt[:, max(0, at - width):at].mean(axis=1)
        after = cqt[:, at:at + width].mean(axis=1)
        norm = np.linalg.norm(before) * np.linalg.norm(after)
        if norm > 0:
            changes[k % 2].append(1.0 - float(np.dot(before, after)) / norm)
    on, off = np.mean(changes[0] or [0]), np.mean(changes[1] or [0])
    return (off / on if on > 0 else 0.0), pitched


def _low_onsets(audio):
    """How sharply the lowest sounds (under about 130 Hz: bass and bass drum) start, frame by frame."""
    import librosa
    bins = 12 * 2048 // 2048  # the lowest 12 bins of a 2048-point spectrum
    block = HOP * 4096  # a long recording is done in pieces, keeping only the low bins
    parts = []
    for start in range(0, len(audio), block):
        piece = audio[max(0, start - 2048):start + block]
        spectrum = np.abs(librosa.stft(piece, n_fft=2048, hop_length=HOP))[:bins]
        parts.append(spectrum[:, (2048 // HOP if start else 0):][:, :block // HOP])
    spectrum = np.concatenate(parts, axis=1)
    return librosa.onset.onset_strength(S=spectrum, sr=ANALYSIS_RATE, hop_length=HOP)


def _track_by_halves(envelope, low, bpm):
    """Follow the slower, clearer pulse (bass and bass drum on 1 and 3), then put the beats between.

    Tracking every beat directly slipped by a beat now and then in quiet or busy
    stretches, so the bar lines ended up mid-bar (Peace, Persian Rug, Ah Leu Cha,
    Bright Size Life). The half-speed pulse, led by the low end, kept its place.
    """
    mixed = envelope + 2.0 * low[:len(envelope)] / max(float(low.max()), 1e-6) * float(envelope.max())
    frames = _track(mixed, bpm / 2)
    if len(frames) < 4:
        return None
    gaps = np.diff(frames)
    step = float(np.median(gaps))
    beats = [int(frames[0])]
    for start, gap in zip(frames[:-1], gaps):
        count = 2 * max(1, int(round(gap / step)))  # always two beats a pulse, so the bars keep their place; more where one was missed
        beats.extend(int(round(start + gap * k / count)) for k in range(1, count + 1))
    return np.array(beats)


def _track(envelope, bpm, flexible=False):
    """Beats that may follow a performance speeding up or slowing down around ``bpm``.

    ``flexible`` (music without drums, such as classical) lets the tempo move much
    further and faster, as players slow down and speed up freely.
    """
    import librosa
    tempo = librosa.feature.tempo(
        onset_envelope=envelope, sr=ANALYSIS_RATE, hop_length=HOP, aggregate=None,
        start_bpm=bpm, std_bpm=1.0, ac_size=12.0, max_tempo=400,
    )
    tempo = np.clip(tempo, bpm * (0.6 if flexible else 0.8), bpm * (1.5 if flexible else 1.2))
    width = 101 if flexible else 201
    smooth = np.convolve(np.pad(tempo, width // 2, mode="edge"), np.ones(width) / width, mode="valid")[:len(envelope)]
    _tempo, frames = librosa.beat.beat_track(
        onset_envelope=envelope, sr=ANALYSIS_RATE, hop_length=HOP, bpm=smooth, tightness=150, trim=False,
    )
    return frames


def _find_downbeat(audio, times, per_bar=4):
    """Which beat starts a bar: low notes and chord changes tend to land there."""
    import librosa
    if len(times) < per_bar * 4:
        return 0
    # Up to three minutes is enough to find the pattern.
    limit = np.searchsorted(times, times[0] + 180.0)
    times = times[:limit - limit % per_bar] if limit > per_bar * 4 else times
    first = int(times[0] * ANALYSIS_RATE)
    times = times - times[0]
    piece = audio[first:first + int((times[-1] + 2.0) * ANALYSIS_RATE)]
    spectrum = np.abs(librosa.stft(piece, n_fft=4096, hop_length=1024))
    frequencies = librosa.fft_frequencies(sr=ANALYSIS_RATE, n_fft=4096)
    low = spectrum[frequencies < 250].sum(axis=0)
    chroma = librosa.feature.chroma_stft(S=spectrum ** 2, sr=ANALYSIS_RATE)
    beat_frames = librosa.time_to_frames(times, sr=ANALYSIS_RATE, hop_length=1024)
    beat_frames = np.clip(beat_frames, 0, spectrum.shape[1] - 1)
    low_at = low[beat_frames]
    chroma_change = np.zeros(len(beat_frames))
    for index in range(1, len(beat_frames) - 1):
        before = chroma[:, beat_frames[index - 1]:max(beat_frames[index - 1] + 1, beat_frames[index])].mean(axis=1)
        after = chroma[:, beat_frames[index]:max(beat_frames[index] + 1, beat_frames[index + 1])].mean(axis=1)
        chroma_change[index] = np.linalg.norm(after - before)

    def normal(values):
        return (values - values.mean()) / max(values.std(), 1e-9)
    score = normal(low_at) + 1.5 * normal(chroma_change)
    return int(np.argmax([score[phase::per_bar].mean() for phase in range(per_bar)]))


def _applause_spans(audio, min_seconds=3.0):
    """Stretches that sound like applause or crowd noise: noisy, with no clear notes, and continuous.

    Applause is a steady wash of sound; sparse clicks or drum hits with quiet
    between them are not, however noisy each hit is.
    """
    import librosa
    window = ANALYSIS_RATE
    count = len(audio) // window
    if count < 4:
        return []
    spectrum = np.abs(librosa.stft(audio[:count * window], n_fft=2048, hop_length=1024))
    flatness = librosa.feature.spectral_flatness(S=spectrum)[0]
    level = librosa.feature.rms(S=spectrum)[0]
    typical = float(np.median(level)) or 1e-9
    chroma = librosa.feature.chroma_stft(S=spectrum ** 2, sr=ANALYSIS_RATE)
    tonal = chroma.max(axis=0) / (chroma.sum(axis=0) + 1e-9)
    per_second = len(flatness) / count
    noisy = []
    for second in range(count):
        frames = slice(int(second * per_second), int((second + 1) * per_second))
        loudness = level[frames]
        steady = loudness.std() < 0.6 * loudness.mean() and loudness.mean() > 0.3 * typical
        noisy.append(steady and flatness[frames].mean() > 0.045 and tonal[frames].mean() < 0.17)
    spans, start = [], None
    for index, value in enumerate(noisy + [False]):
        if value and start is None:
            start = index
        elif not value and start is not None:
            if index - start >= min_seconds:
                spans.append((float(start), float(index)))
            start = None
    return spans


def _quiet_spans(audio, min_seconds=2.0):
    """Stretches of near silence, as (start, end) seconds."""
    window = ANALYSIS_RATE // 2
    count = len(audio) // window
    if count < 4:
        return []
    levels = np.sqrt(np.mean(np.square(audio[:count * window].reshape(count, window)), axis=1))
    quiet = levels < np.median(levels) * 0.03
    spans, start = [], None
    for index, value in enumerate(np.append(quiet, False)):
        if value and start is None:
            start = index
        elif not value and start is not None:
            if (index - start) * 0.5 >= min_seconds:
                spans.append((start * 0.5, index * 0.5))
            start = None
    return spans


def find_tempo_changes(audio, min_tune=45.0, threshold=10.0):
    """Times where the tempo jumps by more than ``threshold`` BPM and stays there.

    Tempo is measured every two seconds and compared over 24 seconds either
    side, so gradual speeding up, rubato or a short fill doesn't count. Double
    and half tempo count as the same tempo.
    """
    import librosa
    envelope = librosa.onset.onset_strength(y=audio, sr=ANALYSIS_RATE, hop_length=HOP)
    tempogram = librosa.feature.tempogram(onset_envelope=envelope, sr=ANALYSIS_RATE, hop_length=HOP, win_length=384)
    tempi = librosa.tempo_frequencies(tempogram.shape[0], sr=ANALYSIS_RATE, hop_length=HOP)
    usable = (tempi >= 40) & (tempi <= 320)
    step = int(2 * FRAMES_PER_SECOND)
    window = int(8 * FRAMES_PER_SECOND)
    local = []
    for start in range(0, tempogram.shape[1] - window, step):
        column = tempogram[usable, start:start + window].mean(axis=1)
        local.append(float(tempi[usable][np.argmax(column)]))
    if len(local) < 30:
        return []
    # Fold every tempo into one octave (80-160), as a position on a circle.
    folded = np.mod(np.log2(np.array(local) / 80.0), 1.0)

    def centre(values):
        angles = values * 2 * np.pi
        mean = np.arctan2(np.sin(angles).mean(), np.cos(angles).mean())
        spread = 1 - np.hypot(np.sin(angles).mean(), np.cos(angles).mean())
        return np.mod(mean / (2 * np.pi), 1.0), spread
    side = 12  # 24 seconds of two-second steps
    scores = []
    for index in range(side + 1, len(folded) - side - 1):
        before, spread_before = centre(folded[index - side - 1:index - 1])
        after, spread_after = centre(folded[index + 1:index + side + 1])
        distance = abs(before - after)
        distance = min(distance, 1 - distance)
        tempo = 80.0 * 2 ** before
        steady = spread_before < 0.02 and spread_after < 0.02
        scores.append((distance - np.log2((tempo + threshold) / tempo), steady, index))
    changes = []
    seconds_per_step = step / FRAMES_PER_SECOND
    duration = len(audio) / ANALYSIS_RATE
    for score, steady, index in sorted(scores, reverse=True):
        if score <= 0:
            break
        if not steady:
            continue
        time = index * seconds_per_step + window / FRAMES_PER_SECOND / 2
        if min_tune < time < duration - min_tune and all(abs(time - other) > min_tune for other in changes):
            changes.append(round(time, 2))
    return sorted(changes)


def find_tune_breaks(audio, min_gap=2.5, min_tune=45.0):
    """Likely points between tunes or sections: long silences, applause, or a sudden lasting
    change of tempo, away from the ends of the track."""
    duration = len(audio) / ANALYSIS_RATE
    breaks = []
    # Silence is the surest sign, then applause, then a change of tempo.
    spans = (_quiet_spans(audio, min_gap) + _applause_spans(audio)
             + [(time, time) for time in find_tempo_changes(audio, min_tune)])
    for start, end in spans:
        middle = (start + end) / 2
        if middle > min_tune and duration - middle > min_tune and all(abs(middle - other) > min_tune for other in breaks):
            breaks.append(round(middle, 2))
    return sorted(breaks)


def _beat_strength(envelope, period):
    """How strongly the onsets repeat every ``period`` frames (autocorrelation, 0 to 1)."""
    import librosa
    centred = envelope - envelope.mean()
    lag = int(round(period))
    if lag < 2 or lag + 2 >= len(centred):
        return 0.0
    ac = librosa.autocorrelate(centred, max_size=lag + 2)
    return float(ac[lag - 1:lag + 2].max() / (ac[0] or 1e-9))


def half_time(audio, period):
    """A slow ballad first heard at double speed: its low notes come every two beats found, and hardly ever on each one.

    Only for a first tempo of 80 to 110. Measured on 10 tunes of known tempo: only Peace
    (the low notes repeat 1.66 times as clearly every two beats, and only 0.045 on each
    beat) passes; a funk groove at 112 has the same ratio but a strong low note on the beat.
    """
    import librosa
    bpm = FRAMES_PER_SECOND * 60.0 / period
    if not 80 <= bpm <= 110:
        return False
    span = 300 * ANALYSIS_RATE
    start = max(0, (len(audio) - span) // 2)
    spectrum = np.abs(librosa.stft(audio[start:start + span], hop_length=HOP, n_fft=2048))
    low = spectrum[librosa.fft_frequencies(sr=ANALYSIS_RATE, n_fft=2048) < 250]
    envelope = librosa.onset.onset_strength(S=librosa.amplitude_to_db(low), sr=ANALYSIS_RATE, hop_length=HOP)
    every_beat, every_two = _beat_strength(envelope, period), _beat_strength(envelope, period * 2)
    return every_beat < 0.1 and every_two > 1.4 * every_beat


def _pick_period(envelope, period, drums):
    """Check the first tempo against its relatives (half, two thirds, 3/2, double).

    The first guess leans towards 120 BPM, so a ballad at 53 reads 106 and a fast
    tune at 166 can read 116. A slower relative replaces it only when it repeats
    much more clearly (1.5 times); a faster one (3/2 only) needs a drummer and 1.15
    times, since in classical music fast-moving parts can look like a faster beat
    and funk sixteenths can look like double time. Doubling is left to the
    walking-bass check.
    """
    best, best_score = period, _beat_strength(envelope, period)
    current = best_score
    for factor in (2.0, 1.5, 2 / 3):
        bpm = FRAMES_PER_SECOND * 60.0 / (period * factor)
        if not 35 <= bpm <= 330:
            continue
        candidate = _refine_period(envelope, period * factor)
        score = _beat_strength(envelope, candidate)
        slower = factor > 1
        needed = current * (1.5 if slower else 1.15)
        if (slower or drums >= HAS_DRUMS) and score > needed and score > best_score:
            best, best_score = candidate, score
    return best


def _analyse(audio, offset, hint_bpm, per_bar):
    import librosa
    result = {"start": offset, "end": offset + len(audio) / ANALYSIS_RATE, "bpm": 0.0, "beats": [],
              "locked": False, "downbeat": 0, "double_bpm": None}
    if audio.size < ANALYSIS_RATE:
        return result
    envelope = librosa.onset.onset_strength(y=audio, sr=ANALYSIS_RATE, hop_length=HOP)
    if hint_bpm:
        guess = float(hint_bpm)
    else:
        guess = float(np.atleast_1d(librosa.feature.tempo(onset_envelope=envelope, sr=ANALYSIS_RATE, hop_length=HOP))[0])
    period = _refine_period(envelope, FRAMES_PER_SECOND * 60.0 / guess)
    drums = drum_share(audio)
    if not hint_bpm:
        period = _pick_period(envelope, period, drums)
        if half_time(audio, period):
            period = _refine_period(envelope, period * 2)
    double_period = _refine_period(envelope, period / 2)
    if not hint_bpm and FRAMES_PER_SECOND * 60.0 / double_period <= 330 and walks_double(audio, period, drums):
        # The bass walks twice as fast as the beat first found: that's the tempo.
        period = double_period
        double_period = _refine_period(envelope, period / 2)
    bpm = FRAMES_PER_SECOND * 60.0 / period
    result["bpm"] = float(round(bpm, 2))
    result["double_bpm"] = float(round(FRAMES_PER_SECOND * 60.0 / double_period, 2))
    frames = None
    if drums >= HAS_DRUMS and per_bar % 2 == 0:
        low = _low_onsets(audio)
        frames = _track_by_halves(envelope, low, bpm)
    if frames is None:
        frames = _track(envelope, bpm, flexible=drums < HAS_DRUMS)
    if len(frames) < 4:
        return result
    times = librosa.frames_to_time(frames, sr=ANALYSIS_RATE, hop_length=HOP)
    # No beats during pauses in the music, nor before it starts or after it ends.
    for start, end in _quiet_spans(audio):
        times = times[(times < start) | (times > end)]
    level = librosa.feature.rms(y=audio, hop_length=HOP)[0]
    sounding = np.flatnonzero(level > 0.05 * float(np.percentile(level, 95)))
    if sounding.size:
        times = times[(times >= sounding[0] * HOP / ANALYSIS_RATE - 0.05) & (times <= sounding[-1] * HOP / ANALYSIS_RATE + 0.05)]
    if len(times) < 4:
        return result
    intervals = np.diff(times)
    steady = intervals[intervals < np.median(intervals) * 1.5]
    steadiness = float(np.std(steady) / max(np.median(intervals), 1e-6))
    beat_frames = librosa.time_to_frames(times, sr=ANALYSIS_RATE, hop_length=HOP)
    on_beat = float(np.mean(envelope[np.clip(beat_frames, 0, len(envelope) - 1)]))
    overall = float(np.mean(envelope)) or 1e-6
    result.update(
        locked=bool(steadiness < 0.2 and on_beat / overall > 1.15),
        beats=[round(float(t) + offset, 4) for t in times],
        downbeat=_find_downbeat(audio, times, per_bar),
    )
    return result


def track_beats(pcm_path, hint_bpm=None, per_bar=4, boundaries=None):
    """Return the tempo, beats and downbeat, optionally per tune.

    ``hint_bpm`` (from tap tempo) guides the tracker. ``boundaries`` are times
    between tunes: each part then gets its own tempo and bar lines. ``locked``
    says whether beats really line up with the music. ``double_bpm`` is the
    measured tempo at twice the speed, for fast music first heard at half time.
    ``breaks`` lists likely points between tunes that weren't asked about.
    """
    audio = _load(pcm_path)
    edges = [0.0] + sorted(boundaries or []) + [len(audio) / ANALYSIS_RATE]
    sections = []
    for start, end in zip(edges, edges[1:]):
        piece = audio[int(start * ANALYSIS_RATE):int(end * ANALYSIS_RATE)]
        sections.append(_analyse(piece, start, hint_bpm, per_bar))
    result = dict(sections[0])
    if len(sections) > 1:
        result["sections"] = sections
        result["beats"] = [beat for section in sections for beat in section["beats"]]
        result["locked"] = all(section["locked"] for section in sections)
    else:
        result["breaks"] = find_tune_breaks(audio)
    return result
