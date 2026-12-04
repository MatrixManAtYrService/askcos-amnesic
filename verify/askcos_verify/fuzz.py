"""Upstream's search and the port's, over many generated tables, at every budget.

Two questions, one set of searches.

**Does the port agree with upstream anywhere but on the hand-written tree?**
(`Agreement`.) Every search upstream ran is replayed through the port and
judged by `compare.judge_trees` — the same six claims, the same tolerance of
1e-9 — so what `tree_search_matches` says about one tree on the fermenter,
this says about thousands on whatever machine it is run on.

**Does a search lose a route to a rounding error?** (`Amplification`.)
Upstream is run again with each table's model scores moved by a fixed amount
(`expander.Jitter`), and the two runs are compared at every iteration budget
from one up to the budget that exhausts the table. That is the question run
37 could not ask of the hand table, whose routes all appear at once.

**How upstream is run.** In its own process, by its own class, with its three
callees answering from the table: `nix/golden/search_in_process.py`, which
says what that keeps and what it gives up. No gateway, no Mongo, no stack.

**Four ways a run could confirm while measuring nothing, and what stops each.**
They are the saturated probes of runs 26, 35, 36 and 37, met here on purpose:

- *No search was partial.* If every budget found all of a table's routes or
  none, nothing could be lost to reordering. `Amplification.partial` counts
  the budgets that found some and not all, and zero makes the result
  undecided.
- *The perturbation could not move anything.* The largest jitter is a
  control: it must change a route somewhere, or the instrument is dead and a
  zero at the measured budget means nothing. Undecided otherwise.
- *The comparison could not refuse.* Upstream's perturbed search is judged
  against the port's unperturbed one, where the scores really differ, and
  that must refute (`Agreement.teeth`).
- *A lens saw nothing.* `compare._same` already calls an empty lens
  undecided; here each lens must be confirmed on at least one search, and
  the count of searches each lens actually decided is reported beside it.

**What a refutation leaves behind.** The port's request and upstream's answer
for the first few disagreements are written out whole, so a difference found
here is one `nix run .#mcts-run` away from being looked at.
"""

from __future__ import annotations

import concurrent.futures
import dataclasses
import gzip
import itertools
import json
import os
import subprocess
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

from askcos_verify import compare, expander, memo, tables, trees

#: The lenses `judge_trees` reports, in its order.
LENSES = ("explored", "joins", "routes", "totals", "asked", "tree-scores")

#: How many disagreements are kept whole. The first is the one that matters;
#: a handful says whether they are one fault or several.
KEPT = 5

RECORDER = "nix/golden/search_in_process.py"


class Broken(RuntimeError):
    """The harness could not do what it was asked: not a finding about a port."""


@dataclasses.dataclass(frozen=True)
class Planner:
    """One of the two searches, and what differs between them here."""

    name: str
    #: `nix run .#<runner>`: the port, replaying requests from a file.
    runner: str
    #: Whether the planner's options carry `exploration_weight`. Retro*'s
    #: `BuildTreeOptions` has the field and its controller never reads it, so
    #: the port does not accept one (`searches.RETRO_STAR_DEFAULTS`).
    weighted: bool
    #: Whether an unreadable outcome ends the search. MCTS's
    #: `canonicalize_smiles` returns `""` and its caller skips the result;
    #: Retro*'s has no guard and raises.
    raises_on_unreadable: bool


PLANNERS = {
    "mcts": Planner("mcts", "mcts-run", weighted=True, raises_on_unreadable=False),
    "retro_star": Planner(
        "retro_star", "retro-star-run", weighted=False, raises_on_unreadable=True
    ),
}


def arm_name(jitter: float | None) -> str:
    return "base" if jitter is None else f"jitter-{jitter:g}"


