"""Compare two recordings of upstream's answers for the same corpus.

usage: diff_golden.py <old recording> <new recording>

Step 3 of the upstream bump procedure in PLAN.md: before asking whether the
candidate still matches, ask whether upstream's own behaviour changed. A bump
that changes nothing here needs no work on the candidate; a bump that changes
something here says exactly what to look at.

Compared per molecule, by template id rather than by position, so a template
appearing or disappearing does not misalign everything after it:

  - which templates upstream applied
  - the rank it gave each one
  - the precursors it produced for each
  - the score it gave each

Exit status is 0 when the two recordings agree, 1 when they differ, 2 on bad
input. A difference is not a failure of anything; it is news.
"""
import json
import sys
from pathlib import Path

if len(sys.argv) != 3:
    print(__doc__.strip(), file=sys.stderr)
    sys.exit(2)

old_path, new_path = (Path(p) for p in sys.argv[1:3])
old, new = (json.loads(p.read_text()) for p in (old_path, new_path))

if old.get("model") != new.get("model"):
    print(f"different models: {old.get('model')!r} vs {new.get('model')!r}", file=sys.stderr)
    sys.exit(2)


def by_template(response):
    """Template id -> {rank, score, precursors} for one molecule."""
    out = {}
    for i, template in enumerate(response["templates"]):
        key = template.get("_id")
        entry = out.setdefault(
            key, {"rank": template.get("template_rank"), "score": response["scores"][i], "precursors": set()}
        )
        entry["precursors"].add(response["reactants"][i])
    return out


old_cases = {c["smiles"]: c["response"] for c in old["cases"]}
new_cases = {c["smiles"]: c["response"] for c in new["cases"]}

changed = 0
differences = []

for smiles in old_cases.keys() | new_cases.keys():
    if smiles not in new_cases:
        differences.append(f"{smiles}: in the old recording only")
        changed += 1
        continue
    if smiles not in old_cases:
        differences.append(f"{smiles}: in the new recording only")
        changed += 1
        continue

    before, after = by_template(old_cases[smiles]), by_template(new_cases[smiles])
    lines = []

    gone = before.keys() - after.keys()
    arrived = after.keys() - before.keys()
    if gone:
        lines.append(f"{len(gone)} templates no longer applied, e.g. {sorted(gone)[0]}")
    if arrived:
        lines.append(f"{len(arrived)} templates newly applied, e.g. {sorted(arrived)[0]}")

    reranked = [k for k in before.keys() & after.keys() if before[k]["rank"] != after[k]["rank"]]
    if reranked:
        example = sorted(reranked)[0]
        lines.append(
            f"{len(reranked)} templates reranked, e.g. {example} "
            f"{before[example]['rank']} -> {after[example]['rank']}"
        )

    reprecursored = [
        k for k in before.keys() & after.keys()
        if before[k]["precursors"] != after[k]["precursors"]
    ]
    if reprecursored:
        example = sorted(reprecursored)[0]
        only_before = before[example]["precursors"] - after[example]["precursors"]
        only_after = after[example]["precursors"] - before[example]["precursors"]
        lines.append(
            f"{len(reprecursored)} templates produce different precursors, e.g. "
            f"{example}: {len(only_before)} gone, {len(only_after)} new"
        )

    shared = before.keys() & after.keys()
    if shared:
        worst = max(shared, key=lambda k: abs(before[k]["score"] - after[k]["score"]))
        delta = abs(before[worst]["score"] - after[worst]["score"])
        # Scores come from the same weights, so any movement is worth a line.
        if delta > 0:
            lines.append(f"largest score change {delta:.3e}, on {worst}")

    if lines:
        changed += 1
        differences.append(f"{smiles}:\n" + "\n".join(f"    {line}" for line in lines))

print(f"old: {old_path} ({old.get('service')})")
print(f"new: {new_path} ({new.get('service')})")
print(f"model {old.get('model')}, {len(old_cases)} vs {len(new_cases)} molecules\n")

for difference in differences:
    print(f"  {difference}")

total = len(old_cases.keys() | new_cases.keys())
if changed:
    print(f"\n{changed}/{total} molecules changed: upstream behaviour moved")
    sys.exit(1)
print(f"all {total} molecules identical: upstream behaviour did not move")
