// Turning found notes into written music, as the desktop's (src/features/score_export.py and midi.py): MusicXML
// (opens in MuseScore, Finale, Sibelius, Dorico and Guitar Pro) and MIDI, quantized with bars or as played.
//
// Notes are [start seconds, end seconds, midi, ...]. Times are placed on the beat grid found by the beat finder, so
// bars line up with the recording even when the band speeds up or slows down; without a beat, a steady grid at the
// given tempo is used. musicXml returns a string and the MIDI writers a Uint8Array.

import {
  COMPOUND_PARTS, NATURAL_SEMITONES, bisectLeft, bisectRight, chordHint, floorDiv, mod, pyRound, snapBeat, snapInBeat,
  spell, tripletBeats,
} from "./notation.js";
import { plainPieces } from "./rhythm.js";
import { OPEN_STRINGS, fingerings, tabDetails } from "./guitar-tab.js";
import { harmonyXml } from "./chords.js";

const LETTERS = "CDEFGAB";
// Note values in beats (a beat is a quarter note), longest first: [beats, name, dots, tuplet].
// A tuplet [3, 2] means three in the time of two.
export const VALUES = [[4.0, "whole", 0, null], [3.0, "half", 1, null], [2.0, "half", 0, null], [1.5, "quarter", 1, null],
  [1.0, "quarter", 0, null], [0.75, "eighth", 1, null], [2 / 3, "quarter", 0, [3, 2]], [0.5, "eighth", 0, null],
  [0.4, "eighth", 0, [5, 4]], [0.375, "16th", 1, null], [1 / 3, "eighth", 0, [3, 2]], [2 / 7, "16th", 0, [7, 4]],
  [0.25, "16th", 0, null], [0.2, "16th", 0, [5, 4]], [1 / 6, "16th", 0, [3, 2]], [1 / 7, "16th", 0, [7, 4]],
  [0.125, "32nd", 0, null]];
export const DIVISIONS = 420;   // per beat: every value above is a whole number of these
// In 6/8, 9/8 and 12/8 a beat is a dotted quarter, so an eighth note is a third of DIVISIONS: [ticks, name, dots].
export const COMPOUND_VALUES = [[1680, "whole", 1], [1120, "whole", 0], [840, "half", 1], [560, "half", 0], [420, "quarter", 1],
  [280, "quarter", 0], [210, "eighth", 1], [140, "eighth", 0], [105, "16th", 1], [70, "16th", 0], [35, "32nd", 0]];
export const COMPOUND_QUARTER = 280;   // MusicXML's divisions per quarter note there

const byTuple = (a, b) => {
  for (let i = 0; i < Math.min(a.length, b.length); i++) {
    if (a[i] < b[i]) return -1;
    if (a[i] > b[i]) return 1;
  }
  return a.length - b.length;
};
const escapeXml = (text) => String(text).replaceAll("&", "&amp;").replaceAll(">", "&gt;").replaceAll("<", "&lt;");

// Converts seconds to beats and back, along the found beats or a steady tempo.
export class Grid {
  constructor(beats = null, bpm = null, origin = 0.0) {
    this.beats = [...(beats || [])];
    this.period = 60.0 / (bpm || 120.0);
    this.origin = origin;
  }

  beatOf(seconds) {
    const beats = this.beats;
    if (beats.length < 2) return (seconds - this.origin) / this.period;
    let index = bisectRight(beats, seconds) - 1;
    index = Math.max(0, Math.min(index, beats.length - 2));
    return index + (seconds - beats[index]) / (beats[index + 1] - beats[index]);
  }

  // Seconds on an ideal steady grid, for writing MIDI whose bars line up.
  secondsOf(beat) {
    return beat * this.period;
  }
}

