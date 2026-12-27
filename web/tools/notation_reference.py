"""The desktop's answers for web/tools/test_notation.mjs: spelling, snapping, written rhythm, MusicXML and MIDI from
src/features/notation.py, rhythm.py and score_export.py, as JSON (inputs too, so the web modules get exactly the same).
Usage: python notation_reference.py <repo> <SDBuild folder> <out.json>
Real note lists come from note dumps in the SDBuild folder; the output stays there too (no music in the repo)."""
import base64
import hashlib
import json
import math
import os
import random
import sys

repo, sdbuild, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, repo)
from src.features import notation, rhythm  # noqa: E402
from src.features import score_export as se  # noqa: E402
from src.features.chords import find_chords  # noqa: E402

D = se.DIVISIONS
rng = random.Random(7)
out = {}


def load(path):
    with open(os.path.join(sdbuild, path), encoding="utf-8") as handle:
        return json.load(handle)


def plain(value):
    """Tuples to lists, sets to sorted lists, dicts with number keys to sorted pairs."""
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, set):
        return sorted(value)
    if isinstance(value, dict):
        return [[k, plain(v)] for k, v in sorted(value.items())]
    return value


# notation.py
out["spell"] = [[key, hint, [list(notation.spell(m, key, hint)) for m in range(12, 116)]]
                for key in range(-7, 8) for hint in (None, -1, 0, 1)]
labels = ["C", "Cm7", "F7", "B♭maj7", "E♭maj7", "Am7♭5", "D7", "Gm", "G7/B", "C♯dim", "F#m7", "Bb7", "Ebm6", "Ab6",
          "Db7b9", "E7#9", "D/C", "C/E", "Bdim", "F♯m7♭5", "Gsus", "", "N.C.", "x", "C7♭5", "Fm7/A♭", "A/C#"]
out["chord_hint"] = [[label, [notation.chord_hint(label, p) for p in range(-2, 14)]] for label in labels]
positions = [rng.uniform(0, 8) for _ in range(500)] + [k / 24 for k in range(0, 97)] + [k / 7 for k in range(0, 30)]
positions += [b + f for b in range(3) for f in (0.29, 0.36, 0.58, 0.72, 0.79, 0.86, 0.125, 0.375, 0.04, 0.96)]
out["snap_positions"] = positions
out["snap_beat"] = []
for sub in (1, 2, 4, notation.LIGHT):
    for even in (True, False):
        for swing in (True, False):
            for triplets in (True, False):
                for compound in (True, False):
                    out["snap_beat"].append([[sub, even, swing, triplets, compound],
                                             [notation.snap_beat(p, sub, even, swing, triplets, compound) for p in positions]])
sets = []
for _ in range(300):
    grid = rng.choice((2, 3, 4, 6, 12))
    n = rng.randint(1, 12)
    sets.append(sorted(rng.randint(0, 16 * grid) / grid + rng.gauss(0, rng.choice((0.0, 0.02, 0.05))) for _ in range(n)))
out["triplet_beats"] = [[s, plain(notation.triplet_beats(s, True)), plain(notation.triplet_beats(s, False))] for s in sets]
out["snap_in_beat"] = [[s, [notation.snap_in_beat(p, notation.triplet_beats(s), sw) for p in s for sw in (True, False)]] for s in sets]
out["smallest_step"] = [[sub, even, notation.smallest_step(sub, even)] for sub in (1, 2, 4, 16) for even in (True, False)]
out["key_alterations"] = [[k, notation.key_alterations(k)] for k in range(-7, 8)]

