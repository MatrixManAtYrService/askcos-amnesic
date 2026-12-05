"""Does upstream's Retro* planner give the same tree as the port?

The other planner. `tree_search_matches.py` compares MCTS; this compares
`tree_search_retro_star`, over the same table, with the same lenses and the
same refusals — because the two answer in the same shape and
`askcos_verify.trees` reads both.

**Why both planners are worth comparing, rather than one standing in for the
other.** They share their path enumeration (`utils.py`, byte-identical
between the two repos) and nothing else. MCTS walks down from the target by
upper confidence bound; Retro\\* keeps a cost per node and always expands the
cheapest unexpanded chemical anywhere in the tree. And structurally:

- **every occurrence of a chemical is its own node here.** MCTS keys a node on
  the SMILES, so a chemical reached by two reactions is one node; Retro\\*
  suffixes repeats `_1`, `_2` … and collapses them back only when the routes
  are read off. So this planner asks the expander about the same molecule more
  than once, and the `asked` lens sees it.
- **the value function is an input to every cost.** `use_value_network` is
  `False` by default, so the function is `number_of_rings` — and a ring count
  initialises a chemical's reaction number, which is part of its parent
  reaction's, which decides what gets expanded next.

That second point is why this flow has a recording stage the MCTS flow does
not need. `Vm` is not in upstream's `PATH_KEY_DICT`, so the ring counts are
the one input to this planner that cannot be read back out of what it
answered: `nix/golden/record_rings.py` asks the planner's own module, in
upstream's own environment, and the port replays the answer.

The stages, cheapest first:

1. `comparison_works` — in this process, no VM work: a recorded tree against
   itself must confirm, and against a copy with one edge moved must refute.
2. `upstream_up` — mongo, the gateway, and `retro_star` rather than `mcts`,
   with the gateway pointed at the table.
3. `recorded_rings` — upstream's own `number_of_rings` and
   `canonicalize_smiles` for everything the table mentions.
4. `searched` — one search, recorded; then the port replaying it.

The bound is the iteration count, checked and not assumed, as in the MCTS
flow: `expansion_time` is set far past what the table can take, every
recording says which bound stopped it, and a run the clock ended is reported
undecided rather than compared.
"""

from __future__ import annotations

import dataclasses
import json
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
    upstream_up,
    wait_until_up,
    work_path,
)

# The same fixed port as the MCTS flow's, and for the same reason: it goes into
# the deployment the gateway was started from, so an ephemeral one would make
# every run a new stage.
EXPANDER_PORT = 9399


@dataclasses.dataclass
class Params:
    """What the run was submitted with (`--param name=value`)."""

    target: str = "CC(=O)Oc1ccccc1C(=O)O"  # aspirin, the table's own target
    modules: str = "mongo,gateway,retro_star"
    model: str = "bkms_metabolic"
    max_iterations: int = 25
    expansion_time: int = 1800
    max_depth: int = 4
    max_branching: int = 25
    profile: str = "bkms"
    buyables: str = ""
    tolerance: float = trees.SCORE_TOLERANCE


class Searched(BaseModel):
    arm: str
    path: str
    request: str = ""
    iterations: int
    bound: str
    chemicals: int
    reactions: int
    paths: int
    expansions: int
    priced: int
    terminated_by: str


class Rings(BaseModel):
    """What upstream's own RDKit answered for the table's molecules."""

    path: str
    counted: int
    canonical: int
    unreadable: int


