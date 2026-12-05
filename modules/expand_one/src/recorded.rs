//! The port driven by a recording of what upstream's own services answered.
//!
//! # Why a recording and not live calls
//!
//! `expand_one` is orchestration: it canonicalises, dedups, bans, filters,
//! prices, scores, reranks and numbers. Every one of those is a decision, and
//! none of them is a model. If the port called the models itself, a
//! difference between it and upstream could be the port's reshaping or it
//! could be a model answering differently on two asks — and the second is not
//! only possible but *expected*, since the retro model's own claim is
//! "scores within 1e-4" rather than "identical".
//!
//! So the comparison runs upstream's `expand_one`, records what each of its
//! six callees said while doing it, and replays exactly those answers through
//! this crate. A difference is then the reshaping, with nowhere else to hide.
//! It is the same seam `verify/experiments/tree_search_matches.py` uses on
//! the search above this one, for the same reason stated there.
//!
//! # A missing answer is an error, not a neutral value
//!
//! Upstream's API clients swallow their own failures: the pricer answers
//! `0.0` for a connection error exactly as for a catalogue miss, and the
//! filter answers an empty list. [`Callees`] mirrors that by returning values
//! rather than `Result`s, which leaves this type with a problem — a recording
//! that is *short* would look like a service that said "nothing", and the
//! port would then answer a different question from upstream while the
//! comparison reported agreement about it.
//!
//! The trait cannot return an error, so misses are collected and
//! [`Recorded::missing`] reports them afterwards. [`answer`] refuses a
//! request whose recording came up short, naming what was asked for. That is
//! the difference between "the pricer said this molecule is not for sale" and
//! "nobody wrote down what the pricer said".
//!
//! What a recording may legitimately contain:
//!
//! - `canonical["x"] = null` — RDKit could not read it. Upstream's
//!   `canonicalize_smiles` returns `""` there and the caller treats it as a
//!   failure, so the absent *value* is a real answer; the absent *key* is not.
//! - `retro[...] = null` — the backend was down. Upstream skips it with a
//!   message and narrows the answer rather than ending it.
//! - `filter_answered: []` — the batch call came back empty, which is what
//!   triggers upstream's substitution of
//!   [`FILTER_OUTAGE_SUBSTITUTE`](crate::FILTER_OUTAGE_SUBSTITUTE).

use std::cell::RefCell;
use std::collections::HashMap;

use serde::{Deserialize, Serialize};

use crate::{
    expand, BackendOption, Callees, Expansion, Options, RetroResult, Shape, Substituted,
};

/// One fragment's price, as upstream's pricer answered it.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct RecordedPrice {
    pub ppg: f64,
    #[serde(default)]
    pub source: String,
    /// True when the `0.0` stands in for an answer that never arrived. Set by
    /// whoever made the recording, because upstream cannot tell and neither
    /// can this; carrying it changes no decision and lets a run say which it
    /// was. See [`crate::Substituted`].
    #[serde(default)]
    pub substituted: bool,
}

/// What upstream's six callees answered, keyed by what they were asked.
///
/// The retro key is the whole [`BackendOption`], because that is what the
/// request carries: two options differing only in `max_cum_prob` are two
/// different questions and upstream asks them separately.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Recording {
    /// `canonicalize_smiles`: `None` for a molecule RDKit could not read.
    pub canonical: HashMap<String, Option<String>>,
    /// Keyed by [`retro_key`]. `None` for a backend that did not answer.
    pub retro: HashMap<String, Option<Vec<RetroResult>>>,
    /// One plausibility per reaction, `precursors>>raw_product`.
    pub plausibility: HashMap<String, f64>,
    /// The filter's answer verbatim, overriding `plausibility`, for recording
    /// an outage (`[]`) or a batch that came back short. Both are cases the
    /// map cannot express, and both are cases worth being able to replay.
    pub filter_answered: Option<Vec<f64>>,
    pub scscore: HashMap<String, f64>,
    pub price: HashMap<String, RecordedPrice>,
    pub rms_molwt: HashMap<String, f64>,
    pub num_rings: HashMap<String, usize>,
    /// `None` for a fragment RDKit could not read, which upstream raises on.
    pub shape: HashMap<String, Option<Shape>>,
}

/// How a [`BackendOption`] is spelled as a recording key.
///
/// Written out rather than derived from `Debug`, which is not a format
/// anything should key on, and separate from JSON so that whoever makes the
/// recording in Python can spell the same key without a serialiser.
pub fn retro_key(option: &BackendOption) -> String {
    format!(
        "{}|{}|{}|{}",
        option.retro_backend, option.retro_model_name, option.max_num_templates, option.max_cum_prob
    )
}

/// One expansion to replay: the molecule, the options, and the answers.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Request {
    pub smiles: String,
    pub options: Options,
    pub recording: Recording,
}

/// A [`Callees`] that answers from a recording and remembers what it could not.
pub struct Recorded {
    recording: Recording,
    missing: RefCell<Vec<String>>,
}

impl Recorded {
    pub fn new(recording: Recording) -> Self {
        Self {
            recording,
            missing: RefCell::new(Vec::new()),
        }
    }

