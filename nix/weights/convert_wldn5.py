"""Convert upstream's WLDN5 forward predictor into a flat binary, and record
what upstream's own code makes of real reactions.

usage: convert_wldn5.py <wldn5 source> <corpus> <out dir>

Writes:
  weights.bin  both trained models (`pistachio`, `uspto_500k`), each its
               bond-change classifier (`core`) and its candidate ranker
               (`rank`), every tensor in the order meta.json lists, float32
               little-endian. A kernel is row-major with shape (in, out), the
               orientation TensorFlow multiplies in (`x @ W + b`), and its
               bias follows it where it has one.
  meta.json    the tensors in blob order, the constants of upstream's code
               the port restates, and the digest of weights.bin.
  probes.json  reactions from the corpus, and for each what **upstream's own
               Python, run on TensorFlow**, made of it at every stage: the
               graph it read, the bonds its classifier proposed, the
               candidates it enumerated, the ranker's score for each, the
               products its editing wrote, and the answer its service gives.
               `modules/forward_wldn5` is held to these.
               Architecture- and RDKit-dependent on purpose, as fast_filter's
               are: the numbers are this machine's TensorFlow over this
               RDKit's reading of the molecules. Only weights.bin can be
               bundled as a fixed artifact.

**Ported, not converted**, for fast_filter's reasons (`convert_fast_filter.py`)
and one more: the ranker is handed every candidate at once, 1500 of them at
most, each a whole copy of the molecule. That is a tensor of
candidates x atoms x 10 x 505 floats before the first layer, which a server
has room for and a tab does not. Written out, a candidate is scored on its
own and the memory is one molecule's.

The two networks, read node by node from the SavedModels' graphs:

  core   h = fatoms.W                                    (no bias, no activation)
         three times: k   = sum_nbrs(nei_atom(h_nbr) * nei_bond(f_bond)) * self(h)
                      h   = relu(label([h, sum_nbrs relu(label_nei([h_nbr, f_bond]))]))
         with the last k: pair_ij = k_i + k_j
                      ctx_i   = sum_j sigmoid(att_score(relu(att_atom(pair_ij) + att_bin(bin_ij)))) * k_j
                      score_ij = score(relu(pair_atom(pair_ij) + pair_bin(bin_ij) + pair_ctx(ctx_i + ctx_j)))
  rank   h = fatoms.W, then three times
                      h   = relu(label([h, sum_nbrs relu(label_nei([h_nbr, f_bond]))]))
         for a candidate c, with d = h_c - h_reactants over c's own graph:
                      g   = sum_atoms relu(diff([d, sum_nbrs relu(diff_nei([d_nbr, f_bond]))]))
                      score_c = score(relu(hidden(g))) + the classifier's scores of c's bonds

The SavedModels carry an optimizer, which TensorFlow will only restore with
Keras beside it, and nixpkgs' TensorFlow has none. So the serving signature
is run through a TF1 session, which needs no Keras, and the variables are
read from the checkpoint by name. Upstream's `wln/wrapper.py`, which loads
with Keras, is the one file of upstream's this replaces; every other line
that runs here is upstream's.
"""

import hashlib
import json
import os
import sys
import types
from pathlib import Path

import numpy as np
import tensorflow as tf

source, corpus_path, out_dir = Path(sys.argv[1]).resolve(), Path(sys.argv[2]), Path(sys.argv[3])
out_dir.mkdir(parents=True, exist_ok=True)

MODELS = ["pistachio", "uspto_500k"]


class TFSavedModelWrapper:
    """Upstream's `wln.wrapper.TFSavedModelWrapper`, without Keras."""

    def __init__(self, path, dtypes):
        self.dtypes = dtypes
        self.session = tf.compat.v1.Session(graph=tf.Graph())
        with self.session.graph.as_default():
            served = tf.compat.v1.saved_model.loader.load(self.session, ["serve"], str(source / path))
        self.signature = served.signature_def["serving_default"]

    def predict(self, inputs):
        feed = {
            self.signature.inputs[f"input_{i + 1}"].name: np.asarray(value, dtype=self.dtypes[i])
            for i, value in enumerate(inputs)
        }
        return tf.constant(self.session.run(self.signature.outputs["output_1"].name, feed))


