"""Does more example material fix the spot-guided split? Practice mixes with known parts.

Each trial: two instruments, each from ONE recording; an example of E seconds from one region of that recording, a
10 s test stretch from a different region. Methods:
  sf   = smooth overtone map + note shape (what ts_spots uses)
  nmf  = K plain spectral templates learned from the example
  both = the two together for each instrument
Run: COUNT=6 python ts_len.py
"""
import os, time
import numpy as np
os.environ.setdefault("KL", "16")
import ts_scratch as S

ES = [float(v) for v in os.environ.get("ES", "1.5,5,20").split(",")]
K = int(os.environ.get("K", "40"))
COUNT = int(os.environ.get("COUNT", "6"))
TEST = 10.0
C = S.combs(40, 96)


def nmf_templates(V, k, rng, iters=100):
    W = rng.random((V.shape[0], k)).astype(np.float32) + 0.1
    H = rng.random((k, V.shape[1])).astype(np.float32) + 0.1
    for _ in range(iters):
        R = V / (W @ H + S.EPS)
        H *= (W.T @ R) / (W.sum(0)[:, None] + S.EPS)
        R = V / (W @ H + S.EPS)
        W *= (R @ H.T) / (H.sum(1)[None] + S.EPS)
        W /= W.sum(0, keepdims=True) + S.EPS
    return W


def fit_fixed(V, groups, rng, iters=120, lam=0.0, adapt=0):
    """groups: per instrument a list of pieces, each ('W', W) or ('sf', Cmap, a, k). Returns per-instrument models."""
    pieces = [(gi, p) for gi, g in enumerate(groups) for p in g]
    Ws = [p[1] if p[0] == "W" else (S.B @ p[2])[:, None] * p[1] for _g, p in pieces]
    ks = [None if p[0] == "W" else p[3] for _g, p in pieces]
    Hs = [rng.random((W.shape[1], V.shape[1])).astype(np.float32) + 0.1 for W in Ws]
    G = lambda i: Hs[i] if ks[i] is None else S._conv(Hs[i], ks[i])
    MONO = int(os.environ.get("MONO", "0"))   # >0: a harmonic map may sound at most this many notes at once (single-line lead playing)
    for _it in range(iters):
        if MONO and _it in (40, 80):
            for i in range(len(Ws)):
                if ks[i] is not None:
                    H = Hs[i]
                    top = np.argsort(H, axis=0)[-MONO:]
                    keep = np.zeros(H.shape, bool)
                    for d in range(-S.STEPS, S.STEPS + 1):          # a semitone either side, for bends and vibrato
                        np.put_along_axis(keep, np.clip(top + d, 0, H.shape[0] - 1), True, axis=0)
                    H *= keep
        R = V / (sum(W @ G(i) for i, W in enumerate(Ws)) + S.EPS)
        for i, W in enumerate(Ws):
            WR = W.T @ R
            if ks[i] is None:
                Hs[i] *= WR / (W.sum(0)[:, None] + S.EPS)
            else:
                Hs[i] *= S._corr(WR, ks[i]) / (W.sum(0)[:, None] * ks[i].sum() * (1 + lam) + S.EPS)
    for _ in range(adapt):   # let the plain templates follow the mix a little (activations too)
        R = V / (sum(W @ G(i) for i, W in enumerate(Ws)) + S.EPS)
        for i, W in enumerate(Ws):
            if ks[i] is None:
                Hs[i] *= (W.T @ R) / (W.sum(0)[:, None] + S.EPS)
        R = V / (sum(W @ G(i) for i, W in enumerate(Ws)) + S.EPS)
        for i in range(len(Ws)):
            if ks[i] is None:
                W = Ws[i] * (R @ Hs[i].T) / (Hs[i].sum(1)[None] + S.EPS)
                Ws[i] = W / (W.sum(0, keepdims=True) + S.EPS)
    out = [0] * len(groups)
    for i, (gi, _p) in enumerate(pieces):
        out[gi] = out[gi] + Ws[i] @ G(i)
    return out


def main():
    start = time.time()
    mat = S.material()
    rng = np.random.default_rng(11)
    need = int((max(ES) + TEST + 1) * S.SR)
    longs = {c: [a for a in mat[c] if len(a) >= need] for c in ("sax", "guitar", "piano")}
    print({c: (len(mat[c]), len(longs[c])) for c in longs}, "recordings (all, long enough)", flush=True)
    rows = {}
    for kind in [("sax", "guitar"), ("sax", "piano"), ("guitar", "piano")]:
        if any(len(longs[c]) == 0 for c in kind):
            print("skip", kind, flush=True)
            continue
        for j in range(COUNT):
            test, pool = {}, {}
            for c in kind:
                a = longs[c][rng.integers(len(longs[c]))]
                n = int(TEST * S.SR)
                st = rng.integers(0, len(a) - need + 1)
                seg = np.asarray(a[st:st + need], np.float32)
                seg = seg / (np.sqrt(np.mean(seg ** 2)) + 1e-8) * 0.08
                test[c], pool[c] = seg[:n], seg[n + S.SR // 2:]        # example pool starts 0.5 s after the test part
            mix = sum(test.values())
            Z = S.spec(mix)
            V = np.abs(Z)
            for E in ES:
                models = {}
                for c in kind:
                    Ve = np.abs(S.spec(pool[c][:int(E * S.SR)]))
                    r = np.random.default_rng(j)
                    a_k = S.seed_env(Ve, np.arange(Ve.shape[1]), C, r)
                    models[c] = {"sf": [("sf", C, *a_k)], "nmf": [("W", nmf_templates(Ve, min(K, max(4, Ve.shape[1] // 3)), r))]}
                    models[c]["both"] = models[c]["sf"] + models[c]["nmf"]
                for meth in ("sf", "nmf", "both"):
                    parts = fit_fixed(V, [models[c][meth] for c in kind], np.random.default_rng(j))
                    tot = sum(parts) + S.EPS
                    for c, p in zip(kind, parts):
                        est = S.unspec(Z * p / tot, len(mix))
                        rows.setdefault((meth, E, c), []).append(S.si_sdr(est, test[c]) - S.si_sdr(mix, test[c]))
            print(f"{'+'.join(kind)} {j + 1}/{COUNT} {time.time() - start:.0f} s", flush=True)
    print("gain in dB over doing nothing (mean over trials)")
    for meth in ("sf", "nmf", "both"):
        for E in ES:
            line = "  ".join(f"{c} {np.mean(rows[(meth, E, c)]):+5.1f}" for c in ("sax", "guitar", "piano") if (meth, E, c) in rows)
            print(f"{meth:5s} E={E:4.1f} s   {line}", flush=True)
    print(f"done in {time.time() - start:.0f} s", flush=True)


if __name__ == "__main__":
    main()
