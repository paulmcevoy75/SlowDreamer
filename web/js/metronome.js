// The metronome window, as on the desktop (src/ui/metronome_window.py, metronome_trainer.py and
// src/features/tempo_trainer.py): Songtronome's Simple mode. One bar of any time signature, looping; each beat can be
// subdivided, and every dot can be normal, accented, a crash or silent. It has its own sound, so it plays with or
// without the music. Clicks are scheduled ahead on the Web Audio clock by a 25 ms timer (setInterval, so it keeps
// time in a background tab). Its own trainer starts slow and works up to a target tempo.

export const RATE = 44100;
export const SOUNDS = [["click", "Click"], ["beep", "Beep"], ["clave", "Clave"], ["wood", "Woodblock"], ["cowbell", "Cowbell"],
  ["rim", "Rimshot"], ["hat", "Hi-hat"]];
export const SUBS = [[1, "Sub"], [2, "2 · 8ths"], [3, "3 · triplets"], [4, "4 · 16ths"], [6, "6 · sextuplets"], [8, "8 · 32nds"],
  [5, "5"], [7, "7"], [9, "9"], [10, "10"], [11, "11"]];
export const MARKS = ["", "acc", "crash", "mute"];  // click a dot: accent, crash, silent, back to normal
const DOT_COLOURS = { "": "#cdd3e6", acc: "#fe640b", crash: "#d20f39", mute: "#ffffff" };
export const LOW = 4, HIGH = 300;
export const ONLY = [["all", "All"], ["one", "Only 1"], ["two_four", "Only 2 and 4"]];
const TOPS = [["off", "Off"], ["crash", "Crash cymbal"], ["cowbell", "Cowbell"]];
export const SWING_MOST = 1 / 6;  // at 100% swing the second eighth note lands on the last triplet (2/3 of the beat)
export const LIFT = 2.2;  // how much the metronome is lifted before it is rounded off at full level
const KEY = "sd:metronome";
const AHEAD = 0.15, AHEAD_HIDDEN = 1.5;  // seconds scheduled ahead (more in a hidden tab, whose timers slow to 1 s)

// Python's round(): halves go to the even number, so the numbers match the desktop's.
export function pyRound(x) {
  const r = Math.round(x);
  return Math.abs(x % 1) === 0.5 && r % 2 !== 0 ? r - 1 : r;
}
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const has = (pairs, v) => pairs.some((p) => p[0] === v);
function num(v) {
  if (v === null || v === undefined || v === "" || typeof v === "boolean") return NaN;
  return Number(v);
}

// ----- the tempo trainer (tempo_trainer.py) -----

export const MODES = [["steps", "Steps"], ["taper", "Tapered"], ["frog", "Frog in the pot"]];
export const CURVES = [["gentle", "Gentle"], ["medium", "Medium"], ["steep", "Steep start"], ["eq1", "Equal-effort, small steps"],
  ["eq2", "Equal-effort, medium steps"], ["eq3", "Equal-effort, big steps"]];
export const EQ = { eq1: 0.15, eq2: 0.25, eq3: 0.4 };  // share of the gap left that each step closes
const POW = { gentle: 1.6, medium: 2.5, steep: 4 };  // climb so far = 1 - (1 - time share) ** power
export const TRAINER_MARKS = [["crash", "Crash"], ["cowbell", "Cowbell"], ["off", "Off"]];
export const AT_END = [["keep", "Keep playing"], ["stop", "Stop"]];

export function defaultConfig() {
  return { on: false, mode: "steps", start_by: "pct", start: 70, target: 0, reps: 2, inc_by: "pct", inc: 5,
    minutes: 10, curve: "medium", frog_by: "min", frog_min: 10, frog_reps: 20, bars: 4, at_end: "keep", mark: "crash" };
}

export function cleanConfig(config) {
  const d = defaultConfig(), c = { ...d, ...(config || {}) };
  const number = (key, low, high) => {
    const v = num(c[key]);
    c[key] = Number.isNaN(v) ? d[key] : clamp(v, low, high);
  };
  c.on = Boolean(c.on);
  if (!has(MODES, c.mode)) c.mode = "steps";
  if (!has(CURVES, c.curve)) c.curve = "medium";
  for (const [key, values] of [["start_by", ["pct", "bpm"]], ["inc_by", ["pct", "bpm"]], ["frog_by", ["min", "reps"]],
    ["at_end", AT_END.map((p) => p[0])], ["mark", TRAINER_MARKS.map((p) => p[0])]]) if (!values.includes(c[key])) c[key] = d[key];
  for (const [key, low, high] of [["start", 1, 400], ["target", 0, 400], ["inc", 0.5, 100], ["minutes", 1, 120], ["frog_min", 1, 120]]) number(key, low, high);
  for (const [key, low, high] of [["reps", 1, 50], ["frog_reps", 1, 200], ["bars", 1, 64]]) { number(key, low, high); c[key] = pyRound(c[key]); }
  return c;
}

export const timed = (c) => c.mode === "taper" && !(c.curve in EQ);

function curveY(c, share) {
  share = clamp(share, 0, 1);
  return 1 - Math.pow(1 - share, POW[c.curve] ?? 2.5);
}

// [target, start] in BPM; a target of 0 means the metronome's own tempo.
export function targets(c, base) {
  const target = Math.max(5, pyRound((c.target || base) * 100) / 100);
  const start = c.start_by === "pct" ? target * c.start / 100 : c.start;
  return [target, Math.max(5, Math.min(target, start))];
}

// The tempo after a step, for Steps and equal-effort.
function nextTempo(c, bpm, target) {
  if (c.mode === "steps") {
    const up = c.inc_by === "pct" ? bpm * c.inc / 100 : c.inc;
    return Math.min(target, bpm + Math.max(0.5, up));
  }
  const after = bpm + Math.max(1, (target - bpm) * (EQ[c.curve] ?? 0.25));
  return target - after < 0.75 ? target : Math.min(target, after);
}

const repeatSeconds = (c, base, perBar, unit) => c.bars * perBar * (4 / unit) * 60 / base;

function frogSeconds(c, base, start, target, rep) {
  if (c.frog_by === "min") return Math.max(10, c.frog_min * 60);
  return Math.max(10, c.frog_reps * rep * base / ((start + target) / 2));
}

