// Checks web/js/drums.js against the desktop's drum finder. The audio and answers are made outside the repo by
// drums_desktop.py:  python web/tools/drums_desktop.py <folder> [--real drums.mp3]
// Run:                node web/tools/test_drums.mjs <folder>
import { readFileSync } from "node:fs";
import { join } from "node:path";
import * as d from "../js/drums.js";

const folder = process.argv[2];
if (!folder) {
  console.log("Usage: node web/tools/test_drums.mjs <folder made by drums_desktop.py>");
  process.exit(2);
}
const desk = JSON.parse(readFileSync(join(folder, "drums_desktop.json"), "utf8"));
let passed = 0, failed = 0;

function check(name, ok, detail = "") {
  if (ok) passed++;
  else { failed++; console.log(`FAIL ${name} ${detail}`); }
}

// One to one: the same drum within 5 ms.
function matchHits(got, want) {
  const used = new Set();
  let matched = 0, worst = 0, level = 0;
  const missing = [];
  for (const [t, drum, s] of want) {
    let best = -1;
    got.forEach((h, i) => {
      if (!used.has(i) && h.drum === drum && Math.abs(h.time - t) <= 0.005 && (best < 0 || Math.abs(h.time - t) < Math.abs(got[best].time - t))) best = i;
    });
    if (best < 0) { missing.push([t, drum]); continue; }
    used.add(best);
    matched++;
    worst = Math.max(worst, Math.abs(got[best].time - t));
    level = Math.max(level, Math.abs(got[best].strength - s));
  }
  const extra = got.filter((_h, i) => !used.has(i)).map((h) => [h.time, h.drum]);
  return { matched, missing, extra, worst, level };
}

for (const c of desk.cases) {
  const raw = readFileSync(join(folder, c.audio));
  const samples = new Float32Array(raw.buffer, raw.byteOffset, raw.byteLength / 4);
  const began = performance.now();
  const hits = d.findDrums(samples, 44100, c.beats);
  const ms = performance.now() - began;
  const m = matchHits(hits, c.hits);
  console.log(`${c.name}: ${m.matched} of ${c.hits.length} desktop hits found (JS ${hits.length}), worst ${(m.worst * 1000).toFixed(1)} ms, `
    + `strength within ${m.level.toFixed(3)}, ${(samples.length / 44100).toFixed(1)} s of audio in ${(ms / 1000).toFixed(1)} s`);
  check(`${c.name} hits`, m.missing.length === 0 && m.extra.length === 0,
    `missing ${JSON.stringify(m.missing.slice(0, 8))} extra ${JSON.stringify(m.extra.slice(0, 8))}`);
  if (!c.placed) continue;
  // Placing and notation, on the desktop's own hits so only those steps are compared.
  const theirs = c.hits.map(([time, drum, strength]) => ({ time, drum, strength }));
  const placed = d.placeDrums(theirs, c.beats, c.bpm);
  check(`${c.name} placeDrums`, JSON.stringify({ triplets: placed.triplets, ticks: placed.ticks }) === JSON.stringify(c.placed),
    JSON.stringify(placed.ticks.slice(0, 4)));
  const part = d.placeDrums(theirs, c.beats, c.bpm, { start: 1, end: 4, firstBar: 1, subdivision: 2, swing: false });
  check(`${c.name} placeDrums (part, eighths)`, JSON.stringify({ triplets: part.triplets, ticks: part.ticks }) === JSON.stringify(c.placed_part));
  check(`${c.name} toTextGrid`, d.toTextGrid(theirs, c.beats) === c.grid);
  check(`${c.name} toMidiNotes`, JSON.stringify(d.toMidiNotes(theirs)) === JSON.stringify(c.midi));
}

// Python's round() and the swing rules, by hand.
check("pyRound", [0.5, 1.5, 2.5, -0.5, 2.4, 2.6].map(d.pyRound).join() === "0,2,2,0,2,3");
check("snapBeat swing", d.snapBeat(3.66, 4) === 3.5 && d.snapBeat(3.31, 4) === 3.25 && Math.abs(d.snapBeat(2.34, 2) - (2 + 1 / 3)) < 1e-12);
check("footHihat", JSON.stringify(d.footHihat([[0, "ride"], [1, "ride"], [1, "hihat"], [2, "ride"], [3, "ride"], [3, "hihat"], [3.5, "ride"]], (t) => t, 4))
  === JSON.stringify([[0, "ride"], [1, "ride"], [1, "hihat_foot"], [2, "ride"], [3, "ride"], [3, "hihat_foot"], [3.5, "ride"]]));

console.log(`${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
