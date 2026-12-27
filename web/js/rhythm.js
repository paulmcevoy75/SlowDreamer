// Writing a line of notes as printed music does, as the desktop's (src/features/rhythm.py): every note and gap
// gets standard values, split and tied so each beat can be seen, with rests in every gap. No page code here, so the
// score and the exports can share it.
//
// Times are in ticks, DIVISIONS (420) to a beat (a beat is a quarter note, or a dotted quarter in 6/8, 9/8, 12/8).

import { COMPOUND_VALUES, DIVISIONS, splitForTuplets, tupletBeats, writtenValues } from "./score-export.js";
import { bisectLeft, bisectRight, floorDiv, mod, pyRound } from "./notation.js";

// Plain values in 2/4, 3/4, 4/4: [ticks, name, dots], longest first.
export const SIMPLE_VALUES = [[1680, "whole", 0], [1260, "half", 1], [840, "half", 0], [630, "quarter", 1], [420, "quarter", 0],
  [315, "eighth", 1], [210, "eighth", 0], [105, "16th", 0]];
export const SIXTEENTH = 105;   // DIVISIONS / 4, written out: score-export.js imports this module too
const DOTTED = new Set(SIMPLE_VALUES.filter(([, , dots]) => dots).map(([ticks]) => ticks));

// Whether one value of `ticks` may start `offset` ticks into a bar `bar` long, as print writes it: nothing hides
// where a beat falls, except the usual syncopated quarter on an offbeat.
export function allowed(offset, ticks, bar, rest, compound, complete = true) {
  const beat = DIVISIONS;
  const end = offset + ticks;
  if (end > bar) return false;
  if (offset === 0 && end === bar) return true;   // a whole bar: one note, or a whole rest
  if (rest && !compound && (DOTTED.has(ticks) || mod(offset, Math.min(ticks, beat)))) {
    return false;   // rests are never dotted in these meters, and each starts on its own value
  }
  if (floorDiv(offset, beat) === floorDiv(end - 1, beat)) return true;   // inside one beat
  if (compound) return mod(offset, beat) === 0 && mod(end, beat) === 0;
  const middle = bar === 4 * beat ? floorDiv(bar, 2) : null;   // 4/4: the middle of the bar shows too
  const across = middle !== null && offset < middle && middle < end;
  if (mod(offset, beat)) {
    // Off the beat and over the next one: only the syncopated quarter (eighth, quarter, eighth) in a tune.
    return !rest && mod(offset, beat) === floorDiv(beat, 2) && ticks === beat;
  }
  if (mod(end, beat)) return !rest && complete && ticks === floorDiv(beat * 3, 2);   // a whole dotted quarter on any beat
  if (rest) return ticks === beat || (ticks === 2 * beat && middle !== null && (offset === 0 || offset === middle));
  return !across || offset === 0;
}

// [[ticks, name, dots]] for a note or rest `length` long, `offset` into its bar, not crossing the bar line.
export function plainPieces(offset, length, bar, rest, compound) {
  const table = compound ? COMPOUND_VALUES.filter(([t]) => t >= 70) : SIMPLE_VALUES;
  const pieces = [];
  let at = offset, left = length;
  while (left > 0) {
    if (at === 0 && left === bar && rest) {
      pieces.push([left, "whole", 0]);   // a bar's rest is a whole rest, in any time
      break;
    }
    const choice = table.find(([t]) => t <= left && allowed(at, t, bar, rest, compound, t === left));
    if (!choice) {
      // A sliver left over (a time off the grid): it goes with the last piece.
      if (pieces.length) pieces[pieces.length - 1] = [pieces[pieces.length - 1][0] + left, ...pieces[pieces.length - 1].slice(1)];
      else pieces.push([left, ...table[table.length - 1].slice(1)]);
      break;
    }
    pieces.push(choice);
    at += choice[0];
    left -= choice[0];
  }
  return pieces;
}

