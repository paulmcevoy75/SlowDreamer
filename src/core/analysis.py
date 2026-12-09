"""Runs analysis in background processes, always working on what is needed next.

Note finding has its own process, separate from slower one-off jobs such as
splitting instruments, so neither holds the other up. A process that stops or
hangs is noticed and replaced, so one bad track can't block everything.
"""

import json
import logging
import math
import multiprocessing
import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from src.features import worker

log = logging.getLogger("slowdreamer")
NOTES_MAX_AGE = 31 * 24 * 3600
NOTE_CHUNK_TIMEOUT = 300.0
JOBS_IDLE_SECONDS = 120.0
# Beats and drums take a minute or two even on long tracks; longer means something is wrong.
JOB_TIMEOUT = 15 * 60.0


# Notes saved by an older note finder (owner, 24 Nov 2026: "If a new version ... can analyze a saved track better than
# what is there, offer to do that. But only if it's def better."). The saved notes show as they are, never found again
# behind his back; a finder listed here was measured better than the older one, so SlowDreamer offers to use it.
# {current kind: ((older kind, what is better, measured), ...)}
UPGRADES = {
    "notes5": (("notes4", "It tells a repeated note from a held one: on 16 guitar recordings it shows 65% of the real "
                          "repeated notes, against 40% before."),),
}


def notes_suffix(slow):
    """How a track's saved notes are named for each way of listening: which note finder, and how slowly."""
    if slow == "guitar":
        return "-guitar1"
    if slow == "jazz":
        return "-jazz1"
    if slow == "jazz2":
        return "-jazznew1"  # the new jazz finder (27 Nov)
    if slow is True or slow == 0.5:
        return "-slow"
    return f"-slow{round(float(slow) * 100)}" if slow else ""


