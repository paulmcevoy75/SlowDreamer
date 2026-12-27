// The drum grid (the desktop's drums panel): one lane per drum, each hit a dot (brighter when louder), lined up in
// time with the score above it. Bar lines at each beat 1; a click jumps there.
import { LANE_ORDER, INSTRUMENTS } from "./drums.js";

const MARGIN = 96;   // the score's own left margin, so times line up

export class DrumGrid {
  constructor(canvas, score, hooks) {
    this.canvas = canvas;
    this.score = score;     // the NotesPanel: its x(t) and t(x) place everything
    this.hooks = hooks;     // {seek(t), playhead()}
    this.hits = [];
    this.lanes = [];
    canvas.addEventListener("pointerdown", (e) => {
      const r = canvas.getBoundingClientRect(), x = e.clientX - r.left;
      if (x > MARGIN) this.hooks.seek(Math.max(0, this.score.t(x)));
    });
  }

  setHits(hits) {
    this.hits = hits || [];
    const used = new Set(this.hits.map((h) => h.drum));
    this.lanes = LANE_ORDER.filter((d) => used.has(d));
    this.loudest = {};
    for (const h of this.hits) this.loudest[h.drum] = Math.max(this.loudest[h.drum] || 0, h.strength);
    this.draw();
  }

  draw() {
    const c = this.canvas, dpr = window.devicePixelRatio || 1;
    const W = c.clientWidth, H = c.clientHeight;
    if (!W || !H) return;
    if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
    const g = c.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.fillStyle = "#16171f"; g.fillRect(0, 0, W, H);
    const lanes = this.lanes.length ? this.lanes : LANE_ORDER.slice(0, 7);
    const row = H / lanes.length;
    const score = this.score;
    // bar lines
    g.strokeStyle = "rgba(255, 255, 255, 0.16)"; g.lineWidth = 1;
    for (const k of score.ones || []) {
      const x = score.x(score.beats[k]);
      if (x < MARGIN || x > W) continue;
      g.beginPath(); g.moveTo(x, 0); g.lineTo(x, H); g.stroke();
    }
    g.font = "12px 'Segoe UI', sans-serif"; g.textBaseline = "middle";
    lanes.forEach((drum, i) => {
      const y = (i + 0.5) * row;
      g.fillStyle = i % 2 ? "rgba(255,255,255,0.03)" : "rgba(255,255,255,0.06)";
      g.fillRect(0, i * row, W, row);
      g.fillStyle = "#c8cbe0"; g.fillText(INSTRUMENTS[drum][1], 8, y);
    });
    const first = score.t(MARGIN), last = score.t(W);
    const radius = Math.max(2.5, Math.min(6, row * 0.3));
    for (const h of this.hits) {
      if (h.time < first || h.time > last) continue;
      const i = lanes.indexOf(h.drum);
      if (i < 0) continue;
      const level = Math.min(1, h.strength / (this.loudest[h.drum] || 1));
      g.fillStyle = `rgba(250, 179, 135, ${0.3 + 0.7 * level})`;
      g.beginPath(); g.arc(score.x(h.time), (i + 0.5) * row, radius, 0, 2 * Math.PI); g.fill();
    }
    const x = score.x(this.hooks.playhead());
    g.strokeStyle = "#f38ba8"; g.lineWidth = 2;
    g.beginPath(); g.moveTo(x, 0); g.lineTo(x, H); g.stroke();
    g.fillStyle = "#16171f"; g.fillRect(0, 0, MARGIN - 4, H);
    lanes.forEach((drum, i) => { g.fillStyle = "#c8cbe0"; g.fillText(INSTRUMENTS[drum][1], 8, (i + 0.5) * row); });
  }
}
