// The notes panel's Filters and Tuning menus, as the desktop's (src/ui/notes_panel.py: filter_notes, merge_held,
// tuning_reference, _work_out_notes, filter_part, set_part_notes, classical_tidy, drop_semitone_ghosts; src/features/
// instruments.py; drop_overtones from jazz_finder.py; measure_cents from worker.py). No page code: the page builds
// the menus from menuItems() and runs applyFilters whenever the notes or a switch change. Every filter starts off.
//
// Notes in: [start, end, midi, confidence, loudness?, speech?, cents?, attack?] (seconds). The desktop's notes carry
// all eight; the web's carry the first four, and a missing field counts as loud (1), not speech (0), in tune (0 cents)
// and with no attack measured (held repeats are joined, as the desktop did before attacks were measured).
// Notes out: [start, end, midi, confidence, loudness, centsOff], midi snapped to the recording's own tuning, centsOff
// how far the note was from that pitch (for Show true pitch).
import { FFT } from "./fft.js";

export const LOW = 21, HIGH = 108;
const NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
export const midiName = (midi) => `${NOTE_NAMES[midi % 12]}${Math.floor(midi / 12) - 1}`;

// ----- instruments (instruments.py) ------------------------------------------------------------------------------

// name: [lowest, highest, usual (above this is rare), written above sounding, sharps added]
const RANGES = {
  Violin: [55, 103, 88, 0, 0], Viola: [48, 93, 81, 0, 0], Cello: [36, 84, 76, 0, 0], "Double bass": [28, 67, 60, 0, 0],
  Guitar: [40, 88, 84, 12, 0], "Bass guitar": [28, 67, 60, 12, 0], Mandolin: [55, 91, 86, 0, 0],
  Flute: [60, 98, 93, 0, 0], Clarinet: [50, 94, 86, 2, 2], Oboe: [58, 91, 84, 0, 0], Bassoon: [34, 75, 69, 0, 0],
  "Soprano sax": [56, 88, 84, 2, 2], "Alto sax": [49, 81, 77, 9, 3], "Tenor sax": [44, 76, 72, 14, 2],
  "Baritone sax": [36, 69, 65, 21, 3], Trumpet: [52, 86, 82, 2, 2], "French horn": [34, 77, 72, 7, 1],
  Trombone: [40, 74, 69, 0, 0], Tuba: [28, 60, 55, 0, 0], Voice: [40, 84, 79, 0, 0], Piano: [21, 108, 108, 0, 0],
};
// Set instrument's order (owner, 17 Nov): the most common first; each inner list is one group of the menu.
export const SET_ORDER = [
  ["Piano", "Guitar", "Bass guitar", "Double bass"],
  ["Flute", "Clarinet", "Alto sax", "Tenor sax", "Soprano sax", "Baritone sax"],
  ["Trumpet", "Trombone", "French horn"],
  ["Voice", "Violin", "Viola", "Cello", "Mandolin", "Oboe", "Bassoon", "Tuba"],
];
export const ONE_NOTE_AT_A_TIME = new Set(["Flute", "Clarinet", "Alto sax", "Tenor sax", "Soprano sax", "Baritone sax",
  "Trumpet", "Trombone", "French horn", "Voice", "Oboe", "Bassoon", "Tuba"]);
export const BASSES = new Set(["Bass guitar", "Double bass"]);   // set as a bass: octave doubling and unlikely notes out
export const OCTAVE_UP = new Set(["Guitar", "Bass guitar", "Double bass"]);   // written an octave above how they sound

const instrument = (name, [low, high, usual, semitones, fifths]) => ({ name, low, high, usual, semitones, fifths });
export const INSTRUMENTS = SET_ORDER.flatMap((names, group) => names.map((name) => ({
  ...instrument(name, RANGES[name]), group,
  oneNote: ONE_NOTE_AT_A_TIME.has(name), bass: BASSES.has(name), octaveUp: OCTAVE_UP.has(name),
})));
export const BY_NAME = Object.fromEntries(INSTRUMENTS.map((i) => [i.name, i]));
export const ANY_INSTRUMENT = instrument("Any", [28, 100, 84, 0, 0]);   // for split parts, which may hold several

