//! `forward_predictor/wldn5`: the product of a reaction, from its reactants.
//!
//! A rewrite of upstream's `wln` package and of `template_free.py`, which is
//! what its service answers `/wldn5_predict` from, and so what the gateway's
//! forward controller answers from when it is asked with its default
//! backend: the frontend's Product Prediction tab, and "Predict with
//! conditions" beside a recommended condition.
//!
//! Two networks and a search between them (Coley et al., Chem. Sci. 2019):
//!
//! ```text
//!   classifier   every pair of atoms, five scores: no bond, single, double,
//!                triple, aromatic. The eighty best are kept.
//!   enumeration  the sixteen best of those that are changes; every set of
//!                one to five of them that is connected and that the
//!                valences allow, 1500 at most. Each is a candidate product.
//!   ranker       one score a candidate, from the difference between its
//!                graph and the reactants'. The hundred best are written out
//!                as molecules, the same ones merged, and the rest ranked.
//! ```
//!
//! The networks are ported and not converted, for fast_filter's reasons and
//! one of this model's own: upstream hands the ranker every candidate at
//! once, each a whole copy of the molecule, which a server has the memory
//! for and a tab does not. Here a candidate is scored on its own. The
//! layers are in `nix/weights/convert_wldn5.py`, read off the SavedModels'
//! graphs.
//!
//! Chemistry stays outside, as everywhere, and here there is a lot of it:
//! `nix/chem/forward.cpp` reads the molecule into a [`Graph`] before any of
//! this, and writes each candidate's bond changes out as molecules after
//! it. What is here is everything between, and the service's bookkeeping.
//!
//! Where upstream's behaviour is surprising it is reproduced, and marked
//! `UPSTREAM QUIRK`:
//!
//! - **the valence check never counts the bonds an atom already has.** The
//!   enumeration means to give an atom back the valence of a reactant bond
//!   that a proposed change replaces, and looks the bond up among the
//!   proposed changes to know; the proposed changes are four numbers each
//!   and the bond is two, so the lookup never finds one.
//! - **a bond is compared with a bond order by number.** Which of a
//!   candidate's bonds are changes is decided by comparing the reactants'
//!   bond *type index* (aromatic is 4) with the candidate's bond *order*
//!   (aromatic is 1.5), so an aromatic bond that a candidate leaves alone is
//!   written as a change to aromatic. It changes nothing in the molecule
//!   and it does decide which reactants the editing is handed.
//! - **fewer than four atoms is an error.** The classifier's eighty best are
//!   asked for whatever it scored, and three atoms are 45 scores.
//! - **what counts as a reactant is its spelling.** The service drops, from
//!   a candidate, the molecules the request named; it compares canonical
//!   SMILES with the request's own text, so a reactant spelled another way
//!   is not dropped, and the same request spelled two ways is answered with
//!   different lists.
//!
//! What bounds equivalence: the networks are f32 and TensorFlow sums them
//! through Eigen, in its own order, and the classifier's scores are in the
//! thousands. Both the eighty best and the hundred best are decisions, so
//! two candidates closer than that noise could be taken in the other order
//! by the other side (`docs/equivalence/forward_wldn5.md`).

use std::collections::{BTreeMap, BTreeSet, HashMap};

use serde::{Deserialize, Serialize};

#[cfg(target_arch = "wasm32")]
mod wasm;

#[cfg(test)]
mod tests;

/// `gen_cand_single`'s `nk`: how many of the classifier's scores are kept.
pub const KEPT: usize = 80;
/// `WLNCandidateRanker`'s `core_size`: how many bond changes are combined.
pub const CORE_SIZE: usize = 16;
/// `smiles2graph`'s `kmax`: the most bond changes in one candidate.
pub const CHANGES_MOST: usize = 5;
/// `WLNCandidateRanker`'s `cutoff`: the most candidates ranked.
pub const CUTOFF: usize = 1500;
/// `WLNForwardPredictor.predict`'s `top_n`: the most candidates written out.
pub const TOP_N: usize = 100;
/// `max_nb`: the most neighbours an atom has room for.
pub const NEIGHBOURS: usize = 10;

const CORE_ATOM: usize = 82;
const CORE_BOND: usize = 6;
const BINARY: usize = 11;
const RANK_ATOM: usize = 89;
const RANK_BOND: usize = 5;
/// `BOND_INDEX_TO_ORDER`: what each of the classifier's five scores means.
const ORDERS: [f64; 5] = [0.0, 1.0, 2.0, 3.0, 1.5];

// `flags` of a [`Graph`]'s atom.
const IS_C: u8 = 1;
const IS_C2_OF_PYRIDINE: u8 = 2;
const IS_N: u8 = 4;
const IS_P: u8 = 8;
const IS_S: u8 = 16;
const IS_O: u8 = 32;

/// A molecule as upstream's two `smiles2graph`s read it, which is the work
/// of `nix/chem/forward.cpp`. Atoms are numbered by their atom map less one.
#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Graph {
    /// The reactants with every atom mapped: `set_map`'s answer.
    pub mapped: String,
    pub atoms: usize,
    /// The classifier's features of each atom, 82 an atom.
    pub core_atoms: Vec<f32>,
    /// And of each bond, 6 a bond; one row of zeros where there is no bond.
    pub core_bonds: Vec<f32>,
    /// The ranker's features, 89 an atom and 5 a bond.
    pub rank_atoms: Vec<f32>,
    pub rank_bonds: Vec<f32>,
    /// Each bond's two atoms, in the order RDKit holds the bonds.
    pub ends: Vec<usize>,
    /// Each bond's type as an index into upstream's `BOND_TYPES`: 1 single,
    /// 2 double, 3 triple, 4 aromatic.
    pub kinds: Vec<u8>,
    pub rings: Vec<u8>,
    /// What each atom has free before any change: its hydrogens and the size
    /// of its charge, and one more, less its charge, for N and P.
    pub free: Vec<f64>,
    pub flags: Vec<u8>,
    /// Which of the dot-separated molecules each atom is in.
    pub component: Vec<usize>,
    pub components: usize,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
