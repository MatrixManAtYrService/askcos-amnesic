"""Upstream's one-step expansion against the ported one, over one recording.

`expand_one` is the first component where "ported" says almost nothing about
arithmetic. It canonicalises, deduplicates, checks ban lists, filters, prices,
scores, reranks and numbers; the models it calls are each their own component
with their own page. What this comparison is about is the sequence and the
bookkeeping — and the bookkeeping is where a difference stops being a
tolerance and starts being a different tree.

**One recording drives both arms.** Upstream runs the expansion while every
answer its callees give is written down, and the port replays exactly those
answers. So:

- a difference is the reshaping, with nowhere else to hide. Letting the port
  call the models itself would leave every difference free to be a model
  answering twice inside its own tolerance — `retro_template_relevance`'s claim
  is "scores within 1e-4", and 1e-4 reorders two adjacent precursors and
  renumbers every rank below them;
- the models' own agreement is **not** re-tested here. It is claimed on their
  pages, and this run would confirm just as loudly if every one of them were
  wrong in the same way on both arms.

It is the same seam `tree_search_matches` uses one level up, for the reason
stated there, and `modules/expand_one/src/recorded.rs` is its other half.

**Four of upstream's blocks never run**, because a tree search never asks for
them: template extraction, reacting atoms, the selectivity check and
clustering (`mcts/api/expand_one_api.py` hardcodes `return_reacting_atoms:
False` and strips its `None` rerank so the controller's `relevance_heuristic`
applies). The port's `Options` **refuses** them rather than ignoring them, and
the recorder drives the controller with MCTS's own values rather than through
the server's defaults, so what is compared is the path a search takes.

**Two kinds of molecule are left out, and both are named in the report.**

- One whose two canonical forms differ. Upstream canonicalises the product
  twice under one name — `canonicalize_smiles`, which clears atom-map numbers,
  then `Chem.MolToSmiles(mol, isomericSmiles=True)`, which does not — and the
  second decides the self-reaction test and one of the two banned spellings.
  The port models a single form, so a mapped input is outside what it claims.
  Skipped by the recorder, counted here, and written down on the page as a gap
  rather than compared and refuted.
- One upstream itself could not expand. `canonicalize_smiles` has no guard for
  an unreadable fragment, so it raises, and the exception reaches the service
  as `status: FAIL`, `ExpandOneAPI` as `None`, and MCTS as a chemical with no
  precursors. Recorded as upstream's answer, and excluded from the claims
  because the port answers it rather than dying of it — a divergence that the
  stats name and that no lens is asked to judge.

The stages, cheapest first:

1. `comparison_works` — in this process, no VM work: a recording against
   itself must confirm, a reordered copy must refute, a hole in the recording
   must come back undecided, and a corpus of dead ends must be refused.
2. `upstream_up` + `seeded` — mongo, the gateway, `template_relevance`,
   `fast_filter` and `scscore`, with the `bkms` profile: the enzymatic
   templates the retro backend applies and the catalogues the pricer reads.
   Not `mcts` and not `rxnmapper`: nothing here runs a search, and atom
   mapping is off on this path.
3. `recorded` — upstream's own process, patched, one expansion per molecule.
4. `replayed` — the port, over exactly that recording, under node.
5. `lived` — the port again with **nothing recorded**: its own chemistry
   module, its own template model, filter and scorer, its own catalogue.

**The fifth stage is a different comparison, and is reported apart.** The
first four isolate the orchestration, which is what gives a difference a
name. They would confirm just as loudly if no two ported components had ever
been run on each other's output — and until `nix/live` none had. The live arm
expands the same corpus with the tab's services composed, and
`askcos_verify.live` judges it against upstream in two layers: every callee's
answers laid beside upstream's recorded ones, over the questions both were
asked, and then the precursors that survived. Its claims are under `live` in
the report and do not move this experiment's own verdict, which stays the
orchestration's: a difference there is the port's reshaping, and a difference
here could be any component's rounding, so the two are not one number.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path

from ferment.flow import FlowExperiment, experiment, note, stage
from pydantic import BaseModel

from askcos_verify import buyables, compare, datasets, expansions, live, pricer, stack
from askcos_verify.stages import (
    REPO,
    Broken,
    Deployed,
    Seeded,
    arch,
    catalogue_path,
    data_root,
    present,
    run_fetching,
    seed_key,
    seeded,
    upstream_up,
    wait_until_up,
    work_path,
)


@dataclasses.dataclass
class Params:
    """What the run was submitted with (`--param name=value`)."""

    # The same corpus the retro model's own comparison uses. One file rather
    # than two: these are the molecules whose expansions this repository has
    # already looked at from the model's side, and a second list would be a
    # second thing to keep in step for no claim it would strengthen.
    corpus: str = "corpus/template_relevance.txt"
    # The gateway because that is the door the controller knocks on; the three
    # modules because those are the callees; mongo because the templates and
    # the catalogues are there. `mcts` is not: nothing here runs a search.
    modules: str = "mongo,gateway,template_relevance,fast_filter,scscore"
    # The verified retro model, not upstream's default `reaxys`, which this
    # repository has no licence to and no comparison for.
    model: str = "bkms_metabolic"
    # The templates the backend applies and the catalogues the pricer reads.
    profile: str = "bkms"
    tolerance: float = expansions.SCORE_TOLERANCE


class Recording(BaseModel):
    """Where one arm's answers are, and the shape of what is in them."""

    arm: str
    path: str
    #: The callee recording's digest: what both arms were driven by.
    callees: str
    molecules: int
    outcomes: int
    dead_ends: int
    refused: int
    incomplete: int


