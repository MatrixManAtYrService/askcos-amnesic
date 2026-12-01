"""Reading each arm's expansions, and what the comparison does with them.

Two things are tested here and they are different in kind. One is a
translation: upstream's `get_outcomes` moves its numbers into
`precursor_properties` and `reaction_properties` by name, so reading them back
is bookkeeping that has to be right and cannot be checked on the fermenter —
`nix/golden/record_expand_one.py` runs inside a conda environment on an
x86_64 box, which is exactly why it keeps upstream's answer verbatim and the
reshaping lives here. The other is the instrument: what the comparison refuses
to judge, and why.
"""

from __future__ import annotations

import json
from pathlib import Path

from askcos_verify import compare, expansions

# A whole upstream answer, in upstream's own shape. Field for field what
# `get_outcomes` returns on the search path: `precursor_properties` carrying
# the four names in `PRECURSOR_PROPS`, `reaction_properties` carrying
# everything else the controller did not recognise, and `model_metadata` one
# entry per retro result that reached this outcome.
UPSTREAM_RESULT = {
    "outcome": "CC(=O)O.O=C(O)c1ccccc1O",
    "average_model_score": 0.31,
    "precursor_score": -0.0017,
    "precursor_rank": 1,
    "precursor_properties": {
        "rms_molwt": 104.5,
        "num_rings": 1,
        "scscore": 2.11,
        "precursor_prices": {
            "CC(=O)O": {"ppg": 1.5, "source": ""},
            "O=C(O)c1ccccc1O": {"ppg": 0.0, "source": ""},
        },
    },
    "reaction_properties": {
        "canonical_reaction_smiles": "CC(=O)O.O=C(O)c1ccccc1O>>CC(=O)Oc1ccccc1C(=O)O",
        "plausibility": 0.97,
        "mapped_smiles": "",
        "reacting_atoms": [],
    },
    "model_metadata": [
        {
            "direction": "retro",
            "backend": "template_relevance",
            "model_name": "bkms_metabolic",
            "attributes": {},
            "model_score": 0.31,
            "normalized_model_score": 0.31,
            "rank": 1,
            "source": {},
        }
    ],
}


def upstream_file(tmp_path: Path, cases: list[dict]) -> Path:
    path = tmp_path / "upstream.json"
    path.write_text(
        json.dumps(
            {
                "gateway": "http://127.0.0.1:9100",
                "options": {"retro_model_name": "bkms_metabolic"},
                "callees": "0123456789abcdef",
                "skipped": [],
                "cases": cases,
            }
        )
    )
    return path


def test_upstreams_numbers_are_read_from_where_its_own_reshaping_left_them(
    tmp_path: Path,
) -> None:
    recording = expansions.read_upstream(
        upstream_file(tmp_path, [{"smiles": "CC(=O)Oc1ccccc1C(=O)O", "result": [UPSTREAM_RESULT]}])
    )
    (expansion,) = recording.expansions
    (outcome,) = expansion.outcomes
    assert outcome.outcome == "CC(=O)O.O=C(O)c1ccccc1O"
    # Two levels down, in `precursor_properties`, because `PRECURSOR_PROPS`
    # names them. A key that moved would otherwise read as a zero.
    assert (outcome.scscore, outcome.rms_molwt, outcome.num_rings) == (2.11, 104.5, 1)
    # And the plausibility one level down the other branch.
    assert outcome.plausibility == 0.97
    assert outcome.ranks == [1]


def test_prices_are_read_in_the_order_the_fragments_appear(tmp_path: Path) -> None:
    """Upstream keys its prices by fragment; the port carries them positionally.

    So the comparison has to put them in one order, and the only order both
    arms can agree on without trusting a dict is the one the outcome's own
    string spells out.
    """
    recording = expansions.read_upstream(
        upstream_file(tmp_path, [{"smiles": "X", "result": [UPSTREAM_RESULT]}])
    )
    prices = recording.expansions[0].outcomes[0].prices
    assert [p.fragment for p in prices] == ["CC(=O)O", "O=C(O)c1ccccc1O"]
    assert [p.ppg for p in prices] == [1.5, 0.0]


def test_an_upstream_failure_is_an_answer_and_not_an_absence(tmp_path: Path) -> None:
    """`canonicalize_smiles` has no guard for a fragment RDKit cannot read, so
    it raises and the exception reaches MCTS as a chemical with no precursors.
    Recorded as a refusal: a molecule missing from the file would look like a
    corpus that never had it."""
    recording = expansions.read_upstream(
        upstream_file(tmp_path, [{"smiles": "nonsense", "error": "AttributeError: NoneType"}])
    )
    (expansion,) = recording.expansions
    assert expansion.refused is not None
    assert expansion.usable is False


def test_the_port_reports_a_hole_in_the_recording_as_a_hole(tmp_path: Path) -> None:
    path = tmp_path / "port.jsonl"
    path.write_text(
        "\n".join(
            [
                json.dumps(
                    {"outcome": "incomplete", "smiles": "CCO", "missing": ['price("CC(=O)O")']}
                ),
                json.dumps({"outcome": "refused", "smiles": "X", "why": "cannot read the product"}),
            ]
        )
        + "\n"
    )
    recording = expansions.read_port(
        path, arm="port", options=expansions.Options(), callees="d"
    )
    assert recording.incomplete == ["CCO"]
    assert recording.refused == ["X"]
    assert all(not e.usable for e in recording.expansions)


