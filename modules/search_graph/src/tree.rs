//! The graph, with networkx's iteration order kept.
//!
//! Upstream's search is a `networkx.DiGraph` and reads it in three ways that
//! depend on the order its neighbours come back in:
//!
//! - `ucb` iterates `successors(node)` and then `sort`s the options it built.
//!   Python's sort is **stable**, so two reactions with equal UCB scores are
//!   returned in the order they were added to the graph, and the search
//!   descends into the first.
//! - `min(..., key=visit_count, default=None)` returns the **first** minimal
//!   element in iteration order, so a tie between two precursors with the same
//!   visit count is decided the same way.
//! - `_get_ancestors` and `_update_value` take `next(predecessors(...))`: the
//!   first parent, again by insertion.
//!
//! None of that is documented upstream; all of it is observable in the tree a
//! search produces. A `HashMap` of neighbours would reproduce the arithmetic
//! and still explore a different graph, which is the one difference this
//! comparison cannot afford to introduce on its own. So adjacency is a `Vec`
//! per node, in insertion order, and `add_edge` is idempotent the way
//! networkx's is.
//!
//! # Keys are not SMILES
//!
//! MCTS keys a node on the chemical's SMILES, so a chemical reached twice is
//! one node. Retro\* keys it on the SMILES with a `_1`, `_2` … suffix per
//! repeat, so the same chemical is several nodes — and [`Tree::collapse`]
//! merges them back before routes are read off, which is upstream's
//! `collapse_tree`. So every method here takes a **key**, and `Node::smiles`
//! is the chemistry; in MCTS's graphs the two are equal.

use std::collections::HashMap;

use serde::Serialize;

/// Which kind of node, under upstream's own `type` attribute.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Kind {
    Chemical,
    Reaction,
}

/// What a chemical node's history lookup answered.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, serde::Deserialize)]
pub struct History {
    pub as_reactant: i64,
    pub as_product: i64,
}

/// One node of the search's graph: a chemical or a reaction.
///
/// Upstream keeps both in one `DiGraph` with different attribute sets, and the
/// attributes a reaction has are not the ones a chemical has. Modelling that
/// as one struct with `Option`s rather than an enum is deliberate: the
/// serialised answer is a flat dict per node, upstream's own path enumeration
/// reads `nodes[v]["terminal"]` without checking the type (see
/// [`crate::paths::prune`]), and a port that could not reproduce that would be
/// unable to reproduce the failure it causes.
#[derive(Clone, Debug, Serialize)]
pub struct Node {
    pub smiles: String,
    #[serde(rename = "type")]
    pub kind: Kind,

    // -- chemical ------------------------------------------------------------
    #[serde(skip_serializing_if = "Option::is_none")]
    pub as_reactant: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub as_product: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub purchase_price: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub terminal: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub properties: Option<serde_json::Value>,
    #[serde(skip)]
    pub est_value_sum: f64,
    #[serde(skip)]
    pub est_value_cnt: f64,
    #[serde(skip)]
    pub expanded: bool,
    /// Upstream's `min_depth`, written in three places and read by nothing but
    /// its own `min`. Kept because it is cheap and because a reader comparing
    /// the two implementations line by line should not have to wonder whether
    /// it was forgotten; `f64` because upstream initialises it to
    /// `float("inf")`.
    #[serde(skip)]
    pub min_depth: f64,

    // -- reaction ------------------------------------------------------------
    #[serde(skip_serializing_if = "Option::is_none")]
    pub plausibility: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub rxn_score_from_model: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub precursor_smiles: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub precursor_rank: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub precursor_score: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub model_metadata: Option<serde_json::Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub precursor_properties: Option<serde_json::Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reaction_properties: Option<serde_json::Value>,

    // -- Retro*'s bookkeeping ------------------------------------------------
    // None of it is serialised, which is the property that matters: upstream's
    // `get_graph_from_tree` strips every attribute outside `PATH_KEY_DICT`, so
    // the two searches' answers have the *same* shape even though their
    // internals do not overlap at all. MCTS uses the visit counts and
    // estimated values above; Retro* uses these.
    /// `Vm`: the value function's estimate for this chemical, zero when it is
    /// terminal. Upstream's default value function is `number_of_rings`.
    #[serde(skip)]
    pub vm: f64,
    /// `Vt(m|T)` / `Vt(R|T)`: the cost of the best route through this node,
    /// `None` until it is set. Reaction nodes get one as soon as they are
    /// created; chemical nodes never do, and nothing reads theirs.
    #[serde(skip)]
    pub vt: Option<f64>,
    /// `rn`: the reaction number. A chemical's starts at `Vm`, a reaction's at
    /// `None` and is set immediately after creation.
    #[serde(skip)]
    pub rn: Option<f64>,

