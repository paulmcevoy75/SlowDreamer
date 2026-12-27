// The sound engine, running in the browser's audio thread: the same streaming phase vocoder as the desktop app
// (src/core/audio_engine.py), so speed and pitch change instantly and slowing down keeps the pitch.
// Pitch: stretch by speed / pitch factor, then resample by the pitch factor.
// The Trainer's next tempo and key go in exactly as the loop starts again (upcoming changes, as on the desktop).

import { PhaseVocoder } from "./vocoder.js";

// The beat's click, as the desktop's (audio_engine._click_sound): a short tone with a little body.
function clickSound(frequency, length = 0.065) {
  const n = Math.floor(sampleRate * length), out = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    const t = i / sampleRate;
    const tone = Math.sin(2 * Math.PI * frequency * t) + 0.5 * Math.sin(2 * Math.PI * (frequency / 2) * t);
    out[i] = Math.tanh(2 * tone * Math.exp(-t * 45)) * 0.9;
  }
  return out;
}

class Engine extends AudioWorkletProcessor {
  constructor() {
    super();
    this.tracks = {};          // name -> Float32Array (mono)
    this.gains = {};           // name -> gain, for the parts
    this.useParts = false;     // false: the untouched recording plays
    this.length = 0;
    this.playing = false;
    this.speed = 1; this.semitones = 0;
    this.loop = null;          // [start, end] in samples
    this.loops = 0;
    this.upcoming = []; this.upcomingBase = 0;
    this.vocoder = new PhaseVocoder();
    this.buffer = new Float32Array(16384); this.filled = 0; this.readPos = 0;
    this.audible = 0;
    this.ending = false;
    this.lastReport = 0;
    this.mixScratch = null;
    this.clickHigh = clickSound(1800); this.clickLow = clickSound(1000);   // beat 1 high, as the desktop (2.10.58)
    this.kept = [];            // kept stretches: the original recording plays there (crossfaded in 50 ms)
    this.range = null;         // a committed trim: [start, end] in samples
    this.clicks = null;        // {times: Float64Array of samples, accents: Uint8Array}, or null: no click
    this.clickGain = 1;
    this.voices = [];          // clicks sounding now: [sound, position]
    this.lead = 0;             // count in: samples of clicks over silence still to play before the music
    this.leadClicks = []; this.leadPos = 0;
    this.read = (start, dest) => this.readMix(start, dest);
    this.port.onmessage = (e) => this.message(e.data);
  }

  message(m) {
    switch (m.type) {
      case "load":
        this.tracks = { original: m.samples };
        this.length = m.samples.length;
        this.useParts = false; this.gains = {};
        this.loop = null; this.loops = 0; this.upcoming = []; this.range = null; this.kept = [];
        this.resetTo(0); this.playing = false;
        break;
      case "parts":   // {name: Float32Array}
        for (const [name, data] of Object.entries(m.parts)) this.tracks[name] = data;
        break;
      case "mix":     // {useParts, gains}
        this.useParts = m.useParts; this.gains = m.gains;
        break;
      case "speed": this.speed = Math.max(0.05, Math.min(3, m.value)); break;
      case "pitch": this.semitones = m.value; break;
      case "loop":
        this.loop = m.start == null ? null : [m.start * sampleRate, m.end * sampleRate];
        break;
      case "seek": {
        const s = Math.max(0, Math.min(this.length, m.seconds * sampleRate));
        if (this.playing) { this.vocoder.position = s; this.audible = s; this.ending = false; }
        else this.resetTo(s);
        break;
      }
      case "play":
        if (this.length) { this.playing = true; this.ending = false; }
        break;
      case "pause": this.playing = false; this.lead = 0; this.voices = []; break;
      case "upcoming": this.upcoming = m.list; this.upcomingBase = m.base; break;
      case "clicks":   // {times: [seconds], accents: [0/1]} or {times: null}
        this.clicks = m.times && m.times.length
          ? { times: Float64Array.from(m.times, (t) => t * sampleRate), accents: Uint8Array.from(m.accents || []) } : null;
        break;
      case "clickGain": this.clickGain = m.value; break;
      case "kept":   // stretches where the original recording plays instead of the parts: [[start, end]] seconds
        this.kept = (m.spans || []).map(([a, b]) => [a * sampleRate, b * sampleRate]);
        break;
      case "range": this.range = m.start == null ? null : [m.start * sampleRate, m.end * sampleRate]; break;
      case "countIn":  // {lead: seconds, clicks: [[seconds from now, accented]]}
        this.lead = Math.round(m.lead * sampleRate); this.leadPos = 0;
        this.leadClicks = m.clicks.map(([t, a]) => [Math.round(t * sampleRate), a]);
        break;
    }
    this.report(true);
  }

  resetTo(sample) {
    this.vocoder.reset(sample);
    this.filled = 0; this.readPos = 0;
    this.audible = sample;
    this.ending = false;
  }

  readMix(start, dest) {
    const n = dest.length;
    dest.fill(0);
    const lo = Math.max(0, start), hi = Math.min(this.length, start + n);
    if (hi <= lo) return;
    if (!this.useParts) {
      const src = this.tracks.original;
      for (let i = lo; i < hi; i++) dest[i - start] = src[i];
      return;
    }
    for (const [name, gain] of Object.entries(this.gains)) {
      const src = this.tracks[name];
      if (!src || !gain) continue;
      for (let i = lo; i < Math.min(hi, src.length); i++) dest[i - start] += src[i] * gain;
    }
    if (this.kept.length) {
      // the desktop's kept.weight: linear crossfades 50 ms wide, centred on each edge
      const fade = 0.05 * sampleRate, orig = this.tracks.original;
      for (const [a, b] of this.kept) {
        if (b + fade / 2 < lo || a - fade / 2 > hi) continue;
        for (let i = Math.max(lo, Math.floor(a - fade / 2)); i < Math.min(hi, Math.ceil(b + fade / 2)); i++) {
          const w = Math.max(0, Math.min(1, (i - (a - fade / 2)) / fade, ((b + fade / 2) - i) / fade));
          dest[i - start] = dest[i - start] * (1 - w) + orig[i] * w;
        }
      }
    }
  }

