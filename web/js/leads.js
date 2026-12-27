// Take Out the Lead Instruments: the desktop's two recipes (src/features/leads/recipes.py hot_club and horns), step
// by step: ts_spots.py (with ts_scratch / ts_len), refine.py / refine2.py, repsim.py, wien.py and lead_mix.py.
// Plain ES module, no DOM: runs in a worker (leads-worker.js) or in Node (web/tools/test_leads.mjs).
//
// The web keeps the split's parts MONO, so every step works on one channel. That is exactly what the desktop does
// with a mono track given as identical left and right: ts_spots' model sees (L + R) / 2, refine and repsim
// (|L| + |R|) / 2, so for a mono part the sums are the same; only a real stereo part's left and right masks differ.
// The stereo position cue (ts_spots PAN, on in the horns recipe) needs two different channels, so it is off here,
// as the desktop finds it off for identical channels.
// Not copied: the 256k MP3 files the desktop writes between steps (and 16-bit WAV for the joined parts); the web
// keeps every step's sound as float. Random starts use numpy's own generator (PCG64, seed 1), drawn in the same
// order, so the learning starts from the desktop's numbers. The big matrix products run in WebAssembly SIMD
// (simd-kernels.js, float32 sums like numpy's); learned values under 1e-19 are set to 0 (see `flush`), and comb
// entries under 1e-12 of their column's peak are skipped. web/tools/test_leads.mjs compares every step.

import { FFT } from "./fft.js";
import { gemmABt, spmm, usingSimd } from "./simd-kernels.js";

export { usingSimd };

export const SAMPLE_RATE = 44100;
export const SPOT_LONGEST = 70.0;
export const SECOND_SPOT = 60.0;
export const PICKUP = 2.0;
export const LOW_KEEP = 250.0;

export const HORNS = {
  "Trumpet": [160, 1200], "Cornet": [160, 1200], "Flugelhorn": [160, 1200],
  "Alto sax": [100, 900], "Tenor sax": [100, 900], "Soprano sax": [100, 900], "Baritone sax": [100, 900],
  "Clarinet": [100, 900], "Trombone": [100, 900],
};

export const BACKING_PARTS = new Set(["lead_rhythm", "lead_piano", "lead_bass", "lead_drums"]);

export class Stopped extends Error {}

// ---------------------------------------------------------------------------------------------------------------
// The player's answers (recipes.parse_sections, show_sections, spots, horn_key, part_label)

export function parseSections(text) {
  const sections = [];
  for (const raw of String(text || "").split(/[,;\n]+/)) {
    const part = raw.trim();
    if (!part) continue;
    const ends = part.split(/\s*(?:-|–|to)\s*/).map((e) => e.trim()).filter(Boolean);
    if (ends.length !== 2) throw new Error(`'${part}' needs a start and an end, like 0:18-1:40`);
    const [a, b] = ends.map(seconds);
    if (b <= a) throw new Error(`'${part}' ends before it starts`);
    sections.push([a, b]);
  }
  return sections.sort((x, y) => x[0] - y[0] || x[1] - y[1]);
}

function seconds(text) {
  const pieces = text.split(":");
  if (pieces.length > 3 || !pieces.every((p) => /^\d+(\.\d+)?$/.test(p))) throw new Error(`'${text}' isn't a time (use 1:40 or 100)`);
  let value = 0;
  for (const p of pieces) value = value * 60 + parseFloat(p);
  return value;
}

export function showSections(sections) {
  return sections.map(([a, b]) => `${clock(a)}-${clock(b)}`).join(", ");
}

function clock(t) {
  const m = Math.floor(t / 60), s = t - 60 * m;
  if (s !== Math.trunc(s)) {
    let text = s.toFixed(1).padStart(4, "0");
    return `${m}:${text}`.replace(".0", "");
  }
  return `${m}:${String(Math.trunc(s)).padStart(2, "0")}`;
}

const round1 = (x) => Number(x.toFixed(1));
const asG = (x) => Number(Number(x).toPrecision(6));   // Python's f"{x:g}" read back

// Learning spots inside the sections: the middle of the longest, up to `longest` seconds (recipes.spots).
export function spots(sections, longest = SPOT_LONGEST, inset = 2.0) {
  const out = [];
  let total = 0;
  const bySize = [...sections].sort((x, y) => (x[0] - x[1]) - (y[0] - y[1]));
  for (const [a, b] of bySize) {
    const room = b - a > 4 * inset ? b - a - 2 * inset : b - a;
    if (room <= 3) continue;
    const take = Math.min(room, longest - total);
    const start = a + (b - a - take) / 2;
    out.push([asG(round1(start)), asG(round1(take))]);
    total += take;
    if (total >= Math.min(longest, 40)) break;
  }
  return out.sort((x, y) => x[0] - y[0] || x[1] - y[1]);
}

export function hornKey(hornList, i) {
  const kind = hornList[i][0];
  const base = "lead_" + kind.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "");
  const same = hornList.slice(0, i + 1).filter(([k]) => k === kind);
  const count = hornList.filter(([k]) => k === kind).length;
  return same.length === 1 && count === 1 ? base : `${base}_${same.length}`;
}

export function partLabel(key) {
  const fixed = { lead_rhythm: "Rhythm guitars", lead_guitar: "Lead guitar", lead_violin: "Violin",
    lead_piano: "Piano (backing)", lead_bass: "Bass", lead_drums: "Drums" };
  if (key in fixed) return fixed[key];
  const words = key.slice("lead_".length).split("_");
  const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1).toLowerCase();
  if (!/^\d+$/.test(words[words.length - 1])) return cap(words.join(" "));
  return cap(words.slice(0, -1).join(" ")) + " " + words[words.length - 1];
}

// ---------------------------------------------------------------------------------------------------------------
// numpy's default_rng(1): PCG64 (XSL-RR 128/64), random() = (next >> 11) * 2^-53

const MULT = [0xf645, 0x9fcc, 0xdf64, 0x4385, 0x5da4, 0x1fc6, 0xed05, 0x2360];   // 16-bit limbs, low first

function limbs(big) {
  const out = new Array(8);
  for (let i = 0; i < 8; i++) { out[i] = Number(big & 0xffffn); big >>= 16n; }
  return out;
}

export class Pcg64 {
  constructor() {   // numpy.random.default_rng(1)
    this.s = limbs(207833532711051698738587646355624148094n);
    this.inc = limbs(194290289479364712180083596243593368443n);
  }

  next53() {
    const s = this.s, m = MULT, inc = this.inc;
    const p = [0, 0, 0, 0, 0, 0, 0, 0];
    for (let i = 0; i < 8; i++) {
      const si = s[i];
      if (!si) continue;
      for (let j = 0; i + j < 8; j++) p[i + j] += si * m[j];
    }
    let carry = 0;
    for (let k = 0; k < 8; k++) {
      const v = p[k] + inc[k] + carry;
      s[k] = v % 65536;
      carry = Math.floor(v / 65536);
    }
    const hiH = ((s[7] << 16) | s[6]) >>> 0, hiL = ((s[5] << 16) | s[4]) >>> 0;
    const loH = ((s[3] << 16) | s[2]) >>> 0, loL = ((s[1] << 16) | s[0]) >>> 0;
    let xh = (hiH ^ loH) >>> 0, xl = (hiL ^ loL) >>> 0;
    let rot = s[7] >>> 10;
    if (rot >= 32) { const t = xh; xh = xl; xl = t; rot -= 32; }
    if (rot) {
      const nh = ((xh >>> rot) | (xl << (32 - rot))) >>> 0;
      const nl = ((xl >>> rot) | (xh << (32 - rot))) >>> 0;
      xh = nh; xl = nl;
    }
    return xh * 2097152 + (xl >>> 11);
  }

  random() { return this.next53() / 9007199254740992; }

  // rng.random(size).astype(np.float32) + 0.1
  starts(size) {
    const out = new Float32Array(size), tenth = Math.fround(0.1);
    for (let i = 0; i < size; i++) out[i] = Math.fround(Math.fround(this.random()) + tenth);
    return out;
  }
}

// ---------------------------------------------------------------------------------------------------------------
// scipy.signal.stft / istft (hann, boundary zeros, padded, scaling "spectrum")

const fr = Math.fround;
// float32, with learned values under 1e-19 set to 0: products of two such numbers fall under the smallest normal
// float32 (1.2e-38), and SIMD sums on those "denormal" numbers run many times slower (nmf_semi divides the fixed
// templates' activations by 3 each round, so they sink there). Next to the model epsilon (1e-10) they are nothing.
const TINY = 1e-19;
const flush = (v) => { const r = fr(v); return r < TINY && r > -TINY ? 0 : r; };
const ffts = new Map();
function fftOf(n) { if (!ffts.has(n)) ffts.set(n, new FFT(n)); return ffts.get(n); }
const windows = new Map();
function hannOf(n) {
  if (!windows.has(n)) {
    const w = new Float64Array(n);
    for (let i = 0; i < n; i++) w[i] = fr(0.5 - 0.5 * Math.cos((2 * Math.PI * i) / n));
    let sum = 0;
    for (let i = 0; i < n; i++) sum += w[i];
    windows.set(n, { w, sum });
  }
  return windows.get(n);
}