def _corpus(path: Path) -> tuple[str, ...]:
    return tuple(
        line.strip()
        for line in path.read_text().splitlines()
        if line.strip() and not line.startswith("#")
    )


def _digest(molecules: tuple[str, ...]) -> str:
    """A name for exactly these molecules in this order.

    Contents, not the path: two paths holding the same molecules are the same
    corpus, and one path whose contents changed is not. Run 42's fault, on the
    pricer, was a stage keyed on a filename whose contents had moved.
    """
    return hashlib.sha256("\n".join(molecules).encode()).hexdigest()[:8]


def _listing(molecules: tuple[str, ...], commit: str) -> Path:
    """The corpus as a file, for a recorder that takes a path.

    Written from the molecules the stage was handed rather than read from the
    repository, so the file cannot be a different corpus from the one in the
    stage's fingerprint.
    """
    out = work_path("expand-one-corpus", _digest(molecules), commit, suffix=".txt")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(molecules) + "\n")
    return out


def _described(recording: expansions.Recording, path: Path) -> Recording:
    return Recording(
        arm=recording.arm,
        path=str(path),
        callees=recording.callees,
        molecules=len(recording.expansions),
        outcomes=recording.outcomes,
        dead_ends=recording.dead_ends,
        refused=len(recording.refused),
        incomplete=len(recording.incomplete),
    )


# -- stages -------------------------------------------------------------------


