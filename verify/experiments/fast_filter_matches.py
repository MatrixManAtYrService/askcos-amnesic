"""Upstream's fast_filter against the ported one, over the same reactions.

The second comparison where both arms are whole reimplementations, and the
first where upstream's side is a real framework: a TensorFlow SavedModel served
by `fast_filter_server.py` in its own conda environment, against a Rust port
compiled to wasm with fingerprints from the Emscripten RDKit.

What makes it worth running rather than assuming:

- **The port already agrees with TensorFlow's arithmetic.** `nix/weights` runs
  the SavedModel itself over the fingerprints of 291 real reactions and ships
  the scores; the native crate and the wasm build both land 3.5e-6 away. So
  this experiment is not asking whether the trunk is right. It is asking
  whether *the same reaction* produces the same two fingerprints, through two
  different RDKit builds, and then the same decision — which is the part the
  probes cannot reach, because upstream's service returns a score and never a
  fingerprint.
- **The decision is the claim, not the score.** `expand_one` compares the
  score with `filter_threshold` and keeps or discards the reaction, so `passes`
  is judged first and separately. Two arms can agree on every score to six
  decimals and still send a search down a different branch.
- **Five refusals come before any claim**: a corpus the arms do not share,
  fingerprint parameters that are not upstream's own constants, a threshold
  the arms do not agree on, a port whose probe difference is past the
  tolerance, and — new here — a probe set where *every* probe saturated.
  That last one matters because this model's sigmoid saturates hard: a probe
  check over made-up fingerprints returns a worst difference of zero and means
  nothing by it.

One quirk shapes the whole reading. A SMILES upstream's RDKit cannot parse
becomes the all-zero fingerprint, and this network's output for the zero input
is about **1.0** — the top of the range. So an unreadable reaction sails
through the filter rather than standing out, which is the opposite of scscore
(where an unreadable molecule scores 0.0, below the model's range). Two arms
agreeing on a page of 1.0s could be agreeing about failure, so the ported arm
records which molecules it could read and the comparison reports the count.
"""

from __future__ import annotations

import dataclasses
import json
import urllib.error
import urllib.request
from pathlib import Path

from ferment.flow import FlowExperiment, experiment, note, stage

from askcos_verify import compare, plausibility, stack
from askcos_verify.plausibility import keeps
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

    # Reactions, not molecules: upstream's own retro model proposed these for
    # the molecules of corpus/template_relevance.txt. See
    # corpus/make_fast_filter.py.
    corpus: str = "corpus/fast_filter.txt"
    # fast_filter needs nothing else up: it holds its own weights and asks no
    # other module anything.
    modules: str = "fast_filter"
    tolerance: float = plausibility.SCORE_TOLERANCE
    threshold: float = plausibility.UPSTREAM_THRESHOLD


def _corpus(path: Path) -> list[str]:
    return [
        line.strip()
        for line in path.read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]


def _upstream_recording(
    arm: str, cases: list[plausibility.Case], threshold: float
) -> plausibility.Recording:
    return plausibility.Recording(
        arm=arm,
        # Upstream's own constants: there is no meta file on that side, they
        # are arguments in `fast_filter.py`, and
        # `disagrees_with_upstream_constants` checks both arms against the
        # same numbers rather than against each other.
        fp_len=plausibility.UPSTREAM_FP_LEN,
        fp_radius=plausibility.UPSTREAM_FP_RADIUS,
        use_chirality=plausibility.UPSTREAM_USE_CHIRALITY,
        use_features=plausibility.UPSTREAM_USE_FEATURES,
        threshold=threshold,
        cases=cases,
    )


# -- stages -------------------------------------------------------------------


