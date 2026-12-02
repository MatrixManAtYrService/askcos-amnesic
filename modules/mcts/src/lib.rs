//! The retrosynthetic tree search: upstream's `tree_search/mcts`.
//!
//! Upstream is `mcts_controller.py` and `utils.py` at pin `4cf5717` — 731 and
//! 779 lines — of which this crate is the search and the path enumeration.
//! What the search *asks* arrives through [`Callees`]: one-step expansions, a
//! price, a history lookup and a complexity score.
//!
//! # What this is a port of, and what it is not
//!
//! The search is the one component where almost nothing is arithmetic. It
//! selects a leaf by UCB, expands it, propagates values and done-ness back up
//! the path it came down, and finally enumerates the routes it found. Every
//! one of those steps is a decision about *order*, and the output is a graph:
//! so a difference does not move a number, it changes which chemistry was
//! explored, and from there every later difference is downstream of this one.
//!
//! Not ported, and refused rather than ignored (see [`Unsupported`]):
//!
//! - **pathway scoring and clustering.** `score_trees` and `cluster_trees`
//!   call the pathway ranker, a Tree-LSTM that is its own component with its
//!   own page; `sorting_metric: "score"` needs it too.
//! - **complexity-distance guidance**, upstream's `complexity_distance_*`
//!   options and the 431-line controller behind them.
//! - **`max_elements` and `property_criteria`** as termination criteria. Both
//!   read chemistry the search otherwise never touches — an element histogram
//!   and the pricer's property list — and neither is on the default path
//!   (`termination_logic` is `{"and": ["buyable"]}`).
//! - **the wall clock.** Upstream's loop is
//!   `while elapsed < expansion_time and not done`, so a search can be ended
//!   by the machine it ran on. A port that did the same would make its own
//!   answer a function of the browser's speed; it bounds by iterations,
//!   chemicals, reactions and templates, which are the bounds that are
//!   functions of the input. `verify/askcos_verify/trees.py` refuses to
//!   compare a recording the clock stopped, for the same reason, and
//!   PLAN phase 6 carries the tab's own deterministic budget.
//!
//! # Where the ordering lives
//!
//! In [`tree`], not here: the search reads its neighbours in insertion order
//! in four places and a `HashMap` would quietly explore a different graph.
//! That module is where the reasoning is written down.

use std::collections::HashMap;
use std::fmt;

pub mod paths;
mod recorded;
pub mod tree;
#[cfg(target_arch = "wasm32")]
mod wasm;

pub use paths::{Enumerated, Link, Route};
pub use recorded::{answer, Answer, Recorded, Recording, Request};
pub use tree::{History, Kind, Node, Tree};

#[cfg(test)]
mod tests;

/// One precursor set, as `expand_one` answered for one chemical.
///
/// MCTS reads seven fields out of the expansion's result and ignores the
/// rest; these are the seven. `reaction_properties.canonical_reaction_smiles`
/// is the one that matters most: it is the **key** a reaction node is stored
/// under, so two expansions that spell it alike share a node and the tree
/// rejoins.
#[derive(Clone, Debug, Default, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct Expansion {
    /// The precursors as the expander spelled them, `.`-joined.
    /// Canonicalised here before anything is keyed on it.
    pub outcome: String,
    /// The number that steers the search: `ucb` multiplies it by the
    /// reaction's estimated value. See [`Search::ucb`].
    pub average_model_score: f64,
    pub precursor_rank: i64,
    pub precursor_score: f64,
    /// Upstream stores it on the node and never reads it again. Carried so
    /// that `precursor_prices` is available, which is read.
    pub precursor_properties: serde_json::Value,
    pub model_metadata: serde_json::Value,
    pub reaction_properties: ReactionProperties,
}

/// The part of a result's `reaction_properties` the search uses.
#[derive(Clone, Debug, Default, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct ReactionProperties {
    /// What the reaction node is keyed on. Upstream does **not** recompute
    /// this from the canonical precursors and the product: it takes the
    /// expander's own string, so an expander that spelled it differently
    /// would get a tree with nodes that never rejoin, and MCTS would not
    /// notice.
    pub canonical_reaction_smiles: String,
    pub plausibility: f64,
    /// Everything else, kept whole so the answer carries what upstream's
    /// answer carries.
    #[serde(flatten)]
    pub rest: HashMap<String, serde_json::Value>,
}

/// What a chemical's price lookup answered: `(ppg, properties)`.
///
/// `0.0` means not purchasable — upstream's own convention, and the same
/// `0.0` it returns for a pricer that could not be reached. See
/// [`crate::paths`]'s note on `precursor_cost`.
#[derive(Clone, Debug, Default, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct Price {
    pub ppg: f64,
    /// `None` when the pricer found nothing, which is what upstream hands to
    /// `is_terminal` as `properties`.
    #[serde(default)]
    pub properties: Option<serde_json::Value>,
}

