// Printed pages: the full score and the notes PDF, as the desktop's ScoreBook (src/ui/full_score.py). Every part's
// staff stacked (grand staff, treble, bass or drums), up to four bars a line, fewer when busy bars need more room,
// on portrait pages that fit both A4 and Letter. The rhythm comes from written.js, as on screen; drums from
// placeDrums in drum notation. No page code here: scorePages() returns SVG pages, printPages() prints them.
//
// scorePages({title, parts: [{name, notes, clefs: "both"|"treble"|"bass"|"drums", hits}], beats, ones, perBar,
//   compound, quantize, chords}) -> [SVGElement], one a page. chords: [[seconds, label]], or true to find them.
// printPages(pages) opens the print dialog (Save as PDF) for just those pages.

import { writeScore } from "./written.js";
import { placeDrums, DRUM_STAFF } from "./drums.js";
import { findChords } from "./chords.js";
import { DIVISIONS, Grid } from "./score-export.js";
import { spell as spellIn, keyAlterations, SHARP, FLAT } from "./notation.js";

const NS = "http://www.w3.org/2000/svg";
const PAGE_W = 1240, PAGE_H = 1648;   // 210 x 279 mm at 150 dots an inch: fits on A4 and on Letter
const MARGIN = 71;                    // 12 mm
const STEP = 7, SP = 2 * STEP;        // a staff step and a staff space on the page (the desktop's STEP)
const FONT = 4 * SP;                  // Bravura is four staff spaces high
const TITLE_H = 110, NUMBER_H = 40;
const BARS_PER_LINE = 4;
const MIN_QUARTER = 2.6 * SP;         // the least room a beat gets, before heads, signs and dots ask for more
const LEFT = MARGIN + 70;             // the system's left line; part names and the brace go in front of it
const RIGHT = PAGE_W - MARGIN;
const CLEF_ROOM = 4.6 * SP, TIME_ROOM = 3.2 * SP;
const LETTERS = "CDEFGAB";

const G_CLEF = "", F_CLEF = "", DRUM_CLEF = "", BRACE = "";
const HEAD = "", HEAD_HALF = "", HEAD_WHOLE = "", HEAD_X = "", DOT = "";
const QUARTER_NOTE = "";
const SIGN = { 1: "", "-1": "", 0: "" };   // sharp, flat, natural
const REST = { whole: "", half: "", quarter: "", eighth: "", "16th": "", "32nd": "" };
const FLAG = { eighth: ["", ""], "16th": ["", ""], "32nd": ["", ""] };   // stem up, down
const SHORT = new Set(["eighth", "16th", "32nd"]);
// Advance widths in staff spaces, from Bravura's metadata, so pages lay out before the font has loaded.
const WIDTH = {
  [HEAD]: 1.18, [HEAD_HALF]: 1.18, [HEAD_WHOLE]: 1.688, [HEAD_X]: 1.16, [DOT]: 0.4,
  [SIGN[1]]: 0.996, [SIGN[-1]]: 0.904, [SIGN[0]]: 0.672,
  [REST.whole]: 1.128, [REST.half]: 1.128, [REST.quarter]: 1.08, [REST.eighth]: 0.988, [REST["16th"]]: 1.28, [REST["32nd"]]: 1.416,
};
const TIME_W = [1.8, 1.04, 1.72, 1.6, 1.8, 1.6, 1.6, 1.6, 1.6, 1.6];
const width = (glyph) => (WIDTH[glyph] ?? 1.18) * SP;
const STEM_W = 0.12 * SP, STEM_LEN = 7;

// Spelling in the chosen key (the desktop's notation.spell), as the staff on screen; `sign` is the note's own
// alteration, KEY_ALT what the key signature gives each letter.
let KEY = 0, KEY_ALT = [0, 0, 0, 0, 0, 0, 0];
function spell(midi) {
  const [pos, acc] = spellIn(midi, KEY);
  const letter = ((pos % 7) + 7) % 7;
  return { pos, sign: acc === null ? KEY_ALT[letter] : acc === SHARP ? 1 : acc === FLAT ? -1 : 0 };   // staff steps from C0
}
const keyHeld = (pos) => KEY_ALT[((pos % 7) + 7) % 7];
const SHARP_SPOTS = [38, 35, 39, 36, 33, 37, 34], FLAT_SPOTS = [34, 37, 33, 36, 32, 35, 31];   // treble; bass 14 lower
const keyRoom = () => (KEY ? Math.abs(KEY) * 1.05 * SP + 0.6 * SP : 0);

let fontReady = null;
// The Bravura font, loaded once into this document.
export function scoreFontReady() {
  if (!fontReady) {
    const face = new FontFace("Bravura", `url(${new URL("../fonts/Bravura.otf", import.meta.url)})`);
    fontReady = face.load().then((f) => { document.fonts.add(f); }).catch(() => {});
  }
  return fontReady;
}

let measurer = null;
function textWidth(text, font) {
  measurer = measurer || document.createElement("canvas").getContext("2d");
  measurer.font = font;
  return measurer.measureText(text).width;
}

const r1 = (v) => Math.round(v * 10) / 10;
const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
function bisectRight(list, x) {
  let lo = 0, hi = list.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (x < list[m]) hi = m; else lo = m + 1; }
  return lo;
}

