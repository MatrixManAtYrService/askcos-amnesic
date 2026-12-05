"""Convert upstream's `fast_filter` SavedModel into a flat binary and its shapes.

usage: convert_fast_filter.py <saved model dir> <reaction corpus> <out dir>

Writes:
  weights.bin  every layer in order, each as W then b, float32 little-endian.
               W is row-major with shape (in, out), the orientation TensorFlow
               multiplies in (`x @ W + b`).
  meta.json    the layers in blob order with their names, the fingerprint
               parameters, and the digest of weights.bin.
  probes.json  pairs of molecule fingerprints and the score **TensorFlow
               itself** gives them. Unlike scscore's probes these are not a
               transcription of upstream's arithmetic: upstream here *is* a
               framework, so the reference is that framework, run on the real
               weights at batch size 1 — which is what `/fast_filter_evaluate`
               serves.
               **Architecture-dependent on purpose**, as scscore's are: the
               numbers come from this machine's TensorFlow, so the digest
               differs between x86_64 and aarch64 while weights.bin does not.
               Only weights.bin can be bundled as a fixed artifact.

The probes' fingerprints come from the reaction corpus, through RDKit, and
that is not a decorative choice. Random bit vectors at a realistic density
score **exactly** 0.0 or 1.0 here: measured, 1995 of 2000 saturated. A
saturated probe passes for free, because the sigmoid swallows every difference
in the trunk before it reaches the number being compared. So a probe set built
from random fingerprints would look like a hundred checks and work like none,
which is precisely the fault this repository keeps finding in its own
instruments. Real reactions land across the range and the file records how
many did.

This RDKit is not upstream's 2020.09.5, and does not need to be: the probes
ask whether the port's arithmetic matches TensorFlow's *given the same bits*,
and both sides here are given the same bits. Whether the two RDKits produce
the same bits is a different claim, measured in `docs/equivalence/chemistry.md`
and again at the service boundary.

**This model is ported, not converted, and that is a decision with a reason.**
PLAN.md's phase 4 called `fast_filter` "the one real conversion" and expected
`tf2onnx` over this SavedModel. Two things found on 2026-11-29 changed it:

1. `tf2onnx` segfaults on import on aarch64-darwin (nixpkgs marks it
   `badPlatforms`), so a conversion derivation cannot build on the laptop —
   and the browser bundle, which would take the `.onnx` as an input, would
   become linux-only with it.
2. The graph is small and fully determined. Read node by node it is: one dense
   tower over the product fingerprint, five highway blocks, one dense tower
   over the reaction fingerprint, a dot product, and a 1x1 layer into a
   sigmoid. Eleven matmuls and two activations, no custom ops, no control
   flow. `modules/fast_filter` is that, and this file is its weights.

TensorFlow is still a build input here, because reading the checkpoint is its
job — but TensorFlow builds on both platforms and `tf2onnx` does not.

What this does *not* do is check anything against the running service. It
refuses a SavedModel whose shape is not the network upstream describes — the
two 2048-bit inputs, the 1024-wide trunk, exactly five highway blocks, a
single output — so a replaced or re-trained model fails here rather than
producing plausible numbers later. Whether the port matches the service is
`fast_filter_matches`'s question, on the box.
"""

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import tensorflow as tf
from rdkit import Chem, RDLogger
from rdkit.Chem import AllChem, DataStructs

# From `fast_filter.py`'s `smiles_to_fp`, which passes them explicitly rather
# than taking the module's defaults. Restated here so the port is checked
# against upstream's source and not against itself; `FP_LEN` is also checked
# against the SavedModel's own input width below.
FP_LEN = 2048
FP_RADIUS = 2
USE_CHIRALITY = False
USE_FEATURES = False

HIDDEN = 1024
HIGHWAYS = 5

source, corpus_path, out_dir = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
out_dir.mkdir(parents=True, exist_ok=True)

model = tf.saved_model.load(str(source))
served = model.signatures["serving_default"]

inputs = served.structured_input_signature[1]
if sorted(inputs) != ["input_1", "input_2"]:
    raise SystemExit(f"{source}: inputs are {sorted(inputs)}, expected input_1 and input_2")
