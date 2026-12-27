import { writeScore } from "./written.js";
import { spell as spellIn, keyAlterations, SHARP, FLAT } from "./notation.js";
import { pitchMark } from "./filters.js";

// The notes panel, as the desktop's (src/ui/notes_panel.py): a Piano view (notes falling onto a keyboard) and a
// Staff view (treble and bass staves on cream paper, Bravura's clefs and note heads, the current moment in the
// middle). With no beat, as on the desktop, the staff shows note heads only, placed strictly by time.

const BLACK = new Set([1, 3, 6, 8, 10]);
const NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"];
const midiName = (m) => NAMES[m % 12] + (Math.floor(m / 12) - 1);
const INK = "#1e1e2e", PAPER = "#fbf8f1", HIGHLIGHT = "#d20f39";
const G_CLEF = "", F_CLEF = "", HEAD = "";
const HEAD_HALF = "\uE0A3", HEAD_WHOLE = "\uE0A2", DOT = "\uE1E7";
const REST = { whole: "\uE4E3", half: "\uE4E4", quarter: "\uE4E5", eighth: "\uE4E6", "16th": "\uE4E7", "32nd": "\uE4E8" };
const FLAG = { eighth: ["\uE240", "\uE241"], "16th": ["\uE242", "\uE243"], "32nd": ["\uE244", "\uE245"] };   // stem up, down
const SIGN = { 1: "", "-1": "", 0: "" };   // sharp, flat, natural
const MARGIN = 96, PLAYHEAD = 0.5;
// Notation options (the desktop's Staff options): key signature, clefs, written an octave up, bar lines, stems.
// The spelling is the desktop's notation.spell in the chosen key; `sign` is the note's own alteration and
// KEY_ALT what the key signature gives each letter (an accidental is drawn when they differ).
export const NOTATION_DEFAULTS = { key: 0, clef: "both", written: 0, barLines: true, noStems: false };
let KEY = 0, SHIFT = 0, KEY_ALT = [0, 0, 0, 0, 0, 0, 0];
function spell(midi) {
  const [position, acc] = spellIn(midi + SHIFT, KEY);
  const letter = ((position % 7) + 7) % 7;
  const sign = acc === null ? KEY_ALT[letter] : acc === SHARP ? 1 : acc === FLAT ? -1 : 0;
  return { position, sign };   // staff steps from C0
}
const keyHeld = (position) => KEY_ALT[((position % 7) + 7) % 7];
// Where each key signature's sharps and flats sit (staff steps from C0), treble; the bass is two octaves lower
const SHARP_SPOTS = [38, 35, 39, 36, 33, 37, 34], FLAT_SPOTS = [34, 37, 33, 36, 32, 35, 31];
const G_CLEF_8VB = "\uE052", F_CLEF_8VB = "\uE064";

let fontReady = null;
function loadFont() {
  if (!fontReady) {
    const face = new FontFace("Bravura", "url(fonts/Bravura.otf)");
    fontReady = face.load().then((f) => { document.fonts.add(f); }).catch(() => {});
  }
  return fontReady;
}

export class NotesPanel {
  constructor(canvas, hooks) {
    this.canvas = canvas;
    this.hooks = hooks;                 // {seek(t), setLoop([a, b]|null), loop(), playhead(), playing(), duration()}
    this.notes = []; this.starts = []; this.longest = 0;
    this.view = localStorage.getItem("slowdreamer-notes-view") === "piano" ? "piano" : "staff";
    this.zoomFactor = Number(localStorage.getItem("slowdreamer-score-zoom")) || 0.55;
    this.viewTime = 0; this.browsing = false;
    this.opt = { ...NOTATION_DEFAULTS };
    new ResizeObserver(() => this.draw()).observe(canvas);
    loadFont().then(() => this.draw());
    canvas.addEventListener("pointerdown", (e) => this.press(e));
    canvas.addEventListener("pointermove", (e) => this.move(e));
    canvas.addEventListener("pointerup", (e) => this.release(e));
    canvas.addEventListener("wheel", (e) => this.wheel(e), { passive: false });
  }

  setNotes(notes) {
    this.notes = [...notes].sort((a, b) => a[0] - b[0] || a[2] - b[2]);
    this.starts = this.notes.map((n) => n[0]);
    this.longest = this.notes.reduce((m, n) => Math.max(m, n[1] - n[0]), 0);
    this.base = this.autoSpacing();
    this.draw();
  }

