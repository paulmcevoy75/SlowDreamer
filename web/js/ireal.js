// iReal Pro charts, as the desktop's (src/features/ireal.py): read them, line them up with the bars found in a
// recording, and give their chords.
//
// iReal Pro shares charts as "irealb://" links (a playlist exported as an HTML page holds one link per playlist). Each
// song is "title=composer=...=style=key=...=music=...", the music scrambled in 50-character blocks; unscrambled, it is a
// row of cells: chords, bar lines | [ ] { } Z, endings N1 N2, time signatures T44, section marks *A, comments <...>, and
// x (the bar before again), r (the two bars before again), n (no chord), p (the chord before goes on).
//
// songsIn(text) -> [Song]; song.chorus() -> one time through the form as bars [[chord, ...], ...];
// match(chart, found, barTimes) -> [first bar, semitones, fit, clear]; place(...) -> [[seconds, label]] for the staff.

export const NAMES_FLAT = ["C", "D♭", "D", "E♭", "E", "F", "G♭", "G", "A♭", "A", "B♭", "B"];
export const NAMES_SHARP = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"];
export const MAJOR_NAMES = ["C", "D♭", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"];
export const MINOR_NAMES = ["C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "G♯", "A", "B♭", "B"];
const NATURAL = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };
const CHORD_SOURCE = String.raw`([A-GW][b#]?)((?:sus|alt|add|[+\-^\dhob#])*)(\*[^*]*\*)?(\/[A-G][b#]?)?`;
const CHORD_AT = new RegExp(CHORD_SOURCE, "y");
const CHORD_WHOLE = new RegExp(`^(?:${CHORD_SOURCE})$`);
const MUSIC_START = "1r34LbKcu7";

const mod = (a, n) => ((a % n) + n) % n;

function obfusc50(block) {
  const out = block.split("");
  for (let i = 0; i < 5; i++) { out[49 - i] = block[i]; out[i] = block[49 - i]; }
  for (let i = 10; i < 24; i++) { out[49 - i] = block[i]; out[i] = block[49 - i]; }
  return out.join("");
}

// The music field as written: the published iReal Pro format (blocks of 50 swapped end for end).
export function unscramble(music) {
  if (music.startsWith(MUSIC_START)) music = music.slice(MUSIC_START.length);
  let out = "";
  while (music.length > 51) {
    out += obfusc50(music.slice(0, 50));
    music = music.slice(50);
  }
  out += music;
  return out.replaceAll("Kcl", "| x").replaceAll("LZ", " |").replaceAll("XyQ", "   ");
}

// As Python's urllib.parse.unquote: %XX runs read as UTF-8, anything broken left as it is or replaced.
export function unquote(text) {
  return text.replace(/(?:%[0-9A-Fa-f]{2})+/g, (run) => {
    const bytes = new Uint8Array(run.length / 3);
    for (let i = 0; i < bytes.length; i++) bytes[i] = parseInt(run.slice(3 * i + 1, 3 * i + 3), 16);
    return new TextDecoder("utf-8").decode(bytes);
  });
}

// As Python's urllib.parse.quote(text, safe=""): only letters, digits and _.-~ stay as they are.
export function quote(text) {
  return encodeURIComponent(text).replace(/[!'()*]/g, (c) => "%" + c.charCodeAt(0).toString(16).toUpperCase());
}

export class Song {
  constructor(title, fields = {}) {
    this.title = title;
    this.composer = fields.composer || "";
    this.style = fields.style || "";
    this.key = fields.key || "";
    this.music = fields.music || "";   // unscrambled
    this.raw = fields.raw || "";   // the song's part of the link, to keep with a track
    this.bars = fields.bars || [];   // as written: [{chords: [...], start, end, ending}]
  }

  // One time through the form, repeats and first/second endings played out: [[chord symbol, ...], ...]; an empty
  // bar holds the chord before.
  chorus() {
    const bars = this.bars.length ? this.bars : parseBars(this.music);
    const out = [], passes = new Map(), done = new Set();
    let i = 0, start = 0;
    while (i < bars.length) {
      const bar = bars[i];
      if (bar.start) start = i;
      if (bar.ending && bar.ending !== (passes.has(start) ? passes.get(start) : 1)) { i += 1; continue; }
      out.push([...bar.chords]);
      if (bar.end && !done.has(i)) {
        done.add(i);
        passes.set(start, (passes.has(start) ? passes.get(start) : 1) + 1);
        i = start;
        continue;
      }
      i += 1;
    }
    let held = null;
    for (const chords of out) {   // empty bars and "p" hold the chord before
      const filled = [];
      for (const chord of chords.length ? chords : [null]) {
        held = chord && chord !== "p" ? chord : held;
        filled.push(held);
      }
      chords.splice(0, chords.length, ...filled.filter((c) => c));
    }
    return out;
  }
}

// The key signature (sharps positive) of a chart key such as "Bb" or "C-" (minor), moved by semitones; null if the
// chart names no key.
export function keySignature(key, semitones = 0) {
  const m = /^([A-G])([b#]?)(-?)$/.exec(key || "");
  if (!m) return null;
  const tonic = NATURAL[m[1]] + { b: -1, "#": 1, "": 0 }[m[2]];
  const major = mod(tonic + semitones + (m[3] ? 3 : 0), 12);   // a minor key: its relative major's signature
  return mod(7 * major + 5, 12) - 5;   // -5 (D♭) to 6 (F♯): as lead sheets name them
}

// [tonic 0-11, minor] of a chart key such as "Bb" or "D-"; [null, false] if the chart names no key.
export function keyTonic(key) {
  const m = /^([A-G])([b#]?)(-?)$/.exec(key || "");
  if (!m) return [null, false];
  return [mod(NATURAL[m[1]] + { b: -1, "#": 1, "": 0 }[m[2]], 12), Boolean(m[3])];
}

// Every iReal Pro song in a page, a link or plain text.
export function songsIn(text) {
  const songs = [];
  // A title may begin with an apostrophe ('S Wonderful), so only a double quote, < > or a space ends a link.
  for (const [link] of text.matchAll(/irealb(?:ook)?:\/\/[^"<>\s]+/g)) {
    const body = unquote(link.slice(link.indexOf("://") + 3));
    for (const part of body.split("===")) {
      const fields = part.split("=");
      if (fields.length < 3 || !fields[0].trim()) continue;
      const at = fields.findIndex((f) => f.startsWith(MUSIC_START));
      if (at < 0) continue;
      // Kept encoded as in a link (titles have spaces), so "irealb://" + raw reads back as this song.
      const song = new Song(fields[0].trim(), { composer: fields.length > 1 ? fields[1].trim() : "", raw: quote(part) });
      const known = fields.slice(2).filter((f, k) => f && k + 2 !== at);
      song.style = known.find((f) => /[a-z]/.test(f) && !CHORD_WHOLE.test(f)) || "";
      song.key = fields.slice(2).find((f) => /^[A-G][b#]?-?$/.test(f || "")) || "";
      song.music = unscramble(fields[at]);
      song.bars = parseBars(song.music);
      songs.push(song);
    }
  }
  return songs;
}

// The music as bars: each {chords: [...], start: repeat starts here, end: repeat ends here, ending: n}.
export function parseBars(music) {
  music = music.replace(/<[^>]*>/g, " ");   // comments
  music = music.replace(/\([^)]*\)/g, " ");   // alternate chords
  const bars = [];
  let current = { chords: [], start: false, end: false, ending: 0 }, ending = 0, i = 0;
  const close = (end = false) => {
    current.end = current.end || end;
    if (current.chords.length || current.end || current.start) {
      current.ending = ending;
      bars.push(current);
    }
    current = { chords: [], start: false, end: false, ending: 0 };
  };
  while (i < music.length) {
    const c = music[i];
    if ("|]Z".includes(c)) {
      close();
      i += 1;
    } else if (c === "[") {
      close();
      i += 1;
    } else if (c === "{") {
      close();
      current.start = true;
      i += 1;
    } else if (c === "}") {
      close(true);
      ending = 0;
      i += 1;
    } else if (c === "N" && i + 1 < music.length && /[0-9]/.test(music[i + 1])) {
      ending = Number(music[i + 1]);
      i += 2;
    } else if (c === "T" && /^[0-9]+$/.test(music.slice(i + 1, i + 3))) {
      i += 3;
    } else if (c === "*" && i + 1 < music.length) {
      i += 2;   // a section mark: *A
    } else if (c === "x") {
      current.chords = bars.length ? [...bars[bars.length - 1].chords] : [];
      i += 1;
    } else if (c === "r") {
      if (bars.length >= 2) {
        for (const prev of [bars[bars.length - 2], bars[bars.length - 1]]) {
          bars.push({ chords: [...prev.chords], start: false, end: false, ending });
        }
      }
      i += 1;
    } else if (c === "n") {
      current.chords.push("N.C.");
      i += 1;
    } else if (c === "p") {
      current.chords.push("p");
      i += 1;
    } else {
      CHORD_AT.lastIndex = i;
      const m = CHORD_AT.exec(music);
      if (m && m[0]) {
        if (!m[1].startsWith("W")) current.chords.push(m[0].split("*")[0]);
        i = CHORD_AT.lastIndex;
      } else {
        i += 1;   // spaces, commas, S Q U f Y l s and other marks
      }
    }
  }
  close();
  return bars.filter((b) => b.chords.length || b.end);
}

// ----- chords: names, notes, likeness -----
function rootOf(text) {
  let pc = NATURAL[text[0]];
  for (const sign of text.slice(1)) pc += { b: -1, "#": 1, "♭": -1, "♯": 1 }[sign] || 0;
  return mod(pc, 12);
}

const notesCache = new Map();
// [root, Set of pitch classes] of an iReal or app chord symbol; null for no chord.
export function chordNotes(symbol) {
  if (notesCache.has(symbol)) return notesCache.get(symbol);
  const result = chordNotesOf(symbol);
  if (notesCache.size > 4096) notesCache.clear();
  notesCache.set(symbol, result);
  return result;
}

function chordNotesOf(symbol) {
  symbol = symbol.replaceAll("♭", "b").replaceAll("♯", "#").replaceAll("maj", "^").replaceAll("ø", "h");
  const m = /^([A-G][b#]?)(.*?)(?:\/([A-G][b#]?))?$/.exec(symbol);
  if (!m) return null;
  const root = rootOf(m[1]);
  let quality = m[2], steps;
  if (quality.startsWith("m") && !quality.startsWith("m7b5")) quality = "-" + quality.slice(1);
  if (quality.includes("h") || symbol.includes("m7b5")) steps = [0, 3, 6, 10];
  else if (quality.includes("o") || quality.includes("dim")) steps = [0, 3, 6, 9];
  else if (quality.startsWith("-")) {
    steps = quality.includes("^") ? [0, 3, 7, 11] : /7|9|11|13/.test(quality) ? [0, 3, 7, 10] : quality.includes("6") ? [0, 3, 7, 9] : [0, 3, 7];
  } else if (quality.includes("sus")) steps = /7|9|13/.test(quality) ? [0, 5, 7, 10] : [0, 5, 7];
  else if (quality.includes("+")) steps = quality.includes("7") ? [0, 4, 8, 10] : [0, 4, 8];
  else if (quality.includes("^")) steps = [0, 4, 7, 11];
  else if (/7|9|11|13|alt/.test(quality)) steps = [0, 4, 7, 10];
  else if (quality.includes("6")) steps = [0, 4, 7, 9];
  else steps = [0, 4, 7];
  return [root, new Set(steps.map((s) => (root + s) % 12))];
}

const likenessCache = new Map();
// 0 to 1.5: the notes two chords share, and more when their roots agree.
export function likeness(a, b) {
  if (!a || !b) return 0.0;
  const key = a + "\u0000" + b;
  let value = likenessCache.get(key);
  if (value === undefined) {
    const na = chordNotes(a), nb = chordNotes(b);
    if (!na || !nb) value = 0.0;
    else {
      let both = 0;
      for (const pc of na[1]) if (nb[1].has(pc)) both += 1;
      value = both / (na[1].size + nb[1].size - both) + (na[0] === nb[0] ? 0.5 : 0.0);
    }
    if (likenessCache.size > 65536) likenessCache.clear();
    likenessCache.set(key, value);
  }
  return value;
}

// An iReal chord moved by some semitones and written as the score writes chords (B♭m7, F♯7, E♭maj7, Bm7♭5).
export function transpose(symbol, semitones, flats = true) {
  const m = /^([A-G][b#]?)(.*?)(?:\/([A-G][b#]?))?$/.exec(symbol);
  if (!m || symbol === "N.C.") return symbol;
  const names = flats ? NAMES_FLAT : NAMES_SHARP;
  const root = names[mod(rootOf(m[1]) + semitones, 12)];
  let quality = m[2].replaceAll("-", "m").replaceAll("^", "maj").replaceAll("h7", "m7b5").replaceAll("h", "m7b5")
    .replaceAll("o", "dim").replaceAll("b", "♭").replaceAll("#", "♯");
  if (quality === "maj") quality = "maj7";
  const bass = m[3] ? "/" + names[mod(rootOf(m[3]) + semitones, 12)] : "";
  return root + quality + bass;
}

// ----- lining a chart up with a recording -----
// The chord found at the start of each bar (the latest one at or before it). found: [[seconds, label], ...].
export function foundPerBar(found, barTimes) {
  const out = [];
  let k = -1;
  for (const t of barTimes) {
    while (k + 1 < found.length && found[k + 1][0] <= t + 0.05) k += 1;
    out.push(k >= 0 ? found[k][1] : null);
  }
  return out;
}

// Exact float sum, as Python's math.fsum (Shewchuk's partials, rounded once).
export function fsum(values) {
  const partials = [];
  for (let x of values) {
    let i = 0;
    for (let y of partials) {
      if (Math.abs(x) < Math.abs(y)) [x, y] = [y, x];
      const hi = x + y, lo = y - (hi - x);
      if (lo) partials[i++] = lo;
      x = hi;
    }
    partials.length = i;
    partials.push(x);
  }
  let n = partials.length, hi = 0, lo = 0;
  if (n > 0) {
    hi = partials[--n];
    while (n > 0) {
      const x = hi, y = partials[--n];
      hi = x + y;
      lo = y - (hi - x);
      if (lo) break;
    }
    if (n > 0 && ((lo < 0 && partials[n - 1] < 0) || (lo > 0 && partials[n - 1] > 0))) {
      const y = lo * 2, x = hi + y;
      if (y === x - hi) hi = x;
    }
  }
  return hi;
}

function pstdev(values) {
  const mean = fsum(values) / values.length;
  return Math.sqrt(fsum(values.map((v) => (v - mean) * (v - mean))) / values.length);
}

// Where one time through the chart (chart: bars of chords, repeated chorus after chorus) best lines up with the chords
// found: [index of the bar where the chart starts, semitones to move it, how well it fits 0-1, clear].
//
// Bars before the start are an intro. Each pair of chords is scored by the notes they share, and a place's score adds
// up how much better than chance each bar from the start on fits. All 12 keys are tried, the chart's own winning
// unless another fits clearly better (3%). clear: the best place stands out from the rest (z >= 3) and agrees at least
// 45%. Starts are tried up to two choruses in (at least 96 bars); a first chorus that fits much worse than the rest is
// taken as intro too. steadyFrom: the bar where the beat steps in; a start within two bars of it wins at 80%.
export function match(chart, found, barTimes, latestStart = null, steadyFrom = null) {
  if (!chart.length || !barTimes.length) return [0, 0, 0.0, false];
  const heard = foundPerBar(found, barTimes);
  const form = chart.length, n = barTimes.length;
  const known = [];
  for (let j = 0; j < n; j++) if (heard[j]) known.push(j);
  if (!known.length) return [0, 0, 0.0, false];
  // How like each chart bar (in each key) each bar heard is.
  const table = [];
  for (let t = 0; t < 12; t++) {
    const firsts = chart.map((bar) => (bar.length ? transpose(bar[0], t) : null));
    table.push(firsts.map((chord) => heard.map((h) => (h && chord ? likeness(chord, h) : 0.0))));
  }
  let chance = 0;
  for (let t = 0; t < 12; t++) for (let p = 0; p < form; p++) for (const j of known) chance += table[t][p][j];
  chance /= 12 * form * known.length;
  if (latestStart === null || latestStart === undefined) latestStart = Math.max(96, 2 * form);
  const row = (t, first, j) => table[t][mod(j - first, form)][j];
  let best = [-1e9, 0, 0, 0.0];
  const allScores = [], gains = new Map();
  const last = Math.min(latestStart, Math.max(1, n - Math.floor(form / 2)));
  for (let t = 0; t < 12; t++) {
    for (let first = 0; first < last; first++) {
      let gain = 0;
      for (const j of known) if (j >= first) gain += row(t, first, j) - chance;
      if (t) gain -= 0.03 * Math.abs(gain);   // keep the chart's own key unless another fits clearly better
      allScores.push(gain);
      gains.set(t * 100000 + first, gain);
      if (gain > best[0]) {
        let sum = 0, count = 0;
        for (const j of known) if (j >= first) { sum += row(t, first, j); count += 1; }
        best = [gain, first, t, sum / Math.max(1, count) / 1.5];
      }
    }
  }
  // A chart lined up from bar 0 and one chorus later sit the same way, so the earlier can win by luck: while the
  // first chorus fits less than half as well as what follows, skip it.
  let first = best[1];
  const t = best[2];
  if (steadyFrom !== null && steadyFrom !== undefined && best[0] > 0) {
    let top = null;
    for (let f = steadyFrom - 2; f < steadyFrom + 3; f++) {
      const key = t * 100000 + f;
      if (f < 0 || !gains.has(key)) continue;
      const g = gains.get(key);
      if (top === null || g > top[0] || (g === top[0] && f > top[1])) top = [g, f];
    }
    if (top && top[0] >= 0.8 * best[0]) first = top[1];
  }
  for (;;) {
    const here = [], after = [];
    for (const j of known) {
      if (first <= j && j < first + form) here.push(row(t, first, j) - chance);
      if (j >= first + form) after.push(row(t, first, j) - chance);
    }
    if (after.length < Math.min(form, 16) || !here.length || first + form >= latestStart) break;
    if (here.reduce((a, b) => a + b, 0) / here.length >= 0.5 * after.reduce((a, b) => a + b, 0) / after.length) break;
    first += form;
  }
  if (first !== best[1]) {
    const matched = [];
    for (const j of known) if (j >= first) matched.push(row(t, first, j));
    let gain = 0, sum = 0;
    for (const m of matched) gain += m - chance;
    for (const m of matched) sum += m;
    best = [gain, first, t, sum / Math.max(1, matched.length) / 1.5];
  }
  const spread = allScores.length > 1 ? pstdev(allScores) : 0.0;
  const standout = spread > 1e-9 ? (best[0] - fsum(allScores) / allScores.length) / spread : 0.0;
  const fit = Math.max(0.0, Math.min(1.0, best[3]));
  const clear = standout >= 3.0 && fit >= 0.45 && known.length >= Math.min(form, 16);
  return [best[1], best[2], fit, clear];
}

// The chart started at bar first (the player's pick): [semitones to move it, fit 0-1]. Its own key unless another
// fits clearly better; with no chords found, its own key.
export function keyFrom(chart, found, barTimes, first) {
  if (!chart.length || !barTimes.length) return [0, 0.0];
  const heard = foundPerBar(found, barTimes);
  const form = chart.length;
  const known = [];
  for (let j = 0; j < barTimes.length; j++) if (heard[j] && j >= first) known.push(j);
  if (!known.length) return [0, 0.0];
  let best = null;
  for (let t = 0; t < 12; t++) {
    const firsts = chart.map((bar) => (bar.length ? transpose(bar[0], t) : null));
    const scores = known.map((j) => { const c = firsts[mod(j - first, form)]; return c ? likeness(c, heard[j]) : 0.0; });
    const sum = scores.reduce((a, b) => a + b, 0);
    const total = sum * (t ? 0.97 : 1.0);
    if (best === null || total > best[0]) best = [total, t, sum / scores.length / 1.5];
  }
  return [best[1], Math.max(0.0, Math.min(1.0, best[2]))];
}

// Python's round(x, 3): an exact half (only sixteenths can be) goes to even.
function round3(x) {
  const scaled = x * 1000, floor = Math.floor(scaled);
  if (Number.isInteger(x * 16) && scaled - floor === 0.5) return (floor % 2 === 0 ? floor : floor + 1) / 1000;
  return Number(x.toFixed(3));
}

// [[seconds, chord symbol]]: the chart's chords at the recording's bars from first on, chorus after chorus; a bar
// with two chords gets the second halfway through. A chord the same as the one before isn't repeated.
export function place(chart, barTimes, first, semitones, flats = true, lastBar = null) {
  const out = [];
  let previous = null;
  const end = lastBar === null || lastBar === undefined ? barTimes.length : Math.min(lastBar, barTimes.length);
  for (let j = first; j < end; j++) {
    const bar = chart[mod(j - first, chart.length)];
    const start = barTimes[j];
    const length = j + 1 < barTimes.length ? barTimes[j + 1] - start : j ? barTimes[j] - barTimes[j - 1] : 2.0;
    bar.forEach((chord, k) => {
      const label = transpose(chord, semitones, flats);
      if (label !== previous) {
        out.push([round3(start + length * k / Math.max(1, bar.length)), label]);
        previous = label;
      }
    });
  }
  return out;
}