def options_for(table: tables.Table, planner: Planner) -> dict[str, dict[str, Any]]:
    """The options one table is searched under, drawn from its seed.

    Upstream's own names, in upstream's own two groups. The values that are
    not upstream's defaults are there for the branches the defaults never
    reach: a `max_trees` and a `max_paths` small enough to cut, which is where
    the order of a route's branches and the order of the routes decide what is
    kept; a `max_branching` small enough to finish a chemical early; a depth
    bound that bites.
    """

    def pick(name: str, choices: tuple[Any, ...]) -> Any:
        return choices[int(tables.unit("options", table.seed, name) * len(choices))]

    build: dict[str, Any] = {
        "max_depth": pick("depth", (4, 5, 6, 8, 8)),
        "max_branching": pick("branching", (2, 25, 25)),
        "max_trees": pick("trees", (5, 500, 500)),
        "return_first": False,
        "termination_logic": {"and": ["buyable"]},
        "custom_buyables": list(table.named),
    }
    if planner.weighted:
        build["exploration_weight"] = pick("weight", (1.0, 1.0, 0.5, 2.0))
    else:
        build["use_value_network"] = False
    enumerate_paths = {
        "sorting_metric": pick(
            "sorting", ("plausibility", "number_of_starting_materials", "number_of_reactions")
        ),
        "validate_paths": True,
        "max_paths": pick("paths", (3, 200, 200)),
        "score_trees": False,
        "cluster_trees": False,
    }
    return {"build_tree": build, "enumerate_paths": enumerate_paths}


def case_for(
    table: tables.Table, planner: Planner, jitter: float | None, again: bool, sweep_to: int
) -> dict[str, Any]:
    """One line for the recorder: a table, an arm, and the budgets to sweep."""
    moved = None
    if jitter is not None:
        # Model scores only. `plausibility` is stored on the node and never
        # steers either search, so moving it would only move a route's sort
        # key, which is a different question from this one.
        moved = expander.Jitter(model_score=jitter, plausibility=0.0, salt="fuzz")
    arm = arm_name(jitter) + ("-again" if again else "")
    return {
        "id": f"{table.seed}/{arm}",
        "target": table.target,
        "options": options_for(table, planner),
        "world": tables.world(table, moved),
        "sweep_to": sweep_to,
    }


def port_options(planner: Planner, options: dict[str, dict[str, Any]], budget: int) -> dict[str, Any]:
    """The same options as the port spells them: one flat object, no clock."""
    flat = {**options["build_tree"], **options["enumerate_paths"], "max_iterations": budget}
    if not planner.weighted:
        flat.pop("exploration_weight", None)
    return flat


def tree_options(options: dict[str, dict[str, Any]], budget: int) -> trees.Options:
    """What `trees.Recording` carries, so that `judge_trees` can refuse two
    arms that were not asked the same thing."""
    build = options["build_tree"]
    return trees.Options(
        max_iterations=budget,
        expansion_time=10**9,
        max_depth=build["max_depth"],
        max_branching=build["max_branching"],
        custom_buyables=list(build["custom_buyables"]),
    )


# -- running the two arms -----------------------------------------------------


def _nix_run(repo: Path, app: str, *args: str, timeout: float = 6 * 3600) -> None:
    # Without this process's own Python on the path: upstream's interpreter is
    # another version, and handed these site-packages it imports the wrong
    # numpy and says so at length.
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME")}
    run = subprocess.run(  # noqa: S603 (a nix app, with paths we built)
        ["nix", "run", f"{repo}#{app}", "--", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        cwd=repo,
        env=env,
    )
    if run.returncode != 0:
        raise Broken(f"`nix run .#{app}` failed ({run.returncode}): {run.stderr[-1500:]}")


def record_upstream(
    repo: Path, planner: Planner, cases: list[dict[str, Any]], work: Path, jobs: int
) -> list[Path]:
    """Run every case through upstream's own search, `jobs` processes at a time.

    Split by table, so one process holds every arm of a table and a table is
    never half in one file. Paths are absolute because the launcher changes into the
    planner's source before it runs anything.
    """
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    by_table: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for case in cases:
        by_table[case["id"].split("/")[0]].append(case)
    grouped = list(by_table.values())
    if memo.on():
        return _kept_sweeps(repo, planner, by_table, work, jobs)
    # A table's arms stay together and in order, so its searches come back as
    # one run of lines and `judge` can finish with a table before the next.
    shards = [
        [case for table in grouped[i::jobs] for case in table]
        for i in range(jobs)
        if grouped[i::jobs]
    ]
    outs = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(shards)) as pool:
        running = []
        for index, shard in enumerate(shards):
            given = work / f"upstream-{index}.cases.jsonl"
            out = work / f"upstream-{index}.jsonl.gz"
            given.write_text("".join(json.dumps(case) + "\n" for case in shard))
            outs.append(out)
            running.append(
                pool.submit(
                    _nix_run,
                    repo,
                    f"upstream-python-{planner.name}",
                    str(repo / RECORDER),
                    planner.name,
                    str(given),
                    str(out),
                )
            )
        for done in running:
            done.result()
    return outs


