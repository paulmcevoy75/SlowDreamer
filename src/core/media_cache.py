"""Disk cache for decoded audio, converted videos and finished analysis.

Decoded audio and videos are quick to make again: those unused for two weeks
are removed, and they are kept under about 3 GB. Finished work (splits, notes,
drums) is slow to make, so it never expires and has its own, much larger limit. It is never deleted
without the player choosing to (owner, 19 Nov): past the limit the app asks what to delete or to give it more room.
"""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np

SAMPLE_RATE = 44100
MAX_AGE_SECONDS = 14 * 24 * 3600
MAX_BYTES = 3 * 1024 ** 3
KEPT_AGE_SECONDS = 31 * 24 * 3600  # entries saved with at least this max_age are finished work
KEPT_MAX_BYTES = 40 * 1024 ** 3
from src.core.system import NO_WINDOW as _NO_WINDOW, app_data_dir, find_ffmpeg, media_duration, video_streams


def default_cache_dir():
    return app_data_dir() / "cache"


class MediaCache:
    def __init__(self, root=None, kept_max_bytes=KEPT_MAX_BYTES):
        self.root = Path(root or default_cache_dir())
        self.kept_max_bytes = kept_max_bytes  # the player's limit for finished work
        self.root.mkdir(parents=True, exist_ok=True)
        self._index_path = self.root / "index.json"
        self._lock = threading.Lock()
        self._conversions = {}
        try:
            self._index = json.loads(self._index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._index = {}
        self.prune()

    @staticmethod
    def key(path, kind):
        source = Path(path).resolve()
        try:
            stat = source.stat()
            size, changed = stat.st_size, stat.st_mtime_ns
        except OSError:
            # The file went while it was open (owner, 15 Nov: an MP3 replaced by the video): nothing saved matches,
            # but nothing crashes either.
            size, changed = -1, 0
        raw = f"{kind}|{str(source).casefold()}|{size}|{changed}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def _save_index(self):
        temp = self._index_path.with_suffix(".tmp")
        temp.write_text(json.dumps(self._index), encoding="utf-8")
        os.replace(temp, self._index_path)

    def lookup(self, key):
        """Return the cached file for ``key`` (marking it used), or None."""
        with self._lock:
            entry = self._index.get(key)
            if not entry:
                return None
            path = self.root / entry["file"]
            if not path.exists():
                self._index.pop(key, None)
                self._save_index()
                return None
            entry["used"] = time.time()
            self._save_index()
            return path

    def reserve(self, key, suffix):
        return self.root / f"{key}{suffix}.partial"

    def commit(self, key, partial_path, source, max_age=MAX_AGE_SECONDS):
        """Move a finished ``partial_path`` into the cache under ``key``."""
        final = Path(str(partial_path)[: -len(".partial")])
        os.replace(partial_path, final)
        with self._lock:
            self._index[key] = {
                "file": final.name, "size": final.stat().st_size,
                "used": time.time(), "source": str(source), "max_age": max_age,
            }
            self._save_index()
        self.prune()
        return final

    def adopt(self, key, path, source, max_age=MAX_AGE_SECONDS):
        """Track a finished file already placed in the cache folder."""
        final = Path(path)
        with self._lock:
            self._index[key] = {
                "file": str(final.relative_to(self.root)), "size": final.stat().st_size,
                "used": time.time(), "source": str(source), "max_age": max_age,
            }
            self._save_index()

    def video_copy(self, path):
        """A plain copy of a video without its extra streams; None if it can't be made."""
        key = self.key(path, "clean")
        cached = self.lookup(key)
        if cached is not None:
            return cached
        ffmpeg = find_ffmpeg()
        if ffmpeg is None:
            return None
        partial = self.reserve(key, ".mp4")
        command = [ffmpeg, "-y", "-v", "error", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
                   "-movflags", "+faststart", "-f", "mp4", str(partial)]
        result = subprocess.run(command, capture_output=True, creationflags=_NO_WINDOW)
        if result.returncode != 0:
            Path(partial).unlink(missing_ok=True)
            return None
        return self.commit(key, partial, path)

    def playable_video(self, path):
        return self.lookup(self.key(path, "video")) or self.lookup(self.key(path, "clean"))

    def clear(self):
        with self._lock:
            for entry in list(self._index.values()):
                try:
                    (self.root / entry["file"]).unlink(missing_ok=True)
                except OSError:
                    pass  # still open; removed on a later start
            self._index = {}
            self._save_index()

    def sources(self):
        """Each track with finished work saved: {source path: bytes}, largest first."""
        totals = {}
        with self._lock:
            for entry in self._index.values():
                if entry.get("max_age", MAX_AGE_SECONDS) >= KEPT_AGE_SECONDS and entry.get("source"):
                    totals[entry["source"]] = totals.get(entry["source"], 0) + entry.get("size", 0)
        return dict(sorted(totals.items(), key=lambda item: -item[1]))

    def has(self, key):
        """Whether a result is saved under ``key`` (without marking it used, so it can be asked often)."""
        entry = self._index.get(key)
        return bool(entry) and (self.root / entry["file"]).exists()

    def delete(self, key):
        """Delete one saved result (owner, 1 Dec 2026: the notes one note finder found)."""
        with self._lock:
            entry = self._index.pop(key, None)
            if entry:
                try:
                    (self.root / entry["file"]).unlink(missing_ok=True)
                except OSError:
                    pass
                self._save_index()

    def forget_source(self, source):
        """Delete everything saved for one track: its splits, notes and drums, and its decoded audio."""
        folders = set()
        with self._lock:
            for key, entry in list(self._index.items()):
                if entry.get("source") != source:
                    continue
                path = self.root / entry["file"]
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    continue  # in use; it goes later
                if path.parent != self.root:
                    folders.add(path.parent)
                self._index.pop(key, None)
            self._save_index()
        # A split stopped part way (its pieces folder) goes with the rest of the track's work.
        for model in ("htdemucs", "htdemucs_ft", "htdemucs_6s"):
            folder = self.root / self.key(source, f"stems-{model}")
            if folder.is_dir():
                folders.add(folder)
        for folder in folders:
            shutil.rmtree(folder, ignore_errors=True)
            if folder.parent != self.root:
                shutil.rmtree(folder.parent, ignore_errors=True)

    def kept_bytes(self):
        """The room taken by finished work (splits, notes, drums)."""
        return sum(entry.get("size", 0) for entry in self._index.values() if entry.get("max_age", MAX_AGE_SECONDS) >= KEPT_AGE_SECONDS)

    def size_bytes(self):
        return sum(entry.get("size", 0) for entry in self._index.values())

    def prune(self, allow_finished=False):
        """Clears old decoded audio and videos. Finished work goes only with ``allow_finished`` (the player lowered
        the limit in Settings and agreed); otherwise it stays even past the limit, and the app asks."""
        with self._lock:
            now = time.time()
            entries = sorted(self._index.items(), key=lambda item: item[1].get("used", 0))
            def finished(entry):
                return entry.get("max_age", MAX_AGE_SECONDS) >= KEPT_AGE_SECONDS
            total = sum(entry.get("size", 0) for _key, entry in entries if not finished(entry))
            kept_total = sum(entry.get("size", 0) for _key, entry in entries if finished(entry))
            for key, entry in entries:
                is_finished = finished(entry)
                if is_finished:
                    remove = allow_finished and kept_total > self.kept_max_bytes
                else:
                    remove = now - entry.get("used", 0) > entry.get("max_age", MAX_AGE_SECONDS) or total > MAX_BYTES
                if remove:
                    try:
                        (self.root / entry["file"]).unlink(missing_ok=True)
                    except OSError:
                        continue  # in use; try again next time
                    if is_finished:
                        kept_total -= entry.get("size", 0)
                    else:
                        total -= entry.get("size", 0)
                    self._index.pop(key, None)
            known = {entry["file"] for entry in self._index.values()}
            for stray in self.root.glob("*.partial"):
                if now - stray.stat().st_mtime > 24 * 3600:
                    stray.unlink(missing_ok=True)
            for stray in self.root.iterdir():
                if stray.name not in known and stray.suffix in {".npy", ".mp4", ".f32", ".json"} and stray.name != "index.json" and now - stray.stat().st_mtime > 3600:
                    stray.unlink(missing_ok=True)
            # A split stopped part way is the player's work too: its pieces stay until it's finished or the player
            # deletes the track's work in Storage (owner, 20 Nov: nothing important goes without asking). They were
            # removed after two weeks unused.
            self._save_index()

    def load_audio(self, path, progress=None):
        """Decoded mono float32 audio at SAMPLE_RATE, mapped from disk.

        Mapping keeps long files out of memory: the system pages in only what
        is being played. ``progress`` receives a 0-1 fraction, or None when the
        length is unknown.
        """
        key = self.key(path, "pcm")
        cached = self.lookup(key)
        if cached is not None and cached.stat().st_size > 0:
            return np.memmap(cached, dtype=np.float32, mode="r")
        partial = self.reserve(key, ".f32")
        try:
            decode_to_file(path, partial, progress)
            final = self.commit(key, partial, path)
        except Exception:
            Path(partial).unlink(missing_ok=True)
            raise
        return np.memmap(final, dtype=np.float32, mode="r")

    def load_peaks(self, path, samples):
        """Stored min/max/rms per block, so drawing long files stays quick."""
        key = self.key(path, "peaks")
        cached = self.lookup(key)
        if cached is not None:
            try:
                return np.load(cached)
            except (OSError, ValueError):
                pass
        peaks = build_peaks(samples)
        partial = self.reserve(key, ".npy")
        try:
            with open(partial, "wb") as handle:
                np.save(handle, peaks)
            self.commit(key, partial, path)
        except OSError:
            Path(partial).unlink(missing_ok=True)
        return peaks

    def converted_video(self, path):
        return self.lookup(self.key(path, "video"))

    def convert_video(self, path, progress=None):
        """Re-encode a video to H.264/AAC so Qt can show it; returns the cached copy.

        ``progress`` receives a 0-1 fraction, or None when it can't be measured.
        A second request for the same video waits for the first to finish.
        """
        key = self.key(path, "video")
        with self._lock:
            lock = self._conversions.setdefault(key, threading.Lock())
        while not lock.acquire(timeout=1.0):
            if progress:
                progress(None)
        try:
            cached = self.lookup(key)
            return cached if cached is not None else self._convert(path, key, progress)
        finally:
            lock.release()

    def _convert(self, path, key, progress):
        ffmpeg = find_ffmpeg()
        if ffmpeg is None:
            raise RuntimeError("Converting needs FFmpeg. Install it from https://ffmpeg.org and add it to PATH.")
        partial = self.reserve(key, f".{os.getpid()}.mp4")
        total = _duration_seconds(path)
        command = [
            ffmpeg, "-y", "-v", "error", "-progress", "pipe:1", "-nostats", "-threads", str(max(2, (os.cpu_count() or 4) // 2)),
            "-i", str(path), "-map", "0:v:0", "-map", "0:a:0?",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart", "-f", "mp4", str(partial),
        ]
        # Errors go to a file: an unread pipe would stall FFmpeg once it fills up.
        with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as errors:
            # Low priority and half the cores: converting a long video must not make playback stutter.
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors, text=True,
                                       creationflags=_NO_WINDOW | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))
            for line in process.stdout:
                if progress and line.startswith("out_time_us="):
                    try:
                        progress(min(1.0, int(line.split("=", 1)[1]) / 1e6 / total) if total else None)
                    except ValueError:  # FFmpeg says N/A until it knows the time
                        progress(None)
            failed = process.wait() != 0
            errors.seek(0)
            message = errors.read()
        if failed:
            Path(partial).unlink(missing_ok=True)
            raise RuntimeError(f"FFmpeg could not convert the video:\n{message[-600:]}")
        return self.commit(key, partial, path)


PEAK_BLOCK = 512
# The video player can't show these on many computers, so convert right away.
UNPLAYABLE_CODECS = {"av1"}


def is_still_video(path):
    """Is this "video" one unchanging picture for the whole track, such as an album cover?

    Five small frames spread across the file are compared, which takes a moment.
    """
    ffmpeg = find_ffmpeg()
    duration = _duration_seconds(path)
    if not ffmpeg or not duration or duration < 2:
        return False
    size = 64
    frames = []
    for fraction in (0.1, 0.3, 0.5, 0.7, 0.9):
        command = [ffmpeg, "-v", "error", "-threads", "1", "-ss", f"{duration * fraction:.2f}", "-i", str(path), "-map", "0:v:0",
                   "-frames:v", "1", "-vf", f"scale={size}:{size},format=gray", "-f", "rawvideo", "-"]
        try:
            result = subprocess.run(command, capture_output=True, timeout=20, creationflags=_NO_WINDOW)
        except subprocess.TimeoutExpired:
            return False
        if result.returncode != 0 or len(result.stdout) < size * size:
            return False
        frames.append(np.frombuffer(result.stdout[:size * size], dtype=np.uint8).astype(np.float32))
    return max(float(np.mean(np.abs(frame - frames[0]))) for frame in frames[1:]) < 1.5


def probe_media(path):
    """Is there a real picture? "video", "cover" (still image), "none", or None if unknown."""
    kind = _probe_streams(path)
    if kind in ("video", "video+extras", "convert") and is_still_video(path):
        return "cover"  # no need to load a video that never changes
    return kind


def _probe_streams(path):
    streams = video_streams(path)
    if streams is None:
        return None
    if not streams:
        return "none"
    for stream in streams:
        still = stream.get("disposition", {}).get("attached_pic") or stream.get("codec_name") in ("mjpeg", "png", "bmp")
        if not still and stream.get("nb_frames") not in ("1",):
            if stream.get("codec_name") in UNPLAYABLE_CODECS:
                return "convert"
            return "video+extras" if len(streams) > 1 else "video"
    return "cover"


def extract_cover(path):
    """The album cover as PNG bytes, or None."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return None
    result = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(path), "-map", "0:v:0", "-frames:v", "1", "-f", "image2pipe", "-c:v", "png", "-"],
        capture_output=True, creationflags=_NO_WINDOW,
    )
    return result.stdout if result.returncode == 0 and result.stdout else None


def build_peaks(samples, block=PEAK_BLOCK):
    """Return an (n, 3) float32 array of min, max and rms for each block."""
    count = len(samples) // block
    peaks = np.zeros((count, 3), dtype=np.float32)
    step = block * 16384
    for offset in range(0, count * block, step):
        chunk = np.asarray(samples[offset:min(offset + step, count * block)]).reshape(-1, block)
        row = offset // block
        peaks[row:row + len(chunk), 0] = chunk.min(axis=1)
        peaks[row:row + len(chunk), 1] = chunk.max(axis=1)
        peaks[row:row + len(chunk), 2] = np.sqrt(np.mean(np.square(chunk), axis=1))
    return peaks


def _duration_seconds(path):
    return media_duration(path)


def decode_to_file(path, target, progress=None, sample_rate=SAMPLE_RATE):
    """Decode any audio or video file to raw mono float32, streaming long files."""
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        total = _duration_seconds(path)
        expected = total * sample_rate * 4 if total else None
        command = [ffmpeg, "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "f32le", "-"]
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        written = 0
        with open(target, "wb") as handle:
            while True:
                data = process.stdout.read(4 * 1024 * 1024)
                if not data:
                    break
                handle.write(data)
                written += len(data)
                if progress:
                    progress(min(1.0, written / expected) if expected else None)
        if process.wait() == 0 and written:
            return
    # No FFmpeg, or it could not read the file.
    decode_audio(path, sample_rate).tofile(target)


def decode_audio(path, sample_rate=SAMPLE_RATE):
    """Decode any audio or video file to mono float32 at ``sample_rate``."""
    try:
        import soundfile as sf
        data, rate = sf.read(str(path), dtype="float32", always_2d=True)
        samples = data.mean(axis=1)
        if rate != sample_rate:
            import librosa
            samples = librosa.resample(samples, orig_sr=rate, target_sr=sample_rate)
        return np.ascontiguousarray(samples, dtype=np.float32)
    except Exception:
        pass
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        command = [ffmpeg, "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "f32le", "-"]
        result = subprocess.run(command, capture_output=True, creationflags=_NO_WINDOW)
        if result.returncode == 0 and result.stdout:
            return np.frombuffer(result.stdout, dtype=np.float32).copy()
    import librosa
    samples, _rate = librosa.load(str(path), sr=sample_rate, mono=True)
    return samples.astype(np.float32)
