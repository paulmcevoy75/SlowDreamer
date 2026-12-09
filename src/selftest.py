"""A quick check that the packaged app works, run by the builds (SD_SELFTEST=report file).

It writes what it found to the report and ends with exit code 0 only if
everything needed worked.
"""

import os
import sys
import tempfile
import time
import traceback


def run(report_path):
    failed = []
    with open(report_path, "w", encoding="utf-8") as out:
        def note(text, ok=True):
            out.write(("" if ok else "FAILED: ") + text + "\n")
            out.flush()
            if not ok:
                failed.append(text)
        try:
            import numpy as np
            folder = tempfile.mkdtemp()
            sr = 44100
            t = np.arange(sr * 12) / sr
            tone = 0.4 * sum((1 / h) * np.sin(2 * np.pi * 220 * h * t) for h in range(1, 6)) * (0.3 + 0.7 * ((t * 2) % 1 < 0.6))
            pcm = os.path.join(folder, "tone.f32")
            tone.astype(np.float32).tofile(pcm)

            from src.core.system import find_ffmpeg, media_duration
            from src.core.media_cache import MediaCache, decode_audio, probe_media
            ffmpeg = find_ffmpeg()
            note(f"FFmpeg: {ffmpeg}", bool(ffmpeg))
            if ffmpeg:
                import subprocess
                video = os.path.join(folder, "clip.mp4")
                subprocess.run([ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=3:s=320x240", "-f", "lavfi",
                                "-i", "sine=d=3", "-shortest", "-pix_fmt", "yuv420p", video], check=True)
                note(f"video length read: {media_duration(video)}", abs((media_duration(video) or 0) - 3) < 0.3)
                note(f"video recognised: {probe_media(video)}", probe_media(video) in ("video", "video+extras"))
                note(f"sound decoded from video: {len(decode_audio(video))} samples", len(decode_audio(video)) > sr * 2)

            from PySide6.QtCore import Qt, QCoreApplication
            from PySide6.QtGui import QImage
            from PySide6.QtWidgets import QApplication
            QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
            app = QApplication(sys.argv)
            from src.ui.notes_panel import music_font
            family = music_font(10).family()
            note(f"music font: {family}", family == "Bravura")
            from src.core.analysis import AnalysisService
            service = AnalysisService(MediaCache(tempfile.mkdtemp()))
            results = {}
            service.start()
            # SD_SELFTEST_FILE: also run the drum finder on a real file (a decoded .f32), to reproduce problems.
            extra = os.environ.get("SD_SELFTEST_FILE")
            jobs = [("notes", "notes", (pcm, 0)), ("beats", "track_beat", (pcm, 4, [], None, [], [])), ("drums", "drums", (pcm,))]
            if extra:
                jobs.append(("drums on the file", "drums", (extra,)))
            for name, kind, args in jobs:
                service.request(kind, args, lambda ok, value, k=name: results.setdefault(k, (ok, value)))
            end = time.time() + 600
            while len(results) < len(jobs) and time.time() < end:
                app.processEvents()
                time.sleep(0.02)
            for name, _kind, _args in jobs:
                success, value = results.get(name, (False, "no answer"))
                summary = len(value) if isinstance(value, list) else value.get("bpm") if isinstance(value, dict) else value
                note(f"{name}: {summary}", bool(success) and bool(value))
            service.stop()

            from src.ui import video_panel
            image = QImage(640, 360, QImage.Format.Format_RGBA8888)
            image.fill(0xff336699)
            video_panel.sharpen(image)
            note(f"graphics-card sharpen fell back: {video_panel._gpu_failed}")
            from src.ui.youtube_window import YouTubeWindow
            window = YouTubeWindow()
            window.show()
            app.processEvents()
            window.close()
            note("YouTube window created")
            try:
                from src.core.audio_engine import AudioEngine
                engine = AudioEngine()
                engine.load_samples(np.zeros(sr, dtype=np.float32))
                engine.play()
                time.sleep(0.5)
                note(f"sound blocks played: {engine._callbacks}")
                engine.stop()
            except Exception as error:  # build machines may have no sound device
                note(f"no sound device here: {error}")
            # Take out the lead instruments: its steps run the packaged app again with the study's scripts (bundled as
            # files), so check they start and find everything they import.
            import soundfile as sf
            from src.features.leads import recipes
            stereo = os.path.join(folder, "tone.wav")
            sf.write(stereo, np.stack([tone, tone], 1).astype(np.float32), sr)
            began = time.time()
            try:
                parts = recipes.horns(os.path.join(folder, "leads"), [stereo], [(0.0, 6.0)], [("Trumpet", [(6.0, 12.0)])],
                                      len(tone), ffmpeg)
                note(f"lead instruments taken out: {[p[0] for p in parts]} in {time.time() - began:.0f} s",
                     len(parts) == 2 and all(os.path.isfile(p[2]) for p in parts))
            except Exception as error:
                log_file = os.path.join(folder, "leads", "work", "log.txt")
                details = open(log_file, encoding="utf-8", errors="replace").read()[-3000:] if os.path.isfile(log_file) else ""
                note(f"taking out the lead instruments: {error}\n{details}", False)
            note("done")
        except Exception:
            note(traceback.format_exc(), False)
    os._exit(1 if failed else 0)