    // -- both ----------------------------------------------------------------
    #[serde(skip)]
    pub est_value: f64,
    #[serde(skip)]
    pub solved: bool,
    #[serde(skip)]
    pub done: bool,
    #[serde(skip)]
    pub visit_count: f64,
}

impl Node {
    fn blank(smiles: String, kind: Kind) -> Self {
        Self {
            smiles,
            kind,
            as_reactant: None,
            as_product: None,
            purchase_price: None,
            terminal: None,
            properties: None,
            est_value_sum: 0.0,
            est_value_cnt: 0.0,
            expanded: false,
            min_depth: f64::INFINITY,
            plausibility: None,
            rxn_score_from_model: None,
            precursor_smiles: None,
            precursor_rank: None,
            precursor_score: None,
            model_metadata: None,
            precursor_properties: None,
            reaction_properties: None,
            vm: 0.0,
            vt: None,
            rn: None,
            est_value: 0.0,
            solved: false,
            done: false,
            visit_count: 1.0,
        }
    }

    /// A chemical node, as `create_chemical_node` builds one.
    pub fn chemical(
        smiles: String,
        history: History,
        purchase_price: f64,
        properties: serde_json::Value,
        terminal: bool,
    ) -> Self {
        let est_value_sum = if terminal { 1.0 } else { 0.0 };
        Self {
            as_reactant: Some(history.as_reactant),
            as_product: Some(history.as_product),
            purchase_price: Some(purchase_price),
            terminal: Some(terminal),
            properties: Some(properties),
            est_value_sum,
            est_value_cnt: 1.0,
            // `est_value_sum / est_value_cnt`, which upstream writes out.
            est_value: est_value_sum,
            // Upstream sets `solved` and `done` to `terminal` at creation: a
            // purchasable chemical is a finished subtree, not a lead.
            solved: terminal,
            done: terminal,
            ..Self::blank(smiles, Kind::Chemical)
        }
    }

    /// A reaction node, as `create_reaction_node` builds one.
    ///
    /// None of the chemical attributes are set, because upstream does not set
    /// them: a reaction node has no price, no history and no `terminal`, which
    /// is what makes `prune`'s `nodes[v]["terminal"]` a `KeyError` waiting for
    /// a reaction with no precursors.
    pub fn reaction(
        smiles: String,
        precursor_smiles: String,
        rxn_score_from_model: f64,
        plausibility: f64,
        precursor_rank: i64,
        precursor_score: f64,
        model_metadata: serde_json::Value,
        precursor_properties: serde_json::Value,
        reaction_properties: serde_json::Value,
    ) -> Self {
        Self {
            plausibility: Some(plausibility),
            rxn_score_from_model: Some(rxn_score_from_model),
            precursor_smiles: Some(precursor_smiles),
            precursor_rank: Some(precursor_rank),
            precursor_score: Some(precursor_score),
            model_metadata: Some(model_metadata),
            precursor_properties: Some(precursor_properties),
            reaction_properties: Some(reaction_properties),
            ..Self::blank(smiles, Kind::Reaction)
        }
    }

    pub fn is_chemical(&self) -> bool {
        self.kind == Kind::Chemical
    }
}

/// A directed graph with insertion-ordered adjacency. See the module docs.
#[derive(Clone, Debug, Default)]
pub struct Tree {
    nodes: HashMap<String, Node>,
    /// Insertion order of the nodes themselves, for the serialised answer.
    order: Vec<String>,
    succ: HashMap<String, Vec<String>>,
    pred: HashMap<String, Vec<String>>,
}

impl Tree {
    pub fn new() -> Self {
        Self::default()
    }

    /// Add a node under `key`. A second call for the same key updates the
    /// node's attributes and leaves its position, which is what
    /// `networkx.DiGraph.add_node` does.
    pub fn add_node(&mut self, key: &str, node: Node) {
        if self.nodes.insert(key.to_string(), node).is_none() {
            self.order.push(key.to_string());
            self.succ.entry(key.to_string()).or_default();
            self.pred.entry(key.to_string()).or_default();
        }
    }