/// The services the search calls.
///
/// Values, not `Result`s, for the same reason as `expand_one`'s: upstream's
/// own API clients swallow their failures and answer neutrally — the pricer
/// returns `0.0` for a connection error exactly as for a catalogue miss, and
/// the historian returns zeroes. A [`Callees`] that wants to distinguish the
/// two says so by reporting it afterwards, which is what
/// [`Recorded::missing`] does.
pub trait Callees {
    /// `POST /api/tree-search/expand-one/call-sync-without-token`. An empty
    /// answer is a dead end, which is a real answer and not a failure.
    fn expand_one(&self, smiles: &str) -> Vec<Expansion>;

    /// `POST /api/pricer/lookup-smiles` with `canonicalize=false`.
    fn price(&self, smiles: &str) -> Price;

    /// `POST /api/historian/lookup-smiles`: how often this chemical has been
    /// seen as a reactant and as a product.
    fn historian(&self, smiles: &str) -> History;

    /// `POST /api/scscore/call-sync`. Asked only when `max_scscore` is set,
    /// because that is the only thing that reads it.
    fn scscore(&self, smiles: &str) -> f64;

    /// `Chem.MolToSmiles(Chem.MolFromSmiles(smiles), isomericSmiles=True)`.
    /// `None` for a molecule RDKit could not read — upstream's
    /// `canonicalize_smiles` answers `""` there and its caller drops the
    /// precursor.
    fn canonicalize(&self, smiles: &str) -> Option<String>;
}

/// How many of the search's own children have to be finished before a
/// chemical counts as finished. Upstream's `BuildTreeOptions` default.
pub const DEFAULT_MAX_BRANCHING: usize = 25;
/// Upstream's default depth bound, counted in chemicals and not reactions.
pub const DEFAULT_MAX_DEPTH: usize = 5;
/// Upstream's `EnumeratePathsOptions.max_paths`.
pub const DEFAULT_MAX_PATHS: usize = 200;
/// Upstream's `BuildTreeOptions.max_trees`.
pub const DEFAULT_MAX_TREES: usize = 500;

/// How routes are ordered once they have been enumerated.
#[derive(Clone, Copy, Debug, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Sorting {
    /// The product of every reaction's plausibility, highest first.
    Plausibility,
    /// Fewest leaves first.
    NumberOfStartingMaterials,
    /// Shallowest first, by the longest branch's reaction count.
    NumberOfReactions,
}

/// When a chemical stops the search: upstream's `termination_logic`, which is
/// a dict of `"and"`/`"or"` to criterion names.
///
/// Upstream's expression is
/// `bool(or) and any(or) or bool(and) and all(and)`, so an empty list on one
/// side contributes nothing and an absent key the same. Both are modelled, in
/// that shape, because the default is `{"and": ["buyable"]}` and a port that
/// collapsed it to "is it purchasable" would quietly answer a different
/// question for every other setting.
#[derive(Clone, Debug, Default, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct TerminationLogic {
    #[serde(rename = "or")]
    pub any_of: Vec<Criterion>,
    #[serde(rename = "and")]
    pub all_of: Vec<Criterion>,
}

/// One termination criterion, by upstream's own name for it.
#[derive(Clone, Copy, Debug, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Criterion {
    /// `bool(ppg) or smiles in custom_buyables`. Note that this is an **or**:
    /// naming a chemical cannot stop a catalogue from terminating another one.
    Buyable,
    MaxPpg,
    MaxScscore,
    MinHistory,
}

/// A chemical is popular enough to stop at.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct MinHistory {
    pub as_reactant: i64,
    pub as_product: i64,
}

/// The knobs, as upstream's `BuildTreeOptions` and `EnumeratePathsOptions`
/// spell the ones this crate implements.
#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct Options {
    /// `None` is upstream's default and means "no iteration bound", which
    /// leaves only the wall clock — a bound this crate does not have. A
    /// request without one is refused rather than run forever; see
    /// [`Unsupported::Unbounded`].
    pub max_iterations: Option<u64>,
    pub max_chemicals: Option<usize>,
    pub max_reactions: Option<usize>,
    pub max_templates: Option<usize>,
    pub max_branching: usize,
    pub max_depth: usize,
    pub exploration_weight: f64,
    pub return_first: bool,
    pub max_trees: Option<usize>,
    pub max_paths: usize,
    pub max_ppg: Option<f64>,
    pub max_scscore: Option<f64>,
    pub min_history: Option<MinHistory>,
    pub termination_logic: TerminationLogic,
    pub custom_buyables: Vec<String>,
    pub sorting_metric: Sorting,
    pub validate_paths: bool,
    /// Upstream's `score_trees` / `cluster_trees`: refused, not ignored.
    pub score_trees: bool,
    pub cluster_trees: bool,
    /// Upstream's `complexity_distance_guidance`: refused, not ignored.
    pub complexity_distance_guidance: bool,
    /// Upstream's `max_elements` and `property_criteria`: refused if present.
    pub max_elements: Option<serde_json::Value>,
    pub property_criteria: Option<serde_json::Value>,
}