def _expansion(smiles: str, outcomes: list[str], **extra: object) -> expansions.Expansion:
    return expansions.Expansion(
        smiles=smiles,
        outcomes=[
            expansions.Outcome(
                outcome=outcome,
                average_model_score=0.3,
                plausibility=0.9,
                precursor_score=-1.0 * (position + 1),
                precursor_rank=position + 1,
                scscore=2.0,
                rms_molwt=100.0,
                num_rings=1,
                prices=[
                    expansions.Price(fragment=fragment, ppg=0.0)
                    for fragment in outcome.split(".")
                ],
                ranks=[position + 1],
            )
            for position, outcome in enumerate(outcomes)
        ],
        **extra,  # type: ignore[arg-type]
    )


def _recording(arm: str, *expansion: expansions.Expansion) -> expansions.Recording:
    return expansions.Recording(
        arm=arm,
        options=expansions.Options(),
        callees="0123456789abcdef",
        expansions=list(expansion),
    )


def test_an_arm_against_itself_confirms() -> None:
    held = _recording("a", _expansion("P", ["A.B", "C"]), _expansion("Q", []))
    judged = compare.judge_expansions(held, held.model_copy(update={"arm": "b"}))
    assert judged.verdict == "confirmed"
    assert judged.molecules == 2


def test_two_arms_replaying_different_recordings_are_not_compared() -> None:
    """The callee recording is an input, by digest. Two arms replaying
    different answers are not two implementations of one thing, and the
    difference would come back as a disagreement about chemistry."""
    held = _recording("a", _expansion("P", ["A.B"]))
    other = held.model_copy(update={"arm": "b", "callees": "ffffffffffffffff"})
    judged = compare.judge_expansions(held, other)
    assert judged.verdict == "undecided"
    assert "callees" in judged.judgements[0].why


def test_a_corpus_of_dead_ends_is_refused() -> None:
    """Two arms agreeing that nothing can be made agree about an absence, and
    a filter outage looks exactly the same from here."""
    held = _recording("a", _expansion("P", []), _expansion("Q", []))
    judged = compare.judge_expansions(held, held.model_copy(update={"arm": "b"}))
    assert judged.verdict == "undecided"
    assert "dead end" in judged.judgements[0].why


def test_a_hole_in_one_arm_takes_that_molecule_out_rather_than_judging_it() -> None:
    held = _recording("a", _expansion("P", ["A.B"]), _expansion("Q", ["C"]))
    short = _recording(
        "b",
        expansions.Expansion(smiles="P", incomplete=['scscore("A.B")']),
        _expansion("Q", ["C"]),
    )
    judged = compare.judge_expansions(held, short)
    # One molecule compared, not two, and the one that was left out is named.
    assert judged.verdict == "confirmed"
    assert judged.molecules == 1
    assert judged.stats["incomplete"]["b"] == ["P"]


def test_a_reordering_refutes_the_precursors_and_stops_there() -> None:
    """A reordering *is* a different search, so it is the `precursors` claim
    that fails — and every later claim is keyed on (molecule, outcome), so
    judging them too would report one disagreement three times."""
    held = _recording("a", _expansion("P", ["A.B", "C"]))
    swapped = _recording("b", _expansion("P", ["C", "A.B"]))
    judged = compare.judge_expansions(held, swapped)
    claims = {j.lens: j.verdict for j in judged.judgements}
    assert claims == {
        "precursors": "refuted",
        "properties": "undecided",
        "ranks": "undecided",
        "scores": "undecided",
    }


def test_a_moved_property_refutes_properties_and_leaves_the_precursors_alone() -> None:
    held = _recording("a", _expansion("P", ["A.B"]))
    moved = _recording("b", _expansion("P", ["A.B"]))
    moved.expansions[0].outcomes[0].scscore = 2.5
    judged = compare.judge_expansions(held, moved)
    claims = {j.lens: j.verdict for j in judged.judgements}
    assert claims["precursors"] == "confirmed"
    assert claims["properties"] == "refuted"


def test_the_score_tolerance_is_relative() -> None:
    """The relevance heuristic is not a probability: it is a sum of powers
    divided by a model score, so one precursor scores -5e4 and a purchasable
    one -0.001. One absolute tolerance cannot be meaningful at both ends."""
    held = _recording("a", _expansion("P", ["A.B"]))
    held.expansions[0].outcomes[0].precursor_score = -50_000.0
    moved = held.model_copy(deep=True, update={"arm": "b"})
    moved.expansions[0].outcomes[0].precursor_score = -50_000.000001

    drift = expansions.score_deltas(held, moved)
    assert drift.worst > 1e-7  # absolutely, a long way
    assert drift.worst_relative < 1e-10  # relatively, rounding
    assert drift.within is True

    judged = compare.judge_expansions(held, moved)
    assert {j.lens: j.verdict for j in judged.judgements}["scores"] == "confirmed"


def test_a_score_that_really_moved_refutes() -> None:
    held = _recording("a", _expansion("P", ["A.B"]))
    moved = held.model_copy(deep=True, update={"arm": "b"})
    moved.expansions[0].outcomes[0].precursor_score = -1.5
    judged = compare.judge_expansions(held, moved)
    assert {j.lens: j.verdict for j in judged.judgements}["scores"] == "refuted"


def test_the_ports_own_drop_counts_are_reported_and_never_claimed() -> None:
    """Upstream drops in silence and has no field for it, so only the port can
    count. A claim nobody can decide, reported on every run, is noise."""
    held = _recording("a", _expansion("P", ["A.B"]))
    ported = _recording(
        "b", _expansion("P", ["A.B"], proposed=4, dropped={"self_reaction": 1, "unreadable": 2})
    )
    judged = compare.judge_expansions(held, ported)
    assert judged.verdict == "confirmed"
    assert judged.stats["dropped"] == {"b": {"self_reaction": 1, "unreadable": 2}}
    assert [j.lens for j in judged.judgements] == [
        "precursors",
        "properties",
        "ranks",
        "scores",
    ]
