"""The conversion from upstream's four seed files to the port's one file.

The pricer decides where a search stops, so a row this conversion loses is a
molecule the port calls unpurchasable and the search walks past. Everything
here is about a way that could happen quietly: the upsert collapse resolving
the wrong way, a load order reversed, a price that is not a number, a tie
whose answer depends on order, or a comparison that agrees because it was
given nothing.

The fixtures are gzipped JSON arrays written to disk rather than lists of
dicts, because `collapse` reads its files twice through `seed.documents` and
the two-pass structure is part of what is being tested.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from askcos_verify import buyables, pricer


def shelf(tmp_path: Path, name: str, documents: list[dict]) -> tuple[str, Path]:
    path = tmp_path / name
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(json.dumps(documents))
    return (name, path)


def as_row(values: tuple) -> dict:
    """One of `collapse`'s tuples as the lookup sees it."""
    return dict(zip(buyables.COLUMNS, values, strict=True))


def row(key: str, smiles: str, ppg: float, source: str, **extra: object) -> dict:
    return {
        "_id": key,
        "smiles": smiles,
        "ppg": ppg,
        "source": source,
        "lead_time": "",
        "properties": [{"link": ""}, {"availability": ""}],
        **extra,
    }


def test_the_same_id_twice_keeps_the_last_writer(tmp_path: Path) -> None:
    """`mongoimport --mode upsert` with no `--upsertFields` matches on `_id`.

    `deploy.sh` loads the first buyables file into a dropped collection and
    upserts the other three, so a repeated `_id` means the later file's row is
    the one that survives. Measured over the real files: 4,461 of 744,180
    documents are replaced this way.
    """
    first = shelf(tmp_path, "a.json.gz", [row("x", "CCO", 1.0, "MC")])
    second = shelf(tmp_path, "b.json.gz", [row("x", "CCO", 2.0, "CS")])
    rows, census = buyables.collapse([first, second])
    assert census.rows == 1 and census.replaced == 1
    assert rows[0][1] == 2.0 and rows[0][2] == "CS"
    # And the other way round is a different catalogue, which is why the load
    # order is carried per dataset rather than sorted.
    back, _ = buyables.collapse([second, first])
    assert back[0][1] == 1.0


def test_a_compound_two_vendors_sell_keeps_both_rows(tmp_path: Path) -> None:
    """Upstream's `_id` is a sha256 over the compound *and* the vendor, so two
    catalogues selling the same molecule collide on nothing and the collection
    holds both. 423,410 distinct molecules over 739,719 rows: the duplicate is
    the common case, not the exception."""
    both = shelf(
        tmp_path,
        "a.json.gz",
        [row("mc", "CCO", 9.0, "MC"), row("cs", "CCO", 4.0, "CS")],
    )
    rows, census = buyables.collapse([both])
    assert census.rows == 2 and census.replaced == 0 and census.duplicated == 1
    # And the lookup over them is upstream's: the cheapest, not the first.
    case = pricer.priced("CCO", [as_row(r) for r in rows])
    assert case.ppg == 4.0 and case.source == "CS"


def test_arrival_order_survives_the_sort(tmp_path: Path) -> None:
    """Rows are sorted by `smiles` and within a molecule by `arrival`, so a
    lowest-price tie resolves the same way twice.

    Not the same way as Mongo: `lookup_smiles` is `min` over an unsorted
    `find`, so upstream answers a tie from its storage layout, which no file
    can reproduce. 3,633 of 423,410 molecules are tied at their lowest price
    and every one of those ties spans two different sources — which is why
    ties are excluded from the `catalogue` claim on both arms alike, and why
    `arrival` exists: so that what the port does instead is written down.
    """
    files = shelf(
        tmp_path,
        "a.json.gz",
        [row("second", "CCO", 5.0, "CS"), row("first", "CCO", 5.0, "MC"), row("z", "CC", 1.0, "MC")],
    )
    rows = buyables.sorted_rows(buyables.collapse([files])[0])
    assert [r[0] for r in rows] == ["CC", "CCO", "CCO"]
    # Load order, not alphabetical and not the sort's own: "second" was read
    # first, so it answers the tie.
    assert [r[2] for r in rows[1:]] == ["CS", "MC"]
    # Given every row for the molecule, `priced` can see the tie itself. The
    # service arm cannot — it is answered one row and never told how many
    # matched — which is why the exclusion is read from the catalogue once and
    # stamped on both arms (`pricer.with_ties`) instead of left to each.
    case = pricer.priced("CCO", [as_row(r) for r in rows[1:]])
    assert case.ppg == 5.0 and case.tie is True and case.source == "CS"


