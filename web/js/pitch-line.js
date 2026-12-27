// Microtonal mode's pitch line: the desktop's src/features/pitch_line.py (no Qt there either), line for line, plus the
// pure arithmetic src/ui/pitch_view.py uses to draw it (staff positions, the clef range, the note-high band).
// The YIN method (de Cheveigné and Kawahara, 2002): how often the wave repeats itself, moment by moment. No AI.
//
// No DOM: usable in a module worker and in Node.
//
//   pitchLine(samples, sampleRate = 44100, {report})   worker.py's "pitch_line" job (pitch_file): mono samples in,
//                                                      {hop, midi: (number|null)[], clarity[], level[], onsets[]} out
//   trackPitch(samples, sampleRate, {lowHz, highHz, report})   {times, midi (NaN = none), clarity, level}
//   tidy(midi, shortest)                               _tidy
//   writtenShift(midi)                                 0, 12 or 24 semitones written lower
//   quarterToneNotes(times, midi, {shortest, hold})    [[start, end, quarter tone, actual]]
//   speechNotes(times, midi, level, onsets)            the same shape, one a syllable
//   roundNotes(notes, step)                            0.5 quarter tones, 1.0 semitones
//   syllableNotes(times, midi, level, {shortest, dip, leap, onsets, exact})   Hip hop mode's syllables
//   voiceOnsets(samples, sampleRate, height)           consonant onsets in seconds
//   spellMicro(pitch, style, rising)                   [letter, octave, alter]; styles stein / arabic / plain / cents
//   centsLabel(actual, written), spellQuarter(pitch), pitchXml(notes, title, secondsPerQuarter, barTimes, style)
//   viewNotes(result, {show, step, style, speech})     PitchCanvas._round: the notes the view draws
//   staffPosition, layoutRange, staffSteps, yOf, ledgers, bandRuns     PitchCanvas's drawing arithmetic
//
// The desktop runs this at 44100 Hz (HOP 256 = 5.8 ms, WINDOW 768: down to 57 Hz); give it 44100 Hz mono to match.
// Where numpy works in float32 (the stored midi, clarity and level; the view's float32 copy of the line) this does too
// (Math.fround), so the rounding lands the same way.

import { FFT } from "./fft.js";

export const SAMPLE_RATE = 44100;
export const HOP = 256;
export const WINDOW = 768;
export const CLEAR = 0.2;

const f32 = Math.fround;

// ---- Python's rounding -----------------------------------------------------------------------------------------

// round(x): ties to even.
export function roundHalfEven(x) {
  const r = Math.round(x);
  return Math.abs(x % 1) === 0.5 ? 2 * Math.round(x / 2) : r;
}

// round(x, digits): the decimal nearest the exact value of x, ties to even, as the nearest double.
export function pyRound(x, digits) {
  if (!Number.isFinite(x)) return x;
  const s = x.toFixed(digits);
  const full = Math.abs(x).toFixed(Math.min(100, digits + 30));
  const rest = full.slice(full.indexOf(".") + 1 + digits);
  if (/^50*$/.test(rest)) {
    const scale = 10 ** digits;
    const k = Math.floor(Math.abs(x) * scale);
    const even = k % 2 === 0 ? k : k + 1;
    return Math.sign(x) * even / scale || (x < 0 ? -0 : 0);
  }
  const v = Number(s);
  return v === 0 && (x < 0 || Object.is(x, -0)) ? -0 : v;
}

// ---- numpy / scipy pieces ----------------------------------------------------------------------------------------

// numpy's pairwise sum (add.reduce over a contiguous axis).
function pairwiseSum(a, start, n) {
  if (n < 8) {
    let s = -0.0;
    for (let i = 0; i < n; i++) s += a[start + i];
    return s;
  }
  if (n <= 128) {
    const r = [a[start], a[start + 1], a[start + 2], a[start + 3], a[start + 4], a[start + 5], a[start + 6], a[start + 7]];
    let i = 8;
    for (; i < n - (n % 8); i += 8) for (let k = 0; k < 8; k++) r[k] += a[start + i + k];
    let res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
    for (; i < n; i++) res += a[start + i];
    return res;
  }
  let n2 = Math.floor(n / 2);
  n2 -= n2 % 8;
  return pairwiseSum(a, start, n2) + pairwiseSum(a, start + n2, n - n2);
}

// np.percentile of float32 values with a plain number q: numpy works in float32 there.
function percentile32(values, q) {
  const v = Float32Array.from(values).sort();
  const n = v.length;
  const at = (n - 1) * (q / 100);
  const lo = Math.floor(at), hi = Math.min(n - 1, lo + 1);
  const t = at - lo;
  const a = v[lo], b = v[hi], diff = f32(b - a);
  return t >= 0.5 ? f32(b - f32(diff * f32(1 - t))) : f32(a + f32(diff * f32(t)));
}

// np.median of float64 values.
function median(values) {
  const v = Float64Array.from(values).sort();
  const n = v.length, h = n >> 1;
  return n % 2 ? v[h] : (v[h - 1] + v[h]) / 2;
}

// np.median of float32 values (the mean of the middle two is taken in float32).
function median32(values) {
  const v = Float32Array.from(values).sort();
  const n = v.length, h = n >> 1;
  return n % 2 ? v[h] : f32(f32(v[h - 1] + v[h]) / 2);
}

