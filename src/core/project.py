import bisect
import json
import sqlite3
from pathlib import Path
from dataclasses import dataclass, field, asdict, fields
from typing import List


@dataclass
class Marker:
    time: float
    label: str = ""
    color: str = "#ffcc00"


@dataclass
class Project:
    name: str = "Untitled"
    media_path: str = ""
    media_type: str = "audio"
    speed: float = 1.0
    pitch: float = 0.0
    loop_start: float = None
    loop_end: float = None
    markers: List[Marker] = field(default_factory=list)
    notes: str = ""
    crop_region: list = None
    trim_start: float = 0.0
    trim_end: float = None
    bpm: float = None
    beats: list = None
    per_bar: int = 4
    analysis_mode: str = ""  # "whole" once the player has chosen to analyze the whole piece
    instruments: str = ""  # what the player says is on the recording
    analysis_steps: list = field(default_factory=list)  # what the player chose at opening, done in order: beat, notes, split, drums
    instruments_asked: bool = False  # asked once, before the first split
    upgrades_declined: list = field(default_factory=list)  # better finders the player chose not to use on this track
    part_octaves: dict = field(default_factory=dict)  # 12 for a part written an octave above how it sounds
    part_clefs: dict = field(default_factory=dict)  # treble, bass or both, for each split part
    part_names: dict = field(default_factory=dict)  # what the player has typed for each split part
    beat_source: str = ""  # "backing": the beat was found from the split backing track (Hip hop mode)
    section_span: list = None  # Only a section (analysis_mode "section_only"): [start, end] analyzed
    tempo_scale: float = 1.0  # the Beat window's ½× / 2× (owner, 18 Nov): the found beat halved or doubled, kept on finding it again
    part_keys: dict = field(default_factory=dict)  # split part: [instrument it was asked for, key it's written in or None (concert)]
    compound: bool = False  # 6/8, 9/8, 12/8: per_bar counts dotted quarters, each three eighth notes
    downbeat: int = 0
    beat_locked: bool = True
    tuning_checked: bool = False
    sections: list = None
    tap_marks: list = field(default_factory=list)
    # Stretches quantized their own way: {"start", "end", "mode" (0 = as played, else notes per beat), "part" (None = the main score)}
    quantize_spans: list = field(default_factory=list)
    key_changes: list = field(default_factory=list)
    beat_anchors: list = field(default_factory=list)  # beat times the player tapped: the found beat goes through them, and each run corrects its stretch
    beat_fixed: list = field(default_factory=list)  # single beats the player put somewhere (a dragged beat line, a beat 1)
    beat_replaced: list = field(default_factory=list)  # [(start, end)]: bars the player re-fitted by moving a beat 1; only their beats count there
    downbeat_marks: list = field(default_factory=list)  # times the player set as beat 1: bars count from each to the next
    beat_unsure: list = field(default_factory=list)
    meter_marks: list = field(default_factory=list)  # [time, beats in a bar]: a time signature from that bar on
    bar_restarts: list = field(default_factory=list)  # times where the beat finder heard the bar count start again
    beat_version: int = 0  # 2: found by the trained beat finder (2.10); older beats are found again once  # [(start, end)]: where the beat is only carried through (pink)
    # An iReal Pro chart lined up with this track (owner, 20 Nov): {"title", "raw" (the song's link text), "first" (the
    # bar the chart starts on), "semitones" (moved to the recording's key), "fit" (0-1)}.
    ireal: dict = None
    score_settings: dict = None  # this track's own score settings (quantize, key, clefs, filters, zoom...)
    # Single note (owner, 15 Nov): {"start", "end", "part" (None = the main score), "whole"}: only the likeliest note at a time there
    single_notes: list = field(default_factory=list)
    experimental_beat: bool = False  # Experimental beat finding (Analyze): a test setting, any style of music
    classical: bool = False  # Classical beat finding (Analyze): free time, the notes help find beat 1
    fermatas: list = field(default_factory=list)  # beat times of chords held longer than written (between two set downbeats)
    free_spans: list = field(default_factory=list)  # [(start, end)]: beats with no bar lines, where whole bars don't fit
    tab_strings: list = field(default_factory=list)  # [start, midi, part (None = the main score), string]: tab notes moved to another string
    deleted_notes: list = field(default_factory=list)  # [start, midi, part (None = the main score)]: notes the player deleted
    # [[start, end]] seconds where the untouched recording plays over the split parts (owner, 9 Dec 2026: the head with
    # the lead instruments, the solos as a backing track)
    kept_original: list = field(default_factory=list)
    bar_lines: bool = True  # off: beats only (free-flowing music), notes still grouped in beats  # [{"time", "key"}]: a new key signature from that bar on


