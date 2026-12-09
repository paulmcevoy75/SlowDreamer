"""Spelling notes for a key signature, and fitting notes to the beat. No Qt here, so exports can use it too."""

import math

SHARP, FLAT, NATURAL = "♯", "♭", "♮"
NATURAL_SEMITONES = [0, 2, 4, 5, 7, 9, 11]
SHARP_ORDER = [3, 0, 4, 1, 5, 2, 6]  # letters F C G D A E B, with C = 0
FLAT_ORDER = [6, 2, 5, 1, 4, 0, 3]


COMPOUND_PARTS = {1: 1, 2: 3, 4: 6}  # dotted quarters, eighths or 16ths in a beat of 6/8, 9/8 or 12/8
# "Even subdivisions" in the Quantize list (owner, 22 Nov): a light quantize above 16ths. A note close to the 16th or
# triplet grid goes onto it; one further off stays where it was played.
LIGHT = 16
LIGHT_REACH = 0.07  # beats


def snap_beat(position, subdivision, even=True, swing=True, triplets=True, compound=False):
    """Move a time in beats to the nearest written place.

    ``subdivision`` is the smallest note (1, 2 or 4 to a beat). Triplets slower
    than it are allowed too (eighth-note triplets when 16ths are chosen), but
    only when they fit clearly better. Without ``even``, quintuplets and
    septuplets are allowed. With ``swing``, an offbeat played late, as in swing,
    is written as a plain eighth note (and with 16ths, a late second 16th as a
    plain 16th). ``LIGHT``: only notes near the grid are moved.
    """
    if subdivision == LIGHT:
        placed = snap_beat(position, 4, True, swing, triplets, compound)
        return placed if abs(placed - position) <= LIGHT_REACH else position
    if compound:
        parts = COMPOUND_PARTS.get(subdivision, 3)
        return round(position * parts) / parts
    beat = math.floor(position)
    fraction = position - beat
    if swing and subdivision >= 2 and 0.58 <= fraction <= 0.72:
        return beat + 0.5
    if swing and subdivision >= 4:
        # Swung 16ths (owner, 22 Nov: "make that for 16th notes also"): the late second 16th of each eighth is a
        # plain 16th, not a triplet.
        for low, place in ((0.29, 0.25), (0.79, 0.75)):
            if low <= fraction <= low + 0.07:
                return beat + place
    straight = round(fraction * subdivision) / subdivision
    best, error = straight, abs(fraction - straight)
    # The fastest written is what was chosen, or three to the beat: with 8ths chosen, eighth-note triplets but never 16ths.
    tuplets = [3] if subdivision >= 2 and triplets else []
    if not even and subdivision >= 4:
        tuplets += [5, 6, 7]
    for parts in tuplets:
        place = round(fraction * parts) / parts
        # A tuplet wins only when it is clearly closer than the even grid.
        if abs(fraction - place) < error * 0.5 and error > 0.04:
            best, error = place, abs(fraction - place)
    return beat + best


def triplet_beats(positions, swing=True):
    """With 8ths chosen: the beats to write as triplets, judged from all their notes together.

    ``positions`` are note starts in beats. A beat is all eighths or all triplets, so a
    triplet note and an eighth can never fall in one beat and leave a 16th between them.
    """
    by_beat = {}
    for position in positions:
        beat = math.floor(position)
        by_beat.setdefault(beat, []).append(position - beat)
    chosen = set()
    for beat, fractions in by_beat.items():
        # Swing's long-short pair is two eighths; but a note on the first third makes it a real triplet of three.
        swung = swing and not any(abs(f - 1 / 3) < 0.09 for f in fractions)
        eighths = sum(0.0 if swung and 0.58 <= f <= 0.72 else min(abs(f), abs(f - 0.5), abs(f - 1)) for f in fractions)
        thirds = sum(min(abs(f), abs(f - 1 / 3), abs(f - 2 / 3), abs(f - 1)) for f in fractions)
        if eighths / len(fractions) > 0.04 and thirds < 0.5 * eighths:
            chosen.add(beat)
    return chosen


def snap_in_beat(position, triplets, swing=True):
    """A time in beats on the grid of its own beat, with 8ths chosen: eighths, or thirds in a triplet beat."""
    if math.floor(position + 1e-9) in triplets:
        return round(position * 3) / 3
    return snap_beat(position, 2, True, swing, triplets=False)


