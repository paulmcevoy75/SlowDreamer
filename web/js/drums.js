// Drum hits by instrument, and placing them on the beat grid: the desktop's src/features/drums.py rewritten for the
// web, with the librosa steps it uses (resample, percussive part, STFT, RMS, percentile, peak picking) in plain JS so
// the numbers match. No page code: drums-worker.js runs findDrums in the background.
//
// findDrums(samples, rate, beats, options) -> [{time, drum, strength}] sorted by time (drums.py detect_drums).
// placeDrums(hits, beats, bpm, options) -> which drums sound at which tick (DIVISIONS a beat), hands in voice 1.
import { FFT, hann } from "./fft.js";

export const ANALYSIS_RATE = 22050;
const HOP = 256;
// name: [General MIDI drum note, row label]
export const INSTRUMENTS = {
  kick: [36, "Kick"], snare: [38, "Snare"], tom: [47, "Tom"], hihat: [42, "Hi-hat"], hihat_foot: [44, "Hi-hat (foot)"],
  open_hat: [46, "Open hat"], ride: [51, "Ride"], cymbal: [49, "Crash"],
};
export const LANE_ORDER = ["cymbal", "ride", "open_hat", "hihat", "snare", "tom", "kick", "hihat_foot"];
// Frequency ranges (Hz) listened to separately, so hits played together are each heard.
export const BANDS = { low: [30, 150], mid: [180, 2500], high: [5000, 11000] };

// Weinberg's Guide to Standardized Drumset Notation (Percussive Arts Society): [step, octave, head].
export const DRUM_STAFF = {
  hihat_foot: ["D", 4, "x"], kick: ["F", 4, null], tom: ["D", 5, null], snare: ["C", 5, null], hihat: ["G", 5, "x"],
  open_hat: ["G", 5, "x"], ride: ["F", 5, "x"], cymbal: ["A", 5, "x"],
};
export const DRUM_NAMES = {
  hihat_foot: "Pedal Hi-Hat", kick: "Bass Drum", tom: "Tom", snare: "Snare", hihat: "Hi-Hat", open_hat: "Open Hi-Hat",
  ride: "Ride Cymbal", cymbal: "Crash Cymbal",
};
export const HANDS = new Set(["ride", "cymbal", "hihat", "open_hat", "snare", "tom"]);
// The staff's view (main_window.py): each drum as a MIDI note on the treble lines, and which get a cross.
export const DRUM_PLACES = { hihat_foot: 62, kick: 65, snare: 72, tom: 74, ride: 77, hihat: 79, open_hat: 79, cymbal: 81 };
export const DRUM_CROSSES = new Set([62, 77, 79, 81]);

// ---- librosa's steps -------------------------------------------------------------------------------------------

