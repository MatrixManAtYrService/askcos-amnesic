"""The rule that says where two answers differ, and which differences count."""

from __future__ import annotations

from pathlib import Path

from askcos_verify import routes


def answer(body, status=200, kind="application/json"):
    return {"name": "s", "status": status, "type": kind, "body": body}


def test_every_differing_path_is_found() -> None:
    found = dict(routes.differences({"a": [1, {"b": 2.0}], "c": "x"}, {"a": [1, {"b": 2.5}], "d": "x"}))
    assert set(found) == {"a.1.b", "c", "d"}


def test_a_number_within_tolerance_is_the_same_and_a_bool_is_not_a_number() -> None:
    assert routes.differences({"a": 1.0}, {"a": 1.0 + 1e-12}, tolerance=1e-9) == []
    assert routes.differences({"a": 1.0}, {"a": 1.1}, tolerance=1e-9)
    assert routes.differences({"a": True}, {"a": 1})


def test_a_list_of_another_length_differs_at_its_length() -> None:
    assert dict(routes.differences([1, 2], [1])).keys() == {"length"}


def test_a_step_with_no_expectation_differs() -> None:
    told = routes.compare({"name": "s"}, answer({"a": 1}), answer({"a": 2}))
    assert told["verdict"] == "differs" and told["differs"][0]["path"] == "a"


def test_status_is_compared() -> None:
    assert routes.compare({"name": "s"}, answer({}, 404), answer({}, 500))["verdict"] == "differs"


def test_an_ignored_path_says_nothing_and_a_known_one_is_known() -> None:
    step = {"name": "s", "ignore": {"id": "an id"}, "known": {"rows.*.extra": "not carried"}}
    told = routes.compare(step, answer({"id": 1, "rows": [{"extra": 1, "x": 2}]}), answer({"id": 2, "rows": [{"x": 2}]}))
    assert told["verdict"] == "known" and told["known"] == ["not carried"] and not told["known_but_same"]


def test_a_known_difference_that_is_not_there_is_reported() -> None:
    step = {"name": "s", "known": {"rows.*.extra": "not carried"}}
    told = routes.compare(step, answer({"rows": [{"x": 2}]}), answer({"rows": [{"x": 2}]}))
    assert told["verdict"] == "same" and told["known_but_same"][0]["path"] == "rows.*.extra"


def test_a_known_path_does_not_hide_another() -> None:
    step = {"name": "s", "known": {"rows.*.extra": "not carried"}}
    told = routes.compare(step, answer({"rows": [{"extra": 1, "x": 2}]}), answer({"rows": [{"x": 3}]}))
    assert told["verdict"] == "differs" and told["differs_count"] == 1


def test_the_answered_lens_reads_no_body() -> None:
    step = {"name": "s", "lens": "answered"}
    assert routes.compare(step, answer("png bytes", kind="image/png"), answer("<svg", kind="image/png"))["verdict"] == "same"
    assert routes.compare(step, answer("x", kind="image/png"), answer("x", kind="image/svg+xml"))["verdict"] == "differs"


def test_modules_are_compared_by_name_and_only_the_ports() -> None:
    step = {"name": "s", "prepare": "modules_the_port_lists"}
    up = {"modules": [{"name": "a", "ready": True}, {"name": "b", "ready": False}]}
    assert routes.compare(step, answer(up), answer({"modules": [{"name": "a", "ready": True}]}))["verdict"] == "same"


def test_every_step_is_asked_of_someone_and_names_are_unique(tmp_path: Path) -> None:
    made = routes.steps("CCO", "bkms_metabolic", 3, tmp_path / "raw.json", "id", "someone")
    names = [one["name"] for one in made]
    assert len(names) == len(set(names))
    assert all(one["upstream"] is not None for one in made)
    assert len(routes.port_steps(made)) == len(made) - 1