// What Set instrument changes in the filters (NotesPanel.set_instrument): only notes it can play; a bass also hides
// octave doubling and unlikely notes; winds, brass and voice are one note at a time over the whole score.
export function instrumentSettings(name) {
  const changes = { instrument: name || null, inRange: !!name };
  if (BASSES.has(name)) Object.assign(changes, { octaves: true, unlikely: true });
  if (ONE_NOTE_AT_A_TIME.has(name)) changes.single = [[0, 1e12]];
  return changes;
}

// ----- the switches ----------------------------------------------------------------------------------------------

// Every switch of the desktop's Filters and Tuning menus, with its defaults (reset_track: every filter off), plus
// the other things _work_out_notes reads. The "How the notes are found" ones are for the note finder, not used here.
export const FILTER_DEFAULTS = {
  hideDoubtful: 0,        // "Hide quiet and doubtful notes", 0-100 (0: off, every note found shows)
  ignoreLow: null,        // "Ignore notes lower than": a midi number, or null for Nothing
  ignoreHigh: null,       // "Ignore notes higher than"
  minLength: 0,           // "Ignore notes shorter than", ms
  octaves: false,         // "Hide octave doubling"
  unlikely: false,        // "Leave out unlikely notes" (main score: only with an instrument set)
  inRange: false,         // "Leave out notes the chosen instrument can't play" (hidden; Set instrument ticks it)
  instrument: null,       // the hidden instrument box: a name from INSTRUMENTS, or null for Any
  speech: false,          // "Ignore spoken voice" (needs each note's speech likelihood)
  slowMotion: true,       // "Listen in slow motion" (note finder)
  guitarFinder: false,    // "Use the note finder trained on solo guitar" (note finder)
  jazzFinder: false,      // "Use the note finder trained on jazz solos" (note finder)
  hornFinder: false,      // "Use the horn note finder (test)" (note finder)
  manualReference: null,  // Tuning "A =": cents from A 440 set by the player, or null to work it out
  showTruePitch: false,   // "Show true pitch"
  arrows: true,           // "Arrows on the staff"
  cents: false,           // "Cents numbers on the staff"
  color: false,           // "Color sharp and flat notes" (works without Show true pitch)
  markThreshold: 15,      // "Mark notes off by", cents
  // Not in the menus:
  transpose: 0,           // semitones the score is moved (main score only)
  single: null,           // Single note: [[start, end]] one note at a time, or null
  deleted: [],            // [[start, midi, part]] notes the player deleted (part null: the main score)
  classical: false,       // Classical beat finding's note tidy
  part: null,             // a split part's name ("bass", "piano"...): the part's filters (filter_part) instead
  partInstrument: null,   // the instrument set on that part (a bass always gets octave hiding and one line)
  reference: null,        // for a part: the main score's reference cents (the desktop uses the main score's)
};

// ----- small helpers ---------------------------------------------------------------------------------------------

