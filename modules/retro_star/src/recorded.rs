//! The Retro* search driven by a recording of upstream's own callee answers.
//!
//! # Why a recording
//!
//! The same seam, in the same place and for the same reason, as `mcts`'s:
//! upstream's planner runs against a fixed expander table, and what *it* was
//! told — every expansion, every price, every history lookup, every ring
//! count, every canonical form — is recorded and replayed here. A difference
//! is then the planner: which chemical it chose as cheapest, what it called
//! finished, which routes it enumerated.
//!
//! One addition over `mcts`'s recording: the **ring count**, because
//! `number_of_rings` is upstream's default value function and so an input to
//! every cost in the tree. It is asked for once per *occurrence* of a
//! chemical, not once per chemical, since Retro\* creates a fresh node each
//! time.
//!
//! The pricer is the reason this cannot be skipped even with a fixed table.
//! Buyability is what *ends* the search, it comes from a 739,719-row
//! catalogue in Mongo, and under the default `termination_logic` of
//! `{"and": ["buyable"]}` a chemical is terminal if and only if `bool(ppg)`.
//! So the catalogue decides the shape of the tree, and two implementations
//! that looked it up separately could differ because one of them read a
//! different row.
//!
//! # A hole in the recording is not a finding
//!
//! Upstream's API clients answer neutrally when they fail — the pricer
//! returns `0.0` whether the molecule is unpurchasable or the service is
//! unreachable, the historian returns zeroes — so a recording that is merely
//! *short* looks like a service that said "no". That would make the port
//! answer a different question while the comparison reported agreement about
//! it. [`Recorded`] therefore remembers everything it was asked for and could
//! not find, and [`answer`] refuses such a search, naming the gaps.
//!
//! What a recording may legitimately contain:
//!
//! - `canonical["x"] = null` — RDKit could not read it. Unlike MCTS,
//!   upstream's planner has no guard for this and raises, so the port refuses
//!   the search rather than dropping the precursor.
//! - `expansions["x"] = []` — a dead end. The expander answered, and the
//!   answer was "nothing": upstream's `_update` then marks the chemical done.

use std::cell::RefCell;
use std::collections::HashMap;

use serde::{Deserialize, Serialize};

use crate::{search, Callees, Expansion, History, Options, Price};

/// What upstream's callees answered, keyed by what they were asked.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Recording {
    /// One expansion per chemical the search asked about. An empty list is a
    /// dead end and is a real answer; an absent key is a hole.
    pub expansions: HashMap<String, Vec<Expansion>>,
    /// `Chem.MolToSmiles(Chem.MolFromSmiles(x), isomericSmiles=True)`, with
    /// `None` for what RDKit could not read.
    pub canonical: HashMap<String, Option<String>>,
    pub price: HashMap<String, Price>,
    pub historian: HashMap<String, History>,
    /// Only asked for when `max_scscore` is set.
    pub scscore: HashMap<String, f64>,
    /// `number_of_rings`, upstream's default value function. Asked for every
    /// chemical the search creates, terminal ones included.
    pub rings: HashMap<String, usize>,
}

/// One search to replay: the target, the options, and the answers.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Request {
    pub target: String,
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

    /// What was asked for and not recorded, deduplicated, in the order asked.
    pub fn missing(&self) -> Vec<String> {
        let mut seen: Vec<String> = Vec::new();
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
    fn expand_one(&self, smiles: &str) -> Vec<Expansion> {
        match self.recording.expansions.get(smiles) {
            Some(results) => results.clone(),
            // Not an empty list: that is upstream's "nothing can make this",
            // and answering it here would turn a hole into a dead end and the
            // dead end into a tree that looks smaller for a reason nobody
            // recorded.
            None => self.absent("expand_one", smiles, Vec::new()),
        }
    }

    fn price(&self, smiles: &str) -> Price {
        match self.recording.price.get(smiles) {
            Some(price) => price.clone(),
            None => self.absent("price", smiles, Price::default()),
        }
    }

    fn historian(&self, smiles: &str) -> History {
        match self.recording.historian.get(smiles) {
            Some(history) => *history,
            None => self.absent("historian", smiles, History::default()),
        }
    }

    fn scscore(&self, smiles: &str) -> f64 {
        match self.recording.scscore.get(smiles) {
            Some(value) => *value,
            None => self.absent("scscore", smiles, f64::NAN),
        }
    }

    fn rings(&self, smiles: &str) -> usize {
        match self.recording.rings.get(smiles) {
            Some(value) => *value,
            None => self.absent("rings", smiles, 0),
        }
    }

    fn canonicalize(&self, smiles: &str) -> Option<String> {
        match self.recording.canonical.get(smiles) {
            // A recorded `null` is RDKit's own failure, which is an answer.
            Some(answer) => answer.clone(),
            None => self.absent("canonicalize", smiles, None),
        }
    }
}

/// What a replay produced, or why it could not.
#[derive(Debug, Serialize)]
#[serde(tag = "outcome", rename_all = "snake_case")]
pub enum Answer {
    /// The search ran. `payload` is upstream's own answer shape, so one
    /// reader serves both arms; see [`Searched::payload`].
    Searched {
        target: String,
        payload: serde_json::Value,
        /// What the expander was asked, in order.
        asked: Vec<String>,
    },
    /// The request asks for something this crate does not do.
    Refused { target: String, why: String },
    /// The recording did not cover what the search asked for. **Not** a
    /// difference between implementations: a hole in the input.
    Incomplete {
        target: String,
        missing: Vec<String>,
    },
}

/// Replay one recorded search. `request` is [`Request`] as JSON.
///
/// The missing-answer check runs **after** the search, because what is
/// missing depends on what the search asked — and what it asks is itself part
/// of what is being compared (`trees.py`'s `Asked` lens). A port that asked
/// for less would come up short of less, and that is worth seeing rather than
/// being refused up front.
pub fn answer(request: &str) -> Result<Answer, serde_json::Error> {
    let request: Request = serde_json::from_str(request)?;
    let callees = Recorded::new(request.recording);
    let searched = search(&callees, &request.target, request.options);
    let missing = callees.missing();
    if !missing.is_empty() {
        return Ok(Answer::Incomplete {
            target: request.target,
            missing,
        });
    }
    Ok(match searched {
        Ok(searched) => Answer::Searched {
            target: request.target,
            payload: searched.payload(),
            asked: searched.asked,
        },
        Err(why) => Answer::Refused {
            target: request.target,
            why: why.to_string(),
        },
    })
}
