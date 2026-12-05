//! Turning the explored graph into routes: upstream's `utils.py`.
//!
//! Three steps, and each one can lose a route that the search found:
//!
//! 1. [`prune`] throws away every branch that ends somewhere you cannot buy,
//!    iteratively, because removing a dead leaf can orphan the reaction above
//!    it and so create another dead leaf.
//! 2. [`routes_from`] enumerates what is left as a route per combination of
//!    precursor sub-routes — a cartesian product, capped.
//! 3. [`sort_routes`] orders them, and `max_paths` then truncates.
//!
//! # The postfix strings, and why this does not build them
//!
//! Upstream enumerates routes as **strings**: a chemical's sub-route is
//! `"{{" + combo + "}" + rxn_uuid + "}" + chem_uuid`, and the combination of
//! several precursors is sorted by
//!
//! ```python
//! key=lambda x: len(x) - len(x.lstrip('{')), reverse=True
//! ```
//!
//! — the number of leading `{` characters, descending — before being joined
//! with commas and parsed back into a graph by `postfix_recurse`. The strings
//! are an encoding, not a decision, with one exception: that sort key, which
//! decides the order of a route's branches and therefore which route a
//! `max_trees` cut keeps.
//!
//! This crate builds the graph directly and computes the same key. They are
//! equal, provably: a leaf's string has no leading brace, and a non-leaf's is
//! `{{…}` twice-nested over its own sorted combination, so
//!
//! ```text
//! braces(leaf)     = 0
//! braces(non-leaf) = 2 + braces(first element of its sorted combo)
//!                  = 2 + max over the combo's elements
//! ```
//!
//! which is `2 ×` the number of reaction steps along the route's deepest
//! branch. [`Route::branch_depth`] computes that, and `tests.rs` pins the
//! identity against the brace counting itself.

use std::collections::HashMap;

use serde::Serialize;

use crate::tree::{Kind, Tree};
use crate::Unsupported;

/// How routes are ordered once they have been enumerated.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Sorting {
    /// The product of every reaction's plausibility, highest first.
    Plausibility,
    /// Fewest leaves first.
    NumberOfStartingMaterials,
    /// Shallowest first, by the longest branch's reaction count.
    NumberOfReactions,
}

/// The knobs path enumeration reads. Both searches carry the same ones,
/// because `nx_graph_to_paths` is the same function in both repos.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Enumeration {
    /// Counted in **chemicals**, not reactions.
    pub max_depth: usize,
    /// Caps the cartesian product of a reaction's precursor sub-routes.
    pub max_trees: Option<usize>,
    /// Truncates the sorted routes.
    pub max_paths: usize,
    pub sorting_metric: Sorting,
    /// Require every leaf of a route to be terminal.
    pub validate_paths: bool,
}

/// Upstream's root label for a route, which is how a reader finds the target
/// among a route's nodes.
pub const NIL_UUID: &str = "00000000-0000-0000-0000-000000000000";

/// How many times `prune` will go round before giving up. Upstream's own
/// bound, and it is a bound rather than a fixpoint: a graph that still has
/// non-terminal leaves after a hundred passes keeps them.
pub const MAX_PRUNES: usize = 100;

/// An edge, as upstream's node-link JSON spells one.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct Link {
    pub source: String,
    pub target: String,
}

/// One enumerated route: a tree of labelled nodes, with the two graph
/// attributes upstream attaches to it.
#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Route {
    /// Label to SMILES, for every node of this route. The labels are opaque:
    /// upstream uses a fresh UUID4 per node per run, so no reader can compare
    /// them between arms and `trees.py` resolves them away before claiming
    /// anything.
    ///
    /// **A deliberate divergence.** This crate labels them `NIL_UUID` for the
    /// target and `n1`, `n2`, … for the rest, in creation order. A UUID4
    /// would need a random source — which in a browser means reaching outside
    /// the module for no gain, since the labels are resolved away.
    pub nodes: Vec<RouteNode>,
    pub links: Vec<Link>,
    /// Reaction steps along the longest branch: upstream's `graph["depth"]`.
    pub depth: usize,
    /// Sum of the leaves' prices, or `None` if any leaf has none. Upstream's
    /// `precursor_cost`, and its `0` test is why: a price of zero is not a
    /// price, so a route through an unpriced leaf has no cost rather than a
    /// cheaper one.
    pub precursor_cost: Option<f64>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct RouteNode {
    pub id: String,
    pub smiles: String,
}