stand_in = types.ModuleType("wln.wrapper")
stand_in.TFSavedModelWrapper = TFSavedModelWrapper
sys.modules["wln.wrapper"] = stand_in
sys.path.insert(0, str(source))

from rdkit import Chem, RDLogger, rdBase  # noqa: E402
from rdkit.Chem import Descriptors  # noqa: E402

RDLogger.DisableLog("rdApp.*")

import template_free  # noqa: E402
from wln import constants  # noqa: E402
from wln.core import mol_graph as core_graph  # noqa: E402
from wln.core.utils import gen_cand_single  # noqa: E402
from wln.predict import WLNForwardPredictor  # noqa: E402
from wln.rank import mol_graph as rank_graph  # noqa: E402
from wln.rank import utils as rank_utils  # noqa: E402
from wln.rank.eval_by_smiles import edit_mol_smiles  # noqa: E402
from wln.utils import get_atom_idx, set_map  # noqa: E402

# -- the weights ------------------------------------------------------------------
#
# (name, checkpoint key of the kernel, checkpoint key of the bias or None,
# rows, columns). The layers of the two custom layers are saved as
# `variables/<n>` in the order they were made, which is the order they are
# called in; the ones the model itself owns have their names.
CORE = [
    ("atom", "variables/0", None, 82, 300),
    ("nei_atom", "variables/1", None, 300, 300),
    ("nei_bond", "variables/2", None, 6, 300),
    ("self", "variables/3", None, 300, 300),
    ("label_nei", "variables/4", "variables/5", 306, 300),
    ("label", "variables/6", "variables/7", 600, 300),
    ("att_atom", "variables/8", None, 300, 300),
    ("att_bin", "variables/9", "variables/10", 11, 300),
    ("att_score", "variables/11", "variables/12", 300, 1),
    ("pair_atom", "atom_feature/kernel", None, 300, 300),
    ("pair_bin", "bin_feature/kernel", None, 11, 300),
    ("pair_ctx", "ctx_feature/kernel", "ctx_feature/bias", 300, 300),
    ("score", "score/kernel", "score/bias", 300, 5),
]
RANK = [
    ("atom", "variables/0", None, 89, 500),
    ("label_nei", "variables/1", "variables/2", 505, 500),
    ("label", "variables/3", "variables/4", 1000, 500),
    ("diff_nei", "variables/5", "variables/6", 505, 500),
    ("diff", "variables/7", "variables/8", 1000, 500),
    ("hidden", "rex_hidden/kernel", "rex_hidden/bias", 500, 500),
    ("score", "score/kernel", "score/bias", 500, 1),
]

