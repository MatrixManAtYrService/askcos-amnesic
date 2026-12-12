//! The port against upstream's own code, stage by stage.
//!
//! `the_real_weights_answer_the_probes` needs the weights derivation, whose
//! probes are what upstream's Python made of each line of
//! `corpus/forward_wldn5.txt` on TensorFlow: skipped in a bare `cargo test`,
//! run in `nix flake check`. Whether the chemistry either side of this is
//! upstream's is `nix/forward_wldn5`'s question, and the fermenter's.

use super::*;

#[derive(Deserialize)]
struct PickedProbe {
    candidate: usize,
    edits: Vec<(usize, usize, u8)>,
    products: Vec<String>,
}

#[derive(Deserialize)]
struct Probe {
    model: String,
    reactants: String,
    fails: Option<String>,
    graph: Option<Graph>,
    #[serde(default)]
    bonds: Vec<Bond>,
    #[serde(default)]
    configurations: Vec<Vec<Bond>>,
    #[serde(default)]
    scores: Vec<f64>,
    #[serde(default)]
    picked: Vec<PickedProbe>,
    #[serde(default)]
    outcomes: Vec<Outcome>,
    #[serde(default)]
    fragments: Fragments,
    #[serde(default)]
    answer: Vec<Vec<Answer>>,
}

#[derive(Deserialize)]
struct Probes {
    probes: Vec<Probe>,
}

/// Two scores as close as float32 arithmetic summed two ways leaves them.
fn near(got: f64, want: f64, scale: f64) -> bool {
    (got - want).abs() <= 1e-4 * scale.max(1.0)
}

fn graph(atoms: usize, bonds: &[(usize, usize, u8)]) -> Graph {
    Graph {
        mapped: String::new(),
        atoms,
        core_atoms: vec![0.0; atoms * CORE_ATOM],
        core_bonds: vec![0.0; bonds.len().max(1) * CORE_BOND],
        rank_atoms: vec![0.0; atoms * RANK_ATOM],
        rank_bonds: vec![0.0; bonds.len().max(1) * RANK_BOND],
        ends: bonds.iter().flat_map(|&(a, b, _)| [a, b]).collect(),
        kinds: bonds.iter().map(|&(_, _, kind)| kind).collect(),
        rings: vec![0; bonds.len()],
        free: vec![4.0; atoms],
        flags: vec![IS_C; atoms],
        component: vec![0; atoms],
        components: 1,
    }
}

#[test]
fn the_best_are_taken_largest_first_and_of_equals_the_lower_index() {
    assert_eq!(top(&[1.0, 3.0, 3.0, 2.0, -1.0], 3), vec![1, 2, 3]);
    assert_eq!(top(&[1.0, 3.0], 5), vec![1, 0]);
}

#[test]
fn a_proposal_that_changes_nothing_is_not_enumerated() {
    // 0-1 is a single bond already; 1-2 is not a bond.
    let g = graph(3, &[(0, 1, 1)]);
    let enumerated = enumerate(&g, &[Bond(0, 1, 1.0, 9.0), Bond(1, 2, 1.0, 5.0)]).unwrap();
    assert_eq!(enumerated.configurations, vec![vec![Bond(1, 2, 1.0, 5.0)]]);
}

#[test]
fn candidates_are_connected_sets_in_combination_order() {
    // Four atoms in no bonds; 0-1 and 2-3 share no atom, 1-2 joins them.
    let g = graph(4, &[]);
    let (a, b, c) = (Bond(0, 1, 1.0, 3.0), Bond(2, 3, 1.0, 2.0), Bond(1, 2, 1.0, 1.0));
    let enumerated = enumerate(&g, &[a, b, c]).unwrap();
    assert_eq!(
        enumerated.configurations,
        vec![vec![a], vec![b], vec![c], vec![a, c], vec![b, c], vec![a, b, c]]
    );
}

#[test]
fn one_pair_of_atoms_is_not_changed_two_ways() {
    let g = graph(2, &[]);
    let (single, double) = (Bond(0, 1, 1.0, 3.0), Bond(0, 1, 2.0, 2.0));
    let enumerated = enumerate(&g, &[single, double]).unwrap();
    assert_eq!(enumerated.configurations, vec![vec![single], vec![double]]);
}

