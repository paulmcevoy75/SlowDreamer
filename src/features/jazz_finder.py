"""A note finder trained on jazz solos (owner, 23 Nov 2026: "spend a lot of time making the note finding better").

Trained on the graphics card from the Weimar Jazz Database's transcriptions, lined up with the owner's own copies of
15 solos (Parker, Rollins, Miles, Wayne Shorter, Herbie Hancock, Joe Henderson, Branford and Wynton Marsalis). It
hears the solo line in the full band. On four solos it never learned from (Coltrane's Countdown and So What, Miles'
and Cannonball's So What) it found 88-92% of the notes, against 79-85% for the usual finder, with a third to a
quarter of the false notes. The design is the guitar finder's (guitar_finder.py); the weights are its own
(src/assets/jazz_notes.onnx, made by SDBuild/notestudy/jz_export.py). No Qt here.

The new finder (owner, 27 Nov: "a test version of the app with both versions of the finder"): the same design,
trained on the whole recording and on the app's own split (the recording less drums, bass and piano), with 7 more
solos from the owner's laptop, in NEW_MODEL. In a fair test (trained twice, each time without half the solos,
scored only on those) it found 86.8% of 15 unseen solos' notes against 82.2% for the original, with fewer false
notes (notestudy jz_foldx.py; LOG.txt in the owner's "Away log" folder).
"""

import sys
from pathlib import Path

import numpy as np

MODEL_RATE = 22050
HOP = 256
FRAMES_PER_SECOND = MODEL_RATE / HOP
LOW_CQT = 24  # the picture starts at C1, so the half-harmonic of the lowest note is in view
FIRST_NOTE, LAST_NOTE = 36, 91  # bass clarinet and baritone up to G6
NOTES = LAST_NOTE - FIRST_NOTE + 1
BINS = 288
WIDTH = NOTES * 3
FIRST_BIN = (FIRST_NOTE - LOW_CQT) * 3 - 1
HARMONICS = (0.5, 1, 2, 3, 4, 5)
ONSET, HELD = 0.5, 0.3  # as it was checked on the four solos it never learned from
SHORTEST_FRAMES = 4
OVERTONES = (12, 19, 24)  # an octave, a twelfth and two octaves above: where a clean tone's overtones fool it
GHOST_START = 0.08  # seconds: an overtone starts with its note


MODEL = "jazz_notes.onnx"
NEW_MODEL = "jazz_notes2.onnx"


class _Model:
    sessions = {}

    @classmethod
    def get(cls, name=MODEL):
        if name not in cls.sessions:
            import onnxruntime
            root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = 2
            cls.sessions[name] = onnxruntime.InferenceSession(str(root / "src" / "assets" / name), options)
        return cls.sessions[name]


def _picture(audio):
    """The sound as time x pitch, from quiet (0) to loud (1)."""
    import librosa
    values = np.abs(librosa.cqt(audio.astype(np.float32), sr=MODEL_RATE, hop_length=HOP, fmin=librosa.midi_to_hz(LOW_CQT),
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
            limit = peaks[number + 1] if number + 1 < len(peaks) else frames  # a repeated note ends where the next starts
            end, quiet = frame + 1, 0
            while end < limit and quiet < 3:
                quiet = quiet + 1 if held[pitch, end] < HELD else 0
                end += 1
            end -= quiet
            if end - frame >= SHORTEST_FRAMES:
                notes.append((frame / FRAMES_PER_SECOND, end / FRAMES_PER_SECOND, pitch + FIRST_NOTE, float(line[frame])))
    return sorted(notes)


def drop_overtones(notes):
    """A solo is one line: of two notes an octave, a twelfth or two octaves apart that start together (within
    GHOST_START), the one sounding within the other most of its length is dropped when the finder is less sure of
    it. On a clean tone (a split part) that is the overtone; in a band it is as often a wrong note below."""
    dropped = set()
    for k, note in enumerate(notes):
        for j, other in enumerate(notes):
            gap = note[2] - other[2]
            if j == k or abs(gap) not in OVERTONES or abs(other[0] - note[0]) > GHOST_START:
                continue
            inside = min(note[1], other[1]) - max(note[0], other[0])
            if inside >= 0.6 * (note[1] - note[0]) and (note[3], note[2]) < (other[3], other[2]):
                dropped.add(k)
                break
    return [note for k, note in enumerate(notes) if k not in dropped]


def find_notes(audio, sample_rate, model=MODEL):
    """Notes of the solo in mono audio: [(start seconds, end seconds, midi, confidence)]. ``model``: MODEL or NEW_MODEL."""
    import librosa
    sound = librosa.resample(np.asarray(audio, dtype=np.float32), orig_sr=sample_rate, target_sr=MODEL_RATE)
    if sound.size < HOP * 8:
        return []
    held, onset = _Model.get(model).run(None, {"input": _stacked(_picture(sound))})
    return drop_overtones(_decode(held[0], onset[0]))