def bar_indexes(beats, per_bar, downbeat, sections=None):
    """Which beats start a bar. Each tune in ``sections`` has its own downbeat."""
    if not beats:
        return set()
    if not sections:
        return set(range(downbeat % per_bar, len(beats), per_bar))
    bars = set()
    for section in sections:
        if section.get("free"):
            continue  # beats with no bar lines (owner, 15 Nov): whole bars don't fit between two set downbeats
        first = bisect.bisect_left(beats, section["start"])
        last = bisect.bisect_left(beats, section["end"])
        every = section.get("per_bar") or per_bar  # a stretch can have its own time signature
        bars.update(range(first + section.get("downbeat", 0) % every, last, every))
    return bars


_PROJECT_FIELDS = {f.name for f in fields(Project)} - {"markers"}
_MARKER_FIELDS = {f.name for f in fields(Marker)}


def _track_from_dict(data):
    """Build a Project from saved data, ignoring fields from other app versions."""
    if not isinstance(data, dict):
        return None
    markers = [
        Marker(**{key: value for key, value in marker.items() if key in _MARKER_FIELDS})
        for marker in data.get("markers") or []
        if isinstance(marker, dict) and "time" in marker
    ]
    return Project(markers=markers, **{key: value for key, value in data.items() if key in _PROJECT_FIELDS})


SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    name TEXT PRIMARY KEY,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS media_settings (
    media_key TEXT PRIMARY KEY,
    media_path TEXT NOT NULL,
    data TEXT NOT NULL
);
"""


class ProjectStore:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), timeout=10)
        self.conn.executescript(SCHEMA)

    def close(self):
        self.conn.close()

    def save(self, project: Project):
        data = asdict(project)
        self.conn.execute(
            "INSERT OR REPLACE INTO projects (name, data) VALUES (?, ?)",
            (project.name, json.dumps(data)),
        )
        self.conn.commit()

    def load(self, name: str):
        tracks, active = self.load_set(name)
        return tracks[active] if tracks else None

    def save_set(self, name: str, tracks: List[Project], active: int = 0):
        """Save a project holding several tunes, each with its own settings."""
        data = {"version": 2, "name": name, "active": active, "tracks": [asdict(track) for track in tracks]}
        self.conn.execute(
            "INSERT OR REPLACE INTO projects (name, data) VALUES (?, ?)",
            (name, json.dumps(data)),
        )
        self.conn.commit()

    def load_set(self, name: str):
        """Return (tracks, active index); projects saved by older versions hold one tune."""
        row = self.conn.execute(
            "SELECT data FROM projects WHERE name = ?", (name,)
        ).fetchone()
        if not row:
            return [], 0
        try:
            data = json.loads(row[0])
        except ValueError:
            return [], 0
        if isinstance(data, dict) and "tracks" in data:
            tracks = [track for track in map(_track_from_dict, data["tracks"]) if track]
            active = data.get("active", 0)
        else:
            track = _track_from_dict(data)
            tracks, active = ([track] if track and track.media_path else []), 0
        return tracks, max(0, min(int(active or 0), len(tracks) - 1))

    def exists(self, name: str) -> bool:
        return self.conn.execute("SELECT 1 FROM projects WHERE name = ?", (name,)).fetchone() is not None

    def list_names(self) -> List[str]:
        return [r[0] for r in self.conn.execute(
            "SELECT name FROM projects ORDER BY name"
        )]

    @staticmethod
    def _media_key(media_path: str) -> str:
        path = Path(media_path).expanduser()
        try:
            size = path.stat().st_size
        except OSError:
            size = -1
        # Key settings by filename and byte size, not folder, so settings follow a moved clip.
        return f"{path.name.casefold()}::{size}"

    def save_media_settings(self, project: Project):
        if not project.media_path:
            return
        media_key = self._media_key(project.media_path)
        data = json.dumps(asdict(project))
        self.conn.execute(
            "INSERT OR REPLACE INTO media_settings (media_key, media_path, data) VALUES (?, ?, ?)",
            (media_key, project.media_path, data),
        )
        self.conn.commit()

    def load_media_settings(self, media_path: str):
        row = self.conn.execute(
            "SELECT data FROM media_settings WHERE media_key = ?",
            (self._media_key(media_path),),
        ).fetchone()
        if not row:
            return None
        try:
            return _track_from_dict(json.loads(row[0]))
        except ValueError:
            return None

    def delete(self, name: str):
        self.conn.execute("DELETE FROM projects WHERE name = ?", (name,))
        self.conn.commit()
