// The Trainer, as on the desktop (src/ui/trainer.py): two parts side by side, each with its own On button.
// Transpose (left) plays the loop in one key after another round an interval; Rhythm (right) works up from a slow
// tempo to a target in steps, on a curve (the default) or a steady rise. Click a graph to go to that tempo or key.
// The next tempo and key go in exactly as the loop starts again, inside the sound engine.

export const STEPPED = "stepped", TAPERED = "tapered", STEADY = "steady";
export const CURVES = [["Gentle (more even steps)", 1.6], ["Standard", 2.4], ["Steep start (big early jumps)", 3.6]];
export const INTERVALS = [["Circle of fifths (up in 4ths)", 5], ["Backwards round the circle (up in 5ths)", 7], ["Minor 3rds", 3],
  ["Major 3rds", 4], ["Tritones", 6], ["Major 2nds", 2], ["Minor 2nds", 1], ["Major 6ths", 9], ["Minor 6ths", 8],
  ["Major 7ths", 11], ["Minor 7ths", 10]];
const NOW = "#ff3fd5";

export function tapered(fraction, power) {
  fraction = Math.min(1, Math.max(0, fraction));
  return 1 - Math.pow(1 - fraction, power);
}

// The repeats [[start minute, end minute, value]] and the curve to draw [[minute, value]].
export function plan(s, loopSeconds) {
  const { start, target, reference, mode } = s;
  const repeats = [];
  let curve = [], elapsed = 0;
  const len = (value) => (loopSeconds * reference) / Math.max(value, 1e-6) / 60;
  if (mode === STEPPED) {
    let value = start;
    const step = Math.max(0.01, s.step), direction = target >= start ? 1 : -1;
    while (repeats.length < 400) {
      for (let r = 0; r < s.repeats; r++) { repeats.push([elapsed, elapsed + len(value), value]); elapsed += len(value); }
      if ((value - target) * direction >= 0) break;
      value = Math.abs(target - value) <= step ? target : value + direction * step;
    }
    curve = repeats.flatMap(([a, b, v]) => [[a, v], [b, v]]);
  } else if (mode === TAPERED) {
    const total = Math.max(0.1, s.minutes);
    while (elapsed < total && repeats.length < 2000) {
      const value = start + (target - start) * tapered(elapsed / total, s.power);
      repeats.push([elapsed, elapsed + len(value), value]); elapsed += len(value);
    }
    for (let k = 0; k <= 100; k++) curve.push([(total * k) / 100, start + (target - start) * tapered(k / 100, s.power)]);
  } else {
    const total = Math.max(0.1, s.minutes);
    curve = [[0, start], [total, target]];
    while (elapsed < total && loopSeconds > 0 && repeats.length < 2000) {
      const value = start + ((target - start) * elapsed) / total;
      repeats.push([elapsed, elapsed + len(value), value]); elapsed += len(value);
    }
  }
  return { repeats, curve };
}

export function fold(semitones) { const v = ((semitones % 12) + 12) % 12; return v >= 6 ? v - 12 : v; }

export function keyCycle(step) {
  const shifts = [0];
  let value = 0;
  for (let k = 0; k < 11; k++) {
    value = (value + step) % 12;
    if (value === 0) break;
    shifts.push(fold(value));
  }
  return shifts;
}

export function keyPlan(step, each) { return keyCycle(step).flatMap((s) => Array(Math.max(1, each)).fill(s)); }

// The recording key is not known here, so keys are named by how far they move: "+5", "−2", "0".
function shiftName(shift) { return shift ? (shift > 0 ? "+" : "−") + Math.abs(shift) : "0"; }

function el(tag, props = {}, children = []) {
  const e = document.createElement(tag);
  Object.assign(e, props);
  for (const c of children) e.append(c);
  return e;
}

// A label and its box, two cells of a section's grid (as the desktop's form rows).
function field(label, input) { return [el("label", { textContent: label }), input]; }
function number(value, min, max, step) { return el("input", { type: "number", value, min, max, step }); }
function select(options, value) {
  const s = el("select");
  options.forEach(([text, v], i) => s.append(el("option", { textContent: text, value: String(i), selected: v === value })));
  return s;
}

