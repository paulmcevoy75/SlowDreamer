"""Chord symbols guessed from the notes found, following the owner's rules.

Each bar is looked at as a whole first (owner, 15 Nov: charts mostly have one chord a bar):
- With chord instruments sounding, the bar's notes are matched to chord shapes, checked against
  the bass note. In 4/4 a new chord on beat 3 is written only when that half clearly fits another
  chord better (SPLIT_MARGIN). Checked against lead sheets (An Improvisor's Canon) for Autumn Leaves,
  Bright Size Life, Bye-Ya, Green Dolphin Street, Have You Met Miss Jones and Stablemates: exactly
  right 36% -> 46% of half bars.
- With little more than a bass, the bass on beats 1 and 3 is related to the key:
  beat 3 a 3rd or 6th away, or a 4th below, keeps the chord; a 4th above starts
  a new chord there. A 7th above the beat-1 note on beat 2 or 4 names the chord:
  a major 7th means major, a minor 7th dominant or minor.
- A chord the same as the one before is not written again.
"""
import bisect

import numpy as np

SHAPES = {  # name -> intervals above the root
    "": (0, 4, 7),
    "m": (0, 3, 7),
    "dim": (0, 3, 6),
    "7": (0, 4, 7, 10),
    "maj7": (0, 4, 7, 11),
    "m7": (0, 3, 7, 10),
    "m7♭5": (0, 3, 6, 10),
    "6": (0, 4, 7, 9),
    "m6": (0, 3, 7, 9),
}
SHARP_NAMES = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"]
FLAT_NAMES = ["C", "D♭", "D", "E♭", "E", "F", "G♭", "G", "A♭", "A", "B♭", "B"]
# Chord quality on each degree of a major scale (semitones above the tonic).
DIATONIC = {0: "", 2: "m", 4: "m", 5: "", 7: "", 9: "m", 11: "dim"}
BASS_TOP = 55  # notes below G3 count as the bass
SPLIT_MARGIN = 0.5  # how much better (per unit of sound) beat 3's own chord must fit to be written


def note_name(pc, key):
    """Spelled as lead sheets do: flats for D♭, E♭, A♭ and B♭ unless the key has many sharps."""
    pc %= 12
    sharp_from = {1: 2, 3: 4, 6: -1, 8: 3, 10: 5}  # use the sharp name from this many sharps in the key
    if pc not in sharp_from:
        return SHARP_NAMES[pc]
    if pc == 6:
        return "G♭" if key <= -2 else "F♯"
    return SHARP_NAMES[pc] if key >= sharp_from[pc] else FLAT_NAMES[pc]


def _key_quality(root, key):
    tonic = (7 * key) % 12
    return DIATONIC.get((root - tonic) % 12)


def _overlap(note, start, end):
    return max(0.0, min(note[1], end) - max(note[0], start))


def _bass_at(notes, start, end):
    """The bass note (MIDI) sounding at the start of a span, or None."""
    early = start + 0.4 * (end - start)
    low = [n for n in notes if n[2] < BASS_TOP and n[0] < early and n[1] > start + 0.02]
    if not low:
        return None
    return min(low, key=lambda n: n[2])[2]


def _profile(notes, start, end, bass):
    weights = np.zeros(12)
    for n in notes:
        amount = _overlap(n, start, end)
        if amount <= 0:
            continue
        # The melody (high) and the bass register count for less than the middle, where chords sit.
        factor = 1.0 if 48 <= n[2] <= 74 else 0.5
        weights[n[2] % 12] += amount * factor
    return weights


def _upper_weight(notes, start, end, bass):
    """How much is sounding above the bass: with nothing there, the bass rules decide."""
    return sum(_overlap(n, start, end) for n in notes if bass is None or n[2] != bass)


def _tables():
    """Every (root, shape) as rows: which pitch classes it holds, its third and fifth, and its fixed handicap."""
    names, masks, thirds, fifths, handicap = [], [], [], [], []
    for root in range(12):
        for shape, intervals in SHAPES.items():
            mask = np.zeros(12)
            mask[[(root + i) % 12 for i in intervals]] = 1
            names.append((root, shape))
            masks.append(mask)
            thirds.append((root + intervals[1]) % 12)
            fifths.append((root + intervals[2]) % 12)
            extra = 0.04 * (len(intervals) - 3)  # plain triads unless the extra note is really there
            if shape in ("6", "m6"):
                # A 6 chord has the same notes as a minor 7th a third lower (C6 = Am7), which jazz writes far more often.
                extra += 0.12
            elif shape in ("m7♭5", "dim"):
                extra += 0.05  # less common than the chords sharing most of their notes
            handicap.append(extra)
    return names, np.array(masks), np.array(thirds), np.array(fifths), np.array(handicap)


