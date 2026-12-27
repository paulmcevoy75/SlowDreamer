// Finding the beat, in its own background thread: the desktop's way (src/features/beat_track.py).
//
// 1. The Beat This! network (Foscarin, Schlüter and Widmer, JKU Linz 2024, MIT licence; models/beat_this.onnx)
//    hears the whole track and says, 50 times a second, how likely a beat and a beat 1 are.
// 2. Our own follower turns that into one steady chain of beats that may speed up or slow down a little.
// 3. Beat 1s from the downbeat likelihood, the count starting again only where a new beat 1 is clearly heard.
//
// Messages in:  {type: "listen", samples: Float32Array (mono, 22050 Hz)}
//                 -> {type: "heard", beat: Float32Array, down: Float32Array} (likelihoods, kept per track)
//               {type: "track", beat, down, perBar, anchors: [seconds], fixed: [seconds], replaced: [[a, b]]}
//                 -> {type: "done", result: {beats, bpm, downbeat, restarts, unsure}}
// Also {type: "progress", fraction} and {type: "error", text}.

const ORT_URL = "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.31.1/dist/ort.webgpu.min.mjs";
// In two parts, as Cloudflare Pages serves files only up to 25 MiB (tools/export_beat.py writes them)
const MODEL_PARTS = ["../models/beat_this.onnx.0?v=1", "../models/beat_this.onnx.1?v=1"];   // bump v when they change
const CACHE = "slowdreamer-models";

const RATE = 22050, N_FFT = 1024, HOP = 441, MELS = 128, F_MIN = 30, F_MAX = 11000;
const NET_FPS = 50, FPS = 100, MIN_BPM = 40, MAX_BPM = 400;
const DRIFT = 0.04, ANCHOR = 200, GUIDE = 12, HIT = 3, MISS = 0.4, CLEAR_LEVEL = 0.6, UNSURE_LEVEL = 0.3;
const CHUNK = 1500, BORDER = 6;

let ort = null, session = null;
const post = (m) => self.postMessage(m);

async function load() {
  if (session) return;
  ort = await import(ORT_URL);
  ort.env.wasm.numThreads = Math.max(1, Math.min(4, (self.navigator.hardwareConcurrency || 2) - 1));
  // 41 MB: kept in the browser's storage after the first time
  const part = async (file) => {
    try {
      const cache = await caches.open(CACHE);
      const url = new URL(file, self.location.href).href;
      let response = await cache.match(url);
      if (!response) { await cache.add(url); response = await cache.match(url); }
      return new Uint8Array(await response.arrayBuffer());
    } catch (e) {
      const response = await fetch(file);
      if (!response.ok) throw new Error("Couldn't download the beat finder (" + response.status + ")");
      return new Uint8Array(await response.arrayBuffer());
    }
  };
  const parts = await Promise.all(MODEL_PARTS.map(part));
  const bytes = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) { bytes.set(p, at); at += p.length; }
  session = await ort.InferenceSession.create(bytes, { executionProviders: ["wasm"] });
}

// ---------------------------------------------------------------------------------------------------------------
// The log-mel spectrogram, as Beat This!'s LogMelSpect (torchaudio's MelSpectrogram: centred frames with reflected
// padding, a periodic Hann window, magnitudes divided by the square root of the frame length, slaney mel bands, then
// log(1 + 1000x)).

const slaneyMel = (f) => (f < 1000 ? f / (200 / 3) : 15 + Math.log(f / 1000) / (Math.log(6.4) / 27));
const slaneyHz = (m) => (m < 15 ? m * (200 / 3) : 1000 * Math.exp((Math.log(6.4) / 27) * (m - 15)));

