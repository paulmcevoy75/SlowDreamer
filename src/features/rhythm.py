"""Writing a line of notes as printed music does (owner, 20 Nov: "standard musical notation, with rests"): every
note and gap gets standard values, split and tied so each beat can be seen, with rests in every gap. No Qt here, so
the score on screen, the PDF and the exports can share it.

Times are in ticks, DIVISIONS to a beat (a beat is a quarter note, or a dotted quarter in 6/8, 9/8 and 12/8).
"""

from src.features.score_export import (COMPOUND_VALUES, DIVISIONS, split_for_tuplets, tuplet_beats,
                                       written_values)

# Plain values in 2/4, 3/4, 4/4: (ticks, name, dots), longest first.
SIMPLE_VALUES = [(1680, "whole", 0), (1260, "half", 1), (840, "half", 0), (630, "quarter", 1), (420, "quarter", 0),
                 (315, "eighth", 1), (210, "eighth", 0), (105, "16th", 0)]
SIXTEENTH = DIVISIONS // 4
DOTTED = {ticks for ticks, _name, dots in SIMPLE_VALUES if dots}


def _allowed(offset, ticks, bar, rest, compound, complete=True):
    """Whether one value of ``ticks`` may start ``offset`` ticks into a bar ``bar`` long, as print writes it:
    nothing hides where a beat falls, except the usual syncopated quarter on an offbeat."""
    beat = DIVISIONS
    end = offset + ticks
    if end > bar:
        return False
    if offset == 0 and end == bar:
        return True  # a whole bar: one note, or a whole rest
    if rest and not compound and (ticks in DOTTED or offset % min(ticks, beat)):
        return False  # rests are never dotted in these meters, and each starts on its own value (16th, eighth...)
    if offset // beat == (end - 1) // beat:
        return True  # inside one beat
    if compound:
        return offset % beat == 0 and end % beat == 0
    middle = bar // 2 if bar == 4 * beat else None  # 4/4: the middle of the bar shows too
    across = middle is not None and offset < middle < end
    if offset % beat:
        # Off the beat and over the next one: only the syncopated quarter (eighth, quarter, eighth) in a tune.
        return not rest and offset % beat == beat // 2 and ticks == beat
    if end % beat:
        return not rest and complete and ticks == beat * 3 // 2  # a whole dotted quarter on any beat, as charts write it
    if rest:
        return ticks == beat or (ticks == 2 * beat and middle is not None and offset in (0, middle))
    return not across or offset == 0


def _plain_pieces(offset, length, bar, rest, compound):
    """[(ticks, name, dots)] for a note or rest ``length`` long, ``offset`` into its bar, not crossing the bar line."""
    table = [(t, n, d) for t, n, d in COMPOUND_VALUES if t >= 70] if compound else SIMPLE_VALUES
    pieces, at, left = [], offset, length
    while left > 0:
        if at == 0 and left == bar and rest:
            pieces.append((left, "whole", 0))  # a bar's rest is a whole rest, in any time
            break
        choice = next(((t, n, d) for t, n, d in table if t <= left and _allowed(at, t, bar, rest, compound, t == left)), None)
        if choice is None:
            if pieces:  # a sliver left over (a time off the grid): it goes with the last piece
                pieces[-1] = (pieces[-1][0] + left,) + pieces[-1][1:]
            else:
                pieces.append((left,) + table[-1][1:])
            break
        pieces.append(choice)
        at += choice[0]
        left -= choice[0]
    return pieces