// Notes as [start tick, end tick, midi], counted from the first bar line.
// Every note lands on the grid of the smallest note chosen (or a slower triplet), and none is shorter than it.
// `firstBar` is the beat index of a downbeat; bars before it are counted back so pickup notes fit. `rules` gives a
// stretch its own quantizing: seconds -> [notes per beat, even] there, or null for the main setting.
// With `withStart`, returns [notes, tickOf] where tickOf(seconds) places other marks the same way.
export function quantize(notes, grid, subdivision = 4, firstBar = 0, perBar = 4, even = true, swing = true, withStart = false,
  compound = false, rules = null) {
  const origin = firstBar - perBar * Math.max(0, -floorDiv(-firstBar, perBar));
  let result = [], first = 0;
  const byBeat = subdivision === 2 && !compound;
  const ruleOf = rules || (() => null);
  const triplets = byBeat ? tripletBeats(notes.filter((n) => ruleOf(n[0]) == null).map((n) => grid.beatOf(n[0]) - origin), swing) : new Set();

  const shortestOf = (rule) => {
    const [parts, plain] = rule || [subdivision, even];
    return pyRound(DIVISIONS / (compound ? COMPOUND_PARTS[parts] ?? 3 : plain ? parts : 7));
  };
  const place = (seconds, rule) => {
    const position = grid.beatOf(seconds) - origin;
    if (rule != null) return snapBeat(position, rule[0], rule[1], swing, true, compound);
    return byBeat ? snapInBeat(position, triplets, swing) : snapBeat(position, subdivision, even, swing, true, compound);
  };
  for (const [start, end, midi] of notes) {
    const rule = ruleOf(start);
    const on = pyRound(place(start, rule) * DIVISIONS);
    const off = pyRound(place(end, rule) * DIVISIONS);
    // In a triplet beat the shortest note is a triplet eighth.
    const least = rule == null && byBeat && triplets.has(floorDiv(on, DIVISIONS)) ? pyRound(DIVISIONS / 3) : shortestOf(rule);
    result.push([on, Math.max(on + least, off), midi]);
  }
  if (result.length) {
    // Start from the bar where the music starts, not from the top of the track.
    const bar = perBar * DIVISIONS;
    first = floorDiv(Math.min(...result.map((note) => note[0])), bar) * bar;
    result = result.map(([on, off, midi]) => [on - first, off - first, midi]);
  }
  result.sort(byTuple);
  if (withStart) return [result, (seconds) => pyRound(place(seconds, null) * DIVISIONS) - first];
  return result;
}

// A `rules` function from stretches quantized their own way: [[start, end, mode]], mode 0 = as played.
// As played is written as closely as easy reading allows: 16ths and triplets, or with 5s and 7s too when "Notate
// in even subdivisions" is off (`even` false).
export function spanRules(spans, even = true) {
  spans = [...(spans || [])].sort(byTuple);
  if (!spans.length) return null;
  return (seconds) => {
    for (const [start, end, mode] of spans) {
      if (start - 1e-6 <= seconds && seconds < end) return mode === 0 ? [4, even] : [mode, true];
    }
    return null;
  };
}

// [letter, alter, octave] for MusicXML, spelled for the key signature (and the chord there, `hint`).
export function spelling(midi, key, hint = null) {
  const [step] = spell(midi, key, hint);
  const letter = mod(step, 7), octave = floorDiv(step, 7);
  const alter = midi - (12 * (octave + 1) + NATURAL_SEMITONES[letter]);
  return [LETTERS[letter], alter, octave];
}

// Split a length in ticks into written note values (tied together). With `even`, only triplets among tuplets.
export function pieces(length, even = true) {
  const result = [];
  let left = length;
  while (left > 0) {
    const value = VALUES.find(([beats, , , tuplet]) => !(even && tuplet && tuplet[0] !== 3) && pyRound(beats * DIVISIONS) <= left);
    if (!value) {
      leftover(result, left, "32nd");
      break;
    }
    const ticks = pyRound(value[0] * DIVISIONS);
    result.push([ticks, value[1], value[2], value[3]]);
    left -= ticks;
  }
  return result;
}

// What's left below the shortest value goes with the last piece.
function leftover(result, left, name) {
  if (result.length) result[result.length - 1] = [result[result.length - 1][0] + left, ...result[result.length - 1].slice(1)];
  else result.push([left, name, 0, null]);
}

