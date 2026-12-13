"""Convert RXNMapper's ALBERT into an ONNX graph that answers one attention head.

usage: convert_rxnmapper.py <model dir> <reaction corpus> <out dir>

`<model dir>` is `rxnmapper/models/transformers/albert_heads_8_uspto_all_1310k`
out of the `rxnmapper==0.3.0` wheel, which is what upstream's
`atom_map/rxnmapper` service installs and loads (`RXNMapper()` with no
config): `config.json`, `pytorch_model.bin`, `vocab.txt`.

Writes:
  model.onnx   input_ids and attention_mask (int64, batch x tokens) to
               `attention` (float32, batch x tokens x tokens): the attention
               probabilities of layer 10, head 5, which is all RXNMapper
               reads of the network (`core.py`, `convert_batch_to_attns`:
               `layers = [10]`, `head = 5`, a mean over one layer).
  meta.json    the vocabulary in id order, the special tokens' ids, the
               layer and head, the neighbour multiplier (90), the longest
               sequence the position table holds, and the graph's digest.
  probes.json  token ids for corpus lines and what PyTorch answers for them,
               whole for the short ones and as each row's largest entry for
               the rest.

**Converted, and the network written out here rather than taken from
`transformers`.** What upstream runs is `transformers.AlbertModel`, whatever
release pip resolves for Python 3.8 (4.46.3 when this was written). nixpkgs
carries another major version, and the model is small enough to state: one
shared layer applied twelve times over a 128-wide embedding projected to
256. The class below is that arithmetic over the checkpoint's own tensors,
by name, and it stops where RXNMapper stops reading: ten whole layers, then
the queries and keys of the eleventh for one head. So the graph is a sixth
smaller than the model and has no output nobody reads.

That makes these probes a transcription, as scscore's and the condition
recommender's are: they say the graph is the arithmetic written here. Whether
that is upstream's is the recording's question (`nix/golden`), where
upstream's own interpreter answers with `transformers` itself.

The checkpoint is a pickle, and is read with `weights_only=True`: tensors
and nothing else.

What this refuses: a config that is not the architecture described, a
checkpoint missing a tensor named here or holding one of another shape, a
vocabulary whose length is not the embedding's, and a graph ONNX Runtime
answers differently from PyTorch.
"""

import hashlib
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import onnxruntime
import torch

# `RXNMapper.__init__`'s defaults, which upstream's service does not override.
LAYER = 10
HEAD = 5
ATTENTION_MULTIPLIER = 90.0

# `smiles_utils.py`, `SMI_REGEX_PATTERN`.
SMI_REGEX = r"(\[[^\]]+]|Br?|Cl?|N|O|S|P|F|I|b|c|n|o|s|p|\(|\)|\.|=|#|-|\+|\\|\/|:|~|@|\?|>>?|\*|\$|\%[0-9]{2}|[0-9])"

PROBES = 48
WHOLE = 8  # probes whose whole matrix is kept
BOUND = 2e-5  # ONNX Runtime against PyTorch, on a probability

model_dir, corpus, out_dir = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
out_dir.mkdir(parents=True, exist_ok=True)

config = json.loads((model_dir / "config.json").read_text())
expected = {
    "model_type": "albert",
    "embedding_size": 128,
    "hidden_size": 256,
    "intermediate_size": 512,
    "num_attention_heads": 8,
    "num_hidden_layers": 12,
    "num_hidden_groups": 1,
    "inner_group_num": 1,
    "hidden_act": "gelu",
    "max_position_embeddings": 512,
    "type_vocab_size": 2,
}
for key, value in expected.items():
    if config.get(key) != value:
        sys.exit(f"config.json: {key} is {config.get(key)!r}, and this conversion is written for {value!r}")
if not LAYER < config["num_hidden_layers"] or not HEAD < config["num_attention_heads"]:
    sys.exit("the layer and head RXNMapper reads are not in this model")

vocab = (model_dir / "vocab.txt").read_text(encoding="utf-8").split("\n")
if vocab[-1] == "":
    vocab.pop()
if len(vocab) != config["vocab_size"]:
    sys.exit(f"vocab.txt has {len(vocab)} lines and the embedding {config['vocab_size']} rows")
ids = {token: index for index, token in enumerate(vocab)}
special = {}
for name in ("[PAD]", "[UNK]", "[CLS]", "[SEP]"):
    if name not in ids:
        sys.exit(f"vocab.txt has no {name}")
    special[name] = ids[name]
if special["[PAD]"] != config["pad_token_id"]:
    sys.exit("[PAD] is not the config's pad_token_id")

