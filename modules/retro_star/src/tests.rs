//! What the planner has to do, pinned.
//!
//! The table is `verify/askcos_verify/expander.py`'s, the same one MCTS's
//! tests use, so the two planners can be read side by side on identical
//! chemistry. What differs is everything about how they get there, and the
//! tests that matter here are the ones where Retro\* and MCTS part company:
//! the reaction-number arithmetic, the per-occurrence nodes, and the
//! expansions the planner therefore asks for twice.
//!
//! Unlike `mcts`, there is no recorded upstream tree to assert against yet —
//! `verify/golden/` has one for MCTS because that comparison ran first. The
//! numbers below are derived from upstream's Algorithm 2 by hand; what
//! validates them against upstream is the experiment, and
//! `docs/equivalence/retro_star.md` carries its result.

use std::collections::HashMap;

use crate::{
    search, Answer, Expansion, History, Options, Price, ReactionProperties, Recorded, Recording,
    Unsupported,
};

// -- the table ----------------------------------------------------------------

const ASPIRIN: &str = "CC(=O)Oc1ccccc1C(=O)O";
const ACETIC: &str = "CC(=O)O";
const ANHYDRIDE: &str = "CC(=O)OC(C)=O";
const SALICYLIC: &str = "O=C(O)c1ccccc1O";
const PHENOL: &str = "Oc1ccccc1";
const BENZENE: &str = "c1ccccc1";
const CHLOROBENZENE: &str = "Clc1ccccc1";
const CARBON_DIOXIDE: &str = "O=C=O";

/// `expander.SCORES`: by rank, so a rank's score never depends on the
/// molecule.
const SCORES: [f64; 4] = [0.9, 0.45, 0.2, 0.1];
/// `expander.outcomes`' fixed plausibility.
const PLAUSIBILITY: f64 = 0.8;

/// `expander.TABLE`, in the same order, because the order is what the search
/// reads: equal UCB scores are broken by it.
fn table() -> Vec<(&'static str, Vec<Vec<&'static str>>)> {
    vec![
        (ASPIRIN, vec![vec![ACETIC, SALICYLIC], vec![ANHYDRIDE, SALICYLIC]]),
        (SALICYLIC, vec![vec![PHENOL, CARBON_DIOXIDE]]),
        (PHENOL, vec![vec![BENZENE], vec![CHLOROBENZENE]]),
        (BENZENE, vec![]),
    ]
}

/// `expander.leaves()`: the precursors the table cannot expand further.
fn leaves() -> Vec<String> {
    let table = table();
    let mut out: Vec<String> = Vec::new();
    for (_, routes) in &table {
        for route in routes {
            for precursor in route {
                let expandable = table
                    .iter()
                    .any(|(smiles, routes)| smiles == precursor && !routes.is_empty());
                if !expandable && !out.iter().any(|seen| seen == precursor) {
                    out.push((*precursor).to_string());
                }
            }
        }
    }
    out.sort();
    out
}

fn expansions_for(smiles: &str, routes: &[Vec<&str>]) -> Vec<Expansion> {
    routes
        .iter()
        .enumerate()
        .map(|(index, precursors)| {
            let rank = index + 1;
            let joined = precursors.join(".");
            let score = SCORES[rank.min(SCORES.len()) - 1];
            Expansion {
                outcome: joined.clone(),
                average_model_score: score,
                precursor_rank: rank as i64,
                precursor_score: score,
                precursor_properties: serde_json::json!({}),
                model_metadata: serde_json::json!([{
                    "backend": "fixed_expander",
                    "model_name": "fixed_expander",
                    "model_score": score,
                    "rank": rank,
                }]),
                reaction_properties: ReactionProperties {
                    canonical_reaction_smiles: format!("{joined}>>{smiles}"),
                    plausibility: PLAUSIBILITY,
                    rest: HashMap::new(),
                },
            }
        })
        .collect()
}