// -> { re, im, F, T } with bin f of frame t at [f * T + t] (numpy's layout)
export function stft(x, N = 4096, H = 1024) {
  const n = x.length, half = N / 2, F = half + 1;
  let len = n + N;
  const nadd = (((-(len - N)) % H) + H) % H % N;
  len += nadd;
  const T = (len - N) / H + 1;
  const { w, sum } = hannOf(N);
  const fft = fftOf(N);
  const frame = new Float64Array(N), re = new Float64Array(F), im = new Float64Array(F);
  const outRe = new Float32Array(F * T), outIm = new Float32Array(F * T);
  const scale = 1 / sum;
  for (let t = 0; t < T; t++) {
    const start = t * H - half;
    for (let i = 0; i < N; i++) {
      const j = start + i;
      frame[i] = j >= 0 && j < n ? x[j] * w[i] : 0;
    }
    fft.rfft(frame, re, im);
    for (let f = 0; f < F; f++) { outRe[f * T + t] = re[f] * scale; outIm[f * T + t] = im[f] * scale; }
  }
  return { re: outRe, im: outIm, F, T };
}

// fill(t, re, im): writes frame t's F bins. Returns the first n samples.
export function istft(T, n, fill, N = 4096, H = 1024) {
  const F = N / 2 + 1, half = N / 2;
  const { w, sum } = hannOf(N);
  const fft = fftOf(N);
  const total = N + (T - 1) * H;
  const x = new Float64Array(total), norm = new Float64Array(total);
  const re = new Float64Array(F), im = new Float64Array(F), frame = new Float64Array(N);
  for (let t = 0; t < T; t++) {
    fill(t, re, im);
    fft.irfft(re, im, frame);
    const o = t * H;
    for (let i = 0; i < N; i++) { x[o + i] += frame[i] * sum * w[i]; norm[o + i] += w[i] * w[i]; }
  }
  const out = new Float32Array(n);
  const m = Math.min(n, total - N);
  for (let i = 0; i < m; i++) {
    const v = norm[i + half];
    out[i] = v > 1e-10 ? x[i + half] / v : x[i + half];
  }
  return out;
}

// istft of a stored spectrum times a gain per cell: gain(f, t) or null for none
function istftGain(Z, n, gain) {
  const { re, im, F, T } = Z;
  return istft(T, n, (t, r, i) => {
    for (let f = 0; f < F; f++) {
      const g = gain ? gain(f, t) : 1;
      r[f] = re[f * T + t] * g; i[f] = im[f * T + t] * g;
    }
  });
}

// ---------------------------------------------------------------------------------------------------------------
// Small numpy helpers

// np.percentile (linear), on values already sorted
function lerpAt(sorted, n, q) {
  const pos = (q / 100) * (n - 1);
  const lo = Math.floor(pos), hi = Math.min(n - 1, lo + 1), t = pos - lo;
  const a = sorted[lo], b = sorted[hi], d = b - a;
  return t >= 0.5 ? b - d * (1 - t) : a + d * t;
}

function percentile(values, q) {
  const s = Float64Array.from(values).sort();
  return lerpAt(s, s.length, q);
}

// np.convolve(a, v, mode="same") for len(a) >= len(v)
function convSame(a, v) {
  const N = a.length, L = v.length, off = (L - 1) >> 1;
  const out = new Float64Array(N);
  for (let i = 0; i < N; i++) {
    const j = i + off;
    let s = 0;
    for (let k = 0; k < L; k++) { const q = j - k; if (q >= 0 && q < N) s += a[q] * v[k]; }
    out[i] = s;
  }
  return out;
}

// boxes of ones: counts of `flags` within the window (convolve with ones, then > 0)
function spread(flags, L) {
  const N = flags.length, off = (L - 1) >> 1, out = new Uint8Array(N);
  const c = new Int32Array(N + 1);
  for (let i = 0; i < N; i++) c[i + 1] = c[i] + (flags[i] ? 1 : 0);
  for (let i = 0; i < N; i++) {
    const hi = Math.min(N - 1, i + off), lo = Math.max(0, i + off - L + 1);
    out[i] = c[hi + 1] - c[lo] > 0 ? 1 : 0;
  }
  return out;
}

// Row-major sparse rows of a dense matrix (rows x cols); entries at or under `cut` x their column's largest dropped
// (the overtone combs are Gaussians: almost every entry is ~1e-30 or exactly 0).
const SPARSE_CUT = 1e-12;
function sparseRows(W, rows, cols, transpose = false) {
  const colMax = new Float64Array(cols);
  for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) { const v = Math.abs(W[r * cols + c]); if (v > colMax[c]) colMax[c] = v; }
  const outer = transpose ? cols : rows;
  const ptr = new Int32Array(outer + 1);
  const idx = [], val = [];
  for (let a = 0; a < outer; a++) {
    if (transpose) {
      const lim = colMax[a] * SPARSE_CUT;
      for (let r = 0; r < rows; r++) { const v = W[r * cols + a]; if (v !== 0 && Math.abs(v) > lim) { idx.push(r); val.push(v); } }
    } else {
      for (let c = 0; c < cols; c++) { const v = W[a * cols + c]; if (v !== 0 && Math.abs(v) > colMax[c] * SPARSE_CUT) { idx.push(c); val.push(v); } }
    }
    ptr[a + 1] = idx.length;
  }
  return { ptr, idx: Int32Array.from(idx), val: Float64Array.from(val), rows: outer };
}

function mulBT(A, B, R, K, N, out) { return gemmABt(A, B, R, K, N, out); }

function transpose(A, rows, cols, out) {
  for (let r = 0; r < rows; r++) { const o = r * cols; for (let c = 0; c < cols; c++) out[c * rows + r] = A[o + c]; }
  return out;
}

function colSums(W, rows, cols) {
  const s = new Float64Array(cols);
  for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) s[c] += W[r * cols + c];
  return s;
}

// V[:, frames]
function columns(V, rows, T, frames) {
  const m = frames.length, out = new Float32Array(rows * m);
  for (let r = 0; r < rows; r++) { const o = r * T, p = r * m; for (let j = 0; j < m; j++) out[p + j] = V[o + frames[j]]; }
  return out;
}

// ---------------------------------------------------------------------------------------------------------------
// ts_scratch: overtone combs, bands, note shapes, the learning of one map from its spots

const SR22 = 22050, NFFT22 = 2048, STEPS = 5, NH = 30, NB = 24, KL = 16, FREE = 4;
const EPS = 1e-10;
const NLOW = NFFT22 / 2 + 1;          // 1025 bins the model sees
const FPS = SAMPLE_RATE / 1024;
const freqs22 = Float64Array.from({ length: NLOW }, (_, i) => (i * SR22) / NFFT22);

let combCache = null;
function combs(lo = 40, hi = 96) {
  if (combCache) return combCache;
  const count = Math.ceil((hi + 1e-6 - lo) / (1 / STEPS));
  const C = new Float32Array(NLOW * count);
  const sig = (SR22 / NFFT22) * 0.8;
  for (let j = 0; j < count; j++) {
    const m = lo + j * (1 / STEPS);
    const f0 = 440 * 2 ** ((m - 69) / 12);
    for (let h = 1; h <= NH; h++) {
      if (h * f0 > SR22 / 2 - 200) break;
      const c = h * f0;
      for (let f = 0; f < NLOW; f++) {
        const d = (freqs22[f] - c) / sig;
        C[f * count + j] = fr(C[f * count + j] + Math.exp(-0.5 * d * d));
      }
    }
  }
  const s = colSums(C, NLOW, count);
  for (let f = 0; f < NLOW; f++) for (let j = 0; j < count; j++) C[f * count + j] = fr(C[f * count + j] / fr(s[j] + EPS));
  combCache = { C, K: count, rows: sparseRows(C, NLOW, count), cols: sparseRows(C, NLOW, count, true) };
  return combCache;
}

const BANDS = (() => {
  const B = new Float32Array(NLOW * NB);
  const c0 = Math.log2(50), c1 = Math.log2(SR22 / 2);
  const centres = Array.from({ length: NB }, (_, i) => c0 + ((c1 - c0) * i) / (NB - 1));
  const w = centres[1] - centres[0];
  for (let f = 0; f < NLOW; f++) {
    const lf = Math.log2(Math.max(freqs22[f], 30));
    for (let b = 0; b < NB; b++) B[f * NB + b] = fr(Math.max(0, 1 - Math.abs(lf - centres[b]) / w));
  }
  return B;
})();

function bandShape(a) {   // B @ a
  const out = new Float32Array(NLOW);
  for (let f = 0; f < NLOW; f++) { let s = 0; for (let b = 0; b < NB; b++) s += BANDS[f * NB + b] * a[b]; out[f] = s; }
  return out;
}

// _conv(H, k): note shape over time, per row of H (K x T)
function conv(H, K, T, k, out) {
  if (k.length === 16) return slide(H, K, T, k, out, false);
  for (let r = 0; r < K; r++) {
    const o = r * T;
    for (let t = 0; t < T; t++) out[o + t] = H[o + t] * k[0];
    for (let s = 1; s < k.length; s++) { const ks = k[s]; for (let t = s; t < T; t++) out[o + t] += ks * H[o + t - s]; }
  }
  return out;
}

function corr(X, K, T, k, out) {
  if (k.length === 16) return slide(X, K, T, k, out, true);
  for (let r = 0; r < K; r++) {
    const o = r * T;
    for (let t = 0; t < T; t++) out[o + t] = X[o + t] * k[0];
    for (let s = 1; s < k.length; s++) { const ks = k[s]; for (let t = 0; t < T - s; t++) out[o + t] += ks * X[o + t + s]; }
  }
  return out;
}

