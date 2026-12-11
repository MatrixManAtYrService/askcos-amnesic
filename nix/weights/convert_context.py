"""Convert upstream's v1 condition recommender into a flat binary and its shapes.

usage: convert_context.py <v1 dir> <reaction corpus> <out dir>

`<v1 dir>` is what upstream's `scripts/download_trained_models.sh` unpacks to
`app/resources/models/context/v1`: a Keras 2.0.2 `model.json`, its
`weights.h5`, five pickled label dictionaries and `ehs_solvent_scores.csv`.

Writes:
  weights.bin  every dense layer in the order `LAYERS` names, each as W then
               b, float32 little-endian. W is row-major with shape (in, out),
               the orientation Keras multiplies in (`x @ W + b`).
  meta.json    the layers in blob order, the fingerprint's parameters, the
               five label lists (index to name, as the pickles hold them),
               the solvent scores as upstream's loader reads them, and the
               digest of weights.bin.
  probes.json  fingerprints of real reactions and what the network answers
               for them, by a transcription of upstream's arithmetic in
               numpy at float32.

**Ported, not converted**, as fast_filter and scscore are and for the same
reason: the graph is twenty-four dense layers with relu, tanh and softmax,
and what upstream does around it (`predict_top_combos`) is five nested loops
that call pieces of it 51 times a reaction. An ONNX export would carry the
layers and none of that. `modules/context_recommender` is both.

**No TensorFlow here.** The file is HDF5, and reading it is h5py's job. The
TensorFlow nixpkgs carries no longer reads a Keras 2.0.2 `model.json`
(measured: "Keras cannot be imported"), so the probes cannot come from the
framework as fast_filter's do. They are a transcription, as scscore's are,
and say only that the port's arithmetic is the arithmetic written here.
Whether that is upstream's is the fermenter's question
(`context_recommender_matches`), where upstream's own service answers.

The pickles are read by an unpickler that refuses every global: they are
plain dictionaries of integers to strings, and a file that is anything else
fails here.

What this refuses: a `model.json` that is not the network this describes
(layer names, widths, activations and the order of its seven inputs), a
weights file whose shapes disagree with it, a label dictionary that is not
`0..n-1` or is not as long as its layer is wide, and a solvent row upstream's
loader would choke on.
"""

import hashlib
import io
import json
import pickle
import sys
from pathlib import Path

import h5py
import numpy as np
from rdkit import Chem
from rdkit.Chem import AllChem

# Upstream's own arguments (`smiles_to_fp`): radius 2 by default, chirality
# on, features off. The width is the model's, read from its first input.
FP_RADIUS = 2
USE_CHIRALITY = True
USE_FEATURES = False

# `predict_top_combos`'s defaults, which no route overrides.
RANKS = {"c1": 2, "s1": 3, "s2": 1, "r1": 3, "r2": 1}

HEADS = ["c1", "s1", "s2", "r1", "r2"]
# The order the heads are predicted in, and so what each is conditioned on.
ORDER = ["c1", "s1", "s2", "r1", "r2"]
PROBES = 60


class NoGlobals(pickle.Unpickler):
    def find_class(self, module, name):
        raise pickle.UnpicklingError(f"a label dictionary names {module}.{name}; it should name nothing")


def labels_of(path: Path, width: int) -> list[str]:
    read = NoGlobals(io.BytesIO(path.read_bytes())).load()
    if not isinstance(read, dict) or sorted(read) != list(range(width)):
        raise SystemExit(f"{path.name}: not a dictionary of 0..{width - 1}")
    if not all(isinstance(value, str) for value in read.values()):
        raise SystemExit(f"{path.name}: a label that is not text")
    return [read[index] for index in range(width)]


def solvent_scores(path: Path) -> dict[str, int]:
    """`load_ehs_dictionary`, as written: split on commas, the third field is
    the solvent and the fourth its score, 7 where that is not digits. A name
    with a comma in it is split with the rest, and is kept as upstream keeps
    it."""
    out: dict[str, int] = {}
    for index, line in enumerate(path.read_text().splitlines()):
        if index == 0:
            continue
        fields = line.strip().split(",")
        if len(fields) < 4:
            raise SystemExit(f"{path.name}: line {index + 1} has {len(fields)} fields; upstream's loader would fail")
        out[fields[2]] = int(fields[3]) if fields[3].isdigit() else 7
    return out