// soxr's "HQ" filter for exactly 2:1 (librosa.resample's default), measured from soxr itself: centre tap first,
// symmetric. Gives soxr's own output to about 1e-7.
const SOXR_HALF = [
  0.47843593, 0.31752712, 0.021483934, -0.10376474, -0.021244768, 0.059796467, 0.020850461, -0.040127859,
  -0.020307373, 0.028608445, 0.019624168, -0.020845246, -0.018811718, 0.015157149, 0.017882766, -0.010765791,
  -0.016851708, 0.0072632013, 0.015734274, -0.0044155819, -0.014547175, 0.002079241, 0.013307778, -0.00016031059,
  -0.012033751, -0.0014061718, 0.010742679, 0.0026677968, -0.0094517805, -0.0036615082, 0.0081775263, 0.0044176285,
  -0.0069353795, -0.0049623488, 0.0057395278, 0.0053191949, -0.0046026534, -0.0055100163, 0.0035357503,
  0.0055554928, -0.0025480054, -0.0054754298, 0.0016466833, 0.0052888873, -0.00083712192, -0.0050141606,
  0.00012269433, 0.0046687527, 0.00049510458, -0.0042692455, -0.001016577, 0.0038311982, 0.0014437148,
  -0.0033690231, -0.0017800237, 0.0028958416, 0.0020303465, -0.0024234166, -0.0022006612, 0.0019620629,
  0.0022978622, -0.001520603, -0.0023295495, 0.0011063458, 0.0023037982, -0.00072509283, -0.0022289627,
  0.00038118038, 0.0021134254, -7.7559263e-05, -0.0019654655, -0.00018414804, 0.00179305, 0.00040350342,
  -0.0016036918, -0.00058113557, 0.0014043408, 0.00071859686, -0.0012012657, -0.00081822951, 0.000999999,
  0.00088300381, -0.00080527773, -0.00091635587, 0.00062103127, 0.00092205312, -0.00045037453, -0.00090406404,
  0.00029563709, 0.00086640159, -0.00015841013, -0.00081304018, 3.9578939e-05, 0.00074779877, 6.0580409e-05,
  -0.00067425775, -0.00014235123, 0.00059567165, 0.00020646103, -0.00051500823, -0.00025403508, 0.00043477927,
  0.00028647855, -0.00035712391, -0.00030540663, 0.00028377696, 0.00031258218, -0.00021606461, -0.0003098062,
  0.00015494799, 0.00029889023, -0.00010102562, -0.00028158759, 5.4594362e-05, 0.00025956472, -1.5657221e-05,
  -0.00023432111, -1.598883e-05, 0.00020721997, 4.0753162e-05, -0.00017943821, -5.9183221e-05, 0.00015195727,
  7.1927672e-05, -0.00012558571, -7.9696532e-05, 0.00010094186, 8.32472e-05, -7.8456476e-05, -8.331053e-05,
  5.8459002e-05, 8.0605503e-05, -4.1064573e-05, -7.5810822e-05, 2.6324298e-05, 6.9537316e-05, -1.416693e-05,
  -6.232271e-05, 4.4503249e-06, 5.4639531e-05, 3.0267984e-06, -4.6863162e-05, -8.5046049e-06, 3.9306819e-05,
  1.2248347e-05, -3.2198092e-05, -1.4521996e-05, 2.5704023e-05, 1.5598896e-05, -1.9933774e-05, -1.5734404e-05,
  1.4926749e-05, 1.5153957e-05, -1.0706764e-05, -1.4079444e-05, 7.2389594e-06, 1.2676377e-05, -4.4739572e-06,
  -1.1100055e-05, 2.3457251e-06, 9.4701827e-06, -7.6869037e-07, -7.8775629e-06, -3.3396645e-07, 6.3889456e-06,
  1.0490185e-06, -5.04544e-06, -1.4568213e-06, 3.876652e-06, 1.6357662e-06, -2.8885697e-06, -1.6420963e-06,
  2.0789957e-06, 1.537308e-06, -1.4356046e-06, -1.3576355e-06, 9.5029827e-07, 1.1577067e-06, -5.7998113e-07,
  -9.3651761e-07, 3.2328535e-07, 7.2571856e-07, -1.527369e-07, -5.4543489e-07, 4.7861249e-08, 3.8972939e-07,
  1.056469e-08, -2.6359339e-07, -3.5564881e-08, 1.6612466e-07, 4.0396117e-08, -9.6391886e-08, -4.0279701e-08,
  4.7613867e-08, 2.4854671e-08, -1.0419171e-08, 1.1641532e-10, 7.5378921e-09, -4.2491592e-09, -2.2992026e-09,
  1.1350494e-09,
];

// To 22050 Hz. From 44100 this is soxr's filter; other rates use a windowed sinc, close but not identical.
export function resample(samples, rate) {
  if (rate === ANALYSIS_RATE) return Float32Array.from(samples);
  const out = new Float32Array(Math.ceil(samples.length * ANALYSIS_RATE / rate));
  const n = samples.length;
  if (rate === 2 * ANALYSIS_RATE) {
    const taps = SOXR_HALF, reach = taps.length - 1;
    for (let k = 0; k < out.length; k++) {
      const c = 2 * k;
      let sum = c < n ? taps[0] * samples[c] : 0;
      for (let m = 1; m <= reach; m++) {
        const a = c - m, b = c + m;
        sum += taps[m] * ((a >= 0 ? samples[a] : 0) + (b < n ? samples[b] : 0));
      }
      out[k] = sum;
    }
    return out;
  }
  // Kaiser-windowed sinc, from a table (512 points a zero crossing).
  const ratio = ANALYSIS_RATE / rate, scale = Math.min(1, ratio) * 0.97, ZEROS = 32, RES = 512;
  const table = new Float64Array(ZEROS * RES + 2);
  const beta = 9, i0 = (x) => { let s = 1, t = 1; for (let k = 1; k < 30; k++) { t *= (x / (2 * k)) ** 2; s += t; } return s; };
  for (let i = 0; i < table.length; i++) {
    const x = i / RES, w = x < ZEROS ? i0(beta * Math.sqrt(1 - (x / ZEROS) ** 2)) / i0(beta) : 0;
    table[i] = (x === 0 ? 1 : Math.sin(Math.PI * x) / (Math.PI * x)) * w;
  }
  const reach = ZEROS / scale;
  for (let k = 0; k < out.length; k++) {
    const centre = k / ratio, lo = Math.max(0, Math.ceil(centre - reach)), hi = Math.min(n - 1, Math.floor(centre + reach));
    let sum = 0;
    for (let i = lo; i <= hi; i++) {
      const p = Math.abs(centre - i) * scale * RES, j = p | 0;
      if (j >= ZEROS * RES) continue;
      sum += samples[i] * (table[j] + (p - j) * (table[j + 1] - table[j]));
    }
    out[k] = sum * scale;
  }
  return out;
}

