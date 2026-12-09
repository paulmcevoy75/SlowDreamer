import os
import shutil
import sys
from pathlib import Path

import numpy as np


def _prepare_model_cache():
    """The packaged app keeps the splitting models in its own folder. They aren't bundled (Meta published them with
    no licence): Demucs downloads each from Meta's server the first time it's used (owner, 9 Dec 2026). An older
    build's bundled copy is used if it is still there."""
    if not getattr(sys, "frozen", False):
        return
    from src.core.system import app_data_dir
    local_app_data = app_data_dir() / "torch"
    checkpoint_dir = local_app_data / "hub" / "checkpoints"
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("TORCH_HOME", str(local_app_data))
    checkpoint_name = "955717e8-8726e21a.th"
    target = checkpoint_dir / checkpoint_name
    bundled = Path(sys._MEIPASS) / "torch" / "hub" / "checkpoints" / checkpoint_name
    if not target.exists() and bundled.exists():
        shutil.copy2(bundled, target)


DOWNLOAD_HELP = ("Splitting needs its model, which is downloaded once from Meta's server (about 80 MB for the usual "
                 "split, more for Best quality) the first time it's used. It couldn't be downloaded: check the internet "
                 "connection and try again.")


def _get_model(model_name):
    from demucs.pretrained import get_model
    try:
        return get_model(model_name)
    except (OSError, ConnectionError) as error:  # urllib's errors are OSErrors: no connection, a firewall, a full disk
        raise RuntimeError(f"{DOWNLOAD_HELP} ({error})") from error
    except Exception as error:
        if "urlopen" in repr(error) or "HTTP" in type(error).__name__:
            raise RuntimeError(f"{DOWNLOAD_HELP} ({error})") from error
        raise


_LOADED = {}


def separate_piece(mono, sample_rate, model_name, mean, std, shifts=1):
    """One stretch of mono audio: {instrument: stereo float32 array (2, samples)}. The model stays loaded between pieces.

    ``mean`` and ``std`` come from the whole recording, so every piece is treated alike and no level jumps at the joins.
    """
    _prepare_model_cache()
    import torch
    import torchaudio
    from demucs.apply import apply_model
    model = _LOADED.get(model_name)
    if model is None:
        model = _LOADED[model_name] = _get_model(model_name)
        model.eval()
    wav = torch.from_numpy(np.asarray(mono, dtype=np.float32).copy()).unsqueeze(0).repeat(2, 1)
    if sample_rate != model.samplerate:
        wav = torchaudio.functional.resample(wav, sample_rate, model.samplerate)
    normalized = (wav - mean) / max(std, 1e-8)
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model.to(device)
    with torch.no_grad():
        sources = apply_model(model, normalized.unsqueeze(0).to(device), device=device, progress=False, shifts=shifts)[0]
    sources = (sources.cpu() * std + mean)
    if sample_rate != model.samplerate:
        sources = torchaudio.functional.resample(sources, model.samplerate, sample_rate)
    return {name: source.numpy().astype(np.float32) for name, source in zip(model.sources, sources)}


def separate_stems(audio_path: str, out_dir: str, audio_data=None, sample_rate=44100, model_name="htdemucs", shifts=0, progress=None):
    """Separate mono audio into vocals, drums, bass, and other WAV files.

    ``progress`` receives a 0-1 fraction now and then.
    """
    _prepare_model_cache()
    try:
        import torch
        import torchaudio
        from demucs.apply import apply_model
        from demucs.audio import save_audio
    except ImportError as e:
        raise RuntimeError(
            "Stem separation needs the Demucs audio components. Use the bundled Windows build "
            "or install demucs, torch, and torchaudio when running from source."
        ) from e

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    model = _get_model(model_name)
    model.eval()

    if audio_data is None:
        from demucs.audio import AudioFile
        wav = AudioFile(audio_path).read(
            streams=0, samplerate=model.samplerate, channels=model.audio_channels
        )
    else:
        mono = np.asarray(audio_data, dtype=np.float32).reshape(-1)
        wav = torch.from_numpy(mono.copy()).unsqueeze(0).repeat(2, 1)
        if sample_rate != model.samplerate:
            wav = torchaudio.functional.resample(wav, sample_rate, model.samplerate)

    ref = wav.mean(0)
    ref_mean = ref.mean()
    ref_std = ref.std().clamp_min(1e-8)
    normalized = (wav - ref_mean) / ref_std
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model.to(device)

    def report(state):
        if progress and state.get("state") == "end":
            done = state.get("model_idx_in_bag", 0) + state.get("segment_offset", 0) / max(1, normalized.shape[-1])
            progress(min(0.99, done / max(1, state.get("models", 1))))
    with torch.no_grad():
        sources = apply_model(model, normalized.unsqueeze(0).to(device), device=device, progress=False, shifts=shifts,
                              callback=report)[0]
    sources = sources.cpu() * ref_std.cpu() + ref_mean.cpu()

    paths = []
    for name, source in zip(model.sources, sources):
        output_path = out / f"{Path(audio_path).stem}__{name}.wav"
        save_audio(source, str(output_path), model.samplerate)
        paths.append(str(output_path))
    return paths