@stage("expand-one-comparison-works-{commit}", uses_stack=False, reads=True)
def comparison_works(commit: str) -> dict[str, str]:
    """Ask the comparison whether it can tell anything, before anything runs.

    Five questions, each the control for the next, and the last two are the
    fault this repository keeps finding in its own instruments rather than in
    either implementation:

    1. an arm against itself must **confirm**;
    2. a copy with two precursors swapped must **refute** — and as
       `precursors`, not as a score, because a reordering is a different
       search;
    3. a copy carrying a different plausibility must refute as `properties`,
       with `precursors` left confirmed, so a report says which it was;
    4. a molecule whose recording came up short must be **undecided**: a hole
       in the input is not a finding about either implementation;
    5. a corpus where every expansion is a dead end must be **refused**. Two
       arms agreeing that nothing can be made agree about an absence, and the
       same answer comes back if the filter was down, or the retro backend, or
       if dedup dropped everything.
    """
    base = expansions.Recording(
        arm="fixture",
        options=expansions.Options(),
        callees="0123456789abcdef",
        expansions=[
            expansions.Expansion(
                smiles="CC(=O)Oc1ccccc1C(=O)O",
                outcomes=[
                    _outcome("CC(=O)O.O=C(O)c1ccccc1O", rank=1, score=-0.5, plausibility=0.9),
                    _outcome("CC(=O)OC(C)=O.O=C(O)c1ccccc1O", rank=2, score=-0.9, plausibility=0.8),
                ],
                proposed=3,
                dropped={"self_reaction": 1},
            ),
            expansions.Expansion(smiles="c1ccccc1", outcomes=[], proposed=0),
        ],
    )

    same = compare.judge_expansions(base, base.model_copy(update={"arm": "fixture-again"}))
    if same.verdict != "confirmed":
        raise Broken(f"an implementation is not equivalent to itself: {same.verdict}")

    swapped = base.model_copy(
        update={
            "arm": "swapped",
            "expansions": [
                base.expansions[0].model_copy(
                    update={"outcomes": list(reversed(base.expansions[0].outcomes))}
                ),
                base.expansions[1],
            ],
        }
    )
    reordered = compare.judge_expansions(base, swapped)
    claims = {j.lens: j.verdict for j in reordered.judgements}
    if claims.get("precursors") != "refuted":
        raise Broken(f"a reordered expansion was not refuted as `precursors`: {claims}")
    if claims.get("properties") != "undecided" or claims.get("scores") != "undecided":
        raise Broken(
            "the claims after `precursors` should be undecided once the arms kept different "
            f"precursors, so one disagreement is not reported four times: {claims}"
        )

    moved = base.model_copy(
        update={
            "arm": "moved",
            "expansions": [
                base.expansions[0].model_copy(
                    update={
                        "outcomes": [
                            base.expansions[0].outcomes[0].model_copy(
                                update={"plausibility": 0.91}
                            ),
                            base.expansions[0].outcomes[1],
                        ]
                    }
                ),
                base.expansions[1],
            ],
        }
    )
    property_moved = compare.judge_expansions(base, moved)
    claims = {j.lens: j.verdict for j in property_moved.judgements}
    if claims.get("properties") != "refuted":
        raise Broken(f"a moved plausibility was not refuted as `properties`: {claims}")
    if claims.get("precursors") != "confirmed":
        raise Broken(
            f"a moved plausibility should leave the precursors confirmed: {claims}"
        )

    short = base.model_copy(
        update={
            "arm": "short",
            "expansions": [
                expansions.Expansion(
                    smiles="CC(=O)Oc1ccccc1C(=O)O",
                    incomplete=['price("CC(=O)O")'],
                ),
                base.expansions[1],
            ],
        }
    )
    hole = compare.judge_expansions(base, short)
    if hole.verdict != "undecided":
        raise Broken(
            f"a recording that came up short was judged rather than reported: {hole.verdict}"
        )

    empty = base.model_copy(
        update={
            "arm": "dead-ends",
            "expansions": [
                e.model_copy(update={"outcomes": []}) for e in base.expansions
            ],
        }
    )
    vacuous = compare.judge_expansions(
        empty, empty.model_copy(update={"arm": "dead-ends-again"})
    )
    if vacuous.verdict != "undecided":
        raise Broken(f"a corpus of dead ends was believed: {vacuous.verdict}")

    note(
        self_equivalent=same.verdict,
        reordered=reordered.verdict,
        moved_property=property_moved.verdict,
        incomplete=hole.verdict,
        all_dead_ends=vacuous.verdict,
    )
    return {
        "confirmed": same.verdict,
        "reordered": reordered.verdict,
        "moved_property": property_moved.verdict,
        "incomplete_recording": hole.verdict,
        "all_dead_ends": vacuous.verdict,
    }