def test_a_price_that_is_not_a_number_is_refused(tmp_path: Path) -> None:
    """A float64 column cannot be faithful to a string price and numeric at once.

    Upstream would carry one through: `PricerResponse` validates it, because
    pydantic's lax mode coerces, and the caller then reads the price from the
    raw body — so it reaches the tree as a string, terminal via `bool("1.0")`
    and fatal to `rxn["ppg"] < chem["ppg"]` later. Measured over all four
    files: no row does this, so the refusal is a guard that has been checked
    rather than a hedge.
    """
    bad = shelf(tmp_path, "a.json.gz", [row("x", "CCO", "1.0", "MC")])  # type: ignore[arg-type]
    with pytest.raises(buyables.BuildError) as caught:
        buyables.collapse([bad])
    assert "not a number" in str(caught.value)


def test_a_document_with_no_id_is_refused(tmp_path: Path) -> None:
    """`mongoimport` inserts these and Mongo invents a key, so the collection
    holds them under an id no conversion can know and no row-for-row
    comparison can account for them. None of the buyables files has one."""
    headless = shelf(tmp_path, "a.json.gz", [{"smiles": "CCO", "ppg": 1.0, "source": "MC"}])
    with pytest.raises(buyables.BuildError) as caught:
        buyables.collapse([headless])
    assert "no `_id`" in str(caught.value)


def test_the_empty_molecule_is_carried(tmp_path: Path) -> None:
    """Three real rows have `smiles: ""`, priced 100, 15 and 94.

    So upstream's catalogue sells the empty molecule for 15: `canonicalize("")`
    is `""`, the `or smiles` fallback keeps it, and `lookup_smiles` finds them.
    Nothing a search asks about is empty, so this is unreachable in practice —
    and it is carried anyway, because the port's job is to answer as upstream
    answers and a dropped row is a disagreement waiting for the one caller
    that asks.
    """
    odd = shelf(
        tmp_path,
        "a.json.gz",
        [row("a", "", 100.0, "EM"), row("b", "", 15.0, "SA"), row("c", "", 94.0, "LN")],
    )
    rows, census = buyables.collapse([odd])
    assert census.rows == 3 and census.empty_smiles == 3
    case = pricer.priced("", [as_row(r) for r in rows])
    assert case.buyable is True and case.ppg == 15.0 and case.source == "SA"


def test_the_file_round_trips_through_parquet(tmp_path: Path) -> None:
    files = shelf(
        tmp_path,
        "a.json.gz",
        [row("a", "CCO", 1.5, "MC"), row("b", "c1ccccc1", 46.0, "EM")],
    )
    rows, _ = buyables.collapse([files])
    path = buyables.write(rows, tmp_path / "buyables.parquet")
    back = list(buyables.rows_of(path))
    assert [r["smiles"] for r in back] == ["CCO", "c1ccccc1"]
    assert back[0]["ppg"] == 1.5 and isinstance(back[0]["ppg"], float)
    # `properties` is carried as its JSON text: lossless, and no schema
    # decision now about a field nothing on the search path reads.
    assert json.loads(back[0]["properties"]) == [{"link": ""}, {"availability": ""}]
    assert buyables.matching(path, "CCO")[0]["source"] == "MC"
    assert buyables.matching(path, "CCO", ["EM"]) == []
    assert buyables.matching(path, "[Pu]") == []


