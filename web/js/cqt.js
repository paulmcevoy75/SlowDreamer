// librosa.cqt (librosa 0.11, the desktop's), rewritten for the trained note finders (trained-finders.js): the magnitude
// of librosa.cqt(y, sr=22050, hop_length=256, fmin, n_bins, bins_per_octave=36) with every other setting left at
// librosa's default (Hann wavelets, norm 1, sparsity 0.01, scale=True, constant padding, res_type "soxr_hq"), and
// cqtPicture: amplitude_to_db(ref=max, top_db=80) / 80 + 1, time x pitch, as the finders' _picture.
//
// How librosa does it: the top octave of filters runs on the sound as it is; then the sound is halved in rate
// (soxr's high-quality 2:1, times sqrt 2) and the hop halved for the next octave down, and so on. soxr's 2:1 is
// a fixed linear filter, so its taps were measured from soxr itself (an impulse through soxr.resample, even and odd
// positions); they reproduce soxr's output to about 6e-7 (its own float32 noise). Below: half of the symmetric
// 401-tap filter, centre first. With these settings librosa does no "early downsampling" (checked below anyway).
//
// No DOM: usable in a module worker.

import { FFT } from "./fft.js";

const SOXR_HQ_HALF = [
  0.478435934, 0.317527115, 0.0214839354, -0.103764739, -0.0212447681, 0.0597964674, 0.0208504619, -0.0401278473,
  -0.0203073658, 0.0286084507, 0.019624169, -0.0208452437, -0.0188117176, 0.0151571501, 0.0178827662, -0.0107657937,
  -0.0168517102, 0.00726319733, 0.0157342739, -0.00441558077, -0.0145471748, 0.00207924214, 0.01330778,
  -0.000160308904, -0.0120337498, -0.00140617136, 0.0107426811, 0.00266779517, -0.00945178, -0.00366150727,
  0.00817752676, 0.0044176348, -0.0069353783, -0.00496234698, 0.00573952892, 0.00531919347, -0.00460265344,
  -0.00551001448, 0.00353575172, 0.0055554898, -0.0025480038, -0.00547543424, 0.00164668483, 0.00528888754,
  -0.000837118598, -0.00501415995, 0.000122693578, 0.00466875033, 0.000495106069, -0.00426924601, -0.00101657724,
  0.00383119902, 0.00144371425, -0.00336902204, -0.00178002368, 0.00289584161, 0.00203034899, -0.00242341321,
  -0.00220066088, 0.00196206186, 0.00229786325, -0.00152060459, -0.00232955103, 0.00110634667, 0.00230380171,
  -0.000725094404, -0.00222896202, 0.000381182326, 0.00211342622, -7.75578519e-05, -0.00196546584, -0.000184148055,
  0.00179304753, 0.000403505503, -0.00160369254, -0.000581132772, 0.00140434143, 0.000718597788, -0.00120126689,
  -0.000818233762, 0.00099999673, 0.000883001805, -0.000805277698, -0.000916353252, 0.000621031533, 0.000922054984,
  -0.000450373904, -0.000904064538, 0.000295639562, 0.000866402406, -0.000158410752, -0.000813041755, 3.95795087e-05,
  0.000747798593, 6.05805872e-05, -0.000674256065, -0.000142350764, 0.000595676858, 0.000206461293, -0.000515009713,
  -0.000254035083, 0.000434778718, 0.000286478462, -0.000357122946, -0.000305406502, 0.00028377751, 0.000312581775,
  -0.000216067303, -0.000309805109, 0.00015494843, 0.000298890489, -0.00010102753, -0.000281593879, 5.45914518e-05,
  0.000259563545, -1.56576898e-05, -0.000234322346, -1.59909105e-05, 0.000207220473, 4.07531752e-05, -0.000179435912,
  -5.91845292e-05, 0.000151956061, 7.19270101e-05, -0.000125584702, -7.97001194e-05, 0.000100939385, 8.32466903e-05,
  -7.8465011e-05, -8.33033846e-05, 5.84580575e-05, 8.06040371e-05, -4.10662433e-05, -7.5810578e-05, 2.63251331e-05,
  6.95370582e-05, -1.41655573e-05, -6.23256456e-05, 4.44978991e-06, 5.46382707e-05, 3.02651688e-06, -4.68643666e-05,
  -8.50450579e-06, 3.93074315e-05, 1.22464803e-05, -3.21983862e-05, -1.45213862e-05, 2.5705247e-05, 1.55974649e-05,
  -1.99324031e-05, -1.57327331e-05, 1.49293683e-05, 1.51569284e-05, -1.07086839e-05, -1.40797138e-05, 7.2379371e-06,
  1.26776404e-05, -4.47425737e-06, -1.11000818e-05, 2.34653646e-06, 9.4745219e-06, -7.68814914e-07, -7.87772524e-06,
  -3.36156887e-07, 6.38754614e-06, 1.05034388e-06, -5.04609375e-06, -1.45981994e-06, 3.87838759e-06, 1.63709069e-06,
  -2.88906563e-06, -1.64328344e-06, 2.08041229e-06, 1.53781326e-06, -1.43583804e-06, -1.3581415e-06, 9.48575632e-07,
  1.15493663e-06, -5.8042616e-07, -9.36179845e-07, 3.22327054e-07, 7.26966846e-07, -1.526519e-07, -5.46418732e-07,
  4.46376927e-08, 3.86074532e-07, 1.10518679e-08, -2.6085462e-07, -3.69311586e-08, 1.67589135e-07, 4.11501855e-08,
  -9.55606865e-08, -3.1471874e-08, 5.19199492e-08, 2.52634891e-08, -9.58283586e-09, -2.6066424e-10, 7.19681559e-09,
  -4.26120961e-09, -2.81014101e-10, 9.79533255e-09
];
const TAPS = SOXR_HQ_HALF.length - 1;
const HANN_BANDWIDTH = 1.50018310546875;   // librosa.filters.window_bandwidth("hann")

