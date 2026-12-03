"""The in-process recorder's own pieces, without upstream's environment.

`nix/golden/search_in_process.py` runs inside a conda environment these tests
do not have, so the planner itself is not run here — `askcos-verify fuzz` is
what runs it. What can be checked anywhere is the part that decides whether a
recording is honest: the stand-in callees, which must hand upstream the world
as written every time and must say when they were asked something it does not
hold.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from askcos_verify import tables

RECORDER = Path(__file__).resolve().parents[2] / "nix/golden/search_in_process.py"


@pytest.fixture(scope="module")
def recorder():
    spec = importlib.util.spec_from_file_location("_search_in_process", RECORDER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_world_is_handed_over_as_written_however_the_planner_treats_it(recorder) -> None:
    table = tables.generate(1)
    world = recorder.World(tables.world(table))
    first = world.expand_one(table.target)
    # Upstream keeps these dicts on its nodes and appends to their lists.
    first[0]["model_metadata"].append("scribbled")
    first[0]["average_model_score"] = -1.0
    assert world.expand_one(table.target) == tables.world(table)["expansions"][table.target]
    assert world.asked == [table.target, table.target]
    assert world.holes == []


def test_a_question_the_world_does_not_hold_is_a_hole_and_not_an_answer(recorder) -> None:
    world = recorder.World(tables.world(tables.generate(1)))
    # The neutral answers upstream's own clients give when they fail, which is
    # exactly why they cannot be allowed to pass for answers here.
    assert world.expand_one("not-in-the-table") == []
    assert world.pricer("not-in-the-table") == (0.0, None)
    assert world.historian("not-in-the-table") == {"as_reactant": 0, "as_product": 0}
    assert world.holes == [
        "expand_one('not-in-the-table')",
        "price('not-in-the-table')",
        "historian('not-in-the-table')",
    ]


def test_a_client_the_port_refuses_cannot_be_reached_quietly(recorder) -> None:
    with pytest.raises(RuntimeError, match="pathway ranker"):
        recorder.Unreachable("pathway ranker")(trees=[])


def test_every_string_the_planner_could_canonicalise_is_listed(recorder) -> None:
    table = tables.generate(1)
    case = {"target": table.target, "world": tables.world(table)}
    strings = set(recorder.strings_of(case))
    assert table.target in strings
    for product, rows in table.reactions.items():
        assert product in strings
        for row in rows:
            assert row.outcome in strings
            assert set(row.precursors) <= strings


def test_both_planners_are_named_by_their_own_modules(recorder) -> None:
    assert recorder.PLANNERS == {
        "mcts": ("mcts_controller", "MCTS"),
        "retro_star": ("retro_star_controller", "RetroStar"),
    }