// SVG markup for one page, kept in layers: lines, filled shapes, music glyphs, words.
class Ink {
  constructor() { this.lines = []; this.fills = []; this.glyphs = []; this.words = []; }
  line(x1, y1, x2, y2, w, dash = "") {
    this.lines.push(`<line x1="${r1(x1)}" y1="${r1(y1)}" x2="${r1(x2)}" y2="${r1(y2)}" stroke-width="${r1(w)}"${dash ? ` stroke-dasharray="${dash}"` : ""}/>`);
  }
  rect(x, y, w, h) { this.fills.push(`<rect x="${r1(x)}" y="${r1(y)}" width="${r1(Math.max(0, w))}" height="${r1(h)}"/>`); }
  path(d) { this.fills.push(`<path d="${d}"/>`); }
  circle(x, y, r, w) { this.lines.push(`<circle cx="${r1(x)}" cy="${r1(y)}" r="${r1(r)}" stroke-width="${r1(w)}"/>`); }
  glyph(text, x, y, size = FONT) { this.glyphs.push(`<text x="${r1(x)}" y="${r1(y)}"${size !== FONT ? ` font-size="${r1(size)}"` : ""}>${text}</text>`); }
  glyphScaled(text, x, y, sx, sy) { this.glyphs.push(`<text transform="translate(${r1(x)} ${r1(y)}) scale(${sx.toFixed(3)} ${sy.toFixed(3)})">${text}</text>`); }
  text(text, x, y, size, { anchor = "start", serif = false, italic = false, bold = false } = {}) {
    const family = serif ? '"Times New Roman",Times,serif' : '"Segoe UI",Arial,Helvetica,sans-serif';
    this.words.push(`<text x="${r1(x)}" y="${r1(y)}" font-size="${size}" font-family='${family}'${anchor !== "start" ? ` text-anchor="${anchor}"` : ""}${italic ? ' font-style="italic"' : ""}${bold ? ' font-weight="bold"' : ""}>${esc(text)}</text>`);
  }
  markup() {
    return `<rect width="${PAGE_W}" height="${PAGE_H}" fill="#fff"/><g stroke="#000" fill="none">${this.lines.join("")}</g>` +
      `<g fill="#000">${this.fills.join("")}</g><g font-family="Bravura" font-size="${FONT}" fill="#000">${this.glyphs.join("")}</g>` +
      `<g fill="#000">${this.words.join("")}</g>`;
  }
}

function makePage(ink, title) {
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("xmlns", NS);
  svg.setAttribute("viewBox", `0 0 ${PAGE_W} ${PAGE_H}`);
  svg.setAttribute("width", "210mm");
  svg.setAttribute("height", "279mm");
  svg.setAttribute("class", "score-page");
  svg.dataset.title = title;
  svg.innerHTML = ink.markup();
  return svg;
}

function messagePage(title, message) {
  const ink = new Ink();
  ink.text(title, PAGE_W / 2, MARGIN + 40, 36, { anchor: "middle", serif: true });
  ink.text(message, PAGE_W / 2, MARGIN + 120, 22, { anchor: "middle" });
  return [makePage(ink, title)];
}

// ----- the written parts -----------------------------------------------------------------------------------------

const restItem = (tick, ticks, name, dots = 0) => ({ tick, ticks, rest: true, name, dots, tuplet: null });

// Rests where a staff has nothing written (before the first piece, after the last), a whole rest for a whole bar.
function fillRests(items, from, to, bars, compound) {
  for (let i = Math.max(0, bisectRight(bars, from) - 1); i + 1 < bars.length && bars[i] < to; i++) {
    const s = Math.max(bars[i], from), e = Math.min(bars[i + 1], to);
    if (e <= s) continue;
    if (s === bars[i] && e === bars[i + 1]) { items.push(restItem(s, e - s, "whole")); continue; }
    for (let t = s; t < e;) {
      const beatEnd = Math.min(e, (Math.floor(t / DIVISIONS) + 1) * DIVISIONS);
      if (t % DIVISIONS === 0 && e - t >= DIVISIONS) { items.push(restItem(t, DIVISIONS, "quarter", compound ? 1 : 0)); t += DIVISIONS; continue; }
      const unit = compound ? 140 : t % 210 === 0 && beatEnd - t >= 210 ? 210 : 105;
      const ticks = Math.min(unit, beatEnd - t);
      items.push(restItem(t, ticks, unit === 105 ? "16th" : "eighth"));
      t += ticks;
    }
  }
}

// A pitched staff from the written pieces: spelled heads, octave marks, accidentals, stems and beams.
function pitchedStaff(pieces, offset, clef) {
  const ref = clef === "treble" ? 30 : 18;
  const items = pieces.map((p) => {
    const item = { tick: p.start, ticks: p.ticks, rest: !p.notes, name: p.name, dots: p.dots || 0, tuplet: p.tuplet, tied: p.tied };
    if (p.notes) {
      item.notes = p.notes;
      item.heads = p.notes.map((n) => ({ midi: n[2] - offset, ...spell(n[2] - offset) })).sort((a, b) => a.pos - b.pos);
    }
    return item;
  });
  for (let i = 0; i + 1 < items.length; i++) if (items[i].tied && items[i + 1].notes === items[i].notes) items[i].next = items[i + 1];
  return { clef, ref, middle: ref + 4, items };
}

// Notes beyond four ledger lines are written an octave nearer, with 8va or 8vb.
function octaves(staff) {
  let previous = null;
  for (const it of staff.items) {
    if (it.rest) continue;
    if (previous && previous.next === it) it.oct = previous.oct;
    else {
      const lo = it.heads[0].pos, hi = it.heads[it.heads.length - 1].pos;
      it.oct = hi > staff.ref + 16 && lo - 7 >= staff.ref - 4 ? 1 : lo < staff.ref - 8 && hi + 7 <= staff.ref + 12 ? -1 : 0;
    }
    if (it.oct) for (const h of it.heads) h.pos -= 7 * it.oct;
    previous = it;
  }
}

// Accidentals hold to the end of the bar; a tied note carries on without one.
function accidentals(staff, bars) {
  let bar = -1, held = new Map(), previous = null;
  for (const it of staff.items) {
    if (it.rest) continue;
    const index = bisectRight(bars, it.tick);
    if (index !== bar) { bar = index; held = new Map(); }
    const continued = previous && previous.next === it;
    for (const h of it.heads) {
      const before = held.has(h.pos) ? held.get(h.pos) : keyHeld(h.pos);
      h.show = !continued && h.sign !== before ? h.sign : null;
      held.set(h.pos, h.sign);
    }
    previous = it;
  }
}