  // The beat: bar lines at each beat 1 (the found beat or the player's)
  setBeats(beats, ones, perBar = 4, compound = false) {
    this.beats = beats || []; this.ones = ones || []; this.perBar = perBar; this.compound = compound; this.draw();
  }
  // Quantize: null (as played), 2 (8ths), 4 (16ths) or 16 (light)
  setQuantize(q) { this.quantize = q; this.draw(); }
  // Show true pitch and the sharp/flat colours (Tuning menu)
  setPitchMarks(opts) { this.pitchOpts = opts; }
  markNote(g, n, x, y, w, space, sounding) {
    const m = this.pitchOpts ? pitchMark(n, this.pitchOpts) : null;
    if (!m) return sounding ? HIGHLIGHT : INK;
    const tint = m.color || (m.arrow ? (n[5] > 0 ? "#e64553" : "#1e66f5") : INK);
    if (m.arrow || m.cents) {
      const font = g.font;
      g.font = `${Math.max(11, Math.round(1.6 * space))}px "Segoe UI", sans-serif`;
      g.fillStyle = tint;
      if (m.arrow) g.fillText(m.arrow, x + w + 0.15 * space, y);
      if (m.cents) g.fillText(m.cents, x, y - 1.6 * space);
      g.font = font;
    }
    return sounding ? HIGHLIGHT : m.color || INK;
  }
  // Notes beyond four ledger lines are written an octave nearer, marked 8va or 8vb (the desktop's rule)
  ottava(s, treble) {
    const top = treble ? 38 : 26, bottom = treble ? 30 : 18;
    if (s.position > top + 8) return { ...s, position: s.position - 7, ott: 1 };
    if (s.position < bottom - 8) return { ...s, position: s.position + 7, ott: -1 };
    return { ...s, ott: 0 };
  }
  drawOttava(g, ott, x, treble, space) {
    if (!ott) return;
    // once at the start of each run of notes written an octave nearer on a staff
    // (and again where the run's start has scrolled off the left)
    const seen = (this.ottSeen ||= new Map()), last = seen.get(treble);
    const sameRun = last && last.ott === ott && x > last.x && x - last.x < 10 * space;
    seen.set(treble, { ott, x, drawnX: sameRun ? last.drawnX : x });
    if (sameRun && last.drawnX >= MARGIN) return;
    seen.get(treble).drawnX = Math.max(x, MARGIN + 2);
    x = Math.max(x, MARGIN + 2);
    const font = g.font;
    g.font = `italic ${Math.max(10, Math.round(1.5 * space))}px "Times New Roman", serif`;
    g.fillStyle = INK;
    const y = ott > 0 ? this.y((treble ? 38 : 26) + 8, treble) : Math.min(this.height - 3, this.y((treble ? 30 : 18) - 8, treble));
    g.fillText(ott > 0 ? "8va" : "8vb", x, y);
    g.font = font;
  }
  setNotation(opt) { this.opt = { ...NOTATION_DEFAULTS, ...opt }; this.writtenKey = null; this.draw(); }
  // which staff a note goes on: with one clef, every note
  onTreble(midi) { return this.opt.clef === "treble" ? true : this.opt.clef === "bass" ? false : midi + this.opt.written >= 60; }
  staves() { return this.opt.clef === "treble" ? [true] : this.opt.clef === "bass" ? [false] : [true, false]; }
  // Chord symbols above the treble staff: found ones in ink, the iReal Pro chart's in blue (a row higher with both)
  setChords(found, chart) { this.found = found || []; this.chart = chart || []; this.draw(); }

  setView(view) { this.view = view; localStorage.setItem("slowdreamer-notes-view", view); this.draw(); }
  zoom(factor) {
    this.zoomFactor = Math.max(0.03, Math.min(20, this.zoomFactor * factor));
    localStorage.setItem("slowdreamer-score-zoom", String(this.zoomFactor));
    this.draw();
  }

  // the notes sounding or starting between two times
  visible(first, last) {
    let lo = 0, hi = this.starts.length;
    const from = first - this.longest;
    while (lo < hi) { const m = (lo + hi) >> 1; if (this.starts[m] < from) lo = m + 1; else hi = m; }
    const out = [];
    for (let i = lo; i < this.notes.length && this.notes[i][0] <= last; i++) if (this.notes[i][1] >= first) out.push(this.notes[i]);
    return out;
  }