impl Route {
    /// Twice the reaction steps along the deepest branch: upstream's leading
    /// brace count. See the module docs.
    pub fn branch_depth(&self) -> usize {
        self.depth * 2
    }
}

/// What enumeration produced.
pub struct Enumerated {
    pub routes: Vec<Route>,
}

/// One route under construction: a chemical, the reaction chosen under it,
/// and that reaction's precursor sub-routes.
#[derive(Clone, Debug)]
struct Branch {
    smiles: String,
    /// `None` for a leaf of the route.
    step: Option<Step>,
}

#[derive(Clone, Debug)]
struct Step {
    smiles: String,
    precursors: Vec<Branch>,
}

impl Branch {
    /// Reaction steps along this branch's deepest path, which is upstream's
    /// brace count halved.
    fn height(&self) -> usize {
        match &self.step {
            None => 0,
            Some(step) => {
                1 + step
                    .precursors
                    .iter()
                    .map(Branch::height)
                    .max()
                    .unwrap_or(0)
            }
        }
    }

    fn leaves(&self, out: &mut Vec<String>) {
        match &self.step {
            None => out.push(self.smiles.clone()),
            Some(step) => {
                for precursor in &step.precursors {
                    precursor.leaves(out);
                }
            }
        }
    }

    fn reactions(&self, out: &mut Vec<String>) {
        if let Some(step) = &self.step {
            out.push(step.smiles.clone());
            for precursor in &step.precursors {
                precursor.reactions(out);
            }
        }
    }
}

/// `nx_graph_to_paths`, then `nx_paths_to_json`: prune, enumerate, sort, cut.
pub fn enumerate(tree: &Tree, root: &str, options: &Enumeration) -> Result<Enumerated, Unsupported> {
    let pruned = prune(tree, root)?;
    if !pruned.contains(root) {
        // Pruning removed the target itself, which happens when nothing it
        // leads to is purchasable. Upstream's `get_paths` would then raise on
        // the missing node; there are no routes either way.
        return Ok(Enumerated { routes: Vec::new() });
    }
    let branches = routes_from(&pruned, root, options);
    // One counter across every route, because `uuid2smiles` in the answer is
    // one map across every route: upstream's labels are UUID4s and so unique
    // whatever route they are in. A counter that restarted per route would
    // make the answer's routes overwrite each other in that map, and the
    // crate's own tests would not see it — they read a route's nodes
    // directly. `nix/mcts/check.mjs` reads them the way `trees.py` does, and
    // that is how this was found.
    let mut next_label = 1usize;
    let mut routes: Vec<Route> = branches
        .iter()
        .map(|branch| label(&pruned, branch, &mut next_label))
        .collect();
    sort_routes(&mut routes, options.sorting_metric, &branches, &pruned);
    if routes.len() > options.max_paths {
        routes.truncate(options.max_paths);
    }
    Ok(Enumerated { routes })
}

/// `utils.prune`: drop every branch that does not end somewhere terminal.
///
/// Upstream removes the target's own parent reactions first — a route cannot
/// consume what it is making — and then removes non-terminal leaves and the
/// reactions above them until the node count stops falling or a hundred
/// passes have gone by.
///
/// The `KeyError` this can raise is reproduced as
/// [`Unsupported::ReactionWithoutPrecursors`]: upstream's leaf test reads
/// `nodes[v]["terminal"]` for **every** node with no successors, and a
/// reaction node has no such attribute. It cannot happen on a tree this crate
/// grew, since a reaction is only ever created together with its precursors,
/// and it is reported rather than papered over so that a recording which
/// somehow contains one is refused instead of quietly compared.
pub fn prune(tree: &Tree, root: &str) -> Result<Tree, Unsupported> {
    let mut pruned = tree.clone();
    for parent in tree.predecessors(root).to_vec() {
        pruned.remove_node(&parent);
    }

    let mut count = pruned.len();
    for _ in 0..MAX_PRUNES {
        let mut doomed: Vec<String> = Vec::new();
        for (key, node) in pruned.nodes() {
            if pruned.out_degree(key) != 0 || key == root {
                continue;
            }
            match node.terminal {
                Some(false) => doomed.push(key.clone()),
                Some(true) => {}
                None => return Err(Unsupported::ReactionWithoutPrecursors(key.clone())),
            }
        }
        for leaf in doomed {
            for parent in pruned.predecessors(&leaf).to_vec() {
                pruned.remove_node(&parent);
            }
            pruned.remove_node(&leaf);
        }
        if pruned.len() == count {
            break;
        }
        count = pruned.len();
    }

    // Pruning can leave islands: nodes that were only reachable through
    // something removed. Upstream keeps the component holding the root.
    let keep = pruned.weakly_connected_to(root);
    if keep.len() != pruned.len() {
        for key in pruned.keys().to_vec() {
            if !keep.contains(&key) {
                pruned.remove_node(&key);
            }
        }
    }
    Ok(pruned)
}

