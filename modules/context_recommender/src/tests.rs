//! What the port refuses, and the quirks it reproduces.
//!
//! The arithmetic is checked against a transcription of upstream's in numpy
//! by `the_real_weights_answer_the_probes`, which needs the weights
//! derivation: skipped in a bare `cargo test`, run in `nix flake check`.
//! Whether the transcription is upstream's is the fermenter's question.

use super::*;

const WIDTHS: [usize; 5] = [3, 4, 2, 4, 2];

fn labels() -> BTreeMap<String, Vec<String>> {
    let named = |head: &str, names: &[&str]| (head.to_string(), names.iter().map(|n| n.to_string()).collect());
    BTreeMap::from([
        named("c1", &["", "[Pd]", "Reaxys Name a catalyst"]),
        named("s1", &["", "O", "CO", "Reaxys Name a solvent"]),
        named("s2", &["", "ClCCl"]),
        named("r1", &["", "[H][H]", "Reaxys Name a reagent", "O=S(=O)(O)O"]),
        named("r2", &["", "[Na+].[OH-]"]),
    ])
}

fn ehs() -> BTreeMap<String, i64> {
    BTreeMap::from([("O".to_string(), 1), ("CO".to_string(), 2), ("ClCCl".to_string(), 4), ("c1ccccc1".to_string(), 7)])
}

/// A model of the right shape with weights a test can predict.
fn build(
    mut weight_of: impl FnMut(&str, usize, usize) -> f32,
    mut bias_of: impl FnMut(&str, usize) -> f32,
) -> Recommender {
    let shapes = expected_layers(4, 3, 2, 2, &WIDTHS);
    let mut floats = Vec::new();
    let mut layers = Vec::new();
    for (name, inputs, outputs) in &shapes {
        for i in 0..*inputs {
            for o in 0..*outputs {
                floats.push(weight_of(name, i, o));
            }
        }
        for o in 0..*outputs {
            floats.push(bias_of(name, o));
        }
        layers.push(LayerShape(name.clone(), *inputs, *outputs));
    }
    let meta = Meta {
        layers,
        fp_len: 4,
        fp_radius: 2,
        use_chirality: true,
        use_features: false,
        labels: labels(),
        ehs: ehs(),
    };
    Recommender::new(meta, floats).unwrap()
}

/// Weights that are neither zero nor alike between layers, inputs or
/// outputs, so that no two candidates of a head score alike.
fn toy() -> Recommender {
    build(
        |name, i, o| {
            let salt = name.bytes().map(|b| b as f32).sum::<f32>();
            ((salt * 0.37 + i as f32 * 1.3 + o as f32 * 2.1).sin()) * 0.9
        },
        |name, o| 0.05 * (o as f32 + 1.0) - 0.02 * name.len() as f32,
    )
}

#[test]
fn a_model_of_the_wrong_shape_is_refused_by_name() {
    let good = toy();
    let mut meta = good.meta().clone();
    // `c1_h2` and `s1_h2` are the same shape; only their names say which is
    // which, and crossing them would be silent.
    meta.layers.swap(3, 7);
    let floats = vec![0.0; meta.layers.iter().map(|l| l.1 * l.2 + l.2).sum::<usize>()];
    let err = Recommender::new(meta, floats).unwrap_err();
    assert!(matches!(err, Error::Shape(_)), "{err}");
}

#[test]
fn weights_of_the_wrong_size_are_refused() {
    let good = toy();
    let err = Recommender::new(good.meta().clone(), vec![0.0; 10]).unwrap_err();
    assert!(matches!(err, Error::Size { got: 10, .. }), "{err}");
}

#[test]
fn labels_that_do_not_fit_a_head_are_refused() {
    let good = toy();
    let mut meta = good.meta().clone();
    meta.labels.get_mut("r1").unwrap().pop();
    let floats = vec![0.0; meta.layers.iter().map(|l| l.1 * l.2 + l.2).sum::<usize>()];
    let err = Recommender::new(meta, floats).unwrap_err();
    assert!(matches!(err, Error::Meta(_)), "{err}");
}

