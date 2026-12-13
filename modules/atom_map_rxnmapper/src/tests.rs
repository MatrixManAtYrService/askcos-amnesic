//! The tokenizer against Python's own regular expression, and the mapping
//! against cases small enough to work by hand.
//!
//! `the_probes_tokenize_as_python_does` needs the weights derivation, whose
//! probes hold what `re.findall` and the vocabulary made of real reactions:
//! skipped in a bare `cargo test`, run in `nix flake check`. Whether the
//! mapping is upstream's over a real attention is `nix/atom_map_rxnmapper`'s
//! question, against a recording made by upstream's own interpreter.

use super::*;

fn mapper() -> Mapper {
    let vocab = ["[PAD]", "[UNK]", "[CLS]", "[SEP]", "C", "O", ">>", "c", "(", ")", "=", "1", "N", "."];
    Mapper::new(Meta {
        vocab: vocab.iter().map(|token| token.to_string()).collect(),
        unk: 1,
        cls: 2,
        sep: 3,
        attention_multiplier: 90.0,
        max_tokens: 16,
    })
    .unwrap()
}

fn chain(types: &[u32]) -> Molecule {
    Molecule { types: types.to_vec(), bonds: (1..types.len()).map(|i| [i - 1, i]).collect() }
}

/// An attention of `n` by `n` zeros with the given `(from, to, value)` set.
fn attention(n: usize, entries: &[(usize, usize, f32)]) -> Vec<f32> {
    let mut made = vec![0.0; n * n];
    for &(from, to, value) in entries {
        made[from * n + to] = value;
    }
    made
}

#[test]
fn the_pattern_is_applied_in_order() {
    let tokens = |text: &str| tokenize(text);
    assert_eq!(tokens("CCl.Br>>[NH4+]"), ["C", "Cl", ".", "Br", ">>", "[NH4+]"]);
    assert_eq!(tokens("c1ccccc1C(=O)N"), ["c", "1", "c", "c", "c", "c", "c", "1", "C", "(", "=", "O", ")", "N"]);
    assert_eq!(tokens("C%12CC%12"), ["C", "%12", "C", "C", "%12"]);
    assert_eq!(tokens("[C@@H](F)/C=C\\I"), ["[C@@H]", "(", "F", ")", "/", "C", "=", "C", "\\", "I"]);
    assert_eq!(tokens("C@@C"), ["C", "@", "@", "C"]);
    assert_eq!(tokens("A>B>>C~D"), [">", "B", ">>", "C", "~"]);
}

#[test]
fn what_the_pattern_does_not_match_is_dropped() {
    // `Si` outside brackets is `S` and a dropped `i`; `[]` and an unclosed
    // bracket match nothing; `%1` is a `1`.
    assert_eq!(tokenize("Si"), ["S"]);
    assert_eq!(tokenize("C[]C"), ["C", "C"]);
    assert_eq!(tokenize("C[NH"), ["C", "N"]);
    assert_eq!(tokenize("C%1C"), ["C", "1", "C"]);
    assert_eq!(tokenize("a b\tC"), ["b", "C"]);
}

#[test]
fn an_unknown_token_is_unk_and_a_long_reaction_is_refused() {
    let mapper = mapper();
    assert_eq!(mapper.encode("C[Zn]>>O").unwrap(), [2, 4, 1, 6, 5, 3]);
    assert_eq!(mapper.tokens("CO>>OC"), ["[CLS]", "C", "O", ">>", "O", "C", "[SEP]"]);
    assert_eq!(mapper.encode("CCCCCCC>>CCCCCCC"), Err(Error::TooLong { tokens: 17, max: 16 }));
    assert!(mapper.encode("CCCCCCC>>CCCCCC").is_ok());
}

