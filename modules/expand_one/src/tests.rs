//! What this crate has to get right, pinned one behaviour at a time.
//!
//! Every test drives [`expand`] through a table-backed [`Callees`], so none of
//! it needs a model, a service or a network. That is the point of the trait:
//! the behaviours worth pinning here are about ordering, deduplication,
//! ranking and silent failure, and none of those is a question about
//! chemistry.
//!
//! The table's `canonicalize` is the identity on purpose. Real
//! canonicalisation is the chemistry module's job and is compared in
//! `docs/equivalence/chemistry.md`; mixing it in here would mean a failure
//! could be either crate's.

use super::*;

/// A [`Callees`] made of lookup tables.
#[derive(Default)]
struct Table {
    retro: Vec<RetroResult>,
    /// `None` makes the retro call fail, as an unreachable backend does.
    retro_fails: bool,
    /// `None` makes the filter answer nothing, as an outage does.
    plausibilities: Option<Vec<f64>>,
    scscores: HashMap<String, f64>,
    prices: HashMap<String, f64>,
    shapes: HashMap<String, Shape>,
    /// Makes `canonicalize` visibly change its input, so that the raw and
    /// canonical spellings of a reaction differ and a test can tell which one
    /// a check matched against.
    rename: bool,
    /// Every fragment the pricer was asked about, in order, so a test can
    /// check the cache rather than trusting it.
    priced: std::cell::RefCell<Vec<String>>,
    shaped: std::cell::RefCell<Vec<String>>,
}

impl Callees for Table {
    fn retro(&self, _smiles: &str, _option: &BackendOption) -> Option<Vec<RetroResult>> {
        if self.retro_fails {
            return None;
        }
        Some(self.retro.clone())
    }

    fn plausibilities(&self, reactions: &[String]) -> Vec<f64> {
        match &self.plausibilities {
            // Default: everything comfortably passes.
            None if !reactions.is_empty() => vec![0.9; reactions.len()],
            None => Vec::new(),
            Some(given) => given.clone(),
        }
    }

    fn scscores(&self, smiles: &[String]) -> HashMap<String, f64> {
        smiles
            .iter()
            .map(|s| (s.clone(), self.scscores.get(s).copied().unwrap_or(2.0)))
            .collect()
    }

    fn price(&self, smiles: &str) -> Substituted<(f64, String)> {
        self.priced.borrow_mut().push(smiles.to_string());
        match self.prices.get(smiles) {
            Some(ppg) => Substituted::answered((*ppg, "test".to_string())),
            None => Substituted::answered((0.0, String::new())),
        }
    }

    fn canonicalize(&self, smiles: &str) -> Option<String> {
        if smiles.is_empty() {
            return None;
        }
        if self.rename {
            return Some(format!("cano({smiles})"));
        }
        Some(smiles.to_string())
    }

    fn rms_molwt(&self, _smiles: &str) -> f64 {
        100.0
    }

    fn num_rings(&self, _smiles: &str) -> usize {
        1
    }

    fn shape(&self, smiles: &str) -> Option<Shape> {
        self.shaped.borrow_mut().push(smiles.to_string());
        Some(self.shapes.get(smiles).copied().unwrap_or(Shape {
            heavy_atoms: 10,
            nonaromatic_ring_bonds: 0,
            chiral_centers: 0,
        }))
    }
}

fn result(outcome: &str, normalized: f64) -> RetroResult {
    RetroResult {
        outcome: outcome.to_string(),
        model_score: normalized,
        normalized_model_score: normalized,
        template_necessary_reagent: None,
    }
}

#[test]
fn ties_share_a_rank_and_leave_a_gap() {
    // Upstream advances `current_rank` only when the score changes, so equal
    // scores get equal ranks and the sequence skips: [1, 1, 3], never
    // [1, 2, 3] or [1, 1, 2].
    let results = vec![result("a", 0.5), result("b", 0.5), result("c", 0.2)];
    assert_eq!(assign_ranks(&results), vec![1, 1, 3]);

    let all_tied = vec![result("a", 0.5), result("b", 0.5), result("c", 0.5)];
    assert_eq!(assign_ranks(&all_tied), vec![1, 1, 1]);

    assert_eq!(assign_ranks(&[]), Vec::<usize>::new());
}

