//! Template relevance: rank retro templates for a product and apply them.
//!
//! A rewrite of `TemplRelHandler.inference` from upstream's
//! `retro/template_relevance/templ_rel_handler.py`. The network itself runs
//! elsewhere (ONNX); this crate takes its logits and does everything after.
//! Chemistry is reached through a callback, so the same code runs natively in
//! tests and in a browser against the WASM chemistry module.
//!
//! Where upstream's behaviour is surprising it is reproduced, not fixed, and
//! marked `UPSTREAM QUIRK`. Equivalence with upstream is the contract.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Number, Value};
use std::collections::HashMap;

#[cfg(target_arch = "wasm32")]
mod wasm;

/// Request options, with upstream's defaults (`TemplRelHandler.preprocess`).
#[derive(Debug, Clone, Deserialize)]
#[serde(default)]
pub struct Options {
    pub max_num_templates: usize,
    pub max_cum_prob: f64,
    pub attribute_filter: Vec<AttributeFilter>,
}

impl Default for Options {
    fn default() -> Self {
        Options { max_num_templates: 1000, max_cum_prob: 0.999, attribute_filter: Vec::new() }
    }
}

/// One clause of an attribute filter: `<name> <logic> <value>`.
#[derive(Debug, Clone, Deserialize)]
pub struct AttributeFilter {
    pub name: String,
    pub logic: String,
    pub value: f64,
}

/// The result for one product, in upstream's response shape.
#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Prediction {
    pub templates: Vec<Value>,
    pub reactants: Vec<String>,
    pub scores: Vec<f64>,
}

#[derive(Debug)]
pub enum Error {
    BadTemplates(String),
    LogitCount { got: usize, want: usize },
    BadFilter(String),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::BadTemplates(m) => write!(f, "bad templates file: {m}"),
            Error::LogitCount { got, want } => write!(f, "got {got} logits for {want} templates"),
            Error::BadFilter(m) => write!(f, "bad attribute filter: {m}"),
        }
    }
}

impl std::error::Error for Error {}

struct Template {
    /// Everything upstream returns for a template: the record minus
    /// "references" and "rxn".
    public: Map<String, Value>,
    reaction_smarts: String,
    /// The pseudo-molecule form upstream applies ("IMPORTANT MAGIC from v1").
    reaction_smarts_one: String,
    id: Value,
    count: Value,
    intra_only: bool,
    dimer_only: bool,
}

/// A template set: the rows of a model's `templates.jsonl`, in index order.
///
/// A row is kept as its text and read into a `Template` when it is applied.
/// A question applies at most `max_num_templates` of them, and a set of
/// 219,536 held read was 735 MB where its text is 94 MB.
pub struct TemplateSet {
    rows: Vec<Box<str>>,
    /// Attribute name -> value per template (NaN where a template lacks it).
    attributes: HashMap<String, Vec<f64>>,
}

impl TemplateSet {
    /// Read one row. `Err` says what is wrong with it.
    fn read(line: &str) -> Result<(Template, Map<String, Value>), String> {
        let mut record: Map<String, Value> = serde_json::from_str(line).map_err(|e| e.to_string())?;
        record.remove("references");
        record.remove("rxn");
        let reaction_smarts = record
            .get("reaction_smarts")
            .and_then(Value::as_str)
            .ok_or_else(|| "no reaction_smarts".to_string())?
            .to_string();
        let flag = |key: &str| record.get(key).map(truthy).unwrap_or(false);
        let attributes = match record.get("attributes") {
            Some(Value::Object(attributes)) => attributes.clone(),
            _ => Map::new(),
        };
        let template = Template {
            reaction_smarts_one: format!("({})", reaction_smarts.replace(">>", ")>>(")),
            reaction_smarts,
            id: record.get("_id").cloned().unwrap_or(Value::Null),
            count: record.get("count").cloned().unwrap_or(Value::Null),
            intra_only: flag("intra_only"),
            dimer_only: flag("dimer_only"),
            public: record,
        };
        Ok((template, attributes))
    }