impl Default for Options {
    fn default() -> Self {
        Self {
            max_iterations: None,
            max_chemicals: None,
            max_reactions: None,
            max_templates: None,
            max_branching: DEFAULT_MAX_BRANCHING,
            max_depth: DEFAULT_MAX_DEPTH,
            exploration_weight: 1.0,
            return_first: false,
            max_trees: Some(DEFAULT_MAX_TREES),
            max_paths: DEFAULT_MAX_PATHS,
            max_ppg: None,
            max_scscore: None,
            min_history: None,
            termination_logic: TerminationLogic {
                any_of: Vec::new(),
                all_of: vec![Criterion::Buyable],
            },
            custom_buyables: Vec::new(),
            sorting_metric: Sorting::Plausibility,
            validate_paths: true,
            score_trees: false,
            cluster_trees: false,
            complexity_distance_guidance: false,
            max_elements: None,
            property_criteria: None,
        }
    }
}

/// A request this crate will not answer. Refused, never approximated.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Unsupported {
    /// A branch of upstream that needs a component this crate is not.
    NotPorted(&'static str),
    /// No bound that is a function of the input. Upstream would fall back on
    /// the wall clock; see the module docs.
    Unbounded,
    /// A reaction node with no precursors reached path enumeration, where
    /// upstream reads `nodes[v]["terminal"]` on it and raises `KeyError`.
    ReactionWithoutPrecursors(String),
}

impl fmt::Display for Unsupported {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Unsupported::NotPorted(what) => {
                write!(f, "{what} is not implemented in this crate")
            }
            Unsupported::Unbounded => write!(
                f,
                "no max_iterations, max_chemicals, max_reactions or max_templates: \
                 upstream would bound this search by the wall clock, which is not \
                 a function of the input"
            ),
            Unsupported::ReactionWithoutPrecursors(smiles) => write!(
                f,
                "the reaction {smiles:?} has no precursors, which upstream's \
                 `prune` reads as a chemical node and raises on"
            ),
        }
    }
}

impl Options {
    /// Refuse what this crate does not do, before anything is explored.
    fn check(&self) -> Result<(), Unsupported> {
        // `return_first` turns both of these off itself — `enumerate_paths`
        // starts by setting them to false — so a request that asks for both
        // is one upstream serves without ever scoring anything, and refusing
        // it would refuse a question this crate can in fact answer.
        if self.score_trees && !self.return_first {
            return Err(Unsupported::NotPorted("scoring pathways (score_trees)"));
        }
        if self.cluster_trees && !self.return_first {
            return Err(Unsupported::NotPorted("clustering pathways (cluster_trees)"));
        }
        if self.complexity_distance_guidance {
            return Err(Unsupported::NotPorted("complexity-distance guidance"));
        }
        if self.max_elements.is_some() {
            return Err(Unsupported::NotPorted("the max_elements criterion"));
        }
        if self.property_criteria.is_some() {
            return Err(Unsupported::NotPorted("the property_criteria criterion"));
        }
        if self.max_iterations.is_none()
            && self.max_chemicals.is_none()
            && self.max_reactions.is_none()
            && self.max_templates.is_none()
        {
            return Err(Unsupported::Unbounded);
        }
        Ok(())
    }
}

/// What one search explored and found.
#[derive(Clone, Debug, serde::Serialize)]
pub struct Searched {
    pub target: String,
    /// Every node, in the order the search created it, with the attributes
    /// that survive upstream's own serialisation. See [`Node`].
    pub nodes: Vec<Node>,
    pub edges: Vec<Link>,
    pub routes: Vec<Route>,
    /// What the expander was asked, in the order it was asked. Not part of
    /// the tree, and that is the point: a run served from a cache leaves an
    /// ordinary-looking tree, and this is the only record that the search did
    /// its own work. `trees.py`'s `Asked` lens compares it.
    pub asked: Vec<String>,
    pub stats: Stats,
}

