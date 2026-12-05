"""The fixed expander: does it answer the contract the gateway will parse?

The gateway turns the stub's JSON into its own pydantic models before the
search ever sees it, so a field short is a 500 on the box, twenty minutes
after a stack came up. These tests use the gateway's own field list — copied
from `wrappers/tree_search/expand_one.py` — so that a mismatch costs a second
here instead.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

import pytest

from askcos_verify import expander

ASPIRIN = "CC(=O)Oc1ccccc1C(=O)O"

# What the gateway requires of each result, from its RetroResult and
# ModelReactionProperties models. Anything optional there is left out here.
RESULT_FIELDS = {
    "average_model_score",
    "model_metadata",
    "outcome",
    "precursor_properties",
    "precursor_rank",
    "precursor_score",
    "reaction_properties",
}
METADATA_FIELDS = {
    "direction",
    "backend",
    "model_name",
    "attributes",
    "model_score",
    "normalized_model_score",
    "rank",
    "source",
}


def test_each_result_carries_every_field_the_gateway_requires() -> None:
    results = expander.outcomes(ASPIRIN)
    assert results, "the table's own target must expand"
    for result in results:
        assert set(result) >= RESULT_FIELDS
        assert "canonical_reaction_smiles" in result["reaction_properties"]
        assert "plausibility" in result["reaction_properties"]
        for metadata in result["model_metadata"]:
            assert set(metadata) >= METADATA_FIELDS


def test_the_reaction_smiles_is_the_precursors_and_the_product() -> None:
    # MCTS keys its reaction nodes on this string. If it disagreed with
    # `outcome`, the same reaction would become two nodes and the tree would
    # be quietly wrong rather than loudly broken.
    for result in expander.outcomes(ASPIRIN):
        assert result["reaction_properties"]["canonical_reaction_smiles"] == f"{result['outcome']}>>{ASPIRIN}"


def test_ranks_are_dense_and_scores_descend_with_them() -> None:
    results = expander.outcomes(ASPIRIN)
    assert [r["precursor_rank"] for r in results] == list(range(1, len(results) + 1))
    scores = [r["average_model_score"] for r in results]
    assert scores == sorted(scores, reverse=True)  # or MCTS has no reason to prefer a branch


def test_a_molecule_the_table_does_not_know_expands_to_nothing() -> None:
    # Not an error: this is how the search learns a leaf is a leaf.
    assert expander.outcomes("CCCCCCCCCC") == []
    assert expander.outcomes("c1ccccc1") == []


def test_the_table_has_a_branch_that_rejoins_and_a_leaf() -> None:
    # The instrument's own shape, pinned: a table with one route and no
    # branching would make the search's choices invisible.
    routes = expander.TABLE[ASPIRIN]
    assert len(routes) > 1, "the target must branch or selection is untested"
    reachable = {smiles for route in expander.TABLE.values() for precursors in route for smiles in precursors}
    assert any(expander.TABLE.get(smiles) == [] for smiles in reachable), "no leaf: the search cannot finish"


def test_it_serves_the_table_over_http_and_remembers_what_it_was_asked() -> None:
    with expander.FixedExpander(port=0) as fake:
        body = json.dumps({"smiles": ASPIRIN}).encode()
        request = urllib.request.Request(fake.url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310 (our own loopback)
            answered = json.loads(response.read())
        assert answered["status"] == "SUCCESS"
        assert len(answered["results"]) == len(expander.TABLE[ASPIRIN])
        assert [call.smiles for call in fake.calls] == [ASPIRIN]


def test_a_get_is_not_a_404_so_the_gateway_calls_it_ready() -> None:
    # `wrappers/base.py` GETs the prediction URL and treats 404 as "not up".
    with expander.FixedExpander(port=0) as fake:
        try:
            urllib.request.urlopen(fake.url, timeout=5)  # noqa: S310
            status = 200
        except urllib.error.HTTPError as exc:
            status = exc.code
        assert status != 404


def test_a_jitter_is_a_pure_function_of_what_it_describes() -> None:
    """Reproducible across calls and across processes, or it proves nothing.

    A perturbed arm that answered differently each time it was asked would be
    indistinguishable from a search that is sensitive to perturbation: the
    divergence would be real and its cause unattributable. `random` would need
    its state threaded through the HTTP handler, and Python's built-in `hash`
    is salted per process for `str`, so the same molecule would move
    differently in two runs of the same experiment.
    """
    jitter = expander.Jitter()
    first = expander.outcomes("CC(=O)Oc1ccccc1C(=O)O", jitter=jitter)
    again = expander.outcomes("CC(=O)Oc1ccccc1C(=O)O", jitter=jitter)
    assert first == again

    # The hash is of the content, so an equal Jitter made separately agrees.
    assert expander.outcomes("CC(=O)Oc1ccccc1C(=O)O", jitter=expander.Jitter()) == first

    # And the digest is hashlib's, so this is the same in any process. Pinned
    # so that a change of algorithm cannot pass quietly.
    assert expander.Jitter(model_score=1.0, salt="").offset(
        1.0, "score", "c1ccccc1", 1
    ) == pytest.approx(0.05640994584775183)


def test_a_jitter_moves_the_scores_by_at_most_the_budget_given() -> None:
    """The defaults are the ports' measured worst differences, not guesses."""
    jitter = expander.Jitter()
    assert jitter.model_score == 1e-4  # retro_template_relevance, against the service
    assert jitter.plausibility == 3.9e-6  # fast_filter, run 33

    for smiles in expander.TABLE:
        plain = expander.outcomes(smiles)
        moved = expander.outcomes(smiles, jitter=jitter)
        assert len(plain) == len(moved)
        for before, after in zip(plain, moved, strict=True):
            assert after["average_model_score"] != before["average_model_score"]
            assert abs(after["average_model_score"] - before["average_model_score"]) <= 1e-4
            filtered = after["reaction_properties"]["plausibility"]
            assert abs(filtered - before["reaction_properties"]["plausibility"]) <= 3.9e-6
            # The precursors themselves are untouched: this perturbs scores,
            # not chemistry, so a divergence cannot be the table's.
            assert after["outcome"] == before["outcome"]
            assert after["precursor_rank"] == before["precursor_rank"]


