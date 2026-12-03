"""The live comparison, on arms small enough to break on purpose.

`askcos_verify.live` judges two arms that each expanded with their own
services, so unlike every comparison before it there is no shared recording
to make a difference impossible to misattribute. What is worth testing is
that each allowance excuses what it names and nothing else, and that each
claim says `undecided` when it could not have failed.
"""

from __future__ import annotations

import copy
import json
from typing import Any

from askcos_verify import expansions, live

TARGET = "CC(=O)Oc1ccccc1C(=O)O"
KEY = "template_relevance|bkms_metabolic|100|0.995"


def callees() -> live.Callees:
    return {
        TARGET: {
            "canonical": {
                TARGET: TARGET,
                "CC(=O)O.Oc1ccccc1C(=O)O": "CC(=O)O.O=C(O)c1ccccc1O",
                "CC(=O)Cl.Oc1ccccc1C(=O)O": "CC(=O)Cl.O=C(O)c1ccccc1O",
                "C.C": "C.C",
            },
            "retro": {
                KEY: [
                    {
                        "outcome": "CC(=O)O.Oc1ccccc1C(=O)O",
                        "model_score": 0.6,
                        "normalized_model_score": 0.6,
                    },
                    {
                        "outcome": "CC(=O)Cl.Oc1ccccc1C(=O)O",
                        "model_score": 0.3,
                        "normalized_model_score": 0.3,
                    },
                    {"outcome": "C.C", "model_score": 0.01, "normalized_model_score": 0.01},
                ]
            },
            "plausibility": {
                f"CC(=O)O.O=C(O)c1ccccc1O>>{TARGET}": 0.99,
                f"CC(=O)Cl.O=C(O)c1ccccc1O>>{TARGET}": 0.91,
                f"C.C>>{TARGET}": 0.02,
            },
            "scscore": {"CC(=O)O.O=C(O)c1ccccc1O": 1.4, "CC(=O)Cl.O=C(O)c1ccccc1O": 1.5},
            "price": {
                "CC(=O)O": {"ppg": 1.0, "source": ""},
                "O=C(O)c1ccccc1O": {"ppg": 0.23, "source": ""},
                "CC(=O)Cl": {"ppg": 0.0, "source": ""},
            },
            "rms_molwt": {"CC(=O)O.O=C(O)c1ccccc1O": 106.0, "CC(=O)Cl.O=C(O)c1ccccc1O": 112.0},
            "num_rings": {"CC(=O)O.O=C(O)c1ccccc1O": 1, "CC(=O)Cl.O=C(O)c1ccccc1O": 1},
            "shape": {
                "CC(=O)Cl": {"heavy_atoms": 4, "nonaromatic_ring_bonds": 0, "chiral_centers": 0}
            },
        }
    }


def outcome(name: str, model: float, numerator: float, rank: int) -> expansions.Outcome:
    return expansions.Outcome(
        outcome=name,
        average_model_score=model,
        plausibility=0.95,
        precursor_score=numerator / model,
        precursor_rank=rank,
        scscore=1.4,
        rms_molwt=106.0,
        num_rings=1,
        ranks=[rank],
    )


def recording(arm: str, outcomes: list[expansions.Outcome] | None = None) -> expansions.Recording:
    if outcomes is None:
        outcomes = [
            outcome("CC(=O)O.O=C(O)c1ccccc1O", 0.6, -0.00123, 1),
            outcome("CC(=O)Cl.O=C(O)c1ccccc1O", 0.3, -16.0, 2),
        ]
    return expansions.Recording(
        arm=arm,
        options=expansions.Options(),
        callees=arm,
        expansions=[expansions.Expansion(smiles=TARGET, outcomes=outcomes)],
    )


def verdicts(report: live.Report) -> dict[str, str]:
    return {j.lens: j.verdict for j in report.judgements}


def judged(
    b_callees: live.Callees | None = None,
    b: expansions.Recording | None = None,
    a_callees: live.Callees | None = None,
) -> live.Report:
    return live.judge(
        recording("upstream"),
        b or recording("live"),
        callees() if a_callees is None else a_callees,
        callees() if b_callees is None else b_callees,
    )


def test_an_arm_against_itself_confirms_every_claim() -> None:
    report = judged()
    assert report.verdict == "confirmed", [j.why for j in report.judgements]
    assert set(verdicts(report)) == {
        "canonical",
        "retro",
        "plausibility",
        "scscore",
        "price",
        "properties",
        "precursors",
        "model_scores",
        "numerators",
        "order",
    }


def moved(path: list[Any], value: Any) -> live.Callees:
    out = copy.deepcopy(callees())
    held: Any = out[TARGET]
    for step in path[:-1]:
        held = held[step]
    held[path[-1]] = value
    return out


def test_each_leaf_is_refuted_by_its_own_difference_and_no_other() -> None:
    cases = {
        "canonical": moved(["canonical", "C.C"], "CC"),
        "plausibility": moved(["plausibility", f"C.C>>{TARGET}"], 0.03),
        "scscore": moved(["scscore", "CC(=O)O.O=C(O)c1ccccc1O"], 1.41),
        "price": moved(["price", "CC(=O)Cl"], {"ppg": 2.0, "source": ""}),
        "properties": moved(["num_rings", "CC(=O)O.O=C(O)c1ccccc1O"], 2),
    }
    for lens, other in cases.items():
        found = verdicts(judged(other))
        assert found[lens] == "refuted", lens
        assert [name for name, verdict in found.items() if verdict == "refuted"] == [lens]