def test_a_price_keeps_every_bit_through_the_file(tmp_path: Path) -> None:
    """The bound on the port's prices is zero, so the file may not round a
    double. Parquet's float64 is exact; this is the test that says so rather
    than the sentence in the page that hopes it."""
    awkward = 0.1 + 0.2  # 0.30000000000000004, which a decimal column would lose
    files = shelf(tmp_path, "a.json.gz", [row("a", "CCO", awkward, "MC")])
    rows, _ = buyables.collapse([files])
    path = buyables.write(rows, tmp_path / "b.parquet")
    assert next(iter(buyables.rows_of(path)))["ppg"] == awkward


# -- the file against the collection ------------------------------------------


def census_rows() -> list[dict]:
    return [
        row("a", "CCO", 1.5, "MC"),
        row("b", "CCO", 9.0, "CS"),
        row("c", "c1ccccc1", 46.0, "EM"),
    ]


def test_a_catalogue_is_identical_to_itself() -> None:
    whole = buyables.digests(iter(census_rows()))
    found = buyables.differences(whole, dict(whole))
    assert found.agrees and found.compared == 3


def test_a_dropped_row_is_reported() -> None:
    """The failure that matters most: a row the conversion lost is a molecule
    the port calls unpurchasable, and the search then walks past a node
    upstream would have stopped at."""
    whole = buyables.digests(iter(census_rows()))
    short = {k: v for k, v in whole.items() if k != "b"}
    found = buyables.differences(whole, short)
    assert not found.agrees and found.only_in_collection == 1 and found.only_in_file == 0
    assert found.examples[0]["_id"] == "b"


def test_an_invented_row_is_reported() -> None:
    whole = buyables.digests(iter(census_rows()))
    extra = buyables.digests(iter([*census_rows(), row("d", "CCC", 3.0, "MC")]))
    found = buyables.differences(whole, extra)
    assert not found.agrees and found.only_in_file == 1


def test_a_moved_price_is_reported_and_a_moved_lead_time_is_not() -> None:
    """Two claims, kept apart. `smiles`, `ppg` and `source` are what the
    pricer answers with and `is_terminal` reads; `lead_time` and `properties`
    are carried and never read on the default search path. A difference in the
    second is reported as itself rather than as a disagreement about a price.
    """
    whole = buyables.digests(iter(census_rows()))
    dearer = buyables.digests(iter([{**census_rows()[0], "ppg": 1.6}, *census_rows()[1:]]))
    moved = buyables.differences(whole, dearer)
    assert not moved.agrees and moved.answers_differ == 1 and moved.carried_differs == 0

    later = buyables.digests(
        iter([{**census_rows()[0], "lead_time": "3weeks"}, *census_rows()[1:]])
    )
    aside = buyables.differences(whole, later)
    assert aside.agrees and aside.carried_differs == 1 and aside.answers_differ == 0


def test_an_integer_price_is_compared_by_value() -> None:
    """Mongo keeps BSON's type tag and the JSON files hold floats throughout
    (`Census.integral` reads zero), so this never fires on the real data. It
    is here because the claim is about the number, not the tag: `PricerResponse`
    coerces to float before anything reads it, and a comparison that failed on
    `1` against `1.0` would report a difference the search cannot see."""
    assert buyables.fingerprint({"ppg": 1}, ("ppg",)) == buyables.fingerprint(
        {"ppg": 1.0}, ("ppg",)
    )


def test_an_empty_side_is_refused() -> None:
    """An agreement over no rows is the failure this repository keeps finding
    in its own instruments. Here it has two specific causes worth naming: a
    build that wrote to the wrong path, and a seed stage that dropped the
    collection and did not reload it. Both read as "no differences"."""
    whole = buyables.digests(iter(census_rows()))
    with pytest.raises(buyables.BuildError) as caught:
        buyables.differences({}, whole)
    assert "nothing to disagree about" in str(caught.value)
    with pytest.raises(buyables.BuildError):
        buyables.differences(whole, {})


