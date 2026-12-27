// Checks web/js/notation.js, rhythm.js and score-export.js against the desktop's answers (made by
// notation_reference.py from src/features/notation.py, rhythm.py and score_export.py, with real note dumps that stay
// out of the repo). Run: node web/tools/test_notation.mjs [path to notation_ref.json]
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";
import * as n from "../js/notation.js";
import * as r from "../js/rhythm.js";
import * as s from "../js/score-export.js";

const where = process.argv[2] || `${process.env.LOCALAPPDATA}/SDBuild/notation/web_ref/notation_ref.json`;
const desk = JSON.parse(readFileSync(where, "utf8"));
const counts = {};
let failed = 0;

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
// Maps and Sets as the reference writes them: sorted pairs and sorted lists.
const pairs = (map) => [...map].sort((a, b) => a[0] - b[0]);
const sorted = (set) => [...set].sort((a, b) => a - b);

function check(group, name, got, want) {
  counts[group] = counts[group] || [0, 0];
  counts[group][1]++;
  if (same(got, want)) counts[group][0]++;
  else {
    failed++;
    if (failed <= 20) console.log(`FAIL ${group} ${name}\n  got  ${JSON.stringify(got).slice(0, 600)}\n  want ${JSON.stringify(want).slice(0, 600)}`);
  }
}

// The first place two texts differ, for a failing MusicXML.
function firstDifference(a, b) {
  let i = 0;
  while (i < a.length && a[i] === b[i]) i++;
  return `at ${i}: got ${JSON.stringify(a.slice(Math.max(0, i - 120), i + 120))}\n  want ${JSON.stringify(b.slice(Math.max(0, i - 120), i + 120))}`;
}

// notation.js
for (const [key, hint, want] of desk.spell) {
  const got = [];
  for (let m = 12; m < 116; m++) got.push(n.spell(m, key, hint));
  check("spell", `key ${key} hint ${hint}`, got, want);
}
for (const [label, want] of desk.chord_hint) {
  const got = [];
  for (let p = -2; p < 14; p++) got.push(n.chordHint(label, p));
  check("chordHint", label, got, want);
}
for (const [[sub, even, swing, triplets, compound], want] of desk.snap_beat) {
  check("snapBeat", `${sub} ${even} ${swing} ${triplets} ${compound}`, desk.snap_positions.map((p) => n.snapBeat(p, sub, even, swing, triplets, compound)), want);
}
for (const [set, withSwing, without] of desk.triplet_beats) {
  check("tripletBeats", JSON.stringify(set), [sorted(n.tripletBeats(set, true)), sorted(n.tripletBeats(set, false))], [withSwing, without]);
}
for (const [set, want] of desk.snap_in_beat) {
  const beats = n.tripletBeats(set);
  check("snapInBeat", JSON.stringify(set), set.flatMap((p) => [n.snapInBeat(p, beats, true), n.snapInBeat(p, beats, false)]), want);
}
for (const [sub, even, want] of desk.smallest_step) check("smallestStep", `${sub} ${even}`, n.smallestStep(sub, even), want);
for (const [key, want] of desk.key_alterations) check("keyAlterations", key, n.keyAlterations(key), want);

// rhythm.js: written values, rests and ties
for (const [[events, lines, end, compound, even], want] of desk.rhythm_spell) {
  check("rhythm spell", JSON.stringify([events.slice(0, 4), lines, end, compound, even]).slice(0, 200), r.spell(events, lines, end, compound, even), want);
}
for (const [[onsets, played, smallest, lines], want] of desk.written_ends) {
  check("writtenEnds", JSON.stringify(onsets.slice(0, 6)), r.writtenEnds(onsets, played, smallest, lines), want);
}
for (const [set, grids, snaps] of desk.beat_grids) {
  // The reference lists every swing/compound pair in order.
  counts.order = counts.order || 0;
  const k = counts.order++ % 4;
  const swing = k < 2, compound = k % 2 === 1;
  check("beatGrids", JSON.stringify(set.slice(0, 4)), pairs(r.beatGrids(set, swing, compound)), grids);
  check("snapTo", JSON.stringify(set.slice(0, 4)), set.flatMap((p) => [1, 2, 3, 4, 6].map((parts) => r.snapTo(p, parts, swing))), snaps);
}
delete counts.order;

// score-export.js: quantized notes, MusicXML, MIDI
const b64 = (bytes) => Buffer.from(bytes).toString("base64");
for (const c of desk.xml) {
  const o = { ...c.options };
  const even = o.even ?? true;
  if (o.spans) o.rules = s.spanRules(o.spans, even);
  delete o.spans;
  const grid = new s.Grid(c.beats, c.bpm, c.origin);
  const q = s.quantize(c.notes, grid, o.subdivision ?? 4, o.firstBar ?? 0, o.perBar ?? 4, even, o.swing ?? true, false, o.compound ?? false, o.rules ?? null);
  check("quantize", c.name, q, c.quantized);
  const xml = s.musicXml(c.notes, grid, o);
  const hash = createHash("sha256").update(xml, "utf8").digest("hex");
  counts.musicXml = counts.musicXml || [0, 0];
  counts.musicXml[1]++;
  if (hash === c.xml_sha256) counts.musicXml[0]++;
  else {
    failed++;
    console.log(`FAIL musicXml ${c.name} (${xml.length} chars, want ${c.xml_length})` + (c.xml ? `\n  ${firstDifference(xml, c.xml)}` : ""));
  }
  const midi = s.quantizedMidi(c.notes, grid, c.bpm, { ...o, velocity: 90 });
  check("quantizedMidi", c.name, b64(midi), c.midi);
  if (c.played_midi) {
    const played = c.notes.map((x) => [x[0], x[1], x[2], x.length > 3 ? x[3] : 0.5]);
    check("playedMidi", c.name, b64(s.playedMidi(played, c.bpm)), c.played_midi);
  }
}

for (const [group, [ok, all]] of Object.entries(counts)) console.log(`${group}: ${ok}/${all}`);
console.log(failed ? `${failed} FAILED` : "ALL PASS");
process.exit(failed ? 1 : 0);