#[test]
fn a_score_exactly_on_the_threshold_is_kept() {
    // Upstream's test is `if plausibility < threshold: continue`, a rejection,
    // so the boundary belongs to the keeper. This had been `>` in three places
    // on the comparison side before upstream's controller was read.
    assert!(keeps(0.75, 0.75));
    assert!(!keeps(0.75 - f64::EPSILON, 0.75));
    assert!(!keeps(FILTER_OUTAGE_SUBSTITUTE, DEFAULT_FILTER_THRESHOLD));
}

#[test]
fn duplicate_outcomes_add_rather_than_average() {
    // `average_model_score` divides by the number of backends asked, not by
    // the number of results contributing, and `+=` accumulates. With one
    // backend the "average" of two 0.3s is 0.6.
    let table = Table {
        retro: vec![result("P", 0.3), result("P", 0.3), result("Q", 0.4)],
        ..Default::default()
    };
    let expansion = expand(&table, "target", &Options::default()).unwrap();

    let p = expansion
        .outcomes
        .iter()
        .find(|o| o.outcome == "P")
        .unwrap();
    assert_eq!(p.average_model_score, 0.6);
    assert_eq!(p.contributors.len(), 2);
    // Both contributors keep their own rank: the duplicate was rank 1 twice.
    assert_eq!(
        p.contributors.iter().map(|c| c.rank).collect::<Vec<_>>(),
        vec![1, 1]
    );
    assert_eq!(expansion.proposed, 3);
}

#[test]
fn two_backends_make_it_a_real_average() {
    let table = Table {
        retro: vec![result("P", 0.4)],
        ..Default::default()
    };
    let options = Options {
        backends: vec![BackendOption::default(), BackendOption::default()],
        ..Default::default()
    };
    let expansion = expand(&table, "target", &options).unwrap();
    // Asked twice, so each arm's 0.4 contributes 0.2 and the sum is 0.4.
    assert_eq!(expansion.outcomes[0].average_model_score, 0.4);
    assert_eq!(expansion.outcomes[0].contributors.len(), 2);
}

#[test]
fn a_backend_that_is_down_narrows_the_answer_rather_than_ending_it() {
    let table = Table {
        retro: vec![result("P", 0.4)],
        retro_fails: true,
        ..Default::default()
    };
    let expansion = expand(&table, "target", &Options::default()).unwrap();
    assert!(expansion.outcomes.is_empty());
    assert_eq!(expansion.proposed, 0);
    // And it is not mistaken for a filter outage: nothing was proposed.
    assert!(!expansion.died_of_a_filter_outage());
}

#[test]
fn a_filter_outage_looks_like_a_dead_end_and_says_so() {
    // Upstream substitutes 0.5 for every reaction when the batch call answers
    // nothing. 0.5 is below the 0.75 default, so every precursor is discarded
    // and the node has no children -- indistinguishable, upstream, from a
    // molecule nothing can make.
    let table = Table {
        retro: vec![result("P", 0.4), result("Q", 0.3)],
        plausibilities: Some(Vec::new()),
        ..Default::default()
    };
    let expansion = expand(&table, "target", &Options::default()).unwrap();

    assert!(expansion.outcomes.is_empty());
    assert_eq!(expansion.dropped.below_threshold, 2);
    assert!(expansion.filter_was_substituted);
    // The whole point: the two cases are told apart.
    assert!(expansion.died_of_a_filter_outage());
}

#[test]
fn a_genuine_dead_end_is_not_reported_as_an_outage() {
    let table = Table {
        retro: vec![result("P", 0.4)],
        plausibilities: Some(vec![0.01]),
        ..Default::default()
    };
    let expansion = expand(&table, "target", &Options::default()).unwrap();
    assert!(expansion.outcomes.is_empty());
    assert_eq!(expansion.dropped.below_threshold, 1);
    assert!(!expansion.filter_was_substituted);
    assert!(!expansion.died_of_a_filter_outage());
}

#[test]
fn a_filter_that_answers_short_is_refused_not_truncated() {
    // Upstream's `zip` would drop the tail of the precursors as though they
    // had been judged. A DELIBERATE divergence: a broken filter must not be
    // able to produce a narrower tree that looks legitimate.
    let table = Table {
        retro: vec![result("P", 0.4), result("Q", 0.3), result("R", 0.2)],
        plausibilities: Some(vec![0.9, 0.9]),
        ..Default::default()
    };
    let error = expand(&table, "target", &Options::default()).unwrap_err();
    assert_eq!(
        error,
        Error::Mismatched {
            callee: "fast_filter",
            asked: 3,
            answered: 2
        }
    );
}

