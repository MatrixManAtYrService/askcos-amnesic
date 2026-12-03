"""The fuzz over generated tables, without nix, upstream or the port.

What is worth testing here is **the judging**: `askcos_verify.fuzz` reports
`confirmed` twice per run, and its docstring names four ways a run could say
that while measuring nothing. Each is a refusal in the code, and a refusal
nobody has seen fire is a comment. So these hand `fuzz.judge` two arms that
are neither upstream nor the port — a search small enough to break on purpose
— and break it each way in turn.

The stand-in search is not MCTS and is not meant to be. It expands
breadth-first, best score first, one chemical per iteration, and reports a
"route" for every reaction it reaches whose precursors are all buyable. That is
enough to have the three properties the judging reads: it is a function of
its inputs, its order depends on the scores, and its routes appear across
budgets rather than all at once.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from askcos_verify import fuzz, tables

SEEDS = list(range(5))
JITTERS = [1e-4, 0.3]
PLANNER = fuzz.PLANNERS["mcts"]


def toy_search(case: dict[str, Any], budget: int, *, blind: bool = False) -> dict[str, Any]:
    """A search in upstream's answer shape. `blind` ignores the scores, which
    is a search no perturbation can move."""
    world = case["world"]
    named = set(case["options"]["build_tree"]["custom_buyables"])

    def buyable(smiles: str) -> bool:
        return bool(world["price"][smiles]["ppg"]) or smiles in named

    nodes: dict[str, dict[str, Any]] = {}

    def chemical(smiles: str) -> None:
        nodes.setdefault(
            smiles,
            {
                "smiles": smiles,
                "terminal": buyable(smiles) and smiles != case["target"],
                "purchase_price": world["price"][smiles]["ppg"],
            },
        )

    links, pathways, uuids, asked = [], [], {"root": case["target"]}, []
    chemical(case["target"])
    queue, done = [case["target"]], set()
    while queue and len(asked) < budget:
        product = queue.pop(0)
        if product in done or nodes[product]["terminal"]:
            continue
        done.add(product)
        asked.append(product)
        results = world["expansions"][product]
        if not blind:
            results = sorted(results, key=lambda r: -r["average_model_score"])
        for result in results:
            if result["outcome"] == tables.UNREADABLE:
                continue
            reaction = result["reaction_properties"]["canonical_reaction_smiles"]
            if reaction in nodes:
                continue
            nodes[reaction] = {
                "smiles": reaction,
                "rxn_score_from_model": result["average_model_score"],
                "plausibility": result["reaction_properties"]["plausibility"],
            }
            links.append({"source": product, "target": reaction})
            precursors = result["outcome"].split(".")
            for precursor in precursors:
                chemical(precursor)
                links.append({"source": reaction, "target": precursor})
                queue.append(precursor)
            if all(buyable(p) for p in precursors):
                label = f"r{len(uuids)}"
                uuids[label] = reaction
                pathways.append([{"source": "root", "target": label}])
    reactions = sum(1 for smiles in nodes if ">>" in smiles)
    return {
        "uds": {"node_dict": nodes, "graph": links, "pathways": pathways, "uuid2smiles": uuids},
        "stats": {
            "total_iterations": len(asked),
            "total_chemicals": len(nodes) - reactions,
            "total_reactions": reactions,
            "total_templates": reactions,
            "total_paths": len(pathways),
            "build_time": 0.0,
            "path_time": 0.0,
        },
    } | {"_asked": asked}


def upstream_lines(cases: dict[str, dict[str, Any]], *, blind: bool = False, flaky: bool = False):
    """What the recorder would write: each case at its top budget, then below."""
    for case in cases.values():
        top = toy_search(case, case["sweep_to"], blind=blind)
        used = top["stats"]["total_iterations"]
        strings = set(case["world"]["expansions"])
        for results in case["world"]["expansions"].values():
            for result in results:
                strings.add(result["outcome"])
                strings.update(result["outcome"].split("."))
        canonical = {s: (None if tables.UNREADABLE in s else s) for s in strings}
        for index, budget in enumerate([case["sweep_to"], *range(1, used)]):
            result = top if not index else toy_search(case, budget, blind=blind)
            asked = result.pop("_asked")
            if flaky and case["id"].endswith("-again") and budget == 2:
                asked = asked[::-1]
            line = {
                "id": case["id"],
                "budget": budget,
                "outcome": "searched",
                "result": result,
                "asked": asked,
                "holes": [],
            }
            if not index:
                line |= {"canonical": canonical, "rings": {}}
            yield line


def replay(requests: list[dict[str, Any]], *, blind: bool = False) -> list[dict[str, Any]]:
    """The other arm: the same search, run from the request the port is handed."""
    out = []
    for request in requests:
        case = {
            "target": request["target"],
            "world": request["recording"],
            "options": {"build_tree": request["options"]},
        }
        result = toy_search(case, request["options"]["max_iterations"], blind=blind)
        asked = result.pop("_asked")
        out.append(
            {"outcome": "searched", "target": request["target"], "payload": result, "asked": asked}
        )
    return out


def judged(tmp_path: Path, lines, replayer=replay) -> dict[str, Any]:
    generated, cases = fuzz.cases_for(PLANNER, SEEDS, JITTERS, 25)
    return fuzz.judge(
        PLANNER,
        generated,
        cases,
        lines(cases),
        replayer,
        jitters=JITTERS,
        measured=JITTERS[0],
        work=tmp_path,
    )


def test_two_arms_that_are_the_same_search_are_confirmed(tmp_path: Path) -> None:
    report = judged(tmp_path, upstream_lines)
    agreement = report["agreement"]
    assert agreement["verdict"] == "confirmed", agreement["why"]
    assert agreement["disagreed"] == 0 and agreement["searches"] > 30
    # Every lens decided something, and the control refuted.
    assert all(counts.get("confirmed") for counts in agreement["lenses"].values())
    assert agreement["teeth"].get("refuted")


def test_the_stand_in_is_sensitive_enough_to_be_a_test(tmp_path: Path) -> None:
    # Without this the next three tests could pass over a search that never
    # had a partial budget or a movable order.
    amplification = judged(tmp_path, upstream_lines)["amplification"]
    control = amplification["by_jitter"]["0.3"]
    assert control["partial"] > 0
    assert control["routes_changed"] > 0
    assert amplification["verdict"] in ("confirmed", "refuted")
    assert amplification["upstream_repeats"] > 0
    assert amplification["upstream_repeats_differing"] == 0


def test_an_arm_that_drops_an_edge_is_refuted_and_the_evidence_is_kept(tmp_path: Path) -> None:
    def lossy(requests):
        answers = replay(requests)
        for answer in answers:
            graph = answer["payload"]["uds"]["graph"]
            if len(graph) > 3:
                graph.pop()
        return answers

    agreement = judged(tmp_path, upstream_lines, lossy)["agreement"]
    assert agreement["verdict"] == "refuted"
    assert agreement["disagreed"] > 0
    assert 0 < len(agreement["kept"]) <= fuzz.KEPT
    kept = agreement["kept"][0]
    assert any(line.startswith("joins") for line in kept["refuted"])
    # The request is whole: it can be handed straight to the port's runner.
    request = json.loads(Path(kept["request"]).read_text())
    assert {"target", "options", "recording"} <= set(request)
    assert Path(kept["judged"]).exists()


def test_an_arm_that_moves_a_score_past_tolerance_is_refuted(tmp_path: Path) -> None:
    def nudged(requests):
        answers = replay(requests)
        for answer in answers:
            for node in answer["payload"]["uds"]["node_dict"].values():
                if "rxn_score_from_model" in node:
                    node["rxn_score_from_model"] += 1e-6
        return answers

    agreement = judged(tmp_path, upstream_lines, nudged)["agreement"]
    assert agreement["verdict"] == "refuted"
    assert agreement["lenses"]["tree-scores"].get("refuted")
    assert agreement["lenses"]["explored"].get("confirmed")


def test_a_crash_is_a_disagreement_and_what_follows_it_is_counted_apart(tmp_path: Path) -> None:
    def crashing(requests):
        answers = replay(requests)
        dead = {"outcome": "unreadable_request", "target": "", "why": "unreachable"}
        return answers[:10] + [dict(dead) for _ in answers[10:]]

    agreement = judged(tmp_path, upstream_lines, crashing)["agreement"]
    assert agreement["verdict"] == "refuted"
    # One finding per table: each table is replayed by a process of its own,
    # so a trap costs the rest of that table and not the rest of the run.
    assert agreement["disagreed"] == len(SEEDS)
    assert agreement["agreed"] == 10 * len(SEEDS)
    assert agreement["not_compared_after_a_crash"] == agreement["searches"] - 11 * len(SEEDS)
    assert "unreachable" in agreement["kept"][0]["refuted"][0]


def test_a_request_with_a_hole_is_a_fault_and_not_a_finding(tmp_path: Path) -> None:
    def short(requests):
        answers = replay(requests)
        answers[3] = {"outcome": "incomplete", "target": "", "missing": ["price('CCO')"]}
        return answers

    agreement = judged(tmp_path, upstream_lines, short)["agreement"]
    assert agreement["verdict"] == "undecided"
    assert agreement["disagreed"] == 0
    assert "price('CCO')" in agreement["faults"][0]


def test_a_search_nothing_can_move_leaves_amplification_undecided(tmp_path: Path) -> None:
    # The dead probe: no jitter, however large, changes a blind search, so a
    # zero at the measured budget says nothing and must not be reported as
    # insensitivity.
    report = judged(
        tmp_path,
        lambda cases: upstream_lines(cases, blind=True),
        lambda requests: replay(requests, blind=True),
    )
    amplification = report["amplification"]
    assert amplification["by_jitter"]["0.3"]["routes_changed"] == 0
    assert amplification["verdict"] == "undecided"
    assert "cannot see" in amplification["why"]


def test_an_upstream_that_differs_from_itself_refutes_before_anything_else(tmp_path: Path) -> None:
    amplification = judged(tmp_path, lambda cases: upstream_lines(cases, flaky=True))[
        "amplification"
    ]
    assert amplification["verdict"] == "refuted"
    assert amplification["upstream_repeats_differing"] > 0
    assert "differed from itself" in amplification["why"]


def test_a_table_upstream_spells_differently_is_refused(tmp_path: Path) -> None:
    def respelled(cases):
        for line in upstream_lines(cases):
            if "canonical" in line:
                line["canonical"] = {k: (v and v + "C") for k, v in line["canonical"].items()}
            yield line

    with pytest.raises(fuzz.Broken, match="does not spell"):
        judged(tmp_path, respelled)


def test_the_port_is_asked_under_the_options_upstream_was() -> None:
    table = tables.generate(3)
    for planner in fuzz.PLANNERS.values():
        options = fuzz.options_for(table, planner)
        flat = fuzz.port_options(planner, options, 7)
        assert flat["max_iterations"] == 7
        assert "expansion_time" not in flat
        for group in options.values():
            for name, value in group.items():
                assert flat[name] == value
        # Retro*'s controller never reads an exploration weight and its port
        # refuses one; MCTS's reads it on every selection.
        assert ("exploration_weight" in flat) == planner.weighted
        assert fuzz.tree_options(options, 7).custom_buyables == list(table.named)


def test_a_perturbed_case_moves_scores_and_nothing_else() -> None:
    table = tables.generate(5)
    base = fuzz.case_for(table, PLANNER, None, False, 40)
    moved = fuzz.case_for(table, PLANNER, 1e-4, False, 40)
    assert base["id"] == "5/base" and moved["id"] == "5/jitter-0.0001"
    assert base["options"] == moved["options"]
    assert base["world"]["price"] == moved["world"]["price"]
    stripped = copy.deepcopy(moved["world"]["expansions"])
    differing = 0
    for product, results in stripped.items():
        for result, original in zip(results, base["world"]["expansions"][product], strict=True):
            differing += result["average_model_score"] != original["average_model_score"]
            assert abs(result["average_model_score"] - original["average_model_score"]) <= 1e-4
            assert result["outcome"] == original["outcome"]
            assert (
                result["reaction_properties"]["plausibility"]
                == original["reaction_properties"]["plausibility"]
            )
    assert differing
