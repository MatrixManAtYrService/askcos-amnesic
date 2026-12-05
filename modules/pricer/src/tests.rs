//! The rules, over rows written by hand — including rows a real catalogue is
//! not allowed to contain, because the point of several of them is that
//! upstream would accept something this file refuses to write.

use crate::{buyable, lookup, priced, Answer, Catalogue, Row, MISSING};

fn row(smiles: &str, ppg: f64, source: &str) -> Row {
    Row {
        smiles: smiles.to_string(),
        ppg,
        source: Some(source.to_string()),
    }
}

/// A catalogue of rows held in a list, filtered the way a query would.
struct Listed(Vec<Row>);

impl Catalogue for Listed {
    fn matching(&self, smiles: &str, sources: Option<&[String]>) -> Vec<Row> {
        self.0
            .iter()
            .filter(|r| r.smiles == smiles)
            .filter(|r| match (sources, &r.source) {
                (None, _) => true,
                (Some(wanted), Some(source)) => wanted.contains(source),
                (Some(_), None) => false,
            })
            .cloned()
            .collect()
    }
}

#[test]
fn a_molecule_nobody_sells_is_not_purchasable() {
    let answer = priced("CCO", &[]);
    assert_eq!(answer.ppg, MISSING);
    assert!(!answer.buyable);
    assert_eq!(answer.source, None);
    assert_eq!(answer.rows, 0);
    assert!(!answer.unreadable);
}

#[test]
fn the_lowest_price_wins() {
    let rows = [
        row("CCO", 94.0, "LN"),
        row("CCO", 15.0, "SA"),
        row("CCO", 100.0, "EM"),
    ];
    let answer = priced("CCO", &rows);
    assert_eq!(answer.ppg, 15.0);
    assert_eq!(answer.source.as_deref(), Some("SA"));
    assert_eq!(answer.rows, 3);
    assert!(!answer.tie);
}

#[test]
fn a_tie_keeps_the_first_row_and_says_so() {
    // Upstream's `min` keeps the first of the equal minima, so the answer is
    // the storage order's. Reported as a tie so the comparison can exclude
    // `source` for this molecule on every arm alike.
    let rows = [row("CCO", 15.0, "SA"), row("CCO", 15.0, "MC")];
    let answer = priced("CCO", &rows);
    assert_eq!(answer.ppg, 15.0);
    assert_eq!(answer.source.as_deref(), Some("SA"));
    assert!(answer.tie);

    let reversed = [row("CCO", 15.0, "MC"), row("CCO", 15.0, "SA")];
    let other = priced("CCO", &reversed);
    assert_eq!(other.source.as_deref(), Some("MC"));
    assert_eq!(
        other.ppg, answer.ppg,
        "the price does not depend on the order"
    );
}

#[test]
fn a_tie_above_the_minimum_is_not_a_tie() {
    let rows = [
        row("CCO", 1.0, "SA"),
        row("CCO", 15.0, "MC"),
        row("CCO", 15.0, "EM"),
    ];
    let answer = priced("CCO", &rows);
    assert!(!answer.tie, "the rows that tie are not the cheapest ones");
    assert_eq!(answer.source.as_deref(), Some("SA"));
}

#[test]
fn a_row_with_no_source_is_a_miss_and_is_marked_unreadable() {
    // `PricerResponse` requires `source: str`, so upstream's client raises
    // inside its own `try` and answers `0.0, None` -- the same answer as a
    // molecule nobody sells. The flag changes what an arm can *say*, never
    // what it answers.
    let rows = [Row {
        smiles: "CCO".to_string(),
        ppg: 15.0,
        source: None,
    }];
    let answer = priced("CCO", &rows);
    assert_eq!(answer.ppg, MISSING);
    assert!(!answer.buyable);
    assert_eq!(answer.source, None);
    assert_eq!(answer.rows, 1);
    assert!(answer.unreadable);
}

#[test]
fn an_unreadable_cheapest_row_hides_a_readable_dearer_one() {
    // Upstream takes the minimum first and validates second, so a row with no
    // source does not get skipped over -- it wins, fails validation, and the
    // molecule comes back unpurchasable even though another vendor sells it.
    let rows = [
        Row {
            smiles: "CCO".to_string(),
            ppg: 1.0,
            source: None,
        },
        row("CCO", 15.0, "SA"),
    ];
    let answer = priced("CCO", &rows);
    assert_eq!(answer.ppg, MISSING);
    assert!(answer.unreadable);
}

