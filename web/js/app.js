// SlowDreamer for the web: the page's controller. Opens a song or video, plays it through the sound engine
// (engine-worklet.js), and wires up the waveform, video zoom, speed and pitch, sections, the mixer, splitting
// (split-worker.js, only if the player chooses to download the splitter) and the Trainer.

import { Waveform, formatTime } from "./waveform.js";
import { VideoView } from "./video.js";
import { Trainer } from "./trainer.js";
import * as library from "./library.js";
import { NotesPanel, NOTATION_DEFAULTS } from "./notes.js";
import { scorePages, printPages, scoreFontReady } from "./score-pages.js";
import { listeningSpeed } from "./slow-listen.js";
import { applyFilters, FILTER_DEFAULTS, menuItems, measureCents, tuningText, retuneCents, hertzFromCents, centsFromHertz } from "./filters.js";
import { download, wav } from "./render.js";
import { Metronome } from "./metronome.js";
import { DrumGrid } from "./drum-grid.js";
import { TEXTS as LEARN_TEXTS } from "./learning-texts.js";
import { Grid as ScoreGrid, musicXml, quantizedMidi, playedMidi } from "./score-export.js";
import { findChords } from "./chords.js";
import { songsIn, match, place } from "./ireal.js";
import * as irealLibrary from "./ireal-library.js";
import { PitchView } from "./pitch-view.js";
import { parseSections, showSections, partLabel as leadLabel, BACKING_PARTS } from "./leads.js";
import { syllableNotes, pitchXml, quarterToneNotes } from "./pitch-line.js";
import { METERS, barIndexes, countInPlan, scaleResult, downbeatFromTaps, evenBeats, nearestIndex } from "./beat.js";

const $ = (id) => document.getElementById(id);
const SAMPLE_RATE = 44100;
const FOLD_SHARE = 0.2;   // parts quieter than this share of the loudest join "other", as on the desktop
const DRUMS_FOLD_SHARE = 0.05;  // drums keep their own strip down to this (as the desktop, 12 Dec)

// ---------------------------------------------------------------------------------------------------------------
// The sound engine

class Engine {
  constructor() {
    this.ctx = null; this.node = null;
    this.seconds = 0; this.loops = 0; this.isPlaying = false;
    this.speed = 1; this.semitones = 0;
    this.extra = Math.max(0, Math.min(500, Number(localStorage.getItem("sd:speaker-delay")) || 0)) / 1000;
    this.listeners = {};
  }

  async start() {
    if (this.ctx) return;
    this.ctx = new AudioContext({ sampleRate: SAMPLE_RATE, latencyHint: "interactive" });
    await this.ctx.audioWorklet.addModule("js/engine-worklet.js");
    this.node = new AudioWorkletNode(this.ctx, "slowdreamer-engine", { numberOfInputs: 0, outputChannelCount: [2] });
    this.node.connect(this.ctx.destination);
    this.node.port.onmessage = (e) => {
      const m = e.data;
      if (m.type === "pos") {
        this.seconds = m.seconds; this.loops = m.loops; this.isPlaying = m.playing;
        this.speed = m.speed; this.semitones = m.semitones;
        this.stamp = performance.now();
      } else if (m.type === "looped") {
        this.loops = m.loops; this.speed = m.speed; this.semitones = m.semitones;
        (this.listeners.looped || (() => {}))(m);
      } else if (m.type === "ended") {
        this.isPlaying = false;
        (this.listeners.ended || (() => {}))();
      }
    };
  }

  post(m, transfer) { if (this.node) this.node.port.postMessage(m, transfer || []); }
  on(name, f) { this.listeners[name] = f; }

  // Where the music coming out of the speakers is: the engine's position less what's still in the sound card.
  heard() {
    if (!this.ctx) return 0;
    let t = this.seconds;
    if (this.isPlaying && this.stamp) t += ((performance.now() - this.stamp) / 1000) * this.speed;
    const delay = (this.ctx.outputLatency || 0) + (this.ctx.baseLatency || 0) + (this.extra || 0);   // + the speaker delay set
    return Math.max(0, this.isPlaying ? t - delay * this.speed : t);
  }
}

// ---------------------------------------------------------------------------------------------------------------
// State

const engine = new Engine();
const state = {
  name: "", key: "", duration: 0, buffer: null, mono: null, hasVideo: false,
  loop: null, loopOn: true, markers: [], speed: 1, semitones: 0, cents: 0, bpm: 0,
  parts: null, gains: {}, mutes: {}, solos: {}, splitRange: null, splitting: false,
  beat: null, heard: null, beatSet: null, beatFinding: null, trim: null, trimMode: false,
};
let trainer = null;
let videoView = null;

const waveform = new Waveform($("wave"), {
  seek: (t) => seek(t),
  loopChanged: (loop, done, fromSection) => setLoop(loop, done, fromSection),
  markersChanged: (markers) => { state.markers = markers; save(); },
});

// ---------------------------------------------------------------------------------------------------------------
// Opening

$("open").onclick = () => $("file").click();
$("file").onchange = () => { if ($("file").files[0]) open($("file").files[0]); };
const drop = $("drop");
for (const target of [document.body]) {
  target.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  target.addEventListener("dragleave", () => drop.classList.remove("over"));
  target.addEventListener("drop", (e) => {
    e.preventDefault(); drop.classList.remove("over");
    const f = e.dataTransfer.files[0];
    if (f) open(f);
  });
}

async function open(file) {
  try {
    await engine.start();
    status("Opening " + file.name + "…", 0);
    if (trainer) trainer.stop();
    pause();
    const bytes = await file.arrayBuffer();
    const buffer = await engine.ctx.decodeAudioData(bytes);
    const left = buffer.getChannelData(0), right = buffer.numberOfChannels > 1 ? buffer.getChannelData(1) : left;
    const mono = new Float32Array(buffer.length);
    for (let i = 0; i < mono.length; i++) mono[i] = (left[i] + right[i]) / 2;
    Object.assign(state, { name: file.name, key: file.name + ":" + file.size, duration: buffer.duration, buffer, mono,
      loop: null, markers: [], kept: [], parts: null, splitParts: null, leadsRunning: false, gains: {}, mutes: {}, solos: {}, splitRange: null, bpm: 0 });
    engine.post({ type: "load", samples: mono.slice() });
    waveform.setSamples(mono, SAMPLE_RATE);
    $("title").textContent = file.name;
    // Video?
    state.hasVideo = false;
    if (file.type.startsWith("video/") || /\.(mp4|m4v|mov|webm|mkv)$/i.test(file.name)) {
      if (!videoView) videoView = new VideoView($("video-box"), $("video-canvas"), $("video"), $("zoom-box"), $("zoom-out"));
      if (state.videoUrl) URL.revokeObjectURL(state.videoUrl);
      state.videoUrl = URL.createObjectURL(file);
      videoView.load(state.videoUrl);
      await new Promise((ok) => { $("video").onloadedmetadata = ok; $("video").onerror = ok; setTimeout(ok, 4000); });
      state.hasVideo = $("video").videoWidth > 0;
    } else if (videoView) videoView.unload();
    $("drop").classList.add("hidden");
    $("video-box").classList.toggle("hidden", !state.hasVideo);
    $("main").classList.toggle("audio-only", !state.hasVideo);
    for (const id of ["wave-area", "controls", "grip"]) $(id).classList.remove("hidden");
    $("side-button").disabled = !state.hasVideo;
    $("pop-button").disabled = $("pop-menu").disabled = !state.hasVideo;
    for (const id of ["tap-menu", "split-tools", "split-button", "mixer-menu", "notes-menu", "analyze-button"]) $(id).disabled = false;
    $("mixer").classList.add("hidden");
    $("notes").classList.add("hidden");
    state.notes = null; state.notesFor = null; state.notesFinder = null;
    notes.setNotes([]);
    state.beat = null; state.heard = null; state.beatFinding = null;
    for (const id of ["beat-button", "beat-menu", "beat-mark", "clear-marks", "trim-menu", "split-perc", "ireal-chart", "drums-menu", "drums-find"]) $(id).disabled = false;
    state.drums = null; drumGrid.setHits([]); showDrums(false);
    showBottom();
    state.started = false;
    $("trainer-button").disabled = false;
    restore();
    status("");
    state.trackId = null;
    try {
      state.trackId = await library.remember(file);
      const saved = await library.loadParts(state.trackId);
      const used = finderKey();
      const kept = await library.loadNotes(notesStoreId(state.trackId, used)).catch(() => null);
      if (kept && state.trackId && kept.length) { state.notes = kept; state.notesFinder = used; refreshNotes(); showNotes(true); measureNotes(); }
      const drums = state.trackId ? await library.loadDrums(state.trackId).catch(() => null) : null;
      if (drums && drums.length) { state.drums = drums; drumGrid.setHits(drums); }
      // the beat found last time comes back at once (what the network heard is kept)
      const heard = await library.loadHeard(state.trackId).catch(() => null);
      if (heard && !state.heard) { state.heard = { beat: heard.beat, down: heard.down }; if (!state.beatSet.removed) followBeat(); }
      if (saved && saved.parts.other && saved.parts.other.length === state.mono.length) {
        installParts(saved.parts, saved.from, saved.to);
        toast("Opened with its split from last time.");
      }
    } catch (error) {
      toast("This browser couldn't keep the track for next time (" + (error.message || error) + ").");
    }
    showRecent();
    if (state.hipHop && !state.parts) hipHop();
    if (settings.prepare && !state.notes) findNotes();
  } catch (error) {
    status("");
    toast("Couldn't open that file: " + (error.message || error));
  }
}

// Each file keeps its sections, loop, speed, pitch and tempo in this browser.
function save() {
  if (!state.key || state.restoring) return;   // not while the track's own settings are being put back
  const data = { markers: state.markers, loop: state.loop, speed: state.speed, semitones: state.semitones, cents: state.cents, bpm: state.bpm,
                 beatSet: state.beatSet, trim: state.trim, kept: state.kept, ireal: state.ireal, notation: state.notation,
                 filters: state.filters, micro: state.microOn, hipHop: state.hipHop };
  try { localStorage.setItem("sd:" + state.key, JSON.stringify(data)); } catch (_) { /* storage full */ }
}

function restore() {
  let data = {};
  try { data = JSON.parse(localStorage.getItem("sd:" + state.key) || "{}"); } catch (_) { /* nothing saved */ }
  state.restoring = true;
  try { restoreFrom(data); } finally { state.restoring = false; }
}

function restoreFrom(data) {
  state.markers = data.markers || [];
  waveform.setMarkers(state.markers);
  state.bpm = data.bpm || 0;
  state.beatSet = { ...beatDefaults(), ...(data.beatSet || {}) };
  waveform.setBeats([], [], [], 4);
  waveform.setTapMarks(state.beatSet.tapMarks);
  $("snap").disabled = true;
  state.trim = data.trim || null; state.trimMode = false;
  state.kept = data.kept || [];
  state.ireal = data.ireal || null;
  state.notation = { ...NOTATION_DEFAULTS, ...(data.notation || {}) };   // a new track starts from the defaults
  showNotation();
  state.filters = { ...FILTER_DEFAULTS, ...(data.filters || {}) };   // filters off on a new track, as the desktop
  buildFilterMenus();
  pitchView.clear(); state.pitchLines = {}; state.pitchWanted = new Set();
  showMicro(!!data.micro);
  state.hipHop = !!data.hipHop; $("adv-hiphop").checked = state.hipHop; state.rapNotes = null; state.backingBeat = false;
  notes.setChords([], []);
  applyTrim();
  setLoop(data.loop || null, true);
  setSpeed(data.speed || 1);
  state.cents = data.cents || 0;
  setPitch(data.semitones || 0);
  seek(data.loop ? data.loop[0] : 0);
  showBpm();
}

// ---------------------------------------------------------------------------------------------------------------
// Playing

function playing() { return engine.isPlaying; }

async function play() {
  if (!state.mono) return;
  await engine.ctx.resume();
  if (state.loop && state.loopOn) {
    const t = engine.heard();
    if (t < state.loop[0] || t >= state.loop[1] - 0.02) seek(state.loop[0]);
  } else if (engine.seconds >= (state.trim ? state.trim[1] : state.duration) - 0.05) seek(state.trim ? state.trim[0] : 0);
  countIn();
  engine.post({ type: "play" });
  engine.isPlaying = true;
  engine.stamp = performance.now();
  showPlaying();
}

function pause() {
  engine.post({ type: "pause" });
  engine.isPlaying = false;
  showPlaying();
}

// Start and Pause, as on the desktop: the one in use is lit.
function showPlaying() {
  if (playing()) state.started = true;
  $("play").textContent = state.started ? "Start" : "Play";
  $("pause").textContent = playing() || !state.started ? "Pause" : "Resume";
  $("pause").disabled = !state.started;
  $("play").classList.toggle("lit", playing());
  $("pause").classList.toggle("lit", !playing() && !!state.started);
}

function seek(t) {
  t = Math.max(state.trim ? state.trim[0] : 0, Math.min(state.trim ? state.trim[1] : state.duration, t));
  engine.post({ type: "seek", seconds: t });
  engine.seconds = t; engine.stamp = performance.now();
  waveform.setPlayhead(t);
}

engine.on("ended", () => { engine.isPlaying = false; showPlaying(); });
engine.on("looped", (m) => { if (trainer) trainer.looped(m.loops); });

$("play").onclick = () => { if (trainer && !$("trainer").classList.contains("hidden")) trainer.play(); else if (!playing()) play(); };
$("pause").onclick = () => { if (trainer && trainer.running) trainer.pause(); else if (playing()) pause(); else if (state.started) play(); };
$("stop").onclick = () => { if (trainer && trainer.running) trainer.stop(); pause(); seek(state.loop && state.loopOn ? state.loop[0] : 0); };

function setLoop(loop, done, fromSection) {
  state.loop = loop;
  waveform.setLoop(loop);
  if (state.trimMode) showTrim();
  engine.post(loop && state.loopOn ? { type: "loop", start: loop[0], end: loop[1] } : { type: "loop", start: null });
  if (done) {
    save();
    if (trainer && !trainer.running) trainer.replan(), trainer.draw();
    if (loop && fromSection) seek(loop[0]);
    else if (loop && playing()) {
      const t = engine.heard();
      if (t < loop[0] || t > loop[1]) seek(loop[0]);
    }
  }
}

$("loop-on").onchange = () => { state.loopOn = $("loop-on").checked; setLoop(state.loop, false); };
$("clear-loop").onclick = () => { if (trainer && trainer.running) return toast("Stop the Trainer first."); setLoop(null, true); };
$("add-marker").onclick = () => addMarker();
$("zoom-in-wave").onclick = () => waveform.zoom(1.25);
$("zoom-out-wave").onclick = () => waveform.zoom(1 / 1.25);

// Left and Right step one frame, as on the desktop
function stepFrame(direction) { if (state.mono) { if (playing()) pause(); seek(engine.heard() + direction / 30); } }

function addMarker() {
  if (!state.mono) return;
  const t = engine.heard();
  if (state.markers.some((m) => Math.abs(m - t) < 0.2)) return;
  state.markers = [...state.markers, t].sort((a, b) => a - b);
  waveform.setMarkers(state.markers);
  save();
}

// ---------------------------------------------------------------------------------------------------------------
// Speed, tempo and pitch

function setSpeed(speed) {
  state.speed = Math.max(0.1, Math.min(1.9, speed));
  engine.post({ type: "speed", value: state.speed });
  showSpeed();
}

function showSpeed() {
  const slider = $("speed"), box = $("speed-box");
  if (state.bpm) {
    slider.min = Math.round(state.bpm * 0.1); slider.max = Math.round(state.bpm * 1.9); slider.step = 5;
    slider.value = state.bpm * state.speed;
    box.min = 10; box.max = 190;
    if (document.activeElement !== box) box.value = Math.round(state.speed * 100);
    $("speed-unit").textContent = "%";
    $("speed-label").textContent = "BPM";
  } else {
    slider.min = 10; slider.max = 190; slider.step = 5;
    slider.value = state.speed * 100;
    box.min = 10; box.max = 190;
    if (document.activeElement !== box) box.value = Math.round(state.speed * 100);
    $("speed-unit").textContent = "%";
    $("speed-label").textContent = "Speed";
  }
  $("speed-pct-box").classList.toggle("hidden", !state.bpm);
  const fine = $("speed-fine"), value = state.bpm ? Math.round(state.bpm * state.speed) : Math.round(state.speed * 100);
  fine.min = slider.min; fine.max = slider.max; fine.value = value;
  $("speed-button").textContent = state.bpm ? `${value} BPM` : `${value}%`;
  $("speed-fine-text").textContent = state.bpm ? `${value} BPM  (${Math.round(state.speed * 100)}%)` : `${value}%  (${state.speed.toFixed(2)}x)`;
  $("speed-reset").textContent = state.bpm ? `Reset to ${Math.round(state.bpm)} BPM` : "Reset to 100%";
}