// Each repeat's start time and tempo (steps), the smooth line for the graph, the climb's length T and the time in all.
export function plan(c, base, perBar = 4, unit = 4) {
  const [target, start] = targets(c, base);
  const rep0 = repeatSeconds(c, base, perBar, unit);
  const repAt = (bpm) => rep0 * base / bpm;
  const steps = [];
  let line = [], t = 0, bpm = start, k = 0, atTarget = 0, T = 0;
  if (c.mode === "frog") {
    T = frogSeconds(c, base, start, target, rep0);
    line = [[0, start], [T, target], [T * 1.15, target]];
    while (t < T * 1.15 && k < 400) {
      const b = start + (target - start) * Math.min(1, t / T);
      steps.push([t, b]);
      t += repAt(b);
      k += 1;
    }
    return { target, start, steps, line, T, total: T };
  }
  if (timed(c)) {
    T = Math.max(30, c.minutes * 60);
    for (let i = 0; i <= 60; i++) line.push([i / 60 * T, start + (target - start) * curveY(c, i / 60)]);
  }
  while (k < 400) {
    steps.push([t, bpm]);
    if (bpm >= target) atTarget += 1;
    if (atTarget > Math.max(1, c.reps)) break;
    t += repAt(bpm);
    k += 1;
    if (timed(c)) bpm = t >= T ? target : start + (target - start) * curveY(c, t / T);
    else if (k % Math.max(1, c.reps) === 0) bpm = nextTempo(c, bpm, target);
  }
  return { target, start, steps, line, T, total: t };
}

export function fmt(value) {
  const r = pyRound(value * 100) / 100;
  return r === Math.trunc(r) ? String(Math.trunc(r)) : r.toFixed(2);
}

export function summary(c, p) {
  if (c.mode === "frog") return `From ${fmt(p.start)} to ${fmt(p.target)} BPM over ${(p.T / 60).toFixed(1)} minutes.`;
  const minutes = p.total / 60;
  const length = minutes < 1 ? `${pyRound(minutes * 60)} seconds` : `${minutes.toFixed(1)} minutes`;
  return `${p.steps.length} repeats, from ${fmt(p.start)} to ${fmt(p.target)} BPM, about ${length} in all.`;
}

export function explain(c) {
  let text;
  if (c.mode === "steps") text = "Speeds up by the same amount after every few repeats.";
  else if (c.mode === "taper") {
    text = c.curve in EQ ? "Each step closes the same share of the gap that's left, so the jumps get smaller as you near the target."
      : "Big jumps while the tempo is low, smaller and smaller ones as you near the target. The tempo changes at the end of each repeat.";
  } else text = "The tempo climbs smoothly and steadily, without waiting for the repeats: a straight line on the graph.";
  return `${text} One repeat here is ${c.bars} bar${c.bars > 1 ? "s" : ""}.`;
}

// A training run as the metronome plays: the tempo for each bar (or each beat, climbing like a frog).
export class Run {
  constructor(c, base, perBar, unit) {
    this.c = c;
    this.plan = plan(c, base, perBar, unit);
    this.index = 0;
    this.held = false;
    this.finished = false;
    this.elapsed = 0;  // seconds of training heard (frog: where on the climb)
    this.marked = false;  // a new tempo started on this bar: its own sound on beat 1
  }

  get frog() { return this.c.mode === "frog"; }

  tempo() {
    const p = this.plan;
    if (this.frog) return p.start + (p.target - p.start) * Math.min(1, this.elapsed / p.T);
    return p.steps[Math.min(this.index, p.steps.length - 1)][1];
  }

  // The end of a repeat: the next step of the plan, unless held. False when the training should stop.
  repeatDone() {
    if (this.held) return true;
    const p = this.plan;
    if (this.frog) {
      this.index += 1;
      if (this.c.at_end === "stop" && this.elapsed >= p.T * 1.15 - 1e-3) this.finished = true;
      return !this.finished;
    }
    if (this.index + 1 < p.steps.length) {
      const was = this.tempo();
      this.index += 1;
      this.marked = Math.abs(this.tempo() - was) > 1e-6 && this.c.mark !== "off";
    } else if (this.c.at_end === "stop") this.finished = true;
    return !this.finished;
  }

  advance(seconds) { if (!this.held) this.elapsed += seconds; }

  status() {
    const p = this.plan, now = this.tempo();
    let text = `${fmt(now)} → ${fmt(p.target)} BPM · repeat ${this.index + 1}`;
    if (now >= p.target - 0.005) text += " · at target";
    if (this.held) text += " · holding";
    return text;
  }
}

// ----- the bar -----

export function defaultState() {
  return { n: 4, d: 4, bpm: 100, sound: "click", vol: 1.0, beats: [], top: "off", top_every: true, only: "all", swing: 0 };
}

// Where a part of a beat falls: with eighth notes (2 to a beat) the second is pushed late by the swing (0-100 %).
export function swung(fraction, sub, swing) {
  if (sub === 2 && fraction === 0.5 && swing) return 0.5 + SWING_MOST * clamp(swing, 0, 100) / 100;
  return fraction;
}

// Whether beat k (0 = beat 1) sounds with the "Beats" choice: all, only 1, or only 2 and 4 (every even beat).
export function beatSounds(state, k) {
  const only = state.only ?? "all";
  return only === "all" || (only === "one" && k === 0) || (only === "two_four" && k % 2 === 1);
}

export function cleanState(state) {
  const s = { ...defaultState(), ...(state || {}) };
  s.n = clamp(Math.trunc(num(s.n) || 4), 1, 16);
  s.d = [2, 4, 8, 16].includes(s.d) ? s.d : 4;
  s.bpm = clamp(pyRound(num(s.bpm) || 100), LOW, HIGH);
  if (!has(SOUNDS, s.sound)) s.sound = "click";
  if (!["off", "crash", "cowbell"].includes(s.top)) s.top = "off";
  if (!has(ONLY, s.only)) s.only = "all";
  const swing = s.swing ? num(s.swing) : 0;
  s.swing = Number.isNaN(swing) ? 0 : clamp(pyRound(swing / 5) * 5, 0, 100);
  const beats = Array.isArray(s.beats) ? [...s.beats] : [];
  for (let k = 0; k < s.n; k++) {
    const beat = k < beats.length && beats[k] && typeof beats[k] === "object" && !Array.isArray(beats[k]) ? beats[k] : {};
    const raw = Math.trunc(num(beat.sub ?? 1));
    const sub = raw >= 1 && raw <= 11 ? raw : 1;
    const marks = {};
    for (const [j, m] of Object.entries(beat.marks || {})) if (MARKS.slice(1).includes(m) && parseInt(j, 10) < sub) marks[String(j)] = m;
    if (k < beats.length) beats[k] = { sub, marks };
    else beats.push({ sub, marks });
  }
  s.beats = beats;
  s.trainer = cleanConfig(s.trainer);
  return s;
}

