// The YouTube window (the desktop's youtube_window.py): YouTube's own player (its IFrame API: nothing is downloaded,
// as YouTube's terms ask) with SlowDreamer's controls: back 5 seconds, speed, a loop (A and B), and a timeline strip
// under the controls with the loop and section markers (saved per video). The real sound can't be read from YouTube's
// player in a browser, so the strip shows time, not the waveform.

const KEY = "sd:youtube-markers";

function videoId(text) {
  text = (text || "").trim();
  const m = text.match(/(?:youtu\.be\/|v=|\/embed\/|\/shorts\/|\/live\/)([\w-]{11})/) || text.match(/^([\w-]{11})$/);
  return m ? m[1] : null;
}
const fmt = (t) => `${Math.floor(t / 60)}:${(t % 60).toFixed(1).padStart(4, "0")}`;

let apiReady = null;
function loadApi() {
  if (!apiReady) {
    apiReady = new Promise((ok) => {
      window.onYouTubeIframeAPIReady = ok;
      const s = document.createElement("script");
      s.src = "https://www.youtube.com/iframe_api";
      document.head.append(s);
    });
  }
  return apiReady;
}

export class YouTubeWindow {
  constructor(root, { toast, close }) {
    this.root = root; this.toast = toast; this.onClose = close;
    this.player = null; this.id = null; this.loop = null; this.a = null; this.speed = 1;
    this.markers = {};
    try { this.markers = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (_) { /* none */ }
    root.innerHTML = `
      <div class="yt-top">
        <input class="yt-url" type="search" placeholder="Paste a YouTube link (or a video's id) and press Enter">
        <button class="yt-go">Open</button><span class="grow"></span><button class="yt-close">Close YouTube</button>
      </div>
      <div class="yt-stage"><div class="yt-player"></div><p class="yt-empty soft">Paste a YouTube link above. The video plays in YouTube's own player; SlowDreamer's speed, loop and markers work on it.</p></div>
      <div class="yt-controls">
        <button class="yt-back">⟲ 5 seconds</button>
        <span>Speed</span><input class="yt-speed" type="range" min="25" max="200" step="5" value="100" title="Click the handle to return to 100%">
        <span class="yt-speed-text">100%</span>
        <button class="yt-a">Loop start (A)</button><button class="yt-b">Loop end (B)</button><button class="yt-clear">Clear loop</button>
        <span class="yt-loop soft">No loop</span><span class="grow"></span>
        <button class="yt-mark" title="Add a section marker here (S)">Add marker</button>
        <button class="yt-timeline-button lit">Timeline</button>
      </div>
      <canvas class="yt-timeline"></canvas>`;
    const $ = (c) => root.querySelector(c);
    this.el = { url: $(".yt-url"), stage: $(".yt-player"), empty: $(".yt-empty"), speed: $(".yt-speed"), speedText: $(".yt-speed-text"),
      loop: $(".yt-loop"), timeline: $(".yt-timeline"), timelineButton: $(".yt-timeline-button") };
    $(".yt-go").onclick = () => this.load(this.el.url.value);
    this.el.url.addEventListener("keydown", (e) => { if (e.key === "Enter") this.load(this.el.url.value); });
    $(".yt-close").onclick = () => this.close();
    $(".yt-back").onclick = () => this.seek(this.time() - 5);
    this.el.speed.oninput = () => this.setSpeed(this.el.speed.value / 100);
    this.el.speed.addEventListener("dblclick", () => this.setSpeed(1));
    $(".yt-a").onclick = () => { this.a = this.time(); this.loop = null; this.showLoop(); };
    $(".yt-b").onclick = () => {
      const b = this.time();
      if (this.a !== null && b > this.a + 0.2) { this.loop = [this.a, b]; this.seek(this.a); }
      this.showLoop();
    };
    $(".yt-clear").onclick = () => { this.loop = null; this.a = null; this.showLoop(); };
    $(".yt-mark").onclick = () => this.addMarker(this.time());
    this.el.timelineButton.onclick = () => {
      this.el.timeline.classList.toggle("hidden");
      this.el.timelineButton.classList.toggle("lit", !this.el.timeline.classList.contains("hidden"));
    };
    this.bindTimeline();
    root.addEventListener("keydown", (e) => {
      if (e.target.matches("input[type=search]")) return;
      if (e.code === "KeyS") this.addMarker(this.time());
    });
    this.timer = null;
  }

  open() {
    this.root.classList.remove("hidden");
    this.el.url.focus();
    clearInterval(this.timer);
    this.timer = setInterval(() => this.tick(), 50);
  }
  close() {
    if (this.player && this.player.pauseVideo) this.player.pauseVideo();
    clearInterval(this.timer);
    if (this.onClose) this.onClose(); else this.root.classList.add("hidden");
  }

  async load(text) {
    const id = videoId(text);
    if (!id) return this.toast("That doesn't look like a YouTube link.");
    this.id = id; this.loop = null; this.a = null; this.showLoop();
    this.el.empty.classList.add("hidden");
    await loadApi();
    if (this.player) { this.player.loadVideoById(id); return; }
    this.player = new window.YT.Player(this.el.stage, {
      videoId: id, width: "100%", height: "100%",
      playerVars: { rel: 0, modestbranding: 1, playsinline: 1 },
      events: { onReady: () => this.setSpeed(this.speed) },
    });
    this.el.stage = this.root.querySelector(".yt-stage iframe") || this.el.stage;
  }

  time() { return this.player && this.player.getCurrentTime ? this.player.getCurrentTime() : 0; }
  duration() { return this.player && this.player.getDuration ? this.player.getDuration() : 0; }
  seek(t) { if (this.player && this.player.seekTo) this.player.seekTo(Math.max(0, t), true); }

  setSpeed(speed) {
    this.speed = Math.max(0.25, Math.min(2, speed));
    this.el.speed.value = Math.round(this.speed * 100);
    this.el.speedText.textContent = Math.round(this.speed * 100) + "%";
    if (this.player && this.player.setPlaybackRate) this.player.setPlaybackRate(this.speed);
  }

  showLoop() {
    this.el.loop.textContent = this.loop ? `Loop ${fmt(this.loop[0])} – ${fmt(this.loop[1])}` : this.a !== null ? `From ${fmt(this.a)}: press B at the end` : "No loop";
  }

  ownMarkers() { return (this.id && this.markers[this.id]) || []; }
  saveMarkers(list) { this.markers[this.id] = list.sort((x, y) => x - y); localStorage.setItem(KEY, JSON.stringify(this.markers)); }
  addMarker(t) { if (this.id) { this.saveMarkers([...this.ownMarkers(), t]); this.toast(`Marker at ${fmt(t)}.`); } }

  tick() {
    if (this.loop && this.player && this.player.getPlayerState && this.player.getPlayerState() === 1) {
      if (this.time() >= this.loop[1] || this.time() < this.loop[0] - 1) this.seek(this.loop[0]);
    }
    this.drawTimeline();
  }

  // The timeline strip: click to jump, drag to loop, click between two markers to loop that section
  bindTimeline() {
    const c = this.el.timeline;
    let press = null;
    const at = (e) => { const r = c.getBoundingClientRect(); return ((e.clientX - r.left) / r.width) * this.duration(); };
    c.addEventListener("pointerdown", (e) => { press = { t: at(e), x: e.clientX }; c.setPointerCapture(e.pointerId); });
    c.addEventListener("pointermove", (e) => {
      if (!press || Math.abs(e.clientX - press.x) < 4) return;
      const t = at(e);
      this.loop = [Math.min(press.t, t), Math.max(press.t, t)];
      this.showLoop();
    });
    c.addEventListener("pointerup", (e) => {
      if (press && Math.abs(e.clientX - press.x) < 4) {
        const t = at(e), r = c.getBoundingClientRect();
        if (e.clientY - r.top < 12 && this.ownMarkers().length) {   // the band: loop the section
          const m = [0, ...this.ownMarkers(), this.duration()];
          for (let i = 0; i + 1 < m.length; i++) if (m[i] <= t && t < m[i + 1]) { this.loop = [m[i], m[i + 1]]; this.seek(m[i]); }
          this.showLoop();
        } else this.seek(t);
      } else if (this.loop) this.seek(this.loop[0]);
      press = null;
    });
    c.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      const t = at(e), d = this.duration(), r = c.getBoundingClientRect();
      const near = this.ownMarkers().find((m) => Math.abs((m - t) / d * r.width) < 6);
      if (near !== undefined && confirm(`Delete the marker at ${fmt(near)}?`)) this.saveMarkers(this.ownMarkers().filter((m) => m !== near));
      else if (near === undefined) this.addMarker(t);
    });
  }

  drawTimeline() {
    const c = this.el.timeline;
    if (c.classList.contains("hidden") || this.root.classList.contains("hidden")) return;
    const dpr = window.devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight;
    if (!W || !H) return;
    if (c.width !== Math.round(W * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
    const g = c.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.fillStyle = "#16171f"; g.fillRect(0, 0, W, H);
    const d = this.duration();
    if (!d) return;
    const x = (t) => (t / d) * W;
    g.fillStyle = "#26283a"; g.fillRect(0, 0, W, 12);
    g.strokeStyle = "#3a3d52"; g.lineWidth = 1;
    const step = d > 1200 ? 300 : d > 300 ? 60 : 10;
    g.font = "11px 'Segoe UI', sans-serif"; g.fillStyle = "#8a8fa8";
    for (let t = 0; t < d; t += step) { g.beginPath(); g.moveTo(x(t), 12); g.lineTo(x(t), H); g.stroke(); g.fillText(fmt(t).replace(/\.\d$/, ""), x(t) + 3, H - 5); }
    if (this.loop) { g.fillStyle = "rgba(100, 180, 255, 0.3)"; g.fillRect(x(this.loop[0]), 0, x(this.loop[1]) - x(this.loop[0]), H); }
    g.fillStyle = "#f5a9c4";
    for (const m of this.ownMarkers()) g.fillRect(x(m) - 1, 0, 3, H);
    g.fillStyle = "#f38ba8"; g.fillRect(x(this.time()) - 1, 0, 2, H);
  }
}
