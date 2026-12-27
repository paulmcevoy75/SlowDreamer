// Export: a stretch of the track (or of the mixer's sound) at a speed and pitch, played a number of times with no
// gaps, through the same phase vocoder the player hears, written as a WAV file. The desktop's File > Export.

import { PhaseVocoder, HOP } from "./vocoder.js";

// source(start, dest): fills dest with the sound from sample `start` (the recording, or the parts at the mixer's levels)
export function render(source, length, rate, from, to, loops, speed, semitones, progress) {
  const a = Math.max(0, Math.round(from * rate)), b = Math.min(length, Math.round(to * rate));
  if (b <= a) return new Float32Array(0);
  if (Math.abs(speed - 1) < 1e-6 && Math.abs(semitones) < 1e-6) {
    // as recorded: the samples themselves, repeated
    const once = new Float32Array(b - a);
    source(a, once);
    const out = new Float32Array(once.length * loops);
    for (let k = 0; k < loops; k++) out.set(once, k * once.length);
    return out;
  }
  const factor = Math.pow(2, semitones / 12), stretch = speed / factor;
  const vocoder = new PhaseVocoder();
  vocoder.reset(a);
  const read = (start, dest) => {
    // inside the stretch only, as the loop plays it: past the end it carries on from the start
    dest.fill(0);
    const span = b - a;
    for (let i = 0; i < dest.length;) {
      let p = start + i;
      if (p >= b) p = a + ((p - a) % span);
      if (p < a) { i++; continue; }
      const n = Math.min(dest.length - i, b - p);
      const part = dest.subarray(i, i + n);
      source(p, part);
      i += n;
    }
  };
  const total = Math.round(((b - a) * loops) / speed);
  const out = new Float32Array(total);
  let buffer = new Float32Array(65536), filled = 0, readPos = 0, written = 0, played = 0;
  const ends = (b - a) * loops;
  while (written < total) {
    while (filled < readPos + HOP * 2 * factor + 2) {
      if (played >= ends + 4 * HOP) break;
      const block = vocoder.next(read, stretch);
      played += HOP * stretch;
      if (vocoder.position >= b) vocoder.position -= b - a;   // no gap between times round
      if (filled + block.length > buffer.length) { const bigger = new Float32Array(buffer.length * 2); bigger.set(buffer.subarray(0, filled)); buffer = bigger; }
      buffer.set(block, filled); filled += block.length;
    }
    const available = Math.floor((filled - 1 - readPos) / factor);
    if (available <= 0) break;
    const count = Math.min(available, total - written, 8192);
    for (let i = 0; i < count; i++) {
      const p = readPos + i * factor, j = Math.floor(p), f = p - j;
      let v = buffer[j] * (1 - f) + buffer[j + 1] * f;
      const m = Math.abs(v);
      if (m > 0.95) v = Math.sign(v) * (0.95 + 0.05 * Math.tanh((m - 0.95) / 0.05));
      out[written + i] = v;
    }
    written += count;
    readPos += count * factor;
    const used = Math.floor(readPos);
    buffer.copyWithin(0, used, filled); filled -= used; readPos -= used;
    if (progress && written % (8192 * 20) < 8192) progress(written / total);
  }
  return out;
}

// 16-bit WAV, mono
export function wav(samples, rate) {
  const data = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const text = (o, s) => { for (let i = 0; i < s.length; i++) data.setUint8(o + i, s.charCodeAt(i)); };
  text(0, "RIFF"); data.setUint32(4, 36 + samples.length * 2, true); text(8, "WAVE");
  text(12, "fmt "); data.setUint32(16, 16, true); data.setUint16(20, 1, true); data.setUint16(22, 1, true);
  data.setUint32(24, rate, true); data.setUint32(28, rate * 2, true); data.setUint16(32, 2, true); data.setUint16(34, 16, true);
  text(36, "data"); data.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) data.setInt16(44 + i * 2, Math.max(-1, Math.min(1, samples[i])) * 32767, true);
  return new Blob([data.buffer], { type: "audio/wav" });
}

export function download(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = name;
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}
