// The phase vocoder the sound engine and the exporter share: the same streaming phase vocoder as the desktop app
// (src/core/audio_engine.py), so speed and pitch change instantly and slowing down keeps the pitch.

import { FFT, hann } from "./fft.js";

export const N = 2048, HOP = 512;

export class PhaseVocoder {
  constructor() {
    this.fft = new FFT(N);
    this.window = hann(N);
    this.omega = new Float64Array(N / 2 + 1);
    for (let k = 0; k <= N / 2; k++) this.omega[k] = (2 * Math.PI * HOP * k) / N;
    let sum = 0;
    for (let i = 0; i < N; i++) sum += this.window[i] * this.window[i];
    this.norm = HOP / sum;
    this.seg = new Float64Array(N);
    this.aRe = new Float64Array(N / 2 + 1); this.aIm = new Float64Array(N / 2 + 1);
    this.bRe = new Float64Array(N / 2 + 1); this.bIm = new Float64Array(N / 2 + 1);
    this.phase = new Float64Array(N / 2 + 1);
    this.re = new Float64Array(N / 2 + 1); this.im = new Float64Array(N / 2 + 1);
    this.frame = new Float64Array(N);
    this.block = new Float32Array(HOP);
    this.reset(0);
  }

  reset(position) {
    this.position = position;
    this.hasPhase = false;
    this.ola = new Float64Array(N);
  }

  spectrum(read, start, re, im) {
    read(start, this.seg);
    for (let i = 0; i < N; i++) this.seg[i] *= this.window[i];
    this.fft.rfft(this.seg, re, im);
  }

  next(read, rate) {
    const start = Math.floor(this.position);
    this.spectrum(read, start, this.aRe, this.aIm);
    this.spectrum(read, start + HOP, this.bRe, this.bIm);
    const bins = N / 2 + 1;
    if (!this.hasPhase) {
      for (let k = 0; k < bins; k++) this.phase[k] = Math.atan2(this.aIm[k], this.aRe[k]);
      this.hasPhase = true;
    }
    for (let k = 0; k < bins; k++) {
      const mag = Math.hypot(this.aRe[k], this.aIm[k]);
      this.re[k] = mag * Math.cos(this.phase[k]);
      this.im[k] = mag * Math.sin(this.phase[k]);
    }
    this.fft.irfft(this.re, this.im, this.frame);
    for (let k = 0; k < bins; k++) {
      let delta = Math.atan2(this.bIm[k], this.bRe[k]) - Math.atan2(this.aIm[k], this.aRe[k]) - this.omega[k];
      delta -= 2 * Math.PI * Math.round(delta / (2 * Math.PI));
      this.phase[k] += this.omega[k] + delta;
    }
    const ola = this.ola;
    for (let i = 0; i < N; i++) ola[i] += this.frame[i] * this.window[i];
    for (let i = 0; i < HOP; i++) this.block[i] = ola[i] * this.norm;
    ola.copyWithin(0, HOP);
    ola.fill(0, N - HOP);
    this.position += HOP * rate;
    return this.block;
  }
}