// librosa.stft (centred, zero padding, Hann): {re, im} frame by frame, bins = n/2 + 1.
function stft(signal, n, hop) {
  const bins = n / 2 + 1, frames = 1 + Math.floor(signal.length / hop), half = n / 2;
  const fft = new FFT(n), win = hann(n), frame = new Float64Array(n), re = new Float64Array(bins), im = new Float64Array(bins);
  const outRe = new Float32Array(frames * bins), outIm = new Float32Array(frames * bins);
  for (let t = 0; t < frames; t++) {
    const from = t * hop - half;
    for (let i = 0; i < n; i++) {
      const j = from + i;
      frame[i] = j >= 0 && j < signal.length ? signal[j] * win[i] : 0;
    }
    fft.rfft(frame, re, im);
    outRe.set(re, t * bins); outIm.set(im, t * bins);
  }
  return { re: outRe, im: outIm, frames, bins };
}

function magnitude({ re, im }) {
  const out = new Float32Array(re.length);
  for (let i = 0; i < re.length; i++) out[i] = Math.hypot(re[i], im[i]);
  return out;
}

// librosa.istft (centred, Hann, length given).
function istft({ re, im, frames, bins }, n, hop, length) {
  const fft = new FFT(n), win = hann(n), half = n / 2, total = n + hop * (frames - 1);
  const sum = new Float64Array(total), norm = new Float64Array(total), out = new Float64Array(n);
  const fr = new Float64Array(bins), fi = new Float64Array(bins);
  for (let t = 0; t < frames; t++) {
    for (let k = 0; k < bins; k++) { fr[k] = re[t * bins + k]; fi[k] = im[t * bins + k]; }
    fft.irfft(fr, fi, out);
    for (let i = 0; i < n; i++) { sum[t * hop + i] += out[i] * win[i]; norm[t * hop + i] += win[i] * win[i]; }
  }
  const y = new Float32Array(length);
  for (let i = 0; i < length && i + half < total; i++) {
    const w = norm[i + half];
    y[i] = w > 1.1754943508222875e-38 ? sum[i + half] / w : sum[i + half];
  }
  return y;
}

// scipy.ndimage.median_filter on one line, size `size`, mode "reflect" (d c b a | a b c d).
function medianLine(line, size, out) {
  const L = line.length, r = size >> 1, at = (i) => {
    i = ((i % (2 * L)) + 2 * L) % (2 * L);
    return line[i < L ? i : 2 * L - 1 - i];
  };
  const sorted = new Float64Array(size);
  for (let k = 0; k < size; k++) sorted[k] = at(k - r);
  sorted.sort();
  const find = (v) => { let lo = 0, hi = size - 1; while (lo < hi) { const m = (lo + hi) >> 1; if (sorted[m] < v) lo = m + 1; else hi = m; } return lo; };
  for (let i = 0; i < L; i++) {
    out[i] = sorted[r];
    if (i + 1 === L) break;
    // slide: drop at(i - r), add at(i + r + 1)
    let p = find(at(i - r));
    const v = at(i + r + 1);
    while (p < size - 1 && sorted[p + 1] < v) { sorted[p] = sorted[p + 1]; p++; }
    while (p > 0 && sorted[p - 1] > v) { sorted[p] = sorted[p - 1]; p--; }
    sorted[p] = v;
  }
}