// Python's round(): halves go to the even number.
export function pyRound(x) {
  const r = Math.round(x);
  return Math.abs(x % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r;
}

// Python's tuple order.
function lexical(a, b) {
  const n = Math.min(a.length, b.length);
  for (let i = 0; i < n; i++) if (a[i] !== b[i]) return a[i] < b[i] ? -1 : 1;
  return a.length - b.length;
}
const byStartPitch = (a, b) => a[0] - b[0] || a[2] - b[2];

// A web note filled out to the desktop's seven fields (eight with an attack).
function full(note) {
  const n = [note[0], note[1], note[2], note[3], note[4] ?? 1, note[5] ?? 0, note[6] ?? 0];
  if (note.length > 7 && note[7] != null) n.push(note[7]);
  return n;
}

// ----- filter_notes and friends (notes_panel.py) -----------------------------------------------------------------

export const REPEAT_ATTACK = 1.5;   // a repeat this much louder at its start is struck again

// One held note guessed as a row of repeats, or twice at once, joined back up (merge_held).
export function mergeHeld(events, gap = 0.06) {
  const byPitch = new Map();
  for (const event of [...events].sort(lexical)) {
    if (!byPitch.has(event[2])) byPitch.set(event[2], []);
    const run = byPitch.get(event[2]);
    if (run.length) {
      const last = run[run.length - 1];
      const sameMoment = Math.abs(event[0] - last[0]) < 0.05;
      const struckAgain = event.length > 7 && event[7] >= REPEAT_ATTACK;
      if (sameMoment || (event[0] - last[1] <= gap && !struckAgain)) {
        run[run.length - 1] = [last[0], Math.max(last[1], event[1]), last[2], Math.max(last[3], event[3]),
          Math.max(last[4], event[4]), Math.max(last[5], event[5]), last[6], ...last.slice(7, 8)];
        continue;
      }
    }
    run.push(event);
  }
  return [...byPitch.values()].flat().sort(lexical);
}

// The recording's own tuning in cents from A 440, and whether that looks reliable: [cents, reliable].
// Needs each note's cents; without them (fewer than 8 measured) it is A 440.
export function referenceCents(notes) {
  const cents = [];
  for (const n of notes) {
    const c = n[6] ?? 0;
    if (n.length > 6 && n[6] != null && n[1] - n[0] >= 0.12 && Math.abs(c) < 60) cents.push(c);
  }
  if (cents.length < 8) return [0, true];
  let s = 0, c = 0;
  for (const x of cents) {
    const angle = (x / 100) * 2 * Math.PI;
    s += Math.sin(angle);
    c += Math.cos(angle);
  }
  s /= cents.length;
  c /= cents.length;
  return [(Math.atan2(s, c) / (2 * Math.PI)) * 100, Math.hypot(s, c) > 0.55];
}

// The Filters menu's note choices (filter_notes, always with filters on now). sensitivity 100 hides nothing.
export function filterNotes(events, sensitivity = 100, lowest = LOW, highest = HIGH, reduceOctaves = false,
  minLength = 0, ignoreSpeech = false) {
  if (!events.length) return [];
  const reference = events.reduce((m, e) => Math.max(m, e[4]), -Infinity) || 1;
  let confidence, gate;
  if (sensitivity >= 100) [confidence, gate] = [0, reference * 0.001];   // only true silence goes
  else {
    confidence = 0.6 - (0.4 * sensitivity) / 100;
    gate = reference * 10 ** ((-18 - (36 * sensitivity) / 100) / 20);
  }
  let kept = mergeHeld(events.filter((e) => e[3] >= confidence && e[4] >= gate && lowest <= e[2] && e[2] <= highest
    && !(ignoreSpeech && e[5] > 0.5)));
  kept = kept.filter((e) => e[1] - e[0] >= minLength);
  if (!reduceOctaves) return kept;
  const byPitch = new Map();
  for (const e of kept) {
    if (!byPitch.has(e[2])) byPitch.set(e[2], []);
    byPitch.get(e[2]).push(e);
  }
  // An octave or two above a note nearly as loud, sounding over most of it: a doubling.
  return kept.filter(([start, end, midi, , loud]) => ![midi - 12, midi - 24].some((below) => (byPitch.get(below) || [])
    .some((o) => Math.min(end, o[1]) - Math.max(start, o[0]) > 0.5 * (end - start) && o[4] >= loud * 0.7)));
}

// Only the notes the instrument can play.
export const inRange = (notes, inst) => notes.filter((n) => inst.low <= n[2] && n[2] <= inst.high);

// A note outside the instrument's usual range sounding with a normal one two octaves or more away is left out
// (overtones show up far above what is played).
export function dropUnlikely(notes, inst, longest = 8.0) {
  if (notes.length < 2) return [...notes];
  const sorted = [...notes].sort((a, b) => a[0] - b[0]);
  const starts = sorted.map((n) => n[0]);
  const normal = (m) => inst.low <= m && m <= inst.usual;
  const search = (x) => {   // numpy searchsorted, left
    let lo = 0, hi = starts.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (starts[mid] < x) lo = mid + 1; else hi = mid;
    }
    return lo;
  };
  return notes.filter(([begin, end, midi]) => {
    if (normal(midi)) return true;
    const first = search(begin - longest), last = search(end);
    for (let i = first; i < last; i++) {
      const o = sorted[i];
      const overlap = Math.min(o[1], end) - Math.max(o[0], begin);
      if (normal(o[2]) && Math.abs(o[2] - midi) >= 24 && overlap >= 0.5 * (end - begin)) return false;
    }
    return true;
  });
}

// A bass part: one note at a time and in bass range (single_line). What else is heard leaked in.
export function singleLine(notes, highest = 67) {
  const kept = [];
  for (const n of notes.filter((n) => n[2] <= highest).sort(byStartPitch)) {
    if (kept.length && n[0] - kept[kept.length - 1][0] < 0.08) continue;   // struck together: the lowest is the bass
    kept.push(n);
  }
  return kept;
}