def expected_layers(fp_len: int, widths: dict[str, int]) -> list[tuple[str, int, int, str]]:
    """(name, in, out, activation), in the order weights.bin holds them."""
    out = [("fp_transform1", 2 * fp_len, 1000, "relu"), ("fp_transform2", 1000, 1000, "relu")]
    seen = 1000
    for head in ORDER:
        out += [
            (f"{head}_h1", seen, 300, "relu"),
            (f"{head}_h2", 300, 300, "tanh"),
            (head, 300, widths[head], "softmax"),
            (f"{head}_dense", widths[head], 100, "relu"),
        ]
        seen += 100
    out += [("T_h1", seen, 300, "relu"), ("T", 300, 1, "linear")]
    return out


def check_architecture(model: dict) -> tuple[int, dict[str, int]]:
    config = model["config"]
    by_name = {layer["name"]: layer for layer in config["layers"]}
    inputs = [name for name, _, _ in config["input_layers"]]
    # The order upstream unpacks `nnModel.inputs` in.
    wanted = ["input_pfp", "input_rxnfp", "input_c1", "input_r1", "input_r2", "input_s1", "input_s2"]
    if inputs != wanted:
        raise SystemExit(f"the model's inputs are {inputs}, not {wanted}")
    shape = lambda name: by_name[name]["config"]["batch_input_shape"][1]
    fp_len = shape("input_pfp")
    if shape("input_rxnfp") != fp_len:
        raise SystemExit("the two fingerprints are of different widths")
    widths = {head: shape(f"input_{head}") for head in HEADS}

    feeds = lambda name: [node[0] for node in by_name[name]["inbound_nodes"][0]]
    trunk = "dropout_1"
    if feeds("fp_transform1") != ["concatenate_1"] or feeds("concatenate_1") != ["input_pfp", "input_rxnfp"]:
        raise SystemExit("the first layer is not over [product, reaction]")
    if feeds("fp_transform2") != ["fp_transform1"] or feeds(trunk) != ["fp_transform2"]:
        raise SystemExit("the trunk is not fp_transform1 -> fp_transform2 -> dropout_1")
    seen = [trunk]
    for head in ORDER:
        source = feeds(f"{head}_h1")
        if len(seen) == 1:
            if source != seen:
                raise SystemExit(f"{head}_h1 is fed by {source}")
        elif feeds(source[0]) != seen:
            raise SystemExit(f"{head}_h1 is fed by {feeds(source[0])}, not {seen}")
        if feeds(f"{head}_h2") != [f"{head}_h1"] or feeds(head) != [f"{head}_h2"]:
            raise SystemExit(f"{head} is not h1 -> h2 -> softmax")
        if feeds(f"{head}_dense") != [f"input_{head}"]:
            raise SystemExit(f"{head}_dense is not over its own input")
        seen = seen + [f"{head}_dense"]
    if feeds(feeds("T_h1")[0]) != seen or feeds("T") != ["T_h1"]:
        raise SystemExit("the temperature is not over the trunk and all five choices")

    for name, _, out, activation in expected_layers(fp_len, widths):
        layer = by_name[name]
        got = (layer["class_name"], layer["config"]["units"], layer["config"]["activation"], layer["config"]["use_bias"])
        if got != ("Dense", out, activation, True):
            raise SystemExit(f"{name} is {got}, expected a Dense of {out} with {activation} and a bias")
    return fp_len, widths


def read_weights(path: Path, layers) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    out = {}
    with h5py.File(path, "r") as file:
        for name, inputs, outputs, _ in layers:
            group = file[name]
            kernel = np.asarray(group[f"{name}/kernel"])
            bias = np.asarray(group[f"{name}/bias"])
            if kernel.dtype != np.float32 or bias.dtype != np.float32:
                raise SystemExit(f"{name} is not float32")
            if kernel.shape != (inputs, outputs) or bias.shape != (outputs,):
                raise SystemExit(f"{name} is {kernel.shape} and {bias.shape}, expected ({inputs}, {outputs})")
            out[name] = (kernel, bias)
    return out


# -- the transcription the probes are made with ---------------------------------------

relu = lambda x: np.maximum(x, np.float32(0))


def softmax(x: np.ndarray) -> np.ndarray:
    e = np.exp(x - x.max())
    return e / e.sum()


