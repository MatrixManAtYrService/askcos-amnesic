"""Guards inside the experiment scripts, checked without a fermenter.

The experiments themselves need a box; the decisions they make about their
own inputs do not, and those are where a run can be spent on a question
nobody asked. Imported by path because `experiments/` is a directory of
scripts rather than a package — it is what `experiment run` hands to the
runner.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

EXPERIMENTS = Path(__file__).resolve().parent.parent / "experiments"


def load(name: str):
    spec = importlib.util.spec_from_file_location(f"_experiment_{name}", EXPERIMENTS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def tree_search():
    return load("tree_search_matches")


def test_naming_buyables_against_a_priced_profile_is_refused(tree_search) -> None:
    """`is_terminal`'s `buyable()` is `bool(ppg) or smiles in custom_buyables`.

    An **or**: a list is additive, so naming the table's leaves while the
    catalogues are seeded cannot deepen the search. Run 35 was launched that
    way and spent fifteen minutes confirming two one-expansion searches, plus
    a perturbed third that had nothing to reorder — a confirmation computed
    over a set where no disagreement was possible. The contradiction is in
    the request, so it is refused before the stack is built.
    """
    priced = tree_search.Params(buyables="leaves", profile="bkms")
    with pytest.raises(tree_search.Broken) as caught:
        tree_search._named_buyables(priced)
    said = str(caught.value)
    assert "bkms_unpriced" in said and "is_terminal" in said


def test_the_deep_case_is_the_unpriced_profile(tree_search) -> None:
    deep = tree_search.Params(buyables="leaves", profile="bkms_unpriced")
    named = tree_search._named_buyables(deep)
    # The table's own leaves, computed rather than written down: naming them
    # by hand is what made run 26 enumerate no routes at all.
    assert named == list(tree_search.expander.leaves())
    assert "c1ccccc1" in named and "O=C(O)c1ccccc1O" not in named


def test_the_catalogue_case_names_nothing(tree_search) -> None:
    over_catalogue = tree_search.Params(profile="bkms")
    assert tree_search._named_buyables(over_catalogue) == []


def test_a_partial_list_is_still_accepted(tree_search) -> None:
    # Deliberately partial, for asking what a missing leaf does to the routes.
    partial = tree_search.Params(buyables="c1ccccc1, O=C=O", profile="bkms_unpriced")
    assert tree_search._named_buyables(partial) == ["c1ccccc1", "O=C=O"]


@pytest.fixture(scope="module")
def pricer_experiment():
    return load("pricer_matches")


def test_the_pricer_comparison_can_tell_things_apart(pricer_experiment) -> None:
    """`comparison_works` is ten assertions about two instruments, run before
    the stack is built: the pricer's comparison, and the row-for-row one
    between the port's file and the collection. Running it here too costs
    nothing and means a change that blunts either fails in the suite rather
    than on the box."""
    checked = pricer_experiment.comparison_works("test")
    assert checked == {
        "confirmed": "confirmed",
        "flipped_decision": "refuted",
        "moved_price": "refuted",
        "nothing_found": "refused",
        "everything_found": "refused",
        "catalogue_identical": "confirmed",
        "dropped_row": "refuted",
        "moved_row": "refuted",
        "carried_field": "set aside",
        "empty_collection": "refused",
    }


def test_a_mangled_molecule_is_near_the_real_one(pricer_experiment) -> None:
    """The misses have to be *near* misses. An invented SMILES misses for
    uninteresting reasons; a sampled one with a character moved is what a
    canonicaliser disagreement looks like from the pricer's side."""
    mangles = pricer_experiment._mangles("c1ccccc1O")
    assert "C1ccccc1O" in mangles  # an aromatic atom written aliphatic
    assert "c9ccccc1O" in mangles  # a ring closure renumbered
    assert all(m != "c1ccccc1O" for m in mangles)
    # Nothing is offered for a string with no handle on it but the padding.
    assert pricer_experiment._mangles("O") == ["OC", "CO"]


def test_no_sources_means_every_source(pricer_experiment) -> None:
    """`None` and `[]` are different inputs to upstream: `None` leaves `source`
    out of the query, while `[]` short-circuits the lookup to "nothing is
    purchasable" before Mongo is touched. The parameter can only produce the
    first."""
    assert pricer_experiment._sources(pricer_experiment.Params()) is None
    assert pricer_experiment._sources(pricer_experiment.Params(sources=" , ")) is None
    assert pricer_experiment._sources(pricer_experiment.Params(sources="mcule, sigma")) == [
        "mcule",
        "sigma",
    ]