export const midiToHz = (midi) => 440.0 * 2.0 ** ((midi - 69.0) / 12.0);

// librosa.resample(y, orig_sr=2, target_sr=1, res_type="soxr_hq", scale=True), kept in float32 as librosa does
function halve(y) {
  const n = y.length, m = Math.ceil(n / 2), out = new Float32Array(m), k = SOXR_HQ_HALF, s = Math.SQRT2;
  for (let i = 0; i < m; i++) {
    const c = 2 * i;
    let acc = c < n ? k[0] * y[c] : 0;
    const top = Math.min(TAPS, Math.max(c, n - 1 - c));
    for (let d = 1; d <= top; d++) {
      const a = c - d, b = c + d;
      acc += k[d] * ((a >= 0 ? y[a] : 0) + (b < n ? y[b] : 0));
    }
    out[i] = Math.fround(acc) * s;
  }
  return out;
}

// librosa.filters._relative_bandwidth
function relativeBandwidth(freqs) {
  const n = freqs.length, logf = freqs.map(Math.log2), bpo = new Float64Array(n), alpha = new Float64Array(n);
  bpo[0] = 1 / (logf[1] - logf[0]);
  bpo[n - 1] = 1 / (logf[n - 1] - logf[n - 2]);
  for (let i = 1; i < n - 1; i++) bpo[i] = 2 / (logf[i + 1] - logf[i - 1]);
  for (let i = 0; i < n; i++) alpha[i] = (2.0 ** (2 / bpo[i]) - 1) / (2.0 ** (2 / bpo[i]) + 1);
  return alpha;
}