function fromControl(value) { return state.bpm ? value / state.bpm : value / 100; }

$("speed").oninput = () => { setSpeed(fromControl(+$("speed").value)); save(); };
$("speed-box").onchange = () => { setSpeed(+$("speed-box").value / 100); save(); };
$("speed-button").onclick = (e) => { e.stopPropagation(); $("speed-pop").classList.toggle("hidden"); };
document.addEventListener("pointerdown", (e) => { if (!e.target.closest(".speed-wrap")) $("speed-pop").classList.add("hidden"); });
$("speed-fine").oninput = () => { setSpeed(fromControl(+$("speed-fine").value)); save(); };
$("speed-reset").onclick = () => { setSpeed(1); save(); };
resetOnHandleClick($("speed"), () => { setSpeed(1); save(); });

function showBpm() {
  $("bpm-text").textContent = state.bpm ? `${Math.round(state.bpm)} BPM at full speed` : "";
  $("tap").textContent = state.bpm ? `${Math.round(state.bpm)} BPM` : "Tap tempo";
  $("tap").title = state.bpm ? `${Math.round(state.bpm)} BPM at full speed. Tap again to change it.` : "Tap along with the beat to set the tempo";
  showSpeed();
}

let taps = [];
$("tap").onclick = () => {
  const now = performance.now() / 1000;
  taps = taps.filter((t) => now - t < 3).concat(now);
  if (taps.length >= 4) {
    const gaps = taps.slice(1).map((t, i) => t - taps[i]);
    const beat = gaps.reduce((a, b) => a + b) / gaps.length;
    state.bpm = 60 / beat / state.speed;    // taps are at the speed playing now
    showBpm(); save();
  }
  $("tap").textContent = taps.length < 4 ? `Tap ${4 - taps.length} more` : `${Math.round(state.bpm)} BPM`;
  $("tap-result").textContent = taps.length < 4 ? `Tap ${4 - taps.length} more` : `${Math.round(state.bpm)} BPM at full speed`;
};
$("tap-big").onclick = () => $("tap").click();
$("tap-close").onclick = () => $("tap-dialog").close();

function setPitch(semitones) {
  state.semitones = Math.max(-12, Math.min(12, Math.round(semitones)));
  engine.post({ type: "pitch", value: state.semitones + state.cents / 100 });
  $("pitch").value = state.semitones;
  if (microReady && pitchView.transpose !== state.semitones) { pitchView.transpose = state.semitones; if (state.microOn) pitchView.draw(); }
  const s = state.semitones;
  $("pitch-text").textContent = s ? `${s > 0 ? "up" : "down"} ${Math.abs(s)} half step${Math.abs(s) === 1 ? "" : "s"}` : "as recorded";
  $("cents").value = state.cents;
  $("cents-text").textContent = `${state.cents > 0 ? "+" : ""}${state.cents} cents`;
  $("cents-button").textContent = `Cents ${state.cents >= 0 ? "+" : "−"}${Math.abs(state.cents)}¢`;
}

$("pitch").onchange = () => { setPitch(+$("pitch").value); save(); };
$("pitch").oninput = () => { if ($("pitch").value !== "" && $("pitch").value !== "-") { setPitch(+$("pitch").value); save(); } };
$("cents-button").onclick = (e) => { e.stopPropagation(); $("cents-pop").classList.toggle("hidden"); };
document.addEventListener("pointerdown", (e) => { if (!e.target.closest(".cents-wrap")) $("cents-pop").classList.add("hidden"); });
$("pitch-down").onclick = () => { setPitch(state.semitones - 1); save(); };
$("pitch-up").onclick = () => { setPitch(state.semitones + 1); save(); };
$("cents").oninput = () => { state.cents = +$("cents").value; setPitch(state.semitones); save(); };

resetOnHandleClick($("cents"), () => { state.cents = 0; setPitch(state.semitones); save(); });

// Clicking a slider's handle (without moving it) puts it back, as on the desktop.
function resetOnHandleClick(slider, reset) {
  let before = null, x0 = 0;
  slider.addEventListener("pointerdown", (e) => { before = slider.value; x0 = e.clientX; });
  slider.addEventListener("pointerup", (e) => {
    if (before !== null && slider.value === before && Math.abs(e.clientX - x0) < 3) reset();
    before = null;
  });
}

// ---------------------------------------------------------------------------------------------------------------
// The screen's clock: playhead, time, video

function frame() {
  if (state.mono) {
    const t = Math.min(state.duration, engine.heard());
    waveform.setPlayhead(t, playing());
    $("time").textContent = `${formatTime(t, true)} / ${formatTime(state.duration)}`;
    if (state.hasVideo && videoView) videoView.follow(t, engine.speed, playing());
    if (trainer && trainer.running) {
      // The Trainer changes the speed and key inside the engine: show what's playing.
      if (Math.abs(engine.speed - state.speed) > 1e-4) { state.speed = engine.speed; showSpeed(); }
      const semis = Math.round(engine.semitones - state.cents / 100);
      if (semis !== state.semitones) { state.semitones = semis; setPitch(semis); }
    }
    if (trainer) trainer.tick();
    if (state.microOn && !$("notes").classList.contains("hidden")) pitchView.setPlayhead(t, playing());
    else if (!$("notes").classList.contains("hidden")) { notes.tick(); paintScoreScroll(); if (!$("drums-row").classList.contains("hidden")) drumGrid.draw(); }
    if ($("play").classList.contains("lit") !== playing()) showPlaying();
    const span = waveform.view[1] - waveform.view[0];
    $("wave-zoom").textContent = (state.duration / Math.max(0.01, span)).toFixed(1) + "x";
  }
}
// A timer rather than animation frames, so the video and the Trainer keep up even when the page is in the background.
setInterval(frame, 33);

// ---------------------------------------------------------------------------------------------------------------
// Keys

document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "o") { e.preventDefault(); $("file").click(); return; }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); $("save-menu").click(); return; }
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "t" && state.mono) { e.preventDefault(); trimButton(); return; }
  if (e.target.matches("input[type=number], select, textarea") || !state.mono) return;
  if (e.code === "Space") { e.preventDefault(); if (trainer && trainer.running) trainer.pause(); else (playing() ? pause() : play()); }
  else if (e.key === "s" || e.key === "S") addMarker();
  else if ((e.key === "b" || e.key === "B") && !e.ctrlKey && !e.metaKey) addBeatMark();
  else if (e.key === "Escape" && videoView) videoView.reset();
  else if ((e.ctrlKey || e.metaKey) && e.key === "z" && videoView) { e.preventDefault(); videoView.undo(); }
  else if ((e.ctrlKey || e.metaKey) && e.key === "y" && videoView) { e.preventDefault(); videoView.redo(); }
  else if (e.key === "ArrowLeft") { e.preventDefault(); stepFrame(-1); }
  else if (e.key === "ArrowRight") { e.preventDefault(); stepFrame(1); }
  else if (e.key === "F11") { e.preventDefault(); fullScreen(); }
  else if ((e.ctrlKey || e.metaKey) && (e.key === "=" || e.key === "+")) { e.preventDefault(); waveform.zoom(1.25); }
  else if ((e.ctrlKey || e.metaKey) && e.key === "-") { e.preventDefault(); waveform.zoom(1 / 1.25); }
  else if ((e.ctrlKey || e.metaKey) && e.key === "0") { e.preventDefault(); waveform.zoom(1e-9); }
});

// ---------------------------------------------------------------------------------------------------------------
// Trainer

const app = {
  engine, loop: () => state.loop, setLoop: (l) => { $("loop-on").checked = true; state.loopOn = true; setLoop(l, true); },
  duration: () => state.duration, bpm: () => state.bpm, speed: () => state.speed, pitch: () => state.semitones,
  setSpeed: (v) => setSpeed(v), setPitch: (v) => setPitch(v), seek, play, pause, playing, toast,
  closeTrainer: () => {
    trainer.stop();
    $("trainer").classList.add("hidden");
    $("main").classList.remove("training");
    $("trainer-button").classList.remove("on");
  },
};

$("trainer-button").onclick = () => {
  const box = $("trainer");
  if (!box.classList.contains("hidden")) return app.closeTrainer();
  if (!trainer) trainer = new Trainer(box, app);
  box.classList.remove("hidden");
  $("main").classList.add("training");
  $("trainer-button").classList.add("on");
  trainer.open();
  if (!state.loop) toast("Select the part to practise on the waveform (or it uses the whole track).");
};

// ---------------------------------------------------------------------------------------------------------------
// Splitting and the mixer

const splitter = new Worker("js/split-worker.js", { type: "module" });
let splitterReady = false, splitterBytes = 0, bestReady = false, bestBytes = 0;
splitter.onmessage = (e) => {
  const m = e.data;
  if (m.type === "status") {
    if (m.model === "best") { bestReady = m.downloaded; bestBytes = m.bytes; return; }
    splitterReady = m.downloaded; splitterBytes = m.bytes;
    showSplitDialogState();
  } else if (m.type === "progress") {
    status(m.text, m.fraction);
  } else if (m.type === "done") {
    state.splitting = false;
    status("");
    if (state.splitFor !== state.trackId) { toast("A split finished for a track that's no longer open, so it was dropped."); return; }
    usePartsFromSplit(m.parts, m.from, m.to);
    toast("Split finished. The mixer is below.");
    if (state.afterSplit) { const next = state.afterSplit; state.afterSplit = null; next(); }
    if (state.trackId) library.saveParts(state.trackId, state.parts, m.from, m.to).then(showRecent)
      .catch((error) => toast("The split couldn't be kept for next time (" + (error.message || error) + ")."));
  } else if (m.type === "error") {
    state.splitting = false;
    state.afterSplit = null;
    status("");
    toast(m.text);
  }
};
splitter.postMessage({ type: "status" });
splitter.postMessage({ type: "status", model: "best" });

// Split Again at Best Quality (the desktop's htdemucs_ft): four networks, one per part, over the whole track
$("split-best").onclick = () => {
  if (!state.mono) return toast("Open a track first.");
  if (state.splitting) return toast("A split is already running.");
  const mb = Math.round((bestBytes || 336e6) / 1e6);
  const ask = bestReady
    ? "Split the whole track again at best quality? It takes about four times as long as the usual split, and gives drums, bass, other and vocals."
    : `Split the whole track again at best quality? This downloads Meta's four best-quality splitter files (${mb} MB, kept in this browser for next time), then takes about four times as long as the usual split. It gives drums, bass, other and vocals.`;
  if (!confirm(ask)) return;
  state.splitting = true;
  state.splitFor = state.trackId;
  if (!bestReady) { status("Starting the download…", 0); splitter.postMessage({ type: "download", model: "best" }); }
  const b = state.buffer;
  const left = b.getChannelData(0).slice(), right = (b.numberOfChannels > 1 ? b.getChannelData(1) : b.getChannelData(0)).slice();
  splitter.postMessage({ type: "split", left, right, from: 0, to: state.duration, model: "best" }, [left.buffer, right.buffer]);
};

function showSplitDialogState() {
  $("split-size").textContent = `${Math.round(splitterBytes / 1e6)} MB`;
  $("split-download").classList.toggle("hidden", splitterReady);
  $("split-ready").classList.toggle("hidden", !splitterReady);
  $("split-forget").classList.toggle("hidden", !splitterReady);
  $("split-go").textContent = splitterReady ? "Split" : "Download and split";
}

$("split-button").onclick = () => {
  if (state.splitting) return toast("A split is already running.");
  $("split-selection-choice").disabled = !state.loop;
  if (!state.loop) document.querySelector("input[name=split-what][value=whole]").checked = true;
  showSplitDialogState();
  $("split-dialog").showModal();
};
$("split-cancel").onclick = () => $("split-dialog").close();
$("split-forget").onclick = () => {
  if (confirm("Delete the downloaded splitter from this browser? You can download it again any time.")) {
    splitter.postMessage({ type: "forget" });
  }
};
$("split-go").onclick = async () => {
  $("split-dialog").close();
  const whole = document.querySelector("input[name=split-what]:checked").value === "whole" || !state.loop;
  const [from, to] = whole ? [0, state.duration] : state.loop;
  startSplit(from, to);
};
function startSplit(from, to) {
  state.splitting = true;
  state.splitFor = state.trackId;
  if (!splitterReady) {
    status("Starting the download…", 0);
    splitter.postMessage({ type: "download" });
  }
  const b = state.buffer;
  const left = b.getChannelData(0).slice(), right = (b.numberOfChannels > 1 ? b.getChannelData(1) : b.getChannelData(0)).slice();
  splitter.postMessage({ type: "split", left, right, from, to }, [left.buffer, right.buffer]);
}

function usePartsFromSplit(parts, from, to) {
  state.splitParts = null;   // a new split: Take Out the Lead Instruments starts from it
  const n = state.mono.length, a = Math.round(from * SAMPLE_RATE);
  const whole = from <= 0.01 && to >= state.duration - 0.01;
  // Loudness of each part, to fold the quiet ones into "other".
  const loud = {};
  for (const [name, data] of Object.entries(parts)) {
    let sum = 0;
    for (let i = 0; i < data.length; i += 16) sum += data[i] * data[i];
    loud[name] = Math.sqrt(sum / Math.max(1, data.length / 16));
  }
  const loudest = Math.max(...Object.values(loud));
  const full = {};
  for (const [name, data] of Object.entries(parts)) {
    const share = name === "drums" ? DRUMS_FOLD_SHARE : FOLD_SHARE;   // soft brushes still get their own strip
    const target = loud[name] < share * loudest && name !== "other" ? "other" : name;
    if (!full[target]) full[target] = new Float32Array(n);
    const dest = full[target];
    for (let i = 0; i < data.length && a + i < n; i++) dest[a + i] += data[i];
  }
  if (!whole) {
    // Outside the split stretch, "other" carries the untouched recording, so the whole track still plays.
    const b = a + parts.other.length, other = full.other;
    for (let i = 0; i < n; i++) if (i < a || i >= b) other[i] = state.mono[i];
  }
  installParts(full, from, to);
}

// Full-length parts (as split, or as kept from last time) into the engine and the mixer.
function installParts(full, from, to) {
  state.parts = full;
  state.splitRange = [from, to];
  state.gains = {}; state.mutes = {}; state.solos = {};
  for (const name of Object.keys(full)) state.gains[name] = 1;
  const transfer = {};
  for (const [name, data] of Object.entries(full)) transfer[name] = data.slice();
  engine.post({ type: "parts", parts: transfer }, Object.values(transfer).map((d) => d.buffer));
  buildMixer();
  applyMix();
  applyKept();
  if (state.microOn) { microParts(); pitchView.arrange(); askPitchLines(); }
  if (state.hipHop && !state.rapNotes && !state.afterSplit) hipHop();
  for (const id of ["keep-original", "export-stems"]) $(id).disabled = false;
}

const ORDER = ["vocals", "guitar", "piano", "other", "bass", "drums"];

