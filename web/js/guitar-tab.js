// Guessing where each note lies on the guitar (or bass): strings and frets for tablature, as the desktop's
// (src/features/guitar_tab.py). A tuning is the open strings' MIDI notes from string 1 (the highest) down.

import { floorDiv, mod, pyRound } from "./notation.js";

export const OPEN_STRINGS = [64, 59, 55, 50, 45, 40];   // standard tuning: string 1 (high E) to string 6 (low E)
const POSITION_LOW = 3, POSITION_HIGH = 9;
export const HIGHEST_FRET = 24;
export const HAND_SPAN = 5;   // frets one hand covers in a chord (open strings aside)

// [name, open strings from string 1 down]. Guitars first; the bass ones are offered for bass tab.
export const GUITAR_TUNINGS = [
  ["Standard (E A D G B E)", OPEN_STRINGS],
  ["Drop D (D A D G B E)", [64, 59, 55, 50, 45, 38]],
  ["Half step down (Eb)", [63, 58, 54, 49, 44, 39]],
  ["Whole step down (D G C F A D)", [62, 57, 53, 48, 43, 38]],
  ["Drop C (C G C F A D)", [62, 57, 53, 48, 43, 36]],
  ["DADGAD", [62, 57, 55, 50, 45, 38]],
  ["Open G (D G D G B D)", [62, 59, 55, 50, 43, 38]],
  ["Open D (D A D F# A D)", [62, 57, 54, 50, 45, 38]],
  ["Open E (E B E G# B E)", [64, 59, 56, 52, 47, 40]],
  ["Open C (C G C G C E)", [64, 60, 55, 48, 43, 36]],
  ["7-string (B E A D G B E)", [64, 59, 55, 50, 45, 40, 35]],
  ["7-string drop A (A E A D G B E)", [64, 59, 55, 50, 45, 40, 33]],
];
export const BASS_TUNINGS = [
  ["4-string bass (E A D G)", [43, 38, 33, 28]],
  ["5-string bass (B E A D G)", [43, 38, 33, 28, 23]],
  ["6-string bass (B E A D G C)", [48, 43, 38, 33, 28, 23]],
  ["Drop D bass (D A D G)", [43, 38, 33, 26]],
];
export const TUNINGS = Object.fromEntries([...GUITAR_TUNINGS, ...BASS_TUNINGS]);
const NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"];

// How awkward a place is: the hand stays between the 3rd and 9th frets, leaving only for the outer strings.
function cost(string, fret, centre, strings = 6) {
  let c = 0.0;
  if (fret > POSITION_HIGH) c += (fret - POSITION_HIGH) * 2 + (string === 1 ? 0 : 6) + (string - 1);
  else if (fret < POSITION_LOW) c += (POSITION_LOW - fret) * 2 + (string === strings ? 0 : 6);
  return c + 0.3 * Math.abs(fret - centre);
}

// The cheapest places for these notes, each on its own string: [cost, [[midi, string, fret]]]. `forced`
// (a Map midi -> string): the strings the player chose.
function best(pitches, centre, used, chosen, forced, tuning) {
  if (!pitches.length) {
    const frets = chosen.map(([, , fret]) => fret).filter((fret) => fret);
    const span = frets.length ? Math.max(...frets) - Math.min(...frets) : 0;
    return [Math.max(0, span - 4) * 8.0, [...chosen]];
  }
  const midi = pitches[0], rest = pitches.slice(1);
  let found = null;
  tuning.forEach((openNote, index) => {
    const string = index + 1, fret = midi - openNote;
    if (used.includes(string) || fret < 0 || fret > HIGHEST_FRET) return;
    if (forced && forced.has(midi) && string !== forced.get(midi)) return;
    let [c, placed] = best(rest, centre, [...used, string], [...chosen, [midi, string, fret]], forced, tuning);
    c += cost(string, fret, centre, tuning.length);
    if (found === null || c < found[0]) found = [c, placed];
  });
  if (found === null) {
    const [c, placed] = rest.length ? best(rest, centre, used, chosen, forced, tuning) : [0.0, [...chosen]];
    return [c + 200.0, placed];   // no string left for this note: only if nothing else works
  }
  return found;
}