class TrackNotes:
    def __init__(self, key, pcm_path, duration, source, chunks, slow=False):
        self.key = key
        self.older = None  # (older kind, what the current finder does better): these notes came from an older finder
        self.slow = slow
        self.pcm_path = pcm_path
        self.source = source
        self.total = max(1, math.ceil(duration / worker.NOTE_CHUNK_SECONDS))
        self.chunks = chunks
        self.last_saved = 0.0
        self.events = sorted(event for chunk in chunks.values() for event in chunk)
        self.only = None  # Only this section (owner, 18 Nov): the chunk indexes to find, None for all

    def chunk_range(self, start, end):
        return set(range(int(start // worker.NOTE_CHUNK_SECONDS), int(end // worker.NOTE_CHUNK_SECONDS) + 1))

    @property
    def progress(self):
        return len(self.chunks) / self.total

    def next_chunk(self, position):
        start = int(position / worker.NOTE_CHUNK_SECONDS)
        for index in list(range(start, self.total)) + list(range(0, start)):
            if index not in self.chunks and (self.only is None or index in self.only):
                return index
        return None


class _Lane:
    """One background process and the task it is working on."""

    def __init__(self, warm_up):
        self.warm_up = warm_up
        self.process = None
        self.tasks = None
        self.results = None
        self.in_flight = None
        self.started = 0.0
        self.idle_since = 0.0

    @property
    def alive(self):
        return self.process is not None and self.process.is_alive()


class AnalysisService(QObject):
    notesUpdated = Signal(str)
    _delivered = Signal(int, object, object)

    def __init__(self, cache):
        super().__init__()
        self.cache = cache
        self.enabled = True
        self.tracks = {}
        self.notes_first = set()  # note keys a split waits for (a different note finder chosen)
        self.focus_key = None
        self.focus_position = 0.0
        self.only_spans = {}  # {media_path: (start, end)}: Only this section, for every part of that track
        self._notes = _Lane(warm_up=True)
        self._jobs = _Lane(warm_up=False)
        # Splitting has its own process, so a long split never holds up beats or drums.
        self._split = _Lane(warm_up=False)
        self._next_id = 1
        self._waiting = []
        # After each piece of a split, one chunk of notes goes first, so notes keep coming during a long split.
        self._notes_turn = False
        self._delivered.connect(self._on_result)
        self._watchdog = QTimer(self)
        self._watchdog.timeout.connect(self._check_lanes)
        self._watchdog.start(2000)

    # ----- processes --------------------------------------------------------
    def start(self):
        self._start_lane(self._notes)

    def _start_lane(self, lane):
        if lane.alive:
            return
        context = multiprocessing.get_context("spawn")
        lane.tasks = context.Queue()
        lane.results = context.Queue()
        lane.process = context.Process(target=worker.worker_loop, args=(lane.tasks, lane.results, lane.warm_up), daemon=True)
        lane.process.start()
        threading.Thread(target=self._read_results, args=(lane.results,), daemon=True).start()

    def _read_results(self, results):
        while True:
            try:
                item = results.get()
            except (EOFError, OSError, ValueError):
                return
            if item is None:
                return
            self._delivered.emit(*item)

    def _stop_lane(self, lane):
        if lane.process is None:
            return
        try:
            lane.results.put(None)
            if lane.process.is_alive():
                lane.process.terminate()
            lane.process.join(1.0)
        except (OSError, ValueError):
            pass
        lane.process = None

    def stop(self):
        self._watchdog.stop()
        for lane in (self._notes, self._jobs, self._split):
            self._stop_lane(lane)

    def _check_lanes(self):
        # Instrument splitting holds a lot of memory: let it go once finished.
        for jobs in (self._jobs, self._split):
            if (jobs.in_flight is None and jobs.alive and not any(self._lane_for(job["kind"]) is jobs for job in self._waiting)
                    and time.monotonic() - jobs.idle_since > JOBS_IDLE_SECONDS):
                self._stop_lane(jobs)
        for lane in (self._notes, self._jobs, self._split):
            if lane.in_flight is None:
                continue
            died = not lane.alive
            limit = NOTE_CHUNK_TIMEOUT if lane is self._notes else JOB_TIMEOUT if lane is self._jobs else None
            stuck = limit is not None and time.monotonic() - lane.started > limit
            if died or stuck:
                log.warning("Analysis process %s; restarting", "stopped" if died else "hung")
                self._stop_lane(lane)
                _id, handler, _progress = lane.in_flight
                lane.in_flight = None
                self._call(handler, False, "The background process stopped.")
        self._pump()

    def _call(self, handler, success, value):
        try:
            handler(success, value)
        except Exception:
            log.exception("Analysis result handler failed")

    def _send(self, lane, kind, args, handler, progress=None):
        self._start_lane(lane)
        task_id = self._next_id
        self._next_id += 1
        lane.in_flight = (task_id, handler, progress)
        lane.started = time.monotonic()
        lane.tasks.put((task_id, kind, args))
        return task_id

    def _lane_for(self, kind):
        return self._split if kind.startswith("stem") else self._jobs

    def _on_result(self, task_id, status, value):
        for lane in (self._notes, self._jobs, self._split):
            if lane.in_flight is None or lane.in_flight[0] != task_id:
                continue
            _id, handler, progress = lane.in_flight
            if status == "progress":
                # Still working: a long job that reports progress (the smart filter on a long track) isn't hung.
                lane.started = time.monotonic()
                if progress:
                    progress(value)
                return
            lane.in_flight = None
            lane.idle_since = time.monotonic()
            if lane is self._split:
                self._notes_turn = True
            if lane is not self._notes:
                log.info("Background job finished in %.0f s (%s)", lane.idle_since - lane.started, "ok" if status else "failed")
            if status is False:
                log.warning("Analysis task failed: %s", value)
            self._call(handler, status, value)
            self._pump()
            return

    def _pump(self):
        # Heavy work goes in order, one thing at a time: splitting (which uses every core and
        # gigabytes of memory) never runs alongside beats or drums, and note finding waits
        # while a split runs. Running everything at once made playback stutter.
        for job in list(self._waiting):
            lane = self._lane_for(job["kind"])
            if lane is self._split and (self._notes.in_flight is not None or self._notes_turn and self._notes_waiting()
                                        or self._first_notes_waiting()):
                break  # a chunk of notes between pieces of a split
            other = self._jobs if lane is self._split else self._split
            if lane.in_flight is None and other.in_flight is None:
                self._waiting.remove(job)
                log.info("Starting background job: %s", job["kind"])
                job["id"] = self._send(lane, job["kind"], job["args"], job["callback"], job["progress"])
            elif lane.in_flight is None or other.in_flight is None:
                break  # keep the order: nothing jumps ahead of a job that is waiting its turn
        if self._notes.in_flight is not None or self._split.in_flight is not None or not self.enabled:
            return
        ordered = [self.tracks[self.focus_key]] if self.focus_key in self.tracks else []
        ordered += [track for key, track in self.tracks.items() if key != self.focus_key]
        for track in ordered:
            position = self.focus_position if track.key == self.focus_key else 0.0
            index = track.next_chunk(position)
            if index is not None:
                self._notes_turn = False
                self._send(self._notes, "notes", (track.pcm_path, index, track.slow),
                           lambda ok, value, t=track, i=index: self._chunk_done(t, i, ok, value))
                return

    def _notes_waiting(self):
        return self.enabled and any(track.next_chunk(0.0) is not None for track in self.tracks.values())

    # ----- one-off jobs -----------------------------------------------------
    def request(self, kind, args, callback, progress=None):
        """Queue a job; callback(success, value). Returns a handle for ``cancel``."""
        job = {"kind": kind, "args": args, "callback": callback, "progress": progress, "id": None}
        self._waiting.append(job)
        self._pump()
        return job

    def overloaded(self):
        """Too much is going on to take on more heavy work: a split is running, or jobs are already queueing."""
        return self._split.in_flight is not None or len(self._waiting) >= 2

    def cancel(self, job):
        """Stop a job, ending its process if it has already started."""
        if job in self._waiting:
            self._waiting.remove(job)
            return
        lane = self._lane_for(job["kind"])
        if lane.in_flight is not None and lane.in_flight[0] == job.get("id"):
            lane.in_flight = None
            self._stop_lane(lane)
            self._pump()

    # ----- notes ------------------------------------------------------------
    @staticmethod
    def _padded(event):
        """A saved note with every field the current finder writes (older finders wrote fewer: an attack of 0)."""
        event = tuple(event)
        return event + (0.0,) * (8 - len(event)) if len(event) < 8 else event

    def register_track(self, media_path, pcm_path, duration, part="whole", slow=False, fresh=False):
        """Start (or resume from the cache) note finding for a track, or one instrument's part of it; returns its key.

        ``slow`` listens in slow motion, which catches more fast notes: True for
        half speed, or the speed itself (a third or a quarter for very fast music).
        """
        kind, suffix = self._kind(part), notes_suffix(slow)
        key = self.cache.key(media_path, kind + suffix)
        if key not in self.tracks:
            chunks, older = {}, None
            cached = self.cache.lookup(key)
            if cached is None and not fresh:
                # Saved by an older finder: shown as they are (the newest older one first).
                for old_kind, better in UPGRADES.get("notes5", ()):
                    for old_suffix in dict.fromkeys((suffix, "")):  # the same way of listening first
                        old = self.cache.lookup(self.cache.key(media_path, kind.replace("notes5", old_kind) + old_suffix))
                        if old is not None:
                            cached, older = old, (old_kind, better)
                            break
                    if cached is not None:
                        break
            if cached is not None:
                try:
                    chunks = {int(k): [self._padded(e) for e in v] for k, v in json.loads(Path(cached).read_text(encoding="utf-8")).items()}
                except (OSError, ValueError):
                    chunks, older = {}, None
            self.tracks[key] = TrackNotes(key, pcm_path, duration, media_path, chunks, slow)
            self.tracks[key].older = older if chunks else None
        span = self.only_spans.get(media_path)
        self.tracks[key].only = self.tracks[key].chunk_range(*span) if span else None
        if self.focus_key is None:
            self.focus_key = key
        self._pump()
        return key

    @staticmethod
    def _kind(part):
        return "notes5" if part == "whole" else f"notes5-{part}"

    def notes_key(self, media_path, part="whole", slow=False):
        """The key a track's notes are kept under for this way of listening (which note finder), without starting."""
        return self.cache.key(media_path, self._kind(part) + notes_suffix(slow))

    def has_notes(self, key):
        """Notes found (some or all) under this key, in memory or saved."""
        track = self.tracks.get(key)
        return bool(track and track.chunks) or self.cache.has(key)

    def is_done(self, key):
        """Every note asked for is found (the whole track, or the section only)."""
        track = self.tracks.get(key)
        return track is not None and track.next_chunk(0.0) is None

    def delete_notes(self, key):
        """One note finder's notes go, from memory and from the cache (owner, 1 Dec 2026: an X on its button)."""
        self.forget(key)
        self.notes_first.discard(key)
        self.cache.delete(key)

    def _first_notes_waiting(self):
        """Notes asked for with a different note finder go before the next piece of a split (owner, 1 Dec 2026: "if a
        different note finder is selected, pause the split until the notes are found")."""
        for key in list(self.notes_first):
            if key not in self.tracks or self.tracks[key].next_chunk(0.0) is None:
                self.notes_first.discard(key)
        return self.enabled and bool(self.notes_first)

    def limit(self, media_path, span):
        """Only this section (owner, 18 Nov): notes are found only in ``span`` (start, end) for this track and its
        parts; None lifts it, and the rest of the track follows."""
        if span:
            self.only_spans[media_path] = tuple(span)
        else:
            self.only_spans.pop(media_path, None)
        for track in self.tracks.values():
            if track.source == media_path:
                track.only = track.chunk_range(*span) if span else None
        self._pump()

    def set_focus(self, key, position):
        self.focus_key = key
        self.focus_position = position
        self._pump()

    def forget(self, key):
        self.tracks.pop(key, None)
        if self.focus_key == key:
            self.focus_key = next(iter(self.tracks), None)

    def forget_all(self):
        self.tracks.clear()
        self.focus_key = None

    def _chunk_done(self, track, index, success, value):
        if not success:
            log.warning("Note finding failed in chunk %d: %s", index, value)
            value = []
        track.chunks[index] = [tuple(event) for event in value]
        track.events = sorted(track.events + track.chunks[index])
        now = time.monotonic()
        if track.progress >= 1.0 or now - track.last_saved > 15.0:
            track.last_saved = now
            threading.Thread(target=self._save_notes, args=(track, dict(track.chunks)), daemon=True).start()
        self.notesUpdated.emit(track.key)

    def add_notes(self, key, events):
        """Add notes from listening deeper, leaving out any already found. Returns how many were new."""
        track = self.tracks.get(key)
        if track is None:
            return 0
        added = 0
        for event in events:
            event = tuple(event)
            if any(other[2] == event[2] and abs(other[0] - event[0]) < 0.1 for other in track.events):
                continue
            track.chunks.setdefault(int(event[0] / worker.NOTE_CHUNK_SECONDS), []).append(event)
            track.events = sorted(track.events + [event])
            added += 1
        if added:
            threading.Thread(target=self._save_notes, args=(track, dict(track.chunks)), daemon=True).start()
            self.notesUpdated.emit(track.key)
        return added

    def _save_notes(self, track, chunks):
        partial = self.cache.reserve(track.key, f".{threading.get_ident()}.notes.json")
        try:
            Path(partial).write_text(json.dumps({str(k): v for k, v in chunks.items()}), encoding="utf-8")
            self.cache.commit(track.key, partial, track.source, max_age=NOTES_MAX_AGE)
        except OSError as error:
            log.warning("Could not save note data: %s", error)
            if os.path.exists(partial):
                os.unlink(partial)
