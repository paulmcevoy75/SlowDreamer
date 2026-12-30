# SlowDreamer version history

Newest first. This file goes in every zip shared with testers.

## 2.10.93 (30 December 2026)
- **Export the whole track without selecting anything.** File > Export > Whole track is new, and "Selection" with nothing selected now asks "Export the whole track?" (or the trimmed part, if the track is trimmed).
- **The exported file is what you hear.** Besides the mixer's levels, mutes and solos, it now has the synth when it's playing, the Original turned down or off, and the click when it's on (untick "Include the click" to leave it out).
- Exporting a long track with the mixer's sound uses much less memory.
- If SlowDreamer crashes or is force-closed, its background helpers now close too. Before, they could stay on and use 1 GB or more each.
- **A note when there's a newer version.** SlowDreamer asks GitHub once a day and shows a small card in a quiet moment, never over music. It only opens the download page. Settings > Behaviors turns it off.

## 2.10.92 (27 December 2026)
- **Support SlowDreamer** (Help menu): SlowDreamer is free, and you can leave a tip through PayPal in your browser. After a few days of use, a small card in the corner may mention it once something has finished, such as an export; never while music plays. "Maybe later" waits about two months, and "Don't ask again" stops it for good.
- Android 0.8.3 (not released yet): it no longer stops working two weeks after it was made. Windows and Mac have had no such stop since 2.10.88.

## 2.10.91 (26 December 2026)
- The Analyze, Split and Django windows stay open beside the song: select on the waveform, play and loop while they're open.
- One "Analyze and Split" menu instead of two, and its window opens with each track (untick "Show this when a track opens" to stop that). It replaces the opening question; closing it analyzes nothing.
- Backing track: only the horns that solo on the record are listed. Remove takes one off, Add another horn puts one on.

## 2.10.90 (23 December 2026)
- **New: one Analyze window for everything.** The Analyze button (and the new **Analyze** menu at the top) opens one window with a section each for the beat, the notes, splitting, the drums, the special modes and the AI helper. Each section says what it does and whether it's done, still working or not yet started, and has its own buttons.
- **All four note finders side by side** (Standard, Guitar, Jazz, Horn) in the Notes section: see which ones are already found for this song, switch between them, or delete one's notes.
- The Split section has the three plain choices (separate the instruments, make a backing track, pull out the rhythm), plus split again at best quality, the mixer and saving the parts.
- Tick the sections you want and press **Start** to run them in order, for the whole track, a section first, or only a section.
- Each item in the Analyze menu opens the window at its own section. The old menu items still work.
- **New: a Django menu** with splits made for Django Reinhardt's records: Django's solo alone, the violin (or clarinet) solo alone, the backing track without them, and the rhythm guitars alone. Say where the solos are; the first takes about 20 to 30 minutes, then the others are ready at once. Django's solo gets an extra clean-up that turns the rhythm guitar and bass right down (the "D" version from Dinette), and his solo becomes the selection, so Play and Export give just the solo. Also in the Analyze window's Split section.
- **Export says how long the file will be**, worked out from the number of repeats and the speed, and updates as you change them.
- **Export asks the format:** MP4 video, MP3, WAV, FLAC or M4A. A video can be saved as MP3 (just its sound). Your last choice is remembered.