  get step() { return Math.max(3, Math.min(9, Math.floor(this.height / 50))); }
  get pps() { return Math.max(4, Math.round((this.base || 220) * this.zoomFactor)); }

  // the desktop's _auto_spacing: nine in ten neighbouring notes get a clear gap between their heads
  autoSpacing() {
    const gaps = [];
    for (let i = 1; i < this.starts.length; i++) { const g = this.starts[i] - this.starts[i - 1]; if (g > 0.04) gaps.push(g); }
    if (this.notes.length < 4 || !gaps.length) return 220;
    gaps.sort((a, b) => a - b);
    const tenth = gaps[Math.floor(0.1 * (gaps.length - 1))];
    return Math.max(120, Math.min(1200, (5.5 * this.step) / tenth));
  }

  tick() {
    const t = this.hooks.playhead();
    if (this.hooks.playing() || Math.abs(t - (this.lastPlayhead ?? -1)) > 1e-3) { this.browsing = false; this.lastPlayhead = t; }
    if (!this.browsing) this.viewTime = t;
    this.draw();
  }

  size() {
    const ratio = window.devicePixelRatio || 1, r = this.canvas.getBoundingClientRect();
    const w = Math.max(1, Math.round(r.width * ratio)), h = Math.max(1, Math.round(r.height * ratio));
    if (this.canvas.width !== w || this.canvas.height !== h) { this.canvas.width = w; this.canvas.height = h; }
    this.width = r.width; this.height = r.height; this.ratio = ratio;
    const g = this.canvas.getContext("2d");
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    return g;
  }

  draw() {
    if (!this.canvas.isConnected || this.canvas.offsetParent === null) return;
    const g = this.size();
    if (this.view === "piano") this.drawPiano(g); else this.drawStaff(g);
  }

  // ----- Staff -----
  x(t) { return this.width * PLAYHEAD + (t - this.viewTime) * this.pps; }
  t(x) { return this.viewTime + (x - this.width * PLAYHEAD) / this.pps; }
  y(position, treble) {
    let tb = Math.round(this.height / 2 - 4 * this.step), bb = tb + 18 * this.step;
    if (this.opt.clef === "treble") tb = Math.round(this.height / 2 + 4 * this.step);   // one staff, in the middle
    if (this.opt.clef === "bass") bb = Math.round(this.height / 2 + 4 * this.step);
    return treble ? tb - (position - 30) * this.step : bb - (position - 18) * this.step;
  }