// np.interp(index, xs, ys) for whole-number positions.
function interp(n, xs, ys) {
  const out = new Float64Array(n);
  const last = xs.length - 1;
  let j = 0;
  for (let i = 0; i < n; i++) {
    if (i <= xs[0]) { out[i] = ys[0]; continue; }
    if (i >= xs[last]) { out[i] = ys[last]; continue; }
    while (xs[j + 1] <= i) j++;
    if (i === xs[j]) { out[i] = ys[j]; continue; }
    const slope = (ys[j + 1] - ys[j]) / (xs[j + 1] - xs[j]);
    out[i] = slope * (i - xs[j]) + ys[j];
  }
  return out;
}

function extendIndex(i, n, mode) {
  if (mode === "nearest") return i < 0 ? 0 : i >= n ? n - 1 : i;
  const period = 2 * n;  // reflect: d c b a | a b c d | d c b a
  let j = ((i % period) + period) % period;
  return j >= n ? period - 1 - j : j;
}

// scipy.ndimage.median_filter(x, size, mode="nearest") on a line.
function medianFilter(x, size) {
  const n = x.length, half = Math.floor(size / 2), out = new Float64Array(n), w = new Float64Array(size);
  for (let i = 0; i < n; i++) {
    for (let k = 0; k < size; k++) w[k] = x[extendIndex(i - half + k, n, "nearest")];
    w.sort();
    out[i] = w[half];
  }
  return out;
}

// scipy.ndimage.uniform_filter1d(x, size, mode=...) with its running sum, so ties fall the same way.
export function uniformFilter1d(x, size, mode = "reflect") {
  const n = x.length, out = new Float64Array(n);
  if (!n) return out;
  const size1 = Math.floor(size / 2);
  const line = new Float64Array(n + size - 1);
  for (let i = 0; i < line.length; i++) line[i] = x[extendIndex(i - size1, n, mode)];
  let tmp = 0.0;
  for (let k = 0; k < size; k++) tmp += line[k];
  tmp /= size;
  out[0] = tmp;
  for (let i = 1; i < n; i++) {
    tmp += (line[i - 1 + size] - line[i - 1]) / size;
    out[i] = tmp;
  }
  return out;
}

// Runs of true in a boolean array: [[start, end)].
function runs(flags) {
  const out = [];
  let start = -1;
  for (let i = 0; i <= flags.length; i++) {
    const on = i < flags.length && flags[i];
    if (on && start < 0) start = i;
    else if (!on && start >= 0) { out.push([start, i]); start = -1; }
  }
  return out;
}

// ---- the line --------------------------------------------------------------------------------------------------

const FFT_SIZE = 2048;  // numpy uses 3 * WINDOW; any size from 2 * WINDOW up gives the same lags without wrapping

// The pitch moment by moment: {times, midi (NaN where there's none), clarity 0-1, level in dB}.
export function trackPitch(samples, sampleRate, { lowHz = 55.0, highHz = 11000.0, report = null } = {}) {
  const window = WINDOW, length = 2 * window;
  const total = samples.length + window + length;
  const padded = new Float32Array(total);
  padded.set(samples, window);
  const count = Math.max(0, 1 + Math.floor((total - length) / HOP));
  const shortest = Math.max(2, Math.trunc(sampleRate / highHz));
  const longest = Math.min(window - 1, Math.ceil(sampleRate / lowHz));
  const midi = new Float32Array(count).fill(NaN);
  const clarity = new Float32Array(count);
  const level = new Float32Array(count).fill(-120.0);
  const fft = new FFT(FFT_SIZE);
  const half = FFT_SIZE / 2;
  const frame = new Float64Array(length);
  const energy = new Float64Array(length + 1);
  const d = new Float64Array(window + 1);
  const cmnd = new Float64Array(window + 1);
  const re = new Float64Array(half + 1), im = new Float64Array(half + 1), r = new Float64Array(FFT_SIZE);
  const spanLength = longest - shortest + 1;
  const reportEvery = 2048;
  for (let f = 0; f < count; f++) {
    const at = f * HOP;
    for (let j = 0; j < length; j++) frame[j] = padded[at + j];
    const mean = pairwiseSum(frame, 0, length) / length;
    for (let j = 0; j < length; j++) frame[j] -= mean;
    // One complex FFT of (frame + i * its first WINDOW samples) gives both spectra.
    const xr = fft.xr, xi = fft.xi;
    for (let j = 0; j < FFT_SIZE; j++) { xr[j] = j < length ? frame[j] : 0; xi[j] = j < window ? frame[j] : 0; }
    fft._run(-1);
    for (let k = 0; k <= half; k++) {
      const m = (FFT_SIZE - k) % FFT_SIZE;
      const ar = 0.5 * (xr[k] + xr[m]), ai = 0.5 * (xi[k] - xi[m]);   // the whole frame
      const br = 0.5 * (xi[k] + xi[m]), bi = -0.5 * (xr[k] - xr[m]);  // its head
      re[k] = ar * br + ai * bi;                                       // times the head's conjugate
      im[k] = ai * br - ar * bi;
    }
    fft.irfft(re, im, r);
    energy[0] = 0;
    for (let j = 0; j < length; j++) energy[j + 1] = energy[j] + frame[j] * frame[j];
    const e0 = energy[window];
    for (let lag = 0; lag <= window; lag++) d[lag] = Math.max(e0 + (energy[lag + window] - energy[lag]) - 2 * r[lag], 0.0);
    cmnd[0] = 1;
    let running = 0;
    for (let lag = 1; lag <= window; lag++) {
      running += d[lag];
      cmnd[lag] = d[lag] * lag / Math.max(running, 1e-12);
    }
    // The first dip under the threshold (its lowest point), else the deepest dip anywhere.
    let pick = -1;
    for (let i = 1; i < spanLength - 1; i++) {
      const v = cmnd[shortest + i];
      if (v < cmnd[shortest + i - 1] && v <= cmnd[shortest + i + 1] && v < CLEAR) { pick = i; break; }
    }
    if (pick < 0) {
      pick = 0;
      for (let i = 1; i < spanLength; i++) if (cmnd[shortest + i] < cmnd[shortest + pick]) pick = i;
    }
    pick = Math.min(Math.max(pick, 1), spanLength - 2);
    const a = cmnd[shortest + pick - 1], b = cmnd[shortest + pick], c = cmnd[shortest + pick + 1];
    const bend = a - 2 * b + c;
    const offset = Math.abs(bend) > 1e-12 ? 0.5 * (a - c) / bend : 0.0;
    const lag = (shortest + pick) + Math.min(Math.max(offset, -0.5), 0.5);
    const hz = sampleRate / lag;
    midi[f] = 69 + 12 * Math.log2(hz / 440.0);
    clarity[f] = Math.min(Math.max(1.0 - b, 0), 1);
    level[f] = 10 * Math.log10(e0 / window + 1e-12);
    if (report && ((f + 1) % reportEvery === 0 || f === count - 1)) report(Math.min(1.0, (f + 1) / count));
  }
  const floor = f32(Math.max(-60.0, percentile32(level, 99) - 45.0));
  const enough = f32(1 - 2 * CLEAR);
  const line = new Float64Array(count);
  for (let i = 0; i < count; i++) line[i] = level[i] > floor && clarity[i] > enough ? midi[i] : NaN;
  const tidied = tidy(line);
  const times = new Float64Array(count);
  for (let i = 0; i < count; i++) times[i] = (i * HOP) / sampleRate;
  return { times, midi: tidied, clarity, level };
}

