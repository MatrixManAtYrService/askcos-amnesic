//! `context_recommender`, v1: reaction conditions for a reaction.
//!
//! A rewrite of upstream's `app/v1/services/predictor.py`
//! (`NeuralNetContextRecommender`) and the Keras model it loads, which is
//! what the routes under `/api/context-recommender/v1/` answer from and what
//! upstream's frontend asks on its Condition Recommendation tab. The v2
//! models (`/v2/condition/FP`, `/v2/condition/GRAPH` and the two `predict`
//! routes) are other networks with other weights, and are not here.
//!
//! The network is twenty-four dense layers. Like fast_filter's it is ported
//! and not converted, and here the reason is stronger: upstream does not run
//! the graph once. It cuts it into seven pieces and calls them 51 times a
//! reaction, in five nested loops, feeding each choice back in as a one-hot
//! input to the next. An exported graph would carry the layers and none of
//! that, and that is the part with the decisions in it.
//!
//! ```text
//!   trunk = relu(relu([pfp, pfp - rfp] @ fp_transform1) @ fp_transform2)
//!   for each head in c1, s1, s2, r1, r2 (catalyst, two solvents, two reagents):
//!       p     = softmax(tanh(relu([trunk, chosen...] @ h1) @ h2) @ out)
//!       for each of the head's top k of p:
//!           chosen += relu(onehot @ dense)
//!   T = relu([trunk, all five chosen] @ T_h1) @ T
//! ```
//!
//! with k = 2, 3, 1, 3, 1: eighteen combinations a reaction, each scored by
//! the product of its five probabilities, and ranked.
//!
//! Chemistry stays outside, as everywhere: the caller supplies the on bits of
//! the product's and the reactants' fingerprints.
//!
//! Where upstream's behaviour is surprising it is reproduced, and marked
//! `UPSTREAM QUIRK`:
//!
//! - **two combinations that score alike are an error**, not a tie. The
//!   ranking asks `scipy.stats.rankdata` for ranks and then looks for the
//!   whole numbers 1 to 18 among them; tied scores get a shared fractional
//!   rank, the lookup raises, and the route answers 500.
//! - **the count asked for is a Python slice**, so a negative one counts
//!   from the end, and the uncleaned route applies it to its conditions
//!   twice: `-1` is sixteen conditions and seventeen scores. Found by
//!   asking upstream (run 130); the port had read it as seventeen of each.
//! - **the solvent scores are read by splitting lines on commas**, so the one
//!   solvent whose name has a comma in it is kept under half its name, and a
//!   solvent the file lists without a score is scored 7 where one the file
//!   does not list has no score at all. That reading is done once, where the
//!   weights are converted (`nix/weights/convert_context.py`), and arrives
//!   here as `meta.ehs`.
//! - **the labels are what was in the training data**: an empty string where
//!   there was nothing, and a name ("Reaxys Name ...") where there was no
//!   structure. `with_smiles` drops the names and nothing else.
//!
//! What bounds equivalence: the network is f32 and TensorFlow sums it
//! through Eigen, in its own order. The probabilities agree to a tolerance.
//! But each head's top k is a decision, so two candidates closer than that
//! tolerance could be taken in the other order by the other side; the
//! comparison counts how close the nearest came
//! (`docs/equivalence/context_recommender.md`).

use std::collections::BTreeMap;

use serde::{Deserialize, Serialize};

#[cfg(target_arch = "wasm32")]
mod wasm;

/// The heads in the order upstream predicts them, which is the order each is
/// conditioned on the ones before: catalyst, solvent 1, solvent 2, reagent
/// 1, reagent 2.
pub const HEADS: [&str; 5] = ["c1", "s1", "s2", "r1", "r2"];

/// `predict_top_combos`'s rank thresholds: how many of each head's
/// candidates are followed. They are that function's defaults and no route
/// passes others.
pub const RANKS: [usize; 5] = [2, 3, 1, 3, 1];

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
    /// For each head, the name of each of its outputs.
    pub labels: BTreeMap<String, Vec<String>>,
    /// A solvent's EHS score, as upstream's loader reads its file.
    pub ehs: BTreeMap<String, i64>,
}