function buildMixer() {
  const box = $("mixer");
  box.innerHTML = "";
  const info = document.createElement("div");
  info.className = "info";
  info.innerHTML = `<strong>Mixer</strong><span class="soft" id="mix-state"></span>`;
  const back = document.createElement("button");
  back.textContent = "Back to the original mix";
  back.onclick = () => {
    for (const name of Object.keys(state.parts)) { state.gains[name] = 1; state.mutes[name] = false; state.solos[name] = false; }
    buildMixer(); applyMix();
  };
  info.append(back);
  const names = Object.keys(state.parts).sort((x, y) => ORDER.indexOf(x) - ORDER.indexOf(y));
  for (const name of names) {
    const strip = document.createElement("div");
    strip.className = "strip";
    const fader = document.createElement("input");
    Object.assign(fader, { type: "range", min: 0, max: 150, step: 1, value: Math.round(state.gains[name] * 100), title: "Level" });
    fader.oninput = () => { state.gains[name] = fader.value / 100; applyMix(); };
    const ms = document.createElement("div");
    ms.className = "ms";
    const mute = document.createElement("button"), solo = document.createElement("button");
    mute.textContent = "M"; mute.className = "mute" + (state.mutes[name] ? " on" : ""); mute.title = "Mute";
    solo.textContent = "S"; solo.className = "solo" + (state.solos[name] ? " on" : ""); solo.title = "Solo";
    mute.onclick = () => { state.mutes[name] = !state.mutes[name]; mute.classList.toggle("on", state.mutes[name]); applyMix(); };
    solo.onclick = () => { state.solos[name] = !state.solos[name]; solo.classList.toggle("on", state.solos[name]); applyMix(); };
    ms.append(mute, solo);
    const label = document.createElement("div");
    label.className = "name"; label.textContent = name.startsWith("lead_") ? leadLabel(name) : name;
    strip.append(fader, ms, label);
    box.append(strip);
  }
  box.append(info);
  box.classList.remove("hidden");
  showBottom();
}

function applyMix() {
  if (!state.parts) return;
  const anySolo = Object.values(state.solos).some(Boolean);
  const gains = {};
  let plain = true;
  for (const name of Object.keys(state.parts)) {
    const through = anySolo ? !!state.solos[name] : !state.mutes[name];
    gains[name] = through ? state.gains[name] : 0;
    if (!through || Math.abs(state.gains[name] - 1) > 1e-3) plain = false;
  }
  // Every part on at full level plays the untouched recording, as the parts together sound a little strange.
  engine.post({ type: "mix", useParts: !plain, gains });
  const text = $("mix-state");
  if (text) text.textContent = plain ? "Playing the original recording. Turn a part down, mute or solo one to hear the parts." : "Playing the parts.";
}

// ---------------------------------------------------------------------------------------------------------------
// Little helpers

function status(text, fraction) {
  const bar = $("status");
  bar.innerHTML = "";
  if (!text) return;
  const span = document.createElement("span");
  span.textContent = text;
  bar.append(span);
  if (fraction != null) {
    const p = document.createElement("progress");
    p.max = 1; p.value = fraction;
    bar.append(p);
  }
}

let toastTimer = 0;
function toast(text) {
  const t = $("toast");
  t.textContent = text;
  t.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), 4000);
}

// ---------------------------------------------------------------------------------------------------------------
// Recent tracks (kept in this browser)

function megabytes(bytes) { return bytes >= 1e9 ? (bytes / 1e9).toFixed(1) + " GB" : Math.max(1, Math.round(bytes / 1e6)) + " MB"; }

async function showRecent() {
  let tracks = [];
  try { tracks = await library.list(); } catch (_) { /* storage not available (private window) */ }
  for (const box of [$("recent"), $("recent-list")]) {
    box.innerHTML = "";
    for (const t of tracks) {
      const row = document.createElement("div");
      row.className = "recent-row";
      const name = document.createElement("button");
      name.className = "recent-name";
      name.textContent = t.name;
      name.title = "Open " + t.name;
      name.onclick = async () => {
        $("recent-dialog").close();
        const file = await library.open(t.id);
        if (file) open(file); else toast("That track is no longer kept here.");
      };
      const info = document.createElement("span");
      info.className = "soft";
      info.textContent = megabytes(t.size + (t.partsBytes || 0)) + (t.partsBytes ? " · split" : "");
      const del = document.createElement("button");
      del.textContent = "×";
      del.title = "Forget this track (the file on your computer isn't touched)";
      del.onclick = async () => {
        if (!confirm("Forget " + t.name + " and its split in this browser? The file on your computer isn't touched.")) return;
        await library.forget(t.id);
        showRecent();
      };
      row.append(name, info, del);
      box.append(row);
    }
    if (!tracks.length && box === $("recent-list")) box.textContent = "No tracks kept yet.";
  }
  $("recent-head").classList.toggle("hidden", !tracks.length);
  const sub = $("recent-menu");
  sub.innerHTML = "";
  for (const t of tracks.slice(0, 15)) {
    const item = document.createElement("button");
    item.textContent = t.name;
    item.onclick = async () => { closeMenus(); const file = await library.open(t.id); if (file) open(file); else toast("That track is no longer kept here."); };
    sub.append(item);
  }
  if (!tracks.length) { const none = document.createElement("button"); none.textContent = "No recent files"; none.disabled = true; sub.append(none); }
  const project = $("project");
  for (const o of [...project.options]) if (o.id !== "title") o.remove();
  for (const t of tracks) if (t.id !== state.trackId) project.append(new Option(t.name, t.id));
  $("title").value = state.trackId || "";
  const use = await library.usage().catch(() => null);
  $("recent-usage").textContent = use ? `This browser is using ${megabytes(use.usage || 0)} for SlowDreamer.` : "";
}

$("recent-button").onclick = (e) => e.stopPropagation();
$("recent-close").onclick = () => $("recent-dialog").close();
showRecent();

// ---------------------------------------------------------------------------------------------------------------
// The notes (the desktop's notes panel), found by Basic Pitch in its own thread (notes-worker.js)

const notes = new NotesPanel($("score"), {
  seek: (t) => seek(t), setLoop: (l) => setLoop(l, true), loop: () => (state.loopOn ? state.loop : null),
  playhead: () => (state.mono ? Math.min(state.duration, engine.heard()) : 0), playing: () => playing(),
  duration: () => state.duration || 0,
});
let notesWorker = null;

// ---------------------------------------------------------------------------------------------------------------
// Microtonal mode (Advanced): the pitch line on a tall staff, one per split part (desktop pitch_view.py)

const pitchView = new PitchView($("micro-staves"), {
  onSeek: (t) => seek(t),
  barTimes: () => { const b = state.beat; if (!b || state.beatSet.removed) return []; return beatOnes().map((k) => b.beats[k]); },
  markers: () => state.markers.map((t) => [t, ""]),
});
var microReady = true;   // (var: setPitch may run before this line while the page starts)
let pitchWorker = null;
const MICRO_KEYS = ["micro-notes", "micro-write", "micro-speech", "micro-band", "micro-bars", "micro-seconds"];
function microSettings() {   // settings micro/* on the desktop: the same for every track
  let o = {};
  try { o = JSON.parse(localStorage.getItem("sd:micro") || "{}"); } catch (_) { /* none */ }
  $("micro-notes").checked = !!o.notes; $("micro-write").value = o.style || "stein"; $("micro-speech").checked = !!o.speech;
  $("micro-band").checked = !!o.band; $("micro-bars").value = o.bars || "beat"; $("micro-seconds").value = String(o.seconds || 5);
  microOptions(false);
}
function microOptions(keep = true) {
  const o = { notes: $("micro-notes").checked, style: $("micro-write").value, speech: $("micro-speech").checked,
              band: $("micro-band").checked, bars: $("micro-bars").value, seconds: Math.max(0.25, Number($("micro-seconds").value) || 5) };
  if (keep) localStorage.setItem("sd:micro", JSON.stringify(o));
  $("micro-seconds").classList.toggle("hidden", o.bars !== "seconds");
  $("micro-write").disabled = !o.notes; $("micro-speech").disabled = !o.notes;
  $("adv-speech").checked = o.notes && o.speech;
  pitchView.options({ showNotes: o.notes, style: o.style, speech: o.speech, band: o.band, barMode: o.bars, seconds: o.seconds,
                      clef: (state.notation || NOTATION_DEFAULTS).clef, transpose: state.semitones || 0 });
}
for (const id of MICRO_KEYS) $(id).onchange = () => microOptions();
microSettings();
$("micro-follow").onchange = () => { pitchView.follow = $("micro-follow").value; pitchView.arrange(); askPitchLines(); };

function showMicro(on) {
  state.microOn = on;
  $("adv-micro").checked = on;
  $("micro").classList.toggle("hidden", !on);
  $("score").parentElement.classList.toggle("micro-on", on);
  for (const id of ["view-piano", "view-staff"]) $(id).classList.toggle("lit", !on && notes.view === id.slice(5));
  if (on) { microParts(); pitchView.arrange(); askPitchLines(); }
  else notes.draw();
  save();
}

function microParts() {
  const names = state.parts ? Object.keys(state.parts).map((k) => [k, k[0].toUpperCase() + k.slice(1)]) : [];
  pitchView.setParts(names);
  const sel = $("micro-follow");
  sel.innerHTML = "";
  const add = (value, label) => { const o = document.createElement("option"); o.value = value; o.textContent = label; sel.append(o); };
  if (names.length) add("all", "Every part");
  add("whole", "Whole recording");
  for (const [k, label] of names) add(k, label);
  sel.value = pitchView.follow;
}

function askPitchLines() {
  if (!state.microOn || !state.mono) return;
  const wanted = pitchView.wanted().filter((k) => !state.pitchWanted.has(k));
  for (const key of wanted) {
    const samples = key === "whole" ? state.mono : state.parts && state.parts[key];
    if (!samples) continue;
    state.pitchWanted.add(key);
    if (!pitchWorker) {
      pitchWorker = new Worker("js/pitch-worker.js", { type: "module" });
      pitchWorker.onmessage = (e) => {
        const m = e.data, forKey = m.trackKey;
        if (m.type === "progress") status(`Following the pitch… ${Math.round(m.fraction * 100)}%`, m.fraction);
        else if (m.type === "done") {
          status("");
          if (forKey !== undefined && forKey !== state.key) return;
          state.pitchLines[m.key] = m.result;
          pitchView.setLine(m.key, m.result);
          $("micro-status").textContent = "";
        } else if (m.type === "error") { status(""); toast("Couldn't follow the pitch: " + m.text); }
      };
    }
    $("micro-status").textContent = "Following the pitch…";
    const copy = samples.slice();
    pitchWorker.postMessage({ type: "line", key, trackKey: state.key, samples: copy, rate: SAMPLE_RATE }, [copy.buffer]);
  }
}

$("advanced-button").onclick = (e) => {
  e.stopPropagation();
  for (const o of ["filters", "tuning", "notation"]) $(o + "-menu").classList.add("hidden");
  $("advanced-menu").classList.toggle("hidden");
};
$("advanced-menu").addEventListener("click", (e) => e.stopPropagation());
document.addEventListener("click", () => $("advanced-menu").classList.add("hidden"));
// ---------------------------------------------------------------------------------------------------------------
// Take Out the Lead Instruments (desktop leads_dialog.py and _take_out_leads): a backing track made by taking the
// soloists out, from the split's parts (split first if needed), in its own background thread (leads-worker.js).

function leadsAnswers() {
  let o = {};
  try { o = JSON.parse(localStorage.getItem("sd:leads:" + state.key) || "{}"); } catch (_) { /* none */ }
  return o;
}
$("leads-menu").onclick = () => {
  if (!state.mono) return toast("Open a track first.");
  if (state.leadsRunning) return toast("The lead instruments are already being taken out.");
  const o = leadsAnswers();
  document.querySelector(`input[name="leads-kind"][value="${o.kind === "horns" ? "horns" : "hotclub"}"]`).checked = true;
  for (const id of ["guitar", "violin", "piano"]) $("leads-" + id).value = o[id] || "";
  const horns = o.horns || [["Trumpet", ""], ["Tenor sax", ""]];
  for (let i = 0; i < 2; i++) { $(`leads-horn${i}`).value = (horns[i] || [i ? "(none)" : "Trumpet"])[0]; $(`leads-horn${i}-times`).value = (horns[i] || [])[1] || ""; }
  $("leads-problem").textContent = "";
  leadsKindShown();
  $("leads-dialog").showModal();
};
function leadsKindShown() {
  const horns = document.querySelector('input[name="leads-kind"]:checked').value === "horns";
  $("leads-hot").classList.toggle("hidden", horns);
  $("leads-horns").classList.toggle("hidden", !horns);
  $("leads-horn1-times").disabled = $("leads-horn1").value === "(none)";
}
for (const r of document.querySelectorAll('input[name="leads-kind"]')) r.onchange = leadsKindShown;
$("leads-horn1").onchange = leadsKindShown;
for (const b of document.querySelectorAll("#leads-dialog [data-add]")) {
  b.onclick = (e) => {
    e.preventDefault();
    const box = $(b.dataset.add);
    if (!state.loop) { $("leads-problem").textContent = "Select a solo on the waveform first (drag across it), then press Add the selection."; return; }
    let sections = [];
    try { sections = parseSections(box.value); } catch (_) { sections = []; }
    box.value = showSections([...sections, [state.loop[0], state.loop[1]]].sort((x, y) => x[0] - y[0]));
    $("leads-problem").textContent = "";
  };
}
$("leads-cancel").onclick = () => $("leads-dialog").close();
$("leads-go").onclick = () => {
  const kind = document.querySelector('input[name="leads-kind"]:checked').value;
  const sections = (id, what) => {
    let list;
    try { list = parseSections($(id).value); } catch (error) { throw new Error(`${what}: ${error.message}`); }
    if (!list.length) throw new Error(`Say where the ${what.toLowerCase()} plays its solo (at least 20 seconds in all works best).`);
    return list;
  };
  let answers;
  try {
    if (kind === "hotclub") answers = { guitar: sections("leads-guitar", "Lead guitar"), violin: sections("leads-violin", "Violin") };
    else {
      const horns = [];
      for (let i = 0; i < 2; i++) {
        const which = $(`leads-horn${i}`).value;
        if (which !== "(none)") horns.push([which, sections(`leads-horn${i}-times`, which)]);
      }
      answers = { piano: sections("leads-piano", "Piano"), horns };
    }
  } catch (error) { $("leads-problem").textContent = error.message; return; }
  localStorage.setItem("sd:leads:" + state.key, JSON.stringify({ kind, guitar: $("leads-guitar").value, violin: $("leads-violin").value,
    piano: $("leads-piano").value, horns: [0, 1].map((i) => [$(`leads-horn${i}`).value, $(`leads-horn${i}-times`).value]) }));
  $("leads-dialog").close();
  takeOutLeads(kind, answers);
};

function takeOutLeads(kind, answers) {
  const key = state.key;
  const own = state.parts && !Object.keys(state.parts).some((k) => k.startsWith("lead_")) ? state.parts : state.splitParts;
  if (!own) {
    if (state.splitting) return toast("A split is running: try again once it's done.");
    toast("Splitting the instruments first (standard quality)…");
    state.afterSplit = () => takeOutLeads(kind, answers);
    if (!splitterReady) { status("Starting the download…", 0); splitter.postMessage({ type: "download" }); }
    return startSplit(0, state.duration);
  }
  state.splitParts = own;   // kept, so Back to the split parts and a second run start from the split
  state.leadsRunning = true;
  status("Taking out the lead instruments… 0%", 0);
  const worker = new Worker("js/leads-worker.js", { type: "module" });
  const parts = {};
  for (const [name, data] of Object.entries(own)) parts[name] = data.slice();
  worker.onmessage = (e) => {
    const m = e.data;
    if (m.type === "progress") { if (state.key === key) status(`Taking out the lead instruments: ${m.label || ""} ${Math.round(m.fraction * 100)}%`, m.fraction); return; }
    worker.terminate();
    state.leadsRunning = false;
    if (state.key === key) status("");
    if (m.type === "error") return toast("Couldn't take out the lead instruments: " + m.message);
    if (state.key !== key) return toast("Taking out the leads finished for a track that's no longer open, so it was dropped.");
    const out = { ...m.parts };
    if (own.bass) out.lead_bass = own.bass;
    if (own.drums) out.lead_drums = own.drums;
    installParts(out, 0, state.duration);
    for (const name of Object.keys(out)) if (!BACKING_PARTS.has(name)) state.mutes[name] = true;   // the leads start muted
    buildMixer(); applyMix();
    $("mixer").classList.remove("hidden"); showBottom();
    toast(`The lead instruments are out (${Math.round(m.seconds / 60)} min). Unmute them in the mixer to hear them.`);
  };
  worker.postMessage({ id: 1, recipe: kind, parts, answers, length: state.mono.length }, Object.values(parts).map((p) => p.buffer));
}

