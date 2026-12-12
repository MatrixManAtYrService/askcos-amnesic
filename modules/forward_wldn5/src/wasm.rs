//! Browser bindings. The weights arrive as the two files `nix/weights`
//! writes: `meta.json` as text, and `weights.bin` as the floats it is.
//! Everything else crosses as JSON text, which is what the chemistry beside
//! this (`nix/chem/forward.cpp`) writes and reads too.

use crate::{Fragments, Graph, Meta, Outcome, Picked, Predictor as Core};
use wasm_bindgen::prelude::*;

#[wasm_bindgen]
pub struct Predictor(Core);

#[wasm_bindgen]
impl Predictor {
    /// `meta_json`: the models' meta.json. `weights`: their weights.bin as a
    /// Float32Array, which is copied into this module's memory once and
    /// kept as that copy.
    #[wasm_bindgen(constructor)]
    pub fn new(meta_json: &str, weights: Vec<f32>) -> Result<Predictor, JsError> {
        let meta: Meta =
            serde_json::from_str(meta_json).map_err(|e| JsError::new(&format!("bad meta: {e}")))?;
        Ok(Predictor(Core::new(&meta, weights)?))
    }

    /// The models held, as a JSON list of names.
    pub fn models(&self) -> String {
        serde_json::to_string(&self.0.models()).expect("names are text")
    }

    /// The candidates to write out, best first, as JSON: each
    /// `{ candidate, edits: [[atom, atom, bond], ...], score }`.
    pub fn rank(&self, model: &str, graph_json: &str) -> Result<String, JsError> {
        let graph: Graph =
            serde_json::from_str(graph_json).map_err(|e| JsError::new(&format!("bad graph: {e}")))?;
        Ok(serde_json::to_string(&self.0.rank(model, &graph)?)?)
    }

    /// How much room each of the three cuts had, as JSON: for a comparison.
    pub fn margins(&self, model: &str, graph_json: &str) -> Result<String, JsError> {
        let graph: Graph =
            serde_json::from_str(graph_json).map_err(|e| JsError::new(&format!("bad graph: {e}")))?;
        Ok(serde_json::to_string(&self.0.margins(model, &graph)?)?)
    }
}

/// The service's answer for one request, as JSON, from what `rank` picked,
/// the molecules the editing wrote for each of those (`products_json`, a
/// list of lists of SMILES), and what RDKit makes of each of those
/// molecules (`fragments_json`: SMILES to `[canonical, weight]` or null).
#[wasm_bindgen]
pub fn answer(reactants: &str, picked_json: &str, products_json: &str, fragments_json: &str) -> Result<String, JsError> {
    let picked: Vec<Picked> = serde_json::from_str(picked_json)?;
    let products: Vec<Vec<String>> = serde_json::from_str(products_json)?;
    let fragments: Fragments = serde_json::from_str(fragments_json)?;
    if picked.len() != products.len() {
        return Err(JsError::new("a list of products for each candidate picked is required"));
    }
    let outcomes: Vec<Outcome> = crate::outcomes(&picked, &products);
    Ok(serde_json::to_string(&crate::evaluate(reactants, &outcomes, &fragments)?)?)
}
