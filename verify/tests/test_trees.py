"""What a tree recording keeps, and what it refuses to claim.

The response shape here is upstream's, reduced to the fields
`askcos_verify.trees` reads: `uds.node_dict`, `uds.graph`, `uds.pathways`,
`uds.uuid2smiles` and `stats`.
"""

from __future__ import annotations

from ferment.lab.lens import diff, observe

from askcos_verify import compare, trees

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
                # The keys upstream really answers with: `get_graph_from_tree`
                # deletes every attribute outside its `PATH_KEY_DICT`, so the
                # search's own `expanded`/`done` bookkeeping is not in here.
                TARGET: {"smiles": TARGET, "type": "chemical", "terminal": False},
                "CC(=O)O": {
                    "smiles": "CC(=O)O",
                    "type": "chemical",
                    "terminal": True,
                    # Under upstream's own name for it. `ppg` is a copy made
                    # during path enumeration and is not in this answer.
                    "purchase_price": 15.0,
                },
                REACTION: {
                    "smiles": REACTION,
                    "type": "reaction",
                    "rxn_score_from_model": score,
                    "plausibility": 0.8,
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


def test_a_search_that_spent_its_whole_allowance_says_the_clock_stopped_it() -> None:
    # Measured from what upstream reports, not guessed: the loop runs
    # `while elapsed < expansion_time`, so a build that lasted that long is a
    # search the clock ended.
    spent = recording(build_time=float(OPTIONS.expansion_time))
    assert spent.stopped_by_the_clock and spent.bound == "clock"


def test_a_quick_search_is_not_blamed_on_the_clock() -> None:
    # The first version of this inferred the bound from whether every chemical
    # had been expanded, and called a search that finished in 0.07s on the box
    # "stopped by the clock" because the table ran out before the depth limit
    # did. A tree can end for several reproducible reasons; none of them is
    # visible in that test.
    quick = recording(iterations=3, build_time=0.07)
    assert not quick.stopped_by_the_clock
    assert quick.bound == "tree"


def test_reaching_the_iteration_bound_is_the_iteration_bound() -> None:
    assert recording(iterations=OPTIONS.max_iterations, build_time=2.0).bound == "iterations"


def test_the_priced_leaves_are_counted() -> None:
    # What replaced a `target_done` that read an attribute upstream deletes
    # before answering, and so was False on every run ever recorded.
    assert recording().priced == 1
    free = response()
    # 0.0 is how upstream says "the pricer found nothing", not a giveaway.
    free["uds"]["node_dict"]["CC(=O)O"]["purchase_price"] = 0.0
    unpriced = trees.from_response(
        free, arm="unpriced", target=TARGET, options=OPTIONS, expansions=[TARGET]
    )
    # Still terminal, because the request's `custom_buyables` can say so
    # without any price. A search in that state terminated on the instrument.
    assert unpriced.priced == 0
    assert [n.terminal for n in unpriced.nodes if n.smiles == "CC(=O)O"] == [True]


def test_a_price_that_moved_is_a_difference_in_what_was_explored() -> None:
    # The stopping decision is a lookup once a catalogue is seeded, so two
    # searches that stop at the same chemical for different money read
    # different data.
    dearer = response()
    dearer["uds"]["node_dict"]["CC(=O)O"]["purchase_price"] = 15.5
    moved = trees.from_response(
        dearer, arm="dearer", target=TARGET, options=OPTIONS, expansions=[TARGET, "CC(=O)O"]
    )
    assert differences(trees.Explored, recording(), moved)


def test_two_recordings_of_different_targets_are_not_comparable() -> None:
    assert trees.covered(recording(), recording()) == TARGET
    other = trees.from_response(response(), arm="x", target="CCO", options=OPTIONS, expansions=[])
    assert trees.covered(recording(), other) is None


def test_the_price_is_read_under_the_name_upstream_answers_with() -> None:
    """Run 21 recorded every price as null while Mongo held 739,719 of them.

    MCTS stores the pricer's answer as `purchase_price`; `ppg` is a copy made
    later, by `full_update` during path enumeration, and is not in the tree the
    module answers with. Both names survive `PATH_KEY_DICT`, so both are read
    — but the one that is actually there has to come first.
    """
    assert recording().nodes[0].ppg == 15.0  # from `purchase_price`
    copied = response()
    node = copied["uds"]["node_dict"]["CC(=O)O"]
    del node["purchase_price"]
    node["ppg"] = 15.0
    either = trees.from_response(
        copied, arm="either", target=TARGET, options=OPTIONS, expansions=[TARGET]
    )
    assert [n.ppg for n in either.nodes if n.smiles == "CC(=O)O"] == [15.0]


def test_arms_given_different_inputs_are_not_compared() -> None:
    """The point of the framework, as a refusal.

    "Same inputs, same outputs" is only a claim about implementations when the
    inputs really were the same. Two arms that agree under different bounds
    have demonstrated nothing, and the arm this will matter for is the one
    that does not exist yet: a port run with another depth bound, or another
    buyability list, must not be able to pass.
    """
    deeper = trees.Options(**{**dict(OPTIONS), "max_depth": OPTIONS.max_depth + 1})
    other = trees.from_response(
        response(), arm="deeper", target=TARGET, options=deeper, expansions=[TARGET]
    )
    reasons = trees.inputs_differ(recording(), other)
    assert len(reasons) == 1 and reasons[0].startswith("max_depth:")
    judged = compare.judge_trees(recording(), other)
    assert judged.verdict == "undecided"
    assert all("different inputs" in j.why for j in judged.judgements)
    # Identical options, as the real flow builds them, say nothing differs.
    assert trees.inputs_differ(recording(), recording("other")) == []


def test_which_input_stopped_the_search_is_read_off_the_nodes() -> None:
    """The depth of the tree follows from this, so a reader never has to work
    out why one recording is shallower than another — and it has to be read
    off the evidence, because the two inputs are an `or`.

    This fixture's one terminal chemical is *both* named in `custom_buyables`
    and priced at 15.0, so the catalogue is what stopped it: `bool(ppg)` is
    the first operand and decides alone. The earlier version of this property
    tested whether the list was non-empty and so called this `list`, which is
    how run 35 reported a search the catalogue had ended after one expansion
    as one the list had shaped.
    """
    both = recording()
    assert both.terminated_by == "catalogue"
    assert both.terminations == (0, 1)

    seeded = trees.Options(**{**dict(OPTIONS), "custom_buyables": []})
    from_data = trees.from_response(
        response(), arm="from-data", target=TARGET, options=seeded, expansions=[TARGET]
    )
    assert from_data.terminated_by == "catalogue"

    # Nothing priced, and the one terminal chemical named: the list did it,
    # which is the configuration `profile=bkms_unpriced` produces.
    unpriced = response()
    unpriced["uds"]["node_dict"]["CC(=O)O"]["purchase_price"] = 0.0
    only_named = trees.from_response(
        unpriced, arm="named", target=TARGET, options=OPTIONS, expansions=[TARGET]
    )
    assert only_named.terminated_by == "list"
    assert only_named.terminations == (1, 0)

    # A terminal chemical with neither a price nor a name is a contradiction,
    # and is reported as one rather than attributed to whichever input was
    # supplied.
    nothing = trees.from_response(
        unpriced, arm="nothing", target=TARGET, options=seeded, expansions=[TARGET]
    )
    assert nothing.terminated_by == "nothing"


def test_a_lens_with_nothing_to_show_is_undecided_not_confirmed() -> None:
    """Two arms that enumerated no routes have equal route lists.

    "The same routes" over two empty lists is true and worthless. Run 26
    reported exactly that and called it evidence — a `custom_buyables` list
    that named three of the table's five leaves left every route ending at a
    dead end. Run 37 did it again from the other direction: `max_iterations=2`
    stopped the search before any complete route existed, `paths` was 0, and
    `routes` confirmed. The guard lives in `compare._same`, so it covers
    every lens rather than the one that has embarrassed us twice.
    """
    no_routes = response()
    no_routes["uds"]["pathways"] = []
    no_routes["stats"]["total_paths"] = 0
    a, b = (
        trees.from_response(no_routes, arm=arm, target=TARGET, options=OPTIONS, expansions=[TARGET])
        for arm in ("a", "b")
    )
    judged = compare.judge_trees(a, b)
    routes = next(j for j in judged.judgements if j.lens == "routes")
    assert routes.verdict == "undecided"
    assert "nothing to agree about" in routes.why
    # The lenses that did see something still decide, so one empty lens does
    # not take the whole run down with it.
    explored = next(j for j in judged.judgements if j.lens == "explored")
    assert explored.verdict == "confirmed"


def test_a_lens_that_saw_something_still_confirms() -> None:
    judged = compare.judge_trees(recording("a"), recording("b"))
    assert [j.verdict for j in judged.judgements if j.lens == "routes"] == ["confirmed"]


def test_the_counts_claim_includes_how_many_expansions_the_search_ran() -> None:
    """Run 57's other half. `Asked` can only see what the expander witnessed,
    because the gateway memoises; the iteration count is what it cannot hide,
    since every iteration of either planner's loop is exactly one
    `expand_one` call. Without this a port that ran a different number of
    expansions and reached the same molecules would pass."""
    held = recording()
    busier = recording(arm="busier", iterations=held.stats.iterations + 1)
    mine = list(trees.Totals(held).read())
    theirs = list(trees.Totals(busier).read())
    assert mine[0].value != theirs[0].value
    # And the comparison refutes on it, rather than only reporting it.
    judged = compare.judge_trees(held, busier)
    assert judged.verdict == "refuted"
    assert [j.lens for j in judged.judgements if j.verdict == "refuted"] == ["totals"]