def test_a_plausibility_inside_tolerance_on_the_other_side_of_the_threshold_is_refuted() -> None:
    a, b = callees(), callees()
    a[TARGET]["plausibility"][f"C.C>>{TARGET}"] = 0.75
    b[TARGET]["plausibility"][f"C.C>>{TARGET}"] = 0.75 - 1e-9
    report = judged(b, a_callees=a)
    assert verdicts(report)["plausibility"] == "refuted"
    assert "kept by one arm only" in next(
        j.why for j in report.judgements if j.lens == "plausibility"
    )


def test_a_retro_score_inside_the_bound_confirms_and_outside_refutes() -> None:
    near, far = callees(), callees()
    near[TARGET]["retro"][KEY][0]["model_score"] = 0.6 + 5e-5
    far[TARGET]["retro"][KEY][0]["model_score"] = 0.6 + 5e-4
    assert verdicts(judged(near))["retro"] == "confirmed"
    assert verdicts(judged(far))["retro"] == "refuted"


def test_a_result_missing_from_the_tail_is_set_aside_and_one_from_the_top_is_not() -> None:
    tail, top = callees(), callees()
    del tail[TARGET]["retro"][KEY][2]
    del top[TARGET]["retro"][KEY][0]
    report = judged(tail)
    assert verdicts(report)["retro"] == "confirmed"
    assert report.leaves["retro"]["allowed"] == 1
    assert verdicts(judged(top))["retro"] == "refuted"


def test_a_precursor_only_one_arm_kept_is_refuted_unless_the_retro_tail_explains_it() -> None:
    extra = outcome("C.C", 0.01, -4.0, 3)
    both = recording("upstream").expansions[0].outcomes
    with_extra = recording("live", [*both, extra])
    assert verdicts(judged(b=with_extra))["precursors"] == "refuted"

    # The same extra precursor, but the reference's retro answer stopped short
    # of the template it came from: the knife edge, and so set aside.
    short = callees()
    del short[TARGET]["retro"][KEY][2]
    report = live.judge(recording("upstream"), with_extra, short, callees())
    assert verdicts(report)["precursors"] == "confirmed"
    assert report.expansion["excused_at_the_retro_tail"] == 1


def test_a_reordering_refutes_unless_the_pair_tied_exactly() -> None:
    both = recording("upstream").expansions[0].outcomes
    report = judged(b=recording("live", both[::-1]))
    assert verdicts(report)["order"] == "refuted"
    assert report.expansion["reordered"] == 1 and report.expansion["same_order"] == 0
    assert report.expansion["widest_score_gap_reordered"] > 0

    # Two outcomes of one template: one model score, one numerator, one score.
    tied = [outcome("CC(=O)O.O=C(O)c1ccccc1O", 0.6, -16.0, 1), outcome("CCO.OCC", 0.6, -16.0, 1)]
    report = live.judge(
        recording("upstream", tied), recording("live", tied[::-1]), callees(), callees()
    )
    assert verdicts(report)["order"] == "confirmed"
    assert report.expansion["reordered"] == 1


def test_a_report_with_a_one_sided_answer_is_still_json() -> None:
    lost = copy.deepcopy(callees())
    lost[TARGET]["retro"][KEY] = None
    report = judged(lost)
    assert verdicts(report)["retro"] == "refuted"
    json.dumps(report.as_json(), allow_nan=False)


def test_a_numerator_that_moved_is_refuted_while_a_model_score_inside_the_bound_is_not() -> None:
    drifted = recording(
        "live",
        [
            outcome("CC(=O)O.O=C(O)c1ccccc1O", 0.6 + 5e-5, -0.00123, 1),
            outcome("CC(=O)Cl.O=C(O)c1ccccc1O", 0.3, -16.0, 2),
        ],
    )
    assert judged(b=drifted).verdict == "confirmed"
    repriced = recording(
        "live",
        [
            outcome("CC(=O)O.O=C(O)c1ccccc1O", 0.6, -0.00123, 1),
            outcome("CC(=O)Cl.O=C(O)c1ccccc1O", 0.3, -18.0, 2),
        ],
    )
    found = verdicts(judged(b=repriced))
    assert found["numerators"] == "refuted" and found["model_scores"] == "confirmed"


def test_claims_that_could_not_have_failed_are_undecided() -> None:
    one_sided = callees()
    for name in one_sided[TARGET]["plausibility"]:
        one_sided[TARGET]["plausibility"][name] = 0.9
    assert (
        verdicts(judged(one_sided, a_callees=copy.deepcopy(one_sided)))["plausibility"]
        == "undecided"
    )

    unpriced = callees()
    for name in unpriced[TARGET]["price"]:
        unpriced[TARGET]["price"][name] = {"ppg": 0.0, "source": ""}
    assert verdicts(judged(unpriced, a_callees=copy.deepcopy(unpriced)))["price"] == "undecided"

    dead = recording("upstream", [])
    assert (
        verdicts(live.judge(dead, recording("live", []), callees(), callees()))["precursors"]
        == "undecided"
    )

    assert verdicts(judged({}))["canonical"] == "undecided"


def test_a_molecule_only_the_reference_could_expand_is_a_finding() -> None:
    refused = expansions.Recording(
        arm="live",
        options=expansions.Options(),
        callees="live",
        expansions=[expansions.Expansion(smiles=TARGET, refused="the live runtime failed: x")],
    )
    report = judged(b=refused)
    assert verdicts(report)["precursors"] == "refuted"


def test_arms_asked_different_questions_are_not_judged() -> None:
    other = recording("live")
    other.options.filter_threshold = 0.5
    assert judged(b=other).verdict == "undecided"
