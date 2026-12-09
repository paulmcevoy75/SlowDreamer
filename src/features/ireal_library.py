"""The player's iReal Pro library (owner, 25 Nov 2026: "it should digest an entire irealpro library ... and know what tunes
are in there. If a tune with the same title (or very similar, or many of the same words) comes up and it's in the
library, it should prompt"). A backup or playlist page is read once and kept as a list of charts in the app's folder;
a track's file name is then matched against the titles. No Qt here."""

import difflib
import json
import re
import unicodedata
from pathlib import Path

from src.core.system import app_data_dir
from src.features import ireal

FILE_NAME = "ireal_library.json"
CLOSE_ENOUGH = 0.8  # how alike a title and a track's name must be to offer the chart
LITTLE_WORDS = {"the", "a", "an", "of", "and", "in", "on", "to", "for", "my", "is", "at", "with"}


def library_path():
    return app_data_dir() / FILE_NAME


def index(text):
    """Every chart in a page: [{"title", "composer", "style", "key", "raw"}], in the page's order."""
    return [{"title": s.title, "composer": s.composer, "style": s.style, "key": s.key, "raw": s.raw}
            for s in ireal.songs_in(text)]


def save(charts, path=None):
    path = Path(path or library_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(charts), encoding="utf-8")
    return path


def load(path=None):
    path = Path(path or library_path())
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def merged(old, new):
    """The library with new charts added: a chart already there (same title, composer and music) isn't doubled, and a
    newer version of a tune (same title and composer, other music) replaces the old one."""
    by_name = {(c["title"], c.get("composer", "")): i for i, c in enumerate(old)}
    out = list(old)
    for chart in new:
        key = (chart["title"], chart.get("composer", ""))
        if key in by_name:
            out[by_name[key]] = chart
        else:
            by_name[key] = len(out)
            out.append(chart)
    return out


def tune_count(charts):
    return len({clean_title(c["title"]) for c in charts})


def clean_title(title):
    """A chart's title without its playlist's marks: "DC - Donna Lee - 2" and "ER - Come Rain Or Come Shine (1946)"
    are Donna Lee and Come Rain Or Come Shine."""
    title = re.sub(r"^[A-Z]{1,4} - ", "", title.strip())
    title = re.sub(r"\s*\((?:19|20)\d\d\)", "", title)
    title = re.sub(r"\s+-\s+\d+$|\s+\d$", "", title)
    return _plain(title)


def _plain(text):
    # Accents go, not the letter: "Yaô" is "yao", not "ya" (owner, 25 Nov: Bye-Ya was offered the chart "Yaô").
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = text.lower().replace("&", " and ")
    text = re.sub(r"(?<=\w)[.'’](?=\w)", "", text)  # U.M.M.G. -> ummg, don't -> dont
    text = re.sub(r"(?<=\w)-(?=\w)", "", text)  # Ko-Ko -> koko
    return " ".join(re.sub(r"[^0-9a-z]+", " ", text).split())


SEPARATOR = r"\s+-\s+|\s{3,}|_"  # " - ", a wide gap between two tunes, "_"
SHORTEST_PART = 4  # letters: a piece of a name shorter than this ("Ya" of Bye-Ya) is no tune's name on its own
SHORTEST_HYPHEN_PART = 6  # letters, or two words: a piece cut at a bare hyphen ("Coleman Hawkins-Body and Soul")


def name_versions(name):
    """The ways a track's file name may say the tune: whole, without its track number and (Album Version)-style notes,
    each part between separators (artist - title, two tunes a wide gap apart), and the pieces of a part cut at a bare
    hyphen when they are long enough to be a title: Bye-Ya stays Bye-Ya ("Ya" matched the chart Yaô, owner, 25 Nov),
    while "Coleman Hawkins-Body and Soul" still finds Body and Soul."""
    stem = re.sub(r"^\s*\d{1,3}(?:[-_. ]+)", "", name)
    bare = re.sub(r"\([^)]*\)|\[[^]]*\]|\([^)]*$", " ", stem)  # (Album Version), even unclosed
    out = []

    def add(text, least):
        text = re.sub(r"^\s*\d{1,3}\s+", "", text or "")  # "38 Bye-Ya": the track number in a part too
        plain = _plain(text)
        if plain and plain not in out and (least == 0 or len(plain.replace(" ", "")) >= least or len(plain.split()) >= 2):
            out.append(plain)

    add(stem, 0)
    add(bare, 0)
    parts = [*re.split(SEPARATOR, bare), *re.split(SEPARATOR, stem)]
    for part in parts:
        add(part, SHORTEST_PART)
    for part in parts:
        if "-" in part:
            for piece in part.split("-"):
                add(piece, SHORTEST_HYPHEN_PART)
    return out


