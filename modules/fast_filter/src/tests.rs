//! What the port refuses, and the four quirks it reproduces.
//!
//! The arithmetic itself is checked against TensorFlow by
//! `the_real_weights_score_the_probes`, which needs the weights derivation; it
//! is skipped in a bare `cargo test` and runs in `nix flake check`. Everything
//! else here is about the things a probe set cannot catch: a model whose
//! shape is not upstream's, a fingerprint of the wrong width, a reaction
//! SMILES that is not one, and the behaviours that are decisions rather than
//! numbers.

use super::*;

/// A model of the right shape with weights a test can predict.
///
/// `weight_of(layer, i, o)` and `bias_of(layer, o)` are asked for every
/// element, so a test can make any layer the identity, zero, or a single
/// chosen number.
fn build(
    fp_len: usize,
    hidden: usize,
    highways: usize,
    mut weight_of: impl FnMut(&str, usize, usize) -> f32,
    mut bias_of: impl FnMut(&str, usize) -> f32,
) -> Filter {
    let shapes = expected_layers(fp_len, hidden, highways);
    let mut blob: Vec<u8> = Vec::new();
    let mut layers = Vec::new();
    for (name, inputs, outputs) in &shapes {
        for i in 0..*inputs {
            for o in 0..*outputs {
                blob.extend_from_slice(&weight_of(name, i, o).to_le_bytes());
            }
        }
        for o in 0..*outputs {
            blob.extend_from_slice(&bias_of(name, o).to_le_bytes());
        }
        layers.push(LayerShape(name.clone(), *inputs, *outputs));
    }
    let meta = Meta {
        layers,
        fp_len,
        fp_radius: 2,
        use_chirality: false,
        use_features: false,
        hidden,
        highways,
    };
    Filter::new(meta, &blob).unwrap()
}

/// The simplest model that still has every stage: one highway block, and
/// weights that are neither zero nor symmetric between the two towers.
fn toy() -> Filter {
    build(
        4,
        2,
        1,
        |name, i, o| match name {
            "product" => 0.1 * (i as f32 + 1.0) + 0.01 * (o as f32),
            "reaction" => -0.07 * (i as f32 + 1.0) + 0.02 * (o as f32),
            "out" => 0.5,
            _ => 0.3 - 0.11 * (i as f32) + 0.05 * (o as f32),
        },
        |name, o| match name {
            "out" => -0.25,
            _ => 0.01 * (o as f32 + 1.0),
        },
    )
}

#[test]
fn a_model_of_the_wrong_shape_is_refused_by_name() {
    let good = toy();
    let mut meta = good.meta().clone();
    // The gate and the transform of a block are the same shape, so only their
    // names say which is which — and crossing them would be silent.
    meta.layers.swap(1, 2);
    let weights = vec![0u8; 4 * meta.layers.iter().map(|l| l.1 * l.2 + l.2).sum::<usize>()];
    let err = Filter::new(meta, &weights).unwrap_err();
    assert!(matches!(err, Error::Shape(_)), "{err}");
    assert!(err.to_string().contains("highway.0.gate"), "{err}");
}

#[test]
fn a_model_with_a_different_number_of_blocks_is_refused() {
    let mut meta = toy().meta().clone();
    meta.highways = 2;
    let err = Filter::new(meta, &[]).unwrap_err();
    assert!(err.to_string().contains("highway blocks need"), "{err}");
}

#[test]
fn truncated_weights_are_refused_rather_than_read_past() {
    let meta = toy().meta().clone();
    let err = Filter::new(meta, &[0u8; 8]).unwrap_err();
    assert!(matches!(err, Error::Size { got: 2, .. }), "{err}");
}