export class Trainer {
  // app: {engine, loop(), setLoop(), duration, bpm(), speed(), pitch(), setSpeed(v), setPitch(v), seek(t), play(), pause(), toast(t)}
  constructor(root, app) {
    this.root = root; this.app = app;
    this.running = false; this.index = 0; this.lastLoops = 0;
    this.keyOffset = 0;      // the key plan runs this many places ahead of the tempo plan (after a click on the keys)
    this.keyStart = null;    // a key block clicked before Play
    this.rhythmOn = true; this.transposeOn = false;
    this.basePitch = 0;
    this.build();
  }

  // The desktop's Trainer window: Transpose on the left, the shared buttons in the middle, Rhythm on the right.
  build() {
    const r = this.root;
    r.innerHTML = "";
    // Transpose
    this.tOn = el("button", { textContent: "Off", className: "power" });
    this.tSummary = el("span", { className: "summary" });
    this.tGraph = el("canvas");
    this.interval = select(INTERVALS.map(([n, v]) => [n, v]), 5);
    this.each = number(1, 1, 16, 1);
    this.again = el("input", { type: "checkbox", checked: true });
    const againLabel = el("label", { className: "check" }, [this.again, " Keep going round"]);
    const tFields = el("div", { className: "fields" }, [
      ...field("Go round in", this.interval), ...field("Times in each key", this.each), el("span"), againLabel]);
    this.tSection = el("div", { className: "section" }, [
      el("div", { className: "head" }, [this.tSummary, el("span", { className: "grow" }), el("h3", { textContent: "Transpose" }), this.tOn]),
      this.tGraph, tFields]);
    // Rhythm
    this.rOn = el("button", { textContent: "On", className: "power on" });
    this.rSummary = el("span", { className: "summary" });
    this.rGraph = el("canvas");
    this.modeRadios = [["Stepped", STEPPED], ["Curve", TAPERED], ["Steady rise", STEADY]].map(([text, value]) => {
      const input = el("input", { type: "radio", name: "trainer-mode", value: String(value), checked: value === TAPERED });
      return el("label", { className: "check" }, [input, " " + text]);
    });
    this.mode = { get value() { return r.querySelector("input[name=trainer-mode]:checked").value; } };
    this.startBox = number(60, 5, 400, 1);
    this.targetBox = number(100, 5, 400, 1);
    this.minutes = number(5, 0.5, 60, 0.5);
    this.curve = select(CURVES, 2.4);
    this.step = number(5, 0.5, 50, 0.5);
    this.repeats = number(2, 1, 20, 1);
    this.unit1 = el("label"); this.unit2 = el("label");
    this.minutesRow = field("Practice time (min)", this.minutes);
    this.curveRow = field("Shape", this.curve);
    this.stepRow = field("Step up by", this.step);
    this.repeatsRow = field("Times at each step", this.repeats);
    const rFields = el("div", { className: "fields" }, [
      this.unit1, this.startBox, this.unit2, this.targetBox,
      ...this.minutesRow, ...this.curveRow, ...this.stepRow, ...this.repeatsRow]);
    this.rSection = el("div", { className: "section" }, [
      el("div", { className: "head" }, [el("h3", { textContent: "Rhythm" }), this.rOn, this.rSummary, el("span", { className: "grow" }),
        this.closeX = el("button", { textContent: "✕", className: "close-x", title: "Close the Trainer" })]),
      this.rGraph, el("div", { className: "modes" }, this.modeRadios), rFields]);
    // The middle box: the shared buttons, the time left, what's playing
    this.playButton = el("button", { textContent: "Play" });
    this.pauseButton = el("button", { textContent: "Pause" });
    this.stopButton = el("button", { textContent: "Stop" });
    this.timeText = el("div", { className: "time-left" });
    this.nowText = el("div", { className: "now" });
    this.middle = el("div", { className: "middle" }, [
      el("div", { className: "pairs" }, [this.playButton, this.pauseButton, this.stopButton]), this.timeText, this.nowText]);
    // The thin strip under it all
    this.closeButton = el("button", { textContent: "Close" });
    const bar = el("div", { className: "bar" }, [el("span", { className: "grow" }), this.closeButton]);
    r.append(el("div", { className: "panels" }, [this.tSection, this.middle, this.rSection]), bar);

    this.tOn.onclick = () => { this.transposeOn = !this.transposeOn; this.changed(true); };
    this.rOn.onclick = () => { this.rhythmOn = !this.rhythmOn; this.changed(true); };
    for (const input of [this.interval, this.each, this.again, this.startBox, this.targetBox,
      this.minutes, this.curve, this.step, this.repeats, ...r.querySelectorAll("input[name=trainer-mode]")]) input.addEventListener("change", () => this.changed(false));
    this.playButton.onclick = () => this.play();
    this.pauseButton.onclick = () => this.pause();
    this.stopButton.onclick = () => this.stop();
    this.closeButton.onclick = () => this.app.closeTrainer();
    this.closeX.onclick = () => this.app.closeTrainer();
    this.rGraph.addEventListener("click", (e) => this.graphClick(e, "rhythm"));
    this.tGraph.addEventListener("click", (e) => this.graphClick(e, "transpose"));
    new ResizeObserver(() => this.draw()).observe(this.rGraph);
    new ResizeObserver(() => this.draw()).observe(this.tGraph);
  }