#[test]
fn turning_the_filter_off_keeps_everything() {
    // Hardcoded to 1.0 upstream, "since tree analysis still relies on these".
    let table = Table {
        retro: vec![result("P", 0.4), result("Q", 0.3)],
        plausibilities: Some(Vec::new()),
        ..Default::default()
    };
    let options = Options {
        use_fast_filter: false,
        ..Default::default()
    };
    let expansion = expand(&table, "target", &options).unwrap();
    assert_eq!(expansion.outcomes.len(), 2);
    assert!(expansion.outcomes.iter().all(|o| o.plausibility == 1.0));
    assert!(!expansion.filter_was_substituted);
}

#[test]
fn the_molecule_proposing_itself_is_dropped() {
    let table = Table {
        retro: vec![result("target", 0.9), result("P", 0.4)],
        ..Default::default()
    };
    let expansion = expand(&table, "target", &Options::default()).unwrap();
    assert_eq!(expansion.dropped.self_reaction, 1);
    assert_eq!(expansion.outcomes.len(), 1);
    assert_eq!(expansion.outcomes[0].outcome, "P");
}

#[test]
fn banned_chemicals_are_matched_per_fragment() {
    // The check is against each `.`-separated fragment, not the joined string,
    // so banning one reagent removes every precursor set containing it.
    let table = Table {
        retro: vec![result("A.B", 0.9), result("A.C", 0.4)],
        ..Default::default()
    };
    let options = Options {
        banned_chemicals: vec!["B".to_string()],
        ..Default::default()
    };
    let expansion = expand(&table, "target", &options).unwrap();
    assert_eq!(expansion.dropped.banned_chemical, 1);
    assert_eq!(expansion.outcomes[0].outcome, "A.C");
}

#[test]
fn a_banned_reaction_matches_either_spelling_of_the_product() {
    // Upstream builds the key twice, once with the caller's raw SMILES and
    // once with the canonical form, and either match bans it. The table is put
    // in `rename` mode so the two spellings genuinely differ -- with an
    // identity canonicaliser they coincide and this test would pass while
    // checking only one of them.
    for banned in ["cano(P)>>target", "cano(P)>>cano(target)"] {
        let table = Table {
            retro: vec![result("P", 0.9)],
            rename: true,
            ..Default::default()
        };
        let options = Options {
            banned_reactions: vec![banned.to_string()],
            ..Default::default()
        };
        let expansion = expand(&table, "target", &options).unwrap();
        assert_eq!(expansion.dropped.banned_reaction, 1);
        assert!(expansion.outcomes.is_empty());
    }
}

#[test]
fn the_filter_is_asked_about_the_raw_product_not_the_canonical_one() {
    // `processed_product = smiles` -- the caller's unmodified argument -- while
    // the precursor side is canonical. The asymmetry is upstream's.
    struct Spy(std::cell::RefCell<Vec<String>>);
    impl Callees for Spy {
        fn retro(&self, _s: &str, _o: &BackendOption) -> Option<Vec<RetroResult>> {
            Some(vec![result("P", 0.4)])
        }
        fn plausibilities(&self, reactions: &[String]) -> Vec<f64> {
            self.0.borrow_mut().extend(reactions.iter().cloned());
            vec![0.9; reactions.len()]
        }
        fn scscores(&self, s: &[String]) -> HashMap<String, f64> {
            s.iter().map(|s| (s.clone(), 2.0)).collect()
        }
        fn price(&self, _s: &str) -> Substituted<(f64, String)> {
            Substituted::answered((0.0, String::new()))
        }
        fn canonicalize(&self, smiles: &str) -> Option<String> {
            // A canonicaliser that visibly changes its input.
            Some(format!("cano({smiles})"))
        }
        fn rms_molwt(&self, _s: &str) -> f64 {
            1.0
        }
        fn num_rings(&self, _s: &str) -> usize {
            0
        }
        fn shape(&self, _s: &str) -> Option<Shape> {
            Some(Shape::default())
        }
    }

    let spy = Spy(Default::default());
    expand(&spy, "RAW", &Options::default()).unwrap();
    // Precursor canonical, product raw.
    assert_eq!(spy.0.borrow().as_slice(), ["cano(P)>>RAW"]);
}

#[test]
fn an_unreadable_product_is_an_error_not_an_empty_expansion() {
    let table = Table::default();
    assert_eq!(
        expand(&table, "", &Options::default()).unwrap_err(),
        Error::Unreadable(String::new())
    );
}