// Hip hop mode (desktop _hip_hop): split the vocals from the beat, find the beat from the backing, follow the
// rapper's pitch, and give the score a note a syllable on the nearest semitone, in bars like any other part.
async function hipHop() {
  if (!state.hipHop || !state.mono) return;
  const key = state.key;
  if (!state.parts) {
    if (state.splitting) { state.afterSplit = hipHop; return toast("Hip hop: the vocals are split from the beat once the split running now is done."); }
    toast("Hip hop: splitting the vocals from the beat first…");
    state.afterSplit = hipHop;
    if (!splitterReady) { status("Starting the download…", 0); splitter.postMessage({ type: "download" }); }
    return startSplit(0, state.duration);
  }
  const vocals = state.parts.vocals;
  if (vocals && !state.backingBeat) {
    const backing = new Float32Array(state.mono.length);
    for (const [name, data] of Object.entries(state.parts)) if (name !== "vocals") for (let i = 0; i < data.length; i++) backing[i] += data[i];
    state.backingBeat = true;
    state.heard = null;
    toast("Hip hop: finding the beat from the backing track…");
    findBeat(false, backing);
  }
  const which = vocals ? "vocals" : "whole";
  if (!vocals) toast("Hip hop: no vocal part was split off, so the whole recording is followed.");
  const use = (result) => {
    if (state.key !== key || !state.hipHop) return;
    const midi = Float64Array.from(result.midi, (m) => (m == null ? NaN : m));
    const level = result.level || new Array(midi.length).fill(0);
    let events = syllableNotes(Array.from(midi, (_m, k) => k * result.hop), midi, level, { onsets: result.onsets });
    if (events.length) {
      const sorted = events.map((e) => e[2]).sort((a, b) => a - b);
      const mid = sorted.length % 2 ? sorted[(sorted.length - 1) / 2] : (sorted[sorted.length / 2 - 1] + sorted[sorted.length / 2]) / 2;
      events = events.filter((e) => e[2] >= mid - 12);   // far below the voice: what's left of the beat's bass
    }
    state.rapNotes = events.map((e) => [e[0], e[1], e[2], e[3] ?? 1, 1, 0, 0]);
    refreshNotes(); showChords(); showNotes(true);
    toast(`Hip hop: ${events.length} syllables written from the ${which === "vocals" ? "vocals" : "recording"}.`);
  };
  if (state.pitchLines[which]) return use(state.pitchLines[which]);
  if (state.rapFollowing === key + which) return;
  state.rapFollowing = key + which;
  status("Hip hop: following the voice…", 0);
  const worker = new Worker("js/pitch-worker.js", { type: "module" });
  worker.onmessage = (e) => {
    const m = e.data;
    if (m.type === "progress") { if (state.key === key) status(`Hip hop: following the voice ${Math.round(m.fraction * 100)}%`, m.fraction); return; }
    worker.terminate();
    state.rapFollowing = null;
    if (state.key === key) status("");
    if (m.type === "error") return toast("Hip hop: couldn't follow the voice (" + m.text + ").");
    if (state.key !== key) return;
    state.pitchLines[which] = m.result;
    use(m.result);
  };
  const copy = (vocals || state.mono).slice();
  worker.postMessage({ type: "line", key: which, samples: copy, rate: SAMPLE_RATE }, [copy.buffer]);
}
$("adv-hiphop").onchange = () => {
  if (!state.mono) { $("adv-hiphop").checked = false; return toast("Open a track first."); }
  state.hipHop = $("adv-hiphop").checked;
  save();
  if (state.hipHop) { if (state.microOn) showMicro(false); showNotes(true); hipHop(); }
  else { refreshNotes(); showChords(); }
};
$("adv-micro").onchange = () => { if (!state.mono) { $("adv-micro").checked = false; return toast("Open a track first."); } showNotes(true); showMicro($("adv-micro").checked); };
$("adv-speech").onchange = () => {
  if ($("adv-speech").checked) {
    $("micro-notes").checked = true; $("micro-speech").checked = true; microOptions();
    if (!state.microOn) { if (!state.mono) { $("adv-speech").checked = false; return toast("Open a track first."); } showNotes(true); showMicro(true); }
  } else { $("micro-speech").checked = false; microOptions(); }
};

// The notes and mixer sit together at the bottom, with the grip above them.
function showBottom() {
  const notesOn = !$("notes").classList.contains("hidden"), mixerOn = !$("mixer").classList.contains("hidden");
  $("bottom").classList.toggle("hidden", !notesOn && !mixerOn);
  $("bottom").classList.toggle("mixer-only", mixerOn && !notesOn);
  $("mixer-grip").classList.toggle("hidden", !notesOn && !mixerOn);
  $("mixer-switch").classList.toggle("on", mixerOn);
  $("view-piano").classList.toggle("lit", !state.microOn && notes.view === "piano");
  $("view-staff").classList.toggle("lit", !state.microOn && notes.view === "staff");
  if (state.microOn) pitchView.arrange(); else notes.draw();
}

function showNotes(on) {
  $("notes").classList.toggle("hidden", !on);
  showBottom();
}

async function findNotes() {
  if (!state.mono) return;
  if (state.notes) return showNotes(true);
  if (state.notesFor === state.key) return toast("The notes are still being found.");
  const key = state.key, id = state.trackId, used = finderKey();
  state.notesFor = key;
  status("Finding notes… 0% of track", 0);
  try {
    // the note finder hears at 22050 a second, one channel, as on the desktop
    const length = Math.ceil(state.buffer.duration * 22050);
    const off = new OfflineAudioContext(1, length, 22050);
    const source = off.createBufferSource();
    source.buffer = state.buffer; source.connect(off.destination); source.start();
    const samples = (await off.startRendering()).getChannelData(0);
    if (!notesWorker) notesWorker = new Worker("js/notes-worker.js", { type: "module" });
    const found = await new Promise((ok, bad) => {
      notesWorker.onmessage = (e) => {
        const m = e.data;
        if (m.type === "progress" && state.key === key) status(`Finding notes… ${Math.round(m.fraction * 100)}% of track`, m.fraction);
        else if (m.type === "done") ok(m.notes);
        else if (m.type === "error") bad(new Error(m.text));
      };
      // slow motion's speed follows the tempo, as the desktop's (a third from 220 BPM, a quarter from 300)
      const speed = listeningSpeed((state.beat && state.beat.bpm) || state.bpm || 0);
      notesWorker.postMessage({ type: "find", samples, finder: used, speed }, [samples.buffer]);
    });
    if (state.key !== key) return;   // another track was opened meanwhile
    if (id) library.saveNotes(notesStoreId(id, used), found).catch(() => {});
    if (used !== finderKey()) { state.notesFor = null; switchFinder(); return; }   // the finder was changed meanwhile
    state.notes = found;
    state.notesFinder = used;
    refreshNotes();
    measureNotes();
    showChords();
    status("");
    showNotes(true);
    toast(`Found ${found.length} notes.`);
  } catch (error) {
    if (state.key === key) { status(""); toast("Couldn't find the notes: " + (error.message || error)); }
    state.notesFor = null;
  }
}

$("notes-menu").onclick = () => {
  if (!state.mono) return;
  if (!state.notes) return findNotes();
  showNotes($("notes").classList.contains("hidden"));
};
$("notes-hide").onclick = () => showNotes(false);
$("view-piano").onclick = () => { if (state.microOn) showMicro(false); notes.setView("piano"); showBottom(); };
$("view-staff").onclick = () => { if (state.microOn) showMicro(false); notes.setView("staff"); showBottom(); };
$("score-zoom-out").onclick = () => notes.zoom(1 / 1.4);
$("score-zoom-in").onclick = () => notes.zoom(1.4);
$("mixer-switch").onclick = () => {
  if (!state.parts) return $("split-button").click();
  $("mixer").classList.toggle("hidden");
  showBottom();
};
$("analyze-button").onclick = () => {
  $("analyze-notes").checked = !state.notes;
  $("analyze-beat").checked = !state.beat;
  $("analyze-split").checked = false;
  $("analyze-dialog").showModal();
};
$("analyze-cancel").onclick = () => $("analyze-dialog").close();
$("analyze-go").onclick = () => {
  $("analyze-dialog").close();
  if ($("analyze-beat").checked) findBeat();
  if ($("analyze-notes").checked) findNotes();
  if ($("analyze-split").checked) $("split-button").click();
  if ($("analyze-drums").checked) findDrumsNow();
};

// The scroll bar under the staff, as the desktop's: while paused, drag through the score.
function paintScoreScroll() {
  const bar = $("score-scroll"), handle = bar.firstElementChild, d = state.duration || 1;
  const shown = Math.min(d, notes.shown() || d);
  const width = bar.clientWidth, w = Math.max(30, width * shown / d);
  handle.style.width = w + "px";
  handle.style.left = Math.max(0, Math.min(width - w, (notes.viewTime - shown / 2) / d * width)) + "px";
}
(() => {
  const bar = $("score-scroll");
  let dragging = false;
  const to = (e) => {
    const r = bar.getBoundingClientRect();
    notes.scrollTo(((e.clientX - r.left) / r.width) * (state.duration || 0));
    paintScoreScroll();
  };
  bar.addEventListener("pointerdown", (e) => { if (playing() || !state.mono) return; dragging = true; bar.setPointerCapture(e.pointerId); to(e); });
  bar.addEventListener("pointermove", (e) => { if (dragging) to(e); });
  bar.addEventListener("pointerup", () => { dragging = false; });
})();


// ---------------------------------------------------------------------------------------------------------------
// The beat (the desktop's Beat button and window): found in its own thread (beat-worker.js) by the desktop's
// network and follower; the player can halve or double it, change the time signature, tap the tempo or beat 1,
// set beat 1 on the waveform (right-click), and hear it (Play the beat).

let beatWorker = null, beatQueue = Promise.resolve();
function beatJob(message, transfer, progress) {
  if (!beatWorker) beatWorker = new Worker("js/beat-worker.js", { type: "module" });
  const job = () => new Promise((ok, bad) => {
    beatWorker.onmessage = (e) => {
      const m = e.data;
      if (m.type === "progress") { if (progress) progress(m.fraction); }
      else if (m.type === "error") bad(new Error(m.text));
      else ok(m);
    };
    beatWorker.postMessage(message, transfer || []);
  });
  const run = beatQueue.then(job, job);
  beatQueue = run.catch(() => {});
  return run;
}

// The track at `rate` a second, one channel (as the desktop's networks hear it)
async function resampled(rate, samples = null) {
  // the track (or one mono array at SAMPLE_RATE, e.g. the backing without the vocals) at another rate
  let buffer = state.buffer;
  if (samples) { buffer = new AudioBuffer({ length: samples.length, numberOfChannels: 1, sampleRate: SAMPLE_RATE }); buffer.copyToChannel(samples, 0); }
  const off = new OfflineAudioContext(1, Math.ceil(buffer.duration * rate), rate);
  const source = off.createBufferSource();
  source.buffer = buffer; source.connect(off.destination); source.start();
  return (await off.startRendering()).getChannelData(0);
}

const beatDefaults = () => ({ meter: "4/4", scale: 1, anchors: [], fixed: [], marks: [], tapMarks: [], playBeat: false, removed: false });
function meter() { return METERS.find((m) => m[0] === state.beatSet.meter) || METERS[2]; }

async function findBeat(again, backing = null) {
  // backing: Hip hop mode finds the beat from every part but the vocals (desktop beat_source "backing")
  if (!state.mono) return;
  const key = state.key, id = state.trackId && (backing ? state.trackId + "|backing" : state.trackId);
  if (state.beatFinding === key) return;
  state.beatFinding = key;
  state.beatSet.removed = false;
  try {
    if (again) { state.heard = null; Object.assign(state.beatSet, { scale: 1, anchors: [], fixed: [], marks: [] }); }
    if (!state.heard && !again && id) {
      const kept = await library.loadHeard(id).catch(() => null);
      if (kept && state.key === key) state.heard = { beat: kept.beat, down: kept.down };
    }
    if (!state.heard) {
      status("Finding the beat… 0%", 0);
      const samples = await resampled(22050, backing);
      const m = await beatJob({ type: "listen", samples }, [samples.buffer],
        (f) => { if (state.key === key) status(`Finding the beat… ${Math.round(f * 100)}%`, f); });
      if (state.key !== key) return;
      state.heard = { beat: m.beat, down: m.down };
      if (id) library.saveHeard(id, m.beat, m.down).catch(() => {});
    }
    await followBeat();
  } catch (error) {
    if (state.key === key) toast("Couldn't find the beat: " + (error.message || error));
  } finally {
    if (state.beatFinding === key) state.beatFinding = null;
    if (state.key === key) status("");
  }
}

// The beat again from what was heard, with the player's corrections: quick (no listening).
async function followBeat() {
  const key = state.key, s = state.beatSet;
  if (!state.heard) return;
  const [, perBar] = meter();
  const m = await beatJob({ type: "track", beat: state.heard.beat, down: state.heard.down, perBar,
    anchors: s.anchors, fixed: s.fixed });
  if (state.key !== key) return;
  let result = m.result;
  if (!result.beats.length && s.anchors.length >= 2) {
    result = { beats: evenBeats(s.anchors, state.duration), downbeat: 0, restarts: [], unsure: [] };
    result.bpm = result.beats.length > 1 ? 60 / (result.beats[1] - result.beats[0]) : 0;
  }
  state.beat = scaleResult(result, s.scale, s.marks);
  applyBeat();
}

function beatOnes() {
  const b = state.beat;
  if (!b || !b.beats.length) return [];
  const [, perBar] = meter();
  return barIndexes(b.beats, perBar, b.downbeat, b.restarts, state.beatSet.marks);
}

// Everything that shows or uses the beat
function applyBeat() {
  const b = state.beat && !state.beatSet.removed ? state.beat : null;
  const [, perBar] = meter();
  const ones = b ? beatOnes() : [];
  waveform.setBeats(b ? b.beats : [], ones, b ? b.unsure : [], perBar);
  waveform.setTapMarks(state.beatSet.tapMarks);
  if (b && b.beats.length > 1) state.bpm = b.bpm;
  else if (state.beatSet.removed) state.bpm = 0;
  $("snap").disabled = !b;
  waveform.snapping = !!b && $("snap").checked;
  const set = new Set(ones);
  engine.post(b && state.beatSet.playBeat ? { type: "clicks", times: b.beats, accents: b.beats.map((_, k) => (set.has(k) ? 1 : 0)) } : { type: "clicks", times: null });
  notes.setBeats(b ? b.beats : [], ones, meter()[1], !!meter()[2]);
  showChords();
  showBpm();
  showBeatWindow();
  save();
}

function showBeatWindow() {
  const b = state.beat && !state.beatSet.removed ? state.beat : null;
  $("beat-bpm").textContent = state.beatFinding === state.key ? "Finding the beat…"
    : b ? `${(b.bpm || 0).toFixed(1)} BPM at normal speed` : "No beat yet";
  $("beat-meter").value = state.beatSet.meter;
  $("beat-play").checked = !!state.beatSet.playBeat;
  for (const id of ["beat-half", "beat-double", "beat-tap-down", "beat-remove"]) $(id).disabled = !b;
}

for (const [label] of METERS) $("beat-meter").append(new Option(label, label));

function openBeatWindow() {
  if (!state.mono) return;
  if (!state.beat && !state.beatFinding) findBeat();
  showBeatWindow();
  $("beat-dialog").showModal();
}
$("beat-button").onclick = openBeatWindow;
$("beat-menu").onclick = openBeatWindow;
$("beat-done").onclick = () => $("beat-dialog").close();
$("beat-half").onclick = () => { state.beatSet.scale = Math.max(0.25, state.beatSet.scale / 2); followBeat(); };
$("beat-double").onclick = () => { state.beatSet.scale = Math.min(4, state.beatSet.scale * 2); followBeat(); };
$("beat-meter").onchange = () => { state.beatSet.meter = $("beat-meter").value; followBeat(); };
$("beat-play").onchange = () => { state.beatSet.playBeat = $("beat-play").checked; applyBeat(); };
$("beat-again").onclick = () => { findBeat(true); showBeatWindow(); };
$("beat-remove").onclick = () => {
  state.beatSet = { ...beatDefaults(), removed: true, tapMarks: state.beatSet.tapMarks };
  state.beat = null; state.bpm = 0;
  applyBeat();
};
$("snap").onchange = () => { waveform.snapping = $("snap").checked && !!state.beat; waveform.draw(); };

