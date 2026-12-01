//! One retrosynthetic expansion: upstream's `tree_search/expand_one`.
//!
//! Upstream is `expand_one_controller.py` at pin `9cb7a67`, 686 lines that
//! call six services over HTTP and reshape what comes back. This crate is the
//! reshaping; the services arrive through [`Callees`].
//!
//! # Why the callees are a trait
//!
//! Three reasons, and only the first is about testing.
//!
//! 1. Every behaviour worth pinning here is a decision about *ordering,
//!    deduplication, ranking and silent failure*, none of which needs a real
//!    model to exercise. A table-backed [`Callees`] makes all of it testable
//!    in a sandbox with no weights.
//! 2. `verify/experiments/tree_search_matches.py` already drives upstream's
//!    MCTS through a table expander, for the same reason stated there: a
//!    difference between two searches driven by a real model could be the
//!    model's. The port needs the same seam in the same place to be comparable
//!    at all.
//! 3. PLAN phase 5 commits to localising an end-to-end divergence by
//!    elimination — swap one callee for a recording, re-run, see if the
//!    divergence moves. That only works if each callee is separately
//!    replaceable, which is a decision about this type and not about the
//!    harness.
//!
//! # What upstream does on the search path, and what it skips
//!
//! `mcts/api/expand_one_api.py` hardcodes `return_reacting_atoms: false` and
//! leaves `extract_template`, `selectivity_check` and `cluster_precursors` at
//! false, so four of the controller's blocks never run when a tree search is
//! the caller: template extraction, reacting atoms, the selectivity check and
//! clustering. They are reachable from the UI and are not implemented here;
//! [`Options`] refuses them rather than ignoring them, because silently
//! answering a different question is how a comparison confirms nothing.
//!
//! Live, in order: canonicalise, retro per backend option, dedup with the
//! banned lists, fast_filter and the threshold, per-fragment pricing, the
//! precursor properties, the rerank, the final reshape.

use std::collections::HashMap;
use std::fmt;

mod recorded;
mod relevance;
#[cfg(target_arch = "wasm32")]
mod wasm;
pub use recorded::{answer, Answer, Recorded, Recording, RecordedPrice, Request};
pub use relevance::{relevance_score, Fragment, Shape};

#[cfg(test)]
mod tests;

/// `expand_one`'s own default for the plausibility threshold, which arrives
/// from `mcts/options.py`'s `filter_threshold` under the name
/// `fast_filter_threshold`.
pub const DEFAULT_FILTER_THRESHOLD: f64 = 0.75;

/// Upstream substitutes this for every reaction when the fast_filter batch
/// call comes back empty. It is below [`DEFAULT_FILTER_THRESHOLD`], so the
/// effect is that every precursor is discarded and the node looks like a dead
/// end. See [`Outcome::filter_was_substituted`].
pub const FILTER_OUTAGE_SUBSTITUTE: f64 = 0.5;

/// What a retro backend answered for one template.
///
/// Upstream's dict has more keys than this; these are the ones any later step
/// reads. `template_necessary_reagent` is `source.template.necessary_reagent`,
/// kept because the rerank reaches for it — though on upstream's default path
/// it never finds it, see [`relevance::relevance_score`].
#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct RetroResult {
    /// The precursors, as the backend spelled them. Canonicalised here.
    pub outcome: String,
    pub model_score: f64,
    pub normalized_model_score: f64,
    pub template_necessary_reagent: Option<String>,
}

/// One precursor set, after dedup, filtering and scoring.
#[derive(Clone, Debug, PartialEq, serde::Serialize)]
pub struct Outcome {
    /// Canonical precursors, `.`-joined.
    pub outcome: String,
    /// Upstream's `average_model_score`, which is a sum: see [`Expansion`].
    pub average_model_score: f64,
    pub plausibility: f64,
    /// True when this plausibility is [`FILTER_OUTAGE_SUBSTITUTE`] standing in
    /// for an answer the filter did not give. Upstream cannot tell the
    /// difference; a recording that cannot either is a recording in which an
    /// outage reads as chemistry.
    pub filter_was_substituted: bool,
    pub precursor_score: f64,
    pub precursor_rank: usize,
    pub scscore: f64,
    pub rms_molwt: f64,
    pub num_rings: usize,
    /// Per fragment, in the order the fragments appear in `outcome`.
    pub prices: Vec<FragmentPrice>,
    /// Every retro result that reached this outcome, in arrival order.
    pub contributors: Vec<Contributor>,
}

