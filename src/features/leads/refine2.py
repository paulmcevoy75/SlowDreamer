"""Second pass, "follow the notes": track the single line each lead plays (from its own first-pass track), then
  TAKE: pull what sits on that line's harmonics out of the donor track into the lead (lead bleed in the backing/piano)
  KEEP: push what sits between the harmonics of the lead track out to the donor (backing chords in the lead track)
Everything still adds up to the same total.
usage: refine.py run_dir out_dir donor lead:fmin:fmax [lead:fmin:fmax ...]     env TAKE=0.8 KEEP=0.8
"""
import os, sys
import numpy as np
import ts_spots as TS

from scipy.signal import stft, istft
run, out, donor, *specs = sys.argv[1:]
NF = int(os.environ.get("NF", "4096")); HF = NF // 4; WS = 4096 / NF      # WS: how much coarser the bins are than the first pass
def st(v):
    return stft(v, TS.SR2, nperseg=NF, noverlap=NF - HF)[2].astype(np.complex64)
def ist(Z, n):
    return istft(Z, TS.SR2, nperseg=NF, noverlap=NF - HF)[1][:n].astype(np.float32)
FPSR = TS.SR2 / HF
TAKE = float(os.environ.get("TAKE", "0.8")); KEEP = float(os.environ.get("KEEP", "0.8"))
os.makedirs(out, exist_ok=True)
leads = [(s.split(":")[0], float(s.split(":")[1]), float(s.split(":")[2])) for s in specs]
names = [donor] + [l[0] for l in leads]
x = {c: TS.load_stereo(f"{run}/{c}.mp3") for c in names}
n = min(v.shape[1] for v in x.values())
x = {c: v[:, :n] for c, v in x.items()}
if os.environ.get("CUT"):                                      # "a,b" seconds: quick test on that stretch
    a, b = [int(float(t) * TS.SR2) for t in os.environ["CUT"].split(",")]
    x = {c: v[:, a:b] for c, v in x.items()}; n = b - a
ONS = int(os.environ.get("ONS", "2"))          # frames passed whole either side of a note's start (0 = off)
CHLOUD = float(os.environ.get("CHLOUD", "0.5")); CHEXP = float(os.environ.get("CHEXP", "0.5"))   # lead chords: loud but not one line
SIG = float(os.environ.get("SIG", "1"))        # comb width scale (<1 = tighter)


def monomag(c):                     # one channel at a time, to keep memory low
    m = np.abs(st(x[c][0]))
    m += np.abs(st(x[c][1]))
    return m / 2


dm = monomag(donor)
F, T = dm.shape
freqs = np.arange(F) * TS.SR2 / NF
lowb = int(5000 / (TS.SR2 / NF))


def track(mag, fmin, fmax):
    grid = fmin * 2 ** (np.arange(0, int(60 * np.log2(fmax / fmin)) + 1) / 60)
    fl = freqs[:lowb, None]
    K = np.zeros((lowb, len(grid)), np.float32)
    for h in range(1, 11):
        c = h * grid[None]
        sig = 8 * WS + 0.004 * c
        ok = c < 4900
        K += ok * h ** -0.5 * np.exp(-0.5 * ((fl - c) / sig) ** 2)
        c2 = (h - 0.5) * grid[None]
        K -= ok * 0.5 * h ** -0.5 * np.exp(-0.5 * ((fl - c2) / sig) ** 2)      # between the harmonics: counts against (octave-down guard)
    sal = K.T @ np.sqrt(mag[:lowb])
    sal = sal / (np.abs(sal).max(0, keepdims=True) + 1e-9)
    G = len(grid)
    pen = np.minimum(0.015 / WS * np.abs(np.arange(G)[:, None] - np.arange(G)[None]), 0.4).astype(np.float32)
    score = sal[:, 0].copy(); back = np.zeros((G, T), np.int16)
    for t in range(1, T):
        m = score[None] - pen
        back[:, t] = m.argmax(1)
        score = m.max(1) + sal[:, t]
    path = np.zeros(T, int); path[-1] = int(score.argmax())
    for t in range(T - 1, 0, -1):
        path[t - 1] = back[path[t], t]
    e = (mag ** 2).sum(0)
    raw = (K.T @ np.sqrt(mag[:lowb]))[path, np.arange(T)]
    voiced = (e > float(os.environ.get("VGATE", "0.1")) * np.percentile(e, 90)) & (raw > 0.25 * np.percentile(raw, 90))
    voiced = np.convolve(voiced.astype(float), np.ones(int(5 * WS)), mode="same") > 0      # keep the attacks either side
    return grid[path], voiced, path


