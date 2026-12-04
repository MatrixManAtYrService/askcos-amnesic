"""Upstream's planner over the port's own expansions.

`askcos_verify.fuzz` compares the two planners over generated tables: a few
reactions a molecule, scores drawn from a hash. That left one question open
and said so — the same comparison under a *real* model's answers, where an
expansion returns dozens of candidates with scores much closer together.

A live search by the port (`nix run .#live-search-run`) leaves a complete
recording of what its callees said: every expansion, with the port's own
chemistry, template model, filter and catalogue behind it. That recording has
the shape `nix/golden/search_in_process.py` takes as a world. So upstream's
planner can be run over it, in its own environment, on a laptop:

    the port's planner  x  the port's expansions     (the live search)
    upstream's planner  x  the port's expansions     (this)

The expansions are the same bytes on both sides, so a difference is the
planner's. It is the fuzz's comparison with the table replaced by reality.

**Upstream may ask for more than the port recorded**, and that is two
different things:

- with the scores as recorded and the same budget, it is a *finding*: the two
  planners went different ways over identical answers. Counted as `diverged`
  and never excused;
- with the scores moved (the amplification arms), it is expected — a search
  that reorders reaches molecules the other never did. The world has to cover
  them or the perturbed search is searching a smaller world, so the questions
  it could not answer are put to the live runtime (`live-world-run`) and
  upstream is run again, until nothing is missing.

**One arm moves no score.** A jitter of zero (`TIES`) reverses every run of
precursors that tie exactly, which is the one way two faithful builds of the
expansion are known to differ (`tie_reversed`). It is counted with the other
arms, under `0`.

Everything else is `fuzz.judge`: the same lenses at the same tolerance, the
same refusals to confirm what could not have failed.
"""

from __future__ import annotations

import ast
import itertools
import json
import re
import shutil
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

from askcos_verify import expander, fuzz, memo

#: How many times upstream is re-run while its perturbed searches are still
#: reaching molecules the world does not hold.
ROUNDS = 8

#: The "jitter" that moves no score and reverses every exact tie instead. Zero
#: because that is what it is as a perturbation of the scores, and because it
#: lets the arm ride through `fuzz.judge` beside the others: the same budgets,
#: the same counts, the same replay through the port.
TIES = 0.0

_HOLE = re.compile(r"^(expand_one|price|historian)\((.*)\)$", re.DOTALL)


def default_options(planner: fuzz.Planner) -> dict[str, dict[str, Any]]:
    """Upstream's own defaults, in upstream's two groups, with the clock out.

    Defaults rather than the fuzz's cuts: the point here is the search a user
    runs. `max_trees`, `max_paths` and `max_branching` are each exercised to
    the point of biting by the generated tables.
    """
    build: dict[str, Any] = {
        "max_depth": 5,
        "max_branching": 25,
        "max_trees": 500,
        "return_first": False,
        "termination_logic": {"and": ["buyable"]},
        "custom_buyables": [],
    }
    if planner.weighted:
        build["exploration_weight"] = 1.0
    else:
        build["use_value_network"] = False
    enumerate_paths = {
        "sorting_metric": "plausibility",
        "validate_paths": True,
        "max_paths": 200,
        "score_trees": False,
        "cluster_trees": False,
    }
    return {"build_tree": build, "enumerate_paths": enumerate_paths}


def live_cases(planner: fuzz.Planner, targets: list[str], budget: int) -> list[dict[str, Any]]:
    """What `live-search-run` is handed: one search a target, at the top budget."""
    options = fuzz.port_options(planner, default_options(planner), budget)
    return [
        {"id": str(index), "planner": planner.name, "target": target, "options": options}
        for index, target in enumerate(targets)
    ]


def world_of(request: dict[str, Any]) -> dict[str, Any]:
    """The part of a live search's recording that upstream's callees answer
    from. Canonical forms, ring counts and scores are left behind: upstream's
    own RDKit supplies the first two and nothing here asks for the third."""
    recording = request["recording"]
    return {
        "expansions": recording["expansions"],
        "price": recording["price"],
        "historian": recording["historian"],
    }


