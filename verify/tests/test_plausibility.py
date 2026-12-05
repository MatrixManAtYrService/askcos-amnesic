"""What the fast_filter comparison refuses, and what it can tell apart.

Same discipline as `test_complexity.py`: a claim is worth having only if
something could make it refuse. Two of these cases are specific to this model
and are the reason it is not just scscore with different numbers — the
threshold turns a score into a decision, and an unreadable molecule scores
*near 1.0* rather than standing out below the range.
"""

from __future__ import annotations

import pytest

from askcos_verify import compare, plausibility

UPSTREAM = {
    "fp_len": plausibility.UPSTREAM_FP_LEN,
    "fp_radius": plausibility.UPSTREAM_FP_RADIUS,
    "use_chirality": plausibility.UPSTREAM_USE_CHIRALITY,
    "use_features": plausibility.UPSTREAM_USE_FEATURES,
    "threshold": plausibility.UPSTREAM_THRESHOLD,
}

# A plausible reaction and an implausible one, either side of the threshold.
SCORES = {"CC=O>>CCO": 0.9612, "CC>>CCO": 0.0131}


def recording(arm: str = "upstream", scores=None, bits=False, **over) -> plausibility.Recording:
    scores = SCORES if scores is None else scores
    threshold = over.get("threshold", UPSTREAM["threshold"])
    return plausibility.Recording(
        arm=arm,
        cases=[
            plausibility.Case(
                reaction=reaction,
                score=score,
                passes=plausibility.keeps(score, threshold),
                product_bits=[1, 2] if bits else None,
                reactant_bits=[1, 3] if bits else None,
            )
            for reaction, score in scores.items()
        ],
        **{**UPSTREAM, **over},
    )


def claim(judged, lens: str):
    return next(j for j in judged.judgements if j.lens == lens)


def test_an_implementation_is_equivalent_to_itself() -> None:
    judged = compare.judge_plausibility(recording("left"), recording("right"))
    assert judged.verdict == "confirmed"
    assert claim(judged, "plausibility-scores").why.endswith("worst 0")
    assert claim(judged, "passes").verdict == "confirmed"


def test_a_difference_that_does_not_cross_the_threshold_confirms_both_claims() -> None:
    # 3.5e-6 is what the port and TensorFlow actually differ by over the
    # probes. Neither reaction is anywhere near 0.75, so no decision moves and
    # the comparison should say so rather than reporting a difference.
    close = recording("close", scores={k: v + 3.5e-6 for k, v in SCORES.items()})
    judged = compare.judge_plausibility(recording(), close)
    assert judged.verdict == "confirmed"
    assert claim(judged, "passes").differences == 0


def test_a_tiny_difference_that_crosses_the_threshold_is_refuted() -> None:
    """The reason `passes` is judged at all.

    A score that sits on the threshold can move by less than the score
    tolerance and still change what a search does. Judging only the numbers
    would call this agreement.
    """
    theirs = recording("theirs", scores={"CC=O>>CCO": 0.7500001})
    ours = recording("ours", scores={"CC=O>>CCO": 0.7499999})
    judged = compare.judge_plausibility(theirs, ours)
    assert judged.verdict == "refuted"
    assert claim(judged, "passes").verdict == "refuted"
    # ...while the scores themselves are well inside the tolerance, which is
    # exactly the case a score-only comparison would miss.
    assert claim(judged, "plausibility-scores").verdict == "confirmed"


def test_a_score_past_the_tolerance_refutes_and_says_which_reaction() -> None:
    moved = recording("moved", scores={**SCORES, "CC>>CCO": 0.02})
    judged = compare.judge_plausibility(recording(), moved)
    assert judged.verdict == "refuted"
    assert "CC>>CCO moved by" in claim(judged, "plausibility-scores").why


def test_a_different_threshold_is_a_different_question() -> None:
    judged = compare.judge_plausibility(recording(), recording("lax", threshold=0.5))
    assert judged.verdict == "undecided"
    assert "threshold" in judged.judgements[0].why


def test_a_fingerprint_that_is_not_upstreams_is_not_compared() -> None:
    judged = compare.judge_plausibility(recording(), recording("narrow", fp_len=1024))
    assert judged.verdict == "undecided"
    assert all("not upstream's" in j.why for j in judged.judgements)


def test_scscores_fingerprint_is_not_this_models() -> None:
    """The cross-model mistake, caught by name.

    scscore uses 1024 bits *with* chirality; this model uses 2048 *without*.
    One shared fingerprint helper would get one of them wrong and still look
    right, so each arm is checked against the constants in upstream's own
    source.
    """
    as_scscore = recording("as_scscore", fp_len=1024, use_chirality=True)
    judged = compare.judge_plausibility(recording(), as_scscore)
    assert judged.verdict == "undecided"
    why = judged.judgements[0].why
    assert "fp_len" in why and "use_chirality" in why


def test_two_arms_wrong_in_the_same_way_still_do_not_confirm() -> None:
    both = compare.judge_plausibility(
        recording("a", use_chirality=True), recording("b", use_chirality=True)
    )
    assert both.verdict == "undecided"


def test_arms_that_scored_different_corpora_are_not_compared() -> None:
    other = recording("other", scores={"CC=O>>CCO": 0.9612, "CCC>>CCO": 0.5})
    judged = compare.judge_plausibility(recording(), other)
    assert judged.verdict == "undecided"
    assert "different corpora" in judged.judgements[0].why