impl Searched {
    /// The answer in upstream's own shape: `{"uds": …, "stats": …}`.
    ///
    /// Written this way on purpose. `verify/askcos_verify/trees.py` turns
    /// upstream's payload into a recording, and a port that answered in a
    /// shape of its own would need a second reader — two readers that have to
    /// agree about what a tree *is*, which is exactly the thing being
    /// compared. One reader over both arms means a difference cannot be the
    /// reader's.
    ///
    /// Three keys of `uds` are not reproduced because nothing reads them:
    /// `pathways_properties` carries each route's depth and cost, which is
    /// here, and upstream's `score` and `cluster_id` are always `null` on
    /// this path (the pathway ranker is refused — see [`Options::check`]).
    pub fn payload(&self) -> serde_json::Value {
        let mut uuid2smiles = serde_json::Map::new();
        let mut pathways = Vec::new();
        let mut pathways_properties = Vec::new();
        for route in &self.routes {
            for node in &route.nodes {
                uuid2smiles.insert(
                    node.id.clone(),
                    serde_json::Value::String(node.smiles.clone()),
                );
            }
            pathways.push(serde_json::to_value(&route.links).unwrap_or(serde_json::Value::Null));
            pathways_properties.push(serde_json::json!({
                "depth": route.depth,
                "precursor_cost": route.precursor_cost,
                "score": serde_json::Value::Null,
                "cluster_id": serde_json::Value::Null,
            }));
        }
        serde_json::json!({
            "uds": {
                "node_dict": paths::node_dict(&self.nodes),
                "uuid2smiles": uuid2smiles,
                "graph": self.edges,
                "pathways": pathways,
                "pathways_properties": pathways_properties,
            },
            "stats": {
                "total_iterations": self.stats.total_iterations,
                "total_chemicals": self.stats.total_chemicals,
                "total_reactions": self.stats.total_reactions,
                "total_templates": self.stats.total_templates,
                "total_paths": self.stats.total_paths,
                // Upstream reports durations here. This crate has no clock;
                // see the module docs and `trees.py`'s refusal to compare a
                // search the clock stopped.
                "first_path_iteration": self.stats.first_path_iteration,
            },
        })
    }
}

/// The counts upstream reports to its caller.
#[derive(Clone, Copy, Debug, PartialEq, serde::Serialize)]
pub struct Stats {
    pub total_iterations: u64,
    pub total_chemicals: usize,
    pub total_reactions: usize,
    /// `sum(out_degree(chem) for chem in chemicals)`: how many reactions were
    /// attached to chemicals, counting a shared reaction once per parent.
    pub total_templates: usize,
    pub total_paths: usize,
    /// Which iteration first saw the target solved, if any.
    ///
    /// Upstream records a *duration* here (`first_path_time`), which is a
    /// property of the machine and not of the search;
    /// `verify/askcos_verify/trees.py` never claims it. An iteration number is
    /// the same fact about the search with the machine left out.
    pub first_path_iteration: Option<u64>,
}

/// One search over one target.
pub struct Search<'a, C: Callees> {
    callees: &'a C,
    options: Options,
    tree: Tree,
    target: String,
    /// Upstream's `self.chemicals` and `self.reactions`: append-ordered lists,
    /// used both as counts and — with `in` — as membership tests.
    chemicals: Vec<String>,
    reactions: Vec<String>,
    iterations: u64,
    asked: Vec<String>,
    first_path_iteration: Option<u64>,
}

impl<'a, C: Callees> Search<'a, C> {
    pub fn new(callees: &'a C, options: Options) -> Self {
        Self {
            callees,
            options,
            tree: Tree::new(),
            target: String::new(),
            chemicals: Vec::new(),
            reactions: Vec::new(),
            iterations: 0,
            asked: Vec::new(),
            first_path_iteration: None,
        }
    }

    /// Build the tree and enumerate the routes: upstream's
    /// `get_buyable_paths`.
    pub fn run(mut self, target: &str) -> Result<Searched, Unsupported> {
        self.options.check()?;
        let canonical = match self.callees.canonicalize(target) {
            Some(smiles) => smiles,
            // Upstream calls `Chem.MolToSmiles(Chem.MolFromSmiles(target))`
            // without a guard here, so an unreadable target is an
            // `ArgumentError` out of RDKit rather than an empty tree.
            None => return Err(Unsupported::NotPorted("an unreadable target")),
        };
        self.target = canonical;
        self.initialize();
        self.build_tree();

        let enumerated = paths::enumerate(&self.tree, &self.target, &self.options)?;
        let stats = Stats {
            total_iterations: self.iterations,
            total_chemicals: self.chemicals.len(),
            total_reactions: self.reactions.len(),
            total_templates: self
                .chemicals
                .iter()
                .map(|smiles| self.tree.out_degree(smiles))
                .sum(),
            total_paths: enumerated.routes.len(),
            first_path_iteration: self.first_path_iteration,
        };
        Ok(Searched {
            target: self.target.clone(),
            // Upstream's `get_graph_from_tree` answers with the whole explored
            // graph, not the pruned one the routes come from.
            nodes: self.tree.nodes().cloned().collect(),
            edges: self
                .tree
                .edges()
                .into_iter()
                .map(|(source, target)| Link { source, target })
                .collect(),
            routes: enumerated.routes,
            asked: self.asked.clone(),
            stats,
        })
    }

