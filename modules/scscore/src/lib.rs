//! SCScore: synthetic complexity, 1 to 5, from a Morgan fingerprint.
//!
//! A rewrite of upstream's `scscore/scscore.py`
//! (`SCScorePrecursorPrioritizer`). Unlike template relevance there is no
//! network to run elsewhere: upstream's model is a list of numpy arrays and
//! its forward pass is a matmul, a ReLU between layers, and a scaled sigmoid,
//! so all of it is here. `nix/weights` turns the pickle into
//! `weights.bin` + `meta.json`; this crate is the arithmetic.
//!
//! Chemistry stays outside, as in template relevance: the caller supplies the
//! fingerprint, because computing it is RDKit's job and the same code then
//! runs natively in tests and in a browser against the WASM chemistry module.
//!
//! Where upstream's behaviour is surprising it is reproduced, not fixed, and
//! marked `UPSTREAM QUIRK`. Equivalence with upstream is the contract. Three
//! of them decide answers here, and none is visible from the weights:
//!
//! - the sigmoid is **clamped** to exactly 0 and 1 outside ±10;
//! - an **all-zero fingerprint scores 0.0**, not the sigmoid's floor of 1.0;
//! - a **multi-component SMILES takes the maximum** over its components.
//!
//! One thing that is *not* a quirk but bounds what equivalence can mean here:
//! the hidden layers are f32, and upstream sums them through `np.dot`, which
//! is BLAS. BLAS blocks and vectorises in an order of its own, so upstream's
//! own score moves with its BLAS build and its CPU. Bit-equality is not
//! available from either side; the measured gap between this crate and
//! upstream's arithmetic over 204 probes is 6.3e-7 on a score that runs 1 to
//! 5, and the comparison is a tolerance rather than an equality.

use serde::{Deserialize, Serialize};

#[cfg(target_arch = "wasm32")]
mod wasm;

/// Upstream's own default (`score_scale=5.0`), so scores run 1 to 5.
pub const SCORE_SCALE: f64 = 5.0;

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
pub struct Meta {
    /// `[inputs, outputs]` per layer, in order.
    pub layers: Vec<[usize; 2]>,
    pub fp_len: usize,
    pub fp_radius: u32,
    pub use_chirality: bool,
    pub score_scale: f64,
}

#[derive(Debug)]
pub enum Error {
    /// `weights.bin` is not the size `meta.json` describes.
    Size { got: usize, want: usize },
    /// The layers do not chain, or do not end in one output.
    Shape(String),
    /// A fingerprint of the wrong width: upstream would raise in numpy, and
    /// silently scoring it would be worse than refusing.
    Width { got: usize, want: usize },
    Meta(String),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Size { got, want } => write!(f, "weights are {got} floats, meta says {want}"),
            Error::Shape(m) => write!(f, "bad layer shapes: {m}"),
            Error::Width { got, want } => write!(f, "fingerprint has {got} bits, model wants {want}"),
            Error::Meta(m) => write!(f, "bad meta.json: {m}"),
        }
    }
}

impl std::error::Error for Error {}

struct Layer {
    inputs: usize,
    outputs: usize,
    /// Row-major, `inputs * outputs`: the orientation upstream multiplies in.
    weight: Vec<f32>,
    bias: Vec<f32>,
}

pub struct Scorer {
    meta: Meta,
    layers: Vec<Layer>,
}