// Chords and rests for one staff: [[start, length, [midi...]]], with [] for a rest.
export function staffEvents(notes, total) {
  const chords = new Map();
  for (const [on, off, midi] of notes) {
    if (!chords.has(on)) chords.set(on, []);
    chords.get(on).push([off, midi]);
  }
  const events = [];
  let time = 0;
  const starts = [...chords.keys()].sort((a, b) => a - b);
  starts.forEach((start, index) => {
    if (start < time) return;   // a chord still sounding
    if (start > time) events.push([time, start - time, []]);
    let end = Math.min(...chords.get(start).map(([off]) => off));
    if (index + 1 < starts.length) end = Math.min(end, starts[index + 1]);
    events.push([start, Math.max(1, end - start), [...new Set(chords.get(start).map(([, midi]) => midi))].sort((a, b) => a - b)]);
    time = start + Math.max(1, end - start);
  });
  if (time < total) events.push([time, total - time, []]);
  return events;
}

// Tuplet values by how many share a beat: [beats, name, [actual, normal]].
export const TUPLET_VALUES = {
  3: [[2 / 3, "quarter", [3, 2]], [1 / 3, "eighth", [3, 2]]],
  6: [[1 / 3, "eighth", [3, 2]], [1 / 6, "16th", [3, 2]]],
  5: [[2 / 5, "eighth", [5, 4]], [1 / 5, "16th", [5, 4]]],
  7: [[2 / 7, "eighth", [7, 4]], [1 / 7, "16th", [7, 4]]],
};

// How many equal parts of a beat a time needs: 1, 2, 4, or a tuplet (3, 6, 5, 7).
function division(tick) {
  const offset = mod(tick, DIVISIONS);
  for (const parts of [1, 2, 4, 3, 6, 5, 7]) if (mod(offset * parts, DIVISIONS) === 0) return parts;
  return 4;
}

// Beats that need tuplets (a Map beat -> parts): any note or rest starting or ending off the even grid.
export function tupletBeats(items) {
  const beats = new Map();
  for (const [start, length] of items) {
    for (const tick of [start, start + length]) {
      const parts = division(tick);
      if (parts in TUPLET_VALUES) {
        // A time off the beat lies inside exactly one beat. 6 (16th triplets) covers 3 too.
        const beat = floorDiv(tick, DIVISIONS);
        const had = beats.get(beat);
        beats.set(beat, had === undefined || had === 3 ? parts : had);
      }
    }
  }
  return beats;
}

// Cut notes and rests at the edges of tuplet beats, so each tuplet beat is complete on its own.
// Items are [start, length, payload, continues]; a cut piece continues into the next.
export function splitForTuplets(items, beats) {
  const result = [];
  for (let [start, length, payload, continues] of items) {
    while (length > 0) {
      const beat = floorDiv(start, DIVISIONS);
      let part;
      if (beats.has(beat)) part = Math.min(length, (beat + 1) * DIVISIONS - start);
      else {   // up to the next tuplet beat, however far off a long rest finds it
        let following = null;
        const last = floorDiv(start + length - 1, DIVISIONS);
        for (let b = beat + 1; b <= last; b++) {
          if (beats.has(b)) {
            following = b;
            break;
          }
        }
        part = following === null ? length : Math.min(length, following * DIVISIONS - start);
      }
      result.push([start, part, payload, continues || part < length]);
      start += part;
      length -= part;
    }
  }
  return result;
}

// Written values in 6/8, 9/8 and 12/8, longest first, tied together.
function piecesCompound(length) {
  const result = [];
  let left = length;
  while (left > 0) {
    const value = COMPOUND_VALUES.find(([ticks]) => ticks <= left);
    if (!value) {
      leftover(result, left, "32nd");
      break;
    }
    result.push([value[0], value[1], value[2], null]);
    left -= value[0];
  }
  return result;
}

// Plain (non-tuplet) values only.
function piecesPlain(length) {
  const result = [];
  let left = length;
  while (left > 0) {
    const value = VALUES.find(([beats, , , tuplet]) => tuplet === null && pyRound(beats * DIVISIONS) <= left);
    if (!value) {
      leftover(result, left, "32nd");
      break;
    }
    const ticks = pyRound(value[0] * DIVISIONS);
    result.push([ticks, value[1], value[2], null]);
    left -= ticks;
  }
  return result;
}

