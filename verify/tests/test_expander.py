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
