"""Check that the template relevance comparator has teeth.

usage: negative_templ_rel.py <compare command> <golden.json>

Perturbs the recording in ways that stand for a real porting mistake and
asserts the comparator rejects each one, then asserts it accepts the
unperturbed recording. Without this, a comparator that passes everything looks
the same as a correct port.

The comparator treats a molecule two ways depending on whether upstream's
fingerprint for it matches the candidate's, so the perturbations have to be
aimed. A dry run tells them apart: the comparator marks a molecule it compared
in full with `ok` and one whose ranking it could not compare with `ok*`. Each
perturbation below says which kind it needs.

When the candidate runs upstream's own RDKit there are no `ok*` molecules to
borrow, because the fingerprints agree everywhere — so the perturbation that
has to reach that branch makes one, by claiming the recording came from a
different RDKit and moving a bit. The dry run also tells us whether the
versions match, which decides whether a bare fingerprint difference must be
rejected (same version: the WASM build is at fault) or may be tolerated
(different versions: an artefact the comparator is right to allow).

Not every perturbation belongs here. Shuffling rows while leaving upstream's
own `template_rank` values on them is a no-op in meaning, and the comparator is
right to accept it; the ranking case below changes the ranks themselves.
"""
import copy
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

compare, golden_path = sys.argv[1], sys.argv[2]
golden = json.loads(Path(golden_path).read_text())


def run(path):
    result = subprocess.run([compare, str(path)], capture_output=True, text=True)
    return result.returncode, result.stdout + result.stderr


# Dry run: which molecules were compared in full, and which only for chemistry.
code, output = run(golden_path)
if code != 0:
    print("FAIL the unperturbed recording was rejected; nothing else can be judged")
    print("\n".join(f"  {line}" for line in output.splitlines()[-12:]))
    sys.exit(1)

full, chemistry_only = [], []
for line in output.splitlines():
    match = re.match(r"^(ok\*?)\s+(\S+)", line)
    if match:
        (chemistry_only if match.group(1) == "ok*" else full).append(match.group(2))

same_rdkit = "same RDKit on both sides" in output

if len(full) < 5:
    print(f"FAIL the recording gives {len(full)} fully compared molecules; need at least 5")
    sys.exit(1)
print(
    f"note {len(full)} molecules compared in full, {len(chemistry_only)} chemistry only, "
    f"{'the same' if same_rdkit else 'a different'} RDKit on both sides"
)

def dropped(data):
    """A precursor the candidate should have produced and did not."""
    target = full[0]
    response = next(c for c in data["cases"] if c["smiles"] == target)["response"]
    for key in ("reactants", "templates", "scores"):
        response[key].pop(0)
    return f"dropped the first precursor of {target}"


def changed(data):
    """A precursor that is a different molecule."""
    target = full[1]
    response = next(c for c in data["cases"] if c["smiles"] == target)["response"]
    response["reactants"][0] = "CCCCCCCC"
    return f"replaced a precursor of {target}"


def reranked(data):
    """Two templates holding each other's rank: the model's own output wrong."""
    target = full[2]
    response = next(c for c in data["cases"] if c["smiles"] == target)["response"]
    ranks = [t["template_rank"] for t in response["templates"]]
    first, last = ranks.index(min(ranks)), ranks.index(max(ranks))
    response["templates"][first]["template_rank"] = ranks[last]
    response["templates"][last]["template_rank"] = ranks[first]
    return f"swapped ranks {ranks[first]} and {ranks[last]} of {target}"


def rescored(data):
    """A score outside the comparator's tolerance."""
    target = full[3]
    response = next(c for c in data["cases"] if c["smiles"] == target)["response"]
    response["scores"][0] += 0.01
    return f"added 0.01 to a score of {target}"


def unreachable(data):
    """A precursor the candidate's chemistry cannot produce from that template.

    Aimed at the branch the comparator takes when it cannot compare a ranking,
    where the chemistry check is the only thing standing between a real porting
    bug and a pass. If the recording and the candidate share an RDKit there is
    no such molecule, so this makes one: a recording that claims another RDKit,
    with one bit moved, puts its molecule on that branch.
    """
    target = chemistry_only[-1] if chemistry_only else full[4]
    if not chemistry_only:
        data["upstream_inputs"]["rdkit_version"] = "1970.01.0"
        bits = data["upstream_inputs"]["cases"][target]["bits"]
        bits[0] = (bits[0] + 1) % 2048
    response = next(c for c in data["cases"] if c["smiles"] == target)["response"]
    response["reactants"][0] = "c1ccccc1C#N"
    return f"made a precursor of {target} unreachable from its template"


def fingerprint(data):
    """Upstream's recorded fingerprint, at the version the candidate runs.

    Only a failure when both sides run the same RDKit: there, the same input
    must give the same bits, and a difference is a broken WASM build. When the
    versions differ the comparator is right to tolerate this, so skip it.
    """
    if not same_rdkit:
        return None
    bits = data["upstream_inputs"]["cases"][full[0]]["bits"]
    bits[0] = (bits[0] + 1) % 2048
    return f"moved a bit of upstream's recorded fingerprint for {full[0]}"


def no_inputs(data):
    """A recording from before upstream's own inputs were captured."""
    del data["upstream_inputs"]
    return "removed upstream_inputs from the recording"


failures = 0
with tempfile.TemporaryDirectory() as work:
    for perturb in (
        dropped, changed, reranked, rescored, unreachable, fingerprint, no_inputs
    ):
        data = copy.deepcopy(golden)
        description = perturb(data)
        if description is None:
            print(f"skip {perturb.__name__}: not a failure in this configuration")
            continue
        path = Path(work) / f"{perturb.__name__}.json"
        path.write_text(json.dumps(data))
        code, output = run(path)
        if code == 0:
            failures += 1
            print(f"FAIL {perturb.__name__}: accepted after {description}")
            print("\n".join(f"  {line}" for line in output.splitlines()[-4:]))
        else:
            print(f"ok   {perturb.__name__}: rejected ({description})")

print("ok   unperturbed: accepted")
sys.exit(failures)