  // Called when the Trainer opens: start from the player's speed, up to full speed.
  open() {
    const bpm = this.app.bpm();
    const ref = bpm || 100;
    const now = ref * this.app.speed();
    this.startBox.value = Math.round(now >= ref - 0.5 ? ref * 0.6 : now);
    this.targetBox.value = Math.round(ref);
    this.basePitch = this.app.pitch();
    this.changed(true);
  }

  settings() {
    const bpm = this.app.bpm();
    return {
      mode: this.mode.value,
      start: +this.startBox.value || 60, target: +this.targetBox.value || 100, reference: bpm || 100,
      minutes: +this.minutes.value || 5, power: CURVES[+this.curve.value][1], step: +this.step.value || 5,
      repeats: Math.max(1, Math.round(+this.repeats.value || 1)),
    };
  }

  loopSeconds() {
    const loop = this.app.loop();
    return loop ? loop[1] - loop[0] : this.app.duration();
  }

  replan() {
    const s = this.settings();
    this.rhythm = plan(s, this.loopSeconds());
    this.keys = keyPlan(INTERVALS[+this.interval.value][1], Math.max(1, Math.round(+this.each.value || 1)));
    const unit = this.app.bpm() ? "BPM" : "%";
    this.unit1.textContent = `Start (${unit})`; this.unit2.textContent = `Target (${unit})`;
    const m = s.mode;
    const show = (row, on) => row.forEach((e) => e.classList.toggle("hidden", !on));
    show(this.minutesRow, m !== STEPPED); show(this.curveRow, m === TAPERED);
    show(this.stepRow, m === STEPPED); show(this.repeatsRow, m === STEPPED);
    const total = this.rhythm.repeats.length ? this.rhythm.repeats[this.rhythm.repeats.length - 1][1] : 0;
    this.rSummary.textContent = `${this.rhythm.repeats.length} repeats, about ${total.toFixed(1)} minutes.`;
    const cycle = keyCycle(INTERVALS[+this.interval.value][1]).length;
    this.tSummary.textContent = `${cycle} keys${this.again.checked ? ", round and round" : ""}.`;
  }

  changed(toggled) {
    this.tOn.textContent = this.transposeOn ? "On" : "Off";
    this.tOn.classList.toggle("on", this.transposeOn);
    this.rOn.textContent = this.rhythmOn ? "On" : "Off";
    this.rOn.classList.toggle("on", this.rhythmOn);
    this.tSection.classList.toggle("off", !this.transposeOn);
    this.rSection.classList.toggle("off", !this.rhythmOn);
    this.replan();
    if (this.running) {
      if (toggled && !this.transposeOn) this.app.setPitch(this.basePitch);
      this.apply(); this.sendUpcoming();
    }
    this.draw();
  }

