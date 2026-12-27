// Two matrix products for leads.js, in WebAssembly SIMD (f32x4) when the browser has it, else plain JavaScript.
// The module is assembled here from its bytes (no build step, nothing downloaded):
//   gemm: out (M x N) = A (M x K) @ B.T (B: N x K), row-major, blocks of 2 x 4 rows, sums in float32 lanes
//   spmm: out (rows x N) = S @ B, S sparse rows (ptr, idx, val), B dense (K x N)
// Sums are in float32 (as numpy's float32 BLAS); the JavaScript fallback sums in float64.

const uleb = (v) => { const out = []; do { let b = v & 0x7f; v >>>= 7; if (v) b |= 0x80; out.push(b); } while (v); return out; };
const sleb = (v) => {
  const out = [];
  for (;;) {
    const b = v & 0x7f; v >>= 7;
    if ((v === 0 && !(b & 0x40)) || (v === -1 && (b & 0x40))) { out.push(b); return out; }
    out.push(b | 0x80);
  }
};
const get = (i) => [0x20, ...uleb(i)], set = (i) => [0x21, ...uleb(i)];
const i32 = (v) => [0x41, ...sleb(v)];
const ADD = 0x6a, MUL = 0x6c, SHL = 0x74, GE_U = 0x4f;
const BLOCK = [0x02, 0x40], LOOP = [0x03, 0x40], END = 0x0b;
const brIf = (d) => [0x0d, d], br = (d) => [0x0c, d];
const v128load = (off = 0) => [0xfd, 0x00, 4, ...uleb(off)], v128store = (off = 0) => [0xfd, 0x0b, 4, ...uleb(off)];
const vzero = [0xfd, 0x0c, ...new Array(16).fill(0)];
const FADD4 = [0xfd, 0xe4, 0x01], FMUL4 = [0xfd, 0xe6, 0x01], SPLAT = [0xfd, 0x13];
const lane = (l) => [0xfd, 0x1f, l];
const f32load = (off) => [0x2a, 2, ...uleb(off)], f32store = (off) => [0x38, 2, ...uleb(off)], i32load = (off) => [0x28, 2, ...uleb(off)];

function gemmBody() {
  // params a0 b1 out2 M3 N4 Kp5 add6; i32 locals rb7 i8 j9 k10 pa0 11 pa1 12 pb 13-16 po17 po18; v128 s 19-26 x0 27 x1 28 y 29
  const c = [];
  c.push(...get(5), ...i32(2), SHL, ...set(7), ...i32(0), ...set(8));
  c.push(...BLOCK, ...LOOP, ...get(8), ...get(3), GE_U, ...brIf(1));
  c.push(...get(0), ...get(8), ...get(7), MUL, ADD, ...set(11), ...get(11), ...get(7), ADD, ...set(12), ...i32(0), ...set(9));
  c.push(...BLOCK, ...LOOP, ...get(9), ...get(4), GE_U, ...brIf(1));
  c.push(...get(1), ...get(9), ...get(7), MUL, ADD, ...set(13));
  for (let q = 14; q <= 16; q++) c.push(...get(q - 1), ...get(7), ADD, ...set(q));
  for (let s = 19; s <= 26; s++) c.push(...vzero, ...set(s));
  c.push(...i32(0), ...set(10));
  c.push(...BLOCK, ...LOOP, ...get(10), ...get(7), GE_U, ...brIf(1));
  c.push(...get(11), ...get(10), ADD, ...v128load(), ...set(27), ...get(12), ...get(10), ADD, ...v128load(), ...set(28));
  for (let q = 0; q < 4; q++) {
    c.push(...get(13 + q), ...get(10), ADD, ...v128load(), ...set(29));
    c.push(...get(19 + q), ...get(27), ...get(29), ...FMUL4, ...FADD4, ...set(19 + q));
    c.push(...get(23 + q), ...get(28), ...get(29), ...FMUL4, ...FADD4, ...set(23 + q));
  }
  c.push(...get(10), ...i32(16), ADD, ...set(10), ...br(0), END, END);
  c.push(...get(2), ...get(8), ...get(4), MUL, ...get(9), ADD, ...i32(2), SHL, ADD, ...set(17));
  c.push(...get(17), ...get(4), ...i32(2), SHL, ADD, ...set(18));
  for (let r = 0; r < 2; r++) for (let q = 0; q < 4; q++) {
    const s = 19 + 4 * r + q, po = 17 + r;
    c.push(...get(po));
    c.push(...get(s), ...lane(0), ...get(s), ...lane(1), 0x92, ...get(s), ...lane(2), 0x92, ...get(s), ...lane(3), 0x92);
    c.push(...get(po), ...f32load(4 * q), 0x43, 0, 0, 0, 0, ...get(6), 0x1b, 0x92);
    c.push(...f32store(4 * q));
  }
  c.push(...get(9), ...i32(4), ADD, ...set(9), ...br(0), END, END);
  c.push(...get(8), ...i32(2), ADD, ...set(8), ...br(0), END, END, END);
  return [2, 12, 0x7f, 11, 0x7b, ...c];
}

