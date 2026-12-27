// Split Percussive Sounds (dance steps, hand drums), as the desktop's worker.split_percussive: librosa's
// harmonic/percussive separation (median filters 31 wide across time and across pitch, soft masks with margins
// 1 and 2) on a 2048-point spectrogram, hop 512. Instant next to the splitter, and rough. No download needed.
//
// In:  {samples: Float32Array (mono)}
// Out: {type: "progress", fraction} | {type: "done", parts: {percussive, melody}} | {type: "error", text}

import { FFT } from "./fft.js";

const N = 2048, HOP = 512, BINS = N / 2 + 1, KERNEL = 31, HALF = 15;
const MARGIN_H = 1, MARGIN_P = 2;
const CHUNK = 1024;   // frames worked on at a time (plus HALF either side), so long tracks fit in memory

// scipy's "reflect" edges: d c b a | a b c d | d c b a
function reflect(i, n) {
  while (i < 0 || i >= n) i = i < 0 ? -i - 1 : 2 * n - i - 1;
  return i;
}

// Median of 31 values by a partial sort (quickselect on a scratch array)
const scratch = new Float64Array(KERNEL);
function median31() {
  let lo = 0, hi = KERNEL - 1;
  const k = HALF, a = scratch;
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

// librosa.util.softmask(X, X_ref, power=2, split_zeros=False)
function softmask(x, ref) {
  const z = Math.max(x, ref);
  if (z < 1.1754944e-38) return 0;   // librosa: where both are tiny, the mask is 0
  const a = (x / z) ** 2, b = (ref / z) ** 2;
  return a / (a + b);
}

function split(samples) {
  const n = samples.length, fft = new FFT(N);
  const window = new Float64Array(N);
  for (let i = 0; i < N; i++) window[i] = 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / N);   // periodic Hann
  const frames = 1 + Math.floor(n / HOP);
  // librosa.stft(center=True, pad_mode="constant"): frame t covers samples t*HOP - N/2 ..
  const frameSamples = (t, out) => {
    const start = t * HOP - N / 2;
    for (let i = 0; i < N; i++) { const p = start + i; out[i] = p >= 0 && p < n ? samples[p] * window[i] : 0; }
  };
  const out = new Float64Array(n + N), norm = new Float64Array(n + N);
  const seg = new Float64Array(N), re = new Float64Array(BINS), im = new Float64Array(BINS);
  const oRe = new Float64Array(BINS), oIm = new Float64Array(BINS), back = new Float64Array(N);
  for (let c0 = 0; c0 < frames; c0 += CHUNK) {
    const c1 = Math.min(frames, c0 + CHUNK);
    const f0 = c0 - HALF, f1 = c1 + HALF;     // frames needed (reflected at the track's ends)
    const count = f1 - f0;
    const mag = new Float32Array(count * BINS), sRe = new Float32Array((c1 - c0) * BINS), sIm = new Float32Array((c1 - c0) * BINS);
    for (let k = 0; k < count; k++) {
      const t = reflect(f0 + k, frames);
      frameSamples(t, seg);
      fft.rfft(seg, re, im);
      for (let b = 0; b < BINS; b++) mag[k * BINS + b] = Math.hypot(re[b], im[b]);
      const own = f0 + k;
      if (own >= c0 && own < c1) {
        sRe.set(Float32Array.from(re), (own - c0) * BINS);
        sIm.set(Float32Array.from(im), (own - c0) * BINS);
      }
    }
    for (let t = c0; t < c1; t++) {
      const k = t - f0;
      for (let b = 0; b < BINS; b++) {
        // harmonic: the median across time at this pitch; percussive: across pitch at this moment
        for (let j = 0; j < KERNEL; j++) scratch[j] = mag[(k - HALF + j) * BINS + b];
        const harm = median31();
        for (let j = 0; j < KERNEL; j++) scratch[j] = mag[k * BINS + reflect(b - HALF + j, BINS)];
        const perc = median31();
        const mask = softmask(perc, harm * MARGIN_P);
        const idx = (t - c0) * BINS + b;
        oRe[b] = sRe[idx] * mask; oIm[b] = sIm[idx] * mask;
      }
      fft.irfft(oRe, oIm, back);
      const start = t * HOP;   // in the padded signal (N/2 ahead)
      for (let i = 0; i < N; i++) { out[start + i] += back[i] * window[i]; norm[start + i] += window[i] * window[i]; }
    }
    self.postMessage({ type: "progress", fraction: c1 / frames });
  }
  const hits = new Float32Array(n), melody = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const p = i + N / 2, w = norm[p];
    hits[i] = w > 1e-10 ? out[p] / w : out[p];   // librosa.istft divides by the summed squared window
    melody[i] = samples[i] - hits[i];
  }
  return { percussive: hits, melody };
}

self.onmessage = (e) => {
  try {
    const parts = split(e.data.samples);
    self.postMessage({ type: "done", parts }, [parts.percussive.buffer, parts.melody.buffer]);
  } catch (error) {
    self.postMessage({ type: "error", text: String(error && error.message || error) });
  }
};

self.percussiveSplit = split;   // for the tests