#[test]
fn numpy_sums_a_row_in_eight_and_then_in_halves() {
    // Under eight: left to right.
    assert_eq!(pairwise_sum(&[1e16, 1.0, -1e16, 1.0]), 1.0);
    assert_eq!(pairwise_sum(&[1e16, -1e16, 1.0, 1.0]), 2.0);
    // Eight to 128: eight running sums. The two large values share the
    // first and cancel there; left to right, the 1.0 between them is lost.
    let mut eights = vec![0.0; 24];
    eights[0] = 1e16;
    eights[1] = 1.0;
    eights[8] = -1e16;
    assert_eq!(pairwise_sum(&eights), 1.0);
    assert_eq!(eights.iter().sum::<f64>(), 0.0);
    // What is past the last whole eight is added at the end.
    let mut tail = vec![0.0; 18];
    tail[0] = 1e16;
    tail[8] = -1e16;
    tail[17] = 1.0;
    assert_eq!(pairwise_sum(&tail), 1.0);
    // Past 128: halves, the first a multiple of eight. 136 splits 64 | 72,
    // so the 1.0 meets the -1e16 in the second half and is lost; left to
    // right the large values cancel first and it is kept.
    let mut halves = vec![0.0; 136];
    halves[0] = 1e16;
    halves[64] = -1e16;
    halves[65] = 1.0;
    assert_eq!(pairwise_sum(&halves), 0.0);
    assert_eq!(halves.iter().sum::<f64>(), 1.0);
    let plain: Vec<f64> = (1..=300).map(f64::from).collect();
    assert_eq!(pairwise_sum(&plain), 45150.0);
}

#[test]
fn one_candidate_each_is_a_tie_the_first_product_atom_wins() {
    // [CLS] C O >> O C [SEP]
    let graph = Graph { reactants: vec![chain(&[6, 8])], products: vec![chain(&[8, 6])] };
    let made = mapper()
        .map("CO>>OC", &graph, &attention(7, &[(4, 2, 0.25), (2, 4, 0.5), (5, 1, 0.125)]))
        .unwrap();
    assert_eq!(made.vector, [1, 0]);
    assert_eq!(made.confidences, [1.0, 1.0]);
    assert_eq!(made.confidence, 1.0);
    // The other row's 1.0 is a tie and not an alternative; the zeros are.
    assert_eq!(made.margin, Some(1.0));
}

#[test]
fn a_choice_multiplies_its_neighbours_attention() {
    // [CLS] C C O >> C C O [SEP]: tokens 1 2 3 | 5 6 7.
    let graph = Graph { reactants: vec![chain(&[6, 6, 8])], products: vec![chain(&[6, 6, 8])] };
    let entries = [
        (5, 1, 0.5f32),
        (5, 2, 0.5),
        (6, 1, 0.6), // without the multiplier the middle carbon would go to the first
        (6, 2, 0.4),
        (7, 3, 0.1),
    ];
    let made = mapper().map("CCO>>CCO", &graph, &attention(9, &entries)).unwrap();
    assert_eq!(made.vector, [0, 1, 2]);
    let boosted = f64::from(0.4f32) * 90.0;
    assert_eq!(made.confidences, [1.0, boosted / (f64::from(0.6f32) + boosted), 1.0]);
    assert_eq!(made.confidence, made.confidences[1]);
    // The oxygen was chosen at 1.0 over the first carbon's 0.6.
    assert!((made.margin.unwrap() - 0.4).abs() < 1e-7);
}

#[test]
fn the_two_directions_are_added_at_float32() {
    let graph = Graph { reactants: vec![chain(&[6, 6])], products: vec![chain(&[6])] };
    // [CLS] C C >> C [SEP]: product token 4, reactant tokens 1 and 2.
    let (a, b, c) = (0.1f32, 0.2f32, 0.3f32);
    let made = mapper().map("CC>>C", &graph, &attention(6, &[(4, 1, a), (1, 4, b), (4, 2, c)])).unwrap();
    let first = f64::from(a + b);
    assert_ne!(first, f64::from(a) + f64::from(b));
    assert_eq!(made.vector, [0]);
    assert_eq!(made.confidences, [first / (first + f64::from(c))]);
}

