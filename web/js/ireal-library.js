// The player's iReal Pro library, as the desktop's (src/features/ireal_library.py): a backup or playlist page is read
// once and kept as a list of charts (in this browser's localStorage), and a track's file name is then matched
// against the titles.

import { songsIn } from "./ireal.js";

export const STORAGE_KEY = "sd:ireal-library";
export const CLOSE_ENOUGH = 0.8;   // how alike a title and a track's name must be to offer the chart
const LITTLE_WORDS = new Set(["the", "a", "an", "of", "and", "in", "on", "to", "for", "my", "is", "at", "with"]);
const SEPARATOR = /\s+-\s+|\s{3,}|_/;   // " - ", a wide gap between two tunes, "_"
const SHORTEST_PART = 4;   // letters: a piece of a name shorter than this ("Ya" of Bye-Ya) is no tune's name on its own
const SHORTEST_HYPHEN_PART = 6;   // letters, or two words: a piece cut at a bare hyphen

// Every chart in a page: [{title, composer, style, key, raw}], in the page's order.
export function index(text) {
  return songsIn(text).map((s) => ({ title: s.title, composer: s.composer, style: s.style, key: s.key, raw: s.raw }));
}

export function save(charts, storage = globalThis.localStorage) {
  storage.setItem(STORAGE_KEY, JSON.stringify(charts));
}

export function load(storage = globalThis.localStorage) {
  try {
    const text = storage && storage.getItem(STORAGE_KEY);
    return text ? JSON.parse(text) : [];
  } catch {
    return [];
  }
}

// The library with new charts added: a chart already there (same title, composer and music) isn't doubled, and a
// newer version of a tune (same title and composer, other music) replaces the old one.
export function merged(old, fresh) {
  const key = (c) => JSON.stringify([c.title, c.composer || ""]);
  const byName = new Map(old.map((c, i) => [key(c), i]));
  const out = [...old];
  for (const chart of fresh) {
    const k = key(chart);
    if (byName.has(k)) out[byName.get(k)] = chart;
    else {
      byName.set(k, out.length);
      out.push(chart);
    }
  }
  return out;
}

export function tuneCount(charts) {
  return new Set(charts.map((c) => cleanTitle(c.title))).size;
}

// A chart's title without its playlist's marks: "DC - Donna Lee - 2" and "ER - Come Rain Or Come Shine (1946)" are
// Donna Lee and Come Rain Or Come Shine.
export function cleanTitle(title) {
  title = title.trim().replace(/^[A-Z]{1,4} - /, "");
  title = title.replace(/\s*\((?:19|20)\d\d\)/g, "");
  title = title.replace(/\s+-\s+\d+$|\s+\d$/g, "");
  return plain(title);
}

// Accents go, not the letter: "Yaô" is "yao", not "ya".
export function plain(text) {
  text = text.normalize("NFKD").replace(/[^\x00-\x7f]/g, "");
  text = text.toLowerCase().replaceAll("&", " and ");
  text = text.replace(/(?<=\w)[.'’](?=\w)/g, "");   // U.M.M.G. -> ummg, don't -> dont
  text = text.replace(/(?<=\w)-(?=\w)/g, "");   // Ko-Ko -> koko
  return text.replace(/[^0-9a-z]+/g, " ").split(/\s+/).filter(Boolean).join(" ");
}

// The ways a track's file name may say the tune: whole, without its track number and (Album Version)-style notes,
// each part between separators, and the pieces of a part cut at a bare hyphen when long enough to be a title.
export function nameVersions(name) {
  const stem = name.replace(/^\s*\d{1,3}(?:[-_. ]+)/, "");
  const bare = stem.replace(/\([^)]*\)|\[[^\]]*\]|\([^)]*$/g, " ");   // (Album Version), even unclosed
  const out = [];
  const add = (text, least) => {
    text = (text || "").replace(/^\s*\d{1,3}\s+/, "");   // "38 Bye-Ya": the track number in a part too
    const p = plain(text);
    if (p && !out.includes(p) && (least === 0 || p.replaceAll(" ", "").length >= least || p.split(" ").length >= 2)) out.push(p);
  };
  add(stem, 0);
  add(bare, 0);
  const parts = [...bare.split(SEPARATOR), ...stem.split(SEPARATOR)];
  for (const part of parts) add(part, SHORTEST_PART);
  for (const part of parts) {
    if (part.includes("-")) for (const piece of part.split("-")) add(piece, SHORTEST_HYPHEN_PART);
  }
  return out;
}

function words(text) {
  const kept = text.split(" ").filter((w) => w && !LITTLE_WORDS.has(w));
  return kept.length ? kept : text.split(" ").filter(Boolean);
}