  // What plays at time-through i: {speed, semitones}; null fields leave it as it is.
  valuesAt(i) {
    const out = { speed: null, semitones: null };
    const reps = this.rhythm.repeats;
    if (this.rhythmOn && reps.length) out.speed = reps[Math.min(i, reps.length - 1)][2] / this.settings().reference;
    if (this.transposeOn && this.keys.length) {
      const j = i + this.keyOffset, n = this.keys.length;
      const k = this.again.checked ? ((j % n) + n) % n : Math.max(0, Math.min(j, n - 1));
      out.semitones = this.basePitch + this.keys[k];
    }
    return out;
  }

  finished(i) {
    const rDone = !this.rhythmOn || i >= this.rhythm.repeats.length;
    const tDone = !this.transposeOn || this.again.checked || i + this.keyOffset >= this.keys.length;
    return rDone && tDone;
  }

  apply() {
    const v = this.valuesAt(this.index);
    if (v.speed != null) this.app.setSpeed(v.speed);
    if (v.semitones != null) this.app.setPitch(v.semitones);
  }

  sendUpcoming() {
    const list = [null];
    for (let k = 1; k <= 8; k++) list.push(this.finished(this.index + k) ? null : this.valuesAt(this.index + k));
    this.app.engine.post({ type: "upcoming", base: this.lastLoops, list });
  }

  play() {
    if (!this.rhythmOn && !this.transposeOn) { this.app.toast("Turn on Rhythm or Transpose first."); return; }
    if (!this.app.loop()) this.app.setLoop([0, this.app.duration()]);
    if (!this.running) this.basePitch = this.app.pitch();
    this.index = this.restartFrom ?? 0;
    this.keyOffset = this.keyStart != null ? this.keyStart - this.index : 0;
    this.restartFrom = null; this.keyStart = null;
    this.running = true; this.paused = false;
    this.lastLoops = this.app.engine.loops;
    this.apply(); this.sendUpcoming();
    this.app.seek(this.app.loop()[0]);
    this.app.play();
    this.playButton.textContent = "↺ Restart";
    this.draw();
  }

  pause() {
    if (!this.running) return;
    if (this.app.playing()) { this.app.pause(); this.pauseButton.textContent = "Resume"; }
    else { this.app.play(); this.pauseButton.textContent = "Pause"; }
  }

  stop() {
    if (this.running) {
      this.running = false;
      this.app.pause();
      this.app.engine.post({ type: "upcoming", base: 0, list: [] });
      if (this.transposeOn) this.app.setPitch(this.basePitch);
    }
    this.playButton.textContent = "▶ Play";
    this.pauseButton.textContent = "Pause";
    this.nowText.textContent = "";
    this.draw();
  }

  // The engine went round the loop (its count is `loops`).
  looped(loops) {
    if (!this.running) return;
    this.index += loops - this.lastLoops;
    this.lastLoops = loops;
    if (this.finished(this.index)) {
      this.running = false;
      this.app.engine.post({ type: "upcoming", base: 0, list: [] });
      this.playButton.textContent = "▶ Play";
      this.app.toast("Trainer finished. It keeps playing at the last tempo.");
    } else this.sendUpcoming();
    this.draw();
  }

  graphClick(e, which) {
    if ((which === "rhythm" && !this.rhythmOn) || (which === "transpose" && !this.transposeOn)) return;
    const r = e.target.getBoundingClientRect();
    const area = (which === "rhythm" ? this.rArea : this.tArea) || [0, r.width];
    const share = Math.max(0, Math.min(0.9999, (e.clientX - r.left - area[0]) / (area[1] - area[0])));
    let i;
    if (which === "rhythm") {
      const reps = this.rhythm.repeats;
      if (!reps.length) return;
      const total = reps[reps.length - 1][1], at = share * total;
      i = reps.findIndex(([a, b]) => at >= a && at < b);
      if (i < 0) i = reps.length - 1;
    } else {
      // Only the key moves: the tempo carries on where it is.
      const block = Math.max(0, Math.min(this.keys.length - 1, Math.floor(share * this.keys.length)));
      if (this.running) {
        this.keyOffset = block - this.index;
        this.lastLoops = this.app.engine.loops;
        this.apply(); this.sendUpcoming();
      } else this.keyStart = block;
      this.draw();
      return;
    }
    if (this.running) {
      this.keyOffset += this.index - i;   // keep the key playing
      this.index = i;
      this.lastLoops = this.app.engine.loops;
      this.apply(); this.sendUpcoming();
    } else {
      this.restartFrom = i;
      this.index = i;
    }
    this.draw();
  }