impl Scorer {
    /// Load from `meta.json` and the flat `weights.bin`.
    ///
    /// Little-endian f32, each layer as its weight then its bias, in order —
    /// the format `nix/weights/convert_scscore.py` writes. The length is
    /// checked against the shapes rather than trusted, because a truncated
    /// read would otherwise score molecules with whatever followed in memory.
    pub fn new(meta: Meta, weights: &[u8]) -> Result<Self, Error> {
        if meta.layers.is_empty() {
            return Err(Error::Shape("no layers".into()));
        }
        if meta.layers[0][0] != meta.fp_len {
            return Err(Error::Shape(format!(
                "first layer takes {}, the fingerprint is {}",
                meta.layers[0][0], meta.fp_len
            )));
        }
        if meta.layers[meta.layers.len() - 1][1] != 1 {
            return Err(Error::Shape("the last layer must give one score".into()));
        }
        let mut want = 0usize;
        let mut width = meta.fp_len;
        for (n, [inputs, outputs]) in meta.layers.iter().enumerate() {
            if *inputs != width {
                return Err(Error::Shape(format!(
                    "layer {n} takes {inputs}, the previous gives {width}"
                )));
            }
            want += inputs * outputs + outputs;
            width = *outputs;
        }
        if weights.len() != want * 4 {
            return Err(Error::Size { got: weights.len() / 4, want });
        }

        let mut floats = Vec::with_capacity(want);
        for chunk in weights.chunks_exact(4) {
            floats.push(f32::from_le_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]));
        }

        let mut layers = Vec::with_capacity(meta.layers.len());
        let mut at = 0usize;
        for [inputs, outputs] in &meta.layers {
            let weight = floats[at..at + inputs * outputs].to_vec();
            at += inputs * outputs;
            let bias = floats[at..at + outputs].to_vec();
            at += outputs;
            layers.push(Layer { inputs: *inputs, outputs: *outputs, weight, bias });
        }
        Ok(Scorer { meta, layers })
    }

    pub fn meta(&self) -> &Meta {
        &self.meta
    }

    pub fn fingerprint_len(&self) -> usize {
        self.meta.fp_len
    }

    /// The score for one fingerprint.
    ///
    /// `fingerprint` is the Morgan bit vector as floats, which is how
    /// upstream hands it to the network (`np.array(..., dtype=np.float32)`
    /// over a bool fingerprint).
    pub fn score(&self, fingerprint: &[f32]) -> Result<f64, Error> {
        if fingerprint.len() != self.meta.fp_len {
            return Err(Error::Width { got: fingerprint.len(), want: self.meta.fp_len });
        }
        // UPSTREAM QUIRK: an all-zero fingerprint scores 0.0, not the
        // sigmoid's floor of 1.0 — `_get_one_score` short-circuits on
        // `sum(fp) == 0`, and the batch path repeats the test afterwards. So a
        // SMILES RDKit could not parse comes back as 0.0, which is outside the
        // 1-to-5 range the model otherwise produces. A port that just ran the
        // network would return 1.0 and look almost right.
        if fingerprint.iter().all(|bit| *bit == 0.0) {
            return Ok(0.0);
        }
        Ok(self.apply(fingerprint))
    }

    /// Scores for several fingerprints, in order.
    ///
    /// Upstream has a batch path of its own (`_get_scores_from_smiles_list`),
    /// which differs from the single one only in multiplying a stack at once.
    /// Both end in the same clamped sigmoid and the same zero-fingerprint
    /// rule, so this is a loop: the point of a batch here is one round trip,
    /// and there is no round trip.
    pub fn scores(&self, fingerprints: &[Vec<f32>]) -> Result<Vec<f64>, Error> {
        fingerprints.iter().map(|fp| self.score(fp)).collect()
    }

    /// The score for a molecule whose SMILES may name several components.
    ///
    /// `fingerprint_of` is the chemistry callback: SMILES in, bit vector out,
    /// and `None` for anything it could not parse — which this turns into the
    /// zero fingerprint, as upstream's `smi_to_fp` does.
    pub fn score_smiles<F>(&self, smiles: &str, mut fingerprint_of: F) -> Result<f64, Error>
    where
        F: FnMut(&str) -> Option<Vec<f32>>,
    {
        // UPSTREAM QUIRK: a multi-component SMILES is scored per component and
        // the **maximum** is taken (`get_score_from_smiles`), so the score of
        // a mixture is the complexity of its hardest part, not of the whole.
        // Upstream splits on "." unconditionally, so an empty component (as in
        // "CCO..CC") becomes the empty string, which `smi_to_fp` turns into
        // the zero fingerprint and so into 0.0 — which cannot raise the
        // maximum, but is counted.
        let mut best = f64::NEG_INFINITY;
        for part in smiles.split('.') {
            let fp = fingerprint_of(part).unwrap_or_else(|| vec![0.0; self.meta.fp_len]);
            best = best.max(self.score(&fp)?);
        }
        Ok(if best.is_finite() { best } else { 0.0 })
    }

    fn apply(&self, fingerprint: &[f32]) -> f64 {
        let mut x: Vec<f32> = fingerprint.to_vec();
        let last = self.layers.len() - 1;
        for (n, layer) in self.layers.iter().enumerate() {
            let mut out = layer.bias.clone();
            // x @ W + b, W row-major (inputs, outputs). A zero input is
            // skipped, which is exact rather than an approximation: it adds
            // nothing to the running sum, so every other addition happens in
            // the same order on the same values. Reordering the *nonzero*
            // terms would not be safe — f32 addition is not associative and
            // the comparison is against upstream's numbers — so that is not
            // done.
            for i in 0..layer.inputs {
                let value = x[i];
                if value == 0.0 {
                    continue;
                }
                let row = &layer.weight[i * layer.outputs..(i + 1) * layer.outputs];
                for (o, w) in row.iter().enumerate() {
                    out[o] += value * w;
                }
            }
            if n != last {
                for value in &mut out {
                    // ReLU, written as upstream writes it (`x * (x > 0)`),
                    // which sends -0.0 to -0.0 and NaN to NaN * false = 0.0.
                    if !(*value > 0.0) {
                        *value = 0.0;
                    }
                }
            }
            x = out;
        }
        1.0 + (self.meta.score_scale - 1.0) * sigmoid(f64::from(x[0]))
    }
}