@stage("fast-filter-comparison-works-{commit}", uses_stack=False, reads=True)
def comparison_works(commit: str, threshold: float) -> dict[str, str]:
    """Ask the comparison whether it can tell anything, before anything runs.

    An implementation against itself must confirm; a moved score must refute;
    a score that moves by less than the score tolerance but crosses the
    threshold must refute *as a decision*; an arm whose fingerprint is
    scscore's rather than this model's must not be compared at all; and a
    probe set that saturated must not count as evidence.

    The third is the one this model needs and scscore did not. The last is the
    fault this repository keeps finding in its own instruments, so it is
    checked rather than trusted.
    """
    base = _upstream_recording(
        "fixture",
        [
            plausibility.Case(reaction="CC=O>>CCO", score=0.9612, passes=True),
            plausibility.Case(reaction="CC>>CCO", score=0.0131, passes=False),
            # Sitting on the threshold on purpose: the case where a difference
            # smaller than the score tolerance still changes an answer.
            plausibility.Case(reaction="CCOP(=O)(O)O>>CCO", score=threshold + 1e-7, passes=True),
        ],
        threshold,
    )
    same = compare.judge_plausibility(base, base.model_copy(update={"arm": "fixture-again"}))
    if same.verdict != "confirmed":
        raise Broken(f"an implementation is not equivalent to itself: {same.verdict}")

    moved = base.model_copy(
        update={
            "arm": "moved",
            "cases": [case.model_copy(update={"score": case.score + 1e-3}) for case in base.cases],
        }
    )
    refuted = compare.judge_plausibility(base, moved)
    if refuted.verdict != "refuted":
        raise Broken(f"the comparison does not refute a moved score: {refuted.verdict}")

    # A score that moves by less than the score tolerance, but across the
    # threshold: the decision changes while the number barely does.
    flipped = base.model_copy(
        update={
            "arm": "flipped",
            "cases": [
                case.model_copy(update={"score": threshold - 1e-7, "passes": False})
                if case.score > threshold and case.score - threshold < 1e-6
                else case
                for case in base.cases
            ],
        }
    )
    decision = compare.judge_plausibility(base, flipped)
    if decision.verdict != "refuted":
        raise Broken(f"a flipped decision was not refuted: {decision.verdict}")
    claims = {j.lens: j.verdict for j in decision.judgements}
    if claims.get("passes") != "refuted":
        raise Broken(f"a flipped decision was not reported as `passes`: {claims}")
    if claims.get("plausibility-scores") != "confirmed":
        raise Broken(
            "a decision that flipped inside the score tolerance should leave the scores "
            f"confirmed, so the report says which it was: {claims}"
        )

    # scscore's fingerprint, not this model's: 1024 bits with chirality.
    as_scscore = base.model_copy(
        update={"arm": "as-scscore", "fp_len": 1024, "use_chirality": True}
    )
    wrong = compare.judge_plausibility(base, as_scscore)
    if wrong.verdict != "undecided":
        raise Broken(f"the wrong model's fingerprint was compared anyway: {wrong.verdict}")

    # A probe set where nothing landed inside the sigmoid's range.
    saturated = base.model_copy(
        update={
            "arm": "saturated",
            "probes": plausibility.Probes(compared=291, worst=0.0, inside=0),
        }
    )
    vacuous = compare.judge_plausibility(base, saturated)
    if vacuous.verdict != "undecided":
        raise Broken(f"a probe set that saturated was believed: {vacuous.verdict}")

    note(
        self_equivalent=same.verdict,
        refutes=refuted.verdict,
        decision=decision.verdict,
        saturated_probes=vacuous.verdict,
    )
    return {
        "confirmed": same.verdict,
        "refuted": refuted.verdict,
        "flipped_decision": decision.verdict,
        "wrong_fingerprint": wrong.verdict,
        "saturated_probes": vacuous.verdict,
    }


