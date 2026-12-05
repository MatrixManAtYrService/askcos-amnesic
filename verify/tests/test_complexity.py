"""What the scscore comparison refuses, and what it can tell apart.

The lesson of today, applied before the experiment runs: a claim is worth
having only if something could make it refuse, and a comparison is worth
running only if it refuses the cases where it could not mean anything. These
are those cases, each one a mistake that is easy to make — a re-converted
model, a corpus that drifted, a port whose arithmetic is off — and each one
something that would otherwise arrive as a page of score differences.
"""

from __future__ import annotations

import pytest

from askcos_verify import compare, complexity

UPSTREAM = {
    "fp_len": complexity.UPSTREAM_FP_LEN,
    "fp_radius": complexity.UPSTREAM_FP_RADIUS,
    "use_chirality": complexity.UPSTREAM_USE_CHIRALITY,
    "score_scale": complexity.UPSTREAM_SCORE_SCALE,
}


def recording(arm: str = "upstream", scores=None, **over) -> complexity.Recording:
    scores = {"CCO": 1.0, "CC(=O)Oc1ccccc1C(=O)O": 1.5930636} if scores is None else scores
    return complexity.Recording(
        arm=arm,
        cases=[complexity.Case(smiles=s, score=v) for s, v in scores.items()],
        **{**UPSTREAM, **over},
    )


def claim(judged, lens: str):
    return next(j for j in judged.judgements if j.lens == lens)


def test_an_implementation_is_equivalent_to_itself() -> None:
    judged = compare.judge_complexity(recording("left"), recording("right"))
    assert judged.verdict == "confirmed"
    assert claim(judged, "complexity-scores").why.endswith("worst 0")


def test_a_score_past_the_tolerance_refutes_and_says_which_molecule() -> None:
    moved = recording("moved", scores={"CCO": 1.0, "CC(=O)Oc1ccccc1C(=O)O": 1.6})
    judged = compare.judge_complexity(recording(), moved)
    assert judged.verdict == "refuted"
    assert "CC(=O)Oc1ccccc1C(=O)O moved by" in claim(judged, "complexity-scores").why


def test_a_difference_inside_the_tolerance_confirms() -> None:
    # 6.3e-7 is what the port and upstream's numpy actually differ by, and it
    # is accumulation order in f32 rather than a disagreement: see
    # `complexity`'s docstring. A comparison that refuted this would refute
    # every run for ever.
    close = recording("close", scores={"CCO": 1.0, "CC(=O)Oc1ccccc1C(=O)O": 1.5930636 + 6.3e-7})
    assert compare.judge_complexity(recording(), close).verdict == "confirmed"


def test_a_molecule_one_arm_could_not_parse_is_a_parsing_difference() -> None:
    """The quirk that would otherwise read as a very low complexity.

    Upstream scores 0.0 for an empty fingerprint, and the model's own range
    starts at 1.0, so a 0.0 against a 2.0 is two RDKits disagreeing about a
    SMILES — not two networks disagreeing about a molecule.
    """
    theirs = recording("theirs", scores={"CCO": 1.0, "weird": 0.0})
    ours = recording("ours", scores={"CCO": 1.0, "weird": 2.0})
    judged = compare.judge_complexity(theirs, ours)
    assert judged.verdict == "refuted"
    assert claim(judged, "parsed").verdict == "refuted"
    # And the scores are not judged, because what they are about has moved.
    assert claim(judged, "complexity-scores").verdict == "undecided"
    assert "see `parsed`" in claim(judged, "complexity-scores").why


def test_a_fingerprint_that_is_not_upstreams_is_not_compared() -> None:
    judged = compare.judge_complexity(recording(), recording("wide", fp_len=2048))
    assert judged.verdict == "undecided"
    assert all("not upstream's" in j.why for j in judged.judgements)


def test_two_arms_wrong_in_the_same_way_still_do_not_confirm() -> None:
    """Why the check is against upstream's constants and not between the arms.

    A port converted at 2048 bits, compared with a reference recorded through
    the same mistake, agrees perfectly — and means nothing. Checking each arm
    against the numbers in upstream's source is what makes that impossible.
    """
    both = compare.judge_complexity(recording("a", fp_len=2048), recording("b", fp_len=2048))
    assert both.verdict == "undecided"


def test_chirality_turned_off_is_also_refused() -> None:
    # Upstream fingerprints with chirality on. Off, the two enantiomers of
    # alanine score the same, which is wrong quietly rather than loudly.
    judged = compare.judge_complexity(recording(), recording("flat", use_chirality=False))
    assert judged.verdict == "undecided"


def test_arms_that_scored_different_corpora_are_not_compared() -> None:
    other = recording("other", scores={"CCO": 1.0, "CCC": 1.1})
    judged = compare.judge_complexity(recording(), other)
    assert judged.verdict == "undecided"
    assert "different corpora" in judged.judgements[0].why


def test_a_port_whose_arithmetic_drifted_is_not_compared() -> None:
    """The probes guard, and the reason it comes before the molecules.

    If the port's own arithmetic no longer matches the scores upstream's numpy
    gives for fixed fingerprints, then a molecule-level difference says
    nothing about fingerprinting — which is the only thing this experiment can
    actually learn, since upstream's service never returns a fingerprint.
    """
    drifted = recording("drifted")
    drifted = drifted.model_copy(
        update={"probes": complexity.Probes(compared=204, worst=1e-3)}
    )
    judged = compare.judge_complexity(recording(), drifted)
    assert judged.verdict == "undecided"
    assert "past the" in judged.judgements[0].why


def test_a_passing_probe_check_does_not_block_anything() -> None:
    fine = recording("fine").model_copy(
        update={"probes": complexity.Probes(compared=204, worst=6.3e-7)}
    )
    assert compare.judge_complexity(recording(), fine).verdict == "confirmed"


def test_unscored_and_saturated_are_counted_for_the_report() -> None:
    r = recording(scores={"a": 0.0, "b": 1.0, "c": 5.0, "d": 2.5})
    # The ends of the clamped sigmoid are exact, so they are worth reporting:
    # a run where everything saturates is one where the model said nothing.
    assert (r.unscored, r.saturated) == (1, 2)


def test_the_tolerance_is_the_callers_to_set() -> None:
    close = recording("close", scores={"CCO": 1.0, "CC(=O)Oc1ccccc1C(=O)O": 1.5930636 + 1e-5})
    assert compare.judge_complexity(recording(), close).verdict == "refuted"
    assert compare.judge_complexity(recording(), close, tolerance=1e-4).verdict == "confirmed"


def test_a_recording_round_trips_through_json() -> None:
    # The arms exchange these as files on the fermenter, so a field that does
    # not survive the trip would be a silent zero.
    r = recording()
    again = complexity.Recording.model_validate_json(r.model_dump_json())
    assert again == r
    with pytest.raises(ValueError):
        complexity.Recording.model_validate_json('{"arm": "x"}')
