import json

import pytest

from askcos_verify import debug, live


def _recording(events):
    return {"format": "amnesic-debug", "version": 1, "events": events}


def _request(smiles, model="bkms_metabolic"):
    return {
        "smiles": smiles,
        "options": {"backends": [{"retro_model_name": model}]},
        "recording": {"canonical": {smiles: smiles}, "retro": {}, "plausibility": {}},
    }


def _expand(smiles):
    request = _request(smiles)
    return {
        "kind": "module",
        "name": "expand",
        "args": [smiles, request["options"]],
        "ms": 5,
        "result": {"request": request, "text": json.dumps({"outcome": "expanded", "smiles": smiles})},
    }


def test_an_expansion_asked_twice_is_written_once(tmp_path):
    made = _recording([_expand("CCO"), _expand("CCO"), _expand("CC")])
    counts = debug.write(made, tmp_path)
    assert counts["callees.jsonl"] == 2 and counts["answers.jsonl"] == 2
    assert set(live.read_callees(tmp_path / "callees.jsonl")) == {"CCO", "CC"}


def test_a_searchs_expansions_are_among_the_callees(tmp_path):
    search = {
        "kind": "module",
        "name": "search",
        "args": ["mcts", "CCO", {}, {}],
        "ms": 9,
        "result": {
            "text": json.dumps({"outcome": "searched"}),
            "request": {"target": "CCO", "options": {}, "recording": {}},
            "expansions": {"CCO": _request("CCO"), "C": _request("C")},
            "expansionTexts": {"CCO": json.dumps({"outcome": "expanded"}), "C": json.dumps({"outcome": "dead_end"})},
        },
    }
    made = _recording([_expand("CCO"), search])
    counts = debug.write(made, tmp_path)
    assert counts == {"callees.jsonl": 2, "answers.jsonl": 2, "searches.jsonl": 1, "calls.jsonl": 0}
    kept = json.loads((tmp_path / "searches.jsonl").read_text())
    assert kept["planner"] == "mcts" and kept["request"]["target"] == "CCO"


def test_a_refusal_and_a_failure_are_calls_with_their_reasons():
    made = _recording(
        [
            {"kind": "gateway", "name": "POST /api/x", "ms": 1, "result": {"status": 422, "body": {"detail": "no"}}},
            {"kind": "gateway", "name": "GET /api/y", "ms": 2, "error": "broke"},
            {"kind": "module", "name": "expand", "args": [], "error": "broke"},
        ]
    )
    assert debug.calls(made) == [
        {"method": "POST", "url": "/api/x", "status": 422, "detail": "no", "error": None, "ms": 1},
        {"method": "GET", "url": "/api/y", "status": None, "detail": None, "error": "broke", "ms": 2},
    ]
    assert debug.expansions(made) == []


def test_another_kind_of_file_is_refused(tmp_path):
    for text in ("not json", json.dumps({"format": "amnesic-state"}), json.dumps({"format": "amnesic-debug", "version": 2})):
        path = tmp_path / "x.json"
        path.write_text(text)
        with pytest.raises(debug.Unreadable):
            debug.read(path)