#[derive(Debug)]
pub enum Error {
    /// `weights.bin` is not the size `meta.json` describes.
    Size { got: usize, want: usize },
    /// The layers are not the architecture this crate implements.
    Shape(String),
    /// A fingerprint bit past the model's width.
    Bit { got: u32, width: usize },
    /// UPSTREAM QUIRK: two of the eighteen combinations scored alike, which
    /// upstream's ranking cannot order.
    Tied,
    Meta(String),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Size { got, want } => write!(f, "weights are {got} floats, meta says {want}"),
            Error::Shape(m) => write!(f, "not upstream's architecture: {m}"),
            Error::Bit { got, width } => write!(f, "fingerprint bit {got} of a {width}-bit model"),
            Error::Tied => write!(
                f,
                "two conditions scored alike; upstream's ranking fails on a tie and its route answers 500"
            ),
            Error::Meta(m) => write!(f, "bad meta.json: {m}"),
        }
    }
}

impl std::error::Error for Error {}

/// Where one layer is in the one block of floats.
struct Layer {
    inputs: usize,
    outputs: usize,
    /// Row-major, `inputs * outputs`: the orientation Keras multiplies in.
    weight_at: usize,
    bias_at: usize,
}

/// The names and shapes `meta.json` must carry, in order.
///
/// `trunk`, `hidden` and `embed` are upstream's 1000, 300 and 100; they are
/// read off the layers and then every layer is held to them, so a toy model
/// in a test is checked by the rule the real one is.
fn expected_layers(
    fp_len: usize,
    trunk: usize,
    hidden: usize,
    embed: usize,
    widths: &[usize; 5],
) -> Vec<(String, usize, usize)> {
    let mut out = vec![
        ("fp_transform1".to_string(), 2 * fp_len, trunk),
        ("fp_transform2".to_string(), trunk, trunk),
    ];
    let mut seen = trunk;
    for (head, width) in HEADS.iter().zip(widths.iter()) {
        out.push((format!("{head}_h1"), seen, hidden));
        out.push((format!("{head}_h2"), hidden, hidden));
        out.push((head.to_string(), hidden, *width));
        out.push((format!("{head}_dense"), *width, embed));
        seen += embed;
    }
    out.push(("T_h1".to_string(), seen, hidden));
    out.push(("T".to_string(), hidden, 1));
    out
}

// Positions in `layers`, which `expected_layers` fixes.
const FP1: usize = 0;
const FP2: usize = 1;
const fn head_h1(head: usize) -> usize {
    2 + 4 * head
}
const T_H1: usize = 22;
const T_OUT: usize = 23;

/// One of the eighteen: which output of each head, the temperature the
/// network gives for them together, and the product of their probabilities.
#[derive(Debug, Clone, PartialEq)]
pub struct Combo {
    pub indices: [usize; 5],
    pub temperature: f32,
    pub score: f32,
}

/// `/condition_uncleaned`'s answer. A condition is temperature, solvents,
/// reagents, catalyst, the solvents' EHS score and whether that score is the
/// best among the conditions returned.
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Uncleaned {
    pub conditions: Vec<(f64, String, String, String, Option<f64>, bool)>,
    pub scores: Option<Vec<f64>>,
}

pub struct Recommender {
    meta: Meta,
    floats: Vec<f32>,
    layers: Vec<Layer>,
    widths: [usize; 5],
}

/// The shape, never the 38 million numbers.
impl std::fmt::Debug for Recommender {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "Recommender({} bits, heads of {:?})", self.meta.fp_len, self.widths)
    }
}

impl Recommender {
    /// Load from `meta.json` and the floats of `weights.bin`: each layer as
    /// its weight then its bias, in the order `meta.layers` lists, which is
    /// what `nix/weights/convert_context.py` writes.
    ///
    /// The floats are taken whole and kept as they arrive. The first layer
    /// alone is 131 MB, and a copy a layer would hold the model twice in a
    /// memory that can grow and never shrink.
    pub fn new(meta: Meta, floats: Vec<f32>) -> Result<Self, Error> {
        if meta.layers.len() != 24 {
            return Err(Error::Shape(format!("{} layers, this network has 24", meta.layers.len())));
        }
        let trunk = meta.layers[FP1].2;
        let hidden = meta.layers[head_h1(0)].2;
        let embed = meta.layers[head_h1(0) + 3].2;
        let mut widths = [0usize; 5];
        for (head, width) in widths.iter_mut().enumerate() {
            *width = meta.layers[head_h1(head) + 2].2;
        }
        let want = expected_layers(meta.fp_len, trunk, hidden, embed, &widths);
        let mut layers = Vec::with_capacity(want.len());
        let mut at = 0usize;
        for (LayerShape(name, inputs, outputs), (want_name, want_in, want_out)) in
            meta.layers.iter().zip(want.iter())
        {
            if name != want_name || inputs != want_in || outputs != want_out {
                return Err(Error::Shape(format!(
                    "layer {name} is {inputs}x{outputs}, expected {want_name} {want_in}x{want_out}"
                )));
            }
            layers.push(Layer {
                inputs: *inputs,
                outputs: *outputs,
                weight_at: at,
                bias_at: at + inputs * outputs,
            });
            at += inputs * outputs + outputs;
        }
        if floats.len() != at {
            return Err(Error::Size { got: floats.len(), want: at });
        }
        for (head, width) in HEADS.iter().zip(widths.iter()) {
            let named = meta.labels.get(*head).map(Vec::len);
            if named != Some(*width) {
                return Err(Error::Meta(format!(
                    "{head} has {width} outputs and {} labels",
                    named.map_or("no".to_string(), |n| n.to_string())
                )));
            }
        }
        Ok(Recommender { meta, floats, layers, widths })
    }