#[test]
fn an_unreadable_precursor_is_counted_and_skipped() {
    let table = Table {
        retro: vec![result("", 0.9), result("P", 0.4)],
        ..Default::default()
    };
    let expansion = expand(&table, "target", &Options::default()).unwrap();
    assert_eq!(expansion.dropped.unreadable, 1);
    assert_eq!(expansion.outcomes.len(), 1);
}

#[test]
fn fragments_are_priced_once_per_call_and_only_after_the_threshold() {
    // Two outcomes share fragment A, so it is priced once; R is implausible,
    // so its fragments are never priced at all.
    let table = Table {
        retro: vec![result("A.B", 0.9), result("A.C", 0.5), result("R", 0.4)],
        plausibilities: Some(vec![0.9, 0.9, 0.01]),
        ..Default::default()
    };
    let expansion = expand(&table, "target", &Options::default()).unwrap();
    assert_eq!(expansion.outcomes.len(), 2);
    assert_eq!(table.priced.borrow().as_slice(), ["A", "B", "C"]);
}

#[test]
fn a_buyable_fragment_is_never_measured() {
    // Upstream computes the structural numbers *inside* `_get_relevance`,
    // after the `if ppg:` branch has returned. So a purchasable fragment never
    // reaches RDKit, and a port that measured it eagerly would agree on every
    // value while asking the chemistry module more often.
    let table = Table {
        retro: vec![result("CHEAP.DEAR", 0.9)],
        prices: [("CHEAP".to_string(), 5.0)].into_iter().collect(),
        ..Default::default()
    };
    let expansion = expand(&table, "target", &Options::default()).unwrap();
    assert_eq!(table.shaped.borrow().as_slice(), ["DEAR"]);

    let prices = &expansion.outcomes[0].prices;
    assert_eq!(prices[0].ppg, 5.0);
    assert!(prices[0].shape.is_none());
    assert!(prices[1].shape.is_some());
}

#[test]
fn buyable_means_every_fragment_has_a_price() {
    let table = Table {
        retro: vec![result("A.B", 0.9), result("C.D", 0.5)],
        prices: [
            ("A".to_string(), 1.0),
            ("B".to_string(), 2.0),
            ("C".to_string(), 3.0),
        ]
        .into_iter()
        .collect(),
        ..Default::default()
    };
    let expansion = expand(&table, "target", &Options::default()).unwrap();
    let by_name = |name: &str| {
        expansion
            .outcomes
            .iter()
            .find(|o| o.outcome == name)
            .unwrap()
            .clone()
    };
    assert!(by_name("A.B").buyable());
    // D has no price, so the set is not purchasable and the node not terminal.
    assert!(!by_name("C.D").buyable());
}

#[test]
fn a_negative_price_is_purchasable() {
    // `utils.is_terminal` reads `bool(ppg)`, not `ppg > 0`, so a catalogue
    // row carrying a credit makes a node terminal upstream. Mirrored rather
    // than corrected, and mirrored in both places: `fragment_score` sends the
    // same fragment down its "basically free" branch, and a port that agreed
    // there while disagreeing here would be inconsistent with itself.
    //
    // No row of upstream's own 739,719-row catalogue is priced at or below
    // zero (`docs/equivalence/pricer.md`), so nothing upstream ships reaches
    // this. Somebody's own catalogue might.
    let table = Table {
        retro: vec![result("A.B", 0.9)],
        prices: [("A".to_string(), -1.0), ("B".to_string(), 2.0)]
            .into_iter()
            .collect(),
        ..Default::default()
    };
    let expansion = expand(&table, "target", &Options::default()).unwrap();
    let outcome = &expansion.outcomes[0];
    assert!(outcome.buyable());
    // And the heuristic agrees: priced, so no shape was measured for it.
    assert!(outcome.prices[0].shape.is_none());
    assert_eq!(outcome.prices[0].ppg, -1.0);
}

