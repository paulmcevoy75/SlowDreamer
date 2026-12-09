"""Spot-guided division of one Demucs part into named instruments (general: any instruments, any part).

The player clicks spots where one instrument plays alone. Each instrument's map (overtone envelope + note shape,
from ts_scratch) is learned from its spots; optional stereo-position cue learned from the same spots. Masks are
applied to the part's own full-rate stereo sound; the outputs add up exactly to the part; no cell is cut by more
than FLOOR dB.

Run:  python ts_spots.py OUT_DIR PART.mp3 sax=29.0,101.5 guitar=23.0,52.0
      spot = start seconds, or start:length (default length SPOTLEN=1.5)
Env:  FLOOR=15 (dB, 0 = none)  POW=1  PAN=1 (use stereo position if the spots differ)  HOLDOUT=1 (keep each
      instrument's last spot out of learning and report leak there)  KL=16  LO=40  ITERS=120
"""
import os, sys, time, subprocess
import numpy as np
os.environ.setdefault("KL", "16")
import ts_scratch as S
from scipy.signal import stft, istft

SR2, N2, H2 = 44100, 4096, 1024            # same bin spacing and frame timing as the model's 22050/2048/512
NLOW = S.NFFT // 2 + 1                     # bins the model sees (up to 11 kHz)
FLOOR = float(os.environ.get("FLOOR", "15"))
POW = float(os.environ.get("POW", "1"))
PAN = os.environ.get("PAN", "1") == "1"
HOLDOUT = os.environ.get("HOLDOUT", "1") == "1"
SPOTLEN = float(os.environ.get("SPOTLEN", "1.5"))
LO = float(os.environ.get("LO", "40"))
FPS = SR2 / H2
EXCL = float(os.environ.get("EXCL", "0"))    # >0: a note (pitch, time) is pushed to belong to one instrument
TEMPL = int(os.environ.get("TEMPL", "0"))      # >0: add this many plain spectral templates per instrument (learned from its spots)
RANGE = os.environ.get("RANGE", "")          # "a,b" seconds: work on that stretch only (quick tests)


def _blur(G):
    """Box blur over about a semitone of pitch and 0.2 s of time."""
    from scipy.ndimage import uniform_filter
    return uniform_filter(G, size=(S.STEPS + 1, 9), mode="nearest")


def fit_x(V, maps, iters, rng):
    """Like S.fit with fixed maps, plus note-level exclusivity between instruments (same pitch grid for all)."""
    Hs = [rng.random((m[0].shape[1], V.shape[1])).astype(np.float32) + 0.1 for m in maps]
    Wf = rng.random((V.shape[0], S.FREE)).astype(np.float32) + 0.1
    Hf = rng.random((S.FREE, V.shape[1])).astype(np.float32) + 0.1
    Ws = [(S.B @ m[1])[:, None] * m[0] for m in maps]
    ks = [m[2] for m in maps]
    G = lambda i: Hs[i] if ks[i] is None else S._conv(Hs[i], ks[i])
    for it in range(iters):
        R = V / (sum(W @ G(i) for i, W in enumerate(Ws)) + Wf @ Hf + S.EPS)
        for i, W in enumerate(Ws):
            WR = W.T @ R
            if ks[i] is None:
                Hs[i] *= WR / (W.sum(0)[:, None] + S.EPS)
            else:
                Hs[i] *= S._corr(WR, ks[i]) / (W.sum(0)[:, None] * ks[i].sum() + S.EPS)
        Hf *= (Wf.T @ R) / (Wf.sum(0)[:, None] + S.EPS)
        R = V / (sum(W @ G(i) for i, W in enumerate(Ws)) + Wf @ Hf + S.EPS)
        Wf *= (R @ Hf.T) / (Hf.sum(1)[None] + S.EPS)
        Wf /= Wf.sum(0, keepdims=True) + S.EPS
        if EXCL > 0 and it >= iters // 3 and it % 4 == 0 and it < iters - 4:
            E = [_blur(G(i) * Ws[i].sum(0)[:, None]) for i in range(len(maps))]
            tot = sum(E) + S.EPS
            for i in range(len(maps)):
                Hs[i] *= (len(maps) * E[i] / tot).clip(0, 1.5) ** EXCL
    return [W @ G(i) for i, W in enumerate(Ws)], Wf @ Hf


SEMILAM = float(os.environ.get("SEMILAM", "0"))
UNDER = os.environ.get("UNDER", "")          # name of an instrument that plays under the others' examples (e.g. piano comping)


