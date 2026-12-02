"""Does upstream's tree search give the same tree twice, and will it give the same one as the port?

Increment 5 of FERMENT.md. The comparison this builds toward is the port's
tree search against upstream's; the port has no tree search yet (PLAN.md phase
5), so what runs today is the upstream arm twice, the claim that it is
reproducible at all, and a third arm that answers a question the port is not
needed for. That is not a placeholder: a search that does not agree with
itself cannot be compared to anything, and finding that out is the cheapest
possible way to learn that the whole comparison needs a different design.

**The third arm measures amplification.** A tree search feeds each
expansion's scores back into what it explores next, so a difference far below
any tolerance can reorder two expansions and send the trees structurally
apart. Whether that happens at *our* error budget is phase 5's open risk, and
upstream can answer it alone: run it again with the table's scores moved by
exactly the difference the ports have been measured to have
(`expander.Jitter`). The reproducibility claim must confirm; the amplification
claim is allowed to refute and still be the run's result, because there it is
the measurement rather than a fault.

MCTS is deterministic, which is what makes this meaningful. `import random`
appears in `mcts_controller.py` and its only use is commented out, there is no
sampling in selection, and the bound here is `max_iterations` rather than the
30-second wall clock upstream defaults to. So the same answers give the same
tree bitwise, and any difference the third arm shows is the perturbation's.

**The expander is a table, not a model** (`askcos_verify.expander`). Upstream's
MCTS asks the gateway for one-step expansions, and the gateway asks whatever
`tree_search_expand_one`'s `custom_prediction_url` names; the config overlay in
`nix/upstream/modules.nix` reads that from `EXPAND_ONE_URL`. So the fake is one
endpoint at the edge, and the search, its selection, its termination and its
path enumeration are upstream's own code in upstream's own environment. Two
reasons it is wanted, both about meaning rather than speed: a difference
between two searches driven by a real model could be the model's, and the real
expander is a conda environment, a JVM and the weights — the part that would
not fit beside another project's VMs on this box.

**The bound is the iteration count, and that is checked, not assumed.** MCTS
runs `while elapsed < expansion_time and not done`, so wall-clock time is a
hard outer bound. `expansion_time` is set far past what the table can take and
every recording says which bound stopped it; a run the clock ended is reported
undecided rather than compared (`askcos_verify.compare.judge_trees`).

The stages, cheapest first:

1. `comparison_works` — in this process, no VM work: a recorded tree against
   itself must confirm, and against a copy with one edge moved must refute.
2. `upstream_up` — mongo, the gateway and mcts, with the gateway pointed at
   the table. Not `template_relevance` and not `expand_one`: the table is
   standing in for both, which is why this arm costs a fraction of
   `templ_rel_matches`'s.
3. `searched` — one search, recorded. Twice, the second after the gateway has
   been restarted, because the gateway memoizes expand-one answers
   (`utils/cache.py`): without the restart the second run would be a replay of
   the first from Mongo, and "it agreed with itself" would be a claim about
   the cache.
"""

from __future__ import annotations

import dataclasses
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

from ferment.flow import FlowExperiment, experiment, note, stage
from pydantic import BaseModel

from askcos_verify import compare, datasets, expander, implementations, searches, stack, trees
from askcos_verify.stages import (
    REPO,
    Broken,
    Seeded,
    arch,
    present,
    seed_key,
    seeded,
    server,
    upstream_up,
    wait_until_up,
    work_path,
)

# A port of the fermenter's own choosing, fixed rather than picked at random:
# it goes into the deployment the gateway was started from, and so into the
# fingerprint of the stage that started it. An ephemeral port would make every
# run a new stage and never reuse a checkpoint.
EXPANDER_PORT = 9399


