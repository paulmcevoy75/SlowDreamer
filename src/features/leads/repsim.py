"""Third idea, "what repeats is backing": for every moment, find the K most similar moments elsewhere in the tune
(similarity measured on the backing track), and take the median of a lead track over those moments. The lead's line
differs each time so it drops out of the median; the backing chords are the same so they stay. That median is the
backing estimate inside the lead track, and it is moved to the backing. Sums are preserved.
usage: repsim.py run_dir out_dir donor lead [lead ...]      env K=30 STR=1 GAP=2 (s) CUT=a,b
"""
import os, sys
import numpy as np
import ts_spots as TS

run, out, donor, *leads = sys.argv[1:]
K = int(os.environ.get("K", "30")); STR = float(os.environ.get("STR", "1")); GAP = float(os.environ.get("GAP", "2"))
os.makedirs(out, exist_ok=True)
WIEN = float(os.environ.get("WIEN", "0"))
PCT = float(os.environ.get("PCT", "50"))     # 50 = median; higher removes more
names = [donor] + leads
x = {c: TS.load_stereo(f"{run}/{c}.mp3") for c in names}
n = min(v.shape[1] for v in x.values())
x = {c: v[:, :n] for c, v in x.items()}
if os.environ.get("CUT"):
    a, b = [int(float(t) * TS.SR2) for t in os.environ["CUT"].split(",")]
    x = {c: v[:, a:b] for c, v in x.items()}; n = b - a
S = {c: [TS.st(v[0]), TS.st(v[1])] for c, v in x.items()}
mag = {c: (np.abs(S[c][0]) + np.abs(S[c][1])) / 2 for c in names}
F, T = mag[donor].shape
# similarity features: backing track, log level in ~third-octave bands up to 5 kHz, a few frames of context
fr = np.arange(F) * TS.SR2 / TS.N2
edges = 60 * 2 ** (np.arange(0, 21) / 3.0)
B = np.stack([mag[donor][(fr >= lo) & (fr < hi)].sum(0) for lo, hi in zip(edges[:-1], edges[1:])])
B = np.log1p(30 * B / (B.max() + 1e-9))
ctx = 4
feat = np.concatenate([np.roll(B, s, axis=1) for s in range(-ctx, ctx + 1)], 0)
feat = feat - feat.mean(0, keepdims=True)
feat /= np.linalg.norm(feat, axis=0, keepdims=True) + 1e-9
gap = int(GAP * TS.FPS)
idx = np.zeros((T, K), np.int32); simv = np.zeros(T, np.float32)
for t0 in range(0, T, 1000):
    sim = feat[:, t0:t0 + 1000].T @ feat                      # (chunk, T)
    for i in range(sim.shape[0]):
        t = t0 + i
        sim[i, max(0, t - gap):t + gap + 1] = -2              # not its own neighbourhood
    part = np.argpartition(-sim, K, axis=1)[:, :K]
    idx[t0:t0 + 1000] = part
    simv[t0:t0 + 1000] = np.take_along_axis(sim, part, 1).mean(1)