    /// The same from the file's bytes: little-endian f32.
    pub fn from_bytes(meta: Meta, weights: &[u8]) -> Result<Self, Error> {
        let floats = weights
            .chunks_exact(4)
            .map(|chunk| f32::from_le_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]))
            .collect();
        Self::new(meta, floats)
    }

    pub fn meta(&self) -> &Meta {
        &self.meta
    }

    pub fn fingerprint_len(&self) -> usize {
        self.meta.fp_len
    }

    fn weight(&self, index: usize) -> &[f32] {
        let layer = &self.layers[index];
        &self.floats[layer.weight_at..layer.weight_at + layer.inputs * layer.outputs]
    }

    fn bias(&self, index: usize) -> &[f32] {
        let layer = &self.layers[index];
        &self.floats[layer.bias_at..layer.bias_at + layer.outputs]
    }

    /// `x @ W + b`. A zero adds nothing, so skipping one is exact; the
    /// nonzero terms are added in the order of their inputs.
    fn dense(&self, index: usize, x: &[f32]) -> Vec<f32> {
        let layer = &self.layers[index];
        debug_assert_eq!(x.len(), layer.inputs);
        let weight = self.weight(index);
        let mut out = self.bias(index).to_vec();
        for (i, value) in x.iter().enumerate() {
            if *value == 0.0 {
                continue;
            }
            let row = &weight[i * layer.outputs..(i + 1) * layer.outputs];
            for (o, w) in row.iter().enumerate() {
                out[o] += value * w;
            }
        }
        out
    }

    /// The same over the few inputs that are not zero, as `(input, value)`.
    fn dense_sparse(&self, index: usize, x: &[(usize, f32)]) -> Vec<f32> {
        let layer = &self.layers[index];
        let weight = self.weight(index);
        let mut out = self.bias(index).to_vec();
        for (i, value) in x {
            let row = &weight[i * layer.outputs..(i + 1) * layer.outputs];
            for (o, w) in row.iter().enumerate() {
                out[o] += value * w;
            }
        }
        out
    }

    /// The eighteen combinations for one reaction, best first, from the on
    /// bits of the product's and the reactants' fingerprints.
    ///
    /// `predict_top_combos` with nothing given by the user, then its ranking.
    pub fn combos(&self, product: &[u32], reactants: &[u32]) -> Result<Vec<Combo>, Error> {
        let width = self.meta.fp_len;
        let mut pfp = vec![false; width];
        let mut rfp = vec![false; width];
        for (bits, into) in [(product, &mut pfp), (reactants, &mut rfp)] {
            for bit in bits {
                if *bit as usize >= width {
                    return Err(Error::Bit { got: *bit, width });
                }
                into[*bit as usize] = true;
            }
        }
        // The model's two inputs, end to end: the product's fingerprint, and
        // the product's less the reactants', whose entries are -1, 0 and 1.
        let mut input: Vec<(usize, f32)> = Vec::new();
        for (i, on) in pfp.iter().enumerate() {
            if *on {
                input.push((i, 1.0));
            }
        }
        for i in 0..width {
            match (pfp[i], rfp[i]) {
                (true, false) => input.push((width + i, 1.0)),
                (false, true) => input.push((width + i, -1.0)),
                _ => {}
            }
        }
        let mut first = self.dense_sparse(FP1, &input);
        relu(&mut first);
        // `dropout_1` follows, and does nothing when a model is not training.
        let mut trunk = self.dense(FP2, &first);
        relu(&mut trunk);

        let mut out = Vec::with_capacity(RANKS.iter().product());
        self.descend(0, &trunk, &mut [0; 5], None, &mut out);

        // UPSTREAM QUIRK: `num_combos + 1 - rankdata(scores)` and then
        // `ranks.index(i + 1)` for each i. Where no two scores are equal
        // that is the order of the scores, highest first. Where two are, they
        // share a rank that is not a whole number, `index` raises, and
        // `get_n_conditions` answers `[[]]`, which the route cannot unpack.
        for (i, one) in out.iter().enumerate() {
            if out[..i].iter().any(|other| other.score == one.score) {
                return Err(Error::Tied);
            }
        }
        out.sort_by(|a, b| b.score.partial_cmp(&a.score).unwrap_or(std::cmp::Ordering::Equal));
        Ok(out)
    }

    fn descend(
        &self,
        head: usize,
        seen: &[f32],
        indices: &mut [usize; 5],
        score: Option<f32>,
        out: &mut Vec<Combo>,
    ) {
        if head == HEADS.len() {
            let mut hidden = self.dense(T_H1, seen);
            relu(&mut hidden);
            let temperature = self.dense(T_OUT, &hidden)[0];
            out.push(Combo { indices: *indices, temperature, score: score.unwrap_or(1.0) });
            return;
        }
        let at = head_h1(head);
        let mut h1 = self.dense(at, seen);
        relu(&mut h1);
        let mut h2 = self.dense(at + 1, &h1);
        for value in h2.iter_mut() {
            *value = value.tanh();
        }
        let mut predicted = self.dense(at + 2, &h2);
        softmax(&mut predicted);
        for index in top(&predicted, RANKS[head]) {
            // The choice goes back in as a one-hot input through its own
            // dense layer: one row of it, and the bias.
            let outputs = self.layers[at + 3].outputs;
            let row = &self.weight(at + 3)[index * outputs..(index + 1) * outputs];
            let mut embedded: Vec<f32> =
                self.bias(at + 3).iter().zip(row.iter()).map(|(b, w)| b + w).collect();
            relu(&mut embedded);
            let mut next = seen.to_vec();
            next.extend_from_slice(&embedded);
            indices[head] = index;
            // `c1_sc * s1_sc * s2_sc * r1_sc * r2_sc`: numpy float32s, so
            // the product is rounded to f32 at each step, left to right.
            let so_far = match score {
                None => predicted[index],
                Some(score) => score * predicted[index],
            };
            self.descend(head + 1, &next, indices, Some(so_far), out);
        }
    }

    fn label(&self, head: usize, index: usize) -> &str {
        &self.meta.labels[HEADS[head]][index]
    }

    /// A combination's names as upstream joins them: solvents, reagents,
    /// catalyst. A second solvent or reagent that is the empty label is left
    /// out; a first one is not, so "nothing" is the empty string.
    fn names(&self, combo: &Combo, with_smiles: bool) -> (String, String, String) {
        let [c1, s1, s2, r1, r2] = combo.indices;
        let pair = |first: &str, second: &str| {
            let mut out = vec![first.to_string()];
            if !second.is_empty() {
                out.push(second.to_string());
            }
            out
        };
        let mut solvents = pair(self.label(1, s1), self.label(2, s2));
        let mut reagents = pair(self.label(3, r1), self.label(4, r2));
        let mut catalyst = vec![self.label(0, c1).to_string()];
        if with_smiles {
            // A label that is a name and not a structure says so.
            for list in [&mut solvents, &mut reagents, &mut catalyst] {
                list.retain(|name| !name.contains("Reaxys"));
            }
        }
        (solvents.join("."), reagents.join("."), catalyst.join("."))
    }

    /// `/api/v1/condition_uncleaned`: `get_n_conditions` with
    /// `return_separate=False`, and the route's own handling of
    /// `return_scores`.
    pub fn uncleaned(
        &self,
        product: &[u32],
        reactants: &[u32],
        n_conditions: i64,
        with_smiles: bool,
        return_scores: bool,
    ) -> Result<Uncleaned, Error> {
        let combos = self.combos(product, reactants)?;
        // UPSTREAM QUIRK: the list is cut to the count, and then what is
        // handed on to be scored for its solvents is cut to the count
        // *again* (`contexts_ehs_scores(top_combos[:n_conditions])`, whose
        // return replaces the list). For a count of zero or more the second
        // cut changes nothing. For a negative one it cuts again from the
        // end, so `-1` is sixteen conditions beside seventeen scores.
        let scored = &combos[..python_slice_end(n_conditions, combos.len())];
        let kept = &scored[..python_slice_end(n_conditions, scored.len())];
        let mut conditions: Vec<(f64, String, String, String, Option<f64>, bool)> = kept
            .iter()
            .map(|combo| {
                let (solvent, reagent, catalyst) = self.names(combo, with_smiles);
                let ehs = self.ehs(&solvent);
                (combo.temperature as f64, solvent, reagent, catalyst, ehs, false)
            })
            .collect();
        // `combo_ehs_score(best=True)`: the lowest score among those that
        // have one, and 8 where none has. 8 is no solvent's score, so then
        // nothing is the best.
        let best = conditions
            .iter()
            .filter_map(|condition| condition.4)
            .fold(None, |least: Option<f64>, one| Some(least.map_or(one, |l| l.min(one))))
            .unwrap_or(8.0);
        for condition in conditions.iter_mut() {
            condition.5 = condition.4 == Some(best);
        }
        Ok(Uncleaned {
            conditions,
            scores: return_scores.then(|| scored.iter().map(|combo| combo.score as f64).collect()),
        })
    }

    /// `/api/v1/condition_cleaned`: the same combinations, named by
    /// `postprocess`. No names are dropped, no solvent is scored, and the
    /// count cuts the list once.
    pub fn cleaned(
        &self,
        product: &[u32],
        reactants: &[u32],
        n_conditions: i64,
    ) -> Result<Vec<(f64, String, String, String)>, Error> {
        let combos = self.combos(product, reactants)?;
        Ok(combos[..python_slice_end(n_conditions, combos.len())]
            .iter()
            .map(|combo| {
                let (solvent, reagent, catalyst) = self.names(combo, false);
                (combo.temperature as f64, solvent, reagent, catalyst)
            })
            .collect())
    }

    /// One condition's solvent score: the solvent's own, or the mean of
    /// those of its parts that have one, or none.
    fn ehs(&self, solvent: &str) -> Option<f64> {
        if let Some(score) = self.meta.ehs.get(solvent) {
            return Some(*score as f64);
        }
        if !solvent.contains('.') {
            return None;
        }
        let found: Vec<f64> =
            solvent.split('.').filter_map(|part| self.meta.ehs.get(part)).map(|s| *s as f64).collect();
        if found.is_empty() {
            None
        } else {
            Some(found.iter().sum::<f64>() / found.len() as f64)
        }
    }
}

