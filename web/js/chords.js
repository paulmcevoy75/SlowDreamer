// Chord symbols guessed from the notes found, as the desktop's (src/features/chords.py), following the owner's rules.
//
// Each bar is looked at as a whole first (charts mostly have one chord a bar):
// - With chord instruments sounding, the bar's notes are matched to chord shapes, checked against the bass note.
//   In 4/4 a new chord on beat 3 is written only when that half clearly fits another chord better (SPLIT_MARGIN).
// - With little more than a bass, the bass on beats 1 and 3 is related to the key: beat 3 a 3rd or 6th away, or a
//   4th below, keeps the chord; a 4th above starts a new chord there. A 7th above the beat-1 note on beat 2 or 4
//   names the chord: a major 7th means major, a minor 7th dominant or minor.
// - A chord the same as the one before is not written again.
//
// Notes are [start, end, midi, ...] (seconds); beats are seconds; bars are the beat indexes of bar lines.

export const SHAPES = {   // name -> intervals above the root
  "": [0, 4, 7],
  m: [0, 3, 7],
  dim: [0, 3, 6],
  7: [0, 4, 7, 10],
  maj7: [0, 4, 7, 11],
  m7: [0, 3, 7, 10],
  "m7♭5": [0, 3, 6, 10],
  6: [0, 4, 7, 9],
  m6: [0, 3, 7, 9],
};
const SHAPE_ORDER = ["", "m", "dim", "7", "maj7", "m7", "m7♭5", "6", "m6"];   // as the desktop's dict
export const SHARP_NAMES = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"];
export const FLAT_NAMES = ["C", "D♭", "D", "E♭", "E", "F", "G♭", "G", "A♭", "A", "B♭", "B"];
// Chord quality on each degree of a major scale (semitones above the tonic).
const DIATONIC = { 0: "", 2: "m", 4: "m", 5: "", 7: "", 9: "m", 11: "dim" };
export const BASS_TOP = 55;   // notes below G3 count as the bass
export const SPLIT_MARGIN = 0.5;   // how much better (per unit of sound) beat 3's own chord must fit to be written

const mod = (a, n) => ((a % n) + n) % n;

// Spelled as lead sheets do: flats for D♭, E♭, A♭ and B♭ unless the key has many sharps.
export function noteName(pc, key) {
  pc = mod(pc, 12);
  const sharpFrom = { 1: 2, 3: 4, 6: -1, 8: 3, 10: 5 };   // use the sharp name from this many sharps in the key
  if (!(pc in sharpFrom)) return SHARP_NAMES[pc];
  if (pc === 6) return key <= -2 ? "G♭" : "F♯";
  return key >= sharpFrom[pc] ? SHARP_NAMES[pc] : FLAT_NAMES[pc];
}

function keyQuality(root, key) {
  const quality = DIATONIC[mod(root - mod(7 * key, 12), 12)];
  return quality === undefined ? null : quality;
}

const overlap = (note, start, end) => Math.max(0.0, Math.min(note[1], end) - Math.max(note[0], start));

// The bass note (MIDI) sounding at the start of a span, or null.
function bassAt(notes, start, end) {
  const early = start + 0.4 * (end - start);
  let low = null;
  for (const n of notes) if (n[2] < BASS_TOP && n[0] < early && n[1] > start + 0.02 && (low === null || n[2] < low)) low = n[2];
  return low;
}

function profile(notes, start, end) {
  const weights = new Float64Array(12);
  for (const n of notes) {
    const amount = overlap(n, start, end);
    if (amount <= 0) continue;
    // The melody (high) and the bass register count for less than the middle, where chords sit.
    weights[mod(n[2], 12)] += amount * (n[2] >= 48 && n[2] <= 74 ? 1.0 : 0.5);
  }
  return weights;
}

// numpy's sum of 12 numbers (eight running sums, then the rest), so totals agree with the desktop to the last bit.
function total12(w) {
  let sum = ((w[0] + w[1]) + (w[2] + w[3])) + ((w[4] + w[5]) + (w[6] + w[7]));
  for (let i = 8; i < 12; i++) sum += w[i];
  return sum;
}

// How much is sounding above the bass: with nothing there, the bass rules decide.
function upperWeight(notes, start, end, bass) {
  let sum = 0;
  for (const n of notes) if (bass === null || n[2] !== bass) sum += overlap(n, start, end);
  return sum;
}

// Every [root, shape] as rows: which pitch classes it holds, its third and fifth, and its fixed handicap.
const NAMES = [], MASKS = [], THIRDS = [], FIFTHS = [], HANDICAP = [];
for (let root = 0; root < 12; root++) {
  for (const shape of SHAPE_ORDER) {
    const intervals = SHAPES[shape];
    NAMES.push([root, shape]);
    MASKS.push(intervals.map((i) => (root + i) % 12));
    THIRDS.push((root + intervals[1]) % 12);
    FIFTHS.push((root + intervals[2]) % 12);
    let extra = 0.04 * (intervals.length - 3);   // plain triads unless the extra note is really there
    if (shape === "6" || shape === "m6") extra += 0.12;   // C6 = Am7, which jazz writes far more often
    else if (shape === "m7♭5" || shape === "dim") extra += 0.05;   // less common than the chords sharing most notes
    HANDICAP.push(extra);
  }
}

