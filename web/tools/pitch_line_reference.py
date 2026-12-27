"""The desktop's Microtonal mode (src/features/pitch_line.py and the arithmetic of src/ui/pitch_view.py) on test sounds,
for web/tools/test_pitch_line.mjs to compare with web/js/pitch-line.js.

    python web/tools/pitch_line_reference.py <out folder> [clip.wav]   (default web/_test/clip22.wav)

Run it with SDBuild's Python (%LOCALAPPDATA%/SDBuild/env/Scripts/python.exe). Writes into <out folder> (keep it
outside the repository):
  <case>.f32        the exact 44100 Hz mono samples used (the clip resampled by librosa, as the desktop's decoding
                    does; a made-up voice; made-up bird song; web/_test/tone.wav's first 10 s if there)
  pitch_ref.json    per case: track_pitch unrounded, pitch_file's result (the worker job, run on the .f32 itself),
                    the view's notes (every Write as, Speech on and off), Hip hop's syllables, written_shift, the clef
                    range, the note-high band, pitch_xml in every style; plus spelling, cents and staff tables
"""

import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.features import pitch_line as pl  # noqa: E402
from src.ui.pitch_view import (BAND_RACING, BAND_STEADY, BAND_THINNEST, HIGHEST, LOWEST, WRITE_AS,  # noqa: E402
                               PitchCanvas, staff_position)

RATE = 44100


def clean(value):
    """JSON without NaN: None in its place."""
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, np.ndarray):
        return clean(value.tolist())
    if isinstance(value, (np.floating, float)):
        return None if math.isnan(value) else float(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.bool_):
        return bool(value)
    return value


def voice(seconds=8.0, seed=3):
    """Made-up speech-like singing: syllables with glides and vibrato, a few harmonics, consonant noise, breaths."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * RATE)) / RATE
    out = np.zeros_like(t)
    at = 0.3
    while at < seconds - 0.5:
        length = rng.uniform(0.12, 0.45)
        start_midi, end_midi = rng.uniform(50, 64), rng.uniform(50, 64)
        n = int(length * RATE)
        i0 = int(at * RATE)
        local = np.arange(n) / RATE
        midi = start_midi + (end_midi - start_midi) * (local / length) + 0.3 * np.sin(2 * np.pi * 5.5 * local)
        phase = 2 * np.pi * np.cumsum(440 * 2 ** ((midi - 69) / 12)) / RATE
        tone = sum(np.sin(k * phase) / k for k in range(1, 6))
        envelope = np.sin(np.pi * local / length) ** 0.6
        noise = rng.normal(0, 0.3, min(n, 1500)) * np.linspace(1, 0, min(n, 1500))
        piece = 0.3 * tone * envelope
        piece[:len(noise)] += noise
        out[i0:i0 + n] += piece
        at += length + rng.choice([0.0, 0.02, 0.15, 0.4])
    out += rng.normal(0, 0.002, len(out))
    return out.astype(np.float32)


def birds(seconds=4.0, seed=5):
    """Made-up bird song: quick high sweeps and trills (MIDI 92-104), so the line is written two octaves down."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * RATE)) / RATE
    out = np.zeros_like(t)
    at = 0.2
    while at < seconds - 0.4:
        length = rng.uniform(0.05, 0.25)
        n = int(length * RATE)
        i0 = int(at * RATE)
        local = np.arange(n) / RATE
        midi = rng.uniform(92, 104) + rng.uniform(-4, 4) * local / length + 1.0 * np.sin(2 * np.pi * 25 * local)
        phase = 2 * np.pi * np.cumsum(440 * 2 ** ((midi - 69) / 12)) / RATE
        out[i0:i0 + n] += 0.4 * np.sin(phase) * np.sin(np.pi * local / length)
        at += length + rng.uniform(0.03, 0.3)
    out += rng.normal(0, 0.001, len(out))
    return out.astype(np.float32)


def band_runs(line, hop, low, high):
    """PitchCanvas._draw_band's arithmetic, copied without the painting."""
    from scipy.ndimage import uniform_filter1d
    breaks = np.isnan(line) | (line < low - 6) | (line > high + 6)
    jumps = np.zeros(len(line), bool)
    jumps[1:] = np.abs(np.diff(np.nan_to_num(line))) > 3
    out = []
    index = 0
    while index < len(line):
        if breaks[index]:
            index += 1
            continue
        end = index + 1
        while end < len(line) and not breaks[end] and not jumps[end]:
            end += 1
        run = line[index:end].astype(np.float64)
        if len(run) >= 5:
            run = uniform_filter1d(run, 5, mode="nearest")
        if len(run) > 2:
            speed = np.abs(np.gradient(run, hop))
            speed = uniform_filter1d(speed, min(9, len(speed)), mode="nearest")
        else:
            speed = np.zeros(len(run))
        thick = np.clip(1 - (speed - BAND_STEADY) / (BAND_RACING - BAND_STEADY) * (1 - BAND_THINNEST), BAND_THINNEST, 1.0)
        out.append({"start": index, "end": end, "pitch": run, "thick": thick})
        index = end
    return out


