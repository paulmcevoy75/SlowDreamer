"""Finding the beat over a whole track, following the band as it speeds up and slows down. No Qt here.

Two steps:

1. A trained network (Beat This!, Foscarin, Schlüter and Widmer, JKU Linz 2024, MIT
   licence) listens to the whole track and says, 50 times a second, how likely a beat
   and a downbeat are there. It hears beats the way people do, from the whole band,
   not just from loud spikes.
2. Our own follower turns that into one steady chain of beats: it weighs every tempo
   and every position in the beat at once and keeps the most likely path, where the
   tempo may only drift a little from one beat to the next. So it can't slip a beat
   when the network is unsure for a moment, and it still follows a band that speeds
   up or slows down. Bars come from the downbeat likelihood the same way.

Players' taps and set downbeats then correct it (see main_window).
"""

import numpy as np

NET_FPS = 50          # the network's frames per second
FPS = 100             # the follower's (finer, so fast tunes get many steps per beat)
MIN_BPM, MAX_BPM = 40.0, 400.0
DRIFT = 0.04          # how far the tempo may move in one beat: ±4% (only with good reason)
ANCHOR = 200.0        # a beat the player gave: the chain must pass through it
GUIDE = 12.0          # a beat moved to agree with the player's taps: stronger than anything heard
HIT, MISS = 3.0, 0.4  # a beat on one of the network's peaks scores HIT; one on nothing costs MISS
CLEAR_LEVEL = 0.6     # strongest moments this likely: the beat is clearly heard
UNSURE_LEVEL = 0.3    # below this the beat there is only carried through: pink
SAMPLE_RATE = 22050   # what the network listens at

_model = None


def _network():
    global _model
    if _model is None:
        from beat_this.inference import Audio2Frames
        from src.core.system import beat_model_path
        _model = Audio2Frames(checkpoint_path=str(beat_model_path()), device="cpu", float16=False)
    return _model


def activations(audio, rate=SAMPLE_RATE):
    """(beat, downbeat) likelihoods, 0 to 1, at NET_FPS, for mono audio at ``rate``."""
    import torch
    with torch.inference_mode():
        beat, down = _network()(np.asarray(audio, np.float32), rate)
    sigmoid = lambda x: 1.0 / (1.0 + np.exp(-x.cpu().numpy().astype(np.float64)))
    return sigmoid(beat), sigmoid(down)


def _upsample(values, factor):
    n = len(values)
    return np.interp(np.arange(n * factor) / factor, np.arange(n), values)


