"""What a tree recording keeps, and what it refuses to claim.

The response shape here is upstream's, reduced to the fields
`askcos_verify.trees` reads: `uds.node_dict`, `uds.graph`, `uds.pathways`,
`uds.uuid2smiles` and `stats`.
"""

from __future__ import annotations

from ferment.lab.lens import diff, observe

from askcos_verify import trees

TARGET = "CC(=O)Oc1ccccc1C(=O)O"
REACTION = "CC(=O)O.O=C(O)c1ccccc1O>>CC(=O)Oc1ccccc1C(=O)O"

OPTIONS = trees.Options(
    max_iterations=5, expansion_time=600, max_depth=3, max_branching=25, custom_buyables=["CC(=O)O"]
)


def response(*, iterations: int = 5, score: float = 0.9, build_time: float = 12.5) -> dict:
    """What the gateway's `result` holds: the payload, not the envelope.

    The gateway answers `{"status_code", "message", "result"}` and the module
    answers `{"status", "error", "results"}`; `from_response` takes what is
    inside either, so the caller is the one that knows which door it came
    through.
    """
    return {
        "stats": {
            "total_iterations": iterations,
            "total_chemicals": 3,
            "total_reactions": 1,
            "total_templates": 1,
            "total_paths": 1,
            "build_time": build_time,
            "path_time": 0.4,
            "first_path_time": 1.0,
        },
        "uds": {
            "node_dict": {
                TARGET: {"smiles": TARGET, "expanded": True, "done": False, "terminal": False},
                "CC(=O)O": {"smiles": "CC(=O)O", "terminal": True, "expanded": False, "done": True},
                REACTION: {
                    "smiles": REACTION,
                    "rxn_score_from_model": score,
                    "plausibility": 0.8,
                    "expanded": False,
                    "done": False,
                },
            },
            "graph": [
                {"source": TARGET, "target": REACTION},
                {"source": REACTION, "target": "CC(=O)O"},
            ],
            # Fresh per run, which is the whole reason routes are recorded by
            # SMILES rather than by these.
            "uuid2smiles": {"u1": TARGET, "u2": REACTION, "u3": "CC(=O)O"},
            "pathways": [[{"source": "u1", "target": "u2"}, {"source": "u2", "target": "u3"}]],
        },
    }


def differences(lens, a: trees.Recording, b: trees.Recording) -> list:
    """What `lens` says changed between two recordings, as the comparison does it."""
    left, right = observe(lens(a)), observe(lens(b))
    return list(diff(lens, left.entries(lens), right.entries(lens)))


def recording(arm: str = "upstream", **kw) -> trees.Recording:
    return trees.from_response(
        response(**kw), arm=arm, target=TARGET, options=OPTIONS, expansions=[TARGET, "CC(=O)O"]
    )


def test_the_same_search_twice_agrees_through_every_lens() -> None:
    a, b = recording("first"), recording("second", build_time=98.6)
    for lens in (trees.Explored, trees.Joins, trees.Routes, trees.Asked, trees.Totals):
        assert not differences(lens, a, b), lens.name
    # The timing differed by eight seconds and nothing claimed it.
    assert a.stats.build_seconds != b.stats.build_seconds


def test_routes_are_recorded_by_reaction_not_by_the_uuids_of_the_run() -> None:
    before = recording()
    moved = response()
    moved["uds"]["uuid2smiles"] = {"z9": TARGET, "z8": REACTION, "z7": "CC(=O)O"}
    moved["uds"]["pathways"] = [
        [{"source": "z9", "target": "z8"}, {"source": "z8", "target": "z7"}]
    ]
    after = trees.from_response(
        moved, arm="relabelled", target=TARGET, options=OPTIONS, expansions=[TARGET, "CC(=O)O"]
    )
    assert not differences(trees.Routes, before, after)
    assert before.routes == [[REACTION]]  # the reaction, not a uuid


def test_a_different_graph_is_refused() -> None:
    changed = response()
    changed["uds"]["graph"] = [{"source": TARGET, "target": REACTION}]  # the leaf detached
    other = trees.from_response(
        changed, arm="broken", target=TARGET, options=OPTIONS, expansions=[TARGET, "CC(=O)O"]
    )
    assert differences(trees.Joins, recording(), other)


def test_an_expansion_served_from_cache_shows_up_as_a_question_not_asked() -> None:
    # The gateway memoizes expand-one answers, so a second identical search in
    # one gateway lifetime can build a whole tree without the expander hearing
    # anything. The tree would match; this is what catches it.
    asked = recording()
    cached = trees.from_response(response(), arm="cached", target=TARGET, options=OPTIONS, expansions=[])
    assert differences(trees.Asked, asked, cached)


def test_scores_are_compared_by_how_far_they_moved() -> None:
    drift = trees.score_deltas(recording(), recording(score=0.9 + 1e-12))
    assert drift.compared == 2 and drift.within  # the model score and the plausibility
    far = trees.score_deltas(recording(), recording(score=0.5))
    assert not far.within and far.where == f"{REACTION} model_score"


def test_a_search_the_clock_stopped_says_so() -> None:
    # Reaching the bound is a run the bound stopped.
    assert not recording().stopped_by_the_clock
    # One short of it, with a chemical left unexpanded and not terminal, is a
    # run that still had work to do when something else ended it.
    short = response(iterations=2)
    short["uds"]["node_dict"][TARGET]["expanded"] = False
    cut = trees.from_response(
        short, arm="rushed", target=TARGET, options=OPTIONS, expansions=[TARGET]
    )
    assert cut.stopped_by_the_clock


def test_a_search_that_ran_out_of_tree_is_not_blamed_on_the_clock() -> None:
    # Every chemical expanded or terminal: `_select` backtracked to the root
    # and the loop broke. Fewer iterations than the bound, reproducibly.
    done = response(iterations=2)
    recording_ = trees.from_response(
        done, arm="finished", target=TARGET, options=OPTIONS, expansions=[TARGET]
    )
    assert recording_.finished_the_tree and not recording_.stopped_by_the_clock


def test_two_recordings_of_different_targets_are_not_comparable() -> None:
    assert trees.covered(recording(), recording()) == TARGET
    other = trees.from_response(response(), arm="x", target="CCO", options=OPTIONS, expansions=[])
    assert trees.covered(recording(), other) is None