// How well every [root, shape] fits these weights, before dividing by the total; null when there's nothing.
function rawScores(weights, bass, key) {
  const total = total12(weights);
  if (total <= 0) return null;
  const tonic = mod(7 * key, 12);
  return NAMES.map(([root], r) => {
    let inside = 0;
    for (const pc of [...MASKS[r]].sort((x, y) => x - y)) inside += weights[pc];
    let score = inside - 0.6 * (total - inside) - HANDICAP[r] * total;
    if (weights[THIRDS[r]] < 0.08 * total || weights[FIFTHS[r]] < 0.08 * total) score -= 0.15 * total;   // faint third or fifth
    if (bass !== null && root === mod(bass, 12)) score += 0.3 * total;
    if (mod(root - tonic, 12) in DIATONIC) score += 0.04 * total;
    return score;
  });
}

function scores(weights, bass, key) {
  const raw = rawScores(weights, bass, key);
  if (!raw) return null;
  const total = total12(weights);
  return raw.map((s) => s / total);
}

function argmax(values) {
  let best = 0;
  for (let i = 1; i < values.length; i++) if (values[i] > values[best]) best = i;
  return best;
}

// The best [root, shape] for these weights, or null when they say too little.
function bestShape(weights, bass, key) {
  const raw = rawScores(weights, bass, key);
  return raw ? NAMES[argmax(raw)] : null;
}

// The owner's rules with only a bass: [root, shape] for beat 1 and for beat 3 (null = same chord).
function fromBass(first, third, others, key) {
  const quality = keyQuality(first, key);
  let shape = quality === null ? "" : quality;
  for (const other of others) {
    const interval = mod(other - first, 12);
    if (interval === 11) shape = "maj7";
    else if (interval === 10) shape = shape === "m" || shape === "m7" ? "m7" : shape === "dim" ? "m7♭5" : "7";
  }
  let later = null;
  if (third !== null) {
    const interval = mod(third - first, 12);
    if (![0, 3, 4, 7, 8, 9].includes(interval)) {   // 3rd above, 6th below, 4th below (or the root again): same chord
      const laterQuality = keyQuality(third, key);
      later = [mod(third, 12), laterQuality === null ? "" : laterQuality];
    }
  }
  return [[mod(first, 12), shape], later];
}

function label(chord, bass, key) {
  let [root, shape] = chord;
  if (bass !== null && ["7", "maj7", "m7"].includes(shape) && mod(bass - root, 12) === SHAPES[shape][3]) {
    // The 7th held in the bass is written as a triad over it, as on lead sheets: D/C, not D7.
    shape = shape === "m7" ? "m" : "";
  }
  let text = noteName(root, key) + shape;
  // Lead sheets write slash chords over plain triads (D/C, A/C♯), not over 7th chords.
  if (bass !== null && mod(bass, 12) !== root && (shape === "" || shape === "m")) text += "/" + noteName(bass, key);
  return text;
}

function compareNotes(x, y) {
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    if (x[i] === undefined) return -1;
    if (y[i] === undefined) return 1;
    if (x[i] !== y[i]) return x[i] < y[i] ? -1 : 1;
  }
  return 0;
}

function bisectLeft(list, value) {
  let lo = 0, hi = list.length;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (list[mid] < value) lo = mid + 1; else hi = mid; }
  return lo;
}

function bisectRight(list, value) {
  let lo = 0, hi = list.length;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (value < list[mid]) hi = mid; else lo = mid + 1; }
  return lo;
}

