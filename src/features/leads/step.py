"""Runs one step of a lead-removal recipe in its own process (SlowDreamer.exe started with SD_LEADS_STEP set).

Each study script reads its settings from the environment and its arguments from the command line when it starts, as
in the study, so every step gets a fresh process: the same settings it was tested with, and its memory handed back
when it ends.
"""
import json
import os
import runpy
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    script = os.environ["SD_LEADS_STEP"]
    for name, fd in (("stdout", 1), ("stderr", 2)):
        if getattr(sys, name) is None:  # the windowed app: use the pipe the app handed over, if any
            try:
                setattr(sys, name, open(fd, "w", encoding="utf-8", errors="replace", closefd=False))
            except OSError:
                setattr(sys, name, open(os.devnull, "w"))
    args = json.loads(os.environ.get("SD_LEADS_ARGS", "[]"))
    if sys.platform == "win32":
        # FFmpeg is a console program: started from a windowless process, each call would flash a console window.
        original = subprocess.run

        def run(*a, **k):
            k.setdefault("creationflags", 0x08000000)  # CREATE_NO_WINDOW
            return original(*a, **k)
        subprocess.run = run
    sys.path.insert(0, HERE)
    sys.argv = [os.path.join(HERE, script)] + args
    try:
        runpy.run_path(os.path.join(HERE, script), run_name="__main__")
    except SystemExit as stop:
        code = stop.code if isinstance(stop.code, int) else (0 if stop.code is None else 1)
        sys.stdout.flush()
        os._exit(code)
    except BaseException:
        import traceback
        traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(1)
    sys.stdout.flush()
    os._exit(0)
