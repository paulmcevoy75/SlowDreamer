// The written score for the staff on screen, as the desktop's StaffWidget._written (2.10.56): each staff's notes
// placed on the beat grid (as played: each beat on the coarsest grid its notes fit; with Quantize: the chosen
// smallest note), given standard values by rhythm.js, with rests in every gap and ties over bar lines and beats.
// No page code here.

import { DIVISIONS, Grid } from "./score-export.js";
import { spell, writtenEnds, beatGrids, snapTo, SIXTEENTH } from "./rhythm.js";
import { snapBeat, snapInBeat, tripletBeats, LIGHT } from "./notation.js";

// Seconds of a time in ticks (beats counted from the first found beat), past either end at the nearest tempo.
export function secondsOfTick(beats, tick) {
  const b = tick / DIVISIONS, n = beats.length;
  if (n < 2) return 0;
  if (b <= 0) return beats[0] + b * (beats[1] - beats[0]);
  if (b >= n - 1) return beats[n - 1] + (b - (n - 1)) * (beats[n - 1] - beats[n - 2]);
  const i = Math.floor(b);
  return beats[i] + (b - i) * (beats[i + 1] - beats[i]);
}

// notes [start, end, midi, ...] seconds; beats seconds; ones beat indexes of bar lines.
// quantize: null (as played), or the smallest note a beat: 2 (8ths), 4 (16ths) or LIGHT.
// Returns {treble, bass}: [{t, end, ticks, start, notes (null for a rest), name, dots, tuplet, tied}] in order.
export function writeScore(notes, beats, ones, { compound = false, perBar = 4, quantize = null, swing = true, treble: onTreble = null } = {}) {
  if (beats.length < 2 || !ones.length) return null;
  const grid = new Grid(beats);
  const barStarts = ones.map((k) => k * DIVISIONS);
  if (ones[0] > 0) barStarts.unshift((ones[0] - perBar) * DIVISIONS);   // room for a pickup
  const endTick = Math.ceil(grid.beatOf(notes.length ? Math.max(...notes.map((n) => n[1])) : beats[beats.length - 1])) * DIVISIONS + DIVISIONS;
  const out = {};
  for (const treble of [true, false]) {
    const own = notes.filter((n) => (onTreble ? onTreble(n[2]) : n[2] >= 60) === treble);
    const positions = own.map((n) => grid.beatOf(n[0]));
    const grids = quantize ? null : beatGrids(positions, swing, compound);
    // 8ths: each beat all eighths or all triplets, judged from all its notes (the desktop's triplet_beats)
    const byBeat = quantize === 2 && !compound;
    const triplets = byBeat ? tripletBeats(positions, swing) : null;
    // chords: notes landing on the same written spot
    const byTick = new Map();
    own.forEach((n, i) => {
      const p = positions[i];
      const placed = byBeat ? snapInBeat(p, triplets, swing)
        : quantize ? snapBeat(p, quantize, true, swing, true, compound) : snapTo(p, grids.get(Math.floor(p)), swing);
      const tick = Math.round(placed * DIVISIONS);
      if (tick < barStarts[0]) return;
      if (!byTick.has(tick)) byTick.set(tick, { notes: [], off: tick });
      const chord = byTick.get(tick);
      if (!chord.notes.some((o) => o[2] === n[2])) chord.notes.push(n);
      chord.off = Math.max(chord.off, Math.round(grid.beatOf(n[1]) * DIVISIONS));
    });
    const onsets = [...byTick.keys()].sort((a, b) => a - b);
    const smallest = quantize === 2 ? DIVISIONS / 2 : SIXTEENTH;
    const ends = writtenEnds(onsets, onsets.map((k) => byTick.get(k).off), smallest, barStarts);
    const events = onsets.map((k, i) => [k, ends[i] - k, byTick.get(k).notes]);
    const pieces = spell(events, barStarts, Math.max(endTick, barStarts[barStarts.length - 1] + DIVISIONS), compound);
    out[treble ? "treble" : "bass"] = pieces.map(([start, ticks, payload, name, dots, tuplet, tied]) => ({
      start, ticks, t: secondsOfTick(beats, start), end: secondsOfTick(beats, start + ticks),
      notes: payload, name, dots, tuplet, tied,
    }));
  }
  return out;
}

export { LIGHT };
