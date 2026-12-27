// Checks web/js/slow-listen.js (slow-motion listening) against the desktop's librosa steps and detect_chunk.
// 1. python web/tools/slow_listen_reference.py <ref folder>          (outside the repo; reads web/_test/clip22.wav)
// 2. node web/tools/test_slow_listen.mjs <ref folder> [<node folder>]
// With <node folder> (a folder outside the repo with `npm install onnxruntime-node`), the notes are found too: the
// web's own notes-worker.js steps run in Node on models/basic_pitch.onnx and are compared with the desktop's notes.
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createRequire } from "node:module";
import * as slow from "../js/slow-listen.js";

const here = dirname(fileURLToPath(import.meta.url));
const [refDir, nodeDir] = process.argv.slice(2);
if (!refDir) {
  console.log("Usage: node web/tools/test_slow_listen.mjs <folder from slow_listen_reference.py> [<folder with onnxruntime-node>]");
  process.exit(2);
}
const read = (name) => { const b = readFileSync(join(refDir, name)); return new Float32Array(b.buffer, b.byteOffset, b.byteLength / 4); };
const info = JSON.parse(readFileSync(join(refDir, "desktop_notes.json"), "utf8"));
let passed = 0, failed = 0;
function check(name, ok, detail = "") {
  if (ok) { passed++; console.log(`PASS ${name} ${detail}`); } else { failed++; console.log(`FAIL ${name} ${detail}`); }
}
function compare(got, want) {
  let worst = 0, peak = 0;
  const n = Math.max(got.length, want.length);
  for (let i = 0; i < n; i++) {
    worst = Math.max(worst, Math.abs((got[i] ?? NaN) - (want[i] ?? NaN)) || (i >= got.length || i >= want.length ? Infinity : 0));
    if (i < want.length) peak = Math.max(peak, Math.abs(want[i]));
  }
  return { worst, peak, same: got.length === want.length };
}
const fmt = (x) => x.toExponential(2);

// --- the signal steps, each fed the same input as librosa ----------------------------------------------------------
const clip = read("clip.f32");
const SPEEDS = { "0.5": 0.5, "0.33": 0.33, third: 1 / 3, "0.25": 0.25 };
for (const nFft of [2048, 1024]) {
  const want = read(`harm_${nFft}.f32`);
  const t0 = Date.now();
  const got = slow.harmonic(clip, info.rate, 1.0, { nFft, hop: nFft / 4 });
  const c = compare(got, want);
  check(`harmonic n_fft ${nFft}`, c.same && c.worst < 1e-5,
    `max abs difference ${fmt(c.worst)} (peak ${c.peak.toFixed(3)}), ${Date.now() - t0} ms`);
  for (const [name, speed] of Object.entries(SPEEDS)) {
    const wantS = read(`stretch_${name}_${nFft}.f32`);
    const t1 = Date.now();
    const gotS = slow.timeStretch(want, speed, { nFft, hop: nFft / 4 });
    const s = compare(gotS, wantS);
    // librosa's float32 phase accumulator is copied (Math.fround), so this agrees to about the last float32 bit
    check(`time_stretch ${name} n_fft ${nFft}`, s.same && s.worst < 1e-5,
      `length ${gotS.length}/${wantS.length}, max abs difference ${fmt(s.worst)} (peak ${s.peak.toFixed(3)}), ${Date.now() - t1} ms`);
  }
}
check("listening speeds", slow.listeningSpeed(0) === 0.5 && slow.listeningSpeed(219.9) === 0.5 && slow.listeningSpeed(220) === 0.33
  && slow.listeningSpeed(299) === 0.33 && slow.listeningSpeed(300) === 0.25);
const plan = slow.chunks(30 * 22050, 22050);
check("chunks", plan.length === 3 && plan[0].first === 0 && plan[1].first === 12 * 22050 - 11025 && plan[1].last === 24 * 22050 + 11025
  && plan[2].last === 30 * 22050, JSON.stringify(plan.map((c) => [c.first, c.start, c.end, c.last])));

// mapBack on made-up notes: times scaled and shifted, the window, the cut and the C6 exception
{
  const fake = new Float32Array(40 * 22050).fill(0.1);
  const c = slow.chunks(fake.length, 22050)[1];       // hears from 11.5 s
  const { mapBack } = slow.slowChunk(fake, c, 0.25, { nFft: 256, hop: 64 });
  const got = mapBack([[2, 3, 60, 0.5], [0, 1, 60, 0.9], [2, 3, 60, 0.29], [2, 3, 84, 0.25], [2, 3, 83, 0.25], [2, 3, 84, 0.19], [50, 51, 60, 0.9]]);
  check("mapBack", JSON.stringify(got) === JSON.stringify([[12, 12.25, 60, 0.5], [12, 12.25, 84, 0.25]]), JSON.stringify(got));
}

