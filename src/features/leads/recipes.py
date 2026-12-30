"""Take the lead instruments out of a split, for a backing track (owner, 9 Dec 2026: "build a version now into the app",
"and one for the miles davis/tenor madness kind of stuff").

Two recipes from the timbre study (SDBuild/sepstudy, hand-over note hotclub-recipe-handover.md), run with the same
scripts and settings the owner listened to:

- Hot Club (guitar and violin band): the Demucs "Other" part is shared between the lead guitar, the violin and the rest
  (rhythm guitars); the lead guitar comes out cleanly ("W is the best, there's no guitar"), the violin less so.
- Horns (trumpet and/or sax with piano, bass, drums): the melody part (Other + Vocals) is shared between the piano and
  the horns. The horn tracks and the backing are usable; the piano alone is not ("a lot of horn artifact"), so it is
  only offered as part of the backing.

The player says where each lead solos; the learning spots come from those (one long spot of 60-70 s works best).
Every step runs in a fresh low-priority process (`step.py`); this module only plans and runs them, so it never imports
Qt and can run on any thread. Cancel by setting the ``stop`` event: the step running is killed.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE_RATE = 44100
SPOT_LONGEST = 70.0          # first pass learning spot (study: 60-70 s much better than short spots)
SECOND_SPOT = 60.0           # violin second pass spots
PICKUP = 2.0                 # the lead guitar's section starts this much before its solo (pickup notes)
DJANGO_CLEAN = (60.0, 110.0)  # Django's solo clean-up (owner, 23 Dec 2026, Dinette: "D is best"): backing weight, high-pass Hz
LOW_KEEP = 250.0             # below this, the pickup stretch keeps the untreated backing (else "makes a mess")
STEP_TIMEOUT = 2 * 3600      # one step on a long tune on a slow computer; the study's limits were 20-90 min

# Horn kinds: name shown -> (refine's pitch range in Hz). Trumpet and sax are the study's; the others are untested
# and use the nearer of the two.
HORNS = {
    "Trumpet": (160, 1200), "Cornet": (160, 1200), "Flugelhorn": (160, 1200),
    "Alto sax": (100, 900), "Tenor sax": (100, 900), "Soprano sax": (100, 900), "Baritone sax": (100, 900),
    "Clarinet": (100, 900), "Trombone": (100, 900),
}


class Stopped(Exception):
    """The player stopped it."""


class StepFailed(Exception):
    pass


def parse_sections(text):
    """'0:18-1:40, 2:55-3:16' (or seconds, '18-100') -> [(18.0, 100.0), (175.0, 196.0)]. Raises ValueError."""
    sections = []
    for part in filter(None, (p.strip() for p in re.split(r"[,;\n]+", text or ""))):
        ends = [e.strip() for e in re.split(r"\s*(?:-|–|to)\s*", part) if e.strip()]
        if len(ends) != 2:
            raise ValueError(f"'{part}' needs a start and an end, like 0:18-1:40")
        a, b = (_seconds(e) for e in ends)
        if b <= a:
            raise ValueError(f"'{part}' ends before it starts")
        sections.append((a, b))
    return sorted(sections)


def _seconds(text):
    pieces = text.split(":")
    if len(pieces) > 3 or not all(re.fullmatch(r"\d+(\.\d+)?", p) for p in pieces):
        raise ValueError(f"'{text}' isn't a time (use 1:40 or 100)")
    value = 0.0
    for p in pieces:
        value = value * 60 + float(p)
    return value


def show_sections(sections):
    return ", ".join(f"{_clock(a)}-{_clock(b)}" for a, b in sections)


def _clock(t):
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:04.1f}".replace(".0", "") if s != int(s) else f"{int(m)}:{int(s):02d}"


def spots(sections, longest=SPOT_LONGEST, inset=2.0):
    """Learning spots inside the sections: the middle of the longest, up to ``longest`` seconds; when it is short,
    shorter pieces of the next longest are added (the study used 78:34,135:20 for a trumpet)."""
    out, total = [], 0.0
    for a, b in sorted(sections, key=lambda s: s[0] - s[1]):
        room = b - a - 2 * inset if b - a > 4 * inset else b - a
        if room <= 3:
            continue
        take = min(room, longest - total)
        start = a + (b - a - take) / 2
        out.append((round(start, 1), round(take, 1)))
        total += take
        if total >= min(longest, 40):
            break
    return sorted(out)


def spot_arg(name, spot_list):
    return f"{name}=" + ",".join(f"{t:g}:{ln:g}" for t, ln in spot_list)


def gate_spec(sections, earlier=0.0):
    return ",".join(f"{max(0.0, a - earlier):g}-{b:g}" for a, b in sections)


class Runner:
    """Runs the steps one after another in their own processes, at low priority, with a log."""

    def __init__(self, work_dir, ffmpeg, stop=None, report=None, threads=None):
        self.work = Path(work_dir).resolve()
        self.work.mkdir(parents=True, exist_ok=True)
        self.stop = stop or threading.Event()
        self.report = report or (lambda fraction, text: None)
        self.log_path = self.work / "log.txt"
        self.threads = str(threads or max(1, (os.cpu_count() or 4) // 2))
        self.env = dict(os.environ, SD_FFMPEG=ffmpeg or "ffmpeg", PYTHONIOENCODING="utf-8", CUDA_VISIBLE_DEVICES="",
                        OMP_NUM_THREADS=self.threads, OPENBLAS_NUM_THREADS=self.threads, MKL_NUM_THREADS=self.threads)
        for key in ("SD_SELFTEST", "SD_LEADS_STEP", "SD_LEADS_ARGS"):
            self.env.pop(key, None)
        self.process = None
        self.done_weight, self.total_weight = 0.0, 1.0

    def command(self):
        if getattr(sys, "frozen", False):
            return [sys.executable]
        return [sys.executable, str(Path(HERE).parents[2] / "run.py")]

    def run(self, label, script, args, weight, settings=None, chunks_of=None):
        """One step. ``chunks_of``: the track length, to follow ts_spots' "chunk N s" lines as progress."""
        if self.stop.is_set():
            raise Stopped()
        env = dict(self.env, SD_LEADS_STEP=script, SD_LEADS_ARGS=json.dumps([str(a) for a in args]),
                   SD_LEADS_PARENT=str(os.getpid()),
                   **{k: str(v) for k, v in (settings or {}).items()})
        flags = 0
        if sys.platform == "win32":
            flags = 0x00004000 | 0x08000000  # BELOW_NORMAL_PRIORITY_CLASS | CREATE_NO_WINDOW
        began = time.monotonic()
        with open(self.log_path, "a", encoding="utf-8") as log:
            log.write(f"== {label}: {script} {' '.join(str(a) for a in args)} {settings or ''}\n")
            log.flush()
            self.process = subprocess.Popen(self.command(), cwd=str(self.work), env=env, stdout=subprocess.PIPE,
                                            stderr=subprocess.STDOUT, creationflags=flags, text=True,
                                            encoding="utf-8", errors="replace")
            self._report(0.0, label)
            watcher = threading.Thread(target=self._watch, args=(self.process, began), daemon=True)
            watcher.start()
            for line in self.process.stdout:
                log.write(line)
                match = chunks_of and re.match(r"chunk (\d+) s", line)
                if match:
                    self._report(min(0.95, float(match.group(1)) / max(1.0, chunks_of)), label)
            code = self.process.wait()
            log.write(f"== exit {code} after {time.monotonic() - began:.0f} s\n")
        self.process = None
        if self.stop.is_set():
            raise Stopped()
        if code != 0:
            raise StepFailed(f"{label} failed (exit {code}). The details are in {self.log_path}")
        self.done_weight += weight
        self._report(0.0, label)

    def _watch(self, process, began):
        while process.poll() is None:
            if self.stop.is_set() or time.monotonic() - began > STEP_TIMEOUT:
                try:
                    process.kill()
                except OSError:
                    pass
                return
            time.sleep(0.25)

    def _report(self, within, label):
        current = getattr(self, "_weight_now", 0.0)
        self.report(min(0.99, (self.done_weight + within * current) / self.total_weight), label)

    def plan(self, weights):
        self.total_weight = float(sum(weights))

    def step(self, label, script, args, weight, settings=None, chunks_of=None):
        self._weight_now = weight
        self.run(label, script, args, weight, settings, chunks_of)


