"""Upstream's scscore against the ported one, over the same molecules.

The first comparison in this repository where both arms are genuinely two
implementations of one thing and neither is a stand-in: upstream's
`scscore_server.py` in its own conda environment on one side, and the Rust
port compiled to wasm, with fingerprints from the Emscripten RDKit, on the
other. `templ_rel_matches` compares two implementations too, but of a handler
around a network both arms share; here the whole model is reimplemented, so a
difference has nowhere to hide.

What makes it worth running rather than assuming:

- **The port already agrees with upstream's arithmetic.** `nix/weights` ships
  204 fingerprints and the scores upstream's own numpy gives them, and both
  the native crate and the wasm build land 6.3e-7 away. So this experiment is
  not asking whether the matmul is right. It is asking whether *the same
  molecule* produces the same fingerprint, through two different RDKit builds,
  and then the same score — which is the only part the probes cannot reach,
  because upstream's service returns a score and never its fingerprint.
- **Three refusals come before any claim**: a corpus the arms do not share,
  fingerprint parameters that are not upstream's own constants, and a port
  whose probe difference is past the tolerance. Each would otherwise appear as
  a page of score differences with a single cause.

The order of the claims is the attribution: `parsed` says the two RDKits
accepted the same molecules, and only then does `scored` compare numbers. A
molecule scored 0.0 is one whose fingerprint was empty, which is a parsing
difference dressed as a low complexity, so it is judged first and separately.
"""

from __future__ import annotations

import dataclasses
import json
import urllib.error
import urllib.request
from pathlib import Path

from ferment.flow import FlowExperiment, experiment, note, stage

from askcos_verify import compare, complexity, stack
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

    corpus: str = "corpus/template_relevance.txt"
    # scscore needs nothing else up: it holds its own weights and asks no
    # other module anything, so this is the smallest stack in the repo.
    modules: str = "scscore"
    tolerance: float = complexity.SCORE_TOLERANCE


def _corpus(path: Path) -> list[str]:
    return [
        line.strip()
        for line in path.read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]


# -- stages -------------------------------------------------------------------


@stage("scscore-comparison-works-{commit}", uses_stack=False, reads=True)
def comparison_works(commit: str) -> dict[str, str]:
    """Ask the comparison whether it can tell anything, before anything runs.

    Same three questions as the tree search's first stage, against a recording
    built here rather than a fixture, because a scscore recording is small
    enough to write down: an implementation against itself must confirm, a
    moved score must refute, and an arm whose fingerprint is not upstream's
    must not be compared at all. The last is the one that matters most for
    this experiment, since a re-converted model is the easiest way to get a
    page of differences with one cause.
    """
    base = complexity.Recording(
        arm="fixture",
        fp_len=complexity.UPSTREAM_FP_LEN,
        fp_radius=complexity.UPSTREAM_FP_RADIUS,
        use_chirality=complexity.UPSTREAM_USE_CHIRALITY,
        score_scale=complexity.UPSTREAM_SCORE_SCALE,
        cases=[
            complexity.Case(smiles="CCO", score=1.0),
            complexity.Case(smiles="CC(=O)Oc1ccccc1C(=O)O", score=1.5930636),
            complexity.Case(smiles="not a molecule", score=0.0),
        ],
    )
    same = compare.judge_complexity(base, base.model_copy(update={"arm": "fixture-again"}))
    if same.verdict != "confirmed":
        raise Broken(f"an implementation is not equivalent to itself: {same.verdict}")

    moved = base.model_copy(
        update={
            "arm": "moved",
            "cases": [
                case.model_copy(update={"score": case.score + 1e-3}) if case.score else case
                for case in base.cases
            ],
        }
    )
    refuted = compare.judge_complexity(base, moved)
    if refuted.verdict != "refuted":
        raise Broken(f"the comparison does not refute a moved score: {refuted.verdict}")

    # A parse difference must be judged as one, not as a score difference.
    unparsed = base.model_copy(
        update={
            "arm": "unparsed",
            "cases": [
                case.model_copy(update={"score": 2.0}) if case.score == 0.0 else case
                for case in base.cases
            ],
        }
    )
    parsing = compare.judge_complexity(base, unparsed)
    if parsing.verdict != "refuted":
        raise Broken(f"a molecule one arm could not parse was not refuted: {parsing.verdict}")
    if next(j for j in parsing.judgements if j.lens == "parsed").verdict != "refuted":
        raise Broken("a parse difference was reported as something other than `parsed`")

    # And an arm whose fingerprint is not upstream's is not compared.
    rewidened = base.model_copy(update={"arm": "2048", "fp_len": 2048})
    wrong = compare.judge_complexity(base, rewidened)
    if wrong.verdict != "undecided":
        raise Broken(f"a different fingerprint width was compared anyway: {wrong.verdict}")

    note(self_equivalent=same.verdict, refutes=refuted.verdict, parsing=parsing.verdict)
    return {
        "confirmed": same.verdict,
        "refuted": refuted.verdict,
        "parse_difference": parsing.verdict,
        "wrong_fingerprint": wrong.verdict,
    }


