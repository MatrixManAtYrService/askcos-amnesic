"""The crossing's own machinery, without nix, upstream or the port.

`askcos_verify.crossed` hands `fuzz.judge` worlds that came from a live search
instead of from a generator, and keeps running upstream until its perturbed
searches stop reaching molecules the world lacks. What is its own, and so what
is tested here: that a perturbation is a function of what it perturbs and not
of what else the world holds, that an unanswered question is read back
exactly, and that the loop tells a planner going its own way over identical
answers apart from a perturbed search reaching further.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from askcos_verify import crossed, fuzz

PLANNER = fuzz.PLANNERS["mcts"]


def result(outcome: str, score: float) -> dict[str, Any]:
    return {
        "outcome": outcome,
        "average_model_score": score,
        "precursor_score": -1.0 / score,
        "precursor_rank": 1,
        "model_metadata": [{"model_score": score, "normalized_model_score": score, "rank": 1}],
        "precursor_properties": {},
        "reaction_properties": {"canonical_reaction_smiles": f"{outcome}>>T", "plausibility": 0.9},
    }


def world() -> dict[str, Any]:
    return {
        "expansions": {"T": [result("A.B", 0.5), result("C", 0.25)], "A": [result("D", 2e-5)]},
        "price": {"T": {"ppg": 0.0, "properties": None}},
        "historian": {"T": {"as_reactant": 0, "as_product": 0}},
    }


def test_a_jitter_moves_scores_within_its_budget_and_nothing_else() -> None:
    base = world()
    moved = crossed.jittered(base, 1e-2)
    assert crossed.jittered(base, None) is base
    assert moved["price"] is base["price"]
    differing = 0
    for product, results in base["expansions"].items():
        for before, after in zip(results, moved["expansions"][product], strict=True):
            delta = after["average_model_score"] - before["average_model_score"]
            assert abs(delta) <= 1e-2
            differing += delta != 0
            assert after["outcome"] == before["outcome"]
            assert after["precursor_score"] == before["precursor_score"]
            assert after["model_metadata"][0]["model_score"] == pytest.approx(
                before["model_metadata"][0]["model_score"] + delta
            )
    assert differing


def test_a_jitter_never_takes_a_score_to_zero_or_below() -> None:
    # 2e-5 with a budget of 0.2: most draws would cross zero.
    for salt in range(40):
        one = {"expansions": {f"P{salt}": [result("D", 2e-5)]}, "price": {}, "historian": {}}
        after = crossed.jittered(one, 0.2)["expansions"][f"P{salt}"][0]["average_model_score"]
        assert after > 0


def test_a_world_that_grows_moves_what_it_already_held_identically() -> None:
    small = world()
    large = world()
    large["expansions"]["Z"] = [result("Y", 0.1)]
    large["expansions"]["T"].append(result("E", 0.05))
    a, b = crossed.jittered(small, 1e-3), crossed.jittered(large, 1e-3)
    assert a["expansions"]["A"] == b["expansions"]["A"]
    assert a["expansions"]["T"] == b["expansions"]["T"][:2]


def test_an_exact_tie_is_found_only_where_there_is_one() -> None:
    assert not crossed.has_exact_tie(world())
    tied = world()
    tied["expansions"]["T"][1]["average_model_score"] = 0.5
    assert crossed.has_exact_tie(tied)


def test_holes_are_read_back_exactly_as_python_wrote_them() -> None:
    awkward = "F/C=C\\F"
    lines = [
        {"id": "0/base", "holes": [f"expand_one({awkward!r})", "price('CC')"]},
        {"id": "0/jitter-0.2", "holes": ["historian(\"C'C\")"]},
        {"id": "1/base", "holes": []},
    ]
    found = crossed.holes_of(lines)
    assert found["0/base"] == {"expand_one": {awkward}, "price": {"CC"}}
    assert found["0/jitter-0.2"] == {"historian": {"C'C"}}
    assert "1/base" not in found
    with pytest.raises(fuzz.Broken):
        crossed.holes_of([{"id": "0/base", "holes": ["scscore('C')"]}])


def fake_upstream(reach: dict[str, list[str]]):
    """An upstream that, in arm `a`, needs every molecule of `reach[a]`."""
    calls = []

    def run(cases: list[dict[str, Any]], where: Path) -> list[dict[str, Any]]:
        calls.append(where.name)
        lines = []
        for case in cases:
            arm = case["id"].split("/")[1]
            missing = [m for m in reach.get(arm, []) if m not in case["world"]["expansions"]]
            # One at a time, as a real search meets them.
            lines.append({"id": case["id"], "holes": [f"expand_one({m!r})" for m in missing[:1]]})
        return lines

    return run, calls


def filler(asks: dict[str, list[str]]) -> dict[str, Any]:
    return {
        "expansions": {smiles: [] for smiles in asks["expand"]},
        "price": {smiles: {"ppg": 0.0, "properties": None} for smiles in asks["price"]},
    }


def test_a_perturbed_search_reaching_further_is_filled_in_and_is_not_a_finding(tmp_path: Path) -> None:
    upstream, calls = fake_upstream({"jitter-0.2": ["Q", "R"]})
    worlds = [world()]
    cases, _, covering = crossed.cover(PLANNER, worlds, ["T"], 5, [1e-4, 0.2], upstream, filler, tmp_path)
    assert covering["covered"] and covering["diverged"] == []
    assert [r["unanswered"] for r in covering["rounds"]] == [1, 1, 0]
    assert calls == ["round-0", "round-1", "round-2"]
    assert {"Q", "R"} <= set(worlds[0]["expansions"])
    assert worlds[0]["historian"]["Q"] == {"as_reactant": 0, "as_product": 0}
    # Every arm searches the filled-in world, the unperturbed one included.
    assert set(cases) == {"0/base", "0/base-again", "0/jitter-0.0001", "0/jitter-0.2"}
    assert all("Q" in case["world"]["expansions"] for case in cases.values())


def test_upstream_asking_for_more_over_the_ports_own_answers_is_a_finding(tmp_path: Path) -> None:
    upstream, _ = fake_upstream({"base": ["Q"]})
    _, _, covering = crossed.cover(PLANNER, [world()], ["T"], 5, [0.2], upstream, filler, tmp_path)
    assert covering["covered"]
    assert covering["diverged"] and "Q" in covering["diverged"][0]


def test_a_world_that_never_stops_growing_is_reported_as_uncovered(tmp_path: Path) -> None:
    upstream, calls = fake_upstream({"jitter-0.2": [f"M{i}" for i in range(50)]})
    _, _, covering = crossed.cover(PLANNER, [world()], ["T"], 5, [0.2], upstream, filler, tmp_path)
    assert not covering["covered"]
    assert len(calls) == crossed.ROUNDS


def test_the_live_search_is_asked_under_the_options_upstream_will_be() -> None:
    for planner in fuzz.PLANNERS.values():
        cases = crossed.live_cases(planner, ["T", "U"], 30)
        assert [c["id"] for c in cases] == ["0", "1"]
        flat = cases[0]["options"]
        assert flat["max_iterations"] == 30
        grouped = crossed.default_options(planner)
        for group in grouped.values():
            for name, value in group.items():
                if name == "exploration_weight" and not planner.weighted:
                    continue
                assert flat[name] == value


def test_a_price_upstream_asked_under_another_spelling_is_counted_and_is_not_a_finding(
    tmp_path: Path,
) -> None:
    def upstream(cases: list[dict[str, Any]], where: Path) -> list[dict[str, Any]]:
        return [
            {
                "id": case["id"],
                "holes": [] if "X" in case["world"]["price"] else ["price('X')", "historian('X')"],
            }
            for case in cases
        ]

    worlds = [world()]
    _, _, covering = crossed.cover(PLANNER, worlds, ["T"], 5, [0.2], upstream, filler, tmp_path)
    assert covering["covered"] and covering["diverged"] == []
    assert covering["respelled_by_upstream"] == 1
    assert "X" in worlds[0]["price"] and "X" in worlds[0]["historian"]


def test_reversing_ties_turns_round_exact_ties_and_nothing_else() -> None:
    def ranked(outcome: str, score: float, rank: int) -> dict[str, Any]:
        return {**result(outcome, score), "precursor_rank": rank}

    base = {
        **world(),
        "expansions": {
            "T": [ranked("A", 0.5, 1), ranked("B", 0.25, 2), ranked("C", 0.25, 3), ranked("D", 0.25, 4), ranked("E", 0.1, 5)],
            "A": [ranked("F", 0.5, 1), ranked("G", 0.4999999, 2)],
        },
    }
    turned = crossed.jittered(base, crossed.TIES)
    assert [r["outcome"] for r in turned["expansions"]["T"]] == ["A", "D", "C", "B", "E"]
    # Ranks belong to positions, and no score moved.
    assert [r["precursor_rank"] for r in turned["expansions"]["T"]] == [1, 2, 3, 4, 5]
    assert sorted(r["average_model_score"] for r in turned["expansions"]["T"]) == sorted(
        r["average_model_score"] for r in base["expansions"]["T"]
    )
    # A near tie is not a tie.
    assert turned["expansions"]["A"] == base["expansions"]["A"]
    assert crossed.tied_expansions(base) == 1
    assert fuzz.arm_name(crossed.TIES) != fuzz.arm_name(None)


def test_a_world_is_renamed_to_upstreams_spelling_and_its_answers_are_left_alone() -> None:
    held = {
        "expansions": {"old": [{"outcome": "old.B"}], "same": []},
        "price": {"old": 1.0},
        "historian": {},
    }
    moved = crossed.respell(held, {"old": "new", "same": "same", "gone": None})
    assert moved == ["old"]
    assert held["expansions"] == {"new": [{"outcome": "old.B"}], "same": []}
    assert held["price"] == {"new": 1.0}
    assert crossed.respell(held, {"new": "new"}) == []


def test_two_molecules_upstream_spells_as_one_is_not_papered_over() -> None:
    held = {"expansions": {"a": [{"outcome": "X"}], "b": [{"outcome": "Y"}]}}
    with pytest.raises(fuzz.Broken, match="different molecule"):
        crossed.respell(held, {"a": "b", "b": "b"})
