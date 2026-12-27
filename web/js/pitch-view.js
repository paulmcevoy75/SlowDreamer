// Microtonal mode (the desktop's src/ui/pitch_view.py): the pitch line on a tall treble and bass staff with a guide
// line for every semitone and quarter tone, for speech, bird song, melisma and microtonal music. "Notes" rounds the
// line into notes a quarter tone (or a semitone) apart; "Speech" writes one note a syllable; "Note-high line" draws
// the pitch one staff space tall, thinning where it moves fast. One staff per split part.

import * as PL from "./pitch-line.js";

const INK = "#1e1e2e", PAPER = "#fbf8f1", HIGHLIGHT = "#d20f39", LINE = "#0b3fc4", MARKER = "#d20f39";
const GUIDE = "rgba(0,0,0,0.15)", QUARTER_GUIDE = "rgba(0,0,0,0.07)", BAR = "rgba(0,0,0,0.47)";
const BAND_STEP = 30, BAND_STEADY = 3.0, BAND_RACING = 30.0, BAND_THINNEST = 0.25;
const ACCIDENTAL = { 0.5: "", 1: "", 1.5: "", "-0.5": "", "-1": "", "-1.5": "" };
const ARABIC = { 0.5: "", 1: "", 1.5: "", "-0.5": "", "-1": "", "-1.5": "" };
const G_CLEF = "", F_CLEF = "", G_CLEF_8VA = "", G_CLEF_15MA = "";
export const WRITE_AS = [["Quarter tones (Stein-Zimmermann)", 0.5, "stein"], ["Arabic maqam quarter tones", 0.5, "arabic"],
  ["Semitones", 1.0, "plain"], ["Semitones with cents", 1.0, "cents"]];
const LETTER_STEP = { C: 0, D: 1, E: 2, F: 3, G: 4, A: 5, B: 6 };
const LOWEST = 36, HIGHEST = 96;
const STEP_USUAL = 15, MARGIN = 120;

// Where a pitch sits on the staff, in steps from C0, between steps for sharps and quarter tones.
const NAT = [0, 2, 4, 5, 7, 9, 11];
const isNatural = (m) => NAT.includes(((m % 12) + 12) % 12);
const naturalPos = (m) => (Math.floor(m / 12) - 1) * 7 + NAT.indexOf(((m % 12) + 12) % 12);
export function staffPosition(midi) {   // np.interp(midi, naturals, their positions)
  let lo = Math.floor(midi);
  while (!isNatural(lo)) lo--;
  if (midi === lo) return naturalPos(lo);
  let hi = lo + 1;
  while (!isNatural(hi)) hi++;
  return naturalPos(lo) + (naturalPos(hi) - naturalPos(lo)) * (midi - lo) / (hi - lo);
}

function ledgers(position, trebleOnly, bassOnly) {
  const out = [];
  if (trebleOnly && position <= 28) { for (let k = 28; k >= position; k -= 2) out.push(k); return out; }
  if (bassOnly && position >= 28) { for (let k = 28; k <= position; k += 2) out.push(k); return out; }
  if (position === 28) return [28];
  if (position >= 40) for (let k = 40; k <= position; k += 2) out.push(k);
  if (position <= 16) for (let k = 16; k >= position; k -= 2) out.push(k);
  return out;
}

function smooth(values, size) {   // scipy uniform_filter1d, mode "nearest"
  const n = values.length, out = new Float64Array(n), half = Math.floor(size / 2);
  for (let i = 0; i < n; i++) {
    let s = 0;
    for (let k = i - half; k < i - half + size; k++) s += values[Math.min(n - 1, Math.max(0, k))];
    out[i] = s / size;
  }
  return out;
}

