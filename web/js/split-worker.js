// Splitting the instruments, in its own background thread: Demucs's six-part model (drums, bass, other, vocals,
// guitar, piano), the same network the desktop app uses.
//
// Meta gives no licence for the trained weights, so this site never stores them. Only if the player asks, the
// browser downloads Meta's own checkpoint (through the site's /meta/ pass-through, as Meta's server doesn't let
// browsers fetch it directly), checks it is exactly Meta's file, keeps it in the browser's own storage for next
// time, and fills the weights into the network (models/htdemucs_6s.onnx, which holds everything but the weights).
//
// Messages in:  {type: "status", model} | {type: "download", model} | {type: "forget"} | {type: "split", left, right, from, to, model}
// (model: "six", the default, or "best")
// Messages out: {type: "status", downloaded, bytes} | {type: "progress", stage, fraction, text}
//               | {type: "done", parts: {name: Float32Array mono}, from, to} | {type: "error", text}

import { Spectro } from "./spectro.js";

const ORT_URL = "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.31.1/dist/ort.webgpu.min.mjs";
// "six": the six-part model; "best": Best quality (the desktop's htdemucs_ft), four networks of one design, each
// trained for one part, run one after another (only one in memory at a time), each keeping only its own part.
const MODELS = { six: "../models/htdemucs_6s", best: "../models/htdemucs_ft" };
const CACHE = "slowdreamer-splitter";
const metas = {};
let session = null, sessionKey = null, ort = null;

const post = (m, transfer) => self.postMessage(m, transfer || []);
const progress = (stage, fraction, text) => post({ type: "progress", stage, fraction, text });

async function getMeta(model = "six") {
  if (!metas[model]) metas[model] = await (await fetch(MODELS[model] + ".json")).json();
  return metas[model];
}
const filesOf = (m) => m.checkpoints || [m.checkpoint];
const checkpointUrl = (file) => "/meta/demucs/hybrid_transformer/" + file.file;

async function cached(file) {
  const cache = await caches.open(CACHE);
  return cache.match(checkpointUrl(file));
}

async function status(model = "six") {
  const m = await getMeta(model);
  let downloaded = true, bytes = 0;
  for (const file of filesOf(m)) { bytes += file.bytes; if (!(await cached(file))) downloaded = false; }
  post({ type: "status", model, downloaded, bytes });
}

async function sha256(bytes) {
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function download(model = "six") {
  const m = await getMeta(model);
  const files = filesOf(m);
  const total = files.reduce((sum, f) => sum + f.bytes, 0);
  let before = 0;
  for (const file of files) {
    if (await cached(file)) { before += file.bytes; continue; }
    const response = await fetch(checkpointUrl(file));
    if (!response.ok) throw new Error("The download didn't start (" + response.status + "). Check your connection.");
    const reader = response.body.getReader();
    const bytes = new Uint8Array(file.bytes);
    let got = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      if (got + value.length > file.bytes) throw new Error("The download was bigger than expected.");
      bytes.set(value, got);
      got += value.length;
      progress("download", (before + got) / total, `Downloading the splitter: ${((before + got) / 1e6).toFixed(0)} of ${(total / 1e6).toFixed(0)} MB`);
    }
    if (got !== file.bytes || (await sha256(bytes)) !== file.sha256) {
      throw new Error("The downloaded file wasn't the expected one. Please try again.");
    }
    const cache = await caches.open(CACHE);
    await cache.put(checkpointUrl(file), new Response(bytes, { headers: { "Content-Type": "application/zip" } }));
    before += file.bytes;
  }
  return status(model);
}

async function forget() {
  await caches.delete(CACHE);
  if (session && session.release) await session.release().catch(() => {});
  session = null; sessionKey = null;
  await status("six");
  return status("best");
}

// --- Reading the weights straight out of Meta's zip (stored, not compressed) ---