#[test]
fn a_pricer_outage_is_told_apart_from_a_catalogue_miss() {
    // Upstream returns 0.0 for a connection error, for any other exception and
    // for a genuine miss, so a pricer that is down makes everything look
    // unpurchasable and no search ever terminates on price. The value stays
    // upstream's; the flag is what lets a recording say which it was.
    struct Down;
    impl Callees for Down {
        fn retro(&self, _s: &str, _o: &BackendOption) -> Option<Vec<RetroResult>> {
            Some(vec![result("P", 0.4)])
        }
        fn plausibilities(&self, r: &[String]) -> Vec<f64> {
            vec![0.9; r.len()]
        }
        fn scscores(&self, s: &[String]) -> HashMap<String, f64> {
            s.iter().map(|s| (s.clone(), 2.0)).collect()
        }
        fn price(&self, _s: &str) -> Substituted<(f64, String)> {
            Substituted::missing((0.0, String::new()))
        }
        fn canonicalize(&self, s: &str) -> Option<String> {
            Some(s.to_string())
        }
        fn rms_molwt(&self, _s: &str) -> f64 {
            1.0
        }
        fn num_rings(&self, _s: &str) -> usize {
            0
        }
        fn shape(&self, _s: &str) -> Option<Shape> {
            Some(Shape::default())
        }
    }

    let expansion = expand(&Down, "target", &Options::default()).unwrap();
    let outcome = &expansion.outcomes[0];
    assert_eq!(outcome.prices[0].ppg, 0.0);
    assert!(!outcome.buyable());
    assert!(outcome.price_was_substituted());
}

#[test]
fn tied_scores_keep_arrival_order_and_so_the_ranks_are_insertion_ordered() {
    // Python's `sorted` is stable and so is Rust's `sort_by`. With identical
    // scores the rank is decided by dedup order, which is retro arrival order.
    // A port that sorted unstably would match every score and disagree about
    // every tied rank.
    let table = Table {
        retro: vec![
            result("first", 0.5),
            result("second", 0.5),
            result("third", 0.5),
        ],
        // Equal prices and shapes, so the heuristic cannot break the tie.
        ..Default::default()
    };
    let expansion = expand(&table, "target", &Options::default()).unwrap();
    assert_eq!(
        expansion
            .outcomes
            .iter()
            .map(|o| (o.outcome.as_str(), o.precursor_rank))
            .collect::<Vec<_>>(),
        vec![("first", 1), ("second", 2), ("third", 3)]
    );
}

#[test]
fn the_scscore_rerank_puts_the_simplest_first() {
    // `reverse=False` for this one backend alone: a lower synthetic complexity
    // ranks better, where every other score ranks higher-is-better.
    let table = Table {
        retro: vec![result("hard", 0.9), result("easy", 0.5)],
        scscores: [("hard".to_string(), 4.5), ("easy".to_string(), 1.2)]
            .into_iter()
            .collect(),
        ..Default::default()
    };
    let options = Options {
        rerank: Rerank::Scscore,
        ..Default::default()
    };
    let expansion = expand(&table, "target", &options).unwrap();
    assert_eq!(
        expansion
            .outcomes
            .iter()
            .map(|o| o.outcome.as_str())
            .collect::<Vec<_>>(),
        vec!["easy", "hard"]
    );
    assert_eq!(expansion.outcomes[0].precursor_score, 1.2);
}

#[test]
fn the_model_score_rerank_is_the_accumulated_sum() {
    let table = Table {
        retro: vec![result("P", 0.3), result("P", 0.3), result("Q", 0.5)],
        ..Default::default()
    };
    let options = Options {
        rerank: Rerank::ModelScore,
        ..Default::default()
    };
    let expansion = expand(&table, "target", &options).unwrap();
    // P accumulated to 0.6 and so outranks Q's 0.5, though each of P's own
    // templates scored lower than Q's.
    assert_eq!(expansion.outcomes[0].outcome, "P");
    assert_eq!(expansion.outcomes[0].precursor_score, 0.6);
}

#[test]
fn the_relevance_heuristic_prefers_buyable_and_small() {
    // Every term is negative, so "higher is better" means "less penalised".
    // A buyable fragment contributes -ppg/1000, which is nothing next to the
    // heuristic's tens: upstream's comment calls it "basically free".
    let buyable = Fragment {
        ppg: 5.0,
        shape: Shape::default(),
    };
    let small = Fragment {
        ppg: 0.0,
        shape: Shape {
            heavy_atoms: 4,
            nonaromatic_ring_bonds: 0,
            chiral_centers: 0,
        },
    };
    let large = Fragment {
        ppg: 0.0,
        shape: Shape {
            heavy_atoms: 30,
            nonaromatic_ring_bonds: 6,
            chiral_centers: 2,
        },
    };

    let one = |f: Fragment| relevance_score(&[f], None, 1.0).unwrap();
    assert!(one(buyable.clone()) > one(small.clone()));
    assert!(one(small) > one(large));
    assert_eq!(one(buyable), -0.005);
}

