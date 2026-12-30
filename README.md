# SlowDreamer

**Learn music by ear, from the recordings you love.** SlowDreamer slows a song or video down without changing its pitch, loops the hard part, and helps you see what's being played. It's free, with nothing to unlock and no account.

![SlowDreamer with a loop on the waveform and the notes it found on the staff](docs/images/score.png)

## Get it

| | |
|---|---|
| **Windows** 10 or 11 | [Download the installer](https://github.com/paulmcevoy75/SlowDreamer/releases/latest/download/SlowDreamer-Windows-Setup.exe) |
| **Mac** with an Apple chip (M1 or newer), macOS 12 or later | [Download for Mac](https://github.com/paulmcevoy75/SlowDreamer/releases/latest/download/SlowDreamer-Mac.dmg) |
| **Nothing to install** | [Use it in your browser](https://slowdreamer.pages.dev) (Chrome or Edge work best). It has most of the practice tools, and your songs stay on your computer. |

The downloads are large (500 to 800 MB) because everything the app needs comes with it.

**The first time you open it**, your computer may warn you, because the app isn't signed with Microsoft or Apple yet:

- **Windows** ("Windows protected your PC"): click **More info**, then **Run anyway**.
- **Mac**: drag SlowDreamer to Applications, then Control-click it and choose **Open**. If it's still blocked, go to System Settings → Privacy & Security and choose **Open Anyway**.

## Your first five minutes

1. **Open a song.** Drag an audio or video file onto the window. The Analyze window opens beside it; close it if you just want to play along.
2. **Slow it down.** Move the speed slider. The pitch stays where it was.
3. **Loop a phrase.** Drag across the waveform. Drag the middle of the loop to slide it along, or its edges to resize it.
4. **See the notes.** Click **Analyze**, tick the beat and the notes, and press **Start the ticked sections**.
5. **Work it up to speed.** Click **Trainer**, set a starting tempo and a target, and play along as it speeds up.

Your loops, markers and notes are saved as you go.

## What it can do

### Practice
- Any speed from 10% to 190%, and any key, changed while the music plays
- The Trainer raises the tempo a little on each repeat, or takes a phrase through all 12 keys
- Metronome, count-in, section markers and foot pedal support
- Zoom in on a video to watch the player's hands, and step through it frame by frame

![The Trainer, with a plan for keys on the left and a rising tempo on the right](docs/images/trainer.png)

### Hear one instrument at a time
- Split a recording into vocals, drums, bass and the rest, each with its own volume, mute and solo; guitar and piano can be split out too
- Make a backing track by taking out the soloists
- Special splits made for Django Reinhardt's records

![A split recording, with a fader for each instrument](docs/images/mixer.png)

### See what's being played
- Notes on a staff or falling onto a piano, with chord names, bar lines and guitar tab
- Tempo and beat finding that follows players who speed up and slow down
- Works with iReal Pro charts
- Save the notes as a PDF, as MIDI, or as MusicXML for MuseScore, Sibelius, Finale or Guitar Pro

![The Analyze window, with the beat and notes done](docs/images/analyze.png)

### Take it with you
- Export a loop or a whole song at the speed and key you chose, repeated as often as you like, as MP3, WAV, FLAC, M4A or MP4 video

## What to expect

- **The notes are a head start, not a finished transcription.** Clear, slower music comes out best. Fast solos and full bands have wrong and missing notes, so trust your ears.
- **Splitting works best on pop and rock.** Horns and strings usually land together in "Other", and a little of one instrument can leak into another.
- **Splitting takes time.** Expect several minutes for a song on many computers. The first split needs the internet, to download the splitter from Meta (about 80 MB; the best quality one is larger).
- **YouTube videos** can be slowed down and looped, but notes, splitting, key changes and export need a file on your computer.

## Questions

**Is it really free?** Yes, for good. It's open source, so anyone can also read, change and share the code.

**Does my music get uploaded?** No. Playing, finding notes and splitting all happen on your computer. The one exception is optional: if you connect the AI helper with your own key, it contacts the AI company you chose. The Windows and Mac apps also ask GitHub once a day whether there's a newer version, without sending anything about you (Settings → Behaviors turns that off).

**Is there a phone app?** Not yet. An Android version is being worked on.

**How do I update?** Download the newest version and install it over the old one. Your projects are kept.

**What do all the buttons do?** Turn on Help → Learning Mode, then hold the mouse over anything to see what it does. Help → Keyboard Shortcuts lists the keys; the main ones are Space to play or pause, S to add a marker, and Ctrl+T to trim.

## Something wrong, or an idea?

[Tell us here](https://github.com/paulmcevoy75/SlowDreamer/issues/new/choose). You need a free GitHub account, and what you write is public.

What's new in each version is in the [version history](CHANGES.md).

## For developers

Python and PySide6. See [how to run and build it](docs/BUILDING.md).

## License

Copyright (c) 2026 Paul McEvoy.

SlowDreamer is free software: you can redistribute it and/or modify it under the terms of the GNU General Public
License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later
version. It is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied
warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See [LICENSE](LICENSE) for the full terms, and
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for the parts made by others and their own licences.

The instrument splitting models (Demucs, by Meta) are not part of SlowDreamer: the app downloads them from Meta's
server the first time a track is split.