// One staff: the recording or one part.
class Staff {
  constructor(view, key, title) {
    this.view = view; this.key = key;
    this.title = document.createElement("div");
    this.title.className = "micro-title";
    this.title.textContent = title;
    this.canvas = document.createElement("canvas");
    this.canvas.className = "micro-canvas";
    this.hop = 0; this.midi = new Float32Array(0); this.level = null; this.onsets = [];
    this.notes = []; this.shift = 0; this.low = LOWEST; this.high = HIGHEST; this.step = STEP_USUAL;
    this.canvas.addEventListener("mousedown", (e) => {
      if (e.button !== 0) return;
      const x = e.offsetX;
      if (x > MARGIN) view.onSeek(Math.max(0, view.timeAt(x)));
    });
    this.canvas.addEventListener("contextmenu", (e) => { e.preventDefault(); view.onContext(Math.max(0, view.timeAt(e.offsetX)), e); });
    this.canvas.addEventListener("wheel", (e) => {
      if (e.ctrlKey) { e.preventDefault(); view.zoom(e.deltaY < 0 ? 1.25 : 0.8); }
      else if (e.shiftKey) { e.preventDefault(); view.viewTime = Math.max(0, view.viewTime - (e.deltaY < 0 ? 1 : -1) * 80 / view.pps); view.draw(); }
    }, { passive: false });
  }
  get trebleOnly() { return !!this.shift || this.view.clef === "treble"; }
  get bassOnly() { return !this.shift && this.view.clef === "bass"; }
  steps() { return staffPosition(this.high) - staffPosition(this.low) + 10; }
  setLine(result) {
    this.hop = result.hop;
    this.midi = Float32Array.from(result.midi, (m) => (m == null ? NaN : m));
    this.level = result.level && result.level.length === this.midi.length ? result.level : null;
    this.onsets = result.onsets || [];
    this.shift = PL.writtenShift(this.midi);
    this.relayout();
    this.round();
  }
  relayout(room) {
    const t = this.view.transpose;
    const line = [];
    for (const m of this.midi) if (!Number.isNaN(m)) line.push(m - this.shift + t);
    line.sort((a, b) => a - b);
    const pct = (q) => { const p = (line.length - 1) * q, a = Math.floor(p), b = Math.ceil(p); return line[a] + (line[b] - line[a]) * (p - a); };
    const [lo, hi] = line.length ? [pct(0.02), pct(0.98)] : [99, 0];
    const bottom = this.trebleOnly ? 60 : 41, top = this.bassOnly ? 60 : 79;
    this.low = Math.max(LOWEST, Math.min(bottom, Math.floor(lo) - 2));
    this.high = Math.min(HIGHEST, Math.max(top, Math.ceil(hi) + 2));
    const usual = this.view.band ? BAND_STEP : STEP_USUAL;
    if (room != null) this.room = room;
    this.step = this.room ? Math.max(4, Math.min(usual, this.room / this.steps())) : usual;
  }
  round() {
    if (!this.midi.length || !this.view.showNotes) { this.notes = []; return; }
    const times = Array.from(this.midi, (_m, k) => k * this.hop);
    const found = this.view.speech && this.level
      ? PL.speechNotes(times, this.midi, this.level, this.onsets)
      : PL.quarterToneNotes(times, this.midi, { hold: this.view.roundStep === 0.5 ? 0.32 : 0.6 });
    this.notes = PL.roundNotes(found, this.view.roundStep);
  }
  yOf(position, step) { return (staffPosition(this.high) + 4 - position) * step; }