// Clean the line: a one-moment slip goes (median of three); a short jump far from the line around it (a wrong octave
// or a bit of the accompaniment, under ~45 ms) goes; stretches shorter than ~30 ms are dropped.
export function tidy(midi, shortest = 5) {
  const n = midi.length;
  let out = Float64Array.from(midi);
  const xs = [], ys = [];
  for (let i = 0; i < n; i++) if (!Number.isNaN(out[i])) { xs.push(i); ys.push(out[i]); }
  if (xs.length >= 3) {
    const filled = interp(n, xs, ys);
    const three = medianFilter(filled, 3), around = medianFilter(filled, 15);
    const next = new Float64Array(n);
    for (let i = 0; i < n; i++) {
      const voiced = !Number.isNaN(midi[i]);
      next[i] = voiced && !(Math.abs(filled[i] - around[i]) > 5) ? three[i] : NaN;
    }
    out = next;
  }
  for (const [start, end] of runs(Array.from(out, (m) => !Number.isNaN(m)))) {
    if (end - start < shortest) out.fill(NaN, start, end);
  }
  return out;
}

// Octaves to write a line down so it sits on the staff: bird song two octaves (15mb), very high one (8vb).
// ``midi`` as the view holds it (float32 values).
export function writtenShift(midi) {
  const voiced = Array.from(midi).filter((m) => !Number.isNaN(m));
  if (!voiced.length) return 0;
  const middle = median32(voiced);
  return middle > 90 ? 24 : middle > 82 ? 12 : 0;
}

// The line rounded into notes a quarter tone apart: [[start, end, pitch in quarter tones, actual]]. A note lasts while
// the line stays within ``hold`` semitones of it; a blip shorter than ``shortest`` joins its neighbour; a glide
// becomes the run of quarter tones it passes through. ``midi`` is the view's float32 line, and the arithmetic on it is
// float32 as numpy's is.
export function quarterToneNotes(times, midi, { shortest = 0.05, hold = 0.32 } = {}) {
  const notes = [];
  let current = null;
  const hop = times.length > 1 ? times[1] - times[0] : HOP / 44100;
  const hold32 = f32(hold);
  for (let i = 0; i < times.length; i++) {
    const t = times[i], m = f32(midi[i]);
    if (Number.isNaN(m)) {
      if (current) { notes.push(current); current = null; }
      continue;
    }
    if (current && Math.abs(f32(m - f32(current[2]))) <= hold32 && t - current[1] <= 2.5 * hop) {
      current[1] = t + hop;
      current[3].push(m);
      continue;
    }
    if (current) notes.push(current);
    current = [t, t + hop, roundHalfEven(f32(m * 2)) / 2, [m]];
  }
  if (current) notes.push(current);
  // Settle each note on the quarter tone nearest its middle, then fold blips into a touching neighbour.
  const settled = notes.map(([s, e, , v]) => { const mid = median32(v); return [s, e, roundHalfEven(mid * 2) / 2, mid]; });
  const merged = [];
  for (const note of settled) {
    const last = merged[merged.length - 1];
    if (last && note[0] - last[1] < 0.02 && (note[1] - note[0] < shortest || last[2] === note[2])) {
      last[1] = note[1];
      continue;
    }
    if (last && last[1] - last[0] < shortest && note[0] - last[1] < 0.02) {
      merged[merged.length - 1] = [last[0], note[1], note[2], note[3]];
      continue;
    }
    merged.push(note);
  }
  return merged.filter(([s, e]) => e - s >= shortest);
}

