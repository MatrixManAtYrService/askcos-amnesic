"""Upstream's WLDN5 forward predictor against the ported one, over the same
reactants.

Upstream's side is `forward_predictor/wldn5`'s own service: two TensorFlow
SavedModels a trained model, served under TensorFlow 2.7 with RDKit either
side of them, answering `/wldn5_predict` (what its gateway's forward
controller wraps, and what the frontend's Product Prediction tab asks). The
port's side is `modules/forward_wldn5` compiled to wasm for the networks and
the search between them, `nix/chem/forward.cpp` for the chemistry, answering
through `web/runtime/forward.mjs` as a page's worker does.

What makes it worth running:

- **Upstream's product editing reads freed memory.** It removes a bond and
  then asks the removed bond its type, to decide two of its special cases
  for aromatic nitrogens. What that answers is the allocator's business. On
  the laptop, where the port's probes were recorded, the allocator zeroes
  what is freed and the special cases never run; upstream deploys on Linux,
  where glibc leaves it alone. The port can do either, and is run here both
  ways: the prediction is that the service agrees with "as it was" and not
  with "nothing". If it is the other way round, the page's setting is wrong.
- **The RDKit is another.** The probes were recorded with nixpkgs' RDKit;
  the service runs the release upstream pins and the page runs its
  neighbour. The editing depends on which of RDKit's cached valences are
  stale at each call, which is not something a release promises to keep.
- **The answer is decisions.** The eighty best scores, the hundred best
  candidates: each a comparison of floats a rounding could turn. So the
  first product is claimed exactly, and the rest as a distribution
  (`askcos_verify.forward`), which a tie leaves alone and a missing product
  does not.
- **Failing is part of the answer.** Reactants RDKit cannot read, and fewer
  than four atoms, are a FAIL from upstream's service. The port has to fail
  the same requests.

The corpus is `corpus/forward_wldn5.txt`, reactants a chemist would ask the
product of and the cases the editing has rules for, and the reactant sides
of `corpus/context_recommender.txt` and `corpus/fast_filter.txt`, the
second of which is 441 reactions of biochemistry that these models were not
trained for and answer anyway. Both trained models are asked every line.
"""

from __future__ import annotations

import dataclasses
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from ferment.flow import FlowExperiment, experiment, note, stage

from askcos_verify import compare, forward, stack
from askcos_verify.stages import (
    REPO,
    Broken,
    Deployed,
    arch,
    run,
    run_fetching,
    upstream_up,
    wait_until_up,
    work_path,
)

MODELS = ("pistachio", "uspto_500k")


@dataclasses.dataclass
class Params:
    """What the run was submitted with (`--param name=value`)."""

    #: Read as reactants, a line each.
    corpora: str = "corpus/forward_wldn5.txt"
    #: Read as reactions, of which the reactant side is taken.
    reactions: str = "corpus/context_recommender.txt,corpus/fast_filter.txt"
    # The module holds its own weights and asks no other module anything.
    modules: str = "forward_wldn5"


def _lines(path: str) -> list[str]:
    return [line.strip() for line in (REPO / path.strip()).read_text().splitlines()
            if line.strip() and not line.strip().startswith("#")]


def _corpus(corpora: str, reactions: str) -> list[str]:
    out: list[str] = []
    for path in corpora.split(","):
        if path.strip():
            out += [line for line in _lines(path) if line not in out]
    for path in reactions.split(","):
        if not path.strip():
            continue
        for line in _lines(path):
            # Only what is a reaction with something on its left: the rest
            # of those corpora is the ways a request is not a reaction.
            parts = line.split(">")
            if len(parts) == 3 and parts[0] and parts[0] not in out:
                out.append(parts[0])
    return out