def _outcome(
    outcome: str, *, rank: int, score: float, plausibility: float
) -> expansions.Outcome:
    """One fixture outcome. The numbers are shaped like real ones and are not
    chemistry: what the fixture exercises is the comparison, not the model."""
    return expansions.Outcome(
        outcome=outcome,
        average_model_score=0.3,
        plausibility=plausibility,
        precursor_score=score,
        precursor_rank=rank,
        scscore=2.5,
        rms_molwt=120.0,
        num_rings=1,
        prices=[
            expansions.Price(fragment=fragment, ppg=0.0)
            for fragment in outcome.split(".")
        ],
        ranks=[rank],
    )


@stage("expand-one-upstream-{commit}-{digest}", checkpoint=True, uses_stack=False, reads=True)
def recorded(
    start: Seeded,
    commit: str,
    digest: str,
    model: str,
    molecules: tuple[str, ...],
) -> Recording:
    """Run upstream's own `expand_one` once per molecule, recording its callees.

    `start` is the **seeded** handoff, not the deployed one: restoring it brings
    back the volume with the templates the retro backend applies and the
    catalogues the pricer reads. Taking `Deployed` here would roll the volume
    back past the seed, which is how `export_refdata` once exported nothing and
    reported success.

    The recorder runs through `upstream-python-expand_one`, which puts the
    module's pinned source in the working directory so `expand_one_controller`
    is importable — so every path handed to it is absolute. A relative one
    resolves against that source tree and the only sign is `can't open file`
    after the stack has already come up.
    """
    wait_until_up(start.modules)
    gateway = start.ports.get("gateway")
    if gateway is None:
        raise Broken(f"the deployment has no gateway port: {sorted(start.ports)}")

    out = work_path("expand-one", f"{arch()}-{digest}", commit, suffix="")
    out.mkdir(parents=True, exist_ok=True)
    listing = _listing(molecules, commit)
    run_fetching(
        f"nix run .#upstream-python-expand_one -- "
        f"{REPO}/nix/golden/record_expand_one.py "
        f"http://127.0.0.1:{gateway} {model} {listing} {out}",
        what=f"expanding every molecule of corpus {digest} with upstream's own controller",
    )

    answers = out / "upstream.json"
    recording = expansions.read_upstream(answers)
    skipped = json.loads(answers.read_text()).get("skipped") or []
    for one in skipped:
        note(skipped=one["smiles"], why=one["why"])
    note(
        arm=recording.arm,
        molecules=len(recording.expansions),
        outcomes=recording.outcomes,
        dead_ends=recording.dead_ends,
        failed=len(recording.refused),
        skipped=len(skipped),
        callees=recording.callees,
        recording=str(answers),
    )
    return _described(recording, answers)


@stage("expand-one-port-{commit}-{digest}", checkpoint=True, uses_stack=False, reads=True)
def replayed(upstream: Recording, commit: str, digest: str) -> Recording:
    """Replay exactly that recording through the port, under node.

    No chemistry module and no weights: everything the port would have asked a
    service for is in the request, which is the whole point of the seam. The
    build fetches the first time (`nix/chem` takes rdchiral_cpp from gitlab, and
    a `git+https` input is fetched by the evaluating nix rather than by the
    daemon) and is a cache hit afterwards; nothing in the run itself leaves the
    VM.

    `upstream` is taken as an argument rather than reached for, so the port's
    stage cannot be reused against a recording it was not made from.
    """
    requests = Path(upstream.path).parent / "callees.jsonl"
    if not requests.exists():
        raise Broken(f"no recording for the port to replay at {requests}")
    answers = Path(upstream.path).parent / "port.jsonl"
    run_fetching(
        f"nix run .#expand-one-run -- {requests} {answers}",
        what="replaying the recording through the port",
    )
    held = expansions.read_upstream(upstream.path)
    recording = expansions.read_port(
        answers, arm="port", options=held.options, callees=held.callees
    )
    for expansion in recording.expansions:
        if expansion.incomplete:
            note(
                incomplete=expansion.smiles,
                missing=", ".join(expansion.incomplete[:8]),
                why="the recording did not cover what the port asked for: a hole in the "
                "input, not a difference between implementations",
            )
        if expansion.refused is not None:
            note(refused=expansion.smiles, why=expansion.refused)
    note(
        arm=recording.arm,
        molecules=len(recording.expansions),
        outcomes=recording.outcomes,
        dead_ends=recording.dead_ends,
        refused=len(recording.refused),
        incomplete=len(recording.incomplete),
        recording=str(answers),
    )
    return _described(recording, answers)


