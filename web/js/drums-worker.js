// Finding the drums, in its own background thread (drums.js findDrums, the desktop's drums.py).
// Start it as a module worker: new Worker("js/drums-worker.js", {type: "module"}).
//
// Messages in:  {type: "find", samples: Float32Array (mono), rate, beats}
// Messages out: {type: "progress", fraction} | {type: "done", hits: [{time, drum, strength}]} | {type: "error", text}
import { findDrums } from "./drums.js";

const post = (m) => self.postMessage(m);

self.onmessage = (e) => {
  const m = e.data;
  if (m.type !== "find") return;
  try {
    post({ type: "progress", fraction: 0 });
    let last = 0;
    const hits = findDrums(m.samples, m.rate, m.beats || null, {
      onProgress: (fraction) => {
        if (fraction - last >= 0.05 || fraction >= 1) { last = fraction; post({ type: "progress", fraction }); }
      },
    });
    post({ type: "done", hits });
  } catch (error) {
    post({ type: "error", text: String(error && error.message || error) });
  }
};