def _words(text):
    return [w for w in text.split() if w not in LITTLE_WORDS] or text.split()


def likeness(title, name):
    """0-1: how alike a cleaned title and a cleaned name are, by letters and by shared words."""
    if not title or not name:
        return 0.0
    if title == name:
        return 1.0
    a, b = _words(title), _words(name)
    common = len(set(a) & set(b))
    words = 2 * common / (len(set(a)) + len(set(b)))
    # The name starts with the whole title ("Bye-Ya Bass Line Play Along Backing Track"): nearly as good as the same.
    if len(title.replace(" ", "")) >= 5 and (name + " ").startswith(title + " "):
        words = max(words, 0.9)
    # ...or the title starts with the whole name, a name long enough to be sure ("Rock-a-bye Your Baby" is "Rock-a-bye
    # Your Baby With A Dixie Melody").
    if len(name.split()) >= 3 and len(name.replace(" ", "")) >= 12 and (title + " ").startswith(name + " "):
        words = max(words, 0.9)
    matcher = difflib.SequenceMatcher(None, title.replace(" ", ""), name.replace(" ", ""))
    # Letter by letter only for names long enough: "ya" is 80% like "yao", which says nothing.
    letters = (matcher.ratio() if words < CLOSE_ENOUGH and min(len(title), len(name)) >= SHORTEST_PART
               and matcher.real_quick_ratio() >= CLOSE_ENOUGH else 0.0)
    # Several words that differ but look alike ("West End Blues", "Twisted Blues") are other tunes: letter likeness
    # counts there only when nearly the same ("Every Time…", "Ev'ry Time…").
    if len(a) >= 2 and len(b) >= 2 and letters < 0.9:
        letters = 0.0
    return max(words, letters)


_TITLES = {}


def _titles(charts):
    """Each chart's cleaned title, worked out once per library."""
    key = id(charts)
    if key not in _TITLES or len(_TITLES[key]) != len(charts):
        _TITLES.clear()
        _TITLES[key] = [clean_title(c["title"]) for c in charts]
    return _TITLES[key]


def _where(whole, version):
    """Where a version of the name starts in the whole name (0 when it is the whole, or isn't found as it is)."""
    at = whole.find(version)
    return max(0, at)


def matches(charts, name, limit=3):
    """The charts whose title best fits a track called ``name``: [(likeness, chart)], best first, only those close
    enough; of several charts of one tune the plainest title comes first."""
    versions = name_versions(name)
    whole = _plain(name)
    scored, alike = {}, {}
    for chart, title in zip(charts, _titles(charts)):
        if title not in alike:
            # The best likeness; of two equally good, the one named first in the file name ("Bye-Ya   Epistrophy"),
            # then the one found in more of the name.
            alike[title] = max(((likeness(title, v), -_where(whole, v), len(v)) for v in versions), default=(0.0, 0, 0))
        score, first, matched = alike[title]
        if score < CLOSE_ENOUGH:
            continue
        rank = (score, first, matched, -len(chart["title"]))
        if title not in scored or rank > scored[title][0]:
            scored[title] = (rank, chart)
    best = sorted(scored.values(), key=lambda item: item[0], reverse=True)[:limit]
    return [(rank[0], chart) for rank, chart in best]


def ranked(charts, name):
    """Every chart, those most like ``name`` first (for choosing by hand)."""
    versions = name_versions(name)
    alike = {}
    for title in _titles(charts):
        if title not in alike:
            alike[title] = max((likeness(title, v) for v in versions), default=0.0)
    order = sorted(range(len(charts)), key=lambda i: -alike[_titles(charts)[i]])  # likeness only
    return [charts[i] for i in order]
