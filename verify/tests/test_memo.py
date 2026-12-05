"""What is kept is kept under what made it, whole or not at all."""

from __future__ import annotations

from pathlib import Path

import pytest

from askcos_verify import memo


@pytest.fixture(autouse=True)
def _off_afterwards():
    yield
    memo.configure(None)


def writer(text: str, calls: list[str]):
    def make(out: Path) -> None:
        calls.append(text)
        out.write_text(text)

    return make


def test_the_same_key_is_computed_once_and_a_different_one_again(tmp_path: Path) -> None:
    memo.configure(tmp_path)
    calls: list[str] = []
    first = memo.kept("kind", memo.digest("a"), writer("one", calls))
    again = memo.kept("kind", memo.digest("a"), writer("two", calls))
    other = memo.kept("kind", memo.digest("b"), writer("three", calls))
    assert (first.read_text(), again.read_text(), other.read_text()) == ("one", "one", "three")
    assert calls == ["one", "three"]
    assert memo.tally() == {"kind": {"kept": 1, "computed": 2}}


def test_fresh_reads_nothing_and_overwrites(tmp_path: Path) -> None:
    memo.configure(tmp_path)
    memo.kept("kind", "k", writer("old", []))
    memo.configure(tmp_path, fresh=True)
    assert memo.kept("kind", "k", writer("new", [])).read_text() == "new"
    memo.configure(tmp_path)
    assert memo.kept("kind", "k", writer("unused", [])).read_text() == "new"


def test_what_failed_is_not_kept(tmp_path: Path) -> None:
    memo.configure(tmp_path)

    def fails(out: Path) -> None:
        out.write_text("half")
        raise ValueError("no")

    with pytest.raises(ValueError, match="no"):
        memo.kept("kind", "k", fails)
    assert list((tmp_path / "kind").iterdir()) == []
    assert memo.kept("kind", "k", writer("whole", [])).read_text() == "whole"
    assert memo.tally() == {"kind": {"kept": 0, "computed": 1}}


def test_a_name_follows_the_bytes_and_where_the_parts_divide(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_text("same")
    b.write_text("same")
    assert memo.digest(a) == memo.digest(b)
    b.write_text("other")
    assert memo.digest(a) != memo.digest(b)
    assert memo.digest("ab", "c") != memo.digest("a", "bc")


def test_it_is_off_until_it_is_asked_for(tmp_path: Path) -> None:
    assert not memo.on()
    with pytest.raises(RuntimeError, match="off"):
        memo.kept("kind", "k", writer("x", []))
