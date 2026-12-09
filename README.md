# SlowDreamer

SlowDreamer is a Windows and Mac desktop tool for slowing down audio, adjusting pitch, marking passages, and practicing video clips. It includes optional note detection and stem separation features.

## Features

- Speed (10–190%) and pitch change instantly while playing; slowing down keeps the pitch. The toolbar slider moves in 5% steps and clicking its handle resets it. Once a tempo is set, it becomes a BPM control
- One **Open** command for any audio or video file; drag files or a folder onto a window. Audio-only "videos" close the video area and show any album cover. Videos Windows can't show get a playable copy automatically
- Waveform: double-click to play from a point, drag to make a loop, drag its middle to slide it, drag its edges to resize. Scrub like a video editor (Shift for fine control; Left/Right step a frame). The mouse wheel zooms around the time marker or loop, and the marker can stay centred while the waveform scrolls
- **Trim** → move the handles → **Commit Trim** → **Untrim**
- Section markers: **S** adds one (both loop ends if a loop is selected), drag to move, right-click to delete
- Video zoom: left drag selects any shape, right drag moves, the wheel zooms, Ctrl+Z / Ctrl+Y step through zooms, Esc or X leave. Sharpening runs on the graphics card. Pop out the video, or use Side by Side view
- **Note finder**: works in the background from what's about to play, saves results for a month, follows pitch changes, with optional filters (off by default). See notes falling onto a piano or on a scrolling grand staff, in a panel that docks or floats. The staff suggests a key signature, writes chord symbols above it, and offers a choice of note shapes; drag on it to loop. **Tuning** works out what A the recording uses, and can mark notes far from the 12 pitches. A full score lays the split instruments out together to view and print. Export the notes as MusicXML (for MuseScore, Finale, Sibelius or Guitar Pro), MIDI or a printable PDF, or send them to a live MIDI output
- **Beat**: detect or tap the tempo, follow playing that speeds up or slows down, set time signature and downbeat, see bar lines, quantize the staff. A recording of several tunes can give each its own tempo and bar lines, from long pauses it finds or section markers you add
- **Drums**: hits by instrument, exported as MIDI, MusicXML or text tab, for a loop or the whole performance
- **Projects**: the Project box on the top row switches, adds, organizes and deletes; tracks are in a drop-down beside it; saved automatically
- **Export** the selection or trimmed part, looped any number of times without gaps, at the current speed and pitch, with the video zoom
- **YouTube** window: browse, slow down, loop, zoom into the picture, and go full screen with the controls showing
- **Blocks**: block streaming, the note finder or the rhythm finder for minutes, hours, days or weeks, with no early exit
- **Split Instruments** into vocals, drums, bass and other (Demucs; included in the Windows build), with a progress percentage and a way to stop, then play them in the app with a fader, mute and solo for each, or save them as files. A finished split stays in the cache, so a track isn't split twice. The Best quality option downloads a larger model the first time

## Android (test build)

Each push to `main` also builds the Android app and publishes it as the **android-test** prerelease. On the phone, download `SlowDreamer-android-test.apk` and open it; Android may ask you to allow installs from your browser. New builds install over the old one and keep your projects. It follows the Windows layout (the ☰ menu, Project box, tools and panels) and has its features except instrument splitting, the speech filter and playing in the background.

## Requirements

- Windows 10 or later
- Python 3.11 (64-bit recommended)
- A working audio output device
- FFmpeg comes with the built app; running from source needs it on `PATH` (or `pip install imageio-ffmpeg`)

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

## Optional AI features

Note detection works in the Windows build using SlowDreamer’s built-in pitch estimate. For more accurate polyphonic note detection, install Basic Pitch when running from source. Stem separation requires Demucs when running from source. The GitHub Windows build includes the CPU version and model weights; separation may take several minutes:

```powershell
pip install demucs
```

These packages can install large machine-learning dependencies. Demucs uses a GPU when a supported CUDA setup is available and otherwise runs on the CPU.

## Build a Windows application

```powershell
pip install pyinstaller
pyinstaller build.spec
```

The application bundle is written to `dist/SlowDreamer/`. The GitHub Actions workflow also builds a Windows bundle when run manually or when a version tag such as `v1.0.0` is pushed.

## Download the Windows app

The Windows app is built on request and published as the **SlowDreamer (latest build)** release on the repository's Releases page. Download `SlowDreamer-<version>-win64.zip`, unzip it, and run `SlowDreamer.exe` inside the `SlowDreamer` folder. Pushing a version tag such as `v1.0.0` also publishes a permanent release for that version:

```powershell
git tag v1.0.0
git push origin v1.0.0
```

## Mac

A test build for Macs with Apple chips is made on request and published as the **mac-test** release (`SlowDreamer-<version>-mac.dmg`). It isn't signed by Apple yet, so the first time, Control-click the app and choose Open.

## Known limitations

- Video slow playback depends on the media codec and may look less smooth at very low speeds.
- YouTube videos stream in YouTube's own player, so pitch shifting, the waveform, note detection and exports only work on files on your computer.
- Instrument splitting is tuned for pop/rock: strings, winds and brass all land in the "other" file.
- Supported media formats depend on the installed audio libraries and Qt multimedia codecs.

## License

Copyright (c) 2026 Paul McEvoy.

SlowDreamer is free software: you can redistribute it and/or modify it under the terms of the GNU General Public
License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later
version. It is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied
warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See [LICENSE](LICENSE) for the full terms, and
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for the parts made by others and their own licences.

The instrument splitting models (Demucs, by Meta) are not part of SlowDreamer: the app downloads them from Meta's
server the first time a track is split.