// __vqt_filter_fft: the octave's wavelets (librosa.filters.wavelet), their FFT, sparsified (util.sparsify_rows).
// Each row is kept as {idx, re, im} of its non-zero bins.
function filterBasis(sr, freqs, alpha, scaleBy) {
  const lengths = freqs.map((f, i) => (1 / alpha[i]) * sr / f);
  let longest = 0;
  for (const l of lengths) longest = Math.max(longest, l);
  const nFft = 2 ** Math.ceil(Math.log2(longest));
  const fft = new FFT(nFft), half = nFft / 2 + 1;
  const rows = [];
  for (let r = 0; r < freqs.length; r++) {
    const ilen = lengths[r], from = Math.floor(-ilen / 2), to = Math.floor(ilen / 2), n = to - from;
    const re = new Float64Array(n), im = new Float64Array(n);
    let total = 0;
    for (let j = 0; j < n; j++) {
      const angle = (from + j) * 2 * Math.PI * freqs[r] / sr;
      const w = 0.5 - 0.5 * Math.cos((2 * Math.PI * j) / n);   // scipy's periodic Hann
      re[j] = Math.cos(angle) * w; im[j] = Math.sin(angle) * w;
      total += Math.hypot(re[j], im[j]);
    }
    const lpad = Math.floor((nFft - n) / 2), gain = ilen / nFft;
    fft.xr.fill(0); fft.xi.fill(0);
    for (let j = 0; j < n; j++) {   // complex64 as librosa keeps the basis
      fft.xr[lpad + j] = Math.fround(Math.fround(re[j] / total) * gain);
      fft.xi[lpad + j] = Math.fround(Math.fround(im[j] / total) * gain);
    }
    fft._run(-1);
    const bre = new Float64Array(half), bim = new Float64Array(half), mags = new Float64Array(half);
    let norm = 0;
    for (let k = 0; k < half; k++) {
      bre[k] = Math.fround(fft.xr[k]); bim[k] = Math.fround(fft.xi[k]);
      mags[k] = Math.fround(Math.hypot(bre[k], bim[k]));
      norm += mags[k];
    }
    const sorted = Float64Array.from(mags).sort();
    let cum = 0, threshold = sorted[0];   // numpy argmin of all-True is 0: keep everything
    for (let k = 0; k < half; k++) {
      cum += sorted[k] / norm;
      if (!(cum < 0.01)) { threshold = sorted[k]; break; }
    }
    const idx = [], ore = [], oim = [];
    for (let k = 0; k < half; k++) if (mags[k] >= threshold) { idx.push(k); ore.push(bre[k] * scaleBy); oim.push(bim[k] * scaleBy); }
    rows.push({ idx: Int32Array.from(idx), re: Float64Array.from(ore), im: Float64Array.from(oim) });
  }
  return { nFft, rows };
}

const plans = new Map();

function plan(sr, hop, fmin, nBins, bpo) {
  const key = [sr, hop, fmin, nBins, bpo].join(",");
  if (plans.has(key)) return plans.get(key);
  const octaves = Math.ceil(nBins / bpo), perOctave = Math.min(bpo, nBins);
  const freqs = new Float64Array(nBins);
  for (let i = 0; i < nBins; i++) freqs[i] = 2.0 ** Math.floor(i / bpo) * 2.0 ** ((i % bpo) / bpo) * fmin;
  const alpha = relativeBandwidth(freqs);
  const lengths = Array.from(freqs, (f, i) => (1 / alpha[i]) * sr / f);
  let cutoff = 0;
  for (let i = 0; i < nBins; i++) cutoff = Math.max(cutoff, freqs[i] * (1 + 0.5 * HANN_BANDWIDTH / (1 / alpha[i])));
  const nyquist = sr / 2;
  if (cutoff > nyquist) throw new Error("CQT: top filter above the Nyquist frequency");
  // __early_downsample_count: none for these settings; not ported, so refuse rather than differ
  let twos = 0;
  for (let h = hop; h > 0 && h % 2 === 0; h /= 2) twos++;
  const early = Math.min(Math.max(0, Math.ceil(Math.log2(nyquist / cutoff)) - 1 - 1), Math.max(0, twos - octaves + 1));
  if (early > 0) throw new Error("CQT: early downsampling is not ported");
  const bands = [];
  let mySr = sr, myHop = hop;
  for (let i = 0; i < octaves; i++) {
    const hi = nBins - perOctave * i, lo = Math.max(0, nBins - perOctave * (i + 1));
    const basis = filterBasis(mySr, freqs.subarray(lo, hi), alpha.subarray(lo, hi), Math.sqrt(sr / mySr));
    bands.push({ lo, hi, hop: myHop, ...basis, halveAfter: myHop % 2 === 0 });
    if (myHop % 2 === 0) { myHop /= 2; mySr /= 2; }
  }
  const p = { bands, nBins, scale: lengths.map((l) => 1 / Math.sqrt(l)) };
  plans.set(key, p);
  return p;
}