print(f"mean similarity of the {K} matches: {simv.mean():.2f} (10th..90th pct {np.percentile(simv, 10):.2f}..{np.percentile(simv, 90):.2f})", flush=True)
add = [np.zeros((F, T), np.complex64) for _ in range(2)]
y = {}
for c in leads:
    m = mag[c]
    rep = np.zeros_like(m)
    for t0 in range(0, T, 400):
        rep[:, t0:t0 + 400] = np.percentile(m[:, idx[t0:t0 + 400]], PCT, axis=2)
    rep = np.minimum(rep, m)
    g = STR * rep / (m + 1e-9)                                 # share of each cell that is "repeating" = backing
    if WIEN:                                                   # sharper: lead-dominated cells kept whole, backing-dominated removed whole
        r2 = rep ** WIEN; l2 = np.maximum(m - rep, 0) ** WIEN
        g = STR * r2 / (r2 + l2 + 1e-12)
    y[c] = np.stack([TS.ist(S[c][ch] * (1 - g), n) for ch in range(2)])
    for ch in range(2):
        add[ch] += S[c][ch] * g
    step = int(10 * TS.FPS)
    e0 = (m ** 2).sum(0); e1 = ((m * (1 - g)) ** 2).sum(0)
    print(f"{c}: kept {100 * e1.sum() / e0.sum():.0f}% of its energy; kept per 10 s: "
          + " ".join(f"{i * 10}:{e1[i * step:(i + 1) * step].sum() / (e0[i * step:(i + 1) * step].sum() + 1e-12):.2f}" for i in range(T // step + 1) if i * step < T), flush=True)
BACK = float(os.environ.get("BACK", "0"))      # >0: in the backing, what exceeds this percentile of its matches does not repeat = lead leftover
give = 0
if BACK:
    m = mag[donor]
    rep = np.zeros_like(m)
    for t0 in range(0, T, 400):
        rep[:, t0:t0 + 400] = np.percentile(m[:, idx[t0:t0 + 400]], BACK, axis=2)
    BH = float(os.environ.get("BACKHI", "0"))                   # >0: use this (lower) percentile above ~BXF Hz, where the backing has little of its own
    if BH:
        BXF = float(os.environ.get("BXF", "1200"))
        wf = np.clip(np.log2((np.arange(m.shape[0]) * TS.SR2 / TS.N2 + 1e-9) / (BXF / 1.5)) / np.log2(2.25), 0, 1).astype(np.float32)[:, None]
        rh = np.zeros_like(m)
        for t0 in range(0, T, 400):
            rh[:, t0:t0 + 400] = np.percentile(m[:, idx[t0:t0 + 400]], BH, axis=2)
        rep = rep * (1 - wf) + rh * wf
    BW = float(os.environ.get("BWIEN", "2"))
    l2 = np.maximum(m - rep, 0) ** BW
    give = (float(os.environ.get("BSTR", "1")) * l2 / (l2 + np.minimum(rep, m) ** BW + 1e-12)).astype(np.float32)
    w1 = int(TS.FPS)
    lev = np.stack([np.convolve((mag[c] ** 2).sum(0), np.ones(w1) / w1, mode="same") for c in leads])
    who = lev.argmax(0)                                         # the lead that is soloing gets it
    BG = float(os.environ.get("BGATE", "0"))                    # >0: act only while a lead is playing (level vs its own 90th pct)
    if BG:
        amp = np.sqrt(lev); rel = (amp / (np.percentile(amp, 90, axis=1, keepdims=True) + 1e-12)).max(0)
        gate = np.clip(rel / BG, 0, 1).astype(np.float32)
        give = give * gate[None, :]
        print(f"gate: open (>0.5) {100 * (gate > 0.5).mean():.0f}% of the time", flush=True)
    step = int(10 * TS.FPS)
    e0 = (m ** 2).sum(0); e1 = ((m * (1 - give)) ** 2).sum(0)
    print(f"{donor}: kept {100 * e1.sum() / e0.sum():.0f}% of its energy; kept per 10 s: "
          + " ".join(f"{i * 10}:{e1[i * step:(i + 1) * step].sum() / (e0[i * step:(i + 1) * step].sum() + 1e-12):.2f}" for i in range(T // step + 1) if i * step < T), flush=True)
    for j, c in enumerate(leads):
        sel = (who == j)[None, :]
        y[c] = y[c] + np.stack([TS.ist(S[donor][ch] * give * sel, n) for ch in range(2)])
y[donor] = np.stack([TS.ist(S[donor][ch] * (1 - give) + add[ch], n) for ch in range(2)])
if not os.environ.get("NOSAVE"):
    for c in names:
        TS.save_stereo(os.path.join(out, f"{c}.mp3"), y[c])
print("done", flush=True)
