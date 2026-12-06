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


def test_the_converted_catalogue_is_named_by_the_seed_it_came_from(monkeypatch, tmp_path) -> None:
    """Named by the seed digest rather than by a commit: what it holds is
    decided by the files and by the conversion, and `code=` carries the
    conversion into the stage's fingerprint."""
    monkeypatch.setattr(stages, "STATE", tmp_path)
    path = stages.catalogue_path("b6c51d734035")
    assert path.parent == tmp_path / "catalogue" and path.parent.is_dir()
    assert path.name == "buyables-b6c51d734035.parquet"
    assert stages.catalogue_path("b6c51d734035") == path  # the same files, the same file
    assert stages.catalogue_path("other") != path


def test_the_catalogue_is_not_written_on_the_snapshotted_volume() -> None:
    """Run 45's failure, and the one-line cause.

    A checkpoint is a snapshot of the workload's volume, and every run restores
    an earlier one to get back to the seeded state. The conversion stage is
    keyed on the seed digest and its own source, so a later run reuses it
    without re-running -- and if its files were on the volume, the rollback
    has already deleted them. Keyed reuse and a rollback-able output are a
    contradiction; the output moved.
    """
    from askcos_verify import stages

    path = stages.catalogue_path("abc123")
    assert stages.STATE in path.parents, path
    assert stages.ASKCOS_STATE not in path.parents, path
    # And the seed files it is built from stay on the volume, because `data
    # push` puts them there and the seeding is what a checkpoint is of.
    assert stages.ASKCOS_STATE in stages.data_root().parents


# -- run_fetching: when a failure is a wait ---------------------------------------


class _Never:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _no_attach(monkeypatch, output: str) -> list[str]:
    """`run` fails with `output`, nobody is attached; returns what was noted."""
    import subprocess

    said: list[str] = []

    def run(command, *, what):
        raise subprocess.CalledProcessError(1, command, output=output)

    monkeypatch.setattr(stages, "run", run)
    monkeypatch.setattr(stages, "egress", lambda: False)
    monkeypatch.setattr(stages, "note", lambda **kw: said.extend(f"{k}: {v}" for k, v in kw.items()))
    monkeypatch.setattr(stages.outcome, "waiting", lambda why: _Never())
    monkeypatch.setattr(stages.time, "sleep", lambda s: None)
    return said


def test_a_failure_that_is_not_a_fetch_is_not_waited_on(monkeypatch) -> None:
    # Run 75: the page threw, nobody was attached, and the run waited nine
    # hours for a connection it had no use for.
    import subprocess

    said = _no_attach(monkeypatch, "Error: the page failed to boot: TypeError: Cannot read\n")
    with pytest.raises(subprocess.CalledProcessError):
        stages.run_fetching("true", what="driving the page", wait=3600)
    assert any("not for want of an attach" in line for line in said)


def test_a_failed_fetch_waits_and_the_wait_ends(monkeypatch) -> None:
    import subprocess

    said = _no_attach(monkeypatch, "building x\ncurl: (7) Failed to connect to 127.0.0.1\nerror: 1\n")
    with pytest.raises(subprocess.CalledProcessError):
        stages.run_fetching("true", what="building", wait=0)
    assert any(line.startswith("waiting: ") and "curl: (7)" in line for line in said)
    assert any("nobody attached" in line for line in said)


def test_which_line_made_it_a_fetch() -> None:
    assert stages.fetch_failure("ok\nwarning: unable to download 'https://x': 6\nmore") == (
        "warning: unable to download 'https://x': 6"
    )
    assert stages.fetch_failure("waited 120000 ms for the shell\nexit 1") is None
