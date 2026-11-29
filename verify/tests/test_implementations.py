"""Is an implementation equivalent to itself?

The answer is known before the test runs, which is the point: a `no` here
cannot be a difference between implementations, so it is a bug in the harness.
That makes this suite the one place where the harness is the thing under test
rather than the thing doing the testing — and the harness has been the source
of every fault found so far today (two node fields that were constants, a
`routes` claim comparing two empty lists, a Mongo that remembered a catalogue
nobody asked for, a comparison with no input guard at all).

It runs against `Replay`, so it needs no fermenter, no Mongo and no network,
and it runs in milliseconds. The expensive version of the same question —
upstream against upstream, through the same dispatch — is `tree_search_matches`
on the box.
"""

from __future__ import annotations

import dataclasses
import json

import pytest
from test_trees import OPTIONS, TARGET, recording

from askcos_verify import compare, implementations, trees


def replay(name: str = "replay") -> implementations.Replay:
    return implementations.Replay(recording(name), name)


def run(a: implementations.Searcher, b: implementations.Searcher, options=None):
    """Both arms through one interface, as a real comparison would do it."""
    options = OPTIONS if options is None else options
    return compare.judge_trees(a.search(TARGET, options), b.search(TARGET, options))


def test_an_implementation_is_equivalent_to_itself() -> None:
    # The whole exercise, in one line. Two instances, one behind each arm,
    # each rebuilding its answer from JSON so no object is shared.
    judged = run(replay("left"), replay("right"))
    assert judged.verdict == "confirmed"
    # Every claim, not just the overall verdict: five lenses plus the score
    # comparison, which is judged separately because it compares by delta.
    names = [j.lens for j in judged.judgements]
    assert names == [lens.name for lens in compare.TREE_LENSES] + ["tree-scores"]
    assert all(j.verdict == "confirmed" for j in judged.judgements)


def test_the_same_implementation_twice_is_not_the_same_object() -> None:
    """Why the answer is rebuilt rather than handed back.

    A comparison shown two references to one recording confirms whatever it is
    asked, and would confirm it even if every lens were broken. This is the
    test that the suite above is not that.
    """
    one = replay()
    first, second = one.search(TARGET, OPTIONS), one.search(TARGET, OPTIONS)
    assert first is not second
    assert first.nodes is not second.nodes
    assert first.model_dump() == second.model_dump()


def test_the_suite_can_say_no() -> None:
    # "Equivalent to itself" is evidence only if the same machinery can refuse.
    moved = implementations.perturbed(recording("moved"))
    judged = run(replay("left"), moved)
    assert judged.verdict == "refuted"


def test_every_lens_is_load_bearing_for_some_difference() -> None:
    """No lens may be incapable of refusing.

    Three faults today were a claim that agreed because what it compared could
    not vary. A lens that cannot be made to refute is that fault, waiting:
    it reports `confirmed` for ever and reads as evidence. Each perturbation
    below is the smallest change that should reach exactly one lens.
    """
    base = recording("base")

    def judged_with(**changes):
        other = base.model_copy(update={"arm": "other", **changes})
        return {
            j.lens: j.verdict
            for j in compare.judge_trees(
                replay("base").search(TARGET, OPTIONS),
                implementations.Replay(other, "other").search(TARGET, OPTIONS),
            ).judgements
        }

    # explored: one node stopped at a different price.
    nodes = [n.model_copy(update={"ppg": 99.0}) if n.ppg else n for n in base.nodes]
    assert judged_with(nodes=nodes)["explored"] == "refuted"

    # joins: an edge that goes somewhere else.
    edges = [tuple(base.edges[0])[:1] + ("CCO",), *base.edges[1:]]
    assert judged_with(edges=edges)["joins"] == "refuted"

    # routes: a route that was not enumerated.
    assert judged_with(routes=[*base.routes, ["CCO>>CCC"]])["routes"] == "refuted"

    # totals: upstream's own counts, moved.
    assert judged_with(stats=base.stats.model_copy(update={"paths": base.stats.paths + 1}))["totals"] == "refuted"

    # asked: a question the other arm did not ask.
    assert judged_with(expansions=[*base.expansions, "CCO"])["asked"] == "refuted"

    # scores: a reaction score outside the tolerance.
    scored = [n.model_copy(update={"model_score": 0.5}) if n.model_score else n for n in base.nodes]
    assert judged_with(nodes=scored)["tree-scores"] == "refuted"


def test_a_replay_refuses_a_target_it_was_not_made_for() -> None:
    # A mock that answers anything hides the mistake this layer exists to
    # prevent: two arms asked different questions, agreeing, reported as
    # evidence.
    with pytest.raises(implementations.Mismatch, match="was asked"):
        replay().search("CCO", OPTIONS)


def test_a_replay_refuses_inputs_it_was_not_made_for() -> None:
    deeper = trees.Options(**{**dict(OPTIONS), "max_depth": OPTIONS.max_depth + 1})
    with pytest.raises(implementations.Mismatch, match="other inputs"):
        replay().search(TARGET, deeper)


def test_the_live_implementation_runs_through_the_same_path() -> None:
    """`Live` is not exercised against a server here — what is checked is that
    the dispatch hands it the arm name and the inputs, so a recording made
    through it is labelled by implementation and not by accident."""
    asked = {}

    def ask(target, options):
        asked["target"], asked["options"] = target, options
        return json.loads(recording("ignored").model_dump_json())

    def build(payload, arm, target, options):
        return trees.Recording.model_validate({**payload, "arm": arm})

    live = implementations.Live(ask=ask, build=build, name="upstream")
    out = live.search(TARGET, OPTIONS)
    assert asked["target"] == TARGET and asked["options"] == OPTIONS
    assert out.arm == "upstream"
    assert dataclasses.replace(live, name="ported").search(TARGET, OPTIONS).arm == "ported"
