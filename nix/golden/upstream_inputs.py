"""Record what upstream's own RDKit makes of a corpus.

Run inside a module's environment, with its pinned source importable:

    nix run .#upstream-python-template_relevance -- \
        nix/golden/upstream_inputs.py <corpus> <out.json>

Imports the module's own `canonicalize_smiles` and `mol_smi_to_count_fp`
rather than restating them, so this records what the service actually feeds
its network: the canonical SMILES and the set bits of the fingerprint.

This exists because the candidate uses a different RDKit from upstream's pin,
and a chirality-aware Morgan fingerprint is not stable across those versions.
Without this recording, a ranking difference caused by a different input
vector looks identical to a ranking bug in the port.
"""
# Upstream's environment is Python 3.8, so no builtin generics at runtime.
from __future__ import annotations

import json
import sys
from pathlib import Path

from rdkit import RDLogger, rdBase

RDLogger.DisableLog("rdApp.*")

# From the module's own source, which the launcher puts in the working directory.
sys.path.insert(0, str(Path.cwd()))
from utils import canonicalize_smiles, mol_smi_to_count_fp  # noqa: E402

corpus_path, out_path = sys.argv[1:3]

# The handler reads these from the checkpoint; they are the same for every
# published template relevance model, and the recording states them so a
# mismatch cannot pass unnoticed.
RADIUS = 2
FP_SIZE = 2048

cases = []
for line in Path(corpus_path).read_text().splitlines():
    smiles = line.strip()
    if not smiles or smiles.startswith("#"):
        continue
    canonical = canonicalize_smiles(smiles)
    bits = []
    if canonical:
        fingerprint = mol_smi_to_count_fp(canonical, RADIUS, FP_SIZE)
        bits = [int(i) for i in sorted(fingerprint.nonzero()[1])]
    cases.append({"smiles": smiles, "canonical": canonical, "bits": bits})
    print(f"{smiles}: {len(bits)} bits set", file=sys.stderr)

Path(out_path).write_text(
    json.dumps(
        {
            "rdkit_version": rdBase.rdkitVersion,
            "radius": RADIUS,
            "fp_size": FP_SIZE,
            "cases": cases,
        }
    )
)
print(
    f"wrote {len(cases)} cases from RDKit {rdBase.rdkitVersion} to {out_path}",
    file=sys.stderr,
)
