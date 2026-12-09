"""Turning found notes into written music: MusicXML (opens in MuseScore, Finale,
Sibelius, Dorico and Guitar Pro) and quantized MIDI. No Qt here.

Notes are (start seconds, end seconds, midi). Times are placed on the beat grid
found by Beat, so bars line up with the recording even when the band speeds up
or slows down; without a beat, a steady grid at the given tempo is used.
"""

import bisect
from xml.sax.saxutils import escape

from src.features.midi import write_midi
from src.features.notation import COMPOUND_PARTS, snap_beat, snap_in_beat, spell, triplet_beats

NATURAL_SEMITONES = [0, 2, 4, 5, 7, 9, 11]
LETTERS = "CDEFGAB"
# Note values in beats (a beat is a quarter note), longest first: (beats, name, dots, tuplet).
# A tuplet (3, 2) means three in the time of two.
VALUES = [(4.0, "whole", 0, None), (3.0, "half", 1, None), (2.0, "half", 0, None), (1.5, "quarter", 1, None),
          (1.0, "quarter", 0, None), (0.75, "eighth", 1, None), (2 / 3, "quarter", 0, (3, 2)), (0.5, "eighth", 0, None),
          (0.4, "eighth", 0, (5, 4)), (0.375, "16th", 1, None), (1 / 3, "eighth", 0, (3, 2)), (2 / 7, "16th", 0, (7, 4)),
          (0.25, "16th", 0, None), (0.2, "16th", 0, (5, 4)), (1 / 6, "16th", 0, (3, 2)), (1 / 7, "16th", 0, (7, 4)),
          (0.125, "32nd", 0, None)]
DIVISIONS = 420  # per beat: every value above is a whole number of these
# In 6/8, 9/8 and 12/8 a beat is a dotted quarter, so an eighth note is a third of DIVISIONS: (ticks, name, dots).
COMPOUND_VALUES = [(1680, "whole", 1), (1120, "whole", 0), (840, "half", 1), (560, "half", 0), (420, "quarter", 1), (280, "quarter", 0),
                   (210, "eighth", 1), (140, "eighth", 0), (105, "16th", 1), (70, "16th", 0), (35, "32nd", 0)]
COMPOUND_QUARTER = 280  # MusicXML's divisions per quarter note there


class Grid:
    """Converts seconds to beats and back, along the found beats or a steady tempo."""

    def __init__(self, beats=None, bpm=None, origin=0.0):
        self.beats = list(beats or [])
        self.period = 60.0 / (bpm or 120.0)
        self.origin = origin

    def beat_of(self, seconds):
        beats = self.beats
        if len(beats) < 2:
            return (seconds - self.origin) / self.period
        index = bisect.bisect_right(beats, seconds) - 1
        index = max(0, min(index, len(beats) - 2))
        return index + (seconds - beats[index]) / (beats[index + 1] - beats[index])

    def seconds_of(self, beat):
        """Seconds on an ideal steady grid, for writing MIDI whose bars line up."""
        return beat * self.period


