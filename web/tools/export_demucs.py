"""Export Demucs's six-part splitter (htdemucs_6s) for the web version, WITHOUT its weights.

Meta gives no licence for the trained weights, so the web version never hosts them: the browser downloads Meta's own
checkpoint (through the site, as Meta's server doesn't allow browsers to fetch it) and fills them in itself.

What this writes (to the folder given, normally web/models):
  htdemucs_6s.onnx       the network with every weight left out ("external data" in weights.bin, not written)
  htdemucs_6s.json       for each left-out weight: its name in Meta's checkpoint, offset and length in weights.bin

The spectrogram (STFT) and its inverse are done in JavaScript (web/js/split.js), as ONNX can't export them well; the
network takes the mix and its spectrogram and gives the time and frequency branch outputs separately.

Run with SDBuild's Python:  env/Scripts/python.exe export_demucs.py <checkpoint .th> <out folder>
Best quality (htdemucs_ft, four checkpoints in the bag's order):
  env/Scripts/python.exe export_demucs.py --bag <out folder> f7e0c4bc-ba3fe64a.th d12395a8-e57c48e6.th 92cfc3b6-ef3bcb9c.th 04573f0d-f3cf25b2.th
"""
import hashlib
import json
import math
import os
import pickle
import sys
import zipfile

import onnx
import torch
from demucs.states import load_model


class Core(torch.nn.Module):
    """HTDemucs.forward from just after the spectrogram to just before the inverse spectrogram."""

    def __init__(self, model):
        super().__init__()
        self.m = model

    def forward(self, mix, mag):
        m = self.m
        x = mag
        B, C, Fq, T = x.shape
        mean = x.mean(dim=(1, 2, 3), keepdim=True)
        std = x.std(dim=(1, 2, 3), keepdim=True)
        x = (x - mean) / (1e-5 + std)
        xt = mix
        meant = xt.mean(dim=(1, 2), keepdim=True)
        stdt = xt.std(dim=(1, 2), keepdim=True)
        xt = (xt - meant) / (1e-5 + stdt)
        saved, saved_t, lengths, lengths_t = [], [], [], []
        for idx, encode in enumerate(m.encoder):
            lengths.append(x.shape[-1])
            inject = None
            if idx < len(m.tencoder):
                lengths_t.append(xt.shape[-1])
                tenc = m.tencoder[idx]
                xt = tenc(xt)
                if not tenc.empty:
                    saved_t.append(xt)
                else:
                    inject = xt
            x = encode(x, inject)
            if idx == 0 and m.freq_emb is not None:
                frs = torch.arange(x.shape[-2], device=x.device)
                emb = m.freq_emb(frs).t()[None, :, :, None].expand_as(x)
                x = x + m.freq_emb_scale * emb
            saved.append(x)
        if m.crosstransformer:
            if m.bottom_channels:   # the four-part networks widen the channels around the transformer
                b, c, f, t = x.shape
                x = m.channel_upsampler(x.reshape(b, c, f * t)).reshape(b, -1, f, t)
                xt = m.channel_upsampler_t(xt)
            x, xt = m.crosstransformer(x, xt)
            if m.bottom_channels:
                b, c, f, t = x.shape
                x = m.channel_downsampler(x.reshape(b, c, f * t)).reshape(b, -1, f, t)
                xt = m.channel_downsampler_t(xt)
        for idx, decode in enumerate(m.decoder):
            skip = saved.pop(-1)
            x, pre = decode(x, skip, lengths.pop(-1))
            offset = m.depth - len(m.tdecoder)
            if idx >= offset:
                tdec = m.tdecoder[idx - offset]
                length_t = lengths_t.pop(-1)
                if tdec.empty:
                    pre = pre[:, :, 0]
                    xt, _ = tdec(pre, None, length_t)
                else:
                    skip = saved_t.pop(-1)
                    xt, _ = tdec(xt, skip, length_t)
        S = len(m.sources)
        x = x.view(B, S, -1, Fq, T)
        x = x * std[:, None] + mean[:, None]
        xt = xt.view(B, S, -1, mix.shape[-1])
        xt = xt * stdt[:, None] + meant[:, None]
        return x, xt


def where_in_checkpoint(checkpoint):
    """Where each of the state's tensors sits inside Meta's checkpoint (a zip of a pickle and raw storages), so the
    browser can read them straight out of the zip without a pickle reader: {key: (zip entry, byte offset, dtype)}."""
    class Stub:
        def __init__(self, *a, **k):
            pass

        def __setstate__(self, state):
            pass

    def rebuild(storage, offset, size, stride, *rest):
        return {"storage": storage, "offset": offset, "size": tuple(size), "stride": tuple(stride)}

    zf = zipfile.ZipFile(checkpoint)
    pkl = [n for n in zf.namelist() if n.endswith("/data.pkl")][0]
    root = pkl[:-len("data.pkl")]

    class Reader(pickle.Unpickler):
        def find_class(self, module, name):
            if (module, name) == ("torch._utils", "_rebuild_tensor_v2"):
                return rebuild
            if module == "collections" and name == "OrderedDict":
                from collections import OrderedDict
                return OrderedDict
            if module == "fractions":
                from fractions import Fraction
                return Fraction
            if module == "torch" and name.endswith("Storage"):
                return name
            return Stub

        def persistent_load(self, pid):
            _kind, dtype, key, _location, _numel = pid
            return {"dtype": dtype if isinstance(dtype, str) else str(dtype), "key": key}

    package = Reader(zf.open(pkl)).load()
    sizes = {"HalfStorage": 2, "FloatStorage": 4}
    found = {}
    for name, t in package["state"].items():
        st = t["storage"]
        contiguous, step = [], 1
        for n in reversed(t["size"]):
            contiguous.insert(0, step)
            step *= n
        assert tuple(contiguous) == t["stride"] or step <= 1, (name, t)
        width = sizes[st["dtype"]]
        found[name] = (root + "data/" + st["key"], t["offset"] * width, "f16" if width == 2 else "f32")
    digest = hashlib.sha256(open(checkpoint, "rb").read()).hexdigest()
    return found, digest, os.path.getsize(checkpoint)


