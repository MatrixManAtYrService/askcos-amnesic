//! The pricer: is this molecule purchasable, and for how much?
//!
//! Upstream is `MongoPricer.lookup_smiles` in `askcos2_core/utils/pricer.py`,
//! about fifteen lines with no model in it. It is on the critical path for a
//! reason that is not difficulty: under the default `termination_logic` of
//! `{"and": ["buyable"]}` a chemical node is terminal if and only if
//! `bool(ppg)`, so a disagreement here does not move a score — it changes the
//! *shape* of the tree, and from there the two searches ask different
//! questions and every later difference is downstream of this one.
//!
//! What the rules are, and why each is the way it is, is written once in
//! [`docs/equivalence/pricer.md`] and transcribed once in
//! `verify/askcos_verify/pricer.py` for the comparison's rules arm. This is
//! the third transcription and the last: the one the tab runs.
//!
//! # Where the rows come from
//!
//! Not from here. The catalogue is a Parquet file written by
//! `askcos_verify.buyables` from upstream's own seed files, and in the tab it
//! is read by DuckDB-WASM, as PLAN.md's phase-3 decision of 2026-12-01
//! records. This crate takes the rows that came back and does what upstream's
//! `min` did with them, so that the lookup's *rules* are testable without a
//! query engine and the query engine is replaceable without touching them.
//! The same shape as the chemistry callback and as `expand_one`'s `Callees`:
//! a trait the caller fills in.
//!
//! # The four things that are true of the call on the search path
//!
//! 1. **`canonicalize=False`.** The pricer matches the string it is given
//!    against the `smiles` field, exactly. The canonical spelling comes from
//!    the caller, so the real risk in this component is upstream of it: a
//!    spelling our RDKit renders differently is a catalogue miss, a miss is a
//!    non-terminal node, and that sends the search somewhere else entirely.
//! 2. **Lowest price wins, and a tie is resolved by the storage order.**
//!    Upstream's `min` over an unsorted `find` keeps the first of the equal
//!    minima. `ppg` is unaffected — the minimum is the minimum — but `source`
//!    is whichever row came first, so a claim about `source` on a tied
//!    molecule is a claim about storage layout. See [`Answer::tie`].
//! 3. **Error and miss are the same answer.** Upstream returns `0.0, None`
//!    for a connection error, any other exception, and an empty body alike,
//!    so a pricer that is down reports that nothing in the world is
//!    purchasable. Mirrored rather than fixed, and [`Answer::unreadable`]
//!    exists so an arm can say *why* it answered nothing without changing
//!    *what* it answered.
//! 4. **A row that does not validate prices as zero.** `PricerResponse`
//!    requires `ppg: float` and `source: str`, so a row with a null `source`
//!    comes back as `0.0, None` — indistinguishable, to the search, from not
//!    being in the catalogue at all.

use serde::{Deserialize, Serialize};

#[cfg(target_arch = "wasm32")]
mod wasm;

#[cfg(test)]
mod tests;

/// What upstream answers when it cannot answer: not purchasable.
///
/// The same value for a miss, a malformed row, a refused connection and a
/// raised exception, which is why a caller cannot report "the pricer failed"
/// by looking at the price alone.
pub const MISSING: f64 = 0.0;

/// The field the lookup matches on, and the name of the column that holds it.
pub const KEY: &str = "smiles";

/// One catalogue row, as far as the lookup is concerned.
///
/// Three columns, because three columns are what upstream's answer is made of
/// and the file the tab downloads carries only those: 5.42 MB for all 739,719
/// rows, against 38.88 MB with `_id` and `properties`.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Row {
    pub smiles: String,
    /// Typed `f64` rather than loosely, because the conversion refuses a
    /// non-numeric price: `askcos_verify.buyables` will not write a row whose
    /// `ppg` is not a number, and measured over the whole catalogue there are
    /// none. Upstream's own validation is laxer — pydantic coerces `"1.0"`,
    /// and the price it then uses is read from the raw body, so a string
    /// price would reach the tree *as a string* — but a file that cannot hold
    /// one makes that unreachable here rather than merely untested. The
    /// fragility stays recorded on the pricer's page; this is where it stops.
    pub ppg: f64,
    /// `None` is a row upstream's `PricerResponse` would refuse. The answer
    /// for it is a miss, not an error.
    pub source: Option<String>,
}

/// One molecule's answer.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Answer {
    pub smiles: String,
    pub ppg: f64,
    /// `bool(ppg)`, which is not `ppg > 0.0`; see [`buyable`].
    pub buyable: bool,
    pub source: Option<String>,
    /// How many rows matched. Recorded because it is what makes the `source`
    /// claim decidable at all.
    pub rows: usize,
    /// Two or more rows shared the lowest price, so `source` came from the
    /// storage order rather than from the data. The comparison excludes
    /// `source` for these molecules on every arm alike.
    pub tie: bool,
    /// A row matched, and upstream's validation would have refused it. The
    /// price is [`MISSING`] either way.
    pub unreadable: bool,
}