function zipEntries(bytes) {
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  let end = -1;
  for (let i = bytes.length - 22; i >= Math.max(0, bytes.length - 70000); i--) {
    if (view.getUint32(i, true) === 0x06054b50) { end = i; break; }
  }
  if (end < 0) throw new Error("The splitter file isn't a zip.");
  let count = view.getUint16(end + 10, true);
  let dir = view.getUint32(end + 16, true);
  // Zip64: the real directory offset is in the zip64 end record.
  if (dir === 0xffffffff || count === 0xffff) {
    const locator = end - 20;
    const z64 = Number(view.getBigUint64(locator + 8, true));
    count = Number(view.getBigUint64(z64 + 32, true));
    dir = Number(view.getBigUint64(z64 + 48, true));
  }
  const decoder = new TextDecoder();
  const entries = {};
  let p = dir;
  for (let k = 0; k < count; k++) {
    if (view.getUint32(p, true) !== 0x02014b50) throw new Error("Unexpected zip layout.");
    const method = view.getUint16(p + 10, true);
    let size = view.getUint32(p + 24, true);
    const nameLength = view.getUint16(p + 28, true), extraLength = view.getUint16(p + 30, true);
    const commentLength = view.getUint16(p + 32, true);
    let local = view.getUint32(p + 42, true);
    const name = decoder.decode(bytes.subarray(p + 46, p + 46 + nameLength));
    // zip64 extra field for big offsets
    let e = p + 46 + nameLength;
    const extraEnd = e + extraLength;
    while (e < extraEnd) {
      const id = view.getUint16(e, true), len = view.getUint16(e + 2, true);
      if (id === 1) {
        let q = e + 4;
        if (size === 0xffffffff) { size = Number(view.getBigUint64(q, true)); q += 8; }
        if (view.getUint32(p + 20, true) === 0xffffffff) q += 8;
        if (local === 0xffffffff) local = Number(view.getBigUint64(q, true));
      }
      e += 4 + len;
    }
    const localName = view.getUint16(local + 26, true), localExtra = view.getUint16(local + 28, true);
    entries[name] = { method, size, start: local + 30 + localName + localExtra };
    p += 46 + nameLength + extraLength + commentLength;
  }
  return entries;
}

function halfToFloat(h) {
  const s = (h & 0x8000) >> 15, e = (h & 0x7c00) >> 10, f = h & 0x03ff;
  if (e === 0) return (s ? -1 : 1) * Math.pow(2, -14) * (f / 1024);
  if (e === 31) return f ? NaN : (s ? -Infinity : Infinity);
  return (s ? -1 : 1) * Math.pow(2, e - 15) * (1 + f / 1024);
}

function buildWeights(m, zip, file) {
  const entries = zipEntries(zip);
  const out = new Uint8Array(m.weights_bytes);
  const floats = new Float32Array(out.buffer);
  const view = new DataView(zip.buffer, zip.byteOffset, zip.byteLength);
  for (const w of m.weights) {
    const place = file.places ? file.places[w.key] : [w.entry, w.at, w.dtype];
    const entry = entries[place[0]];
    if (!entry || entry.method !== 0) throw new Error("The splitter file is missing a part: " + w.key);
    const at = entry.start + place[1], base = w.offset / 4;
    if (place[2] === "f16") {
      for (let i = 0; i < w.count; i++) floats[base + i] = halfToFloat(view.getUint16(at + 2 * i, true));
    } else {
      for (let i = 0; i < w.count; i++) floats[base + i] = view.getFloat32(at + 4 * i, true);
    }
  }
  return out;
}

async function getSession(model = "six", index = 0) {
  const key = model + ":" + index;
  if (session && sessionKey === key) return session;
  if (session && session.release) await session.release().catch(() => {});   // one network in memory at a time
  session = null; sessionKey = null;
  const m = await getMeta(model);
  const file = filesOf(m)[index];
  const hit = await cached(file);
  if (!hit) throw new Error("The splitter isn't downloaded yet.");
  progress("load", 0, "Getting the splitter ready…");
  const zip = new Uint8Array(await hit.arrayBuffer());
  const weights = buildWeights(m, zip, file);
  const graph = new Uint8Array(await (await fetch(MODELS[model] + ".onnx")).arrayBuffer());
  if (!ort) {
    ort = await import(ORT_URL);
    ort.env.wasm.numThreads = Math.max(1, Math.min(8, (navigator.hardwareConcurrency || 4) - 1));
  }
  const options = { externalData: [{ path: "weights.bin", data: weights }], graphOptimizationLevel: "all" };
  // WebGPU (the graphics chip) is much faster when the browser has it; otherwise the processor.
  const tries = [];
  if (self.navigator.gpu) tries.push(["webgpu"]);
  tries.push(["wasm"]);
  let lastError = null;
  for (const providers of tries) {
    try {
      session = await ort.InferenceSession.create(graph, { ...options, executionProviders: providers });
      session.provider = providers[0];
      sessionKey = key;
      return session;
    } catch (error) {
      lastError = error;
    }
  }
  throw lastError;
}

// --- One segment through the network ---

async function runSegment(sess, m, spectro, left, right) {
  const L = m.segment_samples, le = m.frames, bins = m.nfft / 2;
  const mix = new Float32Array(2 * L);
  mix.set(left, 0); mix.set(right, L);
  const mag = new Float32Array(4 * bins * le);
  const channels = [spectro.spec(left, le), spectro.spec(right, le)];
  channels.forEach((z, c) => {
    mag.set(z.re, (2 * c) * bins * le);
    mag.set(z.im, (2 * c + 1) * bins * le);
  });
  const feeds = {
    mix: new ort.Tensor("float32", mix, [1, 2, L]),
    mag: new ort.Tensor("float32", mag, [1, 4, bins, le]),
  };
  const result = await sess.run(feeds);
  const spec = await result.spec.getData(), wave = await result.wave.getData();
  const S = m.sources.length;
  const parts = [];
  for (let s = 0; s < S; s++) {
    const stereo = [];
    for (let c = 0; c < 2; c++) {
      const base = ((s * 4) + 2 * c) * bins * le;
      const re = spec.subarray(base, base + bins * le);
      const im = spec.subarray(base + bins * le, base + 2 * bins * le);
      const x = spectro.ispec(re, im, le, L);
      const t = wave.subarray((s * 2 + c) * L, (s * 2 + c + 1) * L);
      for (let i = 0; i < L; i++) x[i] += t[i];
      stereo.push(x);
    }
    parts.push(stereo);
  }
  return parts;
}