// conv / corr with the 16 taps and the last 16 values held in locals (backward: corr, walking from the end)
function slide(X, K, T, k, out, backward) {
  const k0 = k[0], k1 = k[1], k2 = k[2], k3 = k[3], k4 = k[4], k5 = k[5], k6 = k[6], k7 = k[7];
  const k8 = k[8], k9 = k[9], k10 = k[10], k11 = k[11], k12 = k[12], k13 = k[13], k14 = k[14], k15 = k[15];
  for (let r = 0; r < K; r++) {
    const o = r * T;
    let x1 = 0, x2 = 0, x3 = 0, x4 = 0, x5 = 0, x6 = 0, x7 = 0, x8 = 0, x9 = 0, x10 = 0, x11 = 0, x12 = 0, x13 = 0, x14 = 0, x15 = 0;
    for (let q = 0; q < T; q++) {
      const t = backward ? o + T - 1 - q : o + q;
      const x0 = X[t];
      out[t] = k0 * x0 + k1 * x1 + k2 * x2 + k3 * x3 + k4 * x4 + k5 * x5 + k6 * x6 + k7 * x7
        + k8 * x8 + k9 * x9 + k10 * x10 + k11 * x11 + k12 * x12 + k13 * x13 + k14 * x14 + k15 * x15;
      x15 = x14; x14 = x13; x13 = x12; x12 = x11; x11 = x10; x10 = x9; x9 = x8; x8 = x7;
      x7 = x6; x6 = x5; x5 = x4; x4 = x3; x3 = x2; x2 = x1; x1 = x0;
    }
  }
  return out;
}

// seed_env: one map (overtone envelope a + note shape k) learned from its example frames (ts_scratch.fit, 80 rounds)
function seedEnv(Vs, Ts, rng) {
  const { C, K, rows: Crows, cols: Ccols } = combs();
  const F = NLOW;
  const a = new Float32Array(NB).fill(fr(1 / NB));
  const k = new Float32Array(KL).fill(1);
  const H = rng.starts(K * Ts);
  const Wf = rng.starts(F * FREE);
  const Hf = rng.starts(FREE * Ts);
  const G = new Float32Array(K * Ts), CG = new Float32Array(F * Ts), R = new Float32Array(F * Ts);
  const BR = new Float32Array(F * Ts), WR = new Float32Array(K * Ts), CR = new Float32Array(K * Ts);
  const free = new Float64Array(FREE * Ts), WfR = new Float64Array(FREE * Ts), RHf = new Float64Array(F * FREE);
  const wsum = new Float64Array(K);
  const model = () => {
    conv(H, K, Ts, k, G);
    spmm(Crows, G, Ts, CG);
    for (let f = 0; f < F; f++) {
      const b = ba[f], o = f * Ts;
      for (let t = 0; t < Ts; t++) {
        let s = 0;
        for (let q = 0; q < FREE; q++) s += Wf[f * FREE + q] * Hf[q * Ts + t];
        R[o + t] = Vs[o + t] / fr(fr(b * CG[o + t]) + s + EPS);
      }
    }
  };
  let ba = bandShape(a);
  for (let it = 0; it < 80; it++) {
    ba = bandShape(a);
    for (let c = 0; c < K; c++) wsum[c] = 0;
    for (let p = 0; p < Ccols.rows; p++) {
      let s = 0;
      for (let q = Ccols.ptr[p]; q < Ccols.ptr[p + 1]; q++) s += ba[Ccols.idx[q]] * Ccols.val[q];
      wsum[p] = s;
    }
    model();
    for (let f = 0; f < F; f++) { const b = ba[f], o = f * Ts; for (let t = 0; t < Ts; t++) BR[o + t] = b * R[o + t]; }
    spmm(Ccols, BR, Ts, WR);
    const ksum = k.reduce((x, y) => x + y, 0);
    corr(WR, K, Ts, k, CR);
    for (let c = 0; c < K; c++) {
      const d = wsum[c] * ksum + EPS, o = c * Ts;
      for (let t = 0; t < Ts; t++) H[o + t] = flush(H[o + t] * fr(CR[o + t] / d));
    }
    if (it % 2 === 1) {
      for (let s = 0; s < KL; s++) {
        let num = 0, den = 0;
        for (let c = 0; c < K; c++) {
          const o = c * Ts;
          let hs = 0, nn = 0;
          for (let t = 0; t < Ts - s; t++) { nn += WR[o + t + s] * H[o + t]; hs += H[o + t]; }
          num += nn; den += wsum[c] * hs;
        }
        k[s] = fr(k[s] * (num / (den + EPS)));
      }
      let mx = 0;
      for (let s = 0; s < KL; s++) mx = Math.max(mx, k[s]);
      for (let s = 0; s < KL; s++) k[s] = fr(k[s] / fr(mx + EPS));
    }
    // free part
    for (let q = 0; q < FREE; q++) for (let t = 0; t < Ts; t++) WfR[q * Ts + t] = 0;
    const wfs = colSums(Wf, F, FREE);
    for (let f = 0; f < F; f++) {
      const o = f * Ts;
      for (let q = 0; q < FREE; q++) { const w = Wf[f * FREE + q], oq = q * Ts; for (let t = 0; t < Ts; t++) WfR[oq + t] += w * R[o + t]; }
    }
    for (let q = 0; q < FREE; q++) for (let t = 0; t < Ts; t++) Hf[q * Ts + t] = fr(Hf[q * Ts + t] * fr(WfR[q * Ts + t] / (wfs[q] + EPS)));
    model();
    const hfs = new Float64Array(FREE);
    for (let q = 0; q < FREE; q++) { let s = 0; for (let t = 0; t < Ts; t++) s += Hf[q * Ts + t]; hfs[q] = s; }
    mulBT(R, Hf, F, FREE, Ts, RHf);
    for (let f = 0; f < F; f++) for (let q = 0; q < FREE; q++) Wf[f * FREE + q] = fr(Wf[f * FREE + q] * fr(RHf[f * FREE + q] / (hfs[q] + EPS)));
    const wfs2 = colSums(Wf, F, FREE);
    for (let f = 0; f < F; f++) for (let q = 0; q < FREE; q++) Wf[f * FREE + q] = fr(Wf[f * FREE + q] / fr(wfs2[q] + EPS));
    if (it % 2 === 0) {
      const num = new Float64Array(NB), den = new Float64Array(NB);
      for (let f = 0; f < F; f++) {
        const o = f * Ts;
        let rg = 0, g = 0;
        for (let t = 0; t < Ts; t++) { rg += R[o + t] * CG[o + t]; g += CG[o + t]; }
        for (let b = 0; b < NB; b++) { const w = BANDS[f * NB + b]; if (w) { num[b] += w * rg; den[b] += w * g; } }
      }
      let sum = 0;
      for (let b = 0; b < NB; b++) { a[b] = fr(a[b] * fr(num[b] / (den[b] + EPS))); sum += a[b]; }
      for (let b = 0; b < NB; b++) a[b] = fr(a[b] / fr(sum + EPS));
    }
  }
  return { a, k };
}

// ---------------------------------------------------------------------------------------------------------------
// ts_len / ts_spots: plain templates and the fit with every instrument's pieces fixed

// A piece: { W: Float32Array (F x K), K, k: note shape or null }
function sfPiece(map) {
  const { C, K } = combs();
  const ba = bandShape(map.a);
  const W = new Float32Array(NLOW * K);
  for (let f = 0; f < NLOW; f++) { const b = ba[f]; for (let c = 0; c < K; c++) W[f * K + c] = fr(b * C[f * K + c]); }
  return { W, K, k: map.k };
}

function nmfTemplates(V, F, T, k, rng, iters = 100) {
  const W = rng.starts(F * k), H = rng.starts(k * T);
  learnTemplates(V, F, T, null, 0, W, k, H, 0, iters);
  return { W, K: k, k: null };
}

// nmf_semi: k new templates for V while fixed ones (Wf, kf columns) explain what they can (H[:kf] /= 1 + lam)
function nmfSemi(V, F, T, fixed, kf, k, rng, lam, iters = 100) {
  const W = rng.starts(F * k), H = rng.starts((kf + k) * T);
  learnTemplates(V, F, T, fixed, kf, W, k, H, lam, iters);
  return { W, K: k, k: null };
}

function learnTemplates(V, F, T, fixed, kf, W, k, H, lam, iters) {
  const KA = kf + k;
  const Wa = new Float32Array(F * KA), WaT = new Float32Array(KA * F);
  const R = new Float32Array(F * T), RT = new Float32Array(T * F), HT = new Float32Array(T * KA);
  const WR = new Float32Array(KA * T), RH = new Float64Array(F * k);
  const ratio = () => {
    transpose(H, KA, T, HT);
    gemmABt(Wa, HT, F, T, KA, R);
    for (let i = 0; i < F * T; i++) R[i] = V[i] / fr(R[i] + EPS);
  };
  for (let it = 0; it < iters; it++) {
    for (let f = 0; f < F; f++) {
      for (let c = 0; c < kf; c++) Wa[f * KA + c] = fixed[f * kf + c];
      for (let c = 0; c < k; c++) Wa[f * KA + kf + c] = W[f * k + c];
    }
    transpose(Wa, F, KA, WaT);
    const ws = colSums(Wa, F, KA);
    ratio();
    transpose(R, F, T, RT);
    gemmABt(WaT, RT, KA, T, F, WR);
    for (let c = 0; c < KA; c++) {
      const d = ws[c] + EPS, o = c * T;
      for (let t = 0; t < T; t++) H[o + t] = flush(H[o + t] * fr(WR[o + t] / d));
      if (c < kf && lam) for (let t = 0; t < T; t++) H[o + t] = flush(H[o + t] / (1 + lam));
    }
    ratio();
    const hs = new Float64Array(k);
    for (let c = 0; c < k; c++) { let s = 0; const o = (kf + c) * T; for (let t = 0; t < T; t++) s += H[o + t]; hs[c] = s; }
    mulBT(R, H.subarray(kf * T), F, k, T, RH);
    for (let f = 0; f < F; f++) for (let c = 0; c < k; c++) W[f * k + c] = flush(W[f * k + c] * fr(RH[f * k + c] / (hs[c] + EPS)));
    const s2 = colSums(W, F, k);
    for (let f = 0; f < F; f++) for (let c = 0; c < k; c++) W[f * k + c] = fr(W[f * k + c] / fr(s2[c] + EPS));
  }
}