// --- the notes (Basic Pitch in Node through the web's own notes-worker.js) ------------------------------------------
if (nodeDir) {
  const require = createRequire(join(nodeDir, "package.json"));
  const ort = require("onnxruntime-node");
  // notes-worker.js keeps its steps inside the module: load a copy (outside the repo) that also hands them out.
  // its own imports ("./slow-listen.js" and so on) point back at the web's js folder
  const jsFolder = pathToFileURL(join(here, "../js/")).href;
  const source = readFileSync(join(here, "../js/notes-worker.js"), "utf8").replace(/from "\.\/([\w-]+\.js)"/g, (_m, f) => `from "${jsFolder}${f}"`)
    + "\nexport const __test = { listen, notesFrom, use: (o, s) => { ort = o; session = s; } };\n";
  mkdirSync(join(nodeDir, "tmp"), { recursive: true });
  const copy = join(nodeDir, "tmp", "notes-worker-copy.mjs");
  writeFileSync(copy, source);
  globalThis.self = { postMessage() {}, navigator: { hardwareConcurrency: 4 } };
  const worker = (await import(pathToFileURL(copy).href)).__test;
  const session = await ort.InferenceSession.create(join(here, "../models/basic_pitch.onnx"));
  worker.use(ort, session);
  const find = async (samples) => worker.notesFrom(await worker.listen(samples));

  // One to one: same pitch, start within `within` seconds.
  const match = (got, want, within = 0.03) => {
    const used = new Set();
    let matched = 0, worst = 0;
    for (const w of want) {
      let best = -1;
      got.forEach((g, i) => {
        if (!used.has(i) && g[2] === w[2] && Math.abs(g[0] - w[0]) <= within && (best < 0 || Math.abs(g[0] - w[0]) < Math.abs(got[best][0] - w[0]))) best = i;
      });
      if (best >= 0) { used.add(best); matched++; worst = Math.max(worst, Math.abs(got[best][0] - w[0])); }
    }
    return `${matched} of ${want.length} desktop notes matched (pitch, start within ${within * 1000} ms; worst ${(worst * 1000).toFixed(1)} ms), ${got.length - matched} extra`;
  };
  // Field by field, in order: the largest difference in start, end, pitch and confidence.
  const fields = (got, want) => {
    // the desktop keeps Basic Pitch's own order (the analysis sorts later), the web sorts: sort both alike
    const order = (a, b) => a[0] - b[0] || a[2] - b[2] || a[1] - b[1] || a[3] - b[3];
    got = [...got].sort(order); want = [...want].sort(order);
    const worst = [0, 0, 0, 0];
    got.forEach((g, i) => g.forEach((v, k) => { worst[k] = Math.max(worst[k], Math.abs(v - (want[i] ? want[i][k] : Infinity))); }));
    return worst;
  };

  // The harness itself: the web's normal-speed notes on the clip, against the desktop's (web/_test/clip22_ref.json).
  const ref = JSON.parse(readFileSync(join(here, "../_test/clip22_ref.json"), "utf8"));
  const plain = (await find(clip)).map(([a, b, m, c]) => [Number(a.toFixed(3)), Number(b.toFixed(3)), m, Number(c.toFixed(3))]);
  check("harness: normal-speed notes as clip22_ref.json", plain.length === ref.length, `${plain.length} vs ${ref.length}; ${match(plain, ref, 0.002)}`);

  const desk = info.desktop.half;
  const chunk = slow.chunks(clip.length, 22050)[0];
  // a. What the desktop's Basic Pitch hears at half speed, heard by the web's notes code and mapped back by mapBack.
  {
    const { mapBack } = slow.slowChunk(clip, chunk, 0.5);
    const got = mapBack(await find(read("desktop_heard_half.f32")));
    const [ds, de, dm, dc] = fields(got, desk);
    check("half speed, desktop's audio, web notes + mapBack", got.length === desk.length && ds < 1e-3 && de < 1e-3 && dm === 0 && dc < 0.002,
      `${got.length} vs ${desk.length}; largest differences: start ${ds.toFixed(4)} s, end ${de.toFixed(4)} s, pitch ${dm}, confidence ${dc.toFixed(4)}`);
  }
  // b. The web's whole pipeline at 22050 Hz (1024/256 frames, the desktop's 2048/512 at 44100), and with 2048/512.
  for (const frames of [null, { nFft: 2048, hop: 512 }]) {
    const t0 = Date.now();
    const prepared = slow.slowChunk(clip, chunk, 0.5, frames || {});
    const desktopHeard = read("desktop_heard_half.f32");
    const d = compare(prepared.heard, desktopHeard);
    const got = prepared.mapBack(await find(prepared.heard));
    const label = frames ? "2048/512" : "1024/256 (default)";
    console.log(`INFO half speed, web pipeline ${label}: heard ${prepared.heard.length} samples vs desktop ${desktopHeard.length}, `
      + `max abs difference from the desktop's heard audio ${fmt(d.worst)}; ${Date.now() - t0} ms`);
    const result = `${got.length} notes vs desktop ${desk.length}; ${match(got, desk, 0.002)}; ${match(got, desk)}`;
    if (frames) console.log(`INFO half speed, web pipeline ${label} (not used): ${result}`);
    else {
      const used = new Set();
      const matched = desk.filter((w) => {
        const i = got.findIndex((g, k) => !used.has(k) && g[2] === w[2] && Math.abs(g[0] - w[0]) <= 0.03);
        if (i >= 0) used.add(i);
        return i >= 0;
      }).length;
      check(`half speed, web pipeline ${label}`, matched >= 0.95 * desk.length && got.length <= 1.05 * desk.length, result);
    }
  }
}
console.log(`${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