function spmmBody() {
  // params ptr0 idx1 val2 B3 Nb4 rows5 out6; i32 locals i7 p8 end9 po10 pb11 j12; v128 w13
  const c = [];
  c.push(...i32(0), ...set(7));
  c.push(...BLOCK, ...LOOP, ...get(7), ...get(5), GE_U, ...brIf(1));
  c.push(...get(6), ...get(7), ...get(4), MUL, ADD, ...set(10));
  c.push(...i32(0), ...set(12), ...BLOCK, ...LOOP, ...get(12), ...get(4), GE_U, ...brIf(1));
  c.push(...get(10), ...get(12), ADD, ...vzero, ...v128store(), ...get(12), ...i32(16), ADD, ...set(12), ...br(0), END, END);
  c.push(...get(0), ...get(7), ...i32(2), SHL, ADD, ...i32load(0), ...set(8));
  c.push(...get(0), ...get(7), ...i32(2), SHL, ADD, ...i32load(4), ...set(9));
  c.push(...BLOCK, ...LOOP, ...get(8), ...get(9), GE_U, ...brIf(1));
  c.push(...get(2), ...get(8), ...i32(2), SHL, ADD, ...f32load(0), ...SPLAT, ...set(13));
  c.push(...get(3), ...get(1), ...get(8), ...i32(2), SHL, ADD, ...i32load(0), ...get(4), MUL, ADD, ...set(11));
  c.push(...i32(0), ...set(12), ...BLOCK, ...LOOP, ...get(12), ...get(4), GE_U, ...brIf(1));
  c.push(...get(10), ...get(12), ADD);
  c.push(...get(10), ...get(12), ADD, ...v128load(), ...get(13), ...get(11), ...get(12), ADD, ...v128load(), ...FMUL4, ...FADD4);
  c.push(...v128store(), ...get(12), ...i32(16), ADD, ...set(12), ...br(0), END, END);
  c.push(...get(8), ...i32(1), ADD, ...set(8), ...br(0), END, END);
  c.push(...get(7), ...i32(1), ADD, ...set(7), ...br(0), END, END, END);
  return [2, 6, 0x7f, 1, 0x7b, ...c];
}

