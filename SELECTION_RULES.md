# How selecting works in SlowDreamer (1 Dec 2026)

This is how the app behaves now, read from the code, with the two fixes made today (marked **new**). The questions at the end are the places where the score and the waveform disagree, or where a rule is missing. Your answers become the rules, and each rule gets a test.

There are two kinds of selection:
- **The selection** (the loop): a stretch of time. It's yellow on the score and blue on the waveform, and both always show the same one.
- **Red notes** (score only): single notes picked to delete or to set the downbeat on.

## The waveform

| What you do | Where | What happens |
|---|---|---|
| Click | anywhere | Jumps there. Any selection ends. |
| Click | inside the selection | Jumps there and the selection ends. (A click that turns into a drag makes a new selection.) |
| Drag | anywhere, even inside the selection | Makes a new selection (snapped to beats if Snap to beat is on). |
| Drag | the selection's middle handle | Moves the selection. |
| Drag | an edge of the selection | Resizes it. |
| Drag | a section marker (arrow) | Moves the marker. If the selection starts or ends there, that edge moves with it. |
| Drag | a beat dot on the centre line | Moves that beat. |
| Drag | the playhead | Scrubs (Shift for fine control). |
| Click | the pink section band | Loops that section. |
| Shift+click | the section band | Selects every section from the selection to this one. |
| Ctrl+click | the section band | Adds the next-door section. |
| Shift or Ctrl+click | the first or last section of a selection that spans several | Takes that section out. |
| Shift+click | the waveform itself (not the band) | **Nothing special:** it jumps there and the selection ends. |
| Double-click | anywhere | Plays from there. |
| Right-click | | The menu (markers, beats and so on). |

## The score

| What you do | Where | What happens |
|---|---|---|
| Click | anywhere | Plays from the start of that beat. Any selection ends. |
| Drag | anywhere | Makes a new selection, in whole beats. |
| Drag | inside the selection | **Moves** the selection by whole beats. (On the waveform this makes a new selection.) |
| Drag | an edge of the selection | Resizes it, in whole beats. |
| Double-click | | Selects the whole bar (the pickup bar too). |
| Shift+click | anywhere | Grows the selection to take in that beat, from whichever end. **New:** this now also works on a note head or a beat line. Before, a Shift+click that landed on a note (while paused) picked the note and ended the selection. |
| Ctrl+click | anywhere but a note | The same as Shift+click. |
| Click | the pink section band | The same as on the waveform. |
| Drag | a section marker in the band along the top | **New:** moves the marker, as on the waveform. Before, it couldn't be dragged here at all. |
| Drag | a beat line (Show beats on) | Moves that beat. |
| Drag | a tab number up or down | Puts the note on another string. |

### Red notes (only while paused)

| What you do | What happens |
|---|---|
| Click a note head | That note turns red, and only that one. Any selection ends. |
| Ctrl+click a note head | Adds that note to the red notes, or takes it out. |
| Shift+click a note head | **New:** with no selection, the same as Ctrl+click. With a selection, it grows the selection instead. |
| Click away from the notes | The red notes go back to normal. |
| Right-click | "Delete this note" / "Delete these N notes", and "Set downbeat on this note". |
| Ctrl+Z | Undoes the delete. |
| While playing | Clicks on notes act like clicks on the score; notes can't be picked. |

## Where the two disagree, or a rule is missing (please answer)

1. **Drag inside the selection.** On the waveform it makes a new selection, and moving is done with the middle handle. On the score it moves the selection. Which should both do?
2. **Shift+click away from the section band.** On the score it grows the selection. On the waveform it ends it. Should the waveform grow it too?
3. **Ctrl+click.** On the score, Ctrl+click grows the selection the same way Shift does. On the section band it only adds the next-door section. Should Ctrl stay the same as Shift on the score?
4. **Double-click.** On the waveform it plays from there. On the score it selects the bar. Keep them different?
5. **Red notes and the selection at once.** A click on a note ends the selection. Should picking notes keep the selection instead?
6. **Delete key.** Red notes can only be deleted from the right-click menu. Should the Delete key delete them too?
7. **Notes inside a selection.** There's no way to pick every note in a stretch. Should there be a right-click "Delete the notes in this selection"?
