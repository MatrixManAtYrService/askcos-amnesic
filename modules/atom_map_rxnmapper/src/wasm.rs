//! Browser bindings. The network is not here: it is an ONNX graph the page
//! runs (`nix/weights/convert_rxnmapper.py`), and its one output crosses
//! into this module as the floats it is. Everything else crosses as JSON
//! text, which is what the chemistry beside this (`nix/chem/mapper.cpp`)
//! writes and reads too.

use crate::{Graph, Mapper as Core, Meta};
use wasm_bindgen::prelude::*;

#[wasm_bindgen]
pub struct Mapper(Core);

#[wasm_bindgen]
impl Mapper {
    /// `meta_json`: the model's meta.json, for its vocabulary.
    #[wasm_bindgen(constructor)]
    pub fn new(meta_json: &str) -> Result<Mapper, JsError> {
        let meta: Meta =
            serde_json::from_str(meta_json).map_err(|e| JsError::new(&format!("bad meta: {e}")))?;
        Ok(Mapper(Core::new(meta)?))
    }

    /// The network's input for a reaction: `[CLS]`, its tokens, `[SEP]`.
    pub fn encode(&self, reaction: &str) -> Result<Vec<i32>, JsError> {
        Ok(self.0.encode(reaction)?.into_iter().map(|id| id as i32).collect())
    }

    /// The mapping, as JSON: `{ vector, confidences, confidence, margin }`.
    /// `attention` is the network's answer for `encode(reaction)`, row by
    /// row, with any padding already cut away.
    pub fn map(&self, reaction: &str, graph_json: &str, attention: Vec<f32>) -> Result<String, JsError> {
        let graph: Graph =
            serde_json::from_str(graph_json).map_err(|e| JsError::new(&format!("bad graph: {e}")))?;
        Ok(serde_json::to_string(&self.0.map(reaction, &graph, &attention)?)?)
    }
}