def test_every_stage_that_reads_the_corpus_is_handed_the_corpus(pricer_experiment) -> None:
    """Run 42's fault: `tied` reused run 40's checkpoint over run 40's corpus.

    Its arguments were the seed digest and a filename. The sampling rule had
    changed underneath both — `count_documents` instead of
    `estimated_document_count`, so the step moved from 3,596 to 3,698 and a
    different 200 molecules were drawn — and the file was overwritten at the
    same path. Nothing in the fingerprint could tell, so the run excluded run
    40's three tied molecules from a corpus that had two of its own.

    The fix is not a better name: it is to pass the content. A stage that is
    handed the molecules has them in its fingerprint by construction, and
    `digest` is then for reading the logs rather than for keeping anything in
    step by hand.
    """
    import inspect

    consumers = (
        "upstream_answers",
        "rules_answers",
        "tied",
        "parquet_answers",
        "port_answers",
        "tab_answers",
    )
    for name in consumers:
        stage = getattr(pricer_experiment, name)
        parameters = inspect.signature(stage.fn).parameters
        assert "molecules" in parameters, f"{name} does not take the corpus it reads"
        assert parameters["molecules"].annotation == "tuple[str, ...]"
        # And nothing takes a path to it, which is the thing that went stale.
        assert not [p for p in parameters if p.endswith("_path")], name
    # `spellings` is the exception that proves the rule: it already took the
    # sampled molecules as a tuple, so it re-ran in run 42 while `tied` did not.
    assert "sampled" in inspect.signature(pricer_experiment.spellings.fn).parameters


def test_the_corpus_names_its_file_after_what_is_in_it(pricer_experiment) -> None:
    """Two sampling rules over one catalogue wrote the same filename, and the
    second overwrote the first while every checkpoint kept pointing at the
    name. The seed digest says which catalogue; it does not say which 250
    molecules."""
    import inspect

    source = inspect.getsource(pricer_experiment.corpus.fn)
    assert 'work_path("pricer-corpus", key, digest' in source
    assert "hashlib.sha256" in source


def test_only_the_buyables_files_reach_the_catalogue_build(pricer_experiment) -> None:
    """Run 42's second failure, and its own guard caught it.

    `converted` was handed `present(names)` — the whole `bkms` profile — and
    refused: `historian.bkms_metabolic.json.gz` carries no `_id` on any of its
    12,796 documents, which is fine for the plain insert it gets and fatal to
    an upsert-on-`_id` collapse. The conversion's rule is upstream's rule for
    *one* collection and means nothing for the others, so the selection is by
    the dataset's collection and not by a path substring.
    """
    from askcos_verify import datasets

    names = [d.name for d in datasets.wanted(None, "bkms")]
    found = [(name, "digest") for name in names]
    chosen = pricer_experiment._catalogue_files(found)
    assert [name for name, _ in chosen] == [
        "buyables/mcule_buyables_fd2.json.gz",
        "buyables/chembridge_buyables.json.gz",
        "buyables/chemspace_buyables_2026Oct.json.gz",
        "buyables/buyables.json.gz",
    ]
    # Load order, not alphabetical: the four upsert into one another, so a
    # different order is a different catalogue wherever an `_id` repeats.
    assert len(chosen) < len(found)
    assert all("historian" not in name and "templates" not in name for name, _ in chosen)


def test_the_port_arm_runs_the_implementation_and_not_a_description(pricer_experiment) -> None:
    """The fourth arm has to be the thing itself.

    Every arm before it was a sentence about upstream's pricer: the service's
    own answers, the rules read off its source, and those rules over the
    Parquet. This one runs `nix run .#pricer-run`, which is DuckDB-WASM and
    the Rust crate — so a confirmation here is about code the tab carries. A
    test, because the easy mistake is to let this arm quietly become a fifth
    way of calling `pricer.priced`.
    """
    import inspect

    source = inspect.getsource(pricer_experiment.port_answers.fn)
    assert "nix run .#pricer-run" in source
    # The call, not the name: the docstring says what this arm is *not*, and
    # a test that could not tell those apart would have to be deleted the
    # first time somebody explained the arm properly.
    assert "pricer.priced(" not in source, "the port arm must not recompute the answer in Python"


