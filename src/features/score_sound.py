"""Score notes (owner, 17 Nov): the score's notes as they were played (not moved to the grid, owner 22 Nov), played back through a piano
sound, with drum sounds for a drum part. The piano is made here from scratch: a tone of slightly stretched harmonics
that fade faster the higher they are. The drums are recordings (Big Rusty Drums, CC0; owner, 20 Nov), with made-up
ones from noise and swept sines as a fallback. No Qt here; it runs on a helper thread."""

import sys
from pathlib import Path

import numpy as np

SAMPLE_RATE = 44100
# Recorded drums (owner, 20 Nov: the made-up drums sounded poor): Big Rusty Drums by Karoryfer Samples, CC0 (public
# domain), the same recordings as his Songtronome app, mono 32 kHz, in src/assets/drums. Made-up sounds are the fallback.
DRUM_SAMPLES = {"kick": "kit_kick", "snare": "kit_snare", "tom": "tom_h", "hihat": "kit_hat", "hihat_foot": "kit_pedal",
                "open_hat": "kit_openhat", "ride": "kit_ride", "cymbal": "kit_crash"}


def _sample(name, sample_rate):
    """A recorded drum hit at ``sample_rate``, or None if it isn't there."""
    file = DRUM_SAMPLES.get(name)
    if not file:
        return None
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
    path = root / "src" / "assets" / "drums" / f"{file}.wav"
    try:
        import soundfile as sf
        audio, rate = sf.read(str(path), dtype="float32")
    except Exception:
        return None
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if rate != sample_rate:
        length = int(len(audio) * sample_rate / rate)
        audio = np.interp(np.arange(length) * rate / sample_rate, np.arange(len(audio)), audio).astype(np.float32)
    return audio / max(1e-9, float(np.abs(audio).max())) * 0.7
_PIANO = {}
_DRUMS = {}


def _piano_note(midi, sample_rate=SAMPLE_RATE, seconds=4.0):
    """One piano-like note, four seconds long, fading as a struck string does. Kept once made."""
    key = (int(midi), sample_rate)
    if key in _PIANO:
        return _PIANO[key]
    hz = 440.0 * 2 ** ((midi - 69) / 12)
    t = np.arange(int(seconds * sample_rate)) / sample_rate
    tone = np.zeros_like(t)
    stretch = 0.0004 * (1 + max(0, 60 - midi) / 24)  # piano strings: each harmonic a little sharp
    for k in range(1, 13):
        f = hz * k * np.sqrt(1 + stretch * k * k)
        if f > sample_rate / 2.2:
            break
        level = 1.0 / k ** 1.1 * (0.6 if k == 1 and midi > 72 else 1.0)
        decay = 0.6 + 0.35 * k + hz / 600  # higher harmonics and higher notes fade faster
        tone += level * np.exp(-t * decay) * np.sin(2 * np.pi * f * t + 0.3 * k)
    attack = np.minimum(1.0, t / 0.004)
    hammer = np.random.default_rng(int(midi)).normal(0, 1, len(t)) * np.exp(-t * 120) * 0.03
    note = (tone * attack + hammer) / 4.0
    _PIANO[key] = note.astype(np.float32)
    return _PIANO[key]


