"""The port's arm of the tree-search comparison, without a fermenter.

What is worth testing here is **the request**, not the search: the search is
`modules/mcts`'s and has its own thirty tests and a build-time check over the
same table. The request is where the two arms could be handed different
things, which is the one mistake a comparison cannot survive — it would agree
or disagree and neither would mean anything.

So these run over `verify/golden/tree_fixed_expander.json`, a real recording
of upstream's own search, and ask whether the request built from it covers
every question the port will go on to ask.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import pytest

from askcos_verify import expander, searches, trees

GOLDEN = Path(__file__).resolve().parents[2] / "verify/golden/tree_fixed_expander.json"


@dataclasses.dataclass(frozen=True)
class FakeCall:
    """An `expander.Call` without the server around it."""

    smiles: str
    results: int
    answered: tuple[dict[str, object], ...]


def table_calls(asked: list[str]) -> list[FakeCall]:
    """What the table would have answered, for the molecules it was asked."""
    out = []
    for smiles in asked:
        answered = expander.outcomes(smiles)
        out.append(FakeCall(smiles, len(answered), tuple(answered)))
    return out


@pytest.fixture
def golden() -> trees.Recording:
    return trees.read(GOLDEN)


def request_for(recording: trees.Recording) -> dict:
    prices = {
        node.smiles: (node.ppg or 0.0) for node in recording.nodes if ">>" not in node.smiles
    }
    history = {smiles: {"as_reactant": 0, "as_product": 0} for smiles in prices}
    return searches.request_from(
        recording,
        table_calls(recording.expansions),
        node_prices=prices,
        node_history=history,
    )


def test_the_request_covers_every_expansion_upstream_asked_for(golden: trees.Recording) -> None:
    request = request_for(golden)
    assert sorted(request["recording"]["expansions"]) == sorted(set(golden.expansions))


def test_every_chemical_in_upstreams_tree_has_a_price_and_a_history(
    golden: trees.Recording,
) -> None:
    # The port prices and looks up the history of every chemical it creates,
    # so a recording short of one would come back `incomplete` — a hole, not a
    # finding, and a wasted run.
    request = request_for(golden)
    chemicals = {node.smiles for node in golden.nodes if ">>" not in node.smiles}
    assert chemicals <= set(request["recording"]["price"])
    assert chemicals <= set(request["recording"]["historian"])


def test_the_options_carry_upstreams_defaults_as_well_as_the_run_s(
    golden: trees.Recording,
) -> None:
    request = request_for(golden)
    options = request["options"]
    assert options["max_iterations"] == golden.options.max_iterations
    assert options["max_depth"] == golden.options.max_depth
    assert options["max_branching"] == golden.options.max_branching
    assert options["custom_buyables"] == list(golden.options.custom_buyables)
    # And the knobs `trees.Options` does not carry, which `inputs_differ`
    # cannot see and so would never refuse a mismatch of.
    for name, value in searches.UPSTREAM_DEFAULTS.items():
        assert options[name] == value


def test_the_scores_in_the_request_are_the_table_s_own_answers(
    golden: trees.Recording,
) -> None:
    request = request_for(golden)
    aspirin = request["recording"]["expansions"][golden.target]
    assert [result["average_model_score"] for result in aspirin] == [0.9, 0.45]
    # And the reaction key MCTS stores its nodes under is the expander's
    # string, which is what makes two expansions rejoin.
    keys = {result["reaction_properties"]["canonical_reaction_smiles"] for result in aspirin}
    assert keys <= {node.smiles for node in golden.nodes}


def test_a_jittered_table_is_recorded_as_it_answered() -> None:
    # The perturbed arm's whole point is that the port replays the *moved*
    # scores. A request built by asking the table again, unjittered, would
    # compare two different inputs and call the difference the search's.
    jitter = expander.Jitter(salt="perturbed")
    moved = expander.outcomes("CC(=O)Oc1ccccc1C(=O)O", jitter=jitter)
    plain = expander.outcomes("CC(=O)Oc1ccccc1C(=O)O")
    assert moved[0]["average_model_score"] != plain[0]["average_model_score"]
    calls = [FakeCall("CC(=O)Oc1ccccc1C(=O)O", len(moved), tuple(moved))]
    recorded = searches.expansions_from(calls)
    assert (
        recorded["CC(=O)Oc1ccccc1C(=O)O"][0]["average_model_score"]
        == moved[0]["average_model_score"]
    )


def test_two_different_answers_to_one_question_cannot_be_recorded() -> None:
    first = expander.outcomes("Oc1ccccc1")
    second = expander.outcomes("Oc1ccccc1", jitter=expander.Jitter())
    calls = [
        FakeCall("Oc1ccccc1", len(first), tuple(first)),
        FakeCall("Oc1ccccc1", len(second), tuple(second)),
    ]
    with pytest.raises(searches.Short, match="two different ways"):
        searches.expansions_from(calls)


def test_a_table_whose_strings_are_not_canonical_is_refused(
    golden: trees.Recording,
) -> None:
    # The recording claims upstream's canonicalisation was the identity on
    # these strings, and the claim is checked against upstream's own tree
    # rather than assumed. A fragment the tree does not hold means the claim
    # is false and the recording cannot say what the answer was.
    expansions = {
        "CC(=O)Oc1ccccc1C(=O)O": [
            {
                "outcome": "C1=CC=CC=C1",  # benzene, spelled the way RDKit does not
                "reaction_properties": {"canonical_reaction_smiles": "x>>y"},
            }
        ]
    }
    with pytest.raises(searches.Short, match="not the identity"):
        searches.canonical_identity(expansions, golden.nodes)


def test_the_port_refuses_a_search_it_was_not_handed(golden: trees.Recording) -> None:
    port = searches.Ported(
        request=request_for(golden), work=Path("/tmp"), repo=Path("/tmp")  # noqa: S108
    )
    with pytest.raises(searches.Short, match="asked for"):
        port.search("CCO", golden.options)


def test_a_hole_in_the_recording_is_reported_as_a_hole_not_a_difference(
    golden: trees.Recording, monkeypatch: pytest.MonkeyPatch
) -> None:
    port = searches.Ported(
        request=request_for(golden), work=Path("/tmp"), repo=Path("/tmp")  # noqa: S108
    )
    monkeypatch.setattr(
        type(port),
        "answer",
        lambda _self: {"outcome": "incomplete", "missing": ['price("CCO")']},
    )
    with pytest.raises(searches.Short, match="did not cover"):
        port.search(golden.target, golden.options)


def test_a_refusal_from_the_port_is_reported_with_its_reason(
    golden: trees.Recording, monkeypatch: pytest.MonkeyPatch
) -> None:
    port = searches.Ported(
        request=request_for(golden), work=Path("/tmp"), repo=Path("/tmp")  # noqa: S108
    )
    monkeypatch.setattr(
        type(port),
        "answer",
        lambda _self: {"outcome": "refused", "why": "scoring pathways is not implemented"},
    )
    with pytest.raises(searches.Short, match="scoring pathways"):
        port.search(golden.target, golden.options)


def test_the_port_s_answer_becomes_a_recording_the_same_reader_built(
    golden: trees.Recording, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The port answers in upstream's own payload shape, so `trees.from_response`
    # reads both arms. This is that claim, with a payload assembled by hand
    # from the golden tree: one reader, two arms, and a difference that cannot
    # be the reader's.
    payload = {
        "uds": {
            "node_dict": {
                node.smiles: {
                    "smiles": node.smiles,
                    "type": "reaction" if ">>" in node.smiles else "chemical",
                    **({} if ">>" in node.smiles else {"terminal": node.terminal}),
                    **({} if node.ppg is None else {"purchase_price": node.ppg}),
                    **({} if node.model_score is None else {"rxn_score_from_model": node.model_score}),
                    **({} if node.plausibility is None else {"plausibility": node.plausibility}),
                }
                for node in golden.nodes
            },
            "graph": [{"source": source, "target": target} for source, target in golden.edges],
            "uuid2smiles": {},
            "pathways": [],
        },
        "stats": {
            "total_iterations": golden.stats.iterations,
            "total_chemicals": golden.stats.chemicals,
            "total_reactions": golden.stats.reactions,
            "total_templates": golden.stats.templates,
            "total_paths": 0,
        },
    }
    port = searches.Ported(
        request=request_for(golden), work=Path("/tmp"), repo=Path("/tmp")  # noqa: S108
    )
    monkeypatch.setattr(
        type(port),
        "answer",
        lambda _self: {
            "outcome": "searched",
            "payload": payload,
            "asked": list(golden.expansions),
        },
    )
    replayed = port.search(golden.target, golden.options)
    assert replayed.arm == "port"
    assert [node.smiles for node in replayed.nodes] == [node.smiles for node in golden.nodes]
    assert replayed.edges == golden.edges
    assert replayed.expansions == golden.expansions
    # Nothing about the port's own clock, because it has none: `bound` then
    # reads the iteration count rather than the wall clock, and
    # `stopped_by_the_clock` is false by construction.
    assert replayed.stats.build_seconds is None
    assert not replayed.stopped_by_the_clock


def test_the_request_is_json_a_runner_can_hand_over(golden: trees.Recording) -> None:
    text = json.dumps(request_for(golden))
    assert json.loads(text)["target"] == golden.target


# -- the Retro* planner's request --------------------------------------------


def retro_request_for(recording: trees.Recording) -> dict:
    prices = {
        node.smiles: (node.ppg or 0.0) for node in recording.nodes if ">>" not in node.smiles
    }
    history = {smiles: {"as_reactant": 0, "as_product": 0} for smiles in prices}
    molecules = searches.molecules_of(expander.TABLE, recording.target)
    return searches.retro_star_request_from(
        recording,
        table_calls(list(expander.TABLE)),
        node_prices=prices,
        node_history=history,
        canonical={smiles: smiles for smiles in molecules},
        rings={smiles: 1 for smiles in molecules if "." not in smiles},
    )


def test_the_retro_star_request_carries_a_ring_count_for_every_chemical(
    golden: trees.Recording,
) -> None:
    """`number_of_rings` is upstream's default value function, it is asked for
    once per occurrence of a chemical, and it initialises that chemical's
    reaction number — so a recording short of one would come back
    `incomplete` and the run would be wasted."""
    request = retro_request_for(golden)
    chemicals = {node.smiles for node in golden.nodes if ">>" not in node.smiles}
    assert chemicals <= set(request["recording"]["rings"])


def test_the_retro_star_request_does_not_offer_an_exploration_weight(
    golden: trees.Recording,
) -> None:
    """It is in upstream's `BuildTreeOptions` for this planner and its
    controller never reads it: MCTS's knob, left in a shared options model.
    Accepting one would be accepting an input that decides nothing, which is
    how a comparison comes to look better posed than it is."""
    request = retro_request_for(golden)
    assert "exploration_weight" not in request["options"]
    assert request["options"]["use_value_network"] is False


def test_the_retro_star_request_records_canonicalisation_rather_than_deriving_it(
    golden: trees.Recording,
) -> None:
    """MCTS's `canonicalize_smiles` returns `""` for what RDKit cannot read and
    its caller skips the precursor, so that comparison can *derive* the
    identity and check it. This planner's raises, so a `null` is a real answer
    the port has to refuse on — and a derived identity cannot express one."""
    request = retro_request_for(golden)
    # The joined outcomes are canonicalised as whole strings, not just the
    # fragments: upstream canonicalises the outcome and then splits it.
    assert f"{'CC(=O)O'}.{'O=C(O)c1ccccc1O'}" in request["recording"]["canonical"]


def test_the_molecules_a_ring_recording_needs_cover_the_table(
    golden: trees.Recording,
) -> None:
    molecules = searches.molecules_of(expander.TABLE, golden.target)
    # Every product, every precursor, every joined outcome, and the target.
    assert golden.target in molecules
    assert "c1ccccc1" in molecules
    assert "CC(=O)O.O=C(O)c1ccccc1O" in molecules
    # Sorted and duplicate-free, so a stage keyed on it is keyed on content.
    assert list(molecules) == sorted(set(molecules))


def test_the_two_planners_requests_are_told_apart_by_their_runner(
    golden: trees.Recording,
) -> None:
    """One `Ported`, two runners, because the planners answer in the same
    shape and differ in nothing this class does."""
    mcts = searches.Ported(
        request=request_for(golden), work=Path("/tmp"), repo=Path("/tmp")  # noqa: S108
    )
    retro = searches.Ported(
        request=retro_request_for(golden),
        work=Path("/tmp"),  # noqa: S108
        repo=Path("/tmp"),  # noqa: S108
        runner="retro-star-run",
    )
    assert mcts.runner == "mcts-run"
    assert retro.runner == "retro-star-run"


# -- the gateway's cache, which both arms have to be measured through --------


def test_a_repeated_ask_is_one_request_as_far_as_the_expander_is_concerned() -> None:
    """Run 57's finding. The gateway memoises expand-one answers, so a planner
    that asks about one chemical twice has its second request answered from
    Mongo and the expander never sees it. The port has no gateway in front of
    it, so without this the two arms record different things."""
    asked = ["A", "B", "C", "B", "C"]
    assert searches.through_the_gateway_cache(asked) == ["A", "B", "C"]


def test_the_cache_rule_is_the_identity_for_a_planner_that_never_repeats() -> None:
    """Which is why MCTS never noticed: it keys a node on the SMILES, so it
    asks about each chemical once and the rule changes nothing."""
    asked = ["A", "B", "C"]
    assert searches.through_the_gateway_cache(asked) == asked


def test_the_cache_rule_keeps_the_order_the_expander_first_saw() -> None:
    """Order is part of the claim — `Asked` is compared per molecule, but a
    reader of a run reads the list — and the gateway forwards a molecule the
    first time it is asked about, not the last."""
    assert searches.through_the_gateway_cache(["B", "A", "B"]) == ["B", "A"]


def test_the_port_arm_records_what_the_expander_would_have_witnessed(
    golden: trees.Recording, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {
        "uds": {"node_dict": {}, "graph": [], "uuid2smiles": {}, "pathways": []},
        "stats": {
            "total_iterations": 5,
            "total_chemicals": 0,
            "total_reactions": 0,
            "total_templates": 0,
            "total_paths": 0,
        },
    }
    port = searches.Ported(
        request=retro_request_for(golden), work=Path("/tmp"), repo=Path("/tmp")  # noqa: S108
    )
    monkeypatch.setattr(
        type(port),
        "answer",
        lambda _self: {
            "outcome": "searched",
            "payload": payload,
            # What the planner asked: five, with two repeats.
            "asked": ["A", "B", "C", "B", "C"],
        },
    )
    replayed = port.search(golden.target, golden.options)
    assert replayed.expansions == ["A", "B", "C"]
    # And the iteration count is untouched, because that is the number the
    # cache cannot hide: every iteration is one `expand_one` call.
    assert replayed.stats.iterations == 5
