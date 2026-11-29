//! Browser bindings. The weights arrive as the two files `nix/weights`
//! writes, so a page fetches `meta.json` and `weights.bin` and hands them
//! over unchanged.

use crate::{Meta, Scorer as Core};
use wasm_bindgen::prelude::*;

#[wasm_bindgen]
pub struct Scorer(Core);

#[wasm_bindgen]
impl Scorer {
    /// `meta_json`: the model's meta.json. `weights`: its weights.bin.
    #[wasm_bindgen(constructor)]
    pub fn new(meta_json: &str, weights: &[u8]) -> Result<Scorer, JsError> {
        let meta: Meta =
            serde_json::from_str(meta_json).map_err(|e| JsError::new(&format!("bad meta: {e}")))?;
        Ok(Scorer(Core::new(meta, weights)?))
    }

    #[wasm_bindgen(getter, js_name = fingerprintLen)]
    pub fn fingerprint_len(&self) -> usize {
        self.0.fingerprint_len()
    }

    /// The score for one fingerprint, as upstream's `/scscore` returns it.
    pub fn score(&self, fingerprint: &[f32]) -> Result<f64, JsError> {
        Ok(self.0.score(fingerprint)?)
    }

    /// The score for a SMILES, components and all.
    ///
    /// `fingerprint(smiles)` must return a Float32Array of the model's width,
    /// or null for a molecule it could not parse — which is scored 0.0, as
    /// upstream scores one RDKit rejected.
    #[wasm_bindgen(js_name = scoreSmiles)]
    pub fn score_smiles(&self, smiles: &str, fingerprint: &js_sys::Function) -> Result<f64, JsError> {
        let width = self.0.fingerprint_len();
        let mut failed: Option<String> = None;
        let score = self.0.score_smiles(smiles, |part| {
            match fingerprint.call1(&JsValue::NULL, &JsValue::from_str(part)) {
                Err(e) => {
                    failed = Some(format!("{e:?}"));
                    None
                }
                Ok(value) if value.is_null() || value.is_undefined() => None,
                Ok(value) => match value.dyn_into::<js_sys::Float32Array>() {
                    Ok(array) if array.length() as usize == width => Some(array.to_vec()),
                    Ok(array) => {
                        failed = Some(format!("fingerprint has {} bits, want {width}", array.length()));
                        None
                    }
                    Err(_) => {
                        failed = Some("fingerprint did not return a Float32Array".to_string());
                        None
                    }
                },
            }
        })?;
        // A callback that threw is an error, not a zero-fingerprint molecule:
        // the two are different, and conflating them would turn a broken
        // chemistry module into a page full of plausible 0.0s.
        if let Some(why) = failed {
            return Err(JsError::new(&why));
        }
        Ok(score)
    }
}