// [{at: fraction of the beat, layers: [sound keys], j: part}] for beat k of bar `bar` (0 = the first bar played).
// A key is "crash", "top-cowbell" or "<sound>:<level>" (level 2 beat 1, 1 a beat, 0 a part, 3 an accent).
export function hitsForBeat(s, k, bar) {
  const beat = s.beats[k], out = [], sounds = beatSounds(s, k);
  for (let j = 0; j < beat.sub; j++) {
    const mark = sounds ? beat.marks[String(j)] ?? "" : "mute";
    const top = k === 0 && j === 0 && s.top !== "off" && (s.top_every || bar === 0);
    const layers = [];
    if (top) layers.push(s.top === "crash" ? "crash" : "top-cowbell");
    if (mark === "crash") {
      if (!(top && s.top === "crash")) layers.push("crash");
    } else if (mark === "acc") {
      if (!top) layers.push(`${s.sound}:3`);
    } else if (mark !== "mute" && !top) layers.push(`${s.sound}:${k === 0 && j === 0 ? 2 : j === 0 ? 1 : 0}`);
    out.push({ at: swung(j / beat.sub, beat.sub, s.swing ?? 0), layers, j });
  }
  return out;
}

// ----- the sounds, synthesised as on the desktop -----

function env(n, decay, rate, attack = 0.002) {
  const out = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    const t = i / rate;
    out[i] = Math.min(1, t / attack) * Math.exp(-t / (decay / 6.9));  // about -60 dB at `decay`
  }
  return out;
}

function osc(kind, freq, peak, decay, rate) {
  const n = Math.trunc((decay + 0.02) * rate), e = env(n, decay, rate), out = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    const phase = ((freq * i) / rate) % 1;
    const wave = kind === "sine" ? Math.sin(2 * Math.PI * phase) : kind === "triangle" ? 4 * Math.abs(phase - 0.5) - 1 : phase < 0.5 ? 1 : -1;
    out[i] = peak * wave * e[i];
  }
  return out;
}

function mix(...parts) {
  const out = new Float64Array(Math.max(...parts.map((p) => p.length)));
  for (const p of parts) for (let i = 0; i < p.length; i++) out[i] += p[i];
  return out;
}

// White noise from -1 to 1, the same every time for a seed (not numpy's numbers, but the same kind of sound).
function noise(n, seed) {
  let a = (seed * 2654435761) >>> 0;
  const out = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    out[i] = (((t ^ (t >>> 14)) >>> 0) / 4294967296) * 2 - 1;
  }
  return out;
}

const diff = (a) => a.subarray(1).map((v, i) => v - a[i]);
const scale = (a, g) => a.map((v) => v * g);

// numpy's convolve(a, ones(m) / m, mode="same"): a moving average, centred as numpy centres it.
function boxSame(a, m) {
  const n = a.length, off = (m - 1) >> 1, out = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    let sum = 0;
    for (let j = i + off - m + 1; j <= i + off; j++) if (j >= 0 && j < n) sum += a[j];
    out[i] = sum / m;
  }
  return out;
}

export function cowbell(accent, rate = RATE) {
  const hit = mix(...[587, 845].map((f) => osc("square", f * (accent ? 1.1 : 1), 0.45, 0.3, rate)));
  // a rough band-pass: take away the low end and the very top
  const smooth = boxSame(hit, 4), low = boxSame(smooth, 40);
  return smooth.map((v, i) => 0.8 * (v - low[i]));
}

// One hit as samples. level 2: beat 1, 1: a beat, 0: a subdivision, 3: a tapped accent (as Songtronome).
export function hitSound(sound, level, rate = RATE) {
  const gain = { 3: 1.15, 2: 1.0, 1: 0.75, 0: 0.45 }[level];
  const accent = level >= 2;
  let hit;
  if (sound === "beep") hit = osc("sine", accent ? 1760 : level === 1 ? 1320 : 990, 0.7, 0.07, rate);
  else if (sound === "clave") hit = mix(...[[2480, 0.8], [1650, 0.28]].map(([f, a]) => osc("sine", f * (accent ? 1.12 : 1), a, 0.07, rate)));
  else if (sound === "wood") {
    const f = accent ? 1100 : level === 1 ? 880 : 760;
    hit = mix(osc("triangle", f, 0.9, 0.06, rate), osc("sine", f * 2.7, 0.25, 0.03, rate));
  } else if (sound === "cowbell") hit = cowbell(accent, rate);
  else if (sound === "rim") {
    const n = Math.trunc(0.06 * rate), e = env(n, 0.03, rate), z = noise(n, 3);
    hit = mix(osc("square", accent ? 1900 : 1700, 0.35, 0.04, rate), z.map((v, i) => 0.5 * v * e[i]));
  } else if (sound === "hat") {
    const n = Math.trunc((accent ? 0.25 : 0.06) * rate), bright = diff(noise(n + 1, 5)), e = env(n, accent ? 0.25 : 0.05, rate);
    hit = bright.map((v, i) => 0.5 * v * e[i]);
  } else {  // click: a short triangle, beat 1 higher
    const f = level === 0 ? 2637 : level === 1 ? 1046 : 1760;
    hit = osc("triangle", f, level === 0 ? 0.35 : level === 1 ? 0.5 : 0.9, level === 0 ? 0.03 : 0.06, rate);
  }
  return Float32Array.from(scale(hit, gain));
}

export function crashSound(rate = RATE) {
  const n = Math.trunc(1.2 * rate), bright = diff(noise(n + 1, 11)), e = env(n, 1.2, rate, 0.001);
  return Float32Array.from(bright.map((v, i) => 0.55 * v * e[i]));
}

// The samples for a key from hitsForBeat (or a trainer mark).
export function soundFor(key, rate = RATE) {
  if (key === "crash") return crashSound(rate);
  if (key === "top-cowbell") return Float32Array.from(cowbell(true, rate));
  const [sound, level] = key.split(":");
  return hitSound(sound, +level, rate);
}

// ----- the sound engine -----