function moduleBytes() {
  const section = (id, body) => [id, ...uleb(body.length), ...body];
  const vec = (items) => [...uleb(items.length), ...items.flat()];
  const name = (s) => [...uleb(s.length), ...[...s].map((ch) => ch.charCodeAt(0))];
  const types = section(1, vec([[0x60, 7, 0x7f, 0x7f, 0x7f, 0x7f, 0x7f, 0x7f, 0x7f, 0]]));
  const funcs = section(3, vec([[0], [0]]));
  const memory = section(5, vec([[0x00, 1]]));
  const exports = section(7, vec([[...name("mem"), 2, 0], [...name("gemm"), 0, 0], [...name("spmm"), 0, 1]]));
  const code = section(10, vec([gemmBody(), spmmBody()].map((b) => [...uleb(b.length), ...b])));
  return new Uint8Array([0x00, 0x61, 0x73, 0x6d, 1, 0, 0, 0, ...types, ...funcs, ...memory, ...exports, ...code]);
}

let wasm = null;
function kernels() {
  if (wasm !== null) return wasm;
  try {
    if (globalThis.LEADS_NO_SIMD) throw new Error("off");
    const inst = new WebAssembly.Instance(new WebAssembly.Module(moduleBytes()), {});
    wasm = inst.exports;
  } catch {
    wasm = false;
  }
  return wasm;
}

export function usingSimd() { return !!kernels(); }

function room(bytes) {
  const mem = wasm.mem;
  if (mem.buffer.byteLength < bytes) mem.grow(Math.ceil((bytes - mem.buffer.byteLength) / 65536));
  return new Float32Array(mem.buffer);
}

// out (M x N) = A (M x K) @ B.T (B: N x K). add: out +=.
export function gemmABt(A, B, M, N, K, out, add = false) {
  if (!kernels() || K < 4) return gemmJs(A, B, M, N, K, out, add);
  const Kp = (K + 3) & ~3, Mp = M + (M & 1), Np = (N + 3) & ~3;
  const aAt = 0, bAt = Mp * Kp, oAt = bAt + Np * Kp, total = oAt + Mp * Np;
  const f = room(total * 4);
  if (Kp === K) {
    f.set(A.length === M * K ? A : A.subarray(0, M * K), aAt);
    f.set(B.length === N * K ? B : B.subarray(0, N * K), bAt);
    f.fill(0, aAt + M * K, bAt);
    f.fill(0, bAt + N * K, oAt);
  } else {
    f.fill(0, 0, oAt);
    for (let i = 0; i < M; i++) f.set(A.subarray(i * K, (i + 1) * K), aAt + i * Kp);
    for (let j = 0; j < N; j++) f.set(B.subarray(j * K, (j + 1) * K), bAt + j * Kp);
  }
  if (add) {
    f.fill(0, oAt, total);
    for (let i = 0; i < M; i++) f.set(out.subarray(i * N, (i + 1) * N), oAt + i * Np);
  }
  wasm.gemm(aAt * 4, bAt * 4, oAt * 4, Mp, Np, Kp, add ? 1 : 0);
  if (Np === N) out.set(f.subarray(oAt, oAt + M * N));
  else for (let i = 0; i < M; i++) out.set(f.subarray(oAt + i * Np, oAt + i * Np + N), i * N);
  return out;
}

// out (rows x N) = S @ B, S = { ptr, idx, val, rows } (sparse rows), B: K x N
export function spmm(S, B, N, out) {
  if (!kernels()) return spmmJs(S, B, N, out);
  const { ptr, idx, rows } = S;
  if (!S.val32) S.val32 = Float32Array.from(S.val);
  const nnz = idx.length, K = B.length / N, Np = (N + 3) & ~3;
  const pAt = 0, iAt = rows + 1, vAt = iAt + nnz;
  const bAt = (vAt + nnz + 3) & ~3, oAt = bAt + K * Np, total = oAt + rows * Np;
  const f = room(total * 4);
  const ints = new Int32Array(f.buffer);
  ints.set(ptr, pAt);
  ints.set(idx, iAt);
  f.set(S.val32, vAt);
  if (Np === N) f.set(B, bAt);
  else { f.fill(0, bAt, oAt); for (let k = 0; k < K; k++) f.set(B.subarray(k * N, (k + 1) * N), bAt + k * Np); }
  wasm.spmm(pAt * 4, iAt * 4, vAt * 4, bAt * 4, Np * 4, rows, oAt * 4);
  if (Np === N) out.set(f.subarray(oAt, oAt + rows * N));
  else for (let i = 0; i < rows; i++) out.set(f.subarray(oAt + i * Np, oAt + i * Np + N), i * N);
  return out;
}