def _kept_sweeps(
    repo: Path,
    planner: Planner,
    by_table: dict[str, list[dict[str, Any]]],
    work: Path,
    jobs: int,
) -> list[Path]:
    """`record_upstream` with a process a table, each kept under what made it.

    A table's sweep depends on the planner's environment, the recorder and the
    table's own cases, which carry the whole world, and on nothing else: so a
    world that did not change is not searched again, and one that did is the
    only one that is (`askcos_verify.memo`).
    """
    made_by = memo.producer(repo, f"upstream-python-{planner.name}")

    def sweep(table: str, table_cases: list[dict[str, Any]]) -> Path:
        text = "".join(json.dumps(case) + "\n" for case in table_cases)

        def make(out: Path) -> None:
            given = work / f"upstream-{table}.cases.jsonl"
            given.write_text(text)
            _nix_run(
                repo,
                f"upstream-python-{planner.name}",
                str(repo / RECORDER),
                planner.name,
                str(given),
                str(out),
            )
            given.unlink()

        key = memo.digest(made_by, repo / RECORDER, planner.name, text)
        return memo.kept(f"upstream-sweep-{planner.name}", key, make)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        running = [pool.submit(sweep, table, cases) for table, cases in by_table.items()]
        return [done.result() for done in running]


def read_upstream(outs: list[Path]) -> Iterator[dict[str, Any]]:
    for out in outs:
        with gzip.open(out, "rt") as lines:
            for line in lines:
                if line.strip():
                    yield json.loads(line)


def replay_through_port(
    repo: Path, planner: Planner, requests: list[dict[str, Any]], work: Path
) -> list[dict[str, Any]]:
    """Every request through the port, in one process, answers in order."""
    if not requests:
        return []
    work = work.resolve()
    given = work / "port.requests.jsonl"
    out = work / "port.answers.jsonl"
    with given.open("w") as handle:
        for request in requests:
            handle.write(json.dumps(request) + "\n")
    _nix_run(repo, planner.runner, str(given), str(out))
    answers = [json.loads(line) for line in out.read_text().splitlines() if line.strip()]
    # Not kept: these two files are most of what a run writes, and a request
    # worth keeping is written out whole where a disagreement is found.
    given.unlink()
    out.unlink()
    if len(answers) != len(requests):
        raise Broken(f"the port answered {len(answers)} of {len(requests)} requests")
    return answers


# -- what was found -----------------------------------------------------------


@dataclasses.dataclass
class Agreement:
    """The port against upstream, search by search."""

    searches: int = 0
    #: Per lens, how its verdicts fell.
    lenses: dict[str, Counter[str]] = dataclasses.field(
        default_factory=lambda: {lens: Counter() for lens in LENSES}
    )
    #: Searches where every lens that decided, confirmed.
    agreed: int = 0
    disagreed: int = 0
    #: Upstream raised and the port refused: the same answer, in two dialects.
    both_refused: int = 0
    #: Not findings: the harness handed an arm something it could not use.
    faults: list[str] = dataclasses.field(default_factory=list)
    #: The first `KEPT` disagreements, each with where its evidence was written.
    kept: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    #: Perturbed upstream against the unperturbed port: must refute.
    teeth: Counter[str] = dataclasses.field(default_factory=Counter)
    bounds: Counter[str] = dataclasses.field(default_factory=Counter)
    worst_score_difference: float = 0.0
    #: The port's module trapped, and how many requests it then could not take.
    crashed: bool = False
    after_a_crash: int = 0

    @property
    def verdict(self) -> str:
        if self.disagreed:
            return "refuted"
        if self.faults:
            return "undecided"
        if not self.teeth["refuted"]:
            return "undecided"
        if any(not self.lenses[lens]["confirmed"] for lens in LENSES):
            return "undecided"
        return "confirmed"

    @property
    def why(self) -> str:
        if self.disagreed:
            return f"{self.disagreed} of {self.searches} searches differ between upstream and the port"
        if self.faults:
            return f"{len(self.faults)} harness fault(s), the first: {self.faults[0]}"
        if not self.teeth["refuted"]:
            return (
                "upstream's perturbed search against the port's unperturbed one never "
                "refuted, so nothing shows this comparison can refuse"
            )
        unseen = [lens for lens in LENSES if not self.lenses[lens]["confirmed"]]
        if unseen:
            return f"no search decided {', '.join(unseen)}, so nothing is claimed through it"
        return f"{self.agreed} searches agree on every lens that saw anything"

    def as_json(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "why": self.why,
            "searches": self.searches,
            "agreed": self.agreed,
            "disagreed": self.disagreed,
            "both_refused": self.both_refused,
            "not_compared_after_a_crash": self.after_a_crash,
            "bounds": dict(self.bounds),
            "lenses": {lens: dict(counts) for lens, counts in self.lenses.items()},
            "worst_score_difference": self.worst_score_difference,
            "teeth": dict(self.teeth),
            "faults": self.faults[:20],
            "kept": self.kept,
        }