def layout(midi, shift, transpose, clef):
    """PitchCanvas._relayout's written range, copied without the widget."""
    line = midi[~np.isnan(midi)] - shift + transpose if len(midi) else np.zeros(0)
    lo, hi = (float(np.percentile(line, 2)), float(np.percentile(line, 98))) if len(line) else (99.0, 0.0)
    treble_only = bool(shift) or clef == "treble"
    bass_only = not shift and clef == "bass"
    bottom = 60 if treble_only else 41
    top = 60 if bass_only else 79
    return {"low": int(max(LOWEST, min(bottom, math.floor(lo) - 2))), "high": int(min(HIGHEST, max(top, math.ceil(hi) + 2))),
            "trebleOnly": treble_only, "bassOnly": bass_only}


def view_notes(result, step, speech):
    """PitchCanvas.set_line then _round."""
    midi = np.array([np.nan if m is None else m for m in result["midi"]], dtype=np.float32)
    level = np.asarray(result["level"], dtype=np.float64)
    times = np.arange(len(midi)) * float(result["hop"])
    if speech:
        found = pl.speech_notes(times, midi, level, list(result["onsets"]))
    else:
        found = pl.quarter_tone_notes(times, midi, hold=0.32 if step == 0.5 else 0.6)
    return pl.round_notes(found, step)


def case(name, samples, out):
    samples = np.ascontiguousarray(samples, dtype=np.float32)
    path = out / f"{name}.f32"
    samples.tofile(path)
    times, midi, clarity, level = pl.track_pitch(samples, RATE)
    result = pl.pitch_file(str(path), RATE)
    midi32 = np.array([np.nan if m is None else m for m in result["midi"]], dtype=np.float32)
    level64 = np.asarray(result["level"], dtype=np.float64)
    view_times = np.arange(len(midi32)) * float(result["hop"])
    shift = pl.written_shift(midi32)
    entry = {"length": int(samples.size), "raw": {"midi": midi, "clarity": clarity, "level": level, "count": len(times)},
             "file": result, "shift": shift, "notes": {}, "xml": {}}
    entry["layout"] = {f"{clef} {transpose}": layout(midi32, shift, transpose, clef)
                       for clef in ("both", "treble", "bass") for transpose in (0, -5, 7)}
    for _label, step, style in WRITE_AS:
        for speech in (False, True):
            entry["notes"][f"{step} {int(speech)}"] = view_notes(result, step, speech)
    entry["quarter"] = {str(hold): pl.quarter_tone_notes(view_times, midi32, hold=hold) for hold in (0.32, 0.6)}
    entry["syllables"] = pl.syllable_notes(view_times, midi32.astype(np.float64), level64, onsets=result["onsets"])
    entry["syllables_plain"] = pl.syllable_notes(view_times, midi32.astype(np.float64), level64)
    entry["speech"] = pl.speech_notes(view_times, midi32, level64, result["onsets"])
    for style in pl.STYLES:
        step = 1.0 if style in ("plain", "cents") else 0.5
        entry["xml"][style] = pl.pitch_xml(entry["notes"][f"{step} 0"], f"{name} & <test>", style=style)
    entry["xml"]["speech 0.4"] = pl.pitch_xml(entry["notes"]["0.5 1"], name, seconds_per_quarter=0.4, style="stein")
    lay = entry["layout"]["both 0"]
    entry["band"] = band_runs(midi32 - shift, float(result["hop"]), lay["low"], lay["high"])
    return entry


def main():
    out = Path(sys.argv[1])
    clip = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "web" / "_test" / "clip22.wav"
    out.mkdir(parents=True, exist_ok=True)
    import librosa
    y, rate = librosa.load(str(clip), sr=None, mono=True)
    if rate != RATE:
        y = librosa.resample(y, orig_sr=rate, target_sr=RATE)
    sounds = {"clip": y, "voice": voice(), "birds": birds()}
    tone = ROOT / "web" / "_test" / "tone.wav"
    if tone.exists():
        t, trate = librosa.load(str(tone), sr=None, mono=True, duration=10.0)
        sounds["tone"] = t if trate == RATE else librosa.resample(t, orig_sr=trate, target_sr=RATE)
    ref = {"cases": {}}
    for name, samples in sounds.items():
        ref["cases"][name] = case(name, samples, out)
        file = ref["cases"][name]["file"]
        print(f"{name}: {sum(m is not None for m in file['midi'])} of {len(file['midi'])} moments with a pitch, "
              f"{len(file['onsets'])} onsets, shift {ref['cases'][name]['shift']}")
    pitches = [p / 2 for p in range(40, 220)]
    ref["spell"] = [[p, style, rising, list(pl.spell_micro(p, style, rising))]
                    for p in pitches for style in pl.STYLES for rising in (True, False)]
    ref["quarter_spell"] = [[p, list(pl.spell_quarter(p))] for p in pitches]
    rng = np.random.default_rng(1)
    pairs = [(float(a), float(round(a * 2) / 2)) for a in rng.uniform(40, 90, 400)] + [(60.05, 60.0), (60.0, 60.05), (60.045, 60.0), (59.955, 60.0)]
    ref["cents"] = [[a, w, pl.cents_label(a, w)] for a, w in pairs]
    ref["staff"] = [[m / 4, staff_position(m / 4)] for m in range(100, 420)]
    ref["ledgers"] = [[p, t, b, PitchCanvas._ledgers(p, treble_only=t, bass_only=b)]
                      for p in range(0, 60) for t, b in ((False, False), (True, False), (False, True))]
    (out / "pitch_ref.json").write_text(json.dumps(clean(ref)), encoding="utf8")
    print(f"Wrote {out / 'pitch_ref.json'}")


if __name__ == "__main__":
    main()