  // On screen, or (print) one line of printed pages: {canvas, width, start, end, step, dpr, title}
  draw(print = null) {
    const v = this.view, c = print ? print.canvas : this.canvas, dpr = print ? print.dpr : window.devicePixelRatio || 1;
    const savedStep = this.step;
    if (print) this.step = print.step;
    const width = print ? print.width : c.parentElement ? c.parentElement.clientWidth : 800, height = Math.round(this.steps() * this.step);
    if (c.width !== Math.round(width * dpr) || c.height !== Math.round(height * dpr)) {
      c.width = Math.round(width * dpr); c.height = Math.round(height * dpr);
      if (!print) { c.style.width = width + "px"; c.style.height = height + "px"; }
    }
    const p = c.getContext("2d");
    p.setTransform(dpr, 0, 0, dpr, 0, 0);
    const step = this.step, left = MARGIN * step / STEP_USUAL, right = width;
    const start = print ? print.start : v.viewTime, end = print ? print.end : start + (right - left) / v.pps;
    const scale = (right - left) / Math.max(1e-6, end - start);
    const xOf = (t) => left + (t - start) * scale;
    const yOf = (midi) => this.yOf(staffPosition(midi), step);
    p.fillStyle = PAPER; p.fillRect(0, 0, width, height);
    p.font = `${Math.max(8, Math.round(0.8 * step))}px sans-serif`;
    p.lineWidth = 1;
    p.setLineDash(print ? [] : [1, 3]);
    for (let semi = this.low; semi <= this.high; semi++) {
      p.strokeStyle = GUIDE; p.beginPath(); p.moveTo(left, yOf(semi)); p.lineTo(right, yOf(semi)); p.stroke();
      if (semi < this.high) { p.strokeStyle = QUARTER_GUIDE; p.beginPath(); p.moveTo(left, yOf(semi + 0.5)); p.lineTo(right, yOf(semi + 0.5)); p.stroke(); }
      if (semi % 12 === 0) { p.fillStyle = "rgba(0,0,0,0.47)"; p.fillText(`C${Math.floor(semi / 12) - 1 + Math.floor(this.shift / 12)}`, left - 1.9 * step, yOf(semi) + 0.35 * step); }
    }
    p.setLineDash([]);
    p.strokeStyle = INK; p.lineWidth = 1.2;
    const lines = [...(this.bassOnly ? [] : [30, 32, 34, 36, 38]), ...(this.trebleOnly ? [] : [18, 20, 22, 24, 26])];
    for (const pos of lines) { const y = this.yOf(pos, step); p.beginPath(); p.moveTo(4, y); p.lineTo(right, y); p.stroke(); }
    p.fillStyle = INK;
    p.font = `${8 * step}px Bravura`;   // one staff space is 2 steps; the font is 4 spaces high
    const treble = { 24: G_CLEF_15MA, 12: G_CLEF_8VA }[this.shift] || G_CLEF;
    if (!this.bassOnly) p.fillText(treble, 0.6 * step, this.yOf(32, step));
    if (!this.trebleOnly) p.fillText(F_CLEF, 0.6 * step, this.yOf(24, step));
    const staffTop = this.yOf(Math.max(...lines), step), staffBottom = this.yOf(Math.min(...lines), step);
    p.beginPath(); p.moveTo(4, staffTop); p.lineTo(4, staffBottom); p.stroke();
    if (print && print.title) { p.font = `bold ${Math.round(1.4 * step)}px sans-serif`; p.fillStyle = INK; p.fillText(print.title, left, 1.5 * step); }
    p.save();
    p.beginPath(); p.rect(left, 0, right - left, height); p.clip();
    p.strokeStyle = BAR; p.lineWidth = 1.2;
    for (const t of v.barTimes(start, end)) {
      if (t >= start && t <= end) { p.beginPath(); p.moveTo(xOf(t), staffTop); p.lineTo(xOf(t), staffBottom); p.stroke(); }
    }
    p.font = `${Math.max(8, Math.round(0.8 * step))}px sans-serif`;
    for (const [t, label] of v.markers()) {
      if (t < start - 1 || t > end) continue;
      p.strokeStyle = MARKER; p.lineWidth = 1.5; p.beginPath(); p.moveTo(xOf(t), 0); p.lineTo(xOf(t), height); p.stroke();
      if (label) { p.fillStyle = MARKER; p.fillText(label, xOf(t) + 3, 1.2 * step); }
    }
    const offset = v.transpose - this.shift;
    if (this.midi.length && this.hop > 0) {
      const first = Math.max(0, Math.floor((start - 0.1) / this.hop));
      const last = Math.min(this.midi.length, Math.floor((end + 0.1) / this.hop) + 1);
      const line = Array.from(this.midi.subarray(first, last), (m) => m + offset);
      if (v.band) this.drawBand(p, line, first, xOf, yOf, step, right - left);
      else {
        p.strokeStyle = LINE; p.globalAlpha = v.showNotes ? 170 / 255 : 1;
        p.lineWidth = Math.max(3, (v.showNotes ? 0.22 : 0.3) * step); p.lineCap = "round"; p.lineJoin = "round";
        p.beginPath();
        let drawing = false, previous = 0;
        const every = Math.max(1, Math.floor(line.length / Math.max(1, 2 * (right - left))));
        for (let i = 0; i < line.length; i += every) {
          const m = line[i];
          if (Number.isNaN(m) || m < this.low - 6 || m > this.high + 6) { drawing = false; continue; }
          const x = xOf((first + i) * this.hop), y = yOf(m);
          if (drawing && Math.abs(m - previous) > 3) drawing = false;
          previous = m;
          if (drawing) p.lineTo(x, y); else { p.moveTo(x, y); drawing = true; }
        }
        p.stroke();
        p.globalAlpha = 1;
      }
    }
    if (v.showNotes) this.drawNotes(p, start, end, xOf, step, offset);
    if (!print && v.playhead >= start && v.playhead <= end) {
      p.strokeStyle = HIGHLIGHT; p.lineWidth = 2;
      p.beginPath(); p.moveTo(xOf(v.playhead), 0); p.lineTo(xOf(v.playhead), height); p.stroke();
    }
    p.restore();
    this.step = savedStep;
  }

