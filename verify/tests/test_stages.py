"""The shared stage helpers, and the one that decides whether to redo an hour.

`covers_corpus` is the reason these exist as a test: it lets a stage reuse a
recording a failed run left behind, and a reuse rule that is too generous
produces a recording which answers less than it says it does.
"""

from __future__ import annotations

import json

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
