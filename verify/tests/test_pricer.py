"""The pricer's rules, which decide where the search stops.

Every case here was read off upstream's source rather than guessed, and the
docstrings say where: `mcts_controller.create_chemical_node` for the call,
`api/pricer_api.py` for what an error looks like, `utils/pricer.py`'s
`MongoPricer.lookup_smiles` for the lookup, and `utils.is_terminal` for what
the answer then decides.
"""

from __future__ import annotations

from askcos_verify import pricer


def row(smiles: str, ppg: float, source: str = "emolecules", **extra: object) -> dict:
    return {"smiles": smiles, "ppg": ppg, "source": source, **extra}


def test_a_price_of_zero_is_not_buyable() -> None:
    assert pricer.buyable(0.0) is False
    assert pricer.buyable(0) is False


def test_a_missing_price_is_not_buyable() -> None:
    # What a row without a `ppg` field becomes, and what `PricerAPI` returns
    # for an empty response: `None`, not zero.
    assert pricer.buyable(None) is False


def test_a_negative_price_is_buyable() -> None:
    """`is_terminal`'s `buyable()` is `bool(ppg)`, not `ppg > 0`.

    So a catalogue row with a negative price makes a node terminal under the
    default `{"and": ["buyable"]}`, while `max_ppg`, which does test the sign
    (`0 < ppg <= max_ppg`), would call the same row not terminal. Mirrored
    rather than corrected: the port has to be wrong the same way.
    """
    assert pricer.buyable(-1.0) is True


def test_an_empty_catalogue_is_a_miss_and_not_an_error() -> None:
    answer = pricer.priced("CCO", [])
    assert answer.ppg == pricer.MISSING
    assert answer.source is None
    assert answer.unreadable is False
    assert answer.terminal is False


def test_the_lowest_price_wins() -> None:
    answer = pricer.priced(
        "CCO", [row("CCO", 9.0, "sigma"), row("CCO", 1.5, "mcule"), row("CCO", 4.0)]
    )
    assert (answer.ppg, answer.source) == (1.5, "mcule")
    assert answer.terminal is True


def test_only_rows_for_this_molecule_count() -> None:
    answer = pricer.priced("CCO", [row("c1ccccc1", 0.01), row("CCO", 3.0, "mcule")])
    assert (answer.ppg, answer.source) == (3.0, "mcule")


def test_a_tie_keeps_the_first_row_the_cursor_yielded() -> None:
    """`min` returns the first of the equal minima and the `find` is unsorted.

    The price is still the price, so the claim that decides the tree is safe;
    `source` is Mongo's storage order, so the claim about *it* is not, and
    the comparison has to know which molecules those are.
    """
    rows = [row("CCO", 2.0, "chembridge"), row("CCO", 2.0, "chemspace")]
    assert pricer.priced("CCO", rows).source == "chembridge"
    assert pricer.priced("CCO", list(reversed(rows))).source == "chemspace"
    assert pricer.tie_is_arbitrary(rows) is True
    assert pricer.tie_is_arbitrary([row("CCO", 2.0), row("CCO", 3.0)]) is False
    assert pricer.tie_is_arbitrary([row("CCO", 2.0)]) is False


def test_a_row_without_a_source_prices_as_zero() -> None:
    """`PricerResponse` requires `source: str`, and the validation is inside
    the `try` whose `except Exception` returns `0.0, None`. So a row upstream
    cannot describe is indistinguishable, to upstream, from a row that is not
    there — but the comparison records the difference, because two arms
    answering `0.0` for different reasons have not agreed about anything.
    """
    answer = pricer.priced("CCO", [{"smiles": "CCO", "ppg": 1.0}])
    assert (answer.ppg, answer.terminal, answer.unreadable) == (0.0, False, True)
    null_source = pricer.priced("CCO", [{"smiles": "CCO", "ppg": 1.0, "source": None}])
    assert null_source.unreadable is True


def test_a_row_without_a_price_prices_as_zero() -> None:
    answer = pricer.priced("CCO", [{"smiles": "CCO", "source": "sigma"}])
    assert (answer.ppg, answer.unreadable) == (0.0, True)
    assert pricer.priced("CCO", [row("CCO", "banana")]).unreadable is True  # type: ignore[arg-type]


def test_a_price_pydantic_will_coerce_is_not_rejected() -> None:
    """Measured against pydantic 2.12.5, not assumed: lax mode takes a numeric
    string and a bool for `ppg: float`.

    The first version of this file asserted the opposite, which would have had
    the comparison enforce a stricter catalogue than upstream accepts — and
    agreement under a rule neither side actually applies is the failure this
    suite exists to refuse. Upstream then reads the price from the *raw* body,
    so what it carries into the tree is still `"1.0"`: terminal, because
    `bool("1.0")`, and fatal to `rxn["ppg"] < chem["ppg"]` further up.
    """
    text = pricer.priced("CCO", [row("CCO", "1.0")])  # type: ignore[arg-type]
    assert (text.ppg, text.unreadable, text.price_is_a_string) == (1.0, False, True)
    assert text.terminal is True
    # A bool passes validation too, and unlike a string it is harmless
    # downstream: `True < 2.0` is arithmetic Python will do.
    yes = pricer.priced("CCO", [row("CCO", True)])  # type: ignore[arg-type]
    assert (yes.ppg, yes.unreadable, yes.price_is_a_string) == (1.0, False, False)
    plain = pricer.priced("CCO", [row("CCO", 2)])
    assert (plain.ppg, plain.price_is_a_string) == (2.0, False)


def test_an_unreadable_row_does_not_hide_a_cheaper_readable_one() -> None:
    """The validation happens after `min`, so the broken row wins the
    minimum and then fails — upstream does not fall back to the next
    cheapest. The answer is zero even though a usable row was right there.
    """
    rows = [{"smiles": "CCO", "ppg": 0.5}, row("CCO", 2.0, "mcule")]
    answer = pricer.priced("CCO", rows)
    assert (answer.ppg, answer.unreadable) == (0.0, True)