def jittered(world: dict[str, Any], jitter: float | None) -> dict[str, Any]:
    """The same world with each result's model score moved by up to `jitter`.

    Keyed on the product and the precursors, not on a position, so a world
    that later gains expansions moves the ones it already had identically.

    Only `average_model_score` and the scores in `model_metadata` move — the
    number each planner steers by. `precursor_score` and the order of the
    results are left as the port gave them: a model error of this size would
    move them too, and `askcos_verify.live` is where that is measured.

    A move that would take a score to zero or below is not made. Real scores
    reach 1e-5, an additive 1e-4 would cross zero, and a planner that takes a
    logarithm of the score has no answer there.
    """
    if jitter is None:
        return world
    if jitter == TIES:
        return tie_reversed(world)
    moved = expander.Jitter(model_score=jitter, plausibility=0.0, salt="crossed")
    expansions = {}
    for product, results in world["expansions"].items():
        out = []
        for result in results:
            offset = moved.offset(jitter, "score", product, result["outcome"])
            score = result["average_model_score"] + offset
            if not 0.0 < score <= 1.0:
                out.append(result)
                continue
            out.append(
                {
                    **result,
                    "average_model_score": score,
                    "model_metadata": [
                        {**meta, "model_score": meta["model_score"] + offset / len(result["model_metadata"])}
                        for meta in result["model_metadata"]
                    ],
                }
            )
        expansions[product] = out
    return {**world, "expansions": expansions}


def tie_reversed(world: dict[str, Any]) -> dict[str, Any]:
    """The same world with every run of exactly tied precursors turned round.

    What a different build of `rdchiral_cpp` does to an expansion, taken to
    its limit. One template's outcomes come back in the iteration order of a
    `std::unordered_set`, which is the C++ library's; outcomes that then tie
    exactly on `precursor_score` keep that order through upstream's stable
    sort (docs/equivalence/live_expand_one.md). So two faithful builds may
    differ by any permutation inside a run of equal scores and by nothing
    else. Reversal is the permutation that moves the most, and it is the same
    every time.

    Ranks stay with positions: the first of a run still carries the run's
    lowest `precursor_rank`.
    """
    expansions = {}
    for product, results in world["expansions"].items():
        out: list[dict[str, Any]] = []
        start = 0
        while start < len(results):
            end = start + 1
            while (
                end < len(results)
                and results[end]["precursor_score"] == results[start]["precursor_score"]
            ):
                end += 1
            run = results[start:end]
            ranks = [result["precursor_rank"] for result in run]
            out.extend(
                {**result, "precursor_rank": rank}
                for result, rank in zip(reversed(run), ranks, strict=True)
            )
            start = end
        expansions[product] = out
    return {**world, "expansions": expansions}


def tied_expansions(world: dict[str, Any]) -> int:
    """How many expansions hold a run that `tie_reversed` would turn round."""
    return sum(
        any(a["precursor_score"] == b["precursor_score"] for a, b in itertools.pairwise(results))
        for results in world["expansions"].values()
    )


def has_exact_tie(world: dict[str, Any]) -> bool:
    """Do two results of one expansion carry exactly the same model score?"""
    for results in world["expansions"].values():
        scores = [result["average_model_score"] for result in results]
        if len(set(scores)) != len(scores):
            return True
    return False


def holes_of(lines: list[dict[str, Any]]) -> dict[str, dict[str, set[str]]]:
    """What upstream asked and the world could not answer, by case id and kind."""
    out: dict[str, dict[str, set[str]]] = {}
    for line in lines:
        for hole in line["holes"]:
            match = _HOLE.match(hole)
            if not match:
                raise fuzz.Broken(f"{line['id']}: a hole this cannot read: {hole}")
            out.setdefault(line["id"], {}).setdefault(match.group(1), set()).add(
                ast.literal_eval(match.group(2))
            )
    return out


def merge(world: dict[str, Any], filled: dict[str, Any], zeros: set[str]) -> None:
    world["expansions"].update(filled.get("expansions", {}))
    world["price"].update(filled.get("price", {}))
    for smiles in zeros:
        # What the live search's own recording holds for every chemical: the
        # historian is not in this build.
        world["historian"].setdefault(smiles, {"as_reactant": 0, "as_product": 0})