state = torch.load(model_dir / "pytorch_model.bin", map_location="cpu", weights_only=True)
LAYER_PREFIX = "albert.encoder.albert_layer_groups.0.albert_layers.0."
SHAPES = {
    "albert.embeddings.word_embeddings.weight": (config["vocab_size"], 128),
    "albert.embeddings.position_embeddings.weight": (512, 128),
    "albert.embeddings.token_type_embeddings.weight": (2, 128),
    "albert.embeddings.LayerNorm.weight": (128,),
    "albert.embeddings.LayerNorm.bias": (128,),
    "albert.encoder.embedding_hidden_mapping_in.weight": (256, 128),
    "albert.encoder.embedding_hidden_mapping_in.bias": (256,),
    LAYER_PREFIX + "attention.query.weight": (256, 256),
    LAYER_PREFIX + "attention.query.bias": (256,),
    LAYER_PREFIX + "attention.key.weight": (256, 256),
    LAYER_PREFIX + "attention.key.bias": (256,),
    LAYER_PREFIX + "attention.value.weight": (256, 256),
    LAYER_PREFIX + "attention.value.bias": (256,),
    LAYER_PREFIX + "attention.dense.weight": (256, 256),
    LAYER_PREFIX + "attention.dense.bias": (256,),
    LAYER_PREFIX + "attention.LayerNorm.weight": (256,),
    LAYER_PREFIX + "attention.LayerNorm.bias": (256,),
    LAYER_PREFIX + "ffn.weight": (512, 256),
    LAYER_PREFIX + "ffn.bias": (512,),
    LAYER_PREFIX + "ffn_output.weight": (256, 512),
    LAYER_PREFIX + "ffn_output.bias": (256,),
    LAYER_PREFIX + "full_layer_layer_norm.weight": (256,),
    LAYER_PREFIX + "full_layer_layer_norm.bias": (256,),
}
for name, shape in SHAPES.items():
    if name not in state:
        sys.exit(f"pytorch_model.bin has no {name}")
    if tuple(state[name].shape) != shape:
        sys.exit(f"{name} is {tuple(state[name].shape)}, not {shape}")
    if state[name].dtype != torch.float32:
        sys.exit(f"{name} is {state[name].dtype}, not float32")
unread = sorted(name for name in state if name not in SHAPES)


class OneHead(torch.nn.Module):
    """`AlbertModel` as far as layer LAYER's attention probabilities, head HEAD.

    `transformers/models/albert/modeling_albert.py`: `AlbertEmbeddings`
    (word + position + token type 0, LayerNorm), `embedding_hidden_mapping_in`,
    then `AlbertLayer` LAYER times: self-attention, a dense over its output,
    LayerNorm of that plus the input, the feed-forward with the exact GELU
    (`hidden_act: gelu`), LayerNorm of that plus its input. Dropout is the
    identity at inference. A padded position is kept out of every softmax by
    adding float32's lowest value, as `get_extended_attention_mask` does.
    """

    def __init__(self):
        super().__init__()
        for name in SHAPES:
            self.register_buffer(self.short(name), state[name].clone())
        self.heads = config["num_attention_heads"]
        self.width = config["hidden_size"] // self.heads
        self.eps = config["layer_norm_eps"]

    @staticmethod
    def short(name):
        return name.replace(LAYER_PREFIX, "layer.").replace("albert.", "").replace(".", "_")

    def tensor(self, name):
        return getattr(self, self.short(name if name.startswith("albert.") else LAYER_PREFIX + name))

    def norm(self, x, name):
        weight = self.tensor(name + ".weight")
        return torch.nn.functional.layer_norm(x, (int(weight.shape[0]),), weight, self.tensor(name + ".bias"), self.eps)

    def dense(self, x, name):
        return torch.nn.functional.linear(x, self.tensor(name + ".weight"), self.tensor(name + ".bias"))

    def split(self, x):
        batch, tokens, _ = x.shape
        return x.view(batch, tokens, self.heads, self.width).permute(0, 2, 1, 3)

    def forward(self, input_ids, attention_mask):
        tokens = input_ids.shape[1]
        positions = torch.arange(tokens, device=input_ids.device)
        x = (
            self.tensor("albert.embeddings.word_embeddings.weight")[input_ids]
            + self.tensor("albert.embeddings.token_type_embeddings.weight")[0]
            + self.tensor("albert.embeddings.position_embeddings.weight")[positions]
        )
        x = self.norm(x, "albert.embeddings.LayerNorm")
        x = self.dense(x, "albert.encoder.embedding_hidden_mapping_in")
        away = (1.0 - attention_mask[:, None, None, :].to(torch.float32)) * torch.finfo(torch.float32).min
        scale = math.sqrt(self.width)
        for _ in range(LAYER):
            q = self.split(self.dense(x, "attention.query"))
            k = self.split(self.dense(x, "attention.key"))
            v = self.split(self.dense(x, "attention.value"))
            probs = torch.softmax(q @ k.transpose(-1, -2) / scale + away, dim=-1)
            context = (probs @ v).transpose(2, 1).flatten(2)
            attended = self.norm(x + self.dense(context, "attention.dense"), "attention.LayerNorm")
            inner = torch.nn.functional.gelu(self.dense(attended, "ffn"))
            x = self.norm(self.dense(inner, "ffn_output") + attended, "full_layer_layer_norm")
        q = self.split(self.dense(x, "attention.query"))[:, HEAD]
        k = self.split(self.dense(x, "attention.key"))[:, HEAD]
        return torch.softmax(q @ k.transpose(-1, -2) / scale + away[:, 0], dim=-1)


