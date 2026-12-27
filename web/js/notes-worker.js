// Finding the notes, in its own background thread: Spotify's Basic Pitch (Apache 2.0, models/basic_pitch.onnx),
// the note finder the desktop app uses, with the desktop's settings (onset 0.3, frame 0.2, notes from 50 ms,
// the "melodia" pass that picks up held notes without a clear start). The steps after the network are
// basic_pitch/note_creation.py's, rewritten here line for line.
//
// Messages in:  {type: "find", samples: Float32Array (mono, 22050 Hz), finder, speed}
//   finder: "plain" (Basic Pitch on the whole track), "slow" (Listen in slow motion, the desktop's default: each 12 s
//   piece made harmonic and slowed to `speed` first, slow-listen.js), or a trained finder "guitar" | "jazz" | "horn"
//   (trained-finders.js, the desktop's guitar_finder / jazz_finder exactly)
// Messages out: {type: "progress", fraction} | {type: "done", notes: [[start, end, midi, confidence]]}
//               | {type: "error", text}

import { chunks, slowChunk, SLOW_RATE } from "./slow-listen.js";
import { findTrained, TRAINED_FINDERS } from "./trained-finders.js";

const ORT_URL = "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.31.1/dist/ort.webgpu.min.mjs";
const MODEL = "../models/basic_pitch.onnx";

// basic_pitch/constants.py
const RATE = 22050, HOP = 256, FPS = Math.floor(RATE / HOP);   // 86 frames a second
const WINDOW = RATE * 2 - HOP;                                 // 43844 samples
const OVERLAP_FRAMES = 30, OVERLAP = OVERLAP_FRAMES * HOP;     // 7680
const STEP = WINDOW - OVERLAP;
const FRAMES_PER_WINDOW = 172, BINS = 88, MIDI_OFFSET = 21, MAX_FREQ_IDX = 87;
const ANNOT_N_FRAMES = FPS * 2;

// the desktop's settings (src/features/worker.py detect_chunk)
const ONSET = 0.3, FRAME = 0.2, MIN_LEN = Math.round(50 / 1000 * (RATE / HOP)), ENERGY_TOL = 11;

let ort = null, session = null, quiet = false;
let onsetCut = ONSET, frameCut = FRAME;   // Listen deeper lowers them
const post = (m) => self.postMessage(m);

async function load() {
  if (session) return;
  ort = await import(ORT_URL);
  ort.env.wasm.numThreads = Math.max(1, Math.min(4, (self.navigator.hardwareConcurrency || 2) - 1));
  session = await ort.InferenceSession.create(MODEL, { executionProviders: ["wasm"] });
}

// The network's note and onset likelihoods for the whole track: (frames x 88) each.
async function listen(samples) {
  const padded = new Float32Array(OVERLAP / 2 + samples.length);
  padded.set(samples, OVERLAP / 2);
  const starts = [];
  for (let i = 0; i < padded.length; i += STEP) starts.push(i);
  const keep = FRAMES_PER_WINDOW - OVERLAP_FRAMES;              // half the overlap off each end
  const total = Math.floor(samples.length * (FPS / RATE));
  const note = new Float32Array(starts.length * keep * BINS), onset = new Float32Array(starts.length * keep * BINS);
  const BATCH = 4;
  for (let b = 0; b < starts.length; b += BATCH) {
    const count = Math.min(BATCH, starts.length - b);
    const input = new Float32Array(count * WINDOW);
    for (let k = 0; k < count; k++) input.set(padded.subarray(starts[b + k], starts[b + k] + WINDOW), k * WINDOW);
    const out = await session.run({ "serving_default_input_2:0": new ort.Tensor("float32", input, [count, WINDOW, 1]) },
      ["StatefulPartitionedCall:1", "StatefulPartitionedCall:2"]);
    const n = out["StatefulPartitionedCall:1"].data, o = out["StatefulPartitionedCall:2"].data;
    for (let k = 0; k < count; k++) {
      const from = (k * FRAMES_PER_WINDOW + OVERLAP_FRAMES / 2) * BINS, to = from + keep * BINS;
      note.set(n.subarray(from, to), (b + k) * keep * BINS);
      onset.set(o.subarray(from, to), (b + k) * keep * BINS);
    }
    if (!quiet) post({ type: "progress", fraction: Math.min(1, (b + count) / starts.length) * 0.9 });
  }
  return { note: note.subarray(0, total * BINS), onset: onset.subarray(0, total * BINS), frames: total };
}

