// Listen in slow motion (the desktop's worker.detect_chunk with ``slow``): each 12 s chunk (plus half a second either
// side) has its drum-like sounds taken out (librosa.effects.harmonic, margin 1), is slowed down with the pitch kept
// (librosa.effects.time_stretch, a phase vocoder), and only then heard by the note finder; the notes' times are
// scaled back, notes owned by a neighbouring chunk are left out, and faint notes are dropped (slow listening smears
// drums and held notes into faint false ones), except from C6 up, which are kept down to 0.2.
//
// No DOM: usable in a worker and in Node.
//
//   harmonic(samples, sampleRate, margin, {nFft, hop})   librosa.effects.harmonic
//   timeStretch(samples, speed, {nFft, hop, sampleRate})  librosa.effects.time_stretch
//   listeningSpeed(bpm)                                   MainWindow._listening_speed: 0.5, 0.33 from 220, 0.25 from 300
//   chunks(length, sampleRate)                            the desktop's 12 s chunks with their half-second pads
//   slowChunk(samples, chunk, speed, options)             {heard, mapBack(notes)} for one chunk
//
// The desktop does this at 44100 Hz with librosa's 2048-point frames, hop 512, then Basic Pitch resamples to 22050.
// At 22050 Hz the same frames in seconds and the same Hz per bin are 1024 points, hop 256 (`desktopFrames`), which is
// what slowChunk uses unless told otherwise; harmonic/timeStretch called with {nFft: 2048, hop: 512} are librosa's
// own defaults, sample for sample.

import { FFT } from "./fft.js";

export const SLOW_RATE = 0.5;            // worker.SLOW_RATE
export const HIGH_FROM = 84;             // worker.HIGH_FROM (C6)
export const HIGH_CUT = 0.2;             // worker.HIGH_CUT
export const CUT = 0.3;                  // detect_chunk's cut
export const NOTE_CHUNK_SECONDS = 12.0;  // worker.NOTE_CHUNK_SECONDS
export const PAD_SECONDS = 0.5;
const KERNEL = 31;                       // librosa hpss kernel_size
const TINY32 = 1.1754943508222875e-38;   // np.finfo(np.float32).tiny
const f32 = Math.fround;

// The frame size giving the desktop's 44100 Hz analysis (2048 points, hop 512) at another sample rate.
export function desktopFrames(sampleRate) {
  const nFft = 2 ** Math.round(Math.log2((2048 * sampleRate) / 44100));
  return { nFft, hop: nFft / 4 };
}

function framesFor(options, sampleRate) {
  if (options && options.nFft) return { nFft: options.nFft, hop: options.hop || options.nFft / 4 };
  return sampleRate ? desktopFrames(sampleRate) : { nFft: 2048, hop: 512 };
}

// MainWindow._listening_speed for the standard finder with slow motion on: the speed follows the main tempo.
export function listeningSpeed(bpm) {
  bpm = bpm || 0;
  if (bpm >= 300) return 0.25;
  if (bpm >= 220) return 0.33;
  return SLOW_RATE;
}

function hannWindow(n) {
  const w = new Float64Array(n);
  for (let i = 0; i < n; i++) w[i] = 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / n);   // scipy get_window, fftbins=True
  return w;
}

// librosa.stft(y, n_fft, hop, center=True, pad_mode="constant"), kept as complex64 like librosa's (float32 parts).
export function stft(samples, nFft = 2048, hop = 512) {
  const n = samples.length, bins = nFft / 2 + 1, frames = 1 + Math.floor(n / hop);
  const fft = new FFT(nFft), window = hannWindow(nFft);
  const re = new Float32Array(frames * bins), im = new Float32Array(frames * bins);
  const seg = new Float64Array(nFft), r = new Float64Array(bins), i_ = new Float64Array(bins);
  for (let t = 0; t < frames; t++) {
    const start = t * hop - nFft / 2;
    for (let i = 0; i < nFft; i++) { const p = start + i; seg[i] = p >= 0 && p < n ? samples[p] * window[i] : 0; }
    fft.rfft(seg, r, i_);
    re.set(r, t * bins);
    im.set(i_, t * bins);
  }
  return { re, im, frames, bins, nFft, hop };
}