  tick() {
    if (!this.running) { this.timeText.textContent = ""; return; }
    const reps = this.rhythm.repeats;
    if (this.rhythmOn && reps.length) {
      const total = reps[reps.length - 1][1], done = reps[Math.min(this.index, reps.length - 1)][0];
      const left = Math.max(0, total - done);
      this.timeText.textContent = `About ${left < 1 ? Math.round(left * 60) + " s" : left.toFixed(1) + " min"} left`;
    } else this.timeText.textContent = `Time through ${this.index + 1}`;
    const v = this.valuesAt(this.index);
    const parts = [];
    if (v.speed != null) parts.push(this.app.bpm() ? `${Math.round(v.speed * this.app.bpm())} BPM` : `${Math.round(v.speed * 100)}%`);
    if (v.semitones != null) {
      const shift = v.semitones - this.basePitch;
      parts.push(shift ? `${shift > 0 ? "up" : "down"} ${Math.abs(shift)} half step${Math.abs(shift) === 1 ? "" : "s"}` : "original key");
    }
    this.nowText.textContent = parts.join(" · ");
  }

  draw() {
    this.drawRhythm();
    this.drawKeys();
  }

  sizeCanvas(c) {
    const r = c.getBoundingClientRect(), ratio = window.devicePixelRatio || 1;
    c.width = Math.max(1, Math.round(r.width * ratio)); c.height = Math.max(1, Math.round(r.height * ratio));
    const ctx = c.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    return [ctx, r.width, r.height];
  }

  // The desktop's PlanGraph: axes, the tempo up the side and minutes along the bottom, the curve in blue, each time
  // through a short pale block, the one playing (or the one Play starts from) pink with its tempo large above it.
  drawRhythm() {
    if (!this.rhythm) return;
    const [c, w, h] = this.sizeCanvas(this.rGraph);
    c.fillStyle = "#1e1e2e"; c.fillRect(0, 0, w, h);
    const { repeats, curve } = this.rhythm;
    if (!repeats.length) return;
    const unit = this.app.bpm() ? "BPM" : "%";
    const short = h < 130, scale = short ? 1.3 : 2.0;
    const left = 52, right = w - 12, top = 15 * scale + 4, bottom = h - 22;
    this.rArea = [left, right];
    const values = [...curve.map((p) => p[1]), ...repeats.map((r) => r[2])];
    let lo = Math.min(...values), hi = Math.max(...values);
    if (hi - lo < 1) { lo -= 1; hi += 1; }
    const pad = 0.08 * (hi - lo); lo -= pad; hi += pad;
    const end = Math.max(0.1, ...curve.map((p) => p[0]), ...repeats.map((r) => r[1]));
    const X = (t) => left + ((right - left) * t) / end;
    const Y = (v) => bottom - ((bottom - top) * (v - lo)) / (hi - lo);
    c.strokeStyle = "#45475a"; c.lineWidth = 1; c.beginPath();
    c.moveTo(left, bottom + 0.5); c.lineTo(right, bottom + 0.5); c.moveTo(left + 0.5, top); c.lineTo(left + 0.5, bottom); c.stroke();
    c.fillStyle = "#a6adc8"; c.font = "13px system-ui"; c.textAlign = "right"; c.textBaseline = "middle";
    const levels = short ? 3 : 5;
    for (let k = 0; k < levels; k++) {
      const v = lo + ((hi - lo) * k) / (levels - 1);
      c.fillText(Math.round(v), left - 6, Math.min(Math.max(Y(v), top), bottom - 8));
    }
    c.textBaseline = "top"; c.fillText(unit, left - 6, 2);
    c.textAlign = "center";
    const step = Math.max(1, Math.ceil(end / 6));
    for (let m = 0; m <= end + 1e-9; m += step) c.fillText(m + "m", Math.max(left, X(m)), bottom + 5);
    c.textAlign = "start"; c.textBaseline = "alphabetic";
    if (curve.length) {
      c.strokeStyle = "#89b4fa"; c.lineWidth = 2; c.beginPath();
      curve.forEach(([m, v], i) => (i ? c.lineTo(X(m), Y(v)) : c.moveTo(X(m), Y(v))));
      c.stroke();
    }
    const now = this.running ? Math.min(this.index, repeats.length - 1) : (this.restartFrom ?? -1);
    repeats.forEach(([a, b, v], i) => {
      const tall = i === now ? 8 : 4;
      c.fillStyle = i === now ? NOW : "#f9e2af";
      c.fillRect(X(a), Y(v) - tall / 2, Math.max(2, X(b) - X(a) - 1), tall);
    });
    if (now >= 0) this.labelAbove(c, w, left, Math.round(repeats[now][2]) + " " + unit, scale);
    this.paintOff(c, w, h, this.rhythmOn);
  }