export function gemmJs(A, B, M, N, K, out, add = false) {
  let i = 0;
  for (; i + 1 < M; i += 2) {
    const a0 = i * K, a1 = a0 + K, o0 = i * N, o1 = o0 + N;
    let j = 0;
    for (; j + 3 < N; j += 4) {
      const b0 = j * K, b1 = b0 + K, b2 = b1 + K, b3 = b2 + K;
      let s00 = 0, s01 = 0, s02 = 0, s03 = 0, s10 = 0, s11 = 0, s12 = 0, s13 = 0;
      for (let k = 0; k < K; k++) {
        const x0 = A[a0 + k], x1 = A[a1 + k];
        const y0 = B[b0 + k], y1 = B[b1 + k], y2 = B[b2 + k], y3 = B[b3 + k];
        s00 += x0 * y0; s01 += x0 * y1; s02 += x0 * y2; s03 += x0 * y3;
        s10 += x1 * y0; s11 += x1 * y1; s12 += x1 * y2; s13 += x1 * y3;
      }
      if (add) {
        out[o0 + j] += s00; out[o0 + j + 1] += s01; out[o0 + j + 2] += s02; out[o0 + j + 3] += s03;
        out[o1 + j] += s10; out[o1 + j + 1] += s11; out[o1 + j + 2] += s12; out[o1 + j + 3] += s13;
      } else {
        out[o0 + j] = s00; out[o0 + j + 1] = s01; out[o0 + j + 2] = s02; out[o0 + j + 3] = s03;
        out[o1 + j] = s10; out[o1 + j + 1] = s11; out[o1 + j + 2] = s12; out[o1 + j + 3] = s13;
      }
    }
    for (; j < N; j++) {
      const b0 = j * K;
      let s0 = 0, s1 = 0;
      for (let k = 0; k < K; k++) { const y = B[b0 + k]; s0 += A[a0 + k] * y; s1 += A[a1 + k] * y; }
      if (add) { out[o0 + j] += s0; out[o1 + j] += s1; } else { out[o0 + j] = s0; out[o1 + j] = s1; }
    }
  }
  for (; i < M; i++) {
    const a0 = i * K, o0 = i * N;
    for (let j = 0; j < N; j++) {
      const b0 = j * K;
      let s = 0;
      for (let k = 0; k < K; k++) s += A[a0 + k] * B[b0 + k];
      if (add) out[o0 + j] += s; else out[o0 + j] = s;
    }
  }
  return out;
}

export function spmmJs(S, B, N, out) {
  const { ptr, idx, val, rows } = S;
  const acc = new Float64Array(N);
  for (let i = 0; i < rows; i++) {
    acc.fill(0);
    let p = ptr[i];
    const end = ptr[i + 1];
    for (; p + 3 < end; p += 4) {
      const w0 = val[p], w1 = val[p + 1], w2 = val[p + 2], w3 = val[p + 3];
      const o0 = idx[p] * N, o1 = idx[p + 1] * N, o2 = idx[p + 2] * N, o3 = idx[p + 3] * N;
      for (let j = 0; j < N; j++) acc[j] += w0 * B[o0 + j] + w1 * B[o1 + j] + w2 * B[o2 + j] + w3 * B[o3 + j];
    }
    for (; p < end; p++) {
      const w0 = val[p], o0 = idx[p] * N;
      for (let j = 0; j < N; j++) acc[j] += w0 * B[o0 + j];
    }
    const o = i * N;
    for (let j = 0; j < N; j++) out[o + j] = acc[j];
  }
  return out;
}