@dataclasses.dataclass
class Sensitivity:
    """One jitter, over every table and budget."""

    jitter: float
    budgets: int = 0
    #: Budgets at which the unperturbed search had found some routes, and not
    #: yet the ones its whole budget finds.
    partial: int = 0
    order_changed: int = 0
    graph_changed: int = 0
    routes_changed: int = 0
    routes_changed_while_partial: int = 0
    tables_with_a_route_change: int = 0
    #: The same counts, over only the tables with no exact score ties. A tie
    #: is broken by *any* perturbation, so a table that has them answers a
    #: different question from one that does not.
    untied: dict[str, int] = dataclasses.field(
        default_factory=lambda: {"budgets": 0, "order_changed": 0, "routes_changed": 0}
    )

    def as_json(self) -> dict[str, Any]:
        return dataclasses.asdict(self)


@dataclasses.dataclass
class Amplification:
    """Upstream against upstream-perturbed, at every budget."""

    measured: float
    by_jitter: dict[float, Sensitivity]
    #: Upstream against itself, unperturbed: must be identical every time.
    repeats: int = 0
    repeats_differing: int = 0
    tables: int = 0
    partial: int = 0

    @property
    def control(self) -> float:
        return max(self.by_jitter)

    @property
    def verdict(self) -> str:
        if self.repeats_differing:
            return "refuted"
        at = self.by_jitter[self.measured]
        if not self.repeats or not at.partial:
            return "undecided"
        if self.control == self.measured or not self.by_jitter[self.control].routes_changed:
            return "undecided"
        return "refuted" if at.routes_changed else "confirmed"

    @property
    def why(self) -> str:
        at = self.by_jitter[self.measured]
        if self.repeats_differing:
            return (
                f"upstream differed from itself on {self.repeats_differing} of "
                f"{self.repeats} repeated searches, so nothing here is a function of its inputs"
            )
        if not self.repeats:
            return "no search was repeated, so upstream's reproducibility is assumed, not shown"
        if not at.partial:
            return (
                "no budget found some of a table's routes and not all of them, so no "
                "route could have been lost to reordering: the tables are too small or too easy"
            )
        if self.control == self.measured:
            return "there is no larger jitter to show that a perturbation can move a route at all"
        if not self.by_jitter[self.control].routes_changed:
            return (
                f"a jitter of {self.control:g} changed no route either, so this instrument "
                "cannot see what it is looking for"
            )
        if at.routes_changed:
            return (
                f"a jitter of {self.measured:g} changed the routes found at "
                f"{at.routes_changed} of {at.budgets} budgets"
            )
        return (
            f"a jitter of {self.measured:g} changed no route at any of {at.budgets} budgets "
            f"({at.partial} of them partial), while {self.control:g} changed "
            f"{self.by_jitter[self.control].routes_changed}"
        )

    def as_json(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "why": self.why,
            "measured_jitter": self.measured,
            "control_jitter": self.control,
            "tables": self.tables,
            "upstream_repeats": self.repeats,
            "upstream_repeats_differing": self.repeats_differing,
            "by_jitter": {f"{j:g}": s.as_json() for j, s in sorted(self.by_jitter.items())},
        }