  drawStaff(g) {
    const W = this.width, H = this.height, step = this.step, space = 2 * step;
    KEY = this.opt.key; SHIFT = this.opt.written; KEY_ALT = keyAlterations(KEY);
    this.ottSeen = new Map();
    const staffTop = this.opt.clef === "bass" ? this.y(26, false) : this.y(38, true);
    const staffBottom = this.opt.clef === "treble" ? this.y(30, true) : this.y(18, false);
    g.fillStyle = PAPER; g.fillRect(0, 0, W, H);
    g.strokeStyle = INK; g.lineWidth = Math.max(1, 0.13 * space);
    for (const treble of this.staves()) for (let line = 0; line < 5; line++) {
      const y = this.y((treble ? 30 : 18) + 2 * line, treble);
      g.beginPath(); g.moveTo(0, y); g.lineTo(W, y); g.stroke();
    }
    const font = `${Math.max(4, Math.round(4 * space))}px Bravura`;
    g.font = font; g.fillStyle = INK; g.textBaseline = "alphabetic";
    const octave = this.opt.written === 12;   // guitar and bass written an octave up: an 8 under the clefs
    if (this.opt.clef !== "bass") g.fillText(octave ? G_CLEF_8VB : G_CLEF, 0.6 * space, this.y(32, true));
    if (this.opt.clef !== "treble") g.fillText(octave ? F_CLEF_8VB : F_CLEF, 0.6 * space, this.y(24, false));
    // the key signature
    if (KEY) {
      const spots = KEY > 0 ? SHARP_SPOTS : FLAT_SPOTS, glyph = SIGN[KEY > 0 ? 1 : -1];
      const kx = 0.6 * space + 3 * space;
      for (const treble of this.staves()) for (let i = 0; i < Math.abs(KEY); i++) {
        g.fillText(glyph, kx + i * 1.05 * space, this.y(spots[i] - (treble ? 0 : 14), treble));
      }
    }
    g.lineWidth = Math.max(1, 0.16 * space);
    g.beginPath(); g.moveTo(1, staffTop); g.lineTo(1, staffBottom); g.stroke();

    g.save();
    g.beginPath(); g.rect(MARGIN, 0, W - MARGIN, H); g.clip();
    const loop = this.hooks.loop();
    if (loop) {
      const x1 = this.x(loop[0]), x2 = this.x(loop[1]);
      g.fillStyle = "rgba(100, 180, 255, 0.27)"; g.fillRect(x1, 0, x2 - x1, H);
    }
    if (this.drag && this.drag.moved) {
      const a = Math.min(this.drag.from, this.drag.to), b = Math.max(this.drag.from, this.drag.to);
      g.fillStyle = "rgba(100, 180, 255, 0.27)"; g.fillRect(this.x(a), 0, this.x(b) - this.x(a), H);
    }
    const head = g.measureText(HEAD).width || space * 1.2;
    const now = this.hooks.playhead();
    // bar lines at each beat 1, through both staves
    if (this.ones && this.ones.length && this.opt.barLines) {
      g.strokeStyle = INK; g.lineWidth = Math.max(1, 0.16 * space);
      const top = staffTop, bottom = staffBottom;
      for (const k of this.ones) {
        const bx = this.x(this.beats[k]) - head * 0.9;
        if (bx < MARGIN - 2 || bx > W + 2) continue;
        g.beginPath(); g.moveTo(bx, top); g.lineTo(bx, bottom); g.stroke();
      }
    }
    // Show beats: a dotted line at every beat
    if (this.showBeats && this.beats && this.beats.length) {
      g.save(); g.strokeStyle = "rgba(30, 30, 46, 0.45)"; g.lineWidth = 1; g.setLineDash([3, 4]);
      for (const b of this.beats) {
        const bx = this.x(b) - head * 0.9;
        if (bx < MARGIN - 2 || bx > W + 2) continue;
        g.beginPath(); g.moveTo(bx, staffTop); g.lineTo(bx, staffBottom); g.stroke();
      }
      g.restore();
    }
    const first = this.t(MARGIN), last = this.t(W);
    const rows = [[this.chart, "#2f6fd6"], [this.found, INK]].filter(([list]) => list && list.length);
    rows.forEach(([list, color], row) => {
      g.font = `${Math.max(13, Math.round(2.2 * space))}px "Segoe UI", sans-serif`;
      g.fillStyle = color;
      const y = this.opt.clef === "bass" ? this.y(34 + 4 * (rows.length - 1 - row), false) : this.y(46 + 4 * (rows.length - 1 - row), true);
      for (const [t, label] of list) {
        if (t < first - 3 || t > last) continue;
        g.fillText(label, this.x(t) - head * 0.4, y);
      }
    });
    const written = this.writtenScore();
    if (written) {
      this.drawWritten(g, written, first, last, loop, now, head, space);
      g.restore();
      g.strokeStyle = "#f38ba8"; g.lineWidth = 2;
      const px = this.x(now);
      g.beginPath(); g.moveTo(px, 0); g.lineTo(px, H); g.stroke();
      return;
    }
    let notes = this.visible(first - 1, last + 1);
    if (loop) notes = notes.filter((n) => n[0] >= loop[0] - 0.02 && n[0] < loop[1]);   // while looping, only the loop's notes
    // accidentals hold for 5 seconds as there are no bar lines (the desktop's _bar_signs)
    const held = new Map();
    const signs = new Map();
    for (const n of this.visible(first - 6, last + 1)) {
      const s = spell(n[2]), window = Math.floor(n[0] / 5), key = window + ":" + s.position;
      const before = held.has(key) ? held.get(key) : keyHeld(s.position);
      signs.set(n, s.sign !== before ? s.sign : null);
      held.set(key, s.sign);
    }
    // chords: notes on one staff starting within 60 ms
    const groups = [];
    const current = { true: null, false: null };
    for (const n of notes) {
      const treble = this.onTreble(n[2]);
      let gr = current[treble];
      if (!gr || Math.abs(n[0] - gr.start) > 0.06) { gr = { start: n[0], treble, notes: [] }; groups.push(gr); current[treble] = gr; }
      if (!gr.notes.some((o) => o[2] === n[2])) gr.notes.push(n);
    }
    g.font = font;
    for (const gr of groups) {
      const x = this.x(gr.start), left = x - head / 2;
      const placed = gr.notes.map((n) => ({ n, ...this.ottava(spell(n[2]), gr.treble) })).sort((a, b) => a.position - b.position);
      const ott = placed.find((p) => p.ott);
      if (ott) this.drawOttava(g, ott.ott, left, gr.treble, space);
      g.font = font;
      let side = 0;
      placed.forEach((p, i) => {
        side = i > 0 && p.position - placed[i - 1].position <= 1 && side === 0 ? 1 : 0;
        const y = this.y(p.position, gr.treble);
        const nx = left + side * (head - 0.1 * space);
        const sounding = p.n[0] <= now && now <= p.n[1];
        // ledger lines
        g.strokeStyle = INK; g.lineWidth = Math.max(1, 0.16 * space);
        const ref = gr.treble ? 30 : 18;
        const lines = [];
        for (let l = ref + 10; l <= p.position; l += 2) lines.push(l);
        for (let l = ref - 2; l >= p.position; l -= 2) lines.push(l);
        for (const l of lines) { const ly = this.y(l, gr.treble); g.beginPath(); g.moveTo(nx - 0.4 * space, ly); g.lineTo(nx + head + 0.4 * space, ly); g.stroke(); }
        g.fillStyle = this.markNote(g, p.n, nx, y, head, space, sounding);
        g.fillText(HEAD, nx, y);
        const sign = signs.get(p.n);
        if (sign !== null && sign !== undefined) {
          const glyph = SIGN[sign];
          g.fillText(glyph, left - g.measureText(glyph).width - 0.25 * space, y);
        }
      });
    }
    g.restore();
    g.strokeStyle = "#f38ba8"; g.lineWidth = 2;
    const px = this.x(now);
    g.beginPath(); g.moveTo(px, 0); g.lineTo(px, H); g.stroke();
  }

