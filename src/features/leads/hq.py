"""256k MP3 save through FFmpeg, as in the study's hq.py (wien.py uses it)."""
import os, subprocess, numpy as np


def save(path, y, sr):
    subprocess.run([os.environ.get("SD_FFMPEG", "ffmpeg"), "-v", "error", "-y", "-f", "f32le", "-ar", str(sr), "-ac", str(y.shape[1]),
                    "-i", "-", "-b:a", "256k", path], input=np.ascontiguousarray(y.astype(np.float32)).tobytes(), check=True)