/// `get_paths`'s `get_chem_paths`: every route with `node` as its root.
///
/// `above` is the chemicals between the target and this one, which is both the
/// depth bound and the cycle check.
fn routes_from(tree: &Tree, node: &str, options: &Enumeration) -> Vec<Branch> {
    chem_routes(tree, node, &[], options)
}

fn chem_routes(tree: &Tree, node: &str, above: &[String], options: &Enumeration) -> Vec<Branch> {
    let out_degree = tree.out_degree(node);
    if out_degree == 0 || above.len() >= options.max_depth {
        // A leaf of the route: kept only if the search called it terminal, or
        // if the caller does not want routes validated.
        let terminal = tree.get(node).and_then(|n| n.terminal).unwrap_or(false);
        return if terminal || !options.validate_paths {
            vec![Branch {
                smiles: node.to_string(),
                step: None,
            }]
        } else {
            Vec::new()
        };
    }

    let mut deeper = above.to_vec();
    deeper.push(node.to_string());

    let mut out: Vec<Branch> = Vec::new();
    // Upstream counts sub-routes across *all* of this chemical's reactions and
    // stops at `max_trees` — and, by the way its `for … else: continue / break`
    // is written, stops considering further reactions too.
    let mut produced = 0usize;
    for rxn in tree.successors(node) {
        let mut cut = false;
        for step in rxn_steps(tree, rxn, &deeper, options) {
            if matches!(options.max_trees, Some(limit) if produced >= limit) {
                cut = true;
                break;
            }
            produced += 1;
            out.push(Branch {
                smiles: node.to_string(),
                step: Some(step),
            });
        }
        if cut {
            break;
        }
    }
    out
}

/// `get_paths`'s `get_rxn_paths`: every combination of the precursors'
/// sub-routes, in `itertools.product` order and capped at `max_trees`.
fn rxn_steps(tree: &Tree, rxn: &str, above: &[String], options: &Enumeration) -> Vec<Step> {
    let precursors = tree.successors(rxn).to_vec();
    if precursors.iter().any(|c| above.iter().any(|up| up == c)) {
        // Taking this reaction would use a chemical to make itself.
        return Vec::new();
    }
    let per_precursor: Vec<Vec<Branch>> = precursors
        .iter()
        .map(|c| chem_routes(tree, c, above, options))
        .collect();
    let mut out: Vec<Step> = Vec::new();
    for combo in product(&per_precursor, options.max_trees) {
        // Upstream sorts the combination by its leading brace count,
        // descending and stably: the deepest branch of a route is written
        // first. See the module docs for why this is the same key.
        let mut sorted = combo;
        sorted.sort_by(|a, b| b.height().cmp(&a.height()));
        out.push(Step {
            smiles: rxn.to_string(),
            precursors: sorted,
        });
    }
    out
}