  // ----- Written notes (with a beat): note values, stems, flags, beams, rests, dots, ties, as the desktop's -----
  writtenScore() {
    if (!this.beats || this.beats.length < 2 || !this.ones || !this.ones.length || !this.notes.length) return null;
    const key = [this.notes, this.beats, this.ones, this.quantize, this.compound, this.perBar, this.opt.clef, this.opt.written];
    if (this.writtenKey && key.every((v, i) => v === this.writtenKey[i])) return this.writtenMemo;
    this.writtenKey = key;
    this.writtenMemo = writeScore(this.notes, this.beats, this.ones, { compound: this.compound, perBar: this.perBar, quantize: this.quantize, treble: (m) => this.onTreble(m) });
    return this.writtenMemo;
  }

  drawWritten(g, written, first, last, loop, now, head, space) {
    const step = this.step, stemW = Math.max(1, 0.12 * space), stemLen = 7;
    const fontPx = Math.max(4, Math.round(4 * space));
    const music = `${fontPx}px Bravura`;
    g.font = music; g.textBaseline = "alphabetic";
    const dotW = g.measureText(DOT).width || space * 0.4;
    for (const treble of this.staves()) {
      const middle = treble ? 34 : 22, ref = treble ? 30 : 18;
      const all = written[treble ? "treble" : "bass"] || [];
      // accidentals hold to the end of the bar
      const signs = new Map();
      let bar = -1, held = new Map(), barIndex = 0;
      const lines = this.ones.map((k) => this.beats[k]);
      all.forEach((p, i) => {
        if (!p.notes) return;
        while (barIndex < lines.length && lines[barIndex] <= p.t + 1e-6) barIndex++;
        if (barIndex !== bar) { bar = barIndex; held = new Map(); }
        const continued = i > 0 && all[i - 1].tied && all[i - 1].notes === p.notes;
        for (const n of p.notes) {
          const s = spell(n[2]);
          const before = held.has(s.position) ? held.get(s.position) : keyHeld(s.position);
          if (!continued) signs.set(p.start + ":" + n[2], s.sign !== before ? s.sign : null);
          held.set(s.position, s.sign);
        }
      });
      const shown = all.filter((p) => p.end >= first - 1 && p.t <= last + 1 && (!loop || (p.t >= loop[0] - 0.02 && p.t < loop[1])));
      // beams: eighths and shorter in one beat, in a row
      const groups = [];
      let run = [];
      const flush = () => { if (run.length > 1) groups.push(run); run = []; };
      for (const p of shown) {
        const short = p.notes && ["eighth", "16th", "32nd"].includes(p.name);
        if (short && run.length && Math.floor(run[0].start / 420) === Math.floor(p.start / 420)) run.push(p);
        else { flush(); if (short) run.push(p); }
      }
      flush();
      const beamed = new Map();
      for (const grp of groups) for (const p of grp) beamed.set(p, grp);
      const info = (p) => {
        const placed = p.notes.map((n) => ({ n, ...this.ottava(spell(n[2]), treble) })).sort((a, b) => a.position - b.position);
        return { placed, lo: placed[0].position, hi: placed[placed.length - 1].position };
      };
      const upFor = (list) => {
        let far = 0;
        for (const p of list) { const { lo, hi } = info(p); for (const q of [lo, hi]) if (Math.abs(q - middle) > Math.abs(far)) far = q - middle; }
        return far <= 0 && !(far === 0);
      };
      const stems = new Map();
      for (const grp of groups) {
        const up = upFor(grp);
        let end = up ? -Infinity : Infinity;
        for (const p of grp) {
          const { lo, hi } = info(p);
          end = up ? Math.max(end, Math.max(hi + stemLen, middle)) : Math.min(end, Math.min(lo - stemLen, middle));
        }
        for (const p of grp) stems.set(p, { up, end });
      }
      const headX = (p) => this.x(p.t) - head / 2;
      for (const p of shown) {
        const left = headX(p);
        if (!p.notes) {   // a rest
          const glyph = REST[p.name];
          if (!glyph) continue;
          const y = this.y(p.name === "whole" ? middle + 2 : middle, treble);
          g.fillStyle = INK; g.fillText(glyph, left, y);
          if (p.dots) g.fillText(DOT, left + g.measureText(glyph).width + 0.3 * space, this.y(middle + 1, treble));
          continue;
        }
        const { placed, lo, hi } = info(p);
        const ott = placed.find((q) => q.ott);
        if (ott) { this.drawOttava(g, ott.ott, left, treble, space); g.font = music; }
        const st = stems.get(p) || (() => {
          const up = upFor([p]);
          return { up, end: up ? Math.max(hi + stemLen, middle) : Math.min(lo - stemLen, middle) };
        })();
        const glyph = p.name === "whole" ? HEAD_WHOLE : p.name === "half" ? HEAD_HALF : HEAD;
        const hw = g.measureText(glyph).width || head;
        let side = 0;
        placed.forEach((q, i) => {
          side = i > 0 && q.position - placed[i - 1].position <= 1 && side === 0 ? 1 : 0;
          const y = this.y(q.position, treble);
          const nx = left + (st.up ? side : -side) * (hw - 0.1 * space);
          g.strokeStyle = INK; g.lineWidth = Math.max(1, 0.16 * space);
          for (let l = ref + 10; l <= q.position; l += 2) { const ly = this.y(l, treble); g.beginPath(); g.moveTo(nx - 0.4 * space, ly); g.lineTo(nx + hw + 0.4 * space, ly); g.stroke(); }
          for (let l = ref - 2; l >= q.position; l -= 2) { const ly = this.y(l, treble); g.beginPath(); g.moveTo(nx - 0.4 * space, ly); g.lineTo(nx + hw + 0.4 * space, ly); g.stroke(); }
          const sounding = p.t <= now && now < p.end;
          g.fillStyle = this.markNote(g, q.n, nx, y, hw, space, sounding);
          g.fillText(glyph, nx, y);
          for (let d = 0; d < p.dots; d++) {
            const dy = this.y((q.position - ref) % 2 === 0 ? q.position + 1 : q.position, treble);
            g.fillText(DOT, left + hw + (0.3 + 0.5 * d) * space + (side ? hw : 0), dy);
          }
          const sign = signs.get(p.start + ":" + q.n[2]);
          if (sign !== null && sign !== undefined) {
            const s = SIGN[sign];
            g.fillStyle = INK; g.fillText(s, left - g.measureText(s).width - 0.25 * space, y);
          }
          // a tie to the next piece of this note
          if (p.tied) {
            const i2 = all.indexOf(p) + 1, next = all[i2];
            if (next && next.notes === p.notes) {
              const x1 = nx + hw + 0.1 * space, x2 = headX(next) - 0.1 * space, dir = st.up ? 1 : -1;
              const ty = y + dir * 0.6 * space;
              g.strokeStyle = INK; g.lineWidth = Math.max(1, 0.14 * space);
              g.beginPath(); g.moveTo(x1, ty); g.quadraticCurveTo((x1 + x2) / 2, ty + dir * Math.min(1.2 * space, 0.15 * (x2 - x1) + 0.4 * space), x2, ty); g.stroke();
            }
          }
        });
        if (p.name === "whole" || this.opt.noStems) continue;
        // the stem
        const sx = st.up ? left + hw - stemW / 2 : left + stemW / 2;
        const from = this.y(st.up ? lo : hi, treble), to = this.y(st.end, treble);
        g.strokeStyle = INK; g.lineWidth = stemW;
        g.beginPath(); g.moveTo(sx, from); g.lineTo(sx, to); g.stroke();
        if (!beamed.has(p) && FLAG[p.name]) {
          g.fillStyle = INK;
          g.fillText(FLAG[p.name][st.up ? 0 : 1], sx - stemW / 2, to);
        }
      }
      // beams and triplet marks
      const thick = 0.5 * space, gap = 0.25 * space;
      for (const grp of this.opt.noStems ? [] : groups) {
        const { up, end } = stems.get(grp[0]);
        const sx = (p) => (up ? headX(p) + head - stemW / 2 : headX(p) + stemW / 2);
        const y0 = this.y(end, treble), dir = up ? 1 : -1;
        g.fillStyle = INK;
        g.fillRect(sx(grp[0]), y0 - (up ? 0 : thick), sx(grp[grp.length - 1]) - sx(grp[0]) + stemW / 2, thick);
        const level = (p) => (p.name === "16th" ? 2 : p.name === "32nd" ? 3 : 1);
        for (let lv = 2; lv <= 3; lv++) {
          const yb = y0 + dir * (lv - 1) * (thick + gap) - (up ? 0 : thick);
          grp.forEach((p, i) => {
            if (level(p) < lv) return;
            const nb = grp[i + 1], pb = grp[i - 1];
            if (nb && level(nb) >= lv) g.fillRect(sx(p), yb, sx(nb) - sx(p), thick);
            else if (!(pb && level(pb) >= lv)) {
              const w = Math.min(head, nb ? (sx(nb) - sx(p)) / 2 : head);
              g.fillRect(nb ? sx(p) : sx(p) - w, yb, w, thick);
            }
          });
        }
        if (grp.some((p) => p.tuplet)) {
          g.font = `italic bold ${Math.max(9, Math.round(1.5 * space))}px "Times New Roman", serif`;
          g.fillText("3", (sx(grp[0]) + sx(grp[grp.length - 1])) / 2 - 0.3 * space, y0 - dir * 0.8 * space);
          g.font = music;
        }
      }
    }
  }

