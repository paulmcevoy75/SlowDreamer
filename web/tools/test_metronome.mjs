// Checks web/js/metronome.js against the desktop's numbers (metronome_desktop.json, made by metronome_desktop.py from
// src/ui/metronome_window.py and src/features/tempo_trainer.py). Run: node web/tools/test_metronome.mjs
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import * as m from "../js/metronome.js";

const desk = JSON.parse(readFileSync(fileURLToPath(new URL("./metronome_desktop.json", import.meta.url)), "utf8"));
let passed = 0, failed = 0;

// Same shape and numbers (to `tol`), keys in any order.
function same(a, b, tol = 1e-9) {
  if (typeof a === "number" && typeof b === "number") return Math.abs(a - b) <= tol * Math.max(1, Math.abs(b));
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((v, i) => same(v, b[i], tol));
  if (a && b && typeof a === "object" && typeof b === "object") {
    const ka = Object.keys(a).sort(), kb = Object.keys(b).sort();
    return same(ka, kb) && ka.every((k) => same(a[k], b[k], tol));
  }
  return a === b;
}

function check(name, got, want, tol) {
  if (same(got, want, tol)) passed++;
  else {
    failed++;
    console.log(`FAIL ${name}\n  got  ${JSON.stringify(got).slice(0, 400)}\n  want ${JSON.stringify(want).slice(0, 400)}`);
  }
}

// swing timing
for (const [f, sub, sw, want] of desk.swung) check(`swung(${f}, ${sub}, ${sw})`, m.swung(f, sub, sw), want);

// which beats sound
for (const [only, want] of Object.entries(desk.beat_sounds)) check(`beatSounds ${only}`, [...Array(7).keys()].map((k) => m.beatSounds({ only }, k)), want);

// the saved state, cleaned
for (const [input, want] of desk.clean_state) check(`cleanState ${JSON.stringify(input)}`, m.cleanState(input), want);

// the hits for each beat
for (const [input, k, bar, want] of desk.hits) {
  const got = m.hitsForBeat(m.cleanState(input), k, bar).map(({ at, layers, j }) =>
    [at, layers.map((key) => (key.includes(":") ? [key.split(":")[0], +key.split(":")[1]] : key)), j]);
  check(`hitsForBeat beat ${k} bar ${bar} ${JSON.stringify(input)}`, got, want);
}

// the trainer's plans, summaries and explanations
for (const [config, base, n, d, want, sum, text] of desk.plans) {
  const c = m.cleanConfig(config), p = m.plan(c, base, n, d);
  check(`plan ${JSON.stringify(config)} at ${base} ${n}/${d}`, p, want);
  check(`summary ${JSON.stringify(config)}`, m.summary(c, p), sum);
  check(`explain ${JSON.stringify(config)}`, m.explain(c), text);
}

// a run, repeat by repeat
for (const [config, want] of desk.runs) {
  const run = new m.Run(m.cleanConfig(config), 100, 4, 4), got = [];
  for (let i = 0; i < 40; i++) {
    run.advance(2.4);
    const ok = run.repeatDone();
    got.push([ok, m.pyRound(run.tempo() * 1e6) / 1e6, run.marked, run.index, run.status()]);
    run.marked = false;
    if (!ok) break;
  }
  check(`Run ${JSON.stringify(config)}`, got, want, 1e-6);
}

for (const [v, want] of desk.fmt) check(`fmt(${v})`, m.fmt(v), want);

// the sounds: the same samples (noise sounds only the same length, as numpy's random numbers aren't copied)
for (const [key, [length, points, total]] of Object.entries(desk.sounds)) {
  const a = m.soundFor(key);
  if (points === undefined) { check(`sound ${key} length`, a.length, length); continue; }
  const idx = [0, 1, 50, 200, 777, Math.trunc(a.length / 2), a.length - 1];
  check(`sound ${key}`, [a.length, idx.map((i) => a[i]), a.reduce((s, v) => s + Math.abs(v), 0)], [length, points, total], 1e-4);
}

// the engine on a stand-in audio clock: when each hit is heard, with swing and the trainer, against the desktop's render
class FakeContext {
  constructor() { this.currentTime = 0; this.sampleRate = m.RATE; this.state = "running"; this.destination = {}; this.started = []; }
  createGain() { return { gain: { value: 1 }, connect: (x) => x }; }
  createWaveShaper() { return { connect: (x) => x }; }
  createBuffer(_c, length) { const data = new Float32Array(length); return { getChannelData: () => data }; }
  createBufferSource() { const ctx = this; return { connect() {}, start(t) { ctx.started.push(t); }, stop() {} }; }
}
for (const [input, want, doneAt] of desk.renders) {
  const ctx = new FakeContext(), engine = new m.MetronomeEngine(m.cleanState(input), () => ctx);
  const s = engine.state;
  if (s.trainer.on) engine.trainer = new m.Run({ ...s.trainer }, s.bpm, s.n, s.d);
  engine.start();
  clearInterval(engine.timer);  // driven by hand below
  for (let t = 0; t <= 12; t += 0.025) { ctx.currentTime = t; engine.schedule(); }
  const got = engine.heard.slice(0, want.length);
  check(`engine timing ${JSON.stringify(input)}`, got, want, 2e-4);
  check(`engine stops at the target ${JSON.stringify(input)}`, engine.doneAt, doneAt, 2e-4);
  engine.stop();
}

console.log(`${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