/// Where `list[:n]` ends, for a list of `len`.
///
/// UPSTREAM QUIRK: `n_conditions` is used as a slice and never checked, so a
/// negative one counts from the end.
pub fn python_slice_end(n: i64, len: usize) -> usize {
    if n >= 0 {
        (n as u64).min(len as u64) as usize
    } else {
        (len as i64 + n).max(0) as usize
    }
}

pub fn relu(values: &mut [f32]) {
    for value in values {
        if *value < 0.0 {
            *value = 0.0;
        }
    }
}

/// TensorFlow's `Softmax`: each logit less the largest, exponentiated, over
/// their sum.
pub fn softmax(values: &mut [f32]) {
    let largest = values.iter().cloned().fold(f32::NEG_INFINITY, f32::max);
    let mut sum = 0.0f32;
    for value in values.iter_mut() {
        *value = (*value - largest).exp();
        sum += *value;
    }
    for value in values.iter_mut() {
        *value /= sum;
    }
}

/// `prediction.argsort()[-k:][::-1]`: the indices of the k largest, largest
/// first.
///
/// numpy's default sort is not stable, so which of two equal probabilities
/// it puts first is not said by its interface. Here the later index is
/// taken first, which is what a stable ascending sort read backwards gives.
/// Two candidates of exactly one probability among a head's first three
/// have not been seen.
pub fn top(values: &[f32], k: usize) -> Vec<usize> {
    let mut order: Vec<usize> = (0..values.len()).collect();
    order.sort_by(|a, b| {
        values[*b].partial_cmp(&values[*a]).unwrap_or(std::cmp::Ordering::Equal).then(b.cmp(a))
    });
    order.truncate(k);
    order
}

#[cfg(test)]
mod tests;
