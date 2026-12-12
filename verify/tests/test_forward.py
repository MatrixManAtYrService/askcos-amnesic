"""The forward predictor's comparison: what it confirms, refutes and will
not decide."""

from __future__ import annotations

from askcos_verify import forward


def _row(rank: int, smiles: str, prob: float, score: float = -1.0, weight: float = 100.0) -> dict:
    return {"rank": rank, "outcome": {"smiles": smiles, "template_ids": [], "num_examples": 0},
            "score": score, "prob": prob, "mol_wt": weight}


def _case(reactants: str, rows: list[dict] | None = None) -> forward.Case:
    rows = rows if rows is not None else [_row(1, "CCOCC", 0.9), _row(2, "CCO", 0.06), _row(3, "CC", 0.04)]
    return forward.Case(model="pistachio", reactants=reactants, products=rows)


def _failed(reactants: str) -> forward.Case:
    return forward.Case(model="pistachio", reactants=reactants, failed="FAIL")


def _recording(arm: str, cases: list[forward.Case]) -> forward.Recording:
    return forward.Recording(arm=arm, cases=cases)


BASE = [_case("A.B"), _case("C.D"), _failed("CO")]


def verdicts(comparison: forward.Comparison) -> dict[str, str]:
    return {j.lens: j.verdict for j in comparison.judgements}


def test_an_arm_is_equivalent_to_itself() -> None:
    judged = forward.judge(_recording("a", BASE), _recording("b", BASE))
    assert judged.verdict == "confirmed"
    assert verdicts(judged) == dict.fromkeys(forward.CLAIMS, "confirmed")
    assert judged.stats["same_text"] == 2


def test_another_first_product_is_refuted() -> None:
    other = [_case("A.B", [_row(1, "CCO", 0.9), _row(2, "CCOCC", 0.06), _row(3, "CC", 0.04)]), *BASE[1:]]
    claims = verdicts(forward.judge(_recording("a", BASE), _recording("b", other)))
    assert claims["first"] == "refuted"
    assert claims["distribution"] == "refuted"


def test_a_tie_taken_the_other_way_moves_nothing() -> None:
    """Two products of one probability, ranked either way: not the same
    text, and the same distribution."""
    tied = [_row(1, "CCOCC", 0.9), _row(2, "CCO", 0.05), _row(3, "CC", 0.05)]
    swapped = [_row(1, "CCOCC", 0.9), _row(2, "CC", 0.05), _row(3, "CCO", 0.05)]
    judged = forward.judge(_recording("a", [_case("A.B", tied)]), _recording("b", [_case("A.B", swapped)]))
    assert judged.verdict == "confirmed"
    assert judged.stats["same_text"] == 0


def test_a_product_only_one_arm_has_is_refuted_by_its_probability() -> None:
    missing = [_case("A.B", [_row(1, "CCOCC", 0.9), _row(2, "CCO", 0.1)]), *BASE[1:]]
    claims = verdicts(forward.judge(_recording("a", BASE), _recording("b", missing)))
    assert claims["first"] == "confirmed"
    assert claims["distribution"] == "refuted"


def test_a_rare_product_only_one_arm_has_is_within_tolerance() -> None:
    rare = [_case("A.B", [*BASE[0].products, _row(4, "C", 1e-6)]), *BASE[1:]]
    judged = forward.judge(_recording("a", BASE), _recording("b", rare))
    assert verdicts(judged)["distribution"] == "confirmed"
    assert 0 < judged.stats["worst_moved"] < 1e-5


def test_a_moved_score_refutes_the_numbers_and_nothing_else() -> None:
    moved = [_case("A.B", [_row(1, "CCOCC", 0.9, score=-2.0), _row(2, "CCO", 0.06), _row(3, "CC", 0.04)]), *BASE[1:]]
    claims = verdicts(forward.judge(_recording("a", BASE), _recording("b", moved)))
    assert claims == {"answered": "confirmed", "first": "confirmed", "distribution": "confirmed", "numbers": "refuted"}