def test_two_salts_disagree_and_a_zero_budget_changes_nothing() -> None:
    aspirin = "CC(=O)Oc1ccccc1C(=O)O"
    one = expander.outcomes(aspirin, jitter=expander.Jitter(salt="a"))
    two = expander.outcomes(aspirin, jitter=expander.Jitter(salt="b"))
    assert one != two

    # A disabled channel is exactly the unperturbed table, so the experiment
    # can ask about one model's budget at a time.
    off = expander.Jitter(model_score=0.0, plausibility=0.0)
    assert expander.outcomes(aspirin, jitter=off) == expander.outcomes(aspirin)

    only_filter = expander.outcomes(aspirin, jitter=expander.Jitter(model_score=0.0))
    plain = expander.outcomes(aspirin)
    assert only_filter[0]["average_model_score"] == plain[0]["average_model_score"]
    assert (
        only_filter[0]["reaction_properties"]["plausibility"]
        != plain[0]["reaction_properties"]["plausibility"]
    )


def test_a_jittered_score_stays_a_probability() -> None:
    """Clamped, because a score is one and MCTS would not be handed otherwise."""
    huge = expander.Jitter(model_score=10.0, plausibility=10.0)
    for smiles in expander.TABLE:
        for result in expander.outcomes(smiles, jitter=huge):
            assert 0.0 <= result["average_model_score"] <= 1.0
            assert 0.0 <= result["reaction_properties"]["plausibility"] <= 1.0


def test_the_served_table_can_be_perturbed() -> None:
    with expander.FixedExpander(0, jitter=expander.Jitter(salt="perturbed")) as served:
        asked = urllib.request.urlopen(
            urllib.request.Request(
                served.url,
                data=json.dumps({"smiles": "CC(=O)Oc1ccccc1C(=O)O"}).encode(),
                headers={"Content-Type": "application/json"},
            ),
            timeout=5,
        )
        results = json.load(asked)["results"]

    expected = expander.outcomes(
        "CC(=O)Oc1ccccc1C(=O)O", jitter=expander.Jitter(salt="perturbed")
    )
    assert results == expected
    assert results != expander.outcomes("CC(=O)Oc1ccccc1C(=O)O")