@stage(
    "expand-one-catalogue-{key}", checkpoint=True, uses_stack=False, reads=True, code=(buyables,)
)
def catalogue(start: Seeded, key: str, files: tuple[tuple[str, str], ...]) -> str:
    """The catalogue the live arm prices from: the slim Parquet a page fetches.

    Built from the files Mongo was seeded from, by the conversion
    `pricer_matches` holds against the collection row for row
    (`buyables.collapse`, upsert on `_id` in load order). That experiment is
    where the conversion is judged; this stage only needs its output, and
    writes it beside the run's recordings for the reason `catalogue_path`
    gives.
    """
    root = data_root()
    ordered = [(name, root / name) for name, _ in files]
    if not ordered:
        raise Broken(
            "the profile named no buyables files, so the live arm would price everything at "
            f"zero while upstream reads a seeded catalogue: use a priced profile "
            f"({', '.join(sorted(datasets.PROFILES))})"
        )
    rows, census = buyables.collapse(ordered)
    slim = buyables.write(rows, catalogue_path(key, "buyables-slim"), columns=buyables.ANSWER)
    note(catalogue=str(slim), rows=census.rows, megabytes=f"{slim.stat().st_size / 1e6:.2f}")
    return str(slim)


@stage("expand-one-live-{commit}-{digest}", checkpoint=True, uses_stack=False, reads=True)
def lived(
    upstream: Recording,
    commit: str,
    digest: str,
    model: str,
    molecules: tuple[str, ...],
    parquet: str,
) -> Recording:
    """Expand the corpus with the port's own services, nothing recorded.

    `nix run .#live-expand-run` is the tab's runtime under node: the
    Emscripten chemistry module, the template model under ONNX Runtime Web's
    CPU-WASM build, the filter and scorer crates, DuckDB-WASM over `parquet`.
    It writes the two files upstream's recorder writes, in the same shapes.

    `upstream` is taken for its directory and so that this arm is not reused
    beside a reference it was not run next to; none of its answers reach the
    runner.
    """
    if not Path(parquet).exists():
        raise Broken(f"no catalogue for the live arm to price from at {parquet}")
    out = Path(upstream.path).parent
    answers, callees = out / "live.jsonl", out / "live.callees.jsonl"
    listing = _listing(molecules, commit)
    said = run_fetching(
        f"nix run .#live-expand-run -- {parquet} {listing} {answers} {callees} {model}",
        what="expanding the corpus with the port's own services",
    )
    for line in (said or "").splitlines():
        if line.startswith("live:"):
            note(runner=line)
    held = expansions.read_upstream(upstream.path)
    recording = expansions.read_port(answers, arm="live", options=held.options, callees="live")
    for expansion in recording.expansions:
        if expansion.refused is not None:
            note(refused=expansion.smiles, why=expansion.refused)
    note(
        arm=recording.arm,
        molecules=len(recording.expansions),
        outcomes=recording.outcomes,
        dead_ends=recording.dead_ends,
        refused=len(recording.refused),
        recording=str(answers),
    )
    return _described(recording, answers)


