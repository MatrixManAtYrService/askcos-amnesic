"""Does the port's live search find what upstream's does, and if not, why not?

Stage 2 of PLAN.md's assembly, on the machine that is the reference. Two
questions, kept apart because they have different answers to give:

**Is the planner the same over the port's own expansions?** (`crossing`.)
The port searches live; what its services answered becomes a table; and
upstream's planner, in upstream's own environment, searches that table at
every budget (`askcos_verify.crossed`). Both arms read the same expansions,
so a difference is the planner's and this is a claim: it must confirm. Run on
a laptop it could only be evidence, since the substituted environment there
carries another RDKit, and Retro\\* could not run at all.

The same stage measures two sensitivities with upstream alone: scores moved
by the ports' error budget, and — the arm this run was asked for — every run
of exactly tied precursors reversed, which is how two faithful builds of the
expansion are known to differ (docs/equivalence/live_expand_one.md).

**Would a user have been shown the same routes?** (`ended`.) Upstream's
whole stack — MCTS, the gateway, the template model, the filter, the scorer,
Mongo — against the port with nothing of upstream's, on the same targets at
the same budgets (`askcos_verify.endtoend`). Nothing is shared, so this is a
measurement and not a claim: it is where rounding, tie order, the template at
the probability cut and upstream's own service failures are added up.

The run's verdict is the planner's agreement. The rest is reported.

MCTS only for the end-to-end arm: it is the planner the first build ships,
and Retro\\* would need its service stood up beside the others.
"""

from __future__ import annotations

import dataclasses
import json
import time
from pathlib import Path
from typing import Any

from ferment.flow import FlowExperiment, experiment, note, stage

from askcos_verify import crossed, datasets, endtoend, fuzz, memo, stack, trees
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

# On at import, so that a stage has it however it is entered; the experiment
# sets it again with what it was asked for.
memo.configure(STATE / "memo")


@dataclasses.dataclass
class Params:
    """What the run was submitted with (`--param name=value`)."""

    targets: str = "corpus/crossed.txt"
    # The planner, the expansion service it asks through the gateway, and the
    # three models and the database that service asks in turn. `expand_one`
    # has to be named: run 62 left it out, the gateway's request to it was
    # refused, and MCTS read that as twelve targets with no precursors.
    modules: str = "mongo,gateway,template_relevance,fast_filter,scscore,expand_one,mcts"
    model: str = "bkms_metabolic"
    profile: str = "bkms"
    # The crossing runs every budget up to this one. Not 30: a sweep's answers
    # are each a whole tree, and at 30 one target's came to more than the
    # port's runner could hold (run 62).
    budget: int = 20
    # The end-to-end arm asks upstream's stack once a budget, so only these.
    budgets: str = "5,10,20,30"
    # 0 reverses exact ties and moves no score; the largest is the control.
    jitters: str = "0,1e-4,1e-2,0.2"
    measured: float = 1e-4
    planners: str = "mcts,retro_star"
    jobs: int = 4
    #: Read no kept answer: compute everything and overwrite what was kept. The
    #: run a result is taken from; without it a run recomputes only what its
    #: changes could have moved.
    fresh: bool = False


def _targets(path: Path) -> tuple[str, ...]:
    lines = (line.strip() for line in path.read_text().splitlines())
    return tuple(line for line in lines if line and not line.startswith("#"))


def _work(kind: str, commit: str) -> Path:
    out = STATE / "recordings" / f"search-live-{arch()}-{kind}-{commit[:12]}"
    out.mkdir(parents=True, exist_ok=True)
    return out


# -- stages -------------------------------------------------------------------


@stage("search-live-warmed-{commit}", uses_stack=False, reads=True)
def warmed(commit: str, planners: tuple[str, ...]) -> str:
    """Build everything the later stages `nix run`, while a fetch can wait.

    `crossed` runs its nix apps as plain subprocesses, which carry no proxy:
    in a store that already has them that is fine, and this is what makes it
    so. Upstream's interpreters resolve a conda environment the first time.
    """
    builds = " ".join(
        f".#{app}" for app in ("live-search-run", "live-world-run", "mcts-run", "retro-star-run")
    )
    pythons = " && ".join(
        f"nix run .#upstream-python-{name} -- -c 'import rdkit; print(rdkit.__version__)'"
        for name in planners
    )
    said = run_fetching(
        f"nix build --no-link {builds} && {pythons}",
        what="building the live runners and upstream's planner environments",
    )
    return (said or "").strip().splitlines()[-1] if said else ""


