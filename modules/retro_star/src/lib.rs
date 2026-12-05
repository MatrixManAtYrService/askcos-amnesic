//! The Retro\* planner: upstream's `tree_search/retro_star`.
//!
//! Upstream is `retro_star_controller.py` at pin `7a35905`, 676 lines, plus
//! the `utils.py` it shares with MCTS — byte-identical to MCTS's copy (pin
//! `4cf5717`) but for a trailing space, and kept once here in
//! [`search_graph`].
//!
//! # How this differs from MCTS, which is the whole point of having both
//!
//! MCTS walks down from the target by upper confidence bound and pushes
//! values back up the path it came down. Retro\* keeps a **cost** per node and
//! always expands the cheapest unexpanded chemical anywhere in the tree:
//!
//! - `Vm` is a value function's guess at what a chemical will cost to make.
//!   Upstream's default is **`number_of_rings`**, not the value network —
//!   `use_value_network` is `False` in `BuildTreeOptions`, so the network is
//!   off on the default path and this crate refuses to pretend otherwise
//!   ([`Options::check`]).
//! - `rn` is the reaction number: for a reaction, `(1 - model_score)` plus its
//!   precursors' `rn`; for a chemical, the cheapest of its reactions'.
//! - `Vt(·|T)` is the cost of the best route through a node, maintained
//!   incrementally — a change in one `rn` propagates to a parent, to the
//!   parent's other children, and down through their whole subtrees
//!   ([`Search::update_sibling`], upstream's Algorithm 3).
//!
//! Selection is then just "the frontier chemical whose parent reaction has
//! the smallest `Vt`", with no walk at all.
//!
//! # Every occurrence of a chemical is its own node
//!
//! The other structural difference. MCTS keys a node on the SMILES, so a
//! chemical reached twice is one node and the graph is a DAG. Retro\* keys it
//! on the SMILES with a `_1`, `_2` … suffix per repeat, so the graph is a
//! **tree** — and `collapse_tree` merges them back before the routes are read
//! off. That is why the pricer and the history lookup are asked about the same
//! chemical more than once here, and why [`search_graph::Tree`] keeps a node's
//! key and its SMILES apart.
//!
//! # What is refused rather than approximated
//!
//! - **the value network** (`use_value_network: true`): its own component,
//!   with its own weights and its own page;
//! - **pathway scoring and clustering**, as in MCTS: the pathway ranker;
//! - **`max_elements` and `property_criteria`** as termination criteria;
//! - **the wall clock.** Upstream's loop is
//!   `while elapsed < expansion_time and not done`; this crate bounds by
//!   iterations, chemicals, reactions and templates, and refuses a request
//!   carrying none of them.

use std::collections::HashMap;

mod recorded;
#[cfg(target_arch = "wasm32")]
mod wasm;

pub use recorded::{answer, Answer, Recorded, Recording, Request};
pub use search_graph::paths::{self, Enumerated};
pub use search_graph::{
    Criterion, History, Kind, Link, MinHistory, Node, Price, Route, Sorting, Termination,
    TerminationLogic, Tree, Unsupported,
};

#[cfg(test)]
mod tests;

/// One precursor set, as `expand_one` answered for one chemical.
///
/// The same seven fields MCTS reads, because both controllers read the same
/// answer. Kept as its own type rather than shared, because what each
/// controller *does* with them is the thing being compared and a shared type
/// would invite sharing the handling too.
#[derive(Clone, Debug, Default, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct Expansion {
    pub outcome: String,
    /// `rxn_score_from_model`, and so `1 - this` is the reaction's own cost.
    pub average_model_score: f64,
    pub precursor_rank: i64,
    pub precursor_score: f64,
    pub precursor_properties: serde_json::Value,
    pub model_metadata: serde_json::Value,
    pub reaction_properties: ReactionProperties,
}

/// The part of a result's `reaction_properties` the search uses.
#[derive(Clone, Debug, Default, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct ReactionProperties {
    /// What the reaction node is keyed on, before the occurrence suffix.
    /// Upstream takes the expander's own string rather than rebuilding it.
    pub canonical_reaction_smiles: String,
    pub plausibility: f64,
    #[serde(flatten)]
    pub rest: HashMap<String, serde_json::Value>,
}