// get_infered_onsets: extra onsets where a note gets suddenly louder
function inferOnsets(onset, note, frames) {
  let maxOnset = 0, maxDiff = 0;
  const diff = new Float32Array(note.length);
  for (let t = 0; t < frames; t++) for (let f = 0; f < BINS; f++) {
    const at = t * BINS + f, now = note[at];
    const d1 = now - (t >= 1 ? note[at - BINS] : 0), d2 = now - (t >= 2 ? note[at - 2 * BINS] : 0);
    let d = Math.min(d1, d2);
    if (d < 0 || t < 2) d = 0;
    diff[at] = d;
    if (d > maxDiff) maxDiff = d;
    if (onset[at] > maxOnset) maxOnset = onset[at];
  }
  const out = new Float32Array(onset.length);
  const scale = maxDiff > 0 ? maxOnset / maxDiff : 0;
  for (let i = 0; i < out.length; i++) out[i] = Math.max(onset[i], diff[i] * scale);
  return out;
}

// output_to_notes_polyphonic
function notesFrom({ note, onset, frames }) {
  onset = inferOnsets(onset, note, frames);
  const peaks = [];
  for (let t = 1; t < frames - 1; t++) for (let f = 0; f < BINS; f++) {
    const v = onset[t * BINS + f];
    if (v >= onsetCut && v > onset[(t - 1) * BINS + f] && v > onset[(t + 1) * BINS + f]) peaks.push([t, f]);
  }
  // backwards in time, and within a frame from the highest pitch down, as numpy's reversed where()
  peaks.reverse();
  const left = Float32Array.from(note);
  const events = [];
  const clear = (t, f) => {
    left[t * BINS + f] = 0;
    if (f < MAX_FREQ_IDX) left[t * BINS + f + 1] = 0;
    if (f > 0) left[t * BINS + f - 1] = 0;
  };
  const mean = (a, b, f) => { let s = 0; for (let t = a; t < b; t++) s += note[t * BINS + f]; return b > a ? s / (b - a) : 0; };
  for (const [start, f] of peaks) {
    if (start >= frames - 1) continue;
    let i = start + 1, k = 0;
    while (i < frames - 1 && k < ENERGY_TOL) { k = left[i * BINS + f] < frameCut ? k + 1 : 0; i++; }
    i -= k;
    if (i - start <= MIN_LEN) continue;
    for (let t = start; t < i; t++) clear(t, f);
    events.push([start, i, f + MIDI_OFFSET, mean(start, i, f)]);
  }
  // the melodia trick: the loudest energy left, followed both ways, again and again. Energy only ever drops to
  // nothing, so taking the cells in order of their first value is the same as numpy's repeated argmax.
  const cells = [];
  for (let i = 0; i < left.length; i++) if (left[i] > frameCut) cells.push(i);
  cells.sort((a, b) => left[b] - left[a] || a - b);
  for (const cell of cells) {
    if (!(left[cell] > frameCut)) continue;
    const mid = Math.floor(cell / BINS), f = cell % BINS;
    left[cell] = 0;
    let i = mid + 1, k = 0;
    while (i < frames - 1 && k < ENERGY_TOL) { k = left[i * BINS + f] < frameCut ? k + 1 : 0; clear(i, f); i++; }
    const end = i - 1 - k;
    i = mid - 1; k = 0;
    while (i > 0 && k < ENERGY_TOL) { k = left[i * BINS + f] < frameCut ? k + 1 : 0; clear(i, f); i--; }
    const start = i + 1 + k;
    if (end - start <= MIN_LEN) continue;
    events.push([start, end, f + MIDI_OFFSET, mean(start, end, f)]);
  }
  // model_frames_to_time
  const offset = (HOP / RATE) * (ANNOT_N_FRAMES - WINDOW / HOP) + 0.0018;
  const time = (n) => n * HOP / RATE - offset * Math.floor(n / ANNOT_N_FRAMES);
  return events.map(([a, b, midi, c]) => [time(a), time(b), midi, c]).sort((x, y) => x[0] - y[0] || x[2] - y[2]);
}