def combos_of(weights, widths, product_bits, reactant_bits, fp_len):
    """`predict_top_combos` for one reaction, in upstream's loop order, then
    its ranking. Each combo is the five indices, the temperature and the
    score; None where two scores tie, which upstream's ranking cannot order
    and fails on."""
    f32 = np.float32
    dense = lambda name, x: x @ weights[name][0] + weights[name][1]
    pfp = np.zeros(fp_len, f32)
    pfp[product_bits] = 1
    rfp = np.zeros(fp_len, f32)
    rfp[reactant_bits] = 1
    trunk = relu(dense("fp_transform2", relu(dense("fp_transform1", np.concatenate([pfp, pfp - rfp])))))

    def head(name, chosen):
        x = np.concatenate([trunk, *chosen])
        return softmax(dense(name, np.tanh(dense(f"{name}_h2", relu(dense(f"{name}_h1", x))))))

    def embed(name, index):
        one = np.zeros(widths[name], f32)
        one[index] = 1
        return relu(dense(f"{name}_dense", one))

    top = lambda prediction, k: prediction.argsort()[-k:][::-1]

    out = []

    def descend(depth, chosen, indices, score):
        if depth == len(ORDER):
            x = np.concatenate([trunk, *chosen])
            temperature = dense("T", relu(dense("T_h1", x)))[0]
            out.append((*indices, float(temperature), score))
            return
        name = ORDER[depth]
        prediction = head(name, chosen)
        for index in top(prediction, RANKS[name]):
            # float32 times float32, left to right, as upstream's product is.
            descend(depth + 1, chosen + [embed(name, index)], indices + [int(index)],
                    prediction[index] if score is None else f32(score * prediction[index]))

    descend(0, [], [], None)
    scores = [combo[-1] for combo in out]
    if len(set(float(score) for score in scores)) != len(scores):
        return None
    ranked = sorted(out, key=lambda combo: -float(combo[-1]))
    return [[*combo[:5], combo[5], float(combo[6])] for combo in ranked]


def bits_of(smiles: str, fp_len: int):
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    fp = AllChem.GetMorganFingerprintAsBitVect(
        mol, FP_RADIUS, nBits=fp_len, useChirality=USE_CHIRALITY, useFeatures=USE_FEATURES
    )
    return sorted(fp.GetOnBits())


def main() -> None:
    source, corpus, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)

    fp_len, widths = check_architecture(json.loads((source / "model.json").read_text()))
    layers = expected_layers(fp_len, widths)
    weights = read_weights(source / "weights.h5", layers)

    blob = b"".join(
        weights[name][0].astype("<f4").tobytes() + weights[name][1].astype("<f4").tobytes()
        for name, _, _, _ in layers
    )
    (out / "weights.bin").write_bytes(blob)

    labels = {head: labels_of(source / f"{head}_dict.pickle", widths[head]) for head in HEADS}
    meta = {
        "layers": [[name, inputs, outputs] for name, inputs, outputs, _ in layers],
        "fp_len": fp_len,
        "fp_radius": FP_RADIUS,
        "use_chirality": USE_CHIRALITY,
        "use_features": USE_FEATURES,
        "labels": labels,
        "ehs": solvent_scores(source / "ehs_solvent_scores.csv"),
        "weights_sha256": hashlib.sha256(blob).hexdigest(),
    }
    (out / "meta.json").write_text(json.dumps(meta, sort_keys=True) + "\n")

    probes = []
    for line in corpus.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        reactants, _, product = line.split(">")
        product_bits, reactant_bits = bits_of(product, fp_len), bits_of(reactants, fp_len)
        if product_bits is None or reactant_bits is None:
            continue
        combos = combos_of(weights, widths, product_bits, reactant_bits, fp_len)
        probes.append({"reaction": line, "product_bits": product_bits, "reactant_bits": reactant_bits, "combos": combos})
        if len(probes) == PROBES:
            break
    if len(probes) < PROBES:
        raise SystemExit(f"only {len(probes)} probes from {corpus}")
    tied = sum(1 for probe in probes if probe["combos"] is None)
    # A probe set where one answer is given for everything would pass for free.
    firsts = {tuple(probe["combos"][0][:5]) for probe in probes if probe["combos"]}
    if len(firsts) < 5:
        raise SystemExit(f"the probes' first conditions are only {len(firsts)} different ones")
    (out / "probes.json").write_text(json.dumps({"probes": probes, "tied": tied, "distinct_first": len(firsts)}) + "\n")
    print(json.dumps({"layers": len(layers), "floats": len(blob) // 4, "fp_len": fp_len, "widths": widths,
                      "probes": len(probes), "tied": tied, "distinct_first": len(firsts),
                      "solvents": len(meta["ehs"])}))


if __name__ == "__main__":
    main()