function hstack(pieces, F) {
  const K = pieces.reduce((s, p) => s + p.K, 0);
  const W = new Float32Array(F * K);
  let o = 0;
  for (const p of pieces) {
    for (let f = 0; f < F; f++) for (let c = 0; c < p.K; c++) W[f * K + o + c] = p.W[f * p.K + c];
    o += p.K;
  }
  return { W, K };
}

// ts_len.fit_fixed: per group (instrument) a list of pieces; returns each group's model (F x T)
// The pieces' columns as one matrix (global column = piece.off + c): the overtone-comb pieces as sparse rows and
// columns, the plain templates dense (Wd: F x Kd, WdT: Kd x F, `dense` their global columns).
function pieceSet(pieces, F, KT) {
  const sp = pieces.filter((p) => p.k), dn = pieces.filter((p) => !p.k);
  const rowLists = Array.from({ length: F }, () => []);
  const colPtr = new Int32Array(KT + 1), colIdx = [], colVal = [];
  const lists = new Map();
  for (const p of sp) {
    const colMax = new Float64Array(p.K);
    for (let f = 0; f < F; f++) for (let c = 0; c < p.K; c++) colMax[c] = Math.max(colMax[c], Math.abs(p.W[f * p.K + c]));
    for (let c = 0; c < p.K; c++) {
      const list = [];
      for (let f = 0; f < F; f++) {
        const v = p.W[f * p.K + c];
        if (v !== 0 && Math.abs(v) > colMax[c] * SPARSE_CUT) { list.push(f, v); rowLists[f].push(p.off + c, v); }
      }
      lists.set(p.off + c, list);
    }
  }
  for (let g = 0; g < KT; g++) {
    const list = lists.get(g) || [];
    for (let q = 0; q < list.length; q += 2) { colIdx.push(list[q]); colVal.push(list[q + 1]); }
    colPtr[g + 1] = colIdx.length;
  }
  const rowPtr = new Int32Array(F + 1), rowIdx = [], rowVal = [];
  for (let f = 0; f < F; f++) {
    const l = rowLists[f];
    for (let q = 0; q < l.length; q += 2) { rowIdx.push(l[q]); rowVal.push(l[q + 1]); }
    rowPtr[f + 1] = rowIdx.length;
  }
  const Kd = dn.reduce((s, p) => s + p.K, 0);
  const dense = new Int32Array(Kd), Wd = new Float32Array(F * Kd);
  let o = 0;
  for (const p of dn) {
    for (let c = 0; c < p.K; c++) dense[o + c] = p.off + c;
    for (let f = 0; f < F; f++) for (let c = 0; c < p.K; c++) Wd[f * Kd + o + c] = p.W[f * p.K + c];
    o += p.K;
  }
  return {
    rows: { ptr: rowPtr, idx: Int32Array.from(rowIdx), val: Float64Array.from(rowVal), rows: F },
    cols: { ptr: colPtr, idx: Int32Array.from(colIdx), val: Float64Array.from(colVal), rows: KT },
    dense, Kd, Wd, WdT: transpose(Wd, F, Kd, new Float32Array(Kd * F)),
  };
}

// out (F x T) = W @ G for the set (G: global K x T)
function setModel(set, G, F, T, out) {
  spmm(set.rows, G, T, out);
  if (set.Kd) {
    const GdT = new Float32Array(T * set.Kd);
    set.dense.forEach((g, d) => { const o = g * T; for (let t = 0; t < T; t++) GdT[t * set.Kd + d] = G[o + t]; });
    gemmABt(set.Wd, GdT, F, T, set.Kd, out, true);
  }
  return out;
}

function fitFixed(V, F, T, groups, rng, iters = 120) {
  const pieces = [];
  groups.forEach((g, gi) => g.forEach((p) => pieces.push({ ...p, gi })));
  let off = 0;
  for (const p of pieces) { p.off = off; off += p.K; }
  const KT = off;
  const set = pieceSet(pieces, F, KT);
  const ws = new Float64Array(KT);
  for (const p of pieces) { const s = colSums(p.W, F, p.K); for (let c = 0; c < p.K; c++) ws[p.off + c] = s[c]; }
  const H = new Float32Array(KT * T);
  for (const p of pieces) H.set(rng.starts(p.K * T), p.off * T);
  const G = new Float32Array(KT * T), R = new Float32Array(F * T), RT = new Float32Array(T * F);
  const WR = new Float32Array(KT * T), CR = new Float32Array(KT * T), WRd = new Float32Array(set.Kd * T);
  const makeG = () => {
    for (const p of pieces) {
      const a = p.off * T, b = (p.off + p.K) * T;
      if (p.k) conv(H.subarray(a, b), p.K, T, p.k, G.subarray(a, b)); else G.set(H.subarray(a, b), a);
    }
  };
  for (let it = 0; it < iters; it++) {
    makeG();
    setModel(set, G, F, T, R);
    for (let i = 0; i < F * T; i++) R[i] = V[i] / fr(R[i] + EPS);
    spmm(set.cols, R, T, WR);
    if (set.Kd) {
      transpose(R, F, T, RT);
      gemmABt(set.WdT, RT, set.Kd, T, F, WRd);
      set.dense.forEach((g, d) => WR.set(WRd.subarray(d * T, (d + 1) * T), g * T));
    }
    for (const p of pieces) {
      const a = p.off * T, b = (p.off + p.K) * T;
      let src = WR, ksum = 1;
      if (p.k) { corr(WR.subarray(a, b), p.K, T, p.k, CR.subarray(a, b)); src = CR; ksum = p.k.reduce((x, y) => x + y, 0); }
      for (let c = 0; c < p.K; c++) {
        const d = ws[p.off + c] * ksum + EPS, o = (p.off + c) * T;
        for (let t = 0; t < T; t++) H[o + t] = flush(H[o + t] * fr(src[o + t] / d));
      }
    }
  }
  makeG();
  return groups.map((_g, gi) => setModel(pieceSet(pieces.filter((p) => p.gi === gi), F, KT), G, F, T, new Float32Array(F * T)));
}

function framesOf(spotList, T) {
  const out = [];
  for (const [t, ln] of spotList) {
    const a = Math.floor(t * FPS), b = Math.min(T, Math.floor((t + ln) * FPS));
    for (let i = a; i < b; i++) out.push(i);
  }
  return out;
}

