"""Note detection with optional Basic Pitch and a bundled librosa fallback."""

from pathlib import Path
import tempfile

import numpy as np
import soundfile as sf


def detect_notes(audio_path: str, audio_data=None, sample_rate: int = 22050):
    """Return note events as (start_seconds, end_seconds, MIDI pitch).

    Basic Pitch is used when installed. Packaged Windows builds omit that large
    optional dependency, so librosa's spectral pitch tracker provides a local
    fallback. ``audio_data`` also lets callers pass decoded audio from a video.
    """
    import librosa

    if audio_data is None:
        audio, sr = librosa.load(audio_path, sr=22050, mono=True)
    else:
        audio = np.asarray(audio_data, dtype=np.float32).reshape(-1)
        sr = int(sample_rate)
        if sr != 22050:
            audio = librosa.resample(audio, orig_sr=sr, target_sr=22050)
            sr = 22050

    if audio.size == 0:
        return []

    try:
        from basic_pitch.inference import predict
        with tempfile.TemporaryDirectory(prefix="slowdreamer-notes-") as temp_dir:
            wav_path = Path(temp_dir) / "audio.wav"
            sf.write(wav_path, audio, sr, subtype="PCM_16")
            _, _, note_events = predict(str(wav_path))
        return [(float(start), float(end), int(pitch))
                for start, end, pitch, _amplitude, _bends in note_events]
    except (ImportError, ModuleNotFoundError):
        pass
    except Exception:
        # A missing model runtime or an unsupported source should not disable
        # the feature; use the self-contained librosa estimate instead.
        pass

    return _detect_notes_with_librosa(audio, sr)


def _detect_notes_with_librosa(audio: np.ndarray, sample_rate: int):
    """Estimate simultaneous notes from spectral peaks in short audio chunks."""
    import librosa

    hop = 512
    chunk_seconds = 12
    chunk_samples = chunk_seconds * sample_rate
    minimum_midi, maximum_midi = 36, 96
    fmin = float(librosa.midi_to_hz(minimum_midi))
    fmax = float(librosa.midi_to_hz(maximum_midi))
    all_frames = {}
    frame_offset = 0.0
    global_peak = float(np.max(np.abs(audio)))
    if global_peak < 1e-5:
        return []

    for offset in range(0, len(audio), chunk_samples):
        chunk = audio[offset:offset + chunk_samples]
        if len(chunk) < int(sample_rate * 0.08):
            break
        pitches, magnitudes = librosa.piptrack(
            y=chunk,
            sr=sample_rate,
            n_fft=4096,
            hop_length=hop,
            fmin=fmin,
            fmax=fmax,
            threshold=0.20,
        )
        for frame in range(magnitudes.shape[1]):
            frame_magnitudes = magnitudes[:, frame]
            strongest = float(frame_magnitudes.max(initial=0.0))
            if strongest < global_peak * 0.002:
                continue
            candidates = np.flatnonzero((pitches[:, frame] > 0) & (frame_magnitudes >= strongest * 0.28))
            if not candidates.size:
                continue
            chosen = candidates[np.argsort(frame_magnitudes[candidates])[-4:]]
            timestamp = frame_offset + frame * hop / sample_rate
            for index in chosen:
                midi = int(round(float(librosa.hz_to_midi(pitches[index, frame]))))
                if minimum_midi <= midi <= maximum_midi:
                    all_frames.setdefault(midi, []).append(timestamp)
        frame_offset += len(chunk) / sample_rate

    events = []
    frame_seconds = hop / sample_rate
    max_gap = frame_seconds * 2.5
    min_duration = 0.075
    for midi, times in all_frames.items():
        times.sort()
        start = previous = times[0]
        for timestamp in times[1:]:
            if timestamp - previous > max_gap:
                end = previous + frame_seconds
                if end - start >= min_duration:
                    events.append((max(0.0, start - frame_seconds / 2), end, midi))
                start = timestamp
            previous = timestamp
        end = previous + frame_seconds
        if end - start >= min_duration:
            events.append((max(0.0, start - frame_seconds / 2), end, midi))

    return sorted(events, key=lambda event: (event[0], event[2]))
