//! Browser bindings. One function, because one search is the whole unit.
//!
//! JSON in and JSON out, for the same two reasons as `expand_one`'s bridge: a
//! recording is a file on the comparison's side, written by Python and read
//! here, and the answer is a recording too — the thing that gets compared, so
//! it wants one canonical text rather than an object whose key order depends
//! on the bridge.
//!
//! The page will not use this. There the callees are live — the expansion
//! crate, the Parquet pricer, the chemistry module — and the trait takes them
//! directly. This is the verification seam; see `recorded.rs`.
//!
//! The export is named for the planner rather than for "search", because the
//! page will carry both this and `mcts`'s and a reader should not have to
//! check which module a `searchRecorded` came from.

use wasm_bindgen::prelude::*;

/// Replay one recorded search. `request` is `Request` as JSON; the answer is
/// `Answer` as JSON, which says `searched`, `refused` or `incomplete`.
#[wasm_bindgen(js_name = retroStarRecorded)]
pub fn retro_star_recorded(request: &str) -> Result<String, JsError> {
    let answered = crate::answer(request)
        .map_err(|e| JsError::new(&format!("the request is not a recording: {e}")))?;
    serde_json::to_string(&answered)
        .map_err(|e| JsError::new(&format!("the answer will not serialise: {e}")))
}
