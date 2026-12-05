"""What the lenses count as the same answer, and what they deliberately don't.

Each test here is a decision, not a mechanism: ranks excluded from the answer,
scores compared to a tolerance, a summary-only recording refused rather than
silently compared against nothing.
"""

from __future__ import annotations

import json

import pytest
from ferment.lab.lens import diff, observe

from askcos_verify.lenses import (
    SCORE_TOLERANCE,
    Answers,
    ModelInput,
    Ranks,
    Scores,
    covered,
    read_candidate,
    read_upstream,
    score_deltas,
)

# Upstream's shape: one row per (template, precursor) pair, grouped by rank.
UPSTREAM = {
    "model": "bkms_metabolic",
    "upstream_inputs": {
        "rdkit_version": "2021.03.5",
        "radius": 2,
        "fp_size": 2048,
        "cases": {"CCO": {"canonical": "CCO", "bits": [80, 222, 294]}},
    },
    "cases": [
        {
            "smiles": "CCO",
            "response": {
                "templates": [
                    {"_id": "t1", "template_rank": 1, "template_score": 0.35310158133506775},
                    {"_id": "t1", "template_rank": 1, "template_score": 0.35310158133506775},
                    {"_id": "t2", "template_rank": 3, "template_score": 0.1},
                ],
                "reactants": ["CC=O", "CC=O", "CCBr"],
            },
        }
    ],
}

# The candidate's shape: the digest the page and the node command write.
CANDIDATE = {
    "rdkit_version": "2021.03.5",
    "ort_version": "1.24.3",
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
            "precursors": 3,
            "ranks": "1,3",
            "sha": "whatever",
        }
    ],
}


def write(tmp_path, name, payload):
    path = tmp_path / name
    path.write_text(json.dumps(payload))
    return path


def test_the_two_shapes_normalise_to_the_same_answer(tmp_path) -> None:
    up = read_upstream(write(tmp_path, "up.json", UPSTREAM))
    cand = read_candidate(write(tmp_path, "cand.json", CANDIDATE), arm="tab")
    # Upstream repeats a template once per precursor; the candidate lists each
    # template once. Grouping by rank is what makes them comparable.
    assert not list(
        diff(
            Answers, observe(Answers(up)).entries(Answers), observe(Answers(cand)).entries(Answers)
        )
    )
    assert observe(Answers(up)).sha256 == observe(Answers(cand)).sha256


def test_a_precursor_difference_is_a_difference(tmp_path) -> None:
    changed = json.loads(json.dumps(CANDIDATE))
    changed["cases"][0]["answers"][0]["precursors"] = ["CC=S"]
    up = read_upstream(write(tmp_path, "up.json", UPSTREAM))
    cand = read_candidate(write(tmp_path, "cand.json", changed), arm="tab")
    assert list(
        diff(
            Answers, observe(Answers(up)).entries(Answers), observe(Answers(cand)).entries(Answers)
        )
    )


def test_a_rank_number_that_moves_does_not_change_the_answer(tmp_path) -> None:
    # An unapplied template swapping above these two shifts the numbers while
    # every template and precursor stays put: visible through Ranks, invisible
    # through Answers, which is the whole point of splitting them.
    moved = json.loads(json.dumps(CANDIDATE))
    moved["cases"][0]["ranks"] = "1,4"
    up = read_upstream(write(tmp_path, "up.json", UPSTREAM))
    cand = read_candidate(write(tmp_path, "moved.json", moved), arm="tab")
    assert observe(Answers(up)).sha256 == observe(Answers(cand)).sha256
    assert observe(Ranks(up)).sha256 != observe(Ranks(cand)).sha256


def test_a_score_tolerance_is_a_difference_not_a_hash(tmp_path) -> None:
    # Quantising to the tolerance and hashing that looks equivalent and is
    # not: of the 3377 score pairs in the two real recordings, 37 sit either
    # side of a multiple of 1e-6 while being a ten-millionth apart. The
    # comparison has to be a delta.
    close = json.loads(json.dumps(UPSTREAM))
    for template in close["cases"][0]["response"]["templates"][:2]:
        template["template_score"] += 7.004e-07  # the measured worst case
    a = read_upstream(write(tmp_path, "a.json", UPSTREAM))
    b = read_upstream(write(tmp_path, "b.json", close))
    assert observe(Scores(a)).sha256 != observe(Scores(b)).sha256  # exact values, so: different
    drift = score_deltas(a, b)
    assert drift.within and drift.compared == 2
    assert drift.worst == pytest.approx(7.004e-07)

    far = json.loads(json.dumps(UPSTREAM))
    for template in far["cases"][0]["response"]["templates"][:2]:
        template["template_score"] += SCORE_TOLERANCE * 50
    beyond = score_deltas(a, read_upstream(write(tmp_path, "c.json", far)))
    assert not beyond.within and len(beyond.beyond) == 1  # both rows are one template


def test_a_recording_that_answered_less_cannot_pass_by_saying_less(tmp_path) -> None:
    fewer = json.loads(json.dumps(UPSTREAM))
    fewer["cases"][0]["response"]["templates"] = fewer["cases"][0]["response"]["templates"][:2]
    fewer["cases"][0]["response"]["reactants"] = fewer["cases"][0]["response"]["reactants"][:2]
    a = read_upstream(write(tmp_path, "a.json", UPSTREAM))
    b = read_upstream(write(tmp_path, "b.json", fewer))
    drift = score_deltas(a, b)
    assert drift.worst == 0.0 and not drift.within  # agrees on what it has, and is missing one
    assert drift.only_in_a == 1


def test_the_fingerprint_is_compared_before_the_answer(tmp_path) -> None:
    up = read_upstream(write(tmp_path, "up.json", UPSTREAM))
    cand = read_candidate(write(tmp_path, "cand.json", CANDIDATE), arm="tab")
    assert observe(ModelInput(up)).sha256 == observe(ModelInput(cand)).sha256

    other = json.loads(json.dumps(CANDIDATE))
    other["cases"][0]["fp"] = [80, 222, 295]
    wrong = read_candidate(write(tmp_path, "other.json", other), arm="tab")
    assert observe(ModelInput(up)).sha256 != observe(ModelInput(wrong)).sha256


def test_a_summary_only_recording_is_refused(tmp_path) -> None:
    # Digests recorded before the detail existed would otherwise compare as
    # "no answers at all", which any prediction would happily confirm.
    old = json.loads(json.dumps(CANDIDATE))
    del old["cases"][0]["answers"]
    with pytest.raises(ValueError, match="only a summary"):
        read_candidate(write(tmp_path, "old.json", old), arm="tab")


def test_only_molecules_every_arm_answered_are_compared(tmp_path) -> None:
    fewer = json.loads(json.dumps(CANDIDATE))
    fewer["cases"].append({**fewer["cases"][0], "smiles": "CCC", "answers": []})
    up = read_upstream(write(tmp_path, "up.json", UPSTREAM))
    cand = read_candidate(write(tmp_path, "cand.json", fewer), arm="tab")
    assert covered(up, cand) == ["CCO"]
