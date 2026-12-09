# Planned changes

Suggestions agreed on but **not built yet**. Nothing here is built until it's confirmed.

## Microtonal and standard side by side (owner, 28 Nov 2026: "if you analyze in microtonal mode, also do a regular analysis and have an option to go back and forth")
- Now: Microtonal mode (the opening question's tick, or Advanced) opens the pitch-line view; the usual notes are found only if "Find the notes" was ticked too, and the Microtonal button is hidden in Advanced.
- Plan: ticking Microtonal mode always ticks Find the notes as well, so both analyses run (the pitch line is quick; the notes take their usual time).
- A two-way switch on the score's top row, "Standard | Microtonal", shown whenever there's a pitch line: one click goes between the quarter-tone line and the usual score, at the same place in the music, with the same selection.
- Exports follow the view showing (as now).
- **Microtonal later on (owner, 28 Nov: "should be a way to reanalyze as microtonal after you've already analyzed as well").** A track already analyzed the usual way gets a Microtonal analysis on request (Analyze menu and the score's switch), keeping its notes, beat and split; then the Standard | Microtonal switch goes between the two.
- **Smoother scrolling (owner, 28 Nov: "the microtonal analysis score scrolls pretty jumpily").** Likely cause: `PitchCanvas.set_playhead` (pitch_view.py) moves the view straight to each playhead reading, which arrives in uneven steps as the sound card's blocks play; the standard score glides between readings (`_glide`). Plan: the same smoothing for the pitch line, and check how long each picture takes to draw on a long recording.

## Very fast solos (owner, 23 Nov: "see if you can get 100% of the notes in those solos transcribed")
Checked on Countdown's first 8 solo bars (62 notes, sdtest t43/t43p; the owner's book p. 88): right pitch class 69% as now; slow-motion listening 66-69% (no help at 345 BPM); splitting first 66-69%; the single-line pitch follower 37-65%; **a more sensitive note finder (onset 0.15, frame 0.15) 76%** (missed 13 -> 4, but more false notes: chance 4 -> 7 of 62); that plus the pitch follower correcting semitone slips 77%.
- Proposal: an Analyze option "Very fast solo (more sensitive)" using the more sensitive settings, off by default, after checking it on slower music (Ask Me Now, GuitarSet, Shostakovich) so it isn't used where it only adds false notes.
- 100% isn't in reach with this note finder at 345 BPM (87 ms eighths); the remaining misses are the fastest runs.

## Recognise blues and rhythm changes (owner, 23 Nov: "slow dreamer should maybe recognize when tunes are blues or rhythm changes")
- Built-in charts for the usual forms: 12-bar blues (basic, jazz with ii-Vs, minor, Bird blues) and rhythm changes (32-bar AABA, with the common bridge), matched against the recording in all 12 keys the same way an iReal Pro chart is (`ireal.match`, both halves of each bar).
- When one clearly fits: "This looks like a B♭ blues (12 bars)" with an offer to show its chords and bar lines, as a loaded chart would; also the form length for the bars (every 12 or 32 bars).
- Check first on recordings with known forms (Bags and Trane, Countdown is not; Freddie Freeloader, Oleo-type tunes) so it doesn't call everything a blues: the 23 Nov chart test showed wrong charts can fit as well as right ones when chords are rough, so this needs the form's repeats (every chorus agreeing) rather than one pass.

## Standard notation: next refinements (owner, 20 Nov: "refining the notation ... rests, stems going in the right direction")
First pass built in 2.10.56 (rests, dots, ties, values from the beat, quantized or not). Still to do, a step at a time:
- **Two voices, more cases**: built for a note held under moving notes above it (2.10.56); a held note above moving ones (an inner line under a held melody) is still one voice.
- **Piano hands**: split by hand, not at middle C (the Shostakovich left hand sits just above it).
- **Beams**: break at rests where print does; beam 8ths across a half bar in 4/4 when the rhythm is plain.
- **Rests' height** when two voices share a staff.
- Compare with printed scores (Shostakovich Op. 87, the Improvisor's Canon charts) bar by bar, as the beat was checked.

## Phone version (owner, 17 Nov 2026): built as Android 0.8.1
Android, with the trained beat finder (owner's choices). Built 17 Nov 2026 and tried on the emulator; not yet on a real phone.
- **Beat:** the Windows trained beat finder (Beat This!) as ONNX, made smaller for the phone (owner, 17 Nov: "the smaller beat model... rock and jazz"): `android/app/src/main/assets/beat_this.onnx`, 42 MB, its middle layers 8-bit, the first and last sixth of its matrix layers full size. Against the full model on 2 minutes each: 100% the same beats on rock (Jagger), bluegrass (Tony Rice), Wes Montgomery, Sonny Rollins, Miles (Green Dolphin Street) and Black Thought; 98% on Koko, 95% on Countdown. (All 8-bit, 22 MB: Miles 78%.) It listens to the whole track and follows the tempo as it drifts (up to 4% a beat). `core/BeatThis.kt` ports the spectrogram, chunks, the Windows follower and beat 1, unit-tested against the Python. Black Thought clip: 95.5 BPM as on Windows, about 15 s for 2 minutes on the emulator.
- After Yes, it asks you to **tap beat 1**. **Loop 1, 2 or 4 bars** buttons. Waveform with beat lines and numbered bars; pinch to zoom (in to zoom out, out to zoom in); video zoom kept.
- **Left out of the screen:** notes, drums, export (the code is still there, unused). YouTube kept.
- The app is 99 MB (64-bit ARM phones and the emulator only).
- Still to do: try it on a real phone; a volume-graph view if wanted.
- **Desktop only (owner, 17 Nov):** the more unusual options stay on Windows and Mac, not the phones: Microtonal mode (Q3 to Q5: pitch line, quarter tones, speech, the note-high band), Hip hop mode, Score notes, Set instrument and transposing, lead sheets, splitting and notation generally. Don't plan them for Android or iPhone unless he asks.

## Split a part into named instruments, in the app (owner, 3 Dec 2026: "how will it know what to split when a new track is loaded?"; agreed to wait)
- **When to build:** not yet. Build a test version once the study gives one recording where the owner rates every instrument "good enough to practise with", and its method has stopped changing day to day (it changed three times on 3 Dec).
- **What it is:** the study's splitter (`SDBuild\sepstudy`: `ts_spots.py` learns each instrument from spots where it plays alone; `refine.py` "follow the notes" then tracks each lead line). It divides one part of the usual split (usually "other") into named instruments; everything still adds up to the part.
- **How the player tells it what to split:**
  1. The instruments named in Analyze or the mixer ("sax trumpet piano") say which part to divide and into what.
  2. A mixer button "Split this part further" asks for a spot where each instrument plays alone: click a moment on the waveform for the sax, then the trumpet, and so on (one or two each, a second or two long, placed like section markers, movable).
  3. The app suggests spots from the notes already found (likely solos) for the player to confirm or move; never guessed alone.
  4. It runs in the background with progress at the bottom right (X to stop), saved in the cache like splits; the new parts become mixer strips and staves.
- **Limits to say in the app:** it needs a short stretch where each instrument is heard alone; it is slow and needs a lot of memory (check free memory first and say so on a small laptop); marked as a test.
- **Desktop only** (as with splitting generally).

## Splitting: the main job from 20 Nov 2026 night (owner: "keep working non stop on Django splits as well as splitting all sorts of other recordings", "all week if necessary")
- Focus: Django, modern jazz with synths, jazz combos, guitar music, pop and rock. Clips only when they sound better than before.
- The laptop's graphics card (GTX 1650 Ti, 4 GB) is now used for the study (separate `SDBuild\gpuenv`); newer open models (RoFormer family) are tried too. Research-only models and data are for listening only, never shipped (owner: no legal trouble when selling).
- **Advanced splits as a downloadable plugin (owner's idea, 20 Nov):** the app stays as it is; an optional download adds the graphics-card engine and bigger models, used when present. Decide after hearing results.
- Disk: up to 50 GB for the study, deleted afterwards (tell him).

## Splitting study (19-20 Nov 2026): stopped then (owner: "these don't sound good")
- Tried offline, no proprietary code: a small mask model splitting Demucs' "Other" into guitar/piano/rest, a no-neural-network method (learned tone shapes, NMF), both combined; a Django-band model (violin / solo guitar / rhythm guitars / record noise, trained with 78-like sound); melody following for a solo line; a stereo split by where sounds sit between the speakers. Test-mix scores looked useful (+4 to +5 dB) but on real records the owner found every version too bleedy or bad-sounding (Honeysuckle Rose 1938, Hungaria, Bags & Trane stereo).
- Worth keeping in mind: the "cleaned bass" (following the double bass's one-note line on the usual bass part, sending strum thumps back to the guitars) needs no training; retraining Demucs itself would need a graphics card (about 100 s a training step on this laptop).
- Everything is in `%LOCALAPPDATA%\SDBuild\sepstudy` (data, sources*.json, train.py, combine_lib.py, stereo_split.py, django_real.py, models *.pt) and the clips in `Downloads\SlowDreamer split study`. More material can be added any time (add_talking.py, add_whole.py, add_intro.py).

## iReal Pro charts in the transcriptions (owner, 19 Nov 2026; later)
- Bring in an iReal Pro chart for the tune (its chords and form) and use it in the transcription: chord symbols from the chart instead of guessed ones, and the form to check the bars. Not started.

## Notes: fewer extra notes, more very fast notes (owner, 19 Nov 2026; while the split study runs, only if it doesn't slow it)
- Leave out extraneous notes and catch more very fast notes. Remember the owner's 15 Nov word: the note finding is going well, so any change is measured against the sheet-music checks first and shown before it goes in.

## Speaker calibration (owner, 19 Nov 2026; not built; desktop and phone)
- **In Settings.** So the beat clicks, taps, the score's playhead and the sound line up on every speaker, Bluetooth ones especially (they can be a fifth of a second late).
- **Microphone way:** the app plays a series of clicks at random moments through the speaker while listening on the microphone, and measures how late each arrives. The average is the speaker's delay, taken off from then on. Random timing so an echo or a steady beat can't fool it.
- **Tap way (no microphone):** clicks at 80 BPM; the player taps along on the space bar; after 10 clicks the average lateness is the delay. Less exact (the player's own timing), but works anywhere.
- **A list of speakers:** every speaker and output (laptop speakers, headphones, each Bluetooth speaker, phone and so on) keeps its own measured delay, used whenever it is the output. The list shows them all, each can be deleted or measured again.
- Today the app allows only for the delay the sound card reports (`engine.heard_seconds`), which misses most of a Bluetooth speaker's.
- On the phone: the microphone needs the user's permission once; Android reports Bluetooth delay poorly, so this matters most there.

## Languages (owner, 18 Nov 2026; dropped for now on 20 Nov: "Forget languages for now")
- **A language choice in Settings** for the app's text in all the standard languages. Today every word is written straight into the code in English (about 1,250 pieces of text, plus the Learning Mode tips), with no translation set up.
- Steps: mark every piece of text for translation (Qt's own system), add the language choice (following the computer's language at first), translate, then check that longer words (German, say) still fit on the buttons. Right-to-left languages (Arabic, Hebrew) mirror the whole window, so they need extra checking. Music words (downbeat, quantize, voicing) need a musician's eye in each language.
- The translations would be made by AI. They would be good but not perfect, so a native speaker should look over each language before it's sold. The help PDFs, CHANGES.md and the website would be separate jobs.
- Size: a few days' work for the setup and first languages. Every later change to the app's wording then needs translating too.
- **Languages (owner, 18 Nov):** the top 10 by speakers, plus Turkish, Arabic and the most common Indian languages. That is 20 besides English:
  - Top 10: Mandarin Chinese (simplified), Hindi, Spanish, Arabic, French, Bengali, Portuguese, Russian, Indonesian (plus English).
  - Turkish.
  - Indian (most spoken, 2011 census): Marathi, Telugu, Tamil, Gujarati, Urdu, Kannada, Odia, Malayalam, Punjabi (Hindi and Bengali are in the top 10).
  - Arabic and Urdu are right to left. The Indian scripts need their fonts present (Windows and Mac have them).
- **Both desktop and phone (owner, 18 Nov).** Android keeps its words in its own code too, so it needs the same marking (Android's strings files) and a language choice in its settings; the iPhone app gets them from the start.

## The 17 Nov 2026 list (owner's notes)

**Q1 to Q3 built in 2.10.34; Q4 (Speech) and Q5 (Note-high line) in 2.10.37** (Q3 as "Microtonal mode", with bar lines from the beat, none, or every N seconds, owner 17 Nov). Test recordings in Training Videos: bird sounds, Sallimli 3aleh, Faouzia, Mariah Carey melisma, Maddie Ashman; and Downloads\BLACK THOUGHT FREESTYLES ON FLEX (follow Vocals).

- **Q1. Set instrument (unsplit track):** right-click the score: "Set instrument…", a list with the most common at the top: piano, guitar, bass, then common woodwinds (flute, clarinet, alto sax, tenor sax, baritone sax, soprano sax), then common brass (trumpet, trombone, French horn), then the rest. It applies that instrument's limits to the score: its range, and how it's written (guitar: treble clef only, written an octave up; bass: bass clef, an octave up; and so on).
- **Q2. Transposing instruments, unsplit or split:** choosing a transposing instrument (here or for a split part) asks "Do you want this instrument transposed?" Yes / No. Yes lists that instrument's common keys (clarinet: B♭, A, E♭; trumpet: B♭, C, E♭, D; saxes: B♭ soprano, E♭ alto, B♭ tenor, E♭ baritone; French horn: F, E♭; and so on) and transposes only that instrument's part of the score, key signature included.
- **Q3. "Not music" notation mode:** transcribe speech, bird song, any sound: follow the fundamental (the pitch you hear) moment by moment and notate it. Also for microtonal music. Owner's idea for showing it: a much taller staff where every line and space is split into quarter tones, so very melismatic sounds can be seen. Agreed (17 Nov): draw the pitch as a continuous line over a tall staff with quarter-tone guide lines (glides and speech curves show as they are), with a choice to round it into notes with quarter-tone accidentals for microtonal music and export. Bird song sits far above the staff, so it would be written two octaves down (15mb) with a mark saying so. Test material from the owner (17 Nov): `Downloads\50 Iconic Bird Sounds.mp4` (5:41) and `Downloads\25 Iconic Bird Sounds.mp4` (2:14).
- **Q6. Real piano and drum samples for Score notes (owner, 18 Nov; desktop only; DRUMS DONE in 2.10.54 with Big Rusty Drums, piano still to do):** he asked for "play the tones" in the mixer: once notes are found (Black Thought, Hip hop, Microtonal, anything), play what's on the score as piano, and the drums on an open-source sampled drum kit. Score notes (2.10.36) already plays the score in the mixer, but on piano and drum sounds made from scratch. To do: swap in a real sampled piano (an open-licence grand, e.g. Salamander, trimmed to a few velocities so the app grows by tens of MB, not GB) and an open-licence sampled drum kit (kick, snare, hi-hat closed/open, toms, ride, crash); credit them in the app as their licences ask. Also make Microtonal mode's notes play (quarter tones, by bending the piano sample), and check Hip hop's syllables play. Maybe rename "Score notes" to "Play the tones".


## The 16 Nov 2026 list (owner's notes; letters are for talking about them)

**A to G built in 2.10.31** (check on the small laptop and the 15"). Still to do: H to N. **H (count in) and L (lead sheet) built in 2.10.33.**

**Fit on every screen**
- A. The status bar text is cut off at the right.
- B. The window is cut off at the right on a smaller laptop, and a bit on a 15". Everything should fit cleanly on any size of screen, graphics included.
- C. A window that isn't full screen can be made smaller; buttons that don't fit go to a second row.

**Waveform and loops**
- D. Put the waveform's + and - zoom buttons right next to the play button. No Fit button: - zooms out until the whole track shows.
- E. Near the end of a selection, the red play line makes the right selection marker hard to grab. The marker should win.
- F. A loop that fits on screen stays still; the waveform scrolls only when the loop is wider than the screen.
- G. "Snap to beat" on the main screen, where Fit was: dragging selects whole beats. Every 4 beats selected gets a red line, so a selection shows its bars as it grows.

**Practice**
- H. (built in 2.10.33) Count in, next to Trainer: a tick box, 1 or 2 bars, at the music's tempo. A partial bar (pickup) counts as one of the bars, and counting stops when the music starts. 2 bars: the first in half time ("one... two... one two three four").
- I. Retune: there is one (the question when a track is out of tune, and "Retune track to 440" in the score's Tuning menu). Make the target the player's choice (440 by default) there too.

**Sound**
- J. On the Windows 10 laptop, no sound over a Bluetooth speaker.
- K. Speaker latency calibrator: irregular clicks the app listens for through the microphone (irregular, so a long delay isn't mistaken for the next click), or tap along at 70 bpm; and a latency slider for a rough correction. Remember the latency for each speaker; when a new Bluetooth device is used, ask "Do you want to set the speaker latency?"

**Lead sheet**
- L. (built in 2.10.33) Right-click a selection (one time through a tune's melody, Green Dolphin Street, say): "Create lead sheet", the melody with chord symbols, then "Export as MusicXML?". Ask which instrument from the split is the melody; use all of them for the chords. Guess where the tune really starts and ends when the selection has half a bar to a bar extra at either end; optionally the user types how many bars the tune is.

**Non-music mode**
- M. A setting for watching movement, sports and so on in video: all the music features off. Waveform or a plain volume timeline, section markers for looping. Its focus: the cleanest possible slow motion, zoom and looping of the picture. Sharpening always on if it never glitches the video.

**Installing**
- N. Windows and Mac install as regular apps: in the Start menu, with a folder on the C drive (Windows); in Applications (Mac).

## Lower-powered computers: ideas (16 Nov 2026 overnight; not agreed yet)

Measured while a piece plays with video, waveform and score showing (Isfahan clip): the score's drawing is the biggest part (about 12 ms a picture, a quarter of one processor core), then the waveform (3 ms), then the sound itself (3 ms a block). 2.10.32 already took out the button rows re-laying themselves every frame.
- **P1. Score as a sliding picture:** draw the score once into a picture and slide it, drawing only the new music coming in at the edge. The biggest saving (most of that quarter of a core), but a big change to the score's drawing.
- **P2. Fewer score pictures on a slow computer:** when sound gaps are noticed (the app already lengthens the sound buffer then), draw the score 15 times a second instead of 30.
- **P3. Straight playback at 100% speed and no pitch change:** skip the speed/pitch processing altogether; less work for the sound on every computer.
- **P4. "Light" note finding:** an option to skip slow-motion listening on a slow computer: notes found in about half the time, about 30% fewer found.
- **P5. Smaller video copy:** offer to convert a 4K or 1080p video to 720p for playback on a weak laptop (the original stays for export).

## The 14 Nov 2026 list (owner's notes; beat first)

**Beat:** rebuilt in 2.10.0 (trained beat finder, taps correct whole stretches, Show beats overlay with Set downbeat and solid lines). Check by ear on real music with Play the beat: Koko, Memo, Peace, ballads. Android still uses the old tap-and-follow beat. Some tunes are heard at double or half the owner's reference (Catto 226 vs 116, Memo 83 vs 166, Peace 99 vs 49): taps at the wanted tempo switch the stretch.

**Note finding (asked 14 Nov), tested on GuitarSet (16 guitar recordings with every note known):**
- Built in 2.10.1: joining repeated notes only when they have no attack of their own (real notes shown 40% -> 65%, false 35% -> 33%).
- The "smart filter" (find notes again on low-passed, compressed and pitch-shifted copies; keep notes found in most): tested on the raw finder output: false notes 60% -> 55% (all 3 copies) while losing 5% of real notes, for 3-4 times the time. Not worth building as is. Removing notes that sit an octave or twelfth above a louder note: no gain either.
- What the remaining false notes are (raw output): repeats of a held note 22%, overtones 7%, other wrong pitches 5%, in silence 3%, a semitone off 2%, late 2%.
- Next ideas, not built: a "Show only clear notes" toggle using the attack check on every note (not only repeats), and a better note model (see the Note Finding Options PDF). Test on a band mix too (a two-guitar mix failed in the test script, not the app).
- Splitting one stem by timbre from two example notes (guitar and sax on "other"): possible for the notes (sort each note by how its sound compares with the two examples: attack, decay, overtone balance); splitting the sound itself is rougher. Not built or tested yet.

**Later (owner, 14 Nov):** export a drum loop in a standard form (quantized or as played) with dynamics, to share with other programs, such as the owner's own metronome and drum machine app. Likely MIDI (General MIDI drum notes, velocity = dynamics) and MusicXML with dynamics; ask which format that app reads.

**Built in 2.10.2 and 2.10.3:** score clicks, loops showing their neighbours, requantize a section, quantize one instrument, standard accidentals, deleting notes, settings per track, Drums button, side-by-side handle, Mixer arrow, scroll bar colour, the instruments question before every first split, analyzed tracks opening with their score, Analyze greyed out when all is done.

**Still to do from the 14 Nov list:**
- Smart filter: built in 2.10.4.
- Sorting a stem's notes into two instruments by sound (owner asked, 14 Nov): `src/features/timbre.py` is written but NOT in the app yet, as it isn't reliable. Tested on 6 GuitarSet guitars each mixed with a made-up wind instrument: the sound measurements tell them apart well (87-99% when the answer is known; how fast a note starts is the strongest clue), but sorting from one or three example notes was 90-96% right on some recordings and backwards on others (26-45%). Next: ask for several examples of each and check them on screen before sorting, or learn from the examples with a small classifier; test on a real guitar-and-sax recording.
- The Beat button: the owner asked whether it was meant to move into Analyze (11 Nov answer was to keep it). Ask.
- Splitting quality: Koko (old recording) drums not separated; UMMG piano apart from sax and trumpet (the 6-part split gives piano). Limits of the current models.

**Answered:** the name SlowDreamer next to "The Amazing Slow Downer".

## The 11 Nov 2026 list (organized; letters and numbers are for talking about them)

Order agreed 11 Nov: A (bugs) first, then B, then the rest.

**A. Bugs:** fixed in 2.9.4 (tab, drum clef, full score crash, side by side mixer, tall part staves, Staff options for parts, empty parts, Beat window). A6 is Windows itself: a file can't be dropped on a taskbar icon; hover until the window comes forward, then drop in it. A7 (Memo downbeat) is the beat slipping, which B fixes.

**B to K (the 11 Nov list):** all built in 2.9.4 to 2.9.7 and Android 0.7.0, except as below. Check by ear and eye:
- The beat follower on real music (Peace, Memo From Turner, ballads); the Trainer's curves; the drum staff's look; the Android tap box on a real phone.
- Done in 2.9.8: exports use per-selection quantize, key and time changes and bar lines off; old splits shrink to FLAC. Still left: the drum part's own MusicXML export and plain MIDI with bars keep one time signature throughout. Exports checked in MuseScore 4 (11 Nov): all open correctly.
- Next ideas: the ByteDance piano model for solo piano, and a single-line melody mode (see the Note Finding Options PDF).

## Next build (waiting for the owner to say "build it")

Still to check by ear and eye on 2.5.0: the staff's new printed look, the waveform while scrolling, tapping the downbeat, the Export menu's files in MuseScore, and the beat finder no longer waiting behind splitting.

### From the owner's testing, 10 Nov 2026

- Fast piano (Matrix, Chick Corea): the finder hears about 11 notes a second in the piano solo near 5:00 after held notes are joined, at any listening speed. Need a moment where notes are missing to compare; a third or quarter speed finds the most.
- "No way to get the notes back" after Hide: Show Notes and Tools > Show or Hide Notes work in testing; on a narrow window Show Notes can be in the More menu. Ask how it happened if it recurs.

### From the owner's testing, 9 Nov 2026: what's left

- Bass C for B on Peace: every low note's sound was checked and matched what was written (C 95%, B 100%). In keys of 6 or 7 flats B was written as C flat, which is now B natural. Need a moment in the track if it still happens.
- Check on real music: Listen Deeper, the instrument filter on Frankie Gavin, a staff per instrument while playing (watch for stutter with many staves), tab fingerings, tab in notation programs (MuseScore wasn't working here), the percussive split on dance tracks.
- Guitar note finder: decide if it stays. Studio-style guitar far better; on the Martin video 2.1 notes per chord against 1.6.

### Note finding: split parts and strummed chords (measured 8 Nov 2026, nothing changed yet)

- Decided 8 Nov: no pop-up to find notes again after a split. Measured against the sheets it gained almost nothing (Countdown 43 to 46 of 62, Ask Me Now 17 of 18 both ways), and near-silent parts invent notes.
- **Strummed guitar loses most of each chord** (1999 Martin D-45SS clip: about 1.6 notes per chord; a strum has 4 to 6). On made-up strums with known notes: slow-motion listening found 46% at a third speed, full speed 69%. On Countdown slow listening is better (43 vs 37 of 62), so it can't simply be turned off. Lower thresholds and keeping faint notes at strums (checked against the sound) didn't help: 71% found but only 48% right. It looks like the limit of the note model on dense strums: the next thing to try is a guitar-specific note model, or choosing the listening speed by how chordal the music is.

### From testing 2.6 (8 Nov 2026)

**Playback.** The constant stutter was the waveform being redrawn as one huge shape; fixed in 2.6.3 and confirmed smooth by the owner on Ah Leu Cha.
- Unsolved crashes: drums on Countdown (a native crash in the background process; fine when run alone in the built app), and setting the downbeat on After You've Gone (no Windows crash record, not reproduced yet). Crash logs are added in the unreleased code.

**Score**

**YouTube**
- Check on the real site: the X on YouTube's small pop-out player, after leaving full screen. The zoom layer no longer covers it (2.7.0), not yet tried on YouTube.
- Try the Timeline under the YouTube controls on real videos, and in full screen: it was tested with the page faked. The real shape now draws in as the video plays; check it on real videos. A full shape in advance would need downloading the audio, which is not allowed.

**Other**

### From testing 2.5 (7 Nov 2026)

- **Drums on a full mix:** other instruments still add false snare and bass drum hits; the drum part from Split Instruments is much cleaner. The foot hi-hat is inferred from where it falls (2 and 4 under a ride), not from its sound.
- **Check the bass tempo doubling on grooves:** the Tiny Desk concert's tunes came out at 207, 167 and 174 BPM. Checked 7 Nov: their bass measures exactly like jazz walking (walk 0.97 vs 0.90), so no safe stricter test exists yet; the owner can press ½. Need the real tempos to go further.

### Lead sheets to train melody and chords on (given 7 Nov 2026)
Heads only; the solos after them don't matter. The sheets may have mistakes and players vary.
- Bright Size Life (Metheny, 166 even eighths) - tune learning\Bright Size Life.mp4
- James (Metheny, 152 even eighths, melody + bass staff) - Downloads\James.mp4
- Duke Ellington's Sound of Love (Mingus, ballad, handwritten) - tune learning\Duke Ellington's Sound Of Love
- Ask Me Now (Monk, walking ballad; his note: played up an octave) - tune learning\Ask Me Now
- Actual Proof (Hancock, medium funk 130; lead sheet + bass sheet PDFs in Downloads) - an experiment only, don't break anything for it
- Countdown (Coltrane, Giant Steps; the sheet is his whole solo, 350 BPM, opens with 36 bars of drums). Recording not on the laptop yet. 350 is above the 330 limit for doubling a walking bass, so check the tempo when it arrives
- Also the Debussy, Ravel I and IV, and Bach chorale 55 photos from earlier
Tempo check done in 2.5.9 (all right). Chord symbols built in 2.6.0 from the owner's rules and checked against these charts: right in long stretches of James, Bright Size Life and Ask Me Now; weak on Sound of Love (dense ballad chords) and Cm vs C in Actual Proof. Real recordings outrank the rules. Melody checked note by note 7 Nov (sdtest t43, against chance): Ask Me Now B section 12 of 14 exact (+1 octave, +1 semitone; chance about 4). Countdown bars 1-8 (343 BPM): about 40 of 62 right note (written an octave above how the tenor sounds), 8 a semitone off (partly the blurry photo), 14 missed (chance about 4). Idea: listen to very fast passages slower still (a third speed) to catch more. Still to do: the other printed sheets.

### Separate every kind of instrument (asked 7 Nov 2026)

Split out all varieties of instruments, orchestral ones included, not just vocals, drums, bass and "other".
- **Beyond that:** models that pull out an instrument named in words ("violin", "flute", "trumpet"), or by a short example of its sound. These work but are rougher, and are much slower on a laptop. Check quality on the owner's examples before relying on them.

## Round 2 (reminder set for Thursday 5 Nov 2026)

1. **EQ menu** to turn frequency ranges up, down or off, live. It has both styles: about 10 graphic sliders with presets for quick use, plus a live frequency display where you drag across a range for precise cuts.
2. **Solo by stereo position, and remove centred vocals.** Needs the app to keep both channels, as it currently loads everything as mono. Vocal removal cancels what is identical in both channels above about 150 Hz, so bass and kick survive. Works best on studio mixes; mono recordings can't do it.

## Android

Built 6 Nov 2026 (Kotlin, one layout that adapts to phones and tablets): playback, speed, pitch, waveform, loops, trim, markers, video with zoom, notes, tuning, beat, drums, projects, export, YouTube, blocks, trial screen and licence. Each push publishes the APK as the android-test prerelease. Pricing decided: $10 for one platform, $15 for two.

**Still to test on a real phone:** sound and speed changes by ear, the note finder's speed, export, YouTube, and the trial screen. Checked so far only on the emulator and with automated tests.

**Not built:**
- **Instrument splitting:** Demucs would take roughly 15–40 minutes a song on a phone and 1–2 GB of memory, so it isn't practical.
- Screen-off playback and FLAC export are written (8 Nov 2026) and not yet tried on a real phone.
- **The speech filter** for notes: the model needs ONNX Runtime, about 30 MB more on the app for a filter that is off by default.
- **MP3 export:** Android has no MP3 encoder, so it would need a native library added; audio exports as M4A, WAV or FLAC.

**Still to decide:** how Google Play billing works alongside website sales, and Lemon Squeezy vs. Stripe Managed Payments (Lemon Squeezy is moving to Stripe). The APK is signed with a test key (`android/app/test-signing.keystore`); a private key is needed before selling.

## Mac and iPhone (decided 6 Nov 2026)

- **Mac:** first test build made 6 Nov 2026 (2.4.1). Still to do: the owner tries it on a real Mac; Intel Macs; signing once the Apple membership is approved.
- **Mac (original plan):** start now, in its own cloud session. Package the existing app for macOS and build it on GitHub's Mac computers only when the owner asks, as they use free build time about 10 times faster on a private project.
- **iPhone:** a rewrite like Android. Start once the Android version is settled, reusing its design.
- **Apple developer program ($99/year):** the owner will join. It's needed for testing on an iPhone (TestFlight) and to remove the Mac security warning.

## To finish before selling

- **REMINDER: take the 2-week expiry out of the final build.**
- Licences to settle: the Demucs model weights (instrument splitting) are described by some sources as MIT and by others as unclear or non-commercial, so confirm before selling. If the trained guitar note finder stays, credit GuitarSet (CC BY 4.0).
- Create the Lemon Squeezy store and product, add its links to the website, and set `SALES_LIVE = True` in `src/core/licensing.py`.
- Decide where the public download lives, because this GitHub repository is private.
- Buy a domain (such as slowdreamer.com), publish the website on Netlify, and link it from paulmcevoyguitars.
- Create a new Gmail address for updates and support, and add it to the website.
- Mailing list: use Lemon Squeezy's email tools, and point the website's signup form at the store's form address.
- Include the full licence texts in the release, and check `THIRD_PARTY_NOTICES.md` against the final build.
- The Mac app includes a GPL build of FFmpeg as a separate program: check its licence terms (notice and source offer) along with the others.
- Have a lawyer review `website/terms.html` and the licensing.
- Code signing, so the Windows warning goes away over time.

## Open improvements

- Drum detection is a first version: it can confuse snare and hi-hat.

## Later (ideas, not agreed yet)

- **"Correct splits" in the Splits menu** (owner, 15 Nov; not to build yet): redo a track's split with a different instrument list, e.g. to pick the six-part model when guitar or piano turn out to be there, or to try again when an instrument landed in the wrong part.


- **Train the beat finder on classical music** (owner, 15 Nov; later): recordings with free, changing tempos lined up against their scores, so it learns to follow the beat through rubato and tempo changes in different situations. Also to work out the meter and the beat better (where beat 1 is, 3/4 against 4/4 and so on). Needs recordings with matching scores, such as public-domain pieces with known performances. The owner will send more scores with recordings (15 Nov). Shostakovich Preludes and Fugues Op. 87 (all 24, with the score) are in `OneDrive\Desktop\Slow Dreamer\Training Videos\Shostakovich Preludes & Fugues Op  87`: the owner's example of fluid time to notate.
  - **Shostakovich Prelude No. 1 (3/4, chorale, 68 bars) against the score (15 Nov):** the found beats are right overall (203 beats for 204 written) and the notes are mostly the written ones (C4 E4 G4 C5 E5 for the first chord). Bars 1-12 are exact. What still differs: (1) the beat finder adds a beat at some held moments and drops one in some flowing melodic bars (they cancel by the end), so bar lines slip in places; its sense of beat 1 also leans to the long chord on beat 2 (it learned mostly from music in 4). (2) Choosing 3/4 regrouped a 4/4 count: fixed in 2.10.21 (16 to 28 bars in step). Letting the count restart more readily for 3/4 (cost 1e-4 instead of 1e-12) gave 37: not changed, as it also affects 4/4 jazz; test on more 3/4 pieces first. (3) Stray notes make bars look busier than written: notes of one chord heard up to a quarter second apart, a held note heard again, faint notes, a few overtones. Hiding faint notes and joining re-heard notes (notation only) took clean bars from 6% to 25%. (4) The left hand's chords just above middle C go on the treble staff; the printed score keeps them in the bass clef. Ideas: a "fit the beats between two downbeats I set to whole bars" correction (also the Debussy held bar), a notation option that writes a chord's notes as one chord and joins re-heard notes, and hand-based staff splitting for piano. Scripts: `%LOCALAPPDATA%\SDBuild\shos` (run.py, rhythm.py, shift.py, tryfix.py).
  - **Debussy Quartet, I, against the score (Guarneri Quartet 1987, first 3 pages, 39 bars; checked 15 Nov):** tempo right (score half = 63, so 126; found 130, the players run 126-138). Bars 1-12 exact: every beat and every bar line. In bar 12 the players hold back hard (about 3 s for a bar of 1.9 s, into the pp sixteenths); the app keeps the pulse going and counts about 3 beats that aren't there, then starts a new bar right at bar 13 (its "restart"), so the bar lines come back. From bar 13 to rehearsal 1 it's a beat out (bars 26-27 have their bar line on beat 2), and the hold before the pp at bar 28 adds one more beat, which happens to put it back in line: bars 28-35 exact. So: steady stretches are right; every hold or breath between phrases adds beats. Letting the tempo bend further didn't help (tried 4% to 12% a beat: the same beats): the network itself hears a pulse through the holds. Ideas: (1) let the player mark a held bar (two downbeats set: squeeze what's between into whole bars), (2) a score-following mode (line the recording up with a MusicXML score), (3) retrain on classical recordings with beat-annotated scores (ASAP etc.).
- **Better chord symbols** (owner, 15 Nov; later): chord finding is poor at the moment. Check it against lead sheets for tunes the owner knows, and look at better ways of hearing chords (bass and voicings over the whole beat, not just its notes). The owner will send jazz tunes with chord charts to compare against (15 Nov).
  - **Measuring set up (15 Nov, nothing in the app changed):** charts from *An Improvisor's Canon 0.09* (Downloads, 445 pages; chords are pictures, read by eye into `sdtest/charts/*.json`). `sdtest/chordscore.py` scores the app's chords against a chart half bar by half bar, finding where the head starts (intros) and the key (recordings in other keys) by itself; `chordexp.py` tries settings on all charts at once; `chorddiag.py` shows the notes heard in chosen bars. Charts so far: Bright Size Life (unusually many slash chords, owner), Bye-Ya, Stablemates; Fall (85 BPM, the app hears 122) and In a Sentimental Mood (A sections; app hears double time) are very hard recordings: shown but not counted (owner, 15 Nov). Actual Proof's recording is in too (chart has 5/4 and 3/4 bars: not charted yet).
  - **2.10.23 (15 Nov):** bar first, beat 3 only when clearly different: 36% -> 44% exactly right on six counted charts (Autumn Leaves, Bright Size Life, Bye-Ya, Green Dolphin Street, Miss Jones, Stablemates). A stronger say for the bass on beat 1 made it worse. Next: slash chords, extended chords (9ths, 13ths, alt), and the beat itself where bars are off.
  - **Where it stands:** about a third of half bars exactly right and a quarter close (same notes, other name: G6 for Em7). Tried: a bigger say for the bass, cheaper 9ths/11ths/13ths (a point or two either way), the right bar lines (hardly matters), the right tempo for Fall and Sentimental Mood, and chords measured from the sound instead of the found notes (worse: 20% right). Seen in the wrong bars: the root is often missed when the bass walks (C7♯5 read as Emaj7), slash chords (B♭/A, F/G) read as chords on the bass note, and tempo mistakes put the bars in the wrong place.
  - **Next ideas:** a trained chord-recognition model (needs a download; ask first), judging the root from the bass on beat 1 across the whole bar, and slash chords as a triad over a bass outside it. Note finding stays exactly as it is (owner, 15 Nov: "the note finding is going really good now. I don't want to mess that up at all").

- **Separate close instruments** such as the guitar and sax in "Ah Leu Cha" and the close instruments in "Honeysuckle Rose". Current models don't do this reliably. Fewer artifacts are also wanted, especially on drums. Worth watching newer models, and comparing Best quality on these two tracks. A non-AI "held vs plucked" split (attack, decay, vibrato) was tried 17 Nov and dropped by the owner: long notes came out, fast lines didn't.
- **Better instrument detection:** work out which instruments are actually playing, rather than always using the same four tracks.

- **Instrument splitting feedback ("Ah Leu Cha"):** it works with no error. Bass decent; drums good but with artifacts, the worst of the four; "vocals" came out empty on this instrumental; guitar and sax both landed in "other". Ideas: skip or label an empty track, and try the 6-part model (which adds guitar and piano) or a higher-quality model.

- **Instrument splitting for all kinds of music, with a mute/solo mixer.** Today's model gives vocals, drums, bass and "other", and is tuned for pop/rock, so strings, winds and brass all land in "other". A 6-part version adds guitar and piano. The mixer would process each part once and mix them live, so mute and solo are instant and stay in sync with speed, pitch and loops.
- **Sharpen button for YouTube videos,** using the browser's image filter.

## Chords across a tune's repeats (owner, 15 Nov; tried overnight, not built)
- Idea: jazz tunes repeat the form, so each chorus's chords can help judge the others.
- Tried: finding the form length, then naming each half bar from its own notes plus the same spot in the other choruses (sdtest chordrep.py). Against the charts: Stablemates 29% -> 43%, Bye-Ya 50% -> 56%, Autumn Leaves 52% -> 56%, but Bright Size Life 52% -> 48% and Miss Jones unchanged. The form length was sometimes guessed wrong (Bright Size Life 64 instead of 32); giving the right length didn't help much more.
- Next idea: take the head (melody) choruses as the guide and only correct a later chorus where it clearly disagrees, rather than pooling everything; and let you type the form length.
