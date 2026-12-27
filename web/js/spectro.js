import { FFT, hann } from "./fft.js";

// --- The spectrogram, as Demucs makes it (spec.py and HTDemucs._spec / _ispec) ---

function reflectPad(x, left, right) {
  const n = x.length, out = new Float32Array(n + left + right);
  out.set(x, left);
  for (let i = 1; i <= left; i++) out[left - i] = x[Math.min(n - 1, i)];
  for (let i = 1; i <= right; i++) out[left + n - 1 + i] = x[Math.max(0, n - 1 - i)];
  return out;
}

export class Spectro {
  constructor(nfft, hop) {
    this.n = nfft; this.hop = hop;
    this.fft = new FFT(nfft);
    this.window = hann(nfft);
    this.seg = new Float64Array(nfft);
    this.re = new Float64Array(nfft / 2 + 1); this.im = new Float64Array(nfft / 2 + 1);
    this.frame = new Float64Array(nfft);
  }

  // One channel of HTDemucs._spec: returns {re, im} as [bins (n/2), frames (le)] flattened bin-major.
  spec(x, le) {
    const n = this.n, hl = this.hop, pad = (hl / 2) * 3;
    const padded = reflectPad(x, pad, pad + le * hl - x.length);
    const centred = reflectPad(padded, n / 2, n / 2);           // torch.stft center=True, reflect
    const frames = 1 + Math.floor((centred.length - n) / hl);    // = le + 4
    const bins = n / 2, scale = 1 / Math.sqrt(n);                // normalized=True; last bin dropped
    const re = new Float32Array(bins * le), im = new Float32Array(bins * le);
    for (let t = 2; t < 2 + le && t < frames; t++) {
      const at = t * hl;
      for (let i = 0; i < n; i++) this.seg[i] = centred[at + i] * this.window[i];
      this.fft.rfft(this.seg, this.re, this.im);
      for (let k = 0; k < bins; k++) {
        re[k * le + (t - 2)] = this.re[k] * scale;
        im[k * le + (t - 2)] = this.im[k] * scale;
      }
    }
    return { re, im };
  }

  // HTDemucs._ispec for one channel: re/im [bins (n/2), le] -> `length` samples.
  ispec(re, im, le, length) {
    const n = this.n, hl = this.hop, pad = (hl / 2) * 3, bins = n / 2;
    const frames = le + 4;                                       // two empty frames either side
    const total = n + hl * (frames - 1);
    const out = new Float64Array(total), env = new Float64Array(total);
    const scale = Math.sqrt(n);
    for (let t = 0; t < frames; t++) {
      const src = t - 2;
      if (src < 0 || src >= le) {
        for (let i = 0; i < n; i++) env[t * hl + i] += this.window[i] * this.window[i];
        continue;
      }
      for (let k = 0; k < bins; k++) { this.re[k] = re[k * le + src] * scale; this.im[k] = im[k * le + src] * scale; }
      this.re[bins] = 0; this.im[bins] = 0;
      this.fft.irfft(this.re, this.im, this.frame);
      const at = t * hl;
      for (let i = 0; i < n; i++) {
        out[at + i] += this.frame[i] * this.window[i];
        env[at + i] += this.window[i] * this.window[i];
      }
    }
    const result = new Float32Array(length);
    const offset = n / 2 + pad;                                  // center=True trim, then HTDemucs's own pad
    for (let i = 0; i < length; i++) {
      const j = offset + i;
      result[i] = env[j] > 1e-11 ? out[j] / env[j] : 0;
    }
    return result;
  }
}