// Speech: one note a syllable at the syllable's middle pitch, in quarterToneNotes' shape.
export function speechNotes(times, midi, level, onsets = null) {
  const spans = syllableNotes(times, midi, level, { onsets, exact: true });
  const joined = [];  // [start, end, pitch, weight]
  for (const [s, e, m] of spans) {
    const last = joined[joined.length - 1];
    if (last && s - last[1] < 0.05 && Math.abs(m - last[2]) < 0.5) {
      const weight = last[3] + (e - s);
      const pitch = (last[2] * last[3] + m * (e - s)) / weight;
      last[1] = e; last[2] = pitch; last[3] = weight;
    } else joined.push([s, e, m, e - s]);
  }
  return joined.map(([s, e, m]) => [s, e, roundHalfEven(m * 2) / 2, m]);
}

// Notes from quarterToneNotes rounded to ``step`` (0.5 quarter tones, 1.0 semitones), joining repeats.
export function roundNotes(notes, step) {
  if (step === 0.5) return notes.map((n) => n.slice());
  const out = [];
  for (const [s, e, , m] of notes) {
    const p = roundHalfEven(m);
    const last = out[out.length - 1];
    if (last && last[2] === p && s - last[1] < 0.02) out[out.length - 1] = [last[0], e, p, last[3]];
    else out.push([s, e, p, m]);
  }
  return out;
}

// ---- spelling --------------------------------------------------------------------------------------------------

const LETTERS = [[0, "C"], [2, "D"], [4, "E"], [5, "F"], [7, "G"], [9, "A"], [11, "B"]];
const NATURAL_AT = new Map(LETTERS);
const mod = (a, b) => ((a % b) + b) % b;
export const QUARTER_ACCIDENTALS = { "0.5": "quarter-sharp", "1": "sharp", "1.5": "three-quarters-sharp",
  "-0.5": "quarter-flat", "-1": "flat", "-1.5": "three-quarters-flat" };
export const STYLES = ["stein", "arabic", "plain", "cents"];

function spelled(pitch, flats) {
  let base = flats ? Math.ceil(pitch - 1e-9) : Math.floor(pitch + 1e-9);
  while (!NATURAL_AT.has(mod(base, 12))) base += flats ? 1 : -1;
  return [NATURAL_AT.get(mod(base, 12)), Math.floor(base / 12) - 1, roundHalfEven((pitch - base) * 2) / 2];
}

// [letter, octave, alter in semitones] for a pitch in quarter tones, written the ``style`` way.
export function spellMicro(pitch, style = "stein", rising = true) {
  if (style === "arabic") {
    const fraction = pitch - Math.floor(pitch);
    if (fraction && NATURAL_AT.has(mod(Math.ceil(pitch), 12))) return spelled(pitch, true);  // E half-flat, B half-flat
    if (!fraction && [3, 8, 10].includes(mod(pitch, 12))) return spelled(pitch, true);       // E flat, A flat, B flat
    return spelled(pitch, false);
  }
  if (pitch === Math.floor(pitch) && NATURAL_AT.has(mod(pitch, 12))) return spelled(pitch, false);
  return spelled(pitch, !rising);
}

// How far the note is played from where it's written: "+23", "−31", or "" within 5 cents.
export function centsLabel(actual, written) {
  const cents = roundHalfEven((actual - written) * 100);
  return Math.abs(cents) < 5 ? "" : cents > 0 ? `+${cents}` : `−${-cents}`;
}

// [letter, octave, alter]: 61.5 is C sharp and a quarter (C, 4, 1.5); 64.5 is E a quarter sharp.
export function spellQuarter(pitch) {
  const base = Math.floor(pitch);
  const fraction = pitch - base;
  const octave = Math.floor(base / 12), within = mod(base, 12);
  let best = LETTERS[0];
  for (const l of LETTERS) if (l[0] <= within) best = l;
  return [best[1], octave - 1, (within - best[0]) + fraction];
}

// ---- MusicXML --------------------------------------------------------------------------------------------------

export const DIVISIONS = 8;  // per quarter note: a 32nd is the shortest written
const NOTE_TYPES = [[32, "whole", 0], [24, "half", 1], [16, "half", 0], [12, "quarter", 1], [8, "quarter", 0],
  [6, "eighth", 1], [4, "eighth", 0], [3, "16th", 1], [2, "16th", 0], [1, "32nd", 0]];

function pieces(length) {
  const out = [];
  while (length > 0) {
    for (const [size, kind, dot] of NOTE_TYPES) {
      if (size <= length) { out.push([size, kind, dot]); length -= size; break; }
    }
  }
  return out;
}

