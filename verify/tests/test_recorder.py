"""The one thing in the recorder that two languages have to spell alike.

`nix/golden/record_expand_one.py` runs inside upstream's conda environment on
an x86_64 fermenter, so almost nothing in it can be tested here. Its retro key
is the exception, and it is also the part where a silent disagreement would be
worst: a key the port cannot find is not a difference between implementations,
it is a hole in the recording — reported, excluded from every claim, and
indistinguishable at a glance from a corpus that never had the molecule.

The key is `recorded::retro_key`'s format string, which prints a Rust `f64`:
shortest round-trip, and no trailing `.0` on an integral value. That last part
is the trap, and it is why this file exists.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

RECORDER = (
    Path(__file__).resolve().parents[2] / "nix" / "golden" / "record_expand_one.py"
)


@pytest.fixture(scope="module")
def recorder():
    spec = importlib.util.spec_from_file_location("_record_expand_one", RECORDER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_key_is_the_one_the_port_looks_under(recorder) -> None:
    # The search path's own numbers, and the string `nix/expand_one/fixture.mjs`
    # writes for them.
    assert (
        recorder.retro_key("template_relevance", "bkms_metabolic", 100, 0.995)
        == "template_relevance|bkms_metabolic|100|0.995"
    )


def test_an_integral_probability_loses_its_decimal_point(recorder) -> None:
    """Rust's `{}` on `1.0f64` prints `1`, Python's `str` prints `1.0`.

    Reachable: `max_cum_prob=1` is what a caller asks for when they want every
    template, and nothing upstream rejects it.
    """
    assert recorder.retro_key("template_relevance", "m", 100, 1.0).endswith("|1")
    assert recorder.retro_key("template_relevance", "m", 100, 0).endswith("|0")


def test_the_template_count_is_an_integer_either_way(recorder) -> None:
    # Upstream's pydantic model coerces, so a float can arrive here; Rust's
    # `usize` cannot carry one.
    assert recorder.retro_key("b", "m", 100.0, 0.5) == "b|m|100|0.5"


def test_the_options_the_recorder_drives_the_controller_with_are_mctss(recorder) -> None:
    """Not the service's defaults: `expand_one_server.py` would default
    `cluster_precursors` and `return_reacting_atoms` to true and the rerank to
    `relevance_heuristic` by a different route. MCTS's values decide which of
    the controller's blocks run at all, so they are stated rather than
    defaulted twice."""
    assert recorder.MAX_NUM_TEMPLATES == 100
    assert recorder.MAX_CUM_PROB == 0.995
    assert recorder.FILTER_THRESHOLD == 0.75
    assert recorder.RERANK == "relevance_heuristic"