def _recording(line: dict[str, Any], arm: str, case: dict[str, Any]) -> trees.Recording:
    return trees.from_response(
        line["result"],
        arm=arm,
        target=case["target"],
        options=tree_options(case["options"], line["budget"]),
        expansions=list(line["asked"]),
    )


def _same_search(a: trees.Recording, b: trees.Recording) -> bool:
    """Whether two recordings of upstream are the same search, exactly.

    Not `judge_trees`: that asks whether two *implementations* agree and has
    a tolerance. Upstream against itself has none to be given.
    """
    return (
        a.nodes == b.nodes
        and a.edges == b.edges
        and a.routes == b.routes
        and a.expansions == b.expansions
        and a.stats.iterations == b.stats.iterations
    )


def cases_for(
    planner: Planner, seeds: list[int], jitters: list[float], sweep_to: int
) -> tuple[dict[int, tables.Table], dict[str, dict[str, Any]]]:
    """The tables for `seeds`, and every case the recorder is to run over them:
    each table unperturbed, unperturbed again, and once per jitter."""
    generated = {seed: tables.generate(seed) for seed in seeds}
    if planner.raises_on_unreadable:
        # One unreadable outcome ends this planner's whole search, at the
        # first budget that reaches it. That is one branch worth one test,
        # not a third of the sweep.
        generated = {
            seed: table for seed, table in generated.items() if not table.shape.unreadable
        }
    cases: dict[str, dict[str, Any]] = {}
    for table in generated.values():
        for jitter in (None, *jitters):
            case = case_for(table, planner, jitter, False, sweep_to)
            cases[case["id"]] = case
        again = case_for(table, planner, None, True, sweep_to)
        cases[again["id"]] = again
    return generated, cases


def measure(
    repo: Path,
    planner_name: str,
    seeds: list[int],
    *,
    jitters: list[float],
    measured: float,
    sweep_to: int,
    work: Path,
    jobs: int = 4,
    tolerance: float = trees.SCORE_TOLERANCE,
) -> dict[str, Any]:
    """Run both questions over `seeds` and return the report."""
    planner = PLANNERS[planner_name]
    if measured not in jitters:
        raise Broken(f"the measured jitter {measured:g} is not among those run ({jitters})")
    generated, cases = cases_for(planner, seeds, jitters, sweep_to)
    outs = record_upstream(repo, planner, list(cases.values()), work, jobs)
    report = judge(
        planner,
        generated,
        cases,
        read_upstream(outs),
        lambda requests: replay_through_port(repo, planner, requests, work),
        jitters=jitters,
        measured=measured,
        work=work.resolve(),
        tolerance=tolerance,
    )
    return {"sweep_to": sweep_to, **report}


