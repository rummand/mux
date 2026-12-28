"""AdaFace IR-101 (WebFace12M) for mux's faces server: the PyTorch checkpoint → one ONNX file, once, at install.

    adaface_export.py <checkpoint model.pt> <out.onnx>

The checkpoint is CVLFace's release of AdaFace IR-101 trained on WebFace12M (huggingface.co/minchul/
cvlface_adaface_ir101_webface12m, pretrained_model/model.pt, SHA-256 pinned in deploy/faces.sh). The network below is
CVLFace's IR-101 (models/iresnet/model.py, MIT, © 2022 Minchul Kim), written out here so no code from the model repo is
run (no trust_remote_code) and the faces server needs no torch: it runs the ONNX file in onnxruntime like ArcFace.
Input: 1×3×112×112 RGB, (x/255 − 0.5)/0.5, aligned with the same 5-point template as ArcFace. Output: 512 numbers
(unnormalised; the server makes them unit length). The model's licence (non-commercial research) is in docs/faces.md.
"""
import sys

import torch
from torch import nn


class BasicBlockIR(nn.Module):
    def __init__(self, cin, depth, stride):
        super().__init__()
        self.shortcut_layer = nn.MaxPool2d(1, stride) if cin == depth else nn.Sequential(nn.Conv2d(cin, depth, (1, 1), stride, bias=False), nn.BatchNorm2d(depth))
        self.res_layer = nn.Sequential(nn.BatchNorm2d(cin), nn.Conv2d(cin, depth, (3, 3), (1, 1), 1, bias=False), nn.BatchNorm2d(depth), nn.PReLU(depth),
                                       nn.Conv2d(depth, depth, (3, 3), stride, 1, bias=False), nn.BatchNorm2d(depth))

    def forward(self, x):
        return self.res_layer(x) + self.shortcut_layer(x)


class Flatten(nn.Module):
    def forward(self, x):
        return x.reshape(x.shape[0], -1)


class IR101(nn.Module):
    def __init__(self):
        super().__init__()
        self.input_layer = nn.Sequential(nn.Conv2d(3, 64, (3, 3), 1, 1, bias=False), nn.BatchNorm2d(64), nn.PReLU(64))
        mods = []
        for cin, depth, n in ((64, 64, 3), (64, 128, 13), (128, 256, 30), (256, 512, 3)):
            mods.append(BasicBlockIR(cin, depth, 2))
            mods += [BasicBlockIR(depth, depth, 1) for _ in range(n - 1)]
        self.body = nn.Sequential(*mods)
        self.output_layer = nn.Sequential(nn.BatchNorm2d(512), nn.Dropout(0.4), Flatten(), nn.Linear(512 * 7 * 7, 512), nn.BatchNorm1d(512, affine=False))

    def forward(self, x):
        return self.output_layer(self.body(self.input_layer(x)))


def load(ckpt):
    sd = torch.load(ckpt, map_location="cpu", weights_only=True)
    sd = {k[4:] if k.startswith("net.") else k: v for k, v in sd.items()}
    net = IR101().eval()
    missing, unexpected = net.load_state_dict(sd, strict=False)
    missing = [k for k in missing if not k.endswith("num_batches_tracked")]
    unexpected = [k for k in unexpected if not k.endswith("num_batches_tracked")]
    if missing or unexpected:
        raise SystemExit(f"the checkpoint does not fit IR-101: missing {missing[:5]}, unexpected {unexpected[:5]}")
    return net


def export(ckpt, out):
    net = load(ckpt)
    x = torch.randn(2, 3, 112, 112)
    with torch.no_grad():
        ref = net(x)
    torch.onnx.export(net, x, out, input_names=["input"], output_names=["embedding"], dynamic_axes={"input": {0: "n"}, "embedding": {0: "n"}},
                      opset_version=17, dynamo=False)
    import numpy as np
    import onnxruntime
    got = onnxruntime.InferenceSession(out, providers=["CPUExecutionProvider"]).run(None, {"input": x.numpy()})[0]
    a, b = ref.numpy(), got
    cos = float(((a * b).sum(1) / (np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1))).min())
    if cos < 0.9999:
        raise SystemExit(f"the ONNX file does not match the checkpoint (cosine {cos:.5f})")
    print(f"adaface: {out} written, matches the checkpoint (cosine {cos:.6f})")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    export(sys.argv[1], sys.argv[2])