// Tapping: the tempo (taps become the beat there, followed both ways) or beat 1 (the bar position most taps agree on).
let tapping = null;
function startTapping(kind) {
  tapping = { kind, taps: [] };
  $("beat-tap-title").textContent = kind === "tempo" ? "Tap the tempo" : "Tap the downbeat";
  $("beat-tap-help").textContent = kind === "tempo"
    ? "Play the music and tap along with the beat (the button, or any key), where it's clear."
    : "Play the music and tap on beat 1 of each bar (the button, or any key), for as many bars as you like.";
  $("beat-tap-result").textContent = "";
  $("beat-tap-use").disabled = true;
  $("beat-tap-play").textContent = playing() ? "Pause" : "Play";
  $("beat-tap-dialog").showModal();
}
function tapNow() {
  if (!tapping) return;
  if (!playing()) { $("beat-tap-result").textContent = "Play the music first, then tap along."; return; }
  const t = engine.heard() - (tapping.kind === "down" ? 0.05 : 0);   // a little reaction time on beat 1, as the desktop
  tapping.taps.push(t);
  const n = tapping.taps.length, need = tapping.kind === "tempo" ? 4 : 1;
  $("beat-tap-use").disabled = n < need;
  $("beat-tap-result").textContent = n < need ? `Tap ${need - n} more` : `${n} taps. Keep going, or Use my taps.`;
  if (tapping.kind === "down" && state.beat) {
    // the bar lines move with each tap
    const [, perBar] = meter();
    const place = downbeatFromTaps(state.beat.beats, perBar, tapping.taps);
    const k = nearestIndex(state.beat.beats, t);
    const at = k - ((((k - place) % perBar) + perBar) % perBar);
    const saved = state.beatSet.marks;
    state.beatSet.marks = at >= 0 ? [state.beat.beats[at]] : saved;
    waveform.setBeats(state.beat.beats, beatOnes(), state.beat.unsure, perBar);
    state.beatSet.marks = saved;
    tapping.at = at;
  }
}
$("beat-tap-big").onclick = tapNow;
$("beat-tap-dialog").addEventListener("keydown", (e) => {
  if (e.target.tagName === "BUTTON" && (e.key === "Enter" || e.key === " ")) return;
  e.preventDefault(); tapNow();
});
$("beat-tap-play").onclick = () => { if (playing()) pause(); else play(); $("beat-tap-play").textContent = playing() ? "Pause" : "Play"; };
$("beat-tap-cancel").onclick = () => { $("beat-tap-dialog").close(); tapping = null; applyBeat(); };
$("beat-tap-use").onclick = () => {
  const t = tapping;
  $("beat-tap-dialog").close();
  tapping = null;
  if (!t) return;
  if (t.kind === "tempo") {
    state.beatSet.removed = false;
    state.beatSet.anchors = [...state.beatSet.anchors.filter((a) => a < t.taps[0] - 4 || a > t.taps[t.taps.length - 1] + 4), ...t.taps].sort((a, b) => a - b);
    state.beatSet.scale = 1;
    if (state.heard) followBeat(); else findBeat();
  } else if (state.beat && t.at != null && t.at >= 0) {
    state.beatSet.marks = [state.beat.beats[t.at]];
    applyBeat();
  }
};
$("beat-tap-tempo").onclick = () => { $("beat-dialog").close(); startTapping("tempo"); };
$("beat-tap-down").onclick = () => { $("beat-dialog").close(); startTapping("down"); };

// B: a beat mark of the player's own (white ticks), not used by the beat finder
function addBeatMark() {
  if (!state.mono) return;
  const t = playing() ? engine.heard() : engine.heard();
  state.beatSet.tapMarks = [...state.beatSet.tapMarks, t].sort((a, b) => a - b);
  waveform.setTapMarks(state.beatSet.tapMarks);
  save();
}
$("beat-mark").onclick = addBeatMark;
$("clear-marks").onclick = () => { state.beatSet.tapMarks = []; waveform.setTapMarks([]); save(); };

// The waveform's right-click menu
function contextMenu(x, y, items) {
  const box = $("context-menu");
  box.innerHTML = "";
  for (const item of items) {
    if (!item) { box.append(document.createElement("hr")); continue; }
    const b = document.createElement("button");
    b.textContent = item[0];
    b.disabled = !item[1];
    b.onclick = () => { box.classList.add("hidden"); item[1](); };
    box.append(b);
  }
  box.classList.remove("hidden");
  const r = box.getBoundingClientRect();
  box.style.left = Math.min(x, innerWidth - r.width - 4) + "px";
  box.style.top = Math.min(y, innerHeight - r.height - 4) + "px";
}
document.addEventListener("pointerdown", (e) => { if (!e.target.closest("#context-menu")) $("context-menu").classList.add("hidden"); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("context-menu").classList.add("hidden"); });

function waveformMenu(t, x, y) {
  const b = state.beat && !state.beatSet.removed ? state.beat : null;
  const k = b ? nearestIndex(b.beats, t) : -1;
  const mark = state.beatSet.marks.findIndex((m) => b && nearestIndex(b.beats, m) === k);
  contextMenu(x, y, [
    ["Set downbeat here", b ? () => {
      state.beatSet.marks = [...state.beatSet.marks.filter((m) => nearestIndex(b.beats, m) !== k), b.beats[k]].sort((p, q) => p - q);
      applyBeat();
    } : null],
    ["Remove the beat 1 set here", mark >= 0 ? () => { state.beatSet.marks.splice(mark, 1); applyBeat(); } : null],
    ["Tap the tempo here…", () => { seek(t); startTapping("tempo"); }],
    ["Find the beat", !b ? () => findBeat() : null],
    null,
    ["Add Section Marker here", () => {
      if (state.markers.some((m) => Math.abs(m - t) < 0.2)) return;
      state.markers = [...state.markers, t].sort((p, q) => p - q); waveform.setMarkers(state.markers); save();
    }],
    ["Add Beat Mark here", () => { state.beatSet.tapMarks = [...state.beatSet.tapMarks, t].sort((p, q) => p - q); waveform.setTapMarks(state.beatSet.tapMarks); save(); }],
    ["Clear Loop", state.loop ? () => setLoop(null, true) : null],
  ]);
}
waveform.hooks.menu = waveformMenu;

// Count in (the desktop's 1 or 2 bars before the music; the first of two in half time)
function countIn() {
  if (!$("count-in").checked || !state.beat || state.beatSet.removed) return false;
  const [, perBar] = meter();
  let from = engine.heard();
  if (state.loop && state.loopOn && (from < state.loop[0] || from >= state.loop[1] - 0.02)) from = state.loop[0];
  const plan = countInPlan(state.beat.beats, beatOnes(), perBar, from, +$("count-bars").value, state.speed);
  if (!plan || plan.lead <= 0) return false;
  seek(from);
  engine.post({ type: "countIn", lead: plan.lead, clicks: plan.clicks });
  return true;
}
$("count-in").onchange = () => { localStorage.setItem("sd:count-in", $("count-in").checked ? $("count-bars").value : "0"); };
$("count-bars").onchange = $("count-in").onchange;
{
  const kept = localStorage.getItem("sd:count-in");
  if (kept && kept !== "0") { $("count-in").checked = true; $("count-bars").value = kept; }
}


// ---------------------------------------------------------------------------------------------------------------
// Trim (Trim → Commit Trim → Untrim, as the desktop): choose the part to keep; once committed only it shows and plays.

function trimButton() {
  if (!state.mono) return;
  if (state.trim) {                      // Untrim
    state.trim = null;
    applyTrim();
    toast("The whole track is back.");
  } else if (!state.trimMode) {          // Trim
    state.trimMode = true;
    waveform.setTrimming(true);
    toast("Drag across the waveform to choose the part to keep, then Commit Trim.");
  } else commitTrim();                   // Done
  showTrim();
}

function commitTrim() {
  if (!state.loop) return toast("Drag across the waveform to choose the part to keep first.");
  state.trim = [...state.loop];
  state.trimMode = false;
  setLoop(null, true);
  applyTrim();
  seek(state.trim[0]);
}

function applyTrim() {
  state.trimMode = false;
  waveform.setTrimming(false);
  waveform.setRange(state.trim);
  engine.post(state.trim ? { type: "range", start: state.trim[0], end: state.trim[1] } : { type: "range", start: null });
  if (state.trim) { const t = engine.heard(); if (t < state.trim[0] || t > state.trim[1]) seek(state.trim[0]); }
  showTrim();
  save();
}

function showTrim() {
  $("trim-button").classList.toggle("hidden", !state.trimMode && !state.trim);
  $("trim-button").textContent = state.trim ? "Untrim" : "Commit Trim";
  $("trim-button").disabled = state.trimMode && !state.loop;
}
$("trim-menu").onclick = trimButton;
$("trim-button").onclick = trimButton;

// ---------------------------------------------------------------------------------------------------------------
// Export (File > Export): the selection or the trimmed part, once or looped, at the speed and pitch playing now.

let exportJob = null;
function exportDialog(kind, looped) {
  if (!state.mono) return toast("Open a song or video first.");
  let from, to, what;
  if (kind === "selection") {
    // Nothing selected: offer everything that plays, as on the desktop (owner, 30 Dec 2026)
    if (!state.loop) {
      if (confirm(`Nothing is selected. Export ${state.trim ? "the trimmed part" : "the whole track"}?`)) exportDialog("trim", looped);
      return;
    }
    [from, to] = state.loop; what = "selection";
  } else if (kind === "whole") {
    [from, to] = [0, state.duration]; what = "full";
  } else {
    [from, to] = state.trim || [0, state.duration]; what = state.trim ? "trimmed" : "full";
  }
  exportJob = { from, to, what, looped };
  $("export-what").textContent = `Export ${formatTime(from)} – ${formatTime(to)}`;
  $("export-times-row").classList.toggle("hidden", !looped);
  const cents = state.semitones + state.cents / 100;
  $("export-current-text").textContent = `Use current speed and pitch (${Math.round(state.speed * 100)}%, ${cents >= 0 ? "+" : ""}${cents.toFixed(2)} st)`;
  $("export-mix-row").classList.toggle("hidden", !mixForExport());
  $("export-progress").textContent = "";
  $("export-go").disabled = false;
  $("export-dialog").showModal();
}

// The mixer's levels, or null while the recording plays as it is
function mixForExport() {
  if (!state.parts) return null;
  const anySolo = Object.values(state.solos).some(Boolean);
  const gains = {};
  let plain = true;
  for (const name of Object.keys(state.parts)) {
    const through = anySolo ? !!state.solos[name] : !state.mutes[name];
    gains[name] = through ? state.gains[name] : 0;
    if (!through || Math.abs(state.gains[name] - 1) > 1e-3) plain = false;
  }
  return plain ? null : gains;
}

$("export-cancel").onclick = () => $("export-dialog").close();
$("export-go").onclick = () => {
  const job = exportJob;
  if (!job) return;
  const loops = job.looped ? Math.max(2, Math.round(+$("export-times").value || 4)) : 1;
  const current = $("export-current").checked;
  const gains = $("export-mix").checked ? mixForExport() : null;
  const tracks = gains ? Object.fromEntries(Object.keys(gains).map((k) => [k, state.parts[k]])) : { original: state.mono };
  const base = state.name.replace(/\.[^.]+$/, "");
  const name = `${base} ${job.what}${loops > 1 ? " x" + loops : ""}.wav`;
  $("export-go").disabled = true;
  $("export-progress").textContent = "Exporting… 0%";
  const worker = new Worker("js/export-worker.js", { type: "module" });
  worker.onmessage = (e) => {
    const m = e.data;
    if (m.type === "progress") $("export-progress").textContent = `Exporting… ${Math.round(m.fraction * 100)}%`;
    else {
      worker.terminate();
      $("export-dialog").close();
      if (m.type === "done") { download(m.blob, name); toast(`Saved "${name}" to your Downloads folder.`); }
      else toast("The export didn't work: " + m.text);
    }
  };
  worker.postMessage({ tracks, gains, rate: SAMPLE_RATE, from: job.from, to: job.to, loops,
    speed: current ? state.speed : 1, semitones: current ? state.semitones + state.cents / 100 : 0 });
};
$("export-whole").onclick = () => exportDialog("whole", false);
$("export-sel").onclick = () => exportDialog("selection", false);
$("export-sel-loop").onclick = () => exportDialog("selection", true);
$("export-trim").onclick = () => exportDialog("trim", false);
$("export-trim-loop").onclick = () => exportDialog("trim", true);
for (const id of ["export-button", "favorites-button"]) $(id).onclick = (e) => e.stopPropagation();

// ---------------------------------------------------------------------------------------------------------------
// Save, Close Window, Exit, Favorites, Settings

$("save-menu").onclick = () => { save(); toast(state.mono ? "Saved. (Everything is also saved as you go.)" : "Nothing open to save."); };
function closeWindow() {
  // the desktop's last window closes its song and stays open, empty
  if (!state.mono) { window.close(); return; }
  pause();
  if (trainer && trainer.running) trainer.stop();
  location.reload();
}
$("close-window").onclick = closeWindow;
$("exit-menu").onclick = () => { window.close(); toast("The browser only lets a page close tabs it opened itself: close this tab to leave."); };

function favorites() { try { return JSON.parse(localStorage.getItem("sd:favorites") || "[]"); } catch (_) { return []; } }
function showFavorites() {
  const box = $("favorites-menu");
  box.innerHTML = "";
  const add = document.createElement("button");
  add.textContent = "Add Current Song to Favorites";
  add.disabled = !state.trackId || favorites().some((f) => f.id === state.trackId);
  add.onclick = () => {
    localStorage.setItem("sd:favorites", JSON.stringify([...favorites(), { id: state.trackId, name: state.name }]));
    closeMenus(); showFavorites(); toast("Added to Favorites.");
  };
  box.append(add, document.createElement("hr"));
  const list = favorites();
  if (!list.length) { const none = document.createElement("button"); none.textContent = "No saved favorites"; none.disabled = true; box.append(none); }
  for (const f of list) {
    const item = document.createElement("button");
    item.textContent = f.name;
    item.onclick = async () => { closeMenus(); const file = await library.open(f.id); if (file) open(file); else toast("That track is no longer kept in this browser."); };
    box.append(item);
  }
  if (list.length) {
    box.append(document.createElement("hr"));
    for (const f of list) {
      const rm = document.createElement("button");
      rm.textContent = "Remove " + f.name;
      rm.onclick = () => { localStorage.setItem("sd:favorites", JSON.stringify(favorites().filter((g) => g.id !== f.id))); closeMenus(); showFavorites(); };
      box.append(rm);
    }
  }
}
$("favorites-button").addEventListener("pointerenter", showFavorites);
showFavorites();

const settings = {
  get prepare() { return localStorage.getItem("sd:prepare-notes") === "1"; },
  get beatHalf() { return localStorage.getItem("sd:beat-half-speed") !== "0"; },
  get delay() { return Math.max(0, Math.min(500, Number(localStorage.getItem("sd:speaker-delay")) || 0)); },
};
$("settings-menu").onclick = async () => {
  $("set-prepare").checked = settings.prepare;
  $("set-beat-half").checked = settings.beatHalf;
  $("set-delay").value = settings.delay;
  const use = await library.usage().catch(() => null);
  $("set-storage").textContent = use ? `Kept in this browser for SlowDreamer: ${megabytes(use.usage || 0)}.` : "";
  $("settings-dialog").showModal();
};
$("set-prepare").onchange = () => localStorage.setItem("sd:prepare-notes", $("set-prepare").checked ? "1" : "0");
$("set-beat-half").onchange = () => localStorage.setItem("sd:beat-half-speed", $("set-beat-half").checked ? "1" : "0");
$("set-delay").onchange = () => { localStorage.setItem("sd:speaker-delay", String(Math.max(0, Math.min(500, +$("set-delay").value || 0)))); engine.extra = settings.delay / 1000; };
$("set-storage-open").onclick = () => { $("settings-dialog").close(); $("storage-menu").click(); };
$("settings-close").onclick = () => $("settings-dialog").close();


// ---------------------------------------------------------------------------------------------------------------
// The Metronome window (the desktop's, from the owner's Songtronome): starts at the track's tempo as it plays now

let metronome = null;
$("metronome-button").disabled = false;
$("metronome-button").onclick = async () => {
  await engine.start();
  if (!metronome) metronome = new Metronome($("metronome-dialog"), { audioContext: () => engine.ctx });
  if (!metronome.running && state.beat && !state.beatSet.removed) {
    const [, perBar, compound] = meter();
    metronome.follow(state.bpm * state.speed, perBar, compound);
  }
  metronome.open();
};

// ---------------------------------------------------------------------------------------------------------------
// More from the Splits menu: the percussive split, keeping the original in a stretch, saving the parts

