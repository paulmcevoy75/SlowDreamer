// Checks web/js/leads.js (Take Out the Lead Instruments) against the desktop's own recipe steps.
// 1. SDBuild python: python web/tools/leads_reference.py <ref folder> [hot|horns|both]   (outside the repo)
// 2. node web/tools/test_leads.mjs <ref folder> [hot|horns|both] [steps|full|all]
// "steps": each web step is fed the desktop's own input for that step (so a difference shows where it starts);
// "full": the whole web recipe from the clip, compared with the desktop's finished parts. Differences are given as
// the error's level against the desktop's part (dB; -60 means the error is a thousandth of the sound's power).
import { readFileSync, existsSync } from "node:fs";
import { join } from "node:path";
import * as L from "../js/leads.js";

const [refDir, which = "both", mode = "all"] = process.argv.slice(2);
if (!refDir) {
  console.log("Usage: node web/tools/test_leads.mjs <folder from leads_reference.py> [hot|horns|both] [steps|det|full|all]");
  process.exit(2);
}
let passed = 0, failed = 0;
function check(name, ok, detail = "") {
  if (ok) passed++; else failed++;
  console.log(`${ok ? "PASS" : "FAIL"} ${name} ${detail}`);
}
const read = (path) => { const b = readFileSync(path); return new Float32Array(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength)); };

function errDb(got, want) {
  const n = Math.min(got.length, want.length);
  let e = 0, p = 0;
  for (let i = 0; i < n; i++) { const d = got[i] - want[i]; e += d * d; p += want[i] * want[i]; }
  return { db: 10 * Math.log10((e + 1e-30) / (p + 1e-30)), same: got.length === want.length };
}

// limit: deterministic steps must match closely; the learning steps (NMF from the same random starts, but float64
// sums in JS against float32 BLAS in numpy) are allowed to drift further.
function compare(label, got, want, limit) {
  const { db, same } = errDb(got, want);
  check(label, db < limit && same, `error ${db.toFixed(1)} dB (limit ${limit})${same ? "" : ` LENGTH ${got.length} vs ${want.length}`}`);
  return db;
}

const timed = (label, fn) => {
  const t0 = performance.now();
  const r = fn();
  console.log(`  ${label}: ${((performance.now() - t0) / 1000).toFixed(1)} s`);
  return r;
};

const EXACT = -60, LEARN = -50;
// whole recipes: each learning step starts from the last one's float32 differences, so they add up (about 1% at -40 dB)
const FULL = -35;
const learn = mode !== "det";   // "det": only the steps without learning (quick)

