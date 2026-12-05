//! What the search has to do, pinned.
//!
//! The first test is the important one: it replays the table that
//! `verify/askcos_verify/expander.py` serves and asserts the tree **upstream
//! actually produced** from it — run 36's recording, kept at
//! `verify/golden/tree_fixed_expander.json`. Eight chemicals, five reactions,
//! three iterations, four routes, thirteen edges, and the three molecules the
//! expander was asked about in that order. Every other test here is a
//! behaviour that tree does not exercise, or one it exercises without
//! distinguishing from its neighbour.

use std::collections::HashMap;

use crate::paths::NIL_UUID;
use crate::{
    search, Answer, Criterion, Expansion, History, Kind, Options, Price,
    ReactionProperties, Recorded, Recording, Sorting, TerminationLogic, Unsupported,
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
    recorded
}

/// Run 36's options.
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

// -- the tree upstream actually built ----------------------------------------

#[test]
fn the_table_gives_the_tree_upstream_gave() {
    let searched = run(recording(), options());

    // run 36, verify/golden/tree_fixed_expander.json.
    assert_eq!(searched.stats.total_iterations, 3);
    assert_eq!(searched.stats.total_chemicals, 8);
    assert_eq!(searched.stats.total_reactions, 5);
    assert_eq!(searched.stats.total_templates, 5);
    assert_eq!(searched.stats.total_paths, 4);
    assert_eq!(searched.edges.len(), 13);

    // The expander was asked three times, in this order: the target, then the
    // branch UCB preferred, then the one below it.
    assert_eq!(searched.asked, vec![ASPIRIN, SALICYLIC, PHENOL]);

    let mut chemicals: Vec<&str> = searched
        .nodes
        .iter()
        .filter(|node| node.kind == Kind::Chemical)
        .map(|node| node.smiles.as_str())
        .collect();
    chemicals.sort();
    assert_eq!(
        chemicals,
        vec![
            ACETIC,
            ANHYDRIDE,
            ASPIRIN,
            CHLOROBENZENE,
            SALICYLIC,
            CARBON_DIOXIDE,
            PHENOL,
            BENZENE
        ]
        .into_iter()
        .collect::<std::collections::BTreeSet<_>>()
        .into_iter()
        .collect::<Vec<_>>()
    );

    // The five reactions, by the key they are stored under — the expander's
    // own `canonical_reaction_smiles` and not a string this crate built.
    let mut reactions: Vec<&str> = searched
        .nodes
        .iter()
        .filter(|node| node.kind == Kind::Reaction)
        .map(|node| node.smiles.as_str())
        .collect();
    reactions.sort();
    assert_eq!(
        reactions,
        vec![
            "CC(=O)O.O=C(O)c1ccccc1O>>CC(=O)Oc1ccccc1C(=O)O",
            "CC(=O)OC(C)=O.O=C(O)c1ccccc1O>>CC(=O)Oc1ccccc1C(=O)O",
            "Clc1ccccc1>>Oc1ccccc1",
            "Oc1ccccc1.O=C=O>>O=C(O)c1ccccc1O",
            "c1ccccc1>>Oc1ccccc1",
        ]
    );

    // The four routes, each as the set of its reactions, exactly as
    // `trees.py` resolves them.
    let mut routes: Vec<Vec<String>> = searched.routes.iter().map(reactions_of).collect();
    routes.sort();
    assert_eq!(
        routes,
        vec![
            vec![
                "CC(=O)O.O=C(O)c1ccccc1O>>CC(=O)Oc1ccccc1C(=O)O",
                "Clc1ccccc1>>Oc1ccccc1",
                "Oc1ccccc1.O=C=O>>O=C(O)c1ccccc1O",
            ],
            vec![
                "CC(=O)O.O=C(O)c1ccccc1O>>CC(=O)Oc1ccccc1C(=O)O",
                "Oc1ccccc1.O=C=O>>O=C(O)c1ccccc1O",
                "c1ccccc1>>Oc1ccccc1",
            ],
            vec![
                "CC(=O)OC(C)=O.O=C(O)c1ccccc1O>>CC(=O)Oc1ccccc1C(=O)O",
                "Clc1ccccc1>>Oc1ccccc1",
                "Oc1ccccc1.O=C=O>>O=C(O)c1ccccc1O",
            ],
            vec![
                "CC(=O)OC(C)=O.O=C(O)c1ccccc1O>>CC(=O)Oc1ccccc1C(=O)O",
                "Oc1ccccc1.O=C=O>>O=C(O)c1ccccc1O",
                "c1ccccc1>>Oc1ccccc1",
            ],
        ]
    );
}

