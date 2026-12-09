"""iReal Pro charts (owner, 20 Nov): read them, line them up with the bars found in a recording, and give their chords.

iReal Pro shares charts as "irealb://" links (a playlist exported as an HTML page holds one link per playlist). Each
song is "title=composer=...=style=key=...=music=...", the music scrambled in 50-character blocks; unscrambled, it is a
row of cells: chords, bar lines | [ ] { } Z, endings N1 N2, time signatures T44, section marks *A, comments <...>, and
x (the bar before again), r (the two bars before again), n (no chord), p (the chord before goes on).

`songs_in(text)` -> [Song]; `Song.chorus()` -> one time through the form as bars [[chord, ...], ...];
`match(chart_bars, found, bar_times)` -> (first bar, semitones); `place(...)` -> [(seconds, label)] for the staff.
"""
import re
import urllib.parse
from dataclasses import dataclass, field

NAMES_FLAT = ["C", "D♭", "D", "E♭", "E", "F", "G♭", "G", "A♭", "A", "B♭", "B"]
NAMES_SHARP = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"]
NATURAL = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
CHORD = re.compile(r"([A-GW][b#]?)((?:sus|alt|add|[+\-^\dhob#])*)(\*[^*]*\*)?(/[A-G][b#]?)?")


def _obfusc50(block):
    out = list(block)
    for i in range(5):
        out[49 - i], out[i] = block[i], block[49 - i]
    for i in range(10, 24):
        out[49 - i], out[i] = block[i], block[49 - i]
    return "".join(out)


def unscramble(music):
    """The music field as written: the published iReal Pro format (blocks of 50 swapped end for end)."""
    if music.startswith("1r34LbKcu7"):
        music = music[len("1r34LbKcu7"):]
    out = ""
    while len(music) > 51:
        out += _obfusc50(music[:50])
        music = music[50:]
    out += music
    return out.replace("Kcl", "| x").replace("LZ", " |").replace("XyQ", "   ")


@dataclass
class Song:
    title: str
    composer: str = ""
    style: str = ""
    key: str = ""
    music: str = ""  # unscrambled
    raw: str = ""  # the song's part of the link, to keep with a track
    bars: list = field(default_factory=list)  # as written: [{"chords": [...], "start": bool, "end": bool, "ending": n}]

    def chorus(self):
        """One time through the form, repeats and first/second endings played out: [[chord symbol, ...], ...]; an
        empty bar holds the chord before."""
        bars = self.bars or parse_bars(self.music)
        out, passes, done, i, start = [], {}, set(), 0, 0
        while i < len(bars):
            bar = bars[i]
            if bar["start"]:
                start = i
            if bar["ending"] and bar["ending"] != passes.get(start, 1):
                i += 1
                continue
            out.append(list(bar["chords"]))
            if bar["end"] and i not in done:
                done.add(i)
                passes[start] = passes.get(start, 1) + 1
                i = start
                continue
            i += 1
        held = None
        for chords in out:  # empty bars and "p" hold the chord before
            filled = []
            for chord in chords or [None]:
                held = chord if chord and chord != "p" else held
                filled.append(held)
            chords[:] = [c for c in filled if c]
        return out


def key_signature(key, semitones=0):
    """The key signature (sharps positive) of a chart key such as "Bb" or "C-" (minor), moved by ``semitones``;
    None if the chart names no key."""
    m = re.fullmatch(r"([A-G])([b#]?)(-?)", key or "")
    if not m:
        return None
    tonic = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[m.group(1)] + {"b": -1, "#": 1, "": 0}[m.group(2)]
    major = (tonic + semitones + (3 if m.group(3) else 0)) % 12  # a minor key: its relative major's signature
    return (7 * major + 5) % 12 - 5  # -5 (D♭) to 6 (F♯): as lead sheets name them


