# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules, collect_data_files, collect_all
from pathlib import Path
import sys

MAC = sys.platform == "darwin"

# Instrument splitting (Demucs + torch) is bundled when installed; without it
# the build still works and Split Instruments explains what is missing.
try:
    import torch
except ImportError:
    torch = None
if torch is not None:
    demucs_datas, demucs_binaries, demucs_hidden = collect_all("demucs")
    torch_datas, torch_binaries, torch_hidden = collect_all("torch")
    torchaudio_datas, torchaudio_binaries, torchaudio_hidden = collect_all("torchaudio")
    # The splitting models are not bundled: Meta published them with no licence, so the app downloads them from Meta's
    # own server the first time a track is split (owner, 9 Dec 2026: open source release).
    # The beat finder (Beat This!, MIT): its code, the small libraries it needs, and its trained model.
    for package in ("beat_this", "rotary_embedding_torch", "einops", "soxr"):
        package_datas, package_binaries, package_hidden = collect_all(package)
        demucs_datas += package_datas
        demucs_binaries += package_binaries
        demucs_hidden += package_hidden
    beat_model = Path(torch.hub.get_dir()) / "checkpoints" / "beat_this-final0.ckpt"
    if not beat_model.exists():
        raise SystemExit("The beat finder's model is missing: " + str(beat_model))
    demucs_datas.append((str(beat_model), "src/assets"))
    # Microsoft's C++ runtime, next to torch's own DLLs. torch loads them from torch\lib, where a fresh Windows
    # (no Visual C++ Redistributable) has none: splitting failed on the owner's clean Windows 10 laptop (19 Nov,
    # "Error loading ...torch\lib\shm.dll", the missing one was VCRUNTIME140_THREADS.dll). Microsoft allows
    # shipping these files with an app.
    if not MAC:
        system32 = Path(r"C:\Windows\System32")
        for runtime in ("vcruntime140.dll", "vcruntime140_1.dll", "vcruntime140_threads.dll", "msvcp140.dll",
                        "msvcp140_1.dll", "msvcp140_2.dll", "msvcp140_atomic_wait.dll", "msvcp140_codecvt_ids.dll"):
            if not (system32 / runtime).exists():
                raise SystemExit("Install the Visual C++ Redistributable before building: missing " + runtime)
            torch_binaries.append((str(system32 / runtime), "torch/lib"))
else:
    demucs_datas = demucs_binaries = demucs_hidden = []
    torch_datas = torch_binaries = torch_hidden = []
    torchaudio_datas = torchaudio_binaries = torchaudio_hidden = []

onnx_datas, onnx_binaries, onnx_hidden = collect_all("onnxruntime")
note_datas = [item for item in collect_data_files("basic_pitch") if item[0].endswith(".onnx") or "saved_models" not in item[0]]

hidden = (
    onnx_hidden + collect_submodules("basic_pitch") + demucs_hidden + torch_hidden + torchaudio_hidden
    + collect_submodules("librosa")
    + collect_submodules("soundfile")
    + collect_submodules("sounddevice")
    + ["scipy.signal", "scipy.ndimage", "scipy.optimize", "numpy"]
    # Take out the lead instruments: the study's scripts run as files (src/features/leads, bundled below), so
    # PyInstaller can't see what they import.
    + ["src.features.leads.step", "src.features.leads.recipes"]
)
# Bluetooth MIDI pedals on Windows (pedals._BluetoothMidi, 28 Nov 2026): Windows' own MIDI calls through winrt.
if not MAC:
    try:
        import winrt.windows.devices.midi
        hidden += collect_submodules("winrt")
    except ImportError:
        raise SystemExit("Bluetooth pedals need the winrt packages: pip install winrt-Windows.Devices.Midi "
                         "winrt-Windows.Devices.Enumeration winrt-Windows.Foundation winrt-Windows.Foundation.Collections "
                         "winrt-Windows.Storage.Streams")
# The Split window's helper (17 Dec 2026): the AI companies' own libraries, and the system password store for keys.
try:
    import anthropic, openai, keyring
    hidden += collect_submodules("keyring") + ["anthropic", "openai"]
except ImportError:
    raise SystemExit("The split helper needs: pip install anthropic openai keyring")
datas = collect_data_files("librosa") + note_datas + onnx_datas + demucs_datas + torch_datas + torchaudio_datas + [("src/assets/slowdreamer.ico", "src/assets"), ("src/assets/slowdreamer.png", "src/assets"), ("src/assets/guitar_notes.onnx", "src/assets"), ("src/assets/jazz_notes.onnx", "src/assets"), ("src/assets/jazz_notes2.onnx", "src/assets"), ("src/assets/silero_vad.onnx", "src/assets"), ("src/assets/Bravura.otf", "src/assets"), ("src/assets/Bravura-OFL.txt", "src/assets"), ("src/assets/drums/*.wav", "src/assets/drums"), ("src/features/leads/*.py", "src/features/leads"), ("THIRD_PARTY_NOTICES.md", ".")]

# Not librosa's compiled leftovers (__pycache__/*.nbc, *.nbi): they name the folders of the computer they were made on
# (owner, 30 Dec 2026: nothing published may show private details), and the built app doesn't use them.
datas = [(source, folder) for source, folder in datas if "__pycache__" not in str(source) and not str(source).endswith((".nbc", ".nbi"))]

# The day it was built, written by the builds. Nothing stops working after it (the two-week stop is gone).
if Path("src/build_date.txt").exists():
    datas.append(("src/build_date.txt", "src"))

# FFmpeg comes with the app (most computers do not have it), for video, conversion and export.
try:
    import imageio_ffmpeg
    datas += collect_data_files("imageio_ffmpeg")
    hidden_ffmpeg = ["imageio_ffmpeg"]
except ImportError:
    hidden_ffmpeg = []

block_cipher = None
a = Analysis(
    ["run.py"],
    pathex=[],
    binaries=onnx_binaries + demucs_binaries + torch_binaries + torchaudio_binaries,
    datas=datas,
    hiddenimports=hidden + hidden_ffmpeg,
    hookspath=[],
    runtime_hooks=[],
    excludes=["matplotlib", "tkinter", "PyQt6", "tensorflow", "coremltools", "tflite_runtime"],
    cipher=block_cipher,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="SlowDreamer",
    console=False,
    icon="src/assets/slowdreamer.png" if MAC else "src/assets/slowdreamer.ico",
)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, name="SlowDreamer")
if MAC:
    import re
    __version__ = re.search(r'"([^"]+)"', Path("src/version.py").read_text(encoding="utf-8")).group(1)
    media = ["mp3", "wav", "flac", "ogg", "m4a", "aac", "opus", "aiff", "aif", "mp4", "mkv", "mov", "webm", "avi", "m4v"]
    app = BUNDLE(
        coll,
        name="SlowDreamer.app",
        icon="src/assets/slowdreamer.png",
        bundle_identifier="com.slowdreamer.app",
        info_plist={
            "CFBundleName": "SlowDreamer",
            "CFBundleDisplayName": "SlowDreamer",
            "CFBundleShortVersionString": __version__,
            "CFBundleVersion": __version__,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "12.0",
            "CFBundleDocumentTypes": [{"CFBundleTypeName": "Audio and video", "CFBundleTypeRole": "Viewer",
                                       "CFBundleTypeExtensions": media}],
        },
    )