    fn initialize(&mut self) {
        let target = self.target.clone();
        self.create_chemical_node(&target, None);
        // Upstream overwrites four of the attributes it just set, which is how
        // the target comes out non-terminal even when it is purchasable: a
        // search for something you can buy still searches.
        let node = self.tree.node_mut(&target);
        node.terminal = Some(false);
        node.solved = false;
        node.done = false;
        node.min_depth = 0.0;
    }

    /// `create_chemical_node`: price, history, terminal test, and the node.
    ///
    /// `price_info` is what an expansion already knew about this fragment's
    /// price. When it is present upstream does **not** call the pricer, and
    /// also passes `properties=None` to the terminal test — so a chemical the
    /// expander priced is tested against less evidence than one the pricer
    /// priced. That asymmetry is upstream's; it is reproduced rather than
    /// tidied.
    fn create_chemical_node(&mut self, smiles: &str, price_info: Option<&serde_json::Value>) {
        let (purchase_price, pricer_properties, node_properties) = match price_info {
            Some(info) => {
                let ppg = info.get("ppg").and_then(serde_json::Value::as_f64).unwrap_or(0.0);
                let mut properties = serde_json::Map::new();
                if let Some(matched) = info.get("smiles_match") {
                    // Upstream copies it only when truthy.
                    if truthy(matched) {
                        properties.insert("smiles_match".to_string(), matched.clone());
                    }
                }
                (ppg, None, serde_json::Value::Object(properties))
            }
            None => {
                let priced = self.callees.price(smiles);
                let properties = priced
                    .properties
                    .clone()
                    .unwrap_or(serde_json::Value::Null);
                (priced.ppg, priced.properties, properties)
            }
        };
        let history = self.callees.historian(smiles);
        let terminal = self.is_terminal(
            smiles,
            purchase_price,
            history,
            pricer_properties.as_ref(),
        );
        self.chemicals.push(smiles.to_string());
        self.tree.add_node(Node::chemical(
            smiles.to_string(),
            history,
            purchase_price,
            node_properties,
            terminal,
        ));
    }

    /// `utils.is_terminal`, with the criteria this crate implements.
    ///
    /// The shape is upstream's expression and not a simplification of it:
    /// `bool(or) and any(or) or bool(and) and all(and)`. An empty criteria
    /// list on one side therefore contributes nothing at all, and with both
    /// empty nothing is ever terminal.
    fn is_terminal(
        &self,
        smiles: &str,
        ppg: f64,
        history: History,
        properties: Option<&serde_json::Value>,
    ) -> bool {
        let _ = properties; // only `property_criteria` reads it, and that is refused
        let met = |criterion: &Criterion| -> bool {
            match criterion {
                Criterion::Buyable => {
                    // `bool(ppg)`: a price of exactly zero is "not for sale",
                    // and a *negative* price is for sale. See `expand_one`'s
                    // `Outcome::buyable` for why the sign is worth a sentence.
                    ppg != 0.0
                        || self.options.custom_buyables.iter().any(|named| named == smiles)
                }
                Criterion::MaxPpg => match self.options.max_ppg {
                    // Upstream's own test, and note that it is `0 < ppg`
                    // rather than `bool(ppg)`: here a negative price is not
                    // purchasable.
                    Some(limit) => ppg > 0.0 && ppg <= limit,
                    None => true,
                },
                Criterion::MaxScscore => match self.options.max_scscore {
                    Some(limit) => self.callees.scscore(smiles) <= limit,
                    None => true,
                },
                Criterion::MinHistory => match self.options.min_history {
                    Some(wanted) => {
                        history.as_reactant >= wanted.as_reactant
                            || history.as_product >= wanted.as_product
                    }
                    None => true,
                },
            }
        };
        let logic = &self.options.termination_logic;
        (!logic.any_of.is_empty() && logic.any_of.iter().any(&met))
            || (!logic.all_of.is_empty() && logic.all_of.iter().all(&met))
    }

    /// Whether the search is finished: the target is done, or a bound is hit.
    ///
    /// Checked *before* the first iteration, so a target that is terminal at
    /// creation would leave an empty search — except that
    /// [`Search::initialize`] overwrites `done` to false for the target, which
    /// is why a search for a purchasable chemical still runs.
    fn done(&self) -> bool {
        if self.tree.node(&self.target).done {
            return true;
        }
        let total_reactions: usize = self
            .chemicals
            .iter()
            .map(|smiles| self.tree.out_degree(smiles))
            .sum();
        matches!(self.options.max_iterations, Some(limit) if self.iterations >= limit)
            || matches!(self.options.max_chemicals, Some(limit) if self.chemicals.len() >= limit)
            || matches!(self.options.max_reactions, Some(limit) if self.reactions.len() >= limit)
            || matches!(self.options.max_templates, Some(limit) if total_reactions >= limit)
    }