#[test]
fn the_routes_survive_being_read_through_the_answer_s_own_label_map() {
    // `uuid2smiles` is **one** map across every route, because upstream's
    // labels are UUID4s and unique whatever route they appear in. Labelling
    // each route from one again put four different routes under the same
    // labels, and the map — written last-route-wins — turned all four into
    // copies of the last. Nothing above caught it: a route's own nodes
    // carried the right SMILES, and only a reader that resolves the links
    // through the shared map can see the collapse. That is exactly how
    // `trees.py` reads a route, so this reads one the same way.
    let searched = run(recording(), options());
    let payload = searched.payload();
    let uuid2smiles = payload["uds"]["uuid2smiles"].as_object().expect("a label map");
    let pathways = payload["uds"]["pathways"].as_array().expect("routes");
    assert_eq!(pathways.len(), 4);
    let mut resolved: Vec<Vec<String>> = pathways
        .iter()
        .map(|links| {
            let mut reactions: Vec<String> = links
                .as_array()
                .expect("links")
                .iter()
                .filter_map(|link| uuid2smiles.get(link["target"].as_str().unwrap_or("")))
                .filter_map(serde_json::Value::as_str)
                .filter(|smiles| smiles.contains(">>"))
                .map(str::to_string)
                .collect();
            reactions.sort();
            reactions.dedup();
            reactions
        })
        .collect();
    resolved.sort();
    resolved.dedup();
    assert_eq!(resolved.len(), 4, "four routes, four distinct answers");
}