impl Outcome {
    /// Is every fragment purchasable? Upstream's termination test is
    /// `{"and": ["buyable"]}`, and a price of exactly zero means "no", whether
    /// because the catalogue missed or because the pricer was unreachable.
    ///
    /// `!= 0.0`, not `> 0.0`. Upstream's `utils.is_terminal` reads
    /// `bool(ppg)`, so a **negative** price is purchasable there, and
    /// `relevance.rs`'s `fragment_score` already mirrors that with its own
    /// `!= 0.0`. This read `> 0.0` until the catalogue was converted, which
    /// made the port disagree with itself as well as with upstream: a
    /// negatively priced fragment would have taken the heuristic's
    /// "basically free" branch and still failed to terminate the node.
    ///
    /// Unreachable with the data upstream ships — no row in the 739,719-row
    /// catalogue has a price at or below zero
    /// (`docs/equivalence/pricer.md`) — which is why no test caught it and
    /// why it is worth a sentence: the only path on which the sign of a
    /// price matters is `max_ppg`, where the test *is* `0 < ppg <= max_ppg`,
    /// and a port that half-mirrors `bool(ppg)` would be wrong in a way that
    /// appears only once somebody's own catalogue carries a credit.
    pub fn buyable(&self) -> bool {
        !self.prices.is_empty() && self.prices.iter().all(|p| p.ppg != 0.0)
    }

    /// True when any fragment's price is a stand-in for an answer the pricer
    /// did not give. Distinguishes "not for sale" from "nobody answered",
    /// which upstream's `0.0` conflates in both directions.
    pub fn price_was_substituted(&self) -> bool {
        self.prices.iter().any(|p| p.substituted)
    }
}

#[derive(Clone, Debug, PartialEq, serde::Serialize)]
pub struct FragmentPrice {
    pub fragment: String,
    /// Price per gram. `0.0` means not purchasable.
    pub ppg: f64,
    pub source: String,
    /// See [`Outcome::price_was_substituted`].
    pub substituted: bool,
    /// The structural numbers the relevance heuristic falls back on, and
    /// `None` when it does not need them.
    ///
    /// Upstream measures them *inside* `_get_relevance`, after the `if ppg:`
    /// branch has already returned for a purchasable fragment — so a buyable
    /// fragment is never measured, and one that cannot be read never reaches
    /// RDKit at all. Computing them eagerly would agree on every value and
    /// still ask the chemistry module a different number of times, which
    /// `trees.py`'s `Asked` lens is there to notice.
    pub shape: Option<Shape>,
}

/// Which retro result contributed to a deduplicated outcome, and how it ranked.
#[derive(Clone, Debug, PartialEq, serde::Serialize)]
pub struct Contributor {
    pub backend: String,
    pub model_name: String,
    pub model_score: f64,
    pub normalized_model_score: f64,
    /// Upstream's `rank`, which ties share. See [`assign_ranks`].
    pub rank: usize,
}

/// A retro backend to ask, and with what.
#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct BackendOption {
    pub retro_backend: String,
    pub retro_model_name: String,
    pub max_num_templates: usize,
    pub max_cum_prob: f64,
}

impl Default for BackendOption {
    fn default() -> Self {
        // `mcts/options.py`'s own defaults. `reaxys` is upstream's default
        // model and is NOT the one this repository has verified
        // (`bkms_metabolic` is), which is a licensing question as much as a
        // verification one -- see PLAN's near-term target.
        Self {
            retro_backend: "template_relevance".to_string(),
            retro_model_name: "reaxys".to_string(),
            max_num_templates: 100,
            max_cum_prob: 0.995,
        }
    }
}

#[derive(Clone, Debug, PartialEq, serde::Serialize, serde::Deserialize)]
#[serde(default)]
pub struct Options {
    pub backends: Vec<BackendOption>,
    pub banned_chemicals: Vec<String>,
    pub banned_reactions: Vec<String>,
    pub use_fast_filter: bool,
    pub filter_threshold: f64,
    pub rerank: Rerank,
}

impl Default for Options {
    fn default() -> Self {
        Self {
            backends: vec![BackendOption::default()],
            banned_chemicals: Vec::new(),
            banned_reactions: Vec::new(),
            use_fast_filter: true,
            filter_threshold: DEFAULT_FILTER_THRESHOLD,
            rerank: Rerank::RelevanceHeuristic,
        }
    }
}