for name, spec in inputs.items():
    if spec.shape.rank != 2 or spec.shape[1] != FP_LEN:
        raise SystemExit(f"{source}: {name} has shape {spec.shape}, expected (None, {FP_LEN})")

variables = {}
for variable in model.variables:
    # ":0" is TensorFlow's output-index suffix, not part of the name.
    variables[variable.name.removesuffix(":0")] = variable.numpy()

# The order below is the blob's order, and `modules/fast_filter` checks these
# names against the architecture it implements. Each entry is a kernel name
# and the layer name the port knows it by.
#
# `dense` takes input_1 and feeds the highway trunk; `dense_1` takes input_2
# and is the other side of the dot product. That mapping is the one thing here
# that a swap would hide, so the probes below are written in terms of the two
# *molecule* fingerprints rather than the two model inputs: upstream's
# `predict` passes `[pfp, rxnfp]`, so input_1 is the product's fingerprint and
# input_2 is `pfp - rfp`, and a port that crossed them fails the probe check
# instead of failing only against the service.
wanted = [("dense", "product")]
for block in range(HIGHWAYS):
    # Keras numbers the dense layers from one global counter, so the trunk's
    # first block is `highway/dense` and `highway/dense_1` with no index — and
    # `highway/dense_1` is a different layer from the top-level `dense_1`
    # below, which is why these are read by full name and not by suffix. The
    # lower-numbered of each pair is the transform (ELU) and the higher is the
    # gate (sigmoid); the graph names them `.../Elu` and `.../Sigmoid`.
    prefix = "highway" if block == 0 else f"highway_{block}"
    transform = "dense" if block == 0 else f"dense_{2 * block}"
    gate = f"dense_{2 * block + 1}"
    wanted.append((f"{prefix}/{transform}", f"highway.{block}.transform"))
    wanted.append((f"{prefix}/{gate}", f"highway.{block}.gate"))
wanted.append(("dense_1", "reaction"))
wanted.append(("dense_2", "out"))

missing = [k for k, _ in wanted if f"{k}/kernel" not in variables or f"{k}/bias" not in variables]
if missing:
    raise SystemExit(f"{source}: no such variables: {', '.join(missing)}")
extra = set(variables) - {f"{k}/{part}" for k, _ in wanted for part in ("kernel", "bias")}
if extra:
    raise SystemExit(f"{source}: unexpected variables, the architecture has changed: {sorted(extra)}")

expected = (
    [("product", FP_LEN, HIDDEN)]
    + [(f"highway.{b}.{part}", HIDDEN, HIDDEN) for b in range(HIGHWAYS) for part in ("transform", "gate")]
    + [("reaction", FP_LEN, HIDDEN), ("out", 1, 1)]
)

layers = []
blob = bytearray()
for (kernel_name, layer_name), (_, want_in, want_out) in zip(wanted, expected, strict=True):
    weight = np.ascontiguousarray(variables[f"{kernel_name}/kernel"], dtype=np.float32)
    bias = np.ascontiguousarray(variables[f"{kernel_name}/bias"], dtype=np.float32)
    if weight.shape != (want_in, want_out):
        raise SystemExit(f"{layer_name}: kernel is {weight.shape}, expected {(want_in, want_out)}")
    if bias.shape != (want_out,):
        raise SystemExit(f"{layer_name}: bias is {bias.shape}, expected {(want_out,)}")
    layers.append([layer_name, int(want_in), int(want_out)])
    blob += weight.tobytes(order="C") + bias.tobytes(order="C")

(out_dir / "weights.bin").write_bytes(bytes(blob))


def score(pfp_bits, rfp_bits):
    """One reaction's score, through TensorFlow, exactly as `predict` asks it.

    Batch size 1, because that is what `/fast_filter_evaluate` serves and
    because a stacked call is a different accumulation — which is a second
    reading of "the same as upstream", measured in the experiment rather than
    assumed away here.
    """
    pfp = np.zeros((1, FP_LEN), dtype=np.float32)
    rfp = np.zeros((1, FP_LEN), dtype=np.float32)
    pfp[0, list(pfp_bits)] = 1.0
    rfp[0, list(rfp_bits)] = 1.0
    out = served(input_1=tf.constant(pfp), input_2=tf.constant(pfp - rfp))
    return float(next(iter(out.values())).numpy().item(0))


