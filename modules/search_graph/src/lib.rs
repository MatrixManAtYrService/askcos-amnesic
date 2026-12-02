//! The graph two retrosynthetic searches share, and the routes read off it.
//!
//! # Why this is a crate of its own
//!
//! Upstream ships `utils.py` **twice**: once in `tree_search/mcts` and once in
//! `tree_search/retro_star`, and at the pins this repository tracks the two
//! files are identical but for a trailing space in a comment. Everything in
//! them is shared — `is_terminal`, `prune`, `get_paths`, `sort_paths`,
//! `clean_json`, `get_graph_from_tree` — because enumerating routes from an
//! explored graph does not depend on how the graph was explored.
//!
//! Two copies in Python could drift. One crate here cannot, and neither
//! search depends on the other: `mcts` and `retro_star` both depend on this,
//! which is what the dependency actually is. A port where one search imported
//! the other's path enumeration would be reporting a relationship that does
//! not exist upstream.
//!
//! What is *not* here is anything either search decides for itself: selection,
//! expansion and value propagation differ completely between MCTS's
//! upper-confidence walk and Retro\*'s reaction-number updates.
//!
//! # The two shapes of graph this has to serve
//!
//! MCTS keys its nodes on the SMILES, so a chemical reached by two reactions
//! is **one node** and the graph is a DAG. Retro\* keys them on the SMILES
//! with a `_1`, `_2` … suffix per repeat occurrence, so the same chemical is
//! several nodes and the graph is a tree — and then
//! [`Tree::collapse`] merges them back before the routes are read off, which
//! is upstream's `collapse_tree`. So a node's key and its SMILES are separate
//! things here, and in MCTS's case they happen to be equal.

pub mod paths;
pub mod tree;

pub use paths::{node_dict, prune, Enumeration, Link, Route, RouteNode, Sorting};
pub use tree::{History, Kind, Node, Tree};

use std::fmt;

/// A request a search will not answer. Refused, never approximated.
///
/// Shared because both searches refuse the same kinds of thing — a branch
/// that needs a component the port is not, and a bound that is not a function
/// of the input — and because `paths` raises one of them itself.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Unsupported {
    /// A branch of upstream that needs a component this crate is not.
    NotPorted(&'static str),
    /// No bound that is a function of the input. Upstream would fall back on
    /// the wall clock, which is a property of the machine and not the request.
    Unbounded,
    /// A reaction node with no precursors reached path enumeration, where
    /// upstream reads `nodes[v]["terminal"]` on it and raises `KeyError`.
    ReactionWithoutPrecursors(String),
    /// RDKit could not read a SMILES at a place where upstream has no guard
    /// and raises. Reported rather than crashed, so a recording that contains
    /// one is refused instead of being silently compared.
    Unreadable(String),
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
            Unsupported::Unreadable(smiles) => write!(
                f,
                "RDKit cannot read {smiles:?}, and upstream raises here rather \
                 than skipping it"
            ),
        }
    }
}

/// What a chemical's price lookup answered: `(ppg, properties)`.
///
/// `0.0` means not purchasable — upstream's own convention, and the same
/// `0.0` its pricer returns for a service it could not reach.
#[derive(Clone, Debug, Default, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct Price {
    pub ppg: f64,
    /// `None` when the pricer found nothing, which is what upstream hands to
    /// `is_terminal` as `properties`.
    #[serde(default)]
    pub properties: Option<serde_json::Value>,
}

/// A chemical is popular enough to stop at: upstream's `min_history`.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct MinHistory {
    pub as_reactant: i64,
    pub as_product: i64,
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

/// When a chemical stops the search: upstream's `termination_logic`.
///
/// Upstream's expression is
/// `bool(or) and any(or) or bool(and) and all(and)`, so an empty list on one
/// side contributes nothing and an absent key the same. Both are modelled in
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

/// Everything `is_terminal` reads apart from the chemical itself.
#[derive(Clone, Debug, PartialEq)]
pub struct Termination<'a> {
    pub logic: &'a TerminationLogic,
    pub custom_buyables: &'a [String],
    pub max_ppg: Option<f64>,
    pub max_scscore: Option<f64>,
    pub min_history: Option<MinHistory>,
}

impl Termination<'_> {
    /// `utils.is_terminal`, with the criteria this port implements.
    ///
    /// The shape is upstream's expression and not a simplification of it, so
    /// an empty criteria list on one side contributes nothing at all and with
    /// both empty nothing is ever terminal.
    ///
    /// `scscore` is a closure because it is the one criterion that costs a
    /// call, and upstream only makes it when `max_scscore` is set.
    pub fn met(
        &self,
        smiles: &str,
        ppg: f64,
        history: History,
        mut scscore: impl FnMut(&str) -> f64,
    ) -> bool {
        let mut one = |criterion: &Criterion| -> bool {
            match criterion {
                Criterion::Buyable => {
                    // `bool(ppg)`: a price of exactly zero is "not for sale",
                    // and a *negative* price is for sale.
                    ppg != 0.0 || self.custom_buyables.iter().any(|named| named == smiles)
                }
                Criterion::MaxPpg => match self.max_ppg {
                    // Upstream's own test, and note that it is `0 < ppg`
                    // rather than `bool(ppg)`: here a negative price is not
                    // purchasable. The two criteria disagree about the sign.
                    Some(limit) => ppg > 0.0 && ppg <= limit,
                    None => true,
                },
                Criterion::MaxScscore => match self.max_scscore {
                    Some(limit) => scscore(smiles) <= limit,
                    None => true,
                },
                Criterion::MinHistory => match self.min_history {
                    Some(wanted) => {
                        history.as_reactant >= wanted.as_reactant
                            || history.as_product >= wanted.as_product
                    }
                    None => true,
                },
            }
        };
        (!self.logic.any_of.is_empty() && self.logic.any_of.iter().any(&mut one))
            || (!self.logic.all_of.is_empty() && self.logic.all_of.iter().all(&mut one))
    }
}

/// Python's truthiness, for the places upstream tests a JSON value with `if`.
pub fn truthy(value: &serde_json::Value) -> bool {
    match value {
        serde_json::Value::Null => false,
        serde_json::Value::Bool(flag) => *flag,
        serde_json::Value::Number(number) => number.as_f64().map(|n| n != 0.0).unwrap_or(true),
        serde_json::Value::String(text) => !text.is_empty(),
        serde_json::Value::Array(items) => !items.is_empty(),
        serde_json::Value::Object(fields) => !fields.is_empty(),
    }
}