// Each beat's hits are worked out as it comes round, so a new tempo, time signature or dot takes effect at the next
// beat. The clicks pass through a tanh, lifted by LIFT, as the desktop's output: louder without harsh clipping.
export class MetronomeEngine {
  constructor(state, audioContext) {
    this.state = state;
    this.audioContext = audioContext;
    this.playing = false;
    this.cache = new Map();
    this.current = null;  // [beat, part] last heard, for the display
    this.bars = 0;
    this.trainer = null;  // a Run while training
    this.doneAt = null;  // the time where a training that stops at its target ends
    this.timer = null;
  }

  // The output: volume, then the lift and rounding off. MOST is the loudest sum the curve covers before it flattens.
  output(ctx) {
    if (this.ctx === ctx) return;
    this.ctx = ctx;
    this.cache.clear();
    const MOST = 8, points = 16385, curve = new Float32Array(points);
    for (let i = 0; i < points; i++) {
      const u = (i / (points - 1)) * 2 - 1;
      curve[i] = Math.tanh(LIFT * MOST * u) / Math.tanh(LIFT);
    }
    this.volume = ctx.createGain();
    const into = ctx.createGain();
    into.gain.value = 1 / MOST;
    const shaper = ctx.createWaveShaper();
    shaper.curve = curve;
    this.volume.connect(into).connect(shaper).connect(ctx.destination);
    this.setVolume(this.state.vol);
  }

  setVolume(vol) { if (this.volume) this.volume.gain.value = vol; }

  buffer(key) {
    if (!this.cache.has(key)) {
      const samples = soundFor(key, this.ctx.sampleRate);
      const b = this.ctx.createBuffer(1, samples.length, this.ctx.sampleRate);
      b.getChannelData(0).set(samples);
      this.cache.set(key, b);
    }
    return this.cache.get(key);
  }

  // From the top: the first beat 50 ms in.
  reset() {
    this.nextBeat = this.ctx.currentTime + 0.05;
    this.beat = 0;
    this.bars = 0;
    this.repeatSeen = null;
    this.sources = [];  // [source, time]
    this.heard = [];  // [time, beat, part]
    this.current = null;
    this.doneAt = null;
  }

  start() {
    if (this.playing) return;
    const ctx = this.audioContext();
    if (!ctx) throw new Error("No sound");
    this.output(ctx);
    if (ctx.state === "suspended") ctx.resume();
    this.reset();
    this.playing = true;
    this.schedule();
    this.timer = setInterval(() => this.schedule(), 25);
  }

  stop() {
    this.playing = false;
    clearInterval(this.timer);
    this.timer = null;
    for (const [source] of this.sources || []) { try { source.stop(); } catch { /* already over */ } }
    this.sources = [];
    this.heard = [];
    this.current = null;
  }

  // The tempo playing: the trainer's while it runs.
  tempo() { return this.trainer ? this.trainer.tempo() : this.state.bpm; }
  secondsPerBeat() { return 60 / this.tempo() * 4 / this.state.d; }

  // The desktop's callback, on the audio clock: every beat that starts within the look-ahead is worked out and its
  // hits are scheduled.
  schedule() {
    if (!this.playing) return;
    const ctx = this.ctx, now = ctx.currentTime;
    const end = now + (typeof document !== "undefined" && document.hidden ? AHEAD_HIDDEN : AHEAD);
    const s = this.state;
    while (this.nextBeat < end && this.doneAt === null) {
      const k = this.beat % s.n;
      const run = this.trainer;
      if (run && k === 0 && this.bars && this.bars % run.c.bars === 0 && this.repeatSeen !== this.bars) {
        this.repeatSeen = this.bars;  // a repeat ended: the trainer's next step
        if (!run.repeatDone()) { this.doneAt = this.nextBeat; break; }
      }
      const length = this.secondsPerBeat();
      const hits = hitsForBeat(s, k, this.bars);
      if (run && run.marked && k === 0) {
        run.marked = false;  // a new tempo: its own sound on that beat 1, as Songtronome
        hits[0].layers.push(run.c.mark === "crash" ? "crash" : "top-cowbell");
      }
      for (const { at, layers, j } of hits) {
        const time = this.nextBeat + at * length;
        for (const key of layers) {
          const source = ctx.createBufferSource();
          source.buffer = this.buffer(key);
          source.connect(this.volume);
          source.start(Math.max(time, now));
          this.sources.push([source, time]);
        }
        this.heard.push([time, k, j]);
      }
      if (run) run.advance(length);
      this.nextBeat += length;
      this.beat = (this.beat + 1) % s.n;
      if (this.beat === 0) this.bars += 1;
    }
    // forget sources long finished (the longest sound, the crash, is 1.2 s)
    this.sources = this.sources.filter(([, time]) => time > now - 2);
  }

  // The beat and part heard now (allowing for the output's delay), for the display.
  heardNow() {
    if (!this.playing) return null;
    const at = this.ctx.currentTime - (this.ctx.outputLatency || 0);
    while (this.heard.length && this.heard[0][0] <= at) {
      const [, k, j] = this.heard.shift();
      this.current = [k, j];
    }
    return this.current;
  }
}

// ----- the window -----

const STYLE = `
dialog.metronome { max-width: min(980px, 96vw); }
.metronome .row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin: 8px 0; }
.metronome .note { font-size: 30px; }
.metronome .bpm { font-size: 32px; font-weight: 700; width: 110px; height: 62px; text-align: center; }
.metronome .bpm::-webkit-inner-spin-button, .metronome .bpm::-webkit-outer-spin-button { -webkit-appearance: none; margin: 0; }
.metronome .bpm { -moz-appearance: textfield; }
.metronome .where { min-width: 70px; }
.metronome .play { min-width: 90px; min-height: 44px; font-size: 16px; font-weight: 600; }
.metronome .tempo-slider { flex: 1; min-width: 160px; }
.metronome .pm { width: 30px; height: 30px; padding: 0; }
.metronome .chip { width: 30px; height: 26px; padding: 0; }
.metronome .vol { width: 90px; }
.metronome .swing { width: 120px; }
.metronome .swing-value { min-width: 36px; }
.metronome button.held { background: #40a02b; border-color: #40a02b; color: white; font-weight: 600; }
.metronome .trainer-status { color: #1e66f5; font-weight: 600; }
.metronome .bar { display: grid; gap: 4px 10px; justify-items: center; align-items: center; padding: 8px 0; }
.metronome .bar .num { font-weight: 600; }
.metronome .dots { display: flex; align-items: center; gap: 2px; }
.metronome .dot { padding: 0; border-radius: 50%; border: 2px solid; }
.metronome .dot:hover:not(:disabled) { filter: brightness(1.15); }
.metronome .metro-hint b { color: var(--ink); }
dialog.metronome-trainer { max-width: min(560px, 96vw); }
.metronome-trainer .chips { display: flex; gap: 6px; }
.metronome-trainer .form { display: grid; grid-template-columns: auto 1fr; gap: 6px 10px; align-items: center; margin: 10px 0; }
.metronome-trainer .form > div { display: flex; align-items: center; gap: 6px; }
.metronome-trainer canvas { width: 100%; height: 170px; min-width: 420px; display: block; }
`;