// |librosa.cqt(...)| as {data (frames x bins, time-major Float32Array), frames, bins}
export function cqtMagnitude(y, { sr = 22050, hop = 256, fmin, nBins, binsPerOctave = 36 } = {}) {
  const p = plan(sr, hop, fmin, nBins, binsPerOctave);
  let signal = y instanceof Float32Array ? y : Float32Array.from(y);
  const responses = [];
  for (const band of p.bands) {
    const { nFft, rows, hop: h } = band, n = signal.length, half = nFft / 2;
    const frames = 1 + Math.floor(n / h);
    const fft = new FFT(nFft), re = new Float64Array(half + 1), im = new Float64Array(half + 1), frame = new Float64Array(nFft);
    const out = new Float64Array(frames * rows.length * 2);
    for (let t = 0; t < frames; t++) {
      const start = t * h - half;   // centred frames, zero padding, a rectangular ("ones") window
      for (let j = 0; j < nFft; j++) { const q = start + j; frame[j] = q >= 0 && q < n ? signal[q] : 0; }
      fft.rfft(frame, re, im);
      for (let r = 0; r < rows.length; r++) {
        const { idx, re: br, im: bi } = rows[r];
        let sr_ = 0, si = 0;
        for (let k = 0; k < idx.length; k++) {
          const b = idx[k];
          sr_ += br[k] * re[b] - bi[k] * im[b];
          si += br[k] * im[b] + bi[k] * re[b];
        }
        out[(t * rows.length + r) * 2] = sr_; out[(t * rows.length + r) * 2 + 1] = si;
      }
    }
    responses.push({ out, frames, count: rows.length });
    if (band.halveAfter && band !== p.bands[p.bands.length - 1]) signal = halve(signal);
  }
  const frames = Math.min(...responses.map((r) => r.frames)), bins = p.nBins;
  const data = new Float32Array(frames * bins);
  p.bands.forEach((band, i) => {
    const { out, count } = responses[i];
    for (let t = 0; t < frames; t++) for (let r = 0; r < count; r++) {
      const bin = band.lo + r, at = (t * count + r) * 2;
      data[t * bins + bin] = Math.hypot(out[at], out[at + 1]) * p.scale[bin];
    }
  });
  return { data, frames, bins };
}

// The finders' _picture: amplitude_to_db(|cqt|, ref=np.max, top_db=80) / 80 + 1, time x pitch, 0 (quiet) to 1 (loud)
export function cqtPicture(y, fmin, nBins, { sr = 22050, hop = 256, binsPerOctave = 36 } = {}) {
  const { data, frames, bins } = cqtMagnitude(y, { sr, hop, fmin, nBins, binsPerOctave });
  let top = 0;
  for (let i = 0; i < data.length; i++) if (data[i] > top) top = data[i];
  const amin = 1e-10, ref = 10 * Math.log10(Math.max(amin, top * top));
  const picture = new Float32Array(data.length);
  let loudest = -Infinity;
  for (let i = 0; i < data.length; i++) {
    const db = 10 * Math.log10(Math.max(amin, data[i] * data[i])) - ref;
    picture[i] = db;
    if (db > loudest) loudest = db;
  }
  const floor = loudest - 80;
  for (let i = 0; i < picture.length; i++) picture[i] = Math.max(picture[i], floor) / 80 + 1;
  return { picture, frames, bins };
}
