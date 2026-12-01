//! Browser binding. One function, and it takes a batch.
//!
//! JSON in, JSON out, as `expand_one`'s binding does and for the same two
//! reasons: the thing on the other side is a file the comparison reads, and a
//! `JsValue` shape would be a second definition of [`crate::Answer`] kept in
//! step by hand.
//!
//! **Batched, with no single-molecule entry point.** The page's reference-data
//! rule is that every lookup is batched, and a convenience function that asks
//! about one molecule is how a loop over one-at-a-time queries gets written by
//! accident. One molecule is a batch of one.
//!
//! The rows come from the caller, not from here: in the page DuckDB-WASM runs
//! the `WHERE smiles IN (...)` and hands the result over. See `lib.rs` for why
//! the split is there and PLAN.md's phase 3 for why the engine is DuckDB.

use serde::{Deserialize, Serialize};
use wasm_bindgen::prelude::*;

/// One molecule, and the rows a query for it returned, in storage order.
#[derive(Deserialize)]
struct Case {
    smiles: String,
    rows: Vec<crate::Row>,
}

#[derive(Deserialize)]
struct Request {
    cases: Vec<Case>,
}

#[derive(Serialize)]
struct Answers {
    answers: Vec<crate::Answer>,
}

/// Answer for every molecule in `request`, which is `{"cases": [{"smiles",
/// "rows"}]}`. The answers come back in the order they were asked.
///
/// Malformed JSON is an error rather than an answer of `0.0`: upstream turns
/// every failure it meets into "not purchasable", and this is not one of those
/// failures — it is the caller handing over something that is not a question.
/// Reporting it as a miss would make a broken query indistinguishable from an
/// empty catalogue, which is the one confusion this crate's documentation
/// spends its length on.
#[wasm_bindgen(js_name = priced)]
pub fn priced(request: &str) -> Result<String, JsError> {
    let asked: Request = serde_json::from_str(request)
        .map_err(|e| JsError::new(&format!("the request is not a batch of cases: {e}")))?;
    let answers = Answers {
        answers: asked
            .cases
            .iter()
            .map(|case| crate::priced(&case.smiles, &case.rows))
            .collect(),
    };
    serde_json::to_string(&answers)
        .map_err(|e| JsError::new(&format!("the answers will not serialise: {e}")))
}