def quantize(notes, grid, subdivision=4, first_bar=0, per_bar=4, even=True, swing=True, with_start=False, compound=False, rules=None):
    """Notes as (start tick, end tick, midi), counted from the first bar line.

    A tick is 1/DIVISIONS of a beat. Every note lands on the grid of the
    smallest note chosen (or a slower triplet), and none is shorter than it.
    ``first_bar`` is the beat index of a downbeat; bars before it are counted
    back so pickup notes fit. ``rules`` gives a stretch its own quantizing:
    seconds -> (notes per beat, even) there, or None for the main setting.
    """
    origin = first_bar - per_bar * max(0, -(-first_bar // per_bar))
    result, first = [], 0
    by_beat = subdivision == 2 and not compound
    rule_of = rules or (lambda _seconds: None)
    triplets = triplet_beats([grid.beat_of(n[0]) - origin for n in notes if rule_of(n[0]) is None], swing) if by_beat else set()

    def shortest_of(rule):
        parts, plain = rule or (subdivision, even)
        return round(DIVISIONS / (COMPOUND_PARTS.get(parts, 3) if compound else parts if plain else 7))

    def place(seconds, rule):
        position = grid.beat_of(seconds) - origin
        if rule is not None:
            return snap_beat(position, rule[0], rule[1], swing, compound=compound)
        return snap_in_beat(position, triplets, swing) if by_beat else snap_beat(position, subdivision, even, swing, compound=compound)
    for start, end, midi in notes:
        rule = rule_of(start)
        on = round(place(start, rule) * DIVISIONS)
        off = round(place(end, rule) * DIVISIONS)
        # In a triplet beat the shortest note is a triplet eighth.
        least = round(DIVISIONS / 3) if rule is None and by_beat and on // DIVISIONS in triplets else shortest_of(rule)
        result.append((on, max(on + least, off), midi))
    if result:
        # Start from the bar where the music starts, not from the top of the track.
        bar = per_bar * DIVISIONS
        first = min(note[0] for note in result) // bar * bar
        result = [(on - first, off - first, midi) for on, off, midi in result]
    if with_start:
        # Also where tick 0 is, before shifting, so other marks (chord symbols, bar lines) can be placed the same way.
        return sorted(result), lambda seconds: round(place(seconds, None) * DIVISIONS) - first
    return sorted(result)


def span_rules(spans, even=True):
    """A ``rules`` function from stretches quantized their own way: [(start, end, mode)], mode 0 = as played.

    As played is written as closely as easy reading allows: 16ths and triplets, or with
    5s and 7s too when "Notate in even subdivisions" is off (``even`` False). Checked in
    MuseScore: 5s and 7s everywhere were hard to read.
    """
    spans = sorted(spans or [])
    if not spans:
        return None

    def rule(seconds):
        for start, end, mode in spans:
            if start - 1e-6 <= seconds < end:
                return (4, even) if mode == 0 else (mode, True)
        return None
    return rule


def spelling(midi, key, hint=None):
    """(letter, alter, octave) for MusicXML, spelled for the key signature (and the chord there, ``hint``)."""
    step, _sign = spell(midi, key, hint)
    letter, octave = step % 7, step // 7
    alter = midi - (12 * (octave + 1) + NATURAL_SEMITONES[letter])
    return LETTERS[letter], alter, octave


def _pieces(length, even=True):
    """Split a length in ticks into written note values (tied together).

    With ``even``, only triplets are used among tuplets, never 5s or 7s.
    """
    pieces = []
    left = length
    while left > 0:
        for beats, name, dots, tuplet in VALUES:
            ticks = round(beats * DIVISIONS)
            if even and tuplet and tuplet[0] != 3:
                continue
            if ticks <= left:
                pieces.append((ticks, name, dots, tuplet))
                left -= ticks
                break
        else:
            pieces[-1:] = [(pieces[-1][0] + left, *pieces[-1][1:])] if pieces else [(left, "32nd", 0, None)]
            left = 0
    return pieces


def _staff_events(notes, total):
    """Chords and rests for one staff: [(start, length, [midi...])], with [] for a rest."""
    chords = {}
    for on, off, midi in notes:
        chords.setdefault(on, []).append((off, midi))
    events, time = [], 0
    starts = sorted(chords)
    for index, start in enumerate(starts):
        if start < time:
            continue  # a chord still sounding: this one joins the next free moment
        if start > time:
            events.append((time, start - time, []))
        end = min(off for off, _midi in chords[start])
        if index + 1 < len(starts):
            end = min(end, starts[index + 1])
        events.append((start, max(1, end - start), sorted({midi for _off, midi in chords[start]})))
        time = start + max(1, end - start)
    if time < total:
        events.append((time, total - time, []))
    return events


# Tuplet values by how many share a beat: (beats, name, (actual, normal)).
TUPLET_VALUES = {
    3: [(2 / 3, "quarter", (3, 2)), (1 / 3, "eighth", (3, 2))],
    6: [(1 / 3, "eighth", (3, 2)), (1 / 6, "16th", (3, 2))],
    5: [(2 / 5, "eighth", (5, 4)), (1 / 5, "16th", (5, 4))],
    7: [(2 / 7, "eighth", (7, 4)), (1 / 7, "16th", (7, 4))],
}


def _division(tick):
    """How many equal parts of a beat a time needs: 1, 2, 4, or a tuplet (3, 6, 5, 7)."""
    offset = tick % DIVISIONS
    for parts in (1, 2, 4, 3, 6, 5, 7):
        if offset * parts % DIVISIONS == 0:
            return parts
    return 4


def tuplet_beats(items):
    """Beats that need tuplets: any note or rest starting or ending off the even grid."""
    beats = {}
    for start, length, *_rest in items:
        for tick in (start, start + length):
            parts = _division(tick)
            if parts in TUPLET_VALUES:
                # A time off the beat lies inside exactly one beat. 6 (16th triplets) covers 3 too.
                beat = tick // DIVISIONS
                beats[beat] = parts if beats.get(beat) in (None, 3) else beats[beat]
    return beats


def split_for_tuplets(items, beats):
    """Cut notes and rests at the edges of tuplet beats, so each tuplet beat is complete on its own.

    Items are (start, length, payload, continues); a cut piece continues into the next.
    """
    result = []
    for start, length, payload, continues in items:
        while length > 0:
            beat = start // DIVISIONS
            if beat in beats:
                part = min(length, (beat + 1) * DIVISIONS - start)
            else:  # up to the next tuplet beat, however far off a long rest finds it
                following = next((b for b in range(beat + 1, (start + length - 1) // DIVISIONS + 1) if b in beats), None)
                part = length if following is None else min(length, following * DIVISIONS - start)
            result.append((start, part, payload, continues or part < length))
            start += part
            length -= part
    return result


def _pieces_compound(length):
    """Written values in 6/8, 9/8 and 12/8, longest first, tied together."""
    pieces, left = [], length
    while left > 0:
        for ticks, name, dots in COMPOUND_VALUES:
            if ticks <= left:
                pieces.append((ticks, name, dots, None))
                left -= ticks
                break
        else:
            pieces[-1:] = [(pieces[-1][0] + left, *pieces[-1][1:])] if pieces else [(left, "32nd", 0, None)]
            left = 0
    return pieces


def written_values(start, length, beats, even=True, compound=False, bar_start=None, bar=None, rest=False):
    """Note values for a span: tuplets inside a tuplet beat, plain values elsewhere. Given its bar (``bar_start``,
    ``bar`` long), plain values are split by the beat as print does (``rhythm``), rests more strictly than notes."""
    parts = None if compound else beats.get(start // DIVISIONS)
    if bar is not None and bar_start is not None and not (parts and (start + length - 1) // DIVISIONS == start // DIVISIONS):
        from src.features.rhythm import _plain_pieces
        return [(t, n, d, None) for t, n, d in _plain_pieces(start - bar_start, length, bar, rest, compound)]
    if compound:
        return _pieces_compound(length)
    if parts and (start + length - 1) // DIVISIONS == start // DIVISIONS:
        pieces, left = [], length
        while left > 0:
            for beats_long, name, tuplet in TUPLET_VALUES[parts]:
                ticks = round(beats_long * DIVISIONS)
                if ticks <= left:
                    pieces.append((ticks, name, 0, tuplet))
                    left -= ticks
                    break
            else:
                pieces[-1:] = [(pieces[-1][0] + left, *pieces[-1][1:])] if pieces else [(left, "16th", 0, None)]
                left = 0
        return pieces
    return _pieces_plain(length)


def _pieces_plain(length):
    """Plain (non-tuplet) values only."""
    pieces, left = [], length
    while left > 0:
        for beats_long, name, dots, tuplet in VALUES:
            ticks = round(beats_long * DIVISIONS)
            if tuplet is None and ticks <= left:
                pieces.append((ticks, name, dots, None))
                left -= ticks
                break
        else:
            pieces[-1:] = [(pieces[-1][0] + left, *pieces[-1][1:])] if pieces else [(left, "32nd", 0, None)]
            left = 0
    return pieces


def _split_at_bars(events, bar):
    """Cut notes and rests at bar lines. ``bar`` is a bar's length, or a sorted list of bar starts."""
    starts = bar if isinstance(bar, list) else None
    result = []
    for start, length, pitches in events:
        while length > 0:
            if starts is None:
                room = bar - start % bar
            else:
                index = bisect.bisect_right(starts, start)
                room = starts[index] - start if index < len(starts) else length
            part = min(length, room)
            result.append((start, part, pitches, length > part))
            start += part
            length -= part
    return result


def _measures(total, bar, bar_ticks, free=()):
    """[(start, length)] for every measure. Without ``bar_ticks`` all are ``bar`` long; with them
    (bar line positions in ticks, from the beat) each bar is as long as the music made it, so
    time signature changes come through."""
    if not bar_ticks:
        return [(start, bar) for start in range(0, total, bar)]
    marks = sorted({t for t in bar_ticks if 0 < t < total})
    last = marks[-1] - marks[-2] if len(marks) > 1 else bar
    edges = [0] + marks
    while edges[-1] < total:
        edges.append(edges[-1] + last)
    measures = []
    for a, b in zip(edges, edges[1:]):
        if any(abs(a - f0) <= DIVISIONS // 2 and abs(b - f1) <= DIVISIONS // 2 for f0, f1 in free):
            measures.append((a, b - a))  # beats left without bar lines (owner, 15 Nov): one measure, no bar lines inside
            continue
        # Where no beat was followed there are no bar lines: bars of the usual length fill the gap. A bar less than
        # two bars long is one bar, written with its own time signature (a user, 24 Nov 2026: a five-beat bar came out
        # as a bar of 4/4 and one of 1/4).
        while b - a >= 2 * bar - DIVISIONS // 2:
            measures.append((a, bar))
            a += bar
        measures.append((a, b - a))
    return measures


def music_xml(notes, grid, title="SlowDreamer", key=0, per_bar=4, subdivision=4, first_bar=0, bars=True, bpm=None,
              even=True, swing=True, written_octave=0, chords=None, clef=None, compound=False, transpose=None, tab=None,
              tab_strings=None, tab_tuning=None, bar_times=None, key_changes=None, rules=None, bar_lines=True, fermatas=None, free_spans=None):
    """A MusicXML score on a grand staff, or on one staff when ``clef`` is "treble" or "bass".

    ``bars`` False gives the notes alone, unmeasured.

    ``written_octave`` 12 writes guitar or bass guitar music an octave above
    how it sounds, with clefs marked so notation programs still play it right.

    ``bar_times`` (seconds of every bar line) lets bars differ in length, for time signature
    changes; ``key_changes`` is [(seconds, fifths)] from that bar on; ``rules`` quantizes
    stretches their own way (see ``span_rules``); ``bar_lines`` False hides the bar lines; ``fermatas`` are beat
    times of chords held longer than written, each marked with a fermata; ``free_spans`` [(start, end)] are beats
    with no bar lines (one measure each, its time signature hidden).
    """
    ticks, tick_of = quantize([(n[0], n[1], n[2] + written_octave) for n in notes], grid, subdivision, first_bar, per_bar,
                              even, swing, with_start=True, compound=compound, rules=rules)
    octave_change = "<clef-octave-change>-1</clef-octave-change>" if written_octave else ""
    total = max((off for _on, off, _midi in ticks), default=0)
    bar = per_bar * DIVISIONS if bars else max(1, total + (-total) % DIVISIONS)
    total = max(bar, total + (-total) % bar)
    free_ticks = [(tick_of(a), tick_of(b)) for a, b in free_spans or []] if bars else []
    measures = _measures(total, bar, [tick_of(t) for t in bar_times or []] if bars else None, free_ticks)
    unbarred = {i for i, (a, length) in enumerate(measures)
                if any(abs(a - f0) <= DIVISIONS // 2 and abs(a + length - f1) <= DIVISIONS // 2 for f0, f1 in free_ticks)}
    total = measures[-1][0] + measures[-1][1]
    starts = [start for start, _length in measures]
    changes = sorted((tick_of(t), k) for t, k in key_changes or [])
    # Notes outside the key are named as the chord symbol there spells them (A flat in Fm7, G sharp in E7).
    from src.features.notation import chord_hint
    chord_ticks = sorted((tick_of(t), label) for t, label in chords or [])
    chord_starts = [tick for tick, _label in chord_ticks]

    def hint_at(tick, midi):
        i = bisect.bisect_right(chord_starts, tick + DIVISIONS // 8) - 1
        return chord_hint(chord_ticks[i][1], midi % 12) if i >= 0 else None
    # The chord held at each fermata: the last note to start at (or just after) its beat.
    onsets = sorted(n[0] for n in notes)
    fermata_ticks = set()
    for t in fermatas or []:
        i = bisect.bisect_right(onsets, t + 0.12) - 1
        if i >= 0:
            fermata_ticks.add(tick_of(onsets[i]))
    marked = set()

    def key_at(tick):
        """The key from the measure holding the change on."""
        found = key
        for when, changed in changes:
            if starts[max(0, bisect.bisect_right(starts, when) - 1)] <= tick:
                found = changed
        return found
    if tab == "both":
        staves = {1: list(ticks), 2: list(ticks)}
    else:
        staves = {1: list(ticks)} if clef or tab else {1: [n for n in ticks if n[2] >= 60], 2: [n for n in ticks if n[2] < 60]}
    parts = {staff: _split_at_bars(_staff_events(staff_notes, total), starts[1:] + [total]) for staff, staff_notes in staves.items()}
    for staff in parts:
        beats = {} if compound else tuplet_beats(parts[staff])  # three to a beat is what these meters are, not a tuplet
        parts[staff] = (split_for_tuplets(parts[staff], beats), beats)
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">',
           '<score-partwise version="4.0">',
           f"<work><work-title>{escape(title)}</work-title></work>",
           '<identification><encoding><software>SlowDreamer</software></encoding></identification>',
           '<part-list><score-part id="P1"><part-name>Notes</part-name></score-part></part-list>',
           '<part id="P1">']
    tied = {1: set(), 2: set()}
    places = {}
    if tab:
        from src.features.guitar_tab import OPEN_STRINGS, fingerings
        tab_tuning = tuple(tab_tuning or OPEN_STRINGS)
        tab_staff = 2 if tab == "both" else 1
        events = [(start, pitches) for start, _length, pitches, _continues in parts[tab_staff][0] if pitches]
        # The strings the player chose on screen ({(seconds, sounding midi): string}), by where each note is written.
        forced = [{} for _event in events]
        event_ticks = [start for start, _pitches in events]
        for (seconds, midi), string in (tab_strings or {}).items():
            tick = tick_of(seconds)
            i = bisect.bisect_left(event_ticks, tick)
            near = [k for k in (i - 1, i, i + 1) if 0 <= k < len(events) and midi + written_octave in events[k][1]
                    and abs(event_ticks[k] - tick) <= DIVISIONS // 2]
            if near:
                forced[min(near, key=lambda k: abs(event_ticks[k] - tick))][midi] = string
        for (start, pitches), found in zip(events, fingerings([[p - written_octave for p in pitches] for _s, pitches in events], forced, tab_tuning)):
            for midi, place in found.items():
                places[(start, midi + written_octave)] = place
    harmonies = {}
    if bars and chords:
        from src.features.chords import harmony_xml
        for seconds, label in chords:
            tick = tick_of(seconds)
            if 0 <= tick < total:
                index = bisect.bisect_right(starts, tick) - 1
                harmonies.setdefault(index, {})[tick - starts[index]] = label

    def meter(length):
        beats_long = max(1, length // DIVISIONS)
        return (beats_long * 3, 8) if compound else (beats_long, 4)
    # A short first bar is a pickup: it carries the next bar's time signature, as in print.
    pickup = bars and len(measures) > 1 and measures[0][1] < measures[1][1]
    shown_meter, shown_key = None, key
    for measure, (bar_start, bar) in enumerate(measures):
        number = measure + (0 if pickup else 1)
        out.append(f'<measure number="{number}"' + (' implicit="yes"' if pickup and measure == 0 else "") + ">")
        this_meter = meter(measures[1][1] if pickup and measure == 0 else bar)
        this_key = key_at(bar_start)
        if measure > 0 and bars and (this_meter != shown_meter or this_key != shown_key):
            # An unbarred stretch's own length, and the usual one back after it, aren't printed: only the beats show.
            hidden = measure in unbarred or (measure - 1 in unbarred and this_meter == meter(measures[measure - 2][1] if measure > 1 else bar))
            print_time = ' print-object="no"' if hidden else ""
            out.append("<attributes>" + (f"<key><fifths>{this_key}</fifths></key>" if this_key != shown_key else "")
                       + (f"<time{print_time}><beats>{this_meter[0]}</beats><beat-type>{this_meter[1]}</beat-type></time>" if this_meter != shown_meter else "")
                       + "</attributes>")
        shown_meter, shown_key = this_meter, this_key
        if measure == 0:
            upper, lower = this_meter
            time = (f"<time><beats>{upper}</beats><beat-type>{lower}</beat-type></time>" if bars
                    else "<time><senza-misura/></time>")
            treble_clef, bass_clef = (f"<sign>G</sign><line>2</line>{octave_change}", f"<sign>F</sign><line>4</line>{octave_change}")
            tab_clef = '<clef number="{0}"><sign>TAB</sign><line>5</line></clef><staff-details number="{0}"><staff-lines>{2}</staff-lines>{1}</staff-details>'
            TAB_DETAILS = ""
            if tab:
                from src.features.guitar_tab import tab_details
                TAB_DETAILS = tab_details(tab_tuning)
            clefs = (f'<staves>2</staves><clef number="1">{treble_clef}</clef>' + tab_clef.format(2, TAB_DETAILS, len(tab_tuning)) if tab == "both"
                     else tab_clef.format(1, TAB_DETAILS, len(tab_tuning)) if tab == "only"
                     else f"<clef>{treble_clef if clef == 'treble' else bass_clef}</clef>" if clef
                     else f"<staves>2</staves><clef number=\"1\">{treble_clef}</clef><clef number=\"2\">{bass_clef}</clef>")
            # Written for a transposing instrument: notation programs still play it at the right pitch.
            sounding = f"<transpose><diatonic>{-transpose[1]}</diatonic><chromatic>{-transpose[0]}</chromatic></transpose>" if transpose else ""
            out.append(f"<attributes><divisions>{COMPOUND_QUARTER if compound else DIVISIONS}</divisions><key><fifths>{this_key}</fifths></key>{time}{clefs}{sounding}</attributes>")
            if bpm:
                dot = "<beat-unit-dot/>" if compound else ""
                out.append(f'<direction placement="above"><direction-type><metronome><beat-unit>quarter</beat-unit>{dot}'
                           f'<per-minute>{round(bpm)}</per-minute></metronome></direction-type>'
                           f'<sound tempo="{round(bpm * 1.5 if compound else bpm)}"/></direction>')
        for offset, label in sorted(harmonies.get(measure, {}).items()):
            out.append(harmony_xml(label, offset))
        for staff in staves:
            on_tab = tab == "only" or (tab == "both" and staff == 2)
            if staff == 2:
                out.append(f"<backup><duration>{bar}</duration></backup>")
            staff_parts, beats = parts[staff]
            for start, length, pitches, continues in staff_parts:
                if not bar_start <= start < bar_start + bar:
                    continue
                pieces = written_values(start, length, beats, even, compound, bar_start, bar, rest=not pitches)
                for number, (piece, name, dots, tuplet) in enumerate(pieces):
                    last_piece = number == len(pieces) - 1
                    for chord_index, midi in enumerate(pitches or [None]):
                        note = ["<note>"]
                        if chord_index:
                            note.append("<chord/>")
                        if midi is None:
                            note.append("<rest/>")
                        else:
                            letter, alter, octave = spelling(midi, this_key, hint_at(start, midi - written_octave))
                            note.append(f"<pitch><step>{letter}</step>" + (f"<alter>{alter}</alter>" if alter else "")
                                        + f"<octave>{octave}</octave></pitch>")
                        note.append(f"<duration>{piece}</duration>")
                        starts_tie = midi is not None and (not last_piece or continues)
                        ends_tie = midi is not None and (number > 0 or midi in tied[staff])
                        if ends_tie:
                            note.append('<tie type="stop"/>')
                        if starts_tie:
                            note.append('<tie type="start"/>')
                        note.append(f"<voice>{staff}</voice><type>{name}</type>" + "<dot/>" * dots)
                        if tuplet:
                            note.append(f"<time-modification><actual-notes>{tuplet[0]}</actual-notes>"
                                        f"<normal-notes>{tuplet[1]}</normal-notes></time-modification>")
                        note.append(f"<staff>{staff}</staff>")
                        place = places.get((start, midi)) if on_tab and midi is not None else None
                        fermata = midi is not None and number == 0 and chord_index == 0 and start in fermata_ticks and (start, staff) not in marked
                        if fermata:
                            marked.add((start, staff))
                        if starts_tie or ends_tie or place or fermata:
                            note.append("<notations>" + ('<tied type="stop"/>' if ends_tie else "")
                                        + ('<tied type="start"/>' if starts_tie else "")
                                        + ('<fermata type="upright"/>' if fermata and staff == 1 else '<fermata type="inverted"/>' if fermata else "")
                                        + (f"<technical><string>{place[0]}</string><fret>{place[1]}</fret></technical>" if place else "")
                                        + "</notations>")
                        note.append("</note>")
                        out.append("".join(note))
                tied[staff] = set(pitches) if continues else set()
        if (not bars and measure == len(measures) - 1) or (bars and not bar_lines and measure < len(measures) - 1):
            out.append('<barline location="right"><bar-style>none</bar-style></barline>')
        out.append("</measure>")
    out.append("</part></score-partwise>")
    return "\n".join(out)


def quantized_midi(path, notes, grid, bpm, per_bar=4, subdivision=4, first_bar=0, velocity=90, even=True, swing=True, compound=False, rules=None):
    """MIDI on a steady grid at ``bpm``, so a notation program shows the right bars."""
    ticks = quantize([(n[0], n[1], n[2]) for n in notes], grid, subdivision, first_bar, per_bar, even, swing, compound=compound, rules=rules)
    steady = Grid(bpm=bpm)
    timed = [(steady.seconds_of(on / DIVISIONS), steady.seconds_of(off / DIVISIONS), midi, velocity)
             for on, off, midi in ticks]
    if compound:  # MIDI counts quarter notes, and three eighths make the beat here
        write_midi(path, timed, bpm * 1.5, per_bar=per_bar * 3, origin=0.0, power=3)
    else:
        write_midi(path, timed, bpm, per_bar=per_bar, origin=0.0)
