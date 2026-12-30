"""A helper process that ends when the app that started it is gone (30 Dec 2026: helpers left by a crash or a forced
quit stayed for weeks, about 1 GB each). The app stops its helpers itself when it closes; this is for when it can't."""
import multiprocessing
import os
import sys
import threading
import time


def _watch(wait):
    def run():
        wait()
        os._exit(1)
    threading.Thread(target=run, daemon=True, name="end-with-parent").start()


def helper():
    """In a multiprocessing worker."""
    parent = multiprocessing.parent_process()
    if parent is not None:
        _watch(parent.join)


def child_of(pid):
    """In any other process: ``pid`` is the app that started it."""
    if sys.platform == "win32":
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        handle = kernel.OpenProcess(0x00100000, False, int(pid))  # SYNCHRONIZE: only to wait for it
        if not handle and ctypes.get_last_error() != 87:  # 87: no such process, so it is gone already
            return
        _watch(lambda: handle and kernel.WaitForSingleObject(handle, 0xFFFFFFFF))
    else:
        def gone():
            while os.getppid() == int(pid):
                time.sleep(2)
        _watch(gone)