pub struct TensorShape(pub String, pub String, pub String, pub usize, pub usize, pub bool);

#[derive(Debug, Clone, Deserialize, Serialize)]
pub struct Meta {
    pub models: Vec<String>,
    /// model, part (`core` or `rank`), name, rows, columns, whether a bias
    /// follows: in the order `weights.bin` holds them.
    pub tensors: Vec<TensorShape>,
    pub elements: Vec<String>,
    pub max_neighbours: usize,
    pub core_atom_features: usize,
    pub core_bond_features: usize,
    pub binary_features: usize,
    pub rank_atom_features: usize,
    pub rank_bond_features: usize,
    pub bond_orders: Vec<f64>,
}

#[derive(Debug)]
pub enum Error {
    Size { got: usize, want: usize },
    Shape(String),
    Model(String),
    Graph(String),
    /// UPSTREAM QUIRK: fewer than four atoms.
    Few { atoms: usize },
    /// An atom was given an eleventh neighbour, which upstream has no room
    /// for either: it raises.
    Crowded { atom: usize },
    /// No set of bond changes was both connected and allowed.
    Nothing,
    /// A product RDKit wrote and could not read back to weigh: upstream
    /// weighs `None`, which raises.
    Unweighed(String),
    Meta(String),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Size { got, want } => write!(f, "weights are {got} floats, meta says {want}"),
            Error::Shape(m) => write!(f, "not upstream's architecture: {m}"),
            Error::Model(m) => write!(f, "no model named {m:?}"),
            Error::Graph(m) => write!(f, "not a molecule's graph: {m}"),
            Error::Few { atoms } => write!(
                f,
                "{atoms} atoms: the classifier keeps its {KEPT} best scores, and scores {} for these",
                atoms * atoms * ORDERS.len()
            ),
            Error::Crowded { atom } => {
                write!(f, "atom {atom} would have more than {NEIGHBOURS} neighbours")
            }
            Error::Nothing => write!(f, "no bond change the classifier proposed is allowed"),
            Error::Unweighed(smiles) => write!(f, "the product {smiles} cannot be read back to be weighed"),
            Error::Meta(m) => write!(f, "bad meta.json: {m}"),
        }
    }
}

impl std::error::Error for Error {}

// -- arithmetic -------------------------------------------------------------------

/// One kernel, `(rows, columns)` row-major, and its bias where it has one.
struct Dense {
    rows: usize,
    columns: usize,
    weight: Vec<f32>,
    bias: Option<Vec<f32>>,
}

/// `out += x @ W[from..from + x.len()]`, a row of `x` at a time. Zeros are
/// stepped over: a one-hot input is nearly all of them, and so is half of
/// anything that came through a ReLU.
///
/// This loop is nearly all of a request's time, and the workspace's wasm is
/// built without SIMD, where it ran ten times slower than natively. So it
/// alone is compiled with it: every browser that runs the rest of the page
/// has had it since 2021.
#[cfg_attr(target_arch = "wasm32", target_feature(enable = "simd128"))]
#[cfg_attr(not(target_arch = "wasm32"), inline)]
fn accumulate(out: &mut [f32], x: &[f32], weight: &[f32], from: usize, columns: usize) {
    for (k, &value) in x.iter().enumerate() {
        if value == 0.0 {
            continue;
        }
        let row = &weight[(from + k) * columns..(from + k + 1) * columns];
        for (o, w) in out.iter_mut().zip(row) {
            *o += value * w;
        }
    }
}

impl Dense {
    /// `x @ W[from..]` for `count` rows of `x`, each `width` wide: no bias.
    fn rows_of(&self, x: &[f32], width: usize, from: usize) -> Vec<f32> {
        let count = x.len() / width;
        let mut out = vec![0f32; count * self.columns];
        for (row, input) in out.chunks_exact_mut(self.columns).zip(x.chunks_exact(width)) {
            accumulate(row, input, &self.weight, from, self.columns);
        }
        out
    }

    fn bias(&self) -> &[f32] {
        self.bias.as_deref().expect("a layer that has a bias")
    }
}

fn relu(values: &mut [f32]) {
    for value in values {
        if *value < 0.0 {
            *value = 0.0;
        }
    }
}

fn add(into: &mut [f32], other: &[f32]) {
    for (a, b) in into.iter_mut().zip(other) {
        *a += b;
    }
}

struct Core {
    atom: Dense,
    nei_atom: Dense,
    nei_bond: Dense,
    own: Dense,
    label_nei: Dense,
    label: Dense,
    att_atom: Dense,
    att_bin: Dense,
    att_score: Dense,
    pair_atom: Dense,
    pair_bin: Dense,
    pair_ctx: Dense,
    score: Dense,
}

struct Rank {
    atom: Dense,
    label_nei: Dense,
    label: Dense,
    diff_nei: Dense,
    diff: Dense,
    hidden: Dense,
    score: Dense,
}

struct Model {
    core: Core,
    rank: Rank,
}

/// The tensors each part must have, in order: name, rows, columns, bias.
const CORE_TENSORS: [(&str, usize, usize, bool); 13] = [
    ("atom", CORE_ATOM, 300, false),
    ("nei_atom", 300, 300, false),
    ("nei_bond", CORE_BOND, 300, false),
    ("self", 300, 300, false),
    ("label_nei", 300 + CORE_BOND, 300, true),
    ("label", 600, 300, true),
    ("att_atom", 300, 300, false),
    ("att_bin", BINARY, 300, true),
    ("att_score", 300, 1, true),
    ("pair_atom", 300, 300, false),
    ("pair_bin", BINARY, 300, false),
    ("pair_ctx", 300, 300, true),
    ("score", 300, ORDERS.len(), true),
];
const RANK_TENSORS: [(&str, usize, usize, bool); 7] = [
    ("atom", RANK_ATOM, 500, false),
    ("label_nei", 500 + RANK_BOND, 500, true),
    ("label", 1000, 500, true),
    ("diff_nei", 500 + RANK_BOND, 500, true),
    ("diff", 1000, 500, true),
    ("hidden", 500, 500, true),
    ("score", 500, 1, true),
];

