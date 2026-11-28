"""Compare two runs of the same candidate, digested the same way.

usage: diff_digest.py <a.json> <b.json>

Written for browser against node, where the only intended difference is the
inference backend: ONNX Runtime Web in the page, onnxruntime-python behind the
recomputed logits. Any difference here is therefore either the backends
disagreeing over the converted graph, or the two builds of the chemistry
module disagreeing — and the fields say which.

Exits non-zero on any difference.
"""
import json
import sys
from pathlib import Path

a_path, b_path = sys.argv[1:3]
a = json.loads(Path(a_path).read_text())
b = json.loads(Path(b_path).read_text())

print(f"a: {a_path}\n   RDKit {a['rdkit_version']}, {a['ort_version']}")
print(f"b: {b_path}\n   RDKit {b['rdkit_version']}, {b['ort_version']}")
if a["rdkit_version"] != b["rdkit_version"]:
    print("the two runs used different RDKit builds; differences below may be that")

by_smiles = {case["smiles"]: case for case in b["cases"]}
missing = [c["smiles"] for c in a["cases"] if c["smiles"] not in by_smiles]
extra = [s for s in by_smiles if s not in {c["smiles"] for c in a["cases"]}]
for smiles in missing:
    print(f"FAIL {smiles}: only in a")
for smiles in extra:
    print(f"FAIL {smiles}: only in b")

differing = 0
rank_only = 0
for case in a["cases"]:
    other = by_smiles.get(case["smiles"])
    if other is None:
        continue
    if case["sha"] == other["sha"]:
        # Same templates, same precursors. The rank numbers can still disagree:
        # a template's rank counts every template above it, applied or not, so
        # two unapplied templates a millionth apart in logit can swap and shift
        # a returned template's number by one. Worth saying, not worth failing.
        if case.get("ranks") != other.get("ranks"):
            rank_only += 1
            moved = sum(
                1
                for x, y in zip(case["ranks"].split(","), other["ranks"].split(","))
                if x != y
            )
            print(
                f"note {case['smiles']}: same answer, {moved} template rank "
                f"number{'s' if moved != 1 else ''} "
                f"{'differ' if moved != 1 else 'differs'}"
            )
        continue
    differing += 1
    # Name the first field that differs, so the cause is visible rather than
    # just the hash.
    where = [
        f"{field}: {case[field]!r} vs {other[field]!r}"
        for field in ("canonical", "bits", "templates", "precursors")
        if case[field] != other[field]
    ]
    print(
        f"FAIL {case['smiles']}: "
        + ("; ".join(where) if where else "same counts, different answer")
    )

total = len(a["cases"])
bad = differing + len(missing) + len(extra)
note = f", {rank_only} with rank numbers shifted by float ties" if rank_only else ""
print(
    f"{total} of {total} molecules give the same answer{note}"
    if not bad
    else f"{bad} of {total} molecules differ{note}"
)
sys.exit(1 if bad else 0)