/// The services the search calls.
///
/// Values rather than `Result`s, for the reason upstream's own API clients
/// give: they swallow their failures and answer neutrally — the pricer returns
/// `0.0` for a connection error exactly as for a catalogue miss, the historian
/// returns zeroes, and `ValueFnAPI` returns `0.0` for anything that goes
/// wrong, including a response it could not read.
pub trait Callees {
    /// `POST /api/tree-search/expand-one/call-sync-without-token`.
    fn expand_one(&self, smiles: &str) -> Vec<Expansion>;

    /// `POST /api/pricer/lookup-smiles` with `canonicalize=false`.
    fn price(&self, smiles: &str) -> Price;

    /// `POST /api/historian/lookup-smiles`.
    fn historian(&self, smiles: &str) -> History;

    /// `POST /api/scscore/call-sync`. Asked only when `max_scscore` is set.
    fn scscore(&self, smiles: &str) -> f64;

    /// The value function, which on the default path is `number_of_rings`:
    /// `int(Chem.MolFromSmiles(smiles).GetRingInfo().NumRings())`. Asked for
    /// **every** chemical the search creates, including terminal ones whose
    /// answer is then thrown away — so a recording has to cover them all.
    fn rings(&self, smiles: &str) -> usize;

    /// `Chem.MolToSmiles(Chem.MolFromSmiles(smiles), isomericSmiles=True)`.
    ///
    /// `None` for a molecule RDKit could not read. Upstream has **no guard**
    /// here — unlike MCTS, whose `canonicalize_smiles` returns `""` and whose
    /// caller skips the precursor — so an unreadable outcome is an exception
    /// out of RDKit. This crate reports [`Unsupported::Unreadable`].
    fn canonicalize(&self, smiles: &str) -> Option<String>;
}

/// Upstream's `BuildTreeOptions` default for the branching bound.
pub const DEFAULT_MAX_BRANCHING: usize = 25;
/// Upstream's default depth bound, counted in chemicals, with the target at 1.
pub const DEFAULT_MAX_DEPTH: usize = 5;
/// Upstream's `EnumeratePathsOptions.max_paths`.
pub const DEFAULT_MAX_PATHS: usize = 200;
/// Upstream's `BuildTreeOptions.max_trees`.
pub const DEFAULT_MAX_TREES: usize = 500;

/// The knobs, as upstream's `BuildTreeOptions` and `EnumeratePathsOptions`
/// spell the ones this crate implements.
///
/// `exploration_weight` is in upstream's `BuildTreeOptions` for this planner
/// too and is **never read** by its controller — it is MCTS's knob, left in
/// the shared options model. It is absent here rather than accepted and
/// ignored.
#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct Options {
    pub max_iterations: Option<u64>,
    pub max_chemicals: Option<usize>,
    pub max_reactions: Option<usize>,
    pub max_templates: Option<usize>,
    pub max_branching: usize,
    pub max_depth: usize,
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
    /// Upstream's `use_value_network`, **`false` by default**, which is what
    /// makes `number_of_rings` the value function on the reference path.
    /// `true` is refused: the network is its own component.
    pub use_value_network: bool,
    /// Upstream's `score_trees` / `cluster_trees`: refused, not ignored.
    pub score_trees: bool,
    pub cluster_trees: bool,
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
            use_value_network: false,
            score_trees: false,
            cluster_trees: false,
            max_elements: None,
            property_criteria: None,
        }
    }
}

impl Options {
    fn enumeration(&self) -> paths::Enumeration {
        paths::Enumeration {
            max_depth: self.max_depth,
            max_trees: self.max_trees,
            max_paths: self.max_paths,
            sorting_metric: self.sorting_metric,
            validate_paths: self.validate_paths,
        }
    }