// ts_spots.main: inst = [[name, spots]] -> { name: Float32Array } (+ extras), the outputs adding up to the part
export function tsSpots(x, inst, opt = {}, ctx = {}) {
  const o = { TEMPL: 0, COMMON: "", UNDER: "", BOOST: 0, ROUNDS: 2, FLOOR: 15, POW: 1, CTHR: 0.35, SEMILAM: 0, LEAN: {}, ...opt };
  const began = performance.now();
  const log = ctx.log ? (text) => ctx.log(`${text}, ${((performance.now() - began) / 1000).toFixed(1)} s`) : () => {};
  const progress = (f) => { (ctx.progress || (() => {}))(f); };
  const check = ctx.check || (() => {});
  if (!o.TEMPL) throw new Error("tsSpots: only the TEMPL recipes are ported");
  const rng = new Pcg64();
  const n = x.length;
  const Z = stft(x);
  const T = Z.T, F = NLOW;
  const V = new Float32Array(F * T);
  for (let i = 0; i < F * T; i++) V[i] = fr(Math.hypot(Z.re[i], Z.im[i]));
  let names = inst.map((p) => p[0]);
  const train = Object.fromEntries(inst);
  const maps = names.map((c) => {
    check();
    const f = framesOf(train[c], T).sort((p, q) => p - q);
    return seedEnv(columns(V, F, T, f), f.length, rng);
  });
  progress(0.1);
  log("maps learned");
  const groups = maps.map((m) => [sfPiece(m)]);
  const extras = [];
  let csi = null;
  if (o.COMMON) {
    const fs = names.map((c) => framesOf(train[c], T));
    const ks = fs.map((f) => Math.min(o.TEMPL, Math.max(4, Math.floor(f.length / 3))));
    const W0 = fs.map((f, i) => { check(); return nmfTemplates(columns(V, F, T, f), F, f.length, ks[i], rng); });
    const Wa = hstack(W0, F);
    const waSum = colSums(Wa.W, F, Wa.K);
    const WaT = transpose(Wa.W, F, Wa.K, new Float32Array(Wa.K * F));
    const use = (Vx, Tx) => {
      const H = rng.starts(Wa.K * Tx), R = new Float32Array(F * Tx), WR = new Float32Array(Wa.K * Tx);
      const HT = new Float32Array(Tx * Wa.K), RT = new Float32Array(Tx * F);
      for (let it = 0; it < 80; it++) {
        gemmABt(Wa.W, transpose(H, Wa.K, Tx, HT), F, Tx, Wa.K, R);
        for (let i = 0; i < F * Tx; i++) R[i] = Vx[i] / fr(R[i] + EPS);
        gemmABt(WaT, transpose(R, F, Tx, RT), Wa.K, Tx, F, WR);
        for (let c = 0; c < Wa.K; c++) { const d = waSum[c] + EPS; for (let t = 0; t < Tx; t++) H[c * Tx + t] = fr(H[c * Tx + t] * fr(WR[c * Tx + t] / d)); }
      }
      const mean = new Float64Array(Wa.K);
      for (let c = 0; c < Wa.K; c++) { let s = 0; for (let t = 0; t < Tx; t++) s += H[c * Tx + t]; mean[c] = s / Tx; }
      return mean;
    };
    const U = fs.map((f) => { check(); const g = f.slice(0, 2600); return use(columns(V, F, T, g), g.length); });
    const ratios = [];
    let r0 = 0;
    ks.forEach((k, i) => {
      const r = new Float64Array(k);
      for (let c = 0; c < k; c++) {
        let away = -Infinity;
        for (let j = 0; j < names.length; j++) if (j !== i) away = Math.max(away, U[j][r0 + c]);
        r[c] = away / (U[i][r0 + c] + 1e-9);
      }
      ratios.push(r);
      r0 += k;
    });
    const medians = ratios.map((r) => percentile(r, 50));
    let si = 0;
    for (let i = 1; i < medians.length; i++) if (medians[i] < medians[si]) si = i;
    const keep = [];
    for (let c = 0; c < ks[si]; c++) if (ratios[si][c] > o.CTHR) keep.push(c);
    const Wc = new Float32Array(F * keep.length);
    for (let f = 0; f < F; f++) keep.forEach((c, j) => { Wc[f * keep.length + j] = W0[si].W[f * ks[si] + c]; });
    csi = si;
    groups.forEach((g, i) => { check(); g.push(nmfSemi(columns(V, F, T, fs[i]), F, fs[i].length, Wc, keep.length, ks[i], rng, o.SEMILAM)); });
    groups.push([{ W: Wc, K: keep.length, k: null }]);
    extras.push(o.COMMON);
  } else {
    let Wbase = null;
    const order = names.map((c, i) => i).sort((p, q) => (names[p] !== o.UNDER) - (names[q] !== o.UNDER));
    for (const i of order) {
      check();
      const c = names[i];
      const f = framesOf(train[c], T);
      const k = Math.min(o.TEMPL, Math.max(4, Math.floor(f.length / 3)));
      const fixed = o.UNDER && c !== o.UNDER && Wbase ? [Wbase] : [];
      if (fixed.length) {
        const st = hstack(fixed, F);
        groups[i].push(nmfSemi(columns(V, F, T, f), F, f.length, st.W, st.K, k, rng, o.SEMILAM));
      } else {
        const piece = nmfTemplates(columns(V, F, T, f), F, f.length, k, rng);
        groups[i].push(piece);
        if (c === o.UNDER) Wbase = piece;
      }
    }
  }
  progress(0.3);
  log("templates learned");
  if (o.BOOST) {
    for (let round = 0; round < o.ROUNDS; round++) {
      names.forEach((c, i) => {
        const f = framesOf(train[c], T).slice(0, 2600);
        const L = f.length;
        const stolen = new Float32Array(F * L);
        const excl = new Set([i]);
        for (let j = names.length; j < groups.length; j++) excl.add(j);
        if (o.UNDER && c !== o.UNDER) excl.add(names.indexOf(o.UNDER));
        for (let t0 = 0; t0 < L; t0 += 430) {
          check();
          const g = f.slice(t0, t0 + 430), Tc = g.length;
          const Vc = columns(V, F, T, g);
          const parts = fitFixed(Vc, F, Tc, groups, rng);
          for (let ff = 0; ff < F; ff++) for (let t = 0; t < Tc; t++) {
            const q = ff * Tc + t;
            let all = 0, thieves = 0;
            parts.forEach((p, j) => { all += p[q]; if (!excl.has(j)) thieves += p[q]; });
            stolen[ff * L + t0 + t] = fr(Vc[q] * fr(thieves / fr(all + 1e-12)));
          }
        }
        let num = 0, den = 0;
        const Vf = columns(V, F, T, f);
        for (let q = 0; q < F * L; q++) { num += stolen[q] * stolen[q]; den += Vf[q] * Vf[q]; }
        const frac = num / (den + 1e-12);
        if (frac > 1e-4) {
          check();
          (i === csi ? groups[groups.length - 1] : groups[i]).push(nmfTemplates(stolen, F, L, Math.min(o.BOOST, Math.max(4, Math.floor(L / 3))), rng));
        }
      });
      progress(0.3 + (0.3 * (round + 1)) / o.ROUNDS);
      log(`boost round ${round + 1}`);
    }
  }
  names = names.concat(extras);
  const lean = names.map((c) => (c in o.LEAN ? fr(10 ** (o.LEAN[c] / 10)) : 1));
  const P = names.length;
  const masks = names.map(() => new Float32Array(F * T));
  const step = Math.floor(10 * FPS);
  for (let t0 = 0; t0 < T; t0 += step) {
    check();
    const g = [];
    for (let t = t0; t < Math.min(T, t0 + step); t++) g.push(t);
    const Tc = g.length;
    const parts = fitFixed(columns(V, F, T, g), F, Tc, groups, rng);
    const pw = new Float64Array(P);
    for (let ff = 0; ff < F; ff++) for (let t = 0; t < Tc; t++) {
      const q = ff * Tc + t;
      let sum = 0;
      for (let j = 0; j < P; j++) {
        let v = parts[j][q];
        v = o.POW === 2 ? fr(v * v) : fr(v ** o.POW);
        if (lean[j] !== 1) v = fr(v * lean[j]);
        pw[j] = v; sum += v;
      }
      const d = fr(fr(sum) + 1e-12);
      for (let j = 0; j < P; j++) masks[j][ff * T + t0 + t] = fr(pw[j] / d);
    }
    progress(0.6 + (0.35 * Math.min(T, t0 + step)) / T);
    log(`chunk ${Math.round(t0 / FPS)} s`);
  }
  if (o.FLOOR > 0) {
    const fl = Math.min(10 ** (-o.FLOOR / 20), 1 / P);
    for (const m of masks) for (let i = 0; i < m.length; i++) m[i] = fr(fl + (1 - P * fl) * m[i]);
  }
  const outs = {};
  for (let j = 0; j < P; j++) {
    const m = masks[j];
    const top = new Float32Array(T);
    for (let t = 0; t < T; t++) { let s = 0; for (let ff = F - 120; ff < F; ff++) s += m[ff * T + t]; top[t] = s / 120; }
    outs[names[j]] = istftGain(Z, n, (ff, t) => (ff < F ? m[ff * T + t] : top[t]));
  }
  let peak = 1e-9;
  for (let i = 0; i < n; i++) { let s = 0; for (const c of names) s += outs[c][i]; peak = Math.max(peak, Math.abs(s)); }
  const gain = Math.min(1, 0.98 / peak);
  if (gain < 1) for (const c of names) { const y = outs[c]; for (let i = 0; i < n; i++) y[i] = fr(y[i] * gain); }
  return outs;
}

// ---------------------------------------------------------------------------------------------------------------
// refine.py / refine2.py: follow each lead's single line; TAKE pulls what sits on its harmonics out of the donor,
// KEEP pushes what sits between them back out to the donor. REP / ONSB (refine2): at note starts take only what the
// donor's similar moments don't have.

const NF = 4096, BIN = SAMPLE_RATE / NF, FPSR = SAMPLE_RATE / 1024;
const LOWB = Math.floor(5000 / BIN);

function magnitude(Z) {
  const m = new Float32Array(Z.re.length);
  for (let i = 0; i < m.length; i++) m[i] = fr(Math.hypot(Z.re[i], Z.im[i]));
  return m;
}

function track(mag, F, T, fmin, fmax, vgate) {
  const G = Math.floor(60 * Math.log2(fmax / fmin)) + 1;
  const grid = Float64Array.from({ length: G }, (_, i) => fmin * 2 ** (i / 60));
  const K = new Float32Array(LOWB * G);
  for (let h = 1; h <= 10; h++) {
    const amp = h ** -0.5;
    for (let g = 0; g < G; g++) {
      const c = h * grid[g], sig = 8 + 0.004 * c, ok = c < 4900 ? 1 : 0;
      const c2 = (h - 0.5) * grid[g];
      for (let f = 0; f < LOWB; f++) {
        const fl = f * BIN;
        const d = (fl - c) / sig;
        K[f * G + g] = fr(K[f * G + g] + ok * amp * Math.exp(-0.5 * d * d));
      }
      for (let f = 0; f < LOWB; f++) {
        const fl = f * BIN;
        const d2 = (fl - c2) / sig;
        K[f * G + g] = fr(K[f * G + g] - ok * 0.5 * amp * Math.exp(-0.5 * d2 * d2));
      }
    }
  }
  const sq = new Float32Array(LOWB * T);
  for (let i = 0; i < LOWB * T; i++) sq[i] = fr(Math.sqrt(mag[i]));
  const KT = sparseRows(K, LOWB, G, true);
  const sal = spmm(KT, sq, T, new Float32Array(G * T));
  const raw = Float32Array.from(sal);
  for (let t = 0; t < T; t++) {
    let mx = 0;
    for (let g = 0; g < G; g++) mx = Math.max(mx, Math.abs(sal[g * T + t]));
    const d = fr(mx + 1e-9);
    for (let g = 0; g < G; g++) sal[g * T + t] = fr(sal[g * T + t] / d);
  }
  const pen = new Float32Array(G * G);
  for (let i = 0; i < G; i++) for (let j = 0; j < G; j++) pen[i * G + j] = fr(Math.min(0.015 * Math.abs(i - j), 0.4));
  let score = new Float32Array(G);
  for (let g = 0; g < G; g++) score[g] = sal[g * T];
  const back = new Int16Array(G * T);
  let next = new Float32Array(G);
  for (let t = 1; t < T; t++) {
    for (let i = 0; i < G; i++) {
      let best = -Infinity, arg = 0;
      const pi = i * G;
      for (let j = 0; j < G; j++) { const v = fr(score[j] - pen[pi + j]); if (v > best) { best = v; arg = j; } }
      back[i * T + t] = arg;
      next[i] = fr(best + sal[i * T + t]);
    }
    const tmp = score; score = next; next = tmp;
  }
  const path = new Int32Array(T);
  let arg = 0;
  for (let g = 1; g < G; g++) if (score[g] > score[arg]) arg = g;
  path[T - 1] = arg;
  for (let t = T - 1; t > 0; t--) path[t - 1] = back[path[t] * T + t];
  const e = new Float64Array(T), rawAt = new Float64Array(T);
  for (let f = 0; f < F; f++) for (let t = 0; t < T; t++) { const v = mag[f * T + t]; e[t] += fr(v * v); }
  for (let t = 0; t < T; t++) rawAt[t] = raw[path[t] * T + t];
  const e90 = percentile(e, 90), r90 = percentile(rawAt, 90);
  const v0 = new Uint8Array(T);
  for (let t = 0; t < T; t++) v0[t] = e[t] > vgate * e90 && rawAt[t] > 0.25 * r90 ? 1 : 0;
  const voiced = spread(v0, 5);
  const f0 = new Float64Array(T);
  for (let t = 0; t < T; t++) f0[t] = grid[path[t]];
  return { f0, voiced, path };
}