#[test]
fn a_valence_that_would_go_below_nothing_is_refused() {
    let mut g = graph(2, &[]);
    g.free = vec![1.0, 4.0];
    let enumerated = enumerate(&g, &[Bond(0, 1, 2.0, 3.0), Bond(0, 1, 1.0, 2.0)]).unwrap();
    assert_eq!(enumerated.configurations, vec![vec![Bond(0, 1, 1.0, 2.0)]]);
}

#[test]
fn an_oxygen_on_sulfur_is_free_and_fixes_its_parity() {
    let mut g = graph(2, &[]);
    g.flags = vec![IS_O, IS_S];
    // Nothing free on the sulfur, which a double bond would otherwise need
    // two of; with one free, what is left is odd and sulfur must be even.
    g.free = vec![2.0, 0.0];
    let double = Bond(0, 1, 2.0, 3.0);
    assert_eq!(enumerate(&g, &[double]).unwrap().configurations, vec![vec![double]]);
    g.free = vec![2.0, 1.0];
    assert!(enumerate(&g, &[double]).unwrap().configurations.is_empty());
}

#[test]
fn a_deleted_bond_is_put_back_in_a_candidate_that_keeps_it() {
    // 0-1 is a bond a proposal deletes; another proposal makes 1-2.
    let g = graph(3, &[(0, 1, 1)]);
    let (delete, make) = (Bond(0, 1, 0.0, 3.0), Bond(1, 2, 1.0, 2.0));
    let enumerated = enumerate(&g, &[delete, make]).unwrap();
    assert_eq!(
        enumerated.configurations,
        vec![vec![delete], vec![make, Bond(0, 1, 1.0, 0.0)], vec![delete, make]]
    );
    // And the candidate that deletes it has no such neighbours.
    assert!(enumerated.candidates[0].iter().all(Vec::is_empty));
    assert_eq!(enumerated.candidates[1][1].iter().map(|(other, _)| *other).collect::<Vec<_>>(), vec![2, 0]);
}

#[test]
fn an_eleventh_neighbour_is_an_error() {
    let bonds: Vec<(usize, usize, u8)> = (1..=10).map(|other| (0, other, 1)).collect();
    let g = graph(12, &bonds);
    assert!(matches!(enumerate(&g, &[Bond(0, 11, 1.0, 1.0)]), Err(Error::Crowded { atom: 0 })));
}

#[test]
fn an_untouched_aromatic_bond_is_written_as_a_change() {
    // UPSTREAM QUIRK: 0-1 is aromatic, a proposal deletes it, and the
    // candidate that makes 1-2 instead keeps it -- as an edit to aromatic.
    let g = graph(3, &[(0, 1, 4)]);
    let enumerated = enumerate(&g, &[Bond(0, 1, 0.0, 3.0), Bond(1, 2, 1.0, 2.0)]).unwrap();
    let picked = pick(&g, &enumerated, &[0.0, 1.0, -1.0]);
    assert_eq!(picked[0].candidate, 1);
    assert_eq!(picked[0].edits, vec![(1, 2, 1), (0, 1, 4)]);
    assert_eq!(picked[1].edits, vec![(0, 1, 0)]);
}

#[test]
fn the_same_molecules_twice_are_one_outcome() {
    let picked: Vec<Picked> =
        [3.0f32, 2.0, 1.0].iter().enumerate().map(|(i, &score)| Picked { candidate: i, edits: vec![], score }).collect();
    let products = vec![
        vec!["CCO".to_string(), "Br".to_string()],
        vec!["Br".to_string(), "CCO".to_string(), "Br".to_string()],
        vec!["CC".to_string()],
    ];
    let got = outcomes(&picked, &products);
    assert_eq!(got.len(), 2);
    assert_eq!(got[0].smiles, vec!["Br", "CCO"]);
    assert_eq!((got[1].rank, got[1].score), (2, 1.0));
    assert!((got[0].prob + got[1].prob - 1.0).abs() < 1e-6);
}