/// A recording of the table: every expansion, every price at zero, every
/// history empty, and canonicalisation as the identity.
///
/// Zero prices and the empty history are the `bkms_unpriced` profile run 36
/// used, which is what makes `custom_buyables` the only thing that can end
/// the search — and so what makes the depth of the tree an input rather than
/// a discovery.
fn recording() -> Recording {
    let mut recorded = Recording::default();
    let mut everything: Vec<String> = Vec::new();
    for (smiles, routes) in table() {
        recorded
            .expansions
            .insert(smiles.to_string(), expansions_for(smiles, &routes));
        everything.push(smiles.to_string());
        for route in &routes {
            let joined = route.join(".");
            recorded.canonical.insert(joined.clone(), Some(joined));
            for precursor in route {
                everything.push((*precursor).to_string());
            }
        }
    }
    // Everything the table mentions: the search prices and looks up the
    // history of every chemical it creates.
    for smiles in &everything {
        recorded.canonical.insert(smiles.clone(), Some(smiles.clone()));
        recorded.price.insert(smiles.clone(), Price::default());
        recorded.historian.insert(smiles.clone(), History::default());
    }
    // Anything the table does not expand is a dead end, which is an answer.
    for smiles in &everything {
        recorded
            .expansions
            .entry(smiles.clone())
            .or_insert_with(Vec::new);
    }
    // `number_of_rings` is the default value function, so every chemical the
    // planner creates needs one — terminal ones included, since upstream asks
    // before it looks at `terminal`.
    for (smiles, rings) in [
        (ASPIRIN, 1usize),
        (ACETIC, 0),
        (ANHYDRIDE, 0),
        (SALICYLIC, 1),
        (PHENOL, 1),
        (BENZENE, 1),
        (CHLOROBENZENE, 1),
        (CARBON_DIOXIDE, 0),
    ] {
        recorded.rings.insert(smiles.to_string(), rings);
    }
    recorded
}

/// The options the comparison submits, matching the MCTS flow's.
fn options() -> Options {
    Options {
        max_iterations: Some(25),
        max_depth: 4,
        max_branching: 25,
        custom_buyables: leaves(),
        ..Options::default()
    }
}

fn run(recorded: Recording, options: Options) -> crate::Searched {
    let callees = Recorded::new(recorded);
    let searched = search(&callees, ASPIRIN, options).expect("the search should run");
    assert!(
        callees.missing().is_empty(),
        "the recording came up short: {:?}",
        callees.missing()
    );
    searched
}

fn reactions_of(route: &crate::Route) -> Vec<String> {
    let mut out: Vec<String> = route
        .nodes
        .iter()
        .filter(|node| node.smiles.contains(">>"))
        .map(|node| node.smiles.clone())
        .collect();
    out.sort();
    out
}


// -- the tree the planner builds ---------------------------------------------

#[test]
fn the_table_gives_a_tree_whose_collapsed_graph_is_the_whole_table() {
    let searched = run(recording(), options());

    assert_eq!(searched.stats.total_iterations, 5);
    assert_eq!(searched.stats.total_chemicals, 8);
    assert_eq!(searched.stats.total_reactions, 5);
    assert_eq!(searched.stats.total_templates, 5);
    assert_eq!(searched.stats.total_paths, 4);
    assert_eq!(searched.edges.len(), 13);

    // Five expansions for three molecules: salicylic acid and phenol are each
    // reached twice — once under acetic acid's route to aspirin and once
    // under the anhydride's — and Retro* makes a fresh node for every
    // occurrence, so it asks the expander again. MCTS shares the node and
    // asks once. This list is the clearest signature of the difference
    // between the two planners, and `trees.py`'s `Asked` lens compares it.
    assert_eq!(
        searched.asked,
        vec![ASPIRIN, SALICYLIC, PHENOL, SALICYLIC, PHENOL]
    );

    // And the four routes, which are the same four MCTS finds: the graph the
    // answer is built from is collapsed, so two occurrences of one chemical
    // are one node again.
    let mut routes: Vec<Vec<String>> = searched.routes.iter().map(reactions_of).collect();
    routes.sort();
    assert_eq!(routes.len(), 4);
    assert!(routes.iter().all(|route| route.len() == 3));
}

