"""Upstream's condition recommender against the ported one, over the same
reactions.

Upstream's side is `context_recommender`'s own service, its v1 model: a
Keras network served under TensorFlow 2.7 in its own conda environment,
answering `/api/v1/condition_uncleaned` (what its gateway's
`context-recommender/v1/condition-uncleaned` wraps, and what the frontend's
Condition Recommendation tab asks) and `/api/v1/condition_cleaned`. The
port's side is `modules/context_recommender` compiled to wasm, with
fingerprints from the Emscripten RDKit, answering through
`web/runtime/context.mjs` as a page's gateway does.

What makes it worth running:

- **The port has only been held to a transcription.** Its probes are
  upstream's arithmetic rewritten in numpy, because the TensorFlow at hand
  no longer reads a Keras 2.0.2 model. Two rewritings by one reader can
  share a misreading. This is where TensorFlow itself answers.
- **The answer is decisions, not a number.** Upstream follows the most
  likely two, three, one, three and one of five probability vectors and
  ranks the eighteen combinations. Every one of those is a comparison of
  floats that a rounding could turn. So what is named, and in what order,
  is claimed exactly, and the numbers are claimed to a tolerance where the
  names agree (`askcos_verify.conditions`).
- **Failing is part of the answer.** A request that is not a reaction, or
  whose molecules cannot be read, is a 500 from upstream's route. The port
  has to fail the same requests.

All eighteen combinations are asked for, so nothing is hidden behind the
ten a page shows.

The corpus is two files: `corpus/context_recommender.txt`, reactions a
chemist would ask conditions for and the ways a request can be something
else, and `corpus/fast_filter.txt`, 441 reactions of biochemistry, which
this model was not trained for and answers anyway.
"""

from __future__ import annotations

import dataclasses
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from ferment.flow import FlowExperiment, experiment, note, stage

from askcos_verify import compare, conditions, stack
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


@dataclasses.dataclass
class Params:
    """What the run was submitted with (`--param name=value`)."""

    corpora: str = "corpus/context_recommender.txt,corpus/fast_filter.txt"
    # The module holds its own weights and asks no other module anything.
    modules: str = "context_recommender"
    # Every combination upstream makes of a reaction.
    n_conditions: int = 18


def _corpus(paths: str) -> list[str]:
    out: list[str] = []
    for path in paths.split(","):
        for line in (REPO / path.strip()).read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and line not in out:
                out.append(line)
    return out


@stage("conditions-comparison-works-{commit}", uses_stack=False, reads=True)
def comparison_works(commit: str) -> dict[str, str]:
    """Ask the comparison whether it can tell anything, before anything runs.

    An arm against itself must confirm; another reagent must refute, as a
    condition; a moved temperature must refute, as a number and not as a
    condition; an arm that failed where the other answered must refute; and
    two arms that answered nothing must not confirm conditions.
    """
    rows = [[10.7, "ClCCl", "CCN(CC)CC", "", 4, True], [55.0, "", "", "", None, False]]
    good = conditions.Case(reaction="A>>B", uncleaned={"conditions": rows, "scores": [0.14, 0.01]},
                           cleaned=[row[:4] for row in rows])
    failed = conditions.Case(reaction="CCO", failed={"uncleaned": "500", "cleaned": "500"})
    base = conditions.Recording(arm="fixture", n_conditions=18, cases=[good, failed])

    def changed(arm: str, **update: object) -> conditions.Recording:
        return base.model_copy(update={"arm": arm, "cases": [good.model_copy(update=update), failed]})

    same = conditions.judge(base, base.model_copy(update={"arm": "fixture-again"}))
    if same.verdict != "confirmed":
        raise Broken(f"an implementation is not equivalent to itself: {same.verdict}")

    other_rows = [[10.7, "ClCCl", "O=C([O-])[O-].[K+]", "", 4, True], rows[1]]
    renamed = conditions.judge(base, changed("renamed", uncleaned={"conditions": other_rows, "scores": [0.14, 0.01]}))
    claims = {j.lens: j.verdict for j in renamed.judgements}
    if claims.get("conditions") != "refuted":
        raise Broken(f"another reagent was not refuted as a condition: {claims}")

    warmer = [[11.7, *rows[0][1:]], rows[1]]
    moved = conditions.judge(base, changed("moved", uncleaned={"conditions": warmer, "scores": [0.14, 0.01]}))
    claims = {j.lens: j.verdict for j in moved.judgements}
    if claims.get("numbers") != "refuted" or claims.get("conditions") != "confirmed":
        raise Broken(f"a moved temperature should refute the numbers and leave the conditions: {claims}")

    silent = conditions.judge(base, base.model_copy(update={"arm": "silent", "cases": [failed.model_copy(update={"reaction": "A>>B"}), failed]}))
    claims = {j.lens: j.verdict for j in silent.judgements}
    if claims.get("answered") != "refuted":
        raise Broken(f"an arm that failed where the other answered was not refuted: {claims}")

    nothing = base.model_copy(update={"cases": [failed]})
    empty = conditions.judge(nothing, nothing.model_copy(update={"arm": "nothing-again"}))
    claims = {j.lens: j.verdict for j in empty.judgements}
    if claims.get("conditions") != "undecided":
        raise Broken(f"two arms that answered nothing confirmed their conditions: {claims}")

    note(self_equivalent=same.verdict, renamed=renamed.verdict, moved=moved.verdict, silent=silent.verdict)
    return {"confirmed": same.verdict, "renamed": renamed.verdict, "moved": moved.verdict,
            "silent": silent.verdict, "empty": claims["conditions"]}