// librosa.effects.percussive(y, margin=2.0): the STFT's harmonic and percussive medians, a soft mask, back again.
function percussive(audio, margin, progress) {
  const N = 2048, H = 512, spec = stft(audio, N, H), { frames, bins } = spec, mag = magnitude(spec);
  progress(0.15);
  const harm = new Float32Array(mag.length), perc = new Float32Array(mag.length);
  const line = new Float64Array(frames), lineOut = new Float64Array(frames);
  for (let k = 0; k < bins; k++) {
    for (let t = 0; t < frames; t++) line[t] = mag[t * bins + k];
    medianLine(line, 31, lineOut);
    for (let t = 0; t < frames; t++) harm[t * bins + k] = lineOut[t];
  }
  progress(0.3);
  const column = new Float64Array(bins), columnOut = new Float64Array(bins);
  for (let t = 0; t < frames; t++) {
    for (let k = 0; k < bins; k++) column[k] = mag[t * bins + k];
    medianLine(column, 31, columnOut);
    for (let k = 0; k < bins; k++) perc[t * bins + k] = columnOut[k];
  }
  progress(0.4);
  // util.softmask(perc, harm * margin, power=2)
  for (let i = 0; i < mag.length; i++) {
    const x = perc[i], ref = Math.fround(harm[i] * margin), z = Math.max(x, ref);
    let mask = 0;
    if (!(z < 1.1754943508222875e-38)) {
      const a = (x / z) ** 2, b = (ref / z) ** 2;
      mask = a / (a + b);
    }
    spec.re[i] *= mask; spec.im[i] *= mask;
  }
  return istft(spec, N, H, audio.length);
}

// librosa.feature.rms(S=..., frame_length=n)
function rms(mag, frames, bins, n) {
  const out = new Float64Array(frames);
  for (let t = 0; t < frames; t++) {
    let sum = 0;
    for (let k = 0; k < bins; k++) {
      let x = mag[t * bins + k] ** 2;
      if (k === 0 || (k === bins - 1 && n % 2 === 0)) x *= 0.5;
      sum += x;
    }
    out[t] = Math.sqrt(2 * sum / (n * n));
  }
  return out;
}

// numpy.percentile, linear
function percentile(values, q) {
  const a = Float64Array.from(values).sort(), h = (a.length - 1) * q / 100, lo = Math.floor(h), t = h - lo;
  if (lo + 1 >= a.length) return a[a.length - 1];
  const below = a[lo], above = a[lo + 1], diff = above - below;
  return t >= 0.5 ? above - diff * (1 - t) : below + diff * t;
}

// drums.py _peak_pick: the same steps as librosa's peak_pick.
export function peakPick(x, preMax, postMax, preAvg, postAvg, delta, wait) {
  const size = x.length, peaks = [];
  if (!size) return peaks;
  const max = (a, b) => { let m = -Infinity; for (let i = a; i < b; i++) if (x[i] > m) m = x[i]; return m; };
  const mean = (a, b) => { let s = 0; for (let i = a; i < b; i++) s += x[i]; return s / (b - a); };
  let n = 1;
  if (x[0] >= max(0, Math.min(postMax, size)) && x[0] >= mean(0, Math.min(postAvg, size)) + delta) {
    peaks.push(0);
    n = wait + 1;
  }
  while (n < size) {
    if (x[n] === max(Math.max(0, n - preMax), Math.min(n + postMax, size))
        && x[n] >= mean(Math.max(0, n - preAvg), Math.min(n + postAvg, size)) + delta) {
      peaks.push(n);
      n += wait + 1;
    } else n++;
  }
  return peaks;
}

// ---- the finder ------------------------------------------------------------------------------------------------

function rowsOf(bins, low, high) {
  const rows = [];
  for (let k = 0; k < bins; k++) { const f = k * ANALYSIS_RATE / 1024; if (f >= low && f < high) rows.push(k); }
  return rows;
}