@dataclasses.dataclass
class Params:
    """What the run was submitted with (`--param name=value`)."""

    target: str = "CC(=O)Oc1ccccc1C(=O)O"  # aspirin, the table's own target
    modules: str = "mongo,gateway,mcts"
    # The gateway checks the one-step model's name against what this working
    # set serves (`available_model_names`), before it forwards anything. The
    # table ignores the name, but a request that fails that check never
    # reaches the table: MCTS's own default is `reaxys`, which this stack does
    # not serve, and what comes back is a tree with one node and no error.
    model: str = "bkms_metabolic"
    max_iterations: int = 25
    # Far past what the table can take: the point is that the iteration bound
    # is what stops the search. If the clock ever wins here, the recording
    # says so and the comparison refuses to judge it.
    expansion_time: int = 1800
    max_depth: int = 4
    max_branching: int = 25
    # Which seed data the search terminates against. With Mongo seeded, the
    # pricer answers "is this purchasable" the way it would for a user, and
    # the search stops where a real one would.
    profile: str = "bkms"
    # Buyability, supplied as an explicit input instead of from the catalogue.
    #
    # Both are real inputs and the recording says which one it used
    # (`terminated_by`). The difference is what each is good for. The
    # catalogue is the input a user has, and it ends this table's search after
    # one expansion, because aspirin's precursors are all purchasable; a list
    # is small enough to sit inside the recording, so it can be handed to two
    # implementations character for character, and it chooses the depth of the
    # tree rather than discovering it. A deeper tree exercises more of the
    # search — selection, the branch that rejoins, the dead end — which is the
    # whole point of comparing implementations, so the deep case names the
    # table's leaves here and lets the search run down to them:
    #
    #     --param buyables=leaves
    #
    # `leaves` means the table's own leaves, computed by
    # `expander.leaves()`. Naming them by hand is what made run 26 enumerate
    # nothing: three of the five, so the routes through the other two ended at
    # dead ends and the `routes` claim compared two empty lists. A list of
    # SMILES is still accepted, for a deliberately partial one.
    buyables: str = ""
    tolerance: float = trees.SCORE_TOLERANCE
    # How far to nudge the table's scores for the third arm, and so what
    # question that arm answers: *at the error budget the ports actually have,
    # does this search still find the same routes?* The defaults are the
    # measured worst differences, not guesses -- see `expander.Jitter`.
    #
    # Zero both and the perturbed arm becomes a third unperturbed one, which
    # is a way to check that the arm's machinery adds nothing by itself.
    jitter_model_score: float = 1e-4
    jitter_plausibility: float = 3.9e-6


class Searched(BaseModel):
    arm: str
    path: str
    #: Where the port's request was written, for the arm that replays this
    #: search. Empty for an arm that is itself the port.
    request: str = ""
    iterations: int
    bound: str
    chemicals: int
    reactions: int
    paths: int
    expansions: int
    # How many leaves the pricer priced: the catalogue's fingerprint on this
    # search. See `trees.Recording.priced`.
    priced: int
    # Which input decided where the search stopped, so a reader never has to
    # guess why one recording is deeper than another.
    terminated_by: str


def _named_buyables(p: Params) -> list[str]:
    """The `custom_buyables` the parameters ask for, with the one combination
    that cannot mean what it says refused.

    `is_terminal`'s `buyable()` is `bool(ppg) or smiles in custom_buyables`:
    an **or**, so a list is additive and cannot stop a seeded catalogue from
    terminating anything. Naming the table's leaves while `bkms` is seeded
    therefore does not deepen the search — it leaves it exactly as the
    catalogue would have it, and run 35 spent fifteen minutes confirming two
    one-expansion searches and a perturbed third that had nothing to reorder.
    The combination is a contradiction in the request rather than a surprise
    in the result, so it belongs here, before the stack is built.
    """
    asked = p.buyables.strip()
    if not asked:
        return []
    priced = [name for name in datasets.PROFILES.get(p.profile, ()) if "buyables/" in name]
    if priced:
        raise Broken(
            f"buyables={asked!r} with profile={p.profile!r} cannot deepen the search: "
            f"upstream's `is_terminal` reads `bool(ppg) or smiles in custom_buyables`, "
            f"so the {len(priced)} seeded catalogue(s) terminate the precursors anyway. "
            f"Use `--param profile=bkms_unpriced` for the deep case, or drop "
            f"`buyables` to compare over the catalogue."
        )
    if asked == "leaves":
        return list(expander.leaves())
    return [s.strip() for s in asked.split(",") if s.strip()]


def _options(p: Params) -> trees.Options:
    return trees.Options(
        max_iterations=p.max_iterations,
        expansion_time=p.expansion_time,
        max_depth=p.max_depth,
        max_branching=p.max_branching,
        custom_buyables=_named_buyables(p),
    )