def spell(events, bar_starts, end, compound=False, even=True):
    """One line of music (one staff), written out.

    ``events`` [(start, length, payload)] in ticks, in order and not overlapping; the gaps between them become
    rests, from ``bar_starts[0]`` to ``end``. ``bar_starts`` are the ticks of every bar line, in order.
    Returns [(start, ticks, payload or None for a rest, name, dots, tuplet, tied)] where ``tuplet`` is (3, 2) for
    a triplet value and ``tied`` says a note carries on into the next piece.
    """
    if not bar_starts:
        return []
    items, time = [], bar_starts[0]
    for start, length, payload in events:
        if start < time or length <= 0:
            continue
        if start > time:
            items.append((time, start - time, None))
        items.append((start, length, payload))
        time = start + length
    if end > time:
        items.append((time, end - time, None))
    # Cut at bar lines.
    lines = list(bar_starts)
    while lines[-1] < end:
        lines.append(lines[-1] + (lines[-1] - lines[-2] if len(lines) > 1 else 4 * DIVISIONS))
    cut = []
    import bisect
    for start, length, payload in items:
        while length > 0:
            index = bisect.bisect_right(lines, start)
            room = lines[index] - start if index < len(lines) else length
            part = min(length, room)
            cut.append((start, part, payload, length > part))
            start += part
            length -= part
    beats = {} if compound else tuplet_beats(cut)
    cut = split_for_tuplets(cut, beats)
    written = []
    for start, length, payload, continues in cut:
        index = max(0, bisect.bisect_right(lines, start) - 1)
        bar_start = lines[index]
        bar = (lines[index + 1] if index + 1 < len(lines) else bar_start + 4 * DIVISIONS) - bar_start
        if not compound and start // DIVISIONS in beats:
            pieces = [(t, n, d, tup) for t, n, d, tup in written_values(start, length, beats, even)]
        else:
            pieces = [(t, n, d, None) for t, n, d in _plain_pieces(start - bar_start, length, bar, payload is None, compound)]
        at = start
        for number, (ticks, name, dots, tuplet) in enumerate(pieces):
            tied = payload is not None and (continues or number < len(pieces) - 1)
            written.append((at, ticks, payload, name, dots, tuplet, tied))
            at += ticks
    return written


def written_ends(onsets, played_ends, smallest=SIXTEENTH, bar_ticks=()):
    """Where each note of a line is written to end, in ticks, from where it starts and where it was let go.

    The end is rounded to the beat for long notes, the eighth for middling ones and the 16th for short ones. A note
    held for most of the time to the next (60%) is written right up to it when less than a beat is left (print writes
    a quarter, not an eighth and a rest, for a quarter played a little detached), but not over a bar line: a gap that
    starts at the bar line is a rest. In quick notes (the next within a beat) only a really short one (under a third
    of the way) leaves a rest: eighths played crisply are still eighths. Never shorter than ``smallest``, and never
    past the next note.
    """
    import bisect
    lines = sorted(bar_ticks)
    ends = []
    for index, (on, off) in enumerate(zip(onsets, played_ends)):
        following = onsets[index + 1] if index + 1 < len(onsets) else None
        held = off - on
        step = max(smallest, DIVISIONS if held >= 1.5 * DIVISIONS else DIVISIONS // 2 if held >= 0.3 * DIVISIONS else SIXTEENTH)
        end = max(on + smallest, on + round(held / step) * step if step == DIVISIONS // 2 and on % step else round(off / step) * step)
        if following is not None:
            gap = following - end
            k = bisect.bisect_left(lines, end)
            line_between = k < len(lines) and lines[k] < following
            enough = 0.35 if following - on <= DIVISIONS else 0.6
            if gap < smallest or (gap <= DIVISIONS and held >= enough * (following - on) and not line_between):
                end = following
            end = min(end, following)
        ends.append(max(end, on + 1))
    return ends


FIT = 0.09  # a beat's notes are all within this much of a beat of its grid to be written on it


def beat_grids(positions, swing=True, compound=False):
    """As played, without quantizing: for each beat (by number), how finely its notes are written: 1 (on the beat),
    2 (eighths), 3 (triplets) or 4 (16ths); in 6/8 and friends 1, 3 (eighths) or 6 (16ths). The coarsest that every
    note in the beat fits, so a chord spread a little or an eighth a little late isn't written as 16ths."""
    by_beat = {}
    for position in positions:
        beat = int(position // 1)
        by_beat.setdefault(beat, []).append(position - beat)
    choices = (1, 3, 6) if compound else (1, 2, 3, 4)
    grids = {}
    for beat, fractions in by_beat.items():
        def error(parts, f):
            if swing and parts == 2 and 0.58 <= f <= 0.72:
                return 0.0
            return abs(f * parts - round(f * parts)) / parts
        grids[beat] = next((parts for parts in choices if all(error(parts, f) <= FIT for f in fractions)), choices[-1])
    return grids


def snap_to(position, parts, swing=True):
    """A time in beats on its beat's grid (``beat_grids``)."""
    beat = position // 1
    fraction = position - beat
    if swing and parts == 2 and 0.58 <= fraction <= 0.72:
        return beat + 0.5
    return beat + round(fraction * parts) / parts
