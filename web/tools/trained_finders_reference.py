"""The desktop's answers for web/tools/test_trained_finders.mjs: the trained note finders (guitar, jazz, horn) on a
sound at 22050 Hz, through the desktop's own worker._guitar_chunk (12 s chunks, 0.5 s either side), with the chunk
rate set to 22050 as the web gets its sound (so there is no resampling step), plus each chunk's CQT picture.

Run: python trained_finders_reference.py <repo root> <sound: .wav or raw mono float32 .f32 at 22050> <out folder>
Writes <out>/<name>.json (notes per finder, picture shapes), <name>.samples.f32 (the sound as read) and
<name>.<guitar|jazz>.<chunk>.f32 (the pictures, frames x bins).
"""

import gc
import json
import math
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

root, source, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
sys.path.insert(0, str(root))
from src.features import guitar_finder, jazz_finder, worker  # noqa: E402

RATE = 22050
out.mkdir(parents=True, exist_ok=True)
name = source.stem
if source.suffix.lower() == ".f32":
    samples = np.fromfile(source, dtype=np.float32)
else:
    import soundfile as sf
    samples, rate = sf.read(str(source), dtype="float32", always_2d=True)
    samples = samples.mean(axis=1).astype(np.float32)
    assert rate == RATE, f"{source} is at {rate} Hz, not {RATE}"
samples.tofile(out / f"{name}.samples.f32")

worker.SAMPLE_RATE = RATE  # the web's sound is already at the finders' rate
handle, pcm = tempfile.mkstemp(suffix=".f32", prefix="trained-ref-")
os.close(handle)
pcm = Path(pcm)
samples.tofile(pcm)
chunks = max(1, math.ceil(samples.size / RATE / worker.NOTE_CHUNK_SECONDS))
result = {"samples": int(samples.size), "chunks": chunks, "notes": {}, "pictures": {"guitar": [], "jazz": []}}
try:
    for finder, desktop in (("guitar", "guitar"), ("jazz", "jazz"), ("horn", "jazz2")):
        notes = []
        for index in range(chunks):
            notes += [list(n) for n in worker._guitar_chunk(str(pcm), index, desktop)]
        result["notes"][finder] = notes
        print(finder, len(notes), "notes")
finally:
    gc.collect()  # the worker reads it through a memory map
    try:
        pcm.unlink()
    except OSError:
        pass

for index in range(chunks):
    start = int(index * worker.NOTE_CHUNK_SECONDS * RATE)
    pad = int(0.5 * RATE)
    end = start + int(worker.NOTE_CHUNK_SECONDS * RATE)
    audio = samples[max(0, start - pad):end + pad]
    for kind, module in (("guitar", guitar_finder), ("jazz", jazz_finder)):
        picture = module._picture(audio)
        picture.astype(np.float32).tofile(out / f"{name}.{kind}.{index}.f32")
        result["pictures"][kind].append(list(picture.shape))

(out / f"{name}.json").write_text(json.dumps(result))
print("wrote", out / f"{name}.json")