// Single note (owner, 15 Nov): the likeliest note at each moment, for an instrument that plays one at a time.
// spans [[start, end]] limits it to those stretches (null: everywhere). Notes need loudness at [4].
export function oneNoteAtATime(notes, spans = null, together = 0.06, blip = 0.045) {
  notes = [...notes].sort(byStartPitch);
  if (!notes.length) return [];
  if (spans != null) {
    spans = [...spans].sort(lexical);
    const inside = (n) => spans.some(([a, b]) => a - 1e-6 <= n[0] && n[0] < b);
    const chosen = notes.filter(inside), others = notes.filter((n) => !inside(n));
    return [...others, ...oneNoteAtATime(chosen, null, together, blip)].sort(byStartPitch);
  }
  const loudest = notes.reduce((m, n) => Math.max(m, n[4] ?? 1), -Infinity) || 1;
  // Likelier: more confident, louder, and lasting (a 20 ms blip rarely is the note being played).
  const score = (n) => n[3] * (Math.max(n[4] ?? 1, 1e-9) / loudest) ** 0.5 * Math.min(1, (n[1] - n[0]) / 0.1) ** 0.5;
  const pick = (group) => {
    let best = group[0];
    for (const n of group) if (score(n) > score(best)) best = n;
    for (const n of [...group].sort((a, b) => a[2] - b[2])) {   // the lowest the best could be an overtone of
      if (n[2] < best[2] && [12, 19, 24].includes(best[2] - n[2]) && score(n) >= 0.5 * score(best)) return n;
    }
    return best;
  };
  const picked = [];
  let group = [notes[0]];
  for (const n of notes.slice(1)) {
    if (n[0] - group[0][0] < together) group.push(n);
    else {
      picked.push(pick(group));
      group = [n];
    }
  }
  picked.push(pick(group));
  const line = [];
  for (const n of picked) {
    const held = line[line.length - 1];
    if (held && n[0] < held[1]) {
      if (score(n) < 0.6 * score(held)) continue;   // a ghost under a held note
      line[line.length - 1] = [held[0], Math.max(held[0] + 0.01, n[0]), ...held.slice(2)];
    }
    line.push(n);
  }
  return line.filter((n, i) => {
    const after = line[i + 1];
    return !(after && n[1] - n[0] < blip && after[0] - n[1] < 0.03 && Math.abs(after[2] - n[2]) <= 2
      && score(n) <= score(after));   // sliding into the next note
  });
}

export const LATE_DOUBLING = 0.3, HEARD_AGAIN = 0.35, FILL_GAP = 0.4;

// Classical note tidy: a note heard twice in a row is one note, a chord note heard a moment late starts with its
// chord, and a note is written up to the next on its staff when let go just before it.
export function classicalTidy(notes) {
  const kept = [];
  for (let note of [...notes].sort(lexical)) {
    const recent = kept.slice(-40);
    if (recent.some((o) => o[2] === note[2] && note[0] - o[0] > 0 && note[0] - o[0] <= HEARD_AGAIN && o[1] > note[0] - 0.02)) continue;
    const chord = recent.filter((o) => note[0] - o[0] >= 0 && note[0] - o[0] <= LATE_DOUBLING && o[1] > note[0]);
    if (chord.length && chord.some((o) => o[2] % 12 === note[2] % 12 && o[2] !== note[2])) {
      note = [Math.min(...chord.map((o) => o[0])), ...note.slice(1)];
    }
    kept.push(note);
  }
  kept.sort(lexical);
  const starts = { true: [], false: [] };
  for (const n of kept) starts[n[2] >= 60].push(n[0]);
  return kept.map((n) => {
    const line = starts[n[2] >= 60];
    let i = 0;
    while (i < line.length && line[i] <= n[0] + 0.05) i++;   // bisect_right
    return i < line.length && n[1] < line[i] && line[i] <= n[1] + FILL_GAP ? [n[0], line[i], ...n.slice(2)] : n;
  });
}

// Leave out the notes the player deleted from this score (part null) or instrument.
export function withoutDeleted(notes, deleted, part, transpose) {
  const gone = (deleted || []).filter((d) => (d.length > 2 ? d[2] : null) === part);
  if (!gone.length) return notes;
  const offset = part == null ? transpose : 0;
  return notes.filter((n) => !gone.some(([start, midi]) => Math.abs(n[0] - start) < 0.03 && n[2] - offset === midi));
}

// ----- ghosts and overtones (used when writing the notes) --------------------------------------------------------

