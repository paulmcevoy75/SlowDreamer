"""Common instruments: their ranges, and how they are written. No Qt here."""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Instrument:
    name: str
    low: int  # lowest note it can play (MIDI)
    high: int  # highest note anyone plays on it
    usual: int  # above this is rare
    semitones: int = 0  # written this much above how it sounds
    fifths: int = 0  # sharps added to the key signature when written for it


FAMILIES = (
    ("Strings", (Instrument("Violin", 55, 103, 88), Instrument("Viola", 48, 93, 81), Instrument("Cello", 36, 84, 76),
                 Instrument("Double bass", 28, 67, 60))),
    ("Guitar and bass", (Instrument("Guitar", 40, 88, 84, 12), Instrument("Bass guitar", 28, 67, 60, 12), Instrument("Mandolin", 55, 91, 86))),
    ("Woodwinds", (Instrument("Flute", 60, 98, 93), Instrument("Clarinet", 50, 94, 86, 2, 2), Instrument("Oboe", 58, 91, 84),
                   Instrument("Bassoon", 34, 75, 69), Instrument("Soprano sax", 56, 88, 84, 2, 2), Instrument("Alto sax", 49, 81, 77, 9, 3),
                   Instrument("Tenor sax", 44, 76, 72, 14, 2), Instrument("Baritone sax", 36, 69, 65, 21, 3))),
    ("Brass", (Instrument("Trumpet", 52, 86, 82, 2, 2), Instrument("French horn", 34, 77, 72, 7, 1), Instrument("Trombone", 40, 74, 69),
               Instrument("Tuba", 28, 60, 55))),
    ("Other", (Instrument("Voice", 40, 84, 79), Instrument("Piano", 21, 108, 108))),
)
BY_NAME = {instrument.name: instrument for _family, members in FAMILIES for instrument in members}


ANY_INSTRUMENT = Instrument("Any", 28, 100, 84)  # for split parts, which may hold several


def staff_kind(name):
    """Which staff a part gets, from its name or what the player typed for it."""
    name = name.lower()
    if "piano" in name or "key" in name or "organ" in name or name == "other" or "other" in name:
        return "grand"
    if ("bass" in name and "bassoon" not in name and "bari" not in name) or any(word in name for word in ("cello", "trombone", "tuba", "bassoon")):
        return "bass"
    return "treble"


def written_octave(name):
    """How a part is usually written: guitar an octave above how it sounds."""
    return 12 if "guitar" in name.lower() and "bass" not in name.lower() else 0


TRANSPOSITION_STEPS = {-3: -2, -2: -1, 0: 0, 2: 1, 3: 2, 7: 4, 9: 5, 12: 7, 14: 8, 21: 12}  # letter names between written and sounding

# Set instrument (owner, 17 Nov): the most common first: piano, guitar, bass, then woodwinds, then brass, then the rest.
SET_ORDER = (
    ("Piano", "Guitar", "Bass guitar", "Double bass"),
    ("Flute", "Clarinet", "Alto sax", "Tenor sax", "Soprano sax", "Baritone sax"),
    ("Trumpet", "Trombone", "French horn"),
    ("Voice", "Violin", "Viola", "Cello", "Mandolin", "Oboe", "Bassoon", "Tuba"),
)
ONE_NOTE_AT_A_TIME = {"Flute", "Clarinet", "Alto sax", "Tenor sax", "Soprano sax", "Baritone sax", "Trumpet", "Trombone",
                      "French horn", "Voice", "Oboe", "Bassoon", "Tuba"}
BASSES = {"Bass guitar", "Double bass"}  # set as a bass: octave doubling and unlikely notes out to start with
OCTAVE_UP = {"Guitar", "Bass guitar", "Double bass"}  # written an octave above how they sound


def _keyed(base, label, semitones, fifths):
    instrument = BY_NAME[base]
    return Instrument(label, instrument.low, instrument.high, instrument.usual, semitones, fifths)


# The common keys of each transposing instrument (owner, 17 Nov): (semitones written above sounding, sharps added).
TRANSPOSING = {
    "Clarinet": (_keyed("Clarinet", "B♭ clarinet", 2, 2), _keyed("Clarinet", "A clarinet", 3, 3), _keyed("Clarinet", "E♭ clarinet", -3, -3)),
    "Trumpet": (_keyed("Trumpet", "B♭ trumpet", 2, 2), _keyed("Trumpet", "C trumpet", 0, 0), _keyed("Trumpet", "E♭ trumpet", -3, -3),
                _keyed("Trumpet", "D trumpet", -2, -2)),
    "Soprano sax": (_keyed("Soprano sax", "B♭ soprano sax", 2, 2),),
    "Alto sax": (_keyed("Alto sax", "E♭ alto sax", 9, 3),),
    "Tenor sax": (_keyed("Tenor sax", "B♭ tenor sax", 14, 2),),
    "Baritone sax": (_keyed("Baritone sax", "E♭ baritone sax", 21, 3),),
    "French horn": (_keyed("French horn", "Horn in F", 7, 1), _keyed("French horn", "Horn in E♭", 9, 3)),
}
KEYED = {keyed.name: keyed for options in TRANSPOSING.values() for keyed in options}