// Python's "{:g}".
function formatG(x) {
  if (x === 0) return Object.is(x, -0) ? "-0" : "0";
  const [mant, expText] = x.toExponential(5).split("e");
  const exp = Number(expText);
  const strip = (s) => (s.includes(".") ? s.replace(/0+$/, "").replace(/\.$/, "") : s);
  if (exp >= -4 && exp < 6) return strip(x.toFixed(Math.max(0, 5 - exp)));
  return `${strip(mant)}e${exp < 0 ? "-" : "+"}${String(Math.abs(exp)).padStart(2, "0")}`;
}

const escapeXml = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

// MusicXML of quarter-tone notes, as played: a quarter note is ``secondsPerQuarter``, every length rounded to the
// nearest 32nd, 4/4 bars from the start (``barTimes`` isn't used, as on the desktop).
export function pitchXml(notes, title, secondsPerQuarter = 0.5, barTimes = null, style = "stein") {
  const tick = secondsPerQuarter / DIVISIONS;
  const origin = notes.length ? notes[0][0] : 0.0;
  const events = [];
  let at = 0, previous = null;
  for (const note of notes) {
    const [start, end, pitch] = note;
    const actual = note.length > 3 ? note[3] : pitch;
    const rising = previous === null || pitch >= previous;
    previous = pitch;
    let s = roundHalfEven((start - origin) / tick);
    const e = Math.max(s + 1, roundHalfEven((end - origin) / tick));
    if (s < at) {
      s = at;
      if (e <= s) continue;
    }
    if (s > at) events.push([at, s - at, null]);
    events.push([s, e - s, [pitch, actual, rising]]);
    at = e;
  }
  const bar = 4 * DIVISIONS;
  const measures = [];
  let current = [], filled = 0;
  for (const [, total, pitch] of events) {
    let length = total;
    while (length > 0) {
      const take = Math.min(length, bar - filled);
      length -= take;
      const parts = pieces(take);
      parts.forEach(([size, kind, dot], index) => {
        const tieOn = pitch !== null && (index < parts.length - 1 || length > 0);
        // As the desktop: there ``pitch is not None and current and current[-1][4]`` is the empty list itself at a
        // measure's start, and that list then gets this note added, so it reads as true: a note starting a measure is
        // written as tied from before (no accidental, no cents). Kept so the files match; a fix belongs in both.
        const tieOff = pitch !== null && (current.length === 0 || current[current.length - 1][4]);
        current.push([size, kind, dot, pitch, tieOn, tieOff]);
      });
      filled += take;
      if (filled === bar) { measures.push(current); current = []; filled = 0; }
    }
  }
  if (current.length) {
    for (const [size, kind, dot] of pieces(bar - filled)) current.push([size, kind, dot, null, false, false]);
    measures.push(current);
  }
  const out = ['<?xml version="1.0" encoding="UTF-8"?>',
    '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">',
    '<score-partwise version="4.0">', `<work><work-title>${escapeXml(title)}</work-title></work>`,
    '<part-list><score-part id="P1"><part-name>Pitch</part-name></score-part></part-list>', '<part id="P1">'];
  const all = measures.length ? measures : [[[32, "whole", 0, null, false, false]]];
  all.forEach((measure, i) => {
    const number = i + 1;
    out.push(`<measure number="${number}">`);
    if (number === 1) {
      const bpm = formatG(60.0 / secondsPerQuarter);
      out.push(`<attributes><divisions>${DIVISIONS}</divisions><key><fifths>0</fifths></key>` +
        "<time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>");
      out.push(`<direction placement="above"><direction-type><metronome><beat-unit>quarter</beat-unit><per-minute>${bpm}</per-minute>` +
        `</metronome></direction-type><sound tempo="${bpm}"/></direction>`);
    }
    for (const [size, kind, dot, held, tieOn, tieOff] of measure) {
      const dots = dot ? "<dot/>" : "";
      if (held === null) {
        out.push(`<note><rest/><duration>${size}</duration><type>${kind}</type>${dots}</note>`);
        continue;
      }
      const [pitch, actual, rising] = held;
      const [letter, octave, alter] = spellMicro(pitch, style, rising);
      const alterXml = alter ? `<alter>${formatG(alter)}</alter>` : "";
      const label = style === "cents" && !tieOff ? centsLabel(actual, pitch) : "";
      if (label) out.push(`<direction placement="above"><direction-type><words>${label}</words></direction-type></direction>`);
      const ties = (tieOff ? '<tie type="stop"/>' : "") + (tieOn ? '<tie type="start"/>' : "");
      const tied = (tieOff ? '<tied type="stop"/>' : "") + (tieOn ? '<tied type="start"/>' : "");
      const name = QUARTER_ACCIDENTALS[String(alter)];
      const accidental = name && !tieOff ? `<accidental>${name}</accidental>` : "";
      out.push(`<note><pitch><step>${letter}</step>${alterXml}<octave>${octave}</octave></pitch><duration>${size}</duration>${ties}` +
        `<type>${kind}</type>${dots}${accidental}` + (tied ? `<notations>${tied}</notations>` : "") + "</note>");
    }
    out.push("</measure>");
  });
  out.push("</part>", "</score-partwise>");
  return out.join("\n");
}

// ---- syllables -----------------------------------------------------------------------------------------------------

function periodicHann32(n) {
  const w = new Float64Array(n);
  for (let i = 0; i < n; i++) w[i] = f32(0.5 - 0.5 * Math.cos((2 * Math.PI * i) / n));
  return w;
}

