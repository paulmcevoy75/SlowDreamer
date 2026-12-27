// The video: drawn onto a canvas so it can be zoomed freely, and kept in step with the sound engine (the video
// element itself is silent). Left drag selects a box to zoom into, the wheel zooms, a right drag moves, Esc or the
// X goes back to the whole picture; Ctrl+Z / Ctrl+Y step back and forward through zooms.

export class VideoView {
  constructor(box, canvas, video, zoomBox, zoomOut) {
    this.box = box; this.canvas = canvas; this.video = video; this.zoomBox = zoomBox; this.zoomOutButton = zoomOut;
    this.ctx = canvas.getContext("2d");
    this.crop = null;            // [x, y, w, h] in video pixels, or null for the whole picture
    this.history = []; this.future = [];
    this.drag = null;
    this.target = 0; this.rate = 1; this.playing = false;
    new ResizeObserver(() => this.resize()).observe(canvas);
    canvas.addEventListener("pointerdown", (e) => this.down(e));
    canvas.addEventListener("pointermove", (e) => this.move(e));
    canvas.addEventListener("pointerup", (e) => this.up(e));
    canvas.addEventListener("wheel", (e) => this.wheel(e), { passive: false });
    canvas.addEventListener("contextmenu", (e) => e.preventDefault());
    zoomOut.addEventListener("click", () => this.reset());
    const frame = () => { this.paint(); requestAnimationFrame(frame); };
    requestAnimationFrame(frame);
  }

  load(url) {
    this.video.src = url;
    this.crop = null; this.history = []; this.future = [];
    this.zoomOutButton.classList.add("hidden");
  }

  unload() { this.video.removeAttribute("src"); this.video.load(); }

  resize() {
    const r = this.canvas.getBoundingClientRect(), ratio = window.devicePixelRatio || 1;
    this.canvas.width = Math.max(1, Math.round(r.width * ratio));
    this.canvas.height = Math.max(1, Math.round(r.height * ratio));
  }

  source() {
    const vw = this.video.videoWidth || 16, vh = this.video.videoHeight || 9;
    return this.crop || [0, 0, vw, vh];
  }

  // Where the (cropped) picture is drawn on the canvas, keeping its shape.
  content() {
    const [, , sw, sh] = this.source();
    const cw = this.canvas.width, ch = this.canvas.height;
    const scale = Math.min(cw / sw, ch / sh);
    const w = sw * scale, h = sh * scale;
    return { x: (cw - w) / 2, y: (ch - h) / 2, w, h, scale };
  }

  toSource(px, py) {
    const ratio = window.devicePixelRatio || 1;
    const c = this.content(), [sx, sy] = this.source();
    return [sx + (px * ratio - c.x) / c.scale, sy + (py * ratio - c.y) / c.scale];
  }

  setCrop(crop, remember = true) {
    if (remember) { this.history.push(this.crop); this.future = []; }
    const vw = this.video.videoWidth, vh = this.video.videoHeight;
    if (crop) {
      let [x, y, w, h] = crop;
      w = Math.max(16, Math.min(vw, w)); h = Math.max(9, Math.min(vh, h));
      x = Math.max(0, Math.min(vw - w, x)); y = Math.max(0, Math.min(vh - h, y));
      crop = w >= vw - 1 && h >= vh - 1 ? null : [x, y, w, h];
    }
    this.crop = crop;
    this.zoomOutButton.classList.toggle("hidden", !crop);
  }

  reset() { if (this.crop) this.setCrop(null); }
  undo() { if (this.history.length) { this.future.push(this.crop); this.setCrop(this.history.pop(), false); } }
  redo() { if (this.future.length) { this.history.push(this.crop); this.setCrop(this.future.pop(), false); } }

  where(e) { const r = this.canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; }

  down(e) {
    if (!this.video.videoWidth) return;
    try { this.canvas.setPointerCapture(e.pointerId); } catch (_) { /* some pointers can't be captured */ }
    const [x, y] = this.where(e);
    this.drag = { button: e.button, x0: x, y0: y, crop: this.source() };
  }

