"""The pricer's rules, which decide where the search stops.

Every case here was read off upstream's source rather than guessed, and the
docstrings say where: `mcts_controller.create_chemical_node` for the call,
`api/pricer_api.py` for what an error looks like, `utils/pricer.py`'s
`MongoPricer.lookup_smiles` for the lookup, and `utils.is_terminal` for what
the answer then decides.
"""

from __future__ import annotations

from askcos_verify import compare, pricer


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
    assert answer.buyable is False


def test_the_lowest_price_wins() -> None:
    answer = pricer.priced(
        "CCO", [row("CCO", 9.0, "sigma"), row("CCO", 1.5, "mcule"), row("CCO", 4.0)]
    )
    assert (answer.ppg, answer.source) == (1.5, "mcule")
    assert answer.buyable is True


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
    assert (answer.ppg, answer.buyable, answer.unreadable) == (0.0, False, True)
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
    assert text.buyable is True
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


# -- the comparison -----------------------------------------------------------


def recording(arm: str = "upstream", cases=None, catalogue: str = "seed0", sources=None):
    if cases is None:
        cases = [
            pricer.Case(smiles="CCO", ppg=1.5, buyable=True, source="mcule", rows=2),
            pricer.Case(smiles="c1ccccc1", ppg=0.0, buyable=False, source=None, rows=0),
            pricer.Case(smiles="CC(=O)O", ppg=15.0, buyable=True, source="sigma", rows=1),
            # A second miss, so a test can flip one and still straddle: the
            # comparison refuses a corpus that lands entirely on one side.
            pricer.Case(smiles="[Pu]", ppg=0.0, buyable=False, source=None, rows=0),
        ]
    return pricer.Recording(arm=arm, catalogue=catalogue, sources=sources, cases=list(cases))


def test_an_implementation_is_equivalent_to_itself() -> None:
    judged = compare.judge_pricer(recording("a"), recording("b"))
    assert judged.verdict == "confirmed"
    assert judged.prices["compared"] == 2  # the miss is not compared as a number
    assert judged.prices["worst"] == 0.0


def test_a_molecule_one_arm_would_stop_at_is_refuted() -> None:
    """The claim that matters. A difference here is not a price that is a
    little off — it is a node one search calls terminal and the other expands,
    and from there the trees are different shapes.
    """
    moved = list(recording().cases)
    moved[1] = pricer.Case(smiles="c1ccccc1", ppg=4.0, buyable=True, source="sigma", rows=1)
    judged = compare.judge_pricer(recording("a"), recording("b", moved))
    assert judged.verdict == "refuted"
    buyable = next(j for j in judged.judgements if j.lens == "buyable")
    assert buyable.verdict == "refuted"
    # And nothing downstream is reported as a second finding.
    assert [j.verdict for j in judged.judgements if j.lens in ("catalogue", "prices")] == [
        "undecided",
        "undecided",
    ]


def test_a_price_that_moved_is_refuted_without_moving_the_decision() -> None:
    dearer = list(recording().cases)
    dearer[0] = pricer.Case(smiles="CCO", ppg=1.5001, buyable=True, source="mcule", rows=2)
    judged = compare.judge_pricer(recording("a"), recording("b", dearer))
    assert next(j for j in judged.judgements if j.lens == "buyable").verdict == "confirmed"
    assert next(j for j in judged.judgements if j.lens == "prices").verdict == "refuted"
    assert judged.prices["where"] == "CCO"


def test_a_corpus_where_nothing_was_found_is_refused() -> None:
    """Only the miss path tested — and a pricer that is down answers 0.0 to
    everything too, so this is indistinguishable from an outage agreeing with
    an outage.
    """
    nothing = [
        pricer.Case(smiles=s, ppg=0.0, buyable=False, rows=0) for s in ("CCO", "c1ccccc1")
    ]
    judged = compare.judge_pricer(recording("a", nothing), recording("b", nothing))
    assert judged.verdict == "undecided"
    assert all("only the miss path" in j.why for j in judged.judgements)