def test_both_runner_arms_check_the_order_they_got_back(pricer_experiment) -> None:
    """A runner that answered in some other order would make every claim a
    claim about the wrong molecule, and `judge_pricer` keys on SMILES so it
    would never notice. Cheap to check, and the check is what lets an arm read
    answers positionally at all.

    Both arms read a file a subprocess wrote, so both need it, and they share
    one `_in_order` rather than two copies that could drift apart."""
    import inspect

    helper = inspect.getsource(pricer_experiment._in_order)
    assert "strict=True" in helper
    assert "are not in the order they were asked" in helper
    for arm in ("port_answers", "tab_answers"):
        source = inspect.getsource(getattr(pricer_experiment, arm).fn)
        assert "_in_order(" in source, f"{arm} reads a file positionally without checking it"


def test_the_tab_arm_opens_the_page_and_recomputes_nothing(pricer_experiment) -> None:
    """The fifth arm's whole content is *where* it ran.

    It has to drive the page -- `nix run .#browser-pricer`, chromium, the
    engine in a worker, the extension from the page's own origin -- because an
    arm that read the Parquet any other way would be the `port` arm under a
    second name, and the pricer's status would claim a browser it never
    opened.
    """
    import inspect

    source = inspect.getsource(pricer_experiment.tab_answers.fn)
    assert "nix run .#browser-pricer" in source
    assert "pricer.priced(" not in source, "the tab arm must not recompute the answer in Python"


def test_the_tab_arm_refuses_a_source_filter_rather_than_dropping_it(pricer_experiment) -> None:
    """The page asks the catalogue for every source. A run that filters by one
    would otherwise get a recording whose `sources` field says something the
    arm never did, and `judge_pricer` compares recordings, not intentions."""
    import inspect

    source = inspect.getsource(pricer_experiment.tab_answers.fn)
    assert "if sources is not None:" in source
    assert "Broken(" in source


def test_the_empty_source_filter_is_spelled_so_the_runner_can_tell(pricer_experiment) -> None:
    """`sources=[]` and `sources=None` are opposite answers -- nothing is
    purchasable, versus every catalogue -- and a comma-joined list spells both
    as the empty string."""
    import inspect

    source = inspect.getsource(pricer_experiment.port_answers.fn)
    assert '"[]" if sources == [] else' in source


@pytest.fixture(scope="module")
def expand_one():
    return load("expand_one_matches")


def test_the_expansion_comparison_can_tell_things_apart(expand_one) -> None:
    """`comparison_works` is five assertions about one instrument, run before
    the stack is built. Running it here too costs nothing and means a change
    that blunts it fails in the suite rather than after upstream has spent half
    an hour recording."""
    assert expand_one.comparison_works("test") == {
        "confirmed": "confirmed",
        "reordered": "refuted",
        "moved_property": "refuted",
        "incomplete_recording": "undecided",
        "all_dead_ends": "undecided",
    }


def test_the_recorder_stage_is_handed_the_molecules_it_records(expand_one) -> None:
    """Run 42's rule, on this flow: a stage that is handed the molecules has
    them in its fingerprint by construction, and the digest is then for
    reading the logs rather than for keeping anything in step by hand."""
    import inspect

    parameters = inspect.signature(expand_one.recorded.fn).parameters
    assert "molecules" in parameters
    assert parameters["molecules"].annotation == "tuple[str, ...]"
    assert not [p for p in parameters if p.endswith("_path")]


def test_the_port_arm_replays_the_recording_and_recomputes_nothing(expand_one) -> None:
    """The port's whole claim is that it reshapes recorded answers the way
    upstream does. An arm that called anything itself would be comparing two
    models as well as two implementations -- which is the design
    `modules/expand_one/src/recorded.rs` exists to avoid."""
    import inspect

    source = inspect.getsource(expand_one.replayed.fn)
    assert "nix run .#expand-one-run" in source
    assert "callees.jsonl" in source


def test_the_port_arm_is_given_upstreams_inputs_rather_than_asserting_its_own(
    expand_one,
) -> None:
    """`expand-one-run`'s answers do not echo the options or the recording they
    were produced from, so an arm that filled those in from its own parameters
    would make `inputs_differ` vacuous exactly when it matters: when the two
    arms were driven by different recordings."""
    import inspect

    source = inspect.getsource(expand_one.expand_one_matches.script_fn)
    assert "options=held.options" in source and "callees=held.callees" in source


