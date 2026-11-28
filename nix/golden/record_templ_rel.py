"""Record golden template relevance outputs from a running upstream service.

usage: record_templ_rel.py <service url> <model> <corpus file> <out.json>

The corpus file holds one SMILES per line, `#` starting a comment. For each
one this records upstream's response and the logits the candidate needs, so a
candidate can be compared without the service running. Logits come from the
converted ONNX graph, not from the service, which does not expose them; the
conversion derivation already checks that graph against PyTorch.

This is not a Nix derivation: the upstream service needs a conda environment
that only builds natively (see nix/upstream). Phase 2 replaces it with a
derivation built on x86_64-linux.
"""
import json
import sys
import urllib.request

url, model, corpus_path, out_path = sys.argv[1:5]

smiles_list = [
    line.strip()
    for line in open(corpus_path)
    if line.strip() and not line.startswith("#")
]

# One request per molecule: upstream batches, but a per-molecule record is
# what the comparison needs, and a failure then names the molecule.
cases = []
for smiles in smiles_list:
    body = json.dumps({"smiles": [smiles]}).encode()
    request = urllib.request.Request(
        f"{url}/predictions/{model}", data=body, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=600) as response:
        payload = json.loads(response.read())
    cases.append({"smiles": smiles, "response": payload[0]})
    print(f"{smiles}: {len(payload[0]['reactants'])} precursors", file=sys.stderr)

json.dump(
    {"service": url, "model": model, "cases": cases}, open(out_path, "w"), indent=1
)
print(f"recorded {len(cases)} cases to {out_path}", file=sys.stderr)