function combMask(f0, voiced, F, T, sigScale) {
  const M = new Float32Array(F * T);
  const hiFrom = Math.floor(9000 / BIN) + 1;
  const col = new Float64Array(F);
  for (let t = 0; t < T; t++) {
    if (!voiced[t]) continue;
    col.fill(0);
    for (let h = 1; ; h++) {
      const c = h * f0[t];
      if (c >= 9000) break;
      const sig = sigScale * (10 + 0.006 * c);
      const lo = Math.max(0, Math.floor((c - 12 * sig) / BIN)), hi = Math.min(F - 1, Math.ceil((c + 12 * sig) / BIN));
      for (let f = lo; f <= hi; f++) { const d = (f * BIN - c) / sig; const v = Math.exp(-0.5 * d * d); if (v > col[f]) col[f] = v; }
    }
    for (let f = hiFrom; f < F; f++) col[f] = 0.5;
    for (let f = 0; f < F; f++) M[f * T + t] = col[f];
  }
  return M;
}

// For every frame, the K most similar frames elsewhere (similarity on a track's band levels with ctx frames of
// context; never within `gap` frames): repsim's and refine2's neighbours.
function similarFrames(mag, F, T, ctx, gap, K) {
  const edges = Array.from({ length: 21 }, (_, i) => 60 * 2 ** (i / 3));
  const NBD = 20;
  const B = new Float64Array(NBD * T);
  for (let b = 0; b < NBD; b++) {
    for (let f = 0; f < F; f++) {
      const hz = f * BIN;
      if (hz >= edges[b] && hz < edges[b + 1]) for (let t = 0; t < T; t++) B[b * T + t] += mag[f * T + t];
    }
  }
  let mx = 0;
  for (const v of B) mx = Math.max(mx, v);
  for (let i = 0; i < B.length; i++) B[i] = Math.log1p((30 * B[i]) / (mx + 1e-9));
  const D = NBD * (2 * ctx + 1);
  const feat = new Float32Array(T * D);    // frame-major (float32, as numpy's)
  for (let t = 0; t < T; t++) {
    let r = 0;
    for (let s = -ctx; s <= ctx; s++) {
      const src = (((t - s) % T) + T) % T;   // np.roll(B, s, axis=1)
      for (let b = 0; b < NBD; b++) feat[t * D + r++] = B[b * T + src];
    }
    let mean = 0;
    for (let d = 0; d < D; d++) mean += feat[t * D + d];
    mean /= D;
    let nn = 0;
    for (let d = 0; d < D; d++) { feat[t * D + d] -= mean; nn += feat[t * D + d] ** 2; }
    const norm = Math.sqrt(nn) + 1e-9;
    for (let d = 0; d < D; d++) feat[t * D + d] /= norm;
  }
  const idx = new Int32Array(T * K);
  const heapV = new Float64Array(K), heapI = new Int32Array(K);
  const CH = 256;
  const block = new Float32Array(CH * T);
  for (let t = 0; t < T; t++) {
    if (t % CH === 0) {
      const rows = Math.min(CH, T - t);
      gemmABt(feat.subarray(t * D, (t + rows) * D), feat, rows, T, D, block);
    }
    const sim = block.subarray((t % CH) * T, (t % CH + 1) * T);
    for (let u = Math.max(0, t - gap); u <= Math.min(T - 1, t + gap); u++) sim[u] = -2;
    // the K largest (min-heap)
    let size = 0;
    for (let u = 0; u < T; u++) {
      const v = sim[u];
      if (size < K) {
        let i = size++;
        while (i > 0) { const p = (i - 1) >> 1; if (heapV[p] <= v) break; heapV[i] = heapV[p]; heapI[i] = heapI[p]; i = p; }
        heapV[i] = v; heapI[i] = u;
      } else if (v > heapV[0]) {
        let i = 0;
        for (;;) {
          const l = 2 * i + 1, r = l + 1;
          let m = i, mv = v;
          if (l < K && heapV[l] < mv) { m = l; mv = heapV[l]; }
          if (r < K && heapV[r] < mv) { m = r; mv = heapV[r]; }
          if (m === i) break;
          heapV[i] = heapV[m]; heapI[i] = heapI[m]; i = m;
        }
        heapV[i] = v; heapI[i] = u;
      }
    }
    for (let k = 0; k < K; k++) idx[t * K + k] = heapI[k];
  }
  return idx;
}

// percentiles of mag over each frame's neighbours, per bin: returns one Float32Array per q
function neighbourPercentiles(mag, F, T, idx, K, qs) {
  const outs = qs.map(() => new Float32Array(F * T));
  const buf = new Float64Array(K);
  for (let f = 0; f < F; f++) {
    const o = f * T;
    for (let t = 0; t < T; t++) {
      for (let k = 0; k < K; k++) buf[k] = mag[o + idx[t * K + k]];
      for (let i = 1; i < K; i++) { const v = buf[i]; let j = i - 1; while (j >= 0 && buf[j] > v) { buf[j + 1] = buf[j]; j--; } buf[j + 1] = v; }
      qs.forEach((q, i) => { outs[i][o + t] = lerpAt(buf, K, q); });
    }
  }
  return outs;
}

// parts: { name: Float32Array }; leads: [[name, fmin, fmax]] -> new parts for the donor and each lead
export function refine(parts, donor, leads, opt = {}, ctx = {}) {
  const o = { ONS: 2, CHLOUD: 0.5, CHEXP: 0.5, SIG: 1, TAKE: 0.8, KEEP: 0.8, OFL: 0.6, VGATE: 0.1,
    REP: 0, REPCOMB: 1, ONSB: 0, RCTX: 8, ...opt };
  const check = ctx.check || (() => {});
  const names = [donor, ...leads.map((l) => l[0])];
  const n = Math.min(...names.map((c) => parts[c].length));
  const cut = (c) => parts[c].subarray(0, n);
  const D = stft(cut(donor));
  const { F, T } = D;
  const dm = magnitude(D);
  const masks = {}, softs = {}, frees = {};
  const onsb = new Uint8Array(T);
  for (const [c, fmin, fmax] of leads) {
    check();
    const mag = magnitude(stft(cut(c)));
    const { f0, voiced, path } = track(mag, F, T, fmin, fmax, o.VGATE);
    const M = combMask(f0, voiced, F, T, o.SIG);
    masks[c] = M;
    const chg = new Uint8Array(T);
    for (let t = 1; t < T; t++) chg[t] = Math.abs(path[t] - path[t - 1]) >= 3 || (voiced[t] && !voiced[t - 1]) ? 1 : 0;
    softs[c] = o.ONS ? spread(chg, 2 * o.ONS + 1) : new Uint8Array(T);
    if (o.ONSB) { const s = spread(chg, 2 * o.ONSB + 1); for (let t = 0; t < T; t++) onsb[t] |= s[t]; }
    const free = new Uint8Array(T);
    if (o.CHLOUD > 0) {
      const eAll = new Float64Array(T), eOn = new Float64Array(T);
      for (let f = 0; f < LOWB; f++) for (let t = 0; t < T; t++) {
        const v = mag[f * T + t], p = fr(v * v);
        eAll[t] += p;
        if (M[f * T + t] > 0.5) eOn[t] += p;
      }
      const w = new Float64Array(13).fill(1 / 13);
      const el = convSame(eAll, w), ef0 = convSame(eOn, w);
      const el90 = percentile(el, 90);
      const ch = new Uint8Array(T);
      for (let t = 0; t < T; t++) ch[t] = el[t] > o.CHLOUD * el90 && ef0[t] / (el[t] + 1e-12) < o.CHEXP ? 1 : 0;
      const wide = spread(ch, 13);
      for (let t = 0; t < T; t++) free[t] |= wide[t];
    }
    frees[c] = free;
  }
  let exc = null;
  if (o.REP) {
    check();
    const idx = similarFrames(dm, F, T, o.RCTX, Math.floor(2 * FPSR), 30);
    const [rp] = neighbourPercentiles(dm, F, T, idx, 30, [o.REP]);
    exc = new Float32Array(F * T);
    for (let i = 0; i < F * T; i++) {
      const d = dm[i], r = rp[i];
      const l2 = Math.max(d - r, 0) ** 2, m = Math.min(r, d);
      exc[i] = fr(l2 / (l2 + m * m + 1e-12));
    }
  }
  const tot = new Float32Array(F * T), give = new Float32Array(F * T);
  for (let i = 0; i < F * T; i++) {
    let s = 0;
    for (const [c] of leads) s = fr(s + masks[c][i]);
    tot[i] = Math.max(s, 1e-6);
    let g = Math.min(tot[i], 1);
    if (exc && o.REPCOMB) g = fr(g * exc[i]);
    give[i] = g;
  }
  if (exc && o.ONSB) for (let f = 0; f < F; f++) for (let t = 0; t < T; t++) if (onsb[t]) { const i = f * T + t; give[i] = Math.max(give[i], exc[i]); }
  for (let i = 0; i < F * T; i++) give[i] = fr(o.TAKE * give[i]);
  const dnRe = new Float32Array(F * T), dnIm = new Float32Array(F * T);
  for (let i = 0; i < F * T; i++) { dnRe[i] = D.re[i] * (1 - give[i]); dnIm[i] = D.im[i] * (1 - give[i]); }
  const out = {};
  for (const [c] of leads) {
    check();
    const L = stft(cut(c));
    const M = masks[c], soft = softs[c], free = frees[c];
    const keep = new Float32Array(F * T);
    for (let f = 0; f < F; f++) for (let t = 0; t < T; t++) {
      const i = f * T + t;
      let k = fr(1 - o.KEEP + fr(o.KEEP * M[i]));
      if (soft[t]) k = Math.max(k, o.OFL);
      if (free[t]) k = 1;
      keep[i] = k;
      dnRe[i] += L.re[i] * (1 - k); dnIm[i] += L.im[i] * (1 - k);
    }
    out[c] = istft(T, n, (t, re, im) => {
      for (let f = 0; f < F; f++) {
        const i = f * T + t, s = (give[i] * M[i]) / tot[i];
        re[f] = L.re[i] * keep[i] + D.re[i] * s;
        im[f] = L.im[i] * keep[i] + D.im[i] * s;
      }
    });
  }
  out[donor] = istftGain({ re: dnRe, im: dnIm, F, T }, n, null);
  return out;
}