// Stems as on screen: the furthest note from the middle line sets the direction; beams join eighths and shorter
// within a beat, at one height for the group.
function stems(staff) {
  const middle = staff.middle;
  const upFor = (list) => {
    let far = 0;
    for (const p of list) for (const q of [p.heads[0].pos, p.heads[p.heads.length - 1].pos]) if (Math.abs(q - middle) > Math.abs(far)) far = q - middle;
    return far < 0;
  };
  const groups = [];
  let run = [];
  const flush = () => { if (run.length > 1) groups.push(run); run = []; };
  for (const it of staff.items) {
    const short = !it.rest && SHORT.has(it.name);
    if (short && run.length && Math.floor(run[0].tick / DIVISIONS) === Math.floor(it.tick / DIVISIONS)) run.push(it);
    else { flush(); if (short) run.push(it); }
  }
  flush();
  for (const grp of groups) {
    const up = upFor(grp);
    let end = up ? -Infinity : Infinity;
    for (const p of grp) {
      const lo = p.heads[0].pos, hi = p.heads[p.heads.length - 1].pos;
      end = up ? Math.max(end, hi + STEM_LEN, middle) : Math.min(end, lo - STEM_LEN, middle);
    }
    for (const p of grp) Object.assign(p, { up, stemEnd: end, beam: grp });
  }
  for (const it of staff.items) {
    if (it.rest || it.beam) continue;
    const lo = it.heads[0].pos, hi = it.heads[it.heads.length - 1].pos;
    it.up = it.name === "whole" ? true : upFor([it]);
    it.stemEnd = it.up ? Math.max(hi + STEM_LEN, middle) : Math.min(lo - STEM_LEN, middle);
  }
  staff.beams = groups;
  // tuplets: a beat's run of tuplet values, numbered over its beam or with a bracket
  staff.tuplets = [];
  let tup = [];
  for (const it of staff.items) {
    if (it.tuplet && tup.length && Math.floor(tup[0].tick / DIVISIONS) === Math.floor(it.tick / DIVISIONS)) tup.push(it);
    else { if (tup.length) staff.tuplets.push(tup); tup = it.tuplet ? [it] : []; }
  }
  if (tup.length) staff.tuplets.push(tup);
  for (const grp of staff.tuplets) {
    const beam = grp[0].beam;
    grp.onBeam = !!beam && beam.length === grp.length && grp.every((p) => p.beam === beam);
    if (grp.onBeam) beam.tuplet = grp[0].tuplet[0];
  }
}

// Where heads go beside each other (seconds), where accidentals stack, and the room each item needs either side.
function spacing(staff) {
  for (const it of staff.items) {
    if (it.rest) {
      const w = width(REST[it.name] || REST.quarter);
      it.pre = 0;
      it.post = w + (it.dots ? (0.3 + 0.5 * it.dots) * SP : 0) + 0.5 * SP;
      continue;
    }
    const glyph = it.name === "whole" ? HEAD_WHOLE : it.name === "half" ? HEAD_HALF : HEAD;
    const hw = width(glyph);
    it.glyph = glyph; it.hw = hw;
    let side = 0;
    it.heads.forEach((h, i) => {
      side = i > 0 && h.pos - it.heads[i - 1].pos <= 1 && side === 0 ? 1 : 0;
      h.side = side;
    });
    it.displaced = it.heads.some((h) => h.side);
    // accidentals in columns, top down, so close ones don't touch
    const columns = [];
    for (const h of [...it.heads].reverse()) {
      if (h.show === null || h.show === undefined) continue;
      let c = columns.findIndex((col) => col.every((o) => Math.abs(o - h.pos) >= 6));
      if (c < 0) { columns.push([]); c = columns.length - 1; }
      columns[c].push(h.pos);
      h.column = c;
    }
    const columnW = columns.map((_, c) => Math.max(...it.heads.filter((h) => h.column === c && h.show != null).map((h) => width(SIGN[h.show]))));
    let x = -(it.displaced && !it.up ? hw : 0) - 0.2 * SP;
    const columnX = columnW.map((w) => { x -= w; const at = x; x -= 0.15 * SP; return at; });
    for (const h of it.heads) if (h.show != null) h.signX = columnX[h.column];
    it.pre = columns.length ? -x : it.displaced && !it.up ? hw : 0;
    const right = hw * (it.displaced && it.up ? 2 : 1);
    it.dotX = right + 0.3 * SP;
    let post = right + (it.dots ? (0.3 + 0.5 * it.dots) * SP : 0);
    if (!it.beam && FLAG[it.name]) post = Math.max(post, it.up ? hw + 1.1 * SP : 1.3 * SP);
    if (it.next) post += 0.6 * SP;
    it.post = post + 0.5 * SP;
  }
}

// Whole-bar rests, and a bar that is nothing but rests made into one.
function barRests(staff, bars) {
  const out = [];
  let i = 0;
  const items = staff.items;
  while (i < items.length) {
    const b = Math.max(0, bisectRight(bars, items[i].tick) - 1);
    let j = i;
    while (j < items.length && bisectRight(bars, items[j].tick) - 1 === b) j++;
    const inBar = items.slice(i, j);
    if (inBar.every((it) => it.rest) && b + 1 < bars.length && inBar[0].tick === bars[b] &&
        inBar[inBar.length - 1].tick + inBar[inBar.length - 1].ticks === bars[b + 1]) {
      out.push({ ...restItem(bars[b], bars[b + 1] - bars[b], "whole"), barRest: true });
    } else out.push(...inBar);
    i = j;
  }
  staff.items = out;
}

// The drum part: hits placed on the grid (hands stems up, feet down), as the desktop's full score draws them.
function drumStaff(hits, beats, perBar, compound, firstBar) {
  const gaps = beats.slice(1).map((b, i) => b - beats[i]).sort((a, b) => a - b);
  const bpm = 60 / (gaps[gaps.length >> 1] || 0.5);
  const placed = placeDrums(hits, beats, bpm, { perBar, compound, firstBar });
  const shift = placed.origin * DIVISIONS;
  const items = placed.ticks.map(({ tick, voice, drums }) => {
    const heads = drums.map((name) => {
      const [letter, octave, shape] = DRUM_STAFF[name];
      return { pos: LETTERS.indexOf(letter) + 7 * octave, shape, name };
    });
    return { tick: tick + shift, ticks: 0, drum: true, up: voice === 1, heads, rest: false };
  });
  const staff = { clef: "drums", ref: 30, middle: 34, items };
  for (const voice of [true, false]) {
    const byBeat = new Map();
    for (const it of items.filter((x) => x.up === voice)) {
      const beat = Math.floor(it.tick / DIVISIONS);
      if (!byBeat.has(beat)) byBeat.set(beat, []);
      byBeat.get(beat).push(it);
    }
    for (const grp of byBeat.values()) for (const it of grp) it.group = grp;
  }
  for (const it of items) {
    it.flag = it.group.length === 1 && it.tick % DIVISIONS !== 0 && Math.abs(it.tick % DIVISIONS) > 0.05 * DIVISIONS;
    it.pre = 0;
    it.post = width(HEAD) + 0.7 * SP + (it.flag ? 1.1 * SP : 0);
  }
  return staff;
}