/// A bond the classifier proposed: its atoms, lower first, the order it
/// would have (0 is no bond), and the classifier's score of that.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Bond(pub usize, pub usize, pub f64, pub f64);

/// A candidate the ranker chose to have written out.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Picked {
    /// Which of the candidates, in the order they were enumerated.
    pub candidate: usize,
    /// The bonds to change: two atoms and the new bond's index into
    /// upstream's `BOND_TYPES` (0 removes it).
    pub edits: Vec<(usize, usize, u8)>,
    pub score: f32,
}

/// `enumerate_outcomes`'s answer: one distinct set of product molecules.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Outcome {
    pub rank: usize,
    /// A set, which upstream joins in an order of its own; sorted here.
    pub smiles: Vec<String>,
    pub score: f64,
    pub prob: f64,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Named {
    pub smiles: String,
    pub template_ids: Vec<i64>,
    pub num_examples: i64,
}

/// One row of the service's answer. The fields are in upstream's order.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Answer {
    pub rank: usize,
    pub outcome: Named,
    pub score: f64,
    pub prob: f64,
    pub mol_wt: f64,
}

pub struct Predictor {
    models: BTreeMap<String, Model>,
}

/// One candidate's graph: for each atom, its neighbours and the features of
/// the bond to each, in the order upstream fills its arrays.
type Neighbours = Vec<Vec<(usize, [f32; RANK_BOND])>>;

/// What the enumeration leaves for the ranker.
pub struct Enumerated {
    /// Each candidate's bond changes, and after them the reactant bonds a
    /// proposed deletion would have removed and this candidate keeps: what
    /// upstream calls `conf`.
    pub configurations: Vec<Vec<Bond>>,
    reactants: Neighbours,
    candidates: Vec<Neighbours>,
}

impl Predictor {
    pub fn new(meta: &Meta, weights: Vec<f32>) -> Result<Self, Error> {
        if meta.max_neighbours != NEIGHBOURS
            || meta.core_atom_features != CORE_ATOM
            || meta.core_bond_features != CORE_BOND
            || meta.binary_features != BINARY
            || meta.rank_atom_features != RANK_ATOM
            || meta.rank_bond_features != RANK_BOND
            || meta.bond_orders != ORDERS
        {
            return Err(Error::Shape("upstream's feature widths or bond orders are not this port's".into()));
        }
        let want: usize = meta.tensors.iter().map(|t| t.3 * t.4 + if t.5 { t.4 } else { 0 }).sum();
        if weights.len() != want {
            return Err(Error::Size { got: weights.len(), want });
        }
        let mut at = 0;
        let mut listed = meta.tensors.iter();
        let mut take = |model: &str, part: &str, expected: &(&str, usize, usize, bool)| -> Result<Dense, Error> {
            let TensorShape(m, p, name, rows, columns, bias) =
                listed.next().ok_or_else(|| Error::Shape(format!("{model}/{part}/{} is missing", expected.0)))?;
            if m != model || p != part || (name.as_str(), *rows, *columns, *bias) != *expected {
                return Err(Error::Shape(format!(
                    "{m}/{p}/{name} {rows}x{columns} where {model}/{part}/{} {}x{} was expected",
                    expected.0, expected.1, expected.2
                )));
            }
            let weight = weights[at..at + rows * columns].to_vec();
            at += rows * columns;
            let bias = if *bias {
                at += columns;
                Some(weights[at - columns..at].to_vec())
            } else {
                None
            };
            Ok(Dense { rows: *rows, columns: *columns, weight, bias })
        };
        let mut models = BTreeMap::new();
        for name in &meta.models {
            let c = &CORE_TENSORS;
            let core = Core {
                atom: take(name, "core", &c[0])?,
                nei_atom: take(name, "core", &c[1])?,
                nei_bond: take(name, "core", &c[2])?,
                own: take(name, "core", &c[3])?,
                label_nei: take(name, "core", &c[4])?,
                label: take(name, "core", &c[5])?,
                att_atom: take(name, "core", &c[6])?,
                att_bin: take(name, "core", &c[7])?,
                att_score: take(name, "core", &c[8])?,
                pair_atom: take(name, "core", &c[9])?,
                pair_bin: take(name, "core", &c[10])?,
                pair_ctx: take(name, "core", &c[11])?,
                score: take(name, "core", &c[12])?,
            };
            let r = &RANK_TENSORS;
            let rank = Rank {
                atom: take(name, "rank", &r[0])?,
                label_nei: take(name, "rank", &r[1])?,
                label: take(name, "rank", &r[2])?,
                diff_nei: take(name, "rank", &r[3])?,
                diff: take(name, "rank", &r[4])?,
                hidden: take(name, "rank", &r[5])?,
                score: take(name, "rank", &r[6])?,
            };
            models.insert(name.clone(), Model { core, rank });
        }
        if listed.next().is_some() {
            return Err(Error::Shape("more tensors than the models named have".into()));
        }
        Ok(Predictor { models })
    }

    pub fn models(&self) -> Vec<&str> {
        self.models.keys().map(String::as_str).collect()
    }

    fn model(&self, name: &str) -> Result<&Model, Error> {
        self.models.get(name).ok_or_else(|| Error::Model(name.to_string()))
    }

