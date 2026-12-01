"""Guards inside the experiment scripts, checked without a fermenter.

The experiments themselves need a box; the decisions they make about their
own inputs do not, and those are where a run can be spent on a question
nobody asked. Imported by path because `experiments/` is a directory of
scripts rather than a package — it is what `experiment run` hands to the
runner.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

EXPERIMENTS = Path(__file__).resolve().parent.parent / "experiments"


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"_experiment_{name}", EXPERIMENTS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tree_search():
    return load("tree_search_matches")


def test_naming_buyables_against_a_priced_profile_is_refused(tree_search) -> None:
    """`is_terminal`'s `buyable()` is `bool(ppg) or smiles in custom_buyables`.

    An **or**: a list is additive, so naming the table's leaves while the
    catalogues are seeded cannot deepen the search. Run 35 was launched that
    way and spent fifteen minutes confirming two one-expansion searches, plus
    a perturbed third that had nothing to reorder — a confirmation computed
    over a set where no disagreement was possible. The contradiction is in
    the request, so it is refused before the stack is built.
    """
    priced = tree_search.Params(buyables="leaves", profile="bkms")
    with pytest.raises(tree_search.Broken) as caught:
        tree_search._named_buyables(priced)
    said = str(caught.value)
    assert "bkms_unpriced" in said and "is_terminal" in said


def test_the_deep_case_is_the_unpriced_profile(tree_search) -> None:
    deep = tree_search.Params(buyables="leaves", profile="bkms_unpriced")
    named = tree_search._named_buyables(deep)
    # The table's own leaves, computed rather than written down: naming them
    # by hand is what made run 26 enumerate no routes at all.
    assert named == list(tree_search.expander.leaves())
    assert "c1ccccc1" in named and "O=C(O)c1ccccc1O" not in named


def test_the_catalogue_case_names_nothing(tree_search) -> None:
    over_catalogue = tree_search.Params(profile="bkms")
    assert tree_search._named_buyables(over_catalogue) == []


def test_a_partial_list_is_still_accepted(tree_search) -> None:
    # Deliberately partial, for asking what a missing leaf does to the routes.
    partial = tree_search.Params(buyables="c1ccccc1, O=C=O", profile="bkms_unpriced")
    assert tree_search._named_buyables(partial) == ["c1ccccc1", "O=C=O"]