// Note values for a span: tuplets inside a tuplet beat, plain values elsewhere. Given its bar (`barStart`, `bar`
// long), plain values are split by the beat as print does (rhythm.js), rests more strictly than notes.
export function writtenValues(start, length, beats, even = true, compound = false, barStart = null, bar = null, rest = false) {
  const parts = compound ? null : beats.get(floorDiv(start, DIVISIONS)) ?? null;
  const inOneBeat = parts && floorDiv(start + length - 1, DIVISIONS) === floorDiv(start, DIVISIONS);
  if (bar !== null && barStart !== null && !inOneBeat) {
    return plainPieces(start - barStart, length, bar, rest, compound).map(([t, n, d]) => [t, n, d, null]);
  }
  if (compound) return piecesCompound(length);
  if (inOneBeat) {
    const result = [];
    let left = length;
    while (left > 0) {
      const value = TUPLET_VALUES[parts].find(([beatsLong]) => pyRound(beatsLong * DIVISIONS) <= left);
      if (!value) {
        leftover(result, left, "16th");
        break;
      }
      const ticks = pyRound(value[0] * DIVISIONS);
      result.push([ticks, value[1], 0, value[2]]);
      left -= ticks;
    }
    return result;
  }
  return piecesPlain(length);
}

// Cut notes and rests at bar lines. `bar` is a bar's length, or a sorted array of bar starts.
function splitAtBars(events, bar) {
  const starts = Array.isArray(bar) ? bar : null;
  const result = [];
  for (let [start, length, pitches] of events) {
    while (length > 0) {
      let room;
      if (starts === null) room = bar - mod(start, bar);
      else {
        const index = bisectRight(starts, start);
        room = index < starts.length ? starts[index] - start : length;
      }
      const part = Math.min(length, room);
      result.push([start, part, pitches, length > part]);
      start += part;
      length -= part;
    }
  }
  return result;
}

// [[start, length]] for every measure. Without `barTicks` all are `bar` long; with them (bar line positions in
// ticks, from the beat) each bar is as long as the music made it, so time signature changes come through.
export function measuresOf(total, bar, barTicks, free = []) {
  if (!barTicks || !barTicks.length) {
    const result = [];
    for (let start = 0; start < total; start += bar) result.push([start, bar]);
    return result;
  }
  const marks = [...new Set(barTicks.filter((t) => t > 0 && t < total))].sort((a, b) => a - b);
  const last = marks.length > 1 ? marks[marks.length - 1] - marks[marks.length - 2] : bar;
  const edges = [0, ...marks];
  while (edges[edges.length - 1] < total) edges.push(edges[edges.length - 1] + last);
  const half = floorDiv(DIVISIONS, 2);
  const measures = [];
  for (let i = 0; i + 1 < edges.length; i++) {
    let a = edges[i];
    const b = edges[i + 1];
    if (free.some(([f0, f1]) => Math.abs(a - f0) <= half && Math.abs(b - f1) <= half)) {
      measures.push([a, b - a]);   // beats left without bar lines: one measure, no bar lines inside
      continue;
    }
    // Where no beat was followed, bars of the usual length fill the gap. A bar less than two bars long is one bar,
    // written with its own time signature (a five-beat bar stays one bar of 5/4).
    while (b - a >= 2 * bar - half) {
      measures.push([a, bar]);
      a += bar;
    }
    measures.push([a, b - a]);
  }
  return measures;
}