// librosa.istft(D, length=length) for a centred STFT: only the frames that reach the output are used, and the sum is
// divided by the summed squared window wherever that isn't (nearly) zero.
export function istft(spec, length) {
  const { re, im, bins, nFft, hop } = spec;
  const frames = Math.min(spec.frames, Math.ceil((length + 2 * (nFft / 2)) / hop));
  const fft = new FFT(nFft), window = hannWindow(nFft);
  const size = nFft + hop * Math.max(0, frames - 1);
  const sum = new Float64Array(size), norm = new Float64Array(size);
  const r = new Float64Array(bins), i_ = new Float64Array(bins), back = new Float64Array(nFft);
  for (let t = 0; t < frames; t++) {
    for (let b = 0; b < bins; b++) { r[b] = re[t * bins + b]; i_[b] = im[t * bins + b]; }
    fft.irfft(r, i_, back);
    const at = t * hop;
    for (let i = 0; i < nFft; i++) { sum[at + i] += back[i] * window[i]; norm[at + i] += window[i] * window[i]; }
  }
  const out = new Float32Array(length);
  for (let i = 0; i < length; i++) {
    const p = i + nFft / 2;
    if (p >= size) break;
    const w = f32(norm[p]);
    out[i] = w > TINY32 ? sum[p] / w : sum[p];
  }
  return out;
}

// scipy.ndimage's "reflect" edges: d c b a | a b c d | d c b a
function reflect(i, n) {
  while (i < 0 || i >= n) i = i < 0 ? -i - 1 : 2 * n - i - 1;
  return i;
}

// Exact median of a scratch array (quickselect)
function median(a) {
  const k = a.length >> 1;
  let lo = 0, hi = a.length - 1;
  while (hi > lo) {
    const pivot = a[(lo + hi) >> 1];
    let i = lo, j = hi;
    while (i <= j) {
      while (a[i] < pivot) i++;
      while (a[j] > pivot) j--;
      if (i <= j) { const t = a[i]; a[i] = a[j]; a[j] = t; i++; j--; }
    }
    if (k <= j) hi = j; else if (k >= i) lo = i; else break;
  }
  return a[k];
}

// librosa.decompose.hpss(D, kernel_size=31, power=2, margin=margin)[0]: the harmonic part of a spectrogram.
export function hpssHarmonic(spec, margin = 1.0) {
  const { re, im, frames, bins } = spec;
  const mag = new Float32Array(frames * bins);
  for (let i = 0; i < mag.length; i++) mag[i] = Math.hypot(re[i], im[i]);
  const half = KERNEL >> 1, scratch = new Float32Array(KERNEL);
  const splitZeros = margin === 1;          // librosa: both margins 1, so where both filters are ~0 the mask is 0.5
  const outRe = new Float32Array(re.length), outIm = new Float32Array(im.length);
  for (let t = 0; t < frames; t++) {
    for (let b = 0; b < bins; b++) {
      for (let j = 0; j < KERNEL; j++) scratch[j] = mag[reflect(t - half + j, frames) * bins + b];
      const harm = median(scratch);           // across time at this pitch
      for (let j = 0; j < KERNEL; j++) scratch[j] = mag[t * bins + reflect(b - half + j, bins)];
      const perc = f32(median(scratch) * margin);   // across pitch at this moment
      // util.softmask(harm, perc * margin, power=2, split_zeros)
      const z = Math.max(harm, perc);
      let mask;
      if (z < TINY32) mask = splitZeros ? 0.5 : 0;
      else { const a = f32(f32(harm / z) ** 2), c = f32(f32(perc / z) ** 2); mask = f32(a / f32(a + c)); }
      const at = t * bins + b;
      outRe[at] = re[at] * mask;
      outIm[at] = im[at] * mask;
    }
  }
  return { ...spec, re: outRe, im: outIm };
}

// librosa.effects.harmonic(y, margin): the sound without its drum-like (percussive) part.
export function harmonic(samples, sampleRate, margin = 1.0, options = {}) {
  const { nFft, hop } = framesFor(options, sampleRate);
  return istft(hpssHarmonic(stft(samples, nFft, hop), margin), samples.length);
}