#[test]
fn the_answer_holds_one_node_per_chemical_however_often_it_was_reached() {
    // `collapse_tree` merges `smiles_1`, `smiles_2` … back into `smiles`
    // before anything is read off the graph, so no suffix can reach a reader
    // — and a reader that saw one would have no way to know it was the same
    // chemistry.
    let searched = run(recording(), options());
    let payload = searched.payload();
    let nodes = payload["uds"]["node_dict"].as_object().expect("node_dict");
    assert!(
        nodes.keys().all(|key| !key.contains('_')),
        "an occurrence suffix reached the answer: {:?}",
        nodes.keys().collect::<Vec<_>>()
    );
    // Eight chemicals and five reactions, each once.
    assert_eq!(nodes.len(), 13);
    assert_eq!(
        nodes.keys().filter(|key| key.contains(">>")).count(),
        5
    );
}

#[test]
fn a_chemical_is_priced_once_per_occurrence_not_once_per_chemical() {
    // The other side of the same coin, and the reason the recording is keyed
    // by SMILES rather than by occurrence: upstream calls the pricer, the
    // historian and the value function inside `create_chemical_node`, which
    // runs for every occurrence. A port that cached per chemical would get
    // the same tree and ask fewer questions.
    let mut recorded = recording();
    recorded.price.remove(SALICYLIC);
    let request = serde_json::json!({
        "target": ASPIRIN,
        "options": options(),
        "recording": recorded,
    });
    match crate::answer(&request.to_string()).expect("the request parses") {
        Answer::Incomplete { missing, .. } => {
            // Named once however many occurrences asked for it.
            assert_eq!(missing, vec![format!("price({SALICYLIC:?})")]);
        }
        other => panic!("expected a hole, got {other:?}"),
    }
}

// -- the value function ------------------------------------------------------

#[test]
fn every_chemical_needs_a_ring_count_including_the_terminal_ones() {
    // `number_of_rings` is upstream's default value function and it is called
    // *before* `terminal` is looked at, so a recording that covered only the
    // unsolved chemicals would be short. Benzene is terminal here and its
    // ring count is still asked for.
    let mut recorded = recording();
    recorded.rings.remove(BENZENE);
    let request = serde_json::json!({
        "target": ASPIRIN,
        "options": options(),
        "recording": recorded,
    });
    match crate::answer(&request.to_string()).expect("the request parses") {
        Answer::Incomplete { missing, .. } => {
            assert_eq!(missing, vec![format!("rings({BENZENE:?})")]);
        }
        other => panic!("expected a hole, got {other:?}"),
    }
}

#[test]
fn the_value_network_is_refused_rather_than_stood_in_for() {
    let callees = Recorded::new(recording());
    assert_eq!(
        search(
            &callees,
            ASPIRIN,
            Options {
                use_value_network: true,
                ..options()
            }
        )
        .err(),
        Some(Unsupported::NotPorted("the value network"))
    );
}

// -- the cost steers the search ----------------------------------------------

/// A table with two branches that lead to *different* chemicals, so which one
/// the planner prefers is visible in what it asks about next.
fn two_branches(first_score: f64, second_score: f64) -> Recording {
    let left = "CCO";
    let right = "CCC";
    let mut recorded = Recording::default();
    let mut expansions = Vec::new();
    for (index, (precursor, score)) in [(left, first_score), (right, second_score)]
        .into_iter()
        .enumerate()
    {
        let rank = index + 1;
        expansions.push(Expansion {
            outcome: precursor.to_string(),
            average_model_score: score,
            precursor_rank: rank as i64,
            precursor_score: score,
            precursor_properties: serde_json::json!({}),
            model_metadata: serde_json::json!([]),
            reaction_properties: ReactionProperties {
                canonical_reaction_smiles: format!("{precursor}>>{ASPIRIN}"),
                plausibility: PLAUSIBILITY,
                rest: HashMap::new(),
            },
        });
    }
    recorded.expansions.insert(ASPIRIN.to_string(), expansions);
    // Each branch expands once more, to something terminal, so both are
    // worth exploring and neither is a dead end.
    for (precursor, leaf) in [(left, "C"), (right, "CC")] {
        recorded.expansions.insert(
            precursor.to_string(),
            vec![Expansion {
                outcome: leaf.to_string(),
                average_model_score: 0.5,
                precursor_rank: 1,
                precursor_score: 0.5,
                precursor_properties: serde_json::json!({}),
                model_metadata: serde_json::json!([]),
                reaction_properties: ReactionProperties {
                    canonical_reaction_smiles: format!("{leaf}>>{precursor}"),
                    plausibility: PLAUSIBILITY,
                    rest: HashMap::new(),
                },
            }],
        );
        recorded.expansions.insert(leaf.to_string(), Vec::new());
    }
    for smiles in [ASPIRIN, left, right, "C", "CC"] {
        recorded.canonical.insert(smiles.to_string(), Some(smiles.to_string()));
        recorded.price.insert(smiles.to_string(), Price::default());
        recorded.historian.insert(smiles.to_string(), History::default());
        recorded.rings.insert(smiles.to_string(), 0);
    }
    recorded
}