    /// Row `index`, read. Every row was read once in `from_jsonl`, so it reads.
    fn template(&self, index: usize) -> Template {
        Self::read(&self.rows[index]).expect("a row that was read when the set was made").0
    }

    pub fn from_jsonl(jsonl: &str) -> Result<Self, Error> {
        let mut rows: Vec<Box<str>> = Vec::new();
        let mut attributes: HashMap<String, Vec<f64>> = HashMap::new();
        let lines: Vec<(usize, &str)> = jsonl
            .lines()
            .enumerate()
            .map(|(line_no, line)| (line_no, line.trim()))
            .filter(|(_, line)| !line.is_empty())
            .collect();
        for (i, (line_no, line)) in lines.iter().enumerate() {
            // Read now to refuse a bad file at the door and to take the
            // attributes, which a filter asks of every row; then let go.
            let (_, row) = Self::read(line)
                .map_err(|m| Error::BadTemplates(format!("line {}: {m}", line_no + 1)))?;
            for (name, value) in &row {
                attributes.entry(name.clone()).or_insert_with(|| vec![f64::NAN; lines.len()])[i] =
                    value.as_f64().unwrap_or(f64::NAN);
            }
            rows.push((*line).into());
        }
        Ok(TemplateSet { rows, attributes })
    }

    pub fn len(&self) -> usize {
        self.rows.len()
    }

    pub fn is_empty(&self) -> bool {
        self.rows.is_empty()
    }

    pub fn reaction_smarts(&self, index: usize) -> Option<String> {
        (index < self.rows.len()).then(|| self.template(index).reaction_smarts)
    }

    /// Which templates pass the filter, or None when no clause applies.
    /// Upstream ignores clauses naming an attribute the set does not have.
    fn filter_mask(&self, filters: &[AttributeFilter]) -> Result<Option<Vec<bool>>, Error> {
        let known: Vec<&AttributeFilter> =
            filters.iter().filter(|f| self.attributes.contains_key(&f.name)).collect();
        if known.is_empty() {
            return Ok(None);
        }
        let mut mask = vec![true; self.rows.len()];
        for filter in known {
            let compare: fn(f64, f64) -> bool = match filter.logic.as_str() {
                ">" => |a, b| a > b,
                ">=" => |a, b| a >= b,
                "<" => |a, b| a < b,
                "<=" => |a, b| a <= b,
                "==" => |a, b| a == b,
                "!=" => |a, b| a != b,
                other => return Err(Error::BadFilter(format!("unsupported logic {other:?}"))),
            };
            for (keep, value) in mask.iter_mut().zip(&self.attributes[&filter.name]) {
                *keep = *keep && compare(*value, filter.value);
            }
        }
        Ok(Some(mask))
    }

    /// The templates worth applying, best first, as (index, score).
    ///
    /// Softmax, sort, attribute filter, then truncation by count and by
    /// cumulative probability, all in f32 as upstream's NumPy does.
    pub fn rank(&self, logits: &[f32], options: &Options) -> Result<Vec<(usize, f32)>, Error> {
        if logits.len() != self.rows.len() {
            return Err(Error::LogitCount { got: logits.len(), want: self.rows.len() });
        }
        let scores = softmax(logits);
        let mut order: Vec<usize> = (0..scores.len()).collect();
        // Stable, so ties keep index order. NumPy's argsort makes no promise
        // about ties, so comparisons with upstream must allow for that.
        order.sort_by(|&a, &b| scores[b].total_cmp(&scores[a]));

        if let Some(mask) = self.filter_mask(&options.attribute_filter)? {
            order.retain(|&i| mask[i]);
        }
        if options.max_num_templates > 0 {
            order.truncate(options.max_num_templates);
        }
        if options.max_cum_prob != 0.0 {
            let mut cumulative = 0f32;
            for (position, &index) in order.iter().enumerate() {
                cumulative += scores[index];
                // np.cumsum over float32 compared against a Python float.
                if f64::from(cumulative) >= options.max_cum_prob {
                    // Keep the prediction that crosses the threshold.
                    order.truncate(position + 1);
                    break;
                }
            }
        }
        Ok(order.into_iter().map(|i| (i, scores[i])).collect())
    }