@stage("forward-comparison-works-{commit}", uses_stack=False, reads=True)
def comparison_works(commit: str) -> dict[str, str]:
    """Ask the comparison whether it can tell anything, before anything runs.

    An arm against itself must confirm; another first product must refute;
    a tie taken the other way must not; a product one arm lacks must refute
    by its probability; an arm that failed where the other answered must
    refute; and two arms that answered nothing must not confirm products.
    """
    def row(smiles: str, prob: float) -> dict[str, Any]:
        return {"rank": 0, "outcome": {"smiles": smiles, "template_ids": [], "num_examples": 0},
                "score": -1.0, "prob": prob, "mol_wt": 100.0}

    def case(*rows: dict[str, Any]) -> forward.Case:
        return forward.Case(model="pistachio", reactants="A.B", products=list(rows))

    failed = forward.Case(model="pistachio", reactants="CO", failed="FAIL")
    good = case(row("CCOCC", 0.9), row("CCO", 0.05), row("CC", 0.05))

    def against(name: str, other: forward.Case) -> dict[str, str]:
        judged = forward.judge(forward.Recording(arm="fixture", cases=[good, failed]),
                               forward.Recording(arm=name, cases=[other, failed]))
        return {j.lens: j.verdict for j in judged.judgements}

    same = against("again", good)
    if set(same.values()) != {"confirmed"}:
        raise Broken(f"an implementation is not equivalent to itself: {same}")
    first = against("first", case(row("CCO", 0.9), row("CCOCC", 0.05), row("CC", 0.05)))
    if first.get("first") != "refuted":
        raise Broken(f"another first product was not refuted: {first}")
    tied = against("tied", case(row("CCOCC", 0.9), row("CC", 0.05), row("CCO", 0.05)))
    if set(tied.values()) != {"confirmed"}:
        raise Broken(f"a tie taken the other way was not confirmed: {tied}")
    lacking = against("lacking", case(row("CCOCC", 0.9), row("CCO", 0.1)))
    if lacking.get("distribution") != "refuted" or lacking.get("first") != "confirmed":
        raise Broken(f"a missing product should refute the distribution and leave the first: {lacking}")
    silent = against("silent", forward.Case(model="pistachio", reactants="A.B", failed="FAIL"))
    if silent.get("answered") != "refuted":
        raise Broken(f"an arm that failed where the other answered was not refuted: {silent}")
    nothing = forward.Recording(arm="nothing", cases=[failed])
    empty = {j.lens: j.verdict for j in
             forward.judge(nothing, nothing.model_copy(update={"arm": "nothing-again"})).judgements}
    if empty.get("first") != "undecided":
        raise Broken(f"two arms that answered nothing confirmed their products: {empty}")
    note(self_equivalent="confirmed", first=first["first"], tied="confirmed", lacking=lacking["distribution"])
    return {"confirmed": "confirmed", "first": first["first"], "tied": "confirmed",
            "lacking": lacking["distribution"], "silent": silent["answered"], "empty": empty["first"]}


def _post(port: int, body: dict[str, Any]) -> tuple[int, Any]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/wldn5_predict",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=1800) as answer:
            return answer.status, json.load(answer)
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:300].decode(errors="replace")