def respell(world: dict[str, Any], canonical: dict[str, str | None]) -> list[str]:
    """Rename what the world answers about to upstream's spelling of it.

    The port's chemistry is RDKit 2021.03.5, which is what upstream's template
    service runs; upstream's planners pin 2026.3.6, and the two do not always
    write one molecule the same way (`O[C@H]1C=Cc2ccccc2[C@H]1O` against
    `O[C@@H]1c2ccccc2C=C[C@@H]1O`). In upstream's stack that costs nothing:
    the planner asks the expansion service by its own spelling and the service
    canonicalises what it is asked. A world keyed by the port's spelling would
    leave upstream's planner asking about a molecule the world holds under
    another name. So the keys move; the answers, which the planner respells
    for itself, stay as the port gave them. Returns what was renamed.
    """
    moved: list[str] = []
    for kind in ("expansions", "price", "historian"):
        held = world.get(kind, {})
        for smiles in sorted(held):
            theirs = canonical.get(smiles)
            if not theirs or theirs == smiles:
                continue
            if theirs in held and held[theirs] != held[smiles] and kind == "expansions":
                raise fuzz.Broken(
                    f"upstream's RDKit spells {smiles} as {theirs}, which the port expanded "
                    "as a different molecule"
                )
            held.setdefault(theirs, held[smiles])
            del held[smiles]
            if kind == "expansions":
                moved.append(smiles)
    return moved


Fill = Callable[[dict[str, list[str]]], dict[str, Any]]
Upstream = Callable[[list[dict[str, Any]], Path], list[dict[str, Any]]]


