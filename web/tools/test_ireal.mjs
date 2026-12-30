// The web iReal Pro modules against the desktop: runs ireal_reference.py (the desktop's own code) for its answers,
// gives the web modules the same inputs, and checks every answer is the same; then the desktop tests' own checks
// (sdtest t168, t191, t143, t41) on the web's answers.
// Usage: node web/tools/test_ireal.mjs [python] [sdtest folder]   (prints PASS/FAIL lines and "FAILS n")

import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";
import * as ireal from "../js/ireal.js";
import * as lib from "../js/ireal-library.js";
import * as chords from "../js/chords.js";

setTimeout(() => { console.log("TIMED OUT"); process.exit(3); }, 300000).unref();
const here = path.dirname(fileURLToPath(import.meta.url));
const repo = path.resolve(here, "..", "..");
const python = process.argv[2] || path.join(process.env.LOCALAPPDATA || "", "SDBuild/env/Scripts/python.exe");
const samples = process.argv[3] || path.join(process.env.LOCALAPPDATA || "", "SDBuild/sdtest");

let fails = 0;
function ok(condition, text) {
  console.log((condition ? "PASS " : "FAIL ") + text);
  if (!condition) fails += 1;
}
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
// Every item compared; the first few that differ are shown.
function all(name, items, check) {
  const wrong = [];
  for (const item of items) {
    const [good, got, want] = check(item);
    if (!good) wrong.push([got, want]);
  }
  ok(!wrong.length, `${name}: ${items.length - wrong.length} of ${items.length} the same as the desktop`
    + (wrong.length ? "\n    " + wrong.slice(0, 3).map(([g, w]) => `web ${JSON.stringify(g)} desktop ${JSON.stringify(w)}`).join("\n    ") : ""));
}

const ref = JSON.parse(execFileSync(python, [path.join(here, "ireal_reference.py"), repo, samples],
  { encoding: "utf-8", timeout: 240000, maxBuffer: 1 << 28 }));

// ----- charts read -----
for (const [name, text] of Object.entries(ref.texts)) {
  const songs = ireal.songsIn(text);
  const want = ref.songs[name];
  ok(songs.length === want.length, `${name}: ${songs.length} charts (desktop ${want.length})`);
  all(`${name}: title, composer, style, key, music, raw, bars, chorus`, want.map((w, i) => [w, songs[i]]), ([w, s]) => {
    const got = s && { title: s.title, composer: s.composer, style: s.style, key: s.key, music: s.music, raw: s.raw, bars: s.bars, chorus: s.chorus() };
    return [same(got, w), got && got.title, w.title];
  });
  ok(songs.every((s) => same(ireal.songsIn("irealb://" + s.raw).map((x) => x.chorus()), [s.chorus()])), `${name}: "irealb://" + raw reads back as the same song`);
}
all("transpose", ref.transpose, ([c, t, f, want]) => { const got = ireal.transpose(c, t, f); return [got === want, got, want]; });
all("chordNotes", ref.chord_notes, ([c, want]) => {
  const n = ireal.chordNotes(c);
  const got = n ? [n[0], [...n[1]].sort((a, b) => a - b)] : null;
  return [same(got, want), got, want];
});
all("likeness (chords)", ref.likeness, ([a, b, want]) => { const got = ireal.likeness(a, b); return [got === want, got, want]; });
all("keySignature and keyTonic", ref.key_signature, ([k, t, want, tonic]) => {
  const got = [ireal.keySignature(k, t), ireal.keyTonic(k)];
  return [same(got, [want, tonic]), got, [want, tonic]];
});

// ----- lining up -----
let worst = 0;
all("match, keyFrom, place", ref.match, (c) => {
  const got = ireal.match(c.chart, c.found, c.bars, c.latest, c.steady);
  worst = Math.max(worst, Math.abs(got[2] - c.match[2]));
  const keyFrom = ireal.keyFrom(c.chart, c.found, c.bars, got[0]);
  const placed = ireal.place(c.chart, c.bars, got[0], got[1]);
  const sharp = ireal.place(c.chart, c.bars, got[0], got[1], false, Math.floor(c.bars.length / 2));
  const good = same([got[0], got[1], got[3]], [c.match[0], c.match[1], c.match[3]]) && Math.abs(got[2] - c.match[2]) < 1e-12
    && keyFrom[0] === c.key_from[0] && Math.abs(keyFrom[1] - c.key_from[1]) < 1e-12 && same(placed, c.place) && same(sharp, c.place_sharp);
  return [good, [c.name, got, keyFrom], [c.match, c.key_from]];
});
ok(worst < 1e-12, `fit the same to the last digits (largest difference ${worst})`);