def _finish(runner, parts, length, out_dir):
    """[(key, mp3)] -> [(key, flac, mono, level)] in out_dir."""
    result = []
    out_dir = os.path.abspath(out_dir)
    for key, source in parts:
        flac, mono = Path(out_dir) / f"{key}.flac", Path(out_dir) / f"{key}.f32"
        runner.step(f"Saving {key.replace('lead_', '')}", "lead_mix.py", ["finish", source, flac, mono, length], 0.3)
        level = 0.0
        try:
            text = runner.log_path.read_text(encoding="utf-8", errors="replace")
            level = float(re.findall(r"level ([0-9.]+)", text)[-1])
        except (OSError, IndexError, ValueError):
            pass
        result.append((key, str(flac), str(mono), level))
    return result


def hot_club(out_dir, other_parts, guitar_sections, violin_sections, length, ffmpeg, stop=None, report=None, clean=False):
    """Lead guitar and violin out of a guitar-and-violin band's Other part (``other_parts``: its file, or several
    files added together, as a six-part split's Other + Guitar + Piano). Returns [(key, flac, mono, level)] for
    lead_rhythm (the backing: rhythm guitars), lead_guitar, lead_violin. ``clean`` (the Django menu): Django's solos
    are cleaned further (``DJANGO_CLEAN``), for hearing his solo alone; never for other guitarists (owner)."""
    if not guitar_sections or not violin_sections:
        raise ValueError("Say where the lead guitar solos and where the violin solos.")
    seconds = length / SAMPLE_RATE
    r = Runner(Path(out_dir) / "work", ffmpeg, stop, report)
    r.plan([0.5, 10, 2, 2, 2, 3, 1, 1, 1, 4, 1, 1.2] + ([1] if clean else []))
    other_parts = [other_parts] if isinstance(other_parts, (str, Path)) else list(other_parts)
    r.step("Getting the guitars and violin", "lead_mix.py", ["add", "other.wav", *[os.path.abspath(p) for p in other_parts]], 0.5)
    other = "other.wav"
    g, v = spots(guitar_sections), spots(violin_sections)
    F = "pass1"
    # 1. The frozen recipe (_run_fn.sh run): first pass, refinement R3, repeat-similarity, violin TAKE.
    r.step("Learning the instruments", "ts_spots.py", [F, other, spot_arg("guitar", g), spot_arg("violin", v)], 10,
           dict(COMMON="rest", BOOST=30, ROUNDS=3, FLOOR=45, POW=2, TEMPL=60, HOLDOUT=0, PAN=0, CTHR=0.6, SEMILAM=0),
           chunks_of=seconds)
    r.step("Following each note", "refine.py", [F, F + "_r3", "rest", "guitar:80:1300", "violin:190:2600"], 2,
           dict(NF=4096, ONS=2, TAKE=0, KEEP=0.8))
    S = F + "_r3_rep"
    r.step("Finding what repeats", "repsim.py", [F + "_r3", S, "rest", "guitar", "violin"], 2,
           dict(K=30, PCT=75, WIEN=2, BACK=75, BGATE=0.25, BACKHI=25, BXF=800))
    T = S + "_t"
    r.step("Taking out the violin", "refine.py", [S, T, "rest", "violin:190:2600"], 2,
           dict(NF=4096, ONS=0, CHLOUD=0, TAKE=1, KEEP=0, SIG=1.6))
    # 2. Guitar step R (dj_gen4.sh) on the backing + the guitar track.
    gin = r.work / (T + "_gin")
    gin.mkdir(exist_ok=True)
    _copy(r.work / T / "rest.mp3", gin / "rest.mp3")
    _copy(r.work / S / "guitar.mp3", gin / "guitar.mp3")
    Q = T + "_q3"
    r.step("Taking out the lead guitar", "refine2.py", [gin.name, Q, "rest", "guitar:80:1300"], 3,
           dict(TAKE=1, KEEP=0, ONS=0, CHLOUD=0, SIG=1.6, NF=4096, REP=35, REPCOMB=0, ONSB=3, FILL=0))
    # 3. Section gate W: step R only in the guitar's solos; a 2 s earlier start (pickups) keeps the lows from W.
    vs = gate_spec(violin_sections)
    r.step("Keeping the rhythm guitar outside the solos", "lead_mix.py",
           ["gate", gin.name, Q, f"{T}/violin.mp3", "W", gate_spec(guitar_sections), vs], 1)
    r.step("Catching the pickup notes", "lead_mix.py",
           ["gate", gin.name, Q, f"{T}/violin.mp3", "W2", gate_spec(guitar_sections, PICKUP), vs], 1)
    r.step("Keeping the low end whole", "lead_mix.py", ["xmix", "W/rest.mp3", "W2/rest.mp3", "W2b.mp3", LOW_KEEP], 1)
    # 4. Violin second pass (dj_vp4.sh, FLOOR 18), used only inside the violin's solos.
    rhythm_spot = spots(guitar_sections, SECOND_SPOT)
    violin_spot = spots(violin_sections, SECOND_SPOT, inset=0.0)
    r.step("Taking out more violin", "ts_spots.py", ["VP", "W2/rest.mp3", spot_arg("rhythm", rhythm_spot), spot_arg("violin", violin_spot)], 4,
           dict(SEMILAM=2, UNDER="rhythm", BOOST=30, ROUNDS=2, FLOOR=18, POW=2, TEMPL=80, HOLDOUT=0), chunks_of=seconds)
    r.step("Putting the backing together", "lead_mix.py", ["vgate", "W2b.mp3", "VP/rhythm.mp3", "backing.mp3", vs], 1)
    guitar = r.work / "W2" / "guitar.mp3"
    if clean:
        r.step("Cleaning up Django's solos", "lead_mix.py",
               ["djclean", "W2/guitar.mp3", "backing.mp3", "django.mp3", gate_spec(guitar_sections, PICKUP),
                str(DJANGO_CLEAN[0]), str(DJANGO_CLEAN[1])], 1)
        guitar = r.work / "django.mp3"
    parts = [("lead_rhythm", r.work / "backing.mp3"), ("lead_guitar", guitar),
             ("lead_violin", r.work / "W2" / "violin.mp3")]
    result = _finish(r, parts, length, out_dir)
    r.report(1.0, "done")
    return result


