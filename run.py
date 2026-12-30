import multiprocessing

if __name__ == "__main__":
    # Lets the exe start the separate analysis process.
    multiprocessing.freeze_support()
    import os
    import sys
    if getattr(sys, "frozen", False) and sys.platform == "win32":
        # Opened before Windows finished unzipping it (owner, 15 Nov, a Windows 10 laptop: "shiboken6\libshiboken
        # does not exist"), or from inside the zip: say so plainly instead of a Python error.
        inside = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        missing = [part for part in ("shiboken6", "PySide6") if not os.path.isdir(os.path.join(inside, part))]
        if missing:
            import ctypes
            in_zip = "\\temp\\" in sys.executable.lower() and ".zip" in sys.executable.lower()
            message = ("SlowDreamer is being opened from inside the zip file.\n\nRight-click the zip, choose Extract All, "
                       "wait until it has finished, then open SlowDreamer.exe from the folder it makes." if in_zip else
                       "SlowDreamer isn't fully unzipped yet (some of its files are missing).\n\nWait until Extract All has "
                       "finished (on a slower computer it can take several minutes), then open SlowDreamer.exe again.\n\n"
                       "If it still says this, extract the zip again, or check that your antivirus hasn't removed files.")
            ctypes.windll.user32.MessageBoxW(None, message, "SlowDreamer", 0x40)
            sys.exit(1)
    if os.environ.get("SD_LEADS_STEP"):
        # One step of taking the lead instruments out (src/features/leads), in its own process.
        if os.environ.get("SD_LEADS_PARENT"):
            from src.core import end_with_parent
            end_with_parent.child_of(os.environ["SD_LEADS_PARENT"])
        from src.features.leads.step import main as leads_step
        leads_step()
    if os.environ.get("SD_SELFTEST"):
        # Used by the builds to check the packaged app really works.
        from src.selftest import run
        run(os.environ["SD_SELFTEST"])
    from src.main import main
    main()