impl Answer {
    /// The answer for a molecule nothing matched, which is also the answer for
    /// every failure upstream swallows.
    pub fn missing(smiles: &str, rows: usize, tie: bool, unreadable: bool) -> Self {
        Answer {
            smiles: smiles.to_string(),
            ppg: MISSING,
            buyable: false,
            source: None,
            rows,
            tie,
            unreadable,
        }
    }
}

/// Would upstream call a chemical at this price terminal?
///
/// `is_terminal`'s `buyable()` is `bool(ppg) or (custom_buyables and smiles in
/// custom_buyables)`, and this is the first half: a truthiness test on the
/// number, **not** `> 0.0`.
///
/// So a negative price is buyable. Nothing on the default path checks the
/// sign, while `max_ppg`, when it is set, does (`0 < ppg <= max_ppg`) — a
/// negative price is therefore terminal under the default logic and not
/// terminal under a price cap. Reproduced rather than improved on. Measured
/// over all 739,719 rows, no catalogue row is priced at or below zero, so
/// this is unreachable with upstream's own data; it was still wrong in
/// `expand_one` once, read as `> 0.0` there while this repository's own
/// relevance heuristic read it as `!= 0.0`.
pub fn buyable(ppg: f64) -> bool {
    ppg != 0.0
}

/// Where the rows come from: a Parquet file in the tab, Mongo upstream.
///
/// `matching` must return the rows a `{"smiles": smiles}` find would yield,
/// **in the storage order**, with the source filter already applied. The
/// order is the caller's to define and this crate does not claim it is
/// Mongo's: on a tie it decides `source`, which is exactly why `source` is
/// excluded from the claim for tied molecules.
pub trait Catalogue {
    fn matching(&self, smiles: &str, sources: Option<&[String]>) -> Vec<Row>;
}

/// Upstream's answer for one molecule.
///
/// The empty source list is handled before the catalogue is asked, because
/// upstream handles it before Mongo is touched: `if source == []` short-
/// circuits to "nothing is purchasable". An absent filter (`None`) means
/// every source, which is what the search passes by default.
pub fn lookup<C: Catalogue + ?Sized>(
    catalogue: &C,
    smiles: &str,
    sources: Option<&[String]>,
) -> Answer {
    if sources.is_some_and(|s| s.is_empty()) {
        // Not a miss and not an error: a filter that admits nothing. The
        // answer is the same `0.0` as both, which is upstream's doing.
        return Answer::missing(smiles, 0, false, false);
    }
    priced(smiles, &catalogue.matching(smiles, sources))
}

/// Upstream's answer for `smiles`, given every row that matched it.
///
/// Split out from [`lookup`] so the rules can be tested over rows written by
/// hand, including the rows a real catalogue is not allowed to contain.
pub fn priced(smiles: &str, rows: &[Row]) -> Answer {
    if rows.is_empty() {
        return Answer::missing(smiles, 0, false, false);
    }
    let tie = tied(rows);
    let best = lowest(rows).expect("rows is not empty");
    match &best.source {
        // `PricerResponse` requires `source: str`, and a row short of one
        // raises inside upstream's `try`.
        None => Answer::missing(smiles, rows.len(), tie, true),
        Some(source) => Answer {
            smiles: smiles.to_string(),
            ppg: best.ppg,
            buyable: buyable(best.ppg),
            source: Some(source.clone()),
            rows: rows.len(),
            tie,
            unreadable: false,
        },
    }
}

/// The row `min(cursor, key=lambda x: x["ppg"])` would keep.
///
/// Python's `min` walks the iterable keeping the current best and replacing it
/// only when `candidate < best`, so it returns the **first** of the equal
/// minima. The fold below is written the same way on purpose: a `partial_cmp`
/// with a total ordering imposed on it would sort ties, and a `f64::min` would
/// lose which row the price came from. It also makes a `NaN` price behave as
/// Python's does — every comparison against it is false, so the first row
/// survives — rather than panicking on an `Ord` that `f64` does not have.
fn lowest(rows: &[Row]) -> Option<&Row> {
    let mut best: Option<&Row> = None;
    for row in rows {
        match best {
            None => best = Some(row),
            Some(current) if row.ppg < current.ppg => best = Some(row),
            Some(_) => {}
        }
    }
    best
}

/// Do two or more rows share the lowest price?
///
/// Then `source` is whatever the storage order made it. Measured over the
/// whole catalogue: 3,633 of 423,410 molecules, 0.9%, and every one of those
/// ties spans two different sources — so it is never a tie that could not
/// matter.
fn tied(rows: &[Row]) -> bool {
    let Some(best) = lowest(rows) else {
        return false;
    };
    rows.iter()
        .filter(|row| row.ppg == best.ppg)
        .nth(1)
        .is_some()
}