// How far a staff's music reaches, in steps above its top line and below its bottom line.
function reach(staff, from, to) {
  if (staff.clef === "drums") return { above: 10, below: 11 };
  const top = staff.ref + 8, bottom = staff.ref;
  let above = 4, below = 4;
  let lo = 0, hi = staff.items.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (staff.items[m].tick < from) lo = m + 1; else hi = m; }
  for (let i = lo; i < staff.items.length && staff.items[i].tick < to; i++) {
    const it = staff.items[i];
    if (it.rest) continue;
    const lo = it.heads[0].pos, hi = it.heads[it.heads.length - 1].pos;
    let t = hi + 1, b = lo - 1;
    if (it.name !== "whole") { if (it.up) t = Math.max(t, it.stemEnd + 2); else b = Math.min(b, it.stemEnd - 2); }
    if (it.tuplet) { if (it.up) t += 3; else b -= 3; t = Math.max(t, top + 4); }
    if (it.oct > 0) t += 4;
    if (it.oct < 0) b -= 4;
    above = Math.max(above, t - top);
    below = Math.max(below, bottom - b);
  }
  return { above: Math.min(above, 24), below: Math.min(below, 24) };
}

// ----- the pages -------------------------------------------------------------------------------------------------

export function scorePages({ title = "Score", parts = [], beats = [], ones = [], perBar = 4, compound = false, quantize = null, chords = null, key = 0 } = {}) {
  KEY = key; KEY_ALT = keyAlterations(key);
  scoreFontReady();
  if (!beats || beats.length < 2 || !ones || !ones.length) return messagePage(title, "The score is written in bars: find the beat first.");
  const options = { compound, perBar, quantize };
  // bar lines in ticks (beats counted from the first found beat), with room for a pickup
  const bars = ones.map((k) => k * DIVISIONS);
  if (ones[0] > 0) bars.unshift((ones[0] - perBar) * DIVISIONS);
  const barLength = () => (bars.length > 1 ? bars[bars.length - 1] - bars[bars.length - 2] : perBar * DIVISIONS);

  // each part's staves, silent parts left out
  const blocks = [];
  const pitched = [];
  for (const part of parts) {
    if (part.clefs === "drums") {
      if (!part.hits || !part.hits.length) continue;
      const staff = drumStaff(part.hits, beats, perBar, compound, ones[0]);
      if (staff.items.length) blocks.push({ name: part.name || "", staves: [staff] });
      continue;
    }
    const notes = part.notes || [];
    if (!notes.length) continue;
    pitched.push(...notes);
    let staves;
    if (part.clefs === "treble" || part.clefs === "bass") {
      // one clef: every note on it (shifted so writeScore puts them all on that staff)
      const offset = part.clefs === "treble" ? 1000 : -1000;
      const written = writeScore(notes.map((n) => [n[0], n[1], n[2] + offset]), beats, ones, options);
      if (!written) continue;
      staves = [pitchedStaff(written[part.clefs], offset, part.clefs)];
    } else {
      const written = writeScore(notes, beats, ones, options);
      if (!written) continue;
      staves = [pitchedStaff(written.treble, 0, "treble"), pitchedStaff(written.bass, 0, "bass")];
    }
    if (staves.some((s) => s.items.some((it) => !it.rest))) blocks.push({ name: part.name || "", staves });
  }
  if (!blocks.length) return messagePage(title, "No notes to show yet.");
  const staves = blocks.flatMap((b) => b.staves);

  // from the bar of the first note to the bar line after the last
  let first = Infinity, last = -Infinity;
  for (const s of staves) for (const it of s.items) if (!it.rest) { first = Math.min(first, it.tick); last = Math.max(last, it.tick + Math.max(it.ticks, 1)); }
  while (bars[0] > first) bars.unshift(bars[0] - (bars.length > 1 ? bars[1] - bars[0] : perBar * DIVISIONS));
  while (bars[bars.length - 1] < last) bars.push(bars[bars.length - 1] + barLength());
  const fb = Math.max(0, bisectRight(bars, first) - 1);
  const lb = Math.max(fb + 1, bars.findIndex((t) => t >= last));
  const start = bars[fb], finish = bars[lb];

  for (const s of staves) {
    s.items = s.items.filter((it) => it.tick >= start && it.tick < finish);
    if (s.clef === "drums") {
      for (let b = fb; b < lb; b++) if (!s.items.some((it) => it.tick >= bars[b] && it.tick < bars[b + 1])) s.items.push({ ...restItem(bars[b], bars[b + 1] - bars[b], "whole"), barRest: true, pre: 0, post: width(REST.whole) + 0.5 * SP });
      s.items.sort((a, b) => a.tick - b.tick);
      continue;
    }
    const begin = s.items.length ? s.items[0].tick : finish;
    const end = s.items.length ? s.items[s.items.length - 1].tick + s.items[s.items.length - 1].ticks : finish;
    const extra = [];
    fillRests(extra, start, begin, bars, compound);
    fillRests(extra, end, finish, bars, compound);
    s.items = [...s.items, ...extra].sort((a, b) => a.tick - b.tick);
    barRests(s, bars);
    octaves(s);
    accidentals(s, bars);
    stems(s);
    spacing(s);
  }

  // what each moment needs, across every staff
  const needs = new Map();
  const need = (tick) => { if (!needs.has(tick)) needs.set(tick, { pre: 0, post: 0.5 * SP }); return needs.get(tick); };
  for (const s of staves) for (const it of s.items) {
    const n = need(it.tick);
    n.pre = Math.max(n.pre, it.pre);
    n.post = Math.max(n.post, it.barRest ? 0.5 * SP : it.post);
  }
  for (let b = fb; b <= lb; b++) need(bars[b]);
  const barSet = new Set(bars.slice(fb, lb + 1));
  const ticks = [...needs.keys()].sort((a, b) => a - b);

  // where every moment goes on a line from a to b, at k pixels for a beat's room
  const lay = (a, b, opening, k) => {
    const cols = ticks.slice(bisectRight(ticks, a - 1), bisectRight(ticks, b - 1));
    const startX = LEFT + CLEF_ROOM + keyRoom() + (opening ? TIME_ROOM : 0);
    const xs = new Map();
    let x = startX + needs.get(cols[0]).pre;
    let end = x;
    cols.forEach((t, i) => {
      xs.set(t, x);
      const next = cols[i + 1];
      const ideal = k * Math.pow(((next ?? b) - t) / DIVISIONS, 0.6);
      if (next === undefined) { end = x + Math.max(needs.get(t).post + 0.5 * SP, ideal); return; }
      const gap = needs.get(t).post + needs.get(next).pre + (barSet.has(next) ? 1.6 * SP : 0);
      x += Math.max(gap, ideal);
    });
    return { a, b, opening, cols, xs, end, startX };
  };

  // As in printed music: up to four bars a line, fewer when busy bars need more room than the page has.
  const systems = [];
  for (let i = fb; i < lb;) {
    const opening = !systems.length;
    let count = 1;
    while (count < BARS_PER_LINE && i + count < lb && lay(bars[i], bars[i + count + 1], opening, MIN_QUARTER).end <= RIGHT) count++;
    let k = MIN_QUARTER;
    if (lay(bars[i], bars[i + count], opening, k).end < RIGHT) {
      let lo = k, hi = 60 * SP;
      for (let n = 0; n < 40; n++) { const m = (lo + hi) / 2; if (lay(bars[i], bars[i + count], opening, m).end <= RIGHT) lo = m; else hi = m; }
      k = lo;
    }
    // the last line is not stretched further than the one before it
    if (i + count >= lb && systems.length) k = Math.min(k, systems[systems.length - 1].k);
    const line = lay(bars[i], bars[i + count], opening, k);
    if (line.end > RIGHT) {   // a single bar too busy for the page: squeeze it in
      const scale = (RIGHT - line.startX) / (line.end - line.startX);
      for (const [t, x] of line.xs) line.xs.set(t, line.startX + (x - line.startX) * scale);
      line.end = RIGHT;
    }
    line.k = k;
    line.final = i + count >= lb;
    systems.push(line);
    i += count;
  }

  // chord symbols over the top staff
  let symbols = [];
  if (chords === true) symbols = findChords(pitched, beats, ones);
  else if (Array.isArray(chords)) symbols = chords;
  const grid = new Grid(beats);
  symbols = symbols.map(([t, label]) => [Math.round(grid.beatOf(t) * DIVISIONS / 105) * 105, label]).filter(([t]) => t >= start && t < finish);

  // heights: each line as tall as its own music reaches, with room for chord symbols over the top staff
  for (const line of systems) {
    const chordRoom = symbols.some(([t]) => t >= line.a && t < line.b) ? 6 : 0;
    let y = 0, below = 0;
    line.layout = blocks.map((block, n) => {
      const tops = [];
      block.staves.forEach((st, i) => {
        const r = reach(st, line.a, line.b);
        if (i === 0) {
          if (n === 0) { line.topReach = Math.max(r.above, 6); y += (line.topReach + chordRoom) * STEP; }
          else y += Math.max(r.above + below + 2, 12) * STEP;
        } else y += Math.max(12, below + r.above + 2) * STEP;
        below = r.below;
        tops.push(y);
        y += 8 * STEP;
      });
      return tops;
    });
    line.height = y + below * STEP + 2 * SP;
  }

  // tempo, from the middle beat lengths
  const span = beats.slice(Math.max(0, Math.floor(start / DIVISIONS)), Math.floor(finish / DIVISIONS) + 1);
  const gaps = span.slice(1).map((b, i) => b - span[i]).sort((a, b) => a - b);
  const bpm = gaps.length ? Math.round(60 / gaps[gaps.length >> 1]) : null;

  // pages
  const pages = [];
  for (let s = 0; s < systems.length;) {
    const number = pages.length;
    const head = number === 0 ? TITLE_H : NUMBER_H;
    const room = PAGE_H - 2 * MARGIN - head;
    const lines = [systems[s]];
    let used = systems[s].height;
    while (s + lines.length < systems.length && used + systems[s + lines.length].height <= room) used += systems[s + lines.length].height, lines.push(systems[s + lines.length]);
    s += lines.length;
    const ink = new Ink();
    if (number === 0) {
      ink.text(title, PAGE_W / 2, MARGIN + 36, 36, { anchor: "middle", serif: true });
      if (bpm) {
        ink.glyph(QUARTER_NOTE, LEFT, MARGIN + head - 22, FONT * 0.55);
        if (compound) ink.glyph(DOT, LEFT + 0.85 * SP, MARGIN + head - 22, FONT * 0.55);
        ink.text(`= ${bpm}`, LEFT + (compound ? 1.35 : 1.0) * SP, MARGIN + head - 22, 20);
      }
    } else ink.text(String(number + 1), RIGHT, MARGIN + 20, 20, { anchor: "end" });
    // a full page spreads its lines down the page
    const spread = s < systems.length && lines.length > 1 ? Math.min(6 * SP, (room - used) / (lines.length - 1)) : 0;
    let y = MARGIN + head;
    for (const line of lines) { drawSystem(ink, line, y); y += line.height + spread; }
    pages.push(makePage(ink, title));
  }
  return pages;

  function drawSystem(ink, line, top) {
    const { a, b, xs, end, startX } = line;
    const xOf = (t) => xs.get(t) ?? xAt(t);
    function xAt(t) {   // between moments, in proportion
      const cols = line.cols;
      const i = Math.max(0, bisectRight(cols, t) - 1);
      const t0 = cols[i], t1 = cols[i + 1] ?? b, x0 = xs.get(t0), x1 = cols[i + 1] !== undefined ? xs.get(t1) : end;
      return x0 + ((t - t0) / Math.max(1, t1 - t0)) * (x1 - x0);
    }
    const barX = (t) => (t >= b ? end : xs.get(t) - needs.get(t).pre - 1.0 * SP);
    const lineW = 0.13 * SP, barW = 0.16 * SP;
    let systemTop = null, systemBottom = null;
    blocks.forEach((block, n) => {
      const tops = line.layout[n].map((t) => top + t);
      const bottom = tops[tops.length - 1] + 8 * STEP;
      systemTop = systemTop ?? tops[0];
      systemBottom = bottom;
      block.staves.forEach((s, i) => {
        const yOf = (pos) => tops[i] + (s.ref + 8 - pos) * STEP;
        for (let l = 0; l < 5; l++) ink.line(LEFT, tops[i] + l * SP, end, tops[i] + l * SP, lineW);
        if (s.clef === "treble") ink.glyph(G_CLEF, LEFT + 0.6 * SP, yOf(32));
        else if (s.clef === "bass") ink.glyph(F_CLEF, LEFT + 0.6 * SP, yOf(24));
        else ink.glyph(DRUM_CLEF, LEFT + 1.2 * SP, yOf(34));
        if (KEY && s.clef !== "drums") {   // the key signature, on every line
          const spots = KEY > 0 ? SHARP_SPOTS : FLAT_SPOTS, glyph = SIGN[KEY > 0 ? 1 : -1];
          for (let k = 0; k < Math.abs(KEY); k++) ink.glyph(glyph, LEFT + CLEF_ROOM - 0.4 * SP + k * 1.05 * SP, yOf(spots[k] - (s.clef === "treble" ? 0 : 14)));
        }
        if (line.opening) timeSignature(ink, LEFT + CLEF_ROOM + keyRoom(), (steps) => yOf(s.ref + steps));
        if (s.clef === "drums") drawDrums(ink, s, line, xOf, yOf);
        else drawPitched(ink, s, line, xOf, yOf, tops[i]);
      });
      // bar lines, through both staves of a grand staff
      for (let k = fb + 1; k <= lb; k++) {
        if (bars[k] <= a || bars[k] > b) continue;
        const x = barX(bars[k]);
        if (line.final && bars[k] === b) {   // the end: a thin and a thick line
          ink.line(x - 0.75 * SP, tops[0], x - 0.75 * SP, bottom, barW);
          ink.rect(x - 0.5 * SP, tops[0], 0.5 * SP, bottom - tops[0]);
        } else ink.line(x, tops[0], x, bottom, barW);
      }
      if (block.staves.length > 1) {
        const h = bottom - tops[0], sy = h / FONT;
        ink.glyphScaled(BRACE, LEFT - 0.35 * SP - 0.33 * SP * Math.max(1, sy * 0.6), bottom, Math.max(1, sy * 0.6), sy);
      }
      // the part's name in the margin, beside its staves
      if (block.name) {
        const room = block.staves.length > 1 ? 1.4 * SP : 0.5 * SP;
        const size = Math.max(8, Math.min(15, Math.floor(15 * (LEFT - room - 12) / textWidth(block.name, '15px "Segoe UI", Arial, sans-serif'))));
        ink.text(block.name, LEFT - room, (tops[0] + bottom) / 2 + 5, size, { anchor: "end" });
      }
    });
    // one line joins the staves at the left
    ink.line(LEFT, systemTop, LEFT, systemBottom, barW);
    // chord symbols over the top staff
    const topY = top + line.layout[0][0] - (line.topReach + 1) * STEP;
    let after = -Infinity;
    const chordFont = 24;
    for (const [t, label] of symbols) {
      if (t < a || t >= b) continue;
      const x = Math.max(after, xOf(t) - 0.2 * SP);
      ink.text(label, x, topY, chordFont);
      after = x + textWidth(label, `${chordFont}px "Segoe UI", Arial, sans-serif`) + 0.6 * SP;
    }
    // the time signature: its numbers on the second line from the top and from the bottom
    function timeSignature(ink2, x, yAt) {
      const upper = String(compound ? perBar * 3 : perBar), lower = compound ? "8" : "4";
      const w = (s) => [...s].reduce((sum, d) => sum + TIME_W[+d] * SP, 0);
      const total = Math.max(w(upper), w(lower));
      for (const [digits, pos] of [[upper, yAt(6)], [lower, yAt(2)]]) {
        let dx = x + (total - w(digits)) / 2;
        for (const d of digits) { ink2.glyph(String.fromCharCode(0xE080 + +d), dx, pos); dx += TIME_W[+d] * SP; }
      }
    }
  }
}

