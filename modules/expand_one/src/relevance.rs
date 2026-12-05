//! Upstream's `_get_relevance`, the default rerank.
//!
//! ```text
//! necessary_reagent_atoms = necessary_reagent.count("[") / 2.0
//! for smiles in reactant_smiles.split("."):
//!     ppg = fragment_prices.get(smiles, 0.0)
//!     if ppg:
//!         scores.append(-ppg / 1000.0)
//!         continue
//!     scores.append(
//!         -2.00 * total_atoms ** 1.5
//!         - 1.00 * ring_bonds ** 1.5
//!         - 2.00 * chiral_centers ** 2.0
//!     )
//! score = sum(scores) - 4.00 * necessary_reagent_atoms ** 2.0
//! score = score / model_score
//! ```
//!
//! Every term is negative or zero, so a higher score is a better precursor and
//! the sort is descending. A buyable fragment contributes `-ppg/1000`, which is
//! tiny next to the heuristic's tens or hundreds — "basically free", as
//! upstream's comment puts it.

/// What the heuristic needs to know about one fragment, once pricing is done.
#[derive(Clone, Debug, PartialEq)]
pub struct Fragment {
    /// `0.0` means not purchasable, and sends this fragment down the heuristic
    /// branch. Upstream tests `if ppg:`, so a price of exactly zero is falsey
    /// and a negative price — which no catalogue should produce — would be
    /// truthy and would make the fragment look nearly free.
    pub ppg: f64,
    pub shape: Shape,
}

/// The three structural numbers RDKit supplies for the heuristic branch. Read
/// from the molecule, so they come from the chemistry module and not from here.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct Shape {
    /// RDKit's `GetNumHeavyAtoms()`.
    pub heavy_atoms: usize,
    /// `sum(b.IsInRing() - b.GetIsAromatic() for b in mol.GetBonds())`.
    ///
    /// Note what that arithmetic does: it is a sum of booleans subtracted from
    /// each other, so an aromatic bond in a ring contributes `1 - 1 == 0`, a
    /// non-aromatic ring bond contributes `1`, and an aromatic bond that is
    /// somehow not in a ring would contribute `-1`. So this is not "ring
    /// bonds" but "non-aromatic ring bonds", and benzene scores zero for it.
    pub nonaromatic_ring_bonds: i64,
    /// `len(Chem.FindMolChiralCenters(mol))`, which at RDKit's default
    /// arguments reports only *assigned* centres.
    pub chiral_centers: usize,
}

/// Upstream's per-fragment contribution.
fn fragment_score(fragment: &Fragment) -> f64 {
    if fragment.ppg != 0.0 {
        // Upstream's `if ppg:` -- falsey only at exactly zero.
        return -fragment.ppg / 1000.0;
    }
    let shape = &fragment.shape;
    // `np.power` of a negative base to a fractional exponent is nan, and so is
    // Rust's `powf`, so the odd case of an aromatic bond outside a ring agrees
    // by accident in both languages rather than by being guarded in either.
    -2.00 * (shape.heavy_atoms as f64).powf(1.5)
        - 1.00 * (shape.nonaromatic_ring_bonds as f64).powf(1.5)
        - 2.00 * (shape.chiral_centers as f64).powi(2)
}

/// The precursor score upstream sorts by, descending.
///
/// `necessary_reagent` is `source.template.necessary_reagent`, and on
/// upstream's default search path it is **always absent**: the rerank reads
/// `result["template"]["necessary_reagent"]`, but `result["template"]` is only
/// set by the template-extraction block, which runs only when
/// `extract_template` or `selectivity_check` is on, and the lookup sits inside
/// a bare `except (KeyError, TypeError)` that yields `""`. So the
/// `-4 * atoms^2` term contributes nothing to any tree search, and this
/// function is passed `None` on that path. It is implemented because the flags
/// are reachable from the UI, and because a term that is dead by accident is
/// worth being dead on purpose.
///
/// `model_score` is the deduplicated `average_model_score`, and upstream
/// *divides* by it with no guard. Since the numerator is negative, a small
/// model score makes the score large and negative — a worse precursor — and a
/// model score of exactly zero gives negative infinity in Rust where Python
/// raises `ZeroDivisionError` on floats. Upstream's scores come out of a
/// softmax and so are never exactly zero; [`relevance_score`] returns `None`
/// for that case rather than inventing either behaviour, so a caller that
/// meets it has to decide.
pub fn relevance_score(
    fragments: &[Fragment],
    necessary_reagent: Option<&str>,
    model_score: f64,
) -> Option<f64> {
    if model_score == 0.0 {
        return None;
    }
    let reagent_atoms = necessary_reagent
        .map(|r| r.matches('[').count() as f64 / 2.0)
        .unwrap_or(0.0);
    let sum: f64 = fragments.iter().map(fragment_score).sum();
    Some((sum - 4.00 * reagent_atoms.powi(2)) / model_score)
}
