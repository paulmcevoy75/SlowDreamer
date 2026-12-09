"""Fitting the beats between two downbeats the player set into whole bars (owner, 15 Nov). No Qt here.

Players hold back: at the end of a phrase a chord is held longer than written, and the beat finder, which hears
no beat there, carries the tempo through and counts a beat or two that aren't in the music. The bars after it then
start on the wrong beat. When the player has set a downbeat on each side, the number of beats between them says
how many are too many:

- A hold: one or two beats too many, where no beat was heard (a pink stretch). Those beats are taken out, the bar
  keeps its length, and a fermata goes over the chord held there.
- Anything else (more beats over, a beat missing, or nowhere unheard to put them): those beats are left without
  bar lines, and the bars carry on from the next downbeat the player set.

Downbeats the beat finder only guessed are never fitted this way: its sense of beat 1 isn't reliable enough in
music that holds back (in Shostakovich's 3/4 it often took the long chord on beat 2 for beat 1).
"""
import numpy as np

MAX_HOLD = 2  # beats a held chord can take before it counts as a free stretch


def _runs(indexes):
    """Consecutive beat indexes grouped: [[3, 4], [9]]."""
    runs = []
    for i in indexes:
        if runs and i == runs[-1][-1] + 1:
            runs[-1].append(i)
        else:
            runs.append([i])
    return runs


def fit_between_marks(beats, marks, per_bar_at, unsure=()):
    """(beats kept, fermata times, free spans [(start, end)]) for the player's downbeats ``marks`` (seconds).

    ``per_bar_at(seconds)`` gives the beats in a bar there; ``unsure`` are the stretches where no beat was heard.
    A fermata time is the beat the held chord sounds on; a free span runs from a bar line counted on from the
    downbeat before to one counted back from the downbeat after, with no bar lines in between.
    """
    beats = [float(b) for b in beats]
    if len(beats) < 3 or len(marks) < 2:
        return beats, [], []
    array = np.asarray(beats)
    at = sorted(set(int(np.argmin(np.abs(array - t))) for t in marks))
    heard_not = [i for i, t in enumerate(beats) if any(s <= t <= e for s, e in unsure)]
    removed, fermatas, free = set(), [], []
    for a, b in zip(at, at[1:]):
        per = max(1, int(per_bar_at(beats[a]) or 4))
        extra = (b - a) % per
        if extra == 0:
            continue
        inside = [i for i in heard_not if a < i < b]
        runs = _runs(inside)
        run = max(runs, key=lambda r: (len(r), r[-1])) if runs else []
        if extra <= MAX_HOLD and len(run) >= extra:
            # The held chord is on the beat before the unheard stretch; the last beats of the stretch go.
            drop = run[-extra:]
            removed.update(drop)
            fermatas.append(beats[run[0] - 1])
        else:
            lo = run[0] if run else b - extra
            hi = run[-1] + 1 if run else b
            first = a + per * ((lo - a) // per)
            last = b - per * ((b - hi) // per)
            if first < last:
                free.append((beats[first], beats[last]))
    kept = [t for i, t in enumerate(beats) if i not in removed]
    return kept, fermatas, free