  drawBand(p, line, first, xOf, yOf, step, width) {
    p.fillStyle = this.view.showNotes ? "rgba(0,0,0,0.31)" : "#000";
    const half = step, every = Math.max(1, Math.floor(line.length / Math.max(1, 2 * width)));
    const broken = (m) => Number.isNaN(m) || m < this.low - 6 || m > this.high + 6;
    let index = 0;
    p.beginPath();
    while (index < line.length) {
      if (broken(line[index])) { index++; continue; }
      let end = index + 1;
      while (end < line.length && !broken(line[end]) && !(Math.abs(line[end] - line[end - 1]) > 3)) end++;
      let run = Float64Array.from(line.slice(index, end));
      if (run.length >= 5) run = smooth(run, 5);
      let speed;
      if (run.length > 2) {
        const g = new Float64Array(run.length);   // np.gradient
        g[0] = (run[1] - run[0]) / this.hop; g[run.length - 1] = (run[run.length - 1] - run[run.length - 2]) / this.hop;
        for (let k = 1; k < run.length - 1; k++) g[k] = (run[k + 1] - run[k - 1]) / (2 * this.hop);
        speed = smooth(g.map(Math.abs), Math.min(9, g.length));
      } else speed = new Float64Array(run.length);
      const thick = Array.from(speed, (s) => Math.min(1, Math.max(BAND_THINNEST, 1 - (s - BAND_STEADY) / (BAND_RACING - BAND_STEADY) * (1 - BAND_THINNEST))));
      const picks = [];
      for (let k = 0; k < run.length; k += every) picks.push(k);
      if (picks[picks.length - 1] !== run.length - 1) picks.push(run.length - 1);
      const xs = picks.map((k) => xOf((first + index + k) * this.hop)), ys = picks.map((k) => yOf(run[k])), fs = picks.map((k) => thick[k]);
      if (picks.length > 1) {
        p.moveTo(xs[0], ys[0] - half * fs[0]);
        for (let k = 1; k < picks.length; k++) p.lineTo(xs[k], ys[k] - half * fs[k]);
        for (let k = picks.length - 1; k >= 0; k--) p.lineTo(xs[k], ys[k] + half * fs[k]);
        p.closePath();
      }
      for (const k of picks.length > 1 ? [0, picks.length - 1] : [0]) {
        p.moveTo(xs[k] + 0.6 * half * fs[k], ys[k]);
        p.ellipse(xs[k], ys[k], 0.6 * half * fs[k], half * fs[k], 0, 0, 2 * Math.PI);
      }
      index = end;
    }
    p.fill("nonzero");
  }