// Times (frames) where one frequency range suddenly gets louder, judged against the few seconds around it.
function bandOnsets(spec, frames, bins, low, high, delta) {
  const rows = rowsOf(bins, low, high), flux = new Float64Array(frames);
  for (let t = 1; t < frames; t++) {
    let sum = 0;
    for (const k of rows) {
      const d = Math.log1p(100 * spec[t * bins + k]) - Math.log1p(100 * spec[(t - 1) * bins + k]);
      if (d > 0) sum += d;
    }
    flux[t] = sum / rows.length;
  }
  const window = Math.floor(3 * ANALYSIS_RATE / HOP), normal = new Float64Array(frames);
  for (let i = 0; i < frames; i += 16) {
    const scale = percentile(flux.subarray(Math.max(0, i - window), i + window + 1), 95) + 1e-6;
    for (let j = i; j < Math.min(frames, i + 16); j++) normal[j] = flux[j] / scale;
  }
  const peaks = peakPick(normal, 2, 2, 8, 8, delta, Math.floor(0.06 * ANALYSIS_RATE / HOP));
  return { peaks, normal };
}

const py3 = (x) => pyRound(x * 1000) / 1000;

// Drum hits as {time, drum, strength 0-1}, sorted by time. `beats` isn't needed to find them (placeDrums uses it).
// options: {start, end} in seconds of `samples`, onProgress(fraction).
export function findDrums(samples, rate, beats = null, options = {}) {
  const { start = 0, end = null, onProgress = () => {} } = options;
  const first = Math.floor(start * rate), last = end == null ? samples.length : Math.floor(end * rate);
  const audio = resample(samples.subarray(first, last), rate);
  onProgress(0.05);
  if (audio.length < ANALYSIS_RATE / 2) return [];
  const part = percussive(audio, 2.0, (f) => onProgress(0.05 + f));
  onProgress(0.6);
  const spec1 = stft(part, 1024, HOP), { frames, bins } = spec1, spectrogram = magnitude(spec1);
  spec1.re = spec1.im = null;
  const loudness = rms(spectrogram, frames, bins, 1024);
  const quiet = percentile(loudness, 20) * 0.5;
  const hits = [];
  const strength = (frame, normal) => py3(Math.min(1, normal[frame] / 3));

  // Each hit must stand well out from the few seconds around it.
  let { peaks, normal } = bandOnsets(spectrogram, frames, bins, ...BANDS.low, 0.7);
  for (const frame of peaks) if (loudness[frame] > quiet && normal[frame] > 0.8) hits.push([frame, "kick", strength(frame, normal)]);
  ({ peaks, normal } = bandOnsets(spectrogram, frames, bins, ...BANDS.mid, 0.55));
  const midRows = rowsOf(bins, 180, 2500);
  for (const frame of peaks) {
    if (loudness[frame] <= quiet || normal[frame] < 0.7) continue;
    // A tom rings at one pitch; a snare is a burst of noise.
    const to = Math.min(frames, frame + 6);
    let top = -Infinity, total = 0;
    for (const k of midRows) {
      let s = 0;
      for (let t = frame; t < to; t++) s += spectrogram[t * bins + k];
      s /= to - frame;
      top = Math.max(top, s); total += s;
    }
    const tonal = top / (total / midRows.length + 1e-9);
    hits.push([frame, tonal > 12 ? "tom" : "snare", strength(frame, normal)]);
  }
  onProgress(0.7);
  ({ peaks, normal } = bandOnsets(spectrogram, frames, bins, ...BANDS.high, 0.4));
  const highRows = rowsOf(bins, 5000, 11000);
  // How long a cymbal rings is measured on the untouched sound: separating out the attacks strips a ride's ring.
  const full = magnitude(stft(audio, 1024, HOP));
  onProgress(0.9);
  const high = new Float64Array(frames);
  for (let t = 0; t < frames; t++) {
    let s = 0;
    for (const k of highRows) s += full[t * bins + k];
    high[t] = s / highRows.length;
  }
  const ring = Math.floor(0.25 * ANALYSIS_RATE / HOP);
  for (const frame of peaks) {
    if (loudness[frame] <= quiet || normal[frame] < 0.6) continue;
    let attack = 0;
    for (let t = frame; t < Math.min(frames, frame + 3); t++) attack = Math.max(attack, high[t]);
    attack = attack || 1e-9;
    let tail = 0;
    if (frame + ring < frames) {
      const a = frame + (ring >> 1);
      for (let t = a; t < frame + ring; t++) tail += high[t];
      tail /= frame + ring - a;
    }
    const decay = tail / attack, level = strength(frame, normal);
    let name;
    if (decay > 0.45) name = level > 0.9 && decay > 0.6 ? "cymbal" : "ride";
    // Rings a little: usually the ride; an open hi-hat is a loud, splashy hit.
    else if (decay > 0.28) name = level > 0.85 ? "open_hat" : "ride";
    else name = "hihat";
    hits.push([frame, name, level]);
  }
  onProgress(1);
  const seconds = HOP / ANALYSIS_RATE;
  return hits
    .map(([frame, drum, s]) => ({ time: pyRound((frame * seconds + start) * 1e4) / 1e4, drum, strength: s }))
    .sort((a, b) => a.time - b.time || (a.drum < b.drum ? -1 : a.drum > b.drum ? 1 : 0) || a.strength - b.strength);
}