    /// What was asked for and not recorded, in the order it was asked.
    ///
    /// Deduplicated, because the same fragment is asked about once per
    /// outcome that contains it and a report listing it fifty times says no
    /// more than a report listing it once.
    pub fn missing(&self) -> Vec<String> {
        let mut seen = Vec::new();
        for want in self.missing.borrow().iter() {
            if !seen.contains(want) {
                seen.push(want.clone());
            }
        }
        seen
    }

    fn absent<T>(&self, what: &str, key: &str, fallback: T) -> T {
        self.missing.borrow_mut().push(format!("{what}({key:?})"));
        fallback
    }
}

impl Callees for Recorded {
    fn retro(&self, smiles: &str, option: &BackendOption) -> Option<Vec<RetroResult>> {
        let key = retro_key(option);
        match self.recording.retro.get(&key) {
            // A recorded `null` is a backend that did not answer: upstream
            // skips it, so this does too.
            Some(answer) => answer.clone(),
            None => self.absent("retro", &format!("{smiles} {key}"), None),
        }
    }

    fn plausibilities(&self, reactions: &[String]) -> Vec<f64> {
        if let Some(verbatim) = &self.recording.filter_answered {
            return verbatim.clone();
        }
        reactions
            .iter()
            .map(|reaction| match self.recording.plausibility.get(reaction) {
                Some(value) => *value,
                // Not 0.5: that is upstream's substitute for an *empty* batch
                // and would silently drop this precursor below the threshold.
                // A gap in the recording is a gap, and `answer` refuses it.
                None => self.absent("plausibility", reaction, f64::NAN),
            })
            .collect()
    }

    fn scscores(&self, smiles: &[String]) -> HashMap<String, f64> {
        let mut out = HashMap::new();
        for one in smiles {
            match self.recording.scscore.get(one) {
                Some(value) => {
                    out.insert(one.clone(), *value);
                }
                // Left out of the map, which is what upstream's batch answer
                // looks like for a molecule it did not score — and `expand`
                // turns that into `Error::Mismatched` rather than a KeyError.
                None => {
                    self.absent("scscore", one, ());
                }
            }
        }
        out
    }

    fn price(&self, smiles: &str) -> Substituted<(f64, String)> {
        match self.recording.price.get(smiles) {
            Some(priced) => Substituted {
                value: (priced.ppg, priced.source.clone()),
                substituted: priced.substituted,
            },
            None => self.absent(
                "price",
                smiles,
                Substituted::missing((0.0, String::new())),
            ),
        }
    }

    fn canonicalize(&self, smiles: &str) -> Option<String> {
        match self.recording.canonical.get(smiles) {
            // A recorded `null` is RDKit's own failure, which is an answer.
            Some(answer) => answer.clone(),
            None => self.absent("canonicalize", smiles, None),
        }
    }

    fn rms_molwt(&self, smiles: &str) -> f64 {
        match self.recording.rms_molwt.get(smiles) {
            Some(value) => *value,
            None => self.absent("rms_molwt", smiles, f64::NAN),
        }
    }

    fn num_rings(&self, smiles: &str) -> usize {
        match self.recording.num_rings.get(smiles) {
            Some(value) => *value,
            None => self.absent("num_rings", smiles, 0),
        }
    }

    fn shape(&self, smiles: &str) -> Option<Shape> {
        match self.recording.shape.get(smiles) {
            Some(answer) => *answer,
            None => self.absent("shape", smiles, None),
        }
    }
}

/// What a replay produced, or why it could not.
#[derive(Debug, Serialize)]
#[serde(tag = "outcome", rename_all = "snake_case")]
pub enum Answer {
    Expanded {
        smiles: String,
        expansion: Expansion,
    },
    /// `expand` refused: a branch off the search path, an unreadable product,
    /// or a callee that answered a different number of things than it was
    /// asked about.
    Refused { smiles: String, why: String },
    /// The recording did not cover what the port asked for. **Not** a
    /// difference between implementations: a hole in the input, and reported
    /// as one so that it cannot be read as a finding about either.
    Incomplete {
        smiles: String,
        missing: Vec<String>,
    },
}

/// Replay one recorded expansion. `request` is [`Request`] as JSON.
///
/// The missing-answer check runs **after** `expand`, not during it, because
/// what is missing depends on what the port asked — and what it asks is part
/// of what is being compared (`trees.py`'s `Asked` lens). A port that asked
/// for less would produce a shorter list of misses, which is itself worth
/// seeing rather than being refused up front.
pub fn answer(request: &str) -> Result<Answer, serde_json::Error> {
    let request: Request = serde_json::from_str(request)?;
    let callees = Recorded::new(request.recording);
    let expanded = expand(&callees, &request.smiles, &request.options);
    let missing = callees.missing();
    if !missing.is_empty() {
        return Ok(Answer::Incomplete {
            smiles: request.smiles,
            missing,
        });
    }
    Ok(match expanded {
        Ok(expansion) => Answer::Expanded {
            smiles: request.smiles,
            expansion,
        },
        Err(why) => Answer::Refused {
            smiles: request.smiles,
            why: why.to_string(),
        },
    })
}
