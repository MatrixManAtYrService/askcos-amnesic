"""Record what upstream's atom mapper makes of a corpus of reactions.

usage: upstream-python-rxnmapper record_atom_map.py <corpus> <out.json>

Run inside the `atom_map/rxnmapper` module's own environment, so it is that
environment's `rxnmapper`, `transformers`, PyTorch and RDKit that answer:
the service is `RXNMapper().get_attention_guided_atom_maps(batch)` and
nothing else (`rxnmapper_server.py`).

Per line of the corpus (`reactants>>product`, as `expand_one` writes them):

  given          the line
  reaction       what the transformer is asked: `process_reaction` and the
                 format with tildes; null where that raises
  ids            the tokenizer's `input_ids` for it, unpadded
  vector         `pxr_mapping_vector`: for each product atom, its reactant atom
  confidences    each product atom's confidence
  confidence     their product, which is what the service answers
  mapped_rxn     what the service answers
  row_max        each row of the head's attention at its largest, so the
                 network can be told from the mapping when they differ
  batched        `mapped_rxn` when the corpus is asked 256 at a time, as the
                 service asks it; `same_as_alone` says whether that differed
  failed         why, where the reaction alone raises (the service: `None`)

The second half, which needs `expand_one`'s environment, is
`record_atom_map_expand.py`.
"""

import json
import platform
import sys
from pathlib import Path

import numpy
import rdkit
import torch
import transformers
from rxn.chemutils.reaction_smiles import ReactionFormat, parse_any_reaction_smiles, to_reaction_smiles
from rxnmapper import RXNMapper
from rxnmapper.smiles_utils import process_reaction

try:
    from importlib.metadata import version
except ImportError:  # Python 3.7
    from importlib_metadata import version

corpus, out = Path(sys.argv[1]), Path(sys.argv[2])
reactions = [line.strip() for line in corpus.read_text().splitlines()]
reactions = [line for line in reactions if line and not line.startswith("#")]

mapper = RXNMapper()
cases = []
for given in reactions:
    case = {"given": given, "reaction": None}
    try:
        processed = process_reaction(parse_any_reaction_smiles(given))
        case["reaction"] = to_reaction_smiles(processed, reaction_format=ReactionFormat.STANDARD_WITH_TILDE)
        encoded = mapper.tokenizer.batch_encode_plus([case["reaction"]], padding=True, return_tensors="pt")
        case["ids"] = encoded["input_ids"][0].tolist()
    except Exception as error:  # what the service would also meet, below
        case["prepare_failed"] = f"{type(error).__name__}: {error}"
    try:
        made = mapper.get_attention_guided_atom_maps([given], detailed_output=True)[0]
        case["vector"] = [int(value) for value in made["pxr_mapping_vector"]]
        case["confidences"] = [float(value) for value in made["pxr_confidences"]]
        case["confidence"] = float(made["confidence"])
        case["mapped_rxn"] = made["mapped_rxn"]
        case["row_max"] = [float(value) for value in made["tokensxtokens_attns"].max(axis=1)]
        if list(made["tokens"]) != mapper.tokenize_for_model(case["reaction"]):
            raise AssertionError("the scorer's tokens are not the reaction's")
    except Exception as error:
        case["failed"] = f"{type(error).__name__}: {error}"
    cases.append(case)

# As `RXNMapperApi.map_reactions` asks: 256 at a time, 32 when any is long,
# and each alone when a batch raises.
batch_size = 32 if any(len(given) > 300 for given in reactions) else 256
for start in range(0, len(reactions), batch_size):
    batch = reactions[start : start + batch_size]
    try:
        outcomes = mapper.get_attention_guided_atom_maps(batch)
    except Exception:
        outcomes = []
        for given in batch:
            try:
                outcomes.append(mapper.get_attention_guided_atom_maps([given])[0])
            except Exception:
                outcomes.append(None)
    for case, outcome in zip(cases[start : start + batch_size], outcomes):
        case["batched"] = None if outcome is None else outcome["mapped_rxn"]
        case["same_as_alone"] = case["batched"] == case.get("mapped_rxn")

out.write_text(
    json.dumps(
        {
            "what": "upstream's atom_map/rxnmapper over a corpus, from inside its own environment",
            "corpus": corpus.name,
            "versions": {
                "python": platform.python_version(),
                "platform": f"{platform.system()} {platform.machine()}",
                "rdkit": rdkit.__version__,
                "torch": torch.__version__,
                "transformers": transformers.__version__,
                "numpy": numpy.__version__,
                "rxnmapper": version("rxnmapper"),
                "rxn-chem-utils": version("rxn-chem-utils"),
            },
            "batch_size": batch_size,
            "cases": cases,
        },
        indent=1,
    )
    + "\n"
)
answered = [case for case in cases if "mapped_rxn" in case]
print(
    json.dumps(
        {
            "cases": len(cases),
            "answered": len(answered),
            "failed": len(cases) - len(answered),
            "batched_differs": sum(1 for case in cases if not case["same_as_alone"]),
        }
    )
)