    fn termination(&self) -> Termination<'_> {
        Termination {
            logic: &self.termination_logic,
            custom_buyables: &self.custom_buyables,
            max_ppg: self.max_ppg,
            max_scscore: self.max_scscore,
            min_history: self.min_history,
        }
    }

    /// Refuse what this crate does not do, before anything is explored.
    fn check(&self) -> Result<(), Unsupported> {
        if self.use_value_network {
            return Err(Unsupported::NotPorted("the value network"));
        }
        // `return_first` turns both of these off itself, so a request that
        // asks for both is one upstream serves without ever scoring anything.
        if self.score_trees && !self.return_first {
            return Err(Unsupported::NotPorted("scoring pathways (score_trees)"));
        }
        if self.cluster_trees && !self.return_first {
            return Err(Unsupported::NotPorted("clustering pathways (cluster_trees)"));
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
    pub nodes: Vec<Node>,
    /// The graph the answer is built from: `get_graph_from_tree`, which
    /// collapses the occurrence suffixes first. Load-bearing here, unlike in
    /// MCTS where the keys are already the SMILES.
    #[serde(skip)]
    pub graph: Tree,
    pub edges: Vec<Link>,
    pub routes: Vec<Route>,
    /// What the expander was asked, in the order it was asked.
    pub asked: Vec<String>,
    pub stats: Stats,
}

/// The counts upstream reports to its caller.
#[derive(Clone, Copy, Debug, PartialEq, serde::Serialize)]
pub struct Stats {
    pub total_iterations: u64,
    /// Unique chemicals: upstream counts a **set** of SMILES, so the
    /// occurrence suffixes do not inflate it.
    pub total_chemicals: usize,
    pub total_reactions: usize,
    /// `sum(out_degree(chem) for chem in self.chemicals)`, where
    /// `self.chemicals` holds bare SMILES — so this counts the reactions
    /// under the **first** occurrence of each chemical and ignores the rest.
    /// Upstream's quirk, and it works at all only because the first
    /// occurrence is the one keyed without a suffix.
    pub total_templates: usize,
    pub total_paths: usize,
    /// Which iteration first saw the target solved, if any. Upstream records
    /// a duration here; see [`Searched::payload`].
    pub first_path_iteration: Option<u64>,
}

impl Searched {
    /// The answer in upstream's own shape: `{"uds": …, "stats": …}`, so that
    /// `verify/askcos_verify/trees.py` reads this arm and upstream's with one
    /// reader. A difference cannot then be the reader's.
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
                "node_dict": paths::node_dict(&self.graph),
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
                // Upstream reports `first_path_time`, a duration, which is a
                // property of the machine. An iteration number is the same
                // fact about the search with the machine left out, and
                // `trees.py` claims neither.
                "first_path_iteration": self.stats.first_path_iteration,
            },
        })
    }
}