# -- the tree search's port arm ----------------------------------------------


def test_the_port_arm_replays_a_recording_rather_than_asking_the_table_again(
    tree_search,
) -> None:
    """The port's claim is that it searches the way upstream does over the same
    answers. An arm that asked the table again would be comparing two tables
    as well as two searches -- and with the perturbed arm it would be
    comparing a moved table against an unmoved one, which is a difference in
    the inputs reported as the search's."""
    import inspect

    source = inspect.getsource(tree_search.replayed.fn)
    assert "searches.Ported" in source
    assert "upstream.request" in source
    # And the request itself is built where both halves of it are: upstream's
    # own answer and the table's own answers.
    recorded = inspect.getsource(tree_search.searched.fn)
    assert "searches.request_from" in recorded
    assert "searches.prices_and_history" in recorded


def test_the_port_is_checked_against_a_real_upstream_tree_before_the_stack(
    tree_search,
) -> None:
    """The cheapest stage in the flow is the one that compares the port with a
    tree upstream already produced from this table. It must run before
    anything is built, and it must refuse rather than report: a port that
    explores a different graph makes every later number meaningless."""
    import inspect

    source = inspect.getsource(tree_search.port_replays_the_golden_tree.fn)
    # Both fixtures, because they exercise different fields: the deep one has
    # four routes and no prices, the shallow one has prices from upstream's
    # catalogues. One of them leaves half of `explored` unexercised.
    assert "tree_fixed_expander.json" in source
    assert "tree_priced.json" in source
    assert "raise Broken" in source
    body = inspect.getsource(tree_search.tree_search_matches.script_fn)
    assert body.index("port_replays_the_golden_tree(") < body.index("upstream_up(")


def test_the_port_arm_is_judged_against_the_recording_it_was_handed(
    tree_search,
) -> None:
    """Against `first`, not `second`: the port replays the first arm's answers,
    and judging it against the other recording would compare two recordings as
    well as two implementations."""
    import inspect

    body = inspect.getsource(tree_search.tree_search_matches.script_fn)
    assert "replayed(first, commit, \"port\", p)" in body
    assert "trees.read(first.path), trees.read(port.path)" in body


# -- the Retro* flow ----------------------------------------------------------


@pytest.fixture
def retro_star():
    return load("retro_star_matches")


def test_the_retro_star_flow_starts_the_other_planner(retro_star) -> None:
    """`retro_star`, not `mcts`: they are two upstream modules on two ports,
    and a flow that started the wrong one would compare the port against the
    planner it is not a port of."""
    assert retro_star.Params().modules == "mongo,gateway,retro_star"
    import inspect

    source = inspect.getsource(retro_star._ask_retro_star)
    assert "/api/tree-search/retro-star/call-sync-without-token" in source


def test_the_retro_star_flow_records_the_value_function(retro_star) -> None:
    """`Vm` is not in upstream's `PATH_KEY_DICT`, so the ring counts are the
    one input to this planner that cannot be read back out of what it
    answered. They have to be recorded from upstream's own module."""
    import inspect

    source = inspect.getsource(retro_star.recorded_rings.fn)
    assert "nix/golden/record_rings.py" in source
    assert "upstream-python-retro_star" in source
    # And keyed on the molecules themselves, not on a path: run 42's rule.
    parameters = inspect.signature(retro_star.recorded_rings.fn).parameters
    assert parameters["molecules"].annotation == "tuple[str, ...]"
    assert not [p for p in parameters if p.endswith("_path")]


def test_the_retro_star_port_arm_uses_its_own_runner(retro_star) -> None:
    import inspect

    source = inspect.getsource(retro_star.replayed.fn)
    assert 'runner="retro-star-run"' in source
    assert "searches.retro_star_request_from" in inspect.getsource(retro_star.searched.fn)


def test_the_retro_star_flow_leaves_the_value_network_off(retro_star) -> None:
    """Upstream's default, and the port refuses the option rather than
    standing `number_of_rings` in for the network."""
    import inspect

    source = inspect.getsource(retro_star._request)
    assert '"use_value_network": False' in source