// ----- drawing a staff's music on one line ----------------------------------------------------------------------

function ledgers(ink, s, pos, x, w, yOf) {
  const lw = 0.16 * SP;
  for (let l = s.ref + 10; l <= pos; l += 2) ink.line(x - 0.4 * SP, yOf(l), x + w + 0.4 * SP, yOf(l), lw);
  for (let l = s.ref - 2; l >= pos; l -= 2) ink.line(x - 0.4 * SP, yOf(l), x + w + 0.4 * SP, yOf(l), lw);
}

function tie(ink, x1, x2, y, down) {
  if (x2 - x1 < 2) return;
  const dir = down ? 1 : -1, ty = y + dir * 0.6 * SP;
  const bow = Math.min(1.2 * SP, 0.15 * (x2 - x1) + 0.4 * SP), thick = 0.22 * SP, mx = (x1 + x2) / 2;
  ink.path(`M${r1(x1)} ${r1(ty)}Q${r1(mx)} ${r1(ty + dir * bow)} ${r1(x2)} ${r1(ty)}Q${r1(mx)} ${r1(ty + dir * (bow - thick))} ${r1(x1)} ${r1(ty)}Z`);
}

// a staff's items from tick a up to b (items are in order)
function within(items, a, b) {
  let lo = 0, hi = items.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (items[m].tick < a) lo = m + 1; else hi = m; }
  let end = lo;
  while (end < items.length && items[end].tick < b) end++;
  return items.slice(lo, end);
}