@stage("scscore-upstream-{commit}", checkpoint=True, uses_stack=False, reads=True)
def upstream_scores(start: Deployed, commit: str, corpus: str) -> dict[str, str]:
    """Score the corpus through upstream's own service, by both of its routes.

    Through the module's port rather than the gateway: the gateway's
    `/api/scscore` wrapper is its own code and its own batching, and what this
    arm is meant to record is the model's answer.

    **Both routes, because upstream implements the forward pass twice.**
    `/scscore` splits a mixture and takes the maximum per component;
    `/scscore_batch` collects the components of every molecule into a set,
    scores the set, and takes the maximum afterwards. `expand_one` — the only
    caller on the search path — uses the batch one. Two implementations of one
    thing inside upstream is the same situation this repository exists for, so
    they get compared to each other as well.

    **`status` is checked, not just `results`.** On any exception
    `scscore_server.py` returns its `base_response`, whose `results` is
    **0.0** — the same number it returns for a molecule whose fingerprint is
    empty. So a traceback inside upstream is indistinguishable from an
    unparseable SMILES by the number alone, and recording it as a score would
    be a failure agreeing with the port's own 0.0, reported as a confirmation.
    """
    wait_until_up(start.modules)
    port = start.ports.get("scscore")
    if port is None:
        raise Broken(f"the deployment has no scscore port: {sorted(start.ports)}")

    molecules = _corpus(REPO / corpus)
    single = [
        complexity.Case(smiles=smiles, score=_ask(port, "scscore", {"smiles": smiles}, smiles))
        for smiles in molecules
    ]
    batched = _ask(
        port, "scscore_batch", {"smiles_list": molecules}, f"{len(molecules)} molecules", many=True
    )
    if len(batched) != len(molecules):
        raise Broken(f"scscore_batch answered {len(batched)} scores for {len(molecules)}")

    paths = {}
    for arm, cases in (
        ("upstream", single),
        ("upstream-batch", [
            complexity.Case(smiles=s, score=float(v)) for s, v in zip(molecules, batched, strict=True)
        ]),
    ):
        recording = complexity.Recording(
            arm=arm,
            # Upstream's own constants: it has no meta file, they are in its
            # source, and `disagrees_with_upstream_constants` checks both arms
            # against the same numbers rather than against each other.
            fp_len=complexity.UPSTREAM_FP_LEN,
            fp_radius=complexity.UPSTREAM_FP_RADIUS,
            use_chirality=complexity.UPSTREAM_USE_CHIRALITY,
            score_scale=complexity.UPSTREAM_SCORE_SCALE,
            cases=cases,
        )
        out = work_path(f"scscore-{arm}", arch(), commit)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(recording.model_dump_json(indent=1))
        note(
            arm=arm,
            molecules=len(cases),
            unscored=recording.unscored,
            saturated=recording.saturated,
            recording=str(out),
        )
        paths[arm] = str(out)
    return paths