# -- the slim file the page downloads ----------------------------------------


def test_the_slim_file_is_the_full_one_with_columns_dropped(tmp_path: Path) -> None:
    """`_id` is 25.15 MB of the full file's 38.9 MB — upstream's sha256 per
    row, random hex, incompressible — and nothing but the comparison against
    Mongo reads it. The three columns the pricer answers with are 5.42 MB for
    all 739,719 rows, which is what a visitor should have to fetch.

    Compared rather than argued. "Dropping columns cannot change a row" is
    the shape of argument this repository keeps finding its own faults in: a
    different sort, a different encoding, `write` called with the rows in
    another order, and the slim file answers a different question at 5.42 MB.
    """
    files = shelf(
        tmp_path,
        "a.json.gz",
        [row("a", "CCO", 1.5, "MC"), row("b", "CCO", 9.0, "CS"), row("c", "CC", 46.0, "EM")],
    )
    rows, _ = buyables.collapse([files])
    full = buyables.write(rows, tmp_path / "full.parquet")
    slim = buyables.write(rows, tmp_path / "slim.parquet", columns=buyables.ANSWER)
    found = buyables.projects(full, slim)
    assert found.agrees and found.full_rows == 3 and found.differ == 0
    assert found.columns == ["smiles", "ppg", "source"]
    # And the lookup over either gives the same answer, ties included.
    for smiles in ("CCO", "CC", "[Pu]"):
        assert pricer.priced(smiles, buyables.matching(full, smiles)) == pricer.priced(
            smiles, buyables.matching(slim, smiles)
        )


def test_a_reordered_slim_file_is_refused(tmp_path: Path) -> None:
    """By position, not by key, which is the stronger claim.

    `pricer.lowest` is `min`, which keeps the first of the equal minima, so
    the order within a molecule decides a tie's `source`. A comparison by
    `smiles` would pass a slim file whose rows had been reordered inside a
    molecule — and that is exactly the difference that changes which vendor a
    tied molecule is bought from.
    """
    files = shelf(
        tmp_path,
        "a.json.gz",
        [row("a", "CCO", 5.0, "MC"), row("b", "CCO", 5.0, "CS")],
    )
    rows, _ = buyables.collapse([files])
    full = buyables.write(rows, tmp_path / "full.parquet")
    swapped = buyables.write(list(reversed(rows)), tmp_path / "slim.parquet", columns=buyables.ANSWER)
    # `sorted_rows` is stable on (smiles, arrival), so reversing the input
    # cannot reorder the output: the arrival numbers travel with the rows.
    assert buyables.projects(full, swapped).agrees
    # What a *wrong* writer would produce, built by hand: the same two rows
    # with their arrival numbers exchanged, which is a different answer for
    # the tie and must be caught.
    first, second = rows
    relabelled = [second[:7] + (first[7],), first[:7] + (second[7],)]
    wrong = buyables.write(relabelled, tmp_path / "wrong.parquet", columns=buyables.ANSWER)
    found = buyables.projects(full, wrong)
    assert not found.agrees and found.differ == 2
    assert pricer.priced("CCO", buyables.matching(full, "CCO")).source == "MC"
    assert pricer.priced("CCO", buyables.matching(wrong, "CCO")).source == "CS"


def test_a_catalogue_with_no_smiles_column_is_refused(tmp_path: Path) -> None:
    files = shelf(tmp_path, "a.json.gz", [row("a", "CCO", 1.5, "MC")])
    rows, _ = buyables.collapse([files])
    with pytest.raises(buyables.BuildError, match="cannot be looked up in"):
        buyables.write(rows, tmp_path / "x.parquet", columns=("ppg", "source"))
    with pytest.raises(buyables.BuildError, match="no such column"):
        buyables.write(rows, tmp_path / "x.parquet", columns=("smiles", "price"))
