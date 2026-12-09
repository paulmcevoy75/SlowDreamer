"""Sorting one part's notes into two instruments by their sound, from one example note of each. No Qt here.

The owner's idea (14 Nov): when two instruments share a split part (guitar and sax in "other"), point at a
note from each and let the rest be sorted. Each note's sound is described by how its overtones are balanced,
how bright it is, how fast it starts and how it dies away; every note then goes with the example it sounds
more like, and the two groups are refined together (two-means, starting from the examples).
"""

import numpy as np

RATE = 44100
HARMONICS = 8


def describe(audio, start, end, midi, rate=RATE):
    """A few numbers describing one note's sound, or None when it's too short or silent to judge.

    Everything is measured at the note's own pitch and overtones only, so another instrument playing a
    different note at the same time hardly changes it: the overtone balance, how bright it is, how fast it
    reaches full loudness, how much of that it keeps (a plucked note fades, a blown one holds), and how much
    its loudness wavers.
    """
    first = max(0, int((start - 0.02) * rate))
    length = int(min(max(end - start, 0.12), 0.6) * rate) + int(0.02 * rate)
    piece = np.asarray(audio[first:first + length], dtype=np.float64)
    if len(piece) < int(0.1 * rate) or not np.any(piece):
        return None
    f0 = 440.0 * 2 ** ((midi - 69) / 12)
    size, hop = 4096, 512
    if len(piece) < size:
        piece = np.pad(piece, (0, size - len(piece)))
    frames = 1 + (len(piece) - size) // hop
    window = np.hanning(size)
    freqs = np.fft.rfftfreq(size, 1.0 / rate)
    bands = []
    for h in range(1, HARMONICS + 1):
        target = f0 * h
        bands.append((freqs > target * 0.97) & (freqs < target * 1.03) if target < rate / 2 - 200 else None)
    energy = np.zeros((frames, HARMONICS)) + 1e-9
    for k in range(frames):
        spectrum = np.abs(np.fft.rfft(piece[k * hop:k * hop + size] * window))
        for h, band in enumerate(bands):
            if band is not None and band.any():
                energy[k, h] += spectrum[band].max()
    levels = energy.mean(axis=0)
    balance = np.log(levels[1:6] / levels[0])  # each of the first overtones against the fundamental
    weights = levels / levels.sum()
    brightness = float((weights * np.arange(1, HARMONICS + 1)).sum())
    loud = energy[:, :4].sum(axis=1)  # this note's own loudness, frame by frame
    peak = int(np.argmax(loud))
    attack = peak * hop / rate
    after = loud[peak:]
    keep = float(np.log(after[-1] / after[0])) if len(after) > 1 else 0.0  # how much it holds after its peak
    middle = float(np.log(after[len(after) // 2] / after[0])) if len(after) > 2 else 0.0
    waver = float(np.std(np.diff(np.log(after)))) if len(after) > 3 else 0.0
    return np.concatenate([balance, [brightness, attack, keep, middle, waver]])


def sort_notes(audio, notes, first_examples, second_examples, rate=RATE):
    """Which of two sounds each note is: a list of 0 (like the first examples), 1 (the second) or None (can't tell).

    ``notes`` are (start, end, midi); the examples are indexes into it (one or more of each: more is safer).
    The notes are split into the two groups their sound falls into most naturally (two-means, many starts),
    weighting most what tells the examples apart; the examples then say which group is which. If they
    don't (both kinds of example land in one group), the groups are grown from the examples instead.
    """
    first_examples = [first_examples] if isinstance(first_examples, int) else list(first_examples)
    second_examples = [second_examples] if isinstance(second_examples, int) else list(second_examples)
    described = [describe(audio, n[0], n[1], n[2], rate) for n in notes]
    usable = [i for i, d in enumerate(described) if d is not None]
    first_examples = [i for i in first_examples if i in usable]
    second_examples = [i for i in second_examples if i in usable]
    if not first_examples or not second_examples:
        return [None] * len(notes)
    table = np.array([described[i] for i in usable])
    middle, spread = np.median(table, axis=0), np.std(table, axis=0) + 1e-6
    table = (table - middle) / spread
    where = {i: k for k, i in enumerate(usable)}
    one = table[[where[i] for i in first_examples]].mean(axis=0)
    two = table[[where[i] for i in second_examples]].mean(axis=0)
    # What tells the two kinds of example apart counts most (how fast it starts, how it holds...), the rest hardly at all.
    weight = np.abs(one - two) ** 2
    weight = np.sqrt(weight / (weight.sum() or 1.0))
    table, one, two = table * weight, one * weight, two * weight

    def two_means(centres, pinned=False):
        for _ in range(30):
            distance = np.linalg.norm(table[:, None, :] - centres[None, :, :], axis=2)
            labels = np.argmin(distance, axis=1)
            if pinned:
                for i in first_examples:
                    labels[where[i]] = 0
                for i in second_examples:
                    labels[where[i]] = 1
            new = np.array([table[labels == g].mean(axis=0) if np.any(labels == g) else centres[g] for g in (0, 1)])
            if pinned:
                new = 0.5 * new + 0.5 * np.array([one, two])
            if np.allclose(new, centres):
                break
            centres = new
        spread_within = sum(((table[labels == g] - centres[g]) ** 2).sum() for g in (0, 1))
        return labels, spread_within

    rng = np.random.default_rng(0)
    best = None
    for _ in range(20):
        start = table[rng.choice(len(table), 2, replace=False)]
        labels, within = two_means(start.copy())
        if best is None or within < best[1]:
            best = (labels, within)
    labels = best[0]
    votes_one = [labels[where[i]] for i in first_examples]
    votes_two = [labels[where[i]] for i in second_examples]
    first_group = max(set(votes_one), key=votes_one.count)
    second_group = max(set(votes_two), key=votes_two.count)
    if first_group == second_group:
        labels, _ = two_means(np.array([one, two]), pinned=True)  # the natural split isn't theirs: grow from the examples
    elif first_group == 1:
        labels = 1 - labels
    result = [None] * len(notes)
    for k, i in enumerate(usable):
        result[i] = int(labels[k])
    return result


def sort_file(pcm_path, notes, first_example, second_example):
    """The worker's job: the part's sound from its decoded file (mono float32 at 44.1 kHz)."""
    audio = np.memmap(pcm_path, dtype=np.float32, mode="r")
    return sort_notes(audio, notes, first_example, second_example)