## 2.10.89 (17 December 2026)
- **Foot pedal:** reconnecting a Bluetooth pedal and pressing it could close the app. Fixed.
- **New: Select full measures** (under Snap to beat). A drag selects whole bars counted from the beat it starts on: start on beat 2 and drag into beat 3, and it runs to beat 2 of the next bar. Works in any time signature, on the score and the waveform.
- Whole-bar selections on the score now fill from bar line to bar line, with no white sliver.
- Dragging the edge of a score selection no longer races off: the score holds still while you drag, and past the edge it moves one bar at a time at a steady pace.
- After a split, the first score stays on screen until every instrument's notes are found; then the split score takes over in one go.
- **New: right-click an instrument's staff > Notation options (that instrument).** Its clef, written an octave up or not, and for guitars and basses its own tab, without changing the other instruments.
- **Trainer:** tempos show decimals when the steps are smaller than a whole beat (100.5), and "Faster by" can be a half or a tenth of a beat.
- **New: right-click the score > Place first bar of iReal Pro chart here.** Puts the first bar of the chart's form (not the pickup) on that bar.
- **New: one Split window.** Splits > Split Instruments (and Take Out the Lead Instruments, and the mixer's Split button) open one window with three plain choices: Separate the instruments, Make a backing track, Pull out the rhythm. Each says what it does and roughly how long it takes, with Quick or Best quality and "Do my selection first".
- **New: the helper**, on the right of the Split window. Type what you want to hear ("take out the sax but keep the piano solo at 2:10") and it fills in the choices for you to check before pressing Start. It can also set parts to start muted and stretches where the untouched recording plays. It uses an AI you choose (Claude, ChatGPT or DeepSeek) with your own key from that company: press Set up, choose the AI, paste the key, and choose the cheaper model (the default, plenty for this) or the best one. The key is kept in Windows' own password store. Only your words and the track's name, length, tempo and section times are sent; never the sound. The splitting itself still runs on your computer.

## 2.10.88 (9 December 2026): open source
- **SlowDreamer is now free and open source**, under the GNU General Public License v3. The code is on GitHub.
- The trial screen, the purchase code and the 14-day limit on test versions are gone.
- The instrument splitting models are no longer included in the download. The first split downloads them once from Meta's server (about 80 MB; more for Best quality). Without an internet connection, splitting says so plainly.

## 2.10.87 (9 December 2026, beta)
- **New: keep the lead instruments in chosen stretches.** After Take Out the Lead Instruments, select a stretch (the tune's melody, say), right-click it and choose **Keep the lead instruments here**. That stretch plays the untouched recording, leads and all, and the rest plays the backing track. Kept stretches show as a green bar along the bottom of the waveform; right-click one and choose **Take the lead instruments out here again** to undo it. The Splits menu has both too, plus Take Out Every Kept Stretch. Nothing is split again, so it's instant, and it works at any speed, pitch or loop. The change at each edge is a short crossfade. Kept stretches are saved with the track. It works with any split, not only lead instruments.
- When the lead instrument parts open, the leads start muted, so you hear the backing track straight away.
- **Export can now use the mixer's sound.** While split parts are playing, Export has a tick, "Use the mixer's sound": it exports the parts as you hear them (muted parts left out), with the untouched recording in the kept stretches. Before, Export always used the untouched recording.

## 2.10.86 (9 December 2026, beta)
- **New: Splits > Take Out the Lead Instruments (backing track).** Takes the soloists out of a split, so you can play along with the band. Two kinds of band:
  - **A guitar and violin band** (Hot Club, Django Reinhardt): the lead guitar comes out well; some violin is left in the violin solos, mostly high notes. Parts: Rhythm guitars, Lead guitar, Violin, Bass, Drums.
  - **Horns with piano, bass and drums** (Miles Davis, Tenor Madness): one or two horns come out with parts of their own; the piano part has some horn left in it, so it's meant to be heard with the bass and drums. Parts: Piano (backing), each horn, Bass, Drums.
  Say where each instrument solos: type the times (0:18-1:40, 2:55-3:16) or select a solo on the waveform and press Add the selection. Then mute the lead parts in the mixer. It takes about 20 to 30 minutes for a three-minute tune, in the background, with progress and an X to stop it at the bottom right. The track is split first if it hasn't been. A finished backing track is kept: asking again with the same times plays it at once. Where the soloists play the tune together, they stay in. Tested on 1930s Hot Club records and two Miles Davis recordings.

## 2.10.85 (8 December 2026, beta)
- **Bluetooth speakers no longer flip into phone-call mode.** When Windows changed speaker, SlowDreamer restarted its sound system, which touches every device, a Bluetooth speaker's microphone included. That put the speaker into "Hands-Free" (phone-call) mode, Windows reported a new speaker, and SlowDreamer restarted again, about once a second: sound rushed, paused and clicked in every program while SlowDreamer was open. Now SlowDreamer waits until Windows has finished changing, never follows or plays into a Hands-Free output, does nothing when Windows goes back to the speaker already in use, and moves at most once every 10 seconds.
- **No more crash when the speaker disappears.** If the speaker vanished, closing SlowDreamer's sound could fail and leave it running while the sound system restarted underneath it. Every player (songs and the metronome) now closes properly first.
- **The song plays from memory.** The song and its split parts were read from the disk while playing, so when the computer was short of memory (a split running) the sound waited for the disk. Now they are copied into memory when there's room.
- **A longer sound buffer from the start on two-core computers**, such as a 2015 laptop.

## 2.10.84 (8 December 2026, beta)
- **No more "Application Error" when Windows restarts or shuts down with SlowDreamer open.** 2.10.83 fixed this only partly: when Windows itself asked SlowDreamer to close, it still crashed while closing its windows. Now, once Windows says it is restarting, SlowDreamer saves every song, stops the sound and leaves straight away. Tested by sending SlowDreamer the same messages Windows sends at a restart, with a song playing.

## 2.10.83 (5 December 2026, beta)
- **The mixer's instrument names no longer change when you scroll.** Scrolling the mouse wheel over a split part's name box renamed the part, so Ah-Leu-Cha showed "Violin" four times (the first name in the list). Now the wheel never renames a part.
- **Split parts are called Drums, Bass and Other until you name them.** A song whose parts were all renamed the same (Violin four times) opens with those names again, and right-clicking the mixer has **Reset Instrument Names**.
- **No more clicking while SlowDreamer is open.** Every 4 seconds SlowDreamer asked Windows which speaker was playing (since 2.10.57). On a slower laptop that made the sound click, in SlowDreamer and in other programs like VLC. Now Windows tells SlowDreamer when the speaker changes, so it still follows you onto Bluetooth but never asks in between.
- **No volume dip when you make a selection while playing.** Jumping to the selection briefly dropped the volume by about 5 dB, often with a small click, and loops dipped a little each time round. The sound now carries straight on into the new place.
- **No more "Application Error" when SlowDreamer closes.** With a song open, SlowDreamer didn't let Windows close it at a restart or shutdown, so Windows forced it shut while the sound was still running. It now saves every song, stops the sound and closes cleanly, and it no longer crashes on its way out after a normal close.

## 2.10.82 (4 December 2026, beta)
- **The pitch box moves in half steps, with no decimals.** -7.5 put every note between two notes, so it sounded out of tune. Use the Cents box to tune in between. A song saved at a .5 opens at the nearest half step plus 50 cents, so it sounds the same.
- **Chart key… (Notation options, next to Relocate and Delete):** choose the key the recording is in, and the iReal Pro chart moves there. The Pitch box then moves it with the music, so a recording in B♭ minor pitched up 4 half steps shows a D minor chart in D minor. Relocating keeps the key you chose.
- **Trainer: Metronome** is at the bottom of the box between the graphs. One click pauses the track and starts the metronome at the tempo that was playing, wherever you are on the graph. It stays at that tempo unless you change it. Click outside the metronome and it closes, and the track (or the exercise) carries on.

## 2.10.81 (3 December 2026, beta)
- **Each song opens the way it was closed:** the score, the piano roll or Microtonal mode (with its Notes, Speech and Note-high line choices). Opening a new song no longer picks up the last song's Microtonal mode.
- **Placing an iReal Pro chart by hand:** a plain click on the first bar (score or waveform) now picks it, instead of playing that beat. The pointer is a cross while it waits; Esc stops.
- **iReal Pro charts and the chord boxes reach every instrument's staff:** on a split track, ticking SlowDreamer chords / iReal Pro chords now changes the instruments' staves too, and the chart's chords show there.
- **Bass:** setting the score (or a split part) as Bass guitar or Double bass turns on Hide octave doubling and Leave out unlikely notes. A split bass part is one note at a time.
- **Speed slider:** the black 100% line is drawn exactly under the handle's middle.

## 2.10.80 (2 December 2026, beta)
- **iReal Pro charts wait for every note:** a chart is no longer offered or lined up while notes are still being found. It is lined up once they are all in.
- **When no place clearly fits, you show where it starts:** the box says "Couldn't find where ... starts" and asks you to right-click the first bar of the progression, on the score or the waveform. The chart goes there, in the key that fits best. "Use the best guess" and "Don't place it" are still there.
- **Notation options has Relocate iReal Pro chart** (then right-click the first bar) **and Delete iReal Pro chart** (it asks first).
- **Microtonal and Speech fit the window:** the staff shrinks to the room there is, and draws only the range the voice or instrument uses (both staves always whole), so it shows on a 13-inch laptop. It never gets bigger than before.
- **Treble only and Bass only work in Microtonal and Speech:** one staff, instead of always both.
- Checked: playback after all analysis keeps an even speed with no gaps, the same as 2.10.78 (the jumpy playback on the small laptop happened with other audio too).

## 2.10.79 (1 December 2026, beta)
- **Shift+click on the score always grows the selection**, even when it lands on a note head while paused. Before, that picked the note and ended the selection. With red notes picked and no selection, Shift+click adds a note, as Ctrl+click does.
- **Section markers can be dragged on the score**, in the band along the top, as on the waveform. A selection edge on the marker moves with it. A click on a marker without dragging loops its section.
- **The very beginning can be looped:** when the music starts before the first beat found (a pickup), beats are added back to the first sound, up to a bar of them, so you can select from the start. Bar 1 stays where it was. Tracks get this when their beat is found again.
- **Switch between note finders:** buttons along the bottom left (Standard, Guitar, Jazz, Horn (test)), the one shown pressed (hidden while the Trainer is open). Choosing another finder keeps the notes on the score until it is done, then a box says "The Jazz finder is completed" and OK shows its notes. A finder that has already done this track switches at once. Each finder with notes has an X that deletes them (it asks first). A split waits while the new finder works.
- **The new jazz note finder is now the Horn finder (test):** it hears horn solos well but misses guitar (on Kurt Rosenwinkel's "Peace" it wrote almost nothing). Use Jazz or Guitar for a guitar solo.
- **Note finder in the Analyze boxes:** the opening box and the Analyze button both have a "Note finder" choice.
- **Treble only / Bass only reaches soloed parts:** a split part shown by Solo or Unmute takes the one clef chosen in Staff options (unless its own mixer strip has a single clef), and choosing the clef that's already showing applies it again. Before, a soloed "Other" could keep the bass clef.
- **SELECTION_RULES.md:** how selecting works on the score and the waveform, with the questions where the two disagree.

## 2.10.78 (30 November 2026, beta)
- **Foot pedal buttons in your order:** Play / Pause, Restart from beginning, Hold this, Stop (Tools > Foot Pedals). Pedals already set keep working.
- **Play / Pause pedal with the Trainer open and stopped:** starts the training, as the Play button does. Pressed again it pauses.

## 2.10.77 (29 November 2026, beta)
- **Trainer controls fixed** (on screen and with a pedal):
  - **Click the curve (or a key) while paused, then Resume:** it plays that tempo from the start of the selection. Before, the clicked step could be skipped.
  - **Stopped or finished, click the curve, then Play or Resume:** the training starts at that tempo. Before, Resume just played the track without the training, and after a finished practice Play went back to the beginning.
  - **The track playing but not training yet** (a selection just made): a click on the curve starts the training there.
  - **The tempo you hear is always the one lit on the curve.** Paused or resumed some other way (Space, the main window, a pedal), the Trainer could lose track and stop changing the tempo while the curve moved on.
  - The Resume pedal does exactly what the Trainer's Pause / Resume button does.
- Checked with a new test of every combination: Play, Pause, Resume, Restart, Stop, Hold, Space, the pedals, clicks on both graphs while playing, paused, stopped and finished, both trainers on, and clicks elsewhere while paused.

## 2.10.76 (29 November 2026, beta)
- **Pedals connect more easily.** A Bluetooth pedal paired while SlowDreamer is open is now found without restarting it. Tools > Foot Pedals looks every second, has a **Look again** button, and says what Windows' Bluetooth MIDI sees, so you can tell why a pedal isn't listed.
- **Pedals in keyboard mode** (a Chocolate in keyboard mode, page turners, USB foot switches) are learnt even when they type Space, Enter, an arrow or a media key, and each key shows on the "Heard:" line.
- SlowDreamer says "Pedal connected" when a pedal appears, and when a pedal that isn't set to anything is pressed, it says where to set it.
- On the Mac, the Foot Pedals window says how to pair a Bluetooth MIDI pedal (Audio MIDI Setup).

## 2.10.75 (29 November 2026, beta)
- **Bluetooth MIDI pedals on Windows** (like the M-VAVE Chocolate): pair the pedal in Windows Settings > Bluetooth & devices > Add device, then learn its buttons in Tools > Foot Pedals. Before, only a pedal on a USB cable was heard.
- The Foot Pedals window shows each press it hears ("Heard: MIDI control 20"), so you can tell the pedal is reaching SlowDreamer, and says how to pair a Bluetooth pedal.
- A pedal heard both by cable and by Bluetooth at once counts once.

## 2.10.74 (28 November 2026, beta)
- **Click one beat on the score to hear it slowly.** A click (no drag) selects just that beat and repeats it at half speed; the score stays where it is instead of jumping to the middle. Click again, inside or outside, to stop: the speed goes back to what it was. A drag over two or more beats makes a selection as before. Turn it off in Settings > Behaviors.
- **A click always ends a selection**, inside it or outside it, on the score (on a note or a tab number too) and on the waveform (on a beat dot or the playhead too). With the Trainer open, the selection stays, as before, so its tempo keeps rising.
- **Taking a section out:** with several sections selected, Shift or Ctrl+click the section at either end to take it out; play starts from the start of what's left.
- **The score's scroll bar** moves in finer steps and, when zoomed in, moves the score more slowly, so it no longer jumps about.
- **Section markers (S) and beat marks (B) land where you hear the music**, allowing for the speaker delay, instead of a little early.
- **Side by side and Full screen** are now at the right end of the menu bar.
- **Tab:**
  - Notes on the staff no longer run into the tab below.
  - With tab on, nothing lower than the instrument's lowest string is written.
  - Better fret choices: chords no hand could hold leave a note off the tab rather than jumping up the neck (no more 13th fret on the low E where the A string was free).
  - **Guitar tuning:** standard, Drop D, half and whole step down, Drop C, DADGAD, open G, D, E and C, and 7-string guitars (low B or drop A).
  - **Bass tab:** 4-, 5- and 6-string bass, and Drop D bass, on the bass's own staff when split, or on the score when guitar tab is off.
- Choosing a button from the **More ▾** menu (when the window is narrow) no longer causes an error once the box it opens is closed.
- **Two notes a semitone apart struck together** (like the A-flat and A in Kurt Rosenwinkel's Peace): the weaker is left out unless both are nearly as strong, as in a real close voicing.

## 2.10.73 (27 November 2026, beta)
- **A new jazz note finder to try beside the original.** Staff options now have "Use the note finder trained on jazz solos" (the original) and "Use the NEW jazz note finder (test)". Tick one or the other on the same solo to compare them: the notes are found again each time you switch. The new one learned from more solos and from SlowDreamer's own split as well as the whole recording; on 15 solos it never heard it got 87% of the notes right against 82% for the original, with fewer wrong notes. Tested on jazz horn and piano solos only.

## 2.10.72 (26 November 2026, beta)
- **Chord symbols move with the music.** When you change the pitch, the iReal Pro chart's chords and SlowDreamer's own chords change key with it at once, spelled for the new key.
- **An iReal Pro chart sets the key signature** the first time it's placed, from the chart's key (moved to the recording's key if needed). You can still change the key afterwards and it stays.
- **The two chord boxes sit one above the other** beside Show beats: iReal Pro chords on top, SlowDreamer chords below.
- **Score zoom + and − work on the first press.** With a selection showing, the first presses used to do nothing visible.
- **Trainer:**
  - No more "Do you want both trainers on?" question.
  - Waveform below and Score below are at the left of the strip.
  - If the score below is too short to show, it keeps a readable size and gets a scroll bar at its side to move it up and down.
- **Metronome:**
  - **Swing:** a slider (0–100%) for beats split into eighth notes; at 100% the second eighth lands on the last triplet.
  - **Its own Trainer,** with Songtronome's options: Steps, Tapered (Gentle, Medium, Steep start and three equal-effort curves) or Frog in the pot; start tempo (% of target or BPM), target, how many times each tempo plays, how much to speed up, minutes to reach the target, bars in one repeat, a crash or cowbell on each new tempo, and keep playing or stop at the target. A graph shows the plan. Hold stays at the current tempo.

## 2.10.71 (25 November 2026, beta)
- **Sound that drops now comes back.** If the sound connection dropped (for example when another program such as YouTube changed the speaker's settings), SlowDreamer tried three times and then could stay silent until it was restarted. It now tries for about ten seconds, the later tries on Windows' plain sound path; if that still fails, Play (or Resume in the Trainer) opens a fresh connection and the sound comes back.
- **A click inside the selection on the waveform releases it,** as a click on the score does. In the Trainer a click still keeps the selection you're practising.
- **Trainer: Pause and Stop always work.** When the plans finished the track kept playing but Pause and Stop were greyed out, so it couldn't be stopped from the Trainer. They now follow the track whenever it plays, and Resume carries on after a Pause.
- **Hold this turns green and says Continue** while it's holding.
- **The box between the trainers keeps its size:** the Next key box and the buttons (Play/Restart, Pause/Resume, the time) no longer change width as their words change, so nothing moves.
- **A click on a graph right after the loop went round** goes to what was clicked (it could land one step past it).
- **The Trainer writes what it does in SlowDreamer's log** (each time round, Hold, Pause, the end), so a "stuck" Trainer can be traced.
- **Transpose:** each key's name is now inside its block on the graph (the blocks are big enough for it). A new **Minor key** box names every key as the relative minor of its key signature (C becomes Am, E becomes C♯m), on the graph, in Start in, the Next key box and the messages. With Transpose off, a click on a key moves the track into that key and it stays there (also when the practice stops). Turned off while playing, Transpose finishes that time through in its key, then goes back to the recording's key.
- **Chord boxes beside Show beats:** "SlowDreamer chords" and "iReal Pro chords". Tick one to show those chords; tick both to see the chart's above in blue and SlowDreamer's in red. If no iReal Pro chart is placed on the track yet, it says how to place one.
- **Ignore notes lower/higher than** now names landmark notes: the lowest bass and guitar strings, the lowest notes of baritone, tenor, alto and soprano sax, trumpet and trombone (as they sound), and middle C.
- **New default:** "Write very high and low notes with 8va and 8vb" is off.
- **Mixer:** Original is now left of Synth (Synth at the far right).
- **In the Trainer, messages show in its own strip above the score** for a few seconds, instead of over the score.
- **No empty grey strip along the bottom of the window:** it shows only while work runs (finding notes, splitting) with its progress and buttons. Short messages float at the bottom left and fade.
- **Metronome window:** a **Beats** choice: All, Only 1, or Only 2 and 4; the beats left out are silent (and shown as silent dots). The tempo number at the top shows again (Windows 11 hid it).
- **iReal Pro library matching:** "Bye-Ya" no longer matches the chart "Yaô" (a hyphenated name was split into pieces, and accented letters were dropped); a file name with two tunes offers both, the first named first; "Bye-Ya Bass Line Play Along…" and "Coleman Hawkins-Body and Soul" find their tunes; a name that is the start of a longer title ("Rock-a-bye Your Baby") finds it.
- **Choose an iReal Pro chart by searching:** Add an iReal Pro Chart… opens a search window over your whole library (any words of the title or composer, in any order; the likeliest tunes listed first). The question "Do you want to match this to …?" has a Choose another… button that opens the same search.

## 2.10.70 (25 November 2026, beta)
- **Trainer: no more skipped steps or stuck keys.** Each time round the loop could be counted twice, so the tempo and the key jumped two steps at once, ran out early and then seemed stuck. Each time round now moves one step, and the keys always come in the plan's order. A click back inside the loop no longer counts as a time round.
- **Keep going round, ticked after the keys have finished,** lets the key playing finish and then starts the cycle again.
- **Trainer: more compact, and nothing cut off.** A box between the two trainers now holds Play, Pause, Hold this, Stop, the time, Show new key and Metronome. The next key shows in that box instead of floating over the Trainer. Each trainer has its name and On switch on one slim line, then its graph, then its settings two to a line. The graphs shrink as needed, so with the score opened all the way every control stays in view, and the right side no longer runs off a small laptop's screen. The longer explanations are in the tips (hold the mouse over a choice).
- **The key names on the Transpose graph** are now in a row under it, so they no longer run into the bars on a short graph. The tempo or key playing is written in a strip along the top of its graph, never over the bars or the numbers.
- **Trainer on a slow computer:** the next several tempos and keys are handed to the sound in advance, so even when the screen falls behind (an old laptop busy finding notes), each time round gets its own tempo and key and the screen catches up.
- **Turning a trainer on while the other is playing** starts it from its beginning (it used to fail the next time round). Turning Transpose off while playing goes back to the recording's key.
- **A click on the graph after a trainer has finished** now goes to that key or tempo and carries on from there.
- **Transpose's name and On switch** are at the right of its box, beside the shared controls, with its words to the left of them.
- **The score or waveform below the Trainer opens to half the window at most,** so the graphs always keep room for their writing.
- **Bluetooth delay, Measure with the microphone, made no sound:** it used the Bluetooth device's own "Hands-Free" microphone, which switches the speaker or headphones to phone-call sound and silences the clicks. It now listens with the computer's own (or a USB) microphone, never the Bluetooth one, wakes a sleeping speaker before the first click, says which microphone it's using, and the window keeps working while the clicks play.
- **Nothing runs off the right of the screen:** the Trainer fits screens down to 1024 wide (its writing shrinks a little if it must). Windows (the main window when not maximised, YouTube, the video window) open no bigger than the screen. The "Finding notes…" note sits low, over the score, while the Trainer is open, instead of over its controls.

## 2.10.69 (25 November 2026, beta)
- **Trainer: the tempo keeps rising with the score open.** A click on the score cleared the selection, so the Trainer lost its loop and stayed on one tempo. While the Trainer is open, a click on the score now only plays from there (from the selection's start if you click outside it); a drag still makes a new selection.
- **Trainer: every control stays in view.** The Trainer takes the upper two thirds and its writing and graphs shrink to fit; Play, Pause, Hold this, Stop and the rest sit on their own strip between the Trainer and the score or waveform, which can no longer be slid up over them. The score takes the bottom third, its staves shrinking to fit.
- **Double-click a divider** to send the score (or the waveform) off the screen; double-click again to bring it back. In the Trainer the score can be dragged off the screen too.
- **iReal Pro library:** Tools > Load or Update an iReal Pro Library… reads a whole iReal Pro backup once and keeps it; later backups or playlists can update it (new tunes added, changed charts replaced) or replace it. Each person loads their own. When a track's name matches a tune in it (the same, very like it, or many of the same words, even with the artist or "(Album Version)" in the name), SlowDreamer asks "Do you want to match this to the iReal Pro chart called …?". Add an iReal Pro Chart… now picks from the library, the likeliest tunes first, with no file to open. Titles starting with an apostrophe ('S Wonderful) no longer stop a whole playlist being read: your backup has 11,347 charts, about 3,500 tunes.
- **A louder metronome:** the Click has more body (about four times the strength) and the Metronome window is louder, up to 300% on its volume, for small and Bluetooth speakers.

## 2.10.68 (24 November 2026, beta)
- **Keyboard foot pedals work without watching every event in the program.** 2.10.65 caught pedal keys by listening to everything the program does, which slowed it a little and is the kind of thing that made the Mac version crash before. Pedal keys are now ordinary shortcuts of the window. They work the same, also when the Trainer is open and when the key is one SlowDreamer uses for something else.
- **The More ▾ menu (top row, on a narrow window) no longer loses the item you click.** It was rebuilt at every progress update, so a click landing just then went nowhere and caused an error.

## 2.10.67 (24 November 2026, beta)
- **Trainer on a small screen**: it scrolls instead of being cut off, and the graphs shrink. The waveform below takes a third of the window, and the divider above it can be dragged to make it bigger. With the score below, it always has room for both staves, treble and bass.
- **Trainer: a close cross (✕) in the top right corner**, besides Close at the bottom.
- **Trainer: zoom − and +, Snap to beat and Metronome at the bottom**, for the waveform or score below (the same selecting, dragging and snapping as the main screen). The metronome opens over the Trainer.
- **Leaving the Trainer always shows the notes of an analysed track**, even if the score was hidden when you went in.
- **Notes from an older version are kept**: a track analysed by an older note finder shows its notes straight away instead of quietly finding them all again (when that happened, the score stayed hidden until they were found, so the analysis looked gone). When this version's note finder is measured to be clearly better, it asks once whether to find that track's notes again, saying what's better; No is remembered for the track.

## 2.10.66 (24 November 2026, beta)
- **Speed slider**: 100% now sits three-quarters of the way along (10% to 130%), so there's more room for slowing down. Faster speeds can still be typed in the speed box (up to 190%). The 100% mark is black, thicker and the full height of the slider, and a click anywhere near it goes back to 100% (or the original tempo).

## 2.10.65 (24 November 2026, beta)
- **Foot pedals** (Tools > Foot Pedals…): four controls, **Restart**, **Resume / Pause**, **Hold this** and **Stop**, each set by pressing Learn and then the pedal. Works with MIDI pedals such as the M-VAVE Chocolate (on Windows plug it in with its USB cable; it's found when switched on, no restart needed) and with pedals that type a key (USB foot switches, Bluetooth page turners like AirTurn or PageFlip). In the Trainer they drive the practice; outside it, Restart plays from the start of the selection, Resume plays and pauses, and Stop stops at the start of the selection.

## 2.10.64 (24 November 2026, beta)
- **Dragging a selection's arrow moves the selection too**: when a selection starts or ends at a marker (pink section arrows or blue markers), dragging that arrow moves the selection's edge with it, so the marked area and the loop change together, and it keeps playing.
- **Trainer, Transpose: "Start in"**: it starts in the key playing now (if you'd already transposed, that key), and you can choose another start key. When it's done it goes back to the key it started in.
- **Trainer: one "Hold this" button**, between Resume and Stop. It holds both the key and the tempo playing at that moment, until pressed again. It replaces Rhythm's "Hold" and Transpose's "Continuous" (which only held the key).
- **Trainer: the current tempo on the graph is twice as large.**
- **Trainer on a small laptop**: the graphs can shrink, so the waveform below isn't cut off.

## 2.10.63 (24 November 2026, beta)
- **iReal Pro charts are added once a track is open**: "Load iReal Pro Chart…" is gone from the File menu. It's now "Add an iReal Pro chart" in the Analyze window (greyed out until the beat is found) and "Add an iReal Pro Chart…" in the Tools menu (greyed out until a track is open).

## 2.10.62 (24 November 2026, beta)
- **Metronome button** (next to Full screen): an on-screen metronome, Songtronome's Simple mode. Tempo (type it, slider, − and +, Tap), time signature, sound (click, beep, clave, woodblock, cowbell, rimshot, hi-hat), volume, a crash or cowbell at the top of the bar (every bar or the first only), and a dot for every beat: click it for an accent, a crash or silent, and choose under each beat how it's subdivided (8ths, triplets, 16ths and more). Space plays and stops. Once the beat is found it opens at the music's playback tempo and time signature, and follows the speed while it's stopped. It plays with or without the music.
- **The mixer's "Metronome" is now "Click"** (the beat's clicks over the music).
- **Trainer**: the target is the piece at full speed, and the start is the speed it's playing at now (60% when it's already at full speed).
- **Horn instrumentals split into one horn track**: when the instrument list has a horn (sax, trumpet...) and no singer, the split's "vocals" part (phrases of the horns it took for a voice) goes in with the horns, instead of showing as "Unknown" beside them (Tenor Madness: the tenor sax was in two tracks).

## 2.10.61 (24 November 2026, beta)
From a tester's notes:
- **Undo for note changes**: Ctrl+Z (or "Undo ..." at the top of the score's right-click menu) takes back the last change to the notes: deleted notes, Single note, a selection's quantizing, an instrument's quantizing, a tab number moved to another string, and a key change. It goes back up to 50 steps on the current track. With nothing to undo, Ctrl+Z still undoes the video zoom.
- **Bars with an extra (or a missing) beat are marked**: where a bar is longer or shorter than the one before, its time signature (e.g. 5/4) is written above the staff, and the usual one where it goes back. Before, the time signature was only shown at the start, so it was hard to see where the count went off.
- **MusicXML export of such bars**: a five-beat bar is now written as one bar of 5/4 (before, as a bar of 4/4 and a bar of 1/4), and the export now follows the bars on screen whenever one is longer or shorter.
- "Practise for" in the Trainer is now "Practice time", and Notation options' "No tails" is now "No stems".

## 2.10.60 (23 November 2026, beta)
- **A note finder trained on jazz solos** (Staff options: "Use the note finder trained on jazz solos"). It was trained on the graphics card from the Weimar Jazz Database's transcriptions, lined up with your own copies of 15 solos. It hears the soloist in the full band. On four solos it never learned from, it found more of the notes with far fewer false ones: Coltrane's Countdown 79.5% -> 88.1% (false notes 663 -> 156), Coltrane's So What 84.6% -> 91.2%, Miles' 82.8% -> 87.8%, Cannonball's 80.9% -> 89.2%. Not for chords or a whole band's parts. Only one of the two trained finders (guitar or jazz) can be on.

## 2.10.59 (23 November 2026, beta)
- **Selecting near section markers** (your Kurt video): a drag that starts on the pink section band now makes a new selection (replacing the old one); only a plain click there loops the section. On a short waveform the band is smaller, so it no longer takes a third of the height.
- **Snap to beat**: the selection starts on the beat nearest where you press, and its end follows the beat nearest the pointer as you drag (before, it widened to the beat before and the beat after).
- **iReal Pro charts on very fast tunes**: when SlowDreamer isn't sure where a chart fits (Countdown: a chord every two beats at about 345 BPM, only sax, bass and drums), it now offers to place it at its best guess so you can check the bar lines, instead of only saying it couldn't find a match. On Countdown the best guess has the form and the key right.

## 2.10.58 (23 November 2026, beta)
- **The Trainer takes the whole window**, with the waveform or the score docked below it ("Waveform below" / "Score below"); select and drag there as usual. In the score, choose the grand staff or one instrument. Close puts the window back as it was.
- **One row of controls** under both trainers: Play (Restart once playing), Pause/Resume, Stop. Each trainer keeps only its own settings, On/Off and Hold (Continuous).
- While the Trainer is open, **its controls control everything**: the main Play, Pause and **Space** (Space pauses the practice and carries on). When the plan has finished, Play runs it again.
- **A time box**: how long the exercise takes with the current settings; while playing, the time left (it stops while paused or held, and starts again on Restart).
- **Both trainers on**: if the keys won't all come round in the time chosen, it says how long the progression will take and offers to change to that time (or play as it is, or change the values).
- **The new key comes in right as the loop starts again**, with no gap. **Show new key** puts up a box with the next key, counting 3-2-1 before it comes in.
- Changing the time while playing carries on, with the current tempo still lit. The current tempo and key are **bright pink**.
- **Quantize**: larger and bold. "Quantize swing" now works for 16ths too. **Even subdivisions (light)** is in the Quantize list, above 16th notes: a light quantize where notes close to the grid go onto it and the rest stay as played (the old checkbox is gone).
- **The synth plays the notes as they were played**, not moved to the grid. **Synth drums have dynamics**: each hit is as loud as it was played (soft ghost notes, loud accents), and the kit is balanced (the hi-hat no longer as loud as the bass drum).
- **Mixer: "Original"** has its own strip and slider to the right of Synth, with a box like Synth's (instead of "Play real").
- **Metronome**: beat 1 is the higher click again.
- Windows: every laptop build now comes with **SlowDreamer-<version>-Setup.exe**, a regular installer (C:\Program Files\SlowDreamer, Start menu, uninstall in Settings > Apps).

## 2.10.57 (21 November 2026, beta; Android 0.8.2)
- **The Trainer has two parts**, each with its own On button, and both can run at once (the first time you start one while the other is on, it asks "Do you want both trainers on?"):
  - **Transpose** (left): plays the selection, or the whole tune with nothing selected, in one key after another. Go round in: circle of fifths (up in 4ths), backwards (up in 5ths), minor 3rds, major 3rds, tritones, major 2nds, minor 2nds, major 6ths, minor 6ths, major 7ths, minor 7ths (some don't reach every key). A graph shows the keys to come; click it to go back or forward. "Continuous" stays in the key; "Keep going round" starts the round again. When it stops, the key goes back to the recording's.
  - **Rhythm** (right): "Curve" (was Tapered) is now the default, for 5 minutes. Click the graph to go to the nearest tempo; the tempo playing is written above the green block.
  - Buttons as in Songtronome's trainer: **Hold** (stays at this tempo until pressed again), **Pause** (press again to carry on), **Play** (Restart once playing) and **Stop** (stops the track). While a trainer runs it drives the playing; closing the Trainer hands back to the usual controls.
- **Speakers that come and go** (a Bluetooth speaker, headphones): SlowDreamer now follows the speaker Windows is using. Before, it only looked when it started, so a speaker connected later was never used.
- **Working on a selection first**: the beat and bar lines come first, then the selection's notes and its split, and the split score shows for the selection without waiting for the whole track to split.
- **Phones (Android 0.8.2)**: the Trainer too (Loop row > Trainer, or Tools > Trainer…), Transpose above Rhythm, in a panel over the bottom of the screen so you can still drag a selection on the waveform.

## 2.10.56 (20 November 2026, beta)
- **The score reads like printed music**, with or without Quantize:
  - **Rests everywhere**: between notes and at the ends of bars, not just before a bar's first note. They follow the beat as print does: a quarter rest on beat 2 and a half rest on beat 3 (not a dotted half rest), a 16th rest then an eighth rest in a beat, never dotted rests, and a whole rest for an empty bar.
  - **Dotted notes** (a dotted quarter, a dotted half) in 4/4 and 3/4, not only in 6/8.
  - **Ties**: a note held over a bar line, or one that would hide where a beat falls (a half note on beat 2), is written as two notes tied together. Syncopated quarters and dotted quarters stay as they are, as charts write them.
  - **Without Quantize** every note still sits exactly where it was played; only its shape (quarter, eighth, dotted...) comes from the beat. Each beat is written as eighths, triplets or 16ths, whichever its notes fit, so a chord spread a little is one chord, not a row of 16ths. A note held most of the way to the next is written up to it; a short one leaves a rest.
  - **Two voices on a staff**: a note held while others move above it (a bass note under a moving line, a chord held under a melody) is written in a lower voice with its stem down, and the moving notes keep their stems up, as piano and guitar music is printed.
  - Beams follow the beat a note is written in, so a note played a little early doesn't join the beat before.
  - With Quantize on 8ths, nothing shorter than an eighth is written.
  - The PDF makes room for the rests and tied notes, and MusicXML splits rests and long notes by the beat the same way.
- For the Windows and Mac app only, not the phones.

## 2.10.55 (20 November 2026, beta)
- **iReal Pro charts.** File > Load iReal Pro Chart…: choose a playlist exported from iReal Pro (the .html file) and pick the tune. Its chords are lined up with the chords found in the recording: an intro before the chart (even a whole time through the tune long), a different key and only a rough match (half the chords or fewer agreeing) are allowed for. When the intro is out of time, the tune is taken to start where the beat steps in, or a bar or two from there. If it can't find where the chart fits, it says so.
- Staff options > Chords: the chords found, the chart's (in blue), or both (the chart's above). With only the chart's shown, the PDF and MusicXML use those.
- **Move a tab note to another string.** With guitar tab showing, grab a fret number and pull it up or down: the same note goes on the next string, at that string's fret, and the rest of the chord fits round it. It's saved with the track, and the PDF and MusicXML use it too.
- **A split stopped part way is never deleted by itself.** It used to be cleared after two weeks unused; now it stays until it's finished or you delete the track's work in View > Storage. Nothing you've saved is deleted without asking.
- For the Windows and Mac app only, not the phones.

## 2.10.54 (20 November 2026, beta)
- **The synth's drums are recorded now**: Big Rusty Drums by Karoryfer Samples (free, public domain), the same kit as Songtronome: kick, snare, tom, closed, open and foot hi-hat, ride and crash.
- For the Windows and Mac app only, not the phones.

## 2.10.53 (20 November 2026, beta)
- Speaker delay: which speaker is playing is checked only while the music is paused (checking during playback added a few short pauses to video pictures).
- For the Windows and Mac app only, not the phones.

## 2.10.52 (20 November 2026, beta)
- **Switch a finished track to Classical, or back.** The Analyze button no longer greys out when everything is done: open it and tick or untick "Classical beat finding" to find the beat again the other way (the classical tidying of the notes follows).
- For the Windows and Mac app only, not the phones.

## 2.10.51 (20 November 2026, beta)
- **More very high piano notes are written.** In fast music the note finder listens slowly and leaves out faint notes; a piano's top notes are faint, so many went missing (Chick Corea's "Matrix" solo). Notes from C6 up are now kept a little more readily: about 25-30% more high notes on Matrix, and no false ones from cymbals. Tracks already analysed keep their notes until they're found again.
- **Learning Mode** explains the new controls (the synth's strip, Speaker delay and its tests).
- For the Windows and Mac app only, not the phones.

## 2.10.50 (20 November 2026, beta)
- **The beat holds through cross-rhythms.** Where the band plays across the beat or the bar and then lands back on the same pulse (Chick Corea's "Matrix"), the beat is kept steady through it: drifting beats are made even, and beat 1 moving and then coming back is ignored, so the bars stay where they were. On Matrix, 12 of 13 false bar restarts go. Real tempo changes, real changes of bar, your own taps and beat 1s, and classical mode are left alone.
- **The split bass plays louder** (about +6 dB) when you're listening to the separate parts; it sounded quiet next to the others. Its fader still sets it from there.
- For the Windows and Mac app only, not the phones.

## 2.10.49 (20 November 2026, beta)
- **Bluetooth and speaker delay** (Settings > Speaker delay), as in Songtronome: Bluetooth speakers and headphones play late. SlowDreamer moves what you see (the playheads on the waveform and score) and your taps so they line up with what you hear. Measure it by tapping along with clicks, or with the microphone (eight clicks; nothing is recorded). Each speaker and pair of headphones keeps its own delay.
- **The synth has its own strip in the mixer**, at the right of the instruments after a thin black line: its fader stands with theirs.
- **The synth gets ready right after a split**, so turning it on plays straight away.
- **The drum staff waits** until the split is finished and the other instruments' staves are written.
- For the Windows and Mac app only, not the phones.

## 2.10.48 (19 November 2026, beta)
- **No near-empty tracks in the mixer.** A split part with little sound in it (an instrumental's vocals, a piano part with only leakage) goes in with "Other" instead of showing as a track of its own. Nothing is lost: its sound plays as part of "Other".
- **Saved work is never deleted without asking.** When saved splits, notes and drums fill the room you allowed, the app tells you and lets you choose what to delete, or add 10 GB of room (it shows how much the disk has free). Lowering the limit in Settings still asks before deleting anything.
- For the Windows and Mac app only, not the phones.

## 2.10.47 (19 November 2026, beta)
- **Sound on both speakers.** The sound now goes to the left and right speakers alike; on some outputs it played on one side only.
- **Metronome: beat 1 is the lower click**, the other beats the higher one (they were the other way round, so the plain beats sounded accented).
- **The guitar/piano split is hidden** for now (Splits menu, split box, and typing guitar or piano in the instrument list). Tracks already split that way still play.
- For the Windows and Mac app only, not the phones.

## 2.10.46 (19 November 2026, beta)
- **Clicking the first beat of a bar on the score selects that beat**, not the one before. A click between the bar line and the bar's first note used to count as the end of the previous beat.
- **"Split into 6 Parts" is now "Split with a Guitar or Piano Part…"** (Splits menu), and the split box's tick says the same: it's for a track that has a guitar or a piano, which then gets a part of its own instead of sharing "Other".
- **The mouse wheel zooms the score** in and out. Shift+wheel moves through it. On the instruments' own staves the wheel still moves between instruments; Ctrl+wheel zooms there.
- For the Windows and Mac app only, not the phones.

## 2.10.45 (19 November 2026, beta)
- **Section markers from the score.** Click a beat on the score and press S: a section marker goes at the start of that beat. Click a later beat and press S again: the next marker goes at the end of that beat, so the section holds both beats whole. With a selection on the score, S marks its beginning and end.
- **Section markers show above the score too**, as well as on the waveform. Clicking the section on either plays it from the start of its first beat to the end of its last.
- **A marker on a beat is pink; one off the beat is a dotted blue triangle**, on the waveform and above the score.
- For the Windows and Mac app only, not the phones.

## 2.10.44 (19 November 2026, beta)
- **Dividers push on past a shut waveform.** With the waveform shut, dragging the video's divider on down now shrinks the score too, all the way shut. Dragging the score's divider up shrinks the video.
- For the Windows and Mac app only, not the phones.

## 2.10.43 (19 November 2026, beta)
- **A handle in the middle of the selection.** Drag the blue handle (in the middle of the selection, halfway up the waveform) to move the selection along. Dragging anywhere else, even inside the selection, makes a new one. A plain click inside it still jumps there and keeps it. The edges still resize it.
- **"Beat not followed" is now a thin pink line along the bottom** of the waveform instead of full-height pink bands, which looked like selections (a tester thought an old selection was in the way).
- For the Windows and Mac app only, not the phones.

## 2.10.42 (19 November 2026, beta)
- **Commit selection.** Choosing "Only a section" or "A section first, then the rest" no longer starts as soon as you drag. Drag a selection, play it, move it or resize it until it's right, then click the green **Commit selection** button on the top row to start analyzing.
- For the Windows and Mac app only, not the phones.

## 2.10.41 (19 November 2026, beta)
- **Splitting works on a fresh Windows.** On a computer without Microsoft's Visual C++ files (a clean Windows 10 install), splitting failed with "Error loading ...torch\lib\shm.dll" and the beat finder found nothing. The app now brings those files with it.
- **Beat opens the tap box** when no beat was found (or while it's still being found), instead of only saying to tap along.
- **The score waits for its notes** when notes are added from the Analyze box too, rather than opening half written.
- **The 8ths/16ths box shows only with Quantize ticked.** Nothing else on the row moves.
- **Trim is in the Edit menu** (Ctrl+T), off the top row. While trimming, a Commit Trim button shows to finish.
- For the Windows and Mac app only, not the phones.

## 2.10.40 (18 November 2026, beta)
- **Dragging on the waveform always makes a selection now** (a tester found that for a while they couldn't select by dragging):
  - Zoomed in inside a long selection (one made on the score, say), a drag used to slide that selection, as you were "inside" it. Now, when neither end of the selection is in sight, a drag makes a new selection. With an end in sight, dragging the middle still slides it.
  - While the waveform was waiting for you to click two beats (Tap the tempo, "click two beats"), every press counted as a beat and dragging did nothing. Now a drag stops that and makes a selection; a plain click still counts as a beat. Opening another track also stops it.
- For the Windows and Mac app only, not the phones.

## 2.10.39 (18 November 2026, beta)
- **Half or double the tempo in the Beat window:** "½× Half the tempo" and "2× Double the tempo", for when the beat found is twice too fast or half the real tempo (Black Thought came out at half). The window stays open so you can hear it, and the choice is kept for the track, even when the beat is found again. Tapping the tempo or finding the beat again from scratch clears it.
- **Two section choices in "Analyze this track?":** "A section first, then the rest of the track" (as before: your section is done first, then the rest follows) and the new **"Only a section"**, which analyzes just the section you drag and stops. "Analyze the rest of the track" at the bottom right carries on later. Before, "A section" always went on to the whole track, so it looked the same as the whole piece.
- The mixer's Metronome now sits on its own line under Play real and Play synth, so the mixer stays narrow.
- With a section, the score now waits until the section's notes are found instead of opening empty, Find the drums now runs (after the split; with Only a section, once you analyze the rest), and reopening a track where no section was dragged asks again.
- For the Windows and Mac app only, not the phones.

## 2.10.38 (18 November 2026, beta)
- **Special modes when a track is brought in:** the "Analyze this track?" window now ends, under a line, with ticks for Hip hop mode, Microtonal mode and Speech mode (Microtonal mode's notes, one a syllable). Ticking Speech ticks Microtonal too. They grey out with "No analysis".
- **The score stays hidden while the notes are found**, and opens by itself once every note is found, instead of opening empty. The progress shows at the bottom of the window. Pressing Notes still opens it straight away.
- **Mixer:** "Score notes" is now **Play synth**, with **Play real** right next to it (on by default). Play real is the recording as usual; tick Play synth to hear the score's notes on piano and drums as well; untick Play real to hear only the synth notes. Both play only what the mixer lets through.
- **Mute and Solo** buttons (M and S) on every instrument, like a regular mixer, right above its name. They decide the sound and the score alike: a muted instrument's staff is hidden, a soloed one is shown alone. Solo wins over mute. The green on/off boxes and the Original recording column are gone (Mute and Play real do their jobs); with nothing muted or soloed and every fader where it started, the original recording plays.
- **Muting and soloing no longer redraws the score from scratch:** the staves stay as they were and are only hidden or shown, so no odd half-drawn notes.
- **Instrument names are right below the faders** now, not at the top.
- **Metronome** in the mixer: clicks along with the beat (beat 1 accented) over whatever is playing. It's the same switch as "Play the beat" in the Beat menu.
- **Score buttons:** Filters now sits next to Notation options (Tuning, Filters, Notation options), and a new **Advanced** button to their right holds Hip hop mode, Microtonal mode and Speech mode. Microtonal is no longer its own button beside Piano and Staff.
- For the Windows and Mac app only, not the phones.

## 2.10.37 (17 November 2026, beta)
- **Microtonal mode, Speech** (beside Write as, with Notes on): one note a syllable, at the syllable's middle pitch, instead of a note for every turn of the voice. For speech and rap. The syllables are found as in Hip hop mode, and a held vowel stays one note.
- **Microtonal mode, Note-high line:** the pitch drawn as a black line one staff space tall, like a long note, where the pitch holds, thinning to a quarter of that where the voice slides fast. The staff grows taller (twice as tall again) so small changes show. With Notes on, the line turns grey under the notes. It prints in the PDF too.
- These are for the Windows and Mac app only, not the phones.

## 2.10.36 (17 November 2026, beta)
- **Microtonal mode, split:** when a track is split, every part gets its own staff, named and moving together (Follow: Every part), so a singer is written on her own, away from the guitar. Follow can still pick one part, or the whole recording. The PDF prints every part's staff in each line.
- **Bird song** and other very high sounds are on the treble staff only, with a 15 (or 8) above the clef: it sounds two octaves (or one) higher than written. (The 15 was wrongly under the clef before.)

## 2.10.35 (17 November 2026, beta)
- **Hip hop mode** (Notation options > Hip hop: notate the rap). The vocals are split from the beat (split first if the track isn't yet), the rapper's voice is followed, and each syllable is written as a note on the nearest normal note, one at a time. The score then does everything it usually does: bars, quantizing, export. The beat is found from the backing track (everything but the vocals), so the rap's own rhythm can't pull it off. Chord symbols are hidden, as chords from a voice mean nothing. It works for speech too. Tuned on Black Thought's Flex freestyle: about 6 syllables a second at 95.5 BPM, nearly all starting where he starts one.
- **Score notes** in the mixer: tick it to hear the score as it's written, on piano, with drum sounds for a drum part. It plays the score as it shows: quantized if it's quantized, and only the notes the filters keep. Instruments turned off in the mixer aren't played. It works without splitting: the mixer now opens on any track, with the original recording, Score notes and a button to split. Turn the original off to hear the score alone.
- **Mixer switch:** the arrow bar beside the score is now a blue switch, up when the mixer is open.

## 2.10.34 (17 November 2026, beta)
- **Set instrument.** Right-click the score (before splitting) and choose Set instrument…. The most common are at the top (piano, guitar, bass), then woodwinds, then brass, then the rest. The score then shows only notes that instrument can play, on its usual staff, written the way it's read (guitar and bass an octave up, on treble or bass clef), and one note at a time for winds, brass and voice. "No instrument" goes back to every note. On split instruments, right-click an instrument's own staff to do the same for that part.
- **Transposing instruments.** Choosing a clarinet, sax, trumpet or French horn (here, or by naming a split part in the mixer) asks "Do you want this instrument transposed?" Yes lists its usual keys (clarinet in B♭, A or E♭; trumpet in B♭, C, E♭ or D; B♭ soprano and tenor sax, E♭ alto and baritone sax; horn in F or E♭), and only that instrument's part is written in that key, key signature and chord symbols included. Export then writes it in that key unless you choose otherwise.
- **Microtonal mode.** A new Microtonal button beside Piano and Staff draws the pitch you hear as a line on a tall treble and bass staff, with a faint guide line for every semitone and quarter tone. It's for voice, speech, rap, bird song, melisma and microtonal music (no AI: it measures how often the sound wave repeats). Bird song and other very high sounds are written two octaves lower than they sound, on the treble staff only, with a small 15 above the clef. Tick Notes to write the line as notes, in one of the ways microtonal music is written: **quarter-tone sharps and flats** (Stein-Zimmermann, the usual in classical scores: sharps going up, flats coming down), **Arabic maqam** accidentals (E half-flat, B half-flat), plain **semitones**, or **semitones with cents** (the nearest note with how many cents sharp or flat it was, written above, as in spectral and just-intonation scores). The line is dark blue and thick enough to read. Bar lines can come from the beat, be left out, or go every so many seconds. Section markers show, and right-click adds one. Follow chooses what the line follows: on a full band, split the instruments and follow Vocals, so the backing track is left out. Export saves a PDF of the line, or MusicXML of the notes with quarter-tone sharps.

## 2.10.33 (17 November 2026, beta)
- **Count in**, beside Trainer: tick it and choose 1 or 2 bars, and pressing Play counts you in with clicks at the music's tempo (and the speed it's playing at) before the music starts. Starting part way into a bar (a pickup), that part bar is one of the bars counted. With 2 bars the first is in half time: one... two... one two three four. It needs a beat.
- **Create lead sheet**: right-click a selection (one time through a tune, say) and choose Create lead sheet…. Pick which instrument plays the melody (split the instruments first for the cleanest melody) and, if you like, how many bars the tune is; otherwise half a bar to a bar extra at either end is trimmed off to whole bars. It's saved as MusicXML: the melody one note at a time, with chord symbols worked out from every instrument. Open it in MuseScore, Finale or Guitar Pro.

## 2.10.32 (16 November 2026, beta)
- **Tap the tempo, always.** The Beat box now always has a big "Tap the tempo" button, and the Tools menu has Tap Tempo, which works even before a beat has been found.
- **Lighter on the computer while playing.** The time counter no longer makes the rows of buttons rearrange themselves 30 times a second, and the score works out its layout once per picture instead of dozens of times: about a tenth less work while a piece plays with the score open.
- **Checked for crashes.** An automatic "monkey" test now clicks, drags, types and picks menu items at random, thousands of times, on a real piece with the video, score and sound running. The one error it found (choosing the divider line in the Project list) is fixed.

## 2.10.31 (16 November 2026, beta)
- **Fits any screen.** The window no longer runs off the right edge of a smaller laptop: the controls under the waveform and the score's buttons move onto a second (or third) row when there isn't room, and the orange messages at the bottom right shorten with "…" (hold the mouse over one for all of it). The window can be made as narrow as about 400 pixels.
- **Zoom by Play.** The waveform's − and + buttons now sit right after Play and Pause. There's no Fit button: − all the way out shows the whole track (View > Fit Waveform and Ctrl+0 still work).
- **Grabbing a loop's edge.** Near the end of a loop, the red play line no longer gets in the way: the loop's edge is what's grabbed.
- **A loop that fits on screen stays still** while it plays; the waveform only scrolls for a loop wider than the screen.
- **Snap to beat** (where Fit was): with a beat found, a loop dragged on the waveform takes whole beats, its edges and a moved loop land on beats, and a red line marks the start and every bar's worth of beats in it (4 beats, 8, and so on).

## 2.10.30 (16 November 2026, beta)
- **Learning mode** (Help menu). While it's ticked, holding the mouse over anything shows what it does, almost at once: buttons, boxes, the waveform and score, every menu item, the score's drop-downs, a drop-down's choices and right-click menus. The words are the same as the picture guide's. Untick it to go back to the usual short tips; it stays as you left it.

## 2.10.29 (16 November 2026, beta)
- **The edge above the notes, drums and mixer is full size again.** Its grip was squashed to half height; it now looks the same as the divider between the video and the waveform.

## 2.10.28 (16 November 2026, beta)
- **Experimental beat finding (test)** in Analyze, a setting to try against the usual beat finding on any music. It uses the notes found as well: a chord change points to beat 1, so does a note after an empty beat, and the bar count can start again after a hold. Off unless you tick it. On the jazz recordings it gives the same bars as the usual beat finding, which was already right wherever the charts show clearly where beat 1 is.
- **Classical beat finding, tidier notes.** With Classical beat finding on, a note heard twice in a row is written once, a doubling that comes in a moment late is moved to the start of the chord, and tiny gaps between notes on the same staff are filled, so the rhythm reads more like a printed score. A beat found faster than 220 bpm is taken as a subdivision and counted at half speed. And where the beat can hardly be heard but the notes clearly move at twice the speed found (half of them starting between the beats), the beat is doubled: Shostakovich's Fugues 10, 20 and 22 were written at half their note values and now match the score. Across all 48 preludes and fugues, the beat matches the score's in 35 instead of 32.

## 2.10.27 (15 November 2026)
- **A plain message if SlowDreamer is opened before it's fully unzipped.** On a slower computer Windows' Extract All can take several minutes; opening SlowDreamer before it finished gave a Python error about "shiboken6". Now it says to wait for the unzipping to finish (or, opened from inside the zip, to extract it first). The install directions say this too.

## 2.10.26 (15 November 2026)
- **The score's scroll bar moves the score again** while paused, also when a loop is set (the loop used to hold the view still) and when each instrument has its own staff. Pressing Play brings the score back to the music.

## 2.10.25 (15 November 2026)
- **Accidentals named as the music names them.** A black key is now written the way the chord there spells it: A flat and E flat in Fm7 (they came out as G sharp and D sharp), G sharp in E7, D flat in D flat major. Without a chord to go by, a note outside the key follows the usual choice: in C, E flat, A flat and B flat, but F sharp and C sharp. On screen, in the PDF, the full score and MusicXML. Only the names change, not the notes.

## 2.10.24 (15 November 2026)
- **Retune track to 440** (Tuning menu): plays the recording at A = 440 Hz, so you can play along in standard tuning. It sets the fine pitch (cents) from the recording's own A (Shostakovich's Prelude 1 is at about 443, so it plays 12 cents lower). The notes on the score don't change.

## 2.10.23 (15 November 2026)
- **Better chord symbols.** Each bar now gets one chord unless beat 3 clearly sounds like a different chord, as lead sheets mostly have. Checked against the charts in *An Improvisor's Canon* for six recordings (Autumn Leaves, Bright Size Life, Bye-Ya, Green Dolphin Street, Have You Met Miss Jones, Stablemates): exactly the chart's chord 44% of the time instead of 36%, and close (the same notes under another name) another 23%. Bars with only a bass still follow your bass rules.

## 2.10.22 (15 November 2026)
- **Classical beat finding** (a new tick in Analyze): a separate way of finding the beat, for music with free, changing time. It uses the notes found to place beat 1 (a chord right after a beat where nothing started is likelier to be beat 1) and lets the bars start again after a hold. Once every note is found, the bars are counted again. On Shostakovich's Prelude No. 1 that puts 38 of 68 bars in step with the printed score with no help (28 without it). Off, the beat is found exactly as before, so jazz and pop aren't affected. More classical methods will go into this option as they prove themselves.

## 2.10.21 (15 November 2026)
- **Choosing a time signature counts the bars again in it.** Picking 3/4 (Notation options or the Beat window) used to regroup bars counted for 4/4, so in a waltz or a chorale the bar lines could start on the wrong beat. Now the app works out where beat 1 falls in the new time signature, from what it already heard, in a second or two. Your taps and the downbeats you set are kept. On Shostakovich's Prelude No. 1 (3/4) it puts 28 bars in step with the printed score instead of 16.
- **Fermatas and unbarred beats, for music with fluid time.** When a player holds a chord longer than written, the app keeps counting beats through the hold, so the bars after it start on the wrong beat. Now, between two downbeats you set (right-click → Set downbeat here, at the start of each phrase), the beats are fitted into whole bars:
  - **A hold:** one or two beats too many, where the app heard no beat, are taken out. The bar keeps its length and a **fermata** goes over the held chord, on screen, in the PDF, the full score and MusicXML.
  - **Anything else that doesn't fit** is left as **beats without bar lines**, and the bars carry on from your next downbeat. In MusicXML it's one measure with its time signature hidden.
  - Removing a downbeat puts the beats back as they were found.

## 2.10.20 (15 November 2026)
- **A narrower mixer, laid out like a DAW's.** Each instrument is a narrow strip: its name and a **Solo** button (S) at the top, a vertical fader, then the on/off box, the staff (Treble, Bass, Both) and the octave (As is, or 8va for written up an octave). With four parts it's half as wide as before, so the score gets the room.
- **Solo** plays only the soloed instruments (more than one can be soloed, even one that's turned off), without changing which staves the score shows. Turn the solos off to go back to what was playing.

## 2.10.19 (15 November 2026)
- A drag of 3 pixels on the waveform now counts as a drag again (one of 4 pixels was needed after 2.10.16), so a short loop can be made on a long YouTube timeline.
- **Fixed: Single note with Quantize on.** Two quick notes that quantizing put on the same spot were drawn stacked like a chord. Now only the likelier one is written there, on screen, in exports and in the full score.

## 2.10.18 (15 November 2026)
- **Set downbeat on a note.** Pick a note on the score (it turns red), right-click → **Set downbeat on this note**. The downbeat goes right on that note, even when the beats found there are half a beat off (Melissa Aldana's bass came out on the "and"): the beat is moved onto it and found again from there, as if you'd tapped along.
- **A downbeat you set counts back** in whole bars as far as it fits, replacing the app's guesses, until it reaches a stretch where the beat is unclear (pink), a time signature change or another downbeat you set. It still holds on after it as before.
- "Set beat 1 here" is now called **Set downbeat here**.

## 2.10.17 (15 November 2026)
- **Single note.** Right-click an instrument (its mixer row or its staff) → **Single note instrument**, for saxes, woodwinds and anything else that plays one note at a time. Or right-click a selection → **Single note selection**, for a one-note passage on piano or guitar that shows extra notes. Only the most likely note at each moment is kept: the clearest, loudest and longest of notes struck together, the real note rather than its overtone an octave above, no faint ghosts under a held note, and no blips sliding into a note. Nothing is deleted: untick it to see every note again. It's saved with the track, and the full score and exports follow it. On Melissa Aldana's walking bass it took the busy passage at 7:32 from about 7 notes a second to 4.5.

## 2.10.16 (15 November 2026)
- **Side by side:** the divider between the waveform and the score has the same grip as the video's, and either side can be dragged shut. The controls on the left now take three rows, so the video can be dragged to well over half the window.
- **The drum grid starts shut** when Analyze finds the drums. The **Drums** button on the score opens it; with a split, the drums show on the score in drum notation anyway.
- **Clicking the waveform while it plays jumps there first time.** A click near the moving playhead used to grab it for dragging, a click on the centre line grabbed a beat dot, and a slight wobble zoomed out made a tiny loop. Now a click that hardly moves always jumps to where you clicked; a real drag still does those things.
- **The space bar starts and pauses on every press.** With the score in use, every other press did nothing (two space-bar shortcuts took turns).
- **A selection made on one instrument's staff shows only there**, so it's clear a quantize change there leaves the other instruments alone. Right-clicking another staff's selection moves it there; a selection made on the waveform shows on every staff.
- **Fixed:** a split finishing in a window left idle in the background didn't set up the mixer or find each instrument's notes. The window let go of its sound to save memory while the split was still running; now it keeps its sound until all its work is done.

## 2.10.15 (15 November 2026)
- **Every part with sound in it keeps its row in the mixer, listed or not:** together the parts are the whole recording, so every note is somewhere. A part your instrument list names nothing for is called **Unknown** (only a part with next to nothing in it is left out).
- Names the list gives are no longer kept as if you'd typed them in the mixer, so changing the list renames the parts; a name you type yourself stays.

## 2.10.14 (15 November 2026)
- **The sax no longer goes missing after a split.** "bass sax drums" was read as a bass saxophone and drums, so the bass part was called "Bass sax" and the part the sax was really in was hidden. Now "bass sax" is always a bass and a sax, and a loud part always stays in the mixer even if the instrument list names nothing for it. A track already split this way is put right when its mixer opens.
- **Sax voices on their own:** "tenor", "alto", "soprano" and "baritone" (or "bari") mean that sax, so "tenor bass drums" is a tenor sax, a bass and drums.
- **Right-click the mixer → Change Instrument List…** to say what's on the recording; the mixer's parts and names follow at once.

## 2.10.13 (15 November 2026)
- **The score waits until its notes are all found.** Instead of a score filling in bit by bit, the notes area says how far it has got ("Finding notes… 40%"), and the score appears when every note is in (or when the selection you asked for first is done). After a split, each instrument's staff appears on its own once that instrument's notes are all found.
- **Every area can be dragged fully shut:** the video, the waveform and the score. Each one's divider stays, so you can drag it back.
- **Hiding the score leaves a Score bar at the bottom** of the window: one click opens it again.
- **On the instruments' score, the mouse wheel scrolls up and down between the instruments.** Shift+wheel moves through time.
- **One look throughout:** every scroll bar is now a blue handle on a grey track, like the score's (the waveform's and the instruments' up-and-down bar could hardly be seen before), and every divider and the Score bar share the same dark grip.
- Sharpen while playing now also waits while another window is analysing. The Trainer closes when you switch to another track, as its speeds and loop were for the first one.
- **The jobs at the bottom right are listed in the order they're worked on** (opening, beat, notes, split, each instrument's notes, drums…), whatever order they started in.
- **A split's "about … min left" counts down** while each piece is under way, instead of only changing when a piece finishes (with Best quality ticked, a piece can take several minutes).
- **Work that sits at 0% shows how long it has been going** (e.g. "Splitting instruments 0% 1:15"): the first piece of a split takes a few minutes, and note finding waits its turn meanwhile.
- A song whose file is deleted or replaced while it's open (e.g. an MP3 swapped for the video) no longer causes an error: its analysis stops with a message.

## 2.10.12 (15 November 2026)
- **Trainer: Start starts from the selection.** With a selection made, Start (in the Trainer, or the main Start while the Trainer is open) jumps to the selection's beginning and plays, at the Trainer's starting speed.
- **No selection yet?** Press Start in the Trainer and it waits: drag a selection on the waveform or score and the training begins from its start straight away.
- The Trainer's curve and its "repeats, about … minutes" follow the selection as you make or change it.

## 2.10.11 (15 November 2026)
- **Everything working in the background now says so at the bottom right.** New: finding each instrument's notes after a split (e.g. "Finding each instrument's notes: Guitar 33%, Piano 31%"), opening a file, exporting, reloading the sound after the window was left idle, and saving an old split in less room. Before, an instrument's staff could sit empty with nothing to say it was still being worked on.

## 2.10.10 (15 November 2026)
- **Opening something else no longer stops the track being worked on.** While a track is still being analysed (notes, split, beat, drums…), opening a project, another track in the project, or adding a file asks first. The default, **Open in a new window**, keeps the current track working; **Close current track** switches over and stops its work, as before. Work saved so far is never deleted either way.

## 2.10.9 (15 November 2026)
- **Storage: delete several songs at once.** In View > Storage, Ctrl-click or Shift-click to pick several songs, then delete them with one question. There's also a **Delete all** button.

## 2.10.8 (15 November 2026)
- **Sharpen works while a video plays again**, as it did before 2.10.7. While the track is being analysed (or anything else is running in the background, shown in orange at the bottom right) the video plays plain and smooth instead, and sharpening comes back by itself when the work is done. Sharpening while playing may make the picture a little less smooth on a slower computer.

## 2.10.7 (15 November 2026)
- **Videos play smoothly while the track is analysed.** The video was crackling and stuttering during a full analysis. Turning each video picture into an image held up the sound (up to a quarter of a second at a time) and halved the picture rate. Now Qt draws the video itself: measured over 4 minutes of analysis, no gaps in the sound (there were 18) and 30 pictures a second (there were 15).
- **The picture keeps in step without jumping.** When a busy computer let the picture fall a little behind, it jumped back into step, which made it fall behind again, over and over. Now it catches up by playing slightly faster or slower and only jumps when it's more than a second out. It also lines up with the sound you hear, allowing for the sound card's short delay.
- **The score keeps up without holding up the screen:** new notes are sorted and filtered, and chord symbols worked out, in the background; accidentals are worked out only for the part on screen.
- Sharpen (on the video) now sharpens the picture when paused; while playing the picture is shown as it is, as sharpening every frame was what made playback stutter.

## 2.10.6 (14 November 2026)
- **The opening question now lists every step:** the whole piece, a section or no analysis, then tick Find the beat, Find the notes, Split the instruments and Find the drums (with the instrument list and Best quality). Your ticks are remembered for the next song.
- **They run one after another by themselves:** the beat first, then the notes (so they come in with their bar lines, and at the right listening speed the first time), then the split, then the drums. The score opens straight away and each result shows as soon as it's ready; no need to press Analyze again.
- **Section labels:** right-click a section marker, Add a label… (e.g. Intro, Head, Solo). The name is written between that marker and the next when it fits; otherwise a small i in a circle sits on the marker, and pointing at it shows the name. Right-click again for Rename… or Delete.
- **The notes panel opens on the score** (not the piano roll) on a new install.
- **No more glitches while playing during analysis.** The sound was being held up by the score's work when new notes arrived (up to a third of a second at a time). The on-screen score no longer does measuring it never needed, and the sound gets its turn far more often. Measured: from 17 gaps a minute to none.

## 2.10.5 (14 November 2026)
- **Mixer boxes fill green** when an instrument is on, instead of showing an X.
- **Turning an instrument off turns Original recording off**, and it stays off (even with every instrument back on) until you tick Original recording again.

## 2.10.4 (14 November 2026)
- **Smart filter** (Filters menu, off unless you tick it): finds the notes again on three altered copies of the recording (overtones above 2 kHz removed, loud and quiet evened out, shifted a semitone) and hides notes not heard in all of them, which are often overtones or noise. It works through the track 12 seconds at a time in the background (about three times as long as finding the notes), other work can go in between, the result is saved with the track, and it can be stopped with the X. On 16 guitar recordings with known notes it removed about a sixth of the false notes and about 5% of the real ones.
- Fixes from checking the whole program: long background work that reports progress is no longer stopped as "hung" after 15 minutes; a song moved or deleted while open no longer causes an error every two seconds.

## 2.10.3 (14 November 2026)
- **Click on the score plays from that beat**; only a click and drag makes a loop (no more one-beat loops). Click inside a selection to clear it; click and drag it to move it by whole beats.
- **The music either side of a loop stays on the score**, with the loop in the middle, instead of a blank score around it.
- **Requantize a section:** select it, right-click, Requantize this section: quarter, 8th or 16th notes, or as played (that instrument only, on an instrument's staff). A dotted line under the staff marks it; right-click anywhere in it for Return to default quantization.
- **Quantize one instrument:** right-click an instrument's staff, Quantize (instrument) only: quarter, 8th or 16th notes, or as played, for the whole track (a bass in quarter notes, say).
- **Standard accidentals:** an accidental holds to the end of its bar, so the same note again needs no sign, and the plain note after it gets a natural. Without bar lines, an accidental holds for about 5 seconds.
- **Delete notes:** while paused, click a note (it turns red; Ctrl+click for more), then right-click, Delete. Deleted notes stay deleted for that track.
- **Every setting stays with its track**, and a new track starts from the defaults: nothing carries over from the last one.
- **A Drums button** appears on the score's top row when the drums have been found and their panel is hidden.
- **Side by side:** a handle between the waveform and the score; drag it either way, all the way if you like.
- The Mixer arrow points right when the mixer is open, left when it's closed. The score's scroll bar is blue so it can be seen.
- The first split of a track always asks what's on the recording, however it was started (mixer bar, drums, an instrument's staff, a selection).
- **Staff options is split in two.** **Notation options** holds only how the found notes are written (written octave, clefs, key, time signature, bar lines, 8va, tab, tails, chord symbols, extended notes, even subdivisions, swing, spacing). **Filters** holds which notes are kept and how they're found.
- **Filters made simpler:** no more "Use filters" switch; each filter works on its own and all start off, so every note found shows. "Hide quiet and doubtful notes" replaces Sensitivity; the duplicate lowest and highest note boxes are now one pair, by note name. The guitar-trained finder no longer needs an instrument chosen.
- **Colouring out-of-tune notes works on its own** (it needed "Show true pitch" ticked too), on every instrument's staff as well, from 15 cents off by default (was 25).
- The full score names each part as you named it in the mixer (it said "Guitar, keys and others" for a part named "piano sax").
- Fixes from a full check before sharing: time signature changes are kept when beat 1 is set elsewhere or the beat is found again (and work on a track with one count throughout); no beats in the silence before and after the music after a tap correction; a track's automatic spacing is kept; a note deleted on an instrument's staff stays deleted; the beat finder's saved listening counts in Storage; a track whose beat can't be found isn't searched again on every opening.
- The parts box ("Whole recording", Bass, Vocals) is gone from the score's top row: the main score is the whole recording, and the mixer shows each instrument's own staff.

## 2.10.2 (14 November 2026)
- A track that has been analyzed opens with its score showing, and its notes are found again in the background when needed (2.10.1 left them unfound and the score hidden).
- Analyze shows the score when the notes are already found, and is greyed out once notes, beat, split and drums are all done.

## 2.10.1 (14 November 2026)
- **Many more real notes on the score.** A note played again on the same pitch was often joined into the note before it, as if it were one held note. Now each note's attack is measured: a note struck again stays, and only a held note heard twice is joined. On 16 guitar recordings with known notes (GuitarSet), the score showed 65% of the real notes instead of 40%, with slightly fewer false ones (33% instead of 35%). Notes are found again for each track the next time it opens.

## 2.10.0 (14 November 2026)
- **The beat finder is rebuilt from scratch.** A trained beat finder (Beat This!, from JKU Linz, 2024) listens to the whole track for beats and beat 1s, the way a person hears them from the whole band. SlowDreamer then follows one steady chain of beats through the track, letting the tempo drift only a little from beat to beat, so it can't slip a beat and still follows a band that speeds up or slows down. It finds the beat by itself again (in seconds), no tapping needed.
- Checked on Koko (about 300 BPM all the way, speeding to about 335 at the end), Bright Size Life, Actual Proof, Ask Me Now and others.
- **Pink** now means "the beat here is a guess": the finder hardly heard a beat there (a drum solo, a quiet stretch), so it carries the tempo through.
- **Tapping corrects the whole stretch:** tap along where it's wrong, and the beats around your taps move to agree, up to the next pink stretch. Half a beat off, or twice or half as fast, all get fixed.
- **Show beats** on the score: a dotted line on every beat. Drag one to move that beat. Right-click one and choose **Set downbeat**: it becomes beat 1, and it and every beat 1 after it turn solid and twice as thick. Drag a solid line to where beat 1 really is: the bars back to the previous beat 1 you set keep their number of beats and stretch to fit.
- Each beat 1 you set holds from there on, until the next one you set. Earlier beat 1s are no longer wiped when you correct somewhere else.
- Beats found before this version are found again once with the new finder.
- Bar lines restart where the finder clearly hears a new beat 1 (an odd bar, a new tune).

## 2.9.9 (11 November 2026)
- Checked the exports in MuseScore 4: key and time changes, hidden bar lines and quantized stretches all open correctly.
- A "Don't quantize" stretch now exports as 16ths and triplets, which read easily (5s and 7s only when "Notate in even subdivisions" is off).

## 2.9.8 (11 November 2026)
- **Exports follow the score bar by bar.** MusicXML, PDF and quantized MIDI now use the stretches you quantized their own way (right-click), and MusicXML and PDF use key and time signature changes from a bar. In the PDF a change starts a new line, with the new key or time written in full.
- With **Bar lines** off, the MusicXML hides its bar lines and the PDF has none (the notes are still grouped in beats).
- MusicXML bars follow the beat's own bar lines: a short first bar is written as a pickup, and stretches with no beat (pink) get bars of the usual length.
- **Splits saved before 2.9.6 shrink by themselves** to the compressed form the next time you use them, quietly in the background.

## 2.9.7 (11 November 2026)
- Right-click a selection on the score: **Quantize to 16ths**, **to 8ths**, or **Don't quantize**, for that stretch only (and only that instrument on a split part). "Back to the score's setting" undoes it.
- Right-click a bar: **Change the key signature from this bar** or **Change the time signature from this bar**. The new key or time is named above the staff there.
- **Bar lines** can be turned off in Staff options: the beat is still followed and notes are grouped in beats, with no bars (for free-flowing music).
- **Drums show as drum notation** on the score (percussion clef, crosses for cymbals) when the drum part is on in the mixer, unless the drum grid is open.
- **Drag a beat dot** on the waveform's centre line to realign it; the beats either side re-space to fit.

**Android 0.7.0:** the beat comes from you (tap along, with a sign when there are enough taps, or tap two beats), followed both ways through the music; pink where it's lost; hold on the waveform to set beat 1, correct the beat or find it in a pink stretch; loops snap to whole beats, with bar numbers along the waveform; BPM and % shown together; an Analyze menu; no trial box.

## 2.9.6 (11 November 2026)
- **Analyze** button: one place to find the notes, split the instruments and find the drums, each explained. Ticking Drums ticks Split, which it needs. Beat stays its own button.
- **Trainer** (beside the speed): practise a loop from slow up to a target. Stepped (repeats at each speed, then faster), Tapered (big jumps first, smaller near the target, three curves), or Steady rise. A graph shows the plan and each repeat.
- **Splits take about a quarter of the space:** saved compressed (FLAC) and unpacked in a few seconds when needed.
- **View > Storage:** every song with saved work and its size, with Delete. A warning before saved work fills its room.
- Name each split part from a list (or type it) in the mixer; the instrument box on the score is gone.
- Original recording alone shows every instrument's staff; with some parts ticked, it plays the original and shows just those.
- Swing quantize keeps a real three-note triplet as a triplet; a long-short pair is two eighths.
- Extended notes are never quantized. An (i) next to "Notate in even subdivisions" explains it.
- Open Recent shows 24 songs. The trial box is gone; test copies stop 14 days after they're made.

## 2.9.5 (11 November 2026)
- **The beat comes from you now.** Press Beat and tap along (6 taps or more) where the beat is clear, or click two beats on the waveform. A sign shows when you've tapped enough. SlowDreamer then follows the beat forwards and backwards, speeding up and slowing down with the band.
- Where it can't follow the beat, the waveform turns pink and there are no bar lines. Right-click there: **Find the beat here**.
- Right-click anywhere with beats (waveform or score): **Set beat 1 here**, **Correct the downbeat here**, **Correct the beat here**. Each stretch keeps its own bar lines, so a long file with several tunes works too.
- The old automatic beat guessing is gone, with its drift.
- A percentage box sits next to the BPM; change either one.
- Right-clicking the waveform now gives a menu (Add a marker here is in it).
- On the score, a click selects its beat, Shift or Ctrl+click extends the selection, and a double-click selects the whole bar (a pickup bar too).

## 2.9.4 (11 November 2026)
- Guitar tab works whatever the instrument box says.
- The full score works with every split instrument (it crashed whenever a part had notes).
- Drums are written with the percussion clef, never a treble clef.
- Side by side: the mixer stays beside the score.
- Two-clef parts (organ, piano) grow to show their highest and lowest notes.
- Staff options' Clefs and Written (up an octave) now work on split instruments too.
- Split parts with nothing in them aren't offered; right-click a mixer row to remove a part.
- The Beat window no longer stops you playing, looping or using the mixer.
- Key finding removed: C major unless you choose a key.

## 2.9.3 (10 November 2026)
- Splits, notes and drums are kept for good (40 GB by default, set with a slider in Settings).
- A track you've worked on never asks "analyze?" again, and its beat isn't found again.
- Time signature in Staff options.

## 2.9.0 to 2.9.2 (10 November 2026)
- Steadier bar lines on tunes with drums; printed lines that fit the page.
- "Original recording" row in the mixer; type the instruments without commas.
- Each new piece starts from the default settings; every note shows until you turn on a filter; quantize off by default.
- Choose a section or the whole piece; the selection is done first; splitting in saved pieces you can stop and resume.

## 2.7 and 2.8 (8 to 9 November 2026)
- Full score of the split instruments; Beat menu; even scrolling.
- Guitar note finder and guitar tab; time signatures including 6/8, 9/8 and 12/8.
- YouTube timeline; Mac version; Listen Deeper; named parts with a staff each.

## 2.5 and 2.6 (7 to 8 November 2026)
- Printed-music staff with beams and triplets; export to MusicXML, MIDI and PDF.
- Chord symbols; drum finder with standard drum notation; slow-motion listening for fast notes.
- Smooth playback and a crisp waveform.