/// Upstream's three rerank backends. `retro_rerank_backend` arrives from MCTS
/// as `None`, is stripped from the request by the API's own `if v is not None`
/// filter, and so lands on the controller's default of `relevance_heuristic`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Rerank {
    RelevanceHeuristic,
    Scscore,
    /// Upstream prints a complaint and falls back to the model score. The
    /// complaint is on stdout and is not an error, so this is a real mode and
    /// not a failure.
    ModelScore,
}

/// Whether upstream would keep a precursor with this plausibility.
///
/// Upstream's test is a rejection, not an acceptance:
///
/// ```text
/// if plausibility < fast_filter_threshold:
///     continue
/// ```
///
/// so a score landing exactly on the threshold is **kept**, and the rule is
/// `>=` rather than `>`. `verify/askcos_verify/plausibility.py::keeps` is the
/// same rule on the comparison side; they are two languages and so cannot be
/// one function, which is why each names the other.
pub fn keeps(plausibility: f64, threshold: f64) -> bool {
    plausibility >= threshold
}

/// The services `expand_one` calls. See the module docs for why this is a
/// trait and not six fields.
///
/// Every method returns a value rather than a `Result`, because upstream's API
/// clients swallow their own errors and return a neutral value: the pricer
/// answers `0.0` for a connection error exactly as for a miss, and the filter
/// answers an empty list. An implementation that wants to distinguish those
/// says so through [`Substituted`], which is what keeps an outage from reading
/// as chemistry.
pub trait Callees {
    /// `POST /api/retro/call-sync` for one molecule and one backend option.
    fn retro(&self, smiles: &str, option: &BackendOption) -> Option<Vec<RetroResult>>;

    /// `POST /api/fast-filter/batch/call-sync`. An empty answer triggers
    /// upstream's substitution; see [`FILTER_OUTAGE_SUBSTITUTE`].
    fn plausibilities(&self, reactions: &[String]) -> Vec<f64>;

    /// `POST /api/scscore/batch/call-sync`, keyed by the SMILES asked about.
    fn scscores(&self, smiles: &[String]) -> HashMap<String, f64>;

    /// `GET /api/pricer/lookup-smiles` with `canonicalize=false`. `0.0` means
    /// not purchasable.
    fn price(&self, smiles: &str) -> Substituted<(f64, String)>;

    /// RDKit's canonical SMILES with atom-map numbers cleared, upstream's
    /// `canonicalize_smiles`.
    fn canonicalize(&self, smiles: &str) -> Option<String>;

    /// `rms_molecular_weight`: root mean square over `.`-separated fragments
    /// of RDKit's `ExactMolWt`.
    fn rms_molwt(&self, smiles: &str) -> f64;

    /// `number_of_rings`: `GetRingInfo().NumRings()`.
    fn num_rings(&self, smiles: &str) -> usize;

    /// Heavy atoms, non-aromatic ring bonds and assigned chiral centres, for
    /// the relevance heuristic's fallback branch. Asked only about fragments
    /// that are not purchasable, because that is when upstream asks.
    fn shape(&self, smiles: &str) -> Option<Shape>;
}

/// A value, and whether it stands in for an answer that never arrived.
///
/// Upstream has no such distinction: a pricer that is down and a chemical that
/// is not for sale both produce `0.0`, and the search cannot tell a catalogue
/// miss from a network error. Carrying the flag changes no decision — the
/// value is upstream's — but it lets a recording say which it was, so that
/// "no routes found" can be told apart from "nothing answered".
#[derive(Clone, Debug, PartialEq)]
pub struct Substituted<T> {
    pub value: T,
    pub substituted: bool,
}

impl<T> Substituted<T> {
    pub fn answered(value: T) -> Self {
        Self {
            value,
            substituted: false,
        }
    }