def follow(beat_prob, min_bpm=MIN_BPM, max_bpm=MAX_BPM, drift=DRIFT, fps=FPS, start=0, end=None, refine=True, anchors=(), replaced=(), free=()):
    """Beat times (seconds) from beat likelihoods at ``fps``: the most likely steady chain.

    A state is (period, frames since the last beat). Time moves through a beat one
    frame at a time; at the end of each beat the period may change a little. The
    likelihood of a beat state is the network's; of the rest, the chance of no beat.
    """
    a = np.clip(np.asarray(beat_prob, np.float64)[start:end], 1e-6, 1 - 1e-6)
    frames = len(a)
    if frames < 4:
        return np.array([])
    periods = np.arange(int(np.floor(60.0 * fps / max_bpm)), int(np.ceil(60.0 * fps / min_bpm)) + 1)
    sizes = periods
    starts = np.concatenate([[0], np.cumsum(sizes)[:-1]])
    ends = starts + sizes - 1
    total = int(sizes.sum())
    phase = np.concatenate([np.arange(p) for p in periods])
    beat_state = phase == 0  # the frame the beat falls on; every other frame should have none
    # Moving between periods at a beat: likely when small, impossible beyond the drift.
    reach = max(1, int(np.ceil(drift * periods.max())))
    offsets = np.arange(-reach, reach + 1)
    source = np.arange(len(periods))[:, None] + offsets[None, :]
    valid = (source >= 0) & (source < len(periods))
    source = np.clip(source, 0, len(periods) - 1)
    ratio = periods[source] / periods[:, None]
    change = np.abs(np.log(ratio))
    # A fast beat is only a few frames long, so it may always move by one frame, whatever the percent.
    allowed = np.maximum(drift, 1.05 / periods[:, None])
    transition = np.where(valid & (change <= allowed), -0.5 * (change / (allowed / 2.5)) ** 2, -np.inf)
    # Keeping the tempo costs nothing at any tempo (a per-beat fee would make doubling the beats cheaper).

    # The evidence: the network's own beat peaks (its strongest moment within 70 ms, above even
    # odds), each spread over a frame or so. A beat on a peak scores HIT, a beat where there is
    # none costs MISS, and the steady-tempo pull fills in missing beats and passes over stray ones.
    # (Scoring the raw likelihood instead let broad, flat-topped stretches pull in extra beats.)
    peaks = beat_peaks(a, fps)
    log_beat = HIT * peaks - MISS * (1.0 - peaks)
    log_none = np.zeros_like(a)
    # Where the network hears little beat (a drum solo, a quiet stretch), the evidence counts less and
    # the steady-tempo pull carries the beat through at the same tempo instead of drifting.
    log_beat *= np.clip(local_level(a, fps) / CLEAR_LEVEL, 0.0, 1.0)
    # Stretches the player corrected: only the corrected beats count there, not what was heard.
    for lo, hi in replaced:
        a_lo, a_hi = max(0, int(lo * fps) - start), min(frames, int(np.ceil(hi * fps)) - start)
        if a_lo < a_hi:
            log_beat[a_lo:a_hi] = -MISS
    # The player's own beats (taps, set downbeats) outweigh everything: the chain goes through them.
    for anchor in anchors:
        seconds, strength = anchor if isinstance(anchor, (tuple, list)) else (anchor, ANCHOR)
        frame = int(round(seconds * fps)) - start
        if -1 <= frame <= frames:
            for step, weight in ((-1, 0.6), (0, 1.0), (1, 0.6)):
                if 0 <= frame + step < frames:
                    log_beat[frame + step] += strength * weight
    score = np.where(beat_state, log_beat[0], log_none[0])
    # Any start: equally likely tempo and position. (Score already holds frame 0.)
    # Just after a beat the player placed, the beat may start again at any tempo and phase: the
    # music may not agree with the place it was put, and it shouldn't have to bend to get back.
    free_frames = {int(round(t * fps)) - start + k for t in free for k in (-1, 0, 1)}
    pointers = np.empty((frames, len(periods)), np.int16)
    rows = np.arange(len(periods))
    for t in range(1, frames):
        last = score[ends]                        # each period at the end of its beat
        candidates = last[source] + transition    # (period, change)
        best = np.argmax(candidates, axis=1)
        moved = np.empty(total)
        moved[1:] = score[:-1]                    # one frame further into the beat
        moved[starts] = candidates[rows, best]
        pointers[t] = source[rows, best].astype(np.int16)
        if t in free_frames:
            anywhere = int(np.argmax(last))
            better = last[anywhere] > moved[starts]
            moved[starts[better]] = last[anywhere]
            pointers[t, better] = anywhere
        score = moved + np.where(beat_state, log_beat[t], log_none[t])
    # Back from the most likely final state, noting where each beat began.
    state = int(np.argmax(score))
    index = int(np.searchsorted(starts, state, side="right") - 1)
    position = state - starts[index]
    beats = []
    t = frames - 1
    while t >= 0:
        if position == 0:
            beats.append(t)
            if t == 0:
                break
            index = int(pointers[t, index])
            position = periods[index] - 1
        else:
            position -= 1
        t -= 1
    beats = np.array(beats[::-1], np.float64)
    if not refine:
        return (beats + start) / fps
    # Each beat to the peak of the likelihood right around it (finer than a frame).
    refined = []
    for frame in beats.astype(int):
        lo, hi = max(1, frame - 1), min(frames - 2, frame + 1)  # a small nudge only: the path is already steady
        if lo >= hi:
            refined.append(frame)
            continue
        peak = lo + int(np.argmax(a[lo:hi + 1]))
        y0, y1, y2 = a[peak - 1], a[peak], a[peak + 1]
        bend = y0 - 2 * y1 + y2
        refined.append(0.5 * frame + 0.5 * (peak + (float(np.clip(0.5 * (y0 - y2) / bend, -0.5, 0.5)) if bend < -1e-9 else 0.0)))
    return (np.array(refined) + start) / fps


