"""The desktop's answers for web/tools/test_filters.mjs: the Filters and Tuning menus' work (src/ui/notes_panel.py,
src/features/instruments.py, jazz_finder.drop_overtones, worker.measure_cents), as JSON with the inputs, so
web/js/filters.js gets exactly the same.
Usage: python filters_reference.py <repo> <SDBuild folder> <out.json>
Real notes come from cached note dumps in the SDBuild folder (sdtest/chordcheck_cache); the output stays there too
(no music in the repo). filter_part and set_part_notes read widgets, so a stand-in panel gives them the switches and
set_part_notes' few lines of snapping are copied here."""
import glob
import json
import math
import os
import random
import sys
from types import SimpleNamespace

repo, sdbuild, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, repo)
import numpy as np  # noqa: E402
from src.ui import notes_panel as np_  # noqa: E402
from src.ui.notes_panel import NotesPanel  # noqa: E402
from src.features import instruments as ins  # noqa: E402
from src.features.jazz_finder import drop_overtones  # noqa: E402
from src.features.worker import measure_cents  # noqa: E402

DEFAULTS = {"hideDoubtful": 0, "ignoreLow": None, "ignoreHigh": None, "minLength": 0, "octaves": False, "unlikely": False,
            "inRange": False, "instrument": None, "speech": False, "manualReference": None, "transpose": 0, "single": None,
            "deleted": [], "classical": False, "part": None, "partInstrument": None, "reference": None}


def full(note):
    """A web note filled out as filters.js does."""
    n = [note[0], note[1], note[2], note[3], note[4] if len(note) > 4 else 1.0, note[5] if len(note) > 5 else 0.0,
         note[6] if len(note) > 6 else 0.0]
    return tuple(n + list(note[7:8]))


def plain(value):
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, (np.floating, np.integer)):
        return value.item()
    return value


def switch(value):
    return SimpleNamespace(isChecked=lambda: value, value=lambda: value, currentData=lambda: value)


def desk(notes, options):
    """What the desktop shows for these notes with these switches: (notes, reference, reliable)."""
    o = dict(DEFAULTS, **options)
    events = [full(n) for n in notes]
    auto, reliable = np_.tuning_reference(events)
    sensitivity = 100 - o["hideDoubtful"]
    single = [tuple(s) for s in o["single"]] if o["single"] is not None else None
    deleted = [tuple(d) for d in o["deleted"]]
    if o["part"] is not None:
        panel = SimpleNamespace(
            filters_on=switch(True), sensitivity=switch(sensitivity), lowest=switch(np_.LOW), highest=switch(np_.HIGH),
            octaves=switch(o["octaves"]), min_length=switch(o["minLength"]), speech=switch(o["speech"]),
            ignore_low=switch(o["ignoreLow"]), ignore_high=switch(o["ignoreHigh"]), unlikely=switch(o["unlikely"]),
            part_instruments={o["part"]: o["partInstrument"]} if o["partInstrument"] else {},
            single_spans=[{"start": a, "end": b, "part": o["part"]} for a, b in single] if single else [])
        panel.bass_parts = lambda: NotesPanel.bass_parts(panel)
        panel.single_for = lambda part: NotesPanel.single_for(panel, part)
        kept = NotesPanel.filter_part(panel, events, o["part"])
        # set_part_notes, without its widgets
        low, high = o["ignoreLow"], o["ignoreHigh"]
        kept = [n for n in kept if (low is None or n[2] >= low) and (high is None or n[2] <= high)]
        reference = o["manualReference"] if o["manualReference"] is not None else o["reference"] if o["reference"] is not None else auto
        out = []
        for n in kept:
            true = n[2] + ((n[6] if len(n) > 6 else 0.0) - reference) / 100.0
            midi = int(round(true))
            out.append((n[0], n[1], midi, n[3], n[4], (true - midi) * 100.0))
        return np_.without_deleted(out, deleted, o["part"], 0), reference, reliable
    settings = {
        "filters": (True, sensitivity, np_.LOW, np_.HIGH, o["octaves"], o["minLength"] / 1000, o["speech"]),
        "smart": None, "manual": o["manualReference"], "transpose": o["transpose"],
        "ignore": (o["ignoreLow"], o["ignoreHigh"]),
        "instrument": ins.BY_NAME.get(o["instrument"]), "in_range": o["inRange"], "unlikely": o["unlikely"],
        "deleted": deleted, "single": single, "classical": o["classical"],
    }
    return NotesPanel._work_out_notes(None, events, settings)