def test_an_arm_that_failed_where_the_other_answered_is_refuted() -> None:
    silent = [_failed("A.B"), *BASE[1:]]
    claims = verdicts(forward.judge(_recording("a", BASE), _recording("b", silent)))
    assert claims["answered"] == "refuted"


def test_two_arms_that_answered_nothing_decide_nothing_about_products() -> None:
    nothing = [_failed("CO")]
    claims = verdicts(forward.judge(_recording("a", nothing), _recording("b", nothing)))
    assert claims["answered"] == "confirmed"
    assert claims["first"] == claims["distribution"] == claims["numbers"] == "undecided"


def test_different_requests_are_not_compared() -> None:
    judged = forward.judge(_recording("a", BASE), _recording("b", BASE[:2]))
    assert set(verdicts(judged).values()) == {"undecided"}


def test_the_ports_file_is_read() -> None:
    read = {"removed_bond_reads_as_it_was": True, "rdkit": "2021.03.5", "cases": [
        {"model": "pistachio", "reactants": "A.B", "results": [BASE[0].products], "ms": 12},
        {"model": "pistachio", "reactants": "CO", "failed": "too few atoms", "ms": 1},
    ]}
    recording = forward.from_port(read)
    assert recording.answered == 1
    assert recording.cases[0].named[0] == "CCOCC"
    assert recording.cases[1].failed == "too few atoms"


def test_a_tie_for_first_taken_the_other_way_is_not_another_first_product() -> None:
    one = [_row(1, "CCO", 0.45), _row(2, "CC", 0.45), _row(3, "C", 0.1)]
    other = [_row(1, "CC", 0.45), _row(2, "CCO", 0.45), _row(3, "C", 0.1)]
    judged = forward.judge(_recording("a", [_case("A.B", one)]), _recording("b", [_case("A.B", other)]))
    assert judged.verdict == "confirmed"
    assert judged.stats["first_tied"] == 1
    # Level in one arm only is not a tie.
    uneven = [_row(1, "CC", 0.5), _row(2, "CCO", 0.4), _row(3, "C", 0.1)]
    claims = verdicts(forward.judge(_recording("a", [_case("A.B", one)]), _recording("b", [_case("A.B", uneven)])))
    assert claims["first"] == "refuted"


def test_a_score_in_the_hundred_thousands_is_held_to_its_size() -> None:
    far = [_row(1, "CCOCC", 0.9, score=-150000.0), _row(2, "CCO", 0.06), _row(3, "CC", 0.04)]
    near = [_row(1, "CCOCC", 0.9, score=-150000.2), _row(2, "CCO", 0.06), _row(3, "CC", 0.04)]
    off = [_row(1, "CCOCC", 0.9, score=-150003.0), _row(2, "CCO", 0.06), _row(3, "CC", 0.04)]
    assert verdicts(forward.judge(_recording("a", [_case("A.B", far)]), _recording("b", [_case("A.B", near)])))["numbers"] == "confirmed"
    assert verdicts(forward.judge(_recording("a", [_case("A.B", far)]), _recording("b", [_case("A.B", off)])))["numbers"] == "refuted"


def test_a_cut_in_a_tie_sets_a_moved_distribution_aside_and_room_does_not() -> None:
    missing = [_row(1, "CCOCC", 0.9), _row(2, "CCO", 0.1)]
    tied = forward.Case(model="pistachio", reactants="A.B", products=missing, margins={"kept": 0.4, "core": 0.0, "written": None})
    roomy = tied.model_copy(update={"margins": {"kept": 0.4, "core": 0.2, "written": None}})
    judged = forward.judge(_recording("a", [BASE[0]]), _recording("b", [tied]))
    assert verdicts(judged)["distribution"] == "confirmed"
    assert [one["cut"] for one in judged.stats["cut_in_a_tie"]] == ["core"]
    assert verdicts(forward.judge(_recording("a", [BASE[0]]), _recording("b", [roomy])))["distribution"] == "refuted"