def comb_mask(f0, voiced):
    M = np.zeros((F, T), np.float32)
    idx = np.where(voiced)[0]
    for i0 in range(0, len(idx), 1000):
        ii = idx[i0:i0 + 1000]
        m = np.zeros((F, len(ii)), np.float32)
        for h in range(1, int(9000 / f0[ii].min()) + 1):
            c = h * f0[ii][None]
            sig = SIG * (10 * WS + 0.006 * c)
            m = np.maximum(m, np.exp(-0.5 * ((freqs[:, None] - c) / sig) ** 2) * (c < 9000))
        hi = freqs > 9000
        m[hi] = 0.5
        M[:, ii] = m
    return M


masks = {}; frees = {}; softs = {}; lev = {}
ONSB = int(os.environ.get("ONSB", "0"))        # with REP: at a lead note's start, take the broadband excess for this many frames either side
onsb = np.zeros(T, bool)
DOM = float(os.environ.get("DOM", "0"))      # >0: a lead only counts where its own track is at least DOM x the loudest lead's (about 1 s average)
OFL = float(os.environ.get("OFL", "0.6"))     # least kept around a note change
for c, fmin, fmax in leads:
    mag = monomag(c)
    f0, v, path = track(mag, fmin, fmax)
    masks[c] = comb_mask(f0, v)
    on, off = masks[c][:lowb, v] > 0.5, masks[c][:lowb, v] < 0.05
    d_on = (dm[:lowb, v] ** 2 * on).sum() / (on.sum() + 1); d_off = (dm[:lowb, v] ** 2 * off).sum() / (off.sum() + 1)
    l_on = (mag[:lowb, v] ** 2 * on).sum(); l_all = (mag[:lowb, v] ** 2).sum()
    print(f"{c}: voiced {v.mean():.2f} of the time, median note {np.median(f0[v]):.0f} Hz; "
          f"{donor} on-note vs between-notes level {10 * np.log10(d_on / (d_off + 1e-12)):+.1f} dB; "
          f"{c} track: {100 * (1 - l_on / l_all):.0f}% of its energy is between its own notes", flush=True)
    # frames where the lead track passes whole: note starts, and loud stretches that are not a single line (the lead's chords)
    free = np.zeros(T, bool)
    soft = np.zeros(T, bool)
    if ONS:
        chg = np.zeros(T, bool); chg[1:] = (np.abs(np.diff(path)) >= 3) | (v[1:] & ~v[:-1])
        soft = np.convolve(chg.astype(float), np.ones(int(2 * ONS * WS) + 1), mode="same") > 0
        print(f"{c}: {int(chg.sum())} note changes, {soft.mean() * 100:.0f}% of frames softened", flush=True)
    softs[c] = soft
    if ONSB:
        chg2 = np.zeros(T, bool); chg2[1:] = (np.abs(np.diff(path)) >= 3) | (v[1:] & ~v[:-1])
        onsb |= np.convolve(chg2.astype(float), np.ones(2 * ONSB + 1), mode="same") > 0
    if CHLOUD > 0:
        w = np.ones(int(13 * WS)) / int(13 * WS)
        e_all = (mag[:lowb] ** 2).sum(0); e_on = (mag[:lowb] ** 2 * (masks[c][:lowb] > 0.5)).sum(0)
        el = np.convolve(e_all, w, mode="same"); ef = np.convolve(e_on, w, mode="same") / (el + 1e-12)
        ch = (el > CHLOUD * np.percentile(el, 90)) & (ef < CHEXP)
        ch = np.convolve(ch.astype(float), np.ones(int(13 * WS)), mode="same") > 0
        step = int(10 * FPSR)
        print(f"{c}: loud-but-not-one-line frames {ch.mean() * 100:.0f}%; per 10 s: "
              + " ".join(f"{i * 10}:{ch[i * step:(i + 1) * step].mean():.2f}" for i in range(T // step + 1) if i * step < T), flush=True)
        print(f"{c}: on-line fraction per 10 s: "
              + " ".join(f"{i * 10}:{ef[i * step:(i + 1) * step].mean():.2f}" for i in range(T // step + 1) if i * step < T), flush=True)
        print(f"{c}: level per 10 s (vs 90th pct): "
              + " ".join(f"{i * 10}:{el[i * step:(i + 1) * step].mean() / np.percentile(el, 90):.2f}" for i in range(T // step + 1) if i * step < T), flush=True)
        free |= ch
    frees[c] = free
    w1 = int(FPSR); lev[c] = np.convolve((mag ** 2).sum(0), np.ones(w1) / w1, mode="same")
    del mag, on, off
REP = float(os.environ.get("REP", "0"))        # >0: TAKE only what exceeds this percentile of the donor's similar moments (what does not repeat)
FILL = float(os.environ.get("FILL", "0"))      # >0: frames where the donor falls below FILL x its repeating level get refilled from the leads (dropped beats)
exc = None; fillto = None
if REP or FILL:
    edges = 60 * 2 ** (np.arange(0, 21) / 3.0)
    B = np.stack([dm[(freqs >= lo) & (freqs < hi)].sum(0) for lo, hi in zip(edges[:-1], edges[1:])])
    B = np.log1p(30 * B / (B.max() + 1e-9))
    ctx = int(os.environ.get("RCTX", "8"))
    feat = np.concatenate([np.roll(B, s_, axis=1) for s_ in range(-ctx, ctx + 1)], 0)
    feat = feat - feat.mean(0, keepdims=True); feat /= np.linalg.norm(feat, axis=0, keepdims=True) + 1e-9
    gap = int(2 * FPSR); RK = 30
    idx = np.zeros((T, RK), np.int32)
    for t0 in range(0, T, 1000):
        sim = feat[:, t0:t0 + 1000].T @ feat
        for i in range(sim.shape[0]):
            t = t0 + i; sim[i, max(0, t - gap):t + gap + 1] = -2
        idx[t0:t0 + 1000] = np.argpartition(-sim, RK, axis=1)[:, :RK]
    rp = np.zeros_like(dm); r50 = np.zeros_like(dm)
    for t0 in range(0, T, 300):
        q = np.percentile(dm[:, idx[t0:t0 + 300]], [REP or 50, 50], axis=2)
        rp[:, t0:t0 + 300] = q[0]; r50[:, t0:t0 + 300] = q[1]
    if REP:
        l2 = np.maximum(dm - rp, 0) ** 2
        exc = (l2 / (l2 + np.minimum(rp, dm) ** 2 + 1e-12)).astype(np.float32)
    if FILL:
        ed = (dm ** 2).sum(0); er = (r50 ** 2).sum(0)
        hole = ed < FILL ** 2 * er
        hole = np.convolve(hole.astype(float), np.ones(3), mode="same") > 0
        fillto = np.where(hole[None, :], np.maximum(r50 - dm, 0), 0).astype(np.float32)
        print(f"fill: {int(hole.sum())} hole frames ({100 * hole.mean():.1f}%) at s: " + " ".join(f"{t / FPSR:.1f}" for t in np.where(hole & ~np.roll(hole, 1))[0][:40]), flush=True)
    del rp, r50, feat, B
del dm
if DOM:
    top = np.max(np.stack(list(lev.values())), 0)
    for c in masks:
        off = lev[c] < DOM * top
        masks[c][:, off] = 0
        print(f"{c}: counted in {100 * (1 - off.mean()):.0f}% of frames", flush=True)
tot = np.clip(sum(masks.values()), 1e-6, None)
give = np.minimum(tot, 1.0)
if exc is not None:
    if os.environ.get("REPCOMB", "1") == "1":                  # 1: the comb itself only takes what does not repeat; 0: comb takes all, only note starts use the excess
        give = give * exc
    if ONSB: give[:, onsb] = np.maximum(give[:, onsb], exc[:, onsb])
give = (TAKE * give).astype(np.float32)
lsum = None
if fillto is not None:
    lsum = sum(monomag(c) for c, _a, _b in leads) + 1e-9
    fg = np.clip(fillto / lsum, 0, 1).astype(np.float32)        # share of the leads that goes back to the donor in hole frames
y = {c: np.zeros((2, n), np.float32) for c in names}
for ch in range(2):
    D = st(x[donor][ch])
    Dn = D * (1 - give)
    for c, _a, _b in leads:
        L = st(x[c][ch])
        M = masks[c]
        keep = ((1 - KEEP) + KEEP * M).astype(np.float32)          # in unvoiced frames M = 0: the lead is not playing
        keep[:, softs[c]] = np.maximum(keep[:, softs[c]], OFL)
        keep[:, frees[c]] = 1
        Dn += L * (1 - keep)
        L = L * keep + D * (give * M / tot)
        if fillto is not None:
            Dn += L * fg; L = L * (1 - fg)
        y[c][ch] = ist(L, n)
        del L, keep
    y[donor][ch] = ist(Dn, n)
    del D, Dn
for c in names:
    print(f"{c}: level change {10 * np.log10((y[c] ** 2).sum() / ((x[c] ** 2).sum() + 1e-12)):+.1f} dB", flush=True)
    TS.save_stereo(os.path.join(out, f"{c}.mp3"), y[c])
print("done", flush=True)