#[test]
fn a_reactant_is_dropped_by_its_spelling() {
    // UPSTREAM QUIRK: "OCC" is ethanol and is not what RDKit calls it.
    let fragments = BTreeMap::from([
        ("CCO".to_string(), Some(("CCO".to_string(), Some(46.07)))),
        ("CCOCC".to_string(), Some(("CCOCC".to_string(), Some(74.12)))),
        ("junk".to_string(), None),
    ]);
    let outcome = |rank, smiles: &[&str], score: f64, prob| Outcome {
        rank,
        smiles: smiles.iter().map(|s| s.to_string()).collect(),
        score,
        prob,
    };
    let all = [outcome(1, &["CCO", "junk"], -1.0, 0.5), outcome(2, &["CCO", "CCOCC"], -2.0, 0.25), outcome(3, &["CCOCC"], -3.0, 0.25)];
    let named = evaluate("CCO.C", &all, &fragments).unwrap();
    assert_eq!(named.len(), 1);
    assert_eq!((named[0].rank, named[0].outcome.smiles.as_str(), named[0].prob), (1, "CCOCC", 1.0));
    assert!((named[0].score - ((-2.0f64).exp() + (-3.0f64).exp()).ln()).abs() < 1e-12);
    let spelled = evaluate("OCC.C", &all, &fragments).unwrap();
    assert_eq!(spelled.iter().map(|a| a.outcome.smiles.as_str()).collect::<Vec<_>>(), vec!["CCO", "CCOCC"]);
}

