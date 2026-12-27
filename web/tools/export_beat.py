"""Export the Beat This! beat network (JKU Linz, MIT licence) for the web version.

The log-mel spectrogram is made in JavaScript (web/js/beat-worker.js); the network takes (1, frames, 128) and gives
beat and downbeat logits per frame (50 a second). Weights are stored as float16 (half the download) and widened to
float32 inside the graph, so the browser computes in float32 exactly as the desktop does.

Run with SDBuild's Python:  env/Scripts/python.exe export_beat.py <beat_this-final0.ckpt> <out folder>
"""
import os
import sys

import numpy as np
import onnx
import torch
from onnx import helper, numpy_helper, TensorProto
from beat_this.inference import load_model


class Net(torch.nn.Module):
    def __init__(self, model):
        super().__init__()
        self.m = model

    def forward(self, spect):
        out = self.m(spect)
        return out["beat"], out["downbeat"]


def half_weights(path):
    """Every large float32 weight stored as float16, with a Cast back to float32 in front of its users."""
    model = onnx.load(path)
    graph = model.graph
    casts = []
    for init in list(graph.initializer):
        if init.data_type != TensorProto.FLOAT:
            continue
        values = numpy_helper.to_array(init)
        if values.size < 1024:
            continue
        half = numpy_helper.from_array(values.astype(np.float16), init.name + "_h")
        graph.initializer.remove(init)
        graph.initializer.append(half)
        casts.append(helper.make_node("Cast", [init.name + "_h"], [init.name], to=TensorProto.FLOAT))
    for node in reversed(casts):
        graph.node.insert(0, node)
    onnx.save(model, path)


PART = 22_000_000


def main(checkpoint, out):
    model = load_model(checkpoint, "cpu")
    net = Net(model).eval()
    dummy = torch.randn(1, 1500, 128)
    path = os.path.join(out, "beat_this.onnx")
    torch.onnx.export(net, (dummy,), path, input_names=["spect"], output_names=["beat", "downbeat"],
                      dynamic_axes={"spect": {1: "frames"}, "beat": {1: "frames"}, "downbeat": {1: "frames"}},
                      opset_version=17, dynamo=False)
    half_weights(path)
    # Cloudflare Pages serves files up to 25 MiB, so the site gets it in parts (beat-worker.js joins them)
    data = open(path, "rb").read()
    for n, at in enumerate(range(0, len(data), PART)):
        with open(f"{path}.{n}", "wb") as f:
            f.write(data[at:at + PART])
    os.remove(path)
    print(path, len(data) // 1024, "KB in", -(-len(data) // PART), "parts")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