blob = bytearray()
tensors = []
for model in MODELS:
    for part, wanted in (("core", CORE), ("rank", RANK)):
        path = source / "data" / model / part / "1" / "variables" / "variables"
        reader = tf.train.load_checkpoint(str(path))
        shapes = {
            key.removesuffix("/.ATTRIBUTES/VARIABLE_VALUE"): shape
            for key, shape in reader.get_variable_to_shape_map().items()
            if key.endswith("/.ATTRIBUTES/VARIABLE_VALUE")
            and not key.startswith(("keras_api", "optimizer"))
            and ".OPTIMIZER_SLOT" not in key
        }
        # The two models were saved by different TensorFlows: one calls the
        # custom layers' weights `variables/<n>`, the other
        # `trainable_variables/<n>`. Every one of them is trainable, so the
        # numbering is the same, and the probes of each model say so.
        prefix = "trainable_" if any(key.startswith("trainable_variables/") for key in shapes) else ""
        spelled = lambda key: prefix + key if key and key.startswith("variables/") else key  # noqa: E731
        named = {spelled(key) for _, kernel, bias, _, _ in wanted for key in (kernel, bias) if key}
        if set(shapes) != named:
            raise SystemExit(f"{path}: the variables are {sorted(shapes)}, expected {sorted(named)}")
        for name, kernel, bias, rows, columns in wanted:
            kernel, bias = spelled(kernel), spelled(bias)
            weight = np.ascontiguousarray(reader.get_tensor(f"{kernel}/.ATTRIBUTES/VARIABLE_VALUE"), dtype=np.float32)
            if weight.shape != (rows, columns):
                raise SystemExit(f"{model}/{part}/{name}: kernel is {weight.shape}, expected {(rows, columns)}")
            blob += weight.tobytes(order="C")
            if bias:
                offset = np.ascontiguousarray(reader.get_tensor(f"{bias}/.ATTRIBUTES/VARIABLE_VALUE"), dtype=np.float32)
                if offset.shape != (columns,):
                    raise SystemExit(f"{model}/{part}/{name}: bias is {offset.shape}, expected {(columns,)}")
                blob += offset.tobytes(order="C")
            tensors.append([model, part, name, rows, columns, bool(bias)])

(out_dir / "weights.bin").write_bytes(bytes(blob))

# What the port restates of upstream's code, read from upstream's code here
# so that a change there fails the port's own check of them.
ranker = template_free.WLNForwardPredictor  # the class the service loads
meta = {
    "format": "askcos-forward-wldn5-weights/1",
    "models": MODELS,
    "tensors": tensors,
    "elements": constants.ELEMENTS,
    "max_neighbours": core_graph.max_nb,
    "core_atom_features": core_graph.atom_fdim,
    "core_bond_features": core_graph.bond_fdim,
    "binary_features": core_graph.binary_fdim,
    "rank_atom_features": rank_graph.atom_fdim,
    "rank_bond_features": rank_graph.bond_fdim,
    "bond_orders": [constants.BOND_INDEX_TO_ORDER[i] for i in range(len(constants.BOND_INDEX_TO_ORDER))],
    "weights_sha256": hashlib.sha256(bytes(blob)).hexdigest(),
    "weights_bytes": len(blob),
}

# -- the probes ------------------------------------------------------------------
#
# Upstream's own steps, taken one at a time so that each can be written down.
# `WLNForwardPredictor.predict` is `set_map`, the classifier, and the ranker;
# the ranker is `smiles2graph`, the network, and `enumerate_outcomes`; the
# service's `evaluate` is `predict` and its own bookkeeping.

NK = 80  # `gen_cand_single`'s default, which is what `predict` leaves it at
CUTOFF, CORE_SIZE, TOP_N = 1500, 16, 100  # `WLNCandidateRanker`'s and `predict`'s