    /// The classifier, and `gen_cand_single` over its scores: the bonds
    /// among the eighty best-scored that are written lower atom first.
    pub fn bonds(&self, model: &str, graph: &Graph) -> Result<Vec<Bond>, Error> {
        let scores = self.model(model)?.core.scores(graph)?;
        // UPSTREAM QUIRK: `tf.nn.top_k` of fewer scores than it is asked for
        // raises, and four atoms are the fewest with eighty.
        if scores.len() < KEPT {
            return Err(Error::Few { atoms: graph.atoms });
        }
        let n = graph.atoms;
        Ok(top(&scores, KEPT)
            .into_iter()
            .filter_map(|k| {
                let (x, y, order) = (k / ORDERS.len() / n, (k / ORDERS.len()) % n, k % ORDERS.len());
                (x < y).then(|| Bond(x, y, ORDERS[order], scores[k] as f64))
            })
            .collect())
    }

    /// The ranker's score of each candidate, in the order they were
    /// enumerated.
    pub fn scores(&self, model: &str, graph: &Graph, enumerated: &Enumerated) -> Result<Vec<f32>, Error> {
        Ok(self.model(model)?.rank.scores(graph, enumerated))
    }

    /// Everything between the two halves of the chemistry: the candidates
    /// the ranker would have written out, best first.
    pub fn rank(&self, model: &str, graph: &Graph) -> Result<Vec<Picked>, Error> {
        graph.check()?;
        let bonds = self.bonds(model, graph)?;
        let enumerated = enumerate(graph, &bonds)?;
        // Upstream hands the ranker the reactants and no candidate, and
        // what its graph makes of that is not an answer either way.
        if enumerated.configurations.is_empty() {
            return Err(Error::Nothing);
        }
        let scores = self.scores(model, graph, &enumerated)?;
        Ok(pick(graph, &enumerated, &scores))
    }
}

/// How much room each of the three cuts had: the score of the last kept
/// less the score of the first dropped, or nothing where nothing was
/// dropped. A molecule with a symmetry has proposals that score alike but
/// for the order they were summed in; where a cut falls among them, which
/// are kept is that rounding, upstream's as much as this port's, and the
/// candidates differ from there on. This is how a comparison knows.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct Margins {
    /// The eighty best of the classifier's scores.
    pub kept: Option<f64>,
    /// The sixteen best proposals that are changes.
    pub core: Option<f64>,
    /// The hundred best-ranked candidates.
    pub written: Option<f64>,
}

impl Predictor {
    pub fn margins(&self, model: &str, graph: &Graph) -> Result<Margins, Error> {
        graph.check()?;
        let scores = self.model(model)?.core.scores(graph)?;
        if scores.len() < KEPT {
            return Err(Error::Few { atoms: graph.atoms });
        }
        let best = top(&scores, KEPT + 1);
        let kept = (best.len() > KEPT).then(|| (scores[best[KEPT - 1]] - scores[best[KEPT]]) as f64);
        let bonds = self.bonds(model, graph)?;
        let had: HashMap<(usize, usize), f64> =
            graph.pairs().map(|(bond, pair)| (pair, if graph.kinds[bond] < 4 { graph.kinds[bond] as f64 } else { 1.5 })).collect();
        let changes: Vec<&Bond> = bonds.iter().filter(|Bond(x, y, t, _)| had.get(&(*x, *y)) != Some(t)).collect();
        let core = (changes.len() > CORE_SIZE).then(|| changes[CORE_SIZE - 1].3 - changes[CORE_SIZE].3);
        let enumerated = enumerate(graph, &bonds)?;
        let ranked = self.scores(model, graph, &enumerated)?;
        let order = top(&ranked, TOP_N + 1);
        let written = (order.len() > TOP_N).then(|| (ranked[order[TOP_N - 1]] - ranked[order[TOP_N]]) as f64);
        Ok(Margins { kept, core, written })
    }
}

impl Graph {
    fn check(&self) -> Result<(), Error> {
        let (n, bonds) = (self.atoms, self.kinds.len());
        let rows = bonds.max(1);
        let sized = self.core_atoms.len() == n * CORE_ATOM
            && self.rank_atoms.len() == n * RANK_ATOM
            && self.core_bonds.len() == rows * CORE_BOND
            && self.rank_bonds.len() == rows * RANK_BOND
            && self.ends.len() == bonds * 2
            && self.rings.len() == bonds
            && self.free.len() == n
            && self.flags.len() == n
            && self.component.len() == n;
        if !sized {
            return Err(Error::Graph("its arrays are not the sizes its atoms and bonds give".into()));
        }
        if self.ends.iter().any(|&atom| atom >= n) {
            return Err(Error::Graph("a bond names an atom that is not there".into()));
        }
        if self.kinds.iter().any(|&kind| !(1..=4).contains(&kind)) {
            return Err(Error::Graph("a bond is not single, double, triple or aromatic".into()));
        }
        Ok(())
    }

    /// Each bond with its atoms lower first, as upstream keys them.
    fn pairs(&self) -> impl Iterator<Item = (usize, (usize, usize))> + '_ {
        self.ends.chunks_exact(2).enumerate().map(|(bond, ends)| (bond, (ends[0].min(ends[1]), ends[0].max(ends[1]))))
    }
}

/// The indices of the `k` largest, largest first, and of equals the lower
/// index first: `tf.nn.top_k`.
fn top(scores: &[f32], k: usize) -> Vec<usize> {
    let mut order: Vec<usize> = (0..scores.len()).collect();
    order.sort_by(|&a, &b| scores[b].partial_cmp(&scores[a]).unwrap_or(std::cmp::Ordering::Equal).then(a.cmp(&b)));
    order.truncate(k);
    order
}