// A MusicXML score on a grand staff, or on one staff when `clef` is "treble" or "bass". Options as the desktop's
// music_xml, in camelCase:
// bars: false gives the notes alone, unmeasured. writtenOctave: 12 writes guitar or bass an octave above how it
// sounds, with clefs marked. chords: [[seconds, label]], written as harmony and used to spell notes. transpose:
// [semitones, diatonic steps] for a transposing instrument. tab: "both" (staff and tab) or "only", tabTuning (string
// 1 first), tabStrings [[seconds, sounding midi, string]] chosen by the player. barTimes: seconds of every bar line,
// for bars of other lengths. keyChanges: [[seconds, fifths]]. rules: from spanRules. barLines: false hides them.
// fermatas: beat times of held chords. freeSpans: [[start, end]] seconds with no bar lines (one measure each).
export function musicXml(notes, grid, {
  title = "SlowDreamer", key = 0, perBar = 4, subdivision = 4, firstBar = 0, bars = true, bpm = null, even = true, swing = true,
  writtenOctave = 0, chords = null, clef = null, compound = false, transpose = null, tab = null, tabStrings = null,
  tabTuning = null, barTimes = null, keyChanges = null, rules = null, barLines = true, fermatas = null, freeSpans = null,
} = {}) {
  const D = DIVISIONS, HALF = floorDiv(D, 2);
  const [ticks, tickOf] = quantize(notes.map((n) => [n[0], n[1], n[2] + writtenOctave]), grid, subdivision, firstBar, perBar,
    even, swing, true, compound, rules);
  const octaveChange = writtenOctave ? "<clef-octave-change>-1</clef-octave-change>" : "";
  let total = ticks.reduce((most, [, off]) => Math.max(most, off), 0);
  const bar0 = bars ? perBar * D : Math.max(1, total + mod(-total, D));
  total = Math.max(bar0, total + mod(-total, bar0));
  const freeTicks = bars ? (freeSpans || []).map(([a, b]) => [tickOf(a), tickOf(b)]) : [];
  const measures = measuresOf(total, bar0, bars ? (barTimes || []).map(tickOf) : null, freeTicks);
  const unbarred = new Set();
  measures.forEach(([a, length], i) => {
    if (freeTicks.some(([f0, f1]) => Math.abs(a - f0) <= HALF && Math.abs(a + length - f1) <= HALF)) unbarred.add(i);
  });
  total = measures[measures.length - 1][0] + measures[measures.length - 1][1];
  const starts = measures.map(([start]) => start);
  const changes = (keyChanges || []).map(([t, k]) => [tickOf(t), k]).sort(byTuple);
  // Notes outside the key are named as the chord symbol there spells them (A flat in Fm7, G sharp in E7).
  const chordTicks = (chords || []).map(([t, label]) => [tickOf(t), label]).sort(byTuple);
  const chordStarts = chordTicks.map(([tick]) => tick);
  const hintAt = (tick, midi) => {
    const i = bisectRight(chordStarts, tick + floorDiv(D, 8)) - 1;
    return i >= 0 ? chordHint(chordTicks[i][1], mod(midi, 12)) : null;
  };
  // The chord held at each fermata: the last note to start at (or just after) its beat.
  const onsets = notes.map((n) => n[0]).sort((a, b) => a - b);
  const fermataTicks = new Set();
  for (const t of fermatas || []) {
    const i = bisectRight(onsets, t + 0.12) - 1;
    if (i >= 0) fermataTicks.add(tickOf(onsets[i]));
  }
  const marked = new Set();
  // The key from the measure holding the change on.
  const keyAt = (tick) => {
    let found = key;
    for (const [when, changed] of changes) {
      if (starts[Math.max(0, bisectRight(starts, when) - 1)] <= tick) found = changed;
    }
    return found;
  };
  const staves = new Map(tab === "both" ? [[1, [...ticks]], [2, [...ticks]]]
    : clef || tab ? [[1, [...ticks]]] : [[1, ticks.filter((n) => n[2] >= 60)], [2, ticks.filter((n) => n[2] < 60)]]);
  const parts = new Map();
  for (const [staff, staffNotes] of staves) {
    const split = splitAtBars(staffEvents(staffNotes, total), [...starts.slice(1), total]);
    const beats = compound ? new Map() : tupletBeats(split);   // three to a beat is what these meters are, not a tuplet
    parts.set(staff, [splitForTuplets(split, beats), beats]);
  }
  const out = ['<?xml version="1.0" encoding="UTF-8"?>',
    '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">',
    '<score-partwise version="4.0">',
    `<work><work-title>${escapeXml(title)}</work-title></work>`,
    "<identification><encoding><software>SlowDreamer</software></encoding></identification>",
    '<part-list><score-part id="P1"><part-name>Notes</part-name></score-part></part-list>',
    '<part id="P1">'];
  const tied = new Map([[1, new Set()], [2, new Set()]]);
  const places = new Map();
  if (tab) {
    tabTuning = [...(tabTuning && tabTuning.length ? tabTuning : OPEN_STRINGS)];
    const tabStaff = tab === "both" ? 2 : 1;
    const events = parts.get(tabStaff)[0].filter(([, , pitches]) => pitches.length).map(([start, , pitches]) => [start, pitches]);
    // The strings the player chose on screen, by where each note is written.
    const forced = events.map(() => new Map());
    const eventTicks = events.map(([start]) => start);
    for (const [seconds, midi, string] of tabStrings || []) {
      const tick = tickOf(seconds);
      const i = bisectLeft(eventTicks, tick);
      const near = [i - 1, i, i + 1].filter((k) => k >= 0 && k < events.length && events[k][1].includes(midi + writtenOctave)
        && Math.abs(eventTicks[k] - tick) <= HALF);
      if (near.length) {
        const k = near.reduce((a, b) => (Math.abs(eventTicks[b] - tick) < Math.abs(eventTicks[a] - tick) ? b : a));
        forced[k].set(midi, string);
      }
    }
    const found = fingerings(events.map(([, pitches]) => pitches.map((p) => p - writtenOctave)), forced, tabTuning);
    events.forEach(([start], k) => {
      for (const [midi, spot] of found[k]) places.set(`${start},${midi + writtenOctave}`, spot);
    });
  }
  const harmonies = new Map();
  if (bars && chords && chords.length) {
    for (const [seconds, label] of chords) {
      const tick = tickOf(seconds);
      if (tick >= 0 && tick < total) {
        const index = bisectRight(starts, tick) - 1;
        if (!harmonies.has(index)) harmonies.set(index, new Map());
        harmonies.get(index).set(tick - starts[index], label);
      }
    }
  }
  const meter = (length) => {
    const beatsLong = Math.max(1, floorDiv(length, D));
    return compound ? [beatsLong * 3, 8] : [beatsLong, 4];
  };
  const sameMeter = (a, b) => a !== null && b !== null && a[0] === b[0] && a[1] === b[1];
  // A short first bar is a pickup: it carries the next bar's time signature, as in print.
  const pickup = bars && measures.length > 1 && measures[0][1] < measures[1][1];
  let shownMeter = null, shownKey = key;
  measures.forEach(([barStart, bar], measure) => {
    const number = measure + (pickup ? 0 : 1);
    out.push(`<measure number="${number}"` + (pickup && measure === 0 ? ' implicit="yes"' : "") + ">");
    const thisMeter = meter(pickup && measure === 0 ? measures[1][1] : bar);
    const thisKey = keyAt(barStart);
    if (measure > 0 && bars && (!sameMeter(thisMeter, shownMeter) || thisKey !== shownKey)) {
      // An unbarred stretch's own length, and the usual one back after it, aren't printed: only the beats show.
      const hidden = unbarred.has(measure)
        || (unbarred.has(measure - 1) && sameMeter(thisMeter, meter(measure > 1 ? measures[measure - 2][1] : bar)));
      const printTime = hidden ? ' print-object="no"' : "";
      out.push("<attributes>" + (thisKey !== shownKey ? `<key><fifths>${thisKey}</fifths></key>` : "")
        + (!sameMeter(thisMeter, shownMeter) ? `<time${printTime}><beats>${thisMeter[0]}</beats><beat-type>${thisMeter[1]}</beat-type></time>` : "")
        + "</attributes>");
    }
    shownMeter = thisMeter;
    shownKey = thisKey;
    if (measure === 0) {
      const [upper, lower] = thisMeter;
      const time = bars ? `<time><beats>${upper}</beats><beat-type>${lower}</beat-type></time>` : "<time><senza-misura/></time>";
      const trebleClef = `<sign>G</sign><line>2</line>${octaveChange}`, bassClef = `<sign>F</sign><line>4</line>${octaveChange}`;
      const details = tab ? tabDetails(tabTuning) : "";
      const tabClef = (n) => `<clef number="${n}"><sign>TAB</sign><line>5</line></clef><staff-details number="${n}"><staff-lines>${tabTuning.length}</staff-lines>${details}</staff-details>`;
      const clefs = tab === "both" ? `<staves>2</staves><clef number="1">${trebleClef}</clef>` + tabClef(2)
        : tab === "only" ? tabClef(1)
          : clef ? `<clef>${clef === "treble" ? trebleClef : bassClef}</clef>`
            : `<staves>2</staves><clef number="1">${trebleClef}</clef><clef number="2">${bassClef}</clef>`;
      // Written for a transposing instrument: notation programs still play it at the right pitch.
      const sounding = transpose ? `<transpose><diatonic>${-transpose[1]}</diatonic><chromatic>${-transpose[0]}</chromatic></transpose>` : "";
      out.push(`<attributes><divisions>${compound ? COMPOUND_QUARTER : D}</divisions><key><fifths>${thisKey}</fifths></key>${time}${clefs}${sounding}</attributes>`);
      if (bpm) {
        const dot = compound ? "<beat-unit-dot/>" : "";
        out.push(`<direction placement="above"><direction-type><metronome><beat-unit>quarter</beat-unit>${dot}`
          + `<per-minute>${pyRound(bpm)}</per-minute></metronome></direction-type>`
          + `<sound tempo="${pyRound(compound ? bpm * 1.5 : bpm)}"/></direction>`);
      }
    }
    for (const [offset, label] of [...(harmonies.get(measure) || new Map())].sort((a, b) => a[0] - b[0])) {
      out.push(harmonyXml(label, offset));
    }
    for (const staff of staves.keys()) {
      const onTab = tab === "only" || (tab === "both" && staff === 2);
      if (staff === 2) out.push(`<backup><duration>${bar}</duration></backup>`);
      const [staffParts, beats] = parts.get(staff);
      for (const [start, length, pitches, continues] of staffParts) {
        if (!(barStart <= start && start < barStart + bar)) continue;
        const written = writtenValues(start, length, beats, even, compound, barStart, bar, !pitches.length);
        written.forEach(([piece, name, dots, tuplet], number) => {
          const lastPiece = number === written.length - 1;
          (pitches.length ? pitches : [null]).forEach((midi, chordIndex) => {
            const note = ["<note>"];
            if (chordIndex) note.push("<chord/>");
            if (midi === null) note.push("<rest/>");
            else {
              const [letter, alter, octave] = spelling(midi, thisKey, hintAt(start, midi - writtenOctave));
              note.push(`<pitch><step>${letter}</step>` + (alter ? `<alter>${alter}</alter>` : "") + `<octave>${octave}</octave></pitch>`);
            }
            note.push(`<duration>${piece}</duration>`);
            const startsTie = midi !== null && (!lastPiece || continues);
            const endsTie = midi !== null && (number > 0 || tied.get(staff).has(midi));
            if (endsTie) note.push('<tie type="stop"/>');
            if (startsTie) note.push('<tie type="start"/>');
            note.push(`<voice>${staff}</voice><type>${name}</type>` + "<dot/>".repeat(dots));
            if (tuplet) {
              note.push(`<time-modification><actual-notes>${tuplet[0]}</actual-notes>`
                + `<normal-notes>${tuplet[1]}</normal-notes></time-modification>`);
            }
            note.push(`<staff>${staff}</staff>`);
            const spot = onTab && midi !== null ? places.get(`${start},${midi}`) : undefined;
            const fermata = midi !== null && number === 0 && chordIndex === 0 && fermataTicks.has(start) && !marked.has(`${start},${staff}`);
            if (fermata) marked.add(`${start},${staff}`);
            if (startsTie || endsTie || spot || fermata) {
              note.push("<notations>" + (endsTie ? '<tied type="stop"/>' : "")
                + (startsTie ? '<tied type="start"/>' : "")
                + (fermata && staff === 1 ? '<fermata type="upright"/>' : fermata ? '<fermata type="inverted"/>' : "")
                + (spot ? `<technical><string>${spot[0]}</string><fret>${spot[1]}</fret></technical>` : "")
                + "</notations>");
            }
            note.push("</note>");
            out.push(note.join(""));
          });
        });
        tied.set(staff, continues ? new Set(pitches) : new Set());
      }
    }
    if ((!bars && measure === measures.length - 1) || (bars && !barLines && measure < measures.length - 1)) {
      out.push('<barline location="right"><bar-style>none</bar-style></barline>');
    }
    out.push("</measure>");
  });
  out.push("</part></score-partwise>");
  return out.join("\n");
}