/// `itertools.product`, cut at `limit`: the rightmost input varies fastest,
/// and any empty input means no combinations at all.
///
/// **The cut is made while counting, not after.** Upstream's product is a
/// generator and `get_rxn_paths` breaks out of it at `max_trees`, so it never
/// holds more than that many combinations. An earlier version of this built
/// the whole product and then truncated — the same answer, and 500³ cloned
/// sub-routes for a reaction with three precursors that each have 500. That
/// is a search upstream answers in seconds and this crate could not answer at
/// all: killed natively, a bare `unreachable` trap in a tab. Found by
/// `askcos_verify.fuzz` on generated table 8, which the hand-written table is
/// far too small to reach.
fn product(inputs: &[Vec<Branch>], limit: Option<usize>) -> Vec<Vec<Branch>> {
    if inputs.iter().any(Vec::is_empty) {
        return Vec::new();
    }
    let mut out: Vec<Vec<Branch>> = Vec::new();
    // An odometer over the inputs: `at[i]` is the choice taken from input `i`.
    let mut at = vec![0usize; inputs.len()];
    loop {
        if matches!(limit, Some(limit) if out.len() >= limit) {
            return out;
        }
        out.push(
            inputs
                .iter()
                .zip(&at)
                .map(|(choices, &i)| choices[i].clone())
                .collect(),
        );
        // Advance the rightmost wheel that has somewhere to go, and reset
        // every wheel to its right. No wheel left to advance: done — which is
        // also where a product of no inputs ends, after its one empty
        // combination.
        let mut wheel = inputs.len();
        loop {
            if wheel == 0 {
                return out;
            }
            wheel -= 1;
            at[wheel] += 1;
            if at[wheel] < inputs[wheel].len() {
                break;
            }
            at[wheel] = 0;
        }
    }
}

/// Label a route's nodes and read off its two graph attributes.
///
/// The labels are assigned depth-first in the order `postfix_recurse` adds
/// nodes, so a route's `links` come out in the same order upstream's do.
fn label(tree: &Tree, branch: &Branch, next: &mut usize) -> Route {
    let mut nodes = Vec::new();
    let mut links = Vec::new();
    // Upstream labels the root of *every* route with the NIL uuid, which is
    // how a reader finds the target among a route's nodes.
    let root = NIL_UUID.to_string();
    walk(branch, root, next, &mut nodes, &mut links);

    let mut leaves = Vec::new();
    branch.leaves(&mut leaves);
    let prices: Vec<f64> = leaves
        .iter()
        .map(|smiles| {
            tree.get(smiles)
                .and_then(|node| node.purchase_price)
                .unwrap_or(0.0)
        })
        .collect();
    let precursor_cost = if prices.iter().any(|price| *price == 0.0) {
        None
    } else {
        Some(prices.iter().sum())
    };

    Route {
        nodes,
        links,
        depth: branch.height(),
        precursor_cost,
    }
}

fn walk(
    branch: &Branch,
    id: String,
    next: &mut usize,
    nodes: &mut Vec<RouteNode>,
    links: &mut Vec<Link>,
) {
    nodes.push(RouteNode {
        id: id.clone(),
        smiles: branch.smiles.clone(),
    });
    if let Some(step) = &branch.step {
        let rxn_id = format!("n{next}");
        *next += 1;
        nodes.push(RouteNode {
            id: rxn_id.clone(),
            smiles: step.smiles.clone(),
        });
        for precursor in &step.precursors {
            let child_id = format!("n{next}");
            *next += 1;
            // Upstream's `postfix_recurse` adds a node's own edge *after* it
            // has recursed, so the deepest edges are inserted first and the
            // target's edge last. Nothing reads the order; matching it keeps
            // the two answers comparable field for field.
            walk(precursor, child_id.clone(), next, nodes, links);
            links.push(Link {
                source: rxn_id.clone(),
                target: child_id,
            });
        }
        links.push(Link {
            source: id,
            target: rxn_id,
        });
    }
}

/// `sort_paths`: order the routes by the metric asked for.
///
/// Every one of these is a **stable** sort over the order enumeration
/// produced, which is what decides ties — and ties are the common case for
/// `number_of_reactions` and `number_of_starting_materials`, where the key is
/// a small integer.
fn sort_routes(routes: &mut [Route], metric: Sorting, branches: &[Branch], tree: &Tree) {
    match metric {
        Sorting::Plausibility => {
            // `np.prod` of the route's reaction plausibilities, highest
            // first. An empty product is 1.0, so a route with no reactions —
            // a target that is itself purchasable — sorts above everything.
            let keys: Vec<f64> = branches
                .iter()
                .map(|branch| {
                    let mut reactions = Vec::new();
                    branch.reactions(&mut reactions);
                    reactions
                        .iter()
                        .map(|smiles| {
                            tree.get(smiles)
                                .and_then(|node| node.plausibility)
                                .unwrap_or(f64::NAN)
                        })
                        .product()
                })
                .collect();
            sort_by_key(routes, &keys, true);
        }
        Sorting::NumberOfStartingMaterials => {
            let keys: Vec<f64> = branches
                .iter()
                .map(|branch| {
                    let mut leaves = Vec::new();
                    branch.leaves(&mut leaves);
                    leaves.len() as f64
                })
                .collect();
            sort_by_key(routes, &keys, false);
        }
        Sorting::NumberOfReactions => {
            let keys: Vec<f64> = routes.iter().map(|route| route.depth as f64).collect();
            sort_by_key(routes, &keys, false);
        }
    }
}

