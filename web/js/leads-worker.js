// Module worker for Take Out the Lead Instruments (leads.js). One recipe per message; to stop, terminate the worker
// (every step runs straight through, as the desktop kills its step's process).
//
// in:  { id, recipe: "hotclub" | "horns", parts, answers, length }
//        parts: the split's mono Float32Array parts at 44100 Hz. Hot Club: { other } (plus guitar and piano from a
//        six-part split, added in as the desktop does). Horns: every part but bass and drums ({ other, vocals }).
//        answers: Hot Club { guitar: [[start, end]...], violin: [...] } (seconds); Horns { piano: [...],
//        horns: [[kind from HORNS, [[start, end]...]], ...] } (one or two horns).
//        length: the track's length in samples (the parts are padded or cut to it).
// out: { id, type: "progress", fraction, label }
//      { id, type: "done", parts: { lead_rhythm, lead_guitar, lead_violin } or { lead_piano, lead_trumpet, ... },
//        seconds, simd }  (the page adds lead_bass and lead_drums as the split's own bass and drums)
//      { id, type: "error", message }
import { hotClub, horns, usingSimd } from "./leads.js";

self.onmessage = (event) => {
  const { id, recipe, parts, answers, length } = event.data;
  const began = performance.now();
  const onProgress = (fraction, label) => self.postMessage({ id, type: "progress", fraction, label });
  try {
    const own = { ...parts };
    delete own.bass;
    delete own.drums;
    const out = (recipe === "horns" ? horns : hotClub)(own, answers, { onProgress, length });
    const transfer = Object.values(out).map((a) => a.buffer);
    self.postMessage({ id, type: "done", parts: out, seconds: (performance.now() - began) / 1000, simd: usingSimd() }, transfer);
  } catch (error) {
    self.postMessage({ id, type: "error", message: String(error?.message || error) });
  }
};
