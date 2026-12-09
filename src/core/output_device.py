"""Which speaker Windows plays through now, so the player can follow it when it changes.

The sound library (PortAudio) lists the outputs once, when it starts: a Bluetooth speaker connected later, or Windows
switching to headphones, went unnoticed and the app kept playing to the old speaker (owner, 21 Nov). Windows' own
audio list (Core Audio, through ctypes: no extra package) says which output is the default now; when that changes,
`refresh_library()` starts PortAudio afresh so the new list is read, and the players reopen their sound on it.
"""
import ctypes
import logging
import sys
import threading

log = logging.getLogger("slowdreamer")


class _GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    def __init__(self, text):
        super().__init__()
        import uuid
        value = uuid.UUID(text)
        self.a, self.b, self.c = value.fields[0], value.fields[1], value.fields[2]
        self.d[:] = value.bytes[8:]


_CLSID_ENUMERATOR = "BCDE0395-E52F-467C-8E3D-C4579291692E"
_IID_ENUMERATOR = "A95664D2-9614-4F35-A746-DE8DB63617E6"
_RENDER, _CONSOLE = 0, 0
_CLSCTX_ALL = 23


def _method(pointer, index, *argtypes):
    vtable = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtable[index])


def is_hands_free(name):
    """A Bluetooth speaker's or headset's phone-call side ("Headset (TX410 Hands-Free AG Audio)"): mono, low quality,
    and only there while something holds its microphone. SlowDreamer never follows Windows onto one or plays into one:
    doing so kept the owner's TX410 flipping between Stereo and Hands-Free about once a second (laptop log, 7 Dec)."""
    text = str(name or "").lower().replace("-", " ")
    return "hands free" in text or "handsfree" in text or " ag audio" in text


class _PropVariant(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("value", ctypes.c_void_p), ("more", ctypes.c_void_p)]


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_ulong)]


_FRIENDLY_NAME = ("A45C254E-DF1C-4EFD-8020-67D146A850E0", 14)  # PKEY_Device_FriendlyName
_VT_LPWSTR = 31


def _friendly_name(ole, device):
    store = ctypes.c_void_p()
    if _method(device, 4, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p))(device, 0, ctypes.byref(store)) != 0 or not store:
        return None  # OpenPropertyStore(STGM_READ)
    try:
        key = _PropertyKey(_GUID(_FRIENDLY_NAME[0]), _FRIENDLY_NAME[1])
        value = _PropVariant()
        if _method(store, 5, ctypes.POINTER(_PropertyKey), ctypes.POINTER(_PropVariant))(
                store, ctypes.byref(key), ctypes.byref(value)) != 0:
            return None
        try:
            return ctypes.wstring_at(value.value) if value.vt == _VT_LPWSTR and value.value else None
        finally:
            ole.PropVariantClear(ctypes.byref(value))
    finally:
        _method(store, 2)(store)


def default_output():
    """(id, name) of Windows' default playback device now, or (None, None) (not Windows, no device, or it couldn't
    ask). The name is None when only the id could be read."""
    if sys.platform != "win32":
        return None, None
    try:
        ole = ctypes.OleDLL("ole32")
        ole.CoInitializeEx(None, 2)  # apartment threaded, as Qt's main thread; harmless if already done
        enumerator = ctypes.c_void_p()
        ole.CoCreateInstance(ctypes.byref(_GUID(_CLSID_ENUMERATOR)), None, _CLSCTX_ALL,
                             ctypes.byref(_GUID(_IID_ENUMERATOR)), ctypes.byref(enumerator))
        try:
            device = ctypes.c_void_p()
            if _method(enumerator, 4, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
                    enumerator, _RENDER, _CONSOLE, ctypes.byref(device)) != 0 or not device:
                return None, None
            try:
                text = ctypes.c_wchar_p()
                if _method(device, 5, ctypes.POINTER(ctypes.c_wchar_p))(device, ctypes.byref(text)) != 0:
                    return None, None
                value = text.value
                ole.CoTaskMemFree(text)
                try:
                    name = _friendly_name(ole, device)
                except Exception as error:
                    log.warning("Could not read the playback device's name: %s", error)
                    name = None
                return value, name
            finally:
                _method(device, 2)(device)
        finally:
            _method(enumerator, 2)(enumerator)
    except OSError:
        return None, None  # no playback device at all (E_NOTFOUND), or COM refused
    except Exception as error:
        log.warning("Could not ask Windows for the playback device: %s", error)
        return None, None


