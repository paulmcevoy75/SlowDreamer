"""Where things live on Windows and Mac, and finding FFmpeg. No Qt here."""

import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Apps opened from the Mac's Finder don't see the Terminal's search path.
_EXTRA_FOLDERS = ["/opt/homebrew/bin", "/usr/local/bin"] if sys.platform == "darwin" else []


def app_data_dir():
    """The app's own folder for its cache, log and browser data."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "SlowDreamer"
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "SlowDreamer"


BEAT_MODEL = "beat_this-final0.ckpt"


def beat_model_path():
    """The trained beat finder: bundled with the app, or (running from source) in PyTorch's download folder."""
    bundled = Path(__file__).resolve().parent.parent / "assets" / BEAT_MODEL
    if bundled.is_file():
        return bundled
    try:
        import torch
        return Path(torch.hub.get_dir()) / "checkpoints" / BEAT_MODEL
    except ImportError:
        return Path.home() / ".cache" / "torch" / "hub" / "checkpoints" / BEAT_MODEL


def _which(name):
    found = shutil.which(name)
    if found:
        return found
    for folder in _EXTRA_FOLDERS:
        candidate = Path(folder) / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def find_ffmpeg():
    """FFmpeg on this computer, or the copy bundled with the app; None if neither."""
    found = _which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        bundled = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None
    mode = os.stat(bundled).st_mode
    if not mode & stat.S_IXUSR:
        try:
            os.chmod(bundled, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        except OSError:
            return None
    return bundled


def find_ffprobe():
    return _which("ffprobe")


def _ffmpeg_report(path):
    """FFmpeg's description of a file, for when FFprobe isn't available."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return None
    result = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                            errors="replace", creationflags=NO_WINDOW)
    return result.stderr


def media_duration(path):
    """Length in seconds, or None if unknown."""
    ffprobe = find_ffprobe()
    if ffprobe:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, creationflags=NO_WINDOW,
        )
        try:
            return float(result.stdout.strip())
        except ValueError:
            return None
    report = _ffmpeg_report(path) or ""
    match = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", report)
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def video_streams(path):
    """Picture streams as dicts with codec_name, disposition.attached_pic and nb_frames; None if unknown."""
    ffprobe = find_ffprobe()
    if ffprobe:
        import json
        result = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v", "-show_entries",
             "stream=codec_name,avg_frame_rate,nb_frames:stream_disposition=attached_pic", "-of", "json", str(path)],
            capture_output=True, text=True, creationflags=NO_WINDOW,
        )
        if result.returncode != 0:
            return None
        try:
            return json.loads(result.stdout).get("streams", [])
        except ValueError:
            return None
    report = _ffmpeg_report(path)
    if report is None or "Input #0" not in report:
        return None
    streams = []
    for line in report.splitlines():
        match = re.search(r"Stream #\d+:\d+.*?: Video: (\w+)", line)
        if match:
            streams.append({"codec_name": match.group(1),
                            "disposition": {"attached_pic": int("(attached pic)" in line)}})
    return streams