    /// The key a new occurrence of `smiles` gets: `smiles`, then `smiles_1`,
    /// `smiles_2` … — upstream's own loop, verbatim, because the suffix
    /// reaches the answer through `collapse_tree`'s `split("_")` and a
    /// different spelling would collapse differently.
    pub fn next_key(&self, smiles: &str) -> String {
        let mut indexed = smiles.to_string();
        let mut i = 0usize;
        while self.nodes.contains_key(&indexed) {
            i += 1;
            indexed = format!("{smiles}_{i}");
        }
        indexed
    }

    pub fn contains(&self, smiles: &str) -> bool {
        self.nodes.contains_key(smiles)
    }

    pub fn get(&self, smiles: &str) -> Option<&Node> {
        self.nodes.get(smiles)
    }

    /// The node, assuming the caller put it there. Panics otherwise, which
    /// mirrors upstream: `self.tree.nodes[smiles]` on an absent key raises.
    pub fn node(&self, smiles: &str) -> &Node {
        self.nodes
            .get(smiles)
            .unwrap_or_else(|| panic!("no node {smiles:?} in the tree"))
    }

    pub fn node_mut(&mut self, smiles: &str) -> &mut Node {
        self.nodes
            .get_mut(smiles)
            .unwrap_or_else(|| panic!("no node {smiles:?} in the tree"))
    }

    /// Nodes in the order they were added, with their keys.
    pub fn nodes(&self) -> impl Iterator<Item = (&String, &Node)> {
        self.order.iter().map(|key| (key, &self.nodes[key]))
    }

    /// The keys, in the order they were added.
    pub fn keys(&self) -> &[String] {
        &self.order
    }

    /// Idempotent, like `networkx.DiGraph.add_edge`: a second call changes
    /// nothing, and in particular does not add a parallel edge.
    pub fn add_edge(&mut self, from: &str, to: &str) {
        let outgoing = self.succ.entry(from.to_string()).or_default();
        if !outgoing.iter().any(|s| s == to) {
            outgoing.push(to.to_string());
        }
        let incoming = self.pred.entry(to.to_string()).or_default();
        if !incoming.iter().any(|s| s == from) {
            incoming.push(from.to_string());
        }
    }

    pub fn successors(&self, smiles: &str) -> &[String] {
        self.succ.get(smiles).map(Vec::as_slice).unwrap_or(&[])
    }

    pub fn predecessors(&self, smiles: &str) -> &[String] {
        self.pred.get(smiles).map(Vec::as_slice).unwrap_or(&[])
    }

    pub fn out_degree(&self, smiles: &str) -> usize {
        self.successors(smiles).len()
    }

    /// Every edge, in insertion order of the source and then of the target.
    pub fn edges(&self) -> Vec<(String, String)> {
        let mut out = Vec::new();
        for source in &self.order {
            for target in self.successors(source) {
                out.push((source.clone(), target.clone()));
            }
        }
        out
    }

    /// Remove a node and every edge touching it.
    pub fn remove_node(&mut self, smiles: &str) {
        if self.nodes.remove(smiles).is_none() {
            return;
        }
        self.order.retain(|s| s != smiles);
        for target in self.succ.remove(smiles).unwrap_or_default() {
            if let Some(incoming) = self.pred.get_mut(&target) {
                incoming.retain(|s| s != smiles);
            }
        }
        for source in self.pred.remove(smiles).unwrap_or_default() {
            if let Some(outgoing) = self.succ.get_mut(&source) {
                outgoing.retain(|s| s != smiles);
            }
        }
    }

    pub fn len(&self) -> usize {
        self.nodes.len()
    }

    pub fn is_empty(&self) -> bool {
        self.nodes.is_empty()
    }

    /// Hops from `from` to `to` along the edges, or `None` if unreachable:
    /// `networkx.shortest_path_length` on an unweighted graph.
    ///
    /// Searched **backwards**, from `to` up its predecessors. The length of a
    /// shortest path does not depend on which end the search starts from, and
    /// networkx's own is bidirectional for the same reason this is backwards:
    /// MCTS asks for the depth of a precursor it has just added, whose
    /// ancestors are a handful of nodes, while a search down from the target
    /// visits most of the tree before it reaches a new leaf. Forwards, with a
    /// list for the visited set, a hundred-iteration search over a real model
    /// (2,256 chemicals) took 4.4 seconds to replay.
    pub fn hops(&self, from: &str, to: &str) -> Option<usize> {
        if from == to {
            return Some(0);
        }
        let mut seen: std::collections::HashSet<&str> = std::collections::HashSet::new();
        seen.insert(to);
        let mut queue: std::collections::VecDeque<(&str, usize)> =
            std::collections::VecDeque::new();
        queue.push_back((to, 0));
        while let Some((at, depth)) = queue.pop_front() {
            for before in self.predecessors(at) {
                if before == from {
                    return Some(depth + 1);
                }
                if seen.insert(before.as_str()) {
                    queue.push_back((before, depth + 1));
                }
            }
        }
        None
    }