// ---------------------------------------------------------------------------------------------------------------
// repsim.py: "what repeats is backing"

export function repsim(parts, donor, leads, opt = {}, ctx = {}) {
  const o = { K: 30, STR: 1, GAP: 2, WIEN: 0, PCT: 50, BACK: 0, BACKHI: 0, BXF: 1200, BWIEN: 2, BSTR: 1, BGATE: 0, ...opt };
  const check = ctx.check || (() => {});
  const names = [donor, ...leads];
  const n = Math.min(...names.map((c) => parts[c].length));
  const S = {}, mag = {};
  for (const c of names) { S[c] = stft(parts[c].subarray(0, n)); mag[c] = magnitude(S[c]); }
  const { F, T } = S[donor];
  check();
  const idx = similarFrames(mag[donor], F, T, 4, Math.floor(o.GAP * FPS), o.K);
  const addRe = new Float32Array(F * T), addIm = new Float32Array(F * T);
  const y = {};
  for (const c of leads) {
    check();
    const m = mag[c];
    const [rep0] = neighbourPercentiles(m, F, T, idx, o.K, [o.PCT]);
    const g = new Float32Array(F * T);
    for (let i = 0; i < F * T; i++) {
      const rep = Math.min(rep0[i], m[i]);
      if (o.WIEN) {
        const r2 = rep ** o.WIEN, l2 = Math.max(m[i] - rep, 0) ** o.WIEN;
        g[i] = fr((o.STR * r2) / (r2 + l2 + 1e-12));
      } else g[i] = fr((o.STR * rep) / (m[i] + 1e-9));
      addRe[i] += S[c].re[i] * g[i]; addIm[i] += S[c].im[i] * g[i];
    }
    y[c] = istftGain(S[c], n, (f, t) => 1 - g[f * T + t]);
  }
  let give = null;
  if (o.BACK) {
    check();
    const m = mag[donor];
    const qs = o.BACKHI ? [o.BACK, o.BACKHI] : [o.BACK];
    const [rep, rh] = neighbourPercentiles(m, F, T, idx, o.K, qs);
    give = new Float32Array(F * T);
    for (let f = 0; f < F; f++) {
      const wf = o.BACKHI ? Math.min(1, Math.max(0, Math.log2((f * BIN + 1e-9) / (o.BXF / 1.5)) / Math.log2(2.25))) : 0;
      for (let t = 0; t < T; t++) {
        const i = f * T + t;
        const r = o.BACKHI ? rep[i] * (1 - wf) + rh[i] * wf : rep[i];
        const l2 = Math.max(m[i] - r, 0) ** o.BWIEN, mm = Math.min(r, m[i]) ** o.BWIEN;
        give[i] = fr((o.BSTR * l2) / (l2 + mm + 1e-12));
      }
    }
    const w1 = Math.floor(FPS);
    const box = new Float64Array(w1).fill(1 / w1);
    const lev = leads.map((c) => {
      const e = new Float64Array(T);
      for (let f = 0; f < F; f++) for (let t = 0; t < T; t++) { const v = mag[c][f * T + t]; e[t] += fr(v * v); }
      return convSame(e, box);
    });
    const who = new Int32Array(T);
    for (let t = 0; t < T; t++) { let b = 0; for (let j = 1; j < leads.length; j++) if (lev[j][t] > lev[b][t]) b = j; who[t] = b; }
    if (o.BGATE) {
      const amp = lev.map((l) => l.map(Math.sqrt));
      const p90 = amp.map((a) => percentile(a, 90));
      for (let t = 0; t < T; t++) {
        let rel = -Infinity;
        amp.forEach((a, j) => { rel = Math.max(rel, a[t] / (p90[j] + 1e-12)); });
        const gate = Math.min(1, Math.max(0, rel / o.BGATE));
        for (let f = 0; f < F; f++) give[f * T + t] = fr(give[f * T + t] * gate);
      }
    }
    leads.forEach((c, j) => {
      const extra = istftGain(S[donor], n, (f, t) => (who[t] === j ? give[f * T + t] : 0));
      const yc = y[c];
      for (let i = 0; i < n; i++) yc[i] += extra[i];
    });
  }
  const D = S[donor];
  y[donor] = istft(T, n, (t, re, im) => {
    for (let f = 0; f < F; f++) {
      const i = f * T + t, g = give ? give[i] : 0;
      re[f] = D.re[i] * (1 - g) + addRe[i];
      im[f] = D.im[i] * (1 - g) + addIm[i];
    }
  });
  return y;
}

// ---------------------------------------------------------------------------------------------------------------
// wien.py: where a lead is loud in a cell (or just before/after), the donor there is mostly that lead

export function wien(parts, donor, leads, G, opt = {}) {
  const TW = opt.TW || 7;
  let n = parts[donor].length;
  for (const c of leads) n = Math.min(n, parts[c].length);
  const P = stft(parts[donor]);
  const { F, T } = P;
  const pm = magnitude(P);
  const sm = {}, tot = new Float32Array(F * T);
  for (const c of leads) {
    const a = magnitude(stft(parts[c]));
    const mx = new Float32Array(F * T);
    const half = TW >> 1;
    for (let f = 0; f < F; f++) for (let t = 0; t < T; t++) {
      let v = 0;
      for (let ff = Math.max(0, f - 1); ff <= Math.min(F - 1, f + 1); ff++) {
        const o = ff * T;
        for (let tt = Math.max(0, t - half); tt <= Math.min(T - 1, t + half); tt++) if (a[o + tt] > v) v = a[o + tt];
      }
      mx[f * T + t] = v;
    }
    for (let i = 0; i < F * T; i++) { mx[i] = fr(mx[i] * mx[i]); tot[i] = fr(tot[i] + mx[i]); }
    sm[c] = mx;
  }
  const m0 = new Float32Array(F * T);
  for (let i = 0; i < F * T; i++) { const p2 = fr(pm[i] * pm[i]); m0[i] = fr(p2 / (p2 + G * tot[i] + 1e-12)); }
  const m = new Float32Array(F * T);   // uniform_filter(size=(1, 5)), mode reflect
  const at = (t) => (t < 0 ? -t - 1 : t >= T ? 2 * T - t - 1 : t);
  for (let f = 0; f < F; f++) {
    const o = f * T;
    for (let t = 0; t < T; t++) {
      let s = 0;
      for (let d = -2; d <= 2; d++) s += m0[o + at(t + d)];
      m[o + t] = s / 5;
    }
  }
  const out = {};
  out[donor] = istftGain(P, n, (f, t) => m[f * T + t]);
  for (const c of leads) {
    const S = stft(parts[c]);
    const s = sm[c];
    out[c] = istft(T, n, (t, re, im) => {
      for (let f = 0; f < F; f++) {
        const i = f * T + t, w = (s[i] / (tot[i] + 1e-12)) * (1 - m[i]);
        re[f] = S.re[i] + P.re[i] * w;
        im[f] = S.im[i] + P.im[i] * w;
      }
    });
  }
  return out;
}

// ---------------------------------------------------------------------------------------------------------------
// lead_mix.py: window, gate, xmix, vgate

// 1 inside the sections, 0 outside, with 0.3 s fades (sections: [[a, b]] seconds)
export function sectionWindow(sections, n) {
  const w = new Uint8Array(n);
  for (const [a, b] of sections) {
    const lo = Math.max(0, Math.floor(a * SAMPLE_RATE)), hi = Math.min(n, Math.floor(b * SAMPLE_RATE));
    for (let i = lo; i < hi; i++) w[i] = 1;
  }
  const k = Math.floor(0.3 * SAMPLE_RATE), h = k >> 1;
  const c = new Int32Array(n + 1);
  for (let i = 0; i < n; i++) c[i + 1] = c[i] + w[i];
  const out = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const lo = Math.max(0, i - h + 1), hi = Math.min(n, i + (k - h) + 1);
    out[i] = (hi > lo ? c[hi] - c[lo] : 0) / k;
  }
  return out;
}