#[test]
fn a_bit_past_the_width_is_refused() {
    let err = toy().combos(&[4], &[]).unwrap_err();
    assert!(matches!(err, Error::Bit { got: 4, width: 4 }), "{err}");
}

#[test]
fn eighteen_combinations_best_first() {
    let combos = toy().combos(&[0, 2], &[1, 2]).unwrap();
    assert_eq!(combos.len(), 18);
    for pair in combos.windows(2) {
        assert!(pair[0].score > pair[1].score, "{pair:?}");
    }
    // Two catalysts, three first solvents under each, one second solvent
    // under each of those, three first reagents, one second.
    let distinct = |upto: usize| {
        let mut seen: Vec<&[usize]> = combos.iter().map(|c| &c.indices[..upto]).collect();
        seen.sort();
        seen.dedup();
        seen.len()
    };
    assert_eq!([distinct(1), distinct(2), distinct(3), distinct(4), distinct(5)], [2, 6, 6, 18, 18]);
    // A score is a product of five probabilities.
    assert!(combos.iter().all(|c| c.score > 0.0 && c.score < 1.0));
}

#[test]
fn the_reactants_matter_and_so_does_which_side_a_bit_is_on() {
    let model = toy();
    let a = model.combos(&[0, 2], &[1, 2]).unwrap();
    let b = model.combos(&[1, 2], &[0, 2]).unwrap();
    let c = model.combos(&[0, 2], &[]).unwrap();
    assert_ne!(a, b);
    assert_ne!(a, c);
    // Bits given twice, or out of order, are the same fingerprint.
    assert_eq!(a, model.combos(&[2, 0, 2], &[2, 1]).unwrap());
}

/// UPSTREAM QUIRK: with every weight zero each head is uniform, every
/// combination scores alike, and upstream's ranking raises.
#[test]
fn a_tie_is_an_error() {
    let flat = build(|_, _, _| 0.0, |_, _| 0.0);
    let err = flat.combos(&[0], &[1]).unwrap_err();
    assert!(matches!(err, Error::Tied), "{err}");
    assert!(matches!(flat.uncleaned(&[0], &[1], 10, false, true), Err(Error::Tied)));
    assert!(matches!(flat.cleaned(&[0], &[1], 10), Err(Error::Tied)));
}

/// UPSTREAM QUIRK: the count is a slice.
#[test]
fn the_count_is_a_python_slice() {
    assert_eq!(python_slice_end(10, 18), 10);
    assert_eq!(python_slice_end(0, 18), 0);
    assert_eq!(python_slice_end(18, 18), 18);
    assert_eq!(python_slice_end(100, 18), 18);
    assert_eq!(python_slice_end(-1, 18), 17);
    assert_eq!(python_slice_end(-18, 18), 0);
    assert_eq!(python_slice_end(-100, 18), 0);

    let model = toy();
    let all = model.combos(&[0, 2], &[1, 2]).unwrap();
    let asked = |n| model.uncleaned(&[0, 2], &[1, 2], n, false, true).unwrap();
    assert_eq!(asked(3).conditions.len(), 3);
    // Cut twice, so a negative count takes from the end twice; the scores
    // are cut once, and are then one more than the conditions.
    assert_eq!(asked(-1).conditions.len(), 16);
    assert_eq!(asked(-1).scores.unwrap().len(), 17);
    assert_eq!(asked(-5).conditions.len(), 8);
    assert_eq!(asked(-5).scores.unwrap().len(), 13);
    assert_eq!(asked(-9).conditions.len(), 0);
    assert_eq!(asked(-9).scores.unwrap().len(), 9);
    assert_eq!(asked(18).conditions.len(), 18);
    assert_eq!(asked(0).conditions.len(), 0);
    assert_eq!(asked(0).scores, Some(vec![]));
    let three = asked(3);
    assert_eq!(three.scores.unwrap(), all[..3].iter().map(|c| c.score as f64).collect::<Vec<_>>());
    assert_eq!(three.conditions[0].0, all[0].temperature as f64);
    assert_eq!(model.uncleaned(&[0, 2], &[1, 2], 3, false, false).unwrap().scores, None);
    // The cleaned route cuts once.
    assert_eq!(model.cleaned(&[0, 2], &[1, 2], -16).unwrap().len(), 2);
    assert_eq!(model.cleaned(&[0, 2], &[1, 2], -1).unwrap().len(), 17);
}