  append(block) {
    if (this.filled + block.length > this.buffer.length) {
      const bigger = new Float32Array(this.buffer.length * 2);
      bigger.set(this.buffer.subarray(0, this.filled));
      this.buffer = bigger;
    }
    this.buffer.set(block, this.filled);
    this.filled += block.length;
  }

  report(now) {
    if (!now && currentTime - this.lastReport < 0.02) return;
    this.lastReport = currentTime;
    this.port.postMessage({ type: "pos", seconds: this.audible / sampleRate, loops: this.loops, playing: this.playing,
                            speed: this.speed, semitones: this.semitones });
  }

  // Clicks between track positions a and b (samples), heard from output sample `offset` on at `speed`.
  startClicks(a, b, offset, speed) {
    const c = this.clicks;
    if (!c || b <= a) return;
    const times = c.times;
    let lo = 0, hi = times.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (times[mid] < a) lo = mid + 1; else hi = mid; }
    for (let k = lo; k < times.length && times[k] < b; k++) {
      this.voices.push([c.accents[k] ? this.clickHigh : this.clickLow, -Math.round(offset + (times[k] - a) / speed)]);
    }
  }

  mixClicks(left, frames) {
    if (!this.voices.length) return;
    const g = this.clickGain;
    for (const v of this.voices) {
      const sound = v[0];
      for (let i = 0; i < frames; i++) {
        const p = v[1] + i;
        if (p >= 0 && p < sound.length) left[i] += sound[p] * g;
      }
      v[1] += frames;
    }
    this.voices = this.voices.filter((v) => v[1] < v[0].length);
  }

  process(_inputs, outputs) {
    const out = outputs[0];
    const left = out[0];
    const frames = left.length;
    if (!this.playing || !this.length) {
      for (const ch of out) ch.fill(0);
      return true;
    }
    if (this.lead > 0) {
      // Count in: clicks over silence, the playhead waiting (the desktop's count_in)
      left.fill(0);
      for (const [at, accented] of this.leadClicks) {
        if (at >= this.leadPos && at < this.leadPos + frames) this.voices.push([accented ? this.clickHigh : this.clickLow, -(at - this.leadPos)]);
      }
      this.leadPos += frames;
      this.lead -= frames;
      this.mixClicks(left, frames);
      for (let c = 1; c < out.length; c++) out[c].set(left);
      if (this.lead <= 0) this.port.postMessage({ type: "countedIn" });
      return true;
    }
    let factor = Math.pow(2, this.semitones / 12);
    let rate = this.speed / factor;
    const hi = this.range ? Math.min(this.length, this.range[1]) : this.length;   // a committed trim ends there
    let needed = this.readPos + frames * factor + 2;
    while (this.filled < needed && !this.ending) {
      const loop = this.loop;
      if (loop && this.vocoder.position >= loop[1]) {
        this.vocoder.position = loop[0];
        this.loops += 1;
        const change = this.upcoming[this.loops - this.upcomingBase];
        if (change) {
          if (change.speed != null) this.speed = Math.max(0.05, Math.min(3, change.speed));
          if (change.semitones != null) this.semitones = change.semitones;
          factor = Math.pow(2, this.semitones / 12);
          rate = this.speed / factor;
          needed = this.readPos + frames * factor + 2;
        }
        this.port.postMessage({ type: "looped", loops: this.loops, speed: this.speed, semitones: this.semitones });
      } else if (!loop && this.vocoder.position >= hi) {
        this.ending = true;
        break;
      }
      this.append(this.vocoder.next(this.read, rate));
    }
    const available = Math.floor((this.filled - 1 - this.readPos) / factor);
    const count = Math.max(0, Math.min(frames, available));
    for (let i = 0; i < count; i++) {
      const p = this.readPos + i * factor;
      const j = Math.floor(p), f = p - j;
      let v = this.buffer[j] * (1 - f) + this.buffer[j + 1] * f;
      const a = Math.abs(v);
      if (a > 0.95) v = Math.sign(v) * (0.95 + 0.05 * Math.tanh((a - 0.95) / 0.05)); // round off loud peaks
      left[i] = v;
    }
    for (let i = count; i < frames; i++) left[i] = 0;
    if (count && this.clicks) {
      const a = this.audible, b = a + count * this.speed, loop = this.loop;
      if (loop && b >= loop[1]) {
        this.startClicks(a, loop[1], 0, this.speed);
        this.startClicks(loop[0], loop[0] + (b - loop[1]), (loop[1] - a) / this.speed, this.speed);
      } else this.startClicks(a, b, 0, this.speed);
    }
    this.mixClicks(left, frames);
    if (count) {
      this.readPos += count * factor;
      const used = Math.floor(this.readPos);
      this.buffer.copyWithin(0, used, this.filled);
      this.filled -= used;
      this.readPos -= used;
      this.audible += count * this.speed;
      const loop = this.loop;
      if (loop && this.audible >= loop[1]) this.audible = loop[0] + (this.audible - loop[1]);
      this.audible = Math.min(this.audible, hi);
    }
    for (let c = 1; c < out.length; c++) out[c].set(left);
    if (count < frames && this.ending) {
      this.playing = false;
      this.port.postMessage({ type: "ended" });
    }
    this.report(false);
    return true;
  }
}

registerProcessor("slowdreamer-engine", Engine);
