import subprocess
import tempfile
from pathlib import Path

from src.core.system import NO_WINDOW as _NO_WINDOW, find_ffmpeg, media_duration
_AUDIO_CODECS = {
    ".wav": ["-c:a", "pcm_s16le"],
    ".flac": ["-c:a", "flac"],
    ".m4a": ["-c:a", "aac", "-b:a", "192k"],
    ".ogg": ["-c:a", "libvorbis", "-q:a", "6"],
}
_MP3 = ["-c:a", "libmp3lame", "-q:a", "2"]
_H264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"]
_AAC = ["-c:a", "aac", "-b:a", "192k"]


def _run(command, action):
    result = subprocess.run(command, capture_output=True, text=True, creationflags=_NO_WINDOW)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed to {action}:\n{result.stderr[-800:]}")


def _has_rubberband(ffmpeg):
    result = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True, creationflags=_NO_WINDOW)
    return " rubberband " in result.stdout


def _tempo_chain(factor):
    """atempo only accepts 0.5-2.0, so chain several for larger changes."""
    steps = []
    while factor < 0.5:
        steps.append("atempo=0.5")
        factor /= 0.5
    while factor > 2.0:
        steps.append("atempo=2.0")
        factor /= 2.0
    steps.append(f"atempo={factor:.6f}")
    return steps


def audio_filter(ffmpeg, speed, semitones):
    if abs(speed - 1.0) < 1e-3 and abs(semitones) < 1e-3:
        return None
    pitch = 2.0 ** (semitones / 12.0)
    if _has_rubberband(ffmpeg):
        return f"rubberband=tempo={speed:.6f}:pitch={pitch:.6f}"
    # Raise pitch by playing faster, then restore the tempo.
    filters = ["aresample=44100"]
    if abs(pitch - 1.0) > 1e-3:
        filters += [f"asetrate={44100 * pitch:.3f}", "aresample=44100"]
    return ",".join(filters + _tempo_chain(speed / pitch))


def video_filter(speed, crop):
    filters = []
    if crop:
        x, y, width, height = crop
        # libx264 needs even dimensions.
        filters.append(f"crop=trunc(iw*{width:.6f}/2)*2:trunc(ih*{height:.6f}/2)*2:iw*{x:.6f}:ih*{y:.6f}")
    if abs(speed - 1.0) > 1e-3:
        filters.append(f"setpts=PTS/{speed:.6f}")
    return ",".join(filters) or None


def _probe_duration(ffmpeg, path):
    duration = media_duration(path)
    if duration is None:
        raise RuntimeError(f"Could not read the length of {Path(path).name}.")
    return duration


def export_selection(input_path: str, output_path: str, start: float, end: float, loops: int = 1,
                     is_video: bool = True, speed: float = 1.0, semitones: float = 0.0, crop=None, mixed_audio=None,
                     sound_ready=False):
    """Export ``start``..``end`` repeated ``loops`` times.

    Optionally at a new speed/pitch, and with a video zoom given as a
    normalised (x, y, width, height) rectangle.

    Repeats stay gapless: compressed audio cannot be joined without tiny
    silences, so the selection is repeated as uncompressed audio and encoded
    once, as one continuous piece.

    ``mixed_audio``: a WAV of just ``start``..``end`` to use for the sound instead of the source's own (the mixer's
    sound, owner 9 Dec 2026); a video keeps its own picture. ``sound_ready``: that WAV is already at the new speed and
    pitch (the click is added after them), so only the picture still changes speed.
    """
    if start < 0 or end <= start:
        raise ValueError("Export times must be non-negative and end must follow start.")
    if loops < 1:
        raise ValueError("Repeat count must be at least 1.")
    ffmpeg = find_ffmpeg()
    if ffmpeg is None:
        raise RuntimeError("Exporting needs FFmpeg. Install it from https://ffmpeg.org and add it to PATH.")

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    # The exported file is titled after its own name, not the source's.
    title = ["-map_metadata", "-1", "-metadata", f"title={output.stem}"]
    # -ss/-t before -i limit what is read; filters may then change the length.
    sound_in, sound_map, picture_map = [], [], []
    if mixed_audio and not is_video:
        input_path, start, end = mixed_audio, 0.0, _probe_duration(ffmpeg, mixed_audio) if sound_ready else end - start
    elif mixed_audio:
        sound_in, sound_map, picture_map = ["-i", mixed_audio], ["-map", "1:a:0"], ["-map", "0:v:0"]
    source = [ffmpeg, "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", input_path]
    audio = None if sound_ready else audio_filter(ffmpeg, speed, semitones)
    audio_args = ["-af", audio] if audio else []
    video = video_filter(speed, crop)
    video_args = ["-vf", video] if video else []
    audio_codec = _AUDIO_CODECS.get(output.suffix.lower(), _MP3)

    if loops == 1:
        if is_video:
            _run(source + sound_in + picture_map + sound_map + audio_args + video_args + _H264 + _AAC
                 + (["-shortest"] if sound_in else []) + title + [str(output)], "export the selection")
        else:
            _run(source + audio_args + ["-vn"] + audio_codec + title + [str(output)], "export the selection")
        return

    with tempfile.TemporaryDirectory(prefix="slowdreamer-export-", dir=output.parent) as temp_dir:
        wav = Path(temp_dir) / "audio.wav"
        if is_video:
            clip = Path(temp_dir) / "video.mp4"
            _run(source + video_args + ["-an"] + _H264 + [str(clip)], "export the selection")
            # Match the audio to the video exactly so repeats stay in sync.
            length = _probe_duration(ffmpeg, clip)
            fit = ",".join(filter(None, [audio, "apad"]))
            _run(source + sound_in + sound_map + ["-vn", "-af", fit, "-t", f"{length:.6f}", "-c:a", "pcm_s16le", str(wav)],
                 "prepare the audio")
            repeat = ["-stream_loop", str(loops - 1)]
            _run([ffmpeg, "-y", "-v", "error", *repeat, "-i", str(clip), *repeat, "-i", str(wav),
                  "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", *_AAC, "-shortest", *title, str(output)], "repeat the loop")
        else:
            _run(source + audio_args + ["-vn", "-c:a", "pcm_s16le", str(wav)], "prepare the audio")
            _run([ffmpeg, "-y", "-v", "error", "-stream_loop", str(loops - 1), "-i", str(wav), *audio_codec, *title, str(output)],
                 "repeat the loop")