function melBank() {
  const bins = N_FFT / 2 + 1;
  const lo = slaneyMel(F_MIN), hi = slaneyMel(F_MAX);
  const f = [];
  for (let i = 0; i < MELS + 2; i++) f.push(slaneyHz(lo + ((hi - lo) * i) / (MELS + 1)));
  const bank = [];   // per mel band: [first bin, weights]
  for (let m = 0; m < MELS; m++) {
    const w = [];
    let first = -1;
    for (let k = 0; k < bins; k++) {
      const freq = (k * (RATE / 2)) / (bins - 1);
      const down = (freq - f[m]) / (f[m + 1] - f[m]), up = (f[m + 2] - freq) / (f[m + 2] - f[m + 1]);
      const v = Math.max(0, Math.min(down, up));
      if (v > 0) { if (first < 0) first = k; w.length = k - first; w.push(v); }
    }
    bank.push([Math.max(0, first), Float64Array.from(w.map((x) => x || 0))]);
  }
  return bank;
}

async function spectrogram(samples) {
  const { FFT } = await import("./fft.js");
  const fft = new FFT(N_FFT);
  const half = N_FFT / 2, n = samples.length;
  const frames = 1 + Math.floor(n / HOP);
  const window = new Float64Array(N_FFT);
  let norm = 0;
  for (let i = 0; i < N_FFT; i++) { window[i] = 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / N_FFT); norm += window[i] * window[i]; }
  norm = Math.sqrt(N_FFT);   // torch.stft's "frame_length" normalising: 1 / sqrt(n_fft)
  const bank = melBank();
  const out = new Float32Array(frames * MELS);
  const frame = new Float64Array(N_FFT), re = new Float64Array(half + 1), im = new Float64Array(half + 1), mag = new Float64Array(half + 1);
  const at = (i) => {   // reflected padding
    if (i < 0) i = -i;
    if (i >= n) i = 2 * n - 2 - i;
    return samples[Math.max(0, Math.min(n - 1, i))];
  };
  for (let t = 0; t < frames; t++) {
    const start = t * HOP - half;
    for (let i = 0; i < N_FFT; i++) frame[i] = at(start + i) * window[i];
    fft.rfft(frame, re, im);
    for (let k = 0; k <= half; k++) mag[k] = Math.hypot(re[k], im[k]) / norm;
    for (let m = 0; m < MELS; m++) {
      const [first, w] = bank[m];
      let s = 0;
      for (let j = 0; j < w.length; j++) s += w[j] * mag[first + j];
      out[t * MELS + m] = Math.log1p(1000 * s);
    }
    if (t % 2000 === 0) post({ type: "progress", fraction: 0.2 * (t / frames) });
  }
  return { spect: out, frames };
}

// The network over the whole piece in overlapping chunks (beat_this.inference.split_predict_aggregate, keep_first).
async function listen(samples) {
  await load();
  const { spect, frames: T } = await spectrogram(samples);
  const beat = new Float32Array(T).fill(-1000), down = new Float32Array(T).fill(-1000);
  const starts = [];
  for (let s = -BORDER; s < T - BORDER; s += CHUNK - 2 * BORDER) starts.push(s);
  if (T > CHUNK - 2 * BORDER) starts[starts.length - 1] = T - (CHUNK - BORDER);
  const results = [];
  for (let c = 0; c < starts.length; c++) {
    const start = starts[c];
    const from = Math.max(start, 0), to = Math.min(start + CHUNK, T);
    const left = Math.max(0, -start), right = Math.max(0, Math.min(BORDER, start + CHUNK - T));
    const length = left + (to - from) + right;
    const input = new Float32Array(length * MELS);
    input.set(spect.subarray(from * MELS, to * MELS), left * MELS);
    const out = await session.run({ spect: new ort.Tensor("float32", input, [1, length, MELS]) });
    results.push([start, out.beat.data, out.downbeat.data, length]);
    post({ type: "progress", fraction: 0.2 + 0.75 * ((c + 1) / starts.length) });
  }
  for (let c = results.length - 1; c >= 0; c--) {   // earlier chunks win
    const [start, b, d, length] = results[c];
    for (let i = BORDER; i < length - BORDER; i++) {
      const at = start + i;
      if (at >= 0 && at < T) { beat[at] = b[i]; down[at] = d[i]; }
    }
  }
  const sig = (x) => 1 / (1 + Math.exp(-x));
  for (let i = 0; i < T; i++) { beat[i] = sig(beat[i]); down[i] = sig(down[i]); }
  return { beat, down };
}

