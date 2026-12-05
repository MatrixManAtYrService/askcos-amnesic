// One recording of four shapes, and the answers the port owes for them.
//
// This is the *format* the comparison runs on, written down once where both a
// build-time check and a person reading can see it:
// `nix/golden/record_expand_one.py` writes exactly these fields from inside
// upstream's own process, and `modules/expand_one`'s `recorded.rs` reads them.
// Two spellings of one shape drift; a fixture neither side can ignore does not.
//
// The four shapes are the four things a recording can say, and each is a
// decision the port has to make differently:
//
//  1. an ordinary expansion — two outcomes, one priced fragment and two that
//     fall back on the relevance heuristic's shape numbers;
//  2. a plausibility below the threshold — upstream's test is a rejection
//     (`if plausibility < threshold: continue`), so the boundary is kept and
//     only what is under it is dropped;
//  3. a hole: the recording does not cover something the port asked for. Not
//     a difference between implementations — a gap in the input, and the port
//     has to say so rather than treating the absence as a neutral answer;
//  4. the filter answering nothing at all, which upstream substitutes `0.5`
//     for. That is below the default threshold, so every precursor is
//     discarded and the node looks like a dead end that is not one.
//
// The chemistry is aspirin's, loosely, and the numbers are shaped like real
// ones without being a claim about anything: what the fixture exercises is the
// bookkeeping.

const TARGET = "CC(=O)Oc1ccccc1C(=O)O";
const ACETIC = "CC(=O)O";
const SALICYLIC = "O=C(O)c1ccccc1O";
const ANHYDRIDE = "CC(=O)OC(C)=O";
const VIA_ACID = `${ACETIC}.${SALICYLIC}`;
const VIA_ANHYDRIDE = `${ANHYDRIDE}.${SALICYLIC}`;

// `retro_key`'s spelling, which `recorded::retro_key` formats and
// `record_expand_one.py::retro_key` has to match character for character.
const RETRO_KEY = "template_relevance|bkms_metabolic|100|0.995";

export const OPTIONS = {
  backends: [
    {
      retro_backend: "template_relevance",
      retro_model_name: "bkms_metabolic",
      max_num_templates: 100,
      max_cum_prob: 0.995,
    },
  ],
  banned_chemicals: [],
  banned_reactions: [],
  use_fast_filter: true,
  filter_threshold: 0.75,
  rerank: "relevance_heuristic",
};

// The identity, as upstream's RDKit would answer for strings already in
// canonical form. Canonicalisation itself is the chemistry module's claim
// (docs/equivalence/chemistry.md), not this one's.
const canonical = Object.fromEntries(
  [TARGET, VIA_ACID, VIA_ANHYDRIDE].map((smiles) => [smiles, smiles])
);

const retro = {
  [RETRO_KEY]: [
    {
      outcome: VIA_ACID,
      model_score: 0.4,
      normalized_model_score: 0.4,
      // Null on every search path: upstream's rerank reads
      // `result["template"]["necessary_reagent"]` after the loop above it has
      // already popped `template`, inside a bare except that yields "".
      template_necessary_reagent: null,
    },
    {
      outcome: VIA_ANHYDRIDE,
      model_score: 0.2,
      normalized_model_score: 0.2,
      template_necessary_reagent: null,
    },
  ],
};

// Keyed `precursors>>raw product`: the product side is the caller's own
// SMILES, not either canonical form, while the precursor side is canonical.
// The asymmetry is upstream's (`processed_product = smiles`).
const plausibility = {
  [`${VIA_ACID}>>${TARGET}`]: 0.97,
  [`${VIA_ANHYDRIDE}>>${TARGET}`]: 0.8,
};

const price = {
  [ACETIC]: { ppg: 1.5, source: "", substituted: false },
  [SALICYLIC]: { ppg: 0.0, source: "", substituted: false },
  [ANHYDRIDE]: { ppg: 0.0, source: "", substituted: false },
};