MAJOR_NAMES = ["C", "D♭", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"]
MINOR_NAMES = ["C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "G♯", "A", "B♭", "B"]


def key_tonic(key):
    """(tonic 0-11, minor) of a chart key such as "Bb" or "D-"; (None, False) if the chart names no key."""
    m = re.fullmatch(r"([A-G])([b#]?)(-?)", key or "")
    if not m:
        return None, False
    tonic = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[m.group(1)] + {"b": -1, "#": 1, "": 0}[m.group(2)]
    return tonic % 12, bool(m.group(3))


def songs_in(text):
    """Every iReal Pro song in a page, a link or plain text."""
    songs = []
    # A title may begin with an apostrophe ('S Wonderful), so only a double quote, < > or a space ends a link (an
    # iReal Pro backup page lost whole playlists to this, owner's 25 Nov library).
    for link in re.findall(r"irealb(?:ook)?://[^\"<>\s]+", text):
        body = urllib.parse.unquote(link.split("://", 1)[1])
        for part in body.split("==="):
            fields = part.split("=")
            if len(fields) < 3 or not fields[0].strip():
                continue
            music = next((f for f in fields if f.startswith("1r34LbKcu7")), None)
            if music is None:
                continue
            # Kept encoded as in a link (titles have spaces), so "irealb://" + raw reads back as this song.
            song = Song(title=fields[0].strip(), composer=fields[1].strip() if len(fields) > 1 else "",
                        raw=urllib.parse.quote(part, safe=""))
            known = [f for f in fields[2:] if f and f is not music]
            song.style = next((f for f in known if re.search(r"[a-z]", f) and not CHORD.fullmatch(f)), "")
            song.key = next((f for f in fields[2:] if re.fullmatch(r"[A-G][b#]?-?", f or "")), "")
            song.music = unscramble(music)
            song.bars = parse_bars(song.music)
            songs.append(song)
    return songs


def parse_bars(music):
    """The music as bars: each {"chords": [...], "start": repeat starts here, "end": repeat ends here, "ending": n}."""
    music = re.sub(r"<[^>]*>", " ", music)  # comments
    music = re.sub(r"\([^)]*\)", " ", music)  # alternate chords
    bars, current, ending = [], {"chords": [], "start": False, "end": False, "ending": 0}, 0
    i = 0

    def close(end=False):
        nonlocal current
        current["end"] = current["end"] or end
        if current["chords"] or current["end"] or current["start"]:
            current["ending"] = ending
            bars.append(current)
        current = {"chords": [], "start": False, "end": False, "ending": 0}

    while i < len(music):
        c = music[i]
        if c in "|]Z":
            close()
            i += 1
            if c in "]Z":
                pass
        elif c in "[":
            close()
            i += 1
        elif c == "{":
            close()
            current["start"] = True
            i += 1
        elif c == "}":
            close(end=True)
            ending = 0
            i += 1
        elif c == "N" and i + 1 < len(music) and music[i + 1].isdigit():
            ending = int(music[i + 1])
            i += 2
        elif c == "T" and music[i + 1:i + 3].isdigit():
            i += 3
        elif c == "*" and i + 1 < len(music):
            i += 2  # a section mark: *A
        elif c == "x":
            current["chords"] = list(bars[-1]["chords"]) if bars else []
            i += 1
        elif c == "r":
            if len(bars) >= 2:
                for prev in (bars[-2], bars[-1]):
                    bars.append({"chords": list(prev["chords"]), "start": False, "end": False, "ending": ending})
            i += 1
        elif c == "n":
            current["chords"].append("N.C.")
            i += 1
        elif c == "p":
            current["chords"].append("p")
            i += 1
        else:
            m = CHORD.match(music, i)
            if m and m.group(0):
                if not m.group(1).startswith("W"):
                    current["chords"].append(m.group(0).split("*")[0])
                i = m.end()
            else:
                i += 1  # spaces, commas, S Q U f Y l s and other marks
    close()
    return [b for b in bars if b["chords"] or b["end"]]


# ----- chords: names, notes, likeness ----------------------------------------------------------------------------------
def _root(text):
    pc = NATURAL[text[0]]
    for sign in text[1:]:
        pc += {"b": -1, "#": 1, "♭": -1, "♯": 1}.get(sign, 0)
    return pc % 12


import functools


@functools.lru_cache(maxsize=4096)
def chord_notes(symbol):
    """(root, pitch classes) of an iReal or app chord symbol; None for no chord."""
    symbol = symbol.replace("♭", "b").replace("♯", "#").replace("maj", "^").replace("ø", "h")
    m = re.match(r"([A-G][b#]?)(.*?)(?:/([A-G][b#]?))?$", symbol)
    if not m:
        return None
    root, quality = _root(m.group(1)), m.group(2)
    if quality.startswith("m") and not quality.startswith("m7b5"):
        quality = "-" + quality[1:]
    if "h" in quality or "m7b5" in symbol.replace("m7b5", "m7b5"):
        steps = (0, 3, 6, 10)
    elif "o" in quality or "dim" in quality:
        steps = (0, 3, 6, 9)
    elif quality.startswith("-"):
        steps = (0, 3, 7, 11) if "^" in quality else (0, 3, 7, 10) if re.search(r"7|9|11|13", quality) else (0, 3, 7, 9) if "6" in quality else (0, 3, 7)
    elif "sus" in quality:
        steps = (0, 5, 7, 10) if re.search(r"7|9|13", quality) else (0, 5, 7)
    elif "+" in quality:
        steps = (0, 4, 8, 10) if "7" in quality else (0, 4, 8)
    elif "^" in quality:
        steps = (0, 4, 7, 11)
    elif re.search(r"7|9|11|13|alt", quality):
        steps = (0, 4, 7, 10)
    elif "6" in quality:
        steps = (0, 4, 7, 9)
    else:
        steps = (0, 4, 7)
    return root, {(root + s) % 12 for s in steps}


@functools.lru_cache(maxsize=65536)
def likeness(a, b):
    """0 to 1.5: the notes two chords share, and more when their roots agree."""
    if not a or not b:
        return 0.0
    na, nb = chord_notes(a), chord_notes(b)
    if not na or not nb:
        return 0.0
    shared = len(na[1] & nb[1]) / len(na[1] | nb[1])
    return shared + (0.5 if na[0] == nb[0] else 0.0)


@functools.lru_cache(maxsize=16384)
def transpose(symbol, semitones, flats=True):
    """An iReal chord moved by some semitones and written as the score writes chords (B♭m7, F♯7, Ebmaj7, Bm7♭5)."""
    m = re.match(r"([A-G][b#]?)(.*?)(?:/([A-G][b#]?))?$", symbol)
    if not m or symbol == "N.C.":
        return symbol
    names = NAMES_FLAT if flats else NAMES_SHARP
    root = names[(_root(m.group(1)) + semitones) % 12]
    quality = m.group(2)
    quality = (quality.replace("-", "m").replace("^", "maj").replace("h7", "m7b5").replace("h", "m7b5")
               .replace("o", "dim").replace("b", "♭").replace("#", "♯"))
    if quality == "maj":
        quality = "maj7"
    bass = "/" + names[(_root(m.group(3)) + semitones) % 12] if m.group(3) else ""
    return root + quality + bass


# ----- lining a chart up with a recording ----------------------------------------------------------------------------
def found_per_bar(found, bar_times):
    """The chord found at the start of each bar (the latest one at or before it)."""
    out, k = [], -1
    for t in bar_times:
        while k + 1 < len(found) and found[k + 1][0] <= t + 0.05:
            k += 1
        out.append(found[k][1] if k >= 0 else None)
    return out


def match(chart, found, bar_times, latest_start=None, steady_from=None):
    """Where one time through the chart (``chart``: bars of chords, repeated chorus after chorus) best lines up with
    the chords found: (index of the bar where the chart starts, semitones to move it, how well it fits 0-1, clear).

    Bars before the start are an intro (not on the chart). The chords found and the chart's may agree only 60% or less,
    so each pair is scored by the notes they share, not all or nothing, and a place's score adds up how much better than
    chance each bar from the start on fits: the earliest start that fits wins, and an intro that doesn't fit stays out.
    The chart is tried in all 12 keys (the recording may be in another); its own key wins unless another fits clearly
    better. ``clear``: the best place stands out from the chart laid anywhere at random and agrees at least 45%; when it
    doesn't, there is no real match (another tune, or too few chords found yet).

    The intro may be as long as a whole time through the tune or longer (owner, 20 Nov), so starts are tried up to two
    choruses in (at least 96 bars); a chorus at the start that fits much worse than the rest is taken as intro too.
    An intro is often out of time, and the tune starts where the beat steps in, or close to it (owner, 20 Nov):
    ``steady_from`` is that bar, and a start within two bars of it wins when it fits nearly as well (80%)."""
    if not chart or not bar_times:
        return 0, 0, 0.0, False
    heard = found_per_bar(found, bar_times)
    form, n = len(chart), len(bar_times)
    known = [j for j in range(n) if heard[j]]
    if not known:
        return 0, 0, 0.0, False
    # How like each chart bar (in each key) each bar heard is.
    table = {}
    for t in range(12):
        firsts = [transpose(bar[0], t) if bar else None for bar in chart]
        table[t] = [[likeness(firsts[p], heard[j]) if heard[j] and firsts[p] else 0.0 for j in range(n)] for p in range(form)]
    chance = sum(table[t][p][j] for t in range(12) for p in range(form) for j in known) / (12 * form * len(known))
    if latest_start is None:
        latest_start = max(96, 2 * form)
    best, all_scores, gains = (-1e9, 0, 0, 0.0), [], {}
    for t in range(12):
        for first in range(0, min(latest_start, max(1, n - form // 2))):
            gain = sum(table[t][(j - first) % form][j] - chance for j in known if j >= first)
            if t:
                gain -= 0.03 * abs(gain)  # keep the chart's own key unless another fits clearly better
            all_scores.append(gain)
            gains[t, first] = gain
            if gain > best[0]:
                matched = [table[t][(j - first) % form][j] for j in known if j >= first]
                best = (gain, first, t, sum(matched) / max(1, len(matched)) / 1.5)
    # A chart lined up from bar 0 and one chorus later sit the same way, and an unrelated intro adds about nothing,
    # so the earlier can win by luck: while the first chorus fits less than half as well as what follows, skip it.
    gain, first, t, _fit = best
    if steady_from is not None and best[0] > 0:
        near = [(gains[t, f], f) for f in range(steady_from - 2, steady_from + 3) if (t, f) in gains]
        if near and max(near)[0] >= 0.8 * best[0]:
            first = max(near)[1]
    while True:
        here = [table[t][(j - first) % form][j] - chance for j in known if first <= j < first + form]
        after = [table[t][(j - first) % form][j] - chance for j in known if j >= first + form]
        if len(after) < min(form, 16) or not here or first + form >= latest_start:
            break
        if sum(here) / len(here) >= 0.5 * sum(after) / len(after):
            break
        first += form
    if first != best[1]:
        matched = [table[t][(j - first) % form][j] for j in known if j >= first]
        best = (sum(m - chance for m in matched), first, t, sum(matched) / max(1, len(matched)) / 1.5)
    import statistics
    spread = statistics.pstdev(all_scores) if len(all_scores) > 1 else 0.0
    standout = (best[0] - statistics.fmean(all_scores)) / spread if spread > 1e-9 else 0.0
    fit = max(0.0, min(1.0, best[3]))
    clear = standout >= 3.0 and fit >= 0.45 and len(known) >= min(form, 16)
    return best[1], best[2], fit, clear


def key_from(chart, found, bar_times, first):
    """The chart started at bar ``first`` (the player's pick, owner 2 Dec 2026): (semitones to move it, fit 0-1).
    Its own key unless another fits clearly better; with no chords found, its own key."""
    if not chart or not bar_times:
        return 0, 0.0
    heard = found_per_bar(found, bar_times)
    form = len(chart)
    known = [j for j in range(len(bar_times)) if heard[j] and j >= first]
    if not known:
        return 0, 0.0
    best = None
    for t in range(12):
        firsts = [transpose(bar[0], t) if bar else None for bar in chart]
        scores = [likeness(firsts[(j - first) % form], heard[j]) if firsts[(j - first) % form] else 0.0 for j in known]
        total = sum(scores) * (0.97 if t else 1.0)
        if best is None or total > best[0]:
            best = (total, t, sum(scores) / len(scores) / 1.5)
    return best[1], max(0.0, min(1.0, best[2]))


def place(chart, bar_times, first, semitones, flats=True, last_bar=None):
    """[(seconds, chord symbol)]: the chart's chords at the recording's bars from ``first`` on, chorus after chorus;
    a bar with two chords gets the second halfway through. A chord the same as the one before isn't repeated."""
    out, previous = [], None
    end = len(bar_times) if last_bar is None else min(last_bar, len(bar_times))
    for j in range(first, end):
        bar = chart[(j - first) % len(chart)]
        start = bar_times[j]
        length = (bar_times[j + 1] - start) if j + 1 < len(bar_times) else (bar_times[j] - bar_times[j - 1] if j else 2.0)
        for k, chord in enumerate(bar):
            label = transpose(chord, semitones, flats)
            if label != previous:
                out.append((round(start + length * k / max(1, len(bar)), 3), label))
                previous = label
    return out
