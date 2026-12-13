//! Rewrite of what upstream ASKCOS's `atom_map/rxnmapper` does around its
//! network.
//!
//! Upstream's service is forty lines over IBM's `rxnmapper==0.3.0`:
//! `RXNMapper().get_attention_guided_atom_maps(smiles)`. That call is four
//! things in a row, and this crate is the middle two:
//!
//! 1. *chemistry*: each compound canonicalised with its atom maps removed,
//!    each side sorted (`smiles_utils.process_reaction`). Not here:
//!    `nix/chem/mapper.cpp`, which is RDKit.
//! 2. **the tokenizer** (`tokenization_smiles.SmilesTokenizer`): `[CLS]`,
//!    the matches of one regular expression, `[SEP]`, each looked up in a
//!    591-line vocabulary. [`tokenize`] and [`Mapper::encode`].
//! 3. *the network*: an ALBERT, of which one attention head of one layer is
//!    read. Not here: an ONNX graph (`nix/weights/convert_rxnmapper.py`).
//! 4. **the mapping** (`attention.AttentionScorer`): product atoms are given
//!    reactant atoms one at a time, most confident first, from that head's
//!    attention between atoms of the same element; each choice multiplies
//!    the attention between the two atoms' neighbours by 90 and takes both
//!    atoms out. [`Mapper::map`].
//!
//! and then chemistry again, to write the mapped reaction.
//!
//! What is kept as upstream has it, because the answer depends on it:
//!
//! - **The sum of the two directions is taken at float32** and everything
//!   after at float64, as numpy does with a float32 attention and a float64
//!   mask.
//! - **A row is summed as numpy sums it** ([`pairwise_sum`]): in eight
//!   running sums, and in halves past 128 entries. A row whose every other
//!   entry is negligible normalises to exactly 1.0 or does not, and a tie
//!   at 1.0 goes to the first atom.
//! - **A tie goes to the first**, product atom and then reactant atom, as
//!   `argmax` does.
//! - **Mapping stops at the first confidence within 1e-8 of zero**
//!   (`np.isclose`), leaving the remaining product atoms at -1.
//! - **A character the pattern does not match is dropped** from the
//!   network's input, as `findall` drops it, and a token outside the
//!   vocabulary is `[UNK]`.
//!
//! `transformers`' own tokenizer would lower-case the reaction first if the
//! tokenizer said to. It does not: `BertTokenizer.do_lower_case` reads the
//! basic tokenizer's attribute, `SmilesTokenizer` replaces the basic
//! tokenizer with one that has none, and `hasattr` is then false
//! (transformers 4.46.3, which is what upstream's pin resolves to).

use serde::{Deserialize, Serialize};
use std::collections::HashMap;

#[cfg(target_arch = "wasm32")]
mod wasm;

#[cfg(test)]
mod tests;

/// `[CLS]` and `[SEP]`: what `AttentionScorer` is told are not atoms.
const CLS: &str = "[CLS]";
const SEP: &str = "[SEP]";
/// `np.isclose(confidence, 0.0)`: its default absolute tolerance.
const CLOSE_TO_ZERO: f64 = 1e-8;

/// The part of `meta.json` this crate reads.
#[derive(Deserialize)]
pub struct Meta {
    pub vocab: Vec<String>,
    pub unk: i64,
    pub cls: i64,
    pub sep: i64,
    pub attention_multiplier: f64,
    pub max_tokens: usize,
}

/// One compound as RDKit reads it unsanitised: each atom's atomic number in
/// the order its SMILES gives them, and each bond as two of those positions.
#[derive(Deserialize, Clone, Debug)]
pub struct Molecule {
    pub types: Vec<u32>,
    pub bonds: Vec<[usize; 2]>,
}

/// The compounds either side of `>>`, in the order the reaction names them.
#[derive(Deserialize, Clone, Debug)]
pub struct Graph {
    pub reactants: Vec<Molecule>,
    pub products: Vec<Molecule>,
}