#[test]
fn the_cheaper_branch_is_expanded_first_and_the_cost_is_one_minus_the_score() {
    // A reaction's cost is `1 - model_score` plus its precursors' reaction
    // numbers, and selection takes the frontier chemical whose parent
    // reaction has the smallest `Vt`. So the higher-scoring branch is the
    // cheaper one, and it goes first.
    let searched = run(
        two_branches(0.9, 0.1),
        Options {
            custom_buyables: vec!["C".to_string(), "CC".to_string()],
            ..options()
        },
    );
    assert_eq!(searched.asked[1], "CCO", "asked {:?}", searched.asked);

    // Flip the scores and the planner changes its mind, which is what makes
    // the first assertion about the arithmetic rather than about the order
    // the table happened to list them in.
    let flipped = run(
        two_branches(0.1, 0.9),
        Options {
            custom_buyables: vec!["C".to_string(), "CC".to_string()],
            ..options()
        },
    );
    assert_eq!(flipped.asked[1], "CCC", "asked {:?}", flipped.asked);
}

#[test]
fn the_value_function_enters_the_cost_and_can_reorder_the_frontier() {
    // `Vm` is the value function's guess, it initialises a chemical's
    // reaction number, and that number is part of its parent reaction's. So a
    // chemical the value function dislikes makes its whole branch look
    // expensive — with `number_of_rings` as the function, a ring count is
    // enough to reorder the search.
    let mut recorded = two_branches(0.9, 0.8);
    recorded.rings.insert("CCO".to_string(), 5);
    let searched = run(
        recorded,
        Options {
            custom_buyables: vec!["C".to_string(), "CC".to_string()],
            ..options()
        },
    );
    // Without the rings, 0.9 beats 0.8 and `CCO` goes first (the test above).
    // Five rings add 5 to its branch's cost, so the other one wins.
    assert_eq!(searched.asked[1], "CCC", "asked {:?}", searched.asked);
}

// -- termination and bounds --------------------------------------------------

#[test]
fn a_dead_end_is_asked_once_and_then_finished() {
    // Upstream's `_expand` returns *without* setting `expanded` when the
    // expander answers nothing; what takes the node off the frontier is
    // `_update`, whose `min()` over an empty sequence raises and is caught by
    // setting `done`. A port that only set `expanded` would loop forever on
    // the same chemical, and a port that only set `done` in `_expand` would
    // agree here and diverge where upstream's order matters.
    let mut recorded = two_branches(0.9, 0.1);
    // `CCO` now expands to nothing and is not buyable: a real dead end.
    recorded.expansions.insert("CCO".to_string(), Vec::new());
    let searched = run(
        recorded,
        Options {
            custom_buyables: vec!["C".to_string(), "CC".to_string()],
            ..options()
        },
    );
    assert_eq!(
        searched.asked.iter().filter(|s| *s == "CCO").count(),
        1,
        "asked {:?}",
        searched.asked
    );
}

#[test]
fn a_chemical_at_the_depth_bound_is_finished_when_it_is_created() {
    // Retro* enforces the depth bound at creation — `min_depth >= max_depth`
    // sets `done` — rather than during selection, and the target starts at
    // depth **1** rather than 0. With `max_depth` 3, phenol is created at
    // depth 3 and never joins the frontier.
    let searched = run(
        recording(),
        Options {
            max_depth: 3,
            ..options()
        },
    );
    assert!(
        !searched.asked.iter().any(|smiles| smiles == PHENOL),
        "asked {:?}",
        searched.asked
    );
    assert_eq!(searched.asked, vec![ASPIRIN, SALICYLIC, SALICYLIC]);
}