def smallest_step(subdivision, even=True):
    """The shortest written length, in beats."""
    if subdivision == LIGHT:
        subdivision = 4
    return 1.0 / (7 if not even else max(subdivision, 3 if subdivision >= 4 else subdivision))


def key_alterations(key):
    alter = [0] * 7
    if key > 0:
        for letter in SHARP_ORDER[:key]:
            alter[letter] = 1
    else:
        for letter in FLAT_ORDER[:-key]:
            alter[letter] = -1
    return alter


LETTER_STEPS = {0: 0, 1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 6: 4, 7: 4, 8: 5, 9: 5, 10: 6, 11: 6}  # interval -> letters above the root
# A black key outside the key, without a chord to go by: flat for the minor third, sixth and seventh above the tonic
# (E flat, A flat, B flat in C), sharp for the raised tonic and fourth (C sharp, F sharp), as music in a key usually writes them.
FLAT_DEGREES = (3, 8, 10)


def chord_hint(label, pitch):
    """The alteration (-1, 0, +1) a pitch class takes as a tone of this chord symbol (A flat in Fm7, G sharp in E7),
    or None when the chord says nothing about it (owner, 15 Nov: Shostakovich's flats came out as sharps)."""
    if not label or label[0] not in "ABCDEFG":
        return None
    text = label.replace("b", "♭").replace("#", "♯")
    letter = "CDEFGAB".index(text[0])
    root = NATURAL_SEMITONES[letter] + (-1 if text[1:2] == "♭" else 1 if text[1:2] == "♯" else 0)
    if "/" in text:
        bass = text.split("/", 1)[1]
        if bass and bass[0] in "ABCDEFG":
            bass_letter = "CDEFGAB".index(bass[0])
            bass_pitch = NATURAL_SEMITONES[bass_letter] + (-1 if bass[1:2] == "♭" else 1 if bass[1:2] == "♯" else 0)
            if bass_pitch % 12 == pitch % 12:
                return bass_pitch - NATURAL_SEMITONES[bass_letter]
    interval = (pitch - root) % 12
    if interval in (1, 6) and "dim" not in text and "♭5" not in text and "♭9" not in text:
        return None  # not a usual chord tone: no say
    tone_letter = (letter + LETTER_STEPS[interval]) % 7
    alter = (pitch - NATURAL_SEMITONES[tone_letter] + 6) % 12 - 6
    return alter if abs(alter) <= 1 else None


def spell(midi, key, hint=None):
    """Staff step from C0, and the accidental to draw (None when the key covers it).

    ``hint`` (-1, 0, +1, from the chord symbol there) chooses between the two names of a note outside the key."""
    alter = key_alterations(key)
    pitch = midi % 12
    if (key <= -6 and pitch in (11, 4)) or (key >= 6 and pitch in (5, 0)):
        # Far keys would call these C flat, F flat, E sharp and B sharp: players read them as B, E, F and C.
        letter = NATURAL_SEMITONES.index(pitch)
        return (midi // 12 - 1) * 7 + letter, NATURAL
    for letter in range(7):
        if (NATURAL_SEMITONES[letter] + alter[letter]) % 12 == pitch:
            chosen, chosen_alter = letter, alter[letter]
            break
    else:
        if pitch in NATURAL_SEMITONES:
            chosen, chosen_alter = NATURAL_SEMITONES.index(pitch), 0
            return (midi // 12 - 1) * 7 + chosen, NATURAL
        tonic = (7 * key) % 12
        degree = (pitch - tonic) % 12
        direction = (-1 if degree in FLAT_DEGREES else 1) if hint not in (-1, 1) else hint
        found = False
        for way in (direction, -direction):
            for letter in range(7):
                if (NATURAL_SEMITONES[letter] + way) % 12 == pitch:
                    chosen, chosen_alter = letter, way
                    found = True
                    break
            if found:
                break
    octave = (midi - chosen_alter) // 12 - 1
    step = octave * 7 + chosen
    if chosen_alter == alter[chosen]:
        return step, None
    return step, {1: SHARP, -1: FLAT, 0: NATURAL}.get(chosen_alter, SHARP if chosen_alter > 0 else FLAT)