  // The playing value, large and pink in the top band, at the right (as the desktop's _label_above).
  labelAbove(c, w, left, text, scale) {
    c.fillStyle = NOW; c.font = `bold ${Math.round(15 * scale)}px system-ui`; c.textAlign = "right"; c.textBaseline = "top";
    c.fillText(text, w - 12, 2);
    c.textAlign = "start"; c.textBaseline = "alphabetic";
  }

  paintOff(c, w, h, on) {
    if (on) return;
    c.fillStyle = "rgba(30, 30, 46, 0.6)"; c.fillRect(0, 0, w, h);
  }

  // The desktop's KeyGraph: a block for each time through, up or down from the recording, named inside the block.
  drawKeys() {
    if (!this.keys) return;
    const [c, w, h] = this.sizeCanvas(this.tGraph);
    c.fillStyle = "#1e1e2e"; c.fillRect(0, 0, w, h);
    const left = 52, right = w - 12, top = 15 + 14, bottom = h - 14;
    this.tArea = [left, right];
    const Y = (shift) => bottom - ((bottom - top) * (shift + 6.5)) / 12;
    c.strokeStyle = "#45475a"; c.lineWidth = 1; c.beginPath();
    c.moveTo(left, bottom + 0.5); c.lineTo(right, bottom + 0.5); c.moveTo(left + 0.5, top); c.lineTo(left + 0.5, bottom);
    c.moveTo(left, Y(0) + 0.5); c.lineTo(right, Y(0) + 0.5); c.stroke();
    c.fillStyle = "#a6adc8"; c.font = "13px system-ui"; c.textAlign = "right"; c.textBaseline = "middle";
    for (const shift of bottom - top < 70 ? [-6, 0, 5] : [-6, -3, 0, 3, 5]) c.fillText((shift > 0 ? "+" : "") + shift, left - 6, Y(shift));
    const n = this.keys.length, bw = (right - left) / n;
    const j = this.index + this.keyOffset;
    const now = this.running ? (this.again.checked ? ((j % n) + n) % n : Math.min(j, n - 1)) : (this.keyStart ?? -1);
    const px = Math.max(9, Math.min(15, Math.floor((bottom - top) / 7)));
    const tall = px + 4;
    c.font = `bold ${px}px system-ui`; c.textAlign = "center";
    for (let i = 0; i < n;) {
      let run = 1;
      while (i + run < n && this.keys[i + run] === this.keys[i]) run++;
      const shift = this.keys[i];
      for (let k = i; k < i + run; k++) {
        c.fillStyle = k === now ? NOW : "#f9e2af";
        c.fillRect(left + k * bw + 1, Y(shift) - tall / 2, Math.max(2, bw - 2), tall);
      }
      const name = shiftName(shift);
      if (c.measureText(name).width <= bw * run) { c.fillStyle = "#1e1e2e"; c.fillText(name, left + (i + run / 2) * bw, Y(shift) + 1); }
      i += run;
    }
    c.textAlign = "start"; c.textBaseline = "alphabetic";
    if (now >= 0) this.labelAbove(c, w, left, shiftName(this.keys[now]) + " half steps", 1);
    else { c.fillStyle = "#a6adc8"; c.font = "13px system-ui"; c.fillText("Half steps from the recording", left + 6, 15); }
    this.paintOff(c, w, h, this.transposeOn);
  }
}