// ---------------------------------------------------------------------------------------------------------------
// The follower (beat_track.follow and its helpers), line for line.

function upsample(values, factor) {
  const n = values.length, out = new Float64Array(n * factor);
  for (let i = 0; i < out.length; i++) {
    const x = i / factor, k = Math.floor(x), f = x - k;
    out[i] = k + 1 < n ? values[k] * (1 - f) + values[k + 1] * f : values[n - 1];
  }
  return out;
}

function beatPeaks(a, fps) {
  const n = a.length, half = Math.max(1, Math.round(0.035 * fps));
  const peaks = [];
  for (let i = 0; i < n; i++) {
    if (!(a[i] > 0.5)) continue;
    let top = -Infinity;
    for (let j = i - half; j <= i + half; j++) top = Math.max(top, a[Math.max(0, Math.min(n - 1, j))]);
    if (a[i] >= top) peaks.push(i);
  }
  const keep = [];
  let group = peaks.length ? [peaks[0]] : [];
  for (let k = 1; k < peaks.length; k++) {
    if (peaks[k] - group[group.length - 1] <= 1) group.push(peaks[k]);
    else { keep.push(group[group.length >> 1]); group = [peaks[k]]; }
  }
  if (group.length) keep.push(group[group.length >> 1]);
  const spread = new Float64Array(n), width = Math.max(1, 0.012 * fps), reach = 3 * Math.floor(width);
  for (const f of keep) {
    for (let x = Math.max(0, f - reach - 1); x < Math.min(n, f + reach + 2); x++) {
      spread[x] = Math.max(spread[x], Math.exp(-0.5 * ((x - f) / width) ** 2));
    }
  }
  return spread;
}

function localLevel(a, fps, seconds = 4) {
  const n = a.length, width = Math.max(1, Math.floor(seconds * fps)), hop = Math.max(1, Math.floor(fps / 4));
  const centres = [], values = [];
  for (let c = 0; c < n; c += hop) {
    const w = Array.from(a.subarray ? a.subarray(Math.max(0, c - (width >> 1)), c + (width >> 1) + 1) : a.slice(Math.max(0, c - (width >> 1)), c + (width >> 1) + 1));
    w.sort((x, y) => x - y);
    const top = Math.max(1, Math.floor(w.length / 5));
    let s = 0;
    for (let i = w.length - top; i < w.length; i++) s += w[i];
    centres.push(c); values.push(s / top);
  }
  const out = new Float64Array(n);
  let j = 0;
  for (let i = 0; i < n; i++) {
    while (j + 1 < centres.length && centres[j + 1] <= i) j++;
    if (j + 1 >= centres.length) out[i] = values[values.length - 1];
    else out[i] = values[j] + ((values[j + 1] - values[j]) * (i - centres[j])) / (centres[j + 1] - centres[j]);
  }
  return out;
}

// Python's round(): halves go to the even number (the desktop rounds that way; one frame decides a close call)
const roundEven = (x) => { const r = Math.round(x); return Math.abs(x % 1) === 0.5 && r % 2 ? r - 1 : r; };

