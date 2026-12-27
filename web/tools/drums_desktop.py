"""The desktop drum finder's answers, for checking web/js/drums.js (web/tools/test_drums.mjs).

Makes a few drum patterns from known sounds at known times (44100 Hz), runs src/features/drums.py on them and
writes drums_desktop.json beside the audio. The audio stays out of the repo:

    python web/tools/drums_desktop.py <folder> [--real song.mp3 --seconds 60]
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.features import drums  # noqa: E402
from src.features.notation import snap_beat  # noqa: E402
from src.features.score_export import DIVISIONS, Grid  # noqa: E402

RATE = 44100
random = np.random.RandomState(7)


def decay(seconds, length):
    t = np.arange(int(length * RATE)) / RATE
    return t, np.exp(-t / seconds)


def highpass(noise, cut):
    spectrum = np.fft.rfft(noise)
    spectrum[np.fft.rfftfreq(len(noise), 1 / RATE) < cut] = 0
    return np.fft.irfft(spectrum, len(noise))


def kick():
    t, env = decay(0.12, 0.4)
    pitch = 50 + 70 * np.exp(-t / 0.03)
    return 0.9 * np.sin(2 * np.pi * np.cumsum(pitch) / RATE) * env


def snare():
    t, env = decay(0.08, 0.3)
    return 0.5 * random.randn(len(t)) * env + 0.3 * np.sin(2 * np.pi * 190 * t) * np.exp(-t / 0.05)


def tom(freq):
    t, env = decay(0.25, 0.6)
    return 0.6 * np.sin(2 * np.pi * freq * t) * env


def hihat():
    t, env = decay(0.02, 0.15)
    return 0.4 * highpass(random.randn(len(t)), 6000) * env


def ride(loud=0.3):
    t, env = decay(0.9, 2.0)
    ping = sum(np.sin(2 * np.pi * f * t) for f in (5400, 6900, 8300, 9700))
    return loud * (highpass(random.randn(len(t)), 5000) * 0.6 + 0.2 * ping) * env


def crash():
    return ride(0.9)


SOUNDS = {"kick": kick, "snare": snare, "hihat": hihat, "ride": ride, "cymbal": crash}


def render(events, length):
    out = np.zeros(int(length * RATE) + RATE)
    for t, sound in events:
        wave = sound() if callable(sound) else sound
        at = int(round(t * RATE))
        out[at:at + len(wave)] += wave[:len(out) - at]
    return (out[:int(length * RATE)] * 0.6).astype(np.float32)


def rock():
    beat, bars = 0.5, 4  # 120 BPM
    events = []
    for b in range(bars * 4):
        t = 0.3 + b * beat
        events.append((t, kick if b % 2 == 0 else snare))
        events += [(t, hihat), (t + beat / 2, hihat)]
    return events, [0.3 + b * beat for b in range(bars * 4 + 1)], 120, 0.3 + bars * 4 * beat + 0.5


def jazz():
    beat, bars = 60 / 160, 4
    events = []
    for b in range(bars * 4):
        t = 0.25 + b * beat
        events.append((t, ride))
        if b % 2 == 1:
            events += [(t, hihat), (t + beat * 2 / 3, ride)]
        if b % 4 == 0:
            events.append((t, lambda: 0.5 * kick()))
        if b % 8 == 7:
            events.append((t + beat * 2 / 3, snare))
    return events, [0.25 + b * beat for b in range(bars * 4 + 1)], 160, 0.25 + bars * 4 * beat + 1.0


def fill():
    beat, bars = 60 / 200, 4  # fast: eighths
    events = []
    for b in range(bars * 4):
        t = 0.2 + b * beat
        if b % 4 == 0:
            events += [(t, kick), (t, crash if b == 0 else hihat)]
        elif b % 4 == 3 and b // 4 % 2 == 1:
            events += [(t, lambda: tom(260)), (t + beat / 2, lambda: tom(200))]
        else:
            events += [(t, snare if b % 2 else kick), (t, hihat)]
    return events, [0.2 + b * beat for b in range(bars * 4 + 1)], 200, 0.2 + bars * 4 * beat + 1.0


def placed(hits, beats, bpm, per_bar=4, start=0.0, end=None, first_bar=0, subdivision=None, swing=True, compound=False):
    """The first half of drums.to_music_xml: which drums sound at which tick, in which voice."""
    grid = Grid(beats, bpm, origin=start)
    if subdivision is None:
        subdivision = 2 if (bpm or 120) > 180 else 4
    origin = first_bar - per_bar * max(0, -(-first_bar // per_bar))
    chosen = [(t, name) for t, name, _strength in hits if t >= start and (end is None or t < end)]
    near_triplet = near_straight = 0
    for t, _name in chosen:
        fraction = (grid.beat_of(t) - origin) % 1.0
        triplet = min(abs(fraction - 1 / 3), abs(fraction - 2 / 3))
        straight = min(abs(fraction - k / 4) for k in range(5))
        near_triplet += triplet < straight and triplet < 0.04
        near_straight += straight <= triplet
    triplets = near_triplet > 0.35 * max(1, near_triplet + near_straight)
    last_tick = round((grid.beat_of(end) - origin) * DIVISIONS) if end is not None else None
    chosen = drums.foot_hihat(chosen, lambda t: grid.beat_of(t) - origin, per_bar * 3 if compound else per_bar)
    voices = {1: {}, 2: {}}
    for t, name in chosen:
        tick = round(snap_beat(grid.beat_of(t) - origin, subdivision, True, swing, triplets, compound) * DIVISIONS)
        if last_tick is not None and tick >= last_tick:
            continue
        voices[1 if name in drums.HANDS else 2].setdefault(tick, set()).add(name)
    ticks = [{"tick": tick, "voice": voice, "drums": sorted(names, key=drums.LANE_ORDER.index)}
             for voice in (1, 2) for tick, names in voices[voice].items()]
    return {"triplets": bool(triplets), "ticks": sorted(ticks, key=lambda x: (x["tick"], x["voice"]))}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("folder")
    parser.add_argument("--real", help="a split drum part (any audio file)")
    parser.add_argument("--seconds", type=float, default=60)
    args = parser.parse_args()
    folder = Path(args.folder)
    folder.mkdir(parents=True, exist_ok=True)
    cases = []
    for name, make in (("rock", rock), ("jazz", jazz), ("fill", fill)):
        events, beats, bpm, length = make()
        audio = render(events, length)
        audio.tofile(folder / f"{name}.f32")
        cases.append({"name": name, "audio": f"{name}.f32", "beats": beats, "bpm": bpm})
    if args.real:
        import librosa
        audio, _ = librosa.load(args.real, sr=RATE, mono=True, duration=args.seconds)
        audio.astype(np.float32).tofile(folder / "real.f32")
        cases.append({"name": "real", "audio": "real.f32", "beats": [], "bpm": None})
    for case in cases:
        hits = drums.detect_drums(str(folder / case["audio"]))
        case["hits"] = [list(hit) for hit in hits]
        if case["beats"]:
            case["placed"] = placed(hits, case["beats"], case["bpm"])
            case["placed_part"] = placed(hits, case["beats"], case["bpm"], start=1.0, end=4.0, first_bar=1, subdivision=2, swing=False)
            case["grid"] = drums.to_text_grid(hits, case["beats"])
            case["midi"] = drums.to_midi_notes(hits)
        print(case["name"], len(hits), "hits")
    (folder / "drums_desktop.json").write_text(json.dumps({"cases": cases}), encoding="utf-8")


if __name__ == "__main__":
    main()