#[test]
fn the_iteration_bound_stops_an_unfinished_search() {
    let searched = run(
        recording(),
        Options {
            max_iterations: Some(2),
            ..options()
        },
    );
    assert_eq!(searched.stats.total_iterations, 2);
    assert_eq!(searched.asked, vec![ASPIRIN, SALICYLIC]);
}

#[test]
fn a_search_with_no_countable_bound_is_refused() {
    let callees = Recorded::new(recording());
    assert_eq!(
        search(
            &callees,
            ASPIRIN,
            Options {
                max_iterations: None,
                ..options()
            }
        )
        .err(),
        Some(Unsupported::Unbounded)
    );
}

#[test]
fn the_target_is_never_terminal_however_cheap_it_is() {
    let mut recorded = recording();
    recorded.price.insert(
        ASPIRIN.to_string(),
        Price {
            ppg: 1.5,
            properties: None,
        },
    );
    let searched = run(recorded, options());
    let target = searched
        .nodes
        .iter()
        .find(|node| node.smiles == ASPIRIN)
        .expect("the target is in the tree");
    assert_eq!(target.terminal, Some(false));
    assert!(searched.stats.total_iterations > 0);
}

#[test]
fn naming_a_chemical_cannot_stop_a_catalogue_terminating_another() {
    let mut recorded = recording();
    recorded.price.insert(
        SALICYLIC.to_string(),
        Price {
            ppg: 0.23,
            properties: None,
        },
    );
    let searched = run(
        recorded,
        Options {
            custom_buyables: vec![BENZENE.to_string()],
            ..options()
        },
    );
    let salicylic = searched
        .nodes
        .iter()
        .find(|node| node.smiles == SALICYLIC)
        .unwrap();
    assert_eq!(salicylic.terminal, Some(true));
    assert!(!searched.asked.iter().any(|smiles| smiles == SALICYLIC));
}

// -- refusals and holes ------------------------------------------------------

#[test]
fn an_outcome_rdkit_cannot_read_is_refused_rather_than_skipped() {
    // The one place this planner's handling differs from MCTS's for the same
    // input: MCTS's `canonicalize_smiles` returns `""` and its caller skips
    // the precursor, while this one calls `Chem.MolToSmiles` on a `None` and
    // raises. Refusing is the honest port of raising; skipping would make the
    // port explore a tree upstream never reaches.
    let mut recorded = recording();
    let joined = format!("{ACETIC}.{SALICYLIC}");
    recorded.canonical.insert(joined.clone(), None);
    let callees = Recorded::new(recorded);
    assert_eq!(
        search(&callees, ASPIRIN, options()).err(),
        Some(Unsupported::Unreadable(joined))
    );
}

#[test]
fn what_this_crate_does_not_do_is_refused_and_not_approximated() {
    for (options, expected) in [
        (
            Options {
                score_trees: true,
                ..options()
            },
            "scoring pathways (score_trees)",
        ),
        (
            Options {
                cluster_trees: true,
                ..options()
            },
            "clustering pathways (cluster_trees)",
        ),
        (
            Options {
                max_elements: Some(serde_json::json!({"C": 10})),
                ..options()
            },
            "the max_elements criterion",
        ),
        (
            Options {
                property_criteria: Some(serde_json::json!([])),
                ..options()
            },
            "the property_criteria criterion",
        ),
    ] {
        let callees = Recorded::new(recording());
        assert_eq!(
            search(&callees, ASPIRIN, options).err(),
            Some(Unsupported::NotPorted(expected))
        );
    }
}

#[test]
fn return_first_stops_at_the_first_route_and_turns_the_ranker_off() {
    let callees = Recorded::new(recording());
    let searched = search(
        &callees,
        ASPIRIN,
        Options {
            return_first: true,
            score_trees: true,
            cluster_trees: true,
            ..options()
        },
    )
    .expect("return_first turns the ranker off itself");
    assert_eq!(
        searched.stats.first_path_iteration,
        Some(searched.stats.total_iterations)
    );
}