export const SEMITONE_LIKENESS = 0.85;
const strength = (n) => (n.length > 4 ? n[3] * Math.max(n[4], 1e-9) ** 0.5 : n[3]);

// Two notes a semitone apart starting together are nearly always one note heard twice: the weaker goes unless it's
// nearly as strong (drop_semitone_ghosts). The desktop runs it on each chord (together 1.0) and on exported notes.
export function dropSemitoneGhosts(notes, together = 0.04) {
  notes = [...notes].sort(byStartPitch);
  const gone = new Set();
  for (let i = 0; i < notes.length; i++) {
    for (let j = i + 1; j < notes.length; j++) {
      const a = notes[i], b = notes[j];
      if (b[0] - a[0] > together) break;
      if (Math.abs(a[2] - b[2]) === 1 && !gone.has(i) && !gone.has(j)) {
        const [weak, strong] = strength(a) < strength(b) ? [i, j] : [j, i];
        if (strength(notes[weak]) < SEMITONE_LIKENESS * strength(notes[strong])) gone.add(weak);
      }
    }
  }
  return gone.size ? notes.filter((_, k) => !gone.has(k)) : notes;
}

export const OVERTONES = [12, 19, 24], GHOST_START = 0.08;

// Of two notes an octave, a twelfth or two octaves apart starting together, the one inside the other most of its
// length goes when the finder is less sure of it (drop_overtones; the desktop's jazz finder does this).
export function dropOvertones(notes) {
  return notes.filter((note, k) => !notes.some((other, j) => {
    const gap = note[2] - other[2];
    if (j === k || !OVERTONES.includes(Math.abs(gap)) || Math.abs(other[0] - note[0]) > GHOST_START) return false;
    const inside = Math.min(note[1], other[1]) - Math.max(note[0], other[0]);
    return inside >= 0.6 * (note[1] - note[0]) && lexical([note[3], note[2]], [other[3], other[2]]) < 0;
  }));
}

// ----- the whole thing -------------------------------------------------------------------------------------------

// Snapped to the nearest of the 12 pitches around the recording's tuning: [start, end, midi, conf, loud, centsOff].
function snapped(notes, reference, transpose) {
  return notes.map((n) => {
    const truePitch = n[2] + (n[6] - reference) / 100;
    const midi = pyRound(truePitch);
    return [n[0], n[1], Math.max(0, Math.min(127, midi + transpose)), n[3], n[4], (truePitch - midi) * 100];
  });
}

const between = (notes, low, high) => notes.filter((n) => (low == null || n[2] >= low) && (high == null || n[2] <= high));

// The notes to show, and the tuning: {notes, reference, reliable}. Without options.part, the main score
// (_work_out_notes); with it, a split part (filter_part, then set_part_notes).
export function applyFilters(notes, options = {}) {
  const o = { ...FILTER_DEFAULTS, ...options };
  const events = notes.map(full);
  const sensitivity = 100 - o.hideDoubtful;
  const [auto, reliable] = referenceCents(events);
  if (o.part != null) {
    const bass = o.part === "bass" || BASSES.has(o.partInstrument);
    let kept = filterNotes(events, sensitivity, LOW, HIGH, o.octaves || bass, o.minLength / 1000, o.speech);
    kept = between(kept, o.ignoreLow, o.ignoreHigh);
    if (bass) kept = singleLine(kept);
    else if (o.unlikely) kept = dropUnlikely(kept, ANY_INSTRUMENT);
    if (o.single != null) kept = oneNoteAtATime(kept, o.single);
    const reference = o.manualReference ?? o.reference ?? auto;
    kept = snapped(between(kept, o.ignoreLow, o.ignoreHigh), reference, 0);
    return { notes: withoutDeleted(kept, o.deleted, o.part, 0), reference, reliable };
  }
  const kept = filterNotes(events, sensitivity, LOW, HIGH, o.octaves, o.minLength / 1000, o.speech);
  const reference = o.manualReference ?? auto;
  let out = between(snapped(kept, reference, o.transpose), o.ignoreLow, o.ignoreHigh);
  const inst = o.instrument ? BY_NAME[o.instrument] : null;
  if (inst) {
    if (o.inRange) out = inRange(out, inst);
    if (o.unlikely) out = dropUnlikely(out, inst);
  }
  if (o.classical) out = classicalTidy(out);
  if (o.single != null) out = oneNoteAtATime(out, o.single);
  return { notes: withoutDeleted(out, o.deleted, null, o.transpose), reference, reliable };
}