@stage("fast-filter-upstream-{commit}", checkpoint=True, uses_stack=False, reads=True)
def upstream_scores(start: Deployed, commit: str, corpus: str, threshold: float) -> dict[str, str]:
    """Score the corpus through upstream's own service, by both of its routes.

    Through the module's port rather than the gateway: the gateway's wrapper is
    its own code and its own batching, and what this arm is meant to record is
    the model's answer.

    **Both routes, because upstream calls the model two ways.**
    `/fast_filter_evaluate` takes `[reactant, target]` and runs the model at
    batch size 1; `/fast_filter_evaluate_batch` splits reaction SMILES itself,
    stacks every fingerprint and calls the model once. The fingerprinting is
    the same code, so any difference between them is TensorFlow's accumulation
    over a stack rather than a vector — and `expand_one`, the only caller on
    the search path, uses the batch one. Knowing the size of upstream's own
    disagreement is what makes the port's number mean something.

    **`status` is checked, not just `results`.** On any exception
    `fast_filter_server.py` returns its `base_response`, whose `results` is the
    empty list; and the single route nests its answer as
    `results[0][0][0]["score"]`, so a shape that changed would otherwise read
    as a missing score rather than as a failure.
    """
    wait_until_up(start.modules)
    port = start.ports.get("fast_filter")
    if port is None:
        raise Broken(f"the deployment has no fast_filter port: {sorted(start.ports)}")

    reactions = _corpus(REPO / corpus)
    single = []
    for reaction in reactions:
        reactants, _, product = reaction.partition(">>")
        if not product:
            raise Broken(f"not a reaction: {reaction!r}")
        score = _ask_single(port, reactants, product, reaction)
        single.append(
            plausibility.Case(reaction=reaction, score=score, passes=keeps(score, threshold))
        )

    batched = _ask_batch(port, reactions)
    if len(batched) != len(reactions):
        raise Broken(
            f"fast_filter_evaluate_batch answered {len(batched)} scores for {len(reactions)}"
        )

    paths = {}
    for arm, cases in (
        ("upstream", single),
        (
            "upstream-batch",
            [
                plausibility.Case(reaction=r, score=float(v), passes=keeps(float(v), threshold))
                for r, v in zip(reactions, batched, strict=True)
            ],
        ),
    ):
        recording = _upstream_recording(arm, cases, threshold)
        out = work_path(f"fast-filter-{arm}", arch(), commit)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(recording.model_dump_json(indent=1))
        note(
            arm=arm,
            reactions=len(cases),
            passing=recording.passing,
            borderline=recording.borderline,
            margin=f"{recording.margin:.3g}",
            recording=str(out),
        )
        paths[arm] = str(out)
    return paths


def _post(port: int, route: str, body: dict, what: str):
    """One request to upstream's fast_filter, with its envelope unwrapped.

    The envelope is `{"status", "error", "results"}` and `status` is `"FAIL"`
    until the handler sets it, so a traceback that left `results` empty is
    refused here rather than recorded as a score.
    """
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/{route}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=600) as answer:
            payload = json.load(answer)
    except urllib.error.HTTPError as e:
        raise Broken(f"{route} refused {what!r}: {e.code} {e.read()[:300]!r}") from e
    if payload.get("status") != "SUCCESS":
        raise Broken(
            f"{route} failed for {what!r}: status={payload.get('status')!r}, "
            f"error={str(payload.get('error'))[:400]!r}"
        )
    return payload["results"]


def _ask_single(port: int, reactants: str, product: str, what: str) -> float:
    """`/fast_filter_evaluate`, whose answer is nested four deep.

    `evaluate` wraps the score in a list of outcomes inside a list of
    contexts — and then the server appends *that* to its own `results`. So the
    shape is `results[0][0][0]["score"]`, which is one more list than reading
    either file alone suggests. Unwrapping it by position rather than
    searching for a number is what turned this into an error instead of a
    missing score: measured, run 31 failed here and said what the shape was.
    """
    results = _post(port, "fast_filter_evaluate", {"smiles": [reactants, product]}, what)
    try:
        score = results[0][0][0]["score"]
    except (IndexError, KeyError, TypeError) as e:
        raise Broken(f"fast_filter_evaluate answered {str(results)[:300]} for {what!r}") from e
    return float(score)


def _ask_batch(port: int, reactions: list[str]) -> list[float]:
    results = _post(
        port,
        "fast_filter_evaluate_batch",
        {"rxn_smiles": reactions},
        f"{len(reactions)} reactions",
    )
    if not isinstance(results, list):
        raise Broken(f"fast_filter_evaluate_batch answered {results!r}, expected a list")
    return [float(v) for v in results]


