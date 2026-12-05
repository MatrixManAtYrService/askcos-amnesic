"""What the run claims, and what it refuses to claim.

A comparison is only worth as much as its ability to come back refuted, so
most of these are about that: an empty comparison must not pass, a consequence
must not be reported as a finding, and a claim nobody can decide must not be
made at all.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from askcos_verify import compare
from askcos_verify.lenses import read_candidate, read_upstream

GOLDEN = Path(__file__).resolve().parents[2] / "golden"

# Upstream's shape: one row per (template, precursor) pair, grouped by rank.
UPSTREAM = {
    "upstream_inputs": {
        "rdkit_version": "2021.03.5",
        "cases": {"CCO": {"canonical": "CCO", "bits": [80, 222, 294]}},
    },
    "cases": [
        {
            "smiles": "CCO",
            "response": {
                "templates": [
                    {"_id": "t1", "template_rank": 1, "template_score": 0.35310158133506775},
                    {"_id": "t2", "template_rank": 3, "template_score": 0.1},
                ],
                "reactants": ["CC=O", "CCBr"],
            },
        }
    ],
}

# The candidate's shape: the digest the page writes.
CANDIDATE = {
    "rdkit_version": "2021.03.5",
    "cases": [
        {
            "smiles": "CCO",
            "canonical": "CCO",
            "bits": 3,
            "fp": [80, 222, 294],
            "templates": 2,
            "answers": [
                {"id": "t1", "precursors": ["CC=O"]},
                {"id": "t2", "precursors": ["CCBr"]},
            ],
            "ranks": "1,3",
            "sha": "whatever",
        }
    ],
}


def write(tmp_path, name, payload):
    path = tmp_path / name
    path.write_text(json.dumps(payload))
    return path


def arms(tmp_path, upstream=UPSTREAM, candidate=CANDIDATE):
    return (
        read_upstream(write(tmp_path, "up.json", upstream), arm="upstream"),
        read_candidate(write(tmp_path, "tab.json", candidate), arm="tab"),
    )


def verdicts(comparison):
    return {j.lens: j.verdict for j in comparison.judgements}


def test_two_arms_that_agree_are_confirmed(tmp_path) -> None:
    got = compare.judge(*arms(tmp_path))
    assert got.verdict == "confirmed"
    assert got.compared == 1
    assert verdicts(got) == {"model-input": "confirmed", "answers": "confirmed"}


def test_sharing_no_molecule_is_undecided_not_confirmed(tmp_path) -> None:
    # The failure mode this exists for: a run whose arms answered different
    # corpora compares nothing, and nothing is trivially the same.
    other = json.loads(json.dumps(CANDIDATE))
    other["cases"][0]["smiles"] = "CCC"
    got = compare.judge(*arms(tmp_path, candidate=other))
    assert got.verdict == "undecided" and got.compared == 0


def test_a_different_question_makes_the_answers_undecided(tmp_path) -> None:
    # Different fingerprints mean the arms asked the model different things.
    # Every answer difference after that is a consequence, and reporting
    # consequences as findings is how a real cause gets buried.
    bits = json.loads(json.dumps(CANDIDATE))
    bits["cases"][0]["fp"] = [80, 222, 295]
    bits["cases"][0]["answers"][0]["precursors"] = ["CC=S"]
    got = compare.judge(*arms(tmp_path, candidate=bits))
    assert verdicts(got) == {"model-input": "refuted", "answers": "undecided"}
    assert got.verdict == "refuted"


def test_a_precursor_difference_is_refuted_and_quoted(tmp_path) -> None:
    changed = json.loads(json.dumps(CANDIDATE))
    changed["cases"][0]["answers"][0]["precursors"] = ["CC=S"]
    got = compare.judge(*arms(tmp_path, candidate=changed))
    answers = next(j for j in got.judgements if j.lens == "answers")
    assert answers.verdict == "refuted" and answers.differences == 1
    assert answers.deltas[0]["key"] == {"smiles": "CCO", "position": 0}
    assert not got.boundary_only  # Both arms applied this template: not a cutoff.


def test_a_trailing_answer_is_labelled_a_boundary_and_still_refutes(tmp_path) -> None:
    # The real divergence between upstream and the tab arm is one molecule
    # where upstream kept one more template than the tab did, and it was its
    # last. That is the shape the cumulative-probability cutoff makes, so the
    # report says so — but it does not pass, because only the logits can show
    # that it really is one.
    fewer = json.loads(json.dumps(CANDIDATE))
    fewer["cases"][0]["answers"] = fewer["cases"][0]["answers"][:1]
    fewer["cases"][0]["ranks"] = "1"
    got = compare.judge(*arms(tmp_path, candidate=fewer))
    assert got.verdict == "refuted" and got.boundary_only
    answers = next(j for j in got.judgements if j.lens == "answers")
    assert "beyond where the other stopped" in answers.why


def test_rank_numbers_are_reported_and_never_claimed(tmp_path) -> None:
    moved = json.loads(json.dumps(CANDIDATE))
    moved["cases"][0]["ranks"] = "1,4"  # An unapplied template swapped above them.
    got = compare.judge(*arms(tmp_path, candidate=moved))
    assert got.verdict == "confirmed"
    assert got.rank_differences == 1
    assert "ranks" not in verdicts(got)


def test_scores_are_claimed_only_when_both_arms_have_them(tmp_path) -> None:
    # The candidate's pipeline drops scores, so between upstream and the tab
    # there is no claim to make. A claim nobody can decide, reported as
    # undecided on every single run, would make the verdict meaningless.
    assert "scores" not in verdicts(compare.judge(*arms(tmp_path)))

    close = json.loads(json.dumps(UPSTREAM))
    close["cases"][0]["response"]["templates"][0]["template_score"] += 7.004e-07
    a = read_upstream(write(tmp_path, "a.json", UPSTREAM), arm="x86_64")
    b = read_upstream(write(tmp_path, "b.json", close), arm="aarch64")
    within = compare.judge(a, b)
    assert within.verdict == "confirmed" and within.scores["within"]
    assert within.scores["worst"] == pytest.approx(7.004e-07)

    far = json.loads(json.dumps(UPSTREAM))
    far["cases"][0]["response"]["templates"][0]["template_score"] += 1e-3
    beyond = compare.judge(a, read_upstream(write(tmp_path, "c.json", far), arm="aarch64"))
    assert beyond.verdict == "refuted"
    assert next(j for j in beyond.judgements if j.lens == "scores").differences == 1


def test_a_molecule_with_no_answers_does_not_drop_the_score_claim(tmp_path) -> None:
    # Two molecules of the real corpus (water and hydrogen) apply no templates
    # and so carry no scores. Requiring scores on every molecule made the
    # claim disappear on the full corpus while keeping it on a short one,
    # which is the worst of both: no claim, and nothing saying so.
    with_water = json.loads(json.dumps(UPSTREAM))
    with_water["upstream_inputs"]["cases"]["O"] = {"canonical": "O", "bits": [1]}
    with_water["cases"].append({"smiles": "O", "response": {"templates": [], "reactants": []}})
    a = read_upstream(write(tmp_path, "a.json", with_water), arm="x86_64")
    b = read_upstream(write(tmp_path, "b.json", with_water), arm="aarch64")
    got = compare.judge(a, b)
    assert got.compared == 2
    assert verdicts(got)["scores"] == "confirmed"
    assert got.scores["compared"] == 2  # the two scored templates of CCO


@pytest.mark.skipif(not GOLDEN.exists(), reason="the recordings are not checked out")
def test_the_recorded_arms_still_differ_in_exactly_one_answer() -> None:
    """The measured result, as a regression test.

    Upstream on x86_64 against the tab arm on the same machine: identical
    fingerprints for all 76 molecules, and one answer apart — upstream's last
    kept template for one molecule, which the tab arm's cutoff did not keep.
    If that count moves, either the port changed or the comparison did, and
    both are worth being told about.
    """
    up = read_upstream(GOLDEN / "templ_rel_bkms_metabolic.x86_64-linux.json", arm="upstream-x86_64")
    tab = read_candidate(GOLDEN / "tab_templ_rel_bkms_metabolic.x86_64-linux.json", arm="tab")
    got = compare.judge(up, tab)
    assert got.compared == 76
    assert verdicts(got)["model-input"] == "confirmed"
    answers = next(j for j in got.judgements if j.lens == "answers")
    assert answers.verdict == "refuted" and answers.differences == 1
    assert got.boundary_only