# rhythm.py: the sdtest t170 cases, random lines, and lines from real notes.
B = [0, 4 * D, 8 * D, 12 * D]
spells = [
    [[[0, D, "G"], [D, D // 2, "A"], [3 * D // 2, D // 2, "B"], [2 * D, D, "C"]], B, 4 * D, False, True],
    [[[0, 3 * D, "C"]], B, 4 * D, False, True],
    [[[0, 3 * D // 2, "D"], [3 * D // 2, D // 2, "C"]], B, 2 * D, False, True],
    [[[D, 2 * D, "H"]], B, 4 * D, False, True],
    [[[3 * D, 2 * D, "X"]], B, 8 * D, False, True],
    [[[D // 2, D, "S"], [3 * D // 2, D, "T"]], B, 4 * D, False, True],
    [[[D, 3 * D // 2, "Z"]], B, 4 * D, False, True],
    [[], B, 4 * D, False, True],
    [[[0, D, "a"]], [0, 3 * D, 6 * D], 6 * D, False, True],
    [[[0, D // 3, "a"], [D // 3, D // 3, "b"], [2 * D // 3, D // 3, "c"], [D, D, "d"]], B, 2 * D, False, True],
    [[[0, 2 * D // 3, "a"], [2 * D // 3, D // 3, "b"], [D, D, "c"], [2 * D, D // 3, "d"]], [0, 2 * D, 4 * D], 4 * D, True, True],
    [[[D, 7 * D, 60]], [D, 2 * D, 6 * D], 9 * D, False, True],  # pickup bar, tie over two bar lines
    [[[0, 3 * D, 60], [4 * D, 5 * D, 62]], [0, 3 * D, 6 * D, 9 * D, 14 * D], 14 * D, False, True],  # 3/4 then 5/4
]
for _ in range(400):
    meter = rng.choice(("4/4", "3/4", "2/4", "6/8", "9/8", "5/4", "pickup"))
    compound = meter in ("6/8", "9/8")
    per = {"4/4": 4, "3/4": 3, "2/4": 2, "6/8": 2, "9/8": 3, "5/4": 5, "pickup": 4}[meter]
    bar = per * D
    lines = [0] + [rng.choice((1, 2, 3)) * D + k * bar for k in range(6)] if meter == "pickup" else [k * bar for k in range(6)]
    step = rng.choice((D // 4, D // 2, D // 3, D // 6, D // 12, D // 5, D // 7, 35)) if not compound else rng.choice((D // 3, D // 6, D // 2))
    events, time = [], lines[0] + rng.randint(0, 4) * step
    end = lines[-1] + rng.choice((0, bar, bar // 2))
    while time < end - step:
        length = step * rng.choice((1, 1, 2, 3, 4, 6, 8, 12))
        if time + length > end:
            break
        events.append([time, length, rng.randint(40, 90)])
        time += length + step * rng.choice((0, 0, 0, 1, 2, 5))
    spells.append([events, lines, end, compound, rng.random() < 0.8])

# Real lines: notes quantized as the export does, the top note of each spot, ends from written_ends.
real = {"autumn": load("notation/autumn.json")}
for name in ("F3", "F15", "F7", "F11"):
    real[name] = load(f"shos/batch/{name}.json")
countdown = load("notestudy/jzprep/221.json")
real_lines = []
for name, data in real.items():
    beats, bars = data["beats"], sorted(data["bars"])
    compound = data.get("compound", data.get("meter") in ("6/8", "9/8", "12/8"))
    per_bar = data.get("per_bar") or 4
    notes = [n for n in data["notes"] if n[2] >= 60][:600]
    grid = se.Grid(beats, data["bpm"], origin=notes[0][0])
    for sub in (4, 2):
        ticks = se.quantize([n[:3] for n in notes], grid, sub, bars[0], per_bar, compound=compound)
        top = {}
        for on, off, midi in ticks:
            if on not in top or midi > top[on][1]:
                top[on] = (off, midi)
        onsets = sorted(top)
        played = [top[on][0] for on in onsets]
        bar_ticks = [k * per_bar * D for k in range(0, onsets[-1] // (per_bar * D) + 3)]
        ends = rhythm.written_ends(onsets, played, rhythm.SIXTEENTH, bar_ticks)
        events = [[on, end - on, top[on][1]] for on, end in zip(onsets, ends)]
        spells.append([events, bar_ticks, bar_ticks[-1], compound, True])
        real_lines.append([name, sub, onsets, played, bar_ticks])
out["rhythm_spell"] = [[case, plain(rhythm.spell(case[0], case[1], case[2], compound=case[3], even=case[4]))] for case in spells]

ends_cases = []
for _ in range(300):
    count = rng.randint(1, 16)
    onsets = sorted({rng.randint(0, 64) * rng.choice((105, 140, 210)) for _ in range(count)})
    played = [on + rng.choice((rng.randint(1, 900), rng.uniform(1, 1500))) for on in onsets]
    smallest = rng.choice((105, 140, 210, 420, 60))
    lines = [k * 4 * D for k in range(0, 20)] if rng.random() < 0.7 else []
    ends_cases.append([onsets, played, smallest, lines])
ends_cases += [[on, pl, rhythm.SIXTEENTH, bt] for _n, _s, on, pl, bt in real_lines]
out["written_ends"] = [[c, rhythm.written_ends(c[0], c[1], c[2], c[3])] for c in ends_cases]

grid_sets = sets + [[se.Grid(d["beats"], d["bpm"]).beat_of(n[0]) for n in d["notes"][:400]] for d in real.values()]
out["beat_grids"] = [[s, plain(rhythm.beat_grids(s, sw, cp)), [rhythm.snap_to(p, parts, sw) for p in s for parts in (1, 2, 3, 4, 6)]]
                     for s in grid_sets for sw in (True, False) for cp in (False, True)]

# score_export.py: MusicXML and MIDI.
CAMEL = {"perBar": "per_bar", "firstBar": "first_bar", "writtenOctave": "written_octave", "tabStrings": "tab_strings",
         "tabTuning": "tab_tuning", "barTimes": "bar_times", "keyChanges": "key_changes", "barLines": "bar_lines",
         "freeSpans": "free_spans"}


def kwargs(options, even):
    kw = {CAMEL.get(k, k): v for k, v in options.items() if k != "spans"}
    if "spans" in options:
        kw["rules"] = se.span_rules(options["spans"], even)
    if "tab_strings" in kw:
        kw["tab_strings"] = {(s, m): string for s, m, string in kw["tab_strings"]}
    return kw


def midi_bytes(write):
    path = out_path + ".tmp.mid"
    write(path)
    with open(path, "rb") as handle:
        data = handle.read()
    os.remove(path)
    return base64.b64encode(data).decode()


cases = []


def case(name, notes, beats, bpm, origin, options, full=True):
    cases.append(dict(name=name, notes=notes, beats=beats, bpm=bpm, origin=origin, options=options, full=full))


def window(notes, lo, hi):
    return [n for n in notes if lo <= n[0] < hi]


for name, data in real.items():
    beats, bars = data["beats"], sorted(data["bars"])
    compound = bool(data.get("compound", data.get("meter") in ("6/8", "9/8", "12/8")))
    per_bar = data.get("per_bar") or 4
    lo = beats[min(len(beats) - 1, bars[min(4, len(bars) - 1)])] - 0.3
    notes = window(data["notes"], lo, lo + 35)
    first = bars[0]
    base = dict(perBar=per_bar, firstBar=first, compound=compound, bpm=data["bpm"])
    chords = [list(c) for c in find_chords(notes, beats, bars, 0)]
    bar_times = [beats[i] for i in bars if 0 <= i < len(beats)]
    mid = notes[len(notes) // 2][0]
    origin = notes[0][0]
    case(f"{name} plain", notes, beats, data["bpm"], origin, dict(base, chords=chords, key=-1))
    case(f"{name} 8ths swing", notes, beats, data["bpm"], origin, dict(base, subdivision=2, key=2))
    case(f"{name} light", notes, beats, data["bpm"], origin, dict(base, subdivision=16, chords=chords))
    case(f"{name} quarters", notes, beats, data["bpm"], origin, dict(base, subdivision=1, swing=False))
    case(f"{name} notes only", notes, beats, data["bpm"], origin, dict(base, bars=False))
    case(f"{name} odd 16ths", notes, beats, data["bpm"], origin, dict(base, even=False, key=-4))
    strings = [[n[0], n[2], rng.randint(1, 6)] for n in notes[::7]]
    case(f"{name} guitar tab", notes, beats, data["bpm"], origin,
         dict(base, clef="treble", writtenOctave=12, tab="both", tabStrings=strings, chords=chords))
    case(f"{name} drop D tab only", notes, beats, data["bpm"], origin,
         dict(base, tab="only", tabTuning=[64, 59, 55, 50, 45, 38], subdivision=2))
    case(f"{name} everything", notes, beats, data["bpm"], origin,
         dict(base, barTimes=bar_times, keyChanges=[[mid, -3], [mid + 8, 4]], spans=[[lo + 5, lo + 12, 0], [mid, mid + 6, 2]],
              barLines=False, fermatas=[notes[10][0], mid + 1.0], transpose=[2, 1], title="A & B <test>", clef="bass"))
    if name == "autumn":
        case("autumn whole", data["notes"], beats, data["bpm"], data["notes"][0][0], dict(base, chords=None), full=False)
# Countdown: no beat, a steady grid.
cd = countdown["notes"][:500]
case("countdown steady", cd, [], 340.0, cd[0][0], dict(perBar=4, bpm=340.0, key=-3))
case("countdown steady 8ths", cd, [], 340.0, cd[0][0], dict(perBar=4, subdivision=2, key=-3, writtenOctave=12, clef="treble"))

# Synthetic lines.
bpm, beat = 120.0, 0.5
even_beats = [i * beat for i in range(200)]
swing8 = [(b * beat + (0.0 if k == 0 else 0.33), b * beat + (0.3 if k == 0 else 0.48), 64 + (b + k) % 7)
          for b in range(32) for k in (0, 1)]
case("swing eighths", swing8, even_beats, bpm, 0.0, dict(subdivision=2))
case("swing eighths 16ths grid", swing8, even_beats, bpm, 0.0, dict(subdivision=4, swing=False))
trip = [(b * beat + k * beat / 3 + rng.gauss(0, 0.005), b * beat + (k + 1) * beat / 3 - 0.02, 60 + k * 4) for b in range(24) for k in range(3)]
case("triplets", trip, even_beats, bpm, 0.0, dict(subdivision=2))
case("triplets 16ths", trip, even_beats, bpm, 0.0, dict(subdivision=4))
ties = [(3.5 * beat + 8 * beat * k, 6 * beat + 8 * beat * k, 55 + k) for k in range(8)] + [(1.0, 1.2, 79), (9.1, 9.3, 48)]
case("ties over bar lines", ties, even_beats, bpm, 0.0, dict())
rests = [(b * beat, b * beat + 0.2, 72) for b in range(0, 60, 3)] + [(b * beat + 0.25, b * beat + 0.37, 36) for b in range(1, 60, 5)]
case("rests", rests, even_beats, bpm, 0.0, dict(key=3))
six8 = [(i * beat / 3, i * beat / 3 + 0.15, 60 + i % 12) for i in range(48)] + [(30 * beat / 3, 36 * beat / 3, 48)]
case("six eight", six8, even_beats, bpm, 0.0, dict(perBar=2, compound=True, subdivision=2, bpm=80.0))
case("six eight 16ths", six8, even_beats, bpm, 0.0, dict(perBar=2, compound=True, subdivision=4))
waltz = [(i * beat, i * beat + 0.4 * (1 + i % 3), 50 + (i * 5) % 24) for i in range(36)]
case("three four", waltz, even_beats, bpm, 0.0, dict(perBar=3, chords=[[0.0, "C"], [1.5, "G7/B"], [3.0, "Am"], [4.5, "F♯m7♭5"]]))
pickup = [(1.0 + i * beat, 1.0 + i * beat + 0.45, 60 + i % 8) for i in range(30)]
case("pickup", pickup, even_beats, bpm, 0.0, dict(firstBar=3))
case("pickup 3/4", pickup, even_beats, bpm, 0.0, dict(firstBar=2, perBar=3))
keys = [(i * beat, i * beat + 0.45, 58 + (i * 7) % 15) for i in range(64)]
case("key changes", keys, even_beats, bpm, 0.0, dict(keyChanges=[[8.0, -3], [16.1, 5], [24.0, 0]],
                                                      barTimes=[even_beats[i] for i in range(0, 80, 4)]))
odd_bars = [even_beats[i] for i in (0, 4, 9, 13, 16, 20, 32, 36)]
case("odd bars", keys, even_beats, bpm, 0.0, dict(barTimes=odd_bars))
heard = [1.0 + i * 0.5 for i in range(30)]
held = [(1.0 + i * 0.5, 1.4 + i * 0.5, 60 + i % 5) for i in range(10)] + [(6.0, 7.4, 67), (8.0, 9.0, 64)]
case("fermatas and free spans", held, heard, 120.0, 1.0, dict(perBar=3, fermatas=[4.0], freeSpans=[[5.5, 7.5]],
                                                             barTimes=[heard[i] for i in (0, 3, 6, 9, 13, 16, 19)]))
case("as played spans", keys, even_beats, bpm, 0.0, dict(subdivision=2, spans=[[2.0, 6.0, 0], [10.0, 12.0, 1]], even=False))
case("empty", [], even_beats, bpm, 0.0, dict())
case("one note", [(0.3, 0.4, 61)], [], 90.0, 0.3, dict(bpm=90.5))

out["xml"] = []
for c in cases:
    options = c["options"]
    even = options.get("even", True)
    grid = se.Grid(c["beats"], c["bpm"], origin=c["origin"])
    kw = kwargs(options, even)
    xml = se.music_xml(c["notes"], grid, **kw)
    q = se.quantize([n[:3] for n in c["notes"]], grid, kw.get("subdivision", 4), kw.get("first_bar", 0), kw.get("per_bar", 4), even,
                    kw.get("swing", True), compound=kw.get("compound", False), rules=kw.get("rules"))
    qmidi = midi_bytes(lambda p: se.quantized_midi(p, c["notes"], grid, c["bpm"], kw.get("per_bar", 4), kw.get("subdivision", 4),
                                                    kw.get("first_bar", 0), even=even, swing=kw.get("swing", True),
                                                    compound=kw.get("compound", False), rules=kw.get("rules")))
    played = [(n[0], n[1], n[2], n[3] if len(n) > 3 else 0.5) for n in c["notes"]]
    pmidi = midi_bytes(lambda p: se.write_midi(p, [(n[0], n[1], n[2], 30 + int(min(n[3], 1.0) * 97)) for n in played], c["bpm"])) if played else None
    entry = dict(c, quantized=plain(q), midi=qmidi, played_midi=pmidi, xml_sha256=hashlib.sha256(xml.encode()).hexdigest(), xml_length=len(xml))
    if c["full"]:
        entry["xml"] = xml
    out["xml"].append(entry)

with open(out_path, "w", encoding="utf-8") as handle:
    json.dump(out, handle, ensure_ascii=False)
print("cases", len(out["xml"]), "spells", len(out["rhythm_spell"]), "written_ends", len(out["written_ends"]), flush=True)