def default_output_id():
    """Windows' id for the default playback device now, or None (not Windows, no device, or it couldn't ask)."""
    return default_output()[0]


_IID_UNKNOWN = "00000000-0000-0000-C000-000000000046"
_IID_NOTIFICATION_CLIENT = "7991EEC9-7E89-4D85-8390-6C703CEC60C0"


class OutputWatcher:
    """Windows tells us when the default speaker changes, instead of us asking it every few seconds.

    Asking every 4 seconds (2.10.57 to 2.10.82) made the sound click on the owner's slower Windows 10 laptop, in
    SlowDreamer and in VLC alike, for as long as SlowDreamer was open (5 Dec). Windows' own notification
    (IMMNotificationClient) costs nothing until a speaker really changes. ``changed`` is set from Windows' thread; the
    app looks at it on its own timer.
    """

    def __init__(self):
        self.changed = False
        self.started = False
        self._keep = []  # the callbacks and objects Windows holds pointers to: they must stay alive
        self._ready = threading.Event()

    def start(self):
        """Ask Windows for the notifications. False if it can't (not Windows, or Windows refused)."""
        if sys.platform != "win32":
            return False
        threading.Thread(target=self._run, name="speaker-watch", daemon=True).start()
        self._ready.wait(5.0)
        return self.started

    def _run(self):
        try:
            ole = ctypes.OleDLL("ole32")
            ole.CoInitializeEx(None, 0)  # its own multithreaded apartment, kept for the life of the app
            HRESULT, ULONG = ctypes.c_long, ctypes.c_ulong
            query = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
            count = ctypes.WINFUNCTYPE(ULONG, ctypes.c_void_p)
            state = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_ulong)
            device = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_wchar_p)
            default = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p)
            prop = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_void_p)
            known = {bytes(_GUID(_IID_UNKNOWN)), bytes(_GUID(_IID_NOTIFICATION_CLIENT))}

            def query_interface(this, iid, out):
                if iid and ctypes.string_at(iid, 16) in known:
                    out[0] = this
                    return 0
                out[0] = None
                return -2147467262  # E_NOINTERFACE

            def default_changed(_this, flow, role, _device_id):
                if flow == _RENDER and role == _CONSOLE:
                    self.changed = True
                return 0

            functions = [query(query_interface), count(lambda _this: 1), count(lambda _this: 1),
                         state(lambda *_args: 0), device(lambda *_args: 0), device(lambda *_args: 0),
                         default(default_changed), prop(lambda *_args: 0)]
            table = (ctypes.c_void_p * len(functions))(*[ctypes.cast(f, ctypes.c_void_p) for f in functions])
            client = ctypes.pointer(ctypes.c_void_p(ctypes.addressof(table)))  # an object: a pointer to its table
            enumerator = ctypes.c_void_p()
            ole.CoCreateInstance(ctypes.byref(_GUID(_CLSID_ENUMERATOR)), None, _CLSCTX_ALL,
                                 ctypes.byref(_GUID(_IID_ENUMERATOR)), ctypes.byref(enumerator))
            if _method(enumerator, 6, ctypes.c_void_p)(enumerator, ctypes.cast(client, ctypes.c_void_p)) != 0:
                raise OSError("RegisterEndpointNotificationCallback refused")
            self._keep = [functions, table, client, enumerator]
            self.started = True
        except Exception as error:
            log.warning("Windows won't say when the speaker changes: %s", error)
        finally:
            self._ready.set()
        if self.started:
            threading.Event().wait()  # keeps this apartment, and so the notifications, alive


def refresh_library():
    """Start PortAudio afresh so it lists the outputs as they are now. Every stream must be closed first."""
    import sounddevice as sd
    try:
        sd._terminate()
    finally:
        sd._initialize()