def instrument_named(text):
    """The instrument a name means: "Tenor sax", "t sax", "tenor saxophone", "Bb clarinet" and so on, or None."""
    words = text.lower().replace("saxophone", "sax").replace("bari ", "baritone ").strip()
    if not words:
        return None
    for name in sorted(BY_NAME, key=len, reverse=True):
        if name.lower() in words:
            return BY_NAME[name]
    shorthand = {"t sax": "Tenor sax", "a sax": "Alto sax", "s sax": "Soprano sax", "b sax": "Baritone sax", "horn": "French horn",
                 "trumpet": "Trumpet", "clarinet": "Clarinet", "bass": "Bass guitar"}
    for short, name in shorthand.items():
        if short in words:
            return BY_NAME[name]
    return None


def transposing_keys(name):
    """The common keys this instrument is written in, or () if it reads at concert pitch."""
    instrument = instrument_named(name) if name else None
    return TRANSPOSING.get(instrument.name, ()) if instrument else ()


HORN_WORDS = ("sax", "tenor", "alto", "soprano", "bari", "trumpet", "trombone", "clarinet", "flute", "horn", "cornet",
              "flugel", "tuba", "oboe", "bassoon")
VOICE_WORDS = ("voc", "voice", "sing", "choir")


def horns_without_voice(text):
    """A typed list with a horn in it and no singer: the split's "vocals" part is then the horns."""
    words = (text or "").lower()
    return any(word in words for word in HORN_WORDS) and not any(word in words for word in VOICE_WORDS)


def wants_six_parts(text):
    """Whether a typed list of instruments needs guitar or piano separated."""
    words = text.lower()
    return any(word in words for word in ("guitar", "piano", "keys", "keyboard"))


# Words that name an instrument; anything else in a list describes the next one ("upright bass", "t sax").
_INSTRUMENT_WORDS = {
    "drum", "drums", "kit", "percussion", "bass", "guitar", "guitars", "piano", "keys", "keyboard", "keyboards", "organ", "synth", "rhodes",
    "vocals", "vocal", "voice", "voices", "singer", "singing", "sax", "saxophone", "trumpet", "trombone", "clarinet", "flute", "violin",
    "viola", "cello", "fiddle", "banjo", "mandolin", "harmonica", "accordion", "horn", "horns", "tuba", "oboe", "bassoon", "harp", "vibes",
    "vibraphone", "marimba", "congas", "bongos", "tabla", "sitar", "oud", "ukulele", "strings", "brass", "pipes", "whistle", "bodhran"}
_TOGETHER = {("bass", "guitar"), ("bass", "clarinet"), ("bass", "drum"), ("drum", "kit"), ("drums", "kit")}
# A sax's voice on its own names that sax: "tenor", "alto", "soprano", "baritone" (or "bari").
_SAX_VOICES = {"baritone", "bari", "tenor", "alto", "soprano"}
# ...unless the next word is the instrument it describes: "tenor sax", "alto flute", "tenor banjo", "soprano voice".
_VOICED = {"sax", "saxophone", "flute", "clarinet", "recorder", "guitar", "banjo", "ukulele", "trombone", "horn", "voice",
           "vocals", "vocal", "singer", "violin", "viola"}
# "bass sax" is always a bass and a sax, never a bass saxophone (owner, 15 Nov: "probably never going to be a bass
# sax"; the tenor sax went missing when "bass sax drums" was read as one).


def split_list(text):
    """The instruments in a typed list, with or without commas: "piano bass drums" is three."""
    items = []
    for piece in text.replace(";", ",").replace("\n", ",").replace("&", ",").replace(" and ", ",").replace("/", ",").split(","):
        words = piece.split()
        group = []
        for index, word in enumerate(words):
            group.append(word)
            bare = word.lower().strip(".()")
            following = words[index + 1].lower().strip(".()") if index + 1 < len(words) else None
            if bare in _SAX_VOICES and following not in _VOICED:
                items.append(" ".join(group) + " sax")  # "tenor bass drums": a tenor sax (owner, 15 Nov)
                group = []
            elif bare in _INSTRUMENT_WORDS and (bare, following) not in _TOGETHER:
                items.append(" ".join(group))
                group = []
        if group:
            if items and words and not any(w.lower().strip(".()") in _INSTRUMENT_WORDS for w in group):
                items[-1] += " " + " ".join(group)  # "drum set": a word after the instrument stays with it
            else:
                items.append(" ".join(group))
    return [item.strip() for item in items if item.strip()]


def parts_from_list(text, names):
    """From a typed list ("bass, guitar, t sax" or "piano bass drums"): ({part: label}, [parts nothing was listed for])."""
    buckets = {}
    for item in split_list(text):
        word = item.lower()
        if not word:
            continue
        part = ("drums" if "drum" in word or "percussion" in word else
                "bass" if "bass" in word and "bassoon" not in word and "bari" not in word else
                "guitar" if "guitar" in word else
                "piano" if "piano" in word or word.startswith("key") else
                "vocals" if "voc" in word or "voice" in word or "sing" in word else "other")
        if part not in names:
            part = "other"
        buckets.setdefault(part, []).append(item[0].upper() + item[1:])
    if not buckets:
        return {}, []
    return {part: ", ".join(items) for part, items in buckets.items()}, [name for name in names if name not in buckets]