_NAMES, _MASKS, _THIRDS, _FIFTHS, _HANDICAP = _tables()
_ROOTS = np.array([root for root, _shape in _NAMES])


def _scores(weights, bass, key):
    """How well every (root, shape) fits these weights, per unit of sound, or None when there's nothing."""
    total = weights.sum()
    if total <= 0:
        return None
    inside = _MASKS @ weights
    score = inside - 0.6 * (total - inside) - _HANDICAP * total
    faint = (weights[_THIRDS] < 0.08 * total) | (weights[_FIFTHS] < 0.08 * total)
    score -= 0.15 * total * faint
    if bass is not None:
        score += 0.3 * total * (_ROOTS == bass % 12)
    tonic = (7 * key) % 12
    score += 0.04 * total * np.isin((_ROOTS - tonic) % 12, list(DIATONIC))
    return score / total


def _match(weights, bass, key):
    """The best (root, shape) for these weights, or None when they say too little."""
    total = weights.sum()
    if total <= 0:
        return None
    inside = _MASKS @ weights
    score = inside - 0.6 * (total - inside) - _HANDICAP * total
    faint = (weights[_THIRDS] < 0.08 * total) | (weights[_FIFTHS] < 0.08 * total)
    score -= 0.15 * total * faint  # the third or fifth hardly sounds
    if bass is not None:
        score += 0.3 * total * (_ROOTS == bass % 12)
    tonic = (7 * key) % 12
    score += 0.04 * total * np.isin((_ROOTS - tonic) % 12, list(DIATONIC))
    return _NAMES[int(np.argmax(score))]


def _from_bass(first, third, others, key):
    """The owner's rules with only a bass: (root, shape) for beat 1 and for beat 3 (None = same chord)."""
    quality = _key_quality(first, key)
    shape = "" if quality is None else quality
    for other in others:
        interval = (other - first) % 12
        if interval == 11:
            shape = "maj7"
        elif interval == 10:
            shape = "m7" if shape in ("m", "m7") else "m7♭5" if shape == "dim" else "7"
    later = None
    if third is not None:
        interval = (third - first) % 12
        if interval not in (0, 3, 4, 7, 8, 9):  # 3rd above, 6th below, 4th below (or the root again): same chord
            later_quality = _key_quality(third, key)
            later = (third % 12, "" if later_quality is None else later_quality)
    return (first % 12, shape), later


def _label(chord, bass, key):
    root, shape = chord
    if bass is not None and shape in ("7", "maj7", "m7") and (bass - root) % 12 == SHAPES[shape][3]:
        # The 7th held in the bass is written as a triad over it, as on lead sheets: D/C, not D7.
        shape = "m" if shape == "m7" else ""
    text = note_name(root, key) + shape
    # Lead sheets write slash chords over plain triads (D/C, A/C♯), not over 7th chords.
    if bass is not None and bass % 12 != root and shape in ("", "m"):
        text += "/" + note_name(bass, key)
    return text