// ----- tuning ----------------------------------------------------------------------------------------------------

export const hertzFromCents = (cents) => 440 * 2 ** (cents / 1200);
export const centsFromHertz = (hertz) => 1200 * Math.log2(hertz / 440);
// Retune track to 440: the fine pitch (cents) that cancels the recording's own tuning.
export const retuneCents = (reference) => -(reference || 0);

// The line above the A = box.
export function tuningText(reference, reliable, manual = null) {
  const hertz = hertzFromCents(reference).toFixed(1);
  if (manual != null) return `Your setting: A = ${hertz} Hz`;
  if (reliable) return `This recording's A: ${hertz} Hz`;
  return `A is unclear, about ${hertz} Hz. Adjust it below if notes look off.`;
}

export const SHARP_COLOR = "#e64553", FLAT_COLOR = "#1e66f5";

// Show true pitch for one filtered note (centsOff at [5]): {arrow: "↑" | "↓" | null, cents: "+23" | null,
// color: SHARP_COLOR | FLAT_COLOR | null}. The arrow is drawn in that note's colour right of the head, the cents
// number above it; color tints the head (and the piano roll's bar) on its own, without Show true pitch.
export function pitchMark(note, options = {}) {
  const o = { ...FILTER_DEFAULTS, ...options };
  const off = note.length > 5 ? note[5] : 0;
  const far = Math.abs(off) >= o.markThreshold;
  const shown = o.showTruePitch && far;
  return {
    arrow: shown && o.arrows ? (off > 0 ? "↑" : "↓") : null,
    cents: shown && o.cents ? `${off >= 0 ? "+" : "-"}${Math.abs(pyRound(off))}` : null,
    color: o.color && note.length > 5 && far ? (off > 0 ? SHARP_COLOR : FLAT_COLOR) : null,
  };
}

// How far a note is from its pitch, in cents from A 440 (worker.py measure_cents): the strongest frequency near the
// note in its samples (44100 Hz; the desktop reads its harmonic part), or the pitch bends' median for short notes.
// The desktop stores it rounded to 0.1 at [6].
export function measureCents(piece, midi, bends = [], rate = 44100) {
  const sorted = [...bends].sort((a, b) => a - b);
  const median = sorted.length ? (sorted[(sorted.length - 1) >> 1] + sorted[sorted.length >> 1]) / 2 : 0;
  const fallback = (median * 100) / 3;
  if (piece.length < Math.floor(rate / 16)) return fallback;
  if (piece.length > rate) {
    const middle = piece.length >> 1, half = Math.floor(rate / 2);
    piece = piece.slice(middle - half, middle + half);
  }
  const n = piece.length;
  const size = Math.max(8192, 2 ** Math.ceil(Math.log2(n * 2)));
  const input = new Float64Array(size);
  for (let i = 0; i < n; i++) input[i] = piece[i] * (n > 1 ? 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / (n - 1)) : 1);
  const re = new Float64Array(size / 2 + 1), im = new Float64Array(size / 2 + 1);
  new FFT(size).rfft(input, re, im);
  const spectrum = (k) => Math.log(Math.hypot(re[k], im[k]) + 1e-9);
  const expected = 440 * 2 ** ((midi - 69) / 12);
  const low = Math.floor((expected * 2 ** (-60 / 1200) * size) / rate);
  const high = Math.ceil((expected * 2 ** (60 / 1200) * size) / rate);
  if (low < 1 || high >= size / 2 || high <= low) return fallback;
  let peak = low;
  for (let k = low + 1; k <= high; k++) if (spectrum(k) > spectrum(peak)) peak = k;
  if (peak === low || peak === high) return fallback;   // no clear peak near this note
  const [left, centre, right] = [spectrum(peak - 1), spectrum(peak), spectrum(peak + 1)];
  const bend = (0.5 * (left - right)) / (left - 2 * centre + right);
  return 1200 * Math.log2(((peak + bend) * rate) / size / expected);
}

// ----- the menus -------------------------------------------------------------------------------------------------