/// `generate_attention_guided_pxr_atom_mapping`'s answer.
#[derive(Serialize, Debug, PartialEq)]
pub struct Mapping {
    /// For each product atom, the reactant atom it came from, or -1.
    pub vector: Vec<i64>,
    /// For each product atom, the normalised attention it was chosen at; 1
    /// where it was not chosen.
    pub confidences: Vec<f64>,
    /// Their product, which is the `confidence` upstream reports.
    pub confidence: f64,
    /// The least room any choice had: the chosen entry less the largest
    /// smaller entry at that step. Not upstream's; for a comparison to know
    /// a near-tie by. `None` when no choice had an alternative.
    pub margin: Option<f64>,
}

#[derive(Debug, PartialEq)]
pub enum Error {
    /// `meta.json` is not a vocabulary this can use.
    Meta(String),
    /// More tokens than the network has positions for. Upstream's model
    /// raises on the embedding lookup and the reaction is answered `None`.
    TooLong { tokens: usize, max: usize },
    /// No `>>` among the tokens.
    NoArrow,
    /// The attention is not tokens by tokens.
    Attention { tokens: usize, floats: usize },
    /// The tokens name another number of atoms than the molecules hold.
    /// Upstream indexes one by the other and raises.
    Atoms { side: &'static str, tokens: usize, graph: usize },
    /// A side with no atoms: upstream takes a maximum over nothing and
    /// raises.
    Empty(&'static str),
    /// A bond between atoms the molecule does not have.
    Bond { atom: usize, atoms: usize },
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Meta(why) => write!(f, "meta: {why}"),
            Error::TooLong { tokens, max } => write!(f, "{tokens} tokens, and the network has {max} positions"),
            Error::NoArrow => write!(f, "no >> among the tokens"),
            Error::Attention { tokens, floats } => {
                write!(f, "{floats} floats of attention for {tokens} tokens")
            }
            Error::Atoms { side, tokens, graph } => {
                write!(f, "the {side} have {tokens} atom tokens and {graph} atoms")
            }
            Error::Empty(side) => write!(f, "the {side} have no atoms"),
            Error::Bond { atom, atoms } => write!(f, "a bond to atom {atom} of {atoms}"),
        }
    }
}

impl std::error::Error for Error {}

/// `SMI_REGEX_PATTERN.findall(text)`:
///
/// ```text
/// (\[[^\]]+]|Br?|Cl?|N|O|S|P|F|I|b|c|n|o|s|p|\(|\)|\.|=|#|-|\+|\\|\/|:|~|@|\?|>>?|\*|\$|\%[0-9]{2}|[0-9])
/// ```
///
/// The alternatives in order at each position; where none matches, the
/// character is passed over.
pub fn tokenize(text: &str) -> Vec<String> {
    let chars: Vec<char> = text.chars().collect();
    let mut tokens = Vec::new();
    let mut at = 0;
    while at < chars.len() {
        let c = chars[at];
        let next = chars.get(at + 1).copied();
        let length = match c {
            '[' => {
                // `\[[^\]]+]`: at least one character that is not `]`, then `]`.
                match chars[at + 1..].iter().position(|&x| x == ']') {
                    Some(inside) if inside >= 1 => inside + 2,
                    _ => 0,
                }
            }
            'B' => 1 + usize::from(next == Some('r')),
            'C' => 1 + usize::from(next == Some('l')),
            'N' | 'O' | 'S' | 'P' | 'F' | 'I' | 'b' | 'c' | 'n' | 'o' | 's' | 'p' => 1,
            '(' | ')' | '.' | '=' | '#' | '-' | '+' | '\\' | '/' | ':' | '~' | '@' | '?' | '*' | '$' => 1,
            '>' => 1 + usize::from(next == Some('>')),
            '%' => {
                let digit = |i: usize| chars.get(at + i).is_some_and(|x| x.is_ascii_digit());
                if digit(1) && digit(2) {
                    3
                } else {
                    0
                }
            }
            '0'..='9' => 1,
            _ => 0,
        };
        if length == 0 {
            at += 1;
        } else {
            tokens.push(chars[at..at + length].iter().collect());
            at += length;
        }
    }
    tokens
}

/// `smiles_utils.is_atom`, with `[CLS]` and `[SEP]` the special tokens.
fn is_atom(token: &str) -> bool {
    if token == CLS || token == SEP {
        return false;
    }
    token.chars().next().is_some_and(|first| first.is_alphabetic() || first == '[')
}