def beat_peaks(a, fps):
    """1 on each of the network's beat peaks (as its own peak picking finds them), fading over a frame or two."""
    a = np.asarray(a, np.float64)
    half = max(1, int(round(0.035 * fps)))
    padded = np.pad(a, half, mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(padded, 2 * half + 1)
    is_peak = (a >= windows.max(axis=1)) & (a > 0.5)
    # A flat top gives several equal frames: keep the middle one.
    frames = np.flatnonzero(is_peak)
    keep, group = [], [frames[0]] if len(frames) else []
    for f in frames[1:]:
        if f - group[-1] <= 1:
            group.append(f)
        else:
            keep.append(group[len(group) // 2]); group = [f]
    if group:
        keep.append(group[len(group) // 2])
    spread = np.zeros_like(a)
    width = max(1.0, 0.012 * fps)
    for f in keep:
        lo, hi = max(0, f - 3 * int(width) - 1), min(len(a), f + 3 * int(width) + 2)
        x = np.arange(lo, hi)
        spread[lo:hi] = np.maximum(spread[lo:hi], np.exp(-0.5 * ((x - f) / width) ** 2))
    return spread


def local_level(a, fps, seconds=4.0):
    """How clearly the network hears beats around each frame: the average of its strongest
    moments (top fifth) over a few seconds, so a slow piece's few strong beats count as clear."""
    a = np.asarray(a, np.float64)
    width = max(1, int(seconds * fps))
    hop = max(1, fps // 4)
    centres = np.arange(0, len(a), hop)
    values = []
    for c in centres:
        window = a[max(0, c - width // 2):c + width // 2 + 1]
        values.append(np.mean(np.sort(window)[-max(1, len(window) // 5):]))
    return np.interp(np.arange(len(a)), centres, values)


def unsure_spans(beat_prob, fps, beats):
    """Stretches (start, end seconds) where the network hears little beat: shown pink, the beat there is a guess."""
    level = local_level(beat_prob, fps)
    weak = level < UNSURE_LEVEL
    spans, start = [], None
    for frame, flag in enumerate(weak):
        if flag and start is None:
            start = frame
        elif not flag and start is not None:
            spans.append((start, frame))
            start = None
    if start is not None:
        spans.append((start, len(weak)))
    first, last = (beats[0], beats[-1]) if len(beats) else (0, 0)
    return [(max(a / fps, first), min(b / fps, last)) for a, b in spans if b - a >= 2 * fps and b / fps > first and a / fps < last]


def _trim_silence(beats, beat_prob, fps):
    """No beats before the music starts or after it ends: drop the outer beats the network doesn't hear."""
    heard = np.array([beat_prob[min(len(beat_prob) - 1, int(round(t * fps)))] for t in beats])
    strong = np.flatnonzero(heard > 0.3)
    if not len(strong):
        return beats
    return beats[strong[0]:strong[-1] + 1]


LEAD_IN_LEVEL = 0.05  # the first sound: the first 10 ms this loud against the opening's loud moments (about -26 dB)


def first_sound(samples, rate, until):
    """When the first sound starts (seconds), looking only up to ``until``; None if nothing is heard before then."""
    if samples is None or until <= 0:
        return None
    hop = max(1, int(rate * 0.01))
    stop = min(len(samples), int((until + 1.0) * rate) + hop)
    if stop < hop:
        return None
    head = np.asarray(samples[:stop - stop % hop], dtype=np.float32).reshape(-1, hop)
    level = np.sqrt((head ** 2).mean(axis=1))
    loud = float(np.percentile(level, 95)) if len(level) else 0.0
    if loud <= 1e-5:
        return None
    sounding = np.flatnonzero(level > max(1e-4, LEAD_IN_LEVEL * loud))
    return float(sounding[0] * hop / rate) if len(sounding) else None


def lead_in(beats, sound_at, most):
    """Beats added before the first, a beat apart, until one is at or before the first sound (owner, 1 Dec 2026: "place
    beat markers as far as they need to be to enclose the first sound on the track, even if it's not a full measure,
    so you can loop the very beginning"). At most ``most`` beats (a bar), never before the start of the track.
    Returns (beats, how many were added)."""
    beats = [float(t) for t in beats]
    if sound_at is None or len(beats) < 3:
        return beats, 0
    period = float(np.median(np.diff(beats[:5])))
    added = 0
    while beats[0] > sound_at + 0.03 and added < most and period > 0:
        earlier = beats[0] - period
        if earlier < -0.5 * period:
            break
        beats.insert(0, max(0.0, earlier))
        added += 1
    return beats, added


AFTER_GAP = 2.0  # classical: a note starting right after an empty beat is that much likelier to be beat 1
AFTER_HOLD = 1e-4  # classical: how easily the bar count starts again just after a stretch where no beat was heard
CLASSICAL_FASTEST = 220.0  # classical: a beat faster than this is a subdivision; every other one is kept
HARMONY = 1.0  # experimental: how much a change of harmony at a beat (chords change at bar lines) says it is beat 1
CLASSICAL_UNHEARD = 0.85  # classical: the share of the music where no beat is heard before the notes may double it


def onset_tempo(onsets, low=40.0, high=240.0):
    """The tempo (bpm) the note starts repeat at most clearly: their autocorrelation at the beat and its multiples."""
    starts = np.asarray(onsets, float)
    if len(starts) < 16:
        return None
    rate = 100
    curve = np.zeros(int(starts.max() * rate) + 10)
    np.add.at(curve, (starts * rate).astype(int), 1.0)
    curve = np.convolve(np.minimum(curve, 3.0), np.exp(-0.5 * (np.arange(-4, 5) / 1.5) ** 2), mode="same")
    curve -= curve.mean()
    ac = np.correlate(curve, curve, mode="full")[len(curve) - 1:]
    lags = np.arange(len(ac))
    best, score = None, -np.inf
    for bpm in np.arange(low, high, 0.5):
        lag = 60.0 * rate / bpm
        s = sum(np.interp(lag * m, lags, ac) / m for m in (1, 2, 3, 4)) * np.exp(-0.5 * np.log2(bpm / 100.0) ** 2)
        if s > score:
            best, score = float(bpm), s
    return best


def notes_double(beats, onsets, unheard):
    """Classical: is the found beat half the music's? Only where the network hears hardly any beat (``unheard`` share
    at least CLASSICAL_UNHEARD), the note starts repeat at twice its tempo, and as many notes start halfway between
    beats as on them. Shostakovich Op. 87 (owner, 16 Nov): Fugues 10, 20 and 22 (written at half their note values)
    come out right, and none of the other 45 pieces changes."""
    if unheard < CLASSICAL_UNHEARD or len(beats) < 8 or not onsets:
        return False
    found = 60.0 / float(np.median(np.diff(beats)))
    tempo = onset_tempo(onsets)
    if not tempo or not 1.9 <= tempo / found <= 2.1:  # Fugue 4 (2.14) is played slower, not in half time
        return False
    starts = np.sort(np.asarray(onsets, float))
    def share(position):
        hits = 0
        for a, b in zip(beats[:-1], beats[1:]):
            t, w = a + position * (b - a), 0.08 * (b - a)
            j = np.searchsorted(starts, t - w)
            hits += j < len(starts) and starts[j] < t + w
        return hits / (len(beats) - 1)
    on = share(0.0)
    return on > 0 and share(0.5) >= 0.97 * on




def harmony_change(beats, notes, half=2):
    """How much the found notes' harmony over the next half bar differs from the last one, at each beat (0..1).

    Chords change at bar lines, so a big change points to beat 1 (owner, 15 Nov). Checked against the lead sheets:
    on Autumn Leaves, Bright Size Life and Bye-Ya the change is biggest on the real beat 1."""
    beats = np.asarray(beats, float)
    chroma = np.zeros((len(beats), 12))
    for start, end, midi, confidence in notes:
        if confidence < 0.3:
            continue
        i = max(0, int(np.searchsorted(beats, start, side="right")) - 1)
        while i < len(beats) - 1 and beats[i] < end:
            overlap = min(end, beats[i + 1]) - max(start, beats[i])
            if overlap > 0:
                chroma[i, int(midi) % 12] += overlap * confidence * (1.5 if midi < 55 else 1.0)
            i += 1
    change = np.zeros(len(beats))
    for i in range(half, len(beats) - half):
        before, after = chroma[i - half:i].sum(axis=0), chroma[i:i + half].sum(axis=0)
        a, b = np.linalg.norm(before), np.linalg.norm(after)
        if a > 0 and b > 0:
            change[i] = 1.0 - float(before @ after) / (a * b)
    return change


def downbeat_index(beats, down_prob, per_bar=4, fps=NET_FPS, onsets=None, after_hold=None, harmony=None):
    """Which beats are beat 1, for bars of ``per_bar``: the positions the downbeat likelihood favours.

    The count keeps going with a strong pull, and starts again only where the network clearly
    hears a new beat 1 for a while (an odd bar, a new tune). Returns (index of the first beat 1,
    [indexes where the count starts again]).

    Classical beat finding (Analyze, owner 15 Nov) adds what the music itself says: ``onsets`` (seconds the
    found notes start) make a note starting right after a beat where nothing started likelier to be beat 1, and
    ``after_hold`` (a flag per beat: just after a stretch where no beat was heard) lets the count start again
    there more easily, as a held chord often takes beats the music doesn't have. On Shostakovich's 3/4 Prelude
    No. 1 (the network took its long chord on beat 2 for beat 1): 28 to 38 bars of 68 in step with the score.
    """
    if len(beats) < per_bar:
        return 0, []
    near = np.array([down_prob[max(0, int(round(t * fps)) - 2):int(round(t * fps)) + 3].max(initial=0.0) for t in beats])
    if onsets is not None and len(onsets):
        starts = np.sort(np.asarray(onsets, float))
        def starts_at(t):
            i = np.searchsorted(starts, t - 0.12)
            return i < len(starts) and starts[i] < t + 0.12
        on = np.array([starts_at(t) for t in beats])
        after_gap = on & np.concatenate([[True], ~on[:-1]])
        near = np.where(after_gap, near * AFTER_GAP + 0.3, near)
    if harmony is not None and len(harmony) == len(near):
        near = near * (1 + HARMONY * np.asarray(harmony)) + 0.15 * HARMONY * np.asarray(harmony)
    near = np.clip(near, 1e-4, 1 - 1e-4)
    on, off = np.log(near), np.log(1 - near)
    # Viterbi over the position in the bar, which advances by one each beat; a restart costs a lot.
    restart = np.log(1e-12)
    restarts_at = np.full(len(beats), restart) if after_hold is None else np.where(np.asarray(after_hold, bool), np.log(AFTER_HOLD), restart)
    n = len(beats)
    score = np.where(np.arange(per_bar) == 0, on[0], off[0])
    pointers = np.zeros((n, per_bar), np.int8)
    for i in range(1, n):
        carried = np.roll(score, 1)               # position k came from k-1
        reset = score.max() + restarts_at[i]       # or the count starts again at 1 here
        new = carried.copy()
        pointers[i] = (np.arange(per_bar) - 1) % per_bar
        if reset > carried[0]:
            new[0] = reset
            pointers[i, 0] = -1 - int(np.argmax(score))
        score = new + np.where(np.arange(per_bar) == 0, on[i], off[i])
    position = int(np.argmax(score))
    positions = np.empty(n, int)
    for i in range(n - 1, -1, -1):
        positions[i] = position
        pointer = pointers[i, position]
        position = -1 - pointer if pointer < 0 else pointer
    ones = np.flatnonzero(positions == 0)
    first = int(ones[0]) if len(ones) else 0
    # Where the count starts again (an odd bar, a new tune): the beat that becomes beat 1 there.
    restarts = [int(b) for a, b in zip(ones, ones[1:]) if b - a != per_bar]
    return first, restarts


def tap_groups(taps, gap=4.0):
    """Taps split where the player stopped for a while: each group corrects its own stretch."""
    groups = []
    for t in sorted(taps):
        if groups and t - groups[-1][-1] <= gap:
            groups[-1].append(t)
        else:
            groups.append([t])
    return [g for g in groups if len(g) >= 2]


def agree_with_taps(beats, taps_list, unsure=()):
    """The heard beats, made to agree with each group of the player's taps over its whole stretch.

    Where the taps disagree with what was heard (half a beat off, or twice or half as fast), the
    stretch around them (up to an unsure part, another group of taps, or the end) is shifted,
    thinned or filled in to match. Returns ((time, strength) guides, the stretches they cover) for ``follow``.
    """
    beats = np.asarray(beats, np.float64)
    if len(beats) < 4:
        return [], []
    groups = tap_groups(taps_list)
    guides, stretches = [], []
    for number, taps in enumerate(groups):
        taps = np.asarray(taps)
        lo, hi = taps[0], taps[-1]
        # The stretch: out to the nearest unsure part or the next group of taps.
        left = max([e for s, e in unsure if e <= lo] + [groups[number - 1][-1] if number else beats[0] - 1])
        right = min([s for s, e in unsure if s >= hi] + [groups[number + 1][0] if number + 1 < len(groups) else beats[-1] + 1])
        inside = beats[(beats > left) & (beats < right)]
        near = beats[(beats >= lo - 2) & (beats <= hi + 2)]
        if len(inside) < 2 or len(near) < 2:
            continue
        heard = float(np.median(np.diff(near)))
        tapped = float(np.median(np.diff(taps)))
        ratio = tapped / heard
        if 1.7 < ratio < 2.3:      # the player's beat is half as fast: every other heard beat
            index = int(np.argmin(np.abs(inside - taps[0])))
            inside = inside[index % 2::2]
            heard *= 2
        elif 0.43 < ratio < 0.59:  # twice as fast: a beat between each pair
            inside = np.sort(np.concatenate([inside, (inside[:-1] + inside[1:]) / 2]))
            heard /= 2
        elif not 0.85 < ratio < 1.18:
            continue               # some other relation: the taps alone guide it there
        # Half a beat off (or any part of one): shift the stretch by how far off the taps are.
        offsets = []
        for t in taps:
            k = int(np.argmin(np.abs(inside - t)))
            offsets.append(t - inside[k])
        shift = float(np.median(offsets))
        if abs(shift) > 0.15 * heard:
            inside = inside + shift
        guides += [(float(t), GUIDE) for t in inside]
        stretches.append((float(inside[0]) - 0.5 * heard, float(inside[-1]) + 0.5 * heard))
    return guides, stretches


def resample_to_net(samples, rate):
    """Mono samples at ``rate`` to the network's rate."""
    if rate == SAMPLE_RATE:
        return np.asarray(samples, np.float32)
    from scipy.signal import resample_poly
    from math import gcd
    g = gcd(int(rate), SAMPLE_RATE)
    return resample_poly(np.asarray(samples, np.float32), SAMPLE_RATE // g, int(rate) // g).astype(np.float32)


def track(audio, rate=SAMPLE_RATE, per_bar=4, report=None, anchors=(), saved=None, fixed=(), replaced=(), onsets=None, classical=False,
          notes=None, experimental=False):
    """The whole track: {"beats", "bpm", "downbeat" (index of the first beat 1), "unsure" [(start, end)]}.

    ``saved`` is a file for the network's likelihoods: listened to once, then reused, so the player's
    corrections are followed again in a second or two: ``anchors`` are taps (runs of them correct
    their whole stretch), ``fixed`` single beats the player put somewhere (a dragged beat, a beat 1).
    """
    import os
    likelihoods = None
    if saved and os.path.isfile(saved):
        try:
            likelihoods = np.load(saved)
        except (OSError, ValueError):
            likelihoods = None
    if likelihoods is None:
        beat_prob, down_prob = activations(resample_to_net(audio, rate), SAMPLE_RATE)
        likelihoods = np.stack([beat_prob, down_prob])
        if saved:
            try:
                partial = saved + ".partial.npy"
                np.save(partial, likelihoods)
                os.replace(partial, saved)
            except OSError:
                pass
    beat_prob, down_prob = likelihoods
    if report:
        report(0.6)
    fine = _upsample(beat_prob, FPS // NET_FPS)
    beats = music = _trim_silence(follow(fine), fine, FPS)
    if (len(anchors) or len(fixed) or len(replaced)) and len(beats) >= 4:
        # The player's taps: the whole stretch around them agrees; the beat goes through each tap and each fixed beat.
        guides, stretches = agree_with_taps(beats, anchors, unsure_spans(fine, FPS, beats)) if len(anchors) else ([], [])
        beats = follow(fine, anchors=guides + [(float(t), ANCHOR) for t in list(anchors) + list(fixed)],
                       replaced=list(stretches) + [tuple(span) for span in replaced], free=list(fixed))
        given = list(anchors) + list(fixed)
        # No beats in the silence before and after the music (where the first pass found the music starts and
        # ends: the corrected beats may sit off the music's own beats), but never cut off a beat the player gave.
        lo, hi = min([music[0]] + given), max([music[-1]] + given)
        beats = beats[(beats >= lo - 0.05) & (beats <= hi + 0.05)]
    if report:
        report(0.95)
    if len(beats) < 2:
        return {"beats": [], "bpm": None, "downbeat": 0, "restarts": [], "unsure": []}
    if classical and len(beats) > 8 and np.median(np.diff(beats)) < 60.0 / CLASSICAL_FASTEST:
        # Classical music is hardly ever written with a beat this fast: it's the eighths or sixteenths (owner, 15 Nov:
        # Shostakovich's Prelude 2, half note = 92, came out at 347). Every other beat: the half with more beat 1s.
        def ones(k):
            return sum(down_prob[max(0, int(round(t * NET_FPS)) - 2):int(round(t * NET_FPS)) + 3].max(initial=0.0) for t in beats[k::2])
        beats = beats[int(ones(1) > ones(0))::2]
    if (classical and not (len(anchors) or len(fixed) or len(replaced)) and onsets is not None and len(beats) > 8
            and np.median(np.diff(beats)) >= 60.0 / CLASSICAL_FASTEST * 2):
        span = max(1e-6, float(beats[-1] - beats[0]))
        unheard = sum(b - a for a, b in unsure_spans(fine, FPS, beats)) / span
        if notes_double(beats, onsets, unheard):
            beats = np.sort(np.concatenate([beats, (beats[:-1] + beats[1:]) / 2]))
    after_hold = None
    if classical or experimental:
        # Beats within three of one where no beat was heard: the bar count may start again there.
        heard = np.array([fine[max(0, int(round(t * FPS)) - 4):int(round(t * FPS)) + 5].max(initial=0.0) for t in beats])
        last, after_hold = -99, np.zeros(len(beats), bool)
        for i, level in enumerate(heard):
            if level < 0.3:
                last = i
            after_hold[i] = 0 < i - last <= 3
    harmony = harmony_change(beats, notes) if experimental and notes else None
    first, restarts = downbeat_index(beats, down_prob, per_bar, onsets=onsets if classical or experimental else None,
                                     after_hold=after_hold, harmony=harmony)
    return {"beats": [float(b) for b in beats], "bpm": float(60.0 / np.median(np.diff(beats))), "downbeat": int(first),
            "restarts": [float(beats[i]) for i in restarts],
            "unsure": [(float(a), float(b)) for a, b in unsure_spans(fine, FPS, beats)]}


def track_file(pcm_path, per_bar=4, anchors=(), saved=None, fixed=(), replaced=(), onsets=None, classical=False, notes=None,
               experimental=False, report=None):
    """The worker's job: the app's decoded track (mono float32 at 44.1 kHz on disk)."""
    audio = None
    import os
    if not (saved and os.path.isfile(saved)):
        audio = np.memmap(pcm_path, dtype=np.float32, mode="r")
    return track(audio, 44100, per_bar, report, anchors, saved, fixed, replaced, onsets, classical, notes, experimental)