impl Core {
    /// Five scores for every ordered pair of atoms: `[(i * n + j) * 5 + order]`.
    fn scores(&self, graph: &Graph) -> Result<Vec<f32>, Error> {
        let n = graph.atoms;
        let width = self.atom.columns;

        // Each atom's neighbours and the bond to each, in bond order.
        let mut neighbours: Vec<Vec<(usize, usize)>> = vec![Vec::new(); n];
        for (bond, ends) in graph.ends.chunks_exact(2).enumerate() {
            for (atom, other) in [(ends[0], ends[1]), (ends[1], ends[0])] {
                if neighbours[atom].len() == NEIGHBOURS {
                    return Err(Error::Crowded { atom });
                }
                neighbours[atom].push((other, bond));
            }
        }

        // The WLN layer. What it hands on is the last round's `kernel`.
        let mut h = self.atom.rows_of(&graph.core_atoms, CORE_ATOM, 0);
        let bond_gate = self.nei_bond.rows_of(&graph.core_bonds, CORE_BOND, 0);
        let bond_label = self.label_nei.rows_of(&graph.core_bonds, CORE_BOND, width);
        let mut kernel = Vec::new();
        for _ in 0..3 {
            let gate = self.nei_atom.rows_of(&h, width, 0);
            let own = self.own.rows_of(&h, width, 0);
            let label = self.label_nei.rows_of(&h, width, 0);
            kernel = vec![0f32; n * width];
            let mut gathered = vec![0f32; n * width];
            let mut slot = vec![0f32; width];
            for atom in 0..n {
                let k = &mut kernel[atom * width..(atom + 1) * width];
                let g = &mut gathered[atom * width..(atom + 1) * width];
                for &(other, bond) in &neighbours[atom] {
                    let (a, b) = (&gate[other * width..(other + 1) * width], &bond_gate[bond * width..(bond + 1) * width]);
                    for ((k, a), b) in k.iter_mut().zip(a).zip(b) {
                        *k += a * b;
                    }
                    slot.copy_from_slice(&label[other * width..(other + 1) * width]);
                    add(&mut slot, &bond_label[bond * width..(bond + 1) * width]);
                    add(&mut slot, self.label_nei.bias());
                    relu(&mut slot);
                    add(g, &slot);
                }
                for (k, o) in k.iter_mut().zip(&own[atom * width..(atom + 1) * width]) {
                    *k *= o;
                }
            }
            let mut next = self.label.rows_of(&h, width, 0);
            add(&mut next, &self.label.rows_of(&gathered, width, width));
            for row in next.chunks_exact_mut(width) {
                add(row, self.label.bias());
            }
            relu(&mut next);
            h = next;
        }

        // What two atoms are to each other, which the attention and the
        // scores both read: a bond's features if they are bonded, and
        // whether they are in the same molecule.
        let mut bonded: HashMap<(usize, usize), usize> = HashMap::new();
        for (bond, ends) in graph.ends.chunks_exact(2).enumerate() {
            bonded.insert((ends[0], ends[1]), bond);
            bonded.insert((ends[1], ends[0]), bond);
        }
        let binary = |i: usize, j: usize| -> [f32; BINARY] {
            let mut f = [0f32; BINARY];
            if i == j {
                return f;
            }
            match bonded.get(&(i, j)) {
                Some(&bond) => f[1..1 + CORE_BOND].copy_from_slice(&graph.core_bonds[bond * CORE_BOND..(bond + 1) * CORE_BOND]),
                None => f[0] = 1.0,
            }
            let same = graph.component[i] == graph.component[j];
            f[7] = if same { 0.0 } else { 1.0 };
            f[8] = if same { 1.0 } else { 0.0 };
            f[9] = if graph.components == 1 { 1.0 } else { 0.0 };
            f[10] = if graph.components > 1 { 1.0 } else { 0.0 };
            f
        };

        // Attention: each atom's context is the other atoms' kernels, each
        // weighed by what the pair is.
        let att = self.att_atom.rows_of(&kernel, width, 0);
        let mut context = vec![0f32; n * width];
        let mut hidden = vec![0f32; width];
        for i in 0..n {
            for j in 0..n {
                hidden.copy_from_slice(&att[i * width..(i + 1) * width]);
                add(&mut hidden, &att[j * width..(j + 1) * width]);
                accumulate(&mut hidden, &binary(i, j), &self.att_bin.weight, 0, width);
                add(&mut hidden, self.att_bin.bias());
                relu(&mut hidden);
                let mut logit = [self.att_score.bias()[0]];
                accumulate(&mut logit, &hidden, &self.att_score.weight, 0, 1);
                let weight = 1.0 / (1.0 + (-logit[0]).exp());
                for (c, k) in context[i * width..(i + 1) * width].iter_mut().zip(&kernel[j * width..(j + 1) * width]) {
                    *c += weight * k;
                }
            }
        }

        let pair = self.pair_atom.rows_of(&kernel, width, 0);
        let ctx = self.pair_ctx.rows_of(&context, width, 0);
        let orders = ORDERS.len();
        let mut scores = vec![0f32; n * n * orders];
        // A pair's scores are the same either way round, and upstream's are
        // so to the bit: it adds the two atoms before anything else. That
        // matters, because the eighty best are taken lower index first among
        // equals, and the lower index of a pair is the one written lower
        // atom first, which is the one kept. So each pair is scored once.
        let mut both = vec![0f32; width];
        for i in 0..n {
            for j in i..n {
                hidden.copy_from_slice(&pair[i * width..(i + 1) * width]);
                add(&mut hidden, &pair[j * width..(j + 1) * width]);
                accumulate(&mut hidden, &binary(i, j), &self.pair_bin.weight, 0, width);
                both.copy_from_slice(&ctx[i * width..(i + 1) * width]);
                add(&mut both, &ctx[j * width..(j + 1) * width]);
                add(&mut hidden, &both);
                add(&mut hidden, self.pair_ctx.bias());
                relu(&mut hidden);
                let mut out = [0f32; ORDERS.len()];
                out.copy_from_slice(self.score.bias());
                accumulate(&mut out, &hidden, &self.score.weight, 0, orders);
                scores[(i * n + j) * orders..(i * n + j + 1) * orders].copy_from_slice(&out);
                scores[(j * n + i) * orders..(j * n + i + 1) * orders].copy_from_slice(&out);
            }
        }
        Ok(scores)
    }
}

