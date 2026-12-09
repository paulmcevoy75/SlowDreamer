import faulthandler
import logging
import os
import logging.handlers
import sys
import threading
from pathlib import Path
from PySide6.QtCore import Qt, QCoreApplication, QEvent, QSettings
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication


_CRASH_LOG = None


def _start_logging():
    from src.core.system import app_data_dir
    folder = app_data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        folder / "slowdreamer.log", maxBytes=1_000_000, backupCount=1, encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger = logging.getLogger("slowdreamer")
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    # Python errors go to the log; a hard crash writes where it happened to app-crash.log.
    sys.excepthook = lambda kind, value, trace: logger.error("Unhandled error", exc_info=(kind, value, trace))
    threading.excepthook = lambda args: logger.error("Unhandled error in a thread",
                                                     exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
    try:
        global _CRASH_LOG
        _CRASH_LOG = open(folder / "app-crash.log", "a", encoding="utf-8")
        faulthandler.enable(file=_CRASH_LOG, all_threads=True)
    except OSError:
        pass


SERVER_NAME = "SlowDreamer-single-instance"


def _hand_over_to_running_copy(files):
    """If SlowDreamer is already open, pass it the files instead of starting again."""
    socket = QLocalSocket()
    socket.connectToServer(SERVER_NAME)
    if not socket.waitForConnected(300):
        return False
    socket.write(("\n".join(files) + "\n").encode("utf-8"))
    socket.waitForBytesWritten(1000)
    socket.disconnectFromServer()
    return True


def _listen_for_other_copies(app):
    QLocalServer.removeServer(SERVER_NAME)
    server = QLocalServer(app.qt_app)
    server.listen(SERVER_NAME)

    def accept():
        socket = server.nextPendingConnection()

        def read():
            files = [line for line in bytes(socket.readAll()).decode("utf-8").splitlines() if line]
            if files:
                app.open_paths(files, next((w for w in app.windows if w.is_empty), None))
            target = app.windows[-1] if app.windows else app.new_window()
            target.showNormal() if target.isMinimized() else target.show()
            target.raise_()
            target.activateWindow()
        socket.readyRead.connect(read)
        socket.disconnected.connect(read)
    server.newConnection.connect(accept)


class _Application(QApplication):
    """On a Mac, files dropped on the app's icon or opened from Finder arrive as events sent to the application.

    Never use an event filter on the application for this: it runs Python for every event of
    every object, and YouTube's internal objects crashed PySide on a Mac when the mouse crossed them.
    """
    open_file = None
    leave_now = None  # set by main(): save, close the sound and end the process
    session_over = False  # set when Windows says it is restarting or shutting down (SlowDreamerApp._session_ending)

    def event(self, event):
        if event.type() == QEvent.Type.FileOpen and event.file() and self.open_file:
            self.open_file(event.file())
            return True
        if event.type() == QEvent.Type.Quit and self.session_over and self.leave_now:
            # Windows is ending the session: Qt quits from inside Windows' WM_ENDSESSION message, and its own closing
            # of the windows there crashed ("SlowDreamer.exe - Application Error ... memory could not be read",
            # owner's laptops, 7 Dec; sdtest t214). Everything is saved already, so leave without it.
            self.leave_now(0)
        return super().event(event)


def main():
    _start_logging()
    # Hand the interpreter over more often, so the sound never waits on the screen.
    from src.core.audio_engine import SWITCH_INTERVAL
    sys.setswitchinterval(SWITCH_INTERVAL)
    # The YouTube browser (Qt WebEngine) needs this set before the app exists.
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    qt_app = _Application(sys.argv)
    qt_app.setApplicationName("SlowDreamer")
    from src.ui.widgets import AppStyle
    qt_app.setStyle(AppStyle())
    app_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    icon = QIcon(str(app_root / "src" / "assets" / "slowdreamer.ico"))
    qt_app.setWindowIcon(icon)

    files = [str(Path(arg).resolve()) for arg in sys.argv[1:] if Path(arg).exists()]
    if _hand_over_to_running_copy(files):
        return

    from src.app import SlowDreamerApp
    app = SlowDreamerApp(qt_app, icon)
    _listen_for_other_copies(app)
    qt_app.open_file = lambda path: app.open_paths([path], next((w for w in app.windows if w.is_empty), None))
    window = app.new_window()
    if not app.blocked("notes"):
        app.analysis.start()
    if files:
        app.open_paths(files, window)
    qt_app.leave_now = lambda code: _leave(app, code, saved=False)
    code = qt_app.exec()
    _leave(app, code)


def _leave(app, code, saved=True):
    """Leave straight away once everything is saved and the sound is closed (app._shutdown): Python's own tidy-up
    afterwards could crash with sound or helper threads still finishing ("SlowDreamer.exe - Application Error"
    on closing, owner's Windows 10 laptop, 5 Dec)."""
    if not saved:
        try:
            app._shutdown()
        except Exception as error:
            logging.getLogger(__name__).error("Closing for Windows: %s", error)
    QSettings().sync()
    app.settings.sync()
    logging.shutdown()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream and stream.flush()
        except Exception:
            pass
    if sys.platform == "win32":
        # Not even the libraries' own goodbyes (sound, video, browser), which crashed with a window still open.
        import ctypes
        from ctypes import wintypes
        terminate = ctypes.windll.kernel32.TerminateProcess
        terminate.argtypes = (wintypes.HANDLE, wintypes.UINT)
        terminate.restype = wintypes.BOOL
        terminate(wintypes.HANDLE(-1), code)  # -1: this process
    os._exit(code)