  move(e) {
    const d = this.drag;
    if (!d) return;
    const [x, y] = this.where(e);
    if (d.button === 0) {
      const l = Math.min(x, d.x0), t = Math.min(y, d.y0);
      Object.assign(this.zoomBox.style, { left: l + "px", top: t + "px", width: Math.abs(x - d.x0) + "px", height: Math.abs(y - d.y0) + "px" });
      this.zoomBox.classList.toggle("hidden", Math.abs(x - d.x0) < 6 && Math.abs(y - d.y0) < 6);
    } else if (d.button === 2 && this.crop) {
      const ratio = window.devicePixelRatio || 1, scale = this.content().scale;
      const [cx, cy, cw, ch] = d.crop;
      this.setCrop([cx - ((x - d.x0) * ratio) / scale, cy - ((y - d.y0) * ratio) / scale, cw, ch], false);
    }
  }

  up(e) {
    const d = this.drag;
    this.drag = null;
    this.zoomBox.classList.add("hidden");
    if (!d) return;
    const [x, y] = this.where(e);
    if (d.button === 0 && Math.abs(x - d.x0) > 8 && Math.abs(y - d.y0) > 8) {
      const [x1, y1] = this.toSource(Math.min(x, d.x0), Math.min(y, d.y0));
      const [x2, y2] = this.toSource(Math.max(x, d.x0), Math.max(y, d.y0));
      this.setCrop([x1, y1, x2 - x1, y2 - y1]);
    } else if (d.button === 2 && this.crop) {
      this.history.push(d.crop);
    }
  }

  wheel(e) {
    if (!this.video.videoWidth) return;
    e.preventDefault();
    const [px, py] = this.where(e);
    const [ax, ay] = this.toSource(px, py);
    const [sx, sy, sw, sh] = this.source();
    const f = e.deltaY < 0 ? 0.8 : 1.25;
    this.setCrop([ax - (ax - sx) * f, ay - (ay - sy) * f, sw * f, sh * f], false);
  }

  // Keep the picture where the sound is (heard: seconds, as it comes out of the speakers).
  follow(heard, speed, playing) {
    const v = this.video;
    if (!v.src || v.readyState < 1) return;
    const drift = heard - v.currentTime;
    if (!playing) {
      if (!v.paused) v.pause();
      if (Math.abs(drift) > 0.04) v.currentTime = heard;
      return;
    }
    if (Math.abs(drift) > 1 || (v.paused && Math.abs(drift) > 0.1)) v.currentTime = heard;
    const nudge = Math.max(-0.15, Math.min(0.15, drift * 0.5));   // catch up small drift gently
    const rate = Math.max(0.0625, Math.min(4, speed * (1 + nudge)));
    if (Math.abs(v.playbackRate - rate) > 0.005) v.playbackRate = rate;
    if (v.paused) v.play().catch(() => {});
  }

  // The browser sometimes throws away a paused, hidden video's picture (seen 14 Dec after the window was resized):
  // drawing it then gives nothing, and the box stays black until reloaded. Once a second, check one pixel and
  // reload the video at the same spot if it has gone blank.
  stillThere() {
    const v = this.video, now = performance.now();
    if (!v.paused || v.seeking || v.readyState < 2 || now - (this.checked || 0) < 1000 || this.reloading) return;
    this.checked = now;
    if (!this.probe) { this.probe = document.createElement("canvas"); this.probe.width = this.probe.height = 1; }
    const g = this.probe.getContext("2d", { willReadFrequently: true });
    g.clearRect(0, 0, 1, 1);
    g.drawImage(v, 0, 0, 1, 1);
    if (g.getImageData(0, 0, 1, 1).data[3] !== 0) { this.tries = 0; return; }
    if ((this.tries = (this.tries || 0) + 1) > 3) return;   // it didn't help: don't keep reloading
    const at = v.currentTime, src = v.src;
    this.reloading = true;
    v.addEventListener("loadeddata", () => { v.currentTime = at; this.reloading = false; }, { once: true });
    v.src = src;
    v.load();
  }

  paint() {
    const c = this.ctx, v = this.video;
    if (!v.videoWidth) return;
    this.stillThere();
    c.fillStyle = "black";
    c.fillRect(0, 0, this.canvas.width, this.canvas.height);
    const [sx, sy, sw, sh] = this.source(), d = this.content();
    c.imageSmoothingQuality = "high";
    c.drawImage(v, sx, sy, sw, sh, d.x, d.y, d.w, d.h);
  }
}