    /// Rank templates from `logits` and apply them to `smiles`.
    ///
    /// `smiles` must already be canonical (upstream canonicalises in
    /// `preprocess`). `run(reaction_smarts, product_smiles)` applies one
    /// template as `rdchiralRun(rxn, prod, return_mapped=False)` does and
    /// returns the precursor SMILES; an `Err` skips the template, as
    /// upstream's bare `except` does.
    pub fn predict<F>(
        &self,
        smiles: &str,
        logits: &[f32],
        options: &Options,
        mut run: F,
    ) -> Result<Prediction, Error>
    where
        F: FnMut(&str, &str) -> Result<Vec<String>, String>,
    {
        let ranked = self.rank(logits, options)?;

        // UPSTREAM QUIRK: upstream builds one dict per applied template and
        // appends that same object once per new precursor, so every precursor
        // of a template shares its "tforms" and "num_examples", and each new
        // precursor resets them. `applied` holds those shared objects and
        // `owners` says which one each result row points at.
        let mut applied: Vec<Map<String, Value>> = Vec::new();
        let mut owners: Vec<usize> = Vec::new();
        let mut reactants_out: Vec<String> = Vec::new();
        let mut scores_out: Vec<f64> = Vec::new();
        let mut row_of: HashMap<String, usize> = HashMap::new();

        for (rank, (index, score)) in ranked.into_iter().enumerate() {
            let template = self.template(index);
            let outcomes = match run(&template.reaction_smarts_one, smiles) {
                Ok(outcomes) if !outcomes.is_empty() => outcomes,
                _ => continue,
            };

            let mut shared = template.public.clone();
            shared.insert("template_score".into(), float(f64::from(score)));
            shared.insert("template_rank".into(), Value::from(rank + 1));
            applied.push(shared);
            let this = applied.len() - 1;

            for reactant in outcomes {
                let mut parts: Vec<&str> = reactant.split('.').collect();
                if template.intra_only && parts.len() > 1 {
                    continue; // disallowed intermolecular reaction
                }
                if template.dimer_only && !(parts.len() == 2 && parts[0] == parts[1]) {
                    continue; // not a dimer
                }
                if parts.contains(&smiles) {
                    continue; // no transformation happened
                }
                parts.sort_unstable();
                let joined = parts.join(".");

                if let Some(&row) = row_of.get(&joined) {
                    // Already produced by a better-ranked template (or this one).
                    let earlier = &mut applied[owners[row]];
                    if let Some(Value::Array(tforms)) = earlier.get_mut("tforms") {
                        if !tforms.contains(&template.id) {
                            tforms.push(template.id.clone());
                        }
                    }
                    let total = add(earlier.get("num_examples"), &template.count);
                    earlier.insert("num_examples".into(), total);
                } else {
                    let shared = &mut applied[this];
                    shared.insert("tforms".into(), Value::Array(vec![template.id.clone()]));
                    shared.insert("num_examples".into(), template.count.clone());
                    row_of.insert(joined, owners.len());
                    owners.push(this);
                    reactants_out.push(reactant);
                    scores_out.push(f64::from(score));
                }
            }
        }

        Ok(Prediction {
            templates: owners.iter().map(|&o| Value::Object(applied[o].clone())).collect(),
            reactants: reactants_out,
            scores: scores_out,
        })
    }
}

/// Softmax in f32, shifted by the maximum as PyTorch's is.
pub fn softmax(logits: &[f32]) -> Vec<f32> {
    let max = logits.iter().copied().fold(f32::NEG_INFINITY, f32::max);
    let exps: Vec<f32> = logits.iter().map(|&x| (x - max).exp()).collect();
    let sum: f32 = exps.iter().sum();
    exps.into_iter().map(|e| e / sum).collect()
}

