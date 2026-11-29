"""What the cumulative-probability cut sets aside, and what it must not.

The rule exists to stop float rounding being reported as disagreement. The
danger in such a rule is that it also hides real disagreement, so most of
these tests are about where it refuses to apply: not in the middle of a list,
not without the logits to decide it, and not asymmetrically.
"""

from __future__ import annotations

import json
import math

import pytest

from askcos_verify import compare, cut
from askcos_verify.lenses import read_candidate, read_upstream

# Logits whose softmax is exactly [0.9, 0.09, 0.009, 0.001]: the cumulative
# reaches 0.999 at rank 3 and nowhere else, so rank 3 is the boundary and ranks
# 1 and 2 are a long way inside it. The fourth template is what makes the
# first three sum to 0.999 rather than to 1 — softmax normalises, so a
# distribution of three could not sit at the threshold at all.
LOGITS = [math.log(p) for p in (0.9, 0.09, 0.009, 0.001)]
CUT_AT_THREE = {"CCO": LOGITS}


def candidate(ranks, answers=None):
    """A digest with one case, whose answers sit at `ranks`."""
    answers = answers or [{"id": f"t{r}", "precursors": ["CC=O"]} for r in ranks]
    return {
        "rdkit_version": "x",
        "cases": [
            {
                "smiles": "CCO",
                "canonical": "CCO",
                "bits": 1,
                "fp": [80],
                "templates": len(answers),
                "answers": answers,
                "ranks": ",".join(str(r) for r in ranks),
                "sha": "whatever",
            }
        ],
    }


def write(tmp_path, name, payload):
    path = tmp_path / name
    path.write_text(json.dumps(payload))
    return path


def arm(tmp_path, name, ranks, answers=None):
    return read_candidate(write(tmp_path, name, candidate(ranks, answers)), arm=name)


def test_the_cumulative_is_the_comparator_s(tmp_path) -> None:
    prefix = cut.cumulative(LOGITS)
    assert prefix[0] == 0.0  # Rank numbers are 1-based and index this directly.
    assert prefix[1] == pytest.approx(0.9)
    assert prefix[3] == pytest.approx(0.999)
    assert cut.at_boundary(prefix, 3) and not cut.at_boundary(prefix, 2)


def test_a_trailing_answer_at_the_cut_is_set_aside(tmp_path) -> None:
    got = cut.apply(arm(tmp_path, "tab", (1, 2, 3)), CUT_AT_THREE)
    assert got.set_aside == 1 and got.applied
    assert [a.template_id for a in got.recording.cases[0].answers] == ["t1", "t2"]
    assert got.recording.cases[0].ranks == (1, 2)


def test_an_answer_that_is_not_at_the_cut_is_kept(tmp_path) -> None:
    # The whole point: the rule may only touch the end of the list, where
    # rounding decides inclusion. Anywhere else a difference is a finding.
    got = cut.apply(arm(tmp_path, "tab", (1, 2)), CUT_AT_THREE)
    assert got.set_aside == 0
    assert len(got.recording.cases[0].answers) == 2


def test_without_logits_a_recording_is_left_alone_and_said_to_be(tmp_path) -> None:
    got = cut.apply(arm(tmp_path, "tab", (1, 2, 3)), {})
    assert got.set_aside == 0 and not got.applied
    assert got.undecided == ("CCO",)
    assert len(got.recording.cases[0].answers) == 3


def test_the_cut_is_applied_per_arm_not_between_them(tmp_path) -> None:
    # The comparator trims the longer list down to the shorter one, which makes
    # the result depend on what it is being compared against. Narrowing each
    # arm on its own keeps `Same` an equivalence: both lose the answer that
    # rounding decides, whether or not the other side kept it.
    both = [cut.apply(arm(tmp_path, f"a{i}", (1, 2, 3)), CUT_AT_THREE) for i in (0, 1)]
    assert [c.set_aside for c in both] == [1, 1]


def test_the_cut_turns_a_boundary_difference_into_agreement(tmp_path) -> None:
    longer = arm(tmp_path, "upstream", (1, 2, 3))
    shorter = arm(tmp_path, "tab", (1, 2))

    without = compare.judge(longer, shorter)
    assert without.verdict == "refuted" and without.cut is None
    assert without.boundary_only  # The shape is visible; the rule is not applied.

    with_logits = compare.judge(longer, shorter, logits=CUT_AT_THREE)
    assert with_logits.verdict == "confirmed"
    assert with_logits.cut["set_aside"] == {"upstream": 1, "tab": 0}


def test_the_cut_does_not_rescue_a_real_disagreement(tmp_path) -> None:
    # Same lengths, same ranks, different precursors at rank 1. No cut can
    # touch that, and the verdict must stay refuted with the logits present.
    mine = arm(tmp_path, "upstream", (1, 2))
    theirs = arm(
        tmp_path,
        "tab",
        (1, 2),
        answers=[{"id": "t1", "precursors": ["CC=S"]}, {"id": "t2", "precursors": ["CC=O"]}],
    )
    got = compare.judge(mine, theirs, logits=CUT_AT_THREE)
    assert got.verdict == "refuted" and got.cut["set_aside"] == {"upstream": 0, "tab": 0}


def test_scores_lose_the_same_tail_as_the_answers(tmp_path) -> None:
    # Upstream's scores run parallel to its answers, so a set-aside answer must
    # take its score with it or the score claim is judged on a template the
    # answer claim no longer includes.
    upstream = {
        "upstream_inputs": {"cases": {"CCO": {"canonical": "CCO", "bits": [80]}}},
        "cases": [
            {
                "smiles": "CCO",
                "response": {
                    "templates": [
                        {"_id": "t1", "template_rank": 1, "template_score": 0.9},
                        {"_id": "t2", "template_rank": 2, "template_score": 0.09},
                        {"_id": "t3", "template_rank": 3, "template_score": 0.009},
                    ],
                    "reactants": ["CC=O", "CC=O", "CC=O"],
                },
            }
        ],
    }
    got = cut.apply(read_upstream(write(tmp_path, "up.json", upstream)), CUT_AT_THREE)
    case = got.recording.cases[0]
    assert got.set_aside == 1
    assert len(case.answers) == len(case.scores) == 2
    assert [s.template_id for s in case.scores] == ["t1", "t2"]