function hotSteps(dir) {
  const s = (name) => read(join(dir, "steps", `${name}.f32`));
  const a = JSON.parse(readFileSync(join(dir, "answers.json"), "utf8")).answers;
  const gs = a.guitar, vs = a.violin;
  const other = s("other");
  compare("hot add (other)", L._test.sum([read(join(dir, "in_other.f32"))]), other, EXACT);
  if (learn) {
  const p1 = timed("ts_spots pass1", () => L.tsSpots(other, [["guitar", L.spots(gs)], ["violin", L.spots(vs)]],
    { COMMON: "rest", BOOST: 30, ROUNDS: 3, FLOOR: 45, POW: 2, TEMPL: 60, CTHR: 0.6, SEMILAM: 0 }));
  for (const c of ["guitar", "violin", "rest"]) compare(`hot ts_spots pass1 ${c}`, p1[c], s(`pass1__${c}`), LEARN);
  }
  const pass1 = { guitar: s("pass1__guitar"), violin: s("pass1__violin"), rest: s("pass1__rest") };
  const r3 = timed("refine R3", () => L.refine(pass1, "rest", [["guitar", 80, 1300], ["violin", 190, 2600]], { ONS: 2, TAKE: 0, KEEP: 0.8 }));
  for (const c of ["guitar", "violin", "rest"]) compare(`hot refine R3 ${c}`, r3[c], s(`pass1_r3__${c}`), EXACT);
  const r3d = { guitar: s("pass1_r3__guitar"), violin: s("pass1_r3__violin"), rest: s("pass1_r3__rest") };
  const rep = timed("repsim", () => L.repsim(r3d, "rest", ["guitar", "violin"], { K: 30, PCT: 75, WIEN: 2, BACK: 75, BGATE: 0.25, BACKHI: 25, BXF: 800 }));
  for (const c of ["guitar", "violin", "rest"]) compare(`hot repsim ${c}`, rep[c], s(`pass1_r3_rep__${c}`), EXACT);
  const t = timed("refine TAKE violin", () => L.refine({ rest: s("pass1_r3_rep__rest"), violin: s("pass1_r3_rep__violin") }, "rest",
    [["violin", 190, 2600]], { ONS: 0, CHLOUD: 0, TAKE: 1, KEEP: 0, SIG: 1.6 }));
  for (const c of ["violin", "rest"]) compare(`hot refine TAKE ${c}`, t[c], s(`pass1_r3_rep_t__${c}`), EXACT);
  const gin = { rest: s("pass1_r3_rep_t_gin__rest"), guitar: s("pass1_r3_rep_t_gin__guitar") };
  const q = timed("refine2 guitar R", () => L.refine(gin, "rest", [["guitar", 80, 1300]],
    { TAKE: 1, KEEP: 0, ONS: 0, CHLOUD: 0, SIG: 1.6, REP: 35, REPCOMB: 0, ONSB: 3 }));
  for (const c of ["guitar", "rest"]) compare(`hot refine2 ${c}`, q[c], s(`pass1_r3_rep_t_q3__${c}`), EXACT);
  const Q = { rest: s("pass1_r3_rep_t_q3__rest"), guitar: s("pass1_r3_rep_t_q3__guitar") };
  const vio = s("pass1_r3_rep_t__violin");
  const vsG = L._test.gateSections(vs);
  const W = L.gate(gin, Q, vio, L._test.gateSections(gs), vsG);
  const W2 = L.gate(gin, Q, vio, L._test.gateSections(gs, L.PICKUP), vsG);
  for (const c of ["rest", "guitar", "violin"]) compare(`hot gate W ${c}`, W[c], s(`W__${c}`), EXACT);
  for (const c of ["rest", "guitar", "violin"]) compare(`hot gate W2 ${c}`, W2[c], s(`W2__${c}`), EXACT);
  compare("hot xmix", L.xmix(s("W__rest"), s("W2__rest"), L.LOW_KEEP), s("W2b"), EXACT);
  if (learn) {
  const vp = timed("ts_spots violin pass 2", () => L.tsSpots(s("W2__rest"), [["rhythm", L.spots(gs, L.SECOND_SPOT)], ["violin", L.spots(vs, L.SECOND_SPOT, 0)]],
    { SEMILAM: 2, UNDER: "rhythm", BOOST: 30, ROUNDS: 2, FLOOR: 18, POW: 2, TEMPL: 80 }));
  for (const c of ["rhythm", "violin"]) compare(`hot ts_spots VP ${c}`, vp[c], s(`VP__${c}`), LEARN);
  }
  compare("hot vgate", L.vgate(s("W2b"), s("VP__rhythm"), vsG), s("backing"), EXACT);
}

function hornSteps(dir) {
  const s = (name) => read(join(dir, "steps", `${name}.f32`));
  const a = JSON.parse(readFileSync(join(dir, "answers.json"), "utf8")).answers;
  const melody = s("melody");
  compare("horns add (melody)", L._test.sum([read(join(dir, "in_other.f32")), read(join(dir, "in_vocals.f32"))]), melody, EXACT);
  const names = a.horns.map((_h, i) => `horn${i + 1}`);
  const inst = [["piano", L.spots(a.piano)], ...names.map((nm, i) => [nm, L.spots(a.horns[i][1])])];
  const lean = Object.fromEntries(names.map((nm) => [nm, 6]));
  const all = ["piano", ...names];
  if (learn) {
  const sp = timed("ts_spots SP", () => L.tsSpots(melody, inst, { SEMILAM: 2, UNDER: "piano", BOOST: 30, ROUNDS: 2, FLOOR: 60, POW: 2, TEMPL: 80, LEAN: lean }));
  for (const c of all) compare(`horns ts_spots ${c}`, sp[c], s(`SP__${c}`), LEARN);
  }
  const ranges = names.map((nm, i) => [nm, ...L.HORNS[a.horns[i][0]]]);
  const load = (folder) => Object.fromEntries(all.map((c) => [c, s(`${folder}__${c}`)]));
  const r3 = timed("refine R3", () => L.refine(load("SP"), "piano", ranges, { ONS: 2, TAKE: 0, KEEP: 0.8 }));
  for (const c of all) compare(`horns refine R3 ${c}`, r3[c], s(`SP_r3__${c}`), EXACT);
  const t = timed("refine TAKE", () => L.refine(load("SP_r3"), "piano", ranges, { ONS: 0, CHLOUD: 0, TAKE: 1, KEEP: 0, SIG: 1.6 }));
  for (const c of all) compare(`horns refine TAKE ${c}`, t[c], s(`SP_r3_t__${c}`), EXACT);
  const w = timed("wien", () => L.wien(load("SP_r3_t"), "piano", names, 4));
  for (const c of all) compare(`horns wien ${c}`, w[c], s(`SP_w4__${c}`), EXACT);
}