/// The ranker's `smiles2graph`, as it runs when nothing is being trained:
/// which sets of the proposed bonds are candidates, and each one's graph.
pub fn enumerate(graph: &Graph, proposed: &[Bond]) -> Result<Enumerated, Error> {
    let n = graph.atoms;
    // A reactant bond's order, by its atoms: `rbond_vals`.
    let mut order_of: HashMap<(usize, usize), f64> = HashMap::new();
    let mut ring: BTreeSet<(usize, usize)> = BTreeSet::new();
    for (bond, pair) in graph.pairs() {
        let kind = graph.kinds[bond];
        order_of.insert(pair, if kind < 4 { kind as f64 } else { 1.5 });
        if graph.rings[bond] != 0 {
            ring.insert(pair);
        }
    }
    // UPSTREAM QUIRK: `free_vals` is not given a reactant bond's order back
    // here, because `(a1, a2) in core_bonds` asks whether two numbers are
    // among lists of four. `graph.free` is used as it came.
    let free = &graph.free;

    // Only the proposals that would change something, and of those the
    // sixteen best.
    let core: Vec<Bond> = proposed
        .iter()
        .filter(|Bond(x, y, t, _)| order_of.get(&(*x, *y)) != Some(t))
        .take(CORE_SIZE)
        .copied()
        .collect();

    // Two proposals are adjacent where they share an atom; a set of them is
    // connected where every one reaches every other in as many steps as the
    // set is large, less one: `matrix_power` of the adjacency.
    let touches = |a: &Bond, b: &Bond| a.0 == b.0 || a.0 == b.1 || a.1 == b.0 || a.1 == b.1;
    let connected = |members: &[usize]| -> bool {
        let k = members.len();
        if k == 1 {
            return true;
        }
        let adjacent: Vec<bool> = members
            .iter()
            .flat_map(|&a| members.iter().map(move |&b| (a, b)))
            .map(|(a, b)| a == b || touches(&core[a], &core[b]))
            .collect();
        let mut reach = adjacent.clone();
        for _ in 1..k - 1 {
            let mut next = vec![false; k * k];
            for i in 0..k {
                for j in 0..k {
                    next[i * k + j] = (0..k).any(|m| reach[i * k + m] && adjacent[m * k + j]);
                }
            }
            reach = next;
        }
        reach.iter().all(|&r| r)
    };

    let flagged = |atom: usize, flag: u8| graph.flags[atom] & flag != 0;
    let allowed = |members: &[usize]| -> bool {
        let mut even = vec![false; n];
        let mut odd = vec![false; n];
        let mut seen: BTreeSet<(usize, usize)> = BTreeSet::new();
        let mut left = free.clone();
        for &member in members {
            let Bond(x, y, t, _) = core[member];
            // One pair of atoms cannot be changed two ways at once.
            if !seen.insert((x, y)) {
                return false;
            }
            let (mut tx, mut ty) = (t, t);
            if t == 2.0 {
                // A new double bond that is not counted against a valence:
                // an oxygen on a pyridine's carbon is counted as a
                // hydroxyl's, and one on phosphorus or sulfur not at all,
                // though it fixes the parity of what the atom has left.
                if flagged(x, IS_O) {
                    if flagged(y, IS_C2_OF_PYRIDINE) {
                        ty = 1.0;
                    } else if flagged(y, IS_P) {
                        ty = 0.0;
                        odd[y] = true;
                    } else if flagged(y, IS_S) {
                        ty = 0.0;
                        even[y] = true;
                    }
                } else if flagged(y, IS_O) {
                    if flagged(x, IS_C2_OF_PYRIDINE) {
                        tx = 1.0;
                    } else if flagged(x, IS_P) {
                        tx = 0.0;
                        odd[x] = true;
                    } else if flagged(x, IS_S) {
                        tx = 0.0;
                        even[x] = true;
                    }
                } else if flagged(x, IS_N) && flagged(y, IS_P) {
                    ty = 0.0;
                    odd[y] = true;
                } else if flagged(y, IS_N) && flagged(x, IS_P) {
                    tx = 0.0;
                    odd[x] = true;
                } else if flagged(x, IS_P) && flagged(y, IS_C) {
                    tx = 0.0;
                    odd[x] = true;
                } else if flagged(y, IS_P) && flagged(x, IS_C) {
                    ty = 0.0;
                    odd[y] = true;
                }
            }
            let had = order_of.get(&(x, y)).copied().unwrap_or(0.0);
            left[x] += had - tx;
            left[y] += had - ty;
        }
        if left.iter().any(|&value| value < 0.0) {
            return false;
        }
        // Python's `%` on floats that are not negative.
        let parity = |value: f64| value.rem_euclid(2.0);
        !(0..n).any(|atom| (even[atom] && parity(left[atom]) != 0.0) || (odd[atom] && parity(left[atom]) != 1.0))
    };

    // Every set of one to five, in `itertools.combinations`' order.
    let mut configurations: Vec<Vec<Bond>> = Vec::new();
    for k in 1..=CHANGES_MOST.min(core.len()) {
        let mut members: Vec<usize> = (0..k).collect();
        loop {
            if connected(&members) && allowed(&members) {
                configurations.push(members.iter().map(|&m| core[m]).collect());
            }
            // The next combination: the last member that can move, moved,
            // and the ones after it packed behind it.
            let Some(moved) = (0..k).rev().find(|&i| members[i] != i + core.len() - k) else {
                break;
            };
            members[moved] += 1;
            for i in moved + 1..k {
                members[i] = members[i - 1] + 1;
            }
        }
    }
    configurations.truncate(CUTOFF);

    // The reactants' graph, and what every candidate's graph starts from:
    // the reactant bonds no proposal would delete. A bond one would delete
    // is put back in each candidate that does not delete it.
    let feature = |bond: usize| -> [f32; RANK_BOND] {
        let mut f = [0f32; RANK_BOND];
        f.copy_from_slice(&graph.rank_bonds[bond * RANK_BOND..(bond + 1) * RANK_BOND]);
        f
    };
    let push = |into: &mut Neighbours, atom: usize, other: usize, f: [f32; RANK_BOND]| -> Result<(), Error> {
        if into[atom].len() == NEIGHBOURS {
            return Err(Error::Crowded { atom });
        }
        into[atom].push((other, f));
        Ok(())
    };
    let mut reactants: Neighbours = vec![Vec::new(); n];
    let mut kept: Neighbours = vec![Vec::new(); n];
    let mut pending: Vec<(usize, usize, f64)> = Vec::new();
    for (bond, (a1, a2)) in graph.pairs() {
        let f = feature(bond);
        if core.iter().any(|&Bond(x, y, t, _)| (x, y) == (a1, a2) && t == 0.0) {
            pending.push((a1, a2, order_of[&(a1, a2)]));
        } else {
            push(&mut kept, a1, a2, f)?;
            push(&mut kept, a2, a1, f)?;
        }
        push(&mut reactants, a1, a2, f)?;
        push(&mut reactants, a2, a1, f)?;
    }

    let mut candidates = Vec::with_capacity(configurations.len());
    for configuration in &mut configurations {
        let mut neighbours = kept.clone();
        for &(x, y, t) in &pending {
            if !configuration.iter().any(|b| (b.0, b.1) == (x, y)) {
                configuration.push(Bond(x, y, t, 0.0));
            }
        }
        for &Bond(x, y, t, _) in configuration.iter() {
            if t == 0.0 {
                continue;
            }
            // `onek_encoding_unk(t, [1.0, 2.0, 3.0, 1.5, -1])`, and then the
            // last place is whether the reactants had these two in a ring.
            let mut f = [0f32; RANK_BOND];
            let place = [1.0, 2.0, 3.0, 1.5].iter().position(|&order| order == t).unwrap_or(4);
            f[place] = 1.0;
            if ring.contains(&(x, y)) {
                f[4] = 1.0;
            }
            push(&mut neighbours, x, y, f)?;
            push(&mut neighbours, y, x, f)?;
        }
        candidates.push(neighbours);
    }
    Ok(Enumerated { configurations, reactants, candidates })
}

