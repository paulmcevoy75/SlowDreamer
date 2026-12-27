// A plain radix-2 FFT for real signals, used by the sound engine (2048 points) and the splitter (4096 points).
// rfft(input) fills re/im with the n/2 + 1 bins; irfft(re, im, out) gives back n samples (with the 1/n, like numpy).

export class FFT {
  constructor(n) {
    this.n = n;
    this.levels = Math.log2(n) | 0;
    if (1 << this.levels !== n) throw new Error("FFT size must be a power of 2");
    this.cos = new Float64Array(n / 2);
    this.sin = new Float64Array(n / 2);
    for (let i = 0; i < n / 2; i++) {
      this.cos[i] = Math.cos((2 * Math.PI * i) / n);
      this.sin[i] = Math.sin((2 * Math.PI * i) / n);
    }
    this.rev = new Uint32Array(n);
    for (let i = 0; i < n; i++) {
      let r = 0;
      for (let b = 0; b < this.levels; b++) r |= ((i >> b) & 1) << (this.levels - 1 - b);
      this.rev[i] = r;
    }
    this.xr = new Float64Array(n);
    this.xi = new Float64Array(n);
  }

  // In place on this.xr / this.xi. sign -1 forward, +1 inverse (no scaling).
  _run(sign) {
    const n = this.n, xr = this.xr, xi = this.xi, rev = this.rev;
    for (let i = 0; i < n; i++) {
      const j = rev[i];
      if (j > i) {
        let t = xr[i]; xr[i] = xr[j]; xr[j] = t;
        t = xi[i]; xi[i] = xi[j]; xi[j] = t;
      }
    }
    for (let size = 2; size <= n; size <<= 1) {
      const half = size >> 1, step = n / size;
      for (let start = 0; start < n; start += size) {
        for (let k = 0; k < half; k++) {
          const wr = this.cos[k * step], wi = sign * this.sin[k * step];
          const a = start + k, b = a + half;
          const tr = xr[b] * wr - xi[b] * wi;
          const ti = xr[b] * wi + xi[b] * wr;
          xr[b] = xr[a] - tr; xi[b] = xi[a] - ti;
          xr[a] += tr; xi[a] += ti;
        }
      }
    }
  }

  rfft(input, re, im) {
    const n = this.n;
    for (let i = 0; i < n; i++) { this.xr[i] = input[i]; this.xi[i] = 0; }
    this._run(-1);
    for (let k = 0; k <= n / 2; k++) { re[k] = this.xr[k]; im[k] = this.xi[k]; }
  }

  irfft(re, im, out) {
    const n = this.n, half = n / 2;
    for (let k = 0; k <= half; k++) { this.xr[k] = re[k]; this.xi[k] = im[k]; }
    for (let k = 1; k < half; k++) { this.xr[n - k] = re[k]; this.xi[n - k] = -im[k]; }
    this.xi[0] = 0; this.xi[half] = 0;
    this._run(1);
    for (let i = 0; i < n; i++) out[i] = this.xr[i] / n;
  }
}

export function hann(n) {
  const w = new Float64Array(n);
  for (let i = 0; i < n; i++) w[i] = 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / n);
  return w;
}