def _ask(port: int, route: str, body: dict, what: str, many: bool = False):
    """One request to upstream's scscore, with its envelope unwrapped.

    The envelope is `{"status", "error", "results"}` and `status` is `"FAIL"`
    until the handler sets it, so a failure that left `results` at its default
    of 0.0 is refused here rather than recorded as a score. See the stage's
    docstring for why that matters more than it looks.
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
    results = payload["results"]
    if many:
        if not isinstance(results, list):
            raise Broken(f"{route} answered {results!r}, expected a list of scores")
        return [float(v) for v in results]
    if isinstance(results, list):
        raise Broken(f"{route} answered a list for one molecule: {results!r}")
    return float(results)


@stage("scscore-tab-{commit}", checkpoint=True, uses_stack=False, reads=True)
def tab_scores(commit: str, corpus: str) -> str:
    """Score the corpus with the port: wasm for the arithmetic, Emscripten
    RDKit for the fingerprints, under node.

    The build fetches (`nix/chem` takes rdchiral_cpp from gitlab, and a
    `git+https` input is fetched by the evaluating nix rather than by the
    daemon), so it wants a client attached the first time and is a cache hit
    afterwards. Nothing in the run itself leaves the VM.
    """
    printed = run_fetching(
        "nix build --no-link --print-out-paths '.#scscore-run'",
        what="building the ported scorer",
    )
    paths = [
        line.strip() for line in printed.splitlines() if line.strip().startswith("/nix/store/")
    ]
    if not paths:
        raise Broken(f"the build printed no store path:\n{printed[-2000:]}")

    out = work_path("scscore-tab", arch(), commit)
    out.parent.mkdir(parents=True, exist_ok=True)
    run(
        f"{paths[-1]}/bin/scscore-run {REPO / corpus} {out}",
        what="scoring the corpus with the port",
    )
    recording = complexity.Recording.model_validate_json(out.read_text())
    note(
        arm="tab",
        molecules=len(recording.cases),
        unscored=recording.unscored,
        saturated=recording.saturated,
        probes=recording.probes.compared,
        probe_worst=f"{recording.probes.worst:.3g}",
        recording=str(out),
    )
    return str(out)


# -- the experiment -----------------------------------------------------------


@experiment()
def scscore_matches(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Score one corpus with both implementations and judge the claims."""
    commit = stack.pushed_commit(REPO)
    molecules = _corpus(REPO / p.corpus)
    x.note(commit=commit, corpus=p.corpus, molecules=len(molecules), arch=arch())

    checked = comparison_works(commit)

    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    deployed = upstream_up(stack.stack_key(REPO, list(modules)), modules)

    recorded = upstream_scores(deployed, commit, p.corpus)
    upstream = complexity.Recording.model_validate_json(
        Path(recorded["upstream"]).read_text()
    )
    batched = complexity.Recording.model_validate_json(
        Path(recorded["upstream-batch"]).read_text()
    )
    ported = complexity.Recording.model_validate_json(
        Path(tab_scores(commit, p.corpus)).read_text()
    )

    # Upstream against upstream first: it implements this forward pass twice,
    # once per route, and `expand_one` uses the batch one. If its own two
    # answers disagree then "equivalent to upstream" has two meanings and the
    # port has to be told which, so this is worth knowing before the port's
    # claim is read.
    internal = compare.judge_complexity(upstream, batched, tolerance=p.tolerance)
    judged = compare.judge_complexity(upstream, ported, tolerance=p.tolerance)
    for comparison in (internal, judged):
        for claim in comparison.judgements:
            x.note(claim=f"{claim.verdict}: {claim.prediction} - {claim.why}")

    report = compare.summarise([internal, judged])
    return x.report(
        commit=commit,
        arch=arch(),
        corpus=p.corpus,
        comparison_checked=checked,
        arms={
            "upstream": {
                "molecules": len(upstream.cases),
                "unscored": upstream.unscored,
                "saturated": upstream.saturated,
            },
            "upstream-batch": {
                "molecules": len(batched.cases),
                "unscored": batched.unscored,
                "saturated": batched.saturated,
            },
            "tab": {
                "molecules": len(ported.cases),
                "unscored": ported.unscored,
                "saturated": ported.saturated,
                "probes": ported.probes.model_dump(),
            },
        },
        **report,
    )
