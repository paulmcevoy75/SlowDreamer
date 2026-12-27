// Export in its own thread (render.js), so the page keeps playing while it works.
// In:  {tracks: {name: Float32Array}, gains: {name: gain} (null: the recording as it is), rate, from, to, loops, speed, semitones}
// Out: {type: "progress", fraction} | {type: "done", blob} | {type: "error", text}

import { render, wav } from "./render.js";

self.onmessage = (e) => {
  const m = e.data;
  try {
    const names = m.gains ? Object.keys(m.gains).filter((k) => m.gains[k] && m.tracks[k]) : ["original"];
    const length = m.tracks.original ? m.tracks.original.length : m.tracks[names[0]].length;
    const source = (start, dest) => {
      dest.fill(0);
      for (const name of names) {
        const src = m.tracks[name], g = m.gains ? m.gains[name] : 1;
        const n = Math.min(dest.length, src.length - start);
        for (let i = 0; i < n; i++) dest[i] += src[start + i] * g;
      }
    };
    const out = render(source, length, m.rate, m.from, m.to, m.loops, m.speed, m.semitones,
      (fraction) => self.postMessage({ type: "progress", fraction }));
    self.postMessage({ type: "done", blob: wav(out, m.rate) });
  } catch (error) {
    self.postMessage({ type: "error", text: String(error && error.message || error) });
  }
};
