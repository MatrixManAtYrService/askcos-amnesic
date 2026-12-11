"""The condition recommender's comparison: what it confirms, refutes and
will not decide."""

from __future__ import annotations

from askcos_verify import conditions


def _case(reaction: str, shift: float = 0.0, reagent: str = "CCN(CC)CC") -> conditions.Case:
    rows = [
        [10.7 + shift, "ClCCl", reagent, "", 4, True],
        [12.3 + shift, "C1CCOC1", reagent, "", 4, True],
        [55.0 + shift, "", "", "", None, False],
    ]
    return conditions.Case(
        reaction=reaction,
        uncleaned={"conditions": rows, "scores": [0.14 * (1 + shift), 0.05, 0.01]},
        cleaned=[row[:4] for row in rows],
    )


def _failed(reaction: str) -> conditions.Case:
    return conditions.Case(reaction=reaction, failed={"uncleaned": "500", "cleaned": "500"})


def _recording(arm: str, cases: list[conditions.Case], **more: object) -> conditions.Recording:
    return conditions.Recording(arm=arm, n_conditions=18, cases=cases, **more)


BASE = [_case("A>>B"), _case("C>>D"), _failed("CCO")]


def verdicts(comparison: conditions.Comparison) -> dict[str, str]:
    return {j.lens: j.verdict for j in comparison.judgements}


def test_an_arm_is_equivalent_to_itself() -> None:
    judged = conditions.judge(_recording("a", BASE), _recording("b", BASE))
    assert judged.verdict == "confirmed"
    assert verdicts(judged) == dict.fromkeys(conditions.CLAIMS, "confirmed")
    assert judged.stats["both_answered"] == 2 and judged.stats["both_failed"] == 1


def test_another_reagent_is_refuted_as_a_condition_and_not_as_a_number() -> None:
    other = [_case("A>>B", reagent="O=C([O-])[O-].[K+]"), *BASE[1:]]
    judged = conditions.judge(_recording("a", BASE), _recording("b", other))
    found = verdicts(judged)
    assert found["conditions"] == "refuted" and found["cleaned"] == "refuted"
    assert found["answered"] == "confirmed"
    # The numbers of the reaction that agrees are still compared.
    assert found["numbers"] == "confirmed"


def test_two_conditions_the_other_way_round_are_refuted() -> None:
    swapped = BASE[0].model_copy(deep=True)
    rows = swapped.uncleaned["conditions"]
    rows[0], rows[1] = rows[1], rows[0]
    judged = conditions.judge(_recording("a", BASE), _recording("b", [swapped, *BASE[1:]]))
    assert verdicts(judged)["conditions"] == "refuted"


def test_a_moved_temperature_is_refuted_as_a_number_alone() -> None:
    judged = conditions.judge(_recording("a", BASE), _recording("b", [_case("A>>B", shift=0.5), *BASE[1:]]))
    found = verdicts(judged)
    assert found["numbers"] == "refuted"
    assert found["conditions"] == "confirmed" and found["cleaned"] == "confirmed"


def test_a_difference_inside_the_tolerance_is_confirmed_and_said() -> None:
    judged = conditions.judge(_recording("a", BASE), _recording("b", [_case("A>>B", shift=1e-5), *BASE[1:]]))
    assert judged.verdict == "confirmed"
    assert 0 < judged.stats["worst_temperature"] < conditions.TEMPERATURE_TOLERANCE


def test_one_arm_failing_where_the_other_answers_is_refuted() -> None:
    judged = conditions.judge(_recording("a", BASE), _recording("b", [BASE[0], _failed("C>>D"), BASE[2]]))
    assert verdicts(judged)["answered"] == "refuted"


def test_different_corpora_are_not_compared() -> None:
    judged = conditions.judge(_recording("a", BASE), _recording("b", BASE[:2]))
    assert judged.verdict == "undecided"


def test_another_fingerprint_is_not_compared() -> None:
    judged = conditions.judge(_recording("a", BASE), _recording("b", BASE, fp_len=2048))
    assert judged.verdict == "undecided"
    assert "fingerprint" in judged.judgements[0].why


def test_two_arms_that_failed_everything_confirm_nothing_about_conditions() -> None:
    nothing = [_failed("CCO"), _failed("C((>>C")]
    judged = conditions.judge(_recording("a", nothing), _recording("b", nothing))
    found = verdicts(judged)
    assert found["answered"] == "confirmed"
    assert found["conditions"] == "undecided" and found["numbers"] == "undecided"


def test_the_margin_is_the_nearest_two_scores() -> None:
    # Of 0.14, 0.05 and 0.01: the first two are the nearer, relatively.
    assert abs(_recording("a", BASE).margin - (0.14 - 0.05) / 0.14) < 1e-12
    assert _recording("a", [_failed("CCO")]).margin is None


def test_the_ports_file_is_read() -> None:
    read = conditions.from_port({
        "n_conditions": 18, "fp_len": 16384, "fp_radius": 2, "use_chirality": True, "use_features": False,
        "cases": [
            {"reaction": "A>>B", "uncleaned": {"result": {"conditions": [], "scores": []}}, "cleaned": {"result": []}},
            {"reaction": "CCO", "uncleaned": {"failed": "not a reaction"}, "cleaned": {"failed": "not a reaction"}},
        ],
    })
    assert read.answered == 1
    assert read.cases[1].failed == {"uncleaned": "not a reaction", "cleaned": "not a reaction"}