  drawNotes(p, start, end, xOf, step, offset) {
    const v = this.view, space = 2 * step;
    const glyphs = v.style === "arabic" ? ARABIC : ACCIDENTAL;
    let previous = null;
    for (const [s, e, pitch, actual] of this.notes) {
      const rising = previous == null || pitch >= previous;
      previous = pitch;
      if (e < start || s > end) continue;
      const written = pitch + offset;
      if (written < this.low - 4 || written > this.high + 4) continue;
      const [letter, octave, alter] = PL.spellMicro(written, v.style, rising);
      const position = octave * 7 + LETTER_STEP[letter];
      const y = this.yOf(position, step), x = xOf(s);
      p.strokeStyle = INK; p.lineWidth = 1;
      for (const l of ledgers(position, this.trebleOnly, this.bassOnly)) {
        const ly = this.yOf(l, step);
        p.beginPath(); p.moveTo(x - 0.3 * space, ly); p.lineTo(x + 1.55 * space, ly); p.stroke();
      }
      p.fillStyle = INK;
      p.beginPath(); p.ellipse(x + 0.625 * space, y, 0.625 * space, 0.45 * space, 0, 0, 2 * Math.PI); p.fill();
      p.lineWidth = Math.max(1.5, 0.25 * step);
      p.beginPath(); p.moveTo(x + 1.25 * space, y); p.lineTo(Math.max(x + 1.25 * space, xOf(e)), y); p.stroke();
      const glyph = glyphs[String(alter)];
      if (glyph) { p.font = `${space * 4}px Bravura`; p.fillText(glyph, x - 1.1 * space, y); }
      if (v.style === "cents") {
        const label = PL.centsLabel(actual + offset, written);
        if (label) { p.font = `${Math.max(8, Math.round(0.9 * step))}px sans-serif`; p.fillText(label, x, y - 0.9 * space); }
      }
    }
  }
}

export class PitchView {
  // holder: the element the staves go in; the page's own row of options is wired by the app.
  constructor(holder, { onSeek = () => {}, onContext = () => {}, barTimes = () => [], markers = () => [] } = {}) {
    this.holder = holder;
    this.onSeek = onSeek; this.onContext = onContext;
    this.beatBars = barTimes; this.markers = markers;
    this.pps = 120; this.viewTime = 0; this.playhead = 0; this.transpose = 0;
    this.showNotes = false; this.style = "stein"; this.roundStep = 0.5; this.speech = false; this.band = false;
    this.clef = "both"; this.barMode = "beat"; this.seconds = 5;
    this.staves = new Map(); this.labels = { whole: "Whole recording" }; this.follow = "whole";
    this.staff("whole");
  }
  staff(key) {
    if (!this.staves.has(key)) {
      const s = new Staff(this, key, this.labels[key] || key[0].toUpperCase() + key.slice(1));
      this.holder.append(s.title, s.canvas);
      this.staves.set(key, s);
    }
    return this.staves.get(key);
  }
  shown() {
    if (this.follow === "all") return Object.keys(this.labels).filter((k) => k !== "whole").length
      ? Object.keys(this.labels).filter((k) => k !== "whole") : ["whole"];
    return [this.follow];
  }
  setParts(names) {   // [[key, label]]; split tracks follow every part at first
    const had = Object.keys(this.labels).length > 1;
    this.labels = { whole: "Whole recording", ...Object.fromEntries(names) };
    if (names.length && !had) this.follow = "all";
    if (!names.length) this.follow = "whole";
    for (const [key, s] of this.staves) {
      if (key !== "whole" && !(key in this.labels)) { s.title.remove(); s.canvas.remove(); this.staves.delete(key); }
      else s.title.textContent = this.labels[key] || key;
    }
  }
  clear() {
    for (const [key, s] of [...this.staves]) if (key !== "whole") { s.title.remove(); s.canvas.remove(); this.staves.delete(key); }
    const w = this.staff("whole");
    w.midi = new Float32Array(0); w.notes = []; w.shift = 0;
    this.labels = { whole: "Whole recording" }; this.follow = "whole";
  }
  wanted() { return this.shown().filter((k) => !this.staff(k).midi.length); }
  setLine(key, result) { this.staff(key).setLine(result); this.arrange(); }
  options(o) {
    Object.assign(this, o);
    const entry = WRITE_AS.find((w) => w[2] === this.style) || WRITE_AS[0];
    this.roundStep = entry[1];
    for (const s of this.staves.values()) { s.round(); }
    this.arrange();
  }
  arrange() {
    const keys = this.shown();
    for (const k of keys) this.staff(k);
    for (const [k, s] of this.staves) {
      const on = keys.includes(k);
      s.canvas.style.display = on ? "" : "none";
      s.title.style.display = on && keys.length > 1 ? "" : "none";
    }
    const room = this.holder.clientHeight - (keys.length > 1 ? 24 * keys.length : 0);
    for (const k of keys) this.staves.get(k).relayout(Math.max(1, Math.floor(room / keys.length)));
    this.draw();
  }
  timeAt(x) { return this.viewTime + (x - MARGIN) / this.pps; }
  zoom(f) { this.pps = Math.max(8, Math.min(2000, this.pps * f)); this.draw(); }
  barTimes(start, end) {
    if (this.barMode === "beat") return this.beatBars();
    if (this.barMode === "seconds") {
      const out = [];
      for (let k = Math.floor(Math.max(0, start - 1) / this.seconds); k <= Math.ceil((end + 1) / this.seconds); k++) out.push(k * this.seconds);
      return out;
    }
    return [];
  }
  setPlayhead(seconds, playing) {
    this.playhead = seconds;
    const w = (this.holder.clientWidth || 800) - MARGIN, shown = w / this.pps;
    if (playing || seconds < this.viewTime || seconds > this.viewTime + shown) this.viewTime = Math.max(0, seconds - 0.25 * shown);
    this.draw();
  }
  draw() { for (const k of this.shown()) if (this.staves.has(k)) this.staves.get(k).draw(); }