#[test]
fn benzene_scores_no_ring_bonds() {
    // `sum(b.IsInRing() - b.GetIsAromatic() for b in mol.GetBonds())` is not
    // "ring bonds": an aromatic ring bond contributes 1 - 1 == 0. So the term
    // counts non-aromatic ring bonds, and an aromatic ring is free of it.
    let aromatic = Fragment {
        ppg: 0.0,
        shape: Shape {
            heavy_atoms: 6,
            nonaromatic_ring_bonds: 0,
            chiral_centers: 0,
        },
    };
    let saturated = Fragment {
        ppg: 0.0,
        shape: Shape {
            heavy_atoms: 6,
            nonaromatic_ring_bonds: 6,
            chiral_centers: 0,
        },
    };
    let score = |f| relevance_score(&[f], None, 1.0).unwrap();
    assert_eq!(score(aromatic), -2.0 * 6f64.powf(1.5));
    assert_eq!(score(saturated), -2.0 * 6f64.powf(1.5) - 6f64.powf(1.5));
}

#[test]
fn the_necessary_reagent_term_is_half_the_bracket_count_squared() {
    // `necessary_reagent.count("[") / 2.0` -- halved because the atoms are
    // written as bracketed pairs. Dead on upstream's search path, since
    // `result["template"]` is only set by template extraction; implemented
    // because the UI can reach it.
    let fragment = Fragment {
        ppg: 0.0,
        shape: Shape::default(),
    };
    let without = relevance_score(std::slice::from_ref(&fragment), None, 1.0).unwrap();
    let with = relevance_score(std::slice::from_ref(&fragment), Some("[C][O][N][H]"), 1.0).unwrap();
    // Four brackets, so two atoms, so -4 * 2^2 == -16.
    assert_eq!(with - without, -16.0);
    // And `None` and `""` agree, which is the case the search actually takes.
    assert_eq!(
        relevance_score(&[fragment], Some(""), 1.0).unwrap(),
        without
    );
}

#[test]
fn dividing_by_the_model_score_rewards_a_confident_template() {
    // All numerator terms are negative, so dividing by a *smaller* model score
    // makes the result more negative: a precursor the model was unsure about
    // ranks worse, for the same chemistry.
    let fragment = Fragment {
        ppg: 0.0,
        shape: Shape {
            heavy_atoms: 10,
            nonaromatic_ring_bonds: 0,
            chiral_centers: 0,
        },
    };
    let confident = relevance_score(std::slice::from_ref(&fragment), None, 0.9).unwrap();
    let unsure = relevance_score(std::slice::from_ref(&fragment), None, 0.1).unwrap();
    assert!(confident > unsure);
    // A zero model score cannot come out of a softmax; upstream would raise
    // ZeroDivisionError, so this refuses rather than inventing an answer.
    assert_eq!(relevance_score(&[fragment], None, 0.0), None);
}

#[test]
fn a_branch_the_search_never_takes_is_refused_by_name() {
    // Template extraction, reacting atoms, the selectivity check and
    // clustering are unimplemented because `mcts/api/expand_one_api.py` never
    // asks for them. The error names which, so a caller that does ask learns
    // what is missing rather than receiving a quietly different answer.
    let error = Error::NotOnTheSearchPath("clustering");
    assert_eq!(
        error.to_string(),
        "clustering is not implemented: a tree search never asks for it"
    );
}

// -- the recorded callees -----------------------------------------------------
//
// The comparison replays what upstream's own services answered, so these are
// about the recording being *complete* rather than about chemistry: a hole in
// it must read as a hole, never as a service that said "nothing".