function drawPitched(ink, s, line, xOf, yOf, staffTop) {
  const { a, b, end, startX } = line;
  const shown = within(s.items, a, b);
  const middle = s.middle;
  for (const it of shown) {
    const left = xOf(it.tick);
    if (it.rest) {
      const glyph = REST[it.name] || REST.quarter;
      let x = left;
      if (it.barRest) {   // a whole bar's rest sits in the middle of the bar
        const from = it.tick === a ? startX : xOf(it.tick) - 1.0 * SP;
        const to = it.tick + it.ticks >= b ? end : xOf(it.tick + it.ticks) - 1.0 * SP;
        x = (from + to) / 2 - width(glyph) / 2;
      }
      ink.glyph(glyph, x, yOf(it.name === "whole" ? middle + 2 : middle));
      for (let d = 0; d < it.dots; d++) ink.glyph(DOT, x + width(glyph) + (0.3 + 0.5 * d) * SP, yOf(middle + 1));
      continue;
    }
    const hw = it.hw, lo = it.heads[0].pos, hi = it.heads[it.heads.length - 1].pos;
    for (const h of it.heads) {
      const nx = left + (h.side ? (it.up ? 1 : -1) * (hw - 0.1 * SP) : 0);
      const y = yOf(h.pos);
      ledgers(ink, s, h.pos, nx, hw, yOf);
      ink.glyph(it.glyph, nx, y);
      for (let d = 0; d < it.dots; d++) ink.glyph(DOT, left + it.dotX + 0.5 * d * SP, yOf((h.pos - s.ref) % 2 === 0 ? h.pos + 1 : h.pos));
      if (h.show !== null && h.show !== undefined) ink.glyph(SIGN[h.show], left + h.signX, y);
      // ties: to the next piece, or out to the line's end and in from its start
      if (it.next) {
        const x2 = it.next.tick < b ? xOf(it.next.tick) - 0.15 * SP : end + 0.4 * SP;
        tie(ink, nx + hw + 0.15 * SP, x2, y, it.up);
      }
    }
    if (it.name !== "whole") {
      const sx = it.up ? left + hw - STEM_W / 2 : left + STEM_W / 2;
      const from = yOf(it.up ? lo : hi), to = yOf(it.stemEnd);
      ink.line(sx, from, sx, to, STEM_W);
      if (!it.beam && FLAG[it.name]) ink.glyph(FLAG[it.name][it.up ? 0 : 1], sx - STEM_W / 2, to);
    }
  }
  // a tie coming in from the line before
  const first = shown[0], prev = first && s.items[s.items.indexOf(first) - 1];
  if (prev && prev.next === first) {
    for (const h of first.heads) tie(ink, startX - 1.2 * SP, xOf(first.tick) - 0.15 * SP, yOf(h.pos), prev.up);
  }
  // beams
  const thick = 0.5 * SP, gap = 0.25 * SP;
  for (const grp of s.beams) {
    if (grp[0].tick < a || grp[0].tick >= b) continue;
    const { up, stemEnd } = grp[0];
    const sx = (p) => (up ? xOf(p.tick) + p.hw - STEM_W / 2 : xOf(p.tick) + STEM_W / 2);
    const y0 = yOf(stemEnd), dir = up ? 1 : -1;
    ink.rect(sx(grp[0]) - STEM_W / 2, y0 - (up ? 0 : thick), sx(grp[grp.length - 1]) - sx(grp[0]) + STEM_W, thick);
    const level = (p) => (p.name === "16th" ? 2 : p.name === "32nd" ? 3 : 1);
    for (let lv = 2; lv <= 3; lv++) {
      const yb = y0 + dir * (lv - 1) * (thick + gap) - (up ? 0 : thick);
      grp.forEach((p, i) => {
        if (level(p) < lv) return;
        const nb = grp[i + 1], pb = grp[i - 1];
        if (nb && level(nb) >= lv) ink.rect(sx(p), yb, sx(nb) - sx(p), thick);
        else if (!(pb && level(pb) >= lv)) {
          const w = Math.min(p.hw, nb ? (sx(nb) - sx(p)) / 2 : p.hw);
          ink.rect(nb ? sx(p) : sx(p) - w, yb, w, thick);
        }
      });
    }
    if (grp.tuplet) {
      const mx = (sx(grp[0]) + sx(grp[grp.length - 1])) / 2;
      ink.text(String(grp.tuplet), mx, y0 - dir * 0.8 * SP + (up ? 0 : 0.9 * SP), 20, { anchor: "middle", serif: true, italic: true, bold: true });
    }
  }
  // tuplets not on one beam: a bracket over them
  for (const grp of s.tuplets) {
    if (grp.onBeam || grp[0].tick < a || grp[0].tick >= b) continue;
    let highest = staffTop - 1.2 * SP;
    for (const p of grp) {
      if (p.rest) continue;
      const tip = p.up && p.name !== "whole" ? yOf(p.stemEnd) : yOf(p.heads[p.heads.length - 1].pos) - 0.5 * SP;
      highest = Math.min(highest, tip - 1.2 * SP);
    }
    const x1 = xOf(grp[0].tick) - 0.2 * SP, last = grp[grp.length - 1];
    const x2 = xOf(last.tick) + (last.hw || width(REST[last.name] || REST.quarter)) + 0.2 * SP, mx = (x1 + x2) / 2;
    const w = 0.12 * SP;
    if (x2 - x1 < 2.6 * SP) {   // too short for a bracket: the number alone
      ink.text(String(grp[0].tuplet[0]), mx, highest + 0.5 * SP, 20, { anchor: "middle", serif: true, italic: true, bold: true });
      continue;
    }
    ink.line(x1, highest + 0.6 * SP, x1, highest, w);
    ink.line(x1, highest, mx - 0.7 * SP, highest, w);
    ink.line(mx + 0.7 * SP, highest, x2, highest, w);
    ink.line(x2, highest, x2, highest + 0.6 * SP, w);
    ink.text(String(grp[0].tuplet[0]), mx, highest + 0.5 * SP, 20, { anchor: "middle", serif: true, italic: true, bold: true });
  }
  // 8va and 8vb with a dashed line over the notes written an octave nearer
  let run = [];
  const flush = () => {
    if (!run.length) return;
    const above = run[0].oct > 0;
    let y = above ? staffTop - 1.5 * SP : staffTop + 8 * STEP + 2.6 * SP;
    for (const p of run) {
      const edge = above ? Math.min(yOf(p.heads[p.heads.length - 1].pos), p.up ? yOf(p.stemEnd) : Infinity) - 1.2 * SP
        : Math.max(yOf(p.heads[0].pos), !p.up ? yOf(p.stemEnd) : -Infinity) + 2 * SP;
      y = above ? Math.min(y, edge) : Math.max(y, edge);
    }
    const x1 = xOf(run[0].tick) - 0.3 * SP, last = run[run.length - 1];
    const x2 = xOf(last.tick) + last.hw;
    const label = above ? "8va" : "8vb";
    ink.text(label, x1, y, 18, { serif: true, italic: true, bold: true });
    const tx = x1 + textWidth(label, 'italic bold 18px "Times New Roman", serif') + 0.3 * SP;
    const ly = y - (above ? 0.45 : 0.45) * SP;
    if (x2 > tx) {
      ink.line(tx, ly, x2, ly, 1.2, "6 4");
      ink.line(x2, ly, x2, ly + (above ? 0.8 : -0.8) * SP, 1.2);
    }
    run = [];
  };
  for (const it of shown) {
    if (it.rest) continue;
    if (it.oct && run.length && run[0].oct === it.oct) run.push(it);
    else { flush(); if (it.oct) run.push(it); }
  }
  flush();
}