def _live_has_teeth(held: expansions.Recording, callees: live.Callees) -> dict[str, str]:
    """Would the live comparison notice? Asked of the real recording.

    Upstream against itself must confirm wherever it can decide, and against a
    copy with one kept reaction's plausibility moved below the threshold must
    refute. Cheap, and it is over the data the claims are about to be made on
    rather than over a fixture that might be easier.
    """
    same = live.judge(held, held.model_copy(update={"arm": "copy"}), callees, callees)
    threshold = held.options.filter_threshold
    doctored = json.loads(json.dumps(callees))
    moved = None
    for smiles, recording in doctored.items():
        for reaction, score in recording["plausibility"].items():
            if score >= threshold:
                recording["plausibility"][reaction] = threshold / 2
                moved = f"{smiles}: {reaction}"
                break
        if moved:
            break
    broken = live.judge(held, held.model_copy(update={"arm": "doctored"}), callees, doctored)
    plaus = next(j.verdict for j in broken.judgements if j.lens == "plausibility")
    if same.verdict == "refuted" or (moved and plaus != "refuted"):
        raise Broken(
            f"the live comparison has no teeth: upstream against itself is {same.verdict}, and "
            f"against a copy with {moved} pushed under the threshold `plausibility` is {plaus}"
        )
    return {
        "against_itself": same.verdict,
        "doctored_plausibility": plaus,
        "moved": moved or "none",
    }


# -- the experiment -----------------------------------------------------------


@experiment()
def expand_one_matches(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Expand one corpus with both implementations, over one recording, and judge."""
    commit = stack.pushed_commit(REPO)
    molecules = _corpus(REPO / p.corpus)
    digest = _digest(molecules)
    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    x.note(
        commit=commit,
        corpus=p.corpus,
        molecules=len(molecules),
        corpus_digest=digest,
        model=p.model,
        profile=p.profile,
        modules=", ".join(modules),
        arch=arch(),
    )

    checked = comparison_works(commit)

    deployed: Deployed = upstream_up(stack.stack_key(REPO, list(modules)), modules)
    names = [d.name for d in datasets.wanted(None, p.profile)]
    found = present(names)
    key = seed_key(found)
    x.note(seed_key=key, profile=p.profile)
    ready = seeded(deployed, key, p.profile, tuple(found))
    x.note(documents=ready.documents, collections=json.dumps(ready.collections))

    upstream = recorded(ready, commit, digest, p.model, molecules)
    ported = replayed(upstream, commit, digest)

    held = expansions.read_upstream(upstream.path)
    # The port's inputs come from upstream's recording rather than from the
    # port's own file: the answers do not echo what was asked, and an arm that
    # cannot say would make `inputs_differ` vacuous exactly when it matters.
    replayed_port = expansions.read_port(
        ported.path, arm="port", options=held.options, callees=held.callees
    )
    judged = compare.judge_expansions(held, replayed_port, tolerance=p.tolerance)
    for claim in judged.judgements:
        x.note(claim=f"{claim.verdict}: {claim.prediction} - {claim.why}")

    # -- the port with nothing recorded -----------------------------------------
    files = tuple(
        (name, d)
        for name, d in found
        if f"{datasets.BY_NAME[name].database}.{datasets.BY_NAME[name].collection}"
        == pricer.COLLECTION
    )
    parquet = catalogue(ready, key, files)
    alive = lived(upstream, commit, digest, p.model, molecules, parquet)
    here = Path(upstream.path).parent
    upstream_callees = live.read_callees(here / "callees.jsonl")
    live_callees = live.read_callees(here / "live.callees.jsonl")
    teeth = _live_has_teeth(held, upstream_callees)
    live_recording = expansions.read_port(
        alive.path, arm="live", options=held.options, callees="live"
    )
    composed = live.judge(held, live_recording, upstream_callees, live_callees)
    for claim in composed.judgements:
        x.note(live_claim=f"{claim.verdict}: {claim.prediction} - {claim.why}")
    x.note(
        live_same_order=composed.expansion.get("same_order"),
        live_reordered=composed.expansion.get("reordered"),
        live_widest_gap=composed.expansion.get("widest_score_gap_reordered"),
    )

    report = compare.summarise([judged])
    return x.report(
        commit=commit,
        arch=arch(),
        corpus=p.corpus,
        corpus_digest=digest,
        model=p.model,
        comparison_checked=checked,
        arms={arm.arm: arm.model_dump() for arm in (upstream, ported, alive)},
        live={"teeth": teeth, **composed.as_json()},
        **report,
    )
