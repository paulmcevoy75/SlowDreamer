"""Lead sheet from a selection (owner, 16 Nov, L): one time through a tune's melody with chord symbols.

The melody is one instrument's notes, one at a time; the chords come from every instrument together. A selection a
little longer than the tune (half a bar to a bar extra at either end) is trimmed to whole bars, or the player says
how many bars the tune is."""
from src.features.chords import find_chords
from src.features.instruments import one_note_at_a_time


def bar_lines(beats, bars):
    """Times of every bar line."""
    return [beats[i] for i in sorted(bars) if 0 <= i < len(beats)]


def tune_bounds(lines, start, end, melody, bars_wanted=None):
    """(start, end) on bar lines: the bar lines nearest the selection's ends, less a whole bar at either end with no
    melody note starting in it (the selection's extra). With ``bars_wanted``, that many bars from the start."""
    if len(lines) < 2:
        return start, end
    first = min(range(len(lines)), key=lambda i: abs(lines[i] - start))
    last = min(range(len(lines)), key=lambda i: abs(lines[i] - end))
    onsets = sorted(n[0] for n in melody)

    def played(a, b):
        return any(lines[a] - 0.05 <= t < lines[b] - 0.05 for t in onsets)

    if last <= first:
        last = min(len(lines) - 1, first + 1)
    while last - first > 1 and not played(first, first + 1):
        first += 1
    if bars_wanted:
        last = min(len(lines) - 1, first + int(bars_wanted))
    else:
        while last - first > 1 and not played(last - 1, last):
            last -= 1
    return lines[first], lines[last]


def lead_sheet(melody, everything, beats, bars, start, end, key=0, bars_wanted=None):
    """(melody notes, chords [(seconds, label)], start, end) for the tune in the selection ``start``-``end``.

    ``melody`` is the chosen instrument's notes, ``everything`` every instrument's (for the chords)."""
    inside = [n for n in melody if start - 0.05 <= n[0] < end]
    lo, hi = tune_bounds(bar_lines(beats, bars), start, end, inside, bars_wanted)
    line = [n for n in one_note_at_a_time(sorted(inside)) if lo - 0.05 <= n[0] < hi - 0.05]
    line = [(n[0], min(n[1], hi)) + tuple(n[2:]) for n in line]
    harmony = [n for n in everything if lo - 0.5 <= n[0] < hi]
    chords = [(t, label) for t, label in find_chords(harmony, beats, bars, key) if lo - 0.05 <= t < hi - 0.05]
    return line, chords, lo, hi


def clef_for(notes):
    """Treble for a melody mostly at or above middle C, else bass."""
    pitches = sorted(n[2] for n in notes)
    return "treble" if not pitches or pitches[len(pitches) // 2] >= 57 else "bass"
