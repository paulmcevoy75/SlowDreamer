"""The desktop's answers for web/tools/test_ireal.mjs: iReal Pro charts read, lined up and placed, the library's title
matching, and chords found from notes, as JSON on stdout (inputs too, so the web modules get exactly the same).
Usage: python ireal_reference.py <repo> <sdtest folder>  (the sample charts stay in the sdtest folder, not the repo)."""
import json
import os
import random
import sys

repo, samples = sys.argv[1], sys.argv[2]
sys.path.insert(0, repo)
os.environ.setdefault("LOCALAPPDATA", os.path.join(samples, "_none"))
from src.features import chords, ireal, ireal_library as lib  # noqa: E402

out = {}
texts = {name: open(os.path.join(samples, name), encoding="utf-8").read() for name in ("ireal_three.txt", "ireal_small.html")}
out["texts"] = texts
out["songs"] = {name: [dict(title=s.title, composer=s.composer, style=s.style, key=s.key, music=s.music, raw=s.raw,
                            bars=s.bars, chorus=s.chorus()) for s in ireal.songs_in(text)] for name, text in texts.items()}
every = [s for text in texts.values() for s in ireal.songs_in(text)]
symbols = sorted({c for s in every for bar in s.chorus() for c in bar})
out["transpose"] = [[c, t, f, ireal.transpose(c, t, f)] for c in symbols for t in range(-3, 12) for f in (True, False)]
named = sorted({ireal.transpose(c, t) for c in symbols for t in range(12)}) + ["Cmaj7", "Dø7", "Ebm7b5", "C♯m", "Gdim"]
out["chord_notes"] = [[c, (lambda n: [n[0], sorted(n[1])] if n else None)(ireal.chord_notes(c))] for c in named]
rng = random.Random(5)
out["likeness"] = [[a, b, ireal.likeness(a, b)] for a, b in ((rng.choice(named), rng.choice(named)) for _ in range(3000))]
out["key_signature"] = [[k, t, ireal.key_signature(k, t), list(ireal.key_tonic(k))]
                        for k in ("C", "Bb", "F#", "C-", "Eb-", "G#-", "Cb", "", "X", None) for t in range(-6, 7)]

# Lining up: t168's cases, then many more of the same kind.
attya = next(s for s in every if s.title == "All The Things You Are")
chart = attya.chorus()
pool = ["Cm7", "F7", "B♭maj7", "E♭", "Am7♭5", "D7", "Gm", "C", "G7", "Dm7", "Fmaj7", "A7"]
cases = []