    fn build_tree(&mut self) {
        while !self.done() {
            let (chem_path, rxn_path) = self.select();
            if chem_path.is_empty() && rxn_path.is_empty() {
                // Selection backtracked to the root: nothing left to try.
                break;
            }
            self.expand(&chem_path);
            self.update(&chem_path, &rxn_path);
            self.iterations += 1;
            if self.first_path_iteration.is_none() && self.tree.node(&self.target).solved {
                self.first_path_iteration = Some(self.iterations);
                if self.options.return_first {
                    break;
                }
            }
        }
    }

    /// `_select`: walk down from the target by UCB to an unexpanded leaf.
    ///
    /// Returns the chemicals it walked through and the reactions between
    /// them, or two empty vectors when it backtracked past the root.
    fn select(&mut self) -> (Vec<String>, Vec<String>) {
        let mut chem_path = vec![self.target.clone()];
        let mut rxn_path: Vec<String> = Vec::new();
        let mut invalid: Vec<String> = Vec::new();

        loop {
            let leaf = chem_path[chem_path.len() - 1].clone();
            let depth = (chem_path.len() - 1) as f64;
            let node = self.tree.node_mut(&leaf);
            node.min_depth = node.min_depth.min(depth);

            if chem_path.len() <= self.options.max_depth && !self.tree.node(&leaf).expanded {
                // An unexpanded node at a depth that may still be expanded.
                break;
            }

            if chem_path.len() >= self.options.max_depth {
                // Expanding this would exceed the depth bound, and it has
                // already been expanded: back up.
                invalid.push(leaf);
                chem_path.pop();
                if rxn_path.pop().is_none() {
                    return (Vec::new(), Vec::new());
                }
                continue;
            }

            let options = self.ucb(&leaf, &chem_path, &invalid);
            if options.is_empty() {
                invalid.push(leaf);
                chem_path.pop();
                if rxn_path.pop().is_none() {
                    return (Vec::new(), Vec::new());
                }
                continue;
            }

            let reaction = options[0].1.clone();
            // The least-visited precursor that is neither done nor already on
            // the path. `min` in Python returns the first minimum, so a tie is
            // broken by the order the precursors were added.
            let precursor = self
                .tree
                .successors(&reaction)
                .iter()
                .filter(|c| {
                    !self.tree.node(c).done && !invalid.iter().any(|bad| bad == *c)
                })
                .min_by(|a, b| {
                    self.tree
                        .node(a)
                        .visit_count
                        .partial_cmp(&self.tree.node(b).visit_count)
                        .unwrap_or(std::cmp::Ordering::Equal)
                })
                .cloned();
            match precursor {
                None => {
                    // Nothing left under this reaction. Upstream `continue`s
                    // without touching the paths, so the same chemical is
                    // scored again with one more option ruled out.
                    invalid.push(reaction);
                    continue;
                }
                Some(precursor) => {
                    chem_path.push(precursor);
                    rxn_path.push(reaction);
                }
            }
        }

        (chem_path, rxn_path)
    }

    /// `ucb`: score every reaction that can still be followed from `node`.
    ///
    /// ```text
    /// score = rxn_score_from_model * est_value / node_visits
    ///       + exploration_weight * sqrt(log(product_visits) / node_visits)
    /// ```
    ///
    /// The model score is the only input from the chemistry, which is why
    /// `tree_search_matches`'s perturbed arm moves exactly that number and
    /// why `plausibility` — stored on the node, never read here — cannot
    /// reorder a search.
    ///
    /// Returned highest first, with ties in the order the reactions were
    /// added: Python's `list.sort` is stable and `reverse=True` does not
    /// reverse equal elements.
    fn ucb(&self, node: &str, chem_path: &[String], invalid: &[String]) -> Vec<(f64, String)> {
        let product_visits = self.tree.node(node).visit_count;
        let mut options: Vec<(f64, String)> = Vec::new();
        for rxn in self.tree.successors(node) {
            if invalid.iter().any(|bad| bad == rxn) {
                continue;
            }
            let precursors = self.tree.successors(rxn);
            // `is_reaction_done`, inlined upstream too: a reaction whose
            // every precursor is done leads nowhere new. Note that a reaction
            // with no precursors is vacuously done.
            if precursors.iter().all(|c| self.tree.node(c).done) {
                continue;
            }
            // Upstream's own comment here is `FIXME: why this condition`. It
            // keeps the search from descending into a reaction that would put
            // a chemical on the path twice.
            if precursors.iter().any(|c| chem_path.iter().any(|on| on == c)) {
                continue;
            }
            let data = self.tree.node(rxn);
            let node_visits = data.visit_count;
            let q_sa = data.rxn_score_from_model.unwrap_or(0.0) * data.est_value / node_visits;
            let u_sa = (product_visits.ln() / node_visits).sqrt();
            options.push((q_sa + self.options.exploration_weight * u_sa, rxn.clone()));
        }
        // Stable, descending. NaN sorts as equal, which is what Python's own
        // comparison-based sort does with a NaN key in practice; a NaN score
        // means the expander answered one, and that is the expander's
        // business rather than this crate's.
        options.sort_by(|a, b| b.0.partial_cmp(&a.0).unwrap_or(std::cmp::Ordering::Equal));
        options
    }

