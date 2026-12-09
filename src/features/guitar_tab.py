"""Guessing where each note lies on the guitar (or bass): strings and frets for tablature. No Qt here.

A tuning is the open strings' MIDI notes from string 1 (the highest) down. Owner, 28 Nov 2026: "for tab we need a
setting for alternate tunings and 7 string guitars", "also a bass tab option"."""
from functools import lru_cache

OPEN_STRINGS = (64, 59, 55, 50, 45, 40)  # standard tuning: string 1 (high E) to string 6 (low E)
POSITION_LOW, POSITION_HIGH = 3, 9
HIGHEST_FRET = 24
HAND_SPAN = 5  # frets one hand covers in a chord (open strings aside): wider than this can't be played together

# (name, open strings from string 1 down). Guitars first; the bass ones are offered for bass tab.
GUITAR_TUNINGS = (
    ("Standard (E A D G B E)", OPEN_STRINGS),
    ("Drop D (D A D G B E)", (64, 59, 55, 50, 45, 38)),
    ("Half step down (Eb)", (63, 58, 54, 49, 44, 39)),
    ("Whole step down (D G C F A D)", (62, 57, 53, 48, 43, 38)),
    ("Drop C (C G C F A D)", (62, 57, 53, 48, 43, 36)),
    ("DADGAD", (62, 57, 55, 50, 45, 38)),
    ("Open G (D G D G B D)", (62, 59, 55, 50, 43, 38)),
    ("Open D (D A D F# A D)", (62, 57, 54, 50, 45, 38)),
    ("Open E (E B E G# B E)", (64, 59, 56, 52, 47, 40)),
    ("Open C (C G C G C E)", (64, 60, 55, 48, 43, 36)),
    ("7-string (B E A D G B E)", (64, 59, 55, 50, 45, 40, 35)),
    ("7-string drop A (A E A D G B E)", (64, 59, 55, 50, 45, 40, 33)),
)
BASS_TUNINGS = (
    ("4-string bass (E A D G)", (43, 38, 33, 28)),
    ("5-string bass (B E A D G)", (43, 38, 33, 28, 23)),
    ("6-string bass (B E A D G C)", (48, 43, 38, 33, 28, 23)),
    ("Drop D bass (D A D G)", (43, 38, 33, 26)),
)
TUNINGS = dict(GUITAR_TUNINGS + BASS_TUNINGS)
NAMES = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")


def _cost(string, fret, centre, strings=6):
    """How awkward a place is: the hand stays between the 3rd and 9th frets, leaving only for the outer strings.
    High up the neck costs more the lower the string (a 13th fret on the low E where the A string's 8th was free)."""
    cost = 0.0
    if fret > POSITION_HIGH:
        cost += (fret - POSITION_HIGH) * 2 + (0 if string == 1 else 6) + (string - 1)
    elif fret < POSITION_LOW:
        cost += (POSITION_LOW - fret) * 2 + (0 if string == strings else 6)
    return cost + 0.3 * abs(fret - centre)


def _best(pitches, centre, used=(), chosen=(), forced=None, tuning=OPEN_STRINGS):
    """The cheapest places for these notes, each on its own string: (cost, [(midi, string, fret)]). ``forced``
    {midi: string}: the strings the player chose (those notes go first, so they get their string)."""
    if not pitches:
        frets = [fret for _midi, _string, fret in chosen if fret]
        span = (max(frets) - min(frets)) if frets else 0
        return (max(0, span - 4) * 8.0, list(chosen))
    midi, rest = pitches[0], pitches[1:]
    best = None
    for index, open_note in enumerate(tuning):
        string, fret = index + 1, midi - open_note
        if string in used or not 0 <= fret <= HIGHEST_FRET:
            continue
        if forced and midi in forced and string != forced[midi]:
            continue
        cost, placed = _best(rest, centre, used + (string,), chosen + ((midi, string, fret),), forced, tuning)
        cost += _cost(string, fret, centre, len(tuning))
        if best is None or cost < best[0]:
            best = (cost, placed)
    if best is None:
        cost, placed = _best(rest, centre, used, chosen, forced, tuning) if rest else (0.0, list(chosen))
        return cost + 200.0, placed  # no string left for this note: only if nothing else works
    return best