// ---- placing and notation --------------------------------------------------------------------------------------

export const DIVISIONS = 420;  // ticks a beat (score_export.py)

// Python's round(): halves go to the even number.
export function pyRound(x) {
  const f = Math.floor(x), d = x - f;
  return d > 0.5 ? f + 1 : d < 0.5 ? f : f % 2 === 0 ? f : f + 1;
}
const mod = (a, b) => ((a % b) + b) % b;

// Seconds to beats along the found beats, or a steady tempo (score_export.Grid).
export class Grid {
  constructor(beats = null, bpm = null, origin = 0) {
    this.beats = [...(beats || [])];
    this.period = 60 / (bpm || 120);
    this.origin = origin;
  }

  beatOf(seconds) {
    const b = this.beats;
    if (b.length < 2) return (seconds - this.origin) / this.period;
    let lo = 0, hi = b.length;
    while (lo < hi) { const m = (lo + hi) >> 1; if (b[m] <= seconds) lo = m + 1; else hi = m; }
    const index = Math.max(0, Math.min(lo - 1, b.length - 2));
    return index + (seconds - b[index]) / (b[index + 1] - b[index]);
  }
}

const COMPOUND_PARTS = { 1: 1, 2: 3, 4: 6 };
const LIGHT = 16, LIGHT_REACH = 0.07;

// A time in beats moved to the nearest written place (notation.snap_beat).
export function snapBeat(position, subdivision, even = true, swing = true, triplets = true, compound = false) {
  if (subdivision === LIGHT) {
    const placed = snapBeat(position, 4, true, swing, triplets, compound);
    return Math.abs(placed - position) <= LIGHT_REACH ? placed : position;
  }
  if (compound) {
    const parts = COMPOUND_PARTS[subdivision] ?? 3;
    return pyRound(position * parts) / parts;
  }
  const beat = Math.floor(position), fraction = position - beat;
  if (swing && subdivision >= 2 && fraction >= 0.58 && fraction <= 0.72) return beat + 0.5;
  if (swing && subdivision >= 4) {
    for (const [low, place] of [[0.29, 0.25], [0.79, 0.75]]) if (low <= fraction && fraction <= low + 0.07) return beat + place;
  }
  const straight = pyRound(fraction * subdivision) / subdivision;
  let best = straight, error = Math.abs(fraction - straight);
  const tuplets = subdivision >= 2 && triplets ? [3] : [];
  if (!even && subdivision >= 4) tuplets.push(5, 6, 7);
  for (const parts of tuplets) {
    const place = pyRound(fraction * parts) / parts;
    if (Math.abs(fraction - place) < error * 0.5 && error > 0.04) { best = place; error = Math.abs(fraction - place); }
  }
  return beat + best;
}

// When the ride keeps time, a closed hi-hat on beats 2 and 4 is played with the foot. chosen: [[time, drum]].
export function footHihat(chosen, positionOf, perBar) {
  const rides = chosen.filter(([, n]) => n === "ride").length, hats = chosen.filter(([, n]) => n === "hihat").length;
  if (!(rides > 2 * hats && (perBar === 2 || perBar === 4))) return chosen;
  return chosen.map(([t, name]) => {
    const position = positionOf(t);
    if (name === "hihat" && Math.abs(position - pyRound(position)) < 0.12 && mod(mod(pyRound(position), perBar), 2) === 1) name = "hihat_foot";
    return [t, name];
  });
}