/// One Retro\* search over one target.
pub struct Search<'a, C: Callees> {
    callees: &'a C,
    options: Options,
    tree: Tree,
    target: String,
    /// Upstream's `self.chemicals` and `self.reactions`: **sets** of bare
    /// SMILES, where MCTS keeps append-ordered lists. Modelled as ordered
    /// vectors of unique entries, because the counts come off them and
    /// `num_total_reactions` iterates them.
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

    /// Build the tree and enumerate the routes: `get_buyable_paths`.
    pub fn run(mut self, target: &str) -> Result<Searched, Unsupported> {
        self.options.check()?;
        self.target = match self.callees.canonicalize(target) {
            Some(smiles) if !smiles.is_empty() => smiles,
            _ => return Err(Unsupported::Unreadable(target.to_string())),
        };
        self.initialize()?;
        self.build_tree()?;

        // Both the routes and the answer's graph come off the *collapsed*
        // tree: `enumerate_paths` passes `collapse_tree(self.tree)` and
        // `get_graph_from_tree` collapses too.
        let collapsed = self.tree.collapse();
        let enumerated = paths::enumerate(&collapsed, &self.target, &self.options.enumeration())?;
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
            nodes: collapsed.nodes().map(|(_, node)| node.clone()).collect(),
            edges: collapsed
                .edges()
                .into_iter()
                .map(|(source, target)| Link { source, target })
                .collect(),
            graph: collapsed,
            routes: enumerated.routes,
            asked: self.asked.clone(),
            stats,
        })
    }

    fn initialize(&mut self) -> Result<(), Unsupported> {
        let target = self.target.clone();
        let key = self.create_chemical_node(&target)?;
        let node = self.tree.node_mut(&key);
        // Upstream overwrites four of the attributes it just set, so a search
        // for something purchasable still searches. `min_depth` starts at
        // **1** here, where MCTS starts it at 0.
        node.terminal = Some(false);
        node.solved = false;
        node.done = false;
        node.min_depth = 1.0;
        Ok(())
    }

    /// `create_chemical_node`: price, history, value, terminal test, node.
    ///
    /// Always creates a **new** node, under the next free occurrence key — so
    /// the pricer, the historian and the value function are asked about a
    /// chemical once per occurrence, not once per chemical.
    fn create_chemical_node(&mut self, smiles: &str) -> Result<String, Unsupported> {
        let priced = self.callees.price(smiles);
        let history = self.callees.historian(smiles);
        let terminal = self.options.termination().met(
            smiles,
            priced.ppg,
            history,
            |one| self.callees.scscore(one),
        );
        // Asked for unconditionally, including for a terminal chemical whose
        // answer is then discarded — which is why a recording has to cover
        // every chemical and not just the unsolved ones.
        let rings = self.callees.rings(smiles) as f64;

        if !self.chemicals.iter().any(|seen| seen == smiles) {
            self.chemicals.push(smiles.to_string());
        }
        let key = self.tree.next_key(smiles);
        let mut node = Node::chemical(
            smiles.to_string(),
            history,
            priced.ppg,
            priced.properties.clone().unwrap_or(serde_json::Value::Null),
            terminal,
        );
        // Retro*'s own bookkeeping, in place of MCTS's visit counts.
        node.vm = if terminal { 0.0 } else { rings };
        node.rn = Some(node.vm);
        node.vt = None;
        // `min_depth` is `None` upstream until `_expand` sets it; nothing
        // reads it before then.
        node.min_depth = f64::NAN;
        self.tree.add_node(&key, node);
        Ok(key)
    }

    fn create_reaction_node(
        &mut self,
        smiles: &str,
        precursor_smiles: &str,
        result: &Expansion,
    ) -> String {
        if !self.reactions.iter().any(|seen| seen == smiles) {
            self.reactions.push(smiles.to_string());
        }
        let key = self.tree.next_key(smiles);
        let mut node = Node::reaction(
            smiles.to_string(),
            precursor_smiles.to_string(),
            result.average_model_score,
            result.reaction_properties.plausibility,
            result.precursor_rank,
            result.precursor_score,
            result.model_metadata.clone(),
            result.precursor_properties.clone(),
            serde_json::to_value(&result.reaction_properties).unwrap_or(serde_json::Value::Null),
        );
        node.vt = None;
        node.rn = None;
        self.tree.add_node(&key, node);
        key
    }

    /// Whether the search is finished: the target is done, or a bound is hit.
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

    fn build_tree(&mut self) -> Result<(), Unsupported> {
        while !self.done() {
            let Some(next) = self.select() else {
                // Nothing left on the frontier: fully expanded.
                break;
            };
            self.expand(&next)?;
            self.update(&next);
            self.iterations += 1;
            if self.first_path_iteration.is_none() && self.tree.node(&self.target).solved {
                self.first_path_iteration = Some(self.iterations);
                if self.options.return_first {
                    break;
                }
            }
        }
        Ok(())
    }

    /// `_select`: the cheapest unexpanded chemical anywhere in the tree.
    ///
    /// No walk down from the root, which is the structural difference from
    /// MCTS: with every `Vt(m|T)` kept up to date, the frontier can be read
    /// directly. Ties go to whichever node was created first, because
    /// upstream's `sorted` is stable over `self.tree.nodes`' insertion order.
    fn select(&self) -> Option<String> {
        if self.tree.len() == 1 {
            // Force-expand the target, which has no parent to read a `Vt`
            // off. Upstream's comment calls this "more idiot-proof".
            return Some(self.target.clone());
        }
        let mut frontier: Vec<(&String, Option<f64>)> = Vec::new();
        for (key, node) in self.tree.nodes() {
            if node.kind != Kind::Chemical {
                continue;
            }
            if node.terminal == Some(true) || node.expanded || node.done {
                continue;
            }
            // Upstream's `next(self.tree.predecessors(...))`, which raises if
            // a chemical has no parent. Only the target has none, and it is
            // skipped above once expanded.
            let parent = self.tree.predecessors(key).first()?;
            frontier.push((key, self.tree.node(parent).vt));
        }
        if frontier.is_empty() {
            return None;
        }
        // Ascending by `Vt`, stably. A `None` cannot occur — every reaction
        // gets a `Vt` when it is created — and upstream's sort would raise a
        // TypeError on one rather than ordering it, so it sorts last here and
        // changes nothing.
        frontier.sort_by(|a, b| match (a.1, b.1) {
            (Some(left), Some(right)) => {
                left.partial_cmp(&right).unwrap_or(std::cmp::Ordering::Equal)
            }
            (None, Some(_)) => std::cmp::Ordering::Greater,
            (Some(_), None) => std::cmp::Ordering::Less,
            (None, None) => std::cmp::Ordering::Equal,
        });
        Some(frontier[0].0.clone())
    }

    /// `_get_ancestors`: the chemicals between a node and the target.
    ///
    /// Walks **first** predecessors, as MCTS's does. In this tree every
    /// chemical has exactly one parent, so unlike MCTS's version there is no
    /// ambiguity about which path it walks.
    fn ancestors(&self, key: &str) -> Vec<String> {
        let mut out = vec![self.tree.node(key).smiles.clone()];
        let mut at = key.to_string();
        while self.tree.node(&at).smiles != self.target {
            let Some(parent) = self.tree.predecessors(&at).first().cloned() else {
                break;
            };
            let Some(grandparent) = self.tree.predecessors(&parent).first().cloned() else {
                break;
            };
            at = grandparent;
            let smiles = self.tree.node(&at).smiles.clone();
            if out.iter().any(|seen| *seen == smiles) {
                break;
            }
            out.push(smiles);
        }
        out
    }

    /// `_expand`: one expansion, the nodes it adds, and Retro\*'s Algorithm 2
    /// lines 1 to 5.
    fn expand(&mut self, next: &str) -> Result<(), Unsupported> {
        let smiles = self.tree.node(next).smiles.clone();
        let parent = if smiles == self.target {
            None
        } else {
            self.tree.predecessors(next).first().cloned()
        };

        let results = self.callees.expand_one(&smiles);
        self.asked.push(smiles.clone());
        if results.is_empty() {
            // Note what upstream does *not* do here: it returns without
            // setting `expanded`. The node is taken off the frontier by
            // `_update` instead, which finds no successors and marks it done.
            return Ok(());
        }

        let ancestors = self.ancestors(next);

        for result in &results {
            let precursor_smiles = match self.callees.canonicalize(&result.outcome) {
                Some(smiles) if !smiles.is_empty() => smiles,
                // Upstream has no guard: `Chem.MolToSmiles(None)` raises.
                _ => return Err(Unsupported::Unreadable(result.outcome.clone())),
            };
            let reaction_smiles = result.reaction_properties.canonical_reaction_smiles.clone();
            let reactants: Vec<String> =
                precursor_smiles.split('.').map(str::to_string).collect();
            if reactants
                .iter()
                .any(|reactant| ancestors.iter().any(|up| up == reactant))
            {
                continue;
            }

            let reaction = self.create_reaction_node(&reaction_smiles, &precursor_smiles, result);
            self.tree.add_edge(next, &reaction);

            let depth = self.tree.node(next).min_depth + 1.0;
            for reactant in &reactants {
                let chemical = self.create_chemical_node(reactant)?;
                let node = self.tree.node_mut(&chemical);
                node.min_depth = depth;
                // The depth bound is enforced here rather than in selection:
                // a chemical at `max_depth` is finished the moment it is
                // created, so it never joins the frontier.
                if depth >= self.options.max_depth as f64 {
                    node.done = true;
                }
                self.tree.add_edge(&reaction, &chemical);
            }

            // Algorithm 2 line 4: the reaction's cost plus its precursors'.
            // `cost = 1.0 - score`, not upstream's commented-out
            // `-log(clip(score, 1e-3, 1))`.
            let score = self.tree.node(&reaction).rxn_score_from_model.unwrap_or(0.0);
            let below: f64 = self
                .tree
                .successors(&reaction)
                .iter()
                .map(|c| self.tree.node(c).rn.unwrap_or(0.0))
                .sum();
            let solved = self
                .tree
                .successors(&reaction)
                .iter()
                .all(|c| self.tree.node(c).solved);
            let rn = (1.0 - score) + below;
            {
                let node = self.tree.node_mut(&reaction);
                node.rn = Some(rn);
                node.solved = solved;
            }

            // Algorithm 2 line 5.
            let vt = match &parent {
                Some(parent) => {
                    self.tree.node(parent).vt.unwrap_or(0.0)
                        - self.tree.node(next).rn.unwrap_or(0.0)
                        + rn
                }
                // A reaction directly under the root gets its own cost.
                None => rn,
            };
            self.tree.node_mut(&reaction).vt = Some(vt);
        }

        let solved = self
            .tree
            .successors(next)
            .iter()
            .any(|r| self.tree.node(r).solved);
        let node = self.tree.node_mut(next);
        node.expanded = true;
        node.solved = solved;
        Ok(())
    }

    /// `_update`: Retro\*'s Algorithm 2 lines 6 to 21.
    ///
    /// A new reaction number for the expanded chemical propagates up: to its
    /// parent reaction, to that reaction's other children (and their whole
    /// subtrees, see [`Search::update_sibling`]), and on up until the change
    /// stops mattering or the target is reached.
    fn update(&mut self, next: &str) {
        let mut cheapest: Option<f64> = None;
        for child in self.tree.successors(next) {
            let rn = self.tree.node(child).rn.unwrap_or(f64::INFINITY);
            cheapest = Some(match cheapest {
                None => rn,
                Some(held) => held.min(rn),
            });
        }
        let Some(new_rn) = cheapest else {
            // Upstream catches the `ValueError` from `min()` of an empty
            // sequence: nothing was added, so the node is done and nothing
            // else is updated. This is also where a dead end — an expansion
            // that answered nothing — is taken off the frontier, since
            // `_expand` returned without setting `expanded`.
            self.tree.node_mut(next).done = true;
            return;
        };

        let mut delta = new_rn - self.tree.node(next).rn.unwrap_or(0.0);
        self.tree.node_mut(next).rn = Some(new_rn);
        let mut current = next.to_string();

        while delta != 0.0 && current != self.target {
            let Some(reaction) = self.tree.predecessors(&current).first().cloned() else {
                break;
            };
            let solved = self
                .tree
                .successors(&reaction)
                .iter()
                .all(|c| self.tree.node(c).solved);
            {
                let node = self.tree.node_mut(&reaction);
                node.solved = solved;
                node.rn = Some(node.rn.unwrap_or(0.0) + delta);
                node.vt = Some(node.vt.unwrap_or(0.0) + delta);
            }
            for sibling in self.tree.successors(&reaction).to_vec() {
                if sibling != current {
                    self.update_sibling(&sibling, delta);
                }
            }

            let Some(parent) = self.tree.predecessors(&reaction).first().cloned() else {
                break;
            };
            current = parent;
            let solved = self
                .tree
                .successors(&current)
                .iter()
                .any(|r| self.tree.node(r).solved);
            let finished = self
                .tree
                .successors(&current)
                .iter()
                .filter(|r| self.is_reaction_done(r))
                .count();
            let node = self.tree.node(&current);
            // Three ways to be finished, and the middle one is **live** here
            // where MCTS has it commented out. The third has no
            // `min(max_branching, out_degree)` either, so a chemical with no
            // reactions is *not* finished by it — again unlike MCTS.
            let done = node.done
                || node.min_depth >= self.options.max_depth as f64
                || finished >= self.options.max_branching;
            let node = self.tree.node_mut(&current);
            node.solved = solved;
            node.done = done;

            delta = 0.0;
            let reaction_rn = self.tree.node(&reaction).rn.unwrap_or(0.0);
            let current_rn = self.tree.node(&current).rn.unwrap_or(0.0);
            if reaction_rn < current_rn {
                delta = reaction_rn - current_rn;
                self.tree.node_mut(&current).rn = Some(reaction_rn);
            }
        }
    }

    /// `_update_sibling`: Algorithm 3. Shift a subtree's reaction numbers.
    ///
    /// Terminates because the graph is a tree: every occurrence of a chemical
    /// is its own node, so there is no cycle for the recursion to follow.
    fn update_sibling(&mut self, chemical: &str, delta: f64) {
        {
            let node = self.tree.node_mut(chemical);
            node.rn = Some(node.rn.unwrap_or(0.0) + delta);
        }
        for reaction in self.tree.successors(chemical).to_vec() {
            for below in self.tree.successors(&reaction).to_vec() {
                self.update_sibling(&below, delta);
            }
        }
    }

    /// `is_reaction_done`: every precursor finished.
    fn is_reaction_done(&self, key: &str) -> bool {
        self.tree
            .successors(key)
            .iter()
            .all(|c| self.tree.node(c).done)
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
