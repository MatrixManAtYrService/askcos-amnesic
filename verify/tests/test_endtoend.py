"""The end-to-end comparison's arithmetic, without a stack or a search."""

from __future__ import annotations

import json

import pytest

from askcos_verify import crossed, endtoend, fuzz, trees


def recording(arm: str, routes: list[list[str]], seconds: float = 1.0) -> trees.Recording:
    reactions = sorted({r for route in routes for r in route})
    chemicals = sorted({s for r in reactions for s in r.replace(">>", ".").split(".")} | {"T"})
    return trees.Recording(
        arm=arm,
        target="T",
        options=trees.Options(max_iterations=5, expansion_time=3600, max_depth=5, max_branching=25),
        stats=trees.Stats(
            iterations=5,
            chemicals=len(chemicals),
            reactions=len(reactions),
            templates=0,
            paths=len(routes),
            build_seconds=seconds,
        ),
        nodes=[trees.Node(smiles=s, terminal=False) for s in chemicals + reactions],
        edges=[],
        routes=sorted(sorted(route) for route in routes),
        expansions=[],
    )


def test_the_same_routes_in_another_order_are_the_same() -> None:
    one = endtoend.compare(
        recording("upstream", [["A>>T"], ["B>>T", "C>>B"]]),
        recording("port", [["C>>B", "B>>T"], ["A>>T"]]),
    )
    assert one["same_routes"] and one["routes"] == {"both": 2, "only_upstream": 0, "only_port": 0}
    assert "examples" not in one


def test_a_route_one_arm_lacks_is_counted_on_its_side() -> None:
    one = endtoend.compare(
        recording("upstream", [["A>>T"], ["B>>T"]]), recording("port", [["A>>T"], ["D>>T"]])
    )
    assert not one["same_routes"]
    assert one["routes"] == {"both": 1, "only_upstream": 1, "only_port": 1}
    assert one["reactions"] == {"both": 1, "only_upstream": 1, "only_port": 1}
    assert one["examples"]["only_port"] == [["D>>T"]]


def test_the_summary_decides_only_where_a_route_was_found() -> None:
    none = endtoend.compare(recording("upstream", []), recording("port", []))
    same = endtoend.compare(recording("upstream", [["A>>T"]]), recording("port", [["A>>T"]]))
    other = endtoend.compare(recording("upstream", [["A>>T"]]), recording("port", [["B>>T"]]))

    assert endtoend.summarise({"T": {5: none}}, []).verdict == "undecided"
    agreed = endtoend.summarise({"T": {5: none, 10: same}}, [])
    assert agreed.verdict == "confirmed" and agreed.with_routes == 1 and agreed.searches == 2
    differed = endtoend.summarise({"T": {5: same, 10: other}, "U": {5: same}}, ["V (no answer)"])
    assert differed.verdict == "refuted"
    assert (differed.final_with_routes, differed.final_same_routes) == (2, 1)
    assert differed.targets == 3 and len(differed.differing) == 1
    json.dumps(differed.as_json(), allow_nan=False)


def test_a_search_the_clock_ended_is_set_aside() -> None:
    rushed = endtoend.compare(
        recording("upstream", [["A>>T"]], seconds=3600.0), recording("port", [["B>>T"]])
    )
    assert rushed["clock"] == ["upstream"]
    found = endtoend.summarise({"T": {5: rushed}}, [])
    assert found.by_the_clock == 1 and found.verdict == "undecided"


def test_the_gateway_is_asked_for_the_search_the_port_runs() -> None:
    planner = fuzz.PLANNERS["mcts"]
    options = crossed.default_options(planner)
    body = endtoend.gateway_request(
        "T", "bkms_metabolic", options["build_tree"], options["enumerate_paths"], 20
    )
    build = body["build_tree_options"]
    ported = fuzz.port_options(planner, options, 20)
    for name in ("max_depth", "max_branching", "max_trees", "exploration_weight", "max_iterations"):
        assert build[name] == ported[name]
    assert "termination_logic" not in build and build["buyable_logic"] == "and"
    backend = body["expand_one_options"]["retro_backend_options"][0]
    assert (backend["max_num_templates"], backend["max_cum_prob"]) == (100, 0.995)
    assert body["expand_one_options"]["retro_rerank_backend"] == "relevance_heuristic"
    with pytest.raises(ValueError, match="only buyability"):
        endtoend.gateway_request(
            "T", "m", {**options["build_tree"], "termination_logic": {"or": ["buyable"]}}, {}, 5
        )


def test_a_failure_upstream_carried_on_from_is_counted_from_the_mark(tmp_path):
    log = tmp_path / "mcts.log"
    log.write_text("An error occurred for ExpandOneAPI:\n")
    (tmp_path / "mongo.log").write_text("An error occurred\n")
    marks = endtoend.log_marks(tmp_path)
    assert endtoend.swallowed(tmp_path, marks) == {}
    with log.open("a") as handle:
        handle.write("Tree expansion complete.\nAn error occurred for ExpandOneAPI:\n")
    (tmp_path / "gateway.log").write_text("HTTPConnectionPool: Read timed out. (read timeout=100)\n")
    assert endtoend.swallowed(tmp_path, marks) == {
        "mcts: An error occurred": 1,
        "gateway: Read timed out": 1,
    }


def test_a_log_that_began_again_is_read_from_its_start(tmp_path):
    log = tmp_path / "expand_one.log"
    log.write_text("x" * 500)
    marks = endtoend.log_marks(tmp_path)
    log.write_text("An error occurred for RetroAPI:\n")
    assert endtoend.swallowed(tmp_path, marks) == {"expand_one: An error occurred": 1}


def test_no_clock_of_upstreams_bounds_the_search():
    body = endtoend.gateway_request(
        "CCO", "bkms_metabolic", {"termination_logic": {"and": ["buyable"]}}, {}, 5
    )
    assert body["build_tree_options"]["expansion_time"] == endtoend.NEVER