#[test]
fn the_empty_molecule_is_sold_like_any_other() {
    // Three rows of upstream's catalogue have `smiles: ""`, priced 100, 15 and
    // 94. `canonicalize("")` is `""` and the lookup's `or smiles` fallback
    // keeps it, so upstream sells the empty molecule for 15. Nothing here
    // treats the empty string as absent.
    let rows = [
        row("", 100.0, "EM"),
        row("", 15.0, "SA"),
        row("", 94.0, "LN"),
    ];
    let answer = priced("", &rows);
    assert_eq!(answer.ppg, 15.0);
    assert!(answer.buyable);
}

#[test]
fn buyable_is_truthiness_and_not_a_sign_test() {
    assert!(!buyable(0.0));
    assert!(buyable(0.01));
    // `bool(ppg)`, so a negative price is terminal. No catalogue row is priced
    // at or below zero -- measured over all 739,719 -- and `max_ppg` would
    // disagree with this, which is the whole reason it is written down.
    assert!(buyable(-1.0));
}

#[test]
fn a_negative_price_still_wins_the_minimum() {
    let rows = [row("CCO", 15.0, "SA"), row("CCO", -1.0, "MC")];
    let answer = priced("CCO", &rows);
    assert_eq!(answer.ppg, -1.0);
    assert!(answer.buyable, "upstream's bool() makes this terminal");
}

#[test]
fn a_nan_price_keeps_the_first_row_as_pythons_min_does() {
    // Every comparison against NaN is false, so Python's `min` never replaces
    // its current best with one and never replaces one with anything else.
    // The fold mirrors that instead of imposing a total order on f64.
    let first = [row("CCO", f64::NAN, "SA"), row("CCO", 15.0, "MC")];
    assert!(priced("CCO", &first).ppg.is_nan());

    let second = [row("CCO", 15.0, "MC"), row("CCO", f64::NAN, "SA")];
    assert_eq!(priced("CCO", &second).ppg, 15.0);
}

#[test]
fn the_lookup_matches_the_string_exactly() {
    let catalogue = Listed(vec![row("CCO", 15.0, "SA")]);
    assert!(lookup(&catalogue, "CCO", None).buyable);
    // No canonicalisation: the pricer is called with `canonicalize=False` and
    // matches what it is given. A spelling our RDKit renders differently is a
    // miss, which is a non-terminal node.
    assert!(!lookup(&catalogue, "OCC", None).buyable);
    assert!(!lookup(&catalogue, "cco", None).buyable);
}

#[test]
fn a_source_filter_narrows_the_answer() {
    let catalogue = Listed(vec![row("CCO", 1.0, "MC"), row("CCO", 15.0, "SA")]);
    let only_sa = ["SA".to_string()];
    let answer = lookup(&catalogue, "CCO", Some(&only_sa));
    assert_eq!(answer.ppg, 15.0);
    assert_eq!(answer.rows, 1);
}

#[test]
fn an_empty_source_filter_sells_nothing_without_asking() {
    // `if source == []` short-circuits upstream before Mongo is touched, so
    // the catalogue is never queried. Checked by handing over a catalogue that
    // panics when asked.
    struct Refuses;
    impl Catalogue for Refuses {
        fn matching(&self, _smiles: &str, _sources: Option<&[String]>) -> Vec<Row> {
            panic!("the catalogue must not be asked when the source list is empty");
        }
    }
    let empty: [String; 0] = [];
    let answer = lookup(&Refuses, "CCO", Some(&empty));
    assert_eq!(answer.ppg, MISSING);
    assert!(!answer.buyable);
    assert_eq!(answer.rows, 0);
}

#[test]
fn no_filter_means_every_source() {
    let catalogue = Listed(vec![row("CCO", 1.0, "MC"), row("CCO", 15.0, "SA")]);
    assert_eq!(lookup(&catalogue, "CCO", None).ppg, 1.0);
}

#[test]
fn a_filtered_out_molecule_is_a_plain_miss() {
    let catalogue = Listed(vec![row("CCO", 1.0, "MC")]);
    let only_sa = ["SA".to_string()];
    let answer = lookup(&catalogue, "CCO", Some(&only_sa));
    assert_eq!(answer, Answer::missing("CCO", 0, false, false));
}

#[test]
fn an_answer_round_trips_through_json() {
    // The answer is a recording: it gets written out, compared, and read back
    // by the comparison, so the field names are part of the interface.
    let answer = priced("CCO", &[row("CCO", 15.0, "SA")]);
    let text = serde_json::to_string(&answer).expect("serialises");
    let back: Answer = serde_json::from_str(&text).expect("deserialises");
    assert_eq!(answer, back);
    assert!(text.contains("\"buyable\":true"), "{text}");
}