/// numpy's sum of a contiguous row of doubles (`DOUBLE_pairwise_sum`).
pub fn pairwise_sum(a: &[f64]) -> f64 {
    let n = a.len();
    if n < 8 {
        let mut sum = 0.0;
        for &x in a {
            sum += x;
        }
        sum
    } else if n <= 128 {
        let mut r = [a[0], a[1], a[2], a[3], a[4], a[5], a[6], a[7]];
        let whole = n - n % 8;
        let mut i = 8;
        while i < whole {
            for (j, slot) in r.iter_mut().enumerate() {
                *slot += a[i + j];
            }
            i += 8;
        }
        let mut sum = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        for &x in &a[whole..] {
            sum += x;
        }
        sum
    } else {
        let mut half = n / 2;
        half -= half % 8;
        pairwise_sum(&a[..half]) + pairwise_sum(&a[half..])
    }
}

/// One side's atoms: every atom's element, and who each is bonded to, with
/// the molecules laid end to end as `scipy.linalg.block_diag` lays them.
struct Side {
    types: Vec<u32>,
    neighbours: Vec<Vec<usize>>,
}

fn side(molecules: &[Molecule]) -> Result<Side, Error> {
    let mut types = Vec::new();
    let mut neighbours: Vec<Vec<usize>> = Vec::new();
    for molecule in molecules {
        let first = types.len();
        let atoms = molecule.types.len();
        types.extend_from_slice(&molecule.types);
        neighbours.resize(first + atoms, Vec::new());
        for &[a, b] in &molecule.bonds {
            for atom in [a, b] {
                if atom >= atoms {
                    return Err(Error::Bond { atom, atoms });
                }
            }
            neighbours[first + a].push(first + b);
            neighbours[first + b].push(first + a);
        }
    }
    // A row of an adjacency matrix has each neighbour once.
    for list in &mut neighbours {
        list.sort_unstable();
        list.dedup();
    }
    Ok(Side { types, neighbours })
}

pub struct Mapper {
    ids: HashMap<String, i64>,
    meta: Meta,
}

impl Mapper {
    pub fn new(meta: Meta) -> Result<Self, Error> {
        let mut ids = HashMap::with_capacity(meta.vocab.len());
        for (index, token) in meta.vocab.iter().enumerate() {
            // `load_vocab`: a later line with the same text takes the id.
            ids.insert(token.clone(), index as i64);
        }
        for (name, id) in [(CLS, meta.cls), (SEP, meta.sep)] {
            if ids.get(name) != Some(&id) {
                return Err(Error::Meta(format!("{name} is not the vocabulary's line {id}")));
            }
        }
        if meta.unk < 0 || meta.unk as usize >= meta.vocab.len() {
            return Err(Error::Meta("[UNK] is not in the vocabulary".into()));
        }
        Ok(Mapper { ids, meta })
    }

    /// `tokenize_for_model`: what the scorer is handed beside the attention.
    pub fn tokens(&self, reaction: &str) -> Vec<String> {
        let mut tokens = vec![CLS.to_string()];
        tokens.extend(tokenize(reaction));
        tokens.push(SEP.to_string());
        tokens
    }

    /// The network's `input_ids` for one reaction, unpadded.
    pub fn encode(&self, reaction: &str) -> Result<Vec<i64>, Error> {
        let tokens = tokenize(reaction);
        if tokens.len() + 2 > self.meta.max_tokens {
            return Err(Error::TooLong { tokens: tokens.len() + 2, max: self.meta.max_tokens });
        }
        let mut ids = vec![self.meta.cls];
        ids.extend(tokens.iter().map(|token| *self.ids.get(token).unwrap_or(&self.meta.unk)));
        ids.push(self.meta.sep);
        Ok(ids)
    }

