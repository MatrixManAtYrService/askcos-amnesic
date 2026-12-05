"""Run the converted template relevance network over the candidate's own inputs.

usage: logits_templ_rel.py <onnx dir> <inputs.json> <out.json>

<onnx dir> is the output of nix/weights/convert_templ_rel.py: model.onnx and
meta.json. <inputs.json> is the output of nix/checks/wasm_inputs.mjs: the
canonical SMILES and fingerprint bits the WASM chemistry module produced.

The fingerprint deliberately does *not* come from native RDKit. In a browser
the only RDKit is the WASM one, so the logits the candidate acts on are the
ones its own fingerprint produces; computing them from a native fingerprint
instead would feed the candidate a vector it never saw, and would hide a
difference between the two RDKits rather than showing it. Whether that
fingerprint matches upstream's is the comparison's business, not this script's.
"""
import json
import sys

import numpy as np
import onnxruntime

onnx_dir, inputs_path, out_path = sys.argv[1:4]

meta = json.load(open(f"{onnx_dir}/meta.json"))
inputs = json.load(open(inputs_path))
if inputs["fp_size"] != meta["fp_size"] or inputs["radius"] != meta["radius"]:
    sys.exit(
        f"{inputs_path} was built with radius {inputs['radius']} size "
        f"{inputs['fp_size']}, the checkpoint wants {meta['radius']} / {meta['fp_size']}"
    )

session = onnxruntime.InferenceSession(
    f"{onnx_dir}/model.onnx", providers=["CPUExecutionProvider"]
)

cases = []
for case in inputs["cases"]:
    array = np.zeros((1, meta["fp_size"]), dtype=np.float32)
    array[0, case["bits"]] = 1.0
    logits = session.run(["logits"], {"fingerprint": array})[0][0]
    cases.append({**case, "logits": [float(x) for x in logits]})

json.dump(
    {"meta": meta, "rdkit_version": inputs["rdkit_version"], "cases": cases},
    open(out_path, "w"),
)
print(
    f"wrote {len(cases)} cases from WASM RDKit {inputs['rdkit_version']} to {out_path}",
    file=sys.stderr,
)