// numpy's round (half to even), as Python's round()
function roundEven(x) {
  const r = Math.round(x);
  return Math.abs(x % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r;
}

// librosa.phase_vocoder(D, rate): float32 phase accumulator and the float32/float64 mix of librosa's numpy code.
export function phaseVocoder(spec, rate) {
  const { re, im, frames, bins, nFft, hop } = spec;
  const steps = Math.ceil(frames / rate);                    // np.arange(0, frames, rate)
  const outRe = new Float32Array(steps * bins), outIm = new Float32Array(steps * bins);
  const val = 1 / (nFft * (1 / (2 * Math.PI)));               // np.fft.rfftfreq(n_fft, d=1/(2 pi))
  const advance = new Float64Array(bins);
  for (let b = 0; b < bins; b++) advance[b] = hop * (b * val);
  const acc = new Float32Array(bins);
  for (let b = 0; b < bins; b++) acc[b] = Math.atan2(im[b], re[b]);
  const col = (t, b) => (t < frames ? t * bins + b : -1);    // two zero columns padded after the end
  for (let s = 0; s < steps; s++) {
    const step = s * rate, t0 = Math.floor(step), alpha = step % 1;
    for (let b = 0; b < bins; b++) {
      const i0 = col(t0, b), i1 = col(t0 + 1, b);
      const r0 = i0 < 0 ? 0 : re[i0], m0 = i0 < 0 ? 0 : im[i0], r1 = i1 < 0 ? 0 : re[i1], m1 = i1 < 0 ? 0 : im[i1];
      const mag = (1 - alpha) * f32(Math.hypot(r0, m0)) + alpha * f32(Math.hypot(r1, m1));
      const phase = acc[b];
      outRe[s * bins + b] = mag * f32(Math.cos(phase));
      outIm[s * bins + b] = mag * f32(Math.sin(phase));
      let d = f32(f32(Math.atan2(m1, r1)) - f32(Math.atan2(m0, r0))) - advance[b];
      d -= 2 * Math.PI * roundEven(d / (2 * Math.PI));
      acc[b] = acc[b] + (advance[b] + d);
    }
  }
  return { ...spec, re: outRe, im: outIm, frames: steps };
}

// librosa.effects.time_stretch(y, rate): speed < 1 is slower, the pitch kept. Length round(n / speed).
export function timeStretch(samples, speed, options = {}) {
  const { nFft, hop } = framesFor(options, options.sampleRate);
  return istft(phaseVocoder(stft(samples, nFft, hop), speed), roundEven(samples.length / speed));
}

// The desktop's chunks: chunk i is [12i, 12i + 12) s and hears from half a second before to half a second after.
export function chunks(length, sampleRate) {
  const out = [], count = Math.max(1, Math.ceil(length / sampleRate / NOTE_CHUNK_SECONDS));
  const pad = Math.trunc(PAD_SECONDS * sampleRate);
  for (let index = 0; index < count; index++) {
    const start = Math.trunc(index * NOTE_CHUNK_SECONDS * sampleRate);
    const end = start + Math.trunc(NOTE_CHUNK_SECONDS * sampleRate);
    const first = Math.max(0, start - pad), last = Math.min(length, end + pad);
    out.push({ index, start, end, first, last });
  }
  return out;
}

// Python's round(x, places) (exact decimal rounding of the double; ties can't occur at 3 or 4 places)
const round = (x, places) => Number(x.toFixed(places));

// One chunk, listened to at `speed` (1 = normal: harmonic only, as the desktop does too):
//   samples: the whole track (mono) at sampleRate; chunk: from chunks()
//   options: {sampleRate (22050), cut (0.3), nFft/hop (desktopFrames), quantize (true: 16-bit WAV as the desktop)}
// Returns null when the desktop would find nothing (too short or silent), else {heard, mapBack}: `heard` is what
// Basic Pitch should hear (same sample rate); mapBack(notes) takes its [start, end, midi, confidence] notes (in
// `heard`'s time) and returns the chunk's notes in the track's time, rounded as the desktop rounds them.
export function slowChunk(samples, chunk, speed = SLOW_RATE, options = {}) {
  const sampleRate = options.sampleRate || 22050, cut = options.cut ?? CUT;
  const audio = samples.subarray(chunk.first, chunk.last);
  if (audio.length < Math.floor(sampleRate / 10) || chunk.start >= chunk.first + audio.length) return null;
  let peak = 0;
  for (let i = 0; i < audio.length; i++) peak = Math.max(peak, Math.abs(audio[i]));
  if (peak < 1e-4) return null;
  const frames = framesFor(options, sampleRate);
  let heard = harmonic(audio, sampleRate, 1.0, frames);
  if (speed < 1) heard = timeStretch(heard, speed, frames);
  if (options.quantize !== false) {
    // sf.write(..., subtype="PCM_16") then librosa.load: x * 32767 rounded, read back / 32768 (clipped here)
    for (let i = 0; i < heard.length; i++) heard[i] = Math.round(Math.max(-1, Math.min(1, heard[i])) * 32767) / 32768;
  }
  const offset = chunk.first / sampleRate, from = chunk.start / sampleRate, to = chunk.end / sampleRate;
  const mapBack = (notes) => {
    const out = [];
    for (const [s, e, midi, confidence] of notes) {
      const begin = s * speed + offset;
      if (!(from <= begin && begin < to)) continue;      // a neighbouring chunk owns this note
      if (speed < 1 && confidence < (midi >= HIGH_FROM ? Math.min(cut, HIGH_CUT) : cut)) continue;
      out.push([round(begin, 4), round(e * speed + offset, 4), midi, round(confidence, 3)]);
    }
    return out;
  };
  return { heard, mapBack };
}