    /// `_get_ancestors`: the chemicals between `smiles` and the target.
    ///
    /// Walks **first** predecessors only — `next(self.tree.predecessors(m))` —
    /// so for a chemical reached by more than one reaction this is not
    /// necessarily the path the search just came down. Reproduced as written:
    /// the set it returns decides which precursors are rejected as loops, so
    /// a tidier version would explore a different tree.
    fn ancestors(&self, smiles: &str) -> Vec<String> {
        let mut out = vec![smiles.to_string()];
        let mut at = smiles.to_string();
        while at != self.target {
            let parent = match self.tree.predecessors(&at).first() {
                Some(parent) => parent.clone(),
                // Upstream's `next()` raises `StopIteration` here. It cannot
                // happen on a tree grown from the target, because every
                // chemical but the target was added with an edge into it.
                None => break,
            };
            let grandparent = match self.tree.predecessors(&parent).first() {
                Some(grandparent) => grandparent.clone(),
                None => break,
            };
            at = grandparent;
            if out.iter().any(|seen| *seen == at) {
                // Not upstream's: its loop would spin forever on a cycle in
                // the first-predecessor chain. Reaching here means the graph
                // has one, and stopping is the only honest answer.
                break;
            }
            out.push(at.clone());
        }
        out
    }

    /// `_expand`: one expansion, and the nodes and edges it adds.
    fn expand(&mut self, chem_path: &[String]) {
        let leaf = chem_path[chem_path.len() - 1].clone();
        let results = self.callees.expand_one(&leaf);
        self.asked.push(leaf.clone());
        // Set before the empty check, so a chemical nothing can make is still
        // marked expanded — upstream moved this line for that reason.
        self.tree.node_mut(&leaf).expanded = true;
        if results.is_empty() {
            self.tree.node_mut(&leaf).done = true;
            return;
        }

        let ancestors = self.ancestors(&leaf);

        for result in &results {
            let precursor_smiles = match self.callees.canonicalize(&result.outcome) {
                Some(smiles) if !smiles.is_empty() => smiles,
                // RDKit could not read it — a valence error, say. Upstream
                // drops the precursor and says nothing.
                _ => continue,
            };
            let reaction_smiles = result.reaction_properties.canonical_reaction_smiles.clone();
            let reactants: Vec<String> =
                precursor_smiles.split('.').map(str::to_string).collect();

            if reactants
                .iter()
                .any(|reactant| ancestors.iter().any(|up| up == reactant))
            {
                // This reaction would make a chemical from itself.
                continue;
            }

            if self.reactions.iter().any(|seen| *seen == reaction_smiles) {
                let data = self.tree.node_mut(&reaction_smiles);
                // Upstream appends the whole `model_metadata` *list* into the
                // list already on the node, so a shared reaction ends up with
                // a list whose first elements are dicts and whose later ones
                // are lists. Nothing reads it; the shape is reproduced so that
                // the answers match field for field.
                if let Some(serde_json::Value::Array(existing)) = data.model_metadata.as_mut() {
                    if !existing.contains(&result.model_metadata) {
                        existing.push(result.model_metadata.clone());
                    }
                }
                // The best score any expansion gave this reaction, which is
                // what steers selection from here on.
                let best = data
                    .rxn_score_from_model
                    .unwrap_or(f64::NEG_INFINITY)
                    .max(result.average_model_score);
                data.rxn_score_from_model = Some(best);
            } else {
                self.create_reaction_node(&reaction_smiles, &precursor_smiles, result);
            }

            self.tree.add_edge(&leaf, &reaction_smiles);
            for reactant in &reactants {
                if !self.chemicals.iter().any(|seen| seen == reactant) {
                    let price_info = result
                        .precursor_properties
                        .get("precursor_prices")
                        .and_then(|prices| prices.get(reactant))
                        .cloned();
                    self.create_chemical_node(reactant, price_info.as_ref());
                }
                self.tree.add_edge(&reaction_smiles, reactant);
                if let Some(hops) = self.tree.hops(&self.target, reactant) {
                    // Chemicals and reactions alternate, so halving the hop
                    // count turns edges into reaction steps.
                    self.tree.node_mut(reactant).min_depth = (hops / 2) as f64;
                }
            }
            // Only the reactions *below* the expanded leaf; `_update` does the
            // ones above it.
            self.update_value(&reaction_smiles);
        }
    }