// scipy.signal.find_peaks(x, height, distance): plateaus at their middle, then height, then distance by height.
function findPeaks(x, height, distance) {
  let peaks = [];
  const iMax = x.length - 1;
  let i = 1;
  while (i < iMax) {
    if (x[i - 1] < x[i]) {
      let ahead = i + 1;
      while (ahead < iMax && x[ahead] === x[i]) ahead++;
      if (x[ahead] < x[i]) {
        peaks.push(Math.floor((i + ahead - 1) / 2));
        i = ahead;
      }
    }
    i++;
  }
  peaks = peaks.filter((p) => x[p] >= height);
  const keep = new Uint8Array(peaks.length).fill(1);
  const order = peaks.map((_, k) => k).sort((a, b) => x[peaks[a]] - x[peaks[b]] || a - b);
  const apart = Math.ceil(distance);
  for (let o = order.length - 1; o >= 0; o--) {
    const j = order[o];
    if (!keep[j]) continue;
    for (let k = j - 1; k >= 0 && peaks[j] - peaks[k] < apart; k--) keep[k] = 0;
    for (let k = j + 1; k < peaks.length && peaks[k] - peaks[j] < apart; k++) keep[k] = 0;
  }
  return peaks.filter((_, k) => keep[k]);
}

// Where the voice is struck: the sudden rises across its spectrum (consonants), in seconds.
// scipy.signal.stft(nperseg 1024, noverlap 768): zeros either side, a periodic Hann window, scaled by its sum.
export function voiceOnsets(samples, sampleRate, height = 0.25) {
  if (samples.length < 2048) return [];
  const n = 1024, hop = 256, half = n / 2;
  let total = samples.length + n;
  total += mod(-(total - n), hop) % n;
  const x = new Float64Array(total);
  for (let i = 0; i < samples.length; i++) x[i + half] = f32(samples[i]);
  const frames = (total - n) / hop + 1;
  const win = periodicHann32(n);
  let sum32 = 0;
  for (let i = 0; i < n; i++) sum32 += win[i];
  const scale = 1 / f32(sum32);
  const bins = [];
  for (let k = 0; k <= half; k++) { const hz = (k * sampleRate) / n; if (hz > 150 && hz < 6000) bins.push(k); }
  const fft = new FFT(n);
  const re = new Float64Array(half + 1), im = new Float64Array(half + 1), frame = new Float64Array(n);
  let before = null;
  const flux = new Float32Array(Math.max(0, frames - 1));
  for (let t = 0; t < frames; t++) {
    for (let i = 0; i < n; i++) frame[i] = win[i] * x[t * hop + i];
    fft.rfft(frame, re, im);
    const loud = new Float32Array(bins.length);
    bins.forEach((k, b) => {
      const size = f32(Math.hypot(f32(re[k] * scale), f32(im[k] * scale)));
      loud[b] = Math.log1p(f32(100 * size));
    });
    if (before) {
      let s = 0;
      for (let b = 0; b < bins.length; b++) s = f32(s + Math.max(f32(loud[b] - before[b]), 0));
      flux[t - 1] = s;
    }
    before = loud;
  }
  const divisor = f32(percentile32(flux, 95) + 1e-9);
  const norm = Float32Array.from(flux, (v) => v / divisor);
  const peaks = findPeaks(norm, height, Math.max(1, Math.trunc(0.08 * sampleRate / 256)));
  return peaks.map((p) => pyRound((half + hop * (p + 1)) / sampleRate - half / sampleRate, 4));
}

// Hip hop mode: rap or speech as notes, one a syllable. With ``exact``, [start, end, median pitch] unrounded (for
// Microtonal mode's Speech); otherwise the note finder's events [start, end, midi, 0.9, loudness, 0, 0, 1].
export function syllableNotes(times, midiIn, levelIn, { shortest = 0.04, dip = 2.0, leap = 2.0, onsets = null, exact = false } = {}) {
  const midi = Float64Array.from(midiIn, (m) => (m === null || m === undefined ? NaN : m));
  const level = Float64Array.from(levelIn);
  const n = midi.length;
  if (n < 3) return [];
  const hop = times[1] - times[0];
  const voiced = Array.from(midi, (m) => !Number.isNaN(m));
  // Bridge tiny gaps inside a syllable.
  const filled = voiced.slice();
  for (const [a, b] of runs(voiced.map((v) => !v))) {
    if (0 < a && b < n && b - a <= 2) filled.fill(true, a, b);
  }
  const smooth = uniformFilter1d(level, 5, "reflect");
  const xs = [], ys = [];
  for (let i = 0; i < n; i++) if (voiced[i]) { xs.push(i); ys.push(midi[i]); }
  const line = xs.length ? interp(n, xs, ys) : midi;
  const apart = Math.max(3, Math.trunc(0.1 / hop));
  const struck = new Set((onsets || []).map((t) => roundHalfEven(t / hop)));
  const maxOf = (a, from, to) => { let m = -Infinity; for (let i = from; i < to; i++) if (a[i] > m) m = a[i]; return m; };
  const pieces = [];
  for (const [a, b] of runs(filled)) {
    const cuts = [a];
    for (let k = a + 2; k < b - 2; k++) {
      const last = cuts[cuts.length - 1];
      if (struck.has(k) && k - last >= apart) { cuts.push(k); continue; }
      if (smooth[k] <= smooth[k - 1] && smooth[k] < smooth[k + 1]) {
        const lower = Math.min(maxOf(smooth, last, k), maxOf(smooth, k, b));
        if (lower - smooth[k] >= dip && k - last >= 3) cuts.push(k);
      } else if (Math.abs(line[k] - line[k - 1]) > leap && k - last >= 3) cuts.push(k);
    }
    cuts.push(b);
    for (let i = 0; i + 1 < cuts.length; i++) pieces.push([cuts[i], cuts[i + 1]]);
  }
  let top = -Infinity;
  for (const v of level) if (v > top) top = v;
  const loudest = level.length ? 10 ** (top / 20) : 1.0;
  const events = [];
  for (const [start, end] of pieces) {
    if ((end - start) * hop < shortest) continue;
    const sung = [];
    for (let i = start; i < end; i++) if (!Number.isNaN(midi[i])) sung.push(midi[i]);
    if (!sung.length) continue;
    const pitch = median(sung);
    const from = pyRound(Math.max(0.0, start * hop - 0.03), 4), to = pyRound(end * hop, 4);
    if (exact) { events.push([from, to, pitch]); continue; }
    const loud = 10 ** (maxOf(smooth, start, end) / 20) / loudest;
    events.push([from, to, roundHalfEven(pitch), 0.9, Math.min(1.0, loud), 0.0, 0.0, 1.0]);
  }
  return events;
}