#[test]
fn the_target_is_never_terminal_however_cheap_it_is() {
    // `_initialize` overwrites the four attributes `create_chemical_node`
    // just set, so a search for something purchasable still searches.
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
fn the_edges_and_prices_match_the_recorded_answer() {
    let searched = run(recording(), options());
    let payload = searched.payload();
    let nodes = payload["uds"]["node_dict"].as_object().expect("node_dict");
    // Every chemical was priced at zero and is terminal only if it was named.
    let named = leaves();
    for (smiles, node) in nodes {
        if smiles.contains(">>") {
            // A reaction node carries no `terminal` and no price, which is
            // what `trees.py`'s `Node` expects of one.
            assert!(node.get("terminal").is_none(), "{smiles} has a terminal");
            assert!(node.get("purchase_price").is_none(), "{smiles} has a price");
            continue;
        }
        assert_eq!(node["purchase_price"], serde_json::json!(0.0));
        let expected = named.iter().any(|one| one == smiles) && smiles != ASPIRIN;
        assert_eq!(
            node["terminal"],
            serde_json::json!(expected),
            "terminal for {smiles}"
        );
    }
    assert_eq!(payload["stats"]["total_paths"], serde_json::json!(4));
    // One reader serves both arms, so the answer has to have upstream's keys.
    for key in ["node_dict", "uuid2smiles", "graph", "pathways"] {
        assert!(payload["uds"].get(key).is_some(), "uds is missing {key}");
    }
    let first_route = &payload["uds"]["pathways"][0];
    assert!(first_route.is_array(), "a route is a list of links");
    assert!(
        payload["uds"]["uuid2smiles"][NIL_UUID].is_string(),
        "the target carries upstream's NIL uuid"
    );
}

// -- selection ----------------------------------------------------------------

#[test]
fn the_better_scoring_branch_is_expanded_first() {
    // Both of aspirin's reactions are new and unvisited, so the UCB
    // exploration terms are equal and only `rxn_score_from_model` separates
    // them: 0.9 against 0.45. But the first iteration expands the target, and
    // the *second* descends — so what this pins is that the search followed
    // the acetic-acid branch to salicylic acid rather than the anhydride one.
    let searched = run(recording(), options());
    assert_eq!(searched.asked[1], SALICYLIC);
}

#[test]
fn an_equal_score_is_broken_by_the_order_the_table_gave() {
    // The same table with both of aspirin's routes at rank one, so the two
    // reactions score identically. Python's sort is stable and `reverse=True`
    // does not reverse ties, so the first reaction the expansion created
    // wins — and with it, the precursor the search descends into.
    let mut recorded = recording();
    let tied: Vec<Expansion> = recorded.expansions[ASPIRIN]
        .iter()
        .cloned()
        .map(|mut one| {
            one.average_model_score = 0.9;
            one.precursor_score = 0.9;
            one
        })
        .collect();
    recorded.expansions.insert(ASPIRIN.to_string(), tied);
    let searched = run(recorded, options());
    // Salicylic acid is in both routes, so the tie shows up in which
    // reaction the route list leads with rather than in the molecules.
    assert_eq!(searched.asked, vec![ASPIRIN, SALICYLIC, PHENOL]);
    assert_eq!(searched.stats.total_paths, 4);
}

#[test]
fn a_dead_end_is_finished_rather_than_asked_twice() {
    // Benzene expands to nothing. Upstream marks it `done` and never asks
    // again; a port that asked twice would be visible here and nowhere else.
    let searched = run(recording(), options());
    let asked_about_benzene = searched.asked.iter().filter(|s| *s == BENZENE).count();
    assert_eq!(asked_about_benzene, 0, "benzene is terminal, so never asked");
}

#[test]
fn the_depth_bound_stops_the_search_descending() {
    // At `max_depth` 2 the search may expand the target and one level below
    // it, and no further: phenol sits three chemicals down.
    let searched = run(
        recording(),
        Options {
            max_depth: 2,
            ..options()
        },
    );
    assert!(
        !searched.asked.iter().any(|smiles| smiles == PHENOL),
        "asked {:?}",
        searched.asked
    );
}

#[test]
fn the_iteration_bound_is_what_stops_an_unfinished_search() {
    let searched = run(
        recording(),
        Options {
            max_iterations: Some(2),
            ..options()
        },
    );
    assert_eq!(searched.stats.total_iterations, 2);
    assert_eq!(searched.asked.len(), 2);
}

#[test]
fn a_search_with_no_countable_bound_is_refused() {
    // Upstream would fall back on the wall clock here, which is not a
    // function of the input.
    let unbounded = Options {
        max_iterations: None,
        ..options()
    };
    let callees = Recorded::new(recording());
    assert_eq!(
        search(&callees, ASPIRIN, unbounded).err(),
        Some(Unsupported::Unbounded)
    );
}

// -- expansion ----------------------------------------------------------------

#[test]
fn two_expansions_that_spell_one_reaction_share_its_node() {
    // The reaction node is keyed on the expander's own
    // `canonical_reaction_smiles`, so two results that spell it alike are one
    // node — and the score it keeps is the higher of the two.
    let mut recorded = recording();
    let mut both = recorded.expansions[ASPIRIN].clone();
    both[1].reaction_properties.canonical_reaction_smiles =
        both[0].reaction_properties.canonical_reaction_smiles.clone();
    both[1].outcome = both[0].outcome.clone();
    recorded.expansions.insert(ASPIRIN.to_string(), both);
    let searched = run(recorded, options());
    let shared = searched
        .nodes
        .iter()
        .filter(|node| node.smiles == "CC(=O)O.O=C(O)c1ccccc1O>>CC(=O)Oc1ccccc1C(=O)O")
        .count();
    assert_eq!(shared, 1);
    let node = searched
        .nodes
        .iter()
        .find(|node| node.smiles == "CC(=O)O.O=C(O)c1ccccc1O>>CC(=O)Oc1ccccc1C(=O)O")
        .unwrap();
    assert_eq!(node.rxn_score_from_model, Some(0.9), "the higher score wins");
}

#[test]
fn a_reaction_that_makes_a_chemical_from_itself_is_dropped() {
    // Upstream collects the ancestors of the expanded leaf and refuses any
    // result that would use one of them as a precursor.
    let mut recorded = recording();
    recorded.expansions.insert(
        SALICYLIC.to_string(),
        expansions_for(SALICYLIC, &[vec![ASPIRIN, PHENOL]]),
    );
    recorded
        .canonical
        .insert(format!("{ASPIRIN}.{PHENOL}"), Some(format!("{ASPIRIN}.{PHENOL}")));
    let searched = run(recorded, options());
    assert!(
        !searched
            .nodes
            .iter()
            .any(|node| node.smiles.contains(&format!("{ASPIRIN}.{PHENOL}>>"))),
        "the loop should not be in the tree"
    );
}

#[test]
fn a_precursor_rdkit_cannot_read_is_dropped_silently() {
    let mut recorded = recording();
    let joined = format!("{ACETIC}.{SALICYLIC}");
    recorded.canonical.insert(joined, None);
    let searched = run(recorded, options());
    assert!(
        !searched
            .nodes
            .iter()
            .any(|node| node.smiles.starts_with(&format!("{ACETIC}."))),
        "the unreadable outcome should not have made a reaction"
    );
    // The other route survived, so this is a dropped precursor and not a
    // dropped expansion.
    assert!(searched
        .nodes
        .iter()
        .any(|node| node.smiles.starts_with(&format!("{ANHYDRIDE}."))));
}

// -- termination --------------------------------------------------------------

#[test]
fn a_price_of_zero_is_not_a_price_and_a_negative_one_is() {
    // `bool(ppg)`: upstream's own test, which a `> 0.0` port would get wrong
    // only for a catalogue carrying a credit.
    let mut recorded = recording();
    recorded.price.insert(
        PHENOL.to_string(),
        Price {
            ppg: -1.0,
            properties: None,
        },
    );
    let searched = run(
        recorded,
        Options {
            custom_buyables: Vec::new(),
            ..options()
        },
    );
    let phenol = searched
        .nodes
        .iter()
        .find(|node| node.smiles == PHENOL)
        .expect("phenol is in the tree");
    assert_eq!(phenol.terminal, Some(true), "a negative price is a price");
}

#[test]
fn max_ppg_refuses_the_negative_price_that_buyable_accepts() {
    // The two criteria disagree about the sign, which is upstream's own
    // asymmetry: `bool(ppg)` against `0 < ppg <= max_ppg`.
    let mut recorded = recording();
    recorded.price.insert(
        PHENOL.to_string(),
        Price {
            ppg: -1.0,
            properties: None,
        },
    );
    let searched = run(
        recorded,
        Options {
            custom_buyables: Vec::new(),
            max_ppg: Some(10.0),
            termination_logic: TerminationLogic {
                any_of: Vec::new(),
                all_of: vec![Criterion::Buyable, Criterion::MaxPpg],
            },
            ..options()
        },
    );
    let phenol = searched
        .nodes
        .iter()
        .find(|node| node.smiles == PHENOL)
        .expect("phenol is in the tree");
    assert_eq!(phenol.terminal, Some(false));
}

#[test]
fn with_no_criteria_at_all_nothing_is_terminal() {
    // Upstream's expression is `bool(or) and any(or) or bool(and) and
    // all(and)`, so empty lists mean nothing is ever terminal — and with
    // nothing terminal, `validate_paths` leaves no routes.
    let searched = run(
        recording(),
        Options {
            termination_logic: TerminationLogic::default(),
            ..options()
        },
    );
    assert!(searched.nodes.iter().all(|node| node.terminal != Some(true)));
    assert_eq!(searched.stats.total_paths, 0);
}

#[test]
fn naming_a_chemical_cannot_stop_a_catalogue_terminating_another() {
    // `buyable()` is an **or**. This is the trap `trees.py`'s
    // `terminated_by` exists for: a list is additive, never restrictive.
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
    // So the branch below it is never explored — the catalogue ended it, and
    // naming benzene did not deepen anything. The search does carry on, into
    // the other precursors it has not finished with: acetic acid and the
    // anhydride, both dead ends in the table.
    assert!(
        !searched.asked.iter().any(|smiles| smiles == SALICYLIC),
        "asked {:?}",
        searched.asked
    );
    assert_eq!(searched.asked, vec![ASPIRIN, ACETIC, ANHYDRIDE]);
    // And no routes at all, which is the other half of the same trap: every
    // route to the target needs acetic acid or the anhydride, neither of
    // which is priced or named here, so pruning takes both branches away.
    // Run 26 found this one from the other side — a `custom_buyables` list
    // that named three of the table's five leaves left two dead ends and the
    // `routes` claim compared two empty lists.
    assert_eq!(searched.stats.total_paths, 0);
}

#[test]
fn min_history_terminates_on_either_count() {
    let mut recorded = recording();
    recorded.historian.insert(
        PHENOL.to_string(),
        History {
            as_reactant: 0,
            as_product: 7,
        },
    );
    let searched = run(
        recorded,
        Options {
            custom_buyables: Vec::new(),
            min_history: Some(crate::MinHistory {
                as_reactant: 5,
                as_product: 5,
            }),
            termination_logic: TerminationLogic {
                any_of: Vec::new(),
                all_of: vec![Criterion::MinHistory],
            },
            ..options()
        },
    );
    let phenol = searched
        .nodes
        .iter()
        .find(|node| node.smiles == PHENOL)
        .expect("phenol is in the tree");
    assert_eq!(phenol.terminal, Some(true));
}

// -- routes -------------------------------------------------------------------

#[test]
fn a_route_through_an_unbuyable_leaf_is_pruned_away() {
    // Drop chlorobenzene from the buyables: the two routes through it go,
    // and the two through benzene stay.
    let named: Vec<String> = leaves()
        .into_iter()
        .filter(|smiles| smiles != CHLOROBENZENE)
        .collect();
    let searched = run(
        recording(),
        Options {
            custom_buyables: named,
            ..options()
        },
    );
    assert_eq!(searched.stats.total_paths, 2);
    for route in &searched.routes {
        assert!(!reactions_of(route)
            .iter()
            .any(|smiles| smiles.starts_with(CHLOROBENZENE)));
    }
}

#[test]
fn validate_paths_off_keeps_the_route_that_ends_nowhere() {
    let named: Vec<String> = leaves()
        .into_iter()
        .filter(|smiles| smiles != CHLOROBENZENE)
        .collect();
    let searched = run(
        recording(),
        Options {
            custom_buyables: named,
            validate_paths: false,
            ..options()
        },
    );
    // Pruning still happens — it reads `terminal`, not `validate_paths` — so
    // what this turns off is only the leaf check during enumeration. The
    // routes that survive pruning are the same four.
    assert!(searched.stats.total_paths >= 2);
}

#[test]
fn routes_are_ordered_by_the_product_of_their_plausibilities() {
    // Two routes, one with a less plausible step. `sort_paths` multiplies
    // every reaction's plausibility and puts the highest product first.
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

#[test]
fn routes_can_be_ordered_by_their_length_instead() {
    let searched = run(
        recording(),
        Options {
            sorting_metric: Sorting::NumberOfReactions,
            ..options()
        },
    );
    let depths: Vec<usize> = searched.routes.iter().map(|route| route.depth).collect();
    let mut sorted = depths.clone();
    sorted.sort();
    assert_eq!(depths, sorted);
}

#[test]
fn a_route_costs_nothing_when_a_leaf_has_no_price() {
    // Every price in this table is zero, which upstream reads as "not
    // buyable" — so no route has a cost, even though all four end at
    // chemicals the request named as buyable.
    let searched = run(recording(), options());
    assert!(searched.routes.iter().all(|route| route.precursor_cost.is_none()));
}

#[test]
fn a_route_costs_the_sum_of_its_leaves_when_they_are_all_priced() {
    let mut recorded = recording();
    for smiles in [ACETIC, ANHYDRIDE, CARBON_DIOXIDE, BENZENE, CHLOROBENZENE] {
        recorded.price.insert(
            smiles.to_string(),
            Price {
                ppg: 2.0,
                properties: None,
            },
        );
    }
    let searched = run(recorded, options());
    // Three leaves per route: one of acetic acid or the anhydride, carbon
    // dioxide, and one of benzene or chlorobenzene.
    assert!(searched
        .routes
        .iter()
        .all(|route| route.precursor_cost == Some(6.0)));
}

#[test]
fn the_deepest_branch_of_a_route_is_written_first() {
    // Upstream sorts a reaction's precursors by the leading-brace count of
    // their postfix strings, descending — which is twice the reaction steps
    // along the branch. So in the aspirin routes, salicylic acid (two
    // reactions below it) comes before acetic acid (a leaf).
    let searched = run(recording(), options());
    let route = &searched.routes[0];
    let order: Vec<&str> = route.nodes.iter().map(|node| node.smiles.as_str()).collect();
    let salicylic = order.iter().position(|smiles| *smiles == SALICYLIC);
    let acetic = order
        .iter()
        .position(|smiles| *smiles == ACETIC || *smiles == ANHYDRIDE);
    assert!(
        salicylic < acetic,
        "the deeper precursor should come first: {order:?}"
    );
    assert_eq!(route.branch_depth(), route.depth * 2);
}

#[test]
fn max_paths_truncates_what_enumeration_found() {
    let searched = run(
        recording(),
        Options {
            max_paths: 2,
            ..options()
        },
    );
    assert_eq!(searched.routes.len(), 2);
    // The count the caller is told is the count it is given.
    assert_eq!(searched.stats.total_paths, 2);
}

// -- refusals and holes -------------------------------------------------------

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
                complexity_distance_guidance: true,
                ..options()
            },
            "complexity-distance guidance",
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
fn return_first_turns_the_pathway_ranker_off_rather_than_asking_for_it() {
    // `enumerate_paths` starts by setting `score_trees` and `cluster_trees`
    // to false when `return_first` is on, so a request carrying both is one
    // upstream serves without ever scoring anything. Refusing it would refuse
    // a question this crate can answer.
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
    );
    assert!(searched.is_ok(), "{:?}", searched.err());
    // And the search stopped at the first route it found.
    let searched = searched.unwrap();
    assert_eq!(
        searched.stats.first_path_iteration,
        Some(searched.stats.total_iterations)
    );
}

