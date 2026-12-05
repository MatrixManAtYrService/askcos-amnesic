//! Browser bindings. The weights arrive as the two files `nix/weights`
//! writes, so a page fetches `meta.json` and `weights.bin` and hands them
//! over unchanged.

use crate::{Filter as Core, Meta};
use wasm_bindgen::prelude::*;

#[wasm_bindgen]
pub struct Filter(Core);

#[wasm_bindgen]
impl Filter {
    /// `meta_json`: the model's meta.json. `weights`: its weights.bin.
    #[wasm_bindgen(constructor)]
    pub fn new(meta_json: &str, weights: &[u8]) -> Result<Filter, JsError> {
        let meta: Meta =
            serde_json::from_str(meta_json).map_err(|e| JsError::new(&format!("bad meta: {e}")))?;
        Ok(Filter(Core::new(meta, weights)?))
    }

    #[wasm_bindgen(getter, js_name = fingerprintLen)]
    pub fn fingerprint_len(&self) -> usize {
        self.0.fingerprint_len()
    }

    /// The score for one reaction, from the product's and the reactants'
    /// fingerprints — in that order, which is not symmetric.
    pub fn score(&self, product: &[f32], reactants: &[f32]) -> Result<f64, JsError> {
        Ok(self.0.score(product, reactants)?)
    }

    /// The score for a reaction SMILES, as `/fast_filter_evaluate` returns it.
    ///
    /// `fingerprint(smiles)` must return a Float32Array of the model's width,
    /// or null for a molecule it could not parse — which becomes the zero
    /// fingerprint, as upstream's does.
    #[wasm_bindgen(js_name = scoreReaction)]
    pub fn score_reaction(
        &self,
        reaction: &str,
        fingerprint: &js_sys::Function,
    ) -> Result<f64, JsError> {
        let width = self.0.fingerprint_len();
        let mut failed: Option<String> = None;
        let score = self.0.score_reaction(reaction, |part| {
            match fingerprint.call1(&JsValue::NULL, &JsValue::from_str(part)) {
                Err(e) => {
                    failed = Some(format!("{e:?}"));
                    None
                }
                Ok(value) if value.is_null() || value.is_undefined() => None,
                Ok(value) => match value.dyn_into::<js_sys::Float32Array>() {
                    Ok(array) if array.length() as usize == width => Some(array.to_vec()),
                    Ok(array) => {
                        failed =
                            Some(format!("fingerprint has {} bits, want {width}", array.length()));
                        None
                    }
                    Err(_) => {
                        failed = Some("fingerprint did not return a Float32Array".to_string());
                        None
                    }
                },
            }
        })?;
        // A callback that threw is an error, not an unreadable molecule: here
        // the two are especially different, because an unreadable molecule
        // scores near 1.0 and so a broken chemistry module would produce a
        // page of confident approvals.
        if let Some(why) = failed {
            return Err(JsError::new(&why));
        }
        Ok(score)
    }
}