// demucs.apply: overlapping segments (a quarter overlap), blended with a triangle weight. With Best quality each of
// the four networks goes over the stretch in turn and keeps only its own part (the bag's weights are the identity).
async function split({ left, right, from, to, model = "six" }) {
  const m = await getMeta(model);
  const spectro = new Spectro(m.nfft, m.hop);
  const sr = m.samplerate;
  const a = Math.max(0, Math.floor(from * sr)), b = Math.min(left.length, Math.ceil(to * sr));
  const length = b - a;
  // Normalise as demucs.separate does: by the mono mix's mean and spread.
  let mean = 0;
  for (let i = a; i < b; i++) mean += (left[i] + right[i]) / 2;
  mean /= Math.max(1, length);
  let spread = 0;
  for (let i = a; i < b; i++) { const d = (left[i] + right[i]) / 2 - mean; spread += d * d; }
  const std = Math.sqrt(spread / Math.max(1, length - 1)) || 1;
  const L = m.segment_samples, stride = Math.floor(L * 0.75);
  const weight = new Float32Array(L);
  const halfL = Math.floor(L / 2);
  for (let i = 0; i < L; i++) weight[i] = i < halfL ? i + 1 : L - i;
  let maxW = 0;
  for (let i = 0; i < L; i++) maxW = Math.max(maxW, weight[i]);
  for (let i = 0; i < L; i++) weight[i] /= maxW;
  const S = m.sources.length;
  const sums = Array.from({ length: S }, () => new Float32Array(length));
  const total = new Float32Array(length);
  const offsets = [];
  for (let o = 0; o < length; o += stride) offsets.push(o);
  for (const o of offsets) { const n = Math.min(L, length - o); for (let i = 0; i < n; i++) total[o + i] += weight[i]; }
  const files = filesOf(m);
  const passes = m.checkpoints ? files.map((f, k) => ({ index: k, keep: [f.source] })) : [{ index: 0, keep: m.sources.map((_, s) => s) }];
  const steps = passes.length * offsets.length;
  const started = performance.now();
  let step = 0;
  for (const pass of passes) {
    const sess = await getSession(model, pass.index);
    for (let k = 0; k < offsets.length; k++) {
      const o = offsets[k];
      const segL = new Float32Array(L), segR = new Float32Array(L);
      const n = Math.min(L, length - o);
      for (let i = 0; i < n; i++) {
        segL[i] = (left[a + o + i] - mean) / std;
        segR[i] = (right[a + o + i] - mean) / std;
      }
      const parts = await runSegment(sess, m, spectro, segL, segR);
      for (const s of pass.keep) {
        const [pl, pr] = parts[s], dest = sums[s];
        for (let i = 0; i < n; i++) dest[o + i] += weight[i] * (pl[i] + pr[i]) / 2;  // mono, as the desktop plays
      }
      step++;
      const done = step / steps;
      const elapsed = (performance.now() - started) / 1000;
      const left_ = elapsed / done - elapsed;
      progress("split", done, `Splitting${model === "best" ? " (best quality)" : ""}: ${Math.round(done * 100)}%` + (step > 1 ? ` (about ${formatTime(left_)} left)` : "") +
        (sess.provider === "webgpu" ? "" : " · using the processor"));
    }
  }
  if (model === "best" && session && session.release) { await session.release().catch(() => {}); session = null; sessionKey = null; }
  const parts = {};
  m.sources.forEach((name, s) => {
    const dest = sums[s];
    for (let i = 0; i < length; i++) dest[i] = (dest[i] / (total[i] || 1)) * std + mean / S;
    parts[name] = dest;
  });
  post({ type: "done", parts, from: a / sr, to: b / sr, model }, Object.values(parts).map((p) => p.buffer));
}

function formatTime(seconds) {
  if (seconds < 60) return Math.max(1, Math.round(seconds)) + " s";
  return Math.round(seconds / 60) + " min";
}

// One job at a time, in order: a split asked for right after "download" waits for the download.
let queue = Promise.resolve();
self.onmessage = (e) => {
  const m = e.data;
  queue = queue.then(async () => {
    try {
      if (m.type === "status") await status(m.model);
      else if (m.type === "download") await download(m.model);
      else if (m.type === "forget") await forget();
      else if (m.type === "split") await split(m);
    } catch (error) {
      post({ type: "error", text: String(error && error.message ? error.message : error) });
    }
  });
};