def main(checkpoint, out_dir, name="htdemucs_6s"):
    torch.backends.mha.set_fastpath_enabled(False)  # the fast attention path has no ONNX form
    package = torch.load(checkpoint, map_location="cpu", weights_only=False)
    model = load_model(package).float().eval()
    state = package["state"]
    length = int(model.segment * model.samplerate)
    hl = model.hop_length
    frames = int(math.ceil(length / hl))
    mix = torch.randn(1, 2, length)
    z = model._spec(mix)
    mag = model._magnitude(z)
    core = Core(model)
    os.makedirs(out_dir, exist_ok=True)
    full = os.path.join(out_dir, name + "_full.onnx")
    with torch.no_grad():
        torch.onnx.export(core, (mix, mag), full, input_names=["mix", "mag"], output_names=["spec", "wave"],
                          opset_version=17, do_constant_folding=False, dynamo=False)
    graph = onnx.load(full)
    # Each initializer that is one of Meta's weights goes to weights.bin, in order; the rest (small constants made
    # while tracing, not trained) stay in the graph.
    by_name = {}
    for key, value in state.items():
        by_name["m." + key] = key
    places, digest, file_size = where_in_checkpoint(checkpoint)
    table, offset = [], 0
    kept = []
    for init in graph.graph.initializer:
        key = by_name.get(init.name)
        if key is None:
            kept.append(init.name)
            continue
        tensor = state[key]
        assert list(init.dims) == list(tensor.shape), (init.name, init.dims, tensor.shape)
        size = tensor.numel() * 4
        entry_name, at, dtype = places[key]
        table.append({"key": key, "offset": offset, "length": size, "shape": list(tensor.shape),
                      "entry": entry_name, "at": at, "dtype": dtype, "count": tensor.numel()})
        init.ClearField("raw_data")
        del init.float_data[:]
        init.data_location = onnx.TensorProto.EXTERNAL
        del init.external_data[:]
        for k, v in (("location", "weights.bin"), ("offset", str(offset)), ("length", str(size))):
            entry = init.external_data.add()
            entry.key, entry.value = k, v
        offset += size
    missing = sorted(set(state) - {t["key"] for t in table})
    onnx.save(graph, os.path.join(out_dir, name + ".onnx"))
    with open(os.path.join(out_dir, name + ".json"), "w") as f:
        json.dump({"sources": model.sources, "samplerate": model.samplerate, "segment_samples": length,
                   "nfft": model.nfft, "hop": hl, "frames": frames, "weights_bytes": offset, "weights": table,
                   "checkpoint": {"file": os.path.basename(checkpoint), "sha256": digest, "bytes": file_size},
                   "not_in_graph": missing}, f)
    print("weights in graph file:", len(table), "bytes", offset, "| constants kept:", len(kept),
          "| state keys not used:", missing)
    # A check file, only for testing here: the same input through torch, to compare with the browser.
    with torch.no_grad():
        spec, wave = core(mix, mag)
    torch.save({"mix": mix, "mag": mag, "spec": spec, "wave": wave}, os.path.join(out_dir, name + "_check.pt"))


def bag(out_dir, checkpoints, name="htdemucs_ft"):
    """Best quality (the desktop's htdemucs_ft): four networks of one design, each trained for one part (the bag's
    weights are the identity: model k gives source k). The graph is written once from the first; the json lists,
    for every checkpoint, where each weight sits in that file, so the browser fills in one network at a time."""
    main(checkpoints[0], out_dir, name)
    info = json.load(open(os.path.join(out_dir, name + ".json")))
    files = []
    for k, checkpoint in enumerate(checkpoints):
        places, digest, file_size = where_in_checkpoint(checkpoint)
        package = torch.load(checkpoint, map_location="cpu", weights_only=False)
        for w in info["weights"]:
            assert list(package["state"][w["key"]].shape) == w["shape"], (checkpoint, w["key"])
        files.append({"file": os.path.basename(checkpoint), "sha256": digest, "bytes": file_size, "source": k,
                      "places": {w["key"]: list(places[w["key"]]) for w in info["weights"]}})
    info["checkpoints"] = files
    for w in info["weights"]:
        for field in ("entry", "at", "dtype"):
            w.pop(field, None)
    with open(os.path.join(out_dir, name + ".json"), "w") as f:
        json.dump(info, f)
    print("bag of", len(files), "checkpoints written to", name + ".json")


if __name__ == "__main__":
    if sys.argv[1] == "--bag":
        bag(sys.argv[2], sys.argv[3:])
    else:
        main(sys.argv[1], sys.argv[2])