def _drum(name, sample_rate=SAMPLE_RATE):
    """A drum hit, made from swept sines and noise (kick, snare, toms, hi-hats, ride, crash)."""
    key = (name, sample_rate)
    if key in _DRUMS:
        return _DRUMS[key]
    recorded = _sample(name, sample_rate)
    if recorded is not None:
        _DRUMS[key] = recorded
        return recorded
    rng = np.random.default_rng(abs(hash(name)) % 1000)
    def span(seconds):
        return np.arange(int(seconds * sample_rate)) / sample_rate
    def bright(noise, amount=1):
        for _ in range(amount):
            noise = np.diff(noise, prepend=0.0)
        return noise
    if name == "kick":
        t = span(0.45)
        sweep = 2 * np.pi * np.cumsum(48 + 110 * np.exp(-t * 35)) / sample_rate
        sound = np.sin(sweep) * np.exp(-t * 7) + 0.25 * rng.normal(0, 1, len(t)) * np.exp(-t * 250)
    elif name == "snare":
        t = span(0.3)
        sound = 0.5 * np.sin(2 * np.pi * 190 * t) * np.exp(-t * 25) + 0.7 * bright(rng.normal(0, 1, len(t))) * np.exp(-t * 18)
    elif name == "tom":
        t = span(0.4)
        sound = np.sin(2 * np.pi * np.cumsum(110 + 40 * np.exp(-t * 20)) / sample_rate) * np.exp(-t * 9)
    elif name in ("hihat", "hihat_foot"):
        t = span(0.08 if name == "hihat" else 0.05)
        sound = 0.5 * bright(rng.normal(0, 1, len(t)), 3) * np.exp(-t * 60)
    elif name == "open_hat":
        t = span(0.35)
        sound = 0.45 * bright(rng.normal(0, 1, len(t)), 3) * np.exp(-t * 9)
    elif name == "ride":
        t = span(0.9)
        ring = sum(np.sin(2 * np.pi * f * t) for f in (3150, 4290, 5370)) / 3
        sound = (0.3 * bright(rng.normal(0, 1, len(t)), 2) * np.exp(-t * 30) + 0.25 * ring * np.exp(-t * 4))
    else:  # cymbal: a crash
        t = span(1.6)
        sound = 0.5 * bright(rng.normal(0, 1, len(t)), 2) * np.exp(-t * 2.5)
    sound = sound / max(1e-9, np.abs(sound).max()) * 0.7
    _DRUMS[key] = sound.astype(np.float32)
    return _DRUMS[key]


# A drum kit's own balance (owner, 22 Nov: the synth drums didn't sound like the track): every sample is stored at the
# same peak, so without this the hi-hat was as loud as the bass drum.
DRUM_BALANCE = {"kick": 1.0, "snare": 0.9, "tom": 0.85, "hihat": 0.42, "hihat_foot": 0.35, "open_hat": 0.5, "ride": 0.5,
                "cymbal": 0.6}


def drum_levels(drums):
    """Each hit's loudness 0-1 from how strongly it was heard, judged against the other hits of the same drum (so a
    soft ghost note is soft and an accent loud). ``drums`` [(start, name, strength or None)]."""
    by_name = {}
    for _start, name, strength in drums:
        if strength is not None:
            by_name.setdefault(name, []).append(strength)
    loud = {name: float(np.percentile(values, 90)) for name, values in by_name.items() if values}
    out = []
    for start, name, strength in drums:
        if strength is None or not loud.get(name):
            out.append(0.8)
        else:
            out.append(min(1.0, max(0.12, (strength / loud[name]) ** 0.8)))
    return out


def render(notes, drums, length_seconds, sample_rate=SAMPLE_RATE):
    """The score as sound: ``notes`` [(start s, length s, midi, loudness 0-1)] on piano, ``drums`` [(start s, name)
    or (start s, name, strength)]: with a strength, each hit is as loud as it was played (owner, 22 Nov: "are there
    dynamics in the synth drums?"). Each note sounds for its length, then lets go over a short release."""
    out = np.zeros(int(length_seconds * sample_rate) + 1, dtype=np.float32)
    release = int(0.08 * sample_rate)
    fade = np.linspace(1.0, 0.0, release, dtype=np.float32)
    for start, length, midi, loud in notes:
        if not 12 <= midi <= 120 or start < 0 or start >= length_seconds:
            continue
        tone = _piano_note(int(round(midi)), sample_rate)
        held = max(int(0.05 * sample_rate), min(len(tone) - release, int(length * sample_rate)))
        piece = tone[:held + release].copy()
        piece[held:held + release] *= fade[:len(piece) - held]
        a = int(start * sample_rate)
        b = min(len(out), a + len(piece))
        out[a:b] += piece[:b - a] * (0.35 + 0.65 * min(1.0, max(0.0, loud)) ** 0.5)
    drums = [(hit[0], hit[1], hit[2] if len(hit) > 2 else None) for hit in drums]
    for (start, name, _strength), level in zip(drums, drum_levels(drums)):
        if start < 0 or start >= length_seconds:
            continue
        hit = _drum(name, sample_rate)
        a = int(start * sample_rate)
        b = min(len(out), a + len(hit))
        out[a:b] += hit[:b - a] * 0.75 * DRUM_BALANCE.get(name, 0.7) * level
    peak = float(np.abs(out).max()) if len(out) else 0.0
    if peak > 0.95:
        out *= 0.95 / peak  # many notes together: kept below clipping
    return out
