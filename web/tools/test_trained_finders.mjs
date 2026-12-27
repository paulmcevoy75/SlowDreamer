// Checks web/js/cqt.js and web/js/trained-finders.js against the desktop (trained_finders_reference.py runs the
// desktop's own worker._guitar_chunk and the finders' _picture on the same 22050 Hz sound).
// Run: node web/tools/test_trained_finders.mjs [sound ...]   (default web/_test/clip22.wav and persian22.f32)
//   ORT_NODE: the onnxruntime-node folder (not in the repo: npm install onnxruntime-node somewhere else);
//   SD_PYTHON: the Python with librosa (else the SDBuild env's); --make runs the reference even if its answers exist.
import { readFileSync, existsSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";
import path from "node:path";
import { cqtPicture, midiToHz } from "../js/cqt.js";
import { findTrained } from "../js/trained-finders.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const sdbuild = `${process.env.LOCALAPPDATA}/SDBuild`;
const refDir = `${sdbuild}/trained_ref`;
const ortPath = process.env.ORT_NODE;
if (!ortPath) { console.log("Set ORT_NODE to an onnxruntime-node folder"); process.exit(2); }
const ort = createRequire(pathToFileURL(path.join(ortPath, "package.json")))(ortPath);
const sounds = process.argv.slice(2).filter((a) => !a.startsWith("--"));
if (!sounds.length) sounds.push(path.join(here, "../_test/clip22.wav"), path.join(here, "../_test/persian22.f32"));
const modelBase = path.join(here, "../models") + path.sep;

const f32 = (file) => { const b = readFileSync(file); return new Float32Array(b.buffer, b.byteOffset, b.byteLength / 4); };
const FRAME = 256 / 22050;
let failed = 0;

for (const sound of sounds) {
  const name = path.basename(sound).replace(/\.[^.]+$/, "");
  if (process.argv.includes("--make") || !existsSync(`${refDir}/${name}.json`)) {
    const python = process.env.SD_PYTHON || `${sdbuild}/env/Scripts/python.exe`;
    console.log(execFileSync(python, ["-W", "ignore", path.join(here, "trained_finders_reference.py"), path.resolve(here, "../.."), sound, refDir],
      { encoding: "utf8", timeout: 1200000 }).trim());
  }
  const desk = JSON.parse(readFileSync(`${refDir}/${name}.json`, "utf8"));
  const samples = Float32Array.from(f32(`${refDir}/${name}.samples.f32`));
  console.log(`\n${name}: ${(samples.length / 22050).toFixed(1)} s, ${desk.chunks} pieces`);

  // the CQT pictures, piece by piece
  for (const [kind, low, bins] of [["guitar", 28, 268], ["jazz", 24, 288]]) {
    let worst = 0, sum = 0, count = 0, over = 0, ms = 0;
    for (let index = 0; index < desk.chunks; index++) {
      const start = index * 264600, audio = samples.subarray(Math.max(0, start - 11025), start + 264600 + 11025);
      const t0 = performance.now();
      const { picture, frames } = cqtPicture(audio, midiToHz(low), bins);
      ms += performance.now() - t0;
      const want = f32(`${refDir}/${name}.${kind}.${index}.f32`), [wf, wb] = desk.pictures[kind][index];
      if (wf !== frames || wb !== bins) { failed++; console.log(`FAIL ${kind} piece ${index}: ${frames}x${bins}, desktop ${wf}x${wb}`); continue; }
      for (let i = 0; i < want.length; i++) {
        const d = Math.abs(picture[i] - want[i]);
        worst = Math.max(worst, d); sum += d; count++;
        if (d > 1e-3) over++;
      }
    }
    console.log(`  CQT ${kind}: largest difference ${worst.toExponential(2)}, mean ${(sum / count).toExponential(2)}, ` +
      `${over} of ${count} over 1e-3 (${(ms / desk.chunks).toFixed(0)} ms a piece)`);
    if (worst > 1e-3) failed++;
  }

  // the notes
  for (const finder of ["guitar", "jazz", "horn"]) {
    const t0 = performance.now();
    const got = await findTrained(samples, finder, ort, modelBase, { executionProviders: ["cpu"] });
    const ms = performance.now() - t0;
    const want = desk.notes[finder];
    let exact = 0, frame = 0, loud = 0;
    const left = want.map((n) => n.slice());
    for (const n of got) {
      const same = left.findIndex((w) => w && w[2] === n[2] && w[0] === n[0] && w[1] === n[1]);
      if (same >= 0) {
        exact++;
        if (Math.abs(left[same][3] - n[3]) <= 0.001 && Math.abs(left[same][4] - n[4]) <= 1e-5) loud++;
        left[same] = null; continue;
      }
      const near = left.findIndex((w) => w && w[2] === n[2] && Math.abs(w[0] - n[0]) <= FRAME + 1e-4 && Math.abs(w[1] - n[1]) <= FRAME + 1e-4);
      if (near >= 0) { frame++; left[near] = null; }
    }
    const ok = got.length === want.length && exact === want.length;
    console.log(`  ${finder}: ${got.length} notes (desktop ${want.length}); ${exact} exactly the same ` +
      `(${loud} with confidence and loudness too), ${frame} more within a frame (${(ms / 1000).toFixed(1)} s)`);
    if (!ok) {
      failed++;
      const extra = got.filter((n) => !want.some((w) => w[2] === n[2] && w[0] === n[0] && w[1] === n[1])).slice(0, 5);
      const missed = want.filter((w) => !got.some((n) => w[2] === n[2] && w[0] === n[0] && w[1] === n[1])).slice(0, 5);
      if (extra.length) console.log(`    only here: ${JSON.stringify(extra)}`);
      if (missed.length) console.log(`    only on the desktop: ${JSON.stringify(missed)}`);
    }
  }
}
console.log(failed ? `\n${failed} check(s) differ` : "\nAll the same");
process.exit(failed ? 1 : 0);