@stage("fast-filter-tab-{commit}", checkpoint=True, uses_stack=False, reads=True)
def tab_scores(commit: str, corpus: str, threshold: float) -> str:
    """Score the corpus with the port: wasm for the arithmetic, Emscripten
    RDKit for the fingerprints, under node.

    The build fetches (`nix/chem` takes rdchiral_cpp from gitlab, and a
    `git+https` input is fetched by the evaluating nix rather than by the
    daemon), so it wants a client attached the first time and is a cache hit
    afterwards. Nothing in the run itself leaves the VM.
    """
    printed = run_fetching(
        "nix build --no-link --print-out-paths '.#fast-filter-run'",
        what="building the ported filter",
    )
    paths = [
        line.strip() for line in printed.splitlines() if line.strip().startswith("/nix/store/")
    ]
    if not paths:
        raise Broken(f"the build printed no store path:\n{printed[-2000:]}")

    out = work_path("fast-filter-tab", arch(), commit)
    out.parent.mkdir(parents=True, exist_ok=True)
    run(
        f"{paths[-1]}/bin/fast-filter-run {REPO / corpus} {out} {threshold}",
        what="scoring the corpus with the port",
    )
    recording = plausibility.Recording.model_validate_json(out.read_text())
    note(
        arm="tab",
        reactions=len(recording.cases),
        passing=recording.passing,
        borderline=recording.borderline,
        margin=f"{recording.margin:.3g}",
        unreadable=recording.unreadable,
        probes=recording.probes.compared,
        probes_inside=recording.probes.inside,
        probe_worst=f"{recording.probes.worst:.3g}",
        recording=str(out),
    )
    return str(out)


# -- the experiment -----------------------------------------------------------


@experiment()
def fast_filter_matches(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Score one corpus of reactions with both implementations and judge."""
    commit = stack.pushed_commit(REPO)
    reactions = _corpus(REPO / p.corpus)
    x.note(
        commit=commit,
        corpus=p.corpus,
        reactions=len(reactions),
        threshold=p.threshold,
        arch=arch(),
    )

    checked = comparison_works(commit, p.threshold)

    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    deployed = upstream_up(stack.stack_key(REPO, list(modules)), modules)

    recorded = upstream_scores(deployed, commit, p.corpus, p.threshold)
    upstream = plausibility.Recording.model_validate_json(
        Path(recorded["upstream"]).read_text()
    )
    batched = plausibility.Recording.model_validate_json(
        Path(recorded["upstream-batch"]).read_text()
    )
    ported = plausibility.Recording.model_validate_json(
        Path(tab_scores(commit, p.corpus, p.threshold)).read_text()
    )

    # Upstream against upstream first: it calls this model two ways, and
    # `expand_one` uses the batch one. If its own two answers disagree then
    # "equivalent to upstream" has two meanings and the port has to be told
    # which, so this is worth knowing before the port's claim is read.
    internal = compare.judge_plausibility(upstream, batched, tolerance=p.tolerance)
    judged = compare.judge_plausibility(upstream, ported, tolerance=p.tolerance)
    # And the port against the route the search actually calls, which is the
    # claim that will matter once `expand_one` is ported.
    on_path = compare.judge_plausibility(batched, ported, tolerance=p.tolerance)
    for comparison in (internal, judged, on_path):
        for claim in comparison.judgements:
            x.note(claim=f"{claim.verdict}: {claim.prediction} - {claim.why}")

    report = compare.summarise([internal, judged, on_path])
    return x.report(
        commit=commit,
        arch=arch(),
        corpus=p.corpus,
        threshold=p.threshold,
        comparison_checked=checked,
        arms={
            arm.arm: {
                "reactions": len(arm.cases),
                "passing": arm.passing,
                "borderline": arm.borderline,
                "margin": arm.margin,
                **(
                    {"unreadable": arm.unreadable, "probes": arm.probes.model_dump()}
                    if arm.records_bits
                    else {}
                ),
            }
            for arm in (upstream, batched, ported)
        },
        **report,
    )