def _request(p: Params) -> dict[str, object]:
    """Upstream's `MCTSInput` for one search.

    `custom_buyables` is how a chemical becomes terminal when nothing is
    seeded: the pricer looks in Mongo, and an empty Mongo makes every leaf a
    dead end, so termination has to come from the request. It is empty now,
    and deliberately — the flow starts from `Seeded`, the pricer finds
    upstream's own catalogues, and what stops the search is a price. `buyable_logic`
    stays `"and"`, which is upstream's default: price is the only criterion
    switched on, the rest (`max_ppg`, scscore, chemical popularity) being
    `"none"` unless asked for.
    """
    options = _options(p)
    return {
        "smiles": p.target,
        "expand_one_options": {
            "retro_backend_options": [
                {"retro_backend": "template_relevance", "retro_model_name": p.model}
            ],
            # The table ignores filtering and atom mapping; saying so keeps the
            # gateway from needing fast_filter or rxnmapper to be up.
            "use_fast_filter": False,
            "cluster_precursors": False,
            "return_reacting_atoms": False,
            "retro_rerank_backend": None,
        },
        "build_tree_options": {
            "expansion_time": options.expansion_time,
            "max_iterations": options.max_iterations,
            "max_depth": options.max_depth,
            "max_branching": options.max_branching,
            "buyable_logic": "and",
            "custom_buyables": options.custom_buyables,
        },
        "enumerate_paths_options": {"path_format": "json", "json_format": "nodelink"},
    }


# -- stages -------------------------------------------------------------------


@stage("tree-comparison-works-{commit}", uses_stack=False, reads=True)
def comparison_works(commit: str) -> dict[str, str]:
    """Ask the harness whether an implementation is equivalent to itself.

    Structurally the comparison this flow is for — two arms, one interface,
    the same lenses, the same refusals — with an answer known in advance. A
    `no` cannot be a difference between implementations, so it is a bug in the
    harness, which is where every fault found so far has been.

    Three questions, in order, each the control for the next:

    1. **an implementation against itself** must confirm. Two `Replay`s over
       one recording, each rebuilding its answer from JSON, so no object is
       shared and no lens can agree because it was shown the same thing twice.
    2. **the same machinery must be able to refuse**: a copy with one edge
       moved must refute. Without this, a comparison that confirmed everything
       would pass step 1.
    3. **an implementation must refuse a question it cannot answer**: asked for
       another target, `Replay` raises rather than answering, because a mock
       that answers anything hides the mistake of comparing two arms that were
       asked different things.

    The fixture is a real recording from this flow rather than a hand-made
    one, so a change that stops the comparison reading what the box actually
    produces fails here, in milliseconds, before a stack comes up. The same
    suite runs locally, with more perturbations, in
    `verify/tests/test_implementations.py`.
    """
    # Both recorded trees, because they exercise different fields. The deep
    # one has four routes and no prices (buyability came from the list); the
    # shallow one has prices from the catalogues and no list. Checking only
    # one would leave half the `explored` lens unexercised here, which is the
    # mistake this stage exists to catch.
    checked = {}
    for name in ("tree_fixed_expander.json", "tree_priced.json"):
        fixture = REPO / "verify/golden" / name
        if not fixture.exists():
            raise Broken(f"no recorded tree at {fixture} to check the comparison against")
        held = implementations.Replay.from_file(fixture, "fixture")
        target, options = held.recording.target, held.recording.options

        same = compare.judge_trees(
            held.search(target, options),
            implementations.Replay(held.recording, "fixture-again").search(target, options),
        )
        if same.verdict != "confirmed":
            raise Broken(f"{name}: an implementation is not equivalent to itself: {same.verdict}")

        moved = implementations.perturbed(held.recording)
        refuted = compare.judge_trees(held.search(target, options), moved.search(target, options))
        if refuted.verdict != "refuted":
            raise Broken(f"{name}: the comparison does not refute a moved edge: {refuted.verdict}")

        try:
            held.search("CCO", options)
        except implementations.Mismatch:
            pass
        else:
            raise Broken(f"{name}: an implementation answered a question it was not made for")

        checked[name] = f"{same.verdict}, then {refuted.verdict}, and refuses the wrong question"
        note(fixture=name, self_equivalent=same.verdict, refutes=refuted.verdict)
    return checked