// ----- Python's difflib.SequenceMatcher(None, a, b), for ratio() and real_quick_ratio() -----
function matchingCount(a, b) {
  const b2j = new Map();
  for (let j = 0; j < b.length; j++) {
    if (!b2j.has(b[j])) b2j.set(b[j], []);
    b2j.get(b[j]).push(j);
  }
  if (b.length >= 200) {   // autojunk: very common letters in a long b are left out
    const most = Math.floor(b.length / 100) + 1;
    for (const [c, js] of [...b2j]) if (js.length > most) b2j.delete(c);
  }
  const longest = (alo, ahi, blo, bhi) => {
    let besti = alo, bestj = blo, bestsize = 0, j2len = new Map();
    for (let i = alo; i < ahi; i++) {
      const next = new Map();
      for (const j of b2j.get(a[i]) || []) {
        if (j < blo) continue;
        if (j >= bhi) break;
        const k = (j2len.get(j - 1) || 0) + 1;
        next.set(j, k);
        if (k > bestsize) { besti = i - k + 1; bestj = j - k + 1; bestsize = k; }
      }
      j2len = next;
    }
    while (besti > alo && bestj > blo && a[besti - 1] === b[bestj - 1]) { besti--; bestj--; bestsize++; }
    while (besti + bestsize < ahi && bestj + bestsize < bhi && a[besti + bestsize] === b[bestj + bestsize]) bestsize++;
    return [besti, bestj, bestsize];
  };
  let total = 0;
  const queue = [[0, a.length, 0, b.length]];
  while (queue.length) {
    const [alo, ahi, blo, bhi] = queue.pop();
    const [i, j, k] = longest(alo, ahi, blo, bhi);
    if (k) {
      total += k;
      if (alo < i && blo < j) queue.push([alo, i, blo, j]);
      if (i + k < ahi && j + k < bhi) queue.push([i + k, ahi, j + k, bhi]);
    }
  }
  return total;
}

// 0-1: how alike a cleaned title and a cleaned name are, by letters and by shared words.
export function likeness(title, name) {
  if (!title || !name) return 0.0;
  if (title === name) return 1.0;
  const a = words(title), b = words(name);
  const sa = new Set(a), sb = new Set(b);
  let common = 0;
  for (const w of sa) if (sb.has(w)) common += 1;
  let byWords = 2 * common / (sa.size + sb.size);
  // The name starts with the whole title ("Bye-Ya Bass Line Play Along Backing Track"): nearly as good as the same.
  if (title.replaceAll(" ", "").length >= 5 && (name + " ").startsWith(title + " ")) byWords = Math.max(byWords, 0.9);
  // ...or the title starts with the whole name, a name long enough to be sure.
  if (name.split(" ").length >= 3 && name.replaceAll(" ", "").length >= 12 && (title + " ").startsWith(name + " ")) byWords = Math.max(byWords, 0.9);
  const x = title.replaceAll(" ", ""), y = name.replaceAll(" ", "");
  const quick = x.length + y.length ? 2 * Math.min(x.length, y.length) / (x.length + y.length) : 1.0;
  // Letter by letter only for names long enough: "ya" is 80% like "yao", which says nothing.
  let letters = byWords < CLOSE_ENOUGH && Math.min(title.length, name.length) >= SHORTEST_PART && quick >= CLOSE_ENOUGH
    ? 2 * matchingCount(x, y) / (x.length + y.length) : 0.0;
  // Several words that differ but look alike ("West End Blues", "Twisted Blues") are other tunes.
  if (a.length >= 2 && b.length >= 2 && letters < 0.9) letters = 0.0;
  return Math.max(byWords, letters);
}

const titleCache = new WeakMap();
// Each chart's cleaned title, worked out once per library.
function titles(charts) {
  let known = titleCache.get(charts);
  if (!known || known.length !== charts.length) {
    known = charts.map((c) => cleanTitle(c.title));
    titleCache.set(charts, known);
  }
  return known;
}

// Compares [score, first, matched, ...] rows as Python compares tuples.
function compare(x, y) {
  for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return x[i] < y[i] ? -1 : 1;
  return 0;
}

// The charts whose title best fits a track called name: [[likeness, chart]], best first, only those close enough; of
// several charts of one tune the plainest title comes first.
export function matches(charts, name, limit = 3) {
  const versions = nameVersions(name);
  const whole = plain(name);
  const scored = new Map(), alike = new Map();
  const names = titles(charts);
  charts.forEach((chart, i) => {
    const title = names[i];
    if (!alike.has(title)) {
      // The best likeness; of two equally good, the one named first in the file name, then the one found in more of it.
      let best = [0.0, 0, 0];
      versions.forEach((v, k) => {
        const row = [likeness(title, v), -Math.max(0, whole.indexOf(v)), v.length];
        if (k === 0 || compare(row, best) > 0) best = row;
      });
      alike.set(title, best);
    }
    const [score, first, matched] = alike.get(title);
    if (score < CLOSE_ENOUGH) return;
    const rank = [score, first, matched, -chart.title.length];
    if (!scored.has(title) || compare(rank, scored.get(title)[0]) > 0) scored.set(title, [rank, chart]);
  });
  const best = [...scored.values()].sort((x, y) => compare(y[0], x[0])).slice(0, limit);
  return best.map(([rank, chart]) => [rank[0], chart]);
}

// Every chart, those most like name first (for choosing by hand).
export function ranked(charts, name) {
  const versions = nameVersions(name);
  const names = titles(charts);
  const alike = new Map();
  for (const title of names) {
    if (!alike.has(title)) alike.set(title, versions.reduce((m, v) => Math.max(m, likeness(title, v)), 0.0));
  }
  return charts.map((c, i) => i).sort((x, y) => alike.get(names[y]) - alike.get(names[x])).map((i) => charts[i]);
}