fn combo(indices: [usize; 5]) -> Combo {
    Combo { indices, temperature: 20.0, score: 0.5 }
}

#[test]
fn names_are_joined_as_upstream_joins_them() {
    let model = toy();
    // Nothing at all is three empty strings, not three missing ones.
    assert_eq!(model.names(&combo([0, 0, 0, 0, 0]), false), (String::new(), String::new(), String::new()));
    // A second that is empty is left out; a first that is empty is not.
    assert_eq!(
        model.names(&combo([1, 1, 1, 1, 1]), false),
        ("O.ClCCl".to_string(), "[H][H].[Na+].[OH-]".to_string(), "[Pd]".to_string())
    );
    assert_eq!(model.names(&combo([0, 0, 1, 0, 1]), false).0, ".ClCCl");
    assert_eq!(model.names(&combo([0, 2, 0, 3, 0]), false), ("CO".to_string(), "O=S(=O)(O)O".to_string(), String::new()));
}

#[test]
fn with_smiles_drops_the_names_and_nothing_else() {
    let model = toy();
    let named = combo([2, 3, 1, 2, 1]);
    assert_eq!(
        model.names(&named, false),
        (
            "Reaxys Name a solvent.ClCCl".to_string(),
            "Reaxys Name a reagent.[Na+].[OH-]".to_string(),
            "Reaxys Name a catalyst".to_string()
        )
    );
    assert_eq!(
        model.names(&named, true),
        ("ClCCl".to_string(), "[Na+].[OH-]".to_string(), String::new())
    );
}

#[test]
fn a_solvent_is_scored_whole_then_by_its_parts() {
    let model = toy();
    assert_eq!(model.ehs("O"), Some(1.0));
    assert_eq!(model.ehs("O.ClCCl"), Some(2.5));
    // A part the file does not hold is left out of the mean.
    assert_eq!(model.ehs("O.CCCCCC"), Some(1.0));
    assert_eq!(model.ehs("CCCCCC"), None);
    assert_eq!(model.ehs("CCCCCC.CCCCC"), None);
    // No solvent is not a solvent the file scores.
    assert_eq!(model.ehs(""), None);
}

#[test]
fn the_best_solvent_score_is_marked_among_those_returned() {
    let model = toy();
    let all = model.uncleaned(&[0, 2], &[1, 2], 18, false, true).unwrap();
    let scores: Vec<f64> = all.conditions.iter().filter_map(|c| c.4).collect();
    assert!(!scores.is_empty(), "the toy's conditions name no scored solvent");
    let best = scores.iter().cloned().fold(f64::INFINITY, f64::min);
    for condition in &all.conditions {
        assert_eq!(condition.5, condition.4 == Some(best), "{condition:?}");
    }
    assert!(all.conditions.iter().any(|c| c.5));
    // The answer is upstream's shape: a list of six, and a list of numbers.
    let text = serde_json::to_string(&all).unwrap();
    let read: serde_json::Value = serde_json::from_str(&text).unwrap();
    assert_eq!(read["conditions"][0].as_array().unwrap().len(), 6);
    assert_eq!(read["scores"].as_array().unwrap().len(), 18);
}