def _named_buyables(p: Params) -> list[str]:
    """The `custom_buyables` the parameters ask for, with the combination that
    cannot mean what it says refused.

    `is_terminal`'s `buyable()` is `bool(ppg) or smiles in custom_buyables` —
    the same `or` in both planners — so naming the table's leaves while a
    priced catalogue is seeded does not deepen the search. The MCTS flow
    learned that in run 35.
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
    """Upstream's `RetroStarInput` for one search.

    `use_value_network` is left at upstream's default of false, which makes
    `number_of_rings` the value function. Switching it on would need the
    `value_network` module up — its own component, its own weights — and the
    port refuses the option rather than standing something in for it.
    """
    options = _options(p)
    return {
        "smiles": p.target,
        "expand_one_options": {
            "retro_backend_options": [
                {"retro_backend": "template_relevance", "retro_model_name": p.model}
            ],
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
            "custom_buyables": options.custom_buyables,
            "use_value_network": False,
        },
        "enumerate_paths_options": {"path_format": "json", "json_format": "nodelink"},
    }


# -- stages -------------------------------------------------------------------


@stage("retro-star-comparison-works-{commit}", uses_stack=False, reads=True)
def comparison_works(commit: str) -> dict[str, str]:
    """Ask the harness whether an implementation is equivalent to itself.

    The same three questions the MCTS flow asks, over the same two recorded
    trees, because what is being checked is the *comparison* and not either
    planner: an implementation against itself must confirm, a copy with one
    edge moved must refute, and an implementation asked for another target
    must refuse rather than answer.

    Those fixtures are MCTS's recordings. That is deliberate and not a
    shortcut — a `trees.Recording` carries no planner — and it keeps this
    stage honest about what it tests, which is the lenses and the refusals.
    """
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


@stage("retro-star-rings-{commit}-{digest}", checkpoint=True, uses_stack=True, reads=True)
def recorded_rings(
    start: Seeded, commit: str, digest: str, molecules: tuple[str, ...]
) -> Rings:
    """Upstream's own `number_of_rings` and `canonicalize_smiles`, recorded.

    `molecules` rather than a path, so the content is in the stage's
    fingerprint (run 42's rule). `start` is the seeded handoff because the
    stack has to be standing for the module's working tree to be prepared,
    not because this asks the gateway anything — it asks the planner's own
    module, in the planner's own environment, and nothing it does touches the
    network.
    """
    wait_until_up(start.modules)
    out = work_path(f"retro-star-{arch()}", f"rings-{digest}", commit).with_suffix(".rings.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    listing = out.with_suffix(".molecules.txt")
    listing.write_text("\n".join(molecules) + "\n")

    import subprocess

    script = REPO / "nix/golden/record_rings.py"
    gateway = f"http://127.0.0.1:{start.ports.get('gateway', 9100)}"
    run = subprocess.run(  # noqa: S603 (a nix app, with paths we built)
        [
            "nix",
            "run",
            f"{REPO}#upstream-python-retro_star",
            "--",
            str(script),
            gateway,
            str(listing),
            str(out),
        ],
        capture_output=True,
        text=True,
        timeout=1800,
        check=False,
        cwd=REPO,
    )
    if run.returncode != 0:
        raise Broken(f"recording the ring counts failed ({run.returncode}): {run.stderr[-1200:]}")
    recorded = json.loads(out.read_text())
    if recorded["unreadable"]:
        # Not fatal for the recording, but it decides what the port must do:
        # this planner raises on an unreadable SMILES rather than skipping it.
        note(unreadable=", ".join(recorded["unreadable"]))
    note(
        rings=len(recorded["rings"]),
        canonical=len(recorded["canonical"]),
        recording=str(out),
        module=recorded.get("module"),
    )
    return Rings(
        path=str(out),
        counted=len(recorded["rings"]),
        canonical=len(recorded["canonical"]),
        unreadable=len(recorded["unreadable"]),
    )


@stage("retro-star-searched-{arm}-{commit}", uses_stack=False, reads=True)
def searched(start: Seeded, rings: Rings, commit: str, arm: str, p: Params) -> Searched:
    """Run one search against the standing stack and record the tree.

    Also writes the port's request, because this is the only place that holds
    every half of it: upstream's own answer (the prices, the history counts),
    the table's own answers (the expansions), and the recorded ring counts and
    canonical forms.
    """
    wait_until_up(start.modules)
    out = work_path(
        f"retro-star-{arch()}", f"{arm}-{_target_tag(p.target)}", commit
    ).with_suffix(".tree.json")
    with expander.FixedExpander(port=EXPANDER_PORT) as fake:
        note(expander=fake.url, table=len(expander.TABLE))
        response = _ask_retro_star(start.ports.get("gateway", 9100), _request(p))
        calls = fake.calls
        asked = [call.smiles for call in calls]
    if not asked:
        raise Broken(
            "the search never asked the expander: either the gateway answered from its "
            "cache (utils/cache.py) or it never reached the expander at all. Either way "
            "this recording is not evidence about the planner."
        )
    recording = trees.from_response(
        response, arm=arm, target=p.target, options=_options(p), expansions=asked
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(recording.model_dump_json(indent=2))

    counted = json.loads(Path(rings.path).read_text())
    prices, history = searches.prices_and_history(response)
    request = searches.retro_star_request_from(
        recording,
        calls,
        node_prices=prices,
        node_history=history,
        canonical=counted["canonical"],
        rings=counted["rings"],
    )
    request_path = out.with_suffix(".port-request.json")
    request_path.write_text(json.dumps(request, indent=1))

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
        request=str(request_path),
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


@stage("retro-star-replayed-{arm}-{commit}", uses_stack=False, reads=True)
def replayed(upstream: Searched, commit: str, arm: str, p: Params) -> Searched:
    """Replay one recorded search through the port, and record its tree.

    No stack: every answer the planner would have asked a service for is in
    the request, ring counts included.
    """
    request = json.loads(Path(upstream.request).read_text())
    out = work_path(
        f"retro-star-{arch()}", f"{arm}-{_target_tag(p.target)}", commit
    ).with_suffix(".tree.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    port = searches.Ported(
        request=request,
        work=out.parent,
        repo=REPO,
        name=arm,
        label=f"{arm}-{_target_tag(p.target)}",
        runner="retro-star-run",
    )
    note(arm=arm, replaying=upstream.request, runner="retro-star-run")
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


def _ask_retro_star(port: int, body: dict[str, object], timeout: float = 3600) -> dict:
    """One synchronous Retro* search through the gateway."""
    url = f"http://127.0.0.1:{port}/api/tree-search/retro-star/call-sync-without-token"
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (loopback)
            answered = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        raise Broken(f"the gateway refused the search: {exc.code} {exc.read()[:800]!r}") from exc
    if answered.get("status_code") not in (None, 200):
        raise Broken(f"upstream's planner failed: {json.dumps(answered)[:800]}")
    result = answered.get("result") or {}
    if not result.get("uds"):
        raise Broken(f"no tree in the answer: {json.dumps(answered)[:800]}")
    return result


def _target_tag(target: str) -> str:
    import hashlib

    return hashlib.sha256(target.encode()).hexdigest()[:8]


def _digest(molecules: tuple[str, ...]) -> str:
    import hashlib

    return hashlib.sha256("\n".join(molecules).encode()).hexdigest()[:8]


# -- the experiment -----------------------------------------------------------


@experiment()
def retro_star_matches(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Record upstream's Retro* search, then the port replaying it."""
    commit = stack.pushed_commit(REPO)
    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    molecules = searches.molecules_of(expander.TABLE, p.target)
    digest = _digest(molecules)
    x.note(
        commit=commit,
        target=p.target,
        model=p.model,
        profile=p.profile,
        modules=", ".join(modules),
        max_iterations=p.max_iterations,
        molecules=len(molecules),
        molecules_digest=digest,
        arch=arch(),
    )

    checked = comparison_works(commit)

    expander_url = f"http://127.0.0.1:{EXPANDER_PORT}{expander.PATH}"
    deployed = upstream_up(
        stack.stack_key(REPO, list(modules), expander_url), modules, expander_url
    )

    names = [d.name for d in datasets.wanted(None, p.profile)]
    found = present(names)
    key = seed_key(found)
    x.note(seed_key=key, profile=p.profile)
    ready = seeded(deployed, key, p.profile, tuple(found))
    x.note(buyables=ready.collections.get("askcos.buyables"), documents=ready.documents)

    rings = recorded_rings(ready, commit, digest, molecules)
    x.note(rings=rings.counted, canonical=rings.canonical, unreadable=rings.unreadable)

    upstream = searched(ready, rings, commit, "upstream", p)
    port = replayed(upstream, commit, "port", p)

    comparison = compare.judge_trees(
        trees.read(upstream.path), trees.read(port.path), tolerance=p.tolerance
    )
    summary = compare.summarise([comparison])
    for claim in summary["claims"]:
        x.note(claim=claim)

    return x.report(
        commit=commit,
        target=p.target,
        arch=arch(),
        comparison_checked=checked,
        expander=expander_url,
        molecules=len(molecules),
        molecules_digest=digest,
        rings=rings.model_dump(),
        arms={"upstream": upstream.model_dump(), "port": port.model_dump()},
        **summary,
    )