def find_chords(notes, beats, bars, key=0):
    """[(seconds, label)] for each bar (and half bar in 4/4), leaving out repeats."""
    if not notes or len(beats) < 2 or not bars:
        return []
    notes = sorted(notes)
    starts = [n[0] for n in notes]
    downbeats = sorted(b for b in bars if 0 <= b < len(beats))
    result, previous, previous_chord = [], None, None
    for number, first in enumerate(downbeats):
        following = downbeats[number + 1] if number + 1 < len(downbeats) else min(first + 4, len(beats) - 1)
        length = following - first
        if length <= 0:
            continue
        half = first + length // 2 if length == 4 else None
        spans = [(first, half), (half, following)] if half else [(first, following)]
        # Notes that could matter here (anything sounding during the bar).
        bar_start, bar_end = beats[first], beats[min(following, len(beats) - 1)]
        if bar_end <= bar_start:
            continue
        index = bisect.bisect_left(starts, bar_start - 8.0)
        nearby = [n for n in notes[index:bisect.bisect_right(starts, bar_end)] if n[1] > bar_start]
        # The bar as a whole first, when chord instruments sound in it.
        whole_bass = _bass_at(nearby, bar_start, bar_end)
        whole_weights = _profile(nearby, bar_start, bar_end, whole_bass)
        if whole_weights.sum() >= 0.35 * (bar_end - bar_start) and _upper_weight(nearby, bar_start, bar_end, whole_bass) > 0:
            whole = _scores(whole_weights, whole_bass, key)
            best = int(np.argmax(whole))
            chosen = [(bar_start, bar_end, _NAMES[best], whole_bass)]
            if half:
                middle = beats[half]
                second_bass = _bass_at(nearby, middle, bar_end)
                second = _scores(_profile(nearby, middle, bar_end, second_bass), second_bass, key)
                if second is not None:
                    other = int(np.argmax(second))
                    if other != best and second[other] - second[best] > SPLIT_MARGIN:
                        first_bass = _bass_at(nearby, bar_start, middle)
                        first_half = _scores(_profile(nearby, bar_start, middle, first_bass), first_bass, key)
                        start_chord = _NAMES[int(np.argmax(first_half))] if first_half is not None else _NAMES[best]
                        chosen = [(bar_start, middle, start_chord, first_bass), (middle, bar_end, _NAMES[other], second_bass)]
            for start, end, chord, bass in chosen:
                previous_chord = chord
                held = bass is not None and any(n[2] == bass and _overlap(n, start, end) >= 0.5 * (end - start) for n in nearby)
                label = _label(chord, bass if held else None, key)
                if label != previous:
                    result.append((start, label))
                    previous = label
            continue
        # Little but a bass: the owner's bass rules, beat 1 and beat 3.
        bass_only = None
        for position, (a, b) in enumerate(spans):
            start, end = beats[a], beats[min(b, len(beats) - 1)]
            bass = _bass_at(nearby, start, end)
            weights = _profile(nearby, start, end, bass)
            chord, from_bass = None, False
            if weights.sum() >= 0.35 * (end - start) and _upper_weight(nearby, start, end, bass) > 0:
                chord = _match(weights, bass, key)
            elif bass is not None:
                from_bass = True
                if position == 0:
                    third = _bass_at(nearby, *_span_times(beats, half, following)) if half else None
                    others = [m for m in (_bass_at(nearby, *_span_times(beats, first + k, first + k + 1))
                                          for k in (1, 3) if first + k + 1 < len(beats)) if m is not None]
                    chord, bass_only = _from_bass(bass, third, others, key)
                else:
                    chord = bass_only if bass_only else previous_chord
            if chord is None:
                continue
            previous_chord = chord
            # A bass note outside the chord only makes a slash chord when it holds.
            held = not from_bass and bass is not None and any(n[2] == bass and _overlap(n, start, end) >= 0.5 * (end - start) for n in nearby)
            label = _label(chord, bass if held else None, key)
            if label != previous:
                result.append((start, label))
                previous = label
    return result


def _span_times(beats, a, b):
    return beats[a], beats[min(b, len(beats) - 1)]


MUSICXML_KINDS = {"": "major", "m": "minor", "dim": "diminished", "7": "dominant", "maj7": "major-seventh",
                  "m7": "minor-seventh", "m7♭5": "half-diminished", "6": "major-sixth", "m6": "minor-sixth"}


def _step(name):
    """('B', -1) for 'B♭'."""
    return name[0], {"♯": 1, "♭": -1}.get(name[1:2], 0)


def transpose_label(label, semitones, key=0):
    """A chord symbol moved by some semitones, spelled for the new key."""
    import re
    sharps, flats = ("C", "C\u266f", "D", "D\u266f", "E", "F", "F\u266f", "G", "G\u266f", "A", "A\u266f", "B"), ("C", "D\u266d", "D", "E\u266d", "E", "F", "G\u266d", "G", "A\u266d", "A", "B\u266d", "B")
    names = flats if key < 0 else sharps
    naturals = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}

    def move(match):
        pitch = naturals[match.group(1)] + {"\u266f": 1, "#": 1, "\u266d": -1, "b": -1, "": 0}[match.group(2)]
        return names[(pitch + semitones) % 12]
    head, slash, bass = label.partition("/")
    head = re.sub(r"^([A-G])(\u266f|\u266d|#|b)?".replace(")?", "|)"), move, head, count=1)
    return head + slash + (re.sub(r"^([A-G])(\u266f|\u266d|#|b|)", move, bass, count=1) if bass else "")


def harmony_xml(label, offset=0):
    """A MusicXML <harmony> element for a label such as 'B♭m7/F'."""
    main, _slash, bass = label.partition("/")
    length = 2 if main[1:2] in ("♯", "♭") else 1
    root, shape = main[:length], main[length:]
    step, alter = _step(root)
    out = [f"<harmony><root><root-step>{step}</root-step>" + (f"<root-alter>{alter}</root-alter>" if alter else "")
           + "</root>", f'<kind text="{shape}">{MUSICXML_KINDS.get(shape, "major")}</kind>']
    if bass:
        step, alter = _step(bass)
        out.append(f"<bass><bass-step>{step}</bass-step>" + (f"<bass-alter>{alter}</bass-alter>" if alter else "") + "</bass>")
    if offset:
        out.append(f"<offset>{offset}</offset>")
    out.append("</harmony>")
    return "".join(out)