function playable(placed, wanted) {
  const frets = placed.map(([, , fret]) => fret).filter((fret) => fret);
  return placed.length === wanted && (!frets.length || Math.max(...frets) - Math.min(...frets) <= HAND_SPAN);
}

const memo = new Map();

// The best playable places for a chord: when every note can't be reached by one hand, the fewest notes are left
// out of the tab (they stay on the staff), keeping the highest and the lowest where possible.
function place(pitches, centre, forced, tuning) {
  const key = JSON.stringify([pitches, centre, forced, tuning]);
  if (memo.has(key)) return memo.get(key);
  if (memo.size > 20000) memo.clear();
  const forcedMap = new Map(forced);
  const [c, placed] = best(pitches, centre, [], [], forcedMap, tuning);
  let result;
  if (playable(placed, pitches.length) || pitches.length <= 1) result = [c, placed];
  else {
    let found = null;
    for (const drop of pitches) {
      if (forcedMap.has(drop)) continue;
      const rest = pitches.filter((p) => p !== drop);
      const inner = drop === Math.max(...pitches) || drop === Math.min(...pitches) ? 0 : -1;   // inner notes go first
      let [subCost, subPlaced] = place(rest, centre, forced, tuning);
      subCost += 25.0 + 5.0 * inner;
      if (playable(subPlaced, rest.length) && (found === null || subCost < found[0])) found = [subCost, subPlaced];
    }
    result = found !== null ? found : [c, placed];
  }
  memo.set(key, result);
  return result;
}

// The strings this pitch can be played on (1 = the highest string).
export function stringsFor(midi, tuning = OPEN_STRINGS) {
  const result = [];
  tuning.forEach((openNote, index) => {
    if (midi - openNote >= 0 && midi - openNote <= HIGHEST_FRET) result.push(index + 1);
  });
  return result;
}

// The lowest note the instrument has: nothing below it is written when tab is on.
export function lowest(tuning = OPEN_STRINGS) {
  return Math.min(...tuning);
}

// For chords in time order (arrays of MIDI notes): for each, a Map midi -> [string, fret]. String 1 is the highest.
// Notes below the lowest string, and ones no hand could reach with the rest of the chord, get no place.
// `forced`: for each chord, a Map (or object) midi -> string the player chose, or null.
export function fingerings(chords, forced = null, tuning = OPEN_STRINGS) {
  tuning = [...tuning];
  const result = [];
  let centre = 6.0;
  chords.forEach((chord, number) => {
    let wanted = (forced && number < forced.length ? forced[number] : null) || new Map();
    if (!(wanted instanceof Map)) wanted = new Map(Object.entries(wanted).map(([m, s]) => [Number(m), s]));
    const chosen = new Map();
    for (const [m, s] of wanted) if (stringsFor(m, tuning).includes(s) && chord.includes(m)) chosen.set(m, s);
    const low = Math.min(...tuning);
    const notes = [...new Set(chord)].filter((m) => m >= low);
    const pitches = notes.sort((a, b) => (chosen.has(a) ? 0 : 1) - (chosen.has(b) ? 0 : 1) || b - a).slice(0, tuning.length);
    const [, placed] = place(pitches, pyRound(centre), [...chosen].sort((a, b) => a[0] - b[0]), tuning);
    const frets = placed.map(([, , fret]) => fret).filter((fret) => fret);
    if (frets.length) centre = 0.7 * centre + 0.3 * frets.reduce((a, b) => a + b, 0) / frets.length;
    result.push(new Map(placed.map(([midi, string, fret]) => [midi, [string, fret]])));
  });
  return result;
}

// MusicXML's staff-details for a tab staff in this tuning (line 1 is the lowest string).
export function tabDetails(tuning = OPEN_STRINGS) {
  return [...tuning].reverse().map((midi, i) => {
    const name = NAMES[mod(midi, 12)];
    return `<staff-tuning line="${i + 1}"><tuning-step>${name[0]}</tuning-step>`
      + (name.length > 1 ? `<tuning-alter>${name.includes("#") ? 1 : -1}</tuning-alter>` : "")
      + `<tuning-octave>${floorDiv(midi, 12) - 1}</tuning-octave></staff-tuning>`;
  }).join("");
}