model = OneHead().eval()

# What `SmilesTokenizer` makes of a reaction: `[CLS]`, the pattern's matches
# (anything the pattern does not match is dropped, as `findall` drops it),
# `[SEP]`; a token outside the vocabulary is `[UNK]`.
pattern = re.compile(SMI_REGEX)


def encode(text):
    return [special["[CLS]"]] + [ids.get(token, special["[UNK]"]) for token in pattern.findall(text)] + [special["[SEP]"]]


lines = [line.strip() for line in corpus.read_text().splitlines()]
reactions = [line for line in lines if line and not line.startswith("#")]
step = max(1, len(reactions) // PROBES)
chosen = sorted(reactions[::step][:PROBES], key=len)
if len(chosen) < PROBES // 2:
    sys.exit(f"{corpus}: {len(chosen)} reactions is too few to probe with")

example = torch.tensor([encode(chosen[0]), encode(chosen[0])], dtype=torch.int64)
torch.onnx.export(
    model,
    (example, torch.ones_like(example)),
    str(out_dir / "model.onnx"),
    input_names=["input_ids", "attention_mask"],
    output_names=["attention"],
    dynamic_axes={
        "input_ids": {0: "batch", 1: "tokens"},
        "attention_mask": {0: "batch", 1: "tokens"},
        "attention": {0: "batch", 1: "tokens", 2: "tokens"},
    },
    opset_version=17,
    dynamo=False,
)

session = onnxruntime.InferenceSession(str(out_dir / "model.onnx"), providers=["CPUExecutionProvider"])


def both(batch):
    """A padded batch through PyTorch and through the graph: one matrix a row, cut to its own length."""
    longest = max(len(row) for row in batch)
    padded = np.full((len(batch), longest), special["[PAD]"], dtype=np.int64)
    mask = np.zeros((len(batch), longest), dtype=np.int64)
    for index, row in enumerate(batch):
        padded[index, : len(row)] = row
        mask[index, : len(row)] = 1
    with torch.no_grad():
        by_torch = model(torch.from_numpy(padded), torch.from_numpy(mask)).numpy()
    by_onnx = session.run(["attention"], {"input_ids": padded, "attention_mask": mask})[0]
    cut = lambda made: [made[index, : len(row), : len(row)] for index, row in enumerate(batch)]
    return cut(by_torch), cut(by_onnx)


encoded = [encode(reaction) for reaction in chosen]
if max(len(row) for row in encoded) > config["max_position_embeddings"]:
    sys.exit("a probe is longer than the position table")
alone_torch, alone_onnx = [], []
for row in encoded:
    by_torch, by_onnx = both([row])
    alone_torch.append(by_torch[0])
    alone_onnx.append(by_onnx[0])
batched_torch, batched_onnx = both(encoded)

worst_onnx = max(float(np.abs(a - b).max()) for a, b in zip(alone_torch, alone_onnx))
worst_batched = max(float(np.abs(a - b).max()) for a, b in zip(alone_torch, batched_onnx))
worst_rows = max(float(np.abs(a.sum(axis=1) - 1).max()) for a in alone_onnx)
if worst_onnx > BOUND:
    sys.exit(f"ONNX Runtime differs from PyTorch by {worst_onnx}, past {BOUND}")
if worst_batched > BOUND:
    sys.exit(f"a padded batch differs from each reaction alone by {worst_batched}, past {BOUND}")
if worst_rows > 1e-4:
    sys.exit(f"a row of probabilities sums to 1 within {worst_rows} only")

graph_sha256 = hashlib.sha256((out_dir / "model.onnx").read_bytes()).hexdigest()
meta = {
    "name": "atom_map_rxnmapper",
    "source": "rxnmapper==0.3.0, models/transformers/albert_heads_8_uspto_all_1310k",
    "vocab": vocab,
    "pad": special["[PAD]"],
    "unk": special["[UNK]"],
    "cls": special["[CLS]"],
    "sep": special["[SEP]"],
    "layer": LAYER,
    "head": HEAD,
    "attention_multiplier": ATTENTION_MULTIPLIER,
    "max_tokens": config["max_position_embeddings"],
    "graph_sha256": graph_sha256,
    "unread_tensors": len(unread),
    "onnx_vs_torch": worst_onnx,
    "batched_vs_alone": worst_batched,
}
(out_dir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")

probes = []
for index, (reaction, row, made) in enumerate(zip(chosen, encoded, alone_torch)):
    probe = {
        "reaction": reaction,
        "ids": row,
        "row_max": [float(value) for value in made.max(axis=1)],
        "row_argmax": [int(value) for value in made.argmax(axis=1)],
    }
    if index < WHOLE:
        probe["attention"] = [[float(value) for value in line] for line in made]
    probes.append(probe)
(out_dir / "probes.json").write_text(json.dumps({"bound": BOUND, "probes": probes}) + "\n")

print(json.dumps({k: v for k, v in meta.items() if k != "vocab"} | {"probes": len(probes), "vocab": len(vocab)}))