#[test]
fn the_top_of_a_head_is_its_largest_first() {
    assert_eq!(top(&[0.1, 0.5, 0.2, 0.9], 3), vec![3, 1, 2]);
    assert_eq!(top(&[0.1, 0.5], 1), vec![1]);
    // Equal: the later index first.
    assert_eq!(top(&[0.3, 0.3, 0.1], 2), vec![1, 0]);
}

#[test]
fn softmax_is_tensorflows() {
    let mut values = [1.0f32, 2.0, 3.0];
    softmax(&mut values);
    assert!((values.iter().sum::<f32>() - 1.0).abs() < 1e-6);
    assert!((values[2] - 0.665_240_96).abs() < 1e-6);
    // Large logits do not overflow, because the largest is taken off first.
    let mut large = [1000.0f32, 1001.0];
    softmax(&mut large);
    assert!((large[1] - 0.731_058_6).abs() < 1e-6);
}

/// `CONTEXT_RECOMMENDER_WEIGHTS=$(nix build --print-out-paths .#context-recommender-weights)`.
///
/// The choices have to be the probes' exactly, in their order; the
/// temperature and the score are f32 sums taken in another order than
/// numpy's, so they are held to a tolerance.
#[test]
fn the_real_weights_answer_the_probes() {
    let Ok(dir) = std::env::var("CONTEXT_RECOMMENDER_WEIGHTS") else {
        return;
    };
    let dir = std::path::Path::new(&dir);
    let meta: Meta =
        serde_json::from_str(&std::fs::read_to_string(dir.join("meta.json")).unwrap()).unwrap();
    let model = Recommender::from_bytes(meta, &std::fs::read(dir.join("weights.bin")).unwrap()).unwrap();
    assert_eq!(model.fingerprint_len(), 16384);

    let probes: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(dir.join("probes.json")).unwrap()).unwrap();
    let bits = |value: &serde_json::Value| -> Vec<u32> {
        value.as_array().unwrap().iter().map(|bit| bit.as_u64().unwrap() as u32).collect()
    };
    let mut compared = 0usize;
    let mut worst_score = 0.0f64;
    let mut worst_temperature = 0.0f64;
    let mut firsts = std::collections::BTreeSet::new();
    for probe in probes["probes"].as_array().unwrap() {
        let got = model.combos(&bits(&probe["product_bits"]), &bits(&probe["reactant_bits"]));
        if probe["combos"].is_null() {
            assert!(matches!(got, Err(Error::Tied)), "{}", probe["reaction"]);
            continue;
        }
        let got = got.unwrap();
        let want = probe["combos"].as_array().unwrap();
        assert_eq!(got.len(), want.len());
        for (mine, theirs) in got.iter().zip(want.iter()) {
            let theirs = theirs.as_array().unwrap();
            let indices: Vec<usize> = theirs[..5].iter().map(|v| v.as_u64().unwrap() as usize).collect();
            assert_eq!(mine.indices.to_vec(), indices, "{}", probe["reaction"]);
            let score = theirs[6].as_f64().unwrap();
            worst_score = worst_score.max((mine.score as f64 - score).abs() / score);
            worst_temperature =
                worst_temperature.max((mine.temperature as f64 - theirs[5].as_f64().unwrap()).abs());
        }
        firsts.insert(got[0].indices);
        compared += 1;
    }
    eprintln!(
        "{compared} probes, {} different first conditions; worst score {worst_score:.3e} (relative), worst temperature {worst_temperature:.3e} degrees",
        firsts.len()
    );
    assert!(compared >= 50, "only {compared} probes compared");
    assert!(firsts.len() >= 5, "the probes' first conditions are only {}", firsts.len());
    assert!(worst_score < 1e-4, "a score {worst_score:.3e} from the probes'");
    assert!(worst_temperature < 1e-2, "a temperature {worst_temperature:.3e} degrees from the probes'");
}
