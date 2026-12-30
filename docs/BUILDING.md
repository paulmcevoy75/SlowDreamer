# Running and building SlowDreamer

For people who want to work on the code. To just use the app, see the [main page](../README.md).

You need Windows 10 or later (or a Mac with an Apple chip) and 64-bit Python 3.11. FFmpeg comes with the built app; running from source needs it on `PATH` (or `pip install imageio-ffmpeg`).

## Install and run from source

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
pip install --no-deps basic-pitch
python run.py
```

If PowerShell blocks activation, run `.\.venv\Scripts\python.exe` directly instead.

## Notes and splitting

Note finding uses Basic Pitch and SlowDreamer's own models in `src/assets`. Splitting needs Demucs:

```powershell
pip install demucs
```

Its models aren't in this repository or in the built app: the app downloads them from Meta the first time they're needed. Splitting uses a graphics card when PyTorch supports it, and the processor otherwise.

## Build a Windows application

```powershell
pip install pyinstaller demucs anthropic openai keyring
pyinstaller build.spec
```

The application bundle is written to `dist/SlowDreamer/`. For the full list of what the released apps are built with, see `.github/workflows`.

## Mac

`.github/workflows/build-mac.yml` builds the Mac app on GitHub when it's run by hand.

## The other versions

- `web/`: the browser version. See [its notes](../web/README.md).
- `android/`: the Android app, not released yet. Build it with `./gradlew assembleDebug` in that folder.
