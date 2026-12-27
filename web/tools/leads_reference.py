"""Reference outputs for web/js/leads.js (Take Out the Lead Instruments) from the desktop's own recipe.

Runs src/features/leads/recipes.hot_club and recipes.horns unchanged (same steps, same settings, each step in its own
process as the app does) on short MONO clips (the web keeps the split's parts mono: here each clip is the mean of the
stereo stem, fed to the desktop as identical left and right). The one change: every file between steps is kept
lossless (float32 .npy under the step's own .mp3/.wav name) instead of 256k MP3 / 16-bit WAV, so the web port can be
compared sample for sample.

  SDBuild python:  python web/tools/leads_reference.py OUT_DIR [hot|horns|both]
  Inputs (defaults, from the timbre study's Demucs splits in %LOCALAPPDATA%/SDBuild/sepstudy):
    hot:   Minor Swing (mshd) Other, 85-115 s: lead guitar solo 0-15 s, violin 15-30 s
    horns: Four Other + Vocals, three 12 s pieces joined: trumpet (60-72 s), tenor sax (200-212 s), piano (300-312 s)
  Writes OUT_DIR/<recipe>/: in_*.f32 (mono float32 44100), answers.json, lead_*.f32 (results), steps/*.f32 (every
  intermediate track, named <step folder>__<part>.f32), times.json.
Then: node web/tools/test_leads.mjs OUT_DIR
"""
import json
import os
import runpy
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
LEADS = os.path.join(REPO, "src", "features", "leads")
SR = 44100
STUDY = os.path.join(os.environ.get("LOCALAPPDATA", ""), "SDBuild", "sepstudy")


def _load(path):
    return np.load(path, allow_pickle=False).astype(np.float32)


def _save(path, x):
    with open(path, "wb") as f:
        np.save(f, np.ascontiguousarray(np.asarray(x, np.float32)))


def step():
    """One recipe step (what step.py does), with lossless files between steps."""
    sys.path.insert(0, LEADS)
    import soundfile
    import ts_spots as TS
    TS.load_stereo = _load
    TS.save_stereo = _save
    read, write = soundfile.read, soundfile.write

    def sf_read(path, *a, **k):
        if str(path).endswith(".mp3"):
            return _load(path).T.astype(np.float64), SR
        return read(path, *a, **k)

    def sf_write(path, data, rate, *a, **k):
        if str(path).endswith((".wav", ".mp3")):
            return _save(path, np.asarray(data).T)
        return write(path, data, rate, *a, **k)
    soundfile.read, soundfile.write = sf_read, sf_write
    import hq
    hq.save = lambda path, y, sr: _save(path, np.asarray(y).T)
    script = os.environ["SD_LEADS_STEP"]
    args = json.loads(os.environ.get("SD_LEADS_ARGS", "[]"))
    sys.argv = [os.path.join(LEADS, script)] + args
    if script == "ts_spots.py":
        TS.main()
    else:
        runpy.run_path(os.path.join(LEADS, script), run_name="__main__")
    sys.stdout.flush()


def mono_clip(path, pieces):
    import soundfile as sf
    x, rate = sf.read(path, dtype="float32", always_2d=True)
    assert rate == SR
    m = x.mean(axis=1).astype(np.float32)
    return np.concatenate([m[int(a * SR):int(b * SR)] for a, b in pieces])


def run(kind, out_root):
    sys.path.insert(0, REPO)
    from src.features.leads import recipes
    recipes.Runner.command = lambda self: [sys.executable, os.path.abspath(__file__), "--step"]
    out = os.path.join(out_root, kind)
    os.makedirs(os.path.join(out, "steps"), exist_ok=True)
    began = time.time()
    if kind == "hot":
        other = mono_clip(os.path.join(STUDY, "dem_dj", "htdemucs", "mshd", "other.wav"), [(85, 115)])
        other.tofile(os.path.join(out, "in_other.f32"))
        _save(os.path.join(out, "in_other.npy"), np.stack([other, other]))
        answers = {"kind": "hotclub", "guitar": [[0.0, 15.0]], "violin": [[15.0, 30.0]]}
        result = recipes.hot_club(out, [os.path.join(out, "in_other.npy")], [tuple(s) for s in answers["guitar"]],
                                  [tuple(s) for s in answers["violin"]], len(other), "ffmpeg",
                                  report=lambda f, label: print(f"{f * 100:5.1f}% {label} ({time.time() - began:.0f} s)", flush=True))
        length = len(other)
    else:
        pieces = [(60, 72), (200, 212), (300, 312)]
        files = []
        for part in ("other", "vocals"):
            y = mono_clip(os.path.join(STUDY, "dem_nt", "htdemucs", "four", f"{part}.wav"), pieces)
            y.tofile(os.path.join(out, f"in_{part}.f32"))
            _save(os.path.join(out, f"in_{part}.npy"), np.stack([y, y]))
            files.append(os.path.join(out, f"in_{part}.npy"))
            length = len(y)
        answers = {"kind": "horns", "piano": [[24.0, 36.0]], "horns": [["Trumpet", [[0.0, 12.0]]], ["Tenor sax", [[12.0, 24.0]]]]}
        result = recipes.horns(out, files, [tuple(s) for s in answers["piano"]],
                               [(k, [tuple(s) for s in secs]) for k, secs in answers["horns"]], length, "ffmpeg",
                               report=lambda f, label: print(f"{f * 100:5.1f}% {label} ({time.time() - began:.0f} s)", flush=True))
    total = time.time() - began
    for key, _flac, mono, level in result:
        np.fromfile(mono, np.float32).tofile(os.path.join(out, f"{key}.f32"))
        print(f"{key}: level {level:.6f}", flush=True)
    worst = 0.0
    work = os.path.join(out, "work")
    for folder, _dirs, names in os.walk(work):
        for name in names:
            if not name.endswith((".mp3", ".wav")):
                continue
            x = _load(os.path.join(folder, name))
            worst = max(worst, float(np.abs(x[0] - x[1]).max()))
            rel = os.path.relpath(folder, work).replace(os.sep, "__")
            tag = os.path.splitext(name)[0] if rel == "." else f"{rel}__{os.path.splitext(name)[0]}"
            x[0].tofile(os.path.join(out, "steps", f"{tag}.f32"))
    steps = []
    log = open(os.path.join(work, "log.txt"), encoding="utf-8").read().splitlines()
    for line in log:
        if line.startswith("== ") and " after " in line:
            steps[-1]["seconds"] = float(line.split(" after ")[1].split()[0])
        elif line.startswith("== "):
            steps.append({"step": line[3:200]})
    json.dump({"answers": answers, "length": length, "total_seconds": total, "steps": steps,
               "left_right_worst": worst, "results": [r[0] for r in result]}, open(os.path.join(out, "answers.json"), "w"), indent=1)
    print(f"{kind}: {total:.0f} s; left/right worst difference {worst:.2e}", flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--step"]:
        step()
    else:
        which = sys.argv[2] if len(sys.argv) > 2 else "both"
        for kind in (("hot", "horns") if which == "both" else (which,)):
            run(kind, os.path.abspath(sys.argv[1]))