function follow(prob, { fps = FPS, anchors = [], replaced = [], free = [] } = {}) {
  const frames = prob.length;
  if (frames < 4) return [];
  const a = new Float64Array(frames);
  for (let i = 0; i < frames; i++) a[i] = Math.min(1 - 1e-6, Math.max(1e-6, prob[i]));
  const pMin = Math.floor((60 * fps) / MAX_BPM), pMax = Math.ceil((60 * fps) / MIN_BPM);
  const periods = [];
  for (let p = pMin; p <= pMax; p++) periods.push(p);
  const P = periods.length;
  const starts = new Int32Array(P), ends = new Int32Array(P);
  let total = 0;
  for (let i = 0; i < P; i++) { starts[i] = total; total += periods[i]; ends[i] = total - 1; }
  const reach = Math.max(1, Math.ceil(DRIFT * periods[P - 1]));
  const W = 2 * reach + 1;
  const source = new Int32Array(P * W), trans = new Float64Array(P * W);
  for (let i = 0; i < P; i++) {
    const allowed = Math.max(DRIFT, 1.05 / periods[i]);
    for (let o = -reach; o <= reach; o++) {
      const s = i + o, k = i * W + o + reach;
      const valid = s >= 0 && s < P;
      const sc = Math.max(0, Math.min(P - 1, s));
      source[k] = sc;
      const change = Math.abs(Math.log(periods[sc] / periods[i]));
      trans[k] = valid && change <= allowed ? -0.5 * (change / (allowed / 2.5)) ** 2 : -Infinity;
    }
  }
  const peaks = beatPeaks(a, fps), level = localLevel(a, fps);
  const logBeat = new Float64Array(frames);
  for (let t = 0; t < frames; t++) {
    logBeat[t] = (HIT * peaks[t] - MISS * (1 - peaks[t])) * Math.min(1, Math.max(0, level[t] / CLEAR_LEVEL));
  }
  for (const [lo, hi] of replaced) {
    for (let t = Math.max(0, Math.floor(lo * fps)); t < Math.min(frames, Math.ceil(hi * fps)); t++) logBeat[t] = -MISS;
  }
  for (const anchor of anchors) {
    const [seconds, strength] = Array.isArray(anchor) ? anchor : [anchor, ANCHOR];
    const frame = roundEven(seconds * fps);
    if (frame < -1 || frame > frames) continue;
    for (const [step, weight] of [[-1, 0.6], [0, 1], [1, 0.6]]) {
      if (frame + step >= 0 && frame + step < frames) logBeat[frame + step] += strength * weight;
    }
  }
  const freeFrames = new Set();
  for (const t of free) for (const k of [-1, 0, 1]) freeFrames.add(roundEven(t * fps) + k);
  let score = new Float64Array(total), moved = new Float64Array(total);
  for (let i = 0; i < P; i++) score[starts[i]] = logBeat[0];
  const pointers = new Int16Array(frames * P);
  const last = new Float64Array(P);
  for (let t = 1; t < frames; t++) {
    for (let i = 0; i < P; i++) last[i] = score[ends[i]];
    moved.set(score.subarray(0, total - 1), 1);
    for (let i = 0; i < P; i++) {
      let best = -Infinity, from = i;
      for (let o = 0; o < W; o++) {
        const v = last[source[i * W + o]] + trans[i * W + o];
        if (v > best) { best = v; from = source[i * W + o]; }
      }
      moved[starts[i]] = best;
      pointers[t * P + i] = from;
    }
    if (freeFrames.has(t)) {
      let anywhere = 0;
      for (let i = 1; i < P; i++) if (last[i] > last[anywhere]) anywhere = i;
      for (let i = 0; i < P; i++) {
        if (last[anywhere] > moved[starts[i]]) { moved[starts[i]] = last[anywhere]; pointers[t * P + i] = anywhere; }
      }
    }
    const lb = logBeat[t];
    for (let i = 0; i < P; i++) moved[starts[i]] += lb;   // the rest score log_none = 0
    const swap = score; score = moved; moved = swap;
  }
  let state = 0;
  for (let s = 1; s < total; s++) if (score[s] > score[state]) state = s;
  let index = 0;
  while (index + 1 < P && starts[index + 1] <= state) index++;
  let position = state - starts[index];
  const beats = [];
  for (let t = frames - 1; t >= 0; t--) {
    if (position === 0) {
      beats.push(t);
      if (t === 0) break;
      index = pointers[t * P + index];
      position = periods[index] - 1;
    } else position -= 1;
  }
  beats.reverse();
  return beats.map((frame) => {
    const lo = Math.max(1, frame - 1), hi = Math.min(frames - 2, frame + 1);
    if (lo >= hi) return frame / fps;
    let peak = lo;
    for (let k = lo; k <= hi; k++) if (a[k] > a[peak]) peak = k;
    const y0 = a[peak - 1], y1 = a[peak], y2 = a[peak + 1], bend = y0 - 2 * y1 + y2;
    const nudge = bend < -1e-9 ? Math.max(-0.5, Math.min(0.5, (0.5 * (y0 - y2)) / bend)) : 0;
    return (0.5 * frame + 0.5 * (peak + nudge)) / fps;
  });
}