#[test]
fn a_fingerprint_of_the_wrong_width_is_refused() {
    let filter = toy();
    let err = filter.score(&[1.0, 0.0, 0.0], &[0.0; 4]).unwrap_err();
    assert!(matches!(err, Error::Width { got: 3, want: 4 }), "{err}");
    // Both sides, not just the first.
    let err = filter.score(&[0.0; 4], &[1.0]).unwrap_err();
    assert!(matches!(err, Error::Width { got: 1, want: 4 }), "{err}");
}

#[test]
fn the_two_inputs_are_not_interchangeable() {
    // The product's fingerprint goes through the highway trunk and the
    // difference through a single dense layer, so the model is asymmetric in
    // its arguments. A port that crossed them would score every reaction
    // plausibly and be wrong about all of them.
    let filter = toy();
    let product = vec![1.0, 1.0, 0.0, 0.0];
    let reactants = vec![1.0, 0.0, 1.0, 0.0];
    let forwards = filter.score(&product, &reactants).unwrap();
    let backwards = filter.score(&reactants, &product).unwrap();
    assert_ne!(forwards, backwards);
}

#[test]
fn the_reaction_input_is_the_difference_of_the_two() {
    // Not a bit vector: the entries are -1, 0 and 1. A reactant bit the
    // product does not have contributes -1, which a port that OR-ed or
    // concatenated the fingerprints would never produce.
    let filter = toy();
    let product = vec![1.0, 0.0, 0.0, 0.0];
    let shared = filter.score(&product, &product).unwrap();
    let extra = filter.score(&product, &[1.0, 1.0, 0.0, 0.0]).unwrap();
    assert_ne!(shared, extra);
}

#[test]
fn a_score_is_a_probability() {
    let filter = toy();
    for (product, reactants) in [
        (vec![0.0; 4], vec![0.0; 4]),
        (vec![1.0; 4], vec![0.0; 4]),
        (vec![1.0, 0.0, 1.0, 0.0], vec![0.0, 1.0, 0.0, 1.0]),
    ] {
        let score = filter.score(&product, &reactants).unwrap();
        assert!((0.0..=1.0).contains(&score), "{score}");
    }
}

#[test]
fn agents_are_ignored() {
    // UPSTREAM QUIRK: `evaluate_batch` splits on ">" and uses the first and
    // last parts, so whatever is written between them changes nothing.
    let filter = toy();
    let fingerprint = |smiles: &str| {
        Some(match smiles {
            "A" => vec![1.0, 1.0, 0.0, 0.0],
            "B" => vec![1.0, 0.0, 1.0, 0.0],
            _ => vec![0.0; 4],
        })
    };
    let bare = filter.score_reaction("A>>B", fingerprint).unwrap();
    let with_agent = filter.score_reaction("A>SOMETHING>B", fingerprint).unwrap();
    assert_eq!(bare, with_agent);
}

#[test]
fn a_string_that_is_not_a_reaction_is_refused() {
    let filter = toy();
    for bad in ["CCO", "A>B", "A>B>C>D"] {
        let err = filter.score_reaction(bad, |_| Some(vec![0.0; 4])).unwrap_err();
        assert!(matches!(err, Error::Reaction(_)), "{bad}: {err}");
    }
}

#[test]
fn a_smiles_the_chemistry_could_not_read_becomes_the_zero_fingerprint() {
    // UPSTREAM QUIRK: `mol_smi_to_morgan_fp` catches the failure and returns
    // zeros, so the network still runs. With the real weights that scores
    // about 1.0 — the top of the range — which is checked against TensorFlow
    // in `the_real_weights_score_the_probes`. Here the point is only that it
    // is the same as having passed zeros, and not an error.
    let filter = toy();
    let unreadable = filter.score_reaction("nonsense>>B", |smiles| match smiles {
        "B" => Some(vec![1.0, 0.0, 1.0, 0.0]),
        _ => None,
    });
    let zeros = filter.score(&[1.0, 0.0, 1.0, 0.0], &[0.0; 4]).unwrap();
    assert_eq!(unreadable.unwrap(), zeros);
}

