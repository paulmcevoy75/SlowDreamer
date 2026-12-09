"""From-scratch timbre-map splitter (no Demucs, no trained model, no guide stems).

full mix -> drums (harmonic/percussive median filtering) + harmonic part
harmonic part -> bass map (low comb range) + K instrument maps. Each map = harmonic combs on a fine pitch grid x one
smooth overtone envelope. Envelopes are DISCOVERED from the recording: frames are clustered by their spectral shape
(frames where one instrument dominates fall near a cluster centre), each cluster's best frames seed a map, then all
maps are refined together on the whole recording.

Test:  COUNT=6 python ts_scratch.py test
Real:  python ts_scratch.py real OUT_DIR MIX.mp3 K
"""
import os, sys, time, json, subprocess
import numpy as np
from scipy.signal import stft, istft
from scipy.ndimage import median_filter
from scipy.optimize import linear_sum_assignment

ROOT = os.path.dirname(os.path.abspath(__file__))
SR = 22050
NFFT, HOP = 2048, 512
EPS = 1e-10
STEPS = int(os.environ.get("STEPS", "5"))
NH = 30
NB = 24
ITERS = int(os.environ.get("ITERS", "120"))
FREE = 4
KL = int(os.environ.get("KL", "0"))   # >0: each map gets a learned note shape over time (frames)
REFINE = os.environ.get("REFINE", "1") == "1"   # refine envelopes on the whole mix
PERC = os.environ.get("PERC", "1") == "1"         # take drums out first
BASS = os.environ.get("BASS", "1") == "1"          # give bass its own map
PLUCK_DECAY = float(os.environ.get("DECAY", "0"))  # >0: maps whose sound decays get the plucked rule (not yet used)
freqs = np.arange(NFFT // 2 + 1) * SR / NFFT


def spec(x):
    return stft(x, SR, nperseg=NFFT, noverlap=NFFT - HOP)[2].astype(np.complex64)


def unspec(Z, n):
    return istft(Z, SR, nperseg=NFFT, noverlap=NFFT - HOP)[1][:n]


def combs(lo, hi):
    grid = np.arange(lo, hi + 1e-6, 1 / STEPS)
    C = np.zeros((len(freqs), len(grid)), np.float32)
    for j, m in enumerate(grid):
        f0 = 440 * 2 ** ((m - 69) / 12)
        for h in range(1, NH + 1):
            if h * f0 > SR / 2 - 200:
                break
            C[:, j] += np.exp(-0.5 * ((freqs - h * f0) / (SR / NFFT * 0.8)) ** 2)
    return C / (C.sum(0, keepdims=True) + EPS)


def bands():
    lf = np.log2(np.maximum(freqs, 30))
    centres = np.linspace(np.log2(50), np.log2(SR / 2), NB)
    w = centres[1] - centres[0]
    return np.maximum(0, 1 - np.abs(lf[:, None] - centres[None]) / w).astype(np.float32)


B = bands()
C_BASS = combs(28, 55)
C_MEL = combs(43, 96)


def hpss(V):
    h = median_filter(V, size=(1, 17))
    p = median_filter(V, size=(17, 1))
    mh = h ** 2 / (h ** 2 + p ** 2 + EPS)
    return mh


def discover_simple(V, k, rng, C=None):
    """Stretches one map alone explains well = one instrument playing. Fit a single map to each 1.5 s window,
    keep the best-explained third, group their envelopes into k kinds, return the best window of each kind."""
    from sklearn.cluster import KMeans
    C = C_MEL if C is None else C
    w = min(V.shape[1], int(1.5 * SR / HOP))
    hop = max(1, int(0.5 * SR / HOP))
    loud = V.sum(0)
    starts = [st for st in range(0, V.shape[1] - w + 1, hop) if loud[st:st + w].mean() > np.percentile(loud, 30)]
    res, envs = [], []
    for st in starts:
        Vw = V[:, st:st + w]
        a = np.ones(NB, np.float32) / NB
        parts, free, ((a, _k),) = fit(Vw, [(C, a, None)], 30, rng)
        model = parts[0] + free + EPS
        # KL error per unit of sound, with free parts counted as unexplained
        kl = (Vw * np.log((Vw + EPS) / model) - Vw + model).sum() + free.sum()
        res.append(kl / (Vw.sum() + EPS))
        envs.append(np.log(a + 1e-6))
    res = np.array(res); envs = np.array(envs)
    keep = np.argsort(res)[:max(k, len(res) // 3)]
    km = KMeans(k, n_init=5, random_state=0).fit(envs[keep])
    seeds = []
    for c in range(k):
        mem = keep[km.labels_ == c]
        best = mem[np.argmin(res[mem])]
        seeds.append(np.arange(starts[best], starts[best] + w))
    if os.environ.get("DEBUG"):
        print("  picked " + ", ".join(f"{starts[keep[km.labels_ == c][np.argmin(res[keep[km.labels_ == c]])]] * HOP / SR:.1f}s" for c in range(k))
              + "  | simplest: " + ", ".join(f"{starts[j] * HOP / SR:.1f}" for j in np.argsort(res)[:8]), flush=True)
    return seeds


def discover_spa(V, k, rng, n=None):
    """Mixtures are sums of solo sounds, so solo stretches are the corners of the cloud of (normalised, linear)
    band-energy shapes. Successive projection picks the k most extreme 1.5 s stretches."""
    w = min(V.shape[1], int(1.5 * SR / HOP))
    hop = max(1, int(0.25 * SR / HOP))
    E = (B[freqs >= 200][:, 3:].T @ V[freqs >= 200])        # bands above the bass
    loud = E.sum(0)
    ow = float(os.environ.get("ONSETW", "0"))
    if ow > 0:  # add onset energy per band (fresh note starts): struck notes have much more of it than held ones
        On = np.maximum(0, np.diff(E, axis=1, prepend=E[:, :1]))
        E = np.concatenate([E, ow * On], axis=0)
    starts = [st for st in range(0, V.shape[1] - w + 1, hop) if loud[st:st + w].mean() > np.percentile(loud, 30)]
    X = np.array([E[:, st:st + w].mean(1) for st in starts])
    X = X / (X.sum(1, keepdims=True) + EPS)
    R = X.copy()
    picks = []
    for _ in range(min(len(starts), n or k)):
        j = int(np.argmax((R ** 2).sum(1)))
        picks.append(j)
        u = R[j] / (np.linalg.norm(R[j]) + EPS)
        R = R - np.outer(R @ u, u)
    if os.environ.get("PURIFY", "1") == "1" and len(picks) >= 2:
        # describe every stretch as a non-negative mix of the corners; take each corner's purest stretch; repeat
        from scipy.optimize import nnls
        corners = X[picks].copy()
        for _ in range(3):
            coef = np.array([nnls(corners.T, x)[0] for x in X])
            purity = coef / (coef.sum(1, keepdims=True) + EPS)
            new = []
            for c in range(len(picks)):
                order = np.argsort(-purity[:, c])
                new.append(int(order[0]))
                corners[c] = X[order[:3]].mean(0)
            picks = new
    if os.environ.get("DEBUG"):
        print("  spa picked " + ", ".join(f"{starts[j] * HOP / SR:.1f}s" for j in picks), flush=True)
    return [np.arange(starts[j], starts[j] + w) for j in picks]


def discover_spa2(V, k, rng):
    """8 extreme stretches as candidates; learn each one's map (overtone envelope + note shape); keep the k maps
    that differ most from one another (farthest-point choice)."""
    cands = discover_spa(V, k, rng, n=int(os.environ.get("NCAND", "8")))
    feats = []
    for c in cands:
        a, kk = seed_env(V, c, C_MEL, rng)
        f = [np.log(a / a.sum() + 1e-6)]
        if kk is not None:
            f.append(3 * kk / (kk.max() + EPS))  # note shape weighs in (struck-and-fading vs held)
        feats.append(np.concatenate(f))
    F = np.array(feats)
    chosen = [0]
    while len(chosen) < k:
        d = np.min(np.linalg.norm(F[:, None] - F[chosen][None], axis=2), axis=1)
        d[chosen] = -1
        chosen.append(int(np.argmax(d)))
    if os.environ.get("DEBUG"):
        print("  spa2 chose " + ", ".join(f"{cands[j][0] * HOP / SR:.1f}s" for j in chosen), flush=True)
    return [cands[j] for j in chosen]


def discover(V, k, rng):
    if os.environ.get("DISC", "spa2") == "spa2":
        return discover_spa2(V, k, rng)
    if os.environ.get("DISC") == "spa":
        return discover_spa(V, k, rng)
    if os.environ.get("DISC") == "simple":
        return discover_simple(V, k, rng)
    """Seed envelopes: cluster frames by normalised band shape; the frames nearest each centre are its examples."""
    from sklearn.cluster import KMeans
    E = B.T @ V                                   # NB x T band energies
    loud = E.sum(0) > np.percentile(E.sum(0), 40)
    X = np.log(E[:, loud] / (E[:, loud].sum(0, keepdims=True) + EPS) + 1e-6).T
    km = KMeans(k, n_init=5, random_state=0).fit(X)
    idx = np.where(loud)[0]
    if os.environ.get("CONTIG", "1") != "1":
        seeds = []
        for c in range(k):
            members = np.where(km.labels_ == c)[0]
            d = np.linalg.norm(X[members] - km.cluster_centers_[c], axis=1)
            seeds.append(idx[members[np.argsort(d)[:max(10, len(members) // 5)]]])
        return seeds
    # continuous 1.5 s stretches where most frames belong to one cluster (and are loud)
    T = V.shape[1]
    lab = np.full(T, -1)
    lab[idx] = km.labels_
    w = min(T, int(1.5 * SR / HOP))
    seeds = []
    for c in range(k):
        inc = np.concatenate([[0], np.cumsum(lab == c)])
        frac = (inc[w:] - inc[:-w]) / w
        st = int(np.argmax(frac))
        seeds.append(np.arange(st, st + w))
    return seeds


def low_stretch(V):
    """Continuous 1.5 s stretch where the most sound is below 250 Hz (bass seed)."""
    r = V[freqs < 250].sum(0) / (V.sum(0) + EPS)
    w = min(V.shape[1], int(1.5 * SR / HOP))
    c = np.concatenate([[0], np.cumsum(r)])
    st = int(np.argmax(c[w:] - c[:-w]))
    return np.arange(st, st + w)


def _conv(H, k):
    G = H * k[0]
    for t in range(1, len(k)):
        G[:, t:] += k[t] * H[:, :-t]
    return G


def _corr(X, k):
    out = X * k[0]
    for t in range(1, len(k)):
        out[:, :-t] += k[t] * X[:, t:]
    return out


def fit(V, maps, iters, rng, learn_env=True, frames=None, learn_k=None):
    """maps: list of (C, a, k). Multiplicative KL updates for activations H, envelopes a (if learn_env) and note
    shapes k (if learn_k; k=None means no shape). Model per map: (B a) * C @ (H conv k)."""
    learn_k = learn_env if learn_k is None else learn_k
    Vs = V if frames is None else V[:, frames]
    Hs = [rng.random((m[0].shape[1], Vs.shape[1])).astype(np.float32) + 0.1 for m in maps]
    Wf = rng.random((V.shape[0], FREE)).astype(np.float32) + 0.1
    Hf = rng.random((FREE, Vs.shape[1])).astype(np.float32) + 0.1
    a_s = [m[1].copy() for m in maps]
    k_s = [None if len(m) < 3 or m[2] is None else m[2].copy() for m in maps]
    G = lambda i: Hs[i] if k_s[i] is None else _conv(Hs[i], k_s[i])
    for it in range(iters):
        Ws = [(B @ a)[:, None] * m[0] for m, a in zip(maps, a_s)]
        model = sum(W @ G(i) for i, W in enumerate(Ws)) + Wf @ Hf + EPS
        R = Vs / model
        for i, W in enumerate(Ws):
            WR = W.T @ R
            if k_s[i] is None:
                Hs[i] *= WR / (W.sum(0)[:, None] + EPS)
            else:
                Hs[i] *= _corr(WR, k_s[i]) / (W.sum(0)[:, None] * k_s[i].sum() + EPS)
                if learn_k and it % 2 == 1:
                    ws = W.sum(0)[:, None]
                    k = k_s[i]
                    for t in range(len(k)):
                        num = (WR[:, t:] * Hs[i][:, :Hs[i].shape[1] - t]).sum()
                        den = (ws * Hs[i][:, :Hs[i].shape[1] - t]).sum()
                        k[t] *= num / (den + EPS)
                    k /= k.max() + EPS
        Hf *= (Wf.T @ R) / (Wf.sum(0)[:, None] + EPS)
        model = sum(W @ G(i) for i, W in enumerate(Ws)) + Wf @ Hf + EPS
        R = Vs / model
        Wf *= (R @ Hf.T) / (Hf.sum(1)[None] + EPS)
        Wf /= Wf.sum(0, keepdims=True) + EPS
        if learn_env and it % 2 == 0:
            for i, (m, a) in enumerate(zip(maps, a_s)):
                Gi = m[0] @ G(i)
                a *= (B.T @ (R * Gi).sum(1)) / (B.T @ Gi.sum(1) + EPS)
                a /= a.sum() + EPS
    Ws = [(B @ a)[:, None] * m[0] for m, a in zip(maps, a_s)]
    return [W @ G(i) for i, W in enumerate(Ws)], Wf @ Hf, list(zip(a_s, k_s))


def seed_env(V, frames, C, rng):
    """Learn (envelope, note shape) for one map from its example frames (frames kept in time order)."""
    a = np.ones(NB, np.float32) / NB
    k = np.ones(KL, np.float32) if KL else None
    _parts, _f, ((a, k),) = fit(V[:, np.sort(frames)], [(C, a, k)], 80, rng)
    return a, k


def split(mix, k, rng, examples=None):
    """Returns {'drums': x, 'bass': x, 'inst1'..: x}."""
    Z = spec(mix)
    V = np.abs(Z)
    out = {}
    if PERC:
        mh = hpss(V)
        out["drums"] = unspec(Z * (1 - mh), len(mix))
        Zh = Z * mh
    else:
        Zh = Z
    Vh = np.abs(Zh)
    if examples is not None:  # diagnosis: seed from known clean examples instead of discovering
        maps = [(C_MEL, *seed_env(np.abs(spec(x)), np.arange(np.abs(spec(x)).shape[1]), C_MEL, rng)) for x in examples]
    else:
        seeds = discover(Vh, k, rng)
        maps = [(C_MEL, *seed_env(Vh, s, C_MEL, rng)) for s in seeds]
    names = [f"inst{i + 1}" for i in range(k)]
    if BASS:
        low = low_stretch(Vh)
        maps.append((C_BASS, *seed_env(Vh, low, C_BASS, rng)))
        names.append("bass")
    parts, free, _a = fit(Vh, maps, ITERS, rng, learn_env=REFINE)
    total = sum(parts) + free + EPS
    for n, p in zip(names, parts):
        out[n] = unspec(Zh * p / total, len(mix))
    out["_rest"] = unspec(Zh * free / total, len(mix))
    return out


# ---------------- test mixes with known answers (unsupervised: best match of outputs to parts) -------------
def si_sdr(e, r):
    r = r - r.mean(); e = e - e.mean()
    s = np.dot(e, r) / (np.dot(r, r) + 1e-9)
    t = s * r; n = e - t
    return 10 * np.log10((t @ t + 1e-9) / (n @ n + 1e-9))


def material():
    pick = {"sax": "sources_solo4.json", "guitar": "sources.json", "piano": "sources.json", "bass": "sources_gypsy6.json"}
    out = {}
    for cls, f in pick.items():
        out[cls] = [np.load(os.path.join(ROOT, s["file"]), mmap_mode="r") for s in json.load(open(os.path.join(ROOT, f)))
                    if s["cls"] == cls and s["split"] == "test" and s["seconds"] > 8]
    return out


def clip(arrays, rng, n, which=None):
    """A stretch with sound from one recording (``which`` = that recording's index, else random).
    Returns (audio, index)."""
    for _ in range(20):
        i = rng.integers(len(arrays)) if which is None else which
        a = arrays[i]
        st = rng.integers(0, len(a) - n)
        p = np.asarray(a[st:st + n], np.float32)
        if np.sqrt(np.mean(p ** 2)) > 0.01:
            return p, i
    return p, i


def test():
    start = time.time()
    count = int(os.environ.get("COUNT", "6"))
    seconds = float(os.environ.get("SECONDS", "10"))
    mat = material()
    rng = np.random.default_rng(7)
    n = int(seconds * SR)
    kinds = [("sax", "guitar"), ("sax", "piano"), ("guitar", "piano"), ("sax", "guitar", "bass"), ("sax", "piano", "bass")]
    rows = {}
    for kind in kinds:
        for j in range(count):
            parts, src = {}, {}
            for c in kind:
                p, src[c] = clip(mat[c], rng, n)
                parts[c] = p / (np.sqrt(np.mean(p ** 2)) + 1e-8) * 0.08
            mel = [c for c in kind if c != "bass"]
            lead = 0
            if os.environ.get("STRUCT", "1") == "1":  # like a tune: each instrument alone for 2 s, then all together
                solo = int(2 * SR)
                intro = {c: np.zeros(solo * len(kind), np.float32) for c in kind}
                for q, c in enumerate(kind):
                    p, _i = clip(mat[c], rng, solo, src[c])  # same recording, as in a real tune
                    intro[c][q * solo:(q + 1) * solo] = p / (np.sqrt(np.mean(p ** 2)) + 1e-8) * 0.08
                lead = solo * len(kind)
                parts = {c: np.concatenate([intro[c], parts[c]]) for c in kind}
            mix = sum(parts.values())
            ex = [parts[c][lead:lead + int(1.5 * SR)] for c in mel] if os.environ.get("SEEDS") == "oracle" else None
            est = split(mix, len(mel), np.random.default_rng(j), ex)
            cands = [k for k in est if k.startswith("inst")]
            sc = slice(lead, None)  # score only where they play together
            S = np.array([[si_sdr(est[e][sc], parts[c][sc]) for e in cands] for c in mel])
            ri, ci = linear_sum_assignment(-S)
            for a, b in zip(ri, ci):
                c = mel[a]
                rows.setdefault(("+".join(kind), c), []).append((S[a, b], S[a, b] - si_sdr(mix[sc], parts[c][sc])))
            if "bass" in kind and "bass" in est:
                g = si_sdr(est["bass"][sc], parts["bass"][sc])
                rows.setdefault(("+".join(kind), "bass"), []).append((g, g - si_sdr(mix[sc], parts["bass"][sc])))
            print(f"{'+'.join(kind)} {j + 1}/{count} {time.time() - start:.0f} s", flush=True)
    tag = f"SCR S{STEPS} I{ITERS} P{int(PERC)} B{int(BASS)} R{int(REFINE)} K{KL} T{os.environ.get('STRUCT', '1')} {os.environ.get('SEEDS', 'disc')}"
    for (kind, c), v in sorted(rows.items()):
        v = np.array(v)
        print(f"{tag} {kind:18s} {c:7s} SI-SDR {v[:, 0].mean():6.2f}  gain {v[:, 1].mean():+6.2f}")
    for c in ("sax", "guitar", "piano", "bass"):
        g = [x[1] for (k, cc), vs in rows.items() if cc == c for x in vs]
        if g:
            print(f"{tag} MEAN {c:7s} gain {np.mean(g):+.2f} dB")
    print(f"done in {time.time() - start:.0f} s", flush=True)


# ---------------- real recordings ----------------
def load(path):
    raw = subprocess.run([os.environ.get("SD_FFMPEG", "ffmpeg"), "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).copy()


def save(path, x):
    x = x / (np.abs(x).max() + 1e-9) * 0.9
    subprocess.run([os.environ.get("SD_FFMPEG", "ffmpeg"), "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "-", "-b:a", "192k", path],
                   input=x.astype(np.float32).tobytes(), check=True)


def real(out_dir, path, k):
    """Whole recording: envelopes discovered and refined on up to 90 s of frames, then applied chunk by chunk."""
    start = time.time()
    os.makedirs(out_dir, exist_ok=True)
    mix = load(path)
    rng = np.random.default_rng(1)
    Z = spec(mix)
    V = np.abs(Z)
    mh = hpss(V) if PERC else np.ones_like(V)
    Zh = Z * mh
    Vh = np.abs(Zh)
    frames = np.arange(Vh.shape[1])  # whole recording (stretches must stay continuous for the note shapes)
    if os.environ.get("SPOTS"):  # example spots given (as if the player clicked them), seconds, one per instrument
        w = int(1.5 * SR / HOP)
        seeds = [np.arange(int(float(t) * SR / HOP), int(float(t) * SR / HOP) + w) for t in os.environ["SPOTS"].split(",")]
    else:
        seeds = discover(Vh[:, frames], k, rng)
    maps = [(C_MEL, *seed_env(Vh[:, frames], s, C_MEL, rng)) for s in seeds]
    names = [f"inst{i + 1}" for i in range(k)]
    if BASS:
        Vf = Vh[:, frames]
        low = low_stretch(Vf)
        maps.append((C_BASS, *seed_env(Vf, low, C_BASS, rng)))
        names.append("bass")
    if REFINE:
        _p, _f, ak = fit(Vh[:, frames], maps, ITERS, rng, learn_env=True)
        maps = [(m[0], a, k) for m, (a, k) in zip(maps, ak)]
    print(f"maps learned, {time.time() - start:.0f} s", flush=True)
    outs = {n: np.zeros_like(Zh) for n in names}
    step = int(10 * SR / HOP)
    for t0 in range(0, Vh.shape[1], step):
        sl = slice(t0, t0 + step)
        parts, free, _ = fit(Vh[:, sl], maps, ITERS, rng, learn_env=False)
        total = sum(parts) + free + EPS
        for n, p in zip(names, parts):
            outs[n][:, sl] = Zh[:, sl] * p / total
        print(f"chunk {t0 * HOP / SR:.0f} s, {time.time() - start:.0f} s", flush=True)
    for n in names:
        save(os.path.join(out_dir, f"{n}.mp3"), unspec(outs[n], len(mix)))
    if PERC:
        save(os.path.join(out_dir, "drums.mp3"), unspec(Z * (1 - mh), len(mix)))
    print(f"done in {time.time() - start:.0f} s", flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "test":
        test()
    else:
        real(sys.argv[2], sys.argv[3], int(sys.argv[4]))
