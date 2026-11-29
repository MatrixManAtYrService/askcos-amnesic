"""Does the tab answer template relevance the way upstream does?

This is the verification flow as an experiment: submitted to the fermenter,
run there in a systemd unit of its own, and judged against claims it states
before it starts. `askcos-verify experiment run` posts this file; nothing on
this machine has to stay connected while it runs, which matters because the
expensive half of it is a WASM compile and six conda environments.

**The order is by cost, cheapest first**, so a mistake is found by the cheapest
step that can find it:

1. `comparison_works` — in this process, over the recording committed in
   `golden/`: compare it with itself (must confirm), then move one precursor
   and compare again (must refute). Milliseconds, no VM work, and it fails the
   run before anything is built if the comparison has stopped being able to
   tell the arms apart. A check that cannot fail is worth nothing, and this is
   where that is established rather than assumed.
2. `upstream_up` — upstream's own processes. Minutes the first time (conda),
   then a checkpoint the next run restores.
3. `upstream_answers` — one request per molecule, plus what upstream's own
   RDKit made of the corpus, merged into one recording.
4. `cut_logits` — the whole distribution per molecule, which decides which
   answers sit at the cumulative-probability cut (`askcos_verify.cut`).
5. `tab_built` — the page and its headless driver. The long one: RDKit and
   rdchiral through Emscripten.
6. `tab_answers` — drive the page in headless chromium and keep its digest.
7. the comparison itself, in this process (`askcos_verify.compare`).

**Why these stages and not ferment's `ExperimentStructure`.** The structured
form gives named arms, trails and arm reuse, but it needs a `StackSpec`: at
least one git service, pinned to a commit, built by a recipe. This repo
arrives on the fermenter by `push_dir` and is built by its own flake, so there
is no commit to fetch and no recipe to name. Rather than invent a remote to
satisfy the shape, the arms here are stages keyed on the pushed commit, which
is what actually identifies the code under test (`stack.PUSHED_COMMIT`), and
the predictions are judged by `askcos_verify.compare` into the same
`Judgement` records a structured run would produce.

**Every stage declares `reads=True`.** A stage that declares no `Outside`
gets an empty egress recording, so its outbound reads fail closed — and this
fermenter has no egress cache to switch, because nothing here fakes upstream's
network. `reads=True` is the setting that leaves the outside alone. What it
costs is the fail-closed default, which this flow does not use.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import sys
import tempfile
from pathlib import Path

from ferment.flow import FlowExperiment, experiment, note, stage
from pydantic import BaseModel

from askcos_verify import compare, cut, lenses, stack
from askcos_verify.stages import (
    MODULE,
    REPO,
    Broken,
    Deployed,
    Recorded,
    arch,
    covers_corpus,
    run,
    run_fetching,
    upstream_up,
    wait_until_up,
    work_path,
)


@dataclasses.dataclass
class Params:
    """What the run was submitted with (`--param name=value`)."""

    model: str = "bkms_metabolic"
    corpus: str = "corpus/template_relevance.txt"
    modules: str = "mongo,gateway,template_relevance"
    page_port: int = 8099
    tolerance: float = lenses.SCORE_TOLERANCE
    # A recording to compare upstream against as well: upstream on another
    # architecture, or an earlier version of it. This is the only pair that can
    # be judged on scores, because only upstream records them.
    reference: str = "golden/templ_rel_bkms_metabolic.x86_64-linux.json"


class Logits(BaseModel):
    """The whole distribution per molecule, which the cut needs and no
    recording can carry: a template's cumulative probability counts the
    templates above it that produced nothing (`askcos_verify.cut`)."""

    path: str
    molecules: int


class Built(BaseModel):
    """The page and its driver, as a store path. Keyed on by the next stage, so
    a page that changed makes the recording again and one that didn't does
    not."""

    out_path: str


@stage("comparison-works-{commit}", uses_stack=False, reads=True)
def comparison_works(commit: str, reference: str) -> dict[str, str]:
    """Establish that the comparison can refute, before anything expensive.

    Compares the committed recording with itself, which must be confirmed, and
    then with a copy of itself in which one answer's precursors have moved,
    which must be refuted. A flow whose checks cannot fail would report every
    run as agreement, including the runs where the port is wrong.
    """
    path = REPO / reference
    if not path.exists():
        raise Broken(
            f"no recording at {path} to check the comparison against (--param reference=...)"
        )
    same = compare.judge(
        lenses.read_upstream(path, arm="reference"),
        lenses.read_upstream(path, arm="reference-again"),
    )
    if same.verdict != "confirmed":
        raise Broken(f"the comparison does not confirm a recording against itself: {same.verdict}")
    moved = json.loads(path.read_text())
    reactants = moved["cases"][0]["response"]["reactants"]
    reactants[0] = f"{reactants[0]}.[Na+]"  # A precursor set that is not the one upstream gave.
    # Somewhere that isn't the checkout: the repo on the fermenter is a push
    # destination, and a stage that leaves files in it makes the next push's
    # diff lie about what was deployed.
    with tempfile.TemporaryDirectory() as tmp:
        perturbed = Path(tmp) / "perturbed.json"
        perturbed.write_text(json.dumps(moved))
        differs = compare.judge(
            lenses.read_upstream(path, arm="reference"),
            lenses.read_upstream(perturbed, arm="perturbed"),
        )
    if differs.verdict != "refuted":
        raise Broken(
            "the comparison confirms a recording against one whose precursors were moved: "
            f"{differs.verdict}. It cannot tell the arms apart, so nothing it says about them counts."
        )
    note(comparison="can confirm and can refute", checked_against=str(path))
    return {"confirmed_on": "itself", "refuted_on": "one moved precursor set"}


def _corpus_tag(corpus: Path) -> str:
    """A short digest of a corpus's contents, for naming what was run over it.

    Contents, not the path: two paths holding the same molecules are the same
    corpus, and one path whose contents changed is not."""
    return hashlib.sha256(corpus.read_bytes()).hexdigest()[:8]


@stage("upstream-answers-{commit}-{model}", checkpoint=True, uses_stack=False, reads=True)
def upstream_answers(start: Deployed, commit: str, model: str, corpus: str) -> Recorded:
    """Record what upstream answers, and what it was asked.

    Two halves from two places, as `nix/golden/merge_golden.py` describes: the
    service's responses over HTTP, and the canonical SMILES and fingerprint
    bits upstream's own RDKit produced, read from inside the module's
    environment. Without the second half, a ranking difference caused by a
    different model input is indistinguishable from a bug in the port — which
    is the whole reason `ModelInput` is the first claim.

    The second half runs through the module's own launcher, which puts the
    module's pinned source in the working directory so `utils` is importable.
    Every path handed to it is therefore absolute: relative ones resolve
    against that source tree, not against this repo, and the only sign of it
    is `can't open file 'nix/golden/upstream_inputs.py'` after the first half
    has already spent twenty-five minutes. `nix/checks`'s own record runner
    passes `realpath` for the same reason.
    """
    port = start.ports.get(MODULE)
    if port is None:
        raise RuntimeError(f"{MODULE} is not in this deployment ({', '.join(start.ports)})")
    # Taking the handoff puts the workload's *data* back; it does not promise
    # that anything is listening. Snapshotting the volume stops and restarts
    # the stack, and so does restoring it, so arriving here straight after
    # either one means the ports are still coming up — which showed as
    # `ConnectionRefused` on the first molecule, after the board had already
    # said "ready" a minute earlier for a process that was then restarted.
    wait_until_up(start.modules)
    # The corpus is in the name because it is in the stage's fingerprint: two
    # runs at one commit over different corpora are different stages, and
    # letting them share a filename leaves the first one's checkpoint pointing
    # at the second one's answers. A five-molecule run did exactly that to a
    # seventy-six-molecule one.
    out = work_path(f"upstream-{arch()}", f"{model}-{_corpus_tag(REPO / corpus)}", commit)
    responses, inputs = out.with_suffix(".responses.json"), out.with_suffix(".inputs.json")
    if covers_corpus(responses, REPO / corpus):
        # One request per molecule is twenty-five minutes of this stage's life,
        # and a stage that fails after it would otherwise spend them again on
        # the next attempt. The file is named by everything the stage is keyed
        # on, and it is reused only when it answers exactly this corpus, so
        # reusing it says no more than the fingerprint already does.
        note(reusing=str(responses), why="it already answers this corpus")
    else:
        run(
            f"{sys.executable} nix/golden/record_templ_rel.py "
            f"http://127.0.0.1:{port} {model} {REPO / corpus} {responses}",
            what=f"asking upstream about every molecule in {corpus}",
        )
    run_fetching(
        f"nix run .#upstream-python-{MODULE} -- "
        f"{REPO}/nix/golden/upstream_inputs.py {REPO / corpus} {inputs}",
        what="reading the corpus with upstream's own RDKit",
    )
    run(
        f"{sys.executable} nix/golden/merge_golden.py {responses} {inputs} {out}",
        what="merging the two halves of the recording",
    )
    recording = lenses.read_upstream(out)
    note(arm="upstream", cases=len(recording.cases), recording=str(out))
    return Recorded(
        arm=f"upstream-{arch()}", path=str(out), cases=len(recording.cases), inputs=str(inputs)
    )


@stage("cut-logits-{commit}-{model}", checkpoint=True, uses_stack=False, reads=True)
def cut_logits(upstream: Recorded, commit: str, model: str) -> Logits:
    """Recompute the whole distribution, so the cut can be decided.

    Runs the converted ONNX graph over the fingerprints upstream recorded.
    Upstream's own network exposes no logits, which is why this is a
    recomputation rather than a reading; `askcos_verify.cut` sets out what that
    is worth and what it rests on. Without it the comparison still runs, and a
    template whose inclusion rounding decides is reported as a difference.
    """
    # Named after the inputs it was computed from, rather than independently:
    # these logits mean nothing apart from that file, and a name of their own
    # would be one more thing that two corpora could collide on.
    out = Path(upstream.inputs).with_suffix(".logits.json")
    run_fetching(
        f"nix run .#logits-templ-rel -- {out} {upstream.inputs}",
        what="recomputing the corpus logits, for the cumulative-probability cut",
    )
    found = cut.read_logits(out)
    note(logits=str(out), molecules=len(found))
    return Logits(path=str(out), molecules=len(found))


@stage("tab-built-{commit}", checkpoint=True, uses_stack=False, reads=True)
def tab_built(commit: str) -> Built:
    """Build the page and the headless driver.

    The long one, and the one that fetches: `nix/chem` takes rdchiral_cpp from
    gitlab, and a `git+https` flake input is fetched by the evaluating nix
    process rather than by the daemon. Once the store has it, this is a cache
    hit and needs nobody attached.
    """
    printed = run_fetching(
        "nix build --no-link --print-out-paths '.#browser-headless'",
        what="building the page and its driver",
    )
    paths = [
        line.strip() for line in printed.splitlines() if line.strip().startswith("/nix/store/")
    ]
    if not paths:
        raise RuntimeError(f"the build printed no store path:\n{printed[-2000:]}")
    return Built(out_path=paths[-1])


@stage("tab-answers-{commit}", checkpoint=True, uses_stack=False, reads=True)
def tab_answers(built: Built, commit: str, model: str, port: int) -> Recorded:
    """Drive the page in headless chromium and keep what it answered.

    Nothing leaves the VM: the page is a store path and the browser talks to
    the static server beside it. This is the arm that runs with nobody
    watching, which is the point of the whole arrangement.
    """
    out = work_path("tab", model, commit)
    run(
        f"{built.out_path}/bin/browser-headless {out} {port}",
        what="driving the page in headless chromium",
    )
    recording = lenses.read_candidate(out, arm="tab")
    note(arm="tab", cases=len(recording.cases), recording=str(out))
    return Recorded(arm="tab", path=str(out), cases=len(recording.cases))


# -- the experiment -----------------------------------------------------------


@experiment()
def templ_rel_matches(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Run both arms over one corpus and judge the claims in `askcos_verify.compare`."""
    commit = stack.pushed_commit(REPO)
    corpus = REPO / p.corpus
    if not corpus.exists():
        raise Broken(f"no corpus at {corpus} (--param corpus=...)")
    molecules = len(
        [line for line in corpus.read_text().splitlines() if line.strip() and line[0] != "#"]
    )
    x.note(commit=commit, model=p.model, corpus=p.corpus, molecules=molecules, arch=arch())

    checked = comparison_works(commit, p.reference)

    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    deployed = upstream_up(stack.stack_key(REPO, list(modules)), modules)
    upstream = upstream_answers(deployed, commit, p.model, p.corpus)
    distribution = cut_logits(upstream, commit, p.model)

    built = tab_built(commit)
    tab = tab_answers(built, commit, p.model, p.page_port)

    logits = cut.read_logits(distribution.path)
    up = lenses.read_upstream(upstream.path, arm=upstream.arm)
    candidate = lenses.read_candidate(tab.path, arm=tab.arm)
    comparisons = [compare.judge(up, candidate, tolerance=p.tolerance, logits=logits)]

    # Upstream against a recording of upstream: the pair that carries scores,
    # and the one that says whether upstream itself still answers as it did.
    reference = REPO / p.reference
    if reference.exists():
        comparisons.insert(
            0,
            compare.judge(
                lenses.read_upstream(reference, arm="reference"),
                up,
                tolerance=p.tolerance,
                logits=logits,
            ),
        )

    summary = compare.summarise(comparisons)
    for claim in summary["claims"]:
        x.note(claim=claim)
    return x.report(
        commit=commit,
        model=p.model,
        corpus=p.corpus,
        molecules=molecules,
        arch=arch(),
        comparison_checked=checked,
        arms={
            "upstream": upstream.model_dump(),
            "tab": tab.model_dump(),
            "logits": distribution.model_dump(),
            "page": built.out_path,
            "reference": str(reference) if reference.exists() else None,
        },
        **summary,
    )