def describe(mapped):
    """The graph of a mapped SMILES, as `nix/chem/forward.cpp` hands it over.

    The features are upstream's own functions'. The rest restates the first
    half of the ranker's `smiles2graph`, which keeps them in local variables:
    what follows this function in the port is checked against upstream's
    candidates and scores, so a mistake here is a failed probe.
    """
    mol = Chem.MolFromSmiles(mapped)
    n_atoms, n_bonds = mol.GetNumAtoms(), mol.GetNumBonds()
    fatoms, fbonds, _, _, _ = core_graph.smiles2graph(mapped)
    rank_atoms = np.zeros((n_atoms, rank_graph.atom_fdim))
    rank_bonds = np.zeros((max(n_bonds, 1), rank_graph.bond_fdim))
    free = np.zeros((n_atoms,))
    flags = np.zeros((n_atoms,), dtype=int)
    for atom in mol.GetAtoms():
        idx = get_atom_idx(atom)
        rank_atoms[idx] = rank_graph.atom_features(atom)
        free[idx] += atom.GetTotalNumHs() + abs(atom.GetFormalCharge())
        number = atom.GetAtomicNum()
        if number == 6:
            flags[idx] |= 1
            if atom.GetIsAromatic() and any(n.GetAtomicNum() == 7 and n.GetDegree() == 2 for n in atom.GetNeighbors()):
                flags[idx] |= 2
        elif number == 7:
            free[idx] += 1 - atom.GetFormalCharge()
            flags[idx] |= 4
        elif number == 15:
            free[idx] += 1 - atom.GetFormalCharge()
            flags[idx] |= 8
        elif number == 8:
            flags[idx] |= 32
        elif number == 16:
            flags[idx] |= 16
    ends, kinds, rings = [], [], []
    for bond in mol.GetBonds():
        rank_bonds[bond.GetIdx()] = rank_graph.bond_features(bond)
        ends += [get_atom_idx(bond.GetBeginAtom()), get_atom_idx(bond.GetEndAtom())]
        kinds.append(constants.BOND_TYPES.index(bond.GetBondType()))
        rings.append(int(bond.IsInRing()))
    component = [0] * n_atoms
    pieces = mapped.split(".")
    for i, piece in enumerate(pieces):
        for atom in Chem.MolFromSmiles(piece).GetAtoms():
            component[get_atom_idx(atom)] = i
    flat = lambda array: [float(x) for x in np.asarray(array, dtype=np.float64).reshape(-1)]  # noqa: E731
    return {
        "mapped": mapped,
        "atoms": n_atoms,
        "core_atoms": flat(fatoms),
        "core_bonds": flat(fbonds),
        "rank_atoms": flat(rank_atoms),
        "rank_bonds": flat(rank_bonds),
        "ends": ends,
        "kinds": kinds,
        "rings": rings,
        "free": flat(free),
        "flags": [int(f) for f in flags],
        "component": component,
        "components": len(pieces),
    }


def probe(predictor, scorer, line):
    """Everything upstream makes of one line of the corpus, or how it fails."""
    smiles = line.split(">")[0] if ">" in line else line
    mapped = set_map(smiles)
    graph = describe(mapped)

    # The classifier: `WLNPairwiseAtomClassifier.predict`.
    scores = predictor.finder.model.predict(core_graph.smiles2graph_list_bin([mapped]))[0]
    bonds = gen_cand_single(scores, smiles=mapped, reagents=False)

    # The ranker: `WLNCandidateRanker.predict`, as far as its scores.
    inputs, configurations = rank_graph.smiles2graph(
        mapped, None, bonds, None, cutoff=CUTOFF, core_size=CORE_SIZE, testing=True
    )
    ranked = predictor.ranker.model.predict([np.expand_dims(value, axis=0) for value in inputs])

    # `enumerate_outcomes`, as far as the products of each candidate it reads:
    # the same lines, kept apart so that the products can be written down
    # before they are made a set of.
    squeezed = tf.squeeze(ranked, axis=0)
    _, top = tf.nn.top_k(squeezed, k=tf.minimum(TOP_N, tf.shape(squeezed)[0]))
    rmol = Chem.MolFromSmiles(mapped)
    rbonds = {}
    for bond in rmol.GetBonds():
        a1, a2 = get_atom_idx(bond.GetBeginAtom()), get_atom_idx(bond.GetEndAtom())
        rbonds[(min(a1, a2), max(a1, a2))] = constants.BOND_TYPES.index(bond.GetBondType())
    picked = []
    for idx in top.numpy():
        edits = []
        for x, y, t, _ in configurations[idx]:
            if ((x, y) not in rbonds and t > 0) or ((x, y) in rbonds and rbonds[(x, y)] != t):
                edits.append((x, y, constants.BOND_ORDER_TO_INDEX[t]))
        focused, rest = rank_utils.focus_mol(rmol, edits)
        products = edit_mol_smiles(focused, edits, atommap=False) + rest
        picked.append({
            "candidate": int(idx),
            "edits": [[int(x), int(y), int(t)] for x, y, t in edits],
            "products": products,
        })

    # And then as upstream runs it, whole.
    outcomes = rank_utils.enumerate_outcomes(mapped, configurations, ranked, top_n=TOP_N, atommap=False)
    answer = scorer.evaluate(reactants=line, contexts=None)

    # What `evaluate` asks RDKit of each fragment it meets.
    fragments = {}
    for outcome in outcomes:
        for fragment in outcome["smiles"].split("."):
            mol = Chem.MolFromSmiles(fragment)
            if not mol:
                fragments[fragment] = None
                continue
            canonical = Chem.MolToSmiles(mol)
            fragments[fragment] = [canonical, float(Descriptors.MolWt(Chem.MolFromSmiles(canonical)))]

    return {
        "graph": graph,
        "bonds": [[int(x), int(y), float(order), float(score)] for x, y, order, score in bonds],
        "configurations": [
            [[int(x), int(y), float(t), float(v)] for x, y, t, v in configuration] for configuration in configurations
        ],
        "scores": [float(score) for score in np.asarray(ranked).reshape(-1)],
        "picked": picked,
        # A set, joined in whatever order this process's hash seed gave it:
        # sorted here, which is all `evaluate` reads of it.
        "outcomes": [
            {"rank": o["rank"], "smiles": sorted(o["smiles"].split(".")), "score": o["score"], "prob": o["prob"]}
            for o in outcomes
        ],
        "fragments": fragments,
        "answer": answer,
    }