// Only for the fragments priced at zero, which is exactly the set
// `_get_relevance` measures: the `if ppg:` branch returns before reading any
// of them.
const shape = {
  [SALICYLIC]: { heavy_atoms: 10, nonaromatic_ring_bonds: 0, chiral_centers: 0 },
  [ANHYDRIDE]: { heavy_atoms: 7, nonaromatic_ring_bonds: 0, chiral_centers: 0 },
};

const scscore = { [VIA_ACID]: 2.1, [VIA_ANHYDRIDE]: 2.6 };
const rms_molwt = { [VIA_ACID]: 110.0, [VIA_ANHYDRIDE]: 118.0 };
const num_rings = { [VIA_ACID]: 1, [VIA_ANHYDRIDE]: 1 };

const base = {
  canonical,
  retro,
  plausibility,
  scscore,
  price,
  rms_molwt,
  num_rings,
  shape,
};

/** The four requests, in the order the check expects their answers. */
export const REQUESTS = [
  { smiles: TARGET, options: OPTIONS, recording: structuredClone(base) },
  {
    smiles: TARGET,
    options: OPTIONS,
    recording: {
      ...structuredClone(base),
      plausibility: {
        // Exactly on the threshold, which upstream keeps, and one under it.
        [`${VIA_ACID}>>${TARGET}`]: 0.75,
        [`${VIA_ANHYDRIDE}>>${TARGET}`]: 0.7499,
      },
    },
  },
  (() => {
    const recording = structuredClone(base);
    delete recording.scscore[VIA_ANHYDRIDE];
    return { smiles: TARGET, options: OPTIONS, recording };
  })(),
  {
    smiles: TARGET,
    options: OPTIONS,
    recording: { ...structuredClone(base), filter_answered: [] },
  },
  // Two numbers from run 52, which is where this case comes from: without
  // serde_json's `float_roundtrip` feature its parser may be up to 1 ULP off,
  // and a recorded number crosses JSON twice — Python writes it, the crate
  // parses it, the crate writes it back, Python reads it. Thirty of that run's
  // seventy-two outcomes came back one bit out, and the comparison reported it
  // as the port attaching different numbers to an outcome. The crate has its
  // own test for this; the case is here too because the bridge and the runner
  // are between the two ends and neither is in that test.
  (() => {
    const recording = structuredClone(base);
    recording.plausibility[`${VIA_ACID}>>${TARGET}`] = 0.9810285568237305;
    recording.scscore[VIA_ACID] = 1.4618436220724287;
    return { smiles: TARGET, options: OPTIONS, recording };
  })(),
];

/** What each request's answer has to say, in the same order. */
export const EXPECTED = [
  {
    outcome: "expanded",
    precursors: [VIA_ACID, VIA_ANHYDRIDE],
    ranks: [[1], [2]],
    dropped: {},
    filter_was_substituted: false,
  },
  {
    outcome: "expanded",
    // The threshold is a rejection, so 0.75 stays and 0.7499 goes.
    precursors: [VIA_ACID],
    ranks: [[1]],
    dropped: { below_threshold: 1 },
    filter_was_substituted: false,
  },
  {
    outcome: "incomplete",
    // Named, so the hole can be filled rather than guessed at.
    missing: [`scscore(${JSON.stringify(VIA_ANHYDRIDE)})`],
  },
  {
    outcome: "expanded",
    // Upstream's 0.5 for every reaction, every one of them under the
    // threshold: a dead end that is not one, and the only arm that can say so
    // is the one carrying the flag.
    precursors: [],
    ranks: [],
    dropped: { below_threshold: 2 },
    filter_was_substituted: true,
  },
  {
    outcome: "expanded",
    precursors: [VIA_ACID, VIA_ANHYDRIDE],
    ranks: [[1], [2]],
    dropped: {},
    filter_was_substituted: false,
    // Bit for bit what the recording held, which is the whole of this case.
    numbers: { plausibility: 0.9810285568237305, scscore: 1.4618436220724287 },
  },
];
