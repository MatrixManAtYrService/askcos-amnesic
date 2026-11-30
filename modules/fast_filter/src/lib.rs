//! `fast_filter`: how plausible a proposed reaction is, 0 to 1.
//!
//! A rewrite of upstream's `fast_filter/fast_filter.py` (`FastFilterScorer`)
//! and the Keras model it loads. Upstream's weights are a TensorFlow
//! SavedModel, so unlike scscore there *is* a framework here — but the graph
//! read node by node is eleven matmuls and two activations with no custom ops
//! and no control flow, and `tf2onnx` does not build on every platform this
//! repository has to build on. So this is a port, and `nix/weights` turns the
//! checkpoint into `weights.bin` + `meta.json`. The reasoning is written out
//! in `nix/weights/convert_fast_filter.py`.
//!
//! The network, in upstream's own naming:
//!
//! ```text
//!   h = elu(pfp @ W_product + b)                      2048 -> 1024
//!   for each of 5 highway blocks:
//!       t = elu(h @ W_transform + b)
//!       g = sigmoid(h @ W_gate + b)
//!       h = t * g + h * (1 - g)
//!   e = elu(rxnfp @ W_reaction + b)                   2048 -> 1024
//!   out = sigmoid(dot(h, e) * W_out + b_out)
//! ```
//!
//! Chemistry stays outside, as in scscore and template relevance: the caller
//! supplies the two fingerprints, so the same code runs natively in tests and
//! in a browser against the WASM chemistry module.
//!
//! Where upstream's behaviour is surprising it is reproduced, not fixed, and
//! marked `UPSTREAM QUIRK`. Four of them decide answers here:
//!
//! - **a SMILES RDKit cannot read scores about 1.0**, the top of the range.
//!   `mol_smi_to_morgan_fp` catches the failure and returns the zero vector,
//!   and the zero input happens to saturate this network's sigmoid — so a
//!   filter that cannot read its input passes everything rather than
//!   rejecting it. Nothing in the weights hints at this, and a port that
//!   raised instead would be more sensible and less equivalent.
//! - **the two inputs are not interchangeable**: the product's fingerprint
//!   feeds the highway trunk, and `pfp - rfp` feeds the other tower. Crossing
//!   them produces plausible numbers for every reaction.
//! - **the reaction input is not a bit vector.** It is a difference of two,
//!   so its entries are -1, 0 and 1.
//! - **agents are ignored.** `evaluate_batch` splits a reaction SMILES on
//!   `>` into three and uses the first and the last.
//!
//! One thing that is *not* a quirk but bounds what equivalence can mean: the
//! trunk is f32 and TensorFlow sums it through Eigen, which blocks and
//! vectorises as it sees fit, and computes `exp` with its own polynomial
//! rather than libm's. Bit-equality is not available from either side, and the
//! comparison is a tolerance; `fast_filter_matches` measures it.

use serde::{Deserialize, Serialize};

#[cfg(target_arch = "wasm32")]
mod wasm;

/// One layer as `meta.json` lists it: name, inputs, outputs.
#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
pub struct LayerShape(pub String, pub usize, pub usize);

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
pub struct Meta {
    /// In the order `weights.bin` holds them.
    pub layers: Vec<LayerShape>,
    pub fp_len: usize,
    pub fp_radius: u32,
    pub use_chirality: bool,
    pub use_features: bool,
    pub hidden: usize,
    pub highways: usize,
}

#[derive(Debug)]
pub enum Error {
    /// `weights.bin` is not the size `meta.json` describes.
    Size { got: usize, want: usize },
    /// The layers are not the architecture this crate implements.
    Shape(String),
    /// A fingerprint of the wrong width: TensorFlow would refuse the shape,
    /// and silently scoring it would be worse than refusing.
    Width { got: usize, want: usize },
    /// A reaction SMILES that is not `reactants>agents>product`.
    Reaction(String),
    Meta(String),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Size { got, want } => write!(f, "weights are {got} floats, meta says {want}"),
            Error::Shape(m) => write!(f, "not upstream's architecture: {m}"),
            Error::Width { got, want } => {
                write!(f, "fingerprint has {got} bits, model wants {want}")
            }
            Error::Reaction(m) => write!(f, "bad reaction SMILES: {m}"),
            Error::Meta(m) => write!(f, "bad meta.json: {m}"),
        }
    }
}

impl std::error::Error for Error {}

struct Layer {
    inputs: usize,
    outputs: usize,
    /// Row-major, `inputs * outputs`: the orientation TensorFlow multiplies in.
    weight: Vec<f32>,
    bias: Vec<f32>,
}

