// Spelling notes for a key signature, and fitting notes to the beat, as the desktop's (src/features/notation.py).
// No page code here, so the score and the exports can share it.
//
// Rounding, floor division and remainders follow Python's, so the results match the desktop's exactly.

export const SHARP = "♯", FLAT = "♭", NATURAL = "♮";
export const NATURAL_SEMITONES = [0, 2, 4, 5, 7, 9, 11];
const SHARP_ORDER = [3, 0, 4, 1, 5, 2, 6];   // letters F C G D A E B, with C = 0
const FLAT_ORDER = [6, 2, 5, 1, 4, 0, 3];

export const COMPOUND_PARTS = { 1: 1, 2: 3, 4: 6 };   // dotted quarters, eighths or 16ths in a beat of 6/8, 9/8 or 12/8
// "Even subdivisions" in the Quantize list: a light quantize above 16ths. A note close to the 16th or triplet grid
// goes onto it; one further off stays where it was played.
export const LIGHT = 16;
export const LIGHT_REACH = 0.07;   // beats

// Python's round(): halves go to the even number.
export function pyRound(x) {
  const f = Math.floor(x), d = x - f;
  if (d < 0.5) return f;
  if (d > 0.5) return f + 1;
  return f % 2 === 0 ? f : f + 1;
}

// Python's // and % (the remainder takes the divisor's sign).
export const floorDiv = (a, b) => Math.floor(a / b);
export function mod(a, b) {
  const r = a % b;
  return r !== 0 && (r < 0) !== (b < 0) ? r + b : r;
}

// Python's bisect on a sorted array.
export function bisectRight(list, x) {
  let lo = 0, hi = list.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (x < list[mid]) hi = mid; else lo = mid + 1;
  }
  return lo;
}
export function bisectLeft(list, x) {
  let lo = 0, hi = list.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (list[mid] < x) lo = mid + 1; else hi = mid;
  }
  return lo;
}

// Move a time in beats to the nearest written place.
// `subdivision` is the smallest note (1, 2 or 4 to a beat). Triplets slower than it are allowed too, but only when
// they fit clearly better. Without `even`, 5s and 7s are allowed. With `swing`, an offbeat played late is written
// as a plain eighth (and with 16ths, a late second 16th as a plain 16th). LIGHT: only notes near the grid move.
export function snapBeat(position, subdivision, even = true, swing = true, triplets = true, compound = false) {
  if (subdivision === LIGHT) {
    const placed = snapBeat(position, 4, true, swing, triplets, compound);
    return Math.abs(placed - position) <= LIGHT_REACH ? placed : position;
  }
  if (compound) {
    const parts = COMPOUND_PARTS[subdivision] ?? 3;
    return pyRound(position * parts) / parts;
  }
  const beat = Math.floor(position);
  const fraction = position - beat;
  if (swing && subdivision >= 2 && fraction >= 0.58 && fraction <= 0.72) return beat + 0.5;
  if (swing && subdivision >= 4) {
    // Swung 16ths: the late second 16th of each eighth is a plain 16th, not a triplet.
    for (const [low, place] of [[0.29, 0.25], [0.79, 0.75]]) {
      if (low <= fraction && fraction <= low + 0.07) return beat + place;
    }
  }
  const straight = pyRound(fraction * subdivision) / subdivision;
  let best = straight, error = Math.abs(fraction - straight);
  // The fastest written is what was chosen, or three to the beat: with 8ths, eighth-note triplets but never 16ths.
  const tuplets = subdivision >= 2 && triplets ? [3] : [];
  if (!even && subdivision >= 4) tuplets.push(5, 6, 7);
  for (const parts of tuplets) {
    const place = pyRound(fraction * parts) / parts;
    // A tuplet wins only when it is clearly closer than the even grid.
    if (Math.abs(fraction - place) < error * 0.5 && error > 0.04) {
      best = place;
      error = Math.abs(fraction - place);
    }
  }
  return beat + best;
}

// With 8ths chosen: the beats (a Set) to write as triplets, judged from all their notes together.
// `positions` are note starts in beats. A beat is all eighths or all triplets.
export function tripletBeats(positions, swing = true) {
  const byBeat = new Map();
  for (const position of positions) {
    const beat = Math.floor(position);
    if (!byBeat.has(beat)) byBeat.set(beat, []);
    byBeat.get(beat).push(position - beat);
  }
  const chosen = new Set();
  for (const [beat, fractions] of byBeat) {
    // Swing's long-short pair is two eighths; but a note on the first third makes it a real triplet of three.
    const swung = swing && !fractions.some((f) => Math.abs(f - 1 / 3) < 0.09);
    let eighths = 0, thirds = 0;
    for (const f of fractions) {
      eighths += swung && f >= 0.58 && f <= 0.72 ? 0.0 : Math.min(Math.abs(f), Math.abs(f - 0.5), Math.abs(f - 1));
    }
    for (const f of fractions) thirds += Math.min(Math.abs(f), Math.abs(f - 1 / 3), Math.abs(f - 2 / 3), Math.abs(f - 1));
    if (eighths / fractions.length > 0.04 && thirds < 0.5 * eighths) chosen.add(beat);
  }
  return chosen;
}

