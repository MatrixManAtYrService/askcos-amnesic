"""Do the frontend's routes answer as upstream's gateway does?

`web/runtime/frontend.mjs` answers the paths upstream's frontend calls around
a search: RDKit's two, SCScore, buyables, the historian, drawing, the template
sets, the backend status, one-step expansion, and a saved result's whole
life. They were written from upstream's code and, until this, never put
beside upstream's answers.

Both sides are asked the steps of `askcos_verify.routes`: upstream's gateway
over HTTP on the fermenter's stack, the port by `nix run .#live-gateway-ask`
under node. Every path at which two answers differ is found, and each step
says which it expected (`routes.py` has the rule).

Three claims:

- *Nothing differs that was not documented.* No step has a difference outside
  what it ignores by construction and what it documents as known.
- *What is documented as different is.* No documented difference has turned
  out to be the same; one that has is a document to correct.
- *A saved result is standardised as upstream's is.* Upstream's own search
  answer, saved there and read back, has the molecular weights and the ten
  figures a route that the port's `standardize` gives the same answer.

Upstream's asynchronous paths are not asked: the stack runs no Celery.
"""

from __future__ import annotations

import dataclasses
import json
import uuid
from pathlib import Path

from ferment.flow import FlowExperiment, experiment, note, stage

from askcos_verify import datasets, routes, stack
from askcos_verify.stages import (
    REPO,
    STATE,
    Broken,
    Deployed,
    Seeded,
    arch,
    buyables_files,
    catalogue,
    present,
    run_fetching,
    seed_key,
    seeded,
    upstream_up,
    wait_until_up,
)


@dataclasses.dataclass
class Params:
    """What the run was submitted with (`--param name=value`)."""

    #: The molecule expanded, searched and saved.
    target: str = "CCOC(=O)CC(C)=O"
    #: Iterations of the one search each side makes.
    budget: int = 10
    modules: str = "mongo,gateway,template_relevance,fast_filter,scscore,expand_one,mcts,context_recommender,forward_wldn5"
    model: str = "bkms_metabolic"
    profile: str = "bkms"


@stage("routes-asked-{commit}-{key}", uses_stack=False, reads=True)
def asked(start: Seeded, commit: str, key: str, target: str, model: str, budget: int, parquet: str) -> str:
    """Ask both sides every step; the path of what each answered."""
    wait_until_up(start.modules)
    work = STATE / "recordings" / f"routes-{arch()}-{commit[:12]}"
    work.mkdir(parents=True, exist_ok=True)
    base = f"http://127.0.0.1:{start.ports.get('gateway', 9100)}"

    user, token = routes.account(base)
    todo = routes.steps(target, model, budget, work / "upstream-search.json", str(uuid.uuid4()), user)
    upstream = routes.ask_upstream(base, todo, token)
    note(upstream_answered=len(upstream))

    steps_file = work / "steps.jsonl"
    steps_file.write_text("".join(json.dumps(one) + "\n" for one in routes.port_steps(todo)))
    port_file = work / "port.jsonl"
    port_file.unlink(missing_ok=True)
    run_fetching(
        f"nix run .#live-gateway-ask -- {parquet} {steps_file} {port_file} {model}",
        what="asking the port's gateway the same steps",
    )
    if not port_file.exists():
        raise Broken(f"the port's gateway left no answers at {port_file}")
    port = [json.loads(line) for line in port_file.read_text().splitlines() if line.strip()]

    out = work / "answers.json"
    out.write_text(json.dumps({"steps": todo, "upstream": upstream, "port": port}))
    return str(out)


@experiment()
def gateway_routes_match(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Ask upstream's gateway and the port the frontend's routes, and compare."""
    commit = stack.pushed_commit(REPO)
    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    x.note(commit=commit, target=p.target, budget=p.budget, arch=arch())

    deployed: Deployed = upstream_up(stack.stack_key(REPO, list(modules)), modules)
    found = present([d.name for d in datasets.wanted(None, p.profile)])
    key = seed_key(found)
    ready = seeded(deployed, key, p.profile, tuple(found))
    parquet = catalogue(ready, key, buyables_files(found))

    held = json.loads(Path(asked(ready, commit, key, p.target, p.model, p.budget, parquet)).read_text())
    verdicts = routes.compare_all(held["steps"], held["upstream"], held["port"])

    for one in verdicts:
        line = one["verdict"]
        if one["differs"]:
            first = one["differs"][0]
            line += f": {one['differs_count']} path(s), first {first['path']}: {first['what']}"
        elif one["known"]:
            line += f": {one['known_count']} path(s), {'; '.join(one['known'])}"
        if one["known_but_same"]:
            line += " | documented and not found: " + ", ".join(k["path"] or "(whole)" for k in one["known_but_same"])
        x.note(**{"step": one["name"], "found": line[:500]})

    differing = [one for one in verdicts if one["verdict"] == "differs"]
    stale = [one for one in verdicts if one["known_but_same"]]
    standardised = next((one for one in verdicts if one["name"] == "standardised result"), None)
    counts = {kind: sum(one["verdict"] == kind for one in verdicts) for kind in ("same", "known", "differs")}

    undocumented = "refuted" if differing else "confirmed"
    undocumented_why = (
        f"{counts['same']} step(s) the same, {counts['known']} different only as documented, "
        f"{counts['differs']} different otherwise"
        + (": " + ", ".join(one["name"] for one in differing[:12]) if differing else "")
    )
    documented = "refuted" if stale else "confirmed"
    documented_why = (
        "documented as different and found the same: "
        + ", ".join(f"{one['name']} ({', '.join(k['path'] or 'whole' for k in one['known_but_same'])})" for one in stale[:12])
        if stale
        else "every documented difference was found"
    )
    if standardised is None:
        figures, figures_why = "undecided", "the step was not asked"
    elif standardised["verdict"] == "same":
        figures, figures_why = "confirmed", "upstream's own result, standardised by both, has no differing path"
    else:
        first = standardised["differs"][0] if standardised["differs"] else {"path": "?", "what": "?"}
        figures = "refuted"
        figures_why = f"{standardised['differs_count']} path(s) differ, first {first['path']}: {first['what']}"

    all_three = [undocumented, documented, figures]
    verdict = "refuted" if "refuted" in all_three else "undecided" if "undecided" in all_three else "confirmed"
    return x.report(
        commit=commit,
        arch=arch(),
        target=p.target,
        verdict=verdict,
        claims=[
            f"{undocumented}: nothing differs that was not documented - {undocumented_why}",
            f"{documented}: what is documented as different is - {documented_why}",
            f"{figures}: a saved result is standardised as upstream's is - {figures_why}",
        ],
        counts=counts,
        steps=verdicts,
    )