// One line of music (one staff), written out.
// `events` [[start, length, payload]] in ticks, in order and not overlapping; the gaps between them become rests,
// from `barStarts[0]` to `end`. `barStarts` are the ticks of every bar line, in order.
// Returns [[start, ticks, payload or null for a rest, name, dots, tuplet, tied]] where `tuplet` is [3, 2] for a
// triplet value (else null) and `tied` says a note carries on into the next piece.
export function spell(events, barStarts, end, compound = false, even = true) {
  if (!barStarts.length) return [];
  const items = [];
  let time = barStarts[0];
  for (const [start, length, payload] of events) {
    if (start < time || length <= 0) continue;
    if (start > time) items.push([time, start - time, null]);
    items.push([start, length, payload]);
    time = start + length;
  }
  if (end > time) items.push([time, end - time, null]);
  // Cut at bar lines.
  const lines = [...barStarts];
  while (lines[lines.length - 1] < end) {
    const n = lines.length;
    lines.push(lines[n - 1] + (n > 1 ? lines[n - 1] - lines[n - 2] : 4 * DIVISIONS));
  }
  let cut = [];
  for (let [start, length, payload] of items) {
    while (length > 0) {
      const index = bisectRight(lines, start);
      const room = index < lines.length ? lines[index] - start : length;
      const part = Math.min(length, room);
      cut.push([start, part, payload, length > part]);
      start += part;
      length -= part;
    }
  }
  const beats = compound ? new Map() : tupletBeats(cut);
  cut = splitForTuplets(cut, beats);
  const written = [];
  for (const [start, length, payload, continues] of cut) {
    const index = Math.max(0, bisectRight(lines, start) - 1);
    const barStart = lines[index];
    const bar = (index + 1 < lines.length ? lines[index + 1] : barStart + 4 * DIVISIONS) - barStart;
    const pieces = !compound && beats.has(floorDiv(start, DIVISIONS))
      ? writtenValues(start, length, beats, even)
      : plainPieces(start - barStart, length, bar, payload === null, compound).map(([t, n, d]) => [t, n, d, null]);
    let at = start;
    pieces.forEach(([ticks, name, dots, tuplet], number) => {
      const tied = payload !== null && (continues || number < pieces.length - 1);
      written.push([at, ticks, payload, name, dots, tuplet, tied]);
      at += ticks;
    });
  }
  return written;
}

// Where each note of a line is written to end, in ticks, from where it starts and where it was let go.
// The end is rounded to the beat for long notes, the eighth for middling ones and the 16th for short ones. A note
// held most of the time to the next (60%) is written right up to it when less than a beat is left, but not over a
// bar line. In quick notes (the next within a beat) only a really short one (under a third) leaves a rest. Never
// shorter than `smallest`, and never past the next note.
export function writtenEnds(onsets, playedEnds, smallest = SIXTEENTH, barTicks = []) {
  const lines = [...barTicks].sort((a, b) => a - b);
  const ends = [];
  const count = Math.min(onsets.length, playedEnds.length);
  for (let index = 0; index < count; index++) {
    const on = onsets[index], off = playedEnds[index];
    const following = index + 1 < onsets.length ? onsets[index + 1] : null;
    const held = off - on;
    const step = Math.max(smallest, held >= 1.5 * DIVISIONS ? DIVISIONS : held >= 0.3 * DIVISIONS ? floorDiv(DIVISIONS, 2) : SIXTEENTH);
    let end = Math.max(on + smallest, step === floorDiv(DIVISIONS, 2) && mod(on, step)
      ? on + pyRound(held / step) * step : pyRound(off / step) * step);
    if (following !== null) {
      const gap = following - end;
      const k = bisectLeft(lines, end);
      const lineBetween = k < lines.length && lines[k] < following;
      const enough = following - on <= DIVISIONS ? 0.35 : 0.6;
      if (gap < smallest || (gap <= DIVISIONS && held >= enough * (following - on) && !lineBetween)) end = following;
      end = Math.min(end, following);
    }
    ends.push(Math.max(end, on + 1));
  }
  return ends;
}

export const FIT = 0.09;   // a beat's notes are all within this much of a beat of its grid to be written on it

// As played, without quantizing: for each beat (a Map by number), how finely its notes are written: 1 (on the
// beat), 2 (eighths), 3 (triplets) or 4 (16ths); in 6/8 and friends 1, 3 (eighths) or 6 (16ths). The coarsest that
// every note in the beat fits.
export function beatGrids(positions, swing = true, compound = false) {
  const byBeat = new Map();
  for (const position of positions) {
    const beat = Math.floor(position);
    if (!byBeat.has(beat)) byBeat.set(beat, []);
    byBeat.get(beat).push(position - beat);
  }
  const choices = compound ? [1, 3, 6] : [1, 2, 3, 4];
  const error = (parts, f) => {
    if (swing && parts === 2 && f >= 0.58 && f <= 0.72) return 0.0;
    return Math.abs(f * parts - pyRound(f * parts)) / parts;
  };
  const grids = new Map();
  for (const [beat, fractions] of byBeat) {
    grids.set(beat, choices.find((parts) => fractions.every((f) => error(parts, f) <= FIT)) ?? choices[choices.length - 1]);
  }
  return grids;
}

// A time in beats on its beat's grid (beatGrids).
export function snapTo(position, parts, swing = true) {
  const beat = Math.floor(position);
  const fraction = position - beat;
  if (swing && parts === 2 && fraction >= 0.58 && fraction <= 0.72) return beat + 0.5;
  return beat + pyRound(fraction * parts) / parts;
}