// [[seconds, label]] for each bar (and half bar in 4/4), leaving out repeats.
export function findChords(notes, beats, bars, key = 0) {
  if (!notes || !notes.length || beats.length < 2 || !bars || !(bars.length ?? bars.size)) return [];
  notes = [...notes].sort(compareNotes);
  const starts = notes.map((n) => n[0]);
  const downbeats = [...bars].filter((b) => b >= 0 && b < beats.length).sort((x, y) => x - y);
  const result = [];
  let previous = null, previousChord = null;
  const spanTimes = (a, b) => [beats[a], beats[Math.min(b, beats.length - 1)]];
  const heldBass = (nearby, bass, start, end) => nearby.some((n) => n[2] === bass && overlap(n, start, end) >= 0.5 * (end - start));
  const write = (start, text) => {
    if (text !== previous) {
      result.push([start, text]);
      previous = text;
    }
  };
  downbeats.forEach((first, number) => {
    const following = number + 1 < downbeats.length ? downbeats[number + 1] : Math.min(first + 4, beats.length - 1);
    const length = following - first;
    if (length <= 0) return;
    const half = length === 4 ? first + Math.floor(length / 2) : null;
    const spans = half !== null ? [[first, half], [half, following]] : [[first, following]];
    // Notes that could matter here (anything sounding during the bar).
    const barStart = beats[first], barEnd = beats[Math.min(following, beats.length - 1)];
    if (barEnd <= barStart) return;
    const nearby = notes.slice(bisectLeft(starts, barStart - 8.0), bisectRight(starts, barEnd)).filter((n) => n[1] > barStart);
    // The bar as a whole first, when chord instruments sound in it.
    const wholeBass = bassAt(nearby, barStart, barEnd);
    const wholeWeights = profile(nearby, barStart, barEnd);
    if (total12(wholeWeights) >= 0.35 * (barEnd - barStart) && upperWeight(nearby, barStart, barEnd, wholeBass) > 0) {
      const whole = scores(wholeWeights, wholeBass, key);
      const best = argmax(whole);
      let chosen = [[barStart, barEnd, NAMES[best], wholeBass]];
      if (half !== null) {
        const middle = beats[half];
        const secondBass = bassAt(nearby, middle, barEnd);
        const second = scores(profile(nearby, middle, barEnd), secondBass, key);
        if (second !== null) {
          const other = argmax(second);
          if (other !== best && second[other] - second[best] > SPLIT_MARGIN) {
            const firstBass = bassAt(nearby, barStart, middle);
            const firstHalf = scores(profile(nearby, barStart, middle), firstBass, key);
            const startChord = firstHalf !== null ? NAMES[argmax(firstHalf)] : NAMES[best];
            chosen = [[barStart, middle, startChord, firstBass], [middle, barEnd, NAMES[other], secondBass]];
          }
        }
      }
      for (const [start, end, chord, bass] of chosen) {
        previousChord = chord;
        const held = bass !== null && heldBass(nearby, bass, start, end);
        write(start, label(chord, held ? bass : null, key));
      }
      return;
    }
    // Little but a bass: the owner's bass rules, beat 1 and beat 3.
    let bassOnly = null;
    spans.forEach(([a, b], position) => {
      const [start, end] = spanTimes(a, b);
      const bass = bassAt(nearby, start, end);
      const weights = profile(nearby, start, end);
      let chord = null, byBass = false;
      if (total12(weights) >= 0.35 * (end - start) && upperWeight(nearby, start, end, bass) > 0) {
        chord = bestShape(weights, bass, key);
      } else if (bass !== null) {
        byBass = true;
        if (position === 0) {
          const third = half !== null ? bassAt(nearby, ...spanTimes(half, following)) : null;
          const others = [1, 3].filter((k) => first + k + 1 < beats.length)
            .map((k) => bassAt(nearby, ...spanTimes(first + k, first + k + 1))).filter((m) => m !== null);
          [chord, bassOnly] = fromBass(bass, third, others, key);
        } else {
          chord = bassOnly ? bassOnly : previousChord;
        }
      }
      if (chord === null) return;
      previousChord = chord;
      // A bass note outside the chord only makes a slash chord when it holds.
      const held = !byBass && bass !== null && heldBass(nearby, bass, start, end);
      write(start, label(chord, held ? bass : null, key));
    });
  });
  return result;
}

export const MUSICXML_KINDS = {
  "": "major", m: "minor", dim: "diminished", 7: "dominant", maj7: "major-seventh",
  m7: "minor-seventh", "m7♭5": "half-diminished", 6: "major-sixth", m6: "minor-sixth",
};

// A chord symbol moved by some semitones, spelled for the new key.
export function transposeLabel(label, semitones, key = 0) {
  const names = key < 0 ? FLAT_NAMES : SHARP_NAMES;
  const naturals = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };
  const move = (_m, letter, sign) => names[mod(naturals[letter] + ({ "♯": 1, "#": 1, "♭": -1, b: -1 }[sign] || 0) + semitones, 12)];
  const at = label.indexOf("/");
  const head = at < 0 ? label : label.slice(0, at), bass = at < 0 ? "" : label.slice(at + 1);
  const pattern = /^([A-G])(♯|♭|#|b|)/;
  return head.replace(pattern, move) + (at < 0 ? "" : "/") + (bass ? bass.replace(pattern, move) : "");
}

function step(name) {
  return [name[0], { "♯": 1, "♭": -1 }[name.slice(1, 2)] || 0];
}

// A MusicXML <harmony> element for a label such as "B♭m7/F".
export function harmonyXml(label, offset = 0) {
  const at = label.indexOf("/");
  const main = at < 0 ? label : label.slice(0, at), bass = at < 0 ? "" : label.slice(at + 1);
  const length = ["♯", "♭"].includes(main.slice(1, 2)) ? 2 : 1;
  const root = main.slice(0, length), shape = main.slice(length);
  let [letter, alter] = step(root);
  const out = [`<harmony><root><root-step>${letter}</root-step>` + (alter ? `<root-alter>${alter}</root-alter>` : "") + "</root>",
    `<kind text="${shape}">${MUSICXML_KINDS[shape] || "major"}</kind>`];
  if (bass) {
    [letter, alter] = step(bass);
    out.push(`<bass><bass-step>${letter}</bass-step>` + (alter ? `<bass-alter>${alter}</bass-alter>` : "") + "</bass>");
  }
  if (offset) out.push(`<offset>${offset}</offset>`);
  out.push("</harmony>");
  return out.join("");
}