$("split-perc").onclick = async () => {
  if (!state.mono || state.splitting) return toast(state.splitting ? "A split is already running." : "Open a song or video first.");
  state.splitting = true;
  const key = state.key;
  status("Splitting percussive sounds… 0%", 0);
  const worker = new Worker("js/percussive-worker.js", { type: "module" });
  worker.onmessage = (e) => {
    const m = e.data;
    if (m.type === "progress") { if (state.key === key) status(`Splitting percussive sounds… ${Math.round(m.fraction * 100)}%`, m.fraction); return; }
    worker.terminate();
    state.splitting = false;
    status("");
    if (m.type === "error") return toast("The split didn't work: " + m.text);
    if (state.key !== key) return;
    installParts(m.parts, 0, state.duration);
    toast("Split into percussive sounds and melody. The mixer is below.");
  };
  const samples = state.mono.slice();
  worker.postMessage({ samples }, [samples.buffer]);
};

function applyKept() {
  const spans = state.parts ? state.kept || [] : [];
  engine.post({ type: "kept", spans });
  waveform.setKept(spans);
  $("clear-kept").disabled = !spans.length;
}
$("keep-original").onclick = () => {
  if (!state.parts) return toast("Split the instruments first.");
  if (!state.loop) return toast("Drag across the waveform to select the stretch first.");
  // merged with any it overlaps
  const all = [...(state.kept || []), [...state.loop]].sort((a, b) => a[0] - b[0]);
  const merged = [];
  for (const s of all) {
    const last = merged[merged.length - 1];
    if (last && s[0] <= last[1]) last[1] = Math.max(last[1], s[1]); else merged.push([...s]);
  }
  state.kept = merged;
  applyKept(); save();
  toast("The original recording plays in that stretch.");
};
$("clear-kept").onclick = () => { state.kept = []; applyKept(); save(); };

$("export-stems").onclick = () => {
  if (!state.parts) return toast("Split the instruments first.");
  const base = state.name.replace(/\.[^.]+$/, "");
  for (const [name, data] of Object.entries(state.parts)) download(wav(data, SAMPLE_RATE), `${base} - ${name}.wav`);
  toast("Saving each part as a WAV file to your Downloads folder (the browser may ask once to allow several downloads).");
};


// ---------------------------------------------------------------------------------------------------------------
// Chord symbols and iReal Pro charts (the desktop's chords.py, ireal.py, ireal_library.py)

function barTimes() {
  const b = state.beat;
  return b && !state.beatSet.removed ? beatOnes().map((k) => b.beats[k]) : [];
}

// Found chords and the chart's, on the staff (each with its own tick)
let chordTimer = 0;
function showChords() {
  clearTimeout(chordTimer);
  chordTimer = setTimeout(() => {
    const b = state.beat, ones = b && !state.beatSet.removed ? beatOnes() : [];
    const found = state.notes && ones.length && !(state.hipHop && state.rapNotes) ? findChords(shownNotes(), b.beats, ones, 0) : [];
    state.foundChords = found;
    let chart = [];
    if (state.ireal && ones.length) {
      const song = songsIn("irealb://" + state.ireal.raw)[0];
      if (song) chart = place(song.chorus(), barTimes(), state.ireal.first, state.ireal.semitones);
    }
    notes.setChords($("chords-found").checked ? found : [], $("chords-ireal").checked ? chart : []);
  }, 200);
}
$("chords-found").onchange = showChords;

// Quantize (off by default, as the desktop): the smallest note, shown only with Quantize on
// Notation options (the desktop's Staff options menu): written octave, clefs, key signature, bar lines, stems;
// kept per track
function showNotation() {
  const o = state.notation || NOTATION_DEFAULTS;
  $("nt-written").value = String(o.written); $("nt-clef").value = o.clef; $("nt-key").value = String(o.key);
  $("nt-bars").checked = o.barLines; $("nt-stems").checked = o.noStems;
  notes.setNotation(o);
}
function notationChanged() {
  state.notation = { written: Number($("nt-written").value), clef: $("nt-clef").value, key: Number($("nt-key").value),
                     barLines: $("nt-bars").checked, noStems: $("nt-stems").checked };
  notes.setNotation(state.notation);
  if (state.microOn) microOptions(false);
  save();
}
for (const id of ["nt-written", "nt-clef", "nt-key", "nt-bars", "nt-stems"]) $(id).onchange = notationChanged;
$("notation-button").onclick = (e) => { e.stopPropagation(); for (const o of ["filters", "tuning"]) $(o + "-menu").classList.add("hidden"); $("notation-menu").classList.toggle("hidden"); };
$("notation-menu").addEventListener("click", (e) => e.stopPropagation());
document.addEventListener("click", () => $("notation-menu").classList.add("hidden"));
showNotation();

// ---------------------------------------------------------------------------------------------------------------
// Filters and Tuning (the desktop's menus, filters.js = its filter code exactly): the score, chords and exports
// show the found notes through them; the found notes themselves are kept as they are.

let filtered = null;
function filterResult() {
  if (!state.notes) return null;
  const o = state.filters || FILTER_DEFAULTS, sig = JSON.stringify(o);
  if (!filtered || filtered.notes !== state.notes || filtered.sig !== sig) filtered = { notes: state.notes, sig, result: applyFilters(state.notes, o) };
  return filtered.result;
}
function shownNotes() {
  if (state.hipHop && state.rapNotes) return state.rapNotes;   // Hip hop: the score is the rap's; the found notes are kept
  const r = filterResult(); return r ? r.notes : null;
}
function refreshNotes() {
  notes.setPitchMarks(state.filters || FILTER_DEFAULTS);
  notes.setNotes(shownNotes() || []);
  showTuningText();
}
// How far each note is from its pitch (the desktop measures it as it finds notes): measured once, in steps so the
// page keeps playing, and saved with the notes. Loudness and speech stay unknown (counted as loud, not speech).
async function measureNotes() {
  const list = state.notes, key = state.key, id = state.trackId;
  const speechToo = () => { if ((state.filters || FILTER_DEFAULTS).speech) measureSpeech(); };
  if (!list || !list.length || !state.mono) return;
  if (list.every((n) => n.length >= 7)) return speechToo();
  const rate = SAMPLE_RATE, mono = state.mono, out = [];
  for (let i = 0; i < list.length; i++) {
    const n = list[i];
    const a = Math.floor(n[0] * rate), b = Math.min(mono.length, Math.floor(Math.min(n[1], n[0] + 0.5) * rate));
    const cents = b > a ? measureCents(mono.subarray(a, b), n[2], [], rate) : 0;
    // loudness as the desktop's detect_chunk: the note's RMS in the recording
    let loud = n[4];
    if (loud == null) {
      const c = Math.min(mono.length, Math.floor(n[1] * rate));
      let sum = 0;
      for (let k = a; k < Math.max(a + 1, c); k++) sum += (mono[k] || 0) ** 2;
      loud = Math.round(Math.sqrt(sum / Math.max(1, c - a)) * 1e5) / 1e5;
    }
    out.push([n[0], n[1], n[2], n[3], loud, n[5] ?? 0, Math.round(cents * 10) / 10]);
    if (i % 150 === 149) { await new Promise((r) => setTimeout(r, 0)); if (state.key !== key || state.notes !== list) return; }
  }
  if (state.notes !== list) return;
  state.notes = out;
  refreshNotes(); showChords();
  if (id) library.saveNotes(notesStoreId(id, state.notesFinder || finderKey()), out).catch(() => {});
  speechToo();
}

// Which note finder: a trained one (guitar, jazz, horn), slow motion (the desktop's default, its speed from the
// tempo) or plain. Each one's notes are kept apart per track (the plain ones under the track's own id, as before).
function finderKey() {
  const o = state.filters || FILTER_DEFAULTS;
  if (o.guitarFinder) return "guitar";
  if (o.jazzFinder) return "jazz";
  if (o.hornFinder) return "horn";
  if (o.slowMotion) return "slow";
  return "plain";
}
const notesStoreId = (id, used) => (used === "plain" ? id : id + "|" + used);
const FINDER_NAMES = { guitar: "guitar", jazz: "jazz", horn: "horn (test)", slow: "slow motion", plain: "usual" };
async function switchFinder() {
  const used = finderKey();
  if (!state.notes && !state.notesFor && !state.notesFinder) return;   // nothing found yet: the next find uses it
  if (state.notesFinder === used && state.notes) return;
  if (state.notesFor && !state.notes) { toast("The new note finder starts once the notes being found now are done."); return; }
  const kept = state.trackId ? await library.loadNotes(notesStoreId(state.trackId, used)).catch(() => null) : null;
  state.notes = null; state.notesFinder = null; state.notesFor = null;
  if (kept && kept.length) {
    state.notes = kept; state.notesFinder = used;
    refreshNotes(); showChords(); measureNotes();
    toast(`Showing the ${FINDER_NAMES[used]} finder's notes.`);
  } else {
    refreshNotes();
    toast(`Finding the notes with the ${FINDER_NAMES[used]} finder…`);
    findNotes();
  }
}

const NOT_HERE = new Set([]);
const TRAINED = ["guitarFinder", "jazzFinder", "hornFinder"];
function buildFilterMenus() {
  const items = menuItems();
  for (const [which, list] of [["filters", items.filters], ["tuning", items.tuning]]) {
    const box = $(which + "-menu");
    box.innerHTML = "";
    for (const it of list) {
      const o = state.filters || FILTER_DEFAULTS;
      let el;
      if (it.kind === "heading") { el = document.createElement("strong"); el.textContent = it.label; }
      else if (it.kind === "text") { el = document.createElement("span"); el.className = "soft"; el.textContent = it.label; }
      else if (it.kind === "tuningText") { el = document.createElement("span"); el.id = "tuning-text"; }
      else if (it.kind === "button") {
        el = document.createElement("button"); el.textContent = it.label;
        el.onclick = () => filterButton(it.key);
      } else {
        el = document.createElement("label");
        let input;
        if (it.kind === "check") {
          el.className = "check";
          input = document.createElement("input"); input.type = "checkbox"; input.checked = !!o[it.key];
          el.append(input, " " + it.label);
          input.onchange = () => setFilter(it.key, input.checked);
        } else if (it.kind === "choice") {
          input = document.createElement("select");
          for (const c of it.choices) { const op = document.createElement("option"); op.value = c.value == null ? "" : c.value; op.textContent = c.label; input.append(op); }
          input.value = o[it.key] == null ? "" : String(o[it.key]);
          el.append(it.label, input);
          input.onchange = () => setFilter(it.key, input.value === "" ? null : Number(input.value));
        } else {   // number
          input = document.createElement("input");
          input.type = it.slider ? "range" : "number"; input.min = it.min; input.max = it.max; input.step = it.step;
          if (it.hertz) { input.id = "tuning-hz"; input.value = hertzFromCents(o.manualReference ?? 0).toFixed(1); }
          else input.value = o[it.key];
          el.append(it.label, input);
          if (it.suffix) el.append(it.suffix);
          input.onchange = () => {
            const v = Number(input.value);
            if (!Number.isFinite(v)) return;
            setFilter(it.key, it.hertz ? centsFromHertz(Math.min(it.max, Math.max(it.min, v))) : v);
          };
        }
        if (NOT_HERE.has(it.key)) { input.disabled = true; el.classList.add("desk"); el.title = "In the desktop app"; }
      }
      if (NOT_HERE.has(it.key) && el.tagName === "BUTTON") { el.disabled = true; el.title = "In the desktop app"; }
      else if (it.tooltip) el.title = it.tooltip;
      box.append(el);
    }
  }
  showTuningText();
}
function setFilter(key, value) {
  state.filters = { ...(state.filters || FILTER_DEFAULTS), [key]: value };
  if (TRAINED.includes(key) && value) {   // the trained finders are one at a time, as on the desktop
    for (const other of TRAINED) if (other !== key) state.filters[other] = false;
    buildFilterMenus();
  }
  save();
  refreshNotes();
  showChords();
  if (TRAINED.includes(key) || key === "slowMotion") switchFinder();
  if (key === "speech" && value) measureSpeech();
}
// Listen deeper in the selection (desktop _listen_deeper): harder listening on the looped part; the notes it finds
// that weren't found yet (same pitch within 0.1 s) are added to the track's notes and kept.
async function listenDeeper() {
  if (!state.loop) return toast("Select a passage first: drag across the waveform or the score.");
  if (!state.notes) return toast("Find the notes first.");
  if (state.notesFor && !state.notes) return toast("The notes are still being found.");
  if (state.deeper) return toast("Already listening deeper.");
  const key = state.key, id = state.trackId, used = state.notesFinder || finderKey(), [a, b] = state.loop;
  state.deeper = true;
  status("Listening deeper… 0%", 0);
  try {
    const whole = await resampled(22050);
    const samples = whole.slice(Math.floor(a * 22050), Math.ceil(b * 22050));
    if (!notesWorker) notesWorker = new Worker("js/notes-worker.js", { type: "module" });
    const found = await new Promise((ok, bad) => {
      notesWorker.onmessage = (e) => {
        const m = e.data;
        if (m.type === "progress" && state.key === key) status(`Listening deeper ${Math.round(m.fraction * 100)}%`, m.fraction);
        else if (m.type === "done") ok(m.notes);
        else if (m.type === "error") bad(new Error(m.text));
      };
      notesWorker.postMessage({ type: "find", samples, finder: "deeper", start: a }, [samples.buffer]);
    });
    if (state.key !== key || !state.notes) return;
    const added = found.filter((e) => !state.notes.some((o) => o[2] === e[2] && Math.abs(o[0] - e[0]) < 0.1));
    if (added.length) {
      state.notes = [...state.notes, ...added].sort((x, y) => x[0] - y[0] || x[2] - y[2]);
      if (id) library.saveNotes(notesStoreId(id, used), state.notes).catch(() => {});
      refreshNotes(); showChords(); measureNotes();
    }
    toast(added.length ? `Found ${added.length} more note${added.length === 1 ? "" : "s"}.` : "No more notes found there.");
  } catch (error) {
    if (state.key === key) toast("Listening deeper didn't work on that passage (" + (error.message || error) + ").");
  } finally {
    state.deeper = false;
    if (state.key === key) status("");
  }
}
// "Ignore spoken voice" needs each note's speech likelihood (desktop: the mean Silero VAD output over the note's
// 32 ms frames). Worked out once per track when that filter is on; field [7] (the attack on the desktop) marks it done.
let speechWorker = null;
async function measureSpeech() {
  const list = state.notes, key = state.key, id = state.trackId, used = state.notesFinder || finderKey();
  if (!list || !list.length || !state.mono || state.speechFor === key) return;
  if (list.every((n) => n.length >= 8)) return;
  state.speechFor = key;
  status("Listening for speech… 0%", 0);
  try {
    if (!state.speech || state.speech.key !== key) {
      const voice = await resampled(16000);
      if (!speechWorker) speechWorker = new Worker("js/speech-worker.js", { type: "module" });
      const speech = await new Promise((ok, bad) => {
        speechWorker.onmessage = (e) => {
          const m = e.data;
          if (m.type === "progress" && state.key === key) status(`Listening for speech… ${Math.round(m.fraction * 100)}%`, m.fraction);
          else if (m.type === "done") ok(m.speech);
          else if (m.type === "error") bad(new Error(m.text));
        };
        speechWorker.postMessage({ type: "speech", samples: voice }, [voice.buffer]);
      });
      if (state.key !== key) return;
      state.speech = { key, speech };
    }
    const sp = state.speech.speech, now = state.notes;
    if (!now) return;
    state.notes = now.map((n) => {
      const a = Math.floor(n[0] / 0.032), b = Math.floor(n[1] / 0.032);
      let sum = 0, count = 0;
      for (let k = a; k < Math.max(a + 1, b) && k < sp.length; k++) { sum += sp[k]; count++; }
      const full = [n[0], n[1], n[2], n[3], n[4] ?? 1, count ? Math.round(sum / count * 1000) / 1000 : 0, n[6] ?? 0, n[7] ?? 1];
      return full;
    });
    if (id) library.saveNotes(notesStoreId(id, used), state.notes).catch(() => {});
    refreshNotes(); showChords();
  } catch (error) {
    if (state.key === key) toast("Couldn't listen for speech: " + (error.message || error));
  } finally {
    if (state.speechFor === key) state.speechFor = null;
    if (state.key === key) status("");
  }
}
function filterButton(key) {
  if (key === "findAgain") { if (!state.notes) findNotes(); else toast("The notes are all found."); }
  else if (key === "workOutAgain") setFilter("manualReference", null);
  else if (key === "listenDeeper") listenDeeper();
  else if (key === "retune") {
    const r = filterResult();
    state.cents = Math.round(retuneCents(r ? r.reference : 0));
    $("cents").value = state.cents;
    setPitch(state.semitones); save();
    toast(`Retuned to A = 440 (cents ${state.cents >= 0 ? "+" : ""}${state.cents}).`);
  }
}
function showTuningText() {
  const r = filterResult(), o = state.filters || FILTER_DEFAULTS;
  const text = $("tuning-text"), hz = $("tuning-hz");
  if (text) text.textContent = r ? tuningText(r.reference, r.reliable, o.manualReference) : "Find the notes first.";
  if (hz && document.activeElement !== hz) hz.value = hertzFromCents(r ? r.reference : (o.manualReference ?? 0)).toFixed(1);
}
for (const which of ["filters", "tuning"]) {
  $(which + "-button").onclick = (e) => {
    e.stopPropagation();
    for (const other of ["filters", "tuning", "notation"]) if (other !== which) $(other + "-menu").classList.add("hidden");
    $(which + "-menu").classList.toggle("hidden");
  };
  $(which + "-menu").addEventListener("click", (e) => e.stopPropagation());
  document.addEventListener("click", () => $(which + "-menu").classList.add("hidden"));
}
state.filters = { ...FILTER_DEFAULTS };
buildFilterMenus();