// ---- the worker job ------------------------------------------------------------------------------------------------

// worker.py's "pitch_line" (pitch_file): the whole track's line from mono samples, as plain lists, rounded as the
// desktop rounds them (midi 3 places, clarity 2, level 1; null where there's no pitch). 44100 Hz matches the desktop.
export function pitchLine(samples, sampleRate = SAMPLE_RATE, { report = null } = {}) {
  const { times, midi, clarity, level } = trackPitch(samples, sampleRate, { report });
  const onsets = voiceOnsets(samples, sampleRate);
  return {
    hop: times.length > 1 ? times[1] - times[0] : HOP / sampleRate,
    midi: Array.from(midi, (m) => (Number.isNaN(m) ? null : pyRound(m, 3))),
    clarity: Array.from(clarity, (c) => pyRound(c, 2)),
    level: Array.from(level, (v) => pyRound(v, 1)),
    onsets,
  };
}

// ---- what the view draws (src/ui/pitch_view.py) ------------------------------------------------------------------

export const STEP = 15;           // PitchCanvas.STEP: pixels per staff step
export const MARGIN = 120;        // PitchCanvas.MARGIN: room for the clefs and C names
export const BAND_STEP = 30;      // pixels per staff step with the note-high line
export const BAND_STEADY = 3.0, BAND_RACING = 30.0, BAND_THINNEST = 0.25;  // semitones a second; thinnest share
export const LOWEST = 36, HIGHEST = 96;  // the written range drawn: C2 to C7
// Write as: [label, rounding step, style].
export const WRITE_AS = [["Quarter tones (Stein-Zimmermann)", 0.5, "stein"], ["Arabic maqam quarter tones", 0.5, "arabic"],
  ["Semitones", 1.0, "plain"], ["Semitones with cents", 1.0, "cents"]];
// Bravura (SMuFL) accidentals by alter: Stein-Zimmermann, and Arabic maqam.
export const ACCIDENTAL = { "0.5": "", "1": "", "1.5": "", "-0.5": "", "-1": "", "-1.5": "" };
export const ARABIC = { "0.5": "", "1": "", "1.5": "", "-0.5": "", "-1": "", "-1.5": "" };
export const G_CLEF_8VA = "", G_CLEF_15MA = "";  // treble clefs with 8 or 15 above
export const LETTER_STEP = { C: 0, D: 1, E: 2, F: 3, G: 4, A: 5, B: 6 };

const NATURALS = [], NATURAL_POSITIONS = [];
for (let m = 0; m < 128; m++) {
  const i = [0, 2, 4, 5, 7, 9, 11].indexOf(m % 12);
  if (i >= 0) { NATURALS.push(m); NATURAL_POSITIONS.push((Math.floor(m / 12) - 1) * 7 + i); }
}

// Where a pitch sits on the staff in steps from C0 (a line or a space each step), between steps for sharps and quarter tones.
export function staffPosition(midi) {
  if (midi <= NATURALS[0]) return NATURAL_POSITIONS[0];
  const last = NATURALS.length - 1;
  if (midi >= NATURALS[last]) return NATURAL_POSITIONS[last];
  let j = 0;
  while (NATURALS[j + 1] <= midi) j++;
  if (midi === NATURALS[j]) return NATURAL_POSITIONS[j];
  const slope = (NATURAL_POSITIONS[j + 1] - NATURAL_POSITIONS[j]) / (NATURALS[j + 1] - NATURALS[j]);
  return slope * (midi - NATURALS[j]) + NATURAL_POSITIONS[j];
}

