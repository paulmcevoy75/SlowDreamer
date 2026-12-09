"""Stretches where the untouched recording plays instead of the split parts (owner, 9 Dec 2026: keep the head with
the lead instruments, then the solos as a backing track). Shared by playback (audio_engine.StemMix) and export
(mix_render), so both crossfade the same way. No Qt."""
import numpy as np

KEPT = "kept stretches"  # the gain key for the original inside kept stretches (the mixer's Original level)
FADE_SECONDS = 0.05  # crossfade at each edge, centred on it


def merged(spans, add=None):
    """The stretches sorted and joined where they touch or overlap, with ``add`` (start, end) included."""
    items = [(float(a), float(b)) for a, b in (spans or []) if b > a]
    if add is not None and add[1] > add[0]:
        items.append((float(add[0]), float(add[1])))
    items.sort()
    out = []
    for a, b in items:
        if out and a <= out[-1][1] + 1e-6:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return [list(span) for span in out]


def removed(spans, start, end):
    """The stretches with ``start``..``end`` taken out (cutting a stretch in two when it lies inside)."""
    out = []
    for a, b in spans or []:
        if b <= start or a >= end:
            out.append([a, b])
            continue
        if a < start:
            out.append([a, start])
        if b > end:
            out.append([end, b])
    return [span for span in out if span[1] - span[0] > 1e-3]


def at(spans, seconds):
    """The stretch holding ``seconds``, or None."""
    for a, b in spans or []:
        if a <= seconds <= b:
            return [a, b]
    return None


def to_samples(spans, sample_rate):
    """An (n, 2) float array of sample positions, or None when there are none."""
    if not spans:
        return None
    return np.asarray(spans, dtype=np.float64).reshape(-1, 2) * sample_rate


def weight(first, count, spans, fade):
    """How much of the original to hear at samples ``first`` .. ``first + count`` (float32 0-1), or None when no
    stretch comes near. ``spans`` from ``to_samples``; ``fade`` in samples."""
    if spans is None or count <= 0:
        return None
    last = first + count
    near = spans[(spans[:, 1] + fade > first) & (spans[:, 0] - fade < last)]
    if not len(near):
        return None
    t = np.arange(first, last, dtype=np.float64)
    w = np.zeros(count, dtype=np.float64)
    for a, b in near:
        w = np.maximum(w, np.clip(np.minimum(t - a, b - t) / fade + 0.5, 0.0, 1.0))
    return w.astype(np.float32)
