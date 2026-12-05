//! Browser bindings. One function, because one expansion is the whole unit.
//!
//! The recording arrives as JSON and the answer leaves as JSON rather than as
//! a structured `JsValue`, for two reasons. A recording is a file on the
//! comparison's side — written by Python, read here — so JSON is the format
//! either way and converting through `JsValue` would add a shape that has to
//! be kept in step with the Rust one by hand. And the answer is a *recording*
//! too: the thing that gets digested and compared, so it wants one canonical
//! text rather than an object whose key order depends on the bridge.
//!
//! The page will not use this. In the page the callees are live — the
//! chemistry module, the ONNX session, the Parquet pricer — and the trait
//! takes them directly. This is the verification seam: see `recorded.rs` for
//! why the comparison replays answers instead of making calls.

use wasm_bindgen::prelude::*;

/// Replay one recorded expansion. `request` is `Request` as JSON; the answer
/// is `Answer` as JSON, which says `expanded`, `refused` or `incomplete`.
///
/// A malformed request is an error rather than an `Answer`: the three answer
/// kinds are things that happened to an expansion, and JSON that does not
/// parse is not one of them.
#[wasm_bindgen(js_name = expandRecorded)]
pub fn expand_recorded(request: &str) -> Result<String, JsError> {
    let answered = crate::answer(request)
        .map_err(|e| JsError::new(&format!("the request is not a recording: {e}")))?;
    serde_json::to_string(&answered)
        .map_err(|e| JsError::new(&format!("the answer will not serialise: {e}")))
}