    pub fn missing(value: T) -> Self {
        Self {
            value,
            substituted: true,
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub enum Error {
    /// A branch of upstream's controller that a tree search never takes, asked
    /// for anyway. Refused rather than ignored.
    NotOnTheSearchPath(&'static str),
    /// The product could not be read, so there is nothing to expand.
    Unreadable(String),
    /// A callee answered a different number of things than it was asked about.
    /// Upstream's `zip` would truncate silently here; see [`Expansion`].
    Mismatched {
        callee: &'static str,
        asked: usize,
        answered: usize,
    },
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::NotOnTheSearchPath(what) => {
                write!(
                    f,
                    "{what} is not implemented: a tree search never asks for it"
                )
            }
            Error::Unreadable(smiles) => write!(f, "cannot read the product {smiles:?}"),
            Error::Mismatched {
                callee,
                asked,
                answered,
            } => write!(
                f,
                "{callee} was asked about {asked} and answered {answered}"
            ),
        }
    }
}

/// Upstream's `rank`, which ties share.
///
/// `current_rank` advances only when `normalized_model_score` differs from the
/// previous one, so equal scores get equal ranks and the sequence has gaps:
/// scores `[0.5, 0.5, 0.2]` rank `[1, 1, 3]`. Upstream compares with `!=` on
/// the float, so this is exact equality and not a tolerance.
pub fn assign_ranks(results: &[RetroResult]) -> Vec<usize> {
    let mut ranks = Vec::with_capacity(results.len());
    let mut current = 0;
    let mut previous: Option<f64> = None;
    for (i, result) in results.iter().enumerate() {
        if previous.is_none_or(|p| p != result.normalized_model_score) {
            current = i + 1;
        }
        ranks.push(current);
        previous = Some(result.normalized_model_score);
    }
    ranks
}

/// The expansion, and what it needed to produce it.
#[derive(Clone, Debug, PartialEq, serde::Serialize)]
pub struct Expansion {
    /// Reranked, and truncated the way upstream truncates.
    pub outcomes: Vec<Outcome>,
    /// How many retro results arrived before dedup.
    pub proposed: usize,
    /// How many were dropped, and why. Counted rather than inferred, because
    /// "the node had no precursors" has five different causes here.
    pub dropped: Dropped,
    /// True when the filter answered nothing and every plausibility is
    /// [`FILTER_OUTAGE_SUBSTITUTE`]. Recorded on the expansion rather than on
    /// the outcomes because the substitution is below the default threshold,
    /// so the outcomes it applies to are exactly the ones that get dropped.
    pub filter_was_substituted: bool,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, serde::Serialize)]
pub struct Dropped {
    pub banned_chemical: usize,
    pub banned_reaction: usize,
    /// `cano_outcome == cano_smiles`: the molecule proposing itself.
    pub self_reaction: usize,
    pub unreadable: usize,
    pub below_threshold: usize,
}

impl Expansion {
    /// True when every precursor was discarded because the filter never
    /// answered — upstream's node looks like a dead end and is not one.
    ///
    /// Upstream has no way to report this and no way to notice it: the
    /// substitute is a number like any other and the node simply has no
    /// children. A search that ran during a filter outage returns a tree whose
    /// every leaf is spurious, and nothing in upstream's output says so.
    pub fn died_of_a_filter_outage(&self) -> bool {
        self.filter_was_substituted && self.outcomes.is_empty() && self.proposed > 0
    }
}

/// One expansion, as a tree search would ask for it.
///
/// The order of the steps is upstream's and is load-bearing: pricing happens
/// after the threshold, so an implausible precursor is never priced, and the
/// price cache is per call, so two outcomes sharing a fragment price it once.
/// Reordering any of it would change how many times a callee is asked, which
/// `trees.py`'s `Asked` lens compares.
pub fn expand<C: Callees>(
    callees: &C,
    smiles: &str,
    options: &Options,
) -> Result<Expansion, Error> {
    // Upstream canonicalises twice under one name. This is the first form,
    // `canonicalize_smiles`, which clears atom-map numbers; it is what the
    // retro backend is asked about and what a self-reaction is compared with.
    let cano_smiles = callees
        .canonicalize(smiles)
        .ok_or_else(|| Error::Unreadable(smiles.to_string()))?;

    let mut proposed: Vec<(RetroResult, Contributor)> = Vec::new();
    for option in &options.backends {
        // A retro call that fails is skipped with a message, not raised: one
        // backend being down narrows the answer rather than ending it.
        let Some(results) = callees.retro(&cano_smiles, option) else {
            continue;
        };
        let ranks = assign_ranks(&results);
        for (result, rank) in results.into_iter().zip(ranks) {
            let contributor = Contributor {
                backend: option.retro_backend.clone(),
                model_name: option.retro_model_name.clone(),
                model_score: result.model_score,
                normalized_model_score: result.normalized_model_score,
                rank,
            };
            proposed.push((result, contributor));
        }
    }
    let proposed_count = proposed.len();

    // The divisor is the number of backends *asked*, not the number of results
    // that contributed, and duplicates accumulate into the same field. So with
    // one backend this is a sum and not an average: an outcome two templates
    // both reach scores strictly higher than either template alone, which then
    // divides the relevance heuristic and so moves the rank.
    let divisor = options.backends.len().max(1) as f64;

    let mut dropped = Dropped::default();
    // Insertion-ordered, because upstream's dict is and because ties in the
    // rerank are broken by this order. A HashMap here would make the ranks
    // depend on a hash seed.
    let mut order: Vec<String> = Vec::new();
    let mut deduped: HashMap<String, Outcome> = HashMap::new();

    for (result, contributor) in proposed {
        let Some(cano_outcome) = callees.canonicalize(&result.outcome) else {
            dropped.unreadable += 1;
            continue;
        };

        if cano_outcome
            .split('.')
            .any(|fragment| options.banned_chemicals.iter().any(|b| b == fragment))
        {
            dropped.banned_chemical += 1;
            continue;
        }

        // Two spellings of the same reaction are both checked, one against the
        // caller's raw SMILES and one against the canonical form; either match
        // bans it.
        let raw_reaction = format!("{cano_outcome}>>{smiles}");
        let cano_reaction = format!("{cano_outcome}>>{cano_smiles}");
        if options
            .banned_reactions
            .iter()
            .any(|b| *b == raw_reaction || *b == cano_reaction)
        {
            dropped.banned_reaction += 1;
            continue;
        }

        if cano_outcome == cano_smiles {
            dropped.self_reaction += 1;
            continue;
        }

        let share = result.normalized_model_score / divisor;
        match deduped.get_mut(&cano_outcome) {
            Some(existing) => {
                existing.average_model_score += share;
                existing.contributors.push(contributor);
            }
            None => {
                order.push(cano_outcome.clone());
                deduped.insert(
                    cano_outcome.clone(),
                    Outcome {
                        outcome: cano_outcome,
                        average_model_score: share,
                        plausibility: 0.0,
                        filter_was_substituted: false,
                        precursor_score: 0.0,
                        precursor_rank: 0,
                        scscore: 0.0,
                        rms_molwt: 0.0,
                        num_rings: 0,
                        prices: Vec::new(),
                        contributors: vec![contributor],
                    },
                );
            }
        }
    }

    let mut outcomes: Vec<Outcome> = order
        .into_iter()
        .map(|key| deduped.remove(&key).expect("every key was inserted"))
        .collect();

    // The product side is the caller's **raw** SMILES, not either canonical
    // form, while the precursor side is canonical. The asymmetry is upstream's
    // (`processed_product = smiles`) and is deliberate here.
    let reactions: Vec<String> = outcomes
        .iter()
        .map(|o| format!("{}>>{}", o.outcome, smiles))
        .collect();

    let mut filter_was_substituted = false;
    let plausibilities = if !options.use_fast_filter {
        // Hardcoded to 1.0 upstream, "since tree analysis still relies on
        // these" -- so turning the filter off keeps every precursor rather
        // than skipping the field.
        vec![1.0; reactions.len()]
    } else {
        let answered = callees.plausibilities(&reactions);
        if answered.is_empty() && !reactions.is_empty() {
            filter_was_substituted = true;
            vec![FILTER_OUTAGE_SUBSTITUTE; reactions.len()]
        } else {
            answered
        }
    };

    // Upstream's `zip(results, plausibilities)` truncates in silence when the
    // filter answers short, dropping the tail of the precursors as though they
    // had been judged implausible. This refuses instead -- a DELIBERATE
    // divergence, recorded in docs/equivalence/expand_one.md: a port that
    // truncated would turn a broken filter into a plausible-looking narrower
    // tree, which is the one outcome this whole comparison exists to prevent.
    if plausibilities.len() != outcomes.len() {
        return Err(Error::Mismatched {
            callee: "fast_filter",
            asked: outcomes.len(),
            answered: plausibilities.len(),
        });
    }

    let mut kept = Vec::with_capacity(outcomes.len());
    for (mut outcome, plausibility) in outcomes.into_iter().zip(plausibilities) {
        if !keeps(plausibility, options.filter_threshold) {
            dropped.below_threshold += 1;
            continue;
        }
        outcome.plausibility = plausibility;
        outcome.filter_was_substituted = filter_was_substituted;
        kept.push(outcome);
    }
    outcomes = kept;

    // Priced per fragment and cached within the call, so two outcomes sharing
    // a fragment ask once. After the threshold, so an implausible precursor is
    // never priced.
    let mut prices: HashMap<String, Substituted<(f64, String)>> = HashMap::new();
    for outcome in &mut outcomes {
        for fragment in outcome.outcome.split('.') {
            let priced = prices
                .entry(fragment.to_string())
                .or_insert_with(|| callees.price(fragment))
                .clone();
            let ppg = priced.value.0;
            outcome.prices.push(FragmentPrice {
                fragment: fragment.to_string(),
                ppg,
                source: priced.value.1,
                substituted: priced.substituted,
                // Only when the heuristic will need it: see `FragmentPrice`.
                shape: if ppg == 0.0 {
                    callees.shape(fragment)
                } else {
                    None
                },
            });
        }
    }

    let precursor_smiles: Vec<String> = outcomes.iter().map(|o| o.outcome.clone()).collect();
    let scscores = callees.scscores(&precursor_smiles);
    for outcome in &mut outcomes {
        // Upstream indexes the batch answer by SMILES and would raise a
        // KeyError on a miss; this reports which callee came up short.
        let Some(score) = scscores.get(&outcome.outcome) else {
            return Err(Error::Mismatched {
                callee: "scscore",
                asked: precursor_smiles.len(),
                answered: scscores.len(),
            });
        };
        outcome.scscore = *score;
        outcome.rms_molwt = callees.rms_molwt(&outcome.outcome);
        outcome.num_rings = callees.num_rings(&outcome.outcome);
    }

    rerank(&mut outcomes, options.rerank);

    Ok(Expansion {
        outcomes,
        proposed: proposed_count,
        dropped,
        filter_was_substituted,
    })
}

/// Score, sort and number. Upstream's three backends differ in the score and
/// in the direction, and share the ranking.
///
/// The sort is **stable** in upstream (Python's `sorted`) and stable here, so
/// outcomes with equal `precursor_score` keep dedup order, which keeps retro
/// arrival order. `precursor_rank` therefore depends on insertion order, and a
/// port that sorted unstably would match every score and still disagree about
/// every tied rank.
fn rerank(outcomes: &mut [Outcome], how: Rerank) {
    let descending = match how {
        Rerank::RelevanceHeuristic => {
            for outcome in outcomes.iter_mut() {
                let fragments: Vec<relevance::Fragment> = outcome
                    .prices
                    .iter()
                    .map(|price| relevance::Fragment {
                        ppg: price.ppg,
                        // Absent exactly when the heuristic will not read it:
                        // either the fragment is purchasable, or RDKit could
                        // not read it, in which case upstream raises on
                        // `mol.GetNumHeavyAtoms()` and this scores it as a
                        // bare zero-shape fragment instead. That is a
                        // divergence, and it is recorded on the page: the
                        // alternative is a panic inside a search.
                        shape: price.shape.unwrap_or_default(),
                    })
                    .collect();
                // `necessary_reagent` is never present on the search path; see
                // `relevance::relevance_score`. A model score of zero cannot
                // come out of a softmax, and if it did upstream would raise.
                outcome.precursor_score =
                    relevance::relevance_score(&fragments, None, outcome.average_model_score)
                        .unwrap_or(f64::NEG_INFINITY);
            }
            true
        }
        Rerank::Scscore => {
            for outcome in outcomes.iter_mut() {
                outcome.precursor_score = outcome.scscore;
            }
            // `reverse=False`: a *lower* synthetic complexity ranks first.
            false
        }
        Rerank::ModelScore => {
            for outcome in outcomes.iter_mut() {
                outcome.precursor_score = outcome.average_model_score;
            }
            true
        }
    };

    outcomes.sort_by(|a, b| {
        let ordering = a
            .precursor_score
            .partial_cmp(&b.precursor_score)
            .unwrap_or(std::cmp::Ordering::Equal);
        if descending {
            ordering.reverse()
        } else {
            ordering
        }
    });

    for (i, outcome) in outcomes.iter_mut().enumerate() {
        outcome.precursor_rank = i + 1;
    }
}
