// The desktop's three trained note finders, rewritten for the web: Guitar (src/features/guitar_finder.py,
// models/guitar_notes.onnx, trained on GuitarSet), Jazz (src/features/jazz_finder.py, models/jazz_notes.onnx) and
// Horn (test) (the same file's NEW_MODEL, models/jazz_notes2.onnx), both trained on the Weimar Jazz Database.
// Each 12 s piece (with 0.5 s either side) is turned into a CQT picture (cqt.js, librosa's), stacked at six
// harmonics, run through the network and decoded, exactly as the desktop's worker._guitar_chunk does; notes are kept
// only when they start inside the piece, with the loudness of their own samples.
//
// findTrained(samples, finder, ort, modelBase, {onProgress}) -> [[start, end, midi, confidence, loudness, 0, 0]]
//   samples: Float32Array, mono, 22050 Hz (as notes-worker.js gets them); finder: "guitar" | "jazz" | "horn";
//   ort: onnxruntime-web (or onnxruntime-node in the tests); modelBase: the models folder's URL or path, ending "/".
//   Options: onProgress(fraction 0-1) after each 12 s piece; executionProviders (["wasm"], ["cpu"] in Node).
// No DOM: usable in a module worker.

import { cqtPicture, midiToHz } from "./cqt.js";

const RATE = 22050, HOP = 256, FRAMES_PER_SECOND = RATE / HOP;
const CHUNK_SECONDS = 12.0;
const HARMONICS = [0.5, 1, 2, 3, 4, 5];
const SHORTEST_FRAMES = 4;
const OVERTONES = [12, 19, 24], GHOST_START = 0.08;

// guitar_finder.py and jazz_finder.py's constants
const FINDERS = {
  guitar: { model: "guitar_notes.onnx", low: 28, first: 40, last: 88, bins: 268, onset: 0.3, held: 0.3, gap: 6, overtones: false },
  jazz: { model: "jazz_notes.onnx", low: 24, first: 36, last: 91, bins: 288, onset: 0.5, held: 0.3, gap: 0, overtones: true },
  horn: { model: "jazz_notes2.onnx", low: 24, first: 36, last: 91, bins: 288, onset: 0.5, held: 0.3, gap: 0, overtones: true },
};
for (const f of Object.values(FINDERS)) {
  f.notes = f.last - f.first + 1;
  f.width = f.notes * 3;
  f.firstBin = (f.first - f.low) * 3 - 1;
}

export const TRAINED_FINDERS = Object.keys(FINDERS);

const sessions = new Map();
async function session(ort, modelBase, file, providers) {
  const key = modelBase + file;
  if (!sessions.has(key)) sessions.set(key, ort.InferenceSession.create(key, { executionProviders: providers }));
  return sessions.get(key);
}

// _stacked: (1, 6, WIDTH, frames), each channel the picture from a harmonic's bin up, zero-padded below bin 0
export function stacked(picture, frames, bins, f) {
  const out = new Float32Array(HARMONICS.length * f.width * frames);
  HARMONICS.forEach((h, c) => {
    const first = f.firstBin + Math.round(36 * Math.log2(h));
    for (let w = 0; w < f.width; w++) {
      const bin = first + w;
      if (bin < 0 || bin >= bins) continue;
      const row = (c * f.width + w) * frames;
      for (let t = 0; t < frames; t++) out[row + t] = picture[t * bins + bin];
    }
  });
  return out;
}

// _decode: [start s, end s, midi, confidence] from held and onset (NOTES x frames each), sorted as Python's tuples
export function decode(held, onset, frames, f) {
  const notes = [];
  for (let pitch = 0; pitch < f.notes; pitch++) {
    const base = pitch * frames;
    const peaks = [];
    for (let t = 1; t < frames - 1; t++) {
      const v = onset[base + t];
      if (v >= f.onset && v >= onset[base + t - 1] && v > onset[base + t + 1]) peaks.push(t);
    }
    peaks.forEach((frame, number) => {
      // guitar: a repeated note ends a little before the next strum; jazz: where the next starts
      const limit = number + 1 < peaks.length ? peaks[number + 1] - f.gap : frames;
      let end = frame + 1, quiet = 0;
      while (end < limit && quiet < 3) {
        quiet = held[base + end] < f.held ? quiet + 1 : 0;
        end += 1;
      }
      end -= quiet;
      if (end - frame >= SHORTEST_FRAMES) {
        notes.push([frame / FRAMES_PER_SECOND, end / FRAMES_PER_SECOND, pitch + f.first, onset[base + frame]]);
      }
    });
  }
  return notes.sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2] || a[3] - b[3]);
}