    fn create_reaction_node(&mut self, smiles: &str, precursor_smiles: &str, result: &Expansion) {
        self.reactions.push(smiles.to_string());
        self.tree.add_node(Node::reaction(
            smiles.to_string(),
            precursor_smiles.to_string(),
            result.average_model_score,
            result.reaction_properties.plausibility,
            result.precursor_rank,
            result.precursor_score,
            result.model_metadata.clone(),
            result.precursor_properties.clone(),
            serde_json::to_value(&result.reaction_properties).unwrap_or(serde_json::Value::Null),
        ));
    }

    /// `_update`: walk back up the selected path, counting visits and
    /// deciding what is finished.
    fn update(&mut self, chem_path: &[String], rxn_path: &[String]) {
        // Upstream zips a descending index with the reversed paths, so the
        // root is the last tuple and its reaction is `None`.
        for (offset, chem) in chem_path.iter().enumerate().rev() {
            let data = self.tree.node_mut(chem);
            data.visit_count += 1.0;
            data.min_depth = data.min_depth.min(offset as f64);

            let done = if self.tree.node(chem).done {
                true
            } else {
                // A chemical is finished when all of its reactions are — or
                // when `max_branching` of them are, whichever is fewer. Note
                // what this says about a chemical with no reactions at all:
                // `min(max_branching, 0)` is zero, and an empty sum is zero
                // too, so it is finished.
                let finished = self
                    .tree
                    .successors(chem)
                    .iter()
                    .filter(|rxn| self.is_reaction_done(rxn))
                    .count();
                finished >= self.options.max_branching.min(self.tree.out_degree(chem))
            };
            self.tree.node_mut(chem).done = done;

            // `rxn_path` is one shorter than `chem_path`: the reaction that
            // produced this chemical, absent for the root.
            if offset > 0 {
                if let Some(rxn) = rxn_path.get(offset - 1).cloned() {
                    self.tree.node_mut(&rxn).visit_count += 1.0;
                    self.update_value(&rxn);
                }
            }
        }
    }

    /// `is_reaction_done`: every precursor finished. Vacuously true for a
    /// reaction with no precursors, which is upstream's behaviour and not an
    /// oversight here.
    fn is_reaction_done(&self, smiles: &str) -> bool {
        self.tree
            .successors(smiles)
            .iter()
            .all(|c| self.tree.node(c).done)
    }

    /// `_update_value`: add the precursors' value to a reaction and to the
    /// chemical above it, and propagate solvedness.
    ///
    /// Two things worth noticing, both upstream's:
    ///
    /// - the reaction's `est_value` **accumulates** (`+=`), so a reaction
    ///   visited twice carries twice the value of its precursors;
    /// - the chemical above it keeps a running average instead, which the
    ///   comment attributes to consistency with v1.
    fn update_value(&mut self, smiles: &str) {
        if self.tree.node(smiles).kind != Kind::Reaction {
            return;
        }
        let est_value: f64 = self
            .tree
            .successors(smiles)
            .iter()
            .map(|c| self.tree.node(c).est_value)
            .sum();
        let solved_now = self
            .tree
            .successors(smiles)
            .iter()
            .all(|c| self.tree.node(c).solved);

        let data = self.tree.node_mut(smiles);
        data.est_value += est_value;
        if !data.solved {
            data.solved = solved_now;
        }
        let solved = data.solved;

        let parent = match self.tree.predecessors(smiles).first().cloned() {
            Some(parent) => parent,
            // Upstream's `next()` would raise; a reaction always has the
            // chemical it was created under.
            None => return,
        };
        let chem = self.tree.node_mut(&parent);
        chem.est_value_sum += est_value;
        chem.est_value_cnt += 1.0;
        chem.est_value = chem.est_value_sum / chem.est_value_cnt;
        if !chem.solved {
            chem.solved = solved;
        }
    }
}

/// Python's truthiness, for the one place upstream tests a JSON value with
/// `if`: `price_info.get("smiles_match")`.
fn truthy(value: &serde_json::Value) -> bool {
    match value {
        serde_json::Value::Null => false,
        serde_json::Value::Bool(flag) => *flag,
        serde_json::Value::Number(number) => number.as_f64().map(|n| n != 0.0).unwrap_or(true),
        serde_json::Value::String(text) => !text.is_empty(),
        serde_json::Value::Array(items) => !items.is_empty(),
        serde_json::Value::Object(fields) => !fields.is_empty(),
    }
}

/// Run one search: the whole crate in one call.
pub fn search<C: Callees>(
    callees: &C,
    target: &str,
    options: Options,
) -> Result<Searched, Unsupported> {
    Search::new(callees, options).run(target)
}