@stage("search-live-crossed-{planner}-{commit}", uses_stack=False, reads=True)
def crossing(
    warm: str,
    commit: str,
    planner: str,
    targets: tuple[str, ...],
    budget: int,
    jitters: tuple[float, ...],
    measured: float,
    parquet: str,
    jobs: int,
) -> str:
    """Upstream's planner over the port's live expansions; the report's path."""
    work = _work(f"crossed-{planner}", commit)
    try:
        report = crossed.measure(
            REPO,
            planner,
            list(targets),
            budget=budget,
            jitters=list(jitters),
            measured=measured,
            catalogue=Path(parquet),
            work=work,
            jobs=jobs,
        )
    except fuzz.Broken as exc:
        raise Broken(f"the {planner} crossing could not be measured: {exc}") from exc
    out = work / "report.json"
    out.write_text(json.dumps(report, indent=1))
    agreement, amplification = report["agreement"], report["amplification"]
    note(
        planner=planner,
        agreement=f"{agreement['verdict']}: {agreement['why']}",
        amplification=f"{amplification['verdict']}: {amplification['why']}",
        upstream_searches=report["upstream_searches"],
        covering=json.dumps(report["covering"]["rounds"]),
        diverged=len(report["covering"]["diverged"]),
        respelled_by_upstream=report["covering"]["respelled_by_upstream"],
        tied=json.dumps(report["expansions_with_tied_precursors"]),
        report=str(out),
    )
    for jitter, counts in amplification["by_jitter"].items():
        note(
            planner=planner,
            jitter="ties reversed" if float(jitter) == crossed.TIES else jitter,
            budgets=counts["budgets"],
            partial=counts["partial"],
            order_changed=counts["order_changed"],
            routes_changed=counts["routes_changed"],
            routes_changed_while_partial=counts["routes_changed_while_partial"],
            worlds_with_a_route_change=counts["tables_with_a_route_change"],
        )
    return str(out)


