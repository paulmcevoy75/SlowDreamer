"""The mixer's sound as a stereo WAV for Export (owner, 9 Dec 2026: export the backing track with the leads kept in
chosen stretches). Uses the split parts' own stereo files and the recording itself, with the same gains and
crossfades as playback. No Qt."""
import subprocess
import sys

import numpy as np
import soundfile as sf

from src.core.audio_engine import AudioEngine
from src.features import kept as kept_stretches

RATE = 44100
SCORE = AudioEngine.SCORE
BLOCK = RATE * 30  # thirty seconds at a time, so long tracks don't need all of it in memory


def _original(ffmpeg, media, start, seconds):
    """The recording from ``start`` for ``seconds``, as a running FFmpeg giving stereo float32 at RATE: read a block at
    a time, as a whole long track (owner, 30 Dec 2026) is too much to hold at once."""
    flags = 0x08000000 if sys.platform == "win32" else 0  # no console window
    return subprocess.Popen([ffmpeg, "-v", "error", "-ss", f"{start:.6f}", "-t", f"{seconds:.6f}", "-i", media, "-vn",
                             "-ac", "2", "-ar", str(RATE), "-f", "f32le", "-"], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=flags)


def _stereo(block):
    block = np.asarray(block, dtype=np.float32)
    if block.ndim == 1:
        block = np.stack([block, block], 1)
    return block[:, :2] if block.shape[1] >= 2 else np.repeat(block, 2, 1)


def add_clicks(wav, out_wav, times, downbeat, start, speed, high, low):
    """``wav`` (the stretch from ``start``, already at ``speed``) with a click on each beat, written to ``out_wav``.
    Added after the speed change, so the clicks stay crisp. ``times``: seconds in the recording; ``high`` and ``low``:
    functions giving the click sounds at a sample rate."""
    with sf.SoundFile(wav) as music, sf.SoundFile(out_wav, "w", music.samplerate, music.channels, subtype="PCM_16") as out:
        rate = music.samplerate
        sounds = {True: high(rate), False: low(rate)}
        longest = max(len(sound) for sound in sounds.values())
        places = np.round((np.asarray(times) - start) / speed * rate).astype(np.int64)
        at = 0
        while True:
            block = music.read(rate * 30, dtype="float32", always_2d=True)
            if not len(block):
                break
            # Clicks starting in this block, and those still sounding from the one before.
            for i in np.flatnonzero((places >= 0) & (places > at - longest) & (places < at + len(block))):
                sound = sounds[bool(downbeat[i])]
                first = max(0, at - places[i])
                to = max(0, places[i] - at)
                piece = sound[first:first + len(block) - to]
                block[to:to + len(piece)] += piece[:, None]
            out.write(np.clip(block, -1.0, 1.0))
            at += len(block)


def render(out_wav, parts, media, start, end, gains, original_key, kept, ffmpeg, score=None):
    """Write ``start``..``end`` of the mix to ``out_wav``.

    ``parts``: [(name in ``gains``, stereo file)] (folded parts carry the name of the part they play in);
    ``gains``: the mixer's (``original_key`` the untouched recording, ``kept.KEPT`` the recording in kept stretches);
    ``kept``: [[start, end]] seconds where the recording plays instead of the parts;
    ``score``: the synth's sound (mono, from the start of the track), over all of it at its own gain."""
    first, last = int(round(start * RATE)), int(round(end * RATE))
    spans = kept_stretches.to_samples(kept, RATE)
    fade = kept_stretches.FADE_SECONDS * RATE
    score_gain = gains.get(SCORE, 0.0) if score is not None else 0.0
    # The recording is only read when it's heard: on its own, or in the kept stretches.
    reader = _original(ffmpeg, media, start, end - start) if gains.get(original_key, 0.0) > 0.0 or spans is not None else None
    files = [(name, sf.SoundFile(path)) for name, path in parts if gains.get(name, 0.0) > 0.0]
    try:
        with sf.SoundFile(out_wav, "w", RATE, 2, subtype="PCM_16") as out:
            for at in range(first, last, BLOCK):
                count = min(BLOCK, last - at)
                mix = np.zeros((count, 2), dtype=np.float32)
                for name, f in files:
                    f.seek(min(at, f.frames))
                    block = _stereo(f.read(count, dtype="float32", always_2d=True))
                    mix[:len(block)] += block * gains[name]
                raw = reader.stdout.read(count * 8) if reader else b""
                here = np.frombuffer(raw[:len(raw) // 8 * 8], dtype=np.float32).reshape(-1, 2)
                if reader and at == first and not len(here):
                    raise RuntimeError("The recording could not be read.")
                if len(here) < count:
                    here = np.concatenate([here, np.zeros((count - len(here), 2), np.float32)])
                mix += here * gains.get(original_key, 0.0)
                w = kept_stretches.weight(at, count, spans, fade)
                if w is not None:
                    w = w[:, None]
                    mix = mix + w * (here * gains.get(kept_stretches.KEPT, 1.0) - mix)
                if score_gain > 0.0:
                    notes = np.asarray(score[at:at + count], dtype=np.float32)
                    mix[:len(notes)] += notes[:, None] * score_gain
                out.write(np.clip(mix, -1.0, 1.0))
    finally:
        for _name, f in files:
            f.close()
        if reader:
            reader.stdout.close()
            reader.kill()
            reader.wait()