// jazz_finder.drop_overtones
export function dropOvertones(notes) {
  const dropped = new Set();
  notes.forEach((note, k) => {
    for (let j = 0; j < notes.length; j++) {
      const other = notes[j], gap = note[2] - other[2];
      if (j === k || !OVERTONES.includes(Math.abs(gap)) || Math.abs(other[0] - note[0]) > GHOST_START) continue;
      const inside = Math.min(note[1], other[1]) - Math.max(note[0], other[0]);
      const lessSure = note[3] < other[3] || (note[3] === other[3] && note[2] < other[2]);
      if (inside >= 0.6 * (note[1] - note[0]) && lessSure) { dropped.add(k); break; }
    }
  });
  return notes.filter((_, k) => !dropped.has(k));
}

// find_notes on one piece of sound (already at 22050): [start, end, midi, confidence] from its start
async function findNotes(sound, f, run) {
  if (sound.length < HOP * 8) return [];
  const { picture, frames, bins } = cqtPicture(sound, midiToHz(f.low), f.bins);
  const { held, onset } = await run(stacked(picture, frames, bins, f), frames);
  const notes = decode(held, onset, frames, f);
  return f.overtones ? dropOvertones(notes) : notes;
}

// Python's round(x, n) (exact ties can't happen at 3 to 5 places with these values)
const roundTo = (x, n) => Number(x.toFixed(n));

export async function findTrained(samples, finder, ort, modelBase, { onProgress, executionProviders = ["wasm"] } = {}) {
  const f = FINDERS[finder];
  if (!f) throw new Error(`No trained finder called ${finder}`);
  const net = await session(ort, modelBase, f.model, executionProviders);
  const run = async (input, frames) => {
    const out = await net.run({ input: new ort.Tensor("float32", input, [1, HARMONICS.length, f.width, frames]) });
    return { held: out.held.data, onset: out.onset.data };
  };
  const chunks = Math.max(1, Math.ceil(samples.length / RATE / CHUNK_SECONDS));
  const found = [];
  for (let index = 0; index < chunks; index++) {
    // worker._guitar_chunk, with the sound already at 22050
    const start = Math.trunc(index * CHUNK_SECONDS * RATE), pad = Math.trunc(0.5 * RATE);
    const end = start + Math.trunc(CHUNK_SECONDS * RATE), first = Math.max(0, start - pad);
    const audio = samples.subarray(first, Math.min(samples.length, end + pad));
    let peak = 0;
    for (let i = 0; i < audio.length; i++) peak = Math.max(peak, Math.abs(audio[i]));
    if (audio.length >= Math.floor(RATE / 10) && peak >= 1e-4) {
      const offset = first / RATE;
      for (const [noteStart, noteEnd, midi, confidence] of await findNotes(audio, f, run)) {
        const begin = noteStart + offset;
        if (start / RATE <= begin && begin < end / RATE) {
          const a = Math.trunc(noteStart * RATE), b = Math.max(a + 1, Math.trunc(noteEnd * RATE));
          const piece = audio.subarray(a, Math.min(audio.length, b));
          let sum = 0;
          for (let i = 0; i < piece.length; i++) sum += piece[i] * piece[i];
          const loudness = piece.length ? Math.sqrt(sum / piece.length) : NaN;
          found.push([roundTo(begin, 4), roundTo(noteEnd + offset, 4), midi, roundTo(confidence, 3), roundTo(loudness, 5), 0, 0]);
        }
      }
    }
    if (onProgress) onProgress((index + 1) / chunks);
  }
  return found;
}
