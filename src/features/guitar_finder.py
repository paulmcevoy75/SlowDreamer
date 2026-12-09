"""A note finder trained on solo guitar (the GuitarSet recordings), which hears strummed chords far better. No Qt here."""

import sys
from pathlib import Path

import numpy as np

MODEL_RATE = 22050
HOP = 256
FRAMES_PER_SECOND = MODEL_RATE / HOP
LOW_NOTE = 28
FIRST_NOTE, LAST_NOTE = 40, 88
NOTES = LAST_NOTE - FIRST_NOTE + 1
BINS = 268
WIDTH = NOTES * 3
FIRST_BIN = (FIRST_NOTE - LOW_NOTE) * 3 - 1
HARMONICS = (0.5, 1, 2, 3, 4, 5)
ONSET, HELD = 0.3, 0.3  # less strict than suits the studio recordings it trained on: real videos need it
SHORTEST_FRAMES = 4


class _Model:
    session = None

    @classmethod
    def get(cls):
        if cls.session is None:
            import onnxruntime
            root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = 2
            cls.session = onnxruntime.InferenceSession(str(root / "src" / "assets" / "guitar_notes.onnx"), options)
        return cls.session


def _picture(audio):
    """The sound as time x pitch, from quiet (0) to loud (1)."""
    import librosa
    values = np.abs(librosa.cqt(audio.astype(np.float32), sr=MODEL_RATE, hop_length=HOP, fmin=librosa.midi_to_hz(LOW_NOTE),
                                n_bins=BINS, bins_per_octave=36))
    return librosa.amplitude_to_db(values, ref=np.max, top_db=80).astype(np.float32).T / 80.0 + 1.0


def _stacked(picture):
    channels = []
    for harmonic in HARMONICS:
        first = FIRST_BIN + int(round(36 * np.log2(harmonic)))
        channels.append(np.pad(picture[:, max(0, first):first + WIDTH], ((0, 0), (max(0, -first), 0))))
    return np.stack(channels, axis=0).transpose(0, 2, 1).astype(np.float32)[None]


def _decode(held, onset):
    """[(start seconds, end seconds, midi, confidence)]."""
    notes = []
    frames = onset.shape[1]
    for pitch in range(NOTES):
        line = onset[pitch]
        peaks = [t for t in range(1, frames - 1) if line[t] >= ONSET and line[t] >= line[t - 1] and line[t] > line[t + 1]]
        for number, frame in enumerate(peaks):
            # A repeated note ends a little before the next strum, or it would be joined up as one long note.
            limit = peaks[number + 1] - 6 if number + 1 < len(peaks) else frames
            end, quiet = frame + 1, 0
            while end < limit and quiet < 3:
                quiet = quiet + 1 if held[pitch, end] < HELD else 0
                end += 1
            end -= quiet
            if end - frame >= SHORTEST_FRAMES:
                notes.append((frame / FRAMES_PER_SECOND, end / FRAMES_PER_SECOND, pitch + FIRST_NOTE, float(line[frame])))
    return sorted(notes)


def find_notes(audio, sample_rate):
    """Notes in mono audio: [(start seconds, end seconds, midi, confidence)]."""
    import librosa
    sound = librosa.resample(np.asarray(audio, dtype=np.float32), orig_sr=sample_rate, target_sr=MODEL_RATE)
    if sound.size < HOP * 8:
        return []
    held, onset = _Model.get().run(None, {"input": _stacked(_picture(sound))})
    return _decode(held[0], onset[0])