  // ----- Piano (the desktop's FallingNotesWidget) -----
  drawPiano(g) {
    const W = this.width, H = this.height, PPS = 110;
    const pitches = this.notes.map((n) => n[2]);
    const lowest = pitches.length ? Math.min(...pitches) : 48, highest = pitches.length ? Math.max(...pitches) : 84;
    const low = Math.max(21, Math.floor((lowest - 2) / 12) * 12), high = Math.min(108, Math.floor((highest + 2) / 12) * 12 + 11);
    const whites = [];
    for (let m = low; m <= high; m++) if (!BLACK.has(m % 12)) whites.push(m);
    const ww = W / Math.max(1, whites.length), kh = Math.max(36, Math.floor(H * 0.28)), floor = H - kh;
    const key = (m) => {
      if (!BLACK.has(m % 12)) { const i = whites.indexOf(m); return [i * ww, floor, ww + 1, kh]; }
      const i = whites.indexOf(m + 1), w = ww * 0.6;
      return [i * ww - w / 2, floor, Math.max(2, w), kh * 0.62];
    };
    g.fillStyle = "#1e1e2e"; g.fillRect(0, 0, W, H);
    for (let m = low; m <= high; m++) if (BLACK.has(m % 12)) { const k = key(m); g.fillStyle = "#181825"; g.fillRect(k[0], 0, k[2], floor); }
    const seen = floor / PPS;
    g.font = "12px Segoe UI, sans-serif";
    for (let s = Math.floor(this.viewTime); s <= this.viewTime + seen + 1; s++) {
      const y = floor - (s - this.viewTime) * PPS;
      if (y < 0 || y > floor) continue;
      g.strokeStyle = "#45475a"; g.setLineDash([2, 3]); g.lineWidth = 1;
      g.beginPath(); g.moveTo(0, y); g.lineTo(W, y); g.stroke(); g.setLineDash([]);
      g.fillStyle = "#7f849c"; g.fillText(`${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`, 4, y - 3);
    }
    const now = this.hooks.playhead(), sounding = new Set();
    const width = Math.max(3, ww * 0.6 - 1);
    g.save(); g.beginPath(); g.rect(0, 0, W, floor); g.clip();
    this.pianoSpots = [];
    for (const n of this.visible(this.viewTime, this.viewTime + seen)) {
      const k = key(n[2]), cx = k[0] + k[2] / 2;
      const bottom = floor - (n[0] - this.viewTime) * PPS, top = floor - (n[1] - this.viewTime) * PPS;
      const active = n[0] <= now && now <= n[1];
      if (active) sounding.add(n[2]);
      g.fillStyle = active ? "#f9e2af" : "#89dceb";
      const r = [cx - width / 2, top, width, Math.max(3, bottom - top)];
      g.beginPath(); g.roundRect(...r, 3); g.fill();
      this.pianoSpots.push([r, n]);
    }
    g.restore();
    for (const m of whites) {
      const k = key(m);
      g.fillStyle = sounding.has(m) ? "#f9e2af" : "#eff1f5"; g.fillRect(...k);
      g.strokeStyle = "#6c7086"; g.lineWidth = 1; g.strokeRect(...k);
      if (m % 12 === 0 && kh > 40) { g.fillStyle = "#1e1e2e"; g.textAlign = "center"; g.fillText(midiName(m), k[0] + k[2] / 2, H - 3); g.textAlign = "start"; }
    }
    for (let m = low; m <= high; m++) if (BLACK.has(m % 12)) { const k = key(m); g.fillStyle = sounding.has(m) ? "#f9e2af" : "#11111b"; g.fillRect(...k); }
    g.strokeStyle = "#f38ba8"; g.lineWidth = 2;
    g.beginPath(); g.moveTo(0, floor); g.lineTo(W, floor); g.stroke();
  }