#[test]
fn the_real_weights_answer_the_probes() {
    let Ok(dir) = std::env::var("FORWARD_WLDN5_WEIGHTS") else {
        eprintln!("FORWARD_WLDN5_WEIGHTS is not set: skipped");
        return;
    };
    let read = |name: &str| std::fs::read(format!("{dir}/{name}")).unwrap();
    let meta: Meta = serde_json::from_slice(&read("meta.json")).unwrap();
    let floats: Vec<f32> =
        read("weights.bin").chunks_exact(4).map(|b| f32::from_le_bytes([b[0], b[1], b[2], b[3]])).collect();
    let predictor = Predictor::new(&meta, floats).unwrap();
    let probes: Probes = serde_json::from_slice(&read("probes.json")).unwrap();

    let (mut answered, mut candidates, mut swapped, mut boundary, mut worst_core, mut worst_rank) = (0, 0, 0, 0, 0f64, 0f64);
    // How close the nearest two decisions came, as a fraction of the scale:
    // the eightieth score kept and the first dropped are not in a probe, so
    // this is the ranker's, among the candidates it wrote out.
    let mut nearest = f64::INFINITY;
    for probe in &probes.probes {
        let name = format!("{} {:?}", probe.model, probe.reactants);
        let Some(graph) = &probe.graph else {
            // What fails before the networks are asked is the chemistry's
            // to fail. Too few atoms is this crate's.
            if probe.fails.as_deref() == Some("InvalidArgumentError") {
                let atoms = probe.reactants.chars().filter(char::is_ascii_alphabetic).count();
                let small = super::tests::graph(atoms, &[]);
                assert!(matches!(predictor.bonds(&probe.model, &small), Err(Error::Few { .. })), "{name}");
            }
            continue;
        };
        graph.check().unwrap();

        let bonds = predictor.bonds(&probe.model, graph).unwrap();
        let all = predictor.model(&probe.model).unwrap().core.scores(graph).unwrap();
        let scale = all.iter().map(|s| s.abs() as f64).fold(0.0, f64::max);
        // The same bonds, and the same score in each place. Not the same
        // bond in each place: a molecule with a symmetry has atoms that
        // score alike but for the order they were summed in, and which of
        // two such comes first is that noise on either side. Where such a
        // tie is across the eightieth place the two sides keep different
        // bonds, each scoring what the eightieth does.
        let set = |bonds: &[Bond]| bonds.iter().map(|b| (b.0, b.1, (b.2 * 2.0) as usize)).collect::<BTreeSet<_>>();
        let (mine, theirs) = (set(&bonds), set(&probe.bonds));
        let same_bonds = mine == theirs;
        let eightieth = all[top(&all, KEPT)[KEPT - 1]] as f64;
        for &(x, y, twice) in mine.symmetric_difference(&theirs) {
            let order = ORDERS.iter().position(|&o| o * 2.0 == twice as f64).unwrap();
            let score = all[(x * graph.atoms + y) * ORDERS.len() + order] as f64;
            assert!(near(score, eightieth, scale), "{name}: bond {x}-{y} is kept by one side only, and scores {score} where the eightieth scores {eightieth}");
            boundary += 1;
        }
        for (got, want) in bonds.iter().zip(&probe.bonds) {
            if mine != theirs {
                break;
            }
            assert!(near(got.3, want.3, scale), "{name}: {got:?} where upstream has {want:?}");
            worst_core = worst_core.max((got.3 - want.3).abs() / scale.max(1.0));
            if (got.0, got.1, got.2) != (want.0, want.1, want.2) {
                swapped += 1;
            }
        }

        // From upstream's own bonds, so that this stage is held to
        // upstream's and not to the one before it.
        let enumerated = enumerate(graph, &probe.bonds).unwrap();
        assert_eq!(enumerated.configurations, probe.configurations, "{name}: candidates");

        let scores = predictor.scores(&probe.model, graph, &enumerated).unwrap();
        let scale = probe.scores.iter().map(|s| s.abs()).fold(0.0, f64::max);
        for (i, (got, want)) in scores.iter().zip(&probe.scores).enumerate() {
            assert!(near(*got as f64, *want, scale), "{name}: candidate {i} scores {got} where upstream has {want}");
            worst_rank = worst_rank.max((*got as f64 - want).abs() / scale.max(1.0));
        }

        // From upstream's own scores, likewise.
        let theirs: Vec<f32> = probe.scores.iter().map(|&s| s as f32).collect();
        let picked = pick(graph, &enumerated, &theirs);
        assert_eq!(picked.len(), probe.picked.len(), "{name}: candidates written out");
        for (got, want) in picked.iter().zip(&probe.picked) {
            assert_eq!((got.candidate, &got.edits), (want.candidate, &want.edits), "{name}: a candidate written out");
        }
        for pair in picked.windows(2) {
            nearest = nearest.min((pair[0].score - pair[1].score).abs() as f64 / scale.max(1.0));
        }

        let products: Vec<Vec<String>> = probe.picked.iter().map(|p| p.products.clone()).collect();
        let got = outcomes(&picked, &products);
        assert_eq!(got.len(), probe.outcomes.len(), "{name}: outcomes");
        for (got, want) in got.iter().zip(&probe.outcomes) {
            assert_eq!((got.rank, &got.smiles), (want.rank, &want.smiles), "{name}: an outcome");
            assert!(near(got.score, want.score, 1.0) && (got.prob - want.prob).abs() < 1e-6, "{name}: {got:?} where upstream has {want:?}");
        }

        let got = evaluate(&probe.reactants, &probe.outcomes, &probe.fragments).unwrap();
        let want = &probe.answer[0];
        assert_eq!(got.len(), want.len(), "{name}: answers");
        for (got, want) in got.iter().zip(want) {
            assert_eq!((got.rank, &got.outcome), (want.rank, &want.outcome), "{name}: an answer");
            assert!(
                (got.score - want.score).abs() < 1e-9 && (got.prob - want.prob).abs() < 1e-12 && (got.mol_wt - want.mol_wt).abs() < 1e-9,
                "{name}: {got:?} where upstream has {want:?}"
            );
        }
        // The cuts' room is what it is in upstream's own numbers.
        let margins = predictor.margins(&probe.model, graph).unwrap();
        if same_bonds && probe.scores.len() > TOP_N {
            let mut sorted = probe.scores.clone();
            sorted.sort_by(|a, b| b.partial_cmp(a).unwrap());
            let want = sorted[TOP_N - 1] - sorted[TOP_N];
            assert!(near(margins.written.unwrap(), want, scale), "{name}: the hundredth candidate's room");
        }
        assert_eq!(margins.written.is_some(), probe.scores.len() > TOP_N, "{name}: whether a candidate was not written");
        answered += 1;
        candidates += probe.configurations.len();
    }
    assert!(answered >= 40, "only {answered} probes were answered");
    eprintln!(
        "{answered} probes, {candidates} candidates, {swapped} proposed bonds in another place than upstream's and {boundary} kept by one side only, each a tie; worst score apart, as a fraction of the largest: classifier {worst_core:.2e}, ranker {worst_rank:.2e}; nearest two candidates written out {nearest:.2e}"
    );
}