    /// Merge every `smiles_1`, `smiles_2` … back into `smiles`: upstream's
    /// `collapse_tree`, which is `nx.relabel_nodes` over
    /// `node.split("_")[0]`.
    ///
    /// Attributes merge the way `relabel_nodes` merges them — later nodes
    /// overwrite earlier ones, because it rebuilds the graph with
    /// `add_nodes_from` and that updates an existing node's dict. Edges are
    /// unioned, and a parallel edge cannot survive because `add_edge` is
    /// idempotent.
    ///
    /// A no-op for a graph whose keys carry no suffix, which is every graph
    /// MCTS builds. `_` cannot occur in a SMILES, so the split is safe.
    pub fn collapse(&self) -> Tree {
        let base = |key: &str| key.split('_').next().unwrap_or(key).to_string();
        let mut out = Tree::new();
        for (key, node) in self.nodes() {
            out.add_node(&base(key), node.clone());
            // `add_node` keeps the first node for a key; `relabel_nodes`
            // keeps the last, so overwrite deliberately.
            *out.node_mut(&base(key)) = node.clone();
        }
        for (source, target) in self.edges() {
            out.add_edge(&base(&source), &base(&target));
        }
        out
    }

    /// The nodes reachable from `root` ignoring edge direction: networkx's
    /// weakly connected component, which [`crate::paths::prune`] needs.
    pub fn weakly_connected_to(&self, root: &str) -> Vec<String> {
        let mut seen: Vec<String> = Vec::new();
        if !self.contains(root) {
            return seen;
        }
        let mut queue = std::collections::VecDeque::new();
        queue.push_back(root.to_string());
        seen.push(root.to_string());
        while let Some(at) = queue.pop_front() {
            for next in self
                .successors(&at)
                .iter()
                .chain(self.predecessors(&at).iter())
            {
                if !seen.contains(next) {
                    seen.push(next.clone());
                    queue.push_back(next.clone());
                }
            }
        }
        seen
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn graph(edges: &[(&str, &str)]) -> Tree {
        let mut tree = Tree::new();
        for (from, to) in edges {
            for key in [from, to] {
                if !tree.contains(key) {
                    tree.add_node(key, Node::chemical(key.to_string(), History::default(), 0.0, serde_json::Value::Null, false));
                }
            }
            tree.add_edge(from, to);
        }
        tree
    }

    /// The definition, written the obvious way: breadth-first from `from`.
    fn forwards(tree: &Tree, from: &str, to: &str) -> Option<usize> {
        let mut depth = std::collections::HashMap::from([(from.to_string(), 0usize)]);
        let mut queue = std::collections::VecDeque::from([from.to_string()]);
        while let Some(at) = queue.pop_front() {
            if at == to {
                return Some(depth[&at]);
            }
            for next in tree.successors(&at) {
                if !depth.contains_key(next) {
                    depth.insert(next.clone(), depth[&at] + 1);
                    queue.push_back(next.clone());
                }
            }
        }
        None
    }

    #[test]
    fn hops_is_the_shortest_path_whichever_end_it_is_searched_from() {
        // A diamond with a shortcut, a loop back to the root, a node only
        // reachable the long way, and one nothing points at.
        let tree = graph(&[
            ("a", "b"), ("a", "c"), ("b", "d"), ("c", "d"), ("d", "e"),
            ("a", "e"), ("e", "a"), ("e", "f"), ("f", "g"), ("b", "g"),
            ("x", "g"),
        ]);
        for from in tree.keys() {
            for to in tree.keys() {
                assert_eq!(tree.hops(from, to), forwards(&tree, from, to), "{from} -> {to}");
            }
        }
        assert_eq!(tree.hops("a", "g"), Some(2));
        assert_eq!(tree.hops("a", "x"), None);
        assert_eq!(tree.hops("a", "a"), Some(0));
    }
}