  // ----- the pointer: a click plays from there, a drag makes a selection, the wheel zooms -----
  where(e) { const r = this.canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }

  press(e) {
    if (e.button !== 0) return;
    const [x, y] = this.where(e);
    if (this.view === "piano") {
      const hit = (this.pianoSpots || []).find(([r]) => x >= r[0] && x <= r[0] + r[2] && y >= r[1] && y <= r[1] + r[3]);
      if (hit) this.hooks.seek(hit[1][0]);
      return;
    }
    if (x < MARGIN) return;
    this.drag = { x, from: this.t(x), to: this.t(x), moved: false };
    try { this.canvas.setPointerCapture(e.pointerId); } catch (_) { /* fine */ }
  }

  move(e) {
    if (!this.drag) return;
    const [x] = this.where(e);
    if (Math.abs(x - this.drag.x) > 6) this.drag.moved = true;
    this.drag.to = Math.max(0, Math.min(this.hooks.duration(), this.t(x)));
    this.draw();
  }

  release() {
    const d = this.drag;
    this.drag = null;
    if (!d) return;
    if (d.moved) {
      const a = Math.min(d.from, d.to), b = Math.max(d.from, d.to);
      if (b - a > 0.05) this.hooks.setLoop([a, b]);
    } else {
      const loop = this.hooks.loop();
      if (loop && d.from >= loop[0] && d.from <= loop[1]) this.hooks.setLoop(null);   // a click in the selection ends it
      this.hooks.seek(Math.max(0, d.from));
    }
    this.draw();
  }

  wheel(e) {
    e.preventDefault();
    const delta = e.deltaY || e.deltaX;
    if (this.view === "piano" || e.shiftKey) {
      this.viewTime = Math.max(0, this.viewTime - delta / 120 * 0.5 * (this.view === "piano" ? -1 : 1));
      this.browsing = true; this.draw();
    } else this.zoom(Math.pow(1.15, -delta / 120));
  }

  // the scroll bar under the staff: while paused, drag through the score
  shown() { return this.view === "piano" ? 0 : (this.width - MARGIN) / this.pps; }
  scrollTo(t) { this.viewTime = Math.max(0, Math.min(this.hooks.duration(), t)); this.browsing = true; this.draw(); }
}