function unsureSpans(prob, fps, beats) {
  const level = localLevel(prob, fps);
  const spans = [];
  let start = null;
  for (let f = 0; f < level.length; f++) {
    const weak = level[f] < UNSURE_LEVEL;
    if (weak && start === null) start = f;
    else if (!weak && start !== null) { spans.push([start, f]); start = null; }
  }
  if (start !== null) spans.push([start, level.length]);
  const first = beats.length ? beats[0] : 0, last = beats.length ? beats[beats.length - 1] : 0;
  return spans.filter(([a, b]) => b - a >= 2 * fps && b / fps > first && a / fps < last)
    .map(([a, b]) => [Math.max(a / fps, first), Math.min(b / fps, last)]);
}

function trimSilence(beats, prob, fps) {
  const strong = [];
  beats.forEach((t, i) => { if (prob[Math.min(prob.length - 1, roundEven(t * fps))] > 0.3) strong.push(i); });
  return strong.length ? beats.slice(strong[0], strong[strong.length - 1] + 1) : beats;
}

function downbeatIndex(beats, down, perBar) {
  const n = beats.length;
  if (n < perBar) return [0, []];
  const on = [], off = [];
  for (const t of beats) {
    const f = roundEven(t * NET_FPS);
    let v = 0;
    for (let k = Math.max(0, f - 2); k < Math.min(down.length, f + 3); k++) v = Math.max(v, down[k]);
    v = Math.min(1 - 1e-4, Math.max(1e-4, v));
    on.push(Math.log(v)); off.push(Math.log(1 - v));
  }
  const restart = Math.log(1e-12);
  let score = Array.from({ length: perBar }, (_, k) => (k === 0 ? on[0] : off[0]));
  const pointers = new Int32Array(n * perBar);
  for (let i = 1; i < n; i++) {
    const carried = score.map((_, k) => score[(k - 1 + perBar) % perBar]);
    let bestK = 0;
    for (let k = 1; k < perBar; k++) if (score[k] > score[bestK]) bestK = k;
    const reset = score[bestK] + restart;
    for (let k = 0; k < perBar; k++) pointers[i * perBar + k] = (k - 1 + perBar) % perBar;
    if (reset > carried[0]) { carried[0] = reset; pointers[i * perBar] = -1 - bestK; }
    score = carried.map((v, k) => v + (k === 0 ? on[i] : off[i]));
  }
  let position = 0;
  for (let k = 1; k < perBar; k++) if (score[k] > score[position]) position = k;
  const positions = new Int32Array(n);
  for (let i = n - 1; i >= 0; i--) {
    positions[i] = position;
    const p = pointers[i * perBar + position];
    position = p < 0 ? -1 - p : p;
  }
  const ones = [];
  positions.forEach((p, i) => { if (p === 0) ones.push(i); });
  const restarts = [];
  for (let k = 1; k < ones.length; k++) if (ones[k] - ones[k - 1] !== perBar) restarts.push(ones[k]);
  return [ones.length ? ones[0] : 0, restarts];
}

const median = (xs) => { const s = [...xs].sort((a, b) => a - b), n = s.length; return n ? (n % 2 ? s[n >> 1] : (s[n / 2 - 1] + s[n / 2]) / 2) : 0; };
const diffs = (xs) => xs.slice(1).map((x, i) => x - xs[i]);

function tapGroups(taps, gap = 4) {
  const groups = [];
  for (const t of [...taps].sort((a, b) => a - b)) {
    const g = groups[groups.length - 1];
    if (g && t - g[g.length - 1] <= gap) g.push(t); else groups.push([t]);
  }
  return groups.filter((g) => g.length >= 2);
}

