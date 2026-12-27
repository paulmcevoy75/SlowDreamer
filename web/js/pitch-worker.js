// Following the pitch (Microtonal mode, Speech, Hip hop), in its own background thread: the desktop's
// pitch_line job (YIN, no AI), ported in pitch-line.js.
// Messages in:  {type: "line", key, samples: Float32Array mono, rate}
// Messages out: {type: "progress", key, fraction} | {type: "done", key, result} | {type: "error", key, text}
import * as PL from "./pitch-line.js";

self.onmessage = (e) => {
  const m = e.data;
  if (m.type !== "line") return;
  try {
    const result = PL.pitchLine(m.samples, m.rate, { report: (fraction) => self.postMessage({ type: "progress", key: m.key, trackKey: m.trackKey, fraction }) });
    self.postMessage({ type: "done", key: m.key, trackKey: m.trackKey, result });
  } catch (error) {
    self.postMessage({ type: "error", key: m.key, text: String(error && error.message || error) });
  }
};
