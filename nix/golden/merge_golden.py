"""Merge the two halves of a recording into one file.

usage: merge_golden.py <responses.json> <upstream inputs.json> <out.json>

A recording has two parts, taken from different places:

  - what the service answered, over HTTP
  - what upstream's own RDKit made of the corpus first: canonical SMILES and
    fingerprint bits, read from inside the module's environment

The second part is what lets the comparison tell a ranking difference caused
by a different model input apart from a ranking bug in the port.
"""
import json
import sys
from pathlib import Path

responses_path, inputs_path, out_path = (Path(p) for p in sys.argv[1:4])
responses = json.loads(responses_path.read_text())
inputs = json.loads(inputs_path.read_text())

by_smiles = {case["smiles"]: case for case in inputs["cases"]}
missing = [case["smiles"] for case in responses["cases"] if case["smiles"] not in by_smiles]
if missing:
    print(
        f"the two halves cover different molecules; {len(missing)} answered but "
        f"not recorded as input, e.g. {missing[0]}",
        file=sys.stderr,
    )
    sys.exit(2)

recording = dict(responses)
recording["upstream_inputs"] = {
    "rdkit_version": inputs["rdkit_version"],
    "radius": inputs["radius"],
    "fp_size": inputs["fp_size"],
    "cases": {
        case["smiles"]: {"canonical": case["canonical"], "bits": case["bits"]}
        for case in inputs["cases"]
    },
}
out_path.write_text(json.dumps(recording, indent=1))
print(
    f"merged {len(responses['cases'])} answers with inputs from RDKit "
    f"{inputs['rdkit_version']} into {out_path}",
    file=sys.stderr,
)