/// Stable sort of `routes` by a parallel key vector.
fn sort_by_key(routes: &mut [Route], keys: &[f64], descending: bool) {
    let mut order: Vec<usize> = (0..routes.len()).collect();
    order.sort_by(|a, b| {
        let (left, right) = (keys[*a], keys[*b]);
        let ordering = left.partial_cmp(&right).unwrap_or(std::cmp::Ordering::Equal);
        if descending {
            ordering.reverse()
        } else {
            ordering
        }
    });
    let reordered: Vec<Route> = order.iter().map(|at| routes[*at].clone()).collect();
    routes.clone_from_slice(&reordered);
}

/// The node attributes upstream's answer carries, by SMILES: its `node_dict`.
///
/// `get_graph_from_tree` deletes every attribute outside `PATH_KEY_DICT`
/// before serialising, which is why the search's own bookkeeping — the visit
/// counts, the estimated values, `expanded` and `done` — is absent here and
/// why `trees.py`'s `Node` has the fields it has.
pub fn node_dict(tree: &Tree) -> HashMap<String, serde_json::Value> {
    let mut out = HashMap::new();
    for (key, node) in tree.nodes() {
        let mut value = serde_json::to_value(node).unwrap_or(serde_json::Value::Null);
        if let serde_json::Value::Object(fields) = &mut value {
            // `node_link_data` labels each node with its own key. Upstream's
            // answer is built from the *collapsed* graph, so that key is the
            // SMILES in both searches.
            fields.insert("id".to_string(), serde_json::Value::String(key.clone()));
            if node.kind == Kind::Reaction {
                // Upstream's reaction nodes carry no `terminal`; serialising
                // one would answer a question upstream leaves open.
                fields.remove("terminal");
            }
        }
        out.insert(key.clone(), value);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::{product, Branch};

    fn leaves(prefix: &str, count: usize) -> Vec<Branch> {
        (0..count)
            .map(|i| Branch {
                smiles: format!("{prefix}{i}"),
                step: None,
            })
            .collect()
    }

    fn spelled(combos: &[Vec<Branch>]) -> Vec<String> {
        combos
            .iter()
            .map(|combo| combo.iter().map(|b| b.smiles.as_str()).collect::<Vec<_>>().join(","))
            .collect()
    }

    /// `itertools.product("ab", "xyz")`: the rightmost input varies fastest.
    #[test]
    fn the_product_is_in_itertools_order() {
        let got = product(&[leaves("a", 2), leaves("x", 3)], None);
        assert_eq!(spelled(&got), ["a0,x0", "a0,x1", "a0,x2", "a1,x0", "a1,x1", "a1,x2"]);
    }

    #[test]
    fn the_cut_keeps_the_first_combinations_in_that_order() {
        let got = product(&[leaves("a", 2), leaves("x", 3)], Some(4));
        assert_eq!(spelled(&got), ["a0,x0", "a0,x1", "a0,x2", "a1,x0"]);
    }

    #[test]
    fn an_empty_input_means_no_combinations_and_no_inputs_means_one() {
        assert!(product(&[leaves("a", 2), Vec::new()], None).is_empty());
        let none = product(&[], None);
        assert!(none.len() == 1 && none[0].is_empty());
        assert!(product(&[], Some(0)).is_empty());
    }

    /// Three precursors with 500 sub-routes each is 125 million combinations,
    /// of which upstream's generator makes 500 before `get_rxn_paths` breaks.
    /// Building them all first is what could not be done; see `product`.
    #[test]
    fn a_cut_product_is_never_built_whole() {
        let wide = [leaves("a", 500), leaves("b", 500), leaves("c", 500)];
        let got = product(&wide, Some(500));
        assert_eq!(got.len(), 500);
        assert_eq!(spelled(&got[499..]), ["a0,b0,c499"]);
    }
}