def bits_of(smiles):
    """The bits upstream's `mol_smi_to_morgan_fp` would set, as a sorted list.

    Upstream's parameters exactly — 2048 bits, radius 2, no chirality, no
    features — and upstream's failure behaviour: a SMILES RDKit cannot read
    gives the all-zero fingerprint rather than an error, because
    `mol_smi_to_morgan_fp` catches and returns zeros.
    """
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return []
    vector = AllChem.GetMorganFingerprintAsBitVect(
        mol, radius=FP_RADIUS, nBits=FP_LEN, useChirality=USE_CHIRALITY, useFeatures=USE_FEATURES
    )
    dense = np.zeros(FP_LEN, dtype=np.float32)
    DataStructs.ConvertToNumpyArray(vector, dense)
    return [int(bit) for bit in np.nonzero(dense)[0]]


RDLogger.DisableLog("rdApp.*")
reactions = []
for line in corpus_path.read_text().splitlines():
    line = line.strip()
    if not line or line.startswith("#"):
        continue
    reactants, _, product = line.partition(">>")
    if not product:
        raise SystemExit(f"{corpus_path}: not a reaction: {line}")
    reactions.append((reactants, product))
if not reactions:
    raise SystemExit(f"{corpus_path}: no reactions")

# Edge cases first, each one a thing a corpus might not contain:
#   - nothing parsed at all. UPSTREAM QUIRK: this scores ~1.0, the top of the
#     range, because the network's output for the zero input happens to
#     saturate the sigmoid. A filter that cannot read its input passes
#     everything, and the port has to reproduce that rather than guard it.
#   - one side parsed and not the other, both ways round, which is the case a
#     crossed input_1/input_2 would survive.
#   - a reaction whose fingerprints are equal, so the difference is all zeros.
#   - nothing parsed at all, both sides.
#   - one side parsed and not the other, both ways round, which is the case a
#     crossed input_1/input_2 would survive.
#   - a reaction whose two fingerprints are equal, so the difference is all
#     zeros while the product side is not.
same = bits_of(reactions[0][1])
pairs = [([], []), (same, []), ([], same), (same, same)]
pairs += [(bits_of(product), bits_of(reactants)) for reactants, product in reactions]

scored = [(pfp, rfp, score(pfp, rfp)) for pfp, rfp in pairs]

# A saturated probe is nearly free to pass: both sides return exactly 0.0 or
# exactly 1.0, and every difference in the trunk is swallowed by the sigmoid
# before it reaches the number being compared. So the count that lands strictly
# inside the range is written down, and `modules/fast_filter`'s test insists on
# it — otherwise a corpus that drifted towards the ends would quietly turn this
# file into a check that cannot fail.
INSIDE = (1e-3, 1 - 1e-3)
WANT_INSIDE = 20
inside = sum(1 for _, _, value in scored if INSIDE[0] < value < INSIDE[1])
if inside < WANT_INSIDE:
    raise SystemExit(
        f"only {inside} of {len(scored)} probes landed inside {INSIDE}; "
        "a probe set that saturates cannot tell a wrong trunk from a right one"
    )

probes = [
    {"pfp_bits": list(pfp), "rfp_bits": list(rfp), "score": value} for pfp, rfp, value in scored
]
(out_dir / "probes.json").write_text(
    json.dumps(
        {"fp_len": FP_LEN, "inside": inside, "rdkit": Chem.rdBase.rdkitVersion, "probes": probes},
        indent=1,
    )
    + "\n"
)

meta = {
    "layers": layers,
    "fp_len": FP_LEN,
    "fp_radius": FP_RADIUS,
    "use_chirality": USE_CHIRALITY,
    "use_features": USE_FEATURES,
    "hidden": HIDDEN,
    "highways": HIGHWAYS,
    "floats": sum(i * o + o for _, i, o in layers),
    "weights_sha256": hashlib.sha256(bytes(blob)).hexdigest(),
    "tensorflow": tf.__version__,
}
(out_dir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
print(json.dumps({**meta, "probes": len(probes), "probes_inside": inside}))