function agreeWithTaps(beats, taps, unsure) {
  if (beats.length < 4) return [[], []];
  const groups = tapGroups(taps), guides = [], stretches = [];
  groups.forEach((g, number) => {
    const lo = g[0], hi = g[g.length - 1];
    const left = Math.max(...unsure.filter(([, e]) => e <= lo).map(([, e]) => e), number ? groups[number - 1][groups[number - 1].length - 1] : beats[0] - 1);
    const right = Math.min(...unsure.filter(([s]) => s >= hi).map(([s]) => s), number + 1 < groups.length ? groups[number + 1][0] : beats[beats.length - 1] + 1);
    let inside = beats.filter((b) => b > left && b < right);
    const near = beats.filter((b) => b >= lo - 2 && b <= hi + 2);
    if (inside.length < 2 || near.length < 2) return;
    let heard = median(diffs(near));
    const ratio = median(diffs(g)) / heard;
    if (ratio > 1.7 && ratio < 2.3) {
      let index = 0;
      inside.forEach((b, i) => { if (Math.abs(b - g[0]) < Math.abs(inside[index] - g[0])) index = i; });
      inside = inside.filter((_, i) => i % 2 === index % 2);
      heard *= 2;
    } else if (ratio > 0.43 && ratio < 0.59) {
      const mids = inside.slice(1).map((b, i) => (b + inside[i]) / 2);
      inside = [...inside, ...mids].sort((a, b) => a - b);
      heard /= 2;
    } else if (!(ratio > 0.85 && ratio < 1.18)) return;
    const offsets = g.map((t) => {
      let k = 0;
      inside.forEach((b, i) => { if (Math.abs(b - t) < Math.abs(inside[k] - t)) k = i; });
      return t - inside[k];
    });
    const shift = median(offsets);
    if (Math.abs(shift) > 0.15 * heard) inside = inside.map((b) => b + shift);
    for (const t of inside) guides.push([t, GUIDE]);
    stretches.push([inside[0] - 0.5 * heard, inside[inside.length - 1] + 0.5 * heard]);
  });
  return [guides, stretches];
}

function track(beatProb, downProb, perBar = 4, anchors = [], fixed = [], replaced = []) {
  const fine = upsample(beatProb, FPS / NET_FPS);
  let beats = trimSilence(follow(fine), fine, FPS);
  const music = beats;
  if ((anchors.length || fixed.length || replaced.length) && beats.length >= 4) {
    const [guides, stretches] = anchors.length ? agreeWithTaps(beats, anchors, unsureSpans(fine, FPS, beats)) : [[], []];
    beats = follow(fine, {
      anchors: [...guides, ...[...anchors, ...fixed].map((t) => [t, ANCHOR])],
      replaced: [...stretches, ...replaced], free: fixed,
    });
    const given = [...anchors, ...fixed];
    const lo = Math.min(music[0], ...given), hi = Math.max(music[music.length - 1], ...given);
    beats = beats.filter((b) => b >= lo - 0.05 && b <= hi + 0.05);
  }
  if (beats.length < 2) return { beats: [], bpm: null, downbeat: 0, restarts: [], unsure: [] };
  const [first, restarts] = downbeatIndex(beats, downProb, perBar);
  return {
    beats, bpm: 60 / median(diffs(beats)), downbeat: first,
    restarts: restarts.map((i) => beats[i]), unsure: unsureSpans(fine, FPS, beats),
  };
}

self.onmessage = async (e) => {
  const m = e.data;
  try {
    if (m.type === "listen") {
      const { beat, down } = await listen(m.samples);
      post({ type: "heard", beat, down });
    } else if (m.type === "spect") {   // for the tests
      const { spect, frames } = await spectrogram(m.samples);
      post({ type: "spect", spect, frames });
    } else if (m.type === "track") {
      post({ type: "done", result: track(m.beat, m.down, m.perBar || 4, m.anchors || [], m.fixed || [], m.replaced || []) });
    }
  } catch (error) {
    post({ type: "error", text: String(error && error.message || error) });
  }
};

self.beatParts = { follow, upsample, trimSilence, agreeWithTaps, unsureSpans, downbeatIndex };   // for the tests
