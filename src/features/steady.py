"""Keeping the beat through stretches where the band plays across it (owner, 20 Nov, Chick Corea's "Matrix": "the band
plays some crazy stuff over the rhythm but the beat stays the same... if further along the track it retains the same
beat, the program needs to think if the players were keeping the rhythm the whole time").

The beat finder follows what it hears, so over cross-rhythms its beats wander (a few beats running 5-10% slow or fast)
and can gain or lose a beat. Here, each wandering stretch is checked against the steady pulse either side of it: when
the beats after it land where that same pulse, carried straight through, would put them, the band kept time all along,
and the stretch gets even beats (as many as the steady pulse fits). Where the pulse really changed (the beats after
don't fit, or the tempo before and after differ), it is left as found.
"""
import numpy as np

WANDER = 0.05  # a gap more than 5% off the local pulse counts as wandering
JOIN = 4  # wandering stretches this few steady beats apart are one stretch
SIDE = 8  # steady beats either side that give the pulse
FIT = 0.15  # the stretch must span a whole number of steady beats, give or take 15% of a beat
SAME_TEMPO = 0.04  # the pulse before and after must agree within 4%
LONGEST = 64  # beats; longer stretches are left alone


def _local_pulse(gaps, i, side=16):
    lo, hi = max(0, i - side), min(len(gaps), i + side + 1)
    return float(np.median(gaps[lo:hi]))


def wandering_stretches(beats):
    """(first beat, last beat) index pairs around stretches whose gaps wander from the local pulse."""
    beats = np.asarray(beats, dtype=float)
    if len(beats) < 2 * SIDE + 4:
        return []
    gaps = np.diff(beats)
    off = np.array([abs(g / _local_pulse(gaps, i) - 1) for i, g in enumerate(gaps)])
    marked = np.nonzero(off > WANDER)[0]
    stretches = []
    for i in marked:
        if stretches and i - stretches[-1][1] <= JOIN:
            stretches[-1][1] = i
        else:
            stretches.append([i, i])
    # gap i lies between beats i and i+1: the stretch runs from the beat before its first gap to the beat after its last
    return [(a, b + 1) for a, b in stretches]


def bridge(beats, keep=()):
    """Beats with each wandering stretch made even where the band evidently kept time. ``keep``: times the player set
    (taps, beat 1s, dragged beats); a stretch holding one is left as it is. Returns (beats, stretches bridged)."""
    beats = [float(b) for b in beats]
    if len(beats) < 2 * SIDE + 4:
        return beats, []
    out = list(beats)
    done = []
    keep = sorted(float(k) for k in keep or ())
    # Later stretches first, so indexes before them stay valid when a stretch gains or loses a beat.
    for a, b in reversed(wandering_stretches(beats)):
        a, b = a - 1, b + 1  # anchored a beat further out, on beats that didn't wander (a nudged beat shows in only one gap)
        if b - a > LONGEST or a < SIDE or b + SIDE >= len(beats):
            continue
        start, end = beats[a], beats[b]
        if any(start + 0.02 < k < end - 0.02 for k in keep):
            continue
        before = float(np.median(np.diff(beats[a - SIDE:a + 1])))
        after = float(np.median(np.diff(beats[b:b + SIDE + 1])))
        if abs(before / after - 1) > SAME_TEMPO:
            continue  # the tempo really changed
        pulse = (before + after) / 2
        count = round((end - start) / pulse)
        if count < 1 or abs((end - start) / pulse - count) > FIT:
            continue  # the beats after don't sit on the same pulse: not kept straight through
        even = list(np.linspace(start, end, count + 1))
        out[a:b + 1] = even
        done.append((start, end, b - a, count))
    return out, list(reversed(done))


WITHIN = 60.0  # seconds: a beat 1 that moves and comes back within this long never really moved


def drop_returning_restarts(beats, downbeat, restarts, per_bar, within=WITHIN):
    """The bar count restarting where the band plays across the bar and then lands back on the same beat 1 (owner,
    20 Nov, "Matrix": the beat finder moved beat 1 by one beat and, a chorus later, by three more: back where it was).
    Two to four restarts in a row whose shifts add up to whole bars (within ``within`` seconds each) are all dropped;
    so is a restart that doesn't shift the count at all. Returns the restarts kept."""
    beats = list(beats)
    if not restarts or per_bar < 2 or len(beats) < 2:
        return list(restarts or [])
    index = lambda t: int(np.argmin(np.abs(np.asarray(beats) - t)))
    kept = sorted(float(t) for t in restarts)
    changed = True
    while changed:
        changed = False
        origin = int(downbeat or 0)
        shifts = []
        for t in kept:
            i = index(t)
            shifts.append((i - origin) % per_bar)
            origin = i
        for k, (t, shift) in enumerate(zip(kept, shifts)):
            if shift == 0:  # restarting on a beat 1 the count already had
                del kept[k]
                changed = True
                break
            # Two, three or four restarts in a row that add up to whole bars within the time allowed: moved and came
            # back, so the band kept the bar all along.
            for run in (2, 3, 4):
                if k + run <= len(kept) and sum(shifts[k:k + run]) % per_bar == 0 and kept[k + run - 1] - t <= within * (run - 1):
                    del kept[k:k + run]
                    changed = True
                    break
            if changed:
                break
    return kept