#[test]
fn nothing_to_go_on_stops_the_mapping() {
    let graph = Graph { reactants: vec![chain(&[6, 8])], products: vec![chain(&[8, 7])] };
    // The oxygen has a candidate; the nitrogen has no atom of its element.
    let made = mapper().map("CO>>ON", &graph, &attention(7, &[(4, 2, 0.5), (5, 1, 0.5)])).unwrap();
    assert_eq!(made.vector, [1, -1]);
    assert_eq!(made.confidences, [1.0, 1.0]);
    // And an attention within 1e-8 of nothing is nothing.
    let made = mapper().map("CO>>OC", &graph_of_two(), &attention(7, &[])).unwrap();
    assert_eq!(made.vector, [-1, -1]);
    assert_eq!(made.confidence, 1.0);
}

fn graph_of_two() -> Graph {
    Graph { reactants: vec![chain(&[6, 8])], products: vec![chain(&[8, 6])] }
}

#[test]
fn molecules_are_laid_end_to_end() {
    // C.CO>>CCO: the lone carbon is no neighbour of anything.
    let graph = Graph { reactants: vec![chain(&[6]), chain(&[6, 8])], products: vec![chain(&[6, 6, 8])] };
    // [CLS] C . C O >> C C O [SEP]: reactants 1, 3, 4; products 6, 7, 8.
    let entries = [(8, 4, 0.9f32), (7, 1, 0.5), (7, 3, 0.4), (6, 1, 0.5), (6, 3, 0.5)];
    let made = mapper().map("C.CO>>CCO", &graph, &attention(10, &entries)).unwrap();
    // The oxygen first; its neighbour's attention to the oxygen's reactant
    // neighbour is multiplied, so the second carbon goes to reactant atom 1.
    assert_eq!(made.vector, [0, 1, 2]);
}

#[test]
fn what_upstream_raises_on_is_refused() {
    let mapper = mapper();
    let graph = graph_of_two();
    assert_eq!(mapper.map("CO.OC", &graph, &attention(7, &[])), Err(Error::NoArrow));
    assert_eq!(mapper.map("CO>>OC", &graph, &[0.0; 4]), Err(Error::Attention { tokens: 7, floats: 4 }));
    assert_eq!(
        mapper.map("CO>>O", &graph, &attention(6, &[])),
        Err(Error::Atoms { side: "products", tokens: 1, graph: 2 })
    );
    let nothing = Graph { reactants: vec![], products: vec![chain(&[8])] };
    assert_eq!(mapper.map(">>O", &nothing, &attention(4, &[])), Err(Error::Empty("reactants")));
    let broken = Graph { reactants: vec![Molecule { types: vec![6, 8], bonds: vec![[0, 2]] }], products: vec![chain(&[8, 6])] };
    assert_eq!(mapper.map("CO>>OC", &broken, &attention(7, &[])), Err(Error::Bond { atom: 2, atoms: 2 }));
}

#[derive(Deserialize)]
struct Probe {
    reaction: String,
    ids: Vec<i64>,
}

#[derive(Deserialize)]
struct Probes {
    probes: Vec<Probe>,
}

#[test]
fn the_probes_tokenize_as_python_does() {
    let Ok(dir) = std::env::var("ATOM_MAP_RXNMAPPER_WEIGHTS") else {
        eprintln!("ATOM_MAP_RXNMAPPER_WEIGHTS is not set: skipped");
        return;
    };
    let read = |name: &str| std::fs::read_to_string(format!("{dir}/{name}")).unwrap();
    let meta: Meta = serde_json::from_str(&read("meta.json")).unwrap();
    assert_eq!(meta.attention_multiplier, 90.0);
    let mapper = Mapper::new(meta).unwrap();
    let probes: Probes = serde_json::from_str(&read("probes.json")).unwrap();
    assert!(probes.probes.len() >= 24);
    for probe in &probes.probes {
        assert_eq!(mapper.encode(&probe.reaction).unwrap(), probe.ids, "{}", probe.reaction);
    }
    // The corpus's lines are the vocabulary's own tokens but for a mapped
    // atom, which is `[UNK]`: both are looked up here.
    let unknown = probes.probes.iter().filter(|probe| probe.ids.contains(&mapper.meta.unk)).count();
    assert!(unknown < probes.probes.len() / 2, "{unknown} probes hold an unknown token");
}