  // Printed pages (desktop export_pdf): landscape, a line 10 s (less where notes come thick and fast); split, every
  // part's staff in each line, named, one line a page, otherwise two lines a page. Returns one canvas per page.
  pages(start = 0, end = null) {
    const staves = this.shown().map((k) => this.staves.get(k)).filter((s) => s && s.midi.length);
    if (!staves.length) return [];
    end = end ?? Math.max(...staves.map((s) => s.midi.length * s.hop));
    const W = 1500, H = Math.round(1500 * 7.5 / 10);   // Letter landscape inside the margins, at about 150 dpi
    const perPage = staves.length === 1 ? 2 : 1, system = H / perPage;
    const step = system / staves.reduce((sum, s) => sum + s.steps(), 0);
    let secondsPerLine = 10;
    const starts = staves.filter(() => this.showNotes).flatMap((s) => s.notes.map((n) => n[0])).filter((t) => t >= start && t < end).sort((a, b) => a - b);
    if (starts.length > 4 * staves.length) {
      const gaps = starts.slice(1).map((t, k) => t - starts[k]).sort((a, b) => a - b);
      const q = (gaps.length - 1) * 0.25, gap = (gaps[Math.floor(q)] + (gaps[Math.ceil(q)] - gaps[Math.floor(q)]) * (q - Math.floor(q))) * staves.length;
      const room = W - MARGIN * step / STEP_USUAL;
      secondsPerLine = Math.min(10, Math.max(1.5, room * gap / (3.2 * 2 * step)));
    }
    const lines = Math.max(1, Math.ceil((end - start) / secondsPerLine));
    const out = [];
    let page = null, y = 0;
    for (let index = 0; index < lines; index++) {
      if (index % perPage === 0) {
        page = document.createElement("canvas"); page.width = W; page.height = H;
        const g = page.getContext("2d"); g.fillStyle = PAPER; g.fillRect(0, 0, W, H);
        out.push(page); y = 0;
      }
      const a = start + index * secondsPerLine, b = Math.min(end, a + secondsPerLine);
      for (const s of staves) {
        const line = document.createElement("canvas");
        s.draw({ canvas: line, width: Math.round(W * (b - a) / secondsPerLine), start: a, end: b, step, dpr: 1,
                 title: staves.length > 1 ? (this.labels[s.key] || s.key) : null });
        page.getContext("2d").drawImage(line, 0, y);
        y += line.height;
      }
    }
    return out;
  }
}