def nmf_semi(V, Wf, k, rng, iters=100):
    """k new templates for V while the fixed templates Wf (another instrument) explain what they can."""
    kf = Wf.shape[1]
    W = rng.random((V.shape[0], k)).astype(np.float32) + 0.1
    H = rng.random((kf + k, V.shape[1])).astype(np.float32) + 0.1
    for _ in range(iters):
        Wa = np.hstack([Wf, W])
        R = V / (Wa @ H + S.EPS)
        H *= (Wa.T @ R) / (Wa.sum(0)[:, None] + S.EPS)
        H[:kf] /= 1 + SEMILAM                                    # hold the under-instrument back: it is the quiet one here
        R = V / (Wa @ H + S.EPS)
        W *= (R @ H[kf:].T) / (H[kf:].sum(1)[None] + S.EPS)
        W /= W.sum(0, keepdims=True) + S.EPS
    return W


def load_stereo(path):
    raw = subprocess.run([os.environ.get("SD_FFMPEG", "ffmpeg"), "-v", "error", "-i", path, "-vn", "-ac", "2", "-ar", str(SR2), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, 2).T.copy()


def save_stereo(path, x):
    subprocess.run([os.environ.get("SD_FFMPEG", "ffmpeg"), "-v", "error", "-y", "-f", "f32le", "-ar", str(SR2), "-ac", "2", "-i", "-", "-b:a", "256k", path],
                   input=np.ascontiguousarray(x.T.astype(np.float32)).tobytes(), check=True)


def st(x):
    return stft(x, SR2, nperseg=N2, noverlap=N2 - H2)[2].astype(np.complex64)


def ist(Z, n):
    return istft(Z, SR2, nperseg=N2, noverlap=N2 - H2)[1][:n].astype(np.float32)


def parse(pairs):
    inst = {}
    for p in pairs:
        name, spots = p.split("=", 1)
        out = []
        for s in spots.split(","):
            t, _, ln = s.partition(":")
            out.append((float(t), float(ln) if ln else SPOTLEN))
        inst[name] = out
    return inst


def frames_of(spots, T):
    return np.concatenate([np.arange(int(t * FPS), min(T, int((t + ln) * FPS))) for t, ln in spots])


def main():
    start = time.time()
    out_dir, path, *pairs = sys.argv[1:]
    os.makedirs(out_dir, exist_ok=True)
    inst = parse(pairs)
    names = list(inst)
    rng = np.random.default_rng(1)
    x = load_stereo(path)
    if RANGE:
        a, b = (float(v) for v in RANGE.split(","))
        x = x[:, int(a * SR2):int(b * SR2)]
        inst = {c: [(t - a, ln) for t, ln in sp] for c, sp in inst.items()}
    n = x.shape[1]
    ZL, ZR = st(x[0]), st(x[1])
    T = ZL.shape[1]
    V = np.abs((ZL[:NLOW] + ZR[:NLOW]) / 2)
    train, held = {}, {}
    for c in names:
        sp = inst[c]
        if HOLDOUT and len(sp) >= 2:
            train[c], held[c] = sp[:-1], sp[-1:]
        else:
            train[c] = sp
    C = S.combs(LO, 96)
    maps = [(C, *S.seed_env(V, frames_of(train[c], T), C, rng)) for c in names]
    groups = [[("sf", C, *m[1:])] for m in maps]
    import ts_len as TL
    extras = []                                 # EXTRA="bass=path.wav[;name2=path2]": leftover parts taught from another file (e.g. the Demucs bass part)
    for item in filter(None, os.environ.get("EXTRA", "").split(";")):
        xn, xp = item.split("=", 1)
        y = load_stereo(xp).mean(0)
        if RANGE:
            pass
        Vx = np.abs(st(y)[:NLOW])
        e = Vx.sum(0)
        Vx = Vx[:, np.argsort(e)[-2600:]]          # its loudest minute
        Vx = Vx * (V.mean() / (Vx.mean() + 1e-12))
        groups.append([("W", TL.nmf_templates(Vx, int(os.environ.get("XK", "30")), rng))])
        extras.append(xn)
        print(f"extra part {xn} learned from {os.path.basename(xp)}, {time.time() - start:.0f} s", flush=True)
    Wx = [g[0][1] for g in groups[len(names):]]
    COMMON = os.environ.get("COMMON", "")       # name of a part that plays under ALL the examples and never alone (e.g. rhythm guitars)
    csi = None
    if TEMPL and COMMON:
        # The backing is found by cross-checking: templates learned in one instrument's examples that are also
        # well used in the OTHER instruments' examples cannot be that instrument; they are the backing. They are
        # taken from the most distinct instrument (lowest such use), then every instrument is learned over them.
        CTHR = float(os.environ.get("CTHR", "0.35"))
        fs = [frames_of(train[c], T) for c in names]
        ks = [min(TEMPL, max(4, len(f) // 3)) for f in fs]
        W0 = [TL.nmf_templates(V[:, f], k, rng) for f, k in zip(fs, ks)]
        Wa = np.hstack(W0)

        def use(Vx):
            H = rng.random((Wa.shape[1], Vx.shape[1])).astype(np.float32) + 0.1
            for _ in range(80):
                H *= (Wa.T @ (Vx / (Wa @ H + S.EPS))) / (Wa.sum(0)[:, None] + S.EPS)
            return H.mean(1)
        U = [use(V[:, f[:2600]]) for f in fs]
        ratios, r0 = [], 0
        for i, k in enumerate(ks):
            away = np.max([U[j][r0:r0 + k] for j in range(len(names)) if j != i], axis=0)
            ratios.append(away / (U[i][r0:r0 + k] + 1e-9))
            print(f"backing check {names[i]}: median away/home use {np.median(ratios[-1]):.2f}", flush=True)
            r0 += k
        src = os.environ.get("COMMONFROM", "")
        si = names.index(src) if src else int(np.argmin([np.median(r) for r in ratios]))
        Wc = W0[si][:, ratios[si] > CTHR]
        csi = si
        print(f"common part {COMMON}: {Wc.shape[1]} templates from the {names[si]} examples, {time.time() - start:.0f} s", flush=True)
        for g, f, k in zip(groups, fs, ks):
            g.append(("W", nmf_semi(V[:, f], Wc, k, rng)))
        groups.append([("W", Wc)])
        extras.append(COMMON)
    if TEMPL and not COMMON:
        Wbase = None
        for g, c in sorted(zip(groups, names), key=lambda gc: gc[1] != UNDER):   # the UNDER instrument first
            f = frames_of(train[c], T)
            k = min(TEMPL, max(4, len(f) // 3))
            fixed = Wx + ([Wbase] if UNDER and c != UNDER and Wbase is not None else [])
            if fixed:
                g.append(("W", nmf_semi(V[:, f], np.hstack(fixed), k, rng)))    # learned with the leftover / UNDER templates fixed underneath
            else:
                g.append(("W", TL.nmf_templates(V[:, f], k, rng)))
                if c == UNDER:
                    Wbase = g[-1][1]
    BOOST = int(os.environ.get("BOOST", "0"))   # extra templates per instrument for what the others wrongly claim on its own examples
    if BOOST and TEMPL:
        for rnd in range(int(os.environ.get("ROUNDS", "2"))):
            for i, c in enumerate(names):
                f = frames_of(train[c], T)[:2600]
                stolen = np.zeros((NLOW, len(f)), np.float32)
                for t0 in range(0, len(f), 430):
                    Vc = V[:, f[t0:t0 + 430]]
                    parts = TL.fit_fixed(Vc, groups, rng)
                    excl = {i} | set(range(len(names), len(parts))) | ({names.index(UNDER)} if UNDER and c != UNDER else set())
                    thieves = sum(p for j, p in enumerate(parts) if j not in excl)   # leftover and UNDER parts rightly play under this one
                    stolen[:, t0:t0 + 430] = Vc * (thieves / (sum(parts) + 1e-12))
                frac = float((stolen ** 2).sum() / ((V[:, f] ** 2).sum() + 1e-12))
                print(f"boost round {rnd + 1} {c}: others claim {10 * np.log10(frac + 1e-12):.1f} dB of its own examples, {time.time() - start:.0f} s", flush=True)
                if frac > 1e-4:
                    # in the most distinct instrument's examples, what the others claim is the backing (they are silent there)
                    (groups[-1] if i == csi else groups[i]).append(("W", TL.nmf_templates(stolen, min(BOOST, max(4, len(f) // 3)), rng)))
    CHORD = float(os.environ.get("CHORD", "0"))  # >0 (with COMMON): lead templates that are less than this much "one note" are chords, so they go to the backing
    if CHORD and csi is not None:
        ncol = C.shape[1]
        rel = sorted({int(round(12 * S.STEPS * np.log2(h))) for h in (0.5, 1, 2, 3, 4, 5, 6)})

        def one_note(W):
            H = np.ones((ncol, W.shape[1]), np.float32)
            for _ in range(60):
                H *= (C.T @ (W / (C @ H + S.EPS))) / (C.sum(0)[:, None] + S.EPS)
            acc = np.zeros_like(H)
            for r in rel:                                  # a note also lights the combs at its harmonics and the octave below
                for d in range(-S.STEPS, S.STEPS + 1):
                    sh = r + d
                    if sh >= 0:
                        acc[:ncol - sh] += H[sh:] if sh else H
                    else:
                        acc[-sh:] += H[:sh]
            return acc.max(0) / (H.sum(0) + 1e-9) / 1.0
        for i, c in enumerate(names):
            keep_p, moved, total = [], 0, 0
            for pc in groups[i]:
                if pc[0] != "W":
                    keep_p.append(pc)
                    continue
                q = np.minimum(one_note(pc[1]), 1.0)
                print(f"chord check {c}: one-note score percentiles 10..90: " + " ".join(f"{v:.2f}" for v in np.percentile(q, [10, 25, 50, 75, 90])), flush=True)
                ch = q < CHORD
                moved += int(ch.sum()); total += len(q)
                if (~ch).any():
                    keep_p.append(("W", pc[1][:, ~ch]))
                if ch.any():
                    groups[-1].append(("W", pc[1][:, ch]))
            groups[i] = keep_p
            print(f"chord: {moved} of {total} {c} templates moved to {COMMON}", flush=True)
    PRUNE = float(os.environ.get("PRUNE", "0"))  # >0: UNDER templates used this many times more under another instrument's examples than at home go to that instrument
    if PRUNE and UNDER and TEMPL:
        ui = names.index(UNDER)
        plain = [(gi, pi, p[1]) for gi, g in enumerate(groups) for pi, p in enumerate(g) if p[0] == "W"]
        Wall = np.hstack([w for _g, _p, w in plain])
        owner = np.concatenate([np.full(w.shape[1], gi) for gi, _p, w in plain])

        def use_all(Vx):
            H = rng.random((Wall.shape[1], Vx.shape[1])).astype(np.float32) + 0.1
            for _ in range(80):
                H *= (Wall.T @ (Vx / (Wall @ H + S.EPS))) / (Wall.sum(0)[:, None] + S.EPS)
            return H.mean(1)
        mine = owner == ui
        home = use_all(V[:, frames_of(train[UNDER], T)[:2600]])[mine]
        others = [i for i in range(len(names)) if i != ui]
        away = np.stack([use_all(V[:, frames_of(train[names[i]], T)[:2600]])[mine] for i in others])
        ratio = away / (home[None] + 1e-9)
        print(f"prune check: {UNDER} templates away/home use, percentiles 10..90: " + " ".join(f"{v:.2f}" for v in np.percentile(ratio.max(0), [10, 25, 50, 75, 90])), flush=True)
        Wu = np.hstack([w for gi, _p, w in plain if gi == ui])
        to = np.where(ratio.max(0) > PRUNE, np.array(others)[ratio.argmax(0)], ui)
        groups[ui] = [p for p in groups[ui] if p[0] != "W"] + [("W", Wu[:, to == ui])]
        for i in others:
            if (to == i).any():
                groups[i].append(("W", Wu[:, to == i]))
            print(f"prune: {int((to == i).sum())} of {Wu.shape[1]} {UNDER} templates moved to {names[i]} ({home[to == i].sum() / home.sum():.2f} of its home use)", flush=True)
    print(f"maps learned, {time.time() - start:.0f} s", flush=True)

    # stereo position per band, learned from the spots
    pan = np.abs(ZL[:NLOW]) / (np.abs(ZL[:NLOW]) + np.abs(ZR[:NLOW]) + 1e-9)
    use_pan = False
    if PAN:
        mus = []
        for c in names:
            f = frames_of(train[c], T)
            w = V[:, f]
            mu_f = (pan[:, f] * w).sum(1) / (w.sum(1) + 1e-9)                    # per bin
            mu_b = (S.B.T @ (mu_f * w.sum(1))) / (S.B.T @ w.sum(1) + 1e-9)       # per band (energy weighted)
            mus.append(S.B @ mu_b / (S.B.sum(1) + 1e-9))
            print(f"position {c}: {float((mu_f * w.sum(1)).sum() / (w.sum() + 1e-9)):.3f} (0.5 = centre)", flush=True)
        gaps = [float(np.mean(np.abs(mus[i] - mus[j]))) for i in range(len(names)) for j in range(i)]
        use_pan = len(gaps) > 0 and min(gaps) > 0.04
        print(f"position gaps {['%.3f' % g for g in gaps]} -> stereo cue {'ON' if use_pan else 'off'}", flush=True)

    names = names + extras
    LEAN = {a.split('=')[0]: float(a.split('=')[1]) for a in filter(None, os.environ.get('LEAN', '').split(','))}
    use_pan = use_pan and not extras
    SOLO = float(os.environ.get('SOLO', '0'))
    masks = np.zeros((len(names), NLOW, T), np.float32)
    step = int(10 * FPS)
    for t0 in range(0, T, step):
        sl = slice(t0, t0 + step)
        parts = TL.fit_fixed(V[:, sl], groups, rng) if TEMPL else fit_x(V[:, sl], maps, S.ITERS, rng)[0]
        P = np.stack(parts) ** POW
        for _c, _db in LEAN.items():                                             # LEAN="sax=6": lean the sharing toward that instrument by so many dB
            P[names.index(_c)] *= 10 ** (_db / 10)
        if SOLO:                                                                 # SOLO=g: whoever holds most of a moment (about a second) gets more of every band in it
            sh = P.sum(1)
            sh = sh / (sh.sum(0) + 1e-12)
            w = max(1, min(int(FPS), sh.shape[1]))
            sh = np.stack([np.convolve(r, np.ones(w) / w, mode="same") for r in sh])
            P = P * ((sh * len(sh)) ** SOLO)[:, None, :].astype(P.dtype)
        if use_pan:
            sig = 0.08
            P = P * np.stack([np.exp(-0.5 * ((pan[:, sl] - mu[:, None]) / sig) ** 2) for mu in mus])
        masks[:, :, sl] = P / (P.sum(0) + 1e-12)
        print(f"chunk {t0 / FPS:.0f} s, {time.time() - start:.0f} s", flush=True)
    del pan
    if FLOOR > 0:
        fl = min(10 ** (-FLOOR / 20), 1 / len(names))
        masks = fl + (1 - len(names) * fl) * masks                              # still adds up to 1

    outs = {}
    for i, c in enumerate(names):
        m = np.empty((ZL.shape[0], T), np.float32)
        m[:NLOW] = masks[i]
        m[NLOW:] = masks[i][-120:].mean(0)[None]                                # highs follow the top bands
        outs[c] = np.stack([ist(ZL * m, n), ist(ZR * m, n)])
        del m
    peak = max(np.abs(sum(outs.values())).max(), 1e-9)
    gain = min(1.0, 0.98 / peak)
    for c in names:
        save_stereo(os.path.join(out_dir, f"{c}.mp3"), outs[c] * gain)

    # checks
    tot = sum(outs.values())
    L = min(tot.shape[1], n)
    print(f"adds up: error {10 * np.log10(np.mean((tot[:, :L] - x[:, :L]) ** 2) / (np.mean(x ** 2) + 1e-12) + 1e-12):.0f} dB", flush=True)
    e = lambda y, t, ln: float(np.mean(y[:, int(t * SR2):int((t + ln) * SR2)] ** 2)) + 1e-12
    for label, group in (("held-out", held), ("learning", train)):
        for c, sp in group.items():
            for t, ln in sp:
                own = e(outs[c], t, ln)
                leak = ", ".join(f"{o} {10 * np.log10(e(outs[o], t, ln) / own):+.1f} dB" for o in names if o != c)
                print(f"{label} spot {c} at {t:.1f} s: others vs {c}: {leak}", flush=True)
    for c in names:  # where each part plays most (for cutting clips): best 20 s by share of the total
        sec = lambda y: np.array([np.mean(y[:, i:i + SR2] ** 2) for i in range(0, n - SR2, SR2)])
        share = sec(outs[c]) / (sum(sec(outs[o]) for o in names) + 1e-12) * (sec(x) > 0.1 * np.median(sec(x)))
        if len(share) > 20:
            cs = np.concatenate([[0], np.cumsum(share)])
            b = int(np.argmax(cs[20:] - cs[:-20]))
            print(f"clip {c}: {b} s to {b + 20} s (share {(cs[b + 20] - cs[b]) / 20:.2f})", flush=True)
    print(f"done in {time.time() - start:.0f} s", flush=True)


if __name__ == "__main__":
    main()