// t168's own checks.
const songs = ireal.songsIn(ref.texts["ireal_three.txt"]);
ok(songs.length === 3, `three charts read ${JSON.stringify(songs.map((s) => s.title))}`);
const attya = songs.find((s) => s.title === "All The Things You Are");
const chart = attya.chorus();
ok(chart.length === 36 && ireal.transpose(chart[0][0], 0) === "Fm7" && same(chart[5].map((c) => ireal.transpose(c, 0)), ["Dm7", "G7"]),
  `All The Things You Are: 36 bars, Fm7 first, bar 6 Dm7 G7 (${chart.length} bars)`);
ok(ireal.transpose("Bb^7", 2) === "Cmaj7" && ireal.transpose("Eh7", 0) === "Em7♭5" && ireal.transpose("F-7/Eb", 0) === "Fm7/E♭",
  "chords written as the score writes them, moved to another key");
const byName = (start) => ref.match.find((c) => c.name.startsWith(start));
for (const [name, intro, shift] of [["t168 60%", 8, 2], ["t168 40%", 12, 5], ["t168 30%", 0, 0]]) {
  const c = byName(name);
  const [first, semi, fit, clear] = ireal.match(c.chart, c.found, c.bars);
  ok(clear && first === intro && semi === shift, `${c.name}: lined up (${first}, ${semi}, ${fit.toFixed(2)})`);
}
for (const c of ref.match.filter((c) => c.name.startsWith("t168 another"))) ok(!ireal.match(c.chart, c.found, c.bars)[3], `${c.name}: no clear match`);
{
  const c = byName("t168 intro as long");
  const [first, semi, fit, clear] = ireal.match(c.chart, c.found, c.bars);
  ok(clear && first === 36 && semi === 0, `an intro as long as the tune: starts after it (${first}, ${fit.toFixed(2)})`);
}
for (const seed of [12, 13, 14]) {
  const c = byName(`t168 out-of-time intro seed ${seed} hinted`);
  const hinted = ireal.match(c.chart, c.found, c.bars, null, 6), far = ireal.match(c.chart, c.found, c.bars, null, 20);
  ok(hinted[3] && hinted[0] === 6 && far[0] === 6, `out-of-time intro, beat steps in at bar 7: starts there (${hinted[0]}); a far hint is ignored (${far[0]})`);
}
{
  const bars = byName("t168 60%").bars;
  const placed = ireal.place(chart, bars, 8, 2);
  ok(same(placed[0], [16.0, "Gm7"]) && placed.some(([t]) => Math.abs(t - 16.0 - 5 * 2.0 - 1.0) < 1e-6), "placed from the start bar; two chords in a bar split it");
}

// ----- the library -----
const L = ref.library;
const charts = lib.index(ref.texts["ireal_small.html"]);
ok(same(charts, L.index), `index the same as the desktop (${charts.map((c) => c.title).join(", ")})`);
all("cleanTitle", L.clean, ([t, want]) => { const got = lib.cleanTitle(t); return [got === want, got, want]; });
all("nameVersions", L.versions, ([n, want]) => { const got = lib.nameVersions(n); return [same(got, want), got, want]; });
all("likeness (titles)", L.likeness, ([a, b, want]) => { const got = lib.likeness(a, b); return [got === want, [a, b, got], want]; });
all("matches", L.matches, ([n, want, one]) => {
  const got = [lib.matches(L.big, n).map(([s, c]) => [s, c.title]), lib.matches(L.big, n, 1).map(([s, c]) => [s, c.title])];
  return [same(got, [want, one]), [n, got], [want, one]];
});
all("ranked", L.ranked, ([n, want]) => { const got = lib.ranked(L.big, n).map((c) => c.title); return [same(got, want), [n, got.slice(0, 4)], want.slice(0, 4)]; });
const grown = lib.merged(charts.slice(0, 2), [{ ...charts[1], raw: "changed" }, charts[2]]);
ok(same(grown.map((c) => c.title), L.merged) && grown[1].raw === "changed", "merged: new tunes added, changed ones replaced, nothing doubled");
ok(lib.tuneCount(L.big) === L.tune_count, `tuneCount ${lib.tuneCount(L.big)} (desktop ${L.tune_count})`);
// t191's own checks.
ok(same(charts.map((c) => c.title), ["'S Wonderful", "Blood Count", "Tenor Madness"]), "a title starting with an apostrophe is read");
ok(lib.cleanTitle("DC - Donna Lee - 2") === "donna lee" && lib.cleanTitle("ER - Come Rain Or Come Shine (1946)") === "come rain or come shine",
  "a playlist's marks are left out of titles");