@stage("search-live-end-to-end-{commit}-{key}", uses_stack=False, reads=True)
def ended(
    start: Seeded,
    warm: str,
    commit: str,
    key: str,
    stack_key: str,
    model: str,
    targets: tuple[str, ...],
    budgets: tuple[int, ...],
    parquet: str,
) -> str:
    """Search each target with upstream's stack and with the port; the path of
    what both answered.

    Upstream first and one budget at a time, smallest first: the gateway
    remembers every expansion until it restarts, so a larger budget pays only
    for what the smaller did not ask. That cache holds upstream's own answers
    and nothing else, so it changes what a search costs and not what it finds.

    The port searches once, at the largest budget, and its recording is
    replayed at the smaller ones: a search is a prefix of the same search with
    more iterations, so the recording already holds everything they ask.
    """
    wait_until_up(start.modules)
    planner = fuzz.PLANNERS["mcts"]
    options = crossed.default_options(planner)
    work = _work("end-to-end", commit)
    port = start.ports.get("gateway", 9100)
    top = max(budgets)

    upstream: dict[str, dict[str, Any]] = {}
    failed: dict[str, str] = {}
    logs = STATE / "logs"

    def searched(target: str, budget: int) -> dict[str, Any]:
        """One search through upstream's stack, kept under the stack, the seed
        and the request. A search that failed, or that answered over a failure
        of upstream's own, raises and is not kept: it is what gets run again."""
        body = endtoend.gateway_request(
            target, model, options["build_tree"], options["enumerate_paths"], budget
        )

        def make(out: Path) -> None:
            marks = endtoend.log_marks(logs)
            began = time.monotonic()
            answer = endtoend.ask_mcts(port, body)
            # A search that answered is not a search that worked: upstream's
            # services turn a failed callee into an empty answer and say so
            # only in their logs.
            lost = endtoend.swallowed(logs, marks)
            if lost:
                why = "; ".join(f"{said} x{count}" for said, count in sorted(lost.items()))
                raise endtoend.Failed(f"upstream carried on from failures of its own: {why}")
            stats = answer["stats"]
            note(
                upstream=target,
                budget=budget,
                iterations=stats["total_iterations"],
                chemicals=stats["total_chemicals"],
                paths=stats["total_paths"],
                seconds=f"{time.monotonic() - began:.0f}",
            )
            out.write_text(json.dumps(answer))

        name = memo.digest(stack_key, key, json.dumps(body, sort_keys=True))
        return json.loads(memo.kept("upstream-stack-search", name, make).read_text())

    for target in targets:
        answers: dict[str, Any] = {}
        for budget in sorted(budgets):
            try:
                answers[str(budget)] = searched(target, budget)
            except endtoend.Failed as exc:
                failed[target] = f"at {budget}: {exc}"
                note(upstream_failed=target, why=failed[target][:600])
                break
        else:
            upstream[target] = answers

    if upstream and not any(
        answers[str(top)]["stats"]["total_reactions"] for answers in upstream.values()
    ):
        raise Broken(
            f"upstream's stack found no reaction for any of {len(upstream)} target(s) at "
            f"{top} iterations: its expansion is failing, which MCTS reports as a dead end "
            "and not as an error. See the gateway's and mcts's logs."
        )

    cases = work / "live.cases.jsonl"
    asked = crossed.live_cases(planner, list(targets), top)
    cases.write_text("".join(json.dumps(case) + "\n" for case in asked))

    def live(out: Path) -> None:
        said = run_fetching(
            f"nix run .#live-search-run -- {parquet} {cases} {out} {model}",
            what="searching every target with the port's own services",
        )
        for line in (said or "").splitlines():
            if line.startswith("live:"):
                note(runner=line[:600])

    live_out = memo.kept(
        "port-live-search",
        memo.digest(
            memo.producer(REPO, "live-search-run"), Path(parquet), cases.read_text(), model
        ),
        live,
    )
    requests = [json.loads(line) for line in (live_out / "requests.jsonl").read_text().splitlines()]
    tops = [json.loads(line) for line in (live_out / "answers.jsonl").read_text().splitlines()]

    lower = [
        (index, budget)
        for index, request in enumerate(requests)
        if request.get("recording")
        for budget in sorted(budgets)
        if budget != top
    ]
    replayed = fuzz.replay_through_port(
        REPO,
        planner,
        [
            {
                "target": targets[index],
                "options": fuzz.port_options(planner, options, budget),
                "recording": requests[index]["recording"],
            }
            for index, budget in lower
        ],
        work,
    )
    ported: dict[str, dict[str, Any]] = {
        target: {str(top): tops[index]} for index, target in enumerate(targets)
    }
    for (index, budget), answer in zip(lower, replayed, strict=True):
        ported[targets[index]][str(budget)] = answer

    held: dict[str, Any] = {"upstream": upstream, "upstream_failed": failed, "port": ported}
    # How upstream's planner spells every molecule either arm named: the two
    # arms canonicalise with RDKit five years apart (`nix/golden/spell.py`).
    named: set[str] = set()
    for _, _, pair in _pairs(held, budgets):
        if not isinstance(pair, str):
            named |= endtoend.molecules(pair[0]) | endtoend.molecules(pair[1])
    asked_path, spelling_path = work / "smiles.json", work / "spelling.json"
    asked_path.write_text(json.dumps(sorted(named)))
    run_fetching(
        f"nix run .#upstream-python-mcts -- {REPO}/nix/golden/spell.py {asked_path} {spelling_path}",
        what="asking upstream's planner how it spells what both arms named",
    )
    held["spelling"] = json.loads(spelling_path.read_text())

    out = work / "answers.json"
    out.write_text(json.dumps(held))
    note(
        answers=str(out),
        upstream_answered=len(upstream),
        upstream_failed=len(failed),
        molecules=len(named),
    )
    return str(out)


# -- the experiment -----------------------------------------------------------


def _pairs(held: dict[str, Any], budgets: tuple[int, ...]):
    """Both arms' recordings for each target and budget upstream answered; a
    string in place of the pair where the port did not search."""
    planner = fuzz.PLANNERS["mcts"]
    options = crossed.default_options(planner)
    for target, answers in held["upstream"].items():
        for budget in sorted(budgets):
            theirs = held["port"][target].get(str(budget), {})
            if theirs.get("outcome") != "searched":
                yield target, budget, (
                    f"{target} at {budget}: the port answered "
                    f"{theirs.get('outcome')}: {theirs.get('why', theirs.get('missing'))}"
                )
                continue
            asked = fuzz.tree_options(options, budget)
            up = trees.from_response(
                answers[str(budget)],
                arm="upstream",
                target=target,
                options=asked.model_copy(update={"expansion_time": endtoend.NEVER}),
                expansions=[],
            )
            ours = trees.from_response(
                theirs["payload"],
                arm="port",
                target=target,
                options=asked,
                expansions=list(theirs.get("asked", [])),
            )
            yield target, budget, (up, ours)