@stage("forward-upstream-{commit}", checkpoint=True, uses_stack=False, reads=True)
def upstream_products(start: Deployed, commit: str, corpora: str, reactions: str) -> str:
    """Ask upstream's own service for the products of every line, of both
    of its models.

    Through the module's port: what is recorded is the service's answer.
    The gateway's wrappers over it are `gateway_routes_match`'s to compare.
    A request the service does not answer SUCCESS has failed, and what it
    said is kept, cut short.
    """
    wait_until_up(start.modules)
    port = start.ports.get("forward_wldn5")
    if port is None:
        raise Broken(f"the deployment has no forward_wldn5 port: {sorted(start.ports)}")
    status, said = _post(port, {"model_name": "pistachio", "reactants": "CCCCO.CCCCBr"})
    if status != 200 or said.get("status") != "SUCCESS":
        raise Broken(f"upstream's forward predictor does not answer its own example: {status} {str(said)[:300]}")

    cases = []
    for model in MODELS:
        for reactants in _corpus(corpora, reactions):
            started = time.monotonic()
            status, said = _post(port, {"model_name": model, "reactants": reactants})
            ms = (time.monotonic() - started) * 1000
            if status == 200 and said.get("status") == "SUCCESS":
                cases.append(forward.Case(model=model, reactants=reactants, products=said["results"][0], ms=ms))
            else:
                why = said.get("error", "") if isinstance(said, dict) else str(said)
                cases.append(forward.Case(model=model, reactants=reactants, failed=f"{status} {why.strip()[-160:]}", ms=ms))
    recording = forward.Recording(arm="upstream", cases=cases)
    out = work_path("forward-upstream", arch(), commit)
    out.write_text(recording.model_dump_json(indent=1))
    times = sorted(case.ms or 0.0 for case in cases if case.products is not None)
    note(arm="upstream", requests=len(cases), answered=recording.answered,
         ms_median=round(times[len(times) // 2]) if times else None, ms_most=round(times[-1]) if times else None,
         recording=str(out))
    return str(out)


@stage("forward-tab-{build}-{reads}-{commit}", checkpoint=True, uses_stack=False, reads=True)
def tab_products(commit: str, corpora: str, reactions: str, reads: str, build: str = "forward-wldn5-run") -> str:
    """The same lines through the port, under node: wasm for the networks,
    the forward predictor's own Emscripten RDKit for the chemistry. `reads`
    is what a removed bond reads as: `as-it-was` or `nothing`. `build` is
    the page's, or `forward-wldn5-run-pinned`, whose chemistry is built at
    the RDKit release upstream's service pins."""
    printed = run_fetching(
        f"nix build --no-link --print-out-paths '.#{build}'",
        what="building the ported forward predictor",
    )
    paths = [line.strip() for line in printed.splitlines() if line.strip().startswith("/nix/store/")]
    if not paths:
        raise Broken(f"the build printed no store path:\n{printed[-2000:]}")
    corpus = work_path("forward-corpus", arch(), commit, ".txt")
    corpus.write_text("".join(f"{line}\n" for line in _corpus(corpora, reactions)))
    raw = work_path(f"forward-tab-raw-{build}-{reads}", arch(), commit)
    run(f"{paths[-1]}/bin/{build} {corpus} {raw} {reads}", what=f"asking the port for products ({build}, {reads})")
    read = json.loads(raw.read_text())
    recording = forward.from_port(
        read, arm=f"tab on RDKit {read.get('rdkit')}, a removed bond read as {'it was' if reads == 'as-it-was' else 'nothing'}")
    out = work_path(f"forward-tab-{build}-{reads}", arch(), commit)
    out.write_text(recording.model_dump_json(indent=1))
    times = sorted(case.ms or 0.0 for case in recording.cases if case.products is not None)
    note(arm=recording.arm, requests=len(recording.cases), answered=recording.answered, rdkit=read.get("rdkit"),
         ms_median=round(times[len(times) // 2]) if times else None, ms_most=round(times[-1]) if times else None,
         memory=json.dumps(read.get("memory")), recording=str(out))
    return str(out)


@experiment()
def forward_wldn5_matches(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Ask both implementations for the products of one corpus, and judge."""
    commit = stack.pushed_commit(REPO)
    lines = _corpus(p.corpora, p.reactions)
    x.note(commit=commit, corpora=p.corpora, reactions=p.reactions, lines=len(lines), models=",".join(MODELS), arch=arch())

    checked = comparison_works(commit)

    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    deployed = upstream_up(stack.stack_key(REPO, list(modules)), modules)

    upstream = forward.Recording.model_validate_json(
        Path(upstream_products(deployed, commit, p.corpora, p.reactions)).read_text())
    as_it_was = forward.Recording.model_validate_json(
        Path(tab_products(commit, p.corpora, p.reactions, "as-it-was")).read_text())
    nothing = forward.Recording.model_validate_json(
        Path(tab_products(commit, p.corpora, p.reactions, "nothing")).read_text())

    # The claim is the first. The second is the control: the port set the
    # way the page is not, which is expected to differ, and is reported for
    # what it shows about the service and not counted against the port.
    judged = forward.judge(upstream, as_it_was)
    for claim in judged.judgements:
        x.note(claim=f"{claim.verdict}: {claim.prediction} - {claim.why}")
    control = forward.judge(upstream, nothing)
    for claim in control.judgements:
        x.note(control=f"{claim.verdict}: {claim.prediction} - {claim.why}")
    # And the port with its chemistry at the service's own RDKit release,
    # which is not the page's: what the release between them changes.
    pinned = forward.judge(upstream, forward.Recording.model_validate_json(
        Path(tab_products(commit, p.corpora, p.reactions, "as-it-was", "forward-wldn5-run-pinned")).read_text()))
    for claim in pinned.judgements:
        x.note(pinned=f"{claim.verdict}: {claim.prediction} - {claim.why}")
    report = compare.summarise([judged])
    return x.report(
        commit=commit,
        arch=arch(),
        corpora=p.corpora,
        reactions=p.reactions,
        lines=len(lines),
        comparison_checked=checked,
        stats=judged.stats,
        control=control.as_json(),
        pinned=pinned.as_json(),
        **report,
    )
