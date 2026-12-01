"""The shared stage helpers, and the one that decides whether to redo an hour.

`covers_corpus` is the reason these exist as a test: it lets a stage reuse a
recording a failed run left behind, and a reuse rule that is too generous
produces a recording which answers less than it says it does.
"""

from __future__ import annotations

import json

import pytest

from askcos_verify import stages


def corpus(tmp_path, *molecules):
    path = tmp_path / "corpus.txt"
    path.write_text("# a comment\n" + "\n".join(molecules) + "\n")
    return path


def responses(tmp_path, *molecules, name="r.json"):
    path = tmp_path / name
    path.write_text(json.dumps({"cases": [{"smiles": s, "response": {}} for s in molecules]}))
    return path


def test_a_recording_of_this_corpus_is_reused(tmp_path) -> None:
    assert stages.covers_corpus(responses(tmp_path, "CCO", "CCC"), corpus(tmp_path, "CCO", "CCC"))


def test_a_recording_that_stopped_early_is_not(tmp_path) -> None:
    # What an interrupted run leaves: real JSON, fewer molecules. Reusing it
    # would make every later claim true of a corpus nobody asked about.
    assert not stages.covers_corpus(responses(tmp_path, "CCO"), corpus(tmp_path, "CCO", "CCC"))


def test_a_recording_of_a_different_corpus_is_not(tmp_path) -> None:
    assert not stages.covers_corpus(
        responses(tmp_path, "CCO", "CCN"), corpus(tmp_path, "CCO", "CCC")
    )


def test_a_half_written_file_is_not(tmp_path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text('{"cases": [{"smiles": "CCO"')
    assert not stages.covers_corpus(broken, corpus(tmp_path, "CCO"))
    assert not stages.covers_corpus(tmp_path / "missing.json", corpus(tmp_path, "CCO"))


def test_a_run_s_files_are_named_by_what_made_them(tmp_path, monkeypatch) -> None:
    # Two commits must not write to one path: a checkpoint from the first run
    # still points at its file.
    monkeypatch.setattr(stages, "STATE", tmp_path)
    one = stages.work_path("upstream-x86_64", "bkms_metabolic", "a" * 40)
    two = stages.work_path("upstream-x86_64", "bkms_metabolic", "b" * 40)
    assert one != two
    assert one.parent.is_dir() and one.name.startswith("upstream-x86_64-bkms_metabolic-")
    assert stages.work_path("refdata", "mongo", "a" * 40, suffix=".tar.gz").suffix == ".gz"


def board(monkeypatch, *boards):
    """Answer `/board` with each of these in turn, then with the last forever."""
    seen = list(boards)

    def answer(method, path, body=None, timeout=600.0):
        assert (method, path) == ("GET", "/board")
        return seen.pop(0) if len(seen) > 1 else seen[0]

    monkeypatch.setattr(stages, "server", answer)
    monkeypatch.setattr(stages.time, "sleep", lambda _: None)


def services(**states):
    return {"services": [{"name": name, "state": state} for name, state in states.items()]}


def test_a_module_that_is_merely_slow_is_waited_for(tmp_path, monkeypatch) -> None:
    board(monkeypatch, services(mongo="starting"), services(mongo="up"))
    stages.wait_until_up(("mongo",))  # returns rather than raising


def test_a_module_the_workload_does_not_have_is_not_waited_for(monkeypatch) -> None:
    """The run-34 failure: an hour spent on `mongo=None, gateway=None,
    mcts=None` because a restore had started somebody else's workload. A state
    of `None` is not slowness, and the error should name what is running.
    """
    board(monkeypatch, services(fast_filter="up"))
    with pytest.raises(stages.Broken) as caught:
        stages.wait_until_up(("mongo", "gateway", "mcts"), grace=0)
    said = str(caught.value)
    assert "mongo, gateway, mcts" in said and "fast_filter" in said


def test_an_empty_board_says_nothing_is_running(monkeypatch) -> None:
    board(monkeypatch, {"services": []})
    with pytest.raises(stages.Broken, match="running nothing"):
        stages.wait_until_up(("mongo",), grace=0)


def test_the_converted_catalogue_lives_beside_the_files_it_came_from(monkeypatch, tmp_path) -> None:
    """Not under `recordings`, which is where a run's answers go.

    The Parquet is the data itself — 39 MB of it, and eventually what the page
    is built from — so it belongs on the volume beside the seed files, named
    by the seed digest rather than by a commit. What it holds is decided by
    the files and by the conversion, and `code=(buyables,)` carries the
    conversion into the stage's fingerprint.
    """
    monkeypatch.setattr(stages, "ASKCOS_STATE", tmp_path)
    path = stages.catalogue_path("b6c51d734035")
    assert path.parent == tmp_path / "catalogue" and path.parent.is_dir()
    assert path.name == "buyables-b6c51d734035.parquet"
    assert stages.catalogue_path("b6c51d734035") == path  # the same files, the same file
    assert stages.catalogue_path("other") != path