def single_line(notes, highest=67):
    """A bass part: one note at a time and in bass range. What else is heard has leaked from other instruments."""
    kept = []
    for note in sorted((n for n in notes if n[2] <= highest), key=lambda n: (n[0], n[2])):
        if kept and note[0] - kept[-1][0] < 0.08:
            continue  # struck together: the lowest is the bass
        kept.append(note)
    return kept


def one_note_at_a_time(notes, spans=None, together=0.06, blip=0.045):
    """Single note (owner, 15 Nov): for an instrument that plays one note at a time (saxes, woodwinds, a single
    line on piano or guitar), keep only the most likely note at each moment.

    ``spans`` [(start, end)] limits it to those stretches (None: the whole track). Notes are (start, end, midi,
    confidence, loudness, ...). Notes struck together keep the likeliest (an octave or twelfth above a nearly as
    likely note is its overtone, so the lower one); a note starting while another sounds cuts it short if it's
    nearly as likely, and is dropped as a ghost if much weaker; a blip just before a note a step away is a slide
    into it.
    """
    notes = sorted(notes, key=lambda n: (n[0], n[2]))
    if not notes:
        return []
    if spans is not None:
        spans = sorted(spans)
        inside = lambda n: any(a - 1e-6 <= n[0] < b for a, b in spans)
        chosen = [n for n in notes if inside(n)]
        others = [n for n in notes if not inside(n)]
        return sorted(others + one_note_at_a_time(chosen, None, together, blip), key=lambda n: (n[0], n[2]))
    loudest = max(n[4] for n in notes) or 1.0
    # Likelier: more confident, louder, and lasting (a 20 ms blip rarely is the note being played).
    score = lambda n: n[3] * (max(n[4], 1e-9) / loudest) ** 0.5 * min(1.0, (n[1] - n[0]) / 0.1) ** 0.5

    def pick(group):
        best = max(group, key=score)
        for n in sorted(group, key=lambda n: n[2]):  # the lowest that the best could be an overtone of
            if n[2] < best[2] and (best[2] - n[2]) in (12, 19, 24) and score(n) >= 0.5 * score(best):
                return n
        return best

    picked, group = [], [notes[0]]
    for n in notes[1:]:
        if n[0] - group[0][0] < together:
            group.append(n)
        else:
            picked.append(pick(group))
            group = [n]
    picked.append(pick(group))
    line = []
    for n in picked:
        if line and n[0] < line[-1][1]:
            held = line[-1]
            if score(n) < 0.6 * score(held):
                continue  # a ghost under a held note
            line[-1] = (held[0], max(held[0] + 0.01, n[0])) + tuple(held[2:])
        line.append(n)
    kept = []
    for index, n in enumerate(line):
        after = line[index + 1] if index + 1 < len(line) else None
        if (after is not None and n[1] - n[0] < blip and after[0] - n[1] < 0.03 and abs(after[2] - n[2]) <= 2
                and score(n) <= score(after)):
            continue  # sliding into the next note
        kept.append(n)
    return kept


def in_range(notes, instrument):
    """Only the notes the instrument can play. Notes are (start, end, midi, ...)."""
    return [note for note in notes if instrument.low <= note[2] <= instrument.high]


def drop_unlikely(notes, instrument, longest=8.0):
    """Remove a note outside the instrument's normal range when it sounds with a normal one two octaves or more away.

    Overtones show up as ghost notes far above what is being played: with a low
    and a very high note together, the low one is much more likely to be real.
    """
    if len(notes) < 2:
        return list(notes)
    starts = np.array([note[0] for note in notes], dtype=np.float64)
    ends = np.array([note[1] for note in notes], dtype=np.float64)
    pitches = np.array([note[2] for note in notes], dtype=np.int32)
    order = np.argsort(starts)
    starts_sorted, ends_sorted, pitches_sorted = starts[order], ends[order], pitches[order]
    normal_sorted = (pitches_sorted >= instrument.low) & (pitches_sorted <= instrument.usual)
    drop = np.zeros(len(notes), dtype=bool)
    for index in np.flatnonzero(~((pitches >= instrument.low) & (pitches <= instrument.usual))):
        begin, end = starts[index], ends[index]
        first = np.searchsorted(starts_sorted, begin - longest)
        last = np.searchsorted(starts_sorted, end)
        overlap = np.minimum(ends_sorted[first:last], end) - np.maximum(starts_sorted[first:last], begin)
        far = np.abs(pitches_sorted[first:last] - pitches[index]) >= 24
        if np.any(normal_sorted[first:last] & far & (overlap >= 0.5 * (end - begin))):
            drop[index] = True
    return [note for note, gone in zip(notes, drop) if not gone]