def horns(out_dir, melody_parts, piano_sections, horn_list, length, ffmpeg, stop=None, report=None):
    """Horns out of a horns + piano + bass + drums band. ``melody_parts``: the split's Other and Vocals files.
    ``horn_list``: [(kind from HORNS, sections)], one or two. Returns [(key, flac, mono, level)] for lead_piano
    (the backing's piano) and each horn (``horn_key``: lead_trumpet, lead_tenor_sax...)."""
    horn_list = [(kind, secs) for kind, secs in horn_list if secs]
    if not piano_sections or not horn_list:
        raise ValueError("Say where the piano solos and where each horn solos.")
    seconds = length / SAMPLE_RATE
    r = Runner(Path(out_dir) / "work", ffmpeg, stop, report)
    r.plan([0.5, 10, 3, 3, 2, 0.3 * (1 + len(horn_list))])
    names = [f"horn{i + 1}" for i in range(len(horn_list))]
    r.step("Joining the melody parts", "lead_mix.py", ["add", "melody.wav", *[os.path.abspath(p) for p in melody_parts]], 0.5)
    args = ["SP", "melody.wav", spot_arg("piano", spots(piano_sections))]
    args += [spot_arg(n, spots(secs)) for n, (_kind, secs) in zip(names, horn_list)]
    lean = ",".join(f"{n}=6" for n in names)
    r.step("Learning the instruments", "ts_spots.py", args, 10,
           dict(SEMILAM=2, UNDER="piano", BOOST=30, ROUNDS=2, FLOOR=60, POW=2, TEMPL=80, HOLDOUT=0, LEAN=lean),
           chunks_of=seconds)
    ranges = [f"{n}:{HORNS.get(kind, (100, 900))[0]}:{HORNS.get(kind, (100, 900))[1]}" for n, (kind, _s) in zip(names, horn_list)]
    r.step("Following each note", "refine.py", ["SP", "SP_r3", "piano", *ranges], 3, dict(NF=4096, ONS=2, TAKE=0, KEEP=0.8))
    r.step("Taking out the horns", "refine.py", ["SP_r3", "SP_r3_t", "piano", *ranges], 3,
           dict(NF=4096, ONS=0, CHLOUD=0, TAKE=1, KEEP=0, SIG=1.6))
    r.step("Cleaning up", "wien.py", ["SP_r3_t", "SP_w4", 4, "piano", *names], 2)
    parts = [("lead_piano", r.work / "SP_w4" / "piano.mp3")] + [(horn_key(horn_list, i), r.work / "SP_w4" / f"{n}.mp3") for i, n in enumerate(names)]
    result = _finish(r, parts, length, out_dir)
    r.report(1.0, "done")
    return result


def horn_key(horn_list, i):
    """A horn's part name: its kind (lead_trumpet), numbered when two are the same kind (lead_tenor_sax_2)."""
    kind = horn_list[i][0]
    base = "lead_" + re.sub(r"[^a-z0-9]+", "_", kind.lower()).strip("_")
    same = [k for k, _s in horn_list[:i + 1] if k == kind]
    return base if len(same) == 1 and [k for k, _s in horn_list].count(kind) == 1 else f"{base}_{len(same)}"


BACKING_PARTS = {"lead_rhythm", "lead_piano", "lead_bass", "lead_drums"}  # the rest are the leads, muted at first


def part_label(key):
    """What the mixer calls a part made here."""
    fixed = {"lead_rhythm": "Rhythm guitars", "lead_guitar": "Lead guitar", "lead_violin": "Violin",
             "lead_piano": "Piano (backing)", "lead_bass": "Bass", "lead_drums": "Drums"}
    if key in fixed:
        return fixed[key]
    words = key[len("lead_"):].split("_")
    return " ".join(words).capitalize() if not words[-1].isdigit() else " ".join(words[:-1]).capitalize() + " " + words[-1]


def _copy(a, b):
    import shutil
    shutil.copyfile(a, b)