// ---------------------------------------------------------------------------------------------------------------
// Full score (the desktop's full_score.py): every part on portrait pages, four bars a line, to read or print

let fullPages = [];
async function openFullScore() {
  if (!state.notes || !state.notes.length) return toast("Find the notes first.");
  const ones = beatOnes();
  if (!state.beat || !ones.length) return toast("The full score needs the bar lines: find the beat first.");
  const clef = (state.notation && state.notation.clef) || "both";
  const up = (state.notation && state.notation.written) || 0;   // guitar or bass written an octave up
  const parts = [{ name: state.name.replace(/\.[^.]+$/, ""), notes: shownNotes().map((n) => [n[0], n[1], n[2] + up, ...n.slice(3)]), clefs: clef }];
  if (state.drums && state.drums.length) parts.push({ name: "Drums", clefs: "drums", hits: state.drums });
  status("Laying out the pages…");
  await scoreFontReady();
  await new Promise((r) => setTimeout(r, 0));
  const m = meter();
  try {
    fullPages = scorePages({ title: state.name.replace(/\.[^.]+$/, ""), parts, beats: state.beat.beats, ones,
      perBar: m[1], compound: !!m[2], quantize: $("quantize").checked ? +$("quantize-sub").value : null,
      chords: $("chords-found").checked ? true : null, key: (state.notation && state.notation.key) || 0 });
  } catch (error) { status(""); return toast("Couldn't lay out the score: " + (error.message || error)); }
  status("");
  const box = $("fs-pages");
  box.innerHTML = "";
  for (const page of fullPages) { page.classList.add("fs-page"); box.append(page); }
  $("fs-title").textContent = state.name;
  $("fs-count").textContent = `${fullPages.length} page${fullPages.length === 1 ? "" : "s"}`;
  $("full-score").classList.remove("hidden");
}
$("full-score-button").onclick = openFullScore;
$("fs-close").onclick = () => { $("full-score").classList.add("hidden"); $("fs-pages").innerHTML = ""; fullPages = []; };
$("fs-print").onclick = () => { if (fullPages.length) printPages(fullPages); };

$("show-beats").checked = localStorage.getItem("sd:show-beats") === "1";
notes.showBeats = $("show-beats").checked;
$("show-beats").onchange = () => { notes.showBeats = $("show-beats").checked; localStorage.setItem("sd:show-beats", notes.showBeats ? "1" : ""); notes.draw(); };

function applyQuantize() {
  const on = $("quantize").checked;
  $("quantize-sub").classList.toggle("hidden", !on);
  localStorage.setItem("sd:quantize", on ? $("quantize-sub").value : "");
  notes.setQuantize(on ? +$("quantize-sub").value : null);
}
{
  const saved = localStorage.getItem("sd:quantize");
  if (saved) { $("quantize").checked = true; $("quantize-sub").value = saved; }
  applyQuantize();
}
$("quantize").onchange = applyQuantize;
$("quantize-sub").onchange = applyQuantize;
$("chords-ireal").onchange = showChords;

// Line a chosen chart up with the recording: its start bar and key
async function useChart(chart) {
  const song = songsIn("irealb://" + chart.raw)[0];
  if (!song) return toast("That chart couldn't be read.");
  if (!state.beat) { toast("Finding the beat first…"); await findBeat(); }
  const times = barTimes();
  if (!times.length) return toast("The chart needs the bar lines: find the beat first.");
  if (!state.notes) {
    toast("Finding the notes first, to hear the chords…");
    await findNotes();
    if (!state.notes) return;
  }
  const found = findChords(shownNotes(), state.beat.beats, beatOnes(), 0);
  const [first, semitones, fit, clear] = match(song.chorus(), found, times);
  if (!clear && !confirm(`SlowDreamer couldn't find a clear match for "${song.title}" (fit ${Math.round(fit * 100)}%). Place it at the best guess, bar ${first + 1}?`)) return;
  state.ireal = { title: song.title, raw: chart.raw, first, semitones, fit };
  save();
  $("chords-ireal").checked = true;
  showChords();
  showNotes(true);
  toast(`"${song.title}" placed from bar ${first + 1}${semitones ? `, moved ${semitones} half steps` : ""}.`);
}

let irealShown = [];
function listCharts(charts) {
  irealShown = charts.slice(0, 300);
  const list = $("ireal-list");
  list.innerHTML = "";
  irealShown.forEach((c, i) => {
    const o = document.createElement("option");
    o.value = i; o.textContent = c.title + (c.composer ? " — " + c.composer : "");
    list.append(o);
  });
  if (irealShown.length) list.selectedIndex = 0;
  $("ireal-status").textContent = irealLibrary.load().length ? "" : "No iReal Pro library yet: load one from Tools, or choose Another file….";
}
function openChartWindow() {
  if (!state.mono) return toast("Open a song or video first.");
  const name = state.name.replace(/\.[^.]+$/, "");
  $("ireal-search").value = "";
  listCharts(irealLibrary.ranked(irealLibrary.load(), name));
  $("ireal-dialog").showModal();
}
$("ireal-search").oninput = () => {
  const word = $("ireal-search").value.trim();
  const all = irealLibrary.load();
  listCharts(word ? irealLibrary.ranked(all, word) : irealLibrary.ranked(all, state.name));
};
$("ireal-cancel").onclick = () => $("ireal-dialog").close();
$("ireal-use").onclick = () => {
  const chart = irealShown[$("ireal-list").selectedIndex];
  if (!chart) return;
  $("ireal-dialog").close();
  useChart(chart);
};
$("ireal-list").ondblclick = () => $("ireal-use").click();
$("ireal-file").onclick = () => { $("ireal-input").dataset.mode = "chart"; $("ireal-input").click(); };
$("ireal-chart").onclick = openChartWindow;
$("ireal-library-menu").onclick = () => { $("ireal-input").dataset.mode = "library"; $("ireal-input").click(); };
$("ireal-input").onchange = async () => {
  const file = $("ireal-input").files[0];
  $("ireal-input").value = "";
  if (!file) return;
  const charts = irealLibrary.index(await file.text());
  if (!charts.length) return toast("No iReal Pro charts in that file.");
  if ($("ireal-input").dataset.mode === "library") {
    const old = irealLibrary.load();
    const keep = old.length && !confirm(`Replace your library of ${old.length} tunes? (Cancel adds these ${charts.length} to it instead.)`);
    irealLibrary.save(keep ? irealLibrary.merged(old, charts) : charts);
    toast(`iReal Pro library: ${irealLibrary.load().length} tunes.`);
    if ($("ireal-dialog").open) listCharts(irealLibrary.ranked(irealLibrary.load(), state.name));
  } else {
    const name = state.name.replace(/\.[^.]+$/, "");
    listCharts(irealLibrary.ranked(charts, name));
  }
};


// ---------------------------------------------------------------------------------------------------------------
// Drums (the desktop's drum finder and grid): on the drum part when split, else the whole recording

const drumGrid = new DrumGrid($("drum-grid"), notes, {
  seek: (t) => seek(t), playhead: () => (state.mono ? Math.min(state.duration, engine.heard()) : 0),
});
function showDrums(on) {
  $("drums-row").classList.toggle("hidden", !on);
  $("bottom").classList.toggle("with-drums", on);
  if (on) showNotes(true);
  drumGrid.draw();
}
async function findDrumsNow() {
  if (!state.mono) return toast("Open a song or video first.");
  if (state.drums) return showDrums(true);
  if (state.drumsFinding) return;
  state.drumsFinding = true;
  const key = state.key, id = state.trackId;
  const source = state.parts && state.parts.drums ? state.parts.drums : state.mono;
  status("Finding the drums… 0%", 0);
  try {
    const hits = await new Promise((ok, bad) => {
      const worker = new Worker("js/drums-worker.js", { type: "module" });
      worker.onmessage = (e) => {
        const m = e.data;
        if (m.type === "progress") { if (state.key === key) status(`Finding the drums… ${Math.round(m.fraction * 100)}%`, m.fraction); }
        else { worker.terminate(); if (m.type === "done") ok(m.hits); else bad(new Error(m.text)); }
      };
      const samples = source.slice();
      worker.postMessage({ type: "find", samples, rate: SAMPLE_RATE, beats: state.beat ? state.beat.beats : null }, [samples.buffer]);
    });
    if (state.key !== key) return;
    state.drums = hits;
    drumGrid.setHits(hits);
    showDrums(true);
    toast(`Found ${hits.length} drum hits.`);
    if (id) library.saveDrums(id, hits).catch(() => {});
  } catch (error) {
    toast("Finding the drums didn't work: " + (error.message || error));
  } finally {
    state.drumsFinding = false;
    if (state.key === key) status("");
  }
}
$("drums-find").onclick = findDrumsNow;
$("drums-menu").onclick = () => {
  if (!state.drums) return findDrumsNow();
  showDrums($("drums-row").classList.contains("hidden"));
};


// ---------------------------------------------------------------------------------------------------------------
// Score export (the notes panel's Export…): MusicXML with bars or notes only, MIDI quantized with bars or as played

function scoreExportDialog() {
  if (state.microOn) return microExportDialog();
  if (!state.notes || !state.notes.length) return toast("Find the notes first.");
  const barred = !!(state.beat && !state.beatSet.removed && beatOnes().length);
  for (const input of document.querySelectorAll('input[name="score-kind"]')) {
    input.disabled = !barred && input.value.endsWith("bars");
    if (!barred && input.value === "xml-bars") input.checked = false;
  }
  if (!barred) document.querySelector('input[value="xml-notes"]').checked = true;
  $("score-export-note").textContent = barred ? (state.loop ? "Only the selection is exported." : "") : "Bars need the beat: find the beat to export with bars.";
  $("score-export-dialog").showModal();
}
$("score-export").onclick = scoreExportDialog;

// Microtonal mode's export (desktop _export_microtonal): a PDF of the line (and notes, if shown), or MusicXML of the
// notes with quarter-tone accidentals. A selection exports only itself.
function microExportDialog() {
  const staves = pitchView.shown().map((k) => pitchView.staves.get(k)).filter((s) => s && s.midi.length);
  if (!staves.length) return toast("No pitch line yet.");
  $("micro-export-note").textContent = state.loop ? "Only the selection is exported." : "";
  $("micro-export-dialog").showModal();
}
$("micro-export-cancel").onclick = () => $("micro-export-dialog").close();
$("micro-export-go").onclick = () => {
  $("micro-export-dialog").close();
  const [low, high] = state.loop || [0, null];
  const base = state.name.replace(/\.[^.]+$/, "");
  if (document.querySelector('input[name="micro-kind"]:checked').value === "pdf") {
    const pages = pitchView.pages(low, high);
    if (!pages.length) return toast("No pitch line yet.");
    return printImages(pages.map((c) => c.toDataURL("image/png")), base + " microtonal");
  }
  const staff = pitchView.staves.get(pitchView.shown()[0]);
  const t = pitchView.transpose;
  let list = pitchView.showNotes ? staff.notes : quarterToneNotes(Array.from(staff.midi, (_m, k) => k * staff.hop), staff.midi);
  list = list.filter((n) => n[0] >= low && (high == null || n[0] < high)).map(([a, b, n, m]) => [a, b, n + t, m + t]);
  if (!list.length) return toast("No notes here.");
  const text = pitchXml(list, base, 60 / (state.bpm || 120), null, pitchView.style);
  download(new Blob([text], { type: "application/vnd.recordare.musicxml+xml" }), `${base} microtonal.musicxml`);
};
// Pictures as landscape pages through the browser's print box (Save as PDF there).
function printImages(urls, title) {
  const frame = document.createElement("iframe");
  frame.style.cssText = "position:fixed;right:0;bottom:0;width:0;height:0;border:0;";
  document.body.appendChild(frame);
  const doc = frame.contentDocument, win = frame.contentWindow;
  doc.open();
  doc.write(`<!DOCTYPE html><html><head><meta charset="utf-8"><title></title><style>@page { size: letter landscape; margin: 12mm; }
html, body { margin: 0; } img { display: block; width: 100%; break-after: page; page-break-after: always; } img:last-child { break-after: auto; }</style></head><body></body></html>`);
  doc.close();
  doc.title = title;
  let left = urls.length;
  const go = () => { win.focus(); win.print(); setTimeout(() => frame.remove(), 10 * 60 * 1000); win.addEventListener("afterprint", () => setTimeout(() => frame.remove(), 100)); };
  for (const url of urls) { const img = doc.createElement("img"); img.onload = () => { if (--left === 0) go(); }; img.src = url; doc.body.appendChild(img); }
}
$("score-export-cancel").onclick = () => $("score-export-dialog").close();
$("score-export-go").onclick = () => {
  const kind = document.querySelector('input[name="score-kind"]:checked').value;
  const subdivision = +$("score-sub").value;
  let list = shownNotes();
  if (state.loop) list = list.filter((n) => n[0] >= state.loop[0] - 0.02 && n[0] < state.loop[1]);
  if (!list.length) return toast("No notes there to export.");
  const base = state.name.replace(/\.[^.]+$/, "");
  const b = state.beat, [label, perBar, compound] = meter();
  const ones = b ? beatOnes() : [];
  const grid = new ScoreGrid(b ? b.beats : [], state.bpm || null);
  const firstBar = ones.length ? ones[0] : 0;
  const bpm = state.bpm || 120;
  let blob, name;
  try {
    if (kind.startsWith("xml")) {
      const chords = $("chords-ireal").checked && notes.chart && notes.chart.length ? notes.chart : state.foundChords || null;
      const text = musicXml(list, grid, { title: base, perBar, subdivision, firstBar, bars: kind === "xml-bars", bpm, compound,
        chords, barTimes: kind === "xml-bars" ? ones.map((k) => b.beats[k]) : null });
      blob = new Blob([text], { type: "application/vnd.recordare.musicxml+xml" });
      name = `${base}.musicxml`;
    } else {
      const data = kind === "midi-bars" ? quantizedMidi(list, grid, bpm, { perBar, subdivision, firstBar, compound }) : playedMidi(list, state.bpm || null);
      blob = new Blob([data], { type: "audio/midi" });
      name = `${base}${kind === "midi-played" ? " (as played)" : ""}.mid`;
    }
  } catch (error) {
    return toast("The export didn't work: " + (error.message || error));
  }
  $("score-export-dialog").close();
  download(blob, name);
  toast(`Saved "${name}" to your Downloads folder.`);
};


// ---------------------------------------------------------------------------------------------------------------
// Pop Out Video (the browser's picture-in-picture window: stays on top, follows the music)

async function popOut() {
  const v = $("video");
  try {
    if (document.pictureInPictureElement) await document.exitPictureInPicture();
    else if (state.hasVideo) await v.requestPictureInPicture();
  } catch (error) { toast("This browser can't pop the video out: " + (error.message || error)); }
}
$("pop-menu").onclick = popOut;
$("pop-button").onclick = popOut;
$("video").addEventListener("enterpictureinpicture", () => { $("pop-button").textContent = "Put Video Back"; });
$("video").addEventListener("leavepictureinpicture", () => { $("pop-button").textContent = "Pop Out Video"; });