def case(name, chart, found, bars, steady=None, latest=None):
    first, semi, fit, clear = ireal.match(chart, found, bars, latest, steady)
    cases.append(dict(name=name, chart=chart, found=found, bars=bars, steady=steady, latest=latest,
                      match=[first, semi, fit, clear], key_from=list(ireal.key_from(chart, found, bars, first)),
                      place=ireal.place(chart, bars, first, semi), place_sharp=ireal.place(chart, bars, first, semi, False, len(bars) // 2)))


for agree, intro, shift, seed in ((0.6, 8, 2, 1), (0.4, 12, 5, 3), (0.3, 0, 0, 4)):
    rng = random.Random(seed)
    bars = [i * 2.0 for i in range(intro + 4 * len(chart))]
    found = [(t, rng.choice(pool) if j < intro or rng.random() > agree else ireal.transpose(chart[(j - intro) % len(chart)][0], shift))
             for j, t in enumerate(bars)]
    case(f"t168 {int(agree * 100)}% intro {intro} key +{shift}", chart, found, bars)
rng = random.Random(9)
bars = [i * 2.0 for i in range(8 + 4 * len(chart))]
found = [(t, rng.choice(pool) if j < 8 or rng.random() > 0.6 else ireal.transpose(chart[(j - 8) % len(chart)][0], 2)) for j, t in enumerate(bars)]
for other in (s for s in every if s is not attya and s.title in ("Moose The Mooche", "A Foggy Day")):
    case(f"t168 another tune {other.title}", other.chorus(), found, bars)
rng = random.Random(11)
bars = [i * 2.0 for i in range(len(chart) + 3 * len(chart))]
found = [(t, rng.choice(pool) if j < len(chart) or rng.random() > 0.5 else ireal.transpose(chart[(j - len(chart)) % len(chart)][0], 0))
         for j, t in enumerate(bars)]
case("t168 intro as long as the tune", chart, found, bars)
for seed in (12, 13, 14):
    rng = random.Random(seed)
    bars = [i * 2.0 for i in range(6 + 3 * len(chart))]
    found = [(t, rng.choice(pool) if j < 6 or rng.random() > 0.4 else ireal.transpose(chart[(j - 6) % len(chart)][0], 3)) for j, t in enumerate(bars)]
    case(f"t168 out-of-time intro seed {seed} hinted", chart, found, bars, steady=6)
    case(f"t168 out-of-time intro seed {seed} far hint", chart, found, bars, steady=20)
charts = [s.chorus() for s in every]
for seed in range(40):
    rng = random.Random(100 + seed)
    c = rng.choice(charts)
    intro, shift, agree = rng.randint(0, 40), rng.randint(0, 11), rng.uniform(0.2, 0.7)
    bars, t = [], rng.uniform(0, 3)
    for _ in range(intro + rng.randint(1, 4) * len(c)):
        bars.append(round(t, 3))
        t += rng.uniform(1.5, 2.5)
    found = []
    for j, b in enumerate(bars):
        if rng.random() < 0.15:
            continue
        bar = c[(j - intro) % len(c)]
        label = ireal.transpose(bar[0], shift) if j >= intro and rng.random() < agree else rng.choice(pool)
        found.append((round(b + rng.uniform(-0.04, 0.3), 3), label))
        if len(bar) > 1 and rng.random() < 0.5:
            found.append((round(b + 0.9, 3), ireal.transpose(bar[1], shift)))
    found.sort()
    steady = rng.choice([None, intro, intro + rng.randint(-3, 3)])
    case(f"random {seed}", c, found, bars, steady=steady, latest=rng.choice([None, None, 30]))
out["match"] = cases

# The library (t191's names, then more).
charts = lib.index(texts["ireal_small.html"])
big = charts + [{"title": t, "composer": "", "style": "", "key": "", "raw": ""} for t in
                ("Ko-Ko", "Upper Manhattan Medical Group", "Raincheck", "Body And Soul", "Confirmation", "Rain", "Peace",
                 "DC - Donna Lee - 2", "ER - Come Rain Or Come Shine (1946)", "Yaô", "Bye-Ya", "West End Blues", "Twisted Blues",
                 "Every Time We Say Goodbye", "Rock-a-bye Your Baby With A Dixie Melody", "U.M.M.G.", "Don't Blame Me",
                 "Epistrophy", "Donna Lee", "Body And Soul 2", "Stella By Starlight", "Autumn Leaves")]
names = ["01 Tenor Madness", "Charlie Parker - Koko", "Rain Check", "Coleman Hawkins-Body and Soul", "Dexter Gordon - Confirmation",
         "Peace (Album Version", "Matrix", "38 Bye-Ya", "Bye-Ya   Epistrophy", "Ev'ry Time We Say Goodbye",
         "Rock-a-bye Your Baby", "Bye-Ya Bass Line Play Along Backing Track", "Thelonious Monk - Bye-Ya [Live]",
         "U.M.M.G. (Upper Manhattan Medical Group)", "dont blame me", "Stela by Starlite", "Autum Leaves_take 2",
         "Twisted", "Donna Lee - Charlie Parker - 1947", "Blood Count", "'S Wonderful", "Wonderful", "x", ""]
out["library"] = dict(
    index=charts, big=big,
    clean=[[c["title"], lib.clean_title(c["title"])] for c in big],
    versions=[[n, lib.name_versions(n)] for n in names],
    likeness=[[a, b, lib.likeness(a, b)] for a in [lib.clean_title(c["title"]) for c in big] for b in
              {v for n in names for v in lib.name_versions(n)}],
    matches=[[n, [[s, c["title"]] for s, c in lib.matches(big, n)], [[s, c["title"]] for s, c in lib.matches(big, n, limit=1)]] for n in names],
    ranked=[[n, [c["title"] for c in lib.ranked(big, n)]] for n in names],
    merged=[c["title"] for c in lib.merged(charts[:2], [dict(charts[1], raw="changed"), charts[2]])],
    tune_count=lib.tune_count(big))

# Chords from notes: t143 and t41, then random bars.
cc = []


def chord_case(name, notes, beats, bars, key=0):
    cc.append(dict(name=name, notes=[list(n) for n in notes], beats=beats, bars=sorted(bars), key=key,
                   found=[list(x) for x in chords.find_chords(notes, beats, bars, key)]))


beats = [0.5 * i for i in range(17)]
mk = lambda start, end, midis, conf=0.9: [(start, end, m, conf, 0.1, 0.0, 0.0, 2.0) for m in midis]  # noqa: E731
chord_case("t143 bar first", mk(0.0, 2.0, [48, 64, 67, 72]) + mk(1.0, 1.5, [74], 0.6) + mk(2.0, 3.0, [50, 65, 69, 72]) + mk(3.0, 4.0, [43, 65, 71, 74]),
           beats, [0, 4, 8, 12])
chord_case("t143 bass alone", [(0.0, 0.5, 48, 0.9, 0.1, 0.0, 0.0, 2.0), (0.5, 1.0, 52, 0.9, 0.1, 0.0, 0.0, 2.0),
                               (1.0, 1.5, 53, 0.9, 0.1, 0.0, 0.0, 2.0), (1.5, 2.0, 55, 0.9, 0.1, 0.0, 0.0, 2.0)], beats, [0, 4, 8, 12])
progression = [(50, [53, 57, 60, 64]), (43, [53, 59, 62, 65]), (48, [52, 55, 59, 64]), (48, [52, 55, 59, 64]),
               (45, [55, 61, 64, 67]), (50, [53, 57, 60, 64])]
notes = []
for bar, (bass, upper) in enumerate(progression):
    t = 0.5 + bar * 2.0
    notes.append((t, t + 1.9, bass, 0.9, 0.5, 0.0))
    notes += [(t, t + 1.9, m, 0.9, 0.5, 0.0) for m in upper]
    notes.append((t + 1.0, t + 1.4, 76 + bar % 3, 0.9, 0.5, 0.0))
beats41 = [0.5 + i * 0.5 for i in range(60)]
chord_case("t41 ii-V-I", sorted(notes), beats41, set(range(0, 60, 4)))
chord_case("t41 bass only", [(0.5 + b * 0.5, 0.5 + b * 0.5 + 0.9, m, 0.9, 0.5, 0.0) for b, m in [(0, 48), (2, 43), (4, 48), (6, 53)]],
           beats41, set(range(0, 60, 4)))
shapes = list(chords.SHAPES.values())
for seed in range(60):
    rng = random.Random(1000 + seed)
    per = rng.choice([3, 4, 4, 4])
    beat_len = rng.uniform(0.3, 0.8)
    beats = [round(0.2 + i * beat_len + rng.uniform(-0.02, 0.02), 4) for i in range(per * 8 + 1)]
    notes = []
    for b in range(8):
        root = rng.randrange(12)
        kind = rng.random()
        halves = 2 if per == 4 and rng.random() < 0.4 else 1
        span = 2 if halves == 2 else per
        for half in range(halves):
            s = beats[b * per + half * span]
            e = beats[min(b * per + (half + 1) * span, len(beats) - 1)]
            if half == 1:
                root = (root + rng.choice([5, 7, 2, 9])) % 12
            if kind < 0.7:  # chord instruments
                for i in rng.choice(shapes):
                    if rng.random() < 0.85:
                        notes.append((round(s + rng.uniform(0, 0.05), 4), round(e - rng.uniform(0, 0.1), 4), 60 + (root + i) % 12, 0.8))
            if rng.random() < 0.9:  # bass
                bass = 36 + (root + rng.choice([0, 0, 0, 4, 7, 10])) % 12
                notes.append((round(s, 4), round(s + rng.uniform(0.2, 1.0) * (e - s), 4), bass, 0.9))
            if kind >= 0.7:  # a walking bass on the other beats
                for k in range(1, per):
                    t = beats[b * per + k]
                    notes.append((round(t, 4), round(t + beat_len * 0.9, 4), 36 + (root + rng.choice([2, 4, 5, 7, 10, 11])) % 12, 0.9))
            for k in range(rng.randint(0, 3)):  # a melody
                t = rng.uniform(s, e)
                notes.append((round(t, 4), round(t + rng.uniform(0.1, 0.6), 4), rng.randint(70, 84), 0.7))
    chord_case(f"random {seed}", notes, beats, list(range(0, len(beats) - 1, per)), key=rng.randint(-5, 6))
out["chords"] = cc
out["note_name"] = [[pc, k, chords.note_name(pc, k)] for pc in range(12) for k in range(-6, 7)]
labels = ["C", "B♭m7", "F♯7", "E♭maj7/G", "Dm7♭5", "A/C♯", "Gb6", "Cbm"]
out["transpose_label"] = [[l, s, k, chords.transpose_label(l, s, k)] for l in labels for s in (-2, 0, 5) for k in (-2, 0, 3)]
out["harmony_xml"] = [[l, o, chords.harmony_xml(l, o)] for l in ["C", "B♭m7/F", "F♯m7♭5", "Gdim", "Am6"] for o in (0, 2)]
sys.stdout.reconfigure(encoding="utf-8")
print(json.dumps(out, ensure_ascii=False))