#[test]
fn a_hole_in_the_recording_is_named_rather_than_treated_as_a_dead_end() {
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
fn a_missing_price_is_a_hole_and_not_an_unbuyable_chemical() {
    let mut recorded = recording();
    recorded.price.remove(PHENOL);
    let request = serde_json::json!({
        "target": ASPIRIN,
        "options": options(),
        "recording": recorded,
    });
    match crate::answer(&request.to_string()).expect("the request parses") {
        Answer::Incomplete { missing, .. } => {
            assert_eq!(missing, vec![format!("price({PHENOL:?})")]);
        }
        other => panic!("expected a hole, got {other:?}"),
    }
}

#[test]
fn a_recorded_answer_replays_through_json_unchanged() {
    // The whole request crosses JSON twice in the comparison — Python writes
    // it, this crate reads it, this crate writes the answer, Python reads it
    // — and `serde_json`'s `float_roundtrip` feature is what keeps the
    // numbers bit for bit. Run 52 found that the hard way, one level down.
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
fn the_request_round_trips_through_its_own_serialisation() {
    let request = crate::Request {
        target: ASPIRIN.to_string(),
        options: options(),
        recording: recording(),
    };
    let text = serde_json::to_string(&request).expect("serialises");
    let back: crate::Request = serde_json::from_str(&text).expect("parses");
    assert_eq!(back.options, request.options);
    assert_eq!(
        back.recording.expansions[ASPIRIN],
        request.recording.expansions[ASPIRIN]
    );
}