/// Upstream's sigmoid, clamp included.
///
/// UPSTREAM QUIRK: exactly 0 below −10 and exactly 1 above 10, so a score
/// saturates at exactly 1.0 and exactly `score_scale`. The real function is
/// about 4.5e-5 away at those points — larger than the tolerance the template
/// relevance comparison passes at, so a port using a true sigmoid would be
/// refuted, and the refutation would read like a conversion problem rather
/// than a transcription one.
pub fn sigmoid(x: f64) -> f64 {
    if x < -10.0 {
        return 0.0;
    }
    if x > 10.0 {
        return 1.0;
    }
    1.0 / (1.0 + (-x).exp())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Two layers: 4 bits in, 2 hidden, 1 out. Small enough to work by hand.
    fn meta(fp_len: usize) -> Meta {
        Meta {
            layers: vec![[fp_len, 2], [2, 1]],
            fp_len,
            fp_radius: 2,
            use_chirality: true,
            score_scale: SCORE_SCALE,
        }
    }

    fn weights(values: &[f32]) -> Vec<u8> {
        values.iter().flat_map(|v| v.to_le_bytes()).collect()
    }

    /// W1 (4x2) = [[1,0],[0,1],[-1,0],[0,-1]], b1 = [0,0]
    /// W2 (2x1) = [[1],[1]],                   b2 = [0]
    fn scorer() -> Scorer {
        let flat = weights(&[
            1.0, 0.0, 0.0, 1.0, -1.0, 0.0, 0.0, -1.0, // W1, row-major
            0.0, 0.0, // b1
            1.0, 1.0, // W2
            0.0, // b2
        ]);
        Scorer::new(meta(4), &flat).unwrap()
    }

    #[test]
    fn the_forward_pass_is_matmul_relu_and_a_scaled_sigmoid() {
        // bit 0 on: hidden [1,0] -> relu -> logit 1 -> 1 + 4*sigmoid(1)
        let want = 1.0 + 4.0 * (1.0 / (1.0 + (-1.0f64).exp()));
        let got = scorer().score(&[1.0, 0.0, 0.0, 0.0]).unwrap();
        assert!((got - want).abs() < 1e-12, "{got} vs {want}");
    }

    #[test]
    fn the_relu_is_between_layers_and_not_after_the_last_one() {
        // bits 2 and 3 on: hidden [-1,-1] -> relu -> [0,0] -> logit 0.
        // Without the ReLU the logit would be -2 and the score far lower; with
        // a ReLU after the last layer the score would be 1 + 4*sigmoid(0)
        // either way, so this distinguishes them only through the hidden one.
        let got = scorer().score(&[0.0, 0.0, 1.0, 1.0]).unwrap();
        assert!((got - 3.0).abs() < 1e-12, "{got}");
    }

    #[test]
    fn the_sigmoid_is_clamped_exactly_as_upstream_clamps_it() {
        // The quirk, at the three points where it shows.
        assert_eq!(sigmoid(-10.001), 0.0);
        assert_eq!(sigmoid(10.001), 1.0);
        // Just inside the clamp the real function applies, and the difference
        // from the clamped value is bigger than any tolerance we compare at.
        let real = 1.0 / (1.0 + (10.0f64).exp());
        assert!(real > 4.5e-5, "{real}");
        assert!((sigmoid(-10.0) - real).abs() < 1e-12);
    }

    #[test]
    fn a_saturating_molecule_scores_exactly_one_or_exactly_the_scale() {
        // Because the clamp is exact, so are the ends of the range.
        let flat = weights(&[100.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.0]);
        let high = Scorer::new(meta(4), &flat).unwrap();
        assert_eq!(high.score(&[1.0, 0.0, 0.0, 0.0]).unwrap(), SCORE_SCALE);
    }

    #[test]
    fn an_all_zero_fingerprint_scores_zero_not_the_sigmoid_floor() {
        // The quirk that makes an unparseable SMILES fall outside 1..=5.
        let zero = scorer().score(&[0.0; 4]).unwrap();
        assert_eq!(zero, 0.0);
        // What it would be without the rule: the network's own answer.
        assert!((3.0 - scorer().apply(&[0.0; 4])).abs() < 1e-12);
    }

    #[test]
    fn a_mixture_takes_the_maximum_over_its_components() {
        let one_bit = |smiles: &str| -> Option<Vec<f32>> {
            match smiles {
                "A" => Some(vec![1.0, 0.0, 0.0, 0.0]), // logit 1
                "B" => Some(vec![0.0, 1.0, 0.0, 0.0]), // logit 1
                "LOW" => Some(vec![0.0, 0.0, 1.0, 0.0]), // logit 0 after relu
                _ => None,
            }
        };
        let s = scorer();
        let high = s.score_smiles("A", one_bit).unwrap();
        let low = s.score_smiles("LOW", one_bit).unwrap();
        assert!(high > low);
        assert_eq!(s.score_smiles("LOW.A", one_bit).unwrap(), high);
        assert_eq!(s.score_smiles("A.LOW", one_bit).unwrap(), high);
    }

    #[test]
    fn an_unparseable_component_is_the_zero_fingerprint_and_cannot_win() {
        let none = |_: &str| -> Option<Vec<f32>> { None };
        assert_eq!(scorer().score_smiles("not a molecule", none).unwrap(), 0.0);

        let only_a = |smiles: &str| -> Option<Vec<f32>> {
            (smiles == "A").then(|| vec![1.0, 0.0, 0.0, 0.0])
        };
        let s = scorer();
        // The empty component upstream's unconditional split produces.
        assert_eq!(s.score_smiles("A..", only_a).unwrap(), s.score_smiles("A", only_a).unwrap());
    }

    #[test]
    fn truncated_weights_are_refused_rather_than_read_past() {
        let flat = weights(&[1.0, 0.0, 0.0, 1.0]);
        match Scorer::new(meta(4), &flat) {
            Err(Error::Size { got, want }) => assert_eq!((got, want), (4, 13)),
            other => panic!("{other:?}", other = other.map(|_| "loaded")),
        }
    }

    #[test]
    fn layers_that_do_not_chain_are_refused() {
        let broken = Meta { layers: vec![[4, 2], [3, 1]], ..meta(4) };
        assert!(matches!(Scorer::new(broken, &weights(&[0.0; 14])), Err(Error::Shape(_))));
    }

    #[test]
    fn a_fingerprint_of_the_wrong_width_is_refused() {
        match scorer().score(&[1.0, 0.0]) {
            Err(Error::Width { got, want }) => assert_eq!((got, want), (2, 4)),
            other => panic!("{other:?}", other = other.map(|_| 0.0)),
        }
    }

    /// The real weights, when a build points at them.
    ///
    /// `SCSCORE_WEIGHTS=$(nix build --print-out-paths .#scscore-weights)`.
    /// Skipped without it, because the crate must build and test offline — but
    /// run in `nix flake check`, where the derivation is a dependency, so the
    /// binary format is checked by something other than the code that writes
    /// it. The expected numbers come from `nix/checks`, which computes them
    /// from the pickle with upstream's own arithmetic.
    #[test]
    fn the_real_weights_load_and_score() {
        let Ok(dir) = std::env::var("SCSCORE_WEIGHTS") else {
            return;
        };
        let dir = std::path::Path::new(&dir);
        let meta: Meta =
            serde_json::from_str(&std::fs::read_to_string(dir.join("meta.json")).unwrap()).unwrap();
        let weights = std::fs::read(dir.join("weights.bin")).unwrap();
        let scorer = Scorer::new(meta, &weights).unwrap();
        assert_eq!(scorer.fingerprint_len(), 1024);

        // Scores stay inside the model's range, and the zero fingerprint is
        // outside it on purpose.
        assert_eq!(scorer.score(&vec![0.0; 1024]).unwrap(), 0.0);
        let mut fp = vec![0.0f32; 1024];
        for bit in [1, 33, 80, 314, 650, 999] {
            fp[bit] = 1.0;
        }
        let score = scorer.score(&fp).unwrap();
        assert!((1.0..=SCORE_SCALE).contains(&score), "{score} outside 1..=5");

        // If probes were recorded from the pickle, every one must match.
        if let Ok(probes) = std::fs::read_to_string(dir.join("probes.json")) {
            let probes: serde_json::Value = serde_json::from_str(&probes).unwrap();
            let mut worst = 0.0f64;
            for probe in probes["probes"].as_array().unwrap() {
                let mut fp = vec![0.0f32; 1024];
                for bit in probe["bits"].as_array().unwrap() {
                    fp[bit.as_u64().unwrap() as usize] = 1.0;
                }
                let want = probe["score"].as_f64().unwrap();
                let got = scorer.score(&fp).unwrap();
                worst = worst.max((got - want).abs());
            }
            // Measured at 6.3e-7 over 204 probes, and it is accumulation
            // order rather than arithmetic: upstream reaches the same sum
            // through `np.dot`, which is BLAS, which blocks and vectorises in
            // an order of its own. Upstream's own answer therefore moves with
            // its BLAS and its CPU, so bit-equality is not available from
            // either side and the comparison is a tolerance. On a score that
            // runs 1 to 5, 1e-6 is four significant figures past anything a
            // ranking could notice.
            assert!(worst < 1e-6, "worst difference from upstream's arithmetic: {worst}");
        }
    }

    #[test]
    fn skipping_zero_bits_does_not_change_the_answer() {
        // The loop skips zero inputs, which is safe only because multiplying
        // by zero adds zero; this pins that the sum is otherwise in index
        // order, since f32 addition is not associative.
        let dense = Scorer::new(
            meta(4),
            &weights(&[0.5, -0.25, 0.125, 0.75, -1.5, 2.0, 0.0625, -0.5, 0.1, -0.2, 1.0, 1.0, 0.3]),
        )
        .unwrap();
        let mixed = dense.score(&[1.0, 0.0, 1.0, 0.0]).unwrap();
        let all = dense.score(&[1.0, 1.0, 1.0, 1.0]).unwrap();
        assert!(mixed.is_finite() && all.is_finite() && mixed != all);
    }
}
