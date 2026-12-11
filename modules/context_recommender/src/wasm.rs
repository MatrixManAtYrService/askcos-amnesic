//! Browser bindings. The weights arrive as the two files `nix/weights`
//! writes: `meta.json` as text, and `weights.bin` as the floats it is.

use crate::{Meta, Recommender as Core};
use wasm_bindgen::prelude::*;

#[wasm_bindgen]
pub struct Recommender(Core);

#[wasm_bindgen]
impl Recommender {
    /// `meta_json`: the model's meta.json. `weights`: its weights.bin as a
    /// Float32Array, which is copied into this module's memory once and
    /// kept as that copy.
    #[wasm_bindgen(constructor)]
    pub fn new(meta_json: &str, weights: Vec<f32>) -> Result<Recommender, JsError> {
        let meta: Meta =
            serde_json::from_str(meta_json).map_err(|e| JsError::new(&format!("bad meta: {e}")))?;
        Ok(Recommender(Core::new(meta, weights)?))
    }

    #[wasm_bindgen(getter, js_name = fingerprintLen)]
    pub fn fingerprint_len(&self) -> usize {
        self.0.fingerprint_len()
    }

    /// `/api/v1/condition_uncleaned`'s answer as JSON, from the on bits of
    /// the product's and the reactants' fingerprints.
    pub fn uncleaned(
        &self,
        product_bits: &[u32],
        reactant_bits: &[u32],
        n_conditions: f64,
        with_smiles: bool,
        return_scores: bool,
    ) -> Result<String, JsError> {
        let answer = self.0.uncleaned(
            product_bits,
            reactant_bits,
            n_conditions as i64,
            with_smiles,
            return_scores,
        )?;
        Ok(serde_json::to_string(&answer)?)
    }

    /// `/api/v1/condition_cleaned`'s answer as JSON.
    pub fn cleaned(
        &self,
        product_bits: &[u32],
        reactant_bits: &[u32],
        n_conditions: f64,
    ) -> Result<String, JsError> {
        Ok(serde_json::to_string(&self.0.cleaned(product_bits, reactant_bits, n_conditions as i64)?)?)
    }

    /// The eighteen combinations before they are named, as JSON: each the
    /// five indices, the temperature and the score. What a comparison reads.
    pub fn combos(&self, product_bits: &[u32], reactant_bits: &[u32]) -> Result<String, JsError> {
        let combos = self.0.combos(product_bits, reactant_bits)?;
        let rows: Vec<(usize, usize, usize, usize, usize, f64, f64)> = combos
            .iter()
            .map(|combo| {
                let [c1, s1, s2, r1, r2] = combo.indices;
                (c1, s1, s2, r1, r2, combo.temperature as f64, combo.score as f64)
            })
            .collect();
        Ok(serde_json::to_string(&rows)?)
    }
}