function full(kind, dir) {
  const info = JSON.parse(readFileSync(join(dir, "answers.json"), "utf8"));
  const a = info.answers;
  const t0 = performance.now();
  let last = "";
  const onProgress = (f, label) => { if (label !== last) { last = label; console.log(`  ${(f * 100).toFixed(0)}% ${label} (${((performance.now() - t0) / 1000).toFixed(0)} s)`); } };
  let out;
  if (kind === "hot") out = L.hotClub({ other: read(join(dir, "in_other.f32")) }, { guitar: a.guitar, violin: a.violin }, { onProgress, length: info.length });
  else out = L.horns({ other: read(join(dir, "in_other.f32")), vocals: read(join(dir, "in_vocals.f32")) }, { piano: a.piano, horns: a.horns }, { onProgress, length: info.length });
  const secs = (performance.now() - t0) / 1000;
  console.log(`  ${kind}: web ${secs.toFixed(0)} s for ${(info.length / 44100).toFixed(1)} s of sound; desktop ${info.total_seconds.toFixed(0)} s (lossless files)`);
  check(`${kind} parts named like the desktop`, JSON.stringify(Object.keys(out).sort()) === JSON.stringify([...info.results].sort()), Object.keys(out).join(", "));
  for (const key of info.results) {
    if (!out[key]) continue;
    compare(`${kind} full ${key} (${L.partLabel(key)}${L.BACKING_PARTS.has(key) ? ", backing" : ""})`, out[key], read(join(dir, `${key}.f32`)), FULL);
  }
}

// small pure checks
check("spots: middle of the longest", JSON.stringify(L.spots([[0, 15]])) === "[[2,11]]", JSON.stringify(L.spots([[0, 15]])));
check("spots: short ones joined", JSON.stringify(L.spots([[18, 100], [175, 196]])) === "[[24,70]]", JSON.stringify(L.spots([[18, 100], [175, 196]])));
check("parseSections", JSON.stringify(L.parseSections("0:18-1:40, 2:55-3:16")) === "[[18,100],[175,196]]");
check("hornKey", L.hornKey([["Tenor sax", 1], ["Tenor sax", 1]], 1) === "lead_tenor_sax_2" && L.hornKey([["Trumpet", 1]], 0) === "lead_trumpet");
check("partLabel", L.partLabel("lead_tenor_sax_2") === "Tenor sax 2" && L.partLabel("lead_rhythm") === "Rhythm guitars");
console.log(`SIMD kernels: ${L.usingSimd() ? "yes" : "no (plain JavaScript)"}`);
{
  const r = new L.Pcg64();
  const v = [r.random(), r.random()];
  check("numpy default_rng(1).random()", v[0] === 0.5118216247002567 && v[1] === 0.9504636963259353, v.join(", "));
}

for (const kind of which === "both" ? ["hot", "horns"] : [which]) {
  const dir = join(refDir, kind);
  if (!existsSync(join(dir, "answers.json"))) { console.log(`(no ${kind} reference in ${dir})`); continue; }
  console.log(`== ${kind}`);
  if (mode !== "full") (kind === "hot" ? hotSteps : hornSteps)(dir);
  if (mode !== "steps" && mode !== "det") full(kind, dir);
}
console.log(`${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