def test_a_corpus_where_everything_was_found_is_refused() -> None:
    """The other end of the same rule: a miss is what keeps a node
    non-terminal, so a corpus with no miss in it never tests the thing the
    search depends on.
    """
    all_found = [
        pricer.Case(smiles=s, ppg=2.0, buyable=True, source="mcule", rows=1)
        for s in ("CCO", "c1ccccc1")
    ]
    judged = compare.judge_pricer(recording("a", all_found), recording("b", all_found))
    assert judged.verdict == "undecided"
    assert all("never tested" in j.why for j in judged.judgements)


def test_two_arms_that_read_different_catalogues_are_not_compared() -> None:
    judged = compare.judge_pricer(recording("a"), recording("b", catalogue="seed1"))
    assert judged.verdict == "undecided"
    assert all("different inputs" in j.why for j in judged.judgements)


def test_a_tied_price_is_left_out_of_the_catalogue_claim() -> None:
    """On a tie the source is whichever row Mongo's cursor yielded first, so a
    claim about it would be a claim about storage layout. Left out rather than
    excused, and counted in the stats so the reader knows how much was.
    """
    tied = list(recording().cases)
    tied[0] = pricer.Case(
        smiles="CCO", ppg=1.5, buyable=True, source="mcule", rows=2, tie=True
    )
    other_source = list(tied)
    other_source[0] = pricer.Case(
        smiles="CCO", ppg=1.5, buyable=True, source="chemspace", rows=2, tie=True
    )
    judged = compare.judge_pricer(recording("a", tied), recording("b", other_source))
    assert judged.verdict == "confirmed"
    assert judged.stats["ties"] == {"a": 1, "b": 1}
    # The price is still claimed: the minimum is the minimum whoever sold it.
    assert judged.prices["compared"] == 2


def test_a_corpus_the_arms_do_not_share_is_refused() -> None:
    judged = compare.judge_pricer(recording("a"), recording("b", recording().cases[:3]))
    assert judged.verdict == "undecided"
    assert all("different corpora" in j.why for j in judged.judgements)


def test_a_tie_only_one_arm_knows_about_breaks_the_claim() -> None:
    """Run 38's refutation, reproduced and then fixed.

    Upstream's service returns one row and never says how many matched, so it
    cannot mark a tie. When the `Catalogue` lens filtered on a field only the
    rules arm could fill, the two arms' lenses yielded different sets of keys
    and the comparison reported "the same molecule was answered from
    different catalogues" about a molecule neither arm had disagreed about.
    `buyable` and `prices` both confirmed; the only refutation was the
    instrument's own asymmetry.
    """
    service = list(recording().cases)
    knows = list(recording().cases)
    knows[0] = pricer.Case(
        smiles="CCO", ppg=1.5, buyable=True, source="chemspace", rows=2, tie=True
    )
    lopsided = compare.judge_pricer(recording("service", service), recording("rules", knows))
    assert lopsided.verdict == "refuted"
    assert next(j for j in lopsided.judgements if j.lens == "catalogue").verdict == "refuted"

    # Stamped from the catalogue instead, on both arms alike: the molecule
    # leaves the claim on both sides and what remains agrees.
    both = compare.judge_pricer(
        pricer.with_ties(recording("service", service), {"CCO"}),
        pricer.with_ties(recording("rules", knows), {"CCO"}),
    )
    assert both.verdict == "confirmed"
    assert both.stats["ties"] == {"service": 1, "rules": 1}


def test_stamping_ties_changes_nothing_else() -> None:
    before = recording()
    after = pricer.with_ties(before, {"CCO"})
    assert [c.ppg for c in after.cases] == [c.ppg for c in before.cases]
    assert [c.buyable for c in after.cases] == [c.buyable for c in before.cases]
    assert [c.source for c in after.cases] == [c.source for c in before.cases]
    # And a molecule the catalogue does not tie has its flag cleared, not
    # merely left alone: the stamp is the whole truth about ties, so an arm
    # that guessed one cannot keep it.
    guessed = recording(
        cases=[pricer.Case(smiles="CCO", ppg=1.5, buyable=True, source="mcule", tie=True)]
        + list(recording().cases[1:])
    )
    assert pricer.with_ties(guessed, set()).cases[0].tie is False