// Notes to find one's way by in the Ignore lists: the lowest note each instrument sounds, and middle C.
export const LANDMARKS = {
  28: "lowest bass string", 37: "lowest baritone sax note", 40: "lowest guitar string, lowest trombone note",
  44: "lowest tenor sax note", 49: "lowest alto sax note", 52: "lowest trumpet note", 56: "lowest soprano sax note",
  60: "middle C",
};
const noteChoices = () => [{ value: null, label: "Nothing" }, ...Array.from({ length: 85 }, (_, i) => {
  const midi = 24 + i;
  return { value: midi, label: LANDMARKS[midi] ? `${midiName(midi)}   (${LANDMARKS[midi]})` : midiName(midi) };
})];

// The Filters and Tuning menus, top to bottom, in the desktop's words. Kinds: "check" and "choice" (choices:
// [{value, label}]) hold a FILTER_DEFAULTS key; "number" too (min, max, step, suffix; slider: a slider there);
// "heading" and "text" are plain lines; "button" is a command for the page; "tuningText" shows tuningText().
// Left out: the Smart filter (it needs the note finder run on altered copies).
export function menuItems() {
  return {
    filters: [
      { kind: "heading", label: "Which notes to show" },
      { key: "hideDoubtful", label: "Hide quiet and doubtful notes", kind: "number", min: 0, max: 100, step: 1, slider: true,
        tooltip: "Off at the far left: every note found shows. Further right hides quiet and doubtful notes." },
      { key: "ignoreLow", label: "Ignore notes lower than", kind: "choice", choices: noteChoices() },
      { key: "ignoreHigh", label: "Ignore notes higher than", kind: "choice", choices: noteChoices() },
      { key: "minLength", label: "Ignore notes shorter than", kind: "number", min: 0, max: 1000, step: 10, suffix: " ms" },
      { key: "octaves", label: "Hide octave doubling (a note an octave above a louder one)", kind: "check" },
      { key: "unlikely", label: "Leave out unlikely notes (a far-off note sounding with a normal one)", kind: "check" },
      { key: "speech", label: "Ignore spoken voice (may also hide some singing)", kind: "check" },
      { kind: "text", label: "Percussion is always ignored." },
      { kind: "heading", label: "How the notes are found" },
      { key: "slowMotion", label: "Listen in slow motion (catches fast notes; slower still for fast tempos)", kind: "check" },
      { key: "guitarFinder", label: "Use the note finder trained on solo guitar", kind: "check",
        tooltip: "Hears strummed chords far better, but only on guitar alone or a split guitar part: it misses other instruments." },
      { key: "jazzFinder", label: "Use the note finder trained on jazz solos", kind: "check",
        tooltip: "Hears a jazz solo (sax, trumpet, guitar and the like) in the full band: on solos it never learned from it "
          + "found more of the notes with far fewer false ones. Not for chords or a whole band's parts." },
      { key: "hornFinder", label: "Use the horn note finder (test)", kind: "check",
        tooltip: "Trained on horn solos (sax, trumpet) in the full band: on those it found more of the notes than the "
          + "Jazz finder (87% against 82%). It misses guitar: use the Jazz or Guitar finder for a guitar solo." },
      { key: "listenDeeper", label: "Listen deeper in the selection", kind: "button",
        tooltip: "Listens to the selected passage more slowly and carefully, to catch notes it missed. May add a few wrong ones." },
      { key: "findAgain", label: "Find the notes again", kind: "button", tooltip: "Starts note finding again if it was stopped" },
    ],
    tuning: [
      { kind: "tuningText", label: "" },
      { key: "manualReference", label: "A =", kind: "number", min: 380, max: 500, step: 0.1, suffix: " Hz", hertz: true,
        tooltip: "What A is tuned to in this recording. Change it if notes look a semitone off." },
      { key: "workOutAgain", label: "Work it out again", kind: "button" },
      { key: "retune", label: "Retune track to 440", kind: "button",
        tooltip: "Plays the recording at A = 440 Hz, to play along in standard tuning: the fine pitch (cents) is set "
          + "from this recording's A. The notes on the score don't change." },
      { key: "showTruePitch", label: "Show true pitch", kind: "check", tooltip: "Mark notes that are far from the 12 pitches" },
      { key: "arrows", label: "Arrows on the staff", kind: "check" },
      { key: "cents", label: "Cents numbers on the staff", kind: "check" },
      { key: "color", label: "Color sharp and flat notes", kind: "check" },
      { key: "markThreshold", label: "Mark notes off by", kind: "number", min: 5, max: 50, step: 1, suffix: " cents" },
    ],
  };
}