def cover(
    planner: fuzz.Planner,
    worlds: list[dict[str, Any]],
    targets: list[str],
    budget: int,
    jitters: list[float],
    upstream: Upstream,
    fill: Fill,
    work: Path,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Run upstream over every world and arm until no search is short of an
    answer. Returns the cases, upstream's lines from the last round, and what
    happened on the way."""
    options = default_options(planner)
    diverged: list[str] = []
    respelled = 0
    renamed_molecules: list[str] = []
    judged = False
    history: list[dict[str, int]] = []
    for round_ in range(ROUNDS):
        cases: dict[str, dict[str, Any]] = {}
        for index, (world, target) in enumerate(zip(worlds, targets, strict=True)):
            for arm, jitter in [("base", None), ("base-again", None), *((fuzz.arm_name(j), j) for j in jitters)]:
                cases[f"{index}/{arm}"] = {
                    "id": f"{index}/{arm}",
                    "target": target,
                    "options": options,
                    "world": jittered(world, jitter),
                    "sweep_to": budget,
                }
        lines = upstream(list(cases.values()), work / f"round-{round_}")
        holes = holes_of(lines)
        moved = 0
        for line in lines:
            index, arm = line["id"].split("/")
            if arm == "base" and "canonical" in line:
                renamed = respell(worlds[int(index)], line["canonical"])
                renamed_molecules.extend(renamed)
                moved += len(renamed)
        if moved:
            # This round's searches asked a world that held those molecules
            # under another name, so what they went on to ask says nothing.
            history.append({"round": round_, "searches": len(lines), "renamed": moved})
            continue
        if not judged:
            judged = True
            # Before anything is filled in: upstream, over exactly what the
            # port recorded and at budgets no larger, asked for more.
            for case_id, kinds in holes.items():
                if not case_id.endswith("/base"):
                    continue
                asked = sorted(kinds.get("expand_one", set()))
                if asked:
                    diverged.append(f"world {case_id.split('/')[0]}: upstream expanded {asked[:4]}")
                # A price or a history upstream asked for and the port did
                # not is not the planner choosing differently: both price a
                # precursor from what the expansion carried, by its canonical
                # SMILES, and ask only when that name is not there. So it is
                # upstream's RDKit spelling a precursor another way than the
                # port's did: upstream's planners pin RDKit 2026.3.6, the
                # port's chemistry is 2021.03.5 (see `respell`). Counted.
                respelled += len(kinds.get("price", set()) | kinds.get("historian", set()))
        asked_for = sum(len(v) for kinds in holes.values() for v in kinds.values())
        history.append({"round": round_, "searches": len(lines), "unanswered": asked_for})
        if not holes:
            return cases, lines, {
                "rounds": history,
                "diverged": diverged,
                "respelled_by_upstream": respelled,
                "renamed_to_upstreams_spelling": sorted(set(renamed_molecules)),
                "covered": True,
            }
        for index, world in enumerate(worlds):
            wanted: dict[str, set[str]] = {"expand_one": set(), "price": set(), "historian": set()}
            for case_id, kinds in holes.items():
                if case_id.split("/")[0] == str(index):
                    for kind, smiles in kinds.items():
                        wanted[kind] |= smiles
            if any(wanted.values()):
                filled = fill({"expand": sorted(wanted["expand_one"]), "price": sorted(wanted["price"])})
                merge(world, filled, wanted["historian"] | wanted["expand_one"])
    return cases, lines, {
        "rounds": history,
        "diverged": diverged,
        "respelled_by_upstream": respelled,
        "renamed_to_upstreams_spelling": sorted(set(renamed_molecules)),
        "covered": False,
    }


def measure(
    repo: Path,
    planner_name: str,
    targets: list[str],
    *,
    budget: int,
    jitters: list[float],
    measured: float,
    catalogue: Path,
    work: Path,
    jobs: int = 4,
) -> dict[str, Any]:
    """Search live, cross with upstream, and judge."""
    planner = fuzz.PLANNERS[planner_name]
    if measured not in jitters:
        raise fuzz.Broken(f"the measured jitter {measured:g} is not among those run ({jitters})")
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)

    given = work / "live.cases.jsonl"
    given.write_text("".join(json.dumps(case) + "\n" for case in live_cases(planner, targets, budget)))

    def search(out: Path) -> None:
        fuzz._nix_run(repo, "live-search-run", str(catalogue), str(given), str(out))  # noqa: SLF001
        asked = [json.loads(line) for line in (out / "requests.jsonl").read_text().splitlines()]
        failed = [targets[i] for i, request in enumerate(asked) if not request.get("recording")]
        if failed:
            said = (out / "answers.jsonl").read_text()[-1500:]
            raise fuzz.Broken(f"the live search failed for {failed}: {said}")

    if memo.on():
        live_out = memo.kept(
            "port-live-search",
            memo.digest(memo.producer(repo, "live-search-run"), catalogue, given.read_text()),
            search,
        )
    else:
        live_out = work / "live"
        search(live_out)
    requests = [json.loads(line) for line in (live_out / "requests.jsonl").read_text().splitlines()]
    worlds = [world_of(request) for request in requests]
    asked_live = [len(world["expansions"]) for world in worlds]

    def upstream(cases: list[dict[str, Any]], where: Path) -> list[dict[str, Any]]:
        if where.exists():
            shutil.rmtree(where)
        return list(fuzz.read_upstream(fuzz.record_upstream(repo, planner, cases, where, jobs)))

    fills = 0

    def fill(asks: dict[str, list[str]]) -> dict[str, Any]:
        nonlocal fills
        fills += 1
        asks_path, out_path = work / f"asks-{fills}.json", work / f"filled-{fills}.json"
        asks_path.write_text(json.dumps(asks))

        def answer(out: Path) -> None:
            fuzz._nix_run(repo, "live-world-run", str(catalogue), str(asks_path), str(out))  # noqa: SLF001

        if memo.on():
            out_path = memo.kept(
                "port-live-world",
                memo.digest(memo.producer(repo, "live-world-run"), catalogue, asks_path.read_text()),
                answer,
            )
        else:
            answer(out_path)
        return json.loads(out_path.read_text())

    cases, lines, covering = cover(planner, worlds, targets, budget, jitters, upstream, fill, work)
    if not covering["covered"]:
        raise fuzz.Broken(
            f"after {ROUNDS} rounds upstream's perturbed searches are still reaching molecules "
            f"the world does not hold: {covering['rounds']}"
        )
    stand_in = {
        index: types.SimpleNamespace(shape=types.SimpleNamespace(tie=has_exact_tie(world)))
        for index, world in enumerate(worlds)
    }
    report = fuzz.judge(
        planner,
        stand_in,  # type: ignore[arg-type]  (the judge reads `.shape.tie` and nothing else)
        cases,
        iter(lines),
        lambda asked: fuzz.replay_through_port(repo, planner, asked, work),
        jitters=jitters,
        measured=measured,
        work=work,
    )
    if covering["diverged"]:
        # Not left to the lenses: by the time they look, the world has been
        # filled in and the two arms may agree over the larger one.
        report["agreement"]["verdict"] = "refuted"
        report["agreement"]["why"] = (
            "over exactly what the port's search recorded, upstream's asked for more: "
            + "; ".join(covering["diverged"][:4])
        )
    return {
        "targets": targets,
        "budget": budget,
        "expansions_in_the_live_search": asked_live,
        "expansions_after_covering": [len(world["expansions"]) for world in worlds],
        "exact_ties": [has_exact_tie(world) for world in worlds],
        "expansions_with_tied_precursors": [tied_expansions(world) for world in worlds],
        "covering": covering,
        **report,
    }