def judge(
    planner: Planner,
    generated: dict[int, tables.Table],
    cases: dict[str, dict[str, Any]],
    lines: Iterable[dict[str, Any]],
    replay: Callable[[list[dict[str, Any]]], list[dict[str, Any]]],
    *,
    jitters: list[float],
    measured: float,
    work: Path,
    tolerance: float = trees.SCORE_TOLERANCE,
) -> dict[str, Any]:
    """Both verdicts, from upstream's answers and something that replays them.

    Apart from `measure` so that it can be asked about arms that are not
    upstream and the port: `verify/tests/test_fuzz.py` hands it a search small
    enough to break on purpose, which is the only way to know that each of the
    four refusals in this module's docstring can actually be reached.
    """
    work.mkdir(parents=True, exist_ok=True)

    agreement = Agreement()
    amplification = Amplification(
        measured=measured,
        by_jitter={jitter: Sensitivity(jitter) for jitter in jitters},
        tables=len(generated),
    )
    upstream_searches = 0
    seen: set[int] = set()
    # One table at a time: its searches are read, replayed, judged and let go.
    # A sweep's requests each carry the whole table, so a hundred tables held
    # at once is gigabytes — the first long run of this filled a disk.
    for table_seed, table_lines in itertools.groupby(
        lines, key=lambda line: int(line["id"].split("/")[0])
    ):
        if table_seed in seen:
            raise Broken(f"table {table_seed}'s searches arrived in two pieces")
        seen.add(table_seed)
        # Each table is replayed by a fresh process, so a module that trapped
        # on the last table is whole again for this one.
        agreement.crashed = False
        # Upstream's answers, by table, arm and budget. Kept as recordings rather
        # than as raw answers: a sweep's raw answers run to hundreds of megabytes
        # and nothing below needs more than the lenses read.
        upstream: dict[int, dict[str, dict[int, trees.Recording]]] = defaultdict(
            lambda: defaultdict(dict)
        )
        chemistry: dict[str, dict[str, Any]] = {}
        requests: list[dict[str, Any]] = []
        asked_of_port: list[tuple[int, str, int]] = []
        raised: dict[tuple[int, str, int], str] = {}
        for line in table_lines:
            case = cases[line["id"]]
            seed_text, arm = line["id"].split("/")
            seed = int(seed_text)
            if "canonical" in line:
                chemistry[line["id"]] = {"canonical": line["canonical"], "rings": line["rings"]}
                off = sorted(
                    s
                    for s in case["world"]["expansions"]
                    if s != tables.UNREADABLE and line["canonical"].get(s) != s
                )
                if off:
                    raise Broken(
                        f"table {seed}: upstream's RDKit does not spell {off[:3]} the way the "
                        "table does, so the search would ask about molecules the table cannot answer"
                    )
            if line["holes"]:
                agreement.faults.append(f"{line['id']} at {line['budget']}: {line['holes'][:3]}")
                continue
            replayed = not arm.endswith("-again")
            if line["outcome"] == "raised":
                raised[(seed, arm, line["budget"])] = line["why"]
            else:
                upstream[seed][arm][line["budget"]] = _recording(line, "upstream", case)
            if replayed:
                known = chemistry[line["id"]]
                recording = {**case["world"], "canonical": known["canonical"], "scscore": {}}
                if known["rings"]:
                    recording["rings"] = known["rings"]
                requests.append(
                    {
                        "target": case["target"],
                        "options": port_options(planner, case["options"], line["budget"]),
                        "recording": recording,
                    }
                )
                asked_of_port.append((seed, arm, line["budget"]))

        answers = replay(requests)
        if len(answers) != len(requests):
            raise Broken(f"{len(answers)} answers came back for {len(requests)} requests")

        port: dict[int, dict[str, dict[int, trees.Recording]]] = defaultdict(lambda: defaultdict(dict))
        for (seed, arm, budget), request, answer in zip(asked_of_port, requests, answers, strict=True):
            where = f"{seed}/{arm} at {budget}"
            agreement.searches += 1
            if (seed, arm, budget) in raised:
                if answer.get("outcome") == "searched":
                    agreement.disagreed += 1
                    _keep(agreement, work, where, request, None, [f"upstream raised: {raised[(seed, arm, budget)]}"])
                else:
                    agreement.both_refused += 1
                continue
            if answer.get("outcome") == "incomplete":
                # A hole in what the port was handed: the harness's, not the port's.
                agreement.faults.append(f"{where}: the request did not cover {answer.get('missing')}")
                continue
            if answer.get("outcome") != "searched":
                # Upstream answered this search and the port did not. That is a
                # difference between implementations whatever the reason — run
                # 1 of this flow found the port out of memory in route
                # enumeration, which the runner can only report as `unreachable`.
                # A trap leaves the module unusable, so every request after it
                # of that table fails the same way: the first is the finding and the rest are
                # counted apart from it.
                said = f"{answer.get('outcome')}: {answer.get('why')}"
                if agreement.crashed:
                    agreement.after_a_crash += 1
                    continue
                agreement.crashed = answer.get("outcome") == "unreadable_request"
                agreement.disagreed += 1
                _keep(agreement, work, where, request, None, [f"upstream searched; the port answered {said}"])
                continue
            case = cases[f"{seed}/{arm}"]
            theirs = upstream[seed][arm][budget]
            ours = trees.from_response(
                answer["payload"],
                arm="port",
                target=case["target"],
                options=tree_options(case["options"], budget),
                expansions=list(answer.get("asked", [])),
            )
            port[seed][arm][budget] = ours
            judged = compare.judge_trees(theirs, ours, tolerance=tolerance)
            agreement.bounds[theirs.bound] += 1
            for judgement in judged.judgements:
                agreement.lenses[judgement.lens][judgement.verdict] += 1
            if judged.scores:
                agreement.worst_score_difference = max(
                    agreement.worst_score_difference, judged.scores["worst"] or 0.0
                )
            refuted = [f"{j.lens}: {j.why}" for j in judged.judgements if j.verdict == "refuted"]
            if refuted:
                agreement.disagreed += 1
                _keep(agreement, work, where, request, judged.as_json(), refuted)
            else:
                agreement.agreed += 1

        # The comparison's own control: upstream perturbed against the port
        # unperturbed, at each table's largest budget. The scores differ by the
        # jitter, which is past the tolerance, so this must refute.
        moved = arm_name(measured)
        for seed in (table_seed,):
            theirs_by_budget = upstream[seed].get(moved, {})
            ours_by_budget = port[seed].get("base", {})
            shared = sorted(set(theirs_by_budget) & set(ours_by_budget))
            if shared:
                judged = compare.judge_trees(
                    theirs_by_budget[shared[-1]], ours_by_budget[shared[-1]], tolerance=tolerance
                )
                agreement.teeth[judged.verdict] += 1

        for seed, table in ((table_seed, generated[table_seed]),):
            base = upstream[seed].get("base", {})
            again = upstream[seed].get("base-again", {})
            for budget, recording in base.items():
                if budget in again:
                    amplification.repeats += 1
                    if not _same_search(recording, again[budget]):
                        amplification.repeats_differing += 1
            if not base:
                break
            final = base[max(base)].routes
            for jitter in jitters:
                sensitivity = amplification.by_jitter[jitter]
                moved_arm = upstream[seed].get(arm_name(jitter), {})
                changed_here = False
                for budget, recording in base.items():
                    other = moved_arm.get(budget)
                    if other is None:
                        # The perturbed search ended sooner, so it has no run at
                        # this budget: its last one is the same search.
                        other = moved_arm[max(moved_arm)] if moved_arm else None
                    if other is None:
                        continue
                    # Some routes found, and not yet the ones the whole budget finds:
                    # the only state in which reordering can cost a route. Judged on
                    # the routes and not on how many, because `max_paths` caps the
                    # count while the search goes on changing which ones are kept.
                    partial = bool(recording.routes) and recording.routes != final
                    order = recording.expansions != other.expansions
                    routes = recording.routes != other.routes
                    sensitivity.budgets += 1
                    sensitivity.partial += partial
                    sensitivity.order_changed += order
                    sensitivity.graph_changed += recording.edges != other.edges
                    sensitivity.routes_changed += routes
                    sensitivity.routes_changed_while_partial += routes and partial
                    changed_here = changed_here or routes
                    if not table.shape.tie:
                        sensitivity.untied["budgets"] += 1
                        sensitivity.untied["order_changed"] += order
                        sensitivity.untied["routes_changed"] += routes
                sensitivity.tables_with_a_route_change += changed_here
        upstream_searches += len(raised) + sum(
            len(by_budget) for by_arm in upstream.values() for by_budget in by_arm.values()
        )
    amplification.partial = amplification.by_jitter[measured].partial

    return {
        "planner": planner.name,
        "seeds": [min(generated), max(generated)] if generated else [],
        "tables": len(generated),
        "tolerance": tolerance,
        "upstream_searches": upstream_searches,
        "agreement": agreement.as_json(),
        "amplification": amplification.as_json(),
    }


def _keep(
    agreement: Agreement,
    work: Path,
    where: str,
    request: dict[str, Any],
    judged: dict[str, Any] | None,
    refuted: list[str],
) -> None:
    if len(agreement.kept) >= KEPT:
        return
    stem = work / ("disagreement-" + where.replace("/", "-").replace(" ", "-"))
    request_path = stem.with_suffix(".port-request.json")
    request_path.write_text(json.dumps(request))
    kept: dict[str, Any] = {"search": where, "refuted": refuted, "request": str(request_path)}
    if judged is not None:
        judged_path = stem.with_suffix(".judged.json")
        judged_path.write_text(json.dumps(judged, indent=1, default=str))
        kept["judged"] = str(judged_path)
    agreement.kept.append(kept)