def _compared(path: str, budgets: tuple[int, ...]) -> tuple[dict, list[str], list[str], int]:
    """Read both arms' answers and compare them, target by target, under
    upstream's planner's spelling. Also: how many molecules that renamed."""
    held = json.loads(Path(path).read_text())
    spelling: dict[str, str | None] = held["spelling"]
    found: dict[str, dict[int, dict]] = {}
    faults: list[str] = []
    for target, budget, pair in _pairs(held, budgets):
        if isinstance(pair, str):
            faults.append(pair)
            continue
        up, ours = pair
        found.setdefault(target, {})[budget] = endtoend.compare(
            endtoend.spelled(up, spelling), endtoend.spelled(ours, spelling)
        )
    failed = [f"{target} ({why})" for target, why in held["upstream_failed"].items()]
    renamed = sum(1 for smiles, theirs in spelling.items() if theirs and theirs != smiles)
    return found, failed, faults, renamed


@experiment()
def search_live_matches(x: FlowExperiment, p: Params) -> dict[str, object]:
    """Cross the planners over the port's live expansions, and compare the
    port's search with upstream's stack end to end."""
    commit = stack.pushed_commit(REPO)
    targets = _targets(REPO / p.targets)
    budgets = tuple(int(b) for b in p.budgets.split(",") if b.strip())
    jitters = tuple(float(j) for j in p.jitters.split(",") if j.strip())
    planners = tuple(n.strip() for n in p.planners.split(",") if n.strip())
    modules = tuple(m.strip() for m in p.modules.split(",") if m.strip())
    x.note(
        commit=commit,
        targets=len(targets),
        budget=p.budget,
        budgets=p.budgets,
        jitters=p.jitters,
        planners=", ".join(planners),
        modules=", ".join(modules),
        arch=arch(),
    )

    # Kept answers (`askcos_verify.memo`): iterate on them, and take a result
    # from a run with `fresh`, which reads none of them.
    memo.configure(STATE / "memo", fresh=p.fresh)
    stack_name = stack.stack_key(REPO, list(modules))
    deployed: Deployed = upstream_up(stack_name, modules)
    names = [d.name for d in datasets.wanted(None, p.profile)]
    found = present(names)
    key = seed_key(found)
    ready = seeded(deployed, key, p.profile, tuple(found))
    x.note(seed_key=key, documents=ready.documents)
    parquet = catalogue(ready, key, buyables_files(found))

    warm = warmed(commit, planners)

    # First, because it needs nothing of upstream's stack and is hours shorter:
    # a fault here should not cost the end-to-end arm's answers.
    # -- the planners, over the port's own expansions ----------------------------
    reports = {}
    for planner in planners:
        path = crossing(
            warm, commit, planner, targets, p.budget, jitters, p.measured, parquet, p.jobs
        )
        reports[planner] = json.loads(Path(path).read_text())

    # -- end to end -------------------------------------------------------------
    answers = ended(ready, warm, commit, key, stack_name, p.model, targets, budgets, parquet)
    compared, failed, faults, renamed = _compared(answers, budgets)
    summary = endtoend.summarise(compared, failed)
    x.note(end_to_end=f"{summary.verdict}: {summary.why}")
    x.note(end_to_end_renamed=f"{renamed} molecule(s) upstream's planner spells another way")
    for line in summary.differing:
        x.note(end_to_end_differs=line)
    for line in failed:
        x.note(end_to_end_upstream_failed=line)
    for line in faults:
        x.note(end_to_end_fault=line)

    for kind, counts in memo.tally().items():
        x.note(recomputed=f"{kind}: {counts['computed']} computed, {counts['kept']} kept")

    verdicts = [report["agreement"]["verdict"] for report in reports.values()]
    verdict = (
        "refuted"
        if "refuted" in verdicts
        else "undecided"
        if "undecided" in verdicts or not verdicts
        else "confirmed"
    )
    return x.report(
        commit=commit,
        arch=arch(),
        targets=list(targets),
        verdict=verdict,
        claims=[
            f"{report['agreement']['verdict']}: {name}: upstream's planner and the port's agree "
            f"over the port's live expansions - {report['agreement']['why']}"
            for name, report in reports.items()
        ],
        crossed={
            name: {
                k: report[k]
                for k in (
                    "budget",
                    "upstream_searches",
                    "expansions_in_the_live_search",
                    "expansions_after_covering",
                    "expansions_with_tied_precursors",
                    "covering",
                    "agreement",
                    "amplification",
                )
            }
            for name, report in reports.items()
        },
        end_to_end={**summary.as_json(), "faults": faults, "by_target": compared},
        recomputed=memo.tally(),
        fresh=p.fresh,
    )
