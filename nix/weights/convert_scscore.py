"""Convert upstream's SCScore pickle into a flat binary and its shapes.

usage: convert_scscore.py <model_1024bool.pickle> <out dir>

Writes:
  weights.bin  every layer in order, each as W then b, float32 little-endian.
               W is row-major with shape (in, out), which is the orientation
               upstream's batch path multiplies in (`x @ W + b`).
  meta.json    the layer shapes, the fingerprint parameters, the score scale,
               and the digest of weights.bin.
  probes.json  fingerprints and the scores upstream's arithmetic gives them,
               so the port is checked by something that is not the port.
               **Architecture-dependent on purpose**: these numbers come from
               this machine's numpy, hence its BLAS, so the file's digest
               differs between x86_64 and aarch64 (measured: 1de73c98… and
               689677db…) while weights.bin is identical on both (50c2cb9f…).
               That is what it should be — the question it answers is whether
               the port matches upstream's arithmetic *on the machine the
               comparison runs on* — but it means this output is not a fixed
               artifact, and only weights.bin can be bundled as one.

There is no ONNX here, and that is the finding rather than a shortcut:
upstream's scscore has no framework. `scscore.py` loads a list of numpy
arrays, pairs them into weights and biases, and runs a matmul, a ReLU between
layers, and a scaled sigmoid at the end. Exporting a graph would mean building
one first, so the conversion is the pickle's own numbers, written in an order
anything can read.

What this does *not* do is check the result against upstream, because there is
nothing here to check it against: the arithmetic lives in the port and the
service lives on the fermenter, so equivalence is `scscore_matches`'s job. What
it does instead is refuse a file whose shape is not the network upstream
describes — an even number of arrays, each bias matching its weight's output,
each layer's input matching the last one's output, 1024 in and 1 out — so a
replaced or re-trained pickle fails here rather than producing plausible
numbers later.
"""

import hashlib
import json
import math
import pickle
import random
import sys
from pathlib import Path

import numpy as np

# From `SCScorePrecursorPrioritizer.__init__`: not in the pickle, so they are
# restated here and checked against it where they can be (FP_len is the first
# layer's input width).
FP_LEN = 1024
FP_RADIUS = 2
SCORE_SCALE = 5.0
USE_CHIRALITY = True

source, out_dir = Path(sys.argv[1]), Path(sys.argv[2])
out_dir.mkdir(parents=True, exist_ok=True)

with open(source, "rb") as fid:
    # encoding="bytes" because the pickle is protocol 2 from Python 2, which
    # is what upstream's `askcos_pickle` works around.
    raw = pickle.load(fid, encoding="bytes")

if len(raw) % 2 != 0:
    raise SystemExit(f"{source}: {len(raw)} arrays, expected weight and bias pairs")

layers = []
blob = bytearray()
width = None
for index in range(0, len(raw), 2):
    weight = np.ascontiguousarray(np.asarray(raw[index], dtype=np.float32))
    bias = np.ascontiguousarray(np.asarray(raw[index + 1], dtype=np.float32))
    if weight.ndim != 2 or bias.ndim != 1:
        raise SystemExit(f"layer {index // 2}: shapes {weight.shape} and {bias.shape}")
    if weight.shape[1] != bias.shape[0]:
        raise SystemExit(f"layer {index // 2}: {weight.shape[1]} outputs but {bias.shape[0]} biases")
    if width is not None and weight.shape[0] != width:
        raise SystemExit(f"layer {index // 2}: takes {weight.shape[0]}, previous gives {width}")
    width = weight.shape[1]
    layers.append([int(weight.shape[0]), int(weight.shape[1])])
    blob += weight.tobytes(order="C") + bias.tobytes(order="C")

if layers[0][0] != FP_LEN:
    raise SystemExit(f"first layer takes {layers[0][0]}, not the {FP_LEN}-bit fingerprint")
if layers[-1][1] != 1:
    raise SystemExit(f"last layer gives {layers[-1][1]} outputs, not one score")

(out_dir / "weights.bin").write_bytes(bytes(blob))

# Probes: fingerprints and the scores upstream's own arithmetic gives for
# them, so the port is checked by something other than the code that wrote the
# binary. Transcribed from `SCScorePrecursorPrioritizer.apply`, clamped
# sigmoid and all — the two implementations then disagree about the *format*
# if the format is wrong, which is what this file is for. Whether the port
# matches the running service is `scscore_matches`'s question, on the box.
def sigmoid(x):
    # Upstream's, clamp included: exactly 0 below -10 and exactly 1 above 10.
    if x < -10:
        return 0
    if x > 10:
        return 1
    return 1.0 / (1 + math.exp(-x))


def apply(bits):
    x = np.zeros(FP_LEN, dtype=np.float32)
    x[list(bits)] = 1.0
    if x.sum() == 0:
        return 0.0
    for index in range(0, len(raw), 2):
        W = np.asarray(raw[index], dtype=np.float32)
        b = np.asarray(raw[index + 1], dtype=np.float32)
        x = np.dot(W.T, x) + b
        if index != len(raw) - 2:
            x = x * (x > 0)
    return float(1 + (SCORE_SCALE - 1) * sigmoid(x[0]))


rng = random.Random(0)
cases = [(), (0,), (FP_LEN - 1,), tuple(range(FP_LEN))]
# Realistic density: a Morgan fingerprint of a drug-like molecule sets a few
# dozen of 1024 bits.
cases += [tuple(sorted(rng.sample(range(FP_LEN), rng.randint(1, 60)))) for _ in range(200)]
probes = [{"bits": list(bits), "score": apply(bits)} for bits in cases]
(out_dir / "probes.json").write_text(
    json.dumps({"fp_len": FP_LEN, "score_scale": SCORE_SCALE, "probes": probes}, indent=1) + "\n"
)
meta = {
    "layers": layers,
    "fp_len": FP_LEN,
    "fp_radius": FP_RADIUS,
    "use_chirality": USE_CHIRALITY,
    "score_scale": SCORE_SCALE,
    "floats": sum(i * o + o for i, o in layers),
    "weights_sha256": hashlib.sha256(bytes(blob)).hexdigest(),
    "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
}
(out_dir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
print(json.dumps(meta))