lines = []
for line in corpus_path.read_text().splitlines():
    line = line.strip()
    if line and not line.startswith("#"):
        lines.append(line)

# Every line through the default model, and every fourth through the other:
# the code is the same and the weights are not.
probes = []
failed = 0
for number, model in enumerate(MODELS):
    predictor = WLNForwardPredictor()
    predictor.load(model_name=model)
    scorer = template_free.TemplateFreeNeuralNetScorer(model=predictor)
    for index, line in enumerate(lines):
        if number and index % 4:
            continue
        try:
            probes.append({"model": model, "reactants": line, **probe(predictor, scorer, line)})
        except Exception as error:  # noqa: BLE001 -- the service catches all of them, and answers FAIL
            failed += 1
            probes.append({"model": model, "reactants": line, "fails": type(error).__name__})

# UPSTREAM QUIRK: `edit_mol_smiles` asks a bond its type after removing it,
# which reads freed memory, and two of its special cases turn on the answer.
# What this machine's allocator leaves there is part of what was recorded
# above, so it is recorded too: the same question, asked the same way.
asked = Chem.RWMol(Chem.MolFromSmiles("CC=O"))
removed = asked.GetBondBetweenAtoms(1, 2)
asked.RemoveBond(1, 2)
read = removed.GetBondTypeAsDouble()
if read not in (0.0, 2.0):
    raise SystemExit(f"a removed double bond reads as {read}: neither what it was nor nothing")

answered = [p for p in probes if "fails" not in p]
if len(answered) < 40:
    raise SystemExit(f"only {len(answered)} of the corpus's lines were answered: the probes would check little")
if not failed:
    raise SystemExit("no line of the corpus failed: the probes would not check what a failure is")

meta["probes"] = {
    "answered": len(answered),
    "failed": failed,
    "candidates_most": max(len(p["configurations"]) for p in answered),
    "atoms_most": max(p["graph"]["atoms"] for p in answered),
    "removed_bond_reads_as_it_was": read == 2.0,
    "rdkit": rdBase.rdkitVersion,
    "tensorflow": tf.__version__,
}
(out_dir / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")
(out_dir / "probes.json").write_text(json.dumps({"probes": probes}) + "\n")
print(json.dumps(meta["probes"]))