// PitchCanvas._relayout's written range: {low, high, trebleOnly, bassOnly} for the line (float32 midi), the written
// shift, the app's transpose and the clef choice ("both", "treble", "bass").
export function layoutRange(midi, { shift = 0, transpose = 0, clef = "both" } = {}) {
  const line = [];
  for (const m of midi) if (!Number.isNaN(m) && m !== null) line.push(f32(f32(m) - shift + transpose));
  const [lo, hi] = line.length ? [percentile32(line, 2), percentile32(line, 98)] : [99.0, 0.0];
  const trebleOnly = Boolean(shift) || clef === "treble";
  const bassOnly = !shift && clef === "bass";
  const bottom = trebleOnly ? 60 : 41, top = bassOnly ? 60 : 79;
  return {
    low: Math.trunc(Math.max(LOWEST, Math.min(bottom, Math.floor(lo) - 2))),
    high: Math.trunc(Math.min(HIGHEST, Math.max(top, Math.ceil(hi) + 2))),
    trebleOnly, bassOnly,
  };
}

// Staff steps from top to bottom, with room above and below (the canvas is steps * step pixels tall).
export const staffSteps = (low, high) => staffPosition(high) - staffPosition(low) + 10;
// PitchCanvas._relayout's step: the usual size, shrunk to fit ``fitHeight`` but never below 4.
export function stepFor(low, high, band, fitHeight = null) {
  const usual = band ? BAND_STEP : STEP;
  return fitHeight ? Math.max(4.0, Math.min(usual, fitHeight / staffSteps(low, high))) : usual;
}
// The y of a staff position (staffPosition(midi), or octave * 7 + LETTER_STEP[letter] for a written note).
export const yOf = (position, high, top, step) => top + (staffPosition(high) + 4 - position) * step;

// Ledger line positions for a written note's staff position. Staves: treble lines 30-38, bass 18-26, middle C 28.
export function ledgers(position, trebleOnly = false, bassOnly = false) {
  const range = (from, to, by) => { const out = []; for (let p = from; by > 0 ? p < to : p > to; p += by) out.push(p); return out; };
  if (trebleOnly && position <= 28) return range(28, position - 1, -2);
  if (bassOnly && position >= 28) return range(28, position + 1, 2);
  if (position === 28) return [28];
  if (position >= 40) return range(40, position + 1, 2);
  if (position <= 16) return range(16, position - 1, -2);
  return [];
}

// PitchCanvas._round: the notes the view shows from a pitchLine result. ``step`` 0.5 or 1.0 (WRITE_AS), ``speech`` for
// one a syllable. The view keeps the line as float32, as here.
export function viewNotes(result, { step = 0.5, speech = false } = {}) {
  const midi = Float32Array.from(result.midi, (m) => (m === null ? NaN : m));
  if (!midi.length) return [];
  const times = Float64Array.from(midi, (_, i) => i * result.hop);
  const level = result.level && result.level.length === midi.length ? result.level : null;
  const found = speech && level
    ? speechNotes(times, midi, level, result.onsets || [])
    : quarterToneNotes(times, midi, { hold: step === 0.5 ? 0.32 : 0.6 });
  return roundNotes(found, step);
}

// The note-high line's shapes (PitchCanvas._draw_band without the painting): for the stretch of the float32 line
// drawn (``line`` = midi[first:last] + transpose - shift, ``hop`` seconds apart), each voiced run between breaks
// (no pitch, beyond low - 6 / high + 6) and leaps (over 3 semitones): {start (index into line), end, pitch (smoothed
// over 5 moments), thick (0.25-1 of a staff space)}. Draw each run as a filled shape pitch -/+ step * thick (half a
// space each side), with an ellipse 0.6 * step * thick wide and step * thick tall at both ends.
export function bandRuns(lineIn, hop, low, high) {
  const line = Float32Array.from(lineIn, (m) => (m === null ? NaN : m));
  const n = line.length;
  const breaks = Array.from(line, (m) => Number.isNaN(m) || m < low - 6 || m > high + 6);
  const zero = (m) => (Number.isNaN(m) ? 0 : m);
  const jumps = new Array(n).fill(false);
  for (let i = 1; i < n; i++) jumps[i] = Math.abs(f32(zero(line[i]) - zero(line[i - 1]))) > 3;
  const out = [];
  let index = 0;
  while (index < n) {
    if (breaks[index]) { index++; continue; }
    let end = index + 1;
    while (end < n && !breaks[end] && !jumps[end]) end++;
    let run = Float64Array.from(line.subarray(index, end));
    if (run.length >= 5) run = uniformFilter1d(run, 5, "nearest");
    let speed;
    if (run.length > 2) {
      speed = new Float64Array(run.length);
      speed[0] = Math.abs((run[1] - run[0]) / hop);
      speed[run.length - 1] = Math.abs((run[run.length - 1] - run[run.length - 2]) / hop);
      for (let i = 1; i < run.length - 1; i++) speed[i] = Math.abs((run[i + 1] - run[i - 1]) / (2 * hop));
      speed = uniformFilter1d(speed, Math.min(9, speed.length), "nearest");
    } else speed = new Float64Array(run.length);
    const thick = Float64Array.from(speed, (s) =>
      Math.min(Math.max(1 - (s - BAND_STEADY) / (BAND_RACING - BAND_STEADY) * (1 - BAND_THINNEST), BAND_THINNEST), 1.0));
    out.push({ start: index, end, pitch: run, thick });
    index = end;
  }
  return out;
}