# ----- inputs ----------------------------------------------------------------------------------------------------

real = []
cache = os.path.join(sdbuild, "sdtest", "chordcheck_cache")
for first in sorted(glob.glob(os.path.join(cache, "*.notes0.json"))):
    key = os.path.basename(first).split(".")[0]
    notes = []
    for chunk in range(3):
        path = os.path.join(cache, f"{key}.notes{chunk}.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as handle:
                notes += json.load(handle)
    real.append((key, notes))

rng = random.Random(11)


def synthetic(count, fields, span=20.0):
    """Random notes with every awkward case: repeats, chords, octaves, semitones, speech, cents on the halves."""
    notes = []
    for _ in range(count):
        start = round(rng.uniform(0, span), 4)
        midi = rng.choice([rng.randint(21, 108), rng.randint(36, 72), rng.randint(15, 115)])
        note = [start, round(start + rng.choice([0.02, 0.04, 0.08, 0.15, 0.4, 1.2, rng.uniform(0.01, 3)]), 4), midi,
                round(rng.uniform(0.1, 1.0), 3), round(rng.choice([rng.uniform(0, 0.3), 1e-5, 0.0]), 5),
                rng.choice([0.0, 0.0, 0.7, 0.3]), rng.choice([0.0, 50.0, -50.0, round(rng.uniform(-70, 70), 1)]),
                rng.choice([0.5, 1.6, 99.0])]
        notes.append(note[:fields])
        if rng.random() < 0.3:  # a partner: the same pitch again, an octave, a twelfth or a semitone, together
            twin = list(note)
            twin[0] = round(start + rng.choice([0.0, 0.01, 0.03, 0.05, 0.07, 0.2]), 4)
            twin[1] = round(twin[0] + rng.uniform(0.02, 1.0), 4)
            twin[2] = midi + rng.choice([0, 12, 19, 24, 1, -1, -12, 2])
            twin[3] = round(rng.uniform(0.1, 1.0), 3)
            notes.append(twin[:fields])
    return notes


sets = {
    "real": [(key, notes) for key, notes in real],
    "synth8": [(f"s8-{i}", synthetic(rng.randint(5, 400), 8)) for i in range(12)],
    "synth7": [(f"s7-{i}", synthetic(rng.randint(5, 200), 7)) for i in range(4)],
    "web4": [(f"w4-{i}", synthetic(rng.randint(5, 200), 4)) for i in range(6)],
}

OPTIONS = [
    {},
    {"hideDoubtful": 40, "minLength": 80, "octaves": True},
    {"hideDoubtful": 100, "speech": True, "ignoreLow": 40, "ignoreHigh": 84, "transpose": 2},
    {"hideDoubtful": 15},
    {"instrument": "Alto sax", "inRange": True, "single": [[0, 1e12]]},
    {"instrument": "Bass guitar", "inRange": True, "octaves": True, "unlikely": True, "manualReference": 20.0,
     "deleted": [[1.0, 40, None], [5.0, 45, None]]},
    {"instrument": "Piano", "unlikely": True, "classical": True, "single": [[2.0, 9.0], [20.0, 30.0]], "transpose": -3},
    {"unlikely": True},
    {"manualReference": -48.3, "transpose": 12},
    {"part": "bass", "reference": 12.5},
    {"part": "piano", "unlikely": True, "hideDoubtful": 30},
    {"part": "other", "partInstrument": "Double bass", "ignoreLow": 30},
    {"part": "vocals", "single": [[0, 1e12]], "deleted": [[3.0, 60, "vocals"]], "octaves": True},
]

out = {"options": OPTIONS, "sets": {}, "pipeline": [], "functions": [], "cents": []}
for group, items in sets.items():
    out["sets"][group] = [[key, notes] for key, notes in items]
    for key, notes in items:
        for index, options in enumerate(OPTIONS):
            got, reference, reliable = desk(notes, options)
            out["pipeline"].append([group, key, index, plain(got), float(reference), bool(reliable)])
        events = [full(n) for n in notes]
        raw = sorted(events)
        fns = {
            "mergeHeld": np_.merge_held(events),
            "referenceCents": list(np_.tuning_reference(events)),
            "oneNoteAtATime": ins.one_note_at_a_time(events),
            "oneNoteSpans": ins.one_note_at_a_time(events, [(3.0, 8.0), (0.0, 2.0)]),
            "singleLine": ins.single_line(events),
            "dropUnlikely": ins.drop_unlikely(events, ins.BY_NAME["Alto sax"]),
            "dropUnlikelyAny": ins.drop_unlikely(events, ins.ANY_INSTRUMENT),
            "inRange": ins.in_range(events, ins.BY_NAME["Trumpet"]),
            "classicalTidy": np_.classical_tidy(events),
            "dropSemitoneGhosts": np_.drop_semitone_ghosts(events),
            "dropSemitoneGhostsChord": np_.drop_semitone_ghosts(events, together=1.0) if len(events) < 300 else None,
            "dropOvertones": drop_overtones(raw) if len(raw) < 1500 else None,
            "filterNotes": np_.filter_notes(events, True, 35, 30, 100, True, 0.05, True),
        }
        out["functions"].append([group, key, {name: plain(value) for name, value in fns.items() if value is not None}])

# measure_cents on made-up tones: [midi, true frequency, seconds, harmonic level, bends]
for midi, hz, seconds, harm, bends in [(69, 440.0, 0.5, 0.0, []), (69, 446.0, 1.5, 0.3, []), (60, 258.0, 0.3, 0.5, [1, 2]),
                                       (45, 112.0, 0.8, 0.2, []), (84, 1040.0, 0.05, 0.0, [3, -1, 2, 0]),
                                       (40, 81.0, 2.5, 0.6, []), (100, 2700.0, 0.4, 0.0, []), (30, 46.0, 1.0, 0.0, [-3])]:
    t = np.arange(int(seconds * 44100)) / 44100.0
    tone = (0.5 * np.sin(2 * np.pi * hz * t) + harm * np.sin(2 * np.pi * 2 * hz * t)).astype(np.float32)
    out["cents"].append([midi, hz, seconds, harm, bends, float(measure_cents(tone, midi, np.array(bends, dtype=float)))])



def tuning_text(cents, reliable, manual):
    """_apply_notes' line above the A = box."""
    hertz = 440.0 * 2 ** (cents / 1200.0)
    if manual is not None:
        return f"Your setting: A = {hertz:.1f} Hz"
    if reliable:
        return f"This recording's A: {hertz:.1f} Hz"
    return f"A is unclear, about {hertz:.1f} Hz. Adjust it below if notes look off."


out["tuning"] = [[c, r, m, tuning_text(c, r, m)] for c, r, m in [(0.0, True, None), (13.7, True, None), (-31.2, False, None), (25.0, True, 25.0)]]
out["sorder"] = [list(group) for group in ins.SET_ORDER]
out["ranges"] = {i.name: [i.low, i.high, i.usual, i.semitones, i.fifths] for i in ins.BY_NAME.values()}
out["lists"] = {"one": sorted(ins.ONE_NOTE_AT_A_TIME), "basses": sorted(ins.BASSES), "up": sorted(ins.OCTAVE_UP)}
out["landmarks"] = {str(k): v for k, v in np_.LANDMARKS.items()}

os.makedirs(os.path.dirname(out_path), exist_ok=True)
with open(out_path, "w", encoding="utf-8") as handle:
    json.dump(out, handle)
print(f"wrote {out_path}: {len(out['pipeline'])} pipeline cases, {len(out['functions'])} function sets")