def _post(port: int, route: str, body: dict) -> tuple[int, Any]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/v1/{route}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=600) as answer:
            return answer.status, json.load(answer)
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:300].decode(errors="replace")


@stage("conditions-upstream-{commit}", checkpoint=True, uses_stack=False, reads=True)
def upstream_conditions(start: Deployed, commit: str, corpora: str, n_conditions: int) -> str:
    """Ask upstream's own service for the conditions of every reaction.

    Through the module's port, as `fast_filter_matches` asks its module:
    what is recorded is the model's answer. The gateway's wrapper over it is
    `gateway_routes_match`'s to compare.

    A route that does not answer 200 has failed, and how is kept. The first
    request loads the model, so one answer is asked for and thrown away
    before the clock of anyone reading the log starts.
    """
    wait_until_up(start.modules)
    port = start.ports.get("context_recommender")
    if port is None:
        raise Broken(f"the deployment has no context_recommender port: {sorted(start.ports)}")
    status, said = _post(port, "condition_uncleaned", {"smiles": "CC(=O)O.OCC>>CCOC(C)=O", "n_conditions": 1})
    if status != 200:
        raise Broken(f"upstream's condition recommender does not answer an esterification: {status} {str(said)[:300]}")

    cases = []
    for reaction in _corpus(corpora):
        failed = {}
        status, uncleaned = _post(port, "condition_uncleaned", {
            "smiles": reaction, "n_conditions": n_conditions, "with_smiles": False, "return_scores": True})
        if status != 200:
            failed["uncleaned"], uncleaned = f"{status} {str(uncleaned)[:120]}", None
        status, cleaned = _post(port, "condition_cleaned", {"smiles": reaction, "reagents": [], "n_conditions": n_conditions})
        if status != 200:
            failed["cleaned"], cleaned = f"{status} {str(cleaned)[:120]}", None
        cases.append(conditions.Case(reaction=reaction, uncleaned=uncleaned, cleaned=cleaned, failed=failed))
    recording = conditions.Recording(arm="upstream", n_conditions=n_conditions, cases=cases)
    out = work_path("conditions-upstream", arch(), commit)
    out.write_text(recording.model_dump_json(indent=1))
    note(arm="upstream", reactions=len(cases), answered=recording.answered, margin=f"{recording.margin:.3g}",
         recording=str(out))
    return str(out)


@stage("conditions-tab-{commit}", checkpoint=True, uses_stack=False, reads=True)
def tab_conditions(commit: str, corpora: str, n_conditions: int) -> str:
    """The same reactions through the port: wasm for the network and the
    search around it, Emscripten RDKit for the fingerprints, under node."""
    printed = run_fetching(
        "nix build --no-link --print-out-paths '.#context-recommender-run'",
        what="building the ported condition recommender",
    )
    paths = [line.strip() for line in printed.splitlines() if line.strip().startswith("/nix/store/")]
    if not paths:
        raise Broken(f"the build printed no store path:\n{printed[-2000:]}")
    corpus = work_path("conditions-corpus", arch(), commit, ".txt")
    corpus.write_text("".join(f"{reaction}\n" for reaction in _corpus(corpora)))
    raw = work_path("conditions-tab-raw", arch(), commit)
    run(f"{paths[-1]}/bin/context-recommender-run {corpus} {raw} {n_conditions}", what="asking the port for conditions")
    read = json.loads(raw.read_text())
    recording = conditions.from_port(read)
    out = work_path("conditions-tab", arch(), commit)
    out.write_text(recording.model_dump_json(indent=1))
    note(arm="tab", reactions=len(recording.cases), answered=recording.answered, rdkit=read.get("rdkit"),
         probes=json.dumps(read.get("probes")), recording=str(out))
    return str(out)


@experiment()
def context_recommender_matches(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Ask both implementations for the conditions of one corpus, and judge."""
    commit = stack.pushed_commit(REPO)
    reactions = _corpus(p.corpora)
    x.note(commit=commit, corpora=p.corpora, reactions=len(reactions), n_conditions=p.n_conditions, arch=arch())

    checked = comparison_works(commit)

    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    deployed = upstream_up(stack.stack_key(REPO, list(modules)), modules)

    upstream = conditions.Recording.model_validate_json(
        Path(upstream_conditions(deployed, commit, p.corpora, p.n_conditions)).read_text())
    ported = conditions.Recording.model_validate_json(
        Path(tab_conditions(commit, p.corpora, p.n_conditions)).read_text())

    judged = conditions.judge(upstream, ported)
    for claim in judged.judgements:
        x.note(claim=f"{claim.verdict}: {claim.prediction} - {claim.why}")
    report = compare.summarise([judged])
    return x.report(
        commit=commit,
        arch=arch(),
        corpora=p.corpora,
        n_conditions=p.n_conditions,
        comparison_checked=checked,
        stats=judged.stats,
        **report,
    )
