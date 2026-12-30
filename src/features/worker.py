"""Heavy analysis in a separate low-priority process, so playback never stutters.

Nothing here may import Qt: this module is loaded by the worker process.
"""

import logging
import os
import sys
import tempfile
from pathlib import Path

SAMPLE_RATE = 44100
# Slow listening drops notes under ``cut`` confidence (false notes from smeared drums and held notes). High notes (from
# C6) are kept down to HIGH_CUT: a piano's top notes are short and faint, and the finder gives them less confidence
# (owner, 20 Nov, Chick Corea's "Matrix" solo: "missing a lot of very high notes"; one minute: 71 kept of 91 heard).
HIGH_FROM = 84
HIGH_CUT = 0.2
NOTE_CHUNK_SECONDS = 12.0


_CRASH_LOG = None


def lower_priority():
    if sys.platform == "win32":
        import ctypes
        BELOW_NORMAL_PRIORITY_CLASS = 0x4000
        kernel = ctypes.windll.kernel32
        kernel.SetPriorityClass(kernel.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS)
    else:
        os.nice(5)


def prepare_process():
    """Leave cores for playback, and give libraries somewhere to print."""
    lower_priority()
    # Windowed apps have no console: libraries that print would crash on None.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    # If this process crashes outright (not a Python error), say where, in worker-crash.log next to the app's log.
    try:
        import faulthandler
        from src.core.system import app_data_dir
        folder = app_data_dir()
        folder.mkdir(parents=True, exist_ok=True)
        global _CRASH_LOG
        _CRASH_LOG = open(folder / "worker-crash.log", "a", encoding="utf-8")
        faulthandler.enable(file=_CRASH_LOG, all_threads=True)
    except Exception:
        pass
    threads = str(max(1, (os.cpu_count() or 2) // 2))
    os.environ.setdefault("OMP_NUM_THREADS", threads)
    os.environ.setdefault("OPENBLAS_NUM_THREADS", threads)
    logging.getLogger().setLevel(logging.ERROR)


def _segment(pcm_path, start_sample, end_sample):
    import numpy as np
    samples = np.memmap(pcm_path, dtype=np.float32, mode="r")
    return np.array(samples[start_sample:end_sample])


class _NoteModel:
    model = None

    @classmethod
    def get(cls):
        if cls.model is None:
            from basic_pitch import ICASSP_2022_MODEL_PATH
            from basic_pitch.inference import Model
            cls.model = Model(ICASSP_2022_MODEL_PATH)
        return cls.model


class _SpeechModel:
    session = None

    @classmethod
    def get(cls):
        if cls.session is None:
            import onnxruntime
            root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = 1
            cls.session = onnxruntime.InferenceSession(str(root / "src" / "assets" / "silero_vad.onnx"), options)
        return cls.session


def speech_probability(audio):
    """How speech-like each 32 ms of the audio is (16 kHz frames of 512 samples)."""
    import librosa
    import numpy as np
    session = _SpeechModel.get()
    voice = librosa.resample(audio, orig_sr=SAMPLE_RATE, target_sr=16000)
    state = np.zeros((2, 1, 128), dtype=np.float32)
    context = np.zeros((1, 64), dtype=np.float32)
    rate = np.array(16000, dtype=np.int64)
    result = []
    for start in range(0, len(voice) - 511, 512):
        frame = np.concatenate((context, voice[start:start + 512][None, :]), axis=1).astype(np.float32)
        output, state = session.run(None, {"input": frame, "state": state, "sr": rate})
        context = frame[:, -64:]
        result.append(float(output[0][0]))
    return np.array(result, dtype=np.float32)


def measure_cents(piece, midi, bends):
    """How far a note is from its nominal pitch, in cents, from A = 440 Hz.

    The note model's pitch bends come in coarse steps, so this reads the
    strongest frequency near the note instead. Very short notes use the bends.
    """
    import numpy as np
    fallback = float(np.median(bends)) * 100.0 / 3.0 if len(bends) else 0.0
    if piece.size < SAMPLE_RATE // 16:
        return fallback
    if piece.size > SAMPLE_RATE:
        middle = piece.size // 2
        piece = piece[middle - SAMPLE_RATE // 2:middle + SAMPLE_RATE // 2]
    size = max(8192, 2 ** int(np.ceil(np.log2(piece.size * 2))))
    spectrum = np.log(np.abs(np.fft.rfft(piece * np.hanning(piece.size), size)) + 1e-9)
    expected = 440.0 * 2.0 ** ((midi - 69) / 12.0)
    low = int(np.floor(expected * 2.0 ** (-60 / 1200) * size / SAMPLE_RATE))
    high = int(np.ceil(expected * 2.0 ** (60 / 1200) * size / SAMPLE_RATE))
    if low < 1 or high >= spectrum.size - 1 or high <= low:
        return fallback
    peak = low + int(np.argmax(spectrum[low:high + 1]))
    if peak in (low, high):
        return fallback  # no clear peak near this note
    left, centre, right = spectrum[peak - 1:peak + 2]
    bend = 0.5 * (left - right) / (left - 2 * centre + right)
    return float(1200.0 * np.log2((peak + bend) * SAMPLE_RATE / size / expected))


SLOW_RATE = 0.5  # usual slow-motion listening speed


def _guitar_chunk(pcm_path, index, finder="guitar"):
    """One chunk through a trained note finder (on guitar, or on jazz solos: "jazz" the original, "jazz2" the new one):
    the same kind of notes as ``detect_chunk``."""
    import numpy as np
    if finder in ("jazz", "jazz2"):
        from functools import partial
        from src.features import jazz_finder
        find_notes = partial(jazz_finder.find_notes, model=jazz_finder.NEW_MODEL if finder == "jazz2" else jazz_finder.MODEL)
    else:
        from src.features.guitar_finder import find_notes
    start = int(index * NOTE_CHUNK_SECONDS * SAMPLE_RATE)
    pad = int(0.5 * SAMPLE_RATE)
    end = start + int(NOTE_CHUNK_SECONDS * SAMPLE_RATE)
    first = max(0, start - pad)
    audio = _segment(pcm_path, first, end + pad)
    if audio.size < SAMPLE_RATE // 10 or float(np.max(np.abs(audio))) < 1e-4:
        return []
    offset = first / SAMPLE_RATE
    notes = []
    for note_start, note_end, midi, confidence in find_notes(audio, SAMPLE_RATE):
        begin = note_start + offset
        if start / SAMPLE_RATE <= begin < end / SAMPLE_RATE:
            piece = audio[int(note_start * SAMPLE_RATE):max(int(note_start * SAMPLE_RATE) + 1, int(note_end * SAMPLE_RATE))]
            notes.append((round(begin, 4), round(note_end + offset, 4), int(midi), round(confidence, 3),
                          round(float(np.sqrt(np.mean(np.square(piece)))), 5), 0.0, 0.0))
    return notes


def detect_chunk(pcm_path, index, slow=False, onset=0.3, frame=0.2, cut=0.3):
    """Note guesses for one chunk: (start, end, midi, confidence, loudness, speech likelihood, cents).

    With ``slow``, the chunk is listened to in slow motion: slowed to half speed
    (pitch kept) so fast runs come further apart, and the timings halved back.
    It finds noticeably more notes in fast passages, and takes about twice as long.
    ``slow`` may also be the speed itself (0.25 = a quarter), for very fast music.
    """
    if slow in ("guitar", "jazz", "jazz2"):
        return _guitar_chunk(pcm_path, index, slow)
    rate = (SLOW_RATE if slow is True else float(slow)) if slow else 1.0
    import numpy as np
    import soundfile as sf
    start = int(index * NOTE_CHUNK_SECONDS * SAMPLE_RATE)
    pad = int(0.5 * SAMPLE_RATE)
    end = start + int(NOTE_CHUNK_SECONDS * SAMPLE_RATE)
    first = max(0, start - pad)
    audio = _segment(pcm_path, first, end + pad)
    if audio.size < SAMPLE_RATE // 10 or start >= first + audio.size:
        return []
    if float(np.max(np.abs(audio))) < 1e-4:
        return []
    import librosa
    try:
        harmonic = librosa.effects.harmonic(audio, margin=1.0)
    except Exception:
        harmonic = audio
    from basic_pitch.inference import predict
    handle, wav = tempfile.mkstemp(suffix=".wav", prefix="slowdreamer-notes-")
    os.close(handle)
    try:
        heard = librosa.effects.time_stretch(harmonic, rate=rate) if rate < 1.0 else harmonic
        sf.write(wav, heard, SAMPLE_RATE, subtype="PCM_16")
        _output, _midi, events = predict(
            wav, _NoteModel.get(), onset_threshold=onset, frame_threshold=frame,
            minimum_note_length=50.0, melodia_trick=True,
        )
    finally:
        os.unlink(wav)
    try:
        speech = speech_probability(audio)
    except Exception:
        speech = np.zeros(1, dtype=np.float32)
    offset = first / SAMPLE_RATE
    window_start, window_end = start / SAMPLE_RATE, end / SAMPLE_RATE
    attack_at = note_attacks(audio)
    notes = []
    scale = rate
    for note_start, note_end, midi, confidence, bends in events:
        note_start, note_end = float(note_start) * scale, float(note_end) * scale
        begin = note_start + offset
        if not window_start <= begin < window_end:
            continue  # a neighbouring chunk owns this note
        if rate < 1.0 and confidence < (min(cut, HIGH_CUT) if int(midi) >= HIGH_FROM else cut):
            continue  # slow listening turns drum hits and held notes into faint false notes (88 down to 24 on 12 s of drums)
        finish = note_end + offset
        i, j = int((begin - offset) * SAMPLE_RATE), int((finish - offset) * SAMPLE_RATE)
        piece = audio[i:max(i + 1, j)]
        loudness = float(np.sqrt(np.mean(np.square(piece)))) if piece.size else 0.0
        a, b = int((begin - offset) / 0.032), int((finish - offset) / 0.032)
        heard = speech[a:max(a + 1, b)]
        speechy = float(heard.mean()) if heard.size else 0.0
        cents = measure_cents(harmonic[i:max(i + 1, j)], int(midi), bends)
        notes.append((round(begin, 4), round(finish, 4), int(midi), round(float(confidence), 3), round(loudness, 5),
                      round(speechy, 3), round(cents, 1), round(attack_at(begin - offset, int(midi)), 2)))
    return notes


ATTACK_HOP = 256
ATTACK_RATE = 22050


def note_attacks(audio):
    """How sharply each pitch gets louder at a moment: a note struck again jumps; one still ringing doesn't.

    Returns a function (seconds into ``audio``, midi) -> how many times louder that pitch (with its
    octave) is just after than just before. Used to tell a real repeated note from one held note
    the finder heard twice (checked on GuitarSet: joining only repeats under 1.5x showed 70% of real
    notes instead of 47%, with about as few false ones).
    """
    import numpy as np
    import librosa
    try:
        low = librosa.resample(np.asarray(audio, np.float32), orig_sr=SAMPLE_RATE, target_sr=ATTACK_RATE)
        spectrum = np.abs(librosa.cqt(low, sr=ATTACK_RATE, hop_length=ATTACK_HOP, fmin=librosa.midi_to_hz(24), n_bins=84))
    except Exception:
        return lambda seconds, midi: 99.0

    def attack(seconds, midi):
        frame, row = int(seconds * ATTACK_RATE / ATTACK_HOP), midi - 24
        if not 0 <= row < 84 or frame < 6 or frame + 4 > spectrum.shape[1]:
            return 99.0
        band = spectrum[row] + 0.5 * (spectrum[row + 12] if row + 12 < 84 else 0)
        return float(band[frame:frame + 4].max() / (band[frame - 6:frame - 1].mean() + 1e-9))
    return attack


def split_percussive(pcm_path, out_dir, report=None):
    """Pull sharp, percussive sounds (dance steps, hand drums) away from everything that holds a pitch."""
    import librosa
    import numpy as np
    import soundfile as sf
    audio = np.asarray(_segment(pcm_path, 0, None), dtype=np.float32)
    if report:
        report(0.1)
    spectrum = librosa.stft(audio, n_fft=2048, hop_length=512)
    _harmonic, percussive = librosa.decompose.hpss(spectrum, kernel_size=(31, 31), margin=(1.0, 2.0))
    if report:
        report(0.7)
    hits = librosa.istft(percussive, hop_length=512, length=len(audio)).astype(np.float32)
    parts = {"percussive": hits, "melody": (audio - hits).astype(np.float32)}
    folder = Path(out_dir)
    folder.mkdir(parents=True, exist_ok=True)
    result = []
    for name, sound in parts.items():
        wav, mono = folder / f"{Path(pcm_path).stem}__{name}.wav", folder / f"{Path(pcm_path).stem}__{name}.f32"
        sf.write(str(wav), sound, SAMPLE_RATE)
        sound.tofile(str(mono))
        result.append((name, str(wav), str(mono), float(np.sqrt(np.mean(np.square(sound))))))
    return result


PIECE_SECONDS = 60  # a split is done in pieces this long, so it can be interrupted, resumed or done out of order
PIECE_OVERLAP = 1.0  # seconds each piece reaches into its neighbours, to fade between them


def piece_count(samples):
    return max(1, -(-samples // int(PIECE_SECONDS * SAMPLE_RATE)))


def make_piece(pcm_path, out_dir, model_name, index, threads=None):
    """Split one piece and keep it on disk. A piece already done is left as it is."""
    import numpy as np
    folder = Path(out_dir) / "pieces"
    folder.mkdir(parents=True, exist_ok=True)
    done = folder / f"{index}.done"
    if done.exists():
        return index
    if threads:
        import torch
        torch.set_num_threads(threads)
    from src.features.stem_separation import separate_piece
    samples = np.memmap(pcm_path, dtype=np.float32, mode="r")
    stats = folder / "stats.npy"
    if stats.exists():
        mean, std = (float(value) for value in np.load(stats))
    else:
        mean, std = float(samples.mean()), float(samples.std())
        np.save(stats, np.array([mean, std]))
    size, overlap = int(PIECE_SECONDS * SAMPLE_RATE), int(PIECE_OVERLAP * SAMPLE_RATE)
    first, last = max(0, index * size - overlap), min(len(samples), (index + 1) * size + overlap)
    parts = separate_piece(np.array(samples[first:last]), SAMPLE_RATE, model_name, mean, std, shifts=1 if model_name != "htdemucs" else 0)
    for name, sound in parts.items():
        np.save(folder / f"{index}_{name}.npy", sound)
    done.touch()
    return index


def join_pieces(pcm_path, out_dir, title, indexes, partial=False):
    """Fade the finished pieces together into the usual files; anything not done yet is silence."""
    import shutil
    import numpy as np
    import soundfile as sf
    folder = Path(out_dir) / "pieces"
    length = len(np.memmap(pcm_path, dtype=np.float32, mode="r"))
    size, overlap = int(PIECE_SECONDS * SAMPLE_RATE), int(PIECE_OVERLAP * SAMPLE_RATE)
    names = sorted(path.stem.split("_", 1)[1] for path in folder.glob(f"{indexes[0]}_*.npy"))
    # Each partial result gets its own folder: the one before may still be open in the mixer.
    target = Path(out_dir) / (f"partial-{len(indexes)}" if partial else "")
    target.mkdir(parents=True, exist_ok=True)
    result = []
    for name in names:
        sound, weight = np.zeros((2, length), np.float32), np.zeros(length, np.float32)
        for index in indexes:
            piece = np.load(folder / f"{index}_{name}.npy")
            first = max(0, index * size - overlap)
            count = min(piece.shape[1], length - first)
            window = np.ones(count, np.float32)
            fade = min(2 * overlap, count)
            if first > 0:
                window[:fade] = np.linspace(0, 1, fade, dtype=np.float32)
            if first + count < length:
                window[-fade:] = np.minimum(window[-fade:], np.linspace(1, 0, fade, dtype=np.float32))
            sound[:, first:first + count] += piece[:, :count] * window
            weight[first:first + count] += window
        heard = weight > 1e-3
        sound[:, heard] /= weight[heard]
        # Finished splits are kept as FLAC (lossless, about half a WAV); the quick mono copy can always be made again from it.
        wav, mono_path = target / f"{title}__{name}.{'wav' if partial else 'flac'}", target / f"{title}__{name}.f32"
        sf.write(str(wav), sound.T, SAMPLE_RATE)
        mono = sound.mean(axis=0).astype(np.float32)
        mono.tofile(str(mono_path))
        result.append((name, str(wav), str(mono_path), float(np.sqrt(np.mean(np.square(mono))))))
    if not partial:
        shutil.rmtree(folder, ignore_errors=True)
        for old in Path(out_dir).glob("partial-*"):
            shutil.rmtree(old, ignore_errors=True)
    return result


def make_stems(media_path, pcm_path, out_dir, model_name, threads=None, report=None):
    """Separate instruments into stereo WAVs, plus mono audio for the mixer.

    Returns (name, wav path, mono path, loudness) for each instrument.
    """
    if model_name == "percussive":
        return split_percussive(pcm_path, out_dir, report)
    import numpy as np
    import soundfile as sf
    from src.features.stem_separation import separate_stems
    if threads:  # fewer cores: a slower split, but the music keeps playing smoothly
        import torch
        torch.set_num_threads(threads)
    shifts = 1 if model_name != "htdemucs" else 0
    paths = separate_stems(media_path, out_dir, audio_data=_segment(pcm_path, 0, None), sample_rate=SAMPLE_RATE,
                           model_name=model_name, shifts=shifts, progress=report)
    result = []
    for wav in paths:
        data, rate = sf.read(wav, dtype="float32", always_2d=True)
        mono = data.mean(axis=1)
        if rate != SAMPLE_RATE:
            import librosa
            mono = librosa.resample(mono, orig_sr=rate, target_sr=SAMPLE_RATE)
        mono_path = str(Path(wav).with_suffix(".f32"))
        mono.astype(np.float32).tofile(mono_path)
        name = Path(wav).stem.rsplit("__", 1)[-1]
        result.append((name, wav, mono_path, float(np.sqrt(np.mean(np.square(mono))))))
    return result


SMART_COPIES = ("lowpass", "compressed", "shifted")


def _altered(audio, how):
    """One altered copy of the recording for the smart filter."""
    import numpy as np
    import scipy.signal as signal
    audio = np.asarray(audio, dtype=np.float64)
    if how == "lowpass":  # overtones above about 2 kHz gone
        b, a = signal.butter(4, 2000 / (SAMPLE_RATE / 2))
        return signal.filtfilt(b, a, audio).astype(np.float32)
    if how == "compressed":  # quiet and loud brought together
        b, a = signal.butter(2, 20 / (SAMPLE_RATE / 2))
        level = np.sqrt(np.clip(signal.filtfilt(b, a, audio * audio), 1e-9, None))
        gain = np.minimum((level / (level.max() or 1.0)) ** -0.6, 20.0)
        return (audio * gain / 6.0).astype(np.float32)
    import librosa  # "shifted": up a semitone (the finder's notes are moved back down)
    return librosa.effects.pitch_shift(audio.astype(np.float32), sr=SAMPLE_RATE, n_steps=1)


def smart_chunk(pcm_path, index, slow=True):
    """The smart filter (owner's idea, 14 Nov) for one 12-second piece: the notes found again on three altered
    copies of it. Returns {copy: [[start, midi], ...]} in the track's own time.

    A note the finder also hears in every copy is most likely real; one heard only in the original is often an
    overtone or noise. One piece at a time, so other work (a beat correction) can go in between. Measured on
    GuitarSet: false notes 60% -> 55% of what's shown, losing 5% of real ones.
    """
    import numpy as np
    pad = int(0.5 * SAMPLE_RATE)
    start = int(index * NOTE_CHUNK_SECONDS * SAMPLE_RATE)
    end = start + int(NOTE_CHUNK_SECONDS * SAMPLE_RATE)
    first = max(0, start - pad)
    piece = np.array(_segment(pcm_path, first, end + pad), dtype=np.float32)
    found = {how: [] for how in SMART_COPIES}
    if piece.size < SAMPLE_RATE // 10 or float(np.max(np.abs(piece))) < 1e-4:
        return found
    offset = first / SAMPLE_RATE
    window = (start / SAMPLE_RATE, end / SAMPLE_RATE)
    for how in SMART_COPIES:
        handle, path = tempfile.mkstemp(suffix=".f32", prefix="slowdreamer-smart-")
        os.close(handle)
        try:
            _altered(piece, how).tofile(path)
            chunks = int(np.ceil(piece.size / SAMPLE_RATE / NOTE_CHUNK_SECONDS))
            for part in range(chunks):
                for event in detect_chunk(path, part, slow):
                    at = float(event[0]) + offset
                    if window[0] <= at < window[1]:
                        found[how].append([round(at, 3), int(event[2]) - (1 if how == "shifted" else 0)])
        finally:
            os.unlink(path)
    return found


def smart_check(pcm_path, slow=True, report=None):
    """The smart filter for a whole track (every piece in turn): {copy: [[start, midi], ...]}."""
    import numpy as np
    length = len(np.memmap(pcm_path, dtype=np.float32, mode="r"))
    chunks = max(1, int(np.ceil(length / SAMPLE_RATE / NOTE_CHUNK_SECONDS)))
    found = {how: [] for how in SMART_COPIES}
    for index in range(chunks):
        for how, notes in smart_chunk(pcm_path, index, slow).items():
            found[how] += notes
        if report:
            report((index + 1) / chunks)
    return found


def listen_deeper(pcm_path, start, end, report=None):
    """Listen harder to one passage: at three speeds and with lower thresholds. Notes as from ``detect_chunk``."""
    import numpy as np
    first, last = int(start * SAMPLE_RATE), int(end * SAMPLE_RATE)
    piece = _segment(pcm_path, first, last)
    handle, path = tempfile.mkstemp(suffix=".f32", prefix="slowdreamer-deeper-")
    os.close(handle)
    settings = (False, True, 0.33)
    found = {}
    try:
        np.asarray(piece, dtype=np.float32).tofile(path)
        chunks = int((end - start) // NOTE_CHUNK_SECONDS) + 1
        for number, slow in enumerate(settings):
            for index in range(chunks):
                for event in detect_chunk(path, index, slow, onset=0.2, frame=0.15, cut=0.2):
                    event = (round(event[0] + start, 4), round(event[1] + start, 4)) + tuple(event[2:])
                    same = found.setdefault(event[2], [])
                    match = next((i for i, other in enumerate(same) if abs(other[0][0] - event[0]) < 0.08), None)
                    if match is None:
                        same.append((event, {number}))
                    else:
                        same[match][1].add(number)
                        if event[3] > same[match][0][3]:
                            same[match] = (event, same[match][1])
                if report:
                    report((number + (index + 1) / chunks) / len(settings))
    finally:
        os.unlink(path)
    # Lower thresholds also hear things that aren't there: keep what two listenings agree on, or one is sure of.
    return sorted(event for same in found.values() for event, heard in same if len(heard) >= 2 or event[3] >= 0.5)


def warm_up():
    """Load everything up front so the first real request is quick."""
    import numpy as np
    import librosa
    _NoteModel.get()
    noise = np.random.default_rng(0).normal(0, 0.01, SAMPLE_RATE).astype(np.float32)
    librosa.effects.harmonic(noise)
    speech_probability(noise)


def run_task(kind, args, report=None):
    if kind == "notes":
        return detect_chunk(*args)
    if kind == "smart":
        return smart_check(*args, report=report)
    if kind == "smart_chunk":
        return smart_chunk(*args)
    if kind == "deeper":
        return listen_deeper(*args, report=report)
    if kind == "track_beat":
        from src.features.beat_track import track_file
        return track_file(*args, report=report)
    if kind == "follow":
        from src.features.beat_follow import follow_beat
        return follow_beat(*args)
    if kind == "beats":
        from src.features.beats import track_beats
        return track_beats(*args)
    if kind == "drums":
        from src.features.drums import detect_drums
        return detect_drums(*args)
    if kind == "pitch_line":
        from src.features.pitch_line import pitch_file
        return pitch_file(*args, report=report)
    if kind == "stems":
        return make_stems(*args, report=report)
    if kind == "stem_piece":
        return make_piece(*args)
    if kind == "stem_join":
        return join_pieces(*args)
    raise ValueError(kind)


def worker_loop(tasks, results, warm=True):
    """Runs in a worker process: one task at a time, in the order the app chooses."""
    from src.core import end_with_parent
    end_with_parent.helper()
    prepare_process()
    if warm:
        try:
            warm_up()
        except Exception:
            pass
    while True:
        task = tasks.get()
        if task is None:
            return
        task_id, kind, args = task
        try:
            report = lambda fraction, task=task_id: results.put((task, "progress", fraction))
            results.put((task_id, True, run_task(kind, args, report)))
        except Exception as error:
            results.put((task_id, False, f"{type(error).__name__}: {error}"))