fn truthy(value: &Value) -> bool {
    match value {
        Value::Bool(b) => *b,
        Value::Null => false,
        Value::Number(n) => n.as_f64().map(|x| x != 0.0).unwrap_or(false),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

fn float(x: f64) -> Value {
    Number::from_f64(x).map(Value::Number).unwrap_or(Value::Null)
}

/// Python's `a += b` for the template counts, which are ints in practice.
fn add(a: Option<&Value>, b: &Value) -> Value {
    let a = a.unwrap_or(&Value::Null);
    match (a.as_i64(), b.as_i64()) {
        (Some(x), Some(y)) => Value::from(x + y),
        _ => float(a.as_f64().unwrap_or(0.0) + b.as_f64().unwrap_or(0.0)),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const TEMPLATES: &str = r#"
{"index":0,"reaction_smarts":"A>>B","intra_only":false,"dimer_only":false,"count":5,"references":[1,2],"attributes":{"ring_delta":1.0},"_id":"t0"}
{"index":1,"reaction_smarts":"C>>D","intra_only":true,"dimer_only":false,"count":3,"attributes":{"ring_delta":0.0},"_id":"t1"}
{"index":2,"reaction_smarts":"E>>F","intra_only":false,"dimer_only":true,"count":2,"attributes":{},"_id":"t2"}
{"index":3,"reaction_smarts":"G>>H","intra_only":false,"dimer_only":false,"count":7,"attributes":{"ring_delta":0.0},"_id":"t3"}
"#;

    fn set() -> TemplateSet {
        TemplateSet::from_jsonl(TEMPLATES).unwrap()
    }

    fn all() -> Options {
        Options { max_cum_prob: 0.0, ..Options::default() }
    }

    #[test]
    fn softmax_sums_to_one_and_orders() {
        let s = softmax(&[1.0, 3.0, 2.0]);
        assert!((s.iter().sum::<f32>() - 1.0).abs() < 1e-6);
        assert!(s[1] > s[2] && s[2] > s[0]);
    }

    #[test]
    fn pseudo_molecule_smarts() {
        let seen = std::cell::RefCell::new(Vec::new());
        set()
            .predict("P", &[4.0, 3.0, 2.0, 1.0], &all(), |smarts, _| {
                seen.borrow_mut().push(smarts.to_string());
                Ok(vec![])
            })
            .unwrap();
        assert_eq!(seen.borrow()[0], "(A)>>(B)");
    }

    #[test]
    fn cumulative_probability_keeps_the_crossing_template() {
        let options = Options { max_cum_prob: 0.5, ..Options::default() };
        // softmax of [10, 0, 0, 0] puts nearly all mass on template 0.
        let ranked = set().rank(&[10.0, 0.0, 0.0, 0.0], &options).unwrap();
        assert_eq!(ranked.len(), 1);
        assert_eq!(ranked[0].0, 0);
        // Flat logits: 0.25 each, so the second one crosses 0.5.
        let ranked = set().rank(&[0.0; 4], &options).unwrap();
        assert_eq!(ranked.iter().map(|r| r.0).collect::<Vec<_>>(), vec![0, 1]);
    }

    #[test]
    fn max_num_templates_truncates() {
        let options = Options { max_num_templates: 2, max_cum_prob: 0.0, ..Options::default() };
        let ranked = set().rank(&[1.0, 4.0, 3.0, 2.0], &options).unwrap();
        assert_eq!(ranked.iter().map(|r| r.0).collect::<Vec<_>>(), vec![1, 2]);
    }

    #[test]
    fn attribute_filter_drops_missing_and_failing() {
        let filter = |name: &str| Options {
            max_cum_prob: 0.0,
            attribute_filter: vec![AttributeFilter {
                name: name.into(),
                logic: "==".into(),
                value: 0.0,
            }],
            ..Options::default()
        };
        let ranked = set().rank(&[4.0, 3.0, 2.0, 1.0], &filter("ring_delta")).unwrap();
        // Template 2 has no ring_delta (NaN); template 0 has 1.0.
        assert_eq!(ranked.iter().map(|r| r.0).collect::<Vec<_>>(), vec![1, 3]);
        // Unknown attribute names are ignored, as upstream does.
        let ranked = set().rank(&[4.0, 3.0, 2.0, 1.0], &filter("nope")).unwrap();
        assert_eq!(ranked.len(), 4);
    }

    #[test]
    fn intra_dimer_and_identity_rules() {
        let prediction = set()
            .predict("P", &[4.0, 3.0, 2.0, 1.0], &all(), |smarts, _| {
                Ok(match smarts {
                    "(A)>>(B)" => vec!["X.P".into(), "X.Y".into()], // first is a no-op
                    "(C)>>(D)" => vec!["M.N".into(), "Q".into()],   // intra only
                    "(E)>>(F)" => vec!["Z.Z".into(), "Z.W".into(), "Z".into()], // dimer only
                    _ => vec![],
                })
            })
            .unwrap();
        assert_eq!(prediction.reactants, vec!["X.Y", "Q", "Z.Z"]);
        let ranks: Vec<_> =
            prediction.templates.iter().map(|t| t["template_rank"].as_u64().unwrap()).collect();
        assert_eq!(ranks, vec![1, 2, 3]);
        assert!(prediction.templates[0].get("references").is_none());
    }

    #[test]
    fn duplicate_precursors_merge_into_the_first() {
        let prediction = set()
            .predict("P", &[4.0, 3.0, 2.0, 1.0], &all(), |smarts, _| {
                Ok(match smarts {
                    "(A)>>(B)" => vec!["X.Y".into()],
                    "(G)>>(H)" => vec!["Y.X".into()], // same precursors, other order
                    _ => vec![],
                })
            })
            .unwrap();
        assert_eq!(prediction.reactants, vec!["X.Y"]);
        assert_eq!(prediction.templates[0]["tforms"], serde_json::json!(["t0", "t3"]));
        assert_eq!(prediction.templates[0]["num_examples"], serde_json::json!(12));
        assert_eq!(prediction.templates[0]["template_rank"], serde_json::json!(1));
    }

    #[test]
    fn precursors_of_one_template_share_metadata_as_upstream_does() {
        // Template 0 gives two precursors; template 3 then repeats the first.
        // Upstream's shared dict means both rows show the merged tforms, and
        // num_examples is the reset value (5) plus template 3's count (7).
        let prediction = set()
            .predict("P", &[4.0, 3.0, 2.0, 1.0], &all(), |smarts, _| {
                Ok(match smarts {
                    "(A)>>(B)" => vec!["X.Y".into(), "V.W".into()],
                    "(G)>>(H)" => vec!["X.Y".into()],
                    _ => vec![],
                })
            })
            .unwrap();
        assert_eq!(prediction.reactants, vec!["X.Y", "V.W"]);
        for row in &prediction.templates {
            assert_eq!(row["tforms"], serde_json::json!(["t0", "t3"]));
            assert_eq!(row["num_examples"], serde_json::json!(12));
        }
    }

    #[test]
    fn failing_templates_are_skipped() {
        let prediction = set()
            .predict("P", &[4.0, 3.0, 2.0, 1.0], &all(), |smarts, _| match smarts {
                "(A)>>(B)" => Err("rdchiral blew up".into()),
                "(G)>>(H)" => Ok(vec!["K".into()]),
                _ => Ok(vec![]),
            })
            .unwrap();
        assert_eq!(prediction.reactants, vec!["K"]);
        assert_eq!(prediction.templates[0]["template_rank"], serde_json::json!(4));
    }

    #[test]
    fn wrong_logit_count_is_an_error() {
        assert!(matches!(
            set().predict("P", &[1.0], &all(), |_, _| Ok(vec![])),
            Err(Error::LogitCount { got: 1, want: 4 })
        ));
    }
}