#[test]
fn a_recording_replays_an_expansion() {
    let request = serde_json::json!({
        "smiles": "P",
        "recording": {
            "canonical": {"P": "P", "A.B": "A.B"},
            "retro": {
                "template_relevance|reaxys|100|0.995": [
                    {"outcome": "A.B", "model_score": 0.9, "normalized_model_score": 0.6,
                     "template_necessary_reagent": null}
                ]
            },
            "plausibility": {"A.B>>P": 0.9},
            "scscore": {"A.B": 2.0},
            "price": {"A": {"ppg": 1.0, "source": "MC"}, "B": {"ppg": 2.0, "source": "CS"}},
            "rms_molwt": {"A.B": 50.0},
            "num_rings": {"A.B": 1},
            "shape": {}
        }
    });
    let answered = answer(&request.to_string()).unwrap();
    let Answer::Expanded { expansion, .. } = answered else {
        panic!("not expanded: {answered:?}");
    };
    assert_eq!(expansion.outcomes.len(), 1);
    let outcome = &expansion.outcomes[0];
    assert_eq!(outcome.outcome, "A.B");
    assert!(outcome.buyable());
    assert_eq!(outcome.plausibility, 0.9);
    assert_eq!(outcome.precursor_rank, 1);
    // Both fragments were priced, so neither needed a shape -- which is why
    // the empty `shape` map above is not a hole.
    assert!(outcome.prices.iter().all(|p| p.shape.is_none()));
}

#[test]
fn a_recorded_number_survives_the_json_round_trip_bit_for_bit() {
    // Run 52's finding, and the reason `float_roundtrip` is on in the
    // workspace's serde_json. Without that feature serde_json's parser is
    // allowed to be up to 1 ULP off, and every number in a recording crosses
    // JSON twice: Python writes it, this parses it, this writes it back,
    // Python reads it. Thirty of run 52's seventy-two outcomes came back a
    // single bit from the plausibility and scscore the recording held, and the
    // comparison reported it as the port attaching different numbers to an
    // outcome -- which is exactly the fault `properties` exists to catch, so
    // the lens was right and the port was wrong.
    //
    // The two values are real ones from that run, chosen because they are the
    // ones that moved. Spelled as text rather than as float literals, because
    // a literal would be parsed by rustc and this is a test about parsing
    // JSON.
    let request = r#"{
        "smiles": "P",
        "recording": {
            "canonical": {"P": "P", "A": "A"},
            "retro": {
                "template_relevance|reaxys|100|0.995": [
                    {"outcome": "A", "model_score": 0.3, "normalized_model_score": 0.3,
                     "template_necessary_reagent": null}
                ]
            },
            "plausibility": {"A>>P": 0.9810285568237305},
            "scscore": {"A": 1.4618436220724287},
            "price": {"A": {"ppg": 1.5, "source": ""}},
            "rms_molwt": {"A": 104.5},
            "num_rings": {"A": 1},
            "shape": {}
        }
    }"#;
    let Answer::Expanded { expansion, .. } = answer(request).unwrap() else {
        panic!("not expanded");
    };
    let outcome = &expansion.outcomes[0];
    // Compared as text, for the same reason: what has to round-trip is the
    // spelling the next reader will parse.
    assert_eq!(format!("{:?}", outcome.plausibility), "0.9810285568237305");
    assert_eq!(format!("{:?}", outcome.scscore), "1.4618436220724287");
}

