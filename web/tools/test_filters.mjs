// Checks web/js/filters.js against the desktop's answers (made by filters_reference.py from src/ui/notes_panel.py and
// src/features/instruments.py, with real cached note dumps that stay out of the repo, plus made-up notes).
// Run: node web/tools/test_filters.mjs [path to filters_ref.json]
// With --make it runs filters_reference.py first (SD_PYTHON, or the SDBuild env's Python).
import { readFileSync, existsSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";
import * as f from "../js/filters.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const sdbuild = `${process.env.LOCALAPPDATA}/SDBuild`;
const where = process.argv.slice(2).find((a) => !a.startsWith("--")) || `${sdbuild}/notation/web_ref/filters_ref.json`;
if (process.argv.includes("--make") || !existsSync(where)) {
  const python = process.env.SD_PYTHON || `${sdbuild}/env/Scripts/python.exe`;
  console.log(execFileSync(python, [path.join(here, "filters_reference.py"), path.resolve(here, "../.."), sdbuild, where],
    { encoding: "utf8", timeout: 600000 }).trim());
}
const desk = JSON.parse(readFileSync(where, "utf8"));
const counts = {};
let failed = 0;

// Numbers within a hair (cents come through sin/cos and the FFT), everything else exactly.
function close(a, b, tol) {
  if (typeof a === "number" && typeof b === "number") return a === b || Math.abs(a - b) <= tol;
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((x, i) => close(x, b[i], tol));
  return JSON.stringify(a) === JSON.stringify(b);
}

function check(group, name, got, want, tol = 1e-9) {
  counts[group] = counts[group] || [0, 0];
  counts[group][1]++;
  if (close(got, want, tol)) counts[group][0]++;
  else {
    failed++;
    if (failed <= 15) console.log(`FAIL ${group} ${name}\n  got  ${JSON.stringify(got).slice(0, 500)}\n  want ${JSON.stringify(want).slice(0, 500)}`);
  }
}

// The desktop's notes as filters.js fills them out (loud, not speech, in tune).
const full = (n) => [n[0], n[1], n[2], n[3], n[4] ?? 1, n[5] ?? 0, n[6] ?? 0, ...(n.length > 7 ? [n[7]] : [])];
const notesOf = {};
for (const [group, items] of Object.entries(desk.sets)) for (const [key, notes] of items) notesOf[`${group}/${key}`] = notes;

// The whole menu: applyFilters on every option set.
for (const [group, key, index, want, reference, reliable] of desk.pipeline) {
  const got = f.applyFilters(notesOf[`${group}/${key}`], desk.options[index]);
  check(`applyFilters ${group}`, `${key} options ${index} (${got.notes.length} vs ${want.length} notes)`,
    [got.notes, got.reference, got.reliable], [want, reference, reliable], 1e-7);
}

// Each piece on its own.
for (const [group, key, fns] of desk.functions) {
  const events = notesOf[`${group}/${key}`].map(full);
  const raw = [...events].sort((a, b) => { for (let i = 0; i < Math.min(a.length, b.length); i++) if (a[i] !== b[i]) return a[i] - b[i]; return a.length - b.length; });
  const got = {
    mergeHeld: f.mergeHeld(events),
    referenceCents: f.referenceCents(events),
    oneNoteAtATime: f.oneNoteAtATime(events),
    oneNoteSpans: f.oneNoteAtATime(events, [[3, 8], [0, 2]]),
    singleLine: f.singleLine(events),
    dropUnlikely: f.dropUnlikely(events, f.BY_NAME["Alto sax"]),
    dropUnlikelyAny: f.dropUnlikely(events, f.ANY_INSTRUMENT),
    inRange: f.inRange(events, f.BY_NAME.Trumpet),
    classicalTidy: f.classicalTidy(events),
    dropSemitoneGhosts: f.dropSemitoneGhosts(events),
    dropSemitoneGhostsChord: () => f.dropSemitoneGhosts(events, 1.0),
    dropOvertones: () => f.dropOvertones(raw),
    filterNotes: f.filterNotes(events, 35, 30, 100, true, 0.05, true),
  };
  for (const [name, want] of Object.entries(fns)) {
    const value = typeof got[name] === "function" ? got[name]() : got[name];
    check(name, `${group}/${key}`, value, want, 1e-7);
  }
}

// measure_cents on made-up tones.
for (const [midi, hz, seconds, harm, bends, want] of desk.cents) {
  const tone = new Float32Array(Math.floor(seconds * 44100));
  for (let i = 0; i < tone.length; i++) {
    const t = i / 44100;
    tone[i] = 0.5 * Math.sin(2 * Math.PI * hz * t) + harm * Math.sin(2 * Math.PI * 2 * hz * t);
  }
  check("measureCents", `${hz} Hz as ${midi}`, f.measureCents(tone, midi, bends), want, 1e-3);
}

// Tuning text, instruments and the menus' lists.
for (const [cents, reliable, manual, want] of desk.tuning) check("tuningText", `${cents}`, f.tuningText(cents, reliable, manual), want);
check("SET_ORDER", "order", f.INSTRUMENTS.map((i) => i.name), desk.sorder.flat());
for (const i of f.INSTRUMENTS) check("ranges", i.name, [i.low, i.high, i.usual, i.semitones, i.fifths], desk.ranges[i.name]);
check("lists", "one note", [...f.ONE_NOTE_AT_A_TIME].sort(), desk.lists.one);
check("lists", "basses", [...f.BASSES].sort(), desk.lists.basses);
check("lists", "octave up", [...f.OCTAVE_UP].sort(), desk.lists.up);
check("lists", "landmarks", Object.fromEntries(Object.entries(f.LANDMARKS).map(([k, v]) => [String(k), v])), desk.landmarks);

// Show true pitch and Python's rounding, by hand.
const mark = (off, o) => f.pitchMark([0, 1, 60, 0.5, 0.1, off], o);
check("pitchMark", "off by default", mark(30, {}), { arrow: null, cents: null, color: null });
check("pitchMark", "arrows", mark(30, { showTruePitch: true }), { arrow: "↑", cents: null, color: null });
check("pitchMark", "all, flat", mark(-22.5, { showTruePitch: true, cents: true, color: true }), { arrow: "↓", cents: "-22", color: f.FLAT_COLOR });
check("pitchMark", "under the line", mark(14.9, { showTruePitch: true, cents: true, color: true }), { arrow: null, cents: null, color: null });
check("pitchMark", "color alone", mark(15, { color: true }), { arrow: null, cents: null, color: f.SHARP_COLOR });
check("pyRound", "halves", [0.5, 1.5, 2.5, -0.5, -1.5, -2.5, 2.4, -2.6].map(f.pyRound), [0, 2, 2, 0, -2, -2, 2, -3]);
check("defaults", "every filter off", ["octaves", "unlikely", "inRange", "speech", "showTruePitch", "color", "cents"].map((k) => f.FILTER_DEFAULTS[k]),
  [false, false, false, false, false, false, false]);
check("defaults", "web notes unchanged", f.applyFilters([[0, 1, 60, 0.5], [2, 3, 62, 0.4]]).notes.map((n) => n.slice(0, 4)), [[0, 1, 60, 0.5], [2, 3, 62, 0.4]]);
const menus = f.menuItems();
for (const item of [...menus.filters, ...menus.tuning]) {
  if (["check", "choice", "number"].includes(item.kind)) check("menuItems", item.key, item.key in f.FILTER_DEFAULTS, true);
}
check("menuItems", "ignore choices", menus.filters[2].choices.length, 86);

for (const [group, [ok, all]] of Object.entries(counts)) console.log(`${ok === all ? "PASS" : "FAIL"} ${group}: ${ok}/${all}`);
console.log(failed ? `${failed} failed` : "all passed");
process.exit(failed ? 1 : 0);