#[test]
fn elu_is_tensorflows_and_not_relu() {
    let mut values = [-2.0f32, -0.5, 0.0, 0.5, 2.0];
    elu(&mut values);
    // Above zero, the identity; below it, `exp(x) - 1`, which is negative and
    // not the zero a ReLU would give. scscore's network uses the ReLU, so
    // sharing one activation helper between the two would be wrong for one.
    assert_eq!(values[2..], [0.0, 0.5, 2.0]);
    assert!(values[0] < -0.8 && values[0] > -1.0, "{:?}", values[0]);
    assert_eq!(values[1], (-0.5f32).exp() - 1.0);
}

#[test]
fn the_sigmoid_is_not_clamped() {
    // The contrast with scscore, which clamps to exactly 0 and 1 outside ±10.
    // Here the saturation is arithmetic, so a value just past that range is
    // small rather than zero — and the ends are not exactly comparable the
    // way a clamp's are.
    let mut values = [-11.0f32, 0.0];
    logistic(&mut values);
    assert!(values[0] > 0.0 && values[0] < 1e-4, "{:?}", values[0]);
    assert_eq!(values[1], 0.5);
}

/// The port against TensorFlow, on the fingerprints of real reactions.
///
/// `FAST_FILTER_WEIGHTS=$(nix build --print-out-paths .#fast-filter-weights)`.
/// Skipped without it, because the crate must build and test offline — but run
/// in `nix flake check`, where the derivation is a dependency. The expected
/// numbers come from TensorFlow itself, called at batch size 1 on the real
/// weights, so this is the one check here that the binary format is read the
/// way it was written and that the trunk is wired as upstream's graph wires
/// it.
#[test]
fn the_real_weights_score_the_probes() {
    let Ok(dir) = std::env::var("FAST_FILTER_WEIGHTS") else {
        return;
    };
    let dir = std::path::Path::new(&dir);
    let meta: Meta =
        serde_json::from_str(&std::fs::read_to_string(dir.join("meta.json")).unwrap()).unwrap();
    let weights = std::fs::read(dir.join("weights.bin")).unwrap();
    let filter = Filter::new(meta, &weights).unwrap();
    assert_eq!(filter.fingerprint_len(), 2048);

    let probes: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(dir.join("probes.json")).unwrap()).unwrap();
    let width = filter.fingerprint_len();
    let dense = |bits: &serde_json::Value| {
        let mut out = vec![0.0f32; width];
        for bit in bits.as_array().unwrap() {
            out[bit.as_u64().unwrap() as usize] = 1.0;
        }
        out
    };

    let mut worst = 0.0f64;
    let mut compared = 0usize;
    let mut inside = 0usize;
    for probe in probes["probes"].as_array().unwrap() {
        let want = probe["score"].as_f64().unwrap();
        let got = filter
            .score(&dense(&probe["pfp_bits"]), &dense(&probe["rfp_bits"]))
            .unwrap();
        worst = worst.max((got - want).abs());
        compared += 1;
        if want > 1e-3 && want < 1.0 - 1e-3 {
            inside += 1;
        }
    }

    // A probe that TensorFlow saturated agrees for free: the sigmoid swallows
    // every difference in the trunk. So the number of probes that did *not*
    // saturate is asserted, because a corpus that drifted to the ends would
    // otherwise turn this test into one that cannot fail. 20 is the floor the
    // conversion script enforces when it writes the file.
    assert_eq!(inside, probes["inside"].as_u64().unwrap() as usize);
    assert!(inside >= 20, "only {inside} of {compared} probes are informative");
    assert!(compared > 200, "only {compared} probes");
    // The gap is f32 accumulation order and Eigen's own `exp`, not a
    // disagreement; `fast_filter_matches` measures the same quantity against
    // the running service.
    assert!(worst < 1e-5, "worst difference {worst} over {compared} probes");
    println!("fast_filter: {compared} probes, {inside} informative, worst {worst:e}");
}
