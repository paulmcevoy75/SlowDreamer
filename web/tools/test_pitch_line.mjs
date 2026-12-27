// Checks web/js/pitch-line.js (Microtonal mode's pitch line) against the desktop's src/features/pitch_line.py and the
// arithmetic of src/ui/pitch_view.py, as written by pitch_line_reference.py.
// 1. python web/tools/pitch_line_reference.py <ref folder>      (SDBuild's Python; folder outside the repo)
// 2. node web/tools/test_pitch_line.mjs [<ref folder>]          (default %LOCALAPPDATA%/SDBuild/notation/web_ref/pitch)
// With --make it runs step 1 first.
//
// The line itself (YIN) is compared number by number; everything after it (notes, syllables, band, MusicXML) runs on
// the desktop's own line from the JSON, so each step is checked on exactly the same input, and once more end to end
// on the web's own line.
import { readFileSync, existsSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";
import * as pl from "../js/pitch-line.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const sdbuild = `${process.env.LOCALAPPDATA}/SDBuild`;
const where = process.argv.slice(2).find((a) => !a.startsWith("--")) || `${sdbuild}/notation/web_ref/pitch`;
if (process.argv.includes("--make") || !existsSync(path.join(where, "pitch_ref.json"))) {
  const python = process.env.SD_PYTHON || `${sdbuild}/env/Scripts/python.exe`;
  console.log(execFileSync(python, [path.join(here, "pitch_line_reference.py"), where], { encoding: "utf8", timeout: 600000 }).trim());
}
const desk = JSON.parse(readFileSync(path.join(where, "pitch_ref.json"), "utf8"));
const counts = {};
let failed = 0;
const notes = [];

function close(a, b, tol) {
  if (a === null || b === null || a === undefined || b === undefined) return (a ?? null) === (b ?? null) ||
    (typeof a === "number" && Number.isNaN(a) && b === null) || (typeof b === "number" && Number.isNaN(b) && a === null);
  if (typeof a === "number" && typeof b === "number") return a === b || Math.abs(a - b) <= tol;
  if ((Array.isArray(a) || ArrayBuffer.isView(a)) && (Array.isArray(b) || ArrayBuffer.isView(b)))
    return a.length === b.length && Array.from(a).every((x, i) => close(x, b[i], tol));
  if (typeof a === "object" && typeof b === "object") {
    const keys = Object.keys(b);
    return keys.length === Object.keys(a).length && keys.every((k) => close(a[k], b[k], tol));
  }
  return a === b;
}

function check(group, name, got, want, tol = 0) {
  counts[group] = counts[group] || [0, 0];
  counts[group][1]++;
  if (close(got, want, tol)) counts[group][0]++;
  else {
    failed++;
    if (failed <= 20) {
      let g = JSON.stringify(got), w = JSON.stringify(want), at = 0;
      while (at < g.length && g[at] === w[at]) at++;  // show where they part
      at = Math.max(0, at - 150);
      console.log(`FAIL ${group} ${name}\n  got  ${g.slice(at, at + 400)}\n  want ${w.slice(at, at + 400)}`);
    }
  }
}

// Element by element: how many are exactly equal, and the largest difference.
function compareArrays(group, name, got, want, tol) {
  let exact = 0, worst = 0, nanMismatch = 0;
  for (let i = 0; i < want.length; i++) {
    const g = got[i], w = want[i];
    const gNone = g === null || Number.isNaN(g), wNone = w === null || (typeof w === "number" && Number.isNaN(w));
    if (gNone || wNone) { if (gNone === wNone) exact++; else nanMismatch++; continue; }
    if (g === w) exact++;
    else worst = Math.max(worst, Math.abs(g - w));
  }
  const ok = got.length === want.length && nanMismatch === 0 && worst <= tol;
  counts[group] = counts[group] || [0, 0];
  counts[group][1]++;
  if (ok) counts[group][0]++;
  else failed++;
  const line = `${ok ? "ok  " : "FAIL"} ${group} ${name}: ${exact}/${want.length} exact, largest difference ${worst.toExponential(2)}` +
    (nanMismatch ? `, ${nanMismatch} with a pitch on one side only` : "") + (got.length !== want.length ? `, length ${got.length} vs ${want.length}` : "");
  notes.push(line);
}

const read = (name) => { const b = readFileSync(path.join(where, `${name}.f32`)); return new Float32Array(b.buffer, b.byteOffset, b.byteLength / 4); };

for (const [name, ref] of Object.entries(desk.cases)) {
  const samples = read(name);
  check("samples", name, samples.length, ref.length);
  const started = Date.now();
  const raw = pl.trackPitch(samples, pl.SAMPLE_RATE);
  const seconds = (Date.now() - started) / 1000;
  check("trackPitch count", name, raw.midi.length, ref.raw.count);
  compareArrays("trackPitch midi", name, raw.midi, ref.raw.midi, 1e-4);
  compareArrays("trackPitch clarity", name, raw.clarity, ref.raw.clarity, 1e-5);
  compareArrays("trackPitch level", name, raw.level, ref.raw.level, 1e-4);
  const file = pl.pitchLine(samples, pl.SAMPLE_RATE);
  check("pitchLine hop", name, file.hop, ref.file.hop);
  compareArrays("pitchLine midi", name, file.midi, ref.file.midi, 0.0011);
  compareArrays("pitchLine clarity", name, file.clarity, ref.file.clarity, 0.011);
  compareArrays("pitchLine level", name, file.level, ref.file.level, 0.11);
  check("pitchLine onsets", name, file.onsets, ref.file.onsets);
  notes.push(`     ${name}: ${(samples.length / pl.SAMPLE_RATE).toFixed(1)} s of sound, line in ${seconds.toFixed(2)} s`);

  // Everything downstream on the desktop's own line.
  const line = ref.file;
  const midi32 = Float32Array.from(line.midi, (m) => (m === null ? NaN : m));
  const times = Float64Array.from(midi32, (_, i) => i * line.hop);
  const shift = pl.writtenShift(midi32);
  check("writtenShift", name, shift, ref.shift);
  for (const [key, want] of Object.entries(ref.layout)) {
    const [clef, transpose] = key.split(" ");
    check("layoutRange", `${name} ${key}`, pl.layoutRange(midi32, { shift, transpose: Number(transpose), clef }), want);
  }
  for (const [key, want] of Object.entries(ref.notes)) {
    const [step, speech] = key.split(" ");
    check("viewNotes", `${name} step ${step} speech ${speech} (${want.length} notes)`,
      pl.viewNotes(line, { step: Number(step), speech: speech === "1" }), want);
  }
  for (const [hold, want] of Object.entries(ref.quarter))
    check("quarterToneNotes", `${name} hold ${hold} (${want.length} notes)`, pl.quarterToneNotes(times, midi32, { hold: Number(hold) }), want);
  check("syllableNotes", `${name} with onsets (${ref.syllables.length})`,
    pl.syllableNotes(times, midi32, line.level, { onsets: line.onsets }), ref.syllables, 1e-12);
  check("syllableNotes", `${name} without onsets (${ref.syllables_plain.length})`,
    pl.syllableNotes(times, midi32, line.level), ref.syllables_plain, 1e-12);
  check("speechNotes", `${name} (${ref.speech.length})`, pl.speechNotes(times, midi32, line.level, line.onsets), ref.speech);
  for (const [style, want] of Object.entries(ref.xml)) {
    const got = style === "speech 0.4"
      ? pl.pitchXml(ref.notes["0.5 1"], name, 0.4, null, "stein")
      : pl.pitchXml(ref.notes[`${style === "plain" || style === "cents" ? "1.0" : "0.5"} 0`], `${name} & <test>`, 0.5, null, style);
    check("pitchXml", `${name} ${style}`, got, want);
  }
  const lay = ref.layout["both 0"];
  const band = pl.bandRuns(Float32Array.from(midi32, (m) => m - shift), line.hop, lay.low, lay.high);
  check("bandRuns count", name, band.length, ref.band.length);
  ref.band.forEach((want, i) => check("bandRuns", `${name} run ${i}`, band[i] && { ...band[i], pitch: Array.from(band[i].pitch), thick: Array.from(band[i].thick) }, want, 1e-12));

  // End to end on the web's own line.
  for (const [key, want] of Object.entries(ref.notes)) {
    const [step, speech] = key.split(" ");
    const got = pl.viewNotes(file, { step: Number(step), speech: speech === "1" });
    const same = JSON.stringify(got) === JSON.stringify(want);
    notes.push(`     end to end ${name} step ${step} speech ${speech}: ${same ? "identical" : `${got.length} vs ${want.length} notes, ` +
      `${got.filter((n, i) => JSON.stringify(n) === JSON.stringify(want[i])).length} the same`}`);
  }
}

for (const [p, style, rising, want] of desk.spell) check("spellMicro", `${p} ${style} ${rising}`, pl.spellMicro(p, style, rising), want);
for (const [p, want] of desk.quarter_spell) check("spellQuarter", `${p}`, pl.spellQuarter(p), want);
for (const [a, w, want] of desk.cents) check("centsLabel", `${a} ${w}`, pl.centsLabel(a, w), want);
for (const [m, want] of desk.staff) check("staffPosition", `${m}`, pl.staffPosition(m), want);
for (const [p, t, b, want] of desk.ledgers) check("ledgers", `${p} ${t} ${b}`, pl.ledgers(p, t, b), want);

for (const line of notes) console.log(line);
for (const [group, [ok, all]] of Object.entries(counts)) console.log(`${ok === all ? "PASS" : "FAIL"} ${group}: ${ok}/${all}`);
console.log(failed ? `${failed} FAILED` : "ALL PASSED");
process.exit(failed ? 1 : 0);