impl Rank {
    /// Three rounds over one graph: each atom relabelled from its own label
    /// and its neighbours'.
    fn labels(&self, start: &[f32], graph: &Neighbours, bonds: &mut BondCache) -> Vec<f32> {
        let mut h = start.to_vec();
        for _ in 0..3 {
            h = self.round(&self.label_nei, &self.label, &h, graph, bonds, 0);
        }
        h
    }

    /// `relu(outer([h, sum over neighbours of relu(inner([h_nbr, f_bond]))]))`.
    fn round(&self, inner: &Dense, outer: &Dense, h: &[f32], graph: &Neighbours, bonds: &mut BondCache, which: usize) -> Vec<f32> {
        let width = inner.columns;
        let projected = inner.rows_of(h, width, 0);
        let mut gathered = vec![0f32; h.len()];
        let mut slot = vec![0f32; width];
        for (atom, neighbours) in graph.iter().enumerate() {
            let g = &mut gathered[atom * width..(atom + 1) * width];
            for (other, f) in neighbours {
                slot.copy_from_slice(&projected[other * width..(other + 1) * width]);
                add(&mut slot, bonds.of(which, inner, f));
                relu(&mut slot);
                add(g, &slot);
            }
        }
        let mut next = outer.rows_of(h, width, 0);
        add(&mut next, &outer.rows_of(&gathered, width, width));
        for row in next.chunks_exact_mut(width) {
            add(row, outer.bias());
        }
        relu(&mut next);
        next
    }

    fn scores(&self, graph: &Graph, enumerated: &Enumerated) -> Vec<f32> {
        let width = self.atom.columns;
        let start = self.atom.rows_of(&graph.rank_atoms, RANK_ATOM, 0);
        let mut bonds = BondCache::default();
        let reactants = self.labels(&start, &enumerated.reactants, &mut bonds);
        enumerated
            .candidates
            .iter()
            .zip(&enumerated.configurations)
            .map(|(candidate, configuration)| {
                let mut difference = self.labels(&start, candidate, &mut bonds);
                for (d, r) in difference.iter_mut().zip(&reactants) {
                    *d -= r;
                }
                let changed = self.round(&self.diff_nei, &self.diff, &difference, candidate, &mut bonds, 1);
                let mut whole = vec![0f32; width];
                for row in changed.chunks_exact(width) {
                    add(&mut whole, row);
                }
                let mut hidden = self.hidden.bias().to_vec();
                accumulate(&mut hidden, &whole, &self.hidden.weight, 0, width);
                relu(&mut hidden);
                let mut score = [self.score.bias()[0]];
                accumulate(&mut score, &hidden, &self.score.weight, 0, 1);
                // The classifier's scores of this candidate's bonds, summed
                // as Python sums them and handed to TensorFlow as a float32.
                let bias: f64 = configuration.iter().map(|bond| bond.3).sum();
                score[0] + bias as f32
            })
            .collect()
    }
}

/// A bond's features through a layer's last five rows, and its bias: there
/// are five features and each is 0 or 1, so a molecule has few of these.
#[derive(Default)]
struct BondCache(HashMap<(usize, [u8; RANK_BOND]), Vec<f32>>);

impl BondCache {
    fn of(&mut self, which: usize, layer: &Dense, f: &[f32; RANK_BOND]) -> &[f32] {
        let key = (which, f.map(|value| value as u8));
        self.0.entry(key).or_insert_with(|| {
            let mut out = layer.bias().to_vec();
            accumulate(&mut out, f, &layer.weight, layer.rows - RANK_BOND, layer.columns);
            out
        })
    }
}