self.onmessage = async (e) => {
  const m = e.data;
  if (m.type !== "find") return;
  try {
    post({ type: "progress", fraction: 0 });
    await load();
    let notes;
    const finder = m.finder || "plain";
    if (TRAINED_FINDERS.includes(finder)) {
      notes = await findTrained(m.samples, finder, ort, "../models/", { onProgress: (f) => post({ type: "progress", fraction: f }) });
    } else if (finder === "slow") {
      // Listen in slow motion: piece by piece, as the desktop's detect_chunk(slow=speed)
      const pieces = chunks(m.samples.length, RATE);
      notes = [];
      quiet = true;
      try {
        for (let k = 0; k < pieces.length; k++) {
          const piece = slowChunk(m.samples, pieces[k], m.speed || SLOW_RATE, { sampleRate: RATE });
          if (piece) notes.push(...piece.mapBack(notesFrom(await listen(piece.heard))));
          post({ type: "progress", fraction: (k + 1) / pieces.length });
        }
      } finally { quiet = false; }
      notes.sort((x, y) => x[0] - y[0] || x[2] - y[2]);
    } else if (finder === "deeper") {
      // Listen deeper (desktop worker.listen_deeper): the selection at three speeds with lower thresholds (onset 0.2,
      // frame 0.15, cut 0.2); keep what two listenings agree on, or one is sure of (0.5). Times from the selection.
      const pieces = chunks(m.samples.length, RATE), speeds = [1, 0.5, 0.33];
      const found = new Map();   // midi -> [[event, Set of listenings]]
      quiet = true; onsetCut = 0.2; frameCut = 0.15;
      try {
        for (let number = 0; number < speeds.length; number++) {
          for (let k = 0; k < pieces.length; k++) {
            const piece = slowChunk(m.samples, pieces[k], speeds[number], { sampleRate: RATE, cut: 0.2 });
            if (piece) {
              for (const e of piece.mapBack(notesFrom(await listen(piece.heard)))) {
                const event = [Math.round((e[0] + m.start) * 1e4) / 1e4, Math.round((e[1] + m.start) * 1e4) / 1e4, e[2], e[3]];
                if (!found.has(event[2])) found.set(event[2], []);
                const same = found.get(event[2]);
                const match = same.findIndex((o) => Math.abs(o[0][0] - event[0]) < 0.08);
                if (match < 0) same.push([event, new Set([number])]);
                else { same[match][1].add(number); if (event[3] > same[match][0][3]) same[match][0] = event; }
              }
            }
            post({ type: "progress", fraction: (number + (k + 1) / pieces.length) / speeds.length });
          }
        }
      } finally { quiet = false; onsetCut = ONSET; frameCut = FRAME; }
      notes = [...found.values()].flat().filter(([e, heard]) => heard.size >= 2 || e[3] >= 0.5).map(([e]) => e)
        .sort((x, y) => x[0] - y[0] || x[1] - y[1] || x[2] - y[2]);
    } else {
      notes = notesFrom(await listen(m.samples));
    }
    post({ type: "progress", fraction: 1 });
    post({ type: "done", notes });
  } catch (error) {
    post({ type: "error", text: String(error && error.message || error) });
  }
};