#[test]
fn a_hole_in_the_recording_is_not_an_answer() {
    // The pricer was never recorded for B. Upstream's client would answer 0.0
    // for a connection error exactly as for a miss, so a port that took the
    // neutral value here would call the precursor unpurchasable and report a
    // non-terminal node -- a difference in the tree's *shape*, computed from
    // an input that never said anything.
    let request = serde_json::json!({
        "smiles": "P",
        "recording": {
            "canonical": {"P": "P", "A.B": "A.B"},
            "retro": {
                "template_relevance|reaxys|100|0.995": [
                    {"outcome": "A.B", "model_score": 0.9, "normalized_model_score": 0.6,
                     "template_necessary_reagent": null}
                ]
            },
            "plausibility": {"A.B>>P": 0.9},
            "scscore": {"A.B": 2.0},
            "price": {"A": {"ppg": 1.0, "source": "MC"}},
            "rms_molwt": {"A.B": 50.0},
            "num_rings": {"A.B": 1}
        }
    });
    let Answer::Incomplete { missing, .. } = answer(&request.to_string()).unwrap() else {
        panic!("a missing price was treated as a price");
    };
    // The shape too: an unpriced fragment is the one case upstream measures.
    assert_eq!(missing, vec![r#"price("B")"#, r#"shape("B")"#]);
}

#[test]
fn a_recorded_null_is_a_real_answer() {
    // Three legitimate nulls, none of which is a hole: RDKit could not read
    // the precursor, so upstream drops it; the backend did not answer, so
    // upstream narrows rather than fails; and the resulting expansion is
    // empty without anything having gone wrong with the recording.
    let request = serde_json::json!({
        "smiles": "P",
        "recording": {
            "canonical": {"P": "P", "A.B": null},
            "retro": {
                "template_relevance|reaxys|100|0.995": [
                    {"outcome": "A.B", "model_score": 0.9, "normalized_model_score": 0.6,
                     "template_necessary_reagent": null}
                ]
            }
        }
    });
    let Answer::Expanded { expansion, .. } = answer(&request.to_string()).unwrap() else {
        panic!("a recorded null was read as a hole");
    };
    assert_eq!(expansion.dropped.unreadable, 1);
    assert!(expansion.outcomes.is_empty() && expansion.proposed == 1);

    let down = serde_json::json!({
        "smiles": "P",
        "recording": {"canonical": {"P": "P"},
                      "retro": {"template_relevance|reaxys|100|0.995": null}}
    });
    let Answer::Expanded { expansion, .. } = answer(&down.to_string()).unwrap() else {
        panic!("a backend that did not answer was read as a hole");
    };
    assert_eq!(expansion.proposed, 0);
}

#[test]
fn a_filter_outage_replays_as_an_outage() {
    // `filter_answered: []` is what the batch call returns when it is down,
    // and it is the one thing the per-reaction map cannot express. Upstream
    // substitutes 0.5 for every reaction, which is below the default
    // threshold, so every precursor is dropped and the node looks like a dead
    // end it is not.
    let request = serde_json::json!({
        "smiles": "P",
        "recording": {
            "canonical": {"P": "P", "A.B": "A.B"},
            "retro": {
                "template_relevance|reaxys|100|0.995": [
                    {"outcome": "A.B", "model_score": 0.9, "normalized_model_score": 0.6,
                     "template_necessary_reagent": null}
                ]
            },
            "filter_answered": []
        }
    });
    let Answer::Expanded { expansion, .. } = answer(&request.to_string()).unwrap() else {
        panic!("an outage was read as a hole in the recording");
    };
    assert!(expansion.filter_was_substituted);
    assert!(expansion.died_of_a_filter_outage());
    assert_eq!(expansion.dropped.below_threshold, 1);
}

#[test]
fn a_filter_that_answers_short_is_refused_through_the_recording_too() {
    // The deliberate divergence, reachable from a recording: upstream's
    // `zip` would drop the tail of the precursors as though judged
    // implausible. See docs/equivalence/expand_one.md.
    let request = serde_json::json!({
        "smiles": "P",
        "recording": {
            "canonical": {"P": "P", "A.B": "A.B", "C.D": "C.D"},
            "retro": {
                "template_relevance|reaxys|100|0.995": [
                    {"outcome": "A.B", "model_score": 0.9, "normalized_model_score": 0.6,
                     "template_necessary_reagent": null},
                    {"outcome": "C.D", "model_score": 0.5, "normalized_model_score": 0.3,
                     "template_necessary_reagent": null}
                ]
            },
            "filter_answered": [0.9]
        }
    });
    let Answer::Refused { why, .. } = answer(&request.to_string()).unwrap() else {
        panic!("a short filter answer was not refused");
    };
    assert!(why.contains("fast_filter was asked about 2 and answered 1"), "{why}");
}

#[test]
fn the_retro_key_is_the_whole_option() {
    // Two options differing only in `max_cum_prob` are two questions, and
    // upstream asks them separately. A key that dropped the numbers would
    // make one recording answer both.
    let a = BackendOption::default();
    let b = BackendOption {
        max_cum_prob: 0.9,
        ..BackendOption::default()
    };
    assert_ne!(recorded::retro_key(&a), recorded::retro_key(&b));
    assert_eq!(recorded::retro_key(&a), "template_relevance|reaxys|100|0.995");
}

#[test]
fn omitting_the_options_means_upstreams_defaults_not_rusts() {
    // `#[serde(default)]` on the container uses `Options::default()`, so a
    // request that says nothing about the filter gets it *on* at 0.75. Field
    // defaults would have given `false` and `0.0`: the filter silently off
    // and every precursor kept, which would look like agreement on a corpus
    // where nothing was ever filtered.
    let request: Request = serde_json::from_str(r#"{"smiles": "P"}"#).unwrap();
    assert!(request.options.use_fast_filter);
    assert_eq!(request.options.filter_threshold, DEFAULT_FILTER_THRESHOLD);
    assert_eq!(request.options.rerank, Rerank::RelevanceHeuristic);
    assert_eq!(request.options.backends, vec![BackendOption::default()]);
}
