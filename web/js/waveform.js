// The waveform: click to jump, drag to make a loop, drag a loop's edges to change it, its middle handle to slide it.
// Section markers make a pink band along the top: click a section to loop it (Shift+click adds sections up to it).
// The same rules as the desktop app's waveform (src/ui/waveform_widget.py).

const BAND = 16;            // the section band's height
const EDGE = 7;             // how close to a loop edge grabs it
const CLICK_SLOP = 3;       // a press that moves less than this is a click
const HANDLE_W = 64, HANDLE_H = 22;
const PEAK_STEP = 256;      // samples per stored peak

export class Waveform {
  constructor(canvas, hooks) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.hooks = hooks;       // {seek(t), loopChanged(loop), markersChanged(markers)}
    this.duration = 0;
    this.view = [0, 1];
    this.playhead = 0;
    this.loop = null;
    this.markers = [];
    this.parts = null;        // the parts' peaks are not drawn; one waveform of the recording
    this.beats = [];          // the beat: dots on the centre line, bigger on beat 1
    this.ones = new Set();
    this.unsure = [];         // where the beat is only carried through: a pink line along the bottom
    this.tapMarks = [];       // the player's B marks: white ticks
    this.snapping = false;    // Snap to beat: loops made here are whole beats
    this.perBar = 4;
    this.kept = [];           // stretches where the original plays: a green bar along the bottom
    this.range = null;        // a committed trim: only this part is shown
    this.trimming = false;    // trim mode: outside the selection is darkened
    this.drag = null;
    this.image = null;
    this.resizeObserver = new ResizeObserver(() => this.resize());
    this.resizeObserver.observe(canvas);
    canvas.addEventListener("pointerdown", (e) => this.down(e));
    canvas.addEventListener("pointermove", (e) => this.move(e));
    canvas.addEventListener("pointerup", (e) => this.up(e));
    canvas.addEventListener("wheel", (e) => this.wheel(e), { passive: false });
    canvas.addEventListener("contextmenu", (e) => this.context(e));
    canvas.addEventListener("dblclick", (e) => e.preventDefault());
  }

  setSamples(samples, sampleRate) {
    const count = Math.ceil(samples.length / PEAK_STEP);
    this.mins = new Float32Array(count);
    this.maxs = new Float32Array(count);
    this.rms = new Float32Array(count);
    for (let k = 0; k < count; k++) {
      let lo = 0, hi = 0, sq = 0;
      const end = Math.min(samples.length, (k + 1) * PEAK_STEP);
      for (let i = k * PEAK_STEP; i < end; i++) {
        const v = samples[i];
        sq += v * v;
        if (v < lo) lo = v; else if (v > hi) hi = v;
      }
      this.mins[k] = lo; this.maxs[k] = hi; this.rms[k] = Math.sqrt(sq / Math.max(1, end - k * PEAK_STEP));
    }
    let peak = 0.01;
    for (let k = 0; k < count; k++) peak = Math.max(peak, -this.mins[k], this.maxs[k]);
    this.scale = 0.95 / peak;
    this.sampleRate = sampleRate;
    this.duration = samples.length / sampleRate;
    this.view = [0, this.duration];
    this.image = null;
    this.draw();
  }

  resize() {
    const r = this.canvas.getBoundingClientRect();
    const ratio = window.devicePixelRatio || 1;
    this.canvas.width = Math.max(1, Math.round(r.width * ratio));
    this.canvas.height = Math.max(1, Math.round(r.height * ratio));
    this.ratio = ratio;
    this.image = null;
    this.draw();
  }

  // --- coordinates (CSS pixels) ---
  get width() { return this.canvas.width / (this.ratio || 1); }
  get height() { return this.canvas.height / (this.ratio || 1); }
  x(t) { return ((t - this.view[0]) / (this.view[1] - this.view[0])) * this.width; }
  t(x) { return this.view[0] + (x / this.width) * (this.view[1] - this.view[0]); }
  get lo() { return this.range ? this.range[0] : 0; }
  get hi() { return this.range ? this.range[1] : this.duration; }
  clampT(t) { return Math.max(this.lo, Math.min(this.hi, t)); }
  setRange(range) { this.range = range; this.view = [this.lo, this.hi]; this.image = null; this.draw(); }
  setTrimming(on) { this.trimming = on; this.draw(); }

  zoom(factor, around) {
    if (!this.duration) return;
    const span = this.view[1] - this.view[0];
    const target = Math.max(0.5, Math.min(this.hi - this.lo, span / factor));
    const at = around == null ? (this.playhead >= this.view[0] && this.playhead <= this.view[1] ? this.playhead : this.view[0] + span / 2) : around;
    const share = (at - this.view[0]) / span;
    let start = at - share * target;
    start = Math.max(this.lo, Math.min(this.hi - target, start));
    this.view = [start, start + target];
    this.image = null;
    this.draw();
  }

  setPlayhead(t, follow) {
    this.playhead = t;
    const span = this.view[1] - this.view[0];
    if (follow && span < this.hi - this.lo - 1e-6 && (t > this.view[1] || t < this.view[0])) {
      const start = Math.max(this.lo, Math.min(this.hi - span, t - span * 0.1));
      this.view = [start, start + span];
      this.image = null;
    }
    this.draw();
  }

  setLoop(loop) { this.loop = loop; this.draw(); }
  setBeats(beats, ones, unsure, perBar) { this.beats = beats || []; this.ones = new Set(ones || []); this.unsure = unsure || []; this.perBar = perBar || 4; this.draw(); }
  setKept(spans) { this.kept = spans || []; this.draw(); }
  setTapMarks(marks) { this.tapMarks = [...marks].sort((a, b) => a - b); this.draw(); }

  // With Snap to beat (the desktop's snap_range): the nearest beat to each end, at least one beat long.
  snap(a, b) {
    const beats = this.beats;
    if (!this.snapping || beats.length < 2) return [a, b];
    const near = (t) => {
      let k = 0;
      for (let i = 1; i < beats.length; i++) if (Math.abs(beats[i] - t) < Math.abs(beats[k] - t)) k = i; else if (beats[i] > t) break;
      return k;
    };
    const i = near(a);
    let j = near(b);
    if (j <= i) j = Math.min(beats.length - 1, i + 1);
    return [beats[i], beats[j]];
  }
  setMarkers(markers) { this.markers = [...markers].sort((a, b) => a - b); this.draw(); }

  sections() {
    const edges = [0, ...this.markers.filter((m) => m > 0 && m < this.duration), this.duration];
    const out = [];
    for (let i = 0; i + 1 < edges.length; i++) out.push([edges[i], edges[i + 1]]);
    return this.markers.length ? out : [];
  }

  handleRect() {
    if (!this.loop) return null;
    const a = Math.max(0, this.x(this.loop[0])), b = Math.min(this.width, this.x(this.loop[1]));
    if (b - a < 4) return null;
    const cx = (a + b) / 2, cy = BAND + (this.height - BAND) / 2;
    const w = Math.min(HANDLE_W, b - a - 4);
    return { x: cx - w / 2, y: cy - HANDLE_H / 2, w, h: HANDLE_H };
  }

  // --- drawing ---
  // The desktop's look: dim peaks (#3f6f7d) behind a bright average-loudness body (#89dceb), on #1e1e2e.
  waveImage() {
    if (this.image) return this.image;
    const w = this.canvas.width, h = this.canvas.height;
    const off = new OffscreenCanvas(w, h);
    const c = off.getContext("2d");
    c.fillStyle = "#1e1e2e"; c.fillRect(0, 0, w, h);
    if (!this.mins) return (this.image = off);
    const mid = h / 2, half = mid * 0.92;
    const perPx = ((this.view[1] - this.view[0]) * this.sampleRate) / PEAK_STEP / w;
    const first = (this.view[0] * this.sampleRate) / PEAK_STEP;
    for (let px = 0; px < w; px++) {
      const a = Math.floor(first + px * perPx);
      const b = Math.max(a + 1, Math.floor(first + (px + 1) * perPx));
      if (a >= this.mins.length) { c.fillStyle = "#000"; c.fillRect(px, 0, w - px, h); break; }
      let lo = 0, hi = 0, body = 0, n = 0;
      for (let k = Math.max(0, a); k < Math.min(this.mins.length, b); k++) {
        if (this.mins[k] < lo) lo = this.mins[k];
        if (this.maxs[k] > hi) hi = this.maxs[k];
        body += this.rms[k] * this.rms[k]; n++;
      }
      body = Math.sqrt(body / Math.max(1, n));
      const y1 = Math.round(mid - hi * this.scale * half), y2 = Math.round(mid - lo * this.scale * half);
      c.fillStyle = "#3f6f7d"; c.fillRect(px, y1, 1, Math.max(1, y2 - y1));
      const r1 = Math.max(y1, Math.round(mid - body * this.scale * half)), r2 = Math.min(Math.max(y2, y1 + 1), Math.round(mid + body * this.scale * half));
      c.fillStyle = "#89dceb"; c.fillRect(px, r1, 1, Math.max(1, r2 - r1));
    }
    return (this.image = off);
  }

  draw() {
    if (this.pending) return;
    this.pending = requestAnimationFrame(() => { this.pending = 0; this.paint(); });
  }

  paint() {
    const c = this.ctx, r = this.ratio || 1, w = this.width, h = this.height;
    c.setTransform(1, 0, 0, 1, 0, 0);
    c.clearRect(0, 0, this.canvas.width, this.canvas.height);
    if (!this.duration) return;
    c.drawImage(this.waveImage(), 0, 0);
    c.setTransform(r, 0, 0, r, 0, 0);
    // sections band: pink, brighter under the pointer
    const secs = this.sections();
    const hovered = this.hover != null ? secs.find(([p, q]) => this.hover >= p && this.hover < q) : null;
    for (const sec of secs) {
      c.fillStyle = sec === hovered ? "rgba(243, 139, 168, 0.43)" : "rgba(243, 139, 168, 0.18)";
      c.fillRect(this.x(sec[0]), 0, this.x(sec[1]) - this.x(sec[0]), BAND);
    }
    // loop: blue tint, dashed edges, the dark blue middle handle with white marks
    if (this.loop) {
      const a = this.x(this.loop[0]), b = this.x(this.loop[1]);
      const moving = this.drag && (this.drag.kind === "slide" || this.drag.kind === "edge");
      c.fillStyle = b - a < 6 ? "rgba(100, 180, 255, 0.51)" : moving ? "rgba(100, 180, 255, 0.27)" : "rgba(100, 180, 255, 0.22)";
      c.fillRect(a, 0, b - a, h);
      for (const [x, edge] of [[a, "start"], [b, "end"]]) {
        const active = this.hoverEdge === edge || (this.drag && this.drag.kind === "edge" && ["start", "end"][this.drag.which] === edge);
        c.strokeStyle = "#64b4ff"; c.lineWidth = active ? 3 : 1;
        c.setLineDash(active ? [] : [4, 3]);
        c.beginPath(); c.moveTo(x + 0.5, 0); c.lineTo(x + 0.5, h); c.stroke();
        c.setLineDash([]);
      }
      const hr = this.handleRect();
      if (hr) {
        c.fillStyle = this.hoverHandle || (this.drag && this.drag.kind === "slide") ? "#0b4fd8" : "#1e66f5";
        c.strokeStyle = "#ffffff"; c.lineWidth = 1.5;
        roundRect(c, hr.x, hr.y, hr.w, hr.h, 6); c.fill(); c.stroke();
        const cx = hr.x + hr.w / 2, cy = hr.y + hr.h / 2;
        c.lineWidth = 2; c.beginPath();
        for (const dx of [-6, 0, 6]) { c.moveTo(cx + dx, cy - 6); c.lineTo(cx + dx, cy + 6); }
        if (hr.w > 40) for (const side of [-1, 1]) {
          const tip = cx + side * (hr.w / 2 - 4);
          c.moveTo(tip - side * 6, cy - 5); c.lineTo(tip, cy); c.lineTo(tip - side * 6, cy + 5);
        }
        c.stroke();
      }
    }
    // trim mode: darken what will be cut off
    if (this.trimming && this.loop) {
      c.fillStyle = "rgba(10, 11, 17, 0.69)";
      const a = this.x(this.loop[0]), b = this.x(this.loop[1]);
      if (a > 0) c.fillRect(0, 0, a, h);
      if (b < w) c.fillRect(b, 0, w - b, h);
    }
    // kept stretches: a green bar along the bottom and a faint tint, named when there's room
    for (const [a, b] of this.kept) {
      const xa = this.x(a), xb = this.x(b);
      if (xb < 0 || xa > w) continue;
      c.fillStyle = "rgba(166, 227, 161, 0.09)"; c.fillRect(xa, 0, xb - xa, h);
      c.fillStyle = "#a6e3a1"; c.fillRect(xa, h - 7, xb - xa, 7);
      c.font = "11px Segoe UI, sans-serif";
      if (xb - Math.max(xa, 0) > 60) c.fillText("Original", Math.max(xa, 0) + 4, h - 11);
    }
    // where the beat couldn't be followed: a thin pink line along the bottom
    c.fillStyle = "rgba(243, 139, 168, 0.78)";
    for (const [a, b] of this.unsure) {
      const xa = this.x(a), xb = this.x(b);
      if (xb > 0 && xa < w) c.fillRect(xa, h - 5, xb - xa, 5);
    }
    // the beat: dots on the centre line, bigger at the start of each bar, only when there's room
    if (this.beats.length) {
      const span = this.view[1] - this.view[0];
      const perBeat = (w / span) * (this.duration / Math.max(1, this.beats.length));
      const mid = BAND + (h - BAND) / 2;
      for (let k = 0; k < this.beats.length; k++) {
        const t = this.beats[k];
        if (t < this.view[0] || t > this.view[1]) continue;
        const bar = this.ones.has(k);
        let radius;
        if (bar && perBeat * this.perBar >= 10) { c.fillStyle = "rgba(249, 226, 175, 0.92)"; radius = 3.5; }
        else if (!bar && perBeat >= 9) { c.fillStyle = "rgba(249, 226, 175, 0.59)"; radius = 2; }
        else continue;
        c.beginPath(); c.arc(this.x(t), mid, radius, 0, 2 * Math.PI); c.fill();
      }
    }
    // with Snap to beat, a red line at the loop's start and after every bar in it
    if (this.snapping && this.loop && this.beats.length) {
      const b = this.beats, first = b.findIndex((t) => t >= this.loop[0] - 0.02);
      let last = -1;
      for (let k = b.length - 1; k >= 0; k--) if (b[k] <= this.loop[1] + 0.02) { last = k; break; }
      if (first >= 0 && last - first >= this.perBar) {
        c.fillStyle = "#e64553";
        for (let k = first; k <= last; k += this.perBar) c.fillRect(this.x(b[k]) - 1, BAND, 2, h - BAND);
      }
    }
    // the player's B marks: short white ticks at top and bottom
    c.strokeStyle = "rgba(255, 255, 255, 0.86)"; c.lineWidth = 2;
    for (const t of this.tapMarks) {
      const x = this.x(t);
      if (x < 0 || x > w) continue;
      c.beginPath(); c.moveTo(x, h - 14); c.lineTo(x, h); c.moveTo(x, BAND + 2); c.lineTo(x, BAND + 14); c.stroke();
    }
    // section markers: pink triangles, point down
    c.fillStyle = "#f38ba8";
    for (const m of this.markers) {
      const x = this.x(m);
      if (x < -10 || x > w + 10) continue;
      const half = BAND * 0.6;
      c.beginPath(); c.moveTo(x - half, 0); c.lineTo(x + half, 0); c.lineTo(x, BAND); c.fill();
    }
    // playhead: pink line
    const px = this.x(this.playhead);
    c.fillStyle = "#f38ba8";
    c.fillRect(px - 1, 0, this.drag && this.drag.kind === "scrub" ? 4 : 2, h);
    this.paintScroll();
  }

  // The scroll bar under the waveform: a blue handle on a light grey track, as on the desktop.
  paintScroll() {
    const bar = this.scrollBar;
    if (!bar || !this.duration) return;
    const handle = bar.firstElementChild;
    const whole = this.hi - this.lo;
    handle.style.left = ((this.view[0] - this.lo) / whole) * 100 + "%";
    handle.style.width = Math.max(2, ((this.view[1] - this.view[0]) / whole) * 100) + "%";
  }

  attachScroll(bar) {
    this.scrollBar = bar;
    let grab = null;
    bar.addEventListener("pointerdown", (e) => {
      if (!this.duration) return;
      const r = bar.getBoundingClientRect(), span = this.view[1] - this.view[0];
      const t = this.lo + ((e.clientX - r.left) / r.width) * (this.hi - this.lo);
      if (e.target === bar) this.scrollTo(t - span / 2);
      grab = { x: e.clientX, start: this.view[0], width: r.width };
      try { bar.setPointerCapture(e.pointerId); } catch (_) { /* fine */ }
    });
    bar.addEventListener("pointermove", (e) => {
      if (grab) this.scrollTo(grab.start + ((e.clientX - grab.x) / grab.width) * (this.hi - this.lo));
    });
    bar.addEventListener("pointerup", () => { grab = null; });
  }

  scrollTo(start) {
    const span = this.view[1] - this.view[0];
    start = Math.max(this.lo, Math.min(this.hi - span, start));
    this.view = [start, start + span];
    this.image = null;
    this.draw();
  }

  // --- mouse ---
  where(e) {
    const r = this.canvas.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  }

  markerAt(x) {
    let best = -1, dist = 6;
    this.markers.forEach((m, i) => { const d = Math.abs(this.x(m) - x); if (d < dist) { dist = d; best = i; } });
    return best;
  }

  down(e) {
    if (!this.duration || e.button !== 0) return;
    const { x, y } = this.where(e);
    try { this.canvas.setPointerCapture(e.pointerId); } catch (_) { /* some pointers can't be captured */ }
    const t = this.t(x);
    const hr = this.handleRect();
    if (y < BAND) {
      const m = this.markerAt(x);
      this.drag = m >= 0 ? { kind: "marker", index: m, x0: x, moved: false } : { kind: "band", x0: x, t, shift: e.shiftKey, moved: false };
      return;
    }
    if (hr && x >= hr.x && x <= hr.x + hr.w && y >= hr.y && y <= hr.y + hr.h) {
      this.drag = { kind: "slide", x0: x, start: [...this.loop] };
      return;
    }
    if (this.loop) {
      if (Math.abs(x - this.x(this.loop[0])) < EDGE) { this.drag = { kind: "edge", which: 0 }; return; }
      if (Math.abs(x - this.x(this.loop[1])) < EDGE) { this.drag = { kind: "edge", which: 1 }; return; }
    }
    this.drag = { kind: "press", x0: x, t0: t, moved: false };
  }

  move(e) {
    const { x, y } = this.where(e);
    const t = this.clampT(this.t(x));
    if (!this.drag) {
      this.hover = y < BAND ? t : null;
      const hr = this.handleRect();
      let cursor = "text";
      this.hoverHandle = !!(hr && y >= BAND && x >= hr.x && x <= hr.x + hr.w && y >= hr.y && y <= hr.y + hr.h);
      this.hoverEdge = y < BAND || !this.loop || this.hoverHandle ? null
        : Math.abs(x - this.x(this.loop[0])) < EDGE ? "start" : Math.abs(x - this.x(this.loop[1])) < EDGE ? "end" : null;
      if (y < BAND) cursor = this.markerAt(x) >= 0 ? "ew-resize" : "pointer";
      else if (hr && x >= hr.x && x <= hr.x + hr.w && y >= hr.y && y <= hr.y + hr.h) cursor = "grab";
      else if (this.loop && (Math.abs(x - this.x(this.loop[0])) < EDGE || Math.abs(x - this.x(this.loop[1])) < EDGE)) cursor = "ew-resize";
      this.canvas.style.cursor = cursor;
      this.draw();
      return;
    }
    const d = this.drag;
    if (d.kind === "press") {
      if (!d.moved && Math.abs(x - d.x0) < CLICK_SLOP) return;
      d.moved = true;
      this.loop = this.snap(Math.min(d.t0, t), Math.max(d.t0, t));
      this.hooks.loopChanged(this.loop, false);
    } else if (d.kind === "edge") {
      const loop = [...this.loop];
      loop[d.which] = t;
      if (loop[0] > loop[1]) { loop.reverse(); d.which = 1 - d.which; }
      this.loop = loop;
      this.hooks.loopChanged(this.loop, false);
    } else if (d.kind === "slide") {
      const dt = this.t(x) - this.t(d.x0);
      const len = d.start[1] - d.start[0];
      const a = Math.max(0, Math.min(this.duration - len, d.start[0] + dt));
      this.loop = [a, a + len];
      this.hooks.loopChanged(this.loop, false);
    } else if (d.kind === "marker") {
      if (!d.moved && Math.abs(x - d.x0) < CLICK_SLOP) return;
      d.moved = true;
      this.markers[d.index] = t;
      this.draw();
    } else if (d.kind === "band") {
      if (Math.abs(x - d.x0) >= CLICK_SLOP) d.moved = true;
    }
    this.draw();
  }

  up(e) {
    const d = this.drag;
    this.drag = null;
    if (!d) return;
    const { x } = this.where(e);
    if (d.kind === "press") {
      if (!d.moved) this.hooks.seek(this.clampT(d.t0));
      else if (this.loop[1] - this.loop[0] < 0.05) { this.loop = null; this.hooks.loopChanged(null, true); }
      else this.hooks.loopChanged(this.loop, true);
    } else if (d.kind === "edge" || d.kind === "slide") {
      this.hooks.loopChanged(this.loop, true);
    } else if (d.kind === "marker") {
      if (d.moved) { this.setMarkers(this.markers); this.hooks.markersChanged(this.markers); }
      else this.bandClick(this.t(x), e.shiftKey);
    } else if (d.kind === "band" && !d.moved) {
      this.bandClick(d.t, d.shift);
    }
    this.draw();
  }

  bandClick(t, shift) {
    const sec = this.sections().find(([a, b]) => t >= a && t < b);
    if (!sec) { this.hooks.seek(this.clampT(t)); return; }
    if (shift && this.loop) this.loop = [Math.min(this.loop[0], sec[0]), Math.max(this.loop[1], sec[1])];
    else this.loop = [...sec];
    this.hooks.loopChanged(this.loop, true, true);
  }

  context(e) {
    e.preventDefault();
    const { x, y } = this.where(e);
    const m = y < BAND ? this.markerAt(x) : -1;
    if (m >= 0) {
      if (confirm("Delete this section marker?")) {
        this.markers.splice(m, 1);
        this.setMarkers(this.markers);
        this.hooks.markersChanged(this.markers);
      }
      return;
    }
    if (this.hooks.menu) this.hooks.menu(this.clampT(this.t(x)), e.clientX, e.clientY);
  }

  wheel(e) {
    if (!this.duration) return;
    e.preventDefault();
    const { x } = this.where(e);
    if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
      const span = this.view[1] - this.view[0];
      const dt = ((e.deltaX || e.deltaY) / this.width) * span;
      const start = Math.max(this.lo, Math.min(this.hi - span, this.view[0] + dt));
      this.view = [start, start + span];
      this.image = null; this.draw();
      return;
    }
    this.zoom(e.deltaY < 0 ? 1.25 : 0.8, this.t(x));
  }
}

function roundRect(c, x, y, w, h, r) {
  c.beginPath();
  c.moveTo(x + r, y); c.arcTo(x + w, y, x + w, y + h, r); c.arcTo(x + w, y + h, x, y + h, r);
  c.arcTo(x, y + h, x, y, r); c.arcTo(x, y, x + w, y, r); c.closePath();
}

export function formatTime(t, tenths) {
  t = Math.max(0, t);
  const m = Math.floor(t / 60), s = t - m * 60;
  return tenths ? `${m}:${s.toFixed(1).padStart(4, "0")}` : `${m}:${String(Math.floor(s)).padStart(2, "0")}`;
}