@stage("tree-searched-{arm}-{commit}", uses_stack=False, reads=True)
def searched(
    start: Seeded,
    commit: str,
    arm: str,
    p: Params,
    jitter: expander.Jitter | None = None,
) -> Searched:
    """Run one search against the standing stack and record the tree.

    `start` is the *seeded* handoff, not the deployed one: restoring it brings
    back the volume with upstream's buyables in Mongo, so the search
    terminates on real purchasability. Taking `Deployed` here would roll the
    volume back past the seed — which is exactly how `export_refdata` came to
    export nothing and report success (FERMENT.md). The expander runs in this process — it is a
    table and a socket, nothing worth a process of its own — and what it was
    asked goes into the recording, because that is the only evidence the search
    did its own work rather than reading the gateway's cache.
    """
    wait_until_up(start.modules)
    out = work_path(f"tree-{arch()}", f"{arm}-{_target_tag(p.target)}", commit).with_suffix(".tree.json")
    with expander.FixedExpander(port=EXPANDER_PORT, jitter=jitter) as fake:
        note(
            expander=fake.url,
            table=len(expander.TABLE),
            jitter="none" if jitter is None else f"score={jitter.model_score} filter={jitter.plausibility}",
        )
        response = _ask_mcts(start.ports.get("gateway", 9100), _request(p))
        calls = fake.calls
        asked = [call.smiles for call in calls]
    if not asked:
        raise Broken(
            "the search never asked the expander: either the gateway answered from its "
            "cache (utils/cache.py) or it never reached the expander at all. Either way "
            "this recording is not evidence about the search."
        )
    recording = trees.from_response(
        response, arm=arm, target=p.target, options=_options(p), expansions=asked
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(recording.model_dump_json(indent=2))

    # The port's request, built here because this is the only place that holds
    # both halves of it: upstream's own answer (every price, every history)
    # and the table's own answers (every expansion, jitter included). See
    # `askcos_verify.searches` for why there is no recorder inside upstream's
    # process for this component.
    prices, history = searches.prices_and_history(response)
    request = searches.request_from(
        recording, calls, node_prices=prices, node_history=history
    )
    request_path = out.with_suffix(".port-request.json")
    request_path.write_text(json.dumps(request, indent=1))
    note(
        request=str(request_path),
        expansions_recorded=len(request["recording"]["expansions"]),
        priced=len(request["recording"]["price"]),
    )
    note(
        arm=arm,
        iterations=recording.stats.iterations,
        bound=recording.bound,
        chemicals=recording.stats.chemicals,
        reactions=recording.stats.reactions,
        paths=recording.stats.paths,
        expansions=len(asked),
        priced=recording.priced,
        terminated_by=recording.terminated_by,
        recording=str(out),
    )
    return Searched(
        arm=arm,
        path=str(out),
        request=str(request_path),
        iterations=recording.stats.iterations,
        bound=recording.bound,
        chemicals=recording.stats.chemicals,
        reactions=recording.stats.reactions,
        paths=recording.stats.paths,
        expansions=len(asked),
        priced=recording.priced,
        terminated_by=recording.terminated_by,
    )


@stage("tree-port-replays-golden-{commit}", uses_stack=False, reads=True)
def port_replays_the_golden_tree(commit: str, p: Params) -> dict[str, str]:
    """Replay two recorded upstream trees through the port, before anything is built.

    The strongest cheap check in this flow, and the one that earns its place
    by what it costs: both files under `verify/golden/` are trees **upstream
    itself produced** from this table, and the port is handed the answers
    upstream was given and asked for the same tree. It needs no stack, no
    Mongo and no gateway — every answer is in the request — so it runs in
    seconds, and a port that explores a different graph is found before twenty
    minutes of recording rather than after.

    Both, because they exercise different fields, which is the same reason
    `comparison_works` reads both: the deep one has four routes and no prices
    (buyability came from a list), and the shallow one has prices from
    upstream's catalogues and no list. Checking only the first would leave
    half of `explored` — the price — unexercised here, which is precisely what
    this stage exists to catch early.

    It is not a substitute for the run below. This replays *recorded*
    searches; the flow below records a fresh one and compares that, which is
    what keeps the golden files from quietly becoming the definition of
    correct.
    """
    checked: dict[str, str] = {}
    for name in ("tree_fixed_expander.json", "tree_priced.json"):
        fixture = REPO / "verify/golden" / name
        if not fixture.exists():
            raise Broken(f"no recorded tree at {fixture} to replay through the port")
        held = trees.read(fixture)
        prices = {
            node.smiles: (node.ppg or 0.0) for node in held.nodes if ">>" not in node.smiles
        }
        # The golden recording keeps the price and drops the history, which is
        # what `trees.Node` is for; the history decides nothing under
        # `termination_logic: {"and": ["buyable"]}` and is handed over as zeroes.
        history = {smiles: {"as_reactant": 0, "as_product": 0} for smiles in prices}
        calls = [
            expander.Call(smiles, len(answered), tuple(answered))
            for smiles, answered in ((s, expander.outcomes(s)) for s in held.expansions)
        ]
        request = searches.request_from(
            held, calls, node_prices=prices, node_history=history
        )
        work = work_path(f"tree-{arch()}", f"golden-{_target_tag(held.target)}", commit).parent
        port = searches.Ported(
            request=request, work=work, repo=REPO, name="port", label=f"golden-{name}"
        )
        replayed = port.search(held.target, held.options)
        judged = compare.judge_trees(held, replayed, tolerance=p.tolerance)
        for judgement in judged.judgements:
            note(
                fixture=name,
                golden=f"{judgement.lens}: {judgement.verdict}",
                why=judgement.why,
            )
        if judged.verdict != "confirmed":
            raise Broken(
                f"{name}: the port does not reproduce a tree upstream already produced "
                "from this table: "
                + "; ".join(f"{j.lens}: {j.verdict}" for j in judged.judgements)
            )
        note(fixture=name, terminated_by=held.terminated_by, priced=held.priced)
        checked[name] = ", ".join(
            f"{j.lens}: {j.verdict}" for j in judged.judgements
        )
    return checked


@stage("tree-replayed-{arm}-{commit}", uses_stack=False, reads=True)
def replayed(upstream: Searched, commit: str, arm: str, p: Params) -> Searched:
    """Replay one recorded search through the port, and record its tree.

    No stack: the request holds every answer the search would have asked a
    service for, so this is `nix run .#mcts-run` over a file. It is also why
    this stage can be re-run for free while the recording it reads stays
    checkpointed — the expensive half is upstream's, and the port's half is
    seconds.
    """
    request = json.loads(Path(upstream.request).read_text())
    out = work_path(f"tree-{arch()}", f"{arm}-{_target_tag(p.target)}", commit).with_suffix(
        ".tree.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    port = searches.Ported(
        request=request,
        work=out.parent,
        repo=REPO,
        name=arm,
        label=f"{arm}-{_target_tag(p.target)}",
    )
    note(
        arm=arm,
        replaying=upstream.request,
        expansions_recorded=len(request["recording"]["expansions"]),
    )
    recording = port.search(p.target, _options(p))
    out.write_text(recording.model_dump_json(indent=2))
    note(
        arm=arm,
        iterations=recording.stats.iterations,
        bound=recording.bound,
        chemicals=recording.stats.chemicals,
        reactions=recording.stats.reactions,
        paths=recording.stats.paths,
        expansions=len(recording.expansions),
        priced=recording.priced,
        terminated_by=recording.terminated_by,
        recording=str(out),
    )
    return Searched(
        arm=arm,
        path=str(out),
        iterations=recording.stats.iterations,
        bound=recording.bound,
        chemicals=recording.stats.chemicals,
        reactions=recording.stats.reactions,
        paths=recording.stats.paths,
        expansions=len(recording.expansions),
        priced=recording.priced,
        terminated_by=recording.terminated_by,
    )


def _ask_mcts(port: int, body: dict[str, object], timeout: float = 3600) -> dict:
    """One synchronous tree search through the gateway.

    `call-sync-without-token` rather than `call-sync`: the token route wants
    the OAuth2 dependency, and nothing here has a user.
    """
    url = f"http://127.0.0.1:{port}/api/tree-search/mcts/call-sync-without-token"
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (loopback)
            answered = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        raise Broken(f"the gateway refused the search: {exc.code} {exc.read()[:800]!r}") from exc
    if answered.get("status_code") not in (None, 200):
        raise Broken(f"upstream's search failed: {json.dumps(answered)[:800]}")
    # The gateway wraps the module's answer: `result`, singular.
    result = answered.get("result") or {}
    if not result.get("uds"):
        raise Broken(f"no tree in the answer: {json.dumps(answered)[:800]}")
    return result


def restart_gateway(modules: tuple[str, ...]) -> None:
    """Stop and start the stack, to empty the gateway's expand-one cache.

    The gateway drops its `cache` database when it starts (`utils/cache.py`),
    so a restart is the supported way to ask for an uncached answer. Without
    it the second search would be served the first one's expansions out of
    Mongo and the agreement would be the cache's, not the search's.
    """
    note(restarting="the stack", why="the gateway caches expand-one answers until it restarts")
    server("POST", "/askcos/stack/restart", {}, timeout=1800)
    time.sleep(5)  # let process-compose report the new processes, not the old ones
    wait_until_up(modules)


def _target_tag(target: str) -> str:
    import hashlib

    return hashlib.sha256(target.encode()).hexdigest()[:8]


# -- the experiment -----------------------------------------------------------


@experiment()
def tree_search_matches(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Record upstream's tree search three times: twice alike, once perturbed."""
    commit = stack.pushed_commit(REPO)
    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    x.note(
        commit=commit,
        target=p.target,
        model=p.model,
        profile=p.profile,
        modules=", ".join(modules),
        max_iterations=p.max_iterations,
        arch=arch(),
    )

    checked = comparison_works(commit)
    # Before any VM work: the port against a tree upstream already produced
    # from this table. Seconds, and it fails here rather than after the
    # recording.
    golden = port_replays_the_golden_tree(commit, p)
    for fixture, verdicts in golden.items():
        x.note(port_replays_golden=fixture, verdicts=verdicts)

    expander_url = f"http://127.0.0.1:{EXPANDER_PORT}{expander.PATH}"
    deployed = upstream_up(
        stack.stack_key(REPO, list(modules), expander_url), modules, expander_url
    )

    # The seeded state, so the pricer can answer "is this purchasable" from
    # upstream's own catalogs instead of from a list in this file.
    names = [d.name for d in datasets.wanted(None, p.profile)]
    found = present(names)
    key = seed_key(found)
    x.note(seed_key=key, profile=p.profile)
    ready = seeded(deployed, key, p.profile, tuple(found))
    x.note(buyables=ready.collections.get("askcos.buyables"), documents=ready.documents)

    first = searched(ready, commit, "upstream-a", p)
    restart_gateway(modules)
    second = searched(ready, commit, "upstream-b", p)

    # The third arm: the same upstream, asked the same question, with the
    # table's scores moved by the difference the ports have been *measured* to
    # have. See `expander.Jitter` for why this does not need the port to exist.
    #
    # What it can and cannot say. MCTS's selection is
    # `rxn_score_from_model * est_value / visits + weight * sqrt(...)`, and
    # `rxn_score_from_model` is `average_model_score` -- so the model score is
    # the one number that steers the search, and `plausibility` is stored on
    # the node without entering the arithmetic. This arm therefore measures
    # the retro model's budget faithfully and says nothing about the filter's,
    # whose influence on a tree is membership rather than score: a reaction the
    # filter rejects never reaches MCTS at all. That is why `fast_filter`'s
    # claim is `passes` and not its score.
    jitter = expander.Jitter(
        model_score=p.jitter_model_score,
        plausibility=p.jitter_plausibility,
        salt="perturbed",
    )
    restart_gateway(modules)
    perturbed = searched(ready, commit, "upstream-perturbed", p, jitter)

    comparison = compare.judge_trees(
        trees.read(first.path), trees.read(second.path), tolerance=p.tolerance
    )
    # Judged separately and reported separately: a difference here is not a
    # fault, it is the measurement. The reproducibility claim above must
    # confirm; this one is allowed to refute and still be the run's result.
    amplification = compare.judge_trees(
        trees.read(first.path), trees.read(perturbed.path), tolerance=p.tolerance
    )
    summary = compare.summarise([comparison])
    for claim in summary["claims"]:
        x.note(claim=claim)
    for judgement in amplification.judgements:
        x.note(amplification=f"{judgement.lens}: {judgement.verdict}", why=judgement.why)

    # The port's arm: `modules/mcts` replaying the first arm's recording.
    # Judged against the *first* upstream arm, which is the one whose answers
    # it was handed — comparing it with the second would mean comparing two
    # recordings as well as two implementations.
    port = replayed(first, commit, "port", p)
    ported = compare.judge_trees(
        trees.read(first.path), trees.read(port.path), tolerance=p.tolerance
    )
    port_summary = compare.summarise([ported])
    for claim in port_summary["claims"]:
        x.note(port=claim)

    return x.report(
        commit=commit,
        target=p.target,
        arch=arch(),
        comparison_checked=checked,
        port_replays_golden=golden,
        expander=expander_url,
        arms={
            "upstream-a": first.model_dump(),
            "upstream-b": second.model_dump(),
            "upstream-perturbed": perturbed.model_dump(),
            "port": port.model_dump(),
        },
        port={
            "verdict": port_summary["verdict"],
            "claims": port_summary["claims"],
            "stats": ported.stats,
        },
        amplification={
            "budget": {"model_score": p.jitter_model_score, "plausibility": p.jitter_plausibility},
            "claims": [
                f"{j.lens}: {j.verdict}" for j in amplification.judgements
            ],
            "stats": amplification.stats,
        },
        **summary,
    )
