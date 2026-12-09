"""The mixer's sound as a stereo WAV for Export (owner, 9 Dec 2026: export the backing track with the leads kept in
chosen stretches). Uses the split parts' own stereo files and the recording itself, with the same gains and
crossfades as playback. No Qt."""
import subprocess
import sys

import numpy as np
import soundfile as sf

from src.features import kept as kept_stretches

RATE = 44100
BLOCK = RATE * 30  # thirty seconds at a time, so long tracks don't need all of it in memory


def _original(ffmpeg, media, start, seconds):
    """The recording from ``start`` for ``seconds``, stereo float32 at RATE."""
    flags = 0x08000000 if sys.platform == "win32" else 0  # no console window
    raw = subprocess.run([ffmpeg, "-v", "error", "-ss", f"{start:.6f}", "-t", f"{seconds:.6f}", "-i", media, "-vn",
                          "-ac", "2", "-ar", str(RATE), "-f", "f32le", "-"], capture_output=True, check=True,
                         creationflags=flags).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2)


def _stereo(block):
    block = np.asarray(block, dtype=np.float32)
    if block.ndim == 1:
        block = np.stack([block, block], 1)
    return block[:, :2] if block.shape[1] >= 2 else np.repeat(block, 2, 1)


def render(out_wav, parts, media, start, end, gains, original_key, kept, ffmpeg):
    """Write ``start``..``end`` of the mix to ``out_wav``.

    ``parts``: [(name in ``gains``, stereo file)] (folded parts carry the name of the part they play in);
    ``gains``: the mixer's (``original_key`` the untouched recording, ``kept.KEPT`` the recording in kept stretches);
    ``kept``: [[start, end]] seconds where the recording plays instead of the parts."""
    first, last = int(round(start * RATE)), int(round(end * RATE))
    spans = kept_stretches.to_samples(kept, RATE)
    fade = kept_stretches.FADE_SECONDS * RATE
    original = _original(ffmpeg, media, start, end - start)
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
                here = original[at - first:at - first + count]
                if len(here) < count:
                    here = np.concatenate([here, np.zeros((count - len(here), 2), np.float32)])
                mix += here * gains.get(original_key, 0.0)
                w = kept_stretches.weight(at, count, spans, fade)
                if w is not None:
                    w = w[:, None]
                    mix = mix + w * (here * gains.get(kept_stretches.KEPT, 1.0) - mix)
                out.write(np.clip(mix, -1.0, 1.0))
    finally:
        for _name, f in files:
            f.close()