    /// `AttentionScorer(...).generate_attention_guided_pxr_atom_mapping()`.
    ///
    /// `attention` is tokens by tokens, row-major: the head's probabilities
    /// for `encode(reaction)`.
    pub fn map(&self, reaction: &str, graph: &Graph, attention: &[f32]) -> Result<Mapping, Error> {
        let tokens = self.tokens(reaction);
        let n = tokens.len();
        if attention.len() != n * n {
            return Err(Error::Attention { tokens: n, floats: attention.len() });
        }
        let split = tokens.iter().position(|token| token == ">>").ok_or(Error::NoArrow)?;

        // Which token each atom is: reactants before the arrow, products after.
        let atoms_at = |range: std::ops::Range<usize>| -> Vec<usize> {
            range.filter(|&index| is_atom(&tokens[index])).collect()
        };
        let r_tokens = atoms_at(0..split);
        let p_tokens = atoms_at(split + 1..n);

        let reactants = side(&graph.reactants)?;
        let products = side(&graph.products)?;
        if r_tokens.len() != reactants.types.len() {
            return Err(Error::Atoms { side: "reactants", tokens: r_tokens.len(), graph: reactants.types.len() });
        }
        if p_tokens.len() != products.types.len() {
            return Err(Error::Atoms { side: "products", tokens: p_tokens.len(), graph: products.types.len() });
        }
        let (np, nr) = (p_tokens.len(), r_tokens.len());
        if np == 0 {
            return Err(Error::Empty("products"));
        }
        if nr == 0 {
            return Err(Error::Empty("reactants"));
        }

        // `combined_attentions_filt_atoms` under `get_atom_type_mask`:
        // product to reactant plus reactant to product, added at float32,
        // and kept only between atoms of one element.
        let mut masked = vec![0.0f64; np * nr];
        for (i, &p) in p_tokens.iter().enumerate() {
            for (j, &r) in r_tokens.iter().enumerate() {
                if products.types[i] == reactants.types[j] {
                    masked[i * nr + j] = f64::from(attention[p * n + r] + attention[r * n + p]);
                }
            }
        }

        let mut multiplier = vec![1.0f64; np * nr];
        let mut vector = vec![-1i64; np];
        let mut confidences = vec![1.0f64; np];
        let mut margin: Option<f64> = None;
        let mut normalised = vec![0.0f64; np * nr];

        for _ in 0..np {
            // `_get_combined_normalized_attentions`.
            for i in 0..np {
                let row = &mut normalised[i * nr..(i + 1) * nr];
                for j in 0..nr {
                    row[j] = masked[i * nr + j] * multiplier[i * nr + j];
                }
                let sum = pairwise_sum(row);
                for value in row.iter_mut() {
                    *value = if sum != 0.0 { *value / sum } else { 0.0 };
                }
            }

            // The product atom whose best entry is largest, then that
            // entry's reactant atom: the first of each at a tie.
            let (mut product, mut reactant, mut best) = (0, 0, f64::NEG_INFINITY);
            for i in 0..np {
                let row = &normalised[i * nr..(i + 1) * nr];
                let (mut at, mut top) = (0, row[0]);
                for (j, &value) in row.iter().enumerate().skip(1) {
                    if value > top {
                        (at, top) = (j, value);
                    }
                }
                if top > best {
                    (product, reactant, best) = (i, at, top);
                }
            }
            if best.abs() <= CLOSE_TO_ZERO {
                break;
            }

            let mut runner_up = f64::NEG_INFINITY;
            for (index, &value) in normalised.iter().enumerate() {
                // An entry equal to the chosen one is a tie the order settles,
                // the same way on every machine; what is asked here is how
                // near a different choice came.
                if index != product * nr + reactant && value < best && value > runner_up {
                    runner_up = value;
                }
            }
            if runner_up > f64::NEG_INFINITY {
                let room = best - runner_up;
                margin = Some(margin.map_or(room, |least: f64| least.min(room)));
            }

            vector[product] = reactant as i64;
            confidences[product] = best;

            // `_update_attention_multiplier_matrix`.
            for &i in &products.neighbours[product] {
                for &j in &reactants.neighbours[reactant] {
                    multiplier[i * nr + j] *= self.meta.attention_multiplier;
                }
            }
            for j in 0..nr {
                multiplier[product * nr + j] = 0.0;
            }
            for i in 0..np {
                multiplier[i * nr + reactant] = 0.0;
            }
        }

        let confidence = confidences.iter().fold(1.0, |so_far, &one| so_far * one);
        Ok(Mapping { vector, confidences, confidence, margin })
    }
}