def test_a_port_whose_arithmetic_drifted_is_not_compared() -> None:
    drifted = recording("drifted").model_copy(
        update={"probes": plausibility.Probes(compared=291, worst=1e-3, inside=262)}
    )
    judged = compare.judge_plausibility(recording(), drifted)
    assert judged.verdict == "undecided"
    assert "past the" in judged.judgements[0].why


def test_a_probe_set_that_saturated_is_not_evidence() -> None:
    """The fault this repository keeps finding in its own instruments.

    A trained filter on made-up fingerprints returns exactly 0.0 or 1.0, and
    the sigmoid swallows every difference in the trunk before it reaches the
    comparison. Such a probe check reports a worst difference of zero and
    means nothing by it, so a run where none of the probes landed inside the
    range is refused rather than believed.
    """
    saturated = recording("saturated").model_copy(
        update={"probes": plausibility.Probes(compared=291, worst=0.0, inside=0)}
    )
    judged = compare.judge_plausibility(recording(), saturated)
    assert judged.verdict == "undecided"
    assert "saturated" in judged.judgements[0].why


def test_a_passing_probe_check_does_not_block_anything() -> None:
    fine = recording("fine").model_copy(
        update={"probes": plausibility.Probes(compared=291, worst=3.5e-6, inside=262)}
    )
    assert compare.judge_plausibility(recording(), fine).verdict == "confirmed"


def test_readability_is_not_claimed_when_only_one_arm_reports_fingerprints() -> None:
    """Not an undecided claim: a question that cannot be put to upstream.

    Its service returns a score and never a fingerprint, so asking it which
    molecules it could read would refute every reaction for the wrong reason —
    and an undecided claim would make the whole run undecided, hiding the two
    claims that did hold. The count stays in the stats, where it is visible
    without pretending to be a comparison.
    """
    judged = compare.judge_plausibility(recording(), recording("tab", bits=True))
    assert judged.verdict == "confirmed"
    assert [j.lens for j in judged.judgements] == ["passes", "plausibility-scores"]
    assert judged.stats["unreadable"] == {"upstream": None, "tab": 0}


def test_readability_is_judged_when_both_arms_report_fingerprints() -> None:
    theirs = recording("theirs", bits=True)
    ours = recording("ours", bits=True)
    ours.cases[0].product_bits = None
    judged = compare.judge_plausibility(theirs, ours)
    assert judged.verdict == "refuted"
    assert claim(judged, "readable").verdict == "refuted"


def test_counts_that_say_whether_the_run_was_informative() -> None:
    r = recording(
        scores={"a>>b": 0.9, "c>>d": 0.1, "e>>f": 0.75 + 1e-6, "g>>h": 0.2}, bits=True
    )
    # Reactions kept, and reactions close enough to the threshold that a
    # difference inside the score tolerance could still flip one.
    assert (r.passing, r.borderline) == (2, 1)
    r.cases[0].reactant_bits = None
    assert r.unreadable == 1


def test_a_recording_round_trips_through_json() -> None:
    # The arms exchange these as files on the fermenter, so a field that did
    # not survive the trip would be a silent zero.
    r = recording(bits=True)
    again = plausibility.Recording.model_validate_json(r.model_dump_json())
    assert again == r
    with pytest.raises(ValueError):
        plausibility.Recording.model_validate_json('{"arm": "x"}')


def test_the_margin_says_whether_the_decision_claim_was_stressed() -> None:
    """The honest footnote to a `passes` that confirmed.

    If no score comes near the threshold then the two arms could hardly have
    disagreed about a decision, so the claim held without being tested. Run 33
    measured a margin of 5.3e-4 over 287 reactions: 136 times the port's worst
    difference, so the claim had headroom without being unreachable. Worth
    reading next to the confirmation rather than instead of it.
    """
    wide = recording(scores={"a>>b": 0.99, "c>>d": 0.01})
    tight = recording(scores={"a>>b": 0.7501, "c>>d": 0.01})
    assert wide.margin == pytest.approx(0.24)
    assert tight.margin == pytest.approx(0.0001)
    judged = compare.judge_plausibility(wide, wide.model_copy(update={"arm": "again"}))
    assert judged.stats["margin"] == {"upstream": pytest.approx(0.24), "again": pytest.approx(0.24)}


def test_a_score_exactly_on_the_threshold_is_kept() -> None:
    """Upstream rejects, it does not accept — so the boundary belongs to `keeps`.

    `ExpandOneController.get_outcomes` reads

        if plausibility < fast_filter_threshold:
            continue

    which keeps a precursor whose score is exactly the threshold. Three arms
    of this comparison each spelled that out as `score > threshold` and so
    each discarded it; found by reading upstream's controller for phase 5,
    after run 33 had already confirmed with the wrong rule on both sides. No
    reaction in the corpus sat on 0.75, so nothing it reported was wrong — but
    the rule the comparison enforced was not the rule upstream applies, and an
    agreement under a shared mistake is the failure mode this suite exists to
    refuse.
    """
    assert plausibility.keeps(0.75) is True
    assert plausibility.keeps(0.75 - 1e-12) is False
    assert plausibility.keeps(1.0) is True
    # The saturating ends, which this model actually produces: an unreadable
    # molecule scores ~1.0 and is kept, the floor is 0.0 and is discarded.
    assert plausibility.keeps(0.0) is False

    on_it = recording(scores={"a>>b": plausibility.UPSTREAM_THRESHOLD})
    assert [case.passes for case in on_it.cases] == [True]
    assert on_it.passing == 1