/// The names `meta.json` must carry, in order, for `highways` blocks.
fn expected_layers(fp_len: usize, hidden: usize, highways: usize) -> Vec<(String, usize, usize)> {
    let mut out = vec![("product".to_string(), fp_len, hidden)];
    for block in 0..highways {
        out.push((format!("highway.{block}.transform"), hidden, hidden));
        out.push((format!("highway.{block}.gate"), hidden, hidden));
    }
    out.push(("reaction".to_string(), fp_len, hidden));
    out.push(("out".to_string(), 1, 1));
    out
}

pub struct Filter {
    meta: Meta,
    /// `product`, then transform and gate per block, then `reaction`, `out`.
    layers: Vec<Layer>,
}

/// The shape, never the 14.7 million numbers: a debug print of the weights
/// would be useless in a terminal and enormous in a browser console.
impl std::fmt::Debug for Filter {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(
            f,
            "Filter({} bits, {} wide, {} highway blocks)",
            self.meta.fp_len, self.meta.hidden, self.meta.highways
        )
    }
}

impl Filter {
    /// Load from `meta.json` and the flat `weights.bin`.
    ///
    /// Little-endian f32, each layer as its weight then its bias, in the order
    /// `meta.layers` lists — the format `nix/weights/convert_fast_filter.py`
    /// writes. The names and shapes are checked against the architecture this
    /// crate implements rather than trusted, because a re-trained model with a
    /// different trunk would otherwise be scored by the wrong arithmetic.
    pub fn new(meta: Meta, weights: &[u8]) -> Result<Self, Error> {
        if meta.highways == 0 {
            return Err(Error::Shape("no highway blocks".into()));
        }
        let want = expected_layers(meta.fp_len, meta.hidden, meta.highways);
        if meta.layers.len() != want.len() {
            return Err(Error::Shape(format!(
                "{} layers, {} highway blocks need {}",
                meta.layers.len(),
                meta.highways,
                want.len()
            )));
        }
        let mut floats_wanted = 0usize;
        for (LayerShape(name, inputs, outputs), (want_name, want_in, want_out)) in
            meta.layers.iter().zip(want.iter())
        {
            if name != want_name || inputs != want_in || outputs != want_out {
                return Err(Error::Shape(format!(
                    "layer {name} is {inputs}x{outputs}, expected {want_name} {want_in}x{want_out}"
                )));
            }
            floats_wanted += inputs * outputs + outputs;
        }
        if weights.len() != floats_wanted * 4 {
            return Err(Error::Size { got: weights.len() / 4, want: floats_wanted });
        }

        let mut floats = Vec::with_capacity(floats_wanted);
        for chunk in weights.chunks_exact(4) {
            floats.push(f32::from_le_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]));
        }

        let mut layers = Vec::with_capacity(meta.layers.len());
        let mut at = 0usize;
        for LayerShape(_, inputs, outputs) in &meta.layers {
            let weight = floats[at..at + inputs * outputs].to_vec();
            at += inputs * outputs;
            let bias = floats[at..at + outputs].to_vec();
            at += outputs;
            layers.push(Layer { inputs: *inputs, outputs: *outputs, weight, bias });
        }
        Ok(Filter { meta, layers })
    }

    pub fn meta(&self) -> &Meta {
        &self.meta
    }

    pub fn fingerprint_len(&self) -> usize {
        self.meta.fp_len
    }

    /// The score for one reaction, from the two molecule fingerprints.
    ///
    /// `product` and `reactants` are Morgan bit vectors as floats, which is
    /// how upstream hands them over (`dtype="float32"` over a bit vector).
    /// They are the *molecules'* fingerprints, not the model's two inputs:
    /// the difference is computed here, in one place, as `smiles_to_fp` does.
    pub fn score(&self, product: &[f32], reactants: &[f32]) -> Result<f64, Error> {
        for fingerprint in [product, reactants] {
            if fingerprint.len() != self.meta.fp_len {
                return Err(Error::Width {
                    got: fingerprint.len(),
                    want: self.meta.fp_len,
                });
            }
        }
        // UPSTREAM QUIRK: the model's second input is `pfp - rfp`, a vector of
        // -1, 0 and 1 rather than a bit vector, and the first is the product's
        // fingerprint alone. Upstream's `smiles_to_fp` returns `(pfp, rxnfp)`
        // and `predict` passes `[pfp, rxnfp]` to a model whose inputs are
        // `input_1` and `input_2` in that order.
        let difference: Vec<f32> =
            product.iter().zip(reactants.iter()).map(|(p, r)| p - r).collect();

        // The product tower, then the highway trunk.
        let mut trunk = self.dense(0, product);
        elu(&mut trunk);
        for block in 0..self.meta.highways {
            let transform_at = 1 + block * 2;
            let mut transform = self.dense(transform_at, &trunk);
            elu(&mut transform);
            let mut gate = self.dense(transform_at + 1, &trunk);
            logistic(&mut gate);
            for i in 0..trunk.len() {
                // `t * g + h * (1 - g)`, in upstream's order: Keras computes
                // `ones_like(g) - g` and multiplies, so the rounding of
                // `1 - g` happens before the product rather than after.
                trunk[i] = transform[i] * gate[i] + trunk[i] * (1.0 - gate[i]);
            }
        }

        // The reaction tower.
        let reaction_at = 1 + self.meta.highways * 2;
        let mut reaction = self.dense(reaction_at, &difference);
        elu(&mut reaction);

        // The dot product, then the 1x1 layer and the output sigmoid.
        let mut dot = 0.0f32;
        for (left, right) in trunk.iter().zip(reaction.iter()) {
            dot += left * right;
        }
        let out = &self.layers[reaction_at + 1];
        let mut score = [dot * out.weight[0] + out.bias[0]];
        logistic(&mut score);
        Ok(score[0] as f64)
    }

    /// Scores for several reactions, in order.
    ///
    /// Upstream has a batch path of its own
    /// (`evaluate_batch` / `/fast_filter_evaluate_batch`), which differs only
    /// in stacking the fingerprints and calling the model once. That is a
    /// different accumulation in TensorFlow, so the two are not identical
    /// there — but on this side there is no round trip to save, and nothing
    /// to stack, so this is a loop.
    pub fn scores(&self, reactions: &[(Vec<f32>, Vec<f32>)]) -> Result<Vec<f64>, Error> {
        reactions.iter().map(|(p, r)| self.score(p, r)).collect()
    }

    /// The score for a reaction SMILES, `reactants>agents>product`.
    ///
    /// `fingerprint_of` is the chemistry callback: SMILES in, bit vector out,
    /// and `None` for anything it could not parse — which becomes the zero
    /// fingerprint, as upstream's `mol_smi_to_morgan_fp` does.
    pub fn score_reaction<F>(&self, reaction: &str, mut fingerprint_of: F) -> Result<f64, Error>
    where
        F: FnMut(&str) -> Option<Vec<f32>>,
    {
        // UPSTREAM QUIRK: `evaluate_batch` splits on ">" into exactly three
        // and ignores the middle, so the agents of a reaction SMILES play no
        // part in its score. A string with more or fewer than three parts
        // raises there, so it is refused here.
        let parts: Vec<&str> = reaction.split('>').collect();
        if parts.len() != 3 {
            return Err(Error::Reaction(format!(
                "{reaction:?} has {} parts, want reactants>agents>product",
                parts.len()
            )));
        }
        let zero = || vec![0.0; self.meta.fp_len];
        let product = fingerprint_of(parts[2]).unwrap_or_else(zero);
        let reactants = fingerprint_of(parts[0]).unwrap_or_else(zero);
        self.score(&product, &reactants)
    }

    /// `x @ W + b` for one layer, W row-major `(inputs, outputs)`.
    fn dense(&self, index: usize, x: &[f32]) -> Vec<f32> {
        let layer = &self.layers[index];
        debug_assert_eq!(x.len(), layer.inputs);
        let mut out = layer.bias.clone();
        for i in 0..layer.inputs {
            let value = x[i];
            // Skipping a zero is exact rather than an approximation: it adds
            // nothing, so every other addition happens in the same order on
            // the same values. Reordering the nonzero terms would not be safe
            // — f32 addition is not associative — so that is not done. The
            // fingerprints are sparse and this is the only reason a 2048-wide
            // layer is affordable in a tab.
            if value == 0.0 {
                continue;
            }
            let row = &layer.weight[i * layer.outputs..(i + 1) * layer.outputs];
            for (o, w) in row.iter().enumerate() {
                out[o] += value * w;
            }
        }
        out
    }
}

/// TensorFlow's `Elu`, in its own form: `x` above zero, `exp(x) - 1` below.
///
/// Not `expm1`, which is more accurate near zero and is not what TensorFlow
/// computes — the kernel is `(x < 0).select(x.exp() - 1, x)`, so the
/// cancellation in `exp(x) - 1` is part of upstream's arithmetic.
pub fn elu(values: &mut [f32]) {
    for value in values {
        if *value < 0.0 {
            *value = value.exp() - 1.0;
        }
    }
}

/// TensorFlow's `Sigmoid`: the plain logistic function, with no clamp.
///
/// Unlike scscore's, which clamps to exactly 0 and 1 outside ±10. Keeping the
/// two apart matters: this one saturates by arithmetic, so its ends are *not*
/// exactly comparable the way a clamp's are.
pub fn logistic(values: &mut [f32]) {
    for value in values {
        *value = 1.0 / (1.0 + (-*value).exp());
    }
}

#[cfg(test)]
mod tests;