// ---------------------------------------------------------------------------------------------------------------
// YouTube: a page of its own (youtube.html; on the site apps/slowdreamer-youtube/), as YouTube's player can't load
// under the app's cross-origin headers

function openYouTube() {
  const url = location.pathname.includes("/apps/slowdreamer") ? "../slowdreamer-youtube/" : "youtube.html";
  window.open(url, "slowdreamer-youtube");
}
$("youtube-menu").onclick = openYouTube;
$("youtube-button").onclick = openYouTube;

// ---------------------------------------------------------------------------------------------------------------
// Foot pedals (the desktop's pedals.py): MIDI pedals (Web MIDI) or ones that type a key

const PEDAL_ACTIONS = [["resume", "Play / Pause"], ["restart", "Restart from beginning"], ["hold", "Hold this"], ["stop", "Stop"]];
const pedals = {
  bindings: (() => { try { return JSON.parse(localStorage.getItem("sd:pedals") || "{}"); } catch (_) { return {}; } })(),
  learning: null, midi: null, lastMidi: { key: "", at: 0 },
};
function savePedals() { localStorage.setItem("sd:pedals", JSON.stringify(pedals.bindings)); }
function midiPress([status, d1, d2]) {   // a note on, a control change (64 up = down) or a program change
  const kind = status & 0xf0;
  if (kind === 0x90 && d2 > 0) return [0x90, d1];
  if (kind === 0xb0 && d2 >= 64) return [0xb0, d1];
  if (kind === 0xc0) return [0xc0, d1];
  return null;
}
const midiName = (kind, n) => ({ 0x90: `MIDI note ${n}`, 0xb0: `MIDI control ${n}`, 0xc0: `MIDI program ${n}` })[kind];
function keyName(e) { return [e.ctrlKey && "Ctrl", e.altKey && "Alt", e.shiftKey && "Shift", e.code].filter(Boolean).join("+"); }

function pedalAction(action) {
  if (!state.mono) return;
  const trainerOpen = trainer && !$("trainer").classList.contains("hidden");
  if (action === "restart") $("play").click();
  else if (action === "resume") {
    if (trainerOpen && trainer.running) trainer.pause();
    else if (trainerOpen && !playing()) trainer.play();
    else if (playing()) pause(); else play();
  } else if (action === "hold") {
    if (trainerOpen) { const hold = $("trainer").querySelector("[data-hold], .hold"); if (hold) hold.click(); else trainer.pause(); }
  } else if (action === "stop") $("stop").click();
  status("Pedal: " + Object.fromEntries(PEDAL_ACTIONS)[action]);
  setTimeout(() => status(""), 1500);
}

function pedalPressed(binding, name) {
  $("pedal-heard").textContent = "Heard: " + name;
  if (pedals.learning) {
    for (const [a, b] of Object.entries(pedals.bindings)) if (JSON.stringify(b) === JSON.stringify(binding)) delete pedals.bindings[a];
    pedals.bindings[pedals.learning] = { ...binding, name };
    pedals.learning = null;
    savePedals(); showPedals();
    return true;
  }
  const action = Object.keys(pedals.bindings).find((a) => {
    const b = pedals.bindings[a];
    return b.kind === binding.kind && (b.kind === "key" ? b.key === binding.key : b.status === binding.status && b.number === binding.number);
  });
  if (action && !$("pedals-dialog").open) { pedalAction(action); return true; }
  return false;
}

async function startMidi() {
  if (!navigator.requestMIDIAccess) { $("pedal-devices").textContent = "This browser has no MIDI (Chrome and Edge do)."; return; }
  try {
    pedals.midi = pedals.midi || await navigator.requestMIDIAccess();
  } catch (_) { $("pedal-devices").textContent = "MIDI wasn't allowed: key pedals still work."; return; }
  const hook = () => {
    const names = [];
    for (const input of pedals.midi.inputs.values()) {
      names.push(input.name);
      input.onmidimessage = (e) => {
        const press = midiPress(e.data);
        if (!press) return;
        const id = press.join(":"), now = performance.now();
        if (pedals.lastMidi.key === id && now - pedals.lastMidi.at < 60) return;   // the same press heard twice
        pedals.lastMidi = { key: id, at: now };
        pedalPressed({ kind: "midi", status: press[0], number: press[1] }, midiName(...press));
      };
    }
    $("pedal-devices").textContent = names.length ? "Pedals connected: " + names.join(", ") : "No MIDI pedal found yet.";
    if (names.length) $("pedals-menu").title = "Pedal connected";
  };
  pedals.midi.onstatechange = hook;
  hook();
}
function showPedals() {
  const box = $("pedal-rows");
  box.innerHTML = "";
  for (const [action, label] of PEDAL_ACTIONS) {
    const row = document.createElement("div");
    row.className = "row";
    const name = document.createElement("span");
    name.textContent = label; name.style.minWidth = "190px";
    const bound = document.createElement("span");
    bound.className = "soft"; bound.style.flex = "1";
    bound.textContent = pedals.learning === action ? "Press the pedal now…" : pedals.bindings[action] ? pedals.bindings[action].name : "Not set";
    const set = document.createElement("button");
    set.textContent = "Set";
    set.onclick = () => { pedals.learning = action; showPedals(); };
    const clear = document.createElement("button");
    clear.textContent = "Clear";
    clear.onclick = () => { delete pedals.bindings[action]; savePedals(); showPedals(); };
    row.append(name, bound, set, clear);
    box.append(row);
  }
}
$("pedals-menu").onclick = () => { pedals.learning = null; showPedals(); $("pedals-dialog").showModal(); startMidi(); };
$("pedals-look").onclick = () => { pedals.midi = null; startMidi(); };
$("pedals-close").onclick = () => { pedals.learning = null; $("pedals-dialog").close(); };
document.addEventListener("keydown", (e) => {
  if (["Shift", "Control", "Alt", "Meta"].includes(e.key)) return;
  if (!pedals.learning && (e.target.closest && e.target.closest("input, select, textarea"))) return;
  if (!pedals.learning && !Object.values(pedals.bindings).some((b) => b.kind === "key")) return;
  if (pedalPressed({ kind: "key", key: keyName(e) }, keyName(e))) { e.preventDefault(); e.stopImmediatePropagation(); }
}, true);
if (Object.values(pedals.bindings).some((b) => b.kind === "midi")) startMidi();


// ---------------------------------------------------------------------------------------------------------------
// Learning mode (Help menu, the desktop's learning.py): while on, pointing at anything shows what it does, in the
// visual guide's words, after a short wait

const LEARN_IDS = { wave: "Waveform", "wave-scroll": "Scroll bar", "video-canvas": "Video", speed: "Speed slider",
  "speed-box": "Speed box", time: "Time", score: "The score", status: "Status line", "mixer-switch": "Mixer bar",
  mixer: "Mixer", "score-zoom-out": "Score zoom out", "score-zoom-in": "Score zoom in", "drum-grid": "Drums",
  "zoom-in": "Zoom in", "zoom-out": "Zoom out", "fit": "Fit", "pitch": "Pitch", "cents-button": "Cents", "project": "Project",
  "advanced-button": "Advanced", "adv-hiphop": "Hip hop: notate the rap", "adv-micro": "Microtonal", "micro-follow": "Follow",
  "micro-notes": "Notes", "micro-speech": "Speech", "micro-band": "Note-high line", "split-best": "Split Again at Best Quality…" };
function learnText(el) {
  for (let node = el; node && node !== document.body; node = node.parentElement) {
    if (LEARN_IDS[node.id] && LEARN_TEXTS[LEARN_IDS[node.id]]) return LEARN_TEXTS[LEARN_IDS[node.id]];
    if (node.matches("button, label, .menu-title, option, select")) {
      const own = [...node.childNodes].filter((c) => c.nodeType === 3 || (c.tagName && c.tagName !== "KBD")).map((c) => c.textContent).join("").trim();
      const words = [own, own.replace(/…$/, ""), own + "…", own.replace(/ [▾▸]$/, ""), own + " ▾", own + " ▸"];
      for (const w of words) if (LEARN_TEXTS[w]) return LEARN_TEXTS[w];
      if (node.title) return node.title;
      return null;
    }
  }
  return null;
}
let learnTimer = 0;
function learning() { return localStorage.getItem("sd:learning") === "1"; }
function showLearning() { $("learning-menu").classList.toggle("ticked", learning()); if (!learning()) $("learn-tip").classList.add("hidden"); }
$("learning-menu").onclick = () => { localStorage.setItem("sd:learning", learning() ? "0" : "1"); showLearning(); toast(learning() ? "Learning mode: point at anything to see what it does." : "Learning mode off."); };
document.addEventListener("pointerover", (e) => {
  if (!learning()) return;
  clearTimeout(learnTimer);
  const text = learnText(e.target), tip = $("learn-tip");
  if (!text) { tip.classList.add("hidden"); return; }
  learnTimer = setTimeout(() => {
    tip.textContent = text;
    tip.classList.remove("hidden");
    const r = tip.getBoundingClientRect();
    tip.style.left = Math.max(4, Math.min(innerWidth - r.width - 4, e.clientX + 14)) + "px";
    tip.style.top = Math.max(4, Math.min(innerHeight - r.height - 4, e.clientY + 18)) + "px";
  }, 150);
});
document.addEventListener("pointerout", (e) => { if (!e.relatedTarget) $("learn-tip").classList.add("hidden"); });
showLearning();

// ---------------------------------------------------------------------------------------------------------------
// The menu bar (as the desktop's File, Edit, View, Tools, Splits, Help), side by side, full screen, the grip

function closeMenus() { document.querySelectorAll(".menu.open").forEach((m) => m.classList.remove("open")); }
document.querySelectorAll(".menu").forEach((menu) => {
  const title = menu.querySelector(".menu-title");
  title.addEventListener("click", (e) => { e.stopPropagation(); const was = menu.classList.contains("open"); closeMenus(); if (!was) menu.classList.add("open"); });
  title.addEventListener("pointerenter", () => { if (document.querySelector(".menu.open") && !menu.classList.contains("open")) { closeMenus(); menu.classList.add("open"); } });
  menu.querySelectorAll(".menu-items button, .menu-items a").forEach((item) => item.addEventListener("click", () => closeMenus()));
});
document.addEventListener("click", (e) => { if (!e.target.closest(".menu-check")) closeMenus(); });
$("open-big").onclick = () => $("file").click();
$("tap-menu").onclick = () => {
  $("tap-result").textContent = state.bpm ? `${Math.round(state.bpm)} BPM at full speed` : "";
  $("tap-dialog").showModal();
};
$("new-window").onclick = () => window.open(location.href, "_blank");
$("storage-menu").onclick = () => { showRecent(); $("recent-dialog").showModal(); };
$("zoom-in-menu").onclick = () => waveform.zoom(1.25);
$("zoom-out-menu").onclick = () => waveform.zoom(1 / 1.25);
$("fit-menu").onclick = () => waveform.zoom(1e-9);
$("split-tools").onclick = () => $("split-button").click();
$("mixer-menu").onclick = () => { if (state.parts) buildMixer(); else toast("Use Split Instruments first."); };
$("frame-back").onclick = () => stepFrame(-1);
$("frame-forward").onclick = () => stepFrame(1);
$("support-button").onclick = () => $("support-dialog").showModal();
$("support-close").onclick = () => $("support-dialog").close();
$("about-button").onclick = () => $("about-dialog").showModal();
$("about-close").onclick = () => $("about-dialog").close();
$("project").onchange = async () => {
  const id = $("project").value;
  if (!id || id === state.trackId) return;
  const file = await library.open(id);
  if (file) open(file); else toast("That track is no longer kept here.");
};
// The desktop's greyed items say why
document.querySelectorAll(".desk").forEach((el) => { el.title = el.title || "In the desktop app"; });

function sideBySide() {
  if (!state.hasVideo) return;
  const on = $("main").classList.toggle("side");
  $("side-button").classList.toggle("lit", on);
  $("side-menu").classList.toggle("ticked", on);
  $("video-box").style.flexBasis = "";
}
$("side-button").onclick = sideBySide;
$("side-menu").onclick = sideBySide;
function fullScreen() {
  if (document.fullscreenElement) document.exitFullscreen();
  else document.documentElement.requestFullscreen().catch(() => toast("This browser won't go full screen here."));
}
$("full-button").onclick = fullScreen;
$("full-menu").onclick = fullScreen;
document.addEventListener("fullscreenchange", () => $("full-button").classList.toggle("lit", !!document.fullscreenElement));

// The grip between the picture (or the Trainer) and the waveform: drag to share the room.
(() => {
  const grip = $("grip");
  let from = null;
  grip.addEventListener("pointerdown", (e) => {
    const above = $("main").classList.contains("training") ? $("trainer") : $("video-box");
    if (above.classList.contains("hidden")) return;
    from = { y: e.clientY, h: above.getBoundingClientRect().height, above };
    try { grip.setPointerCapture(e.pointerId); } catch (_) { /* fine */ }
  });
  grip.addEventListener("pointermove", (e) => {
    if (!from) return;
    const h = Math.max(0, from.h + e.clientY - from.y);
    from.above.style.flex = `0 0 ${h}px`;
  });
  grip.addEventListener("pointerup", () => { from = null; });
  grip.addEventListener("dblclick", () => { $("video-box").style.flex = ""; $("trainer").style.flex = ""; });
})();
// The edge above the mixer, as the desktop's edge above its bottom panels: drag it up for a taller mixer, down for
// more waveform (or video). Double-click puts it back.
(() => {
  const grip = $("mixer-grip"), mixer = $("bottom"), main = $("main");
  let from = null;
  grip.addEventListener("pointerdown", (e) => {
    from = { y: e.clientY, h: mixer.getBoundingClientRect().height };
    try { grip.setPointerCapture(e.pointerId); } catch (_) { /* fine */ }
  });
  // The most the bottom may take: everything but the buttons, the grips and a thin strip of waveform (the video
  // and the waveform give up their room first). On a short window the page was already over-full, so the old
  // check shrank every drag straight back (owner, 13 Dec: "no way to drag it up").
  const most = () => {
    let fixed = 0;
    for (const id of ["controls", "grip", "mixer-grip"]) {
      const el = $(id);
      if (el && !el.classList.contains("hidden") && getComputedStyle(el).display !== "none") fixed += el.getBoundingClientRect().height;
    }
    return Math.max(120, main.clientHeight - fixed - 56);
  };
  const setHeight = (h) => {
    h = Math.round(Math.min(most(), Math.max(60, h)));
    mixer.style.flex = `0 0 ${h}px`;
    main.classList.add("bottom-sized");
    localStorage.setItem("sd:bottom-height", String(h));
  };
  grip.addEventListener("pointermove", (e) => {
    if (!from) return;
    setHeight(from.h - (e.clientY - from.y));
  });
  grip.addEventListener("pointerup", () => { from = null; });
  grip.addEventListener("dblclick", () => { mixer.style.flex = ""; main.classList.remove("bottom-sized"); localStorage.removeItem("sd:bottom-height"); });
  const saved = Number(localStorage.getItem("sd:bottom-height"));
  // a size saved too small to read the score (an old drag) is forgotten, so the score opens at half the room
  if (saved >= 220) requestAnimationFrame(() => setHeight(saved)); else localStorage.removeItem("sd:bottom-height");
  window.addEventListener("resize", () => { if (main.classList.contains("bottom-sized")) setHeight(mixer.getBoundingClientRect().height); });
})();
waveform.attachScroll($("wave-scroll"));

// The status bar's left side says what the pointer can do, as on the desktop.
function showHint() {
  const l = state.loop;
  $("hint").textContent = l ? `Loop: ${formatTime(l[0], true)} – ${formatTime(l[1], true)} • drag the middle to move it, the edges to resize`
    : state.mono ? "Drag across the waveform to loop a part • S adds a section marker" : "";
}
setInterval(showHint, 300);

$("help-button").onclick = () => $("help-dialog").showModal();
$("help-close").onclick = () => $("help-dialog").close();

// For testing from the browser's console.
window.slowdreamer = { state, engine, waveform, open, seek, play, pause, setLoop, setSpeed, setPitch, findNotes, notes, findBeat, followBeat, useChart, pitchView, get trainer() { return trainer; } };