// MIDI

export const TICKS_PER_BEAT = 480;

function variableLength(value) {
  const data = [value & 0x7f];
  value >>= 7;
  while (value) {
    data.unshift((value & 0x7f) | 0x80);
    value >>= 7;
  }
  return data;
}

const be32 = (n) => [(n >>> 24) & 255, (n >>> 16) & 255, (n >>> 8) & 255, n & 255];

// A standard MIDI file of notes given as [start seconds, end seconds, midi note, velocity 1-127].
export function writeMidi(notes, bpm = null, channel = 0, perBar = 4, origin = null, power = 2) {
  bpm = bpm || 120.0;
  const ticksPerSecond = TICKS_PER_BEAT * bpm / 60.0;
  const events = [];
  if (origin === null) origin = notes.length ? Math.min(...notes.map((note) => note[0])) : 0.0;
  for (const [start, end, midi, velocity] of notes) {
    const on = pyRound((start - origin) * ticksPerSecond);
    const off = Math.max(on + 1, pyRound((end - origin) * ticksPerSecond));
    events.push([on, 1, [0x90 | channel, midi, Math.max(1, Math.min(127, Math.trunc(velocity)))]]);
    events.push([off, 0, [0x80 | channel, midi, 0]]);
  }
  events.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const tempo = Math.trunc(60000000 / bpm);
  const track = [...variableLength(0), 0xff, 0x51, 0x03, (tempo >> 16) & 255, (tempo >> 8) & 255, tempo & 255,
    ...variableLength(0), 0xff, 0x58, 0x04, perBar, power, 24, 8];
  let position = 0;
  for (const [tick, , message] of events) {
    track.push(...variableLength(tick - position), ...message);
    position = tick;
  }
  track.push(...variableLength(0), 0xff, 0x2f, 0x00);
  const head = [0x4d, 0x54, 0x68, 0x64, ...be32(6), 0, 0, 0, 1, TICKS_PER_BEAT >> 8, TICKS_PER_BEAT & 255];
  return new Uint8Array([...head, 0x4d, 0x54, 0x72, 0x6b, ...be32(track.length), ...track]);
}

// MIDI on a steady grid at `bpm`, so a notation program shows the right bars.
export function quantizedMidi(notes, grid, bpm, {
  perBar = 4, subdivision = 4, firstBar = 0, velocity = 90, even = true, swing = true, compound = false, rules = null,
} = {}) {
  const ticks = quantize(notes.map((n) => [n[0], n[1], n[2]]), grid, subdivision, firstBar, perBar, even, swing, false, compound, rules);
  const steady = new Grid(null, bpm);
  const timed = ticks.map(([on, off, midi]) => [steady.secondsOf(on / DIVISIONS), steady.secondsOf(off / DIVISIONS), midi, velocity]);
  if (compound) return writeMidi(timed, bpm * 1.5, 0, perBar * 3, 0.0, 3);   // MIDI counts quarter notes: three eighths make the beat
  return writeMidi(timed, bpm, 0, perBar, 0.0);
}

// MIDI as played: notes [start, end, midi, confidence 0-1], louder the surer, as the desktop's export.
export function playedMidi(notes, bpm = null) {
  return writeMidi(notes.map((n) => [n[0], n[1], n[2], 30 + Math.trunc(Math.min(n[3], 1.0) * 97)]), bpm);
}
