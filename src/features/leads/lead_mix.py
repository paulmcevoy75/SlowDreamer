"""The small mixing steps of the Hot Club recipe (the study's gate_sections.py, _xmix.py and _vgate.py, same sums).

usage:
  lead_mix.py gate pre_dir r_dir violin.mp3 out_dir "g1a-g1b,..." "v1a-v1b,..."
      step R only inside the lead guitar's solos; elsewhere the guitar track (rhythm guitar there) goes back to the backing
  lead_mix.py xmix low_rest.mp3 high_rest.mp3 out.mp3 fc
      below fc from the first, above it from the second (keeps the rhythm guitar's low end whole at a solo's pickup)
  lead_mix.py vgate base_rest.mp3 new_rest.mp3 out.mp3 "v1a-v1b,..."
      the violin second pass only inside the violin's solos
  lead_mix.py djclean guitar.mp3 backing.mp3 out.mp3 "g1a-g1b,..." K HP
      Django's solo cleaned (owner, 23 Dec 2026, Dinette "D"): inside the solos, the guitar track kept where it is louder
      than K x the backing (rhythm guitar, bass), then a high-pass at HP Hz
"""
import os, sys
import numpy as np
from scipy.signal import stft, istft
import ts_spots as TS

SR = TS.SR2


def window(spec, n):
    """1 inside the sections, 0 outside, with 0.3 s fades."""
    w = np.zeros(n, np.float32)
    for part in filter(None, spec.split(",")):
        a, b = [float(t) for t in part.split("-")]
        w[int(a * SR):int(b * SR)] = 1
    k = int(0.3 * SR)
    c = np.cumsum(np.concatenate([np.zeros(k), w, np.zeros(k)]))
    return ((c[k + k // 2:k + k // 2 + n] - c[k // 2:k // 2 + n]) / k).astype(np.float32)[None, :]


def gate(pre, rd, vio, out, gs, vs):
    os.makedirs(out, exist_ok=True)
    L = TS.load_stereo
    rp, gp, rr, gr, v = L(pre + "/rest.mp3"), L(pre + "/guitar.mp3"), L(rd + "/rest.mp3"), L(rd + "/guitar.mp3"), L(vio)
    n = min(a.shape[1] for a in (rp, gp, rr, gr, v))
    wg, wv = window(gs, n), window(vs, n)
    rest = wg * rr[:, :n] + (1 - wg) * (rp[:, :n] + gp[:, :n])
    TS.save_stereo(out + "/rest.mp3", rest)
    TS.save_stereo(out + "/guitar.mp3", wg * gr[:, :n])
    TS.save_stereo(out + "/violin.mp3", wv * v[:, :n])


def xmix(low, high, out, fc):
    a, b = TS.load_stereo(low), TS.load_stereo(high)
    fc = float(fc)
    n = min(a.shape[1], b.shape[1])
    N = 4096
    f = np.arange(N // 2 + 1) * SR / N
    w = np.clip((np.log2(np.maximum(f, 1) / fc) + 0.25) / 0.5, 0, 1)[:, None]
    y = np.stack([istft(stft(a[c, :n], SR, nperseg=N, noverlap=N * 3 // 4)[2] * (1 - w)
                        + stft(b[c, :n], SR, nperseg=N, noverlap=N * 3 // 4)[2] * w, SR, nperseg=N, noverlap=N * 3 // 4)[1][:n]
                  for c in range(2)]).astype(np.float32)
    TS.save_stereo(out, y)


def vgate(base, new, out, spec):
    a, b = TS.load_stereo(base), TS.load_stereo(new)
    n = min(a.shape[1], b.shape[1])
    w = window(spec, n)
    TS.save_stereo(out, w * b[:, :n] + (1 - w) * a[:, :n])


def djclean(guitar, backing, out, spec, K="60", HP="110"):
    from scipy.ndimage import maximum_filter, uniform_filter
    from scipy.signal import butter, sosfiltfilt
    g, b = TS.load_stereo(guitar), TS.load_stereo(backing)
    n = min(g.shape[1], b.shape[1])
    K, HP = float(K), float(HP)
    N, H = 4096, 1024
    clean = np.zeros((2, n), np.float32)
    for c in range(2):
        G = stft(g[c, :n], SR, nperseg=N, noverlap=N - H)[2]
        gm = maximum_filter(np.abs(G), size=(3, 3))
        bm = uniform_filter(np.abs(stft(b[c, :n], SR, nperseg=N, noverlap=N - H)[2]), size=(3, 5))
        m = uniform_filter(gm ** 2 / (gm ** 2 + K * bm ** 2 + 1e-12), size=(1, 3))
        y = istft(G * m, SR, nperseg=N, noverlap=N - H)[1][:n]
        clean[c, :len(y)] = y
    if HP > 0:
        clean = sosfiltfilt(butter(6, HP, "highpass", fs=SR, output="sos"), clean, axis=1).astype(np.float32)
    w = window(spec, n)
    TS.save_stereo(out, w * clean + (1 - w) * g[:, :n])


def add(out, *paths):
    """The parts added together (the horns recipe's melody part: Demucs' other + vocals), as a WAV."""
    import soundfile as sf
    parts = [TS.load_stereo(p) for p in paths]
    n = min(p.shape[1] for p in parts)
    sf.write(out, sum(p[:, :n] for p in parts).T, SR)


def finish(source, flac, mono, length):
    """A finished part as the app keeps a split part: FLAC, plus the mono copy the mixer plays, exactly the track's length."""
    import soundfile as sf
    x = TS.load_stereo(source)
    length = int(length)
    y = np.zeros((2, length), np.float32)
    k = min(length, x.shape[1])
    y[:, :k] = x[:, :k]
    sf.write(flac, y.T, SR, format="FLAC")
    y.mean(axis=0).astype(np.float32).tofile(mono)
    print("level %.6f" % float(np.sqrt(np.mean(np.square(y.mean(axis=0))))), flush=True)


if __name__ == "__main__":
    {"gate": gate, "xmix": xmix, "vgate": vgate, "add": add, "finish": finish, "djclean": djclean}[sys.argv[1]](*sys.argv[2:])
    print("done", flush=True)