/// The start of `enumerate_outcomes`: the hundred best-scored candidates,
/// and of each the bonds that are changes.
pub fn pick(graph: &Graph, enumerated: &Enumerated, scores: &[f32]) -> Vec<Picked> {
    // The reactants' bonds by their *type index*.
    let kinds: HashMap<(usize, usize), u8> = graph.pairs().map(|(bond, pair)| (pair, graph.kinds[bond])).collect();
    top(scores, TOP_N.min(scores.len()))
        .into_iter()
        .map(|candidate| {
            let edits = enumerated.configurations[candidate]
                .iter()
                .filter_map(|&Bond(x, y, t, _)| {
                    // UPSTREAM QUIRK: a type index against an order. An
                    // aromatic bond is index 4 and order 1.5, so it is
                    // always "changed".
                    let changed = match kinds.get(&(x, y)) {
                        None => t > 0.0,
                        Some(&kind) => kind as f64 != t,
                    };
                    let index = ORDERS.iter().position(|&order| order == t).expect("a bond order") as u8;
                    changed.then_some((x, y, index))
                })
                .collect();
            Picked { candidate, edits, score: scores[candidate] }
        })
        .collect()
}

/// The rest of `enumerate_outcomes`: `products[i]` is what the editing wrote
/// for `picked[i]`. A candidate that gave the same set of molecules as a
/// better one is dropped, and the rest are given probabilities.
pub fn outcomes(picked: &[Picked], products: &[Vec<String>]) -> Vec<Outcome> {
    let mut sets: Vec<BTreeSet<&str>> = Vec::new();
    let mut scores: Vec<f32> = Vec::new();
    for (one, written) in picked.iter().zip(products) {
        let set: BTreeSet<&str> = written.iter().map(String::as_str).collect();
        if !sets.contains(&set) {
            sets.push(set);
            scores.push(one.score);
        }
    }
    // `tf.nn.softmax`, in float32.
    let largest = scores.iter().copied().fold(f32::NEG_INFINITY, f32::max);
    let raised: Vec<f32> = scores.iter().map(|score| (score - largest).exp()).collect();
    let total: f32 = raised.iter().sum();
    sets.into_iter()
        .enumerate()
        .map(|(i, set)| Outcome {
            rank: i + 1,
            // Upstream joins the set with dots and its service splits it
            // again, so a candidate that wrote no molecule at all comes
            // back as one molecule of no atoms.
            smiles: if set.is_empty() { vec![String::new()] } else { set.into_iter().map(str::to_string).collect() },
            score: scores[i] as f64,
            prob: (raised[i] / total) as f64,
        })
        .collect()
}

/// `np.nan_to_num` of one number.
fn finite(value: f64) -> f64 {
    if value.is_nan() {
        0.0
    } else if value == f64::INFINITY {
        f64::MAX
    } else if value == f64::NEG_INFINITY {
        f64::MIN
    } else {
        value
    }
}

/// `TemplateFreeNeuralNetScorer.evaluate`'s bookkeeping for one request.
///
/// `reactants` is the request's own text. `fragments` is what RDKit makes of
/// each molecule the outcomes name: its canonical SMILES and that one's
/// average molecular weight, or nothing where it cannot be read.
pub type Fragments = BTreeMap<String, Option<(String, Option<f64>)>>;

pub fn evaluate(reactants: &str, outcomes: &[Outcome], fragments: &Fragments) -> Result<Vec<Answer>, Error> {
    // UPSTREAM QUIRK: the request's text, split on dots, and not what
    // RDKit would call those molecules.
    let asked: BTreeSet<&str> = reactants.split('.').collect();
    let letters = |smiles: &str| smiles.chars().filter(char::is_ascii_alphabetic).count();

    let mut answers: Vec<Answer> = Vec::new();
    for outcome in outcomes {
        let canonical: BTreeSet<&str> = outcome
            .smiles
            .iter()
            .filter_map(|fragment| fragments.get(fragment).and_then(Option::as_ref))
            .map(|(canonical, _)| canonical.as_str())
            .filter(|canonical| !asked.contains(canonical))
            .collect();
        // The one with the most letters, and of equals the first as sorted:
        // "the biggest fragment", roughly.
        let Some(product) = canonical.iter().fold(None, |best: Option<&str>, &smiles| match best {
            Some(best) if letters(best) >= letters(smiles) => Some(best),
            _ => Some(smiles),
        }) else {
            continue;
        };
        if product.is_empty() {
            continue;
        }
        if let Some(held) = answers.iter_mut().find(|answer| answer.outcome.smiles == product) {
            held.rank = held.rank.min(outcome.rank);
            held.score = finite((held.score.exp() + outcome.score.exp()).ln());
            held.prob += finite(outcome.prob);
        } else {
            let weight = fragments
                .values()
                .flatten()
                .find(|(canonical, _)| canonical == product)
                .and_then(|(_, weight)| *weight)
                .ok_or_else(|| Error::Unweighed(product.to_string()))?;
            answers.push(Answer {
                rank: outcome.rank,
                outcome: Named { smiles: product.to_string(), template_ids: Vec::new(), num_examples: 0 },
                score: finite(outcome.score),
                prob: finite(outcome.prob),
                mol_wt: weight,
            });
        }
    }

    // Most probable first, and of equals the one met first: Python's sort
    // is stable, also when it is reversed.
    answers.sort_by(|a, b| b.prob.partial_cmp(&a.prob).unwrap_or(std::cmp::Ordering::Equal));
    let total: f64 = answers.iter().fold(0.0, |sum, answer| sum + answer.prob);
    for (i, answer) in answers.iter_mut().enumerate() {
        answer.rank = i + 1;
        answer.prob /= total;
    }
    Ok(answers)
}