const big = [...charts, ...["Ko-Ko", "Upper Manhattan Medical Group", "Raincheck", "Body And Soul", "Confirmation", "Rain", "Peace"]
  .map((title) => ({ title, composer: "", style: "", key: "", raw: "" }))];
const cases = { "01 Tenor Madness": "Tenor Madness", "Charlie Parker - Koko": "Ko-Ko", "Rain Check": "Raincheck",
  "Coleman Hawkins-Body and Soul": "Body And Soul", "Dexter Gordon - Confirmation": "Confirmation", "Peace (Album Version": "Peace", Matrix: null };
for (const [name, want] of Object.entries(cases)) {
  const got = lib.matches(big, name, 1);
  ok((got.length ? got[0][1].title : null) === want, `${JSON.stringify(name)} -> ${got.length ? got[0][1].title : null}`);
}
const store = new Map();
const storage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)) };
ok(same(lib.load(storage), []), "an empty library at first");
lib.save(charts, storage);
ok(store.has("sd:ireal-library") && same(lib.load(storage), charts) && lib.tuneCount(charts) === 3, "the library is kept under sd:ireal-library");

// ----- chords from notes -----
all("findChords", ref.chords, (c) => {
  const got = chords.findChords(c.notes, c.beats, c.bars, c.key);
  return [same(got, c.found), [c.name, got], c.found];
});
all("noteName", ref.note_name, ([pc, k, want]) => { const got = chords.noteName(pc, k); return [got === want, got, want]; });
all("transposeLabel", ref.transpose_label, ([l, s, k, want]) => { const got = chords.transposeLabel(l, s, k); return [got === want, got, want]; });
all("harmonyXml", ref.harmony_xml, ([l, o, want]) => { const got = chords.harmonyXml(l, o); return [got === want, got, want]; });
{
  const t143 = ref.chords.find((c) => c.name === "t143 bar first");
  const found = chords.findChords(t143.notes, t143.beats, t143.bars);
  const labels = found.map(([, l]) => l), times = found.map(([t]) => Math.round(t * 100) / 100);
  ok(labels[0] === "C" && !times.includes(1.0), "t143: a passing note on beat 3 doesn't make a new chord");
  ok(labels.includes("Dm7") && labels.includes("G7") && times[labels.indexOf("G7")] === 3.0, "t143: a real change on beat 3 is still written");
  const bass = ref.chords.find((c) => c.name === "t143 bass alone");
  const alone = chords.findChords(bass.notes, bass.beats, bass.bars);
  ok(alone.length === 2 && alone[1][0] === 1.0, "t143: a bass alone still follows the bass rules, beat 3 included");
  const t41 = ref.chords.find((c) => c.name === "t41 ii-V-I");
  ok(same(chords.findChords(t41.notes, t41.beats, new Set(t41.bars)).map(([, l]) => l), ["Dm7", "G7", "Cmaj7", "A7", "Dm7"]), "t41: ii-V-I chords named, repeated bar left out");
  const walk = ref.chords.find((c) => c.name === "t41 bass only");
  ok(same(chords.findChords(walk.notes, walk.beats, walk.bars).map(([, l]) => l), ["C", "F"]), "t41: bass-only rules: 4th below keeps the chord, 4th above starts a new one");
}

console.log("FAILS", fails);
process.exit(fails ? 1 : 0);