#[test]
fn a_hole_in_the_expansions_is_named_rather_than_read_as_a_dead_end() {
    let mut recorded = recording();
    recorded.expansions.remove(SALICYLIC);
    let request = serde_json::json!({
        "target": ASPIRIN,
        "options": options(),
        "recording": recorded,
    });
    match crate::answer(&request.to_string()).expect("the request parses") {
        Answer::Incomplete { missing, .. } => {
            assert_eq!(missing, vec![format!("expand_one({SALICYLIC:?})")]);
        }
        other => panic!("expected a hole, got {other:?}"),
    }
}

#[test]
fn a_recorded_number_replays_through_json_bit_for_bit() {
    // As in `mcts` and `expand_one`: every recorded number crosses JSON
    // twice, and `serde_json`'s `float_roundtrip` is what keeps it exact.
    // Run 52 found that the hard way two levels down.
    let mut recorded = recording();
    let mut aspirin = recorded.expansions[ASPIRIN].clone();
    aspirin[0].average_model_score = 0.9810285568237305;
    aspirin[0].reaction_properties.plausibility = 1.4618436220724287;
    recorded.expansions.insert(ASPIRIN.to_string(), aspirin);
    let request = serde_json::json!({
        "target": ASPIRIN,
        "options": options(),
        "recording": recorded,
    });
    let answered = crate::answer(&request.to_string()).expect("the request parses");
    let Answer::Searched { payload, .. } = answered else {
        panic!("expected a search, got {answered:?}");
    };
    let node = &payload["uds"]["node_dict"]["CC(=O)O.O=C(O)c1ccccc1O>>CC(=O)Oc1ccccc1C(=O)O"];
    assert_eq!(
        format!("{:?}", node["rxn_score_from_model"].as_f64().unwrap()),
        "0.9810285568237305"
    );
    assert_eq!(
        format!("{:?}", node["plausibility"].as_f64().unwrap()),
        "1.4618436220724287"
    );
}

#[test]
fn the_answer_has_upstreams_keys_so_one_reader_serves_both_arms() {
    let searched = run(recording(), options());
    let payload = searched.payload();
    for key in ["node_dict", "uuid2smiles", "graph", "pathways"] {
        assert!(payload["uds"].get(key).is_some(), "uds is missing {key}");
    }
    assert_eq!(payload["stats"]["total_paths"], serde_json::json!(4));
    assert!(
        payload["uds"]["uuid2smiles"][crate::paths::NIL_UUID].is_string(),
        "the target carries upstream's NIL uuid"
    );
    // A reaction node carries no price and no `terminal`; a chemical carries
    // both. `trees.py`'s `Node` reads exactly that.
    for (smiles, node) in payload["uds"]["node_dict"].as_object().unwrap() {
        if smiles.contains(">>") {
            assert!(node.get("terminal").is_none(), "{smiles} has a terminal");
            assert!(node.get("purchase_price").is_none(), "{smiles} has a price");
        } else {
            assert!(node["purchase_price"].is_number(), "{smiles} has no price");
            assert!(node["terminal"].is_boolean(), "{smiles} has no terminal");
        }
    }
}

#[test]
fn routes_are_ordered_by_the_product_of_their_plausibilities() {
    // The shared half, wired up: `sort_paths` is `search_graph`'s and has its
    // own tests through `mcts`. What this checks is that this planner hands it
    // the collapsed graph, without which the plausibilities would be read off
    // nodes that no route points at.
    let mut recorded = recording();
    let mut phenol_routes = expansions_for(PHENOL, &[vec![BENZENE], vec![CHLOROBENZENE]]);
    phenol_routes[0].reaction_properties.plausibility = 0.5;
    phenol_routes[1].reaction_properties.plausibility = 0.9;
    recorded.expansions.insert(PHENOL.to_string(), phenol_routes);
    let searched = run(recorded, options());
    let first = reactions_of(&searched.routes[0]);
    assert!(
        first.iter().any(|smiles| smiles.starts_with(CHLOROBENZENE)),
        "the more plausible route should lead: {first:?}"
    );
}