def _playable(placed, wanted):
    frets = [fret for _midi, _string, fret in placed if fret]
    return len(placed) == wanted and (not frets or max(frets) - min(frets) <= HAND_SPAN)


@lru_cache(maxsize=20000)
def _place(pitches, centre, forced, tuning):
    """The best playable places for a chord: when every note can't be reached by one hand, the fewest notes are left
    out of the tab (they stay on the staff), keeping the highest and the lowest where possible."""
    forced_map = dict(forced)
    cost, placed = _best(pitches, centre, forced=forced_map, tuning=tuning)
    if _playable(placed, len(pitches)) or len(pitches) <= 1:
        return cost, tuple(placed)
    best = None
    for drop in pitches:
        if drop in forced_map:
            continue
        rest = tuple(p for p in pitches if p != drop)
        inner = (0 if drop in (max(pitches), min(pitches)) else -1)  # inner notes go first
        sub_cost, sub_placed = _place(rest, centre, forced, tuning)
        sub_cost += 25.0 + 5.0 * inner
        if _playable(sub_placed, len(rest)) and (best is None or sub_cost < best[0]):
            best = (sub_cost, sub_placed)
    return best if best is not None else (cost, tuple(placed))


def strings_for(midi, tuning=OPEN_STRINGS):
    """The strings this pitch can be played on (1 = the highest string)."""
    return [index + 1 for index, open_note in enumerate(tuning) if 0 <= midi - open_note <= HIGHEST_FRET]


def lowest(tuning=OPEN_STRINGS):
    """The lowest note the instrument has: nothing below it is written when tab is on (owner, 28 Nov 2026: "if guitar
    tab is chosen than the lowest note should be the lowest note of the guitar")."""
    return min(tuning)


def fingerings(chords, forced=None, tuning=OPEN_STRINGS):
    """For chords in time order (lists of MIDI notes): for each, {midi: (string, fret)}. String 1 is the highest.
    Notes below the tuning's lowest string, and ones no hand could reach with the rest of the chord, get no place.

    ``forced``: for each chord, {midi: string} the player chose by dragging a tab number (owner, 20 Nov), or None."""
    tuning = tuple(tuning)
    result = []
    centre = 6.0
    for number, chord in enumerate(chords):
        wanted = (forced[number] if forced and number < len(forced) else None) or {}
        chosen = {m: s for m, s in wanted.items() if s in strings_for(m, tuning) and m in chord}
        notes = [m for m in set(chord) if m >= min(tuning)]
        pitches = sorted(notes, key=lambda m: (m not in chosen, -m))[:len(tuning)]
        _cost_total, placed = _place(tuple(pitches), round(centre), tuple(sorted(chosen.items())), tuning)
        frets = [fret for _midi, _string, fret in placed if fret]
        if frets:
            centre = 0.7 * centre + 0.3 * sum(frets) / len(frets)
        result.append({midi: (string, fret) for midi, string, fret in placed})
    return result


def tab_details(tuning=OPEN_STRINGS):
    """MusicXML's staff-details for a tab staff in this tuning (line 1 is the lowest string)."""
    return "".join(f'<staff-tuning line="{line}"><tuning-step>{NAMES[midi % 12][0]}</tuning-step>'
                      + (f'<tuning-alter>{1 if "#" in NAMES[midi % 12] else -1}</tuning-alter>' if len(NAMES[midi % 12]) > 1 else "")
                      + f'<tuning-octave>{midi // 12 - 1}</tuning-octave></staff-tuning>'
                      for line, midi in enumerate(reversed(tuning), 1))


TAB_DETAILS = tab_details()
