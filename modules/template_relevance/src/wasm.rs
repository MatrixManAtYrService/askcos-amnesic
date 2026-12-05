//! Browser bindings. JSON strings cross the boundary: the response is what
//! gets cached and compared, so it is produced here, once.

use crate::{Options, TemplateSet as Core};
use wasm_bindgen::prelude::*;

#[wasm_bindgen]
pub struct TemplateSet(Core);

#[wasm_bindgen]
impl TemplateSet {
    /// `jsonl`: the model's templates.jsonl.
    #[wasm_bindgen(constructor)]
    pub fn new(jsonl: &str) -> Result<TemplateSet, JsError> {
        Ok(TemplateSet(Core::from_jsonl(jsonl)?))
    }

    #[wasm_bindgen(getter)]
    pub fn length(&self) -> usize {
        self.0.len()
    }

    /// Upstream's per-product result, as a JSON string.
    ///
    /// `options_json`: `{max_num_templates?, max_cum_prob?, attribute_filter?}`.
    /// `run(reactionSmarts, productSmiles)` must return an array of precursor
    /// SMILES, and may throw to have the template skipped.
    pub fn predict(
        &self,
        smiles: &str,
        logits: &[f32],
        options_json: &str,
        run: &js_sys::Function,
    ) -> Result<String, JsError> {
        let options: Options = serde_json::from_str(options_json)
            .map_err(|e| JsError::new(&format!("bad options: {e}")))?;
        let prediction = self.0.predict(smiles, logits, &options, |smarts, product| {
            let returned = run
                .call2(&JsValue::NULL, &JsValue::from_str(smarts), &JsValue::from_str(product))
                .map_err(|e| format!("{e:?}"))?;
            let array: js_sys::Array =
                returned.dyn_into().map_err(|_| "run did not return an array".to_string())?;
            array
                .iter()
                .map(|v| v.as_string().ok_or_else(|| "run returned a non-string".to_string()))
                .collect()
        })?;
        Ok(serde_json::to_string(&prediction)?)
    }
}