function drawDrums(ink, s, line, xOf, yOf) {
  const { a, b, end, startX } = line;
  const shown = within(s.items, a, b);
  const head = width(HEAD);
  for (const it of shown) {
    if (it.rest) {
      const from = it.tick === a ? startX : xOf(it.tick) - 1.0 * SP;
      const to = it.tick + it.ticks >= b ? end : xOf(it.tick + it.ticks) - 1.0 * SP;
      ink.glyph(REST.whole, (from + to) / 2 - width(REST.whole) / 2, yOf(36));
      continue;
    }
    const left = xOf(it.tick);
    const positions = [];
    for (const h of it.heads) {
      ledgers(ink, s, h.pos, left, head, yOf);
      ink.glyph(h.shape === "x" ? HEAD_X : HEAD, left, yOf(h.pos));
      if (h.name === "open_hat") ink.circle(left + head / 2, yOf(h.pos) - 1.7 * SP, 0.3 * SP, 1.3);
      positions.push(h.pos);
    }
    it.stemX = it.up ? left + head - STEM_W / 2 : left + STEM_W / 2;
    it.edge = yOf(it.up ? Math.min(...positions) : Math.max(...positions));
  }
  // stems to one beam height a voice, beams within a beat, a lone hit off the beat an eighth
  const thickness = 0.5 * SP;
  const done = new Set();
  for (const it of shown) {
    if (it.rest || done.has(it.group)) continue;
    done.add(it.group);
    const grp = it.group.filter((p) => p.tick >= a && p.tick < b);
    const up = it.up, beamY = yOf(up ? 46 : 21), inward = up ? 1 : -1;
    for (const p of grp) ink.line(p.stemX, p.edge, p.stemX, beamY, STEM_W);
    const beam = (x1, x2, level) => {
      const y = beamY + inward * level * (thickness + 0.25 * SP);
      ink.rect(x1 - STEM_W / 2, Math.min(y, y + inward * thickness), x2 - x1 + STEM_W, thickness);
    };
    if (grp.length > 1) {
      beam(grp[0].stemX, grp[grp.length - 1].stemX, 0);
      for (let i = 0; i + 1 < grp.length; i++) if ((grp[i + 1].tick - grp[i].tick) / DIVISIONS < 0.3) beam(grp[i].stemX, grp[i + 1].stemX, 1);
    } else if (grp.length === 1 && grp[0].flag) {
      ink.glyph(FLAG.eighth[up ? 0 : 1], grp[0].stemX - STEM_W / 2, beamY);
    }
  }
}

