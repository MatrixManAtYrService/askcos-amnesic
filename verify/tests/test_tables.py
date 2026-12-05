"""Generated tables: are they the instrument `askcos_verify.fuzz` takes them for?

A table is handed to two implementations and to the next run, so the first
thing it owes is to be the same table each time. The rest of these check that
the generator really produces the features its docstring lists — a generator
that had quietly stopped making ties would leave the fuzz confirming over
tables with none, which is the saturated probe in a new place.
"""

from __future__ import annotations

import json
import subprocess
import sys

from askcos_verify import expander, tables

SEEDS = range(60)


def test_a_seed_is_one_table_in_this_process_and_in_another() -> None:
    here = json.dumps(tables.world(tables.generate(11)), sort_keys=True)
    assert here == json.dumps(tables.world(tables.generate(11)), sort_keys=True)
    # Python salts `hash` per process; nothing here may depend on it.
    there = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-c",
            "import json; from askcos_verify import tables; "
            "print(json.dumps(tables.world(tables.generate(11)), sort_keys=True))",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert here == there


def test_molecules_are_distinct() -> None:
    names = [tables.molecule(i) for i in range(400)]
    assert len(set(names)) == len(names)


def test_the_world_answers_every_question_a_search_could_ask() -> None:
    for seed in SEEDS:
        table = tables.generate(seed)
        world = tables.world(table)
        assert table.reactions[table.target], f"table {seed}: the target is a dead end"
        mentioned = {table.target}
        for product, results in world["expansions"].items():
            mentioned.add(product)
            for result in results:
                if result["outcome"] != tables.UNREADABLE:
                    mentioned.update(result["outcome"].split("."))
        for smiles in mentioned:
            assert smiles in world["expansions"], f"table {seed}: no expansion for {smiles}"
            assert smiles in world["price"], f"table {seed}: no price for {smiles}"
            assert smiles in world["historian"]


def test_a_result_has_the_shape_the_fixed_expander_serves() -> None:
    # The same contract, so what `test_expander.py` checks against the
    # gateway's models holds for these too.
    reference = expander.outcomes("CC(=O)Oc1ccccc1C(=O)O")[0]
    for results in tables.world(tables.generate(2))["expansions"].values():
        for result in results:
            assert set(result) == set(reference)
            assert set(result["reaction_properties"]) == set(reference["reaction_properties"])
            assert set(result["model_metadata"][0]) == set(reference["model_metadata"][0])
            product = result["reaction_properties"]["canonical_reaction_smiles"].split(">>")[1]
            assert result["reaction_properties"]["canonical_reaction_smiles"] == (
                f"{result['outcome']}>>{product}"
            )


def test_ranks_descend_in_score() -> None:
    for seed in SEEDS:
        for rows in tables.generate(seed).reactions.values():
            scores = [row.score for row in rows]
            assert scores == sorted(scores, reverse=True)
            assert all(0 < score <= 1 for score in scores)


def _features(seed: int) -> set[str]:
    table = tables.generate(seed)
    order = {name: index for index, name in enumerate(table.molecules)}
    found: set[str] = set()
    made_by: dict[str, int] = {}
    for product, rows in table.reactions.items():
        if not rows and product not in table.buyable:
            found.add("dead end")
        if rows and product in table.buyable:
            found.add("buyable intermediate")
        for above, row in zip(rows, rows[1:], strict=False):
            if row.score == above.score:
                found.add("exact tie")
            elif above.score - row.score < 2e-3:
                found.add("near tie")
            if row.precursors == above.precursors:
                found.add("duplicate outcome")
        for row in rows:
            if row.precursors == (tables.UNREADABLE,):
                found.add("unreadable outcome")
                continue
            if len(row.precursors) > 1:
                found.add("several precursors")
            for precursor in row.precursors:
                made_by[precursor] = made_by.get(precursor, 0) + 1
                if order[precursor] <= order[product]:
                    found.add("loop")
    if any(count > 1 for count in made_by.values()):
        found.add("shared precursor")
    if table.prices:
        found.add("buyable by price")
    if table.named:
        found.add("buyable by list")
    if set(table.prices) & set(table.named):
        found.add("buyable by both")
    world = tables.world(table)
    if any(
        result["precursor_properties"].get("precursor_prices")
        for results in world["expansions"].values()
        for result in results
    ):
        found.add("priced on the expansion")
    return found


def test_every_feature_the_generator_aims_at_turns_up() -> None:
    wanted = {
        "exact tie",
        "near tie",
        "shared precursor",
        "loop",
        "duplicate outcome",
        "dead end",
        "buyable intermediate",
        "buyable by price",
        "buyable by list",
        "buyable by both",
        "priced on the expansion",
        "unreadable outcome",
        "several precursors",
    }
    seen: dict[str, int] = {}
    for seed in SEEDS:
        for feature in _features(seed):
            seen[feature] = seen.get(feature, 0) + 1
    missing = wanted - set(seen)
    assert not missing, f"no table in {len(SEEDS)} has: {sorted(missing)}"
    # And none is so rare that a run of forty tables would likely miss it.
    rare = {feature: count for feature, count in seen.items() if count < 4}
    assert not rare, f"too rare to rely on: {rare}"


def test_jitter_moves_a_world_by_at_most_its_budget_and_repeatably() -> None:
    table = tables.generate(4)
    jitter = expander.Jitter(model_score=1e-4, plausibility=0.0, salt="x")
    base, moved = tables.world(table), tables.world(table, jitter)
    assert moved == tables.world(table, jitter)
    assert moved != base
    for product, results in base["expansions"].items():
        for a, b in zip(results, moved["expansions"][product], strict=True):
            assert abs(a["average_model_score"] - b["average_model_score"]) <= 1e-4
            assert b["precursor_score"] == b["average_model_score"]
            assert b["model_metadata"][0]["model_score"] == b["average_model_score"]
