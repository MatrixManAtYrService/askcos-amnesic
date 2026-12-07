"""Does a search in a browser tab answer what the same search answers under node?

Stage 3 of PLAN.md's assembly. Stage 2 held the port's live search, under
node, to upstream's whole stack. This holds a tab to node, so that stage 2's
result is a result about the tab.

Three arms, all the port, on the same targets and the same catalogue:

**The tab.** Headless chromium loads the runtime page as a visitor gets it.
The page puts upstream's own `MCTSInput` to its dispatcher at
`/api/tree-search/mcts/call-async`, takes a task id and polls
`/api/legacy/celery/task/<id>/` until the task is complete: the conversation
upstream's frontend has with its gateway, with the search running in a
worker. It hands back what it answered and the state file it would save.

**Node.** `live-search-run`, the arm stage 2 compared with upstream.

**The file.** `state-replay` runs every recording in the tab's state file
through the ported crates, with no model, no catalogue and no chemistry
loaded.

Two claims:

- *The state file is a complete answer.* Replayed, every row gives the answer
  the tab said it gave, and the file's digest is the tab's. This is the check
  the plan sets for the stage.
- *The tab is the node arm.* Each search's answer has the same content in
  both.

What it costs in a tab is reported and not judged: the boot, each search,
the heap.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

from ferment.flow import FlowExperiment, experiment, note, stage

from askcos_verify import crossed, datasets, endtoend, fuzz, stack
from askcos_verify.stages import (
    REPO,
    STATE,
    Broken,
    Deployed,
    arch,
    buyables_files,
    catalogue,
    present,
    run_fetching,
    seed_key,
    seeded,
    upstream_up,
)


@dataclasses.dataclass
class Params:
    """What the run was submitted with (`--param name=value`)."""

    targets: str = "corpus/crossed.txt"
    # Upstream's stack is not asked anything here. It is brought up because
    # the catalogue is built from the seed, and the seed is a stage on a stack.
    modules: str = "mongo,gateway,template_relevance,fast_filter,scscore,expand_one,mcts"
    model: str = "bkms_metabolic"
    profile: str = "bkms"
    #: `mcts` or `retro_star`.
    planner: str = "mcts"
    # Stage 2's largest budget, so the two stages' times can be laid side by
    # side.
    budget: int = 30
    #: How long the driver waits for the page to finish every search.
    minutes: int = 600


def _targets(path: Path) -> tuple[str, ...]:
    lines = (line.strip() for line in path.read_text().splitlines())
    return tuple(line for line in lines if line and not line.startswith("#"))


def _work(kind: str, commit: str, planner: str, model: str) -> Path:
    out = STATE / "recordings" / f"tab-search-{arch()}-{kind}-{planner}-{model}-{commit[:12]}"
    out.mkdir(parents=True, exist_ok=True)
    return out


@stage("tab-search-warmed-{commit}", uses_stack=False, reads=True)
def warmed(commit: str) -> str:
    """Build what the later stages run, while a fetch can wait for an attach."""
    builds = " ".join(f".#{app}" for app in ("browser-runtime", "live-search-run", "state-replay"))
    run_fetching(
        f"nix build --no-link {builds}", what="building the page, its driver and the runners"
    )
    return commit


@stage("tab-search-tab-{commit}-{key}-{planner_name}-{model}", uses_stack=False, reads=True)
def in_a_tab(
    warm: str,
    commit: str,
    key: str,
    planner_name: str,
    model: str,
    targets: tuple[str, ...],
    budget: int,
    parquet: str,
    minutes: int,
) -> str:
    """Search every target in headless chromium; the path of what the page said.

    The state file is written beside it, as `<path>.state.json`.
    """
    planner = fuzz.PLANNERS[planner_name]
    options = crossed.default_options(planner)
    work = _work("tab", commit, planner_name, model)
    cases = work / "cases.jsonl"
    cases.write_text(
        "".join(
            json.dumps(
                {
                    "id": str(index),
                    # The page's route segment: `mcts`, `retro-star`.
                    "planner": planner_name.replace("_", "-"),
                    "body": endtoend.gateway_request(
                        target, model, options["build_tree"], options["enumerate_paths"], budget
                    ),
                }
            )
            + "\n"
            for index, target in enumerate(targets)
        )
    )
    out = work / "answers.json"
    said = run_fetching(
        f"nix run .#browser-runtime -- {out} {parquet} {cases} 8097 {minutes}",
        what="searching every target in a headless tab",
    )
    for line in (said or "").splitlines():
        if "page:" in line and ("booted" in line or "digest" in line or "again" in line):
            note(tab=line.split("page:", 1)[1].strip()[:600])
    if not out.exists() or not Path(f"{out}.state.json").exists():
        raise Broken(f"the page left no answers at {out}: see the driver's output above")
    return str(out)


@stage("tab-search-node-{commit}-{key}-{planner_name}-{model}", uses_stack=False, reads=True)
def under_node(
    warm: str,
    commit: str,
    key: str,
    planner_name: str,
    model: str,
    targets: tuple[str, ...],
    budget: int,
    parquet: str,
) -> str:
    """The same searches by `live-search-run`; the directory it wrote."""
    planner = fuzz.PLANNERS[planner_name]
    work = _work("node", commit, planner_name, model)
    cases = work / "live.cases.jsonl"
    asked = crossed.live_cases(planner, list(targets), budget)
    cases.write_text("".join(json.dumps(case) + "\n" for case in asked))
    out = work / "live"
    said = run_fetching(
        f"nix run .#live-search-run -- {parquet} {cases} {out} {model}",
        what="searching every target under node",
    )
    for line in (said or "").splitlines():
        if line.startswith("live:"):
            note(node=line[:600])
    (work / "said.txt").write_text(said or "")
    return str(out)


@stage("tab-search-replayed-{commit}-{key}-{planner_name}-{model}", uses_stack=False, reads=True)
def replayed(
    warm: str, commit: str, key: str, planner_name: str, model: str, tab: str, node: str
) -> str:
    """The tab's state file through the crates alone; the report's path.

    `state-replay` exits 1 when a row does not replay to what was saved. That
    is a finding and not a fault, so its report is read either way.
    """
    work = _work("replay", commit, planner_name, model)
    out = work / "replay.json"
    run_fetching(
        f"nix run .#state-replay -- {tab}.state.json {out} {node}/answers.jsonl || test -s {out}",
        what="replaying the tab's state file with the crates alone",
    )
    return str(out)


def _node_times(said: Path) -> dict[str, dict[str, Any]]:
    """`live: {...}` lines, by case id."""
    found: dict[str, dict[str, Any]] = {}
    for line in said.read_text().splitlines():
        if line.startswith('live: {"id"'):
            one = json.loads(line[len("live: ") :])
            found[one["id"]] = one
    return found


@experiment()
def tab_search_matches(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Search in a tab and under node, and replay the tab's state file."""
    commit = stack.pushed_commit(REPO)
    targets = _targets(REPO / p.targets)
    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    if p.planner not in fuzz.PLANNERS:
        raise Broken(f"no planner called {p.planner}; there are {', '.join(fuzz.PLANNERS)}")
    x.note(
        commit=commit, targets=len(targets), budget=p.budget, planner=p.planner, model=p.model,
        arch=arch(),
    )

    stack_name = stack.stack_key(REPO, list(modules))
    deployed: Deployed = upstream_up(stack_name, modules)
    found = present([d.name for d in datasets.wanted(None, p.profile)])
    key = seed_key(found)
    ready = seeded(deployed, key, p.profile, tuple(found))
    parquet = catalogue(ready, key, buyables_files(found))

    warm = warmed(commit)
    tab_path = in_a_tab(
        warm, commit, key, p.planner, p.model, targets, p.budget, parquet, p.minutes
    )
    node_dir = under_node(warm, commit, key, p.planner, p.model, targets, p.budget, parquet)
    replay_path = replayed(warm, commit, key, p.planner, p.model, tab_path, node_dir)

    tab = json.loads(Path(tab_path).read_text())
    replay = json.loads(Path(replay_path).read_text())
    node_times = _node_times(Path(node_dir).parent / "said.txt")

    # -- the state file is a complete answer --------------------------------------
    searched = [one for one in tab["searches"] if one["state"] == "SUCCESS"]
    if not searched:
        file_verdict, file_why = (
            "undecided",
            "the tab finished no search, so there was nothing to replay",
        )
    elif replay["problems"]:
        file_verdict = "refuted"
        file_why = f"{len(replay['problems'])} row(s) did not replay: {replay['problems'][0]}"
    elif replay["digest"] != tab["digest"]:
        file_verdict = "refuted"
        file_why = (
            f"the file replays to {replay['digest'][:12]} and the tab said {tab['digest'][:12]}"
        )
    else:
        file_verdict = "confirmed"
        file_why = (
            f"{replay['searches']} search(es) and {replay['expansions']} expansion(s) replay, with "
            f"the crates alone, to the tab's digest {tab['digest'][:12]}"
        )
    x.note(state_file=f"{file_verdict}: {file_why}")

    # -- the tab is the node arm -------------------------------------------------
    by_key = {row["key"]: row for row in replay["rows"] if row["table"] == "searches"}
    node_hashes: list[str] = replay.get("line_hashes", [])
    # A search the planner refuses leaves no row in the store, so there is no
    # hash to compare: the two arms agree there when the tab's task failed
    # with the reason node's answer gives. Upstream's Retro* raises on a
    # precursor RDKit cannot read, and the port refuses where it raises.
    node_answers = [
        json.loads(line)
        for line in (Path(node_dir) / "answers.jsonl").read_text().splitlines()
        if line.strip()
    ]
    same, refused_alike, differing, per_target = 0, 0, [], []
    for index, target in enumerate(targets):
        one = next((s for s in tab["searches"] if s["id"] == str(index)), None)
        row = by_key.get(one["key"]) if one and one.get("key") else None
        node_hash = node_hashes[index] if index < len(node_hashes) else None
        agrees = bool(row) and node_hash is not None and row["answer_sha256"] == node_hash
        node_answer = node_answers[index] if index < len(node_answers) else {}
        if (
            not agrees
            and one
            and one["state"] == "FAILURE"
            and node_answer.get("outcome") == "refused"
            and one.get("detail") == f"refused: {node_answer.get('why')}"
        ):
            agrees = True
            refused_alike += 1
        same += agrees
        if not agrees:
            differing.append(
                f"{target}: the tab {one['state'] if one else 'did not run it'}"
                f"{' (' + str(one.get('detail')) + ')' if one and one.get('detail') else ''}, "
                f"hash {row['answer_sha256'][:12] if row else None} against node's "
                f"{node_hash[:12] if node_hash else None}"
            )
        node_one = node_times.get(str(index), {})
        per_target.append(
            {
                "target": target,
                "same_answer": agrees,
                "tab_ms": one["ms"] if one else None,
                "node_ms": node_one.get("total_ms"),
                "tab_replay_ms": row.get("replay_ms") if row else None,
                "node_replay_ms": node_one.get("replay_ms"),
                "chemicals": (one or {}).get("stats", {}).get("total_chemicals")
                if one and one.get("stats")
                else None,
                "routes": one.get("routes") if one else None,
            }
        )
        x.note(
            target=target,
            same_answer=agrees,
            tab_seconds=f"{one['ms'] / 1000:.0f}" if one else "-",
            node_seconds=f"{node_one['total_ms'] / 1000:.0f}" if node_one.get("total_ms") else "-",
        )
    if not searched:
        arm_verdict, arm_why = "undecided", "the tab finished no search"
    elif differing:
        arm_verdict = "refuted"
        arm_why = (
            f"{same} of {len(targets)} search(es) have the same answer in the tab and under node"
        )
    else:
        arm_verdict = "confirmed"
        arm_why = f"all {same} search(es) have the same answer in the tab and under node" + (
            f"; {refused_alike} of them refused by both, for the same reason" if refused_alike else ""
        )
    x.note(same_as_node=f"{arm_verdict}: {arm_why}")
    for line in differing:
        x.note(differs=line[:600])

    again = tab.get("again") or {}
    x.note(
        boot=json.dumps(tab["boot"]),
        heap_mb=tab.get("heap_mb"),
        state_megabytes=f"{tab['state_bytes'] / 1e6:.1f}",
        again_from_the_store=json.dumps(again),
        not_in_this_build=len(tab.get("not_in_this_build", [])),
        user_agent=tab.get("user_agent", "")[:200],
    )

    verdicts = [file_verdict, arm_verdict]
    verdict = (
        "refuted"
        if "refuted" in verdicts
        else "undecided"
        if "undecided" in verdicts
        else "confirmed"
    )
    return x.report(
        commit=commit,
        arch=arch(),
        targets=list(targets),
        budget=p.budget,
        verdict=verdict,
        claims=[
            f"{file_verdict}: the tab's state file is a complete answer - {file_why}",
            f"{arm_verdict}: a search in the tab answers what it answers under node - {arm_why}",
        ],
        per_target=per_target,
        differing=differing,
        tab={
            k: tab.get(k)
            for k in (
                "digest",
                "state_bytes",
                "rows",
                "boot",
                "versions",
                "datasets",
                "spent",
                "again",
                "heap_mb",
                "user_agent",
                "not_in_this_build",
            )
        },
        replay={
            k: replay.get(k)
            for k in ("digest", "saved_digest", "searches", "expansions", "problems", "ms")
        },
    )
