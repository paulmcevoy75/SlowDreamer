"""The desktop's slow-motion listening steps on a test clip, for web/tools/test_slow_listen.mjs to compare with
web/js/slow-listen.js.

    python web/tools/slow_listen_reference.py <out folder> [clip.wav]   (default web/_test/clip22.wav, 22050 Hz mono)

Writes into <out folder> (keep it outside the repository):
  clip.f32                           the clip as float32, as the web test reads it
  harm_2048.f32, harm_1024.f32       librosa.effects.harmonic(y, margin=1.0), n_fft 2048/hop 512 and 1024/256
  stretch_<speed>_<n_fft>.f32        librosa.effects.time_stretch(harm_<n_fft>, rate=speed, n_fft, hop n_fft/4)
  desktop_heard_half.f32             what Basic Pitch hears in detect_chunk at half speed (22050 Hz, from the WAV)
  desktop_notes.json                 worker.detect_chunk itself on the clip resampled to 44100 Hz (chunk 0) at half
                                     speed and at normal speed, first four fields of each note
"""

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
SPEEDS = (0.5, 0.33, 1 / 3, 0.25)


def speed_name(speed):
    return "third" if abs(speed - 1 / 3) < 1e-12 else f"{speed:g}"


def main():
    out = Path(sys.argv[1])
    clip = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "web" / "_test" / "clip22.wav"
    out.mkdir(parents=True, exist_ok=True)
    import librosa
    y, rate = librosa.load(str(clip), sr=None, mono=True)
    y = y.astype(np.float32)
    y.tofile(out / "clip.f32")
    info = {"rate": int(rate), "length": int(y.size), "speeds": [speed_name(s) for s in SPEEDS]}
    for n_fft in (2048, 1024):
        harm = librosa.effects.harmonic(y, margin=1.0, n_fft=n_fft, hop_length=n_fft // 4)
        harm.astype(np.float32).tofile(out / f"harm_{n_fft}.f32")
        for speed in SPEEDS:
            slow = librosa.effects.time_stretch(harm, rate=speed, n_fft=n_fft, hop_length=n_fft // 4)
            slow.astype(np.float32).tofile(out / f"stretch_{speed_name(speed)}_{n_fft}.f32")
        print(f"n_fft {n_fft} done", flush=True)

    # The desktop itself: detect_chunk reads float32 PCM at 44100 Hz.
    sys.path.insert(0, str(ROOT))
    from src.features import worker
    wide = librosa.resample(y, orig_sr=rate, target_sr=worker.SAMPLE_RATE).astype(np.float32)
    pcm = out / "clip44.f32"
    wide.tofile(pcm)
    # What Basic Pitch hears in detect_chunk at half speed: harmonic and stretch at 44100, a 16-bit WAV, loaded at 22050
    import soundfile as sf
    heard = librosa.effects.time_stretch(librosa.effects.harmonic(wide, margin=1.0), rate=worker.SLOW_RATE)
    wav = out / "heard_half.wav"
    sf.write(str(wav), heard, worker.SAMPLE_RATE, subtype="PCM_16")
    again, _ = librosa.load(str(wav), sr=22050, mono=True)
    again.astype(np.float32).tofile(out / "desktop_heard_half.f32")
    notes = {}
    for name, slow in (("half", True), ("normal", False)):
        found = worker.detect_chunk(str(pcm), 0, slow)
        notes[name] = [[float(n[0]), float(n[1]), int(n[2]), float(n[3])] for n in found]
        print(f"desktop {name}: {len(found)} notes", flush=True)
    info["desktop"] = notes
    (out / "desktop_notes.json").write_text(json.dumps(info), encoding="utf-8")


if __name__ == "__main__":
    main()