// A time in beats on the grid of its own beat, with 8ths chosen: eighths, or thirds in a triplet beat.
export function snapInBeat(position, triplets, swing = true) {
  if (triplets.has(Math.floor(position + 1e-9))) return pyRound(position * 3) / 3;
  return snapBeat(position, 2, true, swing, false);
}

// The shortest written length, in beats.
export function smallestStep(subdivision, even = true) {
  if (subdivision === LIGHT) subdivision = 4;
  return 1.0 / (!even ? 7 : Math.max(subdivision, subdivision >= 4 ? 3 : subdivision));
}

export function keyAlterations(key) {
  const alter = [0, 0, 0, 0, 0, 0, 0];
  if (key > 0) for (const letter of SHARP_ORDER.slice(0, key)) alter[letter] = 1;
  else for (const letter of FLAT_ORDER.slice(0, -key)) alter[letter] = -1;
  return alter;
}

const LETTER_STEPS = { 0: 0, 1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 6: 4, 7: 4, 8: 5, 9: 5, 10: 6, 11: 6 };   // interval -> letters above the root
// A black key outside the key, without a chord to go by: flat for the minor third, sixth and seventh above the
// tonic, sharp for the raised tonic and fourth, as music in a key usually writes them.
const FLAT_DEGREES = [3, 8, 10];

function namedPitch(text) {
  const letter = "CDEFGAB".indexOf(text[0]);
  const sign = text.slice(1, 2);
  return [letter, NATURAL_SEMITONES[letter] + (sign === "♭" ? -1 : sign === "♯" ? 1 : 0)];
}

// The alteration (-1, 0, +1) a pitch class takes as a tone of this chord symbol (A flat in Fm7, G sharp in E7),
// or null when the chord says nothing about it.
export function chordHint(label, pitch) {
  if (!label || !"ABCDEFG".includes(label[0])) return null;
  const text = label.replaceAll("b", "♭").replaceAll("#", "♯");
  const [letter, root] = namedPitch(text);
  if (text.includes("/")) {
    const bass = text.slice(text.indexOf("/") + 1);
    if (bass && "ABCDEFG".includes(bass[0])) {
      const [bassLetter, bassPitch] = namedPitch(bass);
      if (mod(bassPitch, 12) === mod(pitch, 12)) return bassPitch - NATURAL_SEMITONES[bassLetter];
    }
  }
  const interval = mod(pitch - root, 12);
  if ((interval === 1 || interval === 6) && !text.includes("dim") && !text.includes("♭5") && !text.includes("♭9")) {
    return null;   // not a usual chord tone: no say
  }
  const toneLetter = (letter + LETTER_STEPS[interval]) % 7;
  const alter = mod(pitch - NATURAL_SEMITONES[toneLetter] + 6, 12) - 6;
  return Math.abs(alter) <= 1 ? alter : null;
}

// [staff step from C0, the accidental to draw (null when the key covers it)].
// `hint` (-1, 0, +1, from the chord symbol there) chooses between the two names of a note outside the key.
export function spell(midi, key, hint = null) {
  const alter = keyAlterations(key);
  const pitch = mod(midi, 12);
  if ((key <= -6 && (pitch === 11 || pitch === 4)) || (key >= 6 && (pitch === 5 || pitch === 0))) {
    // Far keys would call these C flat, F flat, E sharp and B sharp: players read them as B, E, F and C.
    return [(floorDiv(midi, 12) - 1) * 7 + NATURAL_SEMITONES.indexOf(pitch), NATURAL];
  }
  let chosen = -1, chosenAlter = 0;
  for (let letter = 0; letter < 7; letter++) {
    if (mod(NATURAL_SEMITONES[letter] + alter[letter], 12) === pitch) {
      chosen = letter;
      chosenAlter = alter[letter];
      break;
    }
  }
  if (chosen < 0) {
    if (NATURAL_SEMITONES.includes(pitch)) return [(floorDiv(midi, 12) - 1) * 7 + NATURAL_SEMITONES.indexOf(pitch), NATURAL];
    const tonic = mod(7 * key, 12);
    const degree = mod(pitch - tonic, 12);
    const direction = hint !== -1 && hint !== 1 ? (FLAT_DEGREES.includes(degree) ? -1 : 1) : hint;
    search: for (const way of [direction, -direction]) {
      for (let letter = 0; letter < 7; letter++) {
        if (mod(NATURAL_SEMITONES[letter] + way, 12) === pitch) {
          chosen = letter;
          chosenAlter = way;
          break search;
        }
      }
    }
  }
  const octave = floorDiv(midi - chosenAlter, 12) - 1;
  const step = octave * 7 + chosen;
  if (chosenAlter === alter[chosen]) return [step, null];
  return [step, { 1: SHARP, "-1": FLAT, 0: NATURAL }[chosenAlter] ?? (chosenAlter > 0 ? SHARP : FLAT)];
}