// The drums on the beat grid (the first half of drums.to_music_xml): {triplets, subdivision, origin,
// ticks: [{tick, voice, drums}]}, ticks counted from the first bar line, voice 1 hands (stems up), 2 feet.
// Fast tunes (over 180) in eighths; triplets only when the drummer really plays them.
export function placeDrums(hits, beats, bpm, options = {}) {
  const { perBar = 4, start = 0, end = null, firstBar = 0, swing = true, compound = false } = options;
  const grid = new Grid(beats, bpm, start);
  const subdivision = options.subdivision ?? ((bpm || 120) > 180 ? 2 : 4);
  const origin = firstBar - perBar * Math.max(0, Math.ceil(firstBar / perBar));
  let chosen = hits.filter((h) => h.time >= start && (end == null || h.time < end)).map((h) => [h.time, h.drum]);
  // Loose timing in straight time would otherwise be written as triplets here and there.
  let nearTriplet = 0, nearStraight = 0;
  for (const [t] of chosen) {
    const fraction = mod(grid.beatOf(t) - origin, 1);
    const triplet = Math.min(Math.abs(fraction - 1 / 3), Math.abs(fraction - 2 / 3));
    let straight = Infinity;
    for (let k = 0; k < 5; k++) straight = Math.min(straight, Math.abs(fraction - k / 4));
    if (triplet < straight && triplet < 0.04) nearTriplet++;
    if (straight <= triplet) nearStraight++;
  }
  const triplets = nearTriplet > 0.35 * Math.max(1, nearTriplet + nearStraight);
  const lastTick = end != null ? pyRound((grid.beatOf(end) - origin) * DIVISIONS) : null;
  chosen = footHihat(chosen, (t) => grid.beatOf(t) - origin, compound ? perBar * 3 : perBar);
  const voices = { 1: new Map(), 2: new Map() };
  for (const [t, name] of chosen) {
    const tick = pyRound(snapBeat(grid.beatOf(t) - origin, subdivision, true, swing, triplets, compound) * DIVISIONS);
    if (lastTick != null && tick >= lastTick) continue;  // pulled past the end by rounding
    const voice = voices[HANDS.has(name) ? 1 : 2];
    if (!voice.has(tick)) voice.set(tick, new Set());
    voice.get(tick).add(name);
  }
  const ticks = [];
  for (const v of [1, 2]) {
    for (const [tick, names] of voices[v]) {
      ticks.push({ tick, voice: v, drums: [...names].sort((a, b) => LANE_ORDER.indexOf(a) - LANE_ORDER.indexOf(b)) });
    }
  }
  ticks.sort((a, b) => a.tick - b.tick || a.voice - b.voice);
  return { triplets, subdivision, origin, ticks };
}

// The drum part on a staff: [start, end, place] with DRUM_PLACES (crosses for DRUM_CROSSES).
export function staffNotes(hits) {
  return hits.map((h) => [h.time, h.time + 0.1, DRUM_PLACES[h.drum] ?? 72]).sort((a, b) => a[0] - b[0] || a[2] - b[2]);
}

// [start, end, GM drum note, velocity] for MIDI on channel 10 (drums.to_midi_notes).
export function toMidiNotes(hits, start = 0, end = null) {
  return hits.filter((h) => h.time >= start && (end == null || h.time < end))
    .map((h) => [h.time, h.time + 0.08, INSTRUMENTS[h.drum][0], Math.min(127, 40 + Math.trunc(h.strength * 87))]);
}

// Plain drum tab: one row per instrument, sixteenth notes, one line per bar (drums.to_text_grid).
export function toTextGrid(hits, beats, perBar = 4, start = 0, end = null) {
  const gridBeats = (beats || []).filter((b) => b >= start && (end == null || b <= end));
  if (gridBeats.length < 2) return "No beat grid: run Beat detection first.";
  const rows = Object.fromEntries(LANE_ORDER.map((n) => [n, []]));
  for (let i = 0; i < gridBeats.length - 1; i++) {
    const step = (gridBeats[i + 1] - gridBeats[i]) / 4;
    for (let part = 0; part < 4; part++) {
      const slot = gridBeats[i] + part * step;
      for (const name of LANE_ORDER) rows[name].push(hits.some((h) => h.drum === name && Math.abs(h.time - slot) < step / 2) ? "x" : "-");
    }
  }
  const lines = [], bar = perBar * 4;
  for (let offset = 0; offset < rows[LANE_ORDER[0]].length; offset += bar) {
    for (const name of LANE_ORDER) lines.push(INSTRUMENTS[name][1].padEnd(9) + "|" + rows[name].slice(offset, offset + bar).join("") + "|");
    lines.push("");
  }
  return lines.join("\n");
}