// ----- printing --------------------------------------------------------------------------------------------------

// Opens the print dialog (where Save as PDF is) for just these pages, through a hidden frame.
export function printPages(pages) {
  const frame = document.createElement("iframe");
  frame.setAttribute("aria-hidden", "true");
  frame.style.cssText = "position:fixed;right:0;bottom:0;width:0;height:0;border:0;";
  document.body.appendChild(frame);
  const doc = frame.contentDocument, win = frame.contentWindow;
  const title = (pages[0] && pages[0].dataset && pages[0].dataset.title) || "Score";
  const font = new URL("../fonts/Bravura.otf", import.meta.url).href;
  doc.open();
  doc.write(`<!DOCTYPE html><html><head><meta charset="utf-8"><title>${esc(title)}</title><style>
@font-face { font-family: Bravura; src: url("${font}"); }
@page { size: auto; margin: 0; }
html, body { margin: 0; padding: 0; background: #fff; }
svg { display: block; width: 209mm; height: 278mm; margin: 0 auto; break-after: page; page-break-after: always; }
svg:last-child { break-after: auto; page-break-after: auto; }
</style></head><body></body></html>`);
  doc.close();
  for (const page of pages) {   // copies, without any size the page was given on screen
    const copy = doc.importNode(page, true);
    copy.removeAttribute("style");
    doc.body.appendChild(copy);
  }
  let gone = false;
  const remove = () => { if (!gone) { gone = true; frame.remove(); } };
  const fonts = doc.fonts ? doc.fonts.load(`${FONT}px Bravura`).then(() => doc.fonts.ready) : Promise.resolve();
  return fonts.catch(() => {}).then(() => {
    win.addEventListener("afterprint", () => setTimeout(remove, 100));
    win.focus();
    win.print();
    setTimeout(remove, 10 * 60 * 1000);   // in case afterprint never comes
  });
}