function addStyle() {
  if (document.getElementById("metronome-style")) return;
  const style = document.createElement("style");
  style.id = "metronome-style";
  style.textContent = STYLE;
  document.head.append(style);
}

function el(tag, props = {}, children = []) {
  const e = document.createElement(tag);
  Object.assign(e, props);
  for (const c of children) e.append(c);
  return e;
}

function select(options, value) {
  const s = el("select");
  for (const [v, text] of options) s.append(el("option", { textContent: text, value: String(v), selected: v === value }));
  return s;
}

// A button that repeats while held, as Qt's auto-repeat tool buttons.
function repeating(button, action) {
  let wait = null, again = null;
  const end = () => { clearTimeout(wait); clearInterval(again); };
  button.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    action();
    wait = setTimeout(() => { again = setInterval(action, 100); }, 300);
  });
  for (const type of ["pointerup", "pointerleave", "pointercancel"]) button.addEventListener(type, end);
  button.addEventListener("keydown", (e) => { if (e.key === "Enter") action(); });
}

export class Metronome {
  constructor(dialog, { audioContext } = {}) {
    addStyle();
    this.dialog = dialog;
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(KEY) || "{}") || {}; } catch { saved = {}; }
    this.state = cleanState(saved);
    this.engine = new MetronomeEngine(this.state, audioContext);
    this.taps = [];
    this.dots = new Map();
    this.lit = null;
    this.timer = null;
    this.build();
    this.render();
  }

  get running() { return this.engine.playing; }

  open() { if (!this.dialog.open) this.dialog.showModal(); }

  build() {
    const d = this.dialog;
    d.classList.add("metronome");
    d.innerHTML = "";
    this.bpm = el("input", { type: "number", min: LOW, max: HIGH, step: 1, className: "bpm",
      title: "Tempo, beats per minute: type it, or use the slider, − and +" });
    this.where = el("span", { className: "where" });
    this.play = el("button", { textContent: "Play", className: "play" });
    const close = el("button", { textContent: "✕", title: "Close", className: "small" });
    d.append(el("h2", { textContent: "Metronome" }),
      el("div", { className: "row" }, [el("span", { textContent: "♩ =", className: "note" }), this.bpm, this.where,
        el("span", { className: "grow" }), this.play, close]));

    const down = el("button", { textContent: "−", className: "pm" }), up = el("button", { textContent: "+", className: "pm" });
    this.slider = el("input", { type: "range", min: LOW, max: HIGH, step: 1, className: "tempo-slider" });
    const tap = el("button", { textContent: "Tap", title: "Tap along to set the tempo" });
    d.append(el("div", { className: "row" }, [down, this.slider, up, tap]));

    this.beatsBox = el("input", { type: "number", min: 1, max: 16, step: 1 });
    this.units = [2, 4, 8, 16].map((v) => el("button", { textContent: String(v), className: "chip" }));
    this.sound = select(SOUNDS, this.state.sound);
    this.volume = el("input", { type: "range", min: 0, max: 300, step: 5, className: "vol" });
    this.only = select(ONLY, this.state.only);
    this.only.title = "Play every beat, only beat 1, or only beats 2 and 4";
    this.top = select(TOPS, this.state.top);
    this.every = select([["1", "Every bar"], ["0", "First bar only"]], "1");
    const label = (text) => el("span", { textContent: text });
    d.append(el("div", { className: "row" }, [label("Time signature"), this.beatsBox, label("/"), ...this.units,
      label("Sound"), this.sound, label("Volume"), this.volume, label("Beats"), this.only,
      label("Top of bar"), this.top, label("Plays"), this.every]));

    this.swing = el("input", { type: "range", min: 0, max: 100, step: 5, className: "swing",
      title: "Swing the eighth notes: the second of each pair comes later, up to a triplet feel at 100%. Works on beats split in 2 (8ths)." });
    this.swingValue = el("span", { className: "swing-value", textContent: "0%" });
    this.trainerBox = el("input", { type: "checkbox" });
    const trainerLabel = el("label", { className: "check", title: "Start slow and work up to a target tempo (set it up with Settings…)" },
      [this.trainerBox, " Trainer"]);
    this.trainerSettings = el("button", { textContent: "Settings…" });
    this.trainerHold = el("button", { textContent: "Hold", title: "Stay at this tempo; press again to carry on" });
    this.held = false;
    this.trainerStatus = el("span", { className: "trainer-status" });
    d.append(el("div", { className: "row" }, [label("Swing"), this.swing, this.swingValue, el("span", { style: "width: 16px" }),
      trainerLabel, this.trainerSettings, this.trainerHold, this.trainerStatus]));

    this.bar = el("div", { className: "bar" });
    const hint = el("p", { className: "soft metro-hint" });
    hint.innerHTML = "Click any dot: once for an <b>accent</b>, twice for a <b>crash</b>, three times for <b>silent</b>, "
      + "four times to clear. Under each beat, choose how it's subdivided. Space plays and stops.";
    d.append(this.bar, hint);
    this.buildSettings();

    this.play.onclick = () => this.toggle();
    close.onclick = () => d.close();
    repeating(down, () => this.setBpm(this.state.bpm - 1));
    repeating(up, () => this.setBpm(this.state.bpm + 1));
    this.slider.addEventListener("input", () => this.setBpm(+this.slider.value));
    this.bpm.addEventListener("change", () => this.setBpm(+this.bpm.value || this.state.bpm));
    tap.onclick = () => this.tap();
    this.beatsBox.addEventListener("change", () => this.beatsChanged(clamp(Math.trunc(+this.beatsBox.value) || this.state.n, 1, 16)));
    this.units.forEach((chip, i) => { chip.onclick = () => this.unitChanged([2, 4, 8, 16][i]); });
    this.sound.onchange = () => { this.state.sound = this.sound.value; this.save(); };
    this.volume.addEventListener("input", () => { this.state.vol = +this.volume.value / 100; this.engine.setVolume(this.state.vol); this.save(); });
    this.only.onchange = () => { this.state.only = this.only.value; this.save(); this.render(); };
    this.top.onchange = () => { this.state.top = this.top.value; this.every.disabled = this.state.top === "off"; this.save(); this.render(); };
    this.every.onchange = () => { this.state.top_every = this.every.value === "1"; this.save(); };
    this.swing.addEventListener("input", () => {
      const value = pyRound(+this.swing.value / 5) * 5;
      this.state.swing = value;
      this.swingValue.textContent = `${value}%`;
      this.save();
    });
    this.trainerBox.onchange = () => this.trainerToggled(this.trainerBox.checked);
    this.trainerSettings.onclick = () => this.openTrainerSettings();
    this.trainerHold.onclick = () => this.trainerHeld(!this.held);
    // Space plays and stops (not while typing in a box, nor on a focused button, which Space presses)
    d.addEventListener("keydown", (e) => {
      if (e.key !== " " || e.target.closest("dialog") !== d) return;
      const tag = e.target.tagName;
      if (tag === "INPUT" && e.target.type === "number") return;
      if (tag === "SELECT" || tag === "TEXTAREA") return;
      e.preventDefault();
      if (!e.repeat) this.toggle();
    });
    d.addEventListener("keyup", (e) => { if (e.key === " " && e.target.tagName === "BUTTON") e.preventDefault(); });
    d.addEventListener("close", () => this.stop());  // closing stops it, as on the desktop
  }

  // ----- settings -----
  save() {
    try { localStorage.setItem(KEY, JSON.stringify(this.state)); } catch { /* storage full or blocked */ }
  }

  setBpm(value) {
    value = clamp(pyRound(value), LOW, HIGH);
    this.state.bpm = value;
    if (+this.bpm.value !== value) this.bpm.value = value;
    if (+this.slider.value !== value) this.slider.value = value;
    this.save();
    this.showTrainer();
  }

  // The music's tempo (and time signature), when the window opens or the playback speed changes.
  follow(bpm, perBar = null, compound = false) {
    if (perBar && !this.engine.playing) {
      const [n, d] = compound ? [perBar * 3, 8] : [perBar, 4];
      if (n !== this.state.n || d !== this.state.d) {
        this.state.n = clamp(n, 1, 16);
        this.state.d = d;
        Object.assign(this.state, cleanState(this.state));
        this.render();
      }
    }
    // In 6/8 the music's tempo counts dotted quarters; the metronome counts eighths.
    if (bpm) this.setBpm(bpm * (compound && this.state.d === 8 ? 3 : 1));
  }

  tap() {
    const now = performance.now() / 1000;
    this.taps = [...this.taps.filter((t) => now - t < 2.5), now];
    if (this.taps.length >= 2) this.setBpm(60 / ((this.taps[this.taps.length - 1] - this.taps[0]) / (this.taps.length - 1)));
  }

  beatsChanged(n) {
    this.state.n = n;
    Object.assign(this.state, cleanState(this.state));
    this.save();
    this.render();
  }

  unitChanged(d) {
    this.state.d = d;
    this.units.forEach((chip, i) => chip.classList.toggle("lit", [2, 4, 8, 16][i] === d));
    this.save();
  }

  // ----- trainer -----
  trainerToggled(on) {
    this.state.trainer.on = on;
    this.save();
    if (on && !this.engine.playing) this.openTrainerSettings();
    else if (this.engine.playing) this.engine.trainer = on ? this.newRun() : null;  // from the next beat
    this.showTrainer();
  }

  newRun() {
    const s = this.state;
    return new Run({ ...s.trainer }, s.bpm, s.n, s.d);
  }

  trainerHeld(held) {
    this.held = held;
    if (this.engine.trainer) this.engine.trainer.held = held;
    this.trainerHold.textContent = held ? "Continue" : "Hold";
    this.trainerHold.classList.toggle("held", held);
    this.showTrainer();
  }

  showTrainer() {
    const on = this.state.trainer.on;
    this.trainerSettings.disabled = !on;
    const run = this.engine.playing ? this.engine.trainer : null;
    this.trainerHold.classList.toggle("hidden", !run);
    if (run) this.trainerStatus.textContent = run.status();
    else if (on) {
      const [target, start] = targets(this.state.trainer, this.state.bpm);
      this.trainerStatus.textContent = `${fmt(start)} → ${fmt(target)} BPM`;
    } else this.trainerStatus.textContent = "";
  }

  dotClicked(k, j) {
    const marks = this.state.beats[k].marks;
    const following = MARKS[(MARKS.indexOf(marks[String(j)] ?? "") + 1) % MARKS.length];
    if (following) marks[String(j)] = following;
    else delete marks[String(j)];
    this.save();
    this.render();
  }

  subChanged(k, sub) {
    const beat = this.state.beats[k];
    beat.sub = sub;
    beat.marks = Object.fromEntries(Object.entries(beat.marks).filter(([j]) => parseInt(j, 10) < sub));
    this.save();
    this.render();
  }

  // ----- display -----
  render() {
    const s = this.state;
    this.bpm.value = s.bpm;
    this.slider.value = s.bpm;
    this.beatsBox.value = s.n;
    this.volume.value = pyRound(s.vol * 100);
    this.units.forEach((chip, i) => chip.classList.toggle("lit", [2, 4, 8, 16][i] === s.d));
    this.sound.value = s.sound;
    this.top.value = s.top;
    this.every.value = s.top_every ? "1" : "0";
    this.only.value = s.only;
    this.every.disabled = s.top === "off";
    this.swing.value = s.swing;
    this.swingValue.textContent = `${s.swing}%`;
    const eighths = s.beats.slice(0, s.n).some((beat) => beat.sub === 2);
    this.swing.disabled = !eighths;
    this.swingValue.classList.toggle("soft", !eighths);
    this.trainerBox.checked = s.trainer.on;
    this.showTrainer();
    this.bar.innerHTML = "";
    this.bar.style.gridTemplateColumns = `repeat(${s.n}, auto)`;
    this.dots.clear();
    this.lit = null;
    const numbers = [], rows = [], combos = [];
    for (let k = 0; k < s.n; k++) {
      const beat = s.beats[k];
      numbers.push(el("span", { className: "num", textContent: String(k + 1) }));
      const dots = el("div", { className: "dots" });
      for (let j = 0; j < beat.sub; j++) {
        const size = j === 0 ? 26 : beat.sub <= 6 ? 16 : 11;
        const dot = el("button", { className: "dot", title: `Beat ${k + 1}` + (j ? `, part ${j + 1}` : "") + ": click for accent, crash, silent, normal" });
        dot.style.width = dot.style.height = `${size}px`;
        dot.onclick = () => this.dotClicked(k, j);
        this.dots.set(`${k},${j}`, dot);
        this.paintDot(k, j, false);
        dots.append(dot);
      }
      rows.push(dots);
      const combo = select(SUBS, beat.sub);
      combo.title = `How beat ${k + 1} is subdivided`;
      combo.onchange = () => this.subChanged(k, +combo.value);
      combos.push(combo);
    }
    this.bar.append(...numbers, ...rows, ...combos);
  }

  paintDot(k, j, lit) {
    const dot = this.dots.get(`${k},${j}`);
    if (!dot) return;
    const mark = beatSounds(this.state, k) ? this.state.beats[k].marks[String(j)] ?? "" : "mute";
    let colour = lit ? "#1e66f5" : DOT_COLOURS[mark];
    if (!mark && !lit && k === 0 && j === 0) colour = this.state.top !== "off" ? "#8839ef" : "#7287fd";
    dot.style.background = colour;
    dot.style.borderColor = mark === "mute" ? "#9ca0b0" : colour;
  }

  showPosition() {
    const engine = this.engine;
    if (engine.playing && engine.doneAt !== null && engine.ctx.currentTime >= engine.doneAt + 0.4) {
      this.stop();  // the trainer reached its target and stops there
      return;
    }
    if (engine.trainer) this.trainerStatus.textContent = engine.trainer.status();
    const current = engine.playing ? engine.heardNow() : null;
    const key = current ? current.join(",") : null, was = this.lit ? this.lit.join(",") : null;
    if (key === was) return;
    if (this.lit) this.paintDot(...this.lit, false);
    this.lit = current;
    if (current) {
      this.paintDot(...current, true);
      this.where.textContent = `Beat ${current[0] + 1}`;
    } else this.where.textContent = "";
  }

  // ----- play -----
  toggle() { if (this.engine.playing) this.stop(); else this.start(); }

  start() {
    if (this.engine.playing) return;
    this.engine.trainer = this.state.trainer.on ? this.newRun() : null;
    this.trainerHeld(false);
    try {
      this.engine.start();
    } catch (error) {
      this.where.textContent = "No sound";
      this.where.title = String(error);
      return;
    }
    this.where.title = "";
    this.play.textContent = "Stop";
    clearInterval(this.timer);
    this.timer = setInterval(() => this.showPosition(), 25);
    this.showTrainer();
  }

  stop() {
    this.engine.stop();
    this.engine.trainer = null;
    clearInterval(this.timer);
    this.timer = null;
    this.play.textContent = "Play";
    this.showPosition();
    this.showTrainer();
  }

  // ----- the trainer's settings window (metronome_trainer.py) -----
  buildSettings() {
    const box = el("dialog", { className: "metronome-trainer" });
    this.settingsDialog = box;
    this.modeChips = MODES.map(([value, text]) => el("button", { textContent: text, value }));
    this.what = el("p", { className: "soft" });
    const number = (min, max, step) => el("input", { type: "number", min, max, step });
    this.f = {
      start: number(1, 400, 0.01), start_by: select([["pct", "% of target"], ["bpm", "BPM"]], "pct"),
      target: number(5, 400, 0.01), reps: number(1, 50, 1), inc: number(0.5, 100, 0.01),
      inc_by: select([["pct", "%"], ["bpm", "BPM"]], "pct"), curve: select(CURVES, "medium"), minutes: number(1, 120, 1),
      frog_n: number(1, 200, 1), frog_by: select([["min", "minutes"], ["reps", "repeats"]], "min"), bars: number(1, 64, 1),
      mark: select(TRAINER_MARKS, "crash"), at_end: select(AT_END, "keep"),
    };
    const f = this.f, unit = (text) => el("span", { textContent: text });
    const pair = (...parts) => el("div", {}, parts);
    this.rows = {};
    const form = el("div", { className: "form" });
    for (const [key, text, widget] of [["start", "Start at", pair(f.start, f.start_by)], ["target", "Target", pair(f.target, unit("BPM"))],
      ["reps", "Play each tempo", pair(f.reps, unit("times"))], ["inc", "Then speed up by", pair(f.inc, f.inc_by)],
      ["curve", "Curve", pair(f.curve)], ["minutes", "Reach the target in", pair(f.minutes, unit("minutes"))],
      ["frog", "Reach the target over", pair(f.frog_n, f.frog_by)], ["bars", "One repeat is", pair(f.bars, unit("bars"))],
      ["mark", "Mark each new tempo", pair(f.mark)], ["at_end", "At the target", pair(f.at_end)]]) {
      const name = el("label", { textContent: text });
      form.append(name, widget);
      this.rows[key] = [name, widget];
    }
    this.graph = el("canvas");
    this.summaryText = el("p");
    const go = el("button", { textContent: "Start training" });
    const done = el("button", { textContent: "Done", className: "primary" });
    const off = el("button", { textContent: "Turn the trainer off" });
    box.append(el("h2", { textContent: "Trainer · Metronome" }), el("div", { className: "chips" }, this.modeChips), this.what, form,
      this.graph, this.summaryText, el("div", { className: "dialog-buttons" }, [go, el("span", { className: "grow" }), done, off]));
    this.dialog.append(box);

    this.modeChips.forEach((chip) => {
      chip.onclick = () => { this.modeChips.forEach((c) => c.classList.toggle("lit", c === chip)); this.settingsChanged(); };
    });
    for (const input of Object.values(f)) input.addEventListener("change", () => this.settingsChanged());
    go.onclick = () => {  // start training now, from the start of the plan
      this.closeSettings();
      this.state.trainer.on = true;
      this.trainerBox.checked = true;
      this.save();
      this.stop();
      this.start();
    };
    done.onclick = () => this.closeSettings();
    off.onclick = () => {
      this.state.trainer.on = false;
      this.trainerBox.checked = false;
      if (this.engine.playing) this.engine.trainer = null;
      this.closeSettings();
    };
    box.addEventListener("close", () => this.closeSettings());
    box.addEventListener("keydown", (e) => e.stopPropagation());  // Space here is for its own boxes
  }

  openTrainerSettings() {
    const c = this.state.trainer, f = this.f;
    this.loading = true;
    this.modeChips.forEach((chip) => chip.classList.toggle("lit", chip.value === c.mode));
    f.start.value = c.start; f.start_by.value = c.start_by;
    f.target.value = c.target || this.state.bpm;
    f.reps.value = c.reps; f.inc.value = c.inc; f.inc_by.value = c.inc_by; f.curve.value = c.curve;
    f.minutes.value = Math.trunc(c.minutes);
    f.frog_by.value = c.frog_by;
    f.frog_n.value = Math.trunc(c.frog_by === "min" ? c.frog_min : c.frog_reps);
    f.bars.value = c.bars; f.mark.value = c.mark; f.at_end.value = c.at_end;
    this.frogBy = c.frog_by; this.startBy = c.start_by;
    this.loading = false;
    this.settingsOpen = true;
    this.settingsDialog.showModal();
    this.paintSettings();
  }

  // After the settings window: the new plan, from its start, if training while playing.
  closeSettings() {
    if (!this.settingsOpen) return;
    this.settingsOpen = false;
    if (this.settingsDialog.open) this.settingsDialog.close();
    this.save();
    if (this.engine.playing && this.state.trainer.on) this.engine.trainer = this.newRun();
    this.trainerBox.checked = this.state.trainer.on;
    this.showTrainer();
  }

  settingsChanged() {
    if (this.loading) return;
    const c = this.state.trainer, f = this.f, n = (box) => +box.value;
    const lit = this.modeChips.find((chip) => chip.classList.contains("lit"));
    c.mode = lit ? lit.value : "steps";
    this.loading = true;
    if (f.start_by.value !== this.startBy) {  // the same start tempo, in the other unit
      const [target, start] = targets(c, this.state.bpm);
      this.startBy = f.start_by.value;
      f.start.value = this.startBy === "pct" ? pyRound(start / target * 100) : pyRound(start);
    }
    if (f.frog_by.value !== this.frogBy) {
      this.frogBy = f.frog_by.value;
      f.frog_n.value = Math.trunc(this.frogBy === "min" ? c.frog_min : c.frog_reps);
    }
    this.loading = false;
    Object.assign(c, { start: n(f.start), start_by: this.startBy, target: n(f.target), reps: n(f.reps), inc: n(f.inc),
      inc_by: f.inc_by.value, curve: f.curve.value, minutes: n(f.minutes), frog_by: this.frogBy, bars: n(f.bars),
      mark: f.mark.value, at_end: f.at_end.value });
    c[this.frogBy === "min" ? "frog_min" : "frog_reps"] = n(f.frog_n);
    Object.assign(c, cleanConfig(c));
    this.paintSettings();
    this.save();
    this.showTrainer();
  }

  paintSettings() {
    const c = this.state.trainer, s = this.state, mode = c.mode;
    const shown = { start: true, target: true, reps: mode === "steps" || (mode === "taper" && c.curve in EQ), inc: mode === "steps",
      curve: mode === "taper", minutes: timed(c), frog: mode === "frog", bars: true, mark: mode !== "frog", at_end: true };
    for (const [key, parts] of Object.entries(this.rows)) parts.forEach((p) => p.classList.toggle("hidden", !shown[key]));
    this.what.textContent = explain(c);
    const p = plan(c, s.bpm, s.n, s.d);
    this.drawPlan(c, p);
    this.summaryText.textContent = summary(c, p);
  }

  // Tempo over time: the plan's steps (or its straight climb) up to the target line.
  drawPlan(config, p) {
    const canvas = this.graph, r = canvas.getBoundingClientRect(), ratio = window.devicePixelRatio || 1;
    const w = r.width || 420, h = r.height || 170;
    canvas.width = Math.round(w * ratio); canvas.height = Math.round(h * ratio);
    const g = canvas.getContext("2d");
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.fillStyle = "#1e1e2e"; g.fillRect(0, 0, w, h);
    if (!p || !p.steps.length) return;
    const left = 40, right = w - 12, top = 12, bottom = h - 26;
    const most = Math.max(p.total, p.T, 1) * 1.02;
    const lo = Math.trunc(Math.min(p.start, p.target) * 0.92), hi = Math.trunc(Math.max(p.start, p.target) * 1.04) + 1;
    const x = (t) => left + (right - left) * t / most;
    const y = (b) => top + (bottom - top) * (1 - (b - lo) / Math.max(1, hi - lo));
    g.strokeStyle = "#45475a"; g.fillStyle = "#a6adc8"; g.lineWidth = 1; g.font = "12px system-ui";
    g.textAlign = "right"; g.textBaseline = "middle";
    for (const b of [lo, Math.floor((lo + hi) / 2), hi]) {
      g.beginPath(); g.moveTo(left, y(b)); g.lineTo(right, y(b)); g.stroke();
      g.fillText(String(b), left - 6, y(b));
    }
    const minutes = most / 60;
    const step = minutes <= 2 ? 0.5 : minutes <= 6 ? 1 : minutes <= 15 ? 2 : minutes <= 40 ? 5 : 10;
    g.textAlign = "center"; g.textBaseline = "top";
    for (let m = 0; m <= minutes + 1e-9; m += step) g.fillText(String(+m.toFixed(2)), x(m * 60), bottom + 4);
    g.textAlign = "right"; g.fillText("min", right, bottom + 4);
    g.strokeStyle = "#40a02b"; g.setLineDash([4, 3]);
    g.beginPath(); g.moveTo(left, y(p.target)); g.lineTo(right, y(p.target)); g.stroke();
    g.setLineDash([]); g.lineWidth = 2;
    if (p.line.length) {
      g.strokeStyle = "#7287fd"; g.beginPath();
      p.line.forEach(([t, b], i) => (i ? g.lineTo(x(t), y(b)) : g.moveTo(x(t), y(b))));
      g.stroke();
    }
    if (config.mode !== "frog") {  // the tempo heard: flat for each repeat, stepping up between them
      const steps = p.steps;
      g.strokeStyle = "#89b4fa"; g.beginPath();
      steps.forEach(([t, b], i) => {
        const after = i + 1 < steps.length ? steps[i + 1][0] : p.total + (steps.length > 1 ? 0 : 1);
        if (i) g.lineTo(x(t), y(b)); else g.moveTo(x(t), y(b));
        g.lineTo(x(after), y(b));
      });
      g.stroke();
    }
  }
}