function gateSections(sections, earlier = 0) {
  return sections.map(([a, b]) => [asG(Math.max(0, a - earlier)), asG(b)]);
}

export function gate(pre, rd, violin, guitarSections, violinSections) {
  const n = Math.min(pre.rest.length, pre.guitar.length, rd.rest.length, rd.guitar.length, violin.length);
  const wg = sectionWindow(guitarSections, n), wv = sectionWindow(violinSections, n);
  const rest = new Float32Array(n), guitar = new Float32Array(n), vio = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    rest[i] = wg[i] * rd.rest[i] + (1 - wg[i]) * (pre.rest[i] + pre.guitar[i]);
    guitar[i] = wg[i] * rd.guitar[i];
    vio[i] = wv[i] * violin[i];
  }
  return { rest, guitar, violin: vio };
}

export function xmix(low, high, fc) {
  const n = Math.min(low.length, high.length);
  const A = stft(low.subarray(0, n)), B = stft(high.subarray(0, n));
  const { F, T } = A;
  const w = Float64Array.from({ length: F }, (_, f) => Math.min(1, Math.max(0, (Math.log2(Math.max(f * BIN, 1) / fc) + 0.25) / 0.5)));
  return istft(T, n, (t, re, im) => {
    for (let f = 0; f < F; f++) {
      const i = f * T + t;
      re[f] = A.re[i] * (1 - w[f]) + B.re[i] * w[f];
      im[f] = A.im[i] * (1 - w[f]) + B.im[i] * w[f];
    }
  });
}

export function vgate(base, next, sections) {
  const n = Math.min(base.length, next.length);
  const w = sectionWindow(sections, n), y = new Float32Array(n);
  for (let i = 0; i < n; i++) y[i] = w[i] * next[i] + (1 - w[i]) * base[i];
  return y;
}

function sum(arrays) {
  const n = Math.min(...arrays.map((a) => a.length)), y = new Float32Array(n);
  for (const a of arrays) for (let i = 0; i < n; i++) y[i] += a[i];
  return y;
}

function finish(x, length) {
  const y = new Float32Array(length);
  y.set(x.subarray(0, Math.min(length, x.length)));
  return y;
}

// ---------------------------------------------------------------------------------------------------------------
// The recipes

// Learning spots for one player; the desktop's step fails when every section is 3 s or shorter (no spot)
function spotsFor(sections, who, longest = SPOT_LONGEST, inset = 2.0) {
  const out = spots(sections, longest, inset);
  if (!out.length) throw new Error(`The ${who} solos are too short: give at least one longer than 3 seconds (20 seconds or more in all works best).`);
  return out;
}

function runner(weights, ctx) {
  const total = weights.reduce((a, b) => a + b, 0);
  let done = 0, i = 0;
  const report = ctx.onProgress || (() => {});
  const shouldStop = ctx.shouldStop || (() => false);
  const check = () => { if (shouldStop()) throw new Stopped("stopped"); };
  return {
    check,
    step(label, fn, chunked = false) {
      check();
      const weight = weights[i++] || 0;
      report(Math.min(0.99, done / total), label);
      const result = fn({ check, progress: chunked ? (f) => report(Math.min(0.99, (done + f * weight) / total), label) : () => {} });
      done += weight;
      return result;
    },
    finish() { report(1, "done"); },
  };
}

// parts: { other, (guitar, piano), bass, drums } (mono Float32Array, 44100); answers: { guitar: [[a, b]], violin }
// -> { lead_rhythm, lead_guitar, lead_violin, lead_bass, lead_drums }
export function hotClub(parts, answers, ctx = {}) {
  const gs = answers.guitar, vs = answers.violin;
  if (!gs?.length || !vs?.length) throw new Error("Say where the lead guitar solos and where the violin solos.");
  const length = ctx.length || parts.other.length;
  const r = runner([0.5, 10, 2, 2, 2, 3, 1, 1, 1, 4, 1, 1.2], ctx);
  const other = r.step("Getting the guitars and violin", () => sum(["other", "guitar", "piano"].filter((k) => parts[k]).map((k) => parts[k])));
  const pass1 = r.step("Learning the instruments", (c) => tsSpots(other, [["guitar", spotsFor(gs, "lead guitar")], ["violin", spotsFor(vs, "violin")]],
    { COMMON: "rest", BOOST: 30, ROUNDS: 3, FLOOR: 45, POW: 2, TEMPL: 60, CTHR: 0.6, SEMILAM: 0 }, c), true);
  const r3 = r.step("Following each note", (c) => refine(pass1, "rest", [["guitar", 80, 1300], ["violin", 190, 2600]],
    { ONS: 2, TAKE: 0, KEEP: 0.8 }, c));
  const S = r.step("Finding what repeats", (c) => repsim(r3, "rest", ["guitar", "violin"],
    { K: 30, PCT: 75, WIEN: 2, BACK: 75, BGATE: 0.25, BACKHI: 25, BXF: 800 }, c));
  const T = r.step("Taking out the violin", (c) => refine({ rest: S.rest, violin: S.violin }, "rest", [["violin", 190, 2600]],
    { ONS: 0, CHLOUD: 0, TAKE: 1, KEEP: 0, SIG: 1.6 }, c));
  const gin = { rest: T.rest, guitar: S.guitar };
  const Q = r.step("Taking out the lead guitar", (c) => refine(gin, "rest", [["guitar", 80, 1300]],
    { TAKE: 1, KEEP: 0, ONS: 0, CHLOUD: 0, SIG: 1.6, REP: 35, REPCOMB: 0, ONSB: 3 }, c));
  const vsG = gateSections(vs);
  const W = r.step("Keeping the rhythm guitar outside the solos", () => gate(gin, Q, T.violin, gateSections(gs), vsG));
  const W2 = r.step("Catching the pickup notes", () => gate(gin, Q, T.violin, gateSections(gs, PICKUP), vsG));
  const W2b = r.step("Keeping the low end whole", () => xmix(W.rest, W2.rest, LOW_KEEP));
  const VP = r.step("Taking out more violin", (c) => tsSpots(W2.rest, [["rhythm", spots(gs, SECOND_SPOT)], ["violin", spots(vs, SECOND_SPOT, 0)]],
    { SEMILAM: 2, UNDER: "rhythm", BOOST: 30, ROUNDS: 2, FLOOR: 18, POW: 2, TEMPL: 80 }, c), true);
  const backing = r.step("Putting the backing together", () => vgate(W2b, VP.rhythm, vsG));
  const out = r.step("Saving", () => ({ lead_rhythm: finish(backing, length), lead_guitar: finish(W2.guitar, length), lead_violin: finish(W2.violin, length) }));
  if (parts.bass) out.lead_bass = parts.bass;
  if (parts.drums) out.lead_drums = parts.drums;
  r.finish();
  return out;
}

// parts: { other, vocals, bass, drums }; answers: { piano: [[a, b]], horns: [[kind, [[a, b]]], ...] }
// -> { lead_piano, lead_<horn>..., lead_bass, lead_drums }
export function horns(parts, answers, ctx = {}) {
  const hornList = (answers.horns || []).filter(([_k, secs]) => secs?.length);
  if (!answers.piano?.length || !hornList.length) throw new Error("Say where the piano solos and where each horn solos.");
  const melodyParts = Object.keys(parts).filter((k) => k !== "bass" && k !== "drums").map((k) => parts[k]);
  const length = ctx.length || melodyParts[0].length;
  const r = runner([0.5, 10, 3, 3, 2, 0.3 * (1 + hornList.length)], ctx);
  const names = hornList.map((_h, i) => `horn${i + 1}`);
  const melody = r.step("Joining the melody parts", () => sum(melodyParts));
  const inst = [["piano", spotsFor(answers.piano, "piano")], ...names.map((nm, i) => [nm, spotsFor(hornList[i][1], hornList[i][0].toLowerCase())])];
  const lean = Object.fromEntries(names.map((nm) => [nm, 6]));
  const SP = r.step("Learning the instruments", (c) => tsSpots(melody, inst,
    { SEMILAM: 2, UNDER: "piano", BOOST: 30, ROUNDS: 2, FLOOR: 60, POW: 2, TEMPL: 80, LEAN: lean }, c), true);
  const ranges = names.map((nm, i) => [nm, ...(HORNS[hornList[i][0]] || [100, 900])]);
  const r3 = r.step("Following each note", (c) => refine(SP, "piano", ranges, { ONS: 2, TAKE: 0, KEEP: 0.8 }, c));
  const t = r.step("Taking out the horns", (c) => refine(r3, "piano", ranges, { ONS: 0, CHLOUD: 0, TAKE: 1, KEEP: 0, SIG: 1.6 }, c));
  const w4 = r.step("Cleaning up", () => wien(t, "piano", names, 4));
  const out = r.step("Saving", () => {
    const o = { lead_piano: finish(w4.piano, length) };
    names.forEach((nm, i) => { o[hornKey(hornList, i)] = finish(w4[nm], length); });
    return o;
  });
  if (parts.bass) out.lead_bass = parts.bass;
  if (parts.drums) out.lead_drums = parts.drums;
  r.finish();
  return out;
}

// Internals, for web/tools/test_leads.mjs
export const _test = { combs, BANDS, seedEnv, fitFixed, nmfTemplates, framesOf, gateSections, sum, finish };